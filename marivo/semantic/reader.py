"""SemanticProject lifecycle and internal semantic runtime helpers.

Agent-facing semantic reading goes through ``ms.load()`` and ``SemanticCatalog``.
"""

from __future__ import annotations

import sqlite3
import warnings
from collections.abc import Iterable, Sequence
from contextlib import AbstractContextManager
from pathlib import Path

from marivo._kernel.config import AUTHORED_DIR, SEMANTIC_DIR, load_semantic_layer_paths
from marivo._kernel.project import resolve_project_root
from marivo._kernel.refs import Ref, SemanticKindTag
from marivo._kernel.symbolic import LookupSymbol, native_symbol_ref
from marivo.datasource.runtime_spi import DatasourceConnectionConfig, DatasourceConnectionService
from marivo.datasource.spi import DatasourceIR, current_resolver
from marivo.semantic.catalog import SemanticCatalog
from marivo.semantic.compiled_types import CompiledSemanticState
from marivo.semantic.errors import (
    ErrorKind,
    SemanticError,
    SemanticLoadError,
    StructuredWarning,
    _raise,
)
from marivo.semantic.expressions.ir import CompiledExpressionSidecar
from marivo.semantic.loader import LoadResult, load_project
from marivo.semantic.readiness import (
    ReadinessInputSummary,
    ReadinessIssue,
    ReadinessReport,
    build_readiness_report,
)
from marivo.semantic.runtime_check.materializer import EntityRuntimeMetadata
from marivo.semantic.static_check.registry import Registry
from marivo.semantic.version_store import (
    VersionStoreError,
    checkout,
    register,
    resolve,
    root_label,
    snapshot_sources,
)

__all__ = [
    "ReadinessInputSummary",
    "ReadinessIssue",
    "ReadinessReport",
    "SemanticProject",
]


