"""The committed spec is the contract the published clients are generated from.

A route, serializer or schema-annotation change that is not regenerated ships a
spec describing an API the server no longer serves, so drift fails here rather
than in a client repo.

Drift alone would pass on a spec that is uniformly wrong, so the tests below
also anchor the parts a client breaks on -- the upload encoding, the nullable
result, the error body -- to the code that produces them.
"""

import dataclasses
import json

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import resolve, reverse
from drf_spectacular.drainage import warn
from drf_spectacular.generators import SchemaGenerator
from middleware.exception import drf_logging_exc_handler
from platform_api.models import ApiKeyPermission
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.test import APIRequestFactory
from utils.user_context import UserContext
from workflow_manager.endpoint_v2.dto import FileExecutionResult
from workflow_manager.workflow_v2.dto import ExecutionResponse

from api_v2.api_deployment_views import APIDeploymentViewSet
from api_v2.management.commands.generate_docstudio_spec import (
    DEFAULT_OUT,
    DOWNSTREAM,
    ORG_SEGMENT,
    REGENERATE,
    SpecGenerationFailed,
    render_spec,
)
from api_v2.serializers import (
    APIExecutionResponseSerializer,
    ExecutionRequestSerializer,
)

#: Keys under a path item that are operations. The rest -- `parameters`,
#: `summary`, vendor extensions -- describe the path, not a call.
_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")

#: Documented on a file result but absent from the DTO: the workflow copies it
#: up from the extraction metadata when the request asks for it.
_PROMOTED_FILE_RESULT_FIELDS = {"extracted_text"}

#: Responses whose published example already contradicted its schema before
#: this check existed. All three are the deployment operations declaring a
#: non-error body for a status the standardized-errors schema class also
#: injects a handler-shaped example for. Recorded rather than silently skipped:
#: the check below fails on any *new* instance, and this list is the debt.
#: Keyed by schema name as well, so that a response later declaring a
#: *different* non-`ErrorResponse` body stops inheriting the suppression.
_KNOWN_EXAMPLE_DIVERGENCES = {
    ("status", "406", "NotAcceptable", "AcknowledgedResponse"),
    ("status", "500", "APIException", "StatusResponse"),
    ("execute", "500", "APIException", "ExecuteResponse"),
}

#: The bodies the exception handler produces, and so the only ones whose
#: injected handler example is correct for them.
_HANDLER_SHAPED_SCHEMAS = {"ErrorResponse", "DeploymentErrorResponse"}


def _admits_handler_body(spec: dict, ref: str) -> bool:
    """Does `ref` declare a body the exception handler can produce?

    Resolves one level of `oneOf`, because a response may legitimately declare
    a union that includes the handler shape -- submit's 500 does, since the
    queue-depth count runs before its guarded block and an unhandled fault
    there really does reach the caller as the handler body. Without this the
    check reads such a union as "not handler-shaped" and calls the handler's
    own example a contradiction.
    """
    name = ref.split("/")[-1]
    if name in _HANDLER_SHAPED_SCHEMAS:
        return True
    schema = spec.get("components", {}).get("schemas", {}).get(name, {})
    return any(
        member.get("$ref", "").split("/")[-1] in _HANDLER_SHAPED_SCHEMAS
        for member in schema.get("oneOf", [])
    )


#: The operations served by an API deployment, as opposed to the platform-key
#: operations that describe the account. They authenticate differently and can
#: fail differently, so several checks below split on this.
DEPLOYMENT_OPERATIONS = {"execute", "status"}

#: The Agentic Extraction operations. A third credential (`agentKvKey`) and a
#: third failure profile: every one of them names a job or a batch, so every
#: one can 404, and every one is metered per key, so every one can 429.
AGENT_KV_OPERATIONS = {
    "agentic_extract_submit",
    "agentic_extract_batch_status",
    "agentic_extract_status",
    "agentic_extract_delete",
    "agentic_extract_result",
    "agentic_extract_logs",
    "agentic_extract_cancel",
}

#: The operations a caller can address wrongly, because they take a body or a
#: parameter. The rest cannot answer 400 whatever the caller sends.
#:
#: Of the agentic operations only these three read anything a caller writes:
#: submit takes the whole request body, and result and logs take query
#: parameters a bad value in which is a 400. The rest take a path UUID only,
#: which the URL converter refuses by not matching -- a 404, not a 400.
REJECTABLE_REQUEST_OPERATIONS = (
    DEPLOYMENT_OPERATIONS
    | {"list_deployments"}
    | {"agentic_extract_submit", "agentic_extract_result", "agentic_extract_logs"}
)

