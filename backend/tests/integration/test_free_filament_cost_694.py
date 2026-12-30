"""A price of 0 is free filament; only a missing price falls back (#694)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select

from backend.app.models.print_log import PrintLogEntry
from backend.app.models.settings import Settings
from backend.app.models.spool import Spool
from backend.app.models.spool_assignment import SpoolAssignment
from backend.app.models.spool_usage_history import SpoolUsageHistory
from backend.app.services.usage_tracker import PrintSession, _active_sessions, on_print_complete

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

START = datetime(2026, 12, 15, 10, 0, 0)


async def _complete(db, printer_factory, archive_factory, *, prices, grams):
    """Finish a print that took 10 g off one spool per entry of ``prices``."""
    db.add(Settings(key="default_filament_cost", value="25"))
    printer = await printer_factory()
    archive = await archive_factory(
        printer.id, status="completed", cost=0.75, filament_used_grams=grams, with_run=False
    )
    for tray, price in enumerate(prices):
        spool = Spool(material="PLA", label_weight=1000, core_weight=250, weight_used=0, cost_per_kg=price)
        db.add(spool)
        await db.flush()
        db.add(SpoolAssignment(spool_id=spool.id, printer_id=printer.id, ams_id=0, tray_id=tray))
    await db.commit()
    _active_sessions[printer.id] = PrintSession(
        printer_id=printer.id,
        print_name="free",
        started_at=datetime.now(timezone.utc),
        tray_remain_start={(0, tray): 80 for tray in range(len(prices))},
        tray_now_at_start=0,
    )
    printer_manager = MagicMock()
    printer_manager.get_status.return_value = SimpleNamespace(
        raw_data={"ams": [{"id": 0, "tray": [{"id": tray, "remain": 79} for tray in range(len(prices))]}]},
        progress=100,
        layer_num=50,
        tray_now=0,
    )
    results = await on_print_complete(
        printer.id,
        {"status": "completed"},
        printer_manager,
        db,
        archive_id=archive.id,
        ams_mapping=list(range(len(prices))),
    )
    await db.refresh(archive)
    return results, archive


async def test_a_free_spool_prices_the_print_at_zero(db_session, printer_factory, archive_factory):
    results, archive = await _complete(db_session, printer_factory, archive_factory, prices=[0.0], grams=10.0)

    assert [r["cost"] for r in results] == [0.0]
    assert archive.cost == 0.0


async def test_partly_free_print_adds_paid_and_untracked_grams(db_session, printer_factory, archive_factory):
    results, archive = await _complete(db_session, printer_factory, archive_factory, prices=[0.0, 20.0], grams=30.0)

    assert sorted(r["cost"] for r in results) == [0.0, 0.2]
    # 0.20 paid + 10 untracked grams at 25/kg
    assert archive.cost == 0.45


async def test_an_unknown_price_keeps_the_estimate(db_session, printer_factory, archive_factory):
    results, archive = await _complete(db_session, printer_factory, archive_factory, prices=[-1.0], grams=10.0)

    assert [r["cost"] for r in results] == [None]
    assert archive.cost == 0.75


@pytest.mark.parametrize(
    ("tracked", "row_cost", "second_cost", "expected"),
    [
        (40.0, None, 1.0, [0.0, 0.0]),
        (40.0, None, 5.0, [0.0, 5.0]),  # edited by hand
        (10.0, None, 1.0, [1.0, 1.0]),  # 30 g no spool recorded
        (40.0, 0.0, 5.0, [1.0, 5.0]),  # nothing newly free
    ],
)
async def test_recalculate_zeroes_only_runs_that_logged_the_estimate_of_a_free_print(
    async_client, db_session, printer_factory, archive_factory, tracked, row_cost, second_cost, expected
):
    """Recorded before the fix: no row cost, so each run logged the estimate."""
    db_session.add(Settings(key="default_filament_cost", value="25"))
    spool = Spool(material="PLA", label_weight=1000, core_weight=250, weight_used=0, cost_per_kg=0.0)
    db_session.add(spool)
    printer = await printer_factory()
    archive = await archive_factory(
        printer.id,
        status="completed",
        cost=1.0,
        filament_used_grams=40.0,
        started_at=START,
        completed_at=START + timedelta(hours=1),
    )
    # A run logs the grams its spools recorded, not the slicer's total.
    first_run = await db_session.scalar(select(PrintLogEntry).where(PrintLogEntry.archive_id == archive.id))
    first_run.filament_used_grams = tracked
    later = START + timedelta(days=1)
    db_session.add(
        PrintLogEntry(
            archive_id=archive.id,
            printer_id=printer.id,
            status="completed",
            started_at=later,
            completed_at=later + timedelta(hours=1),
            filament_used_grams=tracked,
            cost=second_cost,
        )
    )
    for moment in (START, later):
        db_session.add(
            SpoolUsageHistory(
                spool_id=spool.id,
                printer_id=printer.id,
                archive_id=archive.id,
                weight_used=tracked,
                percent_used=4,
                status="completed",
                cost=row_cost,
                created_at=moment + timedelta(hours=1, seconds=5),
            )
        )
    await db_session.commit()

    response = await async_client.post("/api/v1/archives/recalculate-costs")

    assert response.status_code == 200, response.text
    await db_session.refresh(archive)
    assert archive.cost == round((40.0 - tracked) / 1000 * 25, 2)
    runs = select(PrintLogEntry.cost).where(PrintLogEntry.archive_id == archive.id).order_by(PrintLogEntry.id)
    assert list(await db_session.scalars(runs)) == expected


@pytest.mark.parametrize(
    ("runs", "expected"),
    [
        ([("failed", 10.0)], 0.0),
        ([("failed", 10.0), ("completed", 40.0)], 0.0),
        ([("failed", 10.0), ("completed", 10.0)], 0.75),
        ([("completed", 10.0)], 0.75),
    ],
)
async def test_recalculate_charges_only_grams_a_completed_free_print_left_untracked(
    async_client, db_session, printer_factory, archive_factory, runs, expected
):
    db_session.add(Settings(key="default_filament_cost", value="25"))
    spool = Spool(material="PLA", label_weight=1000, core_weight=250, weight_used=0, cost_per_kg=0.0)
    db_session.add(spool)
    printer = await printer_factory()
    archive = await archive_factory(printer.id, cost=0.75, filament_used_grams=40.0, with_run=False)
    for day, (status, grams) in enumerate(runs):
        started = START + timedelta(days=day)
        ended = started + timedelta(hours=1)
        common = {"printer_id": printer.id, "archive_id": archive.id, "status": status}
        db_session.add(
            PrintLogEntry(**common, started_at=started, completed_at=ended, filament_used_grams=grams, cost=0.0)
        )
        db_session.add(
            SpoolUsageHistory(
                **common, spool_id=spool.id, weight_used=grams, percent_used=1, cost=0.0, created_at=ended
            )
        )
    await db_session.commit()

    for _ in range(2):
        response = await async_client.post("/api/v1/archives/recalculate-costs")
        assert response.status_code == 200, response.text
        await db_session.refresh(archive)
        assert archive.cost == expected
