# Agent-KV — Architecture Overview & Handover Index

**Status:** built, reviewed, and proven end-to-end on docker-compose (real-HTTP curl,
2026-09-02). Not yet deployed to Kubernetes — see [§7 Current status](#7-current-status).

This is the one-page map of the Agent-KV feature: what it is, how a request flows through
it, which pieces live in which repo, the security model in brief, and pointers into the
six detailed documents. Read this first, then follow the links in [§8](#8-document-index)
for depth.

---

## 1. What Agent-KV is

A metered, async HTTP API that extracts structured key-value and tabular data from an
uploaded document against a caller-supplied schema (`keys.json`), optionally running
engine-generated **calculations** over the extracted rows. It productizes the KV extractor
from the `unstract-agentic-table` research project as a first-class Unstract API.

- **Public surface:** `POST /api/v1/agentic-extract/` (submit) and sibling status/result/cancel
  endpoints, authenticated by a per-organization `AgentKVKey` (a UUID, `Authorization:
  Bearer <key>`). Full contract in [`docs/agent-kv-api.md`](agent-kv-api.md).
- **Async:** submit returns a `job_id`; the caller polls status or receives a webhook.
- **Metered:** LLM tokens and OCR pages are recorded server-side per job; spend is bounded
  before dispatch and admission is fail-closed (cloud subscription plugin).

## 2. One system, two repositories

Agent-KV is deliberately split so the OSS half is fully functional scaffolding and the
paid engine is a cloud plugin.

| Repo | Branch | Holds |
|---|---|---|
| **OSS** `Zipstack/unstract` | _see the PR_ | The API app, job lifecycle, schema compiler, dispatch glue, callbacks, and the **hardened sandbox worker** (generic infra). |
| **Cloud** `unstract-cloud` | _see the PR_ | The `agentic_kv` executor plugin (the ported extraction engine + LLM/OCR clients), the sandbox transport, the capability marker, and all chart/deploy wiring. Jira **UN-4044**. |

**Fail-closed by design:** the OSS backend cannot see the executor plugin registry (that
lives in the workers process). A backend-visible capability marker
(`backend/plugins/agent_kv`, cloud) is probed with `get_plugin("agent_kv")`; when it is
absent (OSS-only deployment) submit returns **HTTP 501** instead of enqueuing to a queue
no worker consumes.

## 3. End-to-end request lifecycle

```
  client
    │  POST /api/v1/agentic-extract/  (file + keys.json + options[+calculations])   Bearer <AgentKVKey>
    ▼
┌─ OSS: agent_kv Django app ────────────────────────────────────────────────┐
│  auth (view-owned) · validate + compile keys.json · file/page/size caps    │
│  create AgentKVJob · stage input to object store (refs, never bytes)        │
│  concurrency slot · dispatch_with_callback(executor_name="agentic_kv")      │
└───────────────┬────────────────────────────────────────────────────────────┘
                │ queue: celery_executor_agentic_kv        (501 here if engine absent)
                ▼
┌─ CLOUD: agentic_kv executor plugin (worker-executor fleet) ────────────────┐
│  read input · OCR (LLMWhisperer + doc cache + page usage)                   │
│  LLM extraction stages (key/array/QA/challenger) · normalize · score        │
│  if calculations: generate code, then hand off ──────────┐                  │
└──────────────────────────────────────────────────────────┼─────────────────┘
                                                            │ request-reply,
                                                            │ queue: sandbox_codegen
                                                            ▼
                              ┌─ OSS: sandbox worker (isolated, hardened) ────┐
                              │  AST gate · scrubbed-env subprocess · rlimits │
                              │  sees ONLY {record JSON + code}; no doc,      │
                              │  no schema, no tenant id                      │
                              │  → rows_jsonl (validated, capped)             │
                              └──────────────────────┬────────────────────────┘
                                                     │ reply
                ┌────────────────────────────────────┘
                ▼
┌─ OSS callback (agent_kv_callback queue) ───────────────────────────────────┐
│  finalize: persist result · delete staged input · release slot · webhook   │
│  write usage_summary (tokens/pages/cost)                                    │
└───────────────┬────────────────────────────────────────────────────────────┘
                ▼
  client  ── GET /api/v1/agentic-extract/{job_id}          → status (PENDING→DISPATCHED→RUNNING→terminal)
          ── GET /api/v1/agentic-extract/{job_id}/result   → record + calculation_rows + usage
```

Stage transitions are reported by the executor through the internal API
(`/internal/v1/agent-kv/...`, idempotent, at-least-once). Two periodic jobs — a
never-dispatched **sweep** and a TTL **cleanup** (expired results + leftover inputs) — run
as internal endpoints driven by the PG scheduler (cloud: two CronJobs).

## 4. Component map

### OSS (`Feat/agent-kv-api`)
| Path | Responsibility |
|---|---|
| `backend/agent_kv/` | Django app: `AgentKVKey`/`AgentKVJob` models, public execution views + urls, serializers, dispatch, callbacks, results persistence + TTL, usage emission, internal + key-management APIs. |
| `unstract/agent-kv-schema/` | The `keys.json` schema compiler (`unstract.agent_kv_schema`) — **single source of truth**, imported by the cloud engine so validation and execution cannot drift. Enforces structural caps and the depth ceiling. |
| `workers/sandbox/` | `WorkerType.SANDBOX`: the `execute_sandboxed_code` task, the AST gate (normative copy), and `runner.py` (scrubbed-env subprocess + rlimits + output discipline). |
| `docs/agent-kv-api.md` | The API/operator reference (auth, endpoints + curl, webhooks, retention, deploy checklist §11, env reference §12). |

### Cloud (`UN-4044-agent-kv-cloud-executor`)
| Path | Responsibility |
|---|---|
| `workers/plugins/agentic_kv/src/executor.py` | `AgenticKVExecutor` — validates params, reads input, builds LLM/OCR clients, runs the engine, maps the result. Registered via entry point `agentic_kv`. |
| `workers/plugins/agentic_kv/src/engine/` | The ported `src/kv` extraction engine (extractors, QA, challenger, codegen, normalizers, scorer). Imports the OSS schema compiler. |
| `workers/plugins/agentic_kv/src/sandbox_transport.py`, `code_transport.py` | `SandboxCodeTransport` (request-reply to `sandbox_codegen`) + the `CodeExecutionTransport` ABC and the fail-closed `UnavailableCodeTransport` default. |
| `backend/plugins/agent_kv/` | The capability marker (`metadata["name"]=="agent_kv"`) that makes OSS `get_plugin("agent_kv")` truthy. |
| `charts/unstract-platform/templates/worker-sandbox/` | The sandbox Deployment, NetworkPolicy, PDB, and minimal Secret. Plus queue/env wiring for the executor + callback fleets. |

## 5. Security model in brief

Premise: **the document, `keys.json`, `key_notes`, and `calculations` are all
attacker-controlled**, and they flow into prompts and generated code. The full model is
[design §6](superpowers/specs/2026-08-28-agent-kv-api-design.md); the codegen sandbox is
the load-bearing control.

**The sandbox's five layers** (all enforced server-side in `workers/sandbox/`, never
trusting the client):
1. Fail-closed **AST gate** (import allowlist + denylisted calls/attrs/dunders).
2. **Scrubbed-env subprocess** — empty environment, minimal PATH, per-request tempdir,
   `-I -S -E`, `start_new_session`, rlimits (mem/NPROC/NOFILE/FSIZE, and
   CPU = `timeout + grace`), process-group kill at wall-clock `timeout`, and
   `prctl(PR_SET_PDEATHSIG, SIGKILL)` on the child. Note the
   order: the group kill is the primary mechanism and fires FIRST; `RLIMIT_CPU` is
   the backstop, set strictly above the wall clock so the two never race at the
   same threshold (ruling R1 -- see `workers/sandbox/runner.py`'s module
   docstring). An earlier revision of this line had the two the other way round.
   PDEATHSIG is a third mechanism rather than a reordering of those two: both of
   them need the worker process alive, so neither bounds a script whose parent was
   killed -- which `run-worker.sh`'s stop path does, by SIGKILL, one second after
   SIGTERM. It is Linux-only and best-effort, and it does not reclaim the per-job
   tempdir (nothing can, under SIGKILL); the module docstring has both limits.
3. **Hardened pod** — non-root, read-only rootfs + `emptyDir` /tmp, all caps dropped,
   `seccompProfile: RuntimeDefault`, no service-account token, CPU/mem/PID limits.
4. **NetworkPolicy** — default-deny ingress+egress; egress is exactly two rules:
   TCP 5432 to the db-proxy pod, and UDP/TCP 53 to in-cluster resolvers. **No broker
   rule** — it was removed when the sandbox moved onto the Postgres queue transport, so
   the older "egress only to broker, Postgres, DNS" wording here no longer describes the
   policy. No object store, no platform-service, no backend, no internet. The DNS peers
   come from `workerPgSandbox.dnsEgress`; widen those lists for an unusual resolver
   topology and never clear them, because an egress rule with an empty `to:` selects
   *every* destination rather than none (the chart now fails the render rather than let
   that happen).
5. **No *platform* secrets** in the pod — critically **not** the master `ENCRYPTION_KEY`,
   and not the shared `unstract-worker-secret` that carries it. But the pod is **not**
   secret-free and holds **no broker credential at all**: it mounts the `database`
   shared-config group (`DB_HOST/PORT/NAME/USER/PASSWORD`), plus a second copy of the
   same user and password as `CELERY_BACKEND_DB_*` in its own Secret. The earlier
   "beyond its own broker/result-backend DB credential" wording understated this on both
   counts. See R12 below and UN-4218: the mitigation is a narrowly-scoped
   `unstract_sandbox` role, not removal of the group, because on the PG transport the
   queue *is* Postgres.

The sandbox receives only `{record JSON + generated code}` — no document, no schema, no
tenant identifiers; output is validated JSONL, row- and byte-capped.

**Accepted v1 residual (R12) — CORRECTED.** Generated code legitimately needs the
`open()` builtin (it reads its input JSON and writes its output JSONL), so it can read
files in its own pod and return them to the submitting customer.

An earlier version of this paragraph described that residual as *"a single read of a
known path … non-sensitive … not an exfiltration path"*, contained by a layer-3
*"no secrets"* invariant. **Both halves of that are false, verified by execution**, and
this is the text an admin signs off against, so it is corrected here independently of
when the hardening lands:

- **It reached credentials, not a benign file — and that read is now refused.** The
  sandboxed child runs as the *same UID* as the worker process, so
  `open('/proc/<ppid>/environ')` returned the worker's full environment — including
  `DB_PASSWORD`. No import was needed: `open()` alone was enough, so the allowlist
  (`pathlib`/`os`/`io`/`socket`/`urllib` all outside it) never bounded this.
  **Closed** by `pg_queue_consumer/_bootstrap.py`, which clears the launcher's
  dumpable flag (`prctl(PR_SET_DUMPABLE, 0)`) before the supervisor forks: that
  re-owns `/proc/<pid>/environ` to root, so a same-UID reader without
  `CAP_SYS_PTRACE` is refused. Measured both ways in
  `workers/tests/test_pg_consumer_proc_hardening.py`, whose control asserts the
  unhardened pool still leaks. Note what this does and does not do: it protects the
  *environment*, which is where every secret in this pod lives today (all via
  `envFrom`; the only volume is a `/tmp` emptyDir and `automountServiceAccountToken`
  is `false`). A secret delivered as a FILE would be readable by `open()` whatever
  the dumpable flag says, so adding a secret volume to this pod reopens the residual.
- **The "no secrets" invariant does not hold for this pod.** `workerPgSandbox.additionalConfigs`
  is `[database]` — on the PG transport the queue *is* Postgres, so the pod must mount
  `DB_HOST/DB_USER/DB_PASSWORD/DB_NAME`. Combined with the NetworkPolicy permitting
  egress to db-proxy:5432 (it must, for the same reason), the recovered credential is
  **directly usable**, and in cloud staging `DB_USER` is `postgres`.
- **The AST gate is not a second line of defence here.** It should be read as
  best-effort hygiene, not containment — and that reading is unchanged by the
  fact that the re-export paths this section named are now rejected.
  `statistics.random._os`, `collections._sys` and `statistics.sys` (the last
  walking around the `sys.argv` restriction, which only constrains the NAME
  `sys`) were all GATE-PASS; the gate now refuses every underscore-prefixed
  attribute and any attribute named `sys`.
  `test_no_allowlisted_module_still_reaches_a_dangerous_one` walks those paths
  by derivation rather than case by case, so a new allowlist entry that
  re-exports something dangerous is caught by the test instead of by
  inspection — but **it is not a closure proof and must not be cited as one**:
  `workers/sandbox/gate.py` (the "three complementary rules" block) names the
  seven modules its `dangerous` set omits, `json.codecs.builtins` among them.
  Read that block before adding to the allowlist on the strength of this test.
  **That does not make layer 1 a boundary.** It is a static check over a
  dynamic language, the closure is of the paths that exist in today's stdlib,
  and the worst case above needed no import at all — `open()` alone reached
  `/proc/<ppid>/environ`. That one path is now closed, but it was closed
  *outside* this gate, by the launcher process the gate never sees.

**So the true worst case is credential disclosure plus database reach beyond the job's
own input**, not disclosure of a non-sensitive container file. What still contains it is
narrower than claimed: read-only rootfs, non-root, per-job tempdir, default-deny egress
*except* Postgres and DNS, and results returned only to the submitting key. Egress
default-deny remains load-bearing; "no secrets" must not be cited as an invariant for
this pod until the credential is actually removed from it.

Required mitigation (not deferred): a narrowly-scoped queue/result DB role, so the
credential the pod carries cannot read beyond its own job — tracked as **UN-4218**.
`/proc` hardening is **done** (see the bullet above); it blocks the *disclosure* of
the credential but does not remove it from the pod, so UN-4218 is still required. A
distinct UID per child is **not available** on this pod: it runs `runAsNonRoot` with
`capabilities.drop: [ALL]` and `allowPrivilegeEscalation: false`, so `setuid` has no
`CAP_SETUID` to call and `Popen(user=…)` would fail. Granting that capability to the
pod that executes untrusted code would cost more than the separation buys. A numeric `runAsUser` was
also on this list and is **done on the chart branch** -- a FORWARD REFERENCE, like the
`AKV-Q5b` citation in `backend/agent_kv/constants.py`, and marked as one here:
`workerPgSandbox.securityContext.runAsUser` is 999 at both pod and container level in
unstract-cloud#1816, which is unmerged. True there, not yet true of any deployed chart,
and not checkable from this repository. Deferred mitigation:
`runtimeClass: gvisor`. Full analysis in
[sandbox design §8a](superpowers/specs/2026-09-01-agent-kv-sandbox-worker-design.md).

Other boundaries: view-owned auth with per-endpoint 401 tests; UUID4 job ids + org-scoped
lookups (IDOR → 404); webhook SSRF controls (private/link-local/metadata ranges refused,
re-checked at connect time, no redirects, `{job_id, status}` body only); org-scoped cache
key (cross-tenant reuse structurally impossible); fail-closed billing admission.

## 6. Runtime & configuration essentials

- **Sandbox image (v1):** runs from the existing `worker-unified` image as a **PG-queue
  consumer** -- `pg-queue-consumer` with `WORKER_PG_QUEUE_CONSUMER_WORKER_TYPE=sandbox`,
  not the Celery `sandbox` command. UN-4046 retired the broker as a task transport, so a
  broker-only consumer accepts work and drains none, silently. (A dedicated stdlib-only
  slim image is a deferred upgrade.) The security
  guarantees come from the scrubbed subprocess + pod hardening, not image contents.
- **`calculations` GA flag:** `AGENT_KV_CALCULATIONS_ENABLED=true`. Off degrades cleanly
  (submit rejects `calculations`; nothing dispatches mid-pipeline).
- **Object storage:** `FileStorageType.AGENT_KV`, org-rooted at
  `{AGENT_KV_STORAGE_DIR_PREFIX}/{org_id}/{job_id}/` (default prefix `unstract/agent_kv`);
  the first path segment is the bucket — backend and executor **must** share the value.
- **Celery result backend (`CELERY_BACKEND_DB_*`):** required for the sandbox request-reply
  path. Cloud supplies it via the chart secret; dev must set it (the compose rig wires it
  to Postgres).
- Full env matrix: [`docs/agent-kv-api.md` §12](agent-kv-api.md#12-environment-reference); deploy order and the
  chart's four hard-coded storage-secret sites:
  [§11](agent-kv-api.md#11-deploy-checklist).

## 7. Current status

- **Built & reviewed:** both sub-projects complete; a pre-Greptile review fixed 5 Critical
  + ~18 Important findings (gate bypasses, schema depth/recursion DoS, a finalize
  data-loss race, a slot leak, status casing, engine array-drop, model-ID defaults).
- **Proven live (docker-compose, real-HTTP curl, 2026-09-02):** submit → poll → result
  with array rows preserved and a calculation computed out-of-process
  (`line_count: 3, amount_total: "482.50"`); `calculations_applied: true`,
  `execution.success: true`; sandbox held read-only rootfs with 0 restarts; auth negatives
  (no key / bad key → 403); schema-DoS guard (600-deep schema → `200 valid:false "exceeds
  max_depth=6"`, zero 500s). Reproduce with the scratch `curl-smoke.sh` recipe.
- **Wire format is extractor-scoped** (2026-09-10, spec §7.0): a submit carries
  `extractors: [{name, keys, options}]` rather than flat top-level knobs, and status and
  result are keyed by extractor. Done before launch precisely because it could not be
  done after — see the deliberate divergence from APS v2's composition model recorded in
  §7.0. Both extractors (`kv` and `table`) are routed, and `extractors[].name` is the
  selector. A submit may name both: it becomes one parent job, which the caller
  sees, plus one ordinary child job per extractor (`backend/agent_kv/multi.py`).
  Only the child for the OCR leader (`kv`) is dispatched at submit; the others
  wait for its `document_processing` stage. Executors, the callback worker and
  the internal API are unchanged: each is handed a child's id. Routed is not the same as accepted -- `kv` is additionally gated on
  `AGENT_KV_KV_EXTRACTOR_ENABLED`, which the chart sets alongside the queue subscription.
- **Not yet validated:** a real **Kubernetes** deploy. The chart, the NetworkPolicy-based
  sandbox containment, the minimal Secret, and the sandbox result-backend wiring are
  helm-unittest-rendered but never applied to a cluster. **This is the one outstanding
  validation before production.**
- **Branch state:** deliberately not recorded here. Branch names and PR state rot on
  every rebase and every merge, and a doc that names them is wrong more often than it is
  right -- this bullet previously said "no PR raised yet" while both PRs were open. The
  PRs are the authority; find them by the UN-4044 ticket.
- **Not started:** the fail-closed billing admission gate + Stripe invoicing (see
  **Billing & metering** below); migrating `agentic_table` onto this shared sandbox.

### Billing & metering

**Usage recording — built and wired** (rides the platform's standard usage pipeline):
- **LLM token/cost usage:** the executor flushes each LLM's pending usage exactly-once into
  `metadata.usage_records`; the generic executor task harvests them →
  `usage_client.bulk_create_usage(...)` → `POST v1/usage/batch/`.
- **OCR page usage:** `PageUsagePoster` → `Audit().push_page_usage_data(...)`
  (platform-service), which fires the subscription hook — the same path
  `unstract.sdk1.x2txt.X2Text` uses.
- **Per-job snapshot:** `usage_summary = {pages, input_tokens, output_tokens, total_cost,
  agents}` stored on `AgentKVJob`; `total_cost` is the authoritative billing figure.
- **Status:** unit-tested and runs whenever a job completes; asserting a `usage_v2` row
  end-to-end is a staging check (not separately asserted in the compose run).

**Subscription admission — built** (2026-09-10, following the API deployment path):
`SubmitView` gates on the org's subscription via the cloud plugin's `service_class`,
reusing the same `SubscriptionHelper` policy cloud's `SubscriptionMiddleware` applies to
`/deployment/api/...` — same 402 bodies, no restatement. It runs in the view rather than
that middleware because Agent-KV's URL has no org segment for the middleware to resolve
from, so it resolved `None` and admitted everything. Expired trial or inactive
subscription → **402**, nothing dispatched or billed.

**Not built — deferred to the billing sub-project:**
- **Spend reservation.** The gate checks subscription *status*, not budget: an org inside
  a valid subscription can still run unlimited jobs. Unstract enforces no spend
  reservation anywhere, so matching the platform means not inventing one here.
- **No-subscription-row orgs are admitted**, matching the middleware exactly (and
  differing from `validate_etl_run`, which denies). A hole in the shared policy rather
  than in Agent-KV; worth closing for all callers at once.
- **Stripe / invoicing** (billing sub-project): not started — turning recorded usage into
  charges.

## 8. Document index

**Operator / integrator**
- [`docs/agent-kv-api.md`](agent-kv-api.md) — API reference: auth, schema format, every
  endpoint with curl, webhooks, retention, 501 behavior, **deploy checklist (§11)**,
  **environment reference (§12)**.

**Architecture / design (one per sub-project)**
- [`docs/superpowers/specs/2026-08-28-agent-kv-api-design.md`](superpowers/specs/2026-08-28-agent-kv-api-design.md)
  — the API/job layer: architecture, security model, API contract, metering, rollout.
- [`docs/superpowers/specs/2026-09-01-agent-kv-sandbox-worker-design.md`](superpowers/specs/2026-09-01-agent-kv-sandbox-worker-design.md)
  — the codegen sandbox worker: placement, transport, task contract, hardening, R12.
- `unstract-cloud: docs/superpowers/specs/2026-08-29-agent-kv-cloud-executor-design.md`
  — the cloud executor plugin + engine port: components, data flow, engine-port map,
  chart wiring. *(Lives in the cloud repo.)*

**Implementation plans (task-by-task)**
- OSS: `docs/superpowers/plans/2026-08-28-agent-kv-oss-half.md`,
  `docs/superpowers/plans/2026-09-01-agent-kv-sandbox-worker.md`
- Cloud: `docs/superpowers/plans/2026-08-29-agent-kv-cloud-executor.md`

## 9. Recommended next steps for the architect

1. Review both PRs (they need to pass Greptile).
2. Deploy the cloud branch to **staging** — this is the missing validation: confirm the
   sandbox Deployment comes up hardened, the NetworkPolicy actually blocks egress, the
   result-backend wiring works, and a live `calculations` job completes.
3. Decide on the R12 residual: ship v1 with the layer-2–5 containment as documented, or
   pull the `runtimeClass: gvisor` mitigation forward.
