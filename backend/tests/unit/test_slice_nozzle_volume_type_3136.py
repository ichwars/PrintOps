"""The nozzle flow a slice is cut for (#438).

Sliced with profiles, the slicer CLI cuts every extruder for a Standard nozzle
unless ``--nozzle-volume-type`` says otherwise, so a P2S with a High Flow
nozzle warned at the start of every print that "the current nozzle setting
does not match the slicing file". PrintOps now sends the flow: the caller's,
or the one the printers report. E3D High Flow (``HB``) is a flow of its own.
"""

import io
import json
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from backend.app.api.routes._slicer_slice_helpers import profile_extruder_count
from backend.app.api.routes.library import _run_slicer_with_fallback
from backend.app.models.printer import Printer
from backend.app.schemas.slicer import PresetRef, SliceRequest
from backend.app.services import nozzle_volume_type as nvt, queue_nozzle_flow as qnf
from backend.app.services.nozzle_volume_type import (
    E3D_HIGH_FLOW,
    HIGH_FLOW,
    STANDARD,
    FittedNozzle,
    auto_nozzle_volume_type,
    expected_nozzle_volume_type,
    fitted_nozzles,
    flow_of,
    plan_nozzle_volume_type,
)
from backend.app.services.queue_model_candidates import _sliced_flow, known_nozzle_mismatch
from backend.app.services.slice_output_check import imported_high_flow_profile, slicer_output_error
from backend.app.services.slicer_api import SlicerApiService, SliceResult, SlicerInputError
from backend.app.utils.printer_models import canonical_printer_model

pytestmark = pytest.mark.unit

P2S_08 = json.dumps({"name": "Bambu Lab P2S 0.8 nozzle", "printer_model": "Bambu Lab P2S", "nozzle_diameter": ["0.8"]})
H3C_04 = json.dumps({"name": "Bambu Lab H3C 0.4 nozzle", "printer_model": "Bambu Lab H3C", "nozzle_diameter": ["0.4"]})
H2D_04 = json.dumps(
    {
        "name": "Bambu Lab H2D 0.4 nozzle",
        "printer_model": "Bambu Lab H2D",
        "nozzle_diameter": ["0.4", "0.4"],
        "physical_extruder_map": ["1", "0"],
    }
)


def _status(*nozzles: tuple[str, str], connected: bool = True):
    return SimpleNamespace(
        connected=connected,
        nozzles=[SimpleNamespace(nozzle_type=t, nozzle_diameter=d) for t, d in nozzles],
    )


def _3mf(settings: dict) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Metadata/project_settings.config", json.dumps(settings))
    return buffer.getvalue()


class TestFlowOf:
    @pytest.mark.parametrize(
        ("reported", "flow"),
        [
            ("HH01", HIGH_FLOW),
            ("hh00", HIGH_FLOW),
            ("HS01", STANDARD),
            ("HB01", E3D_HIGH_FLOW),
            ("hb05", E3D_HIGH_FLOW),
            # X1 / P1 report the material, which says nothing about flow.
            ("hardened_steel", None),
            ("stainless_steel", None),
            ("", None),
            (None, None),
        ],
    )
    def test_reads_the_flow_code(self, reported, flow):
        assert flow_of(reported) == flow


class TestFittedNozzles:
    def test_a_single_nozzle_printer_has_one(self):
        # The status always carries two entries, ordered [left, right].
        status = _status(("HH01", "0.8"), ("", ""))
        assert fitted_nozzles(status, 1) == [FittedNozzle(0, "0.8", HIGH_FLOW)]

    def test_a_dual_nozzle_printer_keeps_the_mqtt_id(self):
        # State index 0 is the left nozzle, MQTT id 1; index 1 is id 0.
        status = _status(("HS01", "0.4"), ("HH01", "0.6"))
        assert fitted_nozzles(status, 2) == [
            FittedNozzle(1, "0.4", STANDARD),
            FittedNozzle(0, "0.6", HIGH_FLOW),
        ]


