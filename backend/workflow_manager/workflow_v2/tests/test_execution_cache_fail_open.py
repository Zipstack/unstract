"""UN-4706 — a Redis outage must not fail an execution's save or its sync wait.

The execution cache (``execution:<workflow>:<execution>``) is a read-through copy
of the row's status for the API sync-wait poll, which falls back to the row on a
miss. Nothing dedupes or bills off it. When the EU Redis master restarted, the
``has_key`` behind ``WorkflowExecution.save()`` raised ``ConnectionInterrupted``
after the row was written, and the API deployment answered 500.

The errors are raised where Redis is reached: django-redis's client, below the
``RedisCache`` methods, so their real ``omit_exception`` unwrap runs and the
caller sees what production sees (redis-py's error, not ``ConnectionInterrupted``),
and the raw connection ``utils.cache_service`` holds. DB-free: the model's own
write is patched out.
"""

import logging
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django_redis.client import DefaultClient
from django_redis.exceptions import ConnectionInterrupted
from redis.exceptions import ConnectionError as RedisConnectionError
from utils.models.base_model import BaseModel

from workflow_manager.workflow_v2.dto import ExecutionResponse
from workflow_manager.workflow_v2.enums import ExecutionStatus
from workflow_manager.workflow_v2.models.execution import WorkflowExecution
from workflow_manager.workflow_v2.models.workflow import Workflow
from workflow_manager.workflow_v2.workflow_helper import SyncWaitCache, WorkflowHelper

_RAW = "utils.cache_service.redis_cache"
_HELPER = "workflow_manager.workflow_v2.workflow_helper"


def _refused() -> ConnectionInterrupted:
    """What DefaultClient raises on a refused connection: the wrapper, chained
    from redis-py's error, as in the incident traceback.
    """
    error = ConnectionInterrupted(connection=None)
    error.__cause__ = RedisConnectionError("Connection refused.")
    return error


@pytest.fixture
def execution() -> WorkflowExecution:
    return WorkflowExecution(
        id=uuid.uuid4(),
        workflow=Workflow(id=uuid.uuid4()),
        status=ExecutionStatus.PENDING.value,
        total_files=1,
    )


@pytest.fixture
def row_write():
    with patch.object(BaseModel, "save") as save:
        yield save


@pytest.fixture
def cache():
    with (
        patch.object(DefaultClient, "has_key") as has_key,
        patch.object(DefaultClient, "delete") as delete,
        patch(_RAW) as raw,
    ):
        yield SimpleNamespace(has_key=has_key, delete=delete), raw


def _key(execution: WorkflowExecution) -> str:
    return f"execution:{execution.workflow.id}:{execution.id}"


class TestSaveFailsOpen:
    def test_a_refused_connection_does_not_fail_the_save(
        self, execution, row_write, cache, caplog
    ):
        """The incident: has_key raised ConnectionInterrupted out of save()."""
        django_cache, _ = cache
        django_cache.has_key.side_effect = _refused()

        with caplog.at_level(logging.WARNING):
            execution.save()

        row_write.assert_called_once()
        assert str(execution.id) in caplog.text
        # RedisCache's omit_exception unwrapped it, as it does in production.
        caught = [r.exc_info[1] for r in caplog.records if r.exc_info]
        assert caught and all(type(e) is RedisConnectionError for e in caught), caught

    def test_redis_py_errors_from_the_write_fail_open_too(
        self, execution, row_write, cache
    ):
        """The write goes through the raw connection, which raises redis-py's own
        ConnectionError rather than django-redis's wrapper.
        """
        django_cache, raw = cache
        django_cache.has_key.return_value = False
        raw.hset.side_effect = RedisConnectionError("Connection refused")

        execution.save()

        row_write.assert_called_once()

    def test_the_stale_entry_is_dropped_when_redis_allows(
        self, execution, row_write, cache
    ):
        """A failed status write must not leave the poll reading the old status."""
        django_cache, raw = cache
        django_cache.has_key.return_value = True
        raw.hset.side_effect = RedisConnectionError("Connection reset")

        execution.save()

        django_cache.delete.assert_called_once_with(_key(execution), None)

    def test_a_failed_cleanup_is_swallowed_as_well(self, execution, row_write, cache):
        django_cache, _ = cache
        django_cache.has_key.side_effect = _refused()
        django_cache.delete.side_effect = _refused()

        execution.save()

        row_write.assert_called_once()
        django_cache.delete.assert_called_once()

    def test_a_bug_is_not_swallowed(self, execution, row_write, cache):
        """Only an unavailable cache fails open; anything else still surfaces."""
        django_cache, _ = cache
        django_cache.has_key.side_effect = TypeError("not a Redis failure")

        with pytest.raises(TypeError):
            execution.save()
        django_cache.delete.assert_not_called()

    def test_a_healthy_cache_is_still_written(self, execution, row_write, cache):
        django_cache, raw = cache
        django_cache.has_key.return_value = False

        execution.save()
        raw.hset.assert_called_once()
        assert raw.hset.call_args.kwargs["mapping"]["status"] == "PENDING"

        raw.hset.reset_mock()
        django_cache.has_key.return_value = True
        execution.status = ExecutionStatus.EXECUTING.value
        execution.save()
        raw.hset.assert_called_once_with(_key(execution), "status", "EXECUTING")

        django_cache.delete.assert_not_called()


def _row(status: ExecutionStatus) -> WorkflowExecution:
    # A real (unsaved) instance, not a mock: a mock answers any attribute, which
    # once hid the fallback reading a field the model does not have.
    return WorkflowExecution(
        id=uuid.uuid4(),
        workflow=Workflow(id=uuid.uuid4()),
        status=status.value,
        total_files=2,
    )


