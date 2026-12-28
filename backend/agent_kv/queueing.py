"""Server-side queueing for Agent-KV submits.

The ceiling means "concurrently EXTRACTING", not "submitted". A submit that
cannot get a slot is accepted and left `PENDING` with its dispatch payload, and
a promoter dispatches it when a slot frees.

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
#: `_waiting_child_excluded` deliberately keeps it out of the abandoned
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
#: The OTHER reason a queued job is terminalized, and a different thing to tell
#: the caller: this one never got as far as waiting too long for a slot, it
#: outlived the window in which its own result would have been readable.
QUEUE_EXPIRED_ERROR = "Job expired before a concurrency slot became free"

#: How many organisations one freed PLATFORM slot is offered to before giving
#: up and leaving it to the sweep. More than one because the first may be at
#: its own ceiling; bounded because this runs on a terminal request path.
_CROSS_ORG_ATTEMPTS = 5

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


def fail_undispatched_children(parent, error: str) -> None:
    """Fail the children of a multi-extractor job that was failed in the queue."""
    for child in AgentKVJob.objects.filter(parent_id=parent.id).exclude(
        status__in=list(AgentKVJob.TERMINAL)
    ):
        if AgentKVJob.mark_terminal(
            child.id, child.organization_id, JobStatus.FAILED, error=error
        ):
            _drop_staged_input(child)


def _dispatch_leader(parent, leader) -> bool:
    """Dispatch a promoted multi-extractor job's OCR leader, on a slot held.

    A job whose first run cannot be enqueued fails whole, as at submit.
    """
    # `multi` imports this module.
    from agent_kv import multi

    if multi.dispatch_child(leader, parent=parent, slot_held=True):
        return True
    AgentKVConcurrencyLimiter.release(str(leader.organization_id), str(leader.id))
    # The parent first: a cancel that got here before this owns the children.
    if AgentKVJob.mark_terminal(
        parent.id,
        parent.organization_id,
        JobStatus.FAILED,
        error=multi.DISPATCH_FAILED_ERROR,
    ):
        fail_undispatched_children(parent, multi.DISPATCH_FAILED_ERROR)
        dispatch_terminal_webhook(parent, "failed")
    return False


def _slot_job(job):
    """The row whose slot runs `job`: itself, or a multi-extractor job's leader."""
    if not job.is_multi:
        return job
    from agent_kv import multi

    children = multi.children_of(job)
    leader_name = multi.leader_of(child.extractor for child in children)
    return next(child for child in children if child.extractor == leader_name)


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
    # EXPIRED ROWS ARE NOT PROMOTED. `expires_at` is the retention window, and
    # `JobResultView` refuses a result past it -- so dispatching one spends an
    # extraction the caller can never fetch. A queued row can reach it while
    # the master stop holds promotion (the TTL arm of the expiry sweep does not
    # stand down), and between it passing and the next sweep tick a completion
    # would otherwise promote it. Left for `fail_expired_queued_jobs`, which is
    # what terminalizes them and drops the staged document.
    candidates = (
        AgentKVJob.objects.filter(organization_id=organization_id, **QUEUED)
        .exclude(expires_at__lt=timezone.now())
        .order_by("created_at")[: budget * _CANDIDATE_OVERFETCH]
    )

    for job in candidates:
        if promoted >= budget:
            break
        # The payload must be read BEFORE the claim, because claiming is what
        # clears it.
        payload = job.dispatch_payload or {}
        slot_job = _slot_job(job)
        slot_id = str(slot_job.id)
        decision = AgentKVConcurrencyLimiter.acquire_slot(org_id, slot_id)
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
            # The expiry re-check rides along with the claim, for the same
            # reason the status does: the select above can be a tick old.
            claimed = (
                AgentKVJob.objects.filter(id=job.id, **QUEUED)
                .exclude(expires_at__lt=timezone.now())
                .update(dispatch_payload=None, dispatched_at=timezone.now())
            )
        except Exception:
            # The slot is already acquired. Letting this escape leaves it held
            # against a job that is still QUEUED, so every later promoter picks
            # that same head-of-queue row, gets `already_held` and returns 0 --
            # promotion stops for this organisation until SLOT_TTL_SECONDS.
            AgentKVConcurrencyLimiter.release(org_id, slot_id)
            raise
        if claimed != 1:
            # Someone else took it, or it was cancelled between the select and
            # here. Give the slot straight back; holding it would shrink the
            # organisation's ceiling by one for six hours.
            AgentKVConcurrencyLimiter.release(org_id, slot_id)
            continue

        if job.is_multi:
            if _dispatch_leader(job, slot_job):
                promoted += 1
                logger.info("agent-kv promoted queued job %s", job.id)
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


