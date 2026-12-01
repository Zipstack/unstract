"""The unread count is pushed to the user's socket room when it changes."""

from importlib import import_module
from unittest.mock import call, patch

from account_v2.models import Organization
from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.test import TestCase, override_settings
from permissions.tests.base import CoOwnerOrgTestMixin
from rest_framework.test import APIRequestFactory, force_authenticate
from utils import log_events
from utils.log_channel import log_channel_id, log_channel_ids
from utils.log_events import _session_rooms
from utils.user_context import UserContext

from inbox import service
from inbox.models import InboxItem
from inbox.views import InboxViewSet

# The request thread only enqueues; a background thread publishes.
EMIT = "inbox.service._submit"


def _pushed(emit, user) -> list[dict]:
    return [
        c.args[2]
        for c in emit.call_args_list
        if c.args[:2] == (f"user:{user.pk}", "inbox:unread")
    ]


class PushTests(CoOwnerOrgTestMixin, TestCase):
    def setUp(self) -> None:
        self._seed_org()
        self.addCleanup(UserContext.set_organization_identifier, None)
        # Never reach the real publisher thread or broker from these tests.
        patcher = patch(EMIT)
        patcher.start()
        self.addCleanup(patcher.stop)

    def notify(self, users, key) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            service.notify(
                users, kind=InboxItem.Kind.RESOURCE_SHARED, title="t", dedupe_key=key
            )

    def test_new_items_push_each_recipients_count(self) -> None:
        self.notify([self.viewer], "a")
        with patch(EMIT) as emit:
            self.notify([self.viewer, self.outsider], "b")
        org = {"organization_id": "org-a"}
        self.assertEqual(_pushed(emit, self.viewer), [{**org, "unread_count": 2}])
        self.assertEqual(_pushed(emit, self.outsider), [{**org, "unread_count": 1}])

    def test_count_is_for_the_items_organization(self) -> None:
        other = Organization.objects.create(
            name="org-b", display_name="Org B", organization_id="org-b"
        )
        InboxItem.objects.create(
            organization=other, user=self.viewer, kind="x", title="x", dedupe_key="o"
        )
        with patch(EMIT) as emit:
            self.notify([self.viewer], "a")
        self.assertEqual(_pushed(emit, self.viewer)[0]["unread_count"], 1)

    def test_read_and_read_all_push_the_new_count(self) -> None:
        self.notify([self.viewer], "a")
        self.notify([self.viewer], "b")
        item = InboxItem.objects.filter(user=self.viewer).first()
        factory = APIRequestFactory()

        def post(action, **kwargs):
            request = factory.post("/x/")
            force_authenticate(request, user=self.viewer)
            with self.captureOnCommitCallbacks(execute=True):
                InboxViewSet.as_view({"post": action})(request, **kwargs)

        with patch(EMIT) as emit:
            post("read", pk=str(item.pk))
            post("read_all")
        counts = [p["unread_count"] for p in _pushed(emit, self.viewer)]
        self.assertEqual(counts, [1, 0])

    def test_a_failing_push_does_not_fail_the_write(self) -> None:
        with patch(EMIT, side_effect=RuntimeError("redis down")):
            with self.assertLogs("inbox.service", "ERROR"):
                self.notify([self.viewer], "a")
        self.assertEqual(service.unread_count(self.viewer), 1)


