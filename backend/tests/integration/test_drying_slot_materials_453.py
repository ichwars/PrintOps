"""Materials the inventory knows for the slots of one AMS unit (#453).

The AMS reports a material only for spools it recognises. A unit holding a
third-party spool without RFID would otherwise have no dryable material at all,
even though the inventory knows exactly what was loaded there.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.spool import Spool
from backend.app.models.spool_assignment import SpoolAssignment
from backend.app.services.automatic_drying_presets import plan_automatic_drying
from backend.app.services.drying_slot_materials import assigned_slot_materials

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

PRESETS = {
    "PLA": {"n3f": 45, "n3f_hours": 12},
    "PETG": {"n3f": 65, "n3f_hours": 12},
    "ABS": {"n3f": 65, "n3f_hours": 8},
}


def _plan(trays, fallback=None):
    return plan_automatic_drying(trays, "n3f", PRESETS, PRESETS, fallback)


def test_an_assigned_material_plans_a_slot_the_ams_cannot_describe():
    trays = [{"id": "0", "exists": True, "tray_type": ""}]

    assert _plan(trays) is None
    assert _plan(trays, {0: "PETG"}) == (65, 12, "PETG")


def test_the_reported_material_still_wins_over_the_inventory():
    """A spool the AMS recognises is never overruled by what we assume."""
    trays = [{"id": "0", "exists": True, "tray_type": "PLA"}]

    assert _plan(trays, {0: "PETG"}) == (45, 12, "PLA")


def test_a_corrupt_reported_value_is_not_repaired_by_the_fallback():
    trays = [{"id": "0", "exists": True, "tray_type": 7}]

    assert _plan(trays, {0: "PETG"}) is None


def test_a_mixed_load_keeps_the_lowest_temperature_and_longest_time():
    trays = [
        {"id": "0", "exists": True, "tray_type": "PLA"},
        {"id": "1", "exists": True, "tray_type": ""},
    ]

    # PLA at 45 °C sets the ceiling, the dryer runs for the longest time asked.
    assert _plan(trays, {1: "PETG"}) == (45, 12, "PLA")


def test_an_empty_slot_still_contributes_nothing():
    trays = [{"id": "2", "exists": False, "tray_type": ""}]

    assert _plan(trays, {}) is None


@pytest.fixture
async def spool_factory(db_session: AsyncSession):
    async def _create(**kwargs):
        defaults = {
            "material": "PLA",
            "subtype": "Basic",
            "brand": "Devil Design",
            "color_name": "Red",
            "rgba": "FF0000FF",
            "label_weight": 1000,
            "weight_used": 0,
        }
        defaults.update(kwargs)
        spool = Spool(**defaults)
        db_session.add(spool)
        await db_session.commit()
        await db_session.refresh(spool)
        return spool

    return _create


async def test_the_inventory_names_the_material_per_slot(db_session, printer_factory, spool_factory):
    printer = await printer_factory()
    other = await printer_factory()
    petg = await spool_factory(material="PETG")
    pla = await spool_factory(material="PLA")
    db_session.add_all(
        [
            SpoolAssignment(printer_id=printer.id, ams_id=0, tray_id=1, spool_id=petg.id),
            SpoolAssignment(printer_id=printer.id, ams_id=0, tray_id=2, spool_id=pla.id),
            # Another unit of the same printer must not leak into this one.
            SpoolAssignment(printer_id=printer.id, ams_id=1, tray_id=1, spool_id=pla.id),
            # Nor may another printer's slot of the same numbers.
            SpoolAssignment(printer_id=other.id, ams_id=0, tray_id=1, spool_id=pla.id),
        ]
    )
    await db_session.commit()

    assert await assigned_slot_materials(db_session, printer.id, 0) == {1: "PETG", 2: "PLA"}


async def test_spoolman_owned_assignments_plan_nothing(db_session, printer_factory, spool_factory):
    """Spoolman keeps the built-in ledger stale instead of reconciling it.

    Planning a drying from a material that was swapped out under Spoolman would
    be worse than planning nothing, so the fallback stays empty in that mode.
    """
    from backend.app.models.settings import Settings

    printer = await printer_factory()
    spool = await spool_factory(material="PETG")
    db_session.add(SpoolAssignment(printer_id=printer.id, ams_id=0, tray_id=0, spool_id=spool.id))
    db_session.add(Settings(key="spoolman_enabled", value="true"))
    await db_session.commit()

    assert await assigned_slot_materials(db_session, printer.id, 0) == {}


async def test_the_humidity_threshold_follows_the_assigned_material():
    """The start gate and the plan must agree on the material (#453 review)."""
    from backend.app.services.print_scheduler import PrintScheduler

    trays = [{"id": "0", "exists": True, "tray_type": ""}]
    thresholds = {"PETG": 40, "default": 60}

    assert PrintScheduler.resolve_humidity_threshold(trays, thresholds, 60) == 60
    assert PrintScheduler.resolve_humidity_threshold(trays, thresholds, 60, {0: "PETG"}) == 40
