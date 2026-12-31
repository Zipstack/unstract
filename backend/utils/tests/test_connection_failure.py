"""A failed connection test never returns the remote service's own text."""

import logging
import socket
from types import SimpleNamespace

import pytest
import requests
from utils.connection_failure import FailureCategory, describe_connection_failure

from unstract.connectors.exceptions import ConnectorError, DestinationNotAllowedError
from unstract.sdk1.exceptions import SdkError

SECRET = "internal-body-4f1c"


def _wrapped(cause: Exception, wrapper: type = ConnectorError) -> Exception:
    try:
        raise wrapper(f"Error while connecting: {cause}") from cause
    except wrapper as e:
        return e


def _with_status(status: int) -> SdkError:
    return SdkError(SECRET, status_code=status)


def _http_error(status: int) -> requests.HTTPError:
    return requests.HTTPError(SECRET, response=SimpleNamespace(status_code=status))


def _boto_error(status: int) -> Exception:
    error = Exception(SECRET)
    error.response = {"ResponseMetadata": {"HTTPStatusCode": status}}
    return error


C = FailureCategory


@pytest.mark.parametrize(
    ("error", "category"),
    [
        (_with_status(401), C.AUTHENTICATION),
        (_with_status(404), C.NOT_FOUND),
        (_with_status(429), C.RATE_LIMITED),
        (_with_status(400), C.REJECTED),
        (_with_status(500), C.UNKNOWN),
        (_wrapped(_http_error(403)), C.AUTHENTICATION),
        (_wrapped(_boto_error(404)), C.NOT_FOUND),
        (_wrapped(requests.ConnectTimeout(SECRET)), C.TIMEOUT),
        (_wrapped(requests.ConnectionError(SECRET)), C.REFUSED),
        (_wrapped(ConnectionRefusedError(SECRET)), C.REFUSED),
        (_wrapped(socket.gaierror(SECRET)), C.NOT_FOUND),
        (_wrapped(PermissionError(SECRET)), C.AUTHENTICATION),
        # Database drivers say why only in the text.
        (_wrapped(Exception(f"{SECRET} password authentication failed")), C.AUTHENTICATION),
        (_wrapped(Exception(f"{SECRET} timeout expired")), C.TIMEOUT),
        (_wrapped(Exception(f'{SECRET} database "x" does not exist')), C.NOT_FOUND),
        (_wrapped(Exception(f"{SECRET} Connection refused")), C.REFUSED),
        (KeyError(SECRET), C.UNKNOWN),
    ],
)
def test_the_message_is_the_category_and_a_logged_reference(error, category, caplog):
    with caplog.at_level(logging.ERROR):
        message = describe_connection_failure(error, "adapter x")
    text, _, reference = message.partition(" Reference: ")
    assert text == category.value
    assert SECRET not in message
    # The reference finds the detail in the logs.
    assert reference.rstrip(".") in caplog.text
    assert SECRET in caplog.text


@pytest.mark.parametrize(
    "error",
    [
        DestinationNotAllowedError("The destination in 'host' is not allowed."),
        SdkError("The destination in 'host' is not allowed.", safe_to_show=True),
        _wrapped(DestinationNotAllowedError("The destination in 'host' is not allowed.")),
    ],
)
def test_a_message_marked_safe_is_returned_as_it_is(error):
    assert (
        describe_connection_failure(error, "x")
        == "The destination in 'host' is not allowed."
    )


def test_a_user_message_is_not_safe_by_itself():
    # Several connectors put the library's own error text in one.
    error = ConnectorError(SECRET, treat_as_user_message=True)
    assert SECRET not in describe_connection_failure(error, "x")


def test_an_error_that_causes_itself_ends():
    error = SdkError(SECRET)
    error.actual_err = error
    assert describe_connection_failure(error, "x").startswith(C.UNKNOWN.value)
