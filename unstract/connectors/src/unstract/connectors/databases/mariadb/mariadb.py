import os
from typing import Any

import pymysql
import pymysql.err as MysqlError
from pymysql.connections import Connection

from unstract.connectors.databases.mysql_handler import MysqlHandler
from unstract.connectors.databases.sql_safety import (
    QuoteStyle,
    safe_identifier,
)
from unstract.connectors.databases.unstract_db import UnstractDB
from unstract.connectors.exceptions import ConnectorError
from unstract.core.network.destination import DestinationKind, EmptyMeans


class MariaDB(UnstractDB, MysqlHandler):
    DESTINATIONS = {
        # PyMySQL dials localhost when host is empty.
        "host": EmptyMeans(DestinationKind.HOST, "localhost"),
    }

    def __init__(self, settings: dict[str, Any]):
        super().__init__("MariaDB")

        self.user = settings.get("user")
        self.password = settings.get("password", "")
        self.host = settings.get("host")
        self.port = settings.get("port", 3306)
        self.database = settings.get("database")
        self.ssl_enabled = settings.get("sslEnabled", True)

    @staticmethod
    def get_id() -> str:
        return "mariadb|146b0124-b9fc-466f-8e68-098ff60703e8"

    @staticmethod
    def get_name() -> str:
        return "MariaDB"

    @staticmethod
    def get_description() -> str:
        return "MariaDB Database"

    @staticmethod
    def get_icon() -> str:
        return "/icons/connector-icons/MariaDB.png"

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

    def get_engine(self) -> Connection:  # type: ignore[type-arg]
        connection_params = {
            "host": self.host,
            "port": int(self.port),
            "database": self.database,
            "user": self.user,
            "password": self.password,
        }

        try:
            if self.ssl_enabled:
                connection_params.update({"ssl": {"ssl_disabled": False}})
            con = pymysql.connect(**connection_params)
            return con
        except MysqlError.OperationalError as e:
            error_msg = MysqlHandler.handle_connection_error(
                e, self.host, self.port, self.ssl_enabled
            )
            raise ConnectorError(error_msg) from e

    def get_quote_style(self) -> QuoteStyle:
        return QuoteStyle.BACKTICK

    def sql_to_db_mapping(self, value: Any, column_name: str | None = None) -> str:
        return str(MysqlHandler.sql_to_db_mapping(value=value, column_name=column_name))

    def execute_query(
        self, engine: Any, sql_query: str, sql_values: Any, **kwargs: Any
    ) -> None:
        table_name = kwargs.get("table_name", None)
        MysqlHandler.execute_query(
            engine=engine,
            sql_query=sql_query,
            sql_values=sql_values,
            database=self.database,
            host=self.host,
            table_name=table_name,
        )

    def get_create_table_base_query(self, table: str) -> str:
        """Function to create a base create table sql query with MySQL specific types.

        Args:
            table (str): db-connector table name

        Returns:
            str: generates a create sql base query with the constant columns
        """
        qt = safe_identifier(table, QuoteStyle.BACKTICK)
        sql_query = (
            f"CREATE TABLE IF NOT EXISTS {qt} "
            f"(id LONGTEXT, "
            f"created_by LONGTEXT, created_at TIMESTAMP, "
            f"metadata JSON, "
            f"user_field_1 BOOLEAN DEFAULT FALSE, "
            f"user_field_2 BIGINT DEFAULT 0, "
            f"user_field_3 LONGTEXT DEFAULT NULL, "
            f"status ENUM('ERROR', 'SUCCESS'), "
            f"error_message LONGTEXT, "
        )
        return sql_query

    def get_information_schema(self, table_name: str) -> dict[str, str]:
        """Get information schema for MySQL database."""
        query = (
            "SELECT column_name, data_type FROM "
            "information_schema.columns WHERE "
            "UPPER(table_name) = UPPER(%s) AND table_schema = %s"
        )
        results = self.execute(query=query, params=(table_name, self.database))
        column_types: dict[str, str] = self.get_db_column_types(
            columns_with_types=results
        )
        return column_types

    def prepare_multi_column_migration(self, table_name: str, column_name: str) -> str:
        qt = safe_identifier(table_name, QuoteStyle.BACKTICK)
        qc = safe_identifier(f"{column_name}_v2", QuoteStyle.BACKTICK)
        sql_query = (
            f"ALTER TABLE {qt} "
            f"ADD COLUMN {qc} JSON, "
            f"ADD COLUMN metadata JSON, "
            f"ADD COLUMN user_field_1 BOOLEAN DEFAULT FALSE, "
            f"ADD COLUMN user_field_2 BIGINT DEFAULT 0, "
            f"ADD COLUMN user_field_3 LONGTEXT DEFAULT NULL, "
            f"ADD COLUMN status ENUM('ERROR', 'SUCCESS'), "
            f"ADD COLUMN error_message LONGTEXT"
        )
        return sql_query
