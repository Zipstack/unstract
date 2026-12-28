import datetime
import os
from typing import Any

import psycopg2
from psycopg2.extensions import connection

from unstract.connectors.constants import DatabaseTypeConstants
from unstract.connectors.databases.psycopg_handler import PsycoPgHandler
from unstract.connectors.databases.sql_safety import (
    QuoteStyle,
    safe_identifier,
    validate_identifier,
)
from unstract.connectors.databases.unstract_db import UnstractDB
from unstract.core.network.destination import DestinationKind, EmptyMeans


class Redshift(UnstractDB, PsycoPgHandler):
    DESTINATIONS = {
        # libpq uses the local socket when host is empty.
        "host": EmptyMeans(DestinationKind.HOST, "localhost"),
    }

    def __init__(self, settings: dict[str, Any]):
        super().__init__("Redshift")

        self.user = settings.get("user")
        self.password = settings.get("password")
        self.host = settings.get("host")
        self.port = settings.get("port")
        self.database = settings.get("database")
        self.schema = settings.get("schema", "public")
        if not self.schema:
            self.schema = "public"

    @staticmethod
    def get_id() -> str:
        return "redshift|6c6af35c-9498-4bd6-9258-23b5337e068b"

    @staticmethod
    def get_name() -> str:
        return "Redshift"

    @staticmethod
    def get_description() -> str:
        return "Redshift Database"

    @staticmethod
    def get_icon() -> str:
        return "/icons/connector-icons/Redshift.png"

    @staticmethod
    def get_doc_url() -> str:
        return "https://docs.unstract.com/unstract/unstract_platform/connectors/databases/redshift_database/"

    @staticmethod
    def get_json_schema() -> str:
        f = open(f"{os.path.dirname(__file__)}/static/json_schema.json")
        schema = f.read()
        f.close()
        return schema

    @staticmethod
    def can_write() -> bool:
        return True

    @staticmethod
    def can_read() -> bool:
        return True

    def get_quote_style(self) -> QuoteStyle:
        return QuoteStyle.DOUBLE_QUOTE

    def get_engine(self) -> connection:
        validate_identifier(self.schema)
        return psycopg2.connect(
            host=self.host,
            port=self.port,
            database=self.database,
            user=self.user,
            password=self.password,
            options=f"-c search_path={self.schema}",
        )

    def sql_to_db_mapping(self, value: Any, column_name: str | None = None) -> str:
        """Gets the python datatype of value and converts python datatype to
        corresponding DB datatype.

        Args:
            value (Any): python value of any datatype
            column_name (str | None): name of the column being mapped

        Returns:
            str: database columntype
        """
        data_type = type(value)

        if data_type in (dict, list):
            if column_name and column_name.endswith("_v2"):
                return str(DatabaseTypeConstants.REDSHIFT_SUPER)
            else:
                return str(DatabaseTypeConstants.REDSHIFT_VARCHAR)

        mapping = {
            str: DatabaseTypeConstants.REDSHIFT_VARCHAR,
            int: DatabaseTypeConstants.REDSHIFT_BIGINT,
            float: DatabaseTypeConstants.REDSHIFT_DOUBLE_PRECISION,
            datetime.datetime: DatabaseTypeConstants.REDSHIFT_TIMESTAMP,
        }
        return str(mapping.get(data_type, DatabaseTypeConstants.REDSHIFT_VARCHAR))

    def get_create_table_base_query(self, table: str) -> str:
        quoted_table = safe_identifier(table, QuoteStyle.DOUBLE_QUOTE)
        sql_query = (
            f"CREATE TABLE IF NOT EXISTS {quoted_table} "
            f"(id VARCHAR(65535) ,"
            f"created_by VARCHAR(65535), created_at TIMESTAMP, "
            f"metadata SUPER, "
            f"user_field_1 BOOLEAN DEFAULT FALSE, "
            f"user_field_2 INTEGER DEFAULT 0, "
            f"user_field_3 VARCHAR(65535) DEFAULT NULL, "
            f"status VARCHAR(256), "
            f"error_message VARCHAR(65535), "
        )
        return sql_query

    def prepare_multi_column_migration(self, table_name: str, column_name: str) -> list:
        """Prepare ALTER TABLE statements for adding new columns to an existing table.

        Args:
            table_name (str): The name of the table to alter
            column_name (str): The base name of the column to add a _v2 version for

        Returns:
            list: List of ALTER TABLE statements, one per column addition

        Note:
            Redshift does not support multiple ADD COLUMN clauses in a single ALTER TABLE statement
            and has no ADD COLUMN IF NOT EXISTS syntax. Callers should check information_schema.columns
            or use dynamic SQL to make these operations idempotent.
        """
        # Return one ALTER statement per column for Redshift compatibility
        qt = safe_identifier(table_name, QuoteStyle.DOUBLE_QUOTE)
        qc = safe_identifier(f"{column_name}_v2", QuoteStyle.DOUBLE_QUOTE)
        return [
            f"ALTER TABLE {qt} ADD COLUMN {qc} SUPER;",
            f"ALTER TABLE {qt} ADD COLUMN metadata SUPER;",
            f"ALTER TABLE {qt} ADD COLUMN user_field_1 BOOLEAN DEFAULT FALSE;",
            f"ALTER TABLE {qt} ADD COLUMN user_field_2 INTEGER DEFAULT 0;",
            f"ALTER TABLE {qt} ADD COLUMN user_field_3 VARCHAR(65535) DEFAULT NULL;",
            f"ALTER TABLE {qt} ADD COLUMN status VARCHAR(256);",
            f"ALTER TABLE {qt} ADD COLUMN error_message VARCHAR(65535);",
        ]

    def execute_query(
        self, engine: Any, sql_query: str, sql_values: Any, **kwargs: Any
    ) -> None:
        table_name = kwargs.get("table_name", None)
        PsycoPgHandler.execute_query(
            engine=engine,
            sql_query=sql_query,
            sql_values=sql_values,
            database=self.database,
            schema=self.schema,
            table_name=table_name,
        )
