"""The internal service key must not authenticate tenant routes.

``INTERNAL_SERVICE_API_KEY`` is a service-to-service credential for
``/internal/`` paths, checked there by InternalAPIAuthMiddleware as a Bearer
token. CustomAuthMiddleware, which guards the tenant ``/api/v1/...`` routes,
must not accept it in any header as a substitute for a user session.
"""

from django.conf import settings
from django.test import override_settings
from django.urls import path
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.response import Response
from rest_framework.test import APITestCase

from account_v2.models import Organization

ORG_ID = "org-a"
INTERNAL_KEY = "per-install-internal-key"


@api_view(["GET"])
@authentication_classes([SessionAuthentication])
@permission_classes([])
def _echo_view(request):
    return Response({"reached": True})


# OrganizationMiddleware strips the org segment before routing, so the view is
# registered on the stripped path while requests are made against the full one.
urlpatterns = [path("api/v1/unstract/echo/", _echo_view)]
ECHO_URL = f"/api/v1/unstract/{ORG_ID}/echo/"

# Trimmed from the production chain, preserving its relative order; pinned so
# the suite behaves the same whichever settings module is active.
_MIDDLEWARE = [
    "middleware.request_id.CustomRequestIDMiddleware",
    settings.TENANT_MIDDLEWARE,
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    settings.CUSTOM_AUTH_MIDDLEWARE,
]


@override_settings(
    ROOT_URLCONF=__name__,
    MIDDLEWARE=_MIDDLEWARE,
    INTERNAL_SERVICE_API_KEY=INTERNAL_KEY,
)
class InternalKeyOnTenantRouteTest(APITestCase):
    def setUp(self) -> None:
        Organization.objects.create(
            name=ORG_ID, display_name="Org A", organization_id=ORG_ID
        )

    def test_x_api_key_header_with_internal_key_is_rejected(self) -> None:
        resp = self.client.get(ECHO_URL, HTTP_X_API_KEY=INTERNAL_KEY)
        self.assertEqual(resp.status_code, 401)
        self.assertNotIn("reached", resp.json())

    def test_internal_key_as_bearer_is_rejected(self) -> None:
        # On tenant routes a Bearer token is a Platform API key, which the
        # internal key is not.
        resp = self.client.get(ECHO_URL, HTTP_AUTHORIZATION=f"Bearer {INTERNAL_KEY}")
        self.assertEqual(resp.status_code, 401)
        self.assertNotIn("reached", resp.json())
