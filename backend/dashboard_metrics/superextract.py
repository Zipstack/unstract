"""SuperExtract (Agentic Extraction API) usage for the dashboard (UN-4772).

Read from ``agent_kv_job`` and stored in the same hourly/daily/monthly tables as
every other metric. Each row's ``tag`` is ``<extractor>:<API key id>``, so one
set of rows serves the totals and both breakdowns.

Pages and cost come from each job's own ``usage_summary``. ``pages_processed``
and ``llm_usage`` already include the same runs through ``page_usage`` and
``usage``: never add these metrics to those.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import Any

from account_v2.models import Organization
from agent_kv.models import AgentKVJob, AgentKVKey, JobStatus
from django.db import connection
from django.db.models import (
    Case,
    CharField,
    Count,
    Exists,
    FloatField,
    Func,
    Max,
    Min,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Sum,
    When,
)
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.db.models.functions import Cast, Coalesce, TruncDay, TruncHour, TruncMonth
from django.db.models.lookups import Exact
from django.utils import timezone

from dashboard_metrics.models import (
    EventMetricsDaily,
    EventMetricsHourly,
    EventMetricsMonthly,
    Granularity,
    MetricType,
)

logger = logging.getLogger(__name__)

#: Metric name in the event tables -> field name in the API response.
METRIC_FIELDS = {
    "superextract_jobs_completed": "completed",
    "superextract_jobs_failed": "failed",
    "superextract_jobs_cancelled": "cancelled",
    "superextract_pages": "pages",
    "superextract_cost": "cost",
}
_SUMMED = frozenset({"superextract_pages", "superextract_cost"})


def _submitted_jobs() -> QuerySet:
    """One row per job a caller submitted.

    A kv+table job is a parent row plus one child row per extractor; the
    children are its runs, not jobs.
    """
    return AgentKVJob.objects.filter(parent__isnull=True)


def _usage_value(key: str) -> Coalesce:
    """A number from the job's ``usage_summary``, 0 when it has none.

    A kv+table job cancelled midway has no summary of its own, and its result
    endpoint adds up the extractors that finished (``multi.summed_usage``). The
    fallback does the same: when they report 0 pages, because the cancelled one
    read the document, its own page count stands in.
    A value that is not a number counts as missing.
    """
    json_type = Func(
        KeyTransform(key, "usage_summary"),
        function="jsonb_typeof",
        output_field=CharField(),
    )
    value = Case(
        When(
            Exact(json_type, "number"),
            then=Cast(KeyTextTransform(key, "usage_summary"), FloatField()),
        ),
        output_field=FloatField(),
    )
    from_children = (
        AgentKVJob.objects.filter(parent_id=OuterRef("pk"))
        .order_by()
        .values("parent_id")
        .annotate(total=Sum(value))
    )
    if key == "pages":
        from_children = from_children.annotate(
            total_or_document=Case(
                When(total=0, then=Cast(Max("pages_total"), FloatField())),
                default="total",
            )
        ).values("total_or_document")
    else:
        from_children = from_children.values("total")
    return Coalesce(value, Subquery(from_children), 0.0)


def make_tag(extractor: str, api_key_id: Any) -> str:
    return f"{extractor}:{api_key_id or ''}"


def lock_rows(org_id: str) -> None:
    """Let one transaction at a time replace this organization's stored rows.

    The scheduled runs and a manual backfill can overlap.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtext('superextract_metrics'), hashtext(%s))",
            [str(org_id)],
        )


def organizations_with_jobs_since(cutoff: datetime) -> set:
    """Organizations that submitted a job since ``cutoff``, one index probe each."""
    recent = _submitted_jobs().filter(
        organization_id=OuterRef("pk"), created_at__gte=cutoff
    )
    return set(Organization.objects.filter(Exists(recent)).values_list("id", flat=True))


