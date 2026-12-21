"""Vertex AI adapters refuse a blank key (UN-4757).

LiteLLM reads an empty ``vertex_credentials`` as none and falls back to the
pod's own credentials (``VERTEXAI_CREDENTIALS``, or ``VERTEX_CREDENTIALS`` for
embeddings, then Application Default Credentials), so a blank key would run
the call as the pod's Google identity instead of the tenant's service account.
"""

import json

import pytest
from unstract.core.network.destination import MODE_ENV

from unstract.sdk1.adapters.adapterkit import Adapterkit
from unstract.sdk1.adapters.base1 import (
    AWSBedrockEmbeddingParameters,
    OpenAIEmbeddingParameters,
    VertexAIEmbeddingParameters,
    VertexAILLMParameters,
)
from unstract.sdk1.adapters.blank_credentials import (
    VERTEX_ROUTE_REQUIRES_CREDENTIALS,
    check_blank_credentials_by_id,
    check_vertex_route,
)
from unstract.sdk1.adapters.constants import Common
from unstract.sdk1.exceptions import SdkError

SA_KEY = json.dumps({"type": "service_account", "project_id": "p"})
REFUSED = "Vertex AI credentials are required"

LLM_METADATA = {"model": "gemini-2.5-flash", "project": "p", "location": "us-central1"}
EMBEDDING_METADATA = {
    "model": "text-embedding-005",
    "project": "p",
    "location": "us-central1",
}

PARAMS = [
    pytest.param(VertexAILLMParameters, LLM_METADATA, id="llm"),
    pytest.param(VertexAIEmbeddingParameters, EMBEDDING_METADATA, id="embedding"),
]
BLANK = ["", "   ", "\n\t"]


@pytest.fixture(autouse=True)
def guard_off(monkeypatch: pytest.MonkeyPatch) -> None:
    # The refusal must not depend on the destination guard being on.
    monkeypatch.delenv(MODE_ENV, raising=False)


def _adapter_id(adapter_type: str) -> str:
    return next(
        a.get_id()
        for a in (
            entry[Common.METADATA][Common.ADAPTER]
            for entry in Adapterkit().adapters.values()
        )
        if a.get_id().startswith("vertexai|")
        and a.get_adapter_type().name == adapter_type
    )


@pytest.mark.parametrize(("params", "base"), PARAMS)
@pytest.mark.parametrize("key", ["json_credentials", "vertex_credentials"])
@pytest.mark.parametrize("blank", BLANK)
def test_blank_credentials_are_refused(
    params: type, base: dict[str, str], key: str, blank: str
) -> None:
    with pytest.raises(ValueError, match=REFUSED):
        params.validate({**base, key: blank})


@pytest.mark.parametrize(("params", "base"), PARAMS)
def test_missing_credentials_are_refused(params: type, base: dict[str, str]) -> None:
    with pytest.raises(ValueError, match=REFUSED):
        params.validate(dict(base))


@pytest.mark.parametrize(("params", "base"), PARAMS)
def test_a_service_account_key_is_passed_on(params: type, base: dict[str, str]) -> None:
    validated = params.validate({**base, "json_credentials": SA_KEY})
    assert validated["vertex_credentials"] == SA_KEY


@pytest.mark.parametrize("blank", BLANK)
def test_the_llm_refuses_blank_credentials(blank: str) -> None:
    from unstract.sdk1.llm import LLM

    adapter_id = _adapter_id("LLM")
    metadata = {**LLM_METADATA, "json_credentials": blank}
    with pytest.raises(SdkError, match=REFUSED):
        LLM(adapter_id=adapter_id, adapter_metadata=metadata)


@pytest.mark.parametrize("blank", BLANK)
def test_the_embedding_refuses_blank_credentials(blank: str) -> None:
    from unstract.sdk1.embedding import Embedding

    adapter_id = _adapter_id("EMBEDDING")
    metadata = {**EMBEDDING_METADATA, "json_credentials": blank}
    with pytest.raises(SdkError, match=REFUSED):
        Embedding(adapter_id=adapter_id, adapter_metadata=metadata)


@pytest.mark.parametrize(
    ("adapter_type", "base"),
    [("LLM", LLM_METADATA), ("EMBEDDING", EMBEDDING_METADATA)],
)
@pytest.mark.parametrize("blank", BLANK)
def test_the_save_check_refuses_blank_credentials(
    adapter_type: str, base: dict[str, str], blank: str
) -> None:
    adapter_id = _adapter_id(adapter_type)
    metadata = {**base, "json_credentials": blank}
    with pytest.raises(ValueError, match=REFUSED):
        check_blank_credentials_by_id(adapter_id, metadata)


