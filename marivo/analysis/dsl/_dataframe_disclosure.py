"""Native disclosure for result preparation, plain-table persistence and fixed references."""

from marivo.analysis.dsl.source_requirements import required_datasources
from marivo.analysis.materialization.carriers.dataframe_result import DataFrameResult
from marivo.analysis.model.disclosure import (
    Descriptor,
    DisclosureProvider,
    ExampleInput,
    ExportInput,
    bind,
    operation,
    value_type,
)
from marivo.analysis.model.disclosure import ParameterInput as P
from marivo.analysis.model.result_reference import DataFrameReference, FrameReference
from marivo.analysis.results import find_dataframe_reference, persist_dataframe, read_dataframe


def _datasource_requirements() -> Descriptor:
    return operation(
        "required_datasources",
        "mv.required_datasources",
        required_datasources,
        summary="Resolve declared datasource IDs for materializing one Frame.",
        related=("analysis_frame.persist", "analysis_frame.source_reads"),
        parameters=(P("frame", "One AnalysisFrame output to inspect.", ("analysis_frame",)),),
        output="frozenset[str]",
        constraints=(
            "Inspect each output separately. Fixed inputs and source-free expressions yield an empty set. Explicit attribution can add fresh dependencies.",
            "IDs include sources needed to prepare physical schemas. Check authorization before execution.",
        ),
        effects="Read captured bindings without opening sources, resolving credentials, reading payloads or materializing data.",
        failures=(
            "AnalysisError: follow the repair for an unresolved dependency or missing JSON request parameter before dispatch.",
        ),
        example=ExampleInput(
            "import marivo.analysis as mv\nresult = mv.required_datasources(frame)",
            ("frame",),
            "result",
            "frozenset[str]",
        ),
        discovery_group="execution",
    )


def _find_dataframe_reference() -> Descriptor:
    return operation(
        "find_dataframe_reference",
        "mv.find_dataframe_reference",
        find_dataframe_reference,
        summary="Find one committed DataFrame reference by request key in its project.",
        parameters=(
            P("request_key", "Nonempty UTF-8 string originally passed to persist_dataframe."),
            P("project_root", "Existing project directory; omission discovers the project."),
        ),
        output="DataFrameReference | None",
        constraints=(
            "None means no commit for the key. Storage or integrity errors raise AnalysisError.",
        ),
        effects="Read request and snapshot metadata without loading rows or creating state.",
        failures=("AnalysisError: check the project location, saved files and read permissions.",),
        example=ExampleInput(
            "import marivo.analysis as mv\nresult = mv.find_dataframe_reference('task-42:summary')",
            (),
            "result",
            "DataFrameReference | None",
        ),
        discovery_group="results",
        related=("persist_dataframe", "read_dataframe"),
    )


