"""Registry tools cannot be added to a workflow or pass pre-run validation.

Only tools exported from Prompt Studio can run. The registry JSONs keep their
entries so existing workflows still load, so the refusal has to happen where a
tool is picked, added, or validated before a run.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from rest_framework.serializers import ValidationError
from rest_framework.test import APIRequestFactory

from tool_instance_v2 import internal_views as _iv_mod
from tool_instance_v2 import serializers as _ser_mod
from tool_instance_v2 import tool_processor as _tp_mod
from unstract.workflow_execution.exceptions import ContainerToolNotSupportedError

ToolProcessor = _tp_mod.ToolProcessor
ToolInstanceSerializer = _ser_mod.ToolInstanceSerializer

REGISTRY_TOOL = "classify"
PROMPT_STUDIO_TOOL = "6f1c1d2e-3a4b-4c5d-8e9f-0a1b2c3d4e5f"


@pytest.fixture
def registry():
    """ToolRegistry knows only REGISTRY_TOOL."""
    instance = MagicMock()
    instance.get_tool_by_uid.side_effect = lambda uid: (
        MagicMock() if uid == REGISTRY_TOOL else None
    )
    with patch.object(_tp_mod, "ToolRegistry", return_value=instance):
        yield instance


class TestIsRegistryTool:
    def test_registry_tool(self, registry):
        assert ToolProcessor.is_registry_tool(REGISTRY_TOOL) is True

    def test_prompt_studio_tool(self, registry):
        assert ToolProcessor.is_registry_tool(PROMPT_STUDIO_TOOL) is False

    def test_ensure_tool_can_run_raises_for_a_registry_tool(self, registry):
        with pytest.raises(ContainerToolNotSupportedError) as exc_info:
            ToolProcessor.ensure_tool_can_run(REGISTRY_TOOL)
        assert exc_info.value.tool_ids == [REGISTRY_TOOL]

    def test_ensure_tool_can_run_passes_a_prompt_studio_tool(self, registry):
        ToolProcessor.ensure_tool_can_run(PROMPT_STUDIO_TOOL)


class TestToolList:
    def test_lists_only_prompt_studio_tools(self, registry):
        exported = [{"function_name": PROMPT_STUDIO_TOOL}]
        with patch.object(
            _tp_mod.PromptStudioRegistryHelper,
            "fetch_json_for_registry",
            return_value=exported,
        ):
            assert ToolProcessor.get_tool_list(MagicMock()) == exported
        registry.fetch_all_tools.assert_not_called()


class TestSerializerCreate:
    """The check runs in ``create``, after the view's permission gate."""

    def _create(self, tool_id: str):
        workflow = MagicMock()
        workflow.tool_instances.count.return_value = 0
        with (
            patch.object(_ser_mod.Workflow.objects, "get", return_value=workflow),
            patch.object(
                ToolProcessor,
                "get_tool_by_uid",
                side_effect=RuntimeError("tool looked up"),
            ) as get_tool,
        ):
            try:
                ToolInstanceSerializer().create(
                    {"workflow_id": "wf-1", "tool_id": tool_id}
                )
            finally:
                self.tool_looked_up = get_tool.called

    def test_adding_a_registry_tool_is_refused(self, registry):
        with pytest.raises(ValidationError) as exc_info:
            self._create(REGISTRY_TOOL)

        assert str(ContainerToolNotSupportedError([REGISTRY_TOOL])) in str(
            exc_info.value.detail
        )
        assert self.tool_looked_up is False

    def test_adding_a_prompt_studio_tool_goes_ahead(self, registry):
        with pytest.raises(RuntimeError, match="tool looked up"):
            self._create(PROMPT_STUDIO_TOOL)


class TestSerializerUpdate:
    def test_keeping_a_registry_tool_is_allowed(self, registry):
        serializer = ToolInstanceSerializer(instance=MagicMock(tool_id=REGISTRY_TOOL))
        assert serializer.validate_tool_id(REGISTRY_TOOL) == REGISTRY_TOOL

    def test_switching_to_a_registry_tool_is_refused(self, registry):
        serializer = ToolInstanceSerializer(
            instance=MagicMock(tool_id=PROMPT_STUDIO_TOOL)
        )
        with pytest.raises(ValidationError) as exc_info:
            serializer.validate_tool_id(REGISTRY_TOOL)
        assert str(ContainerToolNotSupportedError([REGISTRY_TOOL])) in str(
            exc_info.value.detail
        )

    def test_a_create_is_not_checked_during_field_validation(self, registry):
        assert ToolInstanceSerializer().validate_tool_id(REGISTRY_TOOL) == REGISTRY_TOOL


class TestValidateToolInstancesInternal:
    def _post(self, tool_id: str):
        tool = MagicMock(tool_id=tool_id, id="ti-1", step=1)
        queryset = MagicMock()
        queryset.select_related.return_value = queryset
        request = APIRequestFactory().post(
            "/internal/tool-instances/validate/",
            {"workflow_id": "wf-1", "tool_instances": ["ti-1"]},
            format="json",
        )
        with (
            patch.object(_iv_mod.ToolInstance.objects, "filter", return_value=queryset),
            patch.object(_iv_mod, "filter_queryset_by_organization", return_value=[tool]),
            patch.object(
                _iv_mod.ToolInstanceHelper,
                "ensure_adapter_ids_in_metadata",
                return_value={},
            ),
            patch.object(_iv_mod.ToolInstanceHelper, "validate_tool_settings"),
        ):
            return _iv_mod.validate_tool_instances_internal(request)

    def test_a_registry_tool_fails_validation_with_the_error(self, registry):
        response = self._post(REGISTRY_TOOL)

        assert response.status_code == 422
        assert response.data["errors"] == [
            {
                "tool_id": REGISTRY_TOOL,
                "tool_instance_id": "ti-1",
                "error": str(ContainerToolNotSupportedError([REGISTRY_TOOL])),
            }
        ]

    def test_a_prompt_studio_tool_passes_validation(self, registry):
        response = self._post(PROMPT_STUDIO_TOOL)

        assert response.status_code == 200
        assert response.data["success"] is True
