"""Add `agent_kv_job.hitl_packet_id`.

A plain `AddField`, unlike `0019`'s index: Postgres 11 and later add a column
with a non-volatile default by recording the default in the catalogue rather
than rewriting the table, so this takes a brief ACCESS EXCLUSIVE lock and no
table scan. `0019` needed `CREATE INDEX CONCURRENTLY` because building an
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
    ]
