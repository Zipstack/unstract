"""Internal APIs for the agent-kv cloud executor (spec §5.4).

Mounted under ``/internal/v1/agent-kv/`` and guarded ambiently by
``InternalAPIAuthMiddleware`` -- these views take empty auth/permission
classes. Most require ``org_id`` in the body of every request (they act on
one job belonging to one org); the two maintenance views, ``SweepView`` and
``TTLCleanupView``, are the exception -- they are platform-wide and take no
``org_id`` at all, since they sweep across every org in one call.
"""

import logging

from django.db import transaction
from django.db.models import F, JSONField, Value
from django.db.models.expressions import CombinedExpression
from rest_framework.response import Response
from rest_framework.views import APIView

from agent_kv import job_log, multi, queueing, usage_reporting
from agent_kv.dispatch import dispatch_terminal_webhook
from agent_kv.hitl import pop_review_text, push_completed_job
from agent_kv.maintenance import run_sweep, run_ttl_cleanup
from agent_kv.models import AgentKVJob, JobStatus, UsageReportOutcome
from agent_kv.rate_limiter import AgentKVConcurrencyLimiter
from agent_kv.storage import delete_input, delete_result_file, write_result
from agent_kv.usage_pricing import priced_usage

logger = logging.getLogger(__name__)

_VALID_STAGE_STATUSES = frozenset({"running", "done"})
# `name` is reserved too: `_status_document` builds each stage entry as
# `{"name": name, **stages_json[name]}`, and the spread comes LAST -- so a
# persisted `name` counter overrides it. That renames the stage in every later
# status response and breaks the `if name in stages_json` filter the document
# uses to decide which stages to show, i.e. one counter can make a job's
# progress disappear.
_RESERVED_STAGE_ENTRY_KEYS = frozenset({"status", "seconds", "name"})
_SCALAR_COUNTER_TYPES = (str, int, float, bool)


def _sanitize_counters(counters) -> dict:
    """Keep only scalar counters that can't clobber the reserved fields.

    Task-11-review ruling: ``counters`` is untrusted executor payload --
    a key of ``status``/``seconds`` must not be able to override the
    endpoint's own reserved fields, and a nested dict/list value must not
    be admitted into the persisted stage entry (only scalars are).
    """
    if not isinstance(counters, dict):
        return {}
    return {
        key: value
        for key, value in counters.items()
        if key not in _RESERVED_STAGE_ENTRY_KEYS
        and isinstance(value, _SCALAR_COUNTER_TYPES)
    }


def _attach_or_discard(job_id, org_id: str, result_ref: str, usage_summary) -> bool:
    """Keep a just-written result on a CANCELLED job, or delete it.

    Shared by the two ways a finalize can arrive for a job a cancel has already
    terminalized, which are NOT the same race and need to be told apart:

    * the cancel landed between this finalize's read and its ``mark_terminal``
      (``FinalizeView._complete`` lost the guard), and
    * the cancel landed earlier, so the row already read as CANCELLED and the
      finalize never attempted the guard at all
      (``FinalizeView._salvage``) -- which is the ORDINARY shape of this race,
      since the executor only learns of a cancel from its final stage report
      and then reports success with the full output anyway.

    Either way the engine has already flushed the run's OCR and LLM usage, so
    the customer has paid; the only question is whether the answer survives.

    Returns whether the result was kept. A refusal is the normal outcome for a
    duplicate callback (the row already carries a ``result_ref``) or a purged
    job, and the file written for THIS attempt is deleted so nothing is
    orphaned.
    """
    if AgentKVJob.attach_result_to_cancelled(
        job_id, org_id, result_ref=result_ref, usage_summary=usage_summary
    ):
        logger.info(
            "agent-kv job %s (org=%s) was cancelled after its extraction had "
            "finished; its usage was already flushed, so the paid-for result is "
            "KEPT and served alongside status=cancelled",
            job_id,
            org_id,
        )
        return True
    delete_result_file(result_ref)
    return False


def _stage_merge_expression(stage: str, entry: dict) -> CombinedExpression:
    """Build a DB-side jsonb merge expression for one stage's entry.

    Compiles (on Postgres) to ``"stages" || %s``, the jsonb ``||``
    concatenation operator, which does a shallow top-level merge: only the
    ``stage`` key in the JSON column is touched, every other key is left
    exactly as the current row has it. This is what makes the merge safe
    against two concurrent stage reports for two *different* stages racing
    each other -- a Python-side ``dict(job.stages or {})`` read, merge, and
    full-column ``.update(stages=...)`` would let whichever write lands
    second silently clobber the first (task-11-review ruling).
    """
    return CombinedExpression(
        F("stages"),
        "||",
        Value({stage: entry}, output_field=JSONField()),
        output_field=JSONField(),
    )


