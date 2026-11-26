"""Closed native operation identities shared by inspection and attribution."""

import inspect
import operator
from typing import Final

import ibis

NATIVE_METHODS: Final = frozenset(
    {
        "abs",
        "sqrt",
        "round",
        "cast",
        "ifelse",
        "coalesce",
        "nullif",
        "isnull",
        "notnull",
        "name",
        "clip",
        "log",
        "exp",
        "least",
        "greatest",
        "cases",
        "isin",
    }
)
NATIVE_FUNCTIONS: Final = (
    (ibis.ifelse, inspect.unwrap(ibis.ifelse), "ifelse"),
    (ibis.coalesce, inspect.unwrap(ibis.coalesce), "coalesce"),
    (ibis.cases, inspect.unwrap(ibis.cases), "cases"),
    (ibis.least, inspect.unwrap(ibis.least), "least"),
    (ibis.greatest, inspect.unwrap(ibis.greatest), "greatest"),
    (ibis.literal, inspect.unwrap(ibis.literal), "literal"),
)
BINARY_SYMBOLS: Final = (
    (operator.add, "add"),
    (operator.sub, "subtract"),
    (operator.mul, "multiply"),
    (operator.truediv, "divide"),
    (operator.floordiv, "floor_divide"),
    (operator.mod, "modulus"),
    (operator.pow, "power"),
    (operator.eq, "equal"),
    (operator.ne, "not_equal"),
    (operator.lt, "less"),
    (operator.le, "less_equal"),
    (operator.gt, "greater"),
    (operator.ge, "greater_equal"),
    (operator.and_, "and"),
    (operator.or_, "or"),
    (operator.xor, "xor"),
)
