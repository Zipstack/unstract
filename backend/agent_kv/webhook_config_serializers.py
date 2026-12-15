"""Validating a key's webhook setting. The credential is write-only."""

import re

from rest_framework import serializers

from agent_kv.execution_serializers import check_webhook_url
from unstract.core.notification_enums import AuthorizationType

_HEADER_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
#: Headers the HTTP client or the payload owns.
_RESERVED_HEADERS = frozenset(
    {
        "connection",
        "content-encoding",
        "content-length",
        "content-type",
        "expect",
        "host",
        "keep-alive",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
# Enforced on save because the HTTP client quotes an illegal header value in
# the exception it raises, which would put the credential in a log.
_TOKEN_RE = re.compile(r"[\x21-\x7e]+")
_HEADER_VALUE_RE = re.compile(r"[\x20-\x7e]+")


class AgentKVWebhookConfigSerializer(serializers.Serializer):
    """One key's webhook setting, replaced whole by each PUT.

    ``instance`` is the saved row, if any. Leaving ``authorization_key`` out
    keeps the saved one, but only for the URL it was saved with.
    """

    url = serializers.URLField(max_length=1024)
    authorization_type = serializers.ChoiceField(choices=AuthorizationType.choices())
    authorization_header = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=128
    )
    authorization_key = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=8192, write_only=True
    )

    def validate_url(self, value):
        return check_webhook_url(value, name="The webhook URL")

    def validate(self, data):
        auth_type = AuthorizationType(data["authorization_type"])
        if auth_type is AuthorizationType.CUSTOM_HEADER:
            self._check_header_name(data["authorization_header"])
        else:
            data["authorization_header"] = ""
        if auth_type is AuthorizationType.NONE:
            data["authorization_key"] = ""
        elif data["authorization_key"]:
            self._check_key(auth_type, data["authorization_key"])
        else:
            self._check_saved_key_may_be_kept(data["url"])
        return data

    @staticmethod
    def _check_header_name(name):
        if not _HEADER_NAME_RE.fullmatch(name) or name.lower() in _RESERVED_HEADERS:
            raise serializers.ValidationError(
                {
                    "authorization_header": (
                        "Enter a header name made of letters, digits, hyphens and "
                        "underscores. Headers such as Host and Content-Type "
                        "cannot be used."
                    )
                }
            )

    @staticmethod
    def _check_key(auth_type, key):
        if auth_type is AuthorizationType.BEARER:
            if not _TOKEN_RE.fullmatch(key):
                raise serializers.ValidationError(
                    {
                        "authorization_key": (
                            "A bearer token cannot contain spaces or special "
                            "characters. Enter the token alone, without 'Bearer'."
                        )
                    }
                )
        elif not _HEADER_VALUE_RE.fullmatch(key):
            raise serializers.ValidationError(
                {
                    "authorization_key": (
                        "The key can contain only printable ASCII characters."
                    )
                }
            )

    def _check_saved_key_may_be_kept(self, url):
        saved = self.instance
        if saved is None or saved.authorization_type == AuthorizationType.NONE.value:
            raise serializers.ValidationError(
                {"authorization_key": "Required for this authorization type."}
            )
        if saved.url != url:
            raise serializers.ValidationError(
                {
                    "authorization_key": (
                        "Enter the key again. The URL changed, and a saved key is "
                        "never sent to a different URL."
                    )
                }
            )
