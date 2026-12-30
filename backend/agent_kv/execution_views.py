import logging
import time
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.http import QueryDict
from django.utils import timezone
from plugins import get_plugin
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from agent_kv import job_log, multi, page_cap, presigned, queueing, result_shape
from agent_kv.constants import (
    KV_SCHEMA_CAPS,
    LLM_WHISPERER_ADAPTER_ID,
    MULTI_EXTRACTOR_NAME,
    STAGE_NAMES_BY_EXTRACTOR,
    TABLE_EXTRACTOR_NAME,
    V1_EXTRACTOR_NAME,
)
from agent_kv.dispatch import DispatchError, dispatch_cancelled_webhook, dispatch_job
from agent_kv.exceptions import (
    ConcurrencyLimited,
    EngineUnavailable,
    JobNotFound,
    KeyRateLimited,
    LimiterUnavailable,
    PlatformModelsUnavailable,
    PlatformPagesExhausted,
    QueueFull,
    SubscriptionGateUnavailable,
)
from agent_kv.execution_serializers import (
    _ADAPTERS_SERIALIZERS,
    SubmitSerializer,
    UploadRefused,
    _never_selects_on_table,
    named_by_content,
    page_counts,
    validated_upload,
)
from agent_kv.execution_views_result import result_payload
from agent_kv.hitl_config import resolve as resolve_hitl
from agent_kv.key_validator import AgentKVKeyValidator
from agent_kv.models import AgentKVJob, AgentKVJobLog, JobStatus
from agent_kv.openapi_schema import (
    BATCH_STATUS_SCHEMA,
    CANCEL_SCHEMA,
    LOGS_SCHEMA,
    RESULT_SCHEMA,
    STATUS_SCHEMA,
    SUBMIT_SCHEMA,
)
from agent_kv.page_ledger import (
    free_trial_adapter_ids,
    funding_of,
    is_platform_funded,
)
from agent_kv.platform_models import echo_adapters, resolve_kv_adapters
from agent_kv.queueing import (
    promote_after_release,
    queue_has_room,
    queued_ahead_of,
)
from agent_kv.rate_limiter import AgentKVConcurrencyLimiter, check_key_rate
from agent_kv.storage import delete_job_files, document_name, stage_input
from unstract.agent_kv_schema.compile import SchemaError, compile_schema

logger = logging.getLogger(__name__)


def _get_job(agent_kv_key, job_id):
    """Org-scoped lookup used by every job-scoped endpoint (spec §5.4).

    Unknown job_id and a job that belongs to a different org must be
    indistinguishable to the caller, so both funnel through the same
    ``DoesNotExist`` -> ``JobNotFound`` (404) path.

    ``parent__isnull=True``: the child jobs of a multi-extractor job are an
    implementation detail the caller is never given an id for, and their rows
    must not become a second way to read, cancel or delete one extractor of a
    job behind the parent's back. A child id is a 404 like any unknown id.
    """
    try:
        return AgentKVJob.objects.get(
            id=job_id,
            organization_id=agent_kv_key.organization_id,
            parent__isnull=True,
        )
    except AgentKVJob.DoesNotExist:
        raise JobNotFound()


def _matches_queued(job) -> bool:
    """Does this row satisfy `queueing.QUEUED`?

    Evaluated against that dict so the status document and the promoter cannot
    disagree about what "waiting for a slot" means. Field lookups only -- every
    key in QUEUED is a column on this row, so this needs no query.
    """
    from agent_kv import queueing

    for lookup, expected in queueing.QUEUED.items():
        field, _, suffix = lookup.partition("__")
        value = getattr(job, field)
        if suffix == "isnull":
            if (value is None) is not expected:
                return False
        elif value != expected:
            return False
    return True


def _status_document(job) -> dict:
    """Build the status document per spec §7.2."""
    if job.is_multi:
        return _multi_status_document(job)
    stages_json = job.stages or {}
    # `.get`, not a subscript. No row can hold an out-of-dict value today (the
    # sole creation site is serializer-validated and the migration backfills
    # "kv"), but a RETIRED extractor name with surviving rows would 500 every
    # `GET status` for those jobs while `GET result` kept working -- the result
    # payload keys by `job.extractor` without consulting this table at all. An
    # empty stage list degrades to "no stages reported", which is honest for an
    # extractor this build no longer knows how to describe.
    stage_names = STAGE_NAMES_BY_EXTRACTOR.get(job.extractor)
    if stage_names is None:
        logger.warning(
            "agent-kv job %s ran extractor %r, which has no stage list in "
            "STAGE_NAMES_BY_EXTRACTOR; reporting an empty stage array",
            job.id,
            job.extractor,
        )
        stage_names = []
    doc = _job_level_fields(job)
    # Stage names are extractor-specific (`qa`/`challenge`/`codegen` mean
    # nothing to the table extractor) and they ARE returned to clients, so
    # they are wire format and namespaced with everything else.
    doc["extractors"] = {
        job.extractor: {
            "stage": job.stage,
            "stages": [
                {"name": name, **stages_json[name]}
                for name in stage_names
                if name in stages_json
            ],
        }
    }
    # Which adapters this run spent, by role. Reported because the caller
    # chose them and is paying for them: a run naming the wrong `llm` id
    # produces a correct-looking result at a different price, and without
    # this the only record is in `usage_v2`, which the caller cannot read.
    # `{}` only for a job predating the field. A platform model is shown by
    # its configured display name rather than its internal id.
    doc["adapters"] = echo_adapters(
        job.adapters or {}, settings.AGENT_KV_PLATFORM_MODEL_LABELS
    )
    return doc


def _multi_status_document(job) -> dict:
    """The status document for the parent of a multi-extractor job.

    The single-extractor document, with two differences. Each extractor's block
    carries its own ``status``, ``adapters`` and (when it failed) ``error`` --
    the extractors run independently, so one can be done while another is
    still running. And there is no top-level ``adapters``: the language models
    may differ per extractor, so a single role->id map cannot describe the job.
    """
    doc = _job_level_fields(job)
    doc["extractors"] = multi.status_extractors(multi.children_of(job))
    return doc


def _job_level_fields(job) -> dict:
    """Everything in the status document that describes the job, not an extractor."""
    doc = {
        "job_id": str(job.id),
        # The JOB's state, not an extractor's: a job is not complete until every
        # extractor is, so this stays top level (spec §7.2).
        "status": job.status.lower(),
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "started_at": job.dispatched_at.isoformat() if job.dispatched_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "pages_total": job.pages_total,
        # The 202 says whether a job queued; this is the only place a caller
        # can see it AFTERWARDS. Without it a 32-file batch against a ceiling
        # of 5 shows 27 entries reading `pending` with no way to tell "waiting
        # for a slot, progressing" from "accepted and stuck" -- for the whole
        # AGENT_KV_MAX_QUEUE_WAIT_SECONDS before they turn into FAILED.
        #
        # Derived from the row rather than stored, and READ OUT of
        # `queueing.QUEUED` rather than spelled again here -- a fourth spelling
        # is how one of them drifts, which that module says outright.
        "queued": _matches_queued(job),
    }
    # Echoed back because `custom_data` was accepted-and-ignored before this: a
    # caller had no way to confirm the API had received what they sent, let
    # alone that it had been substituted into the instructions. Omitted
    # entirely for a job that sent none, so a caller who does not use the
    # feature sees the document they saw before it existed.
    if job.custom_data:
        doc["custom_data"] = job.custom_data
    # Only when a queue was named: its absence is the honest statement that
    # this job has nothing to do with review.
    if job.hitl_queue_name:
        doc["hitl_queue_name"] = job.hitl_queue_name
    if job.hitl_packet_id:
        doc["hitl_packet_id"] = job.hitl_packet_id
    # Only once a push has actually landed: it is the `{class}` the
    # approved-results endpoint needs, and before that there is nothing to read.
    if job.hitl_queue_class:
        doc["hitl_queue_class"] = job.hitl_queue_class
    # Only for a job that carried rules, so naming a queue alone gives the
    # document it gave before rules existed. Its text says which way the
    # decision went -- see `docs/agent-kv-api.md` §3d.
    if job.hitl_push_decision:
        doc["hitl_push_decision"] = job.hitl_push_decision
    # Whether the job is in its review queue; absent until a push was tried.
    if job.hitl_pushed is not None:
        doc["hitl_pushed"] = job.hitl_pushed
    if job.status == JobStatus.FAILED:
        doc["error"] = job.error
    return doc


def _never_dispatched(job) -> bool:
    """True when this job never reached an executor, so no callback will come.

    **Re-read from the database, not from the in-memory row.** The row the
    cancel path holds was fetched BEFORE `mark_terminal`, and a dispatch can
    complete inside that gap:

        cancel reads the row  -> PENDING, dispatched_at=NULL
        dispatch_job          -> passes its own terminal re-read, enqueues,
                                 writes dispatched_at and DISPATCHED
        cancel's mark_terminal-> wins (DISPATCHED is not terminal)
        _never_dispatched     -> True on the STALE row

    which releases the slot while the executor is running and billing. That is
    a smaller version of the original over-release bug this narrowing was
    written to fix, reintroduced by trusting the pre-cancel snapshot.

    TWO durable markers are consulted, and `status` is not one of them. By the
    time this runs the cancel has already rewritten `status` to CANCELLED, so
    the original `status == PENDING` test could only ever be answered from the
    stale object -- which is what made it unsafe to keep. But dropping it
    outright (the first cut of this fix) lost a case it had been covering:

    * `dispatched_at` -- written by post-enqueue bookkeeping.
    * `stage` -- written by `StageReportView` on the executor's FIRST progress
      report, which also promotes PENDING/DISPATCHED to RUNNING
      (`internal_views.py:152-156`). The cancel never touches it.

    The second is load-bearing because the bookkeeping can legitimately fail:
    `dispatch_job` wraps `_record_dispatch` in a try/except precisely so a
    failure there cannot be reported as a failed dispatch (the task is already
    queued). A job can therefore be RUNNING, with an executor spending money,
    while `dispatched_at` is still NULL -- and the stage report is the only
    thing that recorded it. Checking `dispatched_at` alone released that slot;
    the old `status == PENDING` arm had been catching it by accident, off the
    stale row.

    So: no executor can exist only if NEITHER marker is set, read fresh.

    **Residual window, stated rather than papered over.** A cancel landing
    between the enqueue and the first of either write still sees both unset and
    still releases early. Bounded and self-correcting: one extra concurrent slot
    for the remainder of that one run, after which the executor's finalize
    releases again (`release` is an idempotent zrem). Closing it completely
    means stamping a dispatch-intent marker before the enqueue, which changes
    what `dispatched_at` means to both sweep phases -- a larger change than the
    residue warrants.
    """
    return not (
        AgentKVJob.objects.filter(id=job.id)
        .exclude(dispatched_at__isnull=True, stage="")
        .exists()
    )


