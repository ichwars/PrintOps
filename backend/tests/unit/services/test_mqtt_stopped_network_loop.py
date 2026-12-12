import asyncio
from unittest.mock import Mock, patch

import pytest

from backend.app.services.bambu_mqtt import BambuMQTTClient


@pytest.mark.parametrize("with_thread", [False, True])
async def test_stopped_network_loop_is_replaced_once_and_retry_is_bounded(with_thread):
    old_client = Mock()
    old_client._thread = Mock(is_alive=Mock(return_value=False)) if with_thread else None
    new_client = Mock(_thread=None)
    loop = asyncio.get_running_loop()
    client = BambuMQTTClient(ip_address="127.0.0.1", serial_number="SIMULATED", access_code="test")
    client._loop = loop
    client._client = old_client

    with (
        patch("backend.app.services.bambu_mqtt.mqtt.Client", return_value=new_client) as factory,
        patch("backend.app.services.bambu_mqtt.retire_paho_client") as retire,
    ):
        assert client.check_staleness() is False
        assert client._client is new_client
        assert client.check_staleness() is False

    retire.assert_called_once_with(old_client, "SIMULATED")
    factory.assert_called_once()
    new_client.connect_async.assert_called_once_with("127.0.0.1", client.MQTT_PORT, keepalive=30)
    new_client.loop_start.assert_called_once()


async def test_disconnected_client_with_live_network_loop_is_left_to_paho():
    old_client = Mock(_thread=Mock(is_alive=Mock(return_value=True)))
    client = BambuMQTTClient(ip_address="127.0.0.1", serial_number="SIMULATED", access_code="test")
    client._loop = asyncio.get_running_loop()
    client._client = old_client

    with patch.object(client, "force_reconnect_stale_session") as reconnect:
        assert client.check_staleness() is False

    reconnect.assert_not_called()
    assert client._client is old_client
