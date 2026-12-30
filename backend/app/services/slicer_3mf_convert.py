"""Per-slice 3MF input normalisation for the slicer pipeline.

The shared project-setting sanitizer removes known inherit/index markers before
preview and real slices. :func:`substitute_unused_plate_filaments` rewrites unused
filament slots so they don't trip BambuStudio's temperature validator. The original goal of
this module — a two-pass cross-nozzle-class config-splice (#1493) — was
replaced by a simpler approach: forwarding the sidecar's existing
``--arrange`` flag (see ``slicer_api.SlicerApiService.slice_with_profiles``
and ``_run_slicer_with_fallback`` in ``api/routes/library.py``). BambuStudio
itself reconciles the embedded ``project_settings.config`` against the
target printer when ``--arrange`` is on, so PrintOps never has to reproduce
that schema logic locally.
"""

from __future__ import annotations

import json
import logging
import re
import zipfile
from io import BytesIO
from xml.etree import ElementTree as ET

from backend.app.utils.archive_budget import (
    DEFAULT_ARCHIVE_BUDGET,
    MAX_3MF_PLATES,
    MAX_UPLOAD_BYTES,
    ArchiveBudgetError,
    parse_xml_payload,
    read_json_member,
    read_text_member,
    read_xml_member,
    read_zip_member,
    validate_zip_archive,
)

logger = logging.getLogger(__name__)

_PROJECT_SETTINGS_PATH = "Metadata/project_settings.config"
_MODEL_SETTINGS_PATH = "Metadata/model_settings.config"
_SLICE_INFO_PATH = "Metadata/slice_info.config"


# Marker meanings are field-specific. Zero is a valid current-extruder setting
# for support/interface fields; only wall/infill indexes need compatibility
# cleanup for OrcaSlicer versions using the older one-based index scheme.
PROJECT_SETTINGS_SENTINELS = {
    "raft_first_layer_expansion": "-1",
    "tree_support_wall_count": "-1",
    "prime_tower_brim_width": "-1",
    "wall_filament": "0",
    "sparse_infill_filament": "0",
    "solid_infill_filament": "0",
}
PROJECT_SETTINGS_INHERIT_KEYS = frozenset(key for key, marker in PROJECT_SETTINGS_SENTINELS.items() if marker == "-1")


def _is_project_setting_sentinel(value: object, marker: str) -> bool:
    # bool is an int subclass: False must not be interpreted as an index zero.
    return not isinstance(value, bool) and isinstance(value, (str, int)) and str(value) == marker


def sanitize_project_settings_sentinels(zip_bytes: bytes) -> bytes:
    """Remove only a known key's exact inherit/active-filament marker.

    Keep valid support/interface index zero ("current extruder"), real negative
    offsets and explicit index assignments. The original archive/member/JSON
    budgets apply both to parsing settings and copying unaffected entries.
    Invalid inputs or unchanged settings preserve the input bytes verbatim.
    """
    if len(zip_bytes) > MAX_UPLOAD_BYTES:
        return zip_bytes
    try:
        with zipfile.ZipFile(BytesIO(zip_bytes), "r") as zin:
            validate_zip_archive(zin)
            if _PROJECT_SETTINGS_PATH not in zin.namelist():
                return zip_bytes
            try:
                config = read_json_member(zin, _PROJECT_SETTINGS_PATH)
            except (ArchiveBudgetError, ValueError, UnicodeDecodeError):
                return zip_bytes
            if not isinstance(config, dict):
                return zip_bytes
            removed = {
                key: marker
                for key, marker in PROJECT_SETTINGS_SENTINELS.items()
                if _is_project_setting_sentinel(config.get(key), marker)
            }
            if not removed:
                return zip_bytes
            for key in removed:
                config.pop(key, None)
            patched = json.dumps(config)
            logger.info(
                "3MF sanitiser: removed known setting markers %s — slicer will use its defaults",
                sorted(f"{key}={marker}" for key, marker in removed.items()),
            )
            dst = BytesIO()
            with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
                for item in zin.infolist():
                    if item.filename == _PROJECT_SETTINGS_PATH:
                        zout.writestr(item, patched)
                    else:
                        zout.writestr(item, read_zip_member(zin, item))
            result = dst.getvalue()
            return result if len(result) <= MAX_UPLOAD_BYTES else zip_bytes
    except (ArchiveBudgetError, zipfile.BadZipFile, OSError):
        return zip_bytes


