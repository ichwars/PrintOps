"""Send a slot's preset once more when the printer refused or never confirmed it (#743).

PrintOps sends a spool's own preset to the AMS and remembers what it sent
(``assignment_verification.register_sent_assignment``); a later telemetry push
has to echo that filament id back, otherwise the read-back reports the slot as
unconfirmed. Some printers answer the preset with ``result: fail`` right after
they read the RFID tag and keep reporting the tag's profile, and the read-back
only ever reports that failure: the slot keeps the stock profile until the user
assigns the spool by hand again.

This module keeps the AMS command (and the K-profile selection) of the last
send per slot and decides the one repeated send:

- once per send, so a printer that keeps refusing is not sent it again and again;
- only for a read-back of that preset, not for another assignment's;
- only while the slot still reports what it reported before the send, so a
  filament picked for the slot meanwhile stays;
- never after a confirmed read-back, so an accepted preset is not sent twice.

``handle_read_back`` is what the printer's read-back callback runs: it drops a
confirmed record and repeats an unconfirmed one, exactly as the assign route
sent it. The state lives in memory next to the read-back window in
``assignment_verification``; both cover one send, and a restart clears them.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# A read-back resolves 30 s after the send; anything much older is a leftover
# from a send whose result never came back.
MAX_AGE_SECONDS = 600.0


@dataclass
class PresetSend:
    """One preset send: its read-back expectations and the command to repeat."""

    preset_idx: str
    tray_color: str
    cali_idx: int | None
    command: dict
    calibration: dict | None = None
    baseline_idx: str = ""
    sent_at: float = field(default_factory=time.monotonic)
    retried: bool = False


_sends: dict[tuple[int, int, int], PresetSend] = {}
_lock = threading.RLock()


def _idx(value: object) -> str:
    return str(value or "").strip().upper()


def reset() -> None:
    """Drop every record (tests and a full reconnect)."""
    with _lock:
        _sends.clear()


def forget_slot(printer_id: int, ams_id: int, tray_id: int) -> None:
    with _lock:
        _sends.pop((printer_id, ams_id, tray_id), None)


def note_preset_sent(
    *,
    printer_id: int,
    ams_id: int,
    tray_id: int,
    preset_idx: str,
    command: dict,
    tray_color: str = "",
    cali_idx: int | None = None,
    calibration: dict | None = None,
    baseline_idx: str = "",
) -> None:
    """Record a preset send that is being read back.

    ``command`` repeats the send (``ams_set_filament_setting`` arguments),
    ``calibration`` the matching ``extrusion_cali_sel`` call. ``baseline_idx``
    is the filament id the slot reported before the send: the retry only runs
    while it still reports exactly that.
    """
    if not _idx(preset_idx) or not command:
        return
    with _lock:
        _sends[(printer_id, ams_id, tray_id)] = PresetSend(
            preset_idx=_idx(preset_idx),
            tray_color=tray_color,
            cali_idx=cali_idx,
            command=dict(command),
            calibration=dict(calibration) if calibration else None,
            baseline_idx=_idx(baseline_idx),
        )


def note_preset_confirmed(printer_id: int, ams_id: int, tray_id: int) -> None:
    """The printer echoed the sent preset back: nothing left to repeat."""
    forget_slot(printer_id, ams_id, tray_id)


def claim_retry(
    printer_id: int,
    ams_id: int,
    tray_id: int,
    *,
    expected_idx: str,
    actual_idx: str = "",
) -> PresetSend | None:
    """The recorded send to repeat, once, or ``None`` when nothing is to be sent again.

    ``expected_idx`` is the filament id the read-back waited for, ``actual_idx``
    the one the slot reported when it timed out.
    """
    key = (printer_id, ams_id, tray_id)
    expected, actual = _idx(expected_idx), _idx(actual_idx)
    with _lock:
        send = _sends.get(key)
        if send is None:
            return None
        if time.monotonic() - send.sent_at > MAX_AGE_SECONDS:
            _sends.pop(key, None)
            return None
        if send.retried or not expected or expected != send.preset_idx:
            return None
        if actual == expected:
            # The slot does report the preset: only the colour or the K-profile
            # was missed, and sending the preset again would not change that.
            return None
        if send.baseline_idx and actual and actual != send.baseline_idx:
            # Another filament was picked for the slot since the send.
            return None
        send.retried = True
        logger.info(
            "Preset %s on printer %d AMS%d-T%d was not confirmed; repeating the send once",
            send.preset_idx,
            printer_id,
            ams_id,
            tray_id,
        )
        return PresetSend(
            preset_idx=send.preset_idx,
            tray_color=send.tray_color,
            cali_idx=send.cali_idx,
            command=dict(send.command),
            calibration=dict(send.calibration) if send.calibration else None,
            baseline_idx=send.baseline_idx,
            sent_at=send.sent_at,
            retried=True,
        )


def calibration_command(ams_id: int, tray_id: int, cali_idx: int, filament_id: str, nozzle_diameter: str) -> dict:
    """The ``extrusion_cali_sel`` arguments that select a slot's K-profile."""
    return {
        "ams_id": ams_id,
        "tray_id": tray_id,
        "cali_idx": cali_idx,
        "filament_id": filament_id,
        "nozzle_diameter": nozzle_diameter,
    }


async def handle_read_back(printer_id: int, ams_id: int, tray_id: int, verified: bool, detail: dict) -> bool:
    """Act on one read-back result: a confirmation drops the record, a failure repeats the send once.

    Returns True when the preset was sent again. Never raises.
    """
    if verified:
        note_preset_confirmed(printer_id, ams_id, tray_id)
        return False
    from backend.app.services.printer_manager import printer_manager, slot_feeds_print

    state = printer_manager.get_status(printer_id)
    printing_now = (getattr(state, "state", "") or "").upper() in ("RUNNING", "PAUSE")
    if printing_now and slot_feeds_print(printer_id, ams_id, tray_id):
        # The printer refuses slot changes on a slot feeding its print.
        return False
    send = claim_retry(
        printer_id,
        ams_id,
        tray_id,
        expected_idx=str(detail.get("expected_tray_info_idx") or ""),
        actual_idx=str(detail.get("actual_tray_info_idx") or ""),
    )
    if send is None:
        return False
    client = printer_manager.get_client(printer_id)
    if client is None:
        return False
    logger.info(
        "Preset %s on printer %d AMS%d-T%d was not confirmed; sending it once more",
        send.preset_idx,
        printer_id,
        ams_id,
        tray_id,
    )
    try:
        if client.ams_set_filament_setting(**send.command) is False:
            return False
        if send.calibration:
            client.extrusion_cali_sel(**send.calibration)
        # Watch the repeated send too: a confirmation drops the record, a
        # second failure finds ``retried`` set and stops here.
        client.register_assignment_verification(
            ams_id=ams_id,
            tray_id=tray_id,
            tray_info_idx=send.preset_idx,
            tray_color=send.tray_color,
            cali_idx=send.cali_idx,
        )
        client.request_status_update()
    except Exception:
        logger.warning(
            "Repeating the preset for printer %d AMS%d-T%d failed", printer_id, ams_id, tray_id, exc_info=True
        )
        return False
    return True
