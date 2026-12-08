"""Finite remote Query relation qualification, separate from numeric finishing."""

from __future__ import annotations

import ibis.expr.operations as ops
import ibis.expr.types as ir

from marivo._definition.expressions import EntityCount, SourceAggregate, SourceWeightedMean
from marivo._definition.rows import RowField
from marivo._kernel.validation import is_instance
from marivo.analysis.compiler.lowered_query import LoweredRead
from marivo.analysis.compiler.query_program import ResultProgram
from marivo.analysis.compiler.query_stages import SourceReadStage, read_reduction, require_reduction
from marivo.analysis.materialization.ordinary_key_admission import stored_group_input
from marivo.analysis.model.data_types import DecimalDataType, ScalarDataType
from marivo.datasource.runtime_spi import SourceSession, physical_fields


def qualified_query_provider(owner: SourceSession) -> bool:
    """Recognize providers with an implemented relation route, not all shapes."""
    return owner.provider.query_policy.key_fusion != "none"


def _qualify_clickhouse_strings(
    owner: SourceSession, stage: SourceReadStage, read: LoweredRead
) -> str | None:
    leaves = set(read.expression.op().find(ops.DatabaseTable))
    string_fields = tuple(
        field
        for column in stage.columns
        if column.dtype == ScalarDataType("string")
        for field in physical_fields(read.expression[column.slot_id])
    )
    matched: set[ops.Node] = set()
    for bound in owner.bindings():
        if bound.relation.op() not in leaves:
            continue
        names = {field.name for field in string_fields if field.rel == bound.relation.op()}
        try:
            issue = owner.table_join_issue(bound)
            if issue is not None:
                return issue
            if names and not names <= owner.string_facts.query_string_columns(bound):
                return "ClickHouse encoded string carriers retain their typed reader boundary"
        except Exception:
            return "ClickHouse Query fusion requires visible topology and string metadata"
        matched.add(bound.relation.op())
    if not leaves or not leaves <= matched:
        return "ClickHouse Query fusion has an unqualified physical table"
    return None


def _query_carrier_issue(
    owner: SourceSession,
    stage: SourceReadStage,
    identity_slots: frozenset[str],
    attribute_slots: frozenset[str] = frozenset(),
    *,
    exact_fields: bool = False,
    exact_groups: bool = False,
) -> str | None:
    """Reject unsupported output shapes without acquiring provider metadata."""
    policy = owner.provider.query_policy
    if not policy.needs_remote_carrier_qualification:
        return "this remote provider has no qualified Query relation route"
    if read_reduction(stage) is None:
        if any(
            column.dtype != ScalarDataType("string")
            and not (column.slot_id in identity_slots and column.dtype == ScalarDataType("int64"))
            and not (
                policy.key_fusion == "collated"
                and column.slot_id in attribute_slots
                and column.dtype == ScalarDataType("int64")
            )
            and not (
                (
                    policy.key_fusion == "numeric"
                    or (exact_fields and column.slot_id in attribute_slots)
                )
                and (column.slot_id not in stage.keys or column.slot_id in attribute_slots)
                and (
                    column.dtype in (ScalarDataType("int64"), ScalarDataType("float64"))
                    or isinstance(column.dtype, DecimalDataType)
                )
            )
            for column in stage.columns
        ):
            return "remote field relations retain numeric, time and complete integer carrier boundaries"
        return None
    node = require_reduction(stage).node
    if not (
        isinstance(node, EntityCount)
        or (isinstance(node, SourceAggregate) and node.reducer in ("count", "count_distinct"))
        or (
            policy.key_fusion == "numeric"
            and (
                isinstance(node, SourceWeightedMean)
                or (
                    is_instance(node, SourceAggregate)
                    and node.reducer in ("sum", "min", "max", "mean")
                )
            )
        )
    ):
        return "remote aggregate producers retain their owning numeric finish"
    if any(
        column.dtype != ScalarDataType("string")
        and not (exact_groups and column.dtype == ScalarDataType("int64"))
        for column in stage.columns
        if column.slot_id in stage.keys
    ):
        return "remote aggregate producer numeric coordinates retain their pandas key boundary"
    return None


