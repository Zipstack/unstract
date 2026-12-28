"""Request-level tests for /logout.

GET is v0's sign-out and answers with the auth service's redirect. POST is
v1's: DRF's SessionAuthentication enforces CSRF on it for a signed-in user, and
it answers 200 with that redirect's target, which a script caller can open
itself. The URL whitelist, the session and the CSRF
check all sit outside the view, so these go through the URLconf and the shipped
middleware with the real AuthenticationController.
"""

import secrets
from contextlib import AbstractContextManager
from unittest.mock import patch

from django.conf import settings
from django.contrib.sessions.models import Session
from django.http import HttpResponse, HttpResponseRedirect
from django.test import Client, TestCase, TransactionTestCase, override_settings

from account_v2.models import User

LOGOUT_URL = f"/{settings.PATH_PREFIX}/logout"
# Pinned rather than read from the environment: the built-in sign-out redirects
# here, and a cloud build's settings leave it None when the variable is unset.
WEB_APP_ORIGIN = "https://app.example.com"
# Shaped like the cloud auth plugin's answer: a cross-origin identity-provider
# sign-out that a fetch or XHR caller cannot follow.
IDP_LOGOUT_URL = "https://id.example.com/v2/logout?returnTo=https%3A%2F%2Fapp.example.com"


@override_settings(WEB_APP_ORIGIN_URL=WEB_APP_ORIGIN)
class LogoutEndpointTests(TestCase):
    def setUp(self) -> None:
        for target, value in (
            # Redis log cleanup, keyed by session; nothing to clean here.
            (
                "account_v2.authentication_controller.LogService.remove_logs_on_logout",
                None,
            ),
            # Pin the built-in auth service, as a cloud build installs a plugin.
            (
                "account_v2.authentication_plugin_registry."
                "AuthenticationPluginRegistry.is_plugin_available",
                False,
            ),
        ):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        user = User.objects.create_user(
            username="member@example.com",
            email="member@example.com",
            password=secrets.token_urlsafe(),
        )
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(user)

    def _send(self, method: str, csrf: bool = True) -> HttpResponse:
        headers = {}
        if csrf:
            token = secrets.token_hex(16)
            self.client.cookies[settings.CSRF_COOKIE_NAME] = token
            headers["HTTP_X_CSRFTOKEN"] = token
        return getattr(self.client, method)(LOGOUT_URL, **headers)

    def _signed_in(self) -> bool:
        return "_auth_user_id" in self.client.session

    def _idp_logout(self) -> AbstractContextManager:
        response = HttpResponseRedirect(IDP_LOGOUT_URL)
        response.delete_cookie("idp_hint")
        return patch(
            "account_v2.authentication_controller.AuthenticationService.user_logout",
            return_value=response,
        )

    def test_get_redirects_and_ends_session(self) -> None:
        response = self.client.get(LOGOUT_URL)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], WEB_APP_ORIGIN)
        self.assertFalse(self._signed_in())

    def test_post_with_csrf_token_returns_redirect_url_and_ends_session(self) -> None:
        response = self._send("post")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"redirect_url": WEB_APP_ORIGIN})
        self.assertFalse(self._signed_in())

    def test_get_passes_identity_provider_redirect_through(self) -> None:
        with self._idp_logout():
            response = self.client.get(LOGOUT_URL)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], IDP_LOGOUT_URL)
        self.assertFalse(self._signed_in())

    def test_post_returns_identity_provider_url_with_its_cookies(self) -> None:
        with self._idp_logout():
            response = self._send("post")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"redirect_url": IDP_LOGOUT_URL})
        self.assertIn("idp_hint", response.cookies)
        self.assertFalse(self._signed_in())

    def test_logout_ends_the_session_when_the_membership_cache_fails(self) -> None:
        with (
            patch(
                "account_v2.authentication_controller.UserSessionUtils."
                "get_organization_id",
                return_value="org-a",
            ),
            patch(
                "account_v2.authentication_controller.OrganizationMemberService."
                "remove_user_membership_in_organization_cache",
                side_effect=RuntimeError("cache down"),
            ),
        ):
            response = self.client.get(LOGOUT_URL)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self._signed_in())

    def test_logout_ends_the_session_even_when_it_fails(self) -> None:
        # The exception logger signals 5xx responses, which the test client
        # would otherwise re-raise instead of returning the response.
        self.client.raise_request_exception = False
        with patch(
            "account_v2.authentication_controller.AuthenticationService.user_logout",
            side_effect=RuntimeError("provider down"),
        ):
            response = self.client.get(LOGOUT_URL)
        self.assertEqual(response.status_code, 500)
        self.assertFalse(self._signed_in())

    def test_post_without_csrf_token_is_refused_and_keeps_session(self) -> None:
        response = self._send("post", csrf=False)
        self.assertEqual(response.status_code, 403)
        self.assertIn("CSRF", response.content.decode())
        self.assertTrue(self._signed_in())

    def test_other_methods_are_refused_and_keep_session(self) -> None:
        for method in ("put", "patch", "delete"):
            with self.subTest(method=method):
                self.assertEqual(self._send(method).status_code, 405)
                self.assertTrue(self._signed_in())


@override_settings(WEB_APP_ORIGIN_URL=WEB_APP_ORIGIN)
class LogoutSocketCleanupOrderTests(TransactionTestCase):
    """Both sign-out paths disconnect the session's sockets after it is gone.

    No enclosing transaction, as in production: `TestCase` wraps each test in
    one that is rolled back, so `on_commit` callbacks never run on their own.
    While the session row still exists, a reconnecting socket passes the
    connect checks, so cleanup that ran before the flush would leave it in.
    """

    def setUp(self) -> None:
        LogoutEndpointTests.setUp(self)
        self.key = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        self.row_existed: list[bool] = []
        patcher = patch(
            "account_v2.session_tracking._disconnect_session_sockets",
            side_effect=lambda key: self.row_existed.append(
                Session.objects.filter(session_key=key).exists()
            ),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_built_in_sign_out(self) -> None:
        self.client.get(LOGOUT_URL)

        self.assertEqual(self.row_existed, [False])

    def test_sign_out_after_an_identity_provider_logout(self) -> None:
        # A plugin's user_logout only answers the IdP redirect; the controller's
        # own sign-out is what ends the session.
        with LogoutEndpointTests._idp_logout(self):
            self.client.get(LOGOUT_URL)

        self.assertEqual(self.row_existed, [False])
