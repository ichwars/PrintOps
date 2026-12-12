"""Count visible project runs joined by recorded file identity."""

from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.permissions import Permission
from backend.app.core.row_visibility import RowVisibility, archive_read_criteria, library_read_criteria
from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile, LibraryFolder
from backend.app.models.print_log import PrintLogEntry
from backend.app.models.print_queue import PrintQueueItem
from backend.app.schemas.project import ProjectFilePrintStatus

PROJECT_FAILURE_STATUSES = ("failed", "aborted", "cancelled", "stopped")


async def load_project_file_status(
    db: AsyncSession, project_id: int, visibility: RowVisibility
) -> dict[int, ProjectFilePrintStatus]:
    files = (
        LibraryFile.active()
        .with_only_columns(LibraryFile.id)
        .join(LibraryFolder, LibraryFolder.id == LibraryFile.folder_id)
        .where(LibraryFolder.project_id == project_id, *library_read_criteria(visibility))
    )
    archive_scope = archive_read_criteria(visibility)
    queued = (
        select(
            func.coalesce(PrintQueueItem.library_file_id, PrintArchive.source_library_file_id).label("file_id"),
            case((PrintQueueItem.status == "pending", "queued"), else_="printing").label("status"),
        )
        .select_from(PrintQueueItem)
        .outerjoin(PrintArchive, and_(PrintArchive.id == PrintQueueItem.archive_id, *archive_scope))
        .where(
            PrintQueueItem.project_id == project_id,
            PrintQueueItem.status.in_(("pending", "printing")),
            *visibility.criteria(
                PrintQueueItem.created_by_id,
                Permission.QUEUE_READ_ALL,
                Permission.QUEUE_READ_OWN,
                PrintQueueItem.printer_id,
            ),
        )
    )
    # A run keeps its own project snapshot even when the reusable archive moves.
    finished = (
        select(
            PrintArchive.source_library_file_id,
            case(
                (PrintLogEntry.status != "completed", "failed"),
                (PrintLogEntry.user_verdict == "reject", "rejected"),
                else_="completed",
            ),
        )
        .select_from(PrintLogEntry)
        .join(PrintArchive, PrintArchive.id == PrintLogEntry.archive_id)
        .where(
            PrintLogEntry.project_id == project_id,
            PrintLogEntry.status.in_(("completed", *PROJECT_FAILURE_STATUSES)),
            *archive_scope,
            *visibility.criteria(
                PrintLogEntry.created_by_id,
                Permission.ARCHIVES_READ_ALL,
                Permission.ARCHIVES_READ_OWN,
                PrintLogEntry.printer_id,
            ),
        )
    )
    events = queued.union_all(finished).subquery()
    rows = await db.execute(
        select(events.c.file_id, events.c.status, func.count())
        .where(events.c.file_id.in_(files))
        .group_by(events.c.file_id, events.c.status)
    )
    counts: dict[int, dict[str, int]] = {}
    for file_id, status, count in rows:
        counts.setdefault(file_id, {})[status] = count
    return {file_id: ProjectFilePrintStatus(**statuses) for file_id, statuses in counts.items()}
