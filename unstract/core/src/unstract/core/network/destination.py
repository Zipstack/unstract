"""Egress guard for the destinations tenants configure on adapters and connectors.

An LLM ``api_base``, a vector DB ``url``, a database ``host`` or DSN, an account
name spliced into a provider hostname: each is a place the platform will
connect to on a tenant's say-so. In a deployment serving untrusted tenants, one
that points inward (a private range, loopback, the metadata server) turns the
platform into a proxy into its own network. This module decides, per declared
field, whether a configured destination may be dialled.

Each adapter and connector type declares which of its settings are
destinations and of what kind (:class:`DestinationKind`), and, where the driver
dials a default when the setting is empty, what that default is
(:class:`EmptyMeans`). The check points call :func:`guard_destinations` with
the settings and those declarations. The host-level rules are
``ssrf.host_refusal``, shared with the webhook guard.

Refused in every mode: link-local addresses (``169.254.0.0/16``, ``fe80::/10``)
and cloud metadata services (``fd00:ec2::254``, ``100.100.100.200``,
``metadata.google.internal``, ``metadata.goog``), which almost no adapter or
connector has a reason to use. See "Outside ``enforce``" below.
``DESTINATION_GUARD_MODE`` decides about everything else.

Settings, read from the environment:

``DESTINATION_GUARD_MODE``
    ``off`` (the default): only the destinations above are refused, so
    docker-compose and on-prem installs, whose adapters routinely point at
    Ollama, MinIO or a database on localhost, a private address or a container
    name, keep working. ``report``: as ``off``, and everything ``enforce``
    would refuse is logged but not blocked; the rollout step that shows what
    enforcement would break. It does the same lookups as ``enforce``, so it
    adds the same latency (bounded as below) to the calls it guards.
    ``enforce``: any refusal raises :class:`DestinationRefusedError`.
    Any other value is treated as ``report`` and logged once as an error, so a
    typo neither breaks tenants nor goes unseen.

``DESTINATION_GUARD_ALLOWED_HOSTS``
    Comma-separated exact host names (case-insensitive, no wildcards, ports or
    ranges) that are exempt from the address check: in-cluster services that
    tenants are meant to reach. An allowlisted name is not resolved. It applies
    in every mode, so it is also how an install that does need a link-local
    host (Podman's ``host.containers.internal`` can be one) allows it.

Outside ``enforce``, a check must not break a setup that works, so it refuses
only what it can tell is link-local or metadata. Names are looked up, because a
name can point at such an address as well as a literal can, but a lookup that
fails, times out or finds nothing lets the name through. A value the guard
cannot read is let through too, unless one of those addresses or names is
written in it; names in such a value are not looked up, as it may hold a
credential. Where only part of a connection string is a host (a socket path
beside one), the hosts that can be read are checked. A host that is not ASCII
is checked in the form IDNA maps it to. A field naming more than
``MAX_HOSTS_PER_FIELD`` host and port pairs is refused here too, so the check is
bounded. An error in the guard itself is logged and blocks nothing. Google
credentials and directories on the server are not judged. The ceilings
described at the end apply in every mode.

The rest of this description is about ``enforce``, and what ``report`` logs.

Platform-provided adapters are trusted by destination: a host and port taken
from the ``FRICTION_LESS_*`` and ``PUBLIC_*`` adapter configs in the
environment is exempt. Trusting the destination rather than the adapter's
``is_friction_less`` flag keeps adapters that were copied from a platform
config, or reach the check without the flag, working. Both ports must be known
and equal: a tenant cannot reach another port on a trusted host. It also means
a tenant may point its own adapter at a platform endpoint; that is accepted
because each one is either public anyway or demands its own credentials (the
platform vector DB), so reaching it gives a tenant nothing it could not use
through the platform adapter.

Each kind is parsed the way its driver parses it (libpq's URL and key=value
rules, not ``urlparse``'s), and a host that is neither an address nor a valid
name is refused: a string the guard cannot read is not one it can vouch for.
So is any text after a host that is not a valid port, which a driver may read
as another host or option. Local transports (Unix sockets, MSSQL named pipes
and shared memory, Oracle IPC) and DNS-discovery URL schemes (``*+srv``) are
refused outright. A host that is not ASCII is refused for every kind:
clients encode one differently from the guard (IDNA 2003 against 2008, so
``faß`` is dialled as ``fass``), and its ``xn--`` form is accepted instead.
A field naming more than ``MAX_HOSTS_PER_FIELD`` distinct host and port pairs
is refused, so one value cannot make a check do unbounded work.

DNS: a lookup that times out or fails (SERVFAIL, an unreachable resolver) is
refused, so a resolver the tenant can slow down or break cannot be used to skip
the check, and one check waits on DNS for at most
``DNS_CHECK_BUDGET_SECONDS`` in total however many hosts it names. A failed
lookup that failed quickly is retried once, which absorbs a brief resolver
error but not a server that always fails; one that failed slowly is not, so a
stalling nameserver does not hold a lookup slot for two full resolver timeouts. A name with no addresses (NXDOMAIN,
NODATA) is refused too: a tenant who runs the zone could answer that to the
guard and an internal address to the driver, and with no address checked there
is nothing to pin the connection to. A refusal caused by the lookup itself,
not the destination, raises an error marked ``retryable`` whose message asks
the user to try again.

Lookups in flight are capped per tenant and overall, per process (one gunicorn
worker or Celery child). One tenant flooding the resolver only slows its own
checks; enough tenants doing it together can fill the overall cap, and then
every uncached lookup in that process is refused as a timeout until theirs
expire. That fails closed. Answers are shared across tenants and cached for
``DNS_CACHE_TTL_SECONDS``, so one public answer approves a name for every check
in the process for that long. Failures, timeouts and names with no addresses
are cached per tenant, so one tenant's broken zone does not refuse a name for
the others.

Ceilings: the check resolves a name and the client library resolves it again
when it connects, and LiteLLM and the OpenAI SDK follow redirects. Neither a
name re-resolved inward in between nor a redirect to an internal address is
caught here, and nothing in OSS or on-prem deployments closes either. For the
platform's own HTTP calls the fix is to connect to the addresses that were
checked (``ssrf.checked_addresses``; extending it to these sinks is UN-4719).
Redirects inside LiteLLM or the OpenAI SDK, and the lookups database drivers do
when they connect, remain a known gap. Unstract Cloud can add an egress
NetworkPolicy as a backstop for them (off by default in the chart); it is not
the control, and OSS and on-prem deployments do not have it.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import socket
import stringprep
import threading
import time
import unicodedata
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from typing import Any
from urllib.parse import unquote, urlparse

from urllib3.exceptions import LocationParseError
from urllib3.util import parse_url

from unstract.core.network.ssrf import (
    _EMBEDS_IPV4,
    REFUSED_EMPTY_HOST,
    REFUSED_INTERNAL_LITERAL,
    REFUSED_NON_PUBLIC,
    REFUSED_PARSER_DISAGREEMENT,
    REFUSED_UNPARSEABLE,
    UNRESOLVABLE,
    _as_ip,
    _normalize_host,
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
# The fields of a platform config that can name a destination.
_PLATFORM_URL_KEYS = frozenset(
    {"url", "base_url", "api_base", "azure_endpoint", "uri", "endpoint_url"}
)

# Refusal reasons this module adds to the ones in ``ssrf``.
REFUSED_UNIX_SOCKET = "unix-socket"
REFUSED_ORACLE_ALIAS = "unresolved-alias"
REFUSED_HOST_FRAGMENT = "invalid-host-fragment"
REFUSED_UNSUPPORTED_TRANSPORT = "unsupported-transport"
REFUSED_DNS_TIMEOUT = "dns-timeout"
REFUSED_DNS_FAILURE = "dns-failure"
REFUSED_CREDENTIAL_TYPE = "unsupported-credential-type"
REFUSED_CREDENTIAL_FORMAT = "unsupported-credential-format"
REFUSED_NONEXISTENT = "nonexistent-name"
REFUSED_TOO_MANY_HOSTS = "too-many-hosts"
REFUSED_SERVER_PATH = "server-path"
# Refused whatever the mode is.
REFUSED_LINK_LOCAL_OR_METADATA = "link-local-or-metadata"
# Reasons that say the check could not be completed, not that the destination
# is wrong. A retry may pass, so the user is told to retry, not to change it.
TRANSIENT_REASONS = frozenset({REFUSED_DNS_TIMEOUT, REFUSED_DNS_FAILURE})
# Reasons that say the destination is an internal address. Every other
# non-transient reason says the value is in a form the guard does not accept.
ADDRESS_REASONS = frozenset({REFUSED_NON_PUBLIC, REFUSED_INTERNAL_LITERAL})

# ``socket.getaddrinfo`` honours no timeout, and this runs on request threads
# and in workers, so each lookup runs in its own thread and is waited on for at
# most DNS_TIMEOUT_SECONDS, and one check for at most DNS_CHECK_BUDGET_SECONDS
# in all. Answers are cached, because the run-time check repeats for every
# adapter construction; failures and timeouts are cached for less, so a
# recovered resolver is noticed soon. A lookup the caller gave up on still
# holds its slot until the OS resolver gives up, so the slots are capped per
# tenant as well as overall.
DNS_TIMEOUT_SECONDS = 2.0
DNS_CHECK_BUDGET_SECONDS = 5.0
DNS_CACHE_TTL_SECONDS = 60.0
DNS_FAILURE_TTL_SECONDS = 10.0
_DNS_MAX_INFLIGHT = 1024
_DNS_MAX_INFLIGHT_PER_TENANT = 32
_DNS_MAX_INFLIGHT_UNATTRIBUTED = 64
_DNS_CACHE_MAX = 4096
# Distinct (host, port) pairs one field may name; counting pairs, not hosts,
# keeps one host with many ports from costing a check each. Real host lists (a libpq failover list, an
# Oracle ADDRESS_LIST) name a handful; each host costs a check, and an address
# literal costs CPU without touching the DNS budget.
MAX_HOSTS_PER_FIELD = 32
# A failed lookup is retried only if it failed within this long: a resolver
# error that quick is likely brief, while a slow one is the OS resolver's own
# timeout, and retrying it would hold the slot that long again.
_DNS_RETRY_WITHIN_SECONDS = 0.5

# What is refused in every mode. These are registry entries and documented
# provider endpoints, not deployment addresses.
_ALWAYS_REFUSED_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),  # NOSONAR - IPv4 link-local (RFC 3927)
    ipaddress.ip_network("fe80::/10"),  # NOSONAR - IPv6 link-local (RFC 4291)
    ipaddress.ip_network("fd00:ec2::254/128"),  # NOSONAR - AWS metadata over IPv6
    ipaddress.ip_network("100.100.100.200/32"),  # NOSONAR - Alibaba Cloud metadata
)
_ALWAYS_REFUSED_NAMES = frozenset({"metadata.google.internal", "metadata.goog"})
# What separates hosts from the text around them in a value that does not parse.
_NOT_HOST_CHARS_RE = re.compile(r"[^0-9A-Za-z._:-]+")

# What ``urllib.parse`` drops from a URL: these anywhere, and control characters
# and spaces at the ends.
_URL_DROPPED = str.maketrans("", "", "\t\r\n")
_URL_STRIPPED = "".join(map(chr, range(0x21)))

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

_PG_URL_RE = re.compile(r"\Apostgres(?:ql)?://", re.IGNORECASE)
# Every address an Oracle descriptor makes the driver dial: the database hosts,
# and the HTTPS proxy it connects through instead when one is named. The value
# is captured whole and trimmed by the caller: whitespace patterns on both sides
# of a lazy capture backtrack polynomially on a long unclosed run of spaces.
_ORACLE_ADDRESS_RE = re.compile(r"\(\s*(HOST|HTTPS_PROXY)\s*=([^()]*)\)", re.IGNORECASE)
_ORACLE_DESCRIPTOR_PROTOCOL_RE = re.compile(r"\(\s*PROTOCOL\s*=([^()]*)\)", re.IGNORECASE)
_ORACLE_NETWORK_PROTOCOLS = frozenset({"tcp", "tcps"})
_URL_SCHEME_RE = re.compile(r"\A[a-z][a-z0-9+.-]*://", re.IGNORECASE)
# A Unix-socket URL, with or without ``//``: ``unix:/path`` (gRPC, pymilvus),
# ``unix-abstract:name``, ``http+unix://``.
_UNIX_URL_RE = re.compile(
    r"\A(?:[a-z0-9.-]+\+)?unix(?:-abstract)?(?:\+[a-z0-9.-]+)?:", re.IGNORECASE
)
# The only Google credential type accepted. The others make google-auth fetch
# a URL or read a file the JSON names (external_account's credential_source,
# impersonated_service_account's source credentials), or are a person's
# refresh token rather than a service's key.
_GCP_CREDENTIAL_TYPES = frozenset({"service_account"})
# Where google-auth posts a service account's signed JWT for a token.
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
# The connect-string parameters that name a directory python-oracledb reads.
# They override the wallet_location and config_dir arguments.
_ORACLE_SERVER_PATH_RE = re.compile(
    r"(?:wallet_location|my_wallet_directory|config_dir|tns_admin)\s*=", re.IGNORECASE
)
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
    """A URL to a single host; any scheme except DNS-discovery ones (``*+srv``).
    A value without a scheme is read as ``host[:port]``. A multi-host URL
    (``h1,h2``) is refused as unparseable; no declared URL field takes one."""
    HOST = "host"
    """A host, optionally with a port: ``db.example.com``, ``10.0.0.5:5432``,
    ``[::1]:5432``. A sibling ``port`` setting supplies the port if absent."""
    MSSQL_SERVER = "mssql_server"
    """An MSSQL ``server``: a host plus the forms the MSSQL drivers accept,
    ``tcp:host,1433``, ``admin:host`` and ``host\\INSTANCE``. Named pipes
    (``np:``) and shared memory (``lpc:``) are refused."""
    PG_DSN = "pg_dsn"
    """A libpq connection string: a ``postgres://`` URL (several hosts allowed)
    or ``key=value`` pairs. Each entry's ``hostaddr`` is checked when it has one,
    and its ``host`` otherwise, which is how libpq picks the address it dials.
    Only for values read by libpq (psycopg2): asyncpg and pg8000 ignore
    ``hostaddr`` and dial ``host``, so they must not use this kind."""
    ORACLE_DSN = "oracle_dsn"
    """An Oracle connect descriptor ``(DESCRIPTION=...(HOST=...)...)`` or Easy
    Connect ``[tcp[s]://][//]host[,host|;host][:port][/service][?params]``,
    either optionally preceded by ``user/password@``. The hosts and any
    ``HTTPS_PROXY`` are checked, and a descriptor address over anything but
    TCP or TCPS is refused. A name with no port, service or second host is
    read as a tnsnames alias and refused: it resolves through a file, not DNS,
    to a host the guard never sees."""
    HOST_FRAGMENT = "host_fragment"
    """A label run the library splices into its own hostname (region, account).
    It must not be able to end that hostname, so only the syntax is checked."""
    GCP_CREDENTIALS = "gcp_credentials"
    """Google credentials JSON. Only a service-account key is accepted: the
    other types (``external_account``, ``impersonated_service_account``,
    ``authorized_user``) make google-auth fetch URLs or read files the JSON
    names. A key's own ``token_uri`` is not judged but replaced where the key
    is used: see :func:`pin_google_token_uri`."""
    SERVER_PATH = "server_path"
    """A directory on the machine running the driver. Declared through
    :class:`ServerPath`, which names the one value allowed in ``enforce``."""


@dataclass(frozen=True)
class EmptyMeans:
    """A declaration for a setting whose driver dials ``default`` when it is
    empty or unset, as PyMySQL dials ``localhost`` for an empty ``host``.

    An empty value is then judged as ``default`` instead of being skipped, so a
    tenant cannot reach the driver's local default by leaving the field blank.
    """

    kind: DestinationKind
    default: str


@dataclass(frozen=True)
class ServerPath:
    """A declaration for a setting that names a directory the driver reads on
    the server. ``enforce`` refuses any value but ``default``: no directory
    there belongs to a tenant. Outside ``enforce`` it is not judged.
    """

    default: str
    kind: DestinationKind = DestinationKind.SERVER_PATH


Declaration = DestinationKind | EmptyMeans | ServerPath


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
        # Only retryable when nothing but the lookup itself went wrong.
        self.retryable = all(r.reason in TRANSIENT_REASONS for r in refusals)
        fields = ", ".join(sorted({r.field for r in refusals}))
        if any(r.reason in ADDRESS_REASONS for r in refusals):
            message = (
                f"The destination in '{fields}' is not allowed. Adapters and "
                "connectors must point at a public address."
            )
        elif any(r.reason == REFUSED_LINK_LOCAL_OR_METADATA for r in refusals):
            message = (
                f"The destination in '{fields}' is not allowed. Adapters and "
                "connectors cannot use link-local or cloud metadata addresses."
            )
        elif any(
            r.reason in (REFUSED_CREDENTIAL_TYPE, REFUSED_CREDENTIAL_FORMAT)
            for r in refusals
        ):
            message = (
                f"The credentials in '{fields}' are not supported. Use a service "
                "account key."
            )
        elif any(r.reason == REFUSED_SERVER_PATH for r in refusals):
            paths = {r.field for r in refusals if r.reason == REFUSED_SERVER_PATH}
            message = (
                f"'{', '.join(sorted(paths))}' names a directory on the server, "
                "which is not allowed. Keep the default directory, and remove any "
                "wallet or configuration directory from the connection string."
            )
        elif any(r.reason == REFUSED_NONEXISTENT for r in refusals):
            missing = {r.field for r in refusals if r.reason == REFUSED_NONEXISTENT}
            message = (
                f"The destination in '{', '.join(sorted(missing))}' could not be "
                "found. Check the host name."
            )
            unverified = sorted(
                {r.field for r in refusals if r.reason in TRANSIENT_REASONS} - missing
            )
            if unverified:
                message += (
                    f" The destination in '{', '.join(unverified)}' could not be "
                    "verified right now."
                )
        elif any(r.reason == REFUSED_TOO_MANY_HOSTS for r in refusals):
            message = (
                f"The destination in '{fields}' lists too many hosts. Use at most "
                f"{MAX_HOSTS_PER_FIELD} host and port pairs."
            )
        elif self.retryable:
            message = (
                f"The destination in '{fields}' could not be verified right now. "
                "Please try again."
            )
        else:
            message = (
                f"The destination in '{fields}' is not in a supported form. Use a "
                "host name or address, with a port if needed."
            )
        super().__init__(message)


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
    """Every endpoint a platform config names in its destination fields."""
    port = _as_port(metadata.get("port"))
    endpoints: set[_Endpoint] = set()
    for key, value in metadata.items():
        if not isinstance(value, str) or not value.strip():
            continue
        try:
            if key in ("host", "server"):
                found = _host_endpoints(value)
            elif key == "connection_url":
                found = _pg_endpoints(value)
            elif key in _PLATFORM_URL_KEYS:
                found = _url_endpoints(value)
            else:
                continue
        except _Unparseable:
            logger.warning(
                "%s.%s is not a destination the guard can read; it is not trusted",
                env,
                key,
            )
            continue
        endpoints.update(_with_port(found, port))
    return endpoints


# --------------------------------------------------------------------------- #
# DNS
# --------------------------------------------------------------------------- #


# What a lookup produced: the addresses in the resolver's order (empty when the
# name does not exist), or the reason the lookup itself failed. The order is
# kept for pinning (UN-4719), which connects to them in that order.
_LookupResult = tuple[str, ...] | str

# getaddrinfo errors that mean the name has no addresses. Anything else
# (SERVFAIL, a refused or unreachable resolver) is a failure of the lookup,
# and a tenant who runs the authoritative server can cause one at will.
_NONEXISTENT_ERRORS = frozenset(
    code
    for code in (getattr(socket, "EAI_NONAME", None), getattr(socket, "EAI_NODATA", None))
    if code is not None
)


def _resolve_name(host: str) -> _LookupResult:
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        return () if e.errno in _NONEXISTENT_ERRORS else REFUSED_DNS_FAILURE
    except (OSError, UnicodeError):
        return REFUSED_DNS_FAILURE
    return tuple(dict.fromkeys(sockaddr[0] for *_, sockaddr in infos))


def _resolve_with_retry(host: str) -> _LookupResult:
    # One retry absorbs a brief resolver error (EAI_AGAIN). A server that
    # always fails still fails, so this cannot be used to skip the check. Only
    # a quick failure is retried: this runs in the lookup thread, which keeps
    # its slot after the caller stops waiting.
    start = time.monotonic()
    result = _resolve_name(host)
    if (
        result == REFUSED_DNS_FAILURE
        and time.monotonic() - start < _DNS_RETRY_WITHIN_SECONDS
    ):
        result = _resolve_name(host)
    return result


class _Pending:
    """One lookup in flight; every caller asking for the same host waits on it."""

    def __init__(self, tenant: str) -> None:
        self.tenant = tenant
        self.started = time.monotonic()
        self.done = threading.Event()
        self.result: _LookupResult = REFUSED_DNS_FAILURE


_dns_lock = threading.Lock()
# Oldest first, so it is evicted first. Addresses are keyed by host and shared;
# anything else (a failure, a timeout, no addresses) by ``(tenant, host)``.
_CacheKey = str | tuple[str, str]
_dns_cache: OrderedDict[_CacheKey, tuple[float, _LookupResult]] = OrderedDict()
_dns_inflight: dict[str, _Pending] = {}
_dns_inflight_by_tenant: Counter[str] = Counter()


def _reset_after_fork() -> None:
    # A forked child inherits the lock possibly held and lookups whose threads
    # did not survive the fork; start clean rather than wait on them.
    global _dns_lock
    _dns_lock = threading.Lock()
    _dns_cache.clear()
    _dns_inflight.clear()
    _dns_inflight_by_tenant.clear()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_after_fork)


def _cache_key(host: str, tenant: str, result: _LookupResult) -> _CacheKey:
    return host if isinstance(result, tuple) and result else (tenant, host)


def _cached(host: str, tenant: str) -> _LookupResult | None:
    """A live cached answer for ``host`` as ``tenant`` sees it, or None."""
    now = time.monotonic()
    for key in (host, (tenant, host)):
        hit = _dns_cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
    return None


def _cache(host: str, tenant: str, result: _LookupResult) -> None:
    key = _cache_key(host, tenant, result)
    ttl = DNS_CACHE_TTL_SECONDS if isinstance(key, str) else DNS_FAILURE_TTL_SECONDS
    now = time.monotonic()
    _dns_cache.pop(key, None)
    if len(_dns_cache) >= _DNS_CACHE_MAX:
        # Drop what has expired, then the oldest. Never clear the lot: a
        # tenant cycling through fresh names would otherwise flush every
        # other tenant's answers with it.
        for stale in [k for k, (expiry, _) in _dns_cache.items() if expiry <= now]:
            del _dns_cache[stale]
        while len(_dns_cache) >= _DNS_CACHE_MAX:
            _dns_cache.popitem(last=False)
    _dns_cache[key] = (now + ttl, result)


def _run_lookup(host: str, pending: _Pending) -> None:
    try:
        pending.result = _resolve_with_retry(host)
    finally:
        with _dns_lock:
            _cache(host, pending.tenant, pending.result)
            _release(host, pending)
            # Inside the lock, so a waiter that timed out and takes the lock
            # next sees the answer instead of caching a timeout over it.
            pending.done.set()


def _release(host: str, pending: _Pending) -> None:
    """Free a lookup's in-flight slot. The caller holds ``_dns_lock``."""
    _dns_inflight.pop(host, None)
    _dns_inflight_by_tenant[pending.tenant] -= 1
    if _dns_inflight_by_tenant[pending.tenant] <= 0:
        del _dns_inflight_by_tenant[pending.tenant]


def _lookup(host: str, timeout: float, tenant: str) -> _LookupResult:
    """A name's addresses (empty if it does not exist), or why it failed.

    Each lookup gets its own daemon thread rather than a slot in a shared pool:
    a lookup the caller stopped waiting for keeps running until the OS resolver
    gives up, and in a pool those would pile up and starve every other check.
    Concurrent requests for one host share a lookup. Past the per-tenant or
    overall cap on lookups in flight, a lookup counts as timed out, so a flood
    of never-answering names is refused rather than waved through. Callers
    without a tenant share one bucket with a cap of its own.
    """
    start = False
    with _dns_lock:
        hit = _cached(host, tenant)
        if hit is not None:
            return hit
        pending = _dns_inflight.get(host)
        if pending is None:
            tenant_cap = (
                _DNS_MAX_INFLIGHT_PER_TENANT if tenant else _DNS_MAX_INFLIGHT_UNATTRIBUTED
            )
            over_tenant_cap = _dns_inflight_by_tenant[tenant] >= tenant_cap
            if len(_dns_inflight) >= _DNS_MAX_INFLIGHT or over_tenant_cap:
                logger.warning(
                    "Destination guard: too many DNS lookups in flight (tenant=%s)",
                    tenant or "-",
                )
                return REFUSED_DNS_TIMEOUT
            pending = _dns_inflight[host] = _Pending(tenant)
            _dns_inflight_by_tenant[tenant] += 1
            start = True
    if start:
        # Started outside the lock: under gevent, starting a thread can yield,
        # and it must not do so while holding the process-wide lock.
        try:
            threading.Thread(
                target=_run_lookup,
                args=(host, pending),
                name="destination-guard-dns",
                daemon=True,
            ).start()
        except Exception:
            # No thread means nothing will ever free this slot or answer it.
            # Answer it as failed, so callers who joined it meanwhile stop too.
            logger.warning("Destination guard: could not start a DNS lookup thread")
            with _dns_lock:
                _release(host, pending)
                pending.done.set()
            return REFUSED_DNS_FAILURE
    if pending.done.wait(max(timeout, 0.0)):
        return pending.result
    with _dns_lock:
        if pending.done.is_set():  # finished between the wait and the lock
            return pending.result
        # Once the lookup itself has run past its timeout, remember that, so
        # callers in the meantime do not each wait again. A caller whose own
        # budget was shorter caches nothing: its short wait says nothing about
        # the name, and caching it would refuse everyone else at once.
        expired = time.monotonic() - pending.started >= DNS_TIMEOUT_SECONDS
        if expired and _cached(host, tenant) is None:
            _cache(host, tenant, REFUSED_DNS_TIMEOUT)
    logger.warning("Destination guard: DNS lookup timed out (host=%s)", host)
    return REFUSED_DNS_TIMEOUT


# --------------------------------------------------------------------------- #
# Parsing: every kind is reduced to the endpoints it would connect to
# --------------------------------------------------------------------------- #


def _as_port(value: Any) -> int | None:
    try:
        port = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return port if 0 < port < 65536 else None


def _port_part(text: str) -> int | None:
    """The port in the text after a host, or None when there is none.

    Anything else there is refused, not dropped: a driver may read it as a
    second host or an option (``db:x,10.0.0.5`` is a libpq host list), so
    ignoring it would approve a value that dials somewhere unchecked.
    """
    if not text.strip():
        return None
    port = _as_port(text)
    if port is None:
        raise _Unparseable(REFUSED_UNPARSEABLE)
    return port


def _with_port(endpoints: list[_Endpoint], port: int | None) -> list[_Endpoint]:
    return [e if e.port is not None else _Endpoint(e.host, port) for e in endpoints]


def _host_and_port(value: str) -> _Endpoint:
    """``host``, ``host:port``, ``[v6]`` or ``[v6]:port``; a bare v6 literal."""
    v = value.strip()
    if v.startswith("["):
        inner, _, rest = v[1:].partition("]")
        if rest and not rest.startswith(":"):
            raise _Unparseable(REFUSED_UNPARSEABLE)
        return _Endpoint(inner, _port_part(rest[1:]))
    if v.count(":") == 1:
        host, _, port_part = v.partition(":")
        return _Endpoint(host, _port_part(port_part))
    return _Endpoint(v, None)


def _host_endpoints(value: str) -> list[_Endpoint]:
    """Endpoints in a plain ``host`` field."""
    v = value.strip()
    if "://" in v:
        # A URL pasted into a host field is judged by the host in it.
        return _url_endpoints(v)
    return [_host_and_port(v)]


def _mssql_endpoints(value: str) -> list[_Endpoint]:
    """Endpoints in an MSSQL ``server`` field, in the forms its drivers accept."""
    v = value.strip()
    if "://" in v:
        return _url_endpoints(v)
    lowered = v.lower()
    if lowered.startswith(_MSSQL_OTHER_PREFIXES):
        raise _Unparseable(REFUSED_UNSUPPORTED_TRANSPORT)
    for prefix in _MSSQL_TCP_PREFIXES:
        if lowered.startswith(prefix):
            v = v[len(prefix) :]
            break
    port = None
    if "," in v:  # host,1433
        v, _, port_part = v.partition(",")
        port = _port_part(port_part)
    if "\\" in v:  # named instance: host\INSTANCE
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
    if _UNIX_URL_RE.match(v):
        raise _Unparseable(REFUSED_UNIX_SOCKET)
    scheme = _URL_SCHEME_RE.match(v)
    if scheme and scheme.group().lower().removesuffix("://").endswith("+srv"):
        # The driver finds the real hosts in SRV/TXT records, not this name.
        raise _Unparseable(REFUSED_UNSUPPORTED_TRANSPORT)
    # ``host/x?next=http://y`` has no scheme, and ``//host`` already has slashes.
    target = v if scheme else f"//{v.lstrip('/')}"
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
    """Pair a port (or hostaddr) list with a host list the way libpq does.

    One value applies to every host; otherwise the lists pair up by position,
    and lists of different lengths are an error libpq refuses to connect with.
    """
    if len(values) == 1:
        return values * count
    if len(values) == count:
        return values
    raise _Unparseable(REFUSED_UNPARSEABLE)


def _pg_keyvalue_pairs(value: str) -> dict[str, str]:
    """Tokenize ``key = value`` pairs the way libpq's conninfo_parse does.

    A value is either single-quoted or runs to the next whitespace; in both, a
    backslash escapes the next character, so an escaped space continues the
    value rather than starting a new pair. A later occurrence of a key replaces
    an earlier one, as in libpq.
    """
    pairs: dict[str, str] = {}
    i, n = 0, len(value)
    while True:
        while i < n and value[i].isspace():
            i += 1
        if i >= n:
            return pairs
        start = i
        while i < n and value[i] != "=" and not value[i].isspace():
            i += 1
        key = value[start:i]
        while i < n and value[i].isspace():
            i += 1
        if not key or i >= n or value[i] != "=":
            raise _Unparseable(REFUSED_UNPARSEABLE)
        i += 1
        while i < n and value[i].isspace():
            i += 1
        chars: list[str] = []
        if i < n and value[i] == "'":
            i += 1
            while True:
                if i >= n:
                    raise _Unparseable(REFUSED_UNPARSEABLE)  # unterminated quote
                if value[i] == "\\" and i + 1 < n:
                    chars.append(value[i + 1])
                    i += 2
                elif value[i] == "'":
                    i += 1
                    break
                else:
                    chars.append(value[i])
                    i += 1
        else:
            while i < n and not value[i].isspace():
                if value[i] == "\\" and i + 1 < n:
                    chars.append(value[i + 1])
                    i += 2
                else:
                    chars.append(value[i])
                    i += 1
        pairs[key.lower()] = "".join(chars)


def _pg_endpoints(value: str) -> list[_Endpoint]:
    """Every endpoint libpq could connect to for a connection string."""
    endpoints = []
    for entry in _pg_entries(value):
        if isinstance(entry, _Unparseable):
            raise entry
        endpoints.append(entry)
    return endpoints


def _pg_entries(value: str) -> list[_Endpoint | _Unparseable]:
    """Each entry of a connection string's host list: its endpoint, or why that
    entry is not one. libpq tries the entries one by one, so one it cannot use
    (or a socket path) does not keep it from connecting to the others.
    """
    v = value.strip()
    scheme = _PG_URL_RE.match(v)
    if scheme:
        hosts, ports, params = _pg_url_parts(v[scheme.end() :])
        # Query parameters are connection options like any other, and a later
        # option replaces an earlier one: a ``host`` there, even an empty one,
        # replaces the URL's host list, and a ``port`` its port list.
        if "host" in params:
            hosts = params["host"].split(",")
        if params.get("port"):
            ports = params["port"].split(",")
        addrs = params["hostaddr"].split(",") if params.get("hostaddr") else []
    else:
        pairs = _pg_keyvalue_pairs(v)
        hosts = pairs["host"].split(",") if "host" in pairs else []
        addrs = pairs["hostaddr"].split(",") if pairs.get("hostaddr") else []
        ports = pairs["port"].split(",") if pairs.get("port") else []
    count = max(len(hosts), len(addrs))
    if count == 0:
        # No host: libpq connects to the local Unix socket.
        raise _Unparseable(REFUSED_EMPTY_HOST)
    hosts = hosts + [""] * (count - len(hosts))
    addrs = _aligned(addrs, count) if addrs else [""] * count
    ports = _aligned(ports, count) if ports else [""] * count
    entries: list[_Endpoint | _Unparseable] = []
    for host, addr, port in zip(hosts, addrs, ports, strict=True):
        try:
            entries.append(_pg_endpoint(host.strip(), addr.strip(), port))
        except _Unparseable as e:
            entries.append(e)
    return entries


def _pg_endpoint(host: str, addr: str, port: str) -> _Endpoint:
    # An empty entry with no hostaddr behind it is the default socket
    # directory, exactly like a host that is a path.
    if host.startswith(("/", "@")) or (not host and not addr):
        raise _Unparseable(REFUSED_UNIX_SOCKET)
    if addr:
        # libpq connects to hostaddr and never looks host up for the
        # connection; host is still used for the certificate check, GSSAPI
        # and .pgpass, none of which picks the address. hostaddr must be a
        # numeric address, as libpq requires.
        if _as_ip(addr) is None:
            raise _Unparseable(REFUSED_UNPARSEABLE)
        return _Endpoint(addr, _port_part(port))
    return _Endpoint(host, _port_part(port))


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
    # An empty authority means no host at all; an empty entry in a non-empty
    # list is kept, because libpq reads it as the default socket directory.
    for part in authority.split(",") if authority else []:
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
        protocols = {
            p.strip().strip("\"' ").lower()
            for p in _ORACLE_DESCRIPTOR_PROTOCOL_RE.findall(v)
        }
        if protocols - _ORACLE_NETWORK_PROTOCOLS:
            # IPC, BEQ and the like reach local endpoints, not a host.
            raise _Unparseable(REFUSED_UNSUPPORTED_TRANSPORT)
        hosts = [h.strip().strip("\"' ") for _, h in _ORACLE_ADDRESS_RE.findall(v)]
        if not hosts:
            raise _Unparseable(REFUSED_EMPTY_HOST)
        return [_Endpoint(h, None) for h in hosts]
    scheme = _URL_SCHEME_RE.match(v)
    if (
        scheme
        and scheme.group().lower().removesuffix("://") not in _ORACLE_NETWORK_PROTOCOLS
    ):
        # ldap://, config-azure:// and the like fetch the real descriptor from
        # a directory or configuration store the guard cannot see into.
        raise _Unparseable(REFUSED_UNSUPPORTED_TRANSPORT)
    stripped = _URL_SCHEME_RE.sub("", v).removeprefix("//")
    address, _, rest = stripped.partition("/")
    address, _, query = address.partition("?")
    if not rest and not query and not re.search(r"[:;,\[]", address):
        # A name with no port, service or second host: the connector always
        # passes a config_dir, so python-oracledb may resolve it as a tnsnames
        # alias (dotted or not) to a host the guard never sees.
        raise _Unparseable(REFUSED_ORACLE_ALIAS)
    endpoints = [_host_and_port(p) for p in re.split(r"[;,]", address) if p.strip()]
    if not endpoints:
        # No database host: python-oracledb would try a local (BEQ) connection.
        raise _Unparseable(REFUSED_EMPTY_HOST)
    # Easy Connect Plus parameters: an HTTPS proxy is dialled instead of the
    # database, so it is a destination too. python-oracledb also accepts each
    # parameter with a ``pyo.`` prefix, in any case, so every spelling counts.
    proxies: list[str] = []
    proxy_port = ""
    for pair in (query or rest.partition("?")[2]).split("&"):
        key, _, val = pair.partition("=")
        key = key.strip().lower().removeprefix("pyo.")
        if key == "https_proxy" and val.strip():
            proxies.append(unquote(val).strip())
        elif key == "https_proxy_port":
            proxy_port = unquote(val)
    port = _port_part(proxy_port)
    endpoints.extend(_Endpoint(proxy, port) for proxy in proxies)
    return endpoints


_ENDPOINT_PARSERS: dict[DestinationKind, Callable[[str], list[_Endpoint]]] = {
    DestinationKind.URL: _url_endpoints,
    DestinationKind.HOST: _host_endpoints,
    DestinationKind.MSSQL_SERVER: _mssql_endpoints,
    DestinationKind.PG_DSN: _pg_endpoints,
    DestinationKind.ORACLE_DSN: _oracle_endpoints,
}


# --------------------------------------------------------------------------- #
# Checking
# --------------------------------------------------------------------------- #


def _gcp_credentials_refusal(value: Any) -> str | None:
    """Why a Google credentials value is refused, or None.

    Only a service account key, as a JSON object or a mapping, is accepted.
    Anything else is refused rather than left to fail at use: LiteLLM opens a
    string that is not JSON as a file path, so a tenant could name any
    credentials file on the pod, and it treats a key with no ``type`` as a
    service account.
    """
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return REFUSED_CREDENTIAL_FORMAT
    if not isinstance(value, Mapping):
        return REFUSED_CREDENTIAL_FORMAT
    cred_type = value.get("type")
    if isinstance(cred_type, str) and cred_type in _GCP_CREDENTIAL_TYPES:
        return None
    return REFUSED_CREDENTIAL_TYPE


def pin_google_token_uri(credentials: Any) -> Any:
    """``credentials`` with a service account key's ``token_uri`` set to Google's.

    google-auth posts the signed JWT to the key's own ``token_uri``, so a
    tenant could aim that request anywhere. It is overwritten rather than
    refused because older keys carry a legacy Google URL. Applies only in
    ``enforce``; JSON text comes back as text, and anything that is not a
    service account key comes back unchanged for the guard to judge.
    """
    if current_mode() is not Mode.ENFORCE:
        return credentials
    key = credentials
    if isinstance(credentials, str):
        try:
            key = json.loads(credentials)
        except ValueError:
            return credentials
    if not isinstance(key, Mapping) or key.get("type") != "service_account":
        return credentials
    pinned = {**key, "token_uri": GOOGLE_TOKEN_URI}
    return json.dumps(pinned) if isinstance(credentials, str) else pinned


def _is_valid_host(host: str) -> bool:
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in host):
        # Checked first: ``inet_aton`` raises rather than answers on a NUL.
        return False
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


