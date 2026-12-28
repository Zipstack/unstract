"""A partial index for the expiry sweep's waiting-follower arm.

`queueing.fail_expired_queued_jobs` grew a second arm this round --
`WAITING_FOLLOWER`, a multi-extractor child that has been offered a slot and
refused one -- and it ran unindexed on a table this PR indexes everywhere
else. `0026_agent_kv_job_queued_idx` was added with the explicit argument that
the promoter must not scan the backlog it is draining; the expiry runs on the
same tick and got no equivalent.

Nothing existing covers it. The queued partial index excludes followers by its
`dispatch_payload IS NOT NULL` predicate (a child carries `dispatch_spec` and
never a payload), the batch partial index excludes them because children never
get a `batch_id`, and there is no plain `created_at` index. The best plan
available was a BitmapOr over `agent_kv_job_parent_idx`, which matches every
multi-extractor child row EVER created -- and job rows are retained for audit
indefinitely, so that set only grows.

**Keyed on `created_at` alone, not `(organization_id, created_at)` like 0022.**
The two queries differ: `promote_for_organization` filters by organisation, so
an org-leading key is right there, while this sweep is installation-wide and
orders by `created_at` with a LIMIT. Leading with `organization_id` would make
this index unusable for the very query it exists for.

See `0025_agent_kv_job_batch_idx` for the CONCURRENTLY/entrypoint hazard that
the guard below exists for, and `0022` for the full operator runbook: the same
`IF NOT EXISTS`-matches-on-name-alone and INVALID-after-interrupted-build
traps apply here unchanged.
"""

from django.db import migrations, models

from agent_kv.migrations._index_guard import assert_index_matches

INDEX_NAME = "agent_kv_job_waiting_child_idx"

# Spelled exactly as Postgres renders it back, since the assertion below
# compares `pg_get_indexdef` output: fully parenthesised, the enum compared as
# text, and the AND chain in the order written. VERIFIED against a real
# migrate rather than predicted -- see this migration's test.
INDEX_DEF_SUFFIX = (
    "USING btree (created_at) "
    "WHERE (((status)::text = 'PENDING'::text) "
    "AND (dispatched_at IS NULL) AND (task_id IS NULL) "
    "AND (parent_id IS NOT NULL) AND (queued_at IS NOT NULL))"
)

# Doubled for the same reason as 0022: this is interpolated into SQL string
# literals, and plpgsql compiles the expression only when control reaches it,
# so an unescaped quote breaks on the SUCCESS path.
_SQL_DEF_SUFFIX = INDEX_DEF_SUFFIX.replace("'", "''")


class Migration(migrations.Migration):
    # CREATE / DROP INDEX CONCURRENTLY cannot run inside a transaction block.
    atomic = False

    # `RunPython` is read as a data migration because the guard cannot see
    # what a function does. This one WRITES NOTHING: it reads
    # `pg_get_indexdef` and `pg_index.indisvalid` out of the system catalogue
    # for the index the operation above just built, and raises if the answer
    # is not what the model declares. No released table is read or written, no
    # row is touched, and the previous release cannot observe it at all.
    # `_index_guard`'s docstring says why this is not the `DO $$` block its
    # released siblings use.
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
        ("agent_kv", "0027_agent_kv_job_queued_at"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    sql=(
                        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
                        'ON "agent_kv_job" (created_at) '
                        "WHERE status = 'PENDING' "
                        "AND dispatched_at IS NULL "
                        "AND task_id IS NULL "
                        "AND parent_id IS NOT NULL "
                        "AND queued_at IS NOT NULL;"
                    ),
                    reverse_sql=f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME};",
                ),
                # The assertion is `RunPython`, not a `DO $$` block: see
                # `_index_guard`. Reverse is a no-op -- the DROP above is
                # already `IF EXISTS`, so there is nothing left to assert.
                migrations.RunPython(
                    assert_index_matches(INDEX_NAME, INDEX_DEF_SUFFIX),
                    migrations.RunPython.noop,
                ),
            ],
            state_operations=[
                migrations.AddIndex(
                    model_name="agentkvjob",
                    index=models.Index(
                        fields=["created_at"],
                        name=INDEX_NAME,
                        condition=models.Q(
                            status="PENDING",
                            dispatched_at__isnull=True,
                            task_id__isnull=True,
                            parent__isnull=False,
                            queued_at__isnull=False,
                        ),
                    ),
                ),
            ],
        ),
    ]
