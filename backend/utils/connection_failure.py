"""The message a failed adapter or connector test returns to the user.

A test dials an address the tenant chose, so the text of its error can hold
what that address answered. The user gets a fixed message for the kind of
failure and a reference; the error itself is logged under that reference.

An error marked ``safe_to_show`` (``SdkError``, ``ConnectorError``) has no
remote text in its message and is returned as it is.
"""

import logging
import uuid
from collections.abc import Iterator
from enum import StrEnum

logger = logging.getLogger(__name__)


class FailureCategory(StrEnum):
    AUTHENTICATION = "Authentication failed. Check the credentials and their permissions."
    TIMEOUT = "The connection timed out. Check the address and that it is reachable."
    NOT_FOUND = (
        "Not found. Check the address and the name of the model, bucket or database."
    )
    REFUSED = "Could not connect. Check the address and the port."
    RATE_LIMITED = "The service is limiting requests. Try again later."
    REJECTED = "The service rejected the request. Check the settings."
    UNKNOWN = "The connection test failed. Check the settings."


_BY_STATUS = {
    400: FailureCategory.REJECTED,
    401: FailureCategory.AUTHENTICATION,
    403: FailureCategory.AUTHENTICATION,
    404: FailureCategory.NOT_FOUND,
    408: FailureCategory.TIMEOUT,
    422: FailureCategory.REJECTED,
    429: FailureCategory.RATE_LIMITED,
    504: FailureCategory.TIMEOUT,
}

# Matched against exception class names, so no driver has to be imported.
# Timeouts come first: requests' ConnectTimeout is a ConnectionError too.
_BY_TYPE_NAME = (
    ("timeout", FailureCategory.TIMEOUT),
    ("authenticat", FailureCategory.AUTHENTICATION),
    ("permissionerror", FailureCategory.AUTHENTICATION),
    ("refresherror", FailureCategory.AUTHENTICATION),
    ("filenotfounderror", FailureCategory.NOT_FOUND),
    ("gaierror", FailureCategory.NOT_FOUND),
    ("connectionerror", FailureCategory.REFUSED),
    ("connecterror", FailureCategory.REFUSED),
    ("connectionserror", FailureCategory.REFUSED),
    ("servicerequesterror", FailureCategory.REFUSED),
)

# Database drivers raise one class for everything and say why only in the text.
_BY_TEXT = (
    (
        FailureCategory.AUTHENTICATION,
        (
            "authentication failed",
            "access denied",
            "login failed",
            "unauthorized",
            "invalid credentials",
            "incorrect username or password",
            "permission denied",
            "ora-01017",
        ),
    ),
    (FailureCategory.TIMEOUT, ("timed out", "timeout")),
    (
        FailureCategory.NOT_FOUND,
        (
            "could not translate host name",
            "name or service not known",
            "nodename nor servname",
            "unknown database",
            "does not exist",
            "not found",
        ),
    ),
    (
        FailureCategory.REFUSED,
        (
            "connection refused",
            "could not connect",
            "can't connect",
            "unable to connect",
            "network is unreachable",
            "no route to host",
        ),
    ),
)


def describe_connection_failure(error: Exception, subject: str) -> str:
    """The text to return for a failed test of ``subject``; logs the error."""
    causes = list(_causes(error))
    for cause in causes:
        if getattr(cause, "safe_to_show", False):
            logger.warning("Connection test of %s failed: %s", subject, cause)
            return str(cause)
    category = _category(causes)
    reference = uuid.uuid4().hex[:12]
    logger.error(
        "Connection test of %s failed (reference=%s, category=%s)",
        subject,
        reference,
        category.name,
        exc_info=error,
    )
    return f"{category.value} Reference: {reference}."


def _causes(error: BaseException) -> Iterator[BaseException]:
    """The error and the ones it was raised from, outermost first."""
    seen: set[int] = set()
    pending: list[object] = [error]
    while pending:
        current = pending.pop(0)
        if not isinstance(current, BaseException) or id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        pending += [current.__cause__, getattr(current, "actual_err", None)]


def _category(causes: list[BaseException]) -> FailureCategory:
    for cause in causes:
        category = _BY_STATUS.get(_http_status(cause) or 0) or _category_by_type(cause)
        if category:
            return category
    text = " ".join(str(cause) for cause in causes).lower()
    for category, phrases in _BY_TEXT:
        if any(phrase in text for phrase in phrases):
            return category
    return FailureCategory.UNKNOWN


def _http_status(error: BaseException) -> int | None:
    """The HTTP status an SDK or HTTP client put on its error, if any."""
    response = getattr(error, "response", None)
    if isinstance(response, dict):  # botocore
        response_status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    else:
        response_status = getattr(response, "status_code", None)
    candidates = [
        getattr(error, name, None) for name in ("status_code", "http_status", "code")
    ]
    for value in (*candidates, response_status):
        # Some drivers put their own codes, or a method, under these names.
        if isinstance(value, int) and 400 <= value < 600:
            return int(value)
    return None


def _category_by_type(error: BaseException) -> FailureCategory | None:
    names = [cls.__name__.lower() for cls in type(error).__mro__]
    for fragment, category in _BY_TYPE_NAME:
        if any(fragment in name for name in names):
            return category
    return None
