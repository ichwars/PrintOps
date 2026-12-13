"""Read the current printer tray for an inventory assignment."""

from backend.app.services.ams_slot_presence import _find_tray_in_ams_data
from backend.app.utils.tray_ids import external_tray_id


def assignment_tray(state, ams_id: int, tray_id: int) -> dict | None:
    if not state or not state.raw_data:
        return None
    if ams_id == 255:
        ext_id = external_tray_id(tray_id)
        return next(
            (
                tray
                for tray in state.raw_data.get("vt_tray") or []
                if isinstance(tray, dict) and int(tray.get("id", 254)) == ext_id
            ),
            None,
        )
    ams_data = state.raw_data.get("ams", {})
    ams_list = ams_data.get("ams", []) if isinstance(ams_data, dict) else ams_data if isinstance(ams_data, list) else []
    return _find_tray_in_ams_data(ams_list, ams_id, tray_id)
