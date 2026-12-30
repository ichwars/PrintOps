"""Local inventory regressions for the two confirmed Bambuddy follow-ups in #296."""

import json
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock

import pytest
from sqlalchemy import select

from backend.app import main
from backend.app.models.spool_assignment import SpoolAssignment
from backend.app.services import printer_manager as printers, spool_assignment_reconnect
from backend.app.services.bambu_mqtt import BambuMQTTClient
from backend.tests.integration.test_inventory_assign import spool_factory  # noqa: F401
from backend.tests.integration.test_media_tokens import _admin_token

ROOT = "/api/v1/inventory/assignments"
pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_unknown_printer_is_rejected_without_moving_an_existing_assignment(
    async_client, db_session, printer_factory, spool_factory
):
    printer = await printer_factory(model="X1C")
    spool = await spool_factory()
    current = SpoolAssignment(spool_id=spool.id, printer_id=printer.id, ams_id=0, tray_id=2)
    db_session.add(current)
    await db_session.commit()
    token = await _admin_token(async_client, "offline_assignment_admin")

    response = await async_client.post(
        ROOT,
        json={"spool_id": spool.id, "printer_id": 999, "ams_id": 0, "tray_id": 2, "move": True},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Printer not found"
    slots = list(await db_session.scalars(select(SpoolAssignment.printer_id)))
    assert slots == [printer.id]


@pytest.fixture
async def x1c(async_client, printer_factory, monkeypatch):
    monkeypatch.setattr(spool_assignment_reconnect, "async_session", main.async_session)
    printer = await printer_factory(model="X1C")
    monkeypatch.setattr(BambuMQTTClient, "connect", lambda self: None)
    manager = printers.PrinterManager()
    monkeypatch.setattr(printers, "printer_manager", manager)
    monkeypatch.setattr(main, "printer_manager", manager)
    events = []
    monkeypatch.setattr(manager, "_schedule_async", events.append)
    manager.set_ams_change_callback(MagicMock(side_effect=main.on_ams_change))
    await manager.connect_printer(printer)
    client = manager.get_client(printer.id)
    assert client is not None
    client._request_topic_supported = False
    broker = MagicMock()
    broker.subscribe.return_value = (0, 1)
    broker.publish.return_value.rc = 0
    client._client = broker
    client.state.developer_mode = True
    verified = MagicMock()
    client.on_assignment_verified = verified
    yield printer.id, client, broker, events, verified
    for event in events:
        event.close()


def _status_report(client, broker, *, preset="GFL05", color="00FF00FF", retained=False, tagged=False, partial=False):
    tray = {
        "id": "2",
        "tray_type": "PLA",
        "tray_info_idx": preset,
        "tray_color": color,
        "tag_uid": "12340000" if tagged else "0000000000000000",
        "tray_uuid": "0" * 32,
        "state": 11,
        "remain": 60,
    }
    if partial:
        tray = {"id": "2", "remain": 60}
    report = {
        "print": {
            "command": "push_status",
            "gcode_state": "IDLE",
            "ams": {
                "ams_exist_bits": "1",
                "tray_exist_bits": "4",
                "ams": [{"id": "0", "tray": [tray]}],
            },
        }
    }
    message = SimpleNamespace(topic=client.topic_subscribe, payload=json.dumps(report).encode(), retain=retained)
    client._on_message(broker, None, message)


async def _flush_callbacks(events):
    while events:
        await events.pop(0)


def _preset_commands(broker):
    messages = [json.loads(call.args[1]).get("print", {}) for call in broker.publish.call_args_list]
    return [message for message in messages if message.get("command") == "ams_filament_setting"]


async def test_x1c_offline_preset_is_replayed_after_identical_status_and_requires_device_readback(
    async_client, db_session, spool_factory, x1c
):
    printer_id, client, broker, events, verified = x1c
    spool = await spool_factory(material="PLA", slicer_filament="GFA00", rgba="FF0000FF")
    client._on_connect(broker, None, None, 0)
    _status_report(client, broker)
    await _flush_callbacks(events)
    client._on_disconnect(broker, None, rc=SimpleNamespace(is_failure=True))
    broker.publish.reset_mock()

    response = await async_client.post(
        ROOT, json={"spool_id": spool.id, "printer_id": printer_id, "ams_id": 0, "tray_id": 2}
    )
    assert response.status_code == 200
    receipt = response.json()
    assert receipt["configured"] is False and receipt["pending_config"] is True
    assert receipt.get("printer_offline") is True
    assert receipt["fingerprint_type"] is None and receipt["fingerprint_color"] is None
    assert not _preset_commands(broker)

    client._on_connect(broker, None, None, 0)
    _status_report(client, broker, retained=True)
    _status_report(client, broker, partial=True)
    await _flush_callbacks(events)
    assert not _preset_commands(broker)
    _status_report(client, broker)  # Identical to the last full AMS frame before disconnect.
    await _flush_callbacks(events)
    (command,) = _preset_commands(broker)
    assert (command["ams_id"], command["tray_id"], command["tray_info_idx"]) == (0, 2, "GFA00")
    verified.assert_not_called()

    _status_report(client, broker, preset="GFA00", color="FF0000FF")
    await _flush_callbacks(events)
    # The replay sends through the assign helper, so its read-back names that send.
    verified.assert_called_once_with(0, 2, True, {"tray_info_idx": "GFA00", "kprofile_applied": True, "token": ANY})
    assert len(_preset_commands(broker)) == 1
    saved = await db_session.get(SpoolAssignment, receipt["id"])
    assert saved is not None and saved.spool_id == spool.id
    assert saved.fingerprint_type == "PLA" and saved.fingerprint_color == "FF0000FF"


async def test_identical_tagged_reconnect_does_not_send_a_local_preset(async_client, spool_factory, x1c):
    printer_id, client, broker, events, verified = x1c
    spool = await spool_factory()
    client._on_connect(broker, None, None, 0)
    _status_report(client, broker, tagged=True)
    # This case isolates reconnect with the same tag from ordinary tag-change handling.
    for event in events:
        event.close()
    events.clear()
    client._on_disconnect(broker, None, rc=SimpleNamespace(is_failure=True))
    response = await async_client.post(
        ROOT, json={"spool_id": spool.id, "printer_id": printer_id, "ams_id": 0, "tray_id": 2}
    )
    assert response.status_code == 200 and response.json()["pending_config"] is True
    client._on_connect(broker, None, None, 0)
    _status_report(client, broker, tagged=True)
    await _flush_callbacks(events)
    assert not _preset_commands(broker)
    verified.assert_not_called()
