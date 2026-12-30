"""Index every job, children included, by organization and creation time.

Serves the page cap's count, `page_ledger.platform_pages_used`: one
organization's platform-funded jobs since a date, multi-extractor children
included (the children are what it counts). It runs under the organization's
advisory lock on every platform-funded submit, so an unindexed count would be a
scan of the organization's whole history inside that lock. The index from 0020
has the same columns but is partial on ``parent_id IS NULL`` (the dashboard
leaves children out), so it cannot serve a count that reads them.

Built CONCURRENTLY, with the same operational rules as 0020: it can be built out
of band before the deploy, and an interrupted build leaves an INVALID index that
must be dropped before re-running::

    DROP INDEX CONCURRENTLY IF EXISTS agent_kv_job_org_created_all;

The post-build assertion is `_index_guard`'s `RunPython`, as in 0028.
"""

from django.db import migrations, models

from agent_kv.migrations._index_guard import assert_index_matches

INDEX_NAME = "agent_kv_job_org_created_all"

# Spelled as Postgres renders it back through `pg_get_indexdef`.
INDEX_DEF_SUFFIX = "USING btree (organization_id, created_at)"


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
        ("agent_kv", "0030_agent_kv_org_page_limit"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    sql=(
                        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
                        'ON "agent_kv_job" (organization_id, created_at);'
                    ),
                    reverse_sql=f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME};",
                ),
                # Reverse is a no-op -- the DROP above is already `IF EXISTS`,
                # so there is nothing left to assert.
                migrations.RunPython(
                    assert_index_matches(INDEX_NAME, INDEX_DEF_SUFFIX),
                    migrations.RunPython.noop,
                ),
            ],
            state_operations=[
                migrations.AddIndex(
                    model_name="agentkvjob",
                    index=models.Index(
                        fields=["organization", "created_at"],
                        name=INDEX_NAME,
                    ),
                ),
            ],
        ),
    ]
