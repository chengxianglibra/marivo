"""Discover only source entities required by the captured Query graph."""

from __future__ import annotations

from typing import TYPE_CHECKING, NoReturn

from marivo._definition.expressions import (
    DeclaredMetricRef,
)
from marivo._definition.graph import DefinitionNode, children, computation_fingerprint
from marivo._definition.query import ResultQuery
from marivo._definition.relations import (
    AttributeKeys,
    FrameKeys,
    LiteralPopulation,
    PopulationDependency,
    PopulationProgram,
    ReadQuery,
)
from marivo._definition.types import (
    AxisBinding,
    EntityIdentityRead,
)
from marivo.analysis.binding.coordinates import identity_projection
from marivo.analysis.binding.graph import BoundGraph, read_input_graph
from marivo.analysis.materialization.population_preparation import population_entities
from marivo.analysis.materialization.source_qualification import _route_gap
from marivo.analysis.model.errors import reject
from marivo.analysis.model.execution_errors import MaterializationError
from marivo.datasource.spi import JsonSourceIR, json_source_param_names
from marivo.semantic.spi import (
    CompiledSemanticState,
)

if TYPE_CHECKING:
    from marivo.datasource.spi import DatasourceIR


def _query_populations(graph: BoundGraph) -> tuple[PopulationDependency, ...]:
    populations: dict[str, PopulationDependency] = {}
    seen: set[int] = set()

    def visit(node: DefinitionNode) -> None:
        if id(node) in seen:
            return
        seen.add(id(node))
        if isinstance(node, (PopulationProgram, LiteralPopulation)):
            populations[computation_fingerprint(node)] = node
            if isinstance(node, PopulationProgram) and isinstance(
                node.root, (FrameKeys, AttributeKeys)
            ):
                return
        if isinstance(node, DeclaredMetricRef):
            visit(dict(graph.signature.declared_metrics)[node.ref])
        for edge in children(node):
            visit(edge.child)

    visit(graph.root)
    observation = graph.signature.observation
    if observation is not None:
        if observation.coordinates.population is not None:
            visit(observation.coordinates.population)
        if observation.condition is not None:
            visit(observation.condition)
        if observation.coordinates.parent_scope is not None:
            visit(observation.coordinates.parent_scope)
    return tuple(populations.values())


def _require_frame_key_input(
    population: PopulationDependency, frame_key_inputs: frozenset[str]
) -> None:
    if (
        isinstance(population, PopulationProgram)
        and isinstance(population.root, (FrameKeys, AttributeKeys))
        and population.root.input_id not in frame_key_inputs
    ):
        reject(
            "the captured Frame for every key dependency",
            f"missing Frame input {population.root.input_id!r}",
            "Build the Population and its consumer with the Frame in its owning Session.",
            "analysis.required_datasources",
            canonical_id="required_datasources",
        )


def query_entities(
    graph: BoundGraph,
    state: CompiledSemanticState,
    *,
    frame_key_inputs: frozenset[str] | None = None,
) -> tuple[str, ...]:
    """Resolve every required Entity before opening connections."""
    if isinstance(graph.root, ReadQuery):
        return query_entities(read_input_graph(graph), state, frame_key_inputs=frame_key_inputs)
    if isinstance(graph.root, ResultQuery):
        return tuple(
            dict.fromkeys(
                axis.entity.ref.path
                for axis in graph.signature.axes
                if isinstance(axis, AxisBinding)
            )
        )

    observation = graph.signature.observation
    if observation is None:
        reject(
            "a bound observation for source dependency discovery",
            "missing observation binding",
            "Rebuild the observation or Population Frame in its owning Session.",
            "query.source_dependencies",
            canonical_id="required_datasources",
        )
    entities: dict[str, None] = {}
    for contribution in observation.contributions:
        root = contribution.root.ref.path
        entities[root] = None
        for read in (
            *contribution.reads,
            *contribution.coordinates,
            *(read for _, read in contribution.population_reads),
        ):
            if (
                isinstance(read, EntityIdentityRead)
                and bool(read.components)
                and identity_projection(read, contribution.root, state.registry) is not None
            ):
                continue
            entities[read.entity.ref.path] = None
            for step in read.path:
                relation = state.registry.relationships[step.ref.path]
                entities[relation.from_entity] = None
                entities[relation.to_entity] = None
            if (
                state.registry.entities[root].datasource
                != state.registry.entities[read.entity.ref.path].datasource
            ):
                _route_gap(
                    "scalar relationship endpoints on one datasource",
                    read.entity.ref.path,
                    "Reduce independent datasource roots separately before combining Metrics.",
                )
    for population in _query_populations(graph):
        if frame_key_inputs is not None:
            _require_frame_key_input(population, frame_key_inputs)
        entities.update(dict.fromkeys(population_entities(population, state)))
    return tuple(entities)


def query_datasources(
    entities: tuple[str, ...], state: CompiledSemanticState
) -> dict[str, DatasourceIR]:
    """Resolve closed datasource declarations in first-use order without I/O."""
    registry = state.registry
    datasources: dict[str, DatasourceIR] = {}
    for path in entities:
        try:
            entity = registry.entities[path]
            datasource = registry.datasources[entity.datasource]
        except KeyError as error:
            reject_missing_source_definition(error.args[0])
        if isinstance(entity.source, JsonSourceIR):
            missing = json_source_param_names(entity.source)
            if missing:
                raise MaterializationError(
                    expected=f"{path}: concrete values for every JSON request parameter",
                    received=f"{path}: missing_parameters={missing!r}",
                    repair=f"Replace md.source_param(...) placeholders {missing!r} with concrete non-secret values in {path}'s md.json(query_params=..., body=...) definition; Analysis consumes complete source definitions. No request was sent.",
                    stage="execute_preparation",
                    help_target="analysis_frame.persist",
                )
        datasources[entity.datasource] = datasource
    return datasources


def reject_missing_source_definition(key: object) -> NoReturn:
    """Explain a missing dependency in the captured semantic graph."""
    reject(
        "captured declarations for every required datasource",
        f"missing captured definition {key!r}",
        "Restore the missing declaration in the owning semantic version and rebuild the Frame before dispatching it.",
        "query.source_dependencies",
        canonical_id="required_datasources",
    )
