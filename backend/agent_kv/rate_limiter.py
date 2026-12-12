import logging
import time
from dataclasses import dataclass

from django.conf import settings
from django_redis import get_redis_connection

logger = logging.getLogger(__name__)


def _limiter_failure_allows_request() -> bool:
    """Whether a request proceeds when the limiter backend is unreachable.

    Fails CLOSED unless `AGENT_KV_LIMITER_FAIL_OPEN` is explicitly set. Both
    limiters previously returned True on any Redis exception, which is the one
    choice that cannot be observed from the outside: a Sentinel failover
    silently removed the concurrency ceiling AND the per-key rate ceiling at the
    same time, and the API went on accepting billable LLM work as if both still
    held. Closed is the safer default for a paid, concurrency-capped API -- a
    429 is recoverable by the caller, an unbounded fan-out is not.

    The waiver remains available because availability-over-accounting is a
    legitimate operational choice, but it now has to be made deliberately, in
    config, where it is visible -- rather than being the implicit behaviour of
    an `except` block.
    """
    return bool(getattr(settings, "AGENT_KV_LIMITER_FAIL_OPEN", False))


#: How long a held slot survives in Redis without being released. Public
#: because the sweep needs it: past this age there is nothing left to release,
#: which is what bounds its cancelled-job scan.
SLOT_TTL_SECONDS = 6 * 3600
_SLOT_TTL_SECONDS = SLOT_TTL_SECONDS


def _redis():
    # Same handle acquisition as api_v2.rate_limiter (`redis_cache =
    # get_redis_connection("default")`); api_v2 has no reusable helper to
    # call into, so the construction line is copied here rather than
    # modifying api_v2.
    return get_redis_connection("default")


#: The platform-wide in-flight set. One key for the whole installation, so a
#: job's membership is its `job_id` -- already a UUID, so collisions across
#: organisations are not a concern.
GLOBAL_INFLIGHT_KEY = "agent_kv:inflight:__platform__"


def org_limit_cache_key(organization_id: str) -> str:
    """Cache key for one organisation's ceiling.

    Public because `models` invalidates through it, and a second spelling of
    this string in that module is how a cache that never invalidates gets
    written.
    """
    return f"agent_kv:org_limit:{organization_id}"


@dataclass(frozen=True)
class SlotDecision:
    """Why a slot was or was not granted.

    The two ceilings are distinguished for DIAGNOSIS: before this they were
    told apart only by the text of an exception message, so an operator could
    not see which ceiling an organisation was hitting. With queueing both
    outcomes queue the job, so a caller does not act on them differently --
    see `AGENT_KV_RATE_LIMITING.md`, which gives one answer for both.
    """

    acquired: bool
    limit_type: str = ""
    limit: int = 0


def _at_least_one(limit: object) -> int:
    """The per-org ceiling, floored at 1.

    The acquire script tests this ceiling as `ZCARD >= org_limit`, so `0`
    refuses the FIRST job of every organisation -- the opposite of what `0`
    means for the PLATFORM ceiling, where it disables the check. Before
    queueing that was a visible 429 storm; with it, every submit returns 202
    and the entire backlog fails a queue-wait later. The row-level setter
    already refuses `< 1`; this is the same floor for the setting and for a
    row written before that validation existed.
    """
    return max(1, int(limit))


def _org_limit(organization_id: str, *, strict: bool = False) -> int:
    """This organisation's ceiling: its row, else the installation setting.

    Cached for `AGENT_KV_ORG_LIMIT_CACHE_TTL_SECONDS`, and deliberately NOT
    refreshed on read, so the TTL is a real bound on staleness for every
    organisation however busy. Queried by FK column rather than by the related
    object so resolving a ceiling never loads an `Organization`.

    A missing row is the common case and is cached too: without that, every
    submit from every organisation on the default ceiling is a database query
    that always returns nothing.

    **`strict` decides what a lookup failure means.** A row may LOWER the
    ceiling as well as raise it (the field's floor is 1, and the setter
    accepts anything >= 1), so silently falling back to the setting
    over-admits a deliberately throttled tenant -- and did so outside
    `acquire_slot`'s try, which meant `AGENT_KV_LIMITER_FAIL_OPEN` never
    governed it. `acquire_slot` passes `strict=True` and lets the failure
    reach that switch. Diagnostic callers pass the default and keep the
    fallback, because a usage read must not 500.
    """
    try:
        from django.core.cache import cache

        cache_key = org_limit_cache_key(organization_id)
        ttl = getattr(settings, "AGENT_KV_ORG_LIMIT_CACHE_TTL_SECONDS", 600)
        cached = cache.get(cache_key)
        if cached is not None:
            # NOT re-`set` here. Refreshing the TTL on every read made it
            # unbounded for exactly the organisation four places describe it as
            # a bound for: anything submitting more often than the TTL never
            # expired its entry, and the cache is Redis-backed so a restart did
            # not clear it either. A direct row edit -- or a
            # `queryset.update()`, which bypasses `save()` and the invalidation
            # signal -- then persisted indefinitely on a value that gates
            # billable concurrency. The lookup this saved is one indexed
            # `values_list().first()` per TTL per organisation.
            return _at_least_one(cached)

        from agent_kv.models import AgentKVOrganizationRateLimit

        limit = (
            AgentKVOrganizationRateLimit.objects.filter(organization_id=organization_id)
            .values_list("concurrent_job_limit", flat=True)
            .first()
        )
        if limit is None:
            limit = settings.AGENT_KV_CONCURRENT_LIMIT
        cache.set(cache_key, int(limit), ttl)
        return _at_least_one(limit)
    except Exception:
        if strict:
            # Let `acquire_slot` decide: its `except` honours
            # AGENT_KV_LIMITER_FAIL_OPEN, which is the configured answer to
            # "the limiter cannot be consulted".
            raise
        logger.exception(
            "agent-kv per-organisation ceiling unavailable for %s; "
            "falling back to AGENT_KV_CONCURRENT_LIMIT",
            organization_id,
        )
        return _at_least_one(settings.AGENT_KV_CONCURRENT_LIMIT)


