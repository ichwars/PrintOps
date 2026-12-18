"""Live temperature observations used for automatic power-off."""

from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING, TypeGuard

if TYPE_CHECKING:
    from backend.app.services.bambu_state import PrinterState


@dataclass(frozen=True)
class CooldownReading:
    temperature: float
    generation: int
    observed_at: float

    def fresh_temperature(self, generation: int, max_age: float) -> float | None:
        if self.generation == generation and 0 <= monotonic() - self.observed_at <= max_age:
            return self.temperature
        return None


def record_bed_report(state: "PrinterState", raw: object, *, live_report: bool) -> float | None:
    if live_report:
        state.bed_cooldown_reading = None
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return None
    try:
        temperature = float(raw)
    except (ValueError, OverflowError):
        return None
    if not 0 < temperature < 200:
        return None
    if live_report:
        state.bed_cooldown_reading = CooldownReading(temperature, state.connection_generation, monotonic())
    return temperature


_NOZZLE_REPORT_KEYS = frozenset({"nozzle_temper", "nozzle_temper_2", "left_nozzle_temper", "right_nozzle_temper"})


def _dictionary(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _extruder_reports(data: dict) -> list:
    entries = _dictionary(_dictionary(data.get("device")).get("extruder")).get("info")
    return entries if isinstance(entries, list) else []


def begin_nozzle_report(state: "PrinterState", data: dict) -> bool:
    if _NOZZLE_REPORT_KEYS.isdisjoint(data) and not any("temp" in _dictionary(e) for e in _extruder_reports(data)):
        return False
    # Do not keep trusting a cool snapshot across incomplete or malformed new thermal reports.
    state.nozzle_cooldown_reading = None
    return True


def _matches_measurement(temperature: object, raw: object, *, encoded: bool) -> TypeGuard[int | float]:
    if isinstance(raw, bool) or not isinstance(temperature, (int, float)) or not 0 < temperature < 500:
        return False
    if encoded:
        return isinstance(raw, (int, float)) and temperature == (raw % 65_536 if raw > 500 else raw)
    if not isinstance(raw, (int, float, str)):
        return False
    try:
        return temperature == float(raw)
    except ValueError:
        return False


def record_nozzle_report(
    state: "PrinterState", data: dict, temperatures: dict, *, dual_nozzle: bool, mounted_tool: bool
) -> None:
    entries = _extruder_reports(data)
    primary = temperatures.get("nozzle")
    secondary = temperatures.get("nozzle_2")
    raw_primary = data.get("nozzle_temper", data.get("left_nozzle_temper"))
    raw_secondary = data.get("nozzle_temper_2")
    structured = len(entries) >= 2
    if structured:
        # The top-level nozzle temperature may mirror the other nozzle on H2D.
        raw_primary = _dictionary(entries[1]).get("temp")
        raw_secondary = _dictionary(entries[0]).get("temp")
    elif mounted_tool:
        raw_primary = _dictionary(entries[0]).get("temp") if entries else None
    elif "nozzle_temper" not in data:
        raw_secondary = data.get("nozzle_temper_2", data.get("right_nozzle_temper"))

    if not _matches_measurement(primary, raw_primary, encoded=structured or mounted_tool):
        return
    if dual_nozzle or secondary is not None:
        if not _matches_measurement(secondary, raw_secondary, encoded=structured):
            return
        primary = max(primary, secondary)
    state.nozzle_cooldown_reading = CooldownReading(primary, state.connection_generation, monotonic())
