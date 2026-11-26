"""Closed data representation of the definition pieces reused by saved attribution."""

from __future__ import annotations

import json
import math
import operator
from collections.abc import Callable
from dataclasses import dataclass, fields, is_dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import cache
from typing import TypeVar, get_origin, get_type_hints

from ibis.common.deferred import (
    Attr,
    BinaryOperator,
    Call,
    Just,
    Resolver,
    Sequence,
    UnaryOperator,
    Variable,
)

from marivo._definition.correspondence import ComparisonAxis
from marivo._definition.deferred import (
    RescaleResolver,
    attribute_name,
)
from marivo._definition.expressions import (
    ContributionFilter,
    DeclaredMetricRef,
    EntityCount,
    FieldCalendarSample,
    MemberCount,
    MetricExpression,
    MetricNode,
    MetricWindow,
    PerReduce,
    PerWeightedMean,
    SourceAggregate,
    SourceWeightedMean,
)
from marivo._definition.native_recipe_operations import (
    BINARY_SYMBOLS,
    NATIVE_FUNCTIONS,
    NATIVE_METHODS,
)
from marivo._definition.observation_time import ContributionClockBinding, ObservationPeriod
from marivo._definition.population_types import (
    CalendarKeys,
    FrameKeyAxis,
    FrameKeys,
    IntervalKeys,
    LiteralPopulation,
    MembershipBinding,
    PopulationClassify,
    PopulationContains,
    PopulationDependency,
    PopulationFilter,
    PopulationImage,
    PopulationPreimage,
    PopulationProduct,
    PopulationProgram,
    PopulationProject,
    PopulationSet,
    PredicateExpression,
    SampleDomain,
    SourceIdentities,
)
from marivo._definition.rows import MeasureAssertion, RowExpression, RowField
from marivo._definition.types import (
    Authorization,
    AxisBinding,
    CalendarCoordinate,
    CalendarOrigin,
    EntityIdentityRead,
    FieldRead,
    IntervalCoordinate,
    RowAttributeTime,
    SumAll,
    SumAllExcept,
    SumAxes,
    SumNone,
    TimeInstantFieldRead,
)
from marivo._definition.windows import AllHistory, Since, ToDate, TrailingDuration, TrailingPeriods
from marivo._kernel.input_context import Owner
from marivo._kernel.paths import PathParameter, RelationshipParameter, RelationshipStepParameter
from marivo._kernel.refs import ExactRef, Ref, decode_ref_key
from marivo._kernel.temporal_grid import (
    CivilBounds,
    TimeShiftAbsent,
    TimeShiftEntry,
    TimeShiftMatch,
)
from marivo._kernel.time_types import Grain, InstantAnchor, anchor_from_datetime, builtin_grain
from marivo._kernel.wire_types import exact_wire_type, matches_wire_type


@dataclass(frozen=True, slots=True)
class AttributionGeometry:
    """Original observation scope and coordinates used for a fresh finer read."""

    axes: tuple[ComparisonAxis, ...]
    condition: PredicateExpression | None
    memberships: tuple[MembershipBinding, ...]
    population: PopulationDependency | None
    period: ObservationPeriod | None
    pending_interval: int | None
    empty_interval: bool


@dataclass(frozen=True, slots=True)
class AttributionQuantity:
    """One original output, using exact references for published Metric bodies."""

    name: str
    definition: MetricNode
    unit: str | None


@dataclass(frozen=True, slots=True)
class AttributionRecipe:
    """One observation's geometry and independently encoded Metric recipes."""

    geometry: str
    quantities: tuple[str, ...]


_RECORDS: dict[str, type[object]] = {
    record.__name__: record
    for record in (
        AttributionGeometry,
        AttributionQuantity,
        AttributionRecipe,
        ExactRef,
        Owner,
        AxisBinding,
        CalendarCoordinate,
        CalendarOrigin,
        TimeShiftMatch,
        TimeShiftAbsent,
        IntervalCoordinate,
        FieldRead,
        TimeInstantFieldRead,
        EntityIdentityRead,
        RowAttributeTime,
        RelationshipParameter,
        RelationshipStepParameter,
        PathParameter,
        ObservationPeriod,
        ContributionClockBinding,
        PredicateExpression,
        RowExpression,
        RowField,
        MeasureAssertion,
        Authorization,
        SumNone,
        SumAll,
        SumAxes,
        SumAllExcept,
        DeclaredMetricRef,
        MetricExpression,
        SourceAggregate,
        SourceWeightedMean,
        EntityCount,
        MemberCount,
        ContributionFilter,
        PerReduce,
        PerWeightedMean,
        FieldCalendarSample,
        MetricWindow,
        AllHistory,
        Since,
        ToDate,
        TrailingDuration,
        TrailingPeriods,
        LiteralPopulation,
        PopulationProgram,
        PopulationContains,
        PopulationProduct,
        PopulationSet,
        PopulationProject,
        PopulationFilter,
        PopulationClassify,
        PopulationImage,
        PopulationPreimage,
        SourceIdentities,
        CalendarKeys,
        IntervalKeys,
        FrameKeys,
        FrameKeyAxis,
        MembershipBinding,
        SampleDomain,
    )
}
_BINARY = {name: operation for operation, name in BINARY_SYMBOLS}
_UNARY = {"neg": operator.neg, "invert": operator.invert}
_NATIVE = {name: implementation for _, implementation, name in NATIVE_FUNCTIONS}
_SCALARS = (type(None), str, bool, int, float)
T = TypeVar("T")


