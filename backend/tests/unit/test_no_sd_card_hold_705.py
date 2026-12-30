"""A printer that says its card slot is empty gets no jobs (#3993, adapted for #705).

A P1S without its card refused every upload with 550, an H2D with 553, and the
queue kept sending jobs that then failed once their retries were spent. Such a
printer is now left out of dispatch: a model job goes to another printer of its
model and says "No SD card: <printer>" when none is free, a job pinned to it
waits with the same words, it is never preheated, and a refused upload names
the card instead of the path.

"Empty" means the printer said so: `sdcard=False` is also the default of a
state that never reported the slot, and the A1 and A1 mini have none.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import backend.app.models  # noqa: F401 - populate Base.metadata
from backend.app.core.database import Base
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.services.bambu_ftp import FtpFailure, FtpFailureKind, describe_upload_failure
from backend.app.services.bambu_state import PrinterState
from backend.app.services.print_scheduler import NO_SD_CARD_HOLD_PREFIX, PrintScheduler
from backend.app.utils.printer_models import reports_no_card
from backend.tests._fixtures.sqlite_schema import create_schema


def _state(*, sdcard: bool = False, reported: bool = True) -> PrinterState:
    state = PrinterState()
    state.sdcard = sdcard
    state.sdcard_reported = reported
    return state


class TestReportsNoCard:
    def test_a_printer_that_reports_an_empty_slot_counts(self):
        assert reports_no_card(_state(), "X1C") is True

    def test_a_printer_with_a_card_does_not(self):
        assert reports_no_card(_state(sdcard=True), "X1C") is False

    def test_a_printer_that_said_nothing_about_its_slot_does_not(self):
        # The default sdcard=False means "not reported", not "no card".
        assert reports_no_card(_state(reported=False), "X1C") is False

    def test_the_report_decides_not_the_model(self):
        # An H2D without its card refused uploads with 553 although it keeps
        # jobs internally too, so an empty-slot report counts on every model.
        for model in ("P2S", "H2D", "H3C", "N10"):
            assert reports_no_card(_state(), model) is True

    def test_an_unknown_model_keeps_the_slot_reading(self):
        assert reports_no_card(_state(), None) is True

    def test_no_state_at_all_does_not_count(self):
        assert reports_no_card(None, "X1C") is False


class TestDescribeUploadFailure:
    def test_a_refused_upload_on_a_card_less_printer_names_the_card(self):
        for kind in (FtpFailureKind.NOT_FOUND, FtpFailureKind.STORAGE):
            message = describe_upload_failure(FtpFailure(kind, "550"), no_card=True)
            assert "reports no SD card" in message
            assert "550" not in message

    def test_a_network_failure_stays_what_it_is(self):
        # The card cannot explain a TLS handshake that never reached the filesystem.
        message = describe_upload_failure(FtpFailure(FtpFailureKind.NETWORK, "unreachable"), no_card=True)
        assert "no SD card" not in message

    def test_the_message_is_unchanged_when_the_card_is_not_in_question(self):
        message = describe_upload_failure(FtpFailure(FtpFailureKind.NOT_FOUND, "550"))
        assert "no SD card" not in message
        assert "rejected the upload path" in message


async def _db(models: dict[int, str]):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(create_schema)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    async with session_maker() as db:
        db.add_all(
            [
                Printer(
                    id=pid,
                    name=f"{model}-{pid}",
                    serial_number=f"SN000{pid}",
                    ip_address=f"192.0.2.{pid}",
                    access_code="x",
                    model=model,
                    is_active=True,
                )
                for pid, model in models.items()
            ]
        )
        await db.commit()
    return engine, SimpleNamespace(session_maker=session_maker)


@pytest.fixture
async def three_x1cs():
    engine, ctx = await _db({1: "X1C", 2: "X1C", 3: "X1C"})
    try:
        yield ctx
    finally:
        await engine.dispose()


def _statuses(no_card: set[int], *, report: set[int] | None = None):
    """A get_status replacement: printers in ``no_card`` report an empty slot."""
    reported = set(no_card) if report is None else set(report)

    def status(pid):
        return _state(sdcard=pid not in no_card, reported=pid in reported)

    return status


async def _find(ctx, scheduler, statuses, exclude=frozenset()):
    with (
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch("backend.app.services.print_scheduler.printer_manager.get_status", MagicMock(side_effect=statuses)),
        patch.object(scheduler, "_is_printer_idle", MagicMock(return_value=True)),
    ):
        async with ctx.session_maker() as db:
            return await scheduler._find_idle_printer_for_model(db, "X1C", set(exclude))


@pytest.mark.asyncio
async def test_a_model_job_goes_past_a_printer_without_its_card(three_x1cs):
    printer_id, reason = await _find(three_x1cs, PrintScheduler(), _statuses({1, 2}))
    assert printer_id == 3
    assert reason is None


@pytest.mark.asyncio
async def test_with_every_card_gone_the_job_says_so(three_x1cs):
    printer_id, reason = await _find(three_x1cs, PrintScheduler(), _statuses({1, 2, 3}))
    assert printer_id is None
    assert reason == "No SD card: X1C-1, X1C-2, X1C-3"


@pytest.mark.asyncio
async def test_a_card_less_printer_is_not_reported_as_busy(three_x1cs):
    # "Needs someone at the printer" must reach the user as a notification.
    printer_id, reason = await _find(three_x1cs, PrintScheduler(), _statuses({1, 2, 3}))
    assert printer_id is None
    assert not PrintScheduler._is_busy_only(reason)


@pytest.mark.asyncio
async def test_a_printer_that_never_reported_its_slot_still_takes_work(three_x1cs):
    # `sdcard` stays False for a printer that says nothing; that is not "no card".
    printer_id, _reason = await _find(three_x1cs, PrintScheduler(), _statuses(set(), report=set()))
    assert printer_id == 1


@pytest.mark.asyncio
async def test_a_pinned_job_is_held_with_the_printer_name():
    scheduler = PrintScheduler()
    printer = Printer(id=2, name="Garage", model="X1C", is_active=True)
    with (
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch("backend.app.services.print_scheduler.printer_manager.get_status", MagicMock(return_value=_state())),
    ):
        assert scheduler._no_sd_card_hold_reason(printer) == f"{NO_SD_CARD_HOLD_PREFIX} Garage"


@pytest.mark.asyncio
async def test_a_pinned_job_with_a_card_has_no_hold():
    scheduler = PrintScheduler()
    printer = Printer(id=2, name="Garage", model="X1C", is_active=True)
    with (
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch(
            "backend.app.services.print_scheduler.printer_manager.get_status",
            MagicMock(return_value=_state(sdcard=True)),
        ),
    ):
        assert scheduler._no_sd_card_hold_reason(printer) is None


@pytest.mark.asyncio
async def test_an_offline_printer_is_not_held_for_its_card():
    # It has said nothing since it went away, and "offline" is the reason the user needs.
    scheduler = PrintScheduler()
    printer = Printer(id=2, name="Garage", model="X1C", is_active=True)
    with (
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=False)),
        patch("backend.app.services.print_scheduler.printer_manager.get_status", MagicMock(return_value=_state())),
    ):
        assert scheduler._no_sd_card_hold_reason(printer) is None


@pytest.mark.asyncio
async def test_the_pass_collects_the_connected_card_less_printers(three_x1cs):
    scheduler = PrintScheduler()
    with (
        patch(
            "backend.app.services.print_scheduler.printer_manager.is_connected",
            MagicMock(side_effect=lambda pid: pid != 3),
        ),
        patch(
            "backend.app.services.print_scheduler.printer_manager.get_status",
            MagicMock(side_effect=_statuses({1, 2, 3})),
        ),
    ):
        async with three_x1cs.session_maker() as db:
            no_card = await scheduler._no_card_printer_ids(db)
    assert no_card == {1, 2}


@pytest.mark.asyncio
async def test_keep_warm_skips_a_printer_without_its_card(three_x1cs):
    """It cannot print, so preheating its bed only wastes heat (#3993)."""
    scheduler = PrintScheduler()
    with (
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch(
            "backend.app.services.print_scheduler.printer_manager.get_status",
            MagicMock(side_effect=_statuses({1, 2, 3})),
        ),
        patch.object(scheduler._keep_warm, "refresh", AsyncMock()) as refresh,
    ):
        async with three_x1cs.session_maker() as db:
            await scheduler._refresh_keep_warm(db, [], [], {}, True)
    assert refresh.await_args.kwargs["no_card_ids"] == {1, 2, 3}


@pytest.mark.asyncio
async def test_the_hold_writes_the_reason_and_counts_the_skip(three_x1cs):
    """The same hold runs before a printer is woken and again once it is (#3993)."""
    scheduler = PrintScheduler()
    skip: dict[str, int] = {}
    with (
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch("backend.app.services.print_scheduler.printer_manager.get_status", MagicMock(return_value=_state())),
    ):
        async with three_x1cs.session_maker() as db:
            item = PrintQueueItem(printer_id=2, status="pending", position=1)
            db.add(item)
            await db.commit()
            assert await scheduler._hold_for_no_sd_card(db, item, skip) is True
            await db.commit()

            assert item.waiting_reason == f"{NO_SD_CARD_HOLD_PREFIX} X1C-2"
            assert skip["no_sd_card"] == 1


@pytest.fixture
async def two_x1cs():
    engine, ctx = await _db({1: "X1C", 2: "X1C"})
    try:
        yield ctx
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_forced_colour_on_a_card_less_printer_names_the_card(two_x1cs):
    """The colour is loaded only on the printer without its card (#4039).

    Asking for the colour on the other idle printer would not get the job
    printed: the printer that has it needs someone to insert its card first.
    """
    scheduler = PrintScheduler()
    overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_color_match": True}]

    def missing_colours(pid, _overrides):
        # X1C-1 has the colour but no card; X1C-2 has a card but not the colour.
        return [] if pid == 1 else ["PLA (Red)"]

    with (
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch(
            "backend.app.services.print_scheduler.printer_manager.get_status",
            MagicMock(side_effect=_statuses({1})),
        ),
        patch.object(scheduler, "_is_printer_idle", MagicMock(return_value=True)),
        patch.object(scheduler, "_get_missing_force_color_slots", MagicMock(side_effect=missing_colours)),
    ):
        async with two_x1cs.session_maker() as db:
            printer_id, reason = await scheduler._find_idle_printer_for_model(
                db, "X1C", set(), filament_overrides=overrides
            )

    assert printer_id is None
    assert reason == f"{NO_SD_CARD_HOLD_PREFIX} X1C-1"


@pytest.mark.asyncio
async def test_a_forced_colour_nowhere_loaded_still_names_the_colour(two_x1cs):
    """Without a card-less printer the colour request stays as it was."""
    scheduler = PrintScheduler()
    overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_color_match": True}]

    with (
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch(
            "backend.app.services.print_scheduler.printer_manager.get_status",
            MagicMock(side_effect=_statuses(set())),
        ),
        patch.object(scheduler, "_is_printer_idle", MagicMock(return_value=True)),
        patch.object(scheduler, "_get_missing_force_color_slots", MagicMock(return_value=["PLA (Red)"])),
    ):
        async with two_x1cs.session_maker() as db:
            printer_id, reason = await scheduler._find_idle_printer_for_model(
                db, "X1C", set(), filament_overrides=overrides
            )

    assert printer_id is None
    assert reason == "No matching material/color. Waiting on PLA (Red)"


@pytest.mark.asyncio
async def test_a_forced_colour_nowhere_loaded_with_a_card_less_printer_still_names_the_colour(two_x1cs):
    """A card-less printer without the colour does not suppress the colour request (#736)."""
    scheduler = PrintScheduler()
    overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_color_match": True}]

    with (
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch(
            "backend.app.services.print_scheduler.printer_manager.get_status",
            MagicMock(side_effect=_statuses({1})),
        ),
        patch.object(scheduler, "_is_printer_idle", MagicMock(return_value=True)),
        patch.object(scheduler, "_get_missing_force_color_slots", MagicMock(return_value=["PLA (Red)"])),
    ):
        async with two_x1cs.session_maker() as db:
            printer_id, reason = await scheduler._find_idle_printer_for_model(
                db, "X1C", set(), filament_overrides=overrides
            )

    assert printer_id is None
    assert reason == "No matching material/color. Waiting on PLA (Red)"