class TestPlanNozzleVolumeType:
    def test_the_p2s_of_the_report(self):
        # Support package: P2S, nozzle type HH01, 0.8 mm.
        assert plan_nozzle_volume_type(P2S_08, [FittedNozzle(0, "0.8", HIGH_FLOW)]) == [HIGH_FLOW]

    def test_a_nozzle_of_another_size_says_nothing(self):
        assert plan_nozzle_volume_type(P2S_08, [FittedNozzle(0, "0.4", HIGH_FLOW)]) is None

    def test_a_nozzle_that_does_not_state_its_flow_says_nothing(self):
        assert plan_nozzle_volume_type(P2S_08, [FittedNozzle(0, "0.8", None)]) is None

    def test_dual_nozzle_flows_follow_the_slicer_extruder_order(self):
        # Slicer extruder 1 is MQTT id 1 (left), extruder 2 is MQTT id 0.
        nozzles = [FittedNozzle(0, "0.4", STANDARD), FittedNozzle(1, "0.4", HIGH_FLOW)]
        assert plan_nozzle_volume_type(H2D_04, nozzles, "H2D") == [HIGH_FLOW, STANDARD]

    def test_a_profile_without_its_extruder_map_uses_the_bambu_default(self):
        profile = json.loads(H2D_04)
        del profile["physical_extruder_map"]
        nozzles = [FittedNozzle(0, "0.4", STANDARD), FittedNozzle(1, "0.4", HIGH_FLOW)]
        assert plan_nozzle_volume_type(json.dumps(profile), nozzles, "H2D") == [HIGH_FLOW, STANDARD]

    def test_a_stock_stub_takes_its_extruder_count_from_the_model(self):
        stub = json.dumps({"name": "Bambu Lab H2D 0.4 nozzle", "inherits": "Bambu Lab H2D 0.4 nozzle"})
        nozzles = [FittedNozzle(0, "0.4", STANDARD), FittedNozzle(1, "0.4", HIGH_FLOW)]
        assert plan_nozzle_volume_type(stub, nozzles, "H2D") == [HIGH_FLOW, STANDARD]

    def test_both_nozzles_have_to_be_known(self):
        assert plan_nozzle_volume_type(H2D_04, [FittedNozzle(0, "0.4", HIGH_FLOW)], "H2D") is None

    @pytest.mark.parametrize("profile", ["not json", "[]", json.dumps({"name": "x"})])
    def test_an_unreadable_profile_says_nothing(self, profile):
        assert plan_nozzle_volume_type(profile, [FittedNozzle(0, "0.4", HIGH_FLOW)]) is None


