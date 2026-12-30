"""OpenAPI annotations for the public Agentic Extraction endpoints.

The serializers here shape the published spec only; none of them is used to
parse a request or build a response. They live outside
``execution_serializers.py`` so that nothing at request time imports one by
accident -- the same split ``api_v2.openapi_schema`` makes, for the same
reason.

Their docstrings are published as the client-facing model descriptions, so
they are written for the caller rather than the maintainer.

**Why this file exists at all**: the published Python client's transport is
*generated* from ``specs/docstudio-oss.json``, not hand-written, and that
spec is generated from annotated views. Until these annotations existed the
spec had no agentic path, so there was no supported client for this endpoint
and every caller hand-rolled the HTTP. The prose contract stays
``docs/agent-kv-api.md``; this is the machine-readable half of it, and the
docstrings below point at that document rather than restating it.

``ValidateView`` is deliberately absent, because it is deliberately unrouted
-- see ``agent_kv/execution_urls.py``.
"""

# The SAME component, not a copy. Every rejection on this endpoint is rendered
# by the project-wide exception handler, so the body is byte-for-byte what the
# deployment endpoints answer with -- a second serializer of the same shape
# would publish two component names for one wire format and leave a generated
# client with two error classes to catch. What is specific to this endpoint is
# the per-response `description`s below, which is where it belongs. The
# dependency direction already exists: `agent_kv.key_validator` builds on
# `api_v2.api_key_validator`.
from api_v2.openapi_schema import ErrorResponse
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    OpenApiResponse,
    PolymorphicProxySerializer,
    extend_schema,
    extend_schema_serializer,
    extend_schema_view,
)
from rest_framework import serializers

from agent_kv.execution_serializers import SubmitSerializer
from agent_kv.result_shape import ResultShapeSerializer


# Declares no field of its own, so a change to the real serializer moves the
# spec. It exists to carry a caller-facing description and a stable component
# name: the generated client names its request model after this.
@extend_schema_serializer(component_name="AgenticExtractSubmit")
class SubmitRequest(SubmitSerializer):
    """The documents to extract from, and the extractor to run over them.

    Supply the documents as `file` (one), `files`, or `presigned_urls` (fetched
    from your own S3 bucket) -- `files` and `presigned_urls` combine, and `file`
    combines with neither.

    **At most 32 documents per request in total, counting `files` and
    `presigned_urls` together.** The per-field `maxItems` below bounds each list
    on its own; it cannot express the combined budget, which OpenAPI has no
    keyword for, so 32 uploads plus 32 presigned URLs validates against this
    schema and is refused with a 400. Size against the total, not the fields.

    `extractors` is a JSON array, sent either inline as a string or as its
    own file part. Each entry carries `name` (`kv` or `table`), `keys`, an
    optional `options` object and `adapters`, which names the models and the
    OCR the extraction runs on. For `table`, `adapters` is required and names
    `llm`, `lite_llm` and `x2text`. For `kv` it is optional where the
    deployment runs Unstract's platform models: name none and every role runs
    on them; name your own `llm` and every language-model role runs on yours;
    name only `x2text` to bring your own OCR, unless the deployment
    refuses caller-named OCR, in which case naming any `x2text` is a 400. Where
    the deployment has no platform models, `kv` requires all three, as `table` does.
    """


class JobHandle(serializers.Serializer):
    """An accepted job, and where to read it."""

    job_id = serializers.UUIDField()
    status = serializers.CharField(help_text="Lower-case job status.")
    status_url = serializers.CharField(
        help_text="Path of this job's status endpoint, mount included."
    )
    created_at = serializers.DateTimeField()
    queued = serializers.BooleanField(
        help_text="True when the job is waiting for a concurrency slot rather "
        "than being dispatched now. In this body a queued job reports `status` "
        "`pending` and a dispatched one `dispatched`; in the status document "
        "both read `pending` until work starts, so this field is the only way "
        "to tell them apart there -- see `AGENT_KV_RATE_LIMITING.md`."
    )


