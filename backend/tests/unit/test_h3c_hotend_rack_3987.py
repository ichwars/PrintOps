"""H3C/P3C hotend-rack discovery and Bambu Studio slice wiring (#709)."""

import io
import json
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from backend.app.api.routes.library import _run_slicer_with_fallback
from backend.app.models.printer import Printer
from backend.app.schemas.slicer import PresetRef, SliceRequest
from backend.app.services import hotend_rack as hotend_rack_module
from backend.app.services.hotend_rack import HotendRack, auto_hotend_rack, hotend_rack
from backend.app.services.slicer_api import SlicerApiServerError, SlicerApiService, SliceResult
from backend.app.utils.printer_models import is_hotend_rack_model

pytestmark = pytest.mark.unit


def _hotend(nozzle_id: int, code: str = "HS01", diameter: object = "0.4", addr_id: int | None = None) -> dict:
    return {"id": nozzle_id, "type": code, "diameter": diameter, "addr_id": addr_id}


def _report_rack() -> list[dict]:
    """The PrintOps H3C report: mounted ID 0 at home position 6, TPU285 at 7."""
    rack = [_hotend(16 + position, addr_id=position) for position in range(6)]
    rack.append(_hotend(0, addr_id=6))
    rack.append(_hotend(23, "HT01", "0.4", addr_id=7))
    rack.append(_hotend(24, "HS01", "0.2", addr_id=8))
    return rack


REPORT_TYPES = ("Standard",) * 7 + ("TPU285", "Standard")
REPORT_DIAMETERS = ("0.4",) * 8 + ("0.2",)
RACK = HotendRack(REPORT_TYPES, REPORT_DIAMETERS)
H3C_PROFILE = json.dumps(
    {
        "name": "Bambu Lab H3C 0.4 nozzle",
        "printer_model": ["Bambu Lab H3C"],
        "extruder_max_nozzle_count": ["9"],
    }
)
H3C_STUB = json.dumps({"inherits": "Bambu Lab H3C 0.4 nozzle"})
P3C_PROFILE = json.dumps(
    {
        "name": "Bambu Lab P3C 0.4 nozzle",
        "printer_model": ["Bambu Lab P3C"],
        "extruder_max_nozzle_count": ["7"],
    }
)
FILAMENT_PROFILE = json.dumps({"name": "Bambu TPU", "filament_type": ["TPU"]})


class TestHotendRack:
    def test_the_report_is_returned_in_rack_order(self):
        assert hotend_rack(SimpleNamespace(nozzle_rack=_report_rack()), 9) == RACK

    def test_without_a_profile_size_every_reported_position_is_used(self):
        assert hotend_rack(SimpleNamespace(nozzle_rack=_report_rack())) == RACK

    @pytest.mark.parametrize(
        ("code", "volume_type"),
        [
            ("HS01", "Standard"),
            ("HH01", "High Flow"),
            ("HE01", "High Flow"),
            ("HU01", "TPU High Flow"),
            ("HT01", "TPU285"),
            ("HB01", "E3D High Flow"),
        ],
    )
    def test_the_type_is_the_codes_second_letter(self, code, volume_type):
        rack = [_hotend(16, code), _hotend(17)]
        assert hotend_rack(SimpleNamespace(nozzle_rack=rack), 2).volume_types[0] == volume_type

    def test_a_missing_position_invalidates_the_rack(self):
        rack = [entry for entry in _report_rack() if entry.get("addr_id") != 4]
        assert hotend_rack(SimpleNamespace(nozzle_rack=rack), 9) is None

    @pytest.mark.parametrize(
        "bad",
        [
            {"type": "HX01"},
            {"type": ""},
            {"diameter": ""},
            {"diameter": "0"},
            {"diameter": "-0.4"},
            {"diameter": "abc"},
            {"diameter": "NaN"},
        ],
    )
    def test_an_unreadable_hotend_invalidates_the_rack(self, bad):
        rack = _report_rack()
        rack[3] = {**rack[3], **bad}
        assert hotend_rack(SimpleNamespace(nozzle_rack=rack), 9) is None

    def test_one_hotend_is_no_rack(self):
        assert hotend_rack(SimpleNamespace(nozzle_rack=[_hotend(16)])) is None
        assert hotend_rack(SimpleNamespace(nozzle_rack=[])) is None

    def test_a_broken_report_never_raises(self):
        class BrokenStatus:
            @property
            def nozzle_rack(self):
                raise RuntimeError("telemetry gone")

        assert hotend_rack(BrokenStatus(), 9) is None
        assert hotend_rack(SimpleNamespace(nozzle_rack={"not": "a list"}), 9) is None


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("H3C", True),
        ("N10", True),
        ("P3C", True),
        ("N11", True),
        ("Bambu Lab H3C", True),
        ("Bambu Lab P3C", True),
        ("bambu lab h3c", True),
        ("bambu lab p3c", True),
        ("h3c", True),
        ("n10", True),
        ("H2C", False),
        ("H2D", False),
        ("X1C", False),
        (None, False),
    ],
)
def test_only_single_extruder_toolchangers_are_hotend_rack_models(model, expected):
    assert is_hotend_rack_model(model) is expected


