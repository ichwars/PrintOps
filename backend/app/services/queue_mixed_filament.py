"""Recognize Studio's virtual P3C filament slots for the wire mapping."""

import json
import zipfile
import zlib
from pathlib import Path
from xml.etree.ElementTree import Element, ParseError

import defusedxml.ElementTree as ET
from defusedxml.common import DefusedXmlException

from backend.app.services.bambu_state import PrinterState
from backend.app.services.material_feed_evidence import p3c_ams_units
from backend.app.utils.printer_models import normalize_printer_model, normalize_printer_model_id
from backend.app.utils.tray_ids import AMS3P_SLOT_COUNT, AMS3P_UNIT_ID, EXTERNAL_DEPUTY_ID, AmsType, TrayLayout

_SLICE_INFO = "Metadata/slice_info.config"
_PROJECT_SETTINGS = "Metadata/project_settings.config"
_MAX_METADATA_BYTES = 2 * 1024 * 1024


def pad_p3c_mixed_ams_mapping(
    mapping,
    source_path: Path,
    plate_id: int,
    printer_model: str | None,
    use_ams: bool,
    status: PrinterState | None,
):
    """Append placeholders for a proven virtual suffix, retaining the stored mapping."""
    if not use_ams or not isinstance(mapping, list) or not mapping:
        return mapping
    if normalize_printer_model(normalize_printer_model_id(printer_model)) != "P3C":
        return mapping
    if status is None or not status.connected:
        return mapping
    units = status.raw_data.get("ams")
    if not isinstance(units, list) or not units:
        return mapping
    layout = TrayLayout.from_units(unit for unit in units if isinstance(unit, dict))
    if len(layout.units) != len(units) or any(not 0 <= unit_id < EXTERNAL_DEPUTY_ID for unit_id, _ in layout.units):
        return mapping
    if layout.rack or any(unit_id == AMS3P_UNIT_ID for unit_id, _ in layout.units):
        if layout.rack_units != ((AMS3P_UNIT_ID, AmsType.ZMULTI_B),) or p3c_ams_units(units) is None:
            return mapping

    try:
        with zipfile.ZipFile(source_path) as archive:
            data = _read_metadata(archive, _SLICE_INFO)
            project_data = _read_metadata(archive, _PROJECT_SETTINGS) if layout.rack else None
        if data is None or (layout.rack and project_data is None):
            return mapping
        root = ET.fromstring(data, forbid_dtd=True)
        index = f"metadata[@key='index'][@value='{plate_id}']"
        plates = [plate for plate in root.findall("plate") if plate.find(index) is not None]
        if len(plates) != 1 or len(plates[0].findall("metadata[@key='index']")) != 1:
            return mapping
        padding = (
            _ams3p_virtual_suffix_length(plates[0], mapping, project_data, layout, status)
            if project_data is not None
            else _virtual_suffix_length(plates[0], mapping)
        )
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error, ParseError, DefusedXmlException):
        # Older, incomplete and unreadable exports keep their original mapping.
        return mapping

    return [*mapping, *([-1] * padding)] if padding else mapping


def _virtual_suffix_length(plate: Element, mapping: list) -> int:
    slot_count = _plate_filament_count(plate)
    if len(mapping) >= slot_count:
        return 0

    physical = [int(filament.get("id", "0")) for filament in plate.findall("filament")]
    mixes = plate.findall("mixed_filament")
    virtual = {int(mix.get("id", "0")): mix for mix in mixes}
    all_slots = physical + list(virtual)
    if len(virtual) != len(mixes) or len(set(all_slots)) != len(all_slots):
        return 0
    if any(not 1 <= slot <= slot_count for slot in all_slots):
        return 0

    missing_slots = set(range(len(mapping) + 1, slot_count + 1))
    if not missing_slots.issubset(virtual):
        return 0
    physical_slots = set(physical)
    for slot in missing_slots:
        components = {int(part) for part in virtual[slot].get("components", "").split(",")}
        if len(components) < 2 or not components.issubset(physical_slots):
            return 0
        if any(not 0 <= int(str(mapping[part - 1])) < EXTERNAL_DEPUTY_ID for part in components):
            return 0
    return len(missing_slots)