def _is_always_refused(host: str) -> bool:
    """Whether a normalized host is itself refused in every mode: a link-local
    or metadata address, in any form ``_as_ip`` reads, or a metadata name.
    """
    ip = _as_ip(host)
    if ip is None:
        return host in _ALWAYS_REFUSED_NAMES
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif any(ip in net for net in _EMBEDS_IPV4):
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return any(ip in net for net in _ALWAYS_REFUSED_NETWORKS)


def _is_ignored_in_host(char: str) -> bool:
    """Whether IDNA maps a character to nothing. IDNA 2003 lists them in
    stringprep table B.1; the format characters and variation selectors added
    here cover the later tables (UTS #46).
    """
    return (
        stringprep.in_table_b1(char)
        or unicodedata.category(char) == "Cf"
        or "\U000e0100" <= char <= "\U000e01ef"
    )


def _map_as_idna(text: str) -> str:
    """``text`` as a client's IDNA mapping leaves it: compatibility forms
    folded, ignored characters dropped, the ideographic full stop a dot.
    """
    if text.isascii():
        return text
    mapped = unicodedata.normalize("NFKC", text).replace("\u3002", ".")
    return "".join(c for c in mapped if not _is_ignored_in_host(c))


def _names_always_refused(value: Any, allowed: frozenset[str]) -> bool:
    """Whether a value the guard cannot parse has an always-refused host
    written in it. Only the text is examined; nothing is looked up.
    """
    raw = _map_as_idna(str(value))
    for text in (raw, _map_as_idna(unquote(raw))):
        for token in _NOT_HOST_CHARS_RE.split(text):
            # Whole for an IPv6 address, in parts for ``host:port``.
            for part in (token, *token.split(":")):
                host = _normalize_host(part)
                if host and host not in allowed and _is_always_refused(host):
                    return True
    return False


