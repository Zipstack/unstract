import logging
from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import ClassVar

from unstract.core.network.destination import DestinationKind
from unstract.sdk1.adapters.constants import AdapterDocs
from unstract.sdk1.adapters.destinations import guarded_init
from unstract.sdk1.adapters.enums import AdapterTypes

logger = logging.getLogger(__name__)


class Adapter(ABC):
    # Settings that name a host this adapter connects to, and in what form
    # (UN-4686). Checked by the destination guard before __init__ runs.
    DESTINATIONS: ClassVar[Mapping[str, DestinationKind]] = {}
    # Schema fields that look like destinations but are not dialled, with why.
    NON_DESTINATION_FIELDS: ClassVar[Mapping[str, str]] = {}

    def __init_subclass__(cls, **kwargs: object) -> None:
        """Wrap the subclass's own ``__init__`` with the destination check."""
        super().__init_subclass__(**kwargs)
        # Wrap each class's own __init__, so the check runs before any
        # constructor can open a connection (Qdrant connects in __init__).
        if "__init__" in cls.__dict__:
            cls.__init__ = guarded_init(cls.__dict__["__init__"])  # type: ignore[method-assign]

    def __init__(self, name: str) -> None:
        """Initialize the adapter with a name.

        Args:
            name: The name of the adapter.
        """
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

    @classmethod
    def get_doc_url(cls) -> str:
        return AdapterDocs.type_index_url(cls.get_adapter_type())

    @classmethod
    def get_json_schema(cls) -> str:
        schema_path = getattr(cls, "SCHEMA_PATH", None)
        if schema_path is None:
            raise ValueError(f"SCHEMA_PATH not defined for {cls.__name__}")
        with open(schema_path) as f:
            return f.read()

    @staticmethod
    @abstractmethod
    def get_adapter_type() -> AdapterTypes:
        return ""

    @abstractmethod
    def test_connection(self) -> bool:
        """Override to test connection for a adapter.

        Returns:
            bool: Flag indicating if the credentials are valid or not
        """
        pass
