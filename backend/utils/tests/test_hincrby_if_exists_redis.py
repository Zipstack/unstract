"""UN-3749: ``_HINCRBY_IF_EXISTS`` run against a real Redis.

The unit tests mock ``eval``, so they cannot tell a correct script from one with
the guard inverted, or with an unconditional ``HINCRBY`` after the ``if`` (which
would bring back counter-only hashes with no TTL). This runs the script itself.

Needs a live Redis (``REDIS_HOST`` / ``REDIS_PORT``, which the rig injects for
the integration tier); skips when none is reachable.
"""

import os
import uuid
from unittest.mock import patch

import pytest
import redis

from utils import cache_service
from utils.cache_service import CacheService

pytestmark = pytest.mark.integration


@pytest.fixture
def real_redis():
    client = redis.Redis(
        host=os.environ.get("REDIS_HOST") or "localhost",
        port=int(os.environ.get("REDIS_PORT") or "6379"),
        socket_connect_timeout=2,
    )
    try:
        client.ping()
    except redis.exceptions.RedisError:
        pytest.skip("no Redis reachable at REDIS_HOST/REDIS_PORT")
    key = f"test:un3749:{uuid.uuid4()}"
    with patch.object(cache_service, "redis_cache", client):
        yield client, key
    client.delete(key)
    client.close()


def test_missing_key_stays_missing(real_redis):
    client, key = real_redis

    assert CacheService.hincrby_if_exists(key, "completed_files", 1) is False
    assert client.exists(key) == 0


def test_existing_hash_is_incremented_and_keeps_its_ttl(real_redis):
    client, key = real_redis
    client.hset(key, mapping={"status": "EXECUTING", "completed_files": 2})
    client.expire(key, 600)

    assert CacheService.hincrby_if_exists(key, "completed_files", 3) is True
    assert int(client.hget(key, "completed_files")) == 5
    assert client.hget(key, "status") == b"EXECUTING"
    assert 0 < client.ttl(key) <= 600
