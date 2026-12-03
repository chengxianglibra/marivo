"""Task discovery preserves exact owners, count meanings and recovery boundaries."""

from __future__ import annotations

import inspect
import re
from collections import Counter
from itertools import pairwise
from pathlib import Path
from typing import get_origin

import pytest

import marivo.analysis as mv
from marivo._authoring.model import AuthoringCapability
from marivo._help.model import MarivoHelpTargetError, NativeHelpRoute
from marivo._help.render import render_help_text
from marivo._help.route import route_help_target
from marivo.analysis._help_specs.manifest import REGISTRY
from marivo.analysis.model.disclosure import CallableInput, NavigationInput
from marivo.analysis.model.help_contracts import ANALYSIS_HELP_RENDER_BUDGETS
from marivo.datasource._help_specs.manifest import REGISTRY as DATASOURCE_REGISTRY
from marivo.datasource.runtime.adapters import SourceSession
from marivo.introspection.live.reflect import import_registered_callable, return_annotation_text
from marivo.semantic._help_specs.manifest import REGISTRY as SEMANTIC_REGISTRY
from tests.shared_fixtures import DslCaseFactory


def _links(target: str) -> tuple[str, ...]:
    return tuple(
        re.findall(r"marivo\.help\(['\"]([a-z_][a-z0-9_.]*)['\"]\)", render_help_text(target)[0])
    )


def test_global_roots_offer_only_the_owning_task_choices() -> None:
    assert _links("root") == ("authoring", "analysis")
    assert _links("authoring") == (
        "semantic.load",
        "semantic.catalog",
        "datasource.connections",
        "datasource.inspection",
        "semantic.model",
        "semantic.expressions",
        "semantic.validation",
        "ontology",
    )
    assert _links("analysis") == (
        "analysis.inputs",
        "analysis.operators",
        "analysis.sessions",
        "analysis.execution",
        "analysis.results",
        "analysis.quickstart",
        "analysis.session.get_or_create",
    )


def test_first_discovery_reaches_a_meaningful_exact_choice_within_four_reads() -> None:
    for path in (
        ("analysis", "analysis.operators", "analysis.population.count"),
        ("analysis", "analysis.inputs", "semantic.expressions", "semantic.metric"),
        ("authoring", "semantic.expressions", "semantic.rescale"),
        ("authoring", "semantic.load"),
        ("authoring", "semantic.catalog", "semantic.semantic_catalog.search"),
        ("authoring", "semantic.model", "semantic.domain.define"),
        ("authoring", "semantic.model", "semantic.entity.define"),
        ("authoring", "semantic.model", "semantic.relationship.define"),
        ("authoring", "semantic.model", "semantic.metric.define"),
        ("authoring", "semantic.model", "semantic.measure", "semantic.measure.from_column"),
        ("authoring", "semantic.model", "semantic.dimension", "semantic.dimension.from_column"),
        (
            "authoring",
            "semantic.model",
            "semantic.time_dimension",
            "semantic.time_dimension.from_column",
        ),
        ("authoring", "datasource.inspection", "datasource.inspect"),
        ("analysis", "analysis.operators", "analysis.session.observe", "semantic.predicate"),
        ("analysis", "analysis.operators", "analysis.analysis_frame.attribute"),
        ("analysis", "analysis.operators", "analysis.session.values"),
        ("analysis", "analysis.operators", "analysis.session.frame"),
        (
            "analysis",
            "analysis.inputs",
            "analysis.inputs.population",
            "analysis.population.classify",
        ),
        (
            "analysis",
            "analysis.inputs",
            "analysis.inputs.population",
            "analysis.session.population_from",
        ),
        (
            "analysis",
            "analysis.operators",
            "analysis.analysis_frame.correlate",
        ),
        (
            "analysis",
            "analysis.inputs",
            "analysis.inputs.frame",
            "analysis.analysis_frame.coord",
        ),
        ("analysis", "analysis.sessions", "analysis.session.persisted_frame"),
        (
            "analysis",
            "analysis.results",
            "analysis.results.inspect",
            "analysis.analysis_frame.source_reads",
        ),
        (
            "analysis",
            "analysis.results",
            "analysis.results.service",
            "analysis.results.service.http",
        ),
        (
            "analysis",
            "analysis.results",
            "analysis.results.service",
            "analysis.results.service.http",
        ),
    ):
        assert len(path) <= 4
        for current, following in pairwise(path):
            assert following in _links(current), (current, following)
        route = route_help_target(path[-1])
        assert isinstance(route, NativeHelpRoute)


