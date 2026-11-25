"""Closed HTTP route declarations and generated OpenAPI 3.1 schemas."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from types import UnionType
from typing import Literal, Union, get_args, get_origin, get_type_hints

from marivo._kernel.ai_context import AiContextIR
from marivo._kernel.environment import MARIVO_VERSION
from marivo._kernel.refs import SemanticKind
from marivo._kernel.temporal import InstantAnchor
from marivo.analysis.session.read_spi import (
    CoordinateExportColumn,
    DataType,
    DecimalDataType,
    DurationDataType,
    FieldExportColumn,
    FrameAxisSchema,
    FrameCalendarAxisSchema,
    FrameField,
    FrameFixedAxis,
    FrameIntervalAxisSchema,
    FrameLineage,
    FrameOrdinaryAxisSchema,
    FramePairedAxisSchema,
    FrameSchema,
    FrameSourceRead,
    ScalarDataType,
    SessionSummary,
    TimestampDataType,
)
from marivo.semantic import (
    DatasourceDefinition,
    DomainDefinition,
    EntityDefinition,
    FieldDefinition,
    MetricContributionClockBinding,
    MetricDefinition,
    MetricNoContributionClockBinding,
    RelationshipDefinition,
)
from marivo.semantic.spi import (
    DateParse,
    DependencyContext,
    HourPrefixParse,
    SampleIntervalIR,
    SnapshotVersioningIR,
    StrptimeParse,
    TimestampParse,
    ValidityVersioningIR,
)
from marivo.server.catalog_projection import DEFINITION_FIELDS
from marivo.server.frame_projection import _FIELDS
from marivo.server.wire import API_VERSION, STATUS, JsonObject, JsonValue

KINDS = tuple(kind.value for kind in SemanticKind)
MAX_SEARCH_QUERY_LENGTH = 512
DEFAULT_SEARCH_MIN_SIMILARITY = 0.6
MAX_BATCH_OBJECTS = 16
MAX_BATCH_MIB = 1
MAX_HELP_TARGETS = 12
MAX_HELP_TARGET_LENGTH = 256


@dataclass(frozen=True)
class Route:
    name: str
    path: str
    response: str
    summary: str
    query: tuple[str, ...] = ()
    method: Literal["GET", "POST"] = "GET"
    description: str = ""
    body: str | None = None

    def match(self, path: str) -> dict[str, str] | None:
        pattern = re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", self.path)
        match = re.fullmatch(pattern, path)
        return None if match is None else match.groupdict()


_PAGE = ("limit", "cursor")
ROUTES = (
    Route("info", "/v2/info", "Info", "Read service, Store and Catalog status"),
    Route("openapi", "/v2/openapi.json", "OpenAPI", "Read the HTTP protocol schema"),
    Route(
        "objects",
        "/v2/semantic/objects",
        "ObjectDirectory",
        "Browse or search current semantic objects",
        ("query", "min_similarity", "kind", "domain", *_PAGE),
        description=(
            "Omit query to browse in canonical ID order. Text search uses Granite vectors. "
            "Apply kind and domain filters before ranking up to 30 vector candidates at or above "
            f"min_similarity (default {DEFAULT_SEARCH_MIN_SIMILARITY}). "
            "Exact ID or path matches within the filters come first, including outside the "
            "candidate window. "
            "Continue with the same query, similarity threshold, filters and limit until "
            "next_cursor is null."
        ),
    ),
    Route(
        "objects_batch",
        "/v2/semantic/objects/batch",
        "ObjectBatch",
        "Read several current semantic definitions",
        method="POST",
        description=(
            f"Send up to {MAX_BATCH_OBJECTS} canonical kind:path IDs. Items keep request order; each "
            "found item has the same object as GET /v2/semantic/objects/{id}, and an absent ID "
            f"reports not_found without failing the batch. The response is limited to {MAX_BATCH_MIB} "
            "MiB; request fewer IDs when it returns response_too_large."
        ),
        body="ObjectBatchRequest",
    ),
    Route(
        "object",
        "/v2/semantic/objects/{id}",
        "SemanticObject",
        "Read a current semantic definition",
    ),
    Route(
        "related",
        "/v2/semantic/objects/{id}/related",
        "RelatedDirectory",
        "List semantic dependencies or dependents",
        ("relation", *_PAGE),
    ),
    Route(
        "datasource_properties",
        "/v2/semantic/objects/{id}/datasource-properties",
        "DatasourceProperties",
        "Read approved datasource configuration and credential references from the current Catalog snapshot",
    ),
    Route(
        "reload",
        "/v2/semantic/reload",
        "Reload",
        "Reload the semantic Catalog",
        method="POST",
        description=(
            "Requires the reload token (MARIVO_API_RELOAD_TOKEN); the read token returns 403 "
            "forbidden, and a service started without a reload token disables reload. "
            "Send an empty body to load the Catalog and update vectors for new or changed search "
            "text. An active load returns 409 catalog_load_in_progress. The service owns the load, "
            "which continues after a client disconnect until its deadline. Saved results remain fixed."
        ),
    ),
    Route(
        "help",
        "/v2/help",
        "HelpBatch",
        "Read live Help for canonical targets",
        ("target",),
        description=(
            f"Repeat target for up to {MAX_HELP_TARGETS} complete canonical Help targets, read in "
            "request order. Each item returns the same page as marivo.help(target), plus the exact "
            "Help targets it links. An unregistered target reports its "
            "registered candidates without failing other targets. Help does not execute examples, "
            "create Sessions or read sources."
        ),
    ),
    Route("sessions", "/v2/sessions", "SessionDirectory", "List saved Sessions", _PAGE),
    Route(
        "frames", "/v2/sessions/{session_id}/frames", "FrameDirectory", "List saved Frames", _PAGE
    ),
    Route(
        "frame",
        "/v2/stores/{store_id}/sessions/{session_id}/frames/{artifact_id}",
        "FrameRead",
        "Read one exact saved AnalysisFrame result",
        _PAGE,
        description=(
            "Omit limit and cursor to read the complete saved result, including periods. "
            "Send limit, cursor or both to read one ordered page of rows and complete keys with "
            "the same metadata; continue with the same limit until next_cursor is null."
        ),
    ),
    Route(
        "dataframe",
        "/v2/dataframes/{result_id}",
        "DataFrameReport",
        "Read one exact saved DataFrame result",
    ),
)

STRING: JsonObject = {"type": "string"}
INT: JsonObject = {"type": "integer"}
BOOL: JsonObject = {"type": "boolean"}
NULL: JsonObject = {"type": "null"}
NUMBER: JsonObject = {"type": "number"}
DATETIME: JsonObject = {"type": "string", "format": "date-time"}
TICKS: JsonObject = {"type": "string", "pattern": r"^-?[0-9]+$"}
DECIMAL: JsonObject = {"type": "string", "pattern": r"^-?[0-9]+(?:\.[0-9]+)?$"}
UNITS: JsonObject = {"enum": ["s", "ms", "us", "ns"]}


def ref(name: str) -> JsonObject:
    return {"$ref": "#/components/schemas/" + name}


def arr(item: JsonObject) -> JsonObject:
    return {"type": "array", "items": item}


def mapping(item: JsonObject) -> JsonObject:
    return {"type": "object", "additionalProperties": item}


def either(*variants: JsonObject) -> JsonObject:
    return {"anyOf": list(variants)}


def nullable(item: JsonObject) -> JsonObject:
    return either(item, NULL)


def literal(value: str) -> JsonObject:
    return {"type": "string", "const": value}


def record(**fields: JsonObject) -> JsonObject:
    return {
        "type": "object",
        "properties": dict(fields.items()),
        "required": list(fields),
        "additionalProperties": False,
    }


_NESTED: dict[type[object], str] = {
    **_FIELDS,
    **DEFINITION_FIELDS,
    FrameFixedAxis: "axis key origins",
    AiContextIR: "business_definition guardrails aliases",
    DependencyContext: "id business_definition guardrails",
    MetricContributionClockBinding: "branch source field path anchor",
    MetricNoContributionClockBinding: "branch source root reason",
    SampleIntervalIR: "count unit",
    DateParse: "kind timezone",
    TimestampParse: "kind timezone",
    StrptimeParse: "kind format timezone",
    HourPrefixParse: "kind prefix",
    SnapshotVersioningIR: "kind partition_field timezone",
    ValidityVersioningIR: "kind valid_from valid_to interval open_end",
}


def _annotation(owner: type[object], name: str) -> object:
    annotation = get_type_hints(owner).get(name)
    if annotation is None:
        getter = getattr(owner, name).fget
        annotation = get_type_hints(getter)["return"]
    return annotation


_PRIMITIVE_SCHEMAS: dict[type, JsonObject] = {
    datetime: DATETIME,
    InstantAnchor: DATETIME,
    date: {"type": "string", "format": "date"},
    timedelta: record(unit=literal("us"), ticks=TICKS),
    str: STRING,
    int: INT,
    bool: BOOL,
    float: NUMBER,
    type(None): NULL,
}


def _type(annotation: object) -> JsonObject:
    if isinstance(annotation, type) and annotation in _NESTED:
        return ref(annotation.__name__)
    if annotation is FrameAxisSchema:
        return either(
            *(
                ref(variant.__name__)
                for variant in (
                    FrameOrdinaryAxisSchema,
                    FrameCalendarAxisSchema,
                    FrameIntervalAxisSchema,
                    FramePairedAxisSchema,
                )
            )
        )
    if annotation in (ScalarDataType, DecimalDataType, TimestampDataType, DurationDataType):
        return ref(annotation.__name__)
    primitive = _PRIMITIVE_SCHEMAS.get(annotation) if isinstance(annotation, type) else None
    if primitive is not None:
        return primitive
    origin, args = get_origin(annotation), get_args(annotation)
    if origin in (Union, UnionType):
        return either(*(_type(arg) for arg in args))
    if origin is Literal:
        return {"enum": list(args)}
    if origin is Mapping and args[0] is str:
        return mapping(_type(args[1]))
    if origin is tuple:
        if len(args) == 2 and args[1] is Ellipsis:
            return arr(_type(args[0]))
        return {
            "type": "array",
            "prefixItems": [_type(arg) for arg in args],
            "minItems": len(args),
            "maxItems": len(args),
        }
    raise TypeError(f"Missing v2 schema for {annotation!r}")


def _nested() -> dict[str, JsonObject]:
    result = {}
    roles: dict[type[object], JsonObject] = {
        FrameOrdinaryAxisSchema: {"enum": ["field", "identity"]},
        FrameCalendarAxisSchema: literal("calendar"),
        FrameIntervalAxisSchema: literal("interval"),
        FramePairedAxisSchema: literal("paired"),
    }
    for owner, names in _NESTED.items():
        fields: dict[str, JsonObject] = {}
        for name in names.split():
            if owner is FrameField and name == "dtype":
                fields[name] = _type(DataType)
            elif owner is FrameFixedAxis and name == "key":
                fields[name] = arr(ref("ScalarValue"))
            elif name == "role" and owner in roles:
                fields[name] = roles[owner]
            else:
                fields[name] = _type(_annotation(owner, name))
        if owner is EntityDefinition:
            fields["source"] = either(
                record(
                    kind=literal("table"),
                    table=nullable(STRING),
                    database=either(STRING, arr(STRING), NULL),
                ),
                record(kind={"enum": ["csv", "parquet", "json"]}),
            )
        result[owner.__name__] = record(**fields)
    return result


def _directory(item: str, **extra: JsonObject) -> JsonObject:
    return record(
        items=arr(ref(item)), limit=INT, has_more=BOOL, next_cursor=nullable(STRING), **extra
    )


def _frame_schemas() -> dict[str, JsonObject]:
    layout = arr(either(ref(CoordinateExportColumn.__name__), ref(FieldExportColumn.__name__)))
    frame_summary = {
        "ref": ref("FrameRef"),
        "description": nullable(STRING),
        "committed_at": DATETIME,
        "schema": ref(FrameSchema.__name__),
    }
    return {
        "FrameRef": record(
            schema=literal("marivo.frame_ref/v2"),
            store_id=STRING,
            session_id=STRING,
            artifact_id=STRING,
        ),
        "FrameSummary": record(**frame_summary),
        "FrameReport": record(
            kind=literal("analysis_frame"),
            **frame_summary,
            lineage=ref(FrameLineage.__name__),
            source_reads=arr(ref(FrameSourceRead.__name__)),
            semantic_version=nullable(STRING),
            data=record(
                layout=layout,
                coordinates=mapping(arr(ref("ScalarValue"))),
                rows=arr(arr(ref("Cell"))),
                row_count=INT,
            ),
            periods=arr(
                record(
                    target=either(
                        record(kind=literal("axis"), axis_token=STRING),
                        record(kind=literal("comparison"), comparison_id=STRING),
                    ),
                    items=arr(
                        either(
                            ref("CalendarPeriod"),
                            ref("IntervalPeriod"),
                            ref("PairedPeriod"),
                            ref("ComparisonPeriod"),
                        )
                    ),
                )
            ),
        ),
        "FramePageReport": record(
            kind=literal("analysis_frame_page"),
            **frame_summary,
            lineage=ref(FrameLineage.__name__),
            source_reads=arr(ref(FrameSourceRead.__name__)),
            semantic_version=nullable(STRING),
            data=record(
                layout=layout,
                coordinates=mapping(arr(ref("ScalarValue"))),
                rows=arr(arr(ref("Cell"))),
                row_count=INT,
                total_count=INT,
                limit=INT,
                has_more=BOOL,
                next_cursor=nullable(STRING),
            ),
        ),
        "FrameRead": either(ref("FrameReport"), ref("FramePageReport")),
        "DataFrameRef": record(
            schema=literal("marivo.dataframe_ref/v2"), project_root=STRING, result_id=STRING
        ),
        "DataFrameType": either(
            record(
                kind={
                    "enum": [
                        "null",
                        "boolean",
                        "string",
                        "date",
                        "int8",
                        "int16",
                        "int32",
                        "int64",
                        "uint8",
                        "uint16",
                        "uint32",
                        "uint64",
                        "float32",
                        "float64",
                    ]
                }
            ),
            record(kind=literal("decimal"), precision=INT, scale=INT),
            record(kind=literal("timestamp"), unit=UNITS, timezone=nullable(STRING)),
            record(kind=literal("duration"), unit=UNITS),
        ),
        "DataFrameReport": record(
            kind=literal("dataframe"),
            ref=ref("DataFrameRef"),
            committed_at=DATETIME,
            schema=record(columns=arr(record(name=STRING, dtype=ref("DataFrameType")))),
            data=record(layout=arr(STRING), rows=arr(arr(ref("ScalarValue"))), row_count=INT),
        ),
    }


def _scalar_schemas() -> tuple[dict[str, JsonObject], dict[str, JsonObject]]:
    scalar_kinds = ("boolean", "string", "int64", "float64", "date")
    scalar_values = (BOOL, STRING, TICKS, either(NUMBER, ref("NonFiniteFloat")), _type(date))
    types: dict[str, JsonObject] = {
        "ScalarDataType": record(kind={"enum": list(scalar_kinds)}),
        "DecimalDataType": record(kind=literal("decimal"), precision=INT, scale=INT),
        "TimestampDataType": record(
            kind=literal("timestamp"), unit=UNITS, timezone=nullable(STRING)
        ),
        "DurationDataType": record(kind=literal("duration"), unit=UNITS),
    }
    typed_scalar = either(
        *(
            record(dtype=record(kind=literal(kind)), value=nullable(value))
            for kind, value in zip(scalar_kinds, scalar_values, strict=True)
        ),
        record(dtype=ref("DecimalDataType"), value=nullable(DECIMAL)),
        record(dtype=ref("TimestampDataType"), value=nullable(STRING)),
        record(dtype=ref("DurationDataType"), value=nullable(TICKS)),
    )
    return types, {
        "NonFiniteFloat": record(float={"enum": ["nan", "inf", "-inf"]}),
        "ScalarValue": either(STRING, BOOL, NUMBER, NULL, ref("NonFiniteFloat")),
        "TypedScalar": typed_scalar,
        "Cell": either(ref("ScalarValue"), ref("TypedScalar"), arr(ref("ScalarValue"))),
    }


def _period_schemas() -> dict[str, JsonObject]:
    key = arr(ref("TypedScalar"))
    endpoint = either(ref("CalendarPeriod"), ref("IntervalPeriod"))
    return {
        "CalendarPeriod": record(
            kind=literal("calendar"),
            key=key,
            timezone=STRING,
            label=ref("TypedScalar"),
            ordinal=INT,
            nominal_ordinal=INT,
            selection={"enum": ["full", "prefix", "partial", "unavailable"]},
            cutoff=nullable(STRING),
        ),
        "IntervalPeriod": record(
            kind=literal("interval"), key=key, timezone=STRING, start=DATETIME, end=DATETIME
        ),
        "PairedPeriod": record(
            kind=literal("paired"), key=key, left=nullable(endpoint), right=nullable(endpoint)
        ),
        "ComparisonPeriod": record(
            kind=literal("comparison"),
            key=key,
            current=endpoint,
            baseline=nullable(endpoint),
            absent_reason=nullable({"enum": ["period_absent", "cutoff_absent", "unmatched"]}),
        ),
    }


def _catalog_schemas() -> dict[str, JsonObject]:
    summary = {
        "id": STRING,
        "path": STRING,
        "name": STRING,
        "domain": nullable(STRING),
        "business_definition": nullable(STRING),
    }
    definitions = {
        "datasource": DatasourceDefinition,
        "domain": DomainDefinition,
        "entity": EntityDefinition,
        "metric": MetricDefinition,
        "relationship": RelationshipDefinition,
        "dimension": FieldDefinition,
        "measure": FieldDefinition,
        "time_dimension": FieldDefinition,
    }
    provenance = record(source_file=nullable(STRING), source_line=INT, python_symbol=STRING)
    return {
        "SemanticSummary": record(**summary, kind={"enum": list(KINDS)}),
        "SemanticObject": either(
            *(
                record(
                    **summary,
                    kind=literal(kind),
                    definition=ref(definition.__name__),
                    provenance=provenance,
                )
                for kind, definition in definitions.items()
            )
        ),
        "ObjectDirectory": _directory("SemanticSummary", kinds=arr(STRING), domains=arr(STRING)),
        "ObjectBatchRequest": record(
            ids={
                "type": "array",
                "items": STRING,
                "minItems": 1,
                "maxItems": MAX_BATCH_OBJECTS,
                "description": "Canonical kind:path identities in the desired order.",
            }
        ),
        "ObjectBatch": record(
            items=arr(
                either(
                    record(id=STRING, status=literal("found"), object=ref("SemanticObject")),
                    record(id=STRING, status=literal("not_found"), repair=STRING),
                )
            )
        ),
        "RelatedDirectory": _directory("SemanticSummary", outside_scope=arr(STRING)),
        "DatasourceProperties": record(
            backend_type=STRING,
            wall_clock_timezone=nullable(STRING),
            properties={
                "type": "object",
                "additionalProperties": either(STRING, INT, BOOL, arr(STRING)),
            },
            env_refs=mapping(STRING),
            has_omitted_fields=BOOL,
        ),
    }


def _schemas() -> dict[str, JsonObject]:
    data_types, scalar_values = _scalar_schemas()
    session_fields = {
        name: _type(_annotation(SessionSummary, name))
        for name in [
            "name",
            "question",
            "timezone",
            "timezone_origin",
            "created_at",
            "updated_at",
            "artifact_count",
            "semantic_version",
        ]
    }
    return {
        **_nested(),
        **data_types,
        **_frame_schemas(),
        **scalar_values,
        **_period_schemas(),
        "Info": record(
            api_version={"type": "integer", "const": API_VERSION},
            marivo_version=STRING,
            store_id=nullable(STRING),
            catalog=record(
                loaded=BOOL,
                loaded_at=nullable(DATETIME),
                version=nullable(STRING),
                search=record(
                    mode={"type": "string", "const": "vector"},
                    state={"enum": ["building", "ready", "failed"]},
                    index_build_ms=nullable(
                        {
                            "type": "number",
                            "minimum": 0,
                            "description": "Index preparation after the Catalog document projection.",
                        }
                    ),
                ),
            ),
        ),
        "Reload": record(loaded_at=DATETIME, object_count=INT),
        "HelpBatch": record(
            items=arr(
                either(
                    record(
                        target=STRING,
                        status=literal("found"),
                        canonical_target=STRING,
                        kind=STRING,
                        text=STRING,
                        routes=arr(STRING),
                    ),
                    record(
                        target=STRING,
                        status={"enum": ["unknown", "ambiguous", "unavailable"]},
                        message=STRING,
                        candidates=arr(STRING),
                    ),
                )
            )
        ),
        "SessionSummary": record(session_id=STRING, **session_fields),
        "SessionDirectory": _directory("SessionSummary"),
        "FrameDirectory": _directory("FrameSummary"),
        **_catalog_schemas(),
        **{
            f"Error{status}": record(
                error=record(
                    code={"enum": [code for code, value in STATUS.items() if value == status]},
                    message=STRING,
                    location=STRING,
                    repair=STRING,
                    target=nullable(STRING),
                )
            )
            for status in sorted(set(STATUS.values()))
        },
    }


QUERY_SCHEMAS: dict[str, JsonObject] = {
    "query": {
        "type": "string",
        "minLength": 1,
        "maxLength": MAX_SEARCH_QUERY_LENGTH,
        "pattern": r"\S",
        "description": (
            "Printable text for vector search over IDs, paths, names, business definitions "
            "and aliases. Requires a configured Granite model. Leading and trailing spaces "
            "are trimmed."
        ),
    },
    "min_similarity": {
        "type": "number",
        "minimum": 0,
        "maximum": 1,
        "default": DEFAULT_SEARCH_MIN_SIMILARITY,
        "description": "Minimum cosine similarity for vector candidates. Requires query.",
    },
    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
    "cursor": {"type": "string", "minLength": 1, "maxLength": 16384},
    "kind": {"enum": list(KINDS)},
    "domain": {"type": "string", "minLength": 1},
    "relation": {"enum": ["dependencies", "dependents"]},
    "target": {
        "type": "array",
        "items": {
            "type": "string",
            "minLength": 1,
            "maxLength": MAX_HELP_TARGET_LENGTH,
            "pattern": r"^[a-z_][a-z0-9_.]*$",
        },
        "minItems": 1,
        "maxItems": MAX_HELP_TARGETS,
        "description": "Complete canonical Help target; repeat the parameter for several targets.",
    },
}


def openapi() -> JsonObject:
    schemas = _schemas()
    paths: JsonObject = {}
    for route in ROUTES:
        params: list[JsonValue] = [
            {"name": name, "in": "path", "required": True, "schema": STRING}
            for name in re.findall(r"\{(\w+)\}", route.path)
        ]
        params.extend(
            {
                "name": name,
                "in": "query",
                "required": name in ("relation", "target"),
                "schema": QUERY_SCHEMAS[name],
            }
            for name in route.query
        )
        success: JsonObject = (
            {"$ref": "https://spec.openapis.org/oas/3.1/schema/2022-10-07"}
            if route.name == "openapi"
            else ref(route.response)
        )
        responses: JsonObject = {
            "200": {"description": "Success", "content": {"application/json": {"schema": success}}},
            **{
                str(status): {
                    "description": "Structured service error",
                    "content": {"application/json": {"schema": ref(f"Error{status}")}},
                }
                for status in sorted(set(STATUS.values()))
            },
        }
        paths[route.path] = {
            route.method.lower(): {
                "operationId": route.name,
                "summary": route.summary,
                **({"description": route.description} if route.description else {}),
                "parameters": params,
                **({"security": [{"ReloadBearer": []}]} if route.name == "reload" else {}),
                **(
                    {
                        "requestBody": {
                            "required": True,
                            "content": {"application/json": {"schema": ref(route.body)}},
                        }
                    }
                    if route.body is not None
                    else {}
                ),
                "responses": responses,
            }
        }
    return {
        "openapi": "3.1.0",
        "info": {"title": "Marivo project data service", "version": MARIVO_VERSION},
        "security": [{"Bearer": []}],
        "components": {
            "securitySchemes": {
                "Bearer": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": "Read token (MARIVO_API_TOKEN) or the reload token.",
                },
                "ReloadBearer": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": "Reload token (MARIVO_API_RELOAD_TOKEN).",
                },
            },
            "schemas": dict(schemas.items()),
        },
        "paths": paths,
    }
