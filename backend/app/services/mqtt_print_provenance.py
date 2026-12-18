"""Small MQTT provenance state machines shared by the printer client."""

REQUEST_TOPIC_PROBE_FAILURES: dict[str, int] = {}
REQUEST_TOPIC_PROBE_LIMIT = 2


def clear_request_topic_probe_failure(serial_number: str) -> None:
    REQUEST_TOPIC_PROBE_FAILURES.pop(serial_number, None)


def request_topic_probe_rejected(serial_number: str, logger) -> bool:
    """Return True only after two consecutive circumstantial probe drops."""
    failures = REQUEST_TOPIC_PROBE_FAILURES.get(serial_number, 0) + 1
    REQUEST_TOPIC_PROBE_FAILURES[serial_number] = failures
    if failures >= REQUEST_TOPIC_PROBE_LIMIT:
        logger.warning(
            "[%s] Disconnected shortly after request topic subscription %d times. Disabling request topic.",
            serial_number,
            failures,
        )
        return True
    logger.info(
        "[%s] Disconnected shortly after request topic subscription (%d/%d); retrying.",
        serial_number,
        failures,
        REQUEST_TOPIC_PROBE_LIMIT,
    )
    return False


def refresh_external_feed(state) -> None:
    """Apply an explicit external-only mapping after its tray report arrived."""
    if getattr(state, "reported_legacy_local_tray", False) is not True:
        return
    mapping = getattr(state, "print_ams_mapping", None)
    if isinstance(mapping, list) and any(slot in (254, 255) for slot in mapping):
        if not all(slot in (-1, 254, 255) for slot in mapping):
            return
        state.tray_now = state.last_loaded_tray = 254


def observe_loaded_tray(state, was_running: bool, completion_triggered: bool, callback, serial_number: str, logger):
    """Record and emit one physical tray transition during an active print."""
    tray = state.tray_now
    valid = 0 <= tray <= 15 or 24 <= tray <= 27 or 128 <= tray <= 135 or tray == 254
    if not valid:
        return
    if tray != state.last_loaded_tray and was_running and not completion_triggered:
        state.tray_change_log.append((tray, state.layer_num))
        logger.info("[%s] Tray change during print: tray=%d at layer=%d", serial_number, tray, state.layer_num)
        if callback:
            callback(tray, state.layer_num)
    state.last_loaded_tray = tray


def unexpired_tray_target(state):
    import time

    target = state.pending_tray_target
    since = getattr(state, "pending_tray_target_at", None)
    if target is not None and since is not None and time.monotonic() - since > 120.0:
        state.pending_tray_target = None
        state.pending_tray_target_at = None
        return None
    return target
