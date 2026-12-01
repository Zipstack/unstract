"""Egress guard for the destinations tenants configure on adapters and connectors.

An LLM ``api_base``, a vector DB ``url``, a database ``host`` or DSN, an account
name spliced into a provider hostname: each is a place the platform will
connect to on a tenant's say-so. In a deployment serving untrusted tenants, one
that points inward (a private range, loopback, the metadata server) turns the
platform into a proxy into its own network. This module decides, per declared
field, whether a configured destination may be dialled.

Each adapter and connector type declares which of its settings are
destinations and of what kind (:class:`DestinationKind`); the check points call
:func:`guard_destinations` with the settings and those declarations. The
host-level rules are ``ssrf.host_refusal``, shared with the webhook guard.

Settings, read from the environment:

``DESTINATION_GUARD_MODE``
    ``off`` (the default): nothing is checked and nothing is resolved, so
    docker-compose and on-prem installs, whose adapters routinely point at
    Ollama, MinIO or a database on a private address, behave exactly as before.
    ``report``: every refusal is logged and nothing is blocked; the rollout
    step that shows what enforcement would break. ``enforce``: a refusal raises
    :class:`DestinationRefusedError`. Any other value is treated as ``report``
    and logged once as an error, so a typo neither breaks tenants nor goes
    unseen.

``DESTINATION_GUARD_ALLOWED_HOSTS``
    Comma-separated exact host names (case-insensitive, no wildcards, ports or
    ranges) that are exempt from the address check: in-cluster services that
    tenants are meant to reach. An allowlisted name is not resolved.

Platform-provided adapters are trusted by destination: a host and port taken
from the ``FRICTION_LESS_*`` and ``PUBLIC_*`` adapter configs in the
environment is exempt. Trusting the destination rather than the adapter's
``is_friction_less`` flag keeps adapters that were copied from a platform
config, or reach the check without the flag, working. The port must match
exactly: a tenant cannot reach another port on a trusted host.

Each kind is parsed the way its driver parses it (libpq's URL rules, not
``urlparse``'s), and a host that is neither an address nor a valid name is
refused: a string the guard cannot read is not a string it can vouch for.

DNS: a lookup that times out is refused, so a resolver the tenant can slow down
cannot be used to skip the check. A name that does not exist is not refused:
the connection fails on its own, and refusing it would turn a transient
resolver failure into a configuration error.

Ceilings: the check resolves a name and the client library resolves it again
when it connects, and LiteLLM and the OpenAI SDK follow redirects. Neither a
name re-resolved inward in between nor a redirect to an internal address is
caught here; the control for both is an egress NetworkPolicy on the pods.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from typing import Any
from urllib.parse import unquote, urlparse

from urllib3.exceptions import LocationParseError
from urllib3.util import parse_url

from unstract.core.network.ssrf import (
    REFUSED_EMPTY_HOST,
    REFUSED_INTERNAL_LITERAL,
    REFUSED_PARSER_DISAGREEMENT,
    REFUSED_UNPARSEABLE,
    UNRESOLVABLE,
    _as_ip,
    _normalize_host,
    _resolve,
    host_refusal,
)

logger = logging.getLogger(__name__)

MODE_ENV = "DESTINATION_GUARD_MODE"
ALLOWED_HOSTS_ENV = "DESTINATION_GUARD_ALLOWED_HOSTS"

# Adapter configs the platform itself provides. Their destinations are trusted.
PLATFORM_CONFIG_ENVS = (
    "FRICTION_LESS_LLM_CONF",
    "FRICTION_LESS_EMBEDDING_CONF",
    "FRICTION_LESS_VECTOR_DB_CONF",
    "FRICTION_LESS_X2_TEXT_CONF",
    "PUBLIC_LLM_CONFIG",
    "PUBLIC_EMBEDDING_CONFIG",
    "PUBLIC_VECTOR_DB_CONFIG",
    "PUBLIC_X2TEXT_CONFIG",
)

# Refusal reasons this module adds to the ones in ``ssrf``.
REFUSED_UNIX_SOCKET = "unix-socket"
REFUSED_ORACLE_ALIAS = "unresolved-alias"
REFUSED_HOST_FRAGMENT = "invalid-host-fragment"
REFUSED_UNSUPPORTED_TRANSPORT = "unsupported-transport"
REFUSED_DNS_TIMEOUT = "dns-timeout"

# ``socket.getaddrinfo`` honours no timeout, and this runs on request threads
# and in workers, so each lookup runs in its own thread and is waited on for at
# most DNS_TIMEOUT_SECONDS. Answers are cached, because the run-time check
# repeats for every adapter construction; failures and timeouts are cached
# for less, so a recovered resolver is noticed soon.
DNS_TIMEOUT_SECONDS = 2.0
DNS_CACHE_TTL_SECONDS = 60.0
DNS_FAILURE_TTL_SECONDS = 10.0
_DNS_MAX_INFLIGHT = 256
_DNS_CACHE_MAX = 1024

_DEFAULT_PORTS = {"http": 80, "https": 443}

# A label run spliced into a provider hostname: a Bedrock region, a Vertex
# location, a Snowflake account (``xy12345.us-east-2.aws``, ``org-account_1``),
# an Azure Storage account. Dots join labels; anything that could end the host
# or start a port, path, userinfo or fragment is refused.
_HOST_FRAGMENT_RE = re.compile(r"\A[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\Z")
_HOST_FRAGMENT_MAX = 253

# A host name after ``_normalize_host`` (lower-cased, IDNA-encoded). Underscores
# are accepted because some private DNS zones use them.
_HOST_NAME_RE = re.compile(r"\A[a-z0-9_](?:[a-z0-9_-]*)(?:\.[a-z0-9_-]+)*\Z")

# libpq key=value pairs: ``key = value`` or ``key = 'quoted \' value'``.
_PG_KEYVALUE_RE = re.compile(r"(\w+)\s*=\s*('(?:[^'\\]|\\.)*'|\S+)")
_PG_URL_RE = re.compile(r"\Apostgres(?:ql)?://", re.IGNORECASE)
# Every address an Oracle descriptor makes the driver dial: the database hosts,
# and the HTTPS proxy it connects through instead when one is named.
_ORACLE_ADDRESS_RE = re.compile(
    r"\(\s*(HOST|HTTPS_PROXY)\s*=\s*([^()]*?)\s*\)", re.IGNORECASE
)
_ORACLE_PROTOCOL_RE = re.compile(r"\A[a-z]+://", re.IGNORECASE)
# MSSQL protocol prefixes. tcp: and admin: still name a TCP host; np: (named
# pipes over SMB) and lpc: (shared memory) do not, and are refused.
_MSSQL_TCP_PREFIXES = ("tcp:", "admin:")
_MSSQL_OTHER_PREFIXES = ("np:", "lpc:")


class Mode(StrEnum):
    OFF = "off"
    REPORT = "report"
    ENFORCE = "enforce"


class DestinationKind(StrEnum):
    """How a declared setting names a destination."""

    URL = "url"
    """A URL; any scheme. A value without a scheme is read as ``host[:port]``."""
    HOST = "host"
    """A host, optionally with a port: ``db.example.com``, ``10.0.0.5:5432``,
    ``[::1]:5432``, and MSSQL's ``tcp:host,1433`` and ``host\\INSTANCE``."""
    PG_DSN = "pg_dsn"
    """A libpq connection string: a ``postgres://`` URL (several hosts allowed)
    or ``key=value`` pairs. ``host`` and ``hostaddr`` are both checked."""
    ORACLE_DSN = "oracle_dsn"
    """An Oracle connect descriptor ``(DESCRIPTION=...(HOST=...)...)`` or Easy
    Connect ``[tcp[s]://][//]host[,host|;host][:port][/service][?params]``,
    either optionally preceded by ``user/password@``. The hosts and any
    ``HTTPS_PROXY`` are checked. A name with no port, service or second host is
    read as a tnsnames alias and refused: it resolves through a file, not DNS,
    to a host the guard never sees."""
    HOST_FRAGMENT = "host_fragment"
    """A label run the library splices into its own hostname (region, account).
    It must not be able to end that hostname, so only the syntax is checked."""
    GCP_CREDENTIALS = "gcp_credentials"
    """Service-account JSON with its own ``token_uri``. Declared so the coverage
    table is complete; checked in phase 2 (UN-4717), not here."""


