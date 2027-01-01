"""The slice route plans one filament map: loaded rack side or nozzle size (#4074/#729).

Two printers need a ``filamentMap`` for two different reasons. The H2C's
extruders are a nozzle rack, so a single-filament slice takes the side the
spool is loaded on (#4074). Every other dual-nozzle printer takes the side
whose nozzle has the profile's size (#729). ``plan_filament_map`` decides once
which applies, and the route holds one map, one printer scope and one fallback
rule for both.
"""

from __future__ import annotations

import io
import json
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.api.routes.library import _run_slicer_with_fallback
from backend.app.models.printer import Printer
from backend.app.schemas.slicer import PresetRef, SliceRequest
from backend.app.services.filament_map import (
    auto_loaded_side,
    is_nozzle_rack_model,
    loaded_filaments,
    loaded_side,
    plan_filament_map,
    printer_profile_model,
    slice_printer_scope,
)
from backend.app.services.slicer_3mf_convert import has_manual_plate_filament_map
from backend.app.services.slicer_api import SliceResult

pytestmark = pytest.mark.unit

H2C_04 = json.dumps(
    {
        "name": "Bambu Lab H2C 0.4 nozzle",
        "printer_model": "Bambu Lab H2C",
        "nozzle_diameter": ["0.4", "0.4"],
        "physical_extruder_map": ["1", "0"],
    }
)
X2D_06 = json.dumps(
    {
        "name": "Bambu Lab X2D 0.6 nozzle",
        "printer_model": "Bambu Lab X2D",
        "nozzle_diameter": ["0.6", "0.6"],
        "physical_extruder_map": ["1", "0"],
    }
)
PETG_WHITE = json.dumps({"name": "Bambu PETG Basic", "filament_type": ["PETG"], "filament_colour": ["#FFFFFF"]})
PLA_GREEN = json.dumps({"name": "Bambu PLA Basic", "filament_type": ["PLA"], "filament_colour": ["#00AE42"]})
PETG_ON_RIGHT = [{"type": "PETG", "color": "#FFFFFFFF", "extruder_id": 0}]
PETG_ON_LEFT = [{"type": "PETG", "color": "#FFFFFFFF", "extruder_id": 1}]
GREEN_ON_RIGHT = [{"type": "PLA", "color": "#00AE42FF", "extruder_id": 0}]


def test_slice_telemetry_requires_printer_read_permission():
    visibility = SimpleNamespace(printer_ids={7}, has_permission=lambda _permission: False)
    assert slice_printer_scope(visibility) == set()
    visibility.has_permission = lambda _permission: True
    assert slice_printer_scope(visibility) == {7}
    visibility.printer_ids = None
    assert slice_printer_scope(visibility) is None


def test_manual_map_detection_is_scoped_to_the_selected_plate():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "Metadata/model_settings.config",
            "<config>"
            "<plate><metadata key='plater_id' value='1'/><metadata key='filament_map_mode' value='Auto For Flush'/></plate>"
            "<plate><metadata key='plater_id' value='2'/><metadata key='filament_map_mode' value='Manual'/></plate>"
            "</config>",
        )
    source = buffer.getvalue()
    assert has_manual_plate_filament_map(source, 1) is False
    assert has_manual_plate_filament_map(source, 2) is True
    assert has_manual_plate_filament_map(source, 0) is True


class TestProfileModel:
    """One resolver for the model a resolved printer profile is for."""

    def test_a_full_profile_states_its_model(self):
        assert printer_profile_model(H2C_04) == "H2C"
        assert is_nozzle_rack_model("H2C") is True

    def test_a_renamed_profile_takes_its_model_from_the_parent(self):
        renamed = json.dumps({"name": "Workshop printer", "inherits": "Bambu Lab H2C 0.4 nozzle"})
        assert printer_profile_model(renamed) == "H2C"

    def test_a_renamed_profile_is_not_its_parent(self):
        renamed = json.dumps({"name": "Bambu Lab P1S 0.4 nozzle", "inherits": "Bambu Lab H2C"})
        assert printer_profile_model(renamed) == "P1S"

    def test_the_settings_id_names_the_model_of_a_stock_stub(self):
        stub = json.dumps({"printer_settings_id": "Bambu Lab X2D 0.6 nozzle", "inherits": "Bambu Lab X2D 0.6 nozzle"})
        assert printer_profile_model(stub) == "X2D"

    @pytest.mark.parametrize("profile", ["not json", "[]", json.dumps({})])
    def test_nothing_to_go_on(self, profile):
        assert printer_profile_model(profile) is None

    @pytest.mark.parametrize(
        ("model", "rack"),
        [("H2C", True), ("O1C2", True), ("H2D", False), ("X2D", False), ("P1S", False), (None, False)],
    )
    def test_only_the_rack_models(self, model, rack):
        assert is_nozzle_rack_model(model) is rack


