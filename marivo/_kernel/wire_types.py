"""Validate closed wire fields against their declared tuple and scalar shapes."""

from collections.abc import Callable
from types import UnionType
from typing import Literal, Union, get_args, get_origin


def exact_wire_type(value: object, annotation: object) -> bool:
    return isinstance(annotation, type) and type(value) is annotation


def matches_wire_type(
    value: object,
    annotation: object,
    *,
    leaf: Callable[[object, object], bool] = exact_wire_type,
) -> bool:
    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin in (Union, UnionType):
        return any(matches_wire_type(value, item, leaf=leaf) for item in args)
    if origin is Literal:
        return any(type(value) is type(item) and value == item for item in args)
    if origin is tuple:
        if type(value) is not tuple:
            return False
        if len(args) == 2 and args[1] is Ellipsis:
            return all(matches_wire_type(item, args[0], leaf=leaf) for item in value)
        return len(value) == len(args) and all(
            matches_wire_type(item, hint, leaf=leaf) for item, hint in zip(value, args, strict=True)
        )
    return leaf(value, annotation)
