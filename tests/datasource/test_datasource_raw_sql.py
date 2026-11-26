"""Tests for the public datasource raw SQL escape hatch."""

from __future__ import annotations

import dataclasses
from contextlib import nullcontext
from pathlib import Path
from traceback import format_exception

import ibis
import pytest
from requests.exceptions import ConnectionError as HttpConnectionError
from requests.exceptions import InvalidHeader, ReadTimeout
from trino.exceptions import TrinoConnectionError, TrinoUserError
from typing_extensions import override

import marivo.analysis as mv
import marivo.datasource as md
import marivo.semantic as ms
from marivo._help.render import render_help_text
from marivo._kernel.refs import ref as ref_factory
from marivo.analysis.errors import AnalysisError
from marivo.datasource.credentials import remember_injected
from marivo.datasource.engines import require_profile_for_backend_type
from marivo.datasource.engines.base import EngineProfile
from marivo.datasource.errors import (
    DatasourceFieldInvalidError,
    DatasourceRawSqlError,
    DatasourceSourceCapabilityError,
)
from marivo.datasource.inspection import raw_sql as manage_mod
from marivo.datasource.inspection.manage import test_no_persist as probe_no_persist
from marivo.datasource.inspection.metadata import inspect_table as _inspect_table
from marivo.datasource.inspection.raw_sql import RawSqlResult
from marivo.datasource.runtime.adapters import provider_for
from marivo.datasource.runtime.session_factory import open_source_session
from marivo.datasource.store import declarations as store
from marivo.datasource.store.authoring import ClickHouseSpec, DuckDBSpec, TrinoSpec
from tests.datasource.driver_audit import native_audit
from tests.support.execution_logs import execution_records
from tests.support.refs import as_ref


def _register_raw_sql_fixture(project_root: Path) -> Path:
    db_path = project_root / "warehouse.duckdb"
    con = ibis.duckdb.connect(db_path)
    con.create_table("orders", {"id": [1, 2], "amount": [10.0, 20.0]})
    con.disconnect()
    md.register(DuckDBSpec(name="warehouse", path=str(db_path)), project_root=project_root)
    return db_path


def _register_raw_sql_ranking_fixture(project_root: Path) -> None:
    db_path = project_root / "ranking.duckdb"
    con = ibis.duckdb.connect(db_path)
    con.create_table(
        "events",
        {"id": [1, 2, 3, 4, 5], "delta": [10.0, -5.0, 30.0, 5.0, 20.0]},
    )
    con.disconnect()
    md.register(DuckDBSpec(name="warehouse", path=str(db_path)), project_root=project_root)


def test_raw_sql_does_not_classify_sql_text(tmp_path: Path) -> None:
    _register_raw_sql_fixture(tmp_path)

    result = md.raw_sql(
        ms.ref.datasource("warehouse"),
        "SELECT ';' AS marker",
        reason="check statement submission",
        project_root=tmp_path,
    )
    assert result.sql == "SELECT ';' AS marker"
    assert result.rows == ({"marker": ";"},)


def test_raw_sql_returns_complete_terminal_only_result(tmp_path: Path) -> None:

    _register_raw_sql_fixture(tmp_path)

    result = md.raw_sql(
        ms.ref.datasource("warehouse"),
        "SELECT id, amount FROM orders ORDER BY id",
        reason="diagnose order amount sample",
        project_root=tmp_path,
    )

    assert isinstance(result, RawSqlResult)
    assert as_ref(result.datasource) == ref_factory.datasource("warehouse")
    assert result.reason == "diagnose order amount sample"
    assert result.returned_row_count == 2
    assert result.shape == (2, 2)
    assert result.returned_row_count == result.shape[0]
    assert result.truncated is False


@pytest.mark.parametrize("max_rows", [0, -1, True, 1.5])
def test_raw_sql_validates_row_budget_before_selecting_datasource(max_rows: int) -> None:
    with pytest.raises(DatasourceFieldInvalidError, match="positive integer max_rows") as caught:
        md.raw_sql(
            ms.ref.datasource("unregistered"), "SELECT 1", reason="check budget", max_rows=max_rows
        )
    assert caught.value.effect_observed is not None
    assert caught.value.effect_observed.query_executed is False


