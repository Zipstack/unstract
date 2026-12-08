# Executor Worker

PG-queue worker that handles LLM extraction, indexing, and prompt execution for the Unstract platform. It replaced the former `prompt-service`.

## How It Works

```text
Browser → Django Backend → PG queue (celery_executor_*) → Executor Worker → PG queue (ide_callback) → IDE Callback Worker → WebSocket → Browser
```

1. User clicks "Run" in Prompt Studio IDE → Backend enqueues the task on a `celery_executor_*` queue in PostgreSQL (`pg_queue_message`)
2. Executor worker claims the task and runs the LLM extraction
3. The executor enqueues a follow-up task on the `ide_callback` queue
4. IDE callback worker persists results via internal API and pushes via Socket.IO
5. Browser receives result in real-time

Agent KV jobs, submitted through the API, also run on the executor. Their follow-up goes to `agent_kv_callback`, which finalises the job and sends its webhook instead of a Socket.IO event.

Workflow executions use the same queues as a request-reply call: the file-processing worker enqueues the Structure Tool's work and waits for the executor's result in `pg_task_result`.

The queue names keep their old `celery_` prefix, but they are PostgreSQL queues; no message broker is involved.

## Services Involved

| Service | Purpose |
|---------|---------|
| `worker-pg-executor` | Runs LLM extraction, indexing, prompts |
| `worker-pg-ide-callback` | Post-execution callbacks via internal API + Socket.IO events |
| `backend` | Django REST API + Socket.IO |
| `platform-service` | Adapter credential management |

## Configuration

The executor worker starts automatically with `./run-platform.sh` — no extra configuration needed.

Key environment variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `PG_EXECUTOR_CONCURRENCY` | `4` | Number of concurrent executor processes (compose) |
| `WORKER_PG_EXECUTOR_VT_SECONDS` | `3660` | Must exceed the longest executor task. While `PG_EXECUTOR_CONCURRENCY` is above 1 it is also the default shutdown drain budget, still capped by the container's stop grace (see [OPERATIONS.md](../OPERATIONS.md#long-tasks-redelivered-or-killed)). A crashed worker's task is redelivered sooner, after the renewable lease expires (compose) |
| `EXECUTOR_RESULT_TIMEOUT` | `3600` | How long callers wait for results |

## Queues

Listens on: `celery_executor_legacy`, `celery_executor_agentic`, `celery_executor_table`, `celery_executor_smart_table`, `celery_executor_simple_prompt_studio`, `celery_executor_agentic_table`, `celery_executor_lookup_test`, `celery_executor_agentic_kv`

Configurable via `WORKER_PG_QUEUE_CONSUMER_QUEUE` in compose. The `run-worker.sh pg-executor` role has its queue list built in.

## Docker

Defined in `docker/docker-compose.yaml` as `worker-pg-executor`. Uses the unified worker image (`unstract/worker-unified`) with the `pg-queue-consumer` command and `WORKER_PG_QUEUE_CONSUMER_WORKER_TYPE=executor`.

## Local Development

```bash
cd workers
cp sample.env .env
# Edit .env: change Docker hostnames to localhost
./run-worker.sh pg-executor
```
