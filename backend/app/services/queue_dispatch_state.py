"""Conditional dispatch outcomes that preserve a concurrently completed user action."""

import logging
from collections.abc import Callable
from datetime import datetime, timezone
from typing import cast

from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.services.notification_service import notification_service

logger = logging.getLogger(__name__)
MODEL_GATE_WAIT_REASON = "The last print failed on every free matching printer"
# Names those printers next to what else a model job waits for (#3965).
LAST_PRINT_FAILED_PREFIX = "Last print failed: "


async def inactive_pinned_printer_ids(db: AsyncSession, items: list[PrintQueueItem]) -> set[int]:
    pinned_ids = {item.printer_id for item in items if item.printer_id is not None}
    if not pinned_ids:
        return set()
    return set(await db.scalars(select(Printer.id).where(Printer.id.in_(pinned_ids), Printer.is_active.is_(False))))


async def mark_printing_for_dispatch(
    db: AsyncSession, item: PrintQueueItem, color_substitutions: str | None
) -> datetime | None:
    """Persist before MQTT only while this job and printer remain dispatchable."""
    started_at = datetime.now(timezone.utc)
    result = await db.execute(
        update(PrintQueueItem)
        .where(PrintQueueItem.id == item.id)
        .where(PrintQueueItem.status == "pending", PrintQueueItem.manual_start == item.manual_start)
        .where(
            PrintQueueItem.printer_id == item.printer_id,
            select(Printer.id).where(Printer.id == PrintQueueItem.printer_id, Printer.is_active.is_(True)).exists(),
        )
        .values(status="printing", started_at=started_at, color_substitutions=color_substitutions)
    )
    await db.commit()
    return started_at if cast(CursorResult, result).rowcount else None


async def discard_aborted_upload(printer, item, remote_path, ftp_timeout, toast_uid, reason, delete_file, send_failed):
    """Clean up the upload after a late gate or cancellation."""
    try:
        await delete_file(
            printer.ip_address,
            printer.access_code,
            remote_path,
            socket_timeout=ftp_timeout,
            printer_model=printer.model,
        )
    except Exception as cleanup_err:
        logger.debug(
            "Queue item %s: best-effort cleanup of uploaded file failed: %s",
            item.id,
            cleanup_err,
        )
    try:
        await send_failed(
            user_id=toast_uid,
            queue_item_id=item.id,
            printer_id=item.printer_id,
            reason=reason,
        )
    except Exception:
        pass


