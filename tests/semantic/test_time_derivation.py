"""Validate the declared derivation before it can affect source selection."""

from pathlib import Path

import ibis
import pytest

import marivo.semantic as ms
from marivo.semantic.constraints import ConstraintId
from tests.conftest import _SemanticProjectFactory

_ENTITIES = """\
import marivo.datasource as md
import marivo.semantic as ms

events = ms.entity(name="events", datasource=ms.ref.datasource("warehouse"), source=md.table("events"), primary_key=["id"])
other = ms.entity(name="other", datasource=ms.ref.datasource("warehouse"), source=md.table("other"), primary_key=["id"])
clock = ms.time_dimension_column(name="clock", entity=events, column="clock")
other_clock = ms.time_dimension_column(name="clock", entity=other, column="clock")
"""


@pytest.mark.parametrize(
    "source,parse,timezone,expected",
    [
        ("other_clock", 'ms.date(timezone="UTC")', "UTC", "on the same Entity"),
        (
            'ms.ref.time_dimension("sales.events.missing")',
            'ms.date(timezone="UTC")',
            "UTC",
            "registered timestamp",
        ),
        (
            'ms.ref.time_dimension("sales.events.day")',
            'ms.date(timezone="UTC")',
            "UTC",
            "separate source timestamp",
        ),
        ("day", 'ms.date(timezone="UTC")', "UTC", "separate source timestamp"),
        ("clock", 'ms.strptime("%d/%m/%Y", timezone="UTC")', "UTC", "ordered day/hour"),
        ("clock", "ms.date()", None, "a target timezone"),
    ],
)
def test_load_rejects_invalid_derivations(
    source: str,
    parse: str,
    timezone: str | None,
    expected: str,
    semantic_project_factory: _SemanticProjectFactory,
) -> None:
    target = "day"
    fields = _ENTITIES
    if source == "day":
        fields += 'day = ms.time_dimension_column(name="day", entity=events, column="day", derived_from=clock)\n'
        target = "chained"
    project = semantic_project_factory(
        {
            "datasources/warehouse.py": "import marivo.datasource as md\n"
            f'md.duckdb(name="warehouse", path=":memory:", wall_clock_timezone={timezone!r})\n',
            "sales/_domain.py": 'import marivo.semantic as ms\nms.domain(name="sales", owner="Test", default=True)\n',
            "sales/models.py": fields
            + f'ms.time_dimension_column(name={target!r}, entity=events, column="day", parse={parse}, derived_from={source})\n',
        },
        load=False,
    )
    loaded = project.load()
    assert loaded.status == "errored"
    (error,) = loaded.errors
    assert error.constraint_id == ConstraintId.TIME_DIMENSION_DERIVATION
    assert error.expected is not None and expected in error.expected


@pytest.mark.parametrize(
    "clock_dtype,day_dtype,parse,expected_status",
    [
        ("TIMESTAMP", "DATE", "ms.date()", "current"),
        ("DATE", "DATE", "ms.date()", "failed"),
        ("TIMESTAMP", "BIGINT", 'ms.strptime("%Y-%m-%d")', "failed"),
    ],
)
def test_validate_qualifies_source_and_target_schema_without_reading_rows(
    clock_dtype: str,
    day_dtype: str,
    parse: str,
    expected_status: str,
    semantic_project_factory: _SemanticProjectFactory,
    tmp_path: Path,
) -> None:
    database = tmp_path / "input.duckdb"
    backend = ibis.duckdb.connect(database)
    try:
        backend.raw_sql(f"CREATE TABLE events (id int, clock {clock_dtype}, day {day_dtype})")
    finally:
        backend.disconnect()
    project = semantic_project_factory(
        {
            "datasources/warehouse.py": "import marivo.datasource as md\n"
            f'md.duckdb(name="warehouse", path={str(database)!r}, wall_clock_timezone="UTC")\n',
            "sales/_domain.py": 'import marivo.semantic as ms\nms.domain(name="sales", owner="Test", default=True)\n',
            "sales/models.py": _ENTITIES
            + f'day = ms.time_dimension_column(name="day", entity=events, column="day", parse={parse}, derived_from=clock)\n',
        }
    )
    catalog = project.catalog()
    day = catalog.get("time_dimension:sales.events.day")
    assert isinstance(day, ms.TimeDimension)
    assert dict(day.definition.facts)["derived_from"] == "time_dimension:sales.events.clock"
    report = catalog.validate([day])
    assert report.status == expected_status
    assert all(not check.user_data_queried for check in report.checks)