class SemanticProject:
    """Primary reader for a loaded semantic project.

    For agent-facing reading, use ms.load() which returns a SemanticCatalog.

    This reader sits one level below ``ms.load()``: ``load()`` returns the raw
    ``LoadResult``, and ``catalog()`` is the explicit bridge from that result
    to a browseable ``SemanticCatalog``.  Prefer the one-shot
    ``ms.load(workspace_dir=...)``; use ``SemanticProject`` directly only when
    you need to inspect the ``LoadResult`` (status/errors/warnings) or re-use a
    loaded project.

    Usage::

        project = SemanticProject()  # env, nearest manifest, or cwd
        # or:
        project = SemanticProject(workspace_dir="/path/to/project")
        result = project.load()
        if project.is_ready():
            catalog = project.catalog()
    """

    def __init__(
        self,
        workspace_dir: str | Path | None = None,
        *,
        root: str | Path | None = None,
    ) -> None:
        if root is not None:
            self._semantic_root = Path(root).resolve()
            self._workspace_dir = self._semantic_root.parent.parent
        else:
            if workspace_dir is None:
                workspace_dir = resolve_project_root()
            self._workspace_dir = Path(workspace_dir).resolve()
            self._semantic_root = self._workspace_dir / SEMANTIC_DIR
        self._status: str = "unloaded"  # unloaded | ready | errored
        self._errors: tuple[SemanticError, ...] = ()
        self._warnings: tuple[StructuredWarning, ...] = ()
        self._registry: Registry | None = None
        self._expression_sidecar: CompiledExpressionSidecar | None = None
        self._compiled_state: CompiledSemanticState | None = None
        self._filtered_domains: tuple[str, ...] = ()
        self._runtime_metadata: dict[str, EntityRuntimeMetadata] = {}
        self._connection_config = DatasourceConnectionConfig(
            project_root=self._workspace_dir,
            resolver=current_resolver(),
        )
        self._datasource_irs: tuple[DatasourceIR, ...] = ()
        self._version: str | None = None
        self._version_seq: int | None = None
        self._version_empty = False

    @property
    def semantic_root(self) -> Path:
        """Return the semantic root path (models/semantic/)."""
        return self._semantic_root

    @property
    def state_root(self) -> Path:
        """Return the runtime state root path (.marivo/)."""
        return self._workspace_dir / ".marivo"

    @property
    def workspace_dir(self) -> Path:
        """Return the workspace directory path."""
        return self._workspace_dir

    def load(self, domains: str | Sequence[str] | None = None) -> LoadResult:
        """Load the project from disk.

        When *domains* is specified, only those domain directories are loaded.
        Pass a single domain name as a string or a list of names.
        Filtered Relationship references may warn; unresolved required Metric
        dependencies fail loading.
        """
        if isinstance(domains, str):
            domains = [domains]
        if self._status != "unloaded":
            self._status = "unloaded"
            self._errors = ()
            self._warnings = ()
            self._registry = None
            self._expression_sidecar = None
            self._compiled_state = None
            self._runtime_metadata = {}
            self._datasource_irs = ()
            self._version = None
            self._version_seq = None
            self._version_empty = False
        if self._semantic_root.exists() and not self._semantic_root.is_dir():
            _raise(
                ErrorKind.INVALID_PROJECT,
                f"{self._semantic_root} exists but is not a directory.",
                cls=SemanticLoadError,
                refs=(str(self._semantic_root),),
            )
        if domains is not None and len(domains) > 0:
            self._filtered_domains = tuple(domains)
        else:
            self._filtered_domains = ()
        configured_roots: tuple[Path, ...] = ()
        config_errors: list[SemanticError] = []
        try:
            configured_roots = load_semantic_layer_paths(self._workspace_dir)
        except ValueError as exc:
            config_errors.append(
                SemanticLoadError(
                    kind=ErrorKind.INVALID_PROJECT,
                    message=str(exc),
                    refs=(str(self._workspace_dir / "marivo.toml"),),
                    hint="Fix the explicit marivo.toml configuration and rerun ms.load().",
                )
            )
        models_roots = (self._workspace_dir / AUTHORED_DIR, *configured_roots)
        if config_errors:
            result = LoadResult(status="errored", errors=tuple(config_errors))
        else:
            result = load_project(
                self._semantic_root,
                models=self._filtered_domains if self._filtered_domains else None,
                models_roots=models_roots,
                project_root=self._workspace_dir,
            )
        self._status = result.status
        self._errors = result.errors
        self._warnings = result.warnings
        self._registry = result.registry
        self._expression_sidecar = result.expression_sidecar
        self._compiled_state = result.compiled_state
        self._datasource_irs = result.datasource_irs
        if result.status == "ready" and result.compiled_state is not None:
            self._record_version(models_roots, result)
        return result

    def load_version(self, version: str) -> LoadResult:
        """Load one registered version from its restored sources, never the workspace."""
        try:
            record = resolve(self._workspace_dir, version)
            roots = checkout(self._workspace_dir, record)
        except VersionStoreError as error:
            _raise(
                ErrorKind.SEMANTIC_VERSION_CORRUPT
                if error.reason == "corrupt"
                else ErrorKind.SEMANTIC_VERSION_NOT_FOUND,
                f"Semantic version {version!r} cannot be loaded: {error.detail}",
                cls=SemanticLoadError,
                refs=(version,),
            )
        self._status = "unloaded"
        self._registry = None
        self._expression_sidecar = None
        self._compiled_state = None
        self._runtime_metadata = {}
        self._datasource_irs = ()
        self._version = None
        self._version_seq = None
        self._filtered_domains = record.manifest.domains
        result = load_project(
            self._semantic_root,
            models=record.manifest.domains or None,
            models_roots=roots,
            project_root=self._workspace_dir,
        )
        errors = result.errors
        if result.status == "ready":
            snapshot = snapshot_sources(
                roots=roots,
                labels=record.manifest.roots,
                domains=record.manifest.domains,
                executed=result.executed_sources,
            )
            if snapshot.manifest.version_id != record.version_id:
                errors = (
                    SemanticLoadError(
                        kind=ErrorKind.SEMANTIC_VERSION_CORRUPT,
                        message=(
                            f"Restored sources of {record.version_id} loaded as "
                            f"{snapshot.manifest.version_id}; the version store is inconsistent."
                        ),
                        refs=(record.version_id,),
                    ),
                )
        if errors:
            if result.status == "errored":
                errors = (
                    *errors,
                    SemanticLoadError(
                        kind=ErrorKind.SEMANTIC_VERSION_NOT_FOUND,
                        message=(
                            f"Semantic version v{record.seq} ({record.version_id}) was first "
                            f"registered with Marivo {record.marivo_version} and does not load "
                            "with this installation."
                        ),
                        refs=(record.version_id,),
                        hint="Load the current workspace with ms.load() and start a new Session.",
                    ),
                )
            result = LoadResult(status="errored", errors=tuple(errors), warnings=result.warnings)
        self._status = result.status
        self._errors = result.errors
        self._warnings = result.warnings
        self._registry = result.registry
        self._expression_sidecar = result.expression_sidecar
        self._compiled_state = result.compiled_state
        self._datasource_irs = result.datasource_irs
        if result.status == "ready":
            self._version = record.version_id
            self._version_seq = record.seq
        return result

    def _record_version(self, models_roots: Sequence[Path], result: LoadResult) -> None:
        """Identify the executed sources and register them; a store failure only warns."""
        assert result.compiled_state is not None
        snapshot = snapshot_sources(
            roots=models_roots,
            labels=tuple(root_label(root, self._workspace_dir) for root in models_roots),
            domains=self._filtered_domains,
            executed=result.executed_sources,
        )
        self._version = snapshot.manifest.version_id
        self._version_empty = not snapshot.manifest.files
        try:
            self._version_seq = register(
                self._workspace_dir,
                snapshot,
                object_count=len(result.compiled_state.definitions),
            )
        except (OSError, sqlite3.Error) as error:
            warning = StructuredWarning(
                kind="semantic_version_unregistered",
                message=(
                    f"Semantic version {self._version} was not registered: "
                    f"{type(error).__name__}: {error}. The Catalog is usable; a Session "
                    "pins its version only after registration succeeds."
                ),
                refs=(str(self.state_root / "semantic" / "versions"),),
                location=None,
            )
            self._warnings = (*self._warnings, warning)
            warnings.warn(str(warning), UserWarning, stacklevel=4)

    @property
    def version(self) -> str | None:
        """Semantic version ID of the last successful load."""
        return self._version

    @property
    def version_seq(self) -> int | None:
        """Local sequence number of that version, or None when unregistered."""
        return self._version_seq

    @property
    def version_empty(self) -> bool:
        """Whether the last load executed no authored files, so nothing is registered."""
        return self._version_empty

    def is_ready(self) -> bool:
        """Return True if the project is in the ready state."""
        return self._status == "ready"

    def errors(self) -> tuple[SemanticError, ...]:
        """Return errors from the last load attempt."""
        return self._errors

    def warnings(self) -> tuple[StructuredWarning, ...]:
        """Return warnings from the last load attempt."""
        return self._warnings

    def catalog(self) -> SemanticCatalog:
        """Return a browseable ``SemanticCatalog`` over this project.

        This is the explicit bridge from the reader-level ``project.load()``
        path (which returns a ``LoadResult``) to the agent-facing
        ``SemanticCatalog``.  It is the same object that ``ms.load()`` returns;
        prefer ``ms.load(workspace_dir=...)`` for one-shot loading.

        Raises ``SemanticLoadFailed`` unless loading produced a compiled scope.
        """

        return SemanticCatalog(self)

    def _connection_operation(self) -> AbstractContextManager[DatasourceConnectionService]:
        """Create an operation owner using this reader's captured resolver."""
        return self._connection_config.operation()

    def readiness(
        self,
        *,
        refs: Iterable[LookupSymbol | str] | None = None,
    ) -> ReadinessReport:
        """Return a query-free semantic readiness report.

        Performs in-memory checks of the selected semantic closure:
        load errors, unknown physical refs, cross-datasource dependencies,
        physical declaration integrity, and scoped load warnings. Use
        ``refs`` to scope which semantic objects to check; by default all loaded
        objects are checked.

        Ordinary discovery evidence and preview history never affect this
        report; readiness never executes datasource calls itself.

        Args:
            refs: Native lookup selectors. String paths are retained for reader diagnostics.
        """
        normalized: list[Ref[SemanticKindTag] | str] | None = None
        if refs is not None:
            normalized = []
            for value in refs:
                reference = native_symbol_ref(value)
                if reference is not None:
                    normalized.append(reference)
                elif isinstance(value, str):
                    normalized.append(value)
                else:
                    raise TypeError(
                        "readiness refs require native lookup symbols or diagnostic paths."
                    )
        return self._readiness(refs=normalized)

    def _readiness(
        self, *, refs: Iterable[Ref[SemanticKindTag] | str] | None = None
    ) -> ReadinessReport:

        return build_readiness_report(self, refs=refs)
