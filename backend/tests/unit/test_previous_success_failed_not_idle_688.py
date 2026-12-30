"""'Only if the previous print succeeded' on a printer that is not idle (#688).

Follow-up to #714. A printer whose last print failed holds a job set to the
gate whatever else keeps it from the job: a plate to confirm (which every
failed print raises), a sensor, drying. Only a print running or starting on it
makes it "Busy", as that print becomes its last. A job on such a printer goes
back to its model, or is skipped when the user pinned it, before the printer is
switched on or its plate waited for.
"""

from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.models.print_queue import PrintQueueItem
from backend.app.services.print_scheduler import PrintScheduler
from backend.tests.unit.test_scheduler_model_filament_short_3137 import (
    _add_item,
    _get_item,
    queue_db,  # noqa: F401 - fixture
)

pytestmark = pytest.mark.asyncio


async def _failed(ctx, printer_id: int) -> None:
    async with ctx.session_maker() as db:
        db.add(
            PrintQueueItem(printer_id=printer_id, status="failed", position=0, completed_at=datetime.now(timezone.utc))
        )
        await db.commit()


async def _find(ctx, scheduler, *, idle=lambda pid: True, status=None, exclude=frozenset(), **kwargs):
    """The matcher for X1C-1..3, all connected."""
    with (
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch("backend.app.services.print_scheduler.printer_manager.get_status", MagicMock(return_value=status)),
        patch.object(scheduler, "_is_printer_idle", MagicMock(side_effect=lambda pid, *a: idle(pid))),
    ):
        async with ctx.session_maker() as db:
            return await scheduler._find_idle_printer_for_model(db, "X1C", set(exclude), **kwargs)


async def _run(
    ctx,
    scheduler,
    *,
    idle=lambda pid: True,
    connected=lambda pid: True,
    status=None,
    extra_patches=(),
):
    """One queue pass: the deficit gate and the spool naming out of the way, the
    printer reporting whatever ``status`` says."""
    patches = [
        patch.object(scheduler, "_schedule_inventory_alerts", MagicMock()),
        patch("backend.app.services.print_scheduler.async_session", ctx.session_maker),
        patch("backend.app.core.database.async_session", ctx.session_maker),
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(side_effect=connected)),
        patch("backend.app.services.print_scheduler.printer_manager.get_status", MagicMock(return_value=status)),
        patch(
            "backend.app.services.print_scheduler.ha_sensor_manager.blocked_printers",
            AsyncMock(return_value={}),
        ),
        patch("backend.app.services.print_scheduler.plugs_for_printer", AsyncMock(return_value=[])),
        patch.object(scheduler, "_power_on_and_wait", AsyncMock(return_value=False)),
        patch("backend.app.services.notification_service.notification_service.on_queue_job_waiting", AsyncMock()),
        patch("backend.app.services.notification_service.notification_service.on_queue_job_assigned", AsyncMock()),
        patch("backend.app.services.notification_service.notification_service.on_queue_job_skipped", AsyncMock()),
        patch("backend.app.services.print_scheduler.compute_deficit_for_queue_item", AsyncMock(return_value=[])),
        patch("backend.app.services.queue_filament_mapping.compute_deficit_for_queue_item", AsyncMock(return_value=[])),
        patch.object(scheduler, "_filament_short_on", AsyncMock(return_value=False)),
        patch.object(scheduler, "_compute_ams_mapping_for_printer", AsyncMock(return_value=[0])),
        patch.object(scheduler, "_unmatched_requirements", AsyncMock(return_value=[])),
        patch.object(scheduler, "_is_printer_idle", MagicMock(side_effect=lambda pid, *a, **k: idle(pid))),
        patch.object(scheduler, "_check_auto_drying", AsyncMock()),
        patch.object(scheduler, "_ensure_ams_mapping", AsyncMock(return_value=None)),
        patch.object(scheduler, "_block_on_unmatched_filament", AsyncMock(return_value=False)),
        patch.object(scheduler, "_launch_uploads", MagicMock()),
    ]
    with ExitStack() as stack:
        for p in [*patches, *extra_patches]:
            stack.enter_context(p)
        return await scheduler.check_queue()


class TestMatcher:
    async def test_a_failed_printer_waiting_for_its_plate_is_named(self, queue_db):
        result = await _find(
            queue_db,
            PrintScheduler(),
            idle=lambda pid: pid != 1,
            exclude={2, 3},
            failed_printers={1},
            printing_ids={2, 3},
        )
        assert result == (None, "Last print failed: X1C-1 | Busy: X1C-2, X1C-3")

    async def test_a_failed_printer_held_by_a_sensor_or_drying_is_named(self, queue_db):
        result = await _find(
            queue_db, PrintScheduler(), exclude={1, 2, 3}, drying_ids={1}, failed_printers={1}, printing_ids={2, 3}
        )
        assert result == (None, "Last print failed: X1C-1 | Busy: X1C-2, X1C-3")

    async def test_a_short_failed_printer_waiting_for_its_plate_gets_no_filament_hold(self, queue_db):
        async def is_short(pid):
            return pid == 1

        result = await _find(
            queue_db,
            PrintScheduler(),
            idle=lambda pid: pid != 1,
            exclude={2, 3},
            failed_printers={1},
            printing_ids={2, 3},
            is_short=is_short,
            short_is_missing=True,
        )
        # The failed print holds it first; the spool wait would be asked for and
        # then refused by the gate (#688).
        assert result == (None, "Last print failed: X1C-1 | Busy: X1C-2, X1C-3")

    async def test_a_failed_printer_without_the_forced_colour_gets_no_filament_hold(self, queue_db):
        scheduler = PrintScheduler()
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_color_match": True}]
        with patch.object(
            scheduler,
            "_get_missing_force_color_slots",
            MagicMock(side_effect=lambda pid, _o: ["PLA (#FF0000)"] if pid == 1 else []),
        ):
            result = await _find(
                queue_db,
                scheduler,
                idle=lambda pid: False,
                exclude={2, 3},
                failed_printers={1},
                filament_overrides=overrides,
            )
        # The failed printer is named for the failed print, not asked for the
        # colour it lacks (#688): the gate would refuse the job anyway.
        assert result == (None, "Last print failed: X1C-1 | Busy: X1C-2, X1C-3")

    async def test_a_print_started_on_the_printer_reads_busy(self, queue_db):
        """Not one of the queue's: the printer reports it running."""
        result = await _find(
            queue_db,
            PrintScheduler(),
            idle=lambda pid: False,
            status=SimpleNamespace(state="RUNNING"),
            failed_printers={1},
        )
        assert result == (None, "Busy: X1C-1, X1C-2, X1C-3")