# A stand-in for the lookup: a name's addresses (empty if it does not exist), or
# the reason the lookup failed, exactly as ``_lookup`` answers.
_Resolver = Callable[[str], "Iterable[str] | str"]


class _Check:
    """State shared by every endpoint of one check."""

    def __init__(self, resolver: _Resolver | None, tenant: str) -> None:
        self.allowed = _allowed_hosts()
        self.trusted = _trusted_endpoints()
        self.resolver = resolver
        self.tenant = tenant
        self.deadline = time.monotonic() + DNS_CHECK_BUDGET_SECONDS

    def refusal(self, endpoint: _Endpoint) -> str | None:
        host = _normalize_host(endpoint.host)
        if not host:
            return REFUSED_EMPTY_HOST
        if not _is_valid_host(host):
            return REFUSED_UNPARSEABLE
        if host in self.allowed or _is_trusted(endpoint, self.trusted):
            return None
        addresses: _LookupResult | None = None
        if self._needs_lookup(host):
            # Look up here rather than inside host_refusal, so a failed or
            # timed-out lookup can be told apart from a name that does not exist.
            addresses = self._addresses(host)
            if isinstance(addresses, str):
                return addresses
            if not addresses:
                return REFUSED_NONEXISTENT
        reason = host_refusal(host, addresses=addresses)
        # host_refusal reports a name it could not resolve as UNRESOLVABLE,
        # which ``ssrf`` treats as retryable. Every name it sees here has
        # addresses, so this is only reached if that changes; refuse it.
        return REFUSED_DNS_FAILURE if reason == UNRESOLVABLE else reason

    def always_refused(self, endpoint: _Endpoint) -> bool:
        """Whether an endpoint is refused in every mode. A name whose lookup
        fails, times out or finds nothing is not.
        """
        host = _normalize_host(endpoint.host)
        if not _is_valid_host(host):
            host = _normalize_host(_map_as_idna(endpoint.host))
        if not _is_valid_host(host):
            return _names_always_refused(endpoint.host, self.allowed)
        if host in self.allowed or _is_trusted(endpoint, self.trusted):
            return False
        if _is_always_refused(host):
            return True
        if not self._needs_lookup(host):
            return False
        addresses = self._addresses(host)
        return not isinstance(addresses, str) and any(
            _is_always_refused(addr) for addr in addresses
        )

    @staticmethod
    def _needs_lookup(host: str) -> bool:
        loopback_name = host == "localhost" or host.endswith(".localhost")
        return _as_ip(host) is None and not loopback_name

    def _addresses(self, host: str) -> _LookupResult:
        """What looking ``host`` up answers, within what is left of the budget."""
        remaining = min(DNS_TIMEOUT_SECONDS, self.deadline - time.monotonic())
        if remaining <= 0:
            return REFUSED_DNS_TIMEOUT
        if self.resolver is None:
            return _lookup(host, remaining, self.tenant)
        result = self.resolver(host)
        return result if isinstance(result, str) else tuple(result)


