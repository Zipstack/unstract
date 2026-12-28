"""The log channel id stands in for the session key wherever it travels.

The session key is the HttpOnly session cookie's value, so the channel id must
never equal it, reveal it or be derivable without SECRET_KEY, while both ends
(the auth middleware and the socket server) must compute the same id.
"""

from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from logs_helper.log_service import LogService

from utils.log_channel import log_channel_id, log_channel_ids

SESSION = "abcdefghijklmnopqrstuvwxyz012345"


class LogChannelIdTest(SimpleTestCase):
    def test_is_stable_for_a_session(self) -> None:
        self.assertEqual(log_channel_id(SESSION), log_channel_id(SESSION))

    def test_is_not_the_session_key_and_does_not_contain_it(self) -> None:
        channel = log_channel_id(SESSION)

        self.assertNotEqual(channel, SESSION)
        self.assertNotIn(SESSION, channel)

    def test_differs_between_sessions(self) -> None:
        self.assertNotEqual(log_channel_id(SESSION), log_channel_id("b" * 32))

    def test_is_a_sha256_hex_digest(self) -> None:
        channel = log_channel_id(SESSION)

        self.assertEqual(len(channel), 64)
        int(channel, 16)

    def test_depends_on_the_secret_key(self) -> None:
        # Without SECRET_KEY, a session key cannot be turned into its channel.
        with override_settings(SECRET_KEY="one-secret-key-for-this-test-only"):
            first = log_channel_id(SESSION)
        with override_settings(SECRET_KEY="another-secret-key-for-this-test"):
            second = log_channel_id(SESSION)

        self.assertNotEqual(first, second)

    def test_no_session_has_no_channel(self) -> None:
        self.assertIsNone(log_channel_id(None))
        self.assertIsNone(log_channel_id(""))


class LogChannelIdsTest(SimpleTestCase):
    def test_without_fallbacks_is_only_the_current_channel(self) -> None:
        with override_settings(SECRET_KEY_FALLBACKS=[]):
            self.assertEqual(log_channel_ids(SESSION), [log_channel_id(SESSION)])

    def test_includes_the_channel_each_fallback_secret_derives(self) -> None:
        # A pod not yet restarted after a rotation derives with the old secret.
        old, new = "the-secret-before-rotation-xxxxxx", "the-secret-after-rotation-yyyyyy"
        with override_settings(SECRET_KEY=old):
            before = log_channel_id(SESSION)
        with override_settings(SECRET_KEY=new, SECRET_KEY_FALLBACKS=[old]):
            ids = log_channel_ids(SESSION)
            current = log_channel_id(SESSION)

        self.assertEqual(ids, [current, before])

    def test_no_session_has_no_channels(self) -> None:
        self.assertEqual(log_channel_ids(None), [])
        self.assertEqual(log_channel_ids(""), [])


class UiLogKeysTest(SimpleTestCase):
    def test_ui_log_keys_are_named_by_the_channel_not_the_session_key(self) -> None:
        key = LogService.generate_redis_key(session_key=SESSION)

        self.assertEqual(key, f"logs:{log_channel_id(SESSION)}")
        self.assertNotIn(SESSION, key)

    def test_sign_out_clears_channel_and_legacy_session_key_logs(self) -> None:
        with patch("logs_helper.log_service.CacheService.clear_cache") as clear:
            LogService.remove_logs_on_logout(session_key=SESSION)

        self.assertEqual(
            [c.kwargs["key_pattern"] for c in clear.call_args_list],
            [f"logs:{log_channel_id(SESSION)}*", f"logs:{SESSION}*"],
        )
