"""Shared fixtures for the agent_kv suite."""

import pytest
from django.core.cache import cache

from agent_kv import queueing


@pytest.fixture(autouse=True)
def _forget_the_master_stop():
    """Clear the sweep's record of having seen `AGENT_KV_EXTRACTION_ENABLED` off.

    The cache outlives a test. A test that drives `fail_expired_queued_jobs`
    with extraction disabled leaves the mark behind, and every later test of
    the budget arms then finds them suppressed -- a pass or a failure decided
    by test ORDER, which is exactly what this suite's random ordering surfaces
    and what makes such a failure unreproducible from the name alone.
    """
    cache.delete(queueing._STOP_SEEN_KEY)
    yield
    cache.delete(queueing._STOP_SEEN_KEY)
