"""Multi-extractor jobs: one caller-visible PARENT, one CHILD job per extractor.

A submit naming more than one extractor (`kv` and `table` today) is accepted as
a parent row plus one child row per extractor. The design rule is that **a child
is an ordinary single-extractor job**: its own id, staged input, executor run,
stage reports, execution log, finalize, result file, concurrency slot and TTL,
all through the code that already runs a single-extractor job.

What makes a child a child is only that:

* the caller never addresses it -- every public lookup filters
  ``parent__isnull=True``, so a child id is a 404 on the public API;
* it owns no webhook and no review push (``webhook_url`` and
  ``hitl_queue_name`` are blank on the row);
* a follower is told when its leader finished OCR, so that it does not report
  the document's pages again (``_ocr_done_by_sibling``); and
* its terminal transition is reported here (``on_child_terminal``), so the
  parent can roll up.

The parent runs nothing. It carries what describes the REQUEST -- webhook,
review queue and rules, `custom_data`, tags, page count -- and its status is
derived from its children by ``roll_up``, which terminalizes it through the
same guarded ``mark_terminal`` every other terminal transition uses, once
every child is terminal:

* every child COMPLETED -> COMPLETED;
* anything else -> FAILED, naming each extractor that did not complete. The
  results of the children that DID complete are still served, under
  ``extraction_salvaged``, the same additive shape a single-extractor failure
  with a salvaged extraction already has.

**OCR is run once.** The extractors read the same document, so only the OCR
LEADER (the first of ``OCR_LEADER_ORDER`` in the job) is dispatched at submit.
The others -- followers -- are dispatched when the leader reports
``document_processing`` done, or when it terminalizes without doing so, and
find the document in the org-scoped OCR cache the leader wrote. Every submit
naming several extractors must therefore name one `x2text` adapter for all of
them (`SubmitSerializer.validate`): the cache key includes the adapter's
settings, so two adapters would OCR twice whatever the ordering did.

A follower's dispatch happens in a request other than the submit, so what it
needs is stored on its row (``dispatch_spec``), and the dispatch is CLAIMED
first -- an UPDATE setting ``task_id`` on a still-unclaimed PENDING row -- so
two triggers racing (a stage report and the sweep, say) cannot both enqueue it
and bill the extraction twice.

**Concurrency.** Each child takes its own slot, because each is an executor
run: a two-extractor job counts twice against ``AGENT_KV_CONCURRENT_LIMIT``.
That is also what lets every existing release path (finalize's ``finally``,
the sweep, cancel-before-dispatch) work for children unchanged. The parent
holds none.
"""

import logging
import uuid
from collections.abc import Iterable
from typing import NamedTuple

from django.conf import settings
from django.db.models import Exists, OuterRef, Q, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from agent_kv.constants import (
    MULTI_EXTRACTOR_NAME,
    OCR_LEADER_ORDER,
    OCR_STAGE_NAME,
    STAGE_NAMES_BY_EXTRACTOR,
    V1_EXTRACTOR_NAME,
)
from agent_kv.dispatch import dispatch_job, dispatch_terminal_webhook
from agent_kv.hitl import push_completed_job
from agent_kv.models import AgentKVJob, JobStatus
from agent_kv.platform_models import echo_adapters
from agent_kv.rate_limiter import AgentKVConcurrencyLimiter
from agent_kv.storage import (
    delete_input,
    delete_job_files,
    read_result,
    take_review_text,
    write_review_text,
)

logger = logging.getLogger(__name__)

#: Shown for a child whose dispatch could not be enqueued. Same words the
#: single-extractor submit uses, because the claim is the same: the run never
#: started, so nothing was spent on it.
DISPATCH_FAILED_ERROR = "Job could not be dispatched; nothing was billed."

#: The usage figures that sum across extractors. `agents` is deliberately not
#: among them: it is a per-extractor breakdown, and `by_extractor` already
#: carries each child's own.
_SUMMED_USAGE_KEYS = ("pages", "input_tokens", "output_tokens", "total_cost")

OCR_DONE = Q(**{f"stages__{OCR_STAGE_NAME}__status": "done"})


def leader_of(names: Iterable[str]) -> str:
    """The extractor that runs the shared OCR pass for a job naming ``names``."""
    names = list(names)
    for name in OCR_LEADER_ORDER:
        if name in names:
            return name
    return names[0]


