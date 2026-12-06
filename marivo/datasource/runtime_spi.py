"""Runtime datasource contracts for governed reads, engines, inspection and stores.

Declaration-layer names live in ``marivo.datasource.spi``.
"""

from marivo.datasource._expression_fields import physical_fields
from marivo.datasource.engines import (
    DEFAULT_BACKEND_TYPE,
    ENGINE_PROFILES,
    SUPPORTED_BACKEND_TYPES,
    profile_for_backend,
    profile_for_backend_type,
    query_dialect,
    query_policy,
    require_profile_for_backend_type,
    timestamp_is_instant,
)
from marivo.datasource.engines.aggregate_policy import (
    aggregate_operation,
    aggregate_repair_action,
    native_aggregate,
)
from marivo.datasource.engines.calendar_relations import calendar_data, calendar_range
from marivo.datasource.engines.grouping_relations import (
    GroupingSetsAggregate,
    grouping_sets_aggregate,
)
from marivo.datasource.engines.query import KeyRows, QueryDialectProfile
from marivo.datasource.engines.temporal_lowering import (
    governed_temporal_operation,
    needs_temporal_lowering,
)
from marivo.datasource.engines.temporal_lowering import lower_temporal as lower_native_temporal
from marivo.datasource.engines.temporal_parser import (
    governed_parse_operation,
    parse_strptime,
    translated_strptime_format,
)
from marivo.datasource.inspection.inspection import _inspect_in_project as inspect_in_project
from marivo.datasource.inspection.inspection import (
    _inspect_resolved_source as inspect_resolved_source,
)
from marivo.datasource.inspection.manage import test_no_persist
from marivo.datasource.inspection.projection import _ibis_table_type as ibis_table_type
from marivo.datasource.inspection.source import SourceInspection
from marivo.datasource.inspection.source import _preflight_scope as preflight_scope
from marivo.datasource.runtime.adapters import SourceSession, expression_backend_name
from marivo.datasource.runtime.connections import (
    DatasourceConnectionConfig,
    DatasourceConnectionService,
    load_datasource,
)
from marivo.datasource.runtime.failure_classification import source_unavailability
from marivo.datasource.runtime.json_source import (
    JsonResponseCache,
    normalize_json_source_params,
    read_json_source,
)
from marivo.datasource.runtime.preview import (
    METRIC_PREVIEW_SAMPLE_SIZE,
    PREVIEW_DEFAULT_LIMIT,
    PreviewExecutionLimits,
    PreviewLimitError,
    PreviewResult,
    PreviewSamplePolicy,
    PreviewWarning,
    preview_from_pandas,
    preview_ibis_table,
    validate_preview_limit,
)
from marivo.datasource.runtime.read_types import (
    DURATION_UNIT_METADATA_KEY,
    TIMESTAMP_UNIT_METADATA_KEY,
    BoundSource,
    CompiledRead,
    PhysicalRequirement,
    QualifiedSource,
)
from marivo.datasource.runtime.session_access import bound_duration_units
from marivo.datasource.runtime.session_factory import probe_backend
from marivo.datasource.runtime.table_source import table_source_expression
from marivo.datasource.source import AuthoringScope, PartitionScope, UnprunedScope, scope_time_range
from marivo.datasource.source import _apply_scope as apply_scope
from marivo.datasource.store.authoring import (
    ClickHouseSpec,
    DatasourceSpec,
    DuckDBSpec,
    MySQLSpec,
    PostgresSpec,
    TrinoSpec,
    datasource_ir_from_spec,
)
from marivo.datasource.store.builtin import (
    DEFAULT_DATASOURCE_DESCRIPTION,
    DEFAULT_DATASOURCE_NAME,
    default_datasource,
)
from marivo.datasource.store.loader import _load_models_datasources as load_models_datasources
from marivo.datasource.store.loader import _models_root_errors as models_root_errors
from marivo.datasource.temporal_primitives import (
    TemporalExpressionError,
    localize,
    render,
    timestamp,
)

__all__ = [
    "DEFAULT_BACKEND_TYPE",
    "DEFAULT_DATASOURCE_DESCRIPTION",
    "DEFAULT_DATASOURCE_NAME",
    "DURATION_UNIT_METADATA_KEY",
    "ENGINE_PROFILES",
    "METRIC_PREVIEW_SAMPLE_SIZE",
    "PREVIEW_DEFAULT_LIMIT",
    "SUPPORTED_BACKEND_TYPES",
    "TIMESTAMP_UNIT_METADATA_KEY",
    "AuthoringScope",
    "BoundSource",
    "ClickHouseSpec",
    "CompiledRead",
    "DatasourceConnectionConfig",
    "DatasourceConnectionService",
    "DatasourceSpec",
    "DuckDBSpec",
    "GroupingSetsAggregate",
    "JsonResponseCache",
    "KeyRows",
    "MySQLSpec",
    "PartitionScope",
    "PhysicalRequirement",
    "PostgresSpec",
    "PreviewExecutionLimits",
    "PreviewLimitError",
    "PreviewResult",
    "PreviewSamplePolicy",
    "PreviewWarning",
    "QualifiedSource",
    "QueryDialectProfile",
    "SourceInspection",
    "SourceSession",
    "TemporalExpressionError",
    "TrinoSpec",
    "UnprunedScope",
    "aggregate_operation",
    "aggregate_repair_action",
    "apply_scope",
    "bound_duration_units",
    "calendar_data",
    "calendar_range",
    "datasource_ir_from_spec",
    "default_datasource",
    "expression_backend_name",
    "governed_parse_operation",
    "governed_temporal_operation",
    "grouping_sets_aggregate",
    "ibis_table_type",
    "inspect_in_project",
    "inspect_resolved_source",
    "load_datasource",
    "load_models_datasources",
    "localize",
    "lower_native_temporal",
    "models_root_errors",
    "native_aggregate",
    "needs_temporal_lowering",
    "normalize_json_source_params",
    "parse_strptime",
    "physical_fields",
    "preflight_scope",
    "preview_from_pandas",
    "preview_ibis_table",
    "probe_backend",
    "profile_for_backend",
    "profile_for_backend_type",
    "query_dialect",
    "query_policy",
    "read_json_source",
    "render",
    "require_profile_for_backend_type",
    "scope_time_range",
    "source_unavailability",
    "table_source_expression",
    "test_no_persist",
    "timestamp",
    "timestamp_is_instant",
    "translated_strptime_format",
    "validate_preview_limit",
]
