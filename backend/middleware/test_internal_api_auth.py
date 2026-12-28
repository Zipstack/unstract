"""Unit checks for the Bearer-key gate on ``/internal/`` paths.

Runs standalone like test_request_id.py: a minimal settings object when the
suite hasn't configured Django. Under the suite, the real settings are read and
the key is overridden per test.
"""

import json

import django
from django.conf import settings

if not settings.configured:
    settings.configure(INSTALLED_APPS=[], DATABASES={}, DEBUG=False)
    django.setup()

from django.test import RequestFactory, override_settings  # noqa: E402

from middleware.internal_api_auth import InternalAPIAuthMiddleware  # noqa: E402

INTERNAL_KEY = "per-install-internal-key"
INTERNAL_PATH = "/internal/v1/health/"


def _process(authorization: str | None) -> tuple[object, object]:
    headers = {} if authorization is None else {"HTTP_AUTHORIZATION": authorization}
    request = RequestFactory().get(INTERNAL_PATH, **headers)
    middleware = InternalAPIAuthMiddleware(lambda request: None)
    with override_settings(INTERNAL_SERVICE_API_KEY=INTERNAL_KEY, DEBUG=False):
        return request, middleware.process_request(request)


def _assert_rejected(response: object) -> None:
    assert response is not None
    assert response.status_code == 401
    assert json.loads(response.content)["error"]


def test_correct_bearer_key_is_accepted() -> None:
    request, response = _process(f"Bearer {INTERNAL_KEY}")
    assert response is None
    assert request.internal_service is True


def test_wrong_key_of_same_length_is_rejected() -> None:
    wrong = "x" * len(INTERNAL_KEY)
    request, response = _process(f"Bearer {wrong}")
    _assert_rejected(response)
    assert not getattr(request, "internal_service", False)


def test_wrong_key_of_different_length_is_rejected() -> None:
    _, response = _process(f"Bearer {INTERNAL_KEY}-extra")
    _assert_rejected(response)


def test_non_ascii_key_is_rejected_not_an_error() -> None:
    # compare_digest refuses non-ASCII str outright; the key is compared as
    # bytes so a caller-chosen value is a 401, never a 500.
    _, response = _process("Bearer clé-non-ascii")
    _assert_rejected(response)


def test_missing_authorization_header_is_rejected() -> None:
    _, response = _process(None)
    _assert_rejected(response)
