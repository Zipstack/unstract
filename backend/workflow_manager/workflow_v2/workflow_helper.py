import json
import logging
import os
import time
import traceback
from dataclasses import dataclass
from typing import Any

from account_v2.constants import Common
from api_v2.models import APIDeployment
from celery import chord, current_task
from celery.result import AsyncResult
from configuration.enums import ConfigKey
from configuration.models import Configuration
from django.db import IntegrityError, connections
from pg_queue.producer import DEFAULT_PRIORITY as PG_DEFAULT_PRIORITY
from pg_queue.producer import enqueue_task as pg_enqueue_task
from pipeline_v2.models import Pipeline
from plugins import get_plugin
from plugins.workflow_manager.workflow_v2.utils import WorkflowUtil
from rest_framework import serializers
from tool_instance_v2.constants import ToolInstanceKey
from tool_instance_v2.models import ToolInstance
from tool_instance_v2.tool_instance_helper import ToolInstanceHelper
from utils.cache_service import CACHE_UNAVAILABLE_ERRORS, CacheService
from utils.constants import Account, CeleryQueue, FileProcessingQueue
from utils.local_context import StateStore
from utils.user_context import UserContext

from backend.celery_service import app as celery_app
from unstract.core.data_models import (
    LEGACY_TRANSPORT_KEY,
    LEGACY_TRANSPORT_VALUE,
    WorkloadType,
)
from unstract.workflow_execution.enums import LogStage
from workflow_manager.endpoint_v2.destination import DestinationConnector
from workflow_manager.endpoint_v2.dto import FileHash
from workflow_manager.endpoint_v2.models import WorkflowEndpoint
from workflow_manager.endpoint_v2.result_cache_utils import ResultCacheUtils
from workflow_manager.endpoint_v2.source import SourceConnector
from workflow_manager.execution.execution_cache_utils import ExecutionCacheUtils
from workflow_manager.utils.pipeline_utils import PipelineUtils
from workflow_manager.utils.workflow_log import WorkflowLog
from workflow_manager.workflow_v2.constants import (
    WorkflowErrors,
    WorkflowExecutionKey,
    WorkflowMessages,
)
from workflow_manager.workflow_v2.dto import ExecutionResponse, FileBatchData, FileData
from workflow_manager.workflow_v2.enums import (
    ExecutionStatus,
    SchemaEntity,
    SchemaType,
)
from workflow_manager.workflow_v2.exceptions import (
    InvalidRequest,
    WorkflowDoesNotExistError,
    WorkflowExecutionError,
    WorkflowExecutionNotExist,
)
from workflow_manager.workflow_v2.execution import WorkflowExecutionServiceHelper
from workflow_manager.workflow_v2.file_history_helper import FileHistoryHelper
from workflow_manager.workflow_v2.models.execution import WorkflowExecution
from workflow_manager.workflow_v2.models.workflow import Workflow

logger = logging.getLogger(__name__)

# Parameters to exclude when calling create_workflow_execution
# (the classmethod takes no **kwargs, so any task kwarg not a real parameter —
# incl. the 9e ``transport`` carried in the async_execute_bin payload — must be
# filtered out here before it reaches the legacy ``execute_workflow`` path).
EXECUTION_EXCLUDED_PARAMS = {
    "llm_profile_id",
    "hitl_queue_name",
    "hitl_packet_id",
    "custom_data",
    # Still carried on the dispatch payload as a rolling-deploy shim
    # (LEGACY_TRANSPORT_KEY), so it must never reach the legacy
    # ``execute_workflow`` signature, where it would raise as an unexpected kwarg.
    # Named through the constant so the shim's removal checklist finds this site.
    LEGACY_TRANSPORT_KEY,
}


@dataclass
class SyncWaitCache:
    """Whether one sync wait still reads the execution cache (UN-4706)."""

    use_cache: bool = True


