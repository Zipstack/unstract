from django.conf import settings
from utils.cache_service import CacheService

from workflow_manager.execution.dto import ExecutionCache, ExecutionCacheFields
from workflow_manager.workflow_v2.enums import ExecutionStatus


class ExecutionCacheUtils:
    """Utility class for accessing and managing workflow execution status and
    related information from cache to reduce database load.
    """

    expire_time = int(settings.EXECUTION_CACHE_TTL_SECONDS)

    @staticmethod
    def _get_execution_cache_key(workflow_id: str, execution_id: str) -> str:
        """Get Redis cache key for execution."""
        return f"execution:{workflow_id}:{execution_id}"

    @classmethod
    def get_execution(cls, workflow_id: str, execution_id: str) -> ExecutionCache | None:
        """Get or create execution."""
        cache_key = cls._get_execution_cache_key(
            workflow_id=workflow_id, execution_id=execution_id
        )
        execution = CacheService.hgetall(cache_key)
        if not execution:
            return None
        # Decode keys and values from bytes to strings
        decoded = {k.decode(): v.decode() for k, v in execution.items()}
        if ExecutionCacheFields.STATUS not in decoded:
            # A counter-only hash: before increments became HINCRBY-if-exists,
            # one on an expired entry recreated the key with that counter alone
            # and no TTL, and such keys are still in Redis. No status: a miss.
            return None
        # The key names the ids; a counter-only hash later given a status by
        # update_status lacks them, so take them from the key.
        decoded.setdefault(ExecutionCacheFields.WORKFLOW_ID, workflow_id)
        decoded.setdefault(ExecutionCacheFields.EXECUTION_ID, execution_id)
        return ExecutionCache(**decoded)

    @classmethod
    def is_execution_exists(cls, workflow_id: str, execution_id: str) -> bool:
        """Check if execution exists."""
        cache_key = cls._get_execution_cache_key(
            workflow_id=workflow_id, execution_id=execution_id
        )
        return CacheService.check_a_key_exist(cache_key)

    @classmethod
    def create_execution(cls, execution: ExecutionCache) -> None:
        """Create execution."""
        cache_key = cls._get_execution_cache_key(
            workflow_id=execution.workflow_id, execution_id=execution.execution_id
        )
        CacheService.hset(
            cache_key, mapping=execution.to_json(), expire_time=cls.expire_time
        )

    @classmethod
    def update_status(
        cls, workflow_id: str, execution_id: str, status: ExecutionStatus
    ) -> None:
        """Update execution status."""
        try:
            status_enum = ExecutionStatus(status)
        except ValueError:
            raise ValueError(
                f"Invalid status: {status}. Must be a valid ExecutionStatus."
            )
        cache_key = cls._get_execution_cache_key(
            workflow_id=workflow_id, execution_id=execution_id
        )
        CacheService.hset(
            cache_key,
            field=ExecutionCacheFields.STATUS,
            value=status_enum.value,
            expire_time=cls.expire_time,
        )

    @classmethod
    def increment_completed_files(cls, workflow_id: str, execution_id: str) -> bool:
        """Increment completed files; False if the cache entry is absent (skipped)."""
        cache_key = cls._get_execution_cache_key(
            workflow_id=workflow_id, execution_id=execution_id
        )
        return CacheService.hincrby_if_exists(
            cache_key, ExecutionCacheFields.COMPLETED_FILES, 1
        )

    @classmethod
    def increment_failed_files(cls, workflow_id: str, execution_id: str) -> bool:
        """Increment failed files; False if the cache entry is absent (skipped)."""
        cache_key = cls._get_execution_cache_key(
            workflow_id=workflow_id, execution_id=execution_id
        )
        return CacheService.hincrby_if_exists(
            cache_key, ExecutionCacheFields.FAILED_FILES, 1
        )

    @classmethod
    def delete_execution(cls, workflow_id: str, execution_id: str) -> None:
        """Delete execution."""
        cache_key = cls._get_execution_cache_key(
            workflow_id=workflow_id, execution_id=execution_id
        )
        CacheService.delete_a_key(cache_key)
