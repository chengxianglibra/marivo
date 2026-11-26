"""Terminal output transactions within the existing SessionStore authority."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

from marivo.analysis.materialization.contracts import (
    ResourceRecord,
)
from marivo.analysis.materialization.ownership import owns_resource, validate_receipt_owner
from marivo.analysis.materialization.run_records import load_run
from marivo.analysis.materialization.sqlite_values import _now, _one, _rows, _text
from marivo.analysis.materialization.store import SessionStore
from marivo.analysis.materialization.terminal_protocol import InvocationInput, decode, encode
from marivo.analysis.model.artifact_data import ArtifactManifest
from marivo.analysis.model.data_schema import DataSchema
from marivo.analysis.model.execution_errors import terminal_output_integrity_error as invalid
from marivo.analysis.model.frame_metadata import (
    EvaluationRecord,
    FrameResultMetadata,
    StoredFrameMetadata,
)
from marivo.analysis.model.lineage import validate


def admit(store: SessionStore, session: str, ref: str, result_id: str) -> None:
    with store.write_transaction() as conn:
        if (
            _one(
                conn,
                "SELECT a.run_ref FROM analysis_action_runs a LEFT JOIN analysis_action_run_terminals t USING(run_ref) WHERE a.session_ref=? AND t.run_ref IS NULL",
                (session,),
            )
            is not None
        ):
            raise invalid("Session already has an incomplete Run")
        conn.execute(
            "INSERT INTO analysis_action_runs VALUES(?,?,?,?,?)",
            (ref, session, ref, _now(), encode(InvocationInput(result_id))),
        )
        conn.execute("UPDATE sessions SET updated_at=? WHERE session_ref=?", (_now(), session))


def manifest(store: SessionStore, conn: sqlite3.Connection, ref: str) -> ArtifactManifest | None:
    row = _one(conn, "SELECT * FROM dataset_artifacts WHERE artifact_ref=?", (ref,))
    if row is None:
        return None
    value = decode(_text(row, "descriptor_payload"), ArtifactManifest)
    producer = load_run(conn, value.run_id)
    if (
        value.store_id != store.store_id
        or value.artifact_id != ref
        or value.session_id != _text(row, "session_ref")
        or producer is None
        or producer.lifecycle != "succeeded"
        or producer.session_ref != value.session_id
        or producer.output_artifact_ref != ref
        or producer.dataset_input.result_id != value.result_id
        or producer.invocation_id != _text(row, "invocation_id")
        or producer.terminal_at != _text(row, "committed_at")
    ):
        raise invalid("terminal Artifact and succeeded producer differ")
    producers = _rows(
        conn,
        "SELECT run_ref FROM analysis_action_run_terminals WHERE output_artifact_ref=?",
        (ref,),
    )
    if len(producers) != 1 or _text(producers[0], "run_ref") != value.run_id:
        raise invalid("terminal Artifact has a different or duplicate producer")
    prefix = store.layout.relative_path(store.layout.artifact_dir(value.session_id, ref))
    handles = (
        value.data.rows,
        *(item.rows for item in value.data.attachments),
        *(item.payload.rows for item in value.method_facts),
    )
    if value.attribution is not None:
        if value.attribution.recipes is not None:
            handles += (value.attribution.recipes,)
        handles += tuple(
            handle
            for key in value.attribution.keys
            for handle in (key.data.rows, *(part.rows for part in key.data.attachments))
        )
    locators = tuple(handle.receipt.project_relative_path for handle in handles)
    if len(set(locators)) != len(locators):
        raise invalid("terminal tables must have distinct receipt locations")
    resources = store.resources_in_transaction(conn, value.session_id)
    for handle in handles:
        validate_receipt_owner(handle.receipt, prefix)
        if len(handle.payload_digest) != 64 or any(
            c not in "0123456789abcdef" for c in handle.payload_digest
        ):
            raise invalid("terminal receipt requires its immutable payload digest")
        if any(owns_resource(handle.receipt, resource) for resource in resources):
            raise invalid("committed terminal output retains a cleanup obligation")
    return value


def requested_manifest(
    store: SessionStore, session: str, request_digest: str | None
) -> ArtifactManifest | None:
    """Resolve a committed key through the existing unique Session invocation index."""
    if request_digest is None:
        return None
    invocation = "request_" + request_digest
    try:
        with store.read_transaction() as conn:
            row = _one(
                conn,
                "SELECT artifact_ref FROM dataset_artifacts WHERE session_ref=? AND invocation_id=?",
                (session, invocation),
            )
            if row is None:
                if (
                    _one(
                        conn,
                        "SELECT 1 FROM analysis_action_runs WHERE session_ref=? AND invocation_id=? LIMIT 1",
                        (session, invocation),
                    )
                    is not None
                ):
                    raise invalid("request key has a producer without its committed Artifact")
                return None
            value = manifest(store, conn, _text(row, "artifact_ref"))
            if value is None or value.session_id != session:
                raise invalid("request key and committed Session Artifact differ")
            return value
    except (sqlite3.Error, OSError):
        raise invalid("committed request metadata is unavailable") from None


def describe(value: FrameResultMetadata) -> StoredFrameMetadata:
    if value.lineage is None:
        raise invalid("missing saved column lineage")
    evaluation = value.evaluation
    return StoredFrameMetadata(
        value.result_id,
        evaluation.completed_at,
        evaluation.inputs,
        evaluation.operations,
        value.source_reads,
        value.lineage,
    )


def validate_result_metadata(schema: DataSchema, metadata: FrameResultMetadata) -> None:

    if metadata.lineage is None:
        raise invalid("missing saved column lineage")
    validate(metadata.lineage, schema)


def publish(
    store: SessionStore,
    value: ArtifactManifest,
    metadata: FrameResultMetadata,
    resources: tuple[ResourceRecord, ...],
    event: Callable[[str], None],
    *,
    request_digest: str | None = None,
) -> ArtifactManifest:
    if describe(metadata) != value.metadata:
        raise invalid("publication metadata differs from its captured descriptor")
    payload = encode(value)
    decode(payload, ArtifactManifest)
    validate_result_metadata(value.data.schema, metadata)
    with store.write_transaction() as conn:
        producer = load_run(conn, value.run_id)
        if (
            producer is None
            or producer.lifecycle != "incomplete"
            or producer.session_ref != value.session_id
            or producer.dataset_input.result_id != value.result_id
            or value.store_id != store.store_id
        ):
            raise invalid("terminal publication differs from its incomplete Run")
        invocation_id = producer.invocation_id
        if request_digest is not None:
            # Incomplete/failed attempts keep their own Run identities. Only
            # the successful transaction binds the caller's key to an Artifact.
            invocation_id = "request_" + request_digest
            conn.execute(
                "UPDATE analysis_action_runs SET invocation_id=? WHERE run_ref=?",
                (invocation_id, value.run_id),
            )
        now = _now()
        conn.execute(
            "INSERT INTO dataset_artifacts VALUES(?,?,?,?,?)",
            (value.artifact_id, value.session_id, invocation_id, payload, now),
        )
        event("insert_artifact")
        conn.execute(
            "INSERT INTO analysis_action_run_terminals VALUES(?,?,?,?,?,?)",
            (value.run_id, value.session_id, "succeeded", now, value.artifact_id, None),
        )
        conn.execute(
            "UPDATE sessions SET updated_at=? WHERE session_ref=?", (now, value.session_id)
        )
        event("insert_terminal")
        store.delete_resources_in_transaction(conn, value.run_id, resources)
        if (
            _one(conn, "SELECT 1 FROM action_resource_journal WHERE run_ref=?", (value.run_id,))
            is not None
        ):
            raise invalid("successful terminal Run retains resource obligations")
        result = manifest(store, conn, value.artifact_id)
        if result != value:
            raise invalid("committed terminal manifest differs from publication")
        event("before_commit")
    event("after_commit")
    return value


def complete_metadata(value: ArtifactManifest) -> FrameResultMetadata:
    """Restore complete captured metadata solely from the authoritative manifest."""
    metadata = value.metadata
    return FrameResultMetadata(
        metadata.result_id,
        EvaluationRecord(metadata.evaluated_at, metadata.inputs, metadata.operations),
        metadata.source_reads,
        metadata.lineage,
    )
