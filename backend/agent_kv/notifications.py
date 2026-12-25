"""Notifications for a SuperExtract API key's jobs, sent the way an API deployment's are."""

import logging

from django.db import transaction
from django.utils import timezone
from notification_v2.helper import dispatch_notifications, is_failure_run
from notification_v2.models import Notification, NotificationBuffer
from pipeline_v2.dto import PipelineStatusPayload
from unstract.core.data_models import ExecutionStatus

from agent_kv.models import AgentKVJob, AgentKVJobLog, JobLogLevel, JobStatus

logger = logging.getLogger(__name__)

_EXECUTION_STATUS = {
    JobStatus.COMPLETED: ExecutionStatus.COMPLETED.value,
    JobStatus.FAILED: ExecutionStatus.ERROR.value,
    JobStatus.CANCELLED: ExecutionStatus.STOPPED.value,
}


def notify_terminal(job_id) -> None:
    """Queue the key's notifications, in the transaction that finishes the job.

    Never raises, and undoes only its own work: a notification that cannot be
    queued must not cost the job its result.
    """
    try:
        with transaction.atomic():
            _notify(job_id)
    except Exception:
        logger.exception("agent-kv: notifications for job %s failed", job_id)


def _notify(job_id) -> None:
    job = AgentKVJob.objects.select_related("api_key").filter(id=job_id).first()
    # A child's outcome is reported by its parent.
    if job is None or job.api_key is None or job.parent_id is not None:
        return
    status = _EXECUTION_STATUS[job.status]
    failed_files = 1 if job.status == JobStatus.FAILED else 0
    is_failure = is_failure_run(status, failed_files)
    notifications = (
        Notification.objects.filter(agent_kv_key=job.api_key, is_active=True)
        .select_related("agent_kv_key__organization")
        .defer("authorization_secret")
    )
    if not is_failure:
        notifications = notifications.filter(notify_on_failures=False)
    payload = PipelineStatusPayload(
        type="API",
        pipeline_id=job.api_key.id,
        pipeline_name=job.api_key.name,
        status=status,
        execution_id=job.id,
        error_message=job.error,
        total_files=1,
        successful_files=1 if job.status == JobStatus.COMPLETED else 0,
        failed_files=failed_files,
        is_failure=is_failure,
    )
    dispatch_notifications(
        notifications,
        payload.to_dict(),
        error_context=f"agent_kv_key={job.api_key.id} job={job.id}",
    )


def log_undelivered(buffer_row_ids) -> None:
    """Say in each job's log that a notification about it was given up on.

    Never raises. Ignores other owners' notifications, and one that was switched
    off, which was not sent on purpose.
    """
    try:
        rows = list(
            NotificationBuffer.objects.filter(
                id__in=buffer_row_ids,
                notification__agent_kv_key__isnull=False,
                notification__is_active=True,
            ).values_list(
                "payload__execution_id", "organization_id", "notification__name"
            )
        )
    except Exception:
        logger.exception("agent-kv: could not read undelivered notifications")
        return
    for job_id, organization_id, name in rows:
        try:
            _log_undelivered_to_job(job_id, organization_id, name)
        except Exception:
            logger.exception(
                "agent-kv: could not log an undelivered notification job=%s", job_id
            )


def _log_undelivered_to_job(job_id, organization_id, name: str) -> None:
    # One job to a transaction: deleting the key updates all its jobs in no set
    # order, so holding several here could deadlock with it.
    with transaction.atomic():
        # The lock `AgentKVJob.mark_files_purged` takes, so that a purge cannot
        # leave this line behind.
        job = (
            AgentKVJob.objects.select_for_update()
            .filter(id=job_id, organization_id=organization_id, files_purged=False)
            .first()
        )
        if job is None:
            return
        AgentKVJobLog.objects.create(
            job=job,
            event_time=timezone.now(),
            level=JobLogLevel.WARN.value,
            # No URL or response: either can hold something private.
            message=f'Notification "{name}" could not be delivered.',
        )
