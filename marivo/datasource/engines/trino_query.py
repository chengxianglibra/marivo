"""Trino SQL expressions and catalog namespace normalization."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from typing import Protocol, cast

import ibis
import ibis.expr.datatypes as dt
import ibis.expr.operations as ops
import ibis.expr.schema as sch
import ibis.expr.types as ir
import pandas as pd
import pyarrow as pa
from ibis.backends import BaseBackend
from ibis.expr.operations.udf import InputType

from marivo.datasource.arrow_types import native_pandas_type
from marivo.datasource.engines.query import KeyRows, zipped_key_arrays


def _trino_namespace(
    database: str | tuple[str, ...] | None,
    *,
    catalog: str,
    default_schema: str | None,
) -> tuple[str, str | None]:
    if isinstance(database, tuple):
        if len(database) >= 2:
            return str(database[0]), str(database[1])
        if len(database) == 1:
            return catalog, str(database[0])
        return catalog, None
    if database is not None:
        parts = str(database).split(".")
        if len(parts) == 2 and all(parts):
            return parts[0], parts[1]
        return catalog, str(database)
    return catalog, default_schema


def _trino_encode(value: str) -> bytes:
    raise NotImplementedError("native Trino to_utf8")


_TRINO_ENCODE: Callable[[ir.Value], ir.Value] = ibis.udf.scalar.builtin(
    name="to_utf8", signature=(("string",), "binary")
)(_trino_encode)


def string_bytes(value: ir.Value) -> ir.Value:
    return _TRINO_ENCODE(value)


def inline_key_relation(schema: sch.Schema, records: KeyRows) -> ir.Table | None:
    if not schema or any(
        dtype.copy(nullable=True) not in (dt.int64, dt.string) for dtype in schema.types
    ):
        return None
    return zipped_key_arrays(schema, records)


def issued_read_eligible(table: ir.Table) -> bool:
    """Use the issued SQL when Ibis's pre-execution hooks have no side effects."""
    # Ibis's UDF registration hook uses this discriminator to skip built-in functions.
    return not table.op().find(ops.InMemoryTable) and all(
        node.__input_type__ == InputType.BUILTIN for node in table.op().find(ops.ScalarUDF)
    )


class _TrinoCursor(Protocol):
    def fetchmany(self, size: int) -> list[list[object]]: ...

    def close(self) -> None: ...


def read_issued_query(
    backend: BaseBackend,
    sql: str,
    table: ir.Table,
    _expected: pa.Schema,
    mark_submitted: Callable[[], None],
) -> pd.DataFrame:
    """Submit the issued query with Ibis's existing cursor-to-Arrow conversion."""
    schema = table.schema().to_pyarrow()
    struct = pa.struct(list(schema))
    mark_submitted()
    with closing(cast("_TrinoCursor", backend.raw_sql(sql))) as cursor:
        batches = []
        while rows := cursor.fetchmany(1_000_000):
            records = pa.array(map(tuple, rows), type=struct)
            batches.append(pa.RecordBatch.from_struct_array(records))
    arrow = pa.Table.from_batches(batches, schema=schema).cast(schema)
    result: pd.DataFrame = arrow.to_pandas(types_mapper=native_pandas_type)
    return result
