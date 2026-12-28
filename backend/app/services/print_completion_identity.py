"""Match printer completion events to queue jobs and recover stranded rows."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import select, update

from backend.app.core.database import async_session
from backend.app.models.active_print_session import ActivePrintSession
from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.print_log import INCLUDE_OPEN_RUNS, RUN_OUTCOME_UNKNOWN, PrintLogEntry
from backend.app.models.print_queue import PrintQueueItem
from backend.app.services.printer_manager import printer_manager
from backend.app.utils.local_time import to_naive_utc

logger = logging.getLogger(__name__)

STRANDED_PRINTING_GRACE_SECONDS = 300.0
STRANDED_START_LOST_MESSAGE = "Print start never reached the printer, so the job was closed as failed"
_TRUNCATION_MARKER = "..."
_TERMINAL_QUEUE_STATUS = {"FINISH": "completed", "FAILED": "failed"}
# A connected printer outside every printing state: a job on it has ended.
_SETTLED_PRINTER_STATES = frozenset({"FINISH", "FAILED", "IDLE"})
# What the stranded row's own record and the printer state prove about its start.
PRINT_START_PROVEN = "proven"
PRINT_START_AMBIGUOUS = "ambiguous"
PRINT_START_UNKNOWN = "unknown"


def subtask_name_from_filename(filename: str) -> str:
    """Recover the printer-facing subtask name from an archive filename."""
    name = PurePosixPath(filename).name
    for suffix in (".3mf", ".gcode"):
        if name.lower().endswith(suffix):
            name = name[: -len(suffix)]
    return name


def _normalise_subtask_name(name: str) -> str:
    return name.strip().replace(" ", "_").strip("_").casefold()


def subtask_names_match(expected: str, observed: str) -> bool:
    """Compare names using the printer's whitespace and truncation rules."""
    expected_n = _normalise_subtask_name(expected)
    observed_n = _normalise_subtask_name(observed)
    if expected_n == observed_n:
        return True
    for full, cut in ((expected_n, observed_n), (observed_n, expected_n)):
        if not cut.endswith(_TRUNCATION_MARKER):
            continue
        kept = cut[: -len(_TRUNCATION_MARKER)].rstrip("_")
        if kept and full.startswith(kept):
            return True
    return False


def _event_subtask_id(data: dict) -> str | None:
    value = data.get("subtask_id")
    if value is None and isinstance(data.get("raw_data"), dict):
        raw = data["raw_data"]
        payload = raw.get("print") if isinstance(raw.get("print"), dict) else raw
        value = payload.get("subtask_id")
    value = str(value).strip() if value is not None else ""
    return value if value not in ("", "0") else None


async def completion_belongs_to_queue_item(
    db,
    item: PrintQueueItem,
    data: dict,
    *,
    event_archive_id: int | None,
) -> bool:
    """Reject only a positive identity disagreement with the printing row."""
    item_archive_id = item.archive_id
    if isinstance(item_archive_id, int) and isinstance(event_archive_id, int):
        if item_archive_id != event_archive_id:
            logger.warning(
                "Ignoring completion for archive %s: queue item %s is printing archive %s",
                event_archive_id,
                item.id,
                item_archive_id,
            )
            return False
    if not isinstance(item_archive_id, int):
        return True

    archive = await db.get(PrintArchive, item_archive_id)
    if archive is None or not isinstance(getattr(archive, "filename", None), str):
        return True

    expected_subtask_id = str(archive.subtask_id).strip() if archive.subtask_id else None
    observed_subtask_id = _event_subtask_id(data)
    if expected_subtask_id and observed_subtask_id:
        if expected_subtask_id == observed_subtask_id:
            return True
        logger.warning(
            "Ignoring completion for queue item %s: subtask id %r does not match %r",
            item.id,
            observed_subtask_id,
            expected_subtask_id,
        )
        return False

    # Archive equality is a strong match, but not strong enough to override
    # the conflicting subtask-ID check above: reprints intentionally reuse an
    # archive while the printer assigns a fresh ID to each run.
    if item_archive_id == event_archive_id:
        return True

    subtask = data.get("subtask_name")
    observed_names = [subtask, subtask_name_from_filename(subtask)] if isinstance(subtask, str) and subtask else []
    if isinstance(data.get("filename"), str) and data["filename"]:
        observed_names.append(subtask_name_from_filename(data["filename"]))
    if not observed_names:
        return True
    expected_names = [
        name
        for name in (getattr(archive, "print_name", None), subtask_name_from_filename(archive.filename))
        if isinstance(name, str) and name
    ]
    if not expected_names or any(
        subtask_names_match(expected, observed) for expected in expected_names for observed in observed_names
    ):
        return True

    logger.warning(
        "Ignoring completion for queue item %s: archive %s names %r do not match event names %r",
        item.id,
        archive.id,
        expected_names,
        observed_names,
    )
    return False