#: The operations that answer 403 -- a credential refused, whether because it
#: was not recognised or because it may not proceed.
#:
#: Every agentic operation is here. `agent_kv.key_validator` raises
#: `api_v2.exceptions.Forbidden` on all four rejection paths, and the shared
#: wrapper does the same for an absent header, so 403 is what a caller actually
#: receives -- `docs/agent-kv-api.md` documents it as the contract. Note this
#: is the AUTHENTICATION refusal; authorization stays indistinguishable from
#: absence, so another organisation's job is still a 404.
REFUSABLE_OPERATIONS = DEPLOYMENT_OPERATIONS | {"list_deployments"} | AGENT_KV_OPERATIONS

#: The operations that name a resource which may not exist.
#:
#: Every agent-kv operation is here, for two different reasons, and the
#: distinction matters because only the first is about retention:
#:
#: - `status`, `result`, `logs` and `cancel` name a `job_id`. Another
#:   organisation's job and one that never existed are the same 404, and
#:   `result` additionally 404s once a `delete_after_read` or TTL purge has
#:   taken the files.
#: - `batch_status` names a `batch_id`, and those first two causes are the ONLY
#:   ones: job rows are retained as an audit trail, so the handle keeps
#:   answering after the results it points at have been blanked.
#: - `submit` is the non-obvious member: it creates the job it answers with, so
#:   it names no resource a caller could get wrong. But with `timeout` set it
#:   holds the request open and then READS the result, and a `delete_after_read`
#:   job whose files were purged while the caller was still waiting answers 404
#:   there. An asynchronous submit never does, so this covers one branch of the
#:   operation rather than all of it.
MISSING_RESOURCE_OPERATIONS = DEPLOYMENT_OPERATIONS | AGENT_KV_OPERATIONS


@pytest.fixture(autouse=True)
def _outside_any_request() -> None:
    """Generation reaches the organisation-scoped managers, and the command
    runs with nothing in this thread-local. A value left by an earlier test
    sends them to a database these tests do not open.
    """
    UserContext.set_organization_identifier(None)


def _committed() -> dict:
    return json.loads(DEFAULT_OUT.read_text())


def _schema(name: str) -> dict:
    return _committed()["components"]["schemas"][name]


def _operations(spec: dict) -> list[tuple[str, str, dict]]:
    """Every (path, method, operation) the spec documents.

    The spec grows an endpoint at a time, and a check written against exactly
    one of them fails on the next addition without anything being wrong.
    """
    operations = [
        (path, method, operation)
        for path, path_item in spec["paths"].items()
        for method, operation in path_item.items()
        if method in _METHODS
    ]
    assert operations, "the spec documents no operation at all"
    return operations


def test_committed_spec_matches_the_code() -> None:
    assert DEFAULT_OUT.exists(), f"{DEFAULT_OUT} is missing"
    assert DEFAULT_OUT.read_text() == render_spec(), (
        f"{DEFAULT_OUT} is out of date. Run `{REGENERATE}` from `backend/` and "
        f"commit the result.\n\n{DOWNSTREAM}"
    )


def test_a_generator_diagnostic_fails_generation(monkeypatch) -> None:
    """An operation spectacular could not resolve is published empty rather
    than dropped, so the drift comparison would certify the gap.
    """

    def guessing_generator(self, request=None, public=False) -> dict:
        warn("unable to guess serializer")
        return {"openapi": "3.0.3", "paths": {}}

    monkeypatch.setattr(SchemaGenerator, "get_schema", guessing_generator)

    with pytest.raises(SpecGenerationFailed, match="unable to guess serializer"):
        render_spec()


def test_a_path_outside_the_published_mounts_fails_generation(monkeypatch) -> None:
    """The gate the diff widened, exercised on the branch it protects.

    Widening it from one prefix to two is exactly the edit that could admit
    everything; the accept direction is covered incidentally by every other
    test here, and only this one covers the refusal.
    """

    def off_prefix_generator(self, request=None, public=False) -> dict:
        # Otherwise-valid, so the OpenAPI-validity gate below cannot be what
        # raises: matching on the path alone passed even with the prefix gate
        # removed, because the validity error quotes the instance back.
        return {
            "openapi": "3.0.3",
            "info": {"title": "t", "version": "v1"},
            "paths": {"/private/api/{org_name}/": {}},
        }

    monkeypatch.setattr(SchemaGenerator, "get_schema", off_prefix_generator)

    with pytest.raises(SpecGenerationFailed, match="outside the published mounts"):
        render_spec()


#: Any UUID will do; the agentic routes' converters only have to match.
_A_UUID = "00000000-0000-4000-8000-000000000000"


def _routed(path: str) -> str:
    """The path Django's URLconf sees, given a documented one.

    They differ by the organisation segment, which `OrganizationMiddleware`
    strips before routing, and by the path parameters, which have to be
    concrete for the UUID converters on the agentic routes to match at all.
    """
    concrete = path.replace("{org_name}", "ORG").replace("{api_name}", "API")
    concrete = concrete.replace("{job_id}", _A_UUID).replace("{batch_id}", _A_UUID)
    return concrete.replace(f"/{ORG_SEGMENT}/", "/")


