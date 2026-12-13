"""Verify the P3C manual-feed AMS 3P commands with simulated MQTT reports."""

import json
from unittest.mock import Mock

import pytest

from backend.app.api.routes import printers_ams
from backend.app.services.bambu_mqtt import BambuMQTTClient
from backend.app.services.printer_status_ams import serialize_ams_state

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.mark.parametrize(
    ("action", "params", "expected_status", "expected_slot"),
    [
        ("load", {"tray_id": 41}, 200, 4),
        ("load", {"tray_id": 40}, 409, None),
        ("unload", {"tray_id": 41}, 200, 251),
        ("unload", {}, 200, 251),
        ("unload", {"running": True}, 409, None),
        ("unload", {"no_matching_hotend": True}, 409, None),
        ("unload", {"tray_id": 42}, 409, None),
        ("load", {"tray_id": 44}, 400, None),
        ("unload-all", {"ams_id": 33}, 200, 251),
        ("unload-all", {"ams_id": 32}, 400, None),
    ],
)
async def test_manual_rack_commands(
    async_client, printer_factory, monkeypatch, action, params, expected_status, expected_slot
):
    printer = await printer_factory(model="P3C")
    device = BambuMQTTClient(printer.ip_address, printer.serial_number, "test-code", model="N11")
    device.state.connected = True
    device._client = Mock()
    device._client.publish.return_value.rc = 0
    device._process_message(
        {
            "print": {
                "command": "push_status",
                "gcode_state": "IDLE",
                "ams": {
                    "ams": [
                        {
                            "id": "33",
                            "info": "140001007",
                            "tray": [{"id": str(i), "state": 27, "tray_type": "PETG"} for i in range(7)],
                        }
                    ]
                },
                "device": {
                    "nozzle": {"info": [{"id": 20, "addr_id": 4, "snow": 8452}, {"id": 21, "addr_id": 5, "snow": 250}]}
                },
            }
        },
        live_report=True,
    )
    monkeypatch.setattr(printers_ams.printer_manager, "get_client", lambda _printer_id: device)
    units, _ = serialize_ams_state(device.state, "N11")
    assert [t["id"] for t in units[0]["tray"] if t["in_hotend"]] == [4]
    assert [t["id"] for t in units[0]["tray"] if t["hotend_installed"]] == [4, 5]

    device.state.tray_now = 42 if params.pop("no_matching_hotend", False) else 41
    if params.pop("running", False):
        device._process_message({"print": {"gcode_state": "RUNNING"}}, live_report=True)
    response = await async_client.post(f"/api/v1/printers/{printer.id}/ams/{action}", params=params)

    assert response.status_code == expected_status, response.text
    if expected_slot is None:
        device._client.publish.assert_not_called()
        return
    device._client.publish.assert_called_once()
    print_command = json.loads(device._client.publish.call_args.args[1])["print"]
    if action == "unload-all":
        assert response.json()["count"] == 1
        assert print_command["request_array"] == [{"ams_id": 33, "slot_id": expected_slot, "soft_temp": 0}]
    else:
        assert (print_command["ams_id"], print_command["slot_id"], print_command["target"]) == (
            33,
            expected_slot,
            33 if action == "load" else 255,
        )
