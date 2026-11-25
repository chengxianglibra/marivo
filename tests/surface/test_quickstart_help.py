"""Quickstart Help examples run unchanged against an authored fixture project."""

from __future__ import annotations

import re

import pytest

import marivo.analysis as mv
from marivo._help.render import render_help_text
from marivo.analysis._help_specs.manifest import REGISTRY as ANALYSIS
from marivo.semantic._help_specs.manifest import REGISTRY as SEMANTIC
from tests.shared_fixtures import DslCaseFactory


def _example(target: str, *, indent: str = "") -> str:
    text = render_help_text(target)[0]
    block = text.split("Example:\n", 1)[1]
    lines: list[str] = []
    for line in block.splitlines():
        if line and not line.startswith(indent):
            break
        if line.startswith("Expected:"):
            break
        lines.append(line.removeprefix(indent))
    return "\n".join(lines).strip() + "\n"


def test_analysis_quickstart_persists_once_and_derives_from_the_saved_result(
    analysis_dsl_case_factory: DslCaseFactory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    analysis_dsl_case_factory("j1")
    code = _example("analysis.quickstart")
    assert "compute(" not in code
    namespace: dict[str, object] = {}
    exec(compile(code, "<analysis-quickstart>", "exec"), namespace)
    output = capsys.readouterr().out
    assert "marivo.frame_ref/v2" in output
    saved = namespace["saved"]
    worst = namespace["worst"]
    assert isinstance(saved, mv.AnalysisFrame) and isinstance(worst, mv.AnalysisFrame)
    assert saved.output_names == (
        "revenue",
        "prior.baseline.revenue",
        "prior.absolute.revenue",
        "prior.relative.revenue",
    )
    assert worst.session_id == saved.session_id
    assert worst.artifact_id != saved.artifact_id
    assert worst.read_page(limit=20).total_count <= 3


def test_semantic_quickstart_finds_inspects_and_checks_readiness(
    analysis_dsl_case_factory: DslCaseFactory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    analysis_dsl_case_factory("j1")
    code = _example("semantic.quickstart", indent="    ")
    namespace: dict[str, object] = {}
    exec(compile(code, "<semantic-quickstart>", "exec"), namespace)
    output = capsys.readouterr().out
    assert "metric:sales.revenue" in output


def test_help_discloses_persist_instead_of_compute_or_pending_export() -> None:
    hidden = {"analysis.analysis_frame.compute", "analysis.analysis_frame.to_pandas"}
    pattern = re.compile(
        r"\bcompute\(|\bcompute\b|analysis_frame\.to_pandas|frame\.to_pandas\(|"
        r"fixed\.to_pandas\(|result\.to_pandas\(\)\nvalues"
    )
    pages = [
        ("analysis" + ("." + d.canonical_id if d.canonical_id else ""))
        for d in ANALYSIS.descriptors
    ] + ["semantic." + d.canonical_id for d in SEMANTIC.descriptors]
    for target in pages:
        if target in hidden:
            continue
        text = render_help_text(target)[0]
        assert pattern.search(text) is None, target
    # Exact pages stay resolvable so every public method keeps its Help contract.
    for target in hidden:
        assert render_help_text(target)[0].startswith(f"Target: {target}\n")
    # Pages and repairs that previously linked compute now route to persist.
    observe = render_help_text("analysis.session.observe")[0]
    assert "marivo.help('analysis.analysis_frame.persist')" in observe
