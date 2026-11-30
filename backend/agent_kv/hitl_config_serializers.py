"""Reading and writing the standing review configuration for a key.

Validation is deliberately the SAME code the submit request runs through:
`hitl_rules` here is the identical document, checked by the identical
validator. A rule built on the settings screen can be pasted into a request
unchanged, and a new metric is added in one place.
"""

import json
import re

from django.conf import settings
from rest_framework import serializers

from agent_kv.constants import HITL_QUEUE_NAME_RE
from agent_kv.hitl_rules import RuleError
from agent_kv.hitl_rules import validate_rules as validate_hitl_rules
from agent_kv.models import AgentKVHitlConfig

#: The review app's own bounds (`HITLSettings.ttl_hours`): 1 hour to 1 year.
#: Restated rather than imported because that model lives in a cloud app this
#: repo cannot import -- a mismatch would be caught by the review app refusing
#: the value, which is late but not silent.
_TTL_MIN_HOURS = 1
_TTL_MAX_HOURS = 8640


class AgentKVHitlConfigSerializer(serializers.ModelSerializer):
    """The configuration for one key, or for the organisation default."""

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
        size = len(json.dumps(value).encode("utf-8"))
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
                f"(1 hour to 1 year); leave it unset to use the default"
            )
        return value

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
