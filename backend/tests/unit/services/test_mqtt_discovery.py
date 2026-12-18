"""Home Assistant discovery format, templates and retained-message lifecycle."""

import json
from unittest.mock import AsyncMock, Mock

import pytest
from jinja2 import Environment, StrictUndefined
from paho.mqtt.client import MQTT_ERR_NO_CONN, MQTT_ERR_SUCCESS

from backend.app.services.bambu_state import HMSError, PrinterState
from backend.app.services.ha_entity_model import ams_device_config, printer_device_config
from backend.app.services.mqtt_discovery import validate_discovery_prefix
from backend.app.services.mqtt_relay import MQTTRelayService

SERIAL = "00M09ABC"
PRINTER_NODE = "printops_00m09abc"
PRINTER_CONFIG = f"homeassistant/device/{PRINTER_NODE}/config"
AMS_CONFIG = f"homeassistant/device/{PRINTER_NODE}_ams_128/config"
AVAILABILITY = f"printops/printers/{SERIAL}/availability"
STATUS = f"printops/printers/{SERIAL}/status"
SETTINGS = {"mqtt_enabled": True, "mqtt_broker": "broker.local", "ha_discovery_enabled": True}
AMS_UNIT = {
    "id": 128,
    "humidity": 12,
    "temp": 31.5,
    "dry_time": 45,
    "serial_number": "AMS01",
    "sw_ver": "01.02.00",
    "is_ams_ht": True,
    "trays": [{"id": 2, "type": "PLA", "color": "FF0000FF", "remain": 80, "brand": "Bambu", "name": "A00-Y2"}],
}
TEMPLATES = Environment(undefined=StrictUndefined)


def render(template, payload):
    return TEMPLATES.from_string(template).render(value_json=payload)


def ams_raw(unit):
    return {
        "id": str(unit["id"]),
        "humidity": "12",
        "temp": "31.5",
        "tray": [{"id": str(tray["id"]), "tray_type": tray["type"]} for tray in unit["trays"]],
    }


def messages(client, topic):
    return [call.args[1] for call in client.publish.call_args_list if call.args[0] == topic]


@pytest.fixture
def relay(monkeypatch):
    monkeypatch.setattr("backend.app.services.mqtt_relay.retire_paho_client", Mock())
    service = MQTTRelayService()
    service.STATUS_THROTTLE_SECONDS = 0

    async def connect(*args):
        service.client = Mock()
        service.client.publish.return_value = Mock(rc=MQTT_ERR_SUCCESS)
        service.client.publish.return_value.is_published.return_value = True
        service._on_connect(service.client, None, {}, 0)
        return True

    service._connect = AsyncMock(side_effect=connect)
    service._configure_smart_plug_service = AsyncMock()
    return service


@pytest.mark.parametrize(
    ("prefix", "topic", "valid"),
    [
        ("homeassistant", "printops", True),
        (" /homeassistant/ ", "printops", True),
        ("homeassistant/", "homeassistant", False),
        ("ha+", "printops", False),
        ("ha/#", "printops", False),
        ("ha\0", "printops", False),
        ("/", "printops", False),
    ],
)
def test_validate_prefix(prefix, topic, valid):
    assert (validate_discovery_prefix(prefix, topic) is None) == valid


def test_printer_device_config_structure_and_events():
    config = printer_device_config(
        topic_prefix="printops",
        serial=SERIAL,
        name="X1C",
        model="BL-P001",
        firmware="01.09.00.00",
        external_url="http://printops.local:8080",
    )
    assert config["device"] == {
        "identifiers": [PRINTER_NODE],
        "name": "X1C",
        "manufacturer": "Bambu Lab",
        "serial_number": SERIAL,
        "model": "BL-P001",
        "sw_version": "01.09.00.00",
        "configuration_url": "http://printops.local:8080",
    }
    assert config["origin"]["name"] == "PrintOps"
    components = config["components"]
    assert all(key == item["unique_id"] for key, item in components.items())
    assert {item["platform"] for item in components.values()} == {"sensor", "binary_sensor", "event"}

    state = components[f"{PRINTER_NODE}_state"]
    assert state["state_topic"] == STATUS
    assert state["availability_mode"] == "all"
    assert [source["topic"] for source in state["availability"]] == ["printops/status", AVAILABILITY]
    online = components[f"{PRINTER_NODE}_online"]
    assert online["state_topic"] == AVAILABILITY
    assert online["payload_off"] == render(online["value_template"], {"status": "offline"})
    assert [source["topic"] for source in online["availability"]] == ["printops/status"]

    events = [item for item in components.values() if item["platform"] == "event"]
    assert {item["state_topic"].split(f"printops/printers/{SERIAL}/")[1] for item in events} == {
        "print/started",
        "print/completed",
        "print/failed",
        "error",
        "filament/low",
    }
    for event in events:
        assert json.loads(render(event["value_template"], {"filename": "part.3mf"})) == {
            "event_type": event["event_types"][0],
            "filename": "part.3mf",
        }