def qualify_query_source(
    owner: SourceSession,
    stage: SourceReadStage,
    read: LoweredRead,
    identity_slots: frozenset[str],
    attribute_slots: frozenset[str] = frozenset(),
    *,
    exact_fields: bool = False,
    exact_groups: bool = False,
) -> str | None:
    """Qualify the retained source carriers after their local shape is admitted."""
    issue = _query_carrier_issue(
        owner,
        stage,
        identity_slots,
        attribute_slots,
        exact_fields=exact_fields,
        exact_groups=exact_groups,
    )
    if issue is not None:
        return issue
    if owner.provider.dialect.requires_decoded_string_catalog:
        return _qualify_clickhouse_strings(owner, stage, read)
    if (
        owner.provider.query_policy.key_fusion == "collated"
        and stage.keys
        and read_reduction(stage) is not None
    ):
        return _aggregate_key_collation(owner, stage, read)
    return None


def direct_frame_group(owner: SourceSession, stage: SourceReadStage, read: LoweredRead) -> bool:
    """Admit total grouped count and extrema over direct physical integers."""
    reduction = read_reduction(stage)
    aggregate = read.expression.op()
    if not (
        owner.provider.query_policy.key_fusion == "numeric"
        and stage.keys
        and not (stage.predicates or read.numeric_checks or read.population_checks)
        and reduction is not None
        and isinstance(aggregate, ops.Aggregate)
        and tuple(aggregate.groups) == stage.keys
        and all(column.dtype == ScalarDataType("int64") for column in stage.columns)
        and stored_group_input(aggregate)
    ):
        return False
    node = reduction.node
    return (
        isinstance(node, SourceAggregate)
        and node.reducer in ("count", "min", "max")
        and node.nulls == "ignore"
        and isinstance(node.operand, RowField)
    )


def qualify_native_field_relation(
    stage: SourceReadStage,
    read: LoweredRead,
    owner: SourceSession,
    identities: set[str],
    field_input: bool,
    admitted: set[str],
    *,
    frame_endpoint: bool = False,
) -> str | None:
    """Qualify native field transport and its retained declared checks."""
    qualified_frame_fields = frame_endpoint and field_input
    if not qualified_frame_fields:
        if owner.provider.query_policy.key_fusion == "key_counts" and any(
            (
                not (
                    column.dtype == ScalarDataType("int64")
                    and (column.slot_id in identities or field_input)
                )
                and column.dtype != ScalarDataType("string")
            )
            or isinstance(column.dtype, DecimalDataType)
            for column in stage.columns
        ):
            return "PostgreSQL field relations qualify decoded strings and complete identity keys; other values retain their pandas boundary"
        if not owner.provider.query_policy.supports_fused_arithmetic and any(
            column.dtype == ScalarDataType("float64") for column in stage.columns
        ):
            return "floating producer slots retain pandas missing-value semantics"
    if any(name not in admitted for name, _ in read.numeric_checks) or {
        name for name, _ in read.numeric_checks
    } != {name for name, _, _ in stage.preparation_checks}:
        return "field producer retains an unsupported check"
    if any(
        check.expected
        not in (
            "non-null complete identity keys",
            "a non-null complete identity for every input tuple",
        )
        for check in read.population_checks
    ):
        return "field producer retains an unsupported Population check"
    return None


def _aggregate_key_collation(
    owner: SourceSession, stage: SourceReadStage, read: LoweredRead
) -> str | None:
    for key in stage.keys:
        fields = physical_fields(read.expression[key])
        if not fields:
            return "MySQL aggregate keys require a physical binary NO PAD collation"
        for physical in fields:
            found_owner = False
            for bound in owner.bindings():
                if physical.rel != bound.relation.op():
                    continue
                found_owner = True
                if not owner.string_facts.original_key_string(bound, physical.name):
                    return "MySQL aggregate keys retain their native collation grouping boundary"
            if not found_owner:
                return "MySQL aggregate key collation has no physical source owner"
    return None


def qualify_query_top(owner: SourceSession, program: ResultProgram, score: ir.Value) -> str | None:
    """Admit native numeric and byte-string ordering after leaf qualification."""
    policy = owner.provider.query_policy
    if not qualified_query_provider(owner):
        return "this provider has no qualified Query Top route"
    if not (
        score.type().is_string()
        or score.type().is_integer()
        or (policy.key_fusion == "numeric" and score.type().is_numeric())
    ):
        return "remote Top retains its established pandas score method"
    return None
