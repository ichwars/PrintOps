"""A queue job whose library file is in the trash waits instead of failing (#747).

The file can be restored from the trash, so the job says that and asks for
nothing else (no filament, no plate). The entry follows the printer it is
assigned to until the file is back.
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem
from backend.app.services.library_queue_references import trashed_file_hold_reason
from backend.app.services.print_scheduler import PrintScheduler
from backend.tests.unit.test_scheduler_model_filament_short_3137 import (
    _add_item,
    _run,
    queue_db,  # noqa: F401 - fixture
)

pytestmark = pytest.mark.asyncio


async def _trash_library_file(ctx, item_id: int) -> str:
    async with ctx.session_maker() as db:
        item = await db.get(PrintQueueItem, item_id)
        library_file = await db.get(LibraryFile, item.library_file_id)
        library_file.deleted_at = datetime.now(timezone.utc)
        await db.commit()
        return library_file.filename


async def _item(ctx, item_id: int) -> PrintQueueItem:
    async with ctx.session_maker() as db:
        return await db.get(PrintQueueItem, item_id)


async def test_a_trashed_file_holds_the_job_with_the_restore_reason(queue_db):
    """The job stays pending, says the file is in the trash, and starts nothing."""
    item_id = await _add_item(queue_db, printer_id=1, target_model=None, manual_start=True)
    filename = await _trash_library_file(queue_db, item_id)
    launched = MagicMock()

    await _run(queue_db, PrintScheduler(), short={1}, launched=launched)

    launched.assert_not_called()
    item = await _item(queue_db, item_id)
    assert item.status == "pending"
    assert item.completed_at is None
    assert item.error_message is None
    assert item.waiting_reason == trashed_file_hold_reason(filename)
    assert item.manual_start is True


async def test_a_restored_file_clears_the_hold_and_dispatches(queue_db):
    """The entry follows the job: restore the file and the printer can take it."""
    item_id = await _add_item(queue_db, printer_id=1, target_model=None, manual_start=False)
    await _trash_library_file(queue_db, item_id)
    scheduler = PrintScheduler()
    await _run(queue_db, scheduler, short=set(), launched=MagicMock())

    async with queue_db.session_maker() as db:
        item = await db.get(PrintQueueItem, item_id)
        library_file = await db.get(LibraryFile, item.library_file_id)
        library_file.deleted_at = None
        await db.commit()

    launched = MagicMock()
    await _run(queue_db, scheduler, short=set(), launched=launched)

    item = await _item(queue_db, item_id)
    assert item.waiting_reason is None
    launched.assert_called_once()
