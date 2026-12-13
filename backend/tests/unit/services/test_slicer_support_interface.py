import io
import json
import zipfile
from xml.etree import ElementTree as ET

import pytest

from backend.app.services import slicer_support_interface
from backend.app.services.slicer_support_interface import (
    SupportInterfaceSliceError,
    output_uses_support_interface,
    prepare_support_interface_slice,
)


@pytest.mark.parametrize("slicer", ["bambu_studio", "orcaslicer"])
@pytest.mark.parametrize("source_error", [None, "multiple_plates", "wrong_map", "slot_count", "version", "budget"])
def test_prepare_support_interface_preserves_source_entries(slicer, source_error, monkeypatch):
    is_studio = slicer == "bambu_studio"
    config = {
        "version": "02.09.02.65" if is_studio else "02.06.00.51",
        "filament_colour": ["#112233"],
        "filament_type": ["PETG"],
        "filament_settings_id": ["PETG"],
        "filament_ids": ["PETG_ID"],
        "filament_self_index": ["1"],
        "filament_extruder_variant": ["Direct Drive Standard"],
        "nozzle_temperature": ["240"],
        "filament_map": ["1"],
        "single_extruder_multi_material": "1",
        "different_settings_to_system": ["process", "existing", "printer"],
        "inherits_group": ["process", "existing", "printer"],
        "flush_volumes_matrix": ["0"],
        "enable_pressure_advance": ["0"],
        "support_filament": "0",
    }
    engine_specific = "chamber_temperatures" if is_studio else "chamber_temperature"
    config[engine_specific] = ["0"]
    if is_studio:
        config["filament_nozzle_map"] = ["0"]
        config["filament_dev_ams_drying_temperature"] = ["55", "55", "55", "55"]
    if source_error == "slot_count":
        config["filament_type"] = ["PETG", "PLA"]
    if source_error == "version":
        config["version"] = "99.0.0"
    plate_map = ' <metadata key="filament_maps" value="1"/>' if is_studio else ""
    if source_error == "wrong_map":
        plate_map = '<metadata key="filament_maps" value="2"/>'
    model_settings = f'<config><plate><metadata key="plater_id" value="1"/>{plate_map}</plate>'
    if source_error == "multiple_plates":
        model_settings += '<plate><metadata key="plater_id" value="2"/></plate>'
    model_settings += "</config>"
    source_buffer = io.BytesIO()
    with zipfile.ZipFile(source_buffer, "w", zipfile.ZIP_DEFLATED) as source:
        source.writestr("3D/3dmodel.model", '<model><object id="1"/></model>')
        source.writestr("Metadata/project_settings.config", json.dumps(config))
        source.writestr("Metadata/model_settings.config", model_settings)
        source.writestr(
            "Metadata/slice_info.config",
            f'<config><plate><metadata key="index" value="1"/>{plate_map}</plate></config>',
        )
    original = source_buffer.getvalue()
    if source_error == "budget":
        monkeypatch.setattr(slicer_support_interface, "MAX_UPLOAD_BYTES", len(original))
    process = {"name": "0.20mm", "enable_support": "0", "support_filament": "0", "layer_height": "0.2"}
    profile = {
        "name": "PLA",
        "filament_id": "PLA_ID",
        "filament_type": ["PLA"],
        "filament_colour": ["#1122EE"],
        "nozzle_temperature": ["215"],
    }
    if source_error:
        with pytest.raises(SupportInterfaceSliceError):
            prepare_support_interface_slice(original, json.dumps(process), json.dumps(profile), slicer)
        return
    result, effective_process, effective_profile = prepare_support_interface_slice(
        original, json.dumps(process), json.dumps(profile), slicer
    )
    assert json.loads(effective_process) == {**process, "enable_support": "1", "support_interface_filament": "2"}
    assert json.loads(effective_profile) == profile
    with zipfile.ZipFile(io.BytesIO(original)) as source, zipfile.ZipFile(io.BytesIO(result)) as expanded:
        assert source.namelist() == expanded.namelist()
        assert source.read("3D/3dmodel.model") == expanded.read("3D/3dmodel.model")
        assert json.loads(source.read("Metadata/project_settings.config")) == config
        settings = json.loads(expanded.read("Metadata/project_settings.config"))
        assert settings["filament_colour"] == ["#112233", "#1122EE"]
        assert settings["filament_type"] == ["PETG", "PLA"]
        assert settings["filament_self_index"] == ["1", "2"]
        assert settings["filament_ids"] == ["PETG_ID", "PLA_ID"]
        assert settings["nozzle_temperature"] == ["240", "215"]
        assert settings["inherits_group"] == ["process", "existing", "", "printer"]
        assert settings["different_settings_to_system"] == settings["inherits_group"]
        assert settings["filament_map"] == ["1"]
        assert settings["enable_pressure_advance"] == ["0"]
        assert settings[engine_specific] == ["0", "0"]
        assert "flush_volumes_matrix" not in settings
        if is_studio:
            assert settings["filament_nozzle_map"] == ["0"]
            assert settings["filament_dev_ams_drying_temperature"] == ["55"] * 4
        for member in ("Metadata/model_settings.config", "Metadata/slice_info.config"):
            if is_studio:
                root = ET.fromstring(expanded.read(member))  # trusted in-memory test fixture
                assert root.find("./plate/metadata[@key='filament_maps']").get("value") == "1 1"
            else:
                assert source.read(member) == expanded.read(member)


@pytest.mark.parametrize(
    ("usage", "interface_slot", "expected"),
    [
        ('used_for_support="true" used_g="0.00"', "2", True),
        ('used_for_support="false" used_g="1.25"', "2", False),
        ('directly_used="true" used_g="1.25"', "2", False),
        ('used_for_support="true" used_g="1.25"', "1", False),
    ],
)
def test_output_proves_support_usage_and_assignment(usage, interface_slot, expected):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "Metadata/project_settings.config",
            json.dumps({"enable_support": "1", "support_interface_filament": interface_slot}),
        )
        archive.writestr("Metadata/slice_info.config", f'<config><plate><filament id="2" {usage}/></plate></config>')
    assert output_uses_support_interface(output.getvalue()) is expected
