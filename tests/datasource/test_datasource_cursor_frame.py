from __future__ import annotations

import pytest

from marivo.datasource.engines.base import decode_bounded_cursor_frame, decode_cursor_frame


class _DbApiCursor:
    description = (("id", "INTEGER"), ("name", "VARCHAR"))

    def fetchall(self) -> list[tuple[object, ...]]:
        return [(1, "a"), (2, "b"), (3, "c")]


class _UnbufferedCursor:
    description = _DbApiCursor.description

    def __init__(self, count: int) -> None:
        self.fetchmany_calls: list[int] = []
        self.remaining = count

    def fetchmany(self, size: int) -> list[tuple[object, ...]]:
        self.fetchmany_calls.append(size)
        count = min(size, self.remaining)
        self.remaining -= count
        return [(index, "value") for index in range(count)]


class _ClickHouseCursor:
    column_names = ("id", "name")
    result_rows = ((1, "a"), (2, "b"), (3, "c"))


class _UnknownCursor:
    pass


def test_decode_cursor_frame_dbapi_fetchall_with_types() -> None:
    frame = decode_cursor_frame(_DbApiCursor(), include_types=True)
    assert frame.columns == ("id", "name")
    assert frame.rows == ({"id": 1, "name": "a"}, {"id": 2, "name": "b"}, {"id": 3, "name": "c"})
    assert frame.types == {"id": "INTEGER", "name": "VARCHAR"}


@pytest.mark.parametrize("count", [0, 2, 3, 100])
def test_decode_bounded_cursor_frame_uses_one_extra_row(count: int) -> None:
    cursor = _UnbufferedCursor(count)
    frame = decode_bounded_cursor_frame(cursor, include_types=False, max_rows=2)
    assert cursor.fetchmany_calls == [3]
    assert cursor.remaining == max(0, count - 3)
    assert frame.rows == tuple({"id": index, "name": "value"} for index in range(min(2, count)))
    assert frame.truncated is (count > 2)
    assert frame.types == {}


def test_decode_cursor_frame_clickhouse_protocol() -> None:
    frame = decode_cursor_frame(_ClickHouseCursor(), include_types=True)
    assert frame.columns == ("id", "name")
    assert frame.rows == ({"id": 1, "name": "a"}, {"id": 2, "name": "b"}, {"id": 3, "name": "c"})
    assert frame.types == {}


def test_decode_cursor_frame_unknown_protocol_returns_empty_frame() -> None:
    frame = decode_cursor_frame(_UnknownCursor(), include_types=True)
    assert frame.columns == ()
    assert frame.rows == ()
    assert frame.types == {}