def children_of(parent) -> list:
    """The parent's children, in a stable order (by extractor name)."""
    return list(AgentKVJob.objects.filter(parent_id=parent.id).order_by("extractor"))


# --------------------------------------------------------------------------
# Dispatch
# --------------------------------------------------------------------------


def _ocr_done_by_sibling(child) -> bool:
    """Whether another extractor of this job finished the shared OCR.

    COMPLETED counts too: a completed leader ran OCR even if its stage report
    was lost. A leader that failed before finishing OCR does not, so the
    follower then reports its own pages.
    """
    return (
        AgentKVJob.objects.filter(parent_id=child.parent_id)
        .filter(Q(status=JobStatus.COMPLETED) | OCR_DONE)
        .exists()
    )


def dispatch_child(child, *, parent, slot_held: bool = False) -> bool:
    """Claim and dispatch one child. True only when THIS call enqueued it.

    The claim is what makes this safe to call from more than one place: an
    UPDATE that writes a fresh ``task_id`` onto the row only while it is still
    PENDING with none. Whoever's UPDATE matches owns the dispatch; everyone
    else gets False and does nothing.

    The concurrency slot is acquired HERE rather than at submit, so a follower
    holds none while it waits for its leader's OCR. A refusal leaves the child
    in the waiting shape for the next release or sweep tick.

    ``slot_held`` says the caller already holds this child's slot -- the submit
    path takes the LEADER's before it stages anything, so that a saturated
    organisation is refused before any work is done. Passed explicitly rather
    than relying on a second acquisition being idempotent.

    A dispatch that fails terminalizes the child as FAILED and releases its
    slot, exactly as a failed single-extractor submit does. It does NOT roll
    the parent up -- the caller decides that, because at submit a failed
    leader fails the whole job while a failed follower is just one extractor
    that did not run.
    """
    # EXPIRY FIRST -- before the master stop below, and before the claim. A
    # follower holds no slot while it waits for its leader, so a capacity
    # shortage or a pause can carry it past `expires_at`, and `JobResultView`
    # refuses a result past that window: dispatching one spends an extraction
    # and bills for it with nowhere for the caller to read it.
    #
    # Ahead of the stop because the retention promise is not the operator's to
    # suspend -- the rule `fail_expired_queued_jobs`'s TTL arm already follows.
    # A follower frozen by the stop never reaches the slot refusal that stamps
    # `queued_at`, and that column is what `WAITING_FOLLOWER` selects on while
    # `QUEUED` wants a `dispatch_payload` no child carries. Check the stop
    # first and nothing in the system can reclaim the document: both sweep
    # arms miss the row and `run_ttl_cleanup` skips anything not terminal.
    #
    # FAILED here rather than left for the sweep, for that same `queued_at`
    # reason. `require` carries the whole predicate into the UPDATE, so a child
    # a concurrent caller has already claimed is never failed out from under
    # it; the in-memory read is only a filter that keeps this off the common
    # path.
    if child.expires_at is not None and child.expires_at < timezone.now():
        from agent_kv.queueing import QUEUE_EXPIRED_ERROR

        if AgentKVJob.mark_terminal(
            child.id,
            child.organization_id,
            JobStatus.FAILED,
            error=QUEUE_EXPIRED_ERROR,
            require={
                "status": JobStatus.PENDING,
                "task_id__isnull": True,
                "expires_at__lt": timezone.now(),
            },
        ):
            logger.info(
                "agent-kv: child %s of job %s outlived its result window before "
                "a slot; failed rather than dispatched",
                child.id,
                parent.id,
            )
        return False

    # The master stop, BEFORE the claim. `sample.env` calls
    # `AGENT_KV_EXTRACTION_ENABLED` "the lever to reach for" and promises
    # nothing further is dispatched or billed; this is the enforcement site
    # that catches a multi-extractor job already in flight when it comes down,
    # which submit validation and the queue promoter cannot see.
    #
    # Left waiting, not failed, and unclaimed so nothing has to be rolled
    # back: the stop is reversible by design, and the queue promoter freezes
    # its rows the same way so they resume when it is turned back on.
    if not settings.AGENT_KV_EXTRACTION_ENABLED:
        logger.info(
            "agent-kv: AGENT_KV_EXTRACTION_ENABLED is off; child %s of job %s "
            "left waiting rather than dispatched",
            child.id,
            parent.id,
        )
        return False

    claim = uuid.uuid4()
    claimed = AgentKVJob.objects.filter(
        id=child.id, status=JobStatus.PENDING, task_id__isnull=True
    ).update(task_id=claim)
    if not claimed:
        return False

    # The slot is taken HERE, not at submit. A follower does nothing until its
    # leader's OCR pass finishes, so acquiring at submit held a slot idle for
    # that whole pass and made an N-document M-extractor submit ask for N*M
    # slots in one go. Only leaders are slotted at submit now.
    #
    # AFTER the claim, deliberately: the claim is what makes this exclusive, so
    # acquiring first would let every concurrent caller take a slot and all but
    # one then hand it straight back.
    if (
        not slot_held
        and not AgentKVConcurrencyLimiter.acquire_slot(
            str(child.organization_id), str(child.id)
        ).acquired
    ):
        # The claim MUST be undone, or this row stops matching the waiting
        # shape (`task_id IS NULL`) that `_release_followers` and
        # `sweep_waiting_followers` select on, and nothing would ever retry it.
        # Guarded on our own claim so a concurrent winner's id is never
        # cleared.
        # `queued_at` is stamped HERE, on the first refusal: this is the
        # instant the follower started waiting for a slot rather than for its
        # leader, and it is the clock `fail_expired_queued_jobs` charges the
        # wait budget against. `Coalesce` keeps the FIRST refusal's stamp --
        # every release and sweep tick retries a starved follower, and
        # overwriting it each time would reset the budget and make the bound
        # unreachable, which is the starvation this column exists to bound.
        AgentKVJob.objects.filter(id=child.id, task_id=claim).update(
            task_id=None,
            queued_at=Coalesce("queued_at", Value(timezone.now())),
        )
        logger.info(
            "agent-kv: child %s of job %s has no concurrency slot yet; left "
            "waiting for the next release or sweep tick",
            child.id,
            parent.id,
        )
        return False

    spec = child.dispatch_spec or {}
    try:
        enqueued = dispatch_job(
            child,
            extractor=child.extractor,
            schema=spec.get("schema"),
            options=spec.get("options") or {},
            adapters=child.adapters or {},
            custom_data=child.custom_data,
            task_id=claim,
            # The parent owns the review push, and only `kv` returns the OCR
            # text it needs; asking every child is harmless, since an
            # executor that does not produce it ignores the param.
            #
            # `routes_to_review` rather than `bool(parent.hitl_queue_name)`:
            # `hitl_packet_id` is the fourth review source and the highest-
            # precedence one, so a parent routed by packet alone names no
            # queue, and reading the queue name alone withheld the OCR text
            # from exactly those reviews.
            include_review_text=parent.routes_to_review,
            pages_counted_by_leader=_ocr_done_by_sibling(child),
        )
    except Exception:
        logger.exception(
            "agent-kv: dispatch of %s child %s of job %s failed",
            child.extractor,
            child.id,
            parent.id,
        )
        if AgentKVJob.mark_terminal(
            child.id,
            child.organization_id,
            JobStatus.FAILED,
            error=DISPATCH_FAILED_ERROR,
        ):
            AgentKVConcurrencyLimiter.release(str(child.organization_id), str(child.id))
            if not slot_held:
                _promote_after_release(child.organization_id)
        return False

    if not enqueued:
        # The child was terminalized between the claim and the enqueue, so
        # nothing ran. THIS call acquired the slot a few lines above, so this
        # call releases it: the cancel that terminalized the row ran before
        # that acquisition and had nothing to release.
        #
        # Returning False is what the docstring above already promises, and it
        # keeps a child that never ran out of `release_followers`' count and
        # out of the parent's DISPATCHED transition below.
        AgentKVConcurrencyLimiter.release(str(child.organization_id), str(child.id))
        if not slot_held:
            _promote_after_release(child.organization_id)
        return False

    # The parent is DISPATCHED from its first child's dispatch on. Guarded on
    # PENDING so a parent that has already moved on -- RUNNING, or terminal --
    # is left as the winning writer left it.
    now = timezone.now()
    AgentKVJob.objects.filter(id=parent.id, status=JobStatus.PENDING).update(
        status=JobStatus.DISPATCHED, dispatched_at=now
    )
    return True


