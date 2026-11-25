"""Exercise the installed CLI protocol over actual loopback sockets."""

from __future__ import annotations

import http.client
import json
import os
import py_compile
import select
import sqlite3
import ssl
import subprocess
import sys
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from time import monotonic, sleep
from typing import Any, Protocol, TypeAlias
from urllib.parse import urlencode

import pandas as pd
import pytest
from jsonschema import Draft202012Validator

import marivo.analysis as mv
import marivo.semantic as ms
from marivo.analysis.dsl.frame import AnalysisFrame
from marivo.analysis.materialization.admission import DatasetRuntime
from marivo.analysis.materialization.layout import MaterializationLayout
from marivo.analysis.materialization.store import SessionStore
from marivo.analysis.materialization.terminal_store import manifest
from tests.analysis.materialization.terminal_recovery_worker import method_result

_TOKEN = "test-admin-token"
_RELOAD_TOKEN = "test-reload-token"
_DEFAULT = "<default bearer>"
_ORIGIN = "https://analysis.example.test"
_MANAGED_MODEL_DIR = ".test-granite"


# Independent JSON client. Tests validate decoded fields against the published
# schema and their own expected values instead of reusing server DTOs.
Document: TypeAlias = dict[str, Any]
Reply: TypeAlias = tuple[int, dict[str, str], Document | None]


class Request(Protocol):
    def __call__(
        self,
        path: str,
        *,
        method: str = "GET",
        bearer: str | None = _DEFAULT,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
    ) -> Reply: ...


def _serve_command(root: Path, *args: str, setup: str = "") -> list[str]:
    model = root / _MANAGED_MODEL_DIR / "model.onnx"
    script = "\n".join(
        (
            f"managed_model_path = {str(model)!r}",
            _GRANITE_SETUP,
            setup,
            'runpy.run_module("marivo", run_name="__main__")',
        )
    )
    return [
        sys.executable,
        "-c",
        script,
        "serve",
        "--project-root",
        str(root),
        "--port",
        "0",
        *args,
    ]