@dataclass(frozen=True)
class DestinationRefusal:
    field: str
    kind: DestinationKind
    reason: str
    # Normalized host for logs, never the URL (which may carry credentials or
    # a token in its query). Empty where there is no host, as for a fragment.
    host: str = ""


class DestinationRefusedError(ValueError):
    """A declared destination resolves somewhere tenants may not point.

    ``str()`` is the fixed, user-facing message. It names the field and nothing
    learnt from resolving it, so it cannot be used to map the internal network.
    """

    def __init__(self, refusals: list[DestinationRefusal]) -> None:
        self.refusals = refusals
        fields = ", ".join(sorted({r.field for r in refusals}))
        super().__init__(
            f"The destination in '{fields}' is not allowed. Adapters and "
            "connectors must point at a public address."
        )


class _Unparseable(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class _Endpoint:
    host: str
    port: int | None


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #

_warned_modes: set[str] = set()


def current_mode() -> Mode:
    raw = os.environ.get(MODE_ENV, "").strip().lower()
    if not raw:
        return Mode.OFF
    try:
        return Mode(raw)
    except ValueError:
        if raw not in _warned_modes:
            _warned_modes.add(raw)
            logger.error(
                "%s=%r is not one of off, report, enforce; treating it as report",
                MODE_ENV,
                raw,
            )
        return Mode.REPORT


def _allowed_hosts() -> frozenset[str]:
    return _parse_allowed_hosts(os.environ.get(ALLOWED_HOSTS_ENV, ""))


@lru_cache(maxsize=8)
def _parse_allowed_hosts(raw: str) -> frozenset[str]:
    return frozenset(
        host for host in (_normalize_host(h) for h in raw.split(",")) if host
    )


def _trusted_endpoints() -> frozenset[_Endpoint]:
    """Destinations named by the platform-provided adapter configs."""
    return _parse_trusted(
        tuple(os.environ.get(env) or "" for env in PLATFORM_CONFIG_ENVS)
    )


@lru_cache(maxsize=8)
def _parse_trusted(raw_configs: tuple[str, ...]) -> frozenset[_Endpoint]:
    found: set[_Endpoint] = set()
    for env, raw in zip(PLATFORM_CONFIG_ENVS, raw_configs, strict=True):
        if not raw:
            continue
        try:
            conf = json.loads(raw)
        except ValueError:
            logger.warning("%s is not valid JSON; its destinations are not trusted", env)
            continue
        if not isinstance(conf, dict):
            continue
        metadata = conf.get("adapter_metadata", conf)
        if isinstance(metadata, dict):
            found.update(_endpoints_in(env, metadata))
    return frozenset(found)


def _endpoints_in(env: str, metadata: Mapping[str, Any]) -> set[_Endpoint]:
    """Every endpoint a platform config names, whatever its field is called."""
    port = _as_port(metadata.get("port"))
    endpoints: set[_Endpoint] = set()
    for key, value in metadata.items():
        if not isinstance(value, str) or not value.strip():
            continue
        try:
            if key in ("host", "server"):
                endpoints.update(_with_port(_host_endpoints(value), port))
            elif key == "connection_url":
                endpoints.update(_pg_endpoints(value))
            elif "://" in value:
                endpoints.update(_url_endpoints(value))
        except _Unparseable:
            logger.warning(
                "%s.%s is not a destination the guard can read; it is not trusted",
                env,
                key,
            )
    return endpoints


# --------------------------------------------------------------------------- #
# DNS
# --------------------------------------------------------------------------- #


class _Pending:
    """One lookup in flight; every caller asking for the same host waits on it."""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.result: frozenset[str] = frozenset()


_dns_lock = threading.Lock()
# host -> (expiry, addresses or None for a timeout)
_dns_cache: dict[str, tuple[float, frozenset[str] | None]] = {}
_dns_inflight: dict[str, _Pending] = {}


def _reset_after_fork() -> None:
    # A forked child inherits the lock possibly held and lookups whose threads
    # did not survive the fork; start clean rather than wait on them.
    global _dns_lock
    _dns_lock = threading.Lock()
    _dns_cache.clear()
    _dns_inflight.clear()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_after_fork)


