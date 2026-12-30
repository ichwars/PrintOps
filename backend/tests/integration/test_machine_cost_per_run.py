"""Machine hourly rate per print run (#633).

The printer's hourly rate is snapshotted on each finished run, the share is
billed on the measured duration, and a later change to the acquisition value
leaves finished runs and their archived cost untouched. An unknown duration
stays empty rather than becoming a zero share.
"""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from backend.app.models.print_log import PrintLogEntry
from backend.app.services.print_log import write_log_entry

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

STARTED = datetime(2026, 9, 1, 8, 0, 0)

# 1000 / (5 years × 2000 h) = 0.10 per hour, no maintenance share.
RATE_INPUTS = {
    "acquisition_value": Decimal("1000"),
    "service_years": Decimal("5"),
    "annual_hours": Decimal("2000"),
    "maintenance_rate": Decimal("0"),
}


async def _write_run(db_session, printer, *, started=STARTED, hours=2, unmeasured=False, archive_id=None, run_id=None):
    completed = started + timedelta(hours=hours) if hours is not None else None
    run = await write_log_entry(
        db_session,
        status="completed",
        run_id=run_id,
        printer_id=printer.id,
        archive_id=archive_id,
        started_at=started,
        completed_at=completed,
        duration_unmeasured=unmeasured,
    )
    await db_session.commit()
    return run


async def test_run_snapshots_rate_and_bills_the_measured_duration(db_session, printer_factory):
    printer = await printer_factory(**RATE_INPUTS)

    run = await _write_run(db_session, printer)

    assert run.machine_hourly_rate == pytest.approx(0.1)
    assert run.machine_duration_seconds == 7200
    assert run.machine_cost == pytest.approx(0.2)


async def test_different_rates_give_different_machine_shares(db_session, printer_factory):
    cheap = await printer_factory(**RATE_INPUTS)
    dear = await printer_factory(**{**RATE_INPUTS, "acquisition_value": Decimal("4000")})

    cheap_run = await _write_run(db_session, cheap, started=STARTED)
    dear_run = await _write_run(db_session, dear, started=STARTED + timedelta(days=1))

    assert cheap_run.machine_duration_seconds == dear_run.machine_duration_seconds == 7200
    assert cheap_run.machine_cost == pytest.approx(0.2)
    assert dear_run.machine_cost == pytest.approx(0.8)


async def test_later_acquisition_change_does_not_rewrite_finished_runs(db_session, printer_factory):
    printer = await printer_factory(**RATE_INPUTS)
    run = await _write_run(db_session, printer)

    printer.acquisition_value = Decimal("9000")
    await db_session.commit()
    await db_session.refresh(run)

    assert run.machine_hourly_rate == pytest.approx(0.1)
    assert run.machine_cost == pytest.approx(0.2)


async def test_refinement_keeps_the_rate_snapshotted_on_the_inferred_run(db_session, printer_factory):
    printer = await printer_factory(**RATE_INPUTS)
    inferred = await _write_run(db_session, printer, unmeasured=True)
    assert inferred.machine_hourly_rate == pytest.approx(0.1)
    assert inferred.machine_cost is None

    printer.acquisition_value = Decimal("4000")
    await db_session.commit()

    refined = await _write_run(db_session, printer, unmeasured=False, run_id=inferred.id)

    assert refined.id == inferred.id
    assert refined.machine_hourly_rate == pytest.approx(0.1)
    assert refined.machine_duration_seconds == 7200
    assert refined.machine_cost == pytest.approx(0.2)


async def test_unknown_duration_leaves_the_share_empty(db_session, printer_factory):
    printer = await printer_factory(**RATE_INPUTS)

    run = await _write_run(db_session, printer, hours=None)

    assert run.duration_seconds is None
    assert run.machine_hourly_rate == pytest.approx(0.1)
    assert run.machine_duration_seconds is None
    assert run.machine_cost is None


async def test_inferred_duration_leaves_the_share_empty(db_session, printer_factory):
    printer = await printer_factory(**RATE_INPUTS)

    run = await _write_run(db_session, printer, unmeasured=True)

    assert run.duration_unmeasured is True
    assert run.machine_duration_seconds is None
    assert run.machine_cost is None