class StageReportView(APIView):
    """Merge one stage's progress into ``job.stages`` (spec §5.4).

    This endpoint is the sole write gate for ``job.stages``: only the
    defined shape (``status``, optional ``seconds``, plus sanitized flat
    ``counters``) is ever persisted -- unexpected top-level body keys, and
    any counter that collides with a reserved key or isn't a scalar, are
    dropped rather than stored, so a later status-endpoint spread of a
    stage entry can't leak arbitrary payload content (task-9 review).
    """

    authentication_classes: list = []
    permission_classes: list = []

    def post(self, request, *args, job_id=None, **kwargs):
        body = request.data
        org_id = body.get("org_id")
        if not org_id:
            return Response({"detail": "org_id is required"}, status=400)
        stage = body.get("stage")
        if not stage:
            return Response({"detail": "stage is required"}, status=400)
        status_value = body.get("status")
        if status_value not in _VALID_STAGE_STATUSES:
            return Response({"detail": "status must be 'running' or 'done'"}, status=400)

        job_qs = AgentKVJob.objects.filter(id=job_id, organization_id=org_id).exclude(
            status__in=list(AgentKVJob.TERMINAL)
        )
        job = job_qs.first()
        if job is None:
            # Two very different situations used to share this response: a late
            # report for an already-terminal job (ordinary), and a report for a
            # job_id/org_id pair that matches NO row at all (never ordinary).
            #
            # The second is what an org-slug-vs-FK-pk mix-up looks like, and
            # `dispatch.py` documents that exact confusion shipping once
            # already. If it recurs, every stage report is a silent 200 no-op,
            # every job stays non-terminal and gets reaped as "Job timed out" --
            # a 100% failure rate presenting as timeouts, with nothing in any
            # log. So say which one happened.
            exists = AgentKVJob.objects.filter(id=job_id, organization_id=org_id).exists()
            if not exists:
                logger.warning(
                    "agent-kv stage report for unknown job %s (org=%s); no row "
                    "matches that job/org pair -- check the org identifier",
                    job_id,
                    org_id,
                )
            return Response(
                {
                    "ok": True,
                    "noop": True,
                    "reason": "already_terminal" if exists else "unknown_job",
                }
            )

        # `job.stage` is varchar(32). A longer name was an unhandled 500, and
        # `job.stages` could grow unbounded distinct keys from a misbehaving
        # or malicious executor.
        if not isinstance(stage, str):
            # A truthy non-string (e.g. `1`) passed the presence check above and
            # then raised TypeError at `len()` -- a 500 for a malformed report.
            return Response({"detail": "stage must be a string"}, status=400)
        if len(stage) > 32:
            return Response({"detail": "stage name too long"}, status=400)

        entry = {"status": status_value}
        if "seconds" in body:
            # Type-checked rather than taken verbatim: this is untrusted
            # executor payload and it is echoed back in the status document,
            # so a dict or list here was persisted and returned to the caller.
            seconds = body["seconds"]
            if not isinstance(seconds, (int, float)) or isinstance(seconds, bool):
                return Response({"detail": "seconds must be a number"}, status=400)
            entry["seconds"] = seconds
        entry.update(_sanitize_counters(body.get("counters")))

        updates = {
            "stages": _stage_merge_expression(stage, entry),
            "stage": stage,
        }
        if job.status in (JobStatus.PENDING, JobStatus.DISPATCHED):
            updates["status"] = JobStatus.RUNNING
        # Re-guarded at update time: job_qs still excludes TERMINAL, so if
        # the job raced to terminal between the read above and this
        # UPDATE's WHERE clause, this becomes a silent no-op too.
        updated = job_qs.update(**updates)
        if updated and job.parent_id:
            # A multi-extractor child: the parent follows it to RUNNING, and
            # the OCR leader finishing `document_processing` is what releases
            # the other extractors (`agent_kv.multi`). Isolated, because the
            # executor reads this response for its cancel signal, and a fault
            # in the parent's bookkeeping must not turn a stored report into
            # a 500 it retries.
            try:
                multi.on_child_stage(job, stage, status_value)
            except Exception:
                logger.exception(
                    "agent-kv: parent bookkeeping for stage report of job %s raised",
                    job_id,
                )
        return Response({"ok": True})


