"""Provision the least-privilege Postgres role the code sandbox connects as (UN-4218).

The sandbox worker runs model-generated code. Today it connects with the shared
application credential, which can read and write every table in the database,
so ``AGENT_KV_CALCULATIONS_ENABLED`` stays off and the chart refuses to render
it (``validate-sandbox-db-credential.yaml``). This command creates the narrow
role that lets it come on.

What the sandbox's queue consumer does in Postgres, and so all the role gets
(the statements are in ``workers/queue_backend/pg_queue``):

======================  ==================================  ====================
table (in DB_SCHEMA)    statement                           why
======================  ==================================  ====================
``pg_queue_message``    ``SELECT … FOR UPDATE SKIP LOCKED``  claim a message
                        then ``UPDATE``
``pg_queue_message``    ``UPDATE … SET vt``                 renew the lease
``pg_queue_message``    ``DELETE``                          ack
``pg_task_result``      ``INSERT … ON CONFLICT DO NOTHING``  write the reply
                        (and ``SELECT`` on ``task_id``,
                        which the conflict check reads)
======================  ==================================  ====================

Table grants alone are not narrow: ``pg_queue_message`` holds every queue's
messages (executor payloads with document content, every tenant's), each
carrying the ``reply_key`` its caller waits on. So the role also gets a
row-level-security policy that confines it to the sandbox queue. It never sees
another task's ``reply_key``, so it can't pre-empt a real reply in the
first-write-wins ``pg_task_result``.

Enabling RLS does not affect the application: the app role owns these tables,
and an owner bypasses RLS unless ``FORCE ROW LEVEL SECURITY`` is set. Any OTHER
role that reads the table would be locked out (RLS with no policy for it
denies every row), so the command refuses to enable it while one exists.

Idempotent: it revokes everything the role holds in the schema and grants the
set above again, and replaces the policy. Safe to re-run after a new table is
added or a grant drifts.

The password comes only from ``SANDBOX_DB_PASSWORD``, never the command line
(which ends up in shell history and process listings) and never the output.

    # see the SQL without running it (the password is shown as <redacted>)
    python manage.py provision_sandbox_db_role --print-sql
    # run it, as a role that can create roles and owns the queue tables
    SANDBOX_DB_PASSWORD=… python manage.py provision_sandbox_db_role
"""

import os
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from psycopg2 import sql

QUEUE_TABLE = "pg_queue_message"
RESULT_TABLE = "pg_task_result"
POLICY = "sandbox_own_queue"
SECRET_ENV_VAR = "SANDBOX_DB_PASSWORD"
REDACTED = "<redacted>"


