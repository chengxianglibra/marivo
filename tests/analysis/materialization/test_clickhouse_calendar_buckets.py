"""ClickHouse calendar key compatibility through public source observation."""

from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import ibis
import ibis.expr.types as ir
import pytest
import sqlglot
from sqlglot import expressions as sge

import marivo.analysis as mv
import marivo.semantic as ms
from marivo._definition.grouping import grouping_binding
from marivo._definition.types import IntervalCoordinate
from marivo.analysis.materialization.attribute_source_preparation import _bind_attribute_calendar
from marivo.analysis.model.time_facts import FrameCalendarAxisSchema
from marivo.datasource.ir import TableSourceIR
from marivo.datasource.runtime_spi import localize, lower_native_temporal, render
from marivo.semantic.reader import SemanticProject
from tests.analysis.numeric.test_remote_numeric_query import _datasource_model
from tests.datasource.environment import clickhouse_analysis
from tests.datasource.source_cases import SourceData, source_case, source_params
from tests.shared_fixtures import catalog_value, frozen_coordinates
from tests.support.source_trace import capture_source


@pytest.mark.parametrize("calendar", (False, True))
def test_attribute_calendar_keeps_exact_key_types(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calendar: bool
) -> None:
    monkeypatch.chdir(tmp_path)
    session = mv.session.get_or_create("attribute-calendar-sql", timezone="UTC")
    grid = session.time_scope(start="2026-01-01", end="2026-01-04").by(mv.grain("day"))
    coordinate = grouping_binding(grid)
    selection = (
        coordinate
        if calendar
        else IntervalCoordinate("interval", coordinate.cells[0][2], coordinate.cells[-1][3], "UTC")
    )
    table = ibis.table({"event_time": "timestamp('UTC')"}, name="events")
    bound = _bind_attribute_calendar(
        table, {"time": "event_time"}, "time", selection, None, "key.0", "bucket"
    )
    value = bound.bucket
    if calendar:
        assert value.type() == ibis.dtype("timestamp('UTC', 6)")
    else:
        assert value.type().is_int64() and value.type().nullable


@pytest.mark.parametrize("backend,profile", source_params([("clickhouse", "mergetree")]))
@pytest.mark.parametrize("physical_type", ("Date", "DateTime('UTC')", "DateTime64(6, 'UTC')"))
@pytest.mark.parametrize("nullable", (False, True))
def test_observe_calendar_preserves_bucket_types_boundaries_and_windows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    semantic_project_factory: Callable[[dict[str, str]], SemanticProject],
    backend: str,
    profile: str,
    physical_type: str,
    nullable: bool,
) -> None:
    points: list[date | datetime | None] = [
        datetime(2025, 12, 31, tzinfo=timezone.utc),
        datetime(2026, 1, 1, tzinfo=timezone.utc),
        datetime(
            2026,
            1,
            1,
            23,
            59,
            59,
            999999 if physical_type.startswith("DateTime64") else 0,
            tzinfo=timezone.utc,
        ),
        datetime(2026, 1, 3, tzinfo=timezone.utc),
        datetime(2026, 1, 4, tzinfo=timezone.utc),
    ]
    if physical_type == "Date":
        points = [point.date() if isinstance(point, datetime) else point for point in points]
    if nullable:
        points.append(None)
    amounts = (100, 10, 5, 30, 1000, 10000)
    rows: list[dict[str, object]] = [
        {"id": index, "amount": amounts[index], "event_time": point, "category": "A"}
        for index, point in enumerate(points)
    ]
    column_type = f"Nullable({physical_type})" if nullable else physical_type
    data = SourceData(
        "id BIGINT, amount BIGINT, event_time TIMESTAMP",
        "",
        f"id Int64, amount Int64, event_time {column_type}, category String",
        rows,
    )
    monkeypatch.chdir(tmp_path)
    with source_case(backend, profile, tmp_path, monkeypatch, data) as case:
        assert isinstance(case.source, TableSourceIR)
        semantic_project_factory(
            {
                "datasources/warehouse.py": _datasource_model(backend, case, monkeypatch),
                "sales/_domain.py": "import marivo.semantic as ms\nms.domain(name='sales', owner='Data', default=True)\n",
                "sales/events.py": "import marivo.datasource as md\nimport marivo.semantic as ms\n"
                + f"events = ms.entity(name='events', datasource=ms.ref.datasource('warehouse'), source=md.table({case.source.table!r}, database={case.source.database!r}), primary_key=['id'])\n"
                + "event_time = ms.time_dimension_column(name='event_time', entity=events, column='event_time')\n"
                + "amount = ms.measure_column(name='amount', entity=events, column='amount', additivity=ms.additive_all())\n"
                + "category = ms.dimension_column(name='category', entity=events, column='category')\n",
            }
        )
        session = mv.session.get_or_create("calendar-compatibility", timezone="UTC")
        amount = catalog_value(session.catalog, "sales.events.amount", kind="measure")
        event_time = catalog_value(
            session.catalog, "sales.events.event_time", kind="time_dimension"
        )
        category = catalog_value(session.catalog, "sales.events.category", kind="dimension")
        assert isinstance(amount, (ms.RowExpression, ms.MetricExpression))
        assert isinstance(event_time, (ms.RowExpression, ms.MetricExpression))
        metric = amount.sum(time=event_time)
        scope = session.time_scope(start="2026-01-01", end="2026-01-04")
        trace = capture_source(monkeypatch)
        frame = session.observe({"total": metric}, by=(scope.by(mv.grain("day")),)).compute()
        result = frame.to_pandas(time_details=True)
        assert result["calendar:day.label"].tolist() == ["2026-01-01", "2026-01-03"]
        assert result["total"].tolist() == [15, 30]
        axis = frame.schema.axes[0]
        assert isinstance(axis, FrameCalendarAxisSchema) and axis.timezone == "UTC"
        directory = frozen_coordinates(frame)[0].rows
        assert len(directory["key.0"]) == 3

        # Inspect actual submissions, preserving the regression's native boundary
        # and nullable-type coverage without requiring the retired CASE encoding.
        assert trace.native_sql
        assert all(len(sql.encode()) < 65536 for sql in trace.native_sql)
        assert all(
            len(case.args["ifs"]) <= 1
            for sql in trace.native_sql
            for case in sqlglot.parse_one(sql, read="clickhouse").find_all(sge.Case)
        )
        assert str(directory["key.0"].dtype) == "timestamp[us, tz=UTC][pyarrow]"

        report = frame.attribute(by=(category,)).compute().to_pandas(time_details=True)
        assert report["calendar:day.label"].tolist() == ["2026-01-01", "2026-01-03"]
        assert report["contribution.total"].tolist() == [15, 30]
        assert report["total.total"].tolist() == [15, 30]

        filtered = session.observe({"total": metric}, where=scope).compute()
        assert filtered.to_pandas(time_details=True)["total"].tolist() == [45]
        report = filtered.attribute(by=(category,)).compute().to_pandas(time_details=True)
        assert report["contribution.total"].tolist() == [45]
        assert report["total.total"].tolist() == [45]
        window = (
            session.observe(
                {"total": metric.window(mv.trailing_duration(duration=timedelta(days=2)))},
                by=(scope.by(mv.grain("day")),),
            )
            .compute()
            .to_pandas(time_details=True)
        )
        assert window["calendar:day.label"].tolist() == ["2026-01-01", "2026-01-02", "2026-01-03"]
        assert window["total"].tolist() == [115, 15, 30]

        # Nonempty time selections must not introduce Bool constant operands:
        # old ClickHouse builds can reject the resulting mixed Bool/UInt8 data.
        time_predicates: list[sge.Expression] = []
        for sql in trace.native_sql:
            ast = sqlglot.parse_one(sql, read="clickhouse")
            time_predicates.extend(
                where.this
                for where in ast.find_all(sge.Where)
                if any(column.name == "event_time" for column in where.find_all(sge.Column))
            )
            time_predicates.extend(
                alias.this
                for alias in ast.find_all(sge.Alias)
                if alias.alias.startswith(("__time_selected", "__time_period"))
            )
        assert time_predicates
        for predicate in time_predicates:
            for combination in predicate.find_all(sge.And, sge.Or):
                assert not isinstance(combination.left.unnest(), sge.Boolean)
                assert not isinstance(combination.right.unnest(), sge.Boolean)


