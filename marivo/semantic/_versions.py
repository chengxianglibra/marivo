"""Public listing of registered project semantic versions."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from typing_extensions import override

from marivo._kernel.project import resolve_project_root
from marivo._kernel.render import Card, RenderableResult
from marivo.semantic.version_store import VersionRecord, list_versions
from marivo.telemetry import traced

_DISPLAY_ROWS = 20


@dataclass(frozen=True, repr=False)
class SemanticVersion(RenderableResult):
    """One registered semantic version.

    Acquired from ``ms.versions()``; direct construction is unsupported.

    Example:
        ``catalog = ms.load(version=ms.versions().items[0].label)``.

    Constraints:
        ``label`` (``v<seq>``) is local to this project's store; ``id`` is the
        portable identity. ``parent`` is the previous version of the same scope.
    """

    id: str
    seq: int
    parent: str | None
    roots: tuple[str, ...]
    domains: tuple[str, ...]
    first_seen_at: str
    marivo_version: str
    file_count: int
    object_count: int

    @property
    def label(self) -> str:
        """Local sequence label accepted by ``ms.load(version=...)``."""
        return f"v{self.seq}"

    @override
    def _repr_identity(self) -> str:
        return f"SemanticVersion {self.label} {self.id}"

    @override
    def _card(self) -> Card:
        return (
            Card(identity=self._repr_identity(), available=(".label", ".id", ".show()"))
            .field("parent", self.parent or "(none)")
            .field("roots", ", ".join(self.roots))
            .field("domains", ", ".join(self.domains) or "(all)")
            .field("first_seen_at", self.first_seen_at)
            .field("marivo_version", self.marivo_version)
            .field("files", str(self.file_count))
            .field("objects", str(self.object_count))
        )


def _item(record: VersionRecord) -> SemanticVersion:
    return SemanticVersion(
        id=record.version_id,
        seq=record.seq,
        parent=record.parent,
        roots=record.manifest.roots,
        domains=record.manifest.domains,
        first_seen_at=record.first_seen_at,
        marivo_version=record.marivo_version,
        file_count=record.file_count,
        object_count=record.object_count,
    )


@dataclass(frozen=True, repr=False)
class SemanticVersionList(RenderableResult):
    """Registered semantic versions of one project, newest first.

    Acquired from ``ms.versions()``; direct construction is unsupported.

    Example:
        ``latest = ms.versions().items[0]``.

    Constraints:
        ``items`` holds every registered version; display shows the newest 20 and
        the total.
    """

    items: tuple[SemanticVersion, ...]

    @override
    def _repr_identity(self) -> str:
        return f"SemanticVersionList versions={len(self.items)}"

    @override
    def _card(self) -> Card:
        card = Card(identity=self._repr_identity(), available=(".items", ".show()"))
        if not self.items:
            return card.field("versions", "(none registered; a strict ms.load() registers one)")
        return card.table(
            columns=("label", "id", "domains", "first_seen_at", "files", "objects"),
            rows=(
                (
                    item.label,
                    item.id,
                    ", ".join(item.domains) or "(all)",
                    item.first_seen_at,
                    str(item.file_count),
                    str(item.object_count),
                )
                for item in self.items[:_DISPLAY_ROWS]
            ),
            row_count=len(self.items),
            label="versions",
            show_omission_counts=True,
            recovery=".items contains every registered version",
        )


@traced(surface="semantic", operation="versions", stage="resolve")
def versions(*, workspace_dir: str | Path | None = None) -> SemanticVersionList:
    """List registered semantic versions of a project, newest first.

    Args:
        workspace_dir: Optional exact project root, resolved like ``ms.load()``.

    Returns:
        SemanticVersionList whose items can be passed to ``ms.load(version=...)`` by
        ``label`` or ``id``.

    Example:
        >>> import marivo.semantic as ms
        >>> ms.versions().show()

    Constraints:
        Reads the project version store only. A project without a store lists no
        versions, and listing never creates ``.marivo/``.
    """
    root = resolve_project_root() if workspace_dir is None else Path(workspace_dir).resolve()
    return SemanticVersionList(tuple(_item(record) for record in list_versions(root)))
