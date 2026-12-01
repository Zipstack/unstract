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

Settings, read from the environment on every call:

``DESTINATION_GUARD_MODE``
    ``off`` (the default): nothing is checked and nothing is resolved, so
    docker-compose and on-prem installs, whose adapters routinely point at
    Ollama, MinIO or a database on a private address, behave exactly as before.
    ``report``: every refusal is logged and nothing is blocked; the rollout
    step that shows what enforcement would break. ``enforce``: a refusal raises
    :class:`DestinationRefusedError`. Any other value is treated as ``report``
    and logged as an error, so a typo neither breaks tenants nor goes unseen.

``DESTINATION_GUARD_ALLOWED_HOSTS``
    Comma-separated exact host names (case-insensitive, no wildcards, ports or
    ranges) that are exempt from the address check: in-cluster services that
    tenants are meant to reach. An allowlisted name is not resolved.

Platform-provided adapters are trusted by destination: a host (and port, where
both sides name one) taken from the ``FRICTION_LESS_*`` and ``PUBLIC_*``
adapter configs in the environment is exempt. Trusting the destination rather
than the adapter's ``is_friction_less`` flag keeps adapters that were copied
from a platform config, or reach the check without the flag, working.

Ceilings: the check resolves a name and the client library resolves it again
when it connects, and LiteLLM and the OpenAI SDK follow redirects. Neither a
name re-resolved inward in between nor a redirect to an internal address is
caught here; the control for both is an egress NetworkPolicy on the pods. A
name that does not resolve is not refused: the connection fails on its own,
and refusing it would turn a transient DNS failure into a configuration error.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from urllib3.exceptions import LocationParseError
from urllib3.util import parse_url

