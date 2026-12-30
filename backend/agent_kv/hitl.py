"""Pushing a completed job's extraction into a named human-review queue.

**The seam, not the queue.** The queue itself is `manual_review_v2`, a cloud
pluggable app that is absent from an OSS deployment entirely -- same situation
as the extraction engine, which this module deliberately mirrors: probe, call
if present, degrade cleanly if not. Nothing here knows how a queue is stored.

**Why this is a push and not a wait.** The job completes normally and its
result is served by `GET /{job_id}/result` exactly as it always was; a copy
goes to the queue for a human. That is the shape the API-deployment feature
this mirrors already has -- its docs say the call "returns immediately" and the
reviewed data is fetched later from the approved-results endpoint, keyed on the
queue name. Two consequences worth stating, because the alternative design was
considered and rejected:

* No new job state. A job parked in `RUNNING` awaiting a human would be
  force-failed as `"Job timed out"` by the sweep after
  `AGENT_KV_STUCK_JOB_GRACE_SECONDS` (6 hours), and would hold its
  concurrency slot the whole time -- so five pending reviews would exhaust an
  organisation's `AGENT_KV_CONCURRENT_LIMIT` and block the API outright.
* No change to the result contract. `success`, `status` and `extractors` mean
  what they meant before; `hitl_queue_name` is echoed so a caller can find the
  review copy.

**What is pushed, and what decides.** Naming a queue is the opt-in; the
optional `hitl_rules` on the same request decide WHICH of those jobs actually
go. The evaluation itself belongs to the review app (`agentic_extract_rules`),
because one of its three forms is a query-builder tree only that engine can
read -- this module asks and records the answer. No rules means every completed
job is pushed, which is what `hitl_queue_name` alone has always meant.

**A named packet beats all of it.** `hitl_packet_id` groups documents reviewed
together, and naming one is an unconditional push: no rules are consulted,
because a packet is the caller saying *this* document goes in *that* packet.
The API-deployment endpoint enforces the same precedence
(`DestinationConnector.handle_hitl_processing`, whose first branch is
"packet_id takes precedence - always push to packet queue"), and the resolver
drops the rules before they reach this module rather than this module
ignoring them -- so the job row records what actually governed it.

**Failing to push does NOT fail the job.** The extraction is done, stored and
billed by the time this runs. Losing a review copy is bad and is logged at
ERROR with the queue name so it can be requeued by hand; turning it into a job
failure would discard a paid-for result to report a secondary problem, and the
caller would get `success: false` for a result that exists.
"""

from __future__ import annotations

import base64
import inspect
import logging
import os

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from agent_kv.constants import HITL_QUEUE_TYPE_API, REVIEW_TEXT_KEY
from agent_kv.models import AgentKVJob, AgentKVJobLog, JobLogLevel
from agent_kv.storage import read_input

logger = logging.getLogger(__name__)

#: One log line per process for an absent plugin, not one per job. A deployment
#: without the review app pushes nothing for every job it runs, and an
#: unguarded message there is an ERROR per request straight into Sentry --
#: exactly the fault `_CAPS_LOGGED` in `tasks.py` and `_EXTRACTOR_LOGGED` in
#: `execution_serializers.py` were added for.
_MISSING_LOGGED: set[str] = set()

#: Same reasoning, one failure class along. A rules evaluator that raises
#: usually raises for every job -- a bad tree, a shape it does not expect, a
#: plugin missing the entry point -- and an unguarded `logger.exception` there
#: is one Sentry event per finalize.
#:
#: Keyed on `(type, message)`, not on the type alone, because a type name is
#: not a fault's identity: `AttributeError` from a plugin that predates
#: `should_push_record` and `AttributeError` from one job's odd result shape
#: are different faults, and suppressing the second behind the first hides it
#: for the process's life. This follows `_WIRING_FAULTS_LOGGED` in
#: `execution_serializers`, which keys on `(extractor, kind)` for the same
#: reason -- NOT `_MISSING_LOGGED` above, which suppresses a deployment
#: constant that cannot change without a redeploy.
_EVAL_FAILED_LOGGED: set[tuple[str, str]] = set()