def count_plates_in_3mf(zip_bytes: bytes) -> int:
    """Return the number of plates the source 3MF defines, or ``0`` if the
    file isn't a parseable 3MF / has no plate metadata. Used by the
    cross-class slice-all loop (#1493) to know how many ``--slice N``
    calls to dispatch before merging the per-plate outputs back into one
    multi-plate 3MF.
    """
    try:
        with zipfile.ZipFile(BytesIO(zip_bytes), "r") as zf:
            validate_zip_archive(zf)
            if _MODEL_SETTINGS_PATH not in zf.namelist():
                return 0
            xml = read_text_member(zf, _MODEL_SETTINGS_PATH, errors="replace")
    except (zipfile.BadZipFile, ArchiveBudgetError, OSError, KeyError):
        return 0
    # Count ``<metadata key="plater_id" value="..."/>`` entries — each
    # ``<plate>`` element carries exactly one. Cheap and tolerant of the
    # full schema (no need to parse the whole XML, which is large and may
    # contain CDATA quirks).
    return min(len(re.findall(r'<metadata key="plater_id" value="(\d+)"', xml)), MAX_3MF_PLATES)


def plates_with_objects(zip_bytes: bytes) -> list[int]:
    """Return the plate numbers that carry at least one object.

    A ``one_file_per_plate`` slice-all (#3542) saves one file per plate, which
    is only worth a file where something sits on the bed: a project can define
    an empty plate, and slicing it would leave an empty file in the library.
    Answers in ascending order, and an empty list when the file can't be read,
    so the caller falls back to every plate it counted instead of guessing.
    """
    try:
        with zipfile.ZipFile(BytesIO(zip_bytes), "r") as zf:
            validate_zip_archive(zf)
            if _MODEL_SETTINGS_PATH not in zf.namelist():
                return []
            root = read_xml_member(zf, _MODEL_SETTINGS_PATH)
    except (zipfile.BadZipFile, ArchiveBudgetError, OSError, ET.ParseError):
        return []
    plates: list[int] = []
    for plate in root.findall(".//plate"):
        marker = plate.find("metadata[@key='plater_id']")
        try:
            plater_id = int(marker.get("value", "")) if marker is not None else 0
        except ValueError:
            continue
        if not 0 < plater_id <= MAX_3MF_PLATES:
            continue
        # A plate with no <model_instance> is empty: nothing to slice there.
        if not plate.findall("model_instance") or plater_id in plates:
            continue
        plates.append(plater_id)
    return sorted(plates)


def extract_source_printer_model(zip_bytes: bytes) -> str | None:
    """Return the canonical short model code (e.g. ``"X1C"``, ``"H2D"``) for
    the 3MF's embedded ``printer_model`` field, or ``None`` if the input
    isn't a 3MF, has no embedded settings, the field is missing, or the
    model isn't recognised. Canonicalisation goes through
    :func:`normalize_printer_model`, which strips the ``"Bambu Lab "``
    vendor prefix and maps long display names to the short codes that
    :func:`is_dual_nozzle_model` matches against (the raw field is
    ``"Bambu Lab H2D"``, not ``"H2D"``).
    """
    from backend.app.utils.printer_models import normalize_printer_model

    try:
        with zipfile.ZipFile(BytesIO(zip_bytes), "r") as zf:
            validate_zip_archive(zf)
            if _PROJECT_SETTINGS_PATH not in zf.namelist():
                return None
            cfg = read_json_member(zf, _PROJECT_SETTINGS_PATH)
    except (zipfile.BadZipFile, ArchiveBudgetError, ValueError, UnicodeDecodeError, OSError, KeyError):
        return None
    if not isinstance(cfg, dict):
        return None
    raw = cfg.get("printer_model")
    if not raw:
        return None
    canonical = normalize_printer_model(str(raw))
    return canonical or None


