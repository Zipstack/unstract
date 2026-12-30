class ToolNotFoundException(Exception):
    pass


class MissingToolIdException(Exception):
    pass


class ToolOutputNotFoundException(Exception):
    pass


class ToolParameterNotInExactFormat(Exception):
    pass


class InvalidToolPropertiesException(Exception):
    pass


class MissingConnectorException(Exception):
    def __init__(self, message: str) -> None:
        self.message = message


class MissingToolInstanceInputFormat(Exception):
    def __init__(self, message: str = "Input format not found") -> None:
        self.message = message


class BadRequestException(Exception):
    def __init__(self, message: str) -> None:
        self.message = message


class ToolExecutionException(Exception):
    def __init__(self, message: str = "") -> None:
        self.message = message


class StopExecution(Exception):
    """This is a StopExecution exception while user stop the step execution."""

    def __init__(self, message: str = ""):
        super().__init__(message)


class MissingEnvVariable(Exception):
    pass


class ToolMetadataNotFound(Exception):
    def __init__(
        self, message: str = "Internal server error: Tool metadata not found."
    ) -> None:
        self.message = message


class ExecutionDirectoryNotFound(Exception):
    def __init__(
        self, message: str = "Internal server error: Execution directory not set."
    ) -> None:
        self.message = message


class FileExecutionNotFound(Exception):
    def __init__(
        self, message: str = "Internal server error: File execution not found."
    ) -> None:
        self.message = message


class FileMetadataJsonNotFound(Exception):
    def __init__(
        self, message: str = "Internal server error: File metadata JSON not found."
    ) -> None:
        self.message = message


class ContainerToolNotSupportedError(Exception):
    """A workflow uses a tool other than a Prompt Studio exported tool."""

    def __init__(self, tool_ids: list[str]) -> None:
        self.tool_ids = tool_ids
        super().__init__(self.message_for(tool_ids))

    @staticmethod
    def message_for(tool_ids: list[str]) -> str:
        tools = ", ".join(f"'{tool_id}'" for tool_id in tool_ids)
        return (
            f"This workflow uses {tools}, a deprecated tool that ran through the "
            "tool runner. Running tools through the tool runner is no longer "
            "supported, so the tool can't be run, added or edited. Remove it and "
            "add a tool exported from Prompt Studio instead."
        )
