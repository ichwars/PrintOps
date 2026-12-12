"""One queue order for pinned and "Any <model>" jobs (#3200).

Three P2S printers. The user dragged a job pinned to printer 1 above two
"Any P2S" jobs, printer 1 finished, and it started one of the "Any" jobs from
further down the queue. The pinned job sat at the top saying "Busy".

The scheduler read the queue ``ORDER BY printer_id, position``, which put the
lane ahead of the position. A model-based job has ``printer_id`` NULL, which
SQLite sorts first and PostgreSQL sorts last, so which job won a printer both
wanted was decided by the database, never by where the user put it.

These run on SQLite, where the "Any" jobs used to win.
"""

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import backend.app.models  # noqa: F401 - populate Base.metadata
from backend.app.core.database import Base
from backend.app.models.library import LibraryFile
from backend.app.models.print_batch import PrintBatch
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.models.settings import Settings
from backend.app.services.print_scheduler import PrintScheduler


@pytest.fixture
async def ctx():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)

    async with session_maker() as db:
        for pid in (1, 2, 3):
            db.add(
                Printer(
                    id=pid,
                    name=f"3D printer 0{pid}",
                    serial_number=f"P2S000{pid}",
                    ip_address=f"10.0.0.{pid}",
                    access_code="x",
                    model="P2S",
                    is_active=True,
                )
            )
        await db.commit()

    try:
        yield SimpleNamespace(session_maker=session_maker)
    finally:
        await engine.dispose()


async def _add(ctx, *, position, printer_id=None, target_model=None, print_time=None, manual_start=False, **fields):
    async with ctx.session_maker() as db:
        lib = LibraryFile(
            filename="job.gcode.3mf",
            file_path="/library/job.gcode.3mf",
            file_size=10,
            file_type="gcode.3mf",
            file_metadata={"sliced_for_model": "P2S"},
        )
        db.add(lib)
        await db.flush()
        item = PrintQueueItem(
            status="pending",
            position=position,
            printer_id=printer_id,
            target_model=target_model,
            library_file_id=lib.id,
            print_time_seconds=print_time,
            manual_start=manual_start,
            **fields,
        )
        db.add(item)
        await db.commit()
        return item.id


async def _pinned(ctx, position, printer_id=1, **kw):
    return await _add(ctx, position=position, printer_id=printer_id, **kw)


async def _any(ctx, position, **kw):
    return await _add(ctx, position=position, target_model="P2S", **kw)


async def _set(ctx, key, value):
    async with ctx.session_maker() as db:
        db.add(Settings(key=key, value=value))
        await db.commit()


async def _item(ctx, item_id):
    async with ctx.session_maker() as db:
        return (await db.execute(select(PrintQueueItem).where(PrintQueueItem.id == item_id))).scalar_one()


async def _run(
    ctx, *, idle_printers, status=None, requirements=None, plate_held=False, creator_scope=None, short_items=()
):
    """One check_queue pass; returns {item_id: printer_id} for what went out."""
    scheduler = PrintScheduler()
    launched = MagicMock()
    patches = [
        patch("backend.app.services.print_scheduler.async_session", ctx.session_maker),
        patch("backend.app.core.database.async_session", ctx.session_maker),
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch("backend.app.services.print_scheduler.printer_manager.get_status", MagicMock(return_value=status)),
        patch(
            "backend.app.services.print_scheduler.printer_manager.is_awaiting_plate_clear",
            MagicMock(return_value=plate_held),
        ),
        patch(
            "backend.app.services.print_scheduler.ha_sensor_manager.blocked_printers",
            AsyncMock(return_value={}),
        ),
        patch(
            "backend.app.services.notification_service.notification_service.on_queue_job_waiting",
            AsyncMock(),
        ),
        patch(
            "backend.app.services.notification_service.notification_service.on_queue_job_assigned",
            AsyncMock(),
        ),
        patch.object(
            scheduler,
            "_is_printer_idle",
            MagicMock(side_effect=lambda pid, clear: pid in idle_printers and not (clear and plate_held)),
        ),
        patch.object(scheduler, "_check_auto_drying", AsyncMock()),
        patch.object(
            scheduler, "_block_on_filament_deficit", AsyncMock(side_effect=lambda _db, item: item.id in short_items)
        ),
        patch.object(scheduler, "_launch_uploads", launched),
    ]
    if requirements is None:
        patches.append(patch.object(scheduler, "_ensure_ams_mapping", AsyncMock(return_value=None)))
    else:

        async def read_requirements(_db, item):
            return [dict(req) for req in requirements.get(item.id, [])]

        patches.append(patch.object(scheduler, "_get_filament_requirements", read_requirements))
    if creator_scope is not None:
        patches.append(
            patch(
                "backend.app.services.queue_loaded_filament.creator_printer_ids", AsyncMock(return_value=creator_scope)
            )
        )
    with ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        await scheduler.check_queue()

    if not launched.called:
        return {}
    dispatched = {}
    for item_id in launched.call_args[0][0]:
        dispatched[item_id] = (await _item(ctx, item_id)).printer_id
    return dispatched