class TestAutoNozzleVolumeType:
    @pytest.fixture
    def printers(self, monkeypatch):
        """Printers in the database and their live status, by id."""
        rows: list[Printer] = []
        statuses: dict[int, object] = {}
        monkeypatch.setattr(nvt.printer_manager, "get_status", lambda pid: statuses.get(pid))
        db = MagicMock()

        async def execute(query):
            # The real query sorts by name; hand the rows back that way.
            compiled = str(query)
            assert "ORDER BY printers.name" in compiled
            return MagicMock(scalars=lambda: MagicMock(all=lambda: sorted(rows, key=lambda p: p.name)))

        db.execute = execute

        def add(pid, name, status, model="P2S", nozzle_count=1):
            rows.append(Printer(id=pid, name=name, model=model, nozzle_count=nozzle_count, is_active=True))
            statuses[pid] = status

        return SimpleNamespace(db=db, add=add)

    async def _auto(self, printers, *, model="P2S", profile=P2S_08, allows=lambda _pid: True):
        return await auto_nozzle_volume_type(printers.db, target_model=model, printer_json=profile, allows=allows)

    async def test_the_first_printer_by_name_decides(self, printers):
        printers.add(1, "Workshop", _status(("HS01", "0.8")))
        printers.add(2, "Attic", _status(("HH01", "0.8")))
        assert await self._auto(printers) == [HIGH_FLOW]

    async def test_a_printer_that_cannot_say_is_skipped(self, printers):
        printers.add(1, "Attic", _status(("HH01", "0.4")))  # another size
        printers.add(2, "Basement", _status(("HH01", "0.8"), connected=False))
        printers.add(3, "Cellar", _status(("hardened_steel", "0.8")))
        printers.add(4, "Workshop", _status(("HS01", "0.8")))
        assert await self._auto(printers) == [STANDARD]

    async def test_only_printers_the_caller_may_use(self, printers):
        printers.add(1, "Attic", _status(("HH01", "0.8")))
        printers.add(2, "Workshop", _status(("HS01", "0.8")))
        assert await self._auto(printers, allows=lambda pid: pid == 2) == [STANDARD]

    async def test_nothing_to_go_on_slices_as_before(self, printers):
        printers.add(1, "Cellar", _status(("hardened_steel", "0.8")))
        assert await self._auto(printers) is None

    @pytest.mark.parametrize(
        "model",
        # Internal codes included: an N10 is the H3C, an N11 the P3C (#438).
        ["A1", "A1 Mini", "A1M", "H2C", "O1C", "H3C", "Bambu Lab H3C", "N10", "P3C", "N11", None],
    )
    async def test_models_without_a_flow_choice_or_with_a_rack_are_left_alone(self, printers, model):
        printers.add(1, "Attic", _status(("HH01", "0.8"), ("HH01", "0.8")), model=model or "P2S", nozzle_count=2)
        assert await self._auto(printers, model=model) is None

    async def test_a_printer_stored_by_its_code_is_matched(self, printers):
        # The database may carry the code the printer reports ("N7" is the P2S).
        printers.add(1, "Attic", _status(("HH01", "0.8")), model="N7")
        assert await self._auto(printers, model="Bambu Lab P2S") == [HIGH_FLOW]

    def test_every_spelling_of_a_model_is_queried(self):
        assert nvt._model_names("H3C", "N10") == ["h3c", "n10"]

    async def test_a_failing_lookup_slices_as_before(self):
        db = MagicMock(execute=AsyncMock(side_effect=RuntimeError("db gone")))
        assert (
            await auto_nozzle_volume_type(db, target_model="P2S", printer_json=P2S_08, allows=lambda _p: True) is None
        )


class TestExpectedFlow:
    def test_the_callers_flow_wins(self):
        assert expected_nozzle_volume_type([STANDARD], '{"nozzle_volume_type": ["High Flow"]}') == [STANDARD]

    def test_an_imported_high_flow_profile_keeps_its_flow(self):
        assert expected_nozzle_volume_type(None, '{"nozzle_volume_type": ["High Flow"]}') == [HIGH_FLOW]

    @pytest.mark.parametrize("profile", [None, "not json", "{}", '{"nozzle_volume_type": []}'])
    def test_nothing_declared_means_no_check(self, profile):
        assert expected_nozzle_volume_type(None, profile) is None


class TestSliceRequestNozzleVolumeType:
    def _request(self, **kwargs) -> SliceRequest:
        return SliceRequest(
            printer_preset=PresetRef(source="local", id="p"),
            process_preset=PresetRef(source="local", id="q"),
            filament_presets=[PresetRef(source="local", id="f")],
            **kwargs,
        )

    def test_takes_one_flow_per_extruder(self):
        assert self._request(nozzle_volume_type=[HIGH_FLOW, E3D_HIGH_FLOW]).nozzle_volume_type == [
            HIGH_FLOW,
            E3D_HIGH_FLOW,
        ]

    @pytest.mark.parametrize("bad", [[], ["HH01"], [HIGH_FLOW] * 3, ["high flow"]])
    def test_refuses_anything_else(self, bad):
        with pytest.raises(ValidationError):
            self._request(nozzle_volume_type=bad)


