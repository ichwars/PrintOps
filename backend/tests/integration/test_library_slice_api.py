"""Integration tests for the slice-via-API flow.

Routes under test:
- POST /library/files/{id}/slice  (returns 202 + job_id; bg task does the work)
- POST /archives/{id}/slice        (same shape; result lands in archives table)
- GET /slice-jobs/{id}             (poll for terminal state)

The synchronous validation paths (404 missing source, 400 wrong file type)
are tested directly. The bg-task paths poll until the job finishes and then
assert on the captured state.
"""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from collections.abc import Callable
from email import policy
from email.parser import BytesParser

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import update

from backend.app.api.routes.library import _slicer_rejection_message
from backend.app.core.config import settings as app_settings
from backend.app.models.library import LibraryFile
from backend.app.models.local_preset import LocalPreset
from backend.app.models.settings import Settings as SettingsModel
from backend.app.services import slicer_api as slicer_api_module
from backend.app.services.slice_dispatch import slice_dispatch

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_3mf_with_settings(settings_payload: dict | None = None) -> bytes:
    """Build a tiny in-memory 3MF zip with all the embedded-config files
    that real-world Bambu Studio / OrcaSlicer 3MFs ship with.

    The strip-before-forwarding helper has to remove ALL of these (not
    just `project_settings.config`) — leftover entries reference printer
    / filament IDs from the original slice and trip the CLI's input
    validation when a different `--load-settings` triplet is supplied.
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("3D/3dmodel.model", "<model/>")
        zf.writestr(
            "Metadata/project_settings.config",
            json.dumps(settings_payload or {"prime_tower_brim_width": "-1"}),
        )
        zf.writestr("Metadata/model_settings.config", "<config><object id='1'/></config>")
        zf.writestr(
            "Metadata/slice_info.config",
            "<config><plate><metadata key='filament' value='GFL00'/></plate></config>",
        )
        zf.writestr("Metadata/cut_information.xml", "<cut><part id='1'/></cut>")
    return buf.getvalue()


def _install_mock_sidecar(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    """Pin a MockTransport-backed httpx client onto the slicer_api singleton
    so per-request `SlicerApiService` instances reuse it instead of opening
    a real connection."""
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=10.0)
    slicer_api_module.set_shared_http_client(client)
    return client


def _is_slice_post(request: httpx.Request) -> bool:
    """Return whether a mocked sidecar request is the actual slice call."""
    return request.method == "POST" and request.url.path.rstrip("/").endswith("/slice")


async def _wait_for_job(_client: AsyncClient, job_id: int, timeout: float = 5.0) -> dict:
    """Wait for a slice job without opening concurrent test DB sessions.

    Production clients poll the HTTP endpoint. Integration tests use a single
    shared in-memory SQLite connection, though, so overlapping auth/request
    sessions can roll back the background job's commit. The endpoint contract
    is exercised separately once the job is terminal.
    """
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        job = slice_dispatch.get(job_id)
        if job is None:
            raise AssertionError(f"slice job {job_id} disappeared")
        if job.status == "completed":
            return {"job_id": job.id, "status": job.status, "result": job.result}
        if job.status == "failed":
            return {
                "job_id": job.id,
                "status": job.status,
                "error_status": job.error_status,
                "error_detail": job.error_detail,
            }
        await asyncio.sleep(0.05)
    raise AssertionError(f"slice job {job_id} did not finish in {timeout}s")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
async def slice_test_setup(db_session, tmp_path):
    """Source LibraryFile + 3 LocalPresets + preferred_slicer=orcaslicer."""
    storage_dir = tmp_path / "library" / "files"
    storage_dir.mkdir(parents=True, exist_ok=True)
    src_path = storage_dir / "Cube.stl"
    src_path.write_bytes(b"solid Cube\nendsolid\n")

    original_base_dir = app_settings.base_dir
    app_settings.base_dir = tmp_path

    src_file = LibraryFile(
        filename="Cube.stl",
        file_path=str(src_path.relative_to(tmp_path)),
        file_type="stl",
        file_size=src_path.stat().st_size,
    )
    db_session.add(src_file)

    presets = {}
    for kind in ("printer", "process", "filament"):
        p = LocalPreset(
            name=f"Test {kind}",
            preset_type=kind,
            source="orcaslicer",
            setting=json.dumps({"name": f"Test {kind}", "type": kind}),
        )
        db_session.add(p)
        presets[kind] = p

    db_session.add(SettingsModel(key="preferred_slicer", value="orcaslicer"))
    await db_session.commit()

    for p in presets.values():
        await db_session.refresh(p)
    await db_session.refresh(src_file)

    yield {
        "src_file_id": src_file.id,
        "printer_id": presets["printer"].id,
        "process_id": presets["process"].id,
        "filament_id": presets["filament"].id,
        "tmp_path": tmp_path,
    }

    app_settings.base_dir = original_base_dir
    slicer_api_module.set_shared_http_client(None)


# ---------------------------------------------------------------------------
# POST /library/files/{id}/slice — synchronous validation paths
# ---------------------------------------------------------------------------


class TestSliceValidation:
    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_returns_404_when_source_missing(self, async_client: AsyncClient, slice_test_setup):
        _install_mock_sidecar(lambda r: httpx.Response(200, content=b""))
        response = await async_client.post(
            "/api/v1/library/files/999999/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert response.status_code == 404

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_returns_400_for_wrong_file_type(self, async_client: AsyncClient, db_session, slice_test_setup):
        gcode_path = slice_test_setup["tmp_path"] / "library" / "files" / "out.gcode"
        gcode_path.write_bytes(b"; gcode\n")
        gfile = LibraryFile(
            filename="out.gcode",
            file_path=str(gcode_path.relative_to(slice_test_setup["tmp_path"])),
            file_type="gcode",
            file_size=10,
        )
        db_session.add(gfile)
        await db_session.commit()
        await db_session.refresh(gfile)

        _install_mock_sidecar(lambda r: httpx.Response(200, content=b""))
        response = await async_client.post(
            f"/api/v1/library/files/{gfile.id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert response.status_code == 400
        assert "STL or 3MF" in response.json()["detail"]

    @pytest.mark.asyncio
    @pytest.mark.integration
    @pytest.mark.parametrize("filename", ["part.step", "part.STP"])
    async def test_returns_400_for_step_files(self, async_client: AsyncClient, db_session, slice_test_setup, filename):
        """STEP/STP are storable but not sliceable server-side (#92)."""
        step_path = slice_test_setup["tmp_path"] / "library" / "files" / filename
        step_path.write_bytes(b"ISO-10303-21;\n")
        step_file = LibraryFile(
            filename=filename,
            file_path=str(step_path.relative_to(slice_test_setup["tmp_path"])),
            file_type="step",
            file_size=14,
        )
        db_session.add(step_file)
        await db_session.commit()
        await db_session.refresh(step_file)

        _install_mock_sidecar(lambda r: httpx.Response(200, content=b""))
        response = await async_client.post(
            f"/api/v1/library/files/{step_file.id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert response.status_code == 400
        detail = response.json()["detail"]
        assert "STEP/STP" in detail
        assert "STL or 3MF" in detail

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_returns_400_for_step_files_on_archive_route(
        self, async_client: AsyncClient, db_session, slice_test_setup
    ):
        """Same format gate applies to POST /archives/{id}/slice (#92)."""
        from backend.app.models.archive import PrintArchive

        step_path = slice_test_setup["tmp_path"] / "archives" / "src" / "part.step"
        step_path.parent.mkdir(parents=True, exist_ok=True)
        step_path.write_bytes(b"ISO-10303-21;\n")
        archive = PrintArchive(
            filename="part.step",
            file_path=str(step_path.relative_to(slice_test_setup["tmp_path"])),
            source_3mf_path=str(step_path.relative_to(slice_test_setup["tmp_path"])),
            file_size=14,
        )
        db_session.add(archive)
        await db_session.commit()
        await db_session.refresh(archive)

        _install_mock_sidecar(lambda r: httpx.Response(200, content=b""))
        response = await async_client.post(
            f"/api/v1/archives/{archive.id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert response.status_code == 400
        detail = response.json()["detail"]
        assert "STEP/STP" in detail
        assert "STL or 3MF" in detail


# ---------------------------------------------------------------------------
# POST /library/files/{id}/slice — async dispatch + bg job
# ---------------------------------------------------------------------------


class TestSliceLibraryFile:
    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_happy_path_returns_202_then_job_completes_with_library_file(
        self, async_client: AsyncClient, slice_test_setup
    ):
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            return httpx.Response(
                status_code=200,
                content=_make_3mf_with_settings(),
                headers={
                    "x-print-time-seconds": "656",
                    "x-filament-used-g": "0.94",
                    "x-filament-used-mm": "302.5",
                },
            )

        _install_mock_sidecar(handler)

        response = await async_client.post(
            f"/api/v1/library/files/{slice_test_setup['src_file_id']}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert response.status_code == 202, response.text
        body = response.json()
        assert body["status"] == "pending"
        assert body["status_url"].startswith("/api/v1/slice-jobs/")

        final = await _wait_for_job(async_client, body["job_id"])
        assert final["status"] == "completed", final
        assert final["result"]["library_file_id"] != slice_test_setup["src_file_id"]
        assert final["result"]["print_time_seconds"] == 656
        assert captured["url"].endswith("/slice")

    @pytest.mark.asyncio
    @pytest.mark.integration
    @pytest.mark.parametrize("preferred", ["orcaslicer", "bambu_studio"])
    async def test_filament_overrides_reach_sidecar_in_slot_order(
        self, async_client: AsyncClient, db_session, slice_test_setup, preferred
    ):
        src_path = slice_test_setup["tmp_path"] / "library" / "files" / "two-slots.3mf"
        source = _make_3mf_with_settings(
            {"filament_settings_id": ["First", "Second"], "filament_colour": ["#121212", "#EFEFEF"]}
        )
        src_path.write_bytes(source)
        threemf = LibraryFile(
            filename=src_path.name,
            file_path=str(src_path.relative_to(slice_test_setup["tmp_path"])),
            file_type="3mf",
            file_size=len(source),
        )
        db_session.add(threemf)
        filament = await db_session.get(LocalPreset, slice_test_setup["filament_id"])
        profile = {
            "name": "First",
            "filament_id": "GFL99",
            "filament_extruder_variant": ["Direct Drive Standard", "Direct Drive High Flow"],
            "nozzle_temperature": ["205", "212"],
            "nozzle_temperature_initial_layer": ["219", "220"],
            "filament_flow_ratio": ["0.98", "0.97"],
        }
        filament.setting = json.dumps(profile)
        await db_session.execute(
            update(SettingsModel).where(SettingsModel.key == "preferred_slicer").values(value=preferred)
        )
        await db_session.commit()
        await db_session.refresh(threemf)
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            if not _is_slice_post(request):
                return httpx.Response(404)
            message = BytesParser(policy=policy.default).parsebytes(
                f"Content-Type: {request.headers['content-type']}\r\n\r\n".encode() + request.content
            )
            for part in message.iter_parts():
                if filename := part.get_filename():
                    captured[filename] = part.get_payload(decode=True)
            return httpx.Response(200, content=_make_3mf_with_settings())

        _install_mock_sidecar(handler)
        temps = [230, None] if preferred == "bambu_studio" else [None, 245]
        response = await async_client.post(
            f"/api/v1/library/files/{threemf.id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_presets": [
                    {"source": "local", "id": str(filament.id)},
                    {"source": "standard", "id": "Generic PLA"},
                ],
                "filament_colours": ["#121212", "#EFEFEF"],
                "nozzle_temperatures": temps,
                "initial_layer_nozzle_temperatures": [None, 237] if preferred == "bambu_studio" else [232, None],
                "filament_flow_ratios": [0.94, None] if preferred == "bambu_studio" else [None, 0.96],
                "plate": 0,
            },
        )
        assert response.status_code == 202, response.text
        final = await _wait_for_job(async_client, response.json()["job_id"])
        assert final["status"] == "completed", final
        first, second = [json.loads(captured[f"filament_{index}.json"]) for index in (1, 2)]
        assert first["nozzle_temperature"] == (["230", "230"] if preferred == "bambu_studio" else ["205", "212"])
        assert first["filament_id"] == "GFL99"
        assert first["nozzle_temperature_initial_layer"] == (
            ["219", "220"] if preferred == "bambu_studio" else ["232", "232"]
        )
        assert first["filament_flow_ratio"] == (["0.94", "0.94"] if preferred == "bambu_studio" else ["0.98", "0.97"])
        assert first["filament_colour"] == ["#121212"]
        assert second["inherits"] == "Generic PLA"
        assert second.get("nozzle_temperature") == (["245"] if preferred == "orcaslicer" else None)
        assert second.get("nozzle_temperature_initial_layer") == (["237"] if preferred == "bambu_studio" else None)
        assert second.get("filament_flow_ratio") == (["0.96"] if preferred == "orcaslicer" else None)
        assert second["filament_colour"] == ["#EFEFEF"]
        assert captured[src_path.name] == source
        assert src_path.read_bytes() == source
        await db_session.refresh(filament)
        assert json.loads(filament.setting) == profile

    @pytest.mark.asyncio
    @pytest.mark.integration
    @pytest.mark.parametrize("outcome", ["with_support", "no_support", "wrong_assignment", "slicer_error"])
    async def test_add_support_interface_uses_second_slot_without_changing_source(
        self, async_client: AsyncClient, db_session, slice_test_setup, outcome
    ):
        project = {
            "version": "02.06.00.51",
            "printer_model": "Bambu Lab X1 Carbon",
            "filament_settings_id": ["Model PETG"],
            "filament_ids": ["PETG_ID"],
            "filament_self_index": ["1"],
            "filament_extruder_variant": ["Direct Drive Standard"],
            "filament_type": ["PETG"],
            "filament_colour": ["#222222"],
            "filament_map": ["1"],
            "single_extruder_multi_material": "1",
            "chamber_temperature": ["0"],
            "different_settings_to_system": ["", "", ""],
            "inherits_group": ["", "", ""],
        }
        source_buffer = io.BytesIO()
        with zipfile.ZipFile(source_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("Metadata/project_settings.config", json.dumps(project))
            archive.writestr(
                "Metadata/model_settings.config",
                '<config><plate><metadata key="plater_id" value="1"/></plate></config>',
            )
            archive.writestr("3D/3dmodel.model", "<model/>")
        source = source_buffer.getvalue()
        src_path = slice_test_setup["tmp_path"] / "library" / "files" / "support.3mf"
        src_path.write_bytes(source)
        row = LibraryFile(
            filename=src_path.name,
            file_path=str(src_path.relative_to(slice_test_setup["tmp_path"])),
            file_type="3mf",
            file_size=len(source),
        )
        db_session.add(row)
        printer = await db_session.get(LocalPreset, slice_test_setup["printer_id"])
        printer.setting = json.dumps({"name": "X1C", "printer_model": "Bambu Lab X1 Carbon"})
        await db_session.commit()
        await db_session.refresh(row)
        captured = {}
        slice_calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal slice_calls
            if not _is_slice_post(request):
                return httpx.Response(404)
            slice_calls += 1
            message = BytesParser(policy=policy.default).parsebytes(
                f"Content-Type: {request.headers['content-type']}\r\n\r\n".encode() + request.content
            )
            for part in message.iter_parts():
                if filename := part.get_filename():
                    captured[filename] = part.get_payload(decode=True)
            if outcome == "slicer_error":
                return httpx.Response(500, json={"message": "simulated sidecar crash"})
            output = io.BytesIO()
            support_marker = "false" if outcome == "no_support" else "true"
            support_slot = "1" if outcome == "wrong_assignment" else "2"
            with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("3D/3dmodel.model", "<model/>")
                archive.writestr(
                    "Metadata/project_settings.config",
                    json.dumps({"enable_support": "1", "support_interface_filament": support_slot}),
                )
                archive.writestr(
                    "Metadata/slice_info.config",
                    '<config><plate><filament id="1" used_g="5"/>'
                    f'<filament id="2" used_g="1.25" used_for_support="{support_marker}"/>'
                    "</plate></config>",
                )
            return httpx.Response(200, content=output.getvalue())

        _install_mock_sidecar(handler)
        response = await async_client.post(
            f"/api/v1/library/files/{row.id}/slice",
            json={
                "printer_preset_id": printer.id,
                "process_preset_id": slice_test_setup["process_id"],
                "filament_presets": [
                    {"source": "local", "id": str(slice_test_setup["filament_id"])},
                    {"source": "standard", "id": "Generic PLA"},
                ],
                "filament_colours": ["#222222", "#ABCDEF"],
                "nozzle_temperatures": [None, 215],
                "add_support_interface_filament": True,
            },
        )
        assert response.status_code == 202, response.text
        final = await _wait_for_job(async_client, response.json()["job_id"])
        if outcome == "with_support":
            assert final["status"] == "completed", final
            assert final["result"]["used_embedded_settings"] is False
        else:
            assert final["status"] == "failed", final
            assert final["error_status"] == (502 if outcome == "slicer_error" else 422)
        assert slice_calls == 1
        assert src_path.read_bytes() == source
        with zipfile.ZipFile(io.BytesIO(captured[src_path.name])) as archive:
            settings = json.loads(archive.read("Metadata/project_settings.config"))
            assert settings["filament_settings_id"] == ["Model PETG", "Generic PLA"]
            assert settings["filament_colour"] == ["#222222", "#ABCDEF"]
            assert archive.read("3D/3dmodel.model") == b"<model/>"
        process = json.loads(captured["preset.json"])
        assert process["enable_support"] == "1"
        assert process["support_interface_filament"] == "2"
        filament = json.loads(captured["filament_2.json"])
        assert filament["inherits"] == "Generic PLA"
        assert filament["nozzle_temperature"] == ["215"]

    @pytest.mark.asyncio
    @pytest.mark.integration
    @pytest.mark.parametrize(
        ("bed_type", "expected"),
        [("Textured PEI Plate", "Textured PEI Plate"), ("Cool Plate (SuperTack)", "Supertack Plate")],
    )
    async def test_bed_type_override_patches_process_profile(
        self, async_client: AsyncClient, slice_test_setup, bed_type, expected
    ):
        """#1337: when SliceRequest.bed_type is set, the process JSON sent to
        the sidecar must carry curr_bed_type with that exact value. Without
        the patch, slicing high-temp filaments on a "Cool Plate" process
        preset fails inside the slicer CLI with "does not support filament 1"
        and the user has no way to switch plates from the SliceModal."""
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = bytes(request.content)
            return httpx.Response(
                status_code=200,
                content=_make_3mf_with_settings(),
                headers={
                    "x-print-time-seconds": "10",
                    "x-filament-used-g": "0.1",
                    "x-filament-used-mm": "1.0",
                },
            )

        _install_mock_sidecar(handler)
        response = await async_client.post(
            f"/api/v1/library/files/{slice_test_setup['src_file_id']}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
                "bed_type": bed_type,
            },
        )
        assert response.status_code == 202
        final = await _wait_for_job(async_client, response.json()["job_id"])
        assert final["status"] == "completed", final

        # The presetProfile part of the multipart upload now carries the
        # override. Searching the raw body avoids parsing the multipart by
        # hand — the substring is unique enough since we control the JSON
        # being patched.
        assert f'"curr_bed_type": "{expected}"'.encode() in captured["body"], (
            "bed_type override must appear in the process JSON sent to the sidecar"
        )

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_orca_only_bed_type_does_not_call_bambu_studio(self, async_client, db_session, slice_test_setup):
        await db_session.execute(
            update(SettingsModel).where(SettingsModel.key == "preferred_slicer").values(value="bambu_studio")
        )
        await db_session.commit()
        calls = []

        def record_call(request):
            calls.append(request)
            return httpx.Response(500)

        _install_mock_sidecar(record_call)
        response = await async_client.post(
            f"/api/v1/library/files/{slice_test_setup['src_file_id']}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
                "bed_type": "Textured Cool Plate",
            },
        )
        assert response.status_code == 202
        final = await _wait_for_job(async_client, response.json()["job_id"])
        assert final["status"] == "failed", final
        assert "requires OrcaSlicer" in str(final)
        assert calls == []

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_bed_type_omitted_leaves_process_profile_untouched(self, async_client: AsyncClient, slice_test_setup):
        """Companion to the override test: the patch must NOT fire when the
        client omits bed_type, so the process preset's own curr_bed_type
        (or absence thereof) is forwarded to the sidecar unchanged."""
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = bytes(request.content)
            return httpx.Response(
                status_code=200,
                content=_make_3mf_with_settings(),
                headers={
                    "x-print-time-seconds": "10",
                    "x-filament-used-g": "0.1",
                    "x-filament-used-mm": "1.0",
                },
            )

        _install_mock_sidecar(handler)
        response = await async_client.post(
            f"/api/v1/library/files/{slice_test_setup['src_file_id']}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert response.status_code == 202
        final = await _wait_for_job(async_client, response.json()["job_id"])
        assert final["status"] == "completed", final
        assert b"curr_bed_type" not in captured["body"], (
            "bed_type must stay out of the process JSON when no override is set"
        )

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_auto_orient_and_arrange_reach_the_sidecar(self, async_client: AsyncClient, slice_test_setup):
        """#2548: the two layout passes are per-slice options, so ticking
        them in the SliceModal has to come out the other end as the
        sidecar's ``orient`` / ``arrange`` form fields. Before this the
        flags existed on the wire but only #1493's cross-class detector
        could set arrange, and nothing at all could set orient."""
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = bytes(request.content)
            return httpx.Response(
                status_code=200,
                content=_make_3mf_with_settings(),
                headers={
                    "x-print-time-seconds": "10",
                    "x-filament-used-g": "0.1",
                    "x-filament-used-mm": "1.0",
                },
            )

        _install_mock_sidecar(handler)
        response = await async_client.post(
            f"/api/v1/library/files/{slice_test_setup['src_file_id']}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
                "auto_orient": True,
                "auto_arrange": True,
            },
        )
        assert response.status_code == 202
        final = await _wait_for_job(async_client, response.json()["job_id"])
        assert final["status"] == "completed", final

        assert b'name="orient"' in captured["body"]
        assert b'name="arrange"' in captured["body"]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_layout_flags_absent_by_default(self, async_client: AsyncClient, slice_test_setup):
        """Companion to the above. Both default to off, and off is expressed
        by omitting the field — the sidecar reads any present value as
        truthy, so a "false" on the wire would auto-arrange every slice."""
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = bytes(request.content)
            return httpx.Response(
                status_code=200,
                content=_make_3mf_with_settings(),
                headers={
                    "x-print-time-seconds": "10",
                    "x-filament-used-g": "0.1",
                    "x-filament-used-mm": "1.0",
                },
            )

        _install_mock_sidecar(handler)
        response = await async_client.post(
            f"/api/v1/library/files/{slice_test_setup['src_file_id']}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert response.status_code == 202
        final = await _wait_for_job(async_client, response.json()["job_id"])
        assert final["status"] == "completed", final

        assert b'name="orient"' not in captured["body"]
        assert b'name="arrange"' not in captured["body"]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_invalid_preset_id_surfaces_as_failed_job_with_status_400(
        self, async_client: AsyncClient, slice_test_setup
    ):
        _install_mock_sidecar(lambda r: httpx.Response(200, content=b""))
        response = await async_client.post(
            f"/api/v1/library/files/{slice_test_setup['src_file_id']}/slice",
            json={
                # Swap printer/filament — both exist but wrong preset_type.
                "printer_preset_id": slice_test_setup["filament_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["printer_id"],
            },
        )
        assert response.status_code == 202

        final = await _wait_for_job(async_client, response.json()["job_id"])
        assert final["status"] == "failed"
        assert final["error_status"] == 400
        assert "preset_type" in (final["error_detail"] or "")

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_unknown_preferred_slicer_fails_with_400(
        self, async_client: AsyncClient, db_session, slice_test_setup
    ):
        await db_session.execute(
            SettingsModel.__table__.update().where(SettingsModel.key == "preferred_slicer").values(value="prusaslicer")
        )
        await db_session.commit()

        _install_mock_sidecar(lambda r: httpx.Response(200, content=b""))
        response = await async_client.post(
            f"/api/v1/library/files/{slice_test_setup['src_file_id']}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert response.status_code == 202
        final = await _wait_for_job(async_client, response.json()["job_id"])
        assert final["status"] == "failed"
        assert final["error_status"] == 400
        assert "preferred_slicer" in (final["error_detail"] or "")

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_sidecar_unreachable_fails_with_502(self, async_client: AsyncClient, slice_test_setup):
        def handler(_: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        _install_mock_sidecar(handler)
        response = await async_client.post(
            f"/api/v1/library/files/{slice_test_setup['src_file_id']}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert response.status_code == 202
        final = await _wait_for_job(async_client, response.json()["job_id"])
        assert final["status"] == "failed"
        assert final["error_status"] == 502
        assert "unreachable" in (final["error_detail"] or "").lower()

    @pytest.mark.asyncio
    @pytest.mark.integration
    @pytest.mark.parametrize(
        ("source_printer", "target_printer", "should_retry", "filament_overrides"),
        [
            ("Bambu Lab X1 Carbon", "X1C", True, {}),
            ("Bambu Lab X1 Carbon", "X1C", False, {"nozzle_temperatures": [230]}),
            ("Bambu Lab X1 Carbon", "X1C", False, {"initial_layer_nozzle_temperatures": [235]}),
            ("Bambu Lab X1 Carbon", "X1C", False, {"filament_flow_ratios": [0.94]}),
            ("Bambu Lab P1S", "X1C", False, {}),
            (None, "X1C", False, {}),
            ("Unknown model", "Unknown model", False, {}),
        ],
    )
    async def test_3mf_falls_back_to_embedded_settings_on_cli_failure(
        self,
        async_client: AsyncClient,
        db_session,
        slice_test_setup,
        monkeypatch,
        source_printer,
        target_printer,
        should_retry,
        filament_overrides,
    ):
        from backend.app.services import preset_resolver

        resolve_preset_ref = preset_resolver.resolve_preset_ref
        printer_profile_reads = []

        async def resolve_once(db, user, ref, slot):
            resolved = await resolve_preset_ref(db, user, ref, slot)
            if slot == "printer":
                printer_profile_reads.append(resolved)
            return resolved

        monkeypatch.setattr(preset_resolver, "resolve_preset_ref", resolve_once)
        src_3mf_path = slice_test_setup["tmp_path"] / "library" / "files" / "complex.3mf"
        printer = await db_session.get(LocalPreset, slice_test_setup["printer_id"])
        printer.setting = json.dumps({"printer_model": target_printer})
        settings_payload = {"prime_tower_brim_width": "-1"}
        if source_printer is not None:
            settings_payload["printer_model"] = source_printer
        src_3mf_path.write_bytes(_make_3mf_with_settings(settings_payload))
        threemf = LibraryFile(
            filename="complex.3mf",
            file_path=str(src_3mf_path.relative_to(slice_test_setup["tmp_path"])),
            file_type="3mf",
            file_size=src_3mf_path.stat().st_size,
        )
        db_session.add(threemf)
        await db_session.commit()
        await db_session.refresh(threemf)

        call_count = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            call_count["n"] += 1
            # First call: profile triplet present → simulate CLI 5xx
            if call_count["n"] == 1:
                return httpx.Response(
                    status_code=500,
                    json={"message": "Failed to slice the model"},
                )
            # Retry: no profile triplet → succeed with embedded settings
            return httpx.Response(
                status_code=200,
                content=_make_3mf_with_settings(),
                headers={
                    "x-print-time-seconds": "100",
                    "x-filament-used-g": "1.0",
                    "x-filament-used-mm": "100",
                },
            )

        _install_mock_sidecar(handler)
        response = await async_client.post(
            f"/api/v1/library/files/{threemf.id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
                **filament_overrides,
            },
        )
        assert response.status_code == 202

        final = await _wait_for_job(async_client, response.json()["job_id"])
        assert len(printer_profile_reads) == 1
        if not should_retry:
            assert final["status"] == "failed", final
            assert final["error_status"] == 502
            assert call_count["n"] == 1
            return
        assert final["status"] == "completed", final
        assert final["result"]["used_embedded_settings"] is True
        assert call_count["n"] == 2  # primary + fallback retry

    @pytest.mark.asyncio
    @pytest.mark.integration
    @pytest.mark.parametrize("flow", ["High Flow", "Standard", None, "sidecar failure"])
    async def test_imported_orca_high_flow_profile_requires_matching_output(
        self, async_client: AsyncClient, db_session, slice_test_setup, monkeypatch, flow
    ):
        from unittest.mock import AsyncMock

        from backend.app.services import orca_profiles

        monkeypatch.setattr(orca_profiles, "fetch_and_cache_base_profile", AsyncMock(return_value=None))
        profile = {
            "type": "machine",
            "name": "PrintOps H2S High Flow fixture",
            "from": "User",
            "inherits": "Bambu Lab H2S 0.4 nozzle",
            "printer_model": "Bambu Lab H2S",
            "nozzle_volume_type": ["High Flow"],
        }
        result = await orca_profiles.import_orca_file("h2s-hf.json", json.dumps(profile).encode(), db_session)
        assert result["imported"] == 1, result
        await db_session.commit()
        response = await async_client.get("/api/v1/local-presets/")
        assert response.status_code == 200, response.text
        preset_id = next(item["id"] for item in response.json()["printer"] if item["name"] == profile["name"])
        path = slice_test_setup["tmp_path"] / "library" / "files" / "h2s-source.3mf"
        path.write_bytes(
            _make_3mf_with_settings({"printer_model": "Bambu Lab H2S", "nozzle_volume_type": ["Standard"]})
        )
        source = LibraryFile(
            filename=path.name,
            file_path=str(path.relative_to(slice_test_setup["tmp_path"])),
            file_type="3mf",
            file_size=path.stat().st_size,
        )
        db_session.add(source)
        await db_session.commit()
        await db_session.refresh(source)
        captured = []

        def handler(request: httpx.Request) -> httpx.Response:
            if not _is_slice_post(request):
                return httpx.Response(404)
            captured.append(request.content)
            settings = {"printer_model": "Bambu Lab H2S"}
            if flow == "sidecar failure":
                if len(captured) == 1:
                    return httpx.Response(500, json={"message": "Failed to slice the model"})
                settings["nozzle_volume_type"] = ["Standard"]
            elif flow is not None:
                settings["nozzle_volume_type"] = [flow]
            return httpx.Response(200, content=_make_3mf_with_settings(settings))

        _install_mock_sidecar(handler)
        response = await async_client.post(
            f"/api/v1/library/files/{source.id}/slice",
            json={
                "printer_preset": {"source": "local", "id": str(preset_id)},
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert response.status_code == 202, response.text
        final = await _wait_for_job(async_client, response.json()["job_id"])
        assert len(captured) == 1
        assert json.dumps(profile).encode() in captured[0]
        if flow == "High Flow":
            assert final["status"] == "completed", final
        else:
            assert final["status"] == "failed", final
            assert final["error_status"] == 502
            message = "Failed to slice the model" if flow == "sidecar failure" else "High Flow"
            assert message in final["error_detail"]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_stl_does_not_fall_back_on_cli_failure(self, async_client: AsyncClient, slice_test_setup):
        # STL has no embedded settings — the CLI 5xx is terminal.
        call_count = {"n": 0}

        def handler(_: httpx.Request) -> httpx.Response:
            call_count["n"] += 1
            return httpx.Response(
                status_code=500,
                json={"message": "Failed to slice the model"},
            )

        _install_mock_sidecar(handler)
        response = await async_client.post(
            f"/api/v1/library/files/{slice_test_setup['src_file_id']}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert response.status_code == 202
        final = await _wait_for_job(async_client, response.json()["job_id"])
        assert final["status"] == "failed"
        assert final["error_status"] == 502
        assert call_count["n"] == 1  # No retry for STL

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_3mf_input_forwarded_unmodified_to_sidecar(
        self, async_client: AsyncClient, db_session, slice_test_setup
    ):
        # 3MF input must be forwarded to the sidecar verbatim — every
        # Metadata/*.config the source carries (project_settings,
        # model_settings, slice_info, cut_information) is needed by the
        # CLI to find plate definitions and baseline config; an earlier
        # version of this code stripped them and caused the CLI to
        # silently exit immediately after "Initializing StaticPrintConfigs"
        # for every 3MF slice. --load-settings overrides the specific
        # fields the user changed; the rest comes from the embedded data.
        src_3mf_path = slice_test_setup["tmp_path"] / "library" / "files" / "real.3mf"
        src_3mf_path.write_bytes(_make_3mf_with_settings({"prime_tower_brim_width": "-1"}))
        threemf = LibraryFile(
            filename="real.3mf",
            file_path=str(src_3mf_path.relative_to(slice_test_setup["tmp_path"])),
            file_type="3mf",
            file_size=src_3mf_path.stat().st_size,
        )
        db_session.add(threemf)
        await db_session.commit()
        await db_session.refresh(threemf)

        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = request.content
            return httpx.Response(
                status_code=200,
                content=_make_3mf_with_settings(),
                headers={
                    "x-print-time-seconds": "1",
                    "x-filament-used-g": "0",
                    "x-filament-used-mm": "0",
                },
            )

        _install_mock_sidecar(handler)
        response = await async_client.post(
            f"/api/v1/library/files/{threemf.id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert response.status_code == 202
        final = await _wait_for_job(async_client, response.json()["job_id"])
        assert final["status"] == "completed", final

        # Recover the embedded zip from the multipart body and assert ALL
        # the source's Metadata/*.config files are still present — the
        # opposite of the previous (broken) "strip everything" test.
        body = captured["body"]
        pk = body.find(b"PK\x03\x04")
        assert pk >= 0, "3MF body not found in multipart payload"
        with zipfile.ZipFile(io.BytesIO(body[pk:]), "r") as zin:
            names = set(zin.namelist())
        assert "Metadata/project_settings.config" in names
        assert "Metadata/model_settings.config" in names
        assert "Metadata/slice_info.config" in names
        assert "Metadata/cut_information.xml" in names
        assert "3D/3dmodel.model" in names


# ---------------------------------------------------------------------------
# GET /slice-jobs/{id}
# ---------------------------------------------------------------------------


class TestSliceJobs:
    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_unknown_job_returns_404(self, async_client: AsyncClient):
        # Sweep dispatcher state so a fresh ID is unknown.
        slice_dispatch._jobs.clear()
        r = await async_client.get("/api/v1/slice-jobs/999999")
        assert r.status_code == 404

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_completed_job_returns_result(self, async_client: AsyncClient):
        async def run(_job_id: int) -> dict:
            return {"archive_id": 42}

        job = await slice_dispatch.enqueue(
            kind="archive",
            source_id=7,
            source_name="example.3mf",
            run=run,
        )
        await slice_dispatch._tasks[job.id]

        response = await async_client.get(f"/api/v1/slice-jobs/{job.id}")

        assert response.status_code == 200
        assert response.json()["result"] == {"archive_id": 42}


# ---------------------------------------------------------------------------
# POST /archives/{id}/slice — re-sliced archive reflects the target printer
# ---------------------------------------------------------------------------


def _make_sliced_3mf(printer_model_id: str, bed_type: str | None = None) -> bytes:
    """A minimal sliced-output 3MF that embeds a printer_model_id in
    slice_info.config, the way a real Bambu Studio / OrcaSlicer export does.
    ThreeMFParser reads this into metadata['sliced_for_model']. When
    ``bed_type`` is set, also embed ``curr_bed_type`` so the parser surfaces
    ``metadata['bed_type']`` — needed for the bed-type lift assertion in
    TestSliceArchiveReslicedBedType."""
    extra_meta = f"<metadata key='curr_bed_type' value='{bed_type}'/>" if bed_type else ""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("3D/3dmodel.model", "<model/>")
        zf.writestr(
            "Metadata/slice_info.config",
            (
                "<config><plate>"
                f"<metadata key='printer_model_id' value='{printer_model_id}'/>"
                f"{extra_meta}"
                "</plate></config>"
            ),
        )
    return buf.getvalue()


class TestCrossClassSliceAllLoop:
    """#1493: when the user picks "Slice all plates" on a cross-class source
    (X1C → H2D), PrintOps must NOT send a single ``--slice 0 --arrange 1``
    call — that consolidates every plate's objects onto one bed via BS's
    project-wide arrange. Instead it loops per plate (``plate=N, arrange=true``)
    and merges the N single-plate outputs into one multi-plate 3MF locally.
    This test mocks the sidecar to assert (a) N calls happen, one per plate,
    each with arrange=true, and (b) the resulting archive's stored 3MF
    contains plate_1..plate_N.gcode entries."""

    @staticmethod
    def _make_multi_plate_x1c_source(plate_count: int = 3) -> bytes:
        """Source 3MF: X1C-stamped, N plates declared via model_settings."""
        plate_blocks = "\n".join(
            f'<plate><metadata key="plater_id" value="{i}"/></plate>' for i in range(1, plate_count + 1)
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("3D/3dmodel.model", "<model/>")
            zf.writestr(
                "Metadata/project_settings.config",
                json.dumps({"printer_model": "Bambu Lab X1 Carbon"}),
            )
            zf.writestr(
                "Metadata/model_settings.config",
                f"<?xml version='1.0'?>\n<config>\n{plate_blocks}\n</config>\n",
            )
        return buf.getvalue()

    @staticmethod
    def _make_single_plate_sliced_output(plate_num: int) -> bytes:
        """Mock per-plate output: looks like what BS CLI returns for
        --slice N. Carries an H2D project_settings (target), a one-line
        slice_info <plate> block, and a per-plate gcode + thumbnail."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("3D/3dmodel.model", "<model/>")
            zf.writestr(
                "Metadata/project_settings.config",
                json.dumps({"printer_model": "Bambu Lab H2D"}),
            )
            zf.writestr("Metadata/model_settings.config", "<config/>")
            zf.writestr(
                "Metadata/slice_info.config",
                f"<config><plate><metadata key='index' value='{plate_num}'/>"
                f"<metadata key='printer_model_id' value='O1D'/></plate></config>",
            )
            zf.writestr(f"Metadata/plate_{plate_num}.gcode", f"G{plate_num}".encode())
            zf.writestr(f"Metadata/plate_{plate_num}.gcode.md5", b"deadbeef")
            zf.writestr(f"Metadata/plate_{plate_num}.json", b"{}")
            zf.writestr(f"Metadata/plate_{plate_num}.png", f"P{plate_num}".encode())
        return buf.getvalue()

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_library_single_plate_slices_with_embedded_settings(
        self, async_client: AsyncClient, db_session, slice_test_setup
    ):
        """The file viewer's 'as designed' option needs no process preset."""
        tmp_path = slice_test_setup["tmp_path"]
        source_path = tmp_path / "library" / "files" / "as-designed.3mf"
        source_path.write_bytes(self._make_multi_plate_x1c_source(plate_count=1))
        source = LibraryFile(
            filename=source_path.name,
            file_path=str(source_path.relative_to(tmp_path)),
            file_type="3mf",
            file_size=source_path.stat().st_size,
        )
        db_session.add(source)
        await db_session.commit()

        def handler(request: httpx.Request) -> httpx.Response:
            if not _is_slice_post(request):
                return httpx.Response(404)
            return httpx.Response(
                200,
                content=self._make_single_plate_sliced_output(1),
                headers={"x-print-time-seconds": "300", "x-filament-used-g": "2.0"},
            )

        _install_mock_sidecar(handler)
        response = await async_client.post(
            f"/api/v1/library/files/{source.id}/slice",
            json={"use_embedded_settings": True, "plate": 1},
        )
        assert response.status_code == 202, response.text
        final = await _wait_for_job(async_client, response.json()["job_id"])
        assert final["status"] == "completed", final
        assert final["result"]["used_embedded_settings"] is True

    @pytest.mark.asyncio
    @pytest.mark.integration
    @pytest.mark.parametrize("retry_plate", [False, True])
    async def test_loops_per_plate_when_cross_class_with_plate_zero(
        self,
        async_client: AsyncClient,
        db_session,
        slice_test_setup,
        printer_factory,
        archive_factory,
        monkeypatch,
        retry_plate,
    ):
        from backend.app.models.archive import PrintArchive

        tmp_path = slice_test_setup["tmp_path"]
        monkeypatch.setattr(app_settings, "archive_dir", tmp_path / "archive")

        src_dir = tmp_path / "archives" / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        src_3mf = src_dir / "mewtwo.3mf"
        src_3mf.write_bytes(self._make_multi_plate_x1c_source(plate_count=3))
        printer = await printer_factory()
        source = await archive_factory(
            printer.id,
            filename="mewtwo.3mf",
            file_path=str(src_3mf.relative_to(tmp_path)),
            sliced_for_model="X1C",
            with_run=False,
        )

        # H2D target preset — the cross-class detector reads the
        # ``printer_model`` field off the resolved JSON.
        h2d = LocalPreset(
            name="# Bambu Lab H2D 0.4 nozzle",
            preset_type="printer",
            source="orcaslicer",
            setting=json.dumps({"name": "Bambu Lab H2D 0.4 nozzle", "printer_model": "Bambu Lab H2D"}),
        )
        db_session.add(h2d)
        await db_session.commit()
        await db_session.refresh(h2d)

        # Mock sidecar: capture every request and respond with that
        # plate's single-plate output. We expect one request per plate
        # in the source (3 here).
        captured_requests: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            # Multipart bodies aren't trivially parseable here; pull
            # the plate field by string search since the helper sends
            # ``name="plate"`` immediately followed by the value.
            body = request.content
            plate = None
            marker = b'name="plate"\r\n\r\n'
            idx = body.find(marker)
            if idx != -1:
                # Find the next CRLF after the value start.
                start = idx + len(marker)
                end = body.find(b"\r\n", start)
                try:
                    plate = int(body[start:end].decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    plate = None
            arrange_in_body = b'name="arrange"' in body
            captured_requests.append({"plate": plate, "arrange": arrange_in_body})
            if retry_plate and plate == 2 and arrange_in_body:
                return httpx.Response(500, json={"message": "arrange failed: no free position"})

            return httpx.Response(
                status_code=200,
                content=self._make_single_plate_sliced_output(plate or 1),
                headers={
                    "x-print-time-seconds": "600",
                    "x-filament-used-g": "5.0",
                    "x-filament-used-mm": "1600.0",
                },
            )

        _install_mock_sidecar(handler)

        # plate=0 + cross-class triplet → backend should enter the
        # per-plate loop, slice each of the 3 plates with arrange=True,
        # and merge into one archive.
        resp = await async_client.post(
            f"/api/v1/archives/{source.id}/slice",
            json={
                "printer_preset": {"source": "local", "id": str(h2d.id)},
                "process_preset": {"source": "local", "id": str(slice_test_setup["process_id"])},
                "filament_presets": [{"source": "local", "id": str(slice_test_setup["filament_id"])}],
                "plate": 0,
            },
        )
        assert resp.status_code == 202, resp.text

        final = await _wait_for_job(async_client, resp.json()["job_id"], timeout=15.0)
        assert final["status"] == "completed", final

        attempts = [(call["plate"], call["arrange"]) for call in captured_requests]
        expected = [(1, True), (2, True), (3, True)]
        if retry_plate:
            expected.insert(2, (2, False))
        assert attempts == expected

        # The merged archive has plate_1..plate_3.gcode inside its one
        # output 3MF (single PrintOps archive, three plates).
        new_archive = await db_session.get(PrintArchive, final["result"]["archive_id"])
        archive_path = tmp_path / new_archive.file_path
        with zipfile.ZipFile(archive_path, "r") as zf:
            entries = set(zf.namelist())
        assert "Metadata/plate_1.gcode" in entries
        assert "Metadata/plate_2.gcode" in entries
        assert "Metadata/plate_3.gcode" in entries
        # Per-plate-result totals are summed onto the merged archive.
        assert new_archive.print_time_seconds == 600 * 3
        assert new_archive.filament_used_grams == pytest.approx(5.0 * 3)

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_user_requested_arrange_also_loops_per_plate(
        self, async_client: AsyncClient, db_session, slice_test_setup, printer_factory, archive_factory, monkeypatch
    ):
        """#2548 inherits #1493's hazard. The per-plate loop exists because
        ``--arrange`` is project-wide: a single ``--slice 0 --arrange 1``
        collapses every plate's objects onto one bed. That is a property of
        the flag, not of the cross-class detour that first needed it — so a
        user ticking auto-arrange over "all plates" on a SAME-class source
        must take the same loop. Keying the loop on the cross-class decision
        alone would send one call and silently return a one-plate result.
        """
        from backend.app.models.archive import PrintArchive

        tmp_path = slice_test_setup["tmp_path"]
        monkeypatch.setattr(app_settings, "archive_dir", tmp_path / "archive")

        src_dir = tmp_path / "archives" / "src_same_class"
        src_dir.mkdir(parents=True, exist_ok=True)
        src_3mf = src_dir / "tray.3mf"
        src_3mf.write_bytes(self._make_multi_plate_x1c_source(plate_count=2))
        printer = await printer_factory()
        source = await archive_factory(
            printer.id,
            filename="tray.3mf",
            file_path=str(src_3mf.relative_to(tmp_path)),
            sliced_for_model="X1C",
            with_run=False,
        )

        # X1C target: same nozzle class as the X1C source, so #1493's
        # detector stays off and only the user's flag is in play.
        x1c = LocalPreset(
            name="# Bambu Lab X1 Carbon 0.4 nozzle",
            preset_type="printer",
            source="orcaslicer",
            setting=json.dumps({"name": "Bambu Lab X1 Carbon 0.4 nozzle", "printer_model": "Bambu Lab X1 Carbon"}),
        )
        db_session.add(x1c)
        await db_session.commit()
        await db_session.refresh(x1c)
        captured_requests: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if not _is_slice_post(request):
                return httpx.Response(404)
            body = request.content
            plate = None
            marker = b'name="plate"\r\n\r\n'
            idx = body.find(marker)
            if idx != -1:
                start = idx + len(marker)
                end = body.find(b"\r\n", start)
                try:
                    plate = int(body[start:end].decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    plate = None
            captured_requests.append(
                {
                    "plate": plate,
                    "arrange": b'name="arrange"' in body,
                    "orient": b'name="orient"' in body,
                }
            )
            return httpx.Response(
                status_code=200,
                content=self._make_single_plate_sliced_output(plate or 1),
                headers={
                    "x-print-time-seconds": "300",
                    "x-filament-used-g": "2.0",
                    "x-filament-used-mm": "800.0",
                },
            )

        _install_mock_sidecar(handler)

        resp = await async_client.post(
            f"/api/v1/archives/{source.id}/slice",
            json={
                "printer_preset": {"source": "local", "id": str(x1c.id)},
                "process_preset": {"source": "local", "id": str(slice_test_setup["process_id"])},
                "filament_presets": [{"source": "local", "id": str(slice_test_setup["filament_id"])}],
                "plate": 0,
                "auto_arrange": True,
                "auto_orient": True,
            },
        )
        assert resp.status_code == 202, resp.text
        final = await _wait_for_job(async_client, resp.json()["job_id"], timeout=15.0)
        assert final["status"] == "completed", final

        assert [c["plate"] for c in captured_requests] == [1, 2]
        assert all(c["arrange"] for c in captured_requests)
        # Orient rides along on every sub-slice too — it is per-object, so
        # dropping it on the loop path would quietly ignore the user's tick.
        assert all(c["orient"] for c in captured_requests)

        new_archive = await db_session.get(PrintArchive, final["result"]["archive_id"])
        with zipfile.ZipFile(tmp_path / new_archive.file_path, "r") as zf:
            entries = set(zf.namelist())
        assert "Metadata/plate_1.gcode" in entries
        assert "Metadata/plate_2.gcode" in entries

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_embedded_settings_slice_all_with_arrange_still_loops(
        self, async_client: AsyncClient, db_session, slice_test_setup, printer_factory, archive_factory, monkeypatch
    ):
        """ "Slice as designed" must not skip the loop. The project-wide
        collapse comes from ``--arrange``; where the print config came from
        has no bearing on it. Taking the single-call embedded branch here
        would return one consolidated plate for a job the user asked to
        slice as N — and the per-plate calls must still omit the profile
        triplet, or "as designed" would silently stop meaning that.
        """
        from backend.app.models.archive import PrintArchive

        tmp_path = slice_test_setup["tmp_path"]
        monkeypatch.setattr(app_settings, "archive_dir", tmp_path / "archive")

        src_dir = tmp_path / "archives" / "src_embedded"
        src_dir.mkdir(parents=True, exist_ok=True)
        src_3mf = src_dir / "kit.3mf"
        src_3mf.write_bytes(self._make_multi_plate_x1c_source(plate_count=2))
        printer = await printer_factory()
        source = await archive_factory(
            printer.id,
            filename="kit.3mf",
            file_path=str(src_3mf.relative_to(tmp_path)),
            sliced_for_model="X1C",
            with_run=False,
        )

        x1c = LocalPreset(
            name="# Bambu Lab X1 Carbon 0.4 nozzle",
            preset_type="printer",
            source="orcaslicer",
            setting=json.dumps({"name": "Bambu Lab X1 Carbon 0.4 nozzle", "printer_model": "Bambu Lab X1 Carbon"}),
        )
        db_session.add(x1c)
        await db_session.commit()
        await db_session.refresh(x1c)
        captured_requests: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if not _is_slice_post(request):
                return httpx.Response(404)
            body = request.content
            plate = None
            marker = b'name="plate"\r\n\r\n'
            idx = body.find(marker)
            if idx != -1:
                start = idx + len(marker)
                end = body.find(b"\r\n", start)
                try:
                    plate = int(body[start:end].decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    plate = None
            captured_requests.append(
                {
                    "plate": plate,
                    "arrange": b'name="arrange"' in body,
                    "has_profiles": b'name="printerProfile"' in body,
                }
            )
            return httpx.Response(
                status_code=200,
                content=self._make_single_plate_sliced_output(plate or 1),
                headers={
                    "x-print-time-seconds": "300",
                    "x-filament-used-g": "2.0",
                    "x-filament-used-mm": "800.0",
                },
            )

        _install_mock_sidecar(handler)

        resp = await async_client.post(
            f"/api/v1/archives/{source.id}/slice",
            json={
                "printer_preset": {"source": "local", "id": str(x1c.id)},
                "process_preset": {"source": "local", "id": str(slice_test_setup["process_id"])},
                "filament_presets": [{"source": "local", "id": str(slice_test_setup["filament_id"])}],
                "plate": 0,
                "use_embedded_settings": True,
                "auto_arrange": True,
            },
        )
        assert resp.status_code == 202, resp.text
        final = await _wait_for_job(async_client, resp.json()["job_id"], timeout=15.0)
        assert final["status"] == "completed", final

        assert [c["plate"] for c in captured_requests] == [1, 2]
        assert all(c["arrange"] for c in captured_requests)
        # No --load-settings on any sub-call: the file's own settings drive
        # each plate, which is what "slice as designed" promises.
        assert not any(c["has_profiles"] for c in captured_requests)
        assert final["result"]["used_embedded_settings"] is True

        new_archive = await db_session.get(PrintArchive, final["result"]["archive_id"])
        assert new_archive is not None
        with zipfile.ZipFile(tmp_path / new_archive.file_path, "r") as zf:
            entries = set(zf.namelist())
        assert "Metadata/plate_1.gcode" in entries
        assert "Metadata/plate_2.gcode" in entries

    @pytest.mark.asyncio
    @pytest.mark.integration
    @pytest.mark.parametrize("arrange_mode", ["normal", "forced", "requested"])
    async def test_cross_class_arrange_and_layout_fallback(
        self,
        async_client: AsyncClient,
        db_session,
        slice_test_setup,
        printer_factory,
        archive_factory,
        monkeypatch,
        arrange_mode,
    ):
        """The user's per-slice choice is a union with #1493's decision, not
        a replacement for it. Arrange is what keeps a class-crossing slice
        from landing in the target's dead zone or segfaulting ZFiller — so
        the default-false ``auto_arrange`` must not be able to turn it off.
        """
        tmp_path = slice_test_setup["tmp_path"]
        monkeypatch.setattr(app_settings, "archive_dir", tmp_path / "archive")

        src_dir = tmp_path / "archives" / "src_cross_single"
        src_dir.mkdir(parents=True, exist_ok=True)
        src_3mf = src_dir / "clip.3mf"
        src_3mf.write_bytes(self._make_multi_plate_x1c_source(plate_count=1))
        printer = await printer_factory()
        source = await archive_factory(
            printer.id,
            filename="clip.3mf",
            file_path=str(src_3mf.relative_to(tmp_path)),
            sliced_for_model="X1C",
            with_run=False,
        )

        h2d = LocalPreset(
            name="# Bambu Lab H2D 0.4 nozzle",
            preset_type="printer",
            source="orcaslicer",
            setting=json.dumps({"name": "Bambu Lab H2D 0.4 nozzle", "printer_model": "Bambu Lab H2D"}),
        )
        db_session.add(h2d)
        await db_session.commit()
        await db_session.refresh(h2d)

        arrange_attempts: list[bool] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if not _is_slice_post(request):
                return httpx.Response(404)
            arrange = b'name="arrange"' in request.content
            arrange_attempts.append(arrange)
            if arrange and arrange_mode != "normal":
                return httpx.Response(
                    500,
                    json={
                        "message": "Slicing failed with error from slicer: An error occurred when auto-arranging object(s)."
                    },
                )
            return httpx.Response(
                status_code=200,
                content=self._make_single_plate_sliced_output(1),
                headers={
                    "x-print-time-seconds": "300",
                    "x-filament-used-g": "2.0",
                    "x-filament-used-mm": "800.0",
                },
            )

        _install_mock_sidecar(handler)

        resp = await async_client.post(
            f"/api/v1/archives/{source.id}/slice",
            json={
                "printer_preset": {"source": "local", "id": str(h2d.id)},
                "process_preset": {"source": "local", "id": str(slice_test_setup["process_id"])},
                "filament_presets": [{"source": "local", "id": str(slice_test_setup["filament_id"])}],
                "plate": 1,
                "auto_arrange": arrange_mode == "requested",
            },
        )
        assert resp.status_code == 202, resp.text
        final = await _wait_for_job(async_client, resp.json()["job_id"], timeout=15.0)
        if arrange_mode == "requested":
            assert final["status"] == "failed", final
            assert "auto-arranging" in json.dumps(final)
        else:
            assert final["status"] == "completed", final
        assert arrange_attempts == ([True, False] if arrange_mode == "forced" else [True])


class TestSliceArchiveResliceModel:
    """Re-slicing an archive for a different printer must stamp the new
    archive with the printer it was sliced FOR, not the source's printer."""

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_reslice_uses_target_model_not_source_model(
        self, async_client: AsyncClient, db_session, slice_test_setup, printer_factory, archive_factory, monkeypatch
    ):
        from backend.app.models.archive import PrintArchive

        tmp_path = slice_test_setup["tmp_path"]
        # archive_dir is a static path off the real data dir; point it under
        # base_dir (= tmp_path) so the new archive's file resolves there.
        monkeypatch.setattr(app_settings, "archive_dir", tmp_path / "archive")

        # Source archive: a 3MF that was sliced for an X1C.
        src_dir = tmp_path / "archives" / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        src_3mf = src_dir / "cube.3mf"
        src_3mf.write_bytes(_make_3mf_with_settings())
        printer = await printer_factory()
        source = await archive_factory(
            printer.id,
            filename="cube.3mf",
            file_path=str(src_3mf.relative_to(tmp_path)),
            sliced_for_model="X1C",
            extra_data={"cost_source": "spoolman", "keep": "value"},
            with_run=False,
        )
        source_id = source.id

        # The slicer returns a 3MF whose embedded printer_model_id is O1D (H2D).
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                status_code=200,
                content=_make_sliced_3mf("O1D"),
                headers={
                    "x-print-time-seconds": "600",
                    "x-filament-used-g": "5.0",
                    "x-filament-used-mm": "1600.0",
                },
            )

        _install_mock_sidecar(handler)

        resp = await async_client.post(
            f"/api/v1/archives/{source_id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert resp.status_code == 202, resp.text

        final = await _wait_for_job(async_client, resp.json()["job_id"])
        assert final["status"] == "completed", final

        new_id = final["result"]["archive_id"]
        assert new_id != source_id

        new_archive = await db_session.get(PrintArchive, new_id)
        assert new_archive.status == "archived" and new_archive.cost == 0.12
        assert new_archive.started_at is None and new_archive.completed_at is None
        assert new_archive.sliced_for_model == "H2D"
        assert new_archive.extra_data.get("keep") == "value"
        assert "cost_source" not in new_archive.extra_data

        # Source archive is untouched.
        source_reloaded = await db_session.get(PrintArchive, source_id)
        assert source_reloaded.sliced_for_model == "X1C"
        assert source_reloaded.extra_data["cost_source"] == "spoolman"

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_cross_model_reslice_drops_source_printer_id(
        self, async_client: AsyncClient, db_session, slice_test_setup, printer_factory, archive_factory, monkeypatch
    ):
        """A cross-model re-slice (source's X1C → target's H2D) must not carry
        over ``source.printer_id``. The archive card and reprint modal both
        read ``printer_id`` first and only fall back to ``sliced_for_model``
        when it's None, so leaving the inherited id makes the H2D-sliced card
        display the source's X1C printer name (the "Workshop H2C" bug)."""
        from backend.app.models.archive import PrintArchive

        tmp_path = slice_test_setup["tmp_path"]
        monkeypatch.setattr(app_settings, "archive_dir", tmp_path / "archive")

        src_dir = tmp_path / "archives" / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        src_3mf = src_dir / "cube.3mf"
        src_3mf.write_bytes(_make_3mf_with_settings())
        source_printer = await printer_factory()
        source = await archive_factory(
            source_printer.id,
            filename="cube.3mf",
            file_path=str(src_3mf.relative_to(tmp_path)),
            sliced_for_model="X1C",
            with_run=False,
        )
        source_id = source.id
        source_printer_id = source_printer.id

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                status_code=200,
                content=_make_sliced_3mf("O1D"),  # H2D
                headers={
                    "x-print-time-seconds": "600",
                    "x-filament-used-g": "5.0",
                    "x-filament-used-mm": "1600.0",
                },
            )

        _install_mock_sidecar(handler)

        resp = await async_client.post(
            f"/api/v1/archives/{source_id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert resp.status_code == 202, resp.text
        final = await _wait_for_job(async_client, resp.json()["job_id"])
        assert final["status"] == "completed", final

        new_archive = await db_session.get(PrintArchive, final["result"]["archive_id"])
        assert new_archive.sliced_for_model == "H2D"
        # Card / reprint modal will now fall back to the sliced_for_model
        # badge instead of showing the source printer's name.
        assert new_archive.printer_id is None

        # Source untouched: still bound to its original printer.
        source_reloaded = await db_session.get(PrintArchive, source_id)
        assert source_reloaded.printer_id == source_printer_id

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_same_model_reslice_preserves_source_printer_id(
        self, async_client: AsyncClient, db_session, slice_test_setup, printer_factory, archive_factory, monkeypatch
    ):
        """Same-model re-slice (X1C → X1C, e.g. just swapped a process preset)
        keeps ``printer_id`` so the reprint modal pre-selects the original
        printer. Only cross-model re-slices null it out."""
        from backend.app.models.archive import PrintArchive

        tmp_path = slice_test_setup["tmp_path"]
        monkeypatch.setattr(app_settings, "archive_dir", tmp_path / "archive")

        src_dir = tmp_path / "archives" / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        src_3mf = src_dir / "cube.3mf"
        src_3mf.write_bytes(_make_3mf_with_settings())
        source_printer = await printer_factory()
        source = await archive_factory(
            source_printer.id,
            filename="cube.3mf",
            file_path=str(src_3mf.relative_to(tmp_path)),
            sliced_for_model="X1C",
            with_run=False,
        )

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                status_code=200,
                content=_make_sliced_3mf("BL-P001"),  # X1C — same model as source
                headers={
                    "x-print-time-seconds": "600",
                    "x-filament-used-g": "5.0",
                    "x-filament-used-mm": "1600.0",
                },
            )

        _install_mock_sidecar(handler)

        resp = await async_client.post(
            f"/api/v1/archives/{source.id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert resp.status_code == 202, resp.text
        final = await _wait_for_job(async_client, resp.json()["job_id"])
        assert final["status"] == "completed", final

        new_archive = await db_session.get(PrintArchive, final["result"]["archive_id"])
        assert new_archive.sliced_for_model == "X1C"
        # Same-model: keep the source's printer assignment so reprint pre-selects it.
        assert new_archive.printer_id == source_printer.id

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_reslice_with_unknown_source_model_preserves_printer_id(
        self, async_client: AsyncClient, db_session, slice_test_setup, printer_factory, archive_factory, monkeypatch
    ):
        """When ``source.sliced_for_model`` is None (older archive that
        predates that column being populated), the backend can't tell whether
        this is a cross-model re-slice. Fail open and preserve ``printer_id``
        rather than spuriously nulling it — current pre-fix behaviour, kept
        as a deliberate edge case."""
        from backend.app.models.archive import PrintArchive

        tmp_path = slice_test_setup["tmp_path"]
        monkeypatch.setattr(app_settings, "archive_dir", tmp_path / "archive")

        src_dir = tmp_path / "archives" / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        src_3mf = src_dir / "cube.3mf"
        src_3mf.write_bytes(_make_3mf_with_settings())
        source_printer = await printer_factory()
        source = await archive_factory(
            source_printer.id,
            filename="cube.3mf",
            file_path=str(src_3mf.relative_to(tmp_path)),
            sliced_for_model=None,
            with_run=False,
        )

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                status_code=200,
                content=_make_sliced_3mf("O1D"),
                headers={
                    "x-print-time-seconds": "600",
                    "x-filament-used-g": "5.0",
                    "x-filament-used-mm": "1600.0",
                },
            )

        _install_mock_sidecar(handler)

        resp = await async_client.post(
            f"/api/v1/archives/{source.id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert resp.status_code == 202, resp.text
        final = await _wait_for_job(async_client, resp.json()["job_id"])
        assert final["status"] == "completed", final

        new_archive = await db_session.get(PrintArchive, final["result"]["archive_id"])
        # Insufficient info to decide cross-model → preserve printer_id.
        assert new_archive.printer_id == source_printer.id


class TestSliceArchiveReslicedThumbnail:
    """#1493 follow-up: the re-sliced archive's cover image preference order is
    source's per-plate render > sliced output's per-plate render >
    Auxiliaries marketing thumbnail. BS CLI rarely writes a fresh
    ``Metadata/plate_N.png`` on the sliced output, so the source's render
    of the same plate (closer to what's actually printing) wins over the
    project-wide marketing image."""

    @staticmethod
    def _make_source_with_plate_png(plate_png_bytes: bytes) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("3D/3dmodel.model", "<model/>")
            zf.writestr("Metadata/plate_1.png", plate_png_bytes)
            # Project-wide marketing image — the unwanted fallback target.
            zf.writestr("Auxiliaries/.thumbnails/thumbnail_middle.png", b"COVER_ART")
        return buf.getvalue()

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_uses_source_plate_png_when_sliced_output_lacks_one(
        self, async_client: AsyncClient, db_session, slice_test_setup, printer_factory, archive_factory, monkeypatch
    ):
        """Sliced output has no per-plate PNG (typical of BS CLI output
        with --arrange). The source's plate_1.png must win over the
        sliced output's Auxiliaries fallback."""
        from backend.app.models.archive import PrintArchive

        tmp_path = slice_test_setup["tmp_path"]
        monkeypatch.setattr(app_settings, "archive_dir", tmp_path / "archive")

        # Source has its own plate_1.png AND a project-wide cover.
        source_plate_marker = b"SOURCE_PLATE_RENDER"
        src_dir = tmp_path / "archives" / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        src_3mf = src_dir / "cube.3mf"
        src_3mf.write_bytes(self._make_source_with_plate_png(source_plate_marker))
        printer = await printer_factory()
        source = await archive_factory(
            printer.id,
            filename="cube.3mf",
            file_path=str(src_3mf.relative_to(tmp_path)),
            sliced_for_model="X1C",
            with_run=False,
        )

        # Mock slicer returns a 3MF with NO Metadata/plate_1.png — only
        # the Auxiliaries cover, mimicking BS CLI output with --arrange.
        def handler(request: httpx.Request) -> httpx.Response:
            sliced_buf = io.BytesIO()
            with zipfile.ZipFile(sliced_buf, "w") as zf:
                zf.writestr("3D/3dmodel.model", "<model/>")
                zf.writestr("Metadata/slice_info.config", "<config/>")
                zf.writestr("Auxiliaries/.thumbnails/thumbnail_middle.png", b"SLICED_COVER_ART")
            return httpx.Response(
                status_code=200,
                content=sliced_buf.getvalue(),
                headers={"x-print-time-seconds": "60", "x-filament-used-g": "1", "x-filament-used-mm": "100"},
            )

        _install_mock_sidecar(handler)

        resp = await async_client.post(
            f"/api/v1/archives/{source.id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert resp.status_code == 202, resp.text
        final = await _wait_for_job(async_client, resp.json()["job_id"])
        assert final["status"] == "completed", final

        new = await db_session.get(PrintArchive, final["result"]["archive_id"])
        assert new.thumbnail_path is not None
        thumb_full = tmp_path / new.thumbnail_path
        assert thumb_full.read_bytes() == source_plate_marker, (
            "Re-sliced archive's thumbnail should be the source's per-plate render, not the Auxiliaries cover art."
        )

    @staticmethod
    def _slice_info(filaments: list[tuple[str, str]]) -> str:
        rows = "".join(
            f'<filament id="{slot}" type="PLA" color="{colour}" used_m="1" used_g="1"/>' for slot, colour in filaments
        )
        return f'<config><plate><metadata key="index" value="1"/>{rows}</plate></config>'

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_skips_the_source_png_when_the_filament_colour_changed(
        self, async_client: AsyncClient, db_session, slice_test_setup, printer_factory, archive_factory, monkeypatch
    ):
        """Re-slicing with another filament colour must not keep showing the
        source's old-colour render (#725). The freshly drawn preview wins."""
        from PIL import Image

        from backend.app.models.archive import PrintArchive

        tmp_path = slice_test_setup["tmp_path"]
        monkeypatch.setattr(app_settings, "archive_dir", tmp_path / "archive")

        source_plate_marker = b"SOURCE_PLATE_RENDER"
        src_dir = tmp_path / "archives" / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        src_3mf = src_dir / "cube.3mf"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("3D/3dmodel.model", "<model/>")
            zf.writestr("Metadata/plate_1.png", source_plate_marker)
            zf.writestr("Metadata/plate_1_small.png", source_plate_marker)
            zf.writestr("Metadata/slice_info.config", self._slice_info([("1", "#0056B8")]))
        src_3mf.write_bytes(buf.getvalue())
        printer = await printer_factory()
        source = await archive_factory(
            printer.id,
            filename="cube.3mf",
            file_path=str(src_3mf.relative_to(tmp_path)),
            sliced_for_model="X1C",
            with_run=False,
        )

        triangle_model = (
            '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
            '<object id="1" type="model"><mesh><vertices>'
            '<vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/><vertex x="0" y="10" z="0"/>'
            '<vertex x="0" y="0" z="10"/></vertices><triangles>'
            '<triangle v1="0" v2="1" v3="2"/><triangle v1="0" v2="1" v3="3"/>'
            '<triangle v1="0" v2="2" v3="3"/><triangle v1="1" v2="2" v3="3"/>'
            '</triangles></mesh></object></resources><build><item objectid="1"/></build></model>'
        )

        def handler(request: httpx.Request) -> httpx.Response:
            # The same plate, re-sliced in red; BS CLI writes no preview.
            sliced_buf = io.BytesIO()
            with zipfile.ZipFile(sliced_buf, "w") as zf:
                zf.writestr("3D/3dmodel.model", triangle_model)
                zf.writestr("Metadata/plate_1.gcode", b"G1")
                zf.writestr("Metadata/slice_info.config", self._slice_info([("1", "#C8102E")]))
            return httpx.Response(
                status_code=200,
                content=sliced_buf.getvalue(),
                headers={"x-print-time-seconds": "60", "x-filament-used-g": "1", "x-filament-used-mm": "100"},
            )

        _install_mock_sidecar(handler)

        resp = await async_client.post(
            f"/api/v1/archives/{source.id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert resp.status_code == 202, resp.text
        final = await _wait_for_job(async_client, resp.json()["job_id"])
        assert final["status"] == "completed", final

        new = await db_session.get(PrintArchive, final["result"]["archive_id"])
        assert new.thumbnail_path is not None
        thumb_bytes = (tmp_path / new.thumbnail_path).read_bytes()
        assert thumb_bytes != source_plate_marker, (
            "The re-sliced archive kept the source's old-colour render instead of the new colour."
        )
        # Saturated pixels only: the dark background dominates the average.
        pixels = list(Image.open(io.BytesIO(thumb_bytes)).convert("RGB").getdata())
        saturated = [p for p in pixels if max(p) - min(p) > 25]
        assert saturated
        r, g, b = (sum(c[i] for c in saturated) / len(saturated) for i in range(3))
        assert r > g and r > b, f"expected the red re-slice colour, got rgb=({r:.0f},{g:.0f},{b:.0f})"

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_falls_back_to_auxiliaries_when_source_lacks_plate_png(
        self, async_client: AsyncClient, db_session, slice_test_setup, printer_factory, archive_factory, monkeypatch
    ):
        """When the source has no per-plate render (unsliced library upload),
        the Auxiliaries marketing image from the sliced output is the
        next-best preview — better than no card thumbnail at all."""
        from backend.app.models.archive import PrintArchive

        tmp_path = slice_test_setup["tmp_path"]
        monkeypatch.setattr(app_settings, "archive_dir", tmp_path / "archive")

        # Source has no Metadata/plate_1.png at all.
        bare_buf = io.BytesIO()
        with zipfile.ZipFile(bare_buf, "w") as zf:
            zf.writestr("3D/3dmodel.model", "<model/>")
        src_dir = tmp_path / "archives" / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        src_3mf = src_dir / "bare.3mf"
        src_3mf.write_bytes(bare_buf.getvalue())
        printer = await printer_factory()
        source = await archive_factory(
            printer.id,
            filename="bare.3mf",
            file_path=str(src_3mf.relative_to(tmp_path)),
            sliced_for_model="X1C",
            with_run=False,
        )

        def handler(request: httpx.Request) -> httpx.Response:
            sliced_buf = io.BytesIO()
            with zipfile.ZipFile(sliced_buf, "w") as zf:
                zf.writestr("3D/3dmodel.model", "<model/>")
                zf.writestr("Metadata/slice_info.config", "<config/>")
                zf.writestr("Auxiliaries/.thumbnails/thumbnail_middle.png", b"COVER_ART_FALLBACK")
            return httpx.Response(
                status_code=200,
                content=sliced_buf.getvalue(),
                headers={"x-print-time-seconds": "60", "x-filament-used-g": "1", "x-filament-used-mm": "100"},
            )

        _install_mock_sidecar(handler)

        resp = await async_client.post(
            f"/api/v1/archives/{source.id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert resp.status_code == 202, resp.text
        final = await _wait_for_job(async_client, resp.json()["job_id"])
        assert final["status"] == "completed", final

        new = await db_session.get(PrintArchive, final["result"]["archive_id"])
        assert new.thumbnail_path is not None
        thumb_full = tmp_path / new.thumbnail_path
        assert thumb_full.read_bytes() == b"COVER_ART_FALLBACK"


class TestSliceArchiveReslicedBedType:
    """#1493 follow-up: the re-sliced archive's ``bed_type`` column must be
    set from the produced 3MF's ``curr_bed_type`` so the frontend's archive
    card shows the right build-plate badge (the card reads the column, not
    extra_data, so the value was previously invisible after a re-slice)."""

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_bed_type_lifted_from_sliced_output(
        self, async_client: AsyncClient, db_session, slice_test_setup, printer_factory, archive_factory, monkeypatch
    ):
        from backend.app.models.archive import PrintArchive

        tmp_path = slice_test_setup["tmp_path"]
        monkeypatch.setattr(app_settings, "archive_dir", tmp_path / "archive")

        src_dir = tmp_path / "archives" / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        src_3mf = src_dir / "cube.3mf"
        src_3mf.write_bytes(_make_3mf_with_settings())
        printer = await printer_factory()
        source = await archive_factory(
            printer.id,
            filename="cube.3mf",
            file_path=str(src_3mf.relative_to(tmp_path)),
            sliced_for_model="X1C",
            bed_type="Cool Plate",
            with_run=False,
        )

        # Mock slicer: produced 3MF declares a different plate type than
        # the source archive's ``Cool Plate``. The new column must reflect
        # the slicer's value (the user picked a different plate in the
        # SliceModal) instead of inheriting the source's.
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                status_code=200,
                content=_make_sliced_3mf("O1D", bed_type="Textured PEI Plate"),
                headers={
                    "x-print-time-seconds": "600",
                    "x-filament-used-g": "5.0",
                    "x-filament-used-mm": "1600.0",
                },
            )

        _install_mock_sidecar(handler)

        resp = await async_client.post(
            f"/api/v1/archives/{source.id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert resp.status_code == 202, resp.text

        final = await _wait_for_job(async_client, resp.json()["job_id"])
        assert final["status"] == "completed", final

        new = await db_session.get(PrintArchive, final["result"]["archive_id"])
        assert new.bed_type == "Textured PEI Plate"

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_bed_type_falls_back_to_source_when_missing_from_output(
        self, async_client: AsyncClient, db_session, slice_test_setup, printer_factory, archive_factory, monkeypatch
    ):
        """An older sidecar or sparse slice profile may produce a 3MF without
        ``curr_bed_type``. The source archive's ``bed_type`` is the right
        default in that case — better than leaving the badge blank."""
        from backend.app.models.archive import PrintArchive

        tmp_path = slice_test_setup["tmp_path"]
        monkeypatch.setattr(app_settings, "archive_dir", tmp_path / "archive")

        src_dir = tmp_path / "archives" / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        src_3mf = src_dir / "cube.3mf"
        src_3mf.write_bytes(_make_3mf_with_settings())
        printer = await printer_factory()
        source = await archive_factory(
            printer.id,
            filename="cube.3mf",
            file_path=str(src_3mf.relative_to(tmp_path)),
            sliced_for_model="X1C",
            bed_type="Cool Plate",
            with_run=False,
        )

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                status_code=200,
                # No bed_type embedded — simulates a sidecar that drops it.
                content=_make_sliced_3mf("O1D"),
                headers={
                    "x-print-time-seconds": "600",
                    "x-filament-used-g": "5.0",
                    "x-filament-used-mm": "1600.0",
                },
            )

        _install_mock_sidecar(handler)

        resp = await async_client.post(
            f"/api/v1/archives/{source.id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert resp.status_code == 202, resp.text

        final = await _wait_for_job(async_client, resp.json()["job_id"])
        assert final["status"] == "completed", final

        new = await db_session.get(PrintArchive, final["result"]["archive_id"])
        assert new.bed_type == "Cool Plate"


# ---------------------------------------------------------------------------
# Slicer content rejections surface instead of silently falling back
# ---------------------------------------------------------------------------


class TestSlicerRejectionMessage:
    """_slicer_rejection_message distinguishes a real slicer content rejection
    (surface it to the user) from a CLI crash (fall back to embedded)."""

    def test_extracts_bed_boundary_reason(self):
        text = (
            "Slicer CLI failed (500): Slicing failed with error from slicer: "
            "Some objects are located over the boundary of the heated bed.: "
            "Slicer process failed (exit code 204)\nstdout: trace ..."
        )
        assert _slicer_rejection_message(text) == "Some objects are located over the boundary of the heated bed."

    def test_extracts_filament_temp_reason(self):
        text = (
            "Slicer CLI failed (500): Slicing failed with error from slicer: "
            "The temperature difference of the filaments used is too large.: "
            "Slicer process failed (exit code 194)"
        )
        assert _slicer_rejection_message(text) == "The temperature difference of the filaments used is too large."

    def test_generic_cli_failure_is_not_a_rejection(self):
        # The #1201 CLI-crash signature carries no slicer error_string, so it
        # must still fall through to the embedded-settings fallback.
        assert _slicer_rejection_message("Slicer CLI failed (500): Failed to slice the model") is None

    def test_empty_or_unrelated_text(self):
        assert _slicer_rejection_message("") is None
        assert _slicer_rejection_message("Slicer sidecar unreachable: connection reset") is None

    def test_replaces_input_preset_invalid_placeholder_with_cli_error_line(self):
        # #1851: the CLI emits its catch-all "input preset file is invalid"
        # placeholder for every -5 exit, including real preset-vs-printer
        # compatibility rejections. The actual diagnostic only appears in the
        # stdout `[error] run NNNN:` line; the function must prefer that.
        text = (
            "Slicer CLI failed (500): Slicing failed with error from slicer: "
            "The input preset file is invalid and can not be parsed.: "
            "Slicer process failed (exit code 251)\n"
            "stdout: [2026-06-29 04:12:11.952784] [trace] Initializing StaticPrintConfigs\n"
            "[2026-06-29 04:12:12.175810] [error] run 3008: filament preset "
            "Generic PLA @BBL H2C (slot 1) is not compatible with printer "
            "Bambu Lab A1 0.4 nozzle.\n"
            "run found error, return -5, exit..."
        )
        assert (
            _slicer_rejection_message(text) == "filament preset Generic PLA @BBL H2C (slot 1) is not compatible with "
            "printer Bambu Lab A1 0.4 nozzle."
        )

    def test_keeps_meaningful_reason_even_when_cli_error_line_present(self):
        # When the headline error_string is already a useful reason (here:
        # the bed-boundary rejection), don't override it with a generic
        # `[error]` line that may just be the same message restated. Avoids
        # double-text duplication in the user-facing detail.
        text = (
            "Slicer CLI failed (500): Slicing failed with error from slicer: "
            "Some objects are located over the boundary of the heated bed.: "
            "Slicer process failed (exit code 204)\n"
            "stdout: [error] some unrelated stdout chatter"
        )
        assert _slicer_rejection_message(text) == "Some objects are located over the boundary of the heated bed."

    def test_cli_error_line_without_run_prefix(self):
        # The CLI sometimes logs `[error] <msg>` without the `run NNNN:`
        # prefix (different code paths). The regex must still pick it up.
        text = (
            "Slicer CLI failed (500): Slicing failed with error from slicer: "
            "The input preset file is invalid and can not be parsed.: "
            "Slicer process failed (exit code 251)\n"
            "stdout: [2026-06-29 12:00:00.000000] [error] Configuration parse failed: missing key 'printer_settings_id'"
        )
        assert _slicer_rejection_message(text) == "Configuration parse failed: missing key 'printer_settings_id'"


class TestSliceSlicerRejection:
    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_3mf_surfaces_slicer_rejection_instead_of_falling_back(
        self, async_client: AsyncClient, db_session, slice_test_setup
    ):
        """A real slicer content rejection (e.g. re-slicing for a printer with
        a smaller bed) must surface as a 400 — not silently fall back to the
        source 3MF's embedded settings, which would re-slice for the original
        printer and hide the problem."""
        src_3mf_path = slice_test_setup["tmp_path"] / "library" / "files" / "toobig.3mf"
        src_3mf_path.write_bytes(_make_3mf_with_settings())
        threemf = LibraryFile(
            filename="toobig.3mf",
            file_path=str(src_3mf_path.relative_to(slice_test_setup["tmp_path"])),
            file_type="3mf",
            file_size=src_3mf_path.stat().st_size,
        )
        db_session.add(threemf)
        await db_session.commit()
        await db_session.refresh(threemf)

        call_count = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            call_count["n"] += 1
            return httpx.Response(
                status_code=500,
                json={
                    "message": (
                        "Slicing failed with error from slicer: Some objects are "
                        "located over the boundary of the heated bed."
                    ),
                    "details": "Slicer process failed (exit code 204)",
                },
            )

        _install_mock_sidecar(handler)
        response = await async_client.post(
            f"/api/v1/library/files/{threemf.id}/slice",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
            },
        )
        assert response.status_code == 202

        final = await _wait_for_job(async_client, response.json()["job_id"])
        assert final["status"] == "failed", final
        assert final["error_status"] == 400
        assert "boundary of the heated bed" in (final["error_detail"] or "")
        # The slicer rejection must NOT trigger the embedded-settings retry.
        assert call_count["n"] == 1


# ---------------------------------------------------------------------------
# Nozzle-class re-slice guard — single-nozzle <-> dual-nozzle (H2D) is blocked
# ---------------------------------------------------------------------------

from fastapi import HTTPException  # noqa: E402

from backend.app.api.routes.library import guard_nozzle_class_reslice  # noqa: E402
from backend.app.services.filament_map import printer_profile_model  # noqa: E402


class TestPrinterProfileModel:
    """printer_profile_model (one resolver for the slice path) strips the
    '# ' clone prefix and the ' 0.4 nozzle' variant suffix, so a preset name
    resolves to the model code it really is."""

    def test_strips_nozzle_suffix(self):
        assert printer_profile_model(json.dumps({"name": "Bambu Lab H2D 0.4 nozzle"})) == "H2D"

    def test_strips_clone_prefix_and_suffix(self):
        assert printer_profile_model(json.dumps({"name": "# Bambu Lab X1 Carbon 0.4 nozzle"})) == "X1C"

    def test_bare_model_and_unreadable(self):
        assert printer_profile_model(json.dumps({"printer_model": "Bambu Lab H2D"})) == "H2D"
        assert printer_profile_model("not json") is None
        assert printer_profile_model(json.dumps({})) is None


class TestNozzleClassGuard:
    """guard_nozzle_class_reslice is now a no-op (#1493). Cross-class re-slicing
    is handled by the two-pass conversion in _run_slicer_with_fallback — so the
    guard never blocks. The function is kept (and these tests with it) so
    external forks / pinned versions that call it still link, and so a future
    regression that re-introduces a raise inside the helper gets caught here."""

    @staticmethod
    def _request() -> object:
        return type("_Req", (), {})()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("source_model", ["X1C", "H2D", None])
    async def test_source_model_does_not_block_reslice(self, source_model):
        await guard_nozzle_class_reslice(None, None, self._request(), source_model)

    @pytest.mark.asyncio
    async def test_null_request_is_a_noop(self):
        await guard_nozzle_class_reslice(None, None, None, "X1C")

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_archive_reslice_x1c_to_h2d_preset_path_is_not_400(
        self, async_client: AsyncClient, db_session, slice_test_setup, printer_factory, archive_factory, monkeypatch
    ):
        """End to end: the preset-driven archive re-slice from X1C to H2D no
        longer gets a synchronous 400 from the guard. It may still fail
        downstream (no sidecar in test env), but it must not be rejected by
        the nozzle-class guard's old "isn't supported yet" message."""
        tmp_path = slice_test_setup["tmp_path"]
        monkeypatch.setattr(app_settings, "archive_dir", tmp_path / "archive")

        src_dir = tmp_path / "archives" / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        src_3mf = src_dir / "cube.3mf"
        src_3mf.write_bytes(_make_3mf_with_settings())
        printer = await printer_factory()
        source = await archive_factory(
            printer.id,
            filename="cube.3mf",
            file_path=str(src_3mf.relative_to(tmp_path)),
            sliced_for_model="X1C",
            with_run=False,
        )

        h2d = LocalPreset(
            name="# Bambu Lab H2D 0.4 nozzle",
            preset_type="printer",
            source="orcaslicer",
            setting=json.dumps({"name": "Bambu Lab H2D 0.4 nozzle", "printer_model": "Bambu Lab H2D"}),
        )
        db_session.add(h2d)
        await db_session.commit()
        await db_session.refresh(h2d)

        resp = await async_client.post(
            f"/api/v1/archives/{source.id}/slice",
            json={
                "printer_preset": {"source": "local", "id": str(h2d.id)},
                "process_preset": {"source": "local", "id": str(slice_test_setup["process_id"])},
                "filament_presets": [{"source": "local", "id": str(slice_test_setup["filament_id"])}],
            },
        )
        if resp.status_code == 400:
            detail = resp.json().get("detail", "")
            assert "isn't supported" not in detail, f"guard still firing on preset path: {detail!r}"


@pytest.mark.parametrize("fallback", [False, True])
async def test_real_slice_and_retry_sanitize_project_indexes_before_sidecar_upload(
    fallback, db_session, slice_test_setup
):
    from email import policy
    from email.parser import BytesParser

    from backend.app.api.routes.library import _run_slicer_with_fallback
    from backend.app.schemas.slicer import SliceRequest

    printer = await db_session.get(LocalPreset, slice_test_setup["printer_id"])
    printer.setting = json.dumps({"printer_model": "Bambu Lab X1 Carbon"})
    await db_session.commit()

    observed = []

    def sidecar(request):
        if not _is_slice_post(request):
            return httpx.Response(200, json={})
        headers = f"Content-Type: {request.headers['content-type']}\r\nMIME-Version: 1.0\r\n\r\n".encode()
        message = BytesParser(policy=policy.default).parsebytes(headers + request.content)
        model = next(
            part for part in message.iter_parts() if part.get_param("name", header="content-disposition") == "file"
        )
        with zipfile.ZipFile(io.BytesIO(model.get_payload(decode=True))) as archive:
            observed.append(json.loads(archive.read("Metadata/project_settings.config")))
            assert archive.read("Metadata/model_settings.config") == b"<config><object id='1'/></config>"
        if fallback and len(observed) == 1:
            return httpx.Response(500, json={"message": "CLI crashed before slice completion"})
        return httpx.Response(200, content=_make_3mf_with_settings())

    _install_mock_sidecar(sidecar)
    _, embedded = await _run_slicer_with_fallback(
        db_session,
        model_bytes=_make_3mf_with_settings(
            {
                "printer_model": "Bambu Lab X1 Carbon",
                "wall_filament": "0",
                "sparse_infill_filament": 0,
                "solid_infill_filament": "0",
                "tree_support_wall_count": -1,
                "support_filament": "0",
                "support_interface_filament": "0",
                "layer_height": "0.2",
                "z_offset": "-1",
            }
        ),
        model_filename="makerworld.3mf",
        request=SliceRequest(
            printer_preset_id=slice_test_setup["printer_id"],
            process_preset_id=slice_test_setup["process_id"],
            filament_preset_id=slice_test_setup["filament_id"],
            plate=0,
            export_3mf=True,
        ),
        current_user_id=None,
    )
    assert embedded is fallback
    assert len(observed) == (2 if fallback else 1)
    assert all(
        config
        == {
            "printer_model": "Bambu Lab X1 Carbon",
            "support_filament": "0",
            "support_interface_filament": "0",
            "layer_height": "0.2",
            "z_offset": "-1",
        }
        for config in observed
    )


# ---------------------------------------------------------------------------
# #4074/#729: the planned filament map reaches the sidecar
# ---------------------------------------------------------------------------

_X2D_06_PROFILE = json.dumps(
    {
        "type": "machine",
        "name": "Bambu Lab X2D 0.6 nozzle",
        "printer_model": "Bambu Lab X2D",
        "nozzle_diameter": ["0.6", "0.6"],
        "physical_extruder_map": ["1", "0"],
    }
)

# A user's renamed copy names only itself and its system parent.
_WORKSHOP_X2D_06_PROFILE = json.dumps(
    {"type": "machine", "name": "Workshop printer", "inherits": "Bambu Lab X2D 0.6 nozzle"}
)


def _multipart_field(request: httpx.Request, name: str) -> str | None:
    """The value of one multipart form field in a mocked sidecar request."""
    headers = f"Content-Type: {request.headers['content-type']}\r\nMIME-Version: 1.0\r\n\r\n".encode()
    message = BytesParser(policy=policy.default).parsebytes(headers + request.content)
    for part in message.iter_parts():
        if part.get_param("name", header="content-disposition") == name:
            return part.get_payload(decode=True).decode("utf-8", "replace")
    return None


class TestPlannedFilamentMap:
    async def _run(
        self,
        db_session,
        slice_test_setup,
        monkeypatch,
        *,
        fitted,
        profile=_X2D_06_PROFILE,
        printer_scope=None,
        target_printer_id=None,
        slice_effect=None,
    ):
        from unittest.mock import AsyncMock

        from backend.app.api.routes.library import _run_slicer_with_fallback
        from backend.app.schemas.slicer import SliceRequest
        from backend.app.services import nozzle_fit

        printer = await db_session.get(LocalPreset, slice_test_setup["printer_id"])
        printer.setting = profile
        await db_session.commit()
        lookup = AsyncMock(return_value=[("X2D-1", fitted)] if fitted else [])
        monkeypatch.setattr(nozzle_fit, "fitted_nozzles_for", lookup)

        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if not _is_slice_post(request):
                return httpx.Response(404)
            seen.append(request)
            if slice_effect is not None:
                return httpx.Response(500, json={"message": slice_effect})
            return httpx.Response(
                200,
                content=_make_3mf_with_settings(),
                headers={"x-print-time-seconds": "1", "x-filament-used-g": "1", "x-filament-used-mm": "10"},
            )

        _install_mock_sidecar(handler)
        failure: Exception | None = None
        try:
            await _run_slicer_with_fallback(
                db_session,
                model_bytes=_make_3mf_with_settings({"printer_model": "Bambu Lab X2D"}),
                model_filename="x2d.3mf",
                request=SliceRequest(
                    printer_preset_id=slice_test_setup["printer_id"],
                    process_preset_id=slice_test_setup["process_id"],
                    filament_preset_id=slice_test_setup["filament_id"],
                    export_3mf=True,
                ),
                current_user_id=None,
                printer_scope=printer_scope,
                target_printer_id=target_printer_id,
            )
        except Exception as exc:  # noqa: BLE001 - the tests assert the failure
            failure = exc
        return seen, failure, lookup

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_the_fitting_side_is_named_when_nothing_moves(self, db_session, slice_test_setup, monkeypatch):
        from backend.app.services.nozzle_fit import FittedNozzle

        # 0.6 left, 0.4 right, a 0.6 profile: the sizes decide the left.
        seen, failure, _ = await self._run(
            db_session,
            slice_test_setup,
            monkeypatch,
            fitted=[FittedNozzle(0, "0.4"), FittedNozzle(1, "0.6")],
        )
        assert failure is None
        assert len(seen) == 1
        assert _multipart_field(seen[0], "filamentMap") == "1"

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_a_renamed_profile_is_fitted_too(self, db_session, slice_test_setup, monkeypatch):
        from backend.app.services.nozzle_fit import FittedNozzle

        seen, failure, lookup = await self._run(
            db_session,
            slice_test_setup,
            monkeypatch,
            profile=_WORKSHOP_X2D_06_PROFILE,
            fitted=[FittedNozzle(0, "0.4"), FittedNozzle(1, "0.6")],
        )
        assert failure is None
        assert lookup.await_args.kwargs["target_model"] == "X2D"
        assert _multipart_field(seen[0], "filamentMap") == "1"

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_both_sides_fitting_sends_no_map(self, db_session, slice_test_setup, monkeypatch):
        from backend.app.services.nozzle_fit import FittedNozzle

        seen, failure, _ = await self._run(
            db_session,
            slice_test_setup,
            monkeypatch,
            fitted=[FittedNozzle(0, "0.6"), FittedNozzle(1, "0.6")],
        )
        assert failure is None
        assert len(seen) == 1
        assert _multipart_field(seen[0], "filamentMap") is None

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_no_printer_read_permission_sends_no_map(self, db_session, slice_test_setup, monkeypatch):
        from backend.app.services.nozzle_fit import FittedNozzle

        seen, failure, lookup = await self._run(
            db_session,
            slice_test_setup,
            monkeypatch,
            fitted=[FittedNozzle(0, "0.4"), FittedNozzle(1, "0.6")],
            printer_scope=frozenset(),
        )
        assert failure is None
        lookup.assert_not_awaited()
        assert _multipart_field(seen[0], "filamentMap") is None

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_the_lookup_is_narrowed_to_the_target_printer(self, db_session, slice_test_setup, monkeypatch):
        from backend.app.services.nozzle_fit import FittedNozzle

        _, failure, lookup = await self._run(
            db_session,
            slice_test_setup,
            monkeypatch,
            fitted=[FittedNozzle(0, "0.4"), FittedNozzle(1, "0.6")],
            printer_scope={11, 12},
            target_printer_id=12,
        )
        assert failure is None
        allows = lookup.await_args.kwargs["allows"]
        assert allows(11) is False
        assert allows(12) is True

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_a_size_decided_map_is_not_retried_without_it(self, db_session, slice_test_setup, monkeypatch):
        from fastapi import HTTPException

        from backend.app.services.nozzle_fit import FittedNozzle

        seen, failure, _ = await self._run(
            db_session,
            slice_test_setup,
            monkeypatch,
            fitted=[FittedNozzle(0, "0.4"), FittedNozzle(1, "0.6")],
            slice_effect="Failed to slice the model",
        )
        assert isinstance(failure, HTTPException)
        # One attempt only: retrying with embedded settings would drop the
        # size-decided map and let the slicer choose the other nozzle.
        assert len(seen) == 1


class TestGeometryPreview:
    """POST /library/files/{id}/geometry-preview — the editor's exact preview.

    Runs the same slice as the real request (presets, manual edits), returns the
    3MF, and saves nothing: no slice job, no library file.
    """

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_returns_the_sliced_geometry_without_saving_anything(
        self, async_client: AsyncClient, db_session, slice_test_setup
    ):
        from sqlalchemy import func, select

        from backend.app.services.geometry_preview import geometry_preview_cache

        geometry_preview_cache.clear()
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            return httpx.Response(
                status_code=200,
                content=_make_3mf_with_settings(),
                headers={"x-print-time-seconds": "120", "x-filament-used-g": "1.5"},
            )

        _install_mock_sidecar(handler)
        before = await db_session.scalar(select(func.count()).select_from(LibraryFile))

        response = await async_client.post(
            f"/api/v1/library/files/{slice_test_setup['src_file_id']}/geometry-preview",
            json={
                "printer_preset_id": slice_test_setup["printer_id"],
                "process_preset_id": slice_test_setup["process_id"],
                "filament_preset_id": slice_test_setup["filament_id"],
                "plate": 1,
                "object_rotations": [{"instance_index": 0, "z": 45}],
            },
        )

        assert response.status_code == 200, response.text
        assert response.headers["x-geometry-preview-cache"] == "miss"
        assert response.content[:2] == b"PK"
        assert len(calls) == 1

        after = await db_session.scalar(select(func.count()).select_from(LibraryFile))
        assert after == before

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_a_finished_preview_is_not_reused(self, async_client: AsyncClient, slice_test_setup):
        from backend.app.services.geometry_preview import geometry_preview_cache

        geometry_preview_cache.clear()
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            return httpx.Response(
                status_code=200,
                content=_make_3mf_with_settings(),
                headers={"x-print-time-seconds": "120", "x-filament-used-g": "1.5"},
            )

        _install_mock_sidecar(handler)
        body = {
            "printer_preset_id": slice_test_setup["printer_id"],
            "process_preset_id": slice_test_setup["process_id"],
            "filament_preset_id": slice_test_setup["filament_id"],
            "plate": 1,
        }
        for _ in range(2):
            response = await async_client.post(
                f"/api/v1/library/files/{slice_test_setup['src_file_id']}/geometry-preview",
                json=body,
            )
            assert response.status_code == 200, response.text
            # Presets, sidecar configuration and printer state can change while
            # the source stays the same, so only in-flight work is shared.
            assert response.headers["x-geometry-preview-cache"] == "miss"

        assert len(calls) == 2
