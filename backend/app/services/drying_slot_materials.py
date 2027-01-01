"""Materials the inventory knows for the slots of one AMS unit (#453).

The drying plan reads the material the AMS reports. A third-party spool without
RFID reports none, so a unit holding only such spools would never be dried at
all. The spool assigned to that slot in the inventory is the source we do own,
and the plan may fall back to it — never the other way round: what the AMS
reports beats what we assume.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.spool import Spool
from backend.app.models.spool_assignment import SpoolAssignment


async def assigned_slot_materials(db: AsyncSession, printer_id: int, ams_id: int) -> dict[int, str]:
    """Tray-local slot → material of the spool assigned there in the inventory.

    One assignment per slot is guaranteed by ``spool_assignment``'s unique
    constraint, so this is a plain lookup. Spoolman-owned slots are not
    included: their material lives in Spoolman and would need a live lookup.
    """
    rows = (
        await db.execute(
            select(SpoolAssignment.tray_id, Spool.material)
            .join(Spool, Spool.id == SpoolAssignment.spool_id)
            .where(
                SpoolAssignment.printer_id == printer_id,
                SpoolAssignment.ams_id == ams_id,
                Spool.material.is_not(None),
            )
        )
    ).all()
    return {tray_id: material for tray_id, material in rows if material and type(tray_id) is int}
