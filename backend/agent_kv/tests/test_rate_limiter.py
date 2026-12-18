import os
import pathlib
import time
import re
from unittest import mock

import django
import pytest
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from django.conf import settings  # noqa: E402

from agent_kv import rate_limiter as rl  # noqa: E402


@mock.patch.object(rl, "_org_limit", side_effect=lambda _, **_kw: settings.AGENT_KV_CONCURRENT_LIMIT)
@mock.patch.object(rl, "_redis")
@mock.patch.object(rl.time, "time", return_value=1_700_000_000.0)
def test_acquire_under_limit(m_time, m_redis, m_limit):
    """Acquire is ONE atomic server-side script call (trim, count, add,
    expire) -- never a client-side ``ZCARD`` followed by ``ZADD``, which is a
    check-then-act race that let 6 concurrent submits through a limit of 5
    in the 13b integration run. The e2e concurrency scenario is the real
    proof; this pins the script's inputs.
    """
    mock_redis = m_redis.return_value
    mock_redis.eval.return_value = 1

    assert rl.AgentKVConcurrencyLimiter.acquire_slot("org1", "job1").acquired is True

    key = "agent_kv:inflight:org1"
    mock_redis.eval.assert_called_once()
    args = mock_redis.eval.call_args[0]
    (
        script,
        numkeys,
        called_key,
        global_key,
        member,
        now,
        ttl_cut,
        limit,
        expire,
        global_limit,
    ) = args
    assert script is rl.AgentKVConcurrencyLimiter._ACQUIRE_SCRIPT
    # BOTH sets are passed as KEYS, so the platform ceiling is enforced in the
    # same atomic step as the per-organisation one.
    assert (numkeys, called_key, global_key, member) == (
        2,
        key,
        rl.GLOBAL_INFLIGHT_KEY,
        "job1",
    )
    assert now == 1_700_000_000.0
    assert ttl_cut == 1_700_000_000.0 - rl._SLOT_TTL_SECONDS
    assert limit == settings.AGENT_KV_CONCURRENT_LIMIT
    assert expire == rl._SLOT_TTL_SECONDS
    assert global_limit == rl._global_limit()
    # No client-side check-then-act calls remain.
    assert not mock_redis.zcard.called
    assert not mock_redis.zadd.called
    # Self-heal-before-check-before-acquire ordering lives inside the script.
    body = script
    assert body.index("ZREMRANGEBYSCORE") < body.index("ZCARD") < body.index("ZADD")


@mock.patch.object(rl, "_redis")
def test_acquire_at_limit_refused(m_redis):
    m_redis.return_value.eval.return_value = 0
    assert rl.AgentKVConcurrencyLimiter.acquire_slot("org1", "job1").acquired is False


@mock.patch.object(rl, "_redis")
def test_release_removes_member_from_both_sets(m_redis):
    """Release clears the per-org AND the platform set.

    Missing the platform set leaks one slot per completed job, so the
    installation stops accepting work six hours later -- and nothing raises.
    """
    rl.AgentKVConcurrencyLimiter.release("org1", "job1")
    pipe = m_redis.return_value.pipeline.return_value
    assert pipe.zrem.call_args_list == [
        mock.call("agent_kv:inflight:org1", "job1"),
        mock.call(rl.GLOBAL_INFLIGHT_KEY, "job1"),
    ]
    pipe.execute.assert_called_once()


@mock.patch.object(rl, "_redis")
def test_redis_error_during_the_script_fails_closed(m_redis):
    """Was `test_redis_error_fails_open`, asserting `is True`.

    It pinned the defect as the contract: an error mid-script removed the
    concurrency ceiling and the API kept accepting billable work. The failure
    now surfaces as a 429 at the caller (`RateLimited`), which is recoverable;
    an unbounded fan-out is not. See `AGENT_KV_LIMITER_FAIL_OPEN` for the
    deliberate waiver.
    """
    m_redis.return_value.eval.side_effect = ConnectionError("down")
    with mock.patch.object(settings, "AGENT_KV_LIMITER_FAIL_OPEN", False):
        assert rl.AgentKVConcurrencyLimiter.acquire_slot("org1", "job1").acquired is False


