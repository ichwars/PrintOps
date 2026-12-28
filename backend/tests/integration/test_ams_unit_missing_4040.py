"""An AMS unit missing from the printer's reports keeps its assignments (#4040).

An X2D reports its AMS units absent after every power-on, and once kept them out
of its reports for an hour. Every slot of a missing unit then read as an empty
slot, so the 120 s grace was the only thing keeping the assignments, and when it
ran out they were deleted although no spool had moved.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select

from backend.app.models.spool import Spool
from backend.app.models.spool_assignment import SpoolAssignment
from backend.app.services.bambu_mqtt import PrinterState

OTHER_UNIT = [{"id": 1, "tray": [{"id": 0, "exists": True, "tray_type": "PLA", "tray_color": "FFFFFFFF"}]}]


def _unit(tray: dict | None = None) -> list[dict]:
    return [{"id": 0, "tray": [tray] if tray is not None else []}]


@pytest.fixture
async def unit_context(async_client, printer_factory, db_session, monkeypatch):
    from backend.app import main
    from backend.app.services import slot_unlink_grace, usage_tracker

    # This fresh database must not inherit a session for a reused printer ID.
    monkeypatch.setattr(usage_tracker, "_active_sessions", {})
    clock = [1000.0]
    monkeypatch.setattr(slot_unlink_grace, "_now", lambda: clock[0])

    printer = await printer_factory(model="X2D")
    spool = Spool(material="PLA", rgba="000000FF", label_weight=1000)
    db_session.add(spool)
    await db_session.flush()
    row = SpoolAssignment(
        printer_id=printer.id,
        spool_id=spool.id,
        ams_id=0,
        tray_id=0,
        fingerprint_color="000000FF",
        fingerprint_type="PLA",
    )
    db_session.add(row)
    await db_session.commit()

    state = PrinterState(connected=True, state="IDLE")
    state.raw_data = {"ams": []}
    monkeypatch.setattr(main.printer_manager, "get_status", lambda _: state)
    monkeypatch.setattr(main.ws_manager, "broadcast", AsyncMock())
    main._printer_last_connected.pop(printer.id, None)

    async def push(ams_data: list) -> None:
        """Leave the printer's next report behind, then run the unlink pass on it."""
        state.raw_data = {"ams": ams_data}
        await main._unlink_stale_assignments(printer.id, ams_data, False)

    async def recheck() -> None:
        """The held-removal recheck, as its background task runs it."""
        await main._recheck_held_unlinks(printer.id)

    async def surviving() -> list[int]:
        db_session.expunge_all()
        result = await db_session.execute(select(SpoolAssignment.id).where(SpoolAssignment.id == row.id))
        return list(result.scalars().all())

    yield SimpleNamespace(
        printer_id=printer.id,
        clock=clock,
        push=push,
        recheck=recheck,
        surviving=surviving,
        grace=slot_unlink_grace,
    )

    main._printer_last_connected.pop(printer.id, None)
    for task in list(main._printer_offline_notify_tasks.values()):
        if not task.done():
            task.cancel()
    main._printer_offline_notify_tasks.clear()


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("reported", [[], OTHER_UNIT], ids=["no-unit", "other-unit-only"])
async def test_a_unit_missing_past_the_grace_keeps_its_assignments(unit_context, reported):
    context = unit_context

    await context.push(reported)
    context.clock[0] += context.grace.GRACE_SECONDS + 1
    await context.recheck()
    await context.push(reported)

    assert await context.surviving() != [], "a unit the report does not list says nothing about its slots"
    assert not any(key[0] == context.printer_id for key in context.grace._held), "a missing unit starts no clock"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_unit_back_with_its_spools_keeps_them(unit_context):
    context = unit_context

    await context.push([])
    context.clock[0] += 3600
    await context.push(_unit({"id": 0, "tray_type": "PLA", "tray_color": "000000FF"}))

    assert await context.surviving() != []
    assert not any(key[0] == context.printer_id for key in context.grace._held)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_listed_unit_with_an_empty_slot_still_unlinks(unit_context):
    """The unit is reported and its slot is empty: the #3186 grace, then the unlink."""
    context = unit_context
    empty = _unit({"id": 0, "exists": False})

    await context.push(empty)
    assert await context.surviving() != []
    context.clock[0] += context.grace.GRACE_SECONDS
    await context.recheck()

    assert await context.surviving() == []


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_disconnect_restarts_the_grace(unit_context):
    """A hold from before a power cycle doesn't count after it."""
    from backend.app import main

    context = unit_context
    empty = _unit({"id": 0, "exists": False})
    ws = MagicMock(send_printer_status=AsyncMock())
    relay = MagicMock(on_printer_status=AsyncMock(), on_printer_online=AsyncMock())

    await context.push(empty)
    context.clock[0] += context.grace.GRACE_SECONDS - 1

    with (
        patch("backend.app.main.ws_manager", ws),
        patch("backend.app.main.mqtt_relay", relay),
        patch("backend.app.main.spawn_background_task", lambda coro, **_: coro.close()),
        patch("backend.app.main._maybe_notify_printer_offline", new=AsyncMock()),
        patch("backend.app.main._relay_printer_reconnect", new=AsyncMock()),
        patch("backend.app.main.printer_state_to_dict", return_value={}),
    ):
        await main.on_printer_status_change(context.printer_id, PrinterState(connected=True, state="IDLE"))
        await main.on_printer_status_change(context.printer_id, PrinterState(connected=False, state="offline"))
        await main.on_printer_status_change(context.printer_id, PrinterState(connected=True, state="IDLE"))

    await context.push(empty)
    context.clock[0] += context.grace.GRACE_SECONDS - 1
    await context.recheck()
    assert await context.surviving() != [], "the clock must start again at the reconnect"

    context.clock[0] += 1
    await context.recheck()
    assert await context.surviving() == []
