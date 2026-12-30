"""Open an Agent-KV job on behalf of a caller that is not the public API.

The public door is ``SubmitView``: it has a Bearer key, a multipart upload and
a response to write. The Agentic Prompt Studio's Multi-Stage agent runs the
same engine and must count against the same limits, but has none of those -- it
has an organization, a stored document and its own dispatcher and callbacks. So
this is the part of a submit that is about the JOB rather than the request:
the deployment gate, the adapter gate, the caps, the concurrency slot, the
staged copy of the document, and the row.

Every refusal happens before the slot is taken, and the slot before the copy,
so a refused run costs nothing.

**No server-side queueing.** A full ceiling refuses here
(``ConcurrencyLimitReached``) where an API submit would be QUEUED
(``agent_kv.queueing``). The queue's promoter dispatches with the Agent-KV
API's callbacks and a stored payload, and the Studio's run needs its own
callbacks and dispatcher, so it waits in the Studio's run-queue instead. Every
slot this module gives back is offered to the API queue, as a finalize's is.

``SubmitView`` is deliberately not routed through here: it builds a response on
each failure and resolves review configuration from its key, neither of which
exists for this caller. Both use the same limiter, the same storage helpers and
the same adapter gate, so the rules themselves are not restated.

The caller owns what comes next: dispatch, then ``mark_dispatched``, or
``abandon_job`` if the dispatch raised. The executor's result terminalizes the
job through the ordinary ``FinalizeView``, which releases the slot and deletes
the staged copy; a job nobody finalizes is reaped by the ordinary sweeps.
"""

import logging
from collections.abc import Callable
from datetime import timedelta
from types import SimpleNamespace

from django.conf import settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from agent_kv.models import AgentKVJob, JobStatus
from agent_kv.queueing import promote_after_release
from agent_kv.rate_limiter import AgentKVConcurrencyLimiter
from agent_kv.storage import document_name, stage_input

logger = logging.getLogger(__name__)


class JobRefused(Exception):
    """The job cannot be accepted. The message is safe to show to a user."""


class ConcurrencyLimitReached(JobRefused):
    """The organization already has its limit of jobs in flight.

    Separate from ``JobRefused`` because it is the one refusal that waiting
    cures.
    """


def _check_deployment(extractor: str) -> None:
    from agent_kv.execution_serializers import enabled_extractors

    if extractor not in enabled_extractors():
        # Nothing drains the queue this would go to, so accepting it would
        # leave the job DISPATCHED until the sweep times it out.
        raise JobRefused(
            f"The SuperExtract '{extractor}' extractor is not enabled on this deployment."
        )


def _check_adapters(*, organization_id, extractor, adapters, options) -> None:
    from agent_kv.execution_views import _resolved_adapters

    try:
        _resolved_adapters(
            {"name": extractor, "adapters": adapters, "options": options},
            # The gate reads the organization off the key and nothing else.
            SimpleNamespace(organization_id=organization_id),
        )
    except ValidationError as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            detail = "; ".join(str(v) for v in detail.values())
        raise JobRefused(str(detail)) from exc


def _check_caps(*, size: int, pages_total: int | None) -> None:
    max_mb = settings.AGENT_KV_MAX_FILE_SIZE_MB
    if size > max_mb * 1024 * 1024:
        raise JobRefused(f"The document is larger than the {max_mb} MB limit.")
    # An unknown count is left to the engine, which enforces the cap after OCR.
    if pages_total is not None and pages_total > settings.AGENT_KV_MAX_PAGES:
        raise JobRefused(
            f"The document has {pages_total} pages, over the "
            f"{settings.AGENT_KV_MAX_PAGES}-page limit."
        )


def open_job(
    *,
    job_id,
    organization_id,
    extractor: str,
    adapters: dict,
    options: dict,
    load_file: Callable[[], object],
    pages_total: int | None = None,
) -> AgentKVJob:
    """Take a slot, copy the document into Agent-KV storage and save the row.

    Args:
        job_id: The job's id. Chosen by the caller because it is also the
            run id the engine's usage rows are written under.
        organization_id: The Organization's PRIMARY KEY, as on the job row --
            not its public slug.
        load_file: Returns the document as a Django ``File`` (``name``,
            ``size``, ``chunks()``). A callable so that a run refused for
            want of a slot never reads the document from storage.

    Raises:
        ConcurrencyLimitReached: no slot free; nothing was copied or saved.
        JobRefused: the run can never be accepted as configured.
    """
    _check_deployment(extractor)
    _check_adapters(
        organization_id=organization_id,
        extractor=extractor,
        adapters=adapters,
        options=options,
    )

    org = str(organization_id)
    slot = AgentKVConcurrencyLimiter.acquire_slot(org, str(job_id))
    if not slot.acquired:
        raise ConcurrencyLimitReached(_refusal(slot))

    job = AgentKVJob(
        id=job_id,
        organization_id=organization_id,
        extractor=extractor,
        adapters=adapters,
        pages_total=pages_total,
        expires_at=timezone.now() + timedelta(days=settings.AGENT_KV_RESULT_TTL_DAYS),
    )
    try:
        document = load_file()
        _check_caps(size=document.size, pages_total=pages_total)
        job.input_ref = stage_input(org, str(job_id), document)
        job.input_name = document_name(document)
        job.save()
    except BaseException:
        # The slot would otherwise stay held until its TTL, and a copy with no
        # row is unreachable by every cleanup path.
        from agent_kv.execution_views import _discard_orphaned_input

        if job.input_ref:
            _discard_orphaned_input(job)
        _give_back(org, str(job_id))
        raise
    return job


def _refusal(slot) -> str:
    """What to tell the user about a slot the limiter refused."""
    if slot.limit_type == "platform":
        return "SuperExtract is running its platform-wide limit of " f"{slot.limit} jobs."
    if slot.limit_type == "unavailable":
        return "SuperExtract's concurrency limit cannot be checked right now."
    return (
        "Your organization is already running its limit of "
        f"{slot.limit or settings.AGENT_KV_CONCURRENT_LIMIT} SuperExtract jobs."
    )


def _give_back(org: str, job_id: str) -> None:
    """Release a slot and offer it to the API queue, as a finalize does."""
    AgentKVConcurrencyLimiter.release(org, job_id)
    promote_after_release(org)


def mark_dispatched(job: AgentKVJob, task_id) -> None:
    """Record that the job is on the executor's queue.

    Never raises: the task is already queued, so a failure here must not be
    reported as a failed dispatch. The sweep reconciles a row it left behind.
    """
    from agent_kv.dispatch import _record_dispatch

    job.task_id = task_id
    job.status = JobStatus.DISPATCHED
    job.dispatched_at = timezone.now()
    try:
        _record_dispatch(job)
    except Exception:
        logger.exception("agent-kv: dispatch bookkeeping failed for job %s", job.id)


def abandon_job(job: AgentKVJob, error: str) -> None:
    """Fail a job that was never dispatched and give its slot back.

    The staged copy is left to the expiry sweep, as for any failed submit.
    Never raises: a failed status write is logged and left to the sweep, and
    the slot goes back either way.
    """
    try:
        AgentKVJob.mark_terminal(
            job.id, job.organization_id, JobStatus.FAILED, error=error
        )
    except Exception:
        logger.exception("agent-kv: could not fail undispatched job %s", job.id)
    finally:
        _give_back(str(job.organization_id), str(job.id))