class RolledUp(NamedTuple):
    parent: AgentKVJob
    webhook_enqueued: bool


def release_followers(parent_id, org_id) -> int:
    """Dispatch every child of ``parent_id`` that is still waiting. Returns how many.

    Called when the OCR leader has finished OCR or has finished outright, from
    the stage report, the finalize, and the sweep (which is the backstop for a
    trigger that was lost).

    Ends with a roll-up, because a follower whose dispatch failed is terminal
    now and may have been the last child the parent was waiting on.
    """
    return _release_followers(parent_id, org_id)[0]


def _release_followers(parent_id, org_id) -> tuple[int, RolledUp | None]:
    parent = (
        AgentKVJob.objects.filter(id=parent_id, organization_id=org_id)
        .exclude(status__in=list(AgentKVJob.TERMINAL))
        .first()
    )
    if parent is None:
        return 0, None
    waiting = AgentKVJob.objects.filter(
        parent_id=parent.id, status=JobStatus.PENDING, task_id__isnull=True
    )
    released = sum(1 for child in waiting if dispatch_child(child, parent=parent))
    return released, _roll_up(parent.id, org_id)


def on_child_stage(child, stage: str, status: str) -> None:
    """A child reported progress: promote the parent, and release on OCR done."""
    AgentKVJob.objects.filter(
        id=child.parent_id,
        status__in=[JobStatus.PENDING, JobStatus.DISPATCHED],
    ).update(status=JobStatus.RUNNING)
    if stage == OCR_STAGE_NAME and status == "done":
        release_followers(child.parent_id, child.organization_id)


