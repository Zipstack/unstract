"""The dynamic-variable fetch must refuse internal destinations (UN-4710).

A prompt variable such as ``{{https://host/path [field]}}`` makes the executor
POST to that URL and put the response into the prompt. Any project member can
edit the prompt, so without a guard they could reach internal services from
the worker.

Both directions are covered: a guard that refused every URL would silently
break dynamic variables for everyone, and only the allow-path cases notice.
"""

import os
import socket
from unittest.mock import patch

import executor.executors.variable_replacement as vr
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
    "x.internal.example.com": "10.9.9.10",
    "svc.local": "10.9.9.11",
    "x.local": "10.9.9.13",
    "xn--bcher-kva.example": "10.9.9.12",
}

_REAL_GETADDRINFO = socket.getaddrinfo

_POST = "executor.executors.variable_replacement.pyrequests.Session.post"


@pytest.fixture(autouse=True)
def stub_dns(monkeypatch):
    def fake_getaddrinfo(host, *_args, **_kwargs):
        if host not in _FAKE_DNS:
            raise OSError(f"unresolvable in test: {host}")
        return [(None, None, None, "", (_FAKE_DNS[host], 0))]

    monkeypatch.setattr("unstract.core.network.ssrf.socket.getaddrinfo", fake_getaddrinfo)
    monkeypatch.delenv(ALLOW_PRIVATE_ENV, raising=False)
    monkeypatch.delenv(ALLOWED_HOSTS_ENV, raising=False)
    # No proxy unless a test sets one: a proxy turns connection pinning off.
    for name in list(os.environ):
        if name.lower().endswith("_proxy"):
            monkeypatch.delenv(name)
    # The env parsers cache per raw value; clear so warnings are per test.
    vr._parse_allow_private.cache_clear()
    vr._parse_allowed_hosts.cache_clear()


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


def test_refusal_message_names_the_host_but_not_the_address_or_path():
    # The host is what the user typed, so naming it says which variable
    # failed; the resolved address and the path must stay out.
    with patch(_POST) as post:
        with pytest.raises(LegacyExecutorError, match="not allowed") as exc:
            _fetch("http://internal.example.com/secret?key=s3cret")
    post.assert_not_called()
    assert "10.1.2.3" not in exc.value.message
    assert "internal.example.com" in exc.value.message
    assert "secret" not in exc.value.message


def test_unresolvable_host_is_reported_as_such_not_as_a_policy_refusal():
    """A resolver outage or a typo must not tell the user the URL is internal."""
    with patch(_POST) as post:
        with pytest.raises(LegacyExecutorError, match="could not be resolved") as exc:
            _fetch("https://typo.example.org/lookup")
    post.assert_not_called()
    assert exc.value.code == 502
    assert "not allowed" not in exc.value.message
    assert "typo.example.org" in exc.value.message
    assert "administrator" in exc.value.message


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
    assert "api.example.com" in exc.value.message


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


@pytest.mark.parametrize("value", ["true", "1", "YES", "on", " true ", "TRUE"])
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
        "http://internal.example.com.evil.example/",  # starts with the name
        "http://x.internal.example.com/",  # a subdomain is not the name
    ],
)
def test_allowed_host_cannot_front_for_another_host(monkeypatch, url):
    monkeypatch.setenv(ALLOWED_HOSTS_ENV, "internal.example.com")
    with patch(_POST) as post:
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch(url)
    post.assert_not_called()


@pytest.mark.parametrize(
    ("entry", "url"),
    [
        ("svc.local.", "http://svc.local/lookup"),  # trailing dot on the entry
        ("svc.local", "http://svc.local./lookup"),  # trailing dot on the URL
        ("Bücher.example", "http://bücher.example/lookup"),  # unicode, punycoded
        ("my_service", "http://my_service/lookup"),  # compose service names
        ("[fd00::1]", "http://[fd00::1]/lookup"),
        ("fd00::2", "http://[fd00::2]/lookup"),
        # IPv6 addresses compare in canonical form, however they are written.
        ("fd00:0::3", "http://[fd00:0::3]/lookup"),
        ("fd00::4", "http://[FD00:0:0::4]/lookup"),
        ("[fd00:0:0:0:0:0:0:5]", "http://[fd00::5]/lookup"),
    ],
)
def test_allowed_hosts_entries_are_normalised_like_the_url_host(monkeypatch, entry, url):
    monkeypatch.setenv(ALLOWED_HOSTS_ENV, entry)
    with patch(_POST) as post:
        post.return_value = _response(body="ok")
        assert _fetch(url) == "ok"
    post.assert_called_once()


