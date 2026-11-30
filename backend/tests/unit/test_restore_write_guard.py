"""Full restore coordinates with already running API writes and rejects overlaps."""

import asyncio

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from backend.app.core.config import settings
from backend.app.core.restore_write_guard import RestoreWriteGuard, pause_api_writes


async def test_full_restore_refuses_concurrent_api_writes_and_keeps_reads_available():
    app = FastAPI()
    app.add_middleware(RestoreWriteGuard)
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

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        request = asyncio.create_task(client.post(path))
        try:
            await asyncio.wait_for(started.wait(), timeout=1)
            with pytest.raises(HTTPException) as conflict:
                async with pause_api_writes():
                    pytest.fail("Restore admitted while a write was in progress")
            assert conflict.value.status_code == 409
        finally:
            finish.set()
            assert (await request).status_code == 200

        async with pause_api_writes():
            assert (await client.get(path)).status_code == 200
            assert (await client.post(path)).status_code == 409

        assert (await client.post(path)).status_code == 200
