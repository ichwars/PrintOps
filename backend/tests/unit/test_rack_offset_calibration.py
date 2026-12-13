"""Match the rack printers' nozzle-offset field with Studio's automatic mode."""

import json
from unittest.mock import Mock

import pytest

from backend.app.services.bambu_mqtt import BambuMQTTClient


@pytest.mark.parametrize("model", ["H3C", "N10", "P3C", "N11"])
@pytest.mark.parametrize(("enabled", "mode"), [(True, 2), (False, 0)])
def test_rack_nozzle_offset_calibration_matches_studio(model, enabled, mode):
    simulator = BambuMQTTClient("192.0.2.1", "test-rack", "test-code", model=model)
    simulator._client = Mock()
    simulator.state.connected = True
    assert simulator.start_print("rack.gcode.3mf", nozzle_offset_cali=enabled)
    sent = json.loads(simulator._client.publish.call_args.args[1])
    assert sent["print"]["nozzle_offset_cali"] == mode