def promote_after_release(organization_id, *, offer_to_followers: bool = True) -> int:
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
        # A waiting FOLLOWER first, then the queue. Both want the one slot this
        # release freed, and the follower's leader has already run and been
        # billed: starving it discards paid work and ends with the whole job
        # FAILED on the wait budget, while a queued job has not started and
        # loses only latency. A dispatched follower consumes the slot, so the
        # queue waits for the next release.
        #
        # Imported here rather than at module scope: `multi` imports this
        # module's `promote_after_release` for its own release paths, and a
        # top-level import either way closes the cycle.
        from agent_kv import multi

        # `offer_to_followers=False` closes a re-entry cycle rather than
        # changing the preference: `multi.dispatch_child`'s failure paths
        # release and hand on, and handing on THROUGH this branch calls
        # `dispatch_child` again, so one transient enqueue failure walked the
        # organisation's waiting followers and failed each in turn, inside the
        # first failure's own stack. The queue below cannot re-enter.
        if offer_to_followers and multi.release_followers_for_organization(
            organization_id, limit=1
        ):
            return 1
        promoted = promote_for_organization(organization_id, budget=1)
        if promoted:
            return promoted
        # The freed slot may not belong to THIS organisation. Every call site
        # passes the finalizing job's own org, which is right when the per-org
        # ceiling was what refused the queue -- but when the PLATFORM ceiling
        # is the binding constraint the slot is platform capacity, and it
        # belongs to whichever organisation is waiting on it. A tenant sitting
        # under its own ceiling, blocked only by the platform cap, was
        # therefore never promoted by any release: its queue moved solely on
        # the sweep, which is not scheduled in this repo at all.
        #
        # Only when a platform ceiling is actually configured (`0` means no
        # platform cap, so there is nothing for it to have been the binding
        # constraint OF), and only when this organisation took nothing --
        # otherwise the slot is spoken for and this would over-promote.
        if _global_limit() > 0:
            return _promote_another_organization(organization_id)
        return 0
    except Exception:
        logger.exception(
            "agent-kv queue promotion failed for organization %s", organization_id
        )
        return 0


def _promote_another_organization(exclude_organization_id) -> int:
    """Give one freed PLATFORM slot to the organisation waiting longest.

    One, because one slot was freed, and `budget=1` for the same reason --
    this is not a drain, it is handing on a single slot the releasing
    organisation had no queue for.

    Ordered by each organisation's OLDEST queued job, the same fairness
    `promote_all_organizations` applies and for the same reason: an unordered
    read lets Postgres return whichever organisation it likes, and it tends to
    return the same one tick after tick.

    `exclude_organization_id` is the releasing organisation, which the caller
    has already tried and which has nothing queued -- including it would spend
    a query re-learning that.
    """
    org_ids = list(
        AgentKVJob.objects.filter(**QUEUED)
        .exclude(organization_id=exclude_organization_id)
        .values("organization_id")
        .annotate(oldest=Min("created_at"))
        .order_by("oldest")
        .values_list("organization_id", flat=True)[:_CROSS_ORG_ATTEMPTS]
    )
    for org_id in org_ids:
        # Guarded for the reason `promote_all_organizations` documents: this
        # runs on a terminal path whose own accounting is already done, and a
        # failure to drain someone else's backlog must not surface there.
        try:
            promoted = promote_for_organization(org_id, budget=1)
        except Exception:
            logger.exception(
                "agent-kv cross-organisation promotion failed for org %s", org_id
            )
            continue
        # A zero here means THAT organisation is at its own ceiling, not that
        # the platform is: the slot just freed is still free, and the next
        # organisation waiting may have room for it. Taking only the
        # longest-waiting one left a freed platform slot idle until the next
        # sweep tick whenever that organisation was itself saturated --
        # `promote_all_organizations` documents the same trap for its slice.
        if promoted:
            return promoted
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


#: When the sweep last SAW `AGENT_KV_EXTRACTION_ENABLED` off.
_STOP_SEEN_KEY = "agent_kv:extraction_stopped_seen_at"


def _stop_memory_seconds() -> int:
    """How long that mark is kept: the WIDEST budget any organisation can have.

    A ceiling of 1 derives the longest one, and a lowered ceiling is exactly
    the case that gets the longest legitimate drain -- so anything shorter
    would stop protecting the tenants with the most to lose first.
    """
    return max(
        settings.AGENT_KV_MAX_QUEUE_WAIT_SECONDS,
        queue_bounds.wait_budget_seconds(1),
    )


