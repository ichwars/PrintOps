"""Close a known-ended print without inferring an outcome or settling inventory."""

from datetime import timedelta

from sqlalchemy import delete, select, update

from backend.app.models.active_print_session import ActivePrintSession
from backend.app.models.active_print_spoolman import ActivePrintSpoolman
from backend.app.models.archive import PrintArchive
from backend.app.models.print_log import INCLUDE_OPEN_RUNS, RUN_OPEN, RUN_OUTCOME_UNKNOWN, PrintLogEntry
from backend.app.models.print_queue import PrintQueueItem
from backend.app.services.print_completion_identity import (
    _event_subtask_id,
    subtask_name_from_filename,
    subtask_names_match,
)
from backend.app.services.print_log_run import project_latest_finished_run
from backend.app.services.running_print_archive import job_id
from backend.app.services.usage_tracker import forget_matching_session
from backend.app.utils.local_time import utcnow_naive


def _matches_reported_name(expected, *reported):
    return any(
        isinstance(name, str) and name and expected and subtask_names_match(expected, subtask_name_from_filename(name))
        for name in reported
    )


async def _associated_session(db, run, archive):
    session = await db.get(ActivePrintSession, run.printer_id, populate_existing=True)
    if session is None:
        return None
    session_id, run_id = job_id(session.subtask_id), job_id(run.subtask_id)
    if session_id and run_id:
        return session if session_id == run_id else None
    # Usage is normally captured before the archive is written. Legacy recovery can
    # capture it just after the archive, so allow one second of timestamp drift.
    if (
        run.started_at is None
        or session.started_at > run.started_at + timedelta(seconds=1)
        or not any(
            _matches_reported_name(name, session.print_name)
            for name in (run.print_name, subtask_name_from_filename(archive.filename))
        )
    ):
        return None
    newer = await db.scalar(
        select(PrintLogEntry.id)
        .where(
            PrintLogEntry.printer_id == run.printer_id,
            PrintLogEntry.id != run.id,
            PrintLogEntry.started_at >= session.started_at,
        )
        .execution_options(**{INCLUDE_OPEN_RUNS: True})
        .limit(1)
    )
    return session if newer is None else None


async def close_run_without_outcome(db, archive, run):
    """Update the existing run and its session in the same transaction."""
    session = await _associated_session(db, run, archive)
    session_start = session.started_at if session is not None else None
    if session is not None:
        await db.delete(session)
    await db.execute(
        delete(ActivePrintSpoolman).where(
            ActivePrintSpoolman.printer_id == run.printer_id,
            ActivePrintSpoolman.archive_id == archive.id,
        )
    )
    if run.queue_item_id is not None:
        await db.execute(
            update(PrintQueueItem)
            .where(
                PrintQueueItem.id == run.queue_item_id,
                PrintQueueItem.archive_id == archive.id,
                PrintQueueItem.printer_id == run.printer_id,
                PrintQueueItem.status == RUN_OPEN,
            )
            .values(status=RUN_OUTCOME_UNKNOWN, completed_at=None, error_message=None, print_time_seconds=None)
        )

    run.status = RUN_OUTCOME_UNKNOWN
    run.created_at = utcnow_naive()
    run.ended_offline = True
    run.duration_unmeasured = True
    run.completed_at = run.duration_seconds = run.filament_used_grams = run.cost = run.failure_reason = None
    await project_latest_finished_run(db, archive)
    printer_id = run.printer_id
    await db.commit()
    if session_start is not None:
        forget_matching_session(printer_id, session_start)


async def is_neutrally_closed_completion(db, printer_id, data):
    """Ignore a delayed terminal report for a run already closed by the operator."""
    explicit_id = data.get("_reconciled_run_id") if data.get("_reconciled") else None
    subtask_id = _event_subtask_id(data)
    if explicit_id is None and subtask_id is None and not (data.get("filename") or data.get("subtask_name")):
        return False

    statement = (
        select(PrintLogEntry)
        .where(PrintLogEntry.printer_id == printer_id)
        .order_by(PrintLogEntry.started_at.desc().nulls_last(), PrintLogEntry.id.desc())
        .execution_options(**{INCLUDE_OPEN_RUNS: True})
        .limit(1)
    )
    if explicit_id is not None:
        return bool(
            await db.scalar(
                statement.with_only_columns(PrintLogEntry.status).where(
                    PrintLogEntry.id == explicit_id, PrintLogEntry.status == RUN_OUTCOME_UNKNOWN
                )
            )
        )
    if subtask_id is not None:
        status = await db.scalar(
            statement.with_only_columns(PrintLogEntry.status).where(PrintLogEntry.subtask_id == subtask_id)
        )
        if status is not None:
            return status == RUN_OUTCOME_UNKNOWN

    run = await db.scalar(statement)
    if run is None or run.status != RUN_OUTCOME_UNKNOWN or (subtask_id is not None and job_id(run.subtask_id)):
        return False
    # A new unarchived print can reuse the same filename. Its start evidence takes precedence.
    session = await db.get(ActivePrintSession, printer_id)
    if session is not None and session.started_at >= run.created_at:
        return False
    archive_filename = await db.scalar(select(PrintArchive.filename).where(PrintArchive.id == run.archive_id))
    return any(
        _matches_reported_name(expected, data.get("subtask_name"), data.get("filename"))
        for expected in (run.print_name, subtask_name_from_filename(archive_filename or ""))
    )