_SLICER_METADATA_VALUE_LINE = re.compile(rb'([ \t]*<metadata key="[^"]*" value=")(.*)("\s*/>[ \t\r]*)')
_FILAMENT_SEQUENCE_PATH = "Metadata/filament_sequence.json"
_GCODE_RELS_PATH = "Metadata/_rels/model_settings.config.rels"
_GCODE_PATH_PATTERN = re.compile(r"Metadata/plate_[0-9]+\.gcode")
_RELATIONSHIP_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_GCODE_RELATIONSHIP = "http://schemas.bambulab.com/package/2021/gcode"


def repair_sliced_model_settings(archive_bytes: bytes) -> bytes:
    """Make CLI-written model metadata parseable when values contain raw quotes."""
    try:
        with zipfile.ZipFile(BytesIO(archive_bytes)) as source:
            validate_zip_archive(source)
            original = read_zip_member(
                source, _MODEL_SETTINGS_PATH, max_bytes=DEFAULT_ARCHIVE_BUDGET.max_metadata_bytes
            )
            try:
                parse_xml_payload(original)
                return archive_bytes
            except ET.ParseError:
                pass
            lines = original.split(b"\n")
            for index, line in enumerate(lines):
                match = _SLICER_METADATA_VALUE_LINE.fullmatch(line)
                if match is not None and b'"' in match[2]:
                    lines[index] = match[1] + match[2].replace(b'"', b"&quot;") + match[3]
            repaired = b"\n".join(lines)
            if repaired == original:
                return archive_bytes
            parse_xml_payload(repaired)
            buf = BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as output:
                for item in source.infolist():
                    payload = repaired if item.filename == _MODEL_SETTINGS_PATH else read_zip_member(source, item)
                    output.writestr(item, payload)
            result = buf.getvalue()
            return result if len(result) <= MAX_UPLOAD_BYTES else archive_bytes
    except (zipfile.BadZipFile, KeyError, OSError, ValueError, ET.ParseError):
        return archive_bytes


def _metadata_xml(archive: zipfile.ZipFile, name: str) -> ET.Element | None:
    try:
        return read_xml_member(archive, name)
    except (KeyError, ValueError, UnicodeError, ET.ParseError):
        return None


def _plate_element(root: ET.Element, key: str, index: int) -> ET.Element | None:
    return root.find(f"plate/metadata[@key='{key}'][@value='{index}']/..")


def _merge_model_plate(base: ET.Element, sliced: ET.Element, index: int) -> None:
    current = _plate_element(base, "plater_id", index)
    replacement = _plate_element(sliced, "plater_id", index)
    if current is None or replacement is None or current is replacement:
        return
    # The base project owns object IDs. Sliced plates can have their own numbering.
    objects = current.findall("model_instance")
    for item in list(current):
        current.remove(item)
    current.extend(item for item in replacement if item.tag != "model_instance")
    current.extend(objects)


def _merge_gcode_relationships(existing: ET.Element | None, gcode_names: set[str]) -> ET.Element:
    root = ET.Element(f"{{{_RELATIONSHIP_NS}}}Relationships") if existing is None else existing
    for relation in list(root):
        if relation.get("Type") == _GCODE_RELATIONSHIP:
            root.remove(relation)
    used_ids = {relation.get("Id") for relation in root}
    index = 1
    for name in sorted(gcode_names):
        while f"rel-gcode-{index}" in used_ids:
            index += 1
        ET.SubElement(
            root,
            f"{{{_RELATIONSHIP_NS}}}Relationship",
            {"Target": f"/{name}", "Id": f"rel-gcode-{index}", "Type": _GCODE_RELATIONSHIP},
        )
        index += 1
    return root