def test_spec_paths_are_the_urls_the_server_serves() -> None:
    """Resolves the real mount rather than restating it: a spec generated for
    URLs the server does not serve is the failure this file exists to catch.
    """
    served = reverse(
        "api_deployment_execution", kwargs={"org_name": "ORG", "api_name": "API"}
    )
    documented = [_routed(path) for path in _committed()["paths"]]

    assert served.rstrip("/") in [path.rstrip("/") for path in documented]
    for path in documented:
        # Raises Resolver404 if the spec documents a URL nothing answers.
        #
        # EXACTLY as documented, trailing slash included or not. This used to
        # append one to a slashless path, which was dead code while every
        # published route ended in a slash -- and the moment one did not, it
        # turned "the server does not serve this path" into "the server serves
        # a different path", which is the failure this test is named for.
        # Django's APPEND_SLASH redirects a slashless request to the slashed
        # route, and a generated client following that redirect re-issues a
        # POST as a GET.
        resolve(path)


def test_the_listing_is_documented_at_the_url_the_server_serves() -> None:
    """The listing's mount is restated in `deployment_spec_urls` rather than
    selected, so nothing but this holds it to the route it stands for.
    """
    (documented,) = (
        path
        for path, _, operation in _operations(_committed())
        if operation["operationId"] == "list_deployments"
    )

    assert _routed(documented) == reverse("tenant:api_deployment")


def test_the_listing_documents_only_the_method_it_publishes() -> None:
    """The served route also answers POST to create a deployment, which is not
    published; the restated route names one method, and this says which.
    """
    served = resolve(reverse("tenant:api_deployment"))
    assert served.func.cls is APIDeploymentViewSet
    assert served.func.actions["get"] == APIDeploymentViewSet.list.__name__

    (path,) = (
        path
        for path, _, operation in _operations(_committed())
        if operation["operationId"] == "list_deployments"
    )
    assert set(_committed()["paths"][path]) & set(_METHODS) == {"get"}


def test_the_listing_asks_for_the_organisation_it_lists() -> None:
    """The counterpart of `test_the_identity_read_asks_for_no_organisation`.
    The router never sees this segment, so nothing but generation puts it in
    the spec.
    """
    reads = [
        (path, operation)
        for path, _, operation in _operations(_committed())
        if operation["operationId"] == "list_deployments"
    ]

    assert reads
    for path, operation in reads:
        assert ORG_SEGMENT in path, path
        declared = [
            parameter
            for parameter in operation["parameters"]
            if parameter["in"] == "path"
        ]
        assert [parameter["name"] for parameter in declared] == ["org_id"], path
        assert declared[0]["required"] is True, path


def test_the_listed_fields_a_client_reads_are_not_optional() -> None:
    """The model defaults these, so DRF reports them optional for a request
    body. In a response they are always sent, and a client that types them
    nullable makes every caller check a key that is always there.
    """
    listed = _schema("APIDeploymentSummary")

    assert {
        "api_name",
        "api_endpoint",
        "display_name",
        "description",
        "is_active",
    } <= set(listed["required"])


def test_spec_documents_the_deployment_operations() -> None:
    spec = _committed()
    documented = {operation["operationId"] for _, _, operation in _operations(spec)}

    assert {"execute", "status"} <= documented
    assert "deployment" in [tag["name"] for tag in spec["tags"]]


def test_every_operation_names_the_credential_it_takes() -> None:
    """Without this the unset DRF authentication default is published as
    though it were a decision, and no generated client can authenticate.

    Which credential differs by operation -- a deployment key runs a
    deployment, a platform key describes itself -- so what is pinned here is
    that each operation names exactly one, and that the scheme it names is
    declared and is a bearer token.
    """
    spec = _committed()
    schemes = spec["components"]["securitySchemes"]

    for path, method, operation in _operations(spec):
        security = operation["security"]
        assert len(security) == 1, f"{method} {path}"
        (requirement,) = security
        (name,) = requirement
        assert requirement[name] == [], f"{method} {path}"
        assert (schemes[name]["type"], schemes[name]["scheme"]) == (
            "http",
            "bearer",
        ), f"{method} {path}"


def test_the_deployment_operations_take_the_deployment_key() -> None:
    """The credential each operation names is part of its contract, so the
    pairing is pinned rather than left to the loop above.
    """
    for path, method, operation in _operations(_committed()):
        if operation["operationId"] in DEPLOYMENT_OPERATIONS:
            assert operation["security"] == [{"deploymentKey": []}], f"{method} {path}"
        elif operation["operationId"] in AGENT_KV_OPERATIONS:
            assert operation["security"] == [{"agentKvKey": []}], f"{method} {path}"
        else:
            assert operation["security"] == [{"platformKey": []}], f"{method} {path}"