class TestPositionDecidesWhoGetsThePrinter:
    @pytest.mark.asyncio
    async def test_the_reporters_queue(self, ctx):
        """Pinned job dragged to the top, two "Any P2S" jobs below it, only
        printer 1 free: the pinned job starts."""
        shuttle_a = await _any(ctx, 2)
        shuttle_b = await _any(ctx, 3)
        coral = await _pinned(ctx, 1)

        assert await _run(ctx, idle_printers={1}) == {coral: 1}
        assert (await _item(ctx, shuttle_a)).status == "pending"
        assert (await _item(ctx, shuttle_b)).status == "pending"

    @pytest.mark.asyncio
    async def test_an_any_job_above_a_pinned_one_goes_first(self, ctx):
        """The other direction: position still decides, so a model-based job
        the user put higher takes the printer."""
        pinned = await _pinned(ctx, 2)
        any_job = await _any(ctx, 1)

        assert await _run(ctx, idle_printers={1}) == {any_job: 1}
        assert (await _item(ctx, pinned)).status == "pending"

    @pytest.mark.asyncio
    async def test_a_pinned_job_that_cannot_start_does_not_hold_up_other_printers(self, ctx):
        """The top job is pinned to a busy printer; the "Any" job below it
        still takes the free one."""
        await _pinned(ctx, 1, printer_id=2)
        any_job = await _any(ctx, 2)

        assert await _run(ctx, idle_printers={1}) == {any_job: 1}

    @pytest.mark.asyncio
    async def test_several_free_printers_each_get_the_next_job(self, ctx):
        coral = await _pinned(ctx, 1)
        shuttle_a = await _any(ctx, 2)
        shuttle_b = await _any(ctx, 3)

        dispatched = await _run(ctx, idle_printers={1, 2, 3})

        assert dispatched[coral] == 1
        assert {dispatched[shuttle_a], dispatched[shuttle_b]} == {2, 3}

    @pytest.mark.asyncio
    async def test_a_staged_job_at_the_top_does_not_block_the_printer(self, ctx):
        """A manual-start job waits for the user, so the next job takes the
        printer rather than the queue stalling behind it."""
        await _pinned(ctx, 1, manual_start=True)
        any_job = await _any(ctx, 2)

        assert await _run(ctx, idle_printers={1}) == {any_job: 1}


class TestShortestJobFirstAcrossLanes:
    @pytest.mark.asyncio
    async def test_a_shorter_any_job_beats_a_longer_pinned_one(self, ctx):
        await _set(ctx, "queue_shortest_first", "true")
        pinned = await _pinned(ctx, 1, print_time=7200)
        short_any = await _any(ctx, 2, print_time=600)

        assert await _run(ctx, idle_printers={1}) == {short_any: 1}
        assert (await _item(ctx, pinned)).status == "pending"

    @pytest.mark.asyncio
    async def test_the_pinned_job_it_jumped_is_marked_and_goes_next(self, ctx):
        """The starvation guard has to look across lanes, or a stream of short
        "Any" jobs holds the pinned one back forever."""
        await _set(ctx, "queue_shortest_first", "true")
        pinned = await _pinned(ctx, 1, print_time=7200)
        await _any(ctx, 2, print_time=600)

        await _run(ctx, idle_printers={1})
        assert (await _item(ctx, pinned)).been_jumped is True

        await _any(ctx, 3, print_time=300)
        async with ctx.session_maker() as db:
            for row in (await db.execute(select(PrintQueueItem).where(PrintQueueItem.status != "pending"))).scalars():
                row.status = "completed"
            await db.commit()

        assert await _run(ctx, idle_printers={1}) == {pinned: 1}

    @pytest.mark.asyncio
    async def test_a_jumped_any_job_is_marked_when_a_pinned_job_goes_first(self, ctx):
        await _set(ctx, "queue_shortest_first", "true")
        long_any = await _any(ctx, 1, print_time=7200)
        short_pinned = await _pinned(ctx, 2, print_time=600)

        assert await _run(ctx, idle_printers={1}) == {short_pinned: 1}
        assert (await _item(ctx, long_any)).been_jumped is True

    @pytest.mark.asyncio
    async def test_an_any_job_for_another_model_is_not_marked(self, ctx):
        await _set(ctx, "queue_shortest_first", "true")
        other_model = await _add(ctx, position=1, target_model="X1C", print_time=7200)
        await _pinned(ctx, 2, print_time=600)

        await _run(ctx, idle_printers={1})
        assert (await _item(ctx, other_model)).been_jumped is False


@pytest.fixture
def loaded_status():
    return SimpleNamespace(
        state="IDLE",
        raw_data={"ams": [{"id": "0", "tray": [{"id": "0", "tray_type": "PLA", "tray_color": "FF0000FF"}]}]},
    )


def _filament_pair(first, second, *, wanted_extra=None):
    return {
        first: [{"slot_id": 1, "type": "PLA", "color": "#008000"}],
        second: [{"slot_id": 1, "type": "PLA", "color": "#FF0000", **(wanted_extra or {})}],
    }


