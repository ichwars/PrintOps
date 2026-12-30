"""A staged job's filament hold follows the printer, its spools and the job (#747).

A staged (manual-start) job no longer reaches the gates that wrote its filament
hold, so the hold is carried from pass to pass. It is read again once what it
was read from changes: the printer it sits on, the trays that printer reports,
the spools assigned there or the job's own colours. A switched-off printer
reports no trays, which is no change to read against, so it keeps the entry.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.spool import Spool
from backend.app.models.spool_assignment import SpoolAssignment
from backend.app.services.print_scheduler import PrintScheduler
from backend.tests.unit.test_scheduler_model_filament_short_3137 import (
    _add_item,
    queue_db,  # noqa: F401 - fixture
)

pytestmark = pytest.mark.asyncio

RED = {"type": "PLA", "color": "#FF0000"}
NEEDS_RED = "Needs PLA #FF0000"
PETG_TRAY = {"id": "0", "tray_type": "PETG", "tray_color": "76D9F4FF"}
RED_TRAY = {"id": "1", "tray_type": "PLA", "tray_color": "FF0000FF"}


def _status(*trays: dict) -> SimpleNamespace:
    return SimpleNamespace(raw_data={"ams": [{"id": "0", "tray": list(trays)}]})


async def _staged(ctx, *, printer_id: int = 1, waiting_reason: str | None = None, short: bool = False, **fields):
    """A pinned, manual-start job: the shape a filament hold leaves behind."""
    return await _add_item(
        ctx,
        printer_id=printer_id,
        target_model=None,
        manual_start=True,
        waiting_reason=waiting_reason,
        filament_short=short,
        **fields,
    )


async def _pass(ctx, scheduler, item_id, *, trays, unmatched=(), short=False):
    """One scheduler look at the staged job; returns (held, the row as this pass saw it)."""
    status = _status(*trays) if trays is not None else None
    check = AsyncMock(return_value=list(unmatched))
    short_check = AsyncMock(return_value=short)
    with (
        patch("backend.app.services.print_scheduler.printer_manager.get_status", MagicMock(return_value=status)),
        patch.object(scheduler, "_unmatched_requirements", check),
        patch.object(scheduler, "_filament_short_on", short_check),
    ):
        async with ctx.session_maker() as db:
            item = await db.get(PrintQueueItem, item_id)
            held = await scheduler._waiting_for_manual_start(db, item, set(), False)
    return held, item, check, short_check


async def _item(ctx, item_id: int) -> PrintQueueItem:
    async with ctx.session_maker() as db:
        return await db.get(PrintQueueItem, item_id)


async def _edit(ctx, item_id: int, **values) -> None:
    async with ctx.session_maker() as db:
        item = await db.get(PrintQueueItem, item_id)
        for field, value in values.items():
            setattr(item, field, value)
        await db.commit()


async def _assign_spool(ctx, printer_id: int = 1, *, weight_used: float = 0.0) -> int:
    async with ctx.session_maker() as db:
        spool = Spool(material="PLA", label_weight=1000, weight_used=weight_used)
        db.add(spool)
        await db.flush()
        db.add(SpoolAssignment(spool_id=spool.id, printer_id=printer_id, ams_id=0, tray_id=0))
        await db.commit()
        return spool.id


class TestCarriedWhileNothingChanges:
    async def test_unchanged_trays_carry_the_hold_without_reading_it(self, queue_db):
        scheduler = PrintScheduler()
        item_id = await _staged(queue_db, waiting_reason=NEEDS_RED)

        _, item, check, _ = await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), unmatched=[RED])
        assert item.waiting_reason == NEEDS_RED

        _, item, check, _ = await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), unmatched=[])

        check.assert_not_awaited()
        assert item.waiting_reason == NEEDS_RED


class TestTraysChanged:
    async def test_loading_the_filament_takes_the_hold_away(self, queue_db):
        scheduler = PrintScheduler()
        item_id = await _staged(queue_db, waiting_reason=NEEDS_RED)
        await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), unmatched=[RED])

        _, item, check, _ = await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY, RED_TRAY), unmatched=[])

        check.assert_awaited()
        assert item.waiting_reason is None

    async def test_a_changed_colour_is_named_again(self, queue_db):
        scheduler = PrintScheduler()
        item_id = await _staged(queue_db, waiting_reason=NEEDS_RED)
        await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), unmatched=[RED])

        green = [{"type": "PLA", "color": "#00FF00"}]
        _, item, check, _ = await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY, RED_TRAY), unmatched=green)

        check.assert_awaited()
        assert item.waiting_reason == "Needs PLA #00FF00"


class TestPrinterChanged:
    async def test_a_job_moved_to_another_printer_is_read_there(self, queue_db):
        scheduler = PrintScheduler()
        item_id = await _staged(queue_db, printer_id=1, waiting_reason=NEEDS_RED)
        await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), unmatched=[RED])

        await _edit(queue_db, item_id, printer_id=2)
        _, item, check, _ = await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), unmatched=[])

        check.assert_awaited()
        assert item.printer_id == 2
        assert item.waiting_reason is None


class TestSpoolsChanged:
    async def test_assigning_a_spool_on_the_printer_is_read_again(self, queue_db):
        scheduler = PrintScheduler()
        item_id = await _staged(queue_db, short=True)
        _, item, _, _ = await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), short=True)
        assert item.filament_short is True

        await _assign_spool(queue_db)
        _, item, _, short_check = await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), short=False)

        short_check.assert_awaited()
        assert item.filament_short is False

    async def test_nothing_assigned_keeps_the_carried_entry(self, queue_db):
        scheduler = PrintScheduler()
        item_id = await _staged(queue_db, short=True)
        await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), short=True)

        _, item, _, short_check = await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), short=False)

        short_check.assert_not_awaited()
        assert item.filament_short is True

    async def test_a_spool_on_another_printer_changes_nothing(self, queue_db):
        scheduler = PrintScheduler()
        item_id = await _staged(queue_db, printer_id=1, short=True)
        await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), short=True)

        await _assign_spool(queue_db, printer_id=2)
        _, item, _, short_check = await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), short=False)

        short_check.assert_not_awaited()
        assert item.filament_short is True


class TestPrinterOffline:
    async def test_a_switched_off_printer_keeps_the_entry(self, queue_db):
        scheduler = PrintScheduler()
        item_id = await _staged(queue_db, waiting_reason=NEEDS_RED)
        await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), unmatched=[RED])

        _, item, check, _ = await _pass(queue_db, scheduler, item_id, trays=None, unmatched=[])

        check.assert_not_awaited()
        assert item.waiting_reason == NEEDS_RED

        # Back on with the same trays: still nothing to read again.
        _, item, check, _ = await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), unmatched=[])
        check.assert_not_awaited()
        assert item.waiting_reason == NEEDS_RED

    async def test_a_switched_off_printer_still_follows_an_edited_job(self, queue_db):
        scheduler = PrintScheduler()
        item_id = await _staged(queue_db, short=True)
        await _pass(queue_db, scheduler, item_id, trays=None, short=True)

        await _edit(queue_db, item_id, filament_overrides='[{"slot_id": 1, "color": "#00FF00"}]')
        _, item, _, short_check = await _pass(queue_db, scheduler, item_id, trays=None, short=False)

        short_check.assert_awaited()
        assert item.filament_short is False


class TestState:
    async def test_the_state_is_dropped_when_nothing_holds_the_job(self, queue_db):
        scheduler = PrintScheduler()
        item_id = await _staged(queue_db, short=True)
        await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), short=True)

        await _assign_spool(queue_db)
        await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), short=False)

        assert scheduler._hold_states == {}

    async def test_a_left_job_is_forgotten(self, queue_db):
        scheduler = PrintScheduler()
        item_id = await _staged(queue_db, short=True)
        await _pass(queue_db, scheduler, item_id, trays=(PETG_TRAY,), short=True)
        assert item_id in scheduler._hold_states

        scheduler._reset_filament_pass([])

        assert scheduler._hold_states == {}


async def test_a_state_that_cannot_be_read_carries_the_hold(queue_db):
    scheduler = PrintScheduler()
    item_id = await _staged(queue_db, waiting_reason=NEEDS_RED)
    item = await _item(queue_db, item_id)
    with (
        patch.object(scheduler, "_staged_hold_state", AsyncMock(side_effect=RuntimeError("db gone"))),
        patch("backend.app.services.print_scheduler.printer_manager.get_status", MagicMock(return_value=None)),
    ):
        async with queue_db.session_maker() as db:
            assert await scheduler._waiting_for_manual_start(db, item, set(), False) is True
    assert item.waiting_reason == NEEDS_RED
