"""Bounded raw SQL keeps the Trino statement protocol lazy at row granularity."""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from requests import PreparedRequest, Response, Session
from requests.exceptions import ReadTimeout, RequestException
from typing_extensions import override

import marivo.datasource as md
import marivo.semantic as ms
from marivo.datasource.errors import DatasourceRawSqlError
from marivo.datasource.inspection.raw_sql import RawSqlResult
from tests.support.execution_logs import execution_records

_URL = "http://trino.fixture:80"
_NEXT = _URL + "/v1/statement/executing/query/token/1"
_LAST = _URL + "/v1/statement/executing/query/token/2"
_SQL = "  SELECT '上海';\n-- keep these bytes"
_COLUMN = {"name": "n", "type": "bigint", "typeSignature": {"rawType": "bigint", "arguments": []}}


class _Page(Response):
    def __init__(self, chunks: Iterable[bytes], *, status: int = 200) -> None:
        super().__init__()
        self.status_code = status
        self.chunks = chunks
        self.closed = False
        self._content = b""

    @override
    def iter_content(
        self, chunk_size: int | None = 1, decode_unicode: bool = False
    ) -> Iterator[bytes]:
        yield from self.chunks

    @override
    def close(self) -> None:
        self.closed = True


def _page(result: dict[str, object]) -> _Page:
    data = json.dumps(result, ensure_ascii=False).encode()
    return _Page(data[index : index + 1] for index in range(len(data)))


@dataclass
class _Wire:
    requests: list[PreparedRequest]
    responses: list[_Page]


def _wire(monkeypatch: pytest.MonkeyPatch, *responses: _Page | RequestException) -> _Wire:
    seen: list[PreparedRequest] = []
    scheduled = iter(responses)

    def send(session: Session, request: PreparedRequest, **kwargs: object) -> Response:
        seen.append(request)
        assert kwargs["stream"] is True
        assert kwargs["allow_redirects"] is False
        response = next(scheduled)
        if isinstance(response, RequestException):
            raise response
        return response

    monkeypatch.setattr(Session, "send", send)
    return _Wire(seen, [response for response in responses if isinstance(response, _Page)])


def _register(root: Path, monkeypatch: pytest.MonkeyPatch, host: str, port: int) -> None:
    monkeypatch.setenv("MARIVO_TEST_BOUNDED_TRINO_USER", "analysis_reader")
    md.register(
        md.trino(
            name="warehouse",
            host=host,
            port=port,
            catalog="hive",
            schema="analysis",
            source="dispatcher",
            client_tags=("standby", "routing_group=fixture"),
            user=md.env("MARIVO_TEST_BOUNDED_TRINO_USER"),
        ),
        project_root=root,
    )


def _read(root: Path, sql: str = _SQL, max_rows: int = 2) -> RawSqlResult:
    return md.raw_sql(
        ms.ref.datasource("warehouse"),
        sql,
        reason="test bounded Trino reads",
        max_rows=max_rows,
        timeout_seconds=9,
        project_root=root,
    )


def test_trino_stops_reading_the_current_page_on_the_extra_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _register(tmp_path, monkeypatch, "trino.fixture", 80)

    def result_chunks() -> Iterator[bytes]:
        first = json.dumps({"id": "query", "nextUri": _NEXT, "columns": [_COLUMN]})[:-1]
        yield (first + ',"data":[[9223372036854775807],[2],[3]').encode()
        pytest.fail("A fourth row must not be read when the cancel URI is already known")

    wire = _wire(monkeypatch, _Page(result_chunks()), _Page((), status=204))
    result = _read(tmp_path)
    assert result.rows == ({"n": 9223372036854775807}, {"n": 2})
    assert result.types == {"n": "bigint"}
    assert result.truncated
    assert [request.method for request in wire.requests] == ["POST", "DELETE"]
    post, cancel = wire.requests
    assert post.url == _URL + "/v1/statement"
    assert post.body == _SQL.encode()
    assert post.headers["X-Trino-User"] == "analysis_reader"
    assert post.headers["X-Trino-Source"] == "dispatcher"
    assert post.headers["X-Trino-Catalog"] == "hive"
    assert post.headers["X-Trino-Schema"] == "analysis"
    assert post.headers["X-Trino-Client-Tags"] == "standby,routing_group=fixture"
    assert post.headers["X-Trino-Session"] == "query_max_run_time=9s"
    assert post.headers["X-Trino-Time-Zone"] == "UTC"
    assert "X-Trino-Query-Data-Encoding" not in post.headers
    assert cancel.url == _NEXT
    assert all(response.closed for response in wire.responses)
    events = [
        event
        for event in execution_records(tmp_path)
        if event.get("purpose") == "datasource.raw_sql"
    ]
    assert [event["event"] for event in events] == ["query.submitted", "query.completed"]
    assert events[-1]["consumed_rows"] == 3


