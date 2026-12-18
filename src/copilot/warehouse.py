"""One small interface over three engines, so the agent code never changes:

* DuckDBWarehouse        - local lakehouse file, for development and demos
* SparkWarehouse         - inside a Databricks notebook or job (Delta tables in Unity Catalog)
* DatabricksSQLWarehouse - a Databricks SQL warehouse via the Statement Execution API
                           (works from a laptop and from Model Serving)

Parameters use the `:name` style everywhere.
"""

from __future__ import annotations

import re
import threading
import time
from abc import ABC, abstractmethod
from typing import Any

import pandas as pd

from .config import Settings

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def check_identifier(name: str) -> str:
    if not _IDENT.match(name or ""):
        raise ValueError(f"Invalid table name: {name!r}")
    return name


class Warehouse(ABC):
    name: str = "base"

    @abstractmethod
    def query(self, sql: str, params: dict[str, Any] | None = None) -> pd.DataFrame: ...

    @abstractmethod
    def execute(self, sql: str, params: dict[str, Any] | None = None) -> None: ...

    @abstractmethod
    def _all_tables(self) -> list[str]: ...

    def list_tables(self, include_bronze: bool = False) -> list[str]:
        tables = sorted(self._all_tables())
        return tables if include_bronze else [t for t in tables if not t.startswith("bronze_")]

    def describe(self, table: str) -> pd.DataFrame:
        check_identifier(table)
        if table not in self.list_tables(include_bronze=True):
            raise ValueError(f"Unknown table: {table}")
        df = self.query(f"DESCRIBE {table}")
        df = df.rename(columns={"column_name": "column", "col_name": "column",
                                "column_type": "type", "data_type": "type"})
        df = df[~df["column"].astype(str).str.startswith("#")]
        return df[["column", "type"]].loc[df["column"].astype(str) != ""].reset_index(drop=True)


class DuckDBWarehouse(Warehouse):
    name = "duckdb"

    def __init__(self, path, read_only: bool = False):
        import duckdb

        self.path = str(path)
        try:
            self.con = duckdb.connect(self.path, read_only=read_only)
        except duckdb.IOException as exc:
            if "being used by another process" in str(exc) or "lock" in str(exc).lower():
                raise RuntimeError(
                    "The local lakehouse is open in another program (DuckDB allows one writer at a time). "
                    "Stop `copilot serve` or any other `copilot` command and try again.") from exc
            raise
        self._lock = threading.Lock()

    @staticmethod
    def _to_duckdb_params(sql: str) -> str:
        return re.sub(r"(?<![:\w]):([A-Za-z_]\w*)", r"$\1", sql)

    def query(self, sql, params=None):
        with self._lock:
            if params:
                return self.con.execute(self._to_duckdb_params(sql), params).df()
            return self.con.execute(sql).df()

    def execute(self, sql, params=None):
        with self._lock:
            if params:
                self.con.execute(self._to_duckdb_params(sql), params)
            else:
                self.con.execute(sql)

    def _all_tables(self):
        df = self.query("SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'")
        return df["table_name"].tolist()

    def close(self):
        self.con.close()


class SparkWarehouse(Warehouse):
    name = "spark"

    def __init__(self, spark, catalog: str, schema: str):
        self.spark = spark
        self.catalog, self.schema = check_identifier(catalog), check_identifier(schema)
        spark.sql(f"USE CATALOG {self.catalog}")
        spark.sql(f"USE SCHEMA {self.schema}")

    def query(self, sql, params=None):
        return self.spark.sql(sql, args=params or None).toPandas()

    def execute(self, sql, params=None):
        self.spark.sql(sql, args=params or None)

    def _all_tables(self):
        rows = self.spark.sql(f"SHOW TABLES IN {self.catalog}.{self.schema}").collect()
        return [r["tableName"] for r in rows if not r["isTemporary"]]


class DatabricksSQLWarehouse(Warehouse):
    name = "databricks_sql"
    _NUMERIC = {"BYTE", "SHORT", "INT", "LONG", "FLOAT", "DOUBLE", "DECIMAL"}

    def __init__(self, warehouse_id: str, catalog: str, schema: str, client=None):
        from databricks.sdk import WorkspaceClient

        if not warehouse_id:
            raise ValueError("DATABRICKS_WAREHOUSE_ID is required for the databricks_sql backend")
        self.w = client or WorkspaceClient()
        self.warehouse_id = warehouse_id
        self.catalog, self.schema = check_identifier(catalog), check_identifier(schema)

    def _run(self, sql, params=None):
        from databricks.sdk.service.sql import StatementParameterListItem, StatementState

        parameters = []
        for key, value in (params or {}).items():
            kind = "INT" if isinstance(value, int) and not isinstance(value, bool) else (
                "DOUBLE" if isinstance(value, float) else "STRING")
            parameters.append(StatementParameterListItem(
                name=key, value=None if value is None else str(value), type=kind))
        resp = self.w.statement_execution.execute_statement(
            statement=sql, warehouse_id=self.warehouse_id, catalog=self.catalog, schema=self.schema,
            parameters=parameters or None, wait_timeout="30s")
        while resp.status.state in (StatementState.PENDING, StatementState.RUNNING):
            time.sleep(1)
            resp = self.w.statement_execution.get_statement(resp.statement_id)
        if resp.status.state != StatementState.SUCCEEDED:
            message = resp.status.error.message if resp.status.error else resp.status.state
            raise RuntimeError(f"Databricks SQL failed: {message}")
        return resp

    def query(self, sql, params=None):
        resp = self._run(sql, params)
        if not resp.manifest or not resp.manifest.schema:
            return pd.DataFrame()
        columns = resp.manifest.schema.columns
        rows = list(resp.result.data_array or []) if resp.result else []
        for chunk in range(1, resp.manifest.total_chunk_count or 1):
            part = self.w.statement_execution.get_statement_result_chunk_n(resp.statement_id, chunk)
            rows.extend(part.data_array or [])
        df = pd.DataFrame(rows, columns=[c.name for c in columns])
        for col in columns:
            type_name = col.type_name.value if col.type_name else ""
            if type_name in self._NUMERIC:
                df[col.name] = pd.to_numeric(df[col.name])
            elif type_name == "BOOLEAN":
                df[col.name] = df[col.name].map({"true": True, "false": False})
        return df

    def execute(self, sql, params=None):
        self._run(sql, params)

    def _all_tables(self):
        df = self.query(f"SHOW TABLES IN {self.catalog}.{self.schema}")
        return df["tableName"].tolist()


def get_warehouse(settings: Settings, spark=None) -> Warehouse:
    backend = settings.backend.lower()
    if backend == "duckdb":
        if not settings.duckdb_path.exists():
            raise FileNotFoundError(
                f"No lakehouse at {settings.duckdb_path}. Run `copilot setup` first.")
        return DuckDBWarehouse(settings.duckdb_path)
    if backend == "spark":
        if spark is None:
            from pyspark.sql import SparkSession

            spark = SparkSession.getActiveSession()
        return SparkWarehouse(spark, settings.catalog, settings.schema)
    if backend == "databricks_sql":
        return DatabricksSQLWarehouse(settings.warehouse_id, settings.catalog, settings.schema)
    raise ValueError(f"Unknown COPILOT_BACKEND: {settings.backend}")
