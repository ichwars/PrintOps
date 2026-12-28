"""Choose an existing archive for the exact file selected by a queue dispatch."""

import asyncio
import json
import logging
from pathlib import Path
from weakref import WeakValueDictionary

from sqlalchemy import or_, select, text

from backend.app.core.config import settings
from backend.app.models.archive import PrintArchive
from backend.app.models.printer import PrinterIdentity
from backend.app.services.archive import ArchiveService
from backend.app.services.printer_providers.beta import raw_gcode_format_allowed
from backend.app.services.queue_source_metadata import resolve_verified_raw_gcode
from backend.app.utils.library_files import RawGcodeError
from backend.app.utils.safe_path import PathTraversalError, safe_join_under

_locks: WeakValueDictionary[tuple, asyncio.Lock] = WeakValueDictionary()
logger = logging.getLogger(__name__)


def cleanup_consumed_library_files(queue_item_id: int, paths: list[Path]) -> None:
    for path in paths:
        try:
            if path.exists():
                path.unlink()
        except OSError as cleanup_err:
            logger.warning(
                "TRANSIENT_LIBRARY_FILE_ORPHAN %s",
                json.dumps(
                    {"queue_item_id": queue_item_id, "path": str(path), "error": str(cleanup_err)}, sort_keys=True
                ),
            )


def _matches_archived_bytes(file_path: str, content_hash: str, size: int | None = None) -> bool:
    if not file_path:
        return False
    try:
        archive_file = safe_join_under(settings.base_dir, file_path, http=False)
        return (
            archive_file.is_file()
            and (
                size is None
                or (archive_file.is_relative_to(settings.archive_dir.resolve()) and archive_file.stat().st_size == size)
            )
            and ArchiveService.compute_file_hash(archive_file) == content_hash
        )
    except (PathTraversalError, OSError):
        return False


async def archive_raw_gcode_dispatch(db, item, expected_sha256: str) -> PrintArchive:
    """Reuse a verified original only for the same source, owner, project and printer."""
    if item.printer_id is None or item.created_by_id is None:
        raise RawGcodeError("Raw G-code dispatch requires an explicit printer and owner.")
    file_type = (item.raw_gcode_binding or {}).get("file_type", "gcode")
    if file_type == "bgcode":
        target_provider = await db.scalar(select(PrinterIdentity.provider).where(PrinterIdentity.id == item.printer_id))
        if not raw_gcode_format_allowed(target_provider or "", file_type):
            raise RawGcodeError("The target has no binary G-code provider.")
    source = await resolve_verified_raw_gcode(db, item, expected_sha256, allow_bgcode=file_type == "bgcode")
    if source.file_type != file_type:
        raise RawGcodeError("The selected G-code source format has changed.")
    if source.archive_id is not None:
        provider = await db.scalar(select(PrinterIdentity.provider).where(PrinterIdentity.id == item.printer_id))
        if provider in (None, "bambu"):
            raise RawGcodeError("The target has no raw G-code provider.")
        archive = await db.get(PrintArchive, source.archive_id)
        if archive is None:
            raise RawGcodeError("The raw G-code archive no longer exists.")
        return archive

    identity = (
        "raw-gcode" if source.file_type == "gcode" else "bgcode",
        source.sha256,
        source.library_file_id,
        item.printer_id,
        item.created_by_id,
        item.project_id,
    )
    lock = _locks.setdefault(identity, asyncio.Lock())
    async with lock:
        if db.get_bind().dialect.name == "postgresql":
            await db.execute(
                text("SELECT pg_advisory_xact_lock(3375, hashtext(:identity))"), {"identity": repr(identity)}
            )
        candidates = await db.scalars(
            select(PrintArchive)
            .where(
                PrintArchive.content_hash == source.sha256,
                PrintArchive.created_by_id == item.created_by_id,
                PrintArchive.project_id.is_not_distinct_from(item.project_id),
                PrintArchive.printer_id == item.printer_id,
                PrintArchive.source_library_file_id == source.library_file_id,
                PrintArchive.deleted_at.is_(None),
            )
            .order_by(PrintArchive.id.desc())
            .with_for_update()
        )
        for archive in candidates:
            if (
                source.metadata_key in (archive.extra_data or {})
                and Path(archive.file_path).suffix.lower() == f".{source.file_type}"
                and await asyncio.to_thread(
                    _matches_archived_bytes, archive.file_path, source.sha256, len(source.content)
                )
            ):
                await db.commit()
                return archive
        return await ArchiveService(db).archive_raw_gcode(
            source, printer_id=item.printer_id, owner_id=item.created_by_id, project_id=item.project_id
        )


async def archive_library_dispatch(db, item, source_file: Path, filename: str):
    """Serialize reuse/creation through the archive commit for an identical source."""
    content_hash = await asyncio.to_thread(ArchiveService.compute_file_hash, source_file)
    identity = content_hash, item.created_by_id, item.project_id
    lock = _locks.setdefault(identity, asyncio.Lock())
    async with lock:
        if db.get_bind().dialect.name == "postgresql":
            await db.execute(
                text("SELECT pg_advisory_xact_lock(3375, hashtext(:identity))"),
                {"identity": f"{content_hash}:{item.created_by_id}:{item.project_id}"},
            )
        candidates = await db.scalars(
            select(PrintArchive)
            .where(
                PrintArchive.content_hash == content_hash,
                PrintArchive.created_by_id.is_not_distinct_from(item.created_by_id),
                PrintArchive.project_id.is_not_distinct_from(item.project_id),
                PrintArchive.deleted_at.is_(None),
                or_(
                    PrintArchive.source_library_file_id == item.library_file_id,
                    PrintArchive.source_library_file_id.is_(None),
                ),
            )
            .order_by(PrintArchive.id.desc())
            .with_for_update()
        )
        for archive in candidates:
            if await asyncio.to_thread(_matches_archived_bytes, archive.file_path, content_hash):
                if archive.source_library_file_id is None:
                    archive.source_library_file_id = item.library_file_id
                await db.commit()
                return archive

        return await ArchiveService(db).archive_print(
            printer_id=item.printer_id,
            source_file=source_file,
            original_filename=filename,
            created_by_id=item.created_by_id,
            project_id=item.project_id,
            plate_id=item.plate_id,
            source_library_file_id=item.library_file_id,
        )
