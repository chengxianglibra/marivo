"""Public inspection of one Frame's captured datasource dependencies."""

from marivo.analysis.core.frame_data import (
    ExpressionFrameBacking,
    LiteralFrameBinding,
    SourceFrameBinding,
)
from marivo.analysis.dsl.frame import AnalysisFrame
from marivo.analysis.materialization.frame_inputs import capture_frame_inputs
from marivo.analysis.materialization.query_source_dependencies import (
    query_datasources,
    query_entities,
    reject_missing_source_definition,
)
from marivo.analysis.model.errors import reject
from marivo.analysis.model.frame_contracts import frame_backing


def required_datasources(frame: AnalysisFrame) -> frozenset[str]:
    """Resolve the datasource IDs needed to materialize one AnalysisFrame.

    Args: frame: The exact expression or completed Frame to inspect.
    Returns: An immutable set of declared datasource IDs, including schema preparation.
    Example: ``ids = mv.required_datasources(frame)``.
    Constraints: Uses captured bindings without opening sources, resolving credentials,
    reading result payloads or materializing data. Fixed inputs and source-free expressions
    yield an empty set. Explicit attribution can require fresh sources. An unresolved
    dependency or JSON request parameter raises AnalysisError with a repair. Check authorization
    before execution.
    """
    if not isinstance(frame, AnalysisFrame):
        reject(
            "one AnalysisFrame output",
            type(frame).__name__,
            "Pass each AnalysisFrame output individually.",
            "analysis.required_datasources.frame",
            canonical_id="required_datasources",
        )
    datasources: set[str] = set()
    for current in capture_frame_inputs(frame).source_frames.values():
        backing = frame_backing(current)
        assert isinstance(backing, ExpressionFrameBacking)
        binding = backing.root
        if isinstance(binding, LiteralFrameBinding):
            continue
        assert isinstance(binding, SourceFrameBinding)
        try:
            entities = query_entities(
                binding.graph,
                binding.state,
                frame_key_inputs=frozenset(item.input_id for item in binding.frame_key_inputs),
            )
        except KeyError as error:
            reject_missing_source_definition(error.args[0])
        datasources.update(query_datasources(entities, binding.state))
    return frozenset(datasources)