def _merged_metadata(ordered: list[tuple[int, bytes]]) -> dict[str, bytes]:
    combined_info = ET.Element("config")
    base_model = relationships = None
    filament_sequences = None
    gcode_names: set[str] = set()
    for position, (index, content) in enumerate(ordered):
        with zipfile.ZipFile(BytesIO(content)) as archive:
            model = _metadata_xml(archive, _MODEL_SETTINGS_PATH)
            slice_info = _metadata_xml(archive, _SLICE_INFO_PATH)
            try:
                sequence = read_json_member(archive, _FILAMENT_SEQUENCE_PATH)
            except (KeyError, ValueError, UnicodeError):
                sequence = None
            if position == 0:
                base_model = model
                relationships = _metadata_xml(archive, _GCODE_RELS_PATH)
                if slice_info is not None:
                    combined_info.attrib.update(slice_info.attrib)
                    combined_info.extend(child for child in slice_info if child.tag != "plate")
                if isinstance(sequence, dict):
                    filament_sequences = sequence.copy()
                gcode_names.update(name for name in archive.namelist() if _GCODE_PATH_PATTERN.fullmatch(name))
            elif model is not None and base_model is not None:
                _merge_model_plate(base_model, model, index)
            if slice_info is not None:
                plate = _plate_element(slice_info, "index", index)
                if plate is not None:
                    combined_info.append(plate)
            key = f"plate_{index}"
            if isinstance(sequence, dict) and key in sequence:
                if filament_sequences is None:
                    filament_sequences = {}
                filament_sequences[key] = sequence[key]
            gcode = f"Metadata/plate_{index}.gcode"
            if gcode in archive.namelist():
                gcode_names.add(gcode)

    if combined_info.find("header") is None:
        header = ET.Element("header")
        ET.SubElement(header, "header_item", {"key": "X-BBL-Client-Type", "value": "slicer"})
        combined_info.insert(0, header)
    updates = {_SLICE_INFO_PATH: ET.tostring(combined_info, encoding="utf-8", xml_declaration=True)}
    if base_model is not None:
        updates[_MODEL_SETTINGS_PATH] = ET.tostring(base_model, encoding="utf-8", xml_declaration=True)
    if filament_sequences is not None:
        updates[_FILAMENT_SEQUENCE_PATH] = json.dumps(filament_sequences, separators=(",", ":")).encode()
    if gcode_names:
        rels = _merge_gcode_relationships(relationships, gcode_names)
        updates[_GCODE_RELS_PATH] = ET.tostring(rels, encoding="utf-8", xml_declaration=True)
    return updates


# Per-plate artifact filenames we lift from each input into the base.
def _per_plate_entries(n: int) -> set[str]:
    return {
        f"Metadata/plate_{n}.gcode",
        f"Metadata/plate_{n}.gcode.md5",
        f"Metadata/plate_{n}.json",
        f"Metadata/plate_{n}.png",
        f"Metadata/plate_{n}_small.png",
        f"Metadata/plate_no_light_{n}.png",
        f"Metadata/top_{n}.png",
        f"Metadata/pick_{n}.png",
    }


