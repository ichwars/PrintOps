"""Re-queue a finished History job with the settings it was queued with (#690).

Re-queue is POST /queue/{id}/duplicate on a finished job: the copy keeps the
filament overrides, target and options, and a run of an order that still owes
its plate counts as that run rather than as an extra job.
"""

from __future__ import annotations

import pytest

from backend.app.models.print_batch import PrintBatch, PrintBatchPlate
from backend.app.models.print_queue import PrintQueueItem

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

HISTORY = ["completed", "failed", "cancelled", "skipped", "outcome_unknown"]


async def _item(db_session, printer_id: int, archive_id: int, **fields) -> PrintQueueItem:
    defaults: dict = {
        "printer_id": printer_id,
        "archive_id": archive_id,
        "status": "completed",
        "position": 1,
    }
    defaults.update(fields)
    item = PrintQueueItem(**defaults)
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)
    return item


async def _duplicate(async_client, item_id: int) -> PrintQueueItem:
    response = await async_client.post(f"/api/v1/queue/{item_id}/duplicate")
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _load(db_session, item_id: int) -> PrintQueueItem:
    item = await db_session.get(PrintQueueItem, item_id)
    assert item is not None
    return item


async def _order(db_session, archive_id: int, *, quantity_target: int, status: str = "active") -> PrintBatch:
    batch = PrintBatch(name="Order", archive_id=archive_id, quantity=quantity_target, status=status)
    db_session.add(batch)
    await db_session.flush()
    db_session.add(PrintBatchPlate(batch_id=batch.id, plate_id=1, quantity_target=quantity_target))
    await db_session.commit()
    await db_session.refresh(batch)
    return batch


@pytest.mark.parametrize("status", HISTORY)
async def test_a_requeued_job_keeps_its_settings(async_client, db_session, printer_factory, archive_factory, status):
    printer = await printer_factory()
    archive = await archive_factory(printer.id)
    overrides = '[{"slot_id": 1, "type": "PLA", "color": "#C0392B"}]'
    original = await _item(
        db_session,
        printer.id,
        archive.id,
        plate_id=2,
        filament_overrides=overrides,
        require_previous_success=True,
        manual_start=True,
        timelapse=True,
        status=status,
        error_message="Upload refused",
    )

    copy_id = await _duplicate(async_client, original.id)

    copy = await _load(db_session, copy_id)
    assert (copy.status, copy.printer_id, copy.archive_id, copy.plate_id) == ("pending", printer.id, archive.id, 2)
    assert copy.filament_overrides == overrides
    assert (copy.require_previous_success, copy.manual_start, copy.timelapse) == (True, True, True)
    assert copy.error_message is None


async def test_a_requeued_any_model_job_waits_for_any_printer(
    async_client, db_session, printer_factory, archive_factory
):
    printer = await printer_factory(model="X1C")
    archive = await archive_factory(printer.id)
    original = await _item(db_session, printer.id, archive.id, target_model="X1C", status="failed")

    copy = await _load(db_session, await _duplicate(async_client, original.id))

    assert (copy.printer_id, copy.target_model) == (None, "X1C")


async def test_a_requeued_failed_run_is_one_of_the_orders_runs(
    async_client, db_session, printer_factory, archive_factory
):
    printer = await printer_factory()
    archive = await archive_factory(printer.id)
    order = await _order(db_session, archive.id, quantity_target=2)
    await _item(db_session, printer.id, archive.id, plate_id=1, batch_id=order.id, status="completed")
    failed = await _item(db_session, printer.id, archive.id, plate_id=1, batch_id=order.id, status="failed")

    copy = await _load(db_session, await _duplicate(async_client, failed.id))

    assert copy.batch_id == order.id


async def test_a_requeued_run_of_a_finished_order_is_an_extra_job(
    async_client, db_session, printer_factory, archive_factory
):
    printer = await printer_factory()
    archive = await archive_factory(printer.id)
    order = await _order(db_session, archive.id, quantity_target=1, status="completed")
    done = await _item(db_session, printer.id, archive.id, plate_id=1, batch_id=order.id, status="completed")

    copy = await _load(db_session, await _duplicate(async_client, done.id))

    assert copy.batch_id is None


async def test_a_requeued_run_of_a_cancelled_order_is_an_extra_job(
    async_client, db_session, printer_factory, archive_factory
):
    printer = await printer_factory()
    archive = await archive_factory(printer.id)
    order = await _order(db_session, archive.id, quantity_target=3, status="cancelled")
    failed = await _item(db_session, printer.id, archive.id, plate_id=1, batch_id=order.id, status="failed")

    copy = await _load(db_session, await _duplicate(async_client, failed.id))

    assert copy.batch_id is None


async def test_a_pending_run_copy_stays_an_extra_job(async_client, db_session, printer_factory, archive_factory):
    printer = await printer_factory()
    archive = await archive_factory(printer.id)
    order = await _order(db_session, archive.id, quantity_target=5)
    queued = await _item(db_session, printer.id, archive.id, plate_id=1, batch_id=order.id, status="pending")

    copy = await _load(db_session, await _duplicate(async_client, queued.id))

    assert copy.batch_id is None


async def test_a_pending_card_upload_still_cannot_be_duplicated(
    async_client, db_session, printer_factory, archive_factory
):
    printer = await printer_factory()
    upload = await _item(
        db_session,
        printer.id,
        None,
        status="pending",
        cleanup_library_after_dispatch=True,
        library_file_id=999999,
    )

    response = await async_client.post(f"/api/v1/queue/{upload.id}/duplicate")

    assert response.status_code == 409
