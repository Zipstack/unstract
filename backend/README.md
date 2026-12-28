# Unstract Document Studio Backend

Contains the backend services for Document Studio written with Django and DRF.

## Dependencies

1. Postgres (also holds the task queue)
1. Redis

Set `LOG_TRANSPORT=redis` in `backend/.env` when running outside Docker. The code default is `celery`, which publishes execution logs through the `CELERY_BROKER_*` settings instead of Redis.

## Getting started

### Install and run locally

#### Create your virtual env

All commands assumes that you have activated your `venv`.

Install UV: https://docs.astral.sh/uv/getting-started/installation/

```bash
# Create venv and install dependencies
uv venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
uv sync
```

#### Installing dependencies

Go to service dir and install dependencies listed in corresponding `pyproject.toml`.

```bash
# Install dependencies
uv sync

# Install specific dev dependency group
uv sync --group dev
# Install production dependencies only
uv sync --group deploy
```

#### Running scripts

UV allows you to run python scripts applicable within the service dir.

```bash
uv run sample_script.py
```

#### Running commands

- If you plan to run the django server locally, make sure the dependent services are up (either locally or through docker compose)
- Copy `sample.env` into `.env` and update the necessary variables. For eg:

```bash
DJANGO_SETTINGS_MODULE='backend.settings.dev'
DB_HOST='localhost'
DB_USER='unstract_dev'
DB_PASSWORD='unstract_pass'
DB_NAME='unstract_db'
DB_PORT=5432
```

- If you've made changes to the model, run `uv run manage.py makemigrations`, else ignore this step. A migration has to keep the previous release working: see [Writing migrations](#writing-migrations)
- Run the following to apply any migrations to the DB and start the server

```bash
uv run manage.py migrate
uv run manage.py runserver localhost:8000
```

- Server will start and run at port 8000. (<http://localhost:8000>)

## Writing migrations

During an upgrade the schema changes while pods of the previous release are still
serving, and rolling back the image puts that release back on the new schema. So every
migration has to leave the previous release working. CI checks this in
`backend/tests/test_migration_compat.py`. It fails a new migration that:

- adds a NOT NULL column without a database default. Django 4.2 drops the default it
  used to fill existing rows, so keep one in the same migration:

  ```python
  (
      migrations.AddField(
          "user", "language", models.CharField(default="en-US", max_length=16)
      ),
  )
  (
      migrations.RunSQL(
          """ALTER TABLE "user" ALTER COLUMN "language" SET DEFAULT 'en-US'""",
          reverse_sql="""ALTER TABLE "user" ALTER COLUMN "language" DROP DEFAULT""",
      ),
  )
  ```

- drops or renames a column or table, changes a column type, makes a column NOT NULL,
  or adds a unique, check or foreign-key constraint, on a table an earlier release
  created. Split the change over releases (recipes below): first stop using the old
  shape, then remove it. A drop or rename of something the previous release still uses
  cannot be waived: only what the failure message's "Do instead" says clears it (for a rename,
  keeping the old database name is enough). Except for NOT NULL, the second step is still
  reported; clear it with a waiver naming the release that stopped using the old shape
  (the failure message shows the waiver to add). On a table another service also uses (`SHARED_TABLES` in
  `backend/tests/migration_compat.py`), waiting a release does not make it safe: a
  drop, rename, type change or NOT NULL is reported for that service as well (a raw
  `DROP INDEX` is not: it names no table). A new constraint there is not reported for
  it either, so its waiver should say what that service writes.
- removes a unique constraint without saying which `ON CONFLICT` users were checked.
- removes a relation from the models only, or points it at another table (a state-only
  `RemoveField` of a `ForeignKey` or `ManyToManyField`, `DeleteModel` of a model with
  one, or an `AlterField` that changes the target), and leaves its foreign key
  constraint in the database (`state-drop-foreign-key`). To point a relation at another
  table, run the `AlterField` in `database_operations` too, so Django swaps the
  constraint (reported as `add-constraint`).
- builds an index on an existing table without `AddIndexConcurrently` (which needs
  `atomic = False`).
- runs `RunPython`, or SQL the check does not recognise, without saying why the previous
  release is unaffected. SQL it does not recognise that says `DROP`, `RENAME` or
  `SET SCHEMA` cannot be waived: give `RunSQL` one plain statement per item, outside
  any `DO` block, so it is classified. One plain statement that renames (`RENAME TO`),
  or drops without `CASCADE`, a sequence, view, materialized view, trigger, function,
  procedure, type or domain stays waivable. Rename an index with `RenameIndex`. A
  statement still reported as `unclassified-drop` once split has no way through but a
  change to the check.

