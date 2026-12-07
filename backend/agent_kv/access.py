"""Shared access gate for the session-authenticated ``agent-kv/jobs/`` routes.

Those routes are addressed by an ``AgentKVJob`` id and nothing else, so the id
is what gets authorized -- the same reasoning as
``workflow_manager.execution.access``, which this mirrors.

``OrganizationFilterBackend`` already scopes both list querysets, so without
this gate another organization's job id would answer ``200`` with an empty
``results`` array rather than a refusal. That reads as "this job produced no
logs", which is a different and wrong answer.
"""

import logging

from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied
from utils.user_context import UserContext

from agent_kv.models import AgentKVJob

logger = logging.getLogger(__name__)


def get_accessible_job(job_id) -> AgentKVJob:
    """The job, or ``PermissionDenied`` if the current org does not own it.

    Unknown ids are denied like inaccessible ones so the response is not an
    existence oracle; the log line keeps the distinction.
    """
    organization = UserContext.get_organization()
    if organization is not None:
        job = AgentKVJob.objects.filter(pk=job_id, organization=organization).first()
        if job is not None:
            return job

    logger.warning(
        "Agent-KV job access denied: job=%s org=%s exists=%s",
        job_id,
        UserContext.get_organization_identifier(),
        AgentKVJob.objects.filter(pk=job_id).exists(),
    )
    raise PermissionDenied("You do not have access to this job.")


def assert_logs_retained(job: AgentKVJob) -> None:
    """Raise ``NotFound`` once the job's log has passed out of retention.

    The same test the public ``JobLogsView`` applies, and it has to be repeated
    rather than left to the rows going away: the log is deleted with the job's
    files, but that cleanup runs separately and in capped batches, so there is a
    window in which an expired job still HAS lines. Ownership alone would serve
    them, which means this route would hand back a log the public endpoint
    already refuses for the same job -- retention that holds on one surface and
    not the other is not retention.
    """
    if job.files_purged or (job.expires_at and job.expires_at < timezone.now()):
        # The `code` is load-bearing, not decoration. A bare 404 on this route is
        # ambiguous: DRF's pagination raises one for a page past the end, and an
        # id that is not a UUID misses the `<uuid:pk>` converter and gets
        # Django's. A client that reads retention off the status alone therefore
        # tells the caller their data is gone when the real fault was a stale
        # page number or a truncated link. `drf_standardized_errors` serialises
        # this into `errors[].code`, which is what the Logs screen keys on.
        raise NotFound("This job's log is no longer available.", code="log_not_retained")
