"""Word boxes reaching `TextExtractionMetadata`.

**Where the shapes come from.** They are read out of the LLMWhisperer service's
source (its word-boxes change), not guessed:

* `include_word_boxes` -- a query option of `/whisper`. The service answers 400
  when it comes without `add_line_nos`, and a service that predates it ignores
  it like any unknown argument (`controller_v2.py`), so its retrieve response
  simply has no `word_metadata`.
* `word_metadata` -- `backend/tasks_v2.py`'s `assemble_document`, which keeps
  one list per kept `line_metadata` row (the same placeholder rows are dropped
  from both) and puts it on the assembled document only when the request asked
  for it. Each word is `{"text", "confidence", "box"}`, the box being
  `[left, top, width, height]` in fractions of the page as printed.
  `/whisper-retrieve` returns that document whole, so it arrives at the adapter
  as a plain top-level key, beside `confidence_metadata`.
* `line_metadata` -- the adapter's `/highlights` call, keyed from "0". Row i
  there and entry i of `word_metadata` describe the same line, which is text
  line i + 1.
"""

import inspect
from io import BytesIO
from typing import cast
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from _pytest.monkeypatch import MonkeyPatch
from unstract.llmwhisperer.client_v2 import LLMWhispererClientV2
from unstract.sdk1.adapters.exceptions import ExtractorError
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

_WORD_METADATA = [
    [],
    [
        {"text": "Invoice", "confidence": 0.98, "box": [0.1, 0.05, 0.08, 0.012]},
        {"text": "Total", "confidence": 0.91, "box": [0.6, 0.05, 0.05, 0.012]},
    ],
    [{"text": "1,240.00", "confidence": 0.74, "box": [0.6, 0.08, 0.07, 0.012]}],
]

_LINE_METADATA = {
    str(i): {"raw": [0, 155 + 60 * i, 51, 3168], "page": 0, "page_height": 3168}
    for i in range(3)
}

_REJECTION = "Word boxes need highlighting: enable highlight to include word boxes."


def _adapter() -> LLMWhispererV2:
    return LLMWhispererV2(dict(_BASE_CONFIG))


def _stub(monkeypatch: MonkeyPatch, response: dict) -> list[WhispererRequestParams]:
    """Answer every request with `response`; return the request params seen."""
    seen: list[WhispererRequestParams] = []

    def send(**kwargs: object) -> dict:
        seen.append(cast(WhispererRequestParams, kwargs["extra_params"]))
        return response

    monkeypatch.setattr(LLMWhispererHelper, "send_whisper_request", send)
    monkeypatch.setattr(
        LLMWhispererHelper, "extract_text_from_response", lambda *_a, **_k: "text"
    )
    return seen


def _response(**extra: object) -> dict:
    return {"whisper_hash": "wh1", "line_metadata": _LINE_METADATA, **extra}


def test_requested_word_boxes_reach_the_request(monkeypatch: MonkeyPatch) -> None:
    seen = _stub(monkeypatch, _response(word_metadata=_WORD_METADATA))

    _adapter().process("in.pdf", enable_highlight=True, include_word_boxes=True)

    assert seen[0].include_word_boxes is True


def test_requested_word_boxes_come_back_aligned_with_the_lines(
    monkeypatch: MonkeyPatch,
) -> None:
    _stub(monkeypatch, _response(word_metadata=_WORD_METADATA))

    meta = (
        _adapter()
        .process("in.pdf", enable_highlight=True, include_word_boxes=True)
        .extraction_metadata
    )

    assert meta.word_metadata == _WORD_METADATA
    assert len(meta.word_metadata) == len(meta.line_metadata)


def test_word_metadata_is_dropped_when_not_requested(monkeypatch: MonkeyPatch) -> None:
    seen = _stub(monkeypatch, _response(word_metadata=_WORD_METADATA))

    meta = _adapter().process("in.pdf", enable_highlight=True).extraction_metadata

    assert meta.word_metadata is None
    assert seen[0].include_word_boxes is False


def test_a_service_without_word_boxes_gives_none(monkeypatch: MonkeyPatch) -> None:
    _stub(monkeypatch, _response())

    meta = (
        _adapter()
        .process("in.pdf", enable_highlight=True, include_word_boxes=True)
        .extraction_metadata
    )

    assert meta.word_metadata is None


def test_word_boxes_without_highlight_are_rejected(monkeypatch: MonkeyPatch) -> None:
    seen = _stub(monkeypatch, _response(word_metadata=_WORD_METADATA))

    with pytest.raises(ExtractorError) as raised:
        _adapter().process("in.pdf", include_word_boxes=True)

    assert raised.value.status_code == 400
    assert str(raised.value.message) == _REJECTION
    assert seen == []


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
        extra_params=WhispererRequestParams(
            enable_highlight=True, include_word_boxes=asked
        ),
    )

    LLMWhispererHelper.make_request(
        config=dict(_BASE_CONFIG), params=params, data=BytesIO(b"%PDF")
    )

    if asked:
        assert calls[0]["include_word_boxes"] is True
    else:
        assert "include_word_boxes" not in calls[0]


def test_the_installed_client_accepts_the_option() -> None:
    """The adapter hands the option to the client by keyword.

    A client that predates it raises TypeError, which is no AdapterError and
    escapes every handler above the adapter. The `llmwhisperer-client` pin in
    pyproject.toml must name the release that adds it.
    """
    assert (
        "include_word_boxes" in inspect.signature(LLMWhispererClientV2.whisper).parameters
    ), "llmwhisperer-client predates include_word_boxes: raise its pin"


def _query_sent(monkeypatch: MonkeyPatch, asked: bool) -> dict[str, list[str]]:
    """Run the adapter's request through the real client; return its query."""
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
        extra_params=WhispererRequestParams(
            enable_highlight=True, include_word_boxes=asked
        ),
    )
    LLMWhispererHelper.make_request(
        config=dict(_BASE_CONFIG), params=params, data=BytesIO(b"%PDF")
    )
    return parse_qs(urlparse(str(sent[0].url)).query)


@pytest.mark.parametrize("asked", [True, False])
def test_the_option_reaches_the_service_only_when_requested(
    monkeypatch: MonkeyPatch, asked: bool
) -> None:
    query = _query_sent(monkeypatch, asked)

    if asked:
        assert query["include_word_boxes"] == ["True"]
    else:
        assert "include_word_boxes" not in query
    assert query["add_line_nos"] == ["True"]


def test_other_extractors_ignore_the_option() -> None:
    result = NoOpX2Text({"wait_time": 0}).process("in.pdf", include_word_boxes=True)

    assert result.extracted_text
