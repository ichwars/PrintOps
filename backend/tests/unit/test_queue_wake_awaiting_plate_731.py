"""A printer waiting for its plate is not switched on for its queue (#3345, adapted for #731).

A job pinned to one printer powered that printer on through its Auto Power On
plug even while the printer waited for plate confirmation: it booted only to
wait again, and Auto Off or a manual off was undone on the next queue check.
The job now keeps it off and says why; the setting
"Switch on a printer waiting for plate confirmation" switches it on anyway.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import backend.app.models  # noqa: F401 - populate Base.metadata
from backend.app.core.database import Base
from backend.app.models.archive import PrintArchive
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.tests.unit.test_scheduler_snapshot_races import _scheduler

PLATE_REASON = "Waiting for plate confirmation"


@pytest.fixture
async def farm(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    base_dir = tmp_path / "farm"
    (base_dir / "archives").mkdir(parents=True)
    (base_dir / "archives" / "job.3mf").write_bytes(b"archive payload")
    async with session_maker() as db:
        printer = Printer(name="A", serial_number="A", ip_address="10.0.0.1", access_code="code", model="X1C")
        db.add(printer)
        await db.flush()
        archive = PrintArchive(
            printer_id=printer.id,
            filename="job.3mf",
            file_path="archives/job.3mf",
            file_size=15,
            print_time_seconds=120,
            status="completed",
            sliced_for_model="X1C",
        )
        db.add(archive)
        await db.flush()
        ctx = SimpleNamespace(
            session_maker=session_maker,
            base_dir=base_dir,
            printer_id=printer.id,
            archive_id=archive.id,
        )
        await db.commit()
    try:
        yield ctx
    finally:
        await engine.dispose()


async def _pinned_job(farm) -> int:
    async with farm.session_maker() as db:
        item = PrintQueueItem(
            printer_id=farm.printer_id,
            archive_id=farm.archive_id,
            status="pending",
            position=1,
        )
        db.add(item)
        await db.commit()
        return item.id


async def _run(farm, item_id: int, *, wake: bool):
    """One queue pass over an offline printer awaiting plate confirmation."""
    plug = SimpleNamespace(id=1, name="plug", auto_on=True, enabled=True, plug_type="tasmota")
    power_on = AsyncMock(return_value=True)
    values = {"require_plate_clear": True, "queue_wake_awaiting_plate_clear": wake}

    async def read_setting(_db, key, default=False):
        return values.get(key, default)

    async with _scheduler(farm, idle=True) as scheduler:
        with (
            patch(
                "backend.app.services.print_scheduler.printer_manager.is_connected",
                MagicMock(return_value=False),
            ),
            patch(
                "backend.app.services.print_scheduler.printer_manager.is_awaiting_plate_clear",
                MagicMock(return_value=True),
            ),
            patch("backend.app.services.print_scheduler.plugs_for_printer", AsyncMock(return_value=[plug])),
            patch("backend.app.services.print_scheduler.select_power_plug", MagicMock(return_value=plug)),
            patch("backend.app.services.print_scheduler.smart_plug_manager.turn_on_plug", AsyncMock(return_value=True)),
            patch.object(scheduler, "_power_on_and_wait", power_on),
            patch.object(scheduler, "_get_bool_setting", AsyncMock(side_effect=read_setting)),
        ):
            await scheduler.check_queue()

    async with farm.session_maker() as db:
        return await db.get(PrintQueueItem, item_id), power_on


async def test_a_printer_waiting_for_its_plate_is_not_switched_on(farm):
    item_id = await _pinned_job(farm)
    item, power_on = await _run(farm, item_id, wake=False)

    power_on.assert_not_awaited()
    assert item.status == "pending"
    assert item.waiting_reason == PLATE_REASON


async def test_the_setting_switches_it_on_anyway(farm):
    item_id = await _pinned_job(farm)
    item, power_on = await _run(farm, item_id, wake=True)

    power_on.assert_awaited_once()
    assert item.waiting_reason != PLATE_REASON
