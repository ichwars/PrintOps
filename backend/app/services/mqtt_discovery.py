"""Publish and retract Home Assistant device configuration over the MQTT relay."""

from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING, Any

from backend.app.services.ha_entity_model import (
    ams_device_config,
    ams_node_id,
    node_id_for_serial,
    printer_availability_topic,
    printer_device_config,
)

if TYPE_CHECKING:
    from paho.mqtt.client import Client, MQTTMessageInfo

    from backend.app.services.mqtt_relay import MQTTRelayService

logger = logging.getLogger(__name__)

DEFAULT_DISCOVERY_PREFIX = "homeassistant"
Broker = tuple[str, int, bool]


def normalize_discovery_prefix(prefix: str) -> str:
    return prefix.strip().strip("/").strip()


def validate_discovery_prefix(prefix: str, topic_prefix: str) -> str | None:
    """Return an error message, or None when the prefix is valid."""
    prefix = normalize_discovery_prefix(prefix)
    if not prefix:
        return "Discovery prefix must not be empty."
    if any(character in prefix for character in ("+", "#", "\x00")):
        return "Discovery prefix must not contain MQTT wildcards (+ or #) or null characters."
    if prefix == normalize_discovery_prefix(topic_prefix):
        return "The discovery prefix must differ from the topic prefix."
    return None