def _cache(host: str, addrs: frozenset[str] | None) -> None:
    ttl = DNS_CACHE_TTL_SECONDS if addrs else DNS_FAILURE_TTL_SECONDS
    if len(_dns_cache) >= _DNS_CACHE_MAX:
        _dns_cache.clear()
    _dns_cache[host] = (time.monotonic() + ttl, addrs)


def _run_lookup(host: str, pending: _Pending) -> None:
    try:
        pending.result = frozenset(_resolve(host))
    finally:
        with _dns_lock:
            _cache(host, pending.result)
            _dns_inflight.pop(host, None)
        pending.done.set()


def _lookup(host: str) -> frozenset[str] | None:
    """Addresses for a name; empty if it does not exist; None on timeout.

    Each lookup gets its own daemon thread rather than a slot in a shared pool:
    a lookup the caller stopped waiting for keeps running until the OS resolver
    gives up, and in a pool those would pile up and starve every other tenant's
    check. Concurrent requests for one host share a lookup, and the number in
    flight is capped; past the cap a lookup is treated as timed out, so a flood
    of never-answering names is refused rather than waved through.
    """
    with _dns_lock:
        hit = _dns_cache.get(host)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        pending = _dns_inflight.get(host)
        if pending is None:
            if len(_dns_inflight) >= _DNS_MAX_INFLIGHT:
                logger.warning("Destination guard: too many DNS lookups in flight")
                return None
            pending = _dns_inflight[host] = _Pending()
            threading.Thread(
                target=_run_lookup,
                args=(host, pending),
                name="destination-guard-dns",
                daemon=True,
            ).start()
    if pending.done.wait(DNS_TIMEOUT_SECONDS):
        return pending.result
    logger.warning("Destination guard: DNS lookup timed out (host=%s)", host)
    with _dns_lock:
        # Until the lookup finishes and caches its real answer, remember the
        # timeout, so callers in the meantime do not each wait again.
        if host not in _dns_cache or _dns_cache[host][0] <= time.monotonic():
            _cache(host, None)
    return None