def test_required_secondary_routes_keep_their_real_native_owners() -> None:
    for page, required in (
        ("analysis.inputs", ("semantic.expressions",)),
        (
            "analysis.inputs.catalog",
            (
                "semantic.semantic_catalog.search",
                "semantic.semantic_catalog.get",
                "semantic.readiness",
                "authoring",
            ),
        ),
        ("analysis.inputs.population", ("analysis.population.count", "semantic.predicate")),
        (
            "analysis.inputs.population.paths",
            ("analysis.path.define", "analysis.relationship_step", "semantic.relationship.at"),
        ),
        (
            "analysis.operators",
            ("semantic.entity.count", "analysis.row_count", "analysis.session.observe"),
        ),
        (
            "analysis.inputs.comparison",
            ("analysis.baseline", "analysis.offset", "analysis.ordinal"),
        ),
        (
            "analysis.inputs.frame",
            ("analysis.column", "analysis.frame_axis", "analysis.value_statistic"),
        ),
        ("analysis.results.inspect", ("analysis.analysis_frame.source_reads",)),
        ("analysis.sessions", ("analysis.operators",)),
    ):
        links = _links(page)
        for target in required:
            assert links.count(target) == 1
            route_help_target(target)


def test_count_choices_disclose_distinct_domains_and_completion() -> None:
    page = "analysis.operators"
    links = _links(page)
    for target in ("analysis.population.count", "semantic.entity.count", "analysis.row_count"):
        assert target in links
    population_count = REGISTRY.by_canonical_id("population.count")
    row_count = REGISTRY.by_canonical_id("row_count")
    assert isinstance(population_count, CallableInput)
    assert isinstance(row_count, CallableInput)
    assert population_count.discovery_group == "operators"
    assert row_count.discovery_group == "operators"