class PublisherTests(TestCase):
    def test_full_backlog_drops_the_push_without_failing(self) -> None:
        import queue

        full = queue.Queue(maxsize=1)
        full.put(("room", "event", {}))
        with (
            patch.object(service, "_queue", full),
            patch.object(service, "_ensure_publisher"),
            patch.object(service, "_dropped", 0),
        ):
            with self.assertLogs("inbox.service", "WARNING"):
                service._submit("user:1", "inbox:unread", {"unread_count": 1})
        self.assertEqual(full.qsize(), 1)

    def test_publisher_emits_what_was_queued(self) -> None:
        import queue

        pending = queue.Queue(maxsize=10)
        pending.put(("user:1", "inbox:unread", {"unread_count": 1}))
        with (
            patch.object(service, "_queue", pending),
            patch("utils.log_events.sio") as sio,
        ):
            service._publish_next()
        sio.emit.assert_called_once_with(
            "inbox:unread", data={"data": {"unread_count": 1}}, room="user:1"
        )

    def test_a_failing_emit_is_logged_and_the_publisher_carries_on(self) -> None:
        import queue

        pending = queue.Queue(maxsize=10)
        pending.put(("user:1", "inbox:unread", {"unread_count": 1}))
        with (
            patch.object(service, "_queue", pending),
            patch("utils.log_events.sio") as sio,
        ):
            sio.emit.side_effect = RuntimeError("broker down")
            with self.assertLogs("inbox.service", "ERROR") as logs:
                service._publish_next()
        self.assertIn("user:1", logs.output[0])
        self.assertIn("broker down", logs.output[0])

    def test_publisher_thread_is_started_once_and_restarted_when_dead(self) -> None:
        with (
            patch.object(service, "_publisher", None),
            patch.object(service.threading, "Thread") as thread,
        ):
            thread.return_value.is_alive.return_value = True
            service._ensure_publisher()
            service._ensure_publisher()
            self.assertEqual(thread.call_count, 1)
            thread.assert_called_with(
                target=service._publish_forever, name="inbox-push", daemon=True
            )
            thread.return_value.start.assert_called_once()
            thread.return_value.is_alive.return_value = False
            service._ensure_publisher()
            self.assertEqual(thread.call_count, 2)

    def test_a_full_backlog_warns_once_until_it_drains(self) -> None:
        import queue

        full = queue.Queue(maxsize=1)
        full.put(("room", "event", {}))
        with (
            patch.object(service, "_queue", full),
            patch.object(service, "_ensure_publisher"),
            patch.object(service, "_dropped", 0),
        ):
            with self.assertLogs("inbox.service", "WARNING") as logs:
                service._submit("user:1", "inbox:unread", {})
                service._submit("user:2", "inbox:unread", {})
            self.assertEqual(len(logs.records), 1)
            # Room again: the next push gets through, says how many were
            # dropped, and resets the warning.
            full.get_nowait()
            with self.assertLogs("inbox.service", "WARNING") as logs:
                service._submit("user:3", "inbox:unread", {})
            self.assertIn("resumed after 2 dropped pushes", logs.output[0])
            with self.assertLogs("inbox.service", "WARNING") as logs:
                service._submit("user:4", "inbox:unread", {})
            self.assertEqual(len(logs.records), 1)


