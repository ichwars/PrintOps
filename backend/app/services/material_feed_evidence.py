"""Keep policy evidence from complete feed observations, outside merged printer state."""

import time
from dataclasses import dataclass, field

from backend.app.utils.tray_ids import (
    AMS3P_SLOT_COUNT,
    AMS3P_UNIT_ID,
    AmsType,
    ams_type_from_info,
    tray_flag_bit,
    unit_ams_type,
)

# A live connection outlasts individual spool reports. Give those reports the
# same maximum age as the printer's normal connection staleness window.
REPORT_MAX_AGE = 60.0


@dataclass(frozen=True)
class _Report:
    generation: int = -1
    at: float = 0.0
    materials: dict[tuple[int, int], str] = field(default_factory=dict)
    colors: dict[tuple[int, int], str] = field(default_factory=dict)

    def _is_current(self, generation: int) -> bool:
        return self.generation == generation and time.monotonic() - self.at <= REPORT_MAX_AGE

    def get(self, generation: int, unit_id: int, tray_id: int) -> str | None:
        return self.materials.get((unit_id, tray_id)) if self._is_current(generation) else None

    def get_color(self, generation: int, unit_id: int, tray_id: int) -> str | None:
        return self.colors.get((unit_id, tray_id)) if self._is_current(generation) else None


@dataclass
class MaterialFeedEvidence:
    ams: _Report = field(default_factory=_Report)
    ams3p: _Report = field(default_factory=_Report)
    external: _Report = field(default_factory=_Report)

    def observe_ams(self, frame: object, generation: int) -> None:
        if isinstance(frame, dict) and not {"ams", "tray_exist_bits", "ams_exist_bits"} & frame.keys():
            return
        materials, colors = _ams_feeds(frame)
        at = time.monotonic()
        self.ams = _Report(generation, at, materials, colors)
        self.ams3p = _Report(generation, at, _ams3p_feeds(frame, materials))

    def observe_external(self, frame: dict, generation: int) -> None:
        if "vir_slot" not in frame and "vt_tray" not in frame:
            return
        trays = frame.get("vir_slot", frame.get("vt_tray"))
        if isinstance(trays, dict):
            trays = [trays]
        entries = []
        if isinstance(trays, list):
            for tray in trays:
                if not isinstance(tray, dict) or tray.get("exists") is not True:
                    continue
                try:
                    tray_id = int(tray.get("id", 254))
                except (TypeError, ValueError):
                    continue
                if len(trays) == 1 and tray_id == 255:
                    tray_id = 254
                if isinstance(material := tray.get("tray_type"), str) and material.strip():
                    entries.append(((255, tray_id), material))
        self.external = _Report(generation, time.monotonic(), _unique(entries))


def _ams3p_feeds(frame: object, confirmed: dict[tuple[int, int], str]) -> dict[tuple[int, int], str]:
    """The AMS 3P can report all seven tray identities without a presence mask."""
    units = frame.get("ams") if isinstance(frame, dict) else frame
    if not isinstance(units, list) or len(units) != 1:
        return {}
    unit = units[0]
    if (
        not isinstance(unit, dict)
        or unit.get("id") not in (AMS3P_UNIT_ID, str(AMS3P_UNIT_ID))
        or ams_type_from_info(unit.get("info")) != AmsType.ZMULTI_B
        or not isinstance(trays := unit.get("tray"), list)
        or len(trays) != AMS3P_SLOT_COUNT
    ):
        return {}
    slots = set()
    materials = {}
    for tray in trays:
        if not isinstance(tray, dict) or not isinstance(material := tray.get("tray_type"), str):
            return {}
        try:
            slot = int(str(tray.get("id")))
        except ValueError:
            return {}
        slots.add(slot)
        if material.strip():
            materials[(AMS3P_UNIT_ID, slot)] = material.strip()
    if slots != set(range(AMS3P_SLOT_COUNT)):
        return {}
    if isinstance(frame, dict) and "tray_exist_bits" in frame:
        return {key: value for key, value in materials.items() if key in confirmed}
    return materials


def _unique(entries: list[tuple[tuple[int, int], str]]) -> dict[tuple[int, int], str]:
    materials = dict(entries)
    return materials if len(materials) == len(entries) else {}


def _ams_feeds(frame: object) -> tuple[dict[tuple[int, int], str], dict[tuple[int, int], str]]:
    if not isinstance(frame, dict) or not isinstance(units := frame.get("ams"), list):
        return {}, {}
    value = frame.get("tray_exist_bits")
    if type(value) is int:
        bits = value
    elif isinstance(value, (str, bytes, bytearray)):
        try:
            bits = int(value, 16)
        except ValueError:
            return {}, {}
    else:
        return {}, {}
    if bits <= 0:
        return {}, {}
    entries = []
    colors = {}
    for unit in units:
        if not isinstance(unit, dict) or not isinstance(trays := unit.get("tray"), list):
            continue
        for tray in trays:
            if not isinstance(tray, dict):
                continue
            try:
                unit_id, tray_id = int(unit["id"]), int(tray["id"])
                bit = tray_flag_bit(unit_id, tray_id, unit_ams_type(unit_id, unit.get("info")))
            except (KeyError, TypeError, ValueError):
                continue
            if bit is None or bit < 0 or not (bits >> bit & 1):
                continue
            if isinstance(material := tray.get("tray_type"), str) and material.strip():
                slot = (unit_id, tray_id)
                entries.append((slot, material))
                if isinstance(color := tray.get("tray_color"), str):
                    colors[slot] = color
    materials = _unique(entries)
    return materials, colors if materials else {}
