"""Project semantic versions identify the exact executed sources of a strict load."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

import marivo.semantic as ms
from marivo.semantic.versions import list_versions, versions_dir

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
        assert catalog._version_seq is None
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
