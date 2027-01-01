"""Which nozzle a tray fed, for usage rows that should say so (#474).

The answer comes from the live MQTT state, so it is only as good as the wiring
the printer reports: a single-nozzle machine has no second nozzle to attribute
to — and it does report a map, with every AMS on nozzle 0 — while a Filament
Track Switch blanks the map because an AMS can then feed either nozzle. Those
cases answer ``None``; an unknown nozzle is better than an invented one.
"""

from backend.app.utils.tray_ids import EXTERNAL_DEPUTY_ID, EXTERNAL_MAIN_ID


def slot_extruder(
    wiring: dict | None,
    ams_id: int | None,
    tray_id: int | None,
    nozzle_count: int | None = None,
) -> int | None:
    """The extruder (= nozzle) a tray fed, or ``None`` when it cannot be known."""
    if not wiring or ams_id is None:
        return None
    if nozzle_count is not None and nozzle_count < 2:
        return None
    if ams_id in (EXTERNAL_DEPUTY_ID, EXTERNAL_MAIN_ID):
        # External inputs invert: ext-L (tray 0) feeds nozzle 1, ext-R nozzle 0.
        # Only on a machine that has a second nozzle to feed, and only when the
        # capability is known — the map alone does not prove one.
        if nozzle_count != 2 or tray_id not in (0, 1):
            return None
        return 1 - tray_id
    value = wiring.get(str(ams_id))
    return value if isinstance(value, int) else None


def live_slot_extruder(printer_id: int, ams_id: int | None, tray_id: int | None) -> int | None:
    """Nozzle attribution read from the printer's wiring at completion time."""
    from backend.app.services.printer_manager import printer_manager
    from backend.app.services.runout_tray import nozzle_wiring

    status = printer_manager.get_status(printer_id)
    if status is None:
        return None
    # Same capability signal the app uses to detect a dual-nozzle machine: only
    # those report a second nozzle temperature.
    dual = "nozzle_2" in (getattr(status, "temperatures", None) or {})
    return slot_extruder(nozzle_wiring(status), ams_id, tray_id, nozzle_count=2 if dual else 1)
