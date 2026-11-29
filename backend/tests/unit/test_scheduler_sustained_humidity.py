"""Passive ambient streaks use real scheduler dispatch and never own manual dries."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.models.print_queue import PrintQueueItem
from backend.app.services.ambient_humidity import observe_ams_humidity
from backend.app.services.bambu_mqtt import PrinterState
from backend.app.services.print_scheduler import PrintScheduler


def unit(ams_id=0, humidity=75, **extra):
    return {
        "id": ams_id,
        "module_type": "n3f",
        "dry_time": 0,
        "humidity_raw": humidity,
        "tray": [{"tray_type": "PLA"}],
        "dry_sf_reason": [],
        **extra,
    }


@pytest.fixture
def rig():
    now = [1000.0]
    with patch("time.monotonic", side_effect=lambda: now[0]):
        scheduler = PrintScheduler()
    scheduler._is_printer_idle = MagicMock(return_value=True)
    settings = {"ambient_drying_enabled": "true", "ambient_drying_sustained_minutes": "2", "ams_humidity_fair": "60"}
    states = {1: PrinterState(raw_data={"ams": [unit()]}, firmware_version="01.03.00.00")}
    excluded = set()
    db = AsyncMock()
    db.scalar.return_value = None

    async def execute(stmt):
        result = MagicMock()
        keys = list(stmt.compile().params.values())
        if "FROM settings" in str(stmt):
            value = settings.get(keys[0])
            result.scalar_one_or_none.return_value = None if value is None else SimpleNamespace(value=value)
        elif "drying_schedule_runs" in str(stmt):
            result.scalars.return_value.all.return_value = [1] if db.scalar.return_value else []
        else:
            result.scalars.return_value = [SimpleNamespace(id=pid) for pid in states if pid not in excluded]
        return result

    db.execute.side_effect = execute
    with (
        patch("backend.app.services.print_scheduler.printer_manager") as manager,
        patch("backend.app.services.print_scheduler.time.monotonic", side_effect=lambda: now[0]),
        patch("backend.app.services.print_scheduler.async_session") as session,
    ):
        manager.get_status.side_effect = states.get
        manager.is_connected.return_value = True
        manager.get_model.return_value = "H2D"
        manager.send_drying_command.return_value = True
        session.return_value.__aenter__.return_value = db
        yield SimpleNamespace(
            scheduler=scheduler, settings=settings, states=states, now=now, db=db, manager=manager, excluded=excluded
        )


async def tick(rig, seconds=0, queue=(), busy=()):
    rig.now[0] += seconds
    if getattr(rig, "refresh", True):
        for state in rig.states.values():
            observe_ams_humidity(state, state.raw_data.get("ams", []))
    await rig.scheduler._check_auto_drying(rig.db, list(queue), set(busy))


@pytest.mark.asyncio
async def test_short_spike_waits_without_claiming_drying(rig):
    await tick(rig)
    await tick(rig, 30)
    rig.states[1].raw_data["ams"][0]["humidity_raw"] = 60
    await tick(rig, 30)
    rig.manager.send_drying_command.assert_not_called()
    assert rig.scheduler._drying_in_progress == {}


@pytest.mark.asyncio
async def test_sustained_high_starts_at_duration_and_spends_streak(rig):
    await tick(rig)
    await tick(rig, 60)
    rig.manager.send_drying_command.assert_not_called()
    await tick(rig, 60)
    rig.manager.send_drying_command.assert_called_once_with(1, 0, 45, 12, mode=1, filament="PLA")
    assert rig.scheduler._ambient_humidity.streaks == {}
    rig.manager.send_drying_command.reset_mock()
    await tick(rig, 30)
    rig.manager.send_drying_command.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("configured", [None, "0"])
async def test_default_zero_starts_immediately(rig, configured):
    rig.settings["ambient_drying_sustained_minutes"] = configured
    await tick(rig)
    rig.manager.send_drying_command.assert_called_once_with(1, 0, 45, 12, mode=1, filament="PLA")


@pytest.mark.asyncio
async def test_per_printer_and_ams_independence(rig):
    rig.states[1].raw_data["ams"].append(unit(1, humidity=40))
    rig.states[2] = PrinterState(raw_data={"ams": [unit()]}, firmware_version="01.03.00.00")
    await tick(rig)
    rig.states[1].raw_data["ams"][1]["humidity_raw"] = 75
    rig.states[2].raw_data["ams"][0]["humidity_raw"] = 40
    await tick(rig, 60)
    await tick(rig, 60)
    assert rig.manager.send_drying_command.call_args_list == [((1, 0, 45, 12), {"mode": 1, "filament": "PLA"})]
    await tick(rig, 60)
    assert rig.manager.send_drying_command.call_args.args[:2] == (1, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["low", "threshold", "tray", "disable", "disconnect", "missing_long", "stale"])
async def test_broken_continuity_requires_fresh_duration(rig, change):
    await tick(rig)
    await tick(rig, 60)
    ams = rig.states[1].raw_data["ams"][0]
    if change == "low":
        ams["humidity_raw"] = 60
    elif change == "threshold":
        rig.settings["ams_humidity_fair"] = "70"
    elif change == "tray":
        ams["tray"] = [{"tray_type": "PETG"}]
    elif change == "disable":
        rig.settings["ambient_drying_enabled"] = "false"
    elif change == "disconnect":
        rig.manager.is_connected.return_value = False
    elif change == "missing_long":
        ams.pop("humidity_raw")
    await tick(rig, 121 if change == "stale" else 30)
    ams["humidity_raw"] = 75
    rig.settings["ambient_drying_enabled"] = "true"
    rig.manager.is_connected.return_value = True
    await tick(rig, 121 if change == "missing_long" else 30)
    rig.manager.send_drying_command.assert_not_called()
    await tick(rig, 60)
    await tick(rig, 60)
    assert rig.manager.send_drying_command.call_count >= 1


@pytest.mark.asyncio
async def test_missing_reading_is_not_low_but_cannot_start(rig):
    await tick(rig)
    await tick(rig, 60)
    ams = rig.states[1].raw_data["ams"][0]
    ams.pop("humidity_raw")
    await tick(rig, 60)
    rig.manager.send_drying_command.assert_not_called()
    ams["humidity_raw"] = 75
    await tick(rig, 30)
    rig.manager.send_drying_command.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["queue", "print"])
async def test_queue_and_print_only_are_exempt(rig, mode):
    if mode == "queue":
        rig.settings.update(queue_drying_enabled="true", ambient_drying_enabled="true")
        scheduled = SimpleNamespace(
            printer_id=1, scheduled_time=datetime.now(timezone.utc) + timedelta(hours=1), manual_start=False
        )
        await tick(rig, queue=[scheduled])
        rig.manager.send_drying_command.assert_called_once_with(1, 0, 45, 12, mode=1, filament="PLA")
    else:
        rig.settings.update(queue_drying_enabled="false", ambient_drying_enabled="false", print_drying_enabled="true")
        await tick(rig, busy=[1])
        rig.manager.send_drying_command.assert_called_once_with(1, 0, 40, 12, mode=1, filament="PLA")
    assert rig.scheduler._drying_owned_ams == {}
    assert (1, 0) in rig.scheduler._drying_pending


@pytest.mark.asyncio
@pytest.mark.parametrize("denial", ["reservation", "plate", "busy", "power", "firmware", "model", "block"])
async def test_elapsed_streak_cannot_bypass_safety(rig, denial):
    if denial == "reservation":
        rig.db.scalar.return_value = 1
        rig.db.scalars.return_value.all.return_value = [1]
    elif denial == "plate":
        rig.scheduler._is_printer_idle.return_value = False
    elif denial == "power":
        rig.states[1].raw_data["ams"][0]["dry_sf_reason"] = [1]
    elif denial == "firmware":
        rig.settings["print_drying_enabled"] = "true"
        rig.states[1].firmware_version = "01.00.00.00"
    elif denial == "model":
        rig.manager.get_model.return_value = "A1"
    elif denial == "block":
        rig.settings["queue_drying_block"] = "true"
    pending = [SimpleNamespace(printer_id=1, scheduled_time=None, manual_start=True)] if denial == "block" else []
    busy = [1] if denial in {"busy", "firmware"} else []
    await tick(rig, queue=pending, busy=busy)
    await tick(rig, 60, queue=pending, busy=busy)
    await tick(rig, 60, queue=pending, busy=busy)
    rig.manager.send_drying_command.assert_not_called()
    assert rig.scheduler._drying_in_progress == {}


@pytest.mark.asyncio
async def test_manual_cycle_never_becomes_owned_or_stopped(rig):
    rig.states[1].raw_data["ams"][0]["dry_time"] = 100
    await tick(rig)
    assert rig.scheduler._drying_in_progress == {}
    rig.settings["ambient_drying_enabled"] = "false"
    await tick(rig)
    rig.manager.send_drying_command.assert_not_called()


@pytest.mark.asyncio
async def test_stop_only_explicitly_owned_ams_and_cleans_streak(rig):
    # Exercise the helper's explicit-authority contract; publication never creates it.
    rig.states[1].raw_data["ams"].append(unit(1, dry_time=100))
    rig.states[1].raw_data["ams"][0]["dry_time"] = 100
    rig.scheduler._drying_in_progress[1] = rig.now[0]
    rig.scheduler._drying_owned_ams[1] = {0}
    rig.manager.send_drying_command.reset_mock()
    await rig.scheduler._stop_drying(1)
    rig.manager.send_drying_command.assert_called_once_with(1, 0, 0, 0, mode=0)
    assert rig.scheduler._ambient_humidity.streaks == {}
    assert rig.scheduler._drying_owned_ams == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("removal", ["printer", "ams", "running"])
async def test_cleanup_observation_on_disappearance_or_running_cycle(rig, removal):
    await tick(rig)
    assert rig.scheduler._ambient_humidity.streaks
    if removal == "printer":
        rig.states.clear()
    elif removal == "ams":
        rig.states[1].raw_data["ams"] = []
    else:
        rig.states[1].raw_data["ams"][0]["dry_time"] = 100
    await tick(rig, 30)
    assert rig.scheduler._ambient_humidity.streaks == {}


@pytest.mark.asyncio
async def test_ambient_midprint_waits_and_keeps_temperature_cap(rig):
    rig.settings["print_drying_enabled"] = "true"
    await tick(rig, busy=[1])
    await tick(rig, 60, busy=[1])
    rig.manager.send_drying_command.assert_not_called()
    await tick(rig, 60, busy=[1])
    rig.manager.send_drying_command.assert_called_once_with(1, 0, 40, 12, mode=1, filament="PLA")


@pytest.mark.asyncio
async def test_interval_scaled_gap_and_exact_boundary(rig):
    rig.scheduler._check_interval = 45
    rig.settings["ambient_drying_sustained_minutes"] = "4"
    await tick(rig)
    await tick(rig, 180)  # Exactly four intervals retains continuity.
    rig.manager.send_drying_command.assert_not_called()
    await tick(rig, 60)
    rig.manager.send_drying_command.assert_called_once()


@pytest.mark.asyncio
async def test_failed_start_keeps_passive_streak_and_does_not_claim(rig):
    rig.manager.send_drying_command.return_value = False
    await tick(rig)
    await tick(rig, 60)
    await tick(rig, 60)
    assert rig.scheduler._drying_in_progress == {}
    assert rig.scheduler._drying_owned_ams == {}
    assert rig.scheduler._ambient_humidity.streaks
    rig.manager.send_drying_command.return_value = True
    await tick(rig, 30)
    assert rig.scheduler._drying_owned_ams == {}
    assert (1, 0) in rig.scheduler._drying_pending
    assert rig.scheduler._ambient_humidity.streaks == {}


@pytest.mark.asyncio
async def test_running_cycle_spends_wait_and_low_humidity_does_not_stop(rig):
    await tick(rig)
    await tick(rig, 60)
    await tick(rig, 60)
    ams = rig.states[1].raw_data["ams"][0]
    ams.update(dry_time=100, humidity_raw=20)
    rig.manager.send_drying_command.reset_mock()
    await tick(rig, 60)
    rig.manager.send_drying_command.assert_not_called()
    assert rig.scheduler._drying_owned_ams == {}
    assert rig.scheduler._drying_pending == {}
    assert rig.scheduler._ambient_humidity.streaks == {}
    ams["dry_time"] = 0
    await tick(rig, 30)
    assert rig.scheduler._drying_owned_ams == {}
    assert rig.scheduler._drying_in_progress == {}


@pytest.mark.asyncio
async def test_reserved_printer_is_skipped_before_passive_observation(rig):
    rig.db.scalar.return_value = 1
    await tick(rig)
    assert rig.scheduler._ambient_humidity.streaks == {}
    rig.manager.get_status.assert_not_called()


@pytest.mark.asyncio
async def test_scheduler_stop_resets_passive_wait(rig):
    await tick(rig)
    rig.scheduler.stop()
    assert rig.scheduler._ambient_humidity.streaks == {}


@pytest.mark.asyncio
async def test_inactive_printer_cleans_ownership_without_command(rig):
    rig.settings["ambient_drying_sustained_minutes"] = "0"
    await tick(rig)
    rig.states[1].raw_data["ams"][0]["dry_time"] = 100
    rig.excluded.add(1)
    rig.manager.send_drying_command.reset_mock()
    await tick(rig, 30)
    assert rig.scheduler._drying_owned_ams == {}
    assert rig.scheduler._drying_in_progress == {}
    rig.manager.send_drying_command.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("midprint", [False, True])
async def test_disabled_queue_mode_keeps_ambient_wait_for_scheduled_printer(rig, midprint):
    """O07-R1: a scheduled item cannot enable a disabled queue-drying exemption."""
    rig.settings.update(
        queue_drying_enabled="false",
        ambient_drying_enabled="true",
        ambient_drying_sustained_minutes="15",
        print_drying_enabled="true" if midprint else "false",
    )
    scheduled = SimpleNamespace(
        printer_id=1, scheduled_time=datetime.now(timezone.utc) + timedelta(hours=1), manual_start=False
    )
    busy = [1] if midprint else []
    await tick(rig, queue=[scheduled], busy=busy)
    rig.manager.send_drying_command.assert_not_called()
    assert rig.scheduler._drying_in_progress == {}
    assert rig.scheduler._drying_owned_ams == {}
    for _ in range(14):
        await tick(rig, 60, queue=[scheduled], busy=busy)
        rig.manager.send_drying_command.assert_not_called()
    await tick(rig, 60, queue=[scheduled], busy=busy)
    rig.manager.send_drying_command.assert_called_once_with(1, 0, 40 if midprint else 45, 12, mode=1, filament="PLA")


@pytest.mark.asyncio
async def test_print_only_mode_does_not_dry_idle_printer_with_scheduled_item(rig):
    """O07-R2: print-only opt-in cannot start idle queue drying."""
    rig.settings.update(queue_drying_enabled="false", ambient_drying_enabled="false", print_drying_enabled="true")
    scheduled = SimpleNamespace(
        printer_id=1, scheduled_time=datetime.now(timezone.utc) + timedelta(hours=1), manual_start=False
    )
    await tick(rig, queue=[scheduled])
    rig.manager.send_drying_command.assert_not_called()
    assert rig.scheduler._drying_in_progress == {}
    assert rig.scheduler._drying_owned_ams == {}


@pytest.fixture
def mqtt_rig(rig):
    """Exercise production MQTT merging and publication with transport mocked."""
    from backend.app.services.bambu_mqtt import BambuMQTTClient

    client = BambuMQTTClient("192.0.2.1", "O07-TEST", "12345678", firmware_version="01.03.00.00")
    client._client = MagicMock()
    client._client.publish.return_value.rc = 0
    rig.states[1] = client.state
    rig.manager.send_drying_command.side_effect = lambda pid, *args, **kwargs: client.send_drying_command(
        *args, **kwargs
    )
    rig.refresh = False
    rig.client = client
    client._handle_ams_data({"ams": [unit()]})
    return rig


@pytest.mark.asyncio
async def test_mqtt_temperature_partials_cannot_manufacture_sustained_humidity(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "3"
    await tick(rig)
    for _ in range(6):
        rig.now[0] += 30
        rig.client._handle_ams_data({"ams": [{"id": 0, "temp": 30}]})
        await tick(rig)
    assert rig.states[1].raw_data["ams"][0]["humidity_raw"] == 75
    rig.manager.send_drying_command.assert_not_called()
    assert rig.scheduler._ambient_humidity.streaks == {}


@pytest.mark.asyncio
async def test_mqtt_fresh_samples_after_stale_gap_restart_full_wait(mqtt_rig):
    rig = mqtt_rig
    await tick(rig)
    rig.now[0] += 121
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    for _ in range(2):
        rig.now[0] += 60
        rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
        await tick(rig)
    rig.manager.send_drying_command.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", [None, "bad", True, -1, 101, 75.5])
async def test_mqtt_invalid_sensor_field_is_no_observation(mqtt_rig, invalid):
    rig = mqtt_rig
    await tick(rig)
    rig.now[0] += 60
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    last_valid = rig.scheduler._ambient_humidity.streaks[(1, 0)].last_observation
    rig.now[0] += 60
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": invalid}]})
    await tick(rig)
    rig.manager.send_drying_command.assert_not_called()
    assert rig.scheduler._ambient_humidity.streaks[(1, 0)].last_observation == last_valid
    assert rig.states[1].drying_telemetry.humidity[0].observed_at is None


@pytest.mark.asyncio
async def test_mqtt_fresh_fallback_sensor_overrides_cached_raw_sensor(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "0"
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 20}]})
    await tick(rig)
    rig.now[0] += 30
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity": 75}]})
    await tick(rig)
    assert rig.states[1].raw_data["ams"][0]["humidity_raw"] == 20
    rig.manager.send_drying_command.assert_called_once()


@pytest.mark.asyncio
async def test_mqtt_low_fallback_clears_streak_despite_cached_high_raw(mqtt_rig):
    rig = mqtt_rig
    await tick(rig)
    rig.now[0] += 60
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity": 40}]})
    await tick(rig)
    assert rig.states[1].raw_data["ams"][0]["humidity_raw"] == 75
    assert rig.scheduler._ambient_humidity.streaks == {}
    rig.manager.send_drying_command.assert_not_called()


@pytest.mark.asyncio
async def test_mqtt_other_ams_samples_do_not_refresh_target(mqtt_rig):
    rig = mqtt_rig
    await tick(rig)
    rig.client._handle_ams_data({"ams": [unit(1)]})
    for _ in range(4):
        rig.now[0] += 60
        rig.client._handle_ams_data({"ams": [{"id": 1, "humidity_raw": 75}]})
        await tick(rig)
    assert all(call.args[1] == 1 for call in rig.manager.send_drying_command.call_args_list)
    assert rig.manager.send_drying_command.call_count == 1
    assert (1, 0) not in rig.scheduler._ambient_humidity.streaks


@pytest.mark.asyncio
@pytest.mark.parametrize("reset", ["reconnect", "inventory"])
async def test_mqtt_generation_change_between_ticks_restarts_streak(mqtt_rig, reset):
    rig = mqtt_rig
    await tick(rig)
    old = rig.states[1].drying_telemetry.humidity[0]
    rig.now[0] += 60
    if reset == "reconnect":
        rig.client._last_message_time = 0
        rig.client._on_disconnect(rig.client._client, None, rc=1)
        rig.client._client.subscribe.return_value = (0, 1)
        rig.client._on_connect(rig.client._client, None, {}, 0)
    else:
        rig.client._handle_version_info({"module": [{"name": "n3f/0", "sw_ver": "05.00.23.23"}]})
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    sample = rig.states[1].drying_telemetry.humidity[0]
    assert sample.sequence == old.sequence == 1
    assert sample.generation is not old.generation
    await tick(rig)
    for _ in range(2):
        rig.now[0] += 60
        rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
        await tick(rig)
    rig.manager.send_drying_command.assert_called_once()


@pytest.mark.asyncio
async def test_mqtt_zero_wait_retries_after_reservation_without_new_sample(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "0"
    rig.db.scalar.return_value = 1
    await tick(rig)
    rig.manager.send_drying_command.assert_not_called()
    rig.db.scalar.return_value = None
    await tick(rig, 30)
    rig.manager.send_drying_command.assert_called_once()


@pytest.mark.asyncio
async def test_zero_wait_retains_legacy_cached_start_without_observation_metadata(rig):
    rig.settings["ambient_drying_sustained_minutes"] = "0"
    rig.refresh = False
    await tick(rig)
    rig.manager.send_drying_command.assert_called_once()


@pytest.mark.asyncio
async def test_mqtt_low_sample_between_scheduler_polls_breaks_continuity(mqtt_rig):
    rig = mqtt_rig
    await tick(rig)
    rig.now[0] += 60
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 40}]})
    rig.now[0] += 30
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    rig.now[0] += 30
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    rig.manager.send_drying_command.assert_not_called()


@pytest.mark.asyncio
async def test_mqtt_unconsumed_history_overflow_restarts_streak(mqtt_rig):
    rig = mqtt_rig
    await tick(rig)
    rig.now[0] += 60
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 40}]})
    rig.now[0] += 60
    for _ in range(257):
        rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    assert len(rig.states[1].drying_telemetry.humidity[0].history) == 256
    await tick(rig)
    rig.manager.send_drying_command.assert_not_called()
    assert rig.scheduler._ambient_humidity.streaks[(1, 0)].since == rig.now[0]
    for _ in range(2):
        rig.now[0] += 60
        rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
        await tick(rig)
    rig.manager.send_drying_command.assert_called_once()


@pytest.mark.asyncio
async def test_mqtt_continuous_fresh_samples_bridge_long_scheduler_poll(mqtt_rig):
    rig = mqtt_rig
    await tick(rig)
    for _ in range(4):
        rig.now[0] += 60
        rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    rig.manager.send_drying_command.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["threshold", "tray", "duration", "disable", "stop", "running", "restart"])
async def test_mqtt_old_unconsumed_sample_cannot_credit_changed_criteria(mqtt_rig, change):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "2" if change == "duration" else "1"
    await tick(rig)
    rig.now[0] += 30
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    rig.now[0] += 50
    if change == "threshold":
        rig.settings["ams_humidity_fair"] = "70"
    elif change == "duration":
        rig.settings["ambient_drying_sustained_minutes"] = "1"
    elif change == "disable":
        rig.settings["ambient_drying_enabled"] = "false"
        await tick(rig)
        rig.settings["ambient_drying_enabled"] = "true"
    elif change == "stop":
        rig.scheduler.stop()
    elif change == "restart":
        rig.scheduler = PrintScheduler()
        rig.scheduler._is_printer_idle = MagicMock(return_value=True)
    elif change == "running":
        rig.client._handle_ams_data({"ams": [{"id": 0, "dry_time": 90}]})
        await tick(rig)
        rig.client._handle_ams_data({"ams": [{"id": 0, "dry_time": 0}]})
    else:
        rig.client._handle_ams_data({"ams": [{"id": 0, "tray": [{"id": "0", "tray_type": "PETG"}]}]})
    await tick(rig)
    rig.manager.send_drying_command.assert_not_called()
    rig.now[0] += 10
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    rig.manager.send_drying_command.assert_not_called()
    rig.now[0] += 50
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    rig.manager.send_drying_command.assert_not_called()
    rig.now[0] += 10
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    rig.manager.send_drying_command.assert_called_once()


@pytest.mark.asyncio
async def test_mqtt_new_ams_sample_while_disabled_cannot_credit_reenabled_wait(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "1"
    await tick(rig)
    rig.now[0] += 20
    rig.settings["ambient_drying_enabled"] = "false"
    await tick(rig)
    rig.now[0] += 10
    rig.client._handle_ams_data({"ams": [unit(1)]})
    rig.now[0] += 50
    rig.settings["ambient_drying_enabled"] = "true"
    await tick(rig)
    for elapsed in (10, 50):
        rig.now[0] += elapsed
        rig.client._handle_ams_data({"ams": [{"id": 1, "humidity_raw": 75}]})
        await tick(rig)
        rig.manager.send_drying_command.assert_not_called()
    rig.now[0] += 10
    rig.client._handle_ams_data({"ams": [{"id": 1, "humidity_raw": 75}]})
    await tick(rig)
    assert rig.manager.send_drying_command.call_args.args[:2] == (1, 1)


@pytest.mark.asyncio
async def test_mqtt_post_startup_sample_before_first_tick_counts_actual_receipt(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "1"
    rig.now[0] += 5
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig, 25)
    assert rig.scheduler._ambient_humidity.streaks[(1, 0)].since == 1005
    rig.manager.send_drying_command.assert_not_called()
    rig.now[0] += 35
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    rig.manager.send_drying_command.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("transition", ["printer", "empty_registry", "ams", "empty_ams"])
async def test_mqtt_inventory_reentry_rejects_retained_pre_entry_receipts(mqtt_rig, transition):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "1"
    rig.now[0] += 5
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    retained = rig.states[1].raw_data["ams"]
    if transition == "empty_registry":
        rig.excluded.add(1)
    elif transition == "empty_ams":
        rig.states[1].raw_data["ams"] = []
    await tick(rig, 5)
    if transition in ("ams", "empty_ams"):
        # The observed AMS inventory disappears while its explicit MQTT history remains.
        rig.states[1].raw_data["ams"] = []
    else:
        rig.excluded.add(1)
    await tick(rig, 10)
    tracker = rig.scheduler._ambient_humidity
    assert (1, 0) not in tracker.streaks | tracker.samples | tracker.criteria | tracker.cutoffs
    if transition in ("printer", "empty_registry"):
        assert tracker.active_printers == set()
        assert tracker.printer_cutoffs == tracker.ams_members == {}
        assert tracker.printer_resumes == set()
    else:
        assert tracker.ams_members == {1: set()}
    if transition in ("ams", "empty_ams"):
        rig.states[1].raw_data["ams"] = retained
    else:
        rig.excluded.remove(1)
    await tick(rig, 30)
    rig.manager.send_drying_command.assert_not_called()
    assert (1, 0) not in tracker.streaks
    assert tracker.active_printers == {1}
    assert tracker.ams_members == {1: {0}}
    if transition in ("printer", "empty_registry"):
        assert tracker.printer_cutoffs == {1: 1050}
    floor = tracker.cutoffs[(1, 0)]
    for elapsed in (15, 45):
        rig.now[0] += elapsed
        rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
        await tick(rig)
        rig.manager.send_drying_command.assert_not_called()
        assert tracker.cutoffs[(1, 0)] == floor
    rig.now[0] += 15
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    rig.manager.send_drying_command.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("clear", ["reserved", "missing_state", "disconnected"])
async def test_mqtt_unseen_ams_after_printer_clear_uses_resume_receipt_floor(mqtt_rig, clear):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "1"
    await tick(rig)
    state = rig.states[1]
    rig.now[0] += 20
    if clear == "reserved":
        rig.db.scalar.return_value = 1
    elif clear == "missing_state":
        rig.manager.get_status.side_effect = lambda pid: None
    else:
        rig.manager.is_connected.return_value = False
    await tick(rig)
    rig.now[0] += 10
    rig.client._handle_ams_data({"ams": [unit(1)]})
    rig.now[0] += 20
    rig.db.scalar.return_value = None
    rig.manager.get_status.side_effect = rig.states.get
    rig.manager.is_connected.return_value = True
    # Keep the first AMS low so only the previously unseen unit can start.
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 40}]})
    await tick(rig)
    assert state.drying_telemetry.humidity[1].observed_at == 1030
    assert (1, 1) not in rig.scheduler._ambient_humidity.streaks
    for elapsed in (15, 45):
        rig.now[0] += elapsed
        rig.client._handle_ams_data({"ams": [{"id": 1, "humidity_raw": 75}]})
        await tick(rig)
        rig.manager.send_drying_command.assert_not_called()
    rig.now[0] += 15
    rig.client._handle_ams_data({"ams": [{"id": 1, "humidity_raw": 75}]})
    await tick(rig)
    rig.manager.send_drying_command.assert_called_once()
    assert rig.manager.send_drying_command.call_args.args[:2] == (1, 1)


@pytest.mark.asyncio
async def test_mqtt_other_material_threshold_change_preserves_unconsumed_low_history(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "1"
    await tick(rig)
    rig.now[0] += 30
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 40}]})
    rig.now[0] += 15
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    rig.settings["ams_humidity_thresholds"] = '{"PETG": 70}'
    await tick(rig, 5)
    assert rig.scheduler._ambient_humidity.streaks[(1, 0)].since == 1045
    rig.now[0] += 15
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    rig.manager.send_drying_command.assert_not_called()
    rig.now[0] += 40
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    rig.manager.send_drying_command.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("ack", [None, "fail", "success"])
async def test_mqtt_publication_and_ack_never_own_later_manual_cycle(mqtt_rig, ack):
    import json

    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "0"
    await tick(rig)
    wire = json.loads(rig.client._client.publish.call_args.args[1])["print"]
    assert wire["mode"] == 1
    if ack:
        rig.client._process_message(
            {"print": {"command": "ams_filament_drying", "sequence_id": wire["sequence_id"], "result": ack}}
        )
    rig.now[0] += 30
    rig.client._handle_ams_data({"ams": [{"id": 0, "dry_time": 90}]})
    rig.settings["ambient_drying_enabled"] = "false"
    rig.manager.send_drying_command.reset_mock()
    await tick(rig)
    rig.manager.send_drying_command.assert_not_called()
    assert rig.scheduler._drying_owned_ams == {}
    assert rig.scheduler._drying_in_progress == {}


@pytest.mark.asyncio
async def test_mqtt_uncertain_publication_is_unowned_and_not_repeated(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "0"
    await tick(rig)
    for _ in range(3):
        rig.now[0] += 30
        rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
        await tick(rig)
    assert rig.manager.send_drying_command.call_count == 1
    assert rig.scheduler._drying_owned_ams == {}
    await rig.scheduler._stop_drying(1)
    assert rig.manager.send_drying_command.call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("printer_state", ["IDLE", "PAUSE"])
async def test_mqtt_queue_manual_protection_uses_existing_idle_gate(mqtt_rig, printer_state):
    """Verify the explicitly selected queue behavior for unattributed drying."""
    from backend.app.services.queue_keep_warm import QueueKeepWarm

    rig = mqtt_rig
    rig.settings.update(ambient_drying_enabled="false", queue_drying_enabled="true", queue_drying_block="false")
    future = SimpleNamespace(
        printer_id=1, scheduled_time=datetime.now(timezone.utc) + timedelta(hours=1), manual_start=False
    )
    await tick(rig, queue=[future])
    rig.client._process_message({"print": {"gcode_state": printer_state, "ams": {"ams": [{"id": 0, "dry_time": 90}]}}})
    assert QueueKeepWarm.drying_reserved(rig.scheduler, rig.manager, 1)

    def publish(topic, body, **kwargs):
        import json

        if json.loads(body)["print"].get("mode") == 0:
            rig.client._update_state({"gcode_state": "IDLE"})
        return SimpleNamespace(rc=0)

    rig.client._client.publish.side_effect = publish
    rig.manager.send_drying_command.reset_mock()
    item = PrintQueueItem(
        id=77,
        printer_id=1,
        scheduled_time=None,
        manual_start=False,
        waiting_reason=None,
        archive_id=1,
        library_file_id=None,
        cleanup_library_after_dispatch=False,
        require_previous_success=False,
    )
    scheduler = rig.scheduler
    scheduler._is_printer_idle = PrintScheduler._is_printer_idle.__get__(scheduler)
    rig.manager.is_awaiting_plate_clear.return_value = False
    with (
        patch.object(scheduler, "_schedule_inventory_alerts"),
        patch.object(scheduler, "_pending_queue_items", AsyncMock(return_value=([item], False))),
        patch.object(scheduler, "_busy_printers_for_pass", AsyncMock(return_value=set())),
        patch("backend.app.services.print_scheduler.edited_since_loaded", AsyncMock(return_value=False)),
        patch.object(scheduler, "_block_on_unmatched_filament", AsyncMock(return_value=False)),
        patch.object(scheduler, "_ensure_ams_mapping", AsyncMock()),
        patch.object(scheduler, "_block_on_filament_deficit", AsyncMock(return_value=False)),
        patch.object(scheduler, "_refresh_keep_warm", AsyncMock()),
        patch.object(scheduler, "_launch_uploads") as launch,
        patch("backend.app.services.print_scheduler.ha_sensor_manager.blocked_printers", AsyncMock(return_value={})),
    ):
        dispatched = await scheduler.check_queue()
    print(
        f"O07 compatibility: state={printer_state}, stop_commands={rig.manager.send_drying_command.call_args_list}, dispatched={dispatched}, launches={launch.call_args_list}"
    )
    assert dispatched == (printer_state == "IDLE")
    rig.manager.send_drying_command.assert_not_called()


@pytest.mark.asyncio
async def test_mqtt_pending_timeout_retries_only_after_new_full_streak(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "0"
    await tick(rig)
    rig.settings["ambient_drying_sustained_minutes"] = "2"
    rig.now[0] += 121
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    assert rig.manager.send_drying_command.call_count == 1
    for _ in range(2):
        rig.now[0] += 60
        rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
        await tick(rig)
    assert rig.manager.send_drying_command.call_count == 2
    assert rig.scheduler._drying_owned_ams == {}


@pytest.mark.asyncio
async def test_scheduler_stop_discards_pending_without_live_stop_command(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "0"
    await tick(rig)
    assert rig.scheduler._drying_pending
    rig.manager.send_drying_command.reset_mock()
    rig.scheduler.stop()
    assert rig.scheduler._drying_pending == {}
    assert rig.scheduler._drying_owned_ams == {}
    rig.manager.send_drying_command.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("exit_mode", ["disabled", "queue_empty"])
@pytest.mark.parametrize("remaining", [0, 90])
async def test_mqtt_unconfirmed_cycle_exit_never_sends_stop(mqtt_rig, exit_mode, remaining):
    rig = mqtt_rig
    rig.settings.update(ambient_drying_enabled="false", queue_drying_enabled="true")
    future = SimpleNamespace(
        printer_id=1, scheduled_time=datetime.now(timezone.utc) + timedelta(hours=1), manual_start=False
    )
    await tick(rig, queue=[future])
    rig.client._handle_ams_data({"ams": [{"id": 0, "dry_time": remaining}]})
    if exit_mode == "disabled":
        rig.settings["queue_drying_enabled"] = "false"
    rig.manager.send_drying_command.reset_mock()
    await tick(rig, 30)
    rig.manager.send_drying_command.assert_not_called()
    assert rig.scheduler._drying_owned_ams == rig.scheduler._drying_in_progress == {}
    # Mode changes cannot cancel an already published command; guard until bounded expiry.
    assert (1, 0) in rig.scheduler._drying_pending
    await tick(rig, 90)
    assert rig.scheduler._drying_pending == {}
    rig.manager.send_drying_command.assert_not_called()


@pytest.mark.asyncio
async def test_mqtt_pending_duplicate_bound_uses_four_scheduler_intervals(mqtt_rig):
    rig = mqtt_rig
    rig.scheduler._check_interval = 45
    rig.settings["ambient_drying_sustained_minutes"] = "0"
    await tick(rig)
    await tick(rig, 179)
    assert rig.manager.send_drying_command.call_count == 1
    await tick(rig, 1)
    assert rig.manager.send_drying_command.call_count == 2
    assert rig.scheduler._drying_owned_ams == rig.scheduler._drying_in_progress == {}


@pytest.mark.asyncio
async def test_mqtt_pending_reconnect_retires_uncertainty_and_requires_fresh_wait(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "0"
    await tick(rig)
    old_generation = rig.scheduler._drying_pending[(1, 0)][1]
    rig.settings["ambient_drying_sustained_minutes"] = "1"
    rig.now[0] += 30
    rig.client._last_message_time = 0
    rig.client._on_disconnect(rig.client._client, None, rc=1)
    rig.client._client.subscribe.return_value = (0, 1)
    rig.client._on_connect(rig.client._client, None, {}, 0)
    assert rig.states[1].drying_telemetry is not old_generation
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    assert rig.scheduler._drying_pending == {}
    rig.now[0] += 30
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    assert rig.manager.send_drying_command.call_count == 1
    rig.now[0] += 30
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    assert rig.manager.send_drying_command.call_count == 2
    assert rig.scheduler._drying_owned_ams == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("disappears", ["printer", "ams"])
async def test_mqtt_pending_disappearance_cleans_identity_without_stop(mqtt_rig, disappears):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "0"
    await tick(rig)
    if disappears == "printer":
        rig.excluded.add(1)
    else:
        rig.states[1].raw_data["ams"] = []
    await tick(rig, 30)
    assert rig.scheduler._drying_pending == {}
    assert rig.scheduler._ambient_humidity.criteria == {}
    assert rig.manager.send_drying_command.call_count == 1


@pytest.mark.asyncio
async def test_mqtt_pending_is_per_ams_and_manual_report_has_no_stop_authority(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "0"
    rig.client._handle_ams_data({"ams": [unit(1), unit(2, dry_time=90)]})
    await tick(rig)
    assert [call.args[1] for call in rig.manager.send_drying_command.call_args_list] == [0, 1]
    assert set(rig.scheduler._drying_pending) == {(1, 0), (1, 1)}
    rig.client._handle_ams_data({"ams": [{"id": 0, "dry_time": 90}]})
    await tick(rig, 30)
    assert set(rig.scheduler._drying_pending) == {(1, 1)}
    await rig.scheduler._stop_drying(1)
    assert rig.scheduler._drying_pending == {}
    assert rig.manager.send_drying_command.call_count == 2
    assert rig.scheduler._drying_owned_ams == {}


@pytest.mark.asyncio
async def test_mqtt_pending_expiry_cannot_credit_unconsumed_pre_expiry_sample(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "1"
    rig.settings["queue_drying_enabled"] = "true"
    future = SimpleNamespace(
        printer_id=1, scheduled_time=datetime.now(timezone.utc) + timedelta(hours=1), manual_start=False
    )
    await tick(rig, queue=[future])  # Enabled queue starts without the ambient wait.
    rig.settings["queue_drying_enabled"] = "false"
    rig.now[0] += 119
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig, 1)
    assert rig.scheduler._drying_pending == {}
    assert rig.scheduler._ambient_humidity.streaks == {}
    for elapsed in (10, 50):
        rig.now[0] += elapsed
        rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
        await tick(rig)
        assert rig.manager.send_drying_command.call_count == 1
    rig.now[0] += 10
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    assert rig.manager.send_drying_command.call_count == 2
    assert rig.scheduler._drying_owned_ams == {}


@pytest.mark.asyncio
async def test_mqtt_publish_exception_never_grants_pending_or_stop_authority(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "0"
    rig.client._client.publish.side_effect = RuntimeError("mock transport unavailable")
    with pytest.raises(RuntimeError, match="mock transport unavailable"):
        await tick(rig)
    assert rig.scheduler._drying_pending == {}
    assert rig.scheduler._drying_owned_ams == rig.scheduler._drying_in_progress == {}
    rig.client._client.publish.side_effect = None
    await tick(rig, 30)
    assert rig.manager.send_drying_command.call_count == 2
    assert (1, 0) in rig.scheduler._drying_pending
    assert rig.scheduler._drying_owned_ams == {}


@pytest.mark.asyncio
async def test_scheduler_stop_preserves_existing_explicit_ams_authority(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "0"
    await tick(rig)
    # Deliberately seed pre-existing explicit authority; no publication creates this map.
    rig.scheduler._drying_in_progress[1] = rig.now[0]
    rig.scheduler._drying_owned_ams[1] = {0}
    rig.client._handle_ams_data({"ams": [{"id": 0, "dry_time": 90}, unit(1, dry_time=90)]})
    rig.manager.send_drying_command.reset_mock()
    rig.scheduler.stop()
    assert rig.scheduler._drying_pending == {}
    assert rig.scheduler._drying_in_progress == {1: rig.now[0]}
    assert rig.scheduler._drying_owned_ams == {1: {0}}
    rig.manager.send_drying_command.assert_not_called()
    await rig.scheduler._stop_drying(1)
    rig.manager.send_drying_command.assert_called_once_with(1, 0, 0, 0, mode=0)
    assert rig.scheduler._drying_owned_ams == {}


@pytest.mark.asyncio
async def test_mqtt_pending_window_begins_after_actual_publication(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "0"
    send = rig.manager.send_drying_command.side_effect

    def delayed_send(*args, **kwargs):
        rig.now[0] += 20  # Software operation delays before the real mocked MQTT publication.
        return send(*args, **kwargs)

    rig.manager.send_drying_command.side_effect = delayed_send
    await tick(rig)
    await tick(rig, 119)
    assert rig.manager.send_drying_command.call_count == 1
    await tick(rig, 1)
    assert rig.manager.send_drying_command.call_count == 2
    assert rig.scheduler._drying_owned_ams == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", [None, "bad", True, -1, 101, 75.5])
@pytest.mark.parametrize("minutes", [1, 2])
async def test_mqtt_invalid_then_high_between_polls_preserves_valid_receipt_continuity(mqtt_rig, invalid, minutes):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = str(minutes)
    await tick(rig)
    for pair in range(minutes):
        rig.now[0] += 30
        rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": invalid}]})
        rig.now[0] += 30
        rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
        await tick(rig)
        if pair + 1 < minutes:
            assert rig.scheduler._ambient_humidity.streaks[(1, 0)].since == 1000
            assert rig.scheduler._ambient_humidity.streaks[(1, 0)].last_observation == 1060
            rig.manager.send_drying_command.assert_not_called()
    rig.manager.send_drying_command.assert_called_once_with(1, 0, 45, 12, mode=1, filament="PLA")
    assert rig.scheduler._drying_owned_ams == {}


@pytest.mark.asyncio
async def test_mqtt_invalid_receipt_alone_never_makes_ready_or_refreshes_valid_time(mqtt_rig):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "1"
    await tick(rig)
    rig.now[0] += 60
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": None}]})
    await tick(rig)
    streak = rig.scheduler._ambient_humidity.streaks[(1, 0)]
    assert streak.since == streak.last_observation == 1000
    rig.manager.send_drying_command.assert_not_called()
    rig.now[0] += 1
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    rig.manager.send_drying_command.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("break_reason", ["low", "overflow", "gap"])
async def test_mqtt_invalid_history_keeps_true_continuity_breaks(mqtt_rig, break_reason):
    rig = mqtt_rig
    rig.settings["ambient_drying_sustained_minutes"] = "1"
    await tick(rig)
    rig.now[0] += 30
    for _ in range(257 if break_reason == "overflow" else 1):
        rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": None}]})
    if break_reason == "low":
        rig.now[0] += 15
        rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 40}]})
    rig.now[0] = 1121 if break_reason == "gap" else 1060
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    assert rig.scheduler._ambient_humidity.streaks[(1, 0)].since == rig.now[0]
    rig.manager.send_drying_command.assert_not_called()
    rig.now[0] += 60
    rig.client._handle_ams_data({"ams": [{"id": 0, "humidity_raw": 75}]})
    await tick(rig)
    rig.manager.send_drying_command.assert_called_once()
