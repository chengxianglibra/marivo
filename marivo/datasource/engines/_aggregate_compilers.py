"""Instance-scoped Ibis compilation of native aggregates and calendar operations."""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime

# Ibis visitor names include the operation class name.
# ruff: noqa: N802, N815
from typing import ClassVar, Literal, NoReturn

import ibis
import ibis.expr.datatypes as dt
import ibis.expr.operations as ops
import ibis.expr.types as ir
import sqlglot as sg
import sqlglot.expressions as sge
from ibis.backends import BaseBackend
from ibis.common.exceptions import OperationNotDefinedError
from ibis.common.patterns import Replace
from typing_extensions import override

from marivo.datasource._expression_fields import direct_physical_field
from marivo.datasource.engines._ibis_typing import (
    ClickHouseCompiler,
    DuckDBCompiler,
    MySQLCompiler,
    PostgresCompiler,
    SQLBackend,
    TrinoCompiler,
)
from marivo.datasource.engines.aggregate_policy import aggregate_repair_action, native_aggregate
from marivo.datasource.engines.calendar_relations import (
    CalendarData,
    CalendarRange,
    compile_calendar_data,
    compile_calendar_range,
)
from marivo.datasource.engines.grouping_relations import (
    GroupingSetsAggregate,
    compile_grouping_sets,
)
from marivo.datasource.engines.trino_query import preserve_semi_join_scope
from marivo.datasource.errors import DatasourceSourceCapabilityError, repair

_OPERATIONS = {
    ops.CountDistinct: "count_distinct",
    ops.ApproxCountDistinct: "approx_nunique",
    ops.Median: "median",
    ops.Quantile: "quantile",
    ops.MultiQuantile: "quantile",
    ops.ApproxMedian: "approx_median",
    ops.ApproxQuantile: "approx_quantile",
    ops.ApproxMultiQuantile: "approx_quantile",
}


def _unsupported(backend: str) -> tuple[type[ops.Node], ...]:
    return tuple(op for op, name in _OPERATIONS.items() if native_aggregate(backend, name) is None)


def _reject(backend: str, node: ops.Node) -> NoReturn:
    if isinstance(
        node,
        (
            ops.CountDistinct,
            ops.ApproxCountDistinct,
            ops.Median,
            ops.Quantile,
            ops.MultiQuantile,
            ops.ApproxMedian,
            ops.ApproxQuantile,
            ops.ApproxMultiQuantile,
        ),
    ):
        reducer = _OPERATIONS[type(node)]
        dtype = node.arg.dtype
        raise DatasourceSourceCapabilityError(
            message="The source aggregate has no qualified native compilation.",
            expected="a native algorithm preserving the declared accuracy and input type",
            received=f"{backend}: {reducer}({dtype})",
            repair=repair(
                kind="configure",
                canonical_id=backend,
                action=aggregate_repair_action(backend, reducer, dtype),
            ),
        )
    raise OperationNotDefinedError(f"Compilation rule for {type(node).__name__!r} is not defined")


class _GroupingSetsCompiler:
    def visit_GroupingSetsAggregate(
        self,
        op: GroupingSetsAggregate,
        *,
        parent: sge.Expr,
        groups: Mapping[str, sge.Expr],
        metrics: Mapping[str, sge.Expr],
        parent_keys: tuple[str, ...],
        kind: str,
    ) -> sge.Expr:
        return compile_grouping_sets(op, parent, groups, metrics)


# Ibis compiler classes are untyped. These subclasses retain its complete relational
# compiler and override aggregate admission and private calendar operations on owned instances.
class _PostgresCompiler(_GroupingSetsCompiler, PostgresCompiler):
    def visit_CalendarRange(self, op: CalendarRange, **kwargs: object) -> sge.Expr:
        return compile_calendar_range(op, "postgres")

    def visit_CalendarData(self, op: CalendarData, **kwargs: object) -> sge.Expr:
        return compile_calendar_data(op, "postgres")

    UNSUPPORTED_OPS = (*PostgresCompiler.UNSUPPORTED_OPS, *_unsupported("postgres"))

    @override
    def visit_Undefined(self, op: ops.Node, **kwargs: object) -> NoReturn:
        _reject("postgres", op)


