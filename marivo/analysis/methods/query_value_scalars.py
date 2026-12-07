"""Exact Arrow carriers for local comparisons."""

from datetime import date
from decimal import Decimal

import pandas as pd
import pyarrow as pa

from marivo._definition.query import ValueExpression, ValueLiteral


def comparison_literal(expression: ValueExpression) -> pa.Scalar | None:
    if not isinstance(expression, ValueLiteral):
        return None
    value = expression.value
    if type(value) is int and -(2**63) <= value < 2**63:
        return pa.scalar(value, type=pa.int64())
    try:
        if isinstance(value, (float, str)) or type(value) is date:
            return pa.scalar(value, from_pandas=False)
        if isinstance(value, Decimal) and value.is_finite():
            return pa.scalar(value)
    except (pa.ArrowException, OverflowError, UnicodeEncodeError):
        return None
    return None


def comparison_type(values: pd.Series | pa.Scalar) -> pa.DataType | None:
    """Read the actual carrier of a comparison operand."""
    if isinstance(values, pa.Scalar):
        return values.type
    dtype = values.dtype
    if not isinstance(dtype, pd.ArrowDtype):
        return None
    native = dtype.pyarrow_dtype
    if native in (pa.int64(), pa.float64(), pa.string(), pa.date32()) or (
        pa.types.is_decimal(native) or pa.types.is_timestamp(native) or pa.types.is_duration(native)
    ):
        return native
    return None


def comparison_operand(
    value: pd.Series | pa.Scalar, dtype: pa.DataType
) -> pa.Scalar | pa.Array | pa.ChunkedArray:
    arrow = value if isinstance(value, pa.Scalar) else pa.array(value, from_pandas=True)
    if pa.types.is_timestamp(dtype) or pa.types.is_duration(dtype):
        return arrow.cast(pa.int64())
    return arrow