#: A push that succeeded but returned no read-back coordinate. Supported, per
#: the docs, so it is a deployment property rather than a per-job fault --
#: once per process per queue.
_NO_CLASS_LOGGED: set[str] = set()

#: The prefixes the evaluator puts on every reason it returns, which
#: `docs/agent-kv-api.md` §3d publishes as a decode callers key off ("begins
#: `matched: `"). Named here so the fallbacks below and the cross-repo test
#: share one definition rather than three literals.
DECISION_PREFIXES = {"matched: ", "no match: "}

#: Opens the reason recorded when a push was due and no review copy was made.
NOT_PUSHED_PREFIX = "no review record: "

#: What is recorded when the evaluator decides but says nothing. An empty
#: decision would be dropped by `_record`'s falsy filter and read as "no
#: rules were sent", which is the one thing it does not mean.
MATCHED_NO_REASON = "matched: no reason given"
NO_MATCH_NO_REASON = "no match: no reason given"

#: A ceiling on both keyed sets. Unlike `_MISSING_LOGGED`, which holds one
#: sentinel, these two are keyed on strings this process does not choose: an
#: evaluator's message, and the caller's own queue name. Neither key space is
#: closed, so an unbounded set is a slow leak driven from outside. At the
#: ceiling the suppression stops admitting new keys and everything further
#: logs at WARNING, which loses the distinction between faults but never the
#: fault itself.
_SUPPRESS_MAX = 256


def _review_plugin():
    """The review app's push entry point, or ``None`` where it is not deployed.

    A dynamic import rather than a module-level one: this module is imported by
    the internal API on every finalize, and a hard import would make the whole
    OSS backend depend on a cloud app. `manual_review_v2`'s own README names
    dynamic imports as how it is reached for this reason.
    """
    try:
        from pluggable_apps.manual_review_v2 import agentic_extract_push
    except ImportError:
        return None
    return agentic_extract_push


def _push_accepts(name: str) -> bool:
    """Whether this deployment's review app takes `name` on its push entry point.

    Every keyword below that arrives with a paired private change needs this:
    the two halves merge independently, so an OSS build can be newer than the
    review app it calls. An unexpected keyword raises `TypeError` inside the
    push, which the guard around it reads as a failed push and DROPS the review
    copy. Degrading the keyword away is recoverable; a missing record is not.
    """
    try:
        params = inspect.signature(_review_plugin().enqueue_api_record).parameters
    except (TypeError, ValueError):
        # No introspectable signature. Treated as "cannot take it", because
        # guessing wrong here costs the review copy.
        return False
    # A `**kwargs` parameter accepts it at runtime even though it is not named,
    # which is what a decorated or wrapped entry point looks like. Requiring the
    # name would decline a plugin that would have taken it.
    return name in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


def _file_content_kwarg(job) -> dict:
    """`{"file_content": ...}` when the review app can take the document.

    Probed for the same reason as the lifetime below, and the staged document
    is only read once it is wanted -- it is base64 of the whole input, so
    encoding it for a review app that cannot accept it is wasted work on the
    request thread.
    """
    if not _push_accepts("file_content"):
        if "file" not in _MISSING_LOGGED:
            _MISSING_LOGGED.add("file")
            logger.warning(
                "agentic-extract: this deployment's review app does not accept "
                "the source document; the review record opens without one. "
                "Logged once per process."
            )
        return {}
    return {"file_content": _document_content(job)}