def _queue_full_message(depth_bound: int) -> str:
    """The depth refusal, named by the bound that actually applied.

    `depth_bound`, not `settings.AGENT_KV_MAX_QUEUED_PER_ORG`: the gate is this
    organisation's DERIVED bound, which a rate-limit row may have moved, and
    quoting the installation default contradicted the refusal the caller had
    just received. Shared by the two places that refuse on depth, so they
    cannot drift into naming different numbers for one bound.
    """
    return (
        f"This organisation already has {depth_bound} jobs waiting for a "
        f"concurrency slot; retry once some have run"
    )


def _abandon_job(job, org_id: str, message: str, *, job_saved: bool) -> None:
    """Shared cleanup for any post-acquire submit failure (spec §5.3/§5.4).

    Always releases the concurrency slot acquired earlier in the request.
    Only calls ``mark_terminal`` when a job row may actually exist — calling
    it against a job_id with no row is harmless (the guarded UPDATE just
    matches zero rows), but ``job_saved`` keeps the write guard's intent
    (only terminalize rows that exist) obvious at the call site.

    Not the queued admission refusal, which holds no slot and must lose a race
    to a promoter rather than release one: see `_accept_one_file`.

    The single entry point for post-acquire submit cleanup, and deliberately
    cleanup only: a multi-file submit owes the same cleanup for one failed file
    while still answering 202 for the files that were accepted, so the message
    goes into that file's entry in the batch body rather than into a response.
    The one path that still answers 500 builds that body itself.
    """
    # Release FIRST, and contain the status write below: a failure there must
    # cost neither the slot (held for `SLOT_TTL_SECONDS`, 6h) nor the rest of
    # the batch. `release` is itself non-raising (`rate_limiter` logs and
    # swallows).
    AgentKVConcurrencyLimiter.release(org_id, str(job.id))
    if job_saved:
        try:
            AgentKVJob.mark_terminal(
                job.id, job.organization_id, JobStatus.FAILED, error=message
            )
        except Exception:
            # Contained, not propagated: this is already the failure path, the
            # slot is back, and the sweep reconciles a row left non-terminal.
            # Propagating would lose the rest of the batch to clean up one row.
            logger.exception(
                "agent-kv could not terminalize job %s after a submit failure; "
                "the sweep will reconcile it",
                job.id,
            )
    # Drain one, as cancel, DELETE and finalize do after THEIR release. This was
    # the only release in the module with no promotion after it: the row is
    # reconciled by the sweep, but the QUEUE was not, and promotion is driven
    # only by releases and the sweep. An organisation whose last in-flight job
    # abandoned here was left with free capacity, a queued backlog, and no
    # further release event to trigger one -- and the sweep is not scheduled in
    # this repo, so on a self-hosted install that is permanent.
    #
    # Idempotent, non-raising, and a single no-op query when capacity really is
    # exhausted -- the same argument the queued-submit site makes.
    promote_after_release(job.organization_id)


def _subscription_denial(plugin, agent_kv_key, request) -> Response | None:
    """Subscription admission (§6.6), or ``None`` when the org may proceed.

    A submit dispatches paid work, so it is gated exactly as an API deployment
    execute is -- same policy, same 402 bodies -- via the cloud plugin's gate,
    which calls the very ``SubscriptionHelper`` that cloud's
    ``SubscriptionMiddleware`` calls.

    Why here and not in that middleware: it resolves the org from the URL
    (``/deployment/api/{org_name}/...``). Agent-KV's URL carries no org segment
    -- the org is inside the Bearer key -- so the middleware's
    ``get_organization_id`` returns None for these requests, finds no
    subscription row, and admits every one of them. The view is the first point
    where the org is actually known.

    **Once per request, not once per file, and that is deliberate.** A batch
    submits N billable jobs, so the obvious reading is that the gate owes N
    checks -- but what it checks is the organisation's SUBSCRIPTION:
    ``get_subscription`` reads one row and ``verify_subscription`` tests
    ``is_active`` / ``is_paid`` / ``end_date`` against it. There is no counter,
    nothing is consumed, and quota admission is not wired at all (the gate
    itself logs that against UN-4216). So the second through thirty-second
    calls would hit the database for an answer identical to the first and
    change no outcome. If quota admission ever does land, THAT is the point at
    which this needs a per-file unit -- and it will need a count, not a
    repeated boolean.

    ``organization.organization_id`` is the org SLUG -- the CharField
    ``Subscription.organization_id`` is keyed on, and what the deployment URL
    supplies as ``org_name``. NOT ``agent_kv_key.organization_id``, which is the
    Organization FK primary key: that matches no row, and the shared policy
    reads "no row" as "nothing to enforce", so the gate would silently admit
    everything while looking correctly wired.

    **Fails closed when the plugin exposes no gate.** This used to return None
    -- admit -- to tolerate a cloud build predating the gate. But the admitted
    request dispatches billable LLM and OCR work, and this route's URL carries
    no org segment, so ``SubscriptionMiddleware`` cannot catch it downstream
    either: a mixed deploy (this backend against a pre-gate cloud image) would
    run unmetered paid work with nothing anywhere enforcing entitlement.

    Refusing instead is the conservative read of a deployment that can spend
    money but cannot check whether it may. It surfaces as a 503 naming the
    cause, not a 402 -- the subscription was never evaluated, and reporting it
    as denied would send an operator to the billing system for what is an
    image-pairing problem.

    Raises:
        SubscriptionGateUnavailable: the engine plugin is installed but exposes
            no ``service_class``.
    """
    gate_factory = plugin.get("service_class")
    if not gate_factory:
        logger.error(
            "agent-kv: engine plugin exposes no subscription gate; refusing the "
            "submit rather than dispatching billable work unmetered"
        )
        raise SubscriptionGateUnavailable()
    return gate_factory().check(agent_kv_key.organization.organization_id, request)


#: What the caller is told when staging or the row insert failed.
_NOT_ACCEPTED = "Job could not be accepted; nothing was billed."
#: What the caller is told when the row landed but the enqueue failed.
_NOT_DISPATCHED = "Job could not be dispatched; nothing was billed."


def _dispatch_or_abandon(job, org_id: str, entry: dict, options: dict) -> str | None:
    """Dispatch the job, or clean up and return the error. ``None`` means sent.

    Both failure paths terminalize the job and release the concurrency slot.
    The bare ``except`` is belt-and-braces: ``dispatch_job`` wraps its own
    internal failures as ``DispatchError``, but nothing here may rely on that
    alone -- any other exception must still terminalize and release rather than
    escape as an unhandled 500 with the slot still held.
    """
    try:
        enqueued = dispatch_job(
            job,
            extractor=entry["name"],
            schema=entry["keys"],
            options=options,
            adapters=entry.get("adapters") or {},
            custom_data=job.custom_data,
        )
    except DispatchError:
        logger.exception("agent-kv dispatch failed for job %s", job.id)
    except Exception:
        logger.exception("agent-kv dispatch raised unexpectedly for job %s", job.id)
    else:
        # `False` is a cancel that landed between `job.save()` and the enqueue.
        # Deliberately NOT abandoned: the cancel owns that row and has already
        # released the slot, having seen a never-dispatched row -- unlike the
        # promoter, whose claim stamps `dispatched_at` first and so must
        # release the slot itself. Abandoning here would overwrite the caller's
        # cancel with a dispatch error it did not cause.
        if not enqueued:
            logger.info(
                "agent-kv: job %s was terminalized before its enqueue; "
                "nothing was dispatched or billed",
                job.id,
            )
        return None
    _abandon_job(job, org_id, _NOT_DISPATCHED, job_saved=True)
    return _NOT_DISPATCHED


def _rate_refusal(decision) -> KeyRateLimited | LimiterUnavailable:
    """The 429 a refused per-key rate check should raise.

    Both are 429, and that is the whole reason this exists: a caller over
    their own minute should wait out the window, while a caller refused by an
    unreachable limiter is looking at a degraded deployment. The status cannot
    tell them apart, so the error code does.
    """
    if decision.limit_type == "unavailable":
        return LimiterUnavailable("Request rate limiter unavailable")
    return KeyRateLimited(retry_after=decision.retry_after)


def _sync_wait_response(job, wait: float, shape=None) -> Response | None:
    """Poll until the job is terminal or ``wait`` elapses (§7.1 sync mode).

    Returns the result payload if it terminalized in time, else ``None`` so
    the caller falls through to the normal 202 handshake.

    ``shape`` is read from the SUBMIT request's query string, because these
    flags describe the result representation rather than the job -- the same
    `?include_metadata=false` works here and on the result endpoint, and
    neither is recorded on the row.
    """
    if not wait:
        return None
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        job.refresh_from_db()
        if job.status in AgentKVJob.TERMINAL:
            # A concurrent `DELETE /api/v1/agentic-extract/{job_id}` while this request is
            # still waiting purges the job, and this is the second reader of a
            # stored result -- so it owes the same answer `JobResultView` gives
            # a purged job, for the same reason. Without it, the one caller who
            # cannot poll (they are still holding the submit open) is the one
            # caller who could still be handed data they asked to have
            # destroyed.
            if job.files_purged:
                raise JobNotFound()
            from agent_kv.execution_views_result import result_payload

            return Response(result_payload(job, shape), status=200)
        time.sleep(1)
    return None


def _shallow_mutable(source):
    """A mutable copy of the request data that does NOT copy the uploads.

    `QueryDict.copy()` is `__deepcopy__` (Django's own one-line definition),
    and an upload above `FILE_UPLOAD_MAX_MEMORY_SIZE` -- 2.5 MB by default --
    is a `TemporaryUploadedFile` whose handle is a `BufferedRandom`. Deep
    copying one raises `TypeError: cannot pickle 'BufferedRandom' instances`,
    so every submit over 2.5 MB died as a 500 before validation ran, on an
    endpoint that advertises `AGENT_KV_MAX_FILE_SIZE_MB` = 50 (Greptile P1).

    `setlist` per key rather than `dict(source)`, because `tags` is a
    `ListField`: flattening a QueryDict to a plain dict keeps only the last
    value of a repeated form field, which would silently drop every tag but
    one. The values -- including the upload objects -- are carried by
    reference, which is the point.

    A non-form request (no `getlist`) is already a plain mutable dict of
    JSON-decoded values with nothing to preserve, so it is simply shallow
    copied.
    """
    if not hasattr(source, "getlist"):
        return dict(source)
    data = QueryDict(mutable=True)
    for key in source:
        data.setlist(key, source.getlist(key))
    return data


