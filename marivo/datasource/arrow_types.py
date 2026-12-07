"""Native numeric Arrow carriers shared by provider readers."""

import pandas as pd
import pyarrow as pa

from marivo.datasource.errors import DatasourceSourceCapabilityError, repair


def native_pandas_type(dtype: pa.DataType) -> pd.ArrowDtype | None:
    """Keep native integers and floating validity before pandas conversion."""
    return (
        pd.ArrowDtype(dtype) if pa.types.is_integer(dtype) or pa.types.is_floating(dtype) else None
    )


def require_decimal_transport(frame: pd.DataFrame, schema: pa.Schema) -> None:
    """Reject floating transport only when the actual issued SQL returns Decimal."""
    for field in schema:
        if pa.types.is_decimal(field.type) and pa.types.is_floating(
            pa.array(frame[field.name], from_pandas=True).type
        ):
            raise DatasourceSourceCapabilityError(
                message="Exact Decimal values arrived through floating transport.",
                expected=f"{field.name}: exact {field.type} values",
                received=f"{field.name}: floating carrier",
                location="datasource adapter",
                repair=repair(
                    kind="inspect",
                    canonical_id="inspect",
                    action="Use a reader or source view preserving Decimal values. Do not cast rounded floats back to Decimal; original integer precision cannot be recovered.",
                ),
            )
