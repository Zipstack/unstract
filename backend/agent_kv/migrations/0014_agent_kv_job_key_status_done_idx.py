"""Index `agent_kv_job` for the rules screen's field-suggestion lookup.

`AgentKVHitlFieldsView` asks for the newest completed job for one key, to
offer its extracted key names as rule fields. Without an index that
`ORDER BY completed_at DESC LIMIT 1` sorts every job the key has ever run,
and the cost grows with the key's history -- the same class of defect as
`d95bfea05`.

**Built CONCURRENTLY (`atomic = False`), unlike the plain `AddIndex` this
started as.** `agent_kv_job` is the per-request row of an extraction API and
is the one table in this app that grows without bound. A plain
`CREATE INDEX` takes `ACCESS EXCLUSIVE` on it for the whole build, blocking
every read and write -- and `entrypoint.sh` migrates before gunicorn starts,
so that lock lands at deploy with the API queued behind it. The precedent
for doing it properly is `account_v2.0012_platform_key_key_idx`, justified
there on a table of 4.6 MB.

To build it out of band first, so the migration no-ops on `IF NOT EXISTS`:

    SET search_path TO unstract;  -- or whatever DB_SCHEMA is set to
    CREATE INDEX CONCURRENTLY IF NOT EXISTS agent_kv_job_key_status_done
        ON agent_kv_job (api_key_id, status, completed_at);

A CONCURRENTLY build waits for every transaction older than it to finish, so
a long-running or idle-in-transaction session can hold `migrate` open. If the
build is interrupted the index is left INVALID and every later `migrate`
stops on the assertion below until it is dropped:
`DROP INDEX CONCURRENTLY IF EXISTS agent_kv_job_key_status_done;` then re-run.
"""

from django.db import migrations, models

INDEX_NAME = "agent_kv_job_key_status_done"

INDEX_DEF_SUFFIX = "USING btree (api_key_id, status, completed_at)"

# IF NOT EXISTS matches on name alone, so a hand-built index with different
# columns would be kept while Django recorded this definition into model
# state. An interrupted CONCURRENTLY build likewise leaves an INVALID index
# that costs on every write and is never read. Fail loudly on both rather
# than diverge silently. Same guard as account_v2 0012.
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
        ("agent_kv", "0013_hitl_config_and_ttl"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    sql=(
                        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
                        'ON "agent_kv_job" (api_key_id, status, completed_at);'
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
                        fields=["api_key", "status", "completed_at"], name=INDEX_NAME
                    ),
                ),
            ],
        ),
    ]
