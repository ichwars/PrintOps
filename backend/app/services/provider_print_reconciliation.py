"""Reconcile a provider job using its reserved path, time window and history ID."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import isfinite

import httpx
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.encryption import mfa_decrypt
from backend.app.core.tasks import spawn_background_task
from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer_preview import PrinterPreview
from backend.app.models.provider_dispatch import DispatchPhase, ProviderDispatchAttempt
from backend.app.services.print_confirmation import initialize_queue_outcome, reset_current_outcome
from backend.app.services.print_log import write_log_entry
from backend.app.services.printer_providers.beta import BETA_SETTING_KEYS
from backend.app.services.printer_providers.moonraker_jobs import MoonrakerJobClient
from backend.app.services.printer_providers.octoprint import OctoPrintClient, OctoPrintFile
from backend.app.services.printer_providers.octoprint_events import wait_for_terminal
from backend.app.services.printer_providers.prusalink import PrusaLinkClient, PrusaLinkUsbFile
from backend.app.services.printer_providers.transport import (
    PrinterTarget,
    ProviderError,
    printer_http_client,
    verify_timeout,
)
from backend.app.services.provider_dispatch_state import matches_reconciliation_profile
from backend.app.utils.library_files import MAX_RAW_GCODE_BYTES

_logger = logging.getLogger(__name__)
_OBSERVABLE = (
    DispatchPhase.START_WINDOW,
    DispatchPhase.ACKNOWLEDGED,
    DispatchPhase.UNKNOWN,
    DispatchPhase.PRINTING,
    DispatchPhase.PAUSED,
)
_START_GRACE = timedelta(seconds=30)
# A reservation covers the transfer itself, so it has to outlive the slowest
# accepted 64 MiB upload (see the payload-scaled device deadlines) before the
# reaper may reclaim the attempt and let a verified upload be reported as unsent.
_RESERVED_TIMEOUT = timedelta(minutes=15)
# ``mark_upload_verified`` runs before ``start`` reads the bytes back, so the
# attempt sits in UPLOADED for the whole verify pass. Its budget is therefore
# derived from that same payload-scaled deadline plus a start-argument margin;
# a guessed minute would let the reaper free a reservation mid-verify.
_UPLOADED_TIMEOUT = timedelta(seconds=verify_timeout(MAX_RAW_GCODE_BYTES) + 60)
_CLOCK_SKEW = timedelta(seconds=10)
_LIVE_STATES = {"printing": DispatchPhase.PRINTING, "paused": DispatchPhase.PAUSED}
_TERMINAL_STATES = {
    "completed": DispatchPhase.COMPLETED,
    "cancelled": DispatchPhase.CANCELLED,
    "error": DispatchPhase.FAILED,
    "klippy_shutdown": DispatchPhase.FAILED,
}


@dataclass(frozen=True)
class JobHistory:
    job_id: str | None
    phase: DispatchPhase | None
    started_at: datetime
    ended_at: datetime | None
    duration_seconds: int | None
    filament_mm: float | None


@dataclass(frozen=True)
class _HostTerminal:
    target: PrinterTarget
    encrypted_key: str
    outcome: str
    received_at: datetime


_OCTOPRINT_PHASES = {
    "completed": DispatchPhase.COMPLETED,
    "cancelled": DispatchPhase.CANCELLED,
    "failed": DispatchPhase.FAILED,
}


def _positive_number(value: object) -> float | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        if isfinite(value) and value >= 0:
            return float(value)
    except OverflowError:
        pass
    return None


def _matching_history(
    attempt: ProviderDispatchAttempt, jobs: list, earliest: datetime, latest: datetime
) -> JobHistory | None:
    start_floor = earliest.replace(tzinfo=UTC).timestamp()
    ceiling = latest.replace(tzinfo=UTC).timestamp()
    matches = set()
    for entry in jobs:
        if (
            not isinstance(entry, dict)
            or entry.get("filename") != attempt.remote_path
            or entry.get("exists") is not True
        ):
            continue
        job_id = entry.get("job_id")
        if not isinstance(job_id, str) or not job_id.isascii() or not job_id.isalnum() or len(job_id) > 100:
            continue
        if attempt.external_job_id is not None and job_id != attempt.external_job_id:
            continue
        start = _positive_number(entry.get("start_time"))
        if start is None or not start_floor <= start <= ceiling:
            continue
        end = _positive_number(entry.get("end_time"))
        state = entry.get("status")
        phase = _TERMINAL_STATES.get(state) if isinstance(state, str) else None
        if phase is not None and (end is None or not start <= end <= ceiling):
            continue
        seconds = _positive_number(entry.get("print_duration"))
        duration = int(seconds) if seconds is not None and end is not None and seconds <= end - start + 1 else None
        matches.add(
            JobHistory(
                job_id=job_id,
                phase=phase,
                started_at=datetime.fromtimestamp(start, UTC).replace(tzinfo=None),
                ended_at=datetime.fromtimestamp(end, UTC).replace(tzinfo=None)
                if phase is not None and end is not None
                else None,
                duration_seconds=duration,
                filament_mm=_positive_number(entry.get("filament_used")),
            )
        )
    return next(iter(matches)) if len(matches) == 1 else None


async def _prusalink_evidence(
    jobs: PrusaLinkClient, attempt: ProviderDispatchAttempt
) -> tuple[DispatchPhase | None, JobHistory | None]:
    if not attempt.remote_file_alias:
        return None, None
    expected_file = PrusaLinkUsbFile(attempt.remote_path, attempt.remote_file_alias)
    try:
        snapshot = await jobs.observe()
    except ProviderError:
        snapshot = None
    if snapshot is not None:
        job_id = snapshot.current_job_id
        phase = _LIVE_STATES.get(snapshot.observation.activity)
        if (
            phase is not None
            and job_id is not None
            and snapshot.current_job_state == snapshot.observation.activity.upper()
            and snapshot.current_usb_file == expected_file
            and attempt.external_job_id in (None, str(job_id))
        ):
            started_at = attempt.observed_started_at or datetime.now(UTC).replace(tzinfo=None)
            return phase, JobHistory(str(job_id), None, started_at, None, None, None)

    job_id_str = attempt.external_job_id
    if not job_id_str or not job_id_str.isdecimal() or attempt.observed_started_at is None:
        return None, None
    try:
        outcome = await jobs.terminal_job(int(job_id_str), expected_file.long_name, expected_file.short_name)
    except ProviderError:
        return None, None
    if outcome is None:
        return None, None
    end = datetime.now(UTC).replace(tzinfo=None)
    phase = DispatchPhase.COMPLETED if outcome == "completed" else DispatchPhase.CANCELLED
    return None, JobHistory(job_id_str, phase, attempt.observed_started_at, end, None, None)


async def _octoprint_evidence(
    jobs: OctoPrintClient, attempt: ProviderDispatchAttempt, window: datetime
) -> tuple[DispatchPhase | None, JobHistory | None]:
    try:
        snapshot = await jobs.observe()
    except ProviderError:
        snapshot = None
    if snapshot is not None and snapshot.current_file == OctoPrintFile("local", attempt.remote_path):
        phase = _LIVE_STATES.get(snapshot.observation.activity)
        if phase is not None:
            return phase, None
    started_at = attempt.observed_started_at or window
    try:
        finished_at = await jobs.completed_at(
            attempt.remote_path,
            start_epoch=started_at.replace(tzinfo=UTC).timestamp(),
            observed_epoch=datetime.now(UTC).timestamp(),
        )
    except ProviderError:
        return None, None
    if finished_at is None:
        return None, None
    ended_at = datetime.fromtimestamp(finished_at, UTC).replace(tzinfo=None)
    return None, JobHistory(None, DispatchPhase.COMPLETED, started_at, ended_at, None, None)


async def _current_preview(db: AsyncSession, attempt: ProviderDispatchAttempt) -> PrinterPreview | None:
    preview = await db.scalar(select(PrinterPreview).where(PrinterPreview.printer_id == attempt.printer_id))
    if preview is None or not matches_reconciliation_profile(preview, attempt):
        return None
    return preview


async def reconcile_provider_attempt(
    sessions: async_sessionmaker[AsyncSession],
    client: httpx.AsyncClient,
    attempt_id: str,
    *,
    octoprint_terminal: _HostTerminal | None = None,
) -> DispatchPhase | None:
    """Observe a persisted attempt after reconnect. This path sends no commands."""
    async with sessions() as db:
        attempt = await db.get(ProviderDispatchAttempt, attempt_id)
        if (
            attempt is None
            or attempt.provider not in BETA_SETTING_KEYS
            or attempt.phase not in _OBSERVABLE
            or attempt.start_window_at is None
        ):
            return None
        preview = await _current_preview(db, attempt)
        if preview is None:
            return None
        encrypted_key = preview.encrypted_key
        connection = PrinterTarget(
            preview.url,
            preview.address,
            prusalink_bgcode=attempt.provider == "prusalink" and attempt.is_bgcode,
        )
        key = mfa_decrypt(preview.encrypted_key) if preview.encrypted_key else None

    sampled_at = datetime.now(UTC).replace(tzinfo=None)
    if attempt.provider == "prusalink":
        try:
            prusa = PrusaLinkClient(client, connection, api_key=key)
            live_phase, history = await _prusalink_evidence(prusa, attempt)
        except ProviderError:
            live_phase = history = None
    elif attempt.provider == "octoprint":
        try:
            octoprint = OctoPrintClient(client, connection, key)
            live_phase, history = await _octoprint_evidence(octoprint, attempt, attempt.start_window_at)
            if (
                not live_phase
                and history is None
                and octoprint_terminal is not None
                and octoprint_terminal.target == connection
                and octoprint_terminal.encrypted_key == encrypted_key
                and (started_at := attempt.observed_started_at) is not None
                and attempt.start_window_at <= started_at <= octoprint_terminal.received_at <= sampled_at
                and (terminal_phase := _OCTOPRINT_PHASES.get(octoprint_terminal.outcome)) is not None
            ):
                history = JobHistory(None, terminal_phase, started_at, octoprint_terminal.received_at, None, None)
        except ProviderError:
            live_phase = history = None
    else:
        earliest = attempt.start_window_at - _CLOCK_SKEW
        moonraker = MoonrakerJobClient(client, connection, key)
        try:
            state, filename, _ = await moonraker.observe_job()
        except ProviderError:
            state = filename = None
        try:
            jobs = await moonraker.observe_history(earliest.replace(tzinfo=UTC).timestamp())
        except ProviderError:
            jobs = []
        latest = datetime.now(UTC).replace(tzinfo=None) + _CLOCK_SKEW
        history = _matching_history(attempt, jobs, earliest, latest)
        live_phase = _LIVE_STATES.get(state) if state and filename == attempt.remote_path else None
    observed_at = datetime.now(UTC).replace(tzinfo=None)
    if live_phase:
        # A contradictory old terminal entry cannot close a freshly active job.
        history = history if history and history.phase is None else None
        phase = live_phase
    elif history is not None and history.phase is not None:
        phase = history.phase
    elif observed_at - attempt.start_window_at >= _START_GRACE:
        phase = DispatchPhase.UNKNOWN
    else:
        return None

    async with sessions() as db:
        # Serialize using a compare-and-set on the persisted sample and phase;
        # observations from overlapping workers may finish out of order.
        values = {"last_observed_at": sampled_at, "phase": phase}
        if phase != DispatchPhase.UNKNOWN:
            values["observed_started_at"] = func.coalesce(
                ProviderDispatchAttempt.observed_started_at, history.started_at if history else observed_at
            )
            if history is not None:
                values["external_job_id"] = history.job_id
        if history is not None and phase in _TERMINAL_STATES.values():
            values["closed_at"] = history.ended_at
            values["filament_mm"] = history.filament_mm
        current = await db.scalar(
            update(ProviderDispatchAttempt)
            .where(
                ProviderDispatchAttempt.id == attempt_id,
                ProviderDispatchAttempt.phase.in_(_OBSERVABLE),
                or_(
                    ProviderDispatchAttempt.last_observed_at.is_(None),
                    ProviderDispatchAttempt.last_observed_at < sampled_at,
                ),
                ProviderDispatchAttempt.external_job_id.is_not_distinct_from(attempt.external_job_id),
            )
            .values(**values)
            .returning(ProviderDispatchAttempt)
        )
        if current is None:
            return None
        if phase in (DispatchPhase.PRINTING, DispatchPhase.PAUSED):
            await _observe_queue_start(db, current)
        elif history is not None and phase in _TERMINAL_STATES.values():
            await _observe_queue_end(db, current, history)
        await db.commit()
    return phase


async def _observe_queue_start(db: AsyncSession, attempt: ProviderDispatchAttempt) -> None:
    await db.execute(
        update(PrintQueueItem)
        .where(
            PrintQueueItem.id == attempt.queue_id,
            PrintQueueItem.printer_id == attempt.printer_id,
            PrintQueueItem.status == "pending",
        )
        .values(
            status="printing",
            started_at=attempt.observed_started_at,
            waiting_reason=None,
            archive_id=attempt.archive_id,
        )
    )


async def _observe_queue_end(db: AsyncSession, attempt: ProviderDispatchAttempt, history: JobHistory) -> None:
    status = attempt.phase
    item = await db.scalar(
        select(PrintQueueItem)
        .where(
            PrintQueueItem.id == attempt.queue_id,
            PrintQueueItem.printer_id == attempt.printer_id,
            PrintQueueItem.status.in_(("printing", "pending")),
        )
        .with_for_update()
    )
    archive = await db.scalar(
        select(PrintArchive)
        .where(PrintArchive.id == attempt.archive_id, PrintArchive.deleted_at.is_(None))
        .with_for_update()
    )
    if item is not None:
        item.status = status
        item.started_at = history.started_at
        item.completed_at = history.ended_at
        item.waiting_reason = None
        if archive is not None:
            item.archive_id = archive.id
        if status == "completed" and item.library_file_id is not None:
            await db.execute(
                update(LibraryFile)
                .where(LibraryFile.id == item.library_file_id)
                .values(print_count=func.coalesce(LibraryFile.print_count, 0) + 1, last_printed_at=history.ended_at)
            )

    if archive is not None and archive.printer_id == attempt.printer_id:
        reset_current_outcome(archive)
        if item is not None:
            await initialize_queue_outcome(db, item, archive)
        archive.status = status
        archive.started_at = history.started_at
        archive.completed_at = history.ended_at
        if history.duration_seconds is not None:
            # PrusaLink and OctoPrint report no duration; keep whatever the
            # trigger already established instead of zeroing the print time.
            archive.print_time_seconds = history.duration_seconds
        # The provider reports length in millimetres. Neither that value nor
        # a slicer estimate is evidence of measured weight.
        archive.filament_used_grams = None

    binding = item.raw_gcode_binding if item is not None else None
    run = await write_log_entry(
        db,
        status=status,
        provider_attempt_id=attempt.id,
        archive_id=archive.id if archive else None,
        queue_item_id=item.id if item else None,
        printer_id=attempt.printer_id,
        printer_name=binding.get("printer_name") if binding else None,
        print_name=archive.print_name if archive else None,
        started_at=history.started_at,
        completed_at=history.ended_at,
        filament_type=binding.get("material") if binding else None,
        created_by_id=attempt.owner_id,
        duration_unmeasured=history.duration_seconds is None,
    )
    if history.duration_seconds is not None:
        # ``write_log_entry`` already derived the elapsed time from the start and
        # end it was given; only a provider-reported duration may replace it.
        run.duration_seconds = history.duration_seconds


async def _watch_octoprint(sessions: async_sessionmaker[AsyncSession], attempt_id: str) -> None:
    async with sessions() as db:
        attempt = await db.get(ProviderDispatchAttempt, attempt_id)
        if (
            attempt is None
            or attempt.provider != "octoprint"
            or attempt.phase not in (DispatchPhase.PRINTING, DispatchPhase.PAUSED)
            or attempt.observed_started_at is None
        ):
            return
        preview = await _current_preview(db, attempt)
        if preview is None or not preview.encrypted_key:
            return
        target = PrinterTarget(preview.url, preview.address)
        encrypted_key = preview.encrypted_key
        expected_file = OctoPrintFile("local", attempt.remote_path)
    try:
        async with printer_http_client() as client:
            outcome = await wait_for_terminal(client, target, mfa_decrypt(encrypted_key), expected_file)
        if outcome is not None:
            terminal = _HostTerminal(target, encrypted_key, outcome, datetime.now(UTC).replace(tzinfo=None))
            async with printer_http_client() as client:
                await reconcile_provider_attempt(sessions, client, attempt_id, octoprint_terminal=terminal)
    except (ProviderError, RuntimeError):
        pass


async def _reconciliation_cycle(sessions: async_sessionmaker[AsyncSession]) -> list[str]:
    async with sessions() as db:
        now = datetime.now(UTC).replace(tzinfo=None)
        expired = await db.scalars(
            select(ProviderDispatchAttempt.id).where(
                or_(
                    (
                        (ProviderDispatchAttempt.phase == DispatchPhase.RESERVED)
                        & (ProviderDispatchAttempt.reserved_at < now - _RESERVED_TIMEOUT)
                    ),
                    (
                        (ProviderDispatchAttempt.phase == DispatchPhase.UPLOADED)
                        & (
                            func.coalesce(ProviderDispatchAttempt.uploaded_at, ProviderDispatchAttempt.reserved_at)
                            < now - _UPLOADED_TIMEOUT
                        )
                    ),
                ),
            )
        )
        expired_ids = expired.all()
        active = await db.execute(
            select(ProviderDispatchAttempt.id, ProviderDispatchAttempt.provider)
            .join(PrinterPreview, PrinterPreview.printer_id == ProviderDispatchAttempt.printer_id)
            .where(
                ProviderDispatchAttempt.phase.in_(_OBSERVABLE),
                ProviderDispatchAttempt.start_window_at.is_not(None),
                PrinterPreview.provider == ProviderDispatchAttempt.provider,
                ProviderDispatchAttempt.provider.in_(BETA_SETTING_KEYS),
                or_(
                    case(
                        (ProviderDispatchAttempt.is_bgcode, PrinterPreview.approved_bgcode_profile_sha256),
                        else_=PrinterPreview.approved_dispatch_profile_sha256,
                    )
                    == ProviderDispatchAttempt.profile_sha256,
                    ProviderDispatchAttempt.approval_revoked.is_(True),
                ),
            )
            .order_by(ProviderDispatchAttempt.last_observed_at.asc().nullsfirst(), ProviderDispatchAttempt.reserved_at)
            .limit(12)
        )
        active_attempts = active.tuples().all()
    if expired_ids:
        async with sessions() as db:
            await db.execute(
                update(ProviderDispatchAttempt)
                .where(
                    ProviderDispatchAttempt.id.in_(expired_ids),
                    ProviderDispatchAttempt.phase.in_((DispatchPhase.RESERVED, DispatchPhase.UPLOADED)),
                )
                .values(phase=DispatchPhase.NOT_STARTED, closed_at=datetime.now(UTC).replace(tzinfo=None))
            )
            await db.commit()
    if not active_attempts:
        return []
    limit = asyncio.Semaphore(4)
    async with printer_http_client() as client:

        async def observe(attempt_id: str) -> DispatchPhase | None:
            async with limit:
                try:
                    return await reconcile_provider_attempt(sessions, client, attempt_id)
                except Exception:
                    _logger.exception("Could not reconcile an active provider attempt")
                    return None

        states = await asyncio.gather(*(observe(attempt_id) for attempt_id, _ in active_attempts))
    return [
        attempt_id
        for (attempt_id, provider), state in zip(active_attempts, states, strict=True)
        if provider == "octoprint" and state in (DispatchPhase.PRINTING, DispatchPhase.PAUSED)
    ]


class ProviderReconciliation:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._event_tasks: dict[str, asyncio.Task] = {}

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = spawn_background_task(self._run(), name="provider-print-reconciliation")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        await self._refresh_event_tasks(None, [])

    async def _refresh_event_tasks(self, sessions: async_sessionmaker[AsyncSession] | None, active: list[str]) -> None:
        closing = [self._event_tasks.pop(attempt_id) for attempt_id in self._event_tasks.keys() - set(active)]
        for task in closing:
            task.cancel()
        await asyncio.gather(*closing, return_exceptions=True)
        if sessions is None:
            return
        for attempt_id in active:
            if len(self._event_tasks) >= 4:
                break
            if attempt_id not in self._event_tasks:
                self._event_tasks[attempt_id] = spawn_background_task(
                    self._watch_with_backoff(sessions, attempt_id), name="provider-terminal-events"
                )

    async def _watch_with_backoff(self, sessions: async_sessionmaker[AsyncSession], attempt_id: str) -> None:
        try:
            while True:
                await _watch_octoprint(sessions, attempt_id)
                await asyncio.sleep(30)
        finally:
            if self._event_tasks.get(attempt_id) is asyncio.current_task():
                del self._event_tasks[attempt_id]

    async def _run(self) -> None:
        from backend.app.core import database

        while True:
            try:
                active = await _reconciliation_cycle(database.async_session)
                await self._refresh_event_tasks(database.async_session, active)
            except Exception:
                _logger.exception("Could not poll provider dispatch attempts")
            await asyncio.sleep(10)


provider_reconciliation = ProviderReconciliation()