def _request_data_with_extractors_inlined(request):
    """A mutable copy of the request data with a file-part `extractors` read in.

    Split out of ``SubmitView.post`` for sonar S3776 (the method was at
    cognitive complexity 20 against a limit of 15); the behaviour is unchanged.

    Bounded read, which is the point. The size cap lives in
    ``validate_extractors``, i.e. AFTER this point -- and
    ``DATA_UPLOAD_MAX_MEMORY_SIZE`` excludes file-typed parts, so a 500 MB
    `extractors` part was materialised in full (plus up to 4x that again for
    the ``str``) before being rejected at 256 KiB. One such request per worker
    process OOMs the pod, which makes it a cheap denial of service.
    """
    data = _shallow_mutable(request.data)
    part = data.get("extractors")
    if not hasattr(part, "read"):  # not a file part (§7.1); nothing to inline
        return data
    # Read one byte past the cap: enough to know it is over without ever
    # holding more than the cap plus one.
    limit = settings.AGENT_KV_MAX_SCHEMA_BYTES
    raw = part.read(limit + 1)
    if len(raw) > limit:
        raise ValidationError({"extractors": f"extractors payload exceeds {limit} bytes"})
    try:
        # `errors="strict"`, not "replace". A latin-1 key name used to decode
        # to U+FFFD and then compile cleanly, so a malformed payload became a
        # job that ran against a schema the caller never wrote.
        data["extractors"] = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValidationError({"extractors": "extractors must be valid UTF-8"}) from None
    return data


def _discard_orphaned_input(job) -> None:
    """Delete the staged object for a submit that failed before the row landed.

    Split out of ``SubmitView.post`` for sonar S3776; behaviour unchanged.

    If ``stage_input`` succeeded and ``job.save()`` then raised, the upload
    exists with no row to carry its ref -- and ``run_ttl_cleanup`` selects
    candidates from ``AgentKVJob`` rows, so an object with no row is
    structurally unreachable by every cleanup path there is. It would sit in
    the bucket forever, holding customer data nobody can find or delete.
    """
    if not job.input_ref:
        return
    # `delete_job_files` reports which refs are confirmed gone and swallows the
    # rest -- normally the ref survives as the retry handle. Here there is no
    # row to hold it, so a delete that failed means the object is orphaned with
    # nothing anywhere pointing at it. Log the ref itself: it is the only way
    # anyone can clean it up by hand.
    try:
        cleared = delete_job_files(job)
    except Exception:
        cleared = []
        logger.exception(
            "agent-kv: staged-input cleanup raised for failed submit %s (ref=%s)",
            job.id,
            job.input_ref,
        )
    if "input_ref" not in cleared:
        logger.error(
            "agent-kv: the staged input for failed submit %s could NOT be "
            "removed and no job row exists to carry its ref -- object %s is "
            "orphaned and unreachable by TTL cleanup; remove it manually",
            job.id,
            job.input_ref,
        )


def _lookup_adapter(adapter_id, organization_id):
    """One adapter belonging to `organization_id`, or ``None``.

    **`_base_manager`, NOT `.objects`.** `AdapterInstance.objects` is an
    `AdapterInstanceModelManager`, which inherits
    `DefaultOrganizationManagerMixin.get_queryset()` -- and that filters every
    query by `UserContext.get_organization()`, a REQUEST-LOCAL thread-local the
    tenant middleware sets.

    This route is deliberately whitelisted past that middleware (the org comes
    from the Bearer key, not the URL), so the thread-local is unset here and the
    ambient filter becomes `organization=None`, matching nothing. Through
    `.objects` this gate refused EVERY submit -- including valid ones -- with
    "no such adapter in this organization".

    That is NOT the same situation as `_get_job`, and reasoning by analogy to it
    is how the defect got written: `AgentKVJob` uses `BaseModelManager`, which
    does not auto-filter, so its explicit `organization_id=` is the only filter.
    `AdapterInstance` sets a different default manager.

    `_base_manager` is Django's unfiltered manager and exists for exactly this
    -- internal lookups that must not inherit a custom default manager's
    filtering. It therefore makes the explicit `organization_id` below the ONLY
    org filter, which is why that argument is required rather than optional.

    Not fixed by setting the thread-local instead: that would silently re-scope
    every other org-managed query in the request, and `UserContext` keys on the
    org SLUG while the key carries the FK pk -- the exact confusion
    `dispatch._platform_api_key` documents shipping once already.

    A separate function so the view tests have an honest seam to patch:
    `_base_manager` is a read-only property and cannot be patched, and mocking
    `.objects` is what hid this defect in the first place. The real manager is
    exercised by `tests/test_adapter_scoping.py`.
    """
    from adapter_processor_v2.models import AdapterInstance

    return AdapterInstance._base_manager.filter(
        id=adapter_id, organization_id=organization_id
    ).first()


def _resolved_adapters(entry: dict, agent_kv_key) -> dict:
    """Confirm every adapter the caller named is THIS org's, and of the right type.

    Returns `{role: "<uuid>"}` unchanged on success -- the ids are already
    UUID-shaped and role-checked by the serializer
    (`_validated_adapter_shape`); what is added here is the half that needs a
    database and the Bearer key.

    **Defence in depth, not the only tenancy check** -- an earlier version of
    this docstring claimed it was, and was wrong. The platform service re-scopes
    every adapter lookup as `WHERE id=%s and organization_id=%s`
    (platform-service/.../helper/adapter_instance.py:28-30), against the org of
    the bearer platform key that `dispatch._platform_api_key(job)` mints from
    THIS job's org. Org A therefore cannot spend org B's credential even if this
    gate were deleted outright.

    What this gate does buy, and why it is still worth having:

    - A clean 400 naming the offending role at submit, instead of a mid-run
      `SdkError` on a job that already took a concurrency slot and billed for
      staging.
    - The two refusals the platform service does NOT make: `is_usable` (a
      frictionless org's operator-funded trial is exhausted -- it hands back the
      credentials anyway) and `is_available` (deprecated, removed from the SDK
      registry).

    It lives in the view rather than the serializer for the same reason
    `_subscription_denial` does: it needs the key. The platform's own helpers
    do not fit -- `AdapterProcessor.get_adapters_by_type` filters
    `.for_user(user)` and this path has no user (a key resolves to an
    ORGANIZATION), and `get_adapter_by_name_and_type` is not scoped at all.

    TYPE is checked too: an `X2TEXT` id accepted into the `llm` slot resolves
    fine and then fails deep in the engine as a provider error, which reads
    like a broken model rather than two swapped UUIDs.

    What this deliberately does NOT honour is per-user adapter visibility
    (`AdapterInstance` is `HasMembersMixin`, with `ResourceMembership` VIEWER
    rows). An org-scoped key has no user to evaluate it against, so a key may
    use ANY adapter in its own organization. Deliberate: a key is an
    organization-level credential, and whoever can mint one can already read
    the org's data.

    Raises:
        ValidationError: 400 at submit -- before staging, before a slot is
            taken, before anything is billed.
    """
    requested = entry.get("adapters") or {}
    if not requested:
        return {}

    _, expected_types = _ADAPTERS_SERIALIZERS[entry["name"]]
    for role, adapter_id in requested.items():
        expected = expected_types[role]
        adapter = _lookup_adapter(adapter_id, agent_kv_key.organization_id)
        if adapter is None:
            # One message for "no such adapter" and "not yours", on purpose:
            # telling them apart reveals which UUIDs exist.
            raise ValidationError(
                {"adapters": f"{role}: no such adapter in this organization"}
            )
        if adapter.adapter_type != expected.value:
            raise ValidationError(
                {
                    "adapters": (
                        f"{role}: adapter is of type '{adapter.adapter_type}', "
                        f"expected '{expected.value}'"
                    )
                }
            )
        # Trial exhaustion. `is_usable` is flipped False when a frictionlessly
        # onboarded org burns through its operator-funded sample allowance, and
        # the platform service does NOT check it -- it returns the credentials
        # regardless. So without this the IDE, workflows and Prompt Studio all
        # refuse (tool_instance_helper.py, prompt_studio_helper.py) while an
        # Agent-KV submit naming the SAME adapter id gets a 202 and runs on
        # credentials the operator is paying for and has already cut off.
        #
        # Same message those surfaces use, so an exhausted trial reads
        # identically whichever door the caller knocks on.
        if not adapter.is_usable:
            logger.error(
                "agent-kv: free usage for sample adapter %s is exhausted", adapter.id
            )
            raise ValidationError(
                {
                    "adapters": (
                        f"{role}: free usage for the configured trial adapter is "
                        "exhausted. Connect your own service account to continue: "
                        "https://docs.unstract.com/unstract_platform/setup_accounts/"
                        "whats_needed"
                    )
                }
            )
        # Highlight data comes from LLMWhisperer's line metadata and from
        # nowhere else: `enable_highlight` on that adapter sets both
        # `ADD_LINE_NOS` and `INCLUDE_LINE_CONFIDENCE` and then fetches
        # `get_highlight_data` (`sdk1/.../llm_whisperer_v2/src/helper.py`). No
        # other x2text adapter has that path, so highlight on one of them would
        # return an empty block on a job the caller asked for it on.
        #
        # Refused at submit, naming the adapter, for the same reason every
        # other gate in this function is: before staging, before a slot, before
        # anything is billed. Same rule Prompt Studio states as
        # "LLMWhisperer only".
        if (
            role == "x2text"
            and (entry.get("options") or {}).get("enable_highlight")
            and adapter.adapter_id != LLM_WHISPERER_ADAPTER_ID
        ):
            raise ValidationError(
                {
                    "options": (
                        "enable_highlight requires an LLMWhisperer x2text "
                        f"adapter; '{adapter.adapter_name}' cannot produce "
                        "highlight or confidence data"
                    )
                }
            )
        # Deprecated: removed from the SDK registry, so resolving it raises
        # `InValidAdapterId` (adapter_processor.py:120) deep inside the engine
        # and surfaces to the caller as a mid-run extraction failure on a job
        # that was already billed for staging. A 400 at submit names the cause.
        if not adapter.is_available:
            raise ValidationError(
                {
                    "adapters": (
                        f"{role}: adapter is deprecated and no longer available; "
                        "pick a current one"
                    )
                }
            )
    return requested


def _document_for(spec: dict, v: dict, batch_deadline: float | None = None) -> tuple:
    """``(upload, error)`` for one `file_specs` entry.

    An uploaded document is already here and was already gated at validation
    time, so this hands it straight back. A presigned one is fetched now and
    runs the SAME gates -- extension, size, content type read from the bytes,
    and the §6.1 page cap -- because the only difference between the two is
    when the bytes arrived, not what is allowed to be in them.

    ``spec`` is updated in place with the fetched document's page counts: they
    are what the job row records and what the status document reports, and
    there was nothing to measure until now.

    A refusal comes back as ``(upload, message)`` rather than being raised,
    with the upload still attached so the caller can drop its temporary file.
    """
    if spec["upload"] is not None:
        return spec["upload"], None
    upload = presigned.fetch(spec["url"], batch_deadline=batch_deadline)
    try:
        validated_upload(named_by_content(upload))
        spec["pages_total"], spec["pages_selected"] = page_counts(
            upload, v["page_start"], v["page_end"]
        )
    except UploadRefused as refusal:
        # Prefixed with the URL, minus its query string. In a batch this is
        # the only thing distinguishing one presigned document's refusal from
        # another's, and the index alone would not say which URL it was.
        return upload, f"{presigned.sanitized(spec['url'])}: {refusal.message}"
    return upload, None


