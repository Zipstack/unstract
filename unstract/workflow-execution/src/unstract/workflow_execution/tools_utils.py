import os

from unstract.workflow_execution.exceptions import MissingEnvVariable


class ToolsUtils:
    @staticmethod
    def get_env(env_key: str, raise_exception: bool = False) -> str | None:
        """Gets the value against an environment variable.

        Args:
            env_key (str): Env to retrieve for
            raise_exception (bool, optional): Flag to raise an exception.
                Defaults to False.

        Raises:
            MissingEnvVariable: Exception if a required env is missing

        Returns:
            Optional[str]: Value for the env variable
        """
        env_value = os.environ.get(env_key)
        if (env_value is None) and raise_exception:
            raise MissingEnvVariable(f"Env variable {env_key} is required")
        return env_value
