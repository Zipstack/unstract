import logging
from typing import Any

from rest_framework.request import Request
from rest_framework.response import Response
from utils.request.constants import RequestConstants
from workflow_manager.workflow_v2.constants import WorkflowExecutionKey, WorkflowKey
from workflow_manager.workflow_v2.views import WorkflowViewSet

from pipeline_v2.constants import PipelineKey
from pipeline_v2.models import Pipeline
from pipeline_v2.pipeline_processor import PipelineProcessor

logger = logging.getLogger(__name__)


class PipelineManager:
    """Helps manage the execution and scheduling of pipelines."""

    @staticmethod
    def execute_pipeline(
        request: Request,
        pipeline_id: str,
        execution_id: str | None = None,
    ) -> Response:
        """Used to execute a pipeline.

        Args:
            pipeline_id (str): UUID of the pipeline to execute
            execution_id (Optional[str], optional):
                Uniquely identifies an execution. Defaults to None.
        """
        logger.info(f"Executing pipeline {pipeline_id}, execution: {execution_id}")
        pipeline: Pipeline = PipelineProcessor.initialize_pipeline_sync(pipeline_id)
        # TODO: Use DRF's request and as_view() instead
        request.data[WorkflowKey.WF_ID] = pipeline.workflow.id
        if execution_id is not None:
            request.data[WorkflowExecutionKey.EXECUTION_ID] = execution_id
        wf_viewset = WorkflowViewSet()
        return wf_viewset.execute(request=request, pipeline_guid=str(pipeline.pk))

    @staticmethod
    def get_pipeline_execution_data_for_scheduled_run(
        pipeline_id: str,
    ) -> dict[str, Any] | None:
        """Gets the required data to be passed while executing a pipeline Any
        changes to pipeline execution needs to be propagated here.

        Only ``data`` is consumed: the scheduler queues a Celery task from it
        rather than calling back into the backend over HTTP.
        """
        return {RequestConstants.DATA: {PipelineKey.PIPELINE_ID: pipeline_id}}
