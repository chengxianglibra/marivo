"""Stream a bounded result from Trino's direct statement protocol."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol, TypeGuard, runtime_checkable
from urllib.parse import urlsplit

from marivo.datasource.engines.base import (
    CursorFrame,
    bounded_raw_sql_unsupported,
    encode_bounded_statement,
    validate_bounded_columns,
)

if TYPE_CHECKING:
    from ibis.backends import BaseBackend
    from requests import Response

_WHITESPACE = b" \r\t\n"
_CLOSING = {ord("["): ord("]"), ord("{"): ord("}")}
_STRUCTURAL = re.compile(rb'[\[\]{}"]')
_STRING = re.compile(rb'["\\]')
_DELIMITER = re.compile(rb"[,\]} \r\t\n]")
_CHUNK_SIZE = 8192
_ENCODING_HEADER = "X-Trino-Query-Data-Encoding"


class _JsonStream:
    """Frame JSON values before decoding. Discarded values retain no byte buffer."""

    def __init__(self, chunks: Iterable[bytes]) -> None:
        self._chunks = iter(chunks)
        self._chunk = b""
        self._index = 0

    def _ready(self) -> bool:
        while self._index == len(self._chunk):
            chunk = next(self._chunks, None)
            if chunk is None:
                return False
            self._chunk = chunk
            self._index = 0
        return True

    def _take(self, end: int, capture: bytearray | None) -> None:
        if capture is not None:
            capture.extend(self._chunk[self._index : end])
        self._index = end

    def _skip_to(self, pattern: re.Pattern[bytes], capture: bytearray | None) -> int:
        while self._ready():
            match = pattern.search(self._chunk, self._index)
            if match is not None:
                self._take(match.start(), capture)
                return self._chunk[self._index]
            self._take(len(self._chunk), capture)
        raise ValueError("Unexpected end of Trino statement response")

    def peek(self) -> int:
        while self._ready():
            value = self._chunk[self._index]
            if value not in _WHITESPACE:
                return value
            self._index += 1
        raise ValueError("Unexpected end of Trino statement response")

    def accept(self, value: str) -> bool:
        if self.peek() != ord(value):
            return False
        self._index += 1
        return True

    def expect(self, value: str) -> None:
        if not self.accept(value):
            raise ValueError("Unexpected token in Trino statement response")

    def _string(self, capture: bytearray | None) -> None:
        self._take(self._index + 1, capture)
        while (token := self._skip_to(_STRING, capture)) == ord("\\"):
            self._take(self._index + 1, capture)
            if not self._ready():
                raise ValueError("Incomplete escape in Trino statement response")
            self._take(self._index + 1, capture)
        assert token == ord('"')
        self._take(self._index + 1, capture)

    def _compound(self, value: int, capture: bytearray | None) -> None:
        ends = [_CLOSING[value]]
        self._take(self._index + 1, capture)
        while ends:
            token = self._skip_to(_STRUCTURAL, capture)
            if token == ord('"'):
                self._string(capture)
                continue
            if token in _CLOSING:
                ends.append(_CLOSING[token])
            elif token != ends.pop():
                raise ValueError("Mismatched JSON brackets in Trino statement response")
            self._take(self._index + 1, capture)

    def _value(self, capture: bytearray | None) -> None:
        token = self.peek()
        if token == ord('"'):
            self._string(capture)
        elif token in _CLOSING:
            self._compound(token, capture)
        else:
            self._skip_to(_DELIMITER, capture)

    def read(self) -> object:
        data = bytearray()
        self._value(data)
        # The native driver uses the standard JSON numeric decoder before RowMapper.
        decoded: object = json.loads(data)
        return decoded

    def skip(self) -> None:
        self._value(None)


class _StreamingSession(Protocol):
    # Requests accepts None to remove a header during merging. Its stubs omit this.
    def request(
        self,
        method: str,
        url: str,
        /,
        *,
        data: bytes | None,
        headers: Mapping[str, str | None],
        proxies: dict[str, str],
        timeout: float | tuple[float, float],
        stream: bool,
        allow_redirects: bool,
    ) -> Response: ...


class _NativeRequest(Protocol):
    statement_url: str
    http_headers: Mapping[str, str | None]

    # trino-python-client exposes stream=False in its public post/get methods.
    # The existing Session is needed to retain authentication, cookies and TLS.
    _http_session: _StreamingSession

    def raise_response_error(self, response: Response) -> None: ...


@runtime_checkable
class _NativeConnection(Protocol):
    request_timeout: float | tuple[float, float]

    def _create_request(self) -> _NativeRequest: ...


class _RowMapper(Protocol):
    def map(self, rows: list[list[object]], /) -> list[list[object]]: ...


class _RowMapperFactory(Protocol):
    def create(
        self, columns: list[dict[str, object]], legacy_primitive_types: bool, /
    ) -> _RowMapper: ...


@runtime_checkable
class _NativeMapperModule(Protocol):
    # Trino 0.321 defines the mapper in client. Newer drivers import it there.
    def RowMapperFactory(self) -> _RowMapperFactory: ...  # noqa: N802 - Native Trino class name.


def _origin(url: str) -> tuple[str, str, int]:
    selected = urlsplit(url)
    if (
        selected.scheme not in {"http", "https"}
        or selected.hostname is None
        or selected.username is not None
        or selected.password is not None
        or selected.fragment
    ):
        raise ValueError("Invalid Trino statement URI")
    return (
        selected.scheme,
        selected.hostname,
        selected.port if selected.port is not None else (443 if selected.scheme == "https" else 80),
    )


@dataclass(frozen=True)
class _Transport:
    session: _StreamingSession
    statement_url: str
    headers: Mapping[str, str | None]
    timeout: float | tuple[float, float]
    origin: tuple[str, str, int]
    raise_response_error: Callable[[Response], None]

    @classmethod
    def from_connection(cls, connection: object) -> _Transport:
        from requests.structures import CaseInsensitiveDict  # noqa: PLC0415 - Optional Trino transport.

        # Adapter for the native driver's configured statement request. Public
        # Cursor methods buffer pages; do not change the connection or its driver.
        if not isinstance(connection, _NativeConnection):
            raise bounded_raw_sql_unsupported("trino")
        request = connection._create_request()  # noqa: SLF001 - native request has bound auth, URI and headers
        headers = CaseInsensitiveDict(request.http_headers)
        # requests drops None-valued headers even if the native session set one.
        headers[_ENCODING_HEADER] = None
        headers.setdefault("Content-Type", "text/plain; charset=utf-8")
        return cls(
            request._http_session,  # noqa: SLF001 - stream through the driver's authenticated HTTP Session
            request.statement_url,
            headers,
            connection.request_timeout,
            _origin(request.statement_url),
            request.raise_response_error,
        )

    def validate_continuation(self, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str) or _origin(value) != self.origin:
            raise ValueError("Trino statement continuation does not match the authenticated origin")
        return value

    def send(self, method: str, uri: str, data: bytes | None = None) -> Response:
        from requests.exceptions import RequestException  # noqa: PLC0415 - Optional Trino transport.
        from trino.client import PROXIES  # noqa: PLC0415 - Optional Trino driver.

        try:
            return self.session.request(
                method,
                uri,
                data=data,
                headers=self.headers,
                proxies=PROXIES,
                timeout=self.timeout,
                stream=True,
                allow_redirects=False,
            )
        except RequestException as error:
            raise ConnectionError("Trino statement transport failed") from error

    def cancel(self, uri: str | None) -> None:
        if uri is not None:
            # A cancellation failure must not replace a query diagnostic or the
            # already observed extra row. Closing does not certify remote cancellation.
            with suppress(ConnectionError), self.send("DELETE", uri):
                pass


def _is_columns(value: object) -> TypeGuard[list[dict[str, object]]]:
    return isinstance(value, list) and all(
        isinstance(column, dict) and all(isinstance(key, str) for key in column) for column in value
    )


_STATUS_FIELDS = {"id", "columns", "error"}


@dataclass
class _Statement:
    transport: _Transport
    limit: int
    rows: list[list[object]] = field(default_factory=list)
    columns: list[dict[str, object]] | None = None
    query_id: str | None = None
    cancel_uri: str | None = None

    def _data(self, stream: _JsonStream, *, can_stop: bool) -> bool:
        if stream.peek() == ord("n") and stream.read() is None:
            return False
        stream.expect("[")
        if stream.accept("]"):
            return False
        while True:
            if len(self.rows) == self.limit:
                stream.skip()
            else:
                row = stream.read()
                if not isinstance(row, list):
                    raise ValueError("Invalid row in Trino statement response")
                self.rows.append(row)
                if len(self.rows) == self.limit and can_stop:
                    return True
            if not stream.accept(","):
                stream.expect("]")
                break
        return False

    def _status(self, field: str, value: object) -> None:
        if field == "id":
            if not isinstance(value, str) or self.query_id not in (None, value):
                raise ValueError("Trino statement response changed query identity")
            self.query_id = value
        elif field == "columns" and value is not None:
            if not _is_columns(value):
                raise ValueError("Invalid columns in Trino statement response")
            if self.columns is not None and value != self.columns:
                raise ValueError("Trino statement response changed result columns")
            self.columns = value
        elif field == "error" and value is not None:
            from trino.exceptions import (  # noqa: PLC0415 - Optional Trino driver.
                TrinoExternalError,
                TrinoQueryError,
                TrinoUserError,
            )

            if not isinstance(value, dict):
                raise ValueError("Invalid error in Trino statement response")
            kind = value.get("errorType")
            query_errors = {"USER_ERROR": TrinoUserError, "EXTERNAL": TrinoExternalError}
            error_class = (
                query_errors.get(kind, TrinoQueryError)
                if isinstance(kind, str)
                else TrinoQueryError
            )
            raise error_class(value, self.query_id)

    def page(self, response: Response) -> None:
        if response.status_code != 200:
            self.transport.raise_response_error(response)
        stream = _JsonStream(response.iter_content(chunk_size=_CHUNK_SIZE))
        next_uri: str | None = None
        stream.expect("{")
        if stream.accept("}"):
            raise ValueError("Empty Trino statement response")
        while True:
            field = stream.read()
            stream.expect(":")
            if field == "data":
                if self._data(stream, can_stop=next_uri is not None and self.columns is not None):
                    return
            elif field == "nextUri":
                next_uri = self.transport.validate_continuation(stream.read())
                if next_uri is not None:
                    self.cancel_uri = next_uri
            elif isinstance(field, str) and field in _STATUS_FIELDS:
                self._status(field, stream.read())
            else:
                stream.skip()
            if next_uri is not None and self.columns is not None and len(self.rows) == self.limit:
                return
            if not stream.accept(","):
                stream.expect("}")
                break
        self.cancel_uri = next_uri

    def run(self, statement: bytes, mark_submitted: Callable[[], None]) -> None:
        from requests.exceptions import RequestException  # noqa: PLC0415 - Optional Trino transport.

        mark_submitted()
        try:
            with self.transport.send("POST", self.transport.statement_url, statement) as response:
                self.page(response)
            while self.cancel_uri is not None and len(self.rows) < self.limit:
                with self.transport.send("GET", self.cancel_uri) as response:
                    self.page(response)
        except RequestException as error:
            raise ConnectionError("Trino statement response was interrupted") from error
        finally:
            self.transport.cancel(self.cancel_uri)


def read_bounded_raw_sql(
    backend: BaseBackend,
    statement: str,
    *,
    max_rows: int,
    include_types: bool,
    mark_submitted: Callable[[], None],
) -> CursorFrame:
    from ibis.backends.trino import Backend  # noqa: PLC0415 - Optional Trino backend.
    from trino import client as trino_client  # noqa: PLC0415 - Optional Trino driver.
    from trino.dbapi import ColumnDescription, Connection  # noqa: PLC0415 - Optional Trino driver.

    mapper_module: object = trino_client
    if not isinstance(mapper_module, _NativeMapperModule):
        raise bounded_raw_sql_unsupported("trino")
    if not isinstance(backend, Backend) or not isinstance(backend.con, Connection):
        raise bounded_raw_sql_unsupported("trino")
    connection = backend.con
    sql = encode_bounded_statement(statement, "utf-8")
    query = _Statement(_Transport.from_connection(connection), max_rows + 1)
    query.run(sql, mark_submitted)
    if query.columns is None:
        if query.rows:
            raise ValueError("Trino returned rows without result columns")
        return CursorFrame(columns=(), types={}, rows=())
    description = [ColumnDescription.from_column(column) for column in query.columns]
    names = tuple(str(column[0]) for column in description)
    validate_bounded_columns(names)
    types = {str(column[0]): str(column[1]) for column in description} if include_types else {}
    mapper = mapper_module.RowMapperFactory().create(
        query.columns, connection.legacy_primitive_types
    )
    rows = tuple(dict(zip(names, row, strict=True)) for row in mapper.map(query.rows)[:max_rows])
    return CursorFrame(columns=names, types=types, rows=rows, truncated=len(query.rows) > max_rows)