class TestJobOnAFailedPrinter:
    async def test_a_staged_model_job_goes_back_without_waking_the_printer(self, queue_db):
        await _failed(queue_db, 1)
        item_id = await _add_item(queue_db, printer_id=1, target_model="X1C", require_previous_success=True)
        scheduler = PrintScheduler()
        power_on = AsyncMock(return_value=False)

        await _run(
            queue_db,
            scheduler,
            connected=lambda pid: pid != 1,
            extra_patches=[patch.object(scheduler, "_power_on_and_wait", power_on)],
        )

        power_on.assert_not_awaited()
        assert (await _get_item(queue_db, item_id)).printer_id is None

    async def test_a_pinned_job_is_skipped_without_waking_the_printer(self, queue_db):
        await _failed(queue_db, 1)
        item_id = await _add_item(queue_db, printer_id=1, target_model=None, require_previous_success=True)
        scheduler = PrintScheduler()
        power_on = AsyncMock(return_value=False)

        await _run(
            queue_db,
            scheduler,
            connected=lambda pid: pid != 1,
            extra_patches=[patch.object(scheduler, "_power_on_and_wait", power_on)],
        )

        power_on.assert_not_awaited()
        assert (await _get_item(queue_db, item_id)).status == "skipped"

    async def test_a_staged_job_does_not_wait_for_the_failed_printers_plate(self, queue_db):
        await _failed(queue_db, 1)
        item_id = await _add_item(queue_db, printer_id=1, target_model="X1C", require_previous_success=True)

        await _run(queue_db, PrintScheduler(), idle=lambda pid: pid != 1)

        item = await _get_item(queue_db, item_id)
        assert (item.printer_id, item.waiting_reason) == (None, None)

    async def test_a_pinned_job_behind_a_new_print_waits(self, queue_db):
        """The print running there becomes the printer's last: nothing to skip for yet."""
        await _failed(queue_db, 1)
        await _add_item(queue_db, printer_id=1, status="printing")
        item_id = await _add_item(queue_db, printer_id=1, target_model=None, require_previous_success=True, position=2)

        await _run(queue_db, PrintScheduler(), idle=lambda pid: pid != 1)

        item = await _get_item(queue_db, item_id)
        # Not skipped, and the "Busy:" wording alone is not what the hold is for
        # (#1148): the row stays as it is until the print ends.
        assert (item.status, item.printer_id) == ("pending", 1)


class TestWhatCountsAsPrinting:
    """A pass names a failed X1C-1 "Busy" only while a print runs or starts there.

    X1C-2 and X1C-3 are printing queue jobs, so a model job with the gate has
    nowhere to go and its reason says why of each printer.
    """

    async def _pass(self, ctx, scheduler, *, extra=()):
        await _failed(ctx, 1)
        for pid in (2, 3):
            await _add_item(ctx, printer_id=pid, status="printing")
        item_id = await _add_item(ctx, target_model="X1C", require_previous_success=True, position=5)
        await _run(ctx, scheduler, idle=lambda pid: pid == 1, extra_patches=extra)
        return (await _get_item(ctx, item_id)).waiting_reason

    async def test_idle_it_reads_last_print_failed(self, queue_db):
        reason = await self._pass(queue_db, PrintScheduler())
        assert reason.startswith("Last print failed: X1C-1")
        assert "Busy: X1C-2, X1C-3" in reason

    async def test_a_queue_job_printing_there(self, queue_db):
        await _add_item(queue_db, printer_id=1, status="printing")
        reason = await self._pass(queue_db, PrintScheduler())
        assert "Last print failed" not in reason
        assert "Busy: X1C-1, X1C-2, X1C-3" in reason

    async def test_an_upload_in_flight(self, queue_db):
        scheduler = PrintScheduler()
        scheduler._inflight = {999: (MagicMock(), 1)}
        reason = await self._pass(queue_db, scheduler)
        assert "Busy: X1C-1, X1C-2, X1C-3" in reason

    async def test_inside_the_post_dispatch_hold(self, queue_db):
        scheduler = PrintScheduler()
        scheduler._dispatch_holds = {1: object()}
        reason = await self._pass(
            queue_db,
            scheduler,
            extra=[patch.object(scheduler, "_printer_in_dispatch_hold", MagicMock(return_value=True))],
        )
        assert "Busy: X1C-1, X1C-2, X1C-3" in reason

    async def test_claimed_by_a_job_this_pass(self, queue_db):
        """A job without the gate takes X1C-1 first; the print it starts becomes the last."""
        await _add_item(queue_db, printer_id=1, position=1)
        reason = await self._pass(queue_db, PrintScheduler())
        assert "Busy: X1C-1, X1C-2, X1C-3" in reason