def _statements(
    *, role: str, schema: str, database: str, queue: str, password: str | None
) -> list[tuple[sql.Composable, str]]:
    """(statement, the same statement with the password redacted) pairs, in order."""
    r, s = sql.Identifier(role), sql.Identifier(schema)
    msg = sql.Identifier(schema, QUEUE_TABLE)
    res = sql.Identifier(schema, RESULT_TABLE)
    q = sql.Literal(queue)

    out: list[tuple[sql.Composable, str]] = []

    def add(stmt: sql.Composable, shown: str | None = None) -> None:
        out.append((stmt, shown))

    if password is not None:
        add(
            sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
                r, sql.Literal(password)
            ),
            f'ALTER ROLE "{role}" WITH LOGIN PASSWORD {REDACTED}',
        )
    add(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(database), r))
    add(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(s, r))
    # Start from nothing in the schema, so a grant added by hand (or by an
    # older version of this command) does not survive a re-run.
    add(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}").format(s, r))
    add(sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA {} FROM {}").format(s, r))
    add(sql.SQL("GRANT SELECT, UPDATE, DELETE ON {} TO {}").format(msg, r))
    # ON CONFLICT (task_id) needs SELECT on the conflict column -- only that
    # column: the role can learn which task ids have a result, never a result.
    add(sql.SQL("GRANT INSERT, SELECT (task_id) ON {} TO {}").format(res, r))
    add(sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY").format(msg))
    add(sql.SQL("DROP POLICY IF EXISTS {} ON {}").format(sql.Identifier(POLICY), msg))
    add(
        sql.SQL(
            "CREATE POLICY {} ON {} FOR ALL TO {} USING (queue_name = {}) "
            "WITH CHECK (queue_name = {})"
        ).format(sql.Identifier(POLICY), msg, r, q, q)
    )
    return out


class Command(BaseCommand):
    help = (
        "Create or update the least-privilege role the code sandbox connects as: "
        "claim, renew and ack its own queue's messages, and write task results. "
        "Idempotent."
    )

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--role", default="unstract_sandbox")
        parser.add_argument(
            "--queue",
            default="sandbox_codegen",
            help="The only queue the role can see (default: sandbox_codegen).",
        )
        parser.add_argument(
            "--schema",
            default=None,
            help="Schema holding the queue tables (default: settings.DB_SCHEMA).",
        )
        parser.add_argument(
            "--print-sql",
            action="store_true",
            help="Print the SQL instead of running it. Writes nothing.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        role = options["role"]
        schema = options["schema"] or settings.DB_SCHEMA
        database = connection.settings_dict["NAME"]
        password = os.environ.get(SECRET_ENV_VAR) or None
        print_only = options["print_sql"]

        if print_only:
            self._print(role, schema, database, options["queue"])
            return

        with transaction.atomic(), connection.cursor() as cur:
            self._check_safe(cur, role, schema)
            role_exists = self._role_exists(cur, role)
            if not role_exists and password is None:
                raise CommandError(
                    f"Role {role!r} does not exist. Set {SECRET_ENV_VAR} to create it."
                )
            if not role_exists:
                cur.execute(
                    sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role))
                )
            for stmt, _ in _statements(
                role=role,
                schema=schema,
                database=database,
                queue=options["queue"],
                password=password,
            ):
                cur.execute(stmt)

        verb = "Created" if not role_exists else "Updated"
        note = "" if password is not None else " (password unchanged)"
        self.stdout.write(
            self.style.SUCCESS(
                f"{verb} role {role!r} for queue {options['queue']!r} "
                f"in schema {schema!r}{note}."
            )
        )

    def _print(self, role, schema, database, queue) -> None:
        with connection.cursor() as cur:
            self.stdout.write(f'-- CREATE ROLE "{role}" NOLOGIN;  (if it does not exist)')
            for stmt, shown in _statements(
                role=role,
                schema=schema,
                database=database,
                queue=queue,
                password=REDACTED,
            ):
                self.stdout.write((shown or stmt.as_string(cur.connection)) + ";")

    @staticmethod
    def _role_exists(cur, role: str) -> bool:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [role])
        return cur.fetchone() is not None

    @staticmethod
    def _check_safe(cur, role: str, schema: str) -> None:
        """Refuse when enabling RLS would lock someone out or not bind the owner.

        * The connecting role must own ``pg_queue_message``: only the owner can
          enable RLS, and the owner's bypass is what keeps the app working.
        * ``FORCE ROW LEVEL SECURITY`` must be off, or the app (as owner) would
          be bound by a policy that only names the sandbox and see nothing.
        * No role other than the owner and the sandbox role may hold privileges
          on the table: under RLS, a role with no policy sees no rows.
        """
        cur.execute(
            """
            SELECT pg_get_userbyid(c.relowner), c.relforcerowsecurity,
                   pg_has_role(current_user, c.relowner, 'USAGE')
              FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = %s AND c.relname = %s
            """,
            [schema, QUEUE_TABLE],
        )
        row = cur.fetchone()
        if row is None:
            raise CommandError(f"{schema}.{QUEUE_TABLE} does not exist. Migrate first.")
        owner, forced, is_owner = row
        if not is_owner:
            raise CommandError(
                f"Run this as the owner of {schema}.{QUEUE_TABLE} ({owner!r}), "
                f"not {connection.settings_dict['USER']!r}."
            )
        if forced:
            raise CommandError(
                f"{schema}.{QUEUE_TABLE} has FORCE ROW LEVEL SECURITY: the "
                "application would be bound by the sandbox policy. Turn it off first."
            )
        cur.execute(
            """
            SELECT DISTINCT grantee FROM information_schema.role_table_grants
             WHERE table_schema = %s AND table_name = %s
               AND grantee NOT IN (%s, %s, 'PUBLIC')
            """,
            [schema, QUEUE_TABLE, owner, role],
        )
        others = sorted(r[0] for r in cur.fetchall())
        # A superuser bypasses RLS like the owner does; leave those out.
        if others:
            cur.execute(
                "SELECT rolname FROM pg_roles WHERE rolname = ANY(%s) AND rolsuper",
                [others],
            )
            supers = {r[0] for r in cur.fetchall()}
            others = [o for o in others if o not in supers]
        if others:
            raise CommandError(
                f"Roles {others} also use {schema}.{QUEUE_TABLE}. Enabling row-level "
                "security would hide every row from them. Give each a policy, or "
                "revoke its access, first."
            )