def collect(
    org_id: str, start: datetime, end: datetime, granularity: str
) -> dict[tuple, dict[str, Any]]:
    """Finished jobs created in the range, in the aggregation's upsert shape.

    Returns:
        ``{(org_id, period, metric_name, project, tag): {metric_type, value, count}}``
    """
    hourly = granularity == Granularity.HOUR
    rows = (
        _submitted_jobs()
        .filter(
            organization_id=org_id,
            status__in=list(AgentKVJob.TERMINAL),
            created_at__gte=start,
            created_at__lte=end,
        )
        .annotate(
            period=(TruncHour if hourly else TruncDay)("created_at"),
            job_pages=_usage_value("pages"),
            job_cost=_usage_value("total_cost"),
        )
        .values("period", "extractor", "api_key_id")
        .annotate(
            completed=Count("id", filter=Q(status=JobStatus.COMPLETED)),
            failed=Count("id", filter=Q(status=JobStatus.FAILED)),
            cancelled=Count("id", filter=Q(status=JobStatus.CANCELLED)),
            pages=Sum("job_pages"),
            cost=Sum("job_cost"),
            pages_jobs=Count("id", filter=Q(job_pages__gt=0)),
            cost_jobs=Count("id", filter=Q(job_cost__gt=0)),
        )
        .order_by("period")
    )
    aggregated = {}
    for row in rows:
        period = row["period"] if hourly else row["period"].date()
        tag = make_tag(row["extractor"], row["api_key_id"])
        for metric_name, field in METRIC_FIELDS.items():
            if not row[field]:
                continue
            aggregated[(org_id, period.isoformat(), metric_name, "default", tag)] = {
                "metric_type": (
                    MetricType.HISTOGRAM if metric_name in _SUMMED else MetricType.COUNTER
                ),
                "value": row[field],
                # Only jobs with usage: the others are in no hourly row of their own,
                # so counting them would make the tiers disagree.
                "count": row[f"{field}_jobs" if metric_name in _SUMMED else field],
            }
    return aggregated


def drop_stale(
    org_id: str,
    aggregated: dict[tuple, dict[str, Any]],
    start: datetime,
    end: datetime,
    granularity: str,
) -> set[date]:
    """Delete the range's stored rows that a recount no longer produces.

    Deleting an API key clears ``api_key`` on its jobs, so a recount files them
    under "no key" while the rows under the old key are still stored; keeping
    both would count those jobs twice. Job rows themselves are never deleted,
    so a recount is always complete.

    ``start`` must be on an hour or day boundary. Returns the months that lost
    a daily row, whose monthly rows the caller must rebuild.
    """
    hourly = granularity == Granularity.HOUR
    model, field = (
        (EventMetricsHourly, "timestamp") if hourly else (EventMetricsDaily, "date")
    )
    stored = model._base_manager.filter(
        organization_id=org_id,
        metric_name__in=METRIC_FIELDS,
        **{
            f"{field}__gte": start if hourly else start.date(),
            f"{field}__lte": end if hourly else end.date(),
        },
    ).values_list("id", field, "metric_name", "project", "tag")
    stale = [
        row for row in stored if (org_id, row[1].isoformat(), *row[2:]) not in aggregated
    ]
    if stale:
        model._base_manager.filter(id__in=[row[0] for row in stale]).delete()
        logger.info(
            "Deleted %d stale SuperExtract %s rows for org %s",
            len(stale),
            granularity,
            org_id,
        )
    return set() if hourly else {day.replace(day=1) for _, day, *_ in stale}


def rebuild_months(org_id: str, months: set[date]) -> list[EventMetricsMonthly]:
    """Clear these months' monthly rows and return their replacements, unsaved.

    The fleet-wide rollup skips these metrics, because it never lowers or
    deletes a monthly row.
    """
    if not months:
        return []
    EventMetricsMonthly._base_manager.filter(
        organization_id=org_id, month__in=months, metric_name__in=METRIC_FIELDS
    ).delete()
    after_last = (max(months) + timedelta(days=31)).replace(day=1)
    rows = (
        EventMetricsDaily._base_manager.filter(
            organization_id=org_id,
            metric_name__in=METRIC_FIELDS,
            date__gte=min(months),
            date__lt=after_last,
        )
        .annotate(month=TruncMonth("date"))
        .filter(month__in=months)
        .values("organization_id", "month", "metric_name", "project", "tag")
        .annotate(
            metric_value=Sum("metric_value"),
            metric_count=Sum("metric_count"),
            metric_type=Min("metric_type"),
        )
    )
    return [EventMetricsMonthly(**row) for row in rows]


