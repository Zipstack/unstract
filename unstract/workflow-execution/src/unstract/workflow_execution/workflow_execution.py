import logging
import time
from typing import Any

from unstract.core.cache.redis_client import create_redis_client
from unstract.core.pubsub_helper import LogPublisher
from unstract.workflow_execution.constants import StepExecution
from unstract.workflow_execution.dto import ToolInstance, WorkflowDto
from unstract.workflow_execution.enums import (
    ExecutionAction,
    ExecutionType,
    LogComponent,
    LogLevel,
    LogStage,
    LogState,
)
from unstract.workflow_execution.exceptions import (
    ContainerToolNotSupportedError,
    StopExecution,
)
from unstract.workflow_execution.execution_file_handler import ExecutionFileHandler

logger = logging.getLogger(__name__)


class WorkflowExecutionService:
    _redis_client = None

    @classmethod
    def _get_redis_client(cls):
        if cls._redis_client is None:
            cls._redis_client = create_redis_client(decode_responses=False)
        return cls._redis_client

    def __init__(
        self,
        organization_id: str,
        workflow_id: str,
        workflow: WorkflowDto,
        tool_instances: list[ToolInstance],
        platform_service_api_key: str,
        ignore_processed_entities: bool = False,
        file_execution_id: str | None = None,
    ) -> None:
        self.organization_id = organization_id
        self.workflow_id = workflow_id
        self.redis_con = self._get_redis_client()

        self.tool_instances = tool_instances
        self.ignore_processed_entities = ignore_processed_entities
        self.override_single_step = False
        self.execution_id: str = ""
        self.file_execution_id: str | None = file_execution_id
        self.messaging_channel: str | None = None
        self.input_files: list[str] = []
        self.log_stage: LogStage = LogStage.COMPILE

    def set_messaging_channel(self, messaging_channel: str) -> None:
        self.messaging_channel = messaging_channel

    def compile_workflow(self, execution_id: str) -> dict[str, Any]:
        """Compiling workflow Validating all steps and tool instances.

        Args:
            execution_id (str): execution id

        Returns:
            dict[str, Any]: compilation status
        """
        logger.info(f"Execution {execution_id}: compiling workflow started")
        self.log_stage = LogStage.COMPILE
        log_message = (
            f"Compiling workflow '{self.workflow_id}' of {len(self.tool_instances)} steps"
        )
        self.publish_log(log_message)

        try:
            self.execution_id = str(execution_id)
            self.file_handler = ExecutionFileHandler(
                self.workflow_id,
                self.execution_id,
                self.organization_id,
                file_execution_id=self.file_execution_id,
            )

            logger.info(f"Execution {execution_id}: compilation completed")
            log_message = (
                f"Workflow '{self.workflow_id}' is valid and is compiled successfully"
            )
            self.publish_log(log_message)

            return {
                "workflow": self.workflow_id,
                "success": True,
            }
        except Exception as error:
            self.publish_log(str(error), LogLevel.ERROR)
            return {
                "workflow": self.workflow_id,
                "problems": [str(error)],
                "success": False,
            }

    def reject_container_tools(self) -> None:
        """Fail a workflow whose tools could only run through the tool runner.

        Raises:
            ContainerToolNotSupportedError: always.
        """
        self.log_stage = LogStage.BUILD
        error = ContainerToolNotSupportedError(
            [tool_instance.tool_id for tool_instance in self.tool_instances]
        )
        logger.error(f"Execution {self.execution_id}: {error}")
        self.publish_log(str(error), LogLevel.ERROR)
        raise error

    def _handling_step_execution(self) -> None:
        """Handle step execution control during single-stepping mode. This
        function waits for user input to proceed to the next step, continue to
        the end of execution, or stop the execution.

        Raises:
            StopExecution: Raised when the user clicks on the stop button.
                Stops the execution immediately.
            RuntimeError: Raised when the user does not click on the
                next button within a specified time, leading to the
                termination of execution.
        """
        with self.redis_con as red:
            logger.info(f"Setting single stepping flag to {ExecutionAction.START.value}")
            red.setex(
                self.execution_id,
                StepExecution.CACHE_EXP_START_SEC,
                ExecutionAction.START.value,
            )
            logger.info("Waiting for user to click on next button")
            self.publish_update_log(
                state=LogState.NEXT,
                message="1",
                component=LogComponent.NEXT_STEP,
            )
            log_message = f"Execution '{self.execution_id}' is waiting for user input"
            self.publish_log(log_message)

            wait_for_user = 0
            while wait_for_user < StepExecution.WAIT_FOR_NEXT_TRIGGER:
                execution_value_in_byte = red.get(self.execution_id)
                execution_action = None
                execution_value = None
                if execution_value_in_byte is not None:
                    execution_value = execution_value_in_byte.decode("utf-8")
                if execution_value:
                    execution_action = ExecutionAction(execution_value)
                if execution_action == ExecutionAction.NEXT:
                    log_message = f"Execution '{self.execution_id}' Executing NEXT step"
                    self.publish_log(log_message)
                    break
                if execution_action == ExecutionAction.CONTINUE:
                    log_message = (
                        f"Execution '{self.execution_id}' "
                        "CONTINUE to the end of execution"
                    )
                    self.publish_log(log_message)
                    self.override_single_step = True
                    break
                if execution_action == ExecutionAction.STOP:
                    log_message = f"Execution '{self.execution_id}' STOPPING execution"
                    self.publish_log(log_message)
                    raise StopExecution("User clicked on stop button. Stopping execution")
                time.sleep(1)
                wait_for_user += 1
            red.delete(self.execution_id)
            if wait_for_user >= StepExecution.WAIT_FOR_NEXT_TRIGGER:
                message = (
                    f"User did not click on next button in "
                    f"{StepExecution.WAIT_FOR_NEXT_TRIGGER}.Stopping execution"
                )
                logger.info(message)
                raise RuntimeError(message)

    def _handle_execution_type(self, execution_type: ExecutionType) -> None:
        """Handling execution type Handling STEP and COMPLETE execution type.

        Args:
            execution_type (ExecutionType): ExecutionType
        """
        if execution_type == ExecutionType.STEP and not self.override_single_step:
            self._handling_step_execution()

    def publish_log(
        self,
        message: str,
        level: LogLevel = LogLevel.INFO,
        step: int | None = None,
        iteration: int | None = None,
        iteration_total: int | None = None,
    ) -> None:
        """Publishes regular logs for monitoring the execution of a workflow.

        Args:
            state (LogState): The state of the log, such as "RUN" or "COMPILE".
            message (str): The log message to be published.
            level (LogLevel, optional): The log level, such as "INFO"
            or "ERROR". Defaults to "INFO".
            step (int, optional): The step number of the workflow.
            Defaults to None.
            iteration (int, optional): The iteration number of the step.
            Defaults to None.
            iteration_total (int, optional):
            The total number of iterations for the step. Defaults to None.

        Returns:
            None
        """
        log_details = LogPublisher.log_workflow(
            self.log_stage.value,
            message,
            level.value,
            step=step,
            iteration=iteration,
            iteration_total=iteration_total,
            execution_id=self.execution_id,
            file_execution_id=self.file_execution_id,
            organization_id=self.organization_id,
        )
        LogPublisher.publish(self.messaging_channel, log_details)

    def publish_update_log(
        self,
        state: LogState,
        message: str,
        component: str | LogComponent | None = None,
    ) -> None:
        """Publishes update logs for monitoring the execution of a workflow.

        Args:
            state (LogState): The state of the log, such as "RUN" or "COMPILE".
            message (str): The log message to be published.
            component (LogComponent, optional): The component associated
            with the log. Defaults to None.

        Returns:
            None
        """
        if isinstance(component, LogComponent):
            component = component.value

        log_details = LogPublisher.log_workflow_update(state.value, message, component)
        LogPublisher.publish(self.messaging_channel, log_details)