# --------------------------------------------------------------------------- #
# Parsing: every kind is reduced to the endpoints it would connect to
# --------------------------------------------------------------------------- #


def _as_port(value: Any) -> int | None:
    try:
        port = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return port if 0 < port < 65536 else None


def _with_port(endpoints: list[_Endpoint], port: int | None) -> list[_Endpoint]:
    return [e if e.port is not None else _Endpoint(e.host, port) for e in endpoints]


def _host_and_port(value: str) -> _Endpoint:
    """``host``, ``host:port``, ``[v6]`` or ``[v6]:port``; a bare v6 literal."""
    v = value.strip()
    if v.startswith("["):
        inner, _, rest = v[1:].partition("]")
        port_part = rest[1:] if rest.startswith(":") else ""
        if rest and not rest.startswith(":"):
            raise _Unparseable(REFUSED_UNPARSEABLE)
        return _Endpoint(inner, _as_port(port_part))
    if v.count(":") == 1:
        host, _, port_part = v.partition(":")
        return _Endpoint(host, _as_port(port_part))
    return _Endpoint(v, None)


def _host_endpoints(value: str) -> list[_Endpoint]:
    """Endpoints in a ``host``/``server`` field, in the forms drivers accept."""
    v = value.strip()
    if "://" in v:
        # A URL pasted into a host field is judged by the host in it.
        return _url_endpoints(v)
    lowered = v.lower()
    if lowered.startswith(_MSSQL_OTHER_PREFIXES):
        raise _Unparseable(REFUSED_UNSUPPORTED_TRANSPORT)
    for prefix in _MSSQL_TCP_PREFIXES:
        if lowered.startswith(prefix):
            v = v[len(prefix) :]
            break
    port = None
    if "," in v:  # MSSQL: host,1433
        v, _, port_part = v.partition(",")
        port = _as_port(port_part)
    if "\\" in v:  # MSSQL named instance: host\INSTANCE
        v = v.split("\\", 1)[0]
    endpoint = _host_and_port(v)
    return [_Endpoint(endpoint.host, port or endpoint.port)]


