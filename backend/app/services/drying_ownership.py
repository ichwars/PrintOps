"""Serialize PrintOps manual operations with durable drying reservations."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from weakref import WeakKeyDictionary

from fastapi import HTTPException, Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.database import DB_SESSION
from backend.app.models.drying_schedule import DryingScheduleRun
from backend.app.models.print_batch import PrintBatch
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.services.batch_sequence import batch_dispatch_allowed
from backend.app.services.drying_telemetry import invalidate_drying_availability

_locks: WeakKeyDictionary = WeakKeyDictionary()


@asynccontextmanager
async def printer_operation(db: AsyncSession, printer_id: int):
    locks = _locks.setdefault(asyncio.get_running_loop(), {})
    lock = locks.setdefault(printer_id, asyncio.Lock())
    async with lock:
        await lock_printer_row(db, printer_id)
        yield


async def lock_printer_row(db: AsyncSession, printer_id: int) -> None:
    # UPDATE obtains SQLite's transaction write lock and PostgreSQL's row lock.
    # Keep metadata timestamps unchanged while using the row as the mutex.
    await db.execute(
        update(Printer).where(Printer.id == printer_id).values(id=Printer.id, updated_at=Printer.updated_at)
    )


async def reserved_printers(db: AsyncSession) -> set[int]:
    return set(
        (
            await db.execute(
                select(DryingScheduleRun.active_printer_id).where(DryingScheduleRun.active_printer_id.is_not(None))
            )
        )
        .scalars()
        .all()
    )


async def has_drying_reservation(db: AsyncSession, printer_id: int) -> bool:
    return (
        await db.scalar(select(DryingScheduleRun.id).where(DryingScheduleRun.active_printer_id == printer_id))
        is not None
    )


async def claim_queue_item(db: AsyncSession, item_id: int, selected_printer_id: int | None = None) -> bool:
    from backend.app.services.firmware_update import upload_in_progress

    target = (
        await db.execute(
            select(PrintQueueItem.printer_id, PrintQueueItem.batch_id, PrintQueueItem.batch_position).where(
                PrintQueueItem.id == item_id
            )
        )
    ).one_or_none()
    if target is None or target.printer_id is None:
        return False
    printer_id = target.printer_id
    if selected_printer_id is not None and printer_id != selected_printer_id:
        return False
    async with printer_operation(db, printer_id):
        if upload_in_progress(printer_id):
            await db.commit()
            return False
        result = await db.execute(
            update(PrintQueueItem)
            .where(
                PrintQueueItem.id == item_id,
                PrintQueueItem.printer_id == printer_id,
                PrintQueueItem.batch_id == target.batch_id,
                PrintQueueItem.batch_position == target.batch_position,
                PrintQueueItem.status == "pending",
                PrintQueueItem.raw_gcode_binding.is_(None),
                PrintQueueItem.dispatching_at.is_(None),
                ~PrintQueueItem.batch.has(PrintBatch.status == "cancelled"),
                batch_dispatch_allowed(),
            )
            .where(~select(DryingScheduleRun.id).where(DryingScheduleRun.active_printer_id == printer_id).exists())
            .values(dispatching_at=datetime.now(timezone.utc))
        )
        await db.commit()
        return result.rowcount > 0


async def printer_operation_guard(request: Request, db: AsyncSession = DB_SESSION):
    printer_id = request.path_params.get("printer_id")
    if (
        printer_id is None
        or request.method in ("GET", "HEAD", "OPTIONS")
        or "/drying/schedules" in request.url.path
        or request.url.path.endswith("/stop")
    ):
        yield
        return
    async with printer_operation(db, int(printer_id)):
        if int(printer_id) in await reserved_printers(db):
            raise HTTPException(409, "Scheduled drying owns this printer; stop remains available")
        try:
            yield
        finally:
            from backend.app.services.printer_manager import printer_manager

            invalidate_drying_availability(printer_manager.get_status(int(printer_id)))
        await db.commit()