async def update_queue_status_for_completion(
    db,
    *,
    printer_id: int,
    data: dict,
    event_archive_id: int | None,
    failure_summary: str,
    bump_usage,
) -> tuple[int, str, bool] | None:
    """Update only the printing row positively matched to this completion."""
    result = await db.execute(
        select(PrintQueueItem).where(
            PrintQueueItem.printer_id == printer_id,
            PrintQueueItem.status == "printing",
            PrintQueueItem.raw_gcode_binding.is_(None),
        )
    )
    items = list(result.scalars().all())
    if len(items) > 1:
        logger.warning(
            "BUG: Multiple queue items in 'printing' status for printer %s: %s",
            printer_id,
            [(item.id, item.archive_id, item.library_file_id) for item in items],
        )
    item = items[0] if items else None
    if item is None or not await completion_belongs_to_queue_item(db, item, data, event_archive_id=event_archive_id):
        return None

    queue_status = data.get("status", "completed")
    if queue_status == "aborted":
        queue_status = "cancelled"
    item.status = queue_status
    item.completed_at = datetime.now(timezone.utc)
    if queue_status == "failed" and not item.error_message:
        item.error_message = failure_summary
    await bump_usage(db, item, queue_status)
    await db.commit()
    logger.info("Updated queue item %s status to %s", item.id, queue_status)
    return item.id, queue_status, item.auto_off_after


async def bump_library_file_usage_if_completed(db, item: PrintQueueItem, queue_status: str) -> None:
    """Record successful use of a library-backed queue item."""
    if queue_status != "completed" or item.library_file_id is None:
        return
    library_file = await db.scalar(select(LibraryFile).where(LibraryFile.id == item.library_file_id))
    if library_file is None:
        return
    library_file.print_count = (library_file.print_count or 0) + 1
    library_file.last_printed_at = datetime.now(timezone.utc)


def terminal_queue_status(state: Any) -> str | None:
    """Return the queue status proven by a connected terminal printer state."""
    if state is None or not getattr(state, "connected", False):
        return None
    return _TERMINAL_QUEUE_STATUS.get(str(getattr(state, "state", "")).upper())


def settled_printer_state(state: Any) -> bool:
    """Return whether a connected printer is not printing, so any job on it ended."""
    if state is None or not getattr(state, "connected", False):
        return False
    return str(getattr(state, "state", "")).upper() in _SETTLED_PRINTER_STATES


def _reported_name_matches(expected: str, reported: list[Any]) -> bool:
    return any(
        isinstance(name, str) and name and subtask_names_match(expected, subtask_name_from_filename(name))
        for name in reported
    )


async def _expected_job_identity(db, item: PrintQueueItem) -> tuple[list[str], str | None]:
    """Return the names and printer-side subtask id this job's print would report."""
    archive = await db.get(PrintArchive, item.archive_id) if item.archive_id is not None else None
    if archive is not None:
        names = [getattr(archive, "print_name", None), subtask_name_from_filename(archive.filename or "")]
        subtask_id = str(archive.subtask_id).strip() if archive.subtask_id else None
        return [name for name in names if isinstance(name, str) and name], subtask_id
    if item.library_file_id is not None:
        filename = await db.scalar(select(LibraryFile.filename).where(LibraryFile.id == item.library_file_id))
        if isinstance(filename, str) and filename:
            return [subtask_name_from_filename(filename)], None
    return [], None