def test_invalid_configuration_url_does_not_invalidate_device():
    config = printer_device_config(topic_prefix="printops", serial=SERIAL, name="X1C", external_url="invalid-url")
    assert "configuration_url" not in config["device"]


@pytest.mark.parametrize("unit_id", [0, 128])
def test_ams_templates_select_units_and_sparse_trays_by_id(unit_id):
    unit = {**AMS_UNIT, "id": unit_id}
    config = ams_device_config(topic_prefix="printops", printer_serial=SERIAL, printer_name="X1C", unit=unit)
    assert config["device"]["via_device"] == PRINTER_NODE
    assert config["device"]["model"] == "AMS HT"
    prefix = f"{PRINTER_NODE}_ams_{unit_id}"
    payload = {"ams": [{"id": 3, "humidity": 42, "trays": [{"id": 0, "type": "PETG"}]}, unit]}
    humidity = config["components"][f"{prefix}_humidity"]
    slot = config["components"][f"{prefix}_slot_2"]
    assert render(humidity["value_template"], payload) == "12"
    assert render(slot["value_template"], payload) == "PLA"
    assert render(slot["value_template"], {"ams": [{"id": unit_id, "trays": []}]}) == "empty"
    assert render(slot["value_template"], {}) == "empty"
    assert json.loads(render(slot["json_attributes_template"], payload)) == {
        "color": "FF0000FF",
        "remaining": 80,
        "brand": "Bambu",
        "name": "A00-Y2",
    }


@pytest.mark.asyncio
async def test_announce_and_replay_config_on_home_assistant_birth(relay):
    await relay.configure(SETTINGS)
    client = relay.client
    client.subscribe.assert_called_once_with("homeassistant/status")
    state = PrinterState(connected=True, firmware_version="1.0", raw_data={"ams": [ams_raw(AMS_UNIT)]})
    await relay.on_printer_status(1, state, "X1C", SERIAL)
    assert json.loads(messages(client, STATUS)[0])["ams"][0]["id"] == 128
    assert json.loads(messages(client, PRINTER_CONFIG)[0])["device"]["sw_version"] == "1.0"
    assert json.loads(messages(client, AMS_CONFIG)[0])["device"]["via_device"] == PRINTER_NODE
    assert json.loads(messages(client, AVAILABILITY)[0])["status"] == "online"

    client.publish.reset_mock()
    await relay.on_printer_status(1, state, "X1C", SERIAL)
    assert not messages(client, PRINTER_CONFIG)
    assert not messages(client, AMS_CONFIG)
    relay.discovery.handle_message("homeassistant/status", "online")
    assert messages(client, PRINTER_CONFIG)
    assert messages(client, AMS_CONFIG)
    assert all(call.kwargs["retain"] for call in client.publish.call_args_list)


@pytest.mark.asyncio
async def test_last_will_is_retained_before_connect_without_discovery(monkeypatch):
    relay = MQTTRelayService()
    relay.topic_prefix = "fixture/printops"
    client = Mock()
    monkeypatch.setattr("backend.app.services.mqtt_relay.mqtt.Client", Mock(return_value=client))
    monkeypatch.setattr("backend.app.services.mqtt_relay.asyncio.sleep", AsyncMock())

    assert not relay.discovery.enabled
    assert await relay._connect("fixture.invalid", 1883, "", "", False)
    topic, wire = client.will_set.call_args.args
    assert topic == "fixture/printops/status"
    assert json.loads(wire) == {"status": "offline", "timestamp": None}
    assert client.will_set.call_args.kwargs == {"qos": 1, "retain": True}
    methods = [call[0] for call in client.method_calls]
    assert methods.index("will_set") < methods.index("connect_async")


