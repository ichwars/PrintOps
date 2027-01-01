"""Resolve automatic drying parameters from configured material presets."""

from collections.abc import Iterable, Mapping

from backend.app.services.ams_slot_presence import spool_present

# Match the existing per-material settings editor and the supported AMS ceilings.
_MAX_PRESET_TEMPERATURE = {"n3f": 65, "n3s": 85}


def reject_duplicate_preset_keys(pairs: Iterable[tuple[str, object]]) -> dict[str, object]:
    """Mark ambiguous JSON fields or rows unusable instead of picking the last value."""
    unique: dict[str, object] = {}
    for key, value in pairs:
        unique[key] = None if key in unique else value
    return unique


def _material_key(value: object) -> str:
    return " ".join(value.upper().split()) if isinstance(value, str) else ""


def _material_parameters(
    material: str,
    module_type: str,
    configured: Mapping[str, object],
    defaults: Mapping[str, Mapping[str, int]],
) -> tuple[int, int, str] | None:
    base = material.split()[0]
    duration_key = f"{module_type}_hours"
    bounds = {module_type: (30, _MAX_PRESET_TEMPERATURE[module_type]), duration_key: (1, 24)}
    values = dict(defaults.get(base, {}))

    for name in dict.fromkeys((base, material)):
        row = configured.get(name, {})
        if not isinstance(row, dict):
            return None
        for field, (lower, upper) in bounds.items():
            if field not in row:
                continue
            value = row[field]
            if type(value) is not int or not lower <= value <= upper:
                return None
            if name != base and field == module_type and field in values:
                # A variant can request less heat, but it does not lift the base material limit.
                value = min(values[field], value)
            values[field] = value

    if module_type not in values or duration_key not in values:
        return None
    return values[module_type], values[duration_key], base


def _fallback_material(tray: dict, fallback_materials: Mapping[int, str] | None) -> str:
    """Material the inventory knows for this slot, when the AMS reports none."""
    if not fallback_materials:
        return ""
    tray_id = tray.get("id")
    if isinstance(tray_id, str) and tray_id.isascii() and tray_id.isdecimal():
        tray_id = int(tray_id)
    if type(tray_id) is not int:
        return ""
    return _material_key(fallback_materials.get(tray_id))


def plan_automatic_drying(
    trays: list[dict],
    module_type: str,
    presets: Mapping[str, object],
    defaults: Mapping[str, Mapping[str, int]],
    fallback_materials: Mapping[int, str] | None = None,
) -> tuple[int, int, str] | None:
    """Choose the lowest allowed temperature and longest time of all loaded trays.

    ``fallback_materials`` maps a tray-local slot to the material of the spool
    assigned there in the inventory. It is consulted only when the AMS reports
    no material of its own — a third-party spool without RFID is still assigned
    here, and without it the unit would never be dried (#453).
    """
    if module_type not in _MAX_PRESET_TEMPERATURE:
        return None

    configured = reject_duplicate_preset_keys((_material_key(key), value) for key, value in presets.items())

    parameters = []
    for tray in trays:
        present = spool_present(tray)
        if present is False:
            continue
        reported = tray.get("tray_type")
        material = _material_key(reported)
        if not material:
            if reported is not None and not isinstance(reported, str):
                return None
            material = _fallback_material(tray, fallback_materials)
            if not material:
                if present is True:
                    return None
                continue
        params = _material_parameters(material, module_type, configured, defaults)
        if params is None:
            return None
        parameters.append(params)

    if not parameters:
        return None
    temperature, _, filament = min(parameters, key=lambda params: params[0])
    duration = max(params[1] for params in parameters)
    return temperature, duration, filament
