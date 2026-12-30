"""A spool's own preset the printer refused or never confirmed is sent once more (#743).

A printer can answer the preset PrintOps sends for a spool with an error right
after it read the tag or reloaded the slot, and then keep reporting the tag's
profile. The 30 s read-back reports the slot as unconfirmed, and before this
change nothing repeated the send, so the slot kept the stock profile until the
user assigned the spool by hand again. The read-back callback now repeats the
recorded send exactly once: not after a confirmation, not when another filament
was picked for the slot since, not on a slot feeding a running print and never
without the printer reporting the slot right now.

The tests drive the real read-back (``check_assignment_push`` and the timeout)
and the manager's callback, so the events under test carry what production
carries: the send's token and the slot's live report.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from backend.app import main
from backend.app.services import assignment_verification, slot_preset_retry
from backend.app.services.assignment_verification import (
    AssignmentVerificationMixin,
    register_sent_assignment,
)
from backend.app.services.bambu_mqtt import BambuMQTTClient
from backend.app.services.printer_manager import PrinterManager

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

PRINTER = 3
AMS_ID = 0
TRAY_ID = 1
TAG_IDX = "GFA01"  # the profile the tag set at the load
OWN_IDX = "SUN20011"  # the spool's own preset, as the cloud resolves it
OTHER_IDX = "P4D64437"  # a filament picked for the slot by hand
COLOR = "008800FF"
TIMEOUT = AssignmentVerificationMixin.ASSIGNMENT_VERIFY_TIMEOUT

COMMAND = {
    "ams_id": AMS_ID,
    "tray_id": TRAY_ID,
    "tray_info_idx": OWN_IDX,
    "tray_type": "PLA",
    "tray_sub_brands": "PLA Matte",
    "tray_color": COLOR,
    "nozzle_temp_min": 190,
    "nozzle_temp_max": 230,
    "setting_id": "GFSA01_01",
}
CALI = {
    "ams_id": AMS_ID,
    "tray_id": TRAY_ID,
    "cali_idx": 4,
    "filament_id": OWN_IDX,
    "nozzle_diameter": "0.4",
}


class _Clock:
    """A frozen clock for the two modules that time the read-back and the retry."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def _bookkeeping():
    """Fresh records and a clock the test moves past the 30 s read-back."""
    clock = _Clock()
    proxy = SimpleNamespace(monotonic=clock.monotonic)
    slot_preset_retry.reset()
    with (
        patch.object(assignment_verification, "time", proxy),
        patch.object(slot_preset_retry, "time", proxy),
    ):
        yield clock
    slot_preset_retry.reset()


def _raw(*, preset=TAG_IDX, with_tray=True) -> dict:
    tray = {
        "id": str(TRAY_ID),
        "tray_type": "PLA",
        "tray_info_idx": preset,
        "tray_color": COLOR,
        "cali_idx": 4,
        "state": 11,
    }
    return {"ams": [{"id": str(AMS_ID), "tray": [tray] if with_tray else []}]}


def _client(*, preset=TAG_IDX, with_tray=True) -> BambuMQTTClient:
    """A real client (its state and read-back) whose MQTT side is recorded instead of published."""
    client = BambuMQTTClient("192.0.2.1", "TEST", "dummy")
    client.state.raw_data = _raw(preset=preset, with_tray=with_tray)
    client.state.state = "IDLE"
    client.ams_set_filament_setting = MagicMock(return_value=True)
    client.extrusion_cali_sel = MagicMock(return_value=True)
    client.request_status_update = MagicMock(return_value=True)
    return client


def _sent(client, *, baseline=TAG_IDX, preset=OWN_IDX) -> BambuMQTTClient:
    """What an assign route does: send the spool's preset, then start the read-back."""
    client.ams_set_filament_setting(**COMMAND)
    client.extrusion_cali_sel(**CALI)
    register_sent_assignment(
        client,
        client.state,
        AMS_ID,
        TRAY_ID,
        preset,
        COLOR,
        4,
        printer_id=PRINTER,
        command=COMMAND,
        calibration=CALI,
    )
    return client