def on_child_terminal(child) -> RolledUp | None:
    """A child reached a terminal state. Release followers, then roll up.

    Followers are released whatever the child's outcome. A leader that failed
    after OCR left the document in the cache, and one that failed before it
    leaves the followers to OCR for themselves -- either way they can still
    produce their own results, which the parent serves.

    Returns the parent when this call terminalized it, so a finalize can send
    the parent's webhook itself if queuing it failed.
    """
    if child.parent_id is None:
        return None
    return _release_followers(child.parent_id, child.organization_id)[1]


def park_review_text(child, text: str | None) -> None:
    """Keep `kv`'s OCR text for its parent's review push, if it will have one.

    Not `table`'s: for a spreadsheet its text has no line numbers, and `kv`'s
    citations point at them.
    """
    if not text or child.parent_id is None or child.extractor != V1_EXTRACTOR_NAME:
        return
    # BOTH review columns, or `routes_to_review` reads a deferred field: a
    # packet-routed parent dropped the text its leader had just fetched.
    parent = (
        AgentKVJob.objects.filter(id=child.parent_id)
        .only("hitl_queue_name", "hitl_packet_id")
        .first()
    )
    if parent is None or not parent.routes_to_review:
        return
    try:
        write_review_text(str(child.organization_id), str(child.parent_id), text)
    except Exception:
        logger.warning(
            "agent-kv: could not park the OCR text of job %s for its review "
            "record; it will open without Raw View",
            child.parent_id,
            exc_info=True,
        )


# --------------------------------------------------------------------------
# Roll-up
# --------------------------------------------------------------------------


def _outcome(children) -> tuple[str, str]:
    if all(c.status == JobStatus.COMPLETED for c in children):
        return JobStatus.COMPLETED, ""
    errors = [
        f"{c.extractor}: {c.error or c.status.lower()}"
        for c in children
        if c.status != JobStatus.COMPLETED
    ]
    return JobStatus.FAILED, "; ".join(errors)


def summed_usage(children) -> dict | None:
    """The job's total across its children, or None when none reported any.

    Pages are summed too. A follower that reads the leader's OCR from the
    cache reports 0 (``_ocr_done_by_sibling``), so the document counts once. A
    leader that failed or was cancelled after OCR reports no usage at all; the
    document's own page count then stands in for it.
    """
    usages = [c.usage_summary for c in children if isinstance(c.usage_summary, dict)]
    if not usages:
        return None
    total: dict = {}
    for key in _SUMMED_USAGE_KEYS:
        values = [u[key] for u in usages if isinstance(u.get(key), (int, float))]
        if values:
            total[key] = sum(values)
    if total.get("pages") == 0 and children[0].pages_total:
        total["pages"] = children[0].pages_total
    return total


