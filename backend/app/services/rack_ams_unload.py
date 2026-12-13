"""Fresh rack-AMS telemetry and bulk unloading."""

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from paho.mqtt.client import MQTT_ERR_SUCCESS

from backend.app.services.bambu_ams_telemetry import _mqtt_int
from backend.app.utils.printer_models import has_ams3p
from backend.app.utils.tray_ids import AMS3P_SLOT_COUNT, RACK_SLOT_COUNT, AmsType

if TYPE_CHECKING:
    from backend.app.services.bambu_mqtt import BambuMQTTClient

AMS_UNLOAD_IDLE_STATES = frozenset({"IDLE", "FINISH", "FAILED"})
TRAY_IN_HOTEND = 27  # State 26 holds the filament at the inlet.


@dataclass
class RackAmsReports:
    """Track only status and tray states observed on the current connection."""

    generation: int = -1
    print_state: str | None = None
    trays: dict[tuple[int, int], int] = field(default_factory=dict)
    nozzle_feeds: dict[int, int | None] = field(default_factory=dict)

    def observe(self, generation: int, data: dict) -> None:
        if self.generation != generation:
            self.print_state = None
            self.trays.clear()
            self.nozzle_feeds.clear()
            self.generation = generation
        if "gcode_state" in data:
            value = data["gcode_state"]
            self.print_state = value if isinstance(value, str) else None
        device = data.get("device")
        nozzle = device.get("nozzle") if isinstance(device, dict) else None
        info = nozzle.get("info") if isinstance(nozzle, dict) else None
        if isinstance(info, list):
            if not info:
                self.nozzle_feeds.clear()
            for item in info:
                if isinstance(item, dict) and (rack_position := _mqtt_int(item.get("addr_id"))) is not None:
                    self.nozzle_feeds[rack_position] = _mqtt_int(item.get("snow"))
        ams = data.get("ams")
        units = ams.get("ams") if isinstance(ams, dict) else ams
        if not isinstance(units, list):
            return
        for unit in units:
            if not isinstance(unit, dict) or not isinstance(trays := unit.get("tray"), list):
                continue
            ams_id = _mqtt_int(unit.get("id"))
            if ams_id is None:
                continue
            for tray in trays:
                if not isinstance(tray, dict) or "state" not in tray:
                    continue
                slot = _mqtt_int(tray.get("id"))
                state = _mqtt_int(tray["state"])
                if slot is not None and 0 <= slot < RACK_SLOT_COUNT:
                    self.trays[(ams_id, slot)] = state if state is not None else -1


def bulk_unload_ready(printer: "BambuMQTTClient") -> bool:
    state = printer.state
    reports = state.rack_ams_reports
    return (
        state.connected
        and state.connection_generation == reports.generation
        and state.state in AMS_UNLOAD_IDLE_STATES
        and reports.print_state in AMS_UNLOAD_IDLE_STATES
        and (state.ams_status == 0 if has_ams3p(printer.model) else state.ams_status_main == 0)
    )


def ams3p_hotends(reports: RackAmsReports, generation: int) -> dict[int, int | None]:
    return reports.nozzle_feeds.copy() if reports.generation == generation else {}


def ams3p_loaded_slots(reports: RackAmsReports, generation: int, ams_id: int) -> list[int]:
    return [
        slot
        for slot, feed in sorted(ams3p_hotends(reports, generation).items())
        if 0 <= slot < AMS3P_SLOT_COUNT and feed == ((ams_id << 8) | slot)
    ]


def rack_loaded_slots(printer: "BambuMQTTClient", ams_id: int) -> list[int]:
    """Return unique, explicitly loaded slots on the selected AMS 3H."""
    state = printer.state
    reports = state.rack_ams_reports
    kind = printer._rack_ams_type(ams_id)
    if reports.generation != state.connection_generation or kind is None:
        return []
    if kind == AmsType.ZMULTI_B:
        return ams3p_loaded_slots(reports, state.connection_generation, ams_id)
    return sorted(
        slot
        for (unit_id, slot), tray_state in reports.trays.copy().items()
        if unit_id == ams_id and tray_state == TRAY_IN_HOTEND
    )


def unload_rack_ams(printer: "BambuMQTTClient", ams_id: int) -> int:
    """Publish the confirmed bulk command and return the number of addressed slots."""
    transport = printer._client
    if transport is None or not bulk_unload_ready(printer):
        return 0
    slots = rack_loaded_slots(printer, ams_id)
    if not slots:
        return 0
    printer._sequence_id += 1
    command = {
        "print": {
            "command": "multi_slot_ams_change_filament",
            "sequence_id": str(printer._sequence_id),
            "is_load": False,
            "request_array": [{"ams_id": ams_id, "slot_id": 255 - slot, "soft_temp": 0} for slot in slots],
            "soft_temp": 0,
            "temper_check": True,
        }
    }
    if transport.publish(printer.topic_publish, json.dumps(command), qos=1).rc != MQTT_ERR_SUCCESS:
        return 0
    printer.state.pending_tray_target = None
    printer.state.pending_tray_target_at = None
    return len(slots)
