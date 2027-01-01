"""The manual-placement preflight refuses a layout the bed cannot take (#3978).

``check_manual_placement_layout`` resolves the selected printer's bed and hands
the edited 3MF to ``validate_model_layout``. These cases pin the wiring: which
bed wins in embedded mode, what happens without a printable area, and that a
small move still passes.
"""

import io
import json
import zipfile

import pytest
from fastapi import HTTPException

from backend.app.api.routes.library import arrange_owns_placement, check_manual_placement_layout

_CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"

# A 20 mm cube with its own build-item transform.
_CUBE = [
    (0, 0, 0),
    (20, 0, 0),
    (20, 20, 0),
    (0, 20, 0),
    (0, 0, 20),
    (20, 0, 20),
    (20, 20, 20),
    (0, 20, 20),
]
_BED_200 = ["0x0", "200x0", "200x200", "0x200"]


def _project(
    *,
    transform: str | None = None,
    bed_area: list[str] | None = None,
) -> bytes:
    vertices = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in _CUBE)
    item = '<item objectid="1"' + (f' transform="{transform}"' if transform else "") + "/>"
    model = (
        f'<model unit="millimeter" xmlns="{_CORE}">'
        f'<resources><object id="1" type="model"><mesh><vertices>{vertices}</vertices>'
        '<triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object></resources>'
        f"<build>{item}</build></model>"
    )
    settings = {"printer_model": "Bambu Lab X1C"}
    if bed_area is not None:
        settings["printable_area"] = bed_area
    plate = '<plate><metadata key="plater_id" value="1"/><model_instance><metadata key="object_id" value="1"/><metadata key="instance_id" value="0"/></model_instance></plate>'
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("3D/3dmodel.model", model)
        archive.writestr("Metadata/project_settings.config", json.dumps(settings))
        archive.writestr("Metadata/model_settings.config", f"<config>{plate}</config>")
    return out.getvalue()


def _printer(*, bed_area: list[str] | None) -> str:
    profile = {"name": "Bambu Lab X1C 0.4 nozzle"}
    if bed_area is not None:
        profile["printable_area"] = bed_area
    return json.dumps(profile)


def test_a_move_inside_the_bed_passes():
    source = _project()
    placed = _project(transform="1 0 0 0 1 0 0 0 1 40 40 0")
    check_manual_placement_layout(
        placed,
        source,
        "cube.3mf",
        plate=1,
        printer_preset=_printer(bed_area=_BED_200),
        embedded_mode=False,
        edited_instance_indices={0},
    )


def test_a_move_past_the_bed_edge_names_the_problem():
    source = _project()
    placed = _project(transform="1 0 0 0 1 0 0 0 1 400 40 0")

    with pytest.raises(HTTPException) as excinfo:
        check_manual_placement_layout(
            placed,
            source,
            "cube.3mf",
            plate=1,
            printer_preset=_printer(bed_area=_BED_200),
            embedded_mode=False,
            edited_instance_indices={0},
        )

    assert excinfo.value.status_code == 400
    assert "bed" in excinfo.value.detail.lower()


def test_embedded_settings_supply_the_bed():
    source = _project(bed_area=["0x0", "80x0", "80x80", "0x80"])
    placed = _project(transform="1 0 0 0 1 0 0 0 1 120 10 0", bed_area=["0x0", "80x0", "80x80", "0x80"])

    with pytest.raises(HTTPException) as excinfo:
        check_manual_placement_layout(
            placed,
            source,
            "cube.3mf",
            plate=1,
            # The picked profile's generous bed must not override the file's own.
            printer_preset=_printer(bed_area=_BED_200),
            embedded_mode=True,
            edited_instance_indices={0},
        )

    assert excinfo.value.status_code == 400


def test_a_profile_without_a_bed_leaves_the_check_to_the_slicer():
    # A Standard preset is an ``inherits`` stub its sidecar flattens; blocking
    # on the missing bed here would refuse a valid stock profile.
    source = _project()
    placed = _project(transform="1 0 0 0 1 0 0 0 1 10 10 0")

    check_manual_placement_layout(
        placed,
        source,
        "cube.3mf",
        plate=1,
        printer_preset=_printer(bed_area=None),
        embedded_mode=False,
        edited_instance_indices={0},
    )


def test_a_missing_preset_still_reads_the_embedded_bed():
    source = _project(bed_area=_BED_200)
    placed = _project(transform="1 0 0 0 1 0 0 0 1 40 40 0", bed_area=_BED_200)
    check_manual_placement_layout(
        placed,
        source,
        "cube.3mf",
        plate=1,
        printer_preset=None,
        embedded_mode=True,
        edited_instance_indices={0},
    )


def test_arrange_owns_a_layout_it_will_reposition():
    source = _project()

    # Auto arrange and more than one copy both forward ``--arrange``, which
    # repositions every object after the preflight's look at it — the slice
    # skips its own check there, so the dialog's early answer must too.
    assert arrange_owns_placement(
        source,
        printer_preset=_printer(bed_area=_BED_200),
        embedded_mode=False,
        auto_arrange=True,
        copies=1,
    )
    assert arrange_owns_placement(
        source,
        printer_preset=_printer(bed_area=_BED_200),
        embedded_mode=False,
        auto_arrange=False,
        copies=2,
    )


def test_a_cross_nozzle_class_retarget_arranges_on_its_own():
    # #1493: a single-nozzle source may land in a dual-nozzle bed's dead zone,
    # so that slice forwards --arrange without the user asking for it.
    source = _project()
    dual_target = json.dumps({"printer_model": "Bambu Lab H2D", "printable_area": _BED_200})

    assert arrange_owns_placement(
        source, printer_preset=dual_target, embedded_mode=False, auto_arrange=False, copies=1
    )
    # The same class keeps the user's deliberate layout, so the placement is
    # still judged against the bed.
    assert not arrange_owns_placement(
        source,
        printer_preset=_printer(bed_area=_BED_200),
        embedded_mode=False,
        auto_arrange=False,
        copies=1,
    )


def test_the_placement_is_still_judged_when_nothing_arranges():
    # Embedded mode has no target printer to cross classes with, and bytes that
    # are not a 3MF name no source model. Neither arranges anything.
    assert not arrange_owns_placement(
        _project(),
        printer_preset=_printer(bed_area=_BED_200),
        embedded_mode=True,
        auto_arrange=False,
        copies=1,
    )
    assert not arrange_owns_placement(
        b"not a 3mf",
        printer_preset=_printer(bed_area=_BED_200),
        embedded_mode=False,
        auto_arrange=False,
        copies=1,
    )
