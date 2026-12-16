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

**And that does NOT stop the deploy** -- `entrypoint.sh` has no `set -e`, so the
pods come up green on a half-migrated schema and every later migration in the
project silently never applies. `0021_agent_kv_job_batch_idx` explains the chain
in full; check `showmigrations` after any deploy that touches this.

Run these in an INTERACTIVE `psql` session, where each statement is its own
transaction. Do NOT paste them into a single `psql -c "..."`: that sends both
statements in ONE transaction and `CONCURRENTLY` cannot run inside a
transaction block, so the whole thing errors and does nothing. For a one-liner,
drop the `SET` and qualify the TABLE -- `ON unstract.agent_kv_job (...)`. Note it
is the table, NOT the index: `CREATE INDEX` takes a bare index name (the index
is always created in the schema of its parent table), so the identifier that
resolves against `search_path` here is the table. The runtime DROP hint in
`_index_guard` qualifies the index name instead, which is correct for
`DROP INDEX` and does not carry over to this statement.
"""

from django.db import migrations, models

from agent_kv.migrations._index_guard import assert_index_matches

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
