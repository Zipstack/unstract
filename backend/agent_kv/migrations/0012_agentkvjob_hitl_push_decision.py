"""What the review rules decided for a job, in the evaluator's own words.

Blank rather than nullable, matching `hitl_queue_class` beside it: every
existing row can honestly take `""`, because none of them were submitted with
rules, and the read sites all test truthiness rather than `is not None`.

Bounded at 512 because the text is built from the caller's own rule values.

**The column keeps a database default, which Django does not leave it.** The
schema editor emits `ADD COLUMN ... DEFAULT '' NOT NULL` and then immediately
`ALTER COLUMN ... DROP DEFAULT` (`skip_default_on_alter` is MySQL-only), and
`entrypoint.sh` migrates before gunicorn starts -- so between the migration
and the last old pod retiring, an INSERT from code that predates this column
omits it, finds no default, and fails the NOT NULL. A code-only rollback
leaves submit in that state for as long as the rollback lasts.

`0008` and `0010` already ship this shape on the same table, so this is not a
new hazard; it is the one instance of it this change is responsible for.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("agent_kv", "0011_agentkvjob_hitl_rules"),
    ]

    operations = [
        migrations.AddField(
            model_name="agentkvjob",
            name="hitl_push_decision",
            field=models.CharField(blank=True, default="", max_length=512),
        ),
        migrations.RunSQL(
            "ALTER TABLE agent_kv_job ALTER COLUMN hitl_push_decision SET DEFAULT ''",
            reverse_sql=(
                "ALTER TABLE agent_kv_job ALTER COLUMN hitl_push_decision DROP DEFAULT"
            ),
        ),
    ]
