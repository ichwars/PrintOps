"""Validate sidecar slice output before PrintOps stores or dispatches it."""

from __future__ import annotations

import io
import json
import logging
import zipfile

from backend.app.schemas.slicer import PresetRef
from backend.app.utils.archive_budget import ArchiveBudgetError, read_json_member

logger = logging.getLogger(__name__)

_PROJECT_SETTINGS = "Metadata/project_settings.config"
_START_GCODE_MARKER = "gcode_claim_action"
_GCODE_SCAN_BYTES = 4 * 1024 * 1024
_UNDEFINED_VENDOR = "(Undefined)"


def _as_text(value: object) -> str:
    if isinstance(value, list):
        return "".join(str(item) for item in value)
    return "" if value is None else str(value)


def _project_settings(content: bytes) -> dict | None:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            settings = read_json_member(archive, _PROJECT_SETTINGS)
    except (
        ArchiveBudgetError,
        KeyError,
        OSError,
        zipfile.BadZipFile,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ) as exc:
        logger.debug("Slice output check skipped: cannot read %s (%s)", _PROJECT_SETTINGS, exc)
        return None
    return settings if isinstance(settings, dict) else None


# The flows a local machine profile may declare for its one extruder: the one
# PrintOps checked before E3D High Flow existed, and the E3D one since (#438).
_IMPORTED_FLOW_DECLARATIONS = (["High Flow"], ["E3D High Flow"])


def imported_high_flow_profile(ref: PresetRef | None, printer_json: str | None) -> bool:
    """Recognise an explicit single-extruder flow of a local machine profile.

    ``["High Flow"]`` was the only flow a caller could import before E3D High
    Flow existed; a profile that declares either one is checked against the
    slice result, so a sidecar that ignores it cannot hand the printer a file
    the start check refuses (HMS 0500-803C).
    """
    if ref is None or ref.source != "local" or not printer_json:
        return False
    try:
        profile = json.loads(printer_json)
    except (ValueError, RecursionError):
        return False
    if not isinstance(profile, dict):
        return False
    return profile.get("nozzle_volume_type") in _IMPORTED_FLOW_DECLARATIONS


def start_gcode_is_missing(content: bytes, *, export_3mf: bool) -> bool:
    """Return true only when output conclusively lacks Bambu start G-code."""
    if not content:
        return False
    if not export_3mf:
        head = content[:_GCODE_SCAN_BYTES].decode("utf-8", errors="ignore")
        return bool(head) and _START_GCODE_MARKER not in head
    settings = _project_settings(content)
    if settings is None or "machine_start_gcode" not in settings:
        return False
    return _START_GCODE_MARKER not in _as_text(settings["machine_start_gcode"])


def unresolved_filament_slots(content: bytes, *, export_3mf: bool) -> list[int]:
    """Return 1-indexed slots for which the slicer inherited no preset."""
    if not content or not export_3mf:
        return []
    settings = _project_settings(content)
    if settings is None:
        return []
    vendors = settings.get("filament_vendor")
    filament_ids = settings.get("filament_ids")
    if not isinstance(vendors, list) or not isinstance(filament_ids, list):
        return []
    return [
        index + 1
        for index, (vendor, filament_id) in enumerate(zip(vendors, filament_ids, strict=False))
        if _as_text(vendor).strip() == _UNDEFINED_VENDOR and not _as_text(filament_id).strip()
    ]


def missing_start_gcode_message(printer_preset_name: str) -> str:
    return (
        f"The slicer returned a file with no printer start G-code for '{printer_preset_name}'. "
        "Printing it would heat the printer and extrude nothing, so it was not saved. "
        "Update the slicer sidecar image and slice again; older images cannot resolve "
        "the companion profile containing the full start G-code."
    )


def unresolved_filament_message(slots: list[int], preset_names: list[str | None]) -> str:
    parts = []
    for slot in slots:
        name = preset_names[slot - 1] if slot <= len(preset_names) else ""
        parts.append(f"slot {slot} ({name})" if name else f"slot {slot}")
    return (
        f"The slicer could not resolve the filament preset for {', '.join(parts)} and silently "
        "substituted its built-in PLA defaults. The unsafe output was not saved. Install the latest "
        "slicer sidecar image or choose one of its bundled presets, then slice again."
    )


def _flow_list(value: object) -> list[str] | None:
    """The ``nozzle_volume_type`` setting as a list of names, or None."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not value:
        return None
    return [str(item) for item in value if isinstance(item, (str, int, float))]


def nozzle_volume_type_mismatch(settings: dict, expected: list[str]) -> str | None:
    """Return a user-facing reason when a 3MF is cut for another nozzle flow.

    A missing key means the slicer's own Standard default, so a result sliced
    for Standard is not wrong without it. Anything that names a High Flow, E3D
    High Flow or an otherwise different list is a positive mismatch and would
    make the printer warn at the start of the print (HMS 0500-803C).
    """
    actual = _flow_list(settings.get("nozzle_volume_type"))
    known = actual is not None
    if actual is None:
        actual = ["Standard"]
    if actual == expected:
        return None
    if not known and all(flow == "Standard" for flow in expected):
        return None
    wanted = ", ".join(expected)
    got = ", ".join(actual) if known else "no nozzle flow"
    return (
        f"The slicer returned a file for {got} instead of the selected {wanted}. "
        "Check the imported machine profile and the slicer sidecar, then slice again."
    )


def slicer_output_error(
    content: bytes,
    *,
    export_3mf: bool,
    printer_preset_name: str | None,
    filament_preset_names: list[str | None],
    require_high_flow: bool = False,
    expected_nozzle_volume_type: list[str] | None = None,
) -> str | None:
    """Return a user-facing reason when a sidecar result is not print-ready."""
    expected = list(expected_nozzle_volume_type) if expected_nozzle_volume_type else None
    if expected is None and require_high_flow:
        expected = ["High Flow"]
    if expected and export_3mf:
        settings = _project_settings(content)
        if settings is None:
            if any(flow != "Standard" for flow in expected):
                return (
                    "The slicer result could not be checked for its nozzle flow. "
                    f"Expected {', '.join(expected)}. Check the slicer sidecar and slice again."
                )
        else:
            mismatch = nozzle_volume_type_mismatch(settings, expected)
            if mismatch:
                return mismatch
    if printer_preset_name and start_gcode_is_missing(content, export_3mf=export_3mf):
        return missing_start_gcode_message(printer_preset_name)
    unresolved = unresolved_filament_slots(content, export_3mf=export_3mf)
    unresolved_standard = [
        slot for slot in unresolved if slot <= len(filament_preset_names) and filament_preset_names[slot - 1]
    ]
    if unresolved_standard:
        return unresolved_filament_message(unresolved_standard, filament_preset_names)
    return None