class TestSidecarPayload:
    async def _post(self, **kwargs) -> httpx.Response:
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = request.content
            return httpx.Response(
                status_code=200,
                content=b"GCODE",
                headers={"x-print-time-seconds": "0", "x-filament-used-g": "0", "x-filament-used-mm": "0"},
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=10.0)
        service = SlicerApiService("http://sidecar:3000", client=client)
        response = await service.slice_with_profiles(
            model_bytes=b"x",
            model_filename="Cube.stl",
            printer_profile_json="{}",
            process_profile_json="{}",
            filament_profile_jsons=["{}"],
            **kwargs,
        )
        assert response.content == b"GCODE"
        return captured["body"]

    async def test_flows_are_sent_as_nozzle_volume_type(self):
        body = await self._post(nozzle_volume_type=[HIGH_FLOW, STANDARD])
        assert b'name="nozzleVolumeType"\r\n\r\nHigh Flow,Standard\r\n' in body

    async def test_no_flow_sends_no_field(self):
        for kwargs in ({}, {"nozzle_volume_type": None}, {"nozzle_volume_type": []}):
            assert b'name="nozzleVolumeType"' not in await self._post(**kwargs)

    async def test_an_old_sidecar_refusing_e3d_is_named(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, text='Invalid nozzleVolumeType "E3D High Flow"')

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=10.0)
        service = SlicerApiService("http://sidecar:3000", client=client)
        with pytest.raises(SlicerInputError, match="E3D High Flow"):
            await service.slice_with_profiles(
                model_bytes=b"x",
                model_filename="Cube.stl",
                printer_profile_json="{}",
                process_profile_json="{}",
                filament_profile_jsons=["{}"],
                nozzle_volume_type=[E3D_HIGH_FLOW],
            )


class TestOutputCheck:
    def _error(self, settings: dict, expected) -> str | None:
        return slicer_output_error(
            _3mf(settings),
            export_3mf=True,
            printer_preset_name=None,
            filament_preset_names=[],
            expected_nozzle_volume_type=expected,
        )

    def test_a_high_flow_result_passes(self):
        assert self._error({"nozzle_volume_type": [HIGH_FLOW]}, [HIGH_FLOW]) is None

    def test_a_standard_result_for_a_standard_selection_passes_without_the_key(self):
        assert self._error({}, [STANDARD]) is None

    def test_another_flow_is_refused(self):
        message = self._error({"nozzle_volume_type": [STANDARD]}, [HIGH_FLOW])
        assert "High Flow" in message
        assert "Standard" in message

    def test_an_e3d_result_is_checked_too(self):
        message = self._error({"nozzle_volume_type": [HIGH_FLOW]}, [E3D_HIGH_FLOW])
        assert "E3D High Flow" in message

    def test_the_imported_high_flow_check_keeps_working(self):
        message = slicer_output_error(
            _3mf({}),
            export_3mf=True,
            printer_preset_name=None,
            filament_preset_names=[],
            require_high_flow=True,
        )
        assert "High Flow" in message


