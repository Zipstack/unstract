from rest_framework.exceptions import APIException


class EngineUnavailable(APIException):
    status_code = 501
    default_detail = "SuperExtract engine not available on this deployment"


class RateLimited(APIException):
    """429, with a machine-readable code and an optional `Retry-After`.

    Two quite different conditions reach a caller as 429 and they need
    opposite responses -- one is the caller's own budget, the other is this
    deployment failing closed -- so each subclass below carries its own
    ``default_code``. The error handler renders it as the `code` of the
    response's error entry (`drf_standardized_errors`' formatter reads
    `ErrorDetail.code`), which is what makes them distinguishable without
    parsing message text.

    ``retry_after`` is stored as ``wait`` because that is the attribute the
    handler looks for when setting the `Retry-After` header -- the name comes
    from DRF's own `Throttled`, and it is read off any `APIException`, so this
    does not have to subclass it. Left unset there is no header, which is the
    honest answer when nothing here knows how long the condition lasts.
    """

    status_code = 429
    default_detail = "Too many requests"
    default_code = "rate_limited"

    def __init__(self, detail=None, code=None, *, retry_after=None):
        super().__init__(detail, code)
        self.wait = retry_after


class KeyRateLimited(RateLimited):
    """The API key is over `AGENT_KV_KEY_RATE_LIMIT_PER_MINUTE`.

    Recoverable by waiting, and `Retry-After` says exactly how long: the
    remainder of the current minute window. Nothing was accepted or billed.
    """

    default_detail = "Too many requests for this API key"
    default_code = "key_rate_limit_exceeded"


class QueueFull(RateLimited):
    """The organisation is already at its derived queue depth bound.

    NOT `AGENT_KV_MAX_QUEUED_PER_ORG` -- that is the installation default, and
    an `AgentKVOrganizationRateLimit` row moves the real bound away from it
    (it is the lower of the ceiling and the executor pool that sets it, so at
    the default pool of 4 every ceiling from 4 up refuses at 32). The refusal
    message carries the number that actually applied, because quoting the
    installation figure contradicted the refusal the caller had just received.

    A 429 rather than a 202, because accepting it is what costs: the document
    is staged to object storage before the dispatch payload is recorded, so a
    backlog is committed storage for work that may never run. Refusing is also
    the only backpressure a caller gets -- the batch body reports 202 whatever
    the queue depth.
    """

    default_detail = "Too many jobs already waiting for a slot"
    default_code = "queue_full"


class ConcurrencyLimited(RateLimited):
    """At an in-flight ceiling, with no queue to put the job in.

    Two ways to reach it. `AGENT_KV_QUEUEING_ENABLED=false` is the rollback
    lever, and is the behaviour every pre-queueing client was written against.
    The other is a MULTI-EXTRACTOR submit, which cannot be queued whatever the
    flag says: the child that would wait is the OCR leader, the promoter has no
    `dispatch_payload` for it, and `multi.waiting_followers()` requires a
    sibling that has already finished OCR. So this is not unreachable on a
    default deployment -- `AGENT_KV_RATE_LIMITING.md` has the section.

    The two ceilings carry different codes so an operator can see WHICH
    ceiling an organisation is hitting; before this they were told apart only
    by the text of the message. A caller's answer is the same for both --
    retry with backoff -- which is why that doc gives one.
    """

    default_detail = "Too many concurrent jobs"
    default_code = "concurrency_limit_exceeded"


class LimiterUnavailable(RateLimited):
    """A limiter's backend is unreachable, so the request fails closed.

    NOT the caller's fault and not their budget -- the deployment cannot
    account for the request, and admitting billable work it cannot meter is
    the one outcome worse than refusing it (`AGENT_KV_LIMITER_FAIL_OPEN` is
    the deliberate waiver). A 429 rather than a 503 because the caller's
    action is the same as for any other 429 and the status is what every
    existing client already handles here.

    The `Retry-After` is a guess and is the only one here that is: nothing
    knows how long a Redis failover takes. It is set long enough that a
    retrying client does not hammer a recovering backend, and short enough
    that an ordinary failover is over before the caller comes back.
    """

    default_detail = "Rate limiter unavailable; request refused rather than unmetered"
    default_code = "limiter_unavailable"

    #: Seconds. A Sentinel failover is usually a few seconds; a pool exhausted
    #: by a traffic spike can last longer, and a client returning in 5 seconds
    #: would be part of what keeps it exhausted.
    RETRY_AFTER_SECONDS = 30

    def __init__(self, detail=None, code=None, *, retry_after=None):
        super().__init__(
            detail,
            code,
            retry_after=self.RETRY_AFTER_SECONDS if retry_after is None else retry_after,
        )


class JobNotFound(APIException):
    status_code = 404
    default_detail = "Job not found"


class SubscriptionGateUnavailable(APIException):
    """The engine plugin is installed but exposes no subscription gate.

    Deliberately NOT a 402: the org's subscription was never evaluated, so
    claiming it was denied would be a lie. This is a deployment fault — a build
    that can run billable work but cannot check entitlement — and it fails
    CLOSED, because the alternative is admitting unmetered paid work on a route
    whose URL carries no org segment for the middleware to fall back on.
    """

    status_code = 503
    default_detail = (
        "SuperExtract cannot verify subscription entitlement on this deployment; "
        "the engine plugin exposes no subscription gate"
    )


class InactiveKey(APIException):
    status_code = 409
    default_detail = "Activate this key before downloading its Postman collection"
