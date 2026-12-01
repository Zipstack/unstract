import datetime
import logging
import os
from typing import Any

import oracledb
from oracledb.connection import Connection

from unstract.connectors.constants import DatabaseTypeConstants
from unstract.connectors.databases.sql_safety import (
    QuoteStyle,
    safe_identifier,
    validate_identifier,
)
from unstract.connectors.databases.unstract_db import UnstractDB
from unstract.core.network.destination import DestinationKind

logger = logging.getLogger(__name__)


class OracleDB(UnstractDB):
    DESTINATIONS = {
        "dsn": DestinationKind.ORACLE_DSN,
    }
    NON_DESTINATION_FIELDS = {
        "config_dir": "A directory on the worker, not a network destination (UN-4717).",
        "wallet_location": "A directory on the worker, not a network destination (UN-4717).",
    }

    def __init__(self, settings: dict[str, Any]):
        super().__init__("OracleDB")

        self.config_dir = settings.get("config_dir", "/opt/OracleCloud/MYDB")
        self.user = settings.get("user", "admin")
        self.password = settings.get("password", "")
        self.dsn = settings.get("dsn", "")
        self.wallet_location = settings.get("wallet_location", "/opt/OracleCloud/MYDB")
        self.wallet_password = settings.get("wallet_password", "")
        if not (
            self.config_dir
            and self.user
            and self.password
            and self.dsn
            and self.wallet_location
            and self.wallet_password
        ):
            raise ValueError("Ensure all connection parameters are provided.")

    @staticmethod
    def get_id() -> str:
        return "oracledb|49e3b4c1-9c34-43fc-89a4-96950821ade0"

    @staticmethod
    def get_name() -> str:
        return "OracleDB"

    @staticmethod
    def get_description() -> str:
        return "oracledb Database"

    @staticmethod
    def get_icon() -> str:
        return "/icons/connector-icons/Oracle.png"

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

    def get_engine(self) -> Connection:
        con = oracledb.connect(
            config_dir=self.config_dir,
            user=self.user,
            password=self.password,
            dsn=self.dsn,
            wallet_location=self.wallet_location,
            wallet_password=self.wallet_password,
        )
        return con

    def sql_to_db_mapping(self, value: Any, column_name: str | None = None) -> str:
        """Function to generate information schema of the corresponding table.

        Args:
            value (Any): python value of any datatype
            column_name (str | None): name of the column being mapped

        Returns:
            str: database columntype
        """
        data_type = type(value)
        if data_type in (dict, list):
            if column_name and column_name.endswith("_v2"):
                return str(DatabaseTypeConstants.ORACLE_CLOB)
            else:
                return str(DatabaseTypeConstants.ORACLE_VARCHAR2)

        mapping = {
            str: DatabaseTypeConstants.ORACLE_VARCHAR2,
            int: DatabaseTypeConstants.ORACLE_NUMBER,
            float: DatabaseTypeConstants.ORACLE_LONG,
            datetime.datetime: DatabaseTypeConstants.ORACLE_TIMESTAMP,
        }
        return str(mapping.get(data_type, DatabaseTypeConstants.ORACLE_VARCHAR2))

    def get_create_table_base_query(self, table: str) -> str:
        """Function to create a base create table sql query.

        Args:
            table (str): db-connector table name

        Returns:
            str: generates a create sql base query with the constant columns
        """
        qt = safe_identifier(table, QuoteStyle.DOUBLE_QUOTE)
        sql_query = (
            f"CREATE TABLE {qt} "
            f"(id VARCHAR2(32767) , "
            f"created_by VARCHAR2(32767), created_at TIMESTAMP, "
            f"metadata CLOB, "
            f"user_field_1 NUMBER(1) DEFAULT 0, "
            f"user_field_2 NUMBER DEFAULT 0, "
            f"user_field_3 VARCHAR2(32767) DEFAULT NULL, "
            f"status VARCHAR2(10), "
            f"error_message VARCHAR2(32767), "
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
            Oracle does not support multiple ADD clauses in a single ALTER TABLE statement.
            Each column addition requires a separate ALTER TABLE statement.
        """
        # Return one ALTER statement per column for Oracle compatibility
        qt = safe_identifier(table_name, QuoteStyle.DOUBLE_QUOTE)
        qc = safe_identifier(f"{column_name}_v2", QuoteStyle.DOUBLE_QUOTE)
        return [
            f"ALTER TABLE {qt} ADD {qc} CLOB",
            f"ALTER TABLE {qt} ADD metadata CLOB",
            f"ALTER TABLE {qt} ADD user_field_1 NUMBER(1) DEFAULT 0",
            f"ALTER TABLE {qt} ADD user_field_2 NUMBER DEFAULT 0",
            f"ALTER TABLE {qt} ADD user_field_3 VARCHAR2(32767) DEFAULT NULL",
            f"ALTER TABLE {qt} ADD status VARCHAR2(10)",
            f"ALTER TABLE {qt} ADD error_message VARCHAR2(32767)",
        ]

    def get_sql_insert_query(
        self, table_name: str, sql_keys: list[str], sql_values: list[str] | None = None
    ) -> str:
        """Function to generate parameterised insert sql query.

        Args:
            table_name (str): db-connector table name
            sql_keys (list[str]): column names
            sql_values (list[str], optional): SQL values for database-specific handling (ignored for Oracle)

        Returns:
            str: returns a string with parameterised insert sql query
        """
        qt = safe_identifier(table_name, QuoteStyle.DOUBLE_QUOTE)
        # Validate column names but don't quote — Oracle normalizes
        # unquoted to UPPERCASE, matching existing table schemas.
        for k in sql_keys:
            validate_identifier(k)
        columns = ", ".join(sql_keys)
        values = []
        for key in sql_keys:
            if key == "created_at":
                values.append("TO_TIMESTAMP(:created_at, 'YYYY-MM-DD HH24:MI:SS.FF')")
            else:
                values.append(f":{key}")
        return f"INSERT INTO {qt} ({columns}) VALUES ({', '.join(values)})"

    def execute_query(
        self, engine: Any, sql_query: str, sql_values: Any, **kwargs: Any
    ) -> None:
        """Executes create/insert query with Oracle-specific error handling.

        Args:
            engine (Any): oracle db client engine
            sql_query (str): sql create table/insert into table query
            sql_values (Any): sql data to be insertted
        """
        sql_keys = list(kwargs.get("sql_keys", []))
        with engine.cursor() as cursor:
            try:
                if sql_values:
                    params = dict(zip(sql_keys, sql_values, strict=False))
                    cursor.execute(sql_query, params)
                else:
                    cursor.execute(sql_query)
                engine.commit()
            except oracledb.DatabaseError as e:
                logger.debug(f"Oracle database error occurred: {str(e)}")
                if "ORA-00955" in str(e):
                    logger.info("Table already exists (ORA-00955) for oracle-db")
                else:
                    raise

    def get_information_schema(self, table_name: str) -> dict[str, str]:
        """Function to generate information schema of the big query table.

        Args:
            table_name (str): db-connector table name

        Returns:
            dict[str, str]: a dictionary contains db column name and
            db column types of corresponding table
        """
        query = (
            "SELECT column_name, data_type FROM "
            "user_tab_columns WHERE "
            "table_name = UPPER(:table_name)"
        )
        results = self.execute(query=query, params={"table_name": table_name})
        column_types: dict[str, str] = self.get_db_column_types(
            columns_with_types=results
        )
        return column_types
