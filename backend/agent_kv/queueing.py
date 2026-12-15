"""Server-side queueing for Agent-KV submits.

Before this, the concurrency ceiling was enforced by REFUSING work: the sixth
concurrent submit got a 429 and the caller had to hold the backlog itself and
retry. Nothing queued server-side. That made a multi-file submit close to
useless -- a 32-file batch against a ceiling of 5 would have had 27 files
rejected at the door -- and it pushed a bounded-pool implementation into every
client.

So the ceiling now means "concurrently EXTRACTING" rather than "submitted". A
submit that cannot get a slot is accepted and left `PENDING` with its dispatch
payload, and a promoter dispatches it when a slot frees.

**Two promotion triggers, deliberately.** Finalize promotes immediately after
it releases a slot, which is what keeps queue latency near zero; the sweep
promotes as well, which is what guarantees liveness when the release path never
ran -- a pod evicted between the release and the promote would otherwise leave
a queue that nothing ever drains.

**A queued job is NOT a stuck job**, and the sweep's phase 1 would have failed
every one of them as "never dispatched" after an hour, since that is exactly
what a queued row looks like. `dispatch_payload IS NOT NULL` is what tells the
two apart, which is why that predicate is declared here and imported there
rather than spelled twice.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.db.models import Min, Q
from django.utils import timezone

from agent_kv import queue_bounds
from agent_kv.dispatch import dispatch_job, dispatch_terminal_webhook
from agent_kv.models import AgentKVJob, JobStatus
from agent_kv.rate_limiter import (
    AgentKVConcurrencyLimiter,
    _global_limit,
    _org_limit,
)
from agent_kv.storage import delete_job_files

logger = logging.getLogger(__name__)

#: What "waiting for a slot" means. Declared once because it is applied in
#: several places across this module; another spelling is how one of them
#: drifts.
QUEUED = {
    "status": JobStatus.PENDING,
    "dispatched_at__isnull": True,
    "dispatch_payload__isnull": False,
}

#: A multi-extractor follower that has been REFUSED a concurrency slot.
#:
#: It is queued in every sense that matters here and in none that `QUEUED`
#: tests: a child carries `dispatch_spec`, never `dispatch_payload`, so the
#: predicate above excludes it. Before followers took their slots lazily that
#: was correct -- a follower held its slot from submit and could not be
#: waiting on one. Now it can, and nothing else bounds that wait:
#: `_WAITING_FOLLOWER_EXCLUDED` deliberately keeps it out of the abandoned
#: sweep while its parent is live, so without this a starved follower would
#: sit until the result TTL reaped it and the caller would be told nothing.
#:
#: The other four clauses are equally true of a follower simply waiting for
#: its leader's OCR pass -- PENDING, unclaimed, never dispatched, with a
#: parent -- which is the healthy majority state and is charged no budget at
#: all. What separates the two is `queued_at`: only `dispatch_child` stamps
#: it, and only when it asked for a slot and was refused.
#:
#: `queued_at IS NOT NULL` is DEFENSIVE, not load-bearing, and mutation
#: testing is what established that: removing it changes no behaviour,
#: because the `queued_at__lt` cutoff the query pairs this with already
#: excludes NULLs -- SQL comparison against NULL is never true. It is kept so
#: the constant states its own meaning for the `require=` re-check, which
#: applies no cutoff. The bound that actually keeps healthy followers out is
#: the cutoff; clocking it from `created_at` instead failed them mid-job,
#: with a document whose OCR outran the queue budget losing its table
#: extraction while its own leader was still reading it.
WAITING_FOLLOWER = {
    "status": JobStatus.PENDING,
    "dispatched_at__isnull": True,
    "task_id__isnull": True,
    "parent__isnull": False,
    "queued_at__isnull": False,
}

#: How many candidates to read per unit of promotion budget. Small: the rows
#: skipped are the ones a concurrent promoter already holds, and there are at
#: most as many of those as there are promoters.
_CANDIDATE_OVERFETCH = 3

QUEUE_TIMEOUT_ERROR = "Job waited too long for a free concurrency slot"

#: Organisations considered per sweep tick.
_PROMOTE_ORG_LIMIT = 100

#: Jobs promoted per organisation per tick. Separate from the figure above
#: because multiplying them is the real bound on a tick: one constant used for
#: both reads as "100 promotions per tick" while permitting 100 x 100.
#: In practice a tick stops far earlier -- `promote_for_organization` breaks at
#: the first refusal, so an organisation at its ceiling costs one acquire.
_PROMOTE_PER_ORG_LIMIT = 20

#: Expired queued jobs terminalized per tick. Bounded for the same reason the
#: other sweep phases are: a backlog must not turn one tick into an unbounded
#: run.
_EXPIRE_BATCH_LIMIT = 100


def payload_for(schema, options: dict) -> dict:
    """The dispatch payload a queued job carries.

    Only what `dispatch_job` cannot get from the row. `extractor`, `adapters`
    and `custom_data` are already columns, so storing them here too would give
    two sources for one fact.
    """
    return {"schema": schema, "options": options}


def promote_for_organization(organization_id, budget: int = 1) -> int:
    """Dispatch up to `budget` queued jobs for one organisation, oldest first.

    FIFO by `created_at`, so a caller's first file is not starved by their
    latest. Stops at the first refusal rather than trying the whole queue:
    a refusal means there is no capacity, and the next job would be refused
    for the same reason.

    Returns the number actually dispatched.
    """
    if not settings.AGENT_KV_EXTRACTION_ENABLED:
        # The master stop has to stop the BACKLOG too, or it is not a stop.
        # Honoured only in `enabled_extractors()` -- i.e. at submit validation
        # -- it refused new submits while up to `AGENT_KV_MAX_QUEUED_PER_ORG`
        # already-queued jobs PER ORGANISATION kept being promoted, dispatched
        # and billed, one slot at a time, for as long as they took to drain.
        # An operator reaches for this lever because spend is running away, so
        # the backlog is exactly the state it has to cover.
        #
        # Returning 0 rather than terminalizing: the queued rows keep their
        # payloads, so turning the flag back on resumes them. For that promise
        # to hold, `fail_expired_queued_jobs` has to be off too -- it is, on the
        # same flag, because its clock is `created_at` and it deletes the staged
        # document. Freezing promotion while the expiry sweep kept running
        # destroyed exactly what the freeze was there to preserve.
        return 0
    org_id = str(organization_id)
    promoted = 0
    # Over-fetched deliberately: the budget bounds PROMOTIONS, not candidates.
    # With `[:budget]`, a row skipped as `already_held` spent the budget and the
    # slot it did not use sat idle until the next completion -- which is the
    # ordinary two-concurrent-promoter case, not a rare one.
    candidates = AgentKVJob.objects.filter(
        organization_id=organization_id, **QUEUED
    ).order_by("created_at")[: budget * _CANDIDATE_OVERFETCH]

    for job in candidates:
        if promoted >= budget:
            break
        # The payload must be read BEFORE the claim, because claiming is what
        # clears it.
        payload = job.dispatch_payload or {}
        decision = AgentKVConcurrencyLimiter.acquire_slot(org_id, str(job.id))
        if decision.limit_type == "already_held":
            # Another promoter is on this job. Leave its slot alone and move
            # on: capacity is not what stopped us.
            continue
        if not decision.acquired:
            break

        # Atomic claim. Two promoters can run at once -- a finalize and a sweep
        # tick, or two finalizes -- and without this both would dispatch the
        # same job, paying twice for one document.
        try:
            # `dispatched_at` is stamped in the SAME update, not left to
            # `_record_dispatch`. Clearing `dispatch_payload` alone makes the
            # row match `maintenance._NEVER_DISPATCHED` exactly -- PENDING,
            # `dispatched_at` NULL, `dispatch_payload` NULL -- and a promoted
            # job is by construction already past the sweep's grace, having
            # just spent it in the queue. A sweep tick landing between this
            # update and `_record_dispatch` therefore force-failed it as "Job
            # was never dispatched" while its executor ran and billed.
            #
            # Stamping it here hands the row to phase 2's stuck grace instead,
            # which is the correct phase: it HAS been dispatched. Phase 2
            # selects PENDING alongside DISPATCHED/RUNNING for exactly this
            # window -- see `maintenance._STUCK_STATUSES`.
            claimed = AgentKVJob.objects.filter(id=job.id, **QUEUED).update(
                dispatch_payload=None, dispatched_at=timezone.now()
            )
        except Exception:
            # The slot is already acquired. Letting this escape leaves it held
            # against a job that is still QUEUED, so every later promoter picks
            # that same head-of-queue row, gets `already_held` and returns 0 --
            # promotion stops for this organisation until SLOT_TTL_SECONDS.
            AgentKVConcurrencyLimiter.release(org_id, str(job.id))
            raise
        if claimed != 1:
            # Someone else took it, or it was cancelled between the select and
            # here. Give the slot straight back; holding it would shrink the
            # organisation's ceiling by one for six hours.
            AgentKVConcurrencyLimiter.release(org_id, str(job.id))
            continue

        try:
            enqueued = dispatch_job(
                job,
                extractor=job.extractor,
                schema=payload.get("schema"),
                options=payload.get("options") or {},
                adapters=job.adapters or {},
                custom_data=job.custom_data,
            )
        except Exception:
            # The payload is already cleared, so this job will not be promoted
            # again -- which is correct: a dispatch failure is terminal here
            # exactly as it is on the submit path.
            logger.exception("agent-kv promotion dispatch failed for job %s", job.id)
            # Released FIRST, before the status write, for the reason the claim
            # failure above gives: `mark_terminal` is a bare queryset UPDATE and
            # raises on a database error -- the company a failed dispatch keeps.
            # Escaping before the release left the slot held against a job that
            # will never run until SLOT_TTL_SECONDS (6h), and the exception is
            # swallowed by this function's callers, so nothing reported it.
            AgentKVConcurrencyLimiter.release(org_id, str(job.id))
            # NO `require=` here. The claim above has already set
            # `dispatch_payload` NULL and `dispatched_at` non-NULL, so passing
            # `QUEUED` -- which asserts the opposite of both -- matched zero
            # rows on EVERY dispatch failure, not just under a race. The job was
            # never failed and never notified, and the row it left (PENDING with
            # `dispatched_at` set) was selected by no sweep phase until
            # `maintenance._STUCK_STATUSES` grew its PENDING arm.
            #
            # The return value alone gives the exclusivity this needs:
            # `mark_terminal` excludes TERMINAL statuses itself, so a
            # concurrent cancel leaves the row CANCELLED, this update matches
            # nothing, and the `failed` webhook is not sent on top of the
            # `cancelled` one. That is the double-notify this guard was added
            # for; the extra filter was never what delivered it.
            if AgentKVJob.mark_terminal(
                job.id,
                job.organization_id,
                JobStatus.FAILED,
                error="Job could not be dispatched; nothing was billed.",
            ):
                dispatch_terminal_webhook(job, "failed")
            continue

        if not enqueued:
            # Already terminal, so nothing was enqueued and no finalize will
            # ever come to release the slot. The cancel that terminalized it
            # could not release either: this loop's own claim stamps
            # `dispatched_at` before dispatching, and `_never_dispatched`
            # reads that column, so the cancel correctly concluded a dispatch
            # was in flight and left the release to a finalize that does not
            # exist. Only this branch can free it before the 6h slot TTL.
            AgentKVConcurrencyLimiter.release(org_id, str(job.id))
            # NOT counted as a promotion: `promoted` is what the sweep reports
            # and an operator reads as queue progress, and nothing moved.
            logger.info(
                "agent-kv: queued job %s was terminalized before dispatch; "
                "slot released, not counted as promoted",
                job.id,
            )
            continue

        promoted += 1
        logger.info("agent-kv promoted queued job %s", job.id)
    return promoted


def promote_after_release(organization_id) -> int:
    """Promote one job after a slot was freed.

    One, because one slot was freed. Never raises: every caller is on a
    terminal path (finalize, cancel) where the job's own accounting is already
    done, and failing to drain the queue must not turn that into an error the
    caller sees. The sweep covers whatever this misses.

    This DISPATCHES, so every in-request caller's view needs
    `non_atomic_requests` -- dispatch must not run inside an open transaction,
    the precondition `execution_urls.py` documents for `SubmitView` and
    `pg_queue/executor_rpc.py` for `wait_for_result`. `execution_urls.py` and
    `internal_urls.py` each state the rule for the routes they own, which is
    where a reader touching routing already is; a third enumeration here was a
    third thing to keep in step, and it had drifted -- it named an internal
    release endpoint that does not exist and omitted the DELETE on the status
    route, whose flag sits on a `path()` whose visible method is GET.

    Not deferred to `transaction.on_commit` here, which would fix it in one
    place: `on_commit` asks the connection for its autocommit state, and this
    module's whole test suite runs without a database on purpose. A production
    fix that cannot be tested in the suite that covers this code is the worse
    trade.
    """
    try:
        return promote_for_organization(organization_id, budget=1)
    except Exception:
        logger.exception(
            "agent-kv queue promotion failed for organization %s", organization_id
        )
        return 0


def promote_all_organizations() -> int:
    """Sweep-side promotion: drain what the release-triggered path missed.

    Grouped by organisation because the ceiling is per organisation: trying
    jobs in global `created_at` order would let one saturated organisation's
    backlog consume the whole batch budget and starve every other.
    """
    # Ordered by each organisation's OLDEST queued job, and the order is
    # load-bearing because the slice is: an unordered `LIMIT 100` lets
    # Postgres return any 100 of the backlogged organisations, and it tends to
    # return the same ones tick after tick, so past 100 the unlucky remainder
    # is never promoted at all and fails on the queue-wait budget while
    # capacity sits free. Oldest-first also makes the fairness match
    # `promote_for_organization`'s within an organisation.
    org_ids = list(
        AgentKVJob.objects.filter(**QUEUED)
        .values("organization_id")
        .annotate(oldest=Min("created_at"))
        .order_by("oldest")
        .values_list("organization_id", flat=True)[:_PROMOTE_ORG_LIMIT]
    )
    promoted = 0
    for org_id in org_ids:
        # Per organisation, because this function's whole purpose is that one
        # organisation must not starve the others -- and an unguarded loop
        # made a transient failure here do exactly that, plus lose
        # `run_sweep`'s swept/timed_out/released counts by propagating out of
        # it. `promote_after_release` wraps the same call for the same reason.
        try:
            promoted += promote_for_organization(org_id, budget=_PROMOTE_PER_ORG_LIMIT)
        except Exception:
            logger.exception(
                "agent-kv sweep promotion failed for org %s; continuing with "
                "the remaining organisations",
                org_id,
            )
    return promoted


def fail_expired_queued_jobs() -> int:
    """Terminalize queued jobs that waited past `AGENT_KV_MAX_QUEUE_WAIT_SECONDS`.

    A queue needs a bound, or a batch submitted into a saturated organisation
    sits until the result TTL reaps it and the caller is told nothing. The
    error names the real cause rather than reusing phase 1's "never
    dispatched", which would send an operator looking for a lost dispatch that
    never happened.

    No slot to release: an expired job never acquired one.

    The staged input IS dropped here. A job failed on the wait budget will
    never run, so its document is dead weight the moment this writes FAILED --
    and `run_ttl_cleanup` would otherwise hold it for the full
    AGENT_KV_RESULT_TTL_DAYS (7). That phase stays the backstop, which is why
    a storage failure here is logged and ignored rather than retried: the row
    keeps its `input_ref`, so it stays in the TTL candidate set.
    """
    if not settings.AGENT_KV_EXTRACTION_ENABLED:
        # Gated on the master stop, same as `promote_for_organization`. The
        # stop freezes promotion so the queued rows can resume when it is
        # turned back on -- which `sample.env` and the API reference both
        # promise. This clock is `created_at`, so leaving it running meant the
        # freeze held each row in place while its budget ran out underneath it,
        # and then this phase wrote FAILED and `_drop_staged_input` DELETED the
        # document: the freeze destroying what it promised to preserve.
        #
        # The cost of gating is that a stop left on indefinitely accumulates
        # queued rows and their staged documents. That is the right trade --
        # it is reversible, and the alternative is not.
        return 0
    # The NARROWEST budget any organisation could have decides what the query
    # selects; each candidate is then re-checked against ITS OWN budget below.
    #
    # Narrowest, not widest: a row LOWERING a tenant's ceiling RAISES that
    # tenant's budget, because fewer slots means a longer legitimate drain. So
    # one installation-wide cutoff either fails jobs that were draining
    # normally (if it is the default) or delays expiry for everyone (if it is
    # the most generous). Selecting on the narrowest and filtering in Python
    # is the only one of the three that is correct for every organisation, and
    # it keeps this to one query. Oldest-first, so the jobs most likely to be
    # genuinely expired are the ones inside `_EXPIRE_BATCH_LIMIT`.
    narrowest = min(
        settings.AGENT_KV_MAX_QUEUE_WAIT_SECONDS,
        queue_bounds.wait_budget_seconds(queue_bounds.MAX_FILES_PER_SUBMIT),
    )
    now = timezone.now()
    # Each arm carries its OWN clock, because "waiting since" is a different
    # column for the two shapes. A queued single-extractor job joins the queue
    # at submit, so `created_at` is the instant it started waiting. A follower
    # is created at submit but waits for its LEADER first; it starts waiting
    # for a slot only at the refusal `queued_at` records, and charging it from
    # `created_at` would bill a long OCR pass against the queue budget and
    # terminalize a healthy job mid-run.
    #
    # A NULL `queued_at` satisfies neither comparison, which is what keeps a
    # follower that has not yet been refused out of this set entirely.
    cutoff = now - timedelta(seconds=narrowest)
    expired = AgentKVJob.objects.filter(
        Q(**QUEUED, created_at__lt=cutoff) | Q(**WAITING_FOLLOWER, queued_at__lt=cutoff),
    ).order_by("created_at")[:_EXPIRE_BATCH_LIMIT]
    failed = 0
    for job in expired:
        try:
            # STRICT: this loop writes FAILED and deletes the document, and
            # the non-strict fallback silently shortens a lowered-ceiling
            # tenant's budget -- so a Redis hiccup would terminalize jobs that
            # were draining normally. Skipping costs one tick; the row keeps
            # its payload and its place, and the next tick re-evaluates it.
            budget = _org_queue_bounds(job.organization_id, strict=True)[0]
        except Exception:
            logger.warning(
                "agent-kv could not resolve the wait budget for organization "
                "%s; leaving job %s queued rather than failing it on a "
                "fallback budget",
                job.organization_id,
                job.id,
                exc_info=True,
            )
            continue
        # The same two clocks as the query above, read off the row itself.
        waiting_since = job.queued_at or job.created_at
        if waiting_since >= now - timedelta(seconds=budget):
            # Still inside its own budget -- selected only because the query
            # above uses the narrowest budget any organisation could have.
            continue
        # `require=QUEUED` re-checks in the UPDATE, so a job promoted between
        # the select and the write is not failed out from under its executor --
        # the same race phase 1 closes the same way.
        # The predicate this row was SELECTED by is the one the UPDATE must
        # re-check. Passing `QUEUED` for a follower matched zero rows on every
        # expiry -- it asserts a `dispatch_payload` a child never has -- so the
        # row would be read every tick and never failed.
        require = QUEUED if job.dispatch_payload is not None else WAITING_FOLLOWER
        if AgentKVJob.mark_terminal(
            job.id,
            job.organization_id,
            JobStatus.FAILED,
            error=QUEUE_TIMEOUT_ERROR,
            require=require,
        ):
            failed += 1
            # Docs section 8 promises one terminal POST, and a webhook-driven
            # caller does not poll: without this a job they were told was
            # accepted reaches FAILED in silence, which is the defect phases 1
            # and 2 were already fixed for.
            dispatch_terminal_webhook(job, "failed")
            _drop_staged_input(job)
    return failed


def _org_queue_bounds(organization_id, *, strict: bool = False) -> tuple[int, int]:
    """This organisation's (wait budget, depth bound), in seconds and jobs.

    Both bounds answer "how much can this organisation's queue actually
    drain", and the answer depends on ITS ceiling -- which an
    `AgentKVOrganizationRateLimit` row may LOWER well below the installation
    default. Reading the settings directly instead admitted a tenant pinned to
    a ceiling of 1 against a budget computed for 5: 35 jobs accepted with a
    202 against 7 the budget could drain, and ~25 of a full batch came back
    FAILED hours later while capacity drained exactly as designed, each having
    already committed its document.

    **An explicitly configured value wins, for every organisation.** Detected
    two ways, in order: the `*_PINNED` flags `settings/base.py` records from
    `os.environ`, then -- for a value those cannot see, because `override_settings`
    and a `cloud.py` assignment set no environment variable -- a comparison
    against what the INSTALLATION ceiling would derive.

    Neither alone is sufficient. Without the flags, pinning a bound to exactly
    the figure the default derives read as "unset" and was re-derived per
    organisation. Without the comparison, `AGENT_KV_MAX_QUEUED_PER_ORG=0`
    ("disable the bound") assigned in `cloud.py` would be re-derived straight
    back into force.

    Non-strict BY DEFAULT: this is a bounds calculation, not an admission
    decision, so a limiter lookup failure must not 500 a submit. `acquire_slot`
    is the strict reader and still refuses on its own terms.

    `strict=True` is for a caller whose decision is IRREVERSIBLE.
    `fail_expired_queued_jobs` is the case: the fallback is the installation
    ceiling, and a row that LOWERS a tenant's ceiling RAISES its wait budget
    (fewer slots, longer legitimate drain), so on a Redis or database hiccup a
    ceiling-1 tenant's 32h budget silently became the default 7h -- and the
    jobs still draining normally inside it were written FAILED and their
    documents DELETED. There is no undo for that, and the fallback was invisible
    in the outcome. Raising instead lets that caller skip the tick and retry.
    """
    installation = settings.AGENT_KV_CONCURRENT_LIMIT
    configured_wait = settings.AGENT_KV_MAX_QUEUE_WAIT_SECONDS
    configured_depth = getattr(settings, "AGENT_KV_MAX_QUEUED_PER_ORG", 0)

    # Explicit first, inferred second. An operator who pinned a bound to exactly
    # the figure the installation default derives -- the likely pin, since
    # `sample.env` carries those numbers commented out and pinning begins by
    # uncommenting one -- was read as "not configured" by the comparison alone,
    # and had the value re-derived per organisation: the opposite of pinning.
    # The comparison stays as the fallback because `override_settings` and a
    # value `cloud.py` assigns set no environment variable, so neither sets the
    # flag. See the flags' own comment in `settings/base.py`.
    wait_is_derived = not getattr(
        settings, "AGENT_KV_MAX_QUEUE_WAIT_SECONDS_PINNED", False
    ) and configured_wait == queue_bounds.wait_budget_seconds(installation)
    # Against BOTH derivations, because `settings/base.py` derives the depth
    # default from the wait IN FORCE: pinning the wait alone moves that default
    # off `max_queued(installation)`. Comparing against that one figure read an
    # unpinned depth as pinned, both bounds then looked explicit, and the early
    # return below skipped the drain invariant -- admitting 32 against 5
    # drainable at ceiling 5, with the expiry deleting the tail's documents.
    depth_is_derived = not getattr(
        settings, "AGENT_KV_MAX_QUEUED_PER_ORG_PINNED", False
    ) and configured_depth in (
        queue_bounds.max_queued(installation),
        queue_bounds.max_queued(installation, wait_seconds=configured_wait),
    )
    if not (wait_is_derived or depth_is_derived):
        # Both pinned: no reason to resolve the row at all. The invariant below
        # is NOT applied here -- with both numbers set explicitly the operator
        # can see the pair and reconciling them is their call. It is the
        # half-pinned case that hides the mismatch, which is what the invariant
        # is for.
        return configured_wait, configured_depth

    ceiling = _org_limit(str(organization_id), strict=strict)
    # The PLATFORM ceiling binds this organisation's drain rate too, and both
    # bounds are a statement about drain rate. Reading only the per-org ceiling
    # computed every tenant's budget as though it owned that ceiling outright:
    # with a platform limit of 10 and twenty tenants at 5, each was budgeted for
    # 5 concurrent extractions while its real share was 0.5, so the expiry
    # failed almost the whole backlog and deleted the documents while the
    # platform drained exactly as configured.
    #
    # `min` is still optimistic -- the platform ceiling is SHARED, so a tenant's
    # true share is smaller again -- but it is no longer optimistic by the
    # number of tenants, which is the part that made the budget meaningless.
    # Sizing for the real share needs a tenant count this function has no
    # business querying per submit.
    platform = _global_limit()
    effective = min(ceiling, platform) if platform > 0 else ceiling

    wait = (
        queue_bounds.wait_budget_seconds(effective)
        if wait_is_derived
        else configured_wait
    )
    depth = (
        queue_bounds.max_queued(effective, wait_seconds=wait)
        if depth_is_derived
        else configured_depth
    )
    # THE INVARIANT: whatever depth is admitted must be drainable inside `wait`.
    # `max_queued` floors at one full submit so a documented-maximum batch is
    # never refused for depth -- and for a throttled tenant that floor exceeds
    # what a pinned wait can drain. Pinning the wait to its own documented
    # default (the action `sample.env` steers an operator into) then admitted 32
    # against 7 drainable and the expiry deleted the other 25's documents.
    #
    # Raising the wait rather than lowering the depth, deliberately: refusing
    # part of a legitimate 32-file submit with `queue_full` is a worse contract
    # than taking longer to drain it, and the wait budget is not a promise of
    # speed -- it is the point past which a job is presumed stuck.
    needed = queue_bounds.drain_seconds(depth, effective)
    if needed > wait:
        wait = needed
    return wait, depth


def queue_depth(organization_id) -> int:
    """How many of this organisation's jobs are waiting for a slot."""
    return AgentKVJob.objects.filter(organization_id=organization_id, **QUEUED).count()


