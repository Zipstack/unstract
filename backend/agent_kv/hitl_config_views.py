"""The settings surface behind the Agent-KV keys screen.

One endpoint shape, two scopes: `.../keys/{id}/hitl-config/` is that key's
configuration and `.../hitl-config/` is the organisation default every key
without one inherits. The same serializer and the same semantics, so the
screen renders one form either way.

A GET that finds no row returns the empty configuration rather than a 404:
"this key has no configuration" is the normal state, not an error, and a
screen that has to treat 404 as a success case will eventually treat a real
404 as one too.
"""

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from utils.user_context import UserContext

from agent_kv.hitl_config_serializers import AgentKVHitlConfigSerializer
from agent_kv.models import AgentKVHitlConfig, AgentKVKey
from agent_kv.permissions import IsOrganizationAdmin


class AgentKVHitlConfigView(APIView):
    """Read, write or clear one scope's configuration.

    Admin-only, matching key management itself (`AgentKVKeyViewSet`): review
    routing decides what a human sees, so it belongs to whoever may mint the
    keys rather than to anyone holding one.
    """

    permission_classes = [IsAuthenticated, IsOrganizationAdmin]

    def _scope(self, key_id):
        """The key this request is about, or None for the organisation default.

        The key is fetched inside the current organisation. Without that scope
        an administrator of one organisation could address another's key by
        id and read or rewrite how its documents are reviewed.
        """
        if key_id is None:
            return None
        organization = UserContext.get_organization()
        return AgentKVKey.objects.get(id=key_id, organization=organization)

    def _row(self, key):
        organization = UserContext.get_organization()
        return AgentKVHitlConfig.objects.filter(
            organization=organization, key=key
        ).first()

    def get(self, request, pk=None):
        row = self._row(self._scope(pk))
        if row is None:
            return Response(
                {
                    "hitl_queue_name": "",
                    "hitl_rules": None,
                    "sync_with": AgentKVHitlConfig.SYNC_WITH_QUEUE,
                    "ttl_hours": None,
                }
            )
        return Response(AgentKVHitlConfigSerializer(row).data)

    def put(self, request, pk=None):
        key = self._scope(pk)
        row = self._row(key)
        serializer = AgentKVHitlConfigSerializer(row, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(
            organization=UserContext.get_organization(),
            key=key,
            modified_by=request.user,
            **({} if row else {"created_by": request.user}),
        )
        return Response(serializer.data)

    def delete(self, request, pk=None):
        """Clear this scope, so it inherits again.

        Deleting a KEY's row makes it fall back to the organisation default;
        deleting the default leaves keys with no configuration at all. Both
        are a 204 whether or not a row existed -- the caller asked for "no
        configuration here" and that is the state afterwards either way.
        """
        row = self._row(self._scope(pk))
        if row is not None:
            row.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
