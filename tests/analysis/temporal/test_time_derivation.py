"""Preserve exact observations when a declared day or hour bounds the source scan."""

from collections.abc import Callable
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
import sqlglot
from sqlglot import expressions as sge

import marivo.analysis as mv
import marivo.semantic as ms
from marivo.semantic.reader import SemanticProject
from tests.analysis.temporal.test_wall_consumer_runtime import _model
from tests.datasource.environment import clickhouse_analysis as ch
from tests.datasource.source_cases import SourceData, source_case, source_params
from tests.support.source_trace import SourceTrace

_CLOCK = "event_ts=ms.time_dimension_column(name='event_ts',entity=events,column='event_ts')\n"


def _model_fields(derived: bool, *, zone: str = "Asia/Shanghai") -> str:
    link = ",derived_from=event_ts" if derived else ""
    return (
        _CLOCK
        + "row_id=ms.dimension_column(name='id',entity=events,column='id')\n"
        + "day=ms.time_dimension_column(name='day',entity=events,column='log_date',"
        + f"parse=ms.strptime('%Y%m%d',timezone={zone!r}){link})\n"
        + f"@ms.time_dimension(entity=events,parse=ms.hour_prefix(day){link})\n"
        + "def split_hour(rows):\n    return rows.hour_of_day\n"
        + "hour=ms.time_dimension_column(name='hour',entity=events,column='log_hour',"
        + f"parse=ms.strptime('%Y%m%d%H',timezone={zone!r}){link})\n"
    )


def _event_data(
    backend: str, rows: list[tuple[int, str | None, str | None, int | None, int | None, int]]
) -> SourceData:
    clock_type = (
        "DATETIME(6)"
        if backend == "mysql"
        else "TIMESTAMP(6)"
        if backend == "trino"
        else "TIMESTAMP"
    )
    names = ("id", "event_ts", "log_date", "log_hour", "hour_of_day", "amount")
    values = []
    clickhouse_rows: list[dict[str, object]] = []
    for id_, clock, day, hour, split, amount in rows:
        cells = [
            "NULL" if value is None else repr(value)
            for value in (id_, clock, day, hour, split, amount)
        ]
        if backend == "trino" and clock is not None:
            cells[1] = f"TIMESTAMP {cells[1]}"
        values.append("(" + ",".join(cells) + ")")
        instant = datetime.fromisoformat(clock).replace(tzinfo=timezone.utc) if clock else None
        clickhouse_rows.append(
            dict(zip(names, (id_, instant, day, hour, split, amount), strict=True))
        )
    return SourceData(
        f"id BIGINT, event_ts {clock_type}, log_date VARCHAR(8), log_hour BIGINT, hour_of_day INT, amount BIGINT",
        ",".join(values),
        "id Int64, event_ts Nullable(DateTime64(6,'UTC')), log_date Nullable(String), "
        "log_hour Nullable(Int64), hour_of_day Nullable(Int32), amount Int64",
        clickhouse_rows,
    )


def _where_columns(statements: list[str], dialect: str) -> set[str]:
    return {
        column.name
        for statement in statements
        for where in sqlglot.parse_one(statement, read=dialect).find_all(sge.Where)
        for column in where.find_all(sge.Column)
    }


