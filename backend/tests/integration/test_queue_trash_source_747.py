"""The queue API names a trashed library source so the Tasks view can link to it (#747)."""

from datetime import datetime, timezone

import pytest
from httpx import AsyncClient

from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem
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
