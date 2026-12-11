# Unstract Document Studio Workers

Lightweight workers for asynchronous task processing in the Document Studio platform.

## Overview

The workers run every asynchronous job: API deployment and ETL/Task executions, file processing, LLM extraction (the executor), notifications and scheduled jobs. They talk to the Document Studio backend through its internal API instead of the Django ORM, which gives:

- **Lower memory use** than Django-based workers
- **Independent scaling** and deployment per role
- **Better fault isolation** and resilience

### Transport

Tasks travel over **PostgreSQL**, not a message broker. A producer inserts a row into `pg_queue_message`, and a `pg-queue-consumer` process claims it with `SELECT ... FOR UPDATE SKIP LOCKED`. PG is the only task transport. Execution logs go through a Redis list instead when `LOG_TRANSPORT=redis`, which the compose stack sets on the backend, the runner and every worker service except `worker-sandbox`.

See [`queue_backend/pg_queue/README.md`](queue_backend/pg_queue/README.md) for the queue terminology and every `WORKER_PG_QUEUE_*` variable.

## Workers

All roles run from one image, `unstract/worker-unified`. In [`docker/docker-compose.yaml`](../docker/docker-compose.yaml) each role is its own service:

| Service | Queues | Purpose |
|---------|--------|---------|
| `worker-pg-orchestrator-api` | `celery_api_deployments` | Start API deployment executions |
| `worker-pg-orchestrator-general` | `celery` | Start ETL and Task pipeline executions |
| `worker-pg-fileproc` | `file_processing`, `file_processing_priority`, `api_file_processing` | Process file batches through the workflow's tools |
| `worker-pg-callback` | `file_processing_callback`, `celery_callback`, `api_file_processing_callback` | Finalise an execution once all its batches are done |
| `worker-pg-executor` | `celery_executor_*` | LLM extraction, indexing and Prompt Studio runs |
| `worker-pg-ide-callback` | `ide_callback`, `agent_kv_callback` | Prompt Studio post-run callbacks; Agent KV job completion and webhooks |
| `worker-pg-notification` | `notifications*` | Webhook notifications |
| `worker-pg-scheduler` | `scheduler` | Run scheduled pipeline triggers |
| `worker-pg-metrics` | `dashboard_metric_events` | Dashboard metric aggregation |
| `worker-sandbox` | `sandbox_codegen` | Run generated code in a sandboxed subprocess |
| `worker-pg-reaper` | — | Leader-elected loop: fires due schedules, recovers stranded work |
| `worker-log-stream-consumer` | Redis list | Drain execution logs to the UI and to `log_history_queue` |
| `worker-log-history-scheduler-v2` | — | Periodically has the backend persist `log_history_queue` to the database, and flush buffered notifications |

Several queue names keep their old `celery` prefix; they are PostgreSQL queues all the same.

## Quick Start

### 1. Install Dependencies

```bash
cd workers
uv sync
```

### 2. Configuration

```bash
cp sample.env .env
```

Then set `DJANGO_APP_BACKEND_URL` for your setup:

- Full Docker: `http://unstract-backend:8000`
- Backend on host, workers in Docker: `http://172.17.0.1:8000` (Linux) or `http://host.docker.internal:8000` (Mac/Windows)
- Everything local: `http://localhost:8000`, and apply the "Local Development Overrides" block in `sample.env` (localhost hosts for the internal API, database, Redis and the other services)

Also set `LOG_TRANSPORT=redis`. The code default is `celery`, which publishes execution logs through the `CELERY_BROKER_*` settings instead of Redis.

### 3. Run Workers

```bash
# Every PG-queue role + the reaper (always runs in the background)
./run-worker.sh pg

# Or a single role
./run-worker.sh pg-fileproc

# With options
./run-worker.sh -l DEBUG pg-fileproc   # Debug logging
./run-worker.sh -d pg-fileproc         # Background mode
./run-worker.sh -s                     # Show status
./run-worker.sh -k                     # Kill all
```

The roles are listed in `PG_CONSUMER_ROLES` at the top of `run-worker.sh` (`pg-ide-callback` and `pg-notification` start only as part of `pg`); `./run-worker.sh --help` covers the options. The log-stream consumer is not a `run-worker.sh` role: run `worker-log-stream-consumer` from compose to see execution logs.

## Architecture

See [ARCHITECTURE.md](ARCHITECTURE.md) for detailed architecture decisions and design patterns.

## Operations

For deployment, monitoring, and troubleshooting, see [OPERATIONS.md](OPERATIONS.md).

## Development

### Testing

```bash
cd workers
uv run pytest
```

### Docker

```bash
# Build the unified worker image
cd docker
VERSION=local docker compose -f docker-compose.build.yaml build worker-unified
```

The workers start with the rest of the stack (`docker compose up` in `docker/`).

## License

AGPL-3.0 - See LICENSE file for details