class TestAutoHotendRack:
    @pytest.fixture
    def printers(self, monkeypatch):
        rows: list[Printer] = []
        statuses: dict[int, object] = {}
        monkeypatch.setattr(hotend_rack_module.printer_manager, "get_status", lambda pid: statuses.get(pid))
        db = MagicMock()

        async def execute(query):
            assert "ORDER BY printers.name" in str(query)
            return MagicMock(scalars=lambda: MagicMock(all=lambda: sorted(rows, key=lambda printer: printer.name)))

        db.execute = execute

        def add(pid, name, rack, *, connected=True, model="H3C"):
            rows.append(Printer(id=pid, name=name, model=model, nozzle_count=1, is_active=True))
            statuses[pid] = SimpleNamespace(connected=connected, nozzle_rack=rack)

        return SimpleNamespace(db=db, add=add)

    async def test_the_first_complete_rack_by_name_wins(self, printers):
        printers.add(1, "Workshop", _report_rack())
        printers.add(2, "Attic", _report_rack()[:4])
        printers.add(3, "Basement", [_hotend(16 + position, "HH01") for position in range(9)], connected=False)
        rack = await auto_hotend_rack(
            printers.db,
            target_model="H3C",
            printer_json=H3C_PROFILE,
            allows=lambda _printer_id: True,
        )
        assert rack == RACK

    async def test_only_printers_the_caller_may_use_are_read(self, printers):
        printers.add(1, "Workshop", _report_rack())
        assert (
            await auto_hotend_rack(
                printers.db,
                target_model="H3C",
                printer_json=H3C_PROFILE,
                allows=lambda printer_id: printer_id == 2,
            )
            is None
        )

    async def test_a_stock_stub_takes_the_size_from_the_printer(self, printers):
        printers.add(1, "Workshop", _report_rack(), model="N10")
        rack = await auto_hotend_rack(
            printers.db,
            target_model="N10",
            printer_json=H3C_STUB,
            allows=lambda _printer_id: True,
        )
        assert rack == RACK

    async def test_p3c_and_n11_are_supported(self, printers):
        printers.add(1, "Workshop", _report_rack()[:7], model="N11")
        rack = await auto_hotend_rack(
            printers.db,
            target_model="N11",
            printer_json=P3C_PROFILE,
            allows=lambda _printer_id: True,
        )
        assert rack == HotendRack(("Standard",) * 7, ("0.4",) * 7)

    @pytest.mark.parametrize("model", ["H2C", "H2D", "X1C", None])
    async def test_other_printers_are_left_alone(self, model):
        db = MagicMock(execute=AsyncMock())
        assert (
            await auto_hotend_rack(
                db,
                target_model=model,
                printer_json=H3C_PROFILE,
                allows=lambda _printer_id: True,
            )
            is None
        )
        db.execute.assert_not_awaited()

    async def test_a_failing_lookup_slices_as_before(self):
        db = MagicMock(execute=AsyncMock(side_effect=RuntimeError("db gone")))
        assert (
            await auto_hotend_rack(
                db,
                target_model="H3C",
                printer_json=H3C_PROFILE,
                allows=lambda _printer_id: True,
            )
            is None
        )