def merge_plate_3mfs(
    plate_outputs: list[tuple[int, bytes]],
    source_3mf_bytes: bytes | None = None,
) -> bytes:
    """Combine N single-plate sliced 3MFs into one multi-plate 3MF.

    Used by the cross-class slice-all loop (#1493) where PrintOps slices
    each plate independently against the target printer (BS CLI's
    ``--arrange`` is project-wide so a single ``--slice 0`` call would
    consolidate every plate's objects onto one bed — the bug this whole
    path exists to work around). Each input is a single-plate 3MF whose
    ``Metadata/plate_N.gcode`` / ``plate_N.json`` / ``plate_N.png``
    entries already carry the right plate index because the BS CLI
    preserves the requested plate number in the output filenames.

    The merge strategy:
    - The first plate's 3MF is the base — its ``project_settings.config``
      (target printer), ``3D/3dmodel.model``, and Auxiliaries images
      carry forward.
    - Per-plate artifacts from the other inputs (``plate_N.gcode``,
      ``plate_N.gcode.md5``, ``plate_N.json``, ``plate_N.png``,
      ``plate_N_small.png``, ``plate_no_light_N.png``, ``top_N.png``,
      ``pick_N.png``) are overlaid into the base.
    - ``slice_info.config`` is re-assembled from each input's single
      ``<plate>`` block so the resulting file lists all N plates.
    - ``source_3mf_bytes``, when supplied, is used as a fallback source
      of per-plate thumbnails (``plate_N.png`` and ``plate_N_small.png``)
      when the sliced outputs don't carry them — BS CLI with ``--arrange``
      regenerates the plate gcode but rarely writes a fresh per-plate
      preview, so without this fallback the merged 3MF would only have
      a cover image for plate 1 (the base 3MF) and the archive page's
      per-plate previews would be blank.

    Returns the merged 3MF bytes. Single-element input is a passthrough.
    Empty input raises ``ValueError``.
    """
    if not plate_outputs:
        raise ValueError("merge_plate_3mfs: at least one plate output required")
    if len(plate_outputs) > MAX_3MF_PLATES:
        raise ArchiveBudgetError(f"merge exceeds {MAX_3MF_PLATES} plate limit")
    ordered = sorted(plate_outputs, key=lambda p: p[0])

    if len({index for index, _ in ordered}) != len(ordered):
        raise ValueError("merge_plate_3mfs: plate outputs must have unique indexes")
    overlay_names: set[str] = set()
    for position, (plate_num, payload) in enumerate(ordered):
        with zipfile.ZipFile(BytesIO(payload), "r") as archive:
            validate_zip_archive(archive)
            if position:
                overlay_names.update(_per_plate_entries(plate_num).intersection(archive.namelist()))
    if source_3mf_bytes is not None:
        with zipfile.ZipFile(BytesIO(source_3mf_bytes), "r") as archive:
            validate_zip_archive(archive)

    if len(ordered) == 1:
        return ordered[0][1]

    metadata_updates = _merged_metadata(ordered)

    # When the per-plate slices skip writing ``plate_N.png`` (BS CLI with
    # ``--arrange`` does this — the gcode is fresh but the preview slot
    # is empty), fall back to the source 3MF's stored render of the same
    # plate. The visual layout will differ from the arranged H2D version
    # but a recognisable preview is much better than a blank card.
    def _source_thumbnail_fallback(plate_num: int) -> dict[str, bytes]:
        if source_3mf_bytes is None:
            return {}
        wanted = {
            f"Metadata/plate_{plate_num}.png",
            f"Metadata/plate_{plate_num}_small.png",
        }
        found: dict[str, bytes] = {}
        try:
            with zipfile.ZipFile(BytesIO(source_3mf_bytes), "r") as src_zf:
                validate_zip_archive(src_zf)
                for name in src_zf.namelist():
                    if name in wanted:
                        found[name] = read_zip_member(src_zf, name)
        except (zipfile.BadZipFile, ArchiveBudgetError, OSError) as exc:
            logger.warning("merge_plate_3mfs: source thumbnail fallback failed (%s)", exc)
        return found

    base_num, base_bytes = ordered[0]
    out_buf = BytesIO()
    base_zip_names: set[str] = set()
    written_overlays: set[str] = set()
    with (
        zipfile.ZipFile(BytesIO(base_bytes), "r") as base_zf,
        zipfile.ZipFile(out_buf, "w", zipfile.ZIP_DEFLATED) as out_zf,
    ):
        validate_zip_archive(base_zf)
        # Pass 1: emit base entries. Track which per-plate-N thumbnails
        # the base actually had so the fallback pass below can fill in
        # the ones that are missing.
        for item in base_zf.infolist():
            base_zip_names.add(item.filename)
            if item.filename in overlay_names:
                continue
            updated = metadata_updates.pop(item.filename, None)
            out_zf.writestr(item, updated if updated is not None else read_zip_member(base_zf, item))
        for name, payload in metadata_updates.items():
            out_zf.writestr(name, payload)

        # Source-thumbnail fallback for the base plate when the slicer
        # didn't write its own preview.
        for name, payload in _source_thumbnail_fallback(base_num).items():
            if name not in base_zip_names:
                out_zf.writestr(name, payload)
                base_zip_names.add(name)

        # Pass 2: overlay per-plate artifacts from the other plates'
        # 3MFs, falling back to the source for any plate-N thumbnails
        # the slicer didn't write.
        for plate_num, plate_bytes in ordered[1:]:
            wanted = _per_plate_entries(plate_num)
            written: set[str] = set()
            try:
                with zipfile.ZipFile(BytesIO(plate_bytes), "r") as plate_zf:
                    validate_zip_archive(plate_zf)
                    for name in plate_zf.namelist():
                        if name in wanted:
                            out_zf.writestr(name, read_zip_member(plate_zf, name))
                            written.add(name)
                            written_overlays.add(name)
            except (zipfile.BadZipFile, ArchiveBudgetError, OSError) as exc:
                logger.warning(
                    "merge_plate_3mfs: couldn't read plate %d artifacts (%s); skipping",
                    plate_num,
                    exc,
                )
                continue
            for name, payload in _source_thumbnail_fallback(plate_num).items():
                if name not in written and name not in base_zip_names:
                    out_zf.writestr(name, payload)

        for name in sorted(overlay_names.intersection(base_zip_names) - written_overlays):
            out_zf.writestr(name, read_zip_member(base_zf, name))

    result = out_buf.getvalue()
    if len(result) > MAX_UPLOAD_BYTES:
        raise ArchiveBudgetError(f"merged 3MF exceeds {MAX_UPLOAD_BYTES} byte output limit")
    return result