async def test_printer_without_cost_inputs_has_no_machine_share(db_session, printer_factory):
    printer = await printer_factory()

    run = await _write_run(db_session, printer)

    assert run.machine_hourly_rate is None
    assert run.machine_duration_seconds is None
    assert run.machine_cost is None


async def test_archive_response_exposes_the_separate_machine_position(
    async_client, db_session, printer_factory, archive_factory
):
    printer = await printer_factory(**RATE_INPUTS)
    archive = await archive_factory(
        printer.id,
        with_run=False,
        started_at=STARTED,
        completed_at=STARTED + timedelta(hours=2),
        cost=4.5,
        energy_cost=0.9,
        energy_kwh=6.0,
    )
    await _write_run(db_session, printer, archive_id=archive.id)

    response = await async_client.get(f"/api/v1/archives/{archive.id}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["cost"] == pytest.approx(4.5)
    assert body["energy_cost"] == pytest.approx(0.9)
    assert body["machine_hourly_rate"] == pytest.approx(0.1)
    assert body["machine_duration_seconds"] == 7200
    assert body["machine_cost"] == pytest.approx(0.2)
    assert body["total_machine_cost"] == pytest.approx(0.2)


async def test_archive_without_measured_duration_reports_no_machine_share(
    async_client, db_session, printer_factory, archive_factory
):
    printer = await printer_factory(**RATE_INPUTS)
    archive = await archive_factory(printer.id, with_run=False, cost=4.5)
    await _write_run(db_session, printer, archive_id=archive.id, hours=None)

    body = (await async_client.get(f"/api/v1/archives/{archive.id}")).json()

    assert body["machine_cost"] is None
    assert body["machine_duration_seconds"] is None
    assert body["total_machine_cost"] is None


async def test_batch_rollup_carries_the_machine_share_separately(
    async_client, db_session, printer_factory, archive_factory
):
    printer = await printer_factory(**RATE_INPUTS)
    archive = await archive_factory(printer.id, with_run=False)
    order = (
        await async_client.post(
            "/api/v1/queue/batches",
            json={
                "name": "Machine cost order",
                "archive_id": archive.id,
                "plates": [{"plate_id": 1, "quantity_target": 1}],
            },
        )
    ).json()
    item = (
        await async_client.post(
            "/api/v1/queue/",
            json={"printer_id": printer.id, "archive_id": archive.id, "batch_id": order["id"], "plate_id": 1},
        )
    ).json()

    db_session.add(
        PrintLogEntry(
            archive_id=archive.id,
            queue_item_id=item["id"],
            printer_id=printer.id,
            plate_id=1,
            status="completed",
            started_at=STARTED,
            completed_at=STARTED + timedelta(hours=2),
            duration_seconds=7200,
            cost=5.0,
            energy_cost=1.0,
            machine_hourly_rate=0.1,
            machine_duration_seconds=7200,
            machine_cost=2.0,
        )
    )
    await db_session.commit()

    body = (await async_client.get(f"/api/v1/queue/batches/{order['id']}")).json()

    assert body["actual_cost"] == pytest.approx(8.0)
    assert body["machine_cost"] == pytest.approx(2.0)
    assert body["plates"][0]["actual_cost"] == pytest.approx(8.0)
    assert body["plates"][0]["machine_cost"] == pytest.approx(2.0)


async def test_running_archive_does_not_borrow_a_previous_runs_machine_share(
    async_client, db_session, printer_factory, archive_factory
):
    """While the current run is open, its machine share is still unknown.

    The previous finished run's share must not be shown on the running
    archive; the rolled-up total over all runs keeps it.
    """
    printer = await printer_factory(**RATE_INPUTS)
    archive = await archive_factory(printer.id, with_run=False, status="printing")
    await _write_run(db_session, printer, archive_id=archive.id)
    await write_log_entry(
        db_session,
        status="printing",
        printer_id=printer.id,
        archive_id=archive.id,
        started_at=STARTED + timedelta(days=1),
    )
    await db_session.commit()

    body = (await async_client.get(f"/api/v1/archives/{archive.id}")).json()

    assert body["status"] == "printing"
    assert body["machine_cost"] is None
    assert body["machine_duration_seconds"] is None
    assert body["total_machine_cost"] == pytest.approx(0.2)
