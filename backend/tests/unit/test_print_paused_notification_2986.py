"""Planned pauses use their own opt-in notification instead of printer errors."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app import main
from backend.app.services import notification_pauses
from backend.app.services.bambu_mqtt import HMSError, PrinterState
from backend.app.services.hms_errors import describe_fault


def _print_error(value: int, serial_prefix: str) -> HMSError:
    return HMSError(
        code=f"0x{value & 0xFFFF:x}",
        attr=value,
        module=(value >> 16) >> 8,
        severity=2,
        full_code=f"{value:08X}",
        description=describe_fault(f"{value:08X}", serial_prefix),
    )


class _Session:
    async def __aenter__(self):
        db = MagicMock()
        db.get = AsyncMock(return_value=None)
        return db

    async def __aexit__(self, *exc):
        return False


_printer_ids = iter(range(29860, 29990))


def _status_with(fault: HMSError, state_name="PAUSE", stage=5, connected=True):
    state = PrinterState()
    state.connected = connected
    state.state = state_name
    state.stg_cur = stage
    state.subtask_name = "Wifi_QR_NFC"
    state.hms_errors = [fault]
    error, paused = AsyncMock(), AsyncMock()
    with (
        patch.object(
            main,
            "_take_new_hms_faults_and_save",
            AsyncMock(side_effect=lambda _printer_id, errors, *_args, **_kwargs: errors),
        ),
        patch.object(main, "_capture_snapshot_for_notification", AsyncMock(return_value=None)),
        patch.object(main, "async_session", return_value=_Session()),
        patch.object(main.notification_service, "on_printer_error", error),
        patch.object(main.notification_pauses, "send_print_paused", paused),
        patch.object(main.mqtt_relay, "on_printer_error", AsyncMock()),
        patch.object(main.mqtt_relay, "on_printer_status", AsyncMock()),
        patch.object(main.printer_manager, "get_printer", return_value=None),
        patch.object(main, "printer_state_to_dict", return_value={}),
        patch.object(main.ws_manager, "send_printer_status", AsyncMock()),
    ):
        asyncio.run(main.on_printer_status_change(next(_printer_ids), state))
    return error, paused


@pytest.mark.parametrize(
    ("value", "prefix", "said"),
    [
        (0x03008001, "00M", "pause command added to the printing file"),
        (0x03008013, "31B", "pause command added to the printing file"),
        (0x03008001, "31B", "paused by the user"),
        (0x03008013, "00M", "paused by the user"),
    ],
)
def test_a_pause_is_print_paused_with_bambus_reason(value, prefix, said):
    error, paused = _status_with(_print_error(value, prefix))

    error.assert_not_awaited()
    paused.assert_awaited_once()
    args = paused.await_args.args
    assert args[3] == "Wifi_QR_NFC"
    assert said in args[4]


@pytest.mark.parametrize(
    ("state_name", "stage", "connected"),
    [("RUNNING", 5, True), ("PAUSE", 0, True), ("PAUSE", 255, True), ("PAUSE", 5, False)],
)
def test_a_planned_pause_waits_for_the_pause_state_and_stage(state_name, stage, connected):
    error, paused = _status_with(
        _print_error(0x03008001, "00M"), state_name=state_name, stage=stage, connected=connected
    )

    error.assert_not_awaited()
    paused.assert_not_awaited()


@pytest.mark.parametrize("value", [0x07008011, 0x07008013])
def test_a_real_fault_is_still_a_printer_error(value):
    fault = _print_error(value, "00M")
    assert fault.description

    error, paused = _status_with(fault)

    error.assert_awaited_once()
    paused.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_paused_event_uses_its_own_toggle_and_template():
    from backend.app.services.notification_service import NotificationService

    service = NotificationService()
    provider = MagicMock()
    with (
        patch.object(service, "_get_providers_for_event", AsyncMock(return_value=[provider])) as providers,
        patch.object(service, "_build_message_from_template", AsyncMock(return_value=("T", "M"))) as build,
        patch.object(service, "_send_to_providers", AsyncMock()) as send,
    ):
        await notification_pauses.send_print_paused(
            service, 1, "X1C", "Wifi_QR_NFC.3mf", "Paused by the file.", MagicMock()
        )

    assert providers.await_args.args[1] == "on_print_paused"
    assert build.await_args.args[1] == "print_paused"
    assert build.await_args.args[2]["reason"] == "Paused by the file."
    assert send.await_args.args[4] == "print_paused"


def test_planned_pause_keys_are_stable_across_telemetry_stages():
    fault = _print_error(0x03008001, "00M")
    assert main._hms_notify_key(fault) == "print_paused:0300_8001"
    fault.full_code = "0300_8001"
    assert main._hms_notify_key(fault) == "print_paused:0300_8001"


def test_planned_pause_is_only_new_once(monkeypatch):
    for name in ("_notified_hms_errors", "_hms_print_state", "_hms_forget_when_gone"):
        monkeypatch.setattr(main, name, {})
    fault = _print_error(0x03008001, "00M")

    assert main._take_new_hms_faults(29999, [fault], "PAUSE") == [fault]
    assert main._take_new_hms_faults(29999, [fault], "PAUSE") == []


@pytest.mark.asyncio
async def test_the_paused_event_is_opt_in_and_defaults_off():
    from backend.app.schemas.notification import NotificationProviderCreate
    from backend.app.services.notification_service import NotificationService

    service = NotificationService()
    with (
        patch.object(service, "_get_providers_for_event", AsyncMock(return_value=[])) as providers,
        patch.object(service, "_build_message_from_template", AsyncMock()) as build,
        patch.object(service, "_send_to_providers", AsyncMock()) as send,
    ):
        await notification_pauses.send_print_paused(
            service, 1, "X1C", "Wifi_QR_NFC.3mf", "Paused by the file.", MagicMock()
        )

    assert providers.await_args.args[1] == "on_print_paused"
    build.assert_not_awaited()
    send.assert_not_awaited()
    assert NotificationProviderCreate(name="N", provider_type="ntfy", config={}).on_print_paused is False
