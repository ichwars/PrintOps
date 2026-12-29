"""Bound the modern local PrusaLink API to a pinned printer connection."""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from math import isfinite
from typing import Literal

import httpx

from backend.app.utils.bgcode import BgcodeError, inspect_bgcode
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

_STATES: dict[str, PrinterActivity] = {
    "IDLE": "idle",
    "READY": "idle",
    "PRINTING": "printing",
    "PAUSED": "paused",
    "FINISHED": "complete",
    "STOPPED": "cancelled",
    "ERROR": "error",
    "ATTENTION": "not_ready",
}
_CONTROL_STATES = {"pause": {"PRINTING"}, "resume": {"PAUSED"}, "cancel": {"PRINTING", "PAUSED"}}
PrusaLinkControl = Literal["pause", "resume", "cancel"]
_STORAGE_PATH = re.compile(r"/[A-Za-z0-9_-]{1,63}")
PrusaLinkEnd = Literal["completed", "stopped"]


@dataclass(frozen=True)
class PrusaLinkStorage:
    path: str
    kind: str
    writable: bool


@dataclass(frozen=True)
class PrusaLinkUsbFile:
    long_name: str
    short_name: str


@dataclass(frozen=True)
class PrusaLinkSnapshot:
    observation: PrinterObservation
    current_job_id: int | None
    current_job_state: str | None
    current_usb_file: PrusaLinkUsbFile | None = None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if isfinite(value) else None
    except OverflowError:
        return None


def _label(value: object, max_length: int = 100) -> str | None:
    if not isinstance(value, str) or not value.isprintable():
        return None
    return value.strip()[:max_length] or None


