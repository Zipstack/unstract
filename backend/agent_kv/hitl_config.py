"""Resolving the review configuration that governs one job.

Three places can say how a job is reviewed, and they are tried narrowest
first:

1. the submit request itself (`hitl_queue_name`, `hitl_rules`)
2. the submitting key's own `AgentKVHitlConfig` row
3. the organisation's default row -- the one with no key

**Request-first is a deliberate choice, not a compatibility obligation.** An
earlier version of this docstring justified it with "that contract is already
published"; it was not -- the request fields and this resolver land together.
The real reason is that an integration needs to be able to ask for review of
one batch without an administrator editing configuration. The cost is real
and worth stating: a key holder can send `{"percentage": 0}` and opt out of
the organisation's configured review entirely. There is no lock today. If one
is wanted it belongs on the config row as an explicit field, not as a silent
reordering here.

**One rule, applied per field: the narrowest source that says anything wins.**
So a key that sets only a queue name still inherits the organisation's rules
and TTL, which is the arrangement most organisations actually want -- one rule
set, several queues. The rules document is a single field for this purpose and
is never merged across sources: half of one rule set and half of another is a
configuration nobody wrote and nobody can debug.

**Resolved at submit, not at finalize.** The job row then records what
governed it, so the decision is reproducible from the row alone days later,
and an administrator changing the configuration does not retroactively change
jobs that are already running. The push at finalize reads the job and needs to
know nothing about this module.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from django.conf import settings
from django.db.models import Q

from agent_kv.models import AgentKVHitlConfig

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResolvedHitl:
    """What governs this job, after the three sources have been reconciled."""

    queue_name: str
    rules: dict | None
    ttl_hours: int | None


def _rows(key):
    """The key's row and the organisation default, narrowest first.

    One query. Both rows are tiny and at most two exist per key, so fetching
    them together beats a miss-then-fallback pair -- and the fallback is the
    common case, since most keys will have no row of their own.
    """
    found = AgentKVHitlConfig.objects.filter(
        Q(key=key) | Q(key__isnull=True),
        organization_id=key.organization_id,
    )
    by_scope = {row.key_id: row for row in found}
    return [by_scope.get(key.id), by_scope.get(None)]


def resolve(key, *, requested_queue_name: str = "", requested_rules=None):
    """The effective configuration for a job submitted with `key`.

    `requested_*` are what the request carried, already validated by the
    submit serializer. They are simply the narrowest source.

    **No query at all when the feature is off.** This runs on every submit,
    and the overwhelming majority of jobs never touch review -- a deployment
    with HITL disabled must not pay a round trip per request to be told so.
    The serializer already refuses both request fields while the flag is off,
    so returning them unexamined returns nothing.
    """
    if not settings.AGENT_KV_HITL_ENABLED:
        return ResolvedHitl(queue_name="", rules=None, ttl_hours=None)

    key_row, org_row = _rows(key)

    def first(*candidates):
        for candidate in candidates:
            # Falsy means "said nothing": an empty queue name, a null rules
            # document, an unset TTL. A caller who wants to turn something OFF
            # at a narrower scope is asking for a tri-state, which none of
            # these fields has yet -- and guessing one here would make `""`
            # mean "inherit" in one field and "disable" in another.
            if candidate:
                return candidate
        return None

    queue_name = first(
        requested_queue_name,
        key_row.hitl_queue_name if key_row else None,
        org_row.hitl_queue_name if org_row else None,
    )
    rules = first(
        requested_rules,
        key_row.hitl_rules if key_row else None,
        org_row.hitl_rules if org_row else None,
    )
    ttl_hours = first(
        key_row.ttl_hours if key_row else None,
        org_row.ttl_hours if org_row else None,
    )
    if rules and not queue_name and not requested_rules:
        # Rules with nowhere to send what they select. The config serializer
        # refuses this on write, so reaching it means a row predating that
        # check -- which every row written during this feature's development
        # does.
        #
        # Dropped rather than passed on, because the alternative is what the
        # first review of this code found: the submit serializer refuses
        # rules without a queue, so passing them through 400s EVERY request
        # under the key, naming a field the caller never sent. An
        # administrator's bad configuration must not make the API look broken
        # to someone who cannot see it or fix it.
        #
        # Only for CONFIG-sourced rules. A request that carries rules and no
        # queue is the caller's own error and still earns its 400, which the
        # submit serializer raises.
        logger.warning(
            "agent-kv: key %s resolves review rules but no queue name; "
            "ignoring the rules. Set a queue on the key's review "
            "configuration or on the organisation default.",
            key.id,
        )
        rules = None
    return ResolvedHitl(
        queue_name=queue_name or "",
        rules=rules,
        ttl_hours=ttl_hours,
    )
