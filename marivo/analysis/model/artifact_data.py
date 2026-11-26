"""Terminal output contracts, independent of semantic definitions and graphs.

Publication owns final pandas tables. Saved data owns only committed Parquet
receipts; neither representation retains execution state or an Arrow table.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from marivo._definition.types import LiteralValue
from marivo.analysis.model.coordinate_schema import coordinate_attachment_schemas
from marivo.analysis.model.data_schema import DataAxis, DataSchema
from marivo.analysis.model.data_types import DataColumn, ScalarDataType, require_data_text
from marivo.analysis.model.errors import reject
from marivo.analysis.model.frame_integrity import validate_current_facts
from marivo.analysis.model.frame_metadata import StoredFrameMetadata
from marivo.analysis.model.frame_structure import require_complete_structure
from marivo.analysis.model.lineage import validate
from marivo.analysis.model.method_targets import FrameMethodTarget
from marivo.analysis.model.receipts import LocalReceipt, invalid


@dataclass(frozen=True, slots=True)
class ParquetHandle:
    """Receipt for committed data; opening the handle never reads its rows."""

    receipt: LocalReceipt
    payload_digest: str = ""

    def __post_init__(self) -> None:
        if type(self.receipt) is not LocalReceipt:
            reject(
                "a committed local Parquet receipt",
                type(self.receipt).__name__,
                "Publish the output before constructing its data handle.",
                "artifact.rows",
            )


@dataclass(frozen=True, slots=True)
class SavedAttachment:
    """An explicit output table, encoded under the same Artifact transaction."""

    name: str
    schema: DataSchema
    rows: ParquetHandle

    def __post_init__(self) -> None:
        require_data_text(self.name, "artifact.attachment")
        if type(self.schema) is not DataSchema or type(self.rows) is not ParquetHandle:
            reject(
                "saved output schema and receipt",
                self.name,
                "Publish the attachment.",
                "artifact.attachment",
            )


METHOD_PAYLOAD_SCHEMA = DataSchema(
    (DataAxis("method.entry", (DataColumn("entry", "entry", ScalarDataType("int64"), False),)),),
    (
        DataColumn("kind", "kind", ScalarDataType("string"), False),
        DataColumn("record", "record", ScalarDataType("string"), False),
    ),
    (),
    value_paths=(("kind",), ("record",)),
)


@dataclass(frozen=True, slots=True)
class SavedFrameMethodFacts:
    """Bounded owned method descriptor; construction never opens payload files."""

    kind: Literal["attribute"]
    origin_result_id: str
    output_schema: DataSchema
    parent_axis_count: int
    parent_count: int
    coordinate_count: int
    coordinate_row_count: int
    facts_digest: str
    payload: SavedAttachment
    parent_schema: DataSchema
    targets: tuple[FrameMethodTarget, ...]

    def __post_init__(self) -> None:
        require_data_text(self.origin_result_id, "artifact.method.origin")
        if (
            type(self.targets) is not tuple
            or not self.targets
            or any(type(target) is not FrameMethodTarget for target in self.targets)
        ):
            reject(
                "immutable closed original target directory",
                type(self.targets).__name__,
                "Preserve the complete target mapping.",
                "artifact.method",
            )
        if (
            type(self.parent_schema) is not DataSchema
            or self.parent_schema.axes != self.output_schema.axes[: self.parent_axis_count]
        ):
            reject(
                "the original complete parent schema",
                self.origin_result_id,
                "Preserve the captured parent coordinate layout.",
                "artifact.method",
            )
        counts = (
            self.parent_axis_count,
            self.parent_count,
            self.coordinate_count,
            self.coordinate_row_count,
        )
        if (
            (type(self.kind), self.kind) != (str, "attribute")
            or type(self.output_schema) is not DataSchema
            or any(type(value) is not int or value < 0 for value in counts)
            or type(self.payload) is not SavedAttachment
            or type(self.facts_digest) is not str
            or len(self.facts_digest) != 64
            or any(c not in "0123456789abcdef" for c in self.facts_digest)
        ):
            reject(
                "a closed method descriptor with exact nonnegative counts and digest",
                type(self).__name__,
                "Retain the exact owned method attachment and descriptor.",
                "artifact.method",
            )
        require_complete_structure(self.output_schema)
        require_complete_structure(self.parent_schema)
        if (
            self.parent_axis_count > len(self.output_schema.axes)
            or (self.parent_axis_count == 0 and self.parent_count > 1)
            or self.coordinate_count
            != len(
                dict(
                    (
                        *coordinate_attachment_schemas(self.output_schema),
                        *coordinate_attachment_schemas(self.parent_schema),
                    )
                )
            )
            or (self.coordinate_count == 0 and self.coordinate_row_count != 0)
            or self.payload.schema != METHOD_PAYLOAD_SCHEMA
            or self.payload.rows.receipt.realized_row_count
            != self.parent_count + self.coordinate_count
        ):
            reject(
                "method counts and fixed attachment schema matching the original output",
                self.origin_result_id,
                "Preserve the complete descriptor without embedding parent or coordinate rows.",
                "artifact.method",
            )


@dataclass(frozen=True, slots=True)
class ArtifactData:
    schema: DataSchema
    rows: ParquetHandle
    attachments: tuple[SavedAttachment, ...] = ()

    def __post_init__(self) -> None:
        if type(self.attachments) is not tuple or any(
            type(item) is not SavedAttachment for item in self.attachments
        ):
            reject(
                "immutable saved output attachments",
                type(self.attachments).__name__,
                "Publish output attachments only.",
                "artifact.attachments",
            )
        if len({item.name for item in self.attachments}) != len(self.attachments):
            reject(
                "distinct attachment names",
                repr(tuple(item.name for item in self.attachments)),
                "Name each output attachment once.",
                "artifact.attachments",
            )
        if type(self.schema) is not DataSchema or type(self.rows) is not ParquetHandle:
            reject(
                "a data schema and committed Parquet handle",
                type(self).__name__,
                "Keep publication tables outside saved Artifact data.",
                "artifact.data",
            )


@dataclass(frozen=True, slots=True)
class SavedAttributionKey:
    """An owned key-only snapshot of a Frame-backed Population input."""

    input_id: str
    data: ArtifactData

    def __post_init__(self) -> None:
        layouts = dict(coordinate_attachment_schemas(self.data.schema))
        if (
            not self.input_id
            or self.data.schema != DataSchema(self.data.schema.axes, ())
            or layouts != {part.name: part.schema for part in self.data.attachments}
        ):
            raise invalid("invalid attribution key checkpoint")


@dataclass(frozen=True, slots=True)
class SavedAttributionSource:
    """Indexed observation and the key inputs it uses."""

    semantic_state: str
    quantities: tuple[str, ...]
    key_inputs: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.quantities or len(set(self.quantities)) != len(self.quantities):
            raise invalid("distinct saved observation outputs required")
        if len(set(self.key_inputs)) != len(self.key_inputs):
            raise invalid("duplicate saved observation key input")


ATTRIBUTION_RECIPE_SCHEMA = DataSchema(
    (
        DataAxis(
            "attribution.source", (DataColumn("source", "source", ScalarDataType("int64"), False),)
        ),
    ),
    (DataColumn("recipe", "recipe", ScalarDataType("string"), False),),
    value_paths=(("recipe",),),
)


@dataclass(frozen=True, slots=True)
class SavedAttributionEndpoint:
    source_index: int
    path: tuple[str, ...]
    axis_positions: tuple[tuple[int, int], ...]
    fixed_axes: tuple[tuple[int, tuple[LiteralValue, ...]], ...]


@dataclass(frozen=True, slots=True)
class SavedAttributionPairing:
    alias: str | None
    pairs: tuple[tuple[int, int], ...]
    match: tuple[Literal["ordinal", "years", "periods"], int] | None

    def __post_init__(self) -> None:
        if self.match is not None and self.match[0] == "ordinal" and self.match[1] != 0:
            raise invalid("ordinal attribution pairing cannot have an offset")


@dataclass(frozen=True, slots=True)
class SavedAttributionOutput:
    path: tuple[str, ...]
    mode: Literal["level", "absolute", "relative"]
    current: SavedAttributionEndpoint
    baseline: SavedAttributionEndpoint | None
    pairing: SavedAttributionPairing | None
    align_side: Literal["left", "right"] | None


@dataclass(frozen=True, slots=True)
class SavedFrameAttribution:
    """Per-output attribution bindings committed with fixed values."""

    semantic_version: str | None
    sources: tuple[SavedAttributionSource, ...]
    outputs: tuple[SavedAttributionOutput, ...]
    rejections: tuple[tuple[tuple[str, ...], str], ...]
    recipes: ParquetHandle | None
    keys: tuple[SavedAttributionKey, ...]

    def __post_init__(self) -> None:
        paths = tuple(output.path for output in self.outputs) + tuple(
            path for path, _ in self.rejections
        )
        if len(set(paths)) != len(paths) or any(not path for path in paths):
            raise invalid("duplicate or empty attribution output path")
        if self.sources:
            if (
                not self.semantic_version
                or self.recipes is None
                or self.recipes.receipt.realized_row_count != len(self.sources)
            ):
                raise invalid(
                    "saved attribution needs a pinned version and exact observation recipes"
                )
        elif self.recipes is not None:
            raise invalid("saved attribution recipes require their source inventory")
        keys = {key.input_id for key in self.keys}
        required_keys = {key for source in self.sources for key in source.key_inputs}
        if len(keys) != len(self.keys) or keys != required_keys:
            raise invalid("saved attribution must own exactly its key inputs")
        for output in self.outputs:
            if output.mode != "level" and (output.baseline is None or output.pairing is None):
                raise invalid("change attribution needs both endpoints and their pairing")
            for endpoint in (output.current, output.baseline):
                if endpoint is not None and (
                    not 0 <= endpoint.source_index < len(self.sources)
                    or ".".join(endpoint.path) not in self.sources[endpoint.source_index].quantities
                ):
                    raise invalid(
                        "saved attribution endpoint does not select an observation output"
                    )


@dataclass(frozen=True, slots=True)
class ArtifactManifest:
    store_id: str
    artifact_id: str
    session_id: str
    run_id: str
    data: ArtifactData
    metadata: StoredFrameMetadata
    method_facts: tuple[SavedFrameMethodFacts, ...] = ()
    description: str | None = None
    attribution: SavedFrameAttribution | None = None
    semantics_version: Literal["frame.v18"] = "frame.v18"

    @property
    def result_id(self) -> str:
        return self.metadata.result_id

    def __post_init__(self) -> None:
        if self.metadata.lineage is None:
            reject(
                "complete saved semantic lineage",
                "missing lineage",
                "Open a complete current-format Frame.",
                "frame.lineage",
            )
        validate(self.metadata.lineage, self.data.schema)
        validate_current_facts(self.data.schema)
        for name in ("store_id", "artifact_id", "session_id", "run_id"):
            require_data_text(getattr(self, name), f"artifact.{name}")
        if (
            (type(self.data), self.semantics_version) != (ArtifactData, "frame.v18")
            or type(self.metadata) is not StoredFrameMetadata
            or (self.description is not None and type(self.description) is not str)
            or type(self.method_facts) is not tuple
            or any(type(item) is not SavedFrameMethodFacts for item in self.method_facts)
        ):
            reject(
                "committed output data",
                type(self.data).__name__,
                "Use the committed manifest.",
                "artifact.manifest",
            )
        if len({item.origin_result_id for item in self.method_facts}) != len(self.method_facts):
            reject(
                "unique method origins",
                self.artifact_id,
                "Deduplicate equal origins before publication.",
                "artifact.methods",
            )
        require_complete_structure(self.data.schema)
        if self.attribution is not None and not set(self.data.schema.value_paths).issuperset(
            {output.path for output in self.attribution.outputs}
            | {path for path, _ in self.attribution.rejections}
        ):
            raise invalid("attribution paths differ from the committed output")
        layouts = dict(coordinate_attachment_schemas(self.data.schema))
        if set(layouts) != {part.name for part in self.data.attachments} or any(
            layouts[part.name] != part.schema for part in self.data.attachments
        ):
            reject(
                "complete frozen attachment layouts",
                self.artifact_id,
                "Retain exactly the declared coordinate attachments.",
                "artifact.manifest",
            )
