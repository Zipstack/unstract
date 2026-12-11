"""Build the partial index on the QUEUE PREDICATE, CONCURRENTLY.

`queue_depth` counts and the promoter selects FIFO on exactly
`queueing.QUEUED` + `organization`, and both run on every submit and every
sweep tick -- on the one table in this app that grows without bound. The
existing `(organization, status)` index narrows to PENDING but not to QUEUED,
and with queueing a saturated organisation's PENDING rows are precisely the
ones that accumulate, so without this each promotion scans the backlog it is
trying to drain.

Non-atomic and column-free for the same reason as `0021`: a migration is
recorded only once its last operation succeeds, so a column added here would be
re-applied by the replay after an interrupted build and die on
`DuplicateColumn`. Everything below is idempotent.

**Built CONCURRENTLY (`atomic = False`).** Same reasoning, same shape and the
same guard as `0014` and `0021`; read those before changing this.

To build it out of band first, so the migration no-ops on `IF NOT EXISTS`:

    SET search_path TO unstract;  -- or whatever DB_SCHEMA is set to
    CREATE INDEX CONCURRENTLY IF NOT EXISTS agent_kv_job_queued_idx
        ON agent_kv_job (organization_id, created_at)
        WHERE status = 'PENDING'
          AND dispatched_at IS NULL
          AND dispatch_payload IS NOT NULL;

If the build is interrupted the index is left INVALID and every later `migrate`
stops on the assertion below until it is dropped:
    SET search_path TO unstract;  -- or whatever DB_SCHEMA is set to
    DROP INDEX CONCURRENTLY IF EXISTS agent_kv_job_queued_idx;

then re-run. Without the `search_path` line `IF EXISTS` matches nothing in the
default schema and reports success, leaving the index in place.

**And that does NOT stop the deploy.** `backend/entrypoint.sh` has no `set -e`:
`manage.py migrate` at `:29` is unguarded and `gunicorn` at `:97` runs
unconditionally, so the pods come up GREEN serving a half-migrated schema. Worse,
Django aborts the whole `migrate` at the FIRST failure, so every later migration
in the project -- not just this app's -- silently never applies while nothing
reports a problem. The symptom reaches you as unrelated errors from whichever
app owned the next migration. Check `showmigrations` after any deploy that
touches this, rather than trusting a green rollout.

Run these in an INTERACTIVE `psql` session, where each statement is its own
transaction. Do NOT paste them into a single `psql -c "..."`: that sends both
statements in ONE transaction and `CONCURRENTLY` cannot run inside a
transaction block, so the whole thing errors and does nothing. For a one-liner,
drop the `SET` and schema-qualify the index instead -- which is the form the
runtime hint below prints, and why it prints it without a `SET`.
"""

from django.db import migrations, models

INDEX_NAME = "agent_kv_job_queued_idx"

# The predicate must be spelled exactly as Postgres renders it back, since the
# assertion below compares `pg_get_indexdef` output: fully parenthesised, with
# the enum compared as text. Postgres preserves the AND chain's order as
# written, so this follows the order the model declares.
INDEX_DEF_SUFFIX = (
    "USING btree (organization_id, created_at) "
    "WHERE (((status)::text = 'PENDING'::text) "
    "AND (dispatched_at IS NULL) AND (dispatch_payload IS NOT NULL))"
)

# `INDEX_DEF_SUFFIX` carries single quotes, and it is interpolated into SQL
# string literals below. Unescaped, each one closes the literal early and the
# statement will not parse -- and because plpgsql compiles an expression only
# when control reaches it, that break surfaces on the SUCCESS path, where the
# two guards above pass and the comparison actually runs. Doubling them is what
# makes the literal hold. Verified against pg15; `0021`'s suffix has no quotes,
# which is why this is the first migration here that needs it.
_SQL_DEF_SUFFIX = INDEX_DEF_SUFFIX.replace("'", "''")

# IF NOT EXISTS matches on name alone, so a hand-built index with a different
# predicate would be kept while Django recorded this definition into model
# state -- and a partial index whose predicate does not match the query is
# simply never used, with nothing to say so. An interrupted CONCURRENTLY build
# likewise leaves an INVALID index that costs on every write and is never read.
# Fail loudly on both. Same guard as agent_kv 0014 and 0021.
_ASSERT_INDEX_MATCHES = f"""
DO $$
DECLARE
    idx_def text;
    idx_valid boolean;
    drop_hint text;
BEGIN
    -- Schema-qualified: a bare name resolves against the session's
    -- search_path, so an operator pasting the hint into a fresh psql session
    -- would drop nothing and be told it succeeded.
    drop_hint := format(
        'DROP INDEX CONCURRENTLY IF EXISTS %I.%I;',
        current_schema(), '{INDEX_NAME}'
    );
    SELECT pg_get_indexdef(i.indexrelid), i.indisvalid INTO idx_def, idx_valid
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_index i ON i.indexrelid = c.oid
    WHERE c.relname = '{INDEX_NAME}' AND n.nspname = current_schema();

    IF idx_def IS NULL THEN
        RAISE EXCEPTION 'Index {INDEX_NAME} is missing from schema % after CREATE INDEX.', current_schema();
    END IF;

    IF NOT idx_valid THEN
        RAISE EXCEPTION 'Index {INDEX_NAME} exists but is INVALID (a prior CREATE INDEX CONCURRENTLY was interrupted). Drop it and re-run: %', drop_hint;
    END IF;

    IF idx_def NOT LIKE '%{_SQL_DEF_SUFFIX}' THEN
        RAISE EXCEPTION 'Index {INDEX_NAME} exists with an unexpected definition (%), expected {_SQL_DEF_SUFFIX}. A partial index whose predicate does not match queueing.QUEUED is never used. Drop it and re-run: %', idx_def, drop_hint;
    END IF;
END
$$;
"""


class Migration(migrations.Migration):
    # CREATE / DROP INDEX CONCURRENTLY cannot run inside a transaction block.
    atomic = False

    dependencies = [
        ("agent_kv", "0021_agent_kv_job_batch_idx"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    sql=(
                        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
                        'ON "agent_kv_job" (organization_id, created_at) '
                        "WHERE status = 'PENDING' "
                        "AND dispatched_at IS NULL "
                        "AND dispatch_payload IS NOT NULL;"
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
                        fields=["organization", "created_at"],
                        name=INDEX_NAME,
                        condition=models.Q(
                            status="PENDING",
                            dispatched_at__isnull=True,
                            dispatch_payload__isnull=False,
                        ),
                    ),
                ),
            ],
        ),
    ]
