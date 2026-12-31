from typing import Any


class ConnectorBaseException(Exception):
    """Base class for exceptions from Unstract connectors."""

    def __init__(
        self, *args: Any, user_message: str | None = None, **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        self._user_message = user_message

    @property
    def user_message(self) -> str | None:
        return self._user_message


class ConnectorError(ConnectorBaseException):
    """Exceptions related to connectors.

    ``safe_to_show`` marks a message with no text from the remote service in
    it, so a connection test may return it to the user as it is.
    """

    def __init__(
        self,
        message: str,
        *args: Any,
        treat_as_user_message: bool = False,
        status_code: int | None = None,
        safe_to_show: bool = False,
        **kwargs: Any,
    ) -> None:
        user_message = message if treat_as_user_message else None
        super().__init__(*args, user_message=user_message, **kwargs)
        self.message = message
        self.status_code = status_code
        self.safe_to_show = safe_to_show

    def __str__(self) -> str:
        return f"{self.message}"


class FSAccessDeniedError(ConnectorError):
    """Handles all FS access denied error.

    Args:
        ConnectorError: Inherits from base ConnectorError class
    """


class AzureHttpError(ConnectorError):
    """Handles invalid directory error from azure.

    Args:
        ConnectorError (Class): Inherits class ConnectorError
    """


class PermissionDeniedError(ConnectorError):
    """Handles permission denied error from fs connector.

    Args:
        ConnectorError (Class): Inherits class ConnectorError
    """


class FileHashNotFound(ConnectorError):
    """Handles file hash not found error from fs connector.

    Args:
        ConnectorError (Class): Inherits class ConnectorError
    """


class DestinationNotAllowedError(ConnectorError):
    """A connector setting names a destination tenants may not point at.

    Carries the destination guard's fixed message, which names the field and
    nothing learnt from resolving it, so it is safe to show to the user. A
    refusal caused only by a failed DNS lookup is ``retryable`` and a 503; any
    other is a 400 the user has to fix.
    """

    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(
            message,
            treat_as_user_message=True,
            status_code=503 if retryable else 400,
            safe_to_show=True,
        )
        self.retryable = retryable