@mock.patch.object(rl, "_redis")
@mock.patch.object(rl.time, "time", return_value=1_700_000_000.0)
def test_key_rate_over_limit(m_time, m_redis):
    mock_redis = m_redis.return_value
    mock_redis.incr.return_value = 61

    decision = rl.check_key_rate("key1")
    assert decision.allowed is False
    assert decision.limit_type == "key"

    expected_window = int(1_700_000_000.0 // 60)
    expected_key = f"agent_kv:rate:key1:{expected_window}"
    mock_redis.incr.assert_called_once_with(expected_key)
    mock_redis.expire.assert_called_once_with(expected_key, 120)


@mock.patch.object(rl, "_redis")
@mock.patch.object(rl.time, "time", return_value=1_700_000_000.0)
def test_key_rate_under_limit(m_time, m_redis):
    mock_redis = m_redis.return_value
    mock_redis.incr.return_value = 3

    assert rl.check_key_rate("key1").allowed is True

    expected_window = int(1_700_000_000.0 // 60)
    expected_key = f"agent_kv:rate:key1:{expected_window}"
    mock_redis.incr.assert_called_once_with(expected_key)
    mock_redis.expire.assert_called_once_with(expected_key, 120)


# ---------------------------------------------------------------------------
# Backend-unavailable behaviour. Both limiters used to `return True` on ANY
# Redis exception, which is the one failure mode invisible from outside: a
# Sentinel failover or pool exhaustion removed the concurrency ceiling AND the
# per-key rate ceiling simultaneously, while the API went on returning 202s for
# billable LLM work with only a per-request `logger.warning` to show for it.
# ---------------------------------------------------------------------------


@mock.patch.object(rl, "_redis", side_effect=OSError("redis down"))
def test_concurrency_limiter_fails_closed_by_default(m_redis):
    with mock.patch.object(settings, "AGENT_KV_LIMITER_FAIL_OPEN", False):
        assert rl.AgentKVConcurrencyLimiter.acquire_slot("org1", "job1").acquired is False


@mock.patch.object(rl, "_redis", side_effect=OSError("redis down"))
def test_key_rate_limiter_fails_closed_by_default(m_redis):
    with mock.patch.object(settings, "AGENT_KV_LIMITER_FAIL_OPEN", False):
        assert rl.check_key_rate("key1").allowed is False


@mock.patch.object(rl, "_redis", side_effect=OSError("redis down"))
def test_limiters_fail_open_only_when_the_setting_says_so(m_redis):
    """The waiver stays available -- availability-over-accounting is a real
    operational choice -- but it has to be made deliberately, in config, rather
    than being the implicit behaviour of an `except` block.
    """
    with mock.patch.object(settings, "AGENT_KV_LIMITER_FAIL_OPEN", True):
        assert rl.AgentKVConcurrencyLimiter.acquire_slot("org1", "job1").acquired is True
        assert rl.check_key_rate("key1").allowed is True


# `_org_limit` is pinned here so the assertion stays exactly two records: the
# ceiling lookup has its own error path, and leaving it live would make this
# test about resolving a ceiling without a database rather than about Redis.
@mock.patch.object(rl, "_org_limit", return_value=5)
@mock.patch.object(rl, "_redis", side_effect=OSError("redis down"))
def test_limiter_unavailability_is_logged_at_error_level(m_redis, m_limit, caplog):
    """`logger.exception`, not `logger.warning`. The old level is part of why
    this sat unnoticed -- a limiter being gone is an error, not a warning.
    """
    with mock.patch.object(settings, "AGENT_KV_LIMITER_FAIL_OPEN", False):
        with caplog.at_level("ERROR", logger=rl.logger.name):
            rl.AgentKVConcurrencyLimiter.acquire_slot("org1", "job1").acquired
            rl.check_key_rate("key1")
    assert [r.levelname for r in caplog.records] == ["ERROR", "ERROR"]
    # The traceback is attached, so the actual Redis failure is diagnosable.
    assert all(r.exc_info for r in caplog.records)


@mock.patch.object(rl, "_redis", side_effect=OSError("redis down"))
def test_release_still_tolerates_an_unreachable_backend(m_redis):
    """Release must stay best-effort regardless: it is called on terminal
    paths (finalize, cancel, sweep) where raising would abort the caller's own
    work, and a slot it cannot free expires on its own TTL.
    """
    rl.AgentKVConcurrencyLimiter.release("org1", "job1")


# ---------------------------------------------------------------------------
# The published env table said both limiters "fail open on Redis errors", for
# the whole life of the branch that made them fail CLOSED. An operator reading
# it would size a Redis outage as "requests get through" when the real
# behaviour is "every submit 429s" -- the opposite incident. Docs are the
# contract for a public API, so this is pinned rather than trusted.
# ---------------------------------------------------------------------------

_DOCS = pathlib.Path(__file__).resolve().parents[3] / "docs" / "agent-kv-api.md"


@pytest.mark.parametrize(
    "variable",
    [
        "AGENT_KV_CONCURRENT_LIMIT",
        "AGENT_KV_GLOBAL_CONCURRENT_LIMIT",
        "AGENT_KV_KEY_RATE_LIMIT_PER_MINUTE",
    ],
)
def test_the_docs_do_not_describe_either_limiter_as_failing_open(variable):
    row = next(line for line in _DOCS.read_text().splitlines() if f"`{variable}`" in line)
    assert "fails open" not in row.casefold(), row
    assert "closed" in row.casefold(), (
        f"the {variable} row must say what a Redis outage does, and it fails "
        "closed -- see _limiter_failure_allows_request"
    )


def test_the_waiver_flag_is_documented_with_its_real_default():
    text = _DOCS.read_text()
    assert "`AGENT_KV_LIMITER_FAIL_OPEN`" in text, (
        "the only way to restore fail-open is undocumented, so the only "
        "documented behaviour was the wrong one"
    )
    assert not rl._limiter_failure_allows_request() or getattr(
        settings, "AGENT_KV_LIMITER_FAIL_OPEN", False
    ), "the default must be fail-closed"


# ---------------------------------------------------------------------------
# Per-organisation ceiling and the platform ceiling.
#
# The ceiling used to be one installation-wide integer that was set in no
# values file and no Terraform, so every deployment ran its code default and
# raising it for one customer raised it for all of them. These pin the row
# override, the fallback, the cache, and the two ceilings being told apart.
#
# The row lookup itself is mocked rather than exercised against Postgres: the
# credentials in this environment do not resolve, so a `django_db` test here
# would be an error rather than a result. The ORM query is covered in CI.
# ---------------------------------------------------------------------------

from agent_kv.models import AgentKVOrganizationRateLimit  # noqa: E402


#: Same rationale as dashboard_metrics/tests/test_tasks.py: `cache.clear()` on
#: django_redis is a whole-database FLUSHDB, and django-redis 5.4.0 ignores
#: OPTIONS["DB"] (see settings/base.py), so the Celery broker and every sibling
#: module's `agent_kv:inflight:*` / `agent_kv:rate:*` key share the keyspace this
#: would wipe. These tests only need get/set/delete.
_LOCMEM_CACHE = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "agent-kv-org-limit-cache-tests",
    }
}


