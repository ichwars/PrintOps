"""Prepare a second filament for the support interface of a single-plate 3MF."""

from __future__ import annotations

import copy
import json
import re
import zipfile
import zlib
from io import BytesIO
from xml.etree import ElementTree as ET

from defusedxml.common import DefusedXmlException

from backend.app.utils.archive_budget import (
    MAX_UPLOAD_BYTES,
    ArchiveBudgetError,
    ArchiveOutputBudgetWriter,
    read_json_member,
    read_xml_member,
    read_zip_member,
    validate_zip_archive,
)
from backend.app.utils.slicer_strings import first_slicer_string

_PROJECT_SETTINGS = "Metadata/project_settings.config"
_MODEL_SETTINGS = "Metadata/model_settings.config"
_SLICE_INFO = "Metadata/slice_info.config"

# Per-slot vectors observed in native single-nozzle projects made with both
# one and two filaments. Machine, nozzle and AMS drying vectors keep their
# own dimensions. See Bambuddy #3858 and the device-free PrintOps #437 runs.
_COMMON_SLOT_KEYS = frozenset(
    [
        "activate_air_filtration",
        "additional_cooling_fan_speed",
        "additional_fan_full_speed_layer",
        "close_additional_fan_first_x_layers",
        "close_fan_the_first_x_layers",
        "complete_print_exhaust_fan_speed",
        "cool_plate_temp",
        "cool_plate_temp_initial_layer",
        "during_print_exhaust_fan_speed",
        "eng_plate_temp",
        "eng_plate_temp_initial_layer",
        "fan_cooling_layer_time",
        "fan_max_speed",
        "fan_min_speed",
        "filament_adaptive_volumetric_speed",
        "filament_adhesiveness_category",
        "filament_colour",
        "filament_cost",
        "filament_density",
        "filament_deretraction_speed",
        "filament_diameter",
        "filament_end_gcode",
        "filament_extruder_variant",
        "filament_flow_ratio",
        "filament_flush_temp",
        "filament_flush_volumetric_speed",
        "filament_ids",
        "filament_is_support",
        "filament_long_retractions_when_cut",
        "filament_max_volumetric_speed",
        "filament_minimal_purge_on_wipe_tower",
        "filament_printable",
        "filament_retract_before_wipe",
        "filament_retract_restart_extra",
        "filament_retract_when_changing_layer",
        "filament_retraction_distances_when_cut",
        "filament_retraction_length",
        "filament_retraction_minimum_travel",
        "filament_retraction_speed",
        "filament_self_index",
        "filament_settings_id",
        "filament_shrink",
        "filament_soluble",
        "filament_start_gcode",
        "filament_tower_interface_pre_extrusion_dist",
        "filament_tower_interface_pre_extrusion_length",
        "filament_tower_interface_print_temp",
        "filament_tower_interface_purge_volume",
        "filament_tower_ironing_area",
        "filament_type",
        "filament_vendor",
        "filament_wipe",
        "filament_wipe_distance",
        "filament_z_hop",
        "filament_z_hop_types",
        "full_fan_speed_layer",
        "hot_plate_temp",
        "hot_plate_temp_initial_layer",
        "long_retractions_when_ec",
        "nozzle_temperature",
        "nozzle_temperature_initial_layer",
        "nozzle_temperature_range_high",
        "nozzle_temperature_range_low",
        "overhang_fan_speed",
        "overhang_fan_threshold",
        "reduce_fan_stop_start_freq",
        "required_nozzle_HRC",
        "retraction_distances_when_ec",
        "slow_down_for_layer_cooling",
        "slow_down_layer_time",
        "slow_down_min_speed",
        "supertack_plate_temp",
        "supertack_plate_temp_initial_layer",
        "temperature_vitrification",
        "textured_plate_temp",
        "textured_plate_temp_initial_layer",
        "volumetric_speed_coefficients",
    ]
)

_ORCA_SLOT_KEYS = frozenset(["chamber_temperature"])

