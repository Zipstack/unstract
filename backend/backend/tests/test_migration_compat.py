"""Guard: new migrations keep the previous release working.

During an upgrade the schema changes while pods of the previous release are still
serving, and rolling back the image puts that release back on the new schema. A
migration that drops or renames something that release uses, or adds a NOT NULL
column with no database default, breaks it. Nothing else catches that: the suite
runs with ``--no-migrations``, and no test runs old code on a new schema.

How it decides what to check
----------------------------
The migration files on the newest release branch are *released*: not checked, and
pinned to their git blob id. CI lists them with ``released_migrations.py`` and passes
the list as UNSTRACT_MIGRATION_RELEASED; without it the test reads this clone's
origin/release refs. Every other first-party migration is *new*, and
``migration_compat.py`` checks every operation in it.

A finding is cleared by fixing the migration, or by a waiver in the migration
itself (plain data, no import)::

    class Migration(migrations.Migration):
        backward_compat_waivers = [
            {
                "op": "1",
                "rule": "data-migration",
                "reason": "Backfills a table created in this release; older code never reads it.",
            },
        ]

The rules, the recipes and the waiver syntax are in backend/README.md under "Writing
migrations".

DB-free: reads migration files and builds the project state; no connection is opened.
The first two classes run on the real migrations. The rest pin the rules themselves on
migrations built in memory.
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import tempfile
from collections import Counter
from functools import cache
from pathlib import Path
from unittest import SkipTest, mock, skipUnless

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from django.contrib.postgres.operations import (  # noqa: E402
    AddConstraintNotValid,
    AddIndexConcurrently,
)
from django.db import connection, migrations, models  # noqa: E402
from django.db.migrations.graph import MigrationGraph  # noqa: E402
from django.db.migrations.state import ProjectState  # noqa: E402
from django.test import SimpleTestCase  # noqa: E402

from backend.tests import migration_compat as compat  # noqa: E402
from backend.tests import released_migrations  # noqa: E402

BACKEND_ROOT = Path(__file__).resolve().parents[2]
LIST = "python backend/backend/tests/released_migrations.py --repo . --out released.txt"
NO_LIST = (
    "No list of released migrations, so nothing says which migrations are new. Fetch "
    "the release/X.Y branches of Zipstack/unstract into origin/ (`git fetch origin`, "
    f"unless origin is a fork), or, from the repository root, run `{LIST}` and set "
    f"{compat.RELEASED_ENV}=released.txt."
)
# The largest release so far carried 18 new migrations. Far more than that means a
# repository's release branch is missing from the list, not that a release is large.
LARGEST_RELEASE = 18
MAX_NEW_MIGRATIONS = 40


@cache
def _project() -> compat.Project:
    return compat.load_project(BACKEND_ROOT)


def baseline_problems(project: compat.Project) -> list[str]:
    """What is wrong with the released lists themselves. No waiver clears any of it."""
    problems = list(project.problems)
    unloaded = compat.migrations_not_loaded(project)
    if unloaded:
        problems.append(
            "These migration files are in neither the migration graph nor the released list, "
            "so no rule sees them. Their app is not installed in the test settings, or "
            "a squash replaces them. Install the app, or delete the files:\n"
            + "\n".join(f"    {path}" for path in unloaded)
        )
    # A table created by a new migration is exempt from every rule. With a release
    # branch missing from the list, that exemption covers tables the previous release
    # does use.
    if len(project.new) > MAX_NEW_MIGRATIONS:
        where = Counter(
            project.files[(m.app_label, m.name)].split("/", 1)[0] for m in project.new
        )
        problems.append(
            f"{len(project.new)} migrations are not released: "
            + ", ".join(f"{count} under {top}/" for top, count in sorted(where.items()))
            + f". Released migrations read from: {project.released_from}. A "
            f"repository's release branch is missing from the list. Run `{LIST}` with "
            "one --repo per repository that adds migrations and --line-of the one "
            f"whose release line ships them, and set {compat.RELEASED_ENV} to the file."
        )
    return problems


def new_migrations_failure(project: compat.Project) -> str | None:
    """The failure text for the new migrations, or None when they are all fine."""
    try:
        problems = compat.new_migration_problems(project)
    except ValueError as error:
        # A released migration does not apply on top of the released ones alone, so
        # there is no released state to check against. baseline_problems says why.
        return (
            "\nThe released migrations do not apply on their own, so new migrations "
            "cannot be checked. test_the_guard_is_not_inert reports why:\n" + "\n".join(project.problems or [str(error)])
        )
    if not problems:
        return None
    text = (
        f"\n{len(problems)} problem(s) in new migrations (new = not on the newest "
        "release branch)."
    )
    if len(project.new) > LARGEST_RELEASE:
        # Only then: for one finding the way out is in the finding, not here.
        text += (
            f"\n{len(project.new)} migrations count as new, more than any release has "
            f"carried. Released migrations were read from: {project.released_from}. "
            "If a release branch was cut since, `git fetch origin` or list them again."
        )
    return text + "\n\n" + "\n\n".join(problems)


def released_hash_problems(project: compat.Project) -> list[str]:
    """Released migrations that are missing here or differ from the release branch."""
    problems = []
    for path, blob in sorted(project.baseline.items()):
        file = project.root / path
        if not file.is_file():
            problems.append(f"{path}: on the release branch but missing here")
        elif compat.blob_id(file) != blob:
            # There is no list of accepted edits: a released file that differs from the
            # release branch fails every PR into main until the two match again.
            problems.append(
                f"{path}: differs from the release branch. Released migrations have "
                "already run, so an edit here never reaches those databases: undo it and "
                "put the change in a new migration. If the release branch's copy is the "
                "one that changed, main and the release branch must be made to match."
            )
    return problems


def third_party_problems(project: compat.Project) -> list[str]:
    """Installed-package migrations nobody listed, and listed ones that are gone."""
    problems = []
    unlisted = sorted(project.third_party - set(project.listed_third_party))
    stale = sorted(set(project.listed_third_party) - project.third_party)
    if unlisted:
        lines = "\n".join(f"    {compat.THIRD_PARTY}  {a}.{n}" for a, n in unlisted)
        problems.append(
            f"{len(unlisted)} migration(s) in installed packages are not listed. "
            "Read each one for changes the previous release cannot live with, then "
            "add these lines to the migration_third_party.txt of the repository whose "
            f"dependencies bring the package:\n{lines}"
        )
    if stale:
        lines = "\n".join(
            f"    {project.listed_third_party[key]}: {compat.THIRD_PARTY}  {'.'.join(key)}"
            for key in stale
        )
        problems.append(
            f"third-party lines for migrations that are gone; remove them:\n{lines}"
        )
    return problems


def _listed_project(test: SimpleTestCase) -> compat.Project:
    """The project, once something says which migrations are released. Without that
    list every migration would count as new: skip locally, fail in CI.
    """
    project = _project()
    if project.released_from is None:
        if os.environ.get("CI"):
            test.fail(NO_LIST)
        test.skipTest(NO_LIST)
    return project


class ReleasedMigrationTests(SimpleTestCase):
    """The released list is intact, so 'new' means what it should. No waiver clears
    these.
    """

    def test_the_guard_is_not_inert(self) -> None:
        project = _listed_project(self)
        self.assertTrue(project.files, "no first-party migrations loaded")
        self.assertTrue(project.baseline, "the list of released migrations is empty")
        problems = baseline_problems(project)
        if problems:
            self.fail("\n" + "\n".join(problems))

    def test_released_migrations_are_unchanged(self) -> None:
        """A released migration has already run everywhere; an edit never reaches
        those databases, and a fresh install would then differ from an upgraded one.
        """
        problems = released_hash_problems(_listed_project(self))
        if problems:
            self.fail("\n" + "\n".join(problems))

    def test_third_party_migrations_are_reviewed(self) -> None:
        """A dependency bump can bring a migration that breaks the previous release.
        Nothing can waive it in the package, so it is listed after a human read it.
        """
        problems = third_party_problems(_project())
        if problems:
            self.fail("\n" + "\n".join(problems))


class NewMigrationTests(SimpleTestCase):
    def test_new_migrations_keep_the_previous_release_working(self) -> None:
        failure = new_migrations_failure(_listed_project(self))
        if failure:
            self.fail(failure)


# ── The rules themselves, on migrations built in memory ───────────────────────────


def _migration(name: str, operations: list, app_label: str = "probe", **attrs):
    cls = type("Migration", (migrations.Migration,), {"operations": operations, **attrs})
    return cls(name, app_label)


def _released(*more_operations) -> migrations.Migration:
    """The released migration: tables owner, probe_tag, widget and widget_tags."""
    return _migration(
        "0001_initial",
        [
            migrations.CreateModel(
                "Owner",
                [
                    ("id", models.BigAutoField(primary_key=True)),
                    ("label", models.CharField(max_length=32, default="o")),
                ],
                options={"db_table": "owner"},
            ),
            migrations.CreateModel(
                "Tag", [("id", models.BigAutoField(primary_key=True))]
            ),
            migrations.CreateModel(
                "Widget",
                [
                    ("id", models.BigAutoField(primary_key=True)),
                    ("name", models.CharField(max_length=64)),
                    ("code", models.CharField(max_length=32)),
                    ("note", models.TextField(null=True)),
                    ("weight", models.IntegerField(default=0)),
                    (
                        "owner",
                        models.ForeignKey("probe.Owner", models.CASCADE, null=True),
                    ),
                    ("tags", models.ManyToManyField("probe.Tag")),
                ],
                options={"db_table": "widget"},
            ),
            *more_operations,
        ],
    )


RELEASED = {("probe", "0001_initial")}


def _lint(*operations, released=None, **attrs) -> list[tuple[str, str]]:
    """(op, rule) pairs left after waivers for one new migration on the released one."""
    new = _migration("0002_new", list(operations), **attrs)
    findings = compat.lint([released or _released(), new], RELEASED)
    remaining, problems = compat.apply_waivers(new, findings)
    assert not problems, problems
    return [(f.op, f.rule) for f in remaining]


def _sql(statement: str) -> list[tuple[str, str]]:
    return _lint(migrations.RunSQL(statement))


SET_DEFAULT = 'alter table "widget" alter column "active" set default true'
REASON = "The previous release never reads or writes this."
ADD_ACTIVE = migrations.AddField("widget", "active", models.BooleanField(default=True))
CODE_INDEX = migrations.AddIndex(
    "widget", models.Index(fields=["code"], name="widget_code_idx")
)
WEIGHT_INDEX = migrations.AddIndex(
    "widget", models.Index(fields=["weight"], name="widget_weight_idx")
)
GADGET = migrations.CreateModel(
    "Gadget",
    [
        ("id", models.BigAutoField(primary_key=True)),
        ("label", models.CharField(max_length=8)),
    ],
)


class RuleTests(SimpleTestCase):
    # -- add-not-null and the kept default --
    def test_not_null_column_without_a_database_default(self) -> None:
        self.assertEqual(_lint(ADD_ACTIVE), [("0", "add-not-null")])

    def test_not_null_column_that_keeps_a_database_default(self) -> None:
        """The house pattern (account_v2 0010), lower case and quoted."""
        self.assertEqual(_lint(ADD_ACTIVE, migrations.RunSQL(SET_DEFAULT)), [])
        with_database_default = migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    "ALTER TABLE widget ADD COLUMN active boolean NOT NULL DEFAULT true"
                )
            ],
            state_operations=[ADD_ACTIVE],
        )
        self.assertEqual(_lint(with_database_default), [])
        without = migrations.RunSQL(
            "ALTER TABLE widget ADD COLUMN active boolean NOT NULL"
        )
        self.assertEqual(_lint(without), [("0", "add-not-null")])

    def test_a_default_on_another_column_does_not_count(self) -> None:
        other = migrations.AddField("widget", "size", models.IntegerField(default=1))
        self.assertEqual(
            _lint(ADD_ACTIVE, other, migrations.RunSQL(SET_DEFAULT)),
            [("1", "add-not-null")],
        )
        other_table = migrations.RunSQL(
            "ALTER TABLE owner ALTER COLUMN active SET DEFAULT true"
        )
        self.assertEqual(_lint(ADD_ACTIVE, other_table), [("0", "add-not-null")])

    def test_set_default_null_is_not_a_kept_default(self) -> None:
        """It removes the default, as DROP DEFAULT does: raw-sql as well."""
        null = migrations.RunSQL(
            "ALTER TABLE widget ALTER COLUMN active SET DEFAULT NULL"
        )
        self.assertEqual(
            _lint(ADD_ACTIVE, null), [("0", "add-not-null"), ("1", "raw-sql")]
        )
        # A default kept earlier in the release, removed again by a later statement:
        # the previous release's INSERTs omit the column and now fail.
        keep = migrations.RunSQL(
            "ALTER TABLE widget ADD COLUMN flag boolean NOT NULL DEFAULT false"
        )
        for removal in (
            "SET DEFAULT NULL",
            "SET DEFAULT null::boolean",
            "SET DEFAULT (NULL)",
            "SET DEFAULT ( (null) )",
            "SET DEFAULT CAST(NULL AS boolean)",
            "SET DEFAULT CAST (NULL AS boolean)",
            "SET DEFAULT CAST((NULL) AS boolean)",
            "SET DEFAULT CAST( NULL AS boolean)",
            "SET DEFAULT(NULL)",
            "DROP DEFAULT",
        ):
            with self.subTest(removal):
                remove = migrations.RunSQL(
                    f"ALTER TABLE widget ALTER COLUMN flag {removal}"
                )
                self.assertEqual(_lint(keep, remove), [("1", "raw-sql")])
        # Still a default: not removed, nothing to review.
        for kept in ("SET DEFAULT NULLIF(1, 2)", "SET DEFAULT(0)", "set default 'NULL'"):
            with self.subTest(kept):
                change = migrations.RunSQL(f"ALTER TABLE widget ALTER COLUMN flag {kept}")
                self.assertEqual(_lint(keep, change), [])
        # A NULL default on ADD COLUMN is no default: NOT NULL then breaks old INSERTs.
        add = "ALTER TABLE widget ADD COLUMN flag boolean NOT NULL DEFAULT"
        for value in (
            "NULL",
            "(NULL)",
            "NULL::boolean",
            "CAST(NULL AS boolean)",
            "CAST ((NULL) AS boolean)",
        ):
            with self.subTest(value):
                self.assertEqual(_sql(f"{add} {value}"), [("0", "add-not-null")])
        self.assertEqual(_sql(f"{add} false"), [])
        # A word that starts with "default" is not a DEFAULT.
        self.assertEqual(
            _sql(
                "ALTER TABLE widget ADD COLUMN n integer NOT NULL CHECK (defaultish > 0)"
            ),
            [("0", "add-not-null"), ("0", "add-constraint")],
        )
        # Any case: making the column nullable needs no review.
        self.assertEqual(
            _sql("alter table widget alter column note drop not null"), []
        )

    def test_a_comma_inside_a_default_is_not_an_action_separator(self) -> None:
        meta = migrations.AddField("widget", "meta", models.JSONField(default=dict))
        json_default = """ALTER TABLE widget ALTER COLUMN meta SET DEFAULT '{"a": 1, "b": 2}'::jsonb"""
        self.assertEqual(_lint(meta, migrations.RunSQL(json_default)), [])
        zone = migrations.AddField(
            "widget", "tz", models.CharField(max_length=64, default="x")
        )
        text_default = (
            "ALTER TABLE widget ALTER COLUMN tz SET DEFAULT 'Asia/Kolkata, IST'"
        )
        self.assertEqual(_lint(zone, migrations.RunSQL(text_default)), [])

    def test_a_new_column_made_not_null_later_in_the_release(self) -> None:
        add = migrations.AddField("widget", "size", models.IntegerField(null=True))
        tighten = migrations.AlterField("widget", "size", models.IntegerField(default=1))
        self.assertEqual(_lint(add, tighten), [("1", "add-not-null")])
        raw = migrations.RunSQL("ALTER TABLE widget ALTER COLUMN size SET NOT NULL")
        self.assertEqual(_lint(add, raw), [("1", "add-not-null")])
        keep = migrations.RunSQL("ALTER TABLE widget ALTER COLUMN size SET DEFAULT 1")
        self.assertEqual(_lint(add, tighten, keep), [])
        self.assertEqual(_lint(add, keep, raw), [])

    def test_a_default_set_before_the_alterfield_is_dropped_by_it(self) -> None:
        """Django ends an AlterField to NOT NULL with DROP DEFAULT."""
        add = migrations.AddField("widget", "size", models.IntegerField(null=True))
        keep = migrations.RunSQL("ALTER TABLE widget ALTER COLUMN size SET DEFAULT 1")
        tighten = migrations.AlterField("widget", "size", models.IntegerField(default=1))
        self.assertEqual(_lint(add, keep, tighten), [("2", "add-not-null")])
        split = migrations.SeparateDatabaseAndState(database_operations=[tighten, keep])
        self.assertEqual(_lint(add, split), [])

    def test_a_default_kept_by_an_earlier_new_migration_counts_for_set_not_null(
        self,
    ) -> None:
        """Unlike AlterField, a raw SET NOT NULL leaves the default in place."""
        add = _migration(
            "0002_size",
            [
                migrations.AddField("widget", "size", models.IntegerField(null=True)),
                migrations.RunSQL("ALTER TABLE widget ALTER COLUMN size SET DEFAULT 1"),
            ],
        )
        tighten = _migration(
            "0003_size_not_null",
            [migrations.RunSQL("ALTER TABLE widget ALTER COLUMN size SET NOT NULL")],
        )
        self.assertEqual(compat.lint([_released(), add, tighten], RELEASED), [])

    def test_a_django_5_db_default_is_a_kept_default(self) -> None:
        field = models.BooleanField(default=True)
        field.db_default = True  # the attribute Django 5.0 adds; absent on 4.2
        self.assertEqual(_lint(migrations.AddField("widget", "active", field)), [])

    def test_runsql_add_column(self) -> None:
        add = "ALTER TABLE widget ADD COLUMN active boolean"
        self.assertEqual(_sql(add), [])
        self.assertEqual(_sql(f"{add} NOT NULL"), [("0", "add-not-null")])
        self.assertEqual(_sql(f"{add} NOT NULL DEFAULT true"), [])
        self.assertEqual(_sql(f"{add} DEFAULT 'NOT NULL'"), [])
        self.assertEqual(
            _lint(migrations.RunSQL(f"{add} NOT NULL"), migrations.RunSQL(SET_DEFAULT)),
            [],
        )

    def test_nullable_column_is_fine(self) -> None:
        add = migrations.AddField("widget", "seen_at", models.DateTimeField(null=True))
        self.assertEqual(_lint(add), [])

    def test_a_new_many_to_many_adds_a_table_not_a_column(self) -> None:
        owners = migrations.AddField(
            "widget", "owners", models.ManyToManyField("probe.Owner")
        )
        self.assertEqual(_lint(owners), [])

    # -- what a new migration created is exempt --
    def test_a_table_created_by_a_new_migration_is_exempt(self) -> None:
        add = migrations.AddField("gadget", "active", models.BooleanField(default=True))
        index = migrations.AddIndex(
            "gadget", models.Index(fields=["active"], name="g_idx")
        )
        unique = migrations.AddConstraint(
            "gadget", models.UniqueConstraint(fields=["label"], name="g_uq")
        )
        raw = migrations.RunSQL("CREATE INDEX g_label ON probe_gadget (label)")
        drop = migrations.RemoveField("gadget", "active")
        self.assertEqual(_lint(GADGET, add, index, unique, raw, drop), [])
        for statement in (
            "ALTER TABLE probe_gadget ADD CONSTRAINT g_ck CHECK (label <> '')",
            "ALTER TABLE probe_gadget DROP CONSTRAINT g_ck",
            "ALTER TABLE probe_gadget RENAME COLUMN label TO title",
            "ALTER TABLE probe_gadget ALTER COLUMN label TYPE text",
            "ALTER TABLE probe_gadget ALTER COLUMN label SET NOT NULL",
            "ALTER TABLE probe_gadget ALTER COLUMN label DROP DEFAULT",
            "ALTER TABLE probe_gadget ALTER COLUMN label SET DEFAULT NULL",
            "ALTER TABLE probe_gadget ALTER COLUMN label SET STORAGE EXTERNAL",
            "ALTER TABLE probe_gadget RENAME TO probe_gizmo",
        ):
            with self.subTest(statement):
                self.assertEqual(_lint(GADGET, migrations.RunSQL(statement)), [])

    def test_a_column_added_by_a_new_migration_may_be_dropped_again(self) -> None:
        add = migrations.AddField("widget", "seen_at", models.DateTimeField(null=True))
        for drop in (
            migrations.RemoveField("widget", "seen_at"),
            migrations.RunSQL("ALTER TABLE widget DROP COLUMN seen_at"),
        ):
            self.assertEqual(_lint(add, drop), [])
        other = migrations.RunSQL("ALTER TABLE widget DROP COLUMN note")
        self.assertEqual(_lint(add, other), [("1", "drop-column")])

    def test_unmanaged_and_proxy_models_have_no_table_to_break(self) -> None:
        released = _released(
            migrations.CreateModel(
                "Report",
                [
                    ("id", models.BigAutoField(primary_key=True)),
                    ("total", models.IntegerField()),
                ],
                options={"managed": False, "db_table": "report_view"},
            ),
            migrations.CreateModel(
                "WidgetProxy", [], options={"proxy": True}, bases=("probe.widget",)
            ),
        )
        operations = [
            migrations.RemoveField("report", "total"),
            migrations.DeleteModel("Report"),
            migrations.DeleteModel("WidgetProxy"),
        ]
        self.assertEqual(_lint(*operations, released=released), [])
        self.assertEqual(
            _lint(migrations.RunSQL("DROP TABLE report_view"), released=released),
            [("0", "contract-drop")],
        )

    def test_a_table_created_by_runsql_is_exempt(self) -> None:
        create = migrations.RunSQL(
            "CREATE TABLE scratch (id bigint PRIMARY KEY, n integer)"
        )
        fill = migrations.RunSQL(
            "INSERT INTO scratch (id, n) SELECT id, weight FROM widget"
        )
        index = migrations.RunSQL("CREATE INDEX scratch_n ON scratch (n)")
        drop = migrations.RunSQL("ALTER TABLE scratch DROP COLUMN n")
        self.assertEqual(_lint(create, fill, index, drop), [])
        # IF NOT EXISTS does not prove the table is new, and neither does naming a
        # table the previous release has.
        maybe = migrations.RunSQL(
            "CREATE TABLE IF NOT EXISTS scratch (id bigint PRIMARY KEY)"
        )
        self.assertEqual(_lint(maybe, index), [("1", "raw-sql")])
        existing = migrations.RunSQL("CREATE TABLE widget (id bigint PRIMARY KEY)")
        self.assertEqual(
            _lint(existing, migrations.RunSQL("ALTER TABLE widget DROP COLUMN code")),
            [("1", "drop-column")],
        )

    def test_a_model_created_through_runsql_state_operations_is_exempt(self) -> None:
        create = migrations.RunSQL(
            "CREATE TABLE probe_gadget (id bigint PRIMARY KEY, label varchar(8) NOT NULL)",
            state_operations=[GADGET],
        )
        add = migrations.AddField("gadget", "active", models.BooleanField(default=True))
        self.assertEqual(_lint(create, add), [])

    def test_a_model_moved_between_apps_keeps_its_released_table(self) -> None:
        """A state-only CreateModel that adopts a released table does not make it new."""
        owner = [
            ("id", models.BigAutoField(primary_key=True)),
            ("label", models.CharField(max_length=32, default="o")),
        ]
        adopt = _migration(
            "0001_adopt_owner",
            [
                migrations.SeparateDatabaseAndState(
                    state_operations=[
                        migrations.CreateModel(
                            "Owner", owner, options={"db_table": "owner"}
                        )
                    ]
                )
            ],
            app_label="probe2",
        )
        moved_out = _migration(
            "0002_owner_moved_out",
            [
                migrations.SeparateDatabaseAndState(
                    state_operations=[
                        migrations.AlterField(
                            "widget",
                            "owner",
                            models.ForeignKey("probe2.Owner", models.CASCADE, null=True),
                        ),
                        migrations.DeleteModel("Owner"),
                    ]
                )
            ],
        )
        change = _migration(
            "0002_owner_region",
            [
                migrations.AddField(
                    "owner", "region", models.CharField(max_length=8, default="in")
                ),
                migrations.RemoveField("owner", "label"),
                migrations.RunSQL("ALTER TABLE owner DROP COLUMN label"),
                migrations.RunSQL("UPDATE owner SET label = 'x'"),
                migrations.RunSQL("DROP TABLE owner"),
            ],
            app_label="probe2",
        )
        findings = compat.lint([_released(), adopt, moved_out, change], RELEASED)
        self.assertEqual(
            [(f.migration, f.op, f.rule) for f in findings],
            [
                ("0002_owner_region", "0", "add-not-null"),
                ("0002_owner_region", "1", "drop-column"),
                ("0002_owner_region", "2", "drop-column"),
                ("0002_owner_region", "3", "data-migration"),
                ("0002_owner_region", "4", "drop-table"),
            ],
        )

    def test_a_through_model_that_adopts_the_many_to_many_table_is_released(self) -> None:
        through = [
            ("id", models.BigAutoField(primary_key=True)),
            ("widget", models.ForeignKey("probe.Widget", models.CASCADE)),
            ("tag", models.ForeignKey("probe.Tag", models.CASCADE)),
        ]
        to_through = migrations.AlterField(
            "widget",
            "tags",
            models.ManyToManyField("probe.Tag", through="probe.WidgetTag"),
        )
        adopt = migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    "WidgetTag", through, options={"db_table": "widget_tags"}
                ),
                to_through,
            ]
        )
        add = migrations.AddField(
            "widgettag", "added_by", models.CharField(max_length=32, default="system")
        )
        self.assertEqual(_lint(adopt, add), [("1", "add-not-null")])
        # The table now belongs to the through model, not to the field.
        self.assertEqual(_lint(adopt, migrations.RemoveField("widget", "tags")), [])
        # Adopted under another field name: the through model keeps both keys.
        renamed = migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    "WidgetTag", through, options={"db_table": "widget_tags"}
                ),
                migrations.RemoveField("widget", "tags"),
                migrations.AddField(
                    "widget",
                    "labels",
                    models.ManyToManyField("probe.Tag", through="probe.WidgetTag"),
                ),
            ]
        )
        self.assertEqual(_lint(renamed), [])
        # A many-to-many renamed with its table pinned keeps both keys too.
        pinned = migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    "widget",
                    "tags",
                    models.ManyToManyField("probe.Tag", db_table="widget_tags"),
                ),
                migrations.RenameField("widget", "tags", "labels"),
            ]
        )
        self.assertEqual(_lint(pinned), [])
        # Django's own how-to renames the table instead. Old pods lose it at once;
        # the column added afterwards is on a table they never see.
        rename = migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL("ALTER TABLE widget_tags RENAME TO probe_widgettag")
            ],
            state_operations=[migrations.CreateModel("WidgetTag", through), to_through],
        )
        self.assertEqual(_lint(rename, add), [("0.db.0", "rename-table")])

    # -- set-not-null --
    def test_set_not_null(self) -> None:
        alter = migrations.AlterField("widget", "note", models.TextField())
        self.assertEqual(_lint(alter), [("0", "set-not-null")])
        self.assertEqual(
            _sql("ALTER TABLE widget ALTER COLUMN note SET NOT NULL"),
            [("0", "set-not-null")],
        )
        self.assertEqual(_sql("ALTER TABLE widget ALTER COLUMN note DROP NOT NULL"), [])

    def test_the_two_release_not_null(self) -> None:
        """Release 1 changes the model and keeps a default; release 2 sets NOT NULL."""
        release_1 = _migration(
            "0002_note_required",
            [
                migrations.SeparateDatabaseAndState(
                    state_operations=[
                        migrations.AlterField(
                            "widget", "note", models.TextField(default="")
                        )
                    ],
                    database_operations=[
                        migrations.RunSQL(
                            "ALTER TABLE widget ALTER COLUMN note SET DEFAULT ''"
                        )
                    ],
                )
            ],
        )
        release_2 = _migration(
            "0003_note_not_null",
            [migrations.RunSQL("ALTER TABLE widget ALTER COLUMN note SET NOT NULL")],
        )
        plan = [_released(), release_1, release_2]
        same_release = compat.lint(plan, RELEASED)
        self.assertEqual(
            [(f.migration, f.rule) for f in same_release],
            [("0003_note_not_null", "set-not-null")],
        )
        next_release = compat.lint(plan, RELEASED | {("probe", "0002_note_required")})
        self.assertEqual(next_release, [])

    # -- drops --
    def test_drop_column_and_drop_table(self) -> None:
        self.assertEqual(
            _lint(migrations.RemoveField("widget", "code")), [("0", "drop-column")]
        )
        self.assertEqual(
            _lint(migrations.RemoveField("widget", "tags")), [("0", "drop-table")]
        )
        self.assertEqual(_lint(migrations.DeleteModel("Owner")), [("0", "drop-table")])
        self.assertEqual(
            _sql("alter table widget drop column code"), [("0", "drop-column")]
        )
        self.assertEqual(
            _sql('ALTER TABLE IF EXISTS ONLY public."widget" DROP "code" RESTRICT'),
            [("0", "drop-column")],
        )
        self.assertEqual(_sql("drop table if exists widget_tags"), [("0", "drop-table")])

    def test_the_two_release_drop(self) -> None:
        """Release 1 removes the field from the state; release 2 may drop the column."""
        state_only = migrations.SeparateDatabaseAndState(
            state_operations=[migrations.RemoveField("widget", "code")],
            database_operations=[
                migrations.RunSQL("ALTER TABLE widget ALTER COLUMN code DROP NOT NULL")
            ],
        )
        self.assertEqual(_lint(state_only), [])
        forgot = migrations.SeparateDatabaseAndState(
            state_operations=[migrations.RemoveField("widget", "code")]
        )
        self.assertEqual(_lint(forgot), [("0", "state-drop-not-null")])
        nullable = migrations.SeparateDatabaseAndState(
            state_operations=[migrations.RemoveField("widget", "note")]
        )
        self.assertEqual(_lint(nullable), [])
        # Same release: the released models still have the column.
        drop = migrations.RunSQL("ALTER TABLE widget DROP COLUMN code")
        self.assertEqual(_lint(state_only, drop), [("1", "drop-column")])
        # Next release: the state-only migration is released too.
        release_1 = _migration("0002_forget_code", [state_only])
        release_2 = _migration("0003_drop_code", [drop])
        findings = compat.lint(
            [_released(), release_1, release_2],
            RELEASED | {("probe", "0002_forget_code")},
        )
        self.assertEqual([(f.op, f.rule) for f in findings], [("0", "contract-drop")])

    # -- state-drop-foreign-key --
    OWNER_FK = "widget_owner_id_71ab62f1_fk_owner_id"
    TAGS_FKS = (
        "widget_tags_widget_id_dd8fad2f_fk_widget_id",
        "widget_tags_tag_id_85d16790_fk_probe_tag_id",
    )

    def test_the_constraint_names_are_the_ones_django_creates(self) -> None:
        state = ProjectState()
        _released().mutate_state(state, preserve=False)
        widget = state.apps.get_model("probe", "widget")
        through = widget._meta.get_field("tags").remote_field.through
        editor = connection.SchemaEditorClass(connection)
        suffix = "_fk_%(to_table)s_%(to_column)s"
        made = {
            (model._meta.db_table, str(editor._fk_constraint_name(model, f, suffix)))
            for model, f in (
                (widget, widget._meta.get_field("owner")),
                (through, through._meta.get_field("widget")),
                (through, through._meta.get_field("tag")),
            )
        }
        expected = {("widget", f'"{self.OWNER_FK}"')} | {
            ("widget_tags", f'"{name}"') for name in self.TAGS_FKS
        }
        self.assertEqual(made, expected)
        self.assertEqual(
            set(compat._foreign_keys(state)),
            {(table, name.strip('"')) for table, name in expected},
        )

    def test_constraint_names_for_other_kinds_of_relation(self) -> None:
        """to_field, a many-to-many to the same model, and one with a through model."""
        released = _migration(
            "0001_initial",
            [
                migrations.CreateModel(
                    "Owner",
                    [
                        ("key", models.CharField(max_length=8, primary_key=True)),
                        ("code", models.CharField(max_length=8, unique=True)),
                    ],
                ),
                migrations.CreateModel(
                    "Node",
                    [
                        ("id", models.BigAutoField(primary_key=True)),
                        (
                            "owner",
                            models.ForeignKey(
                                "probe.Owner", models.CASCADE, to_field="code"
                            ),
                        ),
                        ("peers", models.ManyToManyField("probe.Node")),
                    ],
                ),
                migrations.CreateModel(
                    "Link",
                    [
                        ("id", models.BigAutoField(primary_key=True)),
                        ("node", models.ForeignKey("probe.Node", models.CASCADE)),
                        ("owner", models.ForeignKey("probe.Owner", models.CASCADE)),
                    ],
                ),
                migrations.AddField(
                    "owner",
                    "nodes",
                    models.ManyToManyField("probe.Node", through="probe.Link"),
                ),
            ],
        )
        state = ProjectState()
        released.mutate_state(state, preserve=False)
        editor = connection.SchemaEditorClass(connection)
        suffix = "_fk_%(to_table)s_%(to_column)s"
        node = state.apps.get_model("probe", "node")
        peers = node._meta.get_field("peers").remote_field.through
        made = set()
        for model in (node, peers, state.apps.get_model("probe", "link")):
            for f in model._meta.concrete_fields:
                if f.remote_field is not None:
                    name = str(editor._fk_constraint_name(model, f, suffix)).strip('"')
                    made.add((model._meta.db_table, name))
        # Node.owner, the two keys of probe_node_peers, Link.node and Link.owner;
        # none for the through model's relation itself.
        self.assertEqual(len(made), 5)
        self.assertEqual(set(compat._foreign_keys(state)), made)

    def test_a_state_only_change_of_target_must_drop_the_foreign_key(self) -> None:
        retarget = migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    "widget",
                    "owner",
                    models.ForeignKey("probe.Tag", models.CASCADE, null=True),
                )
            ]
        )
        self.assertEqual(_lint(retarget), [("0", "state-drop-foreign-key")])
        # A many-to-many to a model outside the state still leaves its own side's key.
        ext = migrations.AddField(
            "widget", "ext", models.ManyToManyField("other.Thing", related_name="+")
        )
        self.assertEqual(
            _lint(
                migrations.SeparateDatabaseAndState(
                    state_operations=[migrations.RemoveField("widget", "ext")]
                ),
                released=_released(ext),
            ),
            [("0", "state-drop-foreign-key")],
        )
        # Run in the database too, Django drops the old constraint itself.
        to_tag = retarget.state_operations[0]
        both = migrations.SeparateDatabaseAndState(
            database_operations=[to_tag], state_operations=[to_tag]
        )
        self.assertEqual(_lint(both), [("0.db.0", "add-constraint")])
        # A nested RunSQL's state_operations reach no database: its SQL keeps the key.
        nested = migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    "ALTER TABLE widget ALTER COLUMN owner_id DROP NOT NULL",
                    state_operations=[migrations.RemoveField("widget", "owner")],
                )
            ],
            state_operations=[migrations.RemoveField("widget", "owner")],
        )
        self.assertEqual(_lint(nested), [("0", "state-drop-foreign-key")])

    def test_a_state_only_change_of_to_field_must_drop_the_foreign_key(self) -> None:
        """The constraint still references owner.id; the new release writes alt."""
        alt = migrations.AddField(
            "owner", "alt", models.CharField(max_length=8, unique=True, null=True)
        )

        def to(**to_field):
            return migrations.SeparateDatabaseAndState(
                state_operations=[
                    migrations.AlterField(
                        "widget",
                        "owner",
                        models.ForeignKey(
                            "probe.Owner", models.CASCADE, null=True, **to_field
                        ),
                    )
                ]
            )

        self.assertEqual(
            _lint(to(to_field="alt"), released=_released(alt)),
            [("0", "state-drop-foreign-key")],
        )
        # Naming the primary key changes nothing.
        self.assertEqual(_lint(to(to_field="id"), released=_released(alt)), [])

    def test_a_nested_wrapper_is_checked_as_the_database_sees_it(self) -> None:
        drop = migrations.RunSQL("ALTER TABLE widget DROP COLUMN code")
        self.assertEqual(
            _lint(
                migrations.SeparateDatabaseAndState(
                    database_operations=[
                        migrations.SeparateDatabaseAndState(database_operations=[drop])
                    ]
                )
            ),
            [("0.db.0.db.0", "drop-column")],
        )
        owner = migrations.RemoveField("widget", "owner")
        # Its state_operations reach no database: the key stays.
        self.assertEqual(
            _lint(
                migrations.SeparateDatabaseAndState(
                    database_operations=[
                        migrations.SeparateDatabaseAndState(state_operations=[owner])
                    ],
                    state_operations=[owner],
                )
            ),
            [("0", "state-drop-foreign-key")],
        )
        # A RunSQL inside it changes its state only: the key stays.
        inner_sql = migrations.RunSQL(
            "ALTER TABLE widget ALTER COLUMN owner_id DROP NOT NULL",
            state_operations=[migrations.RemoveField("widget", "owner")],
        )
        self.assertEqual(
            _lint(
                migrations.SeparateDatabaseAndState(
                    database_operations=[
                        migrations.SeparateDatabaseAndState(
                            database_operations=[inner_sql], state_operations=[owner]
                        )
                    ],
                    state_operations=[owner],
                )
            ),
            [("0", "state-drop-foreign-key")],
        )
        # Its database_operations do: Django drops the column and its key.
        self.assertEqual(
            _lint(
                migrations.SeparateDatabaseAndState(
                    database_operations=[
                        migrations.SeparateDatabaseAndState(
                            database_operations=[owner], state_operations=[owner]
                        )
                    ],
                    state_operations=[owner],
                )
            ),
            [("0.db.0.db.0", "drop-column")],
        )

    def test_a_state_only_removal_must_drop_the_foreign_key(self) -> None:
        def state_only(state_operation, *sql):
            return migrations.SeparateDatabaseAndState(
                state_operations=[state_operation],
                database_operations=[migrations.RunSQL(s) for s in sql],
            )

        owner = migrations.RemoveField("widget", "owner")
        drop_owner = f"ALTER TABLE widget DROP CONSTRAINT {self.OWNER_FK}"
        self.assertEqual(_lint(state_only(owner)), [("0", "state-drop-foreign-key")])
        self.assertEqual(
            _lint(state_only(owner, drop_owner)), [("0.db.0", "drop-unique")]
        )
        self.assertEqual(
            _lint(
                state_only(
                    owner,
                    f'ALTER TABLE "widget" DROP CONSTRAINT IF EXISTS "{self.OWNER_FK}"',
                )
            ),
            [("0.db.0", "drop-unique")],
        )
        self.assertEqual(
            _lint(state_only(owner, "ALTER TABLE widget DROP CONSTRAINT other_fk")),
            [("0.db.0", "drop-unique"), ("0", "state-drop-foreign-key")],
        )
        # Through RunSQL(state_operations=...), the same split in one operation.
        self.assertEqual(
            _lint(migrations.RunSQL(migrations.RunSQL.noop, state_operations=[owner])),
            [("0", "state-drop-foreign-key")],
        )
        # The join table of a many-to-many has a key to each side.
        tags = migrations.RemoveField("widget", "tags")
        drop_tags = [
            f"ALTER TABLE widget_tags DROP CONSTRAINT {n}" for n in self.TAGS_FKS
        ]
        self.assertEqual(_lint(state_only(tags)), [("0", "state-drop-foreign-key")])
        self.assertEqual(
            _lint(state_only(tags, drop_tags[0])),
            [("0.db.0", "drop-unique"), ("0", "state-drop-foreign-key")],
        )
        self.assertEqual(
            _lint(state_only(tags, *drop_tags)),
            [("0.db.0", "drop-unique"), ("0.db.1", "drop-unique")],
        )
        # A model takes its keys and those of its join tables with it.
        widget = migrations.DeleteModel("Widget")
        [finding] = compat.lint(
            [_released(), _migration("0002_new", [state_only(widget)])], RELEASED
        )
        self.assertEqual((finding.op, finding.rule), ("0", "state-drop-foreign-key"))
        for name in (self.OWNER_FK, *self.TAGS_FKS):
            self.assertIn(name, finding.detail)
        self.assertEqual(
            _lint(state_only(widget, drop_owner, *drop_tags)),
            [
                ("0.db.0", "drop-unique"),
                ("0.db.1", "drop-unique"),
                ("0.db.2", "drop-unique"),
            ],
        )
        # A DROP COLUMN takes the constraint with it (and is its own finding).
        self.assertEqual(
            _lint(state_only(owner, "ALTER TABLE widget DROP COLUMN owner_id")),
            [("0.db.0", "drop-column")],
        )
        # The waiver clears it, for a constraint dropped under another name.
        waiver = [{"op": "0", "rule": "state-drop-foreign-key", "reason": REASON}]
        self.assertEqual(_lint(state_only(owner), backward_compat_waivers=waiver), [])

    def test_a_relation_the_models_keep_needs_no_dropped_key(self) -> None:
        loose = migrations.AlterField(
            "widget",
            "owner",
            models.ForeignKey(
                "probe.Owner", models.CASCADE, null=True, db_constraint=False
            ),
        )
        # The model still knows the relation and cascades in Python.
        self.assertEqual(
            _lint(migrations.SeparateDatabaseAndState(state_operations=[loose])), []
        )
        # A key without a constraint leaves none behind.
        released = _released(loose)
        self.assertEqual(
            _lint(
                migrations.SeparateDatabaseAndState(
                    state_operations=[migrations.RemoveField("widget", "owner")]
                ),
                released=released,
            ),
            [],
        )
        # A state-only table rename keeps the relation of the model.
        rename = migrations.SeparateDatabaseAndState(
            state_operations=[migrations.AlterModelTable("widget", "gizmo")]
        )
        self.assertEqual(_lint(rename), [])
        # Nor does a many-to-many without one.
        loose_tags = migrations.AddField(
            "widget",
            "loose_tags",
            models.ManyToManyField("probe.Tag", db_constraint=False, related_name="+"),
        )
        self.assertEqual(
            _lint(
                migrations.SeparateDatabaseAndState(
                    state_operations=[migrations.RemoveField("widget", "loose_tags")]
                ),
                released=_released(loose_tags),
            ),
            [],
        )
        # Another model that adopts the table keeps the relation of its column.
        leaf = [
            ("id", models.BigAutoField(primary_key=True)),
            ("owner", models.ForeignKey("probe.Owner", models.CASCADE, null=True)),
        ]
        released = _released(
            migrations.CreateModel("Leaf", leaf, options={"db_table": "leaf"})
        )
        delete = migrations.DeleteModel("Leaf")
        adopt = migrations.CreateModel("Twig", leaf, options={"db_table": "leaf"})
        self.assertEqual(
            _lint(
                migrations.SeparateDatabaseAndState(state_operations=[delete, adopt]),
                released=released,
            ),
            [],
        )
        self.assertEqual(
            _lint(
                migrations.SeparateDatabaseAndState(state_operations=[delete]),
                released=released,
            ),
            [("0", "state-drop-foreign-key")],
        )

    def test_set_not_null_takes_back_an_earlier_drop_not_null(self) -> None:
        drop = migrations.RunSQL('ALTER TABLE widget ALTER COLUMN "active" DROP NOT NULL')
        restore = migrations.RunSQL(
            'ALTER TABLE widget ALTER COLUMN "active" SET NOT NULL'
        )
        self.assertEqual(_lint(ADD_ACTIVE, drop), [])
        self.assertEqual(
            _lint(ADD_ACTIVE, drop, restore),
            [("0", "add-not-null"), ("2", "add-not-null")],
        )
        # A later DROP NOT NULL wins again.
        self.assertEqual(_lint(ADD_ACTIVE, restore, drop), [])
        # Across migrations of one release too.
        findings = compat.lint(
            [
                _released(),
                _migration("0002_active", [ADD_ACTIVE, drop]),
                _migration("0003_required", [restore]),
            ],
            RELEASED,
        )
        self.assertEqual(
            [(f.migration, f.op, f.rule) for f in findings],
            [("0003_required", "0", "add-not-null")],
        )

    def test_on_delete_set_default_is_not_a_column_default(self) -> None:
        for action in ("ON DELETE SET DEFAULT", "on update set default"):
            with self.subTest(action):
                self.assertEqual(
                    _sql(
                        "ALTER TABLE widget ADD COLUMN acct bigint NOT NULL "
                        f"REFERENCES owner(id) {action}"
                    ),
                    [("0", "add-not-null")],
                )
        self.assertEqual(
            _sql(
                "ALTER TABLE widget ADD COLUMN acct bigint NOT NULL DEFAULT 1 "
                "REFERENCES owner(id) ON DELETE SET DEFAULT"
            ),
            [],
        )

    def test_a_default_on_a_nullable_unique_column_of_this_release(self) -> None:
        unique = migrations.AddField(
            "widget", "slug", models.CharField(max_length=8, null=True, unique=True)
        )
        default = migrations.RunSQL(
            "ALTER TABLE widget ALTER COLUMN slug SET DEFAULT 'x'"
        )
        self.assertEqual(_lint(unique), [("0", "implicit-index")])
        self.assertEqual(
            _lint(unique, default), [("0", "implicit-index"), ("1", "add-unique")]
        )
        # Not unique, or a NULL default: nothing to collide.
        plain = migrations.AddField(
            "widget", "slug", models.CharField(max_length=8, null=True)
        )
        self.assertEqual(_lint(plain, default), [])
        # A default that may differ per row gives no two INSERTs the same value.
        for per_row in ("gen_random_uuid()", "nextval('widget_slug_seq')"):
            with self.subTest(per_row):
                set_per_row = migrations.RunSQL(
                    f"ALTER TABLE widget ALTER COLUMN slug SET DEFAULT {per_row}"
                )
                self.assertEqual(
                    _lint(unique, set_per_row), [("0", "implicit-index")]
                )
        # A constant in any spelling is still one value, and so is now() within
        # one transaction.
        for constant in (
            "'x'::varchar",
            "'x'::varchar(8)",
            "CAST('x' AS varchar)",
            "('x')",
            "now()",
        ):
            with self.subTest(constant):
                set_constant = migrations.RunSQL(
                    f"ALTER TABLE widget ALTER COLUMN slug SET DEFAULT {constant}"
                )
                self.assertEqual(
                    _lint(unique, set_constant),
                    [("0", "implicit-index"), ("1", "add-unique")],
                )
        # A column the previous release already declares unique: it writes it.
        released = _released(
            migrations.AddField(
                "widget", "sku", models.CharField(max_length=8, null=True, unique=True)
            )
        )
        self.assertEqual(
            _lint(
                migrations.RunSQL("ALTER TABLE widget ALTER COLUMN sku SET DEFAULT 'x'"),
                released=released,
            ),
            [],
        )
        self.assertEqual(
            _lint(
                unique,
                migrations.RunSQL(
                    "ALTER TABLE widget ALTER COLUMN slug SET DEFAULT NULL"
                ),
            ),
            [("0", "implicit-index"), ("1", "raw-sql")],
        )

    def test_state_only_removal_through_runsql_state_operations(self) -> None:
        forgot = migrations.RunSQL(
            migrations.RunSQL.noop,
            state_operations=[migrations.RemoveField("widget", "code")],
        )
        self.assertEqual(_lint(forgot), [("0", "state-drop-not-null")])
        relaxed = migrations.RunSQL(
            "ALTER TABLE widget ALTER COLUMN code DROP NOT NULL",
            state_operations=[migrations.RemoveField("widget", "code")],
        )
        self.assertEqual(_lint(relaxed), [])

    def test_a_database_removefield_after_a_state_only_one_is_a_finding(self) -> None:
        """Django raises KeyError on that migration; the guard reports it and goes on."""
        state_only = migrations.SeparateDatabaseAndState(
            state_operations=[migrations.RemoveField("widget", "note")]
        )
        database_only = migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RemoveField("widget", "note")]
        )
        later = migrations.RemoveField("widget", "code")
        self.assertEqual(
            _lint(state_only, database_only, later),
            [("1.db.0", "drop-column"), ("2", "drop-column")],
        )
        plain = migrations.RemoveField("widget", "note")
        self.assertEqual(_lint(state_only, plain), [("1", "drop-column")])

    def test_runsql_drop_table_checks_every_name_in_the_list(self) -> None:
        scratch = migrations.CreateModel(
            "Scratch", [("id", models.BigAutoField(primary_key=True))]
        )
        drop = migrations.RunSQL(
            "DROP TABLE IF EXISTS probe_scratch, widget_tags CASCADE"
        )
        forget = migrations.SeparateDatabaseAndState(
            state_operations=[migrations.DeleteModel("Scratch")]
        )
        self.assertEqual(_lint(scratch, drop, forget), [("1", "drop-table")])
        self.assertEqual(
            _sql("DROP TABLE left_behind, widget"),
            [("0", "contract-drop"), ("0", "drop-table")],
        )
        # A DROP TABLE the guard cannot read is still a drop: never waivable.
        self.assertEqual(_sql("DROP TABLE (widget)"), [("0", "unclassified-drop")])

    # -- renames --
    def test_renames(self) -> None:
        self.assertEqual(
            _lint(migrations.RenameField("widget", "code", "sku")),
            [("0", "rename-column")],
        )
        self.assertEqual(
            _lint(migrations.RenameField("widget", "tags", "labels")),
            [("0", "rename-table")],
        )
        self.assertEqual(
            _lint(migrations.AlterModelTable("widget", "gizmo")), [("0", "rename-table")]
        )
        self.assertEqual(_lint(migrations.AlterModelTable("widget", "widget")), [])
        self.assertEqual(
            _lint(migrations.RenameModel("Tag", "Label")), [("0", "rename-table")]
        )
        # Renamed in Python only: Meta.db_table pins the table name.
        self.assertEqual(_lint(migrations.RenameModel("Owner", "Holder")), [])
        # The table keeps its name, but widget_tags.widget_id would be renamed.
        self.assertEqual(
            _lint(migrations.RenameModel("Widget", "Gizmo")), [("0", "rename-table")]
        )
        # Renamed in Python only: the column keeps its name.
        keep = migrations.AlterField(
            "widget", "code", models.CharField(max_length=32, db_column="code")
        )
        self.assertEqual(_lint(keep, migrations.RenameField("widget", "code", "sku")), [])
        move = migrations.AlterField(
            "widget", "code", models.CharField(max_length=32, db_column="sku")
        )
        self.assertEqual(_lint(move), [("0", "rename-column")])
        self.assertEqual(
            _sql("alter table widget rename code to sku"), [("0", "rename-column")]
        )
        self.assertEqual(
            _sql("ALTER TABLE widget RENAME TO gizmo"), [("0", "rename-table")]
        )
        self.assertEqual(_sql("ALTER TABLE widget RENAME CONSTRAINT a TO b"), [])

    def test_a_state_only_rename_does_not_hide_a_released_table(self) -> None:
        rename = migrations.SeparateDatabaseAndState(
            state_operations=[migrations.AlterModelTable("widget", "gizmo")]
        )
        self.assertEqual(_lint(rename, ADD_ACTIVE), [("1", "add-not-null")])

    def test_alterfield_that_retargets_a_many_to_many(self) -> None:
        """The auto table keeps its name; its tag_id column becomes owner_id."""
        retarget = migrations.AlterField(
            "widget", "tags", models.ManyToManyField("probe.Owner")
        )
        self.assertEqual(_lint(retarget), [("0", "rename-column")])
        renamed = migrations.AlterField(
            "widget",
            "tags",
            models.ManyToManyField("probe.Tag", db_table="widget_labels"),
        )
        self.assertEqual(_lint(renamed), [("0", "rename-table")])
        same = migrations.AlterField(
            "widget", "tags", models.ManyToManyField("probe.Tag", blank=True)
        )
        self.assertEqual(_lint(same), [])

    # -- types --
    def test_type_changes(self) -> None:
        narrow = migrations.AlterField("widget", "name", models.CharField(max_length=16))
        self.assertEqual(_lint(narrow), [("0", "alter-column-type")])
        retype = migrations.AlterField("widget", "weight", models.CharField(max_length=8))
        self.assertEqual(_lint(retype), [("0", "alter-column-type")])
        for wider in (models.CharField(max_length=255), models.TextField()):
            self.assertEqual(_lint(migrations.AlterField("widget", "name", wider)), [])
        cosmetic = migrations.AlterField(
            "widget", "name", models.CharField(max_length=64, help_text="shown in lists")
        )
        self.assertEqual(_lint(cosmetic), [])
        self.assertEqual(
            _sql(
                "ALTER TABLE widget ALTER weight SET DATA TYPE bigint USING weight::bigint"
            ),
            [("0", "alter-column-type")],
        )

    def test_alterfield_that_drops_the_identity_default(self) -> None:
        """BigAutoField to BigIntegerField keeps bigint and drops the identity."""
        plain_key = migrations.AlterField(
            "widget", "id", models.BigIntegerField(primary_key=True)
        )
        self.assertEqual(_lint(plain_key), [("0", "alter-column-type")])

    # -- constraints --
    def test_unique_and_constraints(self) -> None:
        unique = migrations.AlterField(
            "widget", "code", models.CharField(max_length=32, unique=True)
        )
        self.assertEqual(_lint(unique), [("0", "add-unique")])
        constraint = migrations.AddConstraint(
            "widget", models.UniqueConstraint(fields=["name", "code"], name="w_uq")
        )
        self.assertEqual(_lint(constraint), [("0", "add-unique")])
        together = migrations.AlterUniqueTogether("widget", {("name", "code")})
        self.assertEqual(_lint(together), [("0", "add-unique")])
        check = migrations.AddConstraint(
            "widget", models.CheckConstraint(check=models.Q(weight__gte=0), name="w_ck")
        )
        self.assertEqual(_lint(check), [("0", "add-constraint")])
        to_foreign_key = migrations.AlterField(
            "widget",
            "weight",
            models.ForeignKey(
                "probe.Owner", models.CASCADE, db_column="weight", db_index=False
            ),
        )
        self.assertEqual(
            _lint(to_foreign_key), [("0", "alter-column-type"), ("0", "add-constraint")]
        )
        serial = migrations.AddField(
            "widget", "serial", models.CharField(default="", max_length=8, unique=True)
        )
        self.assertEqual(_lint(serial), [("0", "add-not-null"), ("0", "add-unique")])

    def test_alterfield_that_adds_a_check_constraint(self) -> None:
        """IntegerField to PositiveIntegerField keeps integer and adds CHECK (>= 0)."""
        positive = migrations.AlterField(
            "widget", "weight", models.PositiveIntegerField(default=0)
        )
        self.assertEqual(_lint(positive), [("0", "add-constraint")])

    def test_alterfield_that_points_a_foreign_key_at_another_table(self) -> None:
        retarget = migrations.AlterField(
            "widget", "owner", models.ForeignKey("probe.Tag", models.CASCADE, null=True)
        )
        self.assertEqual(_lint(retarget), [("0", "add-constraint")])
        loose = migrations.AlterField(
            "widget",
            "owner",
            models.ForeignKey(
                "probe.Owner", models.CASCADE, null=True, db_constraint=False
            ),
        )
        tight = migrations.AlterField(
            "widget", "owner", models.ForeignKey("probe.Owner", models.CASCADE, null=True)
        )
        self.assertEqual(_lint(loose, tight), [("1", "add-constraint")])

    def test_runsql_table_constraint_without_the_constraint_keyword(self) -> None:
        self.assertEqual(
            _sql("ALTER TABLE widget ADD UNIQUE (code)"), [("0", "add-unique")]
        )
        self.assertEqual(
            _sql("ALTER TABLE widget ADD PRIMARY KEY (code)"), [("0", "add-unique")]
        )
        for constraint in (
            "CHECK (weight >= 0)",
            "FOREIGN KEY (weight) REFERENCES owner (id)",
            "EXCLUDE USING gist (name WITH =)",
            "CONSTRAINT w_ck CHECK (code <> 'UNIQUE')",
        ):
            with self.subTest(constraint):
                self.assertEqual(
                    _sql(f"ALTER TABLE widget ADD {constraint}"),
                    [("0", "add-constraint")],
                )
        self.assertEqual(
            _sql("ALTER TABLE widget ADD CONSTRAINT w_uq UNIQUE (name, code)"),
            [("0", "add-unique")],
        )
        self.assertEqual(_sql("ALTER TABLE widget VALIDATE CONSTRAINT w_ck"), [])
        self.assertEqual(
            _sql("ALTER TABLE widget DROP CONSTRAINT w_uq CASCADE"),
            [("0", "drop-unique")],
        )
        # Not a column called "constraint" dropped with RESTRICT.
        self.assertEqual(
            _sql("ALTER TABLE widget DROP CONSTRAINT restrict"), [("0", "drop-unique")]
        )

    def test_dropping_a_unique_constraint(self) -> None:
        """Previous-release code that names it in ON CONFLICT then fails."""
        released = _released(
            migrations.AlterUniqueTogether("widget", {("name", "code")}),
            migrations.AddConstraint(
                "widget", models.UniqueConstraint(fields=["code"], name="w_code_uq")
            ),
            migrations.AddConstraint(
                "widget",
                models.CheckConstraint(check=models.Q(weight__gte=0), name="w_ck"),
            ),
            migrations.AlterField(
                "widget", "name", models.CharField(max_length=64, unique=True)
            ),
        )
        for label, operation in (
            (
                "unique_together set removed",
                migrations.AlterUniqueTogether("widget", set()),
            ),
            ("RemoveConstraint", migrations.RemoveConstraint("widget", "w_code_uq")),
            (
                "unique=True dropped",
                migrations.AlterField("widget", "name", models.CharField(max_length=64)),
            ),
            (
                "DROP CONSTRAINT",
                migrations.RunSQL("ALTER TABLE widget DROP CONSTRAINT w_code_uq"),
            ),
        ):
            with self.subTest(label):
                self.assertEqual(
                    _lint(operation, released=released), [("0", "drop-unique")]
                )
        not_unique = migrations.RemoveConstraint("widget", "w_ck")
        self.assertEqual(_lint(not_unique, released=released), [])
        indexed = _released(migrations.AlterIndexTogether("widget", {("name", "code")}))
        unindex = migrations.AlterIndexTogether("widget", set())
        self.assertEqual(_lint(unindex, released=indexed), [])
        swap = migrations.AlterUniqueTogether("widget", {("name", "note")})
        self.assertEqual(
            _lint(swap, released=released), [("0", "drop-unique"), ("0", "add-unique")]
        )

    # -- indexes --
    def test_indexes(self) -> None:
        index = models.Index(fields=["name"], name="w_name_idx")
        self.assertEqual(
            _lint(migrations.AddIndex("widget", index)), [("0", "blocking-index")]
        )
        self.assertEqual(_lint(AddIndexConcurrently("widget", index), atomic=False), [])
        self.assertEqual(
            _lint(migrations.AlterIndexTogether("widget", {("name", "code")})),
            [("0", "blocking-index")],
        )
        indexed = migrations.AlterField(
            "widget", "code", models.CharField(max_length=32, db_index=True)
        )
        self.assertEqual(_lint(indexed), [("0", "blocking-index")])
        self.assertEqual(
            _sql("create index w_name_idx on widget (name)"), [("0", "blocking-index")]
        )
        self.assertEqual(
            _sql("CREATE INDEX CONCURRENTLY IF NOT EXISTS w_name_idx ON widget (name)"),
            [],
        )
        self.assertEqual(
            _sql("CREATE UNIQUE INDEX CONCURRENTLY w_name_uq ON widget (name)"),
            [("0", "add-unique")],
        )
        foreign_key = migrations.AddField(
            "widget",
            "keeper",
            models.ForeignKey("probe.Owner", models.CASCADE, null=True),
        )
        self.assertEqual(_lint(foreign_key), [("0", "implicit-index")])
        unconstrained = migrations.AddField(
            "widget",
            "keeper",
            models.ForeignKey(
                "probe.Owner",
                models.CASCADE,
                null=True,
                db_constraint=False,
                db_index=False,
            ),
        )
        self.assertEqual(_lint(unconstrained), [])
        unindexed = migrations.AddField(
            "widget",
            "keeper",
            models.ForeignKey("probe.Owner", models.CASCADE, null=True, db_index=False),
        )
        self.assertEqual(_lint(unindexed), [("0", "implicit-index")])
        unique = migrations.AddField(
            "widget", "token", models.CharField(max_length=8, null=True, unique=True)
        )
        self.assertEqual(_lint(unique), [("0", "implicit-index")])
        indexed_column = migrations.AddField(
            "widget", "batch", models.IntegerField(null=True, db_index=True)
        )
        self.assertEqual(_lint(indexed_column), [("0", "implicit-index")])

    def test_an_index_gained_by_a_column_of_this_release(self) -> None:
        """The column is new, but the build still blocks writes to the released table."""
        sku = migrations.AddField(
            "widget", "sku", models.CharField(max_length=8, null=True)
        )
        unique = migrations.AlterField(
            "widget", "sku", models.CharField(max_length=8, null=True, unique=True)
        )
        batch = migrations.AddField("widget", "batch", models.IntegerField(null=True))
        indexed = migrations.AlterField(
            "widget", "batch", models.IntegerField(null=True, db_index=True)
        )
        self.assertEqual(
            _lint(sku, unique, batch, indexed),
            [("1", "blocking-index"), ("3", "blocking-index")],
        )
        wider = migrations.AlterField(
            "widget", "sku", models.CharField(max_length=16, null=True)
        )
        self.assertEqual(_lint(sku, wider), [])

    # -- data and raw SQL --
    def test_data_migrations_and_raw_sql(self) -> None:
        def backfill(apps, schema_editor):  # pragma: no cover - never run
            pass

        self.assertEqual(
            _lint(migrations.RunPython(backfill, migrations.RunPython.noop)),
            [("0", "data-migration")],
        )
        self.assertEqual(_lint(migrations.RunPython(migrations.RunPython.noop)), [])
        self.assertEqual(
            _sql("update widget set weight = 0 where weight is null"),
            [("0", "data-migration")],
        )
        self.assertEqual(
            _sql("CREATE RULE r AS ON UPDATE TO widget DO INSTEAD NOTHING"),
            [("0", "raw-sql")],
        )
        self.assertEqual(
            _sql("ALTER TABLE widget ALTER COLUMN code DROP DEFAULT"), [("0", "raw-sql")]
        )
        self.assertEqual(
            _sql("ALTER TABLE widget ENABLE ROW LEVEL SECURITY"), [("0", "raw-sql")]
        )
        for harmless in (
            "CREATE EXTENSION IF NOT EXISTS pg_trgm",
            "COMMENT ON TABLE widget IS 'things; and more'",
            "SET LOCAL lock_timeout = '5s'",
            "SET statement_timeout = 0",
        ):
            with self.subTest(harmless):
                self.assertEqual(_sql(harmless), [])

    def test_runsql_is_read_in_every_form_django_accepts(self) -> None:
        drop = [("0", "drop-column")]
        for sql in (
            '  alter   TABLE \n\t"widget"  /* why */ drop  -- soon\n column "code" ;',
            ["ALTER TABLE widget DROP COLUMN code"],
            [("ALTER TABLE widget DROP COLUMN code", None)],
            ("ALTER TABLE widget DROP COLUMN code",),
            ("COMMENT ON TABLE widget IS 'x'", "ALTER TABLE widget DROP COLUMN code"),
        ):
            with self.subTest(sql=sql):
                self.assertEqual(_lint(migrations.RunSQL(sql)), drop)
        both = migrations.RunSQL(["ALTER TABLE widget DROP COLUMN code", "SELECT 1"])
        self.assertEqual(_lint(both), [("0", "drop-column"), ("0", "raw-sql")])
        self.assertEqual(_lint(migrations.RunSQL(migrations.RunSQL.noop)), [])

    def test_a_long_statement_is_shortened_in_the_message(self) -> None:
        statement = f"UPDATE widget SET note = '{'x' * 200}'"
        new = _migration("0002_new", [migrations.RunSQL(statement)])
        [finding] = compat.lint([_released(), new], RELEASED)
        self.assertEqual(finding.detail, f"RunSQL: {statement[:87]}...")
        short = "UPDATE widget SET note = 'x'"
        new = _migration("0002_new", [migrations.RunSQL(short)])
        self.assertEqual(
            compat.lint([_released(), new], RELEASED)[0].detail, f"RunSQL: {short}"
        )

    def test_a_do_block_may_only_read_and_raise(self) -> None:
        check = (
            "DO $$ BEGIN IF %s THEN RAISE EXCEPTION 'run DROP INDEX x'; END IF; END $$;"
        )
        self.assertEqual(_sql(check % "false"), [])
        self.assertEqual(
            _sql("DO $$ BEGIN EXECUTE 'DROP TABLE widget'; END $$"),
            [("0", "unclassified-drop")],
        )
        self.assertEqual(
            _sql("DO $$ BEGIN ALTER TABLE widget DROP COLUMN note; END $$"),
            [("0", "unclassified-drop")],
        )
        for write in (
            "ALTER TABLE widget RENAME TO gizmo",
            "CREATE INDEX w_name_idx ON widget (name)",
            "DROP TABLE widget",
            "UPDATE widget SET weight = 0",
            "INSERT INTO widget (name) VALUES (1)",
            "DELETE FROM widget",
            "TRUNCATE widget",
            "EXECUTE format(%L, 1)",
            "PERFORM tidy()",
            "CALL tidy()",
            "GRANT SELECT ON widget TO PUBLIC",
            "REVOKE SELECT ON widget FROM PUBLIC",
        ):
            with self.subTest(write):
                rule = "unclassified-drop" if "DROP TABLE" in write or "RENAME" in write else "raw-sql"
                self.assertEqual(_sql(f"DO $$ BEGIN {write}; END $$"), [("0", rule)])
        # The body is code even when it is written as a quoted string.
        self.assertEqual(
            _sql("DO 'BEGIN ALTER TABLE widget DROP COLUMN note; END'"),
            [("0", "unclassified-drop")],
        )

    def test_runsql_data_change_on_a_table_of_this_release(self) -> None:
        """The previous release has no rows there to read."""
        for statement in (
            "INSERT INTO probe_gadget (label) VALUES ('a')",
            'insert into public."probe_gadget" (label) select name from widget',
            "UPDATE ONLY probe_gadget SET label = 'b'",
            "DELETE FROM probe_gadget WHERE label = 'b'",
        ):
            with self.subTest(statement):
                self.assertEqual(_lint(GADGET, migrations.RunSQL(statement)), [])
        for statement in (
            "INSERT INTO widget (name) SELECT label FROM probe_gadget",
            "TRUNCATE probe_gadget, widget",
            "WITH gone AS (DELETE FROM widget RETURNING *) INSERT INTO probe_gadget SELECT 1",
        ):
            with self.subTest(statement):
                self.assertEqual(
                    _lint(GADGET, migrations.RunSQL(statement)), [("1", "data-migration")]
                )

    def test_runsql_on_a_table_no_model_declares(self) -> None:
        """Another service's table, or one left behind by a state-only DeleteModel."""
        for statement in (
            "ALTER TABLE stranger ADD COLUMN tier integer NOT NULL",
            "ALTER TABLE stranger RENAME COLUMN name TO title",
            "ALTER TABLE stranger RENAME TO outsider",
            "ALTER TABLE stranger ALTER COLUMN name TYPE integer USING 0",
            "ALTER TABLE stranger ALTER COLUMN name SET NOT NULL",
            "ALTER TABLE stranger ADD CONSTRAINT u UNIQUE (name)",
            "ALTER TABLE stranger DROP CONSTRAINT u",
            "CREATE UNIQUE INDEX u ON stranger (name)",
            "CREATE INDEX CONCURRENTLY i ON stranger (name)",
        ):
            with self.subTest(statement):
                self.assertEqual(_sql(statement), [("0", "raw-sql")])
        self.assertEqual(
            _sql("ALTER TABLE stranger DROP COLUMN name"), [("0", "contract-drop")]
        )

    def test_runsql_bracket_inside_a_string_does_not_hide_the_next_action(self) -> None:
        statement = "ALTER TABLE widget ALTER COLUMN code SET DEFAULT 'n/a (unset', DROP COLUMN note"
        self.assertEqual(_sql(statement), [("0", "drop-column")])
        dollars = "ALTER TABLE widget ALTER COLUMN code SET DEFAULT '$$', DROP COLUMN note, ALTER COLUMN name SET DEFAULT '$$'"
        self.assertEqual(_sql(dollars), [("0", "drop-column")])

    def test_runsql_with_a_backslash_escape_is_not_trusted(self) -> None:
        """E'it\\'s' ends where the guard does not expect, hiding the ALTER TABLE."""
        block = r"""
            DO $$
            BEGIN
                RAISE NOTICE E'widget: it\'s being tidied';
                ALTER TABLE widget DROP COLUMN note;
                RAISE NOTICE 'done';
            END $$
        """
        self.assertEqual(_sql(block), [("0", "unclassified-drop")])

    def test_runsql_that_the_splitter_left_joined_is_not_trusted(self) -> None:
        """sqlparse does not split after a CREATE TABLE with a column named begin."""
        joined = """
            CREATE TABLE probe_window (id bigint PRIMARY KEY, begin timestamptz, finish timestamptz);
            ALTER TABLE widget DROP COLUMN note;
        """
        # It drops a column, so it cannot be waived as raw-sql.
        self.assertEqual(_sql(joined), [("0", "unclassified-drop")])
        separate = "COMMENT ON TABLE widget IS 'x'; ALTER TABLE widget DROP COLUMN note"
        self.assertEqual(_sql(separate), [("0", "drop-column")])

    def test_sql_the_guard_cannot_read_is_a_drop_when_it_drops_or_renames(
        self,
    ) -> None:
        """Waivable raw-sql would otherwise clear a drop or rename that NEVER_WAIVED
        exists to stop."""
        for statement, rule in (
            # An ALTER TABLE action it does not know.
            ("ALTER TABLE widget DROP COLUMN E'code'", "unclassified-drop"),
            ("ALTER TABLE widget RENAME code TO E'sku'", "unclassified-drop"),
            ("ALTER TABLE widget * DROP note", "unclassified-drop"),
            ("ALTER TABLE widget SET SCHEMA archive", "unclassified-drop"),
            ("ALTER TABLE widget RENAME COLUMN code TO sku TO x", "unclassified-drop"),
            ("ALTER TABLE widget OWNER TO someone", "raw-sql"),
            # A backslash escape: the guard cannot tell where the string ends.
            ("UPDATE widget SET code = E'a\\'b'", "raw-sql"),
            # A body the splitter leaves as one statement.
            ("DO $$ BEGIN ALTER TABLE widget RENAME code TO sku; END $$", "unclassified-drop"),
            ("DO $$ BEGIN DROP TABLE widget; END $$", "unclassified-drop"),
            ("DO $$ BEGIN UPDATE widget SET code = 'x'; END $$", "raw-sql"),
            # COLUMN is optional, and case does not matter.
            ("DO $$ BEGIN ALTER TABLE widget DROP note; END $$", "unclassified-drop"),
            ("do $$ begin alter table widget drop column note; end $$", "unclassified-drop"),
            # CASCADE drops the tables, columns or column defaults that use what it drops.
            ("DROP TYPE status_enum CASCADE", "unclassified-drop"),
            ("DROP SEQUENCE widget_id_seq CASCADE", "unclassified-drop"),
            ("DROP SCHEMA legacy CASCADE", "unclassified-drop"),
            ("ALTER TYPE address DROP ATTRIBUTE zip CASCADE", "unclassified-drop"),
            # Other objects, renamed or dropped without CASCADE: waivable.
            ("DROP TYPE status_enum", "raw-sql"),
            ("DROP FUNCTION tidy()", "raw-sql"),
            ("DROP PROCEDURE tidy", "raw-sql"),
            ("DROP TRIGGER tidy_on_save ON widget", "raw-sql"),
            ("DROP VIEW widget_view", "raw-sql"),
            ("DROP MATERIALIZED VIEW widget_totals", "raw-sql"),
            ("DROP SEQUENCE widget_id_seq", "raw-sql"),
            ("DROP DOMAIN code_text", "raw-sql"),
            ("ALTER SEQUENCE widget_id_seq RENAME TO widget_seq", "raw-sql"),
            ("ALTER SEQUENCE IF EXISTS public.widget_id_seq RENAME TO widget_seq", "raw-sql"),
            ("ALTER VIEW widget_view RENAME TO gadget_view", "raw-sql"),
            ("ALTER MATERIALIZED VIEW widget_totals RENAME TO totals", "raw-sql"),
            ("ALTER TRIGGER tidy_on_save ON widget RENAME TO tidy", "raw-sql"),
            ("ALTER FUNCTION tidy(integer, text) RENAME TO tidy_up", "raw-sql"),
            ("ALTER PROCEDURE tidy() RENAME TO tidy_up", "raw-sql"),
            ("ALTER TYPE status_enum RENAME TO status_kind", "raw-sql"),
            ("ALTER DOMAIN code_text RENAME TO sku_text", "raw-sql"),
            # Only the whole statement: what follows a rename is not exempt.
            ("ALTER SEQUENCE widget_id_seq RENAME TO widget_seq, DROP COLUMN code", "unclassified-drop"),
            # A table name the guard cannot parse.
            ("ALTER TABLE db.public.widget RENAME TO gadget", "unclassified-drop"),
            # Postgres lets ALTER INDEX rename a table, and ALTER VIEW a table's column.
            ("ALTER INDEX widget RENAME TO gadget", "unclassified-drop"),
            ("ALTER INDEX widget_code_idx RENAME TO widget_sku_idx", "unclassified-drop"),
            ("ALTER VIEW widget RENAME COLUMN code TO sku", "unclassified-drop"),
            ("ALTER MATERIALIZED VIEW widget RENAME COLUMN code TO sku", "unclassified-drop"),
            # Only RENAME TO is exempt, and a move (SET SCHEMA) is not a rename.
            ("ALTER TYPE status_enum RENAME VALUE 'a' TO 'b'", "unclassified-drop"),
            ("ALTER TYPE address RENAME ATTRIBUTE a TO b CASCADE", "unclassified-drop"),
            ("ALTER FUNCTION tidy() SET SCHEMA archive", "unclassified-drop"),
            ("ALTER SEQUENCE widget_id_seq SET SCHEMA archive", "unclassified-drop"),
            # Text the guard could not split: an exempt start does not cover the rest.
            (
                "ALTER TYPE st ADD VALUE 'a\\'; ALTER TABLE widget RENAME COLUMN code "
                "TO sku; SELECT '\\'",
                "unclassified-drop",
            ),
            (
                "ALTER TYPE st RENAME VALUE 'a\\' TO 'b'; DROP TABLE widget; SELECT '\\'",
                "unclassified-drop",
            ),
            ("DROP VIEW v WITH 'a\\'; DROP TABLE widget; SELECT '\\'", "unclassified-drop"),
            ("ALTER TABLE widget RENAME COLUMN code TO E'a\\'b'", "unclassified-drop"),
            ("DROP TABLE E'w\\'x'", "unclassified-drop"),
        ):
            with self.subTest(statement):
                self.assertEqual(_sql(statement), [("0", rule)])

    def test_a_raw_sql_rename_of_a_column_released_code_does_not_know(self) -> None:
        """Only a column of the released model breaks the previous release."""
        # Every column of a released auto-created many-to-many table is used.
        self.assertEqual(
            _sql("ALTER TABLE widget_tags RENAME COLUMN tag_id TO label_id"),
            [("0", "rename-column")],
        )
        self.assertEqual(
            _sql("ALTER TABLE widget_tags DROP COLUMN tag_id"), [("0", "drop-column")]
        )
        self.assertEqual(
            _sql("ALTER TABLE widget_tags ALTER COLUMN tag_id TYPE integer"),
            [("0", "alter-column-type")],
        )
        # Already NOT NULL: not a column this release added.
        self.assertEqual(
            _sql("ALTER TABLE widget_tags ALTER COLUMN tag_id SET NOT NULL"), []
        )
        # A column this release adds to that table is not one Django created there.
        added = "ALTER TABLE widget_tags ADD COLUMN note text"
        self.assertEqual(
            _lint(
                migrations.RunSQL(
                    [added, "ALTER TABLE widget_tags ALTER COLUMN note SET NOT NULL"]
                )
            ),
            [("0", "add-not-null")],
        )
        self.assertEqual(
            _lint(
                migrations.RunSQL(
                    [added, "ALTER TABLE widget_tags ALTER COLUMN note TYPE varchar"]
                )
            ),
            [],
        )
        self.assertEqual(
            _sql("ALTER TABLE widget_tags ALTER COLUMN id TYPE bigint"),
            [("0", "alter-column-type")],
        )
        self.assertEqual(
            _sql("ALTER TABLE widget_tags RENAME COLUMN widget_id TO item_id"),
            [("0", "rename-column")],
        )
        # A many-to-many to its own model: Django names the columns from_ and to_.
        released = _released(
            migrations.AddField("widget", "parts", models.ManyToManyField("probe.Widget"))
        )
        for column, rule in (
            ("from_widget_id", "rename-column"),
            ("to_widget_id", "rename-column"),
            ("widget_id", "contract-drop"),
        ):
            with self.subTest(column):
                rename = migrations.RunSQL(
                    f"ALTER TABLE widget_parts RENAME COLUMN {column} TO x"
                )
                self.assertEqual(_lint(rename, released=released), [("0", rule)])
                drop = migrations.RunSQL(f"ALTER TABLE widget_parts DROP COLUMN {column}")
                dropped = "drop-column" if rule == "rename-column" else rule
                self.assertEqual(_lint(drop, released=released), [("0", dropped)])
        self.assertEqual(
            _sql('ALTER TABLE widget RENAME COLUMN "code" TO sku'),
            [("0", "rename-column")],
        )
        # Released code no longer declares it: waivable, as a drop would be.
        released = _released(
            migrations.SeparateDatabaseAndState(
                state_operations=[migrations.RemoveField("widget", "code")]
            )
        )
        rename = migrations.RunSQL("ALTER TABLE widget RENAME code TO old_code")
        self.assertEqual(_lint(rename, released=released), [("0", "contract-drop")])
        # A column this release added: nothing to break.
        add = migrations.AddField(
            "widget", "draft", models.CharField(max_length=8, null=True)
        )
        self.assertEqual(
            _lint(add, migrations.RunSQL("ALTER TABLE widget RENAME draft TO note")),
            [],
        )

    def test_database_operations_are_checked(self) -> None:
        split = migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL("ALTER TABLE widget DROP COLUMN code")
            ],
            state_operations=[migrations.RemoveField("widget", "code")],
        )
        self.assertEqual(_lint(split), [("0.db.0", "drop-column")])
        # The same split with Django operations on both sides: the database side
        # works on its own copy of the state, so the state side still finds the field.
        both = migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RemoveField("widget", "note")],
            state_operations=[migrations.RemoveField("widget", "note")],
        )
        self.assertEqual(_lint(both), [("0.db.0", "drop-column")])

    # -- edge cases: state-only fields, raw SQL details, renames, settings --
    def test_a_state_only_addfield_does_not_make_a_released_column_new(self) -> None:
        """A foreign key detached state-only keeps its column; the column is released."""
        detach = migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RemoveField("widget", "owner"),
                migrations.AddField(
                    "widget", "owner_id", models.BigIntegerField(null=True)
                ),
            ]
        )
        for label, operation, finding in (
            ("RemoveField", migrations.RemoveField("widget", "owner_id"), "drop-column"),
            (
                "AlterField",
                migrations.AlterField(
                    "widget", "owner_id", models.CharField(max_length=8, null=True)
                ),
                "alter-column-type",
            ),
            (
                "RenameField",
                migrations.RenameField("widget", "owner_id", "keeper_id"),
                "rename-column",
            ),
            (
                "RunSQL",
                migrations.RunSQL("ALTER TABLE widget DROP COLUMN owner_id"),
                "drop-column",
            ),
        ):
            with self.subTest(label):
                # The detach also leaves the foreign key constraint behind.
                self.assertEqual(
                    _lint(detach, operation),
                    [("0", "state-drop-foreign-key"), ("1", finding)],
                )
        # A state-only RemoveField taken back later in the release.
        forget = migrations.SeparateDatabaseAndState(
            state_operations=[migrations.RemoveField("widget", "note")]
        )
        recall = migrations.RunSQL(
            migrations.RunSQL.noop,
            state_operations=[
                migrations.AddField("widget", "note", models.TextField(null=True))
            ],
        )
        self.assertEqual(
            _lint(forget, recall, migrations.RemoveField("widget", "note")),
            [("2", "drop-column")],
        )
        labels = migrations.AddField(
            "widget", "labels", models.ManyToManyField("probe.Tag", related_name="+")
        )
        self.assertEqual(_lint(labels, migrations.RemoveField("widget", "labels")), [])
        # A many-to-many is its own new table, even under the name of an old column.
        note = migrations.AddField("widget", "note", models.ManyToManyField("probe.Tag"))
        self.assertEqual(
            _lint(forget, note, migrations.RemoveField("widget", "note")), []
        )
        # A column that a new migration did create stays exempt, by either name.
        size = migrations.AddField("widget", "size", models.IntegerField(null=True))
        for drop in (
            migrations.RemoveField("widget", "size"),
            migrations.RunSQL("ALTER TABLE widget DROP COLUMN size"),
        ):
            self.assertEqual(_lint(size, drop), [])

    def test_new_fields_are_followed_through_renames(self) -> None:
        size = migrations.AddField("owner", "size", models.IntegerField(null=True))
        self.assertEqual(
            _lint(
                size,
                migrations.RenameModel("Owner", "Holder"),
                migrations.RemoveField("holder", "size"),
            ),
            [],
        )
        self.assertEqual(
            _lint(
                size,
                migrations.RenameField("owner", "size", "bulk"),
                migrations.RemoveField("owner", "bulk"),
            ),
            [],
        )

    def test_runsql_drop_index(self) -> None:
        """It names no table and does not say whether the index is unique."""
        drop = "DROP INDEX CONCURRENTLY IF EXISTS w_idx"
        self.assertEqual(_sql(drop), [("0", "drop-unique")])
        self.assertEqual(_sql("DROP INDEX public.w_idx CASCADE"), [("0", "drop-unique")])
        self.assertEqual(
            _sql("DROP INDEX w_idx, w_other"),
            [("0", "drop-unique"), ("0", "drop-unique")],
        )
        self.assertEqual(_sql("DROP INDEX (w_idx)"), [("0", "raw-sql")])
        new = _migration("0002_new", [migrations.RunSQL(drop)])
        [finding] = compat.lint([_released(), new], RELEASED)
        self.assertEqual(
            finding.detail,
            f"RunSQL: {drop} (the guard cannot tell whether the index is unique)",
        )
        # The house pattern: clear an interrupted build, then build it again.
        build = "CREATE INDEX CONCURRENTLY IF NOT EXISTS w_idx ON widget (name)"
        self.assertEqual(_lint(migrations.RunSQL([drop, build]), atomic=False), [])
        self.assertEqual(
            _lint(migrations.RunSQL(drop), migrations.RunSQL(build), atomic=False), []
        )
        index = models.Index(fields=["name"], name="w_idx")
        again = migrations.SeparateDatabaseAndState(
            database_operations=[AddIndexConcurrently("widget", index)],
            state_operations=[migrations.AddIndex("widget", index)],
        )
        self.assertEqual(_lint(migrations.RunSQL(drop), again, atomic=False), [])
        self.assertEqual(_sql("CREATE INDEX CONCURRENTLY ON widget (name)"), [])
        # A released migration built that name, maybe as a unique index: the drop
        # removes it, whatever is built after.
        uq = migrations.RunSQL("CREATE UNIQUE INDEX w_idx ON widget (code)")
        self.assertEqual(
            _lint(migrations.RunSQL([drop, build]), atomic=False, released=_released(uq)),
            [("0", "drop-unique")],
        )
        # Built under another name: not that pattern.
        other = "CREATE INDEX CONCURRENTLY w_other ON widget (name)"
        self.assertEqual(
            _lint(migrations.RunSQL([other, drop]), atomic=False), [("0", "drop-unique")]
        )
        # An index this release built is the release's own to drop.
        self.assertEqual(_lint(migrations.RunSQL([build, drop]), atomic=False), [])
        self.assertEqual(
            _lint(AddIndexConcurrently("widget", index), migrations.RunSQL(drop)), []
        )
        # A state-only AddIndex builds nothing: the name may be a released unique index.
        adopt = migrations.SeparateDatabaseAndState(
            state_operations=[migrations.AddIndex("widget", index)]
        )
        self.assertEqual(_lint(adopt, migrations.RunSQL(drop)), [("1", "drop-unique")])
        # Meta.indexes of the previous release's models are never unique.
        released = _released(migrations.AddIndex("widget", index))
        self.assertEqual(_lint(migrations.RunSQL(drop), released=released), [])

    def test_alterfield_that_points_a_foreign_key_at_another_column(self) -> None:
        """to_field: Django drops the constraint and adds one on the other column."""
        released = _released(
            migrations.AddField(
                "owner", "alt", models.BigIntegerField(null=True, unique=True)
            )
        )

        def owner(**options):
            key = models.ForeignKey("probe.Owner", models.CASCADE, null=True, **options)
            return migrations.AlterField("widget", "owner", key)

        self.assertEqual(
            _lint(owner(to_field="alt"), released=released), [("0", "add-constraint")]
        )
        # The primary key, named or not, is the column it points at already.
        self.assertEqual(_lint(owner(to_field="id"), released=released), [])
        depot = migrations.CreateModel(
            "Depot", [("code", models.CharField(max_length=8, primary_key=True))]
        )

        def depot_key(**options):
            return models.ForeignKey("probe.Depot", models.CASCADE, null=True, **options)

        with_depot = _released(depot, migrations.AddField("widget", "depot", depot_key()))
        named = migrations.AlterField("widget", "depot", depot_key(to_field="code"))
        self.assertEqual(_lint(named, released=with_depot), [])
        self.assertEqual(_lint(owner(related_name="widgets"), released=released), [])

    def test_runsql_add_column_definition(self) -> None:
        add = "ALTER TABLE widget ADD COLUMN"
        # pgAdmin spelling: the quoted name "default" is not a DEFAULT.
        self.assertEqual(
            _sql(
                f'{add} region character varying(50) COLLATE pg_catalog."default" NOT NULL'
            ),
            [("0", "add-not-null")],
        )
        self.assertEqual(_sql(f'{add} "default" integer'), [])
        self.assertEqual(_sql(f'{add} "not null" integer'), [])
        # A column constraint can name a column the previous release writes.
        self.assertEqual(
            _sql(f"{add} discount integer CHECK (weight > 0)"), [("0", "add-constraint")]
        )
        self.assertEqual(
            _sql(f"{add} size integer NOT NULL DEFAULT 0 CHECK (size >= 0)"),
            [("0", "add-constraint")],
        )
        self.assertEqual(_sql(f"{add} kind text DEFAULT 'CHECK (x)'"), [])
        # Every INSERT of the previous release gets the same default.
        for unique in ("UNIQUE", "PRIMARY KEY"):
            with self.subTest(unique):
                self.assertEqual(
                    _sql(f"{add} serial integer NOT NULL DEFAULT 0 {unique}"),
                    [("0", "add-unique")],
                )
        # Without NOT NULL too: a constant default from this or a later statement gives
        # every INSERT of the previous release the same value.
        for definition in (
            "token text UNIQUE",
            "token text DEFAULT 'legacy' UNIQUE",
            "token text CONSTRAINT widget_token_key UNIQUE",
            "token text unique",
        ):
            with self.subTest(definition):
                self.assertEqual(_sql(f"{add} {definition}"), [("0", "add-unique")])
        # A primary key is NOT NULL without saying so: with no default, old INSERTs fail.
        for definition in (
            "token integer PRIMARY KEY",
            "token integer primary key",
            "token integer PRIMARY\n  KEY",
        ):
            with self.subTest(definition):
                self.assertEqual(
                    _sql(f"{add} {definition}"),
                    [("0", "add-not-null"), ("0", "add-unique")],
                )
        self.assertEqual(
            _sql(f"{add} token integer PRIMARY KEY DEFAULT 0"), [("0", "add-unique")]
        )
        self.assertEqual(_sql(f"{add} token text DEFAULT 'UNIQUE'"), [])
        for definition in (
            "token text DEFAULT make_unique_token()",
            "token text DEFAULT nonunique()",
            "token text DEFAULT uniqueness()",
        ):
            with self.subTest(definition):
                self.assertEqual(_sql(f"{add} {definition}"), [])
        # A default set later in the release is the case the nullable rule is for.
        later = migrations.RunSQL(
            [f"{add} token text UNIQUE", "ALTER TABLE widget ALTER COLUMN token SET DEFAULT 'x'"]
        )
        self.assertEqual(_lint(later), [("0", "add-unique")])
        # The add-unique finding of a new column says why it is reported.
        def detail(statement: str, rule: str) -> str:
            new = _migration("0002_new", [migrations.RunSQL(statement)])
            findings = compat.lint([_released(), new], RELEASED)
            return next(f.detail for f in findings if f.rule == rule)

        # Nullable or NOT NULL, with a default or without one.
        for definition in (
            "token text UNIQUE",
            "token text DEFAULT 'legacy' UNIQUE",
            "token text NOT NULL UNIQUE",
            "serial integer NOT NULL DEFAULT 0 UNIQUE",
            "token integer PRIMARY KEY",
            "token integer PRIMARY KEY DEFAULT 0",
        ):
            with self.subTest(definition):
                self.assertIn(
                    "(the previous release does not write this column: a constant "
                    "default, now or later, gives each of its INSERTs the same value)",
                    detail(f"{add} {definition}", "add-unique"),
                )
        self.assertIn(
            "(removes the default: an INSERT that leaves the column out now sends NULL, "
            "which fails if the column is NOT NULL)",
            detail("ALTER TABLE widget ALTER COLUMN code SET DEFAULT (NULL)", "raw-sql"),
        )
        self.assertNotIn(
            "removes the default",
            detail("ALTER TABLE widget ALTER COLUMN code SET STORAGE EXTERNAL", "raw-sql"),
        )
        # Both constraints of one definition are reported.
        self.assertEqual(
            _sql(f"{add} size integer UNIQUE CHECK (size > 0)"),
            [("0", "add-unique"), ("0", "add-constraint")],
        )
        # A table of this release is exempt.
        on_new = "ALTER TABLE probe_gadget ADD COLUMN size integer NOT NULL UNIQUE CHECK (size > 0)"
        self.assertEqual(_lint(GADGET, migrations.RunSQL(on_new)), [])

    def test_an_apostrophe_in_a_quoted_name_does_not_start_a_string(self) -> None:
        statement = """ALTER TABLE widget ADD COLUMN "it's" integer, DROP COLUMN note, ADD COLUMN "x'y" integer"""
        self.assertEqual(_sql(statement), [("0", "drop-column")])
        # Nor does a bracket in one open a list.
        for name in ('"extra("', '"a)b"'):
            with self.subTest(name):
                statement = f"ALTER TABLE widget ADD COLUMN {name} text, DROP COLUMN code"
                self.assertEqual(_sql(statement), [("0", "drop-column")])
        # A quote inside a string is still part of the string.
        self.assertEqual(
            _sql(
                """ALTER TABLE widget ALTER COLUMN code SET DEFAULT 'a "b', ALTER COLUMN name SET DEFAULT 'c" d'"""
            ),
            [],
        )

    def test_a_do_block_that_writes_without_a_statement_keyword(self) -> None:
        for body in (
            "v := setval(pg_get_serial_sequence('widget', 'id'), 1, false)",
            "SELECT setval('widget_id_seq', 1) INTO v",
            "SELECT nextval('widget_id_seq') INTO v",
            "v := tidy()",
            "LOCK TABLE widget IN ACCESS EXCLUSIVE MODE",
            "COPY widget FROM '/tmp/rows'",
        ):
            with self.subTest(body):
                self.assertEqual(
                    _sql(f"DO $$ DECLARE v bigint; BEGIN {body}; END $$"),
                    [("0", "raw-sql")],
                )
        # The index check that follows CREATE INDEX CONCURRENTLY (workflow_v2 0029)
        # reads the catalog into variables. That stays read-only.
        house = """
            DO $$
            DECLARE idx_def text; idx_valid boolean;
            BEGIN
                SELECT pg_get_indexdef(i.indexrelid), i.indisvalid INTO idx_def, idx_valid
                FROM pg_class c JOIN pg_index i ON i.indexrelid = c.oid
                WHERE c.relname = 'w_idx';
                IF idx_def IS NULL THEN RAISE EXCEPTION 'w_idx is missing'; END IF;
                IF NOT idx_valid THEN
                    RAISE EXCEPTION 'w_idx is INVALID: DROP INDEX w_idx; v := 1';
                END IF;
            END $$;
        """
        self.assertEqual(_sql(house), [])

    def test_a_default_that_is_removed_again_is_not_kept(self) -> None:
        def then(*changes: str) -> list:
            statements = [
                migrations.RunSQL(f"ALTER TABLE widget ALTER COLUMN active {change}")
                for change in changes
            ]
            return _lint(ADD_ACTIVE, *statements)

        # SET DEFAULT NULL removes a default as DROP DEFAULT does: the same findings.
        for removal in ("SET DEFAULT NULL", "DROP DEFAULT"):
            with self.subTest(removal):
                self.assertEqual(
                    then("SET DEFAULT true", removal),
                    [("0", "add-not-null"), ("2", "raw-sql")],
                )
                self.assertEqual(
                    then("SET DEFAULT true", removal, "SET DEFAULT false"),
                    [("2", "raw-sql")],
                )
                # A nullable column needs no default; the removal is still reviewed.
                self.assertEqual(then("DROP NOT NULL", removal), [("2", "raw-sql")])
                self.assertEqual(
                    then("SET DEFAULT true", "DROP NOT NULL", removal),
                    [("3", "raw-sql")],
                )
        one_statement = migrations.RunSQL(
            "ALTER TABLE widget ALTER COLUMN active SET DEFAULT true, "
            "ALTER COLUMN active SET DEFAULT NULL"
        )
        self.assertEqual(
            _lint(ADD_ACTIVE, one_statement), [("0", "add-not-null"), ("1", "raw-sql")]
        )

    def test_one_alterfield_gives_one_type_finding(self) -> None:
        """Type and identity both change; one waiver has to be able to clear it."""
        plain_key = migrations.AlterField(
            "tag", "id", models.IntegerField(primary_key=True)
        )
        new = _migration("0002_new", [plain_key])
        [finding] = compat.lint([_released(), new], RELEASED)
        self.assertEqual(
            (finding.rule, finding.detail),
            (
                "alter-column-type",
                "AlterField probe_tag.id: bigint -> integer; "
                "GENERATED BY DEFAULT AS IDENTITY -> no identity",
            ),
        )
        waiver = {"op": "0", "rule": "alter-column-type", "reason": REASON}
        self.assertEqual(_lint(plain_key, backward_compat_waivers=[waiver]), [])

    def test_exemptions_that_keep_safe_changes_quiet(self) -> None:
        unbounded = migrations.AlterField("widget", "name", models.CharField())
        self.assertEqual(_lint(unbounded), [])
        # Still NOT NULL, as it was: Django sets and drops no default here.
        size = migrations.AddField("widget", "size", models.IntegerField(default=1))
        keep = migrations.RunSQL("ALTER TABLE widget ALTER COLUMN size SET DEFAULT 1")
        same = migrations.AlterField("widget", "size", models.IntegerField(default=2))
        self.assertEqual(_lint(size, keep, same), [])
        # A check that goes away constrains nobody.
        positive = _released(
            migrations.AlterField(
                "widget", "weight", models.PositiveIntegerField(default=0)
            )
        )
        relax = migrations.AlterField("widget", "weight", models.IntegerField(default=0))
        self.assertEqual(_lint(relax, released=positive), [])
        # A foreign key without a database constraint adds none.
        loose = migrations.AlterField(
            "widget",
            "weight",
            models.ForeignKey(
                "probe.Owner",
                models.CASCADE,
                db_column="weight",
                db_index=False,
                db_constraint=False,
            ),
        )
        self.assertEqual(_lint(loose), [("0", "alter-column-type")])
        # A primary key that stops being one: the identity is the finding.
        self.assertEqual(
            _lint(migrations.AlterField("widget", "id", models.BigIntegerField())),
            [("0", "alter-column-type")],
        )
        # A unique column has its index already.
        unique = _released(
            migrations.AlterField(
                "widget", "name", models.CharField(max_length=64, unique=True)
            )
        )
        indexed = migrations.AlterField(
            "widget", "name", models.CharField(max_length=64, unique=True, db_index=True)
        )
        self.assertEqual(_lint(indexed, released=unique), [])

    def test_renamemodel_and_its_own_many_to_many_fields(self) -> None:
        """An auto-created table has an <model>_id column; a through model does not."""
        auto = _released(
            migrations.AddField("owner", "tags", models.ManyToManyField("probe.Tag"))
        )
        rename = migrations.RenameModel("Owner", "Holder")
        self.assertEqual(_lint(rename, released=auto), [("0", "rename-table")])
        through = _released(
            migrations.CreateModel(
                "Link",
                [
                    ("id", models.BigAutoField(primary_key=True)),
                    ("owner", models.ForeignKey("probe.Owner", models.CASCADE)),
                    ("tag", models.ForeignKey("probe.Tag", models.CASCADE)),
                ],
            ),
            migrations.AddField(
                "owner",
                "tags",
                models.ManyToManyField("probe.Tag", through="probe.Link"),
            ),
        )
        self.assertEqual(_lint(rename, released=through), [])

    def test_renamemodel_and_the_many_to_many_tables_that_point_at_it(self) -> None:
        """Owner keeps its table (db_table), but tag_owners.owner_id is renamed."""
        pointed_at = _released(
            migrations.AddField("tag", "owners", models.ManyToManyField("probe.Owner"))
        )
        rename = migrations.RenameModel("Owner", "Holder")
        self.assertEqual(_lint(rename, released=pointed_at), [("0", "rename-table")])
        # A through model names its own columns; RenameModel leaves them alone.
        link = migrations.CreateModel(
            "Link",
            [
                ("id", models.BigAutoField(primary_key=True)),
                ("tag", models.ForeignKey("probe.Tag", models.CASCADE)),
                ("owner", models.ForeignKey("probe.Owner", models.CASCADE)),
            ],
        )
        through = migrations.AddField(
            "tag", "owners", models.ManyToManyField("probe.Owner", through="probe.Link")
        )
        explicit = _released(link, through)
        self.assertEqual(_lint(rename, released=explicit), [])
        retarget = migrations.AlterField(
            "tag", "owners", models.ManyToManyField("probe.Widget", through="probe.Link")
        )
        self.assertEqual(_lint(retarget, released=explicit), [])

    def test_altermodeltable_back_to_the_default_name(self) -> None:
        self.assertEqual(
            _lint(migrations.AlterModelTable("owner", None)), [("0", "rename-table")]
        )
        self.assertEqual(_lint(migrations.AlterModelTable("tag", None)), [])

    def test_only_the_listed_settings_may_be_set(self) -> None:
        for statement in (
            "SET search_path TO elsewhere",
            "SET session_replication_role = replica",
            "SET LOCAL row_security = off",
        ):
            with self.subTest(statement):
                self.assertEqual(_sql(statement), [("0", "raw-sql")])

    # -- operations without a rule --
    def test_a_project_subclass_of_an_operation_with_a_rule_is_not_trusted(self) -> None:
        """Its database_forwards can run anything, whatever the base class does."""

        class QuietSQL(migrations.RunSQL):
            def database_forwards(self, app_label, schema_editor, from_state, to_state):
                schema_editor.execute("ALTER TABLE widget DROP COLUMN note")

        class QuietAddField(migrations.AddField):
            pass

        class QuietSplit(migrations.SeparateDatabaseAndState):
            pass

        unclassified = [("0", "unclassified-operation")]
        self.assertEqual(_lint(QuietSQL(migrations.RunSQL.noop)), unclassified)
        nullable = models.IntegerField(null=True)
        self.assertEqual(_lint(QuietAddField("widget", "size", nullable)), unclassified)
        self.assertEqual(_lint(QuietSplit()), unclassified)
        self.assertEqual(
            _lint(
                QuietSplit(database_operations=[migrations.RemoveField("widget", "note")])
            ),
            [("0", "unclassified-operation"), ("0.db.0", "drop-column")],
        )
        self.assertEqual(
            _lint(
                migrations.SeparateDatabaseAndState(database_operations=[QuietSQL("")])
            ),
            [("0.db.0", "unclassified-operation")],
        )
        new = _migration("0002_new", [QuietSQL(migrations.RunSQL.noop)])
        [finding] = compat.lint([_released(), new], RELEASED)
        self.assertIn("QuietSQL is defined outside Django", finding.detail)
        # The subclasses Django ships keep the rule of their base.
        check = models.CheckConstraint(check=models.Q(weight__gte=0), name="w_ck")
        self.assertEqual(
            _lint(AddConstraintNotValid("widget", check)), [("0", "add-constraint")]
        )

    def test_an_unknown_operation_is_not_waved_through(self) -> None:
        class Custom(migrations.operations.base.Operation):
            def state_forwards(self, app_label, state):
                pass

        self.assertEqual(_lint(Custom()), [("0", "unclassified-operation")])
        self.assertEqual(
            _lint(migrations.AlterOrderWithRespectTo("widget", "owner")),
            [("0", "unclassified-operation")],
        )

    def test_a_subclass_of_a_safe_operation_is_not_safe(self) -> None:
        """It can run any SQL from database_forwards."""

        class TidyOptions(migrations.AlterModelOptions):
            def database_forwards(self, app_label, schema_editor, from_state, to_state):
                schema_editor.execute("ALTER TABLE widget DROP COLUMN note")

        class QuietRemoveConstraint(migrations.RemoveConstraint):
            pass

        options = {"ordering": ["id"]}
        self.assertEqual(
            _lint(TidyOptions("widget", options)), [("0", "unclassified-operation")]
        )
        self.assertEqual(_lint(migrations.AlterModelOptions("widget", options)), [])
        released = _released(
            migrations.AddConstraint(
                "widget",
                models.CheckConstraint(check=models.Q(weight__gte=0), name="w_ck"),
            )
        )
        self.assertEqual(
            _lint(QuietRemoveConstraint("widget", "w_ck"), released=released),
            [("0", "unclassified-operation")],
        )

    # -- tables another service shares --
    def test_a_shared_table_is_never_free_to_change(self) -> None:
        """Waiting a release helps the previous release, not a service outside the
        repository. Every break of a shared table carries a second finding for it.
        """
        released = _released(
            migrations.AlterUniqueTogether("widget", {("name", "code")}),
            migrations.AddConstraint(
                "widget", models.UniqueConstraint(fields=["code"], name="w_code_uq")
            ),
            migrations.AlterField(
                "widget", "name", models.CharField(max_length=64, unique=True)
            ),
        )
        operations = {
            "drop-column": [
                migrations.RemoveField("widget", "code"),
                "ALTER TABLE widget DROP COLUMN code",
            ],
            "contract-drop": [
                "ALTER TABLE widget DROP COLUMN gone",
                "DROP TABLE gone",
            ],
            "drop-table": [
                migrations.DeleteModel("Widget"),
                migrations.RemoveField("widget", "tags"),
                "DROP TABLE widget",
            ],
            "rename-column": [
                migrations.RenameField("widget", "code", "sku"),
                migrations.AlterField(
                    "widget", "code", models.CharField(max_length=32, db_column="sku")
                ),
                migrations.AlterField(
                    "widget", "tags", models.ManyToManyField("probe.Owner")
                ),
                "ALTER TABLE widget RENAME code TO sku",
            ],
            "rename-table": [
                migrations.AlterModelTable("widget", "gizmo"),
                migrations.RenameModel("Widget", "Gizmo"),
                migrations.RenameModel("Tag", "Label"),
                migrations.RenameField("widget", "tags", "labels"),
                migrations.AlterField(
                    "widget", "tags", models.ManyToManyField("probe.Tag", db_table="x")
                ),
                "ALTER TABLE widget RENAME TO gizmo",
            ],
            "set-not-null": [
                migrations.AlterField("widget", "note", models.TextField()),
                "ALTER TABLE widget ALTER COLUMN note SET NOT NULL",
            ],
            "alter-column-type": [
                migrations.AlterField("widget", "code", models.CharField(max_length=16)),
                migrations.AlterField(
                    "widget", "id", models.BigIntegerField(primary_key=True)
                ),
                "ALTER TABLE widget ALTER COLUMN code TYPE text",
            ],
            "drop-unique": [
                migrations.AlterUniqueTogether("widget", set()),
                migrations.RemoveConstraint("widget", "w_code_uq"),
                migrations.AlterField("widget", "name", models.CharField(max_length=64)),
                "ALTER TABLE widget DROP CONSTRAINT w_code_uq",
            ],
            "raw-sql": [
                "ALTER TABLE widget ALTER COLUMN code DROP DEFAULT",
                "ALTER TABLE widget ALTER COLUMN code SET DEFAULT NULL",
            ],
        }
        everything = dict.fromkeys(
            ("widget", "widget_tags", "probe_tag", "gone"),
            "another service inserts rows",
        )
        with mock.patch.dict(compat.SHARED_TABLES, everything):
            for rule, breaking in operations.items():
                for operation in breaking:
                    if isinstance(operation, str):
                        operation = migrations.RunSQL(operation)
                    with self.subTest(str(operation.deconstruct()[1:])):
                        self.assertEqual(
                            _lint(operation, released=released),
                            [("0", rule), ("0", "shared-table")],
                        )
            # This passes for the previous release (the second step of the
            # two-release NOT NULL recipe). Another writer is still hurt by it.
            self.assertEqual(
                _sql("ALTER TABLE widget ALTER COLUMN code SET NOT NULL"),
                [("0", "shared-table")],
            )
            state_only = migrations.SeparateDatabaseAndState(
                state_operations=[migrations.RemoveField("widget", "note")]
            )
            self.assertEqual(
                _lint(state_only, migrations.RemoveField("widget", "note")),
                [("1", "drop-column"), ("1", "shared-table")],
            )
            # What stays free: the house pattern and a nullable column.
            self.assertEqual(_lint(ADD_ACTIVE, migrations.RunSQL(SET_DEFAULT)), [])
            seen_at = migrations.AddField(
                "widget", "seen_at", models.DateTimeField(null=True)
            )
            self.assertEqual(_lint(seen_at), [])
            self.assertEqual(
                _lint(seen_at, migrations.RemoveField("widget", "seen_at")), []
            )

    def test_only_tables_in_shared_tables_are_shared(self) -> None:
        self.assertEqual(
            compat.SHARED_TABLES, {"user": "Unstract ID inserts and reads this table"}
        )
        with mock.patch.dict(compat.SHARED_TABLES, {"widget": "another service"}):
            self.assertEqual(
                _lint(migrations.RemoveField("owner", "label")), [("0", "drop-column")]
            )
            self.assertEqual(
                _sql("ALTER TABLE owner ALTER COLUMN label SET NOT NULL"), []
            )
            finding = compat.lint(
                [_released(), _migration("0002", [migrations.DeleteModel("Widget")])],
                RELEASED,
            )[1]
        self.assertEqual(
            finding.detail, "DeleteModel drops widget [widget: another service]"
        )
        self.assertEqual(
            _lint(migrations.RemoveField("widget", "code")), [("0", "drop-column")]
        )


