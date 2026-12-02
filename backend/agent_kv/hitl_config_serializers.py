"""Reading and writing the standing review configuration for a key.

Validation is deliberately the SAME code the submit request runs through:
`hitl_rules` here is the identical document, checked by the identical
validator. A rule built on the settings screen can be pasted into a request
unchanged, and a new metric is added in one place.
"""

import re

from django.conf import settings
from rest_framework import serializers

from agent_kv.constants import HITL_QUEUE_NAME_RE
from agent_kv.execution_serializers import (
    DepthGuardedJSONField,
    reject_unstorable_json,
)
from agent_kv.hitl_rules import RuleError
from agent_kv.hitl_rules import validate_rules as validate_hitl_rules
from agent_kv.models import AgentKVHitlConfig

#: The review app's own bounds (`HITLSettings.ttl_hours`): 1 to 8640 hours.
#: Its own db_comment calls 8640 "1 year"; it is 360 days. The number is
#: what matters and is restated, not the label.
#: Restated rather than imported because that model lives in a cloud app this
#: repo cannot import -- a mismatch would be caught by the review app refusing
#: the value, which is late but not silent.
_TTL_MIN_HOURS = 1
_TTL_MAX_HOURS = 8640


class AgentKVHitlConfigSerializer(serializers.ModelSerializer):
    """The configuration for one key, or for the organisation default."""

    # Declared, not left to `ModelSerializer`'s plain `JSONField`, for the
    # reason the field's own docstring gives: DRF decodes the value before any
    # validator runs, and on a multipart request `json.loads` raises
    # `RecursionError`, which is a `RuntimeError` and escapes the
    # `(TypeError, ValueError)` it catches. That is a 500 ahead of the feature
    # flag, the byte cap and the rule checks alike. This endpoint takes
    # multipart because nothing stops it: DRF's default parsers include it.
    hitl_rules = DepthGuardedJSONField(required=False, allow_null=True)

    class Meta:
        model = AgentKVHitlConfig
        fields = ["hitl_queue_name", "hitl_rules", "sync_with", "ttl_hours"]

    def validate_hitl_queue_name(self, value):
        if not value:
            return value
        if not settings.AGENT_KV_HITL_ENABLED:
            raise serializers.ValidationError(
                "human review is not available on this deployment"
            )
        if not re.fullmatch(HITL_QUEUE_NAME_RE, value):
            raise serializers.ValidationError(
                "hitl_queue_name may contain only letters, digits, hyphens and "
                "underscores, and must be 1-50 characters"
            )
        return value

    def validate_hitl_rules(self, value):
        if value is None:
            return value
        if not settings.AGENT_KV_HITL_ENABLED:
            raise serializers.ValidationError(
                "human review is not available on this deployment"
            )
        # The flag says the feature is wanted; it does not say this build can
        # evaluate rules. The review app merges from another repository, so a
        # build can carry the push entry point without the gate -- and
        # `_rules_decision` fails OPEN, pushing every rules-carrying job and
        # ignoring the rules. A standing `{"percentage": 1}` would then push
        # 100%, which is the opposite of what the administrator configured.
        #
        # The submit serializer refuses request-carried rules for exactly
        # this. Configured rules reach the same evaluator by the same route,
        # so refusing them here too is what makes that guard mean anything --
        # without it the check was reachable round one way and not the other.
        # Imported here, like every other reach into the review app.
        from agent_kv.hitl import rules_gate_available

        if not rules_gate_available():
            raise serializers.ValidationError(
                "human review rules are not available on this deployment"
            )
        # The same guards the submit path applies, and for the same reason:
        # this writes to a `jsonb` column too, so Infinity, an unpaired
        # surrogate or a NUL would fail at `save()` as a 500 rather than a
        # 400 naming the field.
        size = len(reject_unstorable_json(value, "hitl_rules").encode("utf-8"))
        if size > settings.AGENT_KV_MAX_HITL_RULES_BYTES:
            raise serializers.ValidationError(
                f"hitl_rules is {size} bytes, over the "
                f"{settings.AGENT_KV_MAX_HITL_RULES_BYTES}-byte limit"
            )
        try:
            return validate_hitl_rules(value)
        except RuleError as e:
            raise serializers.ValidationError(str(e)) from e

    def validate_ttl_hours(self, value):
        if value is None:
            return value
        if not _TTL_MIN_HOURS <= value <= _TTL_MAX_HOURS:
            raise serializers.ValidationError(
                f"ttl_hours must be between {_TTL_MIN_HOURS} and {_TTL_MAX_HOURS} "
                f"; leave it unset to use the default"
            )
        return value

    def validate(self, data):
        """Rules need a queue to send what they select to.

        Without this, a `PUT` carrying only `hitl_rules` was accepted, and
        then `resolve()` handed every submit in that scope rules plus an empty
        queue name -- which the submit serializer refuses, so EVERY request
        under the key got a 400 naming `hitl_rules` the caller never sent.
        Only an administrator could undo it, and nothing told them.

        The queue may be inherited, so the effective one is what matters, not
        this row's own field: a key row that sets only rules is fine when the
        organisation default supplies a queue. `resolve()` owns that
        precedence; this repeats only the "is there one at all" question,
        because the alternative is refusing a legitimate arrangement.

        **Only the row being written is checked.** Clearing or deleting the
        organisation default while some key row still carries rules is the
        same misconfiguration arriving from the other side, and it is NOT
        caught here -- this method sees one row, and a write that removes
        rules returns early before the queue is even looked at. `resolve()`
        is what covers that case: it drops rules that reach no queue and
        logs, so review goes quiet rather than every request 400ing. Quiet
        is still wrong; it is just the recoverable kind of wrong.
        """
        rules = data.get("hitl_rules", getattr(self.instance, "hitl_rules", None))
        if not rules:
            return data
        queue = data.get("hitl_queue_name", getattr(self.instance, "hitl_queue_name", ""))
        if queue:
            return data
        # Nothing on this row. The only other source is the organisation
        # default, and only for a key-scoped row -- the default has nothing
        # above it.
        inherited = ""
        scope_key = self.context.get("scope_key")
        if scope_key is not None:
            inherited = (
                AgentKVHitlConfig.objects.filter(
                    key__isnull=True, organization_id=scope_key.organization_id
                )
                .values_list("hitl_queue_name", flat=True)
                .first()
                or ""
            )
        if not inherited:
            raise serializers.ValidationError(
                {
                    "hitl_rules": (
                        "hitl_rules needs a hitl_queue_name: the rules choose "
                        "which jobs are pushed, and the queue is where they "
                        "are pushed to. Set one here, or on the organisation "
                        "default this key inherits from."
                    )
                }
            )
        return data

    def validate_sync_with(self, value):
        """`Queue` is the only destination an Agent-KV key can have.

        The review app's other option, `DB`, means "the workflow's destination
        connector". This API's reserved workflow has no endpoints, so there is
        nothing for `DB` to name -- it would be accepted and then do nothing,
        which is the failure this API refuses everywhere else.
        """
        if value != AgentKVHitlConfig.SYNC_WITH_QUEUE:
            raise serializers.ValidationError(
                "approved results from an Agent-KV key are read back from the "
                "review queue; this API has no destination connector to send "
                "them to"
            )
        return value
