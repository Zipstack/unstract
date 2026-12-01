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
from agent_kv.models import AgentKVHitlConfig  # noqa: E402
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


@pytest.fixture(autouse=True)
def _review_app_present():
    """These tests describe a deployment that can evaluate review rules.

    The review app is not installed in this repo's test environment at all,
    so without this the availability probe would refuse every `hitl_rules`
    write below -- instead of the thing each test is about.
    `TestRulesTheBuildCannotApply` patches it the other way.
    """
    with mock.patch("agent_kv.hitl.rules_gate_available", return_value=True):
        yield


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


class TestRulesTheBuildCannotApply:
    """The gate the submit path has, applied to the standing configuration.

    `_rules_decision` fails OPEN: with no evaluator it pushes every job and
    ignores the rules. A configured `{"percentage": 1}` would then push 100%
    of them -- the opposite of what was asked, with a log line to say so.
    """

    def test_rules_are_refused_when_the_evaluator_is_absent(self, no_org_default):
        with mock.patch("agent_kv.hitl.rules_gate_available", return_value=False):
            s = _ser(
                {
                    "sync_with": "Queue",
                    "hitl_queue_name": "invoices",
                    "hitl_rules": {"percentage": 1},
                },
                scope_key=_Key(),
            )
            assert not s.is_valid()
            assert "not available" in str(s.errors["hitl_rules"])

    def test_a_queue_with_no_rules_is_still_accepted(self, no_org_default):
        """Only the rules need the evaluator; the queue alone predates it."""
        with mock.patch("agent_kv.hitl.rules_gate_available", return_value=False):
            s = _ser(
                {"sync_with": "Queue", "hitl_queue_name": "invoices"},
                scope_key=_Key(),
            )
            assert s.is_valid(), s.errors


def test_hitl_rules_is_depth_guarded_on_THIS_serializer_too():
    """The field DRF decodes, so a validator cannot guard it.

    A multipart `PUT` tags the part as a JSON string and `to_internal_value`
    runs `json.loads`, catching only `(TypeError, ValueError)`;
    `RecursionError` is a `RuntimeError` and escapes, ahead of the flag, the
    byte cap and the rule checks alike. `ModelSerializer` would have built a
    plain `JSONField` here, which is how this endpoint had the 500 the submit
    endpoint had already been fixed for.
    """
    from django.http import QueryDict
    from rest_framework import serializers as drf

    from agent_kv.execution_serializers import DepthGuardedJSONField

    field = AgentKVHitlConfigSerializer().fields["hitl_rules"]
    assert isinstance(field, DepthGuardedJSONField)

    source = QueryDict(mutable=True)
    source["hitl_rules"] = "[" * 9998
    value = field.get_value(source)
    assert getattr(value, "is_json_string", False)
    with pytest.raises(drf.ValidationError) as caught:
        field.to_internal_value(value)
    assert "nested too deeply" in str(caught.value)


class TestTheInheritanceLookupIsItselfScoped:
    """Now that the view actually passes `scope_key`, this query is live.

    It was dead before, so these were doubly unverified: removing
    `organization_id=` or `key__isnull=True` both survived the suite. Without
    the org filter, ANOTHER organisation's default queue would satisfy the
    check and let a rules-only row through.
    """

    def test_it_asks_only_for_this_organisations_default(self):
        key = _Key()
        with _patch_org_default("org-queue") as manager:
            s = _ser({"sync_with": "Queue", "hitl_rules": _RULES}, scope_key=key)
            assert s.is_valid(), s.errors

        kwargs = manager.filter.call_args.kwargs
        assert kwargs.get("organization_id") == key.organization_id
        # The DEFAULT row, not any row in the org -- a sibling key's queue
        # is not inherited by this one.
        assert kwargs.get("key__isnull") is True


class TestWritingOverAnExistingRow:
    """Every PUT to an existing row takes the `self.instance` fallbacks.

    DRF supplies no default for `hitl_queue_name` or `hitl_rules`, so an
    omitted field is absent from `validated_data` and `validate()` reads it
    off the instance. No test passed `instance=` at all, so the path the
    endpoint always takes when a row exists was untested -- and both
    fallbacks survived being removed.
    """

    def test_rules_already_on_the_row_still_need_a_queue(self):
        existing = mock.Mock(hitl_queue_name="", hitl_rules=_RULES)
        with _patch_org_default(None):
            s = AgentKVHitlConfigSerializer(
                existing, data={"sync_with": "Queue"}, context={"scope_key": _Key()}
            )
            assert not s.is_valid()
            assert "hitl_rules" in s.errors

    def test_a_queue_already_on_the_row_satisfies_new_rules(self):
        existing = mock.Mock(hitl_queue_name="invoices", hitl_rules=None)
        with _patch_org_default(None):
            s = AgentKVHitlConfigSerializer(
                existing,
                data={"sync_with": "Queue", "hitl_rules": _RULES},
                context={"scope_key": _Key()},
            )
            assert s.is_valid(), s.errors


def test_the_ttl_ceiling_is_the_review_apps_own_number():
    """Pinned as a literal, because it is a deliberate restatement.

    `_TTL_MAX_HOURS` cannot be imported -- it lives in a cloud app this repo
    does not have -- so the only thing keeping the two in step is this
    number. Raising it to 20000 survived the suite, because the bounds
    parametrization used `_TTL_MAX_HOURS + 1`, which tracks the mutant.
    """
    assert _TTL_MIN_HOURS == 1
    assert _TTL_MAX_HOURS == 8640


def test_the_queue_only_rule_is_enforced_by_the_MODEL_not_the_validator():
    """Pins the pair, since either one alone would be the whole guard.

    `ModelSerializer` builds a `ChoiceField` from `SYNC_WITH_CHOICES`, and
    that is what refuses every bad value -- `validate_sync_with` only ever
    sees `"Queue"`. Removing the choices would make the validator the guard;
    removing the validator leaves the choices. This asserts they agree, so
    neither can be dropped silently.
    """
    assert AgentKVHitlConfig.SYNC_WITH_CHOICES == [
        (AgentKVHitlConfig.SYNC_WITH_QUEUE, "Queue")
    ]
    field = AgentKVHitlConfigSerializer().fields["sync_with"]
    assert set(field.choices) == {AgentKVHitlConfig.SYNC_WITH_QUEUE}
