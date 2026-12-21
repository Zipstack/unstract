"""litellm behaviour on OpenAI-style endpoints that sdk1 depends on.

Runs the real litellm and OpenAI client over a mock HTTP transport, so a
litellm upgrade that changes either behaviour fails here.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING
from unittest.mock import patch

import httpx
import litellm
import openai
import pytest
from unstract.sdk1.utils.retry_utils import (
    call_with_retry,
    collect_with_retry,
    is_retryable_litellm_error,
)

if TYPE_CHECKING:
    from collections.abc import Callable


def _complete(handler: Callable[[httpx.Request], httpx.Response], **kwargs: object):  # noqa: ANN202
    client = openai.OpenAI(
        api_key="test",
        base_url="http://openai.test/v1",
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    return litellm.completion(
        model="openai/test-model",
        messages=[{"role": "user", "content": "hi"}],
        client=client,
        max_retries=0,
        num_retries=0,
        **kwargs,
    )


def _rate_limited(retry_after: str) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _: httpx.Response(
        429,
        headers={"retry-after": retry_after},
        json={"error": {"message": "slow down", "type": "rate_limit"}},
    )


def _sleeps_for(retry_after: str) -> list[float]:
    with (
        patch("unstract.sdk1.utils.retry_utils.time.sleep") as sleep,
        pytest.raises(litellm.RateLimitError),
    ):
        call_with_retry(
            lambda: _complete(_rate_limited(retry_after)),
            max_retries=2,
            retry_predicate=is_retryable_litellm_error,
        )
    return [call.args[0] for call in sleep.call_args_list]


@pytest.mark.parametrize("retry_after", ["7", "60"])
def test_retry_after_within_the_limit_is_honoured_on_every_retry(
    retry_after: str,
) -> None:
    assert _sleeps_for(retry_after) == [float(retry_after)] * 2


@pytest.mark.parametrize("retry_after", ["61", "86400", "inf", "nan"])
def test_retry_after_beyond_the_limit_falls_back_to_backoff(
    retry_after: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        first, second = _sleeps_for(retry_after)
    assert 1.0 <= first <= 1.25
    assert 2.0 <= second <= 2.5
    if retry_after != "nan":
        assert f"the provider asked for {float(retry_after):.0f}s" in caplog.text


def _sse(finish_reason: str | None) -> Callable[[httpx.Request], httpx.Response]:
    base = {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "m"}
    choices: list[dict[str, object]] = [
        {"index": 0, "delta": {"content": "hello"}, "finish_reason": None}
    ]
    if finish_reason:
        choices.append({"index": 0, "delta": {}, "finish_reason": finish_reason})
    body = "".join(
        f"data: {json.dumps({**base, 'choices': [choice]})}\n\n" for choice in choices
    )
    return lambda _: httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        text=body + "data: [DONE]\n\n",
    )


def _stream_text(finish_reason: str | None) -> str:
    chunks = collect_with_retry(
        lambda: _complete(_sse(finish_reason), stream=True),
        max_retries=0,
        retry_predicate=is_retryable_litellm_error,
        is_content=lambda chunk: bool(chunk.choices[0].delta.content),
    )
    return "".join(chunk.choices[0].delta.content or "" for chunk in chunks)


def test_finished_stream_returns_its_text() -> None:
    assert _stream_text("stop") == "hello"


def test_stream_without_a_finish_reason_is_an_error() -> None:
    """A reply that was cut off must not pass as a complete one."""
    with pytest.raises(litellm.exceptions.MidStreamFallbackError, match="finish_reason"):
        _stream_text(None)
