"""In-memory registry of captured semantic definition records."""

from __future__ import annotations

from dataclasses import dataclass, field

from ibis.common.deferred import Deferred
from typing_extensions import override

from marivo.datasource.spi import DatasourceIR
from marivo.semantic.ir import (
    DimensionIR,
    DomainIR,
    EntityIR,
    HourPrefixParse,
    MeasureIR,
    RelationshipIR,
)


@dataclass
class Registry:
    """Holds all loaded IR objects, indexed by semantic_id."""

    domains: dict[str, DomainIR] = field(default_factory=dict)
    datasources: dict[str, DatasourceIR] = field(default_factory=dict)
    entities: dict[str, EntityIR] = field(default_factory=dict)
    dimensions: dict[str, DimensionIR] = field(default_factory=dict)
    measures: dict[str, MeasureIR] = field(default_factory=dict)
    relationships: dict[str, RelationshipIR] = field(default_factory=dict)
    # Published pure declarations, keyed by their qualified full name.
    declared_measures: dict[str, Deferred] = field(default_factory=dict)
    declared_metrics: dict[str, Deferred] = field(default_factory=dict)
    _time_derivatives: dict[str, tuple[str, ...]] = field(
        default_factory=dict, init=False, repr=False
    )
    _time_derivation_prefixes: frozenset[str] = field(
        default_factory=frozenset, init=False, repr=False
    )
    _frozen: bool = field(default=False, init=False, repr=False)

    @property
    def is_frozen(self) -> bool:
        """Report whether Registry attributes are frozen."""
        return self._frozen

    def freeze(self) -> None:
        """Prevent reassignment of Registry attributes after whole-graph validation."""
        if self._frozen:
            return
        by_clock: dict[str, list[str]] = {}
        prefixes: set[str] = set()
        for dimension in self.dimensions.values():
            if dimension.derived_from is not None:
                by_clock.setdefault(dimension.derived_from, []).append(dimension.semantic_id)
                if isinstance(dimension.parse, HourPrefixParse):
                    prefixes.add(dimension.parse.prefix)
        self._time_derivatives = {clock: tuple(paths) for clock, paths in by_clock.items()}
        self._time_derivation_prefixes = frozenset(prefixes)
        object.__setattr__(self, "_frozen", True)

    def time_derivatives(self, source: str) -> tuple[str, ...]:
        """Return the validated direct derivatives of a timestamp in the compiled Registry."""
        return self._time_derivatives.get(source, ())

    def is_time_derivation_prefix(self, path: str) -> bool:
        """Report whether a field supplies the day of a derived hour encoding."""
        return path in self._time_derivation_prefixes

    @override
    def __setattr__(self, name: str, value: object) -> None:
        if getattr(self, "_frozen", False):
            raise AttributeError("compiled semantic registry is immutable")
        object.__setattr__(self, name, value)
