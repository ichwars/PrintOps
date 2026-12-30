"""Slice all plates, saved as one file per plate (#3542).

``one_file_per_plate`` turns the slice-all into one slice per plate and one
file per slice, named after the source and the plate. Empty plates are
skipped, and a failing plate names itself in the error.
"""

import io
import zipfile
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from backend.app.api.routes.library import plate_filename, slice_and_persist, slice_each_plate
from backend.app.core.config import settings
from backend.app.schemas.slicer import SliceRequest
from backend.app.services.slicer_3mf_convert import plates_with_objects
from backend.app.services.slicer_api import SliceResult


@pytest.fixture(autouse=True)
def data_root(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "base_dir", tmp_path)
    monkeypatch.setattr(settings, "archive_dir", tmp_path / "archive")
    (tmp_path / "library" / "files").mkdir(parents=True, exist_ok=True)
    (tmp_path / "library" / "thumbnails").mkdir(parents=True, exist_ok=True)


def _make_3mf(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buf.getvalue()


def _project_with_plates(plates: list[tuple[int, bool]]) -> bytes:
    """A source project whose plates are ``(plater_id, has_objects)``.

    An entry with ``has_objects=False`` is a plate the designer left blank:
    the file still defines it, but nothing sits on the bed.
    """
    block = "".join(
        f'<plate><metadata key="plater_id" value="{plater_id}"/><metadata key="plater_name" value="Plate {plater_id}"/>'
        + (
            f'<model_instance><metadata key="object_id" value="{plater_id}"/>'
            f'<metadata key="instance_id" value="0"/></model_instance>'
            if has_objects
            else ""
        )
        + "</plate>"
        for plater_id, has_objects in plates
    )
    return _make_3mf(
        {
            "3D/3dmodel.model": b"<model/>",
            "Metadata/project_settings.config": b'{"printer_model": "Bambu Lab X1C"}',
            "Metadata/model_settings.config": f"<config>{block}</config>".encode(),
        }
    )


def _output() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("3D/3dmodel.model", "<model/>")
        archive.writestr("Metadata/plate_1.gcode", "; total filament weight [g] : 5.0\nG1 X1\n")
    return buf.getvalue()


def _request(**overrides) -> SliceRequest:
    options = {
        "printer_preset_id": 1,
        "process_preset_id": 2,
        "filament_preset_id": 3,
        "plate": 0,
        "one_file_per_plate": True,
        "export_3mf": True,
    }
    options.update(overrides)
    return SliceRequest(**options)


def test_plates_with_objects_skips_an_empty_plate():
    source = _project_with_plates([(1, True), (2, False), (3, True)])
    assert plates_with_objects(source) == [1, 3]


def test_plates_with_objects_answers_nothing_for_a_non_project():
    assert plates_with_objects(b"not a zip") == []


def test_one_file_per_plate_needs_the_all_plates_slice():
    with pytest.raises(ValueError, match="one_file_per_plate needs the all-plates slice"):
        SliceRequest(printer_preset_id=1, process_preset_id=2, filament_preset_id=3, plate=1, one_file_per_plate=True)


def test_plate_filename_puts_the_plate_after_the_source_name():
    assert plate_filename("Stormtrooper helmet.3mf", 2) == "Stormtrooper helmet - plate 2.3mf"
    assert plate_filename("no-extension", 4) == "no-extension - plate 4"


async def test_slices_and_saves_one_file_per_plate(db_session):
    source = _project_with_plates([(1, True), (2, True), (3, False)])
    slices: list[int] = []

    async def fake_slice(name, request, plate_of):
        slices.append(request.plate)
        assert plate_of == (request.plate, 3)
        assert request.one_file_per_plate is False
        return await slice_and_persist(
            db_session,
            model_bytes=source,
            model_filename=name,
            folder_id=None,
            extra_metadata=None,
            request=request,
            current_user_id=None,
            plate_of=plate_of,
        )

    with patch(
        "backend.app.api.routes.library._run_slicer_with_fallback",
        AsyncMock(return_value=(SliceResult(_output(), 600, 5.0, 2000.0), False)),
    ):
        saved = await slice_each_plate(fake_slice, source, "Stormtrooper helmet.3mf", _request())

    # Plate 3 is empty in the source, so only plates 1 and 2 get a file.
    assert slices == [1, 2]
    assert [plate for plate, _ in saved] == [1, 2]
    assert [response.name for _, response in saved] == [
        "Stormtrooper helmet - plate 1.gcode.3mf",
        "Stormtrooper helmet - plate 2.gcode.3mf",
    ]
    assert all(response.print_time_seconds == 600 for _, response in saved)


async def test_a_failing_plate_names_itself():
    source = _project_with_plates([(1, True), (2, True), (3, True)])
    persisted: list[int] = []

    async def fake_persist(_name, part, _plate_of):
        if part.plate == 2:
            raise HTTPException(status_code=400, detail="objects over the bed boundary")
        persisted.append(part.plate)
        return type("Saved", (), {"name": "x"})()

    with pytest.raises(HTTPException) as excinfo:
        await slice_each_plate(fake_persist, source, "Project.3mf", _request())

    assert excinfo.value.status_code == 400
    assert excinfo.value.detail == "Plate 2 of 3 failed: objects over the bed boundary"
    # The plate before it stays saved; the ones after it were never tried.
    assert persisted == [1]


async def test_an_unreadable_project_fails_clearly():
    with pytest.raises(HTTPException) as excinfo:
        await slice_each_plate(AsyncMock(), b"not a zip", "Source.3mf", _request())

    assert excinfo.value.status_code == 400
    assert "one file per plate" in excinfo.value.detail
