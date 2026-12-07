"""Engine profile foundation: dataclasses, generic profile, and cursor decode."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Protocol, TypeAlias, runtime_checkable

import ibis.expr.types as ir
from ibis.backends import BaseBackend

from marivo.datasource.engines.query import EngineQueryPolicy, QueryDialectProfile
from marivo.datasource.engines.requirements import ModuleRequirement
from marivo.datasource.errors import (
    DatasourceBackendTypeUnsupportedError,
    DatasourceFieldInvalidError,
    DatasourceObservedEffects,
    DatasourceSourceCapabilityError,
    repair,
)
from marivo.datasource.ir import DatasourceIR, TableSourceIR
from marivo.datasource.metadata_types import MetadataWarning, TableMetadata, schema_only_metadata

if TYPE_CHECKING:
    import ibis.expr.operations as ops
    import pandas as pd
    import pyarrow as pa

BackendDatetimeDecodePolicy: TypeAlias = Literal["local_naive_label", "utc_naive_instant"]
PartitionValueSource: TypeAlias = Literal["metadata", "system_catalog"]
NativeQueryTimeout: TypeAlias = Callable[[BaseBackend, int], AbstractContextManager[None]]
MetadataResolutionFailure: TypeAlias = Literal["metadata_unavailable"]
ConnectBackend: TypeAlias = Callable[[str, Mapping[str, object]], BaseBackend]


class SourceSchemaFacts(Protocol):
    def capture(self) -> AbstractContextManager[None]: ...

    def varchar_columns(self, table: ops.DatabaseTable) -> frozenset[str] | None: ...

    def clear(self) -> None: ...


class SourceTableCatalog(Protocol):
    def engine(self, source: TableSourceIR) -> str | None: ...

    def join_issue(self, source: TableSourceIR) -> str | None: ...

    def decoded_strings(self, source: TableSourceIR, *, enums: bool = False) -> frozenset[str]: ...

    def stored_projection(self, table: ops.DatabaseTable) -> bool: ...

    def clear(self) -> None: ...


class IssuedQueryReader(Protocol):
    def __call__(
        self,
        backend: BaseBackend,
        sql: str,
        table: ir.Table,
        schema: pa.Schema,
        mark_submitted: Callable[[], None],
        /,
    ) -> pd.DataFrame: ...


class ConnectOwned(Protocol):
    def __call__(
        self,
        connect_backend: ConnectBackend,
        name: str,
        kwargs: Mapping[str, object],
        *,
        scoped_credentials: bool,
    ) -> BaseBackend: ...


def fail_closed_metadata_resolution(_exc: Exception) -> MetadataResolutionFailure | None:
    """Keep table-resolution failures closed unless a profile classifies one."""
    return None


def structured_exception_chain(exc: Exception) -> tuple[BaseException, ...]:
    """Return structured wrapper/original exceptions without parsing messages."""
    pending: list[BaseException] = [exc]
    seen: set[int] = set()
    resolved: list[BaseException] = []
    while pending and len(resolved) < 8:
        current = pending.pop(0)
        identity = id(current)
        if identity in seen:
            continue
        seen.add(identity)
        resolved.append(current)
        for candidate in (
            getattr(current, "orig", None),
            current.__cause__,
            current.__context__,
        ):
            if isinstance(candidate, BaseException):
                pending.append(candidate)
    return tuple(resolved)


@dataclass(frozen=True)
class CursorFrame:
    columns: tuple[str, ...]
    rows: tuple[dict[str, object], ...]
    types: dict[str, str]
    truncated: bool = False


class BoundedRawSqlReader(Protocol):
    def __call__(
        self,
        backend: BaseBackend,
        statement: str,
        *,
        max_rows: int,
        include_types: bool,
        mark_submitted: Callable[[], None],
    ) -> CursorFrame: ...


class BoundedSqlCursor(Protocol):
    """Native cursor selected before submission for provably bounded retrieval."""

    @property
    def description(self) -> Sequence[Sequence[object]] | None: ...

    def fetchmany(self, size: int) -> Sequence[Sequence[object]]: ...


@dataclass(frozen=True)
class TableRefRequest:
    source: TableSourceIR
    datasource_ir: DatasourceIR


class BoundPartitionRelation(Protocol):
    @property
    def relation(self) -> ir.Table: ...


class PartitionReader(Protocol):
    """Bounded system-catalog reads on a caller-owned connection."""

    def bind(self, source: TableSourceIR, *, source_identity: str) -> BoundPartitionRelation: ...

    def collect_bounded(
        self,
        expression: ir.Table,
        *,
        source_identities: tuple[str, ...],
        purpose: str,
        max_rows: int,
    ) -> pd.DataFrame: ...


@runtime_checkable
class ProviderHttpCredentials(Protocol):
    """Scoped HTTP credentials attached to a provider connection."""

    def headers_for(self, url: str) -> dict[str, str]: ...


@dataclass(frozen=True)
class PartitionProbeRequest:
    open_reader: Callable[[], AbstractContextManager[PartitionReader]]
    datasource_ir: DatasourceIR
    source: TableSourceIR
    partition_columns: tuple[str, ...]
    limit: int
    order: Literal["asc", "desc"] = "desc"

    def __post_init__(self) -> None:
        if type(self.limit) is not int or self.limit < 1:
            raise ValueError("partition probe limit must be a positive integer")
        if type(self.order) is not str or self.order not in {"asc", "desc"}:
            raise ValueError("partition probe order must be 'asc' or 'desc'")


@dataclass(frozen=True)
class PartitionProbeResult:
    rows: tuple[dict[str, object], ...]
    value_source: PartitionValueSource


@dataclass(frozen=True)
class MetadataInspectRequest:
    datasource: str
    backend: BaseBackend
    table: str
    database: str | tuple[str, ...] | None
    table_expr: ir.Table
    include_partitions: bool
    datasource_ir: DatasourceIR


@dataclass(frozen=True)
class EngineMetadataIntrospection:
    inspect_table: Callable[[MetadataInspectRequest], TableMetadata]
    schema_only_warnings: tuple[MetadataWarning, ...] = ()
    classify_table_resolution_failure: Callable[[Exception], MetadataResolutionFailure | None] = (
        fail_closed_metadata_resolution
    )


@dataclass(frozen=True)
class AuthoringCapabilities:
    partition_predicate_supported: bool
    transformed_partition_supported: bool
    timeout_enforced: bool
    byte_estimate_supported: bool


def no_connection_conflict(exc: Exception) -> bool:
    return False


def no_transient_failure(exc: Exception) -> bool:
    return False


@dataclass(frozen=True)
class EngineProfile:
    name: str
    aliases: tuple[str, ...]
    authoring_func: str
    required_modules: tuple[ModuleRequirement, ...]
    connect: ConnectBackend
    identifier_quote: str
    table_name_parts: Callable[[TableRefRequest], tuple[str, ...]]
    inspect_partition_values: Callable[[PartitionProbeRequest], PartitionProbeResult] | None
    metadata: EngineMetadataIntrospection
    authoring_capabilities: AuthoringCapabilities
    translate_strptime_format: Callable[[str], str]
    datetime_decode_policy: BackendDatetimeDecodePolicy
    native_query_timeout: NativeQueryTimeout | None
    dialect: QueryDialectProfile = field(default_factory=QueryDialectProfile)
    query_policy: EngineQueryPolicy = field(default_factory=EngineQueryPolicy)
    read_issued_query: IssuedQueryReader | None = None
    governed_issued_read: Callable[[ir.Table], bool] | None = None
    arrow_reads: bool = False
    issued_query_only: bool = False
    connection_conflict: Callable[[Exception], bool] = no_connection_conflict
    # Native failures that resubmitting the same issued read can clear.
    transient_failure: Callable[[Exception], bool] = no_transient_failure
    install_credentials: Callable[..., ProviderHttpCredentials | None] | None = None
    connect_owned: ConnectOwned | None = None
    verify_named_timezone: Callable[[BaseBackend, str], None] | None = None
    source_schema_facts: Callable[[BaseBackend, DatasourceIR], SourceSchemaFacts] | None = None
    source_table_catalog: Callable[[BaseBackend, DatasourceIR], SourceTableCatalog] | None = None
    validate_query: Callable[[BaseBackend, str], None] | None = None
    read_bounded_raw_sql: BoundedRawSqlReader | None = None

    def __post_init__(self) -> None:
        timeout_enforced = self.native_query_timeout is not None
        if self.authoring_capabilities.timeout_enforced != timeout_enforced:
            raise ValueError(
                "authoring_capabilities.timeout_enforced must match "
                "whether native_query_timeout is configured"
            )


def identity_str(value: str) -> str:
    return value


def default_table_name_parts(request: TableRefRequest) -> tuple[str, ...]:
    database = request.source.database
    if database is None:
        return (request.source.table,)
    if isinstance(database, tuple):
        return (*tuple(str(part) for part in database), request.source.table)
    return (str(database), request.source.table)


def quote_identifier(value: str, profile: EngineProfile) -> str:
    """Quote *value* as a SQL identifier using *profile*'s quote character."""
    quote = profile.identifier_quote
    escaped = value.replace(quote, quote + quote)
    return f"{quote}{escaped}{quote}"


