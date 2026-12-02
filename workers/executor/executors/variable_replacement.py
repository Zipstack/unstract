"""Variable replacement for prompt templates.

Ported from prompt-service variable_replacement service + helper.
Flask dependencies (app.logger, publish_log) replaced with standard logging.
"""

import ipaddress
import json
import logging
import os
import re
from functools import lru_cache
from typing import Any

import requests as pyrequests
from executor.executors.constants import VariableConstants, VariableType
from executor.executors.exceptions import CustomDataError, LegacyExecutorError
from requests.adapters import HTTPAdapter
from requests.exceptions import RequestException
from requests.utils import get_environ_proxies, select_proxy
from urllib3.exceptions import ConnectTimeoutError
from urllib3.util import connection as urllib3_connection
from urllib3.util import parse_url

from unstract.core.network.ssrf import (
    REFUSED_INTERNAL_LITERAL,
    REFUSED_NON_PUBLIC,
    checked_addresses,
    is_retryable_refusal,
    safe_host,
    webhook_url_refusal,
)

logger = logging.getLogger(__name__)

# Opt-outs for installs that call their own internal services from prompts.
ALLOW_PRIVATE_ENV = "DYNAMIC_VARIABLE_URL_ALLOW_PRIVATE"
ALLOWED_HOSTS_ENV = "DYNAMIC_VARIABLE_URL_ALLOWED_HOSTS"
_TRUE_VALUES = ("1", "true", "yes", "on")
_FALSE_VALUES = ("", "0", "false", "no", "off")
_ALLOWED_SCHEMES = ("http", "https")
_HOST_NAME = re.compile(r"[a-z0-9_-]+(\.[a-z0-9_-]+)*")


def _normalize_host(host: str) -> str:
    """No brackets or trailing dot, lower-cased, IPs in canonical form.

    Both sides of the allowlist match go through here, so they compare alike.
    """
    host = host.strip("[]").rstrip(".").lower()
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return host


def _is_exact_host(host: str) -> bool:
    """A plain DNS name or an IP address: nothing that could act as a pattern."""
    if _HOST_NAME.fullmatch(host):
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


@lru_cache(maxsize=8)
def _parse_allow_private(raw: str) -> bool:
    value = raw.strip().lower()
    if not value:
        return True
    if value not in _TRUE_VALUES and value not in _FALSE_VALUES:
        logger.warning(
            "%s=%r is not recognised, so private destinations stay refused. "
            "Use one of %s.",
            ALLOW_PRIVATE_ENV,
            raw,
            ", ".join(_TRUE_VALUES),
        )
    return value in _TRUE_VALUES


def _allow_private() -> bool:
    """Whether internal destinations are allowed.

    Unset or empty means allowed, as for x2text's UNSTRUCTURED_URL_ALLOW_PRIVATE,
    so docker-compose installs that call internal services keep working; the
    Helm chart sets it to false. An unrecognised value refuses them.
    """
    return _parse_allow_private(os.environ.get(ALLOW_PRIVATE_ENV, ""))


@lru_cache(maxsize=8)
def _parse_allowed_hosts(raw: str) -> tuple[frozenset[str], tuple[str, ...]]:
    """The usable entries, and the positions of the entries that were ignored.

    An ignored entry is logged by its position in the comma-separated list
    (``entry 2``), never by its text: an entry is ignored because it is more
    than a host name, and that extra text can be a pasted password or token
    in any shape.
    """
    hosts = set()
    ignored: list[str] = []
    for position, entry in enumerate((e.strip() for e in raw.split(",")), start=1):
        if not entry:
            continue
        label = f"entry {position}"
        if "%" in entry:
            # An IPv6 zone id, bracketed or not, or a %-escape: not supported.
            logger.warning(
                "%s %s is not a bare host name and is ignored: it "
                "contains %% (no IPv6 zone ids or escapes).",
                ALLOWED_HOSTS_ENV,
                label,
            )
            ignored.append(label)
            continue
        try:
            # A bare IPv6 address has no brackets, so it cannot parse as a URL.
            ipaddress.ip_address(entry.strip("[]"))
            hosts.add(_normalize_host(entry))
            continue
        except ValueError:
            pass
        # Parse each entry the way a URL's host is parsed, so a unicode name
        # is punycoded on both sides. Matching is exact: anything beyond a
        # bare host (a port, path, user, wildcard) could never match one.
        try:
            parsed = parse_url(f"https://{entry}")
        except ValueError:
            parsed = None
        host = _normalize_host(parsed.host or "") if parsed else ""
        if (
            not host
            or parsed.port is not None
            or parsed.path
            or parsed.query is not None
            or parsed.fragment is not None
            or parsed.auth is not None
            or not _is_exact_host(host)
        ):
            logger.warning(
                "%s %s is not a bare host name and is ignored. Matching "
                "is exact: no wildcards, ports, paths or credentials.",
                ALLOWED_HOSTS_ENV,
                label,
            )
            ignored.append(label)
            continue
        hosts.add(host)
    return frozenset(hosts), tuple(ignored)