def _ttl_kwarg(job) -> dict:
    """`{"ttl_seconds": n}` when this job has a resolved review lifetime.

    `hitl_ttl_hours` is stamped at submit from the key's configuration, and
    without this the whole chain was inert: the endpoint accepted a TTL, the
    screen saved it, the row recorded it, and the review record still lived
    for the organisation-wide default. A retention control that reports
    success and has no effect is worse than an absent one.

    An empty dict when nothing is configured, so the review app applies its
    own organisation-wide setting -- the behaviour that shipped.

    Probed rather than passed blindly: the parameter arrives with the paired
    private change, and the two halves merge independently. Handing an
    unexpected keyword to an older review app raises `TypeError` inside the
    push, which the guard around it would treat as a failed push and DROP the
    review copy. A longer-lived record is recoverable; a missing one is not.
    """
    hours = getattr(job, "hitl_ttl_hours", None)
    if not hours:
        return {}
    if not _push_accepts("ttl_seconds"):
        if "ttl" not in _MISSING_LOGGED:
            _MISSING_LOGGED.add("ttl")
            logger.warning(
                "agentic-extract: a review lifetime is configured but this "
                "deployment's review app does not accept one; the "
                "organisation-wide default applies. Logged once per process."
            )
        return {}
    return {"ttl_seconds": int(hours) * 3600}


#: The review header's reason for a job pushed with no rules to match.
NO_RULES_REASON = "review queue named with no rules: every job is reviewed"

#: The reason recorded for a packet push. There are no rules to quote -- the
#: caller named the destination outright -- and an empty decision would be
#: dropped by `_record`'s falsy filter and read as "no rules were sent", which
#: is true but says nothing about why this job was reviewed.
PACKET_REASON = "review packet named: the push is unconditional"


def _packet_kwarg(job) -> dict | None:
    """`{"hitl_packet_id": ...}`, or None when this deployment cannot route it.

    Probed like `ttl_seconds` and `file_content`, and for the same reason: the
    parameter arrives with the paired review-app change and the two halves
    merge independently, so handing it to an older app would raise `TypeError`
    inside the push and cost the review copy.

    **The degradation is not the same, though, which is why this returns None
    rather than `{}`.** Dropping a TTL leaves a longer-lived record; dropping a
    packet id leaves the record in the wrong place, or -- for a caller who
    named a packet and no queue -- with no destination at all. So the caller
    decides: fall back to the queue when there is one, and refuse to push when
    there is not.
    """
    packet = (getattr(job, "hitl_packet_id", "") or "").strip()
    if not packet:
        return {}
    if not _push_accepts("hitl_packet_id"):
        return None
    return {"hitl_packet_id": packet}


def pop_review_text(result: dict | None, job_id=None) -> str | None:
    """Remove and return the OCR text the executor attached for review."""
    if not isinstance(result, dict):
        return None
    text = result.pop(REVIEW_TEXT_KEY, None)
    if text is not None and not isinstance(text, str):
        logger.warning(
            "agentic-extract: job %s review text arrived as %s, not str; dropped",
            job_id,
            type(text).__name__,
        )
        return None
    if not text or not text.strip():
        return None
    # Postgres text and jsonb reject NUL and lone surrogates; either in the OCR
    # would fail the push and lose the whole review record.
    return text.encode("utf-8", "replace").decode("utf-8").replace("\x00", "")


def _extracted_text_kwarg(job, review_text: str | None) -> dict:
    """`{"extracted_text": ...}` for the review screen's Raw View, when the app takes it."""
    if not review_text:
        logger.info(
            "agentic-extract: job %s has no OCR text; its review record opens "
            "without Raw View",
            job.id,
        )
        return {}
    if not _push_accepts("extracted_text"):
        if "text" not in _MISSING_LOGGED:
            _MISSING_LOGGED.add("text")
            logger.warning(
                "agentic-extract: this deployment's review app does not accept "
                "the OCR text; the review record opens without Raw View. "
                "Logged once per process."
            )
        return {}
    return {"extracted_text": review_text}


def _reason_kwarg(decision: str) -> dict:
    """`{"hitl_reason": ...}`, shown in the review header, when the app takes it."""
    if not _push_accepts("hitl_reason"):
        return {}
    return {"hitl_reason": decision or NO_RULES_REASON}


def rules_gate_available() -> bool:
    """Whether this deployment can actually evaluate review rules.

    The review app ships from a different repository and is merged
    independently, so a build can carry the push entry point without the
    rules gate -- and the flag that admits `hitl_rules` is already on in
    cloud environments, so that build accepts them.

    Probed at submit rather than trusted, because `_rules_decision` fails
    OPEN: an absent gate pushes every rules-carrying job and ignores the
    rules, with nothing but a log line to say so. `hasattr(None, ...)` is
    False, so this also covers a deployment with no review app at all.
    """
    return hasattr(_review_plugin(), "should_push_record")