@pytest.mark.parametrize(
    "entry",
    [
        "svc.local:8080",
        "svc.local:0",
        "svc.local/path",
        "svc.local?x=1",
        "svc.local#f",
        "user@svc.local",
        "*.local",
        ".local",
        "[bad",
        "fe80::1%eth0",  # zone ids are not accepted, bracketed or not
        "[fe80::1%eth0]",
        "[fe80::1%25eth0]",
    ],
)
def test_allowed_hosts_entry_that_is_not_a_bare_host_is_ignored_and_logged(
    monkeypatch, caplog, entry
):
    monkeypatch.setenv(ALLOWED_HOSTS_ENV, entry)
    with patch(_POST) as post, caplog.at_level("WARNING"):
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch("http://svc.local/lookup")
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch("http://x.local/lookup")
    post.assert_not_called()
    assert "not a bare host name" in caplog.text
    assert vr._parse_allowed_hosts(entry)[0] == frozenset()


@pytest.mark.parametrize("value", ["y", "enabled"])
def test_unrecognised_allow_private_value_refuses_and_is_logged(
    monkeypatch, caplog, value
):
    monkeypatch.setenv(ALLOW_PRIVATE_ENV, value)
    with patch(_POST) as post, caplog.at_level("WARNING"):
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch("http://10.0.0.5/lookup")
    post.assert_not_called()
    assert "is not recognised" in caplog.text


def test_unresolvable_refusal_log_names_the_opt_out(caplog):
    with patch(_POST), caplog.at_level("WARNING"):
        with pytest.raises(LegacyExecutorError, match="could not be resolved"):
            _fetch("http://nowhere.invalid/lookup")
    assert ALLOWED_HOSTS_ENV in caplog.text


@pytest.mark.parametrize(
    "url", ["http://10.0.0.5/lookup", "http://internal.example.com/"]
)
def test_internal_refusal_log_names_the_opt_outs(caplog, url):
    with patch(_POST), caplog.at_level("WARNING"):
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch(url)
    assert "opt_out=none" in caplog.text
    assert ALLOWED_HOSTS_ENV in caplog.text
    assert ALLOW_PRIVATE_ENV in caplog.text
    assert "proxy" not in caplog.text


def test_syntactic_refusal_log_has_no_opt_out_hint(caplog):
    # An opt-out cannot fix a bad scheme, so naming one would mislead.
    with patch(_POST), caplog.at_level("WARNING"):
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch("ftp://api.example.com/")
    assert ALLOWED_HOSTS_ENV not in caplog.text


@pytest.mark.parametrize(
    ("env", "value", "state"),
    [
        (ALLOWED_HOSTS_ENV, "other.svc", "active"),
        (ALLOWED_HOSTS_ENV, "*.svc", "invalid (ignored: entry 1)"),
        (ALLOW_PRIVATE_ENV, "enabled", "invalid"),
        (ALLOW_PRIVATE_ENV, "false", "none"),
        (ALLOW_PRIVATE_ENV, "off", "none"),
        (ALLOWED_HOSTS_ENV, "other.svc,*.svc", "active (ignored: entry 2)"),
    ],
)
def test_refusal_log_says_whether_an_opt_out_is_set_and_valid(
    monkeypatch, caplog, env, value, state
):
    monkeypatch.setenv(env, value)
    with patch(_POST), caplog.at_level("WARNING"):
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch("http://10.0.0.5/lookup")
    # The closing parenthesis ends the log line, so the state must match exactly.
    assert f"opt_out={state})" in caplog.text


@pytest.mark.parametrize(
    "url",
    [
        "http://user:pw@internal.example.com/",  # credentials in the URL
        # urllib3 dials internal.example.com but urlparse reads 10.0.0.5.
        r"http://internal.example.com\@10.0.0.5/",
    ],
)
def test_allowed_host_still_gets_the_syntactic_checks(monkeypatch, url):
    monkeypatch.setenv(ALLOWED_HOSTS_ENV, "internal.example.com")
    with patch(_POST) as post:
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch(url)
    post.assert_not_called()


