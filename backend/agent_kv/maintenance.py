"""Agent-KV platform-wide maintenance logic (spec §5.4).

Two independent, idempotent, batch-capped jobs -- the never-dispatched/
stuck-job sweep and the TTL cleanup of expired staged files -- live here so
there is exactly one implementation shared by both invocation paths:

* the internal HTTP endpoints (``agent_kv/internal_views.py::SweepView``/
  ``TTLCleanupView``, ``POST /internal/v1/agent-kv/sweep/`` and
  ``.../ttl-cleanup/``), driven by the OSS/self-hosted PG-scheduler periodic
  task mechanism (``workers/scheduler/agent_kv_tasks.py``); and
* the ``agent_kv_sweep``/``agent_kv_ttl_cleanup`` Django management commands
  (``agent_kv/management/commands/``), driven by a Kubernetes CronJob in the
  cloud deployment.

Both callers get the identical dict shape back (``{"swept": N, "timed_out":
M, "released": N, "promoted": N, "queue_expired": N, "followers_dispatched":
N, "rolled_up": N, "usage_requeued": N}`` /
``{"cleaned": N, "retained": N, "cache_deleted": N, "cache_failed": N}``), and
both entrypoints are equally safe to call
more often than needed, or concurrently with each other -- everything below
is either a guarded UPDATE (``AgentKVJob.mark_terminal``) or a targeted
single-row write, never a queryset-wide one.

The sweep's last phase re-queues usage reports that were lost (see
``_requeue_lost_usage_reports``).
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.db.models import Exists, OuterRef, Q
from django.db.models.functions import Coalesce
from django.utils import timezone

from agent_kv import multi, queueing, usage_reporting
from agent_kv.constants import MULTI_EXTRACTOR_NAME
from agent_kv.dispatch import dispatch_terminal_webhook
from agent_kv.models import AgentKVJob, JobStatus
from agent_kv.rate_limiter import SLOT_TTL_SECONDS, AgentKVConcurrencyLimiter
from agent_kv.storage import delete_job_files, sweep_document_cache

logger = logging.getLogger(__name__)

_MAINTENANCE_BATCH_LIMIT = 500
# Slots in each TTL-cleanup batch held for rows whose file delete failed before.
# Caps the retry lane (so failures cannot crowd out new expirations) and
# guarantees it (so new expirations cannot crowd out retries) -- review found
# the implementation starving each side in turn when one ordering tried to do
# both. 20% leaves 400 slots for the normal case, where nothing is retrying.
_TTL_RETRY_RESERVE = 100
#: Cache objects examined-and-acted-on per tick. Separate from
#: `_MAINTENANCE_BATCH_LIMIT`: that one bounds DB rows and the writes they
#: drive, while this bounds object-store calls on a tier with no rows at all,
#: so sharing the number would couple two unrelated costs.
_CACHE_SWEEP_LIMIT = 500
#: What "never dispatched" means, declared once because it is applied TWICE:
#: as the sweep's candidate query and again inside the guarded UPDATE that
#: terminalizes each candidate (`mark_terminal(require=...)`).
#:
#: Selecting and writing are two statements, and a delayed dispatch landing
#: between them turns a long-PENDING row into a live DISPATCHED one. Failing
#: it then would kill a job whose executor is still running and spending, and
#: release its concurrency slot -- and the executor's finalize could not
#: recover it either, because the row reads FAILED by then and only a
#: CANCELLED row is given a second look (`FinalizeView._salvage`). Re-stating
#: the predicate in the write makes the sweep lose that race instead of the
#: job (Greptile P1).
#:
#: The age cutoff is deliberately NOT in here: `created_at` never changes, so
#: re-checking it would be noise. Of the three keys below, `status` is the
#: terminal-race re-check and the other two are the columns a dispatch mutates.
#: `dispatch_payload__isnull` is what separates a NEVER-DISPATCHED job from a
#: QUEUED one. A never-dispatched job and a queued job are both PENDING with no
#: `dispatched_at`, so without that clause every job waiting for a free slot
#: would be force-failed as "never dispatched" one grace period after it was
#: accepted -- the queue would work for an hour and then start killing its own
#: backlog. Queued jobs have their own bound and their own error; see
#: `queueing.fail_expired_queued_jobs`.
#: DERIVED from `queueing.QUEUED`, not restated beside it. The two are the
#: same predicate differing in that one column, so deriving is what makes the
#: coupling structural: a key added to `QUEUED` reaches this phase instead of
#: silently leaving it selecting a shape the queue no longer means.
_NEVER_DISPATCHED = {**queueing.QUEUED, "dispatch_payload__isnull": True}

#: Phase 2's candidates. DISPATCHED/RUNNING is the ordinary case; the PENDING
#: arm is the promoter's claim window.
#:
#: `queueing.promote_for_organization` claims a queued job by clearing
#: `dispatch_payload` and stamping `dispatched_at` in one UPDATE, then calls
#: `dispatch_job`. Between those two the row is PENDING with a `dispatched_at`,
#: and until this arm existed that shape was selected by NOTHING: phase 1
#: requires `dispatched_at IS NULL`, phase 3 wants CANCELLED, and
#: `fail_expired_queued_jobs` requires a payload. A dispatch failure, a lost
#: `_record_dispatch`, or a pod dying in that window therefore stranded the row
#: non-terminal forever, holding its staged document because `run_ttl_cleanup`
#: only reaps TERMINAL rows.
#:
#: Both halves of the arm are load-bearing. `dispatch_payload__isnull=True`
#: excludes a job that is merely waiting for a slot, and
#: `dispatched_at__isnull=False` excludes the never-dispatched shape phase 1
#: owns -- without them this phase would force-fail the live backlog.
_STUCK_STATUSES = Q(status__in=[JobStatus.DISPATCHED, JobStatus.RUNNING]) | Q(
    status=JobStatus.PENDING,
    dispatch_payload__isnull=True,
    dispatched_at__isnull=False,
)
_NEVER_DISPATCHED_ERROR = "Job was never dispatched"
#: Excludes the parent row of a multi-extractor job from phases 1 and 2.
_NOT_A_PARENT = ~Q(extractor=MULTI_EXTRACTOR_NAME)
_SOME_CHILD_CLAIMED = Exists(
    AgentKVJob.objects.filter(parent_id=OuterRef("parent_id"), task_id__isnull=False)
)
_SOME_CHILD_DISPATCHED = Exists(
    AgentKVJob.objects.filter(
        parent_id=OuterRef("parent_id"), dispatched_at__isnull=False
    )
)
_STUCK_JOB_ERROR = "Job timed out"


def _waiting_child_excluded(cutoff) -> Q:
    """Excludes a multi-extractor child that is legitimately waiting.

    Its parent is live, and one of:

    - the parent is queued for a slot;
    - the parent left the queue after `cutoff` and no child is dispatched yet:
      a promoter is dispatching its leader now;
    - the child is unclaimed in a job whose dispatch has begun (some child is
      claimed), so it is waiting for its OCR leader. When no child was ever
      claimed the submit died before dispatching its leader; nothing will
      release those children, so every one of them is abandoned.
    """
    return ~(
        Q(parent__isnull=False)
        & ~Q(
            parent__status__in=[
                JobStatus.COMPLETED,
                JobStatus.FAILED,
                JobStatus.CANCELLED,
            ]
        )
        & (
            Q(parent__dispatch_payload__isnull=False)
            | (Q(parent__dispatched_at__gte=cutoff) & ~_SOME_CHILD_DISPATCHED)
            | (Q(task_id__isnull=True) & _SOME_CHILD_CLAIMED)
        )
    )


def _fail_unclaimed_siblings(child) -> int:
    # `task_id` is in the guard as well: a sibling claimed since has a
    # dispatch in flight and is no longer abandoned.
    unclaimed = {**_NEVER_DISPATCHED, "task_id__isnull": True}
    failed = 0
    siblings = AgentKVJob.objects.filter(parent_id=child.parent_id, **unclaimed).exclude(
        id=child.id
    )
    for sibling in siblings:
        if AgentKVJob.mark_terminal(
            sibling.id,
            sibling.organization_id,
            JobStatus.FAILED,
            error=_NEVER_DISPATCHED_ERROR,
            require=unclaimed,
        ):
            failed += 1
            AgentKVConcurrencyLimiter.release(
                str(sibling.organization_id), str(sibling.id)
            )
    return failed


def run_sweep() -> dict:
    """Terminalize PENDING-never-dispatched AND stuck jobs (spec §5.4).

    Two independent phases, run every call, each capped and counted
    separately:

    **Phase 1 -- never dispatched.** Mirrors ``workflow_manager``'s
    undispatched-execution sweep: the submit endpoint commits a PENDING row
    before dispatch runs, and an abort in between (client disconnect, worker
    crash, pod eviction) can leave it stranded with no owner -- ``PENDING``
    is not a terminal state, and nothing else recovers a job that was never
    queued. ``dispatched_at`` is stamped as a positive fact at dispatch
    time, so PENDING + older than the grace + ``dispatched_at IS NULL``
    means the dispatch never happened.

    **Phase 2 -- stuck in flight.** A job that *did* dispatch can still
    never terminalize: the executor pod can be killed, its callback queue
    can be lost, or the cloud engine itself can hang -- none of which
    ``mark_terminal`` ever sees, so a DISPATCHED/RUNNING row can sit
    forever holding a concurrency slot with no path back to terminal.
    ``dispatched_at`` (stamped positively at dispatch, spec §5.3/Fix 1) older
    than ``AGENT_KV_STUCK_JOB_GRACE_SECONDS`` is the only signal available --
    there is no heartbeat -- so this phase force-fails anything past that
    grace, same as the workflow reaper's stuck-execution recovery.

    Platform-wide by design (no ``org_id`` parameter) -- invoked by a
    periodic maintenance mechanism (spec §5.4), not by something acting on
    one job/org.

    Idempotent: ``mark_terminal``'s guarded UPDATE only terminalizes a row
    still in a non-terminal state, so a job already swept (or one that
    legitimately dispatched/finalized/was cancelled since the candidate
    query ran) is left alone by a repeat call. ``swept``/``timed_out`` each
    count guard successes, not candidates, so a race against a concurrent
    finalize/cancel/duplicate sweep is reflected accurately instead of
    double-counted.

    Each phase is independently batch-capped at ``_MAINTENANCE_BATCH_LIMIT``
    (oldest-first by its own ordering key) so a large backlog in either
    phase -- exactly what a dispatch-path or executor-fleet infra incident
    produces, which is also when this sweep matters most -- can't load
    unbounded into memory or hold a caller open through a long loop.
    Idempotency (above) is what makes this safe to cap: whatever a call
    doesn't reach is still there, unchanged, for the next tick.
    """
    now = timezone.now()

    # Phase 0 -- multi-extractor followers whose trigger was lost. A follower
    # is dispatched when its OCR leader reports `document_processing` done or
    # terminalizes; both triggers are best-effort, so this is what guarantees
    # a follower whose leader has moved on is never left waiting. Runs first
    # so phase 1 below never mistakes a releasable follower for an abandoned
    # submit. `release_followers` claims each dispatch, so racing a live
    # trigger cannot enqueue a follower twice.
    followers_dispatched = multi.sweep_waiting_followers(_MAINTENANCE_BATCH_LIMIT)

    never_dispatched_cutoff = now - timedelta(
        seconds=settings.AGENT_KV_SWEEP_GRACE_SECONDS
    )
    never_dispatched_candidates = AgentKVJob.objects.filter(
        # A multi-extractor parent is never dispatched itself -- its children
        # are -- and its terminal state is its children's to decide
        # (`multi.roll_up`), so neither phase 1 nor phase 2 may fail it.
        _NOT_A_PARENT,
        # A follower still waiting on a live parent is not abandoned: it is
        # waiting for its leader's OCR, and phase 0 dispatches it the moment
        # that leader moves on. Once the parent is terminal it is fair game.
        #
        # UNCLAIMED followers only. A claimed one (`task_id` set) whose
        # dispatch never landed is exactly what this phase exists for: its
        # claim keeps phase 0 from retrying it, so nothing else would ever
        # terminalize it, and its parent would wait forever.
        _waiting_child_excluded(never_dispatched_cutoff),
        created_at__lt=never_dispatched_cutoff,
        **_NEVER_DISPATCHED,
    ).order_by("created_at")[:_MAINTENANCE_BATCH_LIMIT]

    swept = 0
    # Children told to their parent only after the whole batch is failed:
    # telling the parent about one releases its siblings, which would
    # dispatch the very children being swept.
    swept_children = []
    for job in never_dispatched_candidates:
        # Per-job isolation is structural, not a try/except here:
        # mark_terminal is a guarded UPDATE that can't raise on a
        # normal outcome, and release() has its own internal
        # try/except (rate_limiter.py) -- so one job's failure can't
        # abort the loop for the rest of the batch.
        org_id = job.organization_id
        won = AgentKVJob.mark_terminal(
            job.id,
            org_id,
            JobStatus.FAILED,
            error=_NEVER_DISPATCHED_ERROR,
            # Re-checked in the UPDATE, not just in the SELECT above. See
            # `_NEVER_DISPATCHED`.
            require=_NEVER_DISPATCHED,
        )
        if won:
            swept += 1
            # Only a job this call actually terminalized held a slot
            # worth releasing here -- one a concurrent finalize/cancel
            # won instead already released its own slot on that path.
            AgentKVConcurrencyLimiter.release(str(org_id), str(job.id))
            # ...and only such a job owes a terminal notification. The sweep
            # is a THIRD path to a terminal state, alongside finalize and
            # cancel, and docs §8 promises a POST on every one of them. It
            # used to send nothing: a job whose dispatch was lost reached
            # FAILED in silence, and no later callback could cover for it --
            # it would find an already-terminal row, report `finalized:
            # False`, and correctly decline to send. The caller simply never
            # heard again about a job they were told was accepted.
            dispatch_terminal_webhook(job, "failed")
            if job.parent_id:
                swept_children.append(job)
    for job in swept_children:
        if job.task_id is None:
            # An abandoned submit: no child was ever claimed. Its siblings
            # may lie past this batch's limit, and the release below would
            # dispatch them -- one extractor billed for a job already failed.
            swept += _fail_unclaimed_siblings(job)
        multi.on_child_terminal(job)

    stuck_cutoff = now - timedelta(seconds=settings.AGENT_KV_STUCK_JOB_GRACE_SECONDS)
    # `dispatched_at__lt` OR `dispatched_at IS NULL`, not just the former.
    # A DISPATCHED/RUNNING row whose `dispatched_at` is NULL is unreachable by
    # a `__lt` filter alone -- SQL `NULL < x` is never true -- so such a row
    # would hang in a non-terminal state forever. dispatch.py now stamps
    # `dispatched_at` for any non-terminal row precisely so this cannot
    # normally happen; this arm is the backstop for the window that remains
    # (the worker dying between the enqueue and that stamp), because the cost
    # of missing one is a job that never terminalizes at all. Such a row falls
    # back to `created_at` for the age test, which is the only timestamp it
    # has.
    stuck_candidates = (
        AgentKVJob.objects.filter(
            # Both predicates. `_NOT_A_PARENT` keeps a multi-extractor parent
            # out (its terminal state is its children's to decide), and
            # `_STUCK_STATUSES` carries the PENDING arm the queue promoter's
            # claim window needs -- a row the promoter claimed but never
            # dispatched is PENDING with `dispatched_at` set, which the
            # DISPATCHED/RUNNING list alone does not select.
            _NOT_A_PARENT,
            _STUCK_STATUSES,
        )
        .filter(
            Q(dispatched_at__lt=stuck_cutoff)
            | Q(dispatched_at__isnull=True, created_at__lt=stuck_cutoff)
        )
        # Coalesce, not a bare `dispatched_at`. The second Q arm exists to
        # recover rows whose post-enqueue bookkeeping was lost -- they have
        # `dispatched_at IS NULL` -- but Postgres sorts ascending NULLS LAST,
        # so with a full batch of non-NULL stuck rows ahead of them those rows
        # were never selected. The backstop could not fire in exactly the
        # situation it exists for: a backlog.
        .order_by(Coalesce("dispatched_at", "created_at"))[:_MAINTENANCE_BATCH_LIMIT]
    )

    timed_out = 0
    for job in stuck_candidates:
        org_id = job.organization_id
        won = AgentKVJob.mark_terminal(
            job.id,
            org_id,
            JobStatus.FAILED,
            error=_STUCK_JOB_ERROR,
        )
        if won:
            timed_out += 1
            AgentKVConcurrencyLimiter.release(str(org_id), str(job.id))
            # Same as phase 1: this call terminalized the job, so this call
            # owes the notification. Best-effort, like every other enqueue
            # site -- a queue failure must not abort the rest of the batch.
            dispatch_terminal_webhook(job, "failed")
            if job.parent_id:
                multi.on_child_terminal(job)

    # Phase 2b -- multi-extractor parents whose children are all terminal but
    # which are not. Every child's terminal transition rolls its parent up, so
    # this finds only a roll-up that was lost: a finalize that died between
    # the child's terminal write and the roll-up, or two children finishing
    # together inside transactions that each read the other as still running.
    rolled_up = multi.sweep_stale_parents(_MAINTENANCE_BATCH_LIMIT)

    # Phase 3: release slots still held by jobs that were CANCELLED after being
    # dispatched.
    #
    # Cancelling a dispatched job deliberately does NOT release its slot -- the
    # executor is still running and still billing, so the slot belongs to the
    # finalize callback that will arrive when it finishes. But if that executor
    # dies, no callback ever arrives, and neither phase above selects a
    # CANCELLED row: phase 1 wants PENDING, phase 2 wants DISPATCHED/RUNNING.
    # The slot then sits occupied until Redis expires it.
    #
    # Bounded on BOTH sides, which is what keeps this from rescanning the same
    # ancient rows forever: old enough that the executor is presumed dead (so a
    # live one is not cut short) and young enough that Redis still holds the
    # slot (past the TTL there is nothing left to release).
    #
    # Both bounds read `dispatched_at`, and both of those are corrections.
    #
    # The floor used `AGENT_KV_STUCK_JOB_GRACE_SECONDS` against the slot TTL
    # ceiling. Both default to 21600, so the window was
    # `completed_at < now-21600 AND completed_at > now-21600` -- EMPTY, and
    # empty for any grace >= TTL. This phase could never select a row and
    # `released` was always 0, so an abandoned cancelled job held its org's
    # slot for the full six hours exactly as it would have with no phase 3 at
    # all. Hence the dedicated, shorter grace.
    #
    # The ceiling used `completed_at`, the CANCEL time, to decide whether Redis
    # still holds the slot -- but the slot is scored by when it was ACQUIRED,
    # at submit (`rate_limiter.acquire_slot` zadds with `now` and trims
    # below `now - SLOT_TTL`). A job submitted seven hours ago and cancelled a
    # minute ago has a recent `completed_at` and no slot left to release, and
    # the old bound would have selected it every sweep.
    # The floor is time since the CANCEL; the ceiling is the age of the slot.
    # Two different clocks, and the first correction here got that half right
    # and half wrong.
    #
    # Measuring the floor from `dispatched_at` was wrong for the reason review
    # gave: that column records ENQUEUEING, not when the executor picked the
    # job up. A queue backlog of more than the grace means a job can satisfy a
    # dispatch-age test while its executor has only just started -- so
    # cancelling it would make it eligible on the next sweep and the sweep
    # would free a slot that is still in use, letting another submit exceed
    # AGENT_KV_CONCURRENT_LIMIT while the executor bills on.
    #
    # Time since the cancel is the quantity that actually answers "has a live
    # executor had its chance to notice and finalize?", because noticing is
    # what a cancel triggers. So the floor is `completed_at`.
    #
    # The ceiling stays on `dispatched_at`: it asks whether Redis still holds
    # the slot, and slots are scored by acquisition at submit
    # (`acquire_slot` zadds `now` and trims below `now - SLOT_TTL`).
    # Asking that question of the cancel time was the original bug.
    #
    # Different columns, so the window cannot collapse the way it did when
    # both bounds were `completed_at` with equal constants.
    abandoned_grace = getattr(settings, "AGENT_KV_ABANDONED_SLOT_GRACE_SECONDS", 3600)
    cancelled_floor = now - timedelta(seconds=abandoned_grace)
    slot_ttl_floor = now - timedelta(seconds=SLOT_TTL_SECONDS)
    abandoned_cancelled = AgentKVJob.objects.filter(
        status=JobStatus.CANCELLED,
        dispatched_at__isnull=False,
        completed_at__lt=cancelled_floor,
        dispatched_at__gt=slot_ttl_floor,
        # NEWEST first, the opposite of the other two phases and deliberate.
        # Releasing a slot does not remove its row from this query -- there is
        # no "released" marker -- so oldest-first would re-select the same 500
        # rows every sweep whenever the backlog exceeds the batch limit, and
        # rows arriving behind them would age out of the window never having
        # been looked at.
        #
        # Newest-first inverts which rows lose: the ones skipped are the oldest,
        # i.e. closest to the slot TTL floor, where Redis is about to drop the
        # entry anyway and a release buys almost nothing. Every row is seen
        # while its release still matters, unless more than
        # `_MAINTENANCE_BATCH_LIMIT` become eligible inside one sweep interval
        # -- and the TTL remains the backstop for that.
        #
        # Ordered by the CANCEL time, the column the floor filters on: the
        # rows at risk of ageing out of the window are the ones cancelled
        # longest ago.
    ).order_by("-completed_at")[:_MAINTENANCE_BATCH_LIMIT]

    released = 0
    for job in abandoned_cancelled:
        # No `dispatch_terminal_webhook` here, unlike phases 1 and 2, and that
        # asymmetry is deliberate rather than an omission. This phase does not
        # TERMINALIZE anything -- it only frees a slot on a row that is already
        # CANCELLED, and whose notification `agent_kv_cancelled` sent the
        # moment that cancel won. Sending another would be a duplicate telling
        # the caller nothing new; the one follow-up a cancelled job can still
        # owe is `result_available`, which the callback worker handles.
        #
        # `release` is an idempotent zrem, so re-releasing a slot the callback
        # already freed costs nothing and is not worth a guard.
        AgentKVConcurrencyLimiter.release(str(job.organization_id), str(job.id))
        released += 1
    if released:
        logger.info(
            "agent-kv sweep released %s concurrency slot(s) held by cancelled "
            "jobs whose executor never called back",
            released,
        )

    # These two counts are the only evidence the sweep ran and the only
    # evidence it had to do anything. A sweep that terminalizes a thousand jobs
    # as FAILED used to emit nothing at all -- the module has had no logger
    # since it was written -- so a backlog of stranded jobs looked identical to
    # a quiet, healthy system.
    if swept or timed_out:
        logger.warning(
            "agent-kv sweep terminalized %s never-dispatched and %s stuck job(s); "
            "a non-zero count here means jobs were stranded and their "
            "concurrency slots held",
            swept,
            timed_out,
        )
    else:
        logger.info("agent-kv sweep: nothing to terminalize")
    # `released` is reported, not just logged. Phase 3 counted slot releases
    # into a local, logged it, and then returned only the first two counts --
    # so `SweepView` (which returns this dict verbatim) and the scheduler task
    # (which logs it) could never show that any slot was recovered. That is the
    # same "counted, then discarded before the caller sees it" shape as the
    # round-1 finding about this function's return value, reintroduced by the
    # phase that was added to fix a different half of it.
    #
    # It matters operationally: a cancelled job whose executor never called
    # back holds a slot against the org's cap, and phase 3 is the only thing
    # that frees it. Without this key, "the cap is being hit and the sweep is
    # recovering slots" and "the cap is being hit and nothing is recovering
    # anything" produce identical output.
    if followers_dispatched or rolled_up:
        logger.warning(
            "agent-kv sweep dispatched %s multi-extractor follower(s) and rolled "
            "up %s parent(s) whose trigger was lost",
            followers_dispatched,
            rolled_up,
        )

    # Phase 4 -- the queue. Two halves, both here rather than on the release
    # path, because the release path is best-effort by design: it runs inside
    # finalize's `finally` and must never turn a completed job into an error.
    #
    # `fail_expired` runs BEFORE `promote`, so a tick never promotes a job it
    # is about to fail for having waited too long -- which would dispatch
    # billable work and then terminalize it.
    # Both halves guarded, for the same reason `promote_all_organizations`
    # guards its own per-organisation loop: by this point phases 1-3 have
    # already made durable changes and counted them, and `run_sweep`'s return
    # value is the ONLY place those counts exist -- `SweepView` returns this
    # dict verbatim and the scheduler task logs it. One transient failure here
    # therefore discarded the record of every slot phase 3 had just recovered
    # and every job phases 1-2 had terminalized, which is the "counted, then
    # lost before the caller sees it" shape this function has already been
    # fixed for twice.
    #
    # Each half is independently useful, so they are guarded separately rather
    # than together: a failing `fail_expired` must not cost the tick its
    # promotions, and the sweep is a backstop that runs again next tick.
    try:
        queue_expired = queueing.fail_expired_queued_jobs()
    except Exception:
        logger.exception(
            "agent-kv sweep: the queue-expiry phase failed; the counts below "
            "are from the phases that did run, and the next tick retries this"
        )
        queue_expired = 0
    try:
        promoted = queueing.promote_all_organizations()
    except Exception:
        logger.exception(
            "agent-kv sweep: the promotion phase failed; queued jobs stay "
            "queued and the next tick retries this"
        )
        promoted = 0
    if queue_expired:
        logger.warning(
            "agent-kv sweep failed %s queued job(s) past "
            "AGENT_KV_MAX_QUEUE_WAIT_SECONDS; the organisation's ceiling is "
            "too low for its submit rate, or jobs are not completing",
            queue_expired,
        )
    if promoted:
        # INFO, not warning: the sweep promoting is normal when a release-path
        # promote was missed, and only becomes interesting in volume.
        logger.info("agent-kv sweep promoted %s queued job(s)", promoted)

    # Phase 5 -- usage reports that were lost. The request that wins a billable
    # job's terminal step queues one report task; if that enqueue failed, or
    # every worker attempt failed (the deployment's billing provider down for
    # hours), the row stays unreported. Queue it again. Each `queue_report` is
    # its own transaction (the sweep view is not atomic), and the worker skips
    # the unreported rows' own retry chain for `from_sweep` tasks: this sweep
    # is their retry. Guarded like the phases above: a failure here must not
    # cost the tick the counts it already has.
    try:
        usage_requeued = _requeue_lost_usage_reports(now)
    except Exception:
        logger.exception(
            "agent-kv sweep: the usage-report phase failed; unreported rows "
            "stay unreported and the next tick retries this"
        )
        usage_requeued = 0
    if usage_requeued:
        logger.warning(
            "agent-kv sweep re-queued %s usage report(s) that were lost",
            usage_requeued,
        )
    return {
        "swept": swept,
        "timed_out": timed_out,
        "released": released,
        "promoted": promoted,
        "queue_expired": queue_expired,
        "followers_dispatched": followers_dispatched,
        "rolled_up": rolled_up,
        "usage_requeued": usage_requeued,
    }


def _requeue_lost_usage_reports(now) -> int:
    """Queue the report of each finished, billable, still-unreported job.

    Rows completed longer ago than ``AGENT_KV_USAGE_REPORT_GRACE_SECONDS`` (the
    normal path has had its chance) and not older than
    ``AGENT_KV_USAGE_REPORT_MAX_AGE_DAYS``, oldest first, capped at
    ``_MAINTENANCE_BATCH_LIMIT``. Without a usage reporter nothing is queued and
    no query is made. Returns how many reports were queued.
    """
    if usage_reporting.reporter() is None:
        return 0
    rows = AgentKVJob.objects.filter(
        usage_reporting.UNREPORTED,
        completed_at__lt=now
        - timedelta(seconds=settings.AGENT_KV_USAGE_REPORT_GRACE_SECONDS),
        completed_at__gte=now
        - timedelta(days=settings.AGENT_KV_USAGE_REPORT_MAX_AGE_DAYS),
    ).order_by("completed_at")[:_MAINTENANCE_BATCH_LIMIT]
    queued = 0
    for job in rows:
        if usage_reporting.queue_report(job.id, job.organization_id, from_sweep=True):
            queued += 1
    return queued


def run_ttl_cleanup() -> dict:
    """Delete staged files for expired jobs and blank their refs (spec §5.4).

    The job row itself is retained (audit trail) -- only the object-store
    paths are dropped, once nothing can read them any more (the status/
    result endpoints already 404 past ``expires_at`` -- Task 9). Blanking a ref
    after its file is deleted is what makes a repeat call a no-op: the filters
    below only match rows still carrying a non-blank ref or not yet marked
    ``files_purged``, so a job already cleaned drops out of the candidate set
    on the next pass.

    Platform-wide by design, same as :func:`run_sweep`.

    **Every row this touches is stamped ``files_purged``**, before its deletes
    are attempted and whether or not they succeed. The sweep is a purge, so it
    is one of the two paths that owe that marker -- the other being
    ``JobStatusView.delete`` -- and
    ``AgentKVJob.attach_result_to_cancelled`` refuses to graft a late result
    onto a row carrying it. See ``AgentKVJob.mark_files_purged``.

    **Two queries, not one ordering.** Retaining a ref whose delete failed is
    what makes a retry possible at all, but it also means failed rows compete
    with new expirations for a capped batch, and either side can starve the
    other. Both directions were observed in review:

    - Oldest-expiry-first alone: 500 permanently-failing rows refill every
      batch and nothing newer is ever reached.
    - ``cleanup_failed_at NULLS FIRST`` (the first attempt at a fix): the
      mirror image -- 500 fresh expirations per tick fill every batch and the
      failures are never retried, so their files sit in storage indefinitely.

    One ordering cannot express "neither side starves the other", so the batch
    is split instead: retries get up to ``_TTL_RETRY_RESERVE`` slots, fresh
    rows get whatever is left. Each side is capped, so each side is guaranteed
    capacity whenever it has work.

    The split also buys a cheaper plan. Each query now sorts by ONE column
    ascending with a plain equality/IS NULL predicate on the index's leading
    column, so the ``(cleanup_failed_at, expires_at)`` index serves both
    directly. ``NULLS FIRST`` could not use it at all -- a btree index is
    ``NULLS LAST`` by default -- so Postgres had to sort every matching expired
    row before applying the limit, which grows with the backlog.
    """
    now = timezone.now()
    # TERMINAL only. Without this, a job still RUNNING past `expires_at` had
    # its staged input deleted out from under the executor -- the TTL is a
    # retention policy for finished work, not a kill switch for running work.
    # Reachable whenever a job is stuck non-terminal for longer than
    # AGENT_KV_RESULT_TTL_DAYS, which is precisely what the sweep's phase 2
    # exists to catch; the sweep terminalizes those first, and then this
    # cleans them.
    expired = (
        AgentKVJob.objects.filter(expires_at__lt=now)
        .filter(status__in=list(AgentKVJob.TERMINAL))
        # `files_purged=False` as well: a failed job can have both refs blank
        # already (no result, input dropped at finalize) and still hold its
        # execution log, which `mark_files_purged` below deletes.
        .filter(Q(input_ref__gt="") | Q(result_ref__gt="") | Q(files_purged=False))
    )

    # Retries first, capped at the reserve so they cannot crowd out fresh work.
    # Oldest failure first, so failures rotate rather than one row absorbing
    # every retry.
    retries = list(
        expired.filter(cleanup_failed_at__isnull=False).order_by("cleanup_failed_at")[
            :_TTL_RETRY_RESERVE
        ]
    )
    # Fresh rows take the remaining capacity -- the full batch when there is
    # nothing to retry, which is the normal case.
    fresh = list(
        expired.filter(cleanup_failed_at__isnull=True).order_by("expires_at")[
            : _MAINTENANCE_BATCH_LIMIT - len(retries)
        ]
    )

    cleaned = 0
    retained = 0
    for job in retries + fresh:
        # Blank only the refs whose files are CONFIRMED gone. Targeted
        # single-row update (not a queryset-wide `.update()`) for the same
        # reason it always was: one job's refs must never be blanked off the
        # back of another job's delete.
        #
        # A ref left set is the retry handle -- this loop used to blank both
        # unconditionally, so a transient object-store failure orphaned the file
        # permanently (the candidate filters above only match rows that still
        # carry a non-blank ref, so a blanked row can never be reconsidered).
        #
        # `mark_files_purged` first, for the same two reasons `JobStatusView.
        # delete` calls it: it records the purge UNCONDITIONALLY (a failed
        # delete below must not leave the marker False -- it says the files are
        # being destroyed, not that they are gone), and it returns the row read
        # under a lock so the deletes act on the refs that exist NOW.
        #
        # The lock is what stops `AgentKVJob.attach_result_to_cancelled`
        # interleaving between this read and the blanking update below. Without
        # it, an attach landing in that window sets a `result_ref` this pass has
        # already read as blank, the blanking write then clears it without the
        # file ever having been deleted, and the candidate filters above
        # (`input_ref > "" OR result_ref > ""`) can never select the row again:
        # extracted customer data left in the bucket past its retention window,
        # with nothing pointing at it. See that method's docstring.
        row = AgentKVJob.mark_files_purged(job.id, job.organization_id) or job
        cleared = delete_job_files(row)
        fields: dict = dict.fromkeys(cleared, "")
        if len(cleared) == 2:
            cleaned += 1
            # Fully cleaned rows drop out of the candidate filter anyway (both
            # refs blank), so this only matters for a row that failed before and
            # succeeded now -- it must not keep a stale failure marker, or it
            # would consume a reserve slot it no longer needs.
            fields["cleanup_failed_at"] = None
        else:
            retained += 1
            # Stamped on every failed attempt, not just the first: this is what
            # moves the row into the retry lane, and refreshing it rotates the
            # retry order among failures instead of letting the earliest-stamped
            # row be retried forever.
            fields["cleanup_failed_at"] = timezone.now()
        AgentKVJob.objects.filter(id=job.id).update(**fields)
    # `retained` is reported, not just logged: these rows keep their refs and
    # are retried from the reserve lane on a later tick. A `retained` that
    # stays high across ticks is the signal that something is wrong with the
    # object store rather than with one job -- the split stops either side
    # blocking the other, it does not make a persistent fault harmless.
    # `retained` is the count this pass could NOT clean -- a file delete that
    # failed keeps its ref so the next pass retries it. A `retained` that never
    # falls is a stuck object, and stays invisible without this.
    if retained:
        logger.warning(
            "agent-kv TTL cleanup removed %s job(s) and RETAINED %s whose files "
            "could not be deleted; those refs are kept for the next pass",
            cleaned,
            retained,
        )
    elif cleaned:
        logger.info("agent-kv TTL cleanup removed %s expired job(s)", cleaned)
    # The OCR document-cache tier, swept HERE so both invocation paths get it
    # with no new wiring -- this module's contract is one implementation shared
    # by the CronJob command and the internal endpoint, and a second entrypoint
    # would have been a second thing to schedule and a second thing to forget.
    #
    # It is last and cannot affect the counts above: the cache sweep swallows
    # every storage failure, so a cache that cannot be listed still leaves the
    # job cleanup reported exactly as it happened.
    cache_deleted, cache_failed = sweep_document_cache(
        settings.AGENT_KV_CACHE_TTL_DAYS, _CACHE_SWEEP_LIMIT
    )
    return {
        "cleaned": cleaned,
        "retained": retained,
        "cache_deleted": cache_deleted,
        "cache_failed": cache_failed,
    }