def require_field(
    name: str,
    kwargs: Mapping[str, object],
    key: str,
    *,
    help_target: str,
) -> object:

    if key not in kwargs:
        raise DatasourceFieldInvalidError(
            message=f"datasource {name!r} missing required field {key!r}",
            expected=f"required datasource field {key!r}",
            received="missing",
            location=f"datasource {name!r}",
            repair=repair(
                kind="reauthor",
                canonical_id=help_target,
                action="Provide the required datasource field.",
            ),
        )
    return kwargs[key]


def _generic_connect_unsupported(name: str, kwargs: Mapping[str, object]) -> BaseBackend:

    raise DatasourceBackendTypeUnsupportedError(
        message=f"datasource {name!r} cannot connect through GENERIC_PROFILE",
        expected="a supported datasource backend type",
        received="generic",
        location=f"datasource {name!r}",
        repair=repair(
            kind="configure",
            canonical_id="register",
            action="Use a supported datasource backend type.",
        ),
    )


def generic_metadata_inspect(request: MetadataInspectRequest) -> TableMetadata:
    return schema_only_metadata(
        datasource=request.datasource,
        table=request.table,
        database=request.database,
        backend_type=GENERIC_PROFILE.name,
        table_expr=request.table_expr,
        warnings=GENERIC_PROFILE.metadata.schema_only_warnings,
    )