class TestSidecarPayload:
    async def _body(self, **kwargs) -> bytes:
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = request.content
            return httpx.Response(
                status_code=200,
                content=b"; gcode",
                headers={"x-print-time-seconds": "0", "x-filament-used-g": "0", "x-filament-used-mm": "0"},
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=10.0)
        service = SlicerApiService("http://sidecar:3000", client=client)
        try:
            await service.slice_with_profiles(
                model_bytes=b"x",
                model_filename="Cube.stl",
                printer_profile_json="{}",
                process_profile_json="{}",
                filament_profile_jsons=["{}"],
                **kwargs,
            )
        finally:
            await client.aclose()
        return captured["body"]

    async def test_the_rack_is_sent_as_the_sidecar_fields(self):
        body = await self._body(hotend_rack=RACK)
        assert b'name="extruderNozzleCount"\r\n\r\n9\r\n' in body
        assert (
            b'name="extruderNozzleVolumeType"\r\n\r\n'
            b"Standard,Standard,Standard,Standard,Standard,Standard,Standard,TPU285,Standard\r\n"
        ) in body
        assert b'name="extruderNozzleDiameter"\r\n\r\n0.4,0.4,0.4,0.4,0.4,0.4,0.4,0.4,0.2\r\n' in body

    async def test_no_rack_sends_no_field(self):
        assert b"extruderNozzle" not in await self._body()


def _source_3mf() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Metadata/project_settings.config", "<config/>")
        archive.writestr("Metadata/model_settings.config", "<config/>")
    return buffer.getvalue()


def _source_3mf_for_model(model: str = "Bambu Lab H3C") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "Metadata/project_settings.config",
            json.dumps({"printer_model": model}),
        )
        archive.writestr("Metadata/model_settings.config", "{}")
    return buffer.getvalue()


async def _run_route(
    *,
    rack=RACK,
    slicer="bambu_studio",
    embedded=False,
    printer_scope=frozenset({7, 8}),
    target_printer_id=None,
    profiles_error=False,
    source_3mf=False,
):
    from backend.app.services import slicer_api as slicer_api_module

    service = MagicMock()
    service.close = AsyncMock()
    result = SliceResult(content=b"; gcode", print_time_seconds=1, filament_used_g=1.0, filament_used_mm=1.0)
    service.slice_with_profiles = AsyncMock(
        return_value=result,
        side_effect=SlicerApiServerError("boom") if profiles_error else None,
    )
    service.slice_without_profiles = AsyncMock(return_value=result)
    auto_rack = AsyncMock(return_value=rack)
    plan_map = AsyncMock(return_value=None)

    async def setting(_db, key):
        return {"preferred_slicer": slicer}.get(key)

    async def resolve(_db, _user, _ref, slot):
        return {"printer": H3C_PROFILE, "process": "{}", "filament": FILAMENT_PROFILE}[slot]

    if embedded:
        request = SliceRequest(use_embedded_settings=True)
        model_bytes = _source_3mf()
        model_filename = "cube.3mf"
    elif source_3mf:
        request = SliceRequest(
            printer_preset=PresetRef(source="local", id="printer"),
            process_preset=PresetRef(source="local", id="process"),
            filament_presets=[PresetRef(source="local", id="tpu")],
        )
        model_bytes = _source_3mf_for_model()
        model_filename = "cube.3mf"
    else:
        request = SliceRequest(
            printer_preset=PresetRef(source="local", id="printer"),
            process_preset=PresetRef(source="local", id="process"),
            filament_presets=[PresetRef(source="local", id="tpu")],
        )
        model_bytes = b"solid cube\nendsolid cube\n"
        model_filename = "cube.stl"

    with (
        patch("backend.app.api.routes.settings.get_setting", new=AsyncMock(side_effect=setting)),
        patch(
            "backend.app.api.routes.slicer_presets.require_slicer_api_url",
            new=AsyncMock(return_value="http://sidecar"),
        ),
        patch("backend.app.services.preset_resolver.resolve_preset_ref", new=AsyncMock(side_effect=resolve)),
        patch("backend.app.services.filament_map.plan_filament_map", new=plan_map),
        patch.object(hotend_rack_module, "auto_hotend_rack", new=auto_rack),
        patch("backend.app.api.routes.library._raise_for_unsafe_slicer_output"),
        patch.object(slicer_api_module, "SlicerApiService", return_value=service),
    ):
        _, used_embedded = await _run_slicer_with_fallback(
            SimpleNamespace(get=AsyncMock(return_value=None)),
            model_bytes=model_bytes,
            model_filename=model_filename,
            request=request,
            printer_scope=printer_scope,
            target_printer_id=target_printer_id,
        )
    return service, auto_rack, plan_map, used_embedded


