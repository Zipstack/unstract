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

from rest_framework.exceptions import PermissionDenied
from utils.user_context import UserContext

from agent_kv.models import AgentKVJob

logger = logging.getLogger(__name__)


def assert_job_accessible(job_id) -> None:
    """Raise ``PermissionDenied`` unless the current org owns ``job_id``.

    Unknown ids are denied like inaccessible ones so the response is not an
    existence oracle; the log line keeps the distinction.
    """
    organization = UserContext.get_organization()
    if (
        organization is not None
        and AgentKVJob.objects.filter(pk=job_id, organization=organization).exists()
    ):
        return

    logger.warning(
        "Agent-KV job access denied: job=%s org=%s exists=%s",
        job_id,
        UserContext.get_organization_identifier(),
        AgentKVJob.objects.filter(pk=job_id).exists(),
    )
    raise PermissionDenied("You do not have access to this job.")
