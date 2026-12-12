"""Parse per-slot filament requirements out of a 3MF file.

The scheduler used to own this logic (`PrintScheduler._get_filament_requirements`)
because it ran during dispatch decisions. Extracted here so the VP queue-mode
write path can use the same parser to populate `filament_overrides` /
`required_filament_types` at upload time (#1188 — PrintOps was creating queue
items with no filament fields, which made the scheduler fall through to
model-only matching and dispatch onto whatever printer happened to be free
regardless of loaded colour).

The shape returned here matches the `filament_overrides` JSON shape the
scheduler validates against, minus the `force_color_match` flag — callers
add that themselves based on their own setting.
"""

from __future__ import annotations

import logging
import math
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from backend.app.utils.threemf_tools import extract_nozzle_mapping_from_3mf, read_xml_member, slice_filament_is_used

logger = logging.getLogger(__name__)


def extract_filament_requirements(
    file_path: Path, plate_id: int | None = None, *, require_complete: bool = False
) -> list[dict]:
    """Parse `[{slot_id, type, color, tray_info_idx, used_grams, nozzle_id?}]` from a 3MF.

    Args:
        file_path: Path to the 3MF.
        plate_id: When set, only return filaments used on that plate. When
            None, return every used filament across the file.

    Returns:
        Sorted list (by `slot_id`) of filament dicts. Empty list when the
        3MF is unreadable, missing `Metadata/slice_info.config`, or has no
        filaments matching the plate filter — callers treat that as "no
        requirements" rather than an error so a malformed 3MF doesn't break
        the upload path.
    """
    if not file_path.exists():
        return []

    filaments: list[dict] = []
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            if "Metadata/slice_info.config" not in zf.namelist():
                return []

            if require_complete:
                if plate_id is None or f"Metadata/plate_{plate_id}.gcode" not in zf.namelist():
                    return []
                root = read_xml_member(zf, "Metadata/slice_info.config")
            else:
                content = zf.read("Metadata/slice_info.config").decode()
                root = ET.fromstring(content)  # noqa: S314  # nosec B314

            if plate_id is not None:
                selected_plates = 0
                for plate_elem in root.findall("./plate"):
                    plate_index = None
                    for meta in plate_elem.findall("metadata"):
                        if meta.get("key") == "index":
                            try:
                                plate_index = int(meta.get("value", "0"))
                            except ValueError:
                                pass
                            break
                    if plate_index == plate_id:
                        if require_complete and selected_plates:
                            return []
                        selected_plates += 1
                        _collect_filaments(plate_elem, filaments, require_complete=require_complete)
                        if not require_complete:
                            break
            else:
                # Modern BambuStudio format wraps filaments inside <plate> elements.
                # When no plate filter is requested, collect from every plate and
                # deduplicate by slot_id (first occurrence wins after sort).
                plate_elems = root.findall("./plate")
                if plate_elems:
                    for plate_elem in plate_elems:
                        _collect_filaments(plate_elem, filaments, require_complete=require_complete)
                    # Deduplicate: same slot_id can appear on multiple plates.
                    # Keep the entry with the highest used_grams; ties go to the
                    # first plate (stable after sort + dict insertion order).
                    seen: dict[int, dict] = {}
                    for f in filaments:
                        sid = f["slot_id"]
                        if sid not in seen or f["used_grams"] > seen[sid]["used_grams"]:
                            seen[sid] = f
                    filaments = list(seen.values())
                else:
                    # Older / non-plate-wrapped format: filaments are direct children of root.
                    _collect_filaments(root, filaments, require_complete=require_complete)

            filaments.sort(key=lambda x: x["slot_id"])

            # Dual-nozzle printers (H2D / X2D) — annotate which extruder each
            # slot is fed into. Empty mapping for single-nozzle printers, in
            # which case we just don't add the key.
            nozzle_mapping = extract_nozzle_mapping_from_3mf(zf, plate_id=plate_id)
            if nozzle_mapping:
                for filament in filaments:
                    filament["nozzle_id"] = nozzle_mapping.get(filament["slot_id"])
    except Exception as e:
        logger.warning("Failed to parse filament requirements from %s: %s", file_path, e)
        return []

    return filaments


def overrides_for_plate(overrides: list[dict], file_path: Path | None, plate_id: int | None) -> list[dict]:
    """Keep only overrides for filament slots consumed by the selected plate."""
    if not overrides or plate_id is None or file_path is None or not file_path.exists():
        return overrides

    plate_slots = {f["slot_id"] for f in extract_filament_requirements(file_path, plate_id)}
    if not plate_slots:
        logger.warning(
            "Cannot read filaments for plate %s in %s; keeping all %d override(s)",
            plate_id,
            file_path.name,
            len(overrides),
        )
        return overrides

    narrowed: list[dict] = []
    for override in overrides:
        try:
            slot_id = int(override["slot_id"])
        except (KeyError, TypeError, ValueError):
            narrowed.append(override)
            continue
        if slot_id in plate_slots:
            narrowed.append(override)

    if len(narrowed) != len(overrides):
        logger.info(
            "Plate %s: kept %d of %d filament override(s); the rest belong to other plates",
            plate_id,
            len(narrowed),
            len(overrides),
        )
    return narrowed


def _collect_filaments(parent: ET.Element, into: list[dict], *, require_complete: bool = False) -> None:
    """Walk every `./filament` child under `parent` and append normalised
    entries to `into`. Keep support the slicer marks used at 0.00 g."""
    if require_complete and parent.findall("./mixed_filament"):
        raise ValueError("Mixed filament feed is not independently determined")
    for filament_elem in parent.findall("./filament"):
        filament_id = filament_elem.get("id")
        try:
            used_grams = float(filament_elem.get("used_g", "nan" if require_complete else "0"))
            if require_complete and (not math.isfinite(used_grams) or used_grams < 0):
                raise ValueError("Unknown filament usage")
        except (ValueError, TypeError):
            if require_complete:
                raise
            continue
        if not slice_filament_is_used(filament_elem, used_grams):
            continue
        try:
            if filament_id is None:
                raise ValueError("Missing filament slot")
            slot_id = int(filament_id)
            if require_complete and (slot_id < 1 or any(row["slot_id"] == slot_id for row in into)):
                raise ValueError("Unknown or repeated filament slot")
        except (ValueError, TypeError):
            if require_complete:
                raise
            continue
        into.append(
            {
                "slot_id": slot_id,
                "type": filament_elem.get("type", ""),
                "color": filament_elem.get("color", ""),
                "tray_info_idx": filament_elem.get("tray_info_idx", ""),
                "used_grams": round(used_grams, 1),
            }
        )
