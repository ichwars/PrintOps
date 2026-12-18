"""External feed evidence at print start using simulated MQTT status."""

import pytest

from backend.app.services.bambu_mqtt import BambuMQTTClient


@pytest.mark.parametrize(("mapping", "expected"), [([254], 254), ([254, -1], 254), ([1, 254], 0), ([-1], 0)])
def test_print_start_seeds_the_confirmed_external_feed(mapping, expected):
    mqtt_client = BambuMQTTClient(ip_address="192.0.2.1", serial_number="TEST_H2S", access_code="12345678")
    mqtt_client._process_message({"print": {"ams": {"tray_now": "0", "ams": []}}})
    assert mqtt_client.state.tray_now == 0
    mqtt_client._captured_ams_mapping = mapping
    mqtt_client._previous_gcode_state = "IDLE"
    mqtt_client._process_message(
        {"print": {"gcode_state": "RUNNING", "gcode_file": "/data/Metadata/test.gcode", "subtask_name": "Test"}}
    )

    assert mqtt_client.state.tray_change_log == [(expected, 0)]
    assert mqtt_client.state.last_loaded_tray == expected