class _MySQLCompiler(MySQLCompiler):
    SIMPLE_OPS: ClassVar[dict[type[ops.Node], str]] = {
        op: name for op, name in MySQLCompiler.SIMPLE_OPS.items() if op is not ops.IntervalMultiply
    }

    def visit_IntervalMultiply(
        self, op: ops.IntervalMultiply, *, left: sge.Expr, right: sge.Expr
    ) -> sge.Expr:
        quantity = left.this if isinstance(left, sge.Interval) else left
        return sge.Interval(
            this=sge.Paren(this=sge.Mul(this=quantity, expression=sge.Paren(this=right))),
            unit=sge.Var(this=op.dtype.unit.singular.upper()),
        )

    def visit_CalendarRange(self, op: CalendarRange, **kwargs: object) -> sge.Expr:
        return compile_calendar_range(op, "mysql")

    @override
    def visit_DateTimestampTruncate(
        self, op: ops.DateTruncate | ops.TimestampTruncate, *, arg: sge.Expr, unit: object
    ) -> sge.Expr:
        result: sge.Expr
        if op.unit.short == "W":
            result = sge.Anonymous(
                this="DATE_SUB",
                expressions=[
                    self.cast(arg, dt.date),
                    sge.Interval(this=self.f.weekday(arg), unit=self.v.DAY),
                ],
            )
        else:
            result = super().visit_DateTimestampTruncate(op, arg=arg, unit=unit)
        assert isinstance(result, sge.Expr)
        return result

    visit_DateTruncate = visit_TimestampTruncate = visit_DateTimestampTruncate

    def visit_CalendarData(self, op: CalendarData, **kwargs: object) -> sge.Expr:
        return compile_calendar_data(op, "mysql")

    UNSUPPORTED_OPS = (*MySQLCompiler.UNSUPPORTED_OPS, *_unsupported("mysql"))

    @override
    def visit_Undefined(self, op: ops.Node, **kwargs: object) -> NoReturn:
        _reject("mysql", op)


class _TrinoCompiler(_GroupingSetsCompiler, TrinoCompiler):
    rewrites = (*TrinoCompiler.rewrites, Replace(ops.JoinChain, preserve_semi_join_scope))

    @override
    def visit_IntervalFromInteger(
        self, op: ops.IntervalFromInteger, *, arg: sge.Expr, unit: object
    ) -> sge.Expr:
        if op.unit.short == "s":
            # PARSE_DURATION rejects negative offsets. Native integer interval
            # multiplication preserves signed seconds without a text/float path.
            return sge.Mul(
                this=arg,
                expression=sge.Interval(this=sge.Literal.string("1"), unit=self.v.SECOND),
            )
        result = super().visit_IntervalFromInteger(op, arg=arg, unit=unit)
        assert isinstance(result, sge.Expr)
        return result

    def visit_CalendarRange(self, op: CalendarRange, **kwargs: object) -> sge.Expr:
        return compile_calendar_range(op, "trino")

    @override
    def visit_NonNullLiteral(
        self, op: ops.Literal, *, value: object, dtype: dt.DataType
    ) -> sge.Expr | None:
        result: sge.Expr | None
        if isinstance(dtype, dt.Timestamp) and isinstance(value, datetime):
            # The ordinary ISO parser returns timestamp(3), losing boundary
            # microseconds before the outer cast can restore their precision.
            result = self.cast(self.f.from_iso8601_timestamp_nanos(value.isoformat()), dtype)
        else:
            result = super().visit_NonNullLiteral(op, value=value, dtype=dtype)
        assert result is None or isinstance(result, sge.Expr)
        return result

    def visit_CalendarData(self, op: CalendarData, **kwargs: object) -> sge.Expr:
        return compile_calendar_data(op, "trino")

    UNSUPPORTED_OPS = (*TrinoCompiler.UNSUPPORTED_OPS, *_unsupported("trino"))

    @override
    def visit_Undefined(self, op: ops.Node, **kwargs: object) -> NoReturn:
        _reject("trino", op)


def _native_name(backend: str, reducer: str) -> str:
    name = native_aggregate(backend, reducer)
    assert name is not None
    return name


def _known_nonnull_integer(node: ops.Value, inputs: tuple[ops.Reference, ...]) -> bool:
    if isinstance(node, ops.Literal):
        return node.value is not None
    if isinstance(node, ops.Field) and isinstance(node.rel, ops.Reference) and node.rel in inputs:
        node = ops.Field(node.rel.parent, node.name)
    field = direct_physical_field(node, through_joins=False)
    return not node.dtype.nullable and field is not None and not field.dtype.nullable


