"""A model job's failed-print gate keeps the job's other waits (#3965, adapted for #714).

The matcher used to exclude a printer whose last print failed before it looked
at anything else, so the queue only ever learned "all matching printers are
busy" or the flat gate sentence — a job that also waited for filament lost that
text, and the queue page could only find the gate by matching the words. Now
the failed printers are passed to the matcher, which names them next to the
other waits, and the scheduler records the model for the page.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import backend.app.models  # noqa: F401 - populate Base.metadata
from backend.app.api.routes.print_queue import _gate_failed_models
from backend.app.core.database import Base
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.services.print_scheduler import MODEL_GATE_WAIT_REASON, PrintScheduler
from backend.tests._fixtures.sqlite_schema import create_schema

pytestmark = pytest.mark.asyncio


async def _farm() -> SimpleNamespace:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(create_schema)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    async with session_maker() as db:
        db.add_all(
            [
                Printer(
                    id=pid,
                    name=name,
                    serial_number=f"SN000{pid}",
                    ip_address=f"192.0.2.{pid}",
                    access_code="x",
                    model="X1C",
                    is_active=True,
                )
                for pid, name in ((1, "X1C-1"), (2, "X1C-2"))
            ]
        )
        await db.commit()
    return SimpleNamespace(engine=engine, session_maker=session_maker)


@pytest.fixture
async def two_x1cs():
    farm = await _farm()
    try:
        yield farm
    finally:
        await farm.engine.dispose()


async def _find(farm, *, failed=frozenset(), exclude=frozenset(), unmatched=None):
    scheduler = PrintScheduler()
    with (
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch.object(scheduler, "_is_printer_idle", MagicMock(return_value=True)),
    ):
        async with farm.session_maker() as db:
            return await scheduler._find_idle_printer_for_model(
                db,
                "X1C",
                set(exclude),
                unmatched_on=unmatched,
                failed_printers=set(failed),
            )


async def test_only_failed_printers_free_keeps_the_wording_of_the_gate(two_x1cs):
    # The queue page was built on this sentence; the page now reads the model
    # from the scheduler, but the answer itself stays the same (#1818).
    printer_id, reason = await _find(two_x1cs, failed={1, 2})
    assert printer_id is None
    assert reason == MODEL_GATE_WAIT_REASON


async def test_a_failed_printer_is_named_next_to_a_busy_one(two_x1cs):
    printer_id, reason = await _find(two_x1cs, failed={2}, exclude={1})
    assert printer_id is None
    assert reason == "Last print failed: X1C-2 | Busy: X1C-1"


async def test_a_failed_printer_is_named_next_to_a_filament_wait(two_x1cs):
    async def unmatched(pid):
        return ["PLA"] if pid == 1 else []

    printer_id, reason = await _find(two_x1cs, failed={2}, unmatched=unmatched)
    assert printer_id is None
    # The filament wait the job actually has must not be swallowed by the gate.
    assert reason == "Waiting for filament: X1C-1 (needs PLA) | Last print failed: X1C-2"


async def test_a_passed_print_still_takes_the_job(two_x1cs):
    printer_id, reason = await _find(two_x1cs, failed={2})
    assert printer_id == 1
    assert reason is None


async def test_the_queue_names_the_model_of_a_gated_job(two_x1cs):
    scheduler = PrintScheduler()
    scheduler._gate_models = {7: ["X1C"]}
    held = PrintQueueItem(id=7, target_model="X1C", status="pending", printer_id=None)
    placed = PrintQueueItem(id=8, target_model="X1C", status="pending", printer_id=3)

    with patch("backend.app.services.print_scheduler.scheduler", scheduler):
        assert _gate_failed_models(held) == ["X1C"]
        # A job the queue placed on a printer is not a model job any more.
        assert _gate_failed_models(placed) == []


async def test_a_job_the_queue_no_longer_holds_says_nothing(two_x1cs):
    scheduler = PrintScheduler()
    scheduler._gate_models = {9: ["X1C"]}
    other = PrintQueueItem(id=11, target_model="X1C", status="pending", printer_id=None)

    with patch("backend.app.services.print_scheduler.scheduler", scheduler):
        assert _gate_failed_models(other) == []


async def test_each_pass_rebuilds_the_gate_models(two_x1cs):
    """A job that stays pending after the user acknowledged the gate loses the banner.

    The waiting job keeps its row, so carrying the entry over would keep the
    Resume banner up with nothing left to resume (#3965).
    """
    scheduler = PrintScheduler()
    scheduler._gate_models = {1: ["X1C"]}
    scheduler._filament_req_memo = {}
    scheduler._unmatched_memo = {}
    scheduler._short_hold_checked_at = {}
    scheduler._reset_filament_pass([SimpleNamespace(id=1)])

    assert scheduler._gate_models == {}