@pytest.mark.parametrize("enabled", [False, True])
async def test_loaded_filament_first_is_opt_in(ctx, loaded_status, enabled):
    if enabled:
        await _set(ctx, "queue_loaded_filament_first", "true")
    first = await _pinned(ctx, 1)
    second = await _pinned(ctx, 2)

    dispatched = await _run(ctx, idle_printers={1}, status=loaded_status, requirements=_filament_pair(first, second))

    assert dispatched == {(second if enabled else first): 1}
    assert (await _item(ctx, first)).position == 1
    assert (await _item(ctx, second)).position == 2


async def test_loaded_filament_cannot_keep_jumping_a_job_past_the_configured_wait(ctx, loaded_status):
    await _set(ctx, "queue_loaded_filament_first", "true")
    await _set(ctx, "queue_max_wait_hours", "2")
    old = await _pinned(ctx, 1, created_at=datetime.now(timezone.utc) - timedelta(hours=3))
    loaded = await _pinned(ctx, 2)

    assert await _run(ctx, idle_printers={1}, status=loaded_status, requirements=_filament_pair(old, loaded)) == {
        old: 1
    }


@pytest.mark.parametrize(
    "barrier", ["batch", "staged", "explicit", "previous_success", "scheduled", "model", "anyway", "legacy"]
)
async def test_loaded_filament_preserves_queue_barriers(ctx, loaded_status, barrier):
    await _set(ctx, "queue_loaded_filament_first", "true")
    earlier = await _pinned(ctx, 1)
    if barrier == "batch":
        async with ctx.session_maker() as db:
            batch = PrintBatch(name="Two ordered plates")
            db.add(batch)
            await db.flush()
            batch_id = batch.id
            await db.commit()
        await _pinned(ctx, 2, batch_id=batch_id)
    elif barrier == "staged":
        await _pinned(ctx, 2, manual_start=True)
    elif barrier == "explicit":
        await _pinned(ctx, 2, manual_start_approved=True)
    elif barrier == "previous_success":
        await _pinned(ctx, 2, require_previous_success=True)
    elif barrier == "scheduled":
        await _pinned(ctx, 2, scheduled_time=datetime.now(timezone.utc) - timedelta(minutes=5))
    elif barrier == "model":
        await _any(ctx, 2)
    elif barrier == "legacy":
        row_id = await _pinned(ctx, 2)
        async with ctx.session_maker() as db:
            row = await db.get(PrintQueueItem, row_id)
            row.manual_start_approved = None
            await db.commit()
    else:
        await _pinned(ctx, 2, skip_filament_check=True)
    loaded = await _pinned(ctx, 3)

    dispatched = await _run(ctx, idle_printers={1}, status=loaded_status, requirements=_filament_pair(earlier, loaded))

    assert dispatched == {earlier: 1}


@pytest.mark.parametrize("gate", ["plate", "nozzle", "unknown_telemetry"])
async def test_loaded_priority_uses_confirmed_usable_filament_and_respects_plate_hold(ctx, loaded_status, gate):
    await _set(ctx, "queue_loaded_filament_first", "true")
    first = await _pinned(ctx, 1)
    loaded = await _pinned(ctx, 2)
    extra = {"nozzle_id": 1} if gate == "nozzle" else None
    if gate == "plate":
        await _set(ctx, "require_plate_clear", "true")
    if gate == "unknown_telemetry":
        loaded_status.raw_data["ams"][0]["tray"][0]["tray_color"] = "00000000"
    dispatched = await _run(
        ctx,
        idle_printers={1},
        status=loaded_status,
        requirements=_filament_pair(first, loaded, wanted_extra=extra),
        plate_held=gate == "plate",
    )

    assert dispatched == ({} if gate == "plate" else {first: 1})


async def test_loaded_priority_does_not_promote_item_outside_creator_scope(ctx, loaded_status):
    await _set(ctx, "queue_loaded_filament_first", "true")
    first = await _pinned(ctx, 1)
    loaded = await _pinned(ctx, 2)

    dispatched = await _run(
        ctx, idle_printers={1}, status=loaded_status, requirements=_filament_pair(first, loaded), creator_scope=set()
    )

    assert dispatched == {first: 1}


async def test_loaded_priority_keeps_the_filament_deficit_gate(ctx, loaded_status):
    await _set(ctx, "queue_loaded_filament_first", "true")
    first = await _pinned(ctx, 1)
    loaded = await _pinned(ctx, 2)

    dispatched = await _run(
        ctx, idle_printers={1}, status=loaded_status, requirements=_filament_pair(first, loaded), short_items=(loaded,)
    )

    assert dispatched == {first: 1}


async def test_loaded_priority_checks_the_selected_tray(ctx, loaded_status):
    await _set(ctx, "queue_loaded_filament_first", "true")
    first = await _pinned(ctx, 1)
    wrong_mapping = await _pinned(ctx, 2, ams_mapping="[1]")
    loaded_status.raw_data["ams"][0]["tray"].append({"id": "1", "tray_type": "PLA", "tray_color": "0000FFFF"})

    dispatched = await _run(
        ctx, idle_printers={1}, status=loaded_status, requirements=_filament_pair(first, wrong_mapping)
    )

    assert dispatched == {first: 1}