def _declared_value(
    settings: Mapping[str, Any], field: str, declared: DestinationKind | EmptyMeans
) -> tuple[DestinationKind, Any]:
    """A field's kind and the value to judge: what its driver dials by default
    when it is empty and the declaration says so, or None to skip the field.
    """
    default = None
    if isinstance(declared, EmptyMeans):
        kind, default = DestinationKind(declared.kind), declared.default
    else:
        kind = DestinationKind(declared)
    value = settings.get(field)
    # ``false`` is empty to a driver (``host or "localhost"``), like "".
    if value is None or value is False or (isinstance(value, str) and not value.strip()):
        value = default or None
    return kind, value


def _is_bad_port(raw_port: Any) -> bool:
    """Whether a sibling port is set but is not a port. The driver splices it
    into its connection string as it is (``5432?hostaddr=...``).
    """
    return (
        raw_port is not None
        and str(raw_port).strip() != ""
        and _as_port(raw_port) is None
    )


def find_refusals(
    settings: Mapping[str, Any],
    declarations: Mapping[str, Declaration],
    *,
    resolver: _Resolver | None = None,
    tenant: str = "",
) -> list[DestinationRefusal]:
    """Every declared destination in ``settings`` that may not be dialled.

    Only fields present with a non-empty value are judged; a field left unset
    uses the library's default destination, which is not tenant-chosen, unless
    the declaration says what that default is (:class:`EmptyMeans`).
    ``resolver`` replaces the bounded, cached lookup and is for tests only: it
    answers as ``_lookup`` does, a reason string when the lookup failed.
    ``tenant`` keys the per-tenant cap on DNS lookups in flight.
    """
    return _find_refusals(settings, declarations, _Check(resolver, tenant))