def test_clients_can_branch_on_every_failure_they_will_see() -> None:
    """Every operation authenticates and can fail on the server, so a refusal
    branch and a server-fault branch are what a client needs whatever it is
    calling.

    403 is not universal: it moved to the deployment check below once `whoami`
    became the first operation that authenticates but cannot refuse. Keeping it
    here would have forced a status the published path can never send.

    The refusal status is not universal EITHER, which is why this asks for one
    of the two rather than for 401: the deployment prefix answers 401, and the
    agentic prefix answers 403 because `key_validator` raises `Forbidden`.
    Demanding 401 everywhere published a branch the agentic routes can never
    take and left their real refusal undeclared.
    """
    for path, method, operation in _operations(_committed()):
        responses = set(operation["responses"])
        assert "500" in responses, f"{method} {path}"
        assert responses & {"401", "403"}, f"{method} {path}"


def test_operations_document_a_rejected_request_only_where_one_is_possible() -> None:
    """Kept off the universal check above: a request carrying no body and no
    parameter cannot be malformed, not every credential can be refused once it
    is recognised, nothing but the deployment operations names a resource that
    can be missing, and documenting a status an operation cannot return hands
    clients a dead branch.
    """
    for path, method, operation in _operations(_committed()):
        responses = set(operation["responses"])
        operation_id = operation["operationId"]
        assert ("400" in responses) is (
            operation_id in REJECTABLE_REQUEST_OPERATIONS
        ), f"{method} {path}"
        assert ("403" in responses) is (
            operation_id in REFUSABLE_OPERATIONS
        ), f"{method} {path}"
        assert ("404" in responses) is (
            operation_id in MISSING_RESOURCE_OPERATIONS
        ), f"{method} {path}"


def test_only_the_execution_endpoint_documents_the_statuses_only_it_returns() -> None:
    """Fetching a document and taking a rate-limit slot happen on the execute
    call alone, so declaring them on the status read hands clients branches
    that can never be taken.

    429 is the exception, and on the agentic path it belongs to SUBMIT ALONE.
    `check_key_rate` is called in `SubmitView` and in the deliberately unrouted
    `ValidateView`, and the project configures no DRF throttle -- so status,
    result, logs, cancel and delete cannot answer one, which is exactly what
    `docs/AGENT_KV_RATE_LIMITING.md` promises and what makes a poll loop safe.
    Declaring it on the reads handed clients backoff logic for a refusal that
    cannot arrive, on the loop this endpoint's async design depends on.
    """
    fetch_and_rate_limit = {"413", "429", "502", "504"}
    for _, _, operation in _operations(_committed()):
        declared = fetch_and_rate_limit & set(operation["responses"])
        if operation["operationId"] == "execute":
            assert declared == fetch_and_rate_limit
        elif operation["operationId"] == "agentic_extract_submit":
            assert declared == {"429"}
        elif operation["operationId"] in AGENT_KV_OPERATIONS:
            assert not declared
        else:
            assert not declared


def test_the_one_shot_read_is_documented_where_a_client_will_see_it() -> None:
    """The semantics that a status read destroys the result must reach the
    generated client, not live in a source comment.
    """
    reads = [
        operation
        for _, _, operation in _operations(_committed())
        if operation["operationId"] == "status"
    ]

    assert reads
    for status_op in reads:
        assert "one-shot" in status_op["description"]
        # A pending poll answers 422, so a client that raises on non-2xx needs
        # to be told before it wraps this endpoint in a loop.
        assert "422" in status_op["description"]
        assert status_op["responses"]["406"]["description"].strip()


# What each description asserts about how the server behaves. Prose that makes
# a promise is contract text, and reaches the caller as the client's docstring
# and the CLI's help, so it is pinned like any other part of the contract.
BEHAVIOUR_PROMISED_IN_PROSE = {
    "whoami": ["no organisation segment", "rejected as unauthenticated"],
    "list_deployments": ["not part of this listing", "most recent run first"],
    "execute": [
        "global API deployment key",
        "carrying neither is rejected",
        "`timeout` of -1",
    ],
    "status": ["one-shot", "422"],
    "agentic_extract_submit": [
        # The response is a handle, not a result -- the single thing a caller
        # coming from the deployment endpoint gets wrong.
        "a handle, not a result",
        # Queueing is what makes a batch larger than the limit legal, and a
        # client that does not know it will size its batches to the limit.
        "queued server-side",
        "one `batch_id`",
    ],
    "agentic_extract_result": [
        # The opposite of the deployment endpoint's one-shot read, and the
        # reason a client need not hoard the first response it sees.
        "not** one-shot",
        "409",
    ],
    "agentic_extract_status": ["not rate-limited"],
    "agentic_extract_logs": ["oldest first"],
    "agentic_extract_cancel": ["loses the race"],
    "agentic_extract_delete": ["Not reversible"],
    "agentic_extract_batch_status": ["submission order"],
}