@contextmanager
def server(
    root: Path,
    *args: str,
    token: str = _TOKEN,
    reload_token: str | None = _RELOAD_TOKEN,
    context: ssl.SSLContext | None = None,
    setup: str = "",
) -> Iterator[Request]:
    process = subprocess.Popen(
        _serve_command(root, *args, setup=setup),
        env={
            **{k: v for k, v in os.environ.items() if k != "MARIVO_API_RELOAD_TOKEN"},
            "MARIVO_API_TOKEN": token,
            **({} if reload_token is None else {"MARIVO_API_RELOAD_TOKEN": reload_token}),
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None and process.stderr is not None
    try:
        assert select.select([process.stdout], [], [], 30)[0], "Service did not become ready"
        line = process.stdout.readline()
        assert line, process.stderr.read()
        assert token not in line
        ready = json.loads(line)
        assert ready == {
            "host": "127.0.0.1",
            "port": ready["port"],
            "protocol": "https" if context else "http",
            "pid": process.pid,
            "marivo_version": ready["marivo_version"],
            "api_version": 2,
        }
        assert ready["port"] > 0

        def request(
            path: str,
            *,
            method: str = "GET",
            bearer: str | None = _DEFAULT,
            headers: Mapping[str, str] | None = None,
            body: bytes | None = None,
        ) -> Reply:
            if bearer == _DEFAULT:
                # Only the administrative reload route uses the separate reload token.
                bearer = (
                    reload_token
                    if path == "/v2/semantic/reload" and reload_token is not None
                    else token
                )
            if context is None:
                connection = http.client.HTTPConnection(ready["host"], ready["port"], timeout=35)
            else:
                connection = http.client.HTTPSConnection(
                    ready["host"],
                    ready["port"],
                    timeout=35,
                    context=context,
                )
            try:
                selected = dict(headers or {})
                if bearer is not None:
                    selected["Authorization"] = "Bearer " + bearer
                connection.request(method, path, body=body, headers=selected)
                response = connection.getresponse()
                payload = response.read()
                assert token.encode() not in payload
                assert reload_token is None or reload_token.encode() not in payload
                decoded: object = json.loads(payload) if payload else None
                assert decoded is None or isinstance(decoded, dict)
                return (
                    response.status,
                    {key.lower(): value for key, value in response.getheaders()},
                    decoded,
                )
            finally:
                connection.close()

        yield request
    finally:
        if process.poll() is None:
            process.terminate()
        try:
            stdout, stderr = process.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            pytest.fail("Read service did not shut down")
        else:
            assert not stdout
            assert token not in stderr
            assert reload_token is None or reload_token not in stderr
        assert process.returncode in (0, -15)


def _produce(root: Path, *args: str) -> dict[str, str]:
    script = Path(__file__).with_name("producer.py")
    decoded: object = json.loads(
        subprocess.check_output([sys.executable, str(script), str(root), *args])
    )
    assert isinstance(decoded, dict)
    return {str(key): str(value) for key, value in decoded.items()}


def _path(ids: Mapping[str, str], key: str = "artifact_id") -> str:
    return f"/v2/stores/{ids['store_id']}/sessions/{ids['session_id']}/frames/{ids[key]}"


def _ok(reply: Reply) -> Document:
    status, _, value = reply
    assert status == 200 and value is not None, value
    return value


def _error(reply: Reply, status: int, code: str) -> Document:
    actual, _, value = reply
    assert actual == status and value is not None, value
    error: object = value["error"]
    assert isinstance(error, dict)
    assert set(error) == {"code", "message", "location", "repair", "target"}
    assert error["code"] == code
    assert all(error[key] for key in ("location", "message", "repair"))
    return error


def _schema(spec: Document, name: str, payload: object) -> None:
    schema = {"$ref": f"#/components/schemas/{name}", "components": spec["components"]}
    Draft202012Validator(schema).validate(payload)


def _assert_frame_pages(
    request: Request, spec: Document, ids: Mapping[str, str], report: Document
) -> None:
    path = _path(ids)
    first = _ok(request(path + "?limit=2"))
    _schema(spec, "FramePageReport", first)
    _schema(spec, "FrameRead", first)
    assert first["kind"] == "analysis_frame_page"
    for key in ("ref", "description", "committed_at", "schema", "lineage", "source_reads"):
        assert first[key] == report[key]
    assert first["data"]["layout"] == report["data"]["layout"]
    assert first["data"]["rows"] == report["data"]["rows"][:2]
    assert first["data"]["total_count"] == report["data"]["row_count"] == 3
    assert first["data"]["row_count"] == 2 and first["data"]["has_more"] is True
    assert "periods" not in first
    rest = _ok(
        request(path + "?" + urlencode({"limit": 2, "cursor": first["data"]["next_cursor"]}))
    )
    assert rest["data"]["rows"] == report["data"]["rows"][2:]
    assert rest["data"]["has_more"] is False and rest["data"]["next_cursor"] is None
    for slot, values in report["data"]["coordinates"].items():
        assert first["data"]["coordinates"][slot] + rest["data"]["coordinates"][slot] == values
    # A cursor is bound to its exact Frame and page size.
    _error(
        request(path + "?" + urlencode({"limit": 1, "cursor": first["data"]["next_cursor"]})),
        409,
        "invalid_cursor",
    )
    _error(
        request(_path(ids, "unit_id") + "?" + urlencode({"cursor": first["data"]["next_cursor"]})),
        409,
        "invalid_cursor",
    )
    # Omitting both parameters keeps the complete publication read unchanged.
    assert _ok(request(path)) == report
    assert _ok(request(path + "?limit=20"))["data"]["rows"] == report["data"]["rows"]
    large_page = _ok(request(_path(ids, "large_id") + "?limit=100"))
    assert large_page["data"]["row_count"] == 100
    assert large_page["data"]["total_count"] == 10_001


def test_complete_reports_restart_and_budget(tmp_path: Path) -> None:
    ids = _produce(tmp_path, "--extended")
    path = _path(ids)
    with server(tmp_path, "--max-response-mib", "1") as request:
        report = _ok(request(path))
        assert report["ref"] == {
            "schema": "marivo.frame_ref/v2",
            "store_id": ids["store_id"],
            "session_id": ids["session_id"],
            "artifact_id": ids["artifact_id"],
        }
        assert report["description"] == "service fixture"
        assert report["data"]["rows"][1][-1] is True and report["data"]["rows"][1][1] is None
        assert report["data"]["rows"][2][-1] is False and report["data"]["rows"][2][1] is None
        assert report["data"]["row_count"] == 3
        # Arrow's valid minimum nanosecond timestamp must not become pandas NaT/null.
        assert report["schema"]["values"]["event_time"]["nullable"] is False
        assert report["data"]["rows"][2][2] == "1677-09-21T00:12:43.145224192+00:00"
        assert report["periods"] == []
        spec = _ok(request("/v2/openapi.json"))
        _schema(spec, "Info", _ok(request("/v2/info")))
        assert set(spec["paths"]) == {
            "/v2/info",
            "/v2/openapi.json",
            "/v2/help",
            "/v2/semantic/objects/batch",
            "/v2/sessions",
            "/v2/sessions/{session_id}/frames",
            "/v2/stores/{store_id}/sessions/{session_id}/frames/{artifact_id}",
            "/v2/dataframes/{result_id}",
            "/v2/semantic/objects",
            "/v2/semantic/objects/{id}",
            "/v2/semantic/objects/{id}/related",
            "/v2/semantic/objects/{id}/datasource-properties",
            "/v2/semantic/reload",
        }
        assert spec["paths"]["/v2/stores/{store_id}/sessions/{session_id}/frames/{artifact_id}"][
            "get"
        ]["parameters"] == [
            {"name": "store_id", "in": "path", "required": True, "schema": {"type": "string"}},
            {"name": "session_id", "in": "path", "required": True, "schema": {"type": "string"}},
            {"name": "artifact_id", "in": "path", "required": True, "schema": {"type": "string"}},
            {
                "name": "limit",
                "in": "query",
                "required": False,
                "schema": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
            {
                "name": "cursor",
                "in": "query",
                "required": False,
                "schema": {"type": "string", "minLength": 1, "maxLength": 16384},
            },
        ]
        _schema(spec, "FrameReport", report)
        _schema(spec, "FrameRead", report)
        _error(request("/v2/openapi.json", bearer=None), 401, "unauthorized")
        for suffix, status, code in (
            ("?limit=0", 400, "invalid_parameter"),
            ("?limit=101", 400, "invalid_parameter"),
            ("?cursor=not-ours", 409, "invalid_cursor"),
            ("?include=rows", 400, "invalid_parameter"),
            ("/data", 404, "not_found"),
            ("/periods", 404, "not_found"),
        ):
            _error(request(path + suffix), status, code)

        sessions = _ok(request("/v2/sessions"))
        assert sessions["items"][0]["session_id"] == ids["session_id"]
        assert sessions["items"][0]["artifact_count"] == len(ids) - 2
        _schema(spec, "SessionDirectory", sessions)
        frames = f"/v2/sessions/{ids['session_id']}/frames"
        page = _ok(request(frames + "?limit=1"))
        _schema(spec, "FrameDirectory", page)
        assert page["items"][0]["ref"]["artifact_id"] == ids["paired_id"]
        assert (
            _ok(request(frames + "?" + urlencode({"limit": 1, "cursor": page["next_cursor"]})))[
                "items"
            ][0]["ref"]["artifact_id"]
            == ids["compare_id"]
        )
        _error(
            request(frames + "?" + urlencode({"limit": 2, "cursor": page["next_cursor"]})),
            409,
            "invalid_cursor",
        )

        _assert_frame_pages(request, spec, ids, report)

        oversized = request(_path(ids, "large_id"))
        error = _error(oversized, 413, "response_too_large")
        assert error["code"] == "response_too_large"
        _schema(spec, "Error413", oversized[2])
        for key, count in (("empty_id", 0), ("unit_id", 1), ("empty_time_id", 0)):
            value = _ok(request(_path(ids, key)))
            _schema(spec, "FrameReport", value)
            assert value["data"]["row_count"] == count
            assert value["data"]["rows"] == ([[]] if count else [])
            if key == "empty_time_id":
                assert [item["ordinal"] for item in value["periods"][0]["items"]] == [0, 1]
        comparison = _ok(request(_path(ids, "compare_id")))
        _schema(spec, "FrameReport", comparison)
        matched, absent = (
            comparison["periods"][1]["items"][0],
            comparison["periods"][1]["items"][-1],
        )
        assert matched["current"]["key"] == matched["baseline"]["key"]
        assert absent["current"]["key"] == [
            {
                "dtype": {"kind": "timestamp", "unit": "us", "timezone": "UTC"},
                "value": "2000-01-04T00:00:00+00:00",
            }
        ]
        assert absent["baseline"] is None and absent["absent_reason"] == "unmatched"
        paired = _ok(request(_path(ids, "paired_id")))
        _schema(spec, "FrameReport", paired)
        assert paired["periods"][0]["items"][-1]["right"] is None
        collision = _ok(request(_path(ids, "collision_id")))
        _schema(spec, "FrameReport", collision)
        assert [item["name"] for item in collision["schema"]["layout"]] == [
            "region",
            "region",
            "region",
            "region__2",
        ]
        assert [item["name"] for item in collision["data"]["layout"]] == [
            "region__3",
            "region__4",
            "region",
            "region__2",
        ]
        assert collision["data"]["rows"] == [[["CN", "7"], "SH", "4", "5"]]
        assert collision["data"]["coordinates"] == {
            "country": ["CN"],
            "region_id": ["7"],
            "shipping": ["SH"],
        }

    with server(tmp_path) as request:
        assert _ok(request(path)) == report
        assert _ok(request(_path(ids, "collision_id"))) == collision
        status, headers, large = request(_path(ids, "large_id"))
        assert status == 200 and large is not None
        assert 1024 * 1024 < int(headers["content-length"]) < 128 * 1024 * 1024
        items = large["periods"][0]["items"]
        assert len(items) == len(large["data"]["rows"]) == large["data"]["row_count"] == 10_001
        assert items[-1]["ordinal"] == 10_000
        day = (date(2000, 1, 1) + timedelta(days=10_000)).isoformat()
        assert items[-1]["key"][0]["value"] == day + "T00:00:00+00:00"
        assert large["data"]["rows"][-1] == [
            day + "T00:00:00+00:00",
            {"dtype": {"kind": "string"}, "value": day},
            "10000",
        ]

    with server(tmp_path, token="replacement-token") as request:
        _error(request(path, bearer=_TOKEN), 401, "unauthorized")
        assert _ok(request(path)) == report


def _models(root: Path, text: str, *, bad: bool = False, slow: bool = False) -> None:
    sales = root / "models" / "semantic" / "sales"
    datasources = root / "models" / "datasources"
    sales.mkdir(parents=True, exist_ok=True)
    datasources.mkdir(parents=True, exist_ok=True)
    (root / "marivo.toml").write_text('[project]\nname = "service-test"\n')
    (datasources / "warehouse.py").write_text(
        "import marivo.datasource as md\n"
        "md.duckdb(name='warehouse', path='private-storage-name.duckdb')\n"
    )
    (sales / "_domain.py").write_text(
        "import marivo.semantic as ms\nms.domain(name='sales', owner='Finance')\n"
    )
    events = sales / "events.py"
    events.write_text(
        "def broken(:\n"
        if bad
        else (
            ("import time\ntime.sleep(6)\n" if slow else "")
            + "import os\n"
            + "import marivo.datasource as md\nimport marivo.semantic as ms\n"
            + "os.write(1, b'ordinary model output')\n"
            + "warehouse = ms.ref.datasource('warehouse')\n"
            + "events = ms.entity(name='events', datasource=warehouse, "
            + "source=md.json('https://data.example.test/events?secret=private-source-token', "
            + "columns={'amount': 'amount', 'created': 'created'}), "
            + "default_time=ms.ref.time_dimension('sales.events.created'))\n"
            + "created = ms.time_dimension_column(name='created', entity=events, column='created')\n"
            + "amount = ms.measure_column(name='amount', entity=events, column='amount', "
            + f"additivity=ms.additive_all(), unit='USD', ai_context=ms.ai_context(business_definition={text!r}))\n"
            + "@ms.metric(ai_context=ms.ai_context(business_definition='Settled proceeds'))\n"
            + "def total():\n    return amount.sum()\n"
            + "@ms.metric(ai_context=ms.ai_context(aliases=['All event revenue', 'sales.total']))\n"
            + "def all_amount():\n    return amount.sum(time=None)\n"
        )
    )


# Keep model preparation and encoding offline while exercising the real CLI, Catalog and ranking.
_GRANITE_SETUP = """
import runpy
from pathlib import Path
import numpy as np
from marivo.server import command, granite_model, granite_search

find_spec = command.find_spec
command.find_spec = lambda name: object() if name in ("onnxruntime", "tokenizers") else find_spec(name)

def prepare_managed_model():
    model = Path(managed_model_path)
    model.parent.mkdir(exist_ok=True)
    model.write_bytes(b"managed model")
    model.with_name("tokenizer.json").write_text("{}", encoding="utf-8")
    return model

granite_model.prepare_granite_model = prepare_managed_model

class Encoder:
    dimensions = 384

    def __init__(self, path, *, asset_fingerprint=None):
        self.failure = path.with_name("fail-index")
        self.model_fingerprint = asset_fingerprint

    def encode_texts(self, texts):
        result = np.zeros((len(texts), 384), dtype=np.float32)
        for row, text in enumerate(texts):
            if text.startswith("id: ") and self.failure.exists():
                raise ValueError("index build failure witness")
            if text.startswith("id: metric:sales.total\\n"):
                result[row, 0] = 0.9
                result[row, 1] = 0.19 ** 0.5
            elif text == "money received" or text.startswith("id: dimension:sales.events.category_"):
                result[row, 0] = 1
            elif text == "trip distance":
                # Cosine scores are 0.864 for total and about 0.722 for all_amount.
                result[row, 0] = 0.96
                result[row, 3] = 0.28
            elif text.startswith("id: metric:sales.all_amount\\n"):
                result[row, 0] = 0.5
                result[row, 3] = 0.75 ** 0.5
            elif text in ("sales.total", "metric:sales.total"):
                result[row, 3] = 1
            elif "private-source-token" in text:
                result[row, 5] = 1
            elif text == "after" or (
                text.startswith("id: measure:sales.events.amount\\n")
                and "\\nbusiness_definition: after" in text
            ):
                result[row, 6] = 1
            else:
                result[row, 4 if text.startswith("id: ") else 2] = 1
        return result

granite_search.GraniteEncoder = Encoder
granite_search.version = lambda name: "test-runtime"
"""


def _ready_search(request: Request) -> Document:
    deadline = monotonic() + 20
    info = _ok(request("/v2/info"))
    while info["catalog"]["search"]["state"] == "building" and monotonic() < deadline:
        sleep(0.05)
        info = _ok(request("/v2/info"))
    catalog: object = info["catalog"]
    assert isinstance(catalog, dict)
    search = catalog["search"]
    assert search["state"] == "ready"
    assert search["mode"] == "vector"
    assert search["index_build_ms"] >= 0
    _schema(_ok(request("/v2/openapi.json")), "Info", info)
    return catalog


def _search_ids(request: Request, query: str, kind: str = "metric") -> list[str]:
    url = "/v2/semantic/objects?" + urlencode({"query": query, "kind": kind})
    return [item["id"] for item in _ok(request(url))["items"]]


def test_managed_vector_search_prewarms_http_catalog(tmp_path: Path) -> None:
    _models(tmp_path, "Event amount")
    cache = tmp_path / "matrix-cache"
    with server(tmp_path, "--experimental-granite-cache-dir", str(cache)) as request:
        _ready_search(request)
        assert _search_ids(request, "money received") == ["metric:sales.total"]
        assert len(list(cache.glob("*.npz"))) == 1
    assert (tmp_path / _MANAGED_MODEL_DIR / "model.onnx").is_file()


def test_granite_search_is_vector_only_and_paginates_one_snapshot(tmp_path: Path) -> None:
    _models(tmp_path, "before")
    with server(tmp_path) as request:
        _ready_search(request)
        assert _search_ids(request, "All event revenue") == []
        assert _search_ids(request, "money received") == ["metric:sales.total"]
        assert _search_ids(request, "money received", "entity") == []
        assert _search_ids(request, "private-source-token", "entity") == []
        assert _search_ids(request, "metric:sales.total") == [
            "metric:sales.total",
            "metric:sales.all_amount",
        ]

        objects = "/v2/semantic/objects"
        trip_query = objects + "?kind=metric&query=trip%20distance"
        default = _ok(request(trip_query))
        stricter = _ok(request(trip_query + "&min_similarity=0.75"))
        assert [item["id"] for item in default["items"]] == [
            "metric:sales.total",
            "metric:sales.all_amount",
        ]
        assert [item["id"] for item in stricter["items"]] == ["metric:sales.total"]
        wider = _ok(request(objects + "?query=money+received&kind=metric&min_similarity=0.5"))
        assert [item["id"] for item in wider["items"]] == [
            "metric:sales.total",
            "metric:sales.all_amount",
        ]
        for suffix in (
            "?min_similarity=0.5",
            "?query=amount&min_similarity=nan",
            "?query=amount&min_similarity=-0.01",
            "?query=amount&min_similarity=1.01",
        ):
            error = _error(request(objects + suffix), 400, "invalid_parameter")
            assert error["location"] == "min_similarity"

        search = {"query": "sales.total", "kind": "metric", "domain": "sales", "limit": 1}
        search_url = objects + "?" + urlencode(search)
        ranked = _ok(request(search_url))
        spec = _ok(request("/v2/openapi.json"))
        _schema(spec, "ObjectDirectory", ranked)
        threshold = next(
            parameter
            for parameter in spec["paths"][objects]["get"]["parameters"]
            if parameter["name"] == "min_similarity"
        )
        assert threshold["schema"]["default"] == 0.6
        # The exact path outranks an object with a strictly higher vector score.
        assert [item["id"] for item in ranked["items"]] == ["metric:sales.total"]
        assert ranked["has_more"] is True
        continuation_params = {**search, "cursor": ranked["next_cursor"]}
        next_ranked = _ok(request(objects + "?" + urlencode(continuation_params)))
        assert [item["id"] for item in next_ranked["items"]] == ["metric:sales.all_amount"]
        assert next_ranked["has_more"] is False and next_ranked["next_cursor"] is None
        trimmed = {**continuation_params, "query": " sales.total "}
        assert _ok(request(objects + "?" + urlencode(trimmed))) == next_ranked
        for changed in (
            {**continuation_params, "query": "sales total"},
            {**continuation_params, "min_similarity": 0.5},
            {**continuation_params, "limit": 2},
            {key: value for key, value in continuation_params.items() if key != "kind"},
            {key: value for key, value in continuation_params.items() if key != "domain"},
        ):
            _error(request(objects + "?" + urlencode(changed)), 409, "invalid_cursor")

        longest_query = "\uff58" * 512
        assert _ok(request(objects + "?" + urlencode({"query": longest_query})))["items"] == []
        for query in ("", "  ", longest_query + "x"):
            error = _error(
                request(objects + "?" + urlencode({"query": query})), 400, "invalid_parameter"
            )
            assert error["location"] == "query"

        assert _search_ids(request, "after", "measure") == []
        _models(tmp_path, "after")
        _ok(request("/v2/semantic/reload", method="POST"))
        assert _search_ids(request, "after", "measure") == ["measure:sales.events.amount"]
        _error(request(objects + "?" + urlencode(continuation_params)), 409, "invalid_cursor")
        assert _ok(request(search_url))["items"] == ranked["items"]
        assert not (tmp_path / ".marivo/semantic/search").exists()


def test_object_search_filters_before_the_vector_candidate_window(tmp_path: Path) -> None:
    _models(tmp_path, "Event amount")
    model = tmp_path / "models/semantic/sales/events.py"
    with model.open("a", encoding="utf-8") as stream:
        for index in range(31):
            stream.write(
                f"ms.dimension_column(name='category_{index}', entity=events, column='amount')\n"
            )

    url = "/v2/semantic/objects?query=money+received&limit=100"
    with server(tmp_path) as request:
        page = _ok(request(url))
        assert len(page["items"]) == 30
        assert {item["kind"] for item in page["items"]} == {"dimension"}
        assert page["next_cursor"] is None
        filtered = _ok(request(url + "&kind=metric"))
        assert [item["id"] for item in filtered["items"]] == ["metric:sales.total"]
        assert _ok(request(url + "&domain=missing"))["items"] == []


def _record_document_encodings(trace: Path) -> str:
    return f"""
import json

original_encode = Encoder.encode_texts

def record_documents(self, texts):
    documents = [text for text in texts if text.startswith("id: ")]
    if documents:
        with Path({str(trace)!r}).open("a", encoding="utf-8") as stream:
            stream.writelines(json.dumps(document) + "\\n" for document in documents)
    return original_encode(self, texts)

Encoder.encode_texts = record_documents
"""


def test_granite_reload_encodes_only_new_or_changed_documents(tmp_path: Path) -> None:
    _models(tmp_path, "before")
    model = tmp_path / "models/semantic/sales/events.py"
    trace = tmp_path / "encoded-documents.jsonl"
    with server(tmp_path, setup=_record_document_encodings(trace)) as request:
        _ready_search(request)
        assert _search_ids(request, "after", "measure") == []
        trace.write_text("", encoding="utf-8")

        with model.open("a", encoding="utf-8") as stream:
            stream.write("# The search text stays the same.\n")
        _ok(request("/v2/semantic/reload", method="POST"))
        assert trace.read_text(encoding="utf-8") == ""

        _models(tmp_path, "after")
        with model.open("a", encoding="utf-8") as stream:
            stream.write(
                "ms.dimension_column(name='category_new', entity=events, column='amount')\n"
            )
        _ok(request("/v2/semantic/reload", method="POST"))
        assert sorted(
            json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()
        ) == [
            "id: dimension:sales.events.category_new\npath: sales.events.category_new\nname: category_new",
            "id: measure:sales.events.amount\npath: sales.events.amount\nname: amount\nbusiness_definition: after",
        ]
        assert _search_ids(request, "money received", "dimension") == [
            "dimension:sales.events.category_new"
        ]
        assert _search_ids(request, "money received") == ["metric:sales.total"]
        assert _search_ids(request, "after", "measure") == ["measure:sales.events.amount"]

        trace.write_text("", encoding="utf-8")
        _models(tmp_path, "after")
        _ok(request("/v2/semantic/reload", method="POST"))
        assert trace.read_text(encoding="utf-8") == ""
        assert _search_ids(request, "money received", "dimension") == []
        assert _search_ids(request, "money received") == ["metric:sales.total"]
        assert _search_ids(request, "after", "measure") == ["measure:sales.events.amount"]


def test_failed_granite_rebuild_retains_vector_search(tmp_path: Path) -> None:
    _models(tmp_path, "Event amount")
    with server(tmp_path) as request:
        catalog = _ready_search(request)
        assert _search_ids(request, "money received") == ["metric:sales.total"]
        search = {"query": "sales.total", "kind": "metric", "limit": 1}
        objects = "/v2/semantic/objects?"
        first = _ok(request(objects + urlencode(search)))
        _models(tmp_path, "after")
        fail_index = tmp_path / _MANAGED_MODEL_DIR / "fail-index"
        fail_index.touch()
        failure = _error(request("/v2/semantic/reload", method="POST"), 422, "catalog_load_failed")
        assert failure["location"] == "catalog.search"
        assert _ok(request("/v2/info"))["catalog"] == catalog
        assert _search_ids(request, "money received") == ["metric:sales.total"]
        assert _search_ids(request, "after", "measure") == []
        continued = _ok(request(objects + urlencode({**search, "cursor": first["next_cursor"]})))
        assert [item["id"] for item in continued["items"]] == ["metric:sales.all_amount"]
        fail_index.unlink()
        _ok(request("/v2/semantic/reload", method="POST"))
        assert _search_ids(request, "after", "measure") == ["measure:sales.events.amount"]


def test_granite_cache_reuses_document_vectors_across_service_processes(tmp_path: Path) -> None:
    _models(tmp_path, "before")
    events = tmp_path / "models/semantic/sales/events.py"
    with events.open("a", encoding="utf-8") as stream:
        stream.write(
            "ms.dimension_column(name='category_legacy', entity=events, column='amount')\n"
        )
    model = tmp_path / "model.onnx"
    model.write_bytes(b"model fingerprint witness")
    model.with_name("tokenizer.json").write_text("{}", encoding="utf-8")
    args = (
        "--experimental-granite-model",
        str(model),
        "--experimental-granite-cache-dir",
        str(tmp_path / "index-cache"),
    )
    trace = tmp_path / "encoded-documents.jsonl"
    setup = _record_document_encodings(trace)
    with server(tmp_path, *args, setup=setup) as request:
        _ready_search(request)
        assert _search_ids(request, "money received", "dimension") == [
            "dimension:sales.events.category_legacy"
        ]
        assert _search_ids(request, "money received") == ["metric:sales.total"]
        assert _search_ids(request, "after", "measure") == []

    # Replace the old dimension and update the measure while the service is stopped.
    _models(tmp_path, "after")
    with events.open("a", encoding="utf-8") as stream:
        stream.write(
            "ms.dimension_column(name='category_revenue', entity=events, column='amount')\n"
        )
    trace.write_text("", encoding="utf-8")
    with server(tmp_path, *args, setup=setup) as request:
        _ready_search(request)
        assert sorted(
            json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()
        ) == [
            "id: dimension:sales.events.category_revenue\n"
            "path: sales.events.category_revenue\nname: category_revenue",
            "id: measure:sales.events.amount\npath: sales.events.amount\n"
            "name: amount\nbusiness_definition: after",
        ]
        assert _search_ids(request, "money received", "dimension") == [
            "dimension:sales.events.category_revenue"
        ]
        _error(
            request("/v2/semantic/objects/dimension%3Asales.events.category_legacy"),
            404,
            "not_found",
        )
        assert _search_ids(request, "after", "measure") == ["measure:sales.events.amount"]
        assert _search_ids(request, "money received") == ["metric:sales.total"]

    # The restarted service can query vectors persisted by the preceding process.
    trace.write_text("", encoding="utf-8")
    (tmp_path / "fail-index").touch()
    with server(tmp_path, *args, setup=setup) as request:
        _ready_search(request)
        assert trace.read_text(encoding="utf-8") == ""
        assert _search_ids(request, "money received") == ["metric:sales.total"]
        assert _search_ids(request, "money received", "dimension") == [
            "dimension:sales.events.category_revenue"
        ]
        assert _search_ids(request, "after", "measure") == ["measure:sales.events.amount"]
        _models(tmp_path, "Updated event amount")
        failure = _error(request("/v2/semantic/reload", method="POST"), 422, "catalog_load_failed")
        assert failure["location"] == "catalog.search"
        assert _search_ids(request, "money received") == ["metric:sales.total"]
    assert not (tmp_path / _MANAGED_MODEL_DIR).exists()


def _assert_catalog_detail_routes(request: Request, spec: Document, endpoint: str) -> None:
    detail = _ok(request(endpoint))
    _schema(spec, "SemanticObject", detail)
    assert detail["business_definition"] == "before"
    assert detail["definition"]["unit"] == "USD"
    assert detail["provenance"]["source_file"] == "models/semantic/sales/events.py"
    assert set(detail) == {
        "id",
        "kind",
        "path",
        "name",
        "domain",
        "business_definition",
        "definition",
        "provenance",
    }
    related = _ok(request(endpoint + "/related?relation=dependencies"))
    _schema(spec, "RelatedDirectory", related)
    assert "entity:sales.events" in {item["id"] for item in related["items"]}
    dependents = _ok(request(endpoint + "/related?relation=dependents"))
    assert {item["id"] for item in dependents["items"]} == {
        "metric:sales.all_amount",
        "metric:sales.total",
    }
    entity = _ok(request("/v2/semantic/objects/entity%3Asales.events"))
    _schema(spec, "SemanticObject", entity)
    assert entity["definition"]["source"] == {"kind": "json"}
    assert entity["definition"]["default_time"] == "time_dimension:sales.events.created"
    assert "private-source-token" not in json.dumps(entity)
    metric = _ok(request("/v2/semantic/objects/metric%3Asales.total"))
    _schema(spec, "SemanticObject", metric)
    assert metric["definition"]["formula"] == "amount.sum(time=created)"
    assert "sum of `amount`" in metric["definition"]["explanation"]
    (binding,) = metric["definition"]["time_bindings"]
    assert binding["source"] == "entity_default"
    assert binding["field"] == "time_dimension:sales.events.created"
    assert binding["anchor"] is None
    independent = _ok(request("/v2/semantic/objects/metric%3Asales.all_amount"))
    _schema(spec, "SemanticObject", independent)
    (no_time,) = independent["definition"]["time_bindings"]
    assert no_time["source"] == "none" and no_time["reason"] == "explicit_none"
    datasource = _ok(request("/v2/semantic/objects/datasource%3Awarehouse"))
    _schema(spec, "SemanticObject", datasource)
    assert datasource["definition"]["backend_type"] == "duckdb"
    assert "private-storage-name" not in json.dumps(datasource)
    _error(request(endpoint + "?as_of=yesterday"), 400, "invalid_parameter")
    for suffix in ("?kind=invalid", "?domain=", "?limit=0", "?kind=metric&kind=entity"):
        _error(request("/v2/semantic/objects" + suffix), 400, "invalid_parameter")
    _error(request(endpoint + "/related"), 400, "invalid_parameter")
    _error(request(endpoint + "/related?relation=invalid"), 400, "invalid_parameter")
    _error(request("/v2/semantic/objects/not-an-id"), 400, "invalid_parameter")
    _error(request("/v2/semantic/objects/metric%3Asales.missing"), 404, "not_found")
    _error(request("/v2/semantic/reload"), 405, "method_not_allowed")
    _error(request("/v2/semantic/reload", method="POST", body=b"{}"), 400, "invalid_parameter")
    _error(request("/v2/semantic/objects", bearer=None), 401, "unauthorized")


def test_current_catalog_reload_isolated_from_saved_report(tmp_path: Path) -> None:
    ids = _produce(tmp_path)
    _models(tmp_path, "before", bad=True)
    with server(tmp_path, "--max-response-mib", "1") as request:
        report = _ok(request(_path(ids)))
        _error(request("/v2/semantic/objects?query=Settled+proceeds"), 422, "catalog_load_failed")
        _error(request("/v2/semantic/objects"), 422, "catalog_load_failed")
        assert _ok(request("/v2/info"))["catalog"] == {
            "loaded": False,
            "loaded_at": None,
            "search": {"mode": "vector", "state": "failed", "index_build_ms": None},
            "version": None,
        }
        assert _ok(request(_path(ids))) == report
        _models(tmp_path, "before")
        _ok(request("/v2/semantic/reload", method="POST"))
        spec = _ok(request("/v2/openapi.json"))
        objects = "/v2/semantic/objects"
        (query_parameter,) = [
            parameter
            for parameter in spec["paths"][objects]["get"]["parameters"]
            if parameter["name"] == "query"
        ]
        assert query_parameter["in"] == "query" and query_parameter["required"] is False
        assert query_parameter["schema"]["type"] == "string"
        assert query_parameter["schema"]["maxLength"] == 512
        schemas = spec["components"]["schemas"]
        assert "MetricContributionClockBinding" in schemas
        assert "MetricNoContributionClockBinding" in schemas
        assert "MetricTimeFieldBinding" not in schemas
        assert "MetricNoTimeBinding" not in schemas
        first = _ok(request("/v2/semantic/objects?limit=1"))
        _schema(spec, "ObjectDirectory", first)
        assert "sales" in first["domains"] and "measure" in first["kinds"]
        continuation = "/v2/semantic/objects?" + urlencode(
            {"limit": 1, "cursor": first["next_cursor"]}
        )
        assert _ok(request(continuation))["items"][0]["id"] != first["items"][0]["id"]
        metrics = _ok(request("/v2/semantic/objects?kind=metric&domain=sales&limit=1"))
        assert [item["id"] for item in metrics["items"]] == ["metric:sales.all_amount"]
        next_metrics = _ok(
            request(
                "/v2/semantic/objects?"
                + urlencode(
                    {
                        "kind": "metric",
                        "domain": "sales",
                        "limit": 1,
                        "cursor": metrics["next_cursor"],
                    }
                )
            )
        )
        assert [item["id"] for item in next_metrics["items"]] == ["metric:sales.total"]
        assert next_metrics["next_cursor"] is None
        assert _ok(request("/v2/semantic/objects?domain=missing"))["items"] == []
        _error(
            request(
                "/v2/semantic/objects?" + urlencode({"limit": 1, "cursor": metrics["next_cursor"]})
            ),
            409,
            "invalid_cursor",
        )

        endpoint = "/v2/semantic/objects/measure%3Asales.events.amount"
        _assert_catalog_detail_routes(request, spec, endpoint)

        _models(tmp_path, "after")
        reload = _ok(request("/v2/semantic/reload", method="POST"))
        _schema(spec, "Reload", reload)
        assert reload["object_count"] == 8
        assert _ok(request(endpoint))["business_definition"] == "after"
        _error(request(continuation), 409, "invalid_cursor")
        properties_endpoint = "/v2/semantic/objects/datasource%3Awarehouse/datasource-properties"
        properties_before_failure = _ok(request(properties_endpoint))
        _models(tmp_path, "x" * (1024 * 1024))
        _error(request("/v2/semantic/reload", method="POST"), 413, "response_too_large")
        assert _ok(request(endpoint))["business_definition"] == "after"
        assert _ok(request(properties_endpoint)) == properties_before_failure
        _models(tmp_path, "bad", bad=True)
        _error(request("/v2/semantic/reload", method="POST"), 422, "catalog_load_failed")
        assert _ok(request("/v2/info"))["catalog"]["loaded_at"] == reload["loaded_at"]
        assert _ok(request(endpoint))["business_definition"] == "after"
        assert _ok(request(_path(ids))) == report


def test_datasource_properties_are_authenticated_snapshot_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MARIVO_CREDENTIAL_RESOLVER", "missing_process_credentials:resolver")
    monkeypatch.setenv("PRIVATE_USER", "resolved-user-value")
    _models(tmp_path, "before")
    datasource = tmp_path / "models/datasources/warehouse.py"
    remote_model = tmp_path / "models/datasources/remote.py"
    remote_model.write_text(
        "import marivo.datasource as md\n"
        "md.trino(name='remote', host='coordinator.example', port=8080, "
        "catalog='hive', source='client', client_tags=['standby'], "
        "user=md.env('PRIVATE_USER'), auth=md.env('vault:warehouse/trino'), "
        "session_properties={'password':'hidden-value'})\n"
        "md.duckdb(name='files', secrets=[md.http_bearer_secret("
        "scope='https://media.example/', token=md.env('MEDIA_TOKEN'))])\n"
    )
    endpoint = "/v2/semantic/objects/datasource%3Awarehouse/datasource-properties"
    remote = "/v2/semantic/objects/datasource%3Aremote"
    remote_properties = remote + "/datasource-properties"
    with server(tmp_path) as request:
        _error(request(remote_properties, bearer=None), 401, "unauthorized")
        spec = _ok(request("/v2/openapi.json"))
        before = _ok(request(endpoint))
        _schema(spec, "DatasourceProperties", before)
        assert before["properties"]["path"] == "private-storage-name.duckdb"
        assert before["env_refs"] == {}
        detail = _ok(request("/v2/semantic/objects/datasource%3Awarehouse"))
        assert "private-storage-name" not in json.dumps(detail)
        properties = _ok(request(remote_properties))
        _schema(spec, "DatasourceProperties", properties)
        assert properties["properties"]["host"] == "coordinator.example"
        assert properties["properties"]["client_tags"] == ["standby"]
        assert properties["env_refs"] == {"user": "PRIVATE_USER", "auth": "vault:warehouse/trino"}
        assert properties["has_omitted_fields"] is True
        assert "hidden-value" not in json.dumps(properties)
        assert "resolved-user-value" not in json.dumps(properties)
        detail = _ok(request(remote))
        _schema(spec, "SemanticObject", detail)
        assert "env_refs" not in detail["definition"]
        assert "PRIVATE_USER" not in json.dumps(detail)
        files = _ok(request("/v2/semantic/objects/datasource%3Afiles/datasource-properties"))
        _schema(spec, "DatasourceProperties", files)
        assert files["env_refs"] == {"http@https://media.example/.token": "MEDIA_TOKEN"}
        _error(
            request("/v2/semantic/objects/metric%3Asales.total/datasource-properties"),
            404,
            "not_found",
        )
        _error(
            request("/v2/semantic/objects/datasource%3Amissing/datasource-properties"),
            404,
            "not_found",
        )
        _error(request(endpoint + "?unrecognized=1"), 400, "invalid_parameter")

        old_stat = datasource.stat()
        updated = datasource.read_text().replace("private-storage-name", "another-storage-name")
        assert len(updated) == old_stat.st_size
        datasource.write_text(updated)
        os.utime(datasource, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns))
        remote_model.write_text(remote_model.read_text().replace("PRIVATE_USER", "NEXT_USER"))
        assert _ok(request(endpoint)) == before
        assert _ok(request(remote_properties)) == properties
        _ok(request("/v2/semantic/reload", method="POST"))
        after = _ok(request(endpoint))
        assert after["properties"]["path"] == "another-storage-name.duckdb"
        assert _ok(request(remote_properties))["env_refs"] == {
            "user": "NEXT_USER",
            "auth": "vault:warehouse/trino",
        }
        datasource.write_text("def invalid(:\n")
        _error(request("/v2/semantic/reload", method="POST"), 422, "catalog_load_failed")
        assert _ok(request(endpoint)) == after


@pytest.mark.parametrize("initial_method", ["GET", "POST"])
def test_reload_rejects_active_load_then_reads_new_model(
    tmp_path: Path, initial_method: str
) -> None:
    _models(tmp_path, "before")
    events = tmp_path / "models/semantic/sales/events.py"
    ready, release = tmp_path / "ready", tmp_path / "release"

    def block_catalog_load() -> None:
        with events.open("a") as model:
            model.write(
                "\nfrom pathlib import Path\nimport time\n"
                f"Path({str(ready)!r}).touch()\n"
                f"while not Path({str(release)!r}).exists():\n    time.sleep(0.01)\n"
            )

    if initial_method == "GET":
        block_catalog_load()
    with server(tmp_path) as request, ThreadPoolExecutor(max_workers=1) as pool:
        if initial_method == "GET":
            initial_path = "/v2/semantic/objects"
        else:
            _ready_search(request)
            block_catalog_load()
            initial_path = "/v2/semantic/reload"
        pending = pool.submit(request, initial_path, method=initial_method)
        try:
            deadline = monotonic() + 20
            while not ready.exists():
                assert monotonic() < deadline, "Catalog worker did not reach the model barrier"
                sleep(0.01)
            if initial_method == "GET":
                info = _ok(request("/v2/info"))
                assert info["catalog"] == {
                    "loaded": False,
                    "loaded_at": None,
                    "search": {"mode": "vector", "state": "building", "index_build_ms": None},
                    "version": None,
                }
            _models(tmp_path, "after")
            reply = request("/v2/semantic/reload", method="POST")
            _error(reply, 409, "catalog_load_in_progress")
            _schema(_ok(request("/v2/openapi.json")), "Error409", reply[2])
        finally:
            release.touch()
        _ok(pending.result(timeout=30))
        endpoint = "/v2/semantic/objects/measure%3Asales.events.amount"
        assert _ok(request(endpoint))["business_definition"] == "before"
        _ok(request("/v2/semantic/reload", method="POST"))
        assert _ok(request(endpoint))["business_definition"] == "after"


def test_catalog_reads_current_source_despite_timestamp_valid_bytecode(tmp_path: Path) -> None:
    models = tmp_path / "models/semantic/sales"
    models.mkdir(parents=True)
    (tmp_path / "marivo.toml").write_text('[project]\nname = "fresh-catalog"\n')
    domain = models / "_domain.py"
    source = "import marivo.semantic as ms\nms.domain(name='sales', owner='First')\n"
    domain.write_text(source)
    stamp = domain.stat().st_mtime_ns
    cache_path = py_compile.compile(str(domain), doraise=True)
    assert cache_path is not None
    cached = Path(cache_path)
    original_cache = cached.read_bytes()
    domain.write_text(source.replace("First", "Other"))
    os.utime(domain, ns=(stamp, stamp))

    with server(tmp_path) as request:
        endpoint = "/v2/semantic/objects/domain%3Asales"
        assert _ok(request(endpoint))["definition"]["owner"] == "Other"
        domain.write_text(source.replace("First", "Third"))
        os.utime(domain, ns=(stamp, stamp))
        _ok(request("/v2/semantic/reload", method="POST"))
        assert _ok(request(endpoint))["definition"]["owner"] == "Third"
    assert cached.read_bytes() == original_cache


def test_missing_store_wrong_identity_and_corruption(tmp_path: Path) -> None:
    project = tmp_path / "producer"
    project.mkdir()
    ids = _produce(project)
    empty = tmp_path / "empty"
    empty.mkdir()
    with server(empty) as request:
        assert _ok(request("/v2/info"))["store_id"] is None
        assert _ok(request("/v2/sessions")) == {
            "items": [],
            "limit": 20,
            "has_more": False,
            "next_cursor": None,
        }
        _error(request(_path(ids)), 404, "not_found")
        assert not (empty / ".marivo").exists()
    store_path = MaterializationLayout(empty).store_db
    store_path.parent.mkdir(parents=True)
    with sqlite3.connect(store_path) as connection:
        connection.execute("PRAGMA user_version=27")
    connection.close()
    with server(empty) as request:
        _error(request(_path(ids)), 422, "unsupported_store_format")
    with server(project) as request:
        _error(request(_path({**ids, "artifact_id": "artifact_missing"})), 404, "not_found")
        store = SessionStore.open_existing(project)
        with store.read_transaction() as conn:
            artifact = manifest(store, conn, ids["artifact_id"])
        assert artifact is not None
        receipt_path = artifact.data.rows.receipt.project_relative_path
        file = next((project / receipt_path).rglob("*.parquet"))
        file.unlink()
        _error(request(_path(ids)), 422, "corrupt_artifact")
        assert not file.exists()
        assert _ok(request(_path(ids, "empty_id")))["data"]["rows"] == []


def test_tls_cors_and_cli_validation(tmp_path: Path) -> None:
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    context = ssl.create_default_context(cafile=str(cert))
    with server(
        tmp_path,
        "--ssl-certfile",
        str(cert),
        "--ssl-keyfile",
        str(key),
        "--allow-origin",
        _ORIGIN,
        context=context,
    ) as request:
        assert _ok(request("/v2/info"))["api_version"] == 2
        headers = {
            "Origin": _ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization, Content-Type",
        }
        status, cors, body = request(
            "/v2/semantic/reload", method="OPTIONS", bearer=None, headers=headers
        )
        assert status == 204 and body is None
        assert cors["access-control-allow-origin"] == _ORIGIN
        assert "access-control-allow-credentials" not in cors
        assert cors["access-control-allow-methods"] == "GET, POST, OPTIONS"
        assert cors["access-control-allow-headers"] == "Authorization, Content-Type"
        for override in (
            {"Origin": "https://other.example.test"},
            {"Access-Control-Request-Method": "DELETE"},
            {"Access-Control-Request-Headers": "X-Unknown"},
        ):
            _error(
                request("/v2/info", method="OPTIONS", bearer=None, headers={**headers, **override}),
                403,
                "origin_not_allowed",
            )
        failure = request(
            "/v2/semantic/reload", method="POST", bearer="wrong", headers={"Origin": _ORIGIN}
        )
        _error(failure, 401, "unauthorized")
        assert failure[1]["access-control-allow-origin"] == _ORIGIN
        assert failure[1]["vary"] == "Origin"

    no_token = {k: v for k, v in os.environ.items() if k != "MARIVO_API_TOKEN"}
    authorized = {**os.environ, "MARIVO_API_TOKEN": _TOKEN}
    for opts, env, error in (
        ([], no_token, "MARIVO_API_TOKEN"),
        (["--ssl-certfile", str(cert)], authorized, "--ssl-keyfile"),
        (
            ["--ssl-certfile", str(key), "--ssl-keyfile", str(key)],
            authorized,
            "PEM",
        ),
        (["--max-response-mib", "0"], no_token, "--max-response-mib"),
        (["--read-timeout-seconds", "-1"], no_token, "--read-timeout-seconds"),
        (["--experimental-search-mode", "lexical"], authorized, "--experimental-search-mode"),
        (["--vector-search"], authorized, "--vector-search"),
        (
            ["--allow-origin", "https://example.test/path"],
            authorized,
            "--allow-origin",
        ),
    ):
        failed = subprocess.run(
            _serve_command(tmp_path, *opts),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert failed.returncode != 0 and failed.stdout == "", failed.stderr
        assert _TOKEN not in failed.stderr
        assert error in failed.stderr.splitlines()[-1], failed.stderr


@pytest.mark.parametrize("runtime", ["onnxruntime", "tokenizers"])
def test_cli_checks_vector_runtime_before_preparing_model(tmp_path: Path, runtime: str) -> None:
    setup = f"command.find_spec = lambda name: None if name == {runtime!r} else object()"
    failed = subprocess.run(
        _serve_command(tmp_path, setup=setup),
        env={**os.environ, "MARIVO_API_TOKEN": _TOKEN},
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert failed.returncode != 0 and failed.stdout == "", failed.stderr
    assert "marivo[api]" in failed.stderr
    assert not (tmp_path / _MANAGED_MODEL_DIR).exists()


def test_read_timeout_covers_complete_report_and_catalog(tmp_path: Path) -> None:
    ids = _produce(tmp_path)
    _models(tmp_path, "slow", slow=True)
    script = """
from time import sleep
from marivo.analysis.materialization.graph_reading import FrameReader

original = FrameReader.range
def delayed(self, *args, **kwargs):
    sleep(3)
    return original(self, *args, **kwargs)
FrameReader.range = delayed
"""
    with server(tmp_path, "--read-timeout-seconds", "1", setup=script) as request:
        _error(request(_path(ids)), 503, "read_timeout")
        _error(request("/v2/semantic/objects"), 503, "read_timeout")
        _error(
            request("/v2/semantic/objects/datasource%3Awarehouse/datasource-properties"),
            503,
            "read_timeout",
        )
        assert _ok(request("/v2/info"))["catalog"] == {
            "loaded": False,
            "loaded_at": None,
            "search": {"mode": "vector", "state": "failed", "index_build_ms": None},
            "version": None,
        }
        assert len(_ok(request("/v2/sessions"))["items"]) == 1


def test_in_progress_publication_does_not_block_or_enter_committed_directory(
    tmp_path: Path,
) -> None:
    ids = _produce(tmp_path)
    script = """
import sys
from pathlib import Path
from marivo.analysis.materialization import terminal_publication
from marivo.analysis.materialization.frame_services import LocalFrameServices
from marivo.analysis.dsl.frame_reopening import reopen_frame
from marivo.analysis.materialization.admission import DatasetRuntime
from marivo.analysis.materialization.layout import MaterializationLayout
from marivo.analysis.materialization.store import SessionStore

root, session_id, artifact_id = sys.argv[1:]
local = LocalFrameServices(SessionStore.open_existing(Path(root)), session_id)
source = reopen_frame(local, artifact_id)
def hold(event):
    if event == "terminal_files_published":
        print("staged", flush=True)
        assert sys.stdin.readline() == "commit\\n"
terminal_publication._event = hold
print(source.compute().persist(description="next commit").artifact_id, flush=True)
"""
    with (
        server(tmp_path) as request,
        subprocess.Popen(
            [sys.executable, "-c", script, str(tmp_path), ids["session_id"], ids["artifact_id"]],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as producer,
    ):
        assert producer.stdout is not None
        try:
            assert select.select([producer.stdout], [], [], 20)[0]
            assert producer.stdout.readline().strip() == "staged"
            directory = f"/v2/sessions/{ids['session_id']}/frames"
            previous = _ok(request(directory))
            assert {item["ref"]["artifact_id"] for item in previous["items"]} == {
                ids["artifact_id"],
                ids["empty_id"],
            }
            report = _ok(request(_path(ids)))
            assert report["data"]["row_count"] == 3
            stdout, stderr = producer.communicate("commit\n", timeout=15)
            assert producer.returncode == 0, stderr
            new_id = stdout.strip()
            assert _ok(request(directory))["items"][0]["ref"]["artifact_id"] == new_id
            new = _ok(request(_path({**ids, "artifact_id": new_id})))
            assert new["data"] == report["data"] and new["description"] == "next commit"
        finally:
            if producer.poll() is None:
                producer.kill()


def test_read_report_with_missing_method_payload(tmp_path: Path) -> None:
    local = DatasetRuntime.create(tmp_path, "method", timezone="UTC").local
    saved = AnalysisFrame._from_memory(local, method_result(current=240, baseline=200)).persist()
    with local.store.read_transaction() as conn:
        artifact = manifest(local.store, conn, saved.artifact_id)
    assert artifact is not None
    directory = tmp_path / artifact.method_facts[0].payload.rows.receipt.project_relative_path
    file = next(directory.rglob("*.parquet"))
    file.unlink()
    with server(tmp_path) as request:
        report = _ok(
            request(
                _path(
                    {
                        "store_id": local.store.store_id,
                        "session_id": saved.session_id,
                        "artifact_id": saved.artifact_id,
                    }
                )
            )
        )
        fields = [item["name"] for item in report["data"]["layout"]]
        assert report["data"]["rows"][0][fields.index("contribution.q")] == "40"
        assert "method_facts" not in report
        assert not file.exists()


def test_plain_table_publication_and_retired_routes(tmp_path: Path) -> None:

    (tmp_path / "endpoints").mkdir()
    (tmp_path / "endpoints" / "bad.py").write_text("raise AssertionError('must not execute')")
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "bad.py").write_text("raise AssertionError('must not load')")
    ref = mv.persist_dataframe(pd.DataFrame({"orders": [9007199254740993]}), project_root=tmp_path)
    path = "/v2/dataframes/" + ref.result_id
    with server(tmp_path) as request:
        spec = _ok(request("/v2/openapi.json"))
        result = _ok(request(path))
        assert result["ref"] == ref.to_dict()
        assert result["data"]["rows"] == [["9007199254740993"]]
        assert "session_id" not in result
        assert _ok(request("/v2/info"))["store_id"] is None
        _schema(spec, "DataFrameReport", result)
        missing = _error(request("/v2/dataframes/df_" + "0" * 32), 404, "result_not_found")
        assert missing["target"] == "analysis.read_dataframe"
        assert (
            "result_read_failed"
            in spec["components"]["schemas"]["Error500"]["properties"]["error"]["properties"][
                "code"
            ]["enum"]
        )
        for retired in (
            "/v1/info",
            "/v2/data/sales/total",
            "/v2/data/sales/total/refresh",
        ):
            _error(request(retired), 404, "not_found")
            _error(request(retired, method="POST"), 404, "not_found")
        _error(request(path, method="POST"), 405, "method_not_allowed")
    assert not (tmp_path / ".marivo/analysis").exists()


def test_frame_wrong_store_is_rejected(tmp_path: Path) -> None:
    ids = _produce(tmp_path)
    with server(tmp_path) as request:
        _error(request(_path({**ids, "store_id": "store_other"})), 409, "invalid_result_reference")


def test_old_reference_against_replacement_store_reports_identity_conflict(tmp_path: Path) -> None:
    original = tmp_path / "original"
    replacement = tmp_path / "replacement"
    ids = _produce(original)
    other = _produce(replacement)
    assert ids["store_id"] != other["store_id"]
    assert ids["session_id"] != other["session_id"]
    with server(replacement) as request:
        _error(request(_path(ids)), 409, "invalid_result_reference")


def test_batch_details_match_single_reads_and_report_missing_items(tmp_path: Path) -> None:
    _models(tmp_path, "before")
    with server(tmp_path) as request:
        spec = _ok(request("/v2/openapi.json"))
        ids = [
            "metric:sales.total",
            "metric:sales.missing",
            "measure:sales.events.amount",
        ]
        batch_path = "/v2/semantic/objects/batch"
        json_headers = {"Content-Type": "application/json"}
        batch = _ok(
            request(
                batch_path,
                method="POST",
                headers=json_headers,
                body=json.dumps({"ids": ids}).encode(),
            )
        )
        _schema(spec, "ObjectBatch", batch)
        assert [item["id"] for item in batch["items"]] == ids
        assert [item["status"] for item in batch["items"]] == ["found", "not_found", "found"]
        for item in batch["items"]:
            if item["status"] == "found":
                single = _ok(request("/v2/semantic/objects/" + item["id"].replace(":", "%3A")))
                assert item["object"] == single
            else:
                assert item["repair"]
        for body in (
            b"",
            b"[]",
            b'{"ids": []}',
            b'{"ids": ["metric:sales.total", "metric:sales.total"]}',
            b'{"ids": ["not-an-id"]}',
            b'{"ids": ["metric:sales.total"], "extra": 1}',
            json.dumps({"ids": [f"metric:sales.m{index}" for index in range(17)]}).encode(),
        ):
            _error(
                request(batch_path, method="POST", headers=json_headers, body=body),
                400,
                "invalid_parameter",
            )
        _error(request(batch_path), 400, "invalid_parameter")
        _error(
            request(
                batch_path, method="POST", body=b'{"ids": ["metric:sales.total"]}', bearer=None
            ),
            401,
            "unauthorized",
        )


def test_batch_details_keep_the_one_mib_response_budget(tmp_path: Path) -> None:
    _models(tmp_path, "x" * (300 * 1024))
    with server(tmp_path) as request:
        single = json.dumps({"ids": ["measure:sales.events.amount"]}).encode()
        _ok(request("/v2/semantic/objects/batch", method="POST", body=single))
        several = json.dumps(
            {
                "ids": [
                    "measure:sales.events.amount",
                    "metric:sales.total",
                    "metric:sales.all_amount",
                ]
            }
        ).encode()
        error = _error(
            request("/v2/semantic/objects/batch", method="POST", body=several),
            413,
            "response_too_large",
        )
        assert error["location"] == "objects_batch"
        assert "fewer IDs" in error["repair"]
        # The default 128 MiB service budget still serves the same objects one by one.
        _ok(request("/v2/semantic/objects/metric%3Asales.total"))


def test_http_help_returns_ordered_pages_routes_and_candidates(tmp_path: Path) -> None:
    _models(tmp_path, "before")
    with server(tmp_path) as request:
        spec = _ok(request("/v2/openapi.json"))
        query = urlencode(
            [
                ("target", "analysis.quickstart"),
                ("target", "semantic.quickstart"),
                ("target", "semantic.nope"),
                ("target", "analysis.quickstart"),
            ]
        )
        pages = _ok(request("/v2/help?" + query))
        _schema(spec, "HelpBatch", pages)
        items = pages["items"]
        assert [item["target"] for item in items] == [
            "analysis.quickstart",
            "semantic.quickstart",
            "semantic.nope",
            "analysis.quickstart",
        ]
        assert [item["status"] for item in items] == ["found", "found", "unknown", "found"]
        first = items[0]
        assert first["canonical_target"] == "analysis.quickstart" and first["kind"] == "topic"
        assert "analysis.analysis_frame.persist" in first["routes"]
        assert ".persist(" in first["text"] and ".compute()" not in first["text"]
        assert items[2]["candidates"] and items[2]["message"]
        assert items[3] == first
        for suffix in (
            "",
            "?target=",
            "?target=Analysis",
            "?other=analysis",
            "?" + urlencode([("target", "analysis")] * 13),
        ):
            _error(request("/v2/help" + suffix), 400, "invalid_parameter")
        _error(request("/v2/help?target=analysis", method="POST"), 405, "method_not_allowed")


def test_http_reports_catalog_session_and_frame_semantic_versions(tmp_path: Path) -> None:
    ids = _produce(tmp_path)
    _models(tmp_path, "before")
    current = ms.load(workspace_dir=tmp_path).version
    pinned_script = (
        "import json, sys, marivo.analysis as mv\n"
        "session = mv.session.get_or_create('pinned-http', timezone='UTC')\n"
        "version = session.catalog.version\n"
        "saved = session.frame(mv.coordinates(by=(), keys=((),))).persist()\n"
        "print(json.dumps({'version': version, 'pin': session.semantic_version, "
        "**saved.ref.to_dict()}))\n"
    )
    produced = subprocess.run(
        [sys.executable, "-c", pinned_script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert produced.returncode == 0, produced.stderr
    # Model files write to stdout while loading; the producer prints JSON last.
    pinned = json.loads(produced.stdout.rsplit("ordinary model output", 1)[-1].strip())
    assert pinned["version"] == pinned["pin"] == current
    with server(tmp_path) as request:
        spec = _ok(request("/v2/openapi.json"))
        # A read waits for the startup Catalog load, which a reload would conflict with.
        _ok(request("/v2/semantic/objects?limit=1"))
        info = _ok(request("/v2/info"))
        _schema(spec, "Info", info)
        assert info["catalog"]["version"] == current
        sessions = _ok(request("/v2/sessions"))
        _schema(spec, "SessionDirectory", sessions)
        (summary,) = [item for item in sessions["items"] if item["session_id"] == ids["session_id"]]
        # The producer Session never loaded a Catalog, so it pinned no version.
        assert summary["semantic_version"] is None
        report = _ok(request(_path(ids)))
        _schema(spec, "FrameReport", report)
        assert report["semantic_version"] is None
        page = _ok(request(_path(ids) + "?limit=1"))
        _schema(spec, "FramePageReport", page)
        assert page["semantic_version"] is None
        (pinned_summary,) = [
            item for item in sessions["items"] if item["session_id"] == pinned["session_id"]
        ]
        assert pinned_summary["semantic_version"] == current
        for suffix in ("", "?limit=1"):
            pinned_read = _ok(request(_path(pinned) + suffix))
            assert pinned_read["semantic_version"] == current
        _models(tmp_path, "after")
        _ok(request("/v2/semantic/reload", method="POST"))
        assert (
            _ok(request("/v2/info"))["catalog"]["version"]
            == ms.load(workspace_dir=tmp_path).version
        )
        assert _ok(request("/v2/info"))["catalog"]["version"] != current


def test_reload_requires_the_separate_reload_token(tmp_path: Path) -> None:
    _models(tmp_path, "before")
    with server(tmp_path) as request:
        spec = _ok(request("/v2/openapi.json"))
        reload_spec = spec["paths"]["/v2/semantic/reload"]["post"]
        assert reload_spec["security"] == [{"ReloadBearer": []}]
        assert "ReloadBearer" in spec["components"]["securitySchemes"]
        _ok(request("/v2/semantic/objects?limit=1"))
        denied = _error(
            request("/v2/semantic/reload", method="POST", bearer=_TOKEN), 403, "forbidden"
        )
        assert "reload token" in denied["message"]
        _schema(spec, "Error403", {"error": denied})
        _ok(request("/v2/semantic/reload", method="POST", bearer=_RELOAD_TOKEN))
        # The reload token also reads; neither token is echoed in any response.
        _ok(request("/v2/semantic/objects?limit=1", bearer=_RELOAD_TOKEN))
        _error(request("/v2/semantic/reload", method="POST", bearer="wrong"), 401, "unauthorized")
    with server(tmp_path, reload_token=None) as request:
        _ok(request("/v2/semantic/objects?limit=1"))
        disabled = _error(request("/v2/semantic/reload", method="POST"), 403, "forbidden")
        assert "disabled" in disabled["message"]
    base = {k: v for k, v in os.environ.items() if k != "MARIVO_API_RELOAD_TOKEN"}
    for reload_value in (_TOKEN, "bad token"):
        failed = subprocess.run(
            _serve_command(tmp_path),
            env={**base, "MARIVO_API_TOKEN": _TOKEN, "MARIVO_API_RELOAD_TOKEN": reload_value},
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert failed.returncode != 0 and failed.stdout == "", failed.stderr
        assert "MARIVO_API_RELOAD_TOKEN" in failed.stderr.splitlines()[-1]
        assert _TOKEN not in failed.stderr
