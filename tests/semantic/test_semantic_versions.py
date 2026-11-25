"""Project semantic versions identify the exact executed sources of a strict load."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest

import marivo.analysis as mv
import marivo.semantic as ms
from marivo.semantic.version_store import list_versions, versions_dir

_DATASOURCE = "import marivo.datasource as md\nmd.duckdb(name='warehouse', path=':memory:')\n"
_DOMAIN = "import marivo.semantic as ms\nms.domain(name='{name}', owner='Tester')\n"
_OBJECTS = (
    "import marivo.datasource as md\nimport marivo.semantic as ms\n"
    "events = ms.entity(name='events', datasource=ms.ref.datasource('warehouse'), "
    "source=md.table('events'))\n"
)


@pytest.fixture(autouse=True)
def isolate_authored_imports() -> Iterator[None]:
    saved = {
        name: module
        for name, module in sys.modules.copy().items()
        if name.startswith(("_marivo_datasource_", "_marivo_semantic_"))
    }
    yield
    for name in list(sys.modules):
        if name.startswith(("_marivo_datasource_", "_marivo_semantic_")) and name not in saved:
            del sys.modules[name]


def _project(root: Path, *, domains: tuple[str, ...] = ("sales",)) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "marivo.toml").write_text('[project]\nname = "versions"\n')
    datasources = root / "models" / "datasources"
    datasources.mkdir(parents=True)
    (datasources / "warehouse.py").write_text(_DATASOURCE)
    for name in domains:
        domain = root / "models" / "semantic" / name
        domain.mkdir(parents=True)
        (domain / "_domain.py").write_text(_DOMAIN.format(name=name))
        (domain / "objects.py").write_text(_OBJECTS)
    return root


def test_identical_sources_share_one_version_without_rewriting(tmp_path: Path) -> None:
    root = _project(tmp_path / "a")
    first = ms.load(workspace_dir=root)
    assert first.version.startswith("sha256:") and len(first.version) == 71
    database = versions_dir(root) / "versions.db"
    stamp = database.stat().st_mtime_ns
    blobs = sorted(
        path.name for path in (versions_dir(root) / "objects").rglob("*") if path.is_file()
    )
    assert len(blobs) == 3
    assert ms.load(workspace_dir=root).version == first.version
    assert database.stat().st_mtime_ns == stamp
    (record,) = list_versions(root)
    assert (record.version_id, record.seq, record.parent) == (first.version, 1, None)
    assert record.file_count == 3 and record.object_count == len(first._index.refs)
    copied = shutil.copytree(root, tmp_path / "elsewhere", ignore=shutil.ignore_patterns(".marivo"))
    assert ms.load(workspace_dir=copied).version == first.version
    assert "semantic_version" in first.render(max_output_bytes=None)


def test_comment_and_datasource_edits_create_children_but_ontology_does_not(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    original = ms.load(workspace_dir=root).version
    objects = root / "models" / "semantic" / "sales" / "objects.py"
    objects.write_text(objects.read_text() + "# comment only\n")
    commented = ms.load(workspace_dir=root).version
    datasource = root / "models" / "datasources" / "warehouse.py"
    datasource.write_text(datasource.read_text() + "# datasource note\n")
    changed = ms.load(workspace_dir=root).version
    assert len({original, commented, changed}) == 3
    newest, middle, oldest = list_versions(root)
    assert [item.seq for item in (newest, middle, oldest)] == [3, 2, 1]
    assert (newest.parent, middle.parent, oldest.parent) == (commented, original, None)
    (root / "models" / "ontology.py").write_text("# ontology only\n")
    assert ms.load(workspace_dir=root).version == changed
    assert len(list_versions(root)) == 3


def test_domain_filter_has_its_own_version_and_parent_chain(tmp_path: Path) -> None:
    root = _project(tmp_path, domains=("sales", "support"))
    full = ms.load(workspace_dir=root).version
    filtered = ms.load(workspace_dir=root, domains=["sales"]).version
    assert filtered != full
    newest = list_versions(root)[0]
    assert newest.version_id == filtered and newest.parent is None
    assert newest.manifest.domains == ("sales",)
    assert all(not name.startswith("/") for name, _ in newest.manifest.files)
    assert newest.manifest.roots == ("models",)


def test_project_without_authored_files_gains_no_state(tmp_path: Path) -> None:
    (tmp_path / "marivo.toml").write_text('[project]\nname = "empty"\n')
    catalog = ms.load(workspace_dir=tmp_path)
    assert catalog.version.startswith("sha256:")
    assert not (tmp_path / ".marivo").exists()
    assert list_versions(tmp_path) == ()


def test_unwritable_store_warns_and_keeps_the_catalog(tmp_path: Path) -> None:
    root = _project(tmp_path)
    state = root / ".marivo"
    state.mkdir()
    state.chmod(0o500)
    try:
        with pytest.warns(UserWarning, match="was not registered"):
            catalog = ms.load(workspace_dir=root)
        assert catalog.version.startswith("sha256:")
        assert catalog._version_state() == "unregistered"
        assert list_versions(root) == ()
    finally:
        state.chmod(0o700)


def test_concurrent_processes_register_one_version(tmp_path: Path) -> None:
    root = _project(tmp_path)
    script = (
        "import sys, marivo.semantic as ms\nprint(ms.load(workspace_dir=sys.argv[1]).version)\n"
    )
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", script, str(root)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(6)
    ]
    outputs = [process.communicate(timeout=120) for process in processes]
    assert all(process.returncode == 0 for process in processes), outputs
    assert len({stdout.strip() for stdout, _ in outputs}) == 1
    (record,) = list_versions(root)
    assert record.seq == 1


def _definition_ids(catalog: ms.SemanticCatalog) -> dict[str, str]:
    state = catalog._state
    return {ref.key: state.definition_version(ref) for ref in catalog._index.refs}


def test_loading_an_old_version_reproduces_its_definitions(tmp_path: Path) -> None:
    root = _project(tmp_path)
    original = ms.load(workspace_dir=root)
    before = (original.definition_fingerprint, _definition_ids(original))
    objects = root / "models" / "semantic" / "sales" / "objects.py"
    objects.write_text(
        objects.read_text()
        + "orders = ms.entity(name='orders', datasource=ms.ref.datasource('warehouse'), "
        "source=md.table('orders'))\n"
    )
    current = ms.load(workspace_dir=root)
    assert current.version != original.version
    assert "entity:sales.orders" in {ref.key for ref in current._index.refs}
    for selector in ("v1", original.version):
        restored = ms.load(workspace_dir=root, version=selector)
        assert restored.version == original.version
        assert (restored.definition_fingerprint, _definition_ids(restored)) == before
    listed = ms.versions(workspace_dir=root)
    assert [item.label for item in listed.items] == ["v2", "v1"]
    assert listed.items[0].parent == original.version
    assert "v1" in listed.render(max_output_bytes=None)


def test_damaged_store_fails_without_reading_workspace_files(tmp_path: Path) -> None:
    root = _project(tmp_path)
    original = ms.load(workspace_dir=root).version
    (root / "models" / "semantic" / "sales" / "objects.py").write_text("raise RuntimeError\n")
    blob = next(path for path in (versions_dir(root) / "objects").rglob("*") if path.is_file())
    blob.write_bytes(b"not zlib")
    with pytest.raises(ms.errors.SemanticLoadError) as caught:
        ms.load(workspace_dir=root, version=original)
    assert caught.value.kind == "semantic_version_corrupt"
    assert caught.value.repair is not None and "backup" in caught.value.repair.action


def test_unknown_versions_and_domain_filters_are_rejected(tmp_path: Path) -> None:
    root = _project(tmp_path)
    ms.load(workspace_dir=root)
    for selector in ("v9", "sha256:" + "0" * 64, "sha256:abc", "latest"):
        with pytest.raises(ms.errors.SemanticLoadError) as caught:
            ms.load(workspace_dir=root, version=selector)
        assert caught.value.kind == "semantic_version_not_found"
        assert caught.value.repair is not None
        assert "ms.versions()" in caught.value.repair.action
    with pytest.raises(ms.errors.SemanticLoadError, match="domains cannot be combined"):
        ms.load(workspace_dir=root, version="v1", domains=["sales"])


def test_listing_versions_never_creates_project_state(tmp_path: Path) -> None:
    (tmp_path / "marivo.toml").write_text('[project]\nname = "empty"\n')
    listed = ms.versions(workspace_dir=tmp_path)
    assert listed.items == ()
    assert "none registered" in listed.render(max_output_bytes=None)
    assert not (tmp_path / ".marivo").exists()


def test_versioned_load_keeps_a_relative_duckdb_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    (root / "models" / "datasources" / "warehouse.py").write_text(
        "import marivo.datasource as md\nmd.duckdb(name='warehouse', path='warehouse.duckdb')\n"
    )
    with duckdb.connect(str(root / "warehouse.duckdb")) as connection:  # noqa: TID251
        connection.execute("CREATE TABLE events (id INTEGER, amount INTEGER)")
        connection.execute("INSERT INTO events VALUES (1, 5), (2, 7)")
    original = ms.load(workspace_dir=root).version
    # A restored version resolves the relative path exactly as the current files do.
    for cwd in (root, tmp_path):
        monkeypatch.chdir(cwd)
        statuses = []
        for catalog in (
            ms.load(workspace_dir=root),
            ms.load(workspace_dir=root, version=original),
        ):
            report = catalog.validate([catalog.get("entity:sales.events")])
            statuses.append((report.status, tuple(check.status for check in report.checks)))
        assert statuses[0] == statuses[1]
        if cwd == root:
            assert statuses[0] == ("current", ("current", "current"))


def test_session_pins_its_first_catalog_version_and_resume_reuses_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    monkeypatch.chdir(root)
    literal = mv.session.get_or_create("literal-only", timezone="UTC")
    assert literal.semantic_version is None
    session = mv.session.get_or_create("pinned", timezone="UTC")
    assert session.semantic_version is None
    pinned = session.catalog.version
    assert session.semantic_version == pinned
    objects = root / "models" / "semantic" / "sales" / "objects.py"
    objects.write_text(
        objects.read_text()
        + "orders = ms.entity(name='orders', datasource=ms.ref.datasource('warehouse'), "
        "source=md.table('orders'))\n"
    )
    assert ms.load(workspace_dir=root).version != pinned
    script = (
        "import sys, marivo.analysis as mv\n"
        "from marivo.semantic import catalog_load\n"
        "def forbidden(*args, **kwargs):\n"
        "    raise AssertionError('reading the pin must not load a Catalog')\n"
        "catalog_load.load = forbidden\n"
        "print(mv.session.resume(sys.argv[1]).semantic_version)\n"
    )
    reader = subprocess.run(
        [sys.executable, "-c", script, session.id],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert reader.returncode == 0, reader.stderr
    assert reader.stdout.strip() == pinned
    for reopened in (mv.session.resume(session.id), mv.session.get_or_create("pinned")):
        assert reopened.catalog.version == pinned
        assert "entity:sales.orders" not in {ref.key for ref in reopened.catalog._index.refs}
    assert "semantic_version" in mv.session.inspect(session.id).render(max_output_bytes=None)


def test_resume_with_a_damaged_version_fails_without_workspace_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    monkeypatch.chdir(root)
    session = mv.session.get_or_create("damaged", timezone="UTC")
    pinned = session.catalog.version
    saved = session.frame(mv.coordinates(by=(), keys=((),))).persist(description="kept")
    for blob in (versions_dir(root) / "objects").rglob("*"):
        if blob.is_file():
            blob.unlink()
    shutil.rmtree(versions_dir(root) / "checkouts", ignore_errors=True)
    resumed = mv.session.resume(session.id)
    assert resumed.semantic_version == pinned
    # Saved results stay readable: reopening a Frame never loads the Catalog.
    reopened = resumed.persisted_frame(saved.artifact_id)
    assert reopened.description == "kept"
    assert reopened.read_page(limit=10).total_count == 1
    with pytest.raises(ms.errors.SemanticLoadError) as caught:
        _ = resumed.catalog
    assert caught.value.kind == "semantic_version_corrupt"
