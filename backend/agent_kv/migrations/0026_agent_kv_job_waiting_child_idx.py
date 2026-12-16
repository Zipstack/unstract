"""A partial index for the expiry sweep's waiting-follower arm.

`queueing.fail_expired_queued_jobs` grew a second arm this round --
`WAITING_FOLLOWER`, a multi-extractor child that has been offered a slot and
refused one -- and it ran unindexed on a table this PR indexes everywhere
else. `0022_agent_kv_job_queued_idx` was added with the explicit argument that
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

See `0021_agent_kv_job_batch_idx` for the CONCURRENTLY/entrypoint hazard that
the guard below exists for, and `0022` for the full operator runbook: the same
`IF NOT EXISTS`-matches-on-name-alone and INVALID-after-interrupted-build
traps apply here unchanged.
"""

from django.db import migrations, models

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

_ASSERT_INDEX_MATCHES = f"""
DO $$
DECLARE
    idx_def text;
    idx_valid boolean;
    drop_hint text;
BEGIN
    drop_hint := format(
        'DROP INDEX CONCURRENTLY IF EXISTS %I.%I;',
        current_schema(), '{INDEX_NAME}'
    );
    SELECT pg_get_indexdef(i.indexrelid), i.indisvalid
      INTO idx_def, idx_valid
      FROM pg_index i
      JOIN pg_class c ON c.oid = i.indexrelid
      JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE c.relname = '{INDEX_NAME}'
       AND n.nspname = current_schema();

    IF idx_def IS NULL THEN
        RAISE EXCEPTION
            '{INDEX_NAME} is missing after its CREATE INDEX reported success. '
            'The expiry sweep would fall back to a BitmapOr over every '
            'multi-extractor child row ever created, with nothing to say so.';
    END IF;

    IF NOT idx_valid THEN
        RAISE EXCEPTION
            '{INDEX_NAME} exists but is INVALID, which an interrupted '
            'CONCURRENTLY build leaves behind: it costs on every write and is '
            'never read. Drop it and re-run: %', drop_hint;
    END IF;

    IF position('{_SQL_DEF_SUFFIX}' in idx_def) = 0 THEN
        RAISE EXCEPTION
            '{INDEX_NAME} exists with a predicate this migration did not '
            'write, so IF NOT EXISTS kept it while Django recorded ours into '
            'model state. A partial index whose predicate does not match the '
            'query is simply never used. Found: % -- expected to contain: %. '
            'Fix with: %', idx_def, '{_SQL_DEF_SUFFIX}', drop_hint;
    END IF;
END $$;
"""


class Migration(migrations.Migration):
    # CREATE / DROP INDEX CONCURRENTLY cannot run inside a transaction block.
    atomic = False

    dependencies = [
        ("agent_kv", "0025_agent_kv_job_queued_at"),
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
                migrations.RunSQL(
                    sql=_ASSERT_INDEX_MATCHES, reverse_sql=migrations.RunSQL.noop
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
