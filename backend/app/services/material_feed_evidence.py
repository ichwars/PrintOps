"""Keep policy evidence from complete feed observations, outside merged printer state."""

import time
from dataclasses import dataclass, field, replace

from backend.app.utils.tray_ids import (
    AMS3P_SLOT_COUNT,
    AMS3P_UNIT_ID,
    AMS_HT_IDS,
    AmsType,
    ams_type_from_info,
    tray_flag_bit,
    unit_ams_type,
)

# A live connection outlasts individual spool reports. Give those reports the
# same maximum age as the printer's normal connection staleness window.
REPORT_MAX_AGE = 60.0

# Bambu Studio's DevAms::IsExist uses bits 0–3 for regular AMS units,
# 4–11 for AMS-HT units and 14 for the AMS 3P. The #3737 capture matches.
_AMS3P_UNIT_BIT = 1 << 14
_P3C_UNIT_BITS = _AMS3P_UNIT_BIT | ((1 << 12) - 1)


@dataclass(frozen=True)
class _Report:
    generation: int = -1
    at: float = 0.0
    materials: dict[tuple[int, int], str] = field(default_factory=dict)
    colors: dict[tuple[int, int], str] = field(default_factory=dict)
    identities: dict[tuple[int, int], tuple[str | None, str | None]] = field(default_factory=dict)

    def _is_current(self, generation: int) -> bool:
        return self.generation == generation and time.monotonic() - self.at <= REPORT_MAX_AGE

    def get(self, generation: int, unit_id: int, tray_id: int) -> str | None:
        return self.materials.get((unit_id, tray_id)) if self._is_current(generation) else None

    def get_color(self, generation: int, unit_id: int, tray_id: int) -> str | None:
        return self.colors.get((unit_id, tray_id)) if self._is_current(generation) else None

    def get_identity(self, generation: int, unit_id: int, tray_id: int) -> tuple[str | None, str | None] | None:
        return self.identities.get((unit_id, tray_id)) if self._is_current(generation) else None


@dataclass
class MaterialFeedEvidence:
    ams: _Report = field(default_factory=_Report)
    ams3p: _Report = field(default_factory=_Report)
    external: _Report = field(default_factory=_Report)

    def observe_ams(self, frame: object, generation: int) -> None:
        if isinstance(frame, dict) and not {"ams", "tray_exist_bits", "ams_exist_bits"} & frame.keys():
            return
        materials, colors, identities = _ams_feeds(frame)
        at = time.monotonic()
        self.ams = _Report(generation, at, materials, colors, identities)
        self.ams3p = _ams3p_report(frame, self.ams3p, generation, at)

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


def p3c_ams_units(units: object) -> dict[int, dict] | None:
    """Identify distinct P3C units before trusting evidence for the AMS 3P."""
    if not isinstance(units, list) or not units:
        return None
    identified = {}
    for unit in units:
        if not isinstance(unit, dict):
            return None
        try:
            unit_id = int(str(unit.get("id")))
        except ValueError:
            return None
        if unit_id in identified:
            return None
        info = unit.get("info")
        kind = ams_type_from_info(info)
        if unit_id == AMS3P_UNIT_ID:
            valid = kind == AmsType.ZMULTI_B
        elif unit_id in AMS_HT_IDS:
            valid = info is None or kind == AmsType.N3S
        else:
            valid = 0 <= unit_id <= 3 and (info is None or kind in (AmsType.AMS, AmsType.AMS_LITE, AmsType.N3F))
        if not valid or ("ams_type" in unit and unit["ams_type"] != unit_ams_type(unit_id, info)):
            return None
        identified[unit_id] = unit
    return identified


def _read_mask(value: object) -> int | None:
    if type(value) is int:
        return value
    if isinstance(value, (str, bytes, bytearray)):
        try:
            return int(value, 16)
        except ValueError:
            pass
    return None


def _ams3p_report(frame: object, previous: _Report, generation: int, at: float) -> _Report:
    tray_mask = None
    if isinstance(frame, dict):
        units = p3c_ams_units(frame["ams"]) if "ams" in frame else {}
        if "ams_exist_bits" in frame:
            unit_mask = _read_mask(frame["ams_exist_bits"])
            if unit_mask is None or not unit_mask & _AMS3P_UNIT_BIT or unit_mask & ~_P3C_UNIT_BITS:
                return _Report()
        if "tray_exist_bits" in frame:
            tray_mask = _read_mask(frame["tray_exist_bits"])
            if tray_mask is None or tray_mask < 0:
                return _Report()
    else:
        units = p3c_ams_units(frame)
    if units is None:
        return _Report()

    unit = units.get(AMS3P_UNIT_ID)
    if unit is not None:
        report = _Report(generation, at, _ams3p_feeds(unit))
    elif previous._is_current(generation):
        # Unrelated unit updates can retain evidence, but cannot renew it.
        report = previous
    else:
        return _Report()
    if tray_mask is None:
        return report
    return replace(
        report,
        materials={
            (unit_id, tray_id): material
            for (unit_id, tray_id), material in report.materials.items()
            if (bit := tray_flag_bit(unit_id, tray_id, AmsType.ZMULTI_B)) is not None and tray_mask >> bit & 1
        },
    )


def _ams3p_feeds(unit: dict) -> dict[tuple[int, int], str]:
    """The AMS 3P can report all seven tray identities without a presence mask."""
    trays = unit.get("tray")
    if not isinstance(trays, list) or len(trays) != AMS3P_SLOT_COUNT:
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
        if material.strip() and tray.get("exists") is not False:
            materials[(AMS3P_UNIT_ID, slot)] = material.strip()
    if slots != set(range(AMS3P_SLOT_COUNT)):
        return {}
    return materials


def _unique(entries: list[tuple[tuple[int, int], str]]) -> dict[tuple[int, int], str]:
    materials = dict(entries)
    return materials if len(materials) == len(entries) else {}


def _ams_feeds(frame: object):
    if not isinstance(frame, dict) or not isinstance(units := frame.get("ams"), list):
        return {}, {}, {}
    bits = _read_mask(frame.get("tray_exist_bits"))
    if bits is None or bits <= 0:
        return {}, {}, {}
    entries = []
    colors = {}
    identities = {}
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
                uuid, uid = tray.get("tray_uuid"), tray.get("tag_uid")
                if isinstance(uuid, str) or isinstance(uid, str):
                    identities[slot] = (uuid if isinstance(uuid, str) else None, uid if isinstance(uid, str) else None)
    materials = _unique(entries)
    return materials, colors if materials else {}, identities if materials else {}