def _stop_seen_at(now) -> float | None:
    """Record or read the master stop. The budget arms skip any budget that
    began before this mark, so a pause is not charged as wait time.

    Observed HERE because nothing in the process sees the flip: the setting is
    read from the environment and the sweep is the only thing on a timer. The
    mark is written on every tick the stop is on, so it names the END of the
    pause to within one tick, and it expires on its own.

    NOTHING escapes, and the caller's TTL arm is why: that arm is deliberately
    ungated and must reclaim a document past its retention window whatever
    Redis is doing, so a cache failure that propagated from here would take
    the one phase that can reclaim those rows down with it. Returning `None`
    loses only the pause credit, degrading to the behaviour before this mark
    existed.

    EPOCH SECONDS, not a datetime: the cache backend is not required to
    preserve a Python type, and this one hands a `datetime` back as an ISO
    string. Anything that will not read as a number is treated as absent.
    """
    from django.core.cache import cache

    try:
        if not settings.AGENT_KV_EXTRACTION_ENABLED:
            cache.set(_STOP_SEEN_KEY, now.timestamp(), timeout=_stop_memory_seconds())
            # The arms are gated on the stop anyway; nothing reads this value.
            return None
        raw = cache.get(_STOP_SEEN_KEY)
        return None if raw is None else float(raw)
    except Exception:
        return None