def test_every_operation_carries_a_summary_a_command_list_can_show() -> None:
    """A generated client headlines its method with the summary, and a CLI
    built from this spec lists each command by it. Without one the listing
    falls back to the operation id, or to nothing at all.
    """
    for path, method, operation in _operations(_committed()):
        summary = operation.get("summary", "")
        assert summary, f"{method} {path}"
        # Long enough to say something, short enough for one terminal row.
        assert 20 <= len(summary) <= 60, f"{method} {path}: {summary}"
        assert not summary.endswith("."), f"{method} {path}: {summary}"
        assert summary != operation["description"], f"{method} {path}"


def test_each_description_still_promises_what_it_promised() -> None:
    """These sentences are the only place a caller learns the behaviour they
    describe, and nothing else fails when one is edited away.
    """
    described = {
        operation["operationId"]: operation["description"]
        for _, _, operation in _operations(_committed())
    }

    assert set(described) == set(BEHAVIOUR_PROMISED_IN_PROSE)
    for operation_id, promises in BEHAVIOUR_PROMISED_IN_PROSE.items():
        for promise in promises:
            assert promise in described[operation_id], f"{operation_id}: {promise}"


def test_documents_are_uploaded_as_binary_not_as_urls() -> None:
    """A bare DRF FileField documents as `format: uri`, which generators turn
    into a string parameter and no multipart upload.
    """
    files = _schema("ExecuteRequest")["properties"]["files"]

    assert files["items"] == {"type": "string", "format": "binary"}


def test_the_internal_execute_option_is_withdrawn_but_still_accepted() -> None:
    assert "use_file_history" not in _schema("ExecuteRequest")["properties"]

    request = ExecutionRequestSerializer(
        data={
            "use_file_history": True,
            "presigned_urls": ["https://bucket.s3.amazonaws.com/doc.pdf"],
        }
    )
    assert request.is_valid(), request.errors
    assert request.validated_data["use_file_history"] is True


def test_the_result_a_pending_execution_omits_is_documented_nullable() -> None:
    """Both endpoints send `result: null` until the execution finishes, and a
    generated deserialiser iterates that field.
    """
    assert _schema("ExecutionMessage")["properties"]["result"]["nullable"] is True
    assert _schema("StatusResponse")["properties"]["message"]["nullable"] is True


def test_the_documented_response_fields_are_ones_the_code_produces() -> None:
    """`APIExecutionResponseSerializer` builds the live execute response, so a
    field documented here that the DTO no longer carries reaches clients as a
    field the server never sends.
    """
    documented = set(APIExecutionResponseSerializer().get_fields())
    produced = {field.name for field in dataclasses.fields(ExecutionResponse)}

    assert documented <= produced, documented - produced


def test_the_documented_file_result_fields_are_ones_the_code_produces() -> None:
    documented = set(_schema("FileResult")["properties"])
    produced = {
        field.name for field in dataclasses.fields(FileExecutionResult)
    } | _PROMOTED_FILE_RESULT_FIELDS

    assert documented <= produced, documented - produced


def test_the_status_read_documents_the_two_keys_it_returns() -> None:
    """The status view builds its body literally, so the spec is the only
    place the pair is written down.
    """
    status_response = _schema("StatusResponse")

    assert set(status_response["properties"]) == {"status", "message"}
    assert status_response["properties"]["message"]["items"]["$ref"].endswith(
        "/FileResult"
    )


def test_spec_documents_the_identity_operation() -> None:
    spec = _committed()
    documented = {operation["operationId"] for _, _, operation in _operations(spec)}

    assert "whoami" in documented
    assert "identity" in [tag["name"] for tag in spec["tags"]]


def test_the_identity_read_documents_the_keys_it_returns() -> None:
    """The view builds its body literally, so the spec is the only place the
    set is written down.
    """
    whoami = _schema("WhoAmIResponse")
    fields = {"organization_id", "organization_name", "permission", "key_name"}

    assert set(whoami["properties"]) == fields
    # All four are read off a key row that always has them, so a client can
    # treat every one as present rather than guarding each.
    assert set(whoami["required"]) == fields


def test_the_documented_permission_tiers_are_the_ones_the_model_defines() -> None:
    """A tier added to the model but not the spec reaches clients as a value
    their generated enum rejects.
    """
    assert _schema("ApiKeyPermission")["enum"] == list(ApiKeyPermission.values)