class BatchJobHandle(serializers.Serializer):
    """One document's outcome inside a batch submit.

    Every key is present on every item. A rejected document -- the wrong
    type, unreadable, too large -- carries its `error` and nulls the rest, and
    the other documents still run. A malformed *request* is a 400 for the
    whole batch, before anything is staged, and so is a batch of uploads in
    which every document was rejected.
    """

    job_id = serializers.UUIDField()
    status = serializers.CharField()
    status_url = serializers.CharField(allow_null=True)
    created_at = serializers.DateTimeField(allow_null=True)
    queued = serializers.BooleanField()
    error = serializers.CharField(allow_null=True)
    code = serializers.CharField(
        allow_null=True,
        help_text="The typed code of a page-cap refusal: "
        "`platform_page_allowance_exhausted`, `platform_page_limit_reached` or "
        "`platform_models_unavailable`. Null when the item was accepted, and for "
        "a refusal that is not a page-cap refusal. A page-cap refusal of a "
        "document when no earlier document of the batch was accepted is not an "
        "item: it is a typed 402/503 for the whole request.",
    )


class BatchSubmitResponse(serializers.Serializer):
    """The handle for a multi-document submit.

    `submitted` counts the documents in the request and `accepted` those that
    got a job, so `accepted < submitted` says to read the per-item `error`s.
    """

    batch_id = serializers.UUIDField()
    batch_url = serializers.CharField()
    submitted = serializers.IntegerField()
    accepted = serializers.IntegerField()
    jobs = BatchJobHandle(many=True)


class ExtractorProgress(serializers.Serializer):
    """How far one extractor has got.

    `stages` carries the stage entries this extractor reports, oldest first;
    stage names are extractor-specific, so the entries are free-form apart
    from `name`.
    """

    stage = serializers.CharField(
        allow_null=True, help_text="The stage currently running, or the last one."
    )
    stages = serializers.ListField(child=serializers.DictField())
    # All three are MULTI-ONLY, so all three are optional. The
    # single-extractor status document's entry carries `stage` and `stages`
    # and nothing else (`_status_document`), so declaring these required
    # would trade one spec violation for another -- every poll of an ordinary
    # single-extractor job would then be missing a required property.
    status = serializers.CharField(
        required=False, help_text="Lower-case status of THIS extractor."
    )
    adapters = serializers.DictField(
        child=serializers.CharField(),
        required=False,
        help_text="The adapters this extractor spent, by role. Per extractor "
        "rather than per job: a multi-extractor job's language models may "
        "differ between its extractors, so there is no top-level `adapters` "
        "on its status document and this is where the information lives.",
    )
    error = serializers.CharField(
        required=False,
        help_text="Present only when this extractor failed. The job-level "
        "`error` says the job failed; this says which extractor did.",
    )