def _allowed_hosts() -> frozenset[str]:
    """Exact host names exempt from the address check, normalised."""
    return _parse_allowed_hosts(os.environ.get(ALLOWED_HOSTS_ENV, ""))[0]


def _opt_out_state() -> str:
    """For the refusal log: ``none``, ``active``, or ``invalid``.

    ``active`` means ALLOW_PRIVATE is on or at least one allowlist entry is
    usable. ``invalid`` means an ALLOW_PRIVATE value is not recognised, which
    wins over everything else, or neither opt-out is in effect although an
    allowlist entry was ignored. An explicit false is off, not invalid. Any ignored
    allowlist entries are named by position in every state, because the
    warning about them is logged only once per value.
    """
    ignored = _parse_allowed_hosts(os.environ.get(ALLOWED_HOSTS_ENV, ""))[1]
    note = f" (ignored: {', '.join(ignored)})" if ignored else ""
    allow_private = os.environ.get(ALLOW_PRIVATE_ENV, "").strip().lower()
    if allow_private and allow_private not in _TRUE_VALUES + _FALSE_VALUES:
        return "invalid" + note
    if _allow_private() or _allowed_hosts():
        return "active" + note
    return "invalid" + note if ignored else "none"


def _opt_out_covers(url: str) -> bool:
    """Whether an operator opt-out waives the address check for ``url``.

    The allowlist is matched against the host urllib3 parses, which is the one
    ``requests`` dials. (``requests`` also decodes a %-escape in the host, but
    no allowlist entry can contain ``%``, so such a host never matches.)

    An allowlisted name is never resolved here, so it is trusted wherever its
    DNS points: list only names no tenant can create or repoint.
    """
    if _allow_private():
        return True
    try:
        host = _normalize_host(parse_url(url).host or "")
    except ValueError:
        return False
    return host in _allowed_hosts()


def _dynamic_url_refusal(url: str) -> tuple[str | None, tuple[str, ...]]:
    """Why ``url`` may not be fetched (None if it may), and the checked
    addresses to connect to, in order, if the connection should be pinned.

    The shared guard decides. An opt-out (ALLOW_PRIVATE for every host, or
    the exact names in ALLOWED_HOSTS) waives only its address check: the URL
    still gets every syntactic check (scheme, credentials, parser
    disagreement) with no DNS lookup, and an internal literal is let through.
    A URL under an opt-out is not resolved here, so nothing is pinned.
    """
    if not _opt_out_covers(url):
        refusal, addresses = checked_addresses(url, allowed_schemes=_ALLOWED_SCHEMES)
        return refusal, _dial_order(addresses)
    refusal = webhook_url_refusal(url, allowed_schemes=_ALLOWED_SCHEMES, resolve=False)
    # resolve=False reports an internal literal as its last check, after every
    # syntactic one, so waiving it waives nothing else.
    return (None if refusal == REFUSED_INTERNAL_LITERAL else refusal), ()


def _dial_order(addresses: tuple[str, ...]) -> tuple[str, ...]:
    """The checked addresses to try, in the order urllib3 would try them.

    Unpinned, urllib3 asks only for IPv4 on a worker without IPv6, so IPv6
    addresses are dropped there, unless they are all there is.
    """
    if urllib3_connection.HAS_IPV6:
        return addresses
    return tuple(a for a in addresses if ":" not in a) or addresses


def _connect_failed(error: RequestException) -> bool:
    """Whether ``error`` is a failure to connect, so no request was sent."""
    cause = error.args[0] if error.args else None
    return isinstance(getattr(cause, "reason", None), ConnectTimeoutError)