def queue_has_room(organization_id) -> tuple[bool, int]:
    """`(has_room, the bound that was applied)`, for this organisation.

    Returns the bound, not just the verdict, because the caller's 429 has to
    name the number that actually refused it. Interpolating
    `settings.AGENT_KV_MAX_QUEUED_PER_ORG` instead told a tenant pinned to a
    ceiling of 1 that it had "35 jobs waiting" while the refusal fired at 32,
    and a tenant at 10 that it had 35 while the bound was 40 -- a backpressure
    signal naming a number the caller can neither reach nor rely on.

    Counted per organisation, not globally: the ceiling that the queue waits
    on is per organisation, so one tenant's backlog must not refuse another's
    submit. The bound itself is per organisation too -- derived from this
    org's ceiling, which a rate-limit row may have lowered.

    Called PER FILE, from `execution_views`'s `for spec in file_specs` loop,
    so a 32-file batch arriving near the bound is accepted up to it and each
    remaining file carries its own `queue_full` error in the 202 body. That is
    deliberate and tested: refusing the whole batch would throw away the files
    there was room for, and every file that is accepted has already been
    staged. The per-file errors are how the caller learns which.
    """
    try:
        limit = _org_queue_bounds(organization_id)[1]
        if limit <= 0:
            # 0 or negative disables the bound, as it does for the platform
            # ceiling. Unlike the per-org CONCURRENCY ceiling, 0 here cannot
            # mean "refuse everything": a submit that gets a slot never queues
            # at all.
            return True, limit
        return queue_depth(organization_id) < limit, limit
    except Exception:
        # Non-raising, matching `_org_queue_bounds`' own stated contract: this
        # is a bounds calculation, not an admission decision. It runs OUTSIDE
        # `_accept_one_file`'s try, so a database error here escaped the
        # per-file containment and took the whole batch down with it -- losing
        # the handles for documents already staged, dispatched and billed.
        # Called once PER FILE, so a 32-file batch admits up to 32 over the
        # bound while the error persists, not one. Still the right trade --
        # admitting over the bound is recoverable; losing a caller's only
        # reference to running, billable work is not.
        logger.exception(
            "agent-kv could not evaluate the queue depth bound for "
            "organization %s; admitting the job",
            organization_id,
        )
        return True, 0


def _drop_staged_input(job) -> None:
    """Delete a timed-out job's document and blank the ref if it went.

    Blanked only when the delete is CONFIRMED, the same rule
    `maintenance.run_ttl_cleanup` follows: TTL cleanup selects candidates by
    `input_ref > "" OR result_ref > ""`, so blanking a ref whose delete failed
    drops the row out of the candidate set permanently and leaves the object
    in the bucket with nothing pointing at it.

    The row stays readable either way -- `expires_at` is untouched, so the
    caller can still fetch the FAILED status and learn why their job did not
    run. Expiring the row here would take that answer away from them.
    """
    try:
        cleared = delete_job_files(job)
        if "input_ref" in cleared:
            AgentKVJob.objects.filter(id=job.id).update(input_ref="")
    except Exception:
        logger.exception(
            "agent-kv could not drop the staged input for timed-out job %s; "
            "TTL cleanup remains the backstop",
            job.id,
        )
