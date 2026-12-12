"""Exercise automatic power-off with decoded MQTT reports and a fake switch."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.app.services.bambu_mqtt import BambuMQTTClient
from backend.app.services.printer_manager import PrinterManager
from backend.app.services.smart_plug_manager import SmartPlugManager


@pytest.fixture
def cooldown(monkeypatch):
    printer = BambuMQTTClient("192.0.2.1", "FIXTURE01", "test", model="P2S")
    printer_store = PrinterManager()
    printer_store._clients[1] = printer
    monkeypatch.setattr("backend.app.services.smart_plug_manager.printer_manager", printer_store)

    db = AsyncMock()
    db.scalar.return_value = None
    session = MagicMock()
    session.return_value.__aenter__.return_value = db
    monkeypatch.setattr("backend.app.core.database.async_session", session)

    switch = AsyncMock()
    switch.turn_off.return_value = True
    manager = SmartPlugManager()
    manager.get_service_for_plug = AsyncMock(return_value=switch)
    manager._mark_auto_off_pending = AsyncMock()
    manager._mark_auto_off_executed = AsyncMock()
    manager._wait_for_drying = AsyncMock()
    return SimpleNamespace(printer=printer, manager=manager, switch=switch)


def report(printer, fields, *, retained=False):
    msg = SimpleNamespace(
        topic=printer.topic_subscribe,
        payload=json.dumps({"print": {"command": "push_status", **fields}}).encode(),
        retain=retained,
    )
    printer._on_message(None, None, msg)


async def try_cooldown(fixture):
    await fixture.manager._temp_based_off(1, "tasmota", "192.0.2.2", None, None, None, 1, 55)


@pytest.mark.parametrize(
    "case", ["offline", "reconnected", "retained", "missing-dual", "invalid-dual-fallback", "invalid", "boolean"]
)
async def test_cached_or_unverifiable_temperatures_keep_power_on(cooldown, monkeypatch, case):
    printer = cooldown.printer
    if case == "retained":
        report(printer, {"gcode_state": "IDLE", "nozzle_temper": 25}, retained=True)
    elif case in ("missing-dual", "invalid-dual-fallback"):
        printer.model = "H2D"
        fields: dict[str, object] = {"gcode_state": "IDLE", "nozzle_temper": 25}
        if case == "invalid-dual-fallback":
            fields["device"] = {"extruder": {"info": [{"temp": -100}, {"temp": 25}]}}
        report(printer, fields)
    else:
        report(printer, {"gcode_state": "IDLE", "nozzle_temper": 25})
        if case in ("invalid", "boolean"):
            report(printer, {"nozzle_temper": -100 if case == "invalid" else True})
        else:
            printer.state.connected = False
            if case == "reconnected":
                report(printer, {"gcode_state": "IDLE", "bed_temper": 40})
                assert printer.state.connected

    sleep = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr("backend.app.services.smart_plug_manager.asyncio.sleep", sleep)
    await try_cooldown(cooldown)
    sleep.assert_awaited_once_with(10)
    cooldown.switch.turn_off.assert_not_awaited()


async def test_valid_temperature_still_switches_off(cooldown):
    report(cooldown.printer, {"gcode_state": "IDLE", "nozzle_temper": 25})
    await try_cooldown(cooldown)
    cooldown.switch.turn_off.assert_awaited_once()
    cooldown.manager._mark_auto_off_executed.assert_awaited_once_with(1)


async def test_disconnect_while_entering_switch_interlock_holds_power(cooldown, monkeypatch):
    report(cooldown.printer, {"gcode_state": "IDLE", "nozzle_temper": 25})

    async def drying_reservation(*_args):
        cooldown.printer.state.connected = False
        return False

    monkeypatch.setattr("backend.app.services.smart_plug_manager.has_drying_reservation", drying_reservation)
    monkeypatch.setattr(
        "backend.app.services.smart_plug_manager.asyncio.sleep", AsyncMock(side_effect=asyncio.CancelledError)
    )
    await try_cooldown(cooldown)
    cooldown.switch.turn_off.assert_not_awaited()


async def test_partial_live_reports_do_not_refresh_thermal_age(cooldown, monkeypatch):
    clock = MagicMock(return_value=100)
    monkeypatch.setattr("backend.app.services.nozzle_cooldown_telemetry.monotonic", clock)
    printer = cooldown.printer
    report(printer, {"gcode_state": "IDLE", "nozzle_temper": 25})
    clock.return_value += BambuMQTTClient.STALE_TIMEOUT + 1
    report(printer, {"gcode_state": "IDLE", "bed_temper": 25})

    sleep = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr("backend.app.services.smart_plug_manager.asyncio.sleep", sleep)
    await try_cooldown(cooldown)
    sleep.assert_awaited_once_with(10)
    cooldown.switch.turn_off.assert_not_awaited()


async def test_dual_nozzle_waits_for_both_live_readings(cooldown, monkeypatch):
    printer = cooldown.printer
    printer.model = "H2D"
    report(
        printer,
        {"gcode_state": "IDLE", "device": {"extruder": {"info": [{"temp": 90}, {"temp": 30}]}}},
    )

    async def cool_second_nozzle(_seconds):
        cooldown.switch.turn_off.assert_not_awaited()
        report(printer, {"device": {"extruder": {"info": [{"temp": 38}, {"temp": 32}]}}})

    sleep = AsyncMock(side_effect=cool_second_nozzle)
    monkeypatch.setattr("backend.app.services.smart_plug_manager.asyncio.sleep", sleep)
    await try_cooldown(cooldown)
    sleep.assert_awaited_once_with(10)
    cooldown.switch.turn_off.assert_awaited_once()