def _url_endpoints(value: str) -> list[_Endpoint]:
    """The host a URL connects to, as both ``urlparse`` and urllib3 read it.

    Where the two parsers disagree on the host (credentials containing ``@``
    and similar confusions) or cannot parse it, the host approved would not be
    the host dialled, so the URL is refused.
    """
    v = value.strip()
    target = v if "://" in v else f"//{v}"
    try:
        parsed = urlparse(target)
        host = parsed.hostname
        port = parsed.port
        transport_host = parse_url(target).host
    except (ValueError, LocationParseError) as e:
        raise _Unparseable(REFUSED_UNPARSEABLE) from e
    if _normalize_host(host) != _normalize_host(transport_host):
        raise _Unparseable(REFUSED_PARSER_DISAGREEMENT)
    if port is None:
        port = _DEFAULT_PORTS.get(parsed.scheme.lower())
    return [_Endpoint(host or "", port)]


def _aligned(values: list[str], count: int) -> list[str]:
    """Pair a port list with a host list the way libpq does.

    One value applies to every host; otherwise the lists pair up by position.
    """
    if len(values) == 1:
        return values * count
    if len(values) == count:
        return values
    return [""] * count


def _pg_endpoints(value: str) -> list[_Endpoint]:
    """Every endpoint libpq could connect to for a connection string."""
    v = value.strip()
    scheme = _PG_URL_RE.match(v)
    if scheme:
        hosts, ports, params = _pg_url_parts(v[scheme.end() :])
        # Query parameters are connection options like any other: a ``host``
        # there adds to the hosts, a ``port`` there replaces the port list.
        hosts += [h for h in params.get("host", "").split(",") if h]
        if params.get("port"):
            ports = params["port"].split(",")
        addrs = [a for a in params.get("hostaddr", "").split(",") if a]
    else:
        pairs = {k.lower(): val.strip("'") for k, val in _PG_KEYVALUE_RE.findall(v)}
        if not pairs:
            raise _Unparseable(REFUSED_UNPARSEABLE)
        hosts = [h for h in pairs.get("host", "").split(",") if h]
        addrs = [a for a in pairs.get("hostaddr", "").split(",") if a]
        ports = pairs.get("port", "").split(",") if pairs.get("port") else []
    if not hosts and not addrs:
        # No host: libpq connects to the local Unix socket.
        raise _Unparseable(REFUSED_EMPTY_HOST)
    count = max(len(hosts), len(addrs))
    port_list = _aligned(ports, count) if ports else [""] * count
    endpoints = []
    # port_list is as long as the longer of hosts and addrs, so the shorter
    # one stops early by design.
    pairs = [*zip(hosts, port_list, strict=False), *zip(addrs, port_list, strict=False)]
    for target, port in pairs:
        target = target.strip()
        if target.startswith(("/", "@")):
            raise _Unparseable(REFUSED_UNIX_SOCKET)
        endpoints.append(_Endpoint(target, _as_port(port)))
    return endpoints


def _pg_url_parts(rest: str) -> tuple[list[str], list[str], dict[str, str]]:
    """Split the part of a libpq URL after ``scheme://`` the way libpq does.

    libpq looks for the user part by scanning to the first ``@`` or ``/``
    (``?`` does not stop it), then ends the host list at the first ``/`` or
    ``?``; ``#`` is not special anywhere. ``urlparse`` splits at the last ``@``
    and stops at ``#`` and ``?``, so it can approve a host libpq never dials.
    """
    user_end = re.search(r"[@/]", rest)
    if user_end and user_end.group() == "@":
        rest = rest[user_end.end() :]
    host_end = re.search(r"[/?]", rest)
    end = host_end.start() if host_end else len(rest)
    authority, tail = rest[:end], rest[end:]
    hosts: list[str] = []
    ports: list[str] = []
    for part in authority.split(","):
        if not part:
            continue
        # Split host from port first and decode the host after, as libpq does:
        # an encoded ``%3A`` is part of the host, not a port separator. That
        # decoding is how a socket directory is written (``%2Fvar%2Frun``).
        endpoint = _host_and_port(part)
        hosts.append(unquote(endpoint.host))
        ports.append(str(endpoint.port or ""))
    params: dict[str, str] = {}
    if "?" in tail:
        for pair in tail.split("?", 1)[1].split("&"):
            key, _, val = pair.partition("=")
            params[unquote(key).lower()] = unquote(val)
    if not any(ports):
        ports = []
    return hosts, ports, params


