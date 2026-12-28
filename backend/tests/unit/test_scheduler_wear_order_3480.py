"""An "Any model" job goes to the eligible printer with the fewest print hours (#3480).

The matcher used to take the first eligible printer in database order, so on a
farm the lowest id got most of the work. It now ranks the printers of the model
by the maintenance hour counter (runtime plus the baseline offset), fewest
first, and the smart-plug wake step powers on the least worn one the same way.
Everything that decides whether a printer is eligible is unchanged.
"""

from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import backend.app.models  # noqa: F401 - populate Base.metadata
from backend.app.core.database import Base
from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.services.bambu_state import NozzleInfo, PrinterState
from backend.app.services.print_scheduler import PrintScheduler, _ModelCandidate
from backend.app.services.queue_model_candidates import known_nozzle_mismatch
from backend.tests._fixtures.sqlite_schema import create_schema

HOUR = 3600


async def _db(printers: dict[int, tuple[int, float]]):
    """X1Cs by id: (runtime_seconds, print_hours_offset)."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(create_schema)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    async with session_maker() as db:
        db.add_all(
            [
                Printer(
                    id=pid,
                    name=f"X1C-{pid}",
                    serial_number=f"X1C000{pid}",
                    ip_address=f"192.0.2.{pid}",
                    access_code="x",
                    model="X1C",
                    is_active=True,
                    runtime_seconds=runtime,
                    print_hours_offset=offset,
                )
                for pid, (runtime, offset) in printers.items()
            ]
        )
        await db.commit()
    return engine, SimpleNamespace(session_maker=session_maker)


@pytest.fixture
async def farm():
    """Printer 1 is the most worn, printer 3 the least; 2 sits between them."""
    engine, ctx = await _db({1: (900 * HOUR, 0.0), 2: (100 * HOUR, 0.0), 3: (20 * HOUR, 0.0)})
    try:
        yield ctx
    finally:
        await engine.dispose()


async def _find(ctx, scheduler, *, exclude=frozenset(), short=None, **kwargs):
    async def is_short(pid):
        return pid in short

    with (
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch.object(scheduler, "_is_printer_idle", MagicMock(return_value=True)),
    ):
        async with ctx.session_maker() as db:
            return await scheduler._find_idle_printer_for_model(
                db, "X1C", set(exclude), is_short=is_short if short is not None else None, **kwargs
            )


@pytest.mark.parametrize(
    "model,mounted,rack,mismatch",
    [
        ("X1C", ("0.4", ""), (), True),
        ("X1C", ("999", ""), (), False),
        ("H2D", ("0.4", ""), (), False),
        ("H2D", ("0.4", "0.8"), (), True),
        ("H2C", ("0.4", "0.8"), (), False),
        ("H2C", ("0.4", "0.8"), ("0.6",), False),
        ("H2C", ("0.4", "0.8"), ("0.2",), True),
        ("H3C", ("0.4",), (), False),
        ("H3C", ("0.4",), ("0.6",), False),
    ],
)
def test_nozzle_match_requires_complete_valid_evidence(model, mounted, rack, mismatch):
    status = PrinterState(
        nozzles=[NozzleInfo(nozzle_diameter=value) for value in mounted],
        nozzle_rack=[{"id": 16 + index, "diameter": value} for index, value in enumerate(rack)],
    )
    assert known_nozzle_mismatch(0.6, status, model) is mismatch


class TestMatcher:
    @pytest.mark.asyncio
    async def test_nozzle_compatibility_takes_precedence_over_wear_order(self, farm):
        sizes = {3: "0.4", 2: "0.6", 1: "0.2"}
        with patch(
            "backend.app.services.print_scheduler.printer_manager.get_status",
            side_effect=lambda pid: SimpleNamespace(nozzles=[SimpleNamespace(nozzle_diameter=sizes[pid])]),
        ):
            assert await _find(farm, PrintScheduler(), nozzle_diameter=0.6000001) == (2, None)
            assert await _find(farm, PrintScheduler(), nozzle_diameter=0.6, exclude={2}) == (None, "Busy: X1C-2")
            printer_id, reason = await _find(farm, PrintScheduler(), nozzle_diameter=0.8)
            assert printer_id is None
            assert "0.8 mm nozzle" in reason
            assert "X1C-3" in reason

    @pytest.mark.asyncio
    async def test_takes_the_printer_with_the_fewest_hours(self, farm):
        assert await _find(farm, PrintScheduler()) == (3, None)

    @pytest.mark.asyncio
    async def test_a_busy_least_worn_printer_passes_the_job_to_the_next(self, farm):
        assert await _find(farm, PrintScheduler(), exclude={3}) == (2, None)

    @pytest.mark.asyncio
    async def test_counts_the_baseline_offset_like_maintenance(self):
        """A second-hand machine entered with its real hours is not "new"."""
        engine, ctx = await _db({1: (10 * HOUR, 0.0), 2: (0, 500.0)})
        try:
            assert await _find(ctx, PrintScheduler()) == (1, None)
        finally:
            await engine.dispose()

    @pytest.mark.asyncio
    async def test_printers_still_at_zero_go_by_id(self):
        engine, ctx = await _db({3: (0, 0.0), 1: (0, 0.0), 2: (0, 0.0)})
        try:
            assert await _find(ctx, PrintScheduler()) == (1, None)
        finally:
            await engine.dispose()

    @pytest.mark.asyncio
    async def test_a_short_printer_is_passed_over_for_the_next_least_worn(self, farm):
        assert await _find(farm, PrintScheduler(), short={3}) == (2, None)

    @pytest.mark.asyncio
    async def test_every_printer_short_holds_the_job_on_the_least_worn(self, farm):
        assert await _find(farm, PrintScheduler(), short={1, 2, 3}) == (3, None)

    @pytest.mark.asyncio
    async def test_more_preferred_colours_still_beat_fewer_hours(self, farm):
        scheduler = PrintScheduler()
        matches = {1: 2, 2: 1, 3: 1}
        with patch.object(scheduler, "_count_override_color_matches", side_effect=lambda pid, _o: matches[pid]):
            result = await _find(farm, scheduler, filament_overrides=[{"type": "PLA", "color": "#000000"}])
        assert result == (1, None)

    @pytest.mark.asyncio
    async def test_equal_preferred_colours_go_to_the_fewest_hours(self, farm):
        scheduler = PrintScheduler()
        matches = {1: 1, 2: 2, 3: 2}
        with patch.object(scheduler, "_count_override_color_matches", side_effect=lambda pid, _o: matches[pid]):
            result = await _find(farm, scheduler, filament_overrides=[{"type": "PLA", "color": "#000000"}])
        assert result == (3, None)


class TestQueuePass:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("required, expected", [(None, [2, 3]), (0.6, [1, 2])])
    async def test_jobs_spread_over_the_least_worn_printers(self, farm, required, expected):
        """Two "any X1C" jobs, three idle X1Cs: the two least worn take them."""
        ids = []
        async with farm.session_maker() as db:
            for pos in (1, 2):
                lib = LibraryFile(
                    filename=f"job{pos}.gcode.3mf",
                    file_path=f"/library/job{pos}.gcode.3mf",
                    file_size=10,
                    file_type="gcode.3mf",
                    file_metadata={"sliced_for_model": "X1C", "nozzle_diameter": required},
                )
                db.add(lib)
                await db.flush()
                item = PrintQueueItem(status="pending", position=pos, target_model="X1C", library_file_id=lib.id)
                db.add(item)
                await db.flush()
                ids.append(item.id)
            await db.commit()

        scheduler = PrintScheduler()
        patches = [
            patch("backend.app.services.print_scheduler.async_session", farm.session_maker),
            patch("backend.app.core.database.async_session", farm.session_maker),
            patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
            patch(
                "backend.app.services.print_scheduler.printer_manager.get_status",
                side_effect=lambda pid: PrinterState(
                    state="IDLE", nozzles=[NozzleInfo(nozzle_diameter="0.4" if pid == 3 else "0.6")]
                ),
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
            patch("backend.app.services.print_scheduler.compute_deficit_for_queue_item", AsyncMock(return_value=[])),
            patch.object(scheduler, "_filament_short_on", AsyncMock(return_value=False)),
            patch.object(scheduler, "_is_printer_idle", MagicMock(return_value=True)),
            patch.object(scheduler, "_check_auto_drying", AsyncMock()),
            patch.object(scheduler, "_ensure_ams_mapping", AsyncMock(return_value=None)),
            patch.object(scheduler, "_block_on_unmatched_filament", AsyncMock(return_value=False)),
            patch.object(scheduler, "_launch_uploads", MagicMock()),
        ]
        with ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            await scheduler.check_queue()

        async with farm.session_maker() as db:
            rows = (await db.execute(select(PrintQueueItem).where(PrintQueueItem.id.in_(ids)))).scalars().all()
        assert sorted(row.printer_id for row in rows) == expected


class TestWake:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("required, expected", [(None, 3), (0.6, 2)])
    async def test_powers_on_the_least_worn_offline_printer(self, farm, required, expected):
        scheduler = PrintScheduler()
        from backend.app.models.smart_plug import SmartPlug

        async with farm.session_maker() as db:
            for pid in (1, 2, 3):
                db.add(
                    SmartPlug(
                        printer_id=pid,
                        name=f"Power {pid}",
                        ip_address=f"192.0.2.{pid}",
                        enabled=True,
                        auto_on=True,
                        controls_printer_power=True,
                    )
                )
            await db.commit()
            candidate = _ModelCandidate(
                "X1C", "X1C", '["PLA"]', '[{"type":"PLA","color":"#000000","force_color_match":true}]'
            )
            if required is not None:
                candidate.nozzle_diameter = required
            item = SimpleNamespace(target_location=None, require_previous_success=False)
            power_on = AsyncMock(return_value=True)
            with (
                patch("backend.app.services.print_scheduler.printer_manager.is_connected", return_value=False),
                patch("backend.app.services.print_scheduler.edited_since_loaded", AsyncMock(return_value=False)),
                patch(
                    "backend.app.services.print_scheduler.printer_manager.get_status",
                    side_effect=lambda pid: SimpleNamespace(
                        nozzles=[SimpleNamespace(nozzle_diameter="0.4" if pid != 2 else "0.6")]
                    ),
                ),
                patch.object(scheduler, "_candidate_filament_checks", side_effect=AssertionError("offline telemetry")),
                patch.object(scheduler, "_power_on_and_wait", power_on),
            ):
                assert await scheduler._wake_printer_for_model(db, item, [candidate], set(), {1, 2, 3}, True)
                assert power_on.call_args.args[1] == expected
                assert not await scheduler._wake_printer_for_model(db, item, [candidate], {2}, {2}, True)
                assert power_on.await_count == 1

                power_on.return_value = False
                assert await scheduler._wake_printer_for_model(db, item, [candidate], set(), {expected}, True)
                assert not await scheduler._wake_printer_for_model(db, item, [candidate], set(), {expected}, True)
                assert power_on.await_count == 2

                if required is not None:
                    # An offline cached mismatch cannot rule out a nozzle changed while powered down.
                    power_on.return_value = True
                    assert await scheduler._wake_printer_for_model(db, item, [candidate], set(), {3}, True)
                    assert power_on.call_args.args[1] == 3

            with patch("backend.app.services.print_scheduler.printer_manager.get_status", return_value=None):
                match, reason = await _find(farm, scheduler, required_filament_types=["PLA"])
                assert match is None
                assert reason and "PLA" in reason