class StatusDocument(serializers.Serializer):
    """A job's state, as `GET /{job_id}` reports it.

    The optional keys are omitted rather than nulled: a job that named no
    review queue gets the document it would have got before review existed.
    See `docs/agent-kv-api.md` §4.
    """

    job_id = serializers.UUIDField()
    status = serializers.CharField(help_text="Lower-case job status.")
    extractors = serializers.DictField(
        child=ExtractorProgress(), help_text="Keyed by extractor name."
    )
    adapters = serializers.DictField(
        child=serializers.CharField(),
        # OPTIONAL, because a multi-extractor job does not have one. Its
        # extractors may run different language models, so the adapters are
        # reported per extractor inside `extractors` instead -- see
        # `_multi_status_document`, which is `_job_level_fields` plus
        # `extractors` and nothing else. Declared required, every poll of a
        # multi-extractor job returned a document missing a required
        # property, against a spec the client's transport is generated from.
        required=False,
        help_text="The adapter this run spent, by role -- reported because you "
        "chose them and are paying for them. Omitted for a multi-extractor "
        "job, whose extractors may differ: see `extractors[*].adapters`.",
    )
    created_at = serializers.DateTimeField(allow_null=True)
    started_at = serializers.DateTimeField(allow_null=True)
    completed_at = serializers.DateTimeField(allow_null=True)
    pages_total = serializers.IntegerField(allow_null=True)
    queued = serializers.BooleanField(
        help_text="True while the job is waiting for a concurrency slot. "
        "`status` is `pending` for a queued job and for one that has been "
        "dispatched but not started, so this is the only way to tell a "
        "progressing queue from a stuck job."
    )
    custom_data = serializers.JSONField(
        required=False, help_text="Echoed back, and absent when you sent none."
    )
    hitl_queue_name = serializers.CharField(
        required=False, help_text="The review queue that governed this job."
    )
    hitl_packet_id = serializers.CharField(
        required=False, help_text="The review packet you named."
    )
    hitl_queue_class = serializers.CharField(
        required=False,
        help_text="Present once a review push has landed; the read-back "
        "coordinate the approved-results endpoint takes.",
    )
    hitl_push_decision = serializers.CharField(
        required=False,
        help_text="Why the job was or was not pushed for review. **Read the "
        "text, not which fields are present** -- the prefixes are published "
        "in `docs/agent-kv-api.md` §3d.",
    )
    hitl_pushed = serializers.BooleanField(
        required=False, help_text="Absent until a push was tried."
    )
    error = serializers.CharField(required=False, help_text="Present when failed.")


class BatchStatusDocument(serializers.Serializer):
    """Every job one multi-document submit created.

    Each entry is the same document `GET /{job_id}` returns, not a reduced
    summary: the point of a batch handle is that you kept one id instead of
    N, and a summary would send you back to N requests.
    """

    batch_id = serializers.UUIDField()
    jobs = StatusDocument(many=True)


class ResultResponse(serializers.Serializer):
    """A terminal job's result.

    `success` describes the **job** and is the one key to branch on. A
    cancelled job whose extraction had already finished and been billed
    carries `success: true` with `status: "cancelled"`; a job that failed at a
    later stage having completed its extraction carries `success: false` with
    `extraction_salvaged: true`. See `docs/agent-kv-api.md` §5.

    The optional blocks respond to the three query flags, and the `hitl_*` and
    `custom_data` echoes live on the job row rather than in the stored result,
    so they survive a purge.
    """

    success = serializers.BooleanField()
    status = serializers.CharField(help_text="Lower-case terminal job status.")
    extractors = serializers.DictField(
        required=False,
        help_text="The extraction, keyed by extractor name. Absent on a plain "
        "failure or an ordinary cancel, where there is nothing to serve.",
    )
    usage_summary = serializers.JSONField(
        required=False,
        help_text="`total` is the authoritative billing figure; `by_extractor` "
        "attributes it. `total_cost` is the model cost on a job run on your own "
        "model keys, even when the OCR is the deployment's; on a job whose "
        "language models are the deployment's platform models or a free-signup "
        "adapter it is the deployment's price for the job, or null where none "
        "is set. "
        "Omitted when `include_metrics=false`.",
    )
    extraction_salvaged = serializers.BooleanField(
        required=False,
        help_text="Present only when a failed job carried a completed, billed "
        "extraction anyway.",
    )
    error = serializers.CharField(required=False)
    extractor_errors = serializers.DictField(
        child=serializers.CharField(),
        required=False,
        help_text="Which extractor failed, and why, keyed by extractor name. "
        "Present on a multi-extractor job's FAILED body, where the job-level "
        "`error` cannot say which of them it was.",
    )
    custom_data = serializers.JSONField(required=False)
    hitl_queue_name = serializers.CharField(required=False)
    hitl_packet_id = serializers.CharField(required=False)
    hitl_queue_class = serializers.CharField(required=False)
    hitl_push_decision = serializers.CharField(required=False)
    hitl_pushed = serializers.BooleanField(required=False)


