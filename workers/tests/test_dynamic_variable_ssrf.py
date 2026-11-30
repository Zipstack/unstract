"""The dynamic-variable fetch must refuse internal destinations (UN-4710).

A prompt variable such as ``{{https://host/path [field]}}`` makes the executor
POST to that URL and put the response into the prompt. Any project member can
edit the prompt, so without a guard they could reach internal services from
the worker.

Both directions are covered: a guard that refused every URL would silently
break dynamic variables for everyone, and only the allow-path cases notice.
"""

from unittest.mock import patch

import pytest
import requests
from executor.executors.exceptions import LegacyExecutorError
from executor.executors.variable_replacement import (
    ALLOW_PRIVATE_ENV,
    ALLOWED_HOSTS_ENV,
    VariableReplacementHelper,
)

BLOCKED_URLS = [
    "http://169.254.169.254/latest/meta-data/",  # cloud metadata
    "http://127.0.0.1:8000/internal/",
    "http://10.0.0.5/",
    "http://localhost:5002/v1/api/container/run",
    "http://api.localhost/",
    r"http://127.0.0.1:6666\@1.1.1.1",  # userinfo smuggling: credentials-in-url
    "ftp://example.com/file",  # only http(s)
    "http://internal.example.com/",  # resolves to a private address
]

# Stub DNS so the cases do not depend on the network.
_FAKE_DNS = {
    "api.example.com": "93.184.216.34",
    "internal.example.com": "10.1.2.3",
    "internal.example.com.evil.example": "10.9.9.9",
}

_POST = "executor.executors.variable_replacement.pyrequests.post"


@pytest.fixture(autouse=True)
def stub_dns(monkeypatch):
    def fake_getaddrinfo(host, *_args, **_kwargs):
        if host not in _FAKE_DNS:
            raise OSError(f"unresolvable in test: {host}")
        return [(None, None, None, "", (_FAKE_DNS[host], 0))]

    monkeypatch.setattr("unstract.core.network.ssrf.socket.getaddrinfo", fake_getaddrinfo)
    monkeypatch.delenv(ALLOW_PRIVATE_ENV, raising=False)
    monkeypatch.delenv(ALLOWED_HOSTS_ENV, raising=False)


def _response(status=200, body="ok", headers=None):
    """A real requests Response, so status handling is the library's own."""
    resp = requests.models.Response()
    resp.status_code = status
    resp._content = body.encode()
    resp.headers.update({"content-type": "text/plain", **(headers or {})})
    return resp


def _fetch(url):
    return VariableReplacementHelper.fetch_dynamic_variable_value(url=url, data="payload")


@pytest.mark.parametrize("url", BLOCKED_URLS)
def test_refuses_internal_url_without_calling_out(url):
    with patch(_POST) as post:
        with pytest.raises(LegacyExecutorError, match="not allowed") as exc:
            _fetch(url)
    post.assert_not_called()
    assert exc.value.code == 400


def test_refusal_message_does_not_echo_the_address():
    with patch(_POST) as post:
        with pytest.raises(LegacyExecutorError, match="not allowed") as exc:
            _fetch("http://internal.example.com/secret")
    post.assert_not_called()
    assert "10.1.2.3" not in exc.value.message
    assert "internal.example.com" not in exc.value.message


def test_unresolvable_host_is_reported_as_such_not_as_a_policy_refusal():
    """A resolver outage or a typo must not tell the user the URL is internal."""
    with patch(_POST) as post:
        with pytest.raises(LegacyExecutorError, match="could not be resolved") as exc:
            _fetch("https://typo.example.org/lookup")
    post.assert_not_called()
    assert exc.value.code == 502
    assert "not allowed" not in exc.value.message


@pytest.mark.parametrize(
    "url", ["https://api.example.com/lookup", "http://api.example.com/lookup"]
)
def test_public_url_is_still_called_without_redirects(url):
    """Without this, a guard that refuses everything keeps the suite green."""
    with patch(_POST) as post:
        post.return_value = _response(body="value")
        assert _fetch(url) == "value"
    post.assert_called_once()
    assert post.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize(
    "status,headers",
    [
        (302, {"Location": "http://10.0.0.5/"}),
        (301, {"Location": "https://api.example.com/other"}),
        (302, {}),  # no Location: requests' is_redirect is False here
        (300, {}),
    ],
)
def test_3xx_response_is_an_error_not_substituted(status, headers):
    with patch(_POST) as post:
        post.return_value = _response(status, "<html>Moved</html>", headers)
        with pytest.raises(LegacyExecutorError, match="redirect") as exc:
            _fetch("https://api.example.com/lookup")
    assert exc.value.code == 502


def test_replace_dynamic_variable_refuses_before_posting():
    """The guard holds through the entry point the prompt pipeline uses."""
    variable = "http://169.254.169.254/latest[field1]"
    with patch(_POST) as post:
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            VariableReplacementHelper.replace_dynamic_variable(
                prompt="data: {{" + variable + "}}",
                variable=variable,
                structured_output={"field1": "input_data"},
            )
    post.assert_not_called()


# --- operator opt-outs -----------------------------------------------------


@pytest.mark.parametrize("value", ["true", "1", "YES"])
def test_allow_private_lets_internal_urls_through(monkeypatch, value):
    monkeypatch.setenv(ALLOW_PRIVATE_ENV, value)
    with patch(_POST) as post:
        post.return_value = _response(body="internal")
        assert _fetch("http://10.0.0.5/lookup") == "internal"
    assert post.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize("value", ["", "false", "0", "no", "off"])
def test_allow_private_off_or_unset_still_refuses(monkeypatch, value):
    monkeypatch.setenv(ALLOW_PRIVATE_ENV, value)
    with patch(_POST) as post:
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch("http://10.0.0.5/lookup")
    post.assert_not_called()


def test_allow_private_still_requires_http_scheme(monkeypatch):
    monkeypatch.setenv(ALLOW_PRIVATE_ENV, "true")
    with patch(_POST) as post:
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch("file:///etc/passwd")
    post.assert_not_called()


def test_allowed_hosts_exempts_only_the_named_host(monkeypatch):
    monkeypatch.setenv(ALLOWED_HOSTS_ENV, " Internal.Example.com , other.svc ")
    with patch(_POST) as post:
        post.return_value = _response(body="ok")
        assert _fetch("http://internal.example.com/lookup") == "ok"
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch("http://10.0.0.5/lookup")
    post.assert_called_once()


@pytest.mark.parametrize(
    "url",
    [
        # urlparse reads internal.example.com here; urllib3 dials 10.0.0.5.
        r"http://10.0.0.5\@internal.example.com/",
        "http://internal.example.com.evil.example/",  # suffix, not an exact match
    ],
)
def test_allowed_host_cannot_front_for_another_host(monkeypatch, url):
    monkeypatch.setenv(ALLOWED_HOSTS_ENV, "internal.example.com")
    with patch(_POST) as post:
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch(url)
    post.assert_not_called()
