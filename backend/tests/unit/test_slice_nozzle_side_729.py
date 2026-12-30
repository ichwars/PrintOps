"""The nozzle-size map sent to the slicer when only one side fits (#729).

An X2D with 0.6 mm on the left and 0.4 mm on the right, sliced with "Bambu Lab
X2D 0.6 nozzle": without a map OrcaSlicer spread the filaments over both
nozzles, so a filament landed on the 0.4 mm side although the slice was for
0.6. When the sizes decide the side the map is now sent, even though nothing
moves off the slicer's default (extruder 1). The map must reach the sidecar,
survive an arrange retry, and a printer whose both sides fit must not veto it
when no target printer is chosen.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from backend.app.services.nozzle_fit import (
    FittedNozzle,
    fit_filament_map,
    fit_for_printers,
    fitted_nozzles,
    fitted_nozzles_for,
    profile_extruders,
    side_fits,
)
from backend.app.services.slicer_api import (
    SlicerApiServerError,
    SlicerApiService,
    SliceResult,
    slice_preserving_layout,
)

pytestmark = pytest.mark.unit

H2D_04 = json.dumps(
    {
        "name": "Bambu Lab H2D 0.4 nozzle",
        "printer_model": "Bambu Lab H2D",
        "nozzle_diameter": ["0.4", "0.4"],
        "physical_extruder_map": ["1", "0"],
    }
)
# A stock preset reaches the slice route as an inherits stub.
H2D_04_STUB = json.dumps({"name": "Bambu Lab H2D 0.4 nozzle", "inherits": "Bambu Lab H2D 0.4 nozzle", "from": "system"})
# #4054: an X2D with 0.6 mm on the left and 0.4 mm on the right, sliced for 0.6.
X2D_06 = json.dumps(
    {
        "name": "Bambu Lab X2D 0.6 nozzle",
        "printer_model": "Bambu Lab X2D",
        "nozzle_diameter": ["0.6", "0.6"],
        "physical_extruder_map": ["1", "0"],
    }
)
# MQTT id 1 is the left nozzle, slicer extruder 1; id 0 is the right, extruder 2.
LEFT_02_RIGHT_04 = [FittedNozzle(0, "0.4"), FittedNozzle(1, "0.2")]
LEFT_06_RIGHT_04 = [FittedNozzle(0, "0.4"), FittedNozzle(1, "0.6")]
BOTH_06 = [FittedNozzle(0, "0.6"), FittedNozzle(1, "0.6")]


class TestProfileExtruders:
    def test_a_full_profile_states_its_sizes(self):
        assert profile_extruders(H2D_04) == [("0.4", 1), ("0.4", 0)]

    def test_a_stock_stub_takes_the_size_from_its_name(self):
        assert profile_extruders(H2D_04_STUB, "H2D") == [("0.4", 1), ("0.4", 0)]

    def test_a_single_nozzle_stub(self):
        stub = json.dumps({"name": "Bambu Lab P2S 0.8 nozzle", "inherits": "Bambu Lab P2S 0.8 nozzle"})
        assert profile_extruders(stub, "P2S") == [("0.8", 0)]

    @pytest.mark.parametrize("profile", ["not json", "[]", json.dumps({"name": "My printer"})])
    def test_nothing_to_go_on(self, profile):
        assert profile_extruders(profile, "H2D") is None


class TestLiveNozzles:
    def test_the_state_order_is_left_right_and_the_ids_are_mqtt(self):
        # PrintOps' state.nozzles is [left, right]; the profile's
        # physical_extruder_map ["1", "0"] calls the left extruder 1.
        status = SimpleNamespace(
            nozzles=[
                SimpleNamespace(nozzle_diameter="0.6", nozzle_type="HS01"),
                SimpleNamespace(nozzle_diameter="0.4", nozzle_type="HS01"),
            ]
        )
        assert fitted_nozzles(status) == [FittedNozzle(1, "0.6"), FittedNozzle(0, "0.4")]
        assert side_fits(X2D_06, fitted_nozzles(status), "X2D") == {1: True, 2: False}


class TestFitFilamentMap:
    def test_a_filament_moves_to_the_side_of_its_size(self):
        assert fit_filament_map(H2D_04, None, 1, LEFT_02_RIGHT_04) == [2]

    def test_a_stock_stub_is_fitted_too(self):
        assert fit_filament_map(H2D_04_STUB, None, 1, LEFT_02_RIGHT_04, model="H2D") == [2]

    def test_both_sides_fit_leaves_the_map_alone(self):
        planned = [1, 2]
        assert fit_filament_map(H2D_04, planned, 2, [FittedNozzle(0, "0.4"), FittedNozzle(1, "0.4")]) is planned
        assert fit_filament_map(H2D_04, None, 2, [FittedNozzle(0, "0.4"), FittedNozzle(1, "0.4")]) is None

    def test_the_left_fitting_is_sent_although_nothing_moves(self):
        # #729: without a map OrcaSlicer spread the filaments over both
        # nozzles, so the left side is named explicitly.
        assert fit_filament_map(X2D_06, None, 3, LEFT_06_RIGHT_04) == [1, 1, 1]

    def test_a_map_that_already_fits_is_returned_as_it_is(self):
        planned = [1, 1, 1]
        assert fit_filament_map(X2D_06, planned, 3, LEFT_06_RIGHT_04) is planned

    def test_neither_side_fits_moves_nothing(self):
        nozzles = [FittedNozzle(0, "0.6"), FittedNozzle(1, "0.2")]
        assert fit_filament_map(H2D_04, None, 1, nozzles) is None

    def test_an_unknown_size_moves_nothing(self):
        nozzles = [FittedNozzle(0, "0.4"), FittedNozzle(1, None)]
        assert fit_filament_map(H2D_04, None, 1, nozzles) is None
        assert side_fits(H2D_04, nozzles, None) == {1: None, 2: True}

    def test_a_single_nozzle_profile_is_left_alone(self):
        p2s = json.dumps({"name": "Bambu Lab P2S 0.4 nozzle", "nozzle_diameter": ["0.4"]})
        assert fit_filament_map(p2s, None, 1, [FittedNozzle(0, "0.2")]) is None

    def test_a_side_picked_by_hand_stays(self):
        assert fit_filament_map(H2D_04, [1, 1], 2, LEFT_02_RIGHT_04, locked={0}) == [1, 2]

    def test_an_unused_slot_stays(self):
        assert fit_filament_map(H2D_04, None, 2, LEFT_02_RIGHT_04, used_slots={2}) == [1, 2]


class TestFitForPrinters:
    def test_a_printer_with_both_sizes_fitting_has_no_say(self):
        printers = [("X2D-A", LEFT_06_RIGHT_04), ("X2D-B", BOTH_06)]
        assert fit_for_printers(X2D_06, None, 3, printers, model="X2D") == [1, 1, 1]
        # The fitting printer alone decides, whatever order the report is in.
        assert fit_for_printers(X2D_06, None, 3, list(reversed(printers)), model="X2D") == [1, 1, 1]

    def test_printers_that_need_different_sides_veto_the_map(self):
        printers = [
            ("A", LEFT_06_RIGHT_04),
            ("B", [FittedNozzle(0, "0.6"), FittedNozzle(1, "0.4")]),
        ]
        assert fit_for_printers(X2D_06, None, 1, printers, model="X2D") is None

    def test_no_printer_sends_no_map(self):
        assert fit_for_printers(X2D_06, None, 1, [], model="X2D") is None

    def test_unknown_sizes_do_not_veto(self):
        unknown = [FittedNozzle(0, None), FittedNozzle(1, None)]
        printers = [("A", LEFT_06_RIGHT_04), ("B", unknown)]
        assert fit_for_printers(X2D_06, None, 1, printers, model="X2D") == [1]


class TestFittedNozzlesFor:
    def _db(self, rows):
        db = MagicMock()
        db.execute = AsyncMock(return_value=MagicMock(scalars=lambda: MagicMock(all=lambda: rows)))
        return db

    async def test_reads_every_connected_printer_with_two_sizes(self, monkeypatch):
        from backend.app.services import nozzle_fit

        statuses = {
            1: SimpleNamespace(
                connected=True, nozzles=[SimpleNamespace(nozzle_diameter="0.6"), SimpleNamespace(nozzle_diameter="0.4")]
            ),
            2: SimpleNamespace(
                connected=False,
                nozzles=[SimpleNamespace(nozzle_diameter="0.4"), SimpleNamespace(nozzle_diameter="0.4")],
            ),
            3: SimpleNamespace(
                connected=True, nozzles=[SimpleNamespace(nozzle_diameter=""), SimpleNamespace(nozzle_diameter="0.4")]
            ),
        }
        monkeypatch.setattr(nozzle_fit.printer_manager, "get_status", lambda pid: statuses.get(pid))
        rows = [
            SimpleNamespace(id=1, name="Workshop", model="X2D"),
            SimpleNamespace(id=2, name="Basement", model="X2D"),
            SimpleNamespace(id=3, name="Attic", model="X2D"),
        ]
        found = await fitted_nozzles_for(self._db(rows), target_model="X2D", allows=lambda _pid: True)
        assert [name for name, _ in found] == ["Workshop"]
        assert {n.extruder_id: n.diameter for n in found[0][1]} == {0: "0.4", 1: "0.6"}

    async def test_only_printers_the_caller_may_use(self, monkeypatch):
        from backend.app.services import nozzle_fit

        monkeypatch.setattr(
            nozzle_fit.printer_manager,
            "get_status",
            lambda _pid: SimpleNamespace(
                connected=True, nozzles=[SimpleNamespace(nozzle_diameter="0.6"), SimpleNamespace(nozzle_diameter="0.4")]
            ),
        )
        rows = [
            SimpleNamespace(id=1, name="Attic", model="X2D"),
            SimpleNamespace(id=2, name="Workshop", model="X2D"),
        ]
        found = await fitted_nozzles_for(self._db(rows), target_model="X2D", allows=lambda pid: pid == 2)
        assert [name for name, _ in found] == ["Workshop"]

    @pytest.mark.parametrize("model", ["H2C", "P2S", None])
    async def test_a_rack_or_a_single_nozzle_is_not_fitted(self, model):
        db = MagicMock()
        db.execute = AsyncMock(return_value=MagicMock())
        assert await fitted_nozzles_for(db, target_model=model, allows=lambda _pid: True) == []
        db.execute.assert_not_awaited()

    async def test_a_failing_lookup_is_nothing(self):
        db = MagicMock(execute=AsyncMock(side_effect=RuntimeError("db gone")))
        assert await fitted_nozzles_for(db, target_model="X2D", allows=lambda _pid: True) == []


class TestSlicerWire:
    def _client(self, captured: dict) -> httpx.AsyncClient:
        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = request.content
            return httpx.Response(
                status_code=200,
                content=b"; gcode\n",
                headers={"x-print-time-seconds": "1", "x-filament-used-g": "0", "x-filament-used-mm": "0"},
            )

        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    @pytest.mark.asyncio
    async def test_the_map_is_sent_as_filament_map(self):
        captured: dict = {}
        service = SlicerApiService("http://sidecar:3000", client=self._client(captured))
        await service.slice_with_profiles(
            model_bytes=b"x",
            model_filename="Cube.3mf",
            printer_profile_json=X2D_06,
            process_profile_json="{}",
            filament_profile_jsons=["{}", "{}", "{}"],
            filament_map=[1, 1, 1],
        )
        assert b'name="filamentMap"' in captured["body"]
        assert b"1,1,1" in captured["body"]

    @pytest.mark.asyncio
    async def test_no_map_keeps_the_wire_payload_as_before(self):
        captured: dict = {}
        service = SlicerApiService("http://sidecar:3000", client=self._client(captured))
        await service.slice_with_profiles(
            model_bytes=b"x",
            model_filename="Cube.3mf",
            printer_profile_json=X2D_06,
            process_profile_json="{}",
            filament_profile_jsons=["{}"],
        )
        assert b'name="filamentMap"' not in captured["body"]

    @pytest.mark.asyncio
    async def test_an_arrange_retry_keeps_the_map(self):
        calls: list[list[int] | None] = []

        async def slice_call(**kwargs) -> SliceResult:
            calls.append(kwargs.get("filament_map"))
            if len(calls) == 1:
                raise SlicerApiServerError("Slicing failed: auto-arranging object failed")
            return SliceResult(content=b"", print_time_seconds=0, filament_used_g=0.0, filament_used_mm=0.0)

        await slice_preserving_layout(
            slice_call,
            allow_arrange_retry=True,
            arrange=True,
            filament_map=[1, 1, 1],
        )
        assert calls == [[1, 1, 1], [1, 1, 1]]

    @pytest.mark.asyncio
    async def test_the_map_is_kept_by_the_sidecar_request_on_retry(self):
        seen: list[bytes] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.content)
            if len(seen) == 1:
                return httpx.Response(500, json={"message": "auto-arranging object failed"})
            return httpx.Response(200, content=b"; gcode\n", headers={"x-print-time-seconds": "1"})

        service = SlicerApiService(
            "http://sidecar:3000", client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        )
        await slice_preserving_layout(
            service.slice_with_profiles,
            allow_arrange_retry=True,
            model_bytes=b"x",
            model_filename="Cube.3mf",
            printer_profile_json=X2D_06,
            process_profile_json="{}",
            filament_profile_jsons=["{}", "{}", "{}"],
            arrange=True,
            filament_map=[1, 1, 1],
        )
        assert len(seen) == 2
        assert all(b"1,1,1" in body for body in seen)
