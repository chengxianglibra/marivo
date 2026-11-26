"""Public SQL submission ownership and native-driver witnesses."""

from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pytest

import marivo.analysis as mv
import marivo.datasource as md
import marivo.semantic as ms
from marivo._kernel import execution_log as _execution_log
from marivo.datasource.credentials.secrets import LocalPlaintextCache
from marivo.datasource.errors import DatasourceFieldInvalidError
from marivo.datasource.ir import TableSourceIR
from marivo.datasource.runtime.adapters import SourceSession
from marivo.datasource.runtime.read_types import CompiledRead, PhysicalRequirement
from marivo.datasource.store.authoring import MySQLSpec, PostgresSpec
from marivo.semantic.reader import SemanticProject
from tests.datasource.driver_audit import native_audit
from tests.datasource.source_cases import ROWS, Case, source_case, source_params
from tests.shared_fixtures import datasource_arguments_source
from tests.support.execution_logs import execution_records


@pytest.mark.parametrize(
    "backend,profile",
    source_params((("postgres", "table"), ("mysql", "innodb-table"), ("mysql", "mariadb"))),
    ids=("postgres", "mysql", "mariadb"),
)
def test_bounded_raw_sql_retains_the_query_prefix_on_native_drivers(
    backend: str,
    profile: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    semantic_project_factory: Callable[[dict[str, str]], SemanticProject],
) -> None:
    with source_case(backend, profile, tmp_path, monkeypatch) as case:
        assert isinstance(case.source, TableSourceIR)
        arguments = {
            **case.session.datasource.fields,
            **{key: md.env(value) for key, value in case.session.datasource.env_refs.items()},
        }
        monkeypatch.setenv("MARIVO_BOUNDED_SQL_READER", str(arguments.pop("user")))
        arguments["user"] = md.env("MARIVO_BOUNDED_SQL_READER")
        semantic_project_factory(
            {
                "datasources/warehouse.py": "import marivo.datasource as md\n"
                + f"md.{backend}(name='warehouse',"
                + datasource_arguments_source(arguments)
                + ")\n",
            }
        )
        source = ms.ref.datasource("warehouse")
        table = case.source.table
        if case.source.database is not None:
            table = f"{case.source.database}.{table}"
        naming = ", current_query() AS submitted_text" if backend == "postgres" else ""
        query = f" /* native bounded retrieval */ SELECT id, tenant{naming} FROM {table}"
        order = " ORDER BY tenant, id, revision  "
        expected = [(10, "a"), (11, "a"), (11, "b")]
        for predicate, budget, rows, truncated in (
            (" WHERE 1=0", 2, [], False),
            (" WHERE tenant='a'", 2, expected[:2], False),
            ("", 2, expected[:2], True),
            ("", 1, expected[:1], True),
        ):
            statement = query + predicate + order
            result = md.raw_sql(
                source,
                statement,
                reason="validate native bounded retrieval",
                max_rows=budget,
                project_root=tmp_path,
            )
            assert result.sql == statement
            assert result.columns[:2] == ("id", "tenant")
            assert set(result.types) == set(result.columns)
            assert list(result.to_pandas().itertuples(index=False, name=None)) == [
                (*row, statement) if backend == "postgres" else row for row in rows
            ]
            assert result.returned_row_count == len(rows)
            assert result.truncated is truncated
        complete = md.raw_sql(
            source,
            query + order,
            reason="validate legacy raw SQL",
            project_root=tmp_path,
        )
        assert [(row["id"], row["tenant"]) for row in complete.rows] == expected
        assert complete.truncated is False
        completed = [
            event["consumed_rows"]
            for event in execution_records(tmp_path)
            if event["event"] == "query.completed" and event.get("purpose") == "datasource.raw_sql"
        ]
        assert completed == [0, 2, 3, 2, 3]

        for predicate in ("", " WHERE 1=0"):
            with pytest.raises(
                DatasourceFieldInvalidError, match="duplicate column labels"
            ) as caught:
                md.raw_sql(
                    source,
                    "SELECT 1 AS label, 7 AS label" + predicate,
                    reason="validate duplicate labels",
                    max_rows=1,
                    project_root=tmp_path,
                )
            assert caught.value.effect_observed is not None
            assert caught.value.effect_observed.query_executed is True
        legacy_duplicate = md.raw_sql(
            source,
            "SELECT 1 AS label, 7 AS label",
            reason="validate legacy duplicate labels",
            project_root=tmp_path,
        )
        assert legacy_duplicate.columns == ("label", "label")
        assert legacy_duplicate.rows == ({"label": 7},)
        _check_encoding_preflight(backend, case, tmp_path, monkeypatch)


