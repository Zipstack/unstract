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

    Reached only with `AGENT_KV_QUEUEING_ENABLED=false`, the rollback lever: the
    behaviour every pre-queueing client was written against.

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


class PlatformPagesExhausted(APIException):
    """The organisation has used the platform-funded pages its page cap allows.

    A job is platform-funded when any part of it runs on Unstract's keys: a
    ``platform:<role>`` adapter id, or a free-signup adapter, for its models or
    for its OCR. Only those jobs are capped; a caller on its own models AND its
    own OCR never reaches this.

    402, as the subscription gate's refusals are: the request is well formed
    and the organisation's entitlement is what stops it. The deployment's page
    policy chooses the code, so a caller can tell the two cases apart:
    ``platform_page_allowance_exhausted`` (a one-off allowance, used up) and
    ``platform_page_limit_reached`` (a limit per period, which resets).
    """

    status_code = 402
    default_detail = "The organisation's platform page limit has been reached"
    default_code = "platform_page_limit_reached"

    #: The two codes a page policy may refuse with.
    ALLOWANCE_EXHAUSTED = "platform_page_allowance_exhausted"
    LIMIT_REACHED = "platform_page_limit_reached"


class PlatformModelsUnavailable(APIException):
    """A platform-funded job could not be checked against the page cap.

    Raised when this deployment has no page policy, when its policy has no
    limit configured, or when the check itself failed (the policy raised, or
    the count could not be read). It fails CLOSED for the reason
    `SubscriptionGateUnavailable` does: admitting work on Unstract's keys that
    nothing can count is the outcome the cap exists to prevent. A 503, not a
    402: the organisation's usage was never evaluated, so calling it exhausted
    would be untrue. A caller on its own models and its own OCR is never
    checked, so never refused this way.
    """

    status_code = 503
    default_detail = (
        "Platform models and OCR are not available for this request on this "
        "deployment; submit with your own model and OCR adapters"
    )
    default_code = "platform_models_unavailable"


class InactiveKey(APIException):
    status_code = 409
    default_detail = "Activate this key before downloading its Postman collection"