def _refuse_over_depth(job, depth_bound: int) -> str | None:
    """Re-check the queue's depth now that `job`'s row is in it.

    The first check ran before the row existed -- see `queued_ahead_of`. The
    row is the reservation, so a refusal here costs only the upload; reserving
    before the fetch would hold a place across a `presigned` download and leak
    it on a crash.

    Returns the refusal message, "" when the job keeps its place, or None when
    a promoter dispatched it first.
    """
    ahead = queued_ahead_of(job.organization_id, job.created_at)
    if depth_bound <= 0 or ahead is None or ahead < depth_bound:
        return ""
    full = _queue_full_message(depth_bound)
    # Refuse by CLAIMING the row, and lose the race rather than win it. The row
    # has matched `queueing.QUEUED` since it was saved, so a promoter can take
    # it in this window: an unguarded refusal would ZREM the slot that promoter
    # just acquired and terminalize a row whose executor is billing.
    try:
        claimed = AgentKVJob.mark_terminal(
            job.id,
            job.organization_id,
            JobStatus.FAILED,
            error=full,
            require=queueing.QUEUED,
        )
    except Exception:
        # Contained as `_abandon_job` contains its own write: a dropped
        # connection must not abort the batch. The row may still be QUEUED and
        # a promoter may still dispatch it, so it is reported as accepted:
        # calling it refused is what gets the document extracted twice, once
        # here and once on the retry.
        logger.exception(
            "agent-kv could not refuse over-depth job %s; it stays "
            "queued and the sweep reconciles it",
            job.id,
        )
        return ""
    if not claimed:
        return None
    if job.is_multi:
        queueing.fail_undispatched_children(job, full)
    # No release: a queued job holds no slot, so the only id in the ZSET under
    # its name belongs to a promoter. Promotion is offered on, as after every
    # other refusal, because the row just left the queue.
    promote_after_release(job.organization_id)
    return full


def _job_funding(adapters: dict, organization_id) -> tuple[str, str]:
    """``(llm_funding, ocr_funding)`` for one job's resolved role map.

    A ``platform:<role>`` id is Unstract's keys; so is a free-signup adapter,
    which takes the one query this adds to a submit, and none when the map
    names no adapter UUID.
    """
    return funding_of(adapters, free_trial_adapter_ids(adapters, organization_id))


def _page_reservation(pages_total: int | None) -> int:
    """What a platform-funded job reserves under the page cap.

    The whole document, because every page is OCR'd whatever the page range
    says; 1 for a document with no page count (not a PDF). Never 0, so every
    platform-funded job is checked.
    """
    return pages_total or 1


def _admit_under_page_cap(agent_kv_key, platform_pages: int, plugin) -> None:
    """Take the organisation's page-cap lock and admit ``platform_pages``.

    Inside the caller's `transaction.atomic()`, which must also save the rows
    being admitted: the lock is held until that transaction ends, and the
    count is true only until the next submit's row lands.

    Raises:
        PlatformPagesExhausted: the pages do not fit.
        PlatformModelsUnavailable: the cap could not be checked.
    """
    page_cap.org_lock(agent_kv_key.organization_id)
    page_cap.admit(agent_kv_key.organization, platform_pages, plugin)


def _accept_one_file(
    *,
    agent_kv_key,
    org_id: str,
    v: dict,
    entry: dict,
    options: dict,
    hitl,
    spec: dict,
    batch_id,
    accepted_any: bool,
    batch_deadline: float | None = None,
    plugin: dict | None = None,
) -> dict:
    """Create, stage, slot and dispatch the job for ONE document.

    Returns ``{"job": job, "queued": bool, "error": str | None}``. On a
    non-None ``error`` the job has already been terminalized and its slot
    released, so the caller only has to report it. A page-cap refusal adds the
    refusal's ``"code"``.

    ``accepted_any`` says whether an earlier file in this request was already
    accepted, and decides what an UNUSABLE limiter does. With nothing accepted
    yet, Redis being unreachable refuses the whole request as a 429 the caller
    can retry -- the behaviour a single-file submit has always had. Once a job
    IS accepted, raising would hand the caller a 429 and no handle at all for
    work that is already dispatched and already costing money, so the rest of
    the batch fails per file instead. A page-cap refusal follows the same rule.

    ``plugin`` is the engine plugin's metadata, which carries the deployment's
    page policy. None reads as a deployment without one: a platform-funded job
    is then refused, never admitted unchecked.

    Raises:
        LimiterUnavailable: the limiter is unusable and nothing has been
            accepted.
        PlatformPagesExhausted: the job is platform-funded, does not fit under
            the organisation's page cap, and nothing has been accepted.
        PlatformModelsUnavailable: the job is platform-funded, the cap could
            not be checked, and nothing has been accepted.
    """
    job = AgentKVJob(
        api_key=agent_kv_key,
        organization_id=agent_kv_key.organization_id,
        batch_id=batch_id,
        extractor=entry["name"],
        # The gate in `post` validated these (four roles: llm, lite_llm,
        # ink_llm, x2text): each value is an org-validated adapter UUID or an
        # exact `platform:<role>` id, so what lands here is exactly what the
        # run will spend. Ids only, never `adapter_metadata`. Status echoes
        # this map through `echo_adapters` (labels for platform ids), not raw.
        adapters=entry.get("adapters") or {},
        tags=v["tags"],
        custom_data=v["custom_data"],
        hitl_queue_name=hitl.queue_name,
        hitl_packet_id=hitl.packet_id,
        hitl_rules=hitl.rules,
        hitl_ttl_hours=hitl.ttl_hours,
        webhook_url=v["webhook_url"],
        expires_at=timezone.now() + timedelta(days=settings.AGENT_KV_RESULT_TTL_DAYS),
    )

    if spec.get("error"):
        return {"job": job, "queued": False, "error": spec["error"]}

    decision = AgentKVConcurrencyLimiter.acquire_slot(org_id, str(job.id))
    # A ceiling being full no longer refuses the job -- it queues it, and a
    # promoter dispatches it when a slot frees. That is what makes a batch
    # usable at all: 32 files against a ceiling of 5 would otherwise have had
    # 27 of them refused at the door. The limiter being UNUSABLE is different
    # and still refuses: with Redis gone the promoter cannot acquire either,
    # so accepting the job would hand the caller a 202 followed by a
    # queue-timeout failure instead of a 429 they can retry.
    if not decision.acquired and decision.limit_type == "unavailable":
        unusable = "Concurrency limiter unavailable"
        if not accepted_any:
            raise LimiterUnavailable(unusable)
        return {"job": job, "queued": False, "error": unusable}

    # The rollback lever. With queueing off a full ceiling refuses the job, as
    # it did before this feature -- a retryable 429 rather than a 202 the
    # caller later finds failed on the queue-wait budget. Nothing is staged or
    # billed, and the job row is not saved.
    if not decision.acquired and not settings.AGENT_KV_QUEUEING_ENABLED:
        full = (
            "Platform is at its concurrent job limit"
            if decision.limit_type == "platform"
            else "Organisation is at its concurrent job limit"
        )
        if not accepted_any:
            raise ConcurrencyLimited(
                full,
                code=(
                    "platform_concurrency_limit_exceeded"
                    if decision.limit_type == "platform"
                    else "org_concurrency_limit_exceeded"
                ),
            )
        return {"job": job, "queued": False, "error": full}
    queued = not decision.acquired
    #: This organisation's depth bound, read by the check below and re-read by
    #: the admission check after the row lands. 0 until a queued job asks.
    depth_bound = 0

    # The queue needs a DEPTH bound, not just the per-job wait budget: nothing
    # else limited how MANY jobs wait. Accepting one is not free -- the
    # document is staged to object storage below and the schema persisted on
    # the row -- and the batch body reports 202 whatever the backlog, so this
    # refusal is the only backpressure a caller submitting in a loop gets.
    #
    # Checked HERE, on the about-to-queue path, rather than once per request:
    # a submit that gets a slot never joins the queue, so asking the database
    # for a count on every submit would be a SELECT that changes no outcome.
    if queued:
        # Still short-circuited on `queued`, deliberately: a submit that got a
        # slot never joins the queue, so asking for the count would be a SELECT
        # that changes no outcome. `test_a_job_that_gets_a_slot_is_not_charged
        # _a_depth_query` holds this.
        has_room, depth_bound = queue_has_room(job.organization_id)
        if not has_room:
            full = _queue_full_message(depth_bound)
            if not accepted_any:
                raise QueueFull(full)
            return {"job": job, "queued": False, "error": full}

    # The slot is held BEFORE the download, not after.
    #
    # The REST deployment view fetches first, but only because it already
    # holds the uploaded bytes by then and has nothing to gain from waiting;
    # `mcp_server/tools/execution.py` takes the slot first and is the ordering
    # to copy. Downloading first would let a caller pull 32 documents through
    # this worker with no claim on their organisation's capacity, which is a
    # bandwidth and memory cost with no ceiling in front of it.
    job_saved = False
    fetched = None
    try:
        upload, doc_error = _document_for(spec, v, batch_deadline)
        # Assigned BEFORE the error check: a document that was fetched and
        # then refused still has a temporary file to drop.
        fetched = upload if (spec["url"] and upload is not None) else None
        if doc_error is not None:
            _abandon_job(job, org_id, doc_error, job_saved=False)
            return {"job": job, "queued": False, "error": doc_error}
        job.pages_total = spec["pages_total"]
        # Who pays for this run's models and OCR, fixed now from the adapters
        # it will be dispatched with, and -- when any of it is Unstract -- what
        # it reserves under the organisation's page cap.
        job.llm_funding, job.ocr_funding = _job_funding(job.adapters, job.organization_id)
        platform_pages = (
            _page_reservation(job.pages_total)
            if is_platform_funded(job.llm_funding, job.ocr_funding)
            else 0
        )
        job.input_ref = stage_input(org_id, str(job.id), upload)
        # Carried over from the single-file path this loop replaced (main
        # added it there). Per FILE, not per request: each job in a batch
        # records the document it actually ran on, and a presigned fetch names
        # the object it pulled rather than the URL it came from.
        job.input_name = document_name(upload)
        if queued:
            job.dispatch_payload = queueing.payload_for(entry["keys"], options)
        if platform_pages:
            # The count and the row in ONE transaction, under the
            # organisation's lock: a concurrent submit counts this row, or
            # waits for it. The dispatch stays outside, so an organisation's
            # submits never queue behind a broker send.
            with transaction.atomic():
                _admit_under_page_cap(agent_kv_key, platform_pages, plugin)
                job.save()
        else:
            # Own models and own OCR: never capped, so today's save, with no
            # lock, no transaction and no policy.
            job.save()
        job_saved = True
    except presigned.PresignedFetchError as refusal:
        # The URL passed validation and the fetch still failed -- an expired
        # signature, a deleted object, a timeout. Reported with the reason,
        # which carries no query string, so the caller can tell a bad
        # signature from a bad document.
        logger.warning("agent-kv presigned fetch refused for job %s", job.id)
        _abandon_job(job, org_id, refusal.message, job_saved=False)
        return {"job": job, "queued": False, "error": refusal.message}
    except (PlatformPagesExhausted, PlatformModelsUnavailable) as refusal:
        # Refused inside the transaction that would have saved the row, which
        # rolled back: no row exists, so what is left to give back is the
        # staged input and the slot. Raised like the other refusals while
        # nothing in this request is accepted, else reported for this file.
        _discard_orphaned_input(job)
        message = str(refusal.detail)
        _abandon_job(job, org_id, message, job_saved=False)
        if not accepted_any:
            raise
        return {
            "job": job,
            "queued": False,
            "error": message,
            "code": refusal.detail.code,
        }
    except Exception:
        logger.exception("agent-kv staging/save failed for job %s", job.id)
        _discard_orphaned_input(job)
        _abandon_job(job, org_id, _NOT_ACCEPTED, job_saved=job_saved)
        return {"job": job, "queued": False, "error": _NOT_ACCEPTED}
    finally:
        # A document we downloaded is in a temporary file nothing else will
        # delete: it was not created by Django's upload handling, so it is not
        # in the request's cleanup. An uploaded file is the request's and is
        # left alone.
        if fetched is not None:
            fetched.close()

    # A queued job is dispatched by a promoter, not here.
    if not queued:
        error = _dispatch_or_abandon(job, org_id, entry, options)
        if error is not None:
            return {"job": job, "queued": False, "error": error}
    else:
        full = _refuse_over_depth(job, depth_bound)
        if full:
            if not accepted_any:
                raise QueueFull(full)
            return {"job": job, "queued": False, "error": full}
        if full is None:
            # A promoter got there first: dispatched and running on a slot
            # of its own, so it is accepted work.
            return {"job": job, "queued": False, "error": None}

        # Promote once now that the row exists. The slot was refused back at
        # `acquire_slot`, but the row that makes this job visible to a promoter
        # is only written above -- after a presigned fetch of up to
        # `presigned._DEADLINE_SECONDS` and a staging write. Every in-flight job
        # for the organisation can finalize inside that interval, and each
        # `promote_after_release` then finds an empty queue, so the row lands
        # QUEUED with the organisation's slots FREE and no further release event
        # coming. Promotion is driven only by releases and the sweep, and the
        # sweep is not scheduled in this repo, so the job sat until its wait
        # budget failed it hours later with the document already staged.
        #
        # Idempotent and non-raising, and the atomic claim makes a concurrent
        # promoter harmless -- so this is safe to call even when capacity really
        # is exhausted, where it is a single no-op query.
        promote_after_release(job.organization_id)

    return {"job": job, "queued": queued, "error": None}