def _global_limit() -> int:
    """The platform ceiling, or 0 meaning "no ceiling".

    0 rather than a large sentinel so an installation that has not set it
    behaves exactly as it did before this existed. A ceiling that silently
    defaulted to some number would reject work on every deployment whose chart
    does not set it -- which, for this setting's sibling, is all of them.
    """
    return int(getattr(settings, "AGENT_KV_GLOBAL_CONCURRENT_LIMIT", 0) or 0)


class AgentKVConcurrencyLimiter:
    @staticmethod
    def _key(organization_id: str) -> str:
        return f"agent_kv:inflight:{organization_id}"

    # Trim stale slots, count, and claim a slot in ONE atomic server-side
    # step. A client-side ``ZCARD`` followed by ``ZADD`` is a check-then-act
    # race: N simultaneous submits all observe ``count < limit`` and all get
    # accepted (caught live in the Task 13b run: 6 concurrent submits against
    # a limit of 5 produced six 202s). Redis runs a script atomically, so at
    # most ``limit`` members can ever be added.
    #
    # The PLATFORM ceiling is checked in the same script, which is what makes
    # it exact. `api_v2` checks its global limit outside its per-org lock and
    # its own docstring concedes the limit may be exceeded "by 1-2%"; there is
    # no reason to inherit that here, because one script can hold both sets.
    #
    # Returns: 1 granted, 0 organisation at its ceiling, -1 platform at its
    # ceiling, 2 the member was ALREADY in the set. The two ceilings are
    # distinguished for diagnosis; both queue the job (see `queueing`).
    #
    # 2 exists because the member is the job id and `ZADD` is idempotent on an
    # existing member: without it, two promoters racing one queued job both
    # read "granted" for a single slot, and the one that then loses the claim
    # releases the winner's member. `ZADD` returns the number of members it
    # actually added, so the script can say which caller owns the slot.
    _ACQUIRE_SCRIPT = """
local org_key = KEYS[1]
local global_key = KEYS[2]
local member = ARGV[1]
local now = ARGV[2]
local cutoff = ARGV[3]
local org_limit = tonumber(ARGV[4])
local ttl = ARGV[5]
local global_limit = tonumber(ARGV[6])

redis.call('ZREMRANGEBYSCORE', org_key, 0, cutoff)
redis.call('ZREMRANGEBYSCORE', global_key, 0, cutoff)
if redis.call('ZCARD', org_key) >= org_limit then
  return 0
end
if global_limit > 0 and redis.call('ZCARD', global_key) >= global_limit then
  return -1
end
-- NX: do not touch an existing member's score. A plain ZADD UPDATES it to
-- `now` and still returns 0, so the `added == 0` branch below -- which means
-- "this slot is already held", the re-promotion case -- was silently
-- refreshing a leaked slot past the ZREMRANGEBYSCORE trim above. A promoter
-- that leaked a slot leaves its job QUEUED, every later promoter picks the
-- same job, gets `already_held`, and pushes the score forward again, so
-- SLOT_TTL_SECONDS never reclaims it and the organisation loses that slot
-- permanently. NX still returns 0 for an existing member, so the branch
-- below is unchanged.
local added = redis.call('ZADD', org_key, 'NX', now, member)
redis.call('EXPIRE', org_key, ttl)
redis.call('ZADD', global_key, 'NX', now, member)
redis.call('EXPIRE', global_key, ttl)
if added == 0 then
  return 2
end
return 1
"""

    @classmethod
    def acquire_slot(cls, organization_id: str, job_id: str) -> SlotDecision:
        """Claim an in-flight slot, saying which ceiling refused if one did."""
        try:
            # Inside the try: a ceiling lookup that fails is the limiter being
            # unavailable, and must reach the fail-open/closed decision below
            # rather than quietly restoring the default ceiling.
            org_limit = _org_limit(organization_id, strict=True)
            global_limit = _global_limit()
            r = _redis()
            now = time.time()
            outcome = int(
                r.eval(
                    cls._ACQUIRE_SCRIPT,
                    2,
                    cls._key(organization_id),
                    GLOBAL_INFLIGHT_KEY,
                    job_id,
                    now,
                    now - _SLOT_TTL_SECONDS,
                    org_limit,
                    _SLOT_TTL_SECONDS,
                    global_limit,
                )
            )
        except Exception:
            # Fail CLOSED by default. Both this ceiling and the per-key rate
            # ceiling used to `return True` on any Redis error, so a single
            # Sentinel failover or pool exhaustion removed BOTH at once while
            # the API kept returning 202s for billable LLM work -- with nothing
            # but a per-request `logger.warning` to show for it.
            #
            # `logger.exception` (not warning): the limiter being unavailable is
            # an error, and the old level is what let this sit unnoticed.
            logger.exception("agent-kv concurrency limiter unavailable")
            allowed = _limiter_failure_allows_request()
            return SlotDecision(
                acquired=allowed,
                limit_type="" if allowed else "unavailable",
            )

        if outcome == 1:
            return SlotDecision(acquired=True)
        if outcome == 2:
            # Another caller already holds this job's slot. NOT acquired, so
            # the caller must not release it.
            return SlotDecision(acquired=False, limit_type="already_held")
        if outcome == -1:
            return SlotDecision(acquired=False, limit_type="platform", limit=global_limit)
        return SlotDecision(acquired=False, limit_type="organization", limit=org_limit)

    @classmethod
    def current_usage(cls, organization_id: str) -> dict:
        """In-flight counts for one organisation and for the platform.

        Read-only: counts with `ZCOUNT` above the staleness cutoff rather than
        trimming first, so asking what the usage is cannot change it. A
        reporting helper that mutated the set would make `get` and `set`
        disagree about what they just observed.
        """
        now = time.time()
        cutoff = now - _SLOT_TTL_SECONDS
        pipe = _redis().pipeline()
        pipe.zcount(cls._key(organization_id), cutoff, "+inf")
        pipe.zcount(GLOBAL_INFLIGHT_KEY, cutoff, "+inf")
        org_count, global_count = pipe.execute()
        return {
            "org_count": int(org_count),
            "org_limit": _org_limit(organization_id),
            "platform_count": int(global_count),
            "platform_limit": _global_limit(),
        }

    @classmethod
    def release(cls, organization_id: str, job_id: str) -> None:
        try:
            pipe = _redis().pipeline()
            pipe.zrem(cls._key(organization_id), job_id)
            # BOTH sets, or the platform ceiling leaks a slot on every single
            # completion and the installation grinds to a halt six hours later.
            pipe.zrem(GLOBAL_INFLIGHT_KEY, job_id)
            pipe.execute()
        except Exception:
            logger.warning("agent-kv slot release failed", exc_info=True)


