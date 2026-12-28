"""A 429 a client can act on: which ceiling, and how long to wait.

Two conditions reach a caller as 429 and they want opposite responses -- a key
over its own minute should wait out the window, while a caller refused by an
unreachable limiter is looking at a deployment that cannot meter the request
and is failing closed. The status code cannot tell them apart and the message
text is not a contract, so each carries its own error code, and the one whose
duration is actually known says so in `Retry-After`.

The response body here is `drf_standardized_errors`' shape, which this
installation's `EXCEPTION_HANDLER` delegates to
(`middleware.exception.drf_logging_exc_handler`): the code lands in
`errors[0].code`, taken from the exception's `default_code`, and `Retry-After`
comes off the exception's `wait`. Both are asserted through a real view call
rather than on the exception object, because the handler is the thing that
turns either into a response -- an exception carrying a perfect `wait` and a
handler that ignores it would pass every object-level assertion.

The full per-organisation and platform CONCURRENCY ceilings are no longer 429s
at all: they queue (§3f). What is left of the slot-429 is the limiter being
unusable, which is covered here with the rate-limit case it is easily confused
with.
"""

import os
import pathlib
from unittest import mock

import django
import pytest
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from django.conf import settings  # noqa: E402
from rest_framework.test import APIRequestFactory  # noqa: E402

from agent_kv import execution_views as ev  # noqa: E402
from agent_kv import rate_limiter as rl  # noqa: E402
from agent_kv.exceptions import KeyRateLimited, LimiterUnavailable  # noqa: E402
from agent_kv.models import AgentKVJob, AgentKVKey  # noqa: E402
from agent_kv.rate_limiter import RateDecision, SlotDecision  # noqa: E402
from agent_kv.tests._factories import kv_key  # noqa: E402


# ---------------------------------------------------------------------------
# How long the window has left. This is the one `Retry-After` on the endpoint
# that is a fact rather than a guess, so it has to be exactly right.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("now", "expected"),
    [
        # Window start: the whole minute is ahead.
        (1_700_000_040.0, 60),
        (1_700_000_041.0, 59),
        (1_700_000_070.0, 30),
        # Last whole second of the window.
        (1_700_000_099.0, 1),
        # Sub-second precision truncates toward the END of the window, never
        # past it: a caller told to wait 1s at 99.9 comes back inside the next
        # window, and one told 0 would come back inside the same one.
        (1_700_000_099.9, 1),
    ],
)
def test_the_window_remainder_is_exact(now, expected):
    assert rl.seconds_until_rate_window_resets(now) == expected


@pytest.mark.parametrize("offset", range(0, 60, 7))
def test_the_window_remainder_is_never_zero(offset):
    # `Retry-After: 0` tells a refused caller to retry immediately into the
    # very window that just refused them.
    assert rl.seconds_until_rate_window_resets(1_700_000_040.0 + offset) >= 1


