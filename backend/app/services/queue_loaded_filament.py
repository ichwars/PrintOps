"""Optional loaded-filament preference within the existing queue order."""

import json
import logging
from datetime import timedelta
from itertools import groupby

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.print_queue import PrintQueueItem
from backend.app.schemas.settings import (
    QUEUE_MAX_WAIT_HOURS_DEFAULT,
    QUEUE_MAX_WAIT_HOURS_MAX,
    QUEUE_MAX_WAIT_HOURS_MIN,
)
from backend.app.services.queue_color_substitutions import reported_rgb
from backend.app.services.queue_filament_mapping import creator_printer_ids
from backend.app.utils.color_utils import forced_colors_match
from backend.app.utils.local_time import to_naive_utc, utcnow_naive

logger = logging.getLogger(__name__)


async def order_loaded_filament(
    scheduler,
    db: AsyncSession,
    manager,
    items: list[PrintQueueItem],
    unavailable: set[int],
    require_plate_clear: bool,
) -> list[PrintQueueItem]:
    if len(items) < 2 or not await scheduler._get_bool_setting(db, "queue_loaded_filament_first"):
        return items
    hours = await scheduler._get_int_setting(db, "queue_max_wait_hours", QUEUE_MAX_WAIT_HOURS_DEFAULT)
    if not QUEUE_MAX_WAIT_HOURS_MIN <= hours <= QUEUE_MAX_WAIT_HOURS_MAX:
        hours = QUEUE_MAX_WAIT_HOURS_DEFAULT
    cutoff = utcnow_naive() - timedelta(hours=hours)

    def group_key(item: PrintQueueItem) -> tuple[int, int | None] | None:
        created = to_naive_utc(item.created_at)
        if (
            item.printer_id is None
            or item.target_model
            or item.variants
            or item.batch_id is not None
            or item.scheduled_time is not None
            or item.manual_start
            or item.manual_start_approved is not False
            or item.skip_filament_check
            or item.require_previous_success
            or item.been_jumped
            or item.nozzle_mapping
            or not item.use_ams
            or created is None
            or created <= cutoff
        ):
            return None
        return item.printer_id, item.created_by_id

    ordered: list[PrintQueueItem] = []
    scopes: dict[int | None, set[int] | None] = {}
    for key, group in groupby(items, key=group_key):
        adjacent = list(group)
        if key is not None and len(adjacent) > 1:
            printer_id, owner = key
            if (
                printer_id not in unavailable
                and manager.is_connected(printer_id)
                and scheduler._is_printer_idle(printer_id, require_plate_clear)
            ):
                if owner not in scopes:
                    scopes[owner] = await creator_printer_ids(db, owner)
                scope = scopes[owner]
                status = manager.get_status(printer_id) if scope is None or printer_id in scope else None
                if status is not None:
                    adjacent = await _prefer_confirmed_filament(scheduler, db, adjacent, status)
        ordered.extend(adjacent)
    return ordered


async def _prefer_confirmed_filament(scheduler, db, adjacent, status) -> list[PrintQueueItem]:
    try:
        loaded = {
            tray["global_tray_id"]: tray for tray in scheduler._build_loaded_filaments(status) if tray["reported_color"]
        }
    except (AttributeError, KeyError, TypeError, ValueError):
        logger.debug("Skipping loaded-filament preference for an incomplete printer status", exc_info=True)
        return adjacent
    if not loaded:
        return adjacent

    switch_installed = bool(getattr(getattr(status, "fila_switch", None), "installed", False))
    preferred, other = [], []
    for item in adjacent:
        required = await scheduler._get_filament_requirements(db, item)
        if not required:
            other.append(item)
            continue
        scheduler._apply_filament_overrides(item, required)
        try:
            mapping = (
                json.loads(item.ams_mapping)
                if item.ams_mapping
                else scheduler._match_filaments_to_slots(
                    required, list(loaded.values()), fts_installed=switch_installed
                )
            )
        except (KeyError, TypeError, ValueError):
            mapping = None
        confirmed = _mapping_confirms_filament(scheduler, required, loaded, mapping, switch_installed)
        (preferred if confirmed else other).append(item)
    return preferred + other


def _mapping_confirms_filament(scheduler, required, loaded, mapping, switch_installed: bool) -> bool:
    if not isinstance(mapping, list):
        return False
    used: set[int] = set()
    for filament in required:
        slot = filament.get("slot_id")
        if type(slot) is not int or not 1 <= slot <= len(mapping):
            return False
        tray_id = mapping[slot - 1]
        if type(tray_id) is not int or tray_id not in loaded or tray_id in used:
            return False
        tray = loaded[tray_id]
        if scheduler._canonical_filament_type(filament.get("type") or "") != scheduler._canonical_filament_type(
            tray["type"]
        ):
            return False
        nozzle = filament.get("nozzle_id")
        if nozzle is not None and not switch_installed and nozzle != tray["extruder_id"]:
            return False
        preset = filament.get("tray_info_idx")
        if preset and tray["tray_info_idx"] and preset != tray["tray_info_idx"]:
            return False
        wanted, actual = reported_rgb(filament.get("color")), tray["reported_color"]
        if filament.get("force_color_match"):
            if not forced_colors_match(wanted, actual):
                return False
        elif wanted and wanted != actual and not scheduler._colors_are_similar(wanted, actual):
            return False
        used.add(tray_id)
    return True
