"""Add `agent_kv_job.hitl_packet_id`.

A plain `AddField`, unlike `0021`'s index: Postgres 11 and later add a column
with a non-volatile default by recording the default in the catalogue rather
than rewriting the table, so this takes a brief ACCESS EXCLUSIVE lock and no
table scan. `0021` needed `CREATE INDEX CONCURRENTLY` because building an
index over an unbounded table is the part that takes time -- that reasoning
does not transfer here, and running this one non-atomically would buy nothing.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("agent_kv", "0019_agent_kv_job_batch_id"),
    ]

    operations = [
        migrations.AddField(
            model_name="agentkvjob",
            name="hitl_packet_id",
            field=models.CharField(
                blank=True,
                db_comment=(
                    "Review packet named at submit. Takes precedence over "
                    "hitl_queue_name and hitl_rules: a packet push is "
                    "unconditional. Empty when the caller named none."
                ),
                default="",
                max_length=32,
            ),
        ),
        # The schema editor emits `ADD COLUMN ... DEFAULT '' NOT NULL` then
        # `ALTER COLUMN ... DROP DEFAULT`, so this puts the default back.
        # `entrypoint.sh` migrates before gunicorn starts, so old pods INSERT
        # against the new schema without this column for the length of the
        # rollout; without the default those INSERTs violate NOT NULL. Same
        # reasoning as `0012`.
        migrations.RunSQL(
            "ALTER TABLE agent_kv_job ALTER COLUMN hitl_packet_id SET DEFAULT ''",
            reverse_sql=(
                "ALTER TABLE agent_kv_job ALTER COLUMN hitl_packet_id DROP DEFAULT"
            ),
        ),
    ]
