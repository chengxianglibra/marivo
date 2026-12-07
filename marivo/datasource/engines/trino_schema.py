"""Trino catalog types and invocation-scoped schema binding."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from operator import itemgetter
from typing import TypeAlias, cast

import ibis.expr.operations as ops
import ibis.expr.schema as sch
from ibis.backends import BaseBackend
from ibis.backends.sql.datatypes import TrinoType
from ibis.common.exceptions import TableNotFound
from sqlglot import expressions as sge

from marivo.datasource.ir import DatasourceIR


def is_physical_varchar(data_type: str) -> bool:
    """Recognize Trino's exact varying-width physical string type."""
    return re.fullmatch(r"varchar(?:\([0-9]+\))?", data_type.strip(), re.IGNORECASE) is not None


_ColumnRow: TypeAlias = tuple[str, str, bool | None, int]
_TableLocation: TypeAlias = tuple[str | None, str | None, str]


def _get_table_columns(
    backend: BaseBackend,
    table_name: str,
    *,
    catalog: str | None,
    database: str | None,
) -> tuple[_ColumnRow, ...]:
    """Read raw type and schema facts from the same physical relation."""
    query = (
        sge.select(
            sge.column("column_name"),
            sge.column("data_type"),
            sge.column("is_nullable").eq(sge.convert("YES")).as_("nullable"),
            sge.column("ordinal_position"),
        )
        .from_(sge.table_("columns", db="information_schema", catalog=catalog))
        .where(
            sge.column("table_name").eq(sge.convert(table_name)),
            sge.column("table_schema").eq(sge.convert(database)),
        )
    )
    with closing(backend.raw_sql(query)) as cursor:
        # Trino returns lists. The fixed projection determines each tuple's field types.
        rows = cast(
            "list[_ColumnRow]",
            [tuple(row) for row in cursor.fetchall()],
        )
    if not rows:
        raise TableNotFound(sge.table_(table_name, db=database, catalog=catalog).sql(backend.name))
    return tuple(sorted(rows, key=itemgetter(3)))


def _table_schema(backend: BaseBackend, rows: tuple[_ColumnRow, ...]) -> sch.Schema:
    type_mapper: type[TrinoType] = backend.compiler.type_mapper
    return sch.Schema(
        {
            name: type_mapper.from_string(data_type, nullable=nullable)
            for name, data_type, nullable, _ in rows
        }
    )


class TrinoSchemaFacts:
    """Capture the raw type that Ibis normalizes while binding one source session."""

    def __init__(self, backend: BaseBackend, datasource: DatasourceIR) -> None:
        self.backend = backend
        self._catalog = str(datasource.fields["catalog"])
        self._default_schema: str | None = None
        self._resolved = False
        self._tables: dict[_TableLocation, tuple[sch.Schema, frozenset[str]]] = {}

    @contextmanager
    def capture(self) -> Iterator[None]:
        token = _ACTIVE_SCHEMA_FACTS.set(self)
        try:
            yield
        finally:
            _ACTIVE_SCHEMA_FACTS.reset(token)

    def schema(self, catalog: str | None, database: str | None, table: str) -> sch.Schema:
        if not database and not self._resolved:
            self._default_schema = self.backend.current_database
            self._resolved = True
        location = (catalog or self._catalog, database or self._default_schema, table)
        if location not in self._tables:
            rows = _get_table_columns(
                self.backend, table, catalog=location[0], database=location[1]
            )
            self._tables[location] = (
                _table_schema(self.backend, rows),
                frozenset(
                    name for name, physical_type, _, _ in rows if is_physical_varchar(physical_type)
                ),
            )
        return self._tables[location][0]

    def varchar_columns(self, table: ops.DatabaseTable) -> frozenset[str] | None:
        if table.source is not self.backend:
            return None
        location = (
            table.namespace.catalog or self._catalog,
            table.namespace.database or self._default_schema,
            table.name,
        )
        facts = self._tables.get(location)
        return None if facts is None else facts[1]

    def clear(self) -> None:
        self._tables.clear()
        self._default_schema = None
        self._resolved = False


_ACTIVE_SCHEMA_FACTS: ContextVar[TrinoSchemaFacts | None] = ContextVar(
    "trino_source_schema_facts", default=None
)


def table_schema(
    backend: BaseBackend, table: str, *, catalog: str | None, database: str | None
) -> sch.Schema:
    """Resolve ordinary bindings with facts from the owning source, when present."""
    facts = _ACTIVE_SCHEMA_FACTS.get()
    if facts is not None and facts.backend is backend:
        return facts.schema(catalog, database, table)
    rows = _get_table_columns(
        backend, table, catalog=catalog, database=database or backend.current_database
    )
    return _table_schema(backend, rows)
