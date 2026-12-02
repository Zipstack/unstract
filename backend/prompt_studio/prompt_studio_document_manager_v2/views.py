from django.db.models import QuerySet
from rest_framework import serializers, viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.versioning import URLPathVersioning
from utils.filtering import FilterHelper

from prompt_studio.prompt_studio_core_v2.models import CustomTool
from prompt_studio.prompt_studio_document_manager_v2.serializers import (
    PromptStudioDocumentManagerSerializer,
)
from prompt_studio.prompt_studio_output_manager_v2.constants import (
    PromptStudioOutputManagerKeys,
)

from .models import DocumentManager


class PromptStudioDocumentManagerView(viewsets.ModelViewSet):
    versioning_class = URLPathVersioning
    serializer_class = PromptStudioDocumentManagerSerializer

    def get_queryset(self) -> QuerySet | None:
        filter_args = FilterHelper.build_filter_args(
            self.request,
            PromptStudioOutputManagerKeys.TOOL_ID,
        )
        queryset = None
        if filter_args:
            queryset = DocumentManager.objects.filter(
                tool__in=CustomTool.objects.for_user(self.request.user),
                **filter_args,
            )

        return queryset

    def _check_tool_access(self, serializer: serializers.Serializer) -> None:
        # The tool comes from the payload, which no queryset scope covers.
        tool = serializer.validated_data.get("tool")
        if (
            tool
            and not CustomTool.objects.for_user(self.request.user)
            .filter(pk=tool.pk)
            .exists()
        ):
            raise PermissionDenied

    def perform_create(self, serializer: serializers.Serializer) -> None:
        self._check_tool_access(serializer)
        super().perform_create(serializer)

    def perform_update(self, serializer: serializers.Serializer) -> None:
        self._check_tool_access(serializer)
        super().perform_update(serializer)
