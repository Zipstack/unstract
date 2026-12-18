# Agent-KV Rate Limiting

Operator reference for the limits on the Agentic Extraction API
(`/api/v1/agentic-extract/`): what they are, how to change one for a single
organization, and what a caller sees when one bites.

The caller-facing contract — request fields, response bodies, batch and queue
semantics — is [`agent-kv-api.md`](agent-kv-api.md). This document does not
restate it, and where the two disagree that one is right about the API and this
one is right about the operations.

The sibling document [`API_DEPLOYMENT_RATE_LIMITING.md`](API_DEPLOYMENT_RATE_LIMITING.md)
covers the API-deployment endpoint, which is a **different** limiter with a
different design. The differences are called out below rather than left for an
operator to discover: the two look alike enough to be confused, and three of
their behaviours are opposites.

## The limits

| Limit | Scope | Default | What exceeding it does |
|---|---|---|---|
| Concurrent extractions | one organization | 5 | **Queues.** The job is accepted `PENDING` and dispatched when a slot frees |
| Concurrent extractions | the whole installation | disabled (`0`) | Queues, exactly as above |
| Requests per minute | one API key | 60 | **Refuses** with a `429` (`key_rate_limit_exceeded`) |
| Jobs waiting for a slot | one organization | 32 at the defaults, derived | **Refuses** with a `429` (`queue_full`). The queue needs a depth bound as well as a time bound: accepting a job stages its document to object storage, so an unbounded backlog is committed storage for work that may never run |

The depth and wait bounds are **derived, not fixed**, from the rate at which
that organization's queue actually drains: the LOWER of its own ceiling and the
executor pool's `WORKER_PG_QUEUE_CONSUMER_CONCURRENCY` (default 4, read from the
backend's own environment). Lowering a ceiling below the pool *raises* the wait
budget, because fewer slots mean a legitimate batch takes longer to drain;
raising it above the pool changes neither bound, because the pool is then what
drains the queue. At the defaults — ceiling 5, pool 4 — that is a depth of 32
and an eight-hour budget; a tenant pinned to a ceiling of 1 gets a depth of 32
and a 32-hour budget. `agent_kv/queue_bounds.py` is the one definition; the
settings and the runtime both read it.

**The five `429` codes**, which `errors[0].code` distinguishes:
`key_rate_limit_exceeded`, `queue_full`, `limiter_unavailable`,
`org_concurrency_limit_exceeded` and `platform_concurrency_limit_exceeded`.
`Retry-After` is sent on the first and third, where the wait is known.

**The first two rows say "Queues", and there are three states where they do
not.** A concurrency ceiling answers `429` rather than queueing when
`AGENT_KV_QUEUEING_ENABLED=false` (see *Turning queueing off*); when the
limiter itself is unreachable — both limiters **fail closed**, so a Redis
outage refuses with `limiter_unavailable` no matter how much room the ceiling
has; and on a **multi-extractor submit**, which is not queueable at all (see
*Multi-extractor submits are not queued* below). Treat the table as the steady
state, not as a guarantee that a ceiling never refuses.

"Concurrent" means *extracting*, not *submitted*. A caller may submit a 32-file
batch against a ceiling of 5; five extract and twenty-seven wait.

The per-minute limit counts **requests**, not jobs, and applies to submit only
— status, result, logs and cancel are not rate limited, which is what makes a
polling loop safe. (The dry-run validate view is also limited, but it is
deliberately unrouted on this deployment, so no caller reaches it.)

## Per-organization ceilings

An organization with no `AgentKVOrganizationRateLimit` row runs on
`AGENT_KV_CONCURRENT_LIMIT`. A row overrides it, so that setting is the
**default**, not the limit.

```bash
# Raise one customer's ceiling. Takes effect immediately -- saving the row
# invalidates the cached value.
python manage.py agent_kv_set_org_limit acme-corp 25

# What is this organization's ceiling, where did it come from, and what is
# in flight right now?
python manage.py agent_kv_get_org_limit acme-corp

# Every organization that has a custom ceiling.
python manage.py agent_kv_list_org_limits

# Back to the installation default.
python manage.py agent_kv_delete_org_limit acme-corp

# Only needed after changing the row in the database directly, or after
# changing AGENT_KV_CONCURRENT_LIMIT without a restart.
python manage.py agent_kv_clear_org_limit_cache acme-corp
```