def test_single_filament_on_the_rack_side_uses_slicer_extruder_two():
    assert loaded_side(H2C_04, [PETG_WHITE], PETG_ON_RIGHT) == 2


def test_single_filament_on_the_fixed_side_uses_slicer_extruder_one():
    assert loaded_side(H2C_04, [PETG_WHITE], PETG_ON_LEFT) == 1


def test_stock_stub_uses_the_dual_extruder_default_map():
    stub = json.dumps({"name": "Bambu Lab H2C 0.4 nozzle", "inherits": "Bambu Lab H2C 0.4 nozzle"})
    assert loaded_side(stub, [PETG_WHITE], PETG_ON_RIGHT) == 2


def test_only_the_used_plate_slot_determines_the_side():
    assert loaded_side(H2C_04, [PETG_WHITE, PLA_GREEN], GREEN_ON_RIGHT, used_slots={2}) == 2


@pytest.mark.parametrize(
    ("profiles", "spools", "used_slots"),
    [
        ([PETG_WHITE], PETG_ON_RIGHT + PETG_ON_LEFT, None),
        ([PETG_WHITE], [], None),
        ([PETG_WHITE], [{"type": "PLA", "color": "#FFFFFFFF", "extruder_id": 0}], None),
        ([PETG_WHITE], [{"type": "PETG", "color": "#000000FF", "extruder_id": 0}], None),
        ([PETG_WHITE, PLA_GREEN], PETG_ON_RIGHT + GREEN_ON_RIGHT, None),
        ([PETG_WHITE, PLA_GREEN], PETG_ON_RIGHT + GREEN_ON_RIGHT, {1, 2}),
        ([PETG_WHITE], [{"type": "PETG", "color": "#FFFFFFFF", "extruder_id": 7}], None),
    ],
)
def test_ambiguous_or_unreadable_loading_keeps_the_slicer_default(profiles, spools, used_slots):
    assert loaded_side(H2C_04, profiles, spools, used_slots=used_slots) is None


async def test_auto_loaded_side_reads_only_h2c_and_fails_open(monkeypatch):
    lookup = AsyncMock(return_value=PETG_ON_RIGHT)
    monkeypatch.setattr("backend.app.services.filament_map.loaded_filaments", lookup)

    side = await auto_loaded_side(
        MagicMock(),
        target_model="O1C2",
        printer_json=H2C_04,
        filament_jsons=[PETG_WHITE],
        allows=lambda _printer_id: True,
    )
    assert side == 2

    lookup.reset_mock()
    assert (
        await auto_loaded_side(
            MagicMock(),
            target_model="H2D",
            printer_json=H2C_04,
            filament_jsons=[PETG_WHITE],
            allows=lambda _printer_id: True,
        )
        is None
    )
    lookup.assert_not_awaited()

    lookup.side_effect = RuntimeError("telemetry unavailable")
    assert (
        await auto_loaded_side(
            MagicMock(),
            target_model="H2C",
            printer_json=H2C_04,
            filament_jsons=[PETG_WHITE],
            allows=lambda _printer_id: True,
        )
        is None
    )


