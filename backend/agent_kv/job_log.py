"""A job's execution log: how it is written, and how it is read back.

The executor posts lines through the internal `jobs/<id>/logs/` endpoint while
a job runs; a caller reads them with `GET <job_id>/logs`. Lines never
carry document content, and are deleted with the job's
files (`AgentKVJob.mark_files_purged`).
"""

from datetime import datetime

from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from agent_kv.models import AgentKVJob, AgentKVJobLog, JobLogLevel

MAX_LINES_PER_REPORT = 200
#: Reported lines kept per job. Past this a report is accepted and dropped, so a
#: noisy run cannot grow its log without bound.
MAX_LINES_PER_JOB = 5000
MAX_MESSAGE_CHARS = 2000
MAX_STAGE_CHARS = 32

DEFAULT_PAGE = 200
MAX_PAGE = 1000

_LEVELS = frozenset(JobLogLevel.values)


class LogLineError(ValueError):
    """A reported line that cannot be stored; the message says why."""


def _parse_time(raw) -> datetime:
    if raw in (None, ""):
        return timezone.now()
    try:
        parsed = parse_datetime(raw) if isinstance(raw, str) else None
    except ValueError:
        parsed = None
    if parsed is None:
        raise LogLineError("time must be an ISO 8601 timestamp")
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.utc)
    return parsed


def _clean_line(job_id, index: int, line) -> AgentKVJobLog:
    where = f"lines[{index}]"
    if not isinstance(line, dict):
        raise LogLineError(f"{where} must be an object")
    level = line.get("level")
    if not isinstance(level, str) or level not in _LEVELS:
        raise LogLineError(f"{where}.level must be one of {sorted(_LEVELS)}")
    message = line.get("message")
    if not isinstance(message, str) or not message:
        raise LogLineError(f"{where}.message must be a non-empty string")
    stage = line.get("stage", "")
    if not isinstance(stage, str):
        raise LogLineError(f"{where}.stage must be a string")
    try:
        event_time = _parse_time(line.get("time"))
    except LogLineError as exc:
        raise LogLineError(f"{where}.{exc}") from None
    return AgentKVJobLog(
        job_id=job_id,
        event_time=event_time,
        level=level,
        stage=stage[:MAX_STAGE_CHARS],
        message=message[:MAX_MESSAGE_CHARS],
    )


def append(job: AgentKVJob, lines) -> int:
    """Store `lines` on `job`, up to the per-job cap. Returns how many were kept.

    Raises:
        LogLineError: `lines` is not a list, is too long, or holds a line
            that cannot be stored. Nothing is stored in that case.
    """
    if not isinstance(lines, list):
        raise LogLineError("lines must be a list")
    if len(lines) > MAX_LINES_PER_REPORT:
        raise LogLineError(f"at most {MAX_LINES_PER_REPORT} lines per report")
    rows = [_clean_line(job.id, i, line) for i, line in enumerate(lines)]
    room = MAX_LINES_PER_JOB - AgentKVJobLog.objects.filter(job=job).count()
    rows = rows[: max(room, 0)]
    if rows:
        AgentKVJobLog.objects.bulk_create(rows)
    return len(rows)


def lines_of(job: AgentKVJob):
    """The log rows that belong to `job`, as a queryset.

    For the parent of a multi-extractor job that is its children's lines, plus
    any about the job as a whole (an undelivered notification). `seq` is the row
    id, unique across every job, so one cursor pages the merged log the same way
    it pages one.
    """
    if job.is_multi:
        return AgentKVJobLog.objects.filter(Q(job__parent_id=job.id) | Q(job=job))
    return AgentKVJobLog.objects.filter(job=job)


def read(job: AgentKVJob, *, after: int, min_level: str | None, limit: int) -> list:
    """The job's lines with `seq` above `after`, oldest first.

    A multi-extractor job's lines also carry `extractor`, since they come from
    several runs interleaved; it is null on a line about the job as a whole. A
    single-extractor job's do not: its one
    extractor is already in the status document, and its lines keep the shape
    they have always had.
    """
    multi = job.is_multi
    rows = lines_of(job).filter(id__gt=after)
    if multi:
        rows = rows.select_related("job")
    if min_level is not None:
        floor = AgentKVJobLog.LEVEL_ORDER[min_level]
        rows = rows.filter(
            level__in=[
                lvl for lvl, rank in AgentKVJobLog.LEVEL_ORDER.items() if rank >= floor
            ]
        )
    out = []
    for row in rows.order_by("id")[:limit]:
        line = {
            "seq": row.id,
            "time": row.event_time.isoformat(),
            "level": row.level,
            "stage": row.stage,
            "message": row.message,
        }
        if multi:
            line["extractor"] = row.extractor
        out.append(line)
    return out