def _job_handle(job, queued: bool) -> dict:
    """One accepted job, as the single-file 202 reports it.

    Unchanged from what this endpoint has always returned; `_batch_response`
    adds the keys a batch entry needs on top.
    """
    return {
        "job_id": str(job.id),
        # Lowercased for cross-endpoint consistency (spec §7.2) -- the 202
        # body used to leak the raw uppercase status.
        "status": job.status.lower(),
        "status_url": f"/{settings.AGENT_KV_PATH_PREFIX}/{job.id}",
        "created_at": job.created_at.isoformat(),
        # Additive, and necessary: `pending` used to mean "accepted,
        # dispatching now" and now also means "waiting for a slot". A caller
        # sizing its poll interval cannot tell those apart from the status
        # alone.
        "queued": queued,
    }


def _batch_response(outcomes: list, batch_id) -> Response:
    """The `files` form's 202, or a 500 when not one file was accepted.

    Per-item errors rather than one verdict for the whole request, because by
    the time a later file fails the earlier ones are staged and dispatched:
    there is nothing to roll back, and refusing the request wholesale would
    leave the caller with no handle for work that is already running and
    already being billed. Validation is unaffected -- a malformed request is
    still a 400 for the whole batch, before anything is staged or slotted.
    """
    jobs = [
        (
            {**_job_handle(o["job"], o["queued"]), "error": None, "code": None}
            if o["error"] is None
            else {
                "job_id": str(o["job"].id),
                "status": JobStatus.FAILED.lower(),
                "status_url": None,
                "created_at": None,
                "queued": False,
                "error": o["error"],
                # The refusal's code where it has one -- a page-cap refusal --
                # so a caller can branch per file without parsing `error`.
                "code": o.get("code"),
            }
        )
        for o in outcomes
    ]
    accepted = sum(1 for o in outcomes if o["error"] is None)
    return Response(
        {
            "batch_id": str(batch_id),
            "batch_url": f"/{settings.AGENT_KV_PATH_PREFIX}/batches/{batch_id}",
            "submitted": len(jobs),
            "accepted": accepted,
            "jobs": jobs,
        },
        status=202 if accepted else 500,
    )


@SUBMIT_SCHEMA
class SubmitView(APIView):
    authentication_classes: list = []
    permission_classes: list = []

    @AgentKVKeyValidator.validate_api_key
    def post(self, request, *args, agent_kv_key=None, **kwargs):
        plugin = get_plugin("agent_kv")
        if not plugin:
            raise EngineUnavailable()
        rate = check_key_rate(str(agent_kv_key.id))
        if not rate:
            raise _rate_refusal(rate)

        denied = _subscription_denial(plugin, agent_kv_key, request)
        if denied is not None:
            return denied

        data = _request_data_with_extractors_inlined(request)
        serializer = SubmitSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        v = serializer.validated_data
        org_id = str(agent_kv_key.organization_id)

        # Resolve the result-shaping flags HERE, with the other pre-acceptance
        # gates -- not at the `_sync_wait_response` call below. Python evaluates
        # arguments eagerly, so resolving them there ran `is_valid` AFTER the
        # document was staged, slotted, dispatched and billed: a typo'd flag
        # answered 400 for work already running, and carried no `job_id`, so a
        # single-`file` submit (which mints no batch id) was unreachable until
        # its TTL. The 400 the spec documents for this endpoint says "nothing
        # was started and nothing is billed"; now that is true.
        shape = result_shape.from_request(request)

        # Tenancy + type + usability on the named adapters, HERE and not later:
        # before the job row, before the concurrency slot, before the staging
        # write. A caller who names another org's adapter, swaps two UUIDs, or
        # points at an exhausted trial gets a 400 and is charged nothing -- the
        # same "every cap before paid work" rule the serializer's caps follow.
        #
        # Assigned back rather than discarded: `_dispatch_or_abandon` reads
        # `entry["adapters"]` to build `executor_params`, so anything this gate
        # ever normalizes (it returns the dict unchanged today) must land where
        # dispatch will see it. Discarding the return made the two paths agree
        # only by the accident of being the same dict object.
        #
        # Per extractor: each run spends its own adapter set.
        #
        # `kv` is then completed to its full four-role map: whatever the caller
        # did not name runs on platform models (or, with those off, the internal
        # `ink_llm` follows their `llm`). Every path below builds its jobs from
        # `entry["adapters"]`, so they all see the complete map.
        for entry in v["extractors"]:
            entry["adapters"] = _resolved_adapters(entry, agent_kv_key)
            if entry["name"] == V1_EXTRACTOR_NAME:
                entry["adapters"] = resolve_kv_adapters(
                    entry["adapters"],
                    platform_enabled=settings.AGENT_KV_PLATFORM_MODELS_ENABLED,
                )

        # The request is only the narrowest of three sources; the key's own
        # review configuration and the organisation default stand behind it.
        # Resolved HERE rather than at finalize so the row records what
        # governed it, and an administrator changing configuration tomorrow
        # does not retroactively change a job running today.
        hitl = resolve_hitl(
            agent_kv_key,
            requested_queue_name=v.get("hitl_queue_name", ""),
            requested_rules=v.get("hitl_rules"),
            requested_packet_id=v.get("hitl_packet_id", ""),
        )
        # Rules that can reach no queue are refused. This cannot live in the
        # submit serializer any more: a queue may come from configuration the
        # serializer cannot see, so a request carrying rules and no queue name
        # is legitimate and only the resolver knows whether it resolves.
        #
        # Reachable only for rules the REQUEST carried -- `resolve` drops
        # config-sourced rules that reach no queue and logs instead, because
        # 400ing a caller for an administrator's misconfiguration was the
        # worst defect the first review of this feature found.
        if hitl.rules and not hitl.queue_name:
            # Keyed on the field, not a bare string: `drf_standardized_errors`
            # renders a bare one with `attr: null`, which leaves a
            # form-mapping caller nothing to attach the message to. Every
            # other 400 on this endpoint carries its field name.
            raise ValidationError(
                {
                    "hitl_rules": (
                        "hitl_rules needs a review queue: name one as "
                        "hitl_queue_name, or set a default queue on this key's "
                        "review configuration"
                    )
                }
            )
        # `conditions` address per-key audit entries that `table` does not
        # produce, so on a `table`-only job they can never match. The submit
        # serializer refuses that for rules the REQUEST carried; rules that
        # came from configuration bypass it, because the serializer never saw
        # them. Re-applied here, against the RESOLVED rules, which is the
        # first point where both the rules and the extractor are known.
        #
        # Without this, an organisation default carrying conditions silently
        # turns review off for every `table` key in the org -- the outcome
        # `hitl_rules`' own module docstring says submit-time validation
        # exists to prevent.
        if hitl.rules and _never_selects_on_table(hitl.rules):
            named = {e.get("name") for e in v.get("extractors") or []}
            if TABLE_EXTRACTOR_NAME in named and V1_EXTRACTOR_NAME not in named:
                raise ValidationError(
                    {
                        "hitl_rules": (
                            f"the review rules configured for this key use "
                            f"'conditions', which '{TABLE_EXTRACTOR_NAME}' "
                            f"cannot match: it returns no per-key entries"
                        )
                    }
                )

        if len(v["extractors"]) > 1:
            # Multi-extractor and multi-file are refused TOGETHER, explicitly,
            # rather than silently picking one document. Each is sound alone;
            # their product is not designed. N files x M extractors is N
            # parents and N*M children, and every per-child slot is acquired
            # all-or-nothing at submit, so a 32-file two-extractor request
            # would ask for 64 slots in one go and refuse the whole request
            # if the 64th were missing. The response shape is undecided too:
            # `_batch_response` reports one job per file, and a multi submit
            # answers with its PARENT's id. Refused at the door, with the
            # reason, until that intersection has a design.
            if len(serializer.file_specs) > 1:
                raise ValidationError(
                    {
                        "extractors": (
                            "several extractors with several files is not "
                            "supported: submit one document per request when "
                            "naming more than one extractor"
                        )
                    }
                )
            return _accept_multi(
                agent_kv_key=agent_kv_key,
                org_id=org_id,
                v=v,
                hitl=hitl,
                spec=serializer.file_specs[0],
                # The flags this request parsed, so a multi-extractor sync
                # submit shapes its body the way a single-extractor one does.
                shape=shape,
                plugin=plugin,
            )

        # Unpack the single extractor entry into the FROZEN OSS<->cloud
        # executor_params contract (`schema` + `options`). The wire format
        # changed at the API edge only: the engine still receives exactly the
        # option names it always did, so no cloud change is required.
        #
        # Built BEFORE the slot decision, because a job that has to queue must
        # persist these -- `dispatch_job` cannot reconstruct them from the row,
        # and this request is the only place they exist. Built ONCE for the
        # whole request, not per file: `extractors` and the page range are
        # job-level, so every file in a batch runs the same schema and knobs.
        entry = v["extractors"][0]
        options = _entry_options(entry, v)

        # A batch id is minted only for the `files` form. A legacy `file`
        # submit gets no batch handle in its response, so giving its row one
        # would make `GET /batches/{id}` answer for a job whose caller was
        # never told the id.
        batched = serializer.uploads_field == "files"
        batch_id = uuid.uuid4() if batched else None

        # One budget for every presigned fetch in this submit, computed before
        # the loop so it is shared rather than restarted per file -- see
        # `presigned._BATCH_DEADLINE_SECONDS` for why the per-fetch bound alone
        # is not enough.
        batch_deadline = time.monotonic() + presigned._BATCH_DEADLINE_SECONDS

        outcomes: list[dict] = []
        for spec in serializer.file_specs:
            outcomes.append(
                _accept_one_file(
                    agent_kv_key=agent_kv_key,
                    org_id=org_id,
                    v=v,
                    entry=entry,
                    options=options,
                    hitl=hitl,
                    spec=spec,
                    batch_id=batch_id,
                    accepted_any=any(o["error"] is None for o in outcomes),
                    batch_deadline=batch_deadline,
                    # Carries the deployment's page policy.
                    plugin=plugin,
                )
            )

        if batched:
            return _batch_response(outcomes, batch_id)

        only = outcomes[0]
        if only["error"] is not None:
            # The cleanup already ran inside `_accept_one_file`; this is the
            # body a single-file submit has always answered with.
            return Response(
                {
                    "job_id": str(only["job"].id),
                    "status": JobStatus.FAILED.lower(),
                    "error": only["error"],
                },
                status=500,
            )

        job = only["job"]
        # Sync mode is single-file only (refused in the serializer for a
        # batch), so there is exactly one job to wait on here.
        inline = _sync_wait_response(job, v["timeout"], shape)
        if inline is not None:
            return inline

        return Response(_job_handle(job, only["queued"]), status=202)


