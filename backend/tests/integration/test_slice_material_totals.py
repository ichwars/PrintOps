"""Simulate the older sidecar headers observed on a real two-filament slice."""

import io
import zipfile
from unittest.mock import AsyncMock, patch

import pytest

from backend.app.api.routes.library import slice_and_persist, slice_and_persist_as_archive
from backend.app.core.config import settings
from backend.app.schemas.slicer import SliceRequest
from backend.app.services.slicer_api import SliceResult


@pytest.fixture(autouse=True)
def data_root(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "base_dir", tmp_path)
    monkeypatch.setattr(settings, "archive_dir", tmp_path / "archive")


def _output(*, manifest, second_plate=False, partial_manifest=False):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("3D/3dmodel.model", "<model/>")
        archive.writestr(
            "Metadata/plate_1.gcode",
            "; total filament weight [g] : 15.36, 8.35\n; total filament length [mm] : 5150, 2800\nG1 X10 Y10\n",
        )
        if second_plate:
            archive.writestr(
                "Metadata/plate_2.gcode", "; total filament weight [g] : 3.2\n; total filament length [mm] : 1000\n"
            )
        if manifest:
            archive.writestr(
                "Metadata/slice_info.config",
                '<config><plate><metadata key="index" value="1"/>'
                '<filament id="1" type="PLA" color="#EEEEEE" used_g="15.36"/>'
                '<filament id="2" type="PLA" color="#1663D3" used_g="8.35"/>'
                "</plate>" + ("<plate/>" if partial_manifest else "") + "</config>",
            )
    return buf.getvalue()


@pytest.mark.parametrize("manifest", [True, False])
@pytest.mark.parametrize("destination", ["library", "archive"])
async def test_two_filaments_override_first_filament_sidecar_headers(
    db_session, printer_factory, archive_factory, manifest, destination
):
    options = {
        "model_bytes": b"source",
        "model_filename": "Two filaments.3mf",
        "request": SliceRequest(printer_preset_id=1, process_preset_id=2, filament_preset_id=3),
        "current_user_id": None,
    }
    old_sidecar = SliceResult(_output(manifest=manifest), 3600, 15.36, 5150.0)
    with patch(
        "backend.app.api.routes.library._run_slicer_with_fallback", AsyncMock(return_value=(old_sidecar, False))
    ):
        if destination == "archive":
            printer = await printer_factory()
            source = await archive_factory(printer.id, filename="Two filaments.3mf")
            result = await slice_and_persist_as_archive(db_session, source_archive=source, **options)
        else:
            result = await slice_and_persist(db_session, folder_id=None, extra_metadata=None, **options)
    assert result.filament_used_g == pytest.approx(23.71)
    assert result.filament_used_mm == pytest.approx(7950.0)


@pytest.mark.parametrize("partial_manifest", [False, True])
def test_file_totals_sum_all_gcode_headers_across_plates(tmp_path, partial_manifest):
    from backend.app.services.archive import ThreeMFParser

    path = tmp_path / "multiple.3mf"
    path.write_bytes(_output(manifest=partial_manifest, second_plate=True, partial_manifest=partial_manifest))
    parsed = ThreeMFParser(str(path), plate_number=1).parse()
    assert parsed["filament_used_grams"] == pytest.approx(26.91)
    assert parsed["filament_used_mm"] == pytest.approx(8950.0)