class AttributionWireError(ValueError):
    """An observation component cannot be represented in the saved format."""


@cache
def _record_fields(kind: str) -> dict[str, object]:
    record = _RECORDS[kind]
    assert is_dataclass(record)
    hints = get_type_hints(
        record, localns={"CivilBounds": CivilBounds, "TimeShiftEntry": TimeShiftEntry}
    )
    return {
        field.name: hints[field.name]
        for field in fields(record)
        if field.init and field.name not in ("origins", "_context")
    }


def _matches_leaf(value: object, annotation: object) -> bool:
    if get_origin(annotation) is Ref:
        return type(value) is Ref
    if annotation is float:
        return type(value) in (int, float)
    if annotation in (date, datetime, FieldRead, Resolver):
        return isinstance(value, annotation)
    return exact_wire_type(value, annotation)


def _method(name: object) -> str:
    if not isinstance(name, str) or name not in NATIVE_METHODS:
        raise AttributionWireError("unsupported captured method")
    return name


def _slot(name: object) -> str:
    if not isinstance(name, str) or not name.startswith("slot_") or not name[5:].isdecimal():
        raise AttributionWireError("invalid captured slot")
    return name


def _symbol(value: object, table: dict[str, T]) -> str:
    for name, candidate in table.items():
        if value is candidate:
            return name
    raise AttributionWireError("unsupported captured function")


def _encode_resolver(value: Resolver, encode: Callable[[object], object]) -> list[object]:
    if isinstance(value, Variable):
        return ["slot", _slot(value.name)]
    if isinstance(value, Just):
        if any(value.value is function for function in _NATIVE.values()):
            return ["native", _symbol(value.value, _NATIVE)]
        return ["literal", encode(value.value)]
    if isinstance(value, BinaryOperator):
        return ["binary", _symbol(value.func, _BINARY), encode(value.left), encode(value.right)]
    if isinstance(value, UnaryOperator):
        return ["unary", _symbol(value.func, _UNARY), encode(value.arg)]
    if isinstance(value, Attr):
        return ["method", encode(value.obj), _method(attribute_name(value))]
    if isinstance(value, Call):
        return ["call", encode(value.func), encode(value.args), encode(tuple(value.kwargs.items()))]
    if isinstance(value, Sequence):
        return ["sequence", encode(tuple(value.values))]
    if isinstance(value, RescaleResolver):
        return ["rescale", encode(value.recipe), encode(value.divisor), value.unit]
    raise AttributionWireError("unsupported captured expression")


def _encode(value: object) -> object:

    if type(value) in _SCALARS:
        if type(value) is float and not math.isfinite(value):
            raise AttributionWireError("nonfinite captured literal")
        return value
    if type(value) is tuple:
        return [_encode(item) for item in value]
    if isinstance(value, Resolver):
        return {"expression": _encode_resolver(value, _encode)}
    if isinstance(value, Ref):
        return {"ref": value.key}
    if isinstance(value, Grain):
        return {"grain": [value.unit, value.count]}
    if isinstance(value, (date, Decimal, timedelta)):
        if type(value) not in (date, datetime, Decimal, timedelta, InstantAnchor):
            raise AttributionWireError("unsupported captured scalar type")
        text = (
            str((value.days * 86400 + value.seconds) * 1_000_000 + value.microseconds)
            if isinstance(value, timedelta)
            else str(value)
            if isinstance(value, Decimal)
            else value.isoformat()
        )
        return {"scalar": [type(value).__name__, text]}
    kind = type(value).__name__
    if _RECORDS.get(kind) is type(value):
        return {
            "record": [
                kind,
                *(_encode(getattr(value, name)) for name in _record_fields(kind)),
            ]
        }
    raise AttributionWireError(f"unsupported captured {kind}")