class TestDispatchFlow:
    def _archive(self, flows):
        return SimpleNamespace(extra_data={"nozzle_volume_type": flows})

    @pytest.mark.parametrize(
        ("flows", "expected"),
        [
            ([HIGH_FLOW], HIGH_FLOW),
            ("E3D High Flow", E3D_HIGH_FLOW),
            ([HIGH_FLOW, STANDARD], None),
            ([], None),
            (["Hybrid"], None),
            (None, None),
        ],
    )
    def test_reads_the_files_single_extruder_flow(self, flows, expected):
        assert _sliced_flow(self._archive(flows), None) == expected

    def test_a_library_file_states_it_in_its_metadata(self):
        library_file = SimpleNamespace(file_metadata={"nozzle_volume_type": [HIGH_FLOW]})
        assert _sliced_flow(None, library_file) == HIGH_FLOW

    def test_a_standard_nozzle_on_a_standard_file_fits(self):
        assert known_nozzle_mismatch(0.4, _status(("HS01", "0.4")), "P2S", STANDARD) is False

    def test_a_high_flow_file_on_a_standard_nozzle_is_excluded(self):
        assert known_nozzle_mismatch(0.4, _status(("HS01", "0.4")), "P2S", HIGH_FLOW) is True
        assert known_nozzle_mismatch(None, _status(("HS01", "0.4")), "P2S", HIGH_FLOW) is True

    def test_an_e3d_flow_is_its_own(self):
        assert known_nozzle_mismatch(0.4, _status(("HB01", "0.4")), "P2S", E3D_HIGH_FLOW) is False
        assert known_nozzle_mismatch(0.4, _status(("HH01", "0.4")), "P2S", E3D_HIGH_FLOW) is True

    def test_unknown_telemetry_never_excludes_a_printer(self):
        assert known_nozzle_mismatch(0.4, _status(("hardened_steel", "0.4")), "P2S", HIGH_FLOW) is False
        assert known_nozzle_mismatch(0.4, _status(("", "")), "P2S", HIGH_FLOW) is False
        assert known_nozzle_mismatch(0.4, None, "P2S", HIGH_FLOW) is False

    def test_a_tool_changer_is_recognised_by_its_code(self):
        # N10 is the H3C: one extruder, nine hotends in a rack.
        assert known_nozzle_mismatch(0.4, _status(("HH01", "0.4")), "N10", HIGH_FLOW) is False
        assert known_nozzle_mismatch(0.4, _status(("HH01", "0.4")), "Bambu Lab H3C", HIGH_FLOW) is False

    def test_a_dual_nozzle_printer_is_recognised_by_its_code(self):
        assert known_nozzle_mismatch(0.4, _status(("HS01", "0.4"), ("HH01", "0.4")), "N6", HIGH_FLOW) is False

    def test_multi_nozzle_and_rack_printers_are_left_to_the_size_check(self):
        dual = _status(("HS01", "0.4"), ("HH01", "0.4"))
        assert known_nozzle_mismatch(0.4, dual, "H2D", HIGH_FLOW) is False
        assert known_nozzle_mismatch(0.4, dual, "H2C", HIGH_FLOW) is False


