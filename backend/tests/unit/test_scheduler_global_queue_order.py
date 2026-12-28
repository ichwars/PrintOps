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
from zipfile import ZipFile

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import backend.app.models  # noqa: F401 - populate Base.metadata
from backend.app.core.database import Base
from backend.app.models.group import Group
from backend.app.models.library import LibraryFile
from backend.app.models.print_batch import PrintBatch
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.models.settings import Settings
from backend.app.models.spool import Spool
from backend.app.models.spool_assignment import SpoolAssignment
from backend.app.models.user import User
from backend.app.services.bambu_state import NozzleInfo, PrinterState
from backend.app.services.print_scheduler import PrintScheduler
from backend.tests._fixtures.sqlite_schema import create_schema


@pytest.fixture
async def ctx():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(create_schema)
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


async def _add(
    ctx,
    *,
    position,
    printer_id=None,
    target_model=None,
    print_time=None,
    manual_start=False,
    sliced_for="P2S",
    nozzle_diameter=None,
    source_path="/library/job.gcode.3mf",
    **fields,
):
    async with ctx.session_maker() as db:
        lib = LibraryFile(
            filename="job.gcode.3mf",
            file_path=source_path,
            file_size=10,
            file_type="gcode.3mf",
            file_metadata={"sliced_for_model": sliced_for, "nozzle_diameter": nozzle_diameter},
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
    ctx,
    *,
    idle_printers,
    status=None,
    requirements=None,
    plate_held=False,
    creator_scope=None,
    short_items=(),
    disconnected=(),
    uncertain_quantity=(),
    simulate_quantities=True,
):
    """One check_queue pass; returns {item_id: printer_id} for what went out."""
    scheduler = PrintScheduler()
    launched = MagicMock()
    patches = [
        patch("backend.app.services.print_scheduler.async_session", ctx.session_maker),
        patch("backend.app.core.database.async_session", ctx.session_maker),
        patch(
            "backend.app.services.print_scheduler.printer_manager.is_connected",
            MagicMock(side_effect=lambda pid: pid not in disconnected),
        ),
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
        patch.object(scheduler, "_launch_uploads", launched),
    ]
    if simulate_quantities:
        patches.extend(
            [
                patch.object(
                    scheduler,
                    "_block_on_filament_deficit",
                    AsyncMock(side_effect=lambda _db, item: item.id in short_items),
                ),
                patch.object(
                    scheduler,
                    "_filament_short_on",
                    AsyncMock(
                        side_effect=lambda _db, item, _pid, *, require_known=False: (
                            item.id in short_items or (require_known and item.id in uncertain_quantity)
                        )
                    ),
                ),
            ]
        )
    if requirements is None and simulate_quantities:
        patches.append(patch.object(scheduler, "_ensure_ams_mapping", AsyncMock(return_value=None)))
    elif requirements is not None:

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


@pytest.mark.parametrize("shortest_first", ["false", "true"])
async def test_staged_batch_head_blocks_only_its_batch_even_when_another_step_is_shorter(ctx, shortest_first):
    from datetime import datetime

    from backend.app.models.print_batch import PrintBatch

    await _set(ctx, "queue_shortest_first", shortest_first)
    first = await _pinned(ctx, 1, printer_id=1, manual_start=True, print_time=7200)
    second = await _pinned(ctx, 2, printer_id=2, print_time=60)
    unrelated = await _pinned(ctx, 3, printer_id=2, print_time=120)
    async with ctx.session_maker() as db:
        batch = PrintBatch(name="Ordered", run_in_order=True)
        db.add(batch)
        await db.flush()
        for position, item_id in enumerate((first, second), start=1):
            item = await db.get(PrintQueueItem, item_id)
            item.batch_id = batch.id
            item.batch_position = position
            item.scheduled_time = datetime(2026, 1, 3, 10)
        await db.commit()

    assert await _run(ctx, idle_printers={1, 2}) == {unrelated: 2}
    assert (await _item(ctx, second)).waiting_reason == "batch_predecessor:1"

    async with ctx.session_maker() as db:
        (await db.get(PrintQueueItem, first)).status = "completed"
        await db.commit()

    assert second in await _run(ctx, idle_printers={1, 2})
    assert (await _item(ctx, second)).waiting_reason is None


@pytest.fixture
def loaded_status():
    return SimpleNamespace(
        state="IDLE",
        raw_data={"ams": [{"id": "0", "tray": [{"id": "0", "tray_type": "PLA", "tray_color": "FF0000FF"}]}]},
    )


