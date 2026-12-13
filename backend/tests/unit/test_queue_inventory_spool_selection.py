"""Verify a queued inventory selection using simulated RFID telemetry."""

import json
import time
import zipfile
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.spool import Spool
from backend.app.services.queue_spool_selection import PINNED_SPOOL_UNAVAILABLE
from backend.tests.unit.test_preheat_external_print_race import external_print  # noqa: F401
from backend.tests.unit.test_preheat_used_slots import sliced_plates

_TAG = "AB1234567890FEDC" * 2
_OTHER = "CD1234567890FEDC" * 2


def _report(client, matching=True):
    trays = [
        {"id": str(slot), "tray_type": "ASA", "tray_color": "FFFF00FF", "tray_uuid": uuid}
        for slot, uuid in enumerate((_OTHER, _TAG if matching else ""))
    ]
    client._handle_ams_data({"tray_exist_bits": "3", "ams": [{"id": "0", "tray": trays}]})


@pytest.mark.parametrize("scenario", ["match", "different", "stale", "reconnect", "upload", "commit"])
async def test_pinned_inventory_spool_is_required_even_after_quantity_confirmation(
    external_print, monkeypatch, tmp_path, scenario
):
    case = external_print
    with zipfile.ZipFile(tmp_path / "queue.3mf", "a") as source:
        source.writestr("Metadata/plate_1.gcode", "G90\n")
    async with case.factory() as db:
        spool = Spool(material="ASA", tray_uuid=_TAG, label_weight=10)
        db.add(spool)
        await db.flush()
        item = await db.get(PrintQueueItem, case.item_id)
        item.ams_mapping = "[1]"
        item.plate_id = 1
        item.filament_overrides = json.dumps(
            [{"slot_id": 1, "type": "ASA", "color": "#FFFF00", "inventory_spool_id": spool.id}]
        )
        item.use_ams = True
        item.skip_filament_check = True
        item.preheat_override = "off"
        await db.commit()
    _report(case.client, matching=scenario != "different")
    evidence = case.client.state.material_feed_evidence
    if scenario == "stale":
        evidence.ams = replace(evidence.ams, at=time.monotonic() - 61)
    if scenario == "reconnect":
        case.client.state.connection_generation += 1

    monkeypatch.setattr("backend.app.services.print_scheduler.delete_file_async", AsyncMock())
    monkeypatch.setattr("backend.app.services.print_scheduler.ws_manager.send_queue_item_failed", AsyncMock())
    original_upload = case.scheduler._upload_print_file

    async def upload(*args):
        if scenario == "upload":
            _report(case.client, matching=False)
        return await original_upload(*args)

    case.scheduler._upload_print_file = upload
    async with case.factory() as db:
        if scenario == "commit":
            original_commit = db.commit

            async def commit():
                await original_commit()
                async with case.factory() as read:
                    state = await read.scalar(select(PrintQueueItem.status).where(PrintQueueItem.id == case.item_id))
                if state == "printing":
                    _report(case.client, matching=False)

            monkeypatch.setattr(db, "commit", commit)
        item = await db.get(PrintQueueItem, case.item_id)
        if scenario == "match":
            assert await case.scheduler._compute_ams_mapping_for_printer(db, case.printer_id, item) == [1]
        await case.scheduler._dispatch_with_claim(db, item)

    payloads = [frame["print"] for frame in case.published if frame["print"].get("command") == "project_file"]
    assert original_upload.await_count == int(scenario in {"match", "upload", "commit"})
    async with case.factory() as db:
        item = await db.get(PrintQueueItem, case.item_id)
        if scenario == "match":
            assert len(payloads) == 1 and payloads[0]["ams_mapping"][0] == 1
            assert item.status == "printing"
        else:
            assert not payloads
            assert item.status == "pending" and item.waiting_reason == PINNED_SPOOL_UNAVAILABLE

    if scenario == "reconnect":
        _report(case.client)
        async with case.factory() as db:
            item = await db.get(PrintQueueItem, case.item_id)
            await case.scheduler._dispatch_with_claim(db, item)
        assert any(frame["print"].get("command") == "project_file" for frame in case.published)
        async with case.factory() as db:
            item = await db.get(PrintQueueItem, case.item_id)
            assert item.status == "printing" and item.waiting_reason is None


async def test_queue_api_preserves_distinct_inventory_spool_selection(
    async_client, db_session, printer_factory, archive_factory, tmp_path
):
    fixture = tmp_path / "selection.gcode.3mf"
    sliced_plates(fixture, two_plates=False)
    with zipfile.ZipFile(fixture, "a") as source:
        source.writestr("Metadata/plate_1.gcode", "G90\n")
    printer = await printer_factory(model="X1C")
    archive = await archive_factory(printer.id, file_path=str(fixture))
    spool = Spool(material="ASA", tray_uuid=_TAG)
    db_session.add(spool)
    await db_session.commit()
    selected = {"slot_id": 1, "type": "ASA", "color": "#FFFF00", "inventory_spool_id": spool.id}
    payload = {
        "target_model": "X1C",
        "archive_id": archive.id,
        "plate_id": 1,
        "use_ams": True,
        "filament_overrides": [selected],
    }
    queued = await async_client.post("/api/v1/queue/", json=payload)
    assert queued.status_code == 200, queued.text
    queue_url = f"/api/v1/queue/{queued.json()['id']}"
    assert (await async_client.get(queue_url)).json()["filament_overrides"] == [selected]
    for changes in ({"use_ams": False}, {"filament_overrides": [{**selected, "inventory_spool_id": 999999}]}):
        rejected = await async_client.post("/api/v1/queue/", json={**payload, **changes})
        assert rejected.status_code == 422, rejected.text
    cleared = await async_client.patch(queue_url, json={"filament_overrides": None})
    assert cleared.status_code == 200 and cleared.json()["filament_overrides"] is None