def test_allow_private_still_gets_the_syntactic_checks(monkeypatch):
    monkeypatch.setenv(ALLOW_PRIVATE_ENV, "true")
    with patch(_POST) as post:
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch("http://user:pw@10.0.0.5/")
        post.return_value = _response(body="ok")
        # A private name is allowed too, with no lookup needed.
        assert _fetch("http://internal.example.com/lookup") == "ok"
    post.assert_called_once()


def test_refusal_log_reports_one_bad_setting_even_if_the_other_is_active(
    monkeypatch, caplog
):
    monkeypatch.setenv(ALLOW_PRIVATE_ENV, "enabled")
    monkeypatch.setenv(ALLOWED_HOSTS_ENV, "other.svc")
    with patch(_POST), caplog.at_level("WARNING"):
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch("http://10.0.0.5/lookup")
    assert "opt_out=invalid" in caplog.text


def test_allowed_host_needs_no_dns_lookup(monkeypatch):
    # Proxy-only workers cannot resolve public names; an allowlisted one must
    # still be fetched. The stub DNS does not know this name.
    monkeypatch.setenv(ALLOWED_HOSTS_ENV, "partner.example.net")
    with patch(_POST) as post:
        post.return_value = _response(body="ok")
        assert _fetch("https://partner.example.net/lookup") == "ok"
    post.assert_called_once()


def test_refusal_under_an_opt_out_does_not_mention_the_address(monkeypatch):
    monkeypatch.setenv(ALLOWED_HOSTS_ENV, "internal.example.com")
    with patch(_POST), pytest.raises(LegacyExecutorError) as exc:
        _fetch("http://user:pw@internal.example.com/")
    assert "without credentials" in exc.value.message
    assert "public address" not in exc.value.message


def test_refusal_without_an_opt_out_mentions_the_address():
    with patch(_POST), pytest.raises(LegacyExecutorError) as exc:
        _fetch("http://10.0.0.5/")
    assert "public address" in exc.value.message


def test_allow_private_active_is_not_reported_invalid_by_a_bad_entry(monkeypatch, caplog):
    monkeypatch.setenv(ALLOW_PRIVATE_ENV, "true")
    monkeypatch.setenv(ALLOWED_HOSTS_ENV, "*.svc")
    with patch(_POST), caplog.at_level("WARNING"):
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch("ftp://10.0.0.5/")
    assert "opt_out=active (ignored: entry 1)" in caplog.text


def test_unrecognised_allow_private_still_names_ignored_entries(monkeypatch, caplog):
    monkeypatch.setenv(ALLOW_PRIVATE_ENV, "enabled")
    monkeypatch.setenv(ALLOWED_HOSTS_ENV, "*.svc")
    with patch(_POST), caplog.at_level("WARNING"):
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch("http://10.0.0.5/lookup")
    assert "opt_out=invalid (ignored: entry 1))" in caplog.text


@pytest.mark.parametrize(
    "entry",
    [
        "user:s3cret@svc.local",
        "user:p%40s3cret@svc.local",
        "https://svc.local/x?key=s3cret",
        "svc.local#s3cret",
        "svc.local:s3cret",
        "admin:s3cret",
        "svc.local;key=s3cret",
        "Bearer s3cret",
        "user:s3cret@",
    ],
)
def test_ignored_entries_are_logged_by_position_never_by_text(monkeypatch, caplog, entry):
    # An ignored entry can hold a pasted secret in any shape, so its text is
    # never logged, in the one-off warning or on the refusal line.
    monkeypatch.setenv(ALLOWED_HOSTS_ENV, f"other.svc,{entry},,x.svc")
    with patch(_POST), caplog.at_level("WARNING"):
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch("http://10.0.0.5/lookup")
    assert "entry 2 is not a bare host name" in caplog.text
    assert "opt_out=active (ignored: entry 2))" in caplog.text
    assert "s3cret" not in caplog.text


def test_refusal_log_carries_only_the_host(caplog):
    with patch(_POST), caplog.at_level("WARNING"):
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch("http://user:s3cret@10.0.0.5/lookup?api_key=s3cret")
    assert "host=10.0.0.5" in caplog.text
    assert "s3cret" not in caplog.text


def test_redirect_log_carries_only_the_host(caplog):
    with patch(_POST) as post, caplog.at_level("WARNING"):
        post.return_value = _response(302, "", {"Location": "https://x/"})
        with pytest.raises(LegacyExecutorError, match="redirect"):
            _fetch("https://api.example.com/lookup?api_key=s3cret")
    assert "host=api.example.com" in caplog.text
    assert "s3cret" not in caplog.text