def _filament_pair(first, second, *, wanted_extra=None):
    return {
        first: [{"slot_id": 1, "type": "PLA", "color": "#008000", "used_grams": 20}],
        second: [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "used_grams": 20, **(wanted_extra or {})}],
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


@pytest.fixture
def model_status(loaded_status):
    state = PrinterState(
        state="IDLE",
        connected=True,
        nozzles=[NozzleInfo(nozzle_diameter="0.4")],
        raw_data=loaded_status.raw_data,
        connection_generation=3,
    )
    state.material_feed_evidence.observe_ams(
        {"ams": state.raw_data["ams"], "tray_exist_bits": "1"}, state.connection_generation
    )
    return state


async def _limit_model_printers(ctx, active):
    async with ctx.session_maker() as db:
        for printer in (await db.scalars(select(Printer))).all():
            printer.is_active = printer.id in active
        await db.commit()


async def _model_owner(ctx, name, scope=None, material_types=None):
    async with ctx.session_maker() as db:
        user = User(username=name, password_hash="unused", allowed_printer_ids=scope)
        if material_types is not None:
            user.groups.append(Group(name=f"materials-{name}", filament_type_allowlist=material_types))
        db.add(user)
        await db.commit()
        return user.id


@pytest.mark.parametrize("enabled", [False, True])
async def test_loaded_filament_for_one_model_printer_is_opt_in(ctx, model_status, enabled):
    await _limit_model_printers(ctx, {1})
    if enabled:
        await _set(ctx, "queue_loaded_filament_first", "true")
    first = await _any(ctx, 1, nozzle_diameter=0.4)
    loaded = await _any(ctx, 2, nozzle_diameter=0.4)

    dispatched = await _run(ctx, idle_printers={1}, status=model_status, requirements=_filament_pair(first, loaded))

    assert dispatched == {(loaded if enabled else first): 1}
    assert (await _item(ctx, first)).position == 1
    assert (await _item(ctx, loaded)).position == 2


@pytest.mark.parametrize("quantity", ["verified", "no_spool", "unknown_grams", "warnings_disabled"])
async def test_model_preference_checks_the_selected_3mf_and_spool(ctx, model_status, tmp_path, quantity):
    await _limit_model_printers(ctx, {1})
    await _set(ctx, "queue_loaded_filament_first", "true")
    if quantity == "warnings_disabled":
        await _set(ctx, "disable_filament_warnings", "true")
    if quantity in {"verified", "unknown_grams"}:
        async with ctx.session_maker() as db:
            spool = Spool(material="PLA", label_weight=1000, weight_used=100, rgba="#FF0000")
            db.add(spool)
            await db.flush()
            db.add(SpoolAssignment(printer_id=1, ams_id=0, tray_id=0, spool_id=spool.id))
            await db.commit()

    ids = []
    for position, color in [(1, "008000"), (2, "FF0000")]:
        source = tmp_path / f"job-{position}.gcode.3mf"
        grams = "0" if position == 2 and quantity == "unknown_grams" else "20"
        with ZipFile(source, "w") as archive:
            archive.writestr(
                "Metadata/slice_info.config",
                f'<config><filament id="1" type="PLA" color="#{color}" used_g="{grams}"/></config>',
            )
        ids.append(await _any(ctx, position, nozzle_diameter=0.4, source_path=str(source)))

    started = await _run(ctx, idle_printers={1}, status=model_status, simulate_quantities=False)

    expected = ids[1] if quantity == "verified" else ids[0]
    assert started == {expected: 1}


async def test_model_preference_counts_only_printers_in_creator_scope(ctx, model_status):
    await _set(ctx, "auth_enabled", "true")
    await _set(ctx, "queue_loaded_filament_first", "true")
    owner = await _model_owner(ctx, "scoped", [2])
    first = await _any(ctx, 1, nozzle_diameter=0.4, created_by_id=owner)
    loaded = await _any(ctx, 2, nozzle_diameter=0.4, created_by_id=owner)

    assert await _run(ctx, idle_printers={1, 2}, status=model_status, requirements=_filament_pair(first, loaded)) == {
        loaded: 2
    }