class WorkflowHelper:
    @staticmethod
    def get_workflow_by_id(id: str) -> Workflow:
        try:
            workflow: Workflow = Workflow.objects.get(pk=id)
            return workflow
        except Workflow.DoesNotExist:
            logger.error(f"Error getting workflow: {id}")
            raise WorkflowDoesNotExistError()

    @staticmethod
    def active_project_workflow(workflow_id: str) -> Workflow:
        workflow: Workflow = WorkflowHelper.get_workflow_by_id(workflow_id)
        workflow.is_active = True
        workflow.save()
        return workflow

    @classmethod
    def get_file_batches(
        cls, input_files: dict[str, FileHash]
    ) -> list[list[tuple[str, FileHash]]]:
        """Split input files into batches for parallel processing.
        Distributes files as evenly as possible across the target number of batches.

        Args:
            input_files (dict[str, FileHash]): input files

        Returns:
            batches: batches of input files
        """
        json_serializable_files = {
            file_name: file_hash.to_json() for file_name, file_hash in input_files.items()
        }

        # Prepare batches of files for parallel processing
        organization = UserContext.get_organization()
        BATCH_SIZE = Configuration.get_value_by_organization(
            config_key=ConfigKey.MAX_PARALLEL_FILE_BATCHES, organization=organization
        )  # Max number of batches
        BATCH_SIZE = (
            int(BATCH_SIZE)
            if isinstance(BATCH_SIZE, int) or str(BATCH_SIZE).isdigit()
            else 1
        )
        file_items = list(json_serializable_files.items())

        # Calculate distribution
        num_files = len(file_items)
        # Target number of batches (can't exceed number of files)
        num_batches = min(BATCH_SIZE, num_files)
        # Guard against invalid batch sizes
        if num_batches <= 0:
            num_batches = 1

        # Round-robin distribution for maintaining order in case its sorted
        batches = [[] for _ in range(num_batches)]
        for i, file_item in enumerate(file_items):
            batch_index = i % num_batches
            batches[batch_index].append(file_item)
        # Remove empties when num_files < num_batches
        batches = [b for b in batches if b]

        return batches

    @classmethod
    def process_input_files(
        cls,
        workflow: Workflow,
        source: SourceConnector,
        destination: DestinationConnector,
        workflow_log: WorkflowLog,
        workflow_execution: WorkflowExecution,
        single_step: bool,
        input_files: dict[str, FileHash],
        organization_id: str,
        pipeline_id: str,
        scheduled: bool,
        execution_mode: tuple[str, str],
        use_file_history: bool,
        llm_profile_id: str | None,
        custom_data: dict[str, Any] | None = None,
    ) -> str | None:
        total_files = len(input_files)
        workflow_log.publish_initial_workflow_logs(total_files=total_files)

        workflow_execution.update_execution(
            status=ExecutionStatus.EXECUTING, increment_attempt=True
        )

        q_file_no_list = (
            WorkflowUtil.get_q_no_list(workflow, total_files) if total_files > 0 else []
        )

        if not input_files:
            logger.info(f"Execution {workflow_execution.id} no files to process")
            workflow_execution.update_execution(
                status=ExecutionStatus.COMPLETED,
            )
            PipelineUtils.update_pipeline_status(
                pipeline_id=pipeline_id, workflow_execution=workflow_execution
            )
            logger.info(
                f"Updated execution {workflow_execution.id} and pipeline {pipeline_id} status to COMPLETED"
            )
            return

        batches = cls.get_file_batches(input_files=input_files)
        batch_tasks = []
        mode = (
            execution_mode[1]
            if isinstance(execution_mode, tuple)
            else str(execution_mode)
        )
        result = None

        logger.info(
            f"Execution {workflow_execution.id} processing {total_files} files in {len(batches)} batches"
        )
        for batch in batches:
            # Convert all UUIDs to strings in batch_data
            file_data = FileData(
                workflow_id=str(workflow.id),
                source_config=source.get_config().to_json(),
                destination_config=destination.get_config().to_json(),
                execution_id=str(workflow_execution.id),
                single_step=single_step,
                organization_id=str(organization_id),
                pipeline_id=str(pipeline_id),
                scheduled=scheduled,
                execution_mode=mode,
                use_file_history=use_file_history,
                q_file_no_list=list(q_file_no_list) if q_file_no_list else [],
                llm_profile_id=llm_profile_id,
                custom_data=custom_data,
            )
            batch_data = FileBatchData(files=batch, file_data=file_data)

            # Determine the appropriate queue based on connection type
            is_api = (
                source.endpoint.connection_type == WorkflowEndpoint.ConnectionType.API
            )
            file_processing_queue = (
                FileProcessingQueue.API_FILE_PROCESSING
                if is_api
                else FileProcessingQueue.FILE_PROCESSING
            )

            # Send each batch to the dedicated file_processing queue
            batch_tasks.append(
                celery_app.signature(
                    "process_file_batch",
                    args=[batch_data.to_dict()],
                    queue=file_processing_queue,
                )
            )
        try:
            file_processing_callback_queue = (
                FileProcessingQueue.API_FILE_PROCESSING_CALLBACK
                if is_api
                else FileProcessingQueue.FILE_PROCESSING_CALLBACK
            )
            result = chord(batch_tasks)(
                celery_app.signature(
                    "process_batch_callback",
                    kwargs={
                        "execution_id": str(workflow_execution.id),
                        "organization_id": str(organization_id),
                    },
                    queue=file_processing_callback_queue,
                )
            )
            if not result:
                exception = f"Failed to queue execution task {workflow_execution.id}"
                logger.error(exception)
                raise WorkflowExecutionError(exception)
            logger.info(f"Execution {workflow_execution.id} task queued successfully")
        except Exception as e:
            cls._handle_execution_failure(workflow_execution, e)

    @staticmethod
    def _handle_execution_failure(
        workflow_execution: WorkflowExecution,
        error: Exception,
    ) -> None:
        """Handle workflow execution failure with subscription cleanup."""
        workflow_execution.update_execution(
            status=ExecutionStatus.ERROR,
            error=f"Error while processing files: {str(error)}",
        )

        organization_id = workflow_execution.workflow.organization.organization_id
        subscription_usage_plugin = get_plugin("subscription_usage")
        if subscription_usage_plugin:
            try:
                service = subscription_usage_plugin["service_class"]()
                service.handle_workflow_execution_failure(
                    organization_id=organization_id,
                    execution_id=str(workflow_execution.id),
                )
            except Exception as e:
                logger.exception(
                    f"Error in subscription usage plugin failure handler: {e}"
                )

        logger.error(
            f"Execution {workflow_execution.id} failed: {str(error)}", exc_info=True
        )

    @staticmethod
    def validate_tool_instances_meta(
        tool_instances: list[ToolInstance],
    ) -> None:
        for tool in tool_instances:
            # Ensure adapter IDs are resolved before validation
            user = tool.workflow.created_by
            migrated_metadata = ToolInstanceHelper.ensure_adapter_ids_in_metadata(
                tool, user=user
            )
            ToolInstanceHelper.validate_tool_settings(
                user=user,
                tool_uid=tool.tool_id,
                tool_meta=migrated_metadata,
            )

    @staticmethod
    def run_workflow(
        workflow: Workflow,
        workflow_execution: WorkflowExecution,
        hash_values_of_files: dict[str, FileHash] = {},
        organization_id: str | None = None,
        pipeline_id: str | None = None,
        scheduled: bool = False,
        single_step: bool = False,
        execution_mode: tuple[str, str] | None = None,
        use_file_history: bool = True,
        llm_profile_id: str | None = None,
        hitl_queue_name: str | None = None,
        packet_id: str | None = None,
        custom_data: dict[str, Any] | None = None,
    ) -> ExecutionResponse:
        tool_instances: list[ToolInstance] = (
            ToolInstanceHelper.get_tool_instances_by_workflow(
                workflow.id, ToolInstanceKey.STEP
            )
        )
        WorkflowHelper.validate_tool_instances_meta(tool_instances=tool_instances)
        execution_mode = execution_mode or WorkflowExecution.Mode.INSTANT
        execution_id = str(workflow_execution.id)
        workflow_log = WorkflowLog(
            execution_id=workflow_execution.id,
            organization_id=organization_id,
            log_stage=LogStage.INITIALIZE,
            pipeline_id=pipeline_id,
        )
        source = SourceConnector(
            workflow=workflow,
            execution_id=execution_id,
            workflow_log=workflow_log,
            use_file_history=use_file_history,
            organization_id=organization_id,
        )
        destination = DestinationConnector(
            workflow=workflow,
            execution_id=execution_id,
            workflow_log=workflow_log,
            use_file_history=use_file_history,
            hitl_queue_name=hitl_queue_name,
            packet_id=packet_id,
        )
        try:
            # Validating endpoints
            source.validate()
            destination.validate()
            # Execution Process
            input_files, total_files = source.list_files_from_source(hash_values_of_files)
            workflow_execution.total_files = total_files
            workflow_execution.save()
            WorkflowHelper.process_input_files(
                workflow=workflow,
                source=source,
                destination=destination,
                workflow_log=workflow_log,
                workflow_execution=workflow_execution,
                single_step=single_step,
                input_files=input_files,
                organization_id=organization_id,
                pipeline_id=pipeline_id,
                scheduled=scheduled,
                use_file_history=use_file_history,
                execution_mode=execution_mode,
                llm_profile_id=llm_profile_id,
                custom_data=custom_data,
            )
            api_results = []
            return ExecutionResponse(
                str(workflow.id),
                str(workflow_execution.id),
                workflow_execution.status,
                log_id=workflow_log.messaging_channel,
                error=workflow_execution.error_message,
                mode=workflow_execution.execution_mode,
                result=api_results,
            )
        except Exception as e:
            logger.error(f"Error executing workflow {workflow}: {e}")
            logger.error(f"Error {traceback.format_exc()}")
            workflow_execution.update_execution(
                status=ExecutionStatus.ERROR,
                error=str(e),
            )
            PipelineUtils.update_pipeline_status(
                pipeline_id=pipeline_id, workflow_execution=workflow_execution
            )
            raise

    @classmethod
    def get_status_of_async_task(
        cls,
        execution_id: str,
    ) -> ExecutionResponse:
        """Get celery task status.

        Args:
            execution_id (str): workflow execution id

        Raises:
            ExecutionDoesNotExistError: If execution is not found

        Returns:
            ExecutionResponse: _description_
        """
        execution: WorkflowExecution = WorkflowExecution.objects.get(id=execution_id)
        task_result = None
        result_acknowledged = execution.result_acknowledged
        # Prepare the initial response with the task's current status and result.
        if execution.is_completed:
            task_result = ResultCacheUtils.get_api_results(
                workflow_id=str(execution.workflow.id), execution_id=execution_id
            )
            cls.set_result_acknowledge(execution)

        result_response = ExecutionResponse(
            workflow_id=str(execution.workflow.id),
            execution_id=execution_id,
            execution_status=execution.status,
            result=task_result,
            result_acknowledged=result_acknowledged,
        )
        return result_response

    @staticmethod
    def set_result_acknowledge(execution: WorkflowExecution) -> None:
        """Mark the result as acknowledged and update the database.

        This method is called once the task has completed and its result is forgotten.
        It ensures that the task result is flagged as acknowledged in the database

        Args:
            execution (WorkflowExecution): WorkflowExecution instance
        """
        if not execution.result_acknowledged:
            # A DB-side queryset UPDATE of the single column, NOT execution.save():
            # a save() (even with update_fields) rewrites the whole row from this
            # possibly-stale object AND re-runs _handle_execution_cache(), which would
            # publish the stale in-memory status (e.g. EXECUTING+NULL) to Redis while
            # Postgres stays COMPLETED. Acknowledging a result must touch ONLY that
            # column and never the status/counters or the cache.
            WorkflowExecution.objects.filter(pk=execution.pk).update(
                result_acknowledged=True
            )
            execution.result_acknowledged = True
            logger.info(
                f"ExecutionID [{execution.id}] - Task {execution.task_id} acknowledged"
            )
        # Delete api results from cache
        ResultCacheUtils.delete_api_results(
            workflow_id=str(execution.workflow.id), execution_id=str(execution.id)
        )
        ExecutionCacheUtils.delete_execution(
            workflow_id=str(execution.workflow.id), execution_id=str(execution.id)
        )

    @classmethod
    def _get_execution_status(
        cls,
        workflow_id: str,
        execution_id: str,
        wait: SyncWaitCache | None = None,
    ) -> ExecutionStatus:
        # The cache only spares the DB a read per poll, so a Redis outage reads
        # the row instead of failing a sync wait the workflow may still finish
        # (UN-4706). Against an unresponsive node each failed read costs a
        # socket timeout the wait's 2s-per-poll budget does not count, so once
        # one fails, the rest of that wait (``wait``) reads only the row.
        execution_cache = None
        if wait is None or wait.use_cache:
            try:
                execution_cache = ExecutionCacheUtils.get_execution(
                    workflow_id=workflow_id, execution_id=execution_id
                )
            except CACHE_UNAVAILABLE_ERRORS:
                if wait is not None:
                    wait.use_cache = False
                logger.warning(
                    "Execution cache unavailable; reading the status of "
                    "execution %s from the DB%s",
                    execution_id,
                    " for the rest of this wait" if wait is not None else "",
                    exc_info=True,
                )
        if not execution_cache:
            # Read-only on a miss. Writing a rebuilt entry back could replace a
            # status a worker wrote (or an acknowledgement deleted) after this
            # read; the worker's next save() recreates the entry itself. The
            # cost: until then every 2 s poll reconnects (the wait loop releases
            # the connection before each sleep) and does one primary-key read,
            # for as long as the caller's timeout allows (API deployments cap it
            # at 300 s; the workflow page uses INSTANT_WF_POLLING_TIMEOUT).
            execution_model: WorkflowExecution = WorkflowExecution.objects.get(
                id=execution_id
            )
            return ExecutionStatus(execution_model.status)
        return execution_cache.status

    @staticmethod
    def _release_db_connection(*, quiet: bool = False) -> None:
        """Hand the request's DB connections back before a long sleep-poll.

        Django holds a connection for the whole request, and behind pgbouncer's
        session pool that pins a server connection for as long as the sync wait
        runs — up to the API timeout, doing nothing. The next ORM call
        reconnects lazily (and ``custom_db`` re-applies ``search_path``).

        Uses Django's own expiry check rather than a hard close, so it closes
        exactly what ``close_old_connections`` would: with no ``CONN_MAX_AGE``
        (today) every connection, and with persistent connections only expired
        ones. Unlike ``close_old_connections`` it never touches a connection
        with work in flight — an atomic block (e.g. ``ATOMIC_REQUESTS``) or
        autocommit turned off — since closing would discard that work.

        Args:
            quiet (bool): Log a skipped or failed release at DEBUG instead of
                WARNING. Callers pass it after the first poll, so one wait logs
                once rather than every 2 s.
        """
        level = logging.DEBUG if quiet else logging.WARNING
        for conn in connections.all(initialized_only=True):
            # `.autocommit`, not get_autocommit(): that one ensure_connection()s,
            # i.e. would open a connection only to close it.
            if conn.connection is None:
                continue
            if conn.in_atomic_block or not conn.autocommit:
                # WARNING on a wait's first poll: this undoes the release (e.g.
                # under ATOMIC_REQUESTS), and a capped session pool would then
                # starve. Later polls of the same wait log at DEBUG.
                logger.log(
                    level,
                    f"Keeping DB connection '{conn.alias}' through the sync wait: "
                    "a transaction is open, so it stays pinned for the whole wait",
                )
                continue
            # Never let the release abort the wait it is there to serve: a raise
            # here would land in the post-dispatch handler and return EXECUTING
            # without waiting (the UN-3602 failure mode).
            try:
                conn.close_if_unusable_or_obsolete()
            except Exception:
                logger.log(
                    level,
                    f"Could not release DB connection '{conn.alias}' before the "
                    "sync wait; continuing with it held",
                    exc_info=True,
                )

    @staticmethod
    def _dispatch_orchestrator_task(
        *,
        queue: str | None,
        args: list[Any],
        kwargs: dict[str, Any],
        org_schema: str,
    ) -> str | None:
        """Enqueue ``async_execute_bin`` on the PG queue; return its id.

        The returned id is the **bare** ``str(msg_id)`` — one format across entry
        paths, matching the worker PG dispatch (``PgDispatchHandle.id``).
        """
        is_api_execution = queue == CeleryQueue.CELERY_API_DEPLOYMENTS
        msg_id = pg_enqueue_task(
            task_name="async_execute_bin",
            # None → "celery" (general); else celery_api_deployments.
            queue=queue,
            args=args,
            kwargs=kwargs,
            # Two sentinels, deliberately: the row's org_id column is NOT NULL
            # (wants ""), while the fairness payload's org_id is str | None (a
            # missing org means "no segment", not the literal "None").
            org_id=org_schema or "",
            priority=PG_DEFAULT_PRIORITY,
            fairness={
                "org_id": org_schema or None,
                "workload_type": (
                    WorkloadType.API.value
                    if is_api_execution
                    else WorkloadType.NON_API.value
                ),
                "pipeline_priority": PG_DEFAULT_PRIORITY,
            },
        )
        return str(msg_id)

    @staticmethod
    def _record_dispatch_handle(
        *,
        execution_id: str,
        dispatch_handle: str | None,
        org_schema: str,
        file_count: int,
    ) -> None:
        """Persist the dispatch handle on the execution row.

        The ``pg_queue_message.msg_id`` goes into ``queue_message_id``
        (BigIntegerField). ``task_id`` stays NULL — it held the Celery task UUID
        and there is no Celery task on the PG path.
        """
        if not dispatch_handle:
            # PG always yields a truthy msg_id, so an empty handle means the
            # enqueue did not return one — record it rather than silently
            # leaving the execution without a handle.
            logger.warning(
                f"[{org_schema}] Empty dispatch handle for execution_id '{execution_id}'."
            )
            return
        # The handle is the bigint msg_id as a string. Parse defensively so a
        # malformed/future handle format surfaces its specific cause here
        # instead of being absorbed by the caller's generic guard.
        try:
            msg_id = int(dispatch_handle)
        except (TypeError, ValueError):
            logger.error(
                f"[{org_schema}] PG dispatch handle {dispatch_handle!r} is not "
                f"a valid bigint msg_id for execution_id '{execution_id}'; "
                "queue_message_id not recorded"
            )
            return
        WorkflowExecutionServiceHelper.update_execution_queue_message_id(
            execution_id=execution_id, queue_message_id=msg_id
        )
        logger.info(
            f"[{org_schema}] Job '{dispatch_handle}' enqueued for "
            f"execution_id '{execution_id}', '{file_count}' files"
        )

    @classmethod
    def execute_workflow_async(
        cls,
        workflow_id: str,
        execution_id: str,
        hash_values_of_files: dict[str, FileHash],
        timeout: int = -1,
        pipeline_id: str | None = None,
        queue: str | None = None,
        use_file_history: bool = True,
        llm_profile_id: str | None = None,
        hitl_queue_name: str | None = None,
        hitl_packet_id: str | None = None,
        custom_data: dict[str, Any] | None = None,
    ) -> ExecutionResponse:
        """Adding a workflow to the queue for execution.

        Args:
            workflow_id (str): workflowId
            execution_id (str): Execution ID
            timeout (int):  Celery timeout (timeout -1 : async execution)
            pipeline_id (Optional[str], optional): Optional pipeline. Defaults to None.
            queue (Optional[str]): Name of the celery queue to push into
            use_file_history (bool): Use FileHistory table to return results on already
                processed files. Defaults to True
            hitl_queue_name (str | None): Name of the HITL queue to push files to
            llm_profile_id (str, optional): LLM profile ID for overriding tool settings
            hitl_packet_id (str | None): Packet ID for packet-based HITL workflows

        Returns:
            ExecutionResponse: Existing status of execution
        """
        # Defined before the try so the handler can tell a pre-dispatch failure
        # (mark ERROR) from a post-dispatch one (orchestrator already running).
        dispatched = False
        try:
            file_hash_in_str = {
                key: value.to_json() for key, value in hash_values_of_files.items()
            }
            org_schema = UserContext.get_organization_identifier()
            log_events_id = StateStore.get(Common.LOG_EVENTS_ID)
            # Resolve the transport this execution rides (9e) and carry it in the
            # task payload — the pipeline reads it to stay on one transport
            # end-to-end. Flipt (gated by the env master-switch) decides; fails
            # closed to "celery".
            #
            dispatch_args = [
                org_schema,  # schema_name
                workflow_id,  # workflow_id
                execution_id,  # execution_id
                file_hash_in_str,  # hash_values_of_files
            ]
            dispatch_kwargs = {
                "scheduled": False,
                "execution_mode": None,
                "pipeline_id": pipeline_id,
                "log_events_id": log_events_id,
                "use_file_history": use_file_history,
                "llm_profile_id": llm_profile_id,
                "hitl_queue_name": hitl_queue_name,
                "hitl_packet_id": hitl_packet_id,
                "custom_data": custom_data,
                # Rolling-deploy shim: see LEGACY_TRANSPORT_KEY.
                LEGACY_TRANSPORT_KEY: LEGACY_TRANSPORT_VALUE,
            }
            dispatch_handle = cls._dispatch_orchestrator_task(
                queue=queue,
                args=dispatch_args,
                kwargs=dispatch_kwargs,
                org_schema=org_schema or "",
            )
            # Past this point the orchestrator is on its transport: a failure in
            # the bookkeeping below must NOT flip the (now-running) row to ERROR.
            dispatched = True

            # Record dispatch as a POSITIVE fact, before any bookkeeping that can
            # fail. The undispatched sweep used to infer "never dispatched" from
            # `task_id IS NULL AND queue_message_id IS NULL`, which the three paths
            # below all reach on a RUNNING execution — the swallowed exception around
            # _record_dispatch_handle, and its two early returns for an empty or
            # unparseable handle. This single write sits upstream of all three, so the
            # sweep can ask a question with a true answer instead of guessing.
            #
            # Its own try/except for the same reason the handle write has one: we are
            # past the point of no return and nothing here may abort the caller. If it
            # fails we are back to the old ambiguity for this one execution, which is
            # strictly no worse than before.
            try:
                WorkflowExecutionServiceHelper.mark_dispatched(execution_id)
            except Exception:
                logger.exception(
                    f"[{org_schema}] Failed to stamp dispatched_at for execution "
                    f"'{execution_id}'; continuing — the orchestrator is already "
                    "running. This row is now indistinguishable from an undispatched "
                    "one and may be terminalised by the undispatched sweep."
                )

            workflow_execution: WorkflowExecution = WorkflowExecution.objects.get(
                id=execution_id
            )
            # Record the PG msg_id on the row. Best-effort, in its OWN
            # try/except: it must NEVER abort the synchronous timeout wait below.
            # (Writing a bigint msg_id into the UUID task_id used to raise
            # ValueError inside update_execution_task (UUID coercion on save),
            # which bubbled to the post-dispatch handler and silently skipped the
            # wait — so every PG-routed API deployment ignored `timeout`.)
            try:
                cls._record_dispatch_handle(
                    execution_id=execution_id,
                    dispatch_handle=dispatch_handle,
                    org_schema=org_schema or "",
                    file_count=len(hash_values_of_files),
                )
            except Exception:
                logger.exception(
                    f"[{org_schema}] Failed to record dispatch handle for "
                    f"execution '{execution_id}'; continuing — the orchestrator "
                    "is already running"
                )

            execution_status = workflow_execution.status
            if timeout > -1:
                first_poll = True
                wait_cache = SyncWaitCache()
                while not ExecutionStatus.is_completed(execution_status) and timeout > 0:
                    # Before every sleep, not just the first: a cache miss in
                    # _get_execution_status reads the row and reopens one.
                    cls._release_db_connection(quiet=not first_poll)
                    first_poll = False
                    time.sleep(2)
                    timeout -= 2

                    execution_status = cls._get_execution_status(
                        workflow_id=workflow_id,
                        execution_id=execution_id,
                        wait=wait_cache,
                    )
            if ExecutionStatus.is_completed(execution_status):
                # Fetch the object agian to get the latest status.
                workflow_execution = WorkflowExecution.objects.get(id=execution_id)
                task_result = ResultCacheUtils.get_api_results(
                    workflow_id=workflow_id, execution_id=execution_id
                )
                cls.set_result_acknowledge(workflow_execution)
            else:
                task_result = None
            return ExecutionResponse(
                workflow_id,
                execution_id,
                execution_status,
                result=task_result,
            )
        except Exception as error:
            if dispatched:
                # The orchestrator is already enqueued/running on its transport, so
                # a post-dispatch bookkeeping failure (status read / poll / result
                # fetch) must not mark the execution ERROR — the orchestrator owns
                # the status now. (The old Celery-only TimeoutError handler is
                # dropped: the wait loop is a manual poll, not AsyncResult.get, so
                # it never raised; this generic handler covers any stray case.)
                logger.exception(
                    f"[{org_schema}] Post-dispatch bookkeeping failed for execution "
                    f"'{execution_id}' (orchestrator already enqueued on the PG "
                    f"queue); not marking ERROR"
                )
                return ExecutionResponse(
                    workflow_id, execution_id, ExecutionStatus.EXECUTING.value
                )
            marked = WorkflowExecutionServiceHelper.update_execution_err(
                execution_id, str(error)
            )
            logger.exception(
                f"Error while enqueuing async job for WF '{workflow_id}', "
                f"execution '{execution_id}'"
            )
            return ExecutionResponse(
                workflow_id,
                execution_id,
                # An aborted run stays STOPPED.
                marked.status if marked else ExecutionStatus.ERROR.value,
                error=str(error),
            )

    @staticmethod
    @celery_app.task(
        name="async_execute_bin",
        max_retries=0,
    )
    def execute_bin(
        schema_name: str,
        workflow_id: str,
        execution_id: str,
        hash_values_of_files: dict[str, dict[str, Any]],
        scheduled: bool = False,
        execution_mode: tuple[str, str] | None = None,
        pipeline_id: str | None = None,
        use_file_history: bool = True,
        **kwargs: dict[str, Any],
    ) -> list[Any] | None:
        """Celery task entry point for async workflow execution.

        Dispatches to execute_workflow which builds and sends the
        chord to v2 file_processing / callback workers.
        """
        task_id = current_task.request.id
        StateStore.set(Account.ORGANIZATION_ID, schema_name)
        return WorkflowHelper.execute_workflow(
            organization_id=schema_name,
            task_id=task_id,
            workflow_id=workflow_id,
            execution_id=execution_id,
            hash_values_of_files=hash_values_of_files,
            scheduled=scheduled,
            execution_mode=execution_mode,
            pipeline_id=pipeline_id,
            use_file_history=use_file_history,
            **kwargs,
        )

    @staticmethod
    def execute_workflow(
        organization_id: str,
        task_id: str,
        workflow_id: str,
        execution_id: str,
        hash_values_of_files: dict[str, str],
        scheduled: bool = False,
        execution_mode: tuple[str, str] | None = None,
        pipeline_id: str | None = None,
        use_file_history: bool = True,
        **kwargs: dict[str, Any],
    ) -> list[Any] | None:
        """Asynchronous Execution By celery.

        Args:
            schema_name (str): schema name to get Data
            workflow_id (str): Workflow Id
            execution_id (Optional[str], optional): Id of the execution.
                Defaults to None.
            scheduled (bool, optional): Represents if it is a scheduled
                execution. Defaults to False.
            execution_mode (Optional[WorkflowExecution.Mode]):
                WorkflowExecution Mode. Defaults to None.
            pipeline_id (Optional[str], optional): Id of pipeline.
                Defaults to None.
            use_file_history (bool): Use FileHistory table to return results on already
                processed files. Defaults to True

        Kwargs:
            log_events_id (str): Session ID of the user, helps establish
                WS connection for streaming logs to the FE

        Returns:
            dict[str, list[Any]]: Returns a dict with result from
                workflow execution
        """
        logger.info(
            f"Executing for execution_id: {execution_id}, task_id: {task_id}, "
            f"org: {organization_id}, workflow_id: {workflow_id}, "
            f"files: {len(hash_values_of_files)}"
        )
        hash_values = {
            key: FileHash.from_json(value) for key, value in hash_values_of_files.items()
        }
        workflow = Workflow.objects.get(id=workflow_id)
        # TODO: Make use of WorkflowExecution.get_or_create()
        try:
            # Filter out parameters that create_workflow_execution doesn't accept
            filtered_kwargs = {
                k: v for k, v in kwargs.items() if k not in EXECUTION_EXCLUDED_PARAMS
            }
            workflow_execution = WorkflowExecutionServiceHelper.create_workflow_execution(
                workflow_id=workflow_id,
                single_step=False,
                pipeline_id=pipeline_id,
                mode=WorkflowExecution.Mode.QUEUE,
                execution_id=execution_id,
                total_files=len(hash_values),
                **filtered_kwargs,  # type: ignore
            )
        except IntegrityError:
            # Use existing instance on retry attempt
            workflow_execution = WorkflowExecution.objects.get(pk=execution_id)
        WorkflowExecutionServiceHelper.update_execution_task(
            execution_id=execution_id, task_id=task_id
        )
        try:
            hitl_packet_id_from_kwargs = kwargs.get("hitl_packet_id")
            logger.info(
                f"Starting workflow execution: workflow_id={workflow_id}, execution_id={execution_id}, hitl_queue_name={kwargs.get('hitl_queue_name')}, hitl_packet_id={hitl_packet_id_from_kwargs}"
            )
            execution_response = WorkflowHelper.run_workflow(
                workflow=workflow,
                organization_id=organization_id,
                pipeline_id=pipeline_id,
                scheduled=scheduled,
                workflow_execution=workflow_execution,
                execution_mode=execution_mode,
                hash_values_of_files=hash_values,
                use_file_history=use_file_history,
                llm_profile_id=kwargs.get("llm_profile_id"),
                hitl_queue_name=kwargs.get("hitl_queue_name"),
                packet_id=hitl_packet_id_from_kwargs,
                custom_data=kwargs.get("custom_data"),
            )
        except Exception as error:
            error_message = traceback.format_exc()
            logger.error(
                f"Error executing execution {workflow_execution}: {error_message}"
            )
            WorkflowExecutionServiceHelper.update_execution_err(execution_id, str(error))
            raise
        return execution_response.result

    @staticmethod
    def complete_execution(
        workflow: Workflow,
        execution_id: str | None = None,
        pipeline_id: str | None = None,
        execution_mode: WorkflowExecution | None = WorkflowExecution.Mode.QUEUE,
        hash_values_of_files: dict[str, FileHash] = {},
        use_file_history: bool = False,
        timeout: int | None = None,
        is_api_execution: bool = False,
    ) -> ExecutionResponse:
        if pipeline_id:
            logger.info(f"Executing pipeline: {pipeline_id}")
            # Create a new WorkflowExecution entity for each pipeline execution.
            # This ensures every pipeline run is tracked as a distinct execution.
            workflow_execution = WorkflowExecutionServiceHelper.create_workflow_execution(
                workflow_id=workflow.id,
                single_step=False,
                pipeline_id=pipeline_id,
                mode=execution_mode,
                total_files=len(hash_values_of_files),
            )
            execution_id = workflow_execution.id
            log_events_id = StateStore.get(Common.LOG_EVENTS_ID)
            org_schema = UserContext.get_organization_identifier()
            if execution_mode == WorkflowExecution.Mode.INSTANT:
                # Instant request from UX (Sync now in ETL and Workflow page)
                # Route to API deployment queue if this is an API execution
                queue = CeleryQueue.CELERY_API_DEPLOYMENTS if is_api_execution else None
                response: ExecutionResponse = WorkflowHelper.execute_workflow_async(
                    workflow_id=workflow.id,
                    pipeline_id=pipeline_id,
                    execution_id=execution_id,
                    hash_values_of_files=hash_values_of_files,
                    use_file_history=use_file_history,
                    queue=queue,
                )
                return response
            else:
                task_id = current_task.request.id
                # TODO: Remove this if scheduled runs work
                StateStore.set(Account.ORGANIZATION_ID, org_schema)
                execution_result = WorkflowHelper.execute_workflow(
                    organization_id=org_schema,
                    task_id=task_id,
                    workflow_id=workflow.id,
                    execution_id=workflow_execution.id,
                    hash_values_of_files=hash_values_of_files,
                    scheduled=True,
                    execution_mode=execution_mode,
                    pipeline_id=pipeline_id,
                    use_file_history=use_file_history,
                    log_events_id=log_events_id,
                )
                ExecutionCacheUtils.delete_execution(
                    workflow_id=str(workflow.id), execution_id=str(execution_id)
                )
            updated_execution = WorkflowExecution.objects.get(id=execution_id)
            execution_response = ExecutionResponse(
                workflow.id,
                execution_id,
                updated_execution.status,
                result=execution_result,
            )
            return execution_response

        if execution_id is None:
            # Creating execution entity and return
            return WorkflowHelper.create_and_make_execution_response(
                workflow_id=workflow.id, pipeline_id=pipeline_id
            )
        try:
            # Normal Workflow page execution
            workflow_execution = WorkflowExecution.objects.get(pk=execution_id)
            if (
                workflow_execution.status != ExecutionStatus.PENDING.value
                or workflow_execution.execution_type != WorkflowExecution.Type.COMPLETE
            ):
                raise InvalidRequest(WorkflowErrors.INVALID_EXECUTION_ID)
            # Route to API deployment queue if this is an API execution
            queue = CeleryQueue.CELERY_API_DEPLOYMENTS if is_api_execution else None
            result: ExecutionResponse = WorkflowHelper.execute_workflow_async(
                workflow_id=str(workflow.id) if workflow else None,
                pipeline_id=str(pipeline_id) if pipeline_id else None,
                execution_id=str(execution_id) if execution_id else None,
                hash_values_of_files=hash_values_of_files,
                use_file_history=use_file_history,
                queue=queue,
            )
            result = WorkflowHelper.wait_for_execution(result, timeout=timeout)
            return result

        except WorkflowExecution.DoesNotExist:
            return WorkflowHelper.create_and_make_execution_response(
                workflow_id=workflow.id, pipeline_id=pipeline_id
            )

    @classmethod
    def wait_for_execution(
        cls, result: ExecutionResponse, timeout: int | None = None
    ) -> ExecutionResponse:
        """Wait for the execution to complete.

        Args:
            result (ExecutionResponse): The execution response.
            timeout (int | None, optional): The timeout in seconds. Defaults to None.

        Returns:
            ExecutionResponse: The execution response.
        """
        if (
            result.execution_status
            in [ExecutionStatus.COMPLETED.value, ExecutionStatus.ERROR.value]
            or not timeout
        ):
            return result
        execution_status = result.execution_status
        workflow_id = result.workflow_id
        execution_id = result.execution_id
        if timeout > 0:
            first_poll = True
            wait_cache = SyncWaitCache()
            while not ExecutionStatus.is_completed(execution_status) and timeout > 0:
                cls._release_db_connection(quiet=not first_poll)
                first_poll = False
                time.sleep(2)
                timeout -= 2

                execution_status = cls._get_execution_status(
                    workflow_id=workflow_id, execution_id=execution_id, wait=wait_cache
                )
        result.execution_status = execution_status
        return result

    @staticmethod
    def get_current_execution(execution_id: str) -> ExecutionResponse:
        try:
            workflow_execution = WorkflowExecution.objects.get(pk=execution_id)
            return ExecutionResponse(
                workflow_execution.workflow_id,
                workflow_execution.id,
                workflow_execution.status,
                log_id=workflow_execution.execution_log_id,
                error=workflow_execution.error_message,
                mode=workflow_execution.execution_mode,
            )
        except WorkflowExecution.DoesNotExist:
            raise WorkflowExecutionNotExist()

    @staticmethod
    def step_execution(
        workflow: Workflow,
        execution_action: str,
        execution_id: str | None = None,
        hash_values_of_files: dict[str, FileHash] = {},
    ) -> ExecutionResponse:
        if execution_action is Workflow.ExecutionAction.START.value:  # type: ignore
            if execution_id is None:
                return WorkflowHelper.create_and_make_execution_response(
                    workflow_id=workflow.id, single_step=True
                )
            try:
                # Existence probe only — the branch below raises unconditionally,
                # so the result is deliberately not bound. The query is still
                # load-bearing: its DoesNotExist selects the create-a-new-execution
                # path in the except.
                WorkflowExecution.objects.get(pk=execution_id)
                # Single-step is the one entry path that never moved onto PG. Its
                # only fan-out is the Celery chord in `process_input_files` — the
                # normal path's PG fan-out lives in the general worker instead —
                # so with no Celery file_processing workers those batches would
                # sit unconsumed and the execution would hang in EXECUTING,
                # invisible to the PG reaper. Fail fast instead: a 500 with a
                # stated cause beats a silent forever-EXECUTING row.
                #
                # Deprecated and unreachable from the UI — the step buttons are
                # gone and both live call sites pass isStepExecution=false, so
                # `execution_action` is never sent (frontend Agency.jsx). This
                # guards a direct API call. Removing the endpoint outright is
                # tracked separately.
                #
                raise WorkflowExecutionError(
                    "Single-step execution is not supported: it has no PG "
                    "fan-out, and its Celery batches would never be consumed. "
                    "Run the full workflow instead."
                )
            except WorkflowExecution.DoesNotExist:
                return WorkflowHelper.create_and_make_execution_response(
                    workflow_id=workflow.id, single_step=True
                )

        else:
            if execution_id is None:
                raise InvalidRequest("execution_id is missed")
            try:
                workflow_execution = WorkflowExecution.objects.get(pk=execution_id)
            except WorkflowExecution.DoesNotExist:
                raise WorkflowExecutionNotExist(WorkflowErrors.INVALID_EXECUTION_ID)
            if (
                workflow_execution.status != ExecutionStatus.PENDING.value
                or workflow_execution.execution_type != WorkflowExecution.Type.STEP
            ):
                raise InvalidRequest(WorkflowErrors.INVALID_EXECUTION_ID)
            current_action: str | None = CacheService.get_key(execution_id)
            logger.info(f"workflow_execution.current_action {current_action}")
            if current_action is None:
                raise InvalidRequest(WorkflowErrors.INVALID_EXECUTION_ID)
            CacheService.set_key(execution_id, execution_action)
            workflow_execution = WorkflowExecution.objects.get(pk=execution_id)

            return ExecutionResponse(
                workflow.id,
                execution_id,
                workflow_execution.status,
                log_id=workflow_execution.execution_log_id,
                error=workflow_execution.error_message,
                mode=workflow_execution.execution_mode,
            )

    @staticmethod
    def create_and_make_execution_response(
        workflow_id: str,
        pipeline_id: str | None = None,
        single_step: bool = False,
        mode: tuple[str, str] = WorkflowExecution.Mode.INSTANT,
    ) -> ExecutionResponse:
        log_events_id = StateStore.get(Common.LOG_EVENTS_ID)
        workflow_execution = WorkflowExecutionServiceHelper.create_workflow_execution(
            workflow_id=workflow_id,
            single_step=single_step,
            pipeline_id=pipeline_id,
            mode=mode,
            log_events_id=log_events_id,
        )
        return ExecutionResponse(
            workflow_execution.workflow_id,
            workflow_execution.id,
            workflow_execution.status,
            log_id=workflow_execution.execution_log_id,
            error=workflow_execution.error_message,
            mode=workflow_execution.execution_mode,
        )

    @staticmethod
    def clear_file_marker(workflow_id: str) -> dict[str, Any]:
        """Function to clear file marker from the cache."""
        # Clear file history from the table
        response: dict[str, Any] = {}
        workflow = Workflow.objects.get(id=workflow_id)
        try:
            FileHistoryHelper.clear_history_for_workflow(workflow=workflow)
            response["message"] = WorkflowMessages.FILE_MARKER_CLEAR_SUCCESS
            response["status"] = 200
            return response
        except Exception as exc:
            logger.exception(f"Error occurred while clearing file marker : {exc}")
            response["message"] = WorkflowMessages.FILE_MARKER_CLEAR_FAILED
            response["status"] = 400
            return response

    @staticmethod
    def get_workflow_execution_id(execution_id: str) -> str:
        wf_exec_prefix = WorkflowExecutionKey.WORKFLOW_EXECUTION_ID_PREFIX
        workflow_execution_id = f"{wf_exec_prefix}-{execution_id}"
        return workflow_execution_id

    @staticmethod
    def get_execution_by_id(execution_id: str) -> WorkflowExecution:
        try:
            execution: WorkflowExecution = WorkflowExecution.objects.get(id=execution_id)
            return execution
        except WorkflowExecution.DoesNotExist:
            raise WorkflowDoesNotExistError()

    @staticmethod
    def make_async_result(obj: AsyncResult) -> dict[str, Any]:
        return {
            "id": obj.id,
            "status": obj.status,
            "result": obj.result,
            "is_ready": obj.ready(),
            "is_failed": obj.failed(),
            "info": obj.info,
        }

    USAGE_DISPLAY_LIMIT = 5
    USAGE_MESSAGE_DISPLAY_LIMIT = 3

    @staticmethod
    def build_workflow_in_use_message(workflow_name: str, usage: dict[str, Any]) -> str:
        """Builds a user-facing message listing pipelines/APIs blocking deletion.

        Matches the format used by the frontend so direct API callers see the
        same details about which pipelines/API deployments are using the WF.
        """
        pipelines = usage.get("pipelines") or []
        api_names = usage.get("api_names") or []
        pipeline_count = usage.get("pipeline_count", 0)
        api_count = usage.get("api_count", 0)

        if (pipeline_count + api_count) == 0:
            return f"Cannot delete `{workflow_name}` as it is currently in use."

        limit = WorkflowHelper.USAGE_MESSAGE_DISPLAY_LIMIT
        lines: list[str] = []

        if api_names:
            shown = list(api_names)[:limit]
            for name in shown:
                lines.append(f"- `{name}` (API Deployment)")
            remaining = api_count - len(shown)
            if remaining > 0:
                lines.append(f"- ...and {remaining} more API deployment(s)")

        if pipelines:
            shown = list(pipelines)[:limit]
            for p in shown:
                name = p.get("pipeline_name")
                p_type = p.get("pipeline_type")
                lines.append(f"- `{name}` ({p_type} Pipeline)")
            remaining = pipeline_count - len(shown)
            if remaining > 0:
                lines.append(f"- ...and {remaining} more pipeline(s)")

        details = "\n".join(lines)
        return f"Cannot delete `{workflow_name}` as it is used in:\n{details}"

    @staticmethod
    def can_update_workflow(workflow_id: str) -> dict[str, Any]:
        try:
            workflow: Workflow = Workflow.objects.get(pk=workflow_id)
            if not workflow or workflow is None:
                raise WorkflowDoesNotExistError()

            pipeline_count = Pipeline.objects.filter(workflow=workflow).count()
            api_count = APIDeployment.objects.filter(workflow=workflow).count()

            if (pipeline_count + api_count) == 0:
                return {
                    "can_update": True,
                    "pipelines": [],
                    "api_names": [],
                    "pipeline_count": 0,
                    "api_count": 0,
                }

            limit = WorkflowHelper.USAGE_DISPLAY_LIMIT
            pipelines = list(
                Pipeline.objects.filter(workflow=workflow).values(
                    "pipeline_name", "pipeline_type"
                )[:limit]
            )
            api_names = list(
                APIDeployment.objects.filter(workflow=workflow).values_list(
                    "display_name", flat=True
                )[:limit]
            )

            return {
                "can_update": False,
                "pipelines": pipelines,
                "api_names": api_names,
                "pipeline_count": pipeline_count,
                "api_count": api_count,
            }
        except Workflow.DoesNotExist:
            logger.error(f"Error getting workflow: {workflow_id}")
            raise WorkflowDoesNotExistError()