@pytest.mark.parametrize(
    "spec",
    [
        DuckDBSpec(name="bounded", path=":memory:"),
        ClickHouseSpec(name="bounded", host="fixture.invalid"),
        TrinoSpec(
            name="bounded", host="fixture.invalid", catalog="fixture", user=md.env("A5_UNUSED")
        ),
    ],
    ids=("duckdb", "clickhouse", "trino"),
)
def test_raw_sql_rejects_buffered_drivers_before_connection(
    spec: DuckDBSpec | ClickHouseSpec | TrinoSpec, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    md.register(spec, project_root=tmp_path)

    def forbidden_connection(root: Path | None) -> None:
        pytest.fail("an unsupported bounded read must fail before opening the datasource")

    monkeypatch.setattr(manage_mod, "DatasourceConnectionService", forbidden_connection)
    with pytest.raises(
        DatasourceSourceCapabilityError, match="does not support bounded raw SQL"
    ) as caught:
        md.raw_sql(
            ms.ref.datasource("bounded"),
            "SELECT 1",
            reason="verify row budget",
            max_rows=2,
            project_root=tmp_path,
        )
    assert caught.value.effect_observed is not None
    assert caught.value.effect_observed.query_executed is False
    assert caught.value.repair is not None
    assert caught.value.repair.help_target.canonical_id == "raw_sql"


def test_raw_sql_works_after_inspect_table_on_same_duckdb_file(tmp_path: Path) -> None:
    """Metadata inspection must release its handle before a native file reader opens."""
    _register_raw_sql_fixture(tmp_path)

    _inspect_table("warehouse", table="orders", project_root=tmp_path)

    result = md.raw_sql(
        ms.ref.datasource("warehouse"),
        "SELECT count(*) AS n FROM orders",
        reason="diagnose after inspect",
        project_root=tmp_path,
    )
    count = result.rows[0]["n"]
    assert isinstance(count, int)
    assert count == 2


def test_raw_sql_honors_declared_duckdb_file_mode(tmp_path: Path) -> None:
    db_path = _register_raw_sql_fixture(tmp_path)
    source = ms.ref.datasource("warehouse")
    md.raw_sql(
        source,
        "INSERT INTO orders VALUES (3, 30.0)",
        reason="exercise native permissions on the fixture database",
        project_root=tmp_path,
    )
    md.register(
        DuckDBSpec(name="warehouse", path=str(db_path), read_only=True),
        project_root=tmp_path,
    )
    with pytest.raises(DatasourceRawSqlError):
        md.raw_sql(
            source,
            "INSERT INTO orders VALUES (4, 40.0)",
            reason="exercise explicitly configured file mode",
            project_root=tmp_path,
        )
    result = md.raw_sql(
        source,
        "SELECT count(*) AS n FROM orders",
        reason="verify native file permissions",
        project_root=tmp_path,
    )
    count = result.rows[0]["n"]
    assert isinstance(count, int)
    assert count == 3


class _FakeCursor:
    def __init__(self, columns: list[str], rows: list[tuple[object, ...]]) -> None:
        self.description = [(column, None) for column in columns]
        self._rows = rows
        self.fetchmany_calls: list[int] = []

    def fetchmany(self, size: int) -> list[tuple[object, ...]]:
        self.fetchmany_calls.append(size)
        return self._rows[:size]

    def fetchall(self) -> list[tuple[object, ...]]:
        return self._rows

    def fetchone(self) -> tuple[object, ...] | None:
        return self._rows[0] if self._rows else None


class _RawSqlBackend:
    def __init__(self, results: dict[str, _FakeCursor]) -> None:
        self.calls: list[str] = []
        self.results = results

    def raw_sql(self, sql: str) -> _FakeCursor:
        self.calls.append(sql)
        for token, cursor in self.results.items():
            if token in sql:
                return cursor
        return _FakeCursor([], [])


class _RawSqlBackendContext:
    def __init__(self, backend: _RawSqlBackend) -> None:
        self.backend = backend

    def __enter__(self) -> _RawSqlBackend:
        return self.backend

    def __exit__(self, *exc_info: object) -> None:
        return None


class _RawSqlService:
    def __init__(self, backend: _RawSqlBackend) -> None:
        self.backend = backend
        self.calls: list[tuple[str, int | None]] = []

    def use_backend(
        self,
        datasource: str,
        *,
        terminal_timeout_seconds: int | None = None,
    ) -> _RawSqlBackendContext:
        self.calls.append((datasource, terminal_timeout_seconds))
        return _RawSqlBackendContext(self.backend)


def _patch_trino_timeout_to_noop(monkeypatch: pytest.MonkeyPatch) -> None:

    original = require_profile_for_backend_type
    trino_profile = original("trino")
    noop_profile = dataclasses.replace(
        trino_profile,
        native_query_timeout=lambda backend, ts: nullcontext(),
    )

    def _patched(backend_type: str) -> EngineProfile:
        if backend_type == "trino":
            return noop_profile
        return original(backend_type)

    monkeypatch.setattr(manage_mod, "require_profile_for_backend_type", _patched)


def test_raw_sql_trino_describe_executes_directly_without_readonly_transaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    md.register(
        TrinoSpec(
            name="trino_wh",
            host="trino.example",
            catalog="hive",
            user=md.env("TRINO_USER"),
        ),
        project_root=tmp_path,
    )
    cursor = _FakeCursor(
        ["Column", "Type"],
        [("order_id", "bigint"), ("amount", "double")],
    )
    backend = _RawSqlBackend({"DESCRIBE orders": cursor})
    service = _RawSqlService(backend)

    monkeypatch.setattr(manage_mod, "DatasourceConnectionService", lambda _root: service)
    _patch_trino_timeout_to_noop(monkeypatch)

    result = md.raw_sql(
        ms.ref.datasource("trino_wh"),
        "DESCRIBE orders",
        reason="diagnose trino table schema",
        project_root=tmp_path,
    )

    assert backend.calls == ["DESCRIBE orders"]
    assert service.calls == [("trino_wh", 600)]
    assert result.rows == (
        {"Column": "order_id", "Type": "bigint"},
        {"Column": "amount", "Type": "double"},
    )
    assert cursor.fetchmany_calls == []


def test_raw_sql_trino_show_executes_directly_and_bounds_rows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    md.register(
        TrinoSpec(
            name="trino_wh",
            host="trino.example",
            catalog="hive",
            user=md.env("TRINO_USER"),
        ),
        project_root=tmp_path,
    )
    backend = _RawSqlBackend(
        {
            "SHOW COLUMNS FROM orders": _FakeCursor(
                ["Column", "Type"],
                [("order_id", "bigint"), ("amount", "double")],
            )
        }
    )
    service = _RawSqlService(backend)

    monkeypatch.setattr(manage_mod, "DatasourceConnectionService", lambda _root: service)
    _patch_trino_timeout_to_noop(monkeypatch)

    result = md.raw_sql(
        ms.ref.datasource("trino_wh"),
        "SHOW COLUMNS FROM orders",
        reason="diagnose trino column metadata",
        project_root=tmp_path,
    )

    assert backend.calls == ["SHOW COLUMNS FROM orders"]
    assert result.returned_row_count == 2


def test_raw_sql_trino_select_submits_verbatim_without_transaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    md.register(
        TrinoSpec(
            name="trino_wh",
            host="trino.example",
            catalog="hive",
            user=md.env("TRINO_USER"),
        ),
        project_root=tmp_path,
    )
    backend = _RawSqlBackend({"FROM orders": _FakeCursor(["n"], [(2,)])})
    service = _RawSqlService(backend)

    monkeypatch.setattr(manage_mod, "DatasourceConnectionService", lambda _root: service)
    _patch_trino_timeout_to_noop(monkeypatch)

    result = md.raw_sql(
        ms.ref.datasource("trino_wh"),
        "SELECT count(*) AS n FROM orders",
        reason="diagnose row count",
        project_root=tmp_path,
    )

    assert backend.calls == ["SELECT count(*) AS n FROM orders"]
    assert result.rows == ({"n": 2},)


def test_raw_sql_trino_group_by_order_by_is_submitted_verbatim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The truncation-probe LIMIT must land in the same top-level query as ORDER BY.

    Regression guard for Trino's Top-N contract: ORDER BY only affects the query
    that directly contains it, so an unordered outer wrapper discards the user's
    ``ORDER BY delta DESC`` before truncation and can admit negative deltas into
    an intended "top growth" result.
    """
    md.register(
        TrinoSpec(
            name="trino_wh",
            host="trino.example",
            catalog="hive",
            user=md.env("TRINO_USER"),
        ),
        project_root=tmp_path,
    )
    backend = _RawSqlBackend(
        {"ORDER BY delta DESC": _FakeCursor(["category", "delta"], [("a", 5.0)])}
    )
    service = _RawSqlService(backend)

    monkeypatch.setattr(manage_mod, "DatasourceConnectionService", lambda _root: service)
    _patch_trino_timeout_to_noop(monkeypatch)

    result = md.raw_sql(
        ms.ref.datasource("trino_wh"),
        "SELECT category, sum(amount) AS delta FROM orders GROUP BY category ORDER BY delta DESC",
        reason="top categories by delta",
        project_root=tmp_path,
    )

    assert backend.calls == [
        "SELECT category, sum(amount) AS delta FROM orders GROUP BY category ORDER BY delta DESC"
    ]
    assert result.rows == ({"category": "a", "delta": 5.0},)


def test_raw_sql_trino_user_limit_is_preserved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    md.register(
        TrinoSpec(
            name="trino_wh",
            host="trino.example",
            catalog="hive",
            user=md.env("TRINO_USER"),
        ),
        project_root=tmp_path,
    )
    backend = _RawSqlBackend({"LIMIT 5": _FakeCursor(["id"], [(1,)])})
    service = _RawSqlService(backend)

    monkeypatch.setattr(manage_mod, "DatasourceConnectionService", lambda _root: service)
    _patch_trino_timeout_to_noop(monkeypatch)

    md.raw_sql(
        ms.ref.datasource("trino_wh"),
        "SELECT id FROM orders ORDER BY id LIMIT 5",
        reason="user limit",
        project_root=tmp_path,
    )

    assert backend.calls == ["SELECT id FROM orders ORDER BY id LIMIT 5"]


def test_raw_sql_trino_user_offset_is_preserved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    md.register(
        TrinoSpec(
            name="trino_wh",
            host="trino.example",
            catalog="hive",
            user=md.env("TRINO_USER"),
        ),
        project_root=tmp_path,
    )
    backend = _RawSqlBackend({"OFFSET 10": _FakeCursor(["id"], [(11,)])})
    service = _RawSqlService(backend)

    monkeypatch.setattr(manage_mod, "DatasourceConnectionService", lambda _root: service)
    _patch_trino_timeout_to_noop(monkeypatch)

    md.raw_sql(
        ms.ref.datasource("trino_wh"),
        "SELECT id FROM orders ORDER BY id LIMIT 5 OFFSET 10",
        reason="user offset",
        project_root=tmp_path,
    )

    assert backend.calls == ["SELECT id FROM orders ORDER BY id LIMIT 5 OFFSET 10"]


def test_raw_sql_trino_user_fetch_first_is_preserved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    md.register(
        TrinoSpec(
            name="trino_wh",
            host="trino.example",
            catalog="hive",
            user=md.env("TRINO_USER"),
        ),
        project_root=tmp_path,
    )
    backend = _RawSqlBackend({"FETCH FIRST 5 ROWS ONLY": _FakeCursor(["id"], [(1,)])})
    service = _RawSqlService(backend)

    monkeypatch.setattr(manage_mod, "DatasourceConnectionService", lambda _root: service)
    _patch_trino_timeout_to_noop(monkeypatch)

    md.raw_sql(
        ms.ref.datasource("trino_wh"),
        "SELECT id FROM orders ORDER BY id FETCH FIRST 5 ROWS ONLY",
        reason="user fetch first",
        project_root=tmp_path,
    )

    assert backend.calls == ["SELECT id FROM orders ORDER BY id FETCH FIRST 5 ROWS ONLY"]


def test_raw_sql_trino_cte_is_submitted_verbatim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    md.register(
        TrinoSpec(
            name="trino_wh",
            host="trino.example",
            catalog="hive",
            user=md.env("TRINO_USER"),
        ),
        project_root=tmp_path,
    )
    backend = _RawSqlBackend({"ORDER BY amount DESC": _FakeCursor(["id", "amount"], [(2, 20.0)])})
    service = _RawSqlService(backend)

    monkeypatch.setattr(manage_mod, "DatasourceConnectionService", lambda _root: service)
    _patch_trino_timeout_to_noop(monkeypatch)

    md.raw_sql(
        ms.ref.datasource("trino_wh"),
        "WITH recent AS (SELECT id, amount FROM orders WHERE amount > 0) "
        "SELECT id, amount FROM recent ORDER BY amount DESC",
        reason="top recent amounts",
        project_root=tmp_path,
    )

    assert backend.calls == [
        "WITH recent AS (SELECT id, amount FROM orders WHERE amount > 0) "
        "SELECT id, amount FROM recent ORDER BY amount DESC"
    ]


def test_raw_sql_trino_select_into_is_not_normalized_to_ctas(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    md.register(
        TrinoSpec(
            name="trino_wh",
            host="trino.example",
            catalog="hive",
            user=md.env("TRINO_USER"),
        ),
        project_root=tmp_path,
    )
    backend = _RawSqlBackend({"SELECT * INTO": _FakeCursor(["n"], [(0,)])})
    service = _RawSqlService(backend)

    monkeypatch.setattr(manage_mod, "DatasourceConnectionService", lambda _root: service)
    _patch_trino_timeout_to_noop(monkeypatch)

    result = md.raw_sql(
        ms.ref.datasource("trino_wh"),
        "SELECT * INTO new_t FROM orders",
        reason="attempt write via select into",
        project_root=tmp_path,
    )

    assert result.rows == ({"n": 0},)
    assert backend.calls


def test_raw_sql_retains_all_query_rows_and_sql_controls_size(tmp_path: Path) -> None:
    _register_raw_sql_ranking_fixture(tmp_path)
    complete = md.raw_sql(
        ms.ref.datasource("warehouse"),
        "SELECT id FROM events ORDER BY delta DESC",
        reason="ordered query",
        project_root=tmp_path,
    )
    assert [row["id"] for row in complete.rows] == [3, 5, 1, 4, 2]
    selected = md.raw_sql(
        ms.ref.datasource("warehouse"),
        "SELECT id FROM events ORDER BY delta DESC LIMIT 3",
        reason="explicit SQL limit",
        project_root=tmp_path,
    )
    assert [row["id"] for row in selected.rows] == [3, 5, 1]


def test_raw_sql_has_no_implicit_row_cap(tmp_path: Path) -> None:
    _register_raw_sql_fixture(tmp_path)
    result = md.raw_sql(
        ms.ref.datasource("warehouse"),
        "SELECT * FROM range(137)",
        reason="retain complete query result",
        project_root=tmp_path,
    )
    assert result.returned_row_count == 137
    assert len(result.to_pandas()) == 137


def test_raw_sql_result_display_prioritizes_data_and_terminal_boundary(tmp_path: Path) -> None:
    _register_raw_sql_fixture(tmp_path)
    result = md.raw_sql(
        ms.ref.datasource("warehouse"),
        "SELECT 1 AS ok",
        reason="display check",
        timeout_seconds=10,
        project_root=tmp_path,
    )
    assert result.timeout_seconds == 10
    assert result.duration_ms >= 0


def test_raw_sql_result_carries_duration_ms(tmp_path: Path) -> None:
    _register_raw_sql_fixture(tmp_path)
    result = md.raw_sql(
        ms.ref.datasource("warehouse"),
        "SELECT 1 AS ok",
        reason="duration check",
        project_root=tmp_path,
    )
    assert isinstance(result.duration_ms, int)
    assert result.duration_ms >= 0


def test_raw_sql_to_pandas_preserves_column_order_and_values(tmp_path: Path) -> None:
    _register_raw_sql_fixture(tmp_path)
    result = md.raw_sql(
        ms.ref.datasource("warehouse"),
        "SELECT id, amount FROM orders ORDER BY id",
        reason="to_pandas check",
        project_root=tmp_path,
    )
    df = result.to_pandas()
    assert list(df.columns) == ["id", "amount"]
    assert len(df) == 2
    assert df.iloc[0]["id"] == 1
    assert df.iloc[0]["amount"] == 10.0


def test_raw_sql_to_pandas_is_defensively_isolated(tmp_path: Path) -> None:
    _register_raw_sql_fixture(tmp_path)
    result = md.raw_sql(
        ms.ref.datasource("warehouse"),
        "SELECT id FROM orders ORDER BY id",
        reason="isolation check",
        project_root=tmp_path,
    )
    df = result.to_pandas()
    df.iloc[0, 0] = 999
    assert result.rows[0]["id"] == 1


def test_raw_sql_to_pandas_recursive_isolation_for_object_columns() -> None:

    result = RawSqlResult(
        _datasource=ref_factory.datasource("wh"),
        backend_type="duckdb",
        sql="SELECT data FROM tbl",
        reason="recursive isolation",
        columns=("data",),
        types={},
        rows=({"data": [1, 2, 3]},),
        returned_row_count=1,
        timeout_seconds=30,
        duration_ms=5,
        warnings=(),
    )
    df = result.to_pandas()
    assert df.iloc[0, 0] == [1, 2, 3]
    cell = df.iloc[0, 0]
    assert isinstance(cell, list)
    cell.append(999)
    assert result.rows[0]["data"] == [1, 2, 3]


def test_raw_sql_terminal_facts_render_in_contract_order(tmp_path: Path) -> None:
    _register_raw_sql_fixture(tmp_path)
    result = md.raw_sql(
        ms.ref.datasource("warehouse"),
        "SELECT id, amount FROM orders ORDER BY id",
        reason="inspect terminal result facts",
        project_root=tmp_path,
    )

    rendered = result.render()
    labels = (
        "RawSqlResult",
        "Rows:",
        "reason:",
        "columns:",
        "data:",
        "boundary:",
    )
    positions = tuple(rendered.index(label) for label in labels)
    assert positions == tuple(sorted(positions))


def test_raw_sql_error_includes_execution_context(tmp_path: Path) -> None:
    _register_raw_sql_fixture(tmp_path)
    with pytest.raises(DatasourceRawSqlError) as exc_info:
        md.raw_sql(
            ms.ref.datasource("warehouse"),
            "SELECT missing FROM orders",
            reason="query error",
            timeout_seconds=10,
            project_root=tmp_path,
        )
    err = exc_info.value
    assert err.effect_observed is not None
    assert err.effect_observed.query_executed is True
    assert err.location is not None
    assert "warehouse" in err.location
    assert err.repair is not None
    assert err.repair.kind == "inspect"


_RAW_SQL_CANARY = "raw-sql-injected-credential-canary"


def _trino_http_failure(cause: Exception) -> TrinoConnectionError:
    failure = TrinoConnectionError(f"failed to fetch: {cause}")
    failure.__context__ = cause
    return failure


@pytest.mark.parametrize(
    ("failure", "code", "kind", "target", "guidance"),
    (
        (
            TrinoUserError({"errorName": "MISSING_SCHEMA_NAME", "message": _RAW_SQL_CANARY}),
            "invalid_sql",
            "retry",
            "datasource.raw_sql",
            "catalog.schema.table",
        ),
        (
            TrinoUserError({"errorName": "COLUMN_NOT_FOUND", "message": _RAW_SQL_CANARY}),
            "invalid_sql",
            "inspect",
            "datasource.raw_sql",
            "SHOW COLUMNS",
        ),
        (
            TrinoUserError({"errorName": "SYNTAX_ERROR", "message": _RAW_SQL_CANARY}),
            "invalid_sql",
            "retry",
            "datasource.raw_sql",
            "position",
        ),
        (
            TrinoUserError({"errorName": "PERMISSION_DENIED", "message": _RAW_SQL_CANARY}),
            "permission_denied",
            "inspect",
            "datasource.raw_sql",
            "identity",
        ),
        (
            TrinoUserError({"errorName": "EXCEEDED_TIME_LIMIT", "message": _RAW_SQL_CANARY}),
            "timeout",
            "inspect",
            "datasource.raw_sql",
            "query cost",
        ),
        (
            _trino_http_failure(HttpConnectionError(_RAW_SQL_CANARY)),
            "connection_unavailable",
            "reconnect",
            "datasource.datasource_catalog.test",
            "connectivity",
        ),
        (
            _trino_http_failure(ReadTimeout(_RAW_SQL_CANARY)),
            "timeout",
            "inspect",
            "datasource.raw_sql",
            "HTTP request timeout",
        ),
        (
            _trino_http_failure(InvalidHeader(_RAW_SQL_CANARY)),
            "unknown",
            "inspect",
            "datasource.raw_sql",
            "native error",
        ),
        (
            RuntimeError(f"Unknown failure (PERMISSION_DENIED) {_RAW_SQL_CANARY}"),
            "unknown",
            "inspect",
            "datasource.raw_sql",
            "native error",
        ),
    ),
)
@pytest.mark.parametrize("injected", (False, True))
def test_raw_sql_repairs_use_native_failure_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
    code: str,
    kind: str,
    target: str,
    guidance: str,
    injected: bool,
) -> None:
    md.register(
        TrinoSpec(
            name="warehouse", host="trino.example", catalog="hive", user=md.env("TRINO_USER")
        ),
        project_root=tmp_path,
    )

    class FailingBackend(_RawSqlBackend):
        @override
        def raw_sql(self, sql: str) -> _FakeCursor:
            self.calls.append(sql)
            raise failure

    backend = FailingBackend({})
    if injected:
        remember_injected(backend, (md.SecretValue(_RAW_SQL_CANARY),))
    service = _RawSqlService(backend)
    monkeypatch.setattr(
        "marivo.datasource.inspection.raw_sql.DatasourceConnectionService", lambda _root: service
    )
    _patch_trino_timeout_to_noop(monkeypatch)

    with pytest.raises(DatasourceRawSqlError) as caught:
        md.raw_sql(
            ms.ref.datasource("warehouse"),
            "SELECT col FROM orders",
            reason="verify driver failure",
            project_root=tmp_path,
        )
    error = caught.value
    assert backend.calls == ["SELECT col FROM orders"]
    assert error.effect_observed is not None and error.effect_observed.query_executed
    assert error.code == code
    assert error.repair is not None and error.repair.kind == kind
    assert error.repair.help_target.display == target
    assert guidance in error.repair.action
    render_help_text(target)
    assert error.received is not None and type(failure).__name__ in error.received
    if isinstance(failure, TrinoUserError):
        assert f"name={failure.error_name}" in error.received
    if injected:
        assert "<redacted>" in error.received
        assert _RAW_SQL_CANARY not in "".join(format_exception(error))


def test_raw_sql_logs_native_statement_consumption_and_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    _register_raw_sql_fixture(tmp_path)
    with native_audit(monkeypatch, "duckdb") as audit:
        result = md.raw_sql(
            ms.ref.datasource("warehouse"),
            "SELECT ';' AS marker",
            reason="diagnose native SQL",
            project_root=tmp_path,
        )
    submitted, completed = [
        r for r in execution_records(tmp_path) if r.get("purpose") == "datasource.raw_sql"
    ]
    native = [item for item in audit.submissions if item.category == "raw_sql_terminal"]
    assert len(native) == 1 and submitted["sql"] == native[0].sql == result.sql
    assert completed["state"] == "succeeded" and completed["consumed_rows"] == 1
    with pytest.raises(DatasourceRawSqlError):
        md.raw_sql(
            ms.ref.datasource("warehouse"),
            "SELECT missing_column FROM orders",
            reason="diagnose failure",
            project_root=tmp_path,
        )
    records = [r for r in execution_records(tmp_path) if r.get("purpose") == "datasource.raw_sql"]
    assert records[-2]["sql"] == "SELECT missing_column FROM orders"
    assert records[-1]["state"] == "failed" and records[-1]["error_type"] == "BinderException"


def test_connectivity_worker_preserves_explicit_root_and_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    _register_raw_sql_fixture(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    result = probe_no_persist("warehouse", project_root=tmp_path)
    assert result.ok
    submitted, completed = [
        r for r in execution_records(tmp_path) if r.get("purpose") == "datasource.connectivity"
    ]
    assert submitted["datasource"] == completed["datasource"] == "warehouse"
    assert completed["state"] == "succeeded" and completed["consumed_rows"] == 1


def test_raw_sql_requires_reason_before_connecting(tmp_path: Path) -> None:
    _register_raw_sql_fixture(tmp_path)

    with pytest.raises(DatasourceFieldInvalidError) as error:
        md.raw_sql(ms.ref.datasource("warehouse"), "SELECT 1", reason="", project_root=tmp_path)
    assert error.value.effect_observed is not None
    assert error.value.effect_observed.query_executed is False
    assert error.value.repair is not None
    assert error.value.repair.help_target.canonical_id == "raw_sql"
    assert "reason" in error.value.repair.action


def test_raw_sql_rejects_empty_sql_with_own_repair(tmp_path: Path) -> None:
    with pytest.raises(DatasourceFieldInvalidError) as error:
        md.raw_sql(ms.ref.datasource("warehouse"), "", reason="inspect", project_root=tmp_path)
    assert error.value.repair is not None
    assert "SQL" in error.value.repair.action


def test_raw_sql_result_cannot_reenter_typed_analysis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _register_raw_sql_fixture(tmp_path)
    result = md.raw_sql(
        ms.ref.datasource("warehouse"),
        "SELECT id, amount FROM orders ORDER BY id",
        reason="verify terminal result cannot reenter typed analysis",
        project_root=tmp_path,
    )

    monkeypatch.chdir(tmp_path)
    session = mv.session.get_or_create("raw-sql-terminal", timezone="UTC")
    with pytest.raises(AnalysisError):
        session.observe({"raw": result})  # type: ignore[dict-item]  # Terminal results are invalid analysis inputs.

    datasource = store.load_one("warehouse", project_root=tmp_path)
    assert datasource is not None
    with (
        open_source_session(provider_for("duckdb"), datasource) as source_session,
        pytest.raises(DatasourceSourceCapabilityError),
    ):
        source_session.bind(result, source_identity="raw-sql-terminal")  # type: ignore[arg-type]  # Reject a terminal result.
    assert not hasattr(result, "contract")
    assert not hasattr(result, "execute")


def test_raw_sql_result_rejects_returned_row_count_drift() -> None:

    with pytest.raises(ValueError):
        RawSqlResult(
            _datasource=ref_factory.datasource("wh"),
            backend_type="duckdb",
            sql="SELECT ok",
            reason="validate bounded result count",
            columns=("ok",),
            types={"ok": "int64"},
            rows=({"ok": 1},),
            returned_row_count=2,
            timeout_seconds=30,
            duration_ms=5,
            warnings=(),
        )