class LintTests(SimpleTestCase):
    def test_a_skipped_migration_changes_the_state_and_is_not_checked(self) -> None:
        """Third-party migrations cannot carry a waiver; they are listed, not linted."""

        def backfill(apps, schema_editor):  # pragma: no cover - never run
            pass

        vendor = _migration(
            "0001_initial",
            [
                migrations.CreateModel(
                    "Ext", [("id", models.BigAutoField(primary_key=True))]
                ),
                migrations.RunPython(backfill),
                migrations.RunSQL("DROP TABLE widget"),
            ],
            app_label="vendor",
        )
        retarget = migrations.AlterField(
            "widget", "owner", models.ForeignKey("vendor.Ext", models.CASCADE, null=True)
        )
        plan = [_released(), vendor, _migration("0002_new", [retarget])]
        findings = compat.lint(plan, RELEASED, skip={("vendor", "0001_initial")})
        self.assertEqual(
            [(f.app_label, f.migration, f.rule) for f in findings],
            [("probe", "0002_new", "add-constraint")],
        )

    def test_a_released_migration_that_needs_an_unreleased_one_is_an_error(self) -> None:
        middle = _migration("0002_gadget", [GADGET])
        last = _migration(
            "0003_gadget_size",
            [migrations.AddField("gadget", "size", models.IntegerField(default=1))],
        )
        plan = [_released(), middle, last]
        with self.assertRaisesRegex(
            ValueError, "probe.0003_gadget_size is released but does not apply"
        ):
            compat.lint(plan, RELEASED | {("probe", "0003_gadget_size")})
        self.assertEqual(
            compat.lint(
                plan, RELEASED | {("probe", "0002_gadget"), ("probe", "0003_gadget_size")}
            ),
            [],
        )


