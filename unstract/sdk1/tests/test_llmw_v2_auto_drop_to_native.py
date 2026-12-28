"""`auto_drop_to_native` reaching the LLMWhisperer service.

The option is a query flag of `/whisper` (LLMWhisperer `controller_v2.py`,
undocumented, `x-internal` in its spec): for a PDF, a page whose own text layer
can be trusted is read from that layer, as mode `native_text` reads it, instead
of being OCR'd; every other page is OCR'd as requested. A service that predates
it ignores it like any unknown argument. It changes no response shape, so the
adapter only has to send it when a caller asks.
"""

import inspect
from io import BytesIO
from typing import cast
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from _pytest.monkeypatch import MonkeyPatch
from unstract.llmwhisperer.client_v2 import LLMWhispererClientV2
from unstract.sdk1.adapters.x2text.llm_whisperer_v2.src.dto import (
    WhispererRequestParams,
)
from unstract.sdk1.adapters.x2text.llm_whisperer_v2.src.helper import (
    LLMWhispererHelper,
)
from unstract.sdk1.adapters.x2text.llm_whisperer_v2.src.llm_whisperer_v2 import (
    LLMWhispererV2,
)
from unstract.sdk1.adapters.x2text.no_op.src.no_op_x2text import NoOpX2Text

_BASE_CONFIG = {"url": "https://svc.example.com", "unstract_key": "key"}


def _stub(monkeypatch: MonkeyPatch) -> list[WhispererRequestParams]:
    """Answer every request; return the request params the adapter built."""
    seen: list[WhispererRequestParams] = []

    def send(**kwargs: object) -> dict:
        seen.append(cast(WhispererRequestParams, kwargs["extra_params"]))
        return {"whisper_hash": "wh1"}

    monkeypatch.setattr(LLMWhispererHelper, "send_whisper_request", send)
    monkeypatch.setattr(
        LLMWhispererHelper, "extract_text_from_response", lambda *_a, **_k: "text"
    )
    return seen


@pytest.mark.parametrize("asked", [True, False])
def test_the_caller_s_choice_reaches_the_request(
    monkeypatch: MonkeyPatch, asked: bool
) -> None:
    seen = _stub(monkeypatch)

    LLMWhispererV2(dict(_BASE_CONFIG)).process("in.pdf", auto_drop_to_native=asked)

    assert seen[0].auto_drop_to_native is asked


def test_it_is_off_unless_asked(monkeypatch: MonkeyPatch) -> None:
    seen = _stub(monkeypatch)

    LLMWhispererV2(dict(_BASE_CONFIG)).process("in.pdf")

    assert seen[0].auto_drop_to_native is False


def test_it_needs_no_highlighting(monkeypatch: MonkeyPatch) -> None:
    """Unlike word boxes it changes no line numbering, so it stands alone."""
    seen = _stub(monkeypatch)

    LLMWhispererV2(dict(_BASE_CONFIG)).process(
        "in.pdf", enable_highlight=False, auto_drop_to_native=True
    )

    assert seen[0].auto_drop_to_native is True


@pytest.mark.parametrize("asked", [True, False])
def test_the_option_reaches_the_client_only_when_requested(
    monkeypatch: MonkeyPatch, asked: bool
) -> None:
    calls: list[dict[str, object]] = []

    def whisper(_self: LLMWhispererClientV2, **kwargs: object) -> dict:
        calls.append(kwargs)
        return {"status_code": 200, "whisper_hash": "wh1", "extraction": {}}

    monkeypatch.setattr(LLMWhispererClientV2, "whisper", whisper)
    params = LLMWhispererHelper.get_whisperer_params(
        config=dict(_BASE_CONFIG),
        extra_params=WhispererRequestParams(auto_drop_to_native=asked),
    )

    LLMWhispererHelper.make_request(
        config=dict(_BASE_CONFIG), params=params, data=BytesIO(b"%PDF")
    )

    if asked:
        assert calls[0]["auto_drop_to_native"] is True
    else:
        assert "auto_drop_to_native" not in calls[0]


def test_the_installed_client_accepts_the_option() -> None:
    """The adapter hands the option to the client by keyword.

    A client that predates it raises TypeError, which is no AdapterError and
    escapes every handler above the adapter. The `llmwhisperer-client` pin in
    pyproject.toml must name the release that adds it.
    """
    assert (
        "auto_drop_to_native"
        in inspect.signature(LLMWhispererClientV2.whisper).parameters
    ), "llmwhisperer-client predates auto_drop_to_native: raise its pin"


@pytest.mark.parametrize("asked", [True, False])
def test_the_option_reaches_the_service_only_when_requested(
    monkeypatch: MonkeyPatch, asked: bool
) -> None:
    """Through the real client, only the transport stubbed."""
    sent: list[httpx.Request] = []

    def send(
        _self: LLMWhispererClientV2,
        request: httpx.Request,
        *,
        timeout: float,
        stream: bool = False,
    ) -> httpx.Response:
        sent.append(request)
        body = {"extraction": {}, "whisper_hash": "wh1"}
        return httpx.Response(200, json=body, request=request)

    monkeypatch.setattr(LLMWhispererClientV2, "_send", send)
    params = LLMWhispererHelper.get_whisperer_params(
        config=dict(_BASE_CONFIG),
        extra_params=WhispererRequestParams(auto_drop_to_native=asked),
    )
    LLMWhispererHelper.make_request(
        config=dict(_BASE_CONFIG), params=params, data=BytesIO(b"%PDF")
    )
    query = parse_qs(urlparse(str(sent[0].url)).query)

    if asked:
        assert query["auto_drop_to_native"] == ["True"]
    else:
        assert "auto_drop_to_native" not in query


def test_other_extractors_ignore_the_option() -> None:
    result = NoOpX2Text({"wait_time": 0}).process("in.pdf", auto_drop_to_native=True)

    assert result.extracted_text
