"""Publish pause commands and correlate camera pauses with status updates."""

import json
import logging
from time import monotonic

import paho.mqtt.client as mqtt

from backend.app.services.bambu_state import PrinterState

logger = logging.getLogger("backend.app.services.bambu_mqtt")
_PAUSE_CONFIRM_TIMEOUT = 30.0


def update_plate_detection_pause(state: PrinterState, previous_state: str, previous_subtask_id: str | None) -> None:
    job_changed = (
        previous_subtask_id not in (None, "", "0")
        and state.subtask_id not in (None, "", "0")
        and state.subtask_id != previous_subtask_id
    )
    if state.state != "PAUSE" or job_changed:
        state.plate_detection_paused = False
    deadline = state.plate_detection_pause_deadline
    if deadline is None:
        return

    expired = monotonic() > deadline
    if state.state == "PAUSE" and previous_state == "RUNNING" and not job_changed and not expired:
        state.plate_detection_paused = True
    if state.state != "RUNNING" or job_changed or expired:
        state.plate_detection_pause_deadline = None


def publish_print_pause(client, *, plate_detection: bool) -> bool:
    state = client.state
    transport = client._client
    if not transport or not state.connected:
        logger.warning("[%s] Cannot pause print: not connected", client.serial_number)
        return False
    if plate_detection and state.state != "RUNNING":
        return False

    # An unconfirmed request must not explain a later, unrelated pause.
    state.plate_detection_pause_deadline = monotonic() + _PAUSE_CONFIRM_TIMEOUT if plate_detection else None
    command = {"print": {"command": "pause", "sequence_id": "0"}}
    try:
        result = transport.publish(client.topic_publish, json.dumps(command), qos=1)
    except Exception:
        state.plate_detection_pause_deadline = None
        if plate_detection:
            state.plate_detection_paused = False
        raise
    if plate_detection and result.rc != mqtt.MQTT_ERR_SUCCESS:
        state.plate_detection_pause_deadline = None
        state.plate_detection_paused = False
        return False
    logger.info("[%s] Sent pause print command", client.serial_number)
    return True
