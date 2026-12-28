"""POST to a tenant-supplied URL at the addresses the egress guard checked.

``ssrf.checked_addresses`` decides whether a URL may be dialled and returns the
addresses it looked at. Connecting to one of those, rather than resolving the
name a second time, closes the gap its module header describes.
"""

from collections.abc import Mapping
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from requests.exceptions import RequestException
from requests.structures import CaseInsensitiveDict
from requests.utils import get_environ_proxies, select_proxy
from urllib3.exceptions import ConnectTimeoutError
from urllib3.util import connection as urllib3_connection
from urllib3.util import parse_url


def post_pinned(
    url: str,
    addresses: tuple[str, ...],
    *,
    headers: Mapping[str, str] | None = None,
    **kwargs: Any,
) -> requests.Response:
    """POST without following redirects, connecting only to ``addresses``.

    Each address is tried in turn, moving on only when the connection itself
    failed, as urllib3 does across a name's addresses. With no ``addresses``
    nothing is pinned: for a URL that a proxy dials (see ``proxy_for``) or that
    the caller chose not to check.
    """
    sent: CaseInsensitiveDict = CaseInsensitiveDict(headers or {})
    if addresses:
        sent.setdefault("Host", _host_header(url))
    targets = addresses or (None,)
    for attempt, address in enumerate(targets, start=1):
        with requests.Session() as session:
            if address is not None:
                adapter = PinnedAdapter(address)
                session.mount("http://", adapter)
                session.mount("https://", adapter)
            try:
                # No redirects: a public URL could otherwise redirect to an
                # internal one after the check.
                return session.post(url, headers=sent, allow_redirects=False, **kwargs)
            except RequestException as e:
                if attempt == len(targets) or not _connect_failed(e):
                    raise
    raise AssertionError("unreachable: the last attempt returns or raises")


def dial_order(addresses: tuple[str, ...]) -> tuple[str, ...]:
    """The checked addresses to try, in the order urllib3 would try them.

    Unpinned, urllib3 asks only for IPv4 on a host without IPv6, so IPv6
    addresses are dropped there, unless they are all there is.
    """
    if urllib3_connection.HAS_IPV6:
        return addresses
    return tuple(a for a in addresses if ":" not in a) or addresses


def proxy_for(url: str) -> str | None:
    """The proxy ``requests`` would send ``url`` through, honouring NO_PROXY.

    Decided on the prepared URL, as ``requests`` does, so an IDN host is
    matched against NO_PROXY in its ASCII (punycode) form.
    """
    prepared = requests.Request("POST", url).prepare().url
    return select_proxy(prepared, get_environ_proxies(prepared))


class PinnedAdapter(HTTPAdapter):
    """Connects to one checked address instead of resolving the host again.

    TLS still uses the URL's host for SNI and certificate verification, and
    the Host header is set by the caller.
    """

    def __init__(self, address: str) -> None:
        super().__init__()
        self._address = address

    def build_connection_pool_key_attributes(self, request, verify, cert=None):
        host_params, pool_kwargs = super().build_connection_pool_key_attributes(
            request, verify, cert
        )
        # urllib3 strips a trailing dot from SNI but not from assert_hostname,
        # so "host.example." would fail verification against its own cert.
        hostname = host_params["host"].rstrip(".")
        host_params["host"] = self._address
        if host_params["scheme"] == "https":
            pool_kwargs["server_hostname"] = hostname
            pool_kwargs["assert_hostname"] = hostname
        return host_params, pool_kwargs


def _connect_failed(error: RequestException) -> bool:
    """Whether ``error`` is a failure to connect, so no request was sent."""
    cause = error.args[0] if error.args else None
    return isinstance(getattr(cause, "reason", None), ConnectTimeoutError)


def _host_header(url: str) -> str:
    parsed = parse_url(url)
    return f"{parsed.host}:{parsed.port}" if parsed.port else str(parsed.host)