@pytest.fixture(autouse=True)
def _clear_limit_cache():
    from django.core.cache import cache
    from django.test import override_settings

    with override_settings(CACHES=_LOCMEM_CACHE):
        cache.clear()
        yield
        cache.clear()


def _mock_row(m_objects, value):
    m_objects.filter.return_value.values_list.return_value.first.return_value = value


@mock.patch.object(AgentKVOrganizationRateLimit, "objects")
def test_org_row_overrides_the_installation_setting(m_objects):
    _mock_row(m_objects, 50)
    with mock.patch.object(settings, "AGENT_KV_CONCURRENT_LIMIT", 5):
        assert rl._org_limit("org1") == 50


@mock.patch.object(AgentKVOrganizationRateLimit, "objects")
def test_absent_row_falls_back_to_the_setting(m_objects):
    _mock_row(m_objects, None)
    with mock.patch.object(settings, "AGENT_KV_CONCURRENT_LIMIT", 7):
        assert rl._org_limit("org1") == 7


@mock.patch.object(AgentKVOrganizationRateLimit, "objects")
def test_the_absent_row_is_cached_too(m_objects):
    """Otherwise every submit from every organisation on the default ceiling is
    a query that always returns nothing -- which is nearly all of them.
    """
    _mock_row(m_objects, None)
    rl._org_limit("org1")
    rl._org_limit("org1")
    assert m_objects.filter.call_count == 1


