"""Resolving the review configuration that governs one job.

Three places can say how a job is reviewed, and they are tried narrowest
first:

1. the submit request itself (`hitl_queue_name`, `hitl_rules`)
2. the submitting key's own `AgentKVHitlConfig` row
3. the organisation's default row -- the one with no key

Above all three sits `hitl_packet_id`, which only the request can carry. A
packet push is unconditional, so a resolved packet DROPS the rules: they
could only ever have declined a push the packet already decided on. The queue
name is kept alongside it rather than dropped, because it is the coordinate a
caller reads an ordinary review back by and a deployment whose review app
cannot route a packet falls back to it.

Why the request wins, and what that costs, is on `AgentKVHitlConfig` -- one
statement, next to the model the configuration lives on.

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
    #: Request-only, and highest precedence. Non-empty means the push is
    #: unconditional, which is why `rules` is always None beside it.
    packet_id: str = ""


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


def resolve(
    key,
    *,
    requested_queue_name: str = "",
    requested_rules=None,
    requested_packet_id: str = "",
):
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
        return ResolvedHitl(queue_name="", rules=None, ttl_hours=None, packet_id="")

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
    if rules and requested_packet_id:
        # The packet decided; the rules cannot un-decide it. A request that
        # carries BOTH is a 400 from the submit serializer, so reaching here
        # means the rules came from the key's configuration or the
        # organisation default -- which must not 400 a caller who sent neither
        # of them, for the same reason the next branch does not.
        logger.info(
            "agent-kv: job under key %s names review packet %s, so its "
            "configured review rules do not apply -- a packet push is "
            "unconditional",
            key.id,
            requested_packet_id,
        )
        rules = None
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
        packet_id=requested_packet_id,
    )