class TestSyncWaitReadFailsOpen:
    @pytest.fixture
    def row(self):
        with patch(f"{_HELPER}.WorkflowExecution") as model:
            model.objects.get.return_value = _row(ExecutionStatus.COMPLETED)
            yield model

    def test_an_unreachable_cache_reads_the_row(self, row, cache):
        _, raw = cache
        raw.hgetall.side_effect = RedisConnectionError("Connection refused")

        status = WorkflowHelper._get_execution_status(
            workflow_id=str(uuid.uuid4()), execution_id=str(uuid.uuid4())
        )

        assert status == ExecutionStatus.COMPLETED
        row.objects.get.assert_called_once()

    def test_a_bug_in_the_read_is_not_swallowed(self, row, cache):
        _, raw = cache
        raw.hgetall.side_effect = TypeError("not a Redis failure")

        with pytest.raises(TypeError):
            WorkflowHelper._get_execution_status(
                workflow_id=str(uuid.uuid4()), execution_id=str(uuid.uuid4())
            )
        row.objects.get.assert_not_called()

    def test_a_cache_hit_does_not_read_the_row(self, row, cache):
        _, raw = cache
        workflow_id, execution_id = str(uuid.uuid4()), str(uuid.uuid4())
        raw.hgetall.return_value = {
            b"workflow_id": workflow_id.encode(),
            b"execution_id": execution_id.encode(),
            b"status": ExecutionStatus.EXECUTING.value.encode(),
        }

        status = WorkflowHelper._get_execution_status(
            workflow_id=workflow_id, execution_id=execution_id
        )

        assert status == ExecutionStatus.EXECUTING
        row.objects.get.assert_not_called()


class TestOneFailedReadPerWait:
    """Each failed read against an unresponsive node costs a socket timeout the
    wait's 2s-per-poll budget does not count, so a wait stops asking Redis after
    its first failure rather than paying that on every poll.
    """

    def test_a_failed_read_turns_the_cache_off_for_the_rest_of_the_wait(self, cache):
        _, raw = cache
        raw.hgetall.side_effect = RedisConnectionError("Connection reset")
        wait = SyncWaitCache()

        with patch(f"{_HELPER}.WorkflowExecution") as model:
            model.objects.get.return_value = _row(ExecutionStatus.EXECUTING)
            for _ in range(3):
                WorkflowHelper._get_execution_status(
                    workflow_id="wf-1", execution_id="exec-1", wait=wait
                )

        assert raw.hgetall.call_count == 1
        assert model.objects.get.call_count == 3
        assert wait.use_cache is False

    def test_a_healthy_cache_stays_on(self, cache):
        _, raw = cache
        raw.hgetall.return_value = {
            b"workflow_id": b"wf-1",
            b"execution_id": b"exec-1",
            b"status": ExecutionStatus.EXECUTING.value.encode(),
        }
        wait = SyncWaitCache()

        for _ in range(3):
            WorkflowHelper._get_execution_status(
                workflow_id="wf-1", execution_id="exec-1", wait=wait
            )

        assert raw.hgetall.call_count == 3
        assert wait.use_cache is True

    def test_wait_for_execution_asks_redis_once(self, cache):
        _, raw = cache
        raw.hgetall.side_effect = RedisConnectionError("Connection reset")
        statuses = [ExecutionStatus.EXECUTING] * 3 + [ExecutionStatus.COMPLETED]

        with (
            patch(f"{_HELPER}.time"),
            patch(f"{_HELPER}.connections") as conns,
            patch(f"{_HELPER}.WorkflowExecution") as model,
        ):
            conns.all.return_value = []
            model.objects.get.side_effect = [_row(s) for s in statuses]
            result = WorkflowHelper.wait_for_execution(
                ExecutionResponse(
                    workflow_id="wf-1",
                    execution_id="exec-1",
                    execution_status=ExecutionStatus.EXECUTING.value,
                ),
                timeout=20,
            )

        assert result.execution_status == ExecutionStatus.COMPLETED
        assert raw.hgetall.call_count == 1
        assert model.objects.get.call_count == 4

    def test_the_api_sync_wait_asks_redis_once(self, cache):
        """Same property through execute_workflow_async, the API deployment path."""
        _, raw = cache
        raw.hgetall.side_effect = RedisConnectionError("Connection reset")
        rows = [_row(ExecutionStatus.EXECUTING)] * 4 + [_row(ExecutionStatus.COMPLETED)]

        with (
            patch(f"{_HELPER}.UserContext") as user_ctx,
            patch(f"{_HELPER}.StateStore") as state_store,
            patch(f"{_HELPER}.time"),
            patch(f"{_HELPER}.connections") as conns,
            patch(f"{_HELPER}.WorkflowExecution") as model,
            patch(f"{_HELPER}.ResultCacheUtils") as result_cache,
            patch(f"{_HELPER}.WorkflowExecutionServiceHelper"),
            patch.object(WorkflowHelper, "_dispatch_orchestrator_task", return_value="1"),
            patch.object(WorkflowHelper, "_record_dispatch_handle"),
            patch.object(WorkflowHelper, "set_result_acknowledge"),
        ):
            user_ctx.get_organization_identifier.return_value = "org1"
            state_store.get.return_value = None
            conns.all.return_value = []
            # Dispatch-time read, three polls on the row, the poll that sees
            # COMPLETED, then the final fetch.
            model.objects.get.side_effect = rows + [_row(ExecutionStatus.COMPLETED)]
            result_cache.get_api_results.return_value = [{"ok": True}]

            response = WorkflowHelper.execute_workflow_async(
                workflow_id="wf-1",
                execution_id="exec-1",
                hash_values_of_files={},
                timeout=20,
            )

        assert response.execution_status == ExecutionStatus.COMPLETED
        assert raw.hgetall.call_count == 1
