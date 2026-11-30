"""The dynamic-variable fetch must refuse internal destinations (UN-4710).

A prompt variable such as ``{{https://host/path [field]}}`` makes the executor
POST to that URL and put the response into the prompt. Any project member can
edit the prompt, so without a guard they could reach internal services from
the worker (GHSA-59fg-9fqj-wjqx).

Both directions are covered: a guard that refused every URL would silently
break dynamic variables for everyone, and only the allow-path cases notice.
"""

from unittest.mock import MagicMock, patch

import pytest
from executor.executors.exceptions import LegacyExecutorError
from executor.executors.variable_replacement import VariableReplacementHelper

BLOCKED_URLS = [
    "http://169.254.169.254/latest/meta-data/",  # cloud metadata
    "http://127.0.0.1:8000/internal/",
    "http://10.0.0.5/",
    "http://localhost:5002/v1/api/container/run",
    "http://api.localhost/",
    r"http://127.0.0.1:6666\@1.1.1.1",  # parsers disagree on the host
    "ftp://example.com/file",  # only http(s)
    "http://internal.example.com/",  # resolves to a private address
]

# Stub DNS so the cases do not depend on the network.
_FAKE_DNS = {
    "api.example.com": "93.184.216.34",
    "internal.example.com": "10.1.2.3",
}


@pytest.fixture(autouse=True)
def stub_dns(monkeypatch):
    def fake_getaddrinfo(host, *_args, **_kwargs):
        if host not in _FAKE_DNS:
            raise OSError(f"unresolvable in test: {host}")
        return [(None, None, None, "", (_FAKE_DNS[host], 0))]

    monkeypatch.setattr("unstract.core.network.ssrf.socket.getaddrinfo", fake_getaddrinfo)


def _ok_response(body="ok"):
    resp = MagicMock()
    resp.is_redirect = False
    resp.headers = {"content-type": "text/plain"}
    resp.text = body
    return resp


@pytest.mark.parametrize("url", BLOCKED_URLS)
def test_refuses_internal_url_without_calling_out(url):
    with patch("executor.executors.variable_replacement.pyrequests.post") as post:
        with pytest.raises(LegacyExecutorError, match="not allowed") as exc:
            VariableReplacementHelper.fetch_dynamic_variable_value(
                url=url, data="payload"
            )
    post.assert_not_called()
    assert exc.value.code == 400


def test_refusal_message_does_not_echo_the_address():
    with patch("executor.executors.variable_replacement.pyrequests.post"):
        with pytest.raises(LegacyExecutorError) as exc:
            VariableReplacementHelper.fetch_dynamic_variable_value(
                url="http://internal.example.com/secret", data="payload"
            )
    assert "10.1.2.3" not in exc.value.message
    assert "internal.example.com" not in exc.value.message


@pytest.mark.parametrize(
    "url", ["https://api.example.com/lookup", "http://api.example.com/lookup"]
)
def test_public_url_is_still_called_without_redirects(url):
    """Without this, a guard that refuses everything keeps the suite green."""
    with patch("executor.executors.variable_replacement.pyrequests.post") as post:
        post.return_value = _ok_response("value")
        result = VariableReplacementHelper.fetch_dynamic_variable_value(
            url=url, data="payload"
        )
    assert result == "value"
    post.assert_called_once()
    assert post.call_args.kwargs["allow_redirects"] is False


def test_redirect_response_is_an_error_not_substituted():
    """A public URL that redirects must not get its redirect page used."""
    with patch("executor.executors.variable_replacement.pyrequests.post") as post:
        resp = _ok_response("<html>Moved</html>")
        resp.is_redirect = True
        post.return_value = resp
        with pytest.raises(LegacyExecutorError, match="redirect"):
            VariableReplacementHelper.fetch_dynamic_variable_value(
                url="https://api.example.com/lookup", data="payload"
            )


def test_replace_dynamic_variable_refuses_before_posting():
    """The guard holds through the entry point the prompt pipeline uses."""
    variable = "http://169.254.169.254/latest[field1]"
    with patch("executor.executors.variable_replacement.pyrequests.post") as post:
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            VariableReplacementHelper.replace_dynamic_variable(
                prompt="data: {{" + variable + "}}",
                variable=variable,
                structured_output={"field1": "input_data"},
            )
    post.assert_not_called()