def _find_refusals(
    settings: Mapping[str, Any],
    declarations: Mapping[str, Declaration],
    check: _Check,
) -> list[DestinationRefusal]:
    sibling_port = _as_port(settings.get("port"))
    bad_sibling_port = _is_bad_port(settings.get("port"))
    refusals: list[DestinationRefusal] = []

    for field, declared in declarations.items():
        if isinstance(declared, ServerPath):
            if settings.get(field) not in (None, "", declared.default):
                refusals.append(
                    DestinationRefusal(field, declared.kind, REFUSED_SERVER_PATH)
                )
            continue
        kind, value = _declared_value(settings, field, declared)
        if value is None:
            continue
        if value is True:
            # A JSON ``true`` where a destination belongs is not one a driver
            # can dial as given, nor one the guard can read.
            refusals.append(DestinationRefusal(field, kind, REFUSED_UNPARSEABLE))
            continue
        if kind is DestinationKind.GCP_CREDENTIALS:
            reason = _gcp_credentials_refusal(value)
            if reason is not None:
                refusals.append(DestinationRefusal(field, kind, reason))
            continue
        if isinstance(value, int | float):
            # A number is a destination too: 167772165 is 10.0.0.5 to the
            # resolver once a driver formats it into a string.
            value = str(value)
        if not isinstance(value, str):
            # A list or mapping where a destination belongs is not something a
            # driver dials as given, and not something the guard can read.
            refusals.append(DestinationRefusal(field, kind, REFUSED_UNPARSEABLE))
            continue

        if kind is DestinationKind.HOST_FRAGMENT:
            v = value.strip()
            if len(v) > _HOST_FRAGMENT_MAX or not _HOST_FRAGMENT_RE.match(v):
                refusals.append(DestinationRefusal(field, kind, REFUSED_HOST_FRAGMENT))
            continue

        if kind is DestinationKind.ORACLE_DSN and _ORACLE_SERVER_PATH_RE.search(
            unquote(value)
        ):
            refusals.append(DestinationRefusal(field, kind, REFUSED_SERVER_PATH))
            continue

        try:
            endpoints = _ENDPOINT_PARSERS[kind](value)
        except _Unparseable as e:
            refusals.append(DestinationRefusal(field, kind, e.reason))
            continue
        if kind in (DestinationKind.HOST, DestinationKind.MSSQL_SERVER):
            if bad_sibling_port:
                refusals.append(DestinationRefusal(field, kind, REFUSED_UNPARSEABLE))
                continue
            endpoints = _with_port(endpoints, sibling_port)
        if not endpoints:
            refusals.append(DestinationRefusal(field, kind, REFUSED_EMPTY_HOST))
            continue
        # A repeated host is checked once; past the cap the value is refused.
        endpoints = list(dict.fromkeys(endpoints))
        if len(endpoints) > MAX_HOSTS_PER_FIELD:
            refusals.append(DestinationRefusal(field, kind, REFUSED_TOO_MANY_HOSTS))
            continue

        for endpoint in endpoints:
            if not endpoint.host.isascii():
                reason: str | None = REFUSED_UNPARSEABLE
            else:
                reason = check.refusal(endpoint)
            if reason is not None:
                # Only a host that parsed as one is logged; anything else could
                # be a pasted secret or carry a line break into the logs.
                host = _normalize_host(endpoint.host)
                host = host if _is_valid_host(host) else ""
                refusals.append(DestinationRefusal(field, kind, reason, host))
                break  # one refusal per field is enough to act on
    return refusals


