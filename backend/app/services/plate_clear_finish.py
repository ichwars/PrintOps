"""Decide whether a printer waits for a plate confirmation after a print (#630).

The completion callback knows the printer and the run, not the file — so the
decision lives here, in one place, and the callback stays a single call. The job's
own ``clears_plate`` rides on the archive the dispatch wrote it to.

Precedence matches the dispatch gate exactly: the printer's own setting decides on
its own; only when it is unset does the app setting apply, and then a job that
clears its own plate needs no confirmation. Files that declare nothing behave
exactly as before.
"""

import logging

from sqlalchemy import select

from backend.app.core.database import async_session
from backend.app.models.archive import PrintArchive
from backend.app.models.settings import Settings
from backend.app.services import plate_clear
from backend.app.services.printer_manager import printer_manager

logger = logging.getLogger(__name__)


async def _app_requirement(db) -> bool:
    value = await db.scalar(select(Settings.value).where(Settings.key == "require_plate_clear"))
    return (value or "").lower() == "true"


async def finish_needs_plate_confirmation(printer_id: int, archive_id: int | None) -> bool:
    """Whether this printer must wait for a human after the run that just ended."""
    try:
        async with async_session() as db:
            job_clears_plate = False
            if archive_id is not None:
                job_clears_plate = bool(
                    await db.scalar(select(PrintArchive.clears_plate).where(PrintArchive.id == archive_id))
                )
            requirement = await _app_requirement(db)
    except Exception:
        # The flag is a safety prompt, not a print decision: if the settings row
        # cannot be read, fall back to today's behaviour and ask for the plate.
        logger.warning("Plate-clear policy unreadable for printer %s; assuming a confirmation", printer_id)
        return True
    return plate_clear.finish_requires_confirmation(printer_id, requirement, job_clears_plate=job_clears_plate)


async def mark_plate_clear_after_print(printer_id: int, archive_id: int | None) -> None:
    """Set the printer's persisted plate-clear wait when the run left material behind."""
    if await finish_needs_plate_confirmation(printer_id, archive_id):
        printer_manager.set_awaiting_plate_clear(printer_id, True)
