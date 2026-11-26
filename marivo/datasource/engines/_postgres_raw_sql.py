"""Read original PostgreSQL statements through libpq's single-row mode."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from ibis.backends import BaseBackend

from marivo.datasource.engines.base import (
    CursorFrame,
    bounded_raw_sql_unsupported,
    encode_bounded_statement,
    validate_bounded_columns,
)

if TYPE_CHECKING:
    from psycopg.pq.abc import PGresult


def read_bounded_raw_sql(
    backend: BaseBackend,
    statement: str,
    *,
    max_rows: int,
    include_types: bool,
    mark_submitted: Callable[[], None],
) -> CursorFrame:
    from ibis.backends.postgres import Backend as PostgresBackend  # noqa: PLC0415 - Optional PostgreSQL provider.
    from psycopg import Connection, ProgrammingError  # noqa: PLC0415 - Optional PostgreSQL driver.
    from psycopg.adapt import Transformer  # noqa: PLC0415 - Optional PostgreSQL driver.
    from psycopg.errors import error_from_result  # noqa: PLC0415 - Optional PostgreSQL driver.
    from psycopg.generators import fetch, send  # noqa: PLC0415 - Optional PostgreSQL driver.
    from psycopg.pq import ExecStatus  # noqa: PLC0415 - Optional PostgreSQL driver.

    if not isinstance(backend, PostgresBackend):
        raise bounded_raw_sql_unsupported("postgres")
    connection: object = backend.con
    if not isinstance(connection, Connection):
        raise bounded_raw_sql_unsupported("postgres")

    native = connection.pgconn
    encoding = connection.info.encoding
    encoded = encode_bounded_statement(statement, encoding)

    def receive() -> PGresult:
        result: PGresult | None = connection.wait(fetch(native))
        if result is None:
            raise ProgrammingError("The bounded PostgreSQL stream ended without a terminal result.")
        if result.status in (ExecStatus.FATAL_ERROR, ExecStatus.NONFATAL_ERROR):
            raise error_from_result(result, encoding)
        if result.status == ExecStatus.SINGLE_TUPLE and result.ntuples == 1:
            return result
        if result.status in (ExecStatus.TUPLES_OK, ExecStatus.COMMAND_OK) and result.ntuples == 0:
            return result
        raise ProgrammingError("The PostgreSQL driver returned an unsupported single-row response.")

    # Libpq submits the exact query and exposes the zero-row terminal descriptor.
    # The caller closes this dedicated connection without draining unread results.
    with connection.lock:
        mark_submitted()
        native.send_query_params(encoded, None)
        native.set_single_row_mode()
        connection.wait(send(native))
        result = receive()
        columns = tuple(
            (result.fname(index) or b"").decode(encoding) for index in range(result.nfields)
        )
        validate_bounded_columns(columns)
        types = (
            {column: str(result.ftype(index)) for index, column in enumerate(columns)}
            if include_types
            else {}
        )
        rows: list[dict[str, object]] = []
        adaptor = Transformer.from_context(connection)
        while result.status == ExecStatus.SINGLE_TUPLE:
            if len(rows) == max_rows:
                return CursorFrame(columns, tuple(rows), types, truncated=True)
            adaptor.set_pgresult(result, set_loaders=not rows)
            values = adaptor.load_row(0, tuple)
            rows.append(dict(zip(columns, values, strict=True)))
            result = receive()
        return CursorFrame(columns, tuple(rows), types)