def _find_always_refused(
    settings: Mapping[str, Any],
    declarations: Mapping[str, Declaration],
    check: _Check,
) -> list[DestinationRefusal]:
    """The declared destinations that are refused outside ``enforce`` too."""
    refusals: list[DestinationRefusal] = []
    for field, declared in declarations.items():
        if isinstance(declared, ServerPath):
            continue
        kind, value = _declared_value(settings, field, declared)
        if value is None or kind is DestinationKind.GCP_CREDENTIALS:
            continue
        found = _always_refusal(kind, value, settings.get("port"), check)
        if found is not None:
            refusals.append(DestinationRefusal(field, kind, *found))
    return refusals


def _always_refusal(
    kind: DestinationKind, value: Any, raw_port: Any, check: _Check
) -> tuple[str, str] | None:
    """Why one value is refused in every mode and the host to log, or None."""
    if kind is DestinationKind.URL and isinstance(value, str):
        value = value.translate(_URL_DROPPED).strip(_URL_STRIPPED)
    endpoints, complete = _readable_endpoints(kind, value)
    if not complete and _names_always_refused(value, check.allowed):
        return REFUSED_LINK_LOCAL_OR_METADATA, ""
    if len(endpoints) > MAX_HOSTS_PER_FIELD:
        return REFUSED_TOO_MANY_HOSTS, ""
    if kind in (DestinationKind.HOST, DestinationKind.MSSQL_SERVER):
        if _is_bad_port(raw_port) and _names_always_refused(raw_port, check.allowed):
            return REFUSED_LINK_LOCAL_OR_METADATA, ""
        endpoints = _with_port(endpoints, _as_port(raw_port))
    for endpoint in endpoints:
        if check.always_refused(endpoint):
            host = _normalize_host(endpoint.host)
            return REFUSED_LINK_LOCAL_OR_METADATA, host if _is_valid_host(host) else ""
    return None


