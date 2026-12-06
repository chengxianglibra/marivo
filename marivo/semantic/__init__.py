"""marivo.semantic - Python-native semantic layer (v1.1).

Public surface::

    import marivo.datasource as md
    import marivo.semantic as ms

    catalog = ms.load()                # returns SemanticCatalog
    catalog = ms.load(domains=['sales'])  # filter to specific domains
    catalog.search(kind="domain").show()
    catalog.search(kind="metric").show()  # Metric objects across loaded domains

    ms.domain(name="sales", owner="Mina Zhang", default=True)
    warehouse = md.duckdb("warehouse").ref
    orders = ms.entity(name="orders", datasource=warehouse, source=md.table("orders"))
    amount = ms.measure_column(
        name="amount", entity=orders, column="amount",
        additivity=ms.additive_all(), unit="USD",
    )

    @ms.metric()
    def revenue():
        return amount.sum()
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

from marivo._kernel.refs import SemanticKind as SemanticKind
from marivo.semantic import errors as errors
from marivo.semantic import typing as typing

if TYPE_CHECKING:
    from marivo.semantic._public import CatalogFilters as CatalogFilters
    from marivo.semantic._public import CatalogPage as CatalogPage
    from marivo.semantic._public import CatalogScope as CatalogScope
    from marivo.semantic._public import Datasource as Datasource
    from marivo.semantic._public import DatasourceDefinition as DatasourceDefinition
    from marivo.semantic._public import Dimension as Dimension
    from marivo.semantic._public import Domain as Domain
    from marivo.semantic._public import DomainDefinition as DomainDefinition
    from marivo.semantic._public import Entity as Entity
    from marivo.semantic._public import EntityDefinition as EntityDefinition
    from marivo.semantic._public import EntryProvenance as EntryProvenance
    from marivo.semantic._public import ExpressionContract as ExpressionContract
    from marivo.semantic._public import FieldDefinition as FieldDefinition
    from marivo.semantic._public import JoinKey as JoinKey
    from marivo.semantic._public import Measure as Measure
    from marivo.semantic._public import Metric as Metric
    from marivo.semantic._public import (
        MetricContributionClockBinding as MetricContributionClockBinding,
    )
    from marivo.semantic._public import MetricContributionTimeRole as MetricContributionTimeRole
    from marivo.semantic._public import MetricDefinition as MetricDefinition
    from marivo.semantic._public import MetricExpression as MetricExpression
    from marivo.semantic._public import (
        MetricNoContributionClockBinding as MetricNoContributionClockBinding,
    )
    from marivo.semantic._public import PreviewBatchResult as PreviewBatchResult
    from marivo.semantic._public import ReadinessReport as ReadinessReport
    from marivo.semantic._public import Relationship as Relationship
    from marivo.semantic._public import RelationshipDefinition as RelationshipDefinition
    from marivo.semantic._public import RowExpression as RowExpression
    from marivo.semantic._public import SemanticCatalog as SemanticCatalog
    from marivo.semantic._public import SemanticObject as SemanticObject
    from marivo.semantic._public import SemanticVersion as SemanticVersion
    from marivo.semantic._public import SemanticVersionList as SemanticVersionList
    from marivo.semantic._public import SourceCheck as SourceCheck
    from marivo.semantic._public import TimeDimension as TimeDimension
    from marivo.semantic._public import ValidationReport as ValidationReport
    from marivo.semantic._public import additive_all as additive_all
    from marivo.semantic._public import additive_except as additive_except
    from marivo.semantic._public import additive_over as additive_over
    from marivo.semantic._public import aggregate as aggregate
    from marivo.semantic._public import ai_context as ai_context
    from marivo.semantic._public import bind as bind
    from marivo.semantic._public import count as count
    from marivo.semantic._public import date as date
    from marivo.semantic._public import dimension as dimension
    from marivo.semantic._public import dimension_column as dimension_column
    from marivo.semantic._public import domain as domain
    from marivo.semantic._public import empty as empty
    from marivo.semantic._public import entity as entity
    from marivo.semantic._public import hour_prefix as hour_prefix
    from marivo.semantic._public import join_on as join_on
    from marivo.semantic._public import linear as linear
    from marivo.semantic._public import load as load
    from marivo.semantic._public import measure as measure
    from marivo.semantic._public import measure_column as measure_column
    from marivo.semantic._public import metric as metric
    from marivo.semantic._public import non_additive as non_additive
    from marivo.semantic._public import nulls as nulls
    from marivo.semantic._public import ratio as ratio
    from marivo.semantic._public import ref as ref
    from marivo.semantic._public import relationship as relationship
    from marivo.semantic._public import rescale as rescale
    from marivo.semantic._public import snapshot as snapshot
    from marivo.semantic._public import source_check as source_check
    from marivo.semantic._public import strptime as strptime
    from marivo.semantic._public import time_dimension as time_dimension
    from marivo.semantic._public import time_dimension_column as time_dimension_column
    from marivo.semantic._public import timestamp as timestamp
    from marivo.semantic._public import validity as validity
    from marivo.semantic._public import versions as versions
    from marivo.semantic._public import weighted_mean as weighted_mean
    from marivo.semantic._public import where as where

__all__ = [
    "CatalogFilters",
    "CatalogPage",
    "CatalogScope",
    "Datasource",
    "DatasourceDefinition",
    "Dimension",
    "Domain",
    "DomainDefinition",
    "Entity",
    "EntityDefinition",
    "EntryProvenance",
    "ExpressionContract",
    "FieldDefinition",
    "JoinKey",
    "Measure",
    "Metric",
    "MetricContributionClockBinding",
    "MetricContributionTimeRole",
    "MetricDefinition",
    "MetricExpression",
    "MetricNoContributionClockBinding",
    "PreviewBatchResult",
    "ReadinessReport",
    "Relationship",
    "RelationshipDefinition",
    "RowExpression",
    "SemanticCatalog",
    "SemanticKind",
    "SemanticObject",
    "SemanticVersion",
    "SemanticVersionList",
    "SourceCheck",
    "TimeDimension",
    "ValidationReport",
    "additive_all",
    "additive_except",
    "additive_over",
    "ai_context",
    "bind",
    "date",
    "dimension",
    "dimension_column",
    "domain",
    "entity",
    "errors",
    "hour_prefix",
    "join_on",
    "load",
    "measure",
    "measure_column",
    "metric",
    "non_additive",
    "ref",
    "relationship",
    "rescale",
    "snapshot",
    "source_check",
    "strptime",
    "time_dimension",
    "time_dimension_column",
    "timestamp",
    "typing",
    "validity",
    "versions",
]

# Retired teaching stubs: reachable as attributes, deliberately absent from __all__.
_RETIRED_EXPORTS = frozenset(
    {
        "aggregate",
        "count",
        "empty",
        "linear",
        "nulls",
        "ratio",
        "weighted_mean",
        "where",
    }
)


if not TYPE_CHECKING:

    def __getattr__(name: str) -> object:
        """Resolve one deferred semantic export on first access."""
        if name not in __all__ and name not in _RETIRED_EXPORTS:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        return getattr(_initialize_public(), name)


def _initialize_public() -> ModuleType:
    """Load the semantic facade only when a deferred export is requested."""
    return import_module("marivo.semantic._public")


def __dir__() -> list[str]:
    """Expose the deliberate semantic public surface without loading it."""
    return sorted(__all__)