@pytest.mark.asyncio
async def test_status_tracks_connectivity_edges_inside_throttle_window(relay):
    await relay.configure(SETTINGS)
    relay.STATUS_THROTTLE_SECONDS = 60
    client = relay.client
    state = PrinterState(
        connected=True,
        door_open=True,
        active_extruder=1,
        tray_now=2,
        hms_errors=[HMSError(code="0123", attr=2, module=1, severity=2, description="Fixture condition")],
        raw_data={"ams": [ams_raw(AMS_UNIT)]},
    )
    await relay.on_printer_status(1, state, "Fixture", SERIAL)
    await relay.on_printer_status(1, state, "Fixture", SERIAL)  # Continuous telemetry remains throttled.
    state.connected = False
    await relay.on_printer_status(1, state, "Fixture", SERIAL)
    state.connected = True
    await relay.on_printer_status(1, state, "Fixture", SERIAL)

    online, offline, reconnected = [json.loads(payload) for payload in messages(client, STATUS)]
    assert [payload["connected"] for payload in (online, offline, reconnected)] == [True, False, True]
    assert all(call.kwargs["retain"] for call in client.publish.call_args_list if call.args[0] == STATUS)
    assert (online["door_open"], online["active_extruder"], online["tray_now"]) == (True, 1, 2)
    assert online["hms_errors"][0]["description"] == "Fixture condition"
    assert online["ams"][0]["trays"][0]["type"] == "PLA"
    assert (offline["door_open"], offline["active_extruder"], offline["tray_now"]) == (None, None, None)
    assert offline["hms_errors"] == []


@pytest.mark.asyncio
async def test_rejected_status_publish_does_not_consume_throttle(relay):
    await relay.configure({**SETTINGS, "ha_discovery_enabled": False})
    relay.STATUS_THROTTLE_SECONDS = 60
    client = relay.client
    state = PrinterState(connected=True)
    client.publish.return_value.rc = MQTT_ERR_NO_CONN
    await relay.on_printer_status(1, state, "Fixture", SERIAL)

    client.publish.return_value.rc = MQTT_ERR_SUCCESS
    await relay.on_printer_status(1, state, "Fixture", SERIAL)
    assert len(messages(client, STATUS)) == 2


@pytest.mark.asyncio
async def test_printer_loss_during_broker_outage_recovers_as_offline(relay):
    await relay.configure(SETTINGS)
    state = PrinterState(connected=True)
    await relay.on_printer_status(1, state, "X1C", SERIAL)
    client = relay.client

    relay.connected = False
    assert not await relay.on_printer_offline(1, "X1C", SERIAL)
    client.publish.reset_mock()
    relay._on_connect(client, None, {}, 0)
    assert json.loads(messages(client, AVAILABILITY)[-1])["status"] == "offline"
    assert messages(client, PRINTER_CONFIG)
    await relay.on_printer_status(1, state, "X1C", SERIAL)
    assert json.loads(messages(client, AVAILABILITY)[-1])["status"] == "online"


@pytest.mark.asyncio
async def test_removed_printer_retried_after_outage_and_failed_publish(relay):
    await relay.configure(SETTINGS)
    state = PrinterState(connected=True, raw_data={"ams": [ams_raw(AMS_UNIT)]})
    await relay.on_printer_status(1, state, "X1C", SERIAL)
    client = relay.client

    relay.connected = False
    relay.discovery.remove_printer(SERIAL)
    client.publish.reset_mock()
    client.publish.return_value = Mock(rc=MQTT_ERR_NO_CONN)
    relay._on_connect(client, None, {}, 0)
    assert messages(client, PRINTER_CONFIG) == [b""]

    client.publish.reset_mock()
    client.publish.return_value = Mock(rc=MQTT_ERR_SUCCESS)
    client.publish.return_value.is_published.return_value = True
    relay._on_connect(client, None, {}, 0)
    assert messages(client, PRINTER_CONFIG) == [b""]
    assert messages(client, AMS_CONFIG) == [b""]
    assert messages(client, AVAILABILITY) == [b""]
    assert all(call.kwargs == {"qos": 1, "retain": True} for call in client.publish.call_args_list)
    relay._on_connect(client, None, {}, 0)
    assert messages(client, PRINTER_CONFIG) == [b""]


