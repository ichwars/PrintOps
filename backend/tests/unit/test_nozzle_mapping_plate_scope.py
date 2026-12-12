"""The same filament slot may use a different nozzle on another sliced plate."""

import io
import json
import zipfile

import pytest

from backend.app.services.filament_requirements import extract_filament_requirements
from backend.app.utils.threemf_tools import extract_nozzle_mapping_from_3mf


@pytest.mark.parametrize(("plate_id", "expected"), [(1, {1: 0}), (2, {1: 1}), (9, None)])
def test_reads_only_the_selected_plates_nozzle(plate_id, expected):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as zf:
        zf.writestr("Metadata/project_settings.config", json.dumps({"physical_extruder_map": [0, 1]}))
        zf.writestr(
            "Metadata/slice_info.config",
            """<config>
          <plate><metadata key="index" value="1"/><filament id="1" group_id="0"/></plate>
          <plate><metadata key="index" value="2"/><filament id="1" group_id="1"/></plate>
        </config>""",
        )
    with zipfile.ZipFile(data) as zf:
        assert extract_nozzle_mapping_from_3mf(zf, plate_id=plate_id) == expected


def test_project_fallback_keeps_only_slots_the_selected_plate_uses():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as zf:
        zf.writestr(
            "Metadata/project_settings.config",
            json.dumps({"physical_extruder_map": [0, 1], "filament_nozzle_map": [0, 1]}),
        )
        zf.writestr(
            "Metadata/slice_info.config",
            """<config>
          <plate><metadata key="index" value="1"/><filament id="1"/></plate>
          <plate><metadata key="index" value="2"/><filament id="2"/></plate>
        </config>""",
        )
    with zipfile.ZipFile(data) as zf:
        assert extract_nozzle_mapping_from_3mf(zf, plate_id=2) == {2: 1}


def test_filament_requirements_keep_each_selected_plates_nozzle(tmp_path):
    path = tmp_path / "different-nozzles.gcode.3mf"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("Metadata/project_settings.config", json.dumps({"physical_extruder_map": [0, 1]}))
        zf.writestr(
            "Metadata/slice_info.config",
            """<config>
          <plate><metadata key="index" value="1"/>
            <filament id="1" group_id="0" type="PLA" color="#AA2233" used_g="3"/>
          </plate>
          <plate><metadata key="index" value="2"/>
            <filament id="1" group_id="1" type="PLA" color="#AA2233" used_g="4"/>
          </plate>
        </config>""",
        )

    requirements = [extract_filament_requirements(path, plate_id) for plate_id in (1, 2)]
    assert [[row["nozzle_id"] for row in plate] for plate in requirements] == [[0], [1]]


@pytest.mark.parametrize(
    ("stats", "expected"),
    [(["Standard#1"], {1: 1}), (["Standard#1", "Standard#0"], {1: 0})],
    ids=["incomplete-profile-follows-slice-group", "complete-single-active-profile-keeps-fallback"],
)
def test_only_complete_nozzle_stats_can_override_a_single_group(stats, expected):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as zf:
        zf.writestr(
            "Metadata/project_settings.config",
            json.dumps({"physical_extruder_map": [0, 1], "extruder_nozzle_stats": stats}),
        )
        zf.writestr(
            "Metadata/slice_info.config",
            """<config>
          <plate><metadata key="index" value="1"/><filament id="1" group_id="1"/></plate>
        </config>""",
        )

    with zipfile.ZipFile(data) as zf:
        assert extract_nozzle_mapping_from_3mf(zf, plate_id=1) == expected
