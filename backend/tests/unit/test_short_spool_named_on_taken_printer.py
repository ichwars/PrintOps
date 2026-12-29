"""A short spool on a taken printer is named next to its hold (#689, #750).

With Loaded filament first on, a job pinned to a printer that is printing, out
of plates, out of its card or held by a sensor names its short spool first:
the row says what to load, not only why the printer cannot take the job
(#3964, #4020 upstream). Without the setting — or with nothing short — the
row keeps its reason: the "Busy:" wording alone is not what these holds are
for, and a lifted sensor hold must not be replaced by it (#1148). The model
branch words a busy short printer in the waiting reason too, next to "Busy".
"""

from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.settings import Settings
from backend.app.services.print_scheduler import PrintScheduler
from backend.app.services.queue_material_policy import MATERIAL_RESTRICTED
from backend.tests.unit.test_no_sd_card_hold_705 import _state
from backend.tests.unit.test_scheduler_model_filament_short_3137 import (
    _DEFICIT,
    _add_item,
    _get_item,
    _short_on,
    queue_db,  # noqa: F401 - fixture
)

_DEFICIT_TEXT = "PLA (40 g left, needs 120 g)"


async def _set_setting(ctx, key: str, value: str) -> None:
    async with ctx.session_maker() as db:
        db.add(Settings(key=key, value=value))
        await db.commit()


async def _run(
    ctx, scheduler, *, short: set[int], launched, idle=lambda pid: True, blocked=None, state=None, parked_drying=False
):
    """One queue pass: the deficit gate real, the spool naming readable, the
    printer reporting whatever ``state`` says and the drying cycle parked."""

    async def deficit(db, item, *, printer_id=None, ams_mapping=None):
        return _DEFICIT if (printer_id or item.printer_id) in short else []

    patches = [
        patch.object(scheduler, "_schedule_inventory_alerts", MagicMock()),
        patch("backend.app.services.print_scheduler.async_session", ctx.session_maker),
        patch("backend.app.core.database.async_session", ctx.session_maker),
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch("backend.app.services.print_scheduler.printer_manager.get_status", MagicMock(return_value=state)),
        patch(
            "backend.app.services.print_scheduler.ha_sensor_manager.blocked_printers",
            AsyncMock(return_value=blocked or {}),
        ),
        patch("backend.app.services.notification_service.notification_service.on_queue_job_waiting", AsyncMock()),
        patch("backend.app.services.notification_service.notification_service.on_queue_job_assigned", AsyncMock()),
        patch("backend.app.services.print_scheduler.compute_deficit_for_queue_item", AsyncMock(side_effect=deficit)),
        patch(
            "backend.app.services.queue_filament_mapping.compute_deficit_for_queue_item",
            AsyncMock(side_effect=deficit),
        ),
        patch.object(scheduler, "_filament_short_on", _short_on(short)),
        patch.object(scheduler, "_compute_ams_mapping_for_printer", AsyncMock(return_value=[0])),
        patch.object(scheduler, "_unmatched_requirements", AsyncMock(return_value=[])),
        patch.object(scheduler, "_is_printer_idle", MagicMock(side_effect=lambda pid, *a, **k: idle(pid))),
        patch.object(scheduler, "_check_auto_drying", AsyncMock()),
        patch.object(scheduler, "_ensure_ams_mapping", AsyncMock(return_value=None)),
        patch.object(scheduler, "_block_on_unmatched_filament", AsyncMock(return_value=False)),
        patch.object(scheduler, "_launch_uploads", launched),
    ]
    if parked_drying:
        patches.append(patch("backend.app.services.queue_drying.only_parked_countdowns", MagicMock(return_value=True)))
    with ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        return await scheduler.check_queue()