def _results(children, *, strict: bool = False) -> dict:
    """``{extractor: result}`` for every child that carries a readable result.

    ``strict`` re-raises a read failure instead of leaving that extractor
    out. A completed job uses it: its body claims every extractor's result,
    so it must not be served, or pushed for review, with one missing.
    """
    out: dict = {}
    for child in children:
        if not child.result_ref or child.files_purged:
            continue
        try:
            out[child.extractor] = read_result(child.result_ref)
        except Exception:
            if strict:
                raise
            logger.warning(
                "agent-kv: could not read the %s result of job %s",
                child.extractor,
                child.parent_id,
                exc_info=True,
            )
    return out


def roll_up(parent_id, org_id) -> bool:
    """Terminalize the parent once every child is terminal. True if THIS call did."""
    return _roll_up(parent_id, org_id) is not None


def _roll_up(parent_id, org_id) -> RolledUp | None:
    """Terminalize the parent once every child is terminal, if THIS call can.

    Safe to call any number of times from anywhere: a parent with a
    non-terminal child is left alone, and ``mark_terminal``'s guard lets
    exactly one caller win when several children finish at once. The winner
    does everything the single-extractor finalize does for a job it
    terminalized -- review push, terminal webhook, staged-input delete -- and
    only the winner does.

    The race between two children finishing together is closed by ordering,
    not by a lock: each child's terminal UPDATE is committed before its
    finalize calls this, so whichever of the two reads second sees both
    terminal. Under ``ATOMIC_REQUESTS`` that would not hold, and the sweep's
    reconcile phase (``maintenance.run_sweep``) is the backstop for it.
    """
    parent = (
        AgentKVJob.objects.select_related("organization")
        .filter(id=parent_id, organization_id=org_id)
        .first()
    )
    if parent is None or parent.status in AgentKVJob.TERMINAL:
        return None
    children = children_of(parent)
    if not children or any(c.status not in AgentKVJob.TERMINAL for c in children):
        return None

    status, error = _outcome(children)
    total = summed_usage(children)
    if not AgentKVJob.mark_terminal(
        parent.id, org_id, status, error=error, usage_summary=total
    ):
        return None
    parent.status = status
    parent.error = error
    parent.usage_summary = total

    # Each step below is isolated: the parent is terminal and every child's
    # result is stored, so a failure in one notification must not cost the
    # others.
    try:
        if parent.routes_to_review:
            # Taken whatever the outcome, so a failed job leaves no parked text.
            review_text = take_review_text(str(org_id), str(parent.id))
            if status == JobStatus.COMPLETED:
                results = _results(children, strict=True)
                push_completed_job(
                    parent,
                    results,
                    review_text=review_text,
                    # `conditions` address `kv`'s per-key audit entries, which
                    # is the only result they can match.
                    rules_result=results.get(V1_EXTRACTOR_NAME),
                    extractor_label=",".join(c.extractor for c in children),
                )
    except Exception:
        logger.exception("agent-kv: review push for job %s raised", parent.id)
    webhook_enqueued = False
    try:
        webhook_enqueued = dispatch_terminal_webhook(parent, status.lower())
    except Exception:
        logger.exception("agent-kv: terminal webhook for job %s raised", parent.id)
    try:
        if delete_input(parent):
            AgentKVJob.objects.filter(id=parent.id).update(input_ref="")
    except Exception:
        logger.exception("agent-kv: staged-input delete for job %s raised", parent.id)
    return RolledUp(parent, webhook_enqueued)


def stale_parents():
    """Non-terminal parents whose children are all terminal: missed roll-ups."""
    live_child = AgentKVJob.objects.filter(parent_id=OuterRef("pk")).exclude(
        status__in=list(AgentKVJob.TERMINAL)
    )
    any_child = AgentKVJob.objects.filter(parent_id=OuterRef("pk"))
    return (
        AgentKVJob.objects.filter(extractor=MULTI_EXTRACTOR_NAME)
        .exclude(status__in=list(AgentKVJob.TERMINAL))
        .filter(Exists(any_child))
        .filter(~Exists(live_child))
    )