def _over_budget_rows(now, limit: int, exclude_ids=(), stopped_at=None) -> list:
    """Queued rows past THEIR OWN organisation's wait budget, oldest first.

    `exclude_ids` are the rows the TTL arm already holds. A row past both its
    retention window and its budget satisfies both arms, and counting it twice
    spends two of the tick's positions on one job -- so other overdue rows wait
    a tick for nothing. Excluded here rather than deduplicated afterwards
    because the limit is applied inside the query.

    Grouped by organisation because the budget IS per organisation, and one
    global slice cannot be: taken against the narrowest budget any organisation
    could have, it fills with rows that are still inside their own, which the
    loop then skips -- so a few slow-ceiling tenants' healthy backlog can
    occupy the whole slice on every tick and the rows that really have expired
    are never reached, which is the liveness this phase exists to provide.
    `promote_all_organizations` groups by organisation against the same trap.

    A budget that will not resolve skips the ORGANISATION rather than the row:
    the lookup is per organisation, so a failure says nothing about any single
    job, and the next tick re-evaluates all of them.
    """
    if limit <= 0:
        return []
    narrowest = min(
        settings.AGENT_KV_MAX_QUEUE_WAIT_SECONDS,
        queue_bounds.wait_budget_seconds(queue_bounds.MAX_FILES_PER_SUBMIT),
    )
    # The narrowest budget still decides which organisations are WORTH a
    # lookup; it no longer decides which rows are returned.
    floor = now - timedelta(seconds=narrowest)
    org_ids = list(
        AgentKVJob.objects.filter(
            Q(**QUEUED, created_at__lt=floor) | Q(**WAITING_FOLLOWER, queued_at__lt=floor)
        )
        .exclude(id__in=exclude_ids)
        .values("organization_id")
        .annotate(oldest=Min("created_at"))
        .order_by("oldest")
        .values_list("organization_id", flat=True)[:_PROMOTE_ORG_LIMIT]
    )
    rows: list = []
    for org_id in org_ids:
        try:
            # STRICT for the reason the loop below gives: this selects rows for
            # a write that deletes a document.
            budget = _org_queue_bounds(org_id, strict=True)[0]
        except Exception:
            logger.warning(
                "agent-kv could not resolve the wait budget for organization "
                "%s; leaving its queued jobs alone this tick",
                org_id,
                exc_info=True,
            )
            continue
        cutoff = now - timedelta(seconds=budget)
        if stopped_at is not None and stopped_at >= cutoff.timestamp():
            # The paused time is not subtracted, it is simply not charged:
            # every row gets a full budget from the resume, which is what
            # "resume when it is turned back on" has to mean if it is to mean
            # anything. Per organisation, because the budget is -- an earlier
            # draft also short-circuited the whole function against the
            # NARROWEST budget, which changed no outcome this one does not
            # already reach and gave the rule a second place to drift.
            continue
        rows += list(
            AgentKVJob.objects.filter(
                Q(organization_id=org_id)
                & (
                    Q(**QUEUED, created_at__lt=cutoff)
                    | Q(**WAITING_FOLLOWER, queued_at__lt=cutoff)
                )
            )
            .exclude(id__in=exclude_ids)
            .order_by("created_at")[: limit - len(rows)]
        )
        if len(rows) >= limit:
            break
    return rows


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
    now = timezone.now()
    stopped_at = _stop_seen_at(now)
    # The TTL arm, and it is deliberately NOT gated on the master stop below.
    # A queued row past its own `expires_at` has an unreadable result whatever
    # the operator does next, and its staged customer document is being held
    # past the window the docs state. `run_ttl_cleanup` cannot reclaim it --
    # that phase filters on TERMINAL status and these rows are PENDING -- so
    # while this function returned 0 under the stop, NOTHING in the system
    # could reclaim them. The retention promise is not the operator's to
    # suspend. What the stop IS for is narrower: see the budget arms below.
    expired = list(
        AgentKVJob.objects.filter(
            Q(**QUEUED, expires_at__lt=now) | Q(**WAITING_FOLLOWER, expires_at__lt=now)
        ).order_by("created_at")[:_EXPIRE_BATCH_LIMIT]
    )
    if settings.AGENT_KV_EXTRACTION_ENABLED:
        # The budget arms DO stand down under the stop, which is what the gate
        # was really for. This clock is `created_at`, so leaving them running
        # held each row in place while its budget ran out underneath it, and
        # then this phase wrote FAILED and `_drop_staged_input` DELETED the
        # document: the freeze destroying what it promised to preserve. A job
        # frozen by a deliberate pause has not waited too long for a SLOT --
        # it is waiting for the operator. `stopped_at` is what carries that
        # across the RESUME, where gating alone left the first tick after it
        # doing exactly what the gate was there to stop.
        expired += _over_budget_rows(
            now,
            _EXPIRE_BATCH_LIMIT - len(expired),
            exclude_ids=[job.id for job in expired],
            stopped_at=stopped_at,
        )
    failed = 0
    for job in expired:
        # Which arm selected this row. A TTL-expired row needs no budget
        # lookup and must not be skipped by one that fails: its document is
        # past the retention window whatever Redis says.
        ttl_expired = job.expires_at is not None and job.expires_at < now
        error = QUEUE_EXPIRED_ERROR if ttl_expired else QUEUE_TIMEOUT_ERROR
        if not ttl_expired:
            try:
                # STRICT: this loop writes FAILED and deletes the document, and
                # the non-strict fallback silently shortens a lowered-ceiling
                # tenant's budget -- so a Redis hiccup would terminalize jobs
                # that were draining normally. Skipping costs one tick; the row
                # keeps its payload and its place, and the next tick
                # re-evaluates it.
                budget = _org_queue_bounds(job.organization_id, strict=True)[0]
            except Exception:
                logger.warning(
                    "agent-kv could not resolve the wait budget for "
                    "organization %s; leaving job %s queued rather than "
                    "failing it on a fallback budget",
                    job.organization_id,
                    job.id,
                    exc_info=True,
                )
                continue
            # The same two clocks as the query above, read off the row itself.
            waiting_since = job.queued_at or job.created_at
            if waiting_since >= now - timedelta(seconds=budget):
                # Still inside its own budget -- selected only because the
                # query above uses the narrowest budget any organisation
                # could have.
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
            error=error,
            require=require,
        ):
            failed += 1
            # Docs section 8 promises one terminal POST, and a webhook-driven
            # caller does not poll: without this a job they were told was
            # accepted reaches FAILED in silence, which is the defect phases 1
            # and 2 were already fixed for.
            dispatch_terminal_webhook(job, "failed")
            _drop_staged_input(job)
            if job.is_multi:
                fail_undispatched_children(job, error)
    return failed


