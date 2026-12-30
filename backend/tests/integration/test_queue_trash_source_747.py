"""The queue API names a trashed library source so the Tasks view can link to it (#747)."""

from datetime import datetime, timezone

import pytest
from httpx import AsyncClient

from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem, PrintQueueVariant
from backend.app.models.printer import Printer

pytestmark = pytest.mark.asyncio


@pytest.mark.integration
async def test_list_queue_reports_a_trashed_library_file(async_client: AsyncClient, db_session):
    printer = Printer(
        name="Trash Test Printer",
        ip_address="192.168.1.240",
        serial_number="TRASHTEST0001",
        access_code="12345678",
        model="X1C",
    )
    library_file = LibraryFile(
        filename="benchy.3mf",
        file_path="/test/library/benchy.3mf",
        file_size=2048,
        file_type="3mf",
        file_metadata={"print_name": "Benchy"},
        deleted_at=datetime.now(timezone.utc),
    )
    db_session.add_all([printer, library_file])
    await db_session.flush()
    item = PrintQueueItem(
        printer_id=printer.id,
        library_file_id=library_file.id,
        status="pending",
        position=1,
    )
    db_session.add(item)
    await db_session.commit()

    response = await async_client.get("/api/v1/queue/")
    assert response.status_code == 200
    row = next(entry for entry in response.json() if entry["id"] == item.id)
    assert row["trashed_file"] == "benchy.3mf"
    assert row["wait_requires_attention"] is False


async def _variant_queue_item(db_session, *, trashed: tuple[bool, bool]) -> tuple[PrintQueueItem, list[str]]:
    """A cross-model job (#671): its files live in variants, not on the item."""
    names = ["h2s-slice.3mf", "p1s-slice.3mf"]
    models = ["X1C", "P1S"]
    files = [
        LibraryFile(
            filename=name,
            file_path=f"/test/library/{name}",
            file_size=2048,
            file_type="3mf",
            file_metadata={"sliced_for_model": model},
            deleted_at=datetime.now(timezone.utc) if is_trashed else None,
        )
        for name, model, is_trashed in zip(names, models, trashed, strict=True)
    ]
    db_session.add_all(files)
    await db_session.flush()
    item = PrintQueueItem(printer_id=None, target_model=None, status="pending", position=1)
    db_session.add(item)
    await db_session.flush()
    for position, (file, model) in enumerate(zip(files, models, strict=True)):
        db_session.add(
            PrintQueueVariant(queue_item_id=item.id, library_file_id=file.id, target_model=model, position=position)
        )
    await db_session.commit()
    return item, names


@pytest.mark.integration
async def test_list_queue_reports_the_trashed_variants_of_a_cross_model_job(async_client: AsyncClient, db_session):
    item, names = await _variant_queue_item(db_session, trashed=(True, True))

    response = await async_client.get("/api/v1/queue/")

    assert response.status_code == 200
    row = next(entry for entry in response.json() if entry["id"] == item.id)
    assert row["trashed_file"] == names[0]
    assert row["wait_requires_attention"] is False


@pytest.mark.integration
async def test_list_queue_leaves_a_job_with_one_usable_variant_alone(async_client: AsyncClient, db_session):
    item, _names = await _variant_queue_item(db_session, trashed=(True, False))

    response = await async_client.get("/api/v1/queue/")

    assert response.status_code == 200
    row = next(entry for entry in response.json() if entry["id"] == item.id)
    assert row["trashed_file"] is None
