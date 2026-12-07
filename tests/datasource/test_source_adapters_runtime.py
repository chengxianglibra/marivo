"""Opt-in physical qualification for the governed basic source reader."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import ibis
import pandas as pd
import pyarrow as pa
import pymysql
import pymysql._auth
import pytest
from clickhouse_connect.driver.exceptions import DatabaseError
from psycopg import sql

from marivo.analysis.compiler.source_predicates import aggregate_returned_keys, same_returned_key
from marivo.datasource.engines._mysql_backend import MySQLBackend
from marivo.datasource.engines.base import MetadataInspectRequest, PartitionProbeRequest
from marivo.datasource.engines.clickhouse import (
    inspect_partition_values as inspect_clickhouse_partition_values,
)
from marivo.datasource.engines.mysql import native_query_timeout
from marivo.datasource.engines.statements import provider_statement_log
from marivo.datasource.engines.trino import (
    inspect_partition_values as inspect_trino_partition_values,
)
from marivo.datasource.ir import (
    AiContextIR,
    DatasourceIR,
    DatasourceSourceLocation,
    TableSourceIR,
)
from marivo.datasource.metadata_types import TableMetadata
from marivo.datasource.runtime.adapters import SourceSession, provider_for
from marivo.datasource.runtime.backends import build_backend_with_secrets
from marivo.datasource.runtime.read_types import PhysicalRequirement
from marivo.datasource.runtime.session_factory import open_source_session
from tests.datasource.environment import clickhouse_analysis as ch
from tests.datasource.environment import mysql_analysis as mysql
from tests.datasource.environment import postgres_analysis as pg
from tests.datasource.environment import trino_analysis as trino
from tests.datasource.environment.credentials import password
from tests.datasource.source_cases import SourceData, datasource, source_case

pytestmark = pytest.mark.runtime


@pytest.mark.skipif(
    os.environ.get("MARIVO_CLICKHOUSE_ANALYSIS_TEST") != "1", reason="opt-in ClickHouse"
)
def test_clickhouse_uses_direct_equality_for_proven_nonnull_integer_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    value = 2**53 + 1
    data = SourceData(
        "",
        "",
        "id Int64, other Nullable(Int64), match_id Int64",
        [
            {"id": value, "other": None, "match_id": value},
            {"id": value + 1, "other": value, "match_id": value + 2},
        ],
    )
    with source_case("clickhouse", "mergetree", tmp_path, monkeypatch, data) as case:
        table = case.session.bind(case.source, source_identity="comparison-keys").relation
        key = ibis.literal(value, type="int64")
        rows = case.session.collect_bounded(
            table.select(
                "id", found=table.id.identical_to(key), missing=~table.other.identical_to(key)
            ).order_by("id"),
            purpose="test.integer_key_equality",
            max_rows=2,
        )
        assert rows["id"].tolist() == [value, value + 1]
        assert rows["found"].tolist() == [True, False]
        assert rows["missing"].tolist() == [True, False]
        (submission,) = case.session.submissions
        assert submission.sql.count("defaultValueOfArgumentType") == 2

        right = table.view()
        joined = table.left_join(right, table.id.identical_to(right.match_id))
        projected = joined.select(table.id, missing=~right.id.identical_to(key)).order_by("id")
        outer = case.session.collect_bounded(
            projected, purpose="test.outer_join_key_equality", max_rows=2
        )
        assert outer["id"].tolist() == [value, value + 1]
        assert outer["missing"].tolist() == [False, True]
        # The join predicate sees two present rows. The projection sees null extension.
        assert case.session.submissions[-1].sql.count("defaultValueOfArgumentType") == 2


@pytest.mark.skipif(
    os.environ.get("MARIVO_TRINO_NON_ICEBERG_TEST") != "1", reason="opt-in Trino memory catalog"
)
def test_trino_direct_returned_keys_keep_varchar_spaces_and_char_padding() -> None:
    trino.setup_non_iceberg()
    catalog = trino.NON_ICEBERG_CATALOG
    table_name = "batch_one_strings_" + uuid4().hex
    identifier = f"{catalog}.analysis.{table_name}"
    with trino.connection(admin=True, catalog=catalog) as admin:
        cursor = admin.cursor()
        try:
            cursor.execute(
                f"CREATE TABLE {identifier} (id bigint, v varchar(8), c char(8))"
            ).fetchall()
            cursor.execute(
                f"INSERT INTO {identifier} VALUES (1, 'US', CHAR 'US'), "
                "(2, 'US ', CHAR 'US '), (3, NULL, NULL), (4, 'US ', CHAR 'US')"
            ).fetchall()
            definition = datasource(
                "trino",
                {
                    "host": "127.0.0.1",
                    "port": 18080,
                    "catalog": catalog,
                    "schema": "analysis",
                    "user": "analysis_reader",
                },
            )
            with open_source_session(provider_for("trino"), definition) as owner:
                binding = owner.bind(
                    TableSourceIR(table_name, (catalog, "analysis")), source_identity="keys"
                )
                qualified = owner.qualify(
                    binding,
                    PhysicalRequirement(
                        "query.source_read", 1, frozenset({"scan", "group", "join", "filter"})
                    ),
                )

                def query(expression: ibis.expr.types.Table) -> tuple[str, pd.DataFrame]:
                    read = owner.compile(
                        qualified,
                        expression,
                        purpose="query.keys",
                        expected_schema=expression.schema().to_pyarrow(),
                    )
                    return read.sql.upper(), owner.execute(read)

                relation = binding.relation
                left = relation.filter(relation["id"] == 1).view()
                right = relation.filter(relation["id"] == 2).view()

                def joined(name: str) -> ibis.expr.types.Table:
                    equality = same_returned_key(
                        left[name], right[name], "trino", exact_string=owner.exact_returned_string
                    )
                    return left.inner_join(right, equality).select(left["id"])

                varchar_sql, varchar_rows = query(joined("v"))
                char_sql, char_rows = query(joined("c"))
                assert "TO_UTF8" not in varchar_sql and varchar_rows.empty
                assert "TO_UTF8" in char_sql and char_rows["id"].tolist() == [1]
                grouped = aggregate_returned_keys(
                    relation,
                    ("v", "c"),
                    {"n": relation.count()},
                    "trino",
                    exact_string=owner.exact_returned_string,
                )
                sql, table = query(grouped)
                assert sql.count("TO_UTF8") == 1
                assert dict(zip(table["v"], table["n"], strict=True)) == {
                    "US": 1,
                    "US ": 2,
                    None: 1,
                }
        finally:
            cursor.execute(f"DROP TABLE IF EXISTS {identifier}").fetchall()
            cursor.close()


@pytest.mark.skipif(
    os.environ.get("MARIVO_CLICKHOUSE_ANALYSIS_TEST") != "1", reason="opt-in ClickHouse service"
)
@pytest.mark.parametrize(
    ("predicate", "empty_right", "expected"),
    (
        (True, False, [(1, 1, True), (1, 2, True), (2, 1, True), (2, 2, True)]),
        (False, False, [(1, None, None), (2, None, None)]),
        (True, True, [(1, None, None), (2, None, None)]),
    ),
)
def test_clickhouse_constant_left_join_preserves_rows_and_boolean_presence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    predicate: bool,
    empty_right: bool,
    expected: list[tuple[int, int | None, bool | None]],
) -> None:
    data = SourceData("id BIGINT", "(1),(2)", "id Int64", [{"id": 1}, {"id": 2}])
    with source_case("clickhouse", "mergetree", tmp_path, monkeypatch, data) as case:
        bound = case.session.bind(case.source, source_identity="constant_join")
        qualified = case.session.qualify(
            bound,
            PhysicalRequirement("query.source_read", 1, frozenset({"scan", "project", "join"})),
        )
        left = bound.relation.select(left_id=bound.relation.id)
        right = bound.relation.select(right_id=bound.relation.id, present=ibis.literal(True))
        if empty_right:
            right = right.filter(right.right_id < 0)
        query = left.left_join(right, predicate).order_by("left_id", "right_id")
        read = case.session.compile(
            qualified,
            query,
            purpose="source_adapter.constant_join",
            expected_schema=query.schema().to_pyarrow(),
        )
        actual = case.session.execute(read)
        expected_frame = pd.DataFrame(expected, columns=("left_id", "right_id", "present"))
        pd.testing.assert_frame_equal(actual, expected_frame, check_dtype=False)
        # A count-only consumer still needs valid keys after column pruning.
        count = query.aggregate(rows=query.count())
        count_read = case.session.compile(
            qualified,
            count,
            purpose="source_adapter.constant_join_count",
            expected_schema=count.schema().to_pyarrow(),
        )
        assert case.session.execute(count_read)["rows"].tolist() == [len(expected)]


def _datasource(
    backend: str,
    fields: Mapping[str, object],
    env_refs: Mapping[str, str] | None = None,
) -> DatasourceIR:
    return DatasourceIR(
        semantic_id="source_adapter",
        name="source_adapter",
        backend_type=backend,
        fields=dict(fields),
        env_refs=dict(env_refs or {}),
        ai_context=AiContextIR(),
        python_symbol="source_adapter",
        location=DatasourceSourceLocation("source_adapter.py", 1),
    )


def _assert_table_read(
    session: SourceSession,
    source: TableSourceIR,
    *,
    identity: str,
    expected: Sequence[Mapping[str, object]],
    expected_metadata: Callable[[TableMetadata], None] | None = None,
) -> None:
    bound = session.bind(source, source_identity=identity)
    metadata = session.provider.metadata.inspect_table(
        MetadataInspectRequest(
            datasource=session.datasource.name,
            backend=session._backend,
            table=source.table,
            database=source.database,
            table_expr=bound.relation,
            include_partitions=True,
            datasource_ir=session.datasource,
        )
    )
    assert {"id", "amount"} <= {column.name for column in metadata.columns}
    if expected_metadata is not None:
        expected_metadata(metadata)
    qualified = session.qualify(
        bound,
        PhysicalRequirement("source_adapter.basic", 1, frozenset({"scan", "filter", "project"})),
    )
    expression = bound.relation.select("id", "amount").order_by("id")
    read = session.compile(
        qualified,
        expression,
        purpose="source_adapter.basic",
        expected_schema=expression.schema().to_pyarrow(),
    )
    assert session.execute(read).to_dict(orient="records") == expected
    assert session.submissions[-1].sql == read.sql
    assert session.submissions[-1].state == "succeeded"

    empty_expression = expression.filter(expression.id < 0)
    empty = session.compile(
        qualified,
        empty_expression,
        purpose="source_adapter.empty",
        expected_schema=empty_expression.schema().to_pyarrow(),
    )
    empty_frame = session.execute(empty)
    assert empty_frame.empty
    assert tuple(empty_frame.columns) == tuple(empty.schema.names)


def _expect_postgres_table_facts(metadata: TableMetadata) -> None:
    assert metadata.is_view is False
    assert metadata.view_definition is None
    assert metadata.partition_state == "none"
    by_name = {column.name: column for column in metadata.columns}
    assert by_name["id"].nullable is True
    assert metadata.primary_keys == ()


def _expect_postgres_view_facts(metadata: TableMetadata) -> None:
    assert metadata.is_view is True
    assert metadata.view_definition is not None
    assert "SELECT" in metadata.view_definition.upper()


def _expect_mysql_table_facts(metadata: TableMetadata) -> None:
    assert metadata.is_view is False
    assert metadata.view_definition is None
    assert metadata.partition_state == "none"
    by_name = {column.name: column for column in metadata.columns}
    assert by_name["id"].nullable is True


def _expect_mysql_view_facts(metadata: TableMetadata) -> None:
    assert metadata.is_view is True
    # A SELECT-only account sees the view kind but MySQL requires SHOW VIEW
    # privilege to disclose VIEW_DEFINITION, which stays unavailable here.
    assert metadata.view_definition is None


def _expect_trino_table_facts(metadata: TableMetadata) -> None:
    assert metadata.is_view is False
    assert metadata.view_definition is None
    by_name = {column.name: column for column in metadata.columns}
    assert by_name["id"].nullable is True


def _expect_trino_view_facts(metadata: TableMetadata) -> None:
    assert metadata.is_view is True
    assert metadata.view_definition is not None


def _expect_clickhouse_table_facts(metadata: TableMetadata) -> None:
    assert metadata.is_view is False
    assert metadata.view_definition is None
    assert metadata.partition_state == "none"
    # The SELECT-only reader account cannot read system.parts, so the physical
    # profile is disclosed as unavailable rather than fabricated.
    assert metadata.physical_profile is None
    assert any(warning.kind == "metadata_query_failed" for warning in metadata.warnings)
    assert any(warning.kind == "projectable_columns_unavailable" for warning in metadata.warnings)
    # ClickHouse has no primary-key concept; the absence stays disclosed.
    assert any(warning.kind == "primary_keys_unavailable" for warning in metadata.warnings)


def _expect_clickhouse_view_facts(metadata: TableMetadata) -> None:
    assert metadata.is_view is True
    assert metadata.view_definition is not None


@pytest.mark.skipif(
    os.environ.get("MARIVO_POSTGRES_ANALYSIS_TEST") != "1", reason="opt-in PostgreSQL service"
)
def test_postgres_table_view_namespace_and_decimal_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    name = "source_adapter_" + uuid4().hex
    view = name + "_view"
    monkeypatch.setenv("MARIVO_SOURCE_ADAPTER_POSTGRES_PASSWORD", pg.password())
    with pg.connection(admin=True) as admin:
        admin.execute(
            sql.SQL("CREATE TABLE {} (id BIGINT, amount NUMERIC(18, 2))").format(
                sql.Identifier(name)
            )
        )
        admin.execute(
            sql.SQL("INSERT INTO {} VALUES (1, 10.25), (2, 20.50)").format(sql.Identifier(name))
        )
        admin.execute(
            sql.SQL("CREATE VIEW {} AS SELECT id, amount FROM {}").format(
                sql.Identifier(view), sql.Identifier(name)
            )
        )
        try:
            datasource = _datasource(
                "postgres",
                {"host": pg.HOST, "port": pg.PORT, "database": pg.DATABASE, "user": pg.READER},
                {"password": "MARIVO_SOURCE_ADAPTER_POSTGRES_PASSWORD"},
            )
            with open_source_session(provider_for("postgres"), datasource) as session:
                expected = [
                    {"id": 1, "amount": 10.25},
                    {"id": 2, "amount": 20.5},
                ]
                _assert_table_read(
                    session,
                    TableSourceIR(name, database="public"),
                    identity=name,
                    expected=expected,
                    expected_metadata=_expect_postgres_table_facts,
                )
                _assert_table_read(
                    session,
                    TableSourceIR(view, database="public"),
                    identity=view,
                    expected=expected,
                    expected_metadata=_expect_postgres_view_facts,
                )
                session.close()
                assert all(item.connection_disconnected for item in session.submissions)
        finally:
            admin.execute(sql.SQL("DROP VIEW IF EXISTS {}").format(sql.Identifier(view)))
            admin.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(name)))


def test_postgres_arrow_integer_transport_preserves_mixed_values_and_bounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    data = SourceData(
        "id BIGINT NOT NULL, exact BIGINT, amount NUMERIC(18,2), fraction DOUBLE PRECISION, enabled BOOLEAN, label TEXT, day DATE, instant TIMESTAMPTZ, payload BYTEA, document JSONB",
        "(1,9007199254740993,12.34,0.5,TRUE,'alpha',DATE '2026-10-08',"
        "TIMESTAMPTZ '2026-10-08 12:34:56.123456+00',decode('00ff','hex'),'{\"kind\":\"object\"}'::jsonb),"
        "(2,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'[1,2]'::jsonb)",
        "",
        [],
    )
    expected = [
        (
            1,
            9007199254740993,
            Decimal("12.34"),
            0.5,
            True,
            "alpha",
            date(2026, 10, 8),
            datetime(2026, 10, 8, 12, 34, 56, 123456, tzinfo=timezone.utc),
            b"\x00\xff",
        ),
        (2, None, None, None, None, None, None, None, None),
    ]
    with source_case("postgres", "table", tmp_path, monkeypatch, data) as case:
        assert isinstance(case.source, TableSourceIR)
        assert isinstance(case.source.database, str)
        with pg.connection() as reader:
            native = reader.execute(
                sql.SQL("SELECT * FROM {} ORDER BY id").format(
                    sql.Identifier(case.source.database, case.source.table)
                )
            ).fetchall()
        assert [row[:-1] for row in native] == expected
        assert [row[-1] for row in native] == [{"kind": "object"}, [1, 2]]
        owner = case.session
        bound = owner.bind(case.source, source_identity="postgres-arrow-mixed")
        qualified = owner.qualify(
            bound,
            PhysicalRequirement("query.source_read", 1, frozenset({"scan", "filter", "project"})),
        )
        table = bound.relation
        projection = table.select(*table.columns[:-1])
        parameter = ibis.param("int64")
        expression = projection.filter(projection.id >= parameter).order_by("id")
        read = owner.compile(
            qualified,
            expression,
            params={parameter: 1},
            purpose="datasource.transport_sample",
            expected_schema=expression.schema().to_pyarrow(),
        )
        rows = owner.execute(read)
        assert tuple(rows.columns) == tuple(expression.columns)
        assert [
            tuple(None if pd.isna(value) else value for value in row)
            for row in rows.itertuples(index=False, name=None)
        ] == expected
        assert rows.exact.dtype == pd.ArrowDtype(pa.int64())
        assert rows.id.dtype == pd.ArrowDtype(pa.int64())
        assert isinstance(rows.amount.iloc[0], Decimal)
        assert type(rows.day.iloc[0]) is date
        assert rows.instant.dtype == pd.DatetimeTZDtype.construct_from_string("datetime64[us, UTC]")
        assert rows.payload.iloc[0] == b"\x00\xff"
        basic = owner.qualify(
            bound,
            PhysicalRequirement(
                "source_adapter.basic", 1, frozenset({"scan", "filter", "project"})
            ),
        )
        basic_expression = table.order_by("id")
        basic_read = owner.compile(
            basic,
            basic_expression,
            purpose="query.source_read",
            expected_schema=basic_expression.schema().to_pyarrow(),
        )
        basic_rows = owner.execute(basic_read)
        assert tuple(basic_rows.columns) == tuple(table.columns)
        assert basic_rows.document.tolist() == [{"kind": "object"}, [1, 2]]
        bounded = owner.collect_bounded(basic_expression, purpose="query.source_read", max_rows=1)
        assert tuple(bounded.columns) == tuple(table.columns)
        assert len(bounded) == 1
        assert bounded.document.iloc[0] == {"kind": "object"}
        empty_expression = projection.filter(projection.id < 0).order_by("id")
        empty_read = owner.compile(
            qualified,
            empty_expression,
            purpose="source_adapter.empty",
            expected_schema=empty_expression.schema().to_pyarrow(),
        )
        empty = owner.execute(empty_read)
        assert empty.empty
        assert tuple(empty.columns) == tuple(rows.columns)
        assert empty.exact.dtype == pd.ArrowDtype(pa.int64())
        assert len(owner.submissions) == 4
        assert all(item.state == "succeeded" for item in owner.submissions)
    assert all(item.connection_disconnected for item in owner.submissions)


def test_clickhouse_query_blocks_preserve_nullable_mixed_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    instant = datetime(2026, 10, 8, 12, 34, 56, 123456, tzinfo=timezone.utc)
    data = SourceData(
        "",
        "",
        "id Int64, exact Nullable(Int64), amount Nullable(Decimal(18,2)), enabled Nullable(Bool), day Nullable(Date), instant Nullable(DateTime64(6,'UTC'))",
        [
            {
                "id": 1,
                "exact": 2**53 + 1,
                "amount": Decimal("9007199254740993.01"),
                "enabled": True,
                "day": date(2026, 10, 8),
                "instant": instant,
            },
            {"id": 2, "exact": None, "amount": None, "enabled": None, "day": None, "instant": None},
        ],
    )
    with source_case("clickhouse", "mergetree", tmp_path, monkeypatch, data) as case:
        owner = case.session
        bound = owner.bind(case.source, source_identity="clickhouse-exact-mixed")
        qualified = owner.qualify(
            bound,
            PhysicalRequirement(
                "query.source_read", 1, frozenset({"scan", "project", "filter", "sort"})
            ),
        )
        expression = bound.relation.order_by("id")
        read = owner.compile(
            qualified,
            expression,
            purpose="query.source_read",
            expected_schema=expression.schema().to_pyarrow(),
        )
        rows = owner.execute(read)
        assert rows.exact.tolist() == [2**53 + 1, pd.NA]
        assert rows.exact.dtype == pd.ArrowDtype(pa.int64())
        assert rows.amount.tolist() == [Decimal("9007199254740993.01"), None]
        assert rows.enabled.tolist() == [True, None]
        assert rows.day.tolist() == [date(2026, 10, 8), None]
        assert rows.instant.iloc[0] == instant and pd.isna(rows.instant.iloc[1])
        assert rows.instant.dtype == pd.DatetimeTZDtype.construct_from_string("datetime64[us, UTC]")
        assert len(owner.submissions) == 1 and owner.submissions[0].sql == read.sql
        empty_expression = expression.filter(expression.id < 0)
        empty = owner.compile(
            qualified,
            empty_expression,
            purpose="query.source_read",
            expected_schema=empty_expression.schema().to_pyarrow(),
        )
        empty_rows = owner.execute(empty)
        assert empty_rows.empty and empty_rows.exact.dtype == pd.ArrowDtype(pa.int64())
        assert len(owner.submissions) == 2
    assert all(
        item.connection_disconnected and item.state == "succeeded" for item in owner.submissions
    )


@pytest.mark.skipif(
    os.environ.get("MARIVO_MYSQL_ANALYSIS_TEST") != "1", reason="opt-in MySQL service"
)
def test_mysql_table_view_and_decimal_values(monkeypatch: pytest.MonkeyPatch) -> None:

    name = "source_adapter_" + uuid4().hex
    view = name + "_view"
    monkeypatch.setenv("MARIVO_SOURCE_ADAPTER_MYSQL_PASSWORD", mysql.password())
    with mysql.connection(admin=True) as admin, admin.cursor() as cursor:
        cursor.execute(f"CREATE TABLE {name} (id BIGINT, amount DECIMAL(18,2)) ENGINE=InnoDB")
        cursor.execute(f"INSERT INTO {name} VALUES (1,10.25),(2,20.50)")
        cursor.execute(f"CREATE VIEW {view} AS SELECT id, amount FROM {name}")
        try:
            datasource = _datasource(
                "mysql",
                {
                    "host": mysql.HOST,
                    "port": mysql.PORT,
                    "database": mysql.DATABASE,
                    "user": mysql.READER,
                },
                {"password": "MARIVO_SOURCE_ADAPTER_MYSQL_PASSWORD"},
            )
            with open_source_session(provider_for("mysql"), datasource) as session:
                expected = [
                    {"id": 1, "amount": 10.25},
                    {"id": 2, "amount": 20.5},
                ]
                _assert_table_read(
                    session,
                    TableSourceIR(name),
                    identity=name,
                    expected=expected,
                    expected_metadata=_expect_mysql_table_facts,
                )
                _assert_table_read(
                    session,
                    TableSourceIR(view),
                    identity=view,
                    expected=expected,
                    expected_metadata=_expect_mysql_view_facts,
                )
                session.close()
                assert all(item.connection_disconnected for item in session.submissions)
        finally:
            cursor.execute(f"DROP VIEW IF EXISTS {view}")
            cursor.execute(f"DROP TABLE IF EXISTS {name}")


@pytest.mark.skipif(
    os.environ.get("MARIVO_MYSQL_ANALYSIS_TEST") != "1", reason="opt-in MySQL service"
)
def test_mysql_invalid_date_and_read_only_permission(monkeypatch: pytest.MonkeyPatch) -> None:

    name = "source_adapter_" + uuid4().hex
    monkeypatch.setenv("MARIVO_SOURCE_ADAPTER_MYSQL_PASSWORD", mysql.password())
    with mysql.connection(admin=True) as admin, admin.cursor() as cursor:
        cursor.execute(
            f"CREATE TABLE {name} (id BIGINT, day DATE, instant DATETIME(6)) ENGINE=InnoDB"
        )
        cursor.execute("SET SESSION sql_mode='ALLOW_INVALID_DATES'")
        cursor.execute(
            f"INSERT INTO {name} VALUES "
            "(1, '0000-00-00', '0000-00-00 00:00:00.000000'), "
            "(2, '2026-09-26', '2026-09-26 01:02:03.123456'), "
            "(3, '2026-00-01', '2026-00-01 01:02:03'), "
            "(4, '2026-02-31', '2026-02-31 01:02:03')"
        )
        try:
            datasource = _datasource(
                "mysql",
                {
                    "host": mysql.HOST,
                    "port": mysql.PORT,
                    "database": mysql.DATABASE,
                    "user": mysql.READER,
                },
                {"password": "MARIVO_SOURCE_ADAPTER_MYSQL_PASSWORD"},
            )
            with open_source_session(provider_for("mysql"), datasource) as session:
                binding = session.bind(TableSourceIR(name), source_identity=name)
                qualified = session.qualify(
                    binding,
                    PhysicalRequirement("source_adapter.invalid_date", 1, frozenset({"scan"})),
                )
                expression = binding.relation.order_by("id").select("day", "instant")
                read = session.compile(
                    qualified,
                    expression,
                    purpose="source_adapter.invalid_date",
                    expected_schema=expression.schema().to_pyarrow(),
                )
                invalid = session.execute(read)
                assert invalid.day.isna().tolist() == [True, False, True, True]
                assert invalid.instant.isna().tolist() == [True, False, True, True]
                assert invalid.instant.iloc[1] == pd.Timestamp("2026-09-26 01:02:03.123456")
                assert session.submissions[-1].state == "succeeded"
                valid = binding.relation.filter(binding.relation.id == 2).select("day")
                valid_read = session.compile(
                    qualified,
                    valid,
                    purpose="source_adapter.valid_date",
                    expected_schema=valid.schema().to_pyarrow(),
                )
                valid_frame = session.execute(valid_read)
                assert valid_frame.iloc[0]["day"].date() == date(2026, 9, 26)
            with (
                mysql.connection() as reader,
                reader.cursor() as read_cursor,
                pytest.raises(pymysql.OperationalError),
            ):
                read_cursor.execute("CREATE TABLE source_adapter_forbidden (id INT)")
        finally:
            cursor.execute(f"DROP TABLE IF EXISTS {name}")


@pytest.mark.skipif(
    os.environ.get("MARIVO_MYSQL_ANALYSIS_TEST") != "1", reason="opt-in MySQL service"
)
@pytest.mark.runtime
def test_mysql_pymysql_rsa_authenticates_a_fresh_reader_without_tls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    user = "pymysql_" + uuid4().hex[:16]
    encrypt = Mock(wraps=pymysql._auth.sha2_rsa_encrypt)
    monkeypatch.setattr(pymysql._auth, "sha2_rsa_encrypt", encrypt)
    with mysql.connection(admin=True) as admin, admin.cursor() as cursor:
        cursor.execute(
            f"CREATE USER '{user}'@'%%' IDENTIFIED WITH caching_sha2_password BY %s",
            (mysql.password(),),
        )
        try:
            cursor.execute(f"GRANT SELECT ON analysis.* TO '{user}'@'%'")
            backend = MySQLBackend().connect(
                host=mysql.HOST,
                port=mysql.PORT,
                database=mysql.DATABASE,
                user=user,
                password=mysql.password(),
                ssl_disabled=True,
            )
            try:
                with backend.raw_sql("SELECT CURRENT_USER()") as result:
                    assert result.fetchone() == (user + "@%",)
                assert not backend.con.ssl
                assert encrypt.call_count == 1
            finally:
                backend.disconnect()
        finally:
            cursor.execute(f"DROP USER '{user}'@'%'")


@pytest.mark.skipif(
    os.environ.get("MARIVO_MARIADB_ANALYSIS_TEST") != "1", reason="opt-in MariaDB service"
)
@pytest.mark.runtime
def test_mariadb_pymysql_preserves_exact_table_values(monkeypatch: pytest.MonkeyPatch) -> None:

    name = "pymysql_mariadb_" + uuid4().hex
    monkeypatch.setenv("MARIVO_MARIADB_PASSWORD", mysql.password())
    with mysql.connection(admin=True, port=mysql.MARIADB_PORT) as admin, admin.cursor() as cursor:
        cursor.execute(f"CREATE TABLE {name} (id BIGINT NOT NULL, amount DECIMAL(20,2))")
        cursor.execute(f"INSERT INTO {name} VALUES (9007199254740993,9007199254740993.01)")
        try:
            datasource = _datasource(
                "mysql",
                {
                    "host": mysql.HOST,
                    "port": mysql.MARIADB_PORT,
                    "database": mysql.DATABASE,
                    "user": mysql.READER,
                },
                {"password": "MARIVO_MARIADB_PASSWORD"},
            )
            with open_source_session(provider_for("mysql"), datasource) as session:
                _assert_table_read(
                    session,
                    TableSourceIR(name),
                    identity=name,
                    expected=[{"id": 9007199254740993, "amount": Decimal("9007199254740993.01")}],
                )
                with session._backend.con.cursor() as timezone_cursor:
                    timezone_cursor.execute("SELECT @@session.time_zone")
                    assert timezone_cursor.fetchone() == ("+00:00",)
            assert all(item.connection_disconnected for item in session.submissions)
        finally:
            cursor.execute(f"DROP TABLE IF EXISTS {name}")


@pytest.mark.skipif(
    os.environ.get("MARIVO_MARIADB_ANALYSIS_TEST") != "1", reason="opt-in MariaDB service"
)
@pytest.mark.runtime
def test_mariadb_native_timeout_fallback_and_connection_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    monkeypatch.setenv("MARIVO_MARIADB_PASSWORD", mysql.password())
    datasource = _datasource(
        "mysql",
        {
            "host": mysql.HOST,
            "port": mysql.MARIADB_PORT,
            "database": mysql.DATABASE,
            "user": mysql.READER,
        },
        {"password": "MARIVO_MARIADB_PASSWORD"},
    )
    built = build_backend_with_secrets(datasource, terminal_timeout_seconds=1)
    identity = built.backend.con.thread_id()
    try:
        with native_query_timeout(built.backend, 1):
            with pytest.raises(pymysql.OperationalError) as failure:
                built.backend.raw_sql("SELECT SLEEP(2)")
            assert failure.value.args[0] == 1969
        statements = provider_statement_log(built.backend)
        assert [(item.statement_id, item.state) for item in statements] == [
            ("mysql.authoring.install_select_deadline", "failed"),
            ("mysql.authoring.server_version", "succeeded"),
            ("mysql.authoring.install_mariadb_deadline", "succeeded"),
            ("mysql.authoring.read_mariadb_deadline", "succeeded"),
        ]
        assert all(item.purpose == "datasource.native_query_timeout" for item in statements)
    finally:
        assert built.lease.close(suppress_errors=False)
    with (
        mysql.connection(admin=True, port=mysql.MARIADB_PORT) as observer,
        observer.cursor() as cursor,
    ):
        cursor.execute("SELECT ID FROM information_schema.PROCESSLIST WHERE ID=%s", (identity,))
        assert cursor.fetchall() == ()


@pytest.mark.skipif(
    os.environ.get("MARIVO_TRINO_ANALYSIS_TEST") != "1", reason="opt-in Trino service"
)
def test_trino_iceberg_and_non_iceberg_forms() -> None:

    trino.setup()
    trino.setup_non_iceberg()
    name = "source_adapter_" + uuid4().hex
    view = name + "_view"
    expected = [{"id": 1, "amount": 10.25}]
    for catalog in ("iceberg", "noniceberg"):
        with trino.connection(admin=True, catalog=catalog) as admin:
            cursor = admin.cursor()
            try:
                cursor.execute(
                    f"CREATE TABLE {catalog}.analysis.{name} (id BIGINT, amount DECIMAL(9, 2))"
                ).fetchall()
                cursor.execute(
                    f"INSERT INTO {catalog}.analysis.{name} VALUES (1, DECIMAL '10.25')"
                ).fetchall()
                cursor.execute(
                    f"CREATE VIEW {catalog}.analysis.{view} AS SELECT id, amount FROM {catalog}.analysis.{name}"
                ).fetchall()
                datasource = _datasource(
                    "trino",
                    {
                        "host": "127.0.0.1",
                        "port": 18080,
                        "catalog": catalog,
                        "schema": "analysis",
                        "user": "analysis_reader",
                        "timezone": "UTC",
                    },
                )
                with open_source_session(provider_for("trino"), datasource) as session:
                    _assert_table_read(
                        session,
                        TableSourceIR(name, database=(catalog, "analysis")),
                        identity=f"{catalog}.{name}",
                        expected=expected,
                        expected_metadata=_expect_trino_table_facts,
                    )
                    _assert_table_read(
                        session,
                        TableSourceIR(view, database=(catalog, "analysis")),
                        identity=f"{catalog}.{view}",
                        expected=expected,
                        expected_metadata=_expect_trino_view_facts,
                    )
                    session.close()
                    assert all(item.connection_disconnected for item in session.submissions)
            finally:
                cursor.execute(f"DROP VIEW IF EXISTS {catalog}.analysis.{view}").fetchall()
                cursor.execute(f"DROP TABLE IF EXISTS {catalog}.analysis.{name}").fetchall()
                cursor.close()


@pytest.mark.skipif(
    os.environ.get("MARIVO_TRINO_ANALYSIS_TEST") != "1", reason="opt-in Trino service"
)
def test_trino_iceberg_partition_metadata_uses_bound_read() -> None:

    name = "source_adapter_part_" + uuid4().hex
    with trino.connection(admin=True) as admin:
        cursor = admin.cursor()
        try:
            cursor.execute(
                f"CREATE TABLE iceberg.analysis.{name} (id BIGINT, day DATE) "
                "WITH (partitioning = ARRAY['day'])"
            ).fetchall()
            cursor.execute(
                f"INSERT INTO iceberg.analysis.{name} VALUES "
                "(1, DATE '2026-09-26'), (2, DATE '2026-09-27')"
            ).fetchall()
            datasource = _datasource(
                "trino",
                {
                    "host": "127.0.0.1",
                    "port": 18080,
                    "catalog": "iceberg",
                    "schema": "analysis",
                    "user": "analysis_reader",
                    "timezone": "UTC",
                },
            )
            with open_source_session(provider_for("trino"), datasource) as owner:
                request = PartitionProbeRequest(
                    open_reader=lambda: SourceSession(
                        owner.provider, datasource, owner._backend, owns_backend=False
                    ),
                    datasource_ir=datasource,
                    source=TableSourceIR(name, database=("iceberg", "analysis")),
                    partition_columns=("day",),
                    limit=3,
                    order="asc",
                )
                result = inspect_trino_partition_values(request)
                assert result.value_source == "metadata"
                assert result.rows == (
                    {"day": date(2026, 9, 26)},
                    {"day": date(2026, 9, 27)},
                )
        finally:
            cursor.execute(f"DROP TABLE IF EXISTS iceberg.analysis.{name}").fetchall()
            cursor.close()


@pytest.mark.skipif(
    os.environ.get("MARIVO_CLICKHOUSE_ANALYSIS_TEST") != "1", reason="opt-in ClickHouse service"
)
def test_clickhouse_mergetree_table_and_view(monkeypatch: pytest.MonkeyPatch) -> None:

    ch.setup()
    name = "source_adapter_" + uuid4().hex
    view = name + "_view"
    monkeypatch.setenv("MARIVO_SOURCE_ADAPTER_CLICKHOUSE_PASSWORD", password())
    with ch.connection(admin=True) as admin:
        admin.command(
            f"CREATE TABLE {name} (id Int64, amount Decimal(18,2)) ENGINE=MergeTree ORDER BY id"
        )
        admin.command(f"INSERT INTO {name} VALUES (1,10.25),(2,20.50)")
        admin.command(f"CREATE VIEW {view} AS SELECT id, amount FROM {name}")
        try:
            datasource = _datasource(
                "clickhouse",
                {
                    "host": "127.0.0.1",
                    "port": 18123,
                    "database": "default",
                    "user": "analysis_reader",
                },
                {"password": "MARIVO_SOURCE_ADAPTER_CLICKHOUSE_PASSWORD"},
            )
            with open_source_session(provider_for("clickhouse"), datasource) as session:
                source = TableSourceIR(name, database=("qualification",))
                bound = session.bind(source, source_identity=name)
                assert session.table_engine(bound) == "MergeTree"
                assert session.stored_projection.proves(bound)
                _assert_table_read(
                    session,
                    source,
                    identity=name,
                    expected=[
                        {"id": 1, "amount": 10.25},
                        {"id": 2, "amount": 20.5},
                    ],
                    expected_metadata=_expect_clickhouse_table_facts,
                )
                _assert_table_read(
                    session,
                    TableSourceIR(view, database="qualification"),
                    identity=view,
                    expected=[
                        {"id": 1, "amount": 10.25},
                        {"id": 2, "amount": 20.5},
                    ],
                    expected_metadata=_expect_clickhouse_view_facts,
                )
                session.close()
                assert all(item.connection_disconnected for item in session.submissions)
        finally:
            admin.command(f"DROP VIEW IF EXISTS {view}")
            admin.command(f"DROP TABLE IF EXISTS {name}")


@pytest.mark.skipif(
    os.environ.get("MARIVO_CLICKHOUSE_ANALYSIS_TEST") != "1", reason="opt-in ClickHouse service"
)
def test_clickhouse_partition_catalog_uses_bound_read(monkeypatch: pytest.MonkeyPatch) -> None:

    ch.setup()
    name = "source_adapter_part_" + uuid4().hex
    monkeypatch.setenv("MARIVO_SOURCE_ADAPTER_CLICKHOUSE_PASSWORD", password())
    with ch.connection(admin=True) as admin:
        admin.command(
            f"CREATE TABLE {name} (id Int64, dt String) "
            "ENGINE=MergeTree PARTITION BY dt ORDER BY id"
        )
        admin.command(f"INSERT INTO {name} VALUES (1,'20260926'),(2,'20260927')")
        try:
            datasource = _datasource(
                "clickhouse",
                {
                    "host": "127.0.0.1",
                    "port": 18123,
                    "database": "qualification",
                    "user": "analysis_reader",
                },
                {"password": "MARIVO_SOURCE_ADAPTER_CLICKHOUSE_PASSWORD"},
            )
            with open_source_session(provider_for("clickhouse"), datasource) as owner:
                request = PartitionProbeRequest(
                    open_reader=lambda: SourceSession(
                        owner.provider, datasource, owner._backend, owns_backend=False
                    ),
                    datasource_ir=datasource,
                    source=TableSourceIR(name, database="qualification"),
                    partition_columns=("dt",),
                    limit=3,
                    order="asc",
                )
                with pytest.raises(DatabaseError):
                    inspect_clickhouse_partition_values(request)
            qualified = _datasource(
                "clickhouse",
                {**datasource.fields, "user": "qualifier"},
                datasource.env_refs,
            )
            with open_source_session(provider_for("clickhouse"), qualified) as owner:
                request = PartitionProbeRequest(
                    open_reader=lambda: SourceSession(
                        owner.provider, qualified, owner._backend, owns_backend=False
                    ),
                    datasource_ir=qualified,
                    source=TableSourceIR(name, database="qualification"),
                    partition_columns=("dt",),
                    limit=3,
                    order="asc",
                )
                result = inspect_clickhouse_partition_values(request)
                assert result.value_source == "system_catalog"
                assert result.rows == ({"dt": "20260926"}, {"dt": "20260927"})
        finally:
            admin.command(f"DROP TABLE IF EXISTS {name}")
