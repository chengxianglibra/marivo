"""Capture and bind source observations for explicit saved-Frame attribution."""

from __future__ import annotations

from marivo._definition.attribution_wire import (
    AttributionGeometry,
    AttributionQuantity,
    AttributionRecipe,
    AttributionWireError,
    decode_attribution_value,
    encode_attribution_value,
)
from marivo._definition.expressions import MetricNode
from marivo._definition.graph import direct_refs
from marivo._definition.query import ObserveQuery
from marivo._definition.types import CalendarCoordinate, ExactRef, IntervalCoordinate, Owner
from marivo._kernel.refs import SemanticKind
from marivo.analysis.binding.graph import BoundGraph
from marivo.analysis.binding.observe import bind_observation
from marivo.analysis.binding.signature import BoundQuantity, BoundSignature
from marivo.analysis.model.artifact_data import SavedAttributionSource
from marivo.semantic.spi import CompiledSemanticState, DefinitionResolver, consume_metric_in_state


def capture_observation(
    graph: BoundGraph, state: CompiledSemanticState, key_ids: tuple[str, ...]
) -> tuple[SavedAttributionSource, str] | None:
    """Capture the restorable outputs of an observation without loading its data."""
    observation = graph.signature.observation
    if not isinstance(graph.root, ObserveQuery) or observation is None:
        return None
    try:
        geometry = encode_attribution_value(
            AttributionGeometry(
                graph.signature.axes,
                observation.condition,
                observation.coordinates.memberships,
                observation.coordinates.population,
                observation.period,
                observation.pending_interval,
                observation.empty_interval,
            ),
        )
    except AttributionWireError:
        return None
    quantities = []
    for quantity in graph.signature.quantities:
        assert isinstance(quantity, BoundQuantity)
        try:
            payload = encode_attribution_value(
                AttributionQuantity(quantity.name, quantity.definition, quantity.unit),
            )
        except AttributionWireError:
            continue
        quantities.append((quantity.name, payload))
    if not quantities:
        return None
    return (
        SavedAttributionSource(
            state.definition_fingerprint,
            tuple(name for name, _ in quantities),
            key_ids,
        ),
        encode_attribution_value(
            AttributionRecipe(geometry, tuple(payload for _, payload in quantities))
        ),
    )


def _declared_metrics(
    state: CompiledSemanticState, quantities: tuple[AttributionQuantity, ...]
) -> dict[ExactRef, MetricNode]:
    definitions: dict[ExactRef, MetricNode] = {}
    resolver = DefinitionResolver(state)
    for quantity in quantities:
        for target in direct_refs(quantity.definition):
            if target.ref.kind is not SemanticKind.METRIC or target in definitions:
                continue
            if target.ref not in state.definitions:
                raise AttributionWireError("published Metric is absent from the pinned Catalog")
            metric = resolver.metric(target.ref.path)
            captured = consume_metric_in_state(metric, state)
            definitions.update(captured.declared)
            if target not in definitions:
                raise AttributionWireError("published Metric differs from the captured definition")
    return definitions


def restore_observation(
    saved: SavedAttributionSource,
    recipe: str,
    state: CompiledSemanticState,
    owner: Owner,
    timezone: str,
) -> BoundGraph:
    """Bind a saved observation against the exact semantic scope, without evaluating it."""
    if saved.semantic_state != state.definition_fingerprint:
        raise AttributionWireError("compiled scope differs from the captured semantic scope")
    payload = decode_attribution_value(recipe, owner, AttributionRecipe)
    geometry = decode_attribution_value(payload.geometry, owner, AttributionGeometry)
    quantities = tuple(
        decode_attribution_value(value, owner, AttributionQuantity) for value in payload.quantities
    )
    if tuple(quantity.name for quantity in quantities) != saved.quantities:
        raise AttributionWireError("saved quantity name differs from its output")
    definitions = _declared_metrics(state, quantities)
    metrics = tuple((quantity.name, quantity.definition) for quantity in quantities)
    observation = bind_observation(
        metrics,
        definitions,
        by=tuple(
            axis if isinstance(axis, (CalendarCoordinate, IntervalCoordinate)) else axis.as_read()
            for axis in geometry.axes
        ),
        where=geometry.condition,
        timezone=timezone,
        state=state,
        memberships=geometry.memberships,
        population=geometry.population,
        report_period=geometry.period,
        pending_interval=geometry.pending_interval,
        empty_interval=geometry.empty_interval,
    )
    return BoundGraph(
        ObserveQuery(
            metrics,
            observation.coordinates.axes,
            owner,
            population=observation.coordinates.population,
            count_populations=tuple(domain for _, domain in observation.count_populations),
        ),
        BoundSignature(
            owner,
            tuple(
                BoundQuantity(quantity.name, quantity.definition, quantity.unit)
                for quantity in quantities
            ),
            observation.coordinates.axes,
            tuple(definitions.items()),
            observation=observation,
        ),
    )