def _resolved(client) -> list[tuple]:
    """Let the real read-back run on the client's current telemetry; the events its callback sees."""
    events: list[tuple] = []
    client.on_assignment_verified = lambda ams, tray, verified, detail: events.append((ams, tray, verified, detail))
    client.check_assignment_push({"command": "push_status", "ams": {}})
    return events


async def _delivered(client, events, *, feeds_print=False) -> None:
    """Hand the events to the app callback, as the manager does after the MQTT thread returned."""
    manager = MagicMock()
    manager.get_client.return_value = client
    manager.get_status.return_value = client.state
    manager.get_printer.return_value = SimpleNamespace(name="P3C")
    with (
        patch.object(main, "printer_manager", manager),
        patch("backend.app.services.printer_manager.printer_manager", manager),
        patch("backend.app.services.printer_manager.slot_feeds_print", return_value=feeds_print),
        patch.object(main, "ws_manager", MagicMock(broadcast=AsyncMock())),
    ):
        for event in events:
            await main.on_assignment_verified(PRINTER, *event)


async def _timed_out(client, clock, *, feeds_print=False) -> list[tuple]:
    """The 30 s read-back of the pending assignment, delivered to the app callback."""
    clock.advance(TIMEOUT + 1)
    events = _resolved(client)
    assert events, "the read-back did not resolve"
    assert events[-1][2] is False, "the read-back reported a confirmation"
    await _delivered(client, events, feeds_print=feeds_print)
    return events


class TestConfirmedReadBack:
    async def test_a_confirmed_preset_is_not_sent_again(self, _bookkeeping):
        client = _sent(_client())
        client.state.raw_data = _raw(preset=OWN_IDX)

        events = _resolved(client)
        assert events[-1][2] is True
        await _delivered(client, events)

        assert client.ams_set_filament_setting.call_count == 1
        assert slot_preset_retry.current_token(PRINTER, AMS_ID, TRAY_ID) is None

    async def test_a_late_confirmation_of_the_previous_send_keeps_the_new_one(self, _bookkeeping):
        client = _sent(_client())
        client.state.raw_data = _raw(preset=OWN_IDX)
        old_events = _resolved(client)

        # A new assignment for the same slot was sent before the old callback ran.
        client.state.raw_data = _raw(preset=TAG_IDX)
        _sent(client)
        token = slot_preset_retry.current_token(PRINTER, AMS_ID, TRAY_ID)

        await _delivered(client, old_events)

        assert slot_preset_retry.current_token(PRINTER, AMS_ID, TRAY_ID) == token