def test_analysis_pages_are_static_deterministic_and_keep_primary_ownership(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("Static task Help entered a Session or source")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(mv.Session, "catalog", property(forbidden))
    monkeypatch.setattr(mv.session, "get_or_create", forbidden)
    monkeypatch.setattr(SourceSession, "__enter__", forbidden)
    monkeypatch.setattr(SourceSession, "execute", forbidden)
    primary: Counter[str] = Counter()
    for descriptor in REGISTRY.descriptors:
        if not isinstance(descriptor, NavigationInput):
            continue
        target = "analysis" + ("." + descriptor.canonical_id if descriptor.canonical_id else "")
        text = render_help_text(target)[0]
        assert text == render_help_text(target)[0]
        budget = ANALYSIS_HELP_RENDER_BUDGETS[descriptor.render_class]
        assert len(_links(target)) <= budget.max_outgoing_routes
        # The coordinator adds three header facts and a separating blank line.
        assert len(text.splitlines()) <= budget.max_lines + 4
        assert len(text) <= budget.max_codepoints + 100
        assert text.count("\nExample:\n") <= budget.max_examples_or_snippets
        if descriptor.canonical_id == "":
            assert text.count("\nExample:\n") == 1
        for linked in _links(target):
            route_help_target(linked)
        primary.update(descriptor.members)
    assert all(count == 1 for count in primary.values())
    for descriptor in REGISTRY.descriptors:
        if isinstance(descriptor, CallableInput) and descriptor.discovery_group:
            assert primary[descriptor.canonical_id] == 1
    assert not (tmp_path / ".marivo").exists()


def test_column_operator_reference_remains_discoverable_without_flattening_task_page() -> None:
    assert "analysis.column" in _links("analysis.inputs.frame")
    page = render_help_text("analysis.column")[0]
    operators = ("__add__", "__rsub__", "__truediv__", "__and__", "__or__", "__invert__")
    for name in operators:
        target = "analysis.column." + name
        assert target in page
        route_help_target(target)


@pytest.mark.parametrize(
    ("target", "parameter", "producers"),
    (
        ("session.observe", "metrics", ("analysis.inputs.catalog", "semantic.expressions")),
        (
            "session.observe",
            "by",
            (
                "analysis.inputs.catalog",
                "analysis.time_scope.by",
            ),
        ),
        ("session.observe", "where", ("semantic.predicate", "analysis.session.time_scope")),
        ("session.read", "population", ("analysis.session.members",)),
        ("session.read", "on", ("analysis.population.axes",)),
        ("path.define", "steps", ("semantic.relationship", "semantic.relationship.at")),
        ("time_scope.by", "grain", ("analysis.grain.define",)),
        ("analysis_frame.reduce", "values", ("analysis.value_statistic", "analysis.column.sum")),
        ("analysis_frame.reduce", "by", ("analysis.analysis_frame.axis",)),
        (
            "analysis_frame.compare",
            "baselines",
            ("analysis.baseline", "analysis.session.persisted_frame"),
        ),
        ("analysis_frame.compare", "on", ("analysis.analysis_frame.axes",)),
        ("analysis_frame.compare", "match", ("analysis.inputs.comparison",)),
        ("baseline", "match", ("analysis.inputs.comparison",)),
        ("analysis_frame.where", "predicate", ("analysis.column",)),
    ),
)
def test_parameter_acquisition_is_adjacent_and_independently_resolvable(
    target: str, parameter: str, producers: tuple[str, ...]
) -> None:
    page = render_help_text("analysis." + target)[0]
    for producer in producers:
        assert parameter in page
        assert producer in page
        route_help_target(producer)


def test_discovery_and_parameter_links_support_a_fresh_question(
    analysis_dsl_case_factory: DslCaseFactory,
) -> None:
    analysis_dsl_case_factory("j2")
    for current, following in (
        ("analysis", "analysis.session.get_or_create"),
        ("analysis.inputs", "analysis.inputs.catalog"),
        ("analysis.inputs.catalog", "semantic.semantic_catalog.search"),
        ("analysis.inputs.catalog", "semantic.semantic_catalog.get"),
        ("analysis.operators", "analysis.session.observe"),
        ("analysis.session.observe", "analysis.session.time_scope"),
        ("analysis.session.observe", "analysis.analysis_frame.persist"),
        ("analysis.analysis_frame.reduce", "analysis.column.sum"),
        ("analysis.analysis_frame.compare", "analysis.baseline"),
    ):
        assert following in _links(current)

    # No preselected Session, closed Metric or time input is handed to this question.
    session = mv.session.get_or_create("help-fresh-question", timezone="UTC")
    candidates = session.catalog.search("revenue", kind="metric", limit=5)
    candidate = next(item for item in candidates.items if item.path == "sales.revenue")
    entry = session.catalog.get(candidate.id)
    assert entry.kind == "metric"
    august = session.time_scope(start="2026-08-01", end="2026-09-01")
    fixed = session.observe({"value": entry}, where=august).compute()
    assert fixed.to_pandas()["value"].tolist() == [180]

    summary = fixed.reduce({"total": fixed["value"].sum()}).compute()
    assert summary.to_pandas()["total"].tolist() == [180]
    previous = fixed.select({"value": fixed["value"] / 2})
    comparison = fixed.compare({"reference": mv.baseline(previous)}).compute()
    data = comparison.to_pandas()
    assert data["reference.absolute.value"].tolist() == [90]
    assert data["reference.relative.value"].tolist() == [1]


def test_authoring_parameters_keep_complete_native_acquisition_and_real_links() -> None:

    expected = {
        "entity.define": {
            "datasource": "semantic.ref.datasource",
            "source": "datasource.sources",
            "versioning": "semantic.snapshot",
            "default_time": "semantic.ref.time_dimension",
        },
        "measure.from_column": {
            "entity": "semantic.ref.entity",
            "column": "datasource.inspect",
            "additivity": "semantic.measure",
            "status_time_dimension": "semantic.time_dimension",
        },
        "time_dimension.from_column": {"parse": "semantic.time.parsing"},
        "relationship.define": {"keys": "semantic.join_on"},
    }
    for target, producers in expected.items():
        descriptor = SEMANTIC_REGISTRY.by_canonical_id(target)
        assert isinstance(descriptor, AuthoringCapability)
        for name, producer in producers.items():
            requirement = next(
                r for r in descriptor.input_requirements if name in r.parameter_names
            )
            assert requirement.description
            assert producer in {link.display for link in requirement.acquisition}
            assert producer in _links("semantic." + target)
    for registry, complete in (
        (
            SEMANTIC_REGISTRY,
            (
                "load",
                "domain.define",
                "entity.define",
                "dimension.define",
                "dimension.from_column",
                "time_dimension.define",
                "time_dimension.from_column",
                "measure.define",
                "measure.from_column",
                "metric.define",
                "relationship.define",
            ),
        ),
        (
            DATASOURCE_REGISTRY,
            (
                "env",
                "s3_secret",
                "http_bearer_secret",
                "http_headers_secret",
                "duckdb",
                "trino",
                "mysql",
                "postgres",
                "clickhouse",
                "load",
                "inspect",
                "raw_sql",
            ),
        ),
    ):
        for canonical_id in complete:
            descriptor = registry.by_canonical_id(canonical_id)
            assert isinstance(descriptor, AuthoringCapability)
            assert descriptor.callable_path is not None
        descriptors = (
            registry.by_canonical_id(canonical_id) for canonical_id in registry.canonical_ids()
        )
        for descriptor in descriptors:
            if not isinstance(descriptor, AuthoringCapability) or descriptor.callable_path is None:
                continue
            value = import_registered_callable(descriptor.callable_path)
            assert callable(value)
            parameters = inspect.signature(value).parameters
            target = descriptor.live_target.display
            links = _links(target)
            for link_name in links:
                route_help_target(link_name)
            names = [
                name
                for requirement in descriptor.input_requirements
                for name in requirement.parameter_names
            ]
            assert len(names) == len(set(names)), target
            assert set(names) <= parameters.keys(), target
            if descriptor.canonical_id in complete:
                assert set(names) == parameters.keys() - {"self", "cls"}, target
            for requirement in descriptor.input_requirements:
                for name in requirement.parameter_names:
                    parameter = parameters[name]
                    if parameter.kind not in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
                        optional = parameter.default is not inspect.Parameter.empty
                        assert (requirement.min_count == 0) == optional, (target, name)
                for link in requirement.acquisition:
                    assert link.display in links


def test_analysis_exact_callable_returns_and_links_match_live_api() -> None:
    def members(annotation: str) -> set[str]:
        # The pandas alias is used by the annotations. Other qualifiers are significant.
        return {
            "pandas.DataFrame" if member == "pd.DataFrame" else member
            for member in annotation.split(" | ")
        }

    for descriptor in REGISTRY.descriptors:
        if not isinstance(descriptor, CallableInput):
            continue
        target = f"analysis.{descriptor.canonical_id}"
        links = _links(target)
        for link in links:
            route_help_target(link)
        for parameter in descriptor.parameters:
            for link in parameter.targets:
                qualified = (
                    link
                    if link.startswith(("semantic.", "datasource.", "analysis."))
                    else f"analysis.{link}"
                )
                assert qualified in links, (target, parameter.name, qualified)
        for binding in descriptor.bindings:
            assert callable(binding.implementation)
            annotation = binding.signature.return_annotation
            actual = (
                annotation.__name__
                if isinstance(annotation, type) and get_origin(annotation) is None
                else return_annotation_text(binding.implementation)
            )
            assert actual is not None and members(actual) == members(descriptor.output), (
                target,
                actual,
                descriptor.output,
            )


def test_retired_task_topics_fail_without_aliases() -> None:
    for target in (
        "datasource.authoring",
        "semantic.authoring",
        "semantic.model.identity",
        "semantic.model.fields",
        "semantic.model.relationships",
        "semantic.builders",
        "semantic.builders.entity_history",
        "semantic.builders.field_metric_support",
        "semantic.builders.governed_temporal",
        "semantic.builders.relationship",
        "semantic.builders.temporal_parsing",
        "semantic.checks",
        "semantic.objects",
        "semantic.time_parameter",
        "semantic.metric_time_parameter",
        "semantic.metric_time_parameter_binding",
        "semantic.metric_time_constraint",
        "semantic.metric.bind_time",
        "analysis.time_group",
        "analysis.artifacts",
        "analysis.artifacts.reads",
        "analysis.catalog",
        "analysis.catalog.temporal",
        "analysis.entry",
        "analysis.evidence",
        "analysis.results.evidence",
        "analysis.methods",
        "analysis.methods.attribute",
        "analysis.methods.compare",
        "analysis.methods.metric",
        "analysis.methods.metric.summary",
        "analysis.methods.rows",
        "analysis.methods.rows.expressions",
        "analysis.population_tasks",
        "analysis.runtime",
        "analysis.runtime.sessions",
        "analysis.runtime.values",
        "analysis.session.namespace",
        "analysis.windows",
        "analysis.source",
        "analysis.frame",
        "analysis.frame.expressions",
        "analysis.frame.rows",
        "analysis.frame.statistics",
        "analysis.frame.compare",
    ):
        with pytest.raises(MarivoHelpTargetError):
            route_help_target(target)