class LogLine(serializers.Serializer):
    """One line of a job's execution log."""

    seq = serializers.IntegerField(
        help_text="Pass the highest `seq` you have seen back as `after`."
    )
    time = serializers.DateTimeField()
    level = serializers.CharField()
    stage = serializers.CharField(allow_null=True)
    message = serializers.CharField()
    extractor = serializers.CharField(
        required=False,
        help_text="Which extractor emitted this line. Present on a "
        "multi-extractor job, whose log interleaves its extractors' lines "
        "and is otherwise impossible to attribute.",
    )


class LogsResponse(serializers.Serializer):
    """A page of a job's log, oldest first.

    `next_after` is what to send as `after` on the next poll; it repeats the
    `after` you sent when the page is empty, so a loop can pass it straight
    back.
    """

    job_id = serializers.UUIDField()
    status = serializers.CharField()
    logs = LogLine(many=True)
    next_after = serializers.IntegerField()


class JobStatusOnly(serializers.Serializer):
    """Just the job's state.

    What a refused cancel and a not-yet-terminal result read answer with, so
    a caller learns why without a second request.
    """

    status = serializers.CharField(help_text="Lower-case job status.")


class CancelAccepted(serializers.Serializer):
    """The cancel was honoured."""

    status = serializers.CharField(help_text="Always `cancelled`.")


class SubmitFailed(serializers.Serializer):
    """A single-document submit that was accepted and then could not be run.

    The id is a handle for reading what happened, not something to retry
    against -- but **only where a row was written**. A failure raised before
    the row is saved (a presigned fetch refused, a document that failed the
    extension, size or MIME gates) is reported in this shape with
    `job_saved=False`, so `GET /{job_id}` for it answers 404. The `error`
    field is the whole explanation in that case, which is why it is required
    here rather than being a pointer to the row.
    """

    job_id = serializers.UUIDField()
    status = serializers.CharField(help_text="Always `failed`.")
    error = serializers.CharField()


AGENT_KV_TAG = "agentic-extract"
AGENT_KV_AUTH = [{"agentKvKey": []}]

JOB_ID_PARAMETER = OpenApiParameter(
    "job_id",
    {"type": "string", "format": "uuid"},
    OpenApiParameter.PATH,
    description="The job, as submit returned it.",
)

BATCH_ID_PARAMETER = OpenApiParameter(
    "batch_id",
    {"type": "string", "format": "uuid"},
    OpenApiParameter.PATH,
    description="The batch, as a multi-document submit returned it.",
)

# A client generated without these treats an authentication or authorization
# response as an unknown status and has nothing to branch on.
#: Not given a body: an unhandled failure is whatever the WSGI stack emits,
#: and declaring `ErrorResponse` for it would have a generated client parse a
#: shape it may not receive. `list_deployments` says the same thing the same
#: way. Universal because every operation can meet it -- the drift test holds
#: every published operation to declaring 401 and 500.
AGENT_KV_SERVER_ERROR = {
    500: OpenApiResponse(
        description="The request could not be served. The body is not "
        "guaranteed to be JSON."
    ),
}

#: 403, NOT 401. Every rejection on this prefix raises
#: `api_v2.exceptions.Forbidden` (`key_validator`, and the shared wrapper for an
#: absent header), and `docs/agent-kv-api.md` documents that as the contract. A
#: published 401 would hand a generated client a typed branch that can never
#: fire and deliver the real refusal as an undeclared status.
AGENT_KV_KEY_ERRORS = {
    403: OpenApiResponse(
        ErrorResponse,
        description="No usable Agent-KV API key was supplied -- absent, "
        "malformed, unknown, or revoked.",
    ),
}

