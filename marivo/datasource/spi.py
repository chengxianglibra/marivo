"""Declaration-layer datasource contracts: source IR, errors and credential inputs.

Runtime reads, engines, inspection and stores live in ``marivo.datasource.runtime_spi``.
This module must not import them; the ``declaration-layer-no-runtime`` contract enforces it.
"""

from marivo.datasource.backend_protocols import TableLookupBackend
from marivo.datasource.credentials import (
    backend_errors,
    bind_resolver,
    check_binding,
    current_resolver,
    injected_values,
    operation_context,
    redact,
)
from marivo.datasource.credentials.inputs import (
    DuckDBSecret,
    EnvRef,
    credential_labels,
    env,
    http_bearer_secret,
    http_headers_secret,
    s3_secret,
)
from marivo.datasource.errors import _backend_failure_summary as backend_failure_summary
from marivo.datasource.ir import (
    AiContextIR,
    CsvSourceIR,
    DatasourceIR,
    DatasourceSourceLocation,
    EntitySourceIR,
    JsonBodyParam,
    JsonQueryParamValue,
    JsonSourceIR,
    ParquetSourceIR,
    QueryParamScalar,
    QueryParamScalarList,
    SourceParamIR,
    TableSourceIR,
    json_body_to_string,
    json_source_param_names,
    source_name,
    source_to_dict,
)

__all__ = [
    "AiContextIR",
    "CsvSourceIR",
    "DatasourceIR",
    "DatasourceSourceLocation",
    "DuckDBSecret",
    "EntitySourceIR",
    "EnvRef",
    "JsonBodyParam",
    "JsonQueryParamValue",
    "JsonSourceIR",
    "ParquetSourceIR",
    "QueryParamScalar",
    "QueryParamScalarList",
    "SourceParamIR",
    "TableLookupBackend",
    "TableSourceIR",
    "backend_errors",
    "backend_failure_summary",
    "bind_resolver",
    "check_binding",
    "credential_labels",
    "current_resolver",
    "env",
    "http_bearer_secret",
    "http_headers_secret",
    "injected_values",
    "json_body_to_string",
    "json_source_param_names",
    "operation_context",
    "redact",
    "s3_secret",
    "source_name",
    "source_to_dict",
]
