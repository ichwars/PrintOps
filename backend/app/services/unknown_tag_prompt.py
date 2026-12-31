"""The unknown-tag prompt: what the browser is told when the AMS reads a new tag.

It lives beside the other services rather than in ``main.py`` because that file
sits on its size budget, and the payload is a contract the dialog depends on
(#847): the slot's tray data and the inventory mode travel with the event, so
the modal never has to read a cached settings copy that lags the push.
"""

import logging

from backend.app.core.websocket import ws_manager

logger = logging.getLogger(__name__)

# Per-printer dedup for unknown_tag WS broadcasts. Keyed by
# (ams_id, tray_id) -> (tag_uid, tray_uuid); we only re-broadcast when the
# tag tuple changes for the slot. Cleared when the slot is reported empty
# so remove + reinsert reliably re-prompts the UI.
last_broadcast: dict[int, dict[tuple[int, int], tuple[str, str]]] = {}


async def _spoolman_holds_the_inventory() -> bool:
    """Whether Spoolman is the inventory behind the AMS right now."""
    from backend.app.api.routes.settings import get_setting
    from backend.app.core.database import async_session

    try:
        async with async_session() as db:
            value = await get_setting(db, "spoolman_enabled")
    except Exception:
        # An unreadable setting must not swallow the prompt; the dialog simply
        # offers the create path only.
        logger.warning("Could not read spoolman_enabled for the unknown_tag prompt", exc_info=True)
        return False
    return (value or "").lower() == "true"


async def broadcast_unknown_tag(
    *,
    printer_id: int,
    ams_id: int,
    tray_id: int,
    tag_uid: str,
    tray_uuid: str,
    tray_type: str | None = None,
    tray_color: str | None = None,
    tray_sub_brands: str | None = None,
    tray_count: int | None = None,
) -> None:
    """Broadcast unknown_tag, deduped so repeated MQTT pushes for the same slot+tag don't spam the UI."""
    slot_key = (ams_id, tray_id)
    tag_key = (tag_uid or "", tray_uuid or "")
    per_printer = last_broadcast.setdefault(printer_id, {})
    if per_printer.get(slot_key) == tag_key:
        logger.debug(
            "unknown_tag deduped for printer=%d AMS=%d slot=%d tag=%s",
            printer_id,
            ams_id,
            tray_id,
            tag_key[0][:8] or tag_key[1][:8] or "(none)",
        )
        return
    logger.info(
        "unknown_tag broadcast: printer=%d AMS=%d slot=%d type=%r color=%r tag=%s",
        printer_id,
        ams_id,
        tray_id,
        tray_type,
        tray_color,
        tag_key[0][:8] or tag_key[1][:8] or "(none)",
    )
    # Broadcast first; only commit the dedup if the WS write succeeds.
    # If broadcast raises, the next MQTT push retries instead of being
    # permanently silenced by a poisoned dedup entry.
    await ws_manager.broadcast(
        {
            "type": "unknown_tag",
            "printer_id": printer_id,
            "ams_id": ams_id,
            "tray_id": tray_id,
            "tag_uid": tag_uid,
            "tray_uuid": tray_uuid,
            "tray_type": tray_type,
            "tray_color": tray_color,
            "tray_sub_brands": tray_sub_brands,
            "tray_count": tray_count,
            # Where the inventory lives decides whether the dialog may offer to
            # link the tag to a spool that already exists (#847).
            "spoolman_enabled": await _spoolman_holds_the_inventory(),
        }
    )
    per_printer[slot_key] = tag_key


def clear_unknown_tag_dedup(printer_id: int, ams_id: int, tray_id: int) -> None:
    """Drop the cached last-broadcast tag for a slot (called when slot reports empty or gets matched)."""
    per_printer = last_broadcast.get(printer_id)
    if per_printer is None:
        return
    per_printer.pop((ams_id, tray_id), None)
