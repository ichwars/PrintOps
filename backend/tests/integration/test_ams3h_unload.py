"""Simulate H3C reports and verify the bulk-unload API through to MQTT."""

import json
from unittest.mock import Mock

import pytest

from backend.app.api.routes import printers_ams
from backend.app.services.bambu_mqtt import BambuMQTTClient

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.mark.parametrize(
    ("model", "print_state", "tray_states", "ams_id", "ams_status", "publish_rc", "expected_status"),
    [
        ("H3C", "IDLE", (27, 26, 27), 32, 0, 0, 200),
        ("H3C", "IDLE", (27,), 32, 256, 0, 409),
        ("H3C", "RUNNING", (27,), 32, 0, 0, 409),
        ("H3C", "PAUSE", (27,), 32, 0, 0, 409),
        ("H3C", "IDLE", (26, 160), 32, 0, 0, 409),
        ("H3C", "IDLE", (27,), 33, 0, 0, 400),
        ("X1C", "IDLE", (27,), 32, 0, 0, 400),
        ("H3C", "IDLE", (27,), 32, 0, 4, 500),
    ],
)
async def test_bulk_unload_api(
    async_client,
    printer_factory,
    monkeypatch,
    model,
    print_state,
    tray_states,
    ams_id,
    ams_status,
    publish_rc,
    expected_status,
):
    printer = await printer_factory(model=model)
    device = BambuMQTTClient(printer.ip_address, printer.serial_number, "test-code", model=model)
    device._process_message(
        {
            "print": {
                "command": "push_status",
                "gcode_state": print_state,
                "ams_status": ams_status,
                "ams": {
                    "ams": [
                        {
                            "id": "32",
                            "ams_type": 6,
                            "tray": [{"id": str(slot), "state": state} for slot, state in enumerate(tray_states)],
                        }
                    ]
                },
            }
        },
        live_report=True,
    )
    device.state.connected = True
    device._client = Mock()
    device._client.publish.return_value.rc = publish_rc
    monkeypatch.setattr(printers_ams.printer_manager, "get_client", lambda _printer_id: device)

    response = await async_client.post(f"/api/v1/printers/{printer.id}/ams/unload-all", params={"ams_id": ams_id})

    assert response.status_code == expected_status, response.text
    if expected_status == 200:
        assert response.json() == {"success": True, "count": 2}
        device._client.publish.assert_called_once()
        topic, payload = device._client.publish.call_args.args
        assert topic == device.topic_publish
        assert json.loads(payload)["print"]["request_array"] == [
            {"ams_id": 32, "slot_id": 255, "soft_temp": 0},
            {"ams_id": 32, "slot_id": 253, "soft_temp": 0},
        ]
        assert device._client.publish.call_args.kwargs == {"qos": 1}
    elif expected_status == 500:
        device._client.publish.assert_called_once()
    else:
        device._client.publish.assert_not_called()
