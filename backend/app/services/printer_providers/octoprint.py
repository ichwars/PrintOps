"""OctoPrint REST operations scoped to a printer target and exact local job path."""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from math import isfinite
from typing import Literal

import httpx

from backend.app.utils.library_files import MAX_RAW_GCODE_BYTES

from .observation import PrinterActivity, PrinterObservation
from .transport import (
    PrinterTarget,
    ProviderError,
    printer_http_client,
    response_json,
    stream_response,
    upload_timeout,
    verify_file_response,
    verify_timeout,
)

_ATTEMPT_PATH = re.compile(r"printops-[a-f0-9]{32}\.gcode")
_ACTIVE_PHASES: dict[str, PrinterActivity] = {"Printing": "printing", "Paused": "paused"}
_END_STATES = {"PrintDone": "completed", "PrintFailed": "failed", "PrintCancelled": "cancelled"}
OctoPrintControl = Literal["pause", "resume", "cancel"]


@dataclass(frozen=True)
class OctoPrintFile:
    origin: str
    path: str


@dataclass(frozen=True)
class OctoPrintSnapshot:
    observation: PrinterObservation
    current_file: OctoPrintFile | None


def _object(data: dict, key: str) -> dict:
    value = data.get(key)
    return value if isinstance(value, dict) else {}


def _file(data: dict) -> OctoPrintFile | None:
    origin, path = data.get("origin"), data.get("path")
    if (
        origin not in ("local", "sdcard")
        or not isinstance(path, str)
        or not 1 <= len(path) <= 500
        or not path.isprintable()
        or "\\" in path
        or any(part in ("", ".", "..") for part in path.split("/"))
    ):
        return None
    return OctoPrintFile(origin, path)


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if isfinite(value) else None
    except OverflowError:
        return None


def octoprint_terminal_event(event: str, payload: dict) -> tuple[OctoPrintFile, str] | None:
    """Parse evidence only. The caller must correlate it to a persisted attempt."""
    outcome = _END_STATES.get(event)
    if event == "PrintFailed" and payload.get("reason") == "cancelled":
        outcome = "cancelled"
    file = _file(payload)
    return (file, outcome) if outcome is not None and file is not None else None