class WorkflowSchemaHelper:
    """Helper class for workflow schema related methods."""

    @staticmethod
    def validate_request(schema_type: SchemaType, schema_entity: SchemaEntity) -> bool:
        """Validates the given args for reading the JSON schema.

        Schema type of `src`, allows entities `file` and `api`
        Schema type of `dest`, allows entities `db`

        Args:
            schema_type (SchemaType): Enum with values `src`, `dest`
            schema_entity (SchemaEntity): Enum with values `file`, `api`, `db`

        Raises:
            serializers.ValidationError: If invalid values/
                combination is requested

        Returns:
            bool: _description_
        """
        possible_types = [e.value for e in SchemaType]
        possible_entities = [e.value for e in SchemaEntity]

        if schema_type.value not in possible_types:
            raise serializers.ValidationError(
                f"Invalid value for 'type': {schema_type.value}, "
                f"should be one of {possible_types}"
            )

        if schema_entity.value not in possible_entities:
            raise serializers.ValidationError(
                f"Invalid value for 'entity': {schema_entity.value}, "
                f"should be one of {possible_entities}"
            )

        if (schema_type == SchemaType.SRC and schema_entity == SchemaEntity.DB) or (
            schema_type == SchemaType.DEST and schema_entity != SchemaEntity.DB
        ):
            raise serializers.ValidationError(
                f"Invalid values for 'type': {schema_type.value}, "
                f"'entity': {schema_entity.value}."
                f"Param 'type': {SchemaType.SRC.value} allows "
                f"{SchemaEntity.FILE.value} and {SchemaEntity.API.value}"
                f"'type': {SchemaType.DEST.value} allows "
                f"{SchemaEntity.DB.value}."
            )
        return True

    @staticmethod
    def get_json_schema(
        schema_type: SchemaType, schema_entity: SchemaEntity
    ) -> dict[str, Any]:
        """Reads and returns the JSON schema for the given args.

        Args:
            schema_type (SchemaType): Enum with values `src`, `dest`
            schema_entity (SchemaEntity): Enum with values `file`, `api`, `db`

        Returns:
            dict[str, Any]: JSON schema for the requested entity
        """
        schema_path = (
            f"{os.path.dirname(__file__)}/static/{schema_type}/{schema_entity}.json"
        )
        with open(schema_path, encoding="utf-8") as file:
            schema = json.load(file)
        return schema  # type: ignore