def _post(url: str, data: str, addresses: tuple[str, ...]) -> pyrequests.Response:
    """POST without following redirects, pinned to ``addresses`` if any.

    A pinned POST tries each address in turn, moving on only when the
    connection itself failed, as urllib3 does across a name's addresses.
    """
    headers = {"Content-Type": "text/plain"}
    if addresses:
        headers["Host"] = _host_header(url)
    targets = addresses or (None,)
    for attempt, address in enumerate(targets, start=1):
        with pyrequests.Session() as session:
            if address is not None:
                adapter = _PinnedAdapter(address)
                session.mount("http://", adapter)
                session.mount("https://", adapter)
            try:
                # No redirects: a public URL could otherwise redirect to an
                # internal one after the check.
                return session.post(
                    url, data=data, headers=headers, timeout=30, allow_redirects=False
                )
            except RequestException as e:
                if attempt == len(targets) or not _connect_failed(e):
                    raise
    raise AssertionError("unreachable: the last attempt returns or raises")


class _PinnedAdapter(HTTPAdapter):
    """Connects to one checked address instead of resolving the host again.

    Without this the check and the connect each resolve the name, and a name
    that answers public to the check and internal to a second lookup
    (rebinding) reaches the internal address, whose reply then lands in the
    prompt. TLS still uses the URL's host for SNI and
    certificate verification, and the Host header is set by the caller.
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


def _proxy_for(url: str) -> str | None:
    """The proxy ``requests`` would send ``url`` through, honouring NO_PROXY.

    Decided on the prepared URL, as ``requests`` does, so an IDN host is
    matched against NO_PROXY in its ASCII (punycode) form.
    """
    prepared = pyrequests.Request("POST", url).prepare().url
    return select_proxy(prepared, get_environ_proxies(prepared))


def _host_header(url: str) -> str:
    parsed = parse_url(url)
    return f"{parsed.host}:{parsed.port}" if parsed.port else str(parsed.host)


# ---------------------------------------------------------------------------
# VariableReplacementHelper — low-level replacement logic
# ---------------------------------------------------------------------------


class VariableReplacementHelper:
    @staticmethod
    def replace_static_variable(
        prompt: str, structured_output: dict[str, Any], variable: str
    ) -> str:
        output_value = VariableReplacementHelper.check_static_variable_run_status(
            structure_output=structured_output, variable=variable
        )
        if not output_value:
            return prompt
        static_variable_marker_string = "".join(["{{", variable, "}}"])
        replaced_prompt: str = VariableReplacementHelper.replace_generic_string_value(
            prompt=prompt, variable=static_variable_marker_string, value=output_value
        )
        return replaced_prompt

    @staticmethod
    def check_static_variable_run_status(
        structure_output: dict[str, Any], variable: str
    ) -> Any:
        output = None
        try:
            output = structure_output[variable]
        except KeyError:
            logger.warning(
                "Prompt with %s is not executed yet. Unable to replace the variable",
                variable,
            )
        return output

    @staticmethod
    def replace_generic_string_value(prompt: str, variable: str, value: Any) -> str:
        formatted_value: str = value
        if not isinstance(value, str):
            formatted_value = VariableReplacementHelper.handle_json_and_str_types(value)
        replaced_prompt = prompt.replace(variable, formatted_value)
        return replaced_prompt

    @staticmethod
    def handle_json_and_str_types(value: Any) -> str:
        try:
            formatted_value = json.dumps(value)
        except ValueError:
            formatted_value = str(value)
        return formatted_value

    @staticmethod
    def identify_variable_type(variable: str) -> VariableType:
        custom_data_pattern = re.compile(VariableConstants.CUSTOM_DATA_VARIABLE_REGEX)
        if re.findall(custom_data_pattern, variable):
            return VariableType.CUSTOM_DATA

        dynamic_pattern = re.compile(VariableConstants.DYNAMIC_VARIABLE_URL_REGEX)
        if re.findall(dynamic_pattern, variable):
            return VariableType.DYNAMIC

        return VariableType.STATIC

    @staticmethod
    def replace_dynamic_variable(
        prompt: str, variable: str, structured_output: dict[str, Any]
    ) -> str:
        url = re.search(VariableConstants.DYNAMIC_VARIABLE_URL_REGEX, variable).group(0)
        data = re.findall(VariableConstants.DYNAMIC_VARIABLE_DATA_REGEX, variable)[0]
        output_value = VariableReplacementHelper.check_static_variable_run_status(
            structure_output=structured_output, variable=data
        )
        if not output_value:
            return prompt
        api_response: Any = VariableReplacementHelper.fetch_dynamic_variable_value(
            url=url, data=output_value
        )
        formatted_api_response: str = VariableReplacementHelper.handle_json_and_str_types(
            api_response
        )
        static_variable_marker_string = "".join(["{{", variable, "}}"])
        replaced_prompt: str = VariableReplacementHelper.replace_generic_string_value(
            prompt=prompt,
            variable=static_variable_marker_string,
            value=formatted_api_response,
        )
        return replaced_prompt

    @staticmethod
    def replace_custom_data_variable(
        prompt: str,
        variable: str,
        custom_data: dict[str, Any],
        is_ide: bool = True,
    ) -> str:
        custom_data_match = re.search(
            VariableConstants.CUSTOM_DATA_VARIABLE_REGEX, variable
        )
        if not custom_data_match:
            error_msg = "Invalid variable format."
            logger.error("%s: %s", error_msg, variable)
            raise CustomDataError(variable=variable, reason=error_msg, is_ide=is_ide)

        path_str = custom_data_match.group(1)
        path_parts = path_str.split(".")

        if not custom_data:
            error_msg = "Custom data is not configured."
            logger.error(error_msg)
            raise CustomDataError(variable=path_str, reason=error_msg, is_ide=is_ide)

        try:
            value = custom_data
            for part in path_parts:
                value = value[part]
        except (KeyError, TypeError) as e:
            error_msg = f"Key '{path_str}' not found in custom data."
            logger.error(error_msg)
            raise CustomDataError(
                variable=path_str, reason=error_msg, is_ide=is_ide
            ) from e

        variable_marker_string = "".join(["{{", variable, "}}"])
        replaced_prompt = VariableReplacementHelper.replace_generic_string_value(
            prompt=prompt,
            variable=variable_marker_string,
            value=value,
        )
        return replaced_prompt

    @staticmethod
    @lru_cache(maxsize=128)
    def _extract_variables_cached(prompt_text: str) -> tuple[str, ...]:
        return tuple(re.findall(VariableConstants.VARIABLE_REGEX, prompt_text))

    @staticmethod
    def extract_variables_from_prompt(prompt_text: str) -> list[str]:
        result = VariableReplacementHelper._extract_variables_cached(prompt_text)
        return list(result)

    @staticmethod
    def fetch_dynamic_variable_value(url: str, data: str) -> Any:
        """Fetch dynamic variable value from an external URL.

        Ported from prompt-service make_http_request, without the Flask error
        classes.
        """
        # The URL comes from a prompt, which any project member can edit, so
        # refuse internal and unresolvable destinations before dialling. The
        # messages reach the user, so they name only the host the user typed,
        # never what it resolved to.
        refusal, addresses = _dynamic_url_refusal(url)
        # The host the user typed, never the path, query or resolved address.
        host = safe_host(url)
        if refusal is not None:
            logger.warning(
                "Dynamic variable URL refused (host=%s, reason=%s, opt_out=%s)",
                host,
                refusal,
                _opt_out_state(),
            )
            if refusal in (REFUSED_NON_PUBLIC, REFUSED_INTERNAL_LITERAL) and not (
                _opt_out_covers(url)
            ):
                # An upgrade turns a working internal call into this refusal;
                # tell the operator which setting restores it.
                logger.warning(
                    "To allow internal hosts for dynamic variables, list them in "
                    "%s (only names no tenant can create or repoint), or set %s "
                    "on single-tenant installs.",
                    ALLOWED_HOSTS_ENV,
                    ALLOW_PRIVATE_ENV,
                )
            if is_retryable_refusal(refusal):
                logger.warning(
                    "If workers reach the internet only through a proxy that "
                    "does the dialling, they cannot resolve public names: list "
                    "the hosts in %s (only names no tenant can create or "
                    "repoint, since a listed name is not resolved), or set %s "
                    "on single-tenant installs.",
                    ALLOWED_HOSTS_ENV,
                    ALLOW_PRIVATE_ENV,
                )
                # A resolver outage, a mistyped host, or a proxy-only worker:
                # not a policy refusal, and not always the user's to fix.
                raise LegacyExecutorError(
                    message=(
                        f"Dynamic variable URL host {host} could not be "
                        "resolved by the worker. Check the address; if it is "
                        "correct, an administrator may need to allow this host."
                    ),
                    code=502,
                )
            # Under an opt-out only the URL's form can be refused, not its address.
            where = "" if _opt_out_covers(url) else ", to a public address"
            raise LegacyExecutorError(
                message=(
                    f"Dynamic variable URL host {host} is not allowed. It must "
                    f"be a plain http(s) URL, without credentials{where}."
                ),
                code=400,
            )
        # Where a proxy applies, the proxy dials the name and is the egress
        # control; otherwise connect to the addresses checked above rather
        # than resolving the name a second time.
        pinned: tuple[str, ...] = ()
        try:
            # Preparing the URL can raise, so decide inside the handler.
            pinned = () if _proxy_for(url) else addresses
            response = _post(url, data, pinned)
            response.raise_for_status()
            if 300 <= response.status_code < 400:
                # raise_for_status passes any 3xx, and is_redirect misses one
                # without a Location header; without this the 3xx body would
                # be substituted into the prompt.
                logger.warning(
                    "Dynamic variable URL returned %s, not followed (host=%s)",
                    response.status_code,
                    host,
                )
                raise LegacyExecutorError(
                    message=(
                        f"Dynamic variable URL host {host} returned a redirect, "
                        "which is not followed. Use the final URL instead."
                    ),
                    code=502,
                )
            if response.headers.get("content-type") == "application/json":
                return response.json()
            return response.text
        except RequestException as e:
            logger.error("HTTP request error fetching dynamic variable: %s", e)
            status_code = None
            if getattr(e, "response", None) is not None:
                status_code = getattr(e.response, "status_code", None)
            detail = str(e)
            if pinned and isinstance(e, (pyrequests.ConnectionError, pyrequests.Timeout)):
                # A pinned connection error names the address it dialled,
                # which the user's message must not; the log above keeps it.
                # Name the host instead, and keep the reason.
                for address in pinned:
                    detail = detail.replace(address, host)
            raise LegacyExecutorError(
                message=f"HTTP POST to {url} failed: {detail}",
                code=status_code or 500,
            ) from e


# ---------------------------------------------------------------------------
# VariableReplacementService — high-level orchestration
# ---------------------------------------------------------------------------


class VariableReplacementService:
    @staticmethod
    def is_variables_present(prompt_text: str) -> bool:
        return bool(
            len(VariableReplacementHelper.extract_variables_from_prompt(prompt_text))
        )

    @staticmethod
    def replace_variables_in_prompt(
        prompt: dict[str, Any],
        structured_output: dict[str, Any],
        prompt_name: str,
        tool_id: str = "",
        log_events_id: str = "",
        doc_name: str = "",
        custom_data: dict[str, Any] | None = None,
        is_ide: bool = True,
    ) -> str:
        from executor.executors.constants import PromptServiceConstants as PSKeys

        logger.info("[%s] Replacing variables in prompt: %s", tool_id, prompt_name)

        prompt_text = prompt[PSKeys.PROMPT]
        try:
            variable_map = prompt[PSKeys.VARIABLE_MAP]
            prompt_text = VariableReplacementService._execute_variable_replacement(
                prompt_text=prompt[PSKeys.PROMPT],
                variable_map=variable_map,
                custom_data=custom_data,
                is_ide=is_ide,
            )
        except KeyError:
            prompt_text = VariableReplacementService._execute_variable_replacement(
                prompt_text=prompt_text,
                variable_map=structured_output,
                custom_data=custom_data,
                is_ide=is_ide,
            )
        return prompt_text

    @staticmethod
    def _execute_variable_replacement(
        prompt_text: str,
        variable_map: dict[str, Any],
        custom_data: dict[str, Any] | None = None,
        is_ide: bool = True,
    ) -> str:
        variables: list[str] = VariableReplacementHelper.extract_variables_from_prompt(
            prompt_text=prompt_text
        )
        for variable in variables:
            variable_type = VariableReplacementHelper.identify_variable_type(
                variable=variable
            )
            if variable_type == VariableType.STATIC:
                prompt_text = VariableReplacementHelper.replace_static_variable(
                    prompt=prompt_text,
                    structured_output=variable_map,
                    variable=variable,
                )
            elif variable_type == VariableType.DYNAMIC:
                prompt_text = VariableReplacementHelper.replace_dynamic_variable(
                    prompt=prompt_text,
                    variable=variable,
                    structured_output=variable_map,
                )
            elif variable_type == VariableType.CUSTOM_DATA:
                prompt_text = VariableReplacementHelper.replace_custom_data_variable(
                    prompt=prompt_text,
                    variable=variable,
                    custom_data=custom_data or {},
                    is_ide=is_ide,
                )
        return prompt_text