#: The per-key rate limit's window. `AGENT_KV_KEY_RATE_LIMIT_PER_MINUTE` names
#: the same minute, and a refused caller waits out the remainder of it -- so
#: the window arithmetic and the `Retry-After` it implies are derived from this
#: one constant rather than spelled out twice.
_RATE_WINDOW_SECONDS = 60


def seconds_until_rate_window_resets(now: float | None = None) -> int:
    """How long a per-key refusal stays in force: the `Retry-After` value.

    Never 0. At the last instant of a window the answer is 1 second, not
    "retry now" -- a `Retry-After: 0` would send a refused caller straight back
    into the same window it just exhausted.
    """
    now = time.time() if now is None else now
    return _RATE_WINDOW_SECONDS - int(now % _RATE_WINDOW_SECONDS)


@dataclass(frozen=True)
class RateDecision:
    """Whether a request is within the per-key rate, and why not.

    Two conditions refuse, and a caller has to respond to them differently: a
    key over its minute is over its own budget and should wait out the window,
    while an unreachable limiter means this deployment cannot account for the
    request at all and is failing closed. Both were a bare `False` before, and
    reached the caller as the same 429 with the same message.

    ``__bool__`` is deliberate: every refusal check reads `if not decision`,
    exactly as it read against the bool this replaced, so the allow/deny
    behaviour cannot be changed by accident while the reason is being added.
    ``limit_type`` is what a refusal path reads to choose its error code.
    """

    allowed: bool
    limit_type: str = ""
    retry_after: int = 0

    def __bool__(self) -> bool:
        return self.allowed


def check_key_rate(key_id: str) -> RateDecision:
    try:
        r = _redis()
        window = int(time.time() // _RATE_WINDOW_SECONDS)
        key = f"agent_kv:rate:{key_id}:{window}"
        count = r.incr(key)
        r.expire(key, 2 * _RATE_WINDOW_SECONDS)
        if count <= settings.AGENT_KV_KEY_RATE_LIMIT_PER_MINUTE:
            return RateDecision(allowed=True)
        return RateDecision(
            allowed=False,
            limit_type="key",
            retry_after=seconds_until_rate_window_resets(),
        )
    except Exception:
        logger.exception("agent-kv key rate limiter unavailable")
        if _limiter_failure_allows_request():
            return RateDecision(allowed=True)
        return RateDecision(allowed=False, limit_type="unavailable")
