"""A spool's own preset the printer refused or never confirmed is sent once more (#743).

A printer can answer the preset PrintOps sends for a spool with an error right
after it read the tag or reloaded the slot, and then keep reporting the tag's
profile. The 30 s read-back reports the slot as unconfirmed, and before this
change nothing repeated the send, so the slot kept the stock profile until the
user assigned the spool by hand again. The read-back callback now repeats the
recorded send exactly once: not after a confirmation, not when another filament
was picked for the slot since and not on a slot feeding a running print.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from backend.app import main
from backend.app.services import slot_preset_retry
from backend.app.services.assignment_verification import register_sent_assignment

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

PRINTER = 3
AMS_ID = 0
TRAY_ID = 1
TAG_IDX = "GFA01"  # the profile the tag set at the load
OWN_IDX = "SUN20011"  # the spool's own preset, as the cloud resolves it
COLOR = "008800FF"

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


@pytest.fixture(autouse=True)
def _fresh_bookkeeping():
    slot_preset_retry.reset()
    yield
    slot_preset_retry.reset()


def _status(*, preset=TAG_IDX, gcode_state="IDLE"):
    tray = {"id": str(TRAY_ID), "tray_type": "PLA", "tray_info_idx": preset, "tray_color": COLOR, "state": 11}
    return SimpleNamespace(
        state=gcode_state,
        raw_data={"ams": [{"id": str(AMS_ID), "tray": [tray]}]},
        tray_now=None,
        extruder_slots=None,
        h2d_extruder_snow=None,
    )


def _client():
    client = MagicMock()
    client.ams_set_filament_setting.return_value = True
    client.extrusion_cali_sel.return_value = True
    client.extrusion_cali_set.return_value = True
    client.request_status_update.return_value = True
    return client


def _sent(client, *, baseline=TAG_IDX):
    """What an assign does: send the spool's preset, then start the read-back."""
    client.ams_set_filament_setting(**COMMAND)
    client.extrusion_cali_sel(**CALI)
    register_sent_assignment(
        client,
        _status(preset=baseline),
        AMS_ID,
        TRAY_ID,
        OWN_IDX,
        COLOR,
        4,
        printer_id=PRINTER,
        command=COMMAND,
        calibration=CALI,
    )
    return client


def _not_confirmed(actual: str | None = TAG_IDX, expected: str = OWN_IDX) -> dict:
    """The read-back timing out, as ``_check_assignment_verifications`` reports it."""
    return {"expected_tray_info_idx": expected, "actual_tray_info_idx": actual, "saw_tray": True}


async def _read_back(client, verified: bool, detail: dict, *, gcode_state="IDLE", feeds_print=False):
    manager = MagicMock()
    manager.get_client.return_value = client
    manager.get_status.return_value = _status(gcode_state=gcode_state)
    manager.get_printer.return_value = SimpleNamespace(name="P3C")
    with (
        patch.object(main, "printer_manager", manager),
        patch("backend.app.services.printer_manager.printer_manager", manager),
        patch("backend.app.services.printer_manager.slot_feeds_print", return_value=feeds_print),
        patch.object(main, "ws_manager", MagicMock(broadcast=AsyncMock())),
    ):
        await main.on_assignment_verified(PRINTER, AMS_ID, TRAY_ID, verified, detail)


class TestUnconfirmedReadBack:
    async def test_a_refused_preset_is_sent_once_more(self):
        client = _sent(_client())

        await _read_back(client, False, _not_confirmed())

        assert client.ams_set_filament_setting.call_args_list == [call(**COMMAND), call(**COMMAND)]
        assert client.extrusion_cali_sel.call_args_list == [call(**CALI), call(**CALI)]
        # The repeated send is watched too, so its answer is taken either way.
        assert client.register_assignment_verification.call_args_list[-1] == call(
            ams_id=AMS_ID, tray_id=TRAY_ID, tray_info_idx=OWN_IDX, tray_color=COLOR, cali_idx=4
        )
        assert client.request_status_update.call_args_list[-1] == call()

    async def test_a_second_refusal_is_not_sent_again(self):
        client = _sent(_client())
        await _read_back(client, False, _not_confirmed())

        client.ams_set_filament_setting.reset_mock()
        await _read_back(client, False, _not_confirmed())

        assert not client.ams_set_filament_setting.called

    async def test_a_slot_reporting_the_sent_preset_is_not_sent_again(self):
        """Only the colour or the K-profile was missed; repeating the preset cannot help."""
        client = _sent(_client())

        await _read_back(client, False, _not_confirmed(actual=OWN_IDX))

        assert client.ams_set_filament_setting.call_count == 1

    async def test_a_filament_picked_for_the_slot_since_stays(self):
        client = _sent(_client())

        await _read_back(client, False, _not_confirmed(actual="P4D64437"))

        assert client.ams_set_filament_setting.call_count == 1

    async def test_not_on_a_slot_feeding_a_running_print(self):
        client = _sent(_client())

        await _read_back(client, False, _not_confirmed(), gcode_state="RUNNING", feeds_print=True)
        assert client.ams_set_filament_setting.call_count == 1

        # The refusal is not used up: an idle read-back repeats the send.
        await _read_back(client, False, _not_confirmed())
        assert client.ams_set_filament_setting.call_count == 2

    async def test_another_assignments_read_back_is_not_ours(self):
        client = _sent(_client())

        await _read_back(client, False, _not_confirmed(expected="GFL99"))

        assert client.ams_set_filament_setting.call_count == 1

    async def test_a_send_without_a_record_is_not_repeated(self):
        client = _client()

        await _read_back(client, False, _not_confirmed())

        assert not client.ams_set_filament_setting.called


class TestConfirmedReadBack:
    async def test_a_confirmed_preset_is_not_sent_again(self):
        client = _sent(_client())

        await _read_back(client, True, {"tray_info_idx": OWN_IDX, "kprofile_applied": True})

        assert client.ams_set_filament_setting.call_count == 1
        assert slot_preset_retry.claim_retry(PRINTER, AMS_ID, TRAY_ID, expected_idx=OWN_IDX, actual_idx=TAG_IDX) is None

    async def test_a_late_failure_after_a_confirmation_does_not_repeat(self):
        client = _sent(_client())
        await _read_back(client, True, {"tray_info_idx": OWN_IDX, "kprofile_applied": True})

        await _read_back(client, False, _not_confirmed())

        assert client.ams_set_filament_setting.call_count == 1