@mock.patch.object(AgentKVOrganizationRateLimit, "objects")
def test_a_lookup_failure_degrades_to_the_setting_rather_than_raising(m_objects):
    """A database blip must not 500 an otherwise-fine submit. Falling back
    under-admits an organisation whose row RAISED its limit, which is a
    retryable 429, rather than over-admitting one whose row lowered it.
    """
    m_objects.filter.side_effect = RuntimeError("db gone")
    with mock.patch.object(settings, "AGENT_KV_CONCURRENT_LIMIT", 5):
        assert rl._org_limit("org1") == 5


@mock.patch.object(AgentKVOrganizationRateLimit, "objects")
def test_saving_the_row_invalidates_the_cache(m_objects):
    """"Remove the custom limit" must be felt now, not in ten minutes.

    Asserted through `on_commit` rather than by calling and reading back,
    because WHEN the delete runs is the whole point. `agent_kv_set_org_limit`
    goes through `update_or_create`, which Django wraps in `transaction.atomic`
    -- clearing inline left a window in which a concurrent submit read the
    pre-edit row and wrote it back, and `_org_limit` re-`set`s the key on every
    hit, so that stale value never expired. A test that clears outside a
    transaction cannot see that difference at all.
    """
    from django.core.cache import cache

    from agent_kv.models import _clear_org_limit_cache

    cache.set(rl.org_limit_cache_key("org1"), 99, 600)
    deferred = []
    with mock.patch("django.db.transaction.on_commit", deferred.append):
        _clear_org_limit_cache("org1")

    # Registered, not run: still cached until the transaction commits.
    assert len(deferred) == 1
    assert cache.get(rl.org_limit_cache_key("org1")) == 99

    deferred[0]()
    assert cache.get(rl.org_limit_cache_key("org1")) is None


@mock.patch.object(rl, "_org_limit", return_value=5)
@mock.patch.object(rl, "_redis")
def test_organisation_ceiling_is_named_in_the_decision(m_redis, m_limit):
    m_redis.return_value.eval.return_value = 0
    decision = rl.AgentKVConcurrencyLimiter.acquire_slot("org1", "job1")
    assert (decision.acquired, decision.limit_type, decision.limit) == (
        False,
        "organization",
        5,
    )


@mock.patch.object(rl, "_org_limit", return_value=5)
@mock.patch.object(rl, "_redis")
def test_platform_ceiling_is_told_apart_from_the_organisation_one(m_redis, m_limit):
    """The two need opposite responses -- wait for a slot versus back off --
    and before this they differed only in the text of a message.
    """
    m_redis.return_value.eval.return_value = -1
    with mock.patch.object(settings, "AGENT_KV_GLOBAL_CONCURRENT_LIMIT", 260):
        decision = rl.AgentKVConcurrencyLimiter.acquire_slot("org1", "job1")
    assert (decision.acquired, decision.limit_type, decision.limit) == (
        False,
        "platform",
        260,
    )


def test_a_zero_platform_ceiling_is_disabled_not_a_ceiling_of_zero():
    """0 must mean "no ceiling". A ceiling of 0 would refuse every job on every
    installation whose chart does not set this -- which, for its sibling
    AGENT_KV_CONCURRENT_LIMIT, is all of them.
    """
    assert "global_limit > 0 and" in rl.AgentKVConcurrencyLimiter._ACQUIRE_SCRIPT
    with mock.patch.object(settings, "AGENT_KV_GLOBAL_CONCURRENT_LIMIT", 0):
        assert rl._global_limit() == 0


