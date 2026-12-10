"""The two queue bounds, derived from a concurrency ceiling.

**Dependency-free on purpose.** `settings/base.py` imports this for the
installation-wide defaults, and `queueing.py` imports it to resolve the same
two bounds for an organisation whose `AgentKVOrganizationRateLimit` row
overrides that ceiling. Importing Django here would make the settings module
import Django mid-load, so this file holds nothing but arithmetic.

One definition, for two reasons that are both defects we have already had:

* The bounds used to be computed only from `AGENT_KV_CONCURRENT_LIMIT` at
  import. A per-org row lowering that ceiling left the budget assuming the
  installation default, so one tenant's full batch was admitted by a depth
  bound of 35 against 7 it could actually drain, and the tail came back FAILED
  hours later while capacity drained exactly as designed -- each failed job
  having already committed its document to object storage.
* `_AGENT_KV_WORST_CASE_EXTRACTION_SECONDS` was restated as a bare `3600` in
  the tests that check the two bounds agree, so raising the constant loosened
  the assertion instead of failing it. A test that reads it from here cannot.
"""

#: agent_kv.execution_serializers.SubmitSerializer.MAX_FILES_ALLOWED.
#: Restated rather than imported: that module imports Django.
MAX_FILES_PER_SUBMIT = 32

#: EXECUTOR_TASK_TIME_LIMIT (workers/sample.env). The WORST case, not the
#: typical one: a single agentic extraction is sanctioned up to this because it
#: runs LLM inference.
WORST_CASE_EXTRACTION_SECONDS = 3600


def wait_budget_seconds(ceiling: int) -> int:
    """How long a queued job may wait, for an organisation at `ceiling`.

    The queue advances one job per completion, so the tail of a full
    `MAX_FILES_PER_SUBMIT` batch waits `ceil(files / ceiling)` extraction
    cycles. At the default ceiling of 5 that is 7 cycles -- 7h. At a ceiling of
    1 it is 32, and a budget fixed at the default would fail 25 of those 32
    jobs while the queue drained normally.
    """
    ceiling = max(1, int(ceiling))
    cycles = -(-MAX_FILES_PER_SUBMIT // ceiling)
    return cycles * WORST_CASE_EXTRACTION_SECONDS


def max_queued(ceiling: int, wait_seconds: int | None = None) -> int:
    """How many jobs one organisation at `ceiling` may have waiting.

    Derived from the wait budget, because the two answer the same question and
    a number picked independently contradicts it: in `wait_seconds` at most
    `ceiling * (wait / WORST_CASE_EXTRACTION_SECONDS)` jobs can be promoted, so
    admitting more is admitting work the budget will fail.

    Floored at one full submit, so a single `MAX_FILES_PER_SUBMIT`-file batch --
    the documented maximum -- is never refused for depth.

    `wait_seconds` is passed when an operator has pinned
    `AGENT_KV_MAX_QUEUE_WAIT_SECONDS`, so the depth bound follows the budget
    actually in force rather than the one this ceiling would have derived.
    """
    ceiling = max(1, int(ceiling))
    if wait_seconds is None:
        wait_seconds = wait_budget_seconds(ceiling)
    drainable = ceiling * (wait_seconds // WORST_CASE_EXTRACTION_SECONDS)
    return max(MAX_FILES_PER_SUBMIT, drainable)
