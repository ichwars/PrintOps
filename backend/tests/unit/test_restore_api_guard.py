"""Full restore coordinates with already running API writes and rejects overlaps."""

import asyncio

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from httpx import ASGITransport, AsyncClient

from backend.app.core import restore_api_guard
from backend.app.core.config import settings
from backend.app.core.restore_api_guard import RestoreApiGuard, pause_api_requests
from backend.app.services import camera_fanout


async def test_full_restore_keeps_health_available_and_refuses_concurrent_data_requests(monkeypatch):
    monkeypatch.setattr(restore_api_guard, "_DRAIN_TIMEOUT_SECONDS", 0.02)
    app = FastAPI()
    app.add_middleware(RestoreApiGuard)
    path = f"{settings.api_prefix}/library/files"
    started = asyncio.Event()
    finish = asyncio.Event()

    @app.post(path)
    async def write():
        started.set()
        await finish.wait()
        return {"written": True}

    @app.get(path)
    async def read():
        return {"items": []}

    @app.get("/health")
    async def health():
        return {"ready": True}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        request = asyncio.create_task(client.post(path))
        try:
            await asyncio.wait_for(started.wait(), timeout=1)
            with pytest.raises(HTTPException) as conflict:
                async with pause_api_requests():
                    pytest.fail("Restore admitted while a write was in progress")
            assert conflict.value.status_code == 409
        finally:
            finish.set()
            assert (await request).status_code == 200

        async with pause_api_requests():
            assert (await client.get("/health")).status_code == 200
            assert (await client.get(path)).status_code == 409
            assert (await client.post(path)).status_code == 409

        assert (await client.post(path)).status_code == 200
        assert (await client.get(path)).status_code == 200


async def test_full_restore_drains_existing_camera_subscribers(monkeypatch):
    app = FastAPI()
    app.add_middleware(RestoreApiGuard)
    camera_path = f"{settings.api_prefix}/printers/1/camera/stream"
    started = asyncio.Event()
    finished = asyncio.Event()

    async def frames():
        started.set()
        yield b"frame"
        await finished.wait()

    @app.get(camera_path)
    async def camera():
        return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame")

    async def stop_broadcasters():
        finished.set()

    monkeypatch.setattr(camera_fanout, "shutdown_all_broadcasters", stop_broadcasters)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        stream = asyncio.create_task(client.get(camera_path))
        try:
            await asyncio.wait_for(started.wait(), timeout=1)
            async with pause_api_requests():
                assert (await stream).content == b"frame"
                assert (await client.get(camera_path)).status_code == 409
        finally:
            finished.set()
            await stream