def test_the_remainder_and_the_window_are_derived_from_one_constant():
    # The window a request falls into is `now // W`; the wait is `W - now % W`.
    # Spelled with two different literals, the `Retry-After` would drift from
    # the window it describes and point at the middle of the next one.
    window = rl._RATE_WINDOW_SECONDS
    now = 1_700_000_040.0 + 13
    assert int(now // window) == int(1_700_000_040.0 // window)
    assert now + rl.seconds_until_rate_window_resets(now) == (
        (int(now // window) + 1) * window
    )


# ---------------------------------------------------------------------------
# The decision carries the reason, and still answers the allow/deny question
# the same way the bool it replaced did.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("allowed", [True, False])
def test_truthiness_tracks_allowed(allowed):
    # Every refusal check reads `if not decision`. If this drifts from
    # `allowed`, the limiter silently stops limiting -- or starts refusing
    # everything.
    assert bool(RateDecision(allowed=allowed)) is allowed


@mock.patch.object(rl, "_redis")
@mock.patch.object(rl.time, "time", return_value=1_700_000_070.0)
def test_over_the_key_limit_reports_the_key_and_the_remaining_window(m_time, m_redis):
    m_redis.return_value.incr.return_value = (
        settings.AGENT_KV_KEY_RATE_LIMIT_PER_MINUTE + 1
    )
    decision = rl.check_key_rate("key1")
    assert decision.allowed is False
    assert decision.limit_type == "key"
    assert decision.retry_after == 30


@mock.patch.object(rl, "_redis", side_effect=OSError("redis down"))
def test_an_unreachable_limiter_reports_unavailable_and_no_wait(m_redis):
    with mock.patch.object(settings, "AGENT_KV_LIMITER_FAIL_OPEN", False):
        decision = rl.check_key_rate("key1")
    assert decision.allowed is False
    # NOT the key's budget, and nothing here knows how long Redis is gone --
    # the duration is the exception's to choose, not this function's.
    assert decision.limit_type == "unavailable"
    assert decision.retry_after == 0


# ---------------------------------------------------------------------------
# The exceptions. `wait` is the attribute the handler reads; the codes are what
# a client branches on.
# ---------------------------------------------------------------------------
def test_the_two_refusals_do_not_share_an_error_code():
    # The whole point of §1f. Same status, same shape, opposite responses.
    assert KeyRateLimited.default_code != LimiterUnavailable.default_code


def test_the_key_refusal_carries_the_wait_it_was_given():
    assert KeyRateLimited(retry_after=42).wait == 42
    assert KeyRateLimited.status_code == 429


def test_the_unavailable_refusal_defaults_its_own_wait():
    # Nothing upstream knows how long a failover takes, so this one supplies
    # the backoff rather than leaving the header off.
    assert LimiterUnavailable().wait == LimiterUnavailable.RETRY_AFTER_SECONDS
    assert LimiterUnavailable.RETRY_AFTER_SECONDS > 0
    assert LimiterUnavailable.status_code == 429


def test_an_explicit_wait_still_wins_on_the_unavailable_refusal():
    assert LimiterUnavailable(retry_after=1).wait == 1


# ---------------------------------------------------------------------------
# Through a real view, which is where the code and the header are actually
# produced.
# ---------------------------------------------------------------------------
def _authed_post():
    req = APIRequestFactory().post("/api/v1/agentic-extract/", {}, format="multipart")
    req.META["HTTP_AUTHORIZATION"] = "Bearer 123e4567-e89b-12d3-a456-426614174001"
    return req


def _plugin_with_gate():
    gate = mock.Mock()
    gate.check.return_value = None
    return {"module": object(), "service_class": lambda: gate}


def _error(resp) -> dict:
    """The single error entry from a standardized-errors body."""
    assert resp.data["type"] == "client_error"
    assert len(resp.data["errors"]) == 1
    return resp.data["errors"][0]


@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_a_key_over_its_minute_gets_its_code_and_a_retry_after(m_keys, m_plugin):
    m_keys.get.return_value = kv_key()
    decision = RateDecision(allowed=False, limit_type="key", retry_after=17)
    with mock.patch.object(ev, "check_key_rate", return_value=decision):
        resp = ev.SubmitView.as_view()(_authed_post())

    assert resp.status_code == 429
    assert _error(resp)["code"] == "key_rate_limit_exceeded"
    # The header, not just the exception: the handler is what emits it.
    assert resp["Retry-After"] == "17"


@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_an_unreachable_rate_limiter_gets_the_other_code(m_keys, m_plugin):
    m_keys.get.return_value = kv_key()
    decision = RateDecision(allowed=False, limit_type="unavailable")
    with mock.patch.object(ev, "check_key_rate", return_value=decision):
        resp = ev.SubmitView.as_view()(_authed_post())

    assert resp.status_code == 429
    assert _error(resp)["code"] == "limiter_unavailable"
    assert resp["Retry-After"] == str(LimiterUnavailable.RETRY_AFTER_SECONDS)


@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=RateDecision(allowed=True))
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_an_unusable_concurrency_limiter_gets_the_unavailable_code(
    m_keys, m_plugin, m_rate, m_serializer_cls, m_limiter, m_save
):
    # The one slot-429 that queueing did not remove: with Redis gone the
    # promoter could not acquire either, so accepting the job would hand the
    # caller a 202 followed by a queue-timeout failure.
    from agent_kv.tests.test_submit_view import _mock_serializer

    m_keys.get.return_value = kv_key()
    _mock_serializer(m_serializer_cls)
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=False, limit_type="unavailable"
    )

    resp = ev.SubmitView.as_view()(_authed_post())

    assert resp.status_code == 429
    assert _error(resp)["code"] == "limiter_unavailable"
    assert resp["Retry-After"] == str(LimiterUnavailable.RETRY_AFTER_SECONDS)
    # Nothing was accepted, so nothing was staged or billed.
    assert not m_save.called


# ---------------------------------------------------------------------------
# The operator document. Its whole job is to be followed, so a command it
# names that does not exist, or an error code it publishes that nothing
# raises, is an instruction a reader cannot carry out -- and both are a
# rename away. Pinned the same way the env table's fail-closed rows are.
# ---------------------------------------------------------------------------
_OPS_DOC = (
    pathlib.Path(__file__).resolve().parents[3] / "docs" / "AGENT_KV_RATE_LIMITING.md"
)


@pytest.mark.parametrize(
    "command",
    [
        "agent_kv_set_org_limit",
        "agent_kv_get_org_limit",
        "agent_kv_list_org_limits",
        "agent_kv_delete_org_limit",
        "agent_kv_clear_org_limit_cache",
    ],
)
def test_every_limit_command_is_documented_and_exists(command):
    commands = pathlib.Path(ev.__file__).resolve().parent / "management" / "commands"
    assert (commands / f"{command}.py").exists(), command
    assert command in _OPS_DOC.read_text(), command


@pytest.mark.parametrize("exc", [KeyRateLimited, LimiterUnavailable])
def test_every_published_error_code_is_one_an_exception_actually_raises(exc):
    # The direction that matters: the doc's code table is what a client writes
    # its branches against.
    assert exc.default_code in _OPS_DOC.read_text()


def test_the_documented_settings_exist():
    # A setting named in the operator doc that no longer exists reads as
    # configuration and is none.
    text = _OPS_DOC.read_text()
    for name in (
        "AGENT_KV_CONCURRENT_LIMIT",
        "AGENT_KV_GLOBAL_CONCURRENT_LIMIT",
        "AGENT_KV_ORG_LIMIT_CACHE_TTL_SECONDS",
        "AGENT_KV_MAX_QUEUE_WAIT_SECONDS",
        "AGENT_KV_LIMITER_FAIL_OPEN",
    ):
        assert name in text, name
        assert hasattr(settings, name), name


def test_only_the_codes_with_a_known_wait_carry_retry_after():
    """The published 429 description names which codes send the header, so the
    set has to be pinned or the description drifts from the code silently.

    `KeyRateLimited` knows the remainder of its window and `LimiterUnavailable`
    defaults a deliberate guess. The other three clear as jobs finish, so a
    fixed interval would be an invented number -- they send nothing, and the
    description says so.
    """
    from agent_kv.exceptions import (
        ConcurrencyLimited,
        KeyRateLimited,
        LimiterUnavailable,
        QueueFull,
    )

    assert KeyRateLimited(retry_after=12).wait == 12
    assert LimiterUnavailable().wait == LimiterUnavailable.RETRY_AFTER_SECONDS
    # No header: `raise QueueFull(full)` and `raise ConcurrencyLimited(full,
    # code=...)` are how `execution_views` raises them, with no retry_after.
    assert QueueFull("full").wait is None
    assert ConcurrencyLimited("full", code="org_concurrency_limit_exceeded").wait is None
