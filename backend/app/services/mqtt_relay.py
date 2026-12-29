"""MQTT Relay Service for publishing PrintOps events to external MQTT brokers.

This service enables integration with external automation systems like
Node-RED, Home Assistant, and other MQTT-based platforms.
"""

import asyncio
import json
import logging
import ssl
import threading
import time
from datetime import datetime, timezone
from typing import Any

import paho.mqtt.client as mqtt

from backend.app.schemas.printer import AMSTray, AMSUnit, hms_error_responses
from backend.app.services.bambu_state import PrinterState
from backend.app.services.mqtt_discovery import MQTTDiscoveryService
from backend.app.utils.paho_teardown import retire_paho_client

logger = logging.getLogger(__name__)


def _status_tray_payload(tray: AMSTray) -> dict[str, Any]:
    return {
        "id": tray.id,
        "type": tray.tray_type,
        "color": tray.tray_color,
        "remain": tray.remain,
        "brand": tray.tray_sub_brands,
        "name": tray.tray_id_name,
        "exists": tray.exists,
        "state": tray.state,
    }


class MQTTRelayService:
    """Publishes PrintOps events to an external MQTT broker."""

    # Minimum interval between status updates per printer (seconds)
    STATUS_THROTTLE_SECONDS = 1.0

    def __init__(self):
        self.client: mqtt.Client | None = None
        self.enabled = False
        self.connected = False
        self.topic_prefix = "printops"
        self._lock = threading.Lock()
        self._configure_lock = asyncio.Lock()
        self.discovery = MQTTDiscoveryService(self)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._broker = ""
        self._port = 1883
        # Last accepted status per printer: monotonic publish time and printer connectivity.
        self._last_printer_status: dict[int, tuple[float, bool]] = {}
        self._smart_plug_service = None  # Lazy import to avoid circular dependency
        self._settings: dict = {}  # Store settings for smart plug service
        self._disconnection_event: threading.Event | None = None

    async def configure(self, settings: dict) -> bool:
        """Configure MQTT connection from settings.

        Returns True if connection was successful or MQTT is disabled.
        """
        async with self._configure_lock:
            return await self._configure(settings)

    async def _configure(self, settings: dict) -> bool:
        broker = settings.get("mqtt_broker", "")
        port = settings.get("mqtt_port", 1883)
        use_tls = settings.get("mqtt_use_tls", False)
        broker_address = (broker, port, use_tls)
        topic_prefix = settings.get("mqtt_topic_prefix", "printops")
        self.discovery.prepare_reconfigure(broker_address, settings, topic_prefix=topic_prefix)

        if self.client:
            if self.connected:
                await asyncio.to_thread(self.discovery.wait_for_removals, 2)
            await self.disconnect()

        self.enabled = settings.get("mqtt_enabled", False)
        self._settings = settings  # Store for smart plug service
        self.topic_prefix = topic_prefix
        self._last_printer_status.clear()
        self.discovery.configure(broker_address, settings, topic_prefix=topic_prefix)

        if not self.enabled:
            await self._configure_smart_plug_service(settings)
            logger.info("MQTT relay disabled")
            return True
        if not broker:
            logger.warning("MQTT enabled but no broker configured")
            return False

        self._broker = broker
        self._port = port
        username = settings.get("mqtt_username", "")
        password = settings.get("mqtt_password", "")
        result = await self._connect(broker, port, username, password, use_tls)
        await self._configure_smart_plug_service(settings)
        return result

    async def _configure_smart_plug_service(self, settings: dict):
        """Configure the MQTT smart plug service with the same broker settings."""
        try:
            if self._smart_plug_service is None:
                from backend.app.services.mqtt_smart_plug import mqtt_smart_plug_service

                self._smart_plug_service = mqtt_smart_plug_service

            await self._smart_plug_service.configure(settings)
        except Exception as e:
            logger.error("Failed to configure MQTT smart plug service: %s", e)

    @property
    def smart_plug_service(self):
        """Get the MQTT smart plug service instance."""
        if self._smart_plug_service is None:
            from backend.app.services.mqtt_smart_plug import mqtt_smart_plug_service

            self._smart_plug_service = mqtt_smart_plug_service
        return self._smart_plug_service

    async def _connect(self, broker: str, port: int, username: str, password: str, use_tls: bool) -> bool:
        """Establish MQTT connection."""
        try:
            # Create client with callback API version 2 (use MQTTv311 for broader compatibility)
            self.client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=f"printops-{id(self)}",
                protocol=mqtt.MQTTv311,
            )

            # Set up callbacks
            self.client.on_connect = self._on_connect
            self.client.on_disconnect = self._on_disconnect
            self.client.on_message = self._on_message

            # Configure authentication
            if username:
                self.client.username_pw_set(username, password)

            # Configure TLS (allow self-signed certs for testing)
            if use_tls:
                self.client.tls_set(cert_reqs=ssl.CERT_NONE)
                self.client.tls_insecure_set(True)  # Allow self-signed certs

            self.client.will_set(
                f"{self.topic_prefix}/status",
                json.dumps({"status": "offline", "timestamp": None}),
                qos=1,
                retain=True,
            )

            # Run connect_async in thread pool with timeout to avoid blocking
            # on unreachable brokers (connect_async does synchronous socket creation)
            try:
                await asyncio.wait_for(asyncio.to_thread(self.client.connect_async, broker, port, 60), timeout=3.0)
            except TimeoutError:
                logger.warning("MQTT relay connection to %s:%s timed out", broker, port)
                return False

            self.client.loop_start()

            # Wait for the connect callback, at most 1 s. A fixed 1 s sleep
            # held up startup for a broker that answers in milliseconds.
            for _ in range(50):
                if self.connected:
                    break
                await asyncio.sleep(0.02)

            if self.connected:
                logger.info("MQTT relay connected to %s:%s", broker, port)
                return True
            else:
                logger.warning("MQTT relay connection pending to %s:%s", broker, port)
                return True  # Connection is async, may succeed later

        except Exception as e:
            logger.error("MQTT relay connection failed: %s", e)
            self.connected = False
            return False

    def _on_connect(
        self,
        client: mqtt.Client,
        userdata: Any,
        flags: dict,
        reason_code: int | mqtt.ReasonCode,
        properties: mqtt.Properties | None = None,
    ):
        """Callback when connected to broker."""
        if client is not self.client:
            return
        # Handle both MQTTv311 (int) and MQTTv5 (ReasonCode) return codes
        rc = reason_code if isinstance(reason_code, int) else reason_code.value
        if rc == 0:
            self.connected = True
            logger.info("MQTT relay connected successfully")
            # Publish online status
            self._publish_status("online")
            # Re-announce HA discovery devices and listen for HA's birth message
            try:
                self.discovery.on_broker_connect(client)
            except Exception:
                logger.exception("HA discovery announce on connect failed")
        else:
            self.connected = False
            logger.error("MQTT relay connection failed: %s", reason_code)

    def _on_disconnect(
        self,
        client: mqtt.Client,
        userdata: Any,
        flags_or_rc: dict | int | mqtt.ReasonCode,
        reason_code: int | mqtt.ReasonCode | None = None,
        properties: mqtt.Properties | None = None,
    ):
        """Callback when disconnected from broker."""
        if client is not self.client:
            return
        self.connected = False
        # Handle both MQTTv311 (rc as 3rd param) and MQTTv5 (flags, rc, props)
        rc = reason_code if reason_code is not None else flags_or_rc
        rc_val = rc if isinstance(rc, int) else getattr(rc, "value", 0)
        if rc_val != 0:
            logger.warning("MQTT relay disconnected: %s", rc)
        else:
            logger.info("MQTT relay disconnected cleanly")
        if self._disconnection_event:
            self._disconnection_event.set()

    def _on_message(self, client: mqtt.Client, userdata: Any, msg: mqtt.MQTTMessage):
        """Forward messages to the HA discovery service (birth message)."""
        if client is self.client:
            self.discovery.handle_message(msg.topic, msg.payload.decode("utf-8", "replace"))

    async def disconnect(self, timeout: float = 0, *, shutdown: bool = False):
        """Disconnect from MQTT broker."""
        if shutdown:
            self.discovery.shutdown()
            if self.connected:
                await asyncio.to_thread(self.discovery.wait_for_removals, timeout)
        if self.client:
            try:
                # Publish offline status before disconnecting
                self._publish_status("offline")
                self._disconnection_event = threading.Event()
                self.client.disconnect()
                await asyncio.to_thread(self._disconnection_event.wait, timeout=timeout)
                retire_paho_client(self.client, "relay")
            except Exception as e:
                logger.debug("MQTT disconnect error (ignored): %s", e)
            finally:
                self.client = None
                self.connected = False

    def _publish_status(self, status: str):
        """Publish PrintOps status (online/offline)."""
        self._publish(
            f"{self.topic_prefix}/status",
            {"status": status, "timestamp": datetime.now(timezone.utc).isoformat()},
            retain=True,
        )

    def _publish(self, topic: str, payload: dict | bytes, retain: bool = False) -> bool:
        """Return whether the MQTT client accepted the outgoing message."""
        return self._publish_message(topic, payload, retain=retain) is not None

    def _publish_message(self, topic: str, payload: dict | bytes, *, retain: bool) -> mqtt.MQTTMessageInfo | None:
        try:
            with self._lock:
                if not self.client or not self.connected:
                    return None
                wire_payload = payload if isinstance(payload, bytes) else json.dumps(payload, default=str)
                result = self.client.publish(topic, wire_payload, qos=1, retain=retain)
            return result if result.rc == mqtt.MQTT_ERR_SUCCESS else None
        except Exception as e:
            logger.debug("MQTT publish error: %s", e)
            return None

    def get_status(self) -> dict:
        """Get current MQTT relay status for API."""
        return {
            "enabled": self.enabled,
            "connected": self.connected,
            "broker": self._broker if self.enabled else "",
            "port": self._port if self.enabled else 0,
            "topic_prefix": self.topic_prefix,
        }

    # Printer Events

    async def on_printer_status(
        self, printer_id: int, state: PrinterState, printer_name: str, printer_serial: str, *, model: str | None = None
    ):
        """Publish connection transitions immediately and throttle ongoing telemetry."""
        if not self.enabled:
            return
        if self.discovery.enabled:
            self.discovery.set_availability(printer_serial, state.connected)
        if not self.connected:
            return

        now = time.monotonic()
        last_status = self._last_printer_status.get(printer_id)
        if last_status is not None:
            last_publish, was_connected = last_status
            if was_connected == state.connected and now - last_publish < self.STATUS_THROTTLE_SECONDS:
                return

        # Build status payload from PrinterState
        raw_data = state.raw_data or {}
        ams_units: list[AMSUnit] = []
        virtual_trays: list[AMSTray] = []
        ams_snapshot = raw_data.get("ams")
        if isinstance(ams_snapshot, dict):
            ams_snapshot = ams_snapshot.get("ams")
        has_ams_snapshot = state.connected and isinstance(ams_snapshot, list)
        try:
            from backend.app.services.printer_status_ams import serialize_ams_state

            serialized_units, serialized_virtual_trays = serialize_ams_state(state, model, {}, raw_data)
            ams_units = [AMSUnit(**unit) for unit in serialized_units]
        except Exception:
            has_ams_snapshot = False
            logger.debug("Could not build AMS units for relay payload", exc_info=True)
        else:
            if state.connected:
                for tray in serialized_virtual_trays:
                    try:
                        virtual_trays.append(AMSTray(**tray))
                    except ValueError:
                        logger.debug("Could not normalize an external tray for relay payload", exc_info=True)
        ams_payload = [
            {
                "id": unit.id,
                "humidity": unit.humidity,
                "temp": unit.temp,
                "dry_time": unit.dry_time,
                "dry_status": unit.dry_status,
                "serial_number": unit.serial_number,
                "sw_ver": unit.sw_ver,
                "is_ams_ht": unit.is_ams_ht,
                "module_type": unit.module_type,
                "trays": [_status_tray_payload(tray) for tray in unit.tray],
            }
            for unit in ams_units
        ]
        hms_errors = hms_error_responses(state.hms_errors) if state.connected else []
        payload = {
            "printer_id": printer_id,
            "printer_name": printer_name,
            "printer_serial": printer_serial,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "connected": state.connected,
            "state": state.state,
            "progress": state.progress,
            "remaining_time": state.remaining_time,
            "layer_num": state.layer_num,
            "total_layers": state.total_layers,
            "current_print": state.current_print,
            "subtask_name": state.subtask_name,
            "gcode_file": state.gcode_file,
            "temperatures": state.temperatures,
            "wifi_signal": state.wifi_signal,
            "chamber_light": state.chamber_light,
            "door_open": state.door_open if state.connected else None,
            "active_extruder": state.active_extruder if state.connected else None,
            "tray_now": state.tray_now if state.connected else None,
            "hms_errors": [error.model_dump(mode="json") for error in hms_errors],
            "speed_level": state.speed_level,
            "cooling_fan_speed": state.cooling_fan_speed,
            "big_fan1_speed": state.big_fan1_speed,
            "big_fan2_speed": state.big_fan2_speed,
            "heatbreak_fan_speed": state.heatbreak_fan_speed,
            "ams": ams_payload,
            "vt_tray": [_status_tray_payload(tray) for tray in virtual_trays],
        }

        if self._publish(f"{self.topic_prefix}/printers/{printer_serial}/status", payload, retain=True):
            self._last_printer_status[printer_id] = (now, state.connected)
        if self.discovery.enabled:
            from backend.app.services.printer_manager import get_derived_status_name

            self.discovery.update_printer(
                serial=printer_serial,
                name=printer_name,
                connected=state.connected,
                model=model,
                firmware=state.firmware_version,
                stage=get_derived_status_name(state, model),
                units=ams_payload if has_ams_snapshot else None,
            )

    async def on_printer_online(self, printer_id: int, printer_name: str, printer_serial: str) -> bool:
        """Publish printer came online event."""
        if not self.enabled:
            return False

        self.discovery.set_availability(printer_serial, True)
        return self._publish(
            f"{self.topic_prefix}/printers/{printer_serial}/online",
            {
                "printer_id": printer_id,
                "printer_name": printer_name,
                "printer_serial": printer_serial,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    async def on_printer_offline(self, printer_id: int, printer_name: str, printer_serial: str) -> bool:
        """Publish printer went offline event."""
        if not self.enabled:
            return False

        self.discovery.set_availability(printer_serial, False)
        return self._publish(
            f"{self.topic_prefix}/printers/{printer_serial}/offline",
            {
                "printer_id": printer_id,
                "printer_name": printer_name,
                "printer_serial": printer_serial,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    async def on_print_start(
        self,
        printer_id: int,
        printer_name: str,
        printer_serial: str,
        filename: str,
        subtask_name: str,
    ):
        """Publish print started event."""
        if not self.enabled or not self.connected:
            return

        self._publish(
            f"{self.topic_prefix}/printers/{printer_serial}/print/started",
            {
                "printer_id": printer_id,
                "printer_name": printer_name,
                "printer_serial": printer_serial,
                "filename": filename,
                "subtask_name": subtask_name,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    async def on_print_complete(
        self,
        printer_id: int,
        printer_name: str,
        printer_serial: str,
        filename: str,
        subtask_name: str,
        status: str,
    ):
        """Publish print completed event."""
        if not self.enabled or not self.connected:
            return

        # Determine topic based on status
        if status == "completed":
            topic = f"{self.topic_prefix}/printers/{printer_serial}/print/completed"
        else:
            topic = f"{self.topic_prefix}/printers/{printer_serial}/print/failed"

        self._publish(
            topic,
            {
                "printer_id": printer_id,
                "printer_name": printer_name,
                "printer_serial": printer_serial,
                "filename": filename,
                "subtask_name": subtask_name,
                "status": status,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    async def on_run_event(self, phase, run, printer):
        """Publish the committed start, terminal result or discard of a run."""
        if not self.enabled or not self.connected or printer is None:
            return

        def utc_timestamp(value):
            if value is None:
                return None
            return (
                value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
            ).isoformat()

        payload = {
            "run_id": run.id,
            "archive_id": run.archive_id,
            "printer_id": run.printer_id,
            "printer_name": run.printer_name or printer.name,
            "printer_serial": printer.serial_number,
            "print_name": run.print_name,
            "plate_id": run.plate_id,
            "status": run.status if phase != "discarded" else "discarded",
            "started_at": utc_timestamp(run.started_at),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        if phase == "completed":
            payload.update(
                completed_at=utc_timestamp(run.completed_at),
                duration_seconds=run.duration_seconds,
                duration_unmeasured=bool(run.duration_unmeasured),
                failure_reason=run.failure_reason,
                filament_used_grams=run.filament_used_grams,
                cost=run.cost,
                energy_kwh=run.energy_kwh,
            )
        self._publish(f"{self.topic_prefix}/printers/{printer.serial_number}/run/{phase}", payload)

    async def on_ams_change(
        self,
        printer_id: int,
        printer_name: str,
        printer_serial: str,
        ams_data: list,
    ):
        """Publish AMS filament change event."""
        if not self.enabled or not self.connected:
            return

        self._publish(
            f"{self.topic_prefix}/printers/{printer_serial}/ams/changed",
            {
                "printer_id": printer_id,
                "printer_name": printer_name,
                "printer_serial": printer_serial,
                "ams_units": ams_data,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    async def on_printer_error(
        self,
        printer_id: int,
        printer_name: str,
        printer_serial: str,
        errors: list,
    ):
        """Publish printer HMS error event."""
        if not self.enabled or not self.connected:
            return

        self._publish(
            f"{self.topic_prefix}/printers/{printer_serial}/error",
            {
                "printer_id": printer_id,
                "printer_name": printer_name,
                "printer_serial": printer_serial,
                "errors": errors,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    # Print Queue Events

    async def on_queue_job_added(
        self,
        job_id: int,
        filename: str,
        printer_id: int | None,
        printer_name: str | None,
    ):
        """Publish job added to queue event."""
        if not self.enabled or not self.connected:
            return

        self._publish(
            f"{self.topic_prefix}/queue/job_added",
            {
                "job_id": job_id,
                "filename": filename,
                "printer_id": printer_id,
                "printer_name": printer_name,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    async def on_queue_job_started(
        self,
        job_id: int,
        filename: str,
        printer_id: int,
        printer_name: str,
        printer_serial: str,
    ):
        """Publish queued job started printing event."""
        if not self.enabled or not self.connected:
            return

        self._publish(
            f"{self.topic_prefix}/queue/job_started",
            {
                "job_id": job_id,
                "filename": filename,
                "printer_id": printer_id,
                "printer_name": printer_name,
                "printer_serial": printer_serial,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    async def on_queue_job_completed(
        self,
        job_id: int,
        filename: str,
        printer_id: int,
        printer_name: str,
        status: str,
    ):
        """Publish queued job finished event."""
        if not self.enabled or not self.connected:
            return

        topic = (
            f"{self.topic_prefix}/queue/job_completed"
            if status == "completed"
            else f"{self.topic_prefix}/queue/job_failed"
        )

        self._publish(
            topic,
            {
                "job_id": job_id,
                "filename": filename,
                "printer_id": printer_id,
                "printer_name": printer_name,
                "status": status,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    # Maintenance Events

    async def on_maintenance_alert(
        self,
        printer_id: int,
        printer_name: str,
        maintenance_type: str,
        current_value: float,
        threshold: float,
        unit: str = "hours",
    ):
        """Publish maintenance usage and threshold in the configured unit."""
        if not self.enabled or not self.connected:
            return

        self._publish(
            f"{self.topic_prefix}/maintenance/alert",
            {
                "printer_id": printer_id,
                "printer_name": printer_name,
                "maintenance_type": maintenance_type,
                "current_value": current_value,
                "threshold": threshold,
                "unit": unit,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    async def on_maintenance_acknowledged(
        self,
        printer_id: int,
        printer_name: str,
        maintenance_type: str,
    ):
        """Publish maintenance alert acknowledged event."""
        if not self.enabled or not self.connected:
            return

        self._publish(
            f"{self.topic_prefix}/maintenance/acknowledged",
            {
                "printer_id": printer_id,
                "printer_name": printer_name,
                "maintenance_type": maintenance_type,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    async def on_maintenance_reset(
        self,
        printer_id: int,
        printer_name: str,
        maintenance_type: str,
    ):
        """Publish maintenance counter reset event."""
        if not self.enabled or not self.connected:
            return

        self._publish(
            f"{self.topic_prefix}/maintenance/reset",
            {
                "printer_id": printer_id,
                "printer_name": printer_name,
                "maintenance_type": maintenance_type,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    # Archive Events

    async def on_archive_created(
        self,
        archive_id: int,
        print_name: str,
        printer_name: str,
        status: str,
    ):
        """Publish print archived event."""
        if not self.enabled or not self.connected:
            return

        self._publish(
            f"{self.topic_prefix}/archive/created",
            {
                "archive_id": archive_id,
                "print_name": print_name,
                "printer_name": printer_name,
                "status": status,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    async def on_archive_updated(
        self,
        archive_id: int,
        print_name: str,
        status: str,
    ):
        """Publish archive record updated event."""
        if not self.enabled or not self.connected:
            return

        self._publish(
            f"{self.topic_prefix}/archive/updated",
            {
                "archive_id": archive_id,
                "print_name": print_name,
                "status": status,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    # Filament/Spoolman Events

    async def on_filament_low(
        self,
        spool_id: int,
        spool_name: str,
        remaining_weight: float,
        remaining_percent: float,
    ):
        """Publish filament inventory low event."""
        if not self.enabled or not self.connected:
            return

        self._publish(
            f"{self.topic_prefix}/filament/low",
            {
                "spool_id": spool_id,
                "spool_name": spool_name,
                "remaining_weight": remaining_weight,
                "remaining_percent": remaining_percent,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    async def on_printer_filament_low(
        self,
        printer_id: int,
        printer_name: str,
        printer_serial: str,
        slot: str,
        remaining_percent: int,
        color: str | None,
        spool_id: int,
    ) -> bool:
        """Publish the spool crossing for the printer and slot that hold it."""
        if not self.enabled:
            return False
        return self._publish(
            f"{self.topic_prefix}/printers/{printer_serial}/filament/low",
            {
                "printer_id": printer_id,
                "printer_name": printer_name,
                "printer_serial": printer_serial,
                "slot": slot,
                "remaining_percent": remaining_percent,
                "color": color,
                "spool_id": spool_id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    # Smart Plug Events

    async def on_smart_plug_state(
        self,
        plug_id: int,
        plug_name: str,
        state: str,
        printer_id: int | None = None,
        printer_name: str | None = None,
    ):
        """Publish smart plug state change event."""
        if not self.enabled or not self.connected:
            return

        topic = f"{self.topic_prefix}/smart_plugs/on" if state == "on" else f"{self.topic_prefix}/smart_plugs/off"

        self._publish(
            topic,
            {
                "plug_id": plug_id,
                "plug_name": plug_name,
                "state": state,
                "printer_id": printer_id,
                "printer_name": printer_name,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    async def on_smart_plug_energy(
        self,
        plug_id: int,
        plug_name: str,
        power: float | None,
        energy_today: float | None,
        energy_total: float | None,
    ):
        """Publish smart plug energy update event."""
        if not self.enabled or not self.connected:
            return

        self._publish(
            f"{self.topic_prefix}/smart_plugs/energy",
            {
                "plug_id": plug_id,
                "plug_name": plug_name,
                "power_watts": power,
                "energy_today_kwh": energy_today,
                "energy_total_kwh": energy_total,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )


# Global instance
mqtt_relay = MQTTRelayService()
