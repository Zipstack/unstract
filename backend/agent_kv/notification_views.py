"""The notifications behind each row of the SuperExtract API keys screen."""

from django.db import transaction
from django.utils.functional import cached_property
from notification_v2.models import Notification
from rest_framework import viewsets
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from utils.user_context import UserContext

from agent_kv.models import AgentKVKey
from agent_kv.notification_serializers import AgentKVKeyNotificationSerializer
from agent_kv.permissions import IsOrganizationAdmin


class AgentKVKeyNotificationViewSet(viewsets.ModelViewSet):
    """Admin-only and organisation-scoped, like the key itself."""

    permission_classes = [IsAuthenticated, IsOrganizationAdmin]
    serializer_class = AgentKVKeyNotificationSerializer
    org_filter_paths = ["agent_kv_key__organization"]

    @cached_property
    def agent_kv_key(self):
        key = AgentKVKey.objects.filter(
            id=self.kwargs["key_id"], organization=UserContext.get_organization()
        ).first()
        if key is None:
            # The same answer for another organisation's key.
            raise NotFound("No such SuperExtract API key")
        return key

    def get_queryset(self):
        # Deferred, so a credential that no longer decrypts can be replaced.
        queryset = (
            Notification.objects.filter(agent_kv_key=self.agent_kv_key)
            .defer("authorization_secret")
            .order_by("created_at")
        )
        if self.action in ("update", "partial_update"):
            # Two edits at once could otherwise pair one's URL with the other's key.
            queryset = queryset.select_for_update(of=("self",))
        return queryset

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "agent_kv_key": self.agent_kv_key}

    def perform_create(self, serializer):
        serializer.save(agent_kv_key=self.agent_kv_key)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)