def _require(value: object, expected: type[T]) -> T:
    if not isinstance(value, expected):
        raise AttributionWireError(f"invalid captured {expected.__name__}")
    return value


def _resolver(value: object) -> Resolver:
    if not isinstance(value, Resolver):
        raise AttributionWireError("invalid captured expression operand")
    return value


def _make_call(function: object, args: object, kwargs: object) -> Resolver:
    if not isinstance(function, Attr) and not (
        isinstance(function, Just) and any(function.value is f for f in _NATIVE.values())
    ):
        raise AttributionWireError("unsupported captured call")
    positional = tuple(_resolver(arg) for arg in _require(args, tuple))
    keywords = {_require(name, str): _resolver(arg) for name, arg in _require(kwargs, tuple)}
    return Call(function, *positional, **keywords)


def _decode_resolver(kind: str, args: tuple[object, ...]) -> Resolver:
    match kind, args:
        case "literal", (value,) if (
            isinstance(value, (str, bool, int, float, date, Decimal)) or value is None
        ):
            return Just(value)
        case "slot", (name,):
            return Variable(_slot(name))
        case "native", (str(symbol),):
            return Just(_NATIVE[symbol])
        case "binary", (str(symbol), Resolver() as left, Resolver() as right):
            return BinaryOperator(_BINARY[symbol], left, right)
        case "unary", (str(symbol), Resolver() as value):
            return UnaryOperator(_UNARY[symbol], value)
        case "method", (Resolver() as value, name):
            return Attr(value, Just(_method(name)))
        case "call", (function, positional, keywords):
            return _make_call(function, positional, keywords)
        case "sequence", (tuple(items),):
            return Sequence(tuple(_resolver(item) for item in items))
        case "rescale", (Resolver() as value, int() | float() | Decimal() as divisor, str(unit)):
            return RescaleResolver(value, divisor, unit)
    raise AttributionWireError("invalid captured expression")


def _decode_scalar(kind: str, value: str) -> object:
    if kind == "Decimal":
        result = Decimal(value)
        if result.is_finite():
            return result
    if kind == "date":
        return date.fromisoformat(value)
    if kind == "datetime":
        return datetime.fromisoformat(value)
    if kind == "InstantAnchor":
        return anchor_from_datetime(datetime.fromisoformat(value))
    if kind == "timedelta":
        return timedelta(microseconds=int(value))
    raise AttributionWireError("invalid captured scalar")


def _decode_record(kind: str, args: tuple[object, ...], owner: Owner) -> object:
    record = _RECORDS[kind]
    types = _record_fields(kind)
    values = dict(zip(types, args, strict=True))
    if any(
        not matches_wire_type(values[name], hint, leaf=_matches_leaf)
        for name, hint in types.items()
    ):
        raise AttributionWireError("captured record has an invalid field")
    result = record(**values)
    if isinstance(result, Owner) and result != owner:
        raise AttributionWireError("captured population has a foreign owner")
    return result


def _decode(value: object, owner: Owner) -> object:
    if type(value) in _SCALARS:
        return value
    if isinstance(value, list):
        return tuple(_decode(item, owner) for item in value)
    if not isinstance(value, dict) or len(value) != 1:
        raise AttributionWireError("expected a closed captured value")
    match next(iter(value.items())):
        case "ref", str(key):
            return decode_ref_key(key)
        case "scalar", [str(kind), str(text)]:
            return _decode_scalar(kind, text)
        case "grain", [str(unit), count] if type(count) is int:
            return builtin_grain(unit, count=count)
        case "expression", [str(kind), *args]:
            return _decode_resolver(kind, tuple(_decode(arg, owner) for arg in args))
        case "record", [str(kind), *args]:
            return _decode_record(kind, tuple(_decode(arg, owner) for arg in args), owner)
    raise AttributionWireError("invalid captured value")


def encode_attribution_value(value: object) -> str:
    """Encode known values and operator identities without saving Python objects."""
    try:
        return json.dumps(
            _encode(value), separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
    except (OverflowError, RecursionError) as error:
        raise AttributionWireError("saved observation exceeds its data format") from error


def decode_attribution_value(text: str, owner: Owner, expected: type[T]) -> T:
    """Read exactly the format emitted by the closed encoder."""
    try:
        raw: object = json.loads(text)
        value = _decode(raw, owner)
        if encode_attribution_value(value) != text:
            raise AttributionWireError("noncanonical captured value")
        return _require(value, expected)
    except (
        KeyError,
        OverflowError,
        TypeError,
        ValueError,
        InvalidOperation,
        RecursionError,
    ) as error:
        raise AttributionWireError("invalid saved observation recipe") from error