_STUDIO_SLOT_KEYS = frozenset(
    [
        "chamber_temperatures",
        "circle_compensation_speed",
        "close_optional_fan_first_x_layers",
        "cooling_perimeter_transition_distance",
        "cooling_slowdown_logic",
        "counter_coef_1",
        "counter_coef_2",
        "counter_coef_3",
        "counter_limit_max",
        "counter_limit_min",
        "diameter_limit",
        "effect_plate_temp",
        "effect_plate_temp_initial_layer",
        "filament_bridge_speed",
        "filament_change_length",
        "filament_change_length_nc",
        "filament_cooling_before_tower",
        "filament_dev_chamber_drying_bed_temperature",
        "filament_dev_chamber_drying_time",
        "filament_dev_drying_cooling_temperature",
        "filament_diameter_map",
        "filament_enable_overhang_speed",
        "filament_extruder_compatibility",
        "filament_flush_temp_fast",
        "filament_idle_travel_cooling_enabled",
        "filament_metal_stickiness",
        "filament_overhang_1_4_speed",
        "filament_overhang_2_4_speed",
        "filament_overhang_3_4_speed",
        "filament_overhang_4_4_speed",
        "filament_overhang_totally_speed",
        "filament_pre_cooling_temperature",
        "filament_pre_cooling_temperature_nc",
        "filament_pre_heating_enabled",
        "filament_preheat_temperature_delta",
        "filament_prime_tower_speed_factor_curve",
        "filament_prime_volume",
        "filament_prime_volume_nc",
        "filament_ramming_travel_time",
        "filament_ramming_travel_time_nc",
        "filament_ramming_volumetric_speed",
        "filament_ramming_volumetric_speed_nc",
        "filament_retract_length_nc",
        "filament_scarf_gap",
        "filament_scarf_height",
        "filament_scarf_length",
        "filament_scarf_seam_type",
        "filament_velocity_adaptation_factor",
        "fins_extrude_safe_temp",
        "first_x_layer_fan_speed",
        "first_x_layer_optional_fan_speed",
        "hole_coef_1",
        "hole_coef_2",
        "hole_coef_3",
        "hole_limit_max",
        "hole_limit_min",
        "impact_strength_z",
        "no_slow_down_for_cooling_on_outwalls",
        "optional_cooling_fan_speed",
        "optional_fan_full_speed_layer",
        "override_process_overhang_speed",
    ]
)

_GROUP_KEYS = ("different_settings_to_system", "inherits_group")
_REQUIRED_SLOT_KEYS = (
    "filament_colour",
    "filament_extruder_variant",
    "filament_ids",
    "filament_self_index",
    "filament_settings_id",
    "filament_type",
)
_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?")
_ARCHIVE_ERRORS = (
    ArchiveBudgetError,
    DefusedXmlException,
    ET.ParseError,
    KeyError,
    ValueError,
    OSError,
    RecursionError,
    RuntimeError,
    zipfile.BadZipFile,
    zlib.error,
)


class SupportInterfaceSliceError(ValueError):
    """The selected profiles or source are incompatible with adding a support slot."""


def _project_slot_keys(config: dict, slicer: str) -> frozenset[str]:
    version = config.get("version")
    studio = slicer == "bambu_studio"
    if studio:
        # Bambu Studio's internal nozzle index is distinct from the 1-based
        # map attached to the plate. P3C uses 0 and X1C can use 1 here.
        valid = version in ("02.09.02.62", "02.09.02.65") and config.get("filament_nozzle_map") in (
            ["0"],
            ["1"],
        )
        keys = _STUDIO_SLOT_KEYS
    else:
        valid = (
            slicer == "orcaslicer"
            # OrcaSlicer 2.4.2 exports Bambu-compatible format version 02.06.00.51.
            and version == "02.06.00.51"
            and "chamber_temperature" in config
            and "filament_nozzle_map" not in config
        )
        keys = _ORCA_SLOT_KEYS
    if not valid or str(config.get("single_extruder_multi_material")) != "1":
        raise SupportInterfaceSliceError("Save the source as a supported single-nozzle 3MF in the selected slicer.")
    if config.get("filament_map") != ["1"] or config.get("filament_map_2", ["1"]) != ["1"]:
        raise SupportInterfaceSliceError("The source uses an unsupported filament map.")
    if config.get("filament_self_index") != ["1"] or not all(
        isinstance(config.get(key), list) and len(config[key]) == 1 for key in _REQUIRED_SLOT_KEYS
    ):
        raise SupportInterfaceSliceError("Adding a support interface filament requires one existing project filament.")
    return _COMMON_SLOT_KEYS | keys