def _document_name(job) -> str:
    # Empty for jobs stored before the column existed.
    if job.input_name:
        return job.input_name
    ext = os.path.splitext(job.input_ref or "")[1]
    return f"{job.id}{ext}"


def _document_content(job) -> str | None:
    """The staged document, base64-encoded, for the reviewer's preview.

    Read here because finalize deletes the staged input right after the push
    returns. ``None`` when it cannot be read: a record with no preview can
    still be reviewed, so a missing document must not cost the push.
    """
    if not job.input_ref:
        return None
    try:
        return base64.b64encode(read_input(job.input_ref)).decode("ascii")
    except Exception:
        logger.warning(
            "agentic-extract: could not read the staged input of job %s; its "
            "review record will open without the document",
            job.id,
            exc_info=True,
        )
        return None


#: `AgentKVJob.hitl_push_decision`'s column width. The reason text is built
#: from the caller's own rule values, so it is truncated rather than trusted.
#: Asserted against the column itself in the tests, because a constant that
#: drifts above `max_length` reintroduces the `DataError` silently.
_DECISION_MAX = 512


def _record(job, **fields) -> None:
    """Write the push outcome to the job row. NOTHING here may escape.

    A narrow UPDATE rather than `job.save()`: the finalize path has already
    written this row through `mark_terminal` and holds a stale in-memory copy,
    so a full save would write every other field back from it.

    Guarded, because the caller queues the terminal webhook and drops the
    staged input only after this returns (`internal_views.FinalizeView.post`),
    and a retried finalize reports `finalized: False`. An exception raised here
    would lose the customer's webhook permanently rather than merely losing a
    read-back coordinate.
    """
    # `hitl_pushed=False` is an outcome; only an empty value means "nothing".
    fields = {k: v for k, v in fields.items() if v not in ("", None)}
    if not fields:
        return
    try:
        AgentKVJob.objects.filter(id=job.id).update(**fields)
        for name, value in fields.items():
            setattr(job, name, value)
    except Exception:
        logger.exception(
            "agentic-extract: job %s could not record %s; the push outcome "
            "itself stands",
            job.id,
            sorted(fields),
        )


def _not_pushed(job, reason: str) -> bool:
    """Record why a due review copy does not exist, on the row and in the log.

    Always False, the caller's own answer.
    """
    decision = f"{NOT_PUSHED_PREFIX}{reason}"[:_DECISION_MAX]
    _record(job, hitl_pushed=False, hitl_push_decision=decision)
    try:
        with transaction.atomic():
            # The lock `mark_files_purged` takes, so a purge cannot leave this
            # line behind.
            if (
                AgentKVJob.objects.select_for_update()
                .filter(id=job.id, files_purged=False)
                .exists()
            ):
                AgentKVJobLog.objects.create(
                    job_id=job.id,
                    event_time=timezone.now(),
                    level=JobLogLevel.WARN.value,
                    message=decision,
                )
    except Exception:
        logger.exception("agentic-extract: job %s could not log its push", job.id)
    return False


