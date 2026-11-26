"""Public persistence owns durable values, not analysis execution or HTTP."""

from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from pathlib import Path
from threading import Barrier, Event

import pandas as pd
import pyarrow.parquet as pq
import pytest

import marivo.analysis as mv
from marivo.analysis.errors import AnalysisError
from marivo.analysis.materialization.result_files import ResultStorageError
from marivo.server.dataframes import report
from marivo.server.wire import Budget, Limits


def read(root: Path, result_id: str) -> dict[str, object]:
    limits = Limits()
    value: object = json.loads(
        report(root, result_id, Budget(limits, "dataframe", limits.deadline(), Event()))
    )
    assert isinstance(value, dict)
    return value


def test_base_public_api_is_source_and_server_independent(tmp_path: Path) -> None:
    script = """
import json, sys
from pathlib import Path
# An installed base package must work even when API dependencies are unavailable.
sys.modules['uvicorn'] = None
import pandas as pd
import marivo.analysis as mv
root = Path(sys.argv[1])
reference = mv.persist_dataframe(pd.DataFrame({'count': [9007199254740993]}), project_root=root)
print(json.dumps(reference.to_dict()))
"""
    wire = json.loads(subprocess.check_output([sys.executable, "-c", script, str(tmp_path)]))
    assert wire["schema"] == "marivo.dataframe_ref/v2"
    assert wire["project_root"] == str(tmp_path.resolve())
    assert set(wire) == {"schema", "project_root", "result_id"}
    assert read(tmp_path, wire["result_id"])["data"] == {
        "layout": ["count"],
        "rows": [["9007199254740993"]],
        "row_count": 1,
    }
    reader = """
import json, sys, os
from pathlib import Path
sys.modules['uvicorn'] = None
sys.modules['marivo.server'] = None
import marivo.analysis as mv
root = Path(sys.argv[1])
os.chdir(root.parent)
os.environ['MARIVO_PROJECT_ROOT'] = str(root / 'unrelated-project')
result = mv.read_dataframe(json.loads(sys.argv[2]))
assert result.schema.names == ['count']
assert result.ref.project_root == root.resolve()
assert not (root / '.marivo/analysis').exists()
assert not (root / 'unrelated-project').exists()
rows = result.to_pandas()
print(json.dumps({'ref': result.ref.to_dict(), 'rows': rows['count'].tolist(),
                 'dtype': str(rows['count'].dtype)}))
"""
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    cold = json.loads(
        subprocess.check_output([sys.executable, "-c", reader, str(tmp_path), json.dumps(wire)])
    )
    assert cold == {"ref": wire, "rows": [9007199254740993], "dtype": "int64[pyarrow]"}
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == before


def test_reference_and_snapshot_do_not_follow_mutations(tmp_path: Path) -> None:
    source = pd.DataFrame({"count": [12]})
    old = mv.persist_dataframe(source, project_root=tmp_path)
    wire = old.to_dict()
    wire["result_id"] = "changed"
    wire["project_root"] = str(tmp_path / "changed")
    source.loc[0, "count"] = 99
    new = mv.persist_dataframe(source, project_root=tmp_path)
    assert old.result_id != new.result_id and old.kind == "dataframe"
    assert old.project_root == tmp_path.resolve()
    with pytest.raises(FrozenInstanceError):
        field = "result_id"
        setattr(old, field, "changed")
    assert read(tmp_path, old.result_id)["data"] == {
        "layout": ["count"],
        "rows": [["12"]],
        "row_count": 1,
    }
    assert read(tmp_path, new.result_id)["data"] == {
        "layout": ["count"],
        "rows": [["99"]],
        "row_count": 1,
    }


def test_concurrent_dataframe_requests_share_one_snapshot(tmp_path: Path) -> None:
    committing = Barrier(2, timeout=10)
    key = "delivery:区域"

    def save() -> mv.DataFrameReference:
        committing.wait()
        return mv.persist_dataframe(
            pd.DataFrame({"count": [11]}), project_root=tmp_path, request_key=key
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(save) for _ in range(2)]
        first, second = (attempt.result(timeout=15) for attempt in attempts)
    assert first == second == mv.find_dataframe_reference(key, project_root=tmp_path)
    assert mv.read_dataframe(first).to_pandas()["count"].tolist() == [11]
    assert len(list((tmp_path / ".marivo/server/dataframes").glob("*.parquet"))) == 1
    empty = tmp_path / "other"
    empty.mkdir()
    assert mv.find_dataframe_reference(key, project_root=empty) is None
    assert list(empty.iterdir()) == []
    foreign = mv.persist_dataframe(
        pd.DataFrame({"count": [40]}), project_root=empty, request_key=key
    )
    independent = mv.persist_dataframe(
        pd.DataFrame({"count": [12]}), project_root=tmp_path, request_key="delivery:second"
    )
    assert len({first, independent, foreign}) == 3
    first_path = tmp_path / ".marivo/server/dataframes" / f"{first.result_id}.parquet"
    first_path.unlink()
    with pytest.raises(ResultStorageError, match="absent"):
        mv.find_dataframe_reference(key, project_root=tmp_path)
    with pytest.raises(ResultStorageError, match="absent"):
        mv.persist_dataframe(pd.DataFrame({"count": [50]}), project_root=tmp_path, request_key=key)


