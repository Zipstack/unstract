from __future__ import annotations

import os
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import quote, quote_plus

from llama_index.vector_stores.supabase import SupabaseVectorStore
from unstract.core.network.destination import Declaration, DestinationKind, EmptyMeans
from unstract.sdk1.adapters.exceptions import AdapterError
from unstract.sdk1.adapters.vectordb.constants import VectorDbConstants
from unstract.sdk1.adapters.vectordb.helper import VectorDBHelper
from unstract.sdk1.adapters.vectordb.vectordb_adapter import VectorDBAdapter

if TYPE_CHECKING:
    from collections.abc import Mapping

    from llama_index.core.vector_stores.types import VectorStore
    from vecs import Client


class Constants:
    DATABASE = "database"
    HOST = "host"
    PASSWORD = "password"
    PORT = "port"
    USER = "user"
    COLLECTION_NAME = "base_demo"


class Supabase(VectorDBAdapter):
    DESTINATIONS: ClassVar[Mapping[str, Declaration]] = {
        # libpq uses the local socket when host is empty.
        "host": EmptyMeans(DestinationKind.HOST, "localhost"),
    }

    def __init__(self, settings: dict[str, object]) -> None:
        """Initialize the Supabase vector database adapter.

        Args:
            settings: Configuration dictionary containing Supabase connection parameters
                     including host, port, database, user, password, and other settings.
        """
        self._config = settings
        self._client: Client | None = None
        self._collection_name: str = VectorDbConstants.DEFAULT_VECTOR_DB_NAME
        self._vector_db_instance = self._get_vector_db_instance()
        super().__init__("Supabase", self._vector_db_instance)

    SCHEMA_PATH = f"{os.path.dirname(__file__)}/static/json_schema.json"

    @staticmethod
    def get_id() -> str:
        return "supabase|e6998e3c-3595-48c0-a190-188dbd803858"

    @staticmethod
    def get_name() -> str:
        return "Supabase"

    @staticmethod
    def get_description() -> str:
        return "Supabase VectorDB"

    @staticmethod
    def get_icon() -> str:
        return "/icons/adapter-icons/supabase.png"

    def get_vector_db_instance(self) -> VectorStore:
        return self._vector_db_instance

    def _get_vector_db_instance(self) -> VectorStore:
        try:
            dimension = self._config.get(
                VectorDbConstants.EMBEDDING_DIMENSION,
                VectorDbConstants.DEFAULT_EMBEDDING_SIZE,
            )
            self._collection_name = VectorDBHelper.get_collection_name(
                self._config.get(VectorDbConstants.VECTOR_DB_NAME),
                self._config.get(
                    VectorDbConstants.EMBEDDING_DIMENSION,
                    dimension,
                ),
            )
            # Every part is encoded, and the port must be a number, so none of
            # them can add a host or a query (``db?hostaddr=10.0.0.5``) to the
            # URL that the guard did not check.
            user = quote(str(self._config.get(Constants.USER)), safe="")
            password = quote_plus(str(self._config.get(Constants.PASSWORD)))
            host = str(self._config.get(Constants.HOST))
            try:
                port = int(str(self._config.get(Constants.PORT)).strip())
            except ValueError as e:
                raise AdapterError("The port must be a number.", safe_to_show=True) from e
            db_name = quote(str(self._config.get(Constants.DATABASE)), safe="")

            postgres_connection_string = (
                f"postgresql://{user}:{password}@{host}:{port}/{db_name}"
            )
            vector_db: VectorStore = SupabaseVectorStore(
                postgres_connection_string=postgres_connection_string,
                collection_name=self._collection_name,
                dimension=dimension,
            )
            if vector_db is not None:
                self._client = vector_db.client
            return vector_db
        except Exception as e:
            raise AdapterError(str(e)) from e

    def test_connection(self) -> bool:
        vector_db = self.get_vector_db_instance()
        test_result: bool = VectorDBHelper.test_vector_db_instance(vector_store=vector_db)
        # Delete the collection that was created for testing
        if self._client is not None:
            self._client.delete_collection(self._collection_name)
        return test_result

    def close(self, **kwargs: object) -> None:
        if self._client:
            self._client.close()
