from typing import Any

from django.db.models import QuerySet
from rest_framework import viewsets
from rest_framework.exceptions import NotFound
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.versioning import URLPathVersioning
from utils.filtering import FilterHelper
from utils.uuid_validation import validated_uuid

from prompt_studio.prompt_studio_core_v2.models import CustomTool
from prompt_studio.prompt_studio_document_manager_v2.serializers import (
    PromptStudioDocumentManagerSerializer,
)
from prompt_studio.prompt_studio_output_manager_v2.constants import (
    PromptStudioOutputManagerKeys,
)

from .constants import PSDMKeys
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

    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        # The tool comes from the payload, which no queryset scope covers.
        # Checked before the serializer so an unshared tool and a missing one
        # both 404, as the project endpoints do.
        tool_id = request.data.get(PSDMKeys.TOOL)
        if tool_id is not None:
            tool_id = validated_uuid(tool_id, PSDMKeys.TOOL)
            if not CustomTool.objects.for_user(request.user).filter(pk=tool_id).exists():
                raise NotFound(detail="Tool not found.")
        return super().create(request, *args, **kwargs)
