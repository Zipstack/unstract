"""``send_webhook_request`` connects to the address the guard checked.

Real sockets: the hosts below never resolve, so only a connection to the
checked address can reach the server. The guard's answer is stubbed, because a
loopback server is exactly what it would refuse.
"""

import http.server
import socket
import ssl
import subprocess
import threading
from unittest.mock import patch

import pytest
import requests

from unstract.core.network import pinned
from unstract.core.notification_utils import send_webhook_request

_HOST = "hook.invalid"


@pytest.fixture(autouse=True)
def _no_proxy_env(monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)


@pytest.fixture
def serve():
    """Start a receiver; returns its port and the requests it got."""
    servers = []

    def start(address="127.0.0.1", status=200, location=None, cert=None):
        got = []
        sni = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                got.append({**self.headers, "sni": sni[-1] if sni else None})
                self.send_response(status)
                if location:
                    self.send_header("Location", location)
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_POST  # noqa: N815

            def log_message(self, *_args):
                pass

        class Server(http.server.HTTPServer):
            address_family = socket.AF_INET6 if ":" in address else socket.AF_INET

        server = Server((address, 0), Handler)
        if cert:
            ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(*cert)
            ctx.sni_callback = lambda _sock, name, _ctx: sni.append(name)
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server.server_address[1], got

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def _send(url, *addresses, **kwargs):
    with patch(
        "unstract.core.notification_utils.checked_addresses",
        return_value=(None, addresses),
    ):
        return send_webhook_request(url=url, payload={"a": 1}, timeout=5, **kwargs)


def test_it_connects_to_the_checked_address_and_keeps_the_host_name(serve):
    port, got = serve()

    result = _send(
        f"http://{_HOST}:{port}/x", "127.0.0.1", headers={"Authorization": "Bearer t"}
    )

    assert result["success"] is True
    [request] = got
    assert request["Host"] == f"{_HOST}:{port}"
    assert request["Authorization"] == "Bearer t"


def test_the_name_is_looked_up_once():
    """A second lookup could answer differently from the one that was checked."""
    answers = iter(["93.184.216.34", "10.0.0.5"])
    dialled = []

    def resolve(host, *_args, **_kwargs):
        return [(None, None, None, "", (next(answers), 0))]

    def connect(address, *_args, **_kwargs):
        dialled.append(address[0])
        raise OSError("not dialled for real")

    with (
        patch("unstract.core.network.ssrf.socket.getaddrinfo", side_effect=resolve),
        patch("urllib3.connection.connection.create_connection", side_effect=connect),
    ):
        send_webhook_request(url="https://example.com/x", payload={})

    assert dialled == ["93.184.216.34"]


def test_a_host_header_set_by_the_caller_is_kept(serve):
    port, got = serve()

    _send(f"http://{_HOST}:{port}/x", "127.0.0.1", headers={"host": "other.test"})

    [request] = got
    assert request.get("Host", request.get("host")) == "other.test"


def test_it_moves_on_to_the_next_address_when_one_does_not_connect(serve):
    port, got = serve()
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.2", port)) == 0:
            pytest.skip("127.0.0.2 reaches the receiver here")

    result = _send(f"http://{_HOST}:{port}/x", "127.0.0.2", "127.0.0.1")

    assert result["success"] is True
    assert len(got) == 1


@pytest.mark.parametrize("status", [302, 500])
def test_an_answer_is_final_whatever_other_addresses_there_are(serve, status):
    other, redirected = serve()
    port, got = serve(status=status, location=f"http://127.0.0.1:{other}/")

    result = _send(f"http://{_HOST}:{port}/x", "127.0.0.1", "127.0.0.1")

    assert result["success"] is False
    assert len(got) == 1
    assert redirected == []


def test_a_request_that_may_have_arrived_is_not_sent_again():
    with patch.object(
        requests.Session, "post", side_effect=requests.ReadTimeout("slow")
    ) as post:
        result = _send(f"https://{_HOST}/x", "93.184.216.34", "93.184.216.35")

    assert result["success"] is False
    assert post.call_count == 1


def test_ipv6(serve):
    try:
        port, got = serve(address="::1")
    except OSError:
        pytest.skip("no IPv6 loopback here")

    assert _send(f"http://{_HOST}:{port}/x", "::1")["success"] is True
    # An address literal in the URL keeps its brackets in the Host header.
    assert _send(f"http://[::1]:{port}/x", "::1")["success"] is True
    assert [r["Host"] for r in got] == [f"{_HOST}:{port}", f"[::1]:{port}"]


def test_ipv6_addresses_are_skipped_without_ipv6(serve, monkeypatch):
    monkeypatch.setattr(pinned.urllib3_connection, "HAS_IPV6", False)
    port, got = serve()
    tried = []
    real = pinned.PinnedAdapter

    def spy(address):
        tried.append(address)
        return real(address)

    with patch.object(pinned, "PinnedAdapter", side_effect=spy):
        _send(f"http://{_HOST}:{port}/x", "2606:2800:220:1::1", "127.0.0.1")

    assert tried == ["127.0.0.1"]
    assert len(got) == 1


def test_tls_is_verified_against_the_host_name(serve, tmp_path, monkeypatch):
    cert, key = f"{tmp_path}/c.pem", f"{tmp_path}/k.pem"
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", key, "-out", cert, "-days", "1", "-subj", f"/CN={_HOST}",
            "-addext", f"subjectAltName=DNS:{_HOST}",
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", cert)
    port, got = serve(cert=(cert, key))

    assert _send(f"https://{_HOST}:{port}/x", "127.0.0.1")["success"] is True
    assert got[0]["sni"] == _HOST

    # The same trusted certificate, for a host it does not name.
    refused = _send(f"https://other.invalid:{port}/x", "127.0.0.1")
    assert refused["success"] is False
    assert "other.invalid" in refused["error"]
    assert len(got) == 1


def test_a_proxy_is_given_the_name(monkeypatch):
    """The proxy does the dialling, so it needs the name, not an address."""
    asked = []
    with socket.create_server(("127.0.0.1", 0)) as proxy:
        proxy.settimeout(5)

        def answer():
            conn, _ = proxy.accept()
            with conn:
                asked.append(conn.recv(4096).split(b"\r\n")[0])

        thread = threading.Thread(target=answer, daemon=True)
        thread.start()
        monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{proxy.getsockname()[1]}")
        _send(f"https://{_HOST}/x", "93.184.216.34")
        thread.join(5)

    assert asked == [f"CONNECT {_HOST}:443 HTTP/1.1".encode()]
