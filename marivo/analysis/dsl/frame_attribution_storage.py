"""Preserve exact per-output bindings across Frame publication and reopen."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from marivo._definition.attribution_wire import AttributionWireError
from marivo._definition.correspondence import CalendarCorrespondence
from marivo._definition.types import LiteralValue
from marivo._kernel.wire_types import matches_wire_type
from marivo.analysis.binding.saved_attribution import capture_observation, restore_observation
from marivo.analysis.core.frame_data import (
    CompletedFrameData,
    CompletedFrameResult,
    DerivationTarget,
    DerivedOutput,
    FrameDerivation,
    FrameKeyDependency,
    FrameNode,
    FrozenFrameKeyInput,
    MemoryFrameBacking,
    PreparedFrameAttribution,
    SourceFrameBinding,
    SourceMetric,
    StoredAttributionSource,
)
from marivo.analysis.core.frame_operations import AlignFrameValues, NamedFrameComparison
from marivo.analysis.dsl._frame_lifecycle import bind_frame_owner
from marivo.analysis.materialization.contracts import parse_timestamp
from marivo.analysis.materialization.frame_services import LocalFrameServices
from marivo.analysis.model.artifact_data import (
    ParquetHandle,
    SavedAttributionEndpoint,
    SavedAttributionKey,
    SavedAttributionOutput,
    SavedAttributionPairing,
    SavedAttributionSource,
    SavedFrameAttribution,
)
from marivo.analysis.model.errors import reject
from marivo.analysis.model.frame_contracts import frame_backing, frame_local
from marivo.analysis.model.frame_metadata import EvaluationRecord, FrameResultMetadata
from marivo.analysis.model.receipts import invalid
from marivo.datasource.spi import bind_resolver, check_binding
from marivo.semantic import load
from marivo.semantic.spi import CompiledSemanticState, catalog_state

if TYPE_CHECKING:
    from marivo.datasource.runtime_spi import DatasourceConnectionConfig

_CANNOT_SAVE = "source observation cannot be retained for cold attribution"
_SourceIdentity = tuple[int, tuple[int, ...]]
_Candidate = tuple[SavedAttributionSource | None, str | None, tuple[tuple[str, FrameNode], ...]]


def _key_payload_identity(key: SavedAttributionKey) -> tuple[object, ...]:
    return (
        key.data.schema,
        key.data.rows.payload_digest,
        tuple((part.name, part.schema, part.rows.payload_digest) for part in key.data.attachments),
    )


class _PayloadReads:
    def __init__(self, local: LocalFrameServices) -> None:
        self.local = local
        self.recipes: dict[ParquetHandle, tuple[str, ...]] = {}
        self.keys: dict[str, tuple[SavedAttributionKey, CompletedFrameData]] = {}
        self.checked_keys: set[SavedAttributionKey] = set()

    def recipe(self, source: StoredAttributionSource) -> str:
        recipes = self.recipes.get(source.recipes)
        if recipes is None:
            recipes = self.local.read_attribution_recipes(source.recipes)
            self.recipes[source.recipes] = recipes
        return recipes[source.recipe_index]

    def key(self, key: SavedAttributionKey) -> CompletedFrameData:
        known = self.keys.get(key.input_id)
        if key not in self.checked_keys:
            data = self.local.read_attribution_keys(key)
            if known is None:
                known = (key, data)
                self.keys[key.input_id] = known
            elif _key_payload_identity(known[0]) != _key_payload_identity(key):
                raise invalid("shared attribution key input has different saved content")
            self.checked_keys.add(key)
        assert known is not None
        return known[1]


class _Capture:
    def __init__(self, local: LocalFrameServices, version: str | None) -> None:
        self.local = local
        self.version = version
        self.sources: list[tuple[SavedAttributionSource, str]] = []
        self.keys: dict[str, CompletedFrameData] = {}
        self._payloads = _PayloadReads(local)
        self._candidates: dict[_SourceIdentity, _Candidate] = {}
        self._indexes: dict[_SourceIdentity, int] = {}

    def _identity(self, metric: SourceMetric) -> _SourceIdentity:
        source = metric.source
        if isinstance(source, SourceFrameBinding):
            return id(source.graph), tuple(id(dep.frame) for dep in source.frame_key_inputs)
        return id(source), ()

    def _candidate(self, metric: SourceMetric) -> _Candidate:
        identity = self._identity(metric)
        known = self._candidates.get(identity)
        if known is not None:
            return known
        source = metric.source
        result: _Candidate
        if isinstance(source, StoredAttributionSource):
            result = (source.source if self.version == source.semantic_version else None, None, ())
        elif self.version is None:
            result = (None, None, ())
        else:
            key_ids = tuple(dep.input_id for dep in source.frame_key_inputs)
            captured = capture_observation(source.graph, source.state, key_ids)
            result = (
                (None, None, ())
                if captured is None
                else (
                    *captured,
                    tuple((dep.input_id, dep.frame) for dep in source.frame_key_inputs),
                )
            )
        self._candidates[identity] = result
        return result

    def supports(self, metric: SourceMetric) -> bool:
        if any(
            not matches_wire_type(value, LiteralValue)
            for _, key in metric.fixed_axes
            for value in key
        ):
            return False
        saved, _, _ = self._candidate(metric)
        return saved is not None and ".".join(metric.path) in saved.quantities

    def endpoint(self, metric: SourceMetric) -> SavedAttributionEndpoint:
        identity = self._identity(metric)
        index = self._indexes.get(identity)
        if index is None:
            saved, recipe, frames = self._candidate(metric)
            assert saved is not None
            index = len(self.sources)
            self._indexes[identity] = index
            if isinstance(metric.source, StoredAttributionSource):
                recipe = self._payloads.recipe(metric.source)
                for key in metric.source.keys:
                    self.keys[key.input_id] = self._payloads.key(key)
            else:
                for input_id, frame in frames:
                    backing = frame_backing(frame)
                    assert isinstance(backing, MemoryFrameBacking)
                    self.keys[input_id] = backing.data
            assert recipe is not None
            self.sources.append((saved, recipe))
        return SavedAttributionEndpoint(
            index, metric.path, metric.axis_positions, metric.fixed_axes
        )


def prepare_attribution(
    local: LocalFrameServices, declaration: FrameDerivation | None
) -> PreparedFrameAttribution | None:
    if declaration is None:
        return None
    version = local.record().semantic_version if declaration.outputs else None
    capture = _Capture(local, version)
    outputs = []
    rejections = list(declaration.rejections)
    for output in declaration.outputs:
        target = output.target
        if not capture.supports(target.current) or (
            target.baseline is not None and not capture.supports(target.baseline)
        ):
            rejections.append((output.path, _CANNOT_SAVE))
            continue
        pairing = target.pairing
        outputs.append(
            SavedAttributionOutput(
                output.path,
                target.mode,
                capture.endpoint(target.current),
                capture.endpoint(target.baseline) if target.baseline is not None else None,
                None
                if pairing is None
                else SavedAttributionPairing(
                    pairing.alias if isinstance(pairing, NamedFrameComparison) else None,
                    pairing.pairs,
                    (pairing.match.kind, pairing.match.by) if pairing.match is not None else None,
                ),
                target.align_side,
            )
        )
    return PreparedFrameAttribution(
        version,
        tuple(capture.sources),
        tuple(outputs),
        tuple(rejections),
        tuple(capture.keys.items()),
    )


def load_attribution(
    saved: SavedFrameAttribution | None, connection: DatasourceConnectionConfig
) -> FrameDerivation | None:
    """Attach inert routes to a reopened Frame. This step performs no I/O."""
    if saved is None:
        return None
    version = saved.semantic_version
    recipes = saved.recipes
    keys = {key.input_id: key for key in saved.keys}
    sources = (
        tuple(
            StoredAttributionSource(
                version,
                source,
                recipes,
                index,
                tuple(keys[key] for key in source.key_inputs),
                connection,
            )
            for index, source in enumerate(saved.sources)
        )
        if version is not None and recipes is not None
        else ()
    )

    def metric(endpoint: SavedAttributionEndpoint) -> SourceMetric:
        return SourceMetric(
            sources[endpoint.source_index],
            endpoint.path,
            endpoint.axis_positions,
            endpoint.fixed_axes,
        )

    def output(item: SavedAttributionOutput) -> DerivedOutput:
        pairing = item.pairing
        match = (
            CalendarCorrespondence(*pairing.match)
            if pairing is not None and pairing.match is not None
            else None
        )
        return DerivedOutput(
            item.path,
            DerivationTarget(
                item.mode,
                metric(item.current),
                metric(item.baseline) if item.baseline is not None else None,
                None
                if pairing is None
                else AlignFrameValues(pairing.pairs, match)
                if pairing.alias is None
                else NamedFrameComparison(pairing.alias, pairing.pairs, match),
                item.align_side,
            ),
        )

    return FrameDerivation(tuple(output(item) for item in saved.outputs), saved.rejections)


class _Restore:
    def __init__(self, parent: FrameNode, local: LocalFrameServices) -> None:
        self.parent = parent
        self.local = local
        self.record = local.record()
        self.payloads = _PayloadReads(local)
        self.bindings: dict[int, SourceFrameBinding] = {}
        self.states: dict[int, CompiledSemanticState] = {}
        self.keys: dict[str, FrameKeyDependency] = {}

    def _state(self, source: StoredAttributionSource) -> CompiledSemanticState:
        if self.record.semantic_version != source.semantic_version:
            raise AttributionWireError(
                "saved observation differs from the Session semantic version"
            )
        resolver = source.connection.resolver
        state = self.states.get(id(resolver))
        if state is None:
            check_binding(resolver)
            with bind_resolver(resolver):
                catalog = load(
                    workspace_dir=self.local.project_root, version=source.semantic_version
                )
            state = catalog_state(catalog)
            self.states[id(resolver)] = state
        return state

    def _key(self, key: SavedAttributionKey) -> FrameKeyDependency:
        data = self.payloads.key(key)
        previous = self.keys.get(key.input_id)
        if previous is not None:
            return previous
        result = CompletedFrameResult(
            data,
            FrameResultMetadata(
                key.input_id, EvaluationRecord(parse_timestamp(self.record.created_at), (), ())
            ),
        )
        frame = bind_frame_owner(
            type(self.parent), self.local, data.schema, MemoryFrameBacking(result), key.input_id
        )
        captured = FrozenFrameKeyInput(key.input_id, frame)
        self.keys[key.input_id] = captured
        return captured

    def metric(self, metric: SourceMetric) -> SourceMetric:
        source = metric.source
        if isinstance(source, SourceFrameBinding):
            return metric
        binding = self.bindings.get(id(source))
        if binding is None:
            state = self._state(source)
            graph = restore_observation(
                source.source,
                self.payloads.recipe(source),
                state,
                self.local.owner,
                self.record.report_timezone_name,
            )
            binding = SourceFrameBinding(
                graph, state, source.connection, tuple(self._key(key) for key in source.keys)
            )
            self.bindings[id(source)] = binding
        return replace(metric, source=binding)

    def output(self, output: DerivedOutput) -> DerivedOutput:
        target = output.target
        return replace(
            output,
            target=replace(
                target,
                current=self.metric(target.current),
                baseline=self.metric(target.baseline)
                if target.mode != "level" and target.baseline is not None
                else None,
            ),
        )


def resolve_attribution(parent: FrameNode, declaration: FrameDerivation) -> FrameDerivation:
    """Restore saved routes only after explicit attribute validation selects them."""
    if all(
        isinstance(metric.source, SourceFrameBinding)
        for output in declaration.outputs
        for metric in (
            output.target.current,
            output.target.baseline if output.target.mode != "level" else None,
        )
        if metric is not None
    ):
        return declaration
    local = frame_local(parent)
    assert isinstance(local, LocalFrameServices)
    restore = _Restore(parent, local)
    try:
        return replace(
            declaration, outputs=tuple(restore.output(item) for item in declaration.outputs)
        )
    except AttributionWireError as error:
        reject(
            "saved observations in this Session's pinned semantic scope",
            str(error),
            "Restore the original semantic version and saved Frame, or build an explicit observation with the intended inputs.",
            "frame.attribute",
            canonical_id="analysis_frame.attribute",
        )
