"""Index `agent_kv_job.parent_id` without blocking writes.

0018 added `parent` with `db_index=False`, so the column arrived in a fast,
transactional migration. This builds the index the FK would otherwise have
had, CONCURRENTLY, so submits and stage reports keep writing to `agent_kv_job`
while it builds. It serves `job.children` (every multi-extractor roll-up) and
the CASCADE when a parent row is deleted.

Same operational rules as `workflow_v2` 0029, which this mirrors:

* ``atomic = False`` -- CREATE / DROP INDEX CONCURRENTLY cannot run in a
  transaction.
* It can be built OUT OF BAND before the deploy; ``IF NOT EXISTS`` then
  no-ops::

      CREATE INDEX CONCURRENTLY IF NOT EXISTS agent_kv_job_parent_idx
        ON agent_kv_job (parent_id);

* An interrupted build leaves an INVALID index. The guard below RAISEs on it
  (and on a same-named index with another definition), so drop and re-run::

      DROP INDEX CONCURRENTLY IF EXISTS agent_kv_job_parent_idx;
"""

from django.db import migrations, models

INDEX_NAME = "agent_kv_job_parent_idx"
INDEX_DEF_SUFFIX = "USING btree (parent_id)"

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

    dependencies = [("agent_kv", "0018_multi_extractor_jobs")]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    sql=(
                        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
                        "ON agent_kv_job (parent_id);"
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
                    index=models.Index(fields=["parent"], name=INDEX_NAME),
                ),
            ],
        ),
    ]