#: Submit only. `check_key_rate` is called in `SubmitView` and in the
#: deliberately unrouted `ValidateView`, and the project configures no DRF
#: throttle -- so status, result, logs, cancel and delete cannot answer 429,
#: which is what makes a poll loop safe.
AGENT_KV_SUBMIT_RATE_ERROR = {
    429: OpenApiResponse(
        ErrorResponse,
        description="The request was refused rather than queued or left "
        "unmetered. `errors[0].code` distinguishes them: "
        "`key_rate_limit_exceeded` (the key's per-minute rate), "
        "`limiter_unavailable` (the limiter is unreachable), `queue_full` (the "
        "organisation is at its queue depth bound), and "
        "`org_concurrency_limit_exceeded` / "
        "`platform_concurrency_limit_exceeded` (a ceiling, with queueing "
        "disabled). "
        "`Retry-After` is sent on `key_rate_limit_exceeded` and "
        "`limiter_unavailable`, where the wait is known. The other three "
        "clear as jobs finish rather than after a fixed interval, so they "
        "carry no header and a caller should poll or back off. The generic "
        "`throttled` example alongside these is the error library's own "
        "placeholder for DRF throttling, which this project does not "
        "configure; no endpoint here emits that code, so do not branch on it.",
        examples=[
            # Explicit, because `StandardizedErrorsAutoSchema` injects DRF's
            # own `Throttled` example (`code: "throttled"`), which no raise
            # site in this app emits -- the project configures no DRF
            # throttle. Without these, the ONLY published 429 example was that
            # one, so a generated client had a branch that never fires and
            # none for the codes that do.
            #
            # These do not REPLACE the injected example: the library adds it
            # regardless of `examples=`, and the one class that used to filter
            # handler examples (`AgentKVAutoSchema`) was deliberately retired
            # once submit's 500 admitted the handler body -- it was never
            # keyed to 429. So the description above names `throttled` as a
            # placeholder rather than resurrecting that machinery for it.
            OpenApiExample(
                "Key rate limit",
                value={
                    "errors": [
                        {
                            "attr": None,
                            "code": "key_rate_limit_exceeded",
                            "detail": "Rate limit exceeded. Try again later.",
                        }
                    ],
                    "type": "client_error",
                },
                response_only=True,
                status_codes=["429"],
            ),
            OpenApiExample(
                "Queue full",
                value={
                    "errors": [
                        {
                            "attr": None,
                            "code": "queue_full",
                            "detail": "Too many jobs are already queued for "
                            "this organization.",
                        }
                    ],
                    "type": "client_error",
                },
                response_only=True,
                status_codes=["429"],
            ),
        ],
    ),
}

# Every job-scoped route is org-scoped: a job belonging to another
# organisation and a job that never existed are the same 404, deliberately.
JOB_SCOPED_ERRORS = {
    **AGENT_KV_KEY_ERRORS,
    **AGENT_KV_SERVER_ERROR,
    404: OpenApiResponse(
        ErrorResponse,
        description="No such job for this key's organisation -- unknown, or its "
        "retention window has passed.",
    ),
}

SUBMIT_DESCRIPTION = (
    "Starts an extraction. Takes an Agent-KV API key, which carries the "
    "organisation the job is billed to.\n\n"
    "The response is a handle, not a result: read the outcome from the "
    "status and result endpoints, or have it delivered by setting "
    "`webhook_url`. A `timeout` above zero waits for the result inline "
    "instead, for one document only.\n\n"
    "A batch is N independent jobs sharing one `batch_id` -- each keeps its "
    "own id, status, result, concurrency slot and billing. Jobs beyond the "
    "organisation's concurrency limit are queued server-side and promoted as "
    "slots free, so a batch larger than the limit is accepted rather than "
    "refused. A document the batch cannot use carries its own `error` and the "
    "others still run."
)