Each of the first three takes an organization **ID or name**;
`agent_kv_list_org_limits` takes none and lists every row. The ceiling is cached for
`AGENT_KV_ORG_LIMIT_CACHE_TTL_SECONDS` (600 by default). The TTL is **not**
refreshed on read, so it is a real bound for every organization however busy:
a change made outside the commands above -- editing the row directly, or a
`queryset.update()`, which bypasses the invalidation signal -- is felt within
the TTL rather than persisting indefinitely. The commands themselves invalidate
immediately on write.

**A missing row is cached too.** Without that, every submit from every
organization on the default ceiling would be a database query that always
returns nothing.

**A ceiling-lookup failure on a submit FAILS CLOSED.** A row may *lower* a
ceiling as well as raise it -- the floor is 1 and the setter accepts anything
above it -- so falling back to the installation setting would over-admit a
deliberately throttled tenant. `acquire_slot` resolves the ceiling with
`strict=True`, which lets a database or cache failure reach
`AGENT_KV_LIMITER_FAIL_OPEN` and be refused with `limiter_unavailable` under
the default.

Diagnostic readers -- the usage endpoint and the `agent_kv_get_org_limit`
command -- keep the fallback to the setting, because reporting a number must
not 500. So an operator can see a ceiling at a moment when a submit would be
refused; that asymmetry is deliberate.

## The platform ceiling

`AGENT_KV_GLOBAL_CONCURRENT_LIMIT` caps in-flight extractions across every
organization. **`0` disables it, and `0` is the default**: the per-org setting
is in no values file and no Terraform today, so every deployment has only ever
run the code default — shipping a non-zero platform ceiling here would start
queueing work on installations whose chart does not set one.

The chart derives the real figure from the worker pool that serves the jobs.
**It is a guard against oversubscribing that pool, not a measured capacity:**
the pool's `maxReplicas` is the template every pool inherits, and no load test
chose it.

Unlike the API-deployment limiter, this ceiling is enforced **inside the same
Lua script** as the per-org one, so it is exact. That limiter's own
documentation concedes its global limit may be exceeded by 1–2% because it
checks and claims in separate round trips.

## Queueing

A submit that cannot get a slot is accepted and left `PENDING` **with its
dispatch payload persisted**, and a promoter dispatches it when a slot frees.
Promotion has two triggers, deliberately:

1. **On release.** Finalize promotes the oldest waiting job for that
   organization immediately after releasing its slot. This is what keeps queue
   latency near zero.
2. **In the sweep.** `agent_kv_sweep` promotes as well, which is what
   guarantees liveness when the release path never ran — a pod evicted between
   the release and the promote would otherwise leave a queue nothing drains.

FIFO by `created_at`, both within an organization and across them — the sweep
takes organizations in order of their oldest queued job.

A queued job that waits longer than `AGENT_KV_MAX_QUEUE_WAIT_SECONDS` is failed
with a clear error, because a queue without a bound means a batch submitted
into a saturated organization sits until the result TTL reaps it with the
caller told nothing. The default is **eight hours**, derived from how long a
full batch legitimately takes to drain: the queue advances one job per
completion at the drain rate above, so at the default pool of 4 the tail of a
32-file batch waits `ceil(32 / 4)` = 8 extraction cycles, and one agentic
extraction is sanctioned up to `EXECUTOR_TASK_TIME_LIMIT` (3600s) because it
runs LLM inference.

That variable is **read from the backend's own environment**, so the budget
follows it. If you raise it for the worker pool, set it on the backend too:
otherwise this budget goes on assuming 3600s while extractions are sanctioned
for longer, and the tail of a full batch is failed — and its staged documents
deleted — while the queue is draining exactly as configured.

**A queued job is not a stuck job.** The sweep's never-dispatched phase would
otherwise fail every one of them after an hour — which is exactly what a queued
row looks like. `dispatch_payload IS NOT NULL` is what distinguishes them.

**Cancelling a queued job releases no slot**, because it holds none. Getting
that wrong hands the organization a free slot on every cancel of a queued job.
A cancel that *does* free a slot — a job that acquired one but never reached an
executor — promotes the next queued job, as finalize does.

