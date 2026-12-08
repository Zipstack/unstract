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

- If you've made changes to the model, run `uv run manage.py makemigrations`, else ignore this step
- Run the following to apply any migrations to the DB and start the server

```bash
uv run manage.py migrate
uv run manage.py runserver localhost:8000
```

- Server will start and run at port 8000. (<http://localhost:8000>)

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
