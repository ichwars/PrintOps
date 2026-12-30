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
- only for the read-back of that send, matched by the token the read-back
  carries, so a late read-back of an earlier assignment never acts on a newer one;
- only while the slot still reports right now what it reported before the send,
  so a filament picked for the slot meanwhile stays, and never when the printer
  does not report that slot at all;
- never after a confirmed read-back, so an accepted preset is not sent twice.

``handle_read_back`` is what the printer's read-back callback runs: it drops a
confirmed record and repeats an unconfirmed one, exactly as the assign route
sent it. The state lives in memory next to the read-back window in
``assignment_verification``; both cover one connection, and a restart or a
reconnect clears them.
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


def _now() -> float:
    """Module-level clock, so tests can move it by patching this module's ``time``."""
    return time.monotonic()


@dataclass
class PresetSend:
    """One preset send: its read-back expectations and the command to repeat."""

    preset_idx: str
    tray_color: str
    cali_idx: int | None
    command: dict
    calibration: dict | None = None
    baseline_idx: str = ""
    token: int = 0
    sent_at: float = field(default_factory=_now)
    retried: bool = False


_sends: dict[tuple[int, int, int], PresetSend] = {}
_lock = threading.RLock()
# Every send gets its own token; the read-back reports it back, so an event that
# was already on its way when a newer send replaced the record carries the
# older token and is ignored.
_tokens = 0


def _next_token() -> int:
    global _tokens
    with _lock:
        _tokens += 1
        return _tokens


def _idx(value: object) -> str:
    return str(value or "").strip().upper()


def reset() -> None:
    """Drop every record and restart the token sequence (tests and a full reset)."""
    global _tokens
    with _lock:
        _sends.clear()
        _tokens = 0


def forget_printer(printer_id: int) -> None:
    """Drop every slot of a printer: its bookkeeping belongs to the old connection."""
    with _lock:
        for key in [key for key in _sends if key[0] == printer_id]:
            _sends.pop(key, None)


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
) -> int | None:
    """Record a preset send that is being read back; returns the send's token.

    ``command`` repeats the send (``ams_set_filament_setting`` arguments),
    ``calibration`` the matching ``extrusion_cali_sel`` call. ``baseline_idx``
    is the filament id the slot reported before the send: the retry only runs
    while it still reports exactly that. Pass the returned token on to
    ``register_assignment_verification`` so the read-back can name this send.
    """
    if not _idx(preset_idx) or not command:
        return None
    token = _next_token()
    with _lock:
        _sends[(printer_id, ams_id, tray_id)] = PresetSend(
            preset_idx=_idx(preset_idx),
            tray_color=tray_color,
            cali_idx=cali_idx,
            command=dict(command),
            calibration=dict(calibration) if calibration else None,
            baseline_idx=_idx(baseline_idx),
            token=token,
        )
    return token


def current_token(printer_id: int, ams_id: int, tray_id: int) -> int | None:
    """The token of the send recorded for that slot, if any."""
    with _lock:
        send = _sends.get((printer_id, ams_id, tray_id))
        return send.token if send is not None else None


def note_preset_confirmed(printer_id: int, ams_id: int, tray_id: int, *, token: int | None = None) -> None:
    """The printer echoed the sent preset back: nothing left to repeat.

    Only the send the read-back names is dropped; a read-back that does not name
    a send (or a newer one) says nothing about the record.
    """
    if token is None:
        return
    with _lock:
        send = _sends.get((printer_id, ams_id, tray_id))
        if send is not None and send.token == token:
            _sends.pop((printer_id, ams_id, tray_id), None)


def claim_retry(
    printer_id: int,
    ams_id: int,
    tray_id: int,
    *,
    expected_idx: str,
    actual_idx: str,
    token: int | None = None,
) -> PresetSend | None:
    """The recorded send to repeat, once, or ``None`` when nothing is to be sent again.

    ``token`` is the send the read-back belongs to, ``expected_idx`` the filament
    id it waited for and ``actual_idx`` the id the slot reports right now. A
    read-back that does not name the recorded send, an unknown current id and a
    slot that reports a different filament than before the send all refuse.
    """
    key = (printer_id, ams_id, tray_id)
    expected, actual = _idx(expected_idx), _idx(actual_idx)
    with _lock:
        send = _sends.get(key)
        if send is None:
            return None
        if _now() - send.sent_at > MAX_AGE_SECONDS:
            _sends.pop(key, None)
            return None
        if token is None or token != send.token or send.retried or not expected or expected != send.preset_idx:
            return None
        if not actual:
            # The printer reports nothing for the slot: no proof of what the
            # slot shows now, so the send must not be repeated blind.
            return None
        if actual == expected:
            # The slot does report the preset: only the colour or the K-profile
            # was missed, and sending the preset again would not change that.
            return None
        if send.baseline_idx and actual != send.baseline_idx:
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
            token=send.token,
            sent_at=send.sent_at,
            retried=True,
        )


