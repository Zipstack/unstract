import os

from unstract.platform_service.constants import LogLevel
from unstract.platform_service.utils import EnvManager


class Env:
    INVALID_ORGANIZATOIN = "Invalid organization"
    INVALID_PAYLOAD = "Bad Request / No payload"
    BAD_REQUEST = "Bad Request"
    REDIS_HOST = EnvManager.get_required_setting("REDIS_HOST")
    REDIS_PORT = int(EnvManager.get_required_setting("REDIS_PORT", 6379))
    REDIS_USERNAME = os.environ.get("REDIS_USERNAME")
    REDIS_PASSWORD = os.environ.get("REDIS_PASSWORD")
    PG_BE_HOST = os.environ.get("PG_BE_HOST")
    PG_BE_PORT = int(os.environ.get("PG_BE_PORT", 5432))
    PG_BE_USERNAME = os.environ.get("PG_BE_USERNAME")
    PG_BE_PASSWORD = os.environ.get("PG_BE_PASSWORD")
    PG_BE_DATABASE = os.environ.get("PG_BE_DATABASE")
    ENCRYPTION_KEY = EnvManager.get_required_setting("ENCRYPTION_KEY")
    APPLICATION_NAME = EnvManager.get_required_setting(
        "APPLICATION_NAME", "unstract-platform-service"
    )
    DB_SCHEMA = EnvManager.get_required_setting("DB_SCHEMA")
    LOG_LEVEL = EnvManager.get_required_setting("LOG_LEVEL", LogLevel.INFO)
    # Unstract-funded model configs (JSON: role -> adapter config) and the key a
    # caller must present to read them. Secrets: never logged.
    PLATFORM_MODELS = os.environ.get("PLATFORM_MODELS", "")
    PLATFORM_MODELS_CALLER_KEY = os.environ.get("PLATFORM_MODELS_CALLER_KEY", "")


EnvManager.raise_for_missing_envs()
