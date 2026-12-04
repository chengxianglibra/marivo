"""Read admission: busy worker threads queue requests up to a fixed bound."""

from __future__ import annotations

import asyncio
from pathlib import Path
from threading import Event

import pytest

from marivo.server.http import ReadApplication
from marivo.server.wire import Budget, Limits, ServiceError

_WORKERS = 4
_QUEUED = 100


def test_busy_workers_queue_reads_then_reject_beyond_queue_bound(tmp_path: Path) -> None:
    async def scenario() -> None:
        limits = Limits()
        app = ReadApplication(tmp_path, b"token", frozenset(), limits)
        release = Event()
        started = 0

        def blocking() -> bytes:
            nonlocal started
            started += 1
            release.wait(10)
            return b"done"

        def budget() -> Budget:
            return Budget(limits, "service", limits.deadline(), Event())

        try:
            running = [
                asyncio.create_task(app._worker(budget(), blocking)) for _ in range(_WORKERS)
            ]
            waiting = [
                asyncio.create_task(app._worker(budget(), lambda: b"queued"))
                for _ in range(_QUEUED)
            ]
            await asyncio.sleep(0.1)
            assert started == _WORKERS
            assert not any(task.done() for task in running + waiting)

            with pytest.raises(ServiceError) as rejected:
                await app._worker(budget(), lambda: b"rejected")
            assert rejected.value.code == "service_unavailable"

            # A cancelled waiter (deadline or disconnect) frees its queue place.
            waiting.pop().cancel()
            await asyncio.sleep(0)
            waiting.append(asyncio.create_task(app._worker(budget(), lambda: b"queued")))

            release.set()
            assert await asyncio.wait_for(asyncio.gather(*running), 10) == [b"done"] * _WORKERS
            assert await asyncio.wait_for(asyncio.gather(*waiting), 10) == [b"queued"] * _QUEUED
            assert await app._worker(budget(), lambda: b"after") == b"after"
        finally:
            release.set()
            app.pool.shutdown(wait=True)

    asyncio.run(scenario())
