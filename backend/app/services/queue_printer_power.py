"""Wake eligible printers for the queue without holding a boot-wait transaction."""

import asyncio
import logging
from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.printer import Printer
from backend.app.models.smart_plug import SmartPlug
from backend.app.services.ams_slot_presence import spool_present
from backend.app.services.printer_manager import printer_manager
from backend.app.services.smart_plug_manager import smart_plug_manager

logger = logging.getLogger(__name__)

# A connect reaches the scheduler before the AMS sends its slots (#4079). The
# filament match waits for them this long at most, and for a printer that
# reports no AMS unit at all only the short time.
_AMS_SETTLE_SECONDS = 5
_AMS_REPORT_WAIT_SECONDS = 60
_AMS_REPORT_NO_AMS_WAIT_SECONDS = 15


async def _printer_is_active(db: AsyncSession, printer_id: int) -> bool:
    return bool(await db.scalar(select(Printer.is_active).where(Printer.id == printer_id)))


def _ams_slots_reported(raw_data: Mapping | None) -> bool | None:
    """Has every AMS slot firmware marks occupied reported its filament (#4079)?

    None when no AMS unit is reported (yet, or at all). A slot whose presence
    bit is set but which carries no type and no colour has not sent its
    filament; a slot without the bit is not waited for.
    """
    units = (raw_data or {}).get("ams") or []
    if not isinstance(units, list) or not any(isinstance(unit, dict) for unit in units):
        return None
    for unit in units:
        if not isinstance(unit, dict):
            continue
        for tray in unit.get("tray") or []:
            if not isinstance(tray, dict) or spool_present(tray) is not True:
                continue
            tray_type = str(tray.get("tray_type") or "").strip()
            colour = str(tray.get("tray_color") or "").strip().upper()
            if not tray_type and colour in ("", "00000000"):
                return False
    return True


async def _wait_for_ams_report(printer_id: int) -> None:
    """Wait after a power-on until the AMS has reported its loaded slots (#4079).

    The connect comes first; the AMS slots follow some seconds later, and a
    fixed 5 s let the filament match run while a slot holding the job's spool
    was still blank. That staged the job as "Needs ..." with the filament
    loaded. Waits at least 5 s, as before, then until every slot firmware marks
    occupied names its filament, at most ``_AMS_REPORT_WAIT_SECONDS`` seconds. A
    spool nobody set up stays blank for good, so the wait gives up and the match
    runs as it did. With no AMS unit reported, after
    ``_AMS_REPORT_NO_AMS_WAIT_SECONDS`` seconds.
    """
    waited = _AMS_SETTLE_SECONDS
    await asyncio.sleep(waited)
    while waited < _AMS_REPORT_WAIT_SECONDS:
        status = printer_manager.get_status(printer_id)
        settled = _ams_slots_reported(status.raw_data if status is not None else None)
        if settled or (settled is None and waited >= _AMS_REPORT_NO_AMS_WAIT_SECONDS):
            return
        await asyncio.sleep(1)
        waited += 1
    logger.info(
        "Printer %s: AMS slots not all reported %ss after connect, matching filament anyway",
        printer_id,
        waited,
    )


async def power_on_and_wait(
    db: AsyncSession, plug: SmartPlug, printer_id: int, wait_time: int, check_interval: int
) -> bool:
    """Turn on smart plug and wait for printer to connect.

    Returns True if printer connected successfully within timeout.
    """
    if not await _printer_is_active(db, printer_id):
        return False
    service = await smart_plug_manager.get_service_for_plug(plug, db)

    # Check current plug state
    status = await service.get_status(plug)
    if not status.get("reachable"):
        logger.warning("Smart plug '%s' is not reachable", plug.name)
        return False

    if not await _printer_is_active(db, printer_id):
        return False

    switched = status.get("state") != "ON"
    if switched:
        if not await smart_plug_manager.turn_on_plug(plug, db, service=service):
            logger.warning("Failed to turn on smart plug '%s'", plug.name)
            return False
        logger.info("Powered on smart plug '%s' for printer %s", plug.name, printer_id)

    # Get printer from database for connection
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        logger.error("Printer %s not found in database", printer_id)
        return False

    # Release the connection and read snapshot before the long boot wait.
    await db.commit()
    if switched:
        await smart_plug_manager.on_plug_switched(plug, True, db, automatic=True)

    # Wait for printer to boot (give it some time before trying to connect)
    logger.info("Waiting 30s for printer %s to boot...", printer_id)
    await asyncio.sleep(30)

    # Try to connect to the printer periodically
    elapsed = 30  # Already waited 30s
    while elapsed < wait_time:
        active = await _printer_is_active(db, printer_id)
        await db.commit()
        if not active:
            return False
        # Try to connect
        logger.info("Attempting to connect to printer %s...", printer_id)
        try:
            connected = await printer_manager.connect_printer(printer)
            if connected:
                logger.info("Printer %s connected after %ss", printer_id, elapsed)
                await _wait_for_ams_report(printer_id)
                active = await _printer_is_active(db, printer_id)
                await db.commit()
                return active
        except Exception as e:
            logger.debug("Connection attempt failed: %s", e)

        await asyncio.sleep(check_interval)
        elapsed += check_interval
        logger.debug("Waiting for printer %s to connect... (%ss)", printer_id, elapsed)

    logger.warning("Printer %s did not connect within %ss after power on", printer_id, wait_time)
    return False