def _entry_options(entry: dict, v: dict) -> dict:
    """An extractor entry's options as the engine reads them.

    The page range and `extraction_priority` are job-level on the wire but read
    from `options` by the engines. The page range drives the shared OCR pass
    (§7.1), and the extractors of one job must agree on whether the OCR text
    or the page image is authoritative, so neither can be per-extractor.
    """
    options = dict(entry["options"])
    options["page_start"] = v["page_start"]
    options["page_end"] = v["page_end"]
    options["extraction_priority"] = v["extraction_priority"]
    return options


def _accept_multi(
    *,
    agent_kv_key,
    org_id: str,
    v: dict,
    hitl,
    spec: dict,
    shape=None,
    plugin: dict | None = None,
) -> Response:
    """Accept a submit naming several extractors: a parent plus a child each.

    See ``agent_kv.multi`` for the model. In order, and with the same "nothing
    billed until dispatch" rule the single-extractor path follows:

    1. A concurrency slot for the OCR LEADER only. A child is an executor run
       and still counts against the limit, but a follower takes its slot when
       it is dispatched (`multi.dispatch_child`), not here: until its leader's
       OCR finishes it would only hold one idle.

       With every slot busy the job queues, as a single-extractor one does.
       The PARENT is what waits: it carries the `dispatch_payload` that means
       "queued", and the promoter dispatches its leader when a slot frees.
    2. The upload staged once per child, under the child's own directory. The
       executor refuses an input outside the directory of the job id it was
       given, so a child cannot read its parent's copy. The parent gets a
       copy too only when it will push to review, which is the one thing it
       reads the document for.
    3. Every row in one transaction, so a failure leaves no half-created job.
       When any child is platform-funded, the same transaction first admits
       the job under the organisation's page cap: once, for the document's
       pages times the number of platform-funded children (each child's
       adapters decide its own funding, so the shared OCR is counted once per
       such child -- an over-count, never an under-count).
    4. The OCR leader dispatched, unless the job queued. The others wait for
       its OCR pass and are dispatched from its stage report
       (``multi.release_followers``).

    ``plugin`` carries the deployment's page policy; None reads as a
    deployment without one, which refuses a platform-funded job.

    Raises:
        PlatformPagesExhausted: a platform-funded child does not fit under the
            organisation's page cap.
        PlatformModelsUnavailable: the cap could not be checked.
    """
    # The leader's slot is taken BEFORE the document is resolved, not after.
    # `_accept_one_file` states the rule and `mcp_server/tools/execution.py`
    # is the ordering both copy: fetching first lets a caller pull a document
    # through this worker with no claim on their organisation's capacity.
    # This path fetched first because the row the claim is keyed on cannot be
    # built until the fetch has produced `pages_total` -- so the leader's id
    # is generated here and the row is given it, rather than the reverse.
    leader_name = multi.leader_of(entry["name"] for entry in v["extractors"])
    leader_id = uuid.uuid4()
    decision = AgentKVConcurrencyLimiter.acquire_slot(org_id, str(leader_id))
    queued = not decision.acquired
    if queued and decision.limit_type == "unavailable":
        raise LimiterUnavailable("Concurrency limiter unavailable")
    if queued and not settings.AGENT_KV_QUEUEING_ENABLED:
        # A CODED refusal, not the bare `RateLimited` this path raised before
        # the merge: a caller cannot act on "rate limited" alone -- their own
        # ceiling is a retry, the platform's is a wait, and an unusable
        # limiter is a degraded deployment.
        raise ConcurrencyLimited(
            "Platform is at its concurrent job limit"
            if decision.limit_type == "platform"
            else "Organisation is at its concurrent job limit",
            code=(
                "platform_concurrency_limit_exceeded"
                if decision.limit_type == "platform"
                else "org_concurrency_limit_exceeded"
            ),
        )
    depth_bound = 0
    if queued:
        has_room, depth_bound = queue_has_room(agent_kv_key.organization_id)
        if not has_room:
            raise QueueFull(_queue_full_message(depth_bound))

    def _hand_on_slot():
        # A job that queued never held one.
        if not queued:
            AgentKVConcurrencyLimiter.release(org_id, str(leader_id))
            promote_after_release(agent_kv_key.organization_id)

    # A document we FETCHED is ours to close; an uploaded one is the request's
    # and is left alone. `TemporaryUploadedFile` does unlink on close, and its
    # `tempfile` finalizer unlinks again when the last reference dies -- so
    # this is about WHEN, not whether. Released as soon as staging is done,
    # because the request runs on from there into a sync wait of up to
    # `AGENT_KV_MAX_TIMEOUT_SECONDS`, and leaving it to the frame holds a file
    # of up to `AGENT_KV_MAX_FILE_SIZE_MB` open for all of it, once per
    # in-flight submit. `_accept_one_file` closes it in a `finally` for the
    # same reason.
    fetched = None
    try:
        # `_document_for` FETCHES for a presigned spec, and `presigned.fetch`
        # raises. Uncaught here, every caller-side condition -- an expired
        # signature, a 403, a 404, a deadline, a read timeout -- became a bare
        # 500 "A server error occurred", where the single-extractor path
        # answers with the reason.
        try:
            upload, doc_error = _document_for(spec, v)
        except presigned.PresignedFetchError as refusal:
            # The message carries no query string -- see `presigned.sanitized`
            # -- so it can be told to the caller.
            logger.warning("agent-kv presigned fetch refused for a multi submit")
            raise ValidationError({"presigned_urls": [refusal.message]}) from None
        if doc_error is not None:
            # Through the project handler, so the body is the published
            # `ErrorResponse` shape. Hand-building `{status, error}` answered a
            # 400 that matches neither declared branch of the spec the client's
            # transport is generated from; the single-extractor path routes the
            # same refusal this way.
            if upload is not None:
                upload.close()
            raise ValidationError({"presigned_urls": [doc_error]})
        fetched = upload if (spec["url"] and upload is not None) else None
        common = {
            "api_key": agent_kv_key,
            "organization_id": agent_kv_key.organization_id,
            "pages_total": spec["pages_total"],
            "tags": v["tags"],
            "custom_data": v["custom_data"],
            "expires_at": timezone.now()
            + timedelta(days=settings.AGENT_KV_RESULT_TTL_DAYS),
        }
        parent = AgentKVJob(
            extractor=MULTI_EXTRACTOR_NAME,
            adapters={},
            hitl_queue_name=hitl.queue_name,
            # The parent owns the review push, so it owns every review field --
            # the packet included. Omitting it dropped the routing of exactly
            # the jobs routed most deliberately: a packet beats rules and
            # percentage, and a job routed by packet alone names no queue at
            # all.
            hitl_packet_id=hitl.packet_id,
            hitl_rules=hitl.rules,
            hitl_ttl_hours=hitl.ttl_hours,
            webhook_url=v["webhook_url"],
            # The children carry the real specs.
            dispatch_payload=queueing.payload_for(None, {}) if queued else None,
            **common,
        )
        children = []
        for entry in v["extractors"]:
            adapters = entry.get("adapters") or {}
            # Each child's own adapters decide who pays for it. The parent runs
            # nothing and keeps the default, and the page count skips it.
            llm_funding, ocr_funding = _job_funding(
                adapters, agent_kv_key.organization_id
            )
            children.append(
                AgentKVJob(
                    parent=parent,
                    extractor=entry["name"],
                    adapters=adapters,
                    llm_funding=llm_funding,
                    ocr_funding=ocr_funding,
                    dispatch_spec={
                        "schema": entry["keys"],
                        "options": _entry_options(entry, v),
                    },
                    **common,
                )
            )
        platform_pages = _page_reservation(spec["pages_total"]) * sum(
            1 for c in children if is_platform_funded(c.llm_funding, c.ocr_funding)
        )
        # ONLY the OCR leader is slotted. Every other child waits for that
        # leader's OCR pass before it can run at all, and `multi.dispatch_child`
        # takes its slot at the moment it is dispatched. Acquiring for all of
        # them at submit held slots idle for the length of an OCR pass and made
        # this path ask for one slot per extractor in a single all-or-nothing
        # go.
        leader = next(c for c in children if c.extractor == leader_name)
        # The leader takes the id its slot was claimed on above, not the one
        # its own column default generated.
        leader.id = leader_id
    except Exception:
        # No row exists for this claim yet, so no finalize, cancel or sweep
        # will ever release it: an escape here costs the organisation a slot
        # for SLOT_TTL_SECONDS (6h).
        _hand_on_slot()
        if fetched is not None:
            fetched.close()
        raise

    staged = []
    try:
        name = document_name(upload)
        parent.input_name = name
        # The parent reads the document only to push it for review, so this is
        # the same question `_roll_up` asks -- a packet-routed parent that
        # staged nothing opened its review with no preview.
        if parent.routes_to_review:
            parent.input_ref = stage_input(org_id, str(parent.id), upload)
            staged.append(parent)
        for child in children:
            child.input_ref = stage_input(org_id, str(child.id), upload)
            child.input_name = name
            staged.append(child)
        with transaction.atomic():
            if platform_pages:
                # Once, before any row, for every platform-funded child: the
                # rows land in this transaction or none do. Own models and own
                # OCR on every child take no lock, as before.
                _admit_under_page_cap(agent_kv_key, platform_pages, plugin)
            parent.save()
            for child in children:
                child.save()
    except (PlatformPagesExhausted, PlatformModelsUnavailable):
        # The transaction rolled back, so no row exists: give back the staged
        # copies and the leader's slot, and answer with the typed refusal (a
        # multi-extractor submit is always one document, so nothing else in
        # this request was accepted).
        for job in staged:
            _discard_orphaned_input(job)
        _hand_on_slot()
        raise
    except Exception:
        logger.exception("agent-kv staging/save failed for job %s", parent.id)
        for job in staged:
            _discard_orphaned_input(job)
        # The leader's, and handed on: the sweep is not scheduled in this repo,
        # so a release that does not promote leaves the slot idle until the
        # next submit.
        _hand_on_slot()
        message = "Job could not be accepted; nothing was billed."
        return Response(
            {"job_id": str(parent.id), "status": "failed", "error": message},
            status=500,
        )
    finally:
        # Staging is the last read of the document; see `fetched` above.
        if fetched is not None:
            fetched.close()

    if queued:
        full = _refuse_over_depth(parent, depth_bound)
        if full:
            raise QueueFull(full)
        if full is None:
            queued = False
        else:
            # A slot may have freed before the row was visible to a promoter,
            # with no release still to come -- see `_accept_one_file`.
            promote_after_release(parent.organization_id)
    elif not multi.dispatch_child(leader, parent=parent, slot_held=True):
        # The leader is FAILED and its slot released (`dispatch_child`). A job
        # whose first run cannot be enqueued is refused whole, as a
        # single-extractor one is: the followers would hit the same fault,
        # and nothing has been spent yet.
        for child in children:
            if child is leader:
                continue
            # No release: a follower holds no slot until `dispatch_child`
            # takes one for it, and none of these was ever dispatched.
            AgentKVJob.mark_terminal(
                child.id,
                child.organization_id,
                JobStatus.FAILED,
                error=multi.DISPATCH_FAILED_ERROR,
            )
        AgentKVJob.mark_terminal(
            parent.id,
            parent.organization_id,
            JobStatus.FAILED,
            error=multi.DISPATCH_FAILED_ERROR,
        )
        # The leader's slot was released by `dispatch_child`; hand it on now
        # that the whole job is terminal, rather than from inside the refusal
        # where it would have been offered to this job's own followers.
        promote_after_release(parent.organization_id)
        return Response(
            {
                "job_id": str(parent.id),
                "status": JobStatus.FAILED.lower(),
                "error": multi.DISPATCH_FAILED_ERROR,
            },
            status=500,
        )
    parent.refresh_from_db()

    # `shape` passed, not left at its default. The flags are parsed off the
    # request (and can still 400), and dropping them here meant a caller who
    # asked for `include_extracted_text=true` got a body without it and one
    # who asked for `include_metrics=false` still got `usage_summary`. They
    # are published as submit parameters with no note that they apply to a
    # single extractor only; the single-extractor path passes them.
    inline = _sync_wait_response(parent, v["timeout"], shape=shape)
    if inline is not None:
        return inline
    # `_job_handle`, not a hand-built body. The published 202 is a `oneOf`
    # over `JobHandle` and `BatchSubmitResponse` with no discriminator, and
    # `JobHandle.required` includes `queued` -- which this body omitted, so it
    # matched neither branch of the spec the client's transport is GENERATED
    # from.
    return Response(_job_handle(parent, queued=queued), status=202)