async def test_loaded_filaments_enforces_scope_and_maps_h2c_external_feeds(monkeypatch):
    rows = [
        Printer(id=7, name="Fixed feed", model="H2C", is_active=True),
        Printer(id=8, name="Rack feed", model="O1C2", is_active=True),
        Printer(id=9, name="Other model", model="P1S", is_active=True),
    ]
    statuses = {
        7: SimpleNamespace(
            connected=True,
            raw_data={
                "ams": [],
                "vt_tray": [{"id": 254, "tray_type": "PETG", "tray_color": "FFFFFFFF"}],
            },
        ),
        8: SimpleNamespace(
            connected=True,
            raw_data={
                "ams": [{"id": 0, "tray": [{"id": 0, "tray_type": "PETG", "tray_color": "FFFFFFFF"}]}],
                "ams_extruder_map": {"0": 0},
                "vt_tray": [],
            },
        ),
    }
    db = MagicMock()
    db.execute = AsyncMock(return_value=MagicMock(scalars=lambda: MagicMock(all=lambda: rows)))
    read = []

    def get_status(printer_id):
        read.append(printer_id)
        return statuses.get(printer_id)

    monkeypatch.setattr("backend.app.services.filament_map.printer_manager.get_status", get_status)

    restricted = await loaded_filaments(db, "H2C", allows=lambda printer_id: printer_id == 7)
    assert [(spool["extruder_id"], spool["type"]) for spool in restricted] == [(1, "PETG")]
    assert read == [7]

    read.clear()
    loaded = await loaded_filaments(db, "H2C", allows=lambda _printer_id: True)
    assert {(spool["extruder_id"], spool["type"]) for spool in loaded} == {(0, "PETG"), (1, "PETG")}
    assert read == [7, 8]


async def test_loaded_filaments_ignores_slots_the_firmware_reports_empty(monkeypatch):
    row = Printer(id=7, name="H2C", model="H2C", is_active=True)
    status = SimpleNamespace(
        connected=True,
        raw_data={
            "ams": [
                {
                    "id": 0,
                    "tray": [
                        {"id": 0, "tray_type": "PETG", "tray_color": "FFFFFFFF", "exists": False},
                    ],
                },
            ],
            "ams_extruder_map": {"0": 0},
            "vt_tray": [],
        },
    )
    db = MagicMock()
    db.execute = AsyncMock(return_value=MagicMock(scalars=lambda: MagicMock(all=lambda: [row])))
    monkeypatch.setattr("backend.app.services.filament_map.printer_manager.get_status", lambda _printer_id: status)

    assert await loaded_filaments(db, "H2C", allows=lambda _printer_id: True) == []


class TestPlanner:
    """``plan_filament_map`` is the one planner for both reasons."""

    async def _plan(self, monkeypatch, *, model, side=2, printers=None, filament_jsons=None, **kwargs):
        from backend.app.services import nozzle_fit

        lookup = AsyncMock(return_value=side)
        monkeypatch.setattr("backend.app.services.filament_map.auto_loaded_side", lookup)
        fitted = AsyncMock(return_value=printers or [])
        monkeypatch.setattr(nozzle_fit, "fitted_nozzles_for", fitted)
        planned = await plan_filament_map(
            MagicMock(),
            target_model=None,
            printer_json=model,
            filament_jsons=filament_jsons or [PETG_WHITE],
            allows=lambda _printer_id: True,
            **kwargs,
        )
        return planned, lookup, fitted

    async def test_a_rack_printer_takes_the_loaded_side(self, monkeypatch):
        planned, lookup, fitted = await self._plan(monkeypatch, model=H2C_04)
        assert planned == [2]
        assert lookup.await_args.kwargs["target_model"] == "H2C"
        fitted.assert_not_awaited()

    async def test_the_rack_side_is_named_only_for_the_used_slot(self, monkeypatch):
        planned, _, _ = await self._plan(
            monkeypatch, model=H2C_04, used_slots={2}, filament_jsons=[PETG_WHITE, PLA_GREEN]
        )
        assert planned == [1, 2]

    async def test_a_rack_printer_with_two_printing_filaments_gets_no_map(self, monkeypatch):
        planned, _, _ = await self._plan(monkeypatch, model=H2C_04, filament_jsons=[PETG_WHITE, PLA_GREEN])
        assert planned is None

    async def test_the_default_side_sends_no_map(self, monkeypatch):
        planned, _, _ = await self._plan(monkeypatch, model=H2C_04, side=1)
        assert planned is None

    async def test_any_other_dual_printer_takes_the_nozzle_size(self, monkeypatch):
        from backend.app.services.nozzle_fit import FittedNozzle

        planned, lookup, fitted = await self._plan(
            monkeypatch, model=X2D_06, printers=[("Workshop", [FittedNozzle(0, "0.4"), FittedNozzle(1, "0.6")])]
        )
        assert planned == [1]
        assert fitted.await_args.kwargs["target_model"] == "X2D"
        lookup.assert_not_awaited()

    async def test_a_printer_with_both_sizes_sends_no_map(self, monkeypatch):
        from backend.app.services.nozzle_fit import FittedNozzle

        planned, _, _ = await self._plan(
            monkeypatch, model=X2D_06, printers=[("Workshop", [FittedNozzle(0, "0.6"), FittedNozzle(1, "0.6")])]
        )
        assert planned is None

    async def test_no_connected_printer_sends_no_map(self, monkeypatch):
        planned, _, _ = await self._plan(monkeypatch, model=X2D_06, printers=[])
        assert planned is None

    async def test_a_slice_all_is_never_narrowed_to_one_plate(self, monkeypatch):
        planned, lookup, _ = await self._plan(
            monkeypatch, model=H2C_04, filament_jsons=[PETG_WHITE, PLA_GREEN], used_slots=None
        )
        assert planned is None
        assert lookup.await_args.kwargs["used_slots"] is None


