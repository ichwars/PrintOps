"""Find surviving file references before deleting an archive folder."""

from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import settings
from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.print_log import PrintLogEntry


async def archive_folder_in_use(db: AsyncSession, folder: Path, *, excluded_archive_ids: Sequence[int] = ()) -> bool:
    folder = folder.resolve()
    base_dir = settings.base_dir.resolve()
    paths = [folder.as_posix()]
    if folder.is_relative_to(base_dir):
        paths.append(folder.relative_to(base_dir).as_posix())
    prefixes = [prefix for path in paths for prefix in (path + "/", path.replace("/", "\\") + "\\")]

    def uses_folder(*columns):
        return or_(*(column.startswith(prefix, autoescape=True) for column in columns for prefix in prefixes))

    archives = (
        select(PrintArchive.id)
        .where(
            PrintArchive.id.not_in(excluded_archive_ids),
            uses_folder(
                PrintArchive.file_path,
                PrintArchive.thumbnail_path,
                PrintArchive.timelapse_path,
                PrintArchive.layer_timelapse_path,
                PrintArchive.source_3mf_path,
                PrintArchive.f3d_path,
            ),
        )
        .limit(1)
    )
    runs = (
        select(PrintLogEntry.id)
        .where(
            uses_folder(PrintLogEntry.thumbnail_path, PrintLogEntry.timelapse_path, PrintLogEntry.layer_timelapse_path)
        )
        .limit(1)
    )
    library = select(LibraryFile.id).where(uses_folder(LibraryFile.file_path)).limit(1)
    return (
        await db.scalar(archives) is not None
        or await db.scalar(runs) is not None
        or await db.scalar(library) is not None
    )
