"""Data kernels and fixed-input checks in the existing Query scheduler."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Literal

import pandas as pd
import pyarrow as pa
import pytest

from marivo._definition.query import (
    FilterValues,
    PresenceSlot,
    ReduceValues,
    SelectValues,
    Statistic,
    TopValues,
    ValueBinary,
    ValueLiteral,
    ValueSlot,
)
from marivo.analysis.compiler.frame_plan import plan_frame
from marivo.analysis.compiler.optimization import optimize_query
from marivo.analysis.compiler.query_stages import FrameInput
from marivo.analysis.core import data_validation, frozen_calendar
from marivo.analysis.core.attachments import OutputAttachment
from marivo.analysis.core.data_validation import normalize_complete_frame
from marivo.analysis.core.frame_data import CompletedFrameData, CompletedFrameResult
from marivo.analysis.core.frame_operations import (
    FixedFrameInput,
    FrameOperation,
    FrameOperationKind,
)
from marivo.analysis.dsl.frame import AnalysisFrame
from marivo.analysis.errors import AnalysisError
from marivo.analysis.materialization.admission import DatasetRuntime
from marivo.analysis.materialization.frame_paging import _memory_range
from marivo.analysis.materialization.graph_source_execution import run_frame_plan
from marivo.analysis.methods.carriers.stages import StageOutput
from marivo.analysis.model.coordinate_schema import calendar_directory_schema
from marivo.analysis.model.data_schema import (
    BuiltinCalendarData,
    CalendarDataAxis,
    DataAxis,
    DataSchema,
    FrozenCalendarData,
)
from marivo.analysis.model.data_types import (
    DataColumn,
    DecimalDataType,
    DurationDataType,
    ScalarDataType,
)
from marivo.analysis.model.frame_metadata import EvaluationRecord, FrameResultMetadata


def _data(rows: pd.DataFrame | None = None) -> CompletedFrameData:
    schema = DataSchema(
        (
            DataAxis(
                "place", (DataColumn("key", "place", ScalarDataType("string"), True),), name="place"
            ),
        ),
        (
            DataColumn("a", "a", ScalarDataType("int64"), True, "CNY"),
            DataColumn("b", "b", ScalarDataType("int64"), True, "CNY"),
        ),
        value_paths=(("a",), ("b",)),
    )
    return CompletedFrameData(
        schema,
        rows
        if rows is not None
        else pd.DataFrame(
            {
                "key": ["C", "A", "B", None],
                "a": pd.Series([10, 10, None, 5], dtype="int64[pyarrow]"),
                "b": pd.Series([None, 20, 30, 40], dtype="int64[pyarrow]"),
            }
        ),
    )


def _keys(frame: pd.DataFrame) -> list[str | None]:
    return [None if pd.isna(value) else str(value) for value in frame["key"]]


def test_completed_stage_handoff_keeps_independent_typed_rows() -> None:
    data = _data()
    original = data.copy_rows()
    output = StageOutput.from_completed(data)
    pd.testing.assert_frame_equal(output.table, original)
    assert output.columns == data.schema.columns
    assert output.keys == data.schema.key_fields
    assert output.frame_schema == data.schema
    assert output.key_groups == (("key",),)
    output.table.loc[0, "a"] = 99
    pd.testing.assert_frame_equal(data.copy_rows(), original)


def test_completed_chain_and_memory_page_do_not_rescan_proven_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    data = _data()

    def unexpected_scan(*args: object, **kwargs: object) -> None:
        raise AssertionError("an already proven complete key was scanned again")

    monkeypatch.setattr(data_validation, "_validate_stage_keys", unexpected_scan)
    monkeypatch.setattr(frozen_calendar, "_unique", unexpected_scan)
    _, rows = _run(
        data,
        FilterValues(ValueBinary("ge", ValueSlot(1), ValueLiteral(20))),
        SelectValues((("kept", ValueSlot(1)),)),
        TopValues(2, ValueSlot(0), True),
    )
    assert _keys(rows) == [None, "B"]
    assert rows["value.0"].tolist() == [40, 30]
    completed = CompletedFrameData(data.schema, data.copy_rows(), unique_keys=data.unique_keys)
    page, _ = _memory_range(completed, 0, 2, completed.schema.columns)
    assert _keys(page.rows) == ["C", "A"]
    page.rows.loc[0, "a"] = 999
    assert completed.copy_rows()["a"].tolist() == [10, 10, pd.NA, 5]


def _run(
    data: CompletedFrameData, *operations: FrameOperationKind
) -> tuple[DataSchema, pd.DataFrame]:
    root = FixedFrameInput("fixed-exact", data.schema)
    expression = FrameOperation((root,), operations[0]) if operations else root
    for operation in operations[1:]:
        expression = FrameOperation((expression,), operation)
    compiled = plan_frame(expression, {})
    compiled = replace(
        compiled, lowered=replace(compiled.lowered, plan=optimize_query(compiled.lowered.plan))
    )

    def read(stage: FrameInput) -> CompletedFrameData:
        assert stage.input_id == root.input_id
        return data

    def forbidden(input_id: str, output: StageOutput) -> StageOutput:
        raise AssertionError("fixed inputs reached source adapter")

    result = run_frame_plan(compiled, source_prepared={}, read_fixed=read, adapt_source=forbidden)
    return compiled.schema, result.table


def test_select_where_keep_input_sequence_and_null_masks() -> None:
    data = _data()
    schema, result = _run(
        data,
        SelectValues(
            (("sum", ValueBinary("add", ValueSlot(0), ValueSlot(1))), ("a", ValueSlot(0)))
        ),
    )
    assert _keys(result) == ["C", "A", "B", None]
    assert result["value.0"].isna().tolist() == [True, False, True, False]
    assert result["value.1"].isna().tolist() == [False, False, True, False]
    assert schema.values[0].unit == "CNY"
    _, selected = _run(data, FilterValues(ValueBinary("ge", ValueSlot(1), ValueLiteral(20))))
    assert _keys(selected) == ["A", "B", None]
    assert _keys(data.copy_rows()) == ["C", "A", "B", None]


def test_fixed_comparison_distinguishes_exact_decimal_float_and_valid_nan(tmp_path: Path) -> None:
    schema = replace(
        _data().schema,
        values=(
            DataColumn("a", "a", DecimalDataType(18, 1), True),
            DataColumn("b", "b", ScalarDataType("float64"), True),
        ),
    )
    data = CompletedFrameData(
        schema,
        pd.DataFrame(
            {
                "key": ["nan", "null", "finite", "infinity", "zero"],
                "a": [Decimal("0.1"), None, Decimal("0.2"), Decimal("0.1"), Decimal("-0.1")],
                "b": pd.arrays.ArrowExtensionArray(
                    pa.array([float("nan"), None, 0.1, float("inf"), -0.0], from_pandas=False)
                ),
            }
        ),
    )
    runtime = DatasetRuntime.create(tmp_path, "exact-comparisons", timezone="UTC")
    metadata = FrameResultMetadata(
        "comparison-input", EvaluationRecord(datetime(2026, 12, 7, tzinfo=timezone.utc), (), ())
    )
    frame = AnalysisFrame._from_memory(runtime.local, CompletedFrameResult(data, metadata))
    a, b = frame["a"], frame["b"]
    masks = frame.select({"ordered": b < 1.0, "mixed": a < 0.1, "missing": b.is_null()}).to_pandas()
    assert masks["ordered"].tolist() == [False, pd.NA, True, False, True]
    assert masks["mixed"].tolist() == [True, pd.NA, False, True, True]
    assert masks["missing"].tolist() == [False, True, False, False, False]
    selected = frame.where(~(b < 1.0) & (a < 0.1)).to_pandas()
    assert selected.iloc[:, 0].tolist() == ["nan", "infinity"]


def test_fixed_ordered_integer_comparisons_keep_exact_values_and_keys(tmp_path: Path) -> None:
    minimum, maximum = -(2**63), 2**63 - 1
    large = 2**53 + 3
    keys = ["z", "a", "m", "b", None, "d", "s", "c"]
    data = _data(
        pd.DataFrame(
            {
                "key": keys,
                "a": [maximum, minimum, large + 1, large, -7, 0, None, 4],
                "b": [maximum, minimum, large, large + 1, -8, None, 0, 4],
            },
            dtype=object,
        )
    )
    runtime = DatasetRuntime.create(tmp_path, "ordered-integers", timezone="UTC")
    metadata = FrameResultMetadata(
        "ordered-integer-input",
        EvaluationRecord(datetime(2026, 10, 20, tzinfo=timezone.utc), (), ()),
    )
    frame = AnalysisFrame._from_memory(runtime.local, CompletedFrameResult(data, metadata))
    a, b = frame["a"], frame["b"]
    comparisons = {
        "less": a < b,
        "less_equal": a <= b,
        "greater": a > b,
        "greater_equal": a >= b,
        "column_first": a > large,
        "literal_first": large + 1 <= a,
        "above_minimum": a > minimum,
        "below_maximum": a < maximum,
        "past_minimum": a > minimum - 1,
        "past_maximum": a < maximum + 1,
        "fraction": a > Decimal("9007199254740995.5"),
        "boolean": (a > 0) < True,
    }
    selected = frame.select(comparisons).compute().to_pandas()
    assert pa.array(selected["place"]).to_pylist() == keys
    for name, expected in {
        "less": [False, False, False, True, False, None, None, False],
        "less_equal": [True, True, False, True, False, None, None, True],
        "greater": [False, False, True, False, True, None, None, False],
        "greater_equal": [True, True, True, False, True, None, None, True],
        "column_first": [True, False, True, False, False, False, None, False],
        "literal_first": [True, False, True, False, False, False, None, False],
        "above_minimum": [True, False, True, True, True, True, None, True],
        "below_maximum": [False, True, True, True, True, True, None, True],
        "past_minimum": [True, True, True, True, True, True, None, True],
        "past_maximum": [True, True, True, True, True, True, None, True],
        "fraction": [True, False, True, False, False, False, None, False],
        "boolean": [False, True, False, False, True, True, None, False],
    }.items():
        values = pa.array(selected[name])
        assert values.type == pa.bool_()
        assert values.to_pylist() == expected
    for name, expected_keys in {
        "greater_equal": ["z", "a", "m", None, "c"],
        "column_first": ["z", "m"],
        "literal_first": ["z", "m"],
    }.items():
        filtered = frame.where(comparisons[name]).compute().to_pandas()
        assert pa.array(filtered["place"]).to_pylist() == expected_keys


def test_bound_ordered_comparison_supports_scalar_left_and_empty_int64() -> None:
    data = _data()
    predicate = ValueBinary("lt", ValueLiteral(10), ValueSlot(1))
    operation = SelectValues((("larger", predicate),))
    _, selected = _run(data, operation)
    assert pa.array(selected["value.0"]).to_pylist() == [None, True, True, True]

    empty = _data(data.copy_rows().iloc[:0].copy())
    _, selected = _run(empty, operation)
    values = pa.array(selected["value.0"])
    assert values.type == pa.bool_()
    assert values.to_pylist() == []


@pytest.mark.parametrize(
    "descending,expected", [(True, ["A", "C", None, "B"]), (False, [None, "A", "C", "B"])]
)
def test_global_top_uses_complete_key_ties_and_na_last(
    descending: bool, expected: list[str | None]
) -> None:
    _, result = _run(_data(), TopValues(4, ValueSlot(0), descending))
    assert _keys(result) == expected
    _, chained = _run(
        _data(),
        TopValues(3, ValueSlot(0), descending),
        SelectValues((("kept", ValueSlot(0)),)),
        FilterValues(ValueBinary("ge", ValueSlot(0), ValueLiteral(0))),
    )
    assert _keys(chained) == expected[:3]


def test_statistics_use_independent_masks_and_empty_scalar_contract() -> None:
    operation = ReduceValues(
        (
            ("a_mean", Statistic("mean", ValueSlot(0))),
            ("b_mean", Statistic("mean", ValueSlot(1))),
            ("rows", Statistic("row_count")),
        ),
        (),
    )
    _, result = _run(_data(), operation)
    assert result.iloc[0].tolist() == [25 / 3, 30, 4]
    data = _data()
    empty = CompletedFrameData(data.schema, data.copy_rows().iloc[:0].copy())
    _, result = _run(empty, operation)
    assert len(result) == 1 and result.iloc[0, :2].isna().all() and result.iloc[0, 2] == 0
    _, result = _run(empty, ReduceValues((("sum", Statistic("sum", ValueSlot(0))),), (0,)))
    assert result.empty


def test_reduce_keeps_whole_composite_axis_and_canonical_group_order() -> None:
    key_a = DataColumn("ka", "country", ScalarDataType("string"), False)
    key_b = DataColumn("kb", "city", ScalarDataType("string"), False)
    extra = DataColumn("part", "part", ScalarDataType("int64"), False)
    value = DataColumn("v", "revenue", ScalarDataType("int64"), True)
    schema = DataSchema(
        (
            DataAxis("city", (key_a, key_b), kind="member", name="city"),
            DataAxis("part", (extra,), name="part"),
        ),
        (value,),
        value_paths=(("revenue",),),
    )
    data = CompletedFrameData(
        schema,
        pd.DataFrame(
            {"ka": ["US", "CN", "US"], "kb": ["X", "Y", "X"], "part": [2, 1, 1], "v": [10, 30, 20]}
        ),
    )
    output, result = _run(data, ReduceValues((("total", Statistic("sum", ValueSlot(0))),), (0,)))
    assert tuple(c.slot_id for c in output.axes[0].columns) == ("ka", "kb")
    assert list(result.itertuples(index=False, name=None)) == [("CN", "Y", 30), ("US", "X", 30)]
    _, ranked = _run(data, TopValues(3, ValueLiteral(1), True))
    assert list(ranked.loc[:, ["ka", "kb", "part"]].itertuples(index=False, name=None)) == [
        ("CN", "Y", 1),
        ("US", "X", 1),
        ("US", "X", 2),
    ]


@pytest.mark.parametrize("unit", ["s", "ms", "us", "ns"])
def test_duration_arithmetic_and_statistics_preserve_exact_ticks(
    unit: Literal["s", "ms", "us", "ns"],
) -> None:
    dtype = DurationDataType(unit)
    key = DataColumn("k", "k", ScalarDataType("int64"), False)
    duration = DataColumn("d", "duration", dtype, True, "elapsed")
    schema = DataSchema(
        (DataAxis("k", (key,), name="k"),), (duration,), value_paths=(("duration",),)
    )
    rows = pd.DataFrame(
        {"k": [2, 1, 3], "d": pd.Series([1, 3, None], dtype=f"duration[{unit}][pyarrow]")}
    )
    data = CompletedFrameData(schema, rows)
    output, doubled = _run(
        data, SelectValues((("double", ValueBinary("mul", ValueSlot(0), ValueLiteral(2))),))
    )
    assert output.values[0].dtype == dtype
    assert doubled["value.0"].array.__arrow_array__().cast("int64").to_pylist() == [2, 6, None]
    output, reduced = _run(
        data,
        ReduceValues(
            (("mean", Statistic("mean", ValueSlot(0))), ("sum", Statistic("sum", ValueSlot(0)))), ()
        ),
    )
    assert output.values[0].dtype == dtype
    assert reduced["value.0"].array.__arrow_array__().cast("int64").to_pylist() == [2]
    assert reduced["value.1"].array.__arrow_array__().cast("int64").to_pylist() == [4]


def test_decimal_precision_and_current_row_mean() -> None:
    key = DataColumn("k", "k", ScalarDataType("int64"), False)
    column = DataColumn("v", "aov", DecimalDataType(20, 2), True, "CNY")
    schema = DataSchema((DataAxis("k", (key,), name="k"),), (column,), value_paths=(("aov",),))
    data = CompletedFrameData(
        schema, pd.DataFrame({"k": [1, 2], "v": [Decimal("100.00"), Decimal("10.00")]})
    )
    _, result = _run(data, ReduceValues((("mean", Statistic("mean", ValueSlot(0))),), ()))
    assert result.iloc[0, 0] == Decimal("55.00")


def test_all_na_sum_and_mean_stay_null_while_count_uses_rows() -> None:
    original = _data()
    rows = original.copy_rows()
    rows["a"] = pd.Series([None] * len(rows), dtype="int64[pyarrow]")
    data = CompletedFrameData(original.schema, rows)
    _, result = _run(
        data,
        ReduceValues(
            (
                ("sum", Statistic("sum", ValueSlot(0))),
                ("mean", Statistic("mean", ValueSlot(0))),
                ("rows", Statistic("row_count")),
            ),
            (),
        ),
    )
    assert result.iloc[0, :2].isna().all() and result.iloc[0, 2] == 4


def test_strict_arithmetic_is_not_erased_by_later_select_or_top_zero() -> None:
    strict = SelectValues(
        (
            ("strict", ValueBinary("mul", ValueSlot(0), ValueLiteral(1e308))),
            ("kept", ValueSlot(1)),
        )
    )
    assert len(_run(_data(), strict, SelectValues((("only", ValueSlot(1)),)))[1]) == len(
        _data().copy_rows()
    )
    assert _run(_data(), strict, TopValues(0, ValueSlot(1), True))[1].empty


def test_presence_paths_are_directories_and_reduce_removes_presence() -> None:
    data = _data()
    presence = DataColumn("present", "outer.left_present", ScalarDataType("boolean"), False)
    schema = replace(data.schema, presence=(presence,), presence_paths=(("outer", "left_present"),))
    rows = data.copy_rows()
    rows["present"] = [False, True, True, False]
    data = CompletedFrameData(schema, rows)
    output, selected = _run(
        data,
        FilterValues(PresenceSlot(("outer", "left_present"))),
        SelectValues((("copy", ValueSlot(1)),)),
    )
    assert _keys(selected) == ["A", "B"]
    assert output.presence_paths == (("outer", "left_present"),)
    assert selected["present"].tolist() == [True, True]
    output, _ = _run(data, ReduceValues((("rows", Statistic("row_count")),), ()))
    assert output.presence == ()
    assert output.presence_paths == ()


def _calendar_directory(axis: CalendarDataAxis) -> OutputAttachment:
    assert axis.frozen is not None
    schema = calendar_directory_schema(axis)
    return OutputAttachment(
        axis.frozen.directory_name,
        schema,
        pd.DataFrame(
            {
                axis.columns[0].slot_id: pd.Series(
                    [0],
                    dtype="float64[pyarrow]"
                    if axis.columns[0].dtype == ScalarDataType("float64")
                    else "int64[pyarrow]",
                ),
                "nominal_label": pd.Series(["2026-01-01"], dtype="string[pyarrow]"),
                "ordinal": pd.Series([0], dtype="int64[pyarrow]"),
                "nominal_ordinal": pd.Series([24300], dtype="int64[pyarrow]"),
                "selection": pd.Series(["full"], dtype="string[pyarrow]"),
                "cutoff": pd.Series([None], dtype="string[pyarrow]"),
            }
        ),
    )


def test_coordinate_attachments_are_validated_on_entry_and_copied_at_handoff() -> None:
    key = DataColumn("k", "bucket", ScalarDataType("int64"), False)
    axis = CalendarDataAxis(
        "calendar",
        (key,),
        "UTC",
        name="calendar",
        frozen=FrozenCalendarData(BuiltinCalendarData("month", 1), "directory"),
    )
    value = DataColumn("v", "value", ScalarDataType("int64"), True)
    schema = DataSchema((axis,), (value,), value_paths=(("value",),))
    attachment = _calendar_directory(axis)
    data = CompletedFrameData(schema, pd.DataFrame({"k": [0], "v": [7]}), (attachment,))
    original_attachment = data.copy_attachments()[0].rows
    compiled = plan_frame(
        FrameOperation(
            (FixedFrameInput("calendar", schema),), SelectValues((("copy", ValueSlot(0)),))
        ),
        {},
    )

    def no_source(input_id: str, output: StageOutput) -> StageOutput:
        raise AssertionError("fixed calendar reached source adapter")

    result = run_frame_plan(
        compiled, source_prepared={}, read_fixed=lambda stage: data, adapt_source=no_source
    )
    assert tuple(a.name for a in result.frame_attachments) == ("directory",)
    result.frame_attachments[0].rows["nominal_label"] = [99]
    pd.testing.assert_frame_equal(data.copy_attachments()[0].rows, original_attachment)
    with pytest.raises(AnalysisError):
        CompletedFrameData(schema, data.copy_rows(), result.frame_attachments)


def _float_rows() -> tuple[DataSchema, pd.DataFrame]:
    key = DataColumn("key", "key", ScalarDataType("float64"), False)
    first = DataColumn("a", "a", ScalarDataType("float64"), True)
    unused = DataColumn("b", "b", ScalarDataType("float64"), True)
    schema = DataSchema(
        (DataAxis("key", (key,), name="key"),), (first, unused), value_paths=(("a",), ("b",))
    )
    return schema, pd.DataFrame({"key": [1.0], "a": [1.0], "b": [0.0]})


@pytest.mark.parametrize("invalid", [float("inf"), -float("inf")])
@pytest.mark.parametrize(
    "operation",
    [
        SelectValues((("only_a", ValueSlot(0)),)),
        TopValues(0, ValueSlot(0), True),
        FilterValues(ValueLiteral(False)),
    ],
)
def test_native_infinite_unused_fixed_column_does_not_block_consumers(
    invalid: float, operation: FrameOperationKind
) -> None:
    schema, rows = _float_rows()
    data = CompletedFrameData(schema, rows)
    data._rows["b"] = [invalid]
    _, actual = _run(data, operation)
    assert (
        actual.empty
        if isinstance(operation, (TopValues, FilterValues))
        else actual["value.0"].tolist() == [1.0]
    )


@pytest.mark.parametrize("invalid", [float("inf"), -float("inf")])
@pytest.mark.parametrize("column", ["key", "b"])
def test_complete_validation_preserves_native_infinite_stage_cells(
    invalid: float, column: str
) -> None:
    schema, rows = _float_rows()
    rows[column] = [invalid]
    assert (
        normalize_complete_frame(rows, schema.columns, schema.key_fields)[column].iloc[0] == invalid
    )
    for constructor in (StageOutput.from_frame, StageOutput.from_source_frame):
        transient = constructor(rows, schema.columns, schema.key_fields)
        assert (
            normalize_complete_frame(transient.table, transient.columns, transient.keys)[
                column
            ].iloc[0]
            == invalid
        )


def test_complete_float_validation_preserves_na() -> None:
    schema, _ = _float_rows()
    rows = pd.DataFrame({"key": [1.0, 2.0], "a": [1.0, None], "b": [0.0, float("nan")]})
    data = CompletedFrameData(schema, rows)
    assert data.copy_rows().iloc[[1]][["a", "b"]].isna().all().all()
    for constructor in (StageOutput.from_frame, StageOutput.from_source_frame):
        output = constructor(rows, schema.columns, schema.key_fields)
        checked = normalize_complete_frame(output.table, output.columns, output.keys)
        assert checked.iloc[[1]][["a", "b"]].isna().all().all()


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), -float("inf")])
def test_arrow_valid_nonfinite_is_not_a_missing_value(invalid: float) -> None:
    schema, rows = _float_rows()
    rows["b"] = pd.Series(
        pd.arrays.ArrowExtensionArray(pa.array([invalid], type=pa.float64(), from_pandas=False))
    )
    retained = CompletedFrameData(schema, rows).copy_rows()["b"]
    assert not retained.isna().iloc[0]
    if invalid != invalid:
        assert retained.iloc[0] != retained.iloc[0]
    else:
        assert retained.iloc[0] == invalid