def waiting_followers():
    """Undispatched children whose leader has finished OCR or finished outright."""
    progressed_sibling = AgentKVJob.objects.filter(
        parent_id=OuterRef("parent_id")
    ).filter(Q(status__in=list(AgentKVJob.TERMINAL)) | OCR_DONE)
    return (
        AgentKVJob.objects.filter(
            parent__isnull=False, status=JobStatus.PENDING, task_id__isnull=True
        )
        .exclude(parent__status__in=list(AgentKVJob.TERMINAL))
        .filter(Exists(progressed_sibling))
    )


def _promote_after_release(organization_id) -> None:
    """Hand a freed slot on, the way every other release site does.

    `execution_views` states the rule: promotion is driven only by releases
    and the sweep, and the sweep is not scheduled in this repo -- so on a
    self-hosted install a release that does not promote leaves the slot idle
    permanently. These two releases are on child-dispatch failure paths,
    where the capacity freed is exactly as real as a finalize's.

    Only when THIS call took the slot (`slot_held` false). A caller that
    handed its own slot down owns the hand-on too, and must be left to make
    it: `_accept_multi` passes `slot_held=True` for the leader and, on a
    dispatch failure, fails every child and the parent before promoting once.
    Promoting from inside the refusal instead offered the slot to a follower
    of the very job being failed -- which hits the same fault the leader just
    hit, and burns a dispatch attempt to learn it.

    Imported inside the function because `queueing.promote_after_release`
    calls back into this module to offer the slot to a waiting follower
    first, so a top-level import in both directions is a cycle.
    """
    from agent_kv import queueing

    # Never to a follower: that branch calls back into `dispatch_child`, so
    # offering from inside a dispatch failure re-enters this function. The
    # docstring above gives the second reason.
    queueing.promote_after_release(organization_id, offer_to_followers=False)


def release_followers_for_organization(organization_id, limit: int = 1) -> int:
    """Dispatch this organisation's waiting followers after a slot was freed.

    The release path had no way to reach a follower at all. `promote_after_
    release` drains `QUEUED`, a predicate that deliberately excludes children
    (they carry `dispatch_spec`, never `dispatch_payload`), so the only thing
    that ever retried a refused follower was sweep phase 0 -- which runs
    FIRST in `run_sweep`, before any phase frees a slot. A follower refused
    once therefore waited for a whole tick at best, and at a ceiling of 1 was
    never dispatched at all.

    `limit` bounds PARENTS, not children: `release_followers` offers every
    waiting child of a parent a slot, and `dispatch_child` refuses the ones
    there is no capacity for, so this cannot over-commit the ceiling.
    """
    ready = (
        waiting_followers()
        .filter(organization_id=organization_id)
        .values_list("parent_id", "organization_id")
        .distinct()[:limit]
    )
    return sum(release_followers(parent_id, org_id) for parent_id, org_id in ready)


def sweep_waiting_followers(limit: int) -> int:
    """Sweep phase 0: dispatch followers whose release trigger was lost."""
    ready = (
        waiting_followers().values_list("parent_id", "organization_id").distinct()[:limit]
    )
    return sum(release_followers(parent_id, org_id) for parent_id, org_id in ready)


def sweep_stale_parents(limit: int) -> int:
    """Sweep reconcile phase: roll up parents whose roll-up was lost."""
    rolled = 0
    for parent in stale_parents().order_by("created_at")[:limit]:
        if roll_up(parent.id, parent.organization_id):
            rolled += 1
    return rolled


# --------------------------------------------------------------------------
# Cancel and purge
# --------------------------------------------------------------------------


def _never_dispatched(job_id) -> bool:
    """No executor can exist for this child: see ``execution_views._never_dispatched``."""
    return not (
        AgentKVJob.objects.filter(id=job_id)
        .exclude(dispatched_at__isnull=True, stage="")
        .exists()
    )


def cancel_children(parent) -> int:
    """Cancel every non-terminal child of a parent that was just cancelled.

    Per child, exactly what cancelling a single-extractor job does: the
    guarded terminal write, and a slot release only for a child no executor
    can be running. A follower that was never dispatched is the common case
    here, and its slot would otherwise be held until the sweep.

    No child webhook: children have none. The parent's cancel sent the one.
    """
    cancelled = 0
    for child in AgentKVJob.objects.filter(parent_id=parent.id).exclude(
        status__in=list(AgentKVJob.TERMINAL)
    ):
        if AgentKVJob.mark_terminal(child.id, child.organization_id, JobStatus.CANCELLED):
            cancelled += 1
            if _never_dispatched(child.id):
                AgentKVConcurrencyLimiter.release(
                    str(child.organization_id), str(child.id)
                )
    return cancelled


