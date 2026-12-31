from __future__ import annotations

import os
from typing import TYPE_CHECKING, ClassVar

import psycopg2
from llama_index.vector_stores.postgres import PGVectorStore
from sqlalchemy.engine import URL
from unstract.core.network.destination import Declaration, DestinationKind, EmptyMeans
from unstract.sdk1.adapters.exceptions import AdapterError
from unstract.sdk1.adapters.vectordb.constants import VectorDbConstants
from unstract.sdk1.adapters.vectordb.helper import VectorDBHelper
from unstract.sdk1.adapters.vectordb.vectordb_adapter import VectorDBAdapter

if TYPE_CHECKING:
    from collections.abc import Mapping

    from llama_index.core.vector_stores.types import BasePydanticVectorStore
    from psycopg2._psycopg import connection


class Constants:
    DATABASE = "database"
    HOST = "host"
    PASSWORD = "password"
    PORT = "port"
    USER = "user"
    SCHEMA = "schema"
    ENABLE_SSL = "enable_ssl"


class Postgres(VectorDBAdapter):
    DESTINATIONS: ClassVar[Mapping[str, Declaration]] = {
        # libpq uses the local socket when host is empty.
        "host": EmptyMeans(DestinationKind.HOST, "localhost"),
    }

    def __init__(self, settings: dict[str, object]) -> None:
        """Initialize the Postgres vector database adapter.

        Args:
            settings: Configuration dictionary containing PostgreSQL connection parameters
                     including host, port, database, user, password, and other settings.
        """
        self._config = settings
        self._client: connection | None = None
        self._collection_name: str = VectorDbConstants.DEFAULT_VECTOR_DB_NAME
        self._schema_name: str = VectorDbConstants.DEFAULT_VECTOR_DB_NAME
        self._vector_db_instance = self._get_vector_db_instance()
        super().__init__("Postgres", self._vector_db_instance)

    SCHEMA_PATH = f"{os.path.dirname(__file__)}/static/json_schema.json"

    @staticmethod
    def get_id() -> str:
        return "postgres|70ab6cc2-e86a-4e5a-896f-498a95022d34"

    @staticmethod
    def get_name() -> str:
        return "Postgres"

    @staticmethod
    def get_description() -> str:
        return "Postgres VectorDB"

    @staticmethod
    def get_icon() -> str:
        return "/icons/adapter-icons/postgres.png"

    @staticmethod
    def get_doc_url() -> str:
        return "https://docs.unstract.com/unstract/unstract_platform/adapters/vector_dbs/postgres_vectordb/"

    def get_vector_db_instance(self) -> BasePydanticVectorStore:
        return self._vector_db_instance

    def _connection_urls(self) -> tuple[str, str]:
        """The sync and async SQLAlchemy URLs, built from their parts.

        llama-index turns the URL into a string before using it, so it is
        rendered here with the real password (``str(URL)`` masks it as
        ``***``). ``user`` and ``password`` are escaped by the rendering, but
        ``database`` is not: a ``?`` in it would become a query
        (``db?hostaddr=10.0.0.5``) that libpq dials instead of the host the
        guard checked, so it is refused.
        """
        try:
            port = int(str(self._config.get(Constants.PORT)).strip())
        except ValueError as e:
            raise AdapterError("The port must be a number.", safe_to_show=True) from e
        database = self._config.get(Constants.DATABASE)
        if database is not None and "?" in str(database):
            raise AdapterError(
                "The database name must not contain '?'.", safe_to_show=True
            )
        parts = {
            "username": self._config.get(Constants.USER),
            "password": self._config.get(Constants.PASSWORD),
            "host": self._config.get(Constants.HOST),
            "port": port,
            "database": database,
        }
        return (
            URL.create("postgresql+psycopg2", **parts).render_as_string(
                hide_password=False
            ),
            URL.create("postgresql+asyncpg", **parts).render_as_string(
                hide_password=False
            ),
        )

    def _get_vector_db_instance(self) -> BasePydanticVectorStore:
        try:
            connection_url, async_connection_url = self._connection_urls()
            dimension = self._config.get(
                VectorDbConstants.EMBEDDING_DIMENSION,
                VectorDbConstants.DEFAULT_EMBEDDING_SIZE,
            )
            self._collection_name = VectorDBHelper.get_collection_name(
                self._config.get(VectorDbConstants.VECTOR_DB_NAME),
                dimension,
            )
            self._schema_name = self._config.get(
                Constants.SCHEMA,
                VectorDbConstants.DEFAULT_VECTOR_DB_NAME,
            )
            vector_db: BasePydanticVectorStore = PGVectorStore.from_params(
                connection_string=connection_url,
                async_connection_string=async_connection_url,
                schema_name=self._schema_name,
                table_name=self._collection_name,
                embed_dim=dimension,
            )
            if self._config.get(Constants.ENABLE_SSL, True):
                ssl_mode = "require"
            else:
                ssl_mode = "disable"
            self._client = psycopg2.connect(
                database=self._config.get(Constants.DATABASE),
                host=self._config.get(Constants.HOST),
                user=self._config.get(Constants.USER),
                password=self._config.get(Constants.PASSWORD),
                port=str(self._config.get(Constants.PORT)),
                sslmode=ssl_mode,
            )

            return vector_db
        except Exception as e:
            raise AdapterError(str(e)) from e

    def test_connection(self) -> bool:
        vector_db = self.get_vector_db_instance()
        test_result: bool = VectorDBHelper.test_vector_db_instance(vector_store=vector_db)

        # Delete the collection that was created for testing
        if self._client is not None:
            self._client.cursor().execute(
                f"DROP TABLE IF EXISTS "
                f"{self._schema_name}.data_{self._collection_name} CASCADE"
            )
            self._client.commit()

        return test_result

    def close(self, **kwargs: object) -> None:
        if self._client:
            self._client.close()
