"""Session-owned ClickHouse topology, string and stored-column metadata."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Protocol

import ibis.expr.operations as ops
from ibis.backends import BaseBackend

from marivo.datasource.engines.statements import ProviderStatement, register_provider_statements
from marivo.datasource.ir import TableSourceIR
from marivo.datasource.metadata_types import _database_label, _empty_to_none

register_provider_statements(
    "clickhouse",
    {
        "columns.catalog": ProviderStatement(
            statement_id="clickhouse.columns.catalog",
            template=(
                "SELECT name, type, default_kind FROM system.columns "
                "WHERE database = coalesce(nullIf({database}, ''), currentDatabase()) "
                "AND table = {table}"
            ),
            literal_slots=frozenset({"table", "database"}),
            allowed_purposes=frozenset({"datasource.metadata.clickhouse"}),
        ),
        "tables.catalog": ProviderStatement(
            statement_id="clickhouse.tables.catalog",
            template=(
                "SELECT t.engine AS engine, c.name AS name, c.type AS type, "
                "c.default_kind AS default_kind "
                "FROM (SELECT database, name, engine FROM system.tables "
                "WHERE database = coalesce(nullIf({database}, ''), currentDatabase()) "
                "AND name = {table} LIMIT 1) t "
                "LEFT JOIN (SELECT database, table, name, type, default_kind FROM system.columns "
                "WHERE database = coalesce(nullIf({database}, ''), currentDatabase()) "
                "AND table = {table}) c ON t.database = c.database AND t.name = c.table"
            ),
            literal_slots=frozenset({"table", "database"}),
            allowed_purposes=frozenset({"datasource.metadata.clickhouse"}),
        ),
        "tables.engine": ProviderStatement(
            statement_id="clickhouse.tables.engine",
            template=(
                "SELECT engine FROM system.tables "
                "WHERE database = coalesce(nullIf({database}, ''), currentDatabase()) "
                "AND name = {table} LIMIT 1"
            ),
            literal_slots=frozenset({"table", "database"}),
            allowed_purposes=frozenset({"datasource.metadata.clickhouse"}),
        ),
    },
)


class ReadRows(Protocol):
    def __call__(
        self, backend: BaseBackend, statement_id: str, *, values: Mapping[str, object]
    ) -> tuple[dict[str, object], ...]: ...


_TableName = tuple[str, str]


class ClickHouseTableCatalog:
    """Physical metadata shared by the readers of one source session."""

    def __init__(self, backend: BaseBackend, read_rows: ReadRows) -> None:
        self._backend = backend
        self._read_rows = read_rows
        try:
            database: object = backend.con.database
        except AttributeError:
            database = None
        # When the driver leaves the database implicit, resolve it in the catalog statement.
        self._database = database if isinstance(database, str) else ""
        self._engines: dict[_TableName, str | None] = {}
        self._columns: dict[_TableName, tuple[dict[str, object], ...]] = {}

    def _name(self, source: TableSourceIR) -> _TableName:
        return _database_label(source.database) or self._database, source.table

    def _read(self, statement: str, name: _TableName) -> tuple[dict[str, object], ...]:
        database, table = name
        return self._read_rows(
            self._backend, statement, values={"table": table, "database": database}
        )

    def _engine(self, name: _TableName) -> str | None:
        if name not in self._engines:
            rows = self._read("clickhouse.tables.engine", name)
            self._engines[name] = _empty_to_none(rows[0].get("engine")) if len(rows) == 1 else None
        return self._engines[name]

    def _column_rows(self, name: _TableName) -> tuple[dict[str, object], ...]:
        if name not in self._columns:
            self._columns[name] = self._read("clickhouse.columns.catalog", name)
        return self._columns[name]

    def engine(self, source: TableSourceIR) -> str | None:
        return self._engine(self._name(source))

    def join_issue(self, source: TableSourceIR) -> str | None:
        engine = self.engine(source)
        if engine is None:
            return f"{source.table}: physical table metadata is unavailable"
        if engine.endswith("MergeTree") or engine == "Distributed":
            return None
        return f"{source.table}: engine={engine} does not establish its physical join topology"

    def decoded_strings(self, source: TableSourceIR, *, enums: bool = False) -> frozenset[str]:
        """Enum equality uses decoded values, while native Enum order is numeric."""
        return frozenset(
            str(row["name"])
            for row in self._column_rows(self._name(source))
            if str(row.get("type")) in ("String", "Nullable(String)", "LowCardinality(String)")
            or (
                enums
                and re.fullmatch(r"(?:Nullable\()?Enum(?:8|16)\(.*\)\)?", str(row.get("type")))
            )
        )

    def stored_projection(self, table: ops.DatabaseTable) -> bool:
        if table.source is not self._backend:
            return False
        name = (table.namespace.database or self._database, table.name)
        if name not in self._engines and name not in self._columns:
            rows = self._read("clickhouse.tables.catalog", name)
            self._engines[name] = _empty_to_none(rows[0].get("engine")) if rows else None
            self._columns[name] = tuple(row for row in rows if row.get("name"))
        engine = self._engine(name)
        if engine is None or not (
            engine.endswith("MergeTree") or engine in ("Memory", "Log", "TinyLog", "StripeLog")
        ):
            return False
        columns = self._column_rows(name)
        return set(table.schema.names) <= {row.get("name") for row in columns} and all(
            row.get("default_kind") == "" for row in columns
        )

    def clear(self) -> None:
        self._engines.clear()
        self._columns.clear()
