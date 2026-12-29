"""Verify smart plug switching and publication across automation paths."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.api.routes import settings as settings_routes
from backend.app.core import database
from backend.app.models.smart_plug import SmartPlug
from backend.app.services import obico_actions, smart_plug_manager as plug_module
from backend.app.services.homeassistant import homeassistant_service
from backend.app.services.mqtt_relay import mqtt_relay
from backend.app.services.rest_smart_plug import rest_smart_plug_service


async def test_schedules_run_power_scripts_once_for_multiple_plugs(
    db_session, test_engine, printer_factory, smart_plug_factory, monkeypatch
):
    printer = await printer_factory()
    other = await printer_factory()
    schedules = {
        "printer_id": printer.id,
        "schedule_enabled": True,
        "schedule_on_time": "13:00",
        "schedule_off_time": "14:00",
    }
    first = await smart_plug_factory(name="Power 1", **schedules)
    second = await smart_plug_factory(name="Power 2", **schedules)
    accessory = await smart_plug_factory(name="Accessory", controls_printer_power=False, **schedules)
    on_script = await smart_plug_factory(
        printer_id=printer.id, plug_type="homeassistant", ha_entity_id="script.power_on", auto_off=False
    )
    off_script = await smart_plug_factory(
        printer_id=printer.id, plug_type="homeassistant", ha_entity_id="script.power_off", auto_on=False
    )
    await smart_plug_factory(
        printer_id=printer.id, plug_type="homeassistant", ha_entity_id="script.disabled", enabled=False
    )
    await smart_plug_factory(printer_id=other.id, plug_type="homeassistant", ha_entity_id="script.other")
    assert first.controls_printer_power and second.controls_printer_power

    monkeypatch.setattr(database, "async_session", async_sessionmaker(test_engine, expire_on_commit=False))
    clock = Mock()
    clock.now.return_value = datetime(2026, 11, 9, 13)
    monkeypatch.setattr(plug_module, "datetime", clock)
    monkeypatch.setattr(plug_module.printer_manager, "is_print_active", lambda _: False)
    monkeypatch.setattr(plug_module.printer_manager, "mark_printer_offline", Mock())
    monkeypatch.setattr(plug_module.printer_manager, "get_status", lambda _: None)
    manager = plug_module.SmartPlugManager()
    service = SimpleNamespace(turn_on=AsyncMock(return_value=True), turn_off=AsyncMock(return_value=True))
    monkeypatch.setattr(manager, "get_service_for_plug", AsyncMock(return_value=service))
    monkeypatch.setattr(mqtt_relay, "enabled", True)
    monkeypatch.setattr(mqtt_relay, "connected", True)
    publish = AsyncMock()
    monkeypatch.setattr(mqtt_relay, "on_smart_plug_state", publish)

    await manager._check_schedules()
    await manager._check_schedules()
    assert sorted(call.args[0].id for call in service.turn_on.await_args_list) == sorted(
        [first.id, second.id, accessory.id, on_script.id]
    )
    clock.now.return_value = datetime(2026, 11, 9, 14)
    await manager._check_schedules()
    assert sorted(call.args[0].id for call in service.turn_off.await_args_list) == sorted(
        [first.id, second.id, accessory.id]
    )
    assert service.turn_on.await_args.args[0].id == off_script.id
    assert [(call.kwargs["state"], call.kwargs["printer_name"]) for call in publish.await_args_list] == [
        *[("on", printer.name)] * 3,
        *[("off", printer.name)] * 3,
    ]


async def _schedule_manager(test_engine, clock, monkeypatch):
    monkeypatch.setattr(database, "async_session", async_sessionmaker(test_engine, expire_on_commit=False))
    monkeypatch.setattr(plug_module, "datetime", clock)
    monkeypatch.setattr(plug_module.printer_manager, "is_print_active", lambda _: False)
    monkeypatch.setattr(plug_module.printer_manager, "mark_printer_offline", Mock())
    monkeypatch.setattr(plug_module.printer_manager, "get_status", lambda _: None)
    manager = plug_module.SmartPlugManager()
    service = SimpleNamespace(turn_on=AsyncMock(return_value=True), turn_off=AsyncMock(return_value=True))
    monkeypatch.setattr(manager, "get_service_for_plug", AsyncMock(return_value=service))
    monkeypatch.setattr(manager, "on_plug_switched", AsyncMock())
    return manager, service


async def test_a_stalled_schedule_check_catches_up_every_minute(
    db_session, test_engine, printer_factory, smart_plug_factory, monkeypatch
):
    printer = await printer_factory()
    plug = await smart_plug_factory(
        printer_id=printer.id, schedule_enabled=True, schedule_on_time="13:01", schedule_off_time=None
    )
    clock = Mock()
    clock.now.return_value = datetime(2026, 11, 9, 13, 0, 50)
    manager, service = await _schedule_manager(test_engine, clock, monkeypatch)

    await manager._check_schedules()
    assert service.turn_on.await_count == 0

    # A slow plug request pushed the next check past the whole 13:01 minute.
    clock.now.return_value = datetime(2026, 11, 9, 13, 2, 20)
    await manager._check_schedules()

    assert [call.args[0].id for call in service.turn_on.await_args_list] == [plug.id]


async def test_a_long_standby_does_not_replay_missed_schedules(
    db_session, test_engine, printer_factory, smart_plug_factory, monkeypatch
):
    printer = await printer_factory()
    missed = await smart_plug_factory(
        name="Missed", printer_id=printer.id, schedule_enabled=True, schedule_on_time="13:00", schedule_off_time=None
    )
    due = await smart_plug_factory(
        name="Due", printer_id=printer.id, schedule_enabled=True, schedule_on_time="14:00", schedule_off_time=None
    )
    assert missed.id != due.id
    clock = Mock()
    clock.now.return_value = datetime(2026, 11, 9, 12, 0)
    manager, service = await _schedule_manager(test_engine, clock, monkeypatch)

    await manager._check_schedules()
    clock.now.return_value = datetime(2026, 11, 9, 14, 0)
    await manager._check_schedules()

    assert [call.args[0].id for call in service.turn_on.await_args_list] == [due.id]


async def test_a_switch_before_midnight_keeps_its_own_day(
    db_session, test_engine, printer_factory, smart_plug_factory, monkeypatch
):
    """A 23:59 minute caught up after midnight must not block the next 23:59."""
    printer = await printer_factory()
    plug = await smart_plug_factory(
        printer_id=printer.id, schedule_enabled=True, schedule_on_time="23:59", schedule_off_time=None
    )
    clock = Mock()
    clock.now.return_value = datetime(2026, 11, 9, 23, 58, 30)
    manager, service = await _schedule_manager(test_engine, clock, monkeypatch)

    await manager._check_schedules()
    assert service.turn_on.await_count == 0

    clock.now.return_value = datetime(2026, 11, 10, 0, 0, 20)
    await manager._check_schedules()
    assert [call.args[0].id for call in service.turn_on.await_args_list] == [plug.id]

    clock.now.return_value = datetime(2026, 11, 10, 23, 59, 10)
    await manager._check_schedules()
    assert [call.args[0].id for call in service.turn_on.await_args_list] == [plug.id, plug.id]


async def test_the_first_check_takes_only_its_own_minute(
    db_session, test_engine, printer_factory, smart_plug_factory, monkeypatch
):
    printer = await printer_factory()
    earlier = await smart_plug_factory(
        name="Earlier", printer_id=printer.id, schedule_enabled=True, schedule_on_time="12:59", schedule_off_time=None
    )
    current = await smart_plug_factory(
        name="Current", printer_id=printer.id, schedule_enabled=True, schedule_on_time="13:00", schedule_off_time=None
    )
    assert earlier.id != current.id
    clock = Mock()
    clock.now.return_value = datetime(2026, 11, 9, 13, 0)
    manager, service = await _schedule_manager(test_engine, clock, monkeypatch)

    await manager._check_schedules()

    assert [call.args[0].id for call in service.turn_on.await_args_list] == [current.id]


async def test_a_repeated_hour_in_autumn_switches_only_once(
    db_session, test_engine, printer_factory, smart_plug_factory, monkeypatch
):
    printer = await printer_factory()
    await smart_plug_factory(
        printer_id=printer.id, schedule_enabled=True, schedule_on_time="02:30", schedule_off_time=None
    )
    clock = Mock()
    clock.now.return_value = datetime(2026, 10, 25, 2, 30)
    manager, service = await _schedule_manager(test_engine, clock, monkeypatch)

    await manager._check_schedules()
    clock.now.return_value = datetime(2026, 10, 25, 2, 0)
    await manager._check_schedules()
    clock.now.return_value = datetime(2026, 10, 25, 2, 30)
    await manager._check_schedules()

    assert service.turn_on.await_count == 1


@pytest.fixture
def convert_to_mqtt_during_ha_setup(test_engine, monkeypatch):
    def install(plug_id):
        async def load_settings(_db):
            async with sessions() as writer:
                await writer.execute(update(SmartPlug).where(SmartPlug.id == plug_id).values(plug_type="mqtt"))
                await writer.commit()
            return {"ha_url": "http://homeassistant.test", "ha_token": "test-token"}

        monkeypatch.setattr(settings_routes, "get_homeassistant_settings", load_settings)
        return commands

    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    monkeypatch.setattr(database, "async_session", sessions)
    monkeypatch.setattr(obico_actions, "async_session", sessions)
    monkeypatch.setattr(homeassistant_service, "configure", Mock())
    commands = {action: AsyncMock(return_value=True) for action in ("turn_on", "turn_off", "toggle")}
    for action, command in commands.items():
        monkeypatch.setattr(homeassistant_service, action, command)
    return install


@pytest.mark.parametrize("test_engine", ["file"], indirect=True)
@pytest.mark.parametrize("path", ["schedule", "linked_script", "obico", "delayed", "temperature"])
async def test_automatic_switch_skips_plug_converted_to_mqtt_during_service_setup(
    path, db_session, printer_factory, smart_plug_factory, monkeypatch, convert_to_mqtt_during_ha_setup
):
    printer = await printer_factory()
    plug = await smart_plug_factory(
        printer_id=printer.id,
        plug_type="homeassistant",
        ha_entity_id="script.power_on" if path == "linked_script" else "switch.printer",
        schedule_enabled=path == "schedule",
        schedule_on_time="13:00",
    )
    commands = convert_to_mqtt_during_ha_setup(plug.id)
    clock = Mock()
    clock.now.return_value = datetime(2026, 11, 9, 13)
    monkeypatch.setattr(plug_module, "datetime", clock)
    monkeypatch.setattr(plug_module.printer_manager, "is_print_active", lambda _: False)
    monkeypatch.setattr(
        plug_module.printer_manager, "get_status", lambda _: SimpleNamespace(state="IDLE", temperatures={"nozzle": 20})
    )
    monkeypatch.setattr(plug_module.printer_manager, "get_cooldown_nozzle_temperature", lambda _: 20)
    monkeypatch.setattr(plug_module.printer_manager, "mark_printer_offline", Mock())
    manager = plug_module.smart_plug_manager
    pending_args = (plug.id, plug.plug_type, plug.ip_address, plug.ha_entity_id, None, None, printer.id)

    match path:
        case "schedule":
            await manager._check_schedules()
        case "linked_script":
            await manager._run_linked_scripts(printer.id, True, db_session)
        case "obico":
            await obico_actions._turn_off_linked_plugs(printer.id)
        case "delayed":
            await manager._delayed_off(*pending_args, delay_seconds=0)
        case "temperature":
            await manager._temp_based_off(*pending_args, temp_threshold=50, controls_printer_power=False)

    await db_session.refresh(plug)
    assert plug.plug_type == "mqtt"
    for command in commands.values():
        command.assert_not_awaited()


@pytest.mark.parametrize("test_engine", ["file"], indirect=True)
@pytest.mark.parametrize("action", ["on", "off", "toggle"])
async def test_manual_switch_rejects_plug_converted_to_mqtt_during_service_setup(
    action, async_client, smart_plug_factory, convert_to_mqtt_during_ha_setup
):
    plug = await smart_plug_factory(plug_type="homeassistant")
    commands = convert_to_mqtt_during_ha_setup(plug.id)

    response = await async_client.post(f"/api/v1/smart-plugs/{plug.id}/control", json={"action": action})

    assert response.status_code == 400, response.text
    assert "monitor-only" in response.json()["detail"]
    for command in commands.values():
        command.assert_not_awaited()


@pytest.mark.parametrize("test_engine", ["file"], indirect=True)
async def test_rest_toggle_rejects_plug_converted_to_mqtt_during_status_read(
    async_client, test_engine, smart_plug_factory, monkeypatch
):
    plug = await smart_plug_factory(
        plug_type="rest", rest_on_url="http://plug.test/on", rest_off_url="http://plug.test/off"
    )
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)

    async def read_status(_plug):
        async with sessions() as writer:
            await writer.execute(update(SmartPlug).where(SmartPlug.id == plug.id).values(plug_type="mqtt"))
            await writer.commit()
        return {"state": "OFF", "reachable": True}

    turn_on = AsyncMock(return_value=True)
    monkeypatch.setattr(rest_smart_plug_service, "get_status", read_status)
    monkeypatch.setattr(rest_smart_plug_service, "turn_on", turn_on)

    response = await async_client.post(f"/api/v1/smart-plugs/{plug.id}/control", json={"action": "toggle"})

    assert response.status_code == 400, response.text
    assert "monitor-only" in response.json()["detail"]
    turn_on.assert_not_awaited()


async def test_background_meter_reports_fresh_readings_and_alerts_once_per_crossing(
    db_session, printer_factory, smart_plug_factory, monkeypatch
):
    from datetime import timedelta, timezone

    from backend.app.services.mqtt_smart_plug import SmartPlugMQTTData
    from backend.app.services.notification_service import notification_service

    printer = await printer_factory()
    plug = await smart_plug_factory(
        name="Metered outlet",
        printer_id=printer.id,
        power_alert_enabled=True,
        power_alert_high=100,
        power_alert_low=20,
    )
    wireless = await smart_plug_factory(
        plug_type="mqtt", name="Wireless meter", power_alert_enabled=True, power_alert_high=100
    )
    now = datetime.now(timezone.utc)
    data = SmartPlugMQTTData(
        plug_id=wireless.id,
        power=200,
        energy=1.2,
        power_at=now - timedelta(minutes=10),
        energy_at=now,
        last_seen=now,
    )
    monkeypatch.setattr(mqtt_relay.smart_plug_service, "get_plug_data", lambda _: data)
    monkeypatch.setattr(mqtt_relay, "enabled", True)
    monkeypatch.setattr(mqtt_relay, "connected", True)
    publish, notify = AsyncMock(), AsyncMock()
    monkeypatch.setattr(mqtt_relay, "on_smart_plug_energy", publish)
    monkeypatch.setattr(notification_service, "on_printer_error", notify)
    energy = AsyncMock(side_effect=[{"power": power, "today": 0.8} for power in (121, 135, None, 13, 50, 127)])
    manager = plug_module.SmartPlugManager()
    monkeypatch.setattr(manager, "get_service_for_plug", AsyncMock(return_value=SimpleNamespace(get_energy=energy)))

    for _ in range(6):
        await manager._telemetry.poll(manager, db_session)
    assert energy.await_count == 6
    assert [call.args[2] for call in notify.await_args_list] == ["Power High", "Power Low", "Power High"]
    assert all(call.args[:2] == (printer.id, plug.name) for call in notify.await_args_list)
    await db_session.refresh(plug)
    assert plug.power_alert_last_triggered is not None
    assert [call.args[2:] for call in publish.await_args_list if call.args[0] == wireless.id] == [(None, 1.2, None)] * 6