def _rules_decision(plugin, job, result: dict | None) -> tuple[bool, str]:
    """Whether `job`'s rules select it for review, and why.

    **Fails OPEN.** An unexpected failure in the gate pushes the job: a
    reviewer seeing a document they did not need to see is recoverable, and a
    document that needed review and never arrived is not. (A malformed
    `rule_json` is different -- that is the caller's own input and the
    evaluator answers for it there, per its documented semantics.)
    """
    try:
        # Read INSIDE the guard, along with the call: the row was loaded by
        # the finalize request, and a surprise from a deferred or broken
        # attribute must not escape past the terminal webhook the caller
        # queues after this returns.
        rules = job.hitl_rules
        if not rules:
            return True, ""
        selected, reason = plugin.should_push_record(
            rules=rules, result=result or {}, source_id=str(job.id)
        )
        # Inside the guard with the rest: `bool()` and `str()` are not total
        # -- a return value whose `__bool__` or `__str__` raises would escape
        # past the terminal webhook, which is the one thing this function
        # exists to prevent.
        chose = bool(selected)
        text = str(reason or "")[:_DECISION_MAX]
        # Rules were carried -- the `not rules` case returned above -- so an
        # empty reason must still record SOMETHING: `_record` drops falsy
        # fields, and an absent decision is documented as "no rules were
        # sent". The fallbacks carry the prefixes §3d tells callers to decode
        # by. The paired evaluator always prefixes its reason, so this is a
        # seam guard for a review app older than the gate.
        if not text:
            text = MATCHED_NO_REASON if chose else NO_MATCH_NO_REASON
        return chose, text
    except Exception as exc:
        seen = (type(exc).__name__, str(exc)[:120])
        if seen not in _EVAL_FAILED_LOGGED and len(_EVAL_FAILED_LOGGED) < _SUPPRESS_MAX:
            _EVAL_FAILED_LOGGED.add(seen)
            logger.exception(
                "agentic-extract: job %s carried review rules that could not "
                "be evaluated; pushing it rather than dropping the review "
                "copy. Further identical failures are logged at WARNING.",
                job.id,
            )
        else:
            logger.warning(
                "agentic-extract: job %s rules evaluation failed again (%s); "
                "pushed anyway",
                job.id,
                exc,
            )
        return True, "rules could not be evaluated; pushed anyway"


_SAME_AS_RESULT = object()