def _readable_endpoints(
    kind: DestinationKind, value: Any
) -> tuple[list[_Endpoint], bool]:
    """The distinct endpoints that can be read from a value, and whether that
    is all of it. An endpoint without a host does not count as read.
    """
    if isinstance(value, int | float) and value is not True:
        value = str(value)
    if not isinstance(value, str):
        return [], False
    if kind is DestinationKind.HOST_FRAGMENT:
        return [], bool(_HOST_FRAGMENT_RE.match(value.strip()))
    entries: list[_Endpoint | _Unparseable]
    try:
        if kind is DestinationKind.PG_DSN:
            entries = _pg_entries(value)
        else:
            entries = list(_ENDPOINT_PARSERS[kind](value))
    except _Unparseable:
        return [], False
    read = [e for e in entries if isinstance(e, _Endpoint) and _normalize_host(e.host)]
    return list(dict.fromkeys(read)), len(read) == len(entries)


def guard_destinations(
    settings: Mapping[str, Any],
    declarations: Mapping[str, Declaration],
    *,
    subject: str,
    tenant: str = "",
    context: Mapping[str, Any] | None = None,
) -> None:
    """Apply the configured mode to the destinations in ``settings``.

    ``subject`` names what is being checked in logs, e.g. ``adapter
    qdrant|41f6...``. ``tenant`` (the organization) keys the per-tenant DNS cap
    and is logged; ``context`` adds identifiers such as the instance id. In
    ``enforce`` mode any refusal raises :class:`DestinationRefusedError`. In
    the other modes only a link-local or metadata destination, or a field with
    too many hosts, does; ``report`` logs the other refusals, and an error in
    the guard is only logged.
    """
    if not declarations:
        return
    mode = current_mode()
    extra = " ".join(f"{k}={v}" for k, v in {"tenant": tenant, **(context or {})}.items())
    refused: list[DestinationRefusal] = []
    if mode is Mode.ENFORCE:
        refused = find_refusals(settings, declarations, tenant=tenant)
    else:
        try:
            # One check for both passes, so they share one DNS budget.
            check = _Check(None, tenant)
            refused = _find_always_refused(settings, declarations, check)
            if mode is Mode.REPORT:
                fields = {r.field for r in refused}
                rest = {f: d for f, d in declarations.items() if f not in fields}
                reported = _find_refusals(settings, rest, check)
                _log_refusals("would refuse (report-only)", subject, reported, extra)
        except Exception:
            # Outside enforce a guard bug must not block anything by itself; a
            # refusal found before it still stands.
            logger.exception(
                "Destination guard failed on %s; the error blocked nothing", subject
            )
    if refused:
        _log_refusals("refused", subject, refused, extra)
        raise DestinationRefusedError(refused)


