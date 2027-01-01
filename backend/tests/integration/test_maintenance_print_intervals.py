"""Printed-run intervals use committed, uniquely observed runs from installation forward."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from backend.app.models.print_log import INCLUDE_OPEN_RUNS, RUN_OPEN, PrintLogEntry
from backend.app.services.maintenance_print_counter import get_confirmed_prints
from backend.app.services.print_log import write_log_entry

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
START = datetime(2026, 11, 12, 12)


async def finish_run(db, archive, *, when=START, status="completed", confirmed=True, **details):
    fields = {"archive_id": archive.id, "printer_id": archive.printer_id, "started_at": when}
    opened = await write_log_entry(db, status=RUN_OPEN, **fields)
    entry = await write_log_entry(
        db,
        run_id=opened.id if confirmed else None,
        status=status,
        completed_at=when + timedelta(minutes=5),
        **fields,
        **details,
    )
    await db.commit()
    return entry


async def maintenance_type_and_item(client, printer_id, interval_type="prints"):
    created = await client.post(
        "/api/v1/maintenance/types",
        json={"name": "Wipe the surface", "default_interval_hours": 2, "interval_type": interval_type},
    )
    assert created.status_code == 200
    type_id = created.json()["id"]
    assigned = await client.post(f"/api/v1/maintenance/printers/{printer_id}/assign/{type_id}")
    assert assigned.status_code == 200
    return type_id, assigned.json()["id"]


async def overview(client, printer_id, item_id):
    response = await client.get(f"/api/v1/maintenance/printers/{printer_id}")
    assert response.status_code == 200
    return next(item for item in response.json()["maintenance_items"] if item["id"] == item_id)


async def test_print_intervals_count_unique_confirmed_runs_and_reset(
    async_client, db_session, printer_factory, archive_factory
):
    printer = await printer_factory(runtime_seconds=7200)
    archive = await archive_factory(printer.id, started_at=START - timedelta(days=1))
    alternate = await archive_factory(printer.id, with_run=False)
    other = await printer_factory()
    other_archive = await archive_factory(other.id, with_run=False)
    await finish_run(db_session, archive, when=START - timedelta(hours=2))
    _, item_id = await maintenance_type_and_item(async_client, printer.id)
    item = await overview(async_client, printer.id, item_id)
    assert (item["prints_since_maintenance"], item["prints_until_due"]) == (0, 2)
    assert item["current_hours"] == 2

    # Receiving a delayed replay must not turn a legacy completed row into a count.
    historic = await db_session.scalar(
        select(PrintLogEntry).where(
            PrintLogEntry.archive_id == archive.id, PrintLogEntry.started_at == archive.started_at
        )
    )
    assert historic is not None
    await write_log_entry(
        db_session,
        run_id=historic.id,
        archive_id=archive.id,
        printer_id=printer.id,
        status="completed",
        started_at=historic.started_at,
        completed_at=START,
    )
    await db_session.commit()
    assert (await overview(async_client, printer.id, item_id))["prints_since_maintenance"] == 0

    await finish_run(db_session, archive)
    await finish_run(db_session, archive)  # same active run and completion replay
    await finish_run(db_session, alternate)  # same printer/start through a second archive
    await finish_run(db_session, other_archive)  # same time on a separate printer
    await finish_run(db_session, archive, when=START + timedelta(minutes=10), status="failed")
    await finish_run(db_session, archive, when=START + timedelta(minutes=20), duration_unmeasured=True)
    await finish_run(db_session, archive, when=START + timedelta(minutes=30), confirmed=False)
    item = await overview(async_client, printer.id, item_id)
    assert (item["prints_since_maintenance"], item["prints_until_due"]) == (1, 1)
    assert not item["is_due"]

    await finish_run(db_session, archive, when=START + timedelta(hours=1))
    item = await overview(async_client, printer.id, item_id)
    assert (item["prints_since_maintenance"], item["prints_until_due"], item["is_due"]) == (2, 0, True)

    cleared = await async_client.delete("/api/v1/print-log/")
    assert cleared.status_code == 200
    await finish_run(db_session, alternate)
    item = await overview(async_client, printer.id, item_id)
    assert (item["prints_since_maintenance"], item["prints_until_due"], item["is_due"]) == (2, 0, True)

    reset = await async_client.post(f"/api/v1/maintenance/items/{item_id}/perform", json={"notes": "Done"})
    assert reset.status_code == 200
    assert (reset.json()["prints_since_maintenance"], reset.json()["prints_until_due"]) == (0, 2)
    await finish_run(db_session, archive, when=START + timedelta(hours=2))
    item = await overview(async_client, printer.id, item_id)
    assert (item["prints_since_maintenance"], item["prints_until_due"], item["is_due"]) == (1, 1, False)


async def test_switching_interval_units_starts_print_counter_without_changing_hours(
    async_client, db_session, printer_factory, archive_factory
):
    printer = await printer_factory(runtime_seconds=3600)
    archive = await archive_factory(printer.id, with_run=False)
    type_id, item_id = await maintenance_type_and_item(async_client, printer.id, "hours")
    original = await overview(async_client, printer.id, item_id)
    assert original["hours_until_due"] == 1

    await finish_run(db_session, archive)
    updated = await async_client.patch(f"/api/v1/maintenance/types/{type_id}", json={"interval_type": "prints"})
    assert updated.status_code == 200
    assert (await overview(async_client, printer.id, item_id))["prints_since_maintenance"] == 0

    await finish_run(db_session, archive, when=START + timedelta(hours=1))
    threshold = await async_client.patch(f"/api/v1/maintenance/types/{type_id}", json={"default_interval_hours": 3})
    assert threshold.status_code == 200
    item = await overview(async_client, printer.id, item_id)
    assert (item["prints_since_maintenance"], item["prints_until_due"]) == (1, 2)

    override = await async_client.patch(
        f"/api/v1/maintenance/items/{item_id}", json={"custom_interval_type": "hours", "custom_interval_hours": 2}
    )
    assert override.status_code == 200
    item = await overview(async_client, printer.id, item_id)
    assert item["hours_until_due"] == original["hours_until_due"]
    assert item["prints_since_maintenance"] is None

    await finish_run(db_session, archive, when=START + timedelta(hours=2))
    reenable = await async_client.patch(
        f"/api/v1/maintenance/items/{item_id}", json={"custom_interval_type": None, "custom_interval_hours": None}
    )
    assert reenable.status_code == 200
    item = await overview(async_client, printer.id, item_id)
    assert (item["interval_type"], item["prints_since_maintenance"], item["prints_until_due"]) == ("prints", 0, 3)


async def test_no_historical_backfill_on_upgrade(test_engine, async_client, printer_factory, archive_factory):
    from sqlalchemy import text

    from backend.app.core.printer_maintenance_migration import migrate_printer_maintenance

    printer = await printer_factory()
    await archive_factory(printer.id, started_at=START)
    _, item_id = await maintenance_type_and_item(async_client, printer.id, "hours")
    async with test_engine.begin() as conn:
        await conn.execute(text("ALTER TABLE printer_maintenance DROP COLUMN last_performed_prints"))
        await migrate_printer_maintenance(conn)
        await migrate_printer_maintenance(conn)
        baseline = await conn.scalar(
            text("SELECT last_performed_prints FROM printer_maintenance WHERE id = :id"), {"id": item_id}
        )
        assert baseline == 0
        count = await conn.scalar(text("SELECT COUNT(*) FROM printer_maintenance_prints"))
        assert count == 0


async def test_removing_a_printer_removes_its_counter_without_touching_another_printer(
    async_client, db_session, printer_factory, archive_factory
):
    printer = await printer_factory()
    other = await printer_factory()
    await finish_run(db_session, await archive_factory(printer.id, with_run=False))
    await finish_run(db_session, await archive_factory(other.id, with_run=False))
    assert await get_confirmed_prints(db_session, printer.id) == 1

    removed = await async_client.delete(f"/api/v1/printers/{printer.id}?delete_archives=false")
    assert removed.status_code == 200
    assert await get_confirmed_prints(db_session, printer.id) == 0
    assert await get_confirmed_prints(db_session, other.id) == 1


async def test_a_run_opened_before_a_restart_still_counts_once(
    async_client, db_session, printer_factory, archive_factory
):
    """The in-memory run id is gone after a restart; the durable open row is not.

    The completion then arrives without a run id and has to be credited through
    the archive/start it shares with that open row (#474).
    """
    printer = await printer_factory(runtime_seconds=7200)
    archive = await archive_factory(printer.id, started_at=START)
    _, item_id = await maintenance_type_and_item(async_client, printer.id)

    opened = await write_log_entry(
        db_session,
        archive_id=archive.id,
        printer_id=printer.id,
        started_at=START,
        status=RUN_OPEN,
    )
    await db_session.commit()

    await write_log_entry(
        db_session,
        archive_id=archive.id,
        printer_id=printer.id,
        started_at=START,
        status="completed",
        completed_at=START + timedelta(minutes=30),
    )
    await db_session.commit()

    assert (await overview(async_client, printer.id, item_id))["prints_since_maintenance"] == 1
    rows = (
        (
            await db_session.execute(
                select(PrintLogEntry)
                .where(
                    PrintLogEntry.archive_id == archive.id,
                    PrintLogEntry.printer_id == printer.id,
                )
                .execution_options(**{INCLUDE_OPEN_RUNS: True})
            )
        )
        .scalars()
        .all()
    )
    assert [(row.id, row.status) for row in rows] == [(opened.id, "completed")]


async def test_a_completion_without_any_open_run_does_not_count(
    async_client, db_session, printer_factory, archive_factory
):
    """No durable start means no counted print, not a guessed one (#474)."""
    printer = await printer_factory(runtime_seconds=7200)
    archive = await archive_factory(printer.id, started_at=START)
    _, item_id = await maintenance_type_and_item(async_client, printer.id)

    await write_log_entry(
        db_session,
        archive_id=archive.id,
        printer_id=printer.id,
        started_at=START,
        status="completed",
        completed_at=START + timedelta(minutes=30),
    )
    await db_session.commit()

    assert (await overview(async_client, printer.id, item_id))["prints_since_maintenance"] == 0
