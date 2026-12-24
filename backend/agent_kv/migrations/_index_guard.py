"""The post-build index assertion, in Python rather than a `DO $$` block.

`0014` and `account_v2.0012` express this same assertion as `RunSQL` carrying a
PL/pgSQL block. `backend/backend/tests/test_migration_compat.py` reports any
`DO $$` block whose SQL says DROP as `unclassified-drop` -- it cannot tell an
assertion that merely PRINTS a `DROP INDEX` hint from one that performs a drop
-- and no waiver clears that finding. Those two migrations are on a release
branch, so they sit in `migration_baseline.txt` and are never linted; a new
migration copying their shape is linted, which is why this is Python.

Same three failures and the same messages. `RunPython` is the operation that
check's own remedy names, and there is no DDL here for it to classify. The
index name is a bound parameter rather than an interpolated f-string, which is
the incidental improvement.
"""


def assert_index_matches(index_name: str, definition_suffix: str):
    """Build a `RunPython` forward that fails `migrate` if the index is not ours.

    Three ways a `CREATE INDEX CONCURRENTLY IF NOT EXISTS` leaves something
    that is not what the model declares, all of them silent:

    * **Missing.** The build reported success and the index is not there.
    * **INVALID.** A prior CONCURRENTLY build was interrupted. The index costs
      on every write and is read by nothing, and Postgres will not replace it.
    * **A different definition.** `IF NOT EXISTS` matches on NAME alone, so a
      hand-built index over different columns is kept while Django records
      THIS migration's definition into model state.
    """

    def _assert(apps, schema_editor):
        with schema_editor.connection.cursor() as cursor:
            cursor.execute("SELECT current_schema()")
            schema = cursor.fetchone()[0]
            cursor.execute(
                """
                SELECT pg_get_indexdef(i.indexrelid), i.indisvalid
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                JOIN pg_index i ON i.indexrelid = c.oid
                WHERE c.relname = %s AND n.nspname = current_schema()
                """,
                [index_name],
            )
            row = cursor.fetchone()

        # Schema-QUALIFIED, and deliberately without a `SET search_path`
        # alongside it. A bare index name resolves against the session's
        # `search_path`, which for an operator pasting this out of a migration
        # failure is almost never the schema the index is in -- so it matches
        # nothing, reports success, and the next `migrate` stops here again.
        #
        # Qualifying the name fixes that on its own. Prefixing a `SET` would
        # break it instead: `psql -c` runs multiple statements in ONE
        # transaction, and `DROP INDEX CONCURRENTLY cannot run inside a
        # transaction block`, so the pasted hint would error and drop nothing.
        hint = f'DROP INDEX CONCURRENTLY IF EXISTS "{schema}"."{index_name}";'

        if row is None:
            raise RuntimeError(
                f"Index {index_name} is missing from schema {schema} after "
                f"CREATE INDEX."
            )
        definition, valid = row
        if not valid:
            raise RuntimeError(
                f"Index {index_name} exists but is INVALID (a prior CREATE "
                f"INDEX CONCURRENTLY was interrupted). Drop it and re-run: "
                f"{hint}"
            )
        if not definition.endswith(definition_suffix):
            raise RuntimeError(
                f"Index {index_name} exists with an unexpected definition "
                f"({definition}), expected {definition_suffix}. Drop it and "
                f"re-run: {hint}"
            )

    return _assert