class WaiverTests(SimpleTestCase):
    def _problems(self, operations: list, waivers) -> tuple[list[str], list[str]]:
        """(rules still failing, waiver problems) for one new migration."""
        new = _migration("0002_new", operations, backward_compat_waivers=waivers)
        findings = compat.lint([_released(), new], RELEASED)
        remaining, problems = compat.apply_waivers(new, findings)
        return [f.rule for f in remaining], problems

    def test_a_waiver_clears_exactly_its_operation_and_rule(self) -> None:
        operations = [CODE_INDEX, WEIGHT_INDEX]
        waiver = [{"op": "0", "rule": "blocking-index", "reason": REASON}]
        self.assertEqual(
            _lint(*operations, backward_compat_waivers=waiver),
            [("1", "blocking-index")],
        )

    def test_a_waiver_clears_one_rule_of_an_operation_with_two_findings(self) -> None:
        add = migrations.AddField(
            "widget", "serial", models.CharField(default="", max_length=8, unique=True)
        )
        waiver = [{"op": "0", "rule": "add-unique", "reason": REASON}]
        self.assertEqual(
            _lint(add, backward_compat_waivers=waiver), [("0", "add-not-null")]
        )

    def test_a_waiver_names_a_database_operation_by_its_path(self) -> None:
        split = migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL("UPDATE widget SET code = ''")],
        )
        waiver = [{"op": "0.db.0", "rule": "data-migration", "reason": REASON}]
        self.assertEqual(_lint(split, backward_compat_waivers=waiver), [])

    def test_a_waiver_for_another_rule_does_not_clear_it(self) -> None:
        remaining, problems = self._problems(
            [CODE_INDEX], [{"op": "0", "rule": "data-migration", "reason": REASON}]
        )
        self.assertEqual(remaining, ["blocking-index"])
        self.assertEqual(len(problems), 1)
        self.assertIn("operations[0] data-migration matches no finding", problems[0])

    def test_a_waiver_needs_a_real_reason(self) -> None:
        for reason in ("", "ok", None, "19 characters long!", " " * 30):
            with self.subTest(reason=reason):
                remaining, problems = self._problems(
                    [CODE_INDEX],
                    [{"op": "0", "rule": "blocking-index", "reason": reason}],
                )
                self.assertEqual(remaining, ["blocking-index"])
                self.assertIn("needs a reason of at least 20 characters", problems[0])
        remaining, problems = self._problems(
            [CODE_INDEX],
            [{"op": "0", "rule": "blocking-index", "reason": "20 characters long!!"}],
        )
        self.assertEqual((remaining, problems), ([], []))

    def test_a_malformed_waiver_is_reported(self) -> None:
        for waivers, problem in (
            (
                [{"op": "0", "rule": "blocking-index"}],
                "exactly the keys op, rule, reason",
            ),
            (
                [{"op": "0", "rule": "blocking-index", "reason": REASON, "by": "me"}],
                "exactly the keys op, rule, reason",
            ),
            (["0 blocking-index"], "exactly the keys op, rule, reason"),
            ([None], "exactly the keys op, rule, reason"),
            (
                {"op": "0", "rule": "blocking-index", "reason": REASON},
                "must be a list of dicts",
            ),
            (
                [{"op": "0", "rule": "blocking-indx", "reason": REASON}],
                "unknown rule 'blocking-indx'",
            ),
        ):
            with self.subTest(waivers=waivers):
                remaining, problems = self._problems([CODE_INDEX], waivers)
                self.assertEqual(remaining, ["blocking-index"])
                self.assertEqual(len(problems), 1)
                self.assertIn(problem, problems[0])

    def test_a_duplicate_waiver_is_reported(self) -> None:
        waiver = {"op": "0", "rule": "blocking-index", "reason": REASON}
        remaining, problems = self._problems([CODE_INDEX], [waiver, dict(waiver)])
        self.assertEqual(remaining, [])
        self.assertEqual(len(problems), 1)
        self.assertIn("duplicate waiver for operations[0] blocking-index", problems[0])

    def test_one_waiver_does_not_clear_two_findings_of_a_rule(self) -> None:
        """Written for `code`; `weight` was added to the statement later."""
        remaining, problems = self._problems(
            [
                migrations.RunSQL(
                    "UPDATE widget SET code = ''; UPDATE widget SET weight = 0"
                )
            ],
            [
                {
                    "op": "0",
                    "rule": "data-migration",
                    "reason": "widget.code has had no reader since 0.150.",
                }
            ],
        )
        self.assertEqual(remaining, ["data-migration", "data-migration"])
        self.assertEqual(len(problems), 1)
        self.assertIn("operations[0] data-migration has 2 findings", problems[0])
        self.assertIn("one operation per statement", problems[0])

    def test_a_drop_or_rename_is_never_waived(self) -> None:
        """Whatever the reason, the finding stays and the waiver is refused."""
        for operation, rule in (
            (migrations.RemoveField("widget", "code"), "drop-column"),
            (migrations.DeleteModel("Owner"), "drop-table"),
            (migrations.RenameField("widget", "code", "serial"), "rename-column"),
            (migrations.AlterModelTable("owner", "owners"), "rename-table"),
            (
                migrations.SeparateDatabaseAndState(
                    state_operations=[migrations.RemoveField("widget", "code")]
                ),
                "state-drop-not-null",
            ),
            (
                migrations.RunSQL(
                    "DO $$ BEGIN ALTER TABLE widget DROP COLUMN code; END $$"
                ),
                "unclassified-drop",
            ),
        ):
            for reason in ("", REASON, "x" * 500):
                with self.subTest(rule=rule, reason=len(reason)):
                    rules, problems = self._problems(
                        [operation], [{"op": "0", "rule": rule, "reason": reason}]
                    )
                    self.assertIn(rule, rules)
                    self.assertEqual(
                        problems,
                        [
                            f"probe.0002_new: operations[0] {rule} cannot be waived, "
                            "whatever the reason. Change the migration as the "
                            'finding\'s "Do instead" says (for a drop of something '
                            "the previous release uses, the two-release recipe)."
                        ],
                    )
                    rendered = next(
                        f.render()
                        for f in compat.lint(
                            [_released(), _migration("0002_new", [operation])],
                            RELEASED,
                        )
                        if f.rule == rule
                    )
                    self.assertTrue(
                        rendered.endswith("\n    No waiver clears this finding."),
                        rendered,
                    )
                    self.assertNotIn(compat.WAIVER_ATTRIBUTE, rendered)
        self.assertEqual(
            compat.NEVER_WAIVED,
            {
                "drop-column",
                "drop-table",
                "rename-column",
                "rename-table",
                "state-drop-not-null",
                "unclassified-drop",
            },
        )

    def test_a_contract_drop_is_still_waivable(self) -> None:
        """The second release of the recipe: the released model no longer has it."""
        released = _released(migrations.RemoveField("widget", "code"))
        drop = migrations.RunSQL("ALTER TABLE widget DROP COLUMN code")
        self.assertEqual(_lint(drop, released=released), [("0", "contract-drop")])
        waiver = [{"op": "0", "rule": "contract-drop", "reason": REASON}]
        self.assertEqual(
            _lint(drop, released=released, backward_compat_waivers=waiver), []
        )


