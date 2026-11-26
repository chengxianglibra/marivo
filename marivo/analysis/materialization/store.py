"""One generation-bound SQLite authority with atomic metadata transactions."""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from marivo._kernel.config import ANALYSIS_STORE_GENERATION
from marivo._kernel.timezones import normalize_timezone
from marivo.analysis.errors import AnalysisRepair, SessionAlreadyExistsError
from marivo.analysis.materialization.contracts import (
    ResourceRecord,
    RunFailure,
    SessionRecord,
    decode_failure,
    failure_payload,
    parse_timestamp,
)
from marivo.analysis.materialization.layout import MaterializationLayout
from marivo.analysis.materialization.run_records import TerminalRun, load_run
from marivo.analysis.materialization.sqlite_values import _now, _one, _optional, _rows, _text
from marivo.analysis.model.execution_errors import IntegrityError
from marivo.analysis.model.receipts import canonical_json, digest, invalid
from marivo.introspection.live.model import LiveHelpTarget

_SCHEMA = """
CREATE TABLE sessions (
 session_ref TEXT PRIMARY KEY NOT NULL CHECK(length(session_ref)>0),
 name TEXT NOT NULL UNIQUE CHECK(length(name)>0), question TEXT,
 report_timezone_name TEXT NOT NULL CHECK(length(report_timezone_name)>0),
 report_timezone_resolution TEXT NOT NULL CHECK(report_timezone_resolution IN ('iana','fixed_offset')),
 report_timezone_origin TEXT NOT NULL CHECK(report_timezone_origin IN ('explicit','system')),
 created_at TEXT NOT NULL CHECK(length(created_at)>0), updated_at TEXT NOT NULL CHECK(length(updated_at)>0),
 domains_payload TEXT,
 semantic_version TEXT CHECK(semantic_version IS NULL OR semantic_version GLOB 'sha256:*')
);
CREATE TABLE analysis_action_runs (
 run_ref TEXT PRIMARY KEY NOT NULL CHECK(length(run_ref)>0),
 session_ref TEXT NOT NULL REFERENCES sessions(session_ref) ON DELETE RESTRICT,
 invocation_id TEXT NOT NULL CHECK(length(invocation_id)>0),
 admitted_at TEXT NOT NULL CHECK(length(admitted_at)>0),
 dataset_input_payload TEXT NOT NULL CHECK(length(dataset_input_payload)>0),
 UNIQUE(session_ref,run_ref)
);
CREATE TABLE dataset_artifacts (
 artifact_ref TEXT PRIMARY KEY NOT NULL CHECK(length(artifact_ref)>0),
 session_ref TEXT NOT NULL REFERENCES sessions(session_ref) ON DELETE RESTRICT,
 invocation_id TEXT NOT NULL CHECK(length(invocation_id)>0),
 descriptor_payload TEXT NOT NULL CHECK(length(descriptor_payload)>0),
 committed_at TEXT NOT NULL CHECK(length(committed_at)>0),
 UNIQUE(session_ref,artifact_ref), UNIQUE(session_ref,invocation_id)
);
CREATE TABLE analysis_action_run_terminals (
 run_ref TEXT PRIMARY KEY NOT NULL CHECK(length(run_ref)>0),
 session_ref TEXT NOT NULL CHECK(length(session_ref)>0),
 outcome TEXT NOT NULL CHECK(outcome IN ('succeeded','failed')),
 terminal_at TEXT NOT NULL CHECK(length(terminal_at)>0),
 output_artifact_ref TEXT, failure_payload TEXT,
 FOREIGN KEY(session_ref,run_ref) REFERENCES analysis_action_runs(session_ref,run_ref) ON DELETE RESTRICT,
 FOREIGN KEY(session_ref,output_artifact_ref) REFERENCES dataset_artifacts(session_ref,artifact_ref) ON DELETE RESTRICT,
 UNIQUE(session_ref,output_artifact_ref),
 CHECK((outcome='succeeded' AND output_artifact_ref IS NOT NULL AND failure_payload IS NULL)
    OR (outcome='failed' AND output_artifact_ref IS NULL AND failure_payload IS NOT NULL))
);
CREATE TABLE action_resource_journal (
 run_ref TEXT NOT NULL REFERENCES analysis_action_runs(run_ref) ON DELETE RESTRICT,
 resource_kind TEXT NOT NULL CHECK(resource_kind IN ('planner_temporary_relation','backend_execution','private_parquet_staging','local_storage_staging')),
 execution_domain_id TEXT NOT NULL CHECK(length(execution_domain_id)>0),
 ownership_nonce TEXT NOT NULL CHECK(length(ownership_nonce)>0),
 cleanup_capability_id TEXT NOT NULL CHECK(length(cleanup_capability_id)>0),
 safe_locator TEXT NOT NULL CHECK(length(safe_locator)>0),
 PRIMARY KEY(run_ref,resource_kind,execution_domain_id,safe_locator)
);
CREATE INDEX sessions_recency ON sessions(updated_at,session_ref);
CREATE INDEX run_admission_recency ON analysis_action_runs(session_ref,admitted_at,run_ref);
CREATE INDEX terminal_recency ON analysis_action_run_terminals(outcome,terminal_at,run_ref);
CREATE INDEX artifact_recency ON dataset_artifacts(session_ref,committed_at,artifact_ref);
"""