from unstract.core.network.ssrf import (
    REFUSED_EMPTY_HOST,
    REFUSED_INTERNAL_LITERAL,
    REFUSED_PARSER_DISAGREEMENT,
    REFUSED_UNPARSEABLE,
    UNRESOLVABLE,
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

# Lookups are bounded: ``socket.getaddrinfo`` honours no timeout, and this runs
# on request threads and in workers. A lookup that times out counts as
# unresolvable. Answers are cached briefly, because the run-time check repeats
# for every adapter construction.
DNS_TIMEOUT_SECONDS = 2.0
DNS_CACHE_TTL_SECONDS = 60.0
_DNS_CACHE_MAX = 1024

# A label run spliced into a provider hostname: a Bedrock region, a Vertex
# location, a Snowflake account (``xy12345.us-east-2.aws``, ``org-account_1``),
# an Azure Storage account. Dots join labels; anything that could end the host
# or start a port, path, userinfo or fragment is refused.
_HOST_FRAGMENT_RE = re.compile(r"\A[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\Z")
_HOST_FRAGMENT_MAX = 253

# libpq key=value pairs: ``key = value`` or ``key = 'quoted \' value'``.
_PG_KEYVALUE_RE = re.compile(r"(\w+)\s*=\s*('(?:[^'\\]|\\.)*'|\S+)")
_PG_URL_RE = re.compile(r"\Apostgres(?:ql)?://", re.IGNORECASE)
_ORACLE_HOST_RE = re.compile(r"\(\s*HOST\s*=\s*([^)\s]+)\s*\)", re.IGNORECASE)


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
    Connect ``[tcp[s]://]host[,host][:port][/service]``. A bare alias is
    refused: it resolves through a tnsnames file the tenant does not control."""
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


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #


def current_mode() -> Mode:
    raw = os.environ.get(MODE_ENV, "").strip().lower()
    if not raw:
        return Mode.OFF
    try:
        return Mode(raw)
    except ValueError:
        logger.error(
            "%s=%r is not one of off, report, enforce; treating it as report",
            MODE_ENV,
            raw,
        )
        return Mode.REPORT


def _allowed_hosts() -> frozenset[str]:
    raw = os.environ.get(ALLOWED_HOSTS_ENV, "")
    return frozenset(
        host for host in (_normalize_host(h) for h in raw.split(",")) if host
    )


@dataclass(frozen=True)
class _Endpoint:
    host: str
    port: int | None


def _trusted_endpoints() -> frozenset[_Endpoint]:
    """Destinations named by the platform-provided adapter configs."""
    found: set[_Endpoint] = set()
    for env in PLATFORM_CONFIG_ENVS:
        raw = os.environ.get(env)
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
            found.update(_endpoints_in(metadata))
    return frozenset(found)


def _endpoints_in(metadata: Mapping[str, Any]) -> set[_Endpoint]:
    """Every host:port a platform config names, whatever its field is called."""
    port = _as_port(metadata.get("port"))
    endpoints: set[_Endpoint] = set()
    for key, value in metadata.items():
        if not isinstance(value, str) or not value.strip():
            continue
        if key in ("host", "server"):
            endpoints.update(_with_port(_split_host(value), port))
        elif key == "connection_url":
            endpoints.update(_pg_endpoints(value))
        elif "://" in value:
            endpoints.update(_url_endpoints(value, strict=False))
    return endpoints


# --------------------------------------------------------------------------- #
# DNS
# --------------------------------------------------------------------------- #

_dns_lock = threading.Lock()
_dns_cache: dict[str, tuple[float, frozenset[str]]] = {}
_dns_pool: ThreadPoolExecutor | None = None


def _bounded_resolve(host: str) -> set[str]:
    """``ssrf._resolve`` with a timeout and a short positive cache."""
    global _dns_pool
    now = time.monotonic()
    with _dns_lock:
        hit = _dns_cache.get(host)
        if hit and hit[0] > now:
            return set(hit[1])
        if _dns_pool is None:
            _dns_pool = ThreadPoolExecutor(
                max_workers=4, thread_name_prefix="destination-guard-dns"
            )
        pool = _dns_pool
    try:
        addrs = pool.submit(_resolve, host).result(timeout=DNS_TIMEOUT_SECONDS)
    except FutureTimeoutError:
        logger.warning("Destination guard: DNS lookup timed out (host=%s)", host)
        return set()
    if addrs:
        with _dns_lock:
            if len(_dns_cache) >= _DNS_CACHE_MAX:
                _dns_cache.clear()
            _dns_cache[host] = (now + DNS_CACHE_TTL_SECONDS, frozenset(addrs))
    return set(addrs)


# --------------------------------------------------------------------------- #
# Parsing: every kind is reduced to the endpoints it would connect to
# --------------------------------------------------------------------------- #


def _as_port(value: Any) -> int | None:
    try:
        port = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return port if 0 < port < 65536 else None


def _with_port(endpoints: Iterable[_Endpoint], port: int | None) -> set[_Endpoint]:
    return {e if e.port is not None else _Endpoint(e.host, port) for e in endpoints}


def _split_host(value: str) -> list[_Endpoint]:
    """Endpoints in a ``host`` field, in the forms drivers accept."""
    v = value.strip()
    if "://" in v:
        # A URL pasted into a host field; the driver will not parse it, but the
        # host in it is still the one worth judging.
        return _url_endpoints(v, strict=False)
    if v.lower().startswith("tcp:"):  # MSSQL: tcp:host,1433
        v = v[4:]
    port = None
    if "," in v:  # MSSQL: host,1433
        v, _, port_part = v.partition(",")
        port = _as_port(port_part)
    if "\\" in v:  # MSSQL named instance: host\INSTANCE
        v = v.split("\\", 1)[0]
    if v.startswith("["):  # [IPv6] or [IPv6]:port
        inner, _, rest = v[1:].partition("]")
        return [_Endpoint(inner, port or _as_port(rest.lstrip(":")))]
    if v.count(":") == 1:
        v, _, port_part = v.partition(":")
        port = port or _as_port(port_part)
    return [_Endpoint(v, port)]


def _url_endpoints(value: str, strict: bool = True) -> list[_Endpoint]:
    """The host a URL connects to, as both ``urlparse`` and urllib3 read it.

    Raises ``_Unparseable`` where ``strict`` and the two parsers disagree on the
    host (credentials containing ``@`` and similar confusions) or cannot parse
    it: the host approved would then not be the host dialled.
    """
    v = value.strip()
    target = v if "://" in v else f"//{v}"
    try:
        parsed = urlparse(target)
        host = parsed.hostname
        port = parsed.port
    except ValueError as e:
        if strict:
            raise _Unparseable(REFUSED_UNPARSEABLE) from e
        return []
    try:
        transport_host = parse_url(target).host
    except LocationParseError as e:
        if strict:
            raise _Unparseable(REFUSED_UNPARSEABLE) from e
        return []
    if _normalize_host(host) != _normalize_host(transport_host):
        if strict:
            raise _Unparseable(REFUSED_PARSER_DISAGREEMENT)
        return []
    return [_Endpoint(host or "", port)]


def _pg_endpoints(value: str) -> list[_Endpoint]:
    """Every host libpq could connect to for a connection string."""
    v = value.strip()
    hosts: list[str] = []
    addrs: list[str] = []
    ports: list[str] = []
    if _PG_URL_RE.match(v):
        try:
            parsed = urlparse(v)
        except ValueError as e:
            raise _Unparseable(REFUSED_UNPARSEABLE) from e
        # libpq percent-decodes the host list, which is how a socket directory
        # (``%2Fvar%2Frun%2Fpostgresql``) is written in URL form.
        netloc = parsed.netloc.rsplit("@", 1)[-1]
        for part in filter(None, netloc.split(",")):
            endpoint = _split_host(unquote(part))[0]
            hosts.append(endpoint.host)
            ports.append(str(endpoint.port or ""))
        query = parse_qs(parsed.query)
        hosts.extend(h for q in query.get("host", []) for h in q.split(","))
        addrs.extend(a for q in query.get("hostaddr", []) for a in q.split(","))
    else:
        pairs = {k.lower(): val.strip("'") for k, val in _PG_KEYVALUE_RE.findall(v)}
        if not pairs:
            raise _Unparseable(REFUSED_UNPARSEABLE)
        hosts.extend(filter(None, pairs.get("host", "").split(",")))
        addrs.extend(filter(None, pairs.get("hostaddr", "").split(",")))
        ports.extend(pairs.get("port", "").split(","))
    if not hosts and not addrs:
        # No host: libpq connects to the local Unix socket.
        raise _Unparseable(REFUSED_EMPTY_HOST)
    port = _as_port(ports[0]) if len(set(ports)) == 1 and ports else None
    endpoints = []
    for host in hosts + addrs:
        if host.startswith("/") or host.startswith("@"):
            raise _Unparseable(REFUSED_UNIX_SOCKET)
        endpoints.append(_Endpoint(host, port))
    return endpoints


def _oracle_endpoints(value: str) -> list[_Endpoint]:
    v = value.strip()
    if v.startswith("("):
        hosts = _ORACLE_HOST_RE.findall(v)
        if not hosts:
            raise _Unparseable(REFUSED_EMPTY_HOST)
        return [_Endpoint(h, None) for h in hosts]
    stripped = re.sub(r"\A[a-z]+://", "", v, flags=re.IGNORECASE)
    if "/" not in stripped and ":" not in stripped:
        raise _Unparseable(REFUSED_ORACLE_ALIAS)
    address = stripped.split("/", 1)[0]
    return [e for part in address.split(",") if part for e in _split_host(part)]


class _Unparseable(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


_ENDPOINT_PARSERS: dict[DestinationKind, Callable[[str], list[_Endpoint]]] = {
    DestinationKind.URL: _url_endpoints,
    DestinationKind.HOST: _split_host,
    DestinationKind.PG_DSN: _pg_endpoints,
    DestinationKind.ORACLE_DSN: _oracle_endpoints,
}


# --------------------------------------------------------------------------- #
# Checking
# --------------------------------------------------------------------------- #


def _is_trusted(endpoint: _Endpoint, trusted: frozenset[_Endpoint]) -> bool:
    host = _normalize_host(endpoint.host)
    return any(
        t.host
        and _normalize_host(t.host) == host
        and (t.port is None or endpoint.port is None or t.port == endpoint.port)
        for t in trusted
    )


def find_refusals(
    settings: Mapping[str, Any],
    declarations: Mapping[str, DestinationKind],
    resolver: Callable[[str], set[str]] | None = None,
) -> list[DestinationRefusal]:
    """Every declared destination in ``settings`` that may not be dialled.

    Only fields present with a non-empty string value are judged; a field left
    unset uses the library's default destination, which is not tenant-chosen.
    A name that does not resolve is not a refusal (see the module docstring).
    """
    resolve = resolver or _bounded_resolve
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
            endpoints = list(_with_port(endpoints, sibling_port))
        if not endpoints:
            refusals.append(DestinationRefusal(field, kind, REFUSED_EMPTY_HOST))
            continue

        for endpoint in endpoints:
            host = _normalize_host(endpoint.host)
            if host in allowed or _is_trusted(endpoint, trusted):
                continue
            reason = host_refusal(host, resolver=resolve)
            if reason is None or reason == UNRESOLVABLE:
                continue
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
    refusals = find_refusals(settings, declarations)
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
    "REFUSED_HOST_FRAGMENT",
    "REFUSED_INTERNAL_LITERAL",
    "REFUSED_ORACLE_ALIAS",
    "REFUSED_UNIX_SOCKET",
    "DestinationKind",
    "DestinationRefusal",
    "DestinationRefusedError",
    "Mode",
    "current_mode",
    "find_refusals",
    "guard_destinations",
]
