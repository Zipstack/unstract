"""Sending to a webhook configured on the API key, over a real connection.

A local receiver records what arrives, so these assert on the request itself
rather than on the arguments of a mock.
"""

import http.server
import logging
import threading
from unittest.mock import MagicMock, patch

import pytest
from ide_callback import agent_kv_tasks as akt

TOKEN = "tok-5up3r-s3cret"  # gitleaks:allow
AUTH = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}


class _Receiver(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        self.server.received.append((self.path, dict(self.headers), body))
        status = self.server.answer
        self.send_response(status)
        if 300 <= status < 400:
            self.send_header("Location", f"{self.server.url}/elsewhere")
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def receiver(monkeypatch):
    # The documented test waiver: the receiver is http on a private address.
    monkeypatch.setenv("AGENT_KV_WEBHOOK_INSECURE_ALLOW_HTTP_PRIVATE", "true")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Receiver)
    server.received = []
    server.answer = 200
    server.url = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def api(receiver):
    client = MagicMock()
    client.agent_kv_webhook_target.return_value = {
        "webhook_url": f"{receiver.url}/hook",
        "headers": AUTH,
    }
    with patch.object(akt, "_get_api_client", return_value=client):
        yield client


def _message(receiver, **overrides):
    return {
        "callback_kwargs": {
            "job_id": "job-1",
            "org_id": "org-1",
            "webhook_url": f"{receiver.url}/hook",
            "webhook_source": "key",
            "status": "completed",
            **overrides,
        }
    }


@pytest.mark.parametrize("task", [akt.agent_kv_finalized, akt.agent_kv_cancelled])
def test_the_saved_authorization_reaches_the_receiver(receiver, api, task):
    task.apply(kwargs=_message(receiver), throw=True)

    [(path, headers, body)] = receiver.received
    assert path == "/hook"
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    assert headers["Content-Type"] == "application/json"
    assert body == '{"job_id": "job-1", "status": "completed"}'
    api.agent_kv_webhook_target.assert_called_once_with("job-1", "org-1")


def test_a_request_url_is_sent_without_authorization(receiver, api):
    akt.agent_kv_finalized.apply(
        kwargs=_message(receiver, webhook_source="request"), throw=True
    )

    [(_, headers, _)] = receiver.received
    assert "Authorization" not in headers
    api.agent_kv_webhook_target.assert_not_called()


def test_the_url_saved_now_is_used_not_the_queued_one(receiver, api):
    """Headers and URL must come from the same saved setting."""
    akt.agent_kv_finalized.apply(
        kwargs=_message(receiver, webhook_url=f"{receiver.url}/old"), throw=True
    )

    assert [path for path, *_ in receiver.received] == ["/hook"]


def test_a_redirect_is_not_followed(receiver, api):
    receiver.answer = 307

    akt.agent_kv_finalized.apply(kwargs=_message(receiver))

    assert {path for path, *_ in receiver.received} == {"/hook"}


def test_a_setting_cleared_since_sends_nothing_and_does_not_retry(receiver, api):
    api.agent_kv_webhook_target.return_value = {"webhook_url": "", "headers": {}}

    akt.agent_kv_finalized.apply(kwargs=_message(receiver), throw=True)

    assert receiver.received == []
    api.agent_kv_webhook_target.assert_called_once()


def test_a_failed_lookup_is_retried(receiver, api):
    api.agent_kv_webhook_target.side_effect = RuntimeError("backend down")

    with pytest.raises(Exception, match="backend down"):
        akt.agent_kv_finalized.apply(kwargs=_message(receiver), throw=True)

    assert receiver.received == []


class TestSentFromTheFinalizeResponse:
    """The two notifications the callback worker sends itself."""

    @pytest.mark.parametrize(
        "response",
        [
            {"finalized": True, "webhook_enqueued": False, "status": "completed"},
            {"finalized": False, "result_attached": True, "status": "cancelled"},
        ],
        ids=["backend_could_not_queue", "result_available"],
    )
    def test_both_carry_the_authorization(self, receiver, api, response):
        akt._maybe_webhook(
            {
                **response,
                "webhook_url": f"{receiver.url}/hook",
                "webhook_source": "key",
                "webhook_job_id": "parent-1",
            },
            "job-1",
            "org-1",
        )

        [(_, headers, body)] = receiver.received
        assert headers["Authorization"] == f"Bearer {TOKEN}"
        assert '"job_id": "parent-1"' in body
        api.agent_kv_webhook_target.assert_called_once_with("parent-1", "org-1")

    def test_a_failed_lookup_does_not_fail_the_callback(self, receiver, api, caplog):
        api.agent_kv_webhook_target.side_effect = RuntimeError("backend down")

        akt._maybe_webhook(
            {
                "finalized": True,
                "webhook_url": f"{receiver.url}/hook",
                "webhook_source": "key",
                "status": "completed",
            },
            "job-1",
            "org-1",
        )

        assert receiver.received == []
        assert "not delivered for job job-1" in caplog.text


class TestTheCredentialIsNeverLogged:
    @pytest.mark.parametrize("answer", [200, 307, 401, 500])
    def test_whatever_the_receiver_answers(self, receiver, api, caplog, answer):
        caplog.set_level(logging.DEBUG)
        receiver.answer = answer

        akt.agent_kv_finalized.apply(kwargs=_message(receiver))

        assert receiver.received
        assert TOKEN not in caplog.text

    def test_when_the_http_client_quotes_it_in_an_exception(self, receiver, api, caplog):
        """`requests` puts a header value it rejects into the message."""
        caplog.set_level(logging.DEBUG)
        api.agent_kv_webhook_target.return_value = {
            "webhook_url": f"{receiver.url}/hook",
            "headers": {"Authorization": f"Bearer {TOKEN}\n"},
        }

        akt.agent_kv_finalized.apply(kwargs=_message(receiver))

        assert receiver.received == []
        assert "webhook delivery failed" in caplog.text
        assert TOKEN not in caplog.text

    def test_when_the_receiver_cannot_be_reached(self, receiver, api, caplog):
        caplog.set_level(logging.DEBUG)
        api.agent_kv_webhook_target.return_value = {
            "webhook_url": "http://127.0.0.1:9/hook",
            "headers": AUTH,
        }

        akt.agent_kv_finalized.apply(kwargs=_message(receiver))

        assert "webhook delivery failed" in caplog.text
        assert TOKEN not in caplog.text