### Multi-extractor submits are not queued

A submit naming **several** extractors is refused with
`org_concurrency_limit_exceeded` or `platform_concurrency_limit_exceeded` when
its ceiling is full, whatever `AGENT_KV_QUEUEING_ENABLED` is set to. Only the
single-extractor path queues.

The reason is the queue's own shape, not an oversight. A queued job is
dispatched from the `dispatch_payload` its row carries; a multi-extractor job
is a parent with one child per extractor, and the child that would have to
wait is the **OCR leader** — the one every other child's dispatch is gated on.
The promoter has no payload for it, and `waiting_followers()` deliberately
requires a sibling that has already finished OCR, so a leader that never
dispatched is not a follower it can reach either. Queueing one needs a
promotion path of its own.

**What a caller should do:** retry the submit with backoff, or submit the
extractors as separate single-extractor jobs, which do queue. A multi-extractor
submit is one document through several extractors — not a batch — so the
32-file cap and the queue depth bound are not what is refusing it.

### Turning queueing off

`AGENT_KV_QUEUEING_ENABLED=false` restores the pre-queueing behaviour: a full
ceiling refuses the submit with a `429`
(`org_concurrency_limit_exceeded` / `platform_concurrency_limit_exceeded`)
instead of accepting it as `PENDING`.

**Do not roll the code back instead.** The rollback is lossy in that
direction: the older `_NEVER_DISPATCHED` predicate has no
`dispatch_payload IS NOT NULL` clause, so the older sweep force-fails every
already-queued job as *"Job was never dispatched"* — sending an operator after
a dispatch that never happened.

The order that is safe:

1. **Disable.** Set `AGENT_KV_QUEUEING_ENABLED=false`. New submits now get a
   retryable `429`; jobs already queued keep draining.
2. **Drain.** Wait until no `PENDING` job has a `dispatch_payload`:

   ```sql
   SELECT count(*) FROM agent_kv_job
   WHERE status = 'PENDING' AND dispatch_payload IS NOT NULL;
   ```

3. **Deploy** the older code, once that count is zero.

Three settings that look like levers and are not:

- `AGENT_KV_MAX_QUEUE_WAIT_SECONDS=0` still returns `202` with
  `"queued": true` and fails the job at the next sweep tick, so callers get
  accepted-then-failed rather than a retryable refusal.
- `AGENT_KV_CONCURRENT_LIMIT` is floored at 1, so it cannot be used to stop
  work: `0` once refused every submit, but with queueing it would accept the
  backlog and fail it hours later, so it is clamped to 1 and warns. Raising it
  removes the *ceiling* rather than the queue.
- `AGENT_KV_KV_EXTRACTOR_ENABLED=false` stops only the `kv` extractor, and it
  is already `false` by default. `table` is accepted everywhere and has no flag
  of its own.

**To stop agentic extraction**, set `AGENT_KV_EXTRACTION_ENABLED=false`. It is
checked ahead of every per-extractor gate, so it covers each routed extractor
including the ungated ones, and it is the lever the clamp warning names.

It stops **both** halves, which is what makes it a stop rather than a refusal:
new submits are refused at validation, and the promoter stops moving the queued
backlog into dispatch. Without the second half an operator who set this flag
because spend was running away would have kept paying for up to
`AGENT_KV_MAX_QUEUED_PER_ORG` jobs *per organisation*, promoted one slot at a
time until the backlog drained.

Queued rows keep their `dispatch_payload`, so setting it back to `true` resumes
them where they stopped. The sweep's **wait-budget** expiry stands down with the
flag — that clock is `created_at`, so leaving it running would let the freeze
itself run each row out of budget and then delete its staged document.

**The TTL arm does not stand down.** A queued row that passes its own
`expires_at` (submit + `AGENT_KV_RESULT_TTL_DAYS`, 7 days by default) is still
set `FAILED` and its staged document still deleted, during the stop. The
retention promise is not the operator's to suspend. **So a stop is only
reversible inside that window**: left on longer, it loses the tail of the
backlog it was preserving. Nothing bills while the flag is off.

## When Redis is unreachable

Both limiters **fail closed**: the request is refused with a `429`.