def test_the_identity_reads_errors_are_the_shape_the_middleware_sends() -> None:
    """`whoami` authenticates in middleware, which answers with a bare
    `message` and does not reach the project exception handler for its credential failures -- so it must not
    publish the handler's `{type, errors[]}` shape the way the deployment
    operations legitimately do.

    Paired with `test_a_rejection_carries_the_body_the_spec_publishes` in
    `platform_api`, which pins the same claim against the wire.
    """
    spec = _committed()
    reads = [
        (path, operation)
        for path, _, operation in _operations(spec)
        if operation["operationId"] == "whoami"
    ]

    # Guarded like its sibling below: without this the whole check is skipped
    # the day the operation id moves.
    assert reads
    for path, operation in reads:
        # 401 only: the published path cannot 403 (see the note beside the
        # response declaration), so declaring one would be a dead branch.
        assert "403" not in operation["responses"], path
        ref = operation["responses"]["401"]["content"]["application/json"]["schema"][
            "$ref"
        ]
        assert ref.endswith("/PlatformKeyError"), f"401 on {path}: {ref}"
    assert set(_schema("PlatformKeyError")["properties"]) == {"message"}


def test_no_published_example_contradicts_its_own_schema() -> None:
    """The standardized-errors schema class appends an example of the exception
    handler's body to every 4xx/5xx, keyed on the status code alone -- so an
    operation that overrides the schema keeps examples describing the shape it
    replaced, and the artifact contradicts itself in one media-type object.

    Checked structurally rather than by name: any response declaring a body
    other than a handler-shaped one must carry no handler-shaped example.
    """
    matched: set[tuple[str, str, str, str]] = set()
    for path, method, operation in _operations(_committed()):
        for code, response in operation["responses"].items():
            media = response.get("content", {}).get("application/json", {})
            ref = media.get("schema", {}).get("$ref", "")
            if _admits_handler_body(_committed(), ref):
                continue
            for name, example in media.get("examples", {}).items():
                key = (operation["operationId"], code, name, ref.split("/")[-1])
                if key in _KNOWN_EXAMPLE_DIVERGENCES:
                    matched.add(key)
                    continue
                assert "errors" not in example.get("value", {}), (
                    f"{method} {path} {code}: example {name!r} shows the handler "
                    f"body, but the response declares {ref.split('/')[-1]!r}"
                )

    # Debt that pays itself down: once a divergence is fixed upstream its entry
    # stops matching and fails here, instead of lingering and silently
    # suppressing a future regression at the same coordinate.
    assert matched == _KNOWN_EXAMPLE_DIVERGENCES, (
        "these recorded divergences no longer occur and should be deleted: "
        f"{sorted(_KNOWN_EXAMPLE_DIVERGENCES - matched)}"
    )


def test_the_example_contradiction_check_actually_fires() -> None:
    """Every real candidate is currently in `_KNOWN_EXAMPLE_DIVERGENCES`, so the
    assertion above runs zero times against the committed spec. Without this, a
    defect in the check itself would be undetectable.
    """
    media = {
        "schema": {"$ref": "#/components/schemas/ExecutionResponse"},
        "examples": {"Handler": {"value": {"type": "client_error", "errors": []}}},
    }
    ref = media["schema"]["$ref"]
    offending = [
        name
        for name, example in media["examples"].items()
        if ref.split("/")[-1] not in _HANDLER_SHAPED_SCHEMAS
        and "errors" in example.get("value", {})
    ]
    assert offending == ["Handler"]


def test_the_identity_read_asks_for_no_organisation() -> None:
    """Resolving the organisation from the key is the whole point: a path
    parameter here would mean the caller had to know the answer first.
    """
    reads = [
        (path, operation)
        for path, _, operation in _operations(_committed())
        if operation["operationId"] == "whoami"
    ]

    # Guarded like its sibling at `test_the_one_shot_read_...`: an unguarded
    # loop passes by finding nothing the day the operation is renamed.
    assert reads
    for path, operation in reads:
        assert "{" not in path, path
        assert not operation.get("parameters"), path


@pytest.mark.parametrize(
    "exc",
    [APIException("Unauthorized"), ValidationError("at least one file is required")],
)
def test_the_documented_error_body_is_the_one_the_handler_sends(exc) -> None:
    """The error shape comes from the project-wide exception handler, not from
    any view, so nothing else in the spec moves when that handler changes.
    """
    request = APIRequestFactory().post("/deployment/api/org/api/")
    response = drf_logging_exc_handler(exc=exc, context={"request": request})

    error_response = _schema("ErrorResponse")
    error_detail = _schema("ErrorDetail")

    assert set(response.data) == set(error_response["required"])
    assert response.data["type"] in _schema("ErrorType")["enum"]
    for error in response.data["errors"]:
        assert set(error) == set(error_detail["required"])


def test_the_check_flag_passes_on_the_committed_spec() -> None:
    call_command("generate_docstudio_spec", "--check")


