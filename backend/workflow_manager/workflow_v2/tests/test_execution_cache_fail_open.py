"""UN-4706 — a Redis outage must not fail an execution's save or its sync wait.

The execution cache (``execution:<workflow>:<execution>``) is a read-through copy
of the row's status for the API sync-wait poll, which falls back to the row on a
miss. Nothing dedupes or bills off it. When the EU Redis master restarted, the
``has_key`` behind ``WorkflowExecution.save()`` raised ``ConnectionInterrupted``
after the row was written, and the API deployment answered 500.

The errors are raised at the Redis boundary inside ``utils.cache_service`` (the
Django cache and the raw connection), not by stubbing ExecutionCacheUtils, so the
exception types are the ones django-redis and redis-py actually raise. DB-free:
the model's own write is patched out.
"""

import logging
import uuid
from unittest.mock import MagicMock, patch

import pytest
from django_redis.exceptions import ConnectionInterrupted
from redis.exceptions import ConnectionError as RedisConnectionError
from utils.models.base_model import BaseModel

from workflow_manager.workflow_v2.enums import ExecutionStatus
from workflow_manager.workflow_v2.models.execution import WorkflowExecution
from workflow_manager.workflow_v2.models.workflow import Workflow
from workflow_manager.workflow_v2.workflow_helper import WorkflowHelper

_CACHE = "utils.cache_service.cache"
_RAW = "utils.cache_service.redis_cache"


def _refused() -> ConnectionInterrupted:
    return ConnectionInterrupted(
        connection=None, parent=RedisConnectionError("Connection refused")
    )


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
    with patch(_CACHE) as django_cache, patch(_RAW) as raw:
        yield django_cache, raw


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


class TestSyncWaitReadFailsOpen:
    @pytest.fixture
    def row(self):
        with patch(
            "workflow_manager.workflow_v2.workflow_helper.WorkflowExecution"
        ) as model:
            model.objects.get.return_value = MagicMock(
                status=ExecutionStatus.COMPLETED.value,
                total_files=1,
                completed_files=1,
                failed_files=0,
            )
            yield model

    def test_an_unreachable_cache_reads_the_row(self, row, cache):
        _, raw = cache
        raw.hgetall.side_effect = RedisConnectionError("Connection refused")

        status = WorkflowHelper._get_execution_status(
            workflow_id=str(uuid.uuid4()), execution_id=str(uuid.uuid4())
        )

        assert status == ExecutionStatus.COMPLETED
        row.objects.get.assert_called_once()
        # A second call to a dead node would add another socket timeout per poll.
        raw.hset.assert_not_called()

    def test_a_cache_miss_repopulates_from_the_row(self, row, cache):
        _, raw = cache
        raw.hgetall.return_value = {}

        WorkflowHelper._get_execution_status(
            workflow_id=str(uuid.uuid4()), execution_id=str(uuid.uuid4())
        )

        raw.hset.assert_called_once()

    def test_a_failed_repopulate_still_returns_the_row_status(self, row, cache):
        """The read can succeed (a miss) and the write-back still fail."""
        _, raw = cache
        raw.hgetall.return_value = {}
        raw.hset.side_effect = RedisConnectionError("Connection reset")

        status = WorkflowHelper._get_execution_status(
            workflow_id=str(uuid.uuid4()), execution_id=str(uuid.uuid4())
        )

        assert status == ExecutionStatus.COMPLETED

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
