from utils.cache_service import CacheService
from utils.log_channel import log_channel_id


class LogService:
    @staticmethod
    def remove_logs_on_logout(session_key: str) -> None:
        if session_key:
            CacheService.clear_cache(
                key_pattern=f"{LogService.generate_redis_key(session_key=session_key)}*"
            )
            # TODO(UN-4677): drop one release after the change. Logs stored
            # before it are keyed by the raw session key; clear them too so
            # sign-out doesn't leave that key in Redis until the logs expire.
            CacheService.clear_cache(key_pattern=f"logs:{session_key}*")

    @staticmethod
    def generate_redis_key(session_key: str) -> str:
        """Generate the Redis key prefix for a session's UI notification logs.

        Parameters:
        session_key (str): The raw Django session key, hashed here into the
            session's log channel id. Never pass the channel id itself (e.g.
            LOG_EVENTS_ID): it would be hashed again and miss every key.

        Returns:
        str: The constructed Redis key, which never contains the session key.
        """
        return f"logs:{log_channel_id(session_key)}"