def _in_memory_project(
    *plan, released=RELEASED, root: Path = BACKEND_ROOT
) -> compat.Project:
    files = {(m.app_label, m.name): f"{m.app_label}/migrations/{m.name}.py" for m in plan}
    baseline = {files[key]: "0" * 64 for key in released}
    return compat.Project(root, list(plan), files, third_party=set(), baseline=baseline)


class NewMigrationReportTests(SimpleTestCase):
    """What the real-graph test prints, and what it refuses outright."""

    def test_a_finding_is_printed_with_its_file_and_a_waiver_that_clears_it(self) -> None:
        bad = _migration("0002_bad", [CODE_INDEX])
        [problem] = compat.new_migration_problems(_in_memory_project(_released(), bad))
        waiver = (
            'backward_compat_waivers = [{"op": "0", "rule": "blocking-index", '
            '"reason": "<why the previous release keeps working>"}]'
        )
        self.assertEqual(
            problem.splitlines()[:3],
            [
                "probe/migrations/0002_bad.py",
                "probe.0002_bad operations[0]  [blocking-index]",
                "    AddIndex widget_code_idx on existing table widget",
            ],
        )
        self.assertIn("    Why: CREATE INDEX without CONCURRENTLY", problem)
        self.assertIn("    Do instead: Use AddIndexConcurrently", problem)
        self.assertTrue(problem.endswith(waiver), problem)
        # Pasted into the migration with the reason filled in, it clears the finding.
        # Pasted as printed it does not: the placeholder is not a reason.
        namespace: dict = {}
        exec(waiver, namespace)  # noqa: S102 - the literal above
        [pasted] = namespace["backward_compat_waivers"]
        for reason, problems in (
            (REASON, []),
            (
                pasted["reason"],
                [
                    "probe.0002_bad: the waiver for operations[0] blocking-index still "
                    "has the placeholder; replace it with the reason",
                    problem,
                ],
            ),
        ):
            waived = _migration(
                "0002_bad", [CODE_INDEX], backward_compat_waivers=[{**pasted, "reason": reason}]
            )
            project = _in_memory_project(_released(), waived)
            self.assertEqual(compat.new_migration_problems(project), problems)

    def test_waiver_problems_and_findings_of_every_new_migration_are_reported(
        self,
    ) -> None:
        stale = [{"op": "3", "rule": "blocking-index", "reason": REASON}]
        first = _migration("0002_first", [ADD_ACTIVE], backward_compat_waivers=stale)
        second = _migration("0003_second", [migrations.RemoveField("widget", "code")])
        problems = compat.new_migration_problems(
            _in_memory_project(_released(), first, second)
        )
        self.assertEqual(
            [problem.splitlines()[0] for problem in problems],
            [
                "probe.0002_first: the waiver for operations[3] blocking-index matches no finding; remove it",
                "probe/migrations/0002_first.py",
                "probe/migrations/0003_second.py",
            ],
        )

    def _empty(self) -> Path:
        """A root with no migration files, for projects that exist only in memory."""
        return Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_baseline_problems_are_printed_one_per_line(self) -> None:
        project = _in_memory_project(_released(), root=self._empty())
        self.assertEqual(baseline_problems(project), [])
        self.assertIsNone(new_migrations_failure(project))
        project.problems.append("released.txt:4: x is listed twice")
        self.assertEqual(baseline_problems(project), project.problems)
        # A wrong line does not stop the new migrations from being checked.
        self.assertIsNone(new_migrations_failure(project))

    def test_released_migrations_that_do_not_apply_are_reported_without_a_traceback(
        self,
    ) -> None:
        """A released migration whose dependency is not released: lint cannot start."""
        orphan = _migration(
            "0001_orphan", [migrations.RemoveField("widget", "code")], app_label="extra"
        )
        project = _in_memory_project(orphan, released={("extra", "0001_orphan")})
        failure = new_migrations_failure(project)
        self.assertIn("The released migrations do not apply on their own", failure)
        self.assertIn("extra.0001_orphan is released but does not apply", failure)
        dependency = (
            "extra.0001_orphan is released but its dependency probe.0001_initial is "
            "not. List every repository against the same release line "
            "(released_migrations.py --line-of)."
        )
        project.problems.append(dependency)
        self.assertEqual(new_migrations_failure(project).splitlines()[-1], dependency)
        self.assertNotIn("KeyError", new_migrations_failure(project))

    def test_a_list_missing_a_repository_names_the_directories_and_the_source(
        self,
    ) -> None:
        """An empty or wrong list makes every migration new, and every table exempt."""
        many = [
            _migration(f"{n:04}_more", [], app_label="extra" if n % 2 else "probe")
            for n in range(2, MAX_NEW_MIGRATIONS + 3)
        ]
        project = _in_memory_project(_released(), *many, root=self._empty())
        project.released_from = "UNSTRACT_MIGRATION_RELEASED=released.txt"
        [problem] = baseline_problems(project)
        self.assertEqual(
            problem,
            "41 migrations are not released: 20 under extra/, 21 under probe/. "
            "Released migrations read from: UNSTRACT_MIGRATION_RELEASED=released.txt. "
            "A repository's release branch is missing from the list. Run `python "
            "backend/backend/tests/released_migrations.py --repo . --out released.txt` "
            "with one --repo per repository that adds migrations and --line-of the one "
            "whose release line ships them, and set UNSTRACT_MIGRATION_RELEASED to the "
            "file.",
        )
        fewer = _in_memory_project(_released(), *many[:-1], root=self._empty())
        self.assertEqual(baseline_problems(fewer), [])

    def test_the_advance_hint_is_printed_only_when_many_migrations_are_new(self) -> None:
        bad = _migration("0002_bad", [migrations.RemoveField("widget", "code")])
        failure = new_migrations_failure(_in_memory_project(_released(), bad))
        self.assertTrue(
            failure.startswith(
                "\n1 problem(s) in new migrations (new = not on the newest release "
                "branch).\n\n"
                "probe/migrations/0002_bad.py\n"
            ),
            failure,
        )
        self.assertNotIn("git fetch", failure)
        more = [_migration(f"{n:04}_more", []) for n in range(3, 21)]
        project = _in_memory_project(_released(), bad, *more[:-1])
        self.assertNotIn("git fetch", new_migrations_failure(project))
        project = _in_memory_project(_released(), bad, *more)
        project.released_from = "this clone's origin/release refs"
        self.assertIn(
            "\n19 migrations count as new, more than any release has carried. Released "
            "migrations were read from: this clone's origin/release refs. If a release "
            "branch was cut since, `git fetch origin` or list them again.\n\n",
            new_migrations_failure(project),
        )

    def test_a_migration_that_django_does_not_load_is_reported(self) -> None:
        """An app missing from the test settings, or a file that a squash replaces."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for path in (
                "probe/migrations/0001_initial.py",
                "probe/migrations/__init__.py",
                "legacy/migrations/0001_initial.py",
                "nested/app/migrations/0002_more.py",
                "nested/app/migrations/_helper.py",
                "nested/app/migrations/data/0001_rows.py",
                "nested/app/models.py",
                "probe/migrations/0002_new.py",
                ".scratch/app/migrations/0001_initial.py",
                ".venv/lib/site-packages/pkg/migrations/0001_initial.py",
                "node_modules/pkg/migrations/0001_initial.py",
            ):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).write_text("")
            new = _migration("0002_new", [])
            project = _in_memory_project(_released(), new, root=root)
            project.baseline["legacy/migrations/0001_initial.py"] = "0" * 64
            self.assertEqual(
                compat.migrations_not_loaded(project),
                ["nested/app/migrations/0002_more.py"],
            )
            [problem] = baseline_problems(project)
            self.assertIn("in neither the migration graph nor the released list", problem)
            self.assertTrue(problem.endswith("\n    nested/app/migrations/0002_more.py"))

    def test_every_rule_has_a_message(self) -> None:
        self.assertEqual(len(compat.RULES), 20)
        for rule, texts in compat.RULES.items():
            with self.subTest(rule):
                rendered = compat.Finding("app", "0002_x", "0", rule, "detail").render()
                self.assertIn(f"[{rule}]", rendered)
                self.assertTrue(all(len(text) > 20 for text in texts))

    def test_a_squash_is_refused_whatever_it_replaces(self) -> None:
        """Django runs it in place of the migrations it replaces, so it is never
        checked as it runs. No waiver clears the refusal, and nothing in it is linted.
        """
        operations = [
            migrations.AddField(
                "widget", "region", models.CharField(max_length=8, default="in")
            ),
            CODE_INDEX,
        ]
        for replaces in (
            [("probe", "0001_initial")],
            [("probe", "0002_wip")],
            [("probe", "0001_initial"), ("probe", "0002_wip")],
            [("other", "0001_initial")],
        ):
            with self.subTest(replaces=replaces):
                squash = _migration(
                    "0003_squashed",
                    operations,
                    replaces=replaces,
                    backward_compat_waivers=[
                        {"op": "0", "rule": "add-not-null", "reason": REASON}
                    ],
                )
                project = _in_memory_project(_released(), squash)
                self.assertEqual(
                    compat.new_migration_problems(project),
                    [
                        "probe/migrations/0003_squashed.py\n"
                        "probe.0003_squashed  [squash]\n"
                        "    It declares `replaces`. Django runs a squash in place of "
                        "the migrations it replaces, so this check cannot tell what it "
                        "changes for the previous release.\n"
                        "    A squash needs a manual review, and a change to "
                        "backend/backend/tests/migration_compat.py to accept it. No "
                        "waiver clears this finding."
                    ],
                )
        # Without `replaces` it is an ordinary new migration: linted, and waivable.
        squash.replaces = []
        [problem] = compat.new_migration_problems(project)
        self.assertIn("[blocking-index]", problem)
        squash.backward_compat_waivers = []
        self.assertEqual(
            [p.splitlines()[1] for p in compat.new_migration_problems(project)],
            [
                "probe.0003_squashed operations[0]  [add-not-null]",
                "probe.0003_squashed operations[1]  [blocking-index]",
            ],
        )

RELEASED_LIST = """\
# released-through: . release/0.187 @ 3a76b8544
{blob}  probe/migrations/0001_initial.py
"""
THIRD_PARTY_FILE = "probe/tests/migration_third_party.txt"
THIRD_PARTY_LIST = "# a comment\nthird-party  auth.0001_initial\n"


class BaselineTests(SimpleTestCase):
    def _read(self, text: str, third_party: str = THIRD_PARTY_LIST) -> compat.Project:
        project = compat.Project(BACKEND_ROOT, [], {}, set())
        project.add_baseline("released.txt", text)
        project.add_baseline(THIRD_PARTY_FILE, third_party, third_party=True)
        return project

    def test_released_files_and_reviewed_third_party_migrations_are_read(self) -> None:
        text = RELEASED_LIST.format(blob="ab" * 20) + "\n  # an indented comment\n"
        project = self._read(text)
        self.assertEqual(project.problems, [])
        self.assertEqual(
            project.baseline, {"probe/migrations/0001_initial.py": "ab" * 20}
        )
        self.assertEqual(
            project.listed_third_party, {("auth", "0001_initial"): THIRD_PARTY_FILE}
        )
        self.assertEqual(project.baseline_files, ["released.txt", THIRD_PARTY_FILE])

    def test_each_list_holds_only_its_own_kind_of_line(self) -> None:
        """A path in the committed third-party file would release a first-party
        migration that no release branch has.
        """
        project = self._read(
            "third-party  auth.0002_more\n",
            third_party="ab  probe/migrations/0002_new.py\n",
        )
        self.assertEqual(
            project.problems,
            [
                "released.txt:1: expected '<blob id>  <path>'",
                f"{THIRD_PARTY_FILE}:1: expected 'third-party  <app>.<migration>'",
            ],
        )
        self.assertEqual((project.baseline, project.listed_third_party), ({}, {}))

    def test_only_a_third_party_list_one_directory_down_is_read(self) -> None:
        """Deeper files are not read: an app's tests directory cannot add one."""
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.dict(os.environ, {compat.RELEASED_ENV: ""}),
        ):
            root = Path(tmp).resolve()
            for path in (
                "probe/tests/migration_third_party.txt",
                "other/tests/migration_third_party.txt",
                "probe/app/tests/migration_third_party.txt",
                "tests/migration_third_party.txt",
            ):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).write_text("")
            project = compat.load_project(root)
        self.assertEqual(
            project.baseline_files,
            [
                "other/tests/migration_third_party.txt",
                "probe/tests/migration_third_party.txt",
            ],
        )
        self.assertIsNone(project.released_from)  # tmp is not a clone
        self.assertEqual(project.files, {})  # nothing of the real tree is under tmp

    def test_malformed_and_duplicate_lines_are_reported(self) -> None:
        text = RELEASED_LIST.format(blob="ab" * 20) + (
            "cd  probe/migrations/0001_initial.py\n"
            "just-one-field\n"
            "three fields here\n"
        )
        self.assertEqual(
            self._read(text).problems,
            [
                "released.txt:3: probe/migrations/0001_initial.py is listed twice",
                "released.txt:4: expected '<blob id>  <path>'",
                "released.txt:5: expected '<blob id>  <path>'",
            ],
        )

    def test_a_released_migration_cannot_depend_on_an_unreleased_one(self) -> None:
        """The previous release's state is built from the released migrations alone."""
        first = _released()
        second = _migration("0002_second", [], dependencies=[("probe", "0001_initial")])
        third = _migration("0003_third", [], dependencies=[("probe", "0002_second")])
        graph = MigrationGraph()
        for migration in (first, second, third):
            key = (migration.app_label, migration.name)
            graph.add_node(key, migration)
            for parent in migration.dependencies:
                graph.add_dependency(migration, key, parent)
        skipped = {("probe", "0001_initial"), ("probe", "0003_third")}
        self.assertEqual(
            compat.unreleased_dependencies(graph, skipped),
            [
                "probe.0003_third is released but its dependency probe.0002_second is "
                "not. List every repository against the same release line "
                "(released_migrations.py --line-of)."
            ],
        )
        self.assertEqual(
            compat.unreleased_dependencies(graph, skipped | {("probe", "0002_second")}),
            [],
        )

    @skipUnless(shutil.which("git"), "needs git")
    def test_a_released_migration_must_match_the_release_branch(self) -> None:
        """No list of accepted edits: an edited released migration fails until it
        matches the release branch again.
        """
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = "probe/migrations/0001_initial.py"
            (root / path).parent.mkdir(parents=True)
            (root / path).write_text("operations = []\n")
            blob = subprocess.run(
                ["git", "hash-object", str(root / path)],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            self.assertEqual(compat.blob_id(root / path), blob)
            project = self._read(RELEASED_LIST.format(blob=blob))
            project.root = root
            self.assertEqual(released_hash_problems(project), [])

            (root / path).write_text("operations = [1]\n")
            self.assertEqual(
                released_hash_problems(project),
                [
                    f"{path}: differs from the release branch. Released migrations have "
                    "already run, so an edit here never reaches those databases: undo it "
                    "and put the change in a new migration. If the release branch's copy "
                    "is the one that changed, main and the release branch must be made "
                    "to match."
                ],
            )
            (root / path).unlink()
            self.assertEqual(
                released_hash_problems(project),
                [f"{path}: on the release branch but missing here"],
            )

    def test_third_party_migrations_are_listed_exactly(self) -> None:
        project = self._read("")
        project.third_party = {("auth", "0001_initial")}
        self.assertEqual(third_party_problems(project), [])

        project.third_party.add(("auth", "0002_more"))
        [problem] = third_party_problems(project)
        self.assertIn("1 migration(s) in installed packages are not listed", problem)
        self.assertIn(f"    {compat.THIRD_PARTY}  auth.0002_more", problem)

        project.third_party = set()
        [problem] = third_party_problems(project)
        self.assertIn("migrations that are gone", problem)
        self.assertIn(
            f"{THIRD_PARTY_FILE}: {compat.THIRD_PARTY}  auth.0001_initial", problem
        )

    def test_released_and_new_are_split_by_the_lists(self) -> None:
        first, second = _released(), _migration("0002_second", [])
        listed = _migration("0001_initial", [], app_label="auth")
        unlisted = _migration("0002_more", [], app_label="auth")
        project = compat.Project(
            BACKEND_ROOT,
            plan=[listed, unlisted, first, second],
            files={
                ("probe", "0001_initial"): "probe/migrations/0001_initial.py",
                ("probe", "0002_second"): "probe/migrations/0002_second.py",
            },
            third_party={("auth", "0001_initial"), ("auth", "0002_more")},
        )
        project.add_baseline("released.txt", RELEASED_LIST.format(blob="ab" * 20))
        # A third-party line for a migration that is not installed releases nothing.
        project.add_baseline(
            THIRD_PARTY_FILE,
            THIRD_PARTY_LIST + "third-party  gone.0001_initial\n",
            third_party=True,
        )
        self.assertEqual(
            project.released, {("probe", "0001_initial"), ("auth", "0001_initial")}
        )
        self.assertEqual(project.new, [second])


class ReleasedListSourceTests(SimpleTestCase):
    """Without a list every migration is new: the guard never passes on that."""

    def test_the_environment_names_the_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            listed = Path(tmp) / "released.txt"
            listed.write_text("ab  probe/migrations/0001_initial.py\n")
            with mock.patch.dict(os.environ, {compat.RELEASED_ENV: str(listed)}):
                self.assertEqual(
                    compat.released_list(BACKEND_ROOT),
                    (f"{compat.RELEASED_ENV}={listed}", listed.read_text()),
                )
                listed.unlink()
                with self.assertRaises(FileNotFoundError):
                    compat.released_list(BACKEND_ROOT)

    def test_no_list_skips_locally_and_fails_in_ci(self) -> None:
        unlisted = compat.Project(BACKEND_ROOT, [], {}, set())
        with mock.patch(f"{__name__}._project", return_value=unlisted):
            with mock.patch.dict(os.environ, {"CI": "true"}):
                with self.assertRaisesRegex(self.failureException, "No list of released"):
                    _listed_project(self)
            with mock.patch.dict(os.environ, {"CI": ""}):
                with self.assertRaisesRegex(SkipTest, "git fetch origin"):
                    _listed_project(self)
            unlisted.released_from = "anything"
            with mock.patch.dict(os.environ, {"CI": "true"}):
                self.assertIs(_listed_project(self), unlisted)


@skipUnless(shutil.which("git"), "needs git")
class ReleasedMigrationsScriptTests(SimpleTestCase):
    """released_migrations.py, on throwaway repositories with a local origin."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # The script's git runs without the developer's global and system config.
        self.enterContext(
            mock.patch.dict(
                os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
            )
        )
        # A fetch that fails on purpose is retried; do not wait between tries.
        self.sleep = self.enterContext(mock.patch.object(released_migrations.time, "sleep"))

    def git(self, repo: Path, *args: str) -> str:
        identity = ["-c", "user.name=Dev", "-c", "user.email=dev@example.com"]
        return subprocess.run(
            ["git", "-C", str(repo), *identity, *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def origin(self, name: str, releases: dict[str, dict[str, str]]) -> Path:
        """A repository where each branch, in order, adds the files given for it."""
        repo = self.tmp / name
        repo.mkdir()
        self.git(repo, "init", "-q", "-b", "main")
        self.git(repo, "config", "uploadpack.allowFilter", "true")
        for branch, files in releases.items():
            for path, text in files.items():
                (repo / path).parent.mkdir(parents=True, exist_ok=True)
                (repo / path).write_text(text)
            self.git(repo, "add", "--", *files)
            self.git(repo, "commit", "-q", "-m", branch)
            if branch != "main":
                self.git(repo, "branch", branch)
        return repo

    def clone(self, origin: Path, *args: str) -> Path:
        clone = self.tmp / f"{origin.name}-clone{len(list(self.tmp.iterdir()))}"
        self.git(self.tmp, "clone", "-q", *args, f"file://{origin}", str(clone))
        return clone

    def run_script(self, *argv: str) -> tuple[int | str, str, str]:
        out = self.tmp / "released.txt"
        out.unlink(missing_ok=True)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            try:
                code = released_migrations.main([*argv, "--out", str(out)])
            except SystemExit as stopped:
                code = stopped.code
        return code, out.read_text() if out.exists() else "", output.getvalue()

    def oss(self) -> Path:
        return self.origin(
            "oss",
            {
                "release/0.9": {
                    "backend/app/migrations/__init__.py": "",
                    "backend/app/migrations/0001_initial.py": "one\n",
                    "backend/app/migrations/_helper.py": "helper\n",
                    "backend/app/migrations/data/rows.py": "not a migration module\n",
                    "backend/app/models.py": "models\n",
                    "docs/migrations/0001_initial.py": "outside backend\n",
                },
                "release/0.10": {"backend/app/migrations/0002_second.py": "two\n"},
                # Legacy branches and later commits on main are not released.
                "release/v0.90": {"backend/app/migrations/0003_third.py": "three\n"},
                "main": {"backend/app/migrations/0004_fourth.py": "four\n"},
            },
        )

    def expected(self, origin: Path, label: str, branch: str, paths: list[str]) -> str:
        commit = self.git(origin, "rev-parse", "--short", branch)
        blobs = [self.git(origin, "rev-parse", f"{branch}:backend/{p}") for p in paths]
        lines = [f"# released-through: {label} {branch} @ {commit}"]
        return "\n".join(lines + [f"{b}  {p}" for b, p in zip(blobs, paths)]) + "\n"

    def test_it_lists_the_newest_release_line_of_a_shallow_and_a_full_clone(self) -> None:
        origin = self.oss()
        paths = [
            "app/migrations/0001_initial.py",
            "app/migrations/0002_second.py",
            "app/migrations/_helper.py",
        ]
        for args, shallow in ((["--depth=1"], "true"), ([], "false")):
            with self.subTest(shallow=shallow):
                clone = self.clone(origin, *args)
                code, listed, printed = self.run_script("--repo", str(clone))
                self.assertEqual(code, 0, printed)
                expected = self.expected(origin, str(clone), "release/0.10", paths)
                self.assertEqual(listed, expected)
                self.assertEqual(printed, expected.splitlines()[0] + "\n")
                # A full clone keeps its history: --depth would cut it at release/0.10.
                self.assertEqual(
                    self.git(clone, "rev-parse", "--is-shallow-repository"), shallow
                )
                # A shallow one fetched the trees only.
                promisor = "true" if shallow == "true" else ""
                self.assertEqual(
                    self.git(clone, "config", "--default", "", "remote.origin.promisor"),
                    promisor,
                )
        # The guard reads what the script writes.
        project = compat.Project(BACKEND_ROOT, [], {}, set())
        project.add_baseline("released.txt", listed)
        self.assertEqual((project.problems, sorted(project.baseline)), ([], paths))
        # And reads the same from a full clone's refs, with no fetch.
        self.assertEqual(
            "\n".join(released_migrations.local(clone)) + "\n",
            self.expected(origin, str(clone), "release/0.10", paths),
        )

    def test_without_partial_clone_it_fetches_the_blobs_too(self) -> None:
        clone = self.clone(self.oss(), "--depth=1")
        real = released_migrations.git

        def no_filter(repo: Path, *args: str) -> str:
            if "--filter=blob:none" in args:
                raise RuntimeError("git fetch failed: unknown option")
            return real(repo, *args)

        with mock.patch.object(released_migrations, "git", no_filter):
            code, listed, printed = self.run_script("--repo", str(clone))
        self.assertEqual(code, 0, printed)
        self.assertIn("release/0.10 @ ", listed)

    def test_line_of_lists_every_repository_against_one_line(self) -> None:
        """Cloud CI: both repositories at cloud's newest line, which ships together."""
        oss = self.clone(self.oss(), "--depth=1")
        cloud_origin = self.origin(
            "cloud",
            {"release/0.9": {"backend/pluggable_apps/x/migrations/0001_initial.py": "x\n"}},
        )
        cloud = self.clone(cloud_origin, "--depth=1")
        code, listed, printed = self.run_script(
            "--repo", str(oss), "--repo", str(cloud), "--line-of", str(cloud)
        )
        self.assertEqual(code, 0, printed)
        self.assertEqual(
            listed,
            self.expected(
                self.tmp / "oss",
                str(oss),
                "release/0.9",
                ["app/migrations/0001_initial.py", "app/migrations/_helper.py"],
            )
            + self.expected(
                cloud_origin,
                str(cloud),
                "release/0.9",
                ["pluggable_apps/x/migrations/0001_initial.py"],
            ),
        )
        # A line the other repository does not have is an error, not an empty list.
        self.git(cloud_origin, "branch", "release/0.11")
        code, listed, _ = self.run_script(
            "--repo", str(oss), "--repo", str(cloud), "--line-of", str(cloud)
        )
        self.assertIn("release/0.11", str(code))
        self.assertEqual(listed, "")

    def test_no_release_branch_is_an_error(self) -> None:
        origin = self.origin("bare", {"main": {"README": "x\n"}})
        clone = self.clone(origin)
        code, listed, _ = self.run_script("--repo", str(clone))
        self.assertEqual(code, f"{clone}: origin has no release/X.Y branch")
        self.assertEqual(listed, "")
        self.assertIsNone(released_migrations.local(clone))
        self.assertIsNone(released_migrations.local(self.tmp))  # not a clone
        # Whatever language git would otherwise answer in.
        with mock.patch.dict(os.environ, {"LC_ALL": "de_DE.UTF-8", "LANGUAGE": "de"}):
            self.assertIsNone(released_migrations.local(self.tmp))

    def test_a_network_error_is_retried_then_reported(self) -> None:
        """A brief GitHub error is not a failure; three in a row are."""
        origin = self.oss()
        # CI's full clone, and a shallow one whose git has no partial clone.
        for args in ([], ["--depth=1"]):
            with self.subTest(clone=args):
                clone = self.clone(origin, *args)
                real, calls = released_migrations.git, []

                def flaky(repo: Path, *argv: str) -> str:
                    if "--filter=blob:none" in argv:
                        raise RuntimeError("git fetch failed: unknown option")
                    calls.append(argv[0])
                    if argv[0] in ("ls-remote", "fetch") and calls.count(argv[0]) < 3:
                        raise RuntimeError(f"git {argv[0]} failed: 502")
                    return real(repo, *argv)

                self.sleep.reset_mock()
                with mock.patch.object(released_migrations, "git", flaky):
                    code, listed, printed = self.run_script("--repo", str(clone))
                self.assertEqual(code, 0, printed)
                self.assertEqual(self.sleep.call_args_list, [mock.call(10), mock.call(20)] * 2)
        with mock.patch.object(released_migrations, "git", side_effect=RuntimeError("down")):
            code, listed, _ = self.run_script("--repo", str(clone))
        self.assertEqual((code, listed), ("down", ""))

    def test_a_clone_git_refuses_is_an_error_not_a_missing_list(self) -> None:
        """Only "not a clone" means no list; any other git error is reported."""
        clone = self.clone(self.oss())
        with mock.patch.object(
            released_migrations,
            "git",
            side_effect=RuntimeError("git for-each-ref failed: detected dubious ownership"),
        ):
            with self.assertRaisesRegex(RuntimeError, "dubious ownership"):
                released_migrations.local(clone)

    def test_a_non_ascii_path_is_listed_as_it_is(self) -> None:
        """git quotes such a path unless asked not to, and the guard would miss it."""
        name = "app/migrations/0001_café.py"
        origin = self.origin("utf8", {"release/0.1": {f"backend/{name}": "x\n"}})
        code, listed, printed = self.run_script("--repo", str(self.clone(origin)))
        self.assertEqual(code, 0, printed)
        self.assertEqual(listed.splitlines()[1:], [f"{self.git(origin, 'rev-parse', f'release/0.1:backend/{name}')}  {name}"])