async def _previous_job_uses_same_file(db, item: PrintQueueItem) -> bool:
    """Whether the printer's last finished job on this printer was the same file.

    A reprint then leaves the printer's reported name identical for both jobs,
    so that name cannot prove which of them ran.
    """
    previous = await db.scalar(
        select(PrintQueueItem)
        .where(
            PrintQueueItem.printer_id == item.printer_id,
            PrintQueueItem.id != item.id,
            PrintQueueItem.status.not_in(("pending", "printing")),
        )
        .order_by(PrintQueueItem.completed_at.desc().nullslast(), PrintQueueItem.id.desc())
        .limit(1)
    )
    if previous is None:
        return False
    if item.archive_id is not None:
        return item.archive_id == previous.archive_id
    return item.library_file_id is not None and item.library_file_id == previous.library_file_id


def _start_may_still_be_in_flight(item: PrintQueueItem, now: datetime) -> bool:
    """Whether this start is younger than the grace, so it may still arrive.

    The in-process watchdog reverts an unacknowledged start after 90 s + 180 s,
    which is shorter than the grace. A row younger than that cannot be lost yet.
    """
    started_at = to_naive_utc(item.started_at)
    if started_at is None:
        return False
    return (now.replace(tzinfo=None) - started_at).total_seconds() < STRANDED_PRINTING_GRACE_SECONDS


async def _notify_lost_start(db, item_id: int) -> None:
    """Tell the configured providers why a job was closed as failed."""
    try:
        from backend.app.models.printer import Printer
        from backend.app.services.notification_service import notification_service

        item = await db.get(PrintQueueItem, item_id)
        if item is None:
            return
        names, _subtask_id = await _expected_job_identity(db, item)
        await notification_service.on_queue_job_failed(
            job_name=names[0] if names else f"Job #{item_id}",
            printer_id=item.printer_id,
            printer_name=await db.scalar(select(Printer.name).where(Printer.id == item.printer_id)),
            reason=STRANDED_START_LOST_MESSAGE,
            db=db,
        )
    except Exception as exc:
        logger.warning("Queue item %s: lost-start notification failed: %s", item_id, exc)


async def queue_item_print_start_evidence(db, item: PrintQueueItem, state: Any) -> str:
    """Report what proves that this queue item's print began.

    The row is committed as "printing" before the start command is published, so
    after a restart it proves nothing on its own. A run opened for this job
    (open runs are hidden from ORM queries), a persisted print session, or a
    printer naming this job prove that the print ran. A name that also fits the
    previous job of the same file proves nothing either way: the whole print may
    have happened while the server was down.
    """
    started_at = to_naive_utc(item.started_at)
    conditions = [PrintLogEntry.queue_item_id == item.id]
    if started_at is not None:
        conditions.append(PrintLogEntry.started_at >= started_at)
    run = await db.scalar(
        select(PrintLogEntry.id).where(*conditions).execution_options(**{INCLUDE_OPEN_RUNS: True}).limit(1)
    )
    if run is not None:
        return PRINT_START_PROVEN

    names, subtask_id = await _expected_job_identity(db, item)
    session = await db.get(ActivePrintSession, item.printer_id)
    if session is not None and (started_at is None or (session.started_at or datetime.min) >= started_at):
        session_subtask = str(session.subtask_id).strip() if session.subtask_id else None
        if subtask_id and session_subtask and subtask_id == session_subtask:
            return PRINT_START_PROVEN
        if any(_reported_name_matches(name, [session.print_name]) for name in names):
            return PRINT_START_PROVEN

    reported = [
        getattr(state, "subtask_name", None),
        getattr(state, "current_print", None),
        getattr(state, "gcode_file", None),
    ]
    if not any(_reported_name_matches(name, reported) for name in names):
        return PRINT_START_UNKNOWN
    if await _previous_job_uses_same_file(db, item):
        return PRINT_START_AMBIGUOUS
    return PRINT_START_PROVEN