class ValidateView(APIView):
    """Dry-run schema compile. **NOT ROUTED ON THIS DEPLOYMENT.**

    ``execution_urls.py`` deliberately omits this view, and that file carries
    the full rationale. It compiles a `kv` keys schema and does nothing else.
    The `table` extractor's ``keys`` is ``{"target_table": ...}``, validated by
    ``TableKeysSerializer`` at submit instead.

    **Its original reason for being unpublished no longer holds, and routing it
    is now an open decision rather than a blocked one.** That reason was that
    `kv` was the one extractor this build refused, so publishing this would
    advertise validation for an extractor every submit 400s. `kv` is routable
    now, so the endpoint would validate something a caller can actually run.

    It stays unrouted because publishing it is a separate decision from
    enabling the extractor: it is a new public, rate-limited, key-authenticated
    surface, and whoever wants it should weigh that rather than acquire it as a
    side effect. Routing it is one line in ``execution_urls.py``, and
    ``test_validate_is_not_a_public_route_on_this_deployment`` will fail
    deliberately when someone adds it -- read its message and update it.

    So read the code below as dormant. Nothing reaches it but the unit tests
    that keep it honest -- in particular, it is NOT a live surface for the
    rate limiter or the key validator it still decorates, and a reader looking
    for the deployment's public endpoints should look at ``execution_urls.py``,
    which is the only place that decides.
    """

    authentication_classes: list = []
    permission_classes: list = []

    @AgentKVKeyValidator.validate_api_key
    def post(self, request, *args, agent_kv_key=None, **kwargs):
        rate = check_key_rate(str(agent_kv_key.id))
        if not rate:
            raise _rate_refusal(rate)
        spec = request.data.get("keys")
        if spec is None:
            return Response({"detail": "body must include 'keys'"}, status=400)
        try:
            compiled = compile_schema(spec, KV_SCHEMA_CAPS)
        except SchemaError as e:
            return Response({"valid": False, "error": str(e)}, status=200)
        return Response(
            {
                "valid": True,
                "leaves": len(compiled.key_specs),
                "arrays": len(compiled.array_specs),
                "constraints": len(compiled.constraints),
            },
            status=200,
        )


@BATCH_STATUS_SCHEMA
class BatchStatusView(APIView):
    """GET the status of every job one multi-file submit created.

    The handle a batch caller is given back. Each entry is the SAME status
    document `GET /{job_id}` returns -- not a reduced summary -- because the
    whole point of a batch handle is that the caller kept one id instead of
    N, and a summary would send them back to N requests to learn anything
    useful.

    Org-scoped like every other job-scoped route, and for the same reason: a
    batch id belonging to another organisation and a batch id that never
    existed must be indistinguishable, so both are a 404.
    """

    authentication_classes: list = []
    permission_classes: list = []

    @AgentKVKeyValidator.validate_api_key
    def get(self, request, *args, batch_id=None, agent_kv_key=None, **kwargs):
        jobs = list(
            AgentKVJob.objects.filter(
                batch_id=batch_id, organization_id=agent_kv_key.organization_id
            ).order_by("created_at", "id")
        )
        if not jobs:
            # Deliberately the same 404 a job-scoped route gives. A batch whose
            # rows have all passed AGENT_KV_RESULT_TTL_DAYS and been reaped
            # reads as "no such batch", which is accurate: there is nothing
            # left to report on.
            raise JobNotFound()
        # `id` breaks the tie on `created_at`: the N rows of one batch are
        # inserted inside a single request, and `auto_now_add` can stamp two of
        # them identically, which would leave the order of the response
        # unstable between calls for no reason the caller could see.
        return Response(
            {
                "batch_id": str(batch_id),
                "jobs": [_status_document(job) for job in jobs],
            },
            status=200,
        )