def _preserve_slot_colour(anchor_json: str, slot_json: str) -> str:
    """Copy the compatible profile while retaining the target slot's colour."""
    try:
        anchor = json.loads(anchor_json)
        slot = json.loads(slot_json)
    except json.JSONDecodeError:
        return anchor_json
    if not isinstance(anchor, dict) or not isinstance(slot, dict) or "filament_colour" not in slot:
        return anchor_json
    return json.dumps({**anchor, "filament_colour": slot["filament_colour"]})


def has_manual_plate_filament_map(source_3mf_bytes: bytes, plate_id: int) -> bool:
    """Whether the selected plate, or any plate for slice-all, has a Manual map.

    ``plate_id`` 0 means every plate: a slice of all plates has no plate of its
    own, so one Manual plate map in the file must block a single planned map
    that would overwrite it. An unreadable file answers ``False`` — the same
    "keep the slicer's own settings" default as everywhere else here.
    """
    try:
        with zipfile.ZipFile(BytesIO(source_3mf_bytes), "r") as zf:
            validate_zip_archive(zf)
            if _MODEL_SETTINGS_PATH not in zf.namelist():
                return False
            root = read_xml_member(zf, _MODEL_SETTINGS_PATH)
    except (zipfile.BadZipFile, ArchiveBudgetError, OSError, ET.ParseError, ValueError):
        return False
    for plate in root.findall(".//plate"):
        if plate_id > 0:
            marker = plate.find("metadata[@key='plater_id']")
            try:
                if marker is None or int(marker.get("value", "")) != plate_id:
                    continue
            except ValueError:
                continue
        mode = plate.find("metadata[@key='filament_map_mode']")
        if mode is not None and (mode.get("value") or "").strip().lower() == "manual":
            return True
    return False