class TestBusyHold:
    """``_hold_busy_printer`` — the pinned-job hold on a printer that is taken."""

    async def _hold(self, ctx, *, name_spool: bool, drying: bool = False, reason=None, deficits=_DEFICIT):
        scheduler = PrintScheduler()
        async with ctx.session_maker() as db:
            item = PrintQueueItem(printer_id=1, status="pending", position=1, waiting_reason=reason)
            db.add(item)
            await db.commit()
            with (
                patch.object(scheduler, "_compute_ams_mapping_for_printer", AsyncMock(return_value=[0])),
                patch.object(scheduler, "_unmatched_requirements", AsyncMock(return_value=[])),
                patch(
                    "backend.app.services.queue_filament_mapping.compute_deficit_for_queue_item",
                    AsyncMock(return_value=deficits),
                ),
            ):
                await scheduler._hold_busy_printer(db, item, drying=drying, name_spool=name_spool)
            await db.commit()
            return item.waiting_reason

    @pytest.mark.asyncio
    async def test_names_the_short_spool_first(self, queue_db):
        assert await self._hold(queue_db, name_spool=True) == f"Waiting for filament: {_DEFICIT_TEXT} | Busy: X1C-1"

    @pytest.mark.asyncio
    async def test_without_the_setting_writes_nothing(self, queue_db):
        """#1148: a printer merely printing must not put "Busy:" on the row."""
        assert await self._hold(queue_db, name_spool=False) is None

    @pytest.mark.asyncio
    async def test_nothing_short_writes_nothing(self, queue_db):
        assert await self._hold(queue_db, name_spool=True, deficits=[]) is None

    @pytest.mark.asyncio
    async def test_a_material_hold_stays(self, queue_db):
        assert await self._hold(queue_db, name_spool=True, reason=MATERIAL_RESTRICTED) == MATERIAL_RESTRICTED

    @pytest.mark.asyncio
    async def test_a_drying_printer_carries_no_spool_naming(self, queue_db):
        """Its cycle ends on its own; the naming would only hold the job again."""
        assert await self._hold(queue_db, name_spool=True, drying=True) == "Busy: X1C-1 (drying)"


class TestNoSdCardHold:
    """``_hold_for_no_sd_card`` — the card wording gains the spool (#4020)."""

    async def _hold(self, ctx, *, name_spool: bool):
        scheduler = PrintScheduler()
        async with ctx.session_maker() as db:
            item = PrintQueueItem(printer_id=1, status="pending", position=1)
            db.add(item)
            await db.commit()
            with (
                patch(
                    "backend.app.services.print_scheduler.printer_manager.is_connected",
                    MagicMock(return_value=True),
                ),
                patch(
                    "backend.app.services.print_scheduler.printer_manager.get_status",
                    MagicMock(return_value=_state()),
                ),
                patch.object(scheduler, "_compute_ams_mapping_for_printer", AsyncMock(return_value=[0])),
                patch.object(scheduler, "_unmatched_requirements", AsyncMock(return_value=[])),
                patch(
                    "backend.app.services.queue_filament_mapping.compute_deficit_for_queue_item",
                    AsyncMock(return_value=_DEFICIT),
                ),
            ):
                skip: dict[str, int] = {}
                assert await scheduler._hold_for_no_sd_card(db, item, skip, name_spool=name_spool) is True
            await db.commit()
            return item.waiting_reason

    @pytest.mark.asyncio
    async def test_names_the_short_spool_next_to_the_card(self, queue_db):
        assert (
            await self._hold(queue_db, name_spool=True) == f"Waiting for filament: {_DEFICIT_TEXT} | No SD card: X1C-1"
        )

    @pytest.mark.asyncio
    async def test_without_the_setting_the_card_wording_stands(self, queue_db):
        assert await self._hold(queue_db, name_spool=False) == "No SD card: X1C-1"