def _nonnull_integer_equality(op: ops.IdenticalTo, inputs: tuple[ops.Reference, ...] = ()) -> bool:
    return (
        op.left.dtype.is_signed_integer()
        and op.left.dtype.copy(nullable=True) == op.right.dtype.copy(nullable=True)
        and _known_nonnull_integer(op.left, inputs)
        and _known_nonnull_integer(op.right, inputs)
    )


def _first_join_integer_equality(_: ops.JoinChain, **_context: object) -> ops.JoinChain:
    """Use direct equality in the first ON clause, before either input can be null-extended."""
    if not _.rest:
        return _
    first_link, *rest = _.rest
    inputs = (_.first, first_link.table)
    predicates = tuple(
        ops.Equals(value.left, value.right)
        if isinstance(value, ops.IdenticalTo) and _nonnull_integer_equality(value, inputs)
        else value
        for value in first_link.predicates
    )
    if predicates == first_link.predicates:
        return _
    return _.copy(rest=(first_link.copy(predicates=predicates), *rest))


class _ClickHouseCompiler(_GroupingSetsCompiler, ClickHouseCompiler):
    rewrites = (*ClickHouseCompiler.rewrites, Replace(ops.JoinChain, _first_join_integer_equality))

    @override
    def visit_JoinChain(
        self,
        op: ops.JoinChain,
        *,
        first: sge.Expr,
        rest: Sequence[sge.Expr],
        values: Mapping[str, sge.Expr],
    ) -> sge.Expr:
        for link, right in zip(rest, op.rest, strict=True):
            join = link.this if isinstance(link, sge.Alias) else link
            assert isinstance(join, sge.Join)
            condition = join.args.get("on")
            if isinstance(condition, sge.Boolean):
                # 22.3 rejects Bool JOIN constants, and ON 1 loses left rows
                # for an empty right side. ignore(column) is a non-null zero
                # key on either side, preserving an actual outer hash join.
                on = (
                    sge.EQ(
                        this=self.f.ignore(
                            sge.column(
                                next(iter(op.first.schema)), table=first.alias_or_name, quoted=True
                            )
                        ),
                        expression=self.f.ignore(
                            sge.column(
                                next(iter(right.table.schema)),
                                table=join.this.alias_or_name,
                                quoted=True,
                            )
                        ),
                    )
                    if condition.this
                    else sge.Literal.number(0)
                )
                join.set("on", on)
        result = super().visit_JoinChain(op, first=first, rest=rest, values=values)
        assert isinstance(result, sge.Expr)
        return result

    def visit_CalendarRange(self, op: CalendarRange, **kwargs: object) -> sge.Expr:
        return compile_calendar_range(op, "clickhouse")

    def visit_CalendarData(self, op: CalendarData, **kwargs: object) -> sge.Expr:
        return compile_calendar_data(op, "clickhouse")

    @override
    def visit_JoinLink(
        self, op: ops.JoinLink, *, how: str, table: sge.Expr, predicates: Sequence[sge.Expr]
    ) -> sge.Join:
        result = super().visit_JoinLink(op, how=how, table=table, predicates=predicates)
        assert isinstance(result, sge.Join)
        directory = op.table.parent
        if how == "inner" and isinstance(directory, CalendarData) and directory.preserve_matches:
            # One bucket can contribute to several frozen report endpoints.
            result.set("side", "INNER")
            result.set("kind", "ALL")
        return result

    def visit_IntervalMultiply(
        self, op: ops.IntervalMultiply, *, left: sge.Expr, right: sge.Expr
    ) -> sge.Expr:
        quantity = self.f.toInt64(left.this if isinstance(left, sge.Interval) else left)
        return sge.Anonymous(
            this=f"toInterval{op.dtype.unit.singular.title()}",
            expressions=[sge.Mul(this=quantity, expression=sge.Paren(this=right))],
        )

    @override
    def visit_IdenticalTo(
        self, op: ops.IdenticalTo, *, left: sge.Expr, right: sge.Expr
    ) -> sge.Expr:
        if _nonnull_integer_equality(op):
            return sge.EQ(this=left, expression=right)

        def boxed(value: sge.Expr) -> sge.Expr:
            default = sge.Anonymous(
                this="defaultValueOfArgumentType",
                expressions=[sge.Anonymous(this="assumeNotNull", expressions=[value.copy()])],
            )
            return sge.Tuple(
                expressions=[
                    sge.Anonymous(this="isNull", expressions=[value.copy()]),
                    sge.Anonymous(this="ifNull", expressions=[value.copy(), default]),
                ]
            )

        return sge.EQ(this=boxed(left), expression=boxed(right))

    # Ibis generates SIMPLE_OPS visitors after class creation, overriding explicit
    # methods. Remove median entries before defining the parameterized visitors.
    SIMPLE_OPS: ClassVar[dict[type[ops.Node], str]] = {
        **{
            op: name
            for op, name in ClickHouseCompiler.SIMPLE_OPS.items()
            if op not in (ops.Median, ops.ApproxMedian, ops.IntervalMultiply, ops.IdenticalTo)
        },
        ops.CountDistinct: _native_name("clickhouse", "count_distinct"),
    }

    def _quantile(
        self,
        op: ops.Median | ops.Quantile | ops.MultiQuantile | ops.ApproxMedian,
        arg: sge.Expr,
        quantile: sge.Expr,
        where: sge.Expr | None,
        *,
        approximate: bool = False,
        multiple: bool = False,
    ) -> sge.Expr:
        reducer = "approx_quantile" if approximate else "quantile"
        name: str | None = native_aggregate("clickhouse", reducer, op.arg.dtype)
        if name is None:
            _reject("clickhouse", op)
        if multiple:
            name = "quantilesExactInclusive"
        return sge.ParameterizedAgg(
            this=f"{name}If" if where is not None else name,
            expressions=list(quantile.expressions) if multiple else [quantile],
            params=[arg, where] if where is not None else [arg],
        )

    def visit_Quantile(
        self,
        op: ops.Quantile,
        *,
        arg: sge.Expr,
        quantile: sge.Expr,
        where: sge.Expr | None,
    ) -> sge.Expr:
        return self._quantile(op, arg, quantile, where)

    def visit_MultiQuantile(
        self,
        op: ops.MultiQuantile,
        *,
        arg: sge.Expr,
        quantile: sge.Expr,
        where: sge.Expr | None,
    ) -> sge.Expr:
        return self._quantile(op, arg, quantile, where, multiple=True)

    def visit_Median(
        self,
        op: ops.Median,
        *,
        arg: sge.Expr,
        where: sge.Expr | None,
    ) -> sge.Expr:
        return self._quantile(op, arg, sge.convert(0.5), where)

    def visit_ApproxMedian(
        self,
        op: ops.ApproxMedian,
        *,
        arg: sge.Expr,
        where: sge.Expr | None,
    ) -> sge.Expr:
        return self._quantile(op, arg, sge.convert(0.5), where, approximate=True)


