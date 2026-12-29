"""A workflow whose tool only ran through the tool runner fails with an explicit error."""

from unittest.mock import MagicMock, patch

import pytest
from unstract.workflow_execution.dto import ToolInstance, WorkflowDto
from unstract.workflow_execution.enums import LogLevel
from unstract.workflow_execution.exceptions import ContainerToolNotSupportedError
from unstract.workflow_execution.workflow_execution import WorkflowExecutionService

_SERVICE = "shared.workflow.execution.service.WorkerWorkflowExecutionService"


def _tool_instance(tool_id: str, image_name: str) -> ToolInstance:
    return ToolInstance(
        id=f"ti-{tool_id}",
        tool_id=tool_id,
        step=1,
        workflow="wf-1",
        metadata={},
        properties={},
        image_name=image_name,
        image_tag="0.0.80",
    )


@pytest.fixture
def execution_service():
    """A real WorkflowExecutionService; only its Redis client is stubbed."""
    with patch.object(
        WorkflowExecutionService, "_get_redis_client", return_value=MagicMock()
    ):
        service = WorkflowExecutionService(
            organization_id="org-1",
            workflow_id="wf-1",
            workflow=WorkflowDto(id="wf-1"),
            tool_instances=[_tool_instance("classify", "unstract/tool-classifier")],
            platform_service_api_key="key",
            file_execution_id="fe-1",
        )
    service.execution_id = "exec-1"
    return service


class TestContainerToolRejection:
    def test_error_names_the_tool_and_says_it_is_unsupported(self):
        message = str(ContainerToolNotSupportedError(["classify", "text_extractor"]))

        assert "'classify', 'text_extractor'" in message
        assert "no longer supported" in message
        assert "Prompt Studio" in message

    @patch("unstract.workflow_execution.workflow_execution.LogPublisher")
    def test_reject_publishes_the_error_to_the_execution_logs(
        self, log_publisher, execution_service
    ):
        with pytest.raises(ContainerToolNotSupportedError):
            execution_service.reject_container_tools()

        log_publisher.log_workflow.assert_called_once()
        args = log_publisher.log_workflow.call_args.args
        assert "'classify'" in args[1]
        assert args[2] == LogLevel.ERROR.value

    @patch("unstract.workflow_execution.workflow_execution.LogPublisher")
    @patch(f"{_SERVICE}._execute_structure_tool_workflow")
    def test_non_structure_workflow_is_rejected_before_any_tool_runs(
        self, execute_structure, _log_publisher, execution_service
    ):
        from shared.workflow.execution.service import WorkerWorkflowExecutionService

        with pytest.raises(ContainerToolNotSupportedError) as exc_info:
            WorkerWorkflowExecutionService()._build_and_execute_workflow(
                execution_service, "invoice.pdf"
            )

        assert exc_info.value.tool_ids == ["classify"]
        execute_structure.assert_not_called()

    @patch("unstract.workflow_execution.workflow_execution.LogPublisher")
    @patch(f"{_SERVICE}._execute_structure_tool_workflow")
    def test_structure_workflow_still_runs(
        self, execute_structure, _log_publisher, execution_service
    ):
        from shared.workflow.execution.service import WorkerWorkflowExecutionService

        execution_service.tool_instances = [
            _tool_instance("tool-uuid", "unstract/tool-structure")
        ]

        WorkerWorkflowExecutionService()._build_and_execute_workflow(
            execution_service, "invoice.pdf"
        )

        execute_structure.assert_called_once_with(
            execution_service, "invoice.pdf", False
        )

    @patch("unstract.workflow_execution.workflow_execution.LogPublisher")
    @patch(f"{_SERVICE}._prepare_workflow_input_file", return_value=None)
    @patch(f"{_SERVICE}._compile_workflow", return_value=True)
    def test_file_execution_fails_with_the_error_as_its_message(
        self, _compile, _prepare, _log_publisher, execution_service
    ):
        from shared.workflow.execution.service import WorkerWorkflowExecutionService

        worker_service = WorkerWorkflowExecutionService()
        context = MagicMock()
        context.file_data.manual_review_config = {}

        succeeded = worker_service._execute_workflow_with_service(
            execution_service=execution_service,
            file_processing_context=context,
            file_name="invoice.pdf",
            workflow_file_execution_id="",
            execution_id="exec-1",
            workflow_id="wf-1",
        )

        assert succeeded is False
        assert worker_service._last_execution_error == str(
            ContainerToolNotSupportedError(["classify"])
        )