class TestRouteWiring:
    """``_run_slicer_with_fallback`` sends the flow, the caller's or the printers'."""

    def _request(self, **kwargs) -> SliceRequest:
        return SliceRequest(
            printer_preset=PresetRef(source="local", id="printer"),
            process_preset=PresetRef(source="local", id="process"),
            filament_presets=[PresetRef(source="local", id="white")],
            **kwargs,
        )

    async def _run(self, request, *, auto=None, printer_json=P2S_08, target_printer_id=None, scope=frozenset({7})):
        from backend.app.services import slicer_api as slicer_api_module

        service = MagicMock()
        service.close = AsyncMock()
        service.slice_with_profiles = AsyncMock(
            return_value=SliceResult(
                content=b"; gcode", print_time_seconds=1, filament_used_g=1.0, filament_used_mm=1.0
            )
        )
        service.slice_without_profiles = AsyncMock()
        auto = auto if auto is not None else AsyncMock(return_value=[HIGH_FLOW])

        async def setting(_db, key):
            return {"preferred_slicer": "bambu_studio"}.get(key)

        async def resolve(_db, _user, ref, slot):
            if slot == "printer":
                return printer_json
            if slot == "process":
                return json.dumps({"name": "process"})
            return json.dumps({"name": "Bambu PLA Basic", "filament_type": ["PLA"], "filament_colour": ["#FFFFFF"]})

        failure: Exception | None = None
        with (
            patch("backend.app.api.routes.settings.get_setting", new=AsyncMock(side_effect=setting)),
            patch(
                "backend.app.api.routes.slicer_presets.require_slicer_api_url",
                new=AsyncMock(return_value="http://sidecar"),
            ),
            patch("backend.app.services.preset_resolver.resolve_preset_ref", new=AsyncMock(side_effect=resolve)),
            patch("backend.app.services.nozzle_volume_type.auto_nozzle_volume_type", new=auto),
            patch("backend.app.api.routes._slicer_slice_helpers.guard_slicer_output"),
            patch.object(slicer_api_module, "SlicerApiService", return_value=service),
        ):
            try:
                await _run_slicer_with_fallback(
                    SimpleNamespace(get=AsyncMock(return_value=None)),
                    model_bytes=b"solid cube\nendsolid cube\n",
                    model_filename="cube.stl",
                    request=request,
                    printer_scope=scope,
                    target_printer_id=target_printer_id,
                )
            except Exception as exc:  # noqa: BLE001 - the tests assert it
                failure = exc
        return service, auto, failure

    async def test_the_printers_flow_is_sent(self):
        service, auto, failure = await self._run(self._request(), target_printer_id=7)
        assert failure is None
        assert service.slice_with_profiles.await_args.kwargs["nozzle_volume_type"] == [HIGH_FLOW]
        kwargs = auto.await_args.kwargs
        assert kwargs["target_model"] == "P2S"
        assert kwargs["printer_json"] == P2S_08
        # Read from the target printer only.
        assert kwargs["allows"](7) is True
        assert kwargs["allows"](8) is False

    async def test_the_callers_flow_is_used_as_given(self):
        service, auto, failure = await self._run(self._request(nozzle_volume_type=[STANDARD]))
        assert failure is None
        assert service.slice_with_profiles.await_args.kwargs["nozzle_volume_type"] == [STANDARD]
        auto.assert_not_awaited()

    async def test_a_flow_list_that_does_not_fit_the_profile_is_refused(self):
        service, _, failure = await self._run(self._request(nozzle_volume_type=[HIGH_FLOW]), printer_json=H2D_04)
        assert isinstance(failure, HTTPException)
        assert failure.status_code == 400
        assert "2 extruder" in failure.detail
        service.slice_with_profiles.assert_not_awaited()

    async def test_a_flow_list_for_a_single_extruder_profile_is_refused(self):
        _, _, failure = await self._run(self._request(nozzle_volume_type=[HIGH_FLOW, STANDARD]))
        assert isinstance(failure, HTTPException)
        assert "1 extruder" in failure.detail

    async def test_nothing_known_slices_as_before(self):
        service, _, failure = await self._run(self._request(), auto=AsyncMock(return_value=None))
        assert failure is None
        assert service.slice_with_profiles.await_args.kwargs["nozzle_volume_type"] is None

    async def test_a_caller_without_printer_scope_reads_nothing(self):
        service, auto, failure = await self._run(self._request(), scope=frozenset())
        assert failure is None
        auto.assert_not_awaited()
        assert service.slice_with_profiles.await_args.kwargs["nozzle_volume_type"] is None

    async def test_a_hotend_rack_printer_gets_no_flow_of_its_own(self):
        # The sidecar's rack states each hotend's flow and wins over one list
        # (#709/#826), so a per-extruder flow is never sent for these models.
        service, auto, failure = await self._run(self._request(nozzle_volume_type=[HIGH_FLOW]), printer_json=H3C_04)
        assert failure is None
        assert service.slice_with_profiles.await_args.kwargs["nozzle_volume_type"] is None
        auto.assert_not_awaited()

    async def test_a_tool_changer_reported_by_its_code_gets_no_flow(self):
        profile = json.dumps({"printer_model": "N10", "nozzle_diameter": ["0.4"]})
        service, _, failure = await self._run(self._request(nozzle_volume_type=[HIGH_FLOW]), printer_json=profile)
        assert failure is None
        assert service.slice_with_profiles.await_args.kwargs["nozzle_volume_type"] is None

    def test_the_profile_extruder_count(self):
        assert profile_extruder_count(P2S_08) == 1
        assert profile_extruder_count(H2D_04) == 2
        assert profile_extruder_count("not json") is None