**Dropping a column or table.** Release 1 removes it from the models only: a state-only
`RemoveField` or `DeleteModel` in a `SeparateDatabaseAndState`. In the same
`database_operations`, add `DROP NOT NULL` for a NOT NULL column, and drop every foreign
key constraint that goes with what is removed: the column's for a `ForeignKey`, the
table's for a model, and the join table's for a `ManyToManyField` (or a model with one).
Use one `RunSQL("ALTER TABLE <t> DROP CONSTRAINT <fk>")` per constraint; Django names it
with a hash, so read the name with `\d <t>` in `psql`. Put
`RunSQL("SET LOCAL lock_timeout = '5s'")` first, so the drop fails and can be retried
instead of queueing behind a long query and blocking every query on the table. The check
reports each drop as `drop-unique`, because it cannot tell a foreign key from a unique
constraint: waive each, saying it is a foreign key. Without the drop, the new release no longer cascades
to those rows, so its delete of a parent row fails on the constraint. Release 2 drops
the column or table with `RunSQL`.

**Renaming a column or changing its type** takes four releases (a rename only in Python
keeps the database name with `db_column` instead):

1. N adds the new column, writes both and backfills.
2. N+1 keeps writing both, copies again every row that differs and switches reads to
   the new column. Pods of N-1 changed old values during N's rollout, so a copy of only
   `WHERE new IS NULL` misses rows; a copy of every row rewrites every row and holds a
   lock on each until it commits. Use
   `UPDATE <t> SET new = old WHERE new IS DISTINCT FROM old`, and for a type change
   compare and copy the converted value
   (`SET new = old::bigint WHERE new IS DISTINCT FROM old::bigint`), so that the
   statement compiles and a batch loop that repeats until no row changes ends. On a
   large table run it in batches, in a migration with `atomic = False`.
3. N+2 stops writing the old column and starts the two-release drop above.
4. N+3 drops the old column.

**Adding a `ForeignKey` to an existing table.** The previous release does not know the
column, so its delete of a parent row that a new row points at fails on the constraint.
Keep the constraint when that release rarely deletes those parent rows and only a user
does it; otherwise declare the key with `db_constraint=False`. Either way the
`implicit-index` waiver (or the PR description, if nothing is reported) says which was
chosen and why.

"New" means not on the newest `release/X.Y` branch. CI lists that branch's migrations
with `backend/tests/released_migrations.py`; run locally, the test reads your clone's
`origin/release/X.Y` refs, so `git fetch origin` first. A table created by a new
migration is exempt. Do not edit a released migration: the test fails until it matches
the release branch again, so add a new one. A new squash (a migration with `replaces`
that is not released) is refused, and no waiver clears that: one needs a manual review
and a change to the check. A squash already on the release branch, such as `pg_queue`'s,
is released like any other migration.

If a finding is a deliberate, safe exception, say so in the migration. `op` is the
position in `operations` that the failure message prints, and one entry clears one
finding. A waiver needs only the PR's ordinary approval; a line added to
`backend/tests/migration_third_party.txt` (migrations of installed packages) needs a
code owner's. `drop-column`, `drop-table`,
`rename-column`, `rename-table`, `state-drop-not-null` and `unclassified-drop` cannot be
waived, whatever the reason:

```python
class Migration(migrations.Migration):
    backward_compat_waivers = [
        {
            "op": "1",
            "rule": "data-migration",
            "reason": "Backfills a table created in this release; older code never reads it.",
        },
    ]
```

One break the check does not look for, so look for it yourself: a new table with a
`ForeignKey` to an existing table. The previous release does not know the new table, so
when it deletes a row the new table points at, nothing cascades and the delete fails on
the constraint. Choose as for a `ForeignKey` added to an existing table (above): keep the
constraint, or declare the key with `db_constraint=False`, and say which and why in the
PR description.

The check compares new migrations only against the newest release branch. A migration
backported to an older release line that is still maintained is not checked against
that line's schema: check it by hand against that line's models.

The check protects one release step: an upgrade from a release to the next one. It
does not make an upgrade that skips releases safe, because the second step of a
two-release change may ship in the release right after the first. A self-hosted
install that skips releases should upgrade in a maintenance window, with nothing of
the old release still running, and back up the database first: rolling back across
more than one release means restoring that backup, not only the previous image.

The same holds for an environment that deploys every other release line: during its
rollout, the pods still serving are two releases old, so the second step of a
two-release change can briefly break them. That is accepted for test environments.

Run the check from the repository root: `tox -e groups -- unit-backend --no-coverage`.
That runs the whole backend unit group. The check is the
`backend/tests/test_migration_compat.py` lines of its report; a failure in another file
is not this check's.

## Authentication

The default username is `unstract` and the default password is `unstract`.

### Initial Setup

To customize the username or password:

1. Navigate to `/backend/.env` created from [/backend/sample.env](/backend/sample.env)
2. Update the values for `DEFAULT_AUTH_USERNAME` and `DEFAULT_AUTH_PASSWORD` with strong, unique credentials of your choosing
3. Save the `/backend/.env` file and restart the server to apply changes

### Updating Credentials

To update the username or password after initial setup:

1. Modify the credentials in `/backend/.env`
    - **DEFAULT_AUTH_USERNAME**=`your_new_username`
    - **DEFAULT_AUTH_PASSWORD**=`your_new_password`
2. Save changes and restart `backend` service

