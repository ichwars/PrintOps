"""Nozzle attribution for a booked tray (#474).

A usage row should name the nozzle the tray fed, and say nothing when the
printer cannot tell: a single-nozzle machine (which reports a map with every
AMS on nozzle 0), a Filament Track Switch, or an AMS the map does not name.
"""

import asyncio
from types import SimpleNamespace

import pytest

from backend.app.services import printer_manager as printer_manager_module, usage_tracker
from backend.app.services.nozzle_attribution import live_slot_extruder, slot_extruder
from backend.app.utils.tray_ids import EXTERNAL_DEPUTY_ID, EXTERNAL_MAIN_ID


def _state(mapping, switch_installed=False, dual=True):
    temperatures = {"nozzle": 210, "bed": 60}
    if dual:
        temperatures["nozzle_2"] = 210
    return SimpleNamespace(
        ams_extruder_map=mapping,
        fila_switch=SimpleNamespace(installed=switch_installed),
        temperatures=temperatures,
    )


@pytest.mark.parametrize(
    ("wiring", "ams_id", "tray_id", "nozzle_count", "expected"),
    [
        # A dual-nozzle machine answers from the map.
        ({"0": 0, "1": 1}, 0, 2, 2, 0),
        ({"0": 0, "1": 1}, 1, 0, 2, 1),
        ({"0": 1}, 0, 3, 2, 1),
        # External inputs invert: ext-L (tray 0) feeds nozzle 1, ext-R nozzle 0.
        ({"0": 0}, EXTERNAL_MAIN_ID, 0, 2, 1),
        ({"0": 0}, EXTERNAL_MAIN_ID, 1, 2, 0),
        ({"0": 0}, EXTERNAL_DEPUTY_ID, 0, 2, 1),
        ({"0": 0}, EXTERNAL_DEPUTY_ID, 5, 2, None),
        # A single-nozzle machine has no second nozzle to attribute to, whatever
        # its map says — an X1C reports {"0": 0, "1": 0} and an external 254.
        ({"0": 0, "1": 0}, 0, 0, 1, None),
        ({"0": 0, "1": 0}, EXTERNAL_MAIN_ID, 0, 1, None),
        # Unknown capability means no inversion and no guess.
        ({"0": 0}, EXTERNAL_DEPUTY_ID, 0, None, None),
        ({"0": 1}, 0, 1, None, 1),
        # Unknown wiring answers nothing rather than guessing a nozzle.
        (None, 0, 0, 2, None),
        ({}, 0, 0, 2, None),
        ({"1": 1}, 0, 0, 2, None),
        ({"0": 0}, None, 0, 2, None),
    ],
)
def test_slot_extruder(wiring, ams_id, tray_id, nozzle_count, expected):
    assert slot_extruder(wiring, ams_id, tray_id, nozzle_count) == expected


def test_a_filament_track_switch_leaves_the_nozzle_unknown(monkeypatch):
    status = _state({"0": 0, "1": 1}, switch_installed=True)
    monkeypatch.setattr(printer_manager_module.printer_manager, "get_status", lambda printer_id: status)

    assert live_slot_extruder(1, 1, 0) is None


def test_single_nozzle_reads_no_second_nozzle_temperature(monkeypatch):
    status = _state({"0": 0, "1": 0}, dual=False)
    monkeypatch.setattr(printer_manager_module.printer_manager, "get_status", lambda printer_id: status)

    assert live_slot_extruder(1, EXTERNAL_MAIN_ID, 0) is None


def test_dual_nozzle_inverts_the_external_input(monkeypatch):
    status = _state({"0": 0, "1": 1})
    monkeypatch.setattr(printer_manager_module.printer_manager, "get_status", lambda printer_id: status)

    assert live_slot_extruder(1, EXTERNAL_MAIN_ID, 0) == 1
    assert live_slot_extruder(1, 1, 0) == 1


def test_live_slot_extruder_reads_the_printer_wiring(monkeypatch):
    seen: list[int] = []
    status = _state({"0": 0, "1": 1})

    def get_status(printer_id):
        seen.append(printer_id)
        return status

    monkeypatch.setattr(printer_manager_module.printer_manager, "get_status", get_status)

    assert live_slot_extruder(7, 1, 2) == 1
    assert seen == [7]


def test_booking_stamps_the_nozzle_on_the_history_row(monkeypatch):
    """The nozzle reaches the row through _book_spool_usage, not only the result."""
    rows = []
    spool = SimpleNamespace(
        id=3,
        label_weight=1000,
        weight_used=0,
        cost_per_kg=None,
        material="PLA",
        rgba="FFFFFF00",
    )

    class _Result:
        def scalar_one_or_none(self):
            return spool

    class _Db:
        def add(self, row):
            rows.append(row)

        async def execute(self, statement):
            return _Result()

    async def _charge(db, charged_spool, grams):
        return True

    monkeypatch.setattr(usage_tracker, "_charge_spool", _charge)
    monkeypatch.setattr(usage_tracker, "live_slot_extruder", lambda printer_id, ams_id, tray_id: 1)

    result = asyncio.run(
        usage_tracker._book_spool_usage(
            _Db(),
            3,
            10.0,
            1,
            "part.3mf",
            "completed",
            None,
            0,
            1,
            2,
            0.0,
        )
    )

    assert rows and rows[0].extruder == 1
    assert result["extruder"] == 1