class TestCanonicalModels:
    @pytest.mark.parametrize(
        ("spelling", "short"),
        [
            ("N10", "H3C"),
            ("n10", "H3C"),
            ("Bambu Lab H3C", "H3C"),
            ("N11", "P3C"),
            ("N7", "P2S"),
            ("Bambu Lab P2S", "P2S"),
            ("O1C", "H2C"),
            (None, None),
        ],
    )
    def test_internal_codes_resolve_to_the_short_name(self, spelling, short):
        assert canonical_printer_model(spelling) == short

    @pytest.mark.parametrize("model", ["H2C", "O1C", "H3C", "N10", "Bambu Lab H3C"])
    def test_a_hotend_rack_decides_its_own_flow(self, model):
        assert nvt.derives_flow_from_rack(model) is True

    @pytest.mark.parametrize("model", ["P2S", "N7", "H2D", "A1", None])
    def test_a_printer_with_fixed_nozzles_does_not(self, model):
        assert nvt.derives_flow_from_rack(model) is False


class TestImportedProfileFlow:
    """A local machine profile that declares its flow is checked (#438)."""

    def _local(self, declared):
        return imported_high_flow_profile(
            PresetRef(source="local", id="H2S 0.4 High Flow"), json.dumps({"nozzle_volume_type": declared})
        )

    @pytest.mark.parametrize("declared", [[HIGH_FLOW], [E3D_HIGH_FLOW]])
    def test_a_single_non_standard_flow_is_checked(self, declared):
        assert self._local(declared) is True

    @pytest.mark.parametrize("declared", [[STANDARD], [HIGH_FLOW, STANDARD], [], None, "High Flow"])
    def test_anything_else_is_not(self, declared):
        assert self._local(declared) is False

    def test_only_a_local_profile_can_be_imported(self):
        assert (
            imported_high_flow_profile(
                PresetRef(source="standard", id="H2S"), json.dumps({"nozzle_volume_type": [HIGH_FLOW]})
            )
            is False
        )


class TestPinnedDispatch:
    """A job pinned to a printer waits for the nozzle it was sliced for (#438)."""

    def _item(self, flow=HIGH_FLOW):
        return SimpleNamespace(printer_id=7, waiting_reason=None, id=11, _flow=flow)

    def _manager(self, status):
        return SimpleNamespace(get_status=lambda _pid: status)

    def _db(self, model="P2S"):
        db = MagicMock()
        db.scalar = AsyncMock(return_value=model)
        db.commit = AsyncMock()
        return db

    def _flow(self, flow: str | None = HIGH_FLOW):
        return patch.object(qnf, "_filed_flow", AsyncMock(return_value=flow))

    async def test_a_mismatch_holds_the_job_named_for_its_nozzle(self):
        item = self._item()
        status = _status(("HS01", "0.4"))
        with self._flow(), patch.object(qnf, "edited_since_loaded", AsyncMock(return_value=False)):
            assert await qnf.pinned_nozzle_flow_hold(self._db(), item, self._manager(status)) is True
        assert "High Flow" in item.waiting_reason

    async def test_a_matching_nozzle_goes_ahead(self):
        item = self._item()
        status = _status(("HH01", "0.4"))
        with self._flow():
            assert await qnf.pinned_nozzle_flow_hold(self._db(), item, self._manager(status)) is False
        assert item.waiting_reason is None

    async def test_a_file_without_a_flow_goes_ahead(self):
        item = self._item()
        status = _status(("HS01", "0.4"))
        with self._flow(None):
            assert await qnf.pinned_nozzle_flow_hold(self._db(), item, self._manager(status)) is False

    async def test_unknown_telemetry_goes_ahead(self):
        item = self._item()
        with self._flow():
            assert await qnf.pinned_nozzle_flow_hold(self._db(), item, self._manager(None)) is False

    async def test_an_edited_job_keeps_the_reason_it_has(self):
        item = self._item()
        item.waiting_reason = "Something the user just changed"
        status = _status(("HS01", "0.4"))
        with self._flow(), patch.object(qnf, "edited_since_loaded", AsyncMock(return_value=True)):
            assert await qnf.pinned_nozzle_flow_hold(self._db(), item, self._manager(status)) is True
        assert item.waiting_reason == "Something the user just changed"
