"""Which nozzle a tray fed, for usage rows that should say so (#474).

The answer comes from the live MQTT state, so it is only as good as the
wiring the printer reports: a single-nozzle machine has no map, and a Filament
Track Switch blanks it because an AMS can then feed either nozzle. Both cases
answer ``None`` — an unknown nozzle is better than an invented one.
"""

from backend.app.utils.tray_ids import EXTERNAL_DEPUTY_ID, EXTERNAL_MAIN_ID


def slot_extruder(wiring: dict | None, ams_id: int | None, tray_id: int | None) -> int | None:
    """The extruder (= nozzle) a tray fed, or ``None`` when the wiring is silent."""
    if not wiring or ams_id is None:
        return None
    if ams_id in (EXTERNAL_DEPUTY_ID, EXTERNAL_MAIN_ID):
        # External inputs invert: ext-L (tray 0) feeds nozzle 1, ext-R nozzle 0.
        return 1 - tray_id if tray_id in (0, 1) else None
    value = wiring.get(str(ams_id))
    return value if isinstance(value, int) else None


def live_slot_extruder(printer_id: int, ams_id: int | None, tray_id: int | None) -> int | None:
    """Nozzle attribution read from the printer's wiring at completion time."""
    from backend.app.services.printer_manager import printer_manager
    from backend.app.services.runout_tray import nozzle_wiring

    return slot_extruder(nozzle_wiring(printer_manager.get_status(printer_id)), ams_id, tray_id)
