"""Contract tests for the provider capability channel and statement registry."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import ibis
import pytest
from ibis.backends import BaseBackend

from marivo._kernel import execution_log as _execution_log
from marivo.datasource.engines import ENGINE_PROFILES, mysql
from marivo.datasource.engines.base import (
    AuthoringCapabilities,
    EngineMetadataIntrospection,
    EngineProfile,
    MetadataInspectRequest,
    identity_str,
)
from marivo.datasource.engines.statements import (
    ProviderStatement,
    execute_provider_statement,
    json_http_headers,
    provider_statement,
    provider_statement_catalog,
    provider_statement_log,
    register_provider_statements,
    render_provider_statement,
    url_is_in_http_scope,
)
from marivo.datasource.errors import DatasourceSourceCapabilityError
from marivo.datasource.metadata_types import TableMetadata
from marivo.datasource.runtime import adapters as adapters
from marivo.datasource.runtime_spi import default_datasource
from marivo.datasource.spi import TableSourceIR
from tests.support.execution_logs import execution_records


class _RecordingBackend:
    _marivo_configured_query_timeout_seconds: int

    def __init__(self, rows: list[tuple[object, ...]] | None = None) -> None:
        self.queries: list[str] = []
        self.rows = rows or []
        self.closed = 0
        self._marivo_certified_authoring = False

    def raw_sql(self, sql: str) -> Any:
        self.queries.append(sql)
        return _RecordingCursor(self.rows)


class _RecordingCursor:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self.description = [("value", "int")]
        self._rows = rows

    def fetchall(self) -> list[tuple[object, ...]]:
        return self._rows

    def close(self) -> None:
        return None


class _FailingBackend:
    def raw_sql(self, sql: str) -> Any:
        raise RuntimeError("connectivity lost")


@pytest.fixture(scope="module", autouse=True)
def loaded_providers() -> None:
    for backend in ENGINE_PROFILES:
        assert ENGINE_PROFILES[backend].name == backend


def test_registered_statements_are_pinned_by_snapshot() -> None:
    """The channel SQL text is frozen; edits must update this snapshot deliberately."""

    # Load every engine module so each provider's statements are registered.
    assert all(name in ENGINE_PROFILES for name in ENGINE_PROFILES)

    # Every registered provider statement must appear here verbatim. Add the
    # (provider, statement_id) -> sha256(template) pair when registering one.
    pinned: dict[tuple[str, str], str] = {
        (
            "duckdb",
            "duckdb.secret_drop",
        ): "7096566f23612d32069c4aacc456d9be15197424ea0813dd227bf3d47c476952",
        (
            "duckdb",
            "duckdb.secret_s3",
        ): "2fd34347169c9a0d71ee4256c31f0d04a32504a419950927fff13da14f596303",
        (
            "duckdb",
            "duckdb.secret_s3_session",
        ): "4b836a96a6f216a5f4067fafa5c4de8b739426cc6c11a751620dae48bc5332e2",
        (
            "mysql",
            "mysql.authoring.install_select_deadline",
        ): "52da100c9a351a428ffae1adb7616ae4fca2ca3bd6de25dc7a2c1118f788f090",
        (
            "mysql",
            "mysql.authoring.read_select_deadline",
        ): "9abc2d9f258053bc5bca1f82f73cbada2fb81fc577fb2f4af2dc07f376a8fd6c",
        (
            "mysql",
            "mysql.authoring.server_version",
        ): "3d98a0dee5b4e1b80779fb966adf6482992d47cc66c58cb3dbe5488e5f985a4a",
        (
            "mysql",
            "mysql.authoring.install_mariadb_deadline",
        ): "71cbbb32c686383880da1a6036b948242f95d18541c12747c8acfa26d50db5c8",
        (
            "mysql",
            "mysql.authoring.read_mariadb_deadline",
        ): "d74c34325d9f69a91b730011a525f2c095e7c988b60796298c339e930b949c93",
        (
            "mysql",
            "mysql.timezone.verify",
        ): "a563dd67e3d1db41c72de1bcbec8abdb6ce5f5d8881bc4d3c826efb8952274f7",
        (
            "clickhouse",
            "clickhouse.columns.catalog",
        ): "cd9b9f79f7dde14de4ff954f2cbf49e205142ec1481b14e2f1786c66b4305635",
        (
            "clickhouse",
            "clickhouse.columns.inspect",
        ): "709ba652e01cc50d9b33c7b2fdb18b76d9dc98677da78aa35c26beda0a5af2d2",
        (
            "clickhouse",
            "clickhouse.parts.profile",
        ): "e5aab4e0725f4b78e7eb71fba1fe6c590488382f55035b0e04f81711c796b00d",
        (
            "clickhouse",
            "clickhouse.parts_columns.active",
        ): "e74cf9b89ff3dd0a70aac498607e43f3f8420cd9989281413aca3261d5217c62",
        (
            "clickhouse",
            "clickhouse.tables.catalog",
        ): "b8689df6ec1014c032248dff74e9dec80aa5665044556234812f4842e015f97f",
        (
            "clickhouse",
            "clickhouse.tables.comment",
        ): "9877df57bc1fbe4e2f8fbfd7fee6c7ccfae0097b52f34e67c13bc1372c19505f",
        (
            "clickhouse",
            "clickhouse.tables.create_query",
        ): "b78e969a0d64619fa25f9e76b924aa0736cd947db317a9c8a3a409dce5728dd0",
        (
            "clickhouse",
            "clickhouse.tables.engine",
        ): "470715e4fdf664165718aa48c26f7ea50661fe438b7a8851c507cf256e99fd70",
        (
            "clickhouse",
            "clickhouse.tables.full",
        ): "794067abc2b33a294ccfbd5a6353b708b606532ef21fa4081632866fd8cb7a87",
        (
            "clickhouse",
            "clickhouse.tables.local_partition_key",
        ): "13bfcb87e33ae3e3b96954dd3dbc846a554a6d5789040bcaf86aca4d0c9eacc1",
        (
            "duckdb",
            "duckdb.constraints",
        ): "b3c719890b8aedcf09a746953e758fc288df2c0446d1364fadc0afd88452a36c",
        (
            "duckdb",
            "duckdb.secret_http_bearer",
        ): "2d43e7a1b7eaf94507edb6de0aa0e060f16ae6558b9a98cded3f6d26ea110d9c",
        (
            "duckdb",
            "duckdb.secret_http_headers",
        ): "f755899e3403b39bfb6b920699ba6bdd3c998bb28def08735f2f9d3e10b5f51b",
        (
            "duckdb",
            "duckdb.namespace.current",
        ): "a4c4ac1c8ed42516de7b86109f2dfe3cbf7aadbc008851126b988472d2565952",
        (
            "duckdb",
            "duckdb.tables.original_collation",
        ): "5330dd17bb2735e635c38a7f2a2b15aac08b4c655686be3d2e2555523b15e9d1",
        (
            "duckdb",
            "duckdb.original.default_collation",
        ): "82b2e415304f41a084f538afa28ca29adaf114c2cf79174de0e18c74f11b12d6",
        (
            "duckdb",
            "duckdb.tables.columns",
        ): "514968e568aa525319ce845f27fefffc10e058ee75d1952afeba7d9821fb2556",
        (
            "duckdb",
            "duckdb.tables.comment",
        ): "79b7013cbb781b43ee9ee3575d0403edb53afdb5a6f720297ad787649695ab10",
        (
            "duckdb",
            "duckdb.tables.comment_size",
        ): "6ace28909262bc84b6d3506cd785579386c90bce78da7bdf0021fc21bfef6801",
        (
            "duckdb",
            "duckdb.views.database_qualified",
        ): "32cd1c9a2426b7ce2d7652a0611527958f1e8151e8ba039f4f5091d81a7d9e25",
        (
            "duckdb",
            "duckdb.views.schema_qualified",
        ): "9caeecc09a5e820921a3a5f205cb74323e9d4310a572c8900482f58cf57f7a3a",
        (
            "mysql",
            "mysql.query.packet_limit",
        ): "d6c38038ff8b263621813311b8b5b0c60b0220096457c2eeb1f994709cda6cd0",
        (
            "mysql",
            "mysql.columns.show",
        ): "3a76e6a0680dff91eeff9d76183b8dbd2dfe69e6110fb2e102aef91a79a63d02",
        (
            "mysql",
            "mysql.indexes.primary",
        ): "da11ca0ddd4c745bcda25c28d924fad4e29afe64cb95612ced6c55562739940d",
        (
            "mysql",
            "mysql.partitions",
        ): "31145d6f5be99a01ce1da201c7fede2010fa929e36f4fb9d36298a3aa8b01d88",
        (
            "mysql",
            "mysql.original.column",
        ): "da175204ea09e7ce84b2c0bb0c69158c49c864b38d962268513f4a15be5abdc6",
        (
            "mysql",
            "mysql.partitions_schema",
        ): "e4a6809bbad2846ea2fde8526d5ea7f0ba2a7acdddefb96bb74878075d9c87f4",
        (
            "mysql",
            "mysql.tables.comment",
        ): "427c866e5ddfd460d887502114c64ea9bc195cfd9d677fb162acd56d88a9e614",
        (
            "mysql",
            "mysql.tables.comment_schema",
        ): "c73404974f6cf66f7c0ecfb28d26227ca11c6a65ffdf1793af7b0a2ec58ccbec",
        (
            "mysql",
            "mysql.tables.type",
        ): "2be0ddb94cc4ba9bc8b60c48dbfd3b0186a8d744d74ccb98a3f529fc17d8f30c",
        (
            "mysql",
            "mysql.tables.type_schema",
        ): "cd10d82f99f2d0a8447c1c5a58f1843c7f2ddafff1d28ede812aedb3c6a6af4e",
        (
            "mysql",
            "mysql.views.definition",
        ): "9a7445e45bcbc934aca0d1d0b8ac9cf82ca8168acab95076ea50038f5b2f2441",
        (
            "mysql",
            "mysql.views.definition_schema",
        ): "6b75885449628a723cfe4e55ab0aa79b1ed3103ff0bd29723238e45276e62b89",
        (
            "postgres",
            "postgres.column.collation",
        ): "8c5a9abd6b11bfe77066b6f0a3ba54fd17bdeb730524db42f4cd4d5936d8aae1",
        (
            "postgres",
            "postgres.columns",
        ): "6f470b84ae33db84a5ca11e73b81c56ad4fabf9ab1ee989ab3395f46842c510a",
        (
            "postgres",
            "postgres.comment.columns",
        ): "01cb342262878bffa099722fbcd42f6f70aad18816639b56932d6be8b303dbba",
        (
            "postgres",
            "postgres.comment.table",
        ): "0fb55a21ee6179110212e635d7308f08ff81878248c21f678802b20e309e7e9f",
        (
            "postgres",
            "postgres.constraints",
        ): "5716da4614b72abcf0907079598b70865c8726d6a079df631bf02a1f929044ca",
        (
            "postgres",
            "postgres.partition.key",
        ): "6165beff79425c6b55acb72dd8ac67437bb5851b8ceca646ba0a6b3abb946f5b",
        (
            "postgres",
            "postgres.profile.physical",
        ): "73b4d0a8df2e9dda12710b0ac20a528d9580c8ce02e1a95963ffa4929610460e",
        (
            "postgres",
            "postgres.tables.kind",
        ): "a6940c60141f67087a241880e6b8a238cb0555ee126d57777476dfffb4c24c24",
        (
            "trino",
            "trino.columns",
        ): "56b9066cd5eac76477c018228712611fe546ce4e4f87e8c519992f737e088959",
        (
            "trino",
            "trino.constraints",
        ): "7623737c191544843de582fdc57aeb7898cd44d4d70c0cbe1bcf15e1355703a1",
        (
            "trino",
            "trino.show_columns",
        ): "937612f4874b9d5e60adfa307d5897032a4f6a108a4398d65b4c6875f645b94e",
        (
            "trino",
            "trino.show_create",
        ): "1cc53fe114df6a9b665f7f979aa76a6fe51c15ec38a9964b154d40033c2ec993",
        (
            "trino",
            "trino.show_stats",
        ): "d4e79ef93a3af896fc2ed7f6e0512ec90a4e68a7fbd2638b1c173b5d140561f4",
        (
            "trino",
            "trino.tables.type",
        ): "6c30c26bcfcaa4e53f0467c8b7e6376167d6a6ca97ac800386d1ec1bdb158d1d",
        (
            "trino",
            "trino.views.definition",
        ): "35e034663ab1deb5121af91dd3f55eae847d78830513fd2e5756ee8549a25268",
        (
            "duckdb",
            "duckdb.tables.stored_projection",
        ): "fad7b5875608eeb55e27ef8d73367f1bc7e1a74413706775ac8745575f49b967",
        (
            "mysql",
            "mysql.tables.stored_projection",
        ): "bea55b3e2cc2725a60a81802ee897e9094a0f694e6185aa54e54273fbd914ad7",
        (
            "postgres",
            "postgres.tables.stored_projection",
        ): "2bee0190f0fdbbd42b36be86f4f8c02314bb996877ca370b3a5b8053fe3fcd57",
        (
            "trino",
            "trino.tables.stored_projection",
        ): "f69bd2a24dd42c156f3c5d0680baaa72ecfbf30f7796a5d9d1c7df6c7bb8399b",
    }
    observed = {
        (provider, statement_id): hashlib.sha256(statement.template.encode("utf-8")).hexdigest()
        for provider, owned in provider_statement_catalog().items()
        # The local "probe" provider registers throwaway test-only statements.
        if provider != "probe"
        for statement_id, statement in sorted(owned.items())
    }
    assert observed == pinned


def test_every_production_statement_has_exact_authorized_purposes() -> None:
    for backend in ENGINE_PROFILES:
        for statement in provider_statement_catalog()[backend].values():
            if statement.statement_id == "mysql.analysis.cancel_owned_query":
                expected = {"analysis.cancel_owned_query", "datasource.authoring.deadline"}
            elif statement.statement_id == "clickhouse.analysis.cancel_owned_query":
                expected = {"analysis.cancel_owned_query"}
            elif statement.statement_id.startswith("mysql.authoring."):
                expected = {"datasource.native_query_timeout"}
            elif statement.statement_id == "mysql.timezone.verify":
                expected = {"datasource.timezone"}
            elif statement.statement_id.startswith("duckdb.secret_"):
                expected = {"datasource.credentials"}
            else:
                expected = {f"datasource.metadata.{backend}"}
            assert statement.allowed_purposes == frozenset(expected)


def test_stored_projection_refuses_case_insensitive_view_shadowing() -> None:
    backend = ibis.duckdb.connect()
    profile = ENGINE_PROFILES["duckdb"]
    with adapters.SourceSession(profile, default_datasource(), backend) as owner:
        backend.create_table("orders", backend.sql("SELECT 1 AS amount"))
        backend.raw_sql("CREATE TEMP VIEW OrDeRs AS SELECT 41 AS amount")
        bound = owner.bind(TableSourceIR("orders"), source_identity="shadowed_orders")
        assert bound.relation.to_pyarrow().column("amount").to_pylist() == [41]
        assert not owner.stored_projection.proves(bound)


def test_render_quotes_literals_and_identifiers_strictly() -> None:
    profile = adapters.provider_for("duckdb")
    statement = ProviderStatement(
        statement_id="probe.render_check",
        template="SELECT {value} FROM {table} WHERE {scope}",
        literal_slots=frozenset({"value", "scope"}),
        identifier_slots=frozenset({"table"}),
    )
    sql = render_provider_statement(
        statement,
        profile,
        values={"value": "o'brien", "scope": "it's"},
        identifiers={"table": ("main", 'order"line')},
    )
    assert sql == "SELECT 'o''brien' FROM \"main\".\"order\"\"line\" WHERE 'it''s'"


def _probe_profile() -> EngineProfile:

    def inspect_table(request: MetadataInspectRequest) -> TableMetadata:
        raise AssertionError("Probe statements do not inspect table metadata")

    return EngineProfile(
        name="probe",
        aliases=(),
        authoring_func="",
        required_modules=(),
        connect=lambda name, kwargs: None,
        identifier_quote='"',
        table_name_parts=lambda request: (request.source.table,),
        inspect_partition_values=None,
        metadata=EngineMetadataIntrospection(inspect_table=inspect_table),
        authoring_capabilities=AuthoringCapabilities(
            partition_predicate_supported=False,
            transformed_partition_supported=False,
            timeout_enforced=False,
            byte_estimate_supported=False,
        ),
        translate_strptime_format=identity_str,
        datetime_decode_policy="local_naive_label",
        native_query_timeout=None,
    )


def test_execute_records_submission_and_closes_cursor() -> None:
    profile = _probe_profile()
    statement = ProviderStatement(
        statement_id="probe.execute_check",
        template="SELECT {value}",
        literal_slots=frozenset({"value"}),
        allowed_purposes=frozenset({"test.channel"}),
    )
    register_provider_statements("probe", {"execute_check": statement})
    backend = _RecordingBackend(rows=[(1,)])
    rows = execute_provider_statement(
        backend, profile, "probe.execute_check", values={"value": 1}, purpose="test.channel"
    )
    assert rows == ({"value": 1},)
    assert backend.queries == ["SELECT '1'"]
    log = provider_statement_log(backend)
    assert len(log) == 1
    assert log[0].provider == "probe"
    assert log[0].statement_id == "probe.execute_check"
    assert log[0].purpose == "test.channel"
    assert log[0].state == "succeeded"


def test_execute_failure_marks_submission_failed_and_reraises() -> None:
    profile = _probe_profile()
    statement = ProviderStatement(
        statement_id="probe.fail_check",
        template="SELECT {value}",
        literal_slots=frozenset({"value"}),
        allowed_purposes=frozenset({"test.channel"}),
    )
    register_provider_statements("probe", {"fail_check": statement})
    backend = _FailingBackend()
    with pytest.raises(RuntimeError):
        execute_provider_statement(
            backend, profile, "probe.fail_check", values={"value": 1}, purpose="test.channel"
        )
    log = provider_statement_log(backend)
    assert log[0].state == "failed"


def test_http_credentials_field_is_owned_only_by_duckdb() -> None:
    for backend, profile in ENGINE_PROFILES.items():
        if backend == "duckdb":
            assert profile.install_credentials is not None
        else:
            assert profile.install_credentials is None, f"{backend} must not own credentials"


def test_url_is_in_http_scope_boundaries() -> None:
    scope = "https://api.example.com/v1/"
    assert url_is_in_http_scope("https://api.example.com/v1/orders", scope)
    assert url_is_in_http_scope("https://api.example.com/v1/", scope)
    assert url_is_in_http_scope("https://API.example.com/v1/orders", scope)
    assert not url_is_in_http_scope("https://api.example.com/v1x/orders", scope)
    assert not url_is_in_http_scope("https://api.example.com/v2/orders", scope)
    assert not url_is_in_http_scope("https://evil.example.com/v1/orders", scope)
    assert not url_is_in_http_scope("http://api.example.com/v1/orders", scope)
    assert not url_is_in_http_scope("https://api.example.com.evil.com/v1/orders", scope)


def test_json_http_headers_returns_empty_without_credentials() -> None:
    backend = _RecordingBackend()
    assert json_http_headers(backend, "https://api.example.com/v1/orders") == {}


def test_mysql_certification_deadline_renders_only_bounded_integer() -> None:
    profile = ENGINE_PROFILES["mysql"]
    statement = provider_statement("mysql", "mysql.authoring.install_select_deadline")
    for value in (1, 30000, 4294967295):
        assert (
            render_provider_statement(statement, profile, values={"timeout_ms": value})
            == f"SET SESSION max_execution_time = {value}"
        ), value


@pytest.mark.parametrize("server", ["mysql", "mariadb"])
@pytest.mark.parametrize("fault", ["denied", "mismatch", "empty", "correct"])
def test_mysql_certification_guard_requires_confirmed_server_limit(
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
    server: str,
) -> None:

    backend = _RecordingBackend()
    monkeypatch.setattr(backend, "_marivo_terminal_timeout_seconds", 30, raising=False)
    calls: list[str] = []

    def execute(
        backend: BaseBackend,
        profile: EngineProfile,
        statement_id: str,
        *,
        values: Mapping[str, object] = {},
        purpose: str,
    ) -> tuple[dict[str, object], ...]:
        calls.append(statement_id)
        assert purpose == "datasource.native_query_timeout"
        if statement_id.endswith("install_select_deadline"):
            assert values == {"timeout_ms": 30000}
            if server == "mariadb":
                raise RuntimeError(1193, "Unknown system variable 'max_execution_time'")
            if fault == "denied":
                raise PermissionError("session setting denied")
            return ()
        if statement_id.endswith("server_version"):
            return ({"server_version": "10.11.6-MariaDB-0+deb12u1"},)
        if statement_id.endswith("install_mariadb_deadline"):
            assert values == {"timeout_seconds": 30}
            if fault == "denied":
                raise PermissionError("session setting denied")
            return ()
        variable = "max_statement_time" if server == "mariadb" else "max_execution_time"
        limit = 30 if server == "mariadb" else 30000
        return (
            ()
            if fault == "empty"
            else ({f"@@session.{variable}": 0 if fault == "mismatch" else limit},)
        )

    monkeypatch.setattr(mysql, "execute_provider_statement", execute)
    entered = False
    if fault == "correct":
        with mysql.native_query_timeout(backend, 30):
            entered = True
        assert backend._marivo_configured_query_timeout_seconds == 30
    else:
        with (
            pytest.raises(DatasourceSourceCapabilityError),
            mysql.native_query_timeout(backend, 30),
        ):
            entered = True
    assert entered is (fault == "correct")
    assert len(calls) == (1 if fault == "denied" else 2) + (2 if server == "mariadb" else 0)


def test_parameterized_credential_failure_logs_template_without_bound_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    secret = "credential-log-canary"
    backend = ibis.duckdb.connect()

    def fail(sql: str, **kwargs: object) -> None:
        assert sql == provider_statement("duckdb", "duckdb.secret_http_bearer").template.replace(
            "{name}", '"marivo_test_0"'
        )
        assert kwargs["parameters"] == [secret, "https://example.test/"]
        raise RuntimeError(secret)

    monkeypatch.setattr(backend, "raw_sql", fail)
    try:
        with _execution_log.scope(tmp_path), pytest.raises(RuntimeError):
            execute_provider_statement(
                backend,
                ENGINE_PROFILES["duckdb"],
                "duckdb.secret_http_bearer",
                identifiers={"name": "marivo_test_0"},
                purpose="datasource.credentials",
                parameters=[secret, "https://example.test/"],
            )
    finally:
        backend.disconnect()
    submitted, completed = execution_records(tmp_path)
    assert submitted["sql"] == provider_statement("duckdb", "duckdb.secret_http_bearer").template
    assert completed["state"] == "failed" and completed["error_type"] == "RuntimeError"


def test_register_rejects_duplicate_and_mismatched_ids() -> None:
    statement = ProviderStatement(
        statement_id="probe.demo_select",
        template="SELECT {column}",
        literal_slots=frozenset({"column"}),
    )
    register_provider_statements("probe", {"demo_select": statement})
    with pytest.raises(ValueError):
        register_provider_statements("probe", {"demo_select": statement})
    with pytest.raises(ValueError):
        register_provider_statements(
            "probe",
            {"mismatched": ProviderStatement(statement_id="probe.other", template="SELECT 1")},
        )


def test_statement_without_slot_in_template_is_rejected() -> None:
    with pytest.raises(ValueError):
        ProviderStatement(
            statement_id="probe.no_slot",
            template="SELECT 1",
            literal_slots=frozenset({"column"}),
        )


def test_provider_statement_rejects_unregistered_ids() -> None:
    with pytest.raises(DatasourceSourceCapabilityError):
        provider_statement("duckdb", "duckdb.never_registered")


def test_empty_purpose_registration_grants_no_submission_authority() -> None:
    statement = ProviderStatement(statement_id="probe.no_purpose", template="SELECT 1")
    register_provider_statements("probe", {"no_purpose": statement})
    recorder = _RecordingBackend()
    with pytest.raises(DatasourceSourceCapabilityError):
        execute_provider_statement(
            recorder, _probe_profile(), statement.statement_id, purpose="test.channel"
        )
    assert recorder.queries == []


def test_render_rejects_slot_mismatch() -> None:
    profile = adapters.provider_for("duckdb")
    statement = ProviderStatement(
        statement_id="probe.slot_check",
        template="SELECT {value}",
        literal_slots=frozenset({"value"}),
    )
    with pytest.raises(ValueError):
        render_provider_statement(statement, profile, values={"value": "1", "extra": "2"})
    with pytest.raises(ValueError):
        render_provider_statement(statement, profile, values={})


def test_mysql_certification_deadline_rejects_untrusted_integer() -> None:
    profile = ENGINE_PROFILES["mysql"]
    statement = provider_statement("mysql", "mysql.authoring.install_select_deadline")
    for value in (True, 0, -1, 4294967296, "50", "50; KILL QUERY 1"):
        with pytest.raises(ValueError):
            render_provider_statement(statement, profile, values={"timeout_ms": value})


def test_mysql_certification_statements_reject_other_purposes() -> None:
    for statement_id in (
        "mysql.authoring.install_select_deadline",
        "mysql.authoring.read_select_deadline",
    ):
        backend = _RecordingBackend()
        with pytest.raises(DatasourceSourceCapabilityError):
            execute_provider_statement(
                backend, ENGINE_PROFILES["mysql"], statement_id, purpose="analysis.execute"
            )
        assert backend.queries == [], statement_id
        assert provider_statement_log(backend) == (), statement_id


def test_query_kill_is_not_a_registered_capability() -> None:
    for backend in ("mysql", "clickhouse"):
        with pytest.raises(DatasourceSourceCapabilityError):
            provider_statement(backend, backend + ".analysis.cancel_owned_query")