def _request(filaments: int = 1, plate: int = 1) -> SliceRequest:
    return SliceRequest(
        printer_preset=PresetRef(source="local", id="printer"),
        process_preset=PresetRef(source="local", id="process"),
        filament_presets=[PresetRef(source="local", id=f"f{index}") for index in range(filaments)],
        filament_colours=["#FFFFFF"] * filaments,
        plate=plate,
    )


async def _run_route(
    *,
    loaded=None,
    fitted=None,
    filaments=1,
    plate=1,
    printer_scope=frozenset({7}),
    target_printer_id=None,
    used_slots=None,
    manual_map=False,
    printer_json=H2C_04,
    three_mf=True,
    slice_effect=None,
):
    """Run ``_run_slicer_with_fallback`` with a mocked sidecar and planner inputs."""
    from backend.app.services import nozzle_fit, slicer_api as slicer_api_module

    service = MagicMock()
    service.close = AsyncMock()
    service.slice_with_profiles = AsyncMock(
        return_value=SliceResult(content=b"; gcode", print_time_seconds=1, filament_used_g=1.0, filament_used_mm=1.0)
    )
    service.slice_without_profiles = AsyncMock()
    if slice_effect is not None:
        from backend.app.services.slicer_api import SlicerApiServerError

        service.slice_with_profiles.side_effect = SlicerApiServerError(slice_effect)
    loaded_lookup = AsyncMock(return_value=loaded)
    fitted_lookup = AsyncMock(return_value=fitted or [])

    async def setting(_db, key):
        return {"preferred_slicer": "bambu_studio"}.get(key)

    async def resolve(_db, _user, ref, slot):
        if slot == "printer":
            return printer_json
        if slot == "process":
            return json.dumps({"name": "process"})
        return PETG_WHITE

    failure: Exception | None = None
    with (
        patch("backend.app.api.routes.settings.get_setting", new=AsyncMock(side_effect=setting)),
        patch(
            "backend.app.api.routes.slicer_presets.require_slicer_api_url", new=AsyncMock(return_value="http://sidecar")
        ),
        patch("backend.app.services.preset_resolver.resolve_preset_ref", new=AsyncMock(side_effect=resolve)),
        patch("backend.app.services.filament_map.auto_loaded_side", new=loaded_lookup),
        patch.object(nozzle_fit, "fitted_nozzles_for", new=fitted_lookup),
        patch(
            "backend.app.services.slicer_3mf_convert.plate_filament_slots",
            return_value=used_slots or set(),
        ),
        patch(
            "backend.app.services.slicer_3mf_convert.has_manual_plate_filament_map",
            return_value=manual_map,
        ),
        patch("backend.app.api.routes._slicer_slice_helpers.guard_slicer_output"),
        patch.object(slicer_api_module, "SlicerApiService", return_value=service),
    ):
        try:
            await _run_slicer_with_fallback(
                SimpleNamespace(get=AsyncMock(return_value=None)),
                model_bytes=b"not a zip" if three_mf else b"solid cube\nendsolid cube\n",
                model_filename="cube.3mf" if three_mf else "cube.stl",
                request=_request(filaments, plate),
                printer_scope=printer_scope,
                target_printer_id=target_printer_id,
            )
        except Exception as exc:  # noqa: BLE001 - the tests assert it
            failure = exc
    return service, loaded_lookup, fitted_lookup, failure


async def test_slice_route_sends_the_loaded_rack_side():
    service, lookup, _, failure = await _run_route(loaded=2)
    assert failure is None
    assert service.slice_with_profiles.await_args.kwargs["filament_map"] == [2]
    allows = lookup.await_args.kwargs["allows"]
    assert allows(7) is True
    assert allows(8) is False