class JobLogReportView(APIView):
    """Append lines to a job's execution log (`agent_kv.job_log`).

    Accepted for a job in any state, so the lines that explain a failure or a
    cancel still land; refused as a no-op once the job's files are purged,
    since its log was purged with them.
    """

    authentication_classes: list = []
    permission_classes: list = []

    def post(self, request, *args, job_id=None, **kwargs):
        body = request.data
        org_id = body.get("org_id")
        if not org_id:
            return Response({"detail": "org_id is required"}, status=400)
        # The row lock `AgentKVJob.mark_files_purged` takes, so a purge and
        # this append cannot interleave and leave lines on a purged job.
        with transaction.atomic():
            job = (
                AgentKVJob.objects.select_for_update()
                .filter(id=job_id, organization_id=org_id)
                .first()
            )
            if job is None:
                logger.warning(
                    "agent-kv log report for unknown job %s (org=%s)", job_id, org_id
                )
                return Response({"ok": True, "noop": True, "reason": "unknown_job"})
            if job.files_purged:
                return Response({"ok": True, "noop": True, "reason": "purged"})
            try:
                kept = job_log.append(job, body.get("lines"))
            except job_log.LogLineError as exc:
                logger.warning("agent-kv log report for job %s refused: %s", job_id, exc)
                return Response({"detail": "invalid log lines"}, status=400)
        return Response({"ok": True, "kept": kept})