def _empty() -> dict[str, float]:
    return dict.fromkeys(METRIC_FIELDS.values(), 0)


def _finish(values: dict[str, float]) -> dict[str, Any]:
    """Counts as integers (the tables store floats), plus the job total."""
    counts = {k: int(values[k]) for k in ("completed", "failed", "cancelled")}
    return {
        "jobs": sum(counts.values()),
        **counts,
        "pages": int(values["pages"]),
        "cost": values["cost"],
    }


def _ordered(groups: dict[str, dict[str, float]]) -> list[tuple[str, dict[str, Any]]]:
    finished = [(key, _finish(values)) for key, values in groups.items()]
    return sorted(finished, key=lambda item: (-item[1]["jobs"], item[0]))


def usage_breakdown(metrics: QuerySet, ts_field: str) -> dict[str, Any]:
    """Totals, both breakdowns and the trend from one tier's rows in a range.

    Args:
        metrics: An organization's event-metric rows, filtered to the range
        ts_field: The tier's period column
    """
    rows = (
        metrics.filter(metric_name__in=METRIC_FIELDS)
        .annotate(day=TruncDay(ts_field))
        .values("day", "metric_name", "tag")
        .annotate(value=Sum("metric_value"))
        .order_by("day")
    )
    totals = _empty()
    by_extractor: dict[str, dict] = defaultdict(_empty)
    by_key: dict[str, dict] = defaultdict(_empty)
    by_day: dict[str, dict] = defaultdict(_empty)
    for row in rows:
        field = METRIC_FIELDS[row["metric_name"]]
        extractor, _, key_id = row["tag"].partition(":")
        for group in (
            totals,
            by_extractor[extractor],
            by_key[key_id],
            by_day[row["day"].isoformat()[:10]],
        ):
            group[field] += row["value"]

    names = _key_names(by_key)
    # Every deleted key is one line: a job keeps no record of which key it used.
    keys: dict[str, dict] = defaultdict(_empty)
    for key_id, values in by_key.items():
        group = keys[key_id if key_id in names else ""]
        for field, value in values.items():
            group[field] += value
    return {
        "totals": _finish(totals),
        "by_extractor": [
            {"extractor": extractor, **values}
            for extractor, values in _ordered(by_extractor)
        ],
        "by_api_key": [
            {"api_key_id": key_id or None, "api_key_name": names.get(key_id), **values}
            for key_id, values in _ordered(keys)
        ],
        "daily_trend": [
            {"date": day, **_finish(values)} for day, values in by_day.items()
        ],
    }


def _key_names(key_ids: Iterable[str]) -> dict[str, str]:
    keys = AgentKVKey.objects.filter(id__in=[k for k in key_ids if k])
    return {str(pk): name for pk, name in keys.values_list("id", "name")}


def recent_jobs(org_id: str, limit: int) -> list[dict[str, Any]]:
    """The newest jobs, in any status, as recent-activity rows."""
    jobs = (
        _submitted_jobs()
        .filter(organization_id=org_id)
        .annotate(
            tokens=_usage_value("input_tokens") + _usage_value("output_tokens"),
            cost=_usage_value("total_cost"),
        )
        .order_by("-created_at")
        .only(
            "extractor",
            "status",
            "input_name",
            "created_at",
            "dispatched_at",
            "completed_at",
            "files_purged",
            "expires_at",
        )[:limit]
    )
    return [_activity_row(job) for job in jobs]


def _activity_row(job: AgentKVJob) -> dict[str, Any]:
    ran = job.dispatched_at and job.completed_at
    # The job's result and logs return 404 from then on.
    gone = job.files_purged or (job.expires_at and job.expires_at < timezone.now())
    return {
        "id": str(job.id),
        "execution_id": str(job.id),
        "type": "superextract",
        # Empty on jobs stored before the column existed.
        "file_name": (not gone and job.input_name) or f"Job {job.id}",
        "status": job.status,
        "workflow_name": "",
        "created_at": job.created_at.isoformat(),
        "execution_time": (
            (job.completed_at - job.dispatched_at).total_seconds() if ran else None
        ),
        "extractor": job.extractor,
        "total_tokens": int(job.tokens),
        "cost": round(job.cost, 4),
    }
