"""Publish one already completed Frame under the original Store transaction."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import replace
from hashlib import sha256
from json import dumps
from pathlib import Path
from uuid import uuid4

import pandas as pd

from marivo.analysis.core.attachments import OutputAttachment
from marivo.analysis.core.frame_data import (
    CompletedFrameData,
    CompletedFrameResult,
    PreparedFrameAttribution,
    StoredFrameBacking,
)
from marivo.analysis.core.frame_method_facts import FrameMethodFacts
from marivo.analysis.errors import AnalysisError, AnalysisRepair
from marivo.analysis.materialization import terminal_store
from marivo.analysis.materialization.contracts import RunFailure, RunFailurePhase
from marivo.analysis.materialization.frame_method_facts import method_payload, saved_method_facts
from marivo.analysis.materialization.resources import discharge_resources, reserve_output
from marivo.analysis.materialization.run_records import load_run
from marivo.analysis.materialization.sqlite_values import _one, _rows, _text
from marivo.analysis.materialization.storage import _fsync_directory
from marivo.analysis.materialization.store import SessionStore, _new_run_ref
from marivo.analysis.materialization.terminal_storage import write_output
from marivo.analysis.materialization.writer_guard import session_writer_guard
from marivo.analysis.methods.frame_method_facts import validate_method_facts
from marivo.analysis.model.artifact_data import (
    ATTRIBUTION_RECIPE_SCHEMA,
    ArtifactData,
    ArtifactManifest,
    SavedAttachment,
    SavedAttributionKey,
    SavedFrameAttribution,
    SavedFrameMethodFacts,
)
from marivo.analysis.model.errors import reject
from marivo.analysis.model.execution_errors import MaterializationError, RecoveryPendingError
from marivo.analysis.model.execution_errors import terminal_output_integrity_error as invalid
from marivo.introspection.live.model import LiveHelpTarget


def _event(name: str) -> None:
    """Private observation/fault seam; never retained by a completed Frame."""


def _failure(phase: RunFailurePhase) -> RunFailure:
    return RunFailure(
        phase=phase,
        kind="process_lost" if phase == "process_lost" else "execution_failed",
        safe_message="Completed result publication failed.",
        safe_location=f"analysis.frame.persist.{phase}",
        expected="complete checked output and one atomic publication",
        received="execution or publication did not complete",
        repair=AnalysisRepair(
            kind="inspect",
            action="Resume the owning Session to resolve publication resources before explicitly resubmitting.",
            help_target=LiveHelpTarget(surface="analysis", canonical_id="session.resume"),
        ),
    )


def reconcile(store: SessionStore, session: str, event: Callable[[str], None]) -> None:
    """Resolve original transaction outcomes before deleting exactly owned paths."""
    event("reconciliation")
    if store.session(session) is None:
        raise invalid("reconciliation Session is absent")
    with store.read_transaction() as conn:
        refs = _rows(
            conn,
            "SELECT a.run_ref FROM analysis_action_runs a LEFT JOIN analysis_action_run_terminals t USING(run_ref) WHERE a.session_ref=? AND (t.run_ref IS NULL OR EXISTS (SELECT 1 FROM action_resource_journal j WHERE j.run_ref=a.run_ref)) ORDER BY a.admitted_at,a.run_ref",
            (session,),
        )
        runs = tuple(load_run(conn, _text(row, "run_ref")) for row in refs)
        if (
            any(run is None for run in runs)
            or sum(run is not None and run.lifecycle == "incomplete" for run in runs) > 1
        ):
            raise invalid("inconsistent incomplete terminal Runs")
        for run in runs:
            assert run is not None
            if run.lifecycle == "succeeded":
                if run.output_artifact_ref is None:
                    raise invalid("succeeded Run lacks committed terminal output")
                saved = terminal_store.manifest(store, conn, run.output_artifact_ref)
                if saved is None:
                    raise invalid("succeeded Run lacks committed terminal output")
                terminal_store.complete_metadata(saved)
            elif (
                _one(
                    conn,
                    "SELECT 1 FROM dataset_artifacts WHERE session_ref=? AND invocation_id=?",
                    (session, run.invocation_id),
                )
                is not None
            ):
                raise invalid("non-success Run has conflicting publication metadata")
    for run in runs:
        assert run is not None
        owned = tuple(
            resource for resource in store.resources(session) if resource.run_ref == run.run_ref
        )
        if run.lifecycle == "succeeded":
            if owned:
                raise invalid("succeeded terminal Run retains cleanup obligations")
            continue
        resolved = discharge_resources(store, owned)
        if run.lifecycle == "incomplete":
            store.fail(run.run_ref, _failure("process_lost"), resolved_resources=resolved)
        else:
            for resource in resolved:
                store.discharge(resource)


def _write_supplemental_outputs(
    root: Path,
    staging: Path,
    final: Path,
    data: CompletedFrameData,
    method_facts: tuple[FrameMethodFacts, ...],
    method_tables: tuple[OutputAttachment, ...],
) -> tuple[tuple[SavedAttachment, ...], tuple[SavedFrameMethodFacts, ...]]:
    attachments: list[SavedAttachment] = []
    for index, attachment in enumerate(data.copy_attachments()):
        locator = f"attachment-{index}"
        handle = write_output(
            root,
            staging / locator,
            final / locator,
            attachment.schema,
            attachment.rows,
        )
        attachments.append(SavedAttachment(attachment.name, attachment.schema, handle))
        _event("terminal_attachment_written")
    saved_methods: list[SavedFrameMethodFacts] = []
    for index, (facts, attachment) in enumerate(zip(method_facts, method_tables, strict=True)):
        locator = f"method-{index}"
        handle = write_output(
            root,
            staging / locator,
            final / locator,
            attachment.schema,
            attachment.rows,
        )
        method_attachment = SavedAttachment(attachment.name, attachment.schema, handle)
        saved_methods.append(saved_method_facts(facts, method_attachment))
        _event("terminal_method_written")
    return tuple(attachments), tuple(saved_methods)


def _copy_publication_output(result: CompletedFrameResult) -> CompletedFrameData:
    if type(result) is not CompletedFrameResult:
        reject(
            "local Frame services and one completed result",
            type(result).__name__,
            "Compute through the owning Frame before publishing.",
            "frame.persist",
        )
    # Validate/copy before admission. Publication owns this snapshot even if an
    # invalid caller has retained a private pandas buffer.
    return CompletedFrameData(
        result.data.schema, result.data.copy_rows(), result.data.copy_attachments()
    )


def _write_attribution(
    root: Path, staging: Path, final: Path, prepared: PreparedFrameAttribution | None
) -> SavedFrameAttribution | None:
    if prepared is None:
        return None
    sources = tuple(source for source, _ in prepared.sources)
    recipes = None
    if sources:
        recipes = write_output(
            root,
            staging / "attribution-recipes",
            final / "attribution-recipes",
            ATTRIBUTION_RECIPE_SCHEMA,
            pd.DataFrame(
                {
                    "source": range(len(sources)),
                    "recipe": [payload for _, payload in prepared.sources],
                }
            ),
        )
    keys = []
    for index, (input_id, data) in enumerate(prepared.keys):
        locator = f"attribution-keys-{index}"
        left, right = staging / locator, final / locator
        rows = write_output(
            root, left / "primary", right / "primary", data.schema, data.copy_rows()
        )
        attachments, _ = _write_supplemental_outputs(root, left, right, data, (), ())
        _fsync_directory(left)
        keys.append(SavedAttributionKey(input_id, ArtifactData(data.schema, rows, attachments)))
    return SavedFrameAttribution(
        prepared.semantic_version,
        sources,
        prepared.outputs,
        prepared.rejections,
        recipes,
        tuple(keys),
    )


def _recover_commit(
    store: SessionStore, value: ArtifactManifest, request_digest: str | None
) -> StoredFrameBacking | None:
    session = value.session_id
    invocation = value.run_id if request_digest is None else "request_" + request_digest
    try:
        with store.read_transaction() as conn:
            original = load_run(conn, value.run_id)
            if original is None:
                raise invalid("original publication Run is unavailable")
            if original.lifecycle == "succeeded":
                saved = terminal_store.manifest(store, conn, original.output_artifact_ref or "")
                if saved is None or saved != value or original.invocation_id != invocation:
                    raise invalid("original publication read-back differs")
                return StoredFrameBacking.from_manifest(saved)
            if (
                _one(
                    conn,
                    "SELECT 1 FROM dataset_artifacts WHERE artifact_ref=? OR (session_ref=? AND invocation_id=?)",
                    (value.artifact_id, session, invocation),
                )
                is not None
            ):
                raise invalid("original Run has conflicting publication metadata")
    except Exception as error:
        repair = (
            f"Call mv.session.resume({session!r}), then persisted_frames() to inspect committed outputs before explicitly resubmitting; resubmission may create duplicates or read changed source data."
            if request_digest is None
            else f"Call mv.session.find_frame_reference({session!r}, request_key) with the original key before rebuilding inputs or resubmitting."
        )
        raise RecoveryPendingError(
            expected="a confirmed original terminal publication outcome",
            received="commit acknowledgement or read-back is unavailable",
            repair=f"Publication may already have succeeded. {repair}",
            stage="terminal_commit_unknown",
            help_target="session.resume"
            if request_digest is None
            else "session.find_frame_reference",
        ) from error
    return None


def publish_completed(
    store: SessionStore,
    session: str,
    result: CompletedFrameResult,
    *,
    description: str | None = None,
    attribution: PreparedFrameAttribution | None = None,
    request_digest: str | None = None,
) -> StoredFrameBacking:
    """Publish independent checked output; no evaluation or source access is possible."""
    data = _copy_publication_output(result)
    terminal_store.validate_result_metadata(data.schema, result.metadata)
    for facts in result.method_facts:
        validate_method_facts(facts)
    method_tables = tuple(method_payload(facts) for facts in result.method_facts)
    run_ref: str | None = None
    value: ArtifactManifest | None = None
    committing = False
    phase: RunFailurePhase = "storage_staging"
    with session_writer_guard(
        store.layout.lock_path(session), session_ref=session, wait=request_digest is not None
    ):
        saved = terminal_store.requested_manifest(store, session, request_digest)
        if saved is not None:
            return StoredFrameBacking.from_manifest(saved)
        reconcile(store, session, _event)
        try:
            run_ref = _new_run_ref()
            terminal_store.admit(store, session, run_ref, result.metadata.result_id)
            _event("publication_admitted")
            nonce = uuid4().hex
            artifact = "artifact_" + nonce
            staging, final, resources = reserve_output(
                store, run_ref=run_ref, session_ref=session, artifact_ref=artifact, nonce=nonce
            )
            primary = write_output(
                store.project_root,
                staging / "primary",
                final / "primary",
                data.schema,
                data.copy_rows(),
            )
            _event("terminal_primary_written")
            attachments, saved_methods = _write_supplemental_outputs(
                store.project_root, staging, final, data, result.method_facts, method_tables
            )
            assert result.metadata.lineage is not None
            identity = dumps((store.store_id, session, artifact), separators=(",", ":"))
            stored_lineage = replace(
                result.metadata.lineage, input_id="stored_" + sha256(identity.encode()).hexdigest()
            )
            metadata = replace(result.metadata, lineage=stored_lineage)
            value = ArtifactManifest(
                store.store_id,
                artifact,
                session,
                run_ref,
                ArtifactData(data.schema, primary, attachments),
                terminal_store.describe(metadata),
                saved_methods,
                description=description,
                attribution=_write_attribution(store.project_root, staging, final, attribution),
            )
            _fsync_directory(staging)
            final.parent.mkdir(parents=True, exist_ok=True)
            phase = "storage_finalization"
            os.rename(staging, final)
            _fsync_directory(final.parent)
            _fsync_directory(final.parent.parent)
            _event("terminal_files_published")
            phase = "publication"
            committing = True
            terminal_store.publish(
                store, value, metadata, resources, _event, request_digest=request_digest
            )
            return StoredFrameBacking.from_manifest(value)
        except BaseException as failure:
            if committing:
                assert value is not None
                recovered = _recover_commit(store, value, request_digest)
                if recovered is not None:
                    return recovered
            if run_ref is not None:
                try:
                    with store.read_transaction() as conn:
                        original = load_run(conn, run_ref)
                    if original is not None and original.lifecycle == "incomplete":
                        owned = tuple(
                            resource
                            for resource in store.resources(session)
                            if resource.run_ref == run_ref
                        )
                        resolved = discharge_resources(store, owned)
                        store.fail(run_ref, _failure(phase), resolved_resources=resolved)
                except BaseException as cleanup_error:
                    raise failure from cleanup_error
            if isinstance(failure, AnalysisError):
                raise
            if not isinstance(failure, Exception):
                raise
            raise MaterializationError(
                expected="one atomic publication of the existing completed result",
                received=f"Publication failed during {phase}: {type(failure).__name__}",
                repair=f"Call mv.session.resume({session!r}) before explicitly resubmitting. Reuse the complete memory Frame when available; rebuilding may read changed sources.",
                stage=phase,
                help_target="session.resume",
            ) from failure
