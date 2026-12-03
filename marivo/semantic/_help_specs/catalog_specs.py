"""Semantic catalog capability specifications."""

from __future__ import annotations

from marivo._authoring.model import AuthoringCapability, AuthoringEffects, AuthoringInputRequirement
from marivo.introspection.live.model import LiveHelpTarget
from marivo.semantic._help_specs.builders import (
    _LOCAL,
    _capability,
    _parameter_input,
)

SPECS: tuple[AuthoringCapability, ...] = (
    _capability(
        "SemanticCatalog.get",
        "marivo.semantic.catalog.SemanticCatalog.get",
        "Retrieve one immutable typed semantic object by canonical kind:path string or uncomposed ms.ref.* lookup symbol. get resolves the identity in this Catalog and returns a closed analysis input. Check object.kind before kind-specific operations. No model calls or datasource reads; object.show() and object.definition disclose captured facts.",
        kind="method",
        output="SemanticObject",
        inputs=(
            AuthoringInputRequirement(role="receiver", family="SemanticCatalog"),
            _parameter_input("subject", "str | LookupSymbol", "id"),
        ),
        effects=_LOCAL,
        example="revenue = catalog.get(ms.ref.metric('sales.revenue'))\nassert revenue.kind == 'metric'\nrevenue.show()",
        public_entrypoint="catalog.get",
        see_also=(LiveHelpTarget(surface="analysis", canonical_id="analysis_frame.show"),),
    ),
    _capability(
        "SemanticCatalog.search",
        "marivo.semantic.catalog.SemanticCatalog.search",
        "Search business meaning or list loaded definitions. Omit query or pass '' to browse every filtered object in canonical ID order without a model. kind/domain/entity filter both recall channels. In lexical and hybrid search, exact IDs and paths rank first. Complete declared aliases match after Unicode, whitespace and case normalization and rank next in canonical ID order. All complete alias hits survive relevance gates and candidate windows. The matched alias leads the item's match snippets. "
        "Hybrid text search packs business definitions, guardrails and direct dependency context to the configured model budgets. Optional text can be omitted from model input. Required text beyond the budget raises an input_length error. Hybrid may call models and write local caches. "
        "Each call returns one page (default limit=10; any positive integer). print(page) displays a bounded card; items retains the full page. Continue with next_cursor and the same query and filters. candidate_count is the filtered browse total or the size of the fixed text ranking.",
        kind="method",
        output="CatalogPage",
        inputs=(AuthoringInputRequirement(role="receiver", family="SemanticCatalog"),),
        effects=AuthoringEffects(
            data_access="local_metadata_read",
            connection="none",
            mutations=("project_state",),
            flags=("may_call_model", "may_write_search_cache"),
        ),
        example="page = catalog.search('销售额', kind='metric')  # An authored alias\nprint(page)",
        public_entrypoint="catalog.search",
    ),
)


def _result_method_capabilities() -> tuple[AuthoringCapability, ...]:
    """Register native consumption methods advertised by semantic result types."""
    rows: list[AuthoringCapability] = []
    for module, owner, name, output, example in (
        (
            "catalog_model.objects",
            "SemanticObject",
            "related",
            "CatalogPage",
            'entry.related("dependencies").show()',
        ),
        (
            "catalog_model.objects",
            "SemanticObject",
            "to_dict",
            "dict[str, JsonValue]",
            "data = entry.to_dict()",
        ),
        ("catalog_model.objects", "SemanticObject", "to_json", "Text", "text = entry.to_json()"),
        (
            "catalog_model.objects",
            "SemanticObject",
            "show",
            "None",
            'entry.show(section="context", max_output_bytes=None)',
        ),
        (
            "catalog_entries",
            "CatalogPage",
            "to_dict",
            "dict[str, JsonValue]",
            "data = page.to_dict()",
        ),
        ("catalog_entries", "CatalogPage", "to_json", "Text", "text = page.to_json()"),
        ("catalog_entries", "CatalogPage", "show", "None", "page.show(max_output_bytes=None)"),
        (
            "catalog_entries",
            "CatalogPage",
            "render",
            "Text",
            "text = page.render(max_output_bytes=None)",
        ),
    ):
        rows.append(
            _capability(
                f"{owner}.{name}",
                f"marivo.semantic.{module}.{'_SemanticObject' if owner == 'SemanticObject' else owner}.{name}",
                "Display the current page with exact shown/omitted counts. max_output_bytes=None removes the display budget, not pagination; items/to_json contain the page and next_cursor retrieves later pages. No datasource or model calls."
                if owner == "CatalogPage" and name in ("show", "render")
                else "Read complete captured directory data or display a bounded projection. Related navigation stays within the loaded scope; no datasource or model calls.",
                kind="method",
                output=output,
                inputs=(AuthoringInputRequirement(role="receiver", family=owner),),
                effects=_LOCAL,
                example=example,
                public_entrypoint=f"{'page' if owner == 'CatalogPage' else 'entry'}.{name}",
            )
        )
    for module, owner in (
        ("readiness", "ReadinessReport"),
        ("readiness", "ReadinessInputSummary"),
        ("readiness", "ReadinessIssue"),
        ("runtime_check.results", "ValidationReport"),
        ("runtime_check.results", "ValidationCheckResult"),
    ):
        rows.append(
            _capability(
                f"{owner}.to_dict",
                f"marivo.semantic.{module}.{owner}.to_dict",
                "Serialize this result's current facts to a dictionary without rerunning checks or reading business data.",
                kind="method",
                output="dict[str, object]",
                inputs=(AuthoringInputRequirement(role="receiver", family=owner),),
                example="facts = result.to_dict()",
                public_entrypoint="result.to_dict",
            )
        )
    return tuple(rows)