def test_both_sets_are_trimmed_before_either_is_counted():
    """A stale member in the platform set must not refuse a job that the
    per-org set would have admitted.
    """
    # Counted over the CALLS, not over the text: the script carries comments
    # that name these commands in prose, and a text count conflated the two --
    # so explaining why a command is used the way it is broke the test that
    # checks it is.
    calls = re.findall(r"redis\.call\(\s*'(\w+)'", rl.AgentKVConcurrencyLimiter._ACQUIRE_SCRIPT)
    assert calls.count("ZREMRANGEBYSCORE") == 2
    assert calls.count("ZADD") == 2
    # Both trims precede the first count.
    assert calls.index("ZCARD") > max(
        i for i, c in enumerate(calls) if c == "ZREMRANGEBYSCORE"
    )


@mock.patch.object(rl, "_org_limit", return_value=5)
@mock.patch.object(rl, "_redis")
def test_current_usage_counts_without_trimming(m_redis, m_limit):
    """Reporting must not mutate. If this trimmed first, `get` and `set` would
    disagree about the usage they had just both observed.
    """
    pipe = m_redis.return_value.pipeline.return_value
    pipe.execute.return_value = [2, 41]
    with mock.patch.object(settings, "AGENT_KV_GLOBAL_CONCURRENT_LIMIT", 260):
        usage = rl.AgentKVConcurrencyLimiter.current_usage("org1")
    assert usage == {
        "org_count": 2,
        "org_limit": 5,
        "platform_count": 41,
        "platform_limit": 260,
    }
    assert [c.args[0] for c in pipe.zcount.call_args_list] == [
        "agent_kv:inflight:org1",
        rl.GLOBAL_INFLIGHT_KEY,
    ]
    assert not pipe.zremrangebyscore.called
    assert not m_redis.return_value.zremrangebyscore.called


@mock.patch.object(rl, "_org_limit", side_effect=lambda _, **_kw: settings.AGENT_KV_CONCURRENT_LIMIT)
@mock.patch.object(rl, "_redis")
@mock.patch.object(rl.time, "time", return_value=1_700_000_000.0)
def test_a_member_already_in_the_set_is_not_an_acquisition(m_time, m_redis, m_limit):
    """The member is the job id, so a second caller for the same job adds no
    capacity -- `ZADD` updates the score and leaves `ZCARD` alone. Reporting
    that as acquired is what made the loser of a promotion race release the
    WINNER's slot. The script returns 2 for it; this is NOT acquired, and the
    caller must not release what it does not hold.
    """
    m_redis.return_value.eval.return_value = 2

    decision = rl.AgentKVConcurrencyLimiter.acquire_slot("org1", "job1")

    assert decision.acquired is False
    assert decision.limit_type == "already_held"
    # Distinct from both ceilings: those mean "no capacity", this means
    # "someone else has this job".
    assert decision.limit_type not in ("organization", "platform")


# ---------------------------------------------------------------------------
# The script RUN, not mocked. Every test above stubs `_redis` and asserts on
# `eval`'s return value, so the Lua body -- which is where both ceilings are
# actually enforced -- never executes. An off-by-one in it (`>` for `>=`)
# admits work over the ceiling with the whole suite green.
# ---------------------------------------------------------------------------
import fakeredis  # noqa: E402


@pytest.fixture
def fake_redis(monkeypatch):
    server = fakeredis.FakeStrictRedis()
    monkeypatch.setattr(rl, "_redis", lambda: server)
    server.flushall()
    return server


def _acquire(org, job, org_limit=2, global_limit=0, monkeypatch=None):
    with mock.patch.object(rl, "_org_limit", return_value=org_limit), mock.patch.object(
        rl, "_global_limit", return_value=global_limit
    ):
        return rl.AgentKVConcurrencyLimiter.acquire_slot(org, job)


