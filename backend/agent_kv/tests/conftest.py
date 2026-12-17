"""Shared fixtures for the agent_kv suite."""

import pytest
from django.core.cache import cache
from django.test import override_settings
from django.urls import get_resolver

from agent_kv import queueing

# Force the root URLconf to import HERE, before any `override_settings` below
# is active. Django resolves it lazily, and these tests reach it on the 500
# path, so the first test to take that path imports `api_v2.urls` -- and
# `api_v2.rate_limiter` calls `get_redis_connection("default")` at MODULE
# level, which raises `NotImplementedError` against the LocMem cache this file
# installs. (`agent_kv.rate_limiter` wraps the same call in a function for
# exactly this reason.) In a whole-suite run an earlier module has already
# imported it under the real cache, which is why the failure appeared only
# when this package was run on its own -- including from the pre-commit
# test-selection hook.
get_resolver().url_patterns

#: Same rationale as `test_rate_limiter.py`'s own override, plus one this suite
#: learned the hard way: **the unit tier runs with no Redis at all**, so the
#: autouse fixture below was a `ConnectionError` at SETUP for every test in this
#: package -- 1244 of them -- while a developer with a local Redis saw a clean
#: run. LocMem is also what keeps `cache.clear()` from being a whole-database
#: FLUSHDB: django-redis 5.4.0 ignores `OPTIONS["DB"]` (see `settings/base.py`),
#: so the Celery broker shares the keyspace it would wipe.
#:
#: Not a `try/except` around the delete: the stop-marker tests `cache.set` and
#: read the mark back, so they need a cache that STORES. Tolerating an
#: unreachable one would leave those passing without exercising the marker.
_LOCMEM_CACHE = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "agent-kv-suite-cache",
    }
}


@pytest.fixture(autouse=True)
def _forget_the_master_stop():
    """Clear the sweep's record of having seen `AGENT_KV_EXTRACTION_ENABLED` off.

    The cache outlives a test. A test that drives `fail_expired_queued_jobs`
    with extraction disabled leaves the mark behind, and every later test of
    the budget arms then finds them suppressed -- a pass or a failure decided
    by test ORDER, which is exactly what this suite's random ordering surfaces
    and what makes such a failure unreproducible from the name alone.
    """
    with override_settings(CACHES=_LOCMEM_CACHE):
        cache.delete(queueing._STOP_SEEN_KEY)
        yield
        cache.delete(queueing._STOP_SEEN_KEY)