class _DistributedClickHouseCompiler(_ClickHouseCompiler):
    """Broadcast complete subquery inputs rather than evaluate shard-local subsets."""

    @override
    def visit_JoinLink(
        self, op: ops.JoinLink, *, how: str, table: sge.Expr, predicates: Sequence[sge.Expr]
    ) -> sge.Join:
        result = super().visit_JoinLink(op, how=how, table=table, predicates=predicates)
        assert isinstance(result, sge.Join)
        result.set("global_", "GLOBAL")
        return result

    @override
    def visit_InSubquery(self, op: ops.InSubquery, *, needle: sge.Expr, rel: sge.Expr) -> sge.Expr:
        result = super().visit_InSubquery(op, needle=needle, rel=rel)
        assert isinstance(result, sge.Expr)
        for membership in result.find_all(sge.In):
            if membership.args.get("query") is not None:
                membership.set("is_global", True)
        return result


def compile_distributed_query(expression: ir.Table, params: Mapping[ir.Scalar, object]) -> str:
    """Compile one Distributed read with a statement-owned Ibis compiler."""
    query = _DistributedClickHouseCompiler().to_sqlglot(expression, params=params, limit=None)
    assert isinstance(query, sge.Expr)
    return str(query.sql(dialect="clickhouse", copy=False, unsupported_level=sg.ErrorLevel.RAISE))


@dataclass
class DuckDBCompilationMemo:
    """SQL ASTs retained only by one source session, never by an Ibis backend."""

    compiler: object
    entries: dict[tuple[ops.Node, int | None, bool], sge.Expr] = field(default_factory=dict)

    @contextmanager
    def activate(self) -> Iterator[None]:
        token = _duckdb_compilation_memo.set(self)
        try:
            yield
        finally:
            _duckdb_compilation_memo.reset(token)


