"""Release slot references before spools are archived or deleted."""

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.websocket import ws_manager
from backend.app.models.spool import Spool
from backend.app.models.spool_assignment import SpoolAssignment
from backend.app.models.stock_reservation import StockReservationAllocation
from backend.app.services import slot_unlink_grace


async def lock_spools(db: AsyncSession, ids: list[int]) -> list[Spool]:
    """Lock in ID order before reading or releasing the spools' assignments."""
    if db.get_bind().dialect.name == "sqlite":
        await db.execute(text("UPDATE spool SET id = id WHERE 0"))
    query = select(Spool).where(Spool.id.in_(ids)).order_by(Spool.id).with_for_update()
    return list(await db.scalars(query.execution_options(populate_existing=True)))


async def lock_spools_for_delete(db: AsyncSession, ids: list[int]) -> list[Spool]:
    spools = await lock_spools(db, ids)
    found = [spool.id for spool in spools]
    allocation = await db.scalar(
        select(StockReservationAllocation.id).where(StockReservationAllocation.spool_id.in_(found)).limit(1)
    )
    if allocation is not None:
        raise HTTPException(409, "A spool is referenced by a stock reservation")
    return spools


async def release_slots(db, spool_ids: list[int]) -> list[tuple[int, int, int]]:
    if not spool_ids:
        return []
    rows = (await db.execute(select(SpoolAssignment).where(SpoolAssignment.spool_id.in_(spool_ids)))).scalars().all()
    freed = [(row.printer_id, row.ams_id, row.tray_id) for row in rows]
    for row in rows:
        await db.delete(row)
    return freed


async def announce_freed_slots(freed: list[tuple[int, int, int]]) -> None:
    for printer_id, ams_id, tray_id in freed:
        slot_unlink_grace.forget_slot(printer_id, ams_id, tray_id)
        await ws_manager.broadcast(
            {"type": "spool_assignment_changed", "printer_id": printer_id, "ams_id": ams_id, "tray_id": tray_id}
        )
