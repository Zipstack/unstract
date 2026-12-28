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
_KEY_RULES = {"rule_json": {"id": "key"}}
_REQ_RULES = {"rule_json": {"id": "request"}}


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
            holder["filter_args"] = (a, kw)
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

        The org rule says "review anything not found"; the key carries its own
        tree. The key's row wins entirely -- a merged `{conditions, rule_json}`
        would be a third rule nobody wrote, and under `match: any` it would
        push strictly more than either.
        """
        key = _Key()
        # Both rows carry a queue. `resolve` drops config-sourced rules that
        # reach no queue at all -- deliberately, see
        # `TestRulesWithNoQueueAreDroppedNotPassedOn` -- and this test is
        # about which rule SET wins, not about queues.
        rows["rows"] = [
            _Row(queue="org-queue", rules=_ORG_RULES),
            _Row(key_id=key.id, queue="key-queue", rules=_KEY_RULES),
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


class TestTheTenantScopeIsAsserted:
    def test_the_lookup_is_scoped_to_the_key_s_organisation(self, rows):
        """Deleting `organization_id=` left the whole suite green.

        Without it, one organisation's default row governs another's keys --
        the config table is not organisation-partitioned by anything else,
        and `key=` alone matches nothing for the default row by design.
        """
        key = _Key()
        _resolve(key)
        _args, kwargs = rows["filter_args"]
        assert kwargs.get("organization_id") == key.organization_id


class TestRulesWithNoQueueAreDroppedNotPassedOn:
    """The worst defect the first review of this feature found.

    Config carrying rules and no queue made the submit serializer refuse
    EVERY request under the key, naming `hitl_rules` the caller never sent.
    The config endpoint now refuses that on write; this is the other half,
    for rows written before it existed -- which is every row written during
    development.
    """

    def test_config_rules_with_no_queue_anywhere_are_dropped(self, rows, caplog):
        key = _Key()
        rows["rows"] = [_Row(key_id=key.id, rules=_KEY_RULES)]
        got = _resolve(key)
        assert got.rules is None
        assert got.queue_name == ""
        assert "no queue name" in caplog.text

    def test_an_inherited_queue_is_enough_to_keep_them(self, rows):
        """A key row that sets only rules is a legitimate arrangement."""
        key = _Key()
        rows["rows"] = [
            _Row(queue="org-queue"),
            _Row(key_id=key.id, rules=_KEY_RULES),
        ]
        got = _resolve(key)
        assert got.rules == _KEY_RULES
        assert got.queue_name == "org-queue"

    def test_REQUEST_rules_with_no_queue_are_NOT_dropped(self, rows):
        """They are the caller's own error, and the view answers with a 400.

        Dropping them here would turn a caller's mistake into a silent
        push-everything, which is the opposite of what the 400 is for.
        """
        key = _Key()
        got = _resolve(key, requested_rules=_REQ_RULES)
        assert got.rules == _REQ_RULES
        assert got.queue_name == ""


class TestANamedPacketOutranksEverything:
    """`hitl_packet_id` is request-only and sits above all three sources.

    A packet push is unconditional, so rules beside one could only ever have
    declined a push the packet already decided on. The request-carried
    collision is a 400 from the submit serializer; this is the other half --
    rules that came from CONFIGURATION, which must not 400 a caller who never
    sent them.
    """

    def test_configured_rules_are_dropped_beside_a_packet(self, rows, caplog):
        key = _Key()
        rows["rows"] = [_Row(key_id=key.id, queue="invoices", rules=_KEY_RULES)]

        with caplog.at_level("INFO", logger=hitl_config.logger.name):
            got = _resolve(key, requested_packet_id="pkt_4f2a")

        assert got.packet_id == "pkt_4f2a"
        assert got.rules is None
        # The queue is KEPT: it is the coordinate an ordinary review is read
        # back by, and the fallback when a deployment cannot route a packet.
        assert got.queue_name == "invoices"
        assert "a packet push is unconditional" in caplog.text

    def test_a_packet_alone_resolves_to_a_packet_alone(self, rows):
        got = _resolve(_Key(), requested_packet_id="pkt_4f2a")
        assert got.packet_id == "pkt_4f2a"
        assert got.queue_name == ""
        assert got.rules is None

    def test_a_packet_does_not_invent_a_queue(self, rows):
        # `SubmitView`'s "rules need a queue" check runs on the resolved
        # object; a packet clears the rules, so that check cannot fire and a
        # packet-only submit must not be refused for having no queue.
        rows["rows"] = [_Row(rules=_ORG_RULES)]
        got = _resolve(_Key(), requested_packet_id="pkt_4f2a")
        assert got.rules is None
        assert got.queue_name == ""

    def test_nothing_resolves_when_the_feature_is_off(self, rows, settings):
        settings.AGENT_KV_HITL_ENABLED = False
        got = _resolve(_Key(), requested_packet_id="pkt_4f2a")
        # Not a MagicMock default and not the packet: the serializer refuses
        # the field while the flag is off, so this is the belt-and-braces half.
        assert got.packet_id == ""
        assert got.queue_name == ""

    def test_no_configuration_row_can_supply_a_packet(self, rows):
        # Deliberate: a standing packet would send every job a key ever runs
        # into one packet, which is not what a packet is for. The row model
        # carries no such field, and this pins that the resolver does not
        # start reading one.
        rows["rows"] = [_Row(queue="invoices", rules=_KEY_RULES)]
        assert _resolve(_Key()).packet_id == ""
