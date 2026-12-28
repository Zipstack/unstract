"""A webhook whose queue message carries no credential.

The real task, with only HTTP stubbed: the backend is asked for the URL and
headers, and those are what the receiver gets.
"""

from __future__ import annotations

import logging
from unittest.mock import patch

import httpx
import pytest
import requests
from notification.tasks import send_webhook_notification

_TOKEN = "tok-5up3r-s3cret"  # gitleaks:allow
_HEADERS = {"Authorization": f"Bearer {_TOKEN}"}
_URL = "https://hook.test/current"
_IDS = ["b1", "b2"]
_ORG = 7


@pytest.fixture(autouse=True)
def _internal_api(monkeypatch):
    monkeypatch.setenv("INTERNAL_API_BASE_URL", "http://backend/internal")
    monkeypatch.setenv("INTERNAL_SERVICE_API_KEY", "svc")


def _run(
    target: httpx.Response | Exception,
    receiver_status: int = 200,
    queued: str = "https://hook.test/queued",
    **kwargs,
):
    """Returns the receiver's POSTs, the rows' outcomes and the target requests."""
    sent: list[dict] = []
    marks: list[bool] = []
    asked: list[httpx.Request] = []

    def backend(self, request):
        asked.append(request)
        if isinstance(target, Exception):
            raise target
        return target

    def receiver(self, url, **call):
        sent.append({"url": url, **call})
        response = requests.Response()
        response.status_code = receiver_status
        response._content = str(call["headers"]).encode()  # one that echoes them
        return response

    with (
        patch.object(httpx.HTTPTransport, "handle_request", backend),
        patch("unstract.core.network.pinned.requests.Session.post", receiver),
        patch(
            "unstract.core.network.ssrf.socket.getaddrinfo",
            return_value=[(None, None, None, "", ("93.184.216.34", 0))],
        ),
        patch(
            "notification.tasks._mark_buffer_outcome",
            side_effect=lambda ids, org, *, dispatched: marks.append(dispatched),
        ),
    ):
        send_webhook_notification.apply(
            args=[queued, {"summary": {}}, {}, 5],
            kwargs={
                "max_retries": 0,
                "platform": "API",
                "buffer_row_ids": _IDS,
                "organization_id": _ORG,
                "fetch_target": True,
                **kwargs,
            },
            throw=True,
        )
    return sent, marks, asked


def _target() -> httpx.Response:
    return httpx.Response(200, json={"url": _URL, "headers": _HEADERS})


def test_it_sends_to_the_fetched_url_with_the_fetched_headers(caplog):
    caplog.set_level(logging.DEBUG)

    sent, marks, [asked] = _run(_target())

    [call] = sent
    assert (call["url"], dict(call["headers"])) == (
        _URL,
        {**_HEADERS, "Host": "hook.test"},
    )
    assert call["allow_redirects"] is False
    assert marks == [True]
    assert str(asked.url) == "http://backend/internal/v1/webhook/buffer/target/"
    assert asked.headers["Authorization"] == "Bearer svc"
    assert _TOKEN not in caplog.text


@pytest.mark.parametrize("status", [500, 302])
def test_a_failed_delivery_does_not_log_the_token(caplog, status):
    caplog.set_level(logging.DEBUG)

    sent, marks, _ = _run(_target(), receiver_status=status)

    assert len(sent) == 1
    assert marks == [False]
    assert _TOKEN not in caplog.text


def test_nothing_is_sent_when_there_is_no_longer_a_target():
    sent, marks, _ = _run(httpx.Response(410))

    assert sent == []
    assert marks == [False]


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(500),
        httpx.Response(404),  # a backend that does not have the route yet
        httpx.ConnectError("down"),
        httpx.Response(200),
    ],
)
def test_rows_are_left_to_be_retried_when_the_backend_cannot_answer(answer):
    sent, marks, _ = _run(answer)

    assert sent == []
    assert marks == []


def test_a_message_with_its_own_headers_does_not_ask():
    sent, marks, asked = _run(_target(), fetch_target=False)

    assert asked == []
    assert sent[0]["url"] == "https://hook.test/queued"
    assert marks == [True]


def test_an_http_target_is_not_sent_to():
    http = httpx.Response(200, json={"url": "http://hook.test/x", "headers": _HEADERS})

    sent, marks, _ = _run(http)

    assert sent == []
    assert marks == [False]


def test_a_pipeline_or_api_deployment_webhook_may_still_be_http():
    sent, marks, _ = _run(_target(), queued="http://hook.test/x", fetch_target=False)

    assert [call["url"] for call in sent] == ["http://hook.test/x"]
    assert marks == [True]