def _read_metadata(archive: zipfile.ZipFile, name: str) -> bytes | None:
    if archive.namelist().count(name) != 1:
        return None
    with archive.open(name) as stream:
        data = stream.read(_MAX_METADATA_BYTES + 1)
    return data if len(data) <= _MAX_METADATA_BYTES else None


def _plate_filament_count(plate: Element) -> int:
    declared_maps = plate.findall("metadata[@key='filament_maps']")
    if len(declared_maps) != 1:
        return 0
    nozzle_groups = declared_maps[0].get("value", "").split()
    return len(nozzle_groups) if all(group == "1" for group in nozzle_groups) else 0


def _ams3p_virtual_suffix_length(
    plate: Element, mapping: list, project_data: bytes, layout: TrayLayout, status: PrinterState
) -> int:
    """Check the project-wide virtual suffix against the selected plate and the observed AMS 3P."""
    slot_count = _plate_filament_count(plate)
    if len(mapping) >= slot_count:
        return 0

    project = json.loads(project_data, object_pairs_hook=_unique_project_fields)
    if not isinstance(project, dict):
        return 0
    flags = project.get("filament_is_mixed")
    colors = project.get("filament_colour")
    recipes = project.get("filament_mixed_components")
    if (
        not isinstance(flags, list)
        or not isinstance(colors, list)
        or not isinstance(recipes, list)
        or not len(flags) == len(colors) == len(recipes) == slot_count
    ):
        return 0
    flags = [str(flag) for flag in flags]
    physical_count = flags.count("0")
    expected_flags = ["0"] * physical_count + ["1"] * (slot_count - physical_count)
    if not 2 <= physical_count <= AMS3P_SLOT_COUNT or flags != expected_flags:
        return 0

    # A queue entry may already have some virtual placeholders. Physical entries
    # keep their positions and must describe real, distinct observed trays.
    wire_mapping = [int(str(value)) for value in mapping]
    if len(wire_mapping) < physical_count or any(value != -1 for value in wire_mapping[physical_count:]):
        return 0

    physical_slots = set(range(1, physical_count + 1))
    virtual_slots = set(range(physical_count + 1, slot_count + 1))
    components = {slot: _recipe_components(recipes[slot - 1]) for slot in virtual_slots}
    if any(len(parts) < 2 or not set(parts).issubset(physical_slots) for parts in components.values()):
        return 0

    used_physical = [int(element.get("id", "0")) for element in plate.findall("filament")]
    used_mixes = plate.findall("mixed_filament")
    used_slots = set(used_physical)
    if not used_mixes or len(used_physical) != len(used_slots) or not used_slots.issubset(physical_slots):
        return 0
    mix_ids = [int(mix.get("id", "0")) for mix in used_mixes]
    if len(set(mix_ids)) != len(mix_ids) or not set(mix_ids).issubset(virtual_slots):
        return 0
    for slot, mix in zip(mix_ids, used_mixes, strict=True):
        parts = components[slot]
        if _recipe_components(mix.get("components")) != parts or not set(parts).issubset(used_slots):
            return 0

    if any(wire_mapping[slot - 1] == -1 for slot in used_physical):
        return 0
    trays = [tray for tray in wire_mapping[:physical_count] if tray != -1]
    if len(trays) != len(set(trays)):
        return 0
    evidence = status.material_feed_evidence.ams3p
    for tray in trays:
        rack_slot = layout.rack_slot(tray)
        if rack_slot is None or evidence.get(status.connection_generation, *rack_slot) is None:
            return 0
    return slot_count - len(mapping)


def _unique_project_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate project settings")
    return fields


def _recipe_components(value: object) -> tuple[int, ...]:
    if not isinstance(value, str):
        return ()
    components = tuple(int(part) for part in value.split(","))
    return components if len(set(components)) == len(components) else ()
