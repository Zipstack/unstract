"""Reporting a finished job's usage to the deployment that bills for it.

A deployment may install a usage reporter (`get_plugin("agent_kv")`:
`usage_reporter` plus `usage_reporting_enabled`). The request that wins a
billable job's terminal step queues ONE report task, in the same transaction, so
a job cannot finish without its report being queued, nor be queued without
finishing. What the report did is recorded on the row (`usage_report`,
`usage_reported_at`); a row with no outcome yet is `UNREPORTED`.

A deployment without a reporter queues nothing and nothing here changes for it.
"""

import logging
from collections.abc import Callable

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from plugins import get_plugin

from agent_kv.constants import MULTI_EXTRACTOR_NAME
from agent_kv.dispatch import CALLBACK_QUEUE
from agent_kv.models import AgentKVJob, UsageReportOutcome

logger = logging.getLogger(__name__)

REPORT_TASK = "agent_kv_report_usage"

#: Billable (a multi-extractor parent never is: billing reads its children) and
#: not yet reported. The partial index `agent_kv_job_usage_unrep_idx` serves it.
UNREPORTED = Q(pages_billable__isnull=False, usage_reported_at__isnull=True) & ~Q(
    extractor=MULTI_EXTRACTOR_NAME
)


def reporter() -> Callable[[AgentKVJob], str] | None:
    """The deployment's usage reporter, or None when it has none or it is off."""
    try:
        plugin = get_plugin("agent_kv") or {}
        report = plugin.get("usage_reporter")
        enabled = plugin.get("usage_reporting_enabled")
        if report is None or enabled is None or not enabled():
            return None
        return report
    except Exception:
        logger.warning("agent-kv: could not read the usage reporter", exc_info=True)
        return None


def _is_unreported(job_id, organization_id) -> bool:
    return AgentKVJob.objects.filter(
        UNREPORTED, id=job_id, organization_id=organization_id
    ).exists()


def queue_report(job_id, organization_id, *, from_sweep: bool = False) -> bool:
    """Queue the usage report for a job this transaction just finished.

    Call it inside the transaction that wrote the terminal state, so the row
    check sees the just-written `pages_billable` and the task commits with it.
    Never raises, and undoes only its own work: a report that cannot be queued
    must not cost the job its result (the sweep re-queues it). Returns whether
    a task was queued.

    ``from_sweep`` marks a task the maintenance sweep queued: the next sweep run
    is its retry, so the worker need not retry it itself.
    """
    try:
        from pg_queue.producer import enqueue_task

        # Everything that can touch the database is inside the savepoint,
        # including the deployment's own check: SQL that fails there would
        # otherwise abort the caller's transaction and lose the terminal write.
        with transaction.atomic():
            if reporter() is None or not _is_unreported(job_id, organization_id):
                return False
            callback_kwargs = {"job_id": str(job_id), "org_id": str(organization_id)}
            if from_sweep:
                callback_kwargs["from_sweep"] = True
            enqueue_task(
                task_name=REPORT_TASK,
                queue=CALLBACK_QUEUE,
                kwargs={"callback_kwargs": callback_kwargs},
                org_id=str(organization_id),
            )
        return True
    except Exception:
        logger.exception("agent-kv: could not queue the usage report for job %s", job_id)
        return False


def record(job_id, organization_id, outcome: str) -> bool:
    """Record what the report did, once. Returns whether this call wrote it."""
    if outcome not in UsageReportOutcome.values:
        raise ValueError(
            f"unknown usage report outcome {outcome!r}; "
            f"expected one of {UsageReportOutcome.values}"
        )
    return bool(
        AgentKVJob.objects.filter(
            id=job_id, organization_id=organization_id, usage_reported_at__isnull=True
        ).update(usage_report=outcome, usage_reported_at=timezone.now())
    )