@STATUS_SCHEMA
class JobStatusView(APIView):
    """GET status document; DELETE purges the job's staged/result files.

    DELETE is merged onto this class (rather than a standalone
    ``JobDeleteView``) because both share the ``<uuid:job_id>`` URL — Django
    matches a URL pattern once per request regardless of HTTP method, so two
    separate ``path()`` entries for the same literal path can't coexist.
    ``JobDeleteView`` below is kept as a name alias for this same class.
    """

    authentication_classes: list = []
    permission_classes: list = []

    @AgentKVKeyValidator.validate_api_key
    def get(self, request, *args, job_id=None, agent_kv_key=None, **kwargs):
        job = _get_job(agent_kv_key, job_id)
        return Response(_status_document(job), status=200)

    @AgentKVKeyValidator.validate_api_key
    def delete(self, request, *args, job_id=None, agent_kv_key=None, **kwargs):
        job = _get_job(agent_kv_key, job_id)
        if job.status not in AgentKVJob.TERMINAL:
            # Cancel BEFORE deleting files: a still-running job would
            # otherwise keep running after its files are gone, and its
            # eventual finalize call would write a fresh result_ref onto a
            # job the caller already asked to delete -- resurrecting a
            # result they explicitly discarded. Terminalizing first closes
            # that window.
            #
            # This comment used to continue "and a finalize call that still
            # lands late loses the terminal-state guard and cleans up its own
            # now-orphaned write". That is NO LONGER the mechanism, and it is
            # worth saying why: a losing finalize on a CANCELLED row now
            # ATTACHES its result rather than deleting it (the customer has
            # already been billed for it -- see
            # `AgentKVJob.attach_result_to_cancelled`), so delegating the purge
            # to that cleanup would silently stop working. The purge is
            # enforced HERE instead, by `AgentKVJob.mark_files_purged` below.
            # Read both before changing either.
            won = AgentKVJob.mark_terminal(
                job.id, job.organization_id, JobStatus.CANCELLED
            )
            if won:
                # Release the concurrency slot ONLY for a job that was never
                # dispatched.
                #
                # The slot is taken at submit and released by
                # `_abandon_job`, the finalize callback and the sweep. A
                # job cancelled BEFORE dispatch gets no finalize callback, and
                # the sweep's phase-1 only targets PENDING, never CANCELLED --
                # so without this release its slot would leak until the 6h TTL.
                # That is what this release is for, and all it is for.
                #
                # Narrowing to a never-dispatched job loses nothing: a
                # mid-run cancel's slot is released by `FinalizeView`'s
                # `finally` when the executor's callback lands, and `release()`
                # is idempotent (zrem).
                #
                # Guarded on `won` so a lost race (a concurrent cancel or
                # finalize terminalized it first) does not release a slot that
                # the winner is still accounting for.
                #
                # `_never_dispatched` re-reads `dispatched_at` from the DB: the
                # `job` here predates `mark_terminal`, and a dispatch can
                # complete in that gap (see that function).
                freed = False
                if _never_dispatched(job):
                    AgentKVConcurrencyLimiter.release(
                        str(job.organization_id), str(job.id)
                    )
                    freed = True
                # A SIBLING of the release above, never nested inside it, for
                # the reason `CancelView` gives at its own copy: the parent row
                # is stamped DISPATCHED the moment its leader is, so nesting
                # this makes `cancel_children` unreachable for every multi job
                # that dispatched anything -- and a DELETEd parent's children
                # keep running, billing and holding their slots, with the
                # parent now cancelled so `release_followers` cannot reach
                # them either.
                if job.is_multi and multi.cancel_children(job):
                    freed = True
                # Drain one, as cancel and finalize do after THEIR release.
                # Without this a slot freed here waited a sweep tick.
                # Never raises.
                #
                # AFTER `cancel_children`, deliberately: each child release
                # frees a slot, and promoting first would run against a
                # ceiling that still counted them.
                if freed:
                    promote_after_release(job.organization_id)
                # This request owns the terminal notification: no fresh finalize
                # can follow a cancel that won, so nothing else will send it.
                # (A later finalize that SALVAGES a finished extraction's result
                # onto this now-cancelled row sends a `result_available`
                # follow-up -- see `_maybe_webhook` in the callback worker. That
                # is an addition to this notification, not a competitor for it.)
                dispatch_cancelled_webhook(job)
        # Claim the purge, then act on the row as it ACTUALLY IS -- not on the
        # copy read at the top of this method.
        #
        # Unconditional, on every DELETE, for two independent reasons.
        #
        # 1. `files_purged` records the caller's intent, so it must be written
        #    whatever the row's status and whatever the deletes below go on to
        #    do. It is what `attach_result_to_cancelled` and `JobResultView`
        #    consult to refuse a purged job, and inferring it later from the ref
        #    columns is what this column exists to prevent (see the field's
        #    comment in models.py).
        #
        # 2. The row must be re-read, for the same reason the lost-race branch
        #    above used to re-read it, plus a new one:
        #
        #    * lost race -- a finalize or cancel terminalized this job between
        #      the read above and the guarded UPDATE, so `result_ref` on the
        #      local copy is still "". `delete_job_files` reports an
        #      already-empty ref as "cleared" (nothing to delete), so the save
        #      would write "" OVER the winner's real ref: its result 404s and
        #      the object is orphaned with nothing pointing at it, since TTL
        #      cleanup selects on `result_ref > ""` and a blanked row never
        #      comes back.
        #    * won the cancel -- a late finalize can still ATTACH a result to
        #      the row we just cancelled. Deleting from the pre-cancel snapshot
        #      would leave that result in place, readable, on a job the caller
        #      purged.
        #
        #    The second case is why this is not conditioned on `won`:
        #    `mark_terminal` is a queryset UPDATE and never touches the
        #    in-memory row, so after winning a cancel `job.status` still reads
        #    RUNNING. Any condition built from that attribute skips the re-read
        #    on precisely the path that needs it -- and the DB-free tests in
        #    this suite reproduce the un-mutated row faithfully, so they would
        #    agree with the mistake. Not having a condition cannot get that
        #    wrong.
        #
        # `mark_files_purged` takes the row lock for its marker write, so a
        # concurrent attach either committed before this read (its ref is in
        # `purged` and its file is deleted below) or is refused outright. The
        # `or job` fallback is for a row that no longer exists at all, which
        # the retained-audit-trail design does not produce.
        purged = AgentKVJob.mark_files_purged(job.id, job.organization_id) or job
        # Blank only the refs whose files are confirmed gone, so a ref whose
        # delete failed survives as the handle TTL cleanup retries from. 204
        # either way: the job IS terminal and the caller's intent is recorded,
        # and a sync 5xx here would only invite a retry of a DELETE that already
        # did everything it could.
        #
        # The claim above is the opposite case and is deliberately NOT guarded:
        # if it raises, nothing has been destroyed and nothing recorded, so the
        # 500 is accurate and a retry is exactly the right response.
        cleared = delete_job_files(purged)
        if cleared:
            for field in cleared:
                setattr(purged, field, "")
            purged.save(update_fields=cleared)
        # A multi-extractor job's results live on its children, so the purge
        # has to reach them too, with the same per-row guarantees.
        if job.is_multi:
            multi.purge_children(job)
        return Response(status=204)


# Alias kept for a descriptive import name; there is no separate URL route
# (see the JobStatusView docstring above) — DELETE rides JobStatusView's URL.
JobDeleteView = JobStatusView


@RESULT_SCHEMA
class JobResultView(APIView):
    authentication_classes: list = []
    permission_classes: list = []

    @AgentKVKeyValidator.validate_api_key
    def get(self, request, *args, job_id=None, agent_kv_key=None, **kwargs):
        job = _get_job(agent_kv_key, job_id)
        if job.status not in AgentKVJob.TERMINAL:
            return Response({"status": job.status.lower()}, status=409)
        # A job's row outlives its result by design (audit trail after TTL
        # cleanup blanks the refs) -- expired or a COMPLETED job whose
        # result was already swept both mean "nothing left to serve".
        #
        # `files_purged` is the third of those, and it is NOT redundant with the
        # blank-ref check: `delete_job_files` deliberately KEEPS a ref whose
        # object delete failed, so that TTL cleanup has a handle to retry from.
        # Without this clause a DELETE whose result-file delete failed left the
        # ref set and the object in the bucket -- and this endpoint went on
        # serving it, reading the very file the caller asked to have destroyed.
        # A ref-based check cannot see that case at all, which is the whole
        # reason purge state is recorded on its own column.
        if job.files_purged or (job.expires_at and job.expires_at < timezone.now()):
            raise JobNotFound()
        if job.is_multi:
            # Results live on the children, so "nothing left to serve" is
            # asked of them.
            if multi.result_gone(job, multi.children_of(job)):
                raise JobNotFound()
        elif job.status == JobStatus.COMPLETED and not job.result_ref:
            raise JobNotFound()
        return Response(
            result_payload(job, result_shape.from_request(request)), status=200
        )


def _int_param(request, name: str, default: int, lo: int, hi: int) -> int:
    raw = request.query_params.get(name)
    if raw in (None, ""):
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValidationError({name: "must be an integer"}) from None
    if not lo <= value <= hi:
        raise ValidationError({name: f"must be between {lo} and {hi}"})
    return value


@LOGS_SCHEMA
class JobLogsView(APIView):
    """GET a job's execution log, oldest first.

    `after` is the last `seq` already seen, so a caller polling a running job
    asks only for what is new. Served for as long as the job's result is: past
    `expires_at`, or after a DELETE, the log is gone with the files.
    """

    authentication_classes: list = []
    permission_classes: list = []

    @AgentKVKeyValidator.validate_api_key
    def get(self, request, *args, job_id=None, agent_kv_key=None, **kwargs):
        job = _get_job(agent_kv_key, job_id)
        if job.files_purged or (job.expires_at and job.expires_at < timezone.now()):
            raise JobNotFound()
        after = _int_param(request, "after", 0, 0, 2**63 - 1)
        limit = _int_param(request, "limit", job_log.DEFAULT_PAGE, 1, job_log.MAX_PAGE)
        level = request.query_params.get("level") or None
        if level is not None:
            level = level.upper()
            if level not in AgentKVJobLog.LEVEL_ORDER:
                raise ValidationError(
                    {"level": f"must be one of {list(AgentKVJobLog.LEVEL_ORDER)}"}
                )
        lines = job_log.read(job, after=after, min_level=level, limit=limit)
        return Response(
            {
                "job_id": str(job.id),
                "status": job.status.lower(),
                "logs": lines,
                "next_after": lines[-1]["seq"] if lines else after,
            },
            status=200,
        )


@CANCEL_SCHEMA
class JobCancelView(APIView):
    authentication_classes: list = []
    permission_classes: list = []

    @AgentKVKeyValidator.validate_api_key
    def post(self, request, *args, job_id=None, agent_kv_key=None, **kwargs):
        job = _get_job(agent_kv_key, job_id)
        won = AgentKVJob.mark_terminal(job.id, job.organization_id, JobStatus.CANCELLED)
        if won:
            # Release the concurrency slot ONLY for a job that was never
            # dispatched.
            #
            # The slot is taken at submit and released by
            # `_abandon_job`, the finalize callback and the sweep. A
            # job cancelled BEFORE dispatch gets no finalize callback, and
            # the sweep's phase-1 only targets PENDING, never CANCELLED --
            # so without this release its slot would leak until the 6h TTL.
            # That is what this release is for, and all it is for.
            #
            # Only a job that never dispatched releases a slot here; see
            # `JobStatusView.delete` for why the mid-run case must not, and
            # what releases it instead.
            freed = False
            if _never_dispatched(job):
                AgentKVConcurrencyLimiter.release(str(job.organization_id), str(job.id))
                freed = True
            # The parent's cancel is the job's; each child is cancelled the
            # way a single-extractor job is, slot release included.
            #
            # A SIBLING of the release above, never nested inside it. The
            # parent row is stamped DISPATCHED the moment its leader is, so
            # `_never_dispatched(job)` is False for every multi job that got
            # as far as dispatching anything -- nesting this made
            # `cancel_children` unreachable in practice and left a cancelled
            # job's children running, billing, and holding their slots. Each
            # child's own release stays guarded by ITS dispatch state inside
            # `cancel_children`, which is the granularity that question
            # belongs at.
            if job.is_multi and multi.cancel_children(job):
                freed = True
            # Drain one, as finalize does after ITS release. Without this
            # the only thing that noticed a cancel had freed capacity was
            # the sweep, so a caller cancelling to make room for a retry
            # waited a sweep interval for a slot their own cancel had
            # already freed. Never raises. After `cancel_children` for the
            # reason the sibling block above gives.
            if freed:
                promote_after_release(job.organization_id)
            # Docs §8 promises a terminal notification, and cancellation never
            # reaches finalize -- so this path has to send it. Guarded on `won`
            # so a cancel that LOST leaves the notification to the finalize that
            # beat it, and the caller is told exactly once.
            #
            # "Once" is about the TERMINAL notification. A finalize arriving
            # afterwards with a finished extraction's result attaches it to this
            # cancelled row and sends a `result_available` follow-up, because
            # this POST has already told the caller the job was cancelled and
            # nothing else would ever correct that.
            dispatch_cancelled_webhook(job)
            return Response({"status": "cancelled"}, status=200)
        # Re-read before reporting. `job` was loaded BEFORE the guarded
        # UPDATE, and losing that guard means something else terminalized the
        # row in between -- a finalize, or a competing cancel. Reporting the
        # in-memory copy therefore answered `409 {"status": "running"}` for a
        # job that was already `completed`, which is the one thing a caller
        # reads this body for. The 409 itself is right either way: the cancel
        # was refused.
        #
        # A DELETE landing in the same window removes the row, and
        # `_get_job`'s 404 is the honest answer then -- the job is gone, not
        # running.
        job = _get_job(agent_kv_key, job_id)
        # Lowercased for cross-endpoint consistency (spec §7.2).
        return Response({"status": job.status.lower()}, status=409)
