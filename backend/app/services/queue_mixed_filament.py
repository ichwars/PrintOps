"""Recognize Studio's virtual P3C filament slots for the wire mapping."""

import zipfile
import zlib
from pathlib import Path
from xml.etree.ElementTree import Element, ParseError

import defusedxml.ElementTree as ET
from defusedxml.common import DefusedXmlException

from backend.app.services.bambu_state import PrinterState
from backend.app.utils.printer_models import normalize_printer_model, normalize_printer_model_id
from backend.app.utils.tray_ids import EXTERNAL_DEPUTY_ID, TrayLayout

_SLICE_INFO = "Metadata/slice_info.config"
_MAX_SLICE_INFO_BYTES = 2 * 1024 * 1024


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
    if layout.rack or len(layout.units) != len(units):
        return mapping
    if any(not 0 <= unit_id < EXTERNAL_DEPUTY_ID for unit_id, _ in layout.units):
        return mapping

    try:
        with zipfile.ZipFile(source_path) as archive:
            if archive.namelist().count(_SLICE_INFO) != 1:
                return mapping
            with archive.open(_SLICE_INFO) as stream:
                data = stream.read(_MAX_SLICE_INFO_BYTES + 1)
        if len(data) > _MAX_SLICE_INFO_BYTES:
            return mapping
        root = ET.fromstring(data, forbid_dtd=True)
        index = f"metadata[@key='index'][@value='{plate_id}']"
        plates = [plate for plate in root.findall("plate") if plate.find(index) is not None]
        if len(plates) != 1 or len(plates[0].findall("metadata[@key='index']")) != 1:
            return mapping
        padding = _virtual_suffix_length(plates[0], mapping)
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error, ParseError, DefusedXmlException):
        # Older, incomplete and unreadable exports keep their original mapping.
        return mapping

    return [*mapping, *([-1] * padding)] if padding else mapping


def _virtual_suffix_length(plate: Element, mapping: list) -> int:
    declared_maps = plate.findall("metadata[@key='filament_maps']")
    if len(declared_maps) != 1:
        return 0
    nozzle_groups = declared_maps[0].get("value", "").split()
    if len(mapping) >= len(nozzle_groups) or any(group != "1" for group in nozzle_groups):
        return 0

    physical = [int(filament.get("id", "0")) for filament in plate.findall("filament")]
    mixes = plate.findall("mixed_filament")
    virtual = {int(mix.get("id", "0")): mix for mix in mixes}
    all_slots = physical + list(virtual)
    if len(virtual) != len(mixes) or len(set(all_slots)) != len(all_slots):
        return 0
    if any(not 1 <= slot <= len(nozzle_groups) for slot in all_slots):
        return 0

    missing_slots = set(range(len(mapping) + 1, len(nozzle_groups) + 1))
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
