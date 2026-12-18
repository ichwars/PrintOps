"""Moonraker file and job operations for a single reserved PrintOps attempt."""

import re
from collections.abc import Awaitable, Callable
from typing import Literal

import httpx

from backend.app.utils.library_files import MAX_RAW_GCODE_BYTES

from .moonraker import _object
from .transport import (
    PrinterTarget,
    ProviderError,
    read_json,
    response_json,
    stream_response,
    upload_timeout,
    verify_file_response,
    verify_timeout,
)

_REMOTE_PATH = re.compile(r"printops-[a-f0-9]{32}\.gcode")
_READY_STATES = {"standby", "complete", "cancelled"}
_CONTROL_STATES = {
    "pause": {"printing"},
    "resume": {"paused"},
    "cancel": {"printing", "paused"},
}
JobControl = Literal["pause", "resume", "cancel"]


class MoonrakerJobClient:
    def __init__(self, client: httpx.AsyncClient, target: PrinterTarget, key: str | None) -> None:
        self._client = client
        self._target = target
        self._key = key

    async def upload(self, path: str, content: bytes, sha256: str) -> None:
        self._check_path(path)
        if not content or len(content) > MAX_RAW_GCODE_BYTES:
            raise ProviderError("invalid_upload_size")
        async with stream_response(
            self._client,
            self._target,
            "POST",
            "server/files/upload",
            self._key,
            timeout=upload_timeout(len(content)),
            data={"root": "gcodes", "print": "false", "checksum": sha256},
            files={"file": (path, content, "application/octet-stream")},
        ) as response:
            payload = await response_json(response, status_code=201)
        if payload.get("print_started") is True or payload.get("print_queued") is True:
            raise ProviderError("unexpected_upload_start")
        item = payload.get("item")
        if (
            payload.get("print_started") is not False
            or payload.get("print_queued") is not False
            or not isinstance(item, dict)
            or item.get("root") != "gcodes"
            or item.get("path") != path
            or type(item.get("size")) is not int
            or item["size"] != len(content)
        ):
            raise ProviderError("unverified_upload")

    async def verify_file(self, path: str, sha256: str, size: int) -> None:
        self._check_path(path)
        if not 0 < size <= MAX_RAW_GCODE_BYTES:
            raise ProviderError("invalid_upload_size")
        async with stream_response(
            self._client,
            self._target,
            "GET",
            f"server/files/gcodes/{path}",
            self._key,
            timeout=verify_timeout(size),
        ) as response:
            await verify_file_response(response, sha256, size)

    async def start(self, path: str, sha256: str, size: int, *, open_window: Callable[[], Awaitable[bool]]) -> None:
        """Check exact bytes and idle state before the caller persists its send window."""
        await self.verify_file(path, sha256, size)
        state, _, sd_active = await self.observe_job()
        if state not in _READY_STATES or sd_active:
            raise ProviderError("printer_not_idle")
        if not await open_window():
            raise ProviderError("start_not_authorized")
        await self._send_command("start", params={"filename": path})

    async def control(
        self, path: str, action: JobControl, *, authorize: Callable[[], Awaitable[None]] | None = None
    ) -> None:
        self._check_path(path)
        state, filename, _ = await self.observe_job()
        if filename != path or state not in _CONTROL_STATES[action]:
            raise ProviderError("different_device_job")
        if authorize is not None:
            await authorize()
        await self._send_command(action)

    async def observe_job(self) -> tuple[str, str, bool]:
        result = await read_json(
            self._client,
            self._target,
            "printer/objects/query",
            self._key,
            params={"webhooks": "state", "print_stats": "state,filename", "virtual_sdcard": "is_active"},
        )
        status = _object(result, "status")
        if _object(status, "webhooks").get("state") != "ready":
            raise ProviderError("printer_not_ready")
        state = _object(status, "print_stats").get("state")
        filename = _object(status, "print_stats").get("filename")
        active = _object(status, "virtual_sdcard").get("is_active")
        if not isinstance(state, str) or not isinstance(filename, str) or not isinstance(active, bool):
            raise ProviderError("invalid_response")
        return state, filename, active

    async def observe_history(self, earliest_start: float) -> list:
        result = await read_json(
            self._client,
            self._target,
            "server/history/list",
            self._key,
            params={"limit": "25", "since": str(earliest_start), "order": "desc"},
        )
        jobs = result.get("jobs")
        if not isinstance(jobs, list) or len(jobs) > 25:
            raise ProviderError("invalid_response")
        return jobs

    async def _send_command(self, command: str, *, params: dict[str, str] | None = None) -> None:
        async with stream_response(
            self._client,
            self._target,
            "POST",
            f"printer/print/{command}",
            self._key,
            timeout=8,
            params=params,
        ) as response:
            payload = await response_json(response)
        if payload.get("result") != "ok":
            raise ProviderError("invalid_response")

    @staticmethod
    def _check_path(path: str) -> None:
        if not _REMOTE_PATH.fullmatch(path):
            raise ProviderError("invalid_attempt_path")