def _log_refusals(
    verdict: str, subject: str, refusals: Iterable[DestinationRefusal], extra: str
) -> None:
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


__all__ = [
    "ADDRESS_REASONS",
    "ALLOWED_HOSTS_ENV",
    "GOOGLE_TOKEN_URI",
    "MODE_ENV",
    "PLATFORM_CONFIG_ENVS",
    "MAX_HOSTS_PER_FIELD",
    "REFUSED_CREDENTIAL_FORMAT",
    "REFUSED_CREDENTIAL_TYPE",
    "REFUSED_DNS_FAILURE",
    "REFUSED_DNS_TIMEOUT",
    "REFUSED_HOST_FRAGMENT",
    "REFUSED_INTERNAL_LITERAL",
    "REFUSED_LINK_LOCAL_OR_METADATA",
    "REFUSED_NONEXISTENT",
    "REFUSED_ORACLE_ALIAS",
    "REFUSED_SERVER_PATH",
    "REFUSED_TOO_MANY_HOSTS",
    "REFUSED_UNIX_SOCKET",
    "REFUSED_UNSUPPORTED_TRANSPORT",
    "TRANSIENT_REASONS",
    "DestinationKind",
    "DestinationRefusal",
    "DestinationRefusedError",
    "EmptyMeans",
    "Mode",
    "ServerPath",
    "current_mode",
    "find_refusals",
    "guard_destinations",
    "pin_google_token_uri",
]