class FinalizeView(APIView):
    """Terminalize a job: write its result, if it has one, then mark it done.

    "If it has one" rather than "on success": a FAILED job can carry an
    extraction too -- see ``_fail``.

    Idempotent: a job already in a terminal state short-circuits before any
    write, with ONE exception -- a success callback for an already-``CANCELLED``
    job, which writes its result and attaches it (``_salvage``). A duplicate or
    late finalize still cannot rewrite an already-written result: the attach's
    guard requires a blank ``result_ref``, and a refused attach deletes the file
    that attempt wrote. The concurrency slot is always
    released, in a ``finally``, on every path that actually attempts to
    finalize (success, duplicate no-op, or an exception raised while
    finalizing) -- but never on a 400 for a malformed body, since nothing
    was finalized (and therefore nothing had a slot to release yet).

    On the success path, ``write_result`` unavoidably runs *before* the
    ``mark_terminal`` guard (the result has to exist to get a ``result_ref``
    to pass into it) -- so a guard-loss right after the write (a concurrent
    cancel/duplicate finalize won instead) leaves a result file on disk with
    no ref anywhere pointing at it. That orphan is cleaned up immediately via
    ``storage.delete_result_file`` rather than left to leak past even TTL
    cleanup (which only ever acts on a job's *stored* ``result_ref``).

    With ONE exception, and it is the reason this class changed: when the guard
    was lost to a CANCEL and the extraction had already finished, the result is
    attached to the cancelled row instead of deleted
    (``AgentKVJob.attach_result_to_cancelled``). The engine flushes its OCR and
    LLM usage before the executor's final stage report, so by then the customer
    has been billed -- deleting the file charged them for an answer and then
    destroyed it. The status stays ``cancelled``; only a pointer to paid-for
    work is added. Every other guard loss still deletes its own orphan, and the
    attach's own return value is what distinguishes them.

    Also deletes the staged input the moment ``mark_terminal`` actually
    wins (spec D10: "uploaded document deleted on job completion") -- the
    run is over either way, whether it completed or failed, so the input is
    no longer needed; the result file this same request may have just
    *successfully* written (guard won) is left completely untouched. Never
    runs on the duplicate/guard-lost path, since either another writer
    already owns cleanup or there's nothing new to terminalize.
    """

    authentication_classes: list = []
    permission_classes: list = []

    @staticmethod
    def _complete(job, job_id, org_id: str, body) -> tuple[bool, bool]:
        """Persist the result and terminalize as COMPLETED.

        Returns ``(finalized, result_attached)``: whether the terminal-state
        guard was won, and -- when it was NOT -- whether the result was
        nevertheless kept on a cancelled row.

        ``write_result`` unavoidably runs *before* the ``mark_terminal`` guard
        (the result has to exist to get a ``result_ref`` to pass in), so a
        guard-loss right after the write -- a concurrent cancel or duplicate
        finalize won instead -- leaves a result file with no ref anywhere
        pointing at it. That orphan is deleted here rather than left to leak
        past even TTL cleanup, which only ever acts on a job's *stored*
        ``result_ref``. Best-effort; never blocks the response.

        **A cancel that lost the race does not forfeit the result.** The window
        is real: the executor can finish extraction -- spending OCR and LLM,
        both already flushed by the engine before its final stage report -- and
        only then try that report, which is answered as a no-op because a cancel
        terminalized the row in the meantime. The executor returns success with
        the full output, this method writes it, and the guard below correctly
        declines to change a terminal row's status. Deleting the file at that
        point billed the customer for an answer and then destroyed it, with
        ``GET result`` reporting only ``{"success": false, "status":
        "cancelled"}``.

        So a CANCELLED row keeps it instead: ``attach_result_to_cancelled``
        attaches ``result_ref`` and ``usage_summary`` WITHOUT touching
        ``status`` or ``completed_at``, so the cancel stays honoured and
        ``mark_terminal`` remains the only way to reach a terminal state. The
        orphan delete still runs for every other guard loss -- a duplicate
        finalize against a COMPLETED row, say -- which is why the attach's
        return value decides, rather than the fact that the guard was lost.
        """
        result = body.get("result") or {}
        review_text = pop_review_text(result, job_id)
        result_ref = write_result(org_id, str(job_id), result)
        if job.parent_id and not job.routes_to_review:
            # A multi-extractor child owns no review push; its parent does,
            # once every child is done. The record needs the document's OCR
            # text, so `kv`'s is parked for the parent -- BEFORE the child
            # reads as completed, or the other child could finish in between
            # and push the record without it. A finalize that then loses the
            # guard leaves text the parent's roll-up or purge removes.
            multi.park_review_text(job, review_text)
        # Priced once, before it is stored: a platform-model job reports the
        # deployment's price, not the engine's own cost.
        usage_summary = priced_usage(job, body.get("usage_summary"))
        finalized = AgentKVJob.mark_terminal(
            job_id,
            org_id,
            JobStatus.COMPLETED,
            result_ref=result_ref,
            usage_summary=usage_summary,
        )
        if finalized:
            job.status = JobStatus.COMPLETED
            # Exactly once, by the request that won the guard: a retried or
            # duplicate finalize gets `finalized is False` and falls through to
            # the attach path below, so it cannot enqueue a second review copy.
            #
            # After the status is set, so a reviewer never sees a record for a
            # job the API would still call RUNNING. Never raises -- the
            # extraction is already stored and billed, and a push failure must
            # not turn a paid result into a job failure (see `hitl`).
            # Either opt-in routes a review copy. `push_completed_job`'s own
            # guard handles the neither-set case, and a packet with no queue
            # is a destination in its own right.
            if job.routes_to_review:
                push_completed_job(job, result, review_text=review_text)
            return True, False
        return False, _attach_or_discard(job_id, org_id, result_ref, usage_summary)

    @staticmethod
    def _fail(job, job_id, org_id: str, body) -> tuple[bool, bool]:
        """Terminalize as FAILED, keeping a salvaged extraction if one came.

        Returns ``(guard won, False)``. The second element is always False:
        ``result_attached`` means "kept on a row this request did NOT
        terminalize", which is the cancelled-race case alone. A result stored
        here is stored by the request that won the guard, so it needs no
        separate signal and owes no follow-up notification.

        **A failure can carry a result, and this used to assume it could not.**
        The docstring here read "there is no result to attach to anything on a
        failure", which is true of every failure except the one that matters:
        the `kv` engine fails a job whose `calculations` run failed, because
        the caller asked for calculations and did not get them -- while the
        extraction itself succeeded and its OCR and LLM spend was already
        flushed. The executor hands that record over deliberately rather than
        destroying it, and both this method and the callback worker dropped it,
        so the customer paid for an extraction and got
        ``{"success": false, "status": "failed", "error": ...}``.

        ``mark_terminal`` already took ``result_ref``/``usage_summary`` for any
        terminal status, so storing it needs no new write path and no new
        column -- the result is written and the ref goes into the same guarded
        UPDATE that sets FAILED, as one decision rather than two.

        **The orphan case is ``_complete``'s, for the same reason.**
        ``write_result`` has to run before the guard to have a ref to pass in,
        so a cancel or a duplicate landing in between leaves a file with
        nothing pointing at it; it is deleted here, best-effort, exactly as
        ``_complete`` does.

        **Unlike ``_salvage``, this needs no pre-flight read.** That one is
        called precisely when the row was ALREADY terminal, so every
        redelivered callback reached it and the write-then-refuse storm was the
        ordinary case. ``post`` only calls this handler for a row that read as
        non-terminal, so a redelivered failure callback short-circuits before
        getting here and never touches storage.

        **Known residual:** if a cancel wins the guard against a salvaging
        failure, the extraction is discarded -- ``_salvage`` stays success-only,
        so a CANCELLED row will not take a failed run's partial record. That
        window is narrow (it needs the cancel to land between the write and the
        UPDATE) and it is no worse than before this change. Widening
        ``_salvage`` to failures would put a partial record on a cancelled row
        through the attach path, which section 6 of ``docs/agent-kv-api.md``
        records as reverted three times; it is not worth that for this window.
        """
        # `salvaged` is empty on every ordinary failure, and THAT guard is
        # load-bearing: without it every failure writes an empty result file to
        # object storage and gives the row a ref to a document holding nothing.
        #
        # `result_ref=""` is then passed through unguarded, because
        # `mark_terminal` already does `if result_ref:` and an empty one cannot
        # change the UPDATE. A conditional here would be the dead branch the
        # executor removed for exactly this reason after mutation testing found
        # it ("an untested branch that cannot change the outcome is worse than
        # no branch") -- so the same standard is applied here.
        salvaged = body.get("result") or {}
        pop_review_text(salvaged, job_id)  # a failed job is never reviewed
        result_ref = write_result(org_id, str(job_id), salvaged) if salvaged else ""
        finalized = AgentKVJob.mark_terminal(
            job_id,
            org_id,
            JobStatus.FAILED,
            error=body.get("error") or "",
            result_ref=result_ref,
        )
        if finalized:
            job.status = JobStatus.FAILED
            job.result_ref = result_ref
        elif result_ref:
            # Guard lost after the write: another terminalization won, so
            # nothing references this file. Same best-effort delete as
            # `_complete`'s discard path, and `storage.delete_job_files` reaps
            # the directory later if it fails.
            delete_result_file(result_ref)
        return finalized, False

    @staticmethod
    def _salvage(job, job_id, org_id: str, body) -> bool:
        """Store a finished extraction's result on an ALREADY-cancelled job.

        **This is the ordinary shape of the cancelled-after-completion race, and
        the one `_complete` cannot reach.** `post` only calls a handler when the
        row it read was still non-terminal, so `_complete`'s own salvage covers
        a window of microseconds: the cancel landing between that read and
        `mark_terminal`. The real race is wider and earlier. The executor learns
        of a cancel from its final stage report, which the backend answers as a
        no-op once the row is terminal -- so by the time the callback worker
        calls finalize, the row has read CANCELLED for however long that round
        trip took, and `post` short-circuited before writing anything at all.
        The fully computed, already-billed output was simply dropped on the
        floor, and the one log line said "cancelled".

        So this writes it and attaches it. Deliberately narrow:

        * **success only.** A failed run has no result to keep.
        * **CANCELLED only.** A COMPLETED row already has its own result and a
          FAILED one legitimately has none; grafting a late callback's output
          onto either is the overwrite the terminal guard exists to prevent.
          `post` enforces the status, and
          `AgentKVJob.attach_result_to_cancelled` enforces it again in SQL.
        * **`status` and `completed_at` are never touched**, so the cancel stays
          won and `mark_terminal` remains the only route to a terminal state.
          This reports False as `finalized` for exactly that reason.
        * **The staged input is NOT dropped.** A cancelled job's input rides the
          TTL sweep (docs section 9), and `_drop_staged_input` stays gated on a
          won guard.

        Note that this writes a result for a job that was ALREADY terminal at
        read time, which the rest of this class is careful never to do. The
        idempotency that rule protected is preserved by the attach instead: its
        guard requires a blank `result_ref`, so a duplicate callback attaches
        nothing and `_attach_or_discard` deletes the file this attempt wrote.

        **The eligibility check runs BEFORE the write, not only after it.**
        `AgentKVJob.ATTACH_GUARD` is the one definition of what may be
        attached, and `can_attach_result` applies it as a read first. Without
        that, every redelivered callback for a job that already has its result
        -- and every callback that arrives after the caller DELETEd the job --
        wrote a fresh result file to object storage, had the guard refuse it,
        and then depended on `delete_result_file` to take it back out. That
        delete is best-effort by construction: it logs and returns, and the
        ref it would need to retry from was never persisted anywhere, so a
        single failed delete left a customer's extracted output sitting in the
        bucket with nothing pointing at it -- after a DELETE, or past the
        retention window. Those two cases are the ordinary ones under
        at-least-once delivery, and they no longer touch storage at all.

        The read is advisory, not a replacement for the guard: a cancel or a
        competing callback can still land between it and the UPDATE, and the
        UPDATE is what decides. What is left after this is the genuine race,
        and it is the same one `_complete` has always had -- see
        `storage.delete_job_files`, which reaps a job's directory so an orphan
        from either path is collected when the job is deleted or expires.
        """
        if not AgentKVJob.can_attach_result(job_id, org_id):
            logger.info(
                "agent-kv finalize for cancelled job %s (org=%s) has nothing to "
                "salvage -- the job already carries a result or its files have "
                "been purged; no result file was written",
                job_id,
                org_id,
            )
            return False
        result = body.get("result") or {}
        # A cancelled job gets no review record, so the text is only dropped.
        pop_review_text(result, job_id)
        result_ref = write_result(org_id, str(job_id), result)
        return _attach_or_discard(
            job_id,
            org_id,
            result_ref,
            priced_usage(job, body.get("usage_summary")),
        )

    @staticmethod
    def _report_to_parent(job) -> "multi.RolledUp | None":
        """Tell a multi-extractor parent that one of its children is done.

        Returns the parent when this call terminalized it (see
        ``multi.on_child_terminal``).

        Isolated for the same reason the review push is: the child is
        terminal and its result stored, so nothing here may fail the finalize
        -- the callback worker would retry it, and the retry would find the
        child terminal and do nothing, leaving the parent to the sweep.
        """
        try:
            return multi.on_child_terminal(job)
        except Exception:
            logger.exception(
                "agent-kv: rolling up the parent of job %s raised; the sweep "
                "will reconcile it",
                job.id,
            )
            return None

    @staticmethod
    def _drop_staged_input(job, job_id, org_id: str) -> None:
        """Delete the staged input now the run is over (spec D10).

        Only ever called when ``mark_terminal`` actually won, so it never runs
        on the duplicate/guard-lost path -- there, either another writer owns
        cleanup or there is nothing new to terminalize. A CANCELLED job never
        reaches here either: cancel goes through JobCancelView/mark_terminal
        directly, and a late finalize against an already-CANCELLED job loses
        the terminal guard, so a cancelled job's input rides the normal TTL
        sweep instead.

        The ref is blanked only when the file is confirmed gone -- otherwise it
        is the only handle TTL cleanup could retry from, and blanking it would
        orphan the uploaded document.
        """
        if delete_input(job):
            AgentKVJob.objects.filter(id=job_id, organization_id=org_id).update(
                input_ref=""
            )

    def post(self, request, *args, job_id=None, **kwargs):
        body = request.data
        org_id = body.get("org_id")
        if not org_id:
            return Response({"detail": "org_id is required"}, status=400)
        success = body.get("success")
        if not isinstance(success, bool):
            # Strict bool check (not truthy/falsy): a malformed/missing
            # `success` must 400 rather than silently fall through to the
            # failure branch and persist a FAILED job with an empty error.
            return Response({"detail": "success must be a boolean"}, status=400)

        job = AgentKVJob.objects.filter(id=job_id, organization_id=org_id).first()
        finalized = False
        result_attached = False
        webhook_enqueued = False
        rolled_up = None
        try:
            if job is not None and job.status not in AgentKVJob.TERMINAL:
                handler = self._complete if success else self._fail
                finalized, result_attached = handler(job, job_id, org_id, body)
                if finalized:
                    # Queue the terminal webhook HERE, on the request that won
                    # the guard -- not in the callback worker after this
                    # response gets back to it. A lost response (timeout, 5xx)
                    # used to lose the notification outright: the worker
                    # retried, the replay reported `finalized: False`, and the
                    # worker declined to send because a non-fresh finalize is
                    # indistinguishable from the ordinary duplicate callback
                    # whose webhook already went out. Mirrors what the cancel
                    # path has always done, so exactly one of the two owns the
                    # notification for any job.
                    # The flag is what the enqueue ACTUALLY did, not merely
                    # whether the job has a webhook: a queue that is down
                    # returns False, and the worker then falls back to
                    # sending inline. Reporting True on a swallowed enqueue
                    # failure would leave neither side sending.
                    webhook_enqueued = dispatch_terminal_webhook(job, job.status.lower())
                    self._drop_staged_input(job, job_id, org_id)
                    if job.parent_id:
                        # Released BEFORE the parent report, which dispatches
                        # this job's followers. A follower now takes its slot
                        # at dispatch, so reporting first asked for a slot
                        # this very job was still holding: at a ceiling of 1
                        # the follower was refused, left waiting, and no
                        # release path could ever reach it -- it then failed
                        # on the wait budget after its leader had run and been
                        # billed. The `finally` below still releases, and
                        # `release` is an idempotent ZREM, so the guarantee
                        # that a slot is freed on every exit is unchanged.
                        AgentKVConcurrencyLimiter.release(org_id, str(job_id))
                        rolled_up = self._report_to_parent(job)
            elif job is not None and success and job.status == JobStatus.CANCELLED:
                # The job was already CANCELLED when this request read it, and
                # the executor still reported success with a full output --
                # which is what the cancelled-after-completion race actually
                # looks like, since a cancel is only noticed at the final stage
                # report. Keeping the result is the whole point of `_salvage`;
                # see it for why this is the only terminal status that gets a
                # second look, and why it still reports `finalized: False`.
                result_attached = self._salvage(job, job_id, org_id, body)
        finally:
            AgentKVConcurrencyLimiter.release(org_id, str(job_id))
            # A freed slot is the moment a queued job can run, so promote here
            # rather than waiting for the sweep: a sweep-only queue would add
            # up to a whole tick of latency to every job in it.
            #
            # Inside the `finally` with the release, so the two cannot drift
            # apart, and swallowing its own failures (see
            # `promote_after_release`) because this job's own accounting is
            # already done and must not be turned into an error by a failure
            # to drain someone else's backlog. The sweep is the backstop.
            queueing.promote_after_release(org_id)

        if job is None:
            logger.warning(
                "agent-kv finalize for unknown job %s (org=%s); no row matches "
                "that job/org pair, so nothing was terminalized -- the job (if "
                "it exists under another org identifier) will be reaped as a "
                "timeout",
                job_id,
                org_id,
            )

        # Who the caller knows this job as. A child of a multi-extractor job
        # has no webhook of its own and an id the caller has never seen, so
        # the one notification a child's finalize can still owe -- the
        # `result_available` follow-up for a result kept after a cancel -- is
        # addressed to the PARENT. Every other child finalize reports no
        # webhook: the parent's terminal notification belongs to its roll-up.
        #
        # The other: this finalize rolled the parent up and could not queue
        # the parent's terminal webhook. Nothing else would send it -- the
        # parent is terminal, so the sweep skips it -- so the worker's inline
        # fallback is handed the parent's notification instead.
        notify = job
        notify_status = job.status.lower() if job else ""
        if job is not None and job.parent_id and result_attached:
            notify = (
                AgentKVJob.objects.filter(id=job.parent_id)
                .only("id", "webhook_url")
                .first()
            ) or job
        elif rolled_up is not None and not rolled_up.webhook_enqueued:
            notify = rolled_up.parent
            notify_status = rolled_up.parent.status.lower()

        return Response(
            {
                "finalized": finalized,
                "webhook_url": notify.webhook_url if notify else "",
                # The id the webhook is about. The finalized job's own id
                # except in the case above. Absent from older backends, which
                # the worker reads as "the job I finalized".
                "webhook_job_id": str(notify.id) if notify else "",
                # The status of the job the webhook is about.
                "status": notify_status,
                # Lets the callback worker tell "already terminal" (ordinary)
                # from "no such job" (a wiring fault) -- they were byte-identical.
                "reason": "ok" if job else "unknown_job",
                # True only on the one path where `finalized` is False and the
                # caller still needs telling: the job was CANCELLED after its
                # extraction had finished, and the result was kept rather than
                # discarded. The cancellation webhook has already gone out by
                # then, so the callback worker sends a follow-up (see
                # `_maybe_webhook`). Additive: every other path reports False.
                "result_attached": result_attached,
                # Says "I have queued the terminal webhook; do not send one".
                #
                # Exists so the callback worker does not have to ASSUME which
                # side owns delivery. A worker new enough to have stopped
                # sending inline, talking to a backend old enough not to
                # enqueue, would otherwise drop the notification entirely:
                # neither side sends and the callback is acknowledged. Absent
                # or False means the worker still owns it, which is exactly
                # how an older backend's response reads.
                #
                # Transitional. Once no backend predating this field can be
                # running -- it ships with the feature, so that is the first
                # release carrying agent_kv at all -- this and the worker's
                # fallback can both go.
                "webhook_enqueued": webhook_enqueued,
            }
        )


