"""Resolve active H2 trays from current nozzle telemetry, without guessing."""

import logging

from backend.app.services.mqtt_print_provenance import unexpired_tray_target
from backend.app.utils.printer_models import has_ams3h
from backend.app.utils.tray_ids import NO_TRAY, RACK_EXTERNAL_IDS, TrayLayout, decode_wire_slot

logger = logging.getLogger("backend.app.services.bambu_mqtt")


def parse_extruder_position(self, data: dict) -> bool:
    """Read which nozzle is active and which tray each nozzle holds.

    From ``device.extruder``: ``state`` bit 8 is the active nozzle, each
    ``info`` entry's ``snow`` names its AMS and slot. Run on a frame before
    its AMS block, because an H2D's tray_now is a bare slot that only the
    extruder data of the same frame places. Returns True when the frame
    carried the active nozzle's snow. A malformed value is skipped, never
    raised: this runs ahead of everything else the frame carries.
    """
    if data.get("command") not in (None, "push_status"):
        return False
    device = data.get("device")
    if not isinstance(device, dict):
        return False
    nozzle = device.get("nozzle")
    if isinstance(nozzle, dict) and has_ams3h(self.model):
        source, target = self._h3c_tool_positions
        self._h3c_tool_positions = (
            _reported_tool_position(nozzle.get("src_id"), source),
            _reported_tool_position(nozzle.get("tar_id"), target),
        )
    extruder = device.get("extruder")
    if not isinstance(extruder, dict):
        return False
    try:
        state_val = int(extruder["state"]) if "state" in extruder else None
    except (TypeError, ValueError):
        state_val = None
    if state_val is not None:
        # Extract bit 8 for extruder position
        new_extruder = (state_val >> 8) & 0x1
        if new_extruder != self.state.active_extruder:
            logger.debug(
                f"[{self.serial_number}] ACTIVE EXTRUDER CHANGED (state bit 8): {self.state.active_extruder} -> {new_extruder} (0=right, 1=left) [state={state_val}]"
            )
            self.state.active_extruder = new_extruder
    extruder_info = extruder.get("info")
    if isinstance(extruder_info, list) and self.tray_layout.rack:
        for entry in extruder_info:
            if isinstance(entry, dict) and entry.get("id") in (0, "0") and "snow" in entry:
                tray = decode_wire_slot(entry["snow"], self.tray_layout)
                if tray is None:
                    self.state.h2d_extruder_snow.pop(0, None)
                else:
                    self.state.h2d_extruder_snow[0] = tray
                feed = self.state.h3c_shared_slot_feed
                if feed is not None and feed[2] != tray and not _h3c_tool_swapping(self):
                    self.state.h3c_shared_slot_feed = None
                    ams = data.get("ams")
                    if self.state.tray_now == feed[2] and not (isinstance(ams, dict) and "tray_now" in ams):
                        self.state.tray_now = NO_TRAY
                        self._h3c_zero_external_tray = None
                return True
        return False
    if not isinstance(extruder_info, list) or len(extruder_info) < 2:
        return False
    # Parse H2D snow field (slot now) for accurate tray_now disambiguation
    # snow encodes AMS ID in high byte: ams_id = snow >> 8, slot = snow & 0xFF
    snow_read: set[int] = set()
    for ext_info in extruder_info:
        if not isinstance(ext_info, dict) or "id" not in ext_info or "snow" not in ext_info:
            continue
        try:
            ext_id = int(ext_info["id"])
            snow = int(ext_info["snow"])
        except (TypeError, ValueError):
            continue
        if 0 <= ext_id <= 1 and snow >= 0:
            # Normalize H2D snow value to global tray ID
            ams_id = snow >> 8
            slot = snow & 0xFF
            if 0 <= ams_id <= 7:
                # Regular AMS slot
                global_tray = ams_id * 4 + (slot & 0x03)
                old_val = self.state.h2d_extruder_snow.get(ext_id)
                if old_val != global_tray:
                    logger.debug(
                        f"[{self.serial_number}] H2D extruder[{ext_id}] snow: "
                        f"raw={snow} (AMS {ams_id} slot {slot}) -> global tray {global_tray}"
                    )
                self.state.h2d_extruder_snow[ext_id] = global_tray
            elif ams_id == 254 or ams_id == 255:
                # External spool or unloaded
                normalized = 254 if slot != 255 else 255
                old_val = self.state.h2d_extruder_snow.get(ext_id)
                if old_val != normalized:
                    logger.debug(
                        f"[{self.serial_number}] H2D extruder[{ext_id}] snow: "
                        f"raw={snow} -> {'external' if normalized == 254 else 'unloaded'}"
                    )
                self.state.h2d_extruder_snow[ext_id] = normalized
            elif 128 <= ams_id <= 191:
                # External spool with hub mapping
                old_val = self.state.h2d_extruder_snow.get(ext_id)
                if old_val != ams_id:
                    logger.debug(
                        f"[{self.serial_number}] H2D extruder[{ext_id}] snow: raw={snow} -> external hub {ams_id}"
                    )
                self.state.h2d_extruder_snow[ext_id] = ams_id
            else:
                continue
            snow_read.add(ext_id)
    return self.state.active_extruder in snow_read


