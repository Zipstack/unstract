"""Build the partial index behind `GET .../batches/{batch_id}`, CONCURRENTLY.

Split from `0019`, which adds the column: this migration is non-atomic, and a
migration is recorded only once its last operation succeeds, so a column added
here would be re-applied by the replay after an interrupted build and die on
`DuplicateColumn` -- taking every backend pod with it, since `entrypoint.sh`
migrates before gunicorn starts. Everything below is idempotent and safe to
re-run on its own.

**Built CONCURRENTLY (`atomic = False`), not with a plain `AddIndex`.**
`agent_kv_job` is the per-request row of an extraction API and the one table in
this app that grows without bound; a plain `CREATE INDEX` takes
`ACCESS EXCLUSIVE` on it for the whole build, and that lock would land at
deploy with the API queued behind it. Same reasoning, same shape and the same
guard as `0014_agent_kv_job_key_status_done_idx`; read that one before changing
this.

To build the index out of band first, so the migration no-ops on
`IF NOT EXISTS`:

    SET search_path TO unstract;  -- or whatever DB_SCHEMA is set to
    CREATE INDEX CONCURRENTLY IF NOT EXISTS agent_kv_job_batch_idx
        ON agent_kv_job (batch_id) WHERE batch_id IS NOT NULL;

Run these in an INTERACTIVE `psql` session, where each statement is its own
transaction. Do NOT paste them into a single `psql -c "..."`: that sends both
statements in ONE transaction and `CONCURRENTLY` cannot run inside a
transaction block, so the whole thing errors and does nothing. For a one-liner,
drop the `SET` and qualify the TABLE -- `ON unstract.agent_kv_job (...)`. Note it
is the table, NOT the index: `CREATE INDEX` takes a bare index name (the index
is always created in the schema of its parent table), so the identifier that
resolves against `search_path` here is the table. The runtime DROP hint below
qualifies the index name instead, which is correct for `DROP INDEX` and does
not carry over to this statement.

The definition check also fires on a database that applied an **earlier,
pre-split `0019`** -- the version of that migration which created this index
itself, before the index was moved here. That state exists only on a developer
machine that migrated from an intermediate commit of this branch: `0019`
onwards are all unreleased, so no staging or production database can be in it.
The fix there is the same `DROP INDEX` the message prints, and the check is
deliberately *not* relaxed to tolerate it -- an index whose definition differs
from the one the model declares is exactly what this guard exists to catch.

A CONCURRENTLY build waits for every transaction older than it to finish, so a
long-running or idle-in-transaction session can hold `migrate` open. If the
build is interrupted the index is left INVALID and every later `migrate` stops
on the assertion below until it is dropped:
`DROP INDEX CONCURRENTLY IF EXISTS agent_kv_job_batch_idx;` then re-run.

**And that does NOT stop the deploy.** `backend/entrypoint.sh` has no `set -e`,
so an unguarded `manage.py migrate` is followed by an unconditional `gunicorn`
and the pods come up GREEN serving a half-migrated schema. Worse, Django aborts
the whole `migrate` at the FIRST failure, so every later migration in the
project -- not just this app's -- silently never applies while nothing reports a
problem. The symptom reaches you as unrelated errors from whichever app owned
the next migration. Check `showmigrations` after any deploy that touches this,
rather than trusting a green rollout.
"""

from django.db import migrations, models

INDEX_NAME = "agent_kv_job_batch_idx"

# PARTIAL. `batch_id` is NULL for every single-document submit -- the legacy
# `file` form -- on the one table this app has that grows without bound, so a
# full index would carry an entry per non-batch job to serve a lookup that can
# never match one. The predicate must be spelled exactly as Postgres renders
# it back, since the assertion below compares `pg_get_indexdef` output.
INDEX_DEF_SUFFIX = "USING btree (batch_id) WHERE (batch_id IS NOT NULL)"

# IF NOT EXISTS matches on name alone, so a hand-built index with different
# columns would be kept while Django recorded this definition into model
# state. An interrupted CONCURRENTLY build likewise leaves an INVALID index
# that costs on every write and is never read. Fail loudly on both rather
# than diverge silently. Same guard as agent_kv 0014.
_ASSERT_INDEX_MATCHES = f"""
DO $$
DECLARE
    idx_def text;
    idx_valid boolean;
    drop_hint text;
BEGIN
    -- Schema-QUALIFIED, and deliberately without a `SET search_path`
    -- alongside it. A bare index name resolves against the session's
    -- `search_path`, which for an operator pasting this out of a migration
    -- failure is almost never the schema the index is in -- so it matches
    -- nothing, reports success, and the next `migrate` stops here again.
    --
    -- Qualifying the name fixes that on its own. Prefixing a `SET` would
    -- break it instead: `psql -c` runs multiple statements in ONE
    -- transaction, and `DROP INDEX CONCURRENTLY cannot run inside a
    -- transaction block`, so the pasted hint would error and drop nothing.
    -- Verified both ways against pg15.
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

    IF idx_def NOT LIKE '%{INDEX_DEF_SUFFIX}' THEN
        RAISE EXCEPTION 'Index {INDEX_NAME} exists with an unexpected definition (%), expected {INDEX_DEF_SUFFIX}. Drop it and re-run: %', idx_def, drop_hint;
    END IF;
END
$$;
"""


class Migration(migrations.Migration):
    # CREATE / DROP INDEX CONCURRENTLY cannot run inside a transaction block.
    atomic = False

    dependencies = [
        ("agent_kv", "0020_agent_kv_job_hitl_packet_id"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    sql=(
                        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
                        'ON "agent_kv_job" (batch_id) '
                        "WHERE batch_id IS NOT NULL;"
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
                        fields=["batch_id"],
                        name=INDEX_NAME,
                        condition=models.Q(batch_id__isnull=False),
                    ),
                ),
            ],
        ),
    ]