@pytest.mark.parametrize("backend,profile", source_params([("clickhouse", "mergetree")]))
def test_clickhouse_utc_carrier_keeps_exact_microseconds_and_day_buckets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: str, profile: str
) -> None:
    points = tuple(
        datetime(year, 2, 23, 12, 2, 1, 123456, tzinfo=timezone.utc)
        for year in (1900, 1960, 1970, 2106, 2200, 2299)
    )
    data = SourceData(
        "",
        "",
        "id Int64, event_time Nullable(DateTime64(6, 'UTC'))",
        [],
    )
    with source_case(backend, profile, tmp_path, monkeypatch, data) as case:
        assert isinstance(case.source, TableSourceIR)
        values = ", ".join(
            f"({index}, toDateTime64('{point.strftime('%Y-%m-%d %H:%M:%S.%f')}', 6, 'UTC'))"
            for index, point in enumerate(points)
        )
        with clickhouse_analysis.connection(admin=True) as admin:
            admin.command(
                f"INSERT INTO qualification.{case.source.table} VALUES "
                f"{values}, ({len(points)}, NULL)"
            )
        physical = case.session.bind(case.source, source_identity="exact-utc").relation
        clock = physical.event_time
        wall = render("UTC", clock)

        def epoch_signature(value: datetime) -> int:
            raise NotImplementedError("ClickHouse microsecond epoch ticks")

        epoch_ticks: Callable[[ir.TimestampValue], ir.IntegerValue] = ibis.udf.scalar.builtin(
            epoch_signature,
            name="toUnixTimestamp64Micro",
            signature=(("timestamp('UTC', 6)",), "int64"),
        )
        expression = physical.select(
            "id",
            wall=epoch_ticks(wall),
            instant=epoch_ticks(localize("UTC", clock)),
            day=epoch_ticks(wall.truncate("day")),
        ).order_by("id")
        lowered = lower_native_temporal(expression, "clickhouse")
        assert isinstance(lowered, ir.Table)
        rows = case.session.collect_bounded(
            lowered, purpose="test.exact_utc_clock", max_rows=len(points) + 1
        )
        for field in ("wall", "instant", "day"):
            assert rows[field].isna().tolist() == [False] * len(points) + [True]
        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        unit = timedelta(microseconds=1)
        expected = [(point - epoch) // unit for point in points]
        assert rows["wall"].iloc[:-1].tolist() == expected
        assert rows["instant"].iloc[:-1].tolist() == expected
        assert rows["day"].iloc[:-1].tolist() == [
            (point.replace(hour=0, minute=0, second=0, microsecond=0) - epoch) // unit
            for point in points
        ]