def purge_children(parent) -> None:
    """Destroy every child's files, with the same guarantees a DELETE gives one job.

    ``mark_files_purged`` first and unconditionally (it records intent and
    re-reads the row under lock), then delete, then blank only the refs whose
    files are confirmed gone so TTL cleanup can retry the rest.
    """
    for child in AgentKVJob.objects.filter(parent_id=parent.id):
        purged = AgentKVJob.mark_files_purged(child.id, child.organization_id) or child
        cleared = delete_job_files(purged)
        if cleared:
            AgentKVJob.objects.filter(id=child.id).update(**dict.fromkeys(cleared, ""))


# --------------------------------------------------------------------------
# What the public API returns for a parent
# --------------------------------------------------------------------------


def status_extractors(children) -> dict:
    """The status document's ``extractors`` block for a parent.

    The single-extractor block plus three keys a multi-extractor caller needs
    and a single-extractor one already has at the top level: the extractor's
    own ``status``, its ``adapters``, and its ``error`` when it failed.
    """
    block: dict = {}
    for child in children:
        stages_json = child.stages or {}
        names = STAGE_NAMES_BY_EXTRACTOR.get(child.extractor, [])
        entry = {
            "status": child.status.lower(),
            "stage": child.stage,
            "stages": [
                {"name": name, **stages_json[name]}
                for name in names
                if name in stages_json
            ],
            "adapters": echo_adapters(
                child.adapters or {}, settings.AGENT_KV_PLATFORM_MODEL_LABELS
            ),
        }
        if child.status == JobStatus.FAILED and child.error:
            entry["error"] = child.error
        block[child.extractor] = entry
    return block


def result_gone(parent, children) -> bool:
    """Whether a terminal parent has nothing left to serve (``JobResultView``'s 404)."""
    if parent.status != JobStatus.COMPLETED:
        return False
    return any(not c.result_ref or c.files_purged for c in children)


def terminal_payload(parent) -> dict:
    """The result body for a terminal parent.

    Same top-level contract as a single-extractor job -- ``success`` and
    ``status`` always present, results keyed by extractor, ``usage_summary``
    with ``total`` and ``by_extractor`` -- so a client that handles one shape
    handles both. What a multi-extractor job adds:

    * a FAILED body carries ``extractor_errors``, naming which extractor did
      not complete and why, and still carries the results of those that did,
      under ``extraction_salvaged: true`` (the single-extractor salvage
      marker, for the same reason: they were run and billed);
    * a CANCELLED body serves whatever results finished before the cancel,
      with ``success`` true only when every extractor's did.
    """
    children = children_of(parent)
    results = _results(children, strict=parent.status == JobStatus.COMPLETED)
    by_extractor = {
        c.extractor: c.usage_summary
        for c in children
        if c.extractor in results and isinstance(c.usage_summary, dict)
    }

    if parent.status == JobStatus.COMPLETED:
        return {
            "success": True,
            "status": JobStatus.COMPLETED.lower(),
            "extractors": results,
            "usage_summary": {
                "total": parent.usage_summary or {},
                "by_extractor": by_extractor,
            },
        }

    if parent.status == JobStatus.FAILED:
        body: dict = {
            "success": False,
            "status": "failed",
            "error": parent.error or "Job failed",
            "extractor_errors": {
                c.extractor: c.error or c.status.lower()
                for c in children
                if c.status != JobStatus.COMPLETED
            },
        }
        if results:
            body["extraction_salvaged"] = True
            body["extractors"] = results
        return body

    # CANCELLED
    if not results:
        return {"success": False, "status": "cancelled"}
    complete = len(results) == len(children)
    body = {
        "success": complete,
        "status": "cancelled",
        "extractors": results,
        "usage_summary": {
            "total": summed_usage([c for c in children if c.extractor in results]) or {},
            "by_extractor": by_extractor,
        },
    }
    if not complete:
        body["extraction_salvaged"] = True
    return body
