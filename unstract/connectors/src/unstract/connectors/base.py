import logging
from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any, ClassVar

from unstract.connectors.destinations import guarded_init
from unstract.connectors.enums import ConnectorMode
from unstract.core.network.destination import DestinationKind


class UnstractConnector(ABC):
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(filename)s - %(message)s",
    )

    # Settings that name a host this connector connects to, and in what form
    # (UN-4686). Checked by the destination guard before __init__ runs.
    DESTINATIONS: ClassVar[Mapping[str, DestinationKind]] = {}
    # Schema fields that look like destinations but are not dialled, with why.
    NON_DESTINATION_FIELDS: ClassVar[Mapping[str, str]] = {}

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        # Wrap each class's own __init__, so the check runs before any
        # constructor can open a connection, however the connector is built.
        if "__init__" in cls.__dict__:
            cls.__init__ = guarded_init(cls.__dict__["__init__"])  # type: ignore[method-assign]

    def __init__(self, name: str):
        self.name = name

    @staticmethod
    @abstractmethod
    def get_id() -> str:
        return ""

    @staticmethod
    @abstractmethod
    def get_name() -> str:
        return ""

    @staticmethod
    @abstractmethod
    def get_description() -> str:
        return ""

    @staticmethod
    @abstractmethod
    def get_icon() -> str:
        return ""

    @staticmethod
    def get_doc_url() -> str:
        return ""

    @staticmethod
    @abstractmethod
    def get_json_schema() -> str:
        return ""

    @staticmethod
    @abstractmethod
    def can_write() -> bool:
        return False

    @staticmethod
    @abstractmethod
    def can_read() -> bool:
        return False

    @staticmethod
    @abstractmethod
    def requires_oauth() -> bool:
        return False

    # TODO: Move into UnstractFileSystem instead
    @staticmethod
    @abstractmethod
    def python_social_auth_backend() -> str:
        return ""

    @staticmethod
    @abstractmethod
    def get_connector_mode() -> ConnectorMode:
        return ConnectorMode.UNKNOWN

    @abstractmethod
    def test_credentials(self) -> bool:
        """Override to test credentials for a connector.

        Returns:
            bool: Flag indicating if the credentials are valid or not
        """
        pass