_duckdb_compilation_memo: ContextVar[DuckDBCompilationMemo | None] = ContextVar(
    "duckdb_compilation_memo", default=None
)


# Immutable SQL ASTs for equal unparameterized DuckDB expressions. Each
# source session still owns its memo and receives a private copy, so one
# session cannot mutate another's tree. The bound keeps repeated test and
# analysis compiles from re-running Ibis lowering.
_RENDERED_DUCKDB_SQL: OrderedDict[tuple[ops.Node, bool, bool], sge.Expr] = OrderedDict()
_RENDERED_DUCKDB_SQL_MAX = 2048
_RENDERED_DUCKDB_LOCK = threading.Lock()


class _DuckDBCompiler(_GroupingSetsCompiler, DuckDBCompiler):
    def visit_IsNull(self, op: ops.IsNull, *, arg: sge.Expr) -> sge.Expr:
        # DuckDB parses NOT x IS NULL as NOT (x IS NULL), not (NOT x) IS NULL.
        if isinstance(arg, sge.Not):
            arg = sge.paren(arg, copy=False)
        return arg.is_(sge.Null())

    def visit_NotNull(self, op: ops.NotNull, *, arg: sge.Expr) -> sge.Expr:
        if isinstance(arg, sge.Not):
            arg = sge.paren(arg, copy=False)
        return arg.is_(sge.Not(this=sge.Null()))

    def visit_CalendarRange(self, op: CalendarRange, **kwargs: object) -> sge.Expr:
        return compile_calendar_range(op, "duckdb")

    @override
    def translate(self, op: ops.Node, *, params: Mapping[ir.Expr, object]) -> sge.Expr:
        if params:
            result = super().translate(op, params=params)
            assert isinstance(result, sge.Expr)
            return result
        key = (op, ibis.options.sql.fuse_selects, self.quoted)
        with _RENDERED_DUCKDB_LOCK:
            cached = _RENDERED_DUCKDB_SQL.get(key)
            if cached is not None:
                _RENDERED_DUCKDB_SQL.move_to_end(key)
                return cached.copy()
        result = super().translate(op, params=params)
        assert isinstance(result, sge.Expr)
        with _RENDERED_DUCKDB_LOCK:
            _RENDERED_DUCKDB_SQL[key] = result
            _RENDERED_DUCKDB_SQL.move_to_end(key)
            while len(_RENDERED_DUCKDB_SQL) > _RENDERED_DUCKDB_SQL_MAX:
                _RENDERED_DUCKDB_SQL.popitem(last=False)
        return result.copy()

    @override
    def to_sqlglot(
        self,
        expr: ir.Expr,
        *,
        limit: Literal["default"] | int | None = None,
        params: Mapping[ir.Expr, object] | None = None,
    ) -> sge.Expr:
        memo = _duckdb_compilation_memo.get()
        if memo is None or memo.compiler is not self or params:
            result = super().to_sqlglot(expr, limit=limit, params=params)
            assert isinstance(result, sge.Expr)
            return result
        resolved_limit = ibis.options.sql.default_limit if limit == "default" else limit
        key = (expr.as_table().op(), resolved_limit, ibis.options.sql.fuse_selects)
        if key not in memo.entries:
            result = super().to_sqlglot(expr, limit=resolved_limit, params=params)
            assert isinstance(result, sge.Expr)
            memo.entries[key] = result
        # Ibis renders with copy=False, so no caller may mutate the retained AST.
        return memo.entries[key].copy()

    def visit_CalendarData(self, op: CalendarData, **kwargs: object) -> sge.Expr:
        return sge.to_table(op.name)


def configure_aggregate_compiler(backend: BaseBackend) -> None:
    """Configure a backend instance without changing Ibis's global compilers."""
    if not isinstance(backend, SQLBackend):
        return
    if backend.name == "duckdb":
        if not isinstance(backend.compiler, _DuckDBCompiler):
            backend.compiler = _DuckDBCompiler()
    elif backend.name == "postgres":
        backend.compiler = _PostgresCompiler()
    elif backend.name == "mysql":
        backend.compiler = _MySQLCompiler()
    elif backend.name == "trino":
        backend.compiler = _TrinoCompiler()
    elif backend.name == "clickhouse":
        backend.compiler = _ClickHouseCompiler()