@pytest.mark.parametrize("metadata", [5, "abc", ["json_credentials"], None])
def test_the_save_check_refuses_settings_that_are_not_an_object(metadata: object) -> None:
    adapter_id = _adapter_id("LLM")
    with pytest.raises(ValueError, match="must be a JSON object"):
        check_blank_credentials_by_id(adapter_id, metadata)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("credentials", "refused"), [(SA_KEY, False), ("", True), ("  ", True)]
)
def test_the_save_check_does_not_trip_on_other_malformed_fields(
    credentials: str, refused: bool
) -> None:
    # A non-string location made the field mapping raise AttributeError (a 500
    # on save); the check reads only the key.
    metadata = {**LLM_METADATA, "location": 5, "json_credentials": credentials}
    adapter_id = _adapter_id("LLM")
    if refused:
        with pytest.raises(ValueError, match=REFUSED):
            check_blank_credentials_by_id(adapter_id, metadata)
    else:
        check_blank_credentials_by_id(adapter_id, metadata)


@pytest.mark.parametrize(
    ("metadata", "refused"),
    [
        # A non-empty vertex_credentials wins over json_credentials; an empty
        # one falls through to it, as in _map_vertex_fields.
        ({"vertex_credentials": SA_KEY, "json_credentials": ""}, False),
        ({"vertex_credentials": "", "json_credentials": SA_KEY}, False),
        ({"vertex_credentials": "  ", "json_credentials": SA_KEY}, True),
    ],
)
def test_the_save_check_reads_the_key_validate_passes_on(
    metadata: dict[str, str], refused: bool
) -> None:
    full = {**LLM_METADATA, **metadata}
    adapter_id = _adapter_id("LLM")
    if refused:
        with pytest.raises(ValueError, match=REFUSED):
            check_blank_credentials_by_id(adapter_id, full)
        with pytest.raises(ValueError, match=REFUSED):
            VertexAILLMParameters.validate(full)
    else:
        check_blank_credentials_by_id(adapter_id, full)
        VertexAILLMParameters.validate(full)


@pytest.mark.parametrize(
    "credentials", [{"type": "service_account"}, ["k"], 5, {}, [], 0]
)
def test_a_key_that_is_not_text_is_told_so(credentials: object) -> None:
    adapter_id = _adapter_id("LLM")
    metadata = {**LLM_METADATA, "json_credentials": credentials}
    with pytest.raises(ValueError, match="as text"):
        check_blank_credentials_by_id(adapter_id, metadata)


def test_a_null_key_is_told_it_is_required() -> None:
    adapter_id = _adapter_id("LLM")
    metadata = {**LLM_METADATA, "json_credentials": None}
    with pytest.raises(ValueError, match=REFUSED):
        check_blank_credentials_by_id(adapter_id, metadata)


@pytest.mark.parametrize(
    ("adapter_type", "base"),
    [("LLM", LLM_METADATA), ("EMBEDDING", EMBEDDING_METADATA)],
)
def test_the_save_check_passes_a_service_account_key(
    adapter_type: str, base: dict[str, str]
) -> None:
    # Both checks: the class's own and the route check on its validated output.
    check_blank_credentials_by_id(
        _adapter_id(adapter_type), {**base, "json_credentials": SA_KEY}
    )


def test_other_adapters_have_no_save_check() -> None:
    openai = next(i for i in Adapterkit().adapters if i.startswith("openai|"))
    check_blank_credentials_by_id(openai, {"model": "gpt-4o", "api_key": ""})


@pytest.mark.parametrize("metadata", [[1, 2], "ab", None])
def test_other_adapters_leave_settings_that_are_not_an_object_alone(
    metadata: object,
) -> None:
    openai = next(i for i in Adapterkit().adapters if i.startswith("openai|"))
    check_blank_credentials_by_id(openai, metadata)


def test_an_unknown_adapter_id_is_left_alone() -> None:
    check_blank_credentials_by_id("nope|00000000", {})


# --------------------------------------------------------------------------- #
# Another adapter routed to Vertex AI by its model name
# --------------------------------------------------------------------------- #

ROUTE_REFUSED = "served by Vertex AI"
VERTEX_MODELS = ["vertex_ai/text-embedding-005", "text-embedding-005"]
OPENAI_EMBEDDING = {"api_key": "k"}
BEDROCK_EMBEDDING = {
    "aws_region_name": "us-east-1",
    "aws_access_key_id": "a",
    "aws_secret_access_key": "s",
}


def _embedding_id(provider: str) -> str:
    return next(
        a.get_id()
        for a in (
            entry[Common.METADATA][Common.ADAPTER]
            for entry in Adapterkit().adapters.values()
        )
        if a.get_id().startswith(f"{provider}|")
        and a.get_adapter_type().name == "EMBEDDING"
    )


@pytest.mark.parametrize(
    ("params", "base"),
    [
        pytest.param(OpenAIEmbeddingParameters, OPENAI_EMBEDDING, id="openai"),
        pytest.param(AWSBedrockEmbeddingParameters, BEDROCK_EMBEDDING, id="bedrock"),
    ],
)
@pytest.mark.parametrize("model", VERTEX_MODELS)
@pytest.mark.parametrize("guard_mode", [None, "report"])
def test_another_adapter_routed_to_vertex_without_a_key_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    params: type,
    base: dict[str, str],
    model: str,
    guard_mode: str | None,
) -> None:
    # Without enforce, these adapters keep a Vertex model name unprefixed, so
    # LiteLLM routes the call to Vertex AI with no key.
    if guard_mode is not None:
        monkeypatch.setenv(MODE_ENV, guard_mode)
    validated = params.validate({**base, "model": model})
    with pytest.raises(ValueError, match=ROUTE_REFUSED):
        check_vertex_route(validated)