def _check_encoding_preflight(
    backend: str, case: Case, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "native-encoding"
    root.mkdir()
    physical = case.session.datasource
    host = str(physical.fields["host"])
    database = str(physical.fields["database"])
    port = physical.fields["port"]
    assert isinstance(port, int)
    user = md.env("MARIVO_BOUNDED_SQL_READER")
    password = md.env(physical.env_refs["password"])
    spec: MySQLSpec | PostgresSpec
    if backend == "postgres":
        monkeypatch.setenv("PGCLIENTENCODING", "LATIN1")
        spec = PostgresSpec(
            name="warehouse", host=host, port=port, database=database, user=user, password=password
        )
    else:
        spec = MySQLSpec(
            name="warehouse",
            host=host,
            port=port,
            database=database,
            user=user,
            password=password,
            extra={"charset": "latin1"},
        )
    md.register(spec, project_root=root)
    source = ms.ref.datasource("warehouse")
    with pytest.raises(DatasourceFieldInvalidError, match="cannot be encoded") as caught:
        md.raw_sql(
            source,
            "SELECT '仓' AS accent",
            reason="validate native encoding",
            max_rows=1,
            project_root=root,
        )
    assert caught.value.effect_observed is not None
    assert caught.value.effect_observed.query_executed is False
    assert not any(
        event.get("purpose") == "datasource.raw_sql" for event in execution_records(root)
    )
    result = md.raw_sql(
        source,
        "SELECT 'é' AS accent",
        reason="validate supported native characters",
        max_rows=1,
        project_root=root,
    )
    assert result.rows == ({"accent": "é"},)


def test_scoped_http_provider_sql_audit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _execution_log.scope(tmp_path), native_audit(monkeypatch, "duckdb") as audit:
        with source_case("duckdb", "http-json-auth", tmp_path, monkeypatch) as case:
            bound = case.session.bind(
                case.source, source_identity="sql_ownership.http_source", source_params=case.params
            )
            qualified = case.session.qualify(
                bound, PhysicalRequirement("sql_ownership.http_source", 1, frozenset({"scan"}))
            )
            read = case.session.compile(
                qualified,
                bound.relation,
                purpose="sql_ownership.http_source",
                expected_schema=bound.relation.schema().to_pyarrow(),
            )
            rows = len(case.session.execute(read))
            assert rows == len(ROWS)
            assert any(
                item.category == "provider" and item.purpose == "datasource.credentials"
                for item in audit.submissions
            )
            assert any(
                r.get("purpose") == "datasource.credentials" for r in execution_records(tmp_path)
            )
            environment = case.environment
        audit.save(
            "sql-native-duckdb-http-auth",
            environment,
            {"scoped_credentials": True, "credentials_absent_from_sql": True},
        )


@pytest.mark.parametrize(
    "backend", source_params(("duckdb", "postgres", "mysql", "trino", "clickhouse"))
)
def test_public_sql_owner_audit(
    backend: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    semantic_project_factory: Callable[[dict[str, str]], SemanticProject],
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MARIVO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(
        LocalPlaintextCache,
        "default",
        classmethod(lambda cls: LocalPlaintextCache(tmp_path / "secrets.toml")),
    )
    profile = {"trino": "iceberg", "clickhouse": "mergetree"}.get(backend, "table")
    with native_audit(monkeypatch, backend) as audit:
        with source_case(backend, profile, tmp_path, monkeypatch) as case:
            assert isinstance(case.source, TableSourceIR)
            arguments = {
                **case.session.datasource.fields,
                **{key: md.env(value) for key, value in case.session.datasource.env_refs.items()},
            }
            if isinstance(arguments.get("user"), str):
                monkeypatch.setenv("MARIVO_SQL_OWNER_READER", str(arguments.pop("user")))
                arguments["user"] = md.env("MARIVO_SQL_OWNER_READER")
            semantic_project_factory(
                {
                    "datasources/warehouse.py": "import marivo.datasource as md\n"
                    + f"md.{backend}(name='warehouse',"
                    + datasource_arguments_source(arguments)
                    + ")\n",
                    "sales/_domain.py": "import marivo.semantic as ms\nms.domain(name='sales',owner='R9',default=True)\n",
                    "sales/models.py": "import marivo.datasource as md\nimport marivo.semantic as ms\n"
                    + f"ms.entity(name='facts',datasource=ms.ref.datasource('warehouse'),source=md.table({case.source.table!r},database={case.source.database!r}),primary_key=['tenant','id','revision'])\n",
                }
            )
            reference = ms.ref.datasource("warehouse")
            connection = md.load().test(reference, timeout_seconds=5)
            if not connection.ok:
                connection.show()
            assert connection.ok
            inspection = md.inspect(
                reference, md.table(case.source.table, database=case.source.database)
            )
            assert {column.name for column in inspection.schema} == set(ROWS[0])
            governed: list[tuple[str, str]] = []
            source_execute = SourceSession.execute

            def observe(source: SourceSession, read: CompiledRead) -> pd.DataFrame:
                result = source_execute(source, read)
                governed.append((read.purpose, read.sql))
                return result

            monkeypatch.setattr(SourceSession, "execute", observe)
            session = mv.session.get_or_create("sql_ownership-sql-owner", timezone="UTC")
            facts = session.catalog.get("entity:sales.facts")
            assert facts.kind == "entity"
            result = session.observe({"rows": facts.count()}).compute()
            assert result.to_pandas()["rows"].tolist() == [len(ROWS)]
            statement = "SELECT 7 AS marker"
            terminal = md.raw_sql(
                reference,
                statement,
                reason="R9.5 native terminal submission audit",
                timeout_seconds=5,
                project_root=tmp_path,
            )
            assert terminal.rows == ({"marker": 7},)
            assert terminal.sql == statement and terminal.returned_row_count == 1
            categories = {item.category for item in audit.submissions}
            assert {
                "provider",
                "raw_sql_terminal",
                "store",
                "ibis_metadata_preparation",
            } <= categories
            terminal_reads = [
                item for item in audit.submissions if item.category == "raw_sql_terminal"
            ]
            assert len(terminal_reads) == 1 and terminal_reads[0].sql == statement
            assert all(item.purpose for item in audit.submissions if item.category == "provider")
            logged = [r for r in execution_records(tmp_path) if r["event"] == "query.submitted"]
            assert any(purpose.startswith(("analysis.", "query.")) for purpose, _ in governed)
            native_governed = [
                item
                for item in audit.submissions
                if item.category == "governed_ibis"
                and item.owner == "SourceSession.execute"
                and item.state == "succeeded"
            ]
            assert Counter(governed) == Counter(
                (item.purpose, item.sql) for item in native_governed
            )
            assert Counter(governed) == Counter(
                (str(r["purpose"]), str(r["sql"]))
                for r in logged
                if str(r.get("purpose", "")).startswith(("analysis.", "query."))
            )
            completed = [r for r in execution_records(tmp_path) if r["event"] == "query.completed"]
            assert {r["query_id"] for r in logged} == {r["query_id"] for r in completed}
            environment = {**case.environment, "profile": profile}
        audit.save(
            "sql-native-" + backend,
            environment,
            {
                "public_probe": True,
                "public_metadata": True,
                "governed_row_count": len(ROWS),
                "terminal_original_text": statement,
                "store_connection_identity": True,
                "resources_released": True,
                "business_methods_replayed": False,
            },
        )