class TestMatcherReason:
    """The model branch's waiting reason for taken printers (#3964)."""

    async def _find(self, ctx, *, is_short, short_is_missing: bool, required_types=None, missing_types=None):
        scheduler = PrintScheduler()
        patches = [
            patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
            patch("backend.app.services.print_scheduler.printer_manager.get_status", MagicMock(return_value=None)),
            patch.object(scheduler, "_is_printer_idle", MagicMock(return_value=False)),
        ]
        if missing_types is not None:
            patches.append(
                patch.object(scheduler, "_get_missing_filament_types", MagicMock(return_value=missing_types))
            )
        with ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            async with ctx.session_maker() as db:
                return await scheduler._find_idle_printer_for_model(
                    db,
                    "X1C",
                    set(),
                    required_filament_types=required_types,
                    is_short=is_short,
                    short_is_missing=short_is_missing,
                )

    @pytest.mark.asyncio
    async def test_a_busy_short_printer_is_named_next_to_busy(self, queue_db):
        is_short = AsyncMock(side_effect=lambda pid: pid == 2)

        printer_id, reason = await self._find(queue_db, is_short=is_short, short_is_missing=True)

        assert printer_id is None
        assert reason == "Waiting for filament: X1C-2 (needs more filament) | Busy: X1C-1, X1C-2, X1C-3"

    @pytest.mark.asyncio
    async def test_without_the_setting_the_row_stays_plain_busy(self, queue_db):
        is_short = AsyncMock(side_effect=lambda pid: pid == 2)

        _printer_id, reason = await self._find(queue_db, is_short=is_short, short_is_missing=False)

        assert reason == "Busy: X1C-1, X1C-2, X1C-3"
        is_short.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_printer_missing_a_type_is_not_asked(self, queue_db):
        """It may be given the filament before it is free: plain "Busy", as before."""
        is_short = AsyncMock(side_effect=lambda pid: pid == 2)

        _printer_id, reason = await self._find(
            queue_db,
            is_short=is_short,
            short_is_missing=True,
            required_types=["PETG"],
            missing_types=["PETG"],
        )

        assert reason == "Busy: X1C-1, X1C-2, X1C-3"
        is_short.assert_not_awaited()


class TestPinnedJob:
    """The setting wired through a full queue pass (#689, #750)."""

    @pytest.mark.asyncio
    async def test_a_printing_printer_names_its_short_spool(self, queue_db):
        await _set_setting(queue_db, "queue_loaded_filament_first", "true")
        item_id = await _add_item(queue_db, printer_id=1)
        launched = MagicMock()

        await _run(queue_db, PrintScheduler(), short={1}, launched=launched, idle=lambda pid: False)

        launched.assert_not_called()
        item = await _get_item(queue_db, item_id)
        assert item.status == "pending"
        assert item.waiting_reason == f"Waiting for filament: {_DEFICIT_TEXT} | Busy: X1C-1"

    @pytest.mark.asyncio
    async def test_an_interlocked_printer_names_its_short_spool(self, queue_db):
        await _set_setting(queue_db, "queue_loaded_filament_first", "true")
        item_id = await _add_item(queue_db, printer_id=1)

        await _run(queue_db, PrintScheduler(), short={1}, launched=MagicMock(), blocked={1: "Enclosure Door"})

        item = await _get_item(queue_db, item_id)
        assert item.waiting_reason == f"Waiting for filament: {_DEFICIT_TEXT} | Waiting on Enclosure Door"

    @pytest.mark.asyncio
    async def test_a_printer_without_its_card_names_its_short_spool(self, queue_db):
        await _set_setting(queue_db, "queue_loaded_filament_first", "true")
        item_id = await _add_item(queue_db, printer_id=1)

        await _run(queue_db, PrintScheduler(), short={1}, launched=MagicMock(), state=_state())

        item = await _get_item(queue_db, item_id)
        assert item.waiting_reason == f"Waiting for filament: {_DEFICIT_TEXT} | No SD card: X1C-1"

    @pytest.mark.asyncio
    async def test_without_the_setting_a_printing_printer_writes_nothing(self, queue_db):
        """#1148: merely printing keeps the row as it was — no "Busy:" on it."""
        item_id = await _add_item(queue_db, printer_id=1)

        await _run(queue_db, PrintScheduler(), short={1}, launched=MagicMock(), idle=lambda pid: False)

        assert (await _get_item(queue_db, item_id)).waiting_reason is None

    @pytest.mark.asyncio
    async def test_a_drying_printer_carries_no_spool_naming(self, queue_db):
        await _set_setting(queue_db, "queue_loaded_filament_first", "true")
        await _set_setting(queue_db, "queue_drying_block", "true")
        item_id = await _add_item(queue_db, printer_id=1)
        scheduler = PrintScheduler()
        scheduler._drying_in_progress[1] = 100

        await _run(queue_db, scheduler, short={1}, launched=MagicMock(), idle=lambda pid: False, parked_drying=True)

        assert (await _get_item(queue_db, item_id)).waiting_reason == "Busy: X1C-1 (drying)"
