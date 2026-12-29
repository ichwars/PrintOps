"""An offline printer can still be told its plate was cleared (#3345).

The queue keeps a printer that waits for its plate switched off, so the
slicer never reports a state and the printer has no connection. The
persisted awaiting flag is then the only thing that says a human is needed:
acknowledging it has to work without a connection, while a fresh
acknowledgment still needs the printer to report FINISH/FAILED.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from backend.app.api.routes import printers_controls


def _db():
    printer = SimpleNamespace(id=7)
    db = AsyncMock()
    db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: printer)
    return db


def _manager(*, connected: bool, awaiting: bool, state: str | None = "IDLE"):
    cleared: list[bool] = []

    def set_flag(_printer_id: int, value: bool) -> None:
        cleared.append(value)

    manager = SimpleNamespace(
        is_connected=lambda _printer_id: connected,
        is_awaiting_plate_clear=lambda _printer_id: awaiting,
        get_status=lambda _printer_id: SimpleNamespace(state=state) if state else None,
        set_awaiting_plate_clear=set_flag,
    )
    return manager, cleared


async def test_offline_printer_accepts_the_acknowledgment(monkeypatch):
    manager, cleared = _manager(connected=False, awaiting=True, state=None)
    monkeypatch.setattr(printers_controls, "printer_manager", manager)

    result = await printers_controls.clear_plate(7, _=None, db=_db(), _drying_guard=None)

    assert result["success"] is True
    assert cleared == [False]


async def test_offline_printer_without_the_flag_still_needs_a_connection(monkeypatch):
    manager, cleared = _manager(connected=False, awaiting=False, state=None)
    monkeypatch.setattr(printers_controls, "printer_manager", manager)

    with pytest.raises(HTTPException) as excinfo:
        await printers_controls.clear_plate(7, _=None, db=_db(), _drying_guard=None)

    assert excinfo.value.status_code == 400
    assert excinfo.value.detail == "Printer not connected"
    assert cleared == []


async def test_connected_finished_printer_keeps_working(monkeypatch):
    manager, cleared = _manager(connected=True, awaiting=False, state="FINISH")
    monkeypatch.setattr(printers_controls, "printer_manager", manager)

    result = await printers_controls.clear_plate(7, _=None, db=_db(), _drying_guard=None)

    assert result["success"] is True
    assert cleared == [False]


async def test_connected_printer_without_a_finished_print_is_refused(monkeypatch):
    manager, cleared = _manager(connected=True, awaiting=False, state="IDLE")
    monkeypatch.setattr(printers_controls, "printer_manager", manager)

    with pytest.raises(HTTPException) as excinfo:
        await printers_controls.clear_plate(7, _=None, db=_db(), _drying_guard=None)

    assert excinfo.value.status_code == 400
    assert "not awaiting plate-clear acknowledgment" in excinfo.value.detail
    assert cleared == []
