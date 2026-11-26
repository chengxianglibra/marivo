"""Private immutable Query graph; no execution or historical lineage traversal."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields, is_dataclass, replace
from hashlib import sha256
from typing import NoReturn, TypeVar

from marivo._definition.graph import computation_fingerprint, walk
from marivo._definition.population_types import FrameKeys, LiteralPopulation
from marivo._definition.query import ResultQuery
from marivo._definition.relations import ObserveQuery, QueryNode, ReadQuery
from marivo._definition.types import (
    AxisBinding,
    CalendarCoordinate,
    DefinitionGraphError,
    IntervalCoordinate,
)
from marivo._kernel.validation import is_instance
from marivo.analysis.binding.signature import BoundQuantity, BoundSignature
from marivo.analysis.model.errors import reject


@dataclass(frozen=True, slots=True)
class BoundGraph:
    """A multi-output Query definition, never a persisted Artifact dependency."""

    root: QueryNode
    signature: BoundSignature

    def __post_init__(self) -> None:
        if (
            not is_instance(self.root, (ObserveQuery, ReadQuery, ResultQuery))
            or type(self.signature) is not BoundSignature
        ):
            _fail("an observation definition and multi-output signature", type(self).__name__)
        if (
            self.root.owner != self.signature.owner
            or self.root.by != self.signature.axes
            or (
                isinstance(self.root, ObserveQuery)
                and self.root.metrics
                != tuple(
                    (q.name, q.definition)
                    for q in self.signature.quantities
                    if isinstance(q, BoundQuantity)
                )
            )
        ):
            _fail("matching Query outputs, axes and Session ownership", "inconsistent binding")
        definitions = dict(self.signature.declared_metrics)
        if (
            isinstance(self.root, ObserveQuery)
            and not self.root.metrics
            and self.root.population is None
        ):
            _fail("Metric outputs or a keys-only Population", "an empty Query")
        try:
            walk((self.root,), resolve=definitions.get)
        except DefinitionGraphError as error:
            reject(
                "a closed definition graph from one Session owner",
                str(error),
                "Rebuild the Metric dependencies in the receiving Session.",
                "query.definition",
            )

    @property
    def fingerprint(self) -> str:
        definition = computation_fingerprint(self.root)
        observation = self.signature.observation
        return (
            definition
            if observation is None
            else sha256(f"{definition}:{observation.fingerprint}".encode()).hexdigest()
        )


_Leaf = TypeVar("_Leaf")


def rebind_graph_leaves(root: object, kind: type[_Leaf], bind: Callable[[_Leaf], _Leaf]) -> object:
    """Replace typed leaves across shared immutable query and observation records."""
    # The root, signature and contribution bindings share immutable subtrees.
    # Calendar directories and literal key sets contain data, never Frame references.
    memo: dict[int, object] = {}

    def rewrite(value: object) -> object:
        if id(value) in memo:
            return memo[id(value)]
        if isinstance(value, kind):
            result: object = bind(value)
        elif isinstance(
            value, (AxisBinding, CalendarCoordinate, IntervalCoordinate, LiteralPopulation)
        ):
            return value
        elif isinstance(value, tuple):
            items = tuple(rewrite(item) for item in value)
            result = value if all(a is b for a, b in zip(items, value, strict=True)) else items
        elif is_dataclass(value) and not isinstance(value, type):
            changes = {}
            for field in fields(value):
                if field.init:
                    before = getattr(value, field.name)
                    after = rewrite(before)
                    if before is not after:
                        changes[field.name] = after
            result = replace(value, **changes) if changes else value
        else:
            return value
        memo[id(value)] = result
        return result

    return rewrite(root)


def bind_key_snapshots(graph: BoundGraph, input_ids: Mapping[str, str]) -> BoundGraph:
    """Give each evaluated Frame-backed Population its detached key identity."""
    rebound = rebind_graph_leaves(
        graph,
        FrameKeys,
        lambda keys: (
            replace(keys, input_id=input_ids[keys.input_id]) if keys.input_id in input_ids else keys
        ),
    )
    assert isinstance(rebound, BoundGraph)
    return rebound


def read_input_graph(graph: BoundGraph) -> BoundGraph:
    """Prepare the explicit classified key domain of one source attribute read."""
    root = graph.root
    assert isinstance(root, ReadQuery)
    axes = root.population.axes
    return BoundGraph(
        ObserveQuery((), axes, root.owner, root.population),
        BoundSignature(root.owner, (), axes, observation=graph.signature.observation),
    )


def _fail(expected: str, received: str) -> NoReturn:
    reject(expected, received, "Rebuild the exact bound definition graph.", "analysis.graph")