def test_the_org_ceiling_is_exact_when_the_script_runs(fake_redis):
    """`>=` not `>`: a limit of 2 admits exactly 2."""
    assert _acquire("o1", "j1").acquired is True
    assert _acquire("o1", "j2").acquired is True

    third = _acquire("o1", "j3")
    assert third.acquired is False
    assert third.limit_type == "organization"
    assert fake_redis.zcard("agent_kv:inflight:o1") == 2


def test_the_platform_ceiling_is_exact_when_the_script_runs(fake_redis):
    """The platform ceiling counts across organisations, and `>=` means a
    limit of 2 admits exactly 2 platform-wide.
    """
    assert _acquire("o1", "j1", global_limit=2).acquired is True
    assert _acquire("o2", "j2", global_limit=2).acquired is True

    third = _acquire("o3", "j3", global_limit=2)
    assert third.acquired is False
    assert third.limit_type == "platform"
    assert fake_redis.zcard(rl.GLOBAL_INFLIGHT_KEY) == 2


def test_a_zero_platform_ceiling_really_is_disabled(fake_redis):
    """0 means no ceiling, not a ceiling of zero."""
    for n in range(5):
        assert _acquire("o1", f"j{n}", org_limit=99, global_limit=0).acquired is True


def test_a_grant_writes_both_sets_and_release_clears_both(fake_redis):
    """A member left in the platform set after release leaks platform
    capacity for the full six-hour TTL.
    """
    assert _acquire("o1", "j1").acquired is True
    assert fake_redis.zscore("agent_kv:inflight:o1", "j1") is not None
    assert fake_redis.zscore(rl.GLOBAL_INFLIGHT_KEY, "j1") is not None

    rl.AgentKVConcurrencyLimiter.release("o1", "j1")

    assert fake_redis.zscore("agent_kv:inflight:o1", "j1") is None
    assert fake_redis.zscore(rl.GLOBAL_INFLIGHT_KEY, "j1") is None


def test_re_acquiring_the_same_job_is_not_a_second_slot(fake_redis):
    """THE defect this branch exists for, run end to end: the member is the
    job id, so the second caller adds no capacity. Reporting it as acquired
    is what made the loser of a promotion race release the winner's slot.
    """
    assert _acquire("o1", "j1").acquired is True

    again = _acquire("o1", "j1")

    assert again.acquired is False
    assert again.limit_type == "already_held"
    # No capacity was consumed, in either set.
    assert fake_redis.zcard("agent_kv:inflight:o1") == 1
    assert fake_redis.zcard(rl.GLOBAL_INFLIGHT_KEY) == 1
    # And the slot the first caller holds is still there.
    assert fake_redis.zscore("agent_kv:inflight:o1", "j1") is not None


def test_stale_members_are_trimmed_from_both_sets(fake_redis):
    """Both sets self-heal: a slot whose holder died is dropped once it is
    older than the TTL, rather than shrinking the ceiling forever.
    """
    stale = time.time() - rl._SLOT_TTL_SECONDS - 1
    fake_redis.zadd("agent_kv:inflight:o1", {"dead": stale})
    fake_redis.zadd(rl.GLOBAL_INFLIGHT_KEY, {"dead": stale})

    assert _acquire("o1", "j1", org_limit=1).acquired is True

    assert fake_redis.zscore("agent_kv:inflight:o1", "dead") is None
    assert fake_redis.zscore(rl.GLOBAL_INFLIGHT_KEY, "dead") is None


def _break_the_ceiling_lookup(monkeypatch):
    """Make the REAL `_org_limit` body fail, the way a dead cache or database
    does. Mocking `_org_limit` itself cannot test this: a mock raises whether
    or not `strict` was passed, so it leaves the propagation untested.
    """
    from django.core.cache import cache

    def boom(*a, **kw):
        raise RuntimeError("cache down")

    monkeypatch.setattr(cache, "get", boom)


def test_a_strict_ceiling_lookup_propagates_the_failure(monkeypatch):
    _break_the_ceiling_lookup(monkeypatch)

    with pytest.raises(RuntimeError):
        rl._org_limit("org1", strict=True)