def push_completed_job(
    job,
    result: dict | None,
    *,
    review_text: str | None = None,
    rules_result=_SAME_AS_RESULT,
    extractor_label: str | None = None,
) -> bool:
    """Push ``job``'s extraction to the queue it named. Returns whether it went.

    Called once per job, by the finalize request that WON the terminal guard --
    `FinalizeView._complete` only reports `finalized` to that one request, so a
    duplicate or retried finalize cannot enqueue a second review copy.

    `result` is the extraction as the caller would read it. It is passed in
    rather than re-read from storage because the finalize path already holds
    it, and a second read could race the TTL cleanup that may purge it.
    `review_text` is the OCR text for Raw View (see `pop_review_text`).

    A multi-extractor job (`agent_kv.multi.roll_up`) passes `result` keyed by
    extractor, which is what the reviewer should see, and `rules_result` as
    the one result the rules can address -- `conditions` match `kv`'s per-key
    audit entries, which sit one level down in the keyed form. It also
    passes `extractor_label`, since the parent's own `extractor` is `multi`.
    """
    queue = (job.hitl_queue_name or "").strip()
    packet = (getattr(job, "hitl_packet_id", "") or "").strip()
    if not queue and not packet:
        return False

    if not settings.AGENT_KV_HITL_ENABLED:
        # Reachable only if the flag was turned off between submit and
        # finalize: the submit serializer refuses the field outright while it
        # is off. Worth a line rather than a silent drop, because the caller
        # was promised a review by a 202 that validated.
        logger.warning(
            "agentic-extract: job %s named review queue %r / packet %r but HITL "
            "is disabled; no review record was created",
            job.id,
            queue,
            packet,
        )
        return _not_pushed(job, "human review is turned off on this deployment")

    plugin = _review_plugin()
    if plugin is None:
        if "missing" not in _MISSING_LOGGED:
            _MISSING_LOGGED.add("missing")
            logger.error(
                "agentic-extract: review queue %r / packet %r was requested but "
                "the manual review app is not installed on this deployment. "
                "Submits are gated on AGENT_KV_HITL_ENABLED, so this is a "
                "misconfiguration: the flag is on and the app is absent. "
                "Logged once per process.",
                queue,
                packet,
            )
        return _not_pushed(job, "human review is not installed on this deployment")

    if rules_result is _SAME_AS_RESULT:
        rules_result = result
    packet_kwarg = _packet_kwarg(job)
    if packet_kwarg is None:
        # The app cannot route a packet. With a queue to fall back on the
        # record still exists and is findable by queue name, which is the
        # recoverable half of the trade this module always takes; with no
        # queue there is nowhere to put it at all.
        if "packet" not in _MISSING_LOGGED:
            _MISSING_LOGGED.add("packet")
            logger.error(
                "agentic-extract: a review packet was named but this "
                "deployment's review app cannot route one. Logged once per "
                "process."
            )
        if not queue:
            logger.error(
                "agentic-extract: job %s named review packet %r and no queue, "
                "and this deployment's review app cannot route a packet; no "
                "review record was created",
                job.id,
                packet,
            )
            # The decision text, not just `hitl_pushed=False`. A validated
            # 202 promised this caller a review; with the packet unroutable
            # and no queue to fall back on there is no review record anywhere,
            # and `hitl_pushed=False` alone is indistinguishable from rules
            # having declined the job. The text is the only thing that tells
            # them which happened, and it is what `GET /{job_id}` surfaces.
            return _not_pushed(
                job,
                f"packet {packet!r} could not be routed by this deployment's "
                "review app, and no queue was named to fall back on",
            )
        logger.warning(
            "agentic-extract: job %s named review packet %r; pushing it to "
            "queue %r instead, which this deployment can route",
            job.id,
            packet,
            queue,
        )
        packet_kwarg = {}
        # Recorded, not only logged. The sibling branch above (no queue to fall
        # back on) writes its reason onto the row, and this one wrote nothing --
        # so a caller who named a packet and got `hitl_pushed: true` had no way
        # to learn their packet had been dropped and the job routed somewhere
        # else. The log line is gone by the time they ask, and this is the only
        # durable record of what governed the push.
        packet_fallback = (
            f"packet {packet!r} could not be routed by this deployment's "
            f"review app; fell back to queue {queue!r}"
        )
    else:
        packet_fallback = ""

    if packet_kwarg:
        # Unconditional: no rules were resolved beside a packet (the resolver
        # drops them) so there is nothing to consult, and `_rules_decision`
        # would read `job.hitl_rules` as "no rules" and answer True anyway --
        # with an empty reason that says nothing about why this was reviewed.
        selected, decision = True, PACKET_REASON
    else:
        selected, decision = _rules_decision(plugin, job, rules_result)
    if packet_fallback:
        # Prefixed, so the fallback survives whichever branch above decided.
        # `_record` filters falsy reasons, and `_rules_decision` can legitimately
        # return an empty one when no rules were carried -- which is exactly the
        # case a dropped packet produces, so appending to it would discard this.
        decision = f"{packet_fallback}. {decision}" if decision else packet_fallback
        # Truncated after the prefix, not only inside `_rules_decision`: an
        # over-long value makes `_record` drop the whole UPDATE, `hitl_pushed`
        # included, so a job that WAS pushed reads as never attempted. Cut from
        # the right -- the prefix is what a caller can learn nowhere else.
        decision = decision[:_DECISION_MAX]
    if not selected:
        # INFO, not WARNING: a rule declining a job is the feature working.
        # The reason is stored as well, because the log line is gone by the
        # time a caller asks why their document was not reviewed.
        logger.info(
            "agentic-extract: job %s was not pushed to review queue %r -- %s",
            job.id,
            queue,
            decision,
        )
        # No fallback needed: reaching here means rules were carried and
        # declined the job, and `_rules_decision` guarantees a non-empty
        # reason in that case. An empty one would be dropped by `_record`'s
        # falsy filter and read as "no rules were sent", which is why the
        # guarantee is made there rather than patched here.
        _record(job, hitl_push_decision=decision, hitl_pushed=False)
        return False

    try:
        pushed = plugin.enqueue_api_record(
            **packet_kwarg,
            **_ttl_kwarg(job),
            **_reason_kwarg(decision),
            **_extracted_text_kwarg(job, review_text),
            organization_id=job.organization.organization_id,
            # Empty for a caller who named a packet and no queue: the packet
            # is the destination then, and the review app routes on it. Sent
            # anyway rather than omitted, because it is a required parameter
            # of the entry point and an omission would be a `TypeError` inside
            # the push -- which this module reads as a failed push and drops
            # the review copy over.
            hitl_queue_name=queue,
            # The approved-results reader REQUIRES `file` and `status`, and
            # rejects the record after it has already dequeued it -- on Postgres
            # that is an unrecoverable loss. Only this side can supply them.
            document_name=_document_name(job),
            job_status=(job.status or "").lower(),
            queue_type=HITL_QUEUE_TYPE_API,
            source_id=str(job.id),
            document_data=result or {},
            **_file_content_kwarg(job),
            metadata={
                "source": "agentic-extract",
                "extractor": extractor_label or job.extractor,
                # A bulk download carries no `execution_id`, and file names
                # repeat.
                "job_id": str(job.id),
                # Which key submitted this. Every key in an organisation shares
                # one reserved workflow, so the queue class cannot tell them
                # apart -- and per-key review rules make "which key sent this?"
                # a question a reviewer or an auditor will actually ask.
                "agent_kv_key_id": str(job.api_key_id) if job.api_key_id else "",
                # The caller's own data, so a reviewer sees the context the
                # extraction was requested with.
                "custom_data": job.custom_data or {},
                "tags": job.tags or [],
            },
        )
    except Exception:
        # Never fails the job -- see the module docstring. The queue name is in
        # the message because it is what a requeue needs.
        logger.exception(
            "agentic-extract: failed to push job %s to review queue %r / packet "
            "%r; the extraction itself is stored and served normally",
            job.id,
            queue,
            packet,
        )
        # Not the exception's text, which is not written for the caller.
        if packet_kwarg:
            return _not_pushed(
                job,
                f"packet {packet!r} did not take the document. Check that the "
                "packet exists and still accepts documents",
            )
        return _not_pushed(job, f"the push to review queue {queue!r} failed")

    # One UPDATE for both: the queue class is the coordinate a caller reads the
    # review back by, and the decision is why this job has one at all. Written
    # together because they are learned together and the row is already written.
    # `isinstance` rather than `pushed or {}`: the argument is evaluated in
    # THIS frame, outside `_record`'s guard, so a truthy non-dict return would
    # raise past the one place in this module that must not raise.
    returned = pushed if isinstance(pushed, dict) else {}
    # A packet push returning no queue class is expected rather than a fault:
    # the packet IS the read-back coordinate and the caller already holds it,
    # so complaining would be one ERROR per packet push.
    if not returned.get("queue_class") and not packet_kwarg:
        # The push succeeded and the caller has no coordinate to read it back
        # by -- the one outcome a reader cannot tell from the stored fields
        # alone, since an empty class is dropped by `_record`'s falsy filter.
        #
        # First time per queue at ERROR, then WARNING: a review app that
        # returns no class returns none for every job, so an unguarded ERROR
        # here is one Sentry event per finalize -- the fault
        # `_MISSING_LOGGED` exists for. Downgraded rather than suppressed,
        # because unlike that one this line names the job, and dropping it
        # entirely leaves jobs 2..N with no record of the outcome anywhere.
        first = queue not in _NO_CLASS_LOGGED and len(_NO_CLASS_LOGGED) < _SUPPRESS_MAX
        if first:
            _NO_CLASS_LOGGED.add(queue)
        logger.log(
            logging.ERROR if first else logging.WARNING,
            "agentic-extract: job %s was pushed to review queue %r but the "
            "review app returned no queue class; the review copy exists and "
            "must be read back by queue name",
            job.id,
            queue,
        )
    _record(
        job,
        hitl_queue_class=returned.get("queue_class") or "",
        # Not `decision or <fallback>`: a job that sent NO rules legitimately
        # has an empty decision, and the API documents an absent field as
        # exactly that. The empty-reason fallback belongs where "rules were
        # carried" is known, which is `_rules_decision`.
        hitl_push_decision=decision,
        hitl_pushed=True,
    )

    logger.info(
        "agentic-extract: job %s pushed to review queue %r%s",
        job.id,
        queue,
        f" -- {decision}" if decision else "",
    )
    return True