def _expand_project_config(config: dict, profile: dict, slicer: str) -> None:
    keys = _project_slot_keys(config, slicer)
    name = first_slicer_string(profile.get("name"))
    if not name:
        raise SupportInterfaceSliceError("The support interface filament profile has no name.")
    colour = first_slicer_string(profile.get("filament_colour")) or "#FFFFFF"
    if not _COLOUR.fullmatch(colour):
        raise SupportInterfaceSliceError("The support interface filament profile has an invalid colour.")
    profile["filament_colour"] = [colour]
    new_values = {
        "filament_colour": colour,
        "filament_ids": first_slicer_string(profile.get("filament_id")) or config["filament_ids"][0],
        "filament_self_index": "2",
        "filament_settings_id": name,
    }
    for key in keys & config.keys():
        values = config[key]
        if not isinstance(values, list) or len(values) != 1:
            raise SupportInterfaceSliceError(f"The source has an unsupported value for {key}.")
        preset_value = profile.get(key)
        if isinstance(preset_value, list):
            preset_value = preset_value[0] if preset_value else None
        values.append(new_values.get(key, values[0] if preset_value is None else preset_value))
    for key in _GROUP_KEYS:
        groups = config.get(key)
        if not isinstance(groups, list) or len(groups) != 3:
            raise SupportInterfaceSliceError(f"The source has an unsupported value for {key}.")
        groups.insert(-1, "")
    # The slicers calculate the correctly sized purge matrix from both colors.
    config.pop("flush_volumes_matrix", None)


def _expand_plate_map(archive: zipfile.ZipFile, member: str, *, primary: bool, required: bool) -> bytes | None:
    root = read_xml_member(archive, member)
    plates = root.findall("./plate")
    if root.tag != "config" or len(plates) != 1:
        if not primary and root.tag == "config" and not plates:
            return None
        raise SupportInterfaceSliceError("Adding a support interface filament requires exactly one build plate.")
    plate = plates[0]
    key = "plater_id" if primary else "index"
    index = plate.find(f"metadata[@key='{key}']")
    if index is None or index.get("value") != "1":
        raise SupportInterfaceSliceError("The source has an unsupported build plate index.")
    maps = plate.findall("metadata[@key='filament_maps']")
    if not maps and not required:
        return None
    if len(maps) != 1 or (maps[0].get("value") or "").split() != ["1"]:
        raise SupportInterfaceSliceError("The source plate uses an unsupported filament map.")
    maps[0].set("value", "1 1")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def prepare_support_interface_slice(
    model_bytes: bytes, process_json: str, filament_json: str, slicer: str
) -> tuple[bytes, str, str]:
    """Return a temporary expanded 3MF and the effective process and slot 2 profiles."""
    if len(model_bytes) > MAX_UPLOAD_BYTES:
        raise SupportInterfaceSliceError("The source 3MF exceeds the archive size limit.")
    try:
        process = json.loads(process_json)
        profile = json.loads(filament_json)
        if not isinstance(process, dict) or not isinstance(profile, dict):
            raise SupportInterfaceSliceError("Select valid process and support interface filament profiles.")
        with zipfile.ZipFile(BytesIO(model_bytes)) as source:
            members = validate_zip_archive(source)
            config = read_json_member(source, _PROJECT_SETTINGS)
            if not isinstance(config, dict):
                raise SupportInterfaceSliceError("The source 3MF has no supported project settings.")
            _expand_project_config(config, profile, slicer)
            replacements = {_PROJECT_SETTINGS: json.dumps(config).encode()}
            for path in (_MODEL_SETTINGS, _SLICE_INFO):
                primary = path == _MODEL_SETTINGS
                if primary or path in source.namelist():
                    if changed := _expand_plate_map(
                        source, path, primary=primary, required=primary and slicer == "bambu_studio"
                    ):
                        replacements[path] = changed
            output = BytesIO()
            with zipfile.ZipFile(ArchiveOutputBudgetWriter(output, MAX_UPLOAD_BYTES), "w") as target:
                for info in members:
                    payload = replacements.get(info.filename)
                    target.writestr(copy.copy(info), payload if payload is not None else read_zip_member(source, info))
        with zipfile.ZipFile(output) as target:
            validate_zip_archive(target)
            read_json_member(target, _PROJECT_SETTINGS)
    except SupportInterfaceSliceError:
        raise
    except _ARCHIVE_ERRORS as exc:
        raise SupportInterfaceSliceError("The source 3MF could not be expanded within the archive limits.") from exc
    process.update(enable_support="1", support_interface_filament="2")
    return output.getvalue(), json.dumps(process), json.dumps(profile)


def output_uses_support_interface(content: bytes) -> bool:
    """Require the exported interface assignment and support use of slot 2."""
    if len(content) > MAX_UPLOAD_BYTES:
        return False
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            config = read_json_member(archive, _PROJECT_SETTINGS)
            if (
                not isinstance(config, dict)
                or str(config.get("enable_support")) != "1"
                or str(config.get("support_interface_filament")) != "2"
            ):
                return False
            root = read_xml_member(archive, _SLICE_INFO)
            slots = root.findall("./plate/filament[@id='2']")
            return len(slots) == 1 and slots[0].get("used_for_support", "").strip().lower() == "true"
    except _ARCHIVE_ERRORS:
        return False