def resolve_rack_tray(client, raw_tray: int, layout: TrayLayout) -> int:
    """Translate a bare rack slot while retaining unloaded and external IDs."""
    rack_tray = layout.raw_slot_to_global(raw_tray)
    if has_ams3h(client.model):
        ams_inputs = layout.ams3h_input_trays(raw_tray)
        if rack_tray is not None and ams_inputs:
            return _resolve_h3c_shared_slot(client, raw_tray, rack_tray, ams_inputs)
        client.state.h3c_shared_slot_feed = None
        if raw_tray == 0 and rack_tray is not None:
            return _resolve_h3c_zero_slot(client, rack_tray)
        client._h3c_zero_external_tray = None
    return raw_tray if rack_tray is None else rack_tray


def _resolve_h3c_shared_slot(client, raw_tray: int, rack_tray: int, ams_inputs: set[int]) -> int:
    """A bare slot on a mixed layout needs evidence from the active extruder."""
    candidates = ams_inputs | {rack_tray}
    if raw_tray == 0:
        candidates.update(RACK_EXTERNAL_IDS)

    generation = client.state.connection_generation
    if client._snow_in_frame and not _h3c_tool_swapping(client):
        snow = client.state.h2d_extruder_snow.get(0)
        client.state.h3c_shared_slot_feed = (generation, raw_tray, snow) if snow in candidates else None

    feed = client.state.h3c_shared_slot_feed
    if feed is not None:
        confirmed_generation, confirmed_slot, tray = feed
        if confirmed_generation == generation and confirmed_slot == raw_tray and tray in candidates:
            client._h3c_zero_external_tray = tray if tray in RACK_EXTERNAL_IDS else None
            return tray

    client.state.h3c_shared_slot_feed = None
    client._h3c_zero_external_tray = None
    return NO_TRAY


def _h3c_tool_swapping(client) -> bool:
    source, target = client._h3c_tool_positions
    return source is not None and target is not None and source != target


def _reported_tool_position(value: object, previous: int | None) -> int | None:
    if type(value) is int or (isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 3):
        return int(value)
    return previous


def _resolve_h3c_zero_slot(client, rack_tray: int) -> int:
    """Distinguish AMS 3H slot one from an external feed on the H3C.

    Both report raw tray zero. The same frame's extruder slot identifies the
    feed when the rack is stable. During a swap it can name the next tool
    early, so keep a previously confirmed external feed while raw zero holds.
    """
    if client._snow_in_frame and not _h3c_tool_swapping(client):
        snow = client.state.h2d_extruder_snow.get(0)
        if snow == rack_tray:
            client._h3c_zero_external_tray = None
        elif snow in RACK_EXTERNAL_IDS:
            client._h3c_zero_external_tray = snow

    confirmed = client._h3c_zero_external_tray
    return rack_tray if confirmed is None else confirmed


def resolve_dual_nozzle_tray(client, slot: int) -> int:
    """Keep the current tray when neither telemetry nor the print places a slot."""
    current = client.state.tray_now
    pending = unexpired_tray_target(client.state)
    if pending is not None:
        client.state.pending_tray_target = None
        if (0 if 128 <= pending <= 191 else pending % 4) == slot:
            return pending
    active = client.state.active_extruder
    snow = client.state.h2d_extruder_snow.get(active)
    snow_slot = (
        snow % 4 if snow is not None and 0 <= snow < 128 else (0 if snow is not None and 128 <= snow <= 191 else -1)
    )
    if snow is not None and snow != 255 and (snow_slot == slot or client._snow_in_frame):
        return snow
    units = []
    for unit, extruder in client.state.ams_extruder_map.items():
        if extruder == active:
            try:
                units.append(int(unit))
            except (TypeError, ValueError):
                continue
    if len(units) != 1 and client._was_running and not client._completion_triggered:
        mapped = client._resolve_local_slot_from_mapping(slot, client.state.raw_data.get("mapping"), units)
        if mapped is not None:
            return mapped
    if len(units) == 1 and 128 <= units[0] <= 191:
        return units[0]
    candidates = [unit for unit in units if 0 <= unit <= 7 or (128 <= unit <= 191 and slot == 0)]
    if len(candidates) == 1:
        unit = candidates[0]
        return unit if unit >= 128 else unit * 4 + slot
    return current
