"""Preserve print-queue history across permanent library-file deletion (#85)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from sqlalchemy import inspect, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import settings
from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile, LibraryFolder
from backend.app.models.print_queue import PrintQueueItem
from backend.app.services.queue_dispatch_state import fail_dispatch, hold_pending_item
from backend.app.utils.library_paths import move_library_photos, remove_library_photos_dir
from backend.app.utils.local_time import utcnow_naive
from backend.app.utils.safe_path import assert_under, safe_join_under

logger = logging.getLogger(__name__)


async def release_queue_references(db: AsyncSession, file_ids: list[int]) -> int:
    """Detach queue history before permanently deleting library rows."""
    if not file_ids:
        return 0

    waiting_by_file: dict[int, list[int]] = {}
    waiting_rows = (
        await db.execute(
            select(PrintQueueItem.id, PrintQueueItem.library_file_id)
            .where(PrintQueueItem.library_file_id.in_(file_ids))
            .where(PrintQueueItem.archive_id.is_(None))
            .where(PrintQueueItem.status.in_(("pending", "skipped")))
        )
    ).all()
    for item_id, library_file_id in waiting_rows:
        waiting_by_file.setdefault(library_file_id, []).append(item_id)

    cancelled = 0
    if waiting_by_file:
        names = dict(
            (
                await db.execute(
                    select(LibraryFile.id, LibraryFile.filename).where(LibraryFile.id.in_(waiting_by_file))
                )
            ).all()
        )
        now = utcnow_naive()
        for library_file_id, item_ids in waiting_by_file.items():
            result = await db.execute(
                update(PrintQueueItem)
                .where(PrintQueueItem.id.in_(item_ids))
                .where(PrintQueueItem.library_file_id == library_file_id)
                .where(PrintQueueItem.archive_id.is_(None))
                .where(PrintQueueItem.status.in_(("pending", "skipped")))
                .values(
                    status="cancelled",
                    completed_at=now,
                    error_message=f"'{names.get(library_file_id, 'The library file')}' was deleted from the library",
                )
            )
            cancelled += result.rowcount or 0
        logger.info("Library delete: cancelled %d queued item(s) whose source file was removed", cancelled)
        if isinstance(db, AsyncSession):
            from backend.app.services.print_batch import refresh_batches_for_items

            await refresh_batches_for_items(db, [item_id for ids in waiting_by_file.values() for item_id in ids])

    await db.execute(
        update(PrintQueueItem).where(PrintQueueItem.library_file_id.in_(file_ids)).values(library_file_id=None)
    )
    return cancelled


async def folder_tree_file_ids(db: AsyncSession, folder_id: int) -> list[int]:
    """Return every library-file ID in a folder subtree, including trash."""
    file_ids: list[int] = []
    pending = [folder_id]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        file_ids.extend(
            (await db.execute(select(LibraryFile.id).where(LibraryFile.folder_id == current))).scalars().all()
        )
        pending.extend(
            (await db.execute(select(LibraryFolder.id).where(LibraryFolder.parent_id == current))).scalars().all()
        )
    return file_ids


async def prepare_folder_hard_delete(db: AsyncSession, folder_id: int, *, delete_managed_files: bool) -> list[int]:
    """Collect a folder subtree and best-effort remove PrintOps-managed bytes."""
    file_ids: list[int] = []
    pending = [folder_id]
    while pending:
        current = pending.pop()
        rows = (
            await db.execute(
                select(
                    LibraryFile.id, LibraryFile.file_path, LibraryFile.thumbnail_path, LibraryFile.is_external
                ).where(LibraryFile.folder_id == current)
            )
        ).all()
        for file_id, file_path, thumbnail_path, is_external in rows:
            file_ids.append(file_id)
            remove_library_photos_dir(file_id)
            if not delete_managed_files or is_external:
                continue
            for path in (file_path, thumbnail_path):
                try:
                    if path and os.path.exists(path):
                        os.remove(path)
                except OSError as exc:
                    logger.warning("Failed to delete file: %s", exc)
        pending.extend(
            (await db.execute(select(LibraryFolder.id).where(LibraryFolder.parent_id == current))).scalars().all()
        )
    return file_ids


async def repoint_siblings_at_archive(
    db: AsyncSession,
    *,
    consumed_library_file_id: int,
    archive_id: int,
    dispatched_item_id: int,
) -> int:
    """Repoint waiting siblings before consuming their transient source."""
    repoint_ids = set(
        (
            await db.execute(
                select(PrintQueueItem.id)
                .where(PrintQueueItem.id != dispatched_item_id)
                .where(PrintQueueItem.library_file_id == consumed_library_file_id)
                .where(PrintQueueItem.archive_id.is_(None))
                .where(PrintQueueItem.status.in_(("pending", "printing", "skipped")))
            )
        )
        .scalars()
        .all()
    )
    if repoint_ids:
        result = await db.execute(
            update(PrintQueueItem)
            .where(PrintQueueItem.id.in_(repoint_ids))
            .where(PrintQueueItem.library_file_id == consumed_library_file_id)
            .where(PrintQueueItem.archive_id.is_(None))
            .where(PrintQueueItem.status.in_(("pending", "printing", "skipped")))
            .values(archive_id=archive_id, library_file_id=None, cleanup_library_after_dispatch=False)
        )
        repointed = result.rowcount or 0
        logger.info(
            "Queue items %s: re-pointed at archive %s before library file %s was consumed by item %s",
            sorted(repoint_ids),
            archive_id,
            consumed_library_file_id,
            dispatched_item_id,
        )

    else:
        repointed = 0

    await db.execute(
        update(PrintQueueItem)
        .where(PrintQueueItem.id != dispatched_item_id)
        .where(PrintQueueItem.library_file_id == consumed_library_file_id)
        .values(library_file_id=None)
    )
    return repointed


async def consume_transient_library_source(
    db: AsyncSession,
    item: PrintQueueItem,
    library_file: LibraryFile,
    archive_id: int,
) -> None:
    """Detach all queue rows before deleting a consumed transient source."""
    archive = await db.get(PrintArchive, archive_id)
    if archive is not None:
        if archive.notes is None:
            archive.notes = library_file.notes
        if archive.external_url is None:
            archive.external_url = library_file.external_url
        if library_file.photos:
            archive_path = Path(archive.file_path)
            if archive_path.is_absolute():
                archive_path = assert_under(settings.base_dir, archive_path, http=False)
            else:
                archive_path = safe_join_under(settings.base_dir, str(archive_path), http=False)
            photos_dir = safe_join_under(archive_path.parent, "photos", http=False)
            archive.photos = [
                *(archive.photos or []),
                *move_library_photos(library_file.id, library_file.photos, photos_dir),
            ]
    item.library_file_id = None
    await repoint_siblings_at_archive(
        db,
        consumed_library_file_id=library_file.id,
        archive_id=archive_id,
        dispatched_item_id=item.id,
    )
    await db.delete(library_file)


def trashed_library_file_name(item: PrintQueueItem) -> str | None:
    """The name of the file that keeps ``item`` from printing because it is trashed (#747).

    Read from the loaded relationships; a trashed row stays in ``library_files``
    (deletes are soft, #1008). A cross-model job (#671) keeps its candidate
    files in ``variants`` and usually carries no direct ``library_file``, so it
    counts as trashed once every one of its variants is: one variant still in
    the library means the job can print and is not held for the trash. The
    first of several trashed variants is named, as the reason has room for one.

    ``None`` when nothing is trashed, the relationships are not loaded, or a
    variant file is gone altogether — that is the dispatch path's failure, not
    a restore the user can do.
    """
    library_file = item.library_file
    if library_file is not None:
        return (library_file.filename or "") if library_file.deleted_at is not None else None
    if "variants" in inspect(item).unloaded:
        return None
    variants = sorted(item.variants or (), key=lambda variant: (variant.position, variant.id))
    files = [variant.library_file for variant in variants]
    if not files or any(file is None or file.deleted_at is None for file in files):
        return None
    return files[0].filename or ""


def trashed_file_hold_reason(filename: str) -> str:
    """The waiting text of a job whose file is in the library trash (#747)."""
    return f"'{filename}' is in the library trash — restore it to print this job"


async def fail_missing_library_source(db: AsyncSession, item: PrintQueueItem) -> bool:
    """Hold a queued job whose library source is in the trash; fail it when gone.

    A trashed file still has its row (and bytes, until the sweeper runs): the
    job can run once the file is restored, so it waits with that reason instead
    of failing at dispatch (#747). Only a row that is gone altogether fails.
    """
    row = (
        await db.execute(
            select(LibraryFile.filename, LibraryFile.deleted_at).where(LibraryFile.id == item.library_file_id)
        )
    ).one_or_none()
    if row is not None and row.deleted_at is not None:
        reason = trashed_file_hold_reason(row.filename or "")
        if item.waiting_reason != reason:
            # Conditional on the item still being the pending row this dispatch
            # read, so a concurrent cancel or edit is not overwritten (#747).
            await hold_pending_item(db, item, waiting_reason=reason)
        logger.info(
            "Queue item %s: library file %s is in the trash — holding until it is restored",
            item.id,
            item.library_file_id,
        )
        return False

    message = "Library file not found — it was deleted after this job was queued"
    if not await fail_dispatch(db, item, message):
        return False
    logger.error("Queue item %s: library file %s is gone", item.id, item.library_file_id)
    return True