`AGENT_KV_LIMITER_FAIL_OPEN=true` restores the old behaviour, in which an
unreachable Redis silently removed the concurrency ceiling *and* the per-key
rate ceiling at once while the API went on accepting billable LLM work. That
state cannot be observed from outside. A 429 is recoverable by the caller; an
unbounded fan-out is not. The waiver remains available because
availability-over-accounting is a legitimate operational choice — it now has to
be made deliberately, in config, where it is visible.

This is the **opposite** default from the API-deployment limiter, which fails
open.

## What a caller sees

Every `429` carries a machine-readable code in `errors[0].code`, because the
five codes that produce one need different responses and the status cannot tell
them apart. They occupy four rows below: the two concurrency codes share one,
because a caller does nothing different between them.

| `code` | Means | What the caller should do |
|---|---|---|
| `key_rate_limit_exceeded` | The API key is over its 60/minute | Wait out `Retry-After`, then retry. Nothing was accepted or billed |
| `limiter_unavailable` | A limiter's backend is unreachable; the request was refused rather than run unmetered | Wait out `Retry-After` (a fixed 30s — the only one here that is a guess, since nothing knows when Redis returns), then retry. **This is a deployment problem, not the caller's** |
| `queue_full` | The organization is at its **derived** depth bound — `AGENT_KV_MAX_QUEUED_PER_ORG` is the installation default, and an `AgentKVOrganizationRateLimit` row moves it (ceiling 1 refuses at 32, ceiling 10 at 40). The refusal message carries the number that applied | Stop submitting and drain. **No `Retry-After`** — capacity frees as jobs finish, not after a fixed interval, so poll a job you already hold rather than retrying blind |
| `org_concurrency_limit_exceeded` / `platform_concurrency_limit_exceeded` | A ceiling is full, and either queueing is disabled (`AGENT_KV_QUEUEING_ENABLED=false`) or the submit named **several extractors**, which cannot be queued | Retry with backoff. **No `Retry-After`**, for the same reason as `queue_full` |

```http
HTTP/1.1 429 Too Many Requests
Retry-After: 17

{
  "type": "client_error",
  "errors": [
    {
      "code": "key_rate_limit_exceeded",
      "detail": "Too many requests for this API key",
      "attr": null
    }
  ]
}
```

`Retry-After` is sent on `key_rate_limit_exceeded` and `limiter_unavailable`
only. On the first it is **exact** -- the remainder of the current minute
window, and never `0`. On the second it is a fixed backoff and the only guess
here: nothing knows how long a Redis failover takes. The other three --
`queue_full`, `org_concurrency_limit_exceeded` and
`platform_concurrency_limit_exceeded` -- clear as jobs finish rather than after
a fixed interval, so inventing a number for them would send every refused caller
back at the same moment.

**A full ceiling normally produces no 429 at all** on a single-extractor
submit -- it produces a `202` with the job queued. So an operator reading a 429
rate as a capacity signal will see nothing when the platform is saturated:
watch the `PENDING` count and the queue wait instead.

Two cases still refuse, and both are worth alerting on rather than ignoring:

- `queue_full`, once an organization is at its depth bound. This is the real
  "saturated and shedding" signal.
- `org_` / `platform_concurrency_limit_exceeded`, from a multi-extractor
  submit at any time, and from any submit where
  `AGENT_KV_QUEUEING_ENABLED=false`. Split them by whether the request named
  several extractors before reading a rate of these as the rollback lever
  being set somewhere.

## Where the behaviour lives

| Concern | File |
|---|---|
| Both ceilings, the Lua script, the per-key rate | [`backend/agent_kv/rate_limiter.py`](../backend/agent_kv/rate_limiter.py) |
| The ceiling override row | [`backend/agent_kv/models.py`](../backend/agent_kv/models.py) |
| Promotion, the queue predicate, the timeout | [`backend/agent_kv/queueing.py`](../backend/agent_kv/queueing.py) |
| The 429s and their codes | [`backend/agent_kv/exceptions.py`](../backend/agent_kv/exceptions.py) |
| Operator commands | `backend/agent_kv/management/commands/agent_kv_*_org_limit*.py` |
| Settings and their defaults | §12 of [`agent-kv-api.md`](agent-kv-api.md) |