class ConnectTests(CoOwnerOrgTestMixin, TestCase):
    def setUp(self) -> None:
        self._seed_org()
        self.addCleanup(UserContext.set_organization_identifier, None)
        # It would close the test's own transaction, as the test client avoids.
        patcher = patch.object(log_events, "close_old_connections")
        self.close_old = patcher.start()
        self.addCleanup(patcher.stop)

    def assert_joined_only_the_session_rooms(self, enter, key: str) -> None:
        # Built from log_channel_ids, not _session_rooms, so a regression in
        # the function under test can't also move the expectation.
        joined = [c.args for c in enter.call_args_list]
        self.assertEqual(joined, [("sid-1", room) for room in log_channel_ids(key)])
        self.assertNotIn(key, [room for _, room in joined])

    def connect(self, session_key: str):
        environ = {"HTTP_COOKIE": f"{settings.SESSION_COOKIE_NAME}={session_key}"}
        with patch.object(log_events.sio, "enter_room") as enter:
            log_events.connect("sid-1", environ, None)
        return enter

    def session(self, **data) -> str:
        store = import_module(settings.SESSION_ENGINE).SessionStore()
        store.update(data)
        store.create()
        return store.session_key

    def signed_in(self, user, **overrides) -> str:
        """A session as login() leaves it, with any field overridden."""
        return self.session(
            **{
                SESSION_KEY: str(user.pk),
                BACKEND_SESSION_KEY: settings.AUTHENTICATION_BACKENDS[0],
                HASH_SESSION_KEY: user.get_session_auth_hash(),
                **overrides,
            }
        )

    def test_signed_in_socket_joins_its_users_room(self) -> None:
        key = self.signed_in(self.viewer)
        enter = self.connect(key)
        enter.assert_has_calls(
            [
                *(call("sid-1", room) for room in log_channel_ids(key)),
                call("sid-1", f"user:{self.viewer.pk}"),
            ]
        )
        self.assertNotIn(key, [c.args[1] for c in enter.call_args_list])

    def test_deactivated_user_joins_only_the_session_room(self) -> None:
        key = self.signed_in(self.viewer)
        self.viewer.is_active = False
        self.viewer.save(update_fields=["is_active"])
        self.assert_joined_only_the_session_rooms(self.connect(key), key)

    def test_session_from_before_a_password_change_joins_only_the_session_room(
        self,
    ) -> None:
        key = self.signed_in(self.viewer)
        self.viewer.set_password("a-new-password")
        self.viewer.save()
        self.assert_joined_only_the_session_rooms(self.connect(key), key)

    def test_session_without_a_hash_joins_only_the_session_room(self) -> None:
        key = self.signed_in(self.viewer, **{HASH_SESSION_KEY: ""})
        self.assert_joined_only_the_session_rooms(self.connect(key), key)

    def test_session_from_an_unconfigured_backend_joins_only_the_session_room(
        self,
    ) -> None:
        key = self.signed_in(self.viewer, **{BACKEND_SESSION_KEY: "no.such.Backend"})
        self.assert_joined_only_the_session_rooms(self.connect(key), key)

    def test_session_signed_with_a_fallback_secret_still_joins(self) -> None:
        key = self.signed_in(self.viewer)
        with override_settings(
            SECRET_KEY="rotated-" + settings.SECRET_KEY,
            SECRET_KEY_FALLBACKS=[settings.SECRET_KEY],
        ):
            enter = self.connect(key)
            # The current SECRET_KEY's room first, as the middleware's id is;
            # then the fallback's, which pods not yet restarted emit to.
            rooms = _session_rooms(key)
            current = log_channel_id(key)
        self.assertEqual(rooms[0], current)
        self.assertEqual(len(rooms), 2)
        self.assertNotIn(key, rooms)
        enter.assert_has_calls(
            [
                *(call("sid-1", room) for room in rooms),
                call("sid-1", f"user:{self.viewer.pk}"),
            ]
        )

    def test_session_read_drops_stale_connections(self) -> None:
        self.connect(self.session(other="x"))
        self.assertEqual(self.close_old.call_count, 2)

    def test_anonymous_session_joins_only_the_session_room(self) -> None:
        key = self.session(other="x")
        enter = self.connect(key)
        self.assert_joined_only_the_session_rooms(enter, key)

    def test_cookie_shaped_like_a_user_room_joins_nothing(self) -> None:
        environ = {"HTTP_COOKIE": f"{settings.SESSION_COOKIE_NAME}=user:{self.viewer.pk}"}
        with (
            patch.object(log_events.sio, "enter_room") as enter,
            patch.object(log_events.sio, "disconnect") as disconnect,
        ):
            log_events.connect("sid-1", environ, None)
        enter.assert_not_called()
        disconnect.assert_called_once_with("sid-1")

    def test_failing_session_store_joins_only_the_session_room(self) -> None:
        key = "a" * 32
        with patch.object(log_events, "import_module", side_effect=RuntimeError("db")):
            with self.assertLogs("utils.log_events", "ERROR"):
                enter = self.connect(key)
        self.assert_joined_only_the_session_rooms(enter, key)

    def test_cookie_not_shaped_like_a_session_key_is_never_looked_up(self) -> None:
        with patch.object(log_events, "import_module") as store:
            self.connect("ABCDEFGHIJKLMNOPQRSTUVWXYZ012345")
            self.connect("short1")
        store.assert_not_called()

    def test_unknown_session_joins_only_the_session_room(self) -> None:
        with self.assertLogs("utils.log_events", "INFO") as logs:
            enter = self.connect("n" * 32)
        self.assert_joined_only_the_session_rooms(enter, "n" * 32)
        self.assertTrue(any("no user room" in line for line in logs.output))
