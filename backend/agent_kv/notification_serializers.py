"""Validating a SuperExtract API key's notification. The credential is write-only."""

import re

from notification_v2.enums import AuthorizationType
from notification_v2.models import SECRET_FIELD, Notification
from notification_v2.serializers import NotificationSerializer
from rest_framework import serializers
from utils.exceptions import InvalidEncryptionKey
from utils.input_sanitizer import validate_name_field

from agent_kv.execution_serializers import check_webhook_url
from agent_kv.serializers import masked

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
_HEADER_VALUE_RE = re.compile(r"[\x21-\x7e]([\x20-\x7e]*[\x21-\x7e])?")
#: Below this, the last four characters would be too much of the credential.
_MIN_LENGTH_TO_SHOW_TAIL = 12


class AgentKVKeyNotificationSerializer(NotificationSerializer):
    """``NotificationSerializer`` for a notification owned by a SuperExtract key.

    ``context["agent_kv_key"]`` is the owner. Leaving ``authorization_key`` out
    keeps the saved one, but only for the URL it was saved with.
    """

    url = serializers.URLField(max_length=200)
    authorization_header = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=255
    )
    authorization_key = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=8192,
        write_only=True,
    )
    authorization_key_masked = serializers.SerializerMethodField()

    class Meta(NotificationSerializer.Meta):
        exclude = ("pipeline", "api", "agent_kv_key", "authorization_secret")
        html_safe_fields = ("authorization_key",)

    def get_authorization_key_masked(self, notification) -> str | None:
        if notification.authorization_type == AuthorizationType.NONE.value:
            return None
        try:
            key = notification.credential or ""
        except InvalidEncryptionKey:
            key = ""  # Still listed, so that it can be replaced.
        return masked(key) if len(key) >= _MIN_LENGTH_TO_SHOW_TAIL else "****"

    def validate_name(self, value):
        value = validate_name_field(value, field_name="Notification name")
        same_name = Notification.objects.filter(
            name=value, agent_kv_key=self.context["agent_kv_key"]
        )
        if self.instance:
            same_name = same_name.exclude(id=self.instance.id)
        if same_name.exists():
            raise serializers.ValidationError(
                "This key already has a notification with this name."
            )
        return value

    def validate_url(self, value):
        return check_webhook_url(value, name="The webhook URL")

    def _validate_url(self, data):
        """Done by ``validate_url``, which is stricter."""

    def _validate_api_or_pipeline(self, data):
        """The owner is the key in the URL."""

    def _validate_authorization(self, data):
        saved = self.instance
        auth_type = AuthorizationType(
            data.get("authorization_type", getattr(saved, "authorization_type", None))
        )
        key = data.pop("authorization_key", None)
        if auth_type is AuthorizationType.CUSTOM_HEADER:
            self._check_header_name(
                data.get(
                    "authorization_header",
                    getattr(saved, "authorization_header", None),
                )
                or ""
            )
        else:
            data["authorization_header"] = ""
        if auth_type is AuthorizationType.NONE:
            data["authorization_secret"] = None
        elif key:
            self._check_key(auth_type, key)
            data["authorization_secret"] = {SECRET_FIELD: key}
        else:
            self._check_saved_key_may_be_kept(data, auth_type)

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

    def _check_saved_key_may_be_kept(self, data, auth_type):
        saved = self.instance
        if saved is None or saved.authorization_type == AuthorizationType.NONE.value:
            raise serializers.ValidationError(
                {"authorization_key": "Required for this authorization type."}
            )
        if data.get("url", saved.url) != saved.url:
            raise serializers.ValidationError(
                {
                    "authorization_key": (
                        "Enter the key again. The URL changed, and a saved key is "
                        "never sent to a different URL."
                    )
                }
            )
        try:
            key = saved.credential
        except InvalidEncryptionKey:
            key = None
        if not key:
            # One that can no longer be read can still be switched off.
            if data.get("is_active", saved.is_active):
                raise serializers.ValidationError(
                    {
                        "authorization_key": (
                            "The saved key can no longer be read. Enter it again."
                        )
                    }
                )
        elif auth_type.value != saved.authorization_type:
            self._check_key(auth_type, key)