RESULT_DESCRIPTION = (
    "Reads a terminal job's result. Unlike the API-deployment endpoint this "
    "read is **not** one-shot: the result is served for as long as the job's "
    "retention window lasts, so a lost response can simply be re-fetched.\n\n"
    "A job that has not finished answers 409 carrying its current `status`, so "
    "a polling loop treats 409 as the normal reply and stops on 200."
)


SUBMIT_SCHEMA = extend_schema_view(
    post=extend_schema(
        operation_id="agentic_extract_submit",
        summary="Submit one or more documents for agentic extraction",
        tags=[AGENT_KV_TAG],
        auth=AGENT_KV_AUTH,
        parameters=[ResultShapeSerializer],
        request={"multipart/form-data": SubmitRequest},
        responses={
            200: OpenApiResponse(
                ResultResponse,
                description="A `timeout` above zero, and the job finished inside "
                "it: the body is the result.",
            ),
            202: OpenApiResponse(
                # Two shapes, not one with optional halves. A single-document
                # submit answers the flat handle it always has, and a batch
                # answers the batch handle; a merged schema with every key
                # optional would describe neither and would let a client
                # believe a `batch_id` might be absent from a batch reply. The
                # caller knows which they sent, so there is nothing to
                # discriminate on and no discriminator is published.
                PolymorphicProxySerializer(
                    component_name="AgenticExtractAccepted",
                    serializers=[JobHandle, BatchSubmitResponse],
                    resource_type_field_name=None,
                ),
                description="Accepted. `file` answers the flat job handle; "
                "`files` and/or `presigned_urls` answer the batch handle -- "
                "EXCEPT a multi-extractor submit, which answers the flat handle "
                "carrying its parent's id whichever part named the document, "
                "because its extractors are one job. Several extractors with "
                "several documents is refused with a 400.",
            ),
            400: OpenApiResponse(
                ErrorResponse,
                description="The request failed validation; nothing was started "
                "and nothing is billed. The document cap answers two "
                '`errors[].code` values, both with `attr: "files"`: '
                "`max_length` when one list alone exceeds 32, and `invalid` "
                "when the two together do. Branch on neither if you only need "
                "the reason -- `detail` names the combined rule in both cases.",
            ),
            402: OpenApiResponse(
                ErrorResponse,
                description="The organisation's subscription does not admit this "
                "job, or the job runs on Unstract's models or OCR and does not fit "
                "under the organisation's page cap. `errors[0].code` is "
                "`platform_page_allowance_exhausted` (a one-off allowance is used "
                "up) or `platform_page_limit_reached` (the limit for the period is "
                "reached). The pages counted are the whole document's "
                "(`page_start` / `page_end` do not reduce them), once per extractor "
                "that runs on Unstract-paid models or OCR. In a batch, a document "
                "that does not fit when no earlier document of the batch was "
                "accepted is this 402 for the whole request and the later "
                "documents are not tried; one that does not fit after an earlier "
                "document was accepted is a per-item `error` and `code` on a 202, "
                "and the accepted documents stay accepted. Callers on their own LLM "
                "keys and their own OCR are never capped.",
                examples=[
                    OpenApiExample(
                        "Platform page limit reached",
                        value={
                            "errors": [
                                {
                                    "attr": None,
                                    "code": "platform_page_limit_reached",
                                    "detail": "This organisation has used 900 of its "
                                    "1000 platform-funded pages and this submit "
                                    "needs 200 more. Jobs on your own model and "
                                    "OCR adapters are not counted.",
                                }
                            ],
                            "type": "client_error",
                        },
                        response_only=True,
                        status_codes=["402"],
                    ),
                ],
            ),
            500: OpenApiResponse(
                # Three shapes. A single-document submit answers `SubmitFailed`;
                # a batch where NOTHING was accepted answers the batch body with
                # `accepted: 0`, so a client deserializing `SubmitFailed` there
                # finds no `job_id` and fails to parse the per-file reasons that
                # are the whole point of the batch shape. `ErrorResponse` is the
                # third because an unhandled fault on this path really does
                # reach the caller: the queue-depth COUNT runs before the
                # guarded block, so a dropped connection there is the exception
                # handler's body, not either of ours.
                PolymorphicProxySerializer(
                    component_name="AgenticExtractSubmitFailed",
                    serializers=[SubmitFailed, BatchSubmitResponse, ErrorResponse],
                    resource_type_field_name=None,
                ),
                description="Accepted and then not runnable, or an unhandled "
                "server fault. A single-document submit carries the job that "
                "failed; a batch in which nothing was accepted carries the "
                "batch body with `accepted: 0`; an unexpected fault carries "
                "the standard error body.",
            ),
            404: OpenApiResponse(
                ErrorResponse,
                description="Only reachable with `timeout` set. A synchronous "
                "submit holds the request open, and answers 404 when the job's "
                "files were purged while it was still waiting: a concurrent "
                "`DELETE /{job_id}`, or a TTL sweep landing mid-wait. Both mark "
                "the job purged, and this reader owes the same answer "
                "`GET /{job_id}/result` gives a purged job rather than serving "
                "a result whose document is gone. Note it does NOT check the "
                "retention window -- an asynchronous submit never answers 404, "
                "and a `timeout` cannot outlive `AGENT_KV_RESULT_TTL_DAYS` at "
                "any sanctioned `AGENT_KV_MAX_TIMEOUT_SECONDS`.",
            ),
            501: OpenApiResponse(
                ErrorResponse,
                description="The extraction engine is not available on this "
                "deployment. Every submit answers this on a build without the "
                "engine plugin, so it is the first response an OSS deployment "
                "returns.",
            ),
            503: OpenApiResponse(
                ErrorResponse,
                description="The subscription could not be checked, or the page "
                "cap could not be (`errors[0].code` `platform_models_unavailable`: "
                "this deployment has no page policy, none is configured, or the "
                "check failed), so the request was not admitted. The cap check "
                "fails closed for platform-funded jobs only; a caller on its own "
                "LLM keys and its own OCR is never refused this way. Distinct "
                "from 501: the engine may be present and the lookup is what "
                "failed.",
                examples=[
                    OpenApiExample(
                        "Platform models unavailable",
                        value={
                            "errors": [
                                {
                                    "attr": None,
                                    "code": "platform_models_unavailable",
                                    "detail": "Platform models and OCR are not "
                                    "available for this request on this "
                                    "deployment; submit with your own model and "
                                    "OCR adapters",
                                }
                            ],
                            "type": "client_error",
                        },
                        response_only=True,
                        status_codes=["503"],
                    ),
                ],
            ),
            **AGENT_KV_KEY_ERRORS,
            **AGENT_KV_SUBMIT_RATE_ERROR,
        },
        description=SUBMIT_DESCRIPTION,
    ),
)