def _org_queue_bounds(organization_id, *, strict: bool = False) -> tuple[int, int]:
    """This organisation's (wait budget, depth bound), in seconds and jobs.

    Both bounds answer "how much can this organisation's queue actually
    drain", and the answer depends on ITS ceiling -- which an
    `AgentKVOrganizationRateLimit` row may LOWER well below the installation
    default, so reading the settings directly admits more than that
    organisation can drain and fails the excess hours later.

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
    (fewer slots, longer legitimate drain), so falling back SHORTENS the budget
    and fails jobs that are draining normally -- and this caller's write
    (FAILED, staged document deleted) has no undo. Raising instead lets that
    caller skip the tick and retry.
    """
    installation = settings.AGENT_KV_CONCURRENT_LIMIT
    configured_wait = settings.AGENT_KV_MAX_QUEUE_WAIT_SECONDS
    configured_depth = getattr(settings, "AGENT_KV_MAX_QUEUED_PER_ORG", 0)

    # Explicit first, inferred second. An operator who pinned a bound to exactly
    # the figure the installation default derives -- the likely pin, since
    # `sample.env` carries those numbers commented out -- reads as "not
    # configured" to the comparison alone, and has the value re-derived per
    # organisation: the opposite of pinning.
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

    # THE CEILING ON THAT RAISE: a wait longer than the result TTL is not a
    # budget, it is a promise the storage layer has already broken. A result is
    # deleted `AGENT_KV_RESULT_TTL_DAYS` after submit and the promoter's filter
    # carries no `expires_at` clause, so the tail of a backlog whose drain
    # exceeds the TTL is promoted, dispatched, BILLED, and then 404s on every
    # `GET /{job_id}/result`. Nothing unusual has to be configured to reach it:
    # a depth of 200 against a ceiling of 1 drains in 8.33 days, past the
    # 7-day default.
    #
    # The DEPTH is deliberately left where it is, and lowering it here would
    # be dead code: `max_queued` floors at one full `MAX_FILES_PER_SUBMIT`
    # batch so a documented-maximum submit is never refused, and 32 jobs need
    # 32 cycles at a ceiling of 1 -- 115200s -- whatever is passed for the
    # wait. So a recomputed depth can never come back smaller than the floor,
    # and the floor is already larger than any TTL this clamp binds under.
    #
    # Which means the clamp binds in exactly two shapes, and in both the depth
    # is not ours to move:
    #   - a PINNED depth above the derived one (the reachable case: 200
    #     against a ceiling of 1 drains in 8.33 days). The pair is the
    #     operator's and it is visible, the same reasoning as the both-pinned
    #     early return.
    #   - a TTL shorter than one full batch's drain, where the floor wins by
    #     design.
    # The expiry sweep's TTL arm is the backstop for both: it terminalizes the
    # tail at `expires_at` instead of letting it run past its own result.
    ttl_seconds = int(settings.AGENT_KV_RESULT_TTL_DAYS) * 86400
    if wait > ttl_seconds:
        wait = ttl_seconds
    return wait, depth


def queue_depth(organization_id) -> int:
    """How many of this organisation's jobs are waiting for a slot."""
    return AgentKVJob.objects.filter(organization_id=organization_id, **QUEUED).count()


def queued_ahead_of(organization_id, created_at) -> int | None:
    """How many of this organisation's queued jobs were created before this one.

    `None` when the count could not be taken, which the caller admits on.
    Non-raising for the reason `queue_has_room` below states at length: both
    run outside `_accept_one_file`'s try, so an exception here takes down a
    batch whose earlier files are already staged, dispatched and billed, and
    the caller gets a 500 carrying none of their handles. Refusing instead
    would discard this file's own paid upload over a transient lookup.

    The ADMISSION check, where `queue_depth` is the advisory one. `queue_has_room`
    runs before the row exists, so concurrent submits all read the same count and
    all pass it -- the bound is then exceeded by however many were in flight, and
    the overflow is staged documents that the wait budget fails hours later.

    Re-asking after the row lands fixes that, but only if each submitter gets a
    stable answer: a plain re-count tells every one of them the queue is over,
    and they all back out of a queue that had room for some. Counting the rows
    AHEAD instead ranks them by the order they arrived, so exactly the first
    `bound` are admitted and the rest are refused -- the same rows the bound
    would have admitted had the submits been serial.
    """
    try:
        return (
            AgentKVJob.objects.filter(organization_id=organization_id, **QUEUED)
            .filter(created_at__lt=created_at)
            .count()
        )
    except Exception:
        logger.warning(
            "agent-kv could not re-count the queue ahead of job in "
            "organization %s; admitting it on the advisory check",
            organization_id,
            exc_info=True,
        )
        return None


def queue_has_room(organization_id) -> tuple[bool, int]:
    """`(has_room, the bound that was applied)`, for this organisation.

    Returns the bound, not just the verdict, because the caller's 429 has to
    name the number that actually refused it. Interpolating
    `settings.AGENT_KV_MAX_QUEUED_PER_ORG` instead names the installation
    figure, which a row that moves the organisation's ceiling moves the real
    bound away from -- a backpressure signal naming a number the caller can
    neither reach nor rely on.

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
