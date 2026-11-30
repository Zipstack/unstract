"""What the review rules decided for a job, in the evaluator's own words.

Blank rather than nullable, matching `hitl_queue_class` beside it: every
existing row can honestly take `""`, because none of them were submitted with
rules, and the read sites all test truthiness rather than `is not None`.

Bounded at 512 because the text is built from the caller's own rule values.

**The column keeps a database default, which Django does not leave it.** The
schema editor emits `ADD COLUMN ... DEFAULT '' NOT NULL` and then immediately
`ALTER COLUMN ... DROP DEFAULT` (`skip_default_on_alter` is MySQL-only), so
the `RunSQL` below puts the default back. With it, an INSERT from code that
predates this column omits it and still succeeds -- which matters because
`entrypoint.sh` migrates before gunicorn starts, so old pods are serving
against the new schema for the length of the rollout.

`0008` and `0010` add columns to this table without that `RunSQL`, so they
carry the hazard this one does not. Nothing is planned for them here.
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
