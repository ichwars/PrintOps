"""Duplicate active print queue jobs using the existing source and role checks."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.queue_validation import require_model_target_scope
from backend.app.core.auth import OwnershipAccess, require_permission_with_key
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.core.row_visibility import require_archive_source, require_library_source, require_queue_creation
from backend.app.models.print_batch import PrintBatch
from backend.app.models.print_queue import PrintQueueItem
from backend.app.services.print_batch import add_queue_item_clone, load_progress
from backend.app.services.queue_announcements import announce_queue_jobs_added
from backend.app.services.queue_filament_mapping import is_unmatched_hold_reason
from backend.app.services.queue_item_printer import drop_printer_resolved
from backend.app.services.queue_position import next_queue_position

router = APIRouter()

# History jobs a copy can be made of (#690): a re-queue from History comes back
# with the settings it was queued with, instead of opening the print dialog.
_HISTORY_STATUSES = ("completed", "failed", "cancelled", "skipped", "outcome_unknown")
_DUPLICABLE_STATUSES = ("pending", "printing", *_HISTORY_STATUSES)


async def _runs_owed(db: AsyncSession, source: PrintQueueItem) -> int:
    """Runs an active order still owes for *source*'s plate, else 0.

    A failed, cancelled, skipped or outcome-unknown run does not count as
    dispatched, so its plate owes it again: re-queuing such a run takes one
    of the order's runs rather than adding an extra job (#690).
    """
    if source.batch_id is None or source.status not in _HISTORY_STATUSES:
        return 0
    batch = await db.get(PrintBatch, source.batch_id)
    if batch is None or batch.status != "active":
        return 0
    plates = (await load_progress(db, batch)).plates
    for plate in plates:
        if plate.plate_id == source.plate_id:
            return plate.remaining
    # A single whole-job target (plate_id NULL) covers every run of the batch.
    return plates[0].remaining if len(plates) == 1 else 0


@router.post("/{item_id}/duplicate", status_code=201)
async def duplicate_queue_item(
    item_id: int,
    db: AsyncSession = DB_SESSION,
    access: OwnershipAccess = Depends(require_permission_with_key(Permission.QUEUE_CREATE)),
) -> dict[str, int]:
    """Append a copy of a queued, printing or finished (History) item.

    A History copy keeps the settings the job was queued with (#690). It stays
    one of its order's runs only when that order is still active and still
    owes its plate a run; otherwise, like a queued copy, it is an extra job.
    """
    from backend.app.api.routes.print_queue import queue_read_query

    visibility = await require_queue_creation(db, access.user, access.api_key)
    position = await next_queue_position(db)
    source = await db.scalar(
        queue_read_query(visibility).where(PrintQueueItem.id == item_id).with_for_update(of=PrintQueueItem)
    )
    if source is None:
        raise HTTPException(404, "Queue item not found")
    if source.raw_gcode_binding is not None:
        raise HTTPException(409, "Stage raw G-code again with a fresh target and plate attestation.")
    if source.status not in _DUPLICABLE_STATUSES:
        raise HTTPException(409, "Only queued, printing and finished items can be duplicated")
    if source.cleanup_library_after_dispatch and source.archive_id is None:
        raise HTTPException(409, "The original upload is temporary")
    if source.target_model or source.variants:
        require_model_target_scope(visibility)

    if source.archive_id is not None:
        await require_archive_source(db, source.archive_id, visibility)
    library_ids = {variant.library_file_id for variant in source.variants}
    if source.library_file_id is not None:
        library_ids.add(source.library_file_id)
    for file_id in sorted(library_ids):
        await require_library_source(db, file_id, visibility)
    if source.archive_id is None and not library_ids:
        raise HTTPException(409, "The queue item has no reusable source")

    owner = visibility.user.id if visibility.user else None
    # _runs_owed runs before the clone is flushed: a pending clone of the
    # same plate must not count towards what the order still owes.
    owed = await _runs_owed(db, source)
    clone = await add_queue_item_clone(db, source, position=position, created_by_id=owner)
    clone.created_by_id = owner
    if owed <= 0:
        clone.batch_id = None
    clone.skip_filament_check = False
    if source.filament_short or is_unmatched_hold_reason(source.waiting_reason):
        clone.manual_start = False
    if source.variants:
        drop_printer_resolved(clone)
        first_variant = min(source.variants, key=lambda variant: variant.position)
        clone.archive_id = None
        clone.library_file_id = None
        clone.target_model = first_variant.target_model
        clone.plate_id = None
        clone.print_time_seconds = first_variant.print_time_seconds

    copy_id = clone.id
    await db.commit()
    await announce_queue_jobs_added([copy_id])
    return {"id": copy_id}
