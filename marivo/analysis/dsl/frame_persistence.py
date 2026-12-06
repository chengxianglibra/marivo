"""Bind an explicit persistence request to its exact completed Frame."""

from __future__ import annotations

from collections.abc import Callable

from marivo.analysis.core.frame_data import FrameDerivation, MemoryFrameBacking, StoredFrameBacking
from marivo.analysis.dsl._frame_lifecycle import FrameT, bind_frame_owner, stored_input_id
from marivo.analysis.dsl.frame_attribution_storage import load_attribution, prepare_attribution
from marivo.analysis.materialization.frame_services import LocalFrameServices
from marivo.analysis.model.errors import reject
from marivo.analysis.model.frame_contracts import frame_backing, frame_derivation_of
from marivo.analysis.model.result_reference import request_key_digest
from marivo.datasource.runtime_spi import DatasourceConnectionConfig
from marivo.datasource.spi import current_resolver


def _check_description(description: str | None) -> None:
    if description is not None and type(description) is not str:
        reject(
            "a description string or None",
            type(description).__name__,
            "Pass a purpose string or omit description.",
            "frame.persist.description",
            canonical_id="analysis_frame.persist",
        )


def _validate_stored(
    local: LocalFrameServices, backing: StoredFrameBacking, description: str | None
) -> None:
    selected = local.open_frame(backing.artifact_id)
    if selected != backing:
        reject(
            "the exact original committed descriptor",
            backing.artifact_id,
            "Preserve the selected Artifact metadata.",
            "frame.persist",
            canonical_id="analysis_frame.persist",
        )
    if description is not None and description != selected.description:
        reject(
            "the immutable saved description or None",
            repr(description),
            "Omit description to retain the commit. To change the description, derive a new Frame "
            "and persist(description=...) to publish a new commit.",
            "frame.persist.description",
            canonical_id="analysis_frame.persist",
        )


def _bind_published(
    frame: FrameT,
    local: LocalFrameServices,
    backing: StoredFrameBacking,
    derivation: FrameDerivation | None,
    *,
    reuse_commit: bool,
) -> FrameT:
    if backing == frame_backing(frame):
        return frame
    if reuse_commit and backing.attribution is not None:
        connection = (
            derivation.outputs[0].target.current.source.connection
            if derivation is not None and derivation.outputs
            else DatasourceConnectionConfig(local.project_root, current_resolver())
        )
        derivation = load_attribution(backing.attribution, connection)
    elif reuse_commit:
        derivation = None
    return bind_frame_owner(
        type(frame),
        local,
        backing.data.schema,
        backing,
        stored_input_id(local, backing.artifact_id),
        derivation,
    )


def persist_frame(
    frame: FrameT,
    local: LocalFrameServices,
    compute: Callable[[], FrameT],
    *,
    description: str | None,
    request_key: str | None,
) -> FrameT:
    _check_description(description)
    request_digest = None
    backing = frame_backing(frame)
    if request_key is None:
        if isinstance(backing, StoredFrameBacking):
            _validate_stored(local, backing, description)
            return frame
    else:
        request_digest = request_key_digest(request_key, target="analysis_frame.persist")
        existing = local.open_requested_frame(request_digest)
        if existing is not None:
            return _bind_published(
                frame, local, existing, frame_derivation_of(frame), reuse_commit=True
            )
    completed = compute()
    memory = frame_backing(completed)
    assert isinstance(memory, MemoryFrameBacking)
    derivation = frame_derivation_of(completed)
    saved = local.publish(
        memory.result,
        description=description,
        attribution=prepare_attribution(local, derivation),
        request_digest=request_digest,
    )
    return _bind_published(
        frame,
        local,
        saved,
        derivation,
        reuse_commit=saved.metadata.result_id != memory.metadata.result_id,
    )