def test_the_check_flag_fails_on_a_drifted_spec(tmp_path) -> None:
    drifted = tmp_path / "drifted.json"
    drifted.write_text("{}\n")

    with pytest.raises(CommandError, match="out of date"):
        call_command("generate_docstudio_spec", "--check", "--out", str(drifted))


def test_writing_the_spec_reproduces_the_committed_file(tmp_path) -> None:
    written = tmp_path / "nested" / "spec.json"

    call_command("generate_docstudio_spec", "--out", str(written))

    assert written.read_text() == DEFAULT_OUT.read_text()


# ---------------------------------------------------------------------------
# Agentic Extraction. The whole reason these paths are in the spec is that the
# published Python client's transport is GENERATED from this file, so a client
# for this endpoint could not exist until they were -- which makes the checks
# below the ones a client breaks on, not decoration.
# ---------------------------------------------------------------------------
def test_every_agentic_route_the_server_serves_is_published() -> None:
    """Derived from the URLconf, not restated.

    A route added to `agent_kv.execution_urls` without an annotation
    generates with no request body and an empty response rather than being
    dropped, which reads downstream as a thin annotation rather than a
    missing one.
    """
    from agent_kv import execution_urls

    served = {
        reverse(
            f"agent_kv:{entry.name}"
            if hasattr(execution_urls, "app_name")
            else entry.name,
            kwargs={
                name: _A_UUID
                for name in entry.pattern.regex.groupindex
                if name in ("job_id", "batch_id")
            },
        )
        for entry in execution_urls.urlpatterns
    }
    published = {f"/{_routed(path).lstrip('/')}" for path in _committed()["paths"]}

    assert served, "the agentic urlconf is empty; this test would pass on nothing"
    for route in served:
        assert _routed(route) in published, route


def test_the_dark_validate_route_is_not_published() -> None:
    """It is deliberately unrouted (`agent_kv/execution_urls.py`), and
    publishing it would hand every generated client a method for a URL no
    deployment answers.
    """
    ids = {operation["operationId"] for _, _, operation in _operations(_committed())}

    assert not any("validate" in operation_id for operation_id in ids)


def test_the_agentic_job_routes_are_published_without_a_trailing_slash() -> None:
    """Which is how they are served. Django's `APPEND_SLASH` answers a
    slashless request for a slashed route with a 301, and a generated client
    following that redirect re-issues a POST as a GET -- so a spec that added
    slashes here would make `cancel` 405 for every caller.
    """
    agentic = [
        path
        for path, _, operation in _operations(_committed())
        if operation["operationId"] in AGENT_KV_OPERATIONS
    ]

    assert len(agentic) == len(AGENT_KV_OPERATIONS)
    for path in agentic:
        # The submit mount is the one that ends in a slash, because that is
        # the route: `path("", ...)` under a prefix that carries one.
        if path.rstrip("/").endswith("agentic-extract"):
            assert path.endswith("/"), path
        else:
            assert not path.endswith("/"), path


def test_agentic_documents_are_uploaded_as_binary_not_as_urls() -> None:
    """`agent_kv.execution_serializers.UploadField` carries the annotation that
    produces this, and its docstring claimed the fix for a year while the
    decorator was missing -- nothing caught it until these views reached the
    spec, because `format: uri` is a perfectly valid schema for a string.

    Both forms, because they are two field declarations: the scalar `file` and
    the `files` list's child.
    """
    properties = _schema("AgenticExtractSubmit")["properties"]

    assert properties["file"] == {"type": "string", "format": "binary"}
    assert properties["files"]["items"] == {"type": "string", "format": "binary"}


def test_both_accepted_shapes_are_published_for_a_submit() -> None:
    """One document answers the flat handle and a batch answers the batch
    handle, on the same 202. A merged schema with every key optional would
    describe neither, and would let a client believe a `batch_id` might be
    absent from a batch reply.
    """
    (submit,) = (
        operation
        for _, _, operation in _operations(_committed())
        if operation["operationId"] == "agentic_extract_submit"
    )
    accepted = submit["responses"]["202"]["content"]["application/json"]["schema"]
    branches = {
        ref["$ref"].split("/")[-1]
        for ref in _schema(accepted["$ref"].split("/")[-1])["oneOf"]
    }

    assert branches == {"JobHandle", "BatchSubmitResponse"}
    # The batch branch has to carry the id, or the handle is not a handle.
    assert "batch_id" in _schema("BatchSubmitResponse")["required"]


