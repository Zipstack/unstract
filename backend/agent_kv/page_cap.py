"""Platform page caps for Agent-KV jobs that run on Unstract-paid models or OCR.

A submit that creates platform-funded jobs (see `page_ledger`) is admitted
only when the pages it reserves fit under the organisation's limit. The
deployment's page policy (`get_plugin("agent_kv")["page_policy"]`) says what
the limit is, since when it counts and which code refuses; a support-set
`AgentKVOrganizationPageLimit` row replaces the policy's limit for one
organisation. A deployment without a policy admits no platform-funded work.

A caller on its own models AND its own OCR is never checked: it reserves 0
pages, and `admit` returns before it reads the policy or the database.

Imports nothing from the models at module level, so the type a page policy
returns (`PagePolicy`) can be imported before the app registry is ready.
"""

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from django.db import DatabaseError, connection
from django.db.transaction import TransactionManagementError

from agent_kv.exceptions import PlatformModelsUnavailable, PlatformPagesExhausted

logger = logging.getLogger(__name__)

#: The first key of the two-key advisory lock, which keeps these locks apart
#: from every other user of `pg_advisory_xact_lock` (see `inbox.events`).
_LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtext('agent_kv_page_cap'), hashtext(%s))"


@dataclass(frozen=True)
class PagePolicy:
    """What a deployment's page policy says about one organisation.

    ``limit`` is the platform-funded pages it may use, or None when the
    deployment has none configured (platform-funded submits are then refused).
    ``since`` is when the count starts. ``code`` is the refusal code when the
    limit is reached: one of `PlatformPagesExhausted.ALLOWANCE_EXHAUSTED` /
    `PlatformPagesExhausted.LIMIT_REACHED`.
    """

    limit: int | None
    since: datetime
    code: str


class _Unchecked(Exception):
    """The cap cannot be applied, for a reason that is not an exception elsewhere."""


def org_page_limit(organization_id) -> int | None:
    """The limit support set for one organisation, or None when it has no row.

    `organization_id` is the Organization primary key (`AgentKVJob.organization_id`),
    not the slug. The lookup filters on that explicit id through the model's
    plain manager: the Agent-KV submit route leaves the organisation
    thread-local unset, so a manager that filtered on it would match nothing.
    """
    from agent_kv.models import AgentKVOrganizationPageLimit

    return (
        AgentKVOrganizationPageLimit.objects.filter(organization_id=organization_id)
        .values_list("platform_page_limit", flat=True)
        .first()
    )


def org_lock(organization_id) -> None:
    """Take this organisation's page-cap lock until the transaction ends.

    Serialises the count-then-save of concurrent platform-funded submits for
    one organisation, so two submits at the edge cannot both count the pages
    before either row exists. Other organisations do not wait on it.

    Must be called inside `transaction.atomic()`: in autocommit the lock would
    be released as the statement ends and protect nothing, so that is refused.

    Raises:
        TransactionManagementError: called outside a transaction.
        PlatformModelsUnavailable: the lock could not be taken.
    """
    if not connection.in_atomic_block:
        raise TransactionManagementError(
            "org_lock must be called inside transaction.atomic()"
        )
    try:
        with connection.cursor() as cursor:
            cursor.execute(_LOCK_SQL, [str(organization_id)])
    except DatabaseError as cause:
        logger.error(
            "agent-kv: could not take the page-cap lock for organisation %s; "
            "refusing the platform-funded submit: %s",
            organization_id,
            cause,
        )
        raise PlatformModelsUnavailable() from cause


def _limit_and_usage(organization, plugin) -> tuple[int, int, PagePolicy]:
    """``(limit, pages used since the policy's start, policy)`` for one org."""
    factory = (plugin or {}).get("page_policy")
    if factory is None:
        raise _Unchecked("this deployment has no page policy")
    policy = factory(organization)
    override = org_page_limit(organization.id)
    limit = override if override is not None else policy.limit
    if limit is None:
        raise _Unchecked("no platform page limit is configured for this organisation")
    # Looked up at call time, so a test can stand in for the count.
    from agent_kv import page_ledger

    return limit, page_ledger.platform_pages_used(organization.id, policy.since), policy


def admit(organization, platform_pages: int, plugin: Mapping | None) -> None:
    """Admit a submit reserving ``platform_pages`` platform-funded pages, or refuse it.

    ``platform_pages`` is the reservation of the platform-funded jobs the
    submit creates; 0 (an own-funded submit) returns at once, reading neither
    the policy nor the database. Otherwise the limit is the organisation's
    `org_page_limit` row when it has one, else the policy's, and the submit is
    admitted when the pages used since the policy's start plus this
    reservation fit within it.

    Call it under `org_lock`, in the same transaction as the save of the rows
    it admits: the count is only true until another submit's row lands.

    Fails CLOSED: anything that stops the check from being made -- no policy,
    a policy with no limit, the policy or a count raising -- is a 503, logged
    at ERROR with the organisation and the cause. A `PlatformPagesExhausted`
    raised by the policy itself is passed on unchanged.

    Raises:
        PlatformPagesExhausted: 402; the reservation does not fit. The code is
            the policy's.
        PlatformModelsUnavailable: 503; the cap could not be checked.
    """
    if platform_pages <= 0:
        return
    organization_id = getattr(organization, "id", None)
    try:
        limit, used, policy = _limit_and_usage(organization, plugin)
        admitted = used + platform_pages <= limit
    except PlatformPagesExhausted:
        raise
    except Exception as cause:
        logger.error(
            "agent-kv: the platform page cap could not be checked for "
            "organisation %s; refusing the platform-funded submit: %s",
            organization_id,
            cause,
            exc_info=not isinstance(cause, _Unchecked),
        )
        raise PlatformModelsUnavailable() from cause
    if admitted:
        return
    logger.info(
        "agent-kv: organisation %s refused at its platform page cap "
        "(%s used, %s requested, limit %s)",
        organization_id,
        used,
        platform_pages,
        limit,
    )
    raise PlatformPagesExhausted(
        f"This organisation has used {used} of its {limit} platform-funded pages "
        f"and this submit needs {platform_pages} more. Jobs on your own model and "
        "OCR adapters are not counted.",
        code=policy.code,
    )
