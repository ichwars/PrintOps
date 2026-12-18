"""AMS slot assignment when a spool is identified by its UUID alone."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy import select

from backend.app import main
from backend.app.models.settings import Settings
from backend.app.models.spool import Spool
from backend.app.models.spool_assignment import SpoolAssignment
from backend.app.models.spoolman_slot_assignment import SpoolmanSlotAssignment
from backend.app.services.bambu_mqtt import BambuMQTTClient
from backend.app.services.spoolman import SpoolmanClient

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

UUIDS = ("A" * 32, "B" * 32)


@pytest.mark.parametrize("use_spoolman", [False, True], ids=["built-in-inventory", "spoolman"])
async def test_uuid_only_ams_update_reassigns_the_slot(async_client, db_session, printer_factory, use_spoolman):
    printer = await printer_factory(model="X1C", ip_address="192.0.2.3")
    spool_ids = (101, 102)
    db_session.add(Settings(key="auto_add_unknown_rfid", value="false"))
    if use_spoolman:
        db_session.add(Settings(key="spoolman_enabled", value="true"))
        db_session.add(Settings(key="spoolman_url", value="http://spoolman.invalid"))
    else:
        db_session.add_all(
            Spool(id=spool_id, material="PLA", rgba="AA55CCFF", tray_uuid=uuid)
            for spool_id, uuid in zip(spool_ids, UUIDS, strict=True)
        )
    await db_session.commit()

    spools = {
        spool_id: {
            "id": spool_id,
            "archived": False,
            "filament": {"id": 1, "material": "PLA", "weight": 1000},
            "remaining_weight": 750,
            "extra": {"bambu_tray_uuid": json.dumps(uuid), "bambu_slicer_filament": json.dumps("GFA00")},
        }
        for spool_id, uuid in zip(spool_ids, UUIDS, strict=True)
    }
    transport_calls = []

    def spoolman_api(request):
        transport_calls.append(request)
        path = request.url.path
        if request.method == "GET" and path == "/api/v1/health":
            return httpx.Response(200, json={"status": "healthy"})
        if request.method == "GET" and path == "/api/v1/spool":
            return httpx.Response(200, json=list(spools.values()))
        if request.method in ("GET", "PATCH") and path.startswith("/api/v1/spool/"):
            return httpx.Response(200, json=spools[int(path.rsplit("/", 1)[-1])])
        return httpx.Response(404)

    model = SpoolmanSlotAssignment if use_spoolman else SpoolAssignment

    async def assigned_spool():
        row = (
            await db_session.scalars(
                select(model)
                .where(model.printer_id == printer.id, model.ams_id == 0, model.tray_id == 0)
                .execution_options(populate_existing=True)
            )
        ).one()
        return row.spoolman_spool_id if isinstance(row, SpoolmanSlotAssignment) else row.spool_id

    changes = []
    mqtt = BambuMQTTClient(
        printer.ip_address, printer.serial_number, printer.access_code, model="X1C", on_ams_change=changes.append
    )

    async def send(push_uuid):
        tray = {
            "id": "0",
            "tray_uuid": push_uuid,
            "tag_uid": "0" * 16,
            "tray_type": "PLA",
            "tray_color": "AA55CCFF",
            "tray_info_idx": "GFA00",
            "remain": 75,
            "state": 11,
        }
        report = {
            "print": {
                "command": "push_status",
                "gcode_state": "RUNNING",
                "subtask_id": "296",
                "ams": {
                    "ams_exist_bits": "1",
                    "tray_exist_bits": "1",
                    "tray_now": "0",
                    "ams": [{"id": "0", "tray": [tray]}],
                },
            }
        }
        mqtt._on_message(None, None, SimpleNamespace(topic=mqtt.topic_subscribe, payload=json.dumps(report).encode()))
        count = len(changes)
        for trays in changes:
            await main.on_ams_change(printer.id, trays)
        changes.clear()
        return count

    service = SpoolmanClient("http://spoolman.invalid")
    async with httpx.AsyncClient(transport=httpx.MockTransport(spoolman_api)) as http:
        service._client = http
        with (
            patch.object(main.printer_manager, "get_status", return_value=mqtt.state),
            patch.object(main.printer_manager, "get_model", return_value="X1C"),
            patch.object(main, "get_spoolman_client", AsyncMock(return_value=service)),
        ):
            assert await send(UUIDS[0]) == 1
            assert await assigned_spool() == spool_ids[0]

            mqtt._on_disconnect(None, None, rc=SimpleNamespace(is_failure=True))
            assert not mqtt.state.connected
            assert await send("0" * 32) == 0
            assert mqtt.state.connected
            assert await assigned_spool() == spool_ids[0]

            await send(UUIDS[1])
            assert await assigned_spool() == spool_ids[1]
            assert await send(UUIDS[1]) == 0

    assert not any(request.method == "POST" for request in transport_calls)
