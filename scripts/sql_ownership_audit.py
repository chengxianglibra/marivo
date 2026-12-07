"""Audit every product Python module against the SQL ownership SQL ownership boundary.

This is a static inventory, not driver execution evidence. SQL text clues never
grant submission authority. Only exact function and call identities below do.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from typing_extensions import override

Json: TypeAlias = bool | int | str | list["Json"] | dict[str, "Json"] | None
ROOT = Path(__file__).resolve().parents[1]
RETIRED_MODULES = frozenset(
    {
        "duckdb_execution",
        "postgres_execution",
        "mysql_execution",
        "sqlite_execution",
        "trino_execution",
        "clickhouse_execution",
        "scalar_sql_execution",
        "dataset_execution",
        "source_stage",
        "source_preparation",
        "local_stage",
        "validation",
        "graph_dataset",
        "graph_preparation",
        "graph_publication",
        "graph_relation",
        "graph_storage",
        "graph_store",
        "graph_attribution",
        "graph_display",
        "graph_reference",
        "statistical_execution",
        "runs_execution",
        "deviation_execution",
        "graph_members",
        "graph_observation",
        "graph_composition",
        "graph_fields",
        "graph_findings",
        "graph_protocol",
        "graph_snapshot",
        "graph_value_tables",
        "graph_spearman_execution",
        "fit_state",
        "business_coverage",
        "statistical_findings",
        "submissions",
    }
)
SUBMIT_NAMES = frozenset(
    {
        "execute",
        "executemany",
        "executescript",
        "raw_sql",
        "sql",
        "query",
        "command",
        "query_rows_stream",
        "raw_stream",
        "send_query_params",
    }
)
ALIAS_NAMES = SUBMIT_NAMES | {"compile", "to_sql", "statement", "parse_one", "parse_sql"}
SQL_TEXT = re.compile(
    r"\A\s*(?:SELECT\b|WITH\b|INSERT\b|UPDATE\b|DELETE\b|CREATE\b|DROP\b|ALTER\b|"
    r"PRAGMA\b|SET\b|SHOW\b|DESCRIBE\b|BEGIN\b|COMMIT\b|ROLLBACK\b)"
)


@dataclass(frozen=True)
class Owner:
    category: str
    justification: str


Manifest: TypeAlias = dict[tuple[str, str, str], Owner]


def _manifest() -> Manifest:
    result: Manifest = {}

    def add(path: str, symbols: tuple[str, ...], calls: tuple[str, ...], owner: Owner) -> None:
        for symbol in symbols:
            for call in calls:
                result[(f"marivo/{path}.py", symbol, call)] = owner

    store = Owner(
        "store_sqlite_persistence",
        "SessionStore-owned SQLite connection and schema transactions; no datasource reads or algorithms.",
    )
    add(
        "analysis/materialization/store",
        (
            "_enable_wal",
            "_rows",
            "SessionStore._connection",
            "SessionStore._initialize",
            "SessionStore._read",
            "SessionStore._write",
            "SessionStore.create_session",
            "SessionStore.discharge",
            "SessionStore.reserve",
            "SessionStore._delete_resources",
            "SessionStore.fail",
        ),
        ("conn.execute",),
        store,
    )
    add("analysis/materialization/store", ("SessionStore._initialize",), ("read.execute",), store)
    add(
        "analysis/materialization/terminal_store",
        ("admit",),
        ("conn.execute",),
        store,
    )
    add(
        "analysis/materialization/terminal_store",
        ("publish",),
        ("conn.execute",),
        store,
    )
    add(
        "telemetry/sanitizer",
        ("_session_creation_attributes",),
        ("connection.execute",),
        Owner(
            "store_sqlite_persistence",
            "Read-only current-generation SessionStore connection reads the owned sessions question.",
        ),
    )

    governed = Owner(
        "ibis_governed_read_check_probe",
        "Selected SourceSession or its connectivity probe executes the unchanged Ibis expression through the backend.",
    )
    add(
        "datasource/runtime/session_factory",
        ("probe_backend",),
        ("backend.execute",),
        governed,
    )
    add(
        "datasource/runtime/adapters",
        ("SourceSession.execute",),
        ("self._backend.execute",),
        governed,
    )
    add(
        "datasource/engines/_mysql_backend",
        ("read_issued_query",),
        ("backend.raw_sql",),
        Owner(
            "ibis_governed_read_check_probe",
            "The selected SourceSession submits only its unchanged issued proof.sql on its owned MySQL connection, preserving exact cursor values before pandas conversion.",
        ),
    )
    add(
        "datasource/runtime/adapters",
        ("SourceSession.collect_bounded",),
        ("self.execute",),
        governed,
    )
    add(
        "analysis/materialization/graph_source_execution",
        ("read_stage",),
        ("source.execute",),
        governed,
    )
    compile_owner = Owner(
        "ibis_compilation",
        "Ibis expression compilation is inventoried separately from driver submission.",
    )
    add(
        "datasource/runtime/session_factory",
        ("probe_backend",),
        ("backend.compile",),
        compile_owner,
    )
    add(
        "datasource/runtime/adapters",
        ("SourceSession._compile_read",),
        ("self._backend.compile",),
        compile_owner,
    )
    add(
        "datasource/runtime/adapters",
        ("SourceSession.collect_bounded",),
        ("self.compile",),
        compile_owner,
    )
    trino_metadata = Owner(
        "ibis_metadata_preparation",
        "The Trino table binding reads only the named table's column metadata and restores ordinal order before constructing the Ibis schema.",
    )
    add(
        "datasource/engines/trino",
        ("<module>",),
        ("sqlglot", "sqlglot.expressions"),
        trino_metadata,
    )
    add(
        "datasource/engines/trino",
        ("_get_table_schema",),
        ("backend.raw_sql", "sge.table_().sql"),
        trino_metadata,
    )
    mysql_metadata = Owner(
        "ibis_metadata_preparation",
        "The private PyMySQL backend reuses the Ibis MySQL compiler and quotes the named physical table for DESCRIBE; UTC initialization is fixed reader setup.",
    )
    add(
        "datasource/engines/_mysql_backend",
        ("<module>",),
        (
            "sqlglot.expressions",
            "ibis.backends.sql.compilers.mysql",
            "ibis.backends.sql.compilers.mysql.compiler",
        ),
        mysql_metadata,
    )
    add(
        "datasource/engines/_mysql_backend",
        ("MySQLBackend._post_connect", "MySQLBackend.get_schema"),
        ("cursor.execute",),
        mysql_metadata,
    )
    add(
        "datasource/engines/_mysql_backend",
        ("MySQLBackend.get_schema",),
        ("sge.Describe().sql",),
        mysql_metadata,
    )
    mysql_transport = Owner(
        "native_mysql_transport",
        "PyMySQL transports unchanged issued Ibis reads, registered provider statements or terminal caller SQL on the existing owned connection; this adapter grants no independent caller authority.",
    )
    add(
        "datasource/engines/_mysql_backend",
        ("MySQLBackend.raw_sql",),
        ("cursor.execute",),
        mysql_transport,
    )
    add(
        "datasource/engines/_mysql_backend",
        ("MySQLBackend._safe_raw_sql",),
        ("self.raw_sql",),
        mysql_transport,
    )
    add(
        "analysis/materialization/graph_source_execution",
        ("read_stage", "qualify_query_sources"),
        ("source.compile",),
        compile_owner,
    )
    timezone_inspection = Owner(
        "non_submit_timezone_inspection",
        "Inspect a copy of actual Ibis MySQL SQL for required literal CONVERT_TZ zones; grouping references are preserved and issued SQL is unchanged.",
    )
    add(
        "datasource/engines/mysql_query",
        ("<module>",),
        (
            "sqlglot",
            "sqlglot.expressions",
            "sqlglot.optimizer.pushdown_projections",
            "sqlglot.optimizer.pushdown_projections.pushdown_projections",
        ),
        timezone_inspection,
    )
    add(
        "datasource/engines/mysql_query",
        ("source_timezones",),
        ("sqlglot.parse_one",),
        timezone_inspection,
    )
    add(
        "analysis/materialization/graph_preflight",
        ("bind_entity_output",),
        ("source.compile",),
        compile_owner,
    )
    temporal_inspection = Owner(
        "non_submit_temporal_capability_inspection",
        "Inspect final Ibis SQL for parsers unavailable on the connected ClickHouse version; issued SQL is unchanged and inspection grants no submission authority.",
    )
    add(
        "datasource/engines/clickhouse_query",
        ("<module>",),
        ("sqlglot", "sqlglot.expressions"),
        temporal_inspection,
    )
    add(
        "datasource/engines/clickhouse_query",
        ("validate_temporal_parsers",),
        ("sqlglot.parse_one", "sqlglot.parse_one().find_all"),
        temporal_inspection,
    )
    native_aggregates = Owner(
        "ibis_compilation",
        "Instance-scoped aggregate/calendar mappings and statement-scoped Distributed GLOBAL IN/JOIN visitors inherit Ibis relational compilation; only SourceSession submits the resulting SQL, with no compiled-text rewrite authority.",
    )
    add(
        "datasource/engines/_aggregate_compilers",
        ("<module>",),
        (
            "sqlglot",
            "sqlglot.expressions",
            "ibis.backends.sql.compilers.duckdb",
            "ibis.backends.sql.compilers.duckdb.DuckDBCompiler",
            "ibis.backends.sql.compilers.clickhouse",
            "ibis.backends.sql.compilers.clickhouse.ClickHouseCompiler",
            "ibis.backends.sql.compilers.mysql",
            "ibis.backends.sql.compilers.mysql.MySQLCompiler",
            "ibis.backends.sql.compilers.postgres",
            "ibis.backends.sql.compilers.postgres.PostgresCompiler",
            "ibis.backends.sql.compilers.trino",
            "ibis.backends.sql.compilers.trino.TrinoCompiler",
        ),
        native_aggregates,
    )
    add(
        "datasource/engines/_aggregate_compilers",
        ("_DuckDBCompiler.to_sqlglot",),
        ("super().to_sqlglot",),
        Owner(
            "ibis_compilation",
            "SourceSession-scoped DuckDB memo delegates exact expressions to the inherited Ibis compiler and returns isolated AST copies; it grants no SQL rewrite or submission authority.",
        ),
    )
    add(
        "datasource/engines/_aggregate_compilers",
        ("compile_distributed_query",),
        ("_DistributedClickHouseCompiler().to_sqlglot", "query.sql"),
        native_aggregates,
    )
    add(
        "datasource/engines/_aggregate_compilers",
        ("_MySQLCompiler",),
        ("_MySQLCompiler",),
        native_aggregates,
    )
    add(
        "datasource/engines/_aggregate_compilers",
        ("configure_aggregate_compiler",),
        ("backend.compiler",),
        native_aggregates,
    )

    calendar_compilation = Owner(
        "ibis_compilation",
        "Private typed calendar operations build SQL ASTs from fixed templates and encoded literals before Ibis compilation; only SourceSession submits the compiled read.",
    )
    add(
        "datasource/engines/calendar_relations",
        ("<module>",),
        ("sqlglot", "sqlglot.expressions"),
        calendar_compilation,
    )
    add(
        "datasource/engines/calendar_relations",
        ("compile_calendar_data", "_mysql_calendar_data"),
        ("sge.Literal.string().sql", "sge.to_identifier().sql", "sqlglot.parse_one"),
        calendar_compilation,
    )
    add(
        "datasource/engines/calendar_relations",
        ("compile_calendar_range",),
        ("sqlglot.parse_one",),
        calendar_compilation,
    )
    add(
        "datasource/engines/calendar_relations",
        ("_clickhouse_calendar_data",),
        (
            "ClickHouseType.from_ibis().sql",
            "sge.to_identifier().sql",
            "sge.Literal.string().sql",
            "sqlglot.parse_one",
        ),
        calendar_compilation,
    )

    provider = Owner(
        "approved_provider_statement",
        "Closed provider statement registry validates backend, purpose and parameters; fixed templates have independent snapshots.",
    )
    add(
        "datasource/engines/statements",
        ("execute_provider_statement",),
        ("backend.raw_sql", "render_provider_statement"),
        provider,
    )
    add("datasource/engines/statements", ("render_provider_statement",), ("re.sub",), provider)
    for backend in ("duckdb", "postgres", "mysql", "trino", "clickhouse"):
        add(f"datasource/engines/{backend}", ("<module>",), ("ProviderStatement",), provider)
    terminal_raw_sql = Owner(
        "terminal_user_raw_sql",
        "Public md.raw_sql submits the original caller SQL through an owned connection. The optional read budget selects a bounded native transport.",
    )
    add(
        "datasource/inspection/raw_sql",
        ("_read_unbounded_raw_sql",),
        ("backend.raw_sql",),
        terminal_raw_sql,
    )
    add(
        "datasource/engines/_postgres_raw_sql",
        ("read_bounded_raw_sql",),
        ("native.send_query_params",),
        terminal_raw_sql,
    )
    add(
        "datasource/engines/_mysql_backend",
        ("MySQLBackend.read_bounded_raw_sql",),
        ("cursor.execute",),
        terminal_raw_sql,
    )
    add(
        "datasource/engines/_trino_bounded",
        ("_Statement.run",),
        ("self.transport.send",),
        terminal_raw_sql,
    )
    add(
        "datasource/engines/_clickhouse_raw_sql",
        ("read_bounded_raw_sql",),
        ("client.raw_stream",),
        terminal_raw_sql,
    )

    add(
        "datasource/engines/trino",
        ("_trino_table_comment_from_show_create",),
        ("match.group().replace",),
        Owner(
            "non_submit_metadata_decode",
            "Decode an escaped comment from the approved SHOW CREATE TABLE result; never rewrite submitted SQL.",
        ),
    )
    return result


MANIFEST = _manifest()


@dataclass(frozen=True)
class Record:
    path: str
    line: int
    symbol: str
    surface: str
    call: str
    category: str
    justification: str
    failed: bool = False
    text_sha256: str | None = None

    def json(self) -> dict[str, Json]:
        return {
            "path": self.path,
            "line": self.line,
            "symbol": self.symbol,
            "surface": self.surface,
            "call": self.call,
            "category": self.category,
            "owner_justification": self.justification,
            "failed": self.failed,
            "text_sha256": self.text_sha256,
        }


@dataclass(frozen=True)
class Report:
    scanned_files: tuple[str, ...]
    source_digests: tuple[tuple[str, str], ...]
    records: tuple[Record, ...]

    @property
    def failures(self) -> tuple[Record, ...]:
        return tuple(record for record in self.records if record.failed)

    def json(self) -> dict[str, Json]:
        manifest: list[Json] = [
            {
                "path": path,
                "symbol": symbol,
                "call": call,
                "category": owner.category,
                "owner_justification": owner.justification,
            }
            for (path, symbol, call), owner in sorted(MANIFEST.items())
        ]
        return {
            "schema": "marivo.r95.sql-audit.v1",
            "evidence_kind": "static_ast_inventory",
            "scope": "all marivo/**/*.py",
            "scanned_files": list(self.scanned_files),
            "source_sha256": dict(self.source_digests),
            "manifest": manifest,
            "manifest_sha256": hashlib.sha256(
                json.dumps(manifest, sort_keys=True).encode()
            ).hexdigest(),
            "retired_entries": [
                f"marivo/analysis/materialization/{name}.py" for name in sorted(RETIRED_MODULES)
            ],
            "records": [record.json() for record in self.records],
            "failures": [record.json() for record in self.failures],
            "status": "failed" if self.failures else "passed",
        }


def _identity(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_identity(node.value)}.{node.attr}"
    if isinstance(node, ast.Call):
        if (
            isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
        ):
            return f"{_identity(node.args[0])}.{node.args[1].value}"
        return f"{_identity(node.func)}()"
    return ast.unparse(node)


class _Scanner(ast.NodeVisitor):
    def __init__(self, path: str) -> None:
        self.path = path
        self.scopes: list[str] = []
        self.aliases: list[dict[str, str]] = [{}]
        self.sql_values: list[set[str]] = [set()]
        self.records: list[Record] = []

    @property
    def symbol(self) -> str:
        return ".".join(self.scopes) or "<module>"

    def _record(self, node: ast.expr | ast.stmt, surface: str, call: str) -> None:
        owner = MANIFEST.get((self.path, self.symbol, call))
        if owner is not None and owner.category == "non_sql_typed_execution":
            surface = "typed_execution"
        self.records.append(
            Record(
                self.path,
                node.lineno,
                self.symbol,
                surface,
                call,
                owner.category if owner else "unclassified",
                owner.justification
                if owner
                else "No approved exact function/call owner; resolve before acceptance.",
                failed=owner is None,
            )
        )

    def _call(self, node: ast.AST) -> str:
        value = _identity(node)
        for aliases in reversed(self.aliases):
            if value in aliases:
                return aliases[value]
            for alias, original in aliases.items():
                if value.startswith(alias + "."):
                    return original + value[len(alias) :]
        return value

    def _sql(self, node: ast.AST) -> bool:
        for child in ast.walk(node):
            if (
                isinstance(child, ast.Constant)
                and isinstance(child.value, str)
                and SQL_TEXT.match(child.value)
            ):
                return True
            if isinstance(child, ast.Name) and (
                child.id == "sql"
                or child.id.endswith("_sql")
                or any(child.id in values for values in self.sql_values)
            ):
                return True
            if isinstance(child, ast.Attribute) and child.attr in {"sql", "template"}:
                return True
            if (
                isinstance(child, ast.Call)
                and self._call(child.func) != "re.compile"
                and self._call(child.func).rsplit(".", 1)[-1] in {"compile", "to_sql"}
            ):
                return True
        return False

    @override
    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.scopes.append(node.name)
        if any(
            "sqlglot" in _identity(base).lower() or "sqlcompiler" in _identity(base).lower()
            for base in node.bases
        ):
            self._record(node, "sql_ast_compiler_class", node.name)
        self.generic_visit(node)
        self.scopes.pop()

    @override
    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.scopes.append(node.name)
        self.aliases.append({})
        self.sql_values.append(set())
        if node.name == "statement" or (
            node.name.startswith("visit_")
            and any("sql" in _identity(base).lower() for base in node.decorator_list)
        ):
            self._record(node, "legacy_statement_or_compiler_hook", node.name)
        self.generic_visit(node)
        self.sql_values.pop()
        self.aliases.pop()
        self.scopes.pop()

    @override
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.visit_FunctionDef(node)

    @override
    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self._bind(node, target, node.value)
        self.generic_visit(node)

    @override
    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is not None:
            self._bind(node, node.target, node.value)
        self.generic_visit(node)

    def _bind(self, node: ast.Assign | ast.AnnAssign, target: ast.AST, value: ast.AST) -> None:
        if isinstance(target, ast.Name):
            identity = self._call(value)
            if identity.rsplit(".", 1)[-1] in ALIAS_NAMES:
                self.aliases[-1][target.id] = identity
            if self._sql(value):
                self.sql_values[-1].add(target.id)
        if isinstance(target, ast.Attribute) and (
            target.attr.startswith("visit_") or "compiler" in _identity(target).lower()
        ):
            self._record(node, "compiler_patch", _identity(target))

    @override
    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        if self._sql(node.target):
            self._record(node, "sql_text_rewrite", _identity(node.target))
        self.generic_visit(node)

    @override
    def visit_Import(self, node: ast.Import) -> None:
        for name in node.names:
            self._import(node, name.name)
            if name.asname is not None and name.name in {"re", "ibis", "sqlglot"}:
                self.aliases[-1][name.asname] = name.name

    @override
    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        self._import(node, module)
        for name in node.names:
            self._import(node, f"{module}.{name.name}")
            if name.name in ALIAS_NAMES:
                self.aliases[-1][name.asname or name.name] = f"{module}.{name.name}"

    def _import(self, node: ast.Import | ast.ImportFrom, name: str) -> None:
        if name.startswith("sqlglot") or (".compiler" in name and name.startswith("ibis.backends")):
            self._record(node, "sql_ast_or_compiler_import", name)
        if set(name.split(".")) & RETIRED_MODULES and "materialization" in name:
            self._record(node, "retired_entry_import", name)

    @override
    def visit_Call(self, node: ast.Call) -> None:
        call = self._call(node.func)
        leaf = call.rsplit(".", 1)[-1]
        trino_statement_post = (
            call == "self.transport.send"
            and bool(node.args)
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == "POST"
        )
        if leaf in SUBMIT_NAMES or trino_statement_post:
            self._record(node, "sql_submission_candidate", call)
        elif leaf in {"statement", "ProviderStatement", "render_provider_statement"}:
            self._record(node, "sql_statement_constructor", call)
        elif leaf in {"compile", "to_sql"} and call != "re.compile":
            self._record(node, "compilation", call)
        elif leaf in {"parse_one", "parse_sql", "to_sqlglot"} or call.startswith("sqlglot."):
            self._record(node, "sql_ast_operation", call)
        elif leaf in {"replace", "sub", "subn", "transform"} and self._sql(node):
            self._record(node, "sql_text_rewrite", call)
        elif leaf == "from_sql":
            self.records.append(
                Record(
                    self.path,
                    node.lineno,
                    self.symbol,
                    "sql_provenance",
                    call,
                    "non_submit_provenance",
                    "Provenance value construction is a clue only and grants no execution authority.",
                )
            )
        if (
            leaf == "setattr"
            and len(node.args) >= 2
            and "compiler" in _identity(node.args[0]).lower()
        ):
            self._record(node, "compiler_patch", call)
        self.generic_visit(node)

    @override
    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str) and SQL_TEXT.match(node.value):
            self.records.append(
                Record(
                    self.path,
                    node.lineno,
                    self.symbol,
                    "sql_text_clue",
                    "literal",
                    "non_submit_text_clue",
                    "SQL-shaped literal requires owner review; this clue grants no submission authority.",
                    text_sha256=hashlib.sha256(node.value.encode()).hexdigest(),
                )
            )


def audit(root: Path = ROOT) -> Report:
    """Return deterministic static classifications for the complete product tree."""
    paths = sorted((root / "marivo").rglob("*.py"))
    records: list[Record] = []
    names: list[str] = []
    digests: list[tuple[str, str]] = []
    for path in paths:
        name = path.relative_to(root).as_posix()
        names.append(name)
        source = path.read_bytes()
        digests.append((name, hashlib.sha256(source).hexdigest()))
        if path.stem in RETIRED_MODULES and "materialization" in path.parts:
            records.append(
                Record(
                    name,
                    1,
                    "<module>",
                    "retired_entry_file",
                    path.stem,
                    "unclassified",
                    "Retired production entry must be physically absent.",
                    failed=True,
                )
            )
        scanner = _Scanner(name)
        try:
            scanner.visit(ast.parse(source, filename=name))
        except SyntaxError as error:
            records.append(
                Record(
                    name,
                    error.lineno or 1,
                    "<module>",
                    "syntax_error",
                    "ast.parse",
                    "unclassified",
                    str(error),
                    failed=True,
                )
            )
        records.extend(scanner.records)
    if root.resolve() == ROOT:
        seen = {(record.path, record.symbol, record.call) for record in records}
        for owner_path, symbol, call in sorted(MANIFEST.keys() - seen):
            records.append(
                Record(
                    owner_path,
                    1,
                    symbol,
                    "manifest_owner_missing",
                    call,
                    "unclassified",
                    "Closed manifest entry no longer matches the product; review ownership drift.",
                    failed=True,
                )
            )
    return Report(
        tuple(names),
        tuple(digests),
        tuple(sorted(records, key=lambda r: (r.path, r.line, r.surface, r.call))),
    )


class _Arguments(argparse.Namespace):
    root: Path
    output: Path | None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path)
    arguments = _Arguments()
    parser.parse_args(namespace=arguments)
    report = audit(arguments.root)
    rendered = json.dumps(report.json(), sort_keys=True, indent=2) + "\n"
    if arguments.output is None:
        print(rendered, end="")
    else:
        arguments.output.parent.mkdir(parents=True, exist_ok=True)
        arguments.output.write_text(rendered)
    return int(bool(report.failures))


if __name__ == "__main__":
    raise SystemExit(main())
