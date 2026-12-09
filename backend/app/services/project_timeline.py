"""Read finished project print events from run history and legacy archives."""

from datetime import datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.permissions import Permission
from backend.app.core.row_visibility import RowVisibility, archive_read_criteria
from backend.app.models.archive import PrintArchive
from backend.app.models.print_log import PrintLogEntry
from backend.app.schemas.project import TimelineEvent

_TIMELINE_STATUSES = ("completed", "failed")


def _print_event(status: str, timestamp: datetime, description: str | None, metadata: dict) -> TimelineEvent:
    completed = status == "completed"
    return TimelineEvent(
        event_type="print_completed" if completed else "print_failed",
        timestamp=timestamp,
        title="Print completed" if completed else "Print failed",
        description=description,
        metadata=metadata,
    )


async def project_print_events(
    db: AsyncSession, project_id: int, visibility: RowVisibility, limit: int
) -> list[TimelineEvent]:
    archive_scope = archive_read_criteria(visibility)
    run_scope = visibility.criteria(
        PrintLogEntry.created_by_id,
        Permission.ARCHIVES_READ_ALL,
        Permission.ARCHIVES_READ_OWN,
        PrintLogEntry.printer_id,
    )
    run_time = func.coalesce(PrintLogEntry.completed_at, PrintLogEntry.created_at)
    # Older runs without a project snapshot inherit their archive's project.
    rows = await db.execute(
        select(PrintLogEntry, PrintArchive.print_name)
        .join(PrintArchive, PrintArchive.id == PrintLogEntry.archive_id)
        .where(
            or_(
                PrintLogEntry.project_id == project_id,
                and_(PrintLogEntry.project_id.is_(None), PrintArchive.project_id == project_id),
            ),
            PrintLogEntry.status.in_(_TIMELINE_STATUSES),
            *archive_scope,
            *run_scope,
        )
        .order_by(run_time.desc(), PrintLogEntry.id.desc())
        .limit(limit)
    )
    events = [
        _print_event(
            run.status,
            run.completed_at or run.created_at,
            run.print_name or archive_name,
            {
                "run_id": run.id,
                "archive_id": run.archive_id,
                "print_time_hours": round((run.duration_seconds or 0) / 3600, 2),
                "filament_grams": round(run.filament_used_grams or 0, 1),
            },
        )
        for run, archive_name in rows
    ]

    # A hidden run still disqualifies the archive's summary status as a
    # substitute. That status may describe the hidden run.
    history = PrintLogEntry.__table__.c
    has_finished_run = (
        select(history.id)
        .where(history.archive_id == PrintArchive.id, history.status.in_(_TIMELINE_STATUSES))
        .correlate(PrintArchive)
        .exists()
    )
    legacy_archives = await db.scalars(
        select(PrintArchive)
        .where(
            PrintArchive.project_id == project_id,
            PrintArchive.status.in_(_TIMELINE_STATUSES),
            ~has_finished_run,
            *archive_scope,
            *visibility.printer_criteria(PrintArchive.printer_id),
        )
        .order_by(func.coalesce(PrintArchive.completed_at, PrintArchive.created_at).desc(), PrintArchive.id.desc())
        .limit(limit)
    )
    for archive in legacy_archives:
        metadata: dict[str, int | float] = {"archive_id": archive.id}
        if archive.status == "completed":
            metadata["print_time_hours"] = round((archive.print_time_seconds or 0) / 3600, 2)
            metadata["filament_grams"] = round(archive.filament_used_grams or 0, 1)
        events.append(
            _print_event(archive.status, archive.completed_at or archive.created_at, archive.print_name, metadata)
        )
    return events
