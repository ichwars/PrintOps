"""Demand-driven telemetry with one request per configured printer."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from typing import Any, Literal

from backend.app.core.encryption import mfa_decrypt

from .beta import BETA_SETTING_KEYS, MOONRAKER_BETA_KEY as MOONRAKER_BETA_KEY
from .moonraker import observe_moonraker
from .observation import PrinterObservation
from .octoprint import observe_octoprint, probe_octoprint
from .poll_io import PrinterPollIO
from .prusalink import observe_prusalink, probe_prusalink
from .transport import PrinterTarget, ProviderError

_POLL_SECONDS = 5
_MANUAL_REFRESH_SECONDS = 1
_MAX_CONCURRENT_POLLS = 8
_POLL_START_SPACING_SECONDS = 0.075
_STALE_SECONDS = 15
_OFFLINE_SECONDS = 30
_MAX_BACKOFF_SECONDS = 60
_INTERNAL_ERROR = "internal_error"
_logger = logging.getLogger(__name__)
Freshness = Literal["connecting", "fresh", "stale", "offline"]
Observer = Callable[[PrinterTarget, str | None], Coroutine[Any, Any, PrinterObservation]]
_OBSERVERS: dict[str, Observer] = {
    "moonraker": observe_moonraker,
    "prusalink": observe_prusalink,
    "octoprint": observe_octoprint,
}


def get_observer(provider: str) -> Observer:
    observer = _OBSERVERS.get(provider)
    if observer is None:
        raise ProviderError("unsupported_provider")
    return observer


@dataclass(frozen=True)
class ObservationStatus:
    freshness: Freshness
    observation: PrinterObservation | None
    observed_at: datetime | None
    error: str | None


@dataclass(frozen=True)
class MonitorConnection:
    provider: str
    target: PrinterTarget
    encrypted_key: str | None = field(repr=False)

    def api_key(self) -> str | None:
        if self.encrypted_key is None:
            return None
        try:
            if not self.encrypted_key.startswith("fernet:"):
                raise RuntimeError("Not encrypted")
            return mfa_decrypt(self.encrypted_key)
        except (RuntimeError, ValueError):
            raise ProviderError("credentials_unavailable") from None


@dataclass
class _Entry:
    connection: MonitorConnection
    observation: PrinterObservation | None = None
    observed_at: datetime | None = None
    updated: float | None = None
    next_poll: float = 0
    next_manual_refresh: float = 0
    failures: int = 0
    error: str | None = None
    pending: asyncio.Task[None] | None = None


class PrinterPreviewMonitor:
    def __init__(self, poll_io: PrinterPollIO | None = None) -> None:
        self._poll_io = poll_io
        self._entries: dict[int, _Entry] = {}
        self._limit = asyncio.Semaphore(_MAX_CONCURRENT_POLLS)
        self.activation_lock = asyncio.Lock()
        self._generations = dict.fromkeys(BETA_SETTING_KEYS, 0)
        self._probes: dict[asyncio.Task[PrinterObservation], str] = {}
        self._camera_reads: dict[asyncio.Task[bytes | None], str] = {}

    def generation(self, provider: str) -> int:
        return self._generations[provider]

    def start_probe(self, provider: str, target: PrinterTarget, key: str | None) -> asyncio.Task[PrinterObservation]:
        observer = {"prusalink": probe_prusalink, "octoprint": probe_octoprint}.get(provider)
        if observer is None:
            observer = get_observer(provider)
        task = asyncio.create_task(observer(target, key))
        self._probes[task] = provider
        task.add_done_callback(lambda done: self._probes.pop(done, None))
        return task

    def start_camera_read(self, url: str, kind: str, provider: str) -> asyncio.Task[bytes | None]:
        from backend.app.services.external_camera import capture_local_http_frame

        if len(self._camera_reads) >= 4:
            raise ProviderError("camera_busy")
        task = asyncio.create_task(capture_local_http_frame(url, kind))
        self._camera_reads[task] = provider
        task.add_done_callback(lambda done: self._camera_reads.pop(done, None))
        return task

    def discard(self, printer_id: int) -> None:
        entry = self._entries.pop(printer_id, None)
        if entry and entry.pending:
            entry.pending.cancel()

    async def disable(self, provider: str) -> None:
        await self._cancel({provider})

    async def close(self) -> None:
        await self._cancel(set(BETA_SETTING_KEYS))

    async def _cancel(self, providers: set[str]) -> None:
        for provider in providers:
            self._generations[provider] += 1
        tasks: list[asyncio.Task] = []
        for printer_id, entry in tuple(self._entries.items()):
            if entry.connection.provider in providers:
                if entry.pending is not None:
                    tasks.append(entry.pending)
                self.discard(printer_id)
        tasks.extend(task for task, provider in self._probes.items() if provider in providers)
        tasks.extend(task for task, provider in self._camera_reads.items() if provider in providers)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self._poll_io is not None and not self._entries:
            await self._poll_io.close()

    def _entry(self, printer_id: int, connection: MonitorConnection) -> _Entry:
        entry = self._entries.get(printer_id)
        if entry is None or entry.connection != connection:
            self.discard(printer_id)
            entry = self._entries[printer_id] = _Entry(connection)
        return entry

    def start_refresh(self, printer_id: int, connection: MonitorConnection) -> asyncio.Task[None] | None:
        entry = self._entry(printer_id, connection)
        now = monotonic()
        if now >= entry.next_manual_refresh:
            entry.next_manual_refresh = now + _MANUAL_REFRESH_SECONDS
            if entry.pending is None:
                entry.pending = asyncio.create_task(self._poll(entry, 0))
        return entry.pending

    def status(self, printer_id: int, connection: MonitorConnection) -> ObservationStatus:
        entry = self._entry(printer_id, connection)
        now = monotonic()
        if entry.pending is None and now >= entry.next_poll:
            # Spread snapshots requested together across several event-loop
            # turns. Pending includes the delay so a repeat read won't queue
            # another poll and disabling the beta can cancel the delayed work.
            slot = (printer_id - 1) % _MAX_CONCURRENT_POLLS
            delay = slot * _POLL_START_SPACING_SECONDS
            entry.pending = asyncio.create_task(self._poll(entry, delay))

        freshness: Freshness
        if entry.updated is None:
            freshness = "offline" if entry.error else "connecting"
        elif now - entry.updated >= _OFFLINE_SECONDS:
            freshness = "offline"
        elif entry.error or now - entry.updated >= _STALE_SECONDS:
            freshness = "stale"
        else:
            freshness = "fresh"
        return ObservationStatus(freshness, entry.observation, entry.observed_at, entry.error)

    async def _poll(self, entry: _Entry, delay: float) -> None:
        try:
            if delay:
                await asyncio.sleep(delay)
            async with self._limit:
                connection = entry.connection
                operation = get_observer(connection.provider)(connection.target, connection.api_key())
                observation = await self._poll_io.run(operation) if self._poll_io is not None else await operation
            entry.observation = observation
            entry.updated = monotonic()
            entry.observed_at = datetime.now(UTC)
            entry.error = None
            entry.failures = 0
            entry.next_poll = entry.updated + _POLL_SECONDS
        except ProviderError as error:
            entry.error = str(error)
            self._back_off(entry)
        except Exception as error:  # one adapter bug must not stop polling
            # Without this branch ``next_poll`` keeps its old value: the next
            # status() would poll again immediately, hide the failure behind an
            # unset error and leave the task exception unretrieved.
            # Type only: the traceback would repeat whatever the adapter put
            # into its exception text on every poll, and the stable code plus
            # the provider layer's own error codes are what an operator needs.
            _logger.warning("Printer poll raised %s", type(error).__name__)
            entry.error = _INTERNAL_ERROR
            self._back_off(entry)
        finally:
            entry.pending = None

    @staticmethod
    def _back_off(entry: _Entry) -> None:
        entry.failures = min(entry.failures + 1, 4)
        backoff = _POLL_SECONDS * 2 ** (entry.failures - 1)
        entry.next_poll = monotonic() + min(_MAX_BACKOFF_SECONDS, backoff + random.uniform(0, 1))


printer_preview_monitor = PrinterPreviewMonitor(PrinterPollIO())
