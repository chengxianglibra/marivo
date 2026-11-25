"""Source-free assembly of current Session semantic authority."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ibis.common.deferred import Deferred

from marivo._definition.types import Owner
from marivo._kernel.input_context import captured_context
from marivo._kernel.validation import is_instance
from marivo.analysis.binding.observation import ObservationOwner, construction_error
from marivo.analysis.binding.source_bindings import SourceParameterScopes
from marivo.analysis.model.errors import reject
from marivo.analysis.model.time_authority import ReportTimeAuthority

if TYPE_CHECKING:
    from pathlib import Path

    from marivo.analysis.materialization.admission import DatasetRuntime
from marivo.analysis.errors import AnalysisRepair, SessionStateError
from marivo.introspection.live.model import LiveHelpTarget
from marivo.semantic import RowExpression, SemanticCatalog, load
from marivo.semantic.spi import (
    FieldExpression,
    RowPredicate,
    bind_field,
    bind_predicate,
    catalog_state,
    catalog_version_state,
    expression_role,
)


def make_source_owner(
    catalog: SemanticCatalog,
    /,
    *,
    session_id: str,
    store_id: str,
    report_time: ReportTimeAuthority,
) -> ObservationOwner:
    """Bind immutable semantic authority without a Dataset family or action port."""
    state = catalog_state(catalog)
    semantic_registry = state.registry
    if not semantic_registry.is_frozen:
        raise construction_error("frozen in-memory semantic Registry", "mutable Registry")
    return ObservationOwner(
        session_id=session_id,
        store_id=store_id,
        catalog_identity=catalog,
        report_time=report_time,
        semantic_registry=semantic_registry,
        sidecar=state.sidecar,
        binding_scopes=SourceParameterScopes.from_registry(semantic_registry),
    )


def _predicate_input(
    value: RowPredicate | None, catalog: SemanticCatalog, owner: Owner, *, location: str
) -> Deferred | None:
    if value is None:
        return None
    if not is_instance(value, RowExpression) or expression_role(value) != "boolean":
        reject(
            "a row Predicate",
            type(value).__name__,
            "Use a condition built from loaded fields or in_population(...).",
            location,
        )
    if captured_context(value).owner not in (None, owner):
        reject(
            "a Predicate owned by this Session",
            "another Store or Session",
            "Rebuild the predicate in its owning Session.",
            location,
        )
    return bind_predicate(value, catalog, owner=owner)


def _field_input(
    value: FieldExpression, catalog: SemanticCatalog, owner: Owner, *, location: str
) -> Deferred:
    if not is_instance(value, RowExpression) or expression_role(value) not in (
        "dimension",
        "time",
        "numeric",
    ):
        reject(
            "a semantic field expression",
            type(value).__name__,
            "Obtain a field from the receiving Catalog.",
            location,
        )
    return bind_field(value, catalog, owner=owner)


def pinned_catalog(runtime: DatasetRuntime, project_root: Path) -> SemanticCatalog:
    """Load a Session's pinned semantic version, pinning the current one on first use.

    A project without authored files has no version to pin and stays unpinned.
    """
    record = runtime.local.record()
    if record.semantic_version is not None:
        # Resume and get_or_create reuse the pinned definitions, never the workspace.
        return load(workspace_dir=project_root, version=record.semantic_version)
    catalog = load(workspace_dir=project_root, domains=record.domains)
    state = catalog_version_state(catalog)
    if state == "unregistered":
        catalog = load(workspace_dir=project_root, domains=record.domains)
        state = catalog_version_state(catalog)
    if state == "empty":
        return catalog
    if state == "unregistered":
        raise SessionStateError(
            message="The Session cannot pin an unregistered semantic version.",
            expected="a semantic version registered in .marivo/semantic/versions/",
            received=catalog.version,
            location="Session.catalog",
            context={"session_id": runtime.session_ref, "semantic_version": catalog.version},
            repair=AnalysisRepair(
                kind="environment",
                action=(
                    "Make .marivo/semantic/versions/ writable, then retry; a resumed Session "
                    "must be able to reload exactly this version."
                ),
                help_target=LiveHelpTarget(surface="semantic", canonical_id="versions"),
            ),
        )
    pinned = runtime.store.pin_semantic_version(runtime.session_ref, catalog.version)
    if pinned != catalog.version:
        return load(workspace_dir=project_root, version=pinned)
    return catalog
