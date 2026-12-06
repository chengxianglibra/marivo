"""Backend-native clock algebra and implication-preserving scan predicates."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date, datetime, time, timedelta, timezone

import ibis
import ibis.expr.operations as ops
import ibis.expr.types as ir

from marivo._kernel.timezones import normalize_timezone
from marivo.analysis.compiler.source_time import (
    _complement,
    _encoded_cutoff,
    _raw_lineage,
    _scalar_cutoff,
    endpoint_rewrite_safe,
)
from marivo.analysis.materialization.encoded_time import EncodedTime
from marivo.datasource.runtime_spi import (
    DEFAULT_BACKEND_TYPE,
    governed_parse_operation,
    localize,
    render,
)
from marivo.semantic.spi import StrptimeParse

_PROBE = ibis.timestamp("2000-01-01")
_LOCALIZE = type(localize("UTC", _PROBE).op())
_RENDER = type(render("UTC", _PROBE).op())
_COMPARISONS = (ops.Equals, ops.NotEquals, ops.Greater, ops.GreaterEqual, ops.Less, ops.LessEqual)
_DAY = timedelta(days=1)


def _zone(node: ops.Node) -> str | None:
    if type(node) not in (_LOCALIZE, _RENDER):
        return None
    zone = node.args[0]
    return zone.value if isinstance(zone, ops.Literal) and isinstance(zone.value, str) else None


def cancel_utc(expression: ir.Expr) -> ir.Expr:
    """Cancel UTC inverses only; a civil fold is never an inverse identity."""

    def rewrite(
        node: ops.Node, _results: Mapping[ops.Node, ops.Node], **kwargs: object
    ) -> ops.Node:
        value = node.copy(**kwargs)
        if _zone(value) == "UTC":
            inner = value.args[1]
            if (
                isinstance(inner, ops.Node)
                and _zone(inner) == "UTC"
                and type(inner) is not type(value)
            ):
                original = inner.args[1]
                assert isinstance(original, ops.Value)
                return (
                    original
                    if original.dtype == value.dtype
                    else original.to_expr().cast(value.dtype).op()
                )
        return value

    return expression.op().map(rewrite)[expression.op()].to_expr()


def _resolved(node: ops.Value) -> ops.Value:
    while isinstance(node, ops.Field):
        if isinstance(node.rel, ops.Project):
            node = node.rel.values[node.name]
        elif isinstance(node.rel, (ops.Filter, ops.Reference)):
            node = ops.Field(node.rel.parent, node.name)
        else:
            break
    return node


def _raw_for(raw: ops.Value, parent: ops.Relation) -> ir.Value | None:
    """Rebind the raw value to the same projection as a prepared field."""
    resolved = _resolved(raw)
    for name in parent.schema.names:
        field = ops.Field(parent, name)
        if _resolved(field) == resolved:
            return field.to_expr()
    return None


def _parsed_for(raw: ops.Value, parent: ops.Relation) -> ir.Value | None:
    """Rebind a governed parser to retained inputs without substituting raw ranges."""
    raw = _resolved(raw)
    parsed, missing = False, False

    def rebind(node: ops.Node, _results: Mapping[ops.Node, ops.Node], **kwargs: object) -> ops.Node:
        nonlocal parsed, missing
        parsed |= governed_parse_operation(node)
        if isinstance(node, ops.Field):
            value = _raw_for(node, parent)
            if value is None:
                missing = True
                return node
            return value.op()
        return node.copy(**kwargs)

    result = raw.map(rebind, filter=ops.Value)[raw]
    return result.to_expr() if parsed and not missing else None


def _clock(node: ops.Value) -> tuple[str, ops.Value, timedelta, bool] | None:
    value = _resolved(node)
    if type(value) is _RENDER:
        inner = value.args[1]
        if (
            isinstance(inner, ops.Value)
            and type(inner) is _LOCALIZE
            and _zone(inner) == _zone(value)
        ):
            raw, zone = inner.args[1], _zone(value)
            if isinstance(raw, ops.Value) and zone is not None:
                return zone, raw, timedelta(0), True
    if type(value) is _LOCALIZE:
        zone, raw = _zone(value), value.args[1]
        if zone is not None and isinstance(raw, ops.Value):
            shift = timedelta(0)
            if isinstance(raw, (ops.TimestampAdd, ops.TimestampSub)) and isinstance(
                raw.right, ops.Literal
            ):
                amount = raw.right
                if (
                    amount.dtype.is_interval()
                    and amount.dtype.unit.short == "s"
                    and isinstance(amount.value, int)
                ):
                    shift = timedelta(
                        seconds=amount.value * (-1 if isinstance(raw, ops.TimestampSub) else 1)
                    )
                    raw = raw.left
            return zone, raw, shift, False
    return None


def _bound(node: ops.Value) -> datetime | None:
    while isinstance(node, ops.Cast):
        node = node.arg
    if isinstance(node, ops.Literal) and isinstance(node.value, datetime):
        value = node.value
        return (
            value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
        )
    if isinstance(node, ops.Literal) and isinstance(node.value, date):
        return datetime.combine(node.value, time(), timezone.utc)
    return None


def _exact_encoded(
    node: ops.Value,
    encoded: EncodedTime,
    encoded_bound: datetime,
    parent: ops.Relation,
    engine: str,
    reverse_encoded: bool,
) -> ir.BooleanValue | None:
    raw = _raw_for(encoded.raw, parent)
    if (
        raw is None
        or not _raw_lineage(raw)
        or not endpoint_rewrite_safe(encoded_bound, encoded.timezone, engine)
    ):
        return None
    parse = StrptimeParse(encoded.format)
    operation = type(node)
    if reverse_encoded:
        operation = {
            ops.Greater: ops.Less,
            ops.GreaterEqual: ops.LessEqual,
            ops.Less: ops.Greater,
            ops.LessEqual: ops.GreaterEqual,
        }.get(operation, operation)
    try:
        point = encoded_bound.astimezone(normalize_timezone(encoded.timezone).tz).replace(
            tzinfo=None
        )
        if operation in (ops.GreaterEqual, ops.Less, ops.Greater, ops.LessEqual):
            cutoff = _encoded_cutoff(
                raw, point, parse, inclusive=operation in (ops.GreaterEqual, ops.Less)
            )
            return (
                None
                if cutoff is None
                else _complement(cutoff)
                if operation in (ops.Less, ops.LessEqual)
                else cutoff
            )
        first = _encoded_cutoff(raw, point, parse, inclusive=True)
        last = _encoded_cutoff(raw, point, parse, inclusive=False)
        if first is None or last is None:
            return None
        equal = first & ~last
        return equal if operation is ops.Equals else ~equal
    except OverflowError:
        return None


def _exact(node: ops.Value, parent: ops.Relation, engine: str) -> ir.BooleanValue | None:
    """Translate only compiler-owned clocks with a retained physical field."""
    if not isinstance(node, _COMPARISONS):
        return None
    encoded = _resolved(node.left)
    encoded_bound = _bound(node.right)
    reverse_encoded = False
    if not isinstance(encoded, EncodedTime) or encoded_bound is None:
        encoded = _resolved(node.right)
        encoded_bound = _bound(node.left)
        reverse_encoded = True
    if isinstance(encoded, EncodedTime) and encoded_bound is not None:
        return _exact_encoded(node, encoded, encoded_bound, parent, engine, reverse_encoded)
    clock, bound_node, reverse = _clock(node.left), node.right, False
    if clock is None:
        clock, bound_node, reverse = _clock(node.right), node.left, True
    if clock is None:
        return None
    bound = _bound(bound_node)
    zone, raw_node, shift, _civil = clock
    raw_node = _resolved(raw_node)
    civil_date = (
        isinstance(raw_node, ops.Cast)
        and raw_node.arg.dtype.is_date()
        and raw_node.dtype.is_timestamp()
        and raw_node.dtype.timezone is None
    )
    if civil_date:
        assert isinstance(raw_node, ops.Cast)
        raw_node = raw_node.arg
    if bound is None:
        return None
    if zone != "UTC" and not (
        civil_date and not _civil and endpoint_rewrite_safe(bound, zone, engine)
    ):
        return None
    raw = _raw_for(raw_node, parent)
    if raw is None or not _raw_lineage(raw):
        raw = _parsed_for(raw_node, parent)
    if raw is None:
        return None
    operation = type(node)
    if reverse:
        operation = {
            ops.Greater: ops.Less,
            ops.GreaterEqual: ops.LessEqual,
            ops.Less: ops.Greater,
            ops.LessEqual: ops.GreaterEqual,
        }.get(operation, operation)

    def lower(strict: bool) -> ir.BooleanValue | None:
        cutoff, inclusive = (
            bound.astimezone(normalize_timezone(zone).tz).replace(tzinfo=None),
            not strict,
        )
        return _scalar_cutoff(
            raw,
            cutoff - shift,
            inclusive=inclusive,
            engine=engine,
        )

    return _cutoff_comparison(operation, lower)


def _cutoff_comparison(
    operation: type[ops.Value], lower: Callable[[bool], ir.BooleanValue | None]
) -> ir.BooleanValue | None:
    try:
        if operation in (ops.GreaterEqual, ops.Less):
            result = lower(False)
            return (
                None
                if result is None
                else result
                if operation is ops.GreaterEqual
                else _complement(result)
            )
        if operation in (ops.Greater, ops.LessEqual):
            result = lower(True)
            return (
                None
                if result is None
                else result
                if operation is ops.Greater
                else _complement(result)
            )
        first, last = lower(False), lower(True)
        if first is None or last is None:
            return None
        equal = first & ~last
        return equal if operation is ops.Equals else ~equal
    except OverflowError:
        return None


def _scan_boolean(node: ops.And | ops.Or, parent: ops.Relation) -> ir.BooleanValue:
    left, right = (
        _scan(node.left, parent),
        _scan(node.right, parent),
    )
    for value, other in ((left, right), (right, left)):
        constant = value.op()
        if isinstance(constant, ops.Literal) and isinstance(constant.value, bool):
            if isinstance(node, ops.And):
                return other if constant.value else value
            return value if constant.value else other
    return left & right if isinstance(node, ops.And) else left | right


def _scan(node: ops.Value, parent: ops.Relation) -> ir.BooleanValue:
    if isinstance(node, ops.Literal) and isinstance(node.value, bool):
        return ibis.literal(node.value)
    if isinstance(node, (ops.And, ops.Or)):
        return _scan_boolean(node, parent)
    if not isinstance(node, _COMPARISONS):
        return ibis.literal(True)
    clock, bound, reverse = _clock(node.left), _bound(node.right), False
    if clock is None or bound is None:
        clock, bound, reverse = _clock(node.right), _bound(node.left), True
    if clock is None or bound is None:
        # Other source comparisons remain useful conjunctive scan conditions.
        return (
            node.to_expr()
            if isinstance(node.left, ops.Field) and isinstance(node.right, ops.Literal)
            else ibis.literal(True)
        )
    zone, raw_node, shift, civil = clock
    raw = _raw_for(raw_node, parent)
    if raw is None:
        return ibis.literal(True)
    operation = type(node)
    if reverse:
        operation = {
            ops.Greater: ops.Less,
            ops.GreaterEqual: ops.LessEqual,
            ops.Less: ops.Greater,
            ops.LessEqual: ops.GreaterEqual,
        }.get(operation, operation)

    def compare(cutoff: datetime, op: type[ops.Value]) -> ir.BooleanValue:
        result = op(raw.op(), ibis.literal(cutoff).op()).to_expr()
        assert isinstance(result, ir.BooleanValue)
        return result

    try:
        cutoff = bound.replace(tzinfo=None) - shift
        if zone == "UTC":
            return compare(cutoff, operation)
        # Named-zone offsets are strictly inside +/-24h. This envelope does
        # not infer a transition or an inverse at a fold/gap. A civil round
        # trip contains two offsets, so it needs twice that margin. The exact
        # native predicate remains authoritative, including NULL/error behavior.
        margin = 2 * _DAY if civil else _DAY
        lower, upper = cutoff - margin, cutoff + margin
    except OverflowError:
        return ibis.literal(True)
    if operation in (ops.Greater, ops.GreaterEqual):
        return compare(lower, ops.GreaterEqual)
    if operation in (ops.Less, ops.LessEqual):
        return compare(upper, ops.Less)
    if operation is ops.Equals:
        return compare(lower, ops.GreaterEqual) & compare(upper, ops.Less)
    return ibis.literal(True)


def optimize_time(expression: ir.Expr, engine: str = DEFAULT_BACKEND_TYPE) -> ir.Expr:
    """Lower qualified local clocks and add guards to remaining native filters."""
    existing_ranges = tuple(
        atom
        for filtered in expression.op().find(ops.Filter)
        for predicate in filtered.predicates
        for atom in predicate.find(_COMPARISONS)
    )

    def scan(node: ops.Node, _results: Mapping[ops.Node, ops.Node], **kwargs: object) -> ops.Node:
        value = node.copy(**kwargs)
        if isinstance(value, ops.Filter):

            def exact(
                item: ops.Node, _children: Mapping[ops.Node, ops.Node], **parts: object
            ) -> ops.Node:
                updated = item.copy(**parts)
                replacement = (
                    _exact(updated, value.parent, engine)
                    if isinstance(updated, ops.Value)
                    else None
                )
                return replacement.op() if replacement is not None else updated

            predicates = tuple(p.map(exact, filter=ops.Value)[p] for p in value.predicates)
            value = ops.Filter(value.parent, predicates)
            guards = tuple(_scan(p, value.parent) for p in value.predicates)
            existing = (
                *existing_ranges,
                *tuple(
                    atom
                    for filtered in (value, *value.parent.find(ops.Filter))
                    for predicate in filtered.predicates
                    for atom in predicate.find(_COMPARISONS)
                ),
            )

            def present(guard: ops.Value) -> bool:
                if isinstance(guard, ops.And):
                    return present(guard.left) and present(guard.right)
                if not isinstance(guard, _COMPARISONS):
                    return False
                return any(
                    type(atom) is type(guard)
                    and _resolved(atom.left) == _resolved(guard.left)
                    and (
                        atom.right.value == guard.right.value
                        if isinstance(atom.right, ops.Literal)
                        and isinstance(guard.right, ops.Literal)
                        else atom.right == guard.right
                    )
                    for atom in existing
                )

            useful = tuple(
                g.op()
                for g in guards
                if not (isinstance(g.op(), ops.Literal) and g.op().value is True)
                and g.op() not in value.predicates
                and not present(g.op())
            )
            if useful:
                return ops.Filter(value.parent, (*useful, *value.predicates))
        return value

    return expression.op().map(scan)[expression.op()].to_expr()