def test_a_non_strict_ceiling_lookup_still_degrades_to_the_setting(monkeypatch, settings):
    settings.AGENT_KV_CONCURRENT_LIMIT = 5
    _break_the_ceiling_lookup(monkeypatch)

    assert rl._org_limit("org1") == 5


def test_a_ceiling_lookup_failure_is_governed_by_the_fail_open_switch(
    fake_redis, monkeypatch, settings
):
    """It used to bypass that switch entirely.

    `_org_limit` swallowed every exception and returned
    `AGENT_KV_CONCURRENT_LIMIT`, and the call sat OUTSIDE `acquire_slot`'s
    try. So a dead cache silently restored the DEFAULT ceiling for an
    organisation whose row had deliberately LOWERED it -- admitting work the
    operator had throttled -- while `AGENT_KV_LIMITER_FAIL_OPEN`, the
    configured answer to "the limiter cannot be consulted", never saw it.

    `fake_redis` is live here on purpose: without the fix the lookup degrades
    to the default ceiling and Redis GRANTS the slot, which is the behaviour
    being refused.
    """
    settings.AGENT_KV_LIMITER_FAIL_OPEN = False
    settings.AGENT_KV_CONCURRENT_LIMIT = 5
    _break_the_ceiling_lookup(monkeypatch)

    decision = rl.AgentKVConcurrencyLimiter.acquire_slot("org1", "job1")

    assert decision.acquired is False
    assert decision.limit_type == "unavailable"
    # Nothing was written: a refused acquire must not occupy a slot.
    assert fake_redis.zcard(rl.AgentKVConcurrencyLimiter._key("org1")) == 0


def test_the_same_failure_fails_open_when_the_switch_says_so(
    fake_redis, monkeypatch, settings
):
    settings.AGENT_KV_LIMITER_FAIL_OPEN = True
    _break_the_ceiling_lookup(monkeypatch)

    decision = rl.AgentKVConcurrencyLimiter.acquire_slot("org1", "job1")

    assert decision.acquired is True
    assert decision.limit_type == ""


def test_the_diagnostic_read_still_degrades_rather_than_raising():
    """`current_usage` must not 500 because a ceiling could not be read."""
    with mock.patch.object(rl, "_redis", side_effect=RuntimeError("boom")):
        # Not strict: the fallback is the point.
        assert rl._org_limit("org1") >= 1


@pytest.mark.parametrize("configured", [0, -1, -5])
def test_a_non_positive_per_org_ceiling_is_floored_at_one(configured, settings):
    """`0` means opposite things in the two ceilings.

    The platform ceiling treats `0` as "disabled"; the acquire script tests
    the per-org ceiling as `ZCARD >= org_limit`, so `0` there refuses the
    FIRST job of every organisation. With queueing that is silent: every
    submit returns 202 and the whole backlog fails a queue-wait later,
    instead of the visible 429 it used to produce.
    """
    settings.AGENT_KV_CONCURRENT_LIMIT = configured

    assert rl._at_least_one(configured) == 1
    # Through the real lookup, including the no-row path that reads the setting.
    with mock.patch.object(rl, "_redis", side_effect=RuntimeError("no db here")):
        assert rl._org_limit("org-with-no-row") == 1


def test_a_stale_cached_zero_is_floored_too():
    """A row written before the setter's `>= 1` validation existed, or a
    cache entry from a deployment that ran a `0` setting, must not disable
    an organisation's first job.
    """
    from django.core.cache import cache

    key = rl.org_limit_cache_key("org-zero")
    cache.set(key, 0, 60)
    try:
        assert rl._org_limit("org-zero") == 1
    finally:
        cache.delete(key)