@pytest.mark.parametrize(
    "point", ["before_intent", "before_snapshot", "before_commit", "after_commit"]
)
def test_dataframe_request_lookup_after_process_loss(tmp_path: Path, point: str) -> None:
    publisher = """
import os, sys
from pathlib import Path
import pandas as pd
import marivo.analysis as mv
from marivo.analysis.materialization import result_files

replace = os.replace
def exit_at_commit(source, target):
    point = sys.argv[2]
    if point == 'before_intent' and target.suffix == '.pending':
        os._exit(37)
    if point == 'before_snapshot' and target.suffix == '.parquet':
        os._exit(37)
    if target.suffix == '.ref':
        if point == 'after_commit':
            replace(source, target)
        os._exit(37)
    return replace(source, target)

result_files.os.replace = exit_at_commit
mv.persist_dataframe(pd.DataFrame({'count': [31]}), project_root=Path(sys.argv[1]), request_key='task')
"""
    completed = subprocess.run(
        [sys.executable, "-c", publisher, str(tmp_path), point],
        check=False,
        capture_output=True,
        timeout=25,
    )
    assert completed.returncode == 37, completed.stderr.decode()
    before = sorted(tmp_path.rglob("*"))
    reference = mv.find_dataframe_reference("task", project_root=tmp_path)
    assert sorted(tmp_path.rglob("*")) == before
    if point == "after_commit":
        assert reference is not None
        assert mv.read_dataframe(reference).to_pandas()["count"].tolist() == [31]
    else:
        assert reference is None
    snapshots = tmp_path / ".marivo/server/dataframes"
    if point == "before_commit":
        (staged,) = snapshots.glob("*.parquet")
        with pytest.raises(ResultStorageError, match="no matching committed request receipt"):
            mv.read_dataframe(
                {
                    "schema": "marivo.dataframe_ref/v2",
                    "project_root": str(tmp_path.resolve()),
                    "result_id": staged.stem,
                }
            )
        with pytest.raises(ResultStorageError, match="no matching committed request receipt"):
            read(tmp_path, staged.stem)
    retry = mv.persist_dataframe(
        pd.DataFrame({"count": [32]}), project_root=tmp_path, request_key="task"
    )
    assert mv.find_dataframe_reference("task", project_root=tmp_path) == retry
    assert mv.read_dataframe(retry).to_pandas()["count"].tolist() == [
        31 if point == "after_commit" else 32
    ]
    assert list(snapshots.iterdir()) == [snapshots / f"{retry.result_id}.parquet"]
    assert sorted(path.suffix for path in (snapshots.parent / "dataframe-requests").iterdir()) == [
        ".lock",
        ".ref",
    ]


def test_frame_reference_requires_explicit_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MARIVO_PROJECT_ROOT", str(tmp_path))
    session = mv.session.get_or_create("reference", timezone="UTC")
    pending = session.values(columns={"budget": "CNY"}, rows=(((), {"budget": 100}),))
    with pytest.raises(AnalysisError):
        _ = pending.ref
    memory = pending.compute()
    with pytest.raises(AnalysisError):
        _ = memory.ref
    saved = memory.persist()
    reference = saved.ref
    assert reference.kind == "analysis_frame"
    assert reference.to_dict() == {
        "schema": "marivo.frame_ref/v2",
        "store_id": session._runtime.store.store_id,
        "session_id": saved.session_id,
        "artifact_id": saved.artifact_id,
    }
    assert saved.persist().ref == reference


def test_failed_publish_does_not_publish_partial_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = mv.persist_dataframe(pd.DataFrame({"count": [12]}), project_root=tmp_path)
    directory = tmp_path / ".marivo/server/dataframes"
    previous = set(directory.iterdir())

    def fail_replace(source: Path, destination: Path) -> None:
        assert source.is_file()
        raise OSError("disk failure")

    monkeypatch.setattr("marivo.analysis.materialization.result_files.os.replace", fail_replace)
    with pytest.raises(ResultStorageError) as failure:
        mv.persist_dataframe(pd.DataFrame({"count": [99]}), project_root=tmp_path)
    assert failure.value.code == "result_publication_failed"
    assert read(tmp_path, old.result_id)["data"] == {
        "layout": ["count"],
        "rows": [["12"]],
        "row_count": 1,
    }


def test_retained_snapshot_background_session_is_not_required(tmp_path: Path) -> None:
    reference = mv.persist_dataframe(pd.DataFrame({"count": [12]}), project_root=tmp_path)
    path = tmp_path / ".marivo/server/dataframes" / (reference.result_id + ".parquet")
    table = pq.read_table(path)
    assert table.schema.metadata is not None
    metadata = json.loads(table.schema.metadata[b"marivo.dataframe"])
    metadata["session_id"] = "historical-session"
    pq.write_table(
        table.replace_schema_metadata({b"marivo.dataframe": json.dumps(metadata).encode()}), path
    )
    snapshot = read(tmp_path, reference.result_id)
    assert snapshot["data"] == {"layout": ["count"], "rows": [["12"]], "row_count": 1}
    result = mv.read_dataframe(reference)
    assert result.to_pandas()["count"].tolist() == [12]


def test_explicit_root_does_not_search_ancestors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "marivo.toml").write_text('[project]\nname = "parent"\n')
    child = tmp_path / "child"
    child.mkdir()
    monkeypatch.setenv("MARIVO_PROJECT_ROOT", str(tmp_path))
    reference = mv.persist_dataframe(pd.DataFrame({"count": [1]}), project_root=child)
    assert read(child, reference.result_id)["kind"] == "dataframe"
    assert reference.project_root == child.resolve()
    assert mv.read_dataframe(reference).to_pandas()["count"].tolist() == [1]
