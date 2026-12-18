import asyncio
from unittest.mock import AsyncMock, Mock, patch

from backend.app.services.mqtt_smart_plug import MQTTSmartPlugService


async def test_one_pending_reconnect_is_kept_until_paho_stops():
    service = MQTTSmartPlugService()
    broker = {"mqtt_enabled": True, "mqtt_broker": "fixture.invalid"}
    old_client = Mock(_thread=Mock(is_alive=Mock(return_value=True)))
    replacement = Mock(_thread=Mock(is_alive=Mock(return_value=True)))

    with (
        patch("backend.app.services.mqtt_smart_plug.mqtt.Client", side_effect=[old_client, replacement]) as factory,
        patch("backend.app.services.mqtt_smart_plug.retire_paho_client") as retire,
        patch("backend.app.services.mqtt_smart_plug.asyncio.sleep", new_callable=AsyncMock),
    ):
        assert await asyncio.gather(service.configure(broker), service.configure(broker)) == [True, True]
        assert factory.call_count == 1
        retire.assert_not_called()

        old_client._thread.is_alive.return_value = False
        assert await service.configure(broker)
        retire.assert_called_once_with(old_client, "smart-plug")
        assert factory.call_args_list[0].kwargs["client_id"] != factory.call_args_list[1].kwargs["client_id"]
        old_client.on_connect(old_client, None, {}, 0)
        assert not service.connected
        replacement.on_connect(replacement, None, {}, 0)
        old_client.on_disconnect(old_client, None, 1)
        assert service.connected


async def test_broker_change_replaces_the_pending_client():
    service = MQTTSmartPlugService()
    old_client = Mock(_thread=Mock(is_alive=Mock(return_value=True)))
    new_client = Mock(_thread=Mock(is_alive=Mock(return_value=True)))

    with (
        patch("backend.app.services.mqtt_smart_plug.mqtt.Client", side_effect=[old_client, new_client]),
        patch("backend.app.services.mqtt_smart_plug.retire_paho_client") as retire,
        patch("backend.app.services.mqtt_smart_plug.asyncio.sleep", new_callable=AsyncMock),
    ):
        assert await service.configure({"mqtt_enabled": True, "mqtt_broker": "first.fixture.invalid"})
        assert await service.configure({"mqtt_enabled": True, "mqtt_broker": "next.fixture.invalid"})
        retire.assert_called_once_with(old_client, "smart-plug")
        new_client.connect_async.assert_called_once_with("next.fixture.invalid", 1883, 60)