@pytest.mark.parametrize("model", VERTEX_MODELS)
def test_enforce_prefixes_the_adapter_provider_so_the_route_is_not_vertex(
    monkeypatch: pytest.MonkeyPatch, model: str
) -> None:
    monkeypatch.setenv(MODE_ENV, "enforce")
    check_vertex_route(
        OpenAIEmbeddingParameters.validate({**OPENAI_EMBEDDING, "model": model})
    )


@pytest.mark.parametrize(
    "validated",
    [
        {"model": "vertex_ai/text-embedding-005", "vertex_credentials": SA_KEY},
        {"model": "openai/text-embedding-3-small"},
        {"model": "text-embedding-3-small"},
        {"model": "not-a-model-litellm-knows"},
        {"model": ""},
        {},
    ],
)
def test_a_route_that_is_not_keyless_vertex_passes(validated: dict[str, str]) -> None:
    check_vertex_route(validated)


@pytest.mark.parametrize("blank", ["", "  "])
def test_a_keyless_vertex_beta_route_is_refused(blank: str) -> None:
    with pytest.raises(ValueError, match=ROUTE_REFUSED):
        check_vertex_route({"model": "vertex_ai_beta/x", "vertex_credentials": blank})


def test_the_embedding_refuses_a_route_to_vertex_and_identifies_the_adapter() -> None:
    from unstract.sdk1.embedding import Embedding

    adapter_id = _embedding_id("openai")
    metadata = {**OPENAI_EMBEDDING, "model": "vertex_ai/text-embedding-005"}
    with pytest.raises(SdkError) as exc:
        Embedding(adapter_id=adapter_id, adapter_metadata=metadata)
    assert ROUTE_REFUSED in str(exc.value)
    # The adapter's saved name is added when it is loaded by instance id.
    assert "for OpenAI" in str(exc.value)


def test_the_llm_refusal_identifies_the_adapter() -> None:
    from unstract.sdk1.llm import LLM

    adapter_id = _adapter_id("LLM")
    metadata = {**LLM_METADATA, "json_credentials": ""}
    with pytest.raises(SdkError, match="for vertex_ai"):
        LLM(adapter_id=adapter_id, adapter_metadata=metadata)


def test_the_save_check_refuses_another_adapter_routed_to_vertex() -> None:
    adapter_id = _embedding_id("openai")
    metadata = {**OPENAI_EMBEDDING, "model": "vertex_ai/text-embedding-005"}
    with pytest.raises(ValueError, match=ROUTE_REFUSED):
        check_blank_credentials_by_id(adapter_id, metadata)


def test_the_save_check_passes_another_adapter_with_its_own_model() -> None:
    check_blank_credentials_by_id(
        _embedding_id("openai"),
        {**OPENAI_EMBEDDING, "model": "text-embedding-3-small"},
    )


def test_the_route_message_is_the_one_refused() -> None:
    assert ROUTE_REFUSED in VERTEX_ROUTE_REQUIRES_CREDENTIALS


def test_the_llm_refuses_a_route_to_vertex_from_another_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Every LLM adapter prefixes its own provider today; this pins the check
    # for one whose validate() ever lets a Vertex model through unprefixed.
    from unstract.sdk1.llm import LLM

    openai_llm = next(
        a
        for a in (
            entry[Common.METADATA][Common.ADAPTER]
            for entry in Adapterkit().adapters.values()
        )
        if a.get_id().startswith("openai|") and a.get_adapter_type().name == "LLM"
    )
    monkeypatch.setattr(
        openai_llm,
        "validate",
        staticmethod(lambda metadata: {"model": "vertex_ai/gemini-2.5-flash"}),
    )
    adapter_id = openai_llm.get_id()
    with pytest.raises(SdkError, match=ROUTE_REFUSED):
        LLM(adapter_id=adapter_id, adapter_metadata={"api_key": "k"})


def test_a_known_endpoint_routes_an_unprefixed_model_away_from_vertex() -> None:
    # LiteLLM sends this to nvidia_nim, not Vertex AI, so it is not refused.
    check_vertex_route(
        {
            "model": "gemini-embedding-001",
            "api_base": "https://integrate.api.nvidia.com/v1",
        }
    )


def test_an_unknown_endpoint_still_routes_a_vertex_model_to_vertex() -> None:
    with pytest.raises(ValueError, match=ROUTE_REFUSED):
        check_vertex_route(
            {"model": "gemini-embedding-001", "api_base": "https://proxy.example/v1"}
        )