async def fail_dispatch(db: AsyncSession, item: PrintQueueItem, message: str) -> bool:
    """Fail only an item still awaiting or executing this dispatch."""
    result = await db.execute(
        update(PrintQueueItem)
        .where(PrintQueueItem.id == item.id, PrintQueueItem.status.in_(("pending", "printing")))
        .values(
            status="failed", error_message=message, completed_at=datetime.now(timezone.utc), color_substitutions=None
        )
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    if not result.rowcount:
        logger.info("Queue item %s already ended or was removed; preserving its outcome", item.id)
        return False
    await db.refresh(item)
    if item.batch_id is not None:
        from backend.app.services.print_batch import refresh_batches_after

        await refresh_batches_after([item.id])
    return True


_UNSET = object()


async def hold_pending_item(
    db: AsyncSession,
    item: PrintQueueItem,
    *,
    waiting_reason: str | None | object = _UNSET,
    filament_short: bool | object = _UNSET,
) -> bool:
    """Write a hold onto ``item`` only while it is still the pending row this pass read.

    The hold fields are written with one conditional UPDATE whose WHERE clause
    is the item's status and every dispatch input ``edited_since_loaded``
    compares, plus its current waiting reason. A concurrent cancel, start,
    edit or replacement hold therefore matches nothing: the user's action and
    the newer reason stand, and the next scheduler pass reads the job again.
    That is the same guard the old failure path had through ``fail_dispatch``;
    writing through the ORM first and checking the version afterwards would
    have committed over the concurrent action.

    Returns whether the hold was written.
    """
    values: dict = {}
    if waiting_reason is not _UNSET:
        values["waiting_reason"] = waiting_reason
    if filament_short is not _UNSET:
        values["filament_short"] = filament_short
    if not values:
        return True
    unchanged = [
        getattr(PrintQueueItem, field) == getattr(item, field) for field in DISPATCH_INPUTS if field != "status"
    ]
    result = await db.execute(
        update(PrintQueueItem)
        .where(PrintQueueItem.id == item.id)
        .where(PrintQueueItem.status == "pending")
        .where(PrintQueueItem.waiting_reason == item.waiting_reason)
        .where(*unchanged)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    if not cast(CursorResult, result).rowcount:
        logger.info(
            "Queue item %s changed or left the queue during this pass; hold %s not written",
            item.id,
            values,
        )
        return False
    for field, value in values.items():
        setattr(item, field, value)
    return True


async def defer_dispatch(db: AsyncSession, item: PrintQueueItem, *, filament_hold: str | None = None) -> None:
    """Return an unstarted printing item to pending, preserving cancellations."""
    hold = {"manual_start": True, "waiting_reason": filament_hold} if filament_hold is not None else {}
    await db.execute(
        update(PrintQueueItem)
        .where(PrintQueueItem.id == item.id, PrintQueueItem.status == "printing")
        .values(status="pending", started_at=None, color_substitutions=None, **hold)
        .execution_options(synchronize_session=False)
    )
    await db.commit()


# Include local dispatch controls as well as the upstream mapping inputs.
DISPATCH_INPUTS = (
    "printer_id",
    "status",
    "ams_mapping",
    "plate_id",
    "filament_overrides",
    "skip_filament_check",
    "require_previous_success",
    "target_model",
    "target_location",
    "manual_start",
    "manual_start_approved",
    "scheduled_time",
    "nozzle_mapping",
    "archive_id",
    "library_file_id",
)


async def edited_since_loaded(db: AsyncSession, item: PrintQueueItem) -> bool:
    """Leave concurrent edits to the next scheduler pass instead of overwriting them."""
    row = (
        await db.execute(
            select(*(getattr(PrintQueueItem, field) for field in DISPATCH_INPUTS)).where(PrintQueueItem.id == item.id)
        )
    ).one_or_none()
    unchanged = row is not None and all(
        getattr(item, field) == value for field, value in zip(DISPATCH_INPUTS, row, strict=True)
    )
    if not unchanged:
        logger.info("Queue item %s changed during this pass; leaving it to the next", item.id)
    return not unchanged


async def previous_print_succeeded(db: AsyncSession, item: PrintQueueItem, printer_id: int | None = None) -> bool:
    """Check if the previous print on this printer succeeded.

    A user-cancelled predecessor is treated as neutral — `cancelled` is a
    deliberate action, not a failure, so subsequent items should still
    dispatch (#1667). `skipped` is excluded from the lookback entirely:
    a skip isn't an actual print attempt, so it must not gate downstream
    items — counting it as a failed predecessor was the cascade bug that
    let a single cancellation block 18 items over 3 days for the reporter.
    Only `failed` and `aborted` — real print-attempt failures — block.

    Failures with `gate_acknowledged=True` (set by the per-printer Resume
    action — #1818) are also excluded from the lookback so the user can
    clear the gate after fixing the physical issue without having to
    re-queue every downstream job.
    """
    result = await db.execute(
        select(PrintQueueItem)
        .where(PrintQueueItem.printer_id == (printer_id if printer_id is not None else item.printer_id))
        .where(PrintQueueItem.id != item.id)
        .where(PrintQueueItem.status.in_(["completed", "failed", "cancelled", "aborted"]))
        .where(PrintQueueItem.gate_acknowledged == False)  # noqa: E712
        .order_by(PrintQueueItem.completed_at.desc().nullslast(), PrintQueueItem.id.desc())
        .limit(1)
    )
    prev_item = result.scalar_one_or_none()

    # If no previous item, assume success (first in queue)
    if not prev_item:
        return True

    return prev_item.status in ("completed", "cancelled")


async def skip_after_previous_failure(scheduler, db, item, printer_id) -> bool:
    if not item.require_previous_success:
        return False
    succeeded = await scheduler._check_previous_success(db, item)
    if await edited_since_loaded(db, item):
        return True
    if succeeded:
        return False
    item.status = "skipped"
    item.error_message = "Previous print failed or was aborted"
    item.completed_at = datetime.now(timezone.utc)
    await db.commit()
    logger.info("Skipped queue item %s - previous print failed", item.id)
    job_name = await scheduler._get_job_name(db, item)
    printer = await scheduler._get_printer(db, printer_id)
    await notification_service.on_queue_job_skipped(
        job_name=job_name,
        printer_id=printer_id,
        printer_name=printer.name if printer else "Unknown",
        reason=item.error_message,
        db=db,
    )
    return True


async def failed_printers_for_model(scheduler, db, item, model, target_location, printer_scope) -> set[int]:
    """The printers of ``model`` ``item`` could go to whose last print failed (#3965)."""
    from backend.app.services.queue_model_candidates import scoped_model_printer_query
    from backend.app.utils.printer_models import normalize_printer_model

    normalized = normalize_printer_model(model) or model
    printers = (
        (await db.execute(scoped_model_printer_query(normalized, target_location, printer_scope))).scalars().all()
    )
    return {
        printer.id
        for printer in printers
        if not await scheduler._check_previous_success(db, item, printer_id=printer.id)
    }


async def find_ungated_printer(scheduler, db, item, gate_blocked, model, exclude_ids, *args, **kwargs):
    """Pass over failed predecessors on the actual printer, retaining alternative models.

    ``gate_blocked`` collects the printers this check found a failed last print
    on; they are handed to the matcher as ``failed_printers`` so it names them
    next to the job's other waits instead of calling them busy (#3965). The
    caller still uses the set to keep them out of the smart-plug wake.
    """
    while True:
        printer_id, reason = await scheduler._find_idle_printer_for_model(
            db, model, exclude_ids, *args, failed_printers=gate_blocked, **kwargs
        )
        if printer_id is None or not item.require_previous_success:
            return printer_id, reason
        if await scheduler._check_previous_success(db, item, printer_id=printer_id):
            return printer_id, reason
        if printer_id in gate_blocked:
            # The matcher handed back a printer it was told to pass over: stop
            # rather than loop on it.
            return None, reason
        gate_blocked.add(printer_id)


def starved_items(
    item: PrintQueueItem,
    items: list[PrintQueueItem],
    printer_id: int,
    printer_model: str | None,
    dispatch_ids: list[int],
    *,
    could_take: Callable[[PrintQueueItem, int, str | None], bool],
) -> list[PrintQueueItem]:
    """Items a shortest-job-first pass jumped, to mark after it dispatches.

    An older item that is still pending, could have taken this printer and runs
    at least as long was passed over for a shorter job. Marking it keeps the
    order from starving it. Empty when this job states no print time, so SJF
    could not have ranked it.
    """
    if item.print_time_seconds is None:
        return []
    return [
        other
        for other in items
        if other.id != item.id
        and other.id not in dispatch_ids
        and other.status == "pending"
        and could_take(other, printer_id, printer_model)
        and not other.been_jumped
        and other.position < item.position
        and (other.print_time_seconds is None or other.print_time_seconds > item.print_time_seconds)
    ]