class OctoPrintClient:
    def __init__(self, client: httpx.AsyncClient, target: PrinterTarget, key: str | None) -> None:
        if not key:
            raise ProviderError("octoprint_credentials_required")
        self._client = client
        self._target = target
        self._key = key

    async def identify(self) -> tuple[str, str]:
        payload = await self._get("api/version")
        api, server, display = payload.get("api"), payload.get("server"), payload.get("text")
        if (
            api != "0.1"
            or not isinstance(server, str)
            or not server
            or not isinstance(display, str)
            or not display.startswith("OctoPrint ")
        ):
            raise ProviderError("invalid_response")
        return "0.1", server[:50]

    async def observe(self) -> OctoPrintSnapshot:
        job = await self._get("api/job")
        state = job.get("state")
        if not isinstance(state, str):
            raise ProviderError("invalid_response")
        activity: PrinterActivity = _ACTIVE_PHASES.get(state, "unknown")
        if state == "Operational":
            activity = "idle"
        file = _file(_object(_object(job, "job"), "file")) if state in _ACTIVE_PHASES else None
        progress = _number(_object(job, "progress").get("completion"))
        async with stream_response(
            self._client,
            self._target,
            "GET",
            "api/printer",
            self._key,
            timeout=4,
            params={"exclude": "sd"},
        ) as response:
            if response.status_code == 409:
                return OctoPrintSnapshot(PrinterObservation("not_ready"), None)
            printer = await response_json(response)
        temperature = _object(printer, "temperature")
        observation = PrinterObservation(
            activity=activity,
            filename=file.path if file else None,
            progress=progress if file and progress is not None and 0 <= progress <= 100 else None,
            nozzle_temperature=_number(_object(temperature, "tool0").get("actual")),
            bed_temperature=_number(_object(temperature, "bed").get("actual")),
        )
        return OctoPrintSnapshot(observation, file)

    async def upload(self, path: str, content: bytes) -> None:
        self._check_path(path)
        if not 0 < len(content) <= MAX_RAW_GCODE_BYTES:
            raise ProviderError("invalid_upload_size")
        async with stream_response(
            self._client,
            self._target,
            "POST",
            "api/files/local",
            self._key,
            timeout=upload_timeout(len(content)),
            data={"select": "false", "print": "false", "noOverwrite": "true"},
            files={"file": (path, content, "application/octet-stream")},
        ) as response:
            if response.status_code not in (200, 201):
                raise ProviderError("upload_not_confirmed")
            payload = await response_json(response, status_code=response.status_code)
        if payload.get("effectivePrint") is True or payload.get("effective_print") is True:
            raise ProviderError("unexpected_upload_start")
        uploaded = _object(_object(payload, "files"), "local") or _object(payload, "file")
        if _file(uploaded) != OctoPrintFile("local", path) or payload.get("done") is not True:
            raise ProviderError("unverified_upload")

    async def start(self, path: str, sha256: str, size: int, *, open_window: Callable[[], Awaitable[bool]]) -> None:
        self._check_path(path)
        if not 0 < size <= MAX_RAW_GCODE_BYTES:
            raise ProviderError("invalid_upload_size")
        async with stream_response(
            self._client,
            self._target,
            "GET",
            f"downloads/files/local/{path}",
            self._key,
            timeout=verify_timeout(size),
        ) as response:
            await verify_file_response(response, sha256, size)
        snapshot = await self.observe()
        if snapshot.observation.activity != "idle":
            raise ProviderError("printer_not_idle")
        if not await open_window():
            raise ProviderError("start_not_authorized")
        await self._command(f"api/files/local/{path}", {"command": "select", "print": True})

    async def completed_at(self, path: str, *, start_epoch: float, observed_epoch: float) -> float | None:
        """Return a single positive host record within the caller's attempt window."""
        self._check_path(path)
        async with stream_response(
            self._client,
            self._target,
            "GET",
            f"api/files/local/{path}",
            self._key,
            timeout=4,
            params={"force": "true"},
        ) as response:
            if response.status_code == 404:
                return None
            payload = await response_json(response)
        if _file(payload) != OctoPrintFile("local", path) or payload.get("type") != "machinecode":
            return None
        prints = _object(payload, "prints")
        last = _object(prints, "last")
        finished_at = _number(last.get("date"))
        if (
            type(prints.get("success")) is int
            and prints["success"] == 1
            and type(prints.get("failure")) is int
            and prints["failure"] == 0
            and last.get("success") is True
            and finished_at is not None
            and start_epoch <= finished_at <= observed_epoch
        ):
            return finished_at
        return None

    async def control(
        self, path: str, action: OctoPrintControl, *, authorize: Callable[[], Awaitable[None]] | None = None
    ) -> None:
        self._check_path(path)
        snapshot = await self.observe()
        allowed = {"pause": ("printing",), "resume": ("paused",), "cancel": ("printing", "paused")}
        if (
            snapshot.current_file != OctoPrintFile("local", path)
            or snapshot.observation.activity not in allowed[action]
        ):
            raise ProviderError("different_device_job")
        payload = {"command": "cancel"} if action == "cancel" else {"command": "pause", "action": action}
        if authorize is not None:
            await authorize()
        await self._command("api/job", payload)

    async def _get(self, endpoint: str) -> dict:
        async with stream_response(self._client, self._target, "GET", endpoint, self._key, timeout=4) as response:
            return await response_json(response)

    async def _command(self, endpoint: str, payload: dict) -> None:
        async with stream_response(
            self._client,
            self._target,
            "POST",
            endpoint,
            self._key,
            timeout=8,
            json=payload,
        ) as response:
            if response.status_code != 204:
                raise ProviderError("command_not_confirmed")

    @staticmethod
    def _check_path(path: str) -> None:
        if not _ATTEMPT_PATH.fullmatch(path):
            raise ProviderError("invalid_attempt_path")


async def probe_octoprint(target: PrinterTarget, key: str | None) -> PrinterObservation:
    async with printer_http_client() as client:
        octoprint = OctoPrintClient(client, target, key)
        api_version, provider_version = await octoprint.identify()
        snapshot = await octoprint.observe()
    return replace(snapshot.observation, api_version=api_version, provider_version=provider_version)


async def observe_octoprint(target: PrinterTarget, key: str | None) -> PrinterObservation:
    async with printer_http_client() as client:
        snapshot = await OctoPrintClient(client, target, key).observe()
    return snapshot.observation