def _oracle_endpoints(value: str) -> list[_Endpoint]:
    v = value.strip()
    # python-oracledb accepts ``user/password@`` in front of either form.
    if v.count("@") > 1:
        raise _Unparseable(REFUSED_UNPARSEABLE)
    v = v.rpartition("@")[2].strip()
    if v.startswith("("):
        hosts = [h.strip("\"' ") for _, h in _ORACLE_ADDRESS_RE.findall(v)]
        if not hosts:
            raise _Unparseable(REFUSED_EMPTY_HOST)
        return [_Endpoint(h, None) for h in hosts]
    stripped = _ORACLE_PROTOCOL_RE.sub("", v).removeprefix("//")
    address, _, rest = stripped.partition("/")
    address, _, query = address.partition("?")
    if not rest and not query and not re.search(r"[:;,\[]", address):
        # A name with no port, service or second host: the connector always
        # passes a config_dir, so python-oracledb may resolve it as a tnsnames
        # alias (dotted or not) to a host the guard never sees.
        raise _Unparseable(REFUSED_ORACLE_ALIAS)
    endpoints = [_host_and_port(p) for p in re.split(r"[;,]", address) if p.strip()]
    # Easy Connect Plus parameters: an HTTPS proxy is dialled instead of the
    # database, so it is a destination too.
    params: dict[str, str] = {}
    for pair in (query or rest.partition("?")[2]).split("&"):
        key, _, val = pair.partition("=")
        if key.strip():
            params[key.strip().lower()] = unquote(val).strip()
    if params.get("https_proxy"):
        port = _as_port(params.get("https_proxy_port"))
        endpoints.append(_Endpoint(params["https_proxy"], port))
    return endpoints


_ENDPOINT_PARSERS: dict[DestinationKind, Callable[[str], list[_Endpoint]]] = {
    DestinationKind.URL: _url_endpoints,
    DestinationKind.HOST: _host_endpoints,
    DestinationKind.PG_DSN: _pg_endpoints,
    DestinationKind.ORACLE_DSN: _oracle_endpoints,
}


# --------------------------------------------------------------------------- #
# Checking
# --------------------------------------------------------------------------- #


def _is_valid_host(host: str) -> bool:
    return _as_ip(host) is not None or bool(_HOST_NAME_RE.match(host))


def _is_trusted(endpoint: _Endpoint, trusted: frozenset[_Endpoint]) -> bool:
    # Both ports must be known and equal. A port missing on either side means
    # a driver default the guard cannot see, so it is never a match.
    if endpoint.port is None:
        return False
    host = _normalize_host(endpoint.host)
    return any(
        _normalize_host(t.host) == host and t.port == endpoint.port for t in trusted
    )


def _endpoint_refusal(endpoint: _Endpoint, allowed, trusted, resolver) -> str | None:
    host = _normalize_host(endpoint.host)
    if not host:
        return REFUSED_EMPTY_HOST
    if not _is_valid_host(host):
        return REFUSED_UNPARSEABLE
    if host in allowed or _is_trusted(endpoint, trusted):
        return None
    loopback_name = host == "localhost" or host.endswith(".localhost")
    if resolver is None and _as_ip(host) is None and not loopback_name:
        # Look up here rather than inside host_refusal, so a timeout can be
        # told apart from a name that does not exist.
        addrs = _lookup(host)
        if addrs is None:
            return REFUSED_DNS_TIMEOUT
        resolver = lambda _h, _a=addrs: set(_a)  # noqa: E731
    reason = host_refusal(host, resolver=resolver)
    return None if reason == UNRESOLVABLE else reason