def _generation_error(version: object, expected: int = ANALYSIS_STORE_GENERATION) -> IntegrityError:
    return IntegrityError(
        expected=f"an existing complete Session Store with user_version={expected}",
        received=f"Session Store user_version={version}",
        repair="Preserve the incompatible Store unchanged and read/export it with a compatible Marivo environment. Restore a complete current-generation Store at the selected path; incompatible Stores cannot be resumed or migrated.",
        stage="store_generation",
        help_target="session.resume",
    )


def _new_run_ref() -> str:
    """Allocate the Store's Run reference format before key construction."""
    return "run_" + secrets.token_hex(12)


def _enable_wal(conn: sqlite3.Connection) -> None:
    # SQLite does not consistently invoke its busy handler when changing the
    # journal mode. Concurrent generation creators must retry that transition.
    deadline = time.monotonic() + 5
    while True:
        try:
            mode: object = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        except sqlite3.OperationalError as error:
            # Python 3.10 does not expose sqlite_errorcode. Match only SQLite's
            # primary SQLITE_BUSY message; other failures retain their cause.
            if str(error) != "database is locked" or time.monotonic() >= deadline:
                raise
            time.sleep(0.01)
        else:
            if mode != "wal":
                raise invalid("Store 30 requires WAL durability")
            return


