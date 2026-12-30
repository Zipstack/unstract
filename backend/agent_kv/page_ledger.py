"""The page ledger: who paid for a job's models and OCR, and what it is billable for.

A job is platform-funded when any part of it runs on Unstract's keys: a
``platform:<role>`` adapter id, or a free-signup adapter. The funding is fixed
at submit and recorded on the job row.

Two counts are kept apart. The page cap counts Unstract's SPEND: each
platform-funded job that was dispatched, whatever its outcome, or that is still
waiting or running counts its reservation (`reservation_pages`), so a cancel or
a failure after OCR and model calls were paid for does not hand the pages back.
Billing reads ``pages_billable``, written in the same UPDATE that completes a
job (or that keeps a cancelled job's result), and never on a multi-extractor
parent, whose children carry it.
"""

from collections.abc import Mapping
from datetime import datetime
from uuid import UUID

from django.db.models import Case, F, IntegerField, Q, Sum, Value, When
from django.db.models.functions import Coalesce, NullIf

from agent_kv import platform_models
from agent_kv.constants import MULTI_EXTRACTOR_NAME
from agent_kv.models import AgentKVJob, Funding, JobStatus

_LLM_ROLES = ("llm", "lite_llm", "ink_llm")
_OCR_ROLES = ("x2text",)


def _funding_of_roles(
    adapters: Mapping[str, str], roles: tuple[str, ...], free_trial_ids: set[str]
) -> str:
    values = [adapters.get(role) for role in roles]
    if any(platform_models.is_platform_id(v) for v in values):
        return Funding.PLATFORM
    if any(v in free_trial_ids for v in values if v):
        return Funding.FREE_TRIAL
    return Funding.OWN


def funding_of(adapters: Mapping[str, str], free_trial_ids: set[str]) -> tuple[str, str]:
    """``(llm_funding, ocr_funding)`` for a job's role map.

    PLATFORM beats FREE_TRIAL beats OWN, per side: the LLM side looks at
    ``llm``, ``lite_llm`` and ``ink_llm``, the OCR side at ``x2text``.
    """
    return (
        _funding_of_roles(adapters, _LLM_ROLES, free_trial_ids),
        _funding_of_roles(adapters, _OCR_ROLES, free_trial_ids),
    )


def free_trial_adapter_ids(adapters: Mapping[str, str], organization_id) -> set[str]:
    """The ids among the map's adapter UUIDs that are free-signup adapters (one query).

    ``organization_id`` is the Organization FK value. **`_base_manager`, not
    `.objects`:** `AdapterInstance.objects` filters by the request-local
    `UserContext` organisation, which is unset on the Agent-KV submit route, so
    it would match nothing and every free-signup adapter would read as the
    caller's own. The explicit ``organization_id`` is the only org filter; see
    `execution_views._lookup_adapter` for the full account.
    """
    from adapter_processor_v2.models import AdapterInstance

    uuids = set()
    for value in adapters.values():
        try:
            uuids.add(UUID(str(value)))
        except (ValueError, TypeError):
            continue  # a ``platform:`` id, or not an id at all
    if not uuids:
        return set()
    found = AdapterInstance._base_manager.filter(
        id__in=uuids, is_friction_less=True, organization_id=organization_id
    )
    return {str(pk) for pk in found.values_list("id", flat=True)}


def is_platform_funded(llm_funding: str, ocr_funding: str) -> bool:
    """True when either side runs on Unstract's keys."""
    return llm_funding != Funding.OWN or ocr_funding != Funding.OWN


def _reported_pages(usage_summary: object) -> int | None:
    pages = usage_summary.get("pages") if isinstance(usage_summary, dict) else None
    if isinstance(pages, int) and not isinstance(pages, bool) and pages >= 0:
        return pages
    return None


def billable_pages(usage_summary: dict | None, pages_total: int | None) -> int:
    """The pages a completed job is billable for.

    What the executor reports it processed (``usage_summary["pages"]``) when that
    is a non-negative int, else the job's ``pages_total``, else 1.
    """
    reported = _reported_pages(usage_summary)
    if reported is not None:
        return reported
    return pages_total if pages_total is not None else 1


def billable_pages_expr(usage_summary: dict | None):
    """``billable_pages`` as a SQL expression, for use inside a guarded UPDATE.

    NULL on a multi-extractor parent row, in every path that writes it
    (`AgentKVJob.mark_terminal`, `attach_result_to_cancelled`, and so the
    roll-up): the parent runs nothing, and its usage is its children's summed,
    so a value there would bill the document twice. Billing reads the child
    rows, each one extractor run.
    """
    reported = _reported_pages(usage_summary)
    if reported is not None:
        pages = Value(reported, output_field=IntegerField())
    else:
        pages = Coalesce(F("pages_total"), Value(1), output_field=IntegerField())
    return Case(
        When(extractor=MULTI_EXTRACTOR_NAME, then=Value(None)),
        default=pages,
        output_field=IntegerField(),
    )


def reservation_pages(pages_total: int | None) -> int:
    """What a platform-funded job reserves under the page cap, and counts there.

    The whole document, because every page is OCR'd whatever the page range
    says; 1 for a document with no page count (not a PDF) or a count of 0.
    Never 0, so every platform-funded job is checked and counted.
    `reservation_pages_expr` is the same rule in SQL: the submit reserves with
    this and `platform_pages_used` counts with that, so the two cannot drift.
    """
    return pages_total or 1


def reservation_pages_expr():
    """``reservation_pages`` as a SQL expression over the row's ``pages_total``."""
    return Coalesce(
        NullIf(F("pages_total"), Value(0)), Value(1), output_field=IntegerField()
    )


#: The rows whose reservation the cap counts: still waiting or running, or
#: dispatched at some point (OCR and model calls were paid for) whatever the
#: outcome. A row that reached a terminal status without ever being dispatched
#: spent nothing and counts 0.
_SPENT_OR_IN_FLIGHT = Q(
    status__in=(JobStatus.PENDING, JobStatus.DISPATCHED, JobStatus.RUNNING)
) | Q(dispatched_at__isnull=False)


def platform_pages_used(organization_id, since: datetime) -> int:
    """Platform-funded pages an organisation has used since ``since``.

    Counts Unstract's spend, not the bill: every platform-funded job created
    since ``since`` that is PENDING / DISPATCHED / RUNNING, or was dispatched
    (whatever its terminal status: COMPLETED, FAILED, or CANCELLED with or
    without a result), counts its reservation (`reservation_pages`). A job that
    reached a terminal status without being dispatched counts 0. A
    multi-extractor parent never counts: its children do, each at its own
    reservation, including a follower that reports 0 billable pages.
    ``pages_billable`` is not read here.
    """
    total = (
        AgentKVJob.objects.filter(organization_id=organization_id, created_at__gte=since)
        .filter(~Q(llm_funding=Funding.OWN) | ~Q(ocr_funding=Funding.OWN))
        .exclude(extractor=MULTI_EXTRACTOR_NAME)
        .filter(_SPENT_OR_IN_FLIGHT)
        .aggregate(total=Sum(reservation_pages_expr()))["total"]
    )
    return int(total or 0)
