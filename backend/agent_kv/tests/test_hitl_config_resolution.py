"""Which review configuration governs a job, when three places can say.

The request, the key's own row, and the organisation default. These pin the
precedence and the one thing it must never do: blend two rule sets into a
configuration nobody wrote.
"""

import os
import uuid
from unittest import mock

import django
import pytest
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from agent_kv import hitl_config  # noqa: E402

_ORG_RULES = {"conditions": [{"metric": "found", "op": "eq", "value": False}]}
_KEY_RULES = {"percentage": 10}
_REQ_RULES = {"percentage": 100}


class _Key:
    def __init__(self):
        self.id = uuid.uuid4()
        self.organization_id = 7


class _Row:
    """An `AgentKVHitlConfig` row. `key_id` None is the organisation default."""

    def __init__(self, key_id=None, queue="", rules=None, ttl=None):
        self.key_id = key_id
        self.hitl_queue_name = queue
        self.hitl_rules = rules
        self.ttl_hours = ttl


@pytest.fixture
def rows(settings):
    """Stands in for the config table; tests hand it the rows that exist."""
    settings.AGENT_KV_HITL_ENABLED = True
    with mock.patch.object(hitl_config, "AgentKVHitlConfig") as model:
        holder = {"rows": []}

        def _filter(*a, **kw):
            return holder["rows"]

        model.objects.filter.side_effect = _filter
        yield holder


def _resolve(key, **req):
    return hitl_config.resolve(key, **req)


class TestPrecedence:
    def test_nothing_configured_anywhere_resolves_to_nothing(self, rows):
        key = _Key()
        got = _resolve(key)
        assert got.queue_name == ""
        assert got.rules is None
        assert got.ttl_hours is None

    def test_the_organisation_default_applies_to_a_key_with_no_row(self, rows):
        key = _Key()
        rows["rows"] = [_Row(queue="org-queue", rules=_ORG_RULES, ttl=48)]
        got = _resolve(key)
        assert got.queue_name == "org-queue"
        assert got.rules == _ORG_RULES
        assert got.ttl_hours == 48

    def test_the_keys_own_row_beats_the_organisation_default(self, rows):
        key = _Key()
        rows["rows"] = [
            _Row(queue="org-queue", rules=_ORG_RULES, ttl=48),
            _Row(key_id=key.id, queue="key-queue", rules=_KEY_RULES, ttl=2),
        ]
        got = _resolve(key)
        assert got.queue_name == "key-queue"
        assert got.rules == _KEY_RULES
        assert got.ttl_hours == 2

    def test_the_request_beats_both(self, rows):
        key = _Key()
        rows["rows"] = [
            _Row(queue="org-queue", rules=_ORG_RULES),
            _Row(key_id=key.id, queue="key-queue", rules=_KEY_RULES),
        ]
        got = _resolve(
            key, requested_queue_name="req-queue", requested_rules=_REQ_RULES
        )
        assert got.queue_name == "req-queue"
        assert got.rules == _REQ_RULES


class TestInheritanceIsPerField:
    def test_a_key_that_sets_only_a_queue_inherits_the_rules(self, rows):
        """The arrangement most organisations want: one rule set, many queues."""
        key = _Key()
        rows["rows"] = [
            _Row(queue="org-queue", rules=_ORG_RULES, ttl=48),
            _Row(key_id=key.id, queue="key-queue"),
        ]
        got = _resolve(key)
        assert got.queue_name == "key-queue"
        assert got.rules == _ORG_RULES
        assert got.ttl_hours == 48

    def test_a_request_that_names_only_a_queue_inherits_the_rules(self, rows):
        key = _Key()
        rows["rows"] = [_Row(key_id=key.id, rules=_KEY_RULES)]
        got = _resolve(key, requested_queue_name="req-queue")
        assert got.queue_name == "req-queue"
        assert got.rules == _KEY_RULES


class TestRuleSetsAreNeverBlended:
    def test_a_narrower_rule_set_replaces_the_wider_one_whole(self, rows):
        """Half of one rule set and half of another is nobody's configuration.

        The org rule says "review anything not found"; the key says "sample
        10%". The key's row wins entirely -- a merged `{conditions, percentage}`
        would be a third rule nobody wrote, and under `match: any` it would
        push strictly more than either.
        """
        key = _Key()
        rows["rows"] = [
            _Row(rules=_ORG_RULES),
            _Row(key_id=key.id, rules=_KEY_RULES),
        ]
        got = _resolve(key)
        assert got.rules == _KEY_RULES
        assert "conditions" not in got.rules


class TestTheResolvedConfigIsReadOnly:
    def test_it_cannot_be_mutated_after_resolution(self, rows):
        """Frozen so a later stage cannot quietly edit what governed the job.

        The result is stamped onto the job row and is the record of what the
        job was accepted under.
        """
        key = _Key()
        got = _resolve(key)
        with pytest.raises(Exception):
            got.queue_name = "something-else"


class TestTheFeatureFlagShortCircuits:
    """Every submit calls this, and most deployments have HITL off.

    An unconditional lookup would be one round trip per request to be told
    there is no configuration -- on the request path, for a feature the
    deployment is not using.
    """

    def test_no_query_is_made_while_hitl_is_off(self, rows, settings):
        settings.AGENT_KV_HITL_ENABLED = False
        got = _resolve(_Key(), requested_queue_name="req", requested_rules=_REQ_RULES)
        assert got.queue_name == ""
        assert got.rules is None
        hitl_config.AgentKVHitlConfig.objects.filter.assert_not_called()

    def test_the_query_is_made_while_hitl_is_on(self, rows):
        _resolve(_Key())
        hitl_config.AgentKVHitlConfig.objects.filter.assert_called_once()