def schema_only_metadata_inspect(request: MetadataInspectRequest) -> TableMetadata:
    """Read physical columns through the bound Ibis relation alone."""
    return schema_only_metadata(
        datasource=request.datasource,
        table=request.table,
        database=request.database,
        backend_type=request.datasource_ir.backend_type,
        table_expr=request.table_expr,
        warnings=(
            MetadataWarning(
                kind="comments_unavailable",
                message="Table and column comments are unavailable through the bound Ibis schema.",
            ),
            MetadataWarning(
                kind="partitions_unavailable",
                message="Partition metadata is unavailable through the bound Ibis schema.",
            ),
            MetadataWarning(
                kind="primary_keys_unavailable",
                message="Key constraints are unavailable through the bound Ibis schema.",
            ),
        ),
    )


def decode_cursor_frame(cursor: object, *, include_types: bool) -> CursorFrame:
    """Read the complete result using the provider's ordinary raw SQL cursor."""
    description = getattr(cursor, "description", None)
    fetchall = getattr(cursor, "fetchall", None)
    if description is not None and callable(fetchall):
        columns = tuple(str(item[0]) for item in description)
        types = {str(item[0]): str(item[1]) for item in description} if include_types else {}
        return CursorFrame(
            columns=columns,
            rows=tuple(dict(zip(columns, row, strict=True)) for row in fetchall()),
            types=types,
        )
    column_names = getattr(cursor, "column_names", None)
    result_rows = getattr(cursor, "result_rows", None)
    if column_names and result_rows is not None:
        columns = tuple(str(name) for name in column_names)
        return CursorFrame(
            columns=columns,
            rows=tuple(dict(zip(columns, row, strict=True)) for row in result_rows),
            types={},
        )
    return CursorFrame(columns=(), rows=(), types={})


def decode_bounded_cursor_frame(
    cursor: BoundedSqlCursor, *, include_types: bool, max_rows: int
) -> CursorFrame:
    description = cursor.description
    if description is None:
        return CursorFrame(columns=(), rows=(), types={})
    columns = tuple(str(item[0]) for item in description)
    validate_bounded_columns(columns)
    types = {str(item[0]): str(item[1]) for item in description} if include_types else {}
    probe = cursor.fetchmany(max_rows + 1)
    return CursorFrame(
        columns=columns,
        rows=tuple(dict(zip(columns, row, strict=True)) for row in probe[:max_rows]),
        types=types,
        truncated=len(probe) > max_rows,
    )


def validate_bounded_columns(columns: tuple[str, ...]) -> None:
    if len(columns) != len(set(columns)):
        raise DatasourceFieldInvalidError(
            message="The bounded raw SQL result has duplicate column labels.",
            expected="unique output column labels",
            received="repeated column labels from the executed query",
            location="md.raw_sql.result.columns",
            effect_observed=DatasourceObservedEffects(query_executed=True),
            repair=repair(
                kind="retry",
                canonical_id="raw_sql",
                action="Give each output column a distinct SQL alias with AS before submitting again.",
            ),
        )


def encode_bounded_statement(statement: str, encoding: str, *, errors: str = "strict") -> bytes:
    try:
        return statement.encode(encoding, errors)
    except UnicodeEncodeError:
        raise DatasourceFieldInvalidError(
            message="The SQL text cannot be encoded by this datasource connection.",
            expected=f"SQL representable in client encoding {encoding!r}",
            received="SQL contains an unencodable character",
            location="md.raw_sql.sql",
            effect_observed=DatasourceObservedEffects(query_executed=False),
            repair=repair(
                kind="retry",
                canonical_id="raw_sql",
                action="Use a client encoding that represents the SQL text or correct the statement before retrying.",
            ),
        ) from None


def bounded_raw_sql_unsupported(backend_type: str) -> DatasourceSourceCapabilityError:
    return DatasourceSourceCapabilityError(
        message="This driver does not support bounded raw SQL retrieval.",
        expected="a driver that can retrieve the requested rows and a one-row probe",
        received=backend_type,
        location="md.raw_sql(max_rows=...)",
        effect_observed=DatasourceObservedEffects(query_executed=False),
        repair=repair(
            kind="configure",
            canonical_id="raw_sql",
            action="Use a supported driver listed in raw_sql Help. For a complete read, control the query size in SQL and omit max_rows.",
        ),
    )


GENERIC_PROFILE = EngineProfile(
    name="generic",
    aliases=(),
    authoring_func="",
    required_modules=(),
    connect=_generic_connect_unsupported,
    identifier_quote='"',
    table_name_parts=default_table_name_parts,
    inspect_partition_values=None,
    metadata=EngineMetadataIntrospection(inspect_table=generic_metadata_inspect),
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
