"""Project-level semantic versions: manifests, content-addressed sources and registration.

A semantic version identifies the exact source bytes one strict load executed
together with its load scope. The manifest records model roots by their
project-relative path, the domain filter and the SHA-256 of every executed file.
Its SHA-256 is the version ID, so the same files loaded from another directory or
at another time produce the same ID.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import zlib
from collections.abc import Iterable, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from marivo._kernel.config import STATE_DIR
from marivo._kernel.environment import MARIVO_VERSION

MANIFEST_FORMAT = 1
_STORE_FORMAT = 1
_VERSION_PREFIX = "sha256:"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS versions (
    id TEXT PRIMARY KEY,
    seq INTEGER NOT NULL UNIQUE,
    parent TEXT,
    scope TEXT NOT NULL,
    manifest TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    marivo_version TEXT NOT NULL,
    file_count INTEGER NOT NULL,
    object_count INTEGER NOT NULL
)
"""


def versions_dir(project_root: Path) -> Path:
    """Return the version store directory owned by one project."""
    return project_root / STATE_DIR / "semantic" / "versions"


@dataclass(frozen=True)
class VersionManifest:
    """The executed source files and load scope of one strict load."""

    roots: tuple[str, ...]
    domains: tuple[str, ...]
    files: tuple[tuple[str, str], ...]

    def to_json(self) -> str:
        return json.dumps(
            {
                "format": MANIFEST_FORMAT,
                "roots": list(self.roots),
                "domains": list(self.domains),
                "files": dict(self.files),
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )

    @property
    def version_id(self) -> str:
        return _VERSION_PREFIX + hashlib.sha256(self.to_json().encode("utf-8")).hexdigest()

    @property
    def scope(self) -> str:
        """The roots and domains that select which files a load executes."""
        return json.dumps(
            {"roots": list(self.roots), "domains": list(self.domains)},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )

    @classmethod
    def from_json(cls, text: str) -> VersionManifest:
        data = json.loads(text)
        if not isinstance(data, dict) or data.get("format") != MANIFEST_FORMAT:
            raise ValueError("unsupported semantic version manifest format")
        roots, domains, files = data["roots"], data["domains"], data["files"]
        if not (
            isinstance(roots, list)
            and all(isinstance(item, str) for item in roots)
            and isinstance(domains, list)
            and all(isinstance(item, str) for item in domains)
            and isinstance(files, dict)
            and all(isinstance(k, str) and isinstance(v, str) for k, v in files.items())
        ):
            raise ValueError("malformed semantic version manifest")
        return cls(tuple(roots), tuple(domains), tuple(sorted(files.items())))


@dataclass(frozen=True)
class SourceSnapshot:
    """A manifest together with the blob bytes it references."""

    manifest: VersionManifest
    blobs: dict[str, bytes]


def root_label(root: Path, project_root: Path) -> str:
    """Name a model root by its path relative to the project, never absolutely."""
    return Path(os.path.relpath(root.resolve(), project_root.resolve())).as_posix()


def snapshot_sources(
    *,
    roots: Sequence[Path],
    labels: Sequence[str],
    domains: Iterable[str],
    executed: Iterable[tuple[str, bytes]],
) -> SourceSnapshot:
    """Map executed files to their model root and hash their exact bytes."""
    resolved = tuple(root.resolve() for root in roots)
    files: dict[str, str] = {}
    blobs: dict[str, bytes] = {}
    for filename, data in executed:
        path = Path(filename).resolve()
        owners = [index for index, root in enumerate(resolved) if path.is_relative_to(root)]
        if not owners:
            raise ValueError(f"executed source outside the selected model roots: {filename}")
        index = max(owners, key=lambda item: len(resolved[item].parts))
        digest = hashlib.sha256(data).hexdigest()
        files[f"{index}/{path.relative_to(resolved[index]).as_posix()}"] = digest
        blobs[digest] = data
    manifest = VersionManifest(
        tuple(labels), tuple(sorted(set(domains))), tuple(sorted(files.items()))
    )
    return SourceSnapshot(manifest, blobs)


@dataclass(frozen=True)
class VersionRecord:
    """One registered semantic version."""

    version_id: str
    seq: int
    parent: str | None
    manifest: VersionManifest
    first_seen_at: str
    marivo_version: str
    file_count: int
    object_count: int


def _connect(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(database, timeout=30, isolation_level=None)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA busy_timeout=30000")
    return connection


def _blob_path(root: Path, digest: str) -> Path:
    return root / "objects" / digest[:2] / digest


def _write_blob(root: Path, digest: str, data: bytes) -> None:
    path = _blob_path(root, digest)
    if path.is_file():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{digest}.{os.getpid()}.tmp")
    try:
        temporary.write_bytes(zlib.compress(data, 6))
        # Identical content makes concurrent replacements interchangeable.
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _existing_seq(database: Path, version_id: str) -> int | None:
    if not database.is_file():
        return None
    with closing(_connect(database)) as connection:
        row = connection.execute("SELECT seq FROM versions WHERE id = ?", (version_id,)).fetchone()
    return None if row is None else int(row[0])


def register(project_root: Path, snapshot: SourceSnapshot, *, object_count: int) -> int | None:
    """Record a version and its new blobs; return its local sequence number.

    A project without executed files is not registered and gains no state.
    An already registered version writes nothing. Raises OSError or
    sqlite3.Error when the store cannot be written.
    """
    manifest = snapshot.manifest
    if not manifest.files:
        return None
    version_id = manifest.version_id
    store = versions_dir(project_root)
    database = store / "versions.db"
    existing = _existing_seq(database, version_id)
    if existing is not None:
        return existing
    store.mkdir(parents=True, exist_ok=True)
    for digest, data in snapshot.blobs.items():
        _write_blob(store, digest, data)
    with closing(_connect(database)) as connection:
        connection.execute(_SCHEMA)
        connection.execute(f"PRAGMA user_version={_STORE_FORMAT}")
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = connection.execute(
                "SELECT seq FROM versions WHERE id = ?", (version_id,)
            ).fetchone()
            if row is not None:
                connection.execute("COMMIT")
                return int(row[0])
            seq = int(
                connection.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM versions").fetchone()[0]
            )
            parent = connection.execute(
                "SELECT id FROM versions WHERE scope = ? ORDER BY seq DESC LIMIT 1",
                (manifest.scope,),
            ).fetchone()
            connection.execute(
                "INSERT INTO versions (id, seq, parent, scope, manifest, first_seen_at, "
                "marivo_version, file_count, object_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    version_id,
                    seq,
                    None if parent is None else str(parent[0]),
                    manifest.scope,
                    manifest.to_json(),
                    datetime.now(timezone.utc).isoformat(),
                    MARIVO_VERSION,
                    len(manifest.files),
                    object_count,
                ),
            )
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
    return seq


def list_versions(project_root: Path) -> tuple[VersionRecord, ...]:
    """Return registered versions newest first; a missing store has none."""
    database = versions_dir(project_root) / "versions.db"
    if not database.is_file():
        return ()
    with closing(_connect(database)) as connection:
        rows = connection.execute(
            "SELECT id, seq, parent, manifest, first_seen_at, marivo_version, file_count, "
            "object_count FROM versions ORDER BY seq DESC"
        ).fetchall()
    return tuple(
        VersionRecord(
            version_id=str(row[0]),
            seq=int(row[1]),
            parent=None if row[2] is None else str(row[2]),
            manifest=VersionManifest.from_json(str(row[3])),
            first_seen_at=str(row[4]),
            marivo_version=str(row[5]),
            file_count=int(row[6]),
            object_count=int(row[7]),
        )
        for row in rows
    )
