"""Metadata-only topology and decoded-carrier qualification."""

from unittest.mock import Mock

import ibis
import ibis.expr.operations as ops
import pytest
import sqlglot as sg
import sqlglot.expressions as sge
from ibis.backends import BaseBackend
from ibis.backends.clickhouse import Backend

from marivo.datasource.engines import clickhouse as ch
from marivo.datasource.engines._aggregate_compilers import (
    compile_distributed_query,
    configure_aggregate_compiler,
)
from marivo.datasource.ir import TableSourceIR
from tests.datasource.aggregate_fixtures import compiler_backend
from tests.datasource.source_cases import datasource


@pytest.mark.parametrize(
    "engine,expected",
    [
        ("MergeTree", None),
        ("ReplacingMergeTree", None),
        ("Distributed", None),
        ("View", "engine=View"),
        ("", "metadata is unavailable"),
    ],
)
def test_clickhouse_join_topology(
    monkeypatch: pytest.MonkeyPatch, engine: str, expected: str | None
) -> None:
    rows = Mock(return_value=({"engine": engine},))
    monkeypatch.setattr(ch, "_clickhouse_rows", rows)
    catalog = ch._source_table_catalog(Mock(spec=BaseBackend), datasource("clickhouse", {}))
    issue = catalog.join_issue(TableSourceIR("events", "db"))
    if expected is None:
        assert issue is None
    else:
        assert issue is not None and expected in issue
    assert rows.call_count == 1


def test_enum_equality_admission_does_not_qualify_native_string_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        ch,
        "_clickhouse_rows",
        Mock(
            return_value=tuple(
                {"name": name, "type": dtype}
                for name, dtype in (
                    ("plain", "String"),
                    ("low", "LowCardinality(String)"),
                    ("enum8", "Enum8('z' = 1, 'a' = 2)"),
                    ("enum16", "Nullable(Enum16('z' = 1, 'a' = 2))"),
                    ("fixed", "FixedString(4)"),
                )
            )
        ),
    )
    catalog = ch._source_table_catalog(Mock(spec=BaseBackend), datasource("clickhouse", {}))
    source = TableSourceIR("events", "db")
    assert catalog.decoded_strings(source) == {"plain", "low"}
    assert catalog.decoded_strings(source, enums=True) == {
        "plain",
        "low",
        "enum8",
        "enum16",
    }


def test_distributed_compiler_broadcasts_subqueries_without_mutating_local_compiler() -> None:

    backend = Backend()
    configure_aggregate_compiler(backend)
    left = ibis.table({"id": "int64"}, name="left")
    right = ibis.table({"id": "int64"}, name="right")
    query = left.join(right, left.id == right.id).filter(left.id.isin(right.id))
    sql = compile_distributed_query(query, {})
    assert "GLOBAL INNER JOIN" in sql and "GLOBAL IN" in sql


@pytest.mark.parametrize("predicate", (True, False))
@pytest.mark.parametrize("distributed", (False, True))
def test_constant_join_conditions_preserve_join_keys_without_changing_boolean_values(
    predicate: bool, distributed: bool
) -> None:

    left = ibis.table({"left.key": "int64"}, name="left").mutate(flag=ibis.literal(predicate))
    right = ibis.table({"right key": "int64"}, name="right")
    query = left.left_join(right, predicate)
    sql = (
        compile_distributed_query(query, {})
        if distributed
        else compiler_backend("clickhouse").compile(query, limit=None)
    )
    ast = sg.parse_one(sql, read="clickhouse")
    join = ast.find(sge.Join)
    assert join is not None
    condition = join.args["on"]
    if predicate:
        assert isinstance(condition, sge.EQ)
        columns = tuple(condition.find_all(sge.Column))
        assert {column.name for column in columns} == {"left.key", "right key"}
        assert all(column.this.args.get("quoted") for column in columns)
    else:
        assert isinstance(condition, sge.Literal) and condition.this == "0"
    # Only JOIN's constant condition changes carrier; projected facts stay Boolean.
    assert any(value.this is predicate for value in ast.find_all(sge.Boolean))


def test_invisible_table_metadata_does_not_qualify(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ch, "_clickhouse_rows", Mock(side_effect=PermissionError("system.tables denied"))
    )
    catalog = ch._source_table_catalog(Mock(spec=BaseBackend), datasource("clickhouse", {}))
    with pytest.raises(PermissionError):
        catalog.join_issue(TableSourceIR("events", "db"))


def test_catalog_joins_reuse_stored_columns_and_keep_databases_separate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = Backend()
    rows = Mock(
        side_effect=(
            ({"engine": "MergeTree", "name": "region", "type": "String", "default_kind": ""},),
            (
                {
                    "engine": "MergeTree",
                    "name": "region",
                    "type": "String",
                    "default_kind": "MATERIALIZED",
                },
            ),
        )
    )
    monkeypatch.setattr(ch, "_clickhouse_rows", rows)
    catalog = ch._source_table_catalog(backend, datasource("clickhouse", {}))

    def relation(database: str) -> ops.DatabaseTable:
        return ops.DatabaseTable(
            "events", ibis.schema({"region": "string"}), backend, ops.Namespace(database=database)
        )

    source = TableSourceIR("events", database="facts", columns=(("market", "region"),))
    assert catalog.stored_projection(relation("facts"))
    assert catalog.join_issue(source) is None
    assert catalog.engine(source) == "MergeTree"
    assert catalog.decoded_strings(source) == {"region"}
    qualified = TableSourceIR("events", database=("facts",))
    assert catalog.engine(qualified) == "MergeTree"
    assert catalog.decoded_strings(qualified) == {"region"}
    assert (
        ch.clickhouse_database(qualified, datasource("clickhouse", {"database": "other"}))
        == "facts"
    )
    assert not catalog.stored_projection(relation("computed"))
    assert rows.call_count == 2
    assert [call.kwargs["values"] for call in rows.call_args_list] == [
        {"database": "facts", "table": "events"},
        {"database": "computed", "table": "events"},
    ]