class TestUnconfirmedReadBack:
    async def test_a_refused_preset_is_sent_once_more(self, _bookkeeping):
        client = _sent(_client())

        await _timed_out(client, _bookkeeping)

        assert client.ams_set_filament_setting.call_args_list == [call(**COMMAND), call(**COMMAND)]
        assert client.extrusion_cali_sel.call_args_list == [call(**CALI), call(**CALI)]
        assert client.request_status_update.call_count == 2
        # The repeated send is watched too, under the same token.
        token = slot_preset_retry.current_token(PRINTER, AMS_ID, TRAY_ID)
        assert client._pending_assignments[(AMS_ID, TRAY_ID)]["token"] == token

    async def test_a_second_refusal_is_not_sent_again(self, _bookkeeping):
        client = _sent(_client())
        await _timed_out(client, _bookkeeping)

        client.ams_set_filament_setting.reset_mock()
        client.register_assignment_verification(AMS_ID, TRAY_ID, OWN_IDX, COLOR, 4)
        await _timed_out(client, _bookkeeping)

        assert not client.ams_set_filament_setting.called

    async def test_a_filament_picked_for_the_slot_since_stays(self, _bookkeeping):
        client = _sent(_client())
        client.state.raw_data = _raw(preset=OTHER_IDX)

        await _timed_out(client, _bookkeeping)

        assert client.ams_set_filament_setting.call_count == 1
        # Nothing was reported for the preset, so the record is not spent either.
        assert slot_preset_retry.current_token(PRINTER, AMS_ID, TRAY_ID) is not None

    async def test_a_slot_that_caught_up_before_the_callback_is_not_sent_again(self, _bookkeeping):
        """The timeout event is older than the report the callback reads."""
        client = _sent(_client())
        _bookkeeping.advance(TIMEOUT + 1)
        events = _resolved(client)
        client.state.raw_data = _raw(preset=OWN_IDX)

        await _delivered(client, events)

        assert client.ams_set_filament_setting.call_count == 1

    async def test_not_on_a_slot_feeding_a_running_print(self, _bookkeeping):
        client = _sent(_client())
        client.state.state = "RUNNING"

        await _timed_out(client, _bookkeeping, feeds_print=True)
        assert client.ams_set_filament_setting.call_count == 1

        # The refusal is not used up: the record still allows its one repeat.
        assert (
            slot_preset_retry.claim_retry(
                PRINTER,
                AMS_ID,
                TRAY_ID,
                expected_idx=OWN_IDX,
                actual_idx=TAG_IDX,
                token=slot_preset_retry.current_token(PRINTER, AMS_ID, TRAY_ID),
            )
            is not None
        )

    async def test_another_assignments_read_back_is_not_ours(self, _bookkeeping):
        """A read-back that does not name the recorded send must not repeat it."""
        client = _sent(_client())
        client.register_assignment_verification(AMS_ID, TRAY_ID, "GFL99", COLOR, None)

        await _timed_out(client, _bookkeeping)

        assert client.ams_set_filament_setting.call_count == 1

    async def test_a_send_without_a_record_is_not_repeated(self, _bookkeeping):
        client = _client()
        register_sent_assignment(client, client.state, AMS_ID, TRAY_ID, OWN_IDX, COLOR, 4)

        await _timed_out(client, _bookkeeping)

        assert not client.ams_set_filament_setting.called


class TestNoProofOfTheCurrentSlot:
    """Without a report of the slot right now the send must not be repeated."""

    async def test_a_removed_tray_is_not_sent_again(self, _bookkeeping):
        client = _sent(_client())
        client.state.raw_data = _raw(with_tray=False)

        events = await _timed_out(client, _bookkeeping)

        assert events[-1][3]["actual_tray_info_idx"] == ""
        assert events[-1][3]["saw_tray"] is False
        assert client.ams_set_filament_setting.call_count == 1
        assert slot_preset_retry.current_token(PRINTER, AMS_ID, TRAY_ID) is not None

    async def test_a_tray_without_a_filament_id_is_not_sent_again(self, _bookkeeping):
        client = _sent(_client())
        client.state.raw_data = _raw(preset="")

        events = await _timed_out(client, _bookkeeping)

        assert events[-1][3]["actual_tray_info_idx"] == ""
        assert client.ams_set_filament_setting.call_count == 1

    async def test_a_slot_reported_by_a_stale_push_is_not_trusted(self, _bookkeeping):
        """The timeout's ``last seen`` value is not the slot's current filament."""
        client = _sent(_client())
        client.state.raw_data = _raw(preset=TAG_IDX)
        _bookkeeping.advance(TIMEOUT + 1)
        events = _resolved(client)
        assert events[-1][3]["actual_tray_info_idx"] == TAG_IDX
        client.state.raw_data = _raw(preset=OTHER_IDX)

        await _delivered(client, events)

        assert client.ams_set_filament_setting.call_count == 1


