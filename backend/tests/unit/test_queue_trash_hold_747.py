"""A queue job whose library file is in the trash waits instead of failing (#747).

The file can be restored from the trash, so the job says that and asks for
nothing else (no filament, no plate). The entry follows the printer it is
assigned to until the file is back.
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem, PrintQueueVariant
from backend.app.services.library_queue_references import (
    fail_missing_library_source,
    trashed_file_hold_reason,
    trashed_library_file_name,
)
from backend.app.services.print_scheduler import PrintScheduler
from backend.app.services.queue_dispatch_state import hold_pending_item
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


async def _loaded_item(ctx, item_id: int) -> PrintQueueItem:
    """The row as one scheduler pass holds it: variants and their files loaded."""
    async with ctx.session_maker() as db:
        return (
            await db.execute(
                select(PrintQueueItem)
                .options(
                    selectinload(PrintQueueItem.library_file),
                    selectinload(PrintQueueItem.variants).selectinload(PrintQueueVariant.library_file),
                )
                .where(PrintQueueItem.id == item_id)
            )
        ).scalar_one()


async def _variant_item(ctx, *, trashed: tuple[bool, bool], models=("X1C", "P1S")) -> tuple[int, list[str]]:
    """A cross-model job (#671): no direct library file, one variant per model."""
    names = ["h2s-slice.3mf", "p1s-slice.3mf"]
    async with ctx.session_maker() as db:
        files = [
            LibraryFile(
                filename=name,
                file_path=f"/library/{name}",
                file_size=10,
                file_type="3mf",
                file_metadata={"sliced_for_model": model},
                deleted_at=datetime.now(timezone.utc) if is_trashed else None,
            )
            for name, model, is_trashed in zip(names, models, trashed, strict=True)
        ]
        db.add_all(files)
        await db.flush()
        item = PrintQueueItem(printer_id=None, target_model=None, status="pending", position=1)
        db.add(item)
        await db.flush()
        for position, (file, model) in enumerate(zip(files, models, strict=True)):
            db.add(
                PrintQueueVariant(
                    queue_item_id=item.id,
                    library_file_id=file.id,
                    target_model=model,
                    position=position,
                )
            )
        await db.commit()
        return item.id, names


class TestVariants:
    async def test_every_variant_trashed_holds_the_job_with_the_restore_reason(self, queue_db):
        item_id, names = await _variant_item(queue_db, trashed=(True, True))
        launched = MagicMock()

        await _run(queue_db, PrintScheduler(), short=set(), launched=launched)

        launched.assert_not_called()
        item = await _item(queue_db, item_id)
        assert item.status == "pending"
        assert item.waiting_reason == trashed_file_hold_reason(names[0])
        assert item.error_message is None

    async def test_the_first_trashed_variant_names_the_hold(self, queue_db):
        item_id, names = await _variant_item(queue_db, trashed=(True, True))

        assert trashed_library_file_name(await _loaded_item(queue_db, item_id)) == names[0]

    async def test_one_variant_still_in_the_library_is_not_held_for_the_trash(self, queue_db):
        item_id, names = await _variant_item(queue_db, trashed=(True, False))
        launched = MagicMock()

        await _run(queue_db, PrintScheduler(), short=set(), launched=launched)

        item = await _item(queue_db, item_id)
        assert trashed_library_file_name(await _loaded_item(queue_db, item_id)) is None
        assert item.waiting_reason != trashed_file_hold_reason(names[0])
        assert item.status == "pending"

    async def test_a_variant_gone_altogether_is_not_a_restore_the_user_can_do(self, queue_db):
        item_id, names = await _variant_item(queue_db, trashed=(True, True))
        async with queue_db.session_maker() as db:
            variant = (
                (await db.execute(select(PrintQueueVariant).where(PrintQueueVariant.queue_item_id == item_id)))
                .scalars()
                .all()
            )
            await db.delete(await db.get(LibraryFile, variant[1].library_file_id))
            await db.commit()

        assert trashed_library_file_name(await _loaded_item(queue_db, item_id)) is None


class TestRace:
    """The hold write must not overwrite a concurrent cancel or edit (#747)."""

    async def test_the_hold_is_written_while_the_row_is_unchanged(self, queue_db):
        item_id = await _add_item(queue_db, printer_id=1, target_model=None)
        item = await _loaded_item(queue_db, item_id)
        reason = trashed_file_hold_reason("job.gcode.3mf")

        async with queue_db.session_maker() as db:
            assert await hold_pending_item(db, item, waiting_reason=reason) is True

        assert (await _item(queue_db, item_id)).waiting_reason == reason

    async def test_a_concurrent_cancel_is_not_overwritten_by_the_hold(self, queue_db):
        item_id = await _add_item(queue_db, printer_id=1, target_model=None)
        await _trash_library_file(queue_db, item_id)
        scheduler = PrintScheduler()
        stale = await _loaded_item(queue_db, item_id)
        async with queue_db.session_maker() as db:
            item = await db.get(PrintQueueItem, item_id)
            item.status = "cancelled"
            item.completed_at = datetime.now(timezone.utc)
            await db.commit()

        async with queue_db.session_maker() as db:
            assert await scheduler._hold_trashed_library_file(db, stale) is True

        item = await _item(queue_db, item_id)
        assert item.status == "cancelled"
        assert item.waiting_reason is None

    async def test_a_concurrent_edit_keeps_the_newer_row(self, queue_db):
        item_id = await _add_item(queue_db, printer_id=1, target_model=None)
        stale = await _loaded_item(queue_db, item_id)
        async with queue_db.session_maker() as db:
            item = await db.get(PrintQueueItem, item_id)
            item.filament_overrides = '[{"slot_id": 1, "color": "#00FF00"}]'
            await db.commit()

        async with queue_db.session_maker() as db:
            written = await hold_pending_item(db, stale, waiting_reason=trashed_file_hold_reason("job.gcode.3mf"))

        assert written is False
        assert (await _item(queue_db, item_id)).waiting_reason is None

    async def test_the_dispatch_hold_does_not_overwrite_a_cancel(self, queue_db):
        item_id = await _add_item(queue_db, printer_id=1, target_model=None)
        await _trash_library_file(queue_db, item_id)
        stale = await _loaded_item(queue_db, item_id)
        async with queue_db.session_maker() as db:
            item = await db.get(PrintQueueItem, item_id)
            item.status = "cancelled"
            item.completed_at = datetime.now(timezone.utc)
            await db.commit()

        async with queue_db.session_maker() as db:
            assert await fail_missing_library_source(db, stale) is False

        item = await _item(queue_db, item_id)
        assert item.status == "cancelled"
        assert item.waiting_reason is None
