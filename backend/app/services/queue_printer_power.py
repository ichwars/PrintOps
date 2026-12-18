"""Wake eligible printers for the queue without holding a boot-wait transaction."""

import asyncio
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.printer import Printer
from backend.app.models.smart_plug import SmartPlug
from backend.app.services.printer_manager import printer_manager
from backend.app.services.smart_plug_manager import smart_plug_manager

logger = logging.getLogger(__name__)


async def _printer_is_active(db: AsyncSession, printer_id: int) -> bool:
    return bool(await db.scalar(select(Printer.is_active).where(Printer.id == printer_id)))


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
                # Give it a moment to stabilize and get status
                await asyncio.sleep(5)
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
