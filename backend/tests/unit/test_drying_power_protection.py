from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.app.services.bambu_mqtt import BambuMQTTClient
from backend.app.services.drying_telemetry import DryingTelemetry, printer_has_active_drying
from backend.app.services.smart_plug_manager import SmartPlugManager


@pytest.mark.parametrize("connection_reset", [False, True])
def test_lost_or_aborted_countdown_does_not_schedule_auto_off(connection_reset):
    events = []
    client = BambuMQTTClient("192.0.2.1", "TEST-DRY", "fixture", on_drying_complete=events.append)
    client._handle_ams_data({"ams": [{"id": "0", "dry_time": 60, "tray": []}]})
    if connection_reset:
        client.state.drying_telemetry = DryingTelemetry()

    client._handle_ams_data({"ams": [{"id": "0", "dry_time": 0, "tray": []}]})
    assert events == []

    client._handle_ams_data({"ams": [{"id": "0", "dry_time": 2, "tray": []}]})
    client._handle_ams_data({"ams": [{"id": "0", "dry_time": 0, "tray": []}]})
    assert events == [0]


async def test_auto_off_waits_for_the_last_active_ams_and_then_for_the_configured_delay(monkeypatch):
    from backend.app.services import smart_plug_manager as manager_module

    state = SimpleNamespace(
        raw_data={"ams": [{"id": "0", "dry_time": 1}, {"id": "1", "dry_time": 2}]},
        drying_telemetry=DryingTelemetry(),
    )
    sleep = AsyncMock(side_effect=lambda seconds: on_wait(seconds))

    def on_wait(seconds):
        if seconds == 30:
            for unit in state.raw_data["ams"]:
                if unit["dry_time"]:
                    unit["dry_time"] -= 1
        else:
            assert not printer_has_active_drying(state)

    monkeypatch.setattr(manager_module.printer_manager, "get_status", lambda _id: state)
    monkeypatch.setattr(manager_module.asyncio, "sleep", sleep)
    await SmartPlugManager._wait_for_drying(1, 60)
    assert [call.args[0] for call in sleep.call_args_list] == [30, 30, 60]


def test_parked_timer_does_not_keep_power_on_after_fresh_evidence():
    state = SimpleNamespace(
        raw_data={"ams": [{"id": "0", "dry_time": "17"}]},
        drying_telemetry=DryingTelemetry(parked_countdowns={0}),
    )
    assert not printer_has_active_drying(state)


def test_explicit_stop_near_the_end_is_not_auto_off(monkeypatch):
    from unittest.mock import Mock

    import paho.mqtt.client as mqtt

    events = []
    client = BambuMQTTClient("192.0.2.1", "TEST-DRY", "fixture", on_drying_complete=events.append)
    publisher = Mock()
    publisher.publish.return_value.rc = mqtt.MQTT_ERR_SUCCESS
    monkeypatch.setattr(client, "_client", publisher)
    client._handle_ams_data({"ams": [{"id": "0", "dry_time": 2, "tray": []}]})

    assert client.send_drying_command(0, 0, 0, mode=0)
    client._handle_ams_data({"ams": [{"id": "0", "dry_time": 0, "tray": []}]})
    assert events == []