class TestSliceRouteWiring:
    async def test_the_printers_rack_is_sent(self):
        service, auto_rack, _, used_embedded = await _run_route()
        assert used_embedded is False
        assert service.slice_with_profiles.await_args.kwargs["hotend_rack"] == RACK
        assert auto_rack.await_args.kwargs["target_model"] == "H3C"
        assert auto_rack.await_args.kwargs["printer_json"] == H3C_PROFILE

    async def test_no_rack_keeps_the_existing_payload(self):
        service, _, _, _ = await _run_route(rack=None)
        assert service.slice_with_profiles.await_args.kwargs["hotend_rack"] is None

    async def test_the_existing_target_printer_scope_is_reused(self):
        _, auto_rack, _, _ = await _run_route(target_printer_id=8)
        allows = auto_rack.await_args.kwargs["allows"]
        assert allows(7) is False
        assert allows(8) is True
        assert allows(9) is False

    async def test_orcaslicer_gets_no_rack(self):
        service, auto_rack, _, _ = await _run_route(slicer="orcaslicer")
        assert service.slice_with_profiles.await_args.kwargs["hotend_rack"] is None
        auto_rack.assert_not_awaited()

    async def test_embedded_mode_gets_no_rack_lookup(self):
        service, auto_rack, plan_map, used_embedded = await _run_route(embedded=True)
        assert used_embedded is True
        service.slice_without_profiles.assert_awaited_once()
        service.slice_with_profiles.assert_not_awaited()
        auto_rack.assert_not_awaited()
        plan_map.assert_not_awaited()

    async def test_an_empty_telemetry_scope_gets_no_rack_lookup(self):
        service, auto_rack, plan_map, _ = await _run_route(printer_scope=frozenset())
        assert service.slice_with_profiles.await_args.kwargs["hotend_rack"] is None
        auto_rack.assert_not_awaited()
        plan_map.assert_not_awaited()

    async def test_a_rack_failure_does_not_fall_back_to_embedded_settings(self):
        with pytest.raises(Exception) as excinfo:
            await _run_route(profiles_error=True, source_3mf=True)
        assert getattr(excinfo.value, "status_code", None) == 502

    async def test_without_a_rack_the_embedded_fallback_still_runs(self):
        service, _, _, used_embedded = await _run_route(rack=None, profiles_error=True, source_3mf=True)
        assert used_embedded is True
        service.slice_without_profiles.assert_awaited_once()