@pytest.mark.parametrize("idle", [{1}, {1, 2}])
async def test_model_preference_keeps_normal_order_for_multiple_printers(ctx, model_status, idle):
    await _limit_model_printers(ctx, {1, 2})
    await _set(ctx, "queue_loaded_filament_first", "true")
    first = await _any(ctx, 1, nozzle_diameter=0.4)
    loaded = await _any(ctx, 2, nozzle_diameter=0.4)

    dispatched = await _run(ctx, idle_printers=idle, status=model_status, requirements=_filament_pair(first, loaded))

    assert dispatched == ({first: 1, loaded: 2} if len(idle) == 2 else {first: 1})


@pytest.mark.parametrize(
    "barrier",
    ["age", "approval", "predecessor", "scheduled", "model", "owner", "material_policy", "shortest_first", "mapping"],
)
async def test_model_preference_cannot_cross_queue_boundaries(ctx, model_status, barrier):
    await _limit_model_printers(ctx, {1})
    await _set(ctx, "queue_loaded_filament_first", "true")
    first_fields, loaded_fields = {"nozzle_diameter": 0.4}, {"nozzle_diameter": 0.4}
    if barrier == "age":
        await _set(ctx, "queue_max_wait_hours", "2")
        first_fields["created_at"] = datetime.now(timezone.utc) - timedelta(hours=3)
    elif barrier == "owner":
        first_fields["created_by_id"] = await _model_owner(ctx, "first")
        loaded_fields["created_by_id"] = await _model_owner(ctx, "loaded")
    elif barrier == "material_policy":
        owner = await _model_owner(ctx, "restricted", material_types=[])
        first_fields["created_by_id"] = loaded_fields["created_by_id"] = owner
    elif barrier == "shortest_first":
        await _set(ctx, "queue_shortest_first", "true")
        first_fields["print_time"], loaded_fields["print_time"] = 60, 120
    elif barrier == "mapping":
        loaded_fields["ams_mapping"] = "[0]"
    first = await _any(ctx, 1, **first_fields)
    if barrier == "model":
        await _add(ctx, position=2, target_model="P3C", sliced_for="P3C", nozzle_diameter=0.4)
    elif barrier == "approval":
        await _any(ctx, 2, manual_start=True, nozzle_diameter=0.4)
    elif barrier == "predecessor":
        await _any(ctx, 2, require_previous_success=True, nozzle_diameter=0.4)
    elif barrier == "scheduled":
        await _any(ctx, 2, scheduled_time=datetime.now(timezone.utc) + timedelta(days=1), nozzle_diameter=0.4)
    loaded = await _any(ctx, 3, **loaded_fields)

    assert await _run(ctx, idle_printers={1}, status=model_status, requirements=_filament_pair(first, loaded)) == {
        first: 1
    }


@pytest.mark.parametrize(
    "gate",
    [
        "disconnected",
        "plate",
        "nozzle",
        "unknown_nozzle",
        "incompatible_file",
        "unknown_requirements",
        "stale",
        "stale_color",
        "quantity",
        "unknown_quantity",
    ],
)
async def test_model_preference_requires_a_supported_live_candidate(ctx, model_status, gate):
    await _limit_model_printers(ctx, {1})
    await _set(ctx, "queue_loaded_filament_first", "true")
    if gate == "plate":
        await _set(ctx, "require_plate_clear", "true")
    if gate == "stale":
        model_status.connection_generation += 1
    if gate == "stale_color":
        model_status.material_feed_evidence.observe_ams(
            {"ams": [{"id": "0", "tray": [{"id": "0", "tray_type": "PLA"}]}], "tray_exist_bits": "1"},
            model_status.connection_generation,
        )
    first = await _any(ctx, 1, nozzle_diameter=0.4)
    diameter = {"nozzle": 0.6, "unknown_nozzle": None}.get(gate, 0.4)
    loaded = await _any(ctx, 2, nozzle_diameter=diameter, sliced_for="P3C" if gate == "incompatible_file" else "P2S")
    requirements = _filament_pair(first, loaded)
    if gate == "unknown_requirements":
        requirements[first] = []

    result = await _run(
        ctx,
        idle_printers={1},
        status=model_status,
        requirements=requirements,
        plate_held=gate == "plate",
        disconnected=(1,) if gate == "disconnected" else (),
        short_items=(loaded,) if gate == "quantity" else (),
        uncertain_quantity=(loaded,) if gate == "unknown_quantity" else (),
    )

    assert result == ({} if gate in {"disconnected", "plate"} else {first: 1})
