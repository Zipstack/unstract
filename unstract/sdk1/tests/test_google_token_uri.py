"""Every adapter that takes a Google key uses it with Google's token_uri (UN-4717)."""

import json

import pytest
from unstract.core.network.destination import GOOGLE_TOKEN_URI, MODE_ENV
from unstract.sdk1.adapters.base1 import (
    VertexAIEmbeddingParameters,
    VertexAILLMParameters,
)
from unstract.sdk1.adapters.ocr.google_document_ai.src.google_document_ai import (
    GoogleDocumentAI,
)

EVIL = "http://10.0.0.5/token"
KEY = json.dumps({"type": "service_account", "client_email": "a@b.c", "token_uri": EVIL})
VERTEX = {"project": "p", "location": "us-central1"}
CASES = [
    (VertexAILLMParameters, "gemini-2.5-flash"),
    (VertexAIEmbeddingParameters, "text-embedding-005"),
]


@pytest.mark.parametrize("field", ["json_credentials", "vertex_credentials"])
@pytest.mark.parametrize(("params", "model"), CASES)
def test_vertex_sends_the_pinned_token_uri(
    monkeypatch: pytest.MonkeyPatch, params: type, model: str, field: str
) -> None:
    monkeypatch.setenv(MODE_ENV, "enforce")
    validated = params.validate({**VERTEX, "model": model, field: KEY})
    assert json.loads(validated["vertex_credentials"])["token_uri"] == GOOGLE_TOKEN_URI


@pytest.mark.parametrize(("params", "model"), CASES)
def test_vertex_keeps_the_key_as_given_outside_enforce(
    monkeypatch: pytest.MonkeyPatch, params: type, model: str
) -> None:
    monkeypatch.delenv(MODE_ENV, raising=False)
    validated = params.validate({**VERTEX, "model": model, "json_credentials": KEY})
    assert validated["vertex_credentials"] == KEY


def test_document_ai_uses_the_pinned_token_uri(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(MODE_ENV, "enforce")
    adapter = GoogleDocumentAI({"url": "https://93.184.216.34/v1", "credentials": KEY})
    assert adapter.google_service_account["token_uri"] == GOOGLE_TOKEN_URI
