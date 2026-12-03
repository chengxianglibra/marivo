"""One current, atomically replaced Catalog projection."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Literal, TypedDict, cast

from marivo.semantic.errors import CatalogSearchError
from marivo.server.catalog_projection import read_search_snapshot
from marivo.server.frames import directory, scope_cursor, unscoped_cursor
from marivo.server.wire import HELP, JsonObject, JsonValue, Limits, ServiceError, stale_cursor

if TYPE_CHECKING:
    from collections.abc import Iterable

    from marivo.semantic.spi import CatalogSearchSnapshot

Relation = Literal["dependencies", "dependents"]
_SUMMARY_FIELDS = ("id", "kind", "path", "name", "domain", "business_definition")


class _EntryRequired(TypedDict):
    detail: JsonObject
    related: dict[Relation, list[str]]
    outside_scope: list[str]


class Entry(_EntryRequired, total=False):
    datasource_properties: JsonObject


def _summaries(entries: Iterable[Entry]) -> list[JsonValue]:
    return [{name: entry["detail"][name] for name in _SUMMARY_FIELDS} for entry in entries]


def not_found() -> ServiceError:
    return ServiceError(
        "not_found",
        "The semantic object is absent from the current Catalog.",
        "id",
        "Select an exact canonical identity from GET /v2/semantic/objects.",
        "semantic.catalog",
    )


def _page_offset(cursor: str | None, scope: tuple[object, ...]) -> int:
    if cursor is None:
        return 0
    offset = unscoped_cursor(cursor, *scope)
    if type(offset) is not int or offset < 1:
        raise stale_cursor()
    return offset


@dataclass(frozen=True)
class CatalogSnapshot:
    root: Path
    key: str
    loaded_at: str
    entries: dict[str, Entry]
    search: CatalogSearchSnapshot

    def objects(
        self,
        kind: str | None,
        domain: str | None,
        limit: int,
        cursor: str | None,
        *,
        query: str | None,
    ) -> JsonObject:
        scope = (self.key, "objects", kind, domain, limit, query)
        documents = self.search.documents
        if query is None:
            offset = _page_offset(cursor, scope)
            matches = [
                self.entries[document.id]
                for document in documents
                if (kind is None or document.kind == kind)
                and (domain is None or document.domain == domain)
            ]
            page = self._page(matches, limit, offset, scope)
        else:
            page = self._search_page(query, kind, domain, limit, cursor, scope)
        kinds = sorted({document.kind for document in documents})
        domains = sorted({doc.domain for doc in documents if doc.domain is not None})
        return {
            **page,
            "kinds": list(kinds),
            "domains": list(domains),
        }

    def _search_page(
        self,
        query: str,
        kind: str | None,
        domain: str | None,
        limit: int,
        cursor: str | None,
        scope: tuple[object, ...],
    ) -> JsonObject:
        token = unscoped_cursor(cursor, *scope) if cursor is not None else None
        if token is not None and not isinstance(token, str):
            raise stale_cursor()
        try:
            page = self.search.search(
                self.root, query, kind=kind, domain=domain, entity=None, limit=limit, cursor=token
            )
        except CatalogSearchError as error:
            if error.stage == "cursor":
                raise stale_cursor() from None
            logging.getLogger("uvicorn.error").exception("Catalog search failed")
            repair = {
                "cache": "Check the service logs and repair the project-local search cache.",
                "input_length": "Shorten the query or ask the administrator to adjust the model's input budget.",
            }.get(
                error.stage,
                "Check the service logs and project search settings. Prepare the pinned models "
                "locally and install marivo[semantic-search] for hybrid search.",
            )
            raise ServiceError(
                "catalog_search_failed",
                "Could not search the current Catalog.",
                "catalog.search",
                repair,
                "semantic.semantic_catalog.search",
            ) from None
        next_cursor = (
            scope_cursor(page.next_cursor, *scope) if page.next_cursor is not None else None
        )
        return directory(_summaries(self.entries[hit.id] for hit in page.items), limit, next_cursor)

    def detail(self, identity: str) -> JsonObject:
        entry = self.entries.get(identity)
        if entry is None:
            raise not_found()
        return entry["detail"]

    def batch(self, identities: tuple[str, ...]) -> JsonObject:
        items: list[JsonValue] = []
        for identity in identities:
            entry = self.entries.get(identity)
            if entry is None:
                items.append(
                    {
                        "id": identity,
                        "status": "not_found",
                        "repair": not_found().repair,
                    }
                )
            else:
                items.append({"id": identity, "status": "found", "object": entry["detail"]})
        return {"items": items}

    def datasource_properties(self, identity: str) -> JsonObject:
        entry = self.entries.get(identity)
        if entry is None or (properties := entry.get("datasource_properties")) is None:
            raise not_found()
        return properties

    def related(
        self, identity: str, relation: Relation, limit: int, cursor: str | None
    ) -> JsonObject:
        entry = self.entries.get(identity)
        if entry is None:
            raise not_found()
        scope = (self.key, identity, relation, limit)
        offset = _page_offset(cursor, scope)
        matches = [self.entries[key] for key in entry["related"][relation]]
        return {
            **self._page(matches, limit, offset, scope),
            "outside_scope": list(entry["outside_scope"]) if relation == "dependencies" else [],
        }

    @staticmethod
    def _page(
        matches: list[Entry], limit: int, offset: int, scope: tuple[object, ...]
    ) -> JsonObject:
        if offset and offset >= len(matches):
            raise stale_cursor()
        end = offset + limit
        return directory(
            _summaries(matches[offset:end]),
            limit,
            scope_cursor(end, *scope) if end < len(matches) else None,
        )


class CatalogReads:
    def __init__(self, root: Path, limits: Limits) -> None:
        self.root = root
        self.limits = limits
        self.current: CatalogSnapshot | None = None
        self._task: asyncio.Task[CatalogSnapshot] | None = None

    def prewarm(self) -> None:
        if self._task is None:
            self._start_load()

    def status(self) -> JsonObject:
        current = self.current
        if current is not None:
            state = "ready"
        elif self._task is not None and self._task.done():
            state = "failed"
        else:
            state = "building"
        return {
            "loaded": current is not None,
            "loaded_at": current.loaded_at if current else None,
            "version": current.key if current else None,
            "search": {
                "mode": current.search.config.mode if current else None,
                "state": state,
            },
        }

    def _start_load(self) -> asyncio.Task[CatalogSnapshot]:
        task = asyncio.create_task(self._load())
        task.add_done_callback(_observe_failure)
        self._task = task
        return task

    async def get(self, *, reload: bool = False) -> CatalogSnapshot:
        if self.current is not None and not reload:
            return self.current
        if reload and self._task is not None and not self._task.done():
            raise ServiceError(
                "catalog_load_in_progress",
                "A Catalog load is already in progress; no new reload was started.",
                "catalog",
                "Wait for the active load to finish, then request reload again.",
                HELP,
            )
        task = self._task
        if task is None or reload:
            task = self._start_load()
        return await asyncio.shield(task)

    async def close(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _load(self) -> CatalogSnapshot:
        deadline = self.limits.deadline()
        try:
            payload = await asyncio.wait_for(self._run_worker(), deadline - monotonic())
            if monotonic() >= deadline:
                raise asyncio.TimeoutError
            if "diagnostics" in payload:
                raise _load_error(payload["diagnostics"])
            version = payload.get("version")
            if not isinstance(version, str) or not version.startswith("sha256:"):
                raise _load_error()
            # Only the isolated worker emits this closed protocol.
            entries = cast("list[Entry]", payload["entries"])
            search = read_search_snapshot(payload["search"])
            snapshot = CatalogSnapshot(
                self.root,
                version,
                datetime.now(timezone.utc).isoformat(),
                {str(entry["detail"]["id"]): entry for entry in entries},
                search,
            )
        except asyncio.TimeoutError:
            raise self.limits.timed_out("catalog") from None
        except (OSError, ValueError, KeyError):
            logging.getLogger("uvicorn.error").exception("Catalog load failed")
            raise _load_error() from None
        if monotonic() >= deadline:
            raise self.limits.timed_out("catalog")
        self.current = snapshot
        return snapshot

    async def _run_worker(self) -> JsonObject:
        env = dict(os.environ)
        env.pop("MARIVO_API_TOKEN", None)
        env.pop("MARIVO_API_RELOAD_TOKEN", None)
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            "import sys; sys.path.insert(0, sys.argv.pop(1)); "
            "import runpy; runpy.run_module('marivo.server.catalog_projection', run_name='__main__')",
            str(Path(__file__).resolve().parents[2]),
            str(self.root),
            str(self.limits.size),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=None,
            env=env,
        )
        try:
            assert process.stdout is not None
            data = bytearray()
            while chunk := await process.stdout.read(64 * 1024):
                data.extend(chunk)
                if len(data) > self.limits.size:
                    raise self.limits.too_large("catalog")
            status = await process.wait()
            if status == 3:
                raise self.limits.too_large("catalog")
            if status != 0:
                logging.getLogger("uvicorn.error").error(
                    "Catalog worker exited with status %s; inspect its stderr above", status
                )
                raise _load_error()
            payload: object = json.loads(data)
            if not isinstance(payload, dict) or not ({"entries", "diagnostics"} & payload.keys()):
                logging.getLogger("uvicorn.error").error(
                    "Catalog worker returned an invalid payload"
                )
                raise _load_error()
            return cast("JsonObject", payload)
        finally:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                await process.communicate()


def _observe_failure(task: asyncio.Task[CatalogSnapshot]) -> None:
    if not task.cancelled():
        task.exception()


def _load_error(diagnostics: JsonValue = None) -> ServiceError:
    suffix = ""
    if isinstance(diagnostics, list) and diagnostics:
        suffix = " Diagnostic codes: " + ", ".join(str(item) for item in diagnostics[:10]) + "."
    return ServiceError(
        "catalog_load_failed",
        "Could not load the current Catalog." + suffix,
        "catalog",
        "Inspect the service logs and run marivo doctor --semantic in the bound project; fix the model and retry reload.",
        HELP,
    )