def find_refusals(
    settings: Mapping[str, Any],
    declarations: Mapping[str, DestinationKind],
    resolver: Callable[[str], set[str]] | None = None,
) -> list[DestinationRefusal]:
    """Every declared destination in ``settings`` that may not be dialled.

    Only fields present with a non-empty string value are judged; a field left
    unset uses the library's default destination, which is not tenant-chosen.
    ``resolver`` replaces the bounded, cached lookup (tests use it).
    """
    allowed = _allowed_hosts()
    trusted = _trusted_endpoints()
    sibling_port = _as_port(settings.get("port"))
    refusals: list[DestinationRefusal] = []

    for field, kind in declarations.items():
        value = settings.get(field)
        if not isinstance(value, str) or not value.strip():
            continue
        kind = DestinationKind(kind)

        if kind is DestinationKind.GCP_CREDENTIALS:
            continue
        if kind is DestinationKind.HOST_FRAGMENT:
            v = value.strip()
            if len(v) > _HOST_FRAGMENT_MAX or not _HOST_FRAGMENT_RE.match(v):
                refusals.append(DestinationRefusal(field, kind, REFUSED_HOST_FRAGMENT))
            continue

        try:
            endpoints = _ENDPOINT_PARSERS[kind](value)
        except _Unparseable as e:
            refusals.append(DestinationRefusal(field, kind, e.reason))
            continue
        if kind is DestinationKind.HOST:
            endpoints = _with_port(endpoints, sibling_port)
        if not endpoints:
            refusals.append(DestinationRefusal(field, kind, REFUSED_EMPTY_HOST))
            continue

        for endpoint in endpoints:
            reason = _endpoint_refusal(endpoint, allowed, trusted, resolver)
            if reason is not None:
                host = _normalize_host(endpoint.host)
                refusals.append(DestinationRefusal(field, kind, reason, host))
                break  # one refusal per field is enough to act on
    return refusals


def guard_destinations(
    settings: Mapping[str, Any],
    declarations: Mapping[str, DestinationKind],
    *,
    subject: str,
    context: Mapping[str, Any] | None = None,
) -> None:
    """Apply the configured mode to the destinations in ``settings``.

    ``subject`` names what is being checked in logs, e.g. ``adapter
    qdrant|41f6...``; ``context`` adds identifiers such as the organization
    and instance id. In ``enforce`` mode a refusal raises
    :class:`DestinationRefusedError`; in ``report`` mode it is only logged.
    """
    mode = current_mode()
    if mode is Mode.OFF or not declarations:
        return
    try:
        refusals = find_refusals(settings, declarations)
    except Exception:
        if mode is Mode.ENFORCE:
            raise
        # Report mode promises never to block; a guard bug must not either.
        logger.exception("Destination guard failed on %s; nothing was blocked", subject)
        return
    if not refusals:
        return
    verdict = "refused" if mode is Mode.ENFORCE else "would refuse (report-only)"
    extra = " ".join(f"{k}={v}" for k, v in (context or {}).items())
    for r in refusals:
        logger.warning(
            "Destination guard %s %s: field=%s kind=%s reason=%s host=%s %s",
            verdict,
            subject,
            r.field,
            r.kind.value,
            r.reason,
            r.host or "-",
            extra,
        )
    if mode is Mode.ENFORCE:
        raise DestinationRefusedError(refusals)


__all__ = [
    "ALLOWED_HOSTS_ENV",
    "MODE_ENV",
    "PLATFORM_CONFIG_ENVS",
    "REFUSED_DNS_TIMEOUT",
    "REFUSED_HOST_FRAGMENT",
    "REFUSED_INTERNAL_LITERAL",
    "REFUSED_ORACLE_ALIAS",
    "REFUSED_UNIX_SOCKET",
    "REFUSED_UNSUPPORTED_TRANSPORT",
    "DestinationKind",
    "DestinationRefusal",
    "DestinationRefusedError",
    "Mode",
    "current_mode",
    "find_refusals",
    "guard_destinations",
]