BATCH_STATUS_SCHEMA = extend_schema_view(
    get=extend_schema(
        operation_id="agentic_extract_batch_status",
        summary="Read every job a multi-document submit created",
        tags=[AGENT_KV_TAG],
        auth=AGENT_KV_AUTH,
        parameters=[BATCH_ID_PARAMETER],
        responses={
            200: BatchStatusDocument,
            **AGENT_KV_KEY_ERRORS,
            **AGENT_KV_SERVER_ERROR,
            404: OpenApiResponse(
                ErrorResponse,
                description="No such batch for this key's organisation -- unknown, "
                "or every job in it has passed its retention window.",
            ),
        },
        description="Reads the N jobs of one batch in submission order. Each "
        "entry is the same document the single-job status endpoint returns.",
    ),
)

STATUS_SCHEMA = extend_schema_view(
    get=extend_schema(
        operation_id="agentic_extract_status",
        summary="Read an extraction job's status",
        tags=[AGENT_KV_TAG],
        auth=AGENT_KV_AUTH,
        parameters=[JOB_ID_PARAMETER],
        responses={200: StatusDocument, **JOB_SCOPED_ERRORS},
        description="Reads how far a job has got. Cheap and not rate-limited, "
        "so a poll loop is safe; `webhook_url` on submit is the alternative.",
    ),
    delete=extend_schema(
        operation_id="agentic_extract_delete",
        summary="Delete a job's documents and result",
        tags=[AGENT_KV_TAG],
        auth=AGENT_KV_AUTH,
        parameters=[JOB_ID_PARAMETER],
        responses={
            204: OpenApiResponse(
                description="The deletion is recorded and the files are gone. The "
                "job row survives as an audit trail, so its status endpoint keeps "
                "answering while its result and log endpoints 404."
            ),
            **JOB_SCOPED_ERRORS,
        },
        description="Destroys the staged document and the stored result, and "
        "cancels the job first if it is still running. Not reversible, and the "
        "result cannot be fetched afterwards.",
    ),
)