def plate_filament_slots(
    source_3mf_bytes: bytes,
    plate_id: int | None,
    *,
    process_profile_json: str | None = None,
) -> set[int]:
    """Return the 1-based filament slots used by one plate, including support."""
    if plate_id is None or plate_id < 1:
        return set()
    # Local import keeps the bytes->ZipFile boundary in this module and
    # avoids dragging the 3MF helpers into every caller.
    from backend.app.utils.threemf_tools import (
        extract_source_filament_slots,
        extract_support_filament_slots_from_config,
    )

    try:
        with zipfile.ZipFile(BytesIO(source_3mf_bytes), "r") as zf:
            validate_zip_archive(zf)
            used = extract_source_filament_slots(zf, plate_id)
    except (zipfile.BadZipFile, ArchiveBudgetError, OSError) as exc:
        logger.warning("Plate-filament parse failed (%s); leaving filament list unchanged", exc)
        return set()
    if not used:
        return set()
    if process_profile_json:
        try:
            process_config = json.loads(process_profile_json)
        except (json.JSONDecodeError, TypeError):
            process_config = None
        if isinstance(process_config, dict):
            # The selected process preset is the effective source of truth when
            # the original 3MF has supports disabled or omits enable_support.
            used |= extract_support_filament_slots_from_config(process_config)
    return used


def substitute_unused_plate_filaments(
    source_3mf_bytes: bytes,
    plate_id: int | None,
    items: list[str],
    *,
    process_profile_json: str | None = None,
) -> list[str]:
    """Replace any filament-list entry whose 1-indexed slot isn't used by
    ``plate_id`` with the entry from the plate's lowest *used* slot.
    Preserve any colour stored on the unused slot.

    Why: the slice modal lets the user pick a filament profile per slot,
    but each plate in a multi-plate project only uses a subset of those
    slots. The modal labels the unused rows "not used by this plate" yet
    still submits their dropdown values. BambuStudio then validates every
    loaded filament — for material compatibility (PLA in a used slot +
    ABS defaulted into an unused slot trips "the temperature difference
    of the filaments used is too large", exit 194) and for printer
    compatibility ("filament preset X (slot N) is not compatible with
    printer Y", exit -5) — even though the plate's G-code never touches
    the unused slot. Substituting unused entries with a used slot's
    filament keeps the per-filament array length intact (so the source
    3MF's per-slot references stay valid) while making the loaded set
    both materially homogeneous and printer-correct, so both validators
    pass.

    The anchor is the lowest used slot, NOT slot 1 (#2628). Slot 1 is
    itself unused on plenty of plates, and anchoring there did the two
    things this function exists to prevent: the substitution became a
    no-op for the slot that needed it most, and — with more than one
    unused slot — it propagated slot 1's own preset (in the reported
    case an ``@Bambu Lab H2D`` profile baked into the source 3MF) into
    every other unused slot, blocking an A1 slice on slots the plate
    doesn't even use.

    The substitution is a no-op when:
    - ``plate_id`` is not a real plate: ``None`` or ``0`` (slice-all),
    - the source isn't a valid 3MF / zip,
    - the source doesn't carry plate-extruder metadata (parse returns
      empty set — treat as "every slot is used", same fallback the
      SliceModal uses),
    - ``items`` has fewer than 2 entries (nothing to substitute).
    """
    if plate_id is None or plate_id < 1 or len(items) < 2:
        return items
    used = plate_filament_slots(source_3mf_bytes, plate_id, process_profile_json=process_profile_json)
    if not used:
        # Without geometry, support slots alone cannot be used as an anchor.
        return items
    out = list(items)
    # Anchor on the lowest used slot that actually exists in the list. A
    # plate can reference a slot beyond the submitted list (a truncated or
    # mismatched pick set) — those can't be an anchor, and if none of the
    # used slots is in range there is nothing trustworthy to copy from, so
    # leave the user's picks alone rather than inventing a substitution.
    in_range_used = sorted(s for s in used if 1 <= s <= len(out))
    if not in_range_used:
        return items
    anchor_slot = in_range_used[0]
    substituted = []
    for idx in range(len(out)):
        slot = idx + 1
        if slot not in used:
            substituted.append(slot)
            out[idx] = _preserve_slot_colour(items[anchor_slot - 1], items[idx])
    if substituted:
        logger.info(
            "Substituted slot-%s filament for unused slot(s) %s on plate %s "
            "(avoids loaded-filament temp-spread and printer-compatibility validators)",
            anchor_slot,
            substituted,
            plate_id,
        )
    return out
