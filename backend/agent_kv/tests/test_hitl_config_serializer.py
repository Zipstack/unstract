"""What the review-configuration endpoint accepts and refuses.

The first review of this feature found this serializer had **no test at
all**: raising `_TTL_MAX_HOURS` to 999999, turning `validate_sync_with` into
a passthrough, and deleting the queue-name regex each left the suite green.
Nothing downstream re-validates a config-sourced queue name, so a bad one
would reach the review app and be refused there, late and confusingly.

It also had no cross-field check, which was the Critical: a `PUT` carrying
only `hitl_rules` was accepted, and then every submit under the key got a 400
naming a field the caller never sent.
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

from agent_kv import hitl_config_serializers as hcs  # noqa: E402
from agent_kv.hitl_config_serializers import (  # noqa: E402
    _TTL_MAX_HOURS,
    _TTL_MIN_HOURS,
    AgentKVHitlConfigSerializer,
)

_RULES = {"conditions": [{"metric": "found", "op": "eq", "value": False}]}


class _Key:
    def __init__(self):
        self.id = uuid.uuid4()
        self.organization_id = 7


@pytest.fixture(autouse=True)
def _hitl_on(settings):
    settings.AGENT_KV_HITL_ENABLED = True


def _patch_org_default(inherited):
    """Patch only `objects`, never the model class.

    Patching the class replaces `SYNC_WITH_QUEUE` with a `MagicMock`, so
    `validate_sync_with` then refuses the one value it is supposed to accept
    and every test in this file fails for the wrong reason.
    """
    manager = mock.MagicMock()
    manager.filter.return_value.values_list.return_value.first.return_value = inherited
    return mock.patch.object(hcs.AgentKVHitlConfig, "objects", manager)


@pytest.fixture
def no_org_default():
    """No organisation default row exists, so nothing is inherited."""
    with _patch_org_default(None) as manager:
        yield manager


@pytest.fixture
def org_default_with_queue():
    with _patch_org_default("org-queue") as manager:
        yield manager


def _ser(data, scope_key=None):
    return AgentKVHitlConfigSerializer(
        data=data, context={"scope_key": scope_key} if scope_key else {}
    )


class TestTheTtlBounds:
    @pytest.mark.parametrize("bad", [0, -1, _TTL_MAX_HOURS + 1, 999999])
    def test_a_ttl_outside_the_review_app_s_own_range_is_refused(self, bad):
        """Raising `_TTL_MAX_HOURS` to 999999 left the suite green."""
        s = _ser({"sync_with": "Queue", "ttl_hours": bad})
        assert not s.is_valid()
        assert "ttl_hours" in s.errors

    @pytest.mark.parametrize("good", [_TTL_MIN_HOURS, 24, _TTL_MAX_HOURS])
    def test_the_boundaries_themselves_are_accepted(self, good):
        s = _ser({"sync_with": "Queue", "ttl_hours": good})
        assert s.is_valid(), s.errors

    def test_unset_is_allowed_and_means_the_review_app_s_default(self):
        s = _ser({"sync_with": "Queue"})
        assert s.is_valid(), s.errors


class TestSyncWith:
    @pytest.mark.parametrize("bad", ["DB", "db", "", "QUEUE", "Queue "])
    def test_anything_but_QUEUE_is_refused(self, bad):
        """`DB` would be accepted and then do nothing.

        It means "the workflow's destination connector", and this API's
        reserved workflow has no endpoints.

        **What refuses these is the model's `choices`, not
        `validate_sync_with`.** `ModelSerializer` builds a `ChoiceField` from
        `SYNC_WITH_CHOICES`, whose `to_internal_value` rejects all five of
        these before any validator runs -- measured: making the method
        `return value` leaves this test and the suite green. The method is
        defensive depth and a better error message, not the guard, and an
        earlier version of this docstring claimed otherwise.
        """
        s = _ser({"sync_with": bad})
        assert not s.is_valid()
        assert "sync_with" in s.errors


class TestTheQueueNameRegex:
    @pytest.mark.parametrize(
        "bad", ["has space", "has/slash", "a" * 51, "héllo", "semi;colon"]
    )
    def test_a_queue_name_the_review_app_would_refuse_is_refused_here(self, bad):
        """Deleting the regex left the suite green, and nothing downstream
        re-validates a config-sourced queue name."""
        s = _ser({"sync_with": "Queue", "hitl_queue_name": bad})
        assert not s.is_valid()
        assert "hitl_queue_name" in s.errors

    @pytest.mark.parametrize("good", ["invoices", "high-value_2024", "a", "a" * 50])
    def test_an_acceptable_one_is_accepted(self, good):
        s = _ser({"sync_with": "Queue", "hitl_queue_name": good})
        assert s.is_valid(), s.errors


class TestRulesNeedAQueue:
    """The Critical: rules with nowhere to send what they select."""

    def test_rules_with_no_queue_on_the_row_or_the_org_default_are_refused(
        self, no_org_default
    ):
        s = _ser({"sync_with": "Queue", "hitl_rules": _RULES}, scope_key=_Key())
        assert not s.is_valid()
        assert "hitl_rules" in s.errors

    def test_a_queue_on_the_same_row_is_enough(self, no_org_default):
        s = _ser(
            {"sync_with": "Queue", "hitl_queue_name": "invoices", "hitl_rules": _RULES},
            scope_key=_Key(),
        )
        assert s.is_valid(), s.errors

    def test_an_INHERITED_queue_is_enough(self, org_default_with_queue):
        """A key row that sets only rules is a legitimate arrangement."""
        s = _ser({"sync_with": "Queue", "hitl_rules": _RULES}, scope_key=_Key())
        assert s.is_valid(), s.errors

    def test_the_org_default_itself_has_nothing_to_inherit_from(self):
        """No `scope_key`, so no row stands above this one."""
        s = _ser({"sync_with": "Queue", "hitl_rules": _RULES})
        assert not s.is_valid()
        assert "hitl_rules" in s.errors

    def test_a_queue_with_no_rules_is_fine(self, no_org_default):
        """Push everything, which is what the queue alone has always meant."""
        s = _ser(
            {"sync_with": "Queue", "hitl_queue_name": "invoices"}, scope_key=_Key()
        )
        assert s.is_valid(), s.errors


class TestTheRulesDocumentItself:
    def test_it_goes_through_the_SAME_validator_as_a_submit_request(self):
        """A rule built on the screen pastes into a request unchanged."""
        s = _ser(
            {
                "sync_with": "Queue",
                "hitl_queue_name": "invoices",
                "hitl_rules": {"conditions": [{"metric": "nope", "op": "eq", "value": 1}]},
            },
            scope_key=_Key(),
        )
        assert not s.is_valid()
        assert "metric" in str(s.errors)

    def test_a_value_postgres_cannot_store_is_refused_here_too(self, no_org_default):
        """This writes to a `jsonb` column as well."""
        s = _ser(
            {
                "sync_with": "Queue",
                "hitl_queue_name": "invoices",
                "hitl_rules": {"percentage": 10, "x": float("inf")},
            },
            scope_key=_Key(),
        )
        assert not s.is_valid()
        assert "hitl_rules" in s.errors
