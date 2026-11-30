"""A socket the connect handler refuses is refused outright and closed.

These drive the real server through the Engine.IO events a client's handshake
raises, with the transport replaced, so what reaches the client is what the
server would send: no CONNECT before the refusal, and the connection closed
after it rather than left for the client to close.
"""

from unittest.mock import MagicMock, patch

from django.conf import settings
from django.test import SimpleTestCase

from utils import log_events

EIO_SID = "eio-1"
SID = "sid-1"


class SocketRefusalTest(SimpleTestCase):
    def setUp(self) -> None:
        self.sio = log_events.sio
        self.eio = MagicMock()
        self.eio.generate_id.return_value = SID
        for target, attribute, value in (
            (self.sio, "eio", self.eio),
            # Initializing the manager starts its message queue listener.
            (self.sio, "manager_initialized", True),
            (log_events, "_track_session_socket", MagicMock(return_value=True)),
            (log_events, "_get_user_id", MagicMock(return_value=None)),
        ):
            patcher = patch.object(target, attribute, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self._forget_socket)

    def _forget_socket(self) -> None:
        if self.sio.manager.is_connected(SID, "/"):
            self.sio.manager.disconnect(SID, "/", ignore_queue=True)
        self.sio.environ.pop(EIO_SID, None)

    def _handshake(self, cookie: str | None) -> list[str]:
        """Packets the server sends for a client's connect to `/`."""
        environ = {"HTTP_COOKIE": cookie} if cookie else {}
        self.sio._handle_eio_connect(EIO_SID, environ)
        self.sio._handle_eio_message(EIO_SID, "0")
        return [c.args[1] for c in self.eio.send.call_args_list]

    def _assert_refused(self, sent: list[str]) -> None:
        self.assertEqual(sent, ['4{"message":"unauthorized"}'])
        self.eio.disconnect.assert_called_once_with(EIO_SID)
        self.assertFalse(self.sio.manager.is_connected(SID, "/"))
        self.assertEqual(self.sio.manager.get_rooms(SID, "/"), [])

    def test_socket_without_cookies_is_refused_and_closed(self) -> None:
        self._assert_refused(self._handshake(None))

    def test_socket_without_a_session_cookie_is_refused_and_closed(self) -> None:
        self._assert_refused(self._handshake("other=1"))

    def test_socket_with_a_malformed_session_cookie_is_refused_and_closed(
        self,
    ) -> None:
        cookie = f"{settings.SESSION_COOKIE_NAME}={'a' * 64}"
        self._assert_refused(self._handshake(cookie))

    def test_socket_that_cannot_be_tracked_is_refused_and_closed(self) -> None:
        log_events._track_session_socket.return_value = False
        cookie = f"{settings.SESSION_COOKIE_NAME}={'a' * 32}"
        self._assert_refused(self._handshake(cookie))

    def test_socket_with_a_session_cookie_is_accepted_and_kept(self) -> None:
        session = "a" * 32
        sent = self._handshake(f"{settings.SESSION_COOKIE_NAME}={session}")

        self.assertEqual(sent, [f'0{{"sid":"{SID}"}}'])
        self.eio.disconnect.assert_not_called()
        self.assertIn(session, self.sio.manager.get_rooms(SID, "/"))

    def test_refused_unknown_namespace_leaves_the_connection_open(self) -> None:
        # The connection may hold an accepted socket on `/`.
        self.sio._handle_eio_connect(EIO_SID, {})
        self.sio._handle_eio_message(EIO_SID, "0/other,")

        self.eio.disconnect.assert_not_called()
