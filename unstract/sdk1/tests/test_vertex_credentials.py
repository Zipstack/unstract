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
    VertexAIEmbeddingParameters,
    VertexAILLMParameters,
)
from unstract.sdk1.adapters.blank_credentials import (
    check_blank_credentials_by_id,
    has_blank_credentials_check,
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

    with pytest.raises(SdkError, match=REFUSED):
        LLM(
            adapter_id=_adapter_id("LLM"),
            adapter_metadata={**LLM_METADATA, "json_credentials": blank},
        )


@pytest.mark.parametrize("blank", BLANK)
def test_the_embedding_refuses_blank_credentials(blank: str) -> None:
    from unstract.sdk1.embedding import Embedding

    with pytest.raises(SdkError, match=REFUSED):
        Embedding(
            adapter_id=_adapter_id("EMBEDDING"),
            adapter_metadata={**EMBEDDING_METADATA, "json_credentials": blank},
        )


@pytest.mark.parametrize(
    ("adapter_type", "base"),
    [("LLM", LLM_METADATA), ("EMBEDDING", EMBEDDING_METADATA)],
)
@pytest.mark.parametrize("blank", BLANK)
def test_the_save_check_refuses_blank_credentials(
    adapter_type: str, base: dict[str, str], blank: str
) -> None:
    with pytest.raises(ValueError, match=REFUSED):
        check_blank_credentials_by_id(
            _adapter_id(adapter_type), {**base, "json_credentials": blank}
        )


@pytest.mark.parametrize("metadata", [5, "abc", ["json_credentials"], None])
def test_the_save_check_refuses_settings_that_are_not_an_object(metadata: object) -> None:
    with pytest.raises(ValueError, match="must be a JSON object"):
        check_blank_credentials_by_id(_adapter_id("LLM"), metadata)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("credentials", "refused"), [(SA_KEY, False), ("", True), ("  ", True)]
)
def test_the_save_check_does_not_trip_on_other_malformed_fields(
    credentials: str, refused: bool
) -> None:
    # A non-string location made the field mapping raise AttributeError (a 500
    # on save); the check reads only the key.
    metadata = {**LLM_METADATA, "location": 5, "json_credentials": credentials}
    if refused:
        with pytest.raises(ValueError, match=REFUSED):
            check_blank_credentials_by_id(_adapter_id("LLM"), metadata)
    else:
        check_blank_credentials_by_id(_adapter_id("LLM"), metadata)


@pytest.mark.parametrize(
    ("metadata", "refused"),
    [
        # vertex_credentials wins over json_credentials, as in validate().
        ({"vertex_credentials": SA_KEY, "json_credentials": ""}, False),
        ({"vertex_credentials": "", "json_credentials": SA_KEY}, False),
        ({"vertex_credentials": "  ", "json_credentials": SA_KEY}, True),
    ],
)
def test_the_save_check_reads_the_key_validate_passes_on(
    metadata: dict[str, str], refused: bool
) -> None:
    full = {**LLM_METADATA, **metadata}
    if refused:
        with pytest.raises(ValueError, match=REFUSED):
            check_blank_credentials_by_id(_adapter_id("LLM"), full)
        with pytest.raises(ValueError, match=REFUSED):
            VertexAILLMParameters.validate(full)
    else:
        check_blank_credentials_by_id(_adapter_id("LLM"), full)
        VertexAILLMParameters.validate(full)


@pytest.mark.parametrize(
    "credentials", [{"type": "service_account"}, ["k"], 5, {}, [], 0]
)
def test_a_key_that_is_not_text_is_told_so(credentials: object) -> None:
    with pytest.raises(ValueError, match="as text"):
        check_blank_credentials_by_id(
            _adapter_id("LLM"), {**LLM_METADATA, "json_credentials": credentials}
        )


def test_a_null_key_is_told_it_is_required() -> None:
    with pytest.raises(ValueError, match=REFUSED):
        check_blank_credentials_by_id(
            _adapter_id("LLM"), {**LLM_METADATA, "json_credentials": None}
        )


def test_only_vertex_adapters_have_the_check() -> None:
    assert has_blank_credentials_check(_adapter_id("LLM"))
    assert has_blank_credentials_check(_adapter_id("EMBEDDING"))
    openai = next(i for i in Adapterkit().adapters if i.startswith("openai|"))
    assert not has_blank_credentials_check(openai)
    assert not has_blank_credentials_check("nope|00000000")


def test_the_save_check_passes_a_service_account_key() -> None:
    check_blank_credentials_by_id(
        _adapter_id("LLM"), {**LLM_METADATA, "json_credentials": SA_KEY}
    )


def test_other_adapters_have_no_save_check() -> None:
    openai = next(i for i in Adapterkit().adapters if i.startswith("openai|"))
    check_blank_credentials_by_id(openai, {"model": "gpt-4o", "api_key": ""})


def test_an_unknown_adapter_id_is_left_alone() -> None:
    check_blank_credentials_by_id("nope|00000000", {})
