"""The webhook setting behind each row of the SuperExtract API keys screen."""

from django.db import transaction
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from utils.user_context import UserContext

from agent_kv.models import AgentKVKey, AgentKVWebhookConfig
from agent_kv.permissions import IsOrganizationAdmin
from agent_kv.webhook_config import SECRET_FIELD
from agent_kv.webhook_config_serializers import AgentKVWebhookConfigSerializer
from unstract.core.notification_enums import AuthorizationType


def _document(row) -> dict:
    """The setting as the API returns it: whether a key is saved, never the key."""
    return {
        "url": row.url if row else "",
        "authorization_type": (
            row.authorization_type if row else AuthorizationType.BEARER.value
        ),
        "authorization_header": row.authorization_header if row else "",
        "authorization_key_set": bool(
            row and row.authorization_type != AuthorizationType.NONE.value
        ),
    }


class AgentKVWebhookConfigView(APIView):
    """Read, replace or clear one key's webhook setting.

    Admin-only and organisation-scoped, like the key itself
    (`AgentKVKeyViewSet`). A key without a setting reads as an empty one
    rather than a 404, as `AgentKVHitlConfigView` does.
    """

    permission_classes = [IsAuthenticated, IsOrganizationAdmin]

    def _key(self, pk, *, lock=False):
        keys = AgentKVKey.objects.select_for_update() if lock else AgentKVKey.objects
        key = keys.filter(id=pk, organization=UserContext.get_organization()).first()
        if key is None:
            # The same answer for another organisation's key.
            raise NotFound("No such SuperExtract API key")
        return key

    @staticmethod
    def _row(key):
        # Deferred, so nothing here decrypts the credential, and a row whose
        # credential no longer decrypts can still be read and replaced.
        return (
            AgentKVWebhookConfig.objects.filter(key=key)
            .defer("authorization_secret")
            .first()
        )

    def get(self, request, pk=None):
        return Response(_document(self._row(self._key(pk))))

    def put(self, request, pk=None):
        # The key row is locked so that "keep the saved credential" is decided
        # against the URL being replaced, not one a concurrent save just wrote.
        with transaction.atomic():
            key = self._key(pk, lock=True)
            row = self._row(key)
            serializer = AgentKVWebhookConfigSerializer(row, data=request.data)
            serializer.is_valid(raise_exception=True)
            data = serializer.validated_data

            values = {
                "url": data["url"],
                "authorization_type": data["authorization_type"],
                "authorization_header": data["authorization_header"],
                "modified_by": request.user,
            }
            if data["authorization_key"]:
                values["authorization_secret"] = {SECRET_FIELD: data["authorization_key"]}
            elif data["authorization_type"] == AuthorizationType.NONE.value:
                values["authorization_secret"] = None

            if row is None:
                row = AgentKVWebhookConfig.objects.create(
                    key=key,
                    organization_id=key.organization_id,
                    created_by=request.user,
                    **values,
                )
            else:
                for field, value in values.items():
                    setattr(row, field, value)
                row.save(update_fields=list(values))
        return Response(_document(row))

    def delete(self, request, pk=None):
        AgentKVWebhookConfig.objects.filter(key=self._key(pk)).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