async def clear_stale_dispatch_claims(session_factory=async_session) -> None:
    """Clear dispatch claims left behind by a process restart."""
    try:
        async with session_factory() as db:
            result = await db.execute(
                update(PrintQueueItem).where(PrintQueueItem.dispatching_at.is_not(None)).values(dispatching_at=None)
            )
            await db.commit()
            if result.rowcount:
                logger.info("Cleared %d stale queue dispatch claim(s)", result.rowcount)
    except Exception as exc:
        logger.error("Failed to clear stale queue dispatch claims: %s", exc)


class StrandedPrintRecovery:
    """Close printing rows that remain stranded after a terminal state."""

    def __init__(
        self,
        *,
        session_factory: Callable = async_session,
        status_getter: Callable[[int], Any] = printer_manager.get_status,
        monotonic: Callable[[], float] = time.monotonic,
        plate_clear_setter: Callable[[int, bool], None] = printer_manager.set_awaiting_plate_clear,
        bump_usage: Callable = bump_library_file_usage_if_completed,
        on_close: Callable[[int], None] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._status_getter = status_getter
        self._monotonic = monotonic
        self._plate_clear_setter = plate_clear_setter
        self._bump_usage = bump_usage
        self._on_close = on_close
        self._terminal_since: dict[int, float] = {}

    async def tick(self) -> None:
        try:
            await self._tick()
        except Exception as exc:
            logger.error("Failed to recover stranded printing queue items: %s", exc)

    async def _tick(self) -> None:
        async with self._session_factory() as db:
            result = await db.execute(
                select(PrintQueueItem)
                .where(PrintQueueItem.status == "printing")
                .where(PrintQueueItem.printer_id.is_not(None), PrintQueueItem.raw_gcode_binding.is_(None))
            )
            items = list(result.scalars().all())
            if not items:
                self._terminal_since.clear()
                return

            now = self._monotonic()
            closed_at = datetime.now(timezone.utc)
            seen_printers: set[int] = set()
            closed_ids = []
            lost_start_ids = []
            for item in items:
                printer_id = item.printer_id
                seen_printers.add(printer_id)
                state = self._status_getter(printer_id)
                if not settled_printer_state(state) or _start_may_still_be_in_flight(item, closed_at):
                    self._terminal_since.pop(printer_id, None)
                    continue
                since = self._terminal_since.setdefault(printer_id, now)
                if now - since < STRANDED_PRINTING_GRACE_SECONDS:
                    continue
                evidence = await queue_item_print_start_evidence(db, item, state)
                status = terminal_queue_status(state) if evidence == PRINT_START_PROVEN else None
                # Raise the in-memory dispatch gate before the row stops being
                # "printing". The manager also persists and broadcasts it.
                self._plate_clear_setter(printer_id, True)
                if status is not None:
                    item.status = status
                    item.completed_at = closed_at
                    await self._bump_usage(db, item, status)
                elif evidence != PRINT_START_UNKNOWN:
                    # The print ran but ended without telling us how, or the
                    # printer's name fits the previous job of the same file too:
                    # close it like an operator's neutral closure, counting no print.
                    item.status = RUN_OUTCOME_UNKNOWN
                    item.completed_at = None
                    item.error_message = None
                else:
                    # Never back to pending: the plate may be occupied.
                    item.status = "failed"
                    item.error_message = STRANDED_START_LOST_MESSAGE
                    item.completed_at = closed_at
                    item.color_substitutions = None
                    lost_start_ids.append(item.id)
                self._terminal_since.pop(printer_id, None)
                closed_ids.append(item.id)
                logger.warning(
                    "Recovered queue item %s as %s after printer %s remained %s for %.0fs",
                    item.id,
                    item.status,
                    printer_id,
                    str(getattr(state, "state", "")),
                    now - since,
                )
            for printer_id in set(self._terminal_since) - seen_printers:
                self._terminal_since.pop(printer_id, None)
            if closed_ids:
                await db.commit()
                from backend.app.services.print_batch import refresh_batches_after

                await refresh_batches_after(closed_ids)
                for item_id in lost_start_ids:
                    await _notify_lost_start(db, item_id)
                if self._on_close:
                    for item_id in closed_ids:
                        self._on_close(item_id)
