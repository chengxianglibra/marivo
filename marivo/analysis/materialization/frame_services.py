"""Shared local Store authority without production Session or source bindings."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from marivo._definition.types import Owner
from marivo.analysis.core.frame_data import StoredFrameBacking
from marivo.analysis.materialization import terminal_publication, terminal_store
from marivo.analysis.materialization.contracts import SessionRecord, parse_timestamp
from marivo.analysis.materialization.graph_reading import FrameReader, open_manifest
from marivo.analysis.materialization.run_records import load_run
from marivo.analysis.materialization.store import SessionStore
from marivo.analysis.model.errors import reject
from marivo.analysis.model.receipts import invalid

if TYPE_CHECKING:
    from pathlib import Path

    from marivo.analysis.core.frame_data import (
        CompletedFrameData,
        CompletedFrameResult,
        PreparedFrameAttribution,
    )
    from marivo.analysis.core.frame_method_facts import FrameMethodFacts
    from marivo.analysis.materialization.graph_reading import FramePreview
    from marivo.analysis.model.artifact_data import (
        ArtifactManifest,
        ParquetHandle,
        SavedAttributionKey,
    )


@dataclass(frozen=True, slots=True)
class LocalFrameServices:
    """Exact local ownership shared by a Session and its independent data roots.

    Source configuration and hooks belong to the source-capable runtime. This
    authority retains neither that runtime nor any result it reads or publishes.
    """

    store: SessionStore
    session_ref: str

    def __post_init__(self) -> None:
        self.record()

    @property
    def owner(self) -> Owner:
        return Owner(self.session_ref, self.store.store_id)

    @property
    def project_root(self) -> Path:
        return self.store.project_root

    @property
    def report_timezone_name(self) -> str:
        return self.record().report_timezone_name

    def record(self) -> SessionRecord:
        record = self.store.session(self.session_ref)
        if record is None:
            raise invalid("Session is absent from its owning Store")
        return record

    def _manifest(self, backing: StoredFrameBacking) -> ArtifactManifest:
        """Validate the exact captured commit without opening result payloads."""
        manifest = open_manifest(self.store, self.session_ref, backing.artifact_id)
        selected = StoredFrameBacking.from_manifest(manifest)
        if selected != backing:
            raise invalid("selected Frame commit metadata changed")
        return manifest

    def committed_at(self, backing: StoredFrameBacking) -> datetime:
        """Read the validated commit time without result payload reads."""
        manifest = self._manifest(backing)
        with self.store.read_transaction() as conn:
            producer = load_run(conn, manifest.run_id)
        assert producer is not None and producer.terminal_at is not None
        return parse_timestamp(producer.terminal_at)

    def open_frame(self, artifact_id: str) -> StoredFrameBacking:
        """Validate one same-Session committed descriptor, without payload reads."""
        value = open_manifest(self.store, self.session_ref, artifact_id)
        return StoredFrameBacking.from_manifest(value)

    def open_requested_frame(self, request_digest: str) -> StoredFrameBacking | None:
        value = terminal_store.requested_manifest(self.store, self.session_ref, request_digest)
        return None if value is None else StoredFrameBacking.from_manifest(value)

    def read_attribution_keys(self, key: SavedAttributionKey) -> CompletedFrameData:
        """Read an owned, detached Population key checkpoint by its receipt."""
        return FrameReader(self.store, self.session_ref).attribution_keys(key)

    def read_attribution_recipes(self, handle: ParquetHandle) -> tuple[str, ...]:
        return FrameReader(self.store, self.session_ref).attribution_recipes(handle)

    def read_method_facts(self, backing: StoredFrameBacking) -> tuple[FrameMethodFacts, ...]:
        """Consume checked owned method payloads without reading current rows."""
        return FrameReader(self.store, self.session_ref).method_facts(backing)

    def read_data(self, backing: StoredFrameBacking) -> CompletedFrameData:
        """Consume current rows and coordinates without historical method payloads."""
        return FrameReader(self.store, self.session_ref).data(backing)

    def read_complete(self, backing: StoredFrameBacking) -> CompletedFrameResult:
        """Load and fully validate independent saved data, preserving result facts."""
        return FrameReader(self.store, self.session_ref).complete(backing)

    def preview(self, backing: StoredFrameBacking, n: int) -> FramePreview:
        """Decode an ordered prefix and only its necessary coordinate records."""
        return FrameReader(self.store, self.session_ref).preview(backing, n)

    def publish(
        self,
        result: CompletedFrameResult,
        *,
        description: str | None = None,
        attribution: PreparedFrameAttribution | None = None,
        request_digest: str | None = None,
    ) -> StoredFrameBacking:
        """Publish an already completed result through the original local Store."""
        if type(self) is not LocalFrameServices:
            reject(
                "local Frame services and one completed result",
                type(result).__name__,
                "Compute through the owning Frame before publishing.",
                "frame.persist",
            )
        return terminal_publication.publish_completed(
            self.store,
            self.session_ref,
            result,
            description=description,
            attribution=attribution,
            request_digest=request_digest,
        )
