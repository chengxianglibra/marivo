"""ClickHouse bounded terminal queries preserve native values and stop after the probe."""

from __future__ import annotations

import os
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
from clickhouse_connect.driver.httpclient import HttpClient
from ibis.backends.clickhouse import Backend
from urllib3.response import HTTPResponse

import marivo.datasource as md
import marivo.semantic as ms
from marivo.datasource.engines import require_profile_for_backend_type
from marivo.datasource.engines.base import CursorFrame
from marivo.datasource.errors import DatasourceSourceCapabilityError
from tests.datasource.driver_audit import native_audit
from tests.datasource.environment.clickhouse_analysis import port as clickhouse_port
from tests.datasource.environment.credentials import password as fixture_password
from tests.support.execution_logs import execution_records


def _read(chunks: Iterator[bytes], *, include_types: bool = True) -> CursorFrame:
    response = Mock(spec=HTTPResponse, headers={"X-ClickHouse-Exception-Tag": "abcdefghijklmnop"})
    response.stream.return_value = chunks
    client = Mock(spec=HttpClient)
    client.raw_stream.return_value = response
    backend = Mock(spec=Backend, con=client)
    reader = require_profile_for_backend_type("clickhouse").read_bounded_raw_sql
    assert reader is not None
    try:
        return reader(
            backend,
            "SELECT n",
            max_rows=2,
            include_types=include_types,
            mark_submitted=lambda: None,
        )
    finally:
        response.close.assert_called_once()
        response.release_conn.assert_called_once()


def test_clickhouse_bounded_reader_stops_after_one_probe() -> None:
    def chunks() -> Iterator[bytes]:
        yield b"\x01\x01n\x06UInt64"
        for value in (8, 9, 10):
            yield value.to_bytes(8, "little")
        pytest.fail("The reader pulled another HTTP chunk after observing the extra row.")

    frame = _read(chunks())
    assert frame.columns == ("n",) and frame.types == {"n": "UInt64"}
    assert frame.rows == ({"n": 8}, {"n": 9}) and frame.truncated


def test_clickhouse_exception_prefix_cannot_become_a_probe_row() -> None:
    header_and_rows = b"\x01\x01n\x05UInt8\x08\x09"
    marker = b"\r\n__exception__\r\nabcdefghijklmnop\r\n"
    for split in range(1, len(marker)):
        with pytest.raises(RuntimeError, match="native error"):
            _read(iter([header_and_rows + marker[:split], marker[split:] + b"Code: 395."]))

    complete = _read(iter([header_and_rows[:-1] + b"\r"]), include_types=False)
    assert complete.rows == ({"n": 8}, {"n": 13}) and not complete.truncated
    assert complete.types == {}


def test_clickhouse_incomplete_probe_fails_the_read() -> None:
    with pytest.raises(EOFError, match="inside a field"):
        _read(iter([b"\x01\x01n\x06UInt16\x01\x00\x02\x00\x03"]))


def test_clickhouse_timestamp_range_preserves_precision_or_explains_the_cast() -> None:
    header = b"\x01\x01n\x0dDateTime64(7)"
    ticks = 103822560000000000  # 2299-01-01 UTC
    frame = _read(iter([header, ticks.to_bytes(8, "little")]))
    assert frame.rows == ({"n": pd.Timestamp("2299-01-01", tz="UTC")},)
    with pytest.raises(DatasourceSourceCapabilityError) as caught:
        _read(iter([header, (ticks + 1).to_bytes(8, "little")]))
    assert caught.value.repair is not None and "String" in caught.value.repair.action


@pytest.mark.runtime
@pytest.mark.skipif(
    os.environ.get("MARIVO_CLICKHOUSE_ANALYSIS_TEST") != "1",
    reason="ClickHouse fixture is not enabled",
)
def test_clickhouse_bounded_raw_sql_retains_empty_schema_and_exact_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MARIVO_TEST_CH_USER", "analysis_reader")
    monkeypatch.setenv("MARIVO_TEST_CH_PASSWORD", fixture_password())
    md.register(
        md.clickhouse(
            "warehouse",
            host="127.0.0.1",
            port=clickhouse_port(),
            database="qualification",
            user=md.env("MARIVO_TEST_CH_USER"),
            password=md.env("MARIVO_TEST_CH_PASSWORD"),
        ),
        project_root=tmp_path,
    )
    for count in (0, 2, 3):
        sql = (
            "/* original ClickHouse SQL */ SELECT number + toUInt64(18446744073709551613) AS id, "
            "CAST(NULL AS Nullable(Int32)) AS missing, CAST('123456789012345.6789' AS Decimal(20, 4)) AS amount, "
            "toFixedString('ab', 4) AS binary_value, "
            "toDateTime64('2020-01-02 03:00:00.123456789', 9, 'Asia/Shanghai') AS created "
            f"FROM (SELECT arrayJoin(range(toUInt64({count}))) AS number) "
            "ORDER BY number; -- original trailing comment"
        )
        with native_audit(monkeypatch, "clickhouse") as audit:
            result = md.raw_sql(
                ms.ref.datasource("warehouse"),
                sql,
                reason="verify bounded ClickHouse reads",
                project_root=tmp_path,
                max_rows=2,
            )
        assert [item.sql for item in audit.submissions if item.category == "raw_sql_terminal"] == [
            sql
        ]
        assert result.sql == sql
        assert result.truncated is (count == 3)
        assert result.columns == ("id", "missing", "amount", "binary_value", "created")
        assert result.types == {
            "id": "UInt64",
            "missing": "Nullable(Int32)",
            "amount": "Decimal(20, 4)",
            "binary_value": "FixedString(4)",
            "created": "DateTime64(9, 'Asia/Shanghai')",
        }
        assert result.rows == tuple(
            {
                "id": value,
                "missing": None,
                "amount": Decimal("123456789012345.6789"),
                "binary_value": b"ab\x00\x00",
                "created": pd.Timestamp("2020-01-01T19:00:00.123456789Z"),
            }
            for value in [18446744073709551613, 18446744073709551614][:count]
        )
    completed = [
        event["consumed_rows"]
        for event in execution_records(tmp_path)
        if event.get("purpose") == "datasource.raw_sql" and event["event"] == "query.completed"
    ]
    assert completed == [0, 2, 3]
