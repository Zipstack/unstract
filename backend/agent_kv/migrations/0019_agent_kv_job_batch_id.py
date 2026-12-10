"""Group the N jobs of one multi-file submit under a `batch_id`.

`POST /api/v1/agentic-extract/` now accepts up to 32 documents and creates one
job per document, so a caller who submitted a batch holds one handle instead
of N job ids. `GET .../batches/{batch_id}` is what that handle opens, and this
column is what it looks up.

NULL for every job that predates this and for every single-file submit through
the legacy `file` field, whose response carries no batch handle -- see the
field's own comment for why it is not backfilled with the job's own id.

**The index is built CONCURRENTLY (`atomic = False`), not with a plain
`AddIndex`.** `agent_kv_job` is the per-request row of an extraction API and
the one table in this app that grows without bound; a plain `CREATE INDEX`
takes `ACCESS EXCLUSIVE` on it for the whole build, and `entrypoint.sh`
migrates before gunicorn starts, so that lock lands at deploy with the API
queued behind it. Same reasoning, same shape and the same guard as
`0014_agent_kv_job_key_status_done_idx`; read that one before changing this.

The `AddField` is left in this non-atomic migration rather than split into its
own: adding a NULLable column with no default is a catalog-only change in
Postgres, one statement, no table rewrite, so it needs no transaction of its
own to be safe to repeat.

To build the index out of band first, so the migration no-ops on
`IF NOT EXISTS`:

    SET search_path TO unstract;  -- or whatever DB_SCHEMA is set to
    CREATE INDEX CONCURRENTLY IF NOT EXISTS agent_kv_job_batch_idx
        ON agent_kv_job (batch_id);

A CONCURRENTLY build waits for every transaction older than it to finish, so a
long-running or idle-in-transaction session can hold `migrate` open. If the
build is interrupted the index is left INVALID and every later `migrate` stops
on the assertion below until it is dropped:
`DROP INDEX CONCURRENTLY IF EXISTS agent_kv_job_batch_idx;` then re-run.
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
BEGIN
    SELECT pg_get_indexdef(i.indexrelid), i.indisvalid INTO idx_def, idx_valid
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_index i ON i.indexrelid = c.oid
    WHERE c.relname = '{INDEX_NAME}' AND n.nspname = current_schema();

    IF idx_def IS NULL THEN
        RAISE EXCEPTION 'Index {INDEX_NAME} is missing from schema % after CREATE INDEX.', current_schema();
    END IF;

    IF NOT idx_valid THEN
        RAISE EXCEPTION 'Index {INDEX_NAME} exists but is INVALID (a prior CREATE INDEX CONCURRENTLY was interrupted). Drop it and re-run: DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME};';
    END IF;

    IF idx_def NOT LIKE '%{INDEX_DEF_SUFFIX}' THEN
        RAISE EXCEPTION 'Index {INDEX_NAME} exists with an unexpected definition (%), expected {INDEX_DEF_SUFFIX}. Drop it and re-run: DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME};', idx_def;
    END IF;
END
$$;
"""


class Migration(migrations.Migration):
    # CREATE / DROP INDEX CONCURRENTLY cannot run inside a transaction block.
    atomic = False

    dependencies = [
        ("agent_kv", "0018_agent_kv_job_dispatch_payload"),
    ]

    operations = [
        migrations.AddField(
            model_name="agentkvjob",
            name="batch_id",
            field=models.UUIDField(
                blank=True,
                db_comment=(
                    "Groups the jobs created by one multi-file submit. NULL for "
                    "a single-file submit through the legacy `file` field."
                ),
                null=True,
            ),
        ),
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
