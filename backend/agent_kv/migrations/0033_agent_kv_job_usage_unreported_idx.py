"""Index the billable jobs still awaiting a usage report.

Serves the usage-report sweep, `usage_reporting.UNREPORTED`: jobs with a
``pages_billable`` and no ``usage_reported_at``, oldest first. Partial, so it
holds only the rows awaiting a report, not the table that grows without bound.

Built CONCURRENTLY, with the same operational rules as 0020 and 0031: it can be
built out of band before the deploy, and an interrupted build leaves an INVALID
index that must be dropped before re-running::

    DROP INDEX CONCURRENTLY IF EXISTS agent_kv_job_usage_unrep_idx;

The post-build assertion is `_index_guard`'s `RunPython`, as in 0031.
"""

from django.db import migrations, models

from agent_kv.migrations._index_guard import assert_index_matches

INDEX_NAME = "agent_kv_job_usage_unrep_idx"

# Spelled as Postgres renders it back through `pg_get_indexdef`.
INDEX_DEF_SUFFIX = (
    "USING btree (completed_at) "
    "WHERE ((pages_billable IS NOT NULL) AND (usage_reported_at IS NULL))"
)


class Migration(migrations.Migration):
    # CREATE / DROP INDEX CONCURRENTLY cannot run inside a transaction block.
    atomic = False

    # `RunPython` is read as a data migration because the guard cannot see
    # what a function does. This one WRITES NOTHING: it reads
    # `pg_get_indexdef` and `pg_index.indisvalid` out of the system catalogue
    # for the index the operation above just built, and raises if the answer
    # is not what the model declares. No released table is read or written, no
    # row is touched, and the previous release cannot observe it at all.
    backward_compat_waivers = [
        {
            "op": "0.db.1",
            "rule": "data-migration",
            "reason": (
                "Reads the system catalogue to assert the index just built "
                "matches the model; writes no table and touches no row."
            ),
        },
    ]

    dependencies = [
        ("agent_kv", "0032_agent_kv_job_usage_report"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    sql=(
                        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
                        'ON "agent_kv_job" (completed_at) '
                        "WHERE pages_billable IS NOT NULL "
                        "AND usage_reported_at IS NULL;"
                    ),
                    reverse_sql=f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME};",
                ),
                migrations.RunPython(
                    assert_index_matches(INDEX_NAME, INDEX_DEF_SUFFIX),
                    migrations.RunPython.noop,
                ),
            ],
            state_operations=[
                migrations.AddIndex(
                    model_name="agentkvjob",
                    index=models.Index(
                        fields=["completed_at"],
                        name=INDEX_NAME,
                        condition=models.Q(
                            pages_billable__isnull=False,
                            usage_reported_at__isnull=True,
                        ),
                    ),
                ),
            ],
        ),
    ]
