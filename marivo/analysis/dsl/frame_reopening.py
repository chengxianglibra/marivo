"""Assemble the DSL handle for one exact committed result."""

from __future__ import annotations

from typing import TYPE_CHECKING

from marivo.analysis.dsl.frame import AnalysisFrame
from marivo.analysis.dsl.frame_attribution_storage import load_attribution
from marivo.analysis.dsl.frame_factory import frame_from_storage
from marivo.analysis.materialization.frame_services import LocalFrameServices

if TYPE_CHECKING:
    from marivo.datasource.runtime_spi import DatasourceConnectionConfig


def reopen_frame(
    local: LocalFrameServices,
    artifact_id: str,
    *,
    connection: DatasourceConnectionConfig | None = None,
) -> AnalysisFrame:
    """Bind a committed root without activating its producing Session."""
    backing = local.open_frame(artifact_id)
    return frame_from_storage(
        local,
        backing.data,
        artifact_id=backing.artifact_id,
        metadata=backing.metadata,
        method_facts=backing.method_facts,
        description=backing.description,
        attribution=backing.attribution,
        derivation=load_attribution(backing.attribution, connection)
        if connection is not None
        else None,
    )