def send_retry(printer_id: int, ams_id: int, tray_id: int, send: PresetSend, client) -> bool:
    """Repeat a claimed send while it is still the slot's record; True when sent.

    The record is checked under the lock that also guards a new assignment's
    ``note_preset_sent``, so a preset picked for the slot in the meantime is not
    overwritten by a stale repeat.
    """
    with _lock:
        current = _sends.get((printer_id, ams_id, tray_id))
        if current is None or current.token != send.token:
            return False
        if client.ams_set_filament_setting(**send.command) is False:
            return False
        if send.calibration:
            client.extrusion_cali_sel(**send.calibration)
        # Watch the repeated send too, under the same token: a confirmation
        # drops the record, a second failure finds ``retried`` set and stops.
        client.register_assignment_verification(
            ams_id=ams_id,
            tray_id=tray_id,
            tray_info_idx=send.preset_idx,
            tray_color=send.tray_color,
            cali_idx=send.cali_idx,
            token=send.token,
        )
        client.request_status_update()
    return True


def calibration_command(ams_id: int, tray_id: int, cali_idx: int, filament_id: str, nozzle_diameter: str) -> dict:
    """The ``extrusion_cali_sel`` arguments that select a slot's K-profile."""
    return {
        "ams_id": ams_id,
        "tray_id": tray_id,
        "cali_idx": cali_idx,
        "filament_id": filament_id,
        "nozzle_diameter": nozzle_diameter,
    }


def _current_idx(client, ams_id: int, tray_id: int) -> str | None:
    """The filament id the printer reports for the slot right now, ``None`` without a tray."""
    from backend.app.services.assignment_verification import find_reported_tray

    tray = find_reported_tray(getattr(client, "state", None), ams_id, tray_id)
    if tray is None:
        return None
    return _idx(tray.get("tray_info_idx"))


async def _handle_read_back(printer_id: int, ams_id: int, tray_id: int, verified: bool, detail: dict) -> bool:
    from backend.app.services.printer_manager import printer_manager, slot_feeds_print

    token = detail.get("token")
    token = token if isinstance(token, int) else None
    if verified:
        note_preset_confirmed(printer_id, ams_id, tray_id, token=token)
        return False
    client = printer_manager.get_client(printer_id)
    if client is None:
        return False
    state = printer_manager.get_status(printer_id)
    printing_now = (getattr(state, "state", "") or "").upper() in ("RUNNING", "PAUSE")
    if printing_now and slot_feeds_print(printer_id, ams_id, tray_id):
        # The printer refuses slot changes on a slot feeding its print.
        return False
    actual = _current_idx(client, ams_id, tray_id)
    if actual is None:
        # Without a reported tray there is no proof of what the slot shows now.
        logger.info(
            "Preset read-back for printer %d AMS%d-T%d found no tray; not repeating the send",
            printer_id,
            ams_id,
            tray_id,
        )
        return False
    send = claim_retry(
        printer_id,
        ams_id,
        tray_id,
        expected_idx=str(detail.get("expected_tray_info_idx") or ""),
        actual_idx=actual,
        token=token,
    )
    if send is None:
        return False
    logger.info(
        "Preset %s on printer %d AMS%d-T%d was not confirmed; sending it once more",
        send.preset_idx,
        printer_id,
        ams_id,
        tray_id,
    )
    return send_retry(printer_id, ams_id, tray_id, send, client)


async def handle_read_back(printer_id: int, ams_id: int, tray_id: int, verified: bool, detail: dict) -> bool:
    """Act on one read-back result: a confirmation drops the record, a failure repeats the send once.

    Returns True when the preset was sent again. Never raises.
    """
    try:
        return await _handle_read_back(printer_id, ams_id, tray_id, verified, detail)
    except Exception:
        logger.warning(
            "Handling the preset read-back for printer %d AMS%d-T%d failed", printer_id, ams_id, tray_id, exc_info=True
        )
        return False