class SessionStore:
    """Private Store; the caller holds the owning guard around all mutations."""

    def __init__(self, project_root: str | Path, *, existing_only: bool = False) -> None:
        self.layout = MaterializationLayout(Path(project_root))
        self._initialize(existing_only=existing_only)

    @classmethod
    def open_existing(cls, project_root: str | Path) -> SessionStore:
        """Open an existing complete current-generation Store without initializing state."""
        try:
            return cls(project_root, existing_only=True)
        except (sqlite3.Error, OSError):
            raise invalid("selected Store 30 is unavailable") from None

    @classmethod
    def find_existing(cls, project_root: Path) -> SessionStore | None:
        """Locate only the current Store, distinguishing absence from corruption."""
        layout = MaterializationLayout(project_root)
        try:
            layout.store_db.lstat()
        except FileNotFoundError:
            return None
        except OSError:
            raise invalid(f"selected Store {layout.generation} is unavailable") from None
        return cls.open_existing(project_root)

    @property
    def project_root(self) -> Path:
        return self.layout.project_root

    @property
    def db_path(self) -> Path:
        return self.layout.store_db

    @property
    def store_id(self) -> str:

        return "store_" + digest(str(self.db_path))

    def _readonly_uri(self) -> tuple[str, bool]:
        """Use immutable SQLite only for a nonwritable, WAL-absent database."""
        immutable = (
            not os.access(self.db_path, os.W_OK)
            and not os.access(self.db_path.parent, os.W_OK)
            and not os.path.lexists(str(self.db_path) + "-wal")
        )
        return self.db_path.as_uri() + (
            "?mode=ro&immutable=1" if immutable else "?mode=ro"
        ), immutable

    def _connection(self, *, readonly: bool = False) -> sqlite3.Connection:
        uri = self._readonly_uri()[0] if readonly else self.db_path.as_uri() + "?mode=rw"
        conn = sqlite3.connect(uri, uri=True, timeout=5, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        if not readonly:
            conn.execute("PRAGMA synchronous=FULL")
        version: object = conn.execute("PRAGMA user_version").fetchone()[0]
        if version != self.layout.generation:
            conn.close()
            raise invalid("unsupported Store generation")
        return conn

    def _validate_existing_store(self) -> None:
        uri, immutable = self._readonly_uri()
        read = sqlite3.connect(uri, uri=True)
        try:
            read.execute("PRAGMA foreign_keys=ON")
            read.execute("BEGIN")
            version: object = read.execute("PRAGMA user_version").fetchone()[0]
            tables = read.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
            if version != self.layout.generation:
                raise _generation_error(version, self.layout.generation)
            expected = {
                "sessions",
                "analysis_action_runs",
                "analysis_action_run_terminals",
                "dataset_artifacts",
                "action_resource_journal",
            }
            if {row[0] for row in tables} != expected:
                raise invalid(f"incomplete v{self.layout.generation} schema")
            if immutable:
                # Immutable SQLite reports its local journal mode as delete.
                # The durable header remains the authority for a clean WAL Store.
                with self.db_path.open("rb") as source:
                    wal_header = source.read(20)[18:20]
                if wal_header != b"\x02\x02":
                    raise invalid("Store 30 requires WAL durability")
            else:
                journal: object = read.execute("PRAGMA journal_mode").fetchone()[0]
                if journal != "wal":
                    raise invalid("Store 30 requires WAL durability")
        finally:
            read.close()

    def _initialize(self, *, existing_only: bool = False) -> None:
        if os.path.lexists(self.db_path):
            self._validate_existing_store()
            return
        if existing_only:
            raise invalid(f"selected v{self.layout.generation} Store is absent")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Publish only a complete, closed generation file. Competing creators never see
        # an empty generation-zero database or perform a migration in place.
        with TemporaryDirectory(prefix="store-init-", dir=self.db_path.parent) as directory:
            staged = Path(directory) / "session_store.db"
            conn = sqlite3.connect(staged, timeout=5, isolation_level=None)
            try:
                conn.execute("PRAGMA foreign_keys=ON")
                _enable_wal(conn)
                conn.execute("PRAGMA synchronous=FULL")
                conn.execute("BEGIN IMMEDIATE")
                for statement in _SCHEMA.split(";"):
                    if statement.strip():
                        conn.execute(statement)
                conn.execute(f"PRAGMA user_version={self.layout.generation}")
                conn.commit()
            finally:
                conn.close()
            with staged.open("rb") as source:
                os.fsync(source.fileno())
            try:
                os.link(staged, self.db_path)
            except FileExistsError:
                self._initialize(existing_only=True)
            else:
                directory_fd = os.open(self.db_path.parent, os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)

    @contextmanager
    def read_transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._connection(readonly=True)
        try:
            conn.execute("BEGIN")
            yield conn
        finally:
            conn.close()

    @contextmanager
    def write_transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def decode_session(row: sqlite3.Row) -> SessionRecord:
        if parse_timestamp(_text(row, "updated_at")) < parse_timestamp(_text(row, "created_at")):
            raise invalid("Session update predates creation")
        resolution = _text(row, "report_timezone_resolution")
        if resolution not in ("iana", "fixed_offset"):
            raise invalid("unknown timezone resolution")
        try:
            origin = _text(row, "report_timezone_origin")
        except IndexError:
            raise invalid("Session report timezone origin is missing") from None
        if origin not in ("explicit", "system"):
            raise invalid("unknown report timezone origin")

        timezone_name = _text(row, "report_timezone_name")
        try:
            normalized = normalize_timezone(timezone_name)
        except (ValueError, KeyError):
            raise invalid("invalid Session report timezone") from None
        if normalized.name != timezone_name or normalized.kind != resolution:
            raise invalid("Session report timezone is not canonical")
        payload = _optional(row, "domains_payload")
        domains = None
        if payload is not None:
            try:
                decoded = json.loads(payload)
            except ValueError as exc:
                raise invalid("Session domain scope payload is not valid JSON") from exc
            if (
                not isinstance(decoded, list)
                or not decoded
                or any(
                    not isinstance(name, str) or not name or name != name.strip()
                    for name in decoded
                )
                or decoded != sorted(set(decoded))
            ):
                raise invalid("Session domain scope is not a canonical nonempty name set")
            domains = tuple(decoded)
        return SessionRecord(
            _text(row, "session_ref"),
            _text(row, "name"),
            _optional(row, "question"),
            timezone_name,
            "iana" if resolution == "iana" else "fixed_offset",
            "explicit" if origin == "explicit" else "system",
            _text(row, "created_at"),
            _text(row, "updated_at"),
            domains,
            _optional(row, "semantic_version"),
        )

    def session(self, session_ref: str) -> SessionRecord | None:
        with self.read_transaction() as conn:
            row = _one(conn, "SELECT * FROM sessions WHERE session_ref=?", (session_ref,))
            return None if row is None else self.decode_session(row)

    def session_by_name(self, name: str) -> SessionRecord | None:
        with self.read_transaction() as conn:
            row = _one(conn, "SELECT * FROM sessions WHERE name=?", (name,))
            return None if row is None else self.decode_session(row)

    def create_session(
        self,
        name: str,
        *,
        question: str | None = None,
        session_ref: str | None = None,
        report_timezone_name: str = "UTC",
        report_timezone_resolution: Literal["iana", "fixed_offset"] = "iana",
        report_timezone_origin: Literal["explicit", "system"],
        domains: tuple[str, ...] | None = None,
    ) -> SessionRecord:
        with self.write_transaction() as conn:
            row = _one(conn, "SELECT * FROM sessions WHERE name=?", (name,))
            if row is not None:
                existing = self.decode_session(row)
                raise SessionAlreadyExistsError(
                    message="A Session with this exact name already exists.",
                    expected="a unique project-local Session name",
                    received=name,
                    location="mv.session.get_or_create(name)",
                    context={"session_id": existing.session_ref, "name": name},
                    repair=AnalysisRepair(
                        kind="retry",
                        action="Resume the existing Session by its exact ID or choose a new name.",
                        help_target=LiveHelpTarget(
                            surface="analysis", canonical_id="session.resume"
                        ),
                        snippet=f"session = mv.session.resume({existing.session_ref!r})",
                        candidates=(existing.session_ref,),
                    ),
                )
            ref = session_ref or "sess_" + secrets.token_hex(12)
            now = _now()
            conn.execute(
                "INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    ref,
                    name,
                    question,
                    report_timezone_name,
                    report_timezone_resolution,
                    report_timezone_origin,
                    now,
                    now,
                    None if domains is None else canonical_json(domains),
                    None,
                ),
            )
            row = _one(conn, "SELECT * FROM sessions WHERE session_ref=?", (ref,))
            if row is None:
                raise invalid("created Session is absent")
            result = self.decode_session(row)
        return result

    def semantic_version(self, session_ref: str) -> str | None:
        """Read only a Session's pinned semantic version, without decoding the record."""
        with self.read_transaction() as conn:
            row = _one(
                conn, "SELECT semantic_version FROM sessions WHERE session_ref=?", (session_ref,)
            )
            return None if row is None else _optional(row, "semantic_version")

    def pin_semantic_version(self, session_ref: str, version: str) -> str:
        """Record a Session's semantic version once and return the pinned value.

        A compare-and-set on one write-once column: it needs no writer guard, and a
        concurrent first pin wins for every caller. updated_at is unchanged because
        no analysis state changes.
        """
        with self.write_transaction() as conn:
            conn.execute(
                "UPDATE sessions SET semantic_version=? "
                "WHERE session_ref=? AND semantic_version IS NULL",
                (version, session_ref),
            )
            row = _one(
                conn, "SELECT semantic_version FROM sessions WHERE session_ref=?", (session_ref,)
            )
            if row is None:
                raise invalid("pinned Session is absent")
            pinned = _optional(row, "semantic_version")
            if pinned is None:
                raise invalid("Session semantic version was not recorded")
            return pinned

    def resource_run(self, run_ref: str) -> TerminalRun | None:
        with self.read_transaction() as conn:
            return load_run(conn, run_ref)

    def reserve(self, resource: ResourceRecord) -> None:
        with self.write_transaction() as conn:
            run = load_run(conn, resource.run_ref)
            if run is None or run.lifecycle != "incomplete":
                raise invalid("resource reservation requires incomplete admission")
            conn.execute(
                "INSERT INTO action_resource_journal VALUES(?,?,?,?,?,?)",
                (
                    resource.run_ref,
                    resource.resource_kind,
                    resource.execution_domain_id,
                    resource.ownership_nonce,
                    resource.cleanup_capability_id,
                    resource.safe_locator,
                ),
            )

    def resources(self, session_ref: str) -> tuple[ResourceRecord, ...]:
        with self.read_transaction() as conn:
            return self.resources_in_transaction(conn, session_ref)

    @staticmethod
    def resources_in_transaction(
        conn: sqlite3.Connection, session_ref: str
    ) -> tuple[ResourceRecord, ...]:
        rows = _rows(
            conn,
            "SELECT j.* FROM action_resource_journal j JOIN analysis_action_runs a USING(run_ref) WHERE a.session_ref=? ORDER BY j.run_ref,j.resource_kind,j.execution_domain_id,j.safe_locator",
            (session_ref,),
        )
        return tuple(
            ResourceRecord(
                _text(row, "run_ref"),
                _text(row, "resource_kind"),
                _text(row, "execution_domain_id"),
                _text(row, "ownership_nonce"),
                _text(row, "cleanup_capability_id"),
                _text(row, "safe_locator"),
            )
            for row in rows
        )

    @staticmethod
    def delete_resources_in_transaction(
        conn: sqlite3.Connection, run_ref: str, resources: tuple[ResourceRecord, ...]
    ) -> None:
        for resource in resources:
            if resource.run_ref != run_ref:
                raise invalid("foreign resource obligation")
            changed = conn.execute(
                "DELETE FROM action_resource_journal WHERE run_ref=? AND resource_kind=? AND execution_domain_id=? AND safe_locator=? AND ownership_nonce=? AND cleanup_capability_id=?",
                (
                    run_ref,
                    resource.resource_kind,
                    resource.execution_domain_id,
                    resource.safe_locator,
                    resource.ownership_nonce,
                    resource.cleanup_capability_id,
                ),
            ).rowcount
            if changed != 1:
                raise invalid("unmatched exact resource obligation")

    def discharge(self, resource: ResourceRecord) -> None:
        with self.write_transaction() as conn:
            self.delete_resources_in_transaction(conn, resource.run_ref, (resource,))
            conn.execute(
                "UPDATE sessions SET updated_at=? WHERE session_ref=(SELECT session_ref FROM analysis_action_runs WHERE run_ref=?)",
                (_now(), resource.run_ref),
            )

    def fail(
        self,
        run_ref: str,
        failure: RunFailure,
        *,
        resolved_resources: tuple[ResourceRecord, ...] = (),
    ) -> None:
        payload = canonical_json(failure_payload(failure))
        decode_failure(payload)
        with self.write_transaction() as conn:
            run = load_run(conn, run_ref)
            if run is None or run.lifecycle != "incomplete":
                raise invalid("terminal history cannot be rewritten")
            now = _now()
            conn.execute(
                "INSERT INTO analysis_action_run_terminals VALUES(?,?,?,?,?,?)",
                (run_ref, run.session_ref, "failed", now, None, payload),
            )
            self.delete_resources_in_transaction(conn, run_ref, resolved_resources)
            conn.execute(
                "UPDATE sessions SET updated_at=? WHERE session_ref=?", (now, run.session_ref)
            )