@pytest.mark.parametrize(
    "backend,profile",
    source_params(
        [
            ("duckdb", "table"),
            ("postgres", "table"),
            ("mysql", "innodb-table"),
            ("mysql", "mariadb"),
            ("trino", "iceberg"),
            ("clickhouse", "mergetree"),
        ]
    ),
)
def test_derived_time_preserves_values_and_business_period(
    backend: str,
    profile: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    semantic_project_factory: Callable[[dict[str, str]], SemanticProject],
    source_trace: SourceTrace,
) -> None:
    data = _event_data(
        backend,
        [
            (1, "2026-11-18 14:30:00", "20261118", 2026111822, 22, 1),
            (2, "2026-11-18 15:29:59.999999", "20261118", 2026111823, 23, 2),
            (3, "2026-11-18 15:30:00", "20261118", 2026111823, 23, 4),
            (4, "2026-11-18 16:00:00", "20261119", 2026111900, 0, 8),
            (5, "2026-11-18 16:25:00", "20261119", 2026111900, 0, 16),
            (6, "2026-11-18 16:30:00", "20261119", 2026111900, 0, 32),
            (7, None, None, None, None, 64),
            (8, "2026-11-18 15:55:00", None, None, 23, 128),
            (9, "2026-11-18 15:59:59.999999", "20261118", None, None, 256),
            (10, "2026-11-19 16:00:00", "20261120", 2026112000, 0, 512),
        ],
    )
    monkeypatch.chdir(tmp_path)
    with source_case(backend, profile, tmp_path, monkeypatch, data) as case:
        periods = []
        for derived in (False, True):
            _model(case, semantic_project_factory, _model_fields(derived), monkeypatch)
            session = mv.session.get_or_create(f"derived-{derived}", timezone="Asia/Shanghai")
            clock = session.catalog.get("time_dimension:sales.events.event_ts")
            amount = session.catalog.get("measure:sales.events.amount")
            assert isinstance(clock, ms.TimeDimension) and isinstance(amount, ms.Measure)
            scopes = []
            for end, day_cutoff, hour_cutoff, expected in (
                ("2026-11-18T16:30:00+00:00", "20261120", "2026111901", 412),
                ("2026-11-18T16:00:00+00:00", "20261119", "2026111900", 388),
            ):
                start = "2026-11-18T15:30:00+00:00"
                scope = session.time_scope(start=start, end=end)
                source_trace.native_sql.clear()
                frame = session.observe({"total": amount.sum(time=clock)}, where=scope).persist()
                assert frame.to_pandas().total.tolist() == [expected]
                assert len(frame.source_reads) == 1
                (read_scope,) = frame.source_reads[0].scopes
                period = read_scope.period
                assert period is not None
                assert (period.start, period.end, period.timezone) == (
                    datetime.fromisoformat(start),
                    datetime.fromisoformat(end),
                    "Asia/Shanghai",
                )
                scopes.append(frame.source_reads[0].scopes)
                guarded = {"log_date", "log_hour", "hour_of_day"} if derived else set()
                assert _where_columns(source_trace.native_sql, backend) == {"event_ts"} | guarded
                if derived:
                    sql = "\n".join(source_trace.native_sql)
                    assert f"'{day_cutoff}'" in sql and hour_cutoff in sql
            periods.append(scopes)
        assert periods[0] == periods[1]


@pytest.mark.parametrize(
    "mode,zone,guarded,expected",
    [
        ("range", "Asia/Shanghai", True, 2),
        ("not", "Asia/Shanghai", False, 5),
        ("or", "Asia/Shanghai", False, 7),
        ("range", "America/New_York", False, 2),
        ("expression", "Asia/Shanghai", False, 2),
    ],
)
def test_only_proven_explicit_time_ranges_use_derivatives(
    mode: str,
    zone: str,
    guarded: bool,
    expected: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    semantic_project_factory: Callable[[dict[str, str]], SemanticProject],
    source_trace: SourceTrace,
) -> None:
    # New York repeats 01:00 in both rows. Only the later instant is in the range.
    key = 2026110101 if zone == "America/New_York" else 2026110113
    data = _event_data(
        "duckdb",
        [
            (1, "2026-11-01 05:20:00", "20261101", key, 1, 5),
            (
                2,
                "2026-11-01 06:20:00",
                "20261101",
                key if zone == "America/New_York" else key + 1,
                1,
                2,
            ),
            (3, None, None, None, None, 7),
        ],
    )
    body = "rows.log_hour + 0" if mode == "expression" else "rows.log_hour"
    fields = (
        _CLOCK
        + "row_id=ms.dimension_column(name='id',entity=events,column='id')\n"
        + f"@ms.time_dimension(entity=events,parse=ms.strptime('%Y%m%d%H',timezone={zone!r}),derived_from=event_ts)\n"
        + f"def log_hour(rows):\n    return {body}\n"
    )
    monkeypatch.chdir(tmp_path)
    with source_case("duckdb", "table", tmp_path, monkeypatch, data) as case:
        _model(case, semantic_project_factory, fields, monkeypatch)
        session = mv.session.get_or_create("explicit", timezone="UTC")
        clock = session.catalog.get("time_dimension:sales.events.event_ts")
        amount = session.catalog.get("measure:sales.events.amount")
        row_id = session.catalog.get("dimension:sales.events.id")
        assert isinstance(clock, ms.TimeDimension) and isinstance(amount, ms.Measure)
        assert isinstance(row_id, ms.Dimension)
        period = session.time_scope(start="2026-11-01T05:30:00Z", end="2026-11-01T06:30:00Z")
        predicate = (clock >= period.start) & (clock < period.end)
        if mode == "not":
            predicate = ~predicate
        if mode == "or":
            predicate |= row_id == 1
        frame = session.observe({"total": amount.sum()}, where=predicate).compute()
        assert frame.to_pandas().total.tolist() == [expected]
        assert ("log_hour" in _where_columns(source_trace.native_sql, "duckdb")) == guarded