class TestStaleReadBack:
    async def test_a_late_read_back_of_the_previous_send_does_not_act_on_the_new_one(self, _bookkeeping):
        client = _sent(_client())
        _bookkeeping.advance(TIMEOUT + 1)
        old_events = _resolved(client)

        # A second assignment to the same slot, sent before the old callback ran.
        _sent(client)
        new_token = slot_preset_retry.current_token(PRINTER, AMS_ID, TRAY_ID)

        await _delivered(client, old_events)

        assert client.ams_set_filament_setting.call_count == 2
        assert slot_preset_retry.current_token(PRINTER, AMS_ID, TRAY_ID) == new_token
        # The new send still gets its own refusal repeated.
        assert (
            slot_preset_retry.claim_retry(
                PRINTER, AMS_ID, TRAY_ID, expected_idx=OWN_IDX, actual_idx=TAG_IDX, token=new_token
            )
            is not None
        )

    async def test_a_read_back_after_a_reconnect_does_not_repeat_the_send(self, _bookkeeping):
        client = _sent(_client())
        client.on_slot_bookkeeping_reset = lambda: slot_preset_retry.forget_printer(PRINTER)
        _bookkeeping.advance(TIMEOUT + 1)
        old_events = _resolved(client)

        client._reset_slot_bookkeeping()

        assert client._pending_assignments == {}
        assert slot_preset_retry.current_token(PRINTER, AMS_ID, TRAY_ID) is None
        await _delivered(client, old_events)
        assert client.ams_set_filament_setting.call_count == 1


class TestNeverRaises:
    """``handle_read_back`` promises not to raise: the callback runs on the app's async bridge."""

    async def test_a_failing_status_lookup_is_contained(self):
        client = _client()
        manager = MagicMock()
        manager.get_client.return_value = client
        manager.get_status.side_effect = RuntimeError("status lookup failed")
        with patch("backend.app.services.printer_manager.printer_manager", manager):
            assert (
                await slot_preset_retry.handle_read_back(
                    PRINTER, AMS_ID, TRAY_ID, False, {"expected_tray_info_idx": OWN_IDX, "token": 1}
                )
                is False
            )

    async def test_a_failing_client_lookup_is_contained(self):
        manager = MagicMock()
        manager.get_client.side_effect = RuntimeError("no client")
        with patch("backend.app.services.printer_manager.printer_manager", manager):
            assert (
                await slot_preset_retry.handle_read_back(
                    PRINTER, AMS_ID, TRAY_ID, True, {"tray_info_idx": OWN_IDX, "token": 1}
                )
                is False
            )

    async def test_a_failing_send_is_contained(self, _bookkeeping):
        client = _sent(_client())
        client.ams_set_filament_setting.side_effect = RuntimeError("publish failed")
        _bookkeeping.advance(TIMEOUT + 1)
        manager = MagicMock()
        manager.get_client.return_value = client
        manager.get_status.return_value = client.state
        with (
            patch("backend.app.services.printer_manager.printer_manager", manager),
            patch("backend.app.services.printer_manager.slot_feeds_print", return_value=False),
        ):
            assert (
                await slot_preset_retry.handle_read_back(
                    PRINTER, AMS_ID, TRAY_ID, False, {"expected_tray_info_idx": OWN_IDX, "token": 1}
                )
                is False
            )


async def test_the_manager_forgets_a_printers_sends_when_its_client_reconnects():
    manager = PrinterManager()
    printer = MagicMock(id=7, ip_address="192.0.2.1", serial_number="TEST", access_code="dummy", model="X1C")
    with (
        patch("backend.app.services.printer_manager.BambuMQTTClient") as factory,
        patch("backend.app.services.printer_manager.asyncio.sleep", AsyncMock()),
        patch.object(manager, "_schedule_async"),
    ):
        factory.return_value.state.connected = True
        await manager.connect_printer(printer)
        on_reconnect = factory.return_value.on_slot_bookkeeping_reset

    assert on_reconnect is not None
    slot_preset_retry.note_preset_sent(
        printer_id=7, ams_id=AMS_ID, tray_id=TRAY_ID, preset_idx=OWN_IDX, command=COMMAND, baseline_idx=TAG_IDX
    )
    slot_preset_retry.note_preset_sent(
        printer_id=8, ams_id=AMS_ID, tray_id=TRAY_ID, preset_idx=OWN_IDX, command=COMMAND, baseline_idx=TAG_IDX
    )
    on_reconnect()

    assert slot_preset_retry.current_token(7, AMS_ID, TRAY_ID) is None
    # Another printer's records stay.
    assert slot_preset_retry.current_token(8, AMS_ID, TRAY_ID) is not None
