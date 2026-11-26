"""Public contribution targets and explicit investigation continuation journeys."""

from __future__ import annotations

import pytest

import marivo.analysis as mv
from marivo.analysis.errors import AnalysisError
from tests.shared_fixtures import DslCaseFactory, catalog_value


@pytest.mark.release
def test_fixed_multibaseline_targets_keep_their_own_source_bindings(
    analysis_dsl_case_factory: DslCaseFactory,
) -> None:
    case = analysis_dsl_case_factory("j2")
    session = case.session
    revenue = catalog_value(case.catalog, "sales.revenue", kind="metric")
    region = catalog_value(case.catalog, "sales.customer.region", kind="dimension")
    channel = catalog_value(case.catalog, "sales.order.channel", kind="dimension")
    july = session.observe(
        {"revenue": revenue},
        by=(region,),
        where=session.time_scope(start="2026-07-01", end="2026-08-01"),
    )
    august = session.observe(
        {"revenue": revenue},
        by=(region,),
        where=session.time_scope(start="2026-08-01", end="2026-09-01"),
    )
    september = session.observe(
        {"revenue": revenue},
        by=(region,),
        where=session.time_scope(start="2026-09-01", end="2026-10-01"),
    )
    compared = september.compare(
        {
            "july": mv.baseline(july, on=tuple(zip(september.axes, july.axes, strict=True))),
            "august": mv.baseline(august, on=tuple(zip(september.axes, august.axes, strict=True))),
        }
    ).compute()
    selected = compared.where(
        compared.coord(compared.axis("sales.customer.region")) == "east"
    ).compute()
    targets = selected.select(
        {
            "july_change": selected["july.absolute.revenue"],
            "august_change": selected["august.absolute.revenue"],
        }
    ).compute()
    report = targets.attribute(by=(channel,)).compute()
    rows = report.to_pandas()
    for name, expected in (("july_change", 30), ("august_change", 50)):
        assert rows[f"contribution.{name}"].tolist() == [expected]
        assert rows[f"total.{name}"].tolist() == [expected]
        assert rows[f"observed_total.{name}"].tolist() == [expected]
        assert rows[f"contribution_share.{name}"].tolist() == [1]
    assert len(report.axes) == 2


def test_unsupported_quantile_continues_through_explicit_parent_key_bridge(
    analysis_dsl_case_factory: DslCaseFactory,
) -> None:
    case = analysis_dsl_case_factory("j2")
    session = case.session
    amount = catalog_value(case.catalog, "sales.order.amount", kind="measure")
    region = catalog_value(case.catalog, "sales.customer.region", kind="dimension")
    channel = catalog_value(case.catalog, "sales.order.channel", kind="dimension")
    metric = amount.quantile(0.5)
    observed = session.observe({"median": metric}, by=(region,)).compute()
    parents = observed.where(observed.coord(observed.axes[0]) == "east").compute()
    with pytest.raises(AnalysisError):
        parents.attribute(by=(channel,))
    keys = session.population_from(parents, on=((parents.axes[0], region),))
    detail = session.observe(
        {"median": metric}, by=(region, channel), where=mv.in_population(keys)
    ).compute()
    assert detail.to_pandas()["median"].tolist() == [100]
    assert detail.output_names == ("median",)


@pytest.mark.parametrize(
    ("dimension", "key", "change"),
    [("sales.order.status", "paid", -70), ("sales.customer.region", "east", -20)],
)
def test_reopened_calendar_change_retains_pairing_and_fixed_key(
    analysis_dsl_case_factory: DslCaseFactory,
    dimension: str,
    key: str,
    change: int,
) -> None:
    session = analysis_dsl_case_factory("j2").session
    revenue = catalog_value(session.catalog, "sales.revenue", kind="metric")
    group = catalog_value(session.catalog, dimension, kind="dimension")
    channel = catalog_value(session.catalog, "sales.order.channel", kind="dimension")
    month = mv.grain("month")
    july = session.time_scope(start="2026-07-01", end="2026-08-01").by(month)
    august = session.time_scope(start="2026-08-01", end="2026-09-01").by(month)
    baseline = session.observe({"q": revenue}, by=(july, group))
    current = session.observe({"q": revenue}, by=(august, group))
    compared = current.compare({"july": mv.baseline(baseline, match=mv.ordinal())})
    selected = compared.fix(compared.axis(dimension), key)
    parent = selected.select({"change": selected["july.absolute.q"]}).persist()
    resumed = mv.session.resume(parent.session_id)
    reopened = resumed.persisted_frame(parent.artifact_id)

    attributed = reopened.attribute(by=(channel,)).persist()
    rows = attributed.to_pandas(time_details=True)
    assert rows["channel"].tolist() == ["web"]
    assert rows["observed_total.change"].tolist() == [change]
    assert rows["contribution.change"].tolist() == [change]


@pytest.mark.release
def test_wide_report_preview_and_cold_diagnostics_use_exact_target_paths(
    analysis_dsl_case_factory: DslCaseFactory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    case = analysis_dsl_case_factory("j2")
    revenue = catalog_value(case.catalog, "sales.revenue", kind="metric")
    region = catalog_value(case.catalog, "sales.customer.region", kind="dimension")
    source = case.session.observe({f"metric_{i}": revenue for i in range(8)})
    report = source.attribute(by=(region,)).compute()
    report.show()
    text = capsys.readouterr().out
    artifact = report.persist()
    reopened = case.session.persisted_frame(artifact.artifact_id)
    reopened.show()
    cold_text = capsys.readouterr().out
    detail_path = "detail.value.metric_7"
    assert detail_path in text and detail_path in cold_text
    assert detail_path in reopened.output_names
    selected = reopened.select({"original": reopened[detail_path]}).compute()
    assert selected.to_pandas()["original"].tolist() == [610, 50, 0]
    assert selected.method_facts[0].targets == report.method_facts[0].targets