@pytest.mark.runtime
def test_clickhouse_timestamp_range_prunes_native_date_partitions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    semantic_project_factory: Callable[[dict[str, str]], SemanticProject],
    source_trace: SourceTrace,
) -> None:
    data = SourceData(
        columns="",
        values="",
        clickhouse_columns="id Int64, event_ts DateTime64(6,'UTC'), log_date Date, amount Int64",
        rows=[
            {
                "id": day,
                "event_ts": datetime(2026, 11, day, 12, tzinfo=timezone.utc),
                "log_date": date(2026, 11, day),
                "amount": day * 10,
            }
            for day in (17, 18, 19, 20)
        ],
        clickhouse_partition_by="log_date",
    )
    monkeypatch.chdir(tmp_path)
    with source_case("clickhouse", "mergetree", tmp_path, monkeypatch, data) as case:
        for derived, expected_parts in ((False, "4/4"), (True, "1/4")):
            link = ", derived_from=event_ts" if derived else ""
            fields = _CLOCK + (
                "day=ms.time_dimension_column(name='day',entity=events,column='log_date',"
                f"parse=ms.date(timezone='Asia/Shanghai'){link})\n"
            )
            _model(case, semantic_project_factory, fields, monkeypatch)
            session = mv.session.get_or_create(f"merge-tree-{derived}", timezone="Asia/Shanghai")
            clock = session.catalog.get("time_dimension:sales.events.event_ts")
            amount = session.catalog.get("measure:sales.events.amount")
            assert isinstance(clock, ms.TimeDimension) and isinstance(amount, ms.Measure)
            scope = session.time_scope(start="2026-11-19T00:00", end="2026-11-20T00:00")
            source_trace.native_sql.clear()
            frame = session.observe({"total": amount.sum(time=clock)}, where=scope).compute()
            assert frame.to_pandas().total.tolist() == [190]
            (sql,) = source_trace.native_sql
            with ch.connection() as client:
                rows = client.query(f"EXPLAIN indexes = 1 {sql}").result_rows
                plan = "\n".join(str(row[0]) for row in rows)
            print(f"derived_from={derived} ClickHouse {case.environment['version']}\n{plan}")
            assert f"Parts: {expected_parts}" in plan


@pytest.mark.runtime
def test_clickhouse_derived_date_keeps_last_representable_day(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    semantic_project_factory: Callable[[dict[str, str]], SemanticProject],
) -> None:
    last_day = date(2299, 12, 31)
    data = SourceData(
        columns="",
        values="",
        clickhouse_columns="id Int64, event_ts DateTime64(6,'UTC'), log_date Date32, amount Int64",
        rows=[
            {
                "id": hour,
                "event_ts": datetime(2299, 12, 31, hour, tzinfo=timezone.utc),
                "log_date": last_day,
                "amount": hour,
            }
            for hour in (11, 12)
        ],
    )
    monkeypatch.chdir(tmp_path)
    with source_case("clickhouse", "mergetree", tmp_path, monkeypatch, data) as case:
        for derived in (False, True):
            link = ",derived_from=event_ts" if derived else ""
            fields = _CLOCK + (
                "day=ms.time_dimension_column(name='day',entity=events,column='log_date',"
                f"parse=ms.date(timezone='UTC'){link})\n"
            )
            _model(case, semantic_project_factory, fields, monkeypatch)
            session = mv.session.get_or_create(f"last-day-{derived}", timezone="UTC")
            clock = session.catalog.get("time_dimension:sales.events.event_ts")
            amount = session.catalog.get("measure:sales.events.amount")
            assert isinstance(clock, ms.TimeDimension) and isinstance(amount, ms.Measure)
            scope = session.time_scope(start="2299-12-31T00:00Z", end="2299-12-31T12:00Z")
            result = session.observe({"total": amount.sum(time=clock)}, where=scope).compute()
            assert result.to_pandas().total.tolist() == [11], f"{derived=}"
