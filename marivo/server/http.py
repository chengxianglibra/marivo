"""Authenticated ASGI adapter for the bounded project read service."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import re
import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event
from time import monotonic
from typing import TYPE_CHECKING, Literal
from urllib.parse import parse_qsl

from marivo._kernel.environment import MARIVO_VERSION
from marivo._kernel.refs import SemanticKind
from marivo.analysis.errors import AnalysisError, ArtifactNotFoundError
from marivo.analysis.session.read_spi import MaterializationError, ResultStorageError
from marivo.semantic.spi import make_catalog_ref
from marivo.server import dataframes, help_reads
from marivo.server.catalog_reads import CatalogReads
from marivo.server.dataframes import dataframe_id
from marivo.server.frames import FrameReads
from marivo.server.protocol import (
    DEFAULT_SEARCH_MIN_SIMILARITY,
    KINDS,
    MAX_BATCH_MIB,
    MAX_BATCH_OBJECTS,
    MAX_HELP_TARGET_LENGTH,
    MAX_HELP_TARGETS,
    MAX_SEARCH_QUERY_LENGTH,
    ROUTES,
    Route,
    openapi,
)
from marivo.server.wire import (
    API_VERSION,
    HELP,
    Budget,
    Limits,
    ServiceError,
    bad_request,
    stale_cursor,
)

if TYPE_CHECKING:
    from uvicorn._types import ASGIReceiveCallable, ASGISendCallable, Scope

_WORKERS = 4
_MAX_REQUESTS = 16
_METHODS = (b"GET", b"POST", b"OPTIONS")
_HEADERS = {b"authorization", b"content-type"}
_MAX_BODY = 64 * 1024


def unavailable() -> ServiceError:
    return ServiceError(
        "service_unavailable",
        "The service has no available read slot.",
        "service",
        "Retry when active reads finish.",
        HELP,
    )


def _help_targets(route: Route, raw: bytes) -> tuple[str, ...]:
    try:
        pairs = parse_qsl(
            raw.decode("ascii"),
            keep_blank_values=True,
            strict_parsing=True,
            errors="strict",
            max_num_fields=MAX_HELP_TARGETS,
        )
    except (ValueError, UnicodeError):
        pairs = []
    targets = tuple(value for name, value in pairs if name == "target")
    if (
        not targets
        or len(targets) != len(pairs)
        or any(
            len(target) > MAX_HELP_TARGET_LENGTH
            or re.fullmatch(r"[a-z_][a-z0-9_.]*", target) is None
            for target in targets
        )
    ):
        raise bad_request(
            "target",
            f"Help requires 1 through {MAX_HELP_TARGETS} complete canonical target parameters.",
            "Repeat target=<canonical target> for each page, for example "
            "target=analysis.quickstart&target=semantic.quickstart.",
        )
    return targets


def _query(route: Route, raw: bytes) -> dict[str, str]:
    pairs: list[tuple[str, str]] = []
    if route.name == "help":
        return {}
    if raw:
        try:
            pairs = parse_qsl(
                raw.decode("ascii"),
                keep_blank_values=True,
                strict_parsing=True,
                errors="strict",
                max_num_fields=len(route.query),
            )
        except (ValueError, UnicodeError):
            raise bad_request(
                "query", "Invalid query parameters.", "Use the parameters declared in OpenAPI."
            ) from None
    values: dict[str, str] = {}
    for name, value in pairs:
        if (
            name not in route.query
            or name in values
            or (name != "cursor" and (not value or not value.isprintable()))
        ):
            raise bad_request(
                "query",
                "Unknown, repeated or invalid query parameter.",
                "Use each declared parameter at most once with a valid value.",
            )
        values[name] = value
    if "query" in values:
        search = values["query"].strip()
        if not search or len(values["query"]) > MAX_SEARCH_QUERY_LENGTH:
            raise bad_request(
                "query",
                f"Search text must be non-blank and at most {MAX_SEARCH_QUERY_LENGTH} characters.",
                "Enter a search term within the limit or omit query to browse objects.",
            )
        values["query"] = search
    if "kind" in values and values["kind"] not in KINDS:
        raise bad_request(
            "kind", "Unknown semantic kind.", "Choose a kind from the object directory."
        )
    if "relation" in route.query and values.get("relation") not in ("dependencies", "dependents"):
        raise bad_request("relation", "A relation is required.", "Use dependencies or dependents.")
    if "cursor" in values and (
        len(values["cursor"]) > 16384 or re.fullmatch(r"[A-Za-z0-9_-]+", values["cursor"]) is None
    ):
        raise stale_cursor()
    if "limit" in values and (
        re.fullmatch(r"[0-9]{1,3}", values["limit"]) is None or not 1 <= int(values["limit"]) <= 100
    ):
        raise bad_request(
            "limit",
            "Limit must be an integer from 1 through 100.",
            "Choose a smaller directory page size.",
        )
    return values


def _search_min_similarity(query: dict[str, str]) -> float:
    raw = query.get("min_similarity")
    if raw is None:
        return DEFAULT_SEARCH_MIN_SIMILARITY
    try:
        similarity = float(raw)
    except ValueError:
        similarity = -1.0
    if "query" not in query or not 0 <= similarity <= 1:
        raise bad_request(
            "min_similarity",
            "Minimum similarity requires query and must be a number from 0 through 1.",
            "Provide a search query and a similarity in the supported range, or omit min_similarity.",
        )
    return similarity


def _semantic_id(value: str, location: str) -> None:
    kind, _, semantic_path = value.partition(":")
    try:
        make_catalog_ref(semantic_path, SemanticKind(kind))
    except (ValueError, TypeError):
        raise bad_request(
            location, "Invalid semantic identity.", "Use a canonical kind:path."
        ) from None


def _batch_ids(body: bytes) -> tuple[str, ...]:
    repair = (
        f'Send a JSON object {{"ids": [...]}} with 1 through {MAX_BATCH_OBJECTS} distinct '
        "canonical kind:path IDs."
    )
    try:
        decoded: object = json.loads(body)
    except (ValueError, UnicodeError):
        raise bad_request("body", "The request body is not valid JSON.", repair) from None
    ids: object = decoded.get("ids") if isinstance(decoded, dict) else None
    if (
        not isinstance(decoded, dict)
        or set(decoded) != {"ids"}
        or not isinstance(ids, list)
        or not 1 <= len(ids) <= MAX_BATCH_OBJECTS
        or not all(isinstance(item, str) for item in ids)
    ):
        raise bad_request("body", "Invalid batch request.", repair)
    selected = tuple(str(item) for item in ids)
    if len(set(selected)) != len(selected):
        raise bad_request("body.ids", "Batch IDs must be distinct.", repair)
    for index, identity in enumerate(selected):
        if len(identity.encode()) > 4096 or not identity.isprintable():
            raise bad_request(f"body.ids[{index}]", "Invalid semantic identity.", repair)
        _semantic_id(identity, f"body.ids[{index}]")
    return selected


def _route(path: str, method: str) -> tuple[Route, dict[str, str]]:
    for route in ROUTES:
        parameters = route.match(path)
        if parameters is None or route.method != method:
            continue
        for name, value in parameters.items():
            if name == "result_id":
                dataframe_id(value)
            if (
                len(value.encode()) > 4096
                or not value.isprintable()
                or value != value.strip()
                or value in (".", "..")
            ):
                raise bad_request(
                    name, "Invalid identity.", "Use an exact identity from the directory."
                )
            if name == "id":
                _semantic_id(value, "id")
        return route, parameters
    if any(route.match(path) is not None for route in ROUTES):
        raise ServiceError(
            "method_not_allowed",
            "The method is not supported for this resource.",
            "method",
            "Use the method declared in GET /v2/openapi.json.",
            HELP,
        )
    raise ServiceError(
        "not_found",
        "The requested route does not exist.",
        "path",
        "Use a route and method declared in GET /v2/openapi.json.",
        HELP,
    )


def _map_error(error: Exception, operation: str) -> ServiceError:
    if isinstance(error, ServiceError):
        return error
    if isinstance(error, ResultStorageError):
        return ServiceError(
            error.code,
            error.message,
            error.location or "result",
            error.repair.action if error.repair else "Check the saved result.",
            f"analysis.{error.repair.help_target.canonical_id}" if error.repair else HELP,
        )
    if isinstance(error, ArtifactNotFoundError):
        return ServiceError(
            "not_found",
            "The committed Frame is absent from this Session.",
            "artifact_id",
            "Check the project and the exact saved Frame reference.",
            "analysis.session.persisted_frame",
        )
    if isinstance(error, MaterializationError) and error.stage == "store_generation":
        return ServiceError(
            "unsupported_store_format",
            "The Store uses an unsupported format.",
            "store",
            "Use a compatible Marivo Runtime with the retained Store.",
            HELP,
        )
    if isinstance(error, (AnalysisError, sqlite3.DatabaseError, OSError)):
        return ServiceError(
            "corrupt_artifact",
            "The committed data or its Store metadata could not be read.",
            "store",
            "Restore the original committed files and metadata before retrying.",
            "analysis.session.persisted_frame",
        )
    logging.getLogger("uvicorn.error").error(
        "Read service failure during %s", operation, exc_info=error
    )
    return ServiceError(
        "internal_error",
        "The service could not complete the request.",
        "service",
        "Retain the reference and inspect the service logs.",
        HELP,
    )


async def _disconnect(receive: ASGIReceiveCallable) -> None:
    while (await receive())["type"] != "http.disconnect":
        pass


class ReadApplication:
    def __init__(
        self,
        root: Path,
        token: bytes,
        origins: frozenset[bytes],
        limits: Limits,
        *,
        reload_token: bytes | None = None,
        granite_model: Path,
        granite_cache_dir: Path | None = None,
    ) -> None:
        self.root = root
        self.reload_token = reload_token
        self.frames = FrameReads(root)
        self.catalog = CatalogReads(
            root,
            limits,
            granite_model=granite_model,
            granite_cache_dir=granite_cache_dir,
        )
        self.token = token
        self.origins = origins
        self.limits = limits
        self.pool = ThreadPoolExecutor(max_workers=_WORKERS, thread_name_prefix="marivo-read")
        self.active_workers: set[Event] = set()
        self.active = 0
        self.spec = openapi()

    async def __call__(
        self,
        scope: Scope,
        receive: ASGIReceiveCallable,
        send: ASGISendCallable,
    ) -> None:
        if scope["type"] == "lifespan":
            await receive()
            self.catalog.prewarm()
            await send({"type": "lifespan.startup.complete"})
            await receive()
            for event in self.active_workers:
                event.set()
            self.pool.shutdown(wait=False, cancel_futures=True)
            await self.catalog.close()
            await send({"type": "lifespan.shutdown.complete"})
            return
        if scope["type"] != "http":
            return
        headers: dict[bytes, list[bytes]] = {}
        for name, value in scope["headers"]:
            headers.setdefault(name.lower(), []).append(value)
        origins = headers.get(b"origin", [])
        cors = [(b"vary", b"Origin")]
        allowed = len(origins) == 1 and origins[0] in self.origins
        if allowed:
            cors.append((b"access-control-allow-origin", origins[0]))
        preflight = scope["method"] == "OPTIONS"
        if preflight:
            cors[0] = (
                b"vary",
                b"Origin, Access-Control-Request-Method, Access-Control-Request-Headers",
            )
        operation = "request validation"
        try:
            if origins and not allowed:
                raise self._origin_error()
            if preflight:
                methods = headers.get(b"access-control-request-method", [])
                names = headers.get(b"access-control-request-headers", [])
                requested = {item.strip().lower() for value in names for item in value.split(b",")}
                if (
                    not allowed
                    or len(methods) != 1
                    or methods[0] not in _METHODS
                    or requested - _HEADERS
                ):
                    raise self._origin_error()
                cors.extend(
                    [
                        (b"access-control-allow-methods", b"GET, POST, OPTIONS"),
                        (b"access-control-allow-headers", b"Authorization, Content-Type"),
                    ]
                )
                await self._respond(send, 204, b"", cors)
                return
            auth = headers.get(b"authorization", [])
            scheme, _, token = auth[0].partition(b" ") if len(auth) == 1 else (b"", b"", b"")
            reloader = (
                scheme.lower() == b"bearer"
                and self.reload_token is not None
                and hmac.compare_digest(token, self.reload_token)
            )
            if not reloader and (
                scheme.lower() != b"bearer" or not hmac.compare_digest(token, self.token)
            ):
                cors.append((b"www-authenticate", b"Bearer"))
                raise ServiceError(
                    "unauthorized",
                    "A valid Bearer token is required.",
                    "authorization",
                    "Use the token provided by the service administrator.",
                    HELP,
                )
            route, params = _route(scope["path"], scope["method"])
            if route.name == "reload" and not reloader:
                raise ServiceError(
                    "forbidden",
                    "Catalog reload requires the reload token."
                    if self.reload_token is not None
                    else "Catalog reload is disabled on this service.",
                    "authorization",
                    "Send the MARIVO_API_RELOAD_TOKEN Bearer token from the administrative caller."
                    if self.reload_token is not None
                    else "Ask the administrator to start the service with MARIVO_API_RELOAD_TOKEN.",
                    HELP,
                )
            operation = route.name
            query = _query(route, scope["query_string"])
            targets = _help_targets(route, scope["query_string"]) if route.name == "help" else ()
            if self.active >= _MAX_REQUESTS:
                raise unavailable()
            self.active += 1
            try:
                result = await self._request(route, params, query, receive, targets)
                if result is not None:
                    await self._respond(send, 200, result, cors)
            finally:
                self.active -= 1
        except Exception as error:
            failure = _map_error(error, operation)
            await self._respond(send, failure.status, json.dumps(failure.payload()).encode(), cors)

    @staticmethod
    def _origin_error() -> ServiceError:
        return ServiceError(
            "origin_not_allowed",
            "The cross-origin request is not allowed.",
            "origin",
            "Check the configured exact Origin and the allowed methods and headers.",
            HELP,
        )

    @staticmethod
    async def _respond(
        send: ASGISendCallable,
        status: int,
        body: bytes,
        headers: list[tuple[bytes, bytes]],
    ) -> None:
        response_headers = [*headers, (b"cache-control", b"no-store")]
        if status != 204:
            response_headers.extend(
                [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ]
            )
        await send({"type": "http.response.start", "status": status, "headers": response_headers})
        await send({"type": "http.response.body", "body": body})

    async def _request(
        self,
        route: Route,
        params: dict[str, str],
        query: dict[str, str],
        receive: ASGIReceiveCallable,
        targets: tuple[str, ...] = (),
    ) -> bytes | None:
        location = (
            "frame"
            if route.name == "frame"
            else "directory"
            if "limit" in route.query
            else route.name
        )
        limits = self.limits
        if route.name == "objects_batch":
            limits = replace(limits, mib=min(limits.mib, MAX_BATCH_MIB))
        deadline = limits.deadline()
        budget = Budget(limits, location, deadline, Event())
        work: asyncio.Task[bytes] | None = None
        disconnected: asyncio.Task[None] | None = None
        body = bytearray()
        try:
            while True:
                event = await asyncio.wait_for(receive(), max(0, deadline - monotonic()))
                if event["type"] == "http.disconnect":
                    return None
                if event["type"] == "http.request":
                    chunk = event.get("body", b"")
                    if chunk and route.body is None:
                        raise bad_request(
                            "body",
                            "This route accepts an empty request body.",
                            "Remove the request body and retry.",
                        )
                    body.extend(chunk)
                    if len(body) > _MAX_BODY:
                        raise bad_request(
                            "body",
                            f"The request body exceeds {_MAX_BODY} bytes.",
                            "Send fewer or shorter identities.",
                        )
                    if not event.get("more_body", False):
                        break
            ids = _batch_ids(bytes(body)) if route.name == "objects_batch" else ()
            work = asyncio.create_task(
                self._dispatch(route, params, query, budget, ids=ids, targets=targets)
            )
            disconnected = asyncio.create_task(_disconnect(receive))
            done, _ = await asyncio.wait(
                (work, disconnected),
                timeout=max(0, deadline - monotonic()),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if work in done:
                return work.result()
            if disconnected in done:
                return None
            raise asyncio.TimeoutError
        except asyncio.TimeoutError:
            raise limits.timed_out(location) from None
        finally:
            budget.cancelled.set()
            tasks = [task for task in (work, disconnected) if task is not None]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _worker(self, budget: Budget, operation: Callable[[], bytes]) -> bytes:
        if len(self.active_workers) >= _WORKERS:
            raise unavailable()
        loop = asyncio.get_running_loop()
        self.active_workers.add(budget.cancelled)
        future = self.pool.submit(operation)

        def release() -> None:
            self.active_workers.discard(budget.cancelled)

        future.add_done_callback(
            lambda _: loop.call_soon_threadsafe(release) if not loop.is_closed() else None
        )
        return await asyncio.wrap_future(future)

    async def _dispatch(
        self,
        route: Route,
        params: dict[str, str],
        query: dict[str, str],
        budget: Budget,
        *,
        ids: tuple[str, ...] = (),
        targets: tuple[str, ...] = (),
    ) -> bytes:
        name = route.name
        limit = int(query.get("limit", "20"))
        cursor = query.get("cursor")
        session_id = params.get("session_id", "")
        if name == "dataframe":
            return await self._worker(
                budget, lambda: dataframes.report(self.root, params["result_id"], budget)
            )
        if name == "frame":
            if "limit" in query or "cursor" in query:
                return await self._worker(
                    budget,
                    lambda: budget.encode(
                        self.frames.page(
                            session_id,
                            params["artifact_id"],
                            limit,
                            cursor,
                            budget,
                            store_id=params["store_id"],
                        )
                    ),
                )
            return await self._worker(
                budget,
                lambda: self.frames.report(
                    session_id, params["artifact_id"], budget, store_id=params["store_id"]
                ),
            )
        if name == "sessions":
            return await self._worker(
                budget, lambda: budget.encode(self.frames.sessions(limit, cursor))
            )
        if name == "frames":
            return await self._worker(
                budget, lambda: budget.encode(self.frames.frames(session_id, limit, cursor))
            )
        if name == "openapi":
            return await self._worker(budget, lambda: budget.encode(self.spec))
        if name == "help":
            return await self._worker(budget, lambda: budget.encode(help_reads.pages(targets)))
        if name == "info":
            catalog_status = self.catalog.status()
            return await self._worker(
                budget,
                lambda: budget.encode(
                    {
                        "api_version": API_VERSION,
                        "marivo_version": MARIVO_VERSION,
                        "store_id": self.frames.store_id(),
                        "catalog": catalog_status,
                    }
                ),
            )

        min_similarity = _search_min_similarity(query)
        snapshot = await self.catalog.get(reload=name == "reload")
        if name == "reload":
            return budget.encode(
                {"loaded_at": snapshot.loaded_at, "object_count": len(snapshot.entries)}
            )

        def semantic_read() -> bytes:
            if name == "objects":
                result = snapshot.objects(
                    query.get("kind"),
                    query.get("domain"),
                    limit,
                    cursor,
                    query=query.get("query"),
                    min_similarity=min_similarity,
                )
            elif name == "related":
                relation: Literal["dependencies", "dependents"] = (
                    "dependencies" if query["relation"] == "dependencies" else "dependents"
                )
                result = snapshot.related(params["id"], relation, limit, cursor)
            elif name == "datasource_properties":
                result = snapshot.datasource_properties(params["id"])
            elif name == "objects_batch":
                result = snapshot.batch(ids)
            else:
                result = snapshot.detail(params["id"])
            return budget.encode(result)

        return await self._worker(budget, semantic_read)