Now you can login with the new credentials.

### Important Notes

- **DEFAULT_AUTH_USERNAME** must not match the `username` of any `Django superuser` or `admin` account. Keeping them distinct ensures security and avoids potential conflicts.
- Use strong and unique credentials to protect your system.
- The authentication system validates credentials against the values specified in the `/backend/.env` file.

## Asynchronous Execution

ETL, Task and API Deployment executions, webhook notifications and scheduled jobs run asynchronously in the workers under [`workers/`](../workers/README.md), not in the backend process. The backend enqueues work onto PostgreSQL-backed queues (`pg_queue_message`), and `pg-queue-consumer` workers claim it with `SELECT ... FOR UPDATE SKIP LOCKED`. No task goes through a message broker.

Execution logs take a different path: with `LOG_TRANSPORT=redis`, which the compose stack sets on the backend, the runner and every worker service except `worker-sandbox`, they are published to Redis and drained by `worker-log-stream-consumer`.

### Queues

Several queue names keep their old `celery` prefix.

| Queue Name                 | Description                                              |
|----------------------------|----------------------------------------------------------|
| `celery_api_deployments`   | API deployment executions.                               |
| `celery`                   | ETL and Task pipeline executions.                        |
| `file_processing`, `api_file_processing` | File batches of an execution.              |
| `file_processing_callback`, `celery_callback`, `api_file_processing_callback` | Finalising an execution once all its batches are done. |
| `celery_executor_*`        | LLM extraction, indexing and Prompt Studio runs.         |
| `ide_callback`             | Prompt Studio post-run callbacks.                        |
| `agent_kv_callback`        | Agent KV job completion and webhooks.                    |
| `notifications*`           | Webhook notifications.                                   |

[`workers/README.md`](../workers/README.md) lists which worker drains each queue. [`workers/queue_backend/pg_queue/README.md`](../workers/queue_backend/pg_queue/README.md) is the configuration reference for the queue itself.

### Run the Workers

The compose stack runs one container per worker role (`worker-pg-*`, plus `worker-sandbox`, `worker-log-stream-consumer` and `worker-log-history-scheduler-v2`). To run them outside Docker, use [`workers/run-worker.sh`](../workers/run-worker.sh):

```bash
cd ../workers
./run-worker.sh pg    # every PG-queue role + the reaper, in the background
```

The roles are listed in `PG_CONSUMER_ROLES` at the top of `run-worker.sh`; `pg-ide-callback` and `pg-notification` start only as part of `pg`. The log-stream consumer is not one of them; run `worker-log-stream-consumer` from compose to see execution logs.

## Connecting to Postgres

Follow the below steps to connect to the postgres DB running with `docker compose`.

1. Exec into a shell within the postgres container

```bash
docker compose exec -it db bash
```

1. Connect to the db as the specified user

```bash
psql -d unstract_db -U unstract_dev
```

1. Execute PSQL commands within the shell.

## API Docs

The OpenAPI spec for the publicly served API -- the API deployment endpoints,
and the organisation-less `whoami` -- is committed at
[`specs/docstudio-oss.json`](../specs/docstudio-oss.json) and is the contract the published
clients and their generated SDKs are built from. It is not served at runtime — regenerate it in
the same PR as any route, serializer or schema-annotation change:

```bash
uv run python manage.py generate_docstudio_spec           # rewrite the committed spec
uv run python manage.py generate_docstudio_spec --check   # no write, drift is an error
```

- [Account](account/api_doc.md)
- [FileManagement](file_management/api_doc.md)

## Connectors

### Google Drive

The Google Drive connector makes use of [PyDrive2](https://pypi.org/project/PyDrive2/) library and supports only OAuth 2.0 authentication.
To set it up, follow the first step higlighted in [Google's docs](https://developers.google.com/identity/protocols/oauth2#1.-obtain-oauth-2.0-credentials-from-the-dynamic_data.setvar.console_name-.) and set the client ID and client secret
as envs in `backend/.env`

```bash
GOOGLE_OAUTH2_KEY="<client-id>"
GOOGLE_OAUTH2_SECRET="<client-secret>"
```

## Tool Registry

Information regarding how tools are added and maintained can be found [here](/unstract/tool-registry/README.md).


# Archived - (EXPERIMENTAL)

## Accessing the admin site

- If its the first time, create a super user and follow the on-screen instructions

```bash
python manage.py createsuperuser
```

- Register your models in `<app>/admin.py`, for example

```bash
from django.contrib import admin
from .models import Prompt

admin.site.register(Prompt)
```

- Make sure the server is running and hit the `/admin` endpoint

## Running unit tests

Units tests are run with [pytest](https://docs.pytest.org/en/7.3.x/) and [pytest-django](https://pytest-django.readthedocs.io/en/latest/index.html)

```bash
pytest
pytest prompt # To run for an app named prompt
```

All tests are organized within an app, for eg: `prompt/tests/test_urls.py`

**NOTE:** The django server need not be up to run the tests, however the DB needs to be running.
