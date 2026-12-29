"""Completion identity matching and stranded queue recovery (#86)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.models.active_print_session import ActivePrintSession
from backend.app.models.library import LibraryFile
from backend.app.models.print_log import RUN_OPEN, PrintLogEntry
from backend.app.models.print_queue import PrintQueueItem
from backend.app.services.print_completion_identity import (
    STRANDED_PRINTING_GRACE_SECONDS,
    STRANDED_START_LOST_MESSAGE,
    StrandedPrintRecovery,
    completion_belongs_to_queue_item,
    subtask_name_from_filename,
    subtask_names_match,
    terminal_queue_status,
    update_queue_status_for_completion,
)


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("Benchy.gcode.3mf", "Benchy"),
        ("Benchy.3mf", "Benchy"),
        ("My.Model.3mf", "My.Model"),
        ("/cache/Nested Path/Benchy.gcode.3mf", "Benchy"),
    ],
)
def test_subtask_name_from_filename(filename, expected):
    assert subtask_name_from_filename(filename) == expected


def test_subtask_names_match_printer_variants():
    assert subtask_names_match(
        "H2D_Carbon_Filter_(V2)_Body & Solid Lid",
        "h2d_carbon_filter_(v2)_body_&_solid_lid",
    )


def test_subtask_names_match_truncated_echo():
    full = "169356_204314.STEP + " * 7
    assert subtask_names_match(full, full[:96] + "...")
    assert not subtask_names_match("Benchy_Calibration_Cube_Large", "Something_Else...")


@pytest.mark.asyncio
async def test_completion_rejects_another_archive():
    item = SimpleNamespace(id=4, archive_id=10)
    assert not await completion_belongs_to_queue_item(AsyncMock(), item, {}, event_archive_id=11)


@pytest.mark.asyncio
async def test_completion_uses_subtask_and_print_identity():
    archive = SimpleNamespace(
        id=10,
        filename="H2D Carbon Filter.gcode.3mf",
        print_name="H2D Carbon Filter",
        subtask_id="print-10",
    )
    db = AsyncMock()
    db.get.return_value = archive
    item = SimpleNamespace(id=4, archive_id=10)

    assert await completion_belongs_to_queue_item(
        db,
        item,
        {"subtask_name": "h2d_carbon_filter", "subtask_id": "print-10"},
        event_archive_id=10,
    )
    assert not await completion_belongs_to_queue_item(
        db,
        item,
        {"subtask_name": "Calibration Cube", "subtask_id": "print-99"},
        event_archive_id=None,
    )


@pytest.mark.asyncio
async def test_matching_archive_still_rejects_conflicting_subtask_id():
    archive = SimpleNamespace(
        id=10,
        filename="Calibration Cube.gcode.3mf",
        print_name="Calibration Cube",
        subtask_id="current-run",
    )
    db = AsyncMock()
    db.get.return_value = archive
    item = SimpleNamespace(id=4, archive_id=10)

    assert not await completion_belongs_to_queue_item(
        db,
        item,
        {"subtask_name": "Calibration Cube", "subtask_id": "previous-run"},
        event_archive_id=10,
    )


@pytest.mark.asyncio
async def test_unverifiable_completion_is_not_rejected():
    item = SimpleNamespace(id=4, archive_id=None)
    assert await completion_belongs_to_queue_item(AsyncMock(), item, {}, event_archive_id=None)


@pytest.mark.asyncio
async def test_foreign_completion_does_not_mutate_printing_item():
    item = SimpleNamespace(
        id=4,
        printer_id=3,
        archive_id=10,
        library_file_id=None,
        status="printing",
        completed_at=None,
        error_message=None,
        auto_off_after=False,
    )
    result = MagicMock()
    result.scalars.return_value.all.return_value = [item]
    db = AsyncMock()
    db.execute.return_value = result

    updated = await update_queue_status_for_completion(
        db,
        printer_id=3,
        data={"status": "completed", "subtask_name": "Another Print"},
        event_archive_id=11,
        failure_summary="",
        bump_usage=AsyncMock(),
    )

    assert updated is None
    assert item.status == "printing"
    db.commit.assert_not_awaited()


@pytest.mark.parametrize(
    ("state", "expected"),
    [("FINISH", "completed"), ("FAILED", "failed"), ("IDLE", None), ("RUNNING", None)],
)
def test_terminal_queue_status(state, expected):
    assert terminal_queue_status(SimpleNamespace(state=state, connected=True)) == expected
    assert terminal_queue_status(SimpleNamespace(state=state, connected=False)) is None


def _minutes_ago(minutes: int) -> datetime:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).replace(tzinfo=None)


async def _stranded_scenario(
    db_session, printer, *, filename, previous_filename=None, previous_shares_file=False, started_minutes_ago=10
):
    """A printing row whose start command never reached the printer.

    The earlier job on the same printer lets a test decide whether the printer's
    reported name can still be told apart from the stranded job's file.
    """
    library_file = LibraryFile(filename=filename, file_path=filename, file_type="3mf", file_size=1)
    db_session.add(library_file)
    await db_session.flush()
    previous_file = library_file if previous_shares_file else None
    if previous_file is None and previous_filename is not None:
        previous_file = LibraryFile(
            filename=previous_filename, file_path=previous_filename, file_type="3mf", file_size=1
        )
        db_session.add(previous_file)
        await db_session.flush()
    if previous_file is not None:
        db_session.add(
            PrintQueueItem(
                library_file_id=previous_file.id,
                printer_id=printer.id,
                status="completed",
                started_at=_minutes_ago(120),
                completed_at=_minutes_ago(110),
            )
        )
    item = PrintQueueItem(
        library_file_id=library_file.id,
        printer_id=printer.id,
        status="printing",
        started_at=_minutes_ago(started_minutes_ago),
    )
    db_session.add(item)
    await db_session.commit()
    return item, library_file


def _settled_recovery(test_engine, printer_id, state, *, already_waited=True):
    """A recovery that opens its own sessions, as the scheduler loop does."""
    clock = [1000.0]
    plate_clear_setter = MagicMock()
    recovery = StrandedPrintRecovery(
        session_factory=async_sessionmaker(test_engine, expire_on_commit=False),
        status_getter=lambda _printer_id: state,
        monotonic=lambda: clock[0],
        plate_clear_setter=plate_clear_setter,
    )
    if already_waited:
        # The printer has been sitting in this state longer than the grace.
        recovery._terminal_since[printer_id] = clock[0] - STRANDED_PRINTING_GRACE_SECONDS - 1
    return recovery, plate_clear_setter, clock


async def _busy_printers(db_session):
    from backend.app.services.print_scheduler import PrintScheduler

    return await PrintScheduler()._busy_printers_for_pass(db_session)


@pytest.mark.asyncio
async def test_stranded_printing_item_closes_after_grace_period(db_session, test_engine, printer_factory):
    printer = await printer_factory()
    item, library_file = await _stranded_scenario(
        db_session, printer, filename="Robot Arm.3mf", previous_filename="Old Part.3mf"
    )
    state = SimpleNamespace(connected=True, state="FINISH", subtask_name="Robot_Arm", gcode_file="/cache/Robot Arm.3mf")
    recovery, plate_clear_setter, clock = _settled_recovery(test_engine, printer.id, state, already_waited=False)

    await recovery.tick()
    await db_session.refresh(item)
    assert item.status == "printing"
    clock[0] += STRANDED_PRINTING_GRACE_SECONDS + 1
    await recovery.tick()

    await db_session.refresh(item)
    await db_session.refresh(library_file)
    assert item.status == "completed"
    assert library_file.print_count == 1
    plate_clear_setter.assert_called_once_with(printer.id, True)


@pytest.mark.parametrize("printer_state", ["FINISH", "FAILED", "IDLE"])
@pytest.mark.asyncio
async def test_lost_start_on_a_settled_printer_fails_the_row(db_session, test_engine, printer_factory, printer_state):
    """The printer still shows the job before, so this start never arrived."""
    printer = await printer_factory()
    item, library_file = await _stranded_scenario(
        db_session, printer, filename="Robot Arm.3mf", previous_filename="Old Part.3mf"
    )
    state = SimpleNamespace(connected=True, state=printer_state, subtask_name="Old_Part", gcode_file="/cache/Old.3mf")
    recovery, plate_clear_setter, _clock = _settled_recovery(test_engine, printer.id, state)

    await recovery.tick()

    await db_session.refresh(item)
    await db_session.refresh(library_file)
    assert item.status == "failed"
    assert item.error_message == STRANDED_START_LOST_MESSAGE
    assert item.completed_at is not None
    assert library_file.print_count == 0
    plate_clear_setter.assert_called_once_with(printer.id, True)
    assert printer.id not in await _busy_printers(db_session)


@pytest.mark.asyncio
async def test_an_open_run_of_this_job_proves_the_print_ran(db_session, test_engine, printer_factory):
    """A print that finished during the outage still completes, even on a reprint."""
    printer = await printer_factory()
    item, library_file = await _stranded_scenario(
        db_session, printer, filename="Robot Arm.3mf", previous_filename="Robot Arm.3mf"
    )
    db_session.add(
        PrintLogEntry(printer_id=printer.id, queue_item_id=item.id, status=RUN_OPEN, started_at=_minutes_ago(9))
    )
    await db_session.commit()
    state = SimpleNamespace(connected=True, state="FINISH", subtask_name="Robot_Arm")
    recovery, _plate_clear_setter, _clock = _settled_recovery(test_engine, printer.id, state)

    await recovery.tick()

    await db_session.refresh(item)
    await db_session.refresh(library_file)
    assert item.status == "completed"
    assert library_file.print_count == 1
    assert item.error_message is None


@pytest.mark.asyncio
async def test_a_persisted_print_session_proves_the_print_started(db_session, test_engine, printer_factory):
    printer = await printer_factory()
    item, library_file = await _stranded_scenario(
        db_session, printer, filename="Robot Arm.3mf", previous_shares_file=True
    )
    db_session.add(ActivePrintSession(printer_id=printer.id, print_name="Robot_Arm", started_at=_minutes_ago(9)))
    await db_session.commit()
    state = SimpleNamespace(connected=True, state="FINISH", subtask_name="Robot_Arm")
    recovery, _plate_clear_setter, _clock = _settled_recovery(test_engine, printer.id, state)

    await recovery.tick()

    await db_session.refresh(item)
    await db_session.refresh(library_file)
    assert item.status == "completed"
    assert library_file.print_count == 1


@pytest.mark.asyncio
async def test_a_start_younger_than_the_grace_is_left_alone(db_session, test_engine, printer_factory):
    """A start published moments ago may still be on its way to the printer."""
    printer = await printer_factory()
    item, _library_file = await _stranded_scenario(
        db_session, printer, filename="Robot Arm.3mf", previous_filename="Old Part.3mf", started_minutes_ago=1
    )
    state = SimpleNamespace(connected=True, state="FINISH", subtask_name="Old_Part")
    recovery, _plate_clear_setter, _clock = _settled_recovery(test_engine, printer.id, state)

    await recovery.tick()

    await db_session.refresh(item)
    assert item.status == "printing"


@pytest.mark.asyncio
async def test_a_name_that_also_fits_the_previous_same_file_job_is_ambiguous(db_session, test_engine, printer_factory):
    """A reprint of the same file may have run entirely during the outage.

    The printer's name then fits both jobs, so the row is closed without an
    outcome and without claiming that the start never reached the printer.
    """
    printer = await printer_factory()
    item, library_file = await _stranded_scenario(
        db_session, printer, filename="Robot Arm.3mf", previous_shares_file=True
    )
    state = SimpleNamespace(connected=True, state="FINISH", subtask_name="Robot_Arm")
    recovery, plate_clear_setter, _clock = _settled_recovery(test_engine, printer.id, state)

    with patch(
        "backend.app.services.print_completion_identity._notify_lost_start", new=AsyncMock()
    ) as notify_lost_start:
        await recovery.tick()

    await db_session.refresh(item)
    await db_session.refresh(library_file)
    assert item.status == "outcome_unknown"
    assert item.error_message is None
    assert item.completed_at is None
    assert library_file.print_count == 0
    plate_clear_setter.assert_called_once_with(printer.id, True)
    notify_lost_start.assert_not_awaited()


@pytest.mark.asyncio
async def test_idle_after_a_start_closes_the_row_without_an_outcome(db_session, test_engine, printer_factory):
    printer = await printer_factory()
    item, library_file = await _stranded_scenario(db_session, printer, filename="Robot Arm.3mf")
    db_session.add(
        PrintLogEntry(printer_id=printer.id, queue_item_id=item.id, status=RUN_OPEN, started_at=_minutes_ago(9))
    )
    await db_session.commit()
    state = SimpleNamespace(connected=True, state="IDLE")
    recovery, plate_clear_setter, _clock = _settled_recovery(test_engine, printer.id, state)

    await recovery.tick()

    await db_session.refresh(item)
    await db_session.refresh(library_file)
    assert item.status == "outcome_unknown"
    assert item.completed_at is None
    assert library_file.print_count == 0
    plate_clear_setter.assert_called_once_with(printer.id, True)
    assert printer.id not in await _busy_printers(db_session)


@pytest.mark.asyncio
async def test_a_disconnect_resets_the_grace(db_session, test_engine, printer_factory):
    printer = await printer_factory()
    item, _library_file = await _stranded_scenario(
        db_session, printer, filename="Robot Arm.3mf", previous_filename="Old Part.3mf"
    )
    state = SimpleNamespace(connected=False, state="FINISH", subtask_name="Old_Part")
    recovery, _plate_clear_setter, clock = _settled_recovery(test_engine, printer.id, state, already_waited=False)

    await recovery.tick()
    state.connected = True
    await recovery.tick()
    clock[0] += STRANDED_PRINTING_GRACE_SECONDS - 1
    await recovery.tick()

    await db_session.refresh(item)
    assert item.status == "printing"
    clock[0] += 2
    await recovery.tick()
    await db_session.refresh(item)
    assert item.status == "failed"


@pytest.mark.asyncio
async def test_busy_printer_resets_recovery_clock():
    item = SimpleNamespace(id=7, printer_id=3, status="printing", completed_at=None)
    result = MagicMock()
    result.scalars.return_value.all.return_value = [item]
    db = AsyncMock()
    db.execute.return_value = result
    db.__aenter__.return_value = db
    state = SimpleNamespace(state="FINISH", connected=True)
    clock = [10.0]
    recovery = StrandedPrintRecovery(
        session_factory=lambda: db,
        status_getter=lambda _printer_id: state,
        monotonic=lambda: clock[0],
    )

    await recovery.tick()
    clock[0] += STRANDED_PRINTING_GRACE_SECONDS + 1
    state.state = "RUNNING"
    await recovery.tick()
    state.state = "FINISH"
    await recovery.tick()

    assert item.status == "printing"


@pytest.mark.asyncio
async def test_scheduler_loop_runs_stranded_recovery():
    from backend.app.services.print_scheduler import PrintScheduler

    scheduler = PrintScheduler()
    scheduler._stranded_print_recovery.tick = AsyncMock()

    async def stop_after_one_pass():
        scheduler._running = False
        return False

    scheduler.check_queue = AsyncMock(side_effect=stop_after_one_pass)
    with (
        patch("backend.app.services.print_scheduler.clear_stale_dispatch_claims", new=AsyncMock()),
        patch("backend.app.services.print_scheduler.scheduled_drying.tick", new=AsyncMock()) as drying_tick,
        patch("backend.app.services.print_scheduler.asyncio.sleep", new=AsyncMock()),
    ):
        await scheduler.run()

    scheduler._stranded_print_recovery.tick.assert_awaited_once()
    drying_tick.assert_awaited_once()
    scheduler.check_queue.assert_awaited_once()


@pytest.mark.parametrize(
    ("expected", "observed"),
    [("Part ", "Part_"), (" Part ", "_Part_"), ("Part_name_remaining", "Part_...")],
)
def test_printer_name_edge_underscores_match(expected, observed):
    assert subtask_names_match(expected, observed)
    assert subtask_names_match(observed, expected)


@pytest.mark.parametrize("observed", ["...", "_...", "___..."])
def test_truncated_name_without_a_prefix_matches_no_file(observed):
    assert not subtask_names_match("Part_name", observed)
