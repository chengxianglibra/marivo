"""Trino table schema binding and partition metadata reads."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from itertools import islice
from pathlib import Path
from typing import Literal

import ibis
import ibis.expr.types as ir
import pandas as pd
import pytest
from ibis.backends.trino import Backend
from ibis.expr import datatypes as dt

import marivo.datasource as md
from marivo.datasource.engines.trino import _partition_projection, connect
from marivo.datasource.errors import DatasourceConnectionError
from marivo.datasource.metadata_types import ColumnMetadata, PartitionMetadata, TableMetadata
from marivo.datasource.runtime.adapters import SourceSession, provider_for
from marivo.datasource.runtime.read_types import PhysicalRequirement
from tests.datasource.source_cases import datasource
from tests.support.execution_logs import execution_records


class _Cursor:
    _query = None

    def __init__(self, columns: tuple[str, ...], rows: Sequence[Sequence[object]]) -> None:
        self.description = tuple((name,) for name in columns)
        self.rows = iter(rows)

    def fetchall(self) -> list[Sequence[object]]:
        return list(self.rows)

    def fetchmany(self, size: int) -> list[Sequence[object]]:
        return list(islice(self.rows, size))

    def close(self) -> None:
        pass


def test_trino_table_binding_orders_unsorted_column_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statements: list[str] = []

    def raw_sql(_backend: Backend, query: object) -> _Cursor:
        statements.append(str(query))
        return _Cursor(
            ("column_name", "data_type", "nullable", "ordinal_position"),
            [
                ["settled", "boolean", True, 12],
                ["trade_id", "bigint", False, 1],
                ["price", "decimal(12,2)", True, 2],
            ],
        )

    monkeypatch.setattr(Backend, "raw_sql", raw_sql)
    backend = connect("warehouse", {"host": "trino.invalid", "catalog": "hive", "user": "reader"})
    try:
        table = backend.table("trades", database=("hive", "iceberg"))
        assert table.columns == ("trade_id", "price", "settled")
        assert dict(table.schema().items()) == {
            "trade_id": dt.Int64(nullable=False),
            "price": dt.Decimal(12, 2),
            "settled": dt.Boolean(),
        }
    finally:
        backend.disconnect()
    (sql,) = statements
    assert "ordinal_position" in sql
    assert "ORDER BY" not in sql.upper()


def test_trino_binding_retains_physical_string_proof_for_the_exact_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statements: list[str] = []
    default_schema_reads: list[Backend] = []

    def current_schema(backend: Backend) -> str:
        default_schema_reads.append(backend)
        return "sales"

    def raw_sql(_backend: Backend, query: object) -> _Cursor:
        sql = str(query)
        statements.append(sql)
        physical_type = "char(8)" if "hive.information_schema" in sql else "varchar(8)"
        return _Cursor(
            ("column_name", "data_type", "nullable", "ordinal_position"),
            [("value", physical_type, True, 1)],
        )

    monkeypatch.setattr(Backend, "raw_sql", raw_sql)
    monkeypatch.setattr(Backend, "current_database", property(current_schema))
    backend = connect(
        "warehouse", {"host": "trino.invalid", "catalog": "iceberg", "user": "reader"}
    )
    profile = provider_for("trino")
    with SourceSession(profile, datasource("trino", {"catalog": "iceberg"}), backend) as owner:
        first = owner.bind(md.table("events"), source_identity="first")
        explicit = owner.bind(
            md.table("events", database=("iceberg", "sales")), source_identity="explicit"
        )
        other = owner.bind(md.table("events", database=("hive", "sales")), source_identity="other")
        assert first.relation.schema() == other.relation.schema()
        assert owner.exact_returned_string(first.relation["value"])
        assert owner.exact_returned_string(
            explicit.relation.select(label=explicit.relation["value"])["label"]
        )
        assert not owner.exact_returned_string(other.relation["value"])
        assert not owner.exact_returned_string(first.relation["value"].lower())
        assert len(default_schema_reads) == 1
        assert len(statements) == 2


@pytest.mark.parametrize("interrupted", [False, True])
def test_trino_issued_query_submits_once_and_closes_across_batches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interrupted: bool,
) -> None:
    statement_sql: list[str] = []
    compilations: list[str] = []
    cursor_closes: list[_Cursor] = []
    compile_sql = Backend.compile
    columns = ("column_name", "data_type", "nullable", "ordinal_position")
    metadata = [("id", "bigint", True, 1), ("score", "double", True, 2)]
    business_cursor = _Cursor(("id", "score"), [(2**53 + 1, float("nan")), (None, None)])
    fetch_count = 0

    def fetchmany(cursor: _Cursor, size: int) -> list[Sequence[object]]:
        nonlocal fetch_count
        fetch_count += 1
        if interrupted and fetch_count == 2:
            raise KeyboardInterrupt
        return list(islice(cursor.rows, min(size, 1)))

    def raw_sql(_backend: Backend, query: object) -> _Cursor:
        statement = str(query)
        if "information_schema.columns" in statement:
            return _Cursor(columns, metadata)
        statement_sql.append(statement)
        return business_cursor

    def close(cursor: _Cursor) -> None:
        cursor_closes.append(cursor)

    def compiled(
        backend: Backend,
        expression: ir.Expr,
        *,
        limit: int | None = None,
        params: Mapping[ir.Expr, object] | None = None,
        pretty: bool = False,
    ) -> str:
        result: str = compile_sql(backend, expression, limit=limit, params=params, pretty=pretty)
        compilations.append(result)
        return result

    monkeypatch.setattr(Backend, "raw_sql", raw_sql)
    monkeypatch.setattr(Backend, "compile", compiled)
    monkeypatch.setattr(_Cursor, "fetchmany", fetchmany)
    monkeypatch.setattr(_Cursor, "close", close)
    backend = connect(
        "warehouse", {"host": "trino.invalid", "catalog": "iceberg", "user": "reader"}
    )
    with SourceSession(
        provider_for("trino"),
        datasource("trino", {"catalog": "iceberg"}),
        backend,
        project_root=tmp_path,
    ) as owner:
        bound = owner.bind(
            md.table("events", database=("iceberg", "sales")), source_identity="events"
        )
        qualified = owner.qualify(
            bound, PhysicalRequirement("query.source_read", 1, frozenset({"scan", "filter"}))
        )
        cutoff = ibis.param(dt.int64)
        expression = bound.relation.filter(
            (bound.relation["id"] > cutoff) | bound.relation["id"].isnull()
        )
        issued = owner.compile(
            qualified,
            expression,
            params={cutoff: 2**53},
            purpose="query.read",
            expected_schema=expression.schema().to_pyarrow(),
        )
        assert "9007199254740992" in issued.sql
        if interrupted:
            with pytest.raises(KeyboardInterrupt):
                owner.execute(issued)
            assert owner.submissions[-1].state == "failed"
        else:
            result = owner.execute(issued)
            assert result["id"].tolist() == [2**53 + 1, pd.NA]
            assert result["score"].isna().tolist() == [False, True]
            assert result["score"].iloc[0] != result["score"].iloc[0]
    assert statement_sql == compilations == [issued.sql]
    assert cursor_closes.count(business_cursor) == 1
    assert any(record.get("sql") == issued.sql for record in execution_records(tmp_path))


@pytest.mark.parametrize("failure", [None, "schema", "values", "connection"])
def test_trino_inspection_captures_partition_values_or_retains_base_schema(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: Literal["schema", "values", "connection"] | None,
) -> None:
    (tmp_path / "marivo.toml").write_text('[project]\nname = "trino-inspection-test"\n')
    spec = md.trino(
        name="warehouse", host="trino.invalid", catalog="hive", user=md.env("TRINO_USER")
    )
    md.register(spec, project_root=tmp_path)
    source = md.table("events", database=("hive", "iceberg"))
    columns = (
        ColumnMetadata("event_id", "bigint", False, None, 1),
        ColumnMetadata("dt", "varchar", False, None, 2),
    )
    fields = (PartitionMetadata(name="dt", type="varchar"),)
    metadata = TableMetadata(
        datasource="warehouse",
        table="events",
        database=("hive", "iceberg"),
        backend_type="trino",
        comment=None,
        columns=columns,
        partitions=fields,
        partition_state="known",
        warnings=(),
    )
    monkeypatch.setattr(
        "marivo.datasource.inspection.inspection._inspect_source_from_ir",
        lambda *args, **kwargs: metadata,
    )
    secret = "test-credential-canary"

    class Resolver:
        def resolve(self, request: md.CredentialRequest) -> md.SecretValue:
            assert request.reference == "TRINO_USER"
            return md.SecretValue(secret)

    partition_ref = '"hive"."iceberg"."events$partitions"'

    def raw_sql(_backend: Backend, query: object) -> _Cursor:
        sql = str(query)
        if sql == f"SHOW COLUMNS FROM {partition_ref}":
            if failure == "schema":
                raise RuntimeError(f"Cannot describe partition metadata for {secret}")
            return _Cursor(("Column", "Type"), [("partition", "row(dt varchar)")])
        if f"FROM {partition_ref}" in sql:
            if failure == "values":
                raise RuntimeError(f"Cannot read partition metadata for {secret}")
            return _Cursor(("dt",), [("2026-09-27",), ("2026-09-26",)])
        pytest.fail(f"Unexpected SQL in partition inspection: {sql}")

    monkeypatch.setattr(Backend, "raw_sql", raw_sql)
    if failure == "connection":

        def fail_connection(_backend: Backend, **kwargs: object) -> None:
            raise OSError(f"Connection refused for {secret}")

        monkeypatch.setattr(Backend, "do_connect", fail_connection)
        with (
            md.credential_scope(resolver=Resolver()),
            pytest.raises(DatasourceConnectionError, match="Connection refused") as captured,
        ):
            md.inspect(spec.ref, source, workspace_dir=tmp_path)
        assert secret not in str(captured.value)
        return

    with md.credential_scope(resolver=Resolver()):
        inspection = md.inspect(spec.ref, source, workspace_dir=tmp_path)
        default = inspection.partitions()
        if failure is not None:
            ascending = inspection.partitions(order="asc")
            assert ascending.status == "incomplete"
            assert any("partition metadata" in issue for issue in ascending.issues)
            assert all(secret not in issue for issue in ascending.issues)

    assert inspection.schema == columns
    assert default.partitioning.fields == fields
    if failure is None:
        assert default.status == "complete"
        assert default.partitioning.values == ((("dt", "2026-09-27"),), (("dt", "2026-09-26"),))
    else:
        assert default.status == "incomplete"
        assert default.partitioning.value_source is None
        assert default.partitioning.values == ()
        assert not default.partitioning.values_complete
        assert not default.partitioning.truncated
        assert any("partition metadata" in warning for warning in inspection.warnings)
        assert all(secret not in warning for warning in inspection.warnings)


def test_iceberg_partition_fields_are_projected_from_nested_row() -> None:
    relation = ibis.table(
        {"partition": "struct<log_date: date, log_hour: string>", "record_count": "int64"},
        name="iceberg_partitions",
    )
    expression = _partition_projection(relation, ("log_date", "log_hour"), "desc", 101)

    assert expression.columns == ("log_date", "log_hour")
    assert str(expression.schema()["log_date"]) == "date"
    sql = ibis.duckdb.connect().compile(expression, limit=None)
    assert '"partition"."log_date"' in sql
    assert '"partition"."log_hour"' in sql
    assert "DESC" in sql
    assert "LIMIT 101" in sql


def test_non_iceberg_partition_columns_and_order_are_preserved() -> None:
    relation = ibis.table({"dt": "date", "hour": "string"}, name="hive_partitions")
    expression = _partition_projection(relation, ("dt", "hour"), "asc", 2)

    assert expression.columns == ("dt", "hour")
    sql = ibis.duckdb.connect().compile(expression, limit=None)
    assert "ASC" in sql
    assert "LIMIT 2" in sql
