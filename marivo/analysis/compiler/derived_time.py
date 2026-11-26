"""Physical guards implied by a declared time derivation."""

from datetime import datetime, timezone

import ibis.expr.types as ir

from marivo._kernel.timezones import normalize_timezone
from marivo.analysis.compiler.source_time import (
    _complement,
    _raw_lineage,
    _raw_time_cutoff,
    endpoint_rewrite_safe,
)
from marivo.semantic.spi import (
    HourPrefixParse,
    TargetDimensionContract,
    supports_time_derivation_encoding,
    time_derivation_step,
)


def derived_time_guard(
    value: ir.Value,
    axis: TargetDimensionContract,
    *,
    start: datetime,
    end: datetime,
    zone: str,
    engine: str,
    prefix: ir.Value | None = None,
    prefix_axis: TargetDimensionContract | None = None,
) -> ir.BooleanValue | None:
    """Cover every bucket touched by an exact positive source range."""
    parse = axis.parse
    step = time_derivation_step(parse)
    if (
        step is None
        or not _raw_lineage(value)
        or not supports_time_derivation_encoding(value.type(), parse)
    ):
        return None
    if isinstance(parse, HourPrefixParse) and (
        prefix is None
        or prefix_axis is None
        or not _raw_lineage(prefix)
        or not supports_time_derivation_encoding(prefix.type(), prefix_axis.parse)
    ):
        return None
    if start.utcoffset() is None or end.utcoffset() is None:
        return None
    try:
        bounds = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
        # Each qualified endpoint keeps its offset in the nearby window.
        # Farther instants cannot cross the civil cutoff: offset differences are under 48 hours.
        if not all(endpoint_rewrite_safe(bound, zone, engine) for bound in bounds):
            return None
        civil_zone = normalize_timezone(zone).tz
        first, last = (bound.astimezone(civil_zone).replace(tzinfo=None) for bound in bounds)
        if first >= last:
            return None
        # The first partial bucket is eligible. At an exact upper bucket boundary,
        # the exclusive comparison keeps it out without adding an extra day/hour.
        first = first.replace(
            hour=0 if step == 86400 else first.hour, minute=0, second=0, microsecond=0
        )
        lower = _raw_time_cutoff(
            value, parse, first, prefix, prefix_axis, engine, nullable_value=False
        )
        upper = _raw_time_cutoff(
            value, parse, last, prefix, prefix_axis, engine, nullable_value=False
        )
    except (OverflowError, ValueError):
        return None
    if lower is None or upper is None:
        return None
    guard = lower & _complement(upper)
    for raw in (value, prefix):
        if raw is not None and raw.type().nullable:
            guard |= raw.isnull()
    return guard
