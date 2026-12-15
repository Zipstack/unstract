"""Index submitted jobs by organization and creation time (UN-4772).

Serves the dashboard's aggregation (one organization's jobs in a window) and
its Recent Activity list (one organization's newest jobs). Child rows of a
kv+table job are left out, as both reads leave them out.

Built CONCURRENTLY, with the same operational rules as 0019: it can be built out
of band before the deploy, and an interrupted build leaves an INVALID index that
must be dropped before re-running::

    DROP INDEX CONCURRENTLY IF EXISTS agent_kv_job_org_created_idx;
"""

from django.db import migrations, models

INDEX_NAME = "agent_kv_job_org_created_idx"
INDEX_DEF_SUFFIX = "USING btree (organization_id, created_at) WHERE (parent_id IS NULL)"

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

    dependencies = [("agent_kv", "0019_agent_kv_job_parent_idx")]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    sql=(
                        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
                        "ON agent_kv_job (organization_id, created_at) "
                        "WHERE parent_id IS NULL;"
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
                        condition=models.Q(parent__isnull=True),
                    ),
                ),
            ],
        ),
    ]