def test_an_already_held_slot_does_not_have_its_score_refreshed(fake_redis):
    """`already_held` must not push the slot's expiry forward.

    A plain `ZADD` updates an existing member's score and still returns 0, so
    the `already_held` branch -- which is the re-promotion case -- refreshed
    the very slot the `ZREMRANGEBYSCORE 0, now - SLOT_TTL` trim exists to
    reclaim. A promoter that leaks a slot leaves its job QUEUED; every later
    promoter picks the same job, gets `already_held`, and pushes the score
    forward again, so the TTL never fires and the organisation loses that slot
    for good. `ZADD NX` still returns 0 for an existing member, so the branch
    itself is unchanged -- only the score is left alone.
    """
    org, job = "org-nx", "job-nx"
    first = _acquire(org, job)
    assert first.acquired is True

    key = f"agent_kv:inflight:{org}"
    score_before = fake_redis.zscore(key, job)
    global_before = fake_redis.zscore(rl.GLOBAL_INFLIGHT_KEY, job)
    assert score_before is not None, "the grant did not write the org set"

    # Re-acquire the SAME member, as a second promoter would after a leak.
    again = _acquire(org, job)
    assert again.acquired is False
    assert again.limit_type == "already_held", (
        "the branch under test must be the one taken"
    )
    assert fake_redis.zscore(key, job) == score_before, (
        "an already-held slot had its score refreshed, so the "
        "ZREMRANGEBYSCORE trim can never reclaim it"
    )
    assert fake_redis.zscore(rl.GLOBAL_INFLIGHT_KEY, job) == global_before, (
        "the platform set has the same leak"
    )


# ---------------------------------------------------------------------------
# The two invalidation TRIGGERS, not the helper they both call. The existing
# `test_saving_the_row_invalidates_the_cache` calls `_clear_org_limit_cache`
# directly, so it never saves a row -- and replacing both hooks with `pass`
# left the whole suite green while `agent_kv_delete_org_limit`'s advertised
# effect ("remove the custom limit") silently stopped working for a TTL.
#
# Neither trigger needs a database: `save()` is driven with `super().save`
# patched, and `post_delete` is sent directly.
# ---------------------------------------------------------------------------
def test_saving_the_row_itself_fires_the_invalidation():
    from agent_kv.models import AgentKVOrganizationRateLimit

    row = AgentKVOrganizationRateLimit(concurrent_job_limit=3)
    row.organization_id = 4242

    # `super().save()` from this class is `DefaultOrganizationMixin.save`,
    # which resolves `self.organization` and so touches a database this test
    # does not have. That mixin is the seam: stubbing it leaves exactly the
    # override under test -- delegate, then invalidate.
    with mock.patch("agent_kv.models._clear_org_limit_cache") as m_clear, mock.patch(
        "utils.models.organization_mixin.DefaultOrganizationMixin.save"
    ):
        row.save()

    m_clear.assert_called_once_with(4242)


def test_deleting_the_row_fires_the_invalidation():
    """Driven through the SIGNAL, which is what the management command relies on.

    `agent_kv_delete_org_limit` calls `.delete()` on the instance precisely
    because `post_delete` invalidates; a `queryset.delete()` would fire it too,
    but a `queryset.update()` fires neither and is why the TTL has to remain a
    real bound.
    """
    from django.db.models.signals import post_delete

    from agent_kv.models import AgentKVOrganizationRateLimit

    row = AgentKVOrganizationRateLimit(concurrent_job_limit=3)
    row.organization_id = 4343

    with mock.patch("agent_kv.models._clear_org_limit_cache") as m_clear:
        post_delete.send(sender=AgentKVOrganizationRateLimit, instance=row)

    m_clear.assert_called_once_with(4343)


def test_the_cached_ceiling_is_not_refreshed_on_read():
    """The TTL must be a bound on staleness, not a sliding window.

    Re-`set`ting the key on every hit made it unbounded for any organisation
    submitting more often than the TTL -- which is exactly the organisation
    the four places documenting it call it a bound for -- so a direct row edit
    persisted indefinitely on a value that gates billable concurrency.
    """
    with mock.patch("django.core.cache.cache.get", return_value=4) as m_get, mock.patch(
        "django.core.cache.cache.set"
    ) as m_set:
        assert rl._org_limit("org-x") == 4
    m_get.assert_called_once()
    m_set.assert_not_called()