class MQTTDiscoveryService:
    """Track retained configurations for one relay connection."""

    def __init__(self, relay: MQTTRelayService) -> None:
        self._relay = relay
        self.enabled = False
        self._broker: Broker | None = None
        self._prefix = DEFAULT_DISCOVERY_PREFIX
        self._topic_prefix = "printops"
        self._external_url: str | None = None
        self._devices: dict[str, dict[str, Any]] = {}
        self._ams_nodes: dict[str, set[str]] = {}
        self._availability: dict[str, tuple[bool, str | None]] = {}
        self._removals: dict[tuple[Broker, str], MQTTMessageInfo | None] = {}
        self._lock = threading.Lock()

    def prepare_reconfigure(self, broker: Broker, settings: dict, *, topic_prefix: str) -> None:
        """Retract old addresses while the previous broker is still in use."""
        prefix = normalize_discovery_prefix(settings.get("ha_discovery_prefix", DEFAULT_DISCOVERY_PREFIX))
        error = validate_discovery_prefix(prefix, topic_prefix) if settings.get("ha_discovery_enabled") else None
        enabled = bool(
            settings.get("mqtt_enabled") and settings.get("ha_discovery_enabled") and broker[0] and not error
        )
        if error:
            logger.warning("HA discovery disabled: %s", error)
        with self._lock:
            if not enabled or (broker, prefix, topic_prefix) != (self._broker, self._prefix, self._topic_prefix):
                self._clear_all()
                self.enabled = False

    def configure(self, broker: Broker, settings: dict, *, topic_prefix: str) -> None:
        """Use the new addresses after retiring the previous connection."""
        prefix = normalize_discovery_prefix(settings.get("ha_discovery_prefix", DEFAULT_DISCOVERY_PREFIX))
        error = validate_discovery_prefix(prefix, topic_prefix)
        with self._lock:
            self._broker = broker
            self._prefix = prefix
            self._topic_prefix = topic_prefix
            self._external_url = settings.get("external_url") or None
            self.enabled = bool(
                settings.get("mqtt_enabled") and settings.get("ha_discovery_enabled") and broker[0] and not error
            )

    def _config_topic(self, node: str) -> str:
        return f"{self._prefix}/device/{node}/config"

    def _flush_removals(self, *, retry: bool = False) -> None:
        for key, message in list(self._removals.items()):
            if message is not None and message.is_published():
                del self._removals[key]
            elif key[0] == self._broker and (message is None or retry):
                self._removals[key] = self._relay._publish_message(key[1], b"", retain=True)

    def wait_for_removals(self, timeout: float) -> None:
        """Give accepted removals a bounded time to reach the broker before teardown."""
        with self._lock:
            messages = [
                message for (broker, _), message in self._removals.items() if broker == self._broker and message
            ]
        deadline = time.monotonic() + timeout
        for message in messages:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            message.wait_for_publish(remaining)

    def _remove_topics(self, topics: list[str]) -> None:
        if self._broker is not None:
            for topic in topics:
                self._removals.setdefault((self._broker, topic), None)
            self._flush_removals()

    def _publish_config(self, node: str, payload: dict[str, Any]) -> None:
        previous = self._devices.get(node)
        if previous:
            # HA requires explicit component removals. Keep them in the
            # retained config so HA can catch up after its own downtime.
            components = payload["components"]
            for key, component in previous["components"].items():
                components.setdefault(key, {"platform": component["platform"]})
        if previous == payload:
            return
        topic = self._config_topic(node)
        if self._relay._publish(topic, payload, retain=True):
            self._devices[node] = payload
            if self._broker is not None:
                self._removals.pop((self._broker, topic), None)

    def _publish_availability(self, serial: str, connected: bool, stage: str | None) -> None:
        self._relay._publish(
            printer_availability_topic(self._topic_prefix, serial),
            {"status": "online" if connected else "offline", "stage": stage},
            retain=True,
        )

    def _set_availability(self, serial: str, connected: bool, stage: str | None) -> None:
        if self._availability.get(serial) == (connected, stage):
            return
        self._availability[serial] = (connected, stage)
        self._publish_availability(serial, connected, stage)
        if self._broker is not None:
            self._removals.pop((self._broker, printer_availability_topic(self._topic_prefix, serial)), None)

    def set_availability(self, serial: str, connected: bool) -> None:
        with self._lock:
            if self.enabled and serial in self._availability:
                _, stage = self._availability[serial]
                self._set_availability(serial, connected, stage)

    def update_printer(
        self,
        *,
        serial: str,
        name: str,
        connected: bool,
        model: str | None,
        firmware: str | None,
        stage: str | None,
        units: list[dict] | None,
    ) -> None:
        with self._lock:
            if not self.enabled:
                return
            node = node_id_for_serial(serial)
            self._set_availability(serial, connected, stage)
            self._publish_config(
                node,
                printer_device_config(
                    topic_prefix=self._topic_prefix,
                    serial=serial,
                    name=name,
                    model=model,
                    firmware=firmware,
                    external_url=self._external_url,
                ),
            )
            if units is None:
                return
            current = set()
            for unit in units:
                ams_node = ams_node_id(serial, unit["id"])
                current.add(ams_node)
                self._publish_config(
                    ams_node,
                    ams_device_config(
                        topic_prefix=self._topic_prefix, printer_serial=serial, printer_name=name, unit=unit
                    ),
                )
            removed = self._ams_nodes.get(node, set()) - current
            self._ams_nodes[node] = current
            for ams_node in removed:
                self._devices.pop(ams_node, None)
            self._remove_topics([self._config_topic(ams_node) for ams_node in sorted(removed)])

    def remove_printer(self, serial: str) -> None:
        with self._lock:
            if not self.enabled:
                return
            node = node_id_for_serial(serial)
            nodes = [*sorted(self._ams_nodes.pop(node, set())), node]
            for device in nodes:
                self._devices.pop(device, None)
            self._availability.pop(serial, None)
            self._remove_topics(
                [
                    *(self._config_topic(device) for device in nodes),
                    printer_availability_topic(self._topic_prefix, serial),
                ]
            )

    def _clear_all(self) -> None:
        topics = [self._config_topic(node) for node in self._devices]
        topics.extend(printer_availability_topic(self._topic_prefix, serial) for serial in self._availability)
        self._devices.clear()
        self._ams_nodes.clear()
        self._availability.clear()
        self._remove_topics(topics)

    def shutdown(self) -> None:
        with self._lock:
            self._clear_all()
            self.enabled = False

    def _reannounce(self) -> None:
        for serial, (connected, stage) in self._availability.items():
            self._publish_availability(serial, connected, stage)
        for node, payload in self._devices.items():
            self._relay._publish(self._config_topic(node), payload, retain=True)

    def on_broker_connect(self, client: Client) -> None:
        with self._lock:
            self._flush_removals(retry=True)
            if self.enabled:
                client.subscribe(f"{self._prefix}/status")
                self._reannounce()

    def handle_message(self, topic: str, payload: str) -> None:
        with self._lock:
            if self.enabled and topic == f"{self._prefix}/status" and payload.strip() == "online":
                self._reannounce()