@pytest.mark.asyncio
async def test_removed_ams_and_trays_and_partial_status(relay):
    await relay.configure(SETTINGS)
    client = relay.client
    state = PrinterState(connected=True, raw_data={"ams": [ams_raw(AMS_UNIT)]})
    await relay.on_printer_status(1, state, "X1C", SERIAL)
    state.raw_data = {"ams": {"tray_now": 255}}
    await relay.on_printer_status(1, state, "X1C", SERIAL)
    assert len(messages(client, AMS_CONFIG)) == 1

    state.raw_data = {"ams": [ams_raw({**AMS_UNIT, "trays": []})]}
    await relay.on_printer_status(1, state, "X1C", SERIAL)
    components = json.loads(messages(client, AMS_CONFIG)[-1])["components"]
    assert components[f"{PRINTER_NODE}_ams_128_slot_2"] == {"platform": "sensor"}

    state.raw_data = {"ams": []}
    await relay.on_printer_status(1, state, "X1C", SERIAL)
    assert messages(client, AMS_CONFIG)[-1] == b""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"ha_discovery_enabled": False},
        {"mqtt_enabled": False},
        {"ha_discovery_prefix": "ha"},
        {"mqtt_topic_prefix": "new"},
    ],
)
async def test_reconfigure_retracts_on_old_connection(relay, change):
    await relay.configure(SETTINGS)
    await relay.on_printer_status(1, PrinterState(connected=True), "X1C", SERIAL)
    old_client = relay.client

    await relay.configure({**SETTINGS, **change})
    assert messages(old_client, PRINTER_CONFIG)[-1] == b""
    assert messages(old_client, AVAILABILITY)[-1] == b""
    old_client.publish.return_value.wait_for_publish.assert_called()
    old_client.disconnect.assert_called()
    if relay.discovery.enabled:
        await relay.on_printer_status(1, PrinterState(connected=True), "X1C", SERIAL)
        prefix = change.get("ha_discovery_prefix", "homeassistant")
        new_payload = json.loads(messages(relay.client, f"{prefix}/device/{PRINTER_NODE}/config")[0])
        assert new_payload["components"][f"{PRINTER_NODE}_state"]["state_topic"].startswith(
            change.get("mqtt_topic_prefix", "printops") + "/"
        )


@pytest.mark.asyncio
async def test_queued_removal_targets_old_broker_and_prefix(relay):
    await relay.configure(SETTINGS)
    await relay.on_printer_status(1, PrinterState(connected=True), "X1C", SERIAL)
    relay.connected = False
    await relay.configure({**SETTINGS, "mqtt_broker": "other.local", "ha_discovery_prefix": "new"})
    assert not messages(relay.client, PRINTER_CONFIG)
    await relay.configure({**SETTINGS, "ha_discovery_enabled": False, "ha_discovery_prefix": "new"})
    assert messages(relay.client, PRINTER_CONFIG) == [b""]
    relay.client.subscribe.assert_not_called()


@pytest.mark.asyncio
async def test_shutdown_retracts_owned_devices(relay):
    await relay.configure(SETTINGS)
    await relay.on_printer_status(1, PrinterState(connected=True), "X1C", SERIAL)
    client = relay.client
    await relay.disconnect(shutdown=True)
    assert messages(client, PRINTER_CONFIG)[-1] == b""
    assert json.loads(messages(client, "printops/status")[-1])["status"] == "offline"


@pytest.mark.asyncio
async def test_disabled_discovery_keeps_status_payload(relay):
    await relay.configure({**SETTINGS, "ha_discovery_enabled": False})
    await relay.on_printer_status(1, PrinterState(connected=True), "X1C", SERIAL)
    assert json.loads(messages(relay.client, STATUS)[0])["ams"] == []
    assert not messages(relay.client, PRINTER_CONFIG)
    assert not messages(relay.client, AVAILABILITY)


@pytest.mark.asyncio
@pytest.mark.parametrize("dual", [False, True])
async def test_relay_external_spools_preserve_normalized_slots_but_clear_on_disconnect(relay, dual):
    await relay.configure({**SETTINGS, "ha_discovery_enabled": False})
    relay.STATUS_THROTTLE_SECONDS = 60
    primary = {"id": "254", "tray_type": "PLA", "tray_color": "123456FF", "tag_uid": "private-test-tag"}
    secondary = {"id": "255", "tray_type": "PETG", "tray_color": "DDEEFFAA", "remain": 72}
    external_trays = [primary, secondary] if dual else primary
    state = PrinterState(connected=True, raw_data={"vt_tray": external_trays})
    model = "H2D" if dual else "X1C"
    await relay.on_printer_status(1, state, "Fixture", SERIAL, model=model)

    state.connected = False
    await relay.on_printer_status(1, state, "Fixture", SERIAL, model=model)
    online, offline = (json.loads(value) for value in messages(relay.client, STATUS))
    normalized = online["vt_tray"]
    assert [(slot["id"], slot["type"], slot["color"]) for slot in normalized] == (
        [(254, "PLA", "123456FF"), (255, "PETG", "DDEEFFAA")] if dual else [(254, "PLA", "123456FF")]
    )
    assert "private-test-tag" not in json.dumps(online)
    assert offline["connected"] is False and offline["vt_tray"] == []
