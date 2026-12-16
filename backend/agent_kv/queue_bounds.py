"""The two queue bounds, derived from a concurrency ceiling.

**Dependency-free on purpose.** `settings/base.py` imports this for the
installation-wide defaults, and `queueing.py` imports it to resolve the same
two bounds for an organisation whose `AgentKVOrganizationRateLimit` row
overrides that ceiling. Importing Django here would make the settings module
import Django mid-load, so this file holds nothing but arithmetic.

**One definition, read by everyone.** Both bounds must be derived from the
ceiling that actually applies -- which an `AgentKVOrganizationRateLimit` row may
have lowered -- and the constants below must be read rather than restated, by
production code and tests alike. A copy of either agrees with the original until
one of them changes.
"""

import os

#: agent_kv.execution_serializers.SubmitSerializer.MAX_FILES_ALLOWED.
#: Restated rather than imported: that module imports Django.
MAX_FILES_PER_SUBMIT = 32


def _worst_case_seconds() -> int:
    """`EXECUTOR_TASK_TIME_LIMIT`, or the 3600s that is its own default.

    READ, not restated. This figure was hard-coded at 3600 while five texts --
    this comment, both `sample.env` files and two docs -- credited it to
    `EXECUTOR_TASK_TIME_LIMIT`, so an operator who raised that limit got every
    queue wait budget silently disagreeing with it: a sanctioned extraction
    could then outlive the budget, and the tail of a batch was FAILED and its
    documents deleted while capacity drained normally.

    `os.environ`, not `settings`: `settings/base.py` imports this module for
    the installation defaults, so importing Django here would make the
    settings module import Django mid-load. That is the constraint this
    file's docstring is about, and it is why this cannot simply read a
    Django setting.

    **The backend must be given the variable too.** It is a worker env var by
    origin, so a deployment that sets it only on the worker pool leaves this
    on the default -- which is the pre-existing behaviour, not a regression,
    but it IS the operator's obligation and every one of those five texts now
    says so.

    A value that is not a positive integer is ignored rather than raised on:
    this runs at import of the settings module, and taking the whole backend
    down over a malformed optional tuning var is the worse failure. The
    default is the executor's own.
    """
    raw = os.environ.get("EXECUTOR_TASK_TIME_LIMIT", "").strip()
    try:
        parsed = int(raw)
    except ValueError:
        return _WORST_CASE_DEFAULT_SECONDS
    return parsed if parsed > 0 else _WORST_CASE_DEFAULT_SECONDS


#: `EXECUTOR_TASK_TIME_LIMIT`'s own default (workers/sample.env).
_WORST_CASE_DEFAULT_SECONDS = 3600

#: The WORST case, not the typical one: a single agentic extraction is
#: sanctioned up to this because it runs LLM inference.
WORST_CASE_EXTRACTION_SECONDS = _worst_case_seconds()


def drain_seconds(depth: int, ceiling: int) -> int:
    """How long `depth` queued jobs take to drain at `ceiling`.

    The queue advances one job per completion, so `depth` jobs take
    `ceil(depth / ceiling)` extraction cycles. This is the inverse of
    `max_queued`'s arithmetic and the one place the relationship is stated:
    whatever depth is admitted must be drainable inside the wait budget, or the
    budget fails jobs that were draining normally and deletes their documents.
    """
    ceiling = max(1, int(ceiling))
    cycles = -(-max(0, int(depth)) // ceiling)
    return cycles * WORST_CASE_EXTRACTION_SECONDS


def wait_budget_seconds(ceiling: int) -> int:
    """How long a queued job may wait, for an organisation at `ceiling`.

    The time to drain one full `MAX_FILES_PER_SUBMIT` batch. At the default
    ceiling of 5 that is 7 cycles -- 7h. At a ceiling of 1 it is 32, and a
    budget fixed at the default would fail 25 of those 32 jobs while the queue
    drained normally.
    """
    return drain_seconds(MAX_FILES_PER_SUBMIT, ceiling)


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