class SweepView(APIView):
    """Terminalize PENDING-never-dispatched AND stuck jobs (spec §5.4).

    Thin wrapper: the two-phase sweep logic itself -- never-dispatched
    PENDING rows past ``AGENT_KV_SWEEP_GRACE_SECONDS`` and stuck
    DISPATCHED/RUNNING rows past ``AGENT_KV_STUCK_JOB_GRACE_SECONDS``, each
    idempotent and batch-capped -- lives in
    :func:`agent_kv.maintenance.run_sweep`, shared with the
    ``agent_kv_sweep`` management command (the Kubernetes CronJob mechanism
    for the cloud deployment). See that function's docstring for the full
    rationale.

    Platform-wide by design (no ``org_id`` in the body, unlike every other
    view in this module) -- it is invoked by a periodic maintenance
    mechanism (spec §5.4), not the cloud executor acting on one job/org.
    """

    authentication_classes: list = []
    permission_classes: list = []

    def post(self, request, *args, **kwargs):
        return Response(run_sweep())


class UsageReportView(APIView):
    """Report one finished job's usage through the deployment's reporter.

    Called by the ``agent_kv_report_usage`` worker task, which the terminal step
    queues (and the maintenance sweep re-queues). Answers, in order: 404 for a
    job that is not this org's; 200 ``already`` when an outcome is recorded;
    200 ``skipped`` for a row that is not billable; 503 when the deployment has
    no usable reporter, or its reporter fails (the worker retries those).

    No lock and no transaction is held across the reporter call, which makes a
    network request. The reporter is safe to call twice for one job and the
    provider dedups per job, so two racing calls at worst both send once; the
    guarded ``record`` lets only one write the outcome, and the loser answers
    with what is stored.
    """

    authentication_classes: list = []
    permission_classes: list = []

    def post(self, request, *args, job_id=None, **kwargs):
        org_id = request.data.get("org_id")
        if not org_id:
            return Response({"detail": "org_id is required"}, status=400)
        job = AgentKVJob.objects.filter(id=job_id, organization_id=org_id).first()
        if job is None:
            return Response({"detail": "unknown job"}, status=404)
        if job.usage_reported_at is not None:
            return Response({"outcome": job.usage_report, "already": True})
        if not AgentKVJob.objects.filter(
            usage_reporting.UNREPORTED, id=job_id, organization_id=org_id
        ).exists():
            return Response({"outcome": "", "skipped": "not_billable"})
        report = usage_reporting.reporter()
        if report is None:
            return Response({"error": "usage reporting is off"}, status=503)
        try:
            outcome = report(job)
            if outcome not in UsageReportOutcome.values:
                raise ValueError(f"unknown usage report outcome {outcome!r}")
        except Exception:
            logger.exception("agent-kv: usage report failed for job %s", job_id)
            return Response({"error": "usage report failed"}, status=503)
        if usage_reporting.record(job_id, org_id, outcome):
            return Response({"outcome": outcome, "already": False})
        stored = (
            AgentKVJob.objects.filter(id=job_id, organization_id=org_id)
            .values_list("usage_report", flat=True)
            .first()
        )
        return Response({"outcome": stored or outcome, "already": True})


class TTLCleanupView(APIView):
    """Delete staged files for expired jobs and blank their refs (spec §5.4).

    Thin wrapper: the cleanup logic itself -- deleting object-store paths
    for expired jobs and blanking their refs, idempotent and batch-capped --
    lives in :func:`agent_kv.maintenance.run_ttl_cleanup`, shared with the
    ``agent_kv_ttl_cleanup`` management command (the Kubernetes CronJob
    mechanism for the cloud deployment). See that function's docstring for
    the full rationale.

    Platform-wide by design, same as :class:`SweepView`.
    """

    authentication_classes: list = []
    permission_classes: list = []

    def post(self, request, *args, **kwargs):
        return Response(run_ttl_cleanup())