def test_the_submit_500_now_admits_the_handler_body() -> None:
    """Submit's 500 declares `ErrorResponse` among its branches, because the
    queue-depth count runs before its guarded block and an unhandled fault
    there reaches the caller as the exception handler's body. So the handler's
    example must be PUBLISHED there, not filtered out -- a closed two-member
    union plus no example told a generated client that body could not arrive.

    This replaced a test for `AgentKVAutoSchema`, a schema class that existed
    only to strip that example from submit's 500. Once the union admits the
    shape, the filter had nothing left to filter -- the library injects no
    examples for 409, the only other status it was keyed to -- so the class
    was retired rather than left as dead weight, which is what its own test
    asked for. `test_no_published_example_contradicts_its_own_schema` still
    guards the underlying invariant structurally.
    """
    media = _submit_op()["responses"]["500"]["content"]["application/json"]
    examples = media.get("examples") or {}

    assert examples, "submit's 500 publishes no handler example"
    assert any(
        "errors" in example.get("value", {}) for example in examples.values()
    ), examples


def test_no_published_default_is_a_value_its_own_field_rejects() -> None:
    """A published `default` is a value a generated client may send.

    `openapi-python-client` materialises a declared default into the request
    it builds, so a field that publishes `default: ""` while refusing a blank
    400s every request that leaves it unset. That shipped on two submit fields
    (`hitl_queue_name`, `hitl_packet_id`): the schema said `{"type":
    "string", "default": ""}`, which permits `""`, and the serializer answered
    "This field may not be blank".

    Checked against the serializer rather than the schema alone, because the
    schema is exactly what looked fine.
    """
    from agent_kv.execution_serializers import SubmitSerializer

    published = _schema("AgenticExtractSubmit")["properties"]
    fields = SubmitSerializer().fields
    checked = []
    for name, prop in published.items():
        if "default" not in prop or name not in fields:
            continue
        default = prop["default"]
        checked.append(name)
        try:
            fields[name].run_validation(default)
        except ValidationError as exc:
            pytest.fail(
                f"{name} publishes default {default!r} but its field rejects "
                f"it: {exc.detail}"
            )

    # The assertion above is vacuous if nothing was collected.
    assert "hitl_queue_name" in checked
    assert "hitl_packet_id" in checked


def _submit_op() -> dict:
    spec = _committed()
    return spec["paths"]["/api/v1/agentic-extract/"]["post"]


def test_the_accepted_description_maps_the_request_form_to_the_response_shape():
    """The 202 is an undiscriminated `oneOf`, justified on the grounds that
    "the caller knows which they sent" -- which leaves this description as
    the ONLY mapping from request form to response shape. It said
    `presigned_urls` answers the flat handle; it answers the batch handle,
    because `uploads_field` is `files` for anything that is not the legacy
    `file` part. A client following it looked for a `job_id` that is not there.
    """
    description = _submit_op()["responses"]["202"]["description"]

    assert "`file` answers the flat job handle" in description
    assert "`files` and/or `presigned_urls` answer the batch handle" in description
    # The exact wording that was wrong, in case someone restores it.
    assert "`file` or `presigned_urls` answers the " not in description


def test_engine_unavailable_is_declared_and_is_not_confused_with_503():
    """`EngineUnavailable.status_code` is 501 and it is the ONLY response a
    build without the engine plugin gives, so an undeclared 501 was the first
    thing a generated client met. The declared 503 carried the 501's text
    verbatim, sending an operator after the wrong fault.
    """
    from agent_kv.exceptions import EngineUnavailable

    assert EngineUnavailable.status_code == 501

    responses = _submit_op()["responses"]
    assert "501" in responses, "submit can answer 501; the spec must say so"
    assert "engine is not available" in responses["501"]["description"]
    # 503 is the subscription gate, a different fault with a different fix.
    assert "engine is not available" not in responses["503"]["description"]
    assert "subscription could not be checked" in responses["503"]["description"]


def test_the_submit_500_admits_the_batch_body_as_well():
    """`_batch_response` answers 500 with the BATCH body when nothing was
    accepted -- one expired presigned signature is enough. Declaring only
    `SubmitFailed`, whose `job_id`/`status`/`error` are all required, made a
    generated client fail to parse the per-file reasons it was handed.
    """
    ref = _submit_op()["responses"]["500"]["content"]["application/json"]["schema"]
    component = ref["$ref"].rsplit("/", 1)[-1]
    refs = {b["$ref"].rsplit("/", 1)[-1] for b in _schema(component)["oneOf"]}

    # `ErrorResponse` is the third branch: the queue-depth COUNT runs before
    # submit's guarded block, so a dropped connection there escapes as the
    # exception handler's body -- a shape a closed two-member union told a
    # generated client it could not receive.
    assert refs == {"SubmitFailed", "BatchSubmitResponse", "ErrorResponse"}


def test_the_status_document_publishes_queued():
    """Introduced in the 202 because it "is the only way to tell them apart",
    then omitted from the document a caller actually polls.
    """
    status_doc = _schema("StatusDocument")

    assert "queued" in status_doc["properties"]
    assert status_doc["properties"]["queued"]["type"] == "boolean"
    # Always present, not conditional: a caller comparing 32 batch entries
    # needs it on every one.
    assert "queued" in status_doc["required"]