def test_trino_finds_late_continuation_without_decoding_unneeded_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _register(tmp_path, monkeypatch, "trino.fixture", 80)
    wire = _wire(
        monkeypatch,
        _page(
            {
                # An array scanner cannot treat a bracket in a skipped string as the end.
                # The extra object would be an invalid row if actually decoded as one.
                "data": [[1], [2], [3], {"skipped": [['"\\] } 上海']]}],
                "columns": [_COLUMN],
                "nextUri": _NEXT,
            }
        ),
        _Page((), status=204),
    )
    result = _read(tmp_path)
    assert result.rows == ({"n": 1}, {"n": 2}) and result.truncated
    assert [(request.method, request.url) for request in wire.requests] == [
        ("POST", _URL + "/v1/statement"),
        ("DELETE", _NEXT),
    ]
    assert all(response.closed for response in wire.responses)


@pytest.mark.parametrize("rows", [[], [[8], [9]]], ids=["empty", "exact"])
def test_trino_waits_for_exhaustion_and_keeps_columns_when_no_extra_row_exists(
    rows: list[list[int]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _register(tmp_path, monkeypatch, "trino.fixture", 80)
    wire = _wire(
        monkeypatch,
        _page({"columns": [_COLUMN], "data": rows, "nextUri": _NEXT}),
        _page({"id": "query", "data": None}),
    )
    result = _read(tmp_path)
    assert not result.truncated
    assert result.columns == ("n",) and result.types == {"n": "bigint"}
    assert result.rows == tuple({"n": row[0]} for row in rows)
    assert [request.method for request in wire.requests] == ["POST", "GET"]
    assert all(response.closed for response in wire.responses)


def test_trino_counts_the_probe_across_pages_without_fetching_another_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _register(tmp_path, monkeypatch, "trino.fixture", 80)
    wire = _wire(
        monkeypatch,
        _page({"columns": [_COLUMN], "data": [[17], [18]], "nextUri": _NEXT}),
        _page({"nextUri": _LAST, "data": [[19], [20]]}),
        _Page((), status=204),
    )
    result = _read(tmp_path)
    assert result.rows == ({"n": 17}, {"n": 18}) and result.truncated
    assert [(request.method, request.url) for request in wire.requests] == [
        ("POST", _URL + "/v1/statement"),
        ("GET", _NEXT),
        ("DELETE", _LAST),
    ]
    assert all(response.closed for response in wire.responses)


def test_trino_does_not_send_authentication_to_another_statement_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _register(tmp_path, monkeypatch, "trino.fixture", 80)
    wire = _wire(monkeypatch, _page({"nextUri": "https://another.fixture/v1/statement/executing"}))
    with pytest.raises(DatasourceRawSqlError) as caught:
        _read(tmp_path)
    assert caught.value.effect_observed is not None and caught.value.effect_observed.query_executed
    assert len(wire.requests) == 1 and wire.requests[0].url == _URL + "/v1/statement"
    assert all(response.closed for response in wire.responses)


def test_trino_does_not_resubmit_after_a_transient_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _register(tmp_path, monkeypatch, "trino.fixture", 80)
    wire = _wire(monkeypatch, _Page((), status=502))
    with pytest.raises(DatasourceRawSqlError) as caught:
        _read(tmp_path)
    assert caught.value.effect_observed is not None and caught.value.effect_observed.query_executed
    assert [request.method for request in wire.requests] == ["POST"]
    assert all(response.closed for response in wire.responses)


@pytest.mark.parametrize(
    ("error_name", "error_code", "expected_code"),
    [("COLUMN_NOT_FOUND", 47, "invalid_sql"), ("PERMISSION_DENIED", 4, "permission_denied")],
)
def test_trino_errors_cancel_available_query_and_leave_no_partial_result(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error_name: str,
    error_code: int,
    expected_code: str,
) -> None:
    _register(tmp_path, monkeypatch, "trino.fixture", 80)
    wire = _wire(
        monkeypatch,
        _page({"nextUri": _NEXT, "columns": [_COLUMN], "data": [[1]]}),
        _page(
            {
                "id": "query",
                "error": {
                    "errorType": "USER_ERROR",
                    "errorName": error_name,
                    "errorCode": error_code,
                    "message": "Fixture query error",
                },
            }
        ),
        _Page((), status=204),
    )
    with pytest.raises(DatasourceRawSqlError) as caught:
        _read(tmp_path)
    assert caught.value.code == expected_code
    assert caught.value.effect_observed is not None and caught.value.effect_observed.query_executed
    assert [request.method for request in wire.requests] == ["POST", "GET", "DELETE"]
    assert all(response.closed for response in wire.responses)


def test_trino_read_timeout_cancels_available_query_without_resubmission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _register(tmp_path, monkeypatch, "trino.fixture", 80)
    wire = _wire(
        monkeypatch,
        _page({"nextUri": _NEXT, "columns": [_COLUMN], "data": [[1]]}),
        ReadTimeout("Fixture read timeout"),
        _Page((), status=204),
    )
    with pytest.raises(DatasourceRawSqlError) as caught:
        _read(tmp_path)
    assert caught.value.code == "timeout"
    assert caught.value.effect_observed is not None and caught.value.effect_observed.query_executed
    assert [request.method for request in wire.requests] == ["POST", "GET", "DELETE"]
    assert all(response.closed for response in wire.responses)


@pytest.mark.runtime
@pytest.mark.skipif(
    os.environ.get("MARIVO_TRINO_ANALYSIS_TEST") != "1", reason="opt-in Trino service"
)
def test_trino_bounded_raw_sql_preserves_native_values_and_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _register(tmp_path, monkeypatch, "127.0.0.1", 18080)
    native_send = Session.send
    traffic: list[tuple[str | None, int]] = []

    def record(session: Session, request: PreparedRequest, **kwargs: object) -> Response:
        result = native_send(session, request, **kwargs)
        traffic.append((request.method, result.status_code))
        return result

    monkeypatch.setattr(Session, "send", record)
    sql = (
        "SELECT n, current_timezone() AS tz, CAST(n AS DECIMAL(24, 3)) AS amount "
        "FROM UNNEST(ARRAY[BIGINT '9223372036854775805', BIGINT '9223372036854775806', "
        "BIGINT '9223372036854775807']) AS t(n) ORDER BY n"
    )
    result = _read(tmp_path, sql)
    assert result.sql == sql and result.truncated
    assert [(row["n"], row["tz"], str(row["amount"])) for row in result.rows] == [
        (9223372036854775805, "UTC", "9223372036854775805.000"),
        (9223372036854775806, "UTC", "9223372036854775806.000"),
    ]
    assert traffic[0] == ("POST", 200)
    assert ("GET", 200) in traffic
    assert traffic[-1] == ("DELETE", 204)
    assert sum(method == "POST" for method, _ in traffic) == 1
    for count in (0, 2):
        exact = _read(tmp_path, sql + f" LIMIT {count}")
        assert not exact.truncated and exact.columns == result.columns
        assert exact.rows == result.rows[:count]
    completed = [
        event["consumed_rows"]
        for event in execution_records(tmp_path)
        if event.get("purpose") == "datasource.raw_sql" and event["event"] == "query.completed"
    ]
    assert completed == [3, 0, 2]