RESULT_SCHEMA = extend_schema_view(
    get=extend_schema(
        operation_id="agentic_extract_result",
        summary="Read a finished job's result",
        tags=[AGENT_KV_TAG],
        auth=AGENT_KV_AUTH,
        parameters=[JOB_ID_PARAMETER, ResultShapeSerializer],
        responses={
            200: ResultResponse,
            400: OpenApiResponse(
                ErrorResponse,
                description="A shaping flag carried a value that is not a "
                "boolean. A misspelled value such as "
                "`?include_metadata=flase` is refused rather than read as "
                "`false`, so a typo cannot quietly delete the audit trail from "
                "the response.",
            ),
            409: OpenApiResponse(
                JobStatusOnly,
                description="The job has not finished; the body carries its "
                "current `status`.",
            ),
            **JOB_SCOPED_ERRORS,
        },
        description=RESULT_DESCRIPTION,
    ),
)

LOGS_SCHEMA = extend_schema_view(
    get=extend_schema(
        operation_id="agentic_extract_logs",
        summary="Read a job's execution log",
        tags=[AGENT_KV_TAG],
        auth=AGENT_KV_AUTH,
        parameters=[
            JOB_ID_PARAMETER,
            OpenApiParameter(
                "after",
                {"type": "integer", "minimum": 0},
                OpenApiParameter.QUERY,
                description="The highest `seq` already seen, so a poll asks only "
                "for what is new. Default 0.",
            ),
            OpenApiParameter(
                "limit",
                {"type": "integer", "minimum": 1},
                OpenApiParameter.QUERY,
                description="Lines per page.",
            ),
            OpenApiParameter(
                "level",
                {"type": "string"},
                OpenApiParameter.QUERY,
                description="Return this level and above, case-insensitive.",
            ),
        ],
        responses={
            200: LogsResponse,
            400: OpenApiResponse(
                ErrorResponse, description="A query parameter was malformed."
            ),
            **JOB_SCOPED_ERRORS,
        },
        description="Reads the job's log, oldest first. Served for as long as "
        "the result is: past the retention window, or after a delete, the log "
        "is gone with the files.",
    ),
)

CANCEL_SCHEMA = extend_schema_view(
    post=extend_schema(
        operation_id="agentic_extract_cancel",
        summary="Cancel a running job",
        tags=[AGENT_KV_TAG],
        auth=AGENT_KV_AUTH,
        parameters=[JOB_ID_PARAMETER],
        request=None,
        responses={
            200: CancelAccepted,
            409: OpenApiResponse(
                JobStatusOnly,
                description="The job had already finished; the body carries the "
                "status it finished in.",
            ),
            **JOB_SCOPED_ERRORS,
        },
        description="Cancels a job that has not finished. A cancel that lands "
        "after the extraction has completed loses the race and answers 409 -- "
        "the work was done and billed, and the result is served as usual.",
    ),
)
