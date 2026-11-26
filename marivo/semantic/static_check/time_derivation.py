"""Declaration and encoding checks for direct time derivatives."""

from __future__ import annotations

from typing import TYPE_CHECKING

import ibis.expr.datatypes as dt

from marivo._kernel.time_formats import ORDERED_TIME_FORMATS
from marivo.semantic.constraints import ConstraintId
from marivo.semantic.errors import ErrorKind, SemanticLoadError, repair
from marivo.semantic.ir import (
    DateParse,
    DimensionIR,
    HourPrefixParse,
    SemanticParse,
    StrptimeParse,
    is_time_bearing_format,
)
from marivo.semantic.static_check.source_timezone import (
    effective_source_timezone,
    source_timezone_axis,
)

if TYPE_CHECKING:
    from marivo.semantic.static_check.registry import Registry


def time_derivation_step(parse: SemanticParse | None) -> int | None:
    """Return the declared bucket width in civil seconds, pending physical checks."""
    if parse is None or isinstance(parse, DateParse):
        return 86400
    if isinstance(parse, HourPrefixParse):
        return 3600
    if isinstance(parse, StrptimeParse):
        step = ORDERED_TIME_FORMATS.get(parse.format)
        if step in (86400, 3600):
            return step
    return None


def supports_time_derivation_encoding(physical: dt.DataType, parse: SemanticParse | None) -> bool:
    """Qualify native dates and canonical ordered day/hour carriers."""
    if time_derivation_step(parse) is None:
        return False
    if parse is None or isinstance(parse, DateParse):
        return isinstance(physical, dt.Date)
    if isinstance(parse, StrptimeParse) and isinstance(physical, dt.Integer):
        return parse.format in ("%Y%m%d", "%Y%m%d%H")
    return isinstance(physical, (dt.String, dt.Integer))


def _derivation_issue(registry: Registry, field: DimensionIR, source_path: str) -> str | None:
    source = registry.dimensions.get(source_path)
    if source is None or not source.is_time_dimension or source.entity != field.entity:
        return "a registered timestamp TimeDimension on the same Entity"
    if source_path == field.semantic_id or source.derived_from is not None:
        return "a separate source timestamp with no derived_from declaration"
    if isinstance(source.parse, DateParse) or (
        isinstance(source.parse, StrptimeParse) and not is_time_bearing_format(source.parse.format)
    ):
        return "a timestamp source with time of day"
    if time_derivation_step(field.parse) is None:
        return "a native DATE, ordered day/hour encoding or hour_prefix target"
    if isinstance(field.parse, HourPrefixParse):
        prefix = registry.dimensions.get(field.parse.prefix)
        if (
            prefix is None
            or prefix.entity != field.entity
            or not prefix.is_time_dimension
            or time_derivation_step(prefix.parse) != 86400
        ):
            return "a native DATE or ordered day prefix on the same Entity"
    if (
        field.entity in registry.entities
        and effective_source_timezone(registry, source_timezone_axis(registry, field.semantic_id))
        is None
    ):
        return "a target timezone from the parser, hour prefix or Datasource"
    return None


def validate_time_derivations(registry: Registry) -> list[SemanticLoadError]:
    """Validate references and declared bucket meaning without reading source rows."""
    errors = []
    for field in registry.dimensions.values():
        source = field.derived_from
        if source is None or (expected := _derivation_issue(registry, field, source)) is None:
            continue
        action = f"Use {expected} for {field.name!r}, or omit derived_from."
        target = "time_dimension_column" if field.source_column is not None else "time_dimension"
        errors.append(
            SemanticLoadError(
                kind=ErrorKind.INVALID_REF,
                message=f"Invalid derived_from declaration on {field.semantic_id!r}.",
                expected=expected,
                received=f"derived_from={source!r}, parse={field.parse!r}",
                refs=(field.semantic_id, source),
                location=field.location,
                constraint_id=ConstraintId.TIME_DIMENSION_DERIVATION,
                repair=repair(kind="reauthor", canonical_id=target, action=action),
            )
        )
    return errors