def test_refusal_log_reads_allow_private_case_and_space_insensitively(
    monkeypatch, caplog
):
    monkeypatch.setenv(ALLOW_PRIVATE_ENV, " TRUE ")
    with patch(_POST), caplog.at_level("WARNING"):
        with pytest.raises(LegacyExecutorError, match="not allowed"):
            _fetch("ftp://10.0.0.5/")
    assert "opt_out=active)" in caplog.text


# --- connection pinning (DNS rebinding) ------------------------------------


def _pinned_addresses():
    """Patch the adapter so a test can see which address the POST is pinned to."""
    seen = []
    real = vr._PinnedAdapter

    def spy(address):
        seen.append(address)
        return real(address)

    return seen, patch.object(vr, "_PinnedAdapter", side_effect=spy)


def test_connection_is_pinned_to_the_checked_address(monkeypatch):
    # A rebinding name answers public to the check and internal afterwards;
    # the POST must go to the address the check saw.
    answers = iter(["93.184.216.34", "10.0.0.5"])
    monkeypatch.setattr(
        "unstract.core.network.ssrf.socket.getaddrinfo",
        lambda *_a, **_k: [(None, None, None, "", (next(answers), 0))],
    )
    seen, spy = _pinned_addresses()
    with spy, patch(_POST) as post:
        post.return_value = _response(body="ok")
        assert _fetch("https://rebind.example.net:8443/x?q=1") == "ok"
    assert seen == ["93.184.216.34"]
    assert post.call_args.kwargs["headers"]["Host"] == "rebind.example.net:8443"


def test_no_pinning_when_a_proxy_does_the_dialling(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    seen, spy = _pinned_addresses()
    with spy, patch(_POST) as post:
        post.return_value = _response(body="ok")
        assert _fetch("https://api.example.com/x") == "ok"
    assert seen == []
    assert "Host" not in post.call_args.kwargs["headers"]


@pytest.mark.parametrize(
    ("env", "value", "url"),
    [
        (ALLOW_PRIVATE_ENV, "true", "http://10.0.0.5/x"),
        (ALLOWED_HOSTS_ENV, "partner.example.net", "https://partner.example.net/x"),
    ],
)
def test_no_pinning_under_an_opt_out(monkeypatch, env, value, url):
    # An opted-out URL is never resolved here, so there is nothing to pin to.
    monkeypatch.setenv(env, value)
    seen, spy = _pinned_addresses()
    with spy, patch(_POST) as post:
        post.return_value = _response(body="ok")
        assert _fetch(url) == "ok"
    assert seen == []


def test_pinned_adapter_dials_the_address_and_keeps_the_host(monkeypatch):
    """Against a real socket: the name never resolves, the address is used."""
    # Real resolution, so a lookup of the name would fail rather than be stubbed.
    monkeypatch.setattr("socket.getaddrinfo", _REAL_GETADDRINFO)
    import http.server
    import threading

    received = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            received["host"] = self.headers["Host"]
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"pinned")

        def log_message(self, *_args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with requests.Session() as session:
            session.trust_env = False
            adapter = vr._PinnedAdapter("127.0.0.1")
            session.mount("http://", adapter)
            url = f"http://does-not-resolve.invalid:{port}/x"
            response = session.post(
                url, data="d", headers={"Host": vr._host_header(url)}, timeout=5
            )
    finally:
        server.shutdown()
    assert response.text == "pinned"
    assert received["host"] == f"does-not-resolve.invalid:{port}"


def test_pinned_adapter_verifies_tls_against_the_url_host():
    adapter = vr._PinnedAdapter("93.184.216.34")
    request = requests.Request("POST", "https://api.example.com/x").prepare()
    host_params, pool_kwargs = adapter.build_connection_pool_key_attributes(request, True)
    assert host_params["host"] == "93.184.216.34"
    assert pool_kwargs["server_hostname"] == "api.example.com"
    assert pool_kwargs["assert_hostname"] == "api.example.com"


def test_a_host_exempted_by_no_proxy_is_still_pinned(monkeypatch):
    # NO_PROXY means requests dials directly, so the connection is pinned.
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    monkeypatch.setenv("NO_PROXY", "api.example.com")
    seen, spy = _pinned_addresses()
    with spy, patch(_POST) as post:
        post.return_value = _response(body="ok")
        assert _fetch("https://api.example.com/x") == "ok"
    assert seen == ["93.184.216.34"]
