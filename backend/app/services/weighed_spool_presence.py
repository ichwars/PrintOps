"""Fresh AMS presence observations for a SpoolBuddy load reservation."""

from collections.abc import Callable
from dataclasses import dataclass

from backend.app.utils.tray_ids import AmsType, TrayLayout, tray_flag_bit

Slot = tuple[int, int]
IDLE_STATES = ("IDLE", "FINISH")


@dataclass(frozen=True)
class PresenceReport:
    generation: int
    slots: frozenset[Slot]
    candidates: frozenset[Slot]
    present: frozenset[Slot]
    tagged: frozenset[Slot]
    settled: frozenset[Slot]


class WeighedSpoolPresence:
    """Record live print state and watch AMS changes while a load is armed."""

    gcode: tuple[int, str] | None = None
    snapshot: tuple[int, PresenceReport | None] = (0, None)
    listener: Callable[[PresenceReport | None], None] | None = None

    def observe(self, payload: dict, live_report: bool, generation: int) -> None:
        if not live_report or not isinstance(payload, dict):
            return
        data = payload.get("print")
        if not isinstance(data, dict) or data.get("command") not in (None, "push_status"):
            return
        listener = self.listener
        if "gcode_state" in data:
            gcode = data["gcode_state"]
            self.gcode = (generation, gcode) if isinstance(gcode, str) else None
            if listener is not None and gcode not in IDLE_STATES:
                self._record(listener, None)
                return
        ams = data.get("ams")
        if listener is not None and isinstance(ams, dict) and "tray_exist_bits" in ams:
            self._record(listener, parse_report(ams, generation))

    def _record(self, listener: Callable[[PresenceReport | None], None], report: PresenceReport | None) -> None:
        revision, previous = self.snapshot
        if report is None or report != previous:
            # Record on the MQTT thread before dispatching the event-loop callback.
            self.snapshot = (revision + 1, report)
        listener(report)


def parse_report(ams: dict, generation: int) -> PresenceReport | None:
    try:
        # The recorded H2C sends this bitmask even while a tray is still preparing.
        return _parse_complete_report(ams, generation)
    except (KeyError, TypeError, ValueError):
        return None


def _parse_complete_report(ams: dict, generation: int) -> PresenceReport | None:
    bits = _mask(ams["tray_exist_bits"])
    attached = _mask(ams["ams_exist_bits"])
    units = ams["ams"]
    if min(bits, attached) <= 0 or not isinstance(units, list) or not units:
        # The printer can send all-zero masks on shutdown.
        return None
    layout = TrayLayout.from_units(units)
    if len(layout.units) != len(units) or layout.rack:
        return None

    slots: set[Slot] = set()
    candidates: set[Slot] = set()
    present: set[Slot] = set()
    tagged: set[Slot] = set()
    settled: set[Slot] = set()
    covered_bits = 0
    regular_ids = {unit for unit in range(4) if attached & (1 << unit)}
    if regular_ids != {unit for unit, _ in layout.units if unit in range(4)}:
        return None

    for raw, (unit_id, kind) in zip(units, layout.units, strict=True):
        if kind == AmsType.N3S:
            slot_count = 1
        elif unit_id in regular_ids and kind in (AmsType.AMS, AmsType.N3F):
            slot_count = 4
        else:
            return None
        trays = raw["tray"]
        if not isinstance(trays, list) or len(trays) != slot_count:
            return None
        observed = {int(str(tray["id"])) for tray in trays if isinstance(tray, dict)}
        if observed != set(range(slot_count)):
            return None
        for tray in trays:
            tray_id = int(str(tray["id"]))
            key = (unit_id, tray_id)
            bit = tray_flag_bit(unit_id, tray_id, kind)
            if bit is None:
                return None
            covered_bits |= 1 << bit
            slots.add(key)
            if kind == AmsType.N3F:
                candidates.add(key)
            if not bits & (1 << bit):
                continue
            present.add(key)
            rfid = [tray.get("tag_uid"), tray.get("tray_uuid")]
            if any(isinstance(tag, str) and tag.strip().strip("0") for tag in rfid):
                tagged.add(key)
            elif int(str(tray.get("state", 0))) == 11 and all(isinstance(tag, str) for tag in rfid):
                settled.add(key)

    if not candidates or bits & ~covered_bits:
        return None
    return PresenceReport(
        generation, frozenset(slots), frozenset(candidates), frozenset(present), frozenset(tagged), frozenset(settled)
    )


def _mask(value: object) -> int:
    if isinstance(value, str):
        return int(value, 16)
    if type(value) is int:
        return value
    raise ValueError("Invalid AMS mask")
