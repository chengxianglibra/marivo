"""Consumed physical fields of derived Ibis expressions."""

import ibis.expr.operations as ops
import ibis.expr.types as ir


def direct_physical_field(node: ops.Value, *, through_joins: bool = True) -> ops.Field | None:
    """Follow a direct projected or grouped field through value-preserving relations."""
    while isinstance(node, ops.Field):
        relation = node.rel
        if isinstance(relation, ops.DatabaseTable):
            return node
        # Join projections can refer to ordinary self references before Ibis
        # gives their fields the nullability of the joined result.
        if not through_joins and isinstance(relation, ops.Reference):
            return None
        if isinstance(relation, (ops.Reference, ops.Filter, ops.Distinct)):
            node = ops.Field(relation.parent, node.name)
        elif isinstance(relation, ops.Aggregate) and node.name in relation.groups:
            node = relation.groups[node.name]
        elif (
            isinstance(relation, ops.Project)
            or (through_joins and isinstance(relation, ops.JoinChain))
        ) and node.name in relation.values:
            node = relation.values[node.name]
        else:
            return None
    return None


def physical_fields(value: ir.Value) -> tuple[ops.Field, ...]:
    """Follow only consumed projection expressions through aliases to source fields."""
    found: dict[ops.Field, None] = {}

    def visit(node: ops.Value) -> None:
        if isinstance(node, ops.Field):
            definition = node.rel.values.get(node.name)
            if definition is not None:
                visit(definition)
            elif isinstance(node.rel, ops.Reference):
                visit(ops.Field(node.rel.parent, node.name))
            else:
                found[node] = None
        else:
            for child in node.args:
                if isinstance(child, ops.Value):
                    visit(child)
                elif isinstance(child, tuple):
                    for item in child:
                        if isinstance(item, ops.Value):
                            visit(item)

    visit(value.op())
    return tuple(found)