def provider() -> DisclosureProvider:
    descriptors: list[Descriptor] = [
        _datasource_requirements(),
        operation(
            "persist_dataframe",
            "mv.persist_dataframe",
            persist_dataframe,
            summary="Explicitly save one immutable pandas table without an Analysis Session.",
            parameters=(
                P("frame", "Table with default unnamed RangeIndex and supported scalar columns."),
                P("project_root", "Exact existing destination; omission discovers the project."),
                P(
                    "request_key",
                    "Optional nonempty UTF-8 key for one immutable request in this project.",
                    ("find_dataframe_reference",),
                ),
            ),
            output="DataFrameReference",
            constraints=(
                "Without a key, each call saves a new version. With a key, the first commit wins and other attempts return its reference.",
                "The reference captures the resolved absolute project_root and exact result_id for subsequent local reads.",
            ),
            effects="Write one complete Parquet snapshot under the project .marivo directory.",
            failures=("AnalysisError: repair the table structure or destination permissions.",),
            example=ExampleInput(
                "import pandas as pd\nimport marivo.analysis as mv\nresult = mv.persist_dataframe(pd.DataFrame({'orders': [12, 7]}))",
                (),
                "result",
                "DataFrameReference",
            ),
            discovery_group="execution",
            related=("read_dataframe", "find_dataframe_reference"),
        ),
        _find_dataframe_reference(),
        operation(
            "read_dataframe",
            "mv.read_dataframe",
            read_dataframe,
            summary="Read a complete fixed pandas snapshot by its exact saved reference.",
            parameters=(
                P(
                    "reference",
                    "Saved DataFrameReference or its original three-field to_dict() dictionary with captured absolute project_root and result_id.",
                ),
            ),
            output="DataFrameResult",
            constraints=(
                "Complete local read or AnalysisError; memory grows with the full result. No HTTP limits or pagination.",
                "Use only the captured local project path; no current-directory discovery or location override. The path must be accessible on this filesystem.",
                "No Session, Catalog, sources, HTTP server, state creation or producer replay.",
                "Reject bare IDs, paths, JSON strings, extra reference fields and AnalysisFrame references.",
            ),
            effects="Read and validate one saved snapshot; close its file before returning detached data and metadata.",
            failures=(
                "AnalysisError: check the exact reference, project, file integrity and read permissions; follow repair.",
            ),
            example=ExampleInput(
                "import pandas as pd\nimport marivo.analysis as mv\nreference = mv.persist_dataframe(pd.DataFrame({'orders': [12, 7]}))\nresult = mv.read_dataframe(reference.to_dict())\nresult.show()",
                (),
                "result",
                "DataFrameResult",
            ),
            discovery_group="results",
            related=("dataframe_result", "dataframe_result.to_pandas", "persist_dataframe"),
        ),
        value_type(
            "dataframe_result",
            DataFrameResult,
            summary="Complete immutable plain-table values and saved identity, UTC commit time, row count and Arrow schema.",
            acquisition="Use mv.read_dataframe(reference); direct construction is unsupported.",
            producers=("read_dataframe",),
            consumers=("dataframe_result.to_pandas",),
            constraints=(
                "No retained files or implicit reads. schema contains ordered physical types without internal metadata; row_count includes zero-column rows.",
                "Commit time is save time, not business freshness. No inferred units, lineage, periods or source metadata.",
            ),
        ),
        operation(
            "dataframe_result.to_pandas",
            "result.to_pandas",
            DataFrameResult.to_pandas,
            bindings=(bind(DataFrameResult.to_pandas, DataFrameResult),),
            summary="Export the complete table with isolated buffers and exact saved Arrow-backed types.",
            parameters=(),
            output="pandas.DataFrame",
            constraints=(
                "Unnamed default RangeIndex and empty attrs. Preserve saved order, nulls, large integers, Decimal precision and timestamp/duration units and timezone.",
                "Each export is independently mutable. Original pandas dtype containers and attrs are not reconstructed; convert explicitly for arithmetic.",
            ),
            effects="Copy complete captured data without I/O; memory grows with the complete table.",
            failures=(),
            example=ExampleInput(
                "table = result.to_pandas()", ("result",), "table", "pandas.DataFrame"
            ),
        ),
    ]
    return DisclosureProvider(
        "analysis.results",
        tuple(descriptors) + _reference_descriptors(),
        (
            ExportInput("required_datasources", required_datasources, "required_datasources"),
            ExportInput(
                "find_dataframe_reference", find_dataframe_reference, "find_dataframe_reference"
            ),
            ExportInput("persist_dataframe", persist_dataframe, "persist_dataframe"),
            ExportInput("read_dataframe", read_dataframe, "read_dataframe"),
            ExportInput("DataFrameResult", DataFrameResult, "dataframe_result"),
            ExportInput("FrameReference", FrameReference, "frame_reference"),
            ExportInput("DataFrameReference", DataFrameReference, "dataframe_reference"),
        ),
    )


def _reference_descriptors() -> tuple[Descriptor, ...]:
    descriptors: list[Descriptor] = []
    for owner, target, producer, finder, wire_type in (
        (
            FrameReference,
            "frame_reference",
            "analysis_frame.ref",
            "session.find_frame_reference",
            "FrameReferenceWire",
        ),
        (
            DataFrameReference,
            "dataframe_reference",
            "persist_dataframe",
            "find_dataframe_reference",
            "DataFrameReferenceWire",
        ),
    ):
        descriptors.append(
            value_type(
                target,
                owner,
                summary="Immutable local table locator with captured absolute project_root and exact result_id."
                if owner is DataFrameReference
                else "Immutable project-bound fixed result reference.",
                acquisition=f"Use {producer} or look up the original request with {finder}.",
                producers=(producer, finder),
                consumers=(target + ".to_dict", "results.service.http")
                + (("read_dataframe",) if owner is DataFrameReference else ()),
                constraints=(
                    "Use read_dataframe(reference) on the captured local filesystem path. No path override, discovery fallback, credentials or producer replay."
                    if owner is DataFrameReference
                    else "Identity only; no service URL, credentials, report or producer replay.",
                ),
            )
        )
        descriptors.append(
            operation(
                target + ".to_dict",
                "reference.to_dict",
                owner.to_dict,
                bindings=(bind(owner.to_dict, owner),),
                summary="Export a fresh concrete wire reference.",
                parameters=(),
                output=wire_type,
                constraints=("No I/O; modifying the dictionary cannot modify the reference.",),
                effects="Copy captured identity fields.",
                failures=(),
                example=ExampleInput(
                    "result = reference.to_dict()", ("reference",), "result", "dict"
                ),
            )
        )
    return tuple(descriptors)
