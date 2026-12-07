"""Read ClickHouse RowBinary results without buffering or draining native blocks."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from functools import partial
from io import BufferedReader, RawIOBase
from ipaddress import IPv4Address, IPv6Address
from struct import Struct
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

import pandas as pd
from ibis.backends import BaseBackend
from typing_extensions import Buffer, override

from marivo.datasource.engines.base import (
    CursorFrame,
    bounded_raw_sql_unsupported,
    encode_bounded_statement,
    validate_bounded_columns,
)
from marivo.datasource.errors import (
    DatasourceObservedEffects,
    DatasourceSourceCapabilityError,
    repair,
)

if TYPE_CHECKING:
    from clickhouse_connect.datatypes.base import TypeDef
    from urllib3.response import HTTPResponse

_FORMAT = "RowBinaryWithNamesAndTypes"
_EPOCH = date(1970, 1, 1)
_SCALAR_FORMATS = {
    "Int8": "b",
    "UInt8": "B",
    "Int16": "h",
    "UInt16": "H",
    "Int32": "i",
    "UInt32": "I",
    "Int64": "q",
    "UInt64": "Q",
    "Float32": "f",
    "Float64": "d",
    "Bool": "?",
    "Boolean": "?",
}
_WIDE_INTEGERS = {f"{prefix}{bits}" for prefix in ("Int", "UInt") for bits in (128, 256)}


class _ChunkReader(RawIOBase):
    """Expose each HTTP chunk without waiting to fill the buffered reader."""

    def __init__(self, chunks: Iterator[bytes]) -> None:
        self._chunks = chunks
        self._remaining = memoryview(b"")

    @override
    def readable(self) -> bool:
        return True

    @override
    def readinto(self, buffer: Buffer) -> int:
        view = memoryview(buffer).cast("B")
        if not self._remaining:
            self._remaining = memoryview(next(self._chunks, b""))
        size = min(len(view), len(self._remaining))
        view[:size] = self._remaining[:size]
        self._remaining = self._remaining[size:]
        return size


def _response_chunks(response: HTTPResponse) -> Iterator[bytes]:
    tag = response.headers.get("X-ClickHouse-Exception-Tag")
    # The leading CRLF belongs to the error frame. Even one byte could otherwise
    # complete a narrow result row before the next HTTP chunk reveals the tag.
    marker = f"\r\n__exception__\r\n{tag}\r\n".encode() if tag else b""
    pending = b""
    for chunk in response.stream(64 * 1024):
        if marker:
            chunk = pending + chunk
            if marker in chunk:
                raise RuntimeError("ClickHouse reported a native error in the streamed result.")
            # An exception marker may straddle the HTTP chunk boundary.
            split = next(
                (size for size in range(len(marker) - 1, 0, -1) if chunk.endswith(marker[:size])), 0
            )
            if split:
                chunk, pending = chunk[:-split], chunk[-split:]
            else:
                pending = b""
        if chunk:
            yield chunk
    if pending:
        yield pending


class _ByteReader(Protocol):
    def read(self, size: int, /) -> bytes: ...

    def peek(self, size: int, /) -> bytes: ...


def _exact(stream: _ByteReader, size: int) -> bytes:
    value = stream.read(min(size, 64 * 1024))
    if len(value) == size:
        return value
    data = bytearray(value)
    while len(data) < size:
        chunk = stream.read(min(size - len(data), 64 * 1024))
        if not chunk:
            raise EOFError("ClickHouse ended its RowBinary result inside a field.")
        data.extend(chunk)
    return bytes(data)


def _varuint(stream: _ByteReader) -> int:
    value = 0
    for shift in range(0, 70, 7):
        byte = _exact(stream, 1)[0]
        value |= (byte & 127) << shift
        if byte < 128 and value < 2**64:
            return value
    raise ValueError("Invalid RowBinary length in the ClickHouse result.")


def _string(stream: _ByteReader) -> bytes:
    return _exact(stream, _varuint(stream))


def _text(stream: _ByteReader) -> str | bytes:
    value = _string(stream)
    try:
        return value.decode()
    except UnicodeDecodeError:
        return value


def _int(stream: _ByteReader, size: int, *, signed: bool = False) -> int:
    return int.from_bytes(_exact(stream, size), "little", signed=signed)


def _unpack(stream: _ByteReader, binary: Struct) -> object:
    return binary.unpack(_exact(stream, binary.size))[0]


def _decimal(stream: _ByteReader, size: int, scale: int) -> Decimal:
    return Decimal(f"{_int(stream, size, signed=True)}e-{scale}")


def _timestamp(stream: _ByteReader, scale: int | None) -> datetime:
    if scale is None:
        return datetime.fromtimestamp(_int(stream, 4), tz=timezone.utc)
    ticks = _int(stream, 8, signed=True)
    nanos = ticks * 10 ** (9 - scale)
    micros, remainder = divmod(nanos, 1000)
    if not remainder:
        return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=micros)
    if not pd.Timestamp.min.value <= nanos <= pd.Timestamp.max.value:
        raise DatasourceSourceCapabilityError(
            message="The ClickHouse timestamp cannot be represented exactly at nanosecond precision.",
            expected="a UTC instant in the pandas nanosecond range or an exact microsecond value",
            received=f"DateTime64({scale}) outside the nanosecond range",
            location="md.raw_sql.result.columns",
            effect_observed=DatasourceObservedEffects(query_executed=True),
            repair=repair(
                kind="retry",
                canonical_id="raw_sql",
                action="Cast the timestamp to String in the original SQL to retain its precision.",
            ),
        )
    return pd.Timestamp(nanos, unit="ns", tz="UTC")


_Read = Callable[[_ByteReader], object]


def _nullable(stream: _ByteReader, read: _Read) -> object:
    return None if _exact(stream, 1) == b"\x01" else read(stream)


def _container(name: str, definition: TypeDef) -> _Read:
    children = tuple(_column_reader(str(child)) for child in definition.values)
    if name == "Array":
        return lambda stream: [children[0](stream) for _ in range(_varuint(stream))]
    if name == "Map":
        return lambda stream: [
            (children[0](stream), children[1](stream)) for _ in range(_varuint(stream))
        ]
    if definition.keys:
        return lambda stream: {
            key: read(stream) for key, read in zip(definition.keys, children, strict=True)
        }
    return lambda stream: tuple(read(stream) for read in children)


_SIMPLE_READERS: dict[str, _Read] = {
    **{name: partial(_unpack, binary=Struct(f"<{fmt}")) for name, fmt in _SCALAR_FORMATS.items()},
    **{
        name: partial(_int, size=int(name.removeprefix("U")[3:]) // 8, signed=name[0] == "I")
        for name in _WIDE_INTEGERS
    },
    "String": _text,
    "Date": lambda stream: _EPOCH + timedelta(days=_int(stream, 2)),
    "Date32": lambda stream: _EPOCH + timedelta(days=_int(stream, 4, signed=True)),
    "DateTime": partial(_timestamp, scale=None),
    "IPv4": lambda stream: str(IPv4Address(_int(stream, 4))),
    "IPv6": lambda stream: str(IPv6Address(_exact(stream, 16))),
    "UUID": lambda stream: str(UUID(int=(_int(stream, 8) << 64) | _int(stream, 8))),
    "Nothing": lambda stream: None,
}


def _special_reader(name: str, definition: TypeDef, native: str) -> _Read:
    if name in {"Array", "Tuple", "Map"}:
        return _container(name, definition)
    if name == "SimpleAggregateFunction":
        return _column_reader(str(definition.values[-1]))
    if name == "FixedString":
        return partial(_exact, size=int(definition.values[0]))
    if name == "DateTime64":
        return partial(_timestamp, scale=int(definition.values[0]))
    if name in {"Enum8", "Enum16"}:
        labels = dict(zip(definition.values, definition.keys, strict=True))
        return lambda stream: labels[_int(stream, 1 if name == "Enum8" else 2, signed=True)]
    if name == "Decimal":
        precision, scale = map(int, definition.values)
        size = next(
            size for limit, size in ((9, 4), (18, 8), (38, 16), (76, 32)) if precision <= limit
        )
        return partial(_decimal, size=size, scale=scale)
    if name in {"Decimal32", "Decimal64", "Decimal128", "Decimal256"}:
        return partial(_decimal, size=int(name[7:]) // 8, scale=int(definition.values[0]))
    raise DatasourceSourceCapabilityError(
        message="ClickHouse returned a type that the bounded RowBinary reader cannot decode.",
        expected="a supported RowBinary result column type",
        received=native,
        location="md.raw_sql.result.columns",
        effect_observed=DatasourceObservedEffects(query_executed=True),
        repair=repair(
            kind="retry",
            canonical_id="raw_sql",
            action="Cast the result column to String or another supported type.",
        ),
    )


def _column_reader(native: str) -> _Read:
    from clickhouse_connect.datatypes.registry import parse_name  # noqa: PLC0415 - Optional ClickHouse provider.

    name, _, definition = parse_name(native)
    read = _SIMPLE_READERS.get(name) or _special_reader(name, definition, native)
    return partial(_nullable, read=read) if "Nullable" in definition.wrappers else read


def _read_result(stream: _ByteReader, max_rows: int, include_types: bool) -> CursorFrame:
    if not stream.peek(1):
        return CursorFrame((), (), {})
    count = _varuint(stream)
    columns = tuple(_string(stream).decode() for _ in range(count))
    validate_bounded_columns(columns)
    native_types = tuple(_string(stream).decode() for _ in columns)
    readers = tuple(_column_reader(native) for native in native_types)
    rows: list[dict[str, object]] = []
    if not columns:
        raise ValueError("ClickHouse returned an invalid RowBinary result header.")
    while len(rows) < max_rows and stream.peek(1):
        rows.append(dict(zip(columns, (read(stream) for read in readers), strict=True)))
    truncated = bool(stream.peek(1))
    if truncated:
        # Confirm the extra row before reporting truncation. An incomplete row is a read error.
        for read in readers:
            read(stream)
    types = dict(zip(columns, native_types, strict=True)) if include_types else {}
    return CursorFrame(columns, tuple(rows), types, truncated)


def read_bounded_raw_sql(
    backend: BaseBackend,
    statement: str,
    *,
    max_rows: int,
    include_types: bool,
    mark_submitted: Callable[[], None],
) -> CursorFrame:
    from clickhouse_connect.driver.httpclient import HttpClient  # noqa: PLC0415 - Optional ClickHouse provider.
    from ibis.backends.clickhouse import Backend as ClickHouseBackend  # noqa: PLC0415 - Optional ClickHouse provider.
    from urllib3.response import HTTPResponse  # noqa: PLC0415 - Optional ClickHouse transport.

    if not isinstance(backend, ClickHouseBackend):
        raise bounded_raw_sql_unsupported("clickhouse")
    client: object = backend.con
    if not isinstance(client, HttpClient):
        raise bounded_raw_sql_unsupported("clickhouse")
    encode_bounded_statement(statement, "utf-8")
    # Before 25.11, the server can append an unframed error to an otherwise
    # successful response. Buffer on the server so it reports failures as HTTP errors.
    wait_for_result = not client.min_version("25.11")
    mark_submitted()
    response = client.raw_stream(
        statement,
        settings={"wait_end_of_query": int(wait_for_result), "compress": 0},
        transport_settings={"X-ClickHouse-Format": _FORMAT, "Accept-Encoding": "identity"},
    )
    if not isinstance(response, HTTPResponse):
        response.close()
        raise RuntimeError("The ClickHouse driver did not return a streaming HTTP response.")
    try:
        reported = response.headers.get("X-ClickHouse-Format")
        if reported is not None and reported != _FORMAT:
            raise ValueError(
                "The ClickHouse result format differs from the requested RowBinary format."
            )
        with BufferedReader(_ChunkReader(_response_chunks(response))) as stream:
            return _read_result(stream, max_rows, include_types)
    finally:
        response.close()
        response.release_conn()
