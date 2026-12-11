# Unstract Document Studio Workers - Operations Guide

This guide covers running, monitoring, and troubleshooting the Document Studio workers. For what each worker does, see [README.md](README.md).

## Deployment

### Docker (default)

All workers run from one image, `unstract/worker-unified`, and start with the rest of the platform:

```bash
./run-platform.sh            # from the repository root
```

To build the worker image yourself:

```bash
cd docker
VERSION=local docker compose -f docker-compose.build.yaml build worker-unified
```

### Running on the host

```bash
cd workers
uv sync
cp sample.env .env           # then apply the "Local Development Overrides" block in it
./run-worker.sh pg           # every PG-queue role + the reaper, in the background
```

Set `LOG_TRANSPORT=redis` in `.env`; the code default is `celery`. The log-stream consumer is not a `run-worker.sh` role, so run `worker-log-stream-consumer` from compose to see execution logs.

### Environment Configuration

**Required:**

- `INTERNAL_API_BASE_URL`: Backend internal API URL
- `INTERNAL_SERVICE_API_KEY`: Authentication key
- `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_SCHEMA`: The backend's PostgreSQL database, which also holds the task queue (`pg_queue_message`)
- `LOG_TRANSPORT=redis`: Publish execution logs to Redis. With any other value, logs go through the `CELERY_BROKER_*` settings, and `run-worker.sh` requires `CELERY_BROKER_BASE_URL`

**Per consumer:** the `WORKER_PG_QUEUE_CONSUMER_*` variables (queue list, concurrency, health port, timeouts). See [`queue_backend/pg_queue/README.md`](queue_backend/pg_queue/README.md) for every variable and its default.

## Monitoring

### Health Checks

Each PG-queue consumer serves `/health` on `WORKER_PG_QUEUE_CONSUMER_HEALTH_PORT` (8090 inside the container; `worker-sandbox` uses 8092 and is not mapped), and the reaper on `WORKER_PG_REAPER_HEALTH_PORT` (8086). Compose maps them to these host ports:

```bash
curl http://localhost:8093/health  # worker-pg-orchestrator-api
curl http://localhost:8094/health  # worker-pg-orchestrator-general
curl http://localhost:8095/health  # worker-pg-fileproc
curl http://localhost:8096/health  # worker-pg-callback
curl http://localhost:8098/health  # worker-pg-scheduler
curl http://localhost:8099/health  # worker-pg-executor
curl http://localhost:8100/health  # worker-pg-ide-callback
curl http://localhost:8101/health  # worker-pg-metrics
curl http://localhost:8104/health  # worker-pg-notification
curl http://localhost:8097/health  # worker-pg-reaper
```

### Metrics (Prometheus)

**PG-queue processes** serve Prometheus text-format metrics at `/metrics` on
their existing health port (`WORKER_PG_QUEUE_CONSUMER_HEALTH_PORT` for
consumers, `WORKER_PG_REAPER_HEALTH_PORT` for the reaper — same server as
`/health`; no port configured means neither endpoint):

- Every PG consumer / the fleet supervisor (per-pod):
  `pg_consumer_heartbeat_age_seconds` (poll-loop freshness — the same signal
  `/health` verdicts on); the supervisor adds `pg_consumer_alive_children` /
  `pg_consumer_configured_concurrency`.
- Reaper only (the leader-elected singleton — queue-WIDE state comes from one
  process): `pg_reaper_heartbeat_age_seconds` (tick-loop freshness),
  `pg_queue_depth{queue}`, `pg_queue_oldest_message_age_seconds{queue}`,
  `pg_barrier_live` / `pg_barrier_stranded`, outcome + failure counters
  (`pg_reaper_barrier_*_total`, `pg_reaper_claim_*_total`,
  `pg_reaper_sweep_failures_total{table}`, `pg_reaper_tick_failures_total`,
  `pg_reaper_gauge_refresh_failures_total`) and `pg_reaper_is_leader`.
  Queue gauges are cached snapshots refreshed on the reaper's own cadence
  (60s — `_GAUGE_REFRESH_INTERVAL_SECONDS` in `reaper.py`) — scrapes never
  touch the DB; `pg_queue_gauges_age_seconds` exposes snapshot staleness and
  keeps growing while refreshes fail or the pod is a standby (alert on it
  together with `pg_reaper_is_leader == 1`).

```bash
curl http://localhost:8090/metrics  # PG consumer / supervisor
curl http://localhost:8086/metrics  # PG reaper
```

Nothing scrapes these in cloud yet (no PodMonitoring/alerts — deferred);
they're for direct curl during incidents, dashboards-to-come, and the
load-test harness.

Every task-processing worker is a PG-queue process (PG is the only task
transport), so these endpoints and the queue table itself are the whole
picture: there is no broker to inspect.

### Logging

Set the level with `LOG_LEVEL` (`DEBUG`, `INFO`, `WARNING`, `ERROR`).

## Troubleshooting

### Workers Not Processing Tasks

1. **Check connectivity:**

   ```bash
   # Test Redis and PostgreSQL connections
   redis-cli ping
   pg_isready -h "$DB_HOST" -p "$DB_PORT"
   ```

   Then check whether messages are piling up, or stuck as claimed:

   ```sql
   SELECT queue_name, state, count(*), min(enqueued_at)
   FROM unstract.pg_queue_message  -- your DB_SCHEMA
   GROUP BY 1, 2;
   ```

   A queue with rows but no consumer is the usual cause: check that a running worker lists that queue in `WORKER_PG_QUEUE_CONSUMER_QUEUE`.

2. **Verify API access:**

   ```bash
   curl -H "Authorization: Bearer $INTERNAL_SERVICE_API_KEY" \
        $INTERNAL_API_BASE_URL/v1/health/
   ```

3. **Check worker logs:**

   ```bash
   docker logs unstract-worker-pg-fileproc
   # Or, for workers started with run-worker.sh
   ./run-worker.sh -L pg-fileproc
   ```

### Long Tasks Redelivered or Killed

- `WORKER_PG_QUEUE_CONSUMER_VT_SECONDS` must exceed the longest task on that queue. With `CONCURRENCY` above 1 it is also the default shutdown drain budget (`WORKER_PG_QUEUE_CONSUMER_SHUTDOWN_GRACE_SECONDS` overrides it); the container's own stop grace still applies, and a task killed mid-run is redelivered.
- `WORKER_PG_QUEUE_CONSUMER_HEALTH_STALE_SECONDS` must sit above it, or the health check fails while a long task runs.
- Compose sets both per service; see `worker-pg-fileproc` and `worker-pg-executor` for examples.

### Circuit Breaker Trips

When API calls fail repeatedly:

- Check `CIRCUIT_BREAKER_FAILURE_THRESHOLD` (default: 5)
- Adjust `CIRCUIT_BREAKER_RECOVERY_TIMEOUT` (default: 60s)
- Review backend API logs for errors

## Support

- **Issues**: Report at <https://github.com/Zipstack/unstract/issues>