def _job_id(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 < value <= 2**31 - 1 else None


def _usb_file(value: object, target: PrinterTarget) -> PrusaLinkUsbFile | None:
    if not isinstance(value, dict) or value.get("path") not in ("/usb", "/usb/"):
        return None
    long_name, short_name = value.get("display_name"), value.get("name")
    if (
        isinstance(long_name, str)
        and target.accepts_prusalink_attempt(long_name)
        and isinstance(short_name, str)
        and target.accepts_prusalink_usb_alias(short_name)
    ):
        return PrusaLinkUsbFile(long_name, short_name)
    return None


class PrusaLinkClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        target: PrinterTarget,
        *,
        api_key: str | None = None,
        digest_auth: httpx.DigestAuth | None = None,
    ) -> None:
        if bool(api_key) == bool(digest_auth):
            raise ProviderError("prusalink_credentials_required")
        self._client = client
        self._target = target
        self._key = api_key
        self._auth = digest_auth

    async def identify(self) -> tuple[str | None, str | None]:
        version = await self._get("api/version")
        api = _label(version.get("api"))
        label = _label(version.get("text"))
        if api is None or label is None or not (label == "PrusaLink" or label.startswith("PrusaLink ")):
            raise ProviderError("invalid_response")
        info = await self._get("api/v1/info")
        return api, _label(info.get("firmware")) or _label(version.get("firmware"))

    async def observe(self) -> PrusaLinkSnapshot:
        status = await self._get("api/v1/status")
        printer = status.get("printer")
        if not isinstance(printer, dict) or not isinstance(printer.get("state"), str):
            raise ProviderError("invalid_response")
        state = printer["state"].upper()
        telemetry = status.get("job")
        telemetry = telemetry if isinstance(telemetry, dict) else {}
        candidate_id = _job_id(telemetry.get("id"))
        actual_id = None
        actual_state = None
        usb_file = None
        filename = None
        progress = None
        activity = _STATES.get(state, "unknown")

        if state in ("PRINTING", "PAUSED", "BUSY"):
            detail = await self._get("api/v1/job", allow_empty=True)
            observed_id = _job_id(detail.get("id"))
            if observed_id is not None and observed_id == candidate_id:
                actual_id = observed_id
                actual_state = _label(detail.get("state"))
                file = detail.get("file")
                usb_file = _usb_file(file, self._target)
                if isinstance(file, dict):
                    filename = _label(file.get("display_name") or file.get("name"), 255)
                progress = _number(telemetry.get("progress"))
                if progress is not None and not 0 <= progress <= 100:
                    progress = None
                if state == "BUSY":
                    activity = "printing"
            elif state == "BUSY":
                activity = "not_ready"

        return PrusaLinkSnapshot(
            PrinterObservation(
                activity=activity,
                filename=filename,
                progress=progress,
                nozzle_temperature=_number(printer.get("temp_nozzle")),
                bed_temperature=_number(printer.get("temp_bed")),
            ),
            current_job_id=actual_id,
            current_job_state=actual_state,
            current_usb_file=usb_file,
        )

    async def storages(self) -> tuple[PrusaLinkStorage, ...]:
        payload = await self._get("api/v1/storage")
        entries = payload.get("storage_list")
        if not isinstance(entries, list):
            raise ProviderError("invalid_response")
        storages = {}
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("available") is not True:
                continue
            path = entry.get("path")
            path = path.removesuffix("/") if isinstance(path, str) else None
            kind = entry.get("type")
            if not isinstance(path, str) or not _STORAGE_PATH.fullmatch(path) or kind not in ("USB", "LOCAL", "SDCARD"):
                continue
            if path in storages:
                raise ProviderError("ambiguous_storage")
            storages[path] = PrusaLinkStorage(path, kind, entry.get("read_only") is False)
        return tuple(storages.values())

    async def upload(self, storage: str, remote_name: str, content: bytes) -> None:
        """Acknowledge upload only. Start and content verification are separate."""
        if not _STORAGE_PATH.fullmatch(storage) or not self._target.accepts_prusalink_attempt(remote_name):
            raise ProviderError("invalid_attempt_path")
        if not 0 < len(content) <= MAX_RAW_GCODE_BYTES:
            raise ProviderError("invalid_upload_size")
        if self._target.prusalink_bgcode:
            if storage != "/usb":
                raise ProviderError("invalid_attempt_path")
            try:
                await asyncio.to_thread(inspect_bgcode, content)
            except BgcodeError as exc:
                raise ProviderError("unverified_source") from exc
        if not any(
            item.path == storage and item.writable and (not self._target.prusalink_bgcode or item.kind == "USB")
            for item in await self.storages()
        ):
            raise ProviderError("storage_unavailable")
        async with stream_response(
            self._client,
            self._target,
            "PUT",
            f"api/v1/files{storage}/{remote_name}",
            self._key,
            auth=self._auth,
            timeout=upload_timeout(len(content)),
            content=content,
            extra_headers={"Content-Type": "application/octet-stream", "Print-After-Upload": "?0", "Overwrite": "?0"},
        ) as response:
            if response.status_code != 201:
                raise ProviderError("upload_not_confirmed")

    async def verify_usb_file(self, remote_name: str, sha256: str, size: int) -> str:
        """Return the verified FAT short name for the uploaded root-level attempt file."""
        if not self._target.accepts_prusalink_attempt(remote_name):
            raise ProviderError("invalid_attempt_path")
        if not 0 < size <= MAX_RAW_GCODE_BYTES:
            raise ProviderError("invalid_upload_size")
        if not any(
            item.path == "/usb" and item.kind == "USB" and (not self._target.prusalink_bgcode or item.writable)
            for item in await self.storages()
        ):
            raise ProviderError("storage_unavailable")
        metadata = await self._get(f"api/v1/files/usb/{remote_name}")
        short_name = metadata.get("name")
        refs = metadata.get("refs")
        if (
            metadata.get("display_name") != remote_name
            or metadata.get("type") != "PRINT_FILE"
            or metadata.get("ro", metadata.get("read_only")) is not False
            or type(metadata.get("size")) is not int
            or metadata["size"] != size
            or not isinstance(short_name, str)
            or not self._target.accepts_prusalink_usb_alias(short_name)
            or not isinstance(refs, dict)
            or refs.get("download") != f"/usb/{short_name}"
        ):
            raise ProviderError("unverified_remote_file")
        async with stream_response(
            self._client,
            self._target,
            "GET",
            f"usb/{short_name}",
            self._key,
            auth=self._auth,
            timeout=verify_timeout(size),
        ) as response:
            await verify_file_response(response, sha256, size)
        return short_name

    async def start_usb(
        self,
        remote_name: str,
        sha256: str,
        size: int,
        *,
        open_window: Callable[[str], Awaitable[bool]],
    ) -> None:
        """Verify and bind the FAT name before issuing a single file-scoped start."""
        short_name = await self.verify_usb_file(remote_name, sha256, size)
        snapshot = await self.observe()
        if snapshot.observation.activity != "idle":
            raise ProviderError("printer_not_idle")
        if not await open_window(short_name):
            raise ProviderError("start_not_authorized")
        async with stream_response(
            self._client,
            self._target,
            "POST",
            f"api/v1/files/usb/{remote_name}",
            self._key,
            auth=self._auth,
            timeout=8,
        ) as response:
            if response.status_code != 204:
                raise ProviderError("command_not_confirmed")

    async def terminal_job(
        self, expected_job_id: int, remote_name: str, expected_short_name: str
    ) -> PrusaLinkEnd | None:
        """Return a terminal state while the exact previously observed job is still available."""
        if (
            _job_id(expected_job_id) is None
            or not self._target.accepts_prusalink_attempt(remote_name)
            or not self._target.accepts_prusalink_usb_alias(expected_short_name)
        ):
            raise ProviderError("different_device_job")
        detail = await self._get("api/v1/job", allow_empty=True)
        observed_file = _usb_file(detail.get("file"), self._target)
        if _job_id(detail.get("id")) != expected_job_id or observed_file != PrusaLinkUsbFile(
            remote_name, expected_short_name
        ):
            return None
        state = detail.get("state")
        if state == "FINISHED":
            return "completed"
        return "stopped" if state == "STOPPED" else None

    async def control(
        self,
        expected_job_id: int,
        action: PrusaLinkControl,
        *,
        expected_file: PrusaLinkUsbFile,
        authorize: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        if _job_id(expected_job_id) is None:
            raise ProviderError("different_device_job")
        snapshot = await self.observe()
        if (
            snapshot.current_job_id != expected_job_id
            or snapshot.current_job_state not in _CONTROL_STATES[action]
            or snapshot.current_usb_file != expected_file
        ):
            raise ProviderError("different_device_job")
        path = f"api/v1/job/{expected_job_id}"
        method = "DELETE" if action == "cancel" else "PUT"
        endpoint = path if action == "cancel" else f"{path}/{action}"
        if authorize is not None:
            await authorize()
        async with stream_response(
            self._client,
            self._target,
            method,
            endpoint,
            self._key,
            auth=self._auth,
            timeout=8,
        ) as response:
            if response.status_code != 204:
                raise ProviderError("command_not_confirmed")

    async def _get(self, endpoint: str, *, allow_empty: bool = False) -> dict:
        async with stream_response(
            self._client,
            self._target,
            "GET",
            endpoint,
            self._key,
            auth=self._auth,
            timeout=4,
        ) as response:
            if allow_empty and response.status_code == 204:
                return {}
            return await response_json(response)


async def probe_prusalink(target: PrinterTarget, key: str | None) -> PrinterObservation:
    async with printer_http_client() as client:
        reader = PrusaLinkClient(client, target, api_key=key)
        api, firmware = await reader.identify()
        snapshot = await reader.observe()
    return replace(snapshot.observation, api_version=api, provider_version=firmware)


async def observe_prusalink(target: PrinterTarget, key: str | None) -> PrinterObservation:
    async with printer_http_client() as client:
        snapshot = await PrusaLinkClient(client, target, api_key=key).observe()
    return snapshot.observation