async def test_slice_route_ignores_other_printer_models():
    single_nozzle = json.dumps({"name": "Bambu Lab P1S 0.4 nozzle", "nozzle_diameter": ["0.4"]})
    service, lookup, fitted, _ = await _run_route(loaded=2, printer_json=single_nozzle, three_mf=False)
    assert service.slice_with_profiles.await_args.kwargs["filament_map"] is None
    lookup.assert_not_awaited()
    # Not a dual-nozzle model, so the nozzle-size read finds none.
    assert fitted.await_args.kwargs["target_model"] == "P1S"


async def test_slice_route_identifies_a_renamed_h2c_profile_by_its_parent():
    renamed = json.dumps({"name": "Workshop printer", "inherits": "Bambu Lab H2C 0.4 nozzle"})
    service, lookup, _, _ = await _run_route(loaded=2, printer_json=renamed)
    assert service.slice_with_profiles.await_args.kwargs["filament_map"] == [2]
    assert lookup.await_args.kwargs["target_model"] == "H2C"


async def test_slice_route_sends_the_nozzle_size_side_for_a_renamed_x2d_profile():
    from backend.app.services.nozzle_fit import FittedNozzle

    renamed = json.dumps({"name": "Workshop printer", "inherits": "Bambu Lab X2D 0.6 nozzle"})
    service, lookup, fitted, _ = await _run_route(
        printer_json=renamed,
        fitted=[("Workshop", [FittedNozzle(0, "0.4"), FittedNozzle(1, "0.6")])],
    )
    assert service.slice_with_profiles.await_args.kwargs["filament_map"] == [1]
    assert fitted.await_args.kwargs["target_model"] == "X2D"
    lookup.assert_not_awaited()


async def test_slice_route_keeps_the_default_for_ambiguity():
    for loaded in (1, None):
        service, _, _, _ = await _run_route(loaded=loaded)
        assert service.slice_with_profiles.await_args.kwargs["filament_map"] is None


async def test_slice_route_does_not_spread_multiple_filaments():
    service, _, _, _ = await _run_route(loaded=2, filaments=2)
    assert service.slice_with_profiles.await_args.kwargs["filament_map"] is None


async def test_slice_route_maps_only_the_used_slot_of_a_single_colour_plate():
    service, lookup, _, _ = await _run_route(loaded=2, filaments=2, plate=2, used_slots={2})
    assert service.slice_with_profiles.await_args.kwargs["filament_map"] == [1, 2]
    assert lookup.await_args.kwargs["used_slots"] == {2}


async def test_slice_route_preserves_a_manual_plate_map():
    service, lookup, fitted, _ = await _run_route(loaded=2, used_slots={1}, manual_map=True)
    assert service.slice_with_profiles.await_args.kwargs["filament_map"] is None
    lookup.assert_not_awaited()
    fitted.assert_not_awaited()


async def test_slice_route_sends_no_map_for_slice_all_with_a_manual_plate():
    # Plate 0 means every plate, and a Manual map on any of them would be
    # overwritten by one map for all of them.
    service, lookup, fitted, _ = await _run_route(loaded=2, filaments=2, plate=0, manual_map=True)
    assert service.slice_with_profiles.await_args.kwargs["filament_map"] is None
    lookup.assert_not_awaited()
    fitted.assert_not_awaited()


async def test_slice_route_narrows_lookup_to_the_target_printer():
    _, lookup, _, _ = await _run_route(loaded=2, printer_scope={7, 8}, target_printer_id=8)
    allows = lookup.await_args.kwargs["allows"]
    assert allows(7) is False
    assert allows(8) is True


async def test_slice_route_reads_no_printer_without_a_scope():
    service, lookup, _, _ = await _run_route(loaded=2, printer_scope=frozenset())
    assert service.slice_with_profiles.await_args.kwargs["filament_map"] is None
    lookup.assert_not_awaited()

    # None means every printer (the caller has printers:read, no row scope).
    service, lookup, _, _ = await _run_route(loaded=2, printer_scope=None)
    assert service.slice_with_profiles.await_args.kwargs["filament_map"] == [2]
    allows = lookup.await_args.kwargs["allows"]
    assert allows(4711) is True
