"""Optional loaded-filament preference within the existing queue order."""

import json
import logging
from datetime import timedelta
from itertools import groupby
from math import isfinite

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.schemas.settings import (
    QUEUE_MAX_WAIT_HOURS_DEFAULT,
    QUEUE_MAX_WAIT_HOURS_MAX,
    QUEUE_MAX_WAIT_HOURS_MIN,
)
from backend.app.services.queue_color_substitutions import reported_rgb
from backend.app.services.queue_filament_mapping import creator_printer_ids, filament_constraints
from backend.app.services.queue_material_policy import material_allowlist
from backend.app.services.queue_model_candidates import known_nozzle_mismatch, scoped_model_printer_query
from backend.app.utils.calibration_values import diameter
from backend.app.utils.color_utils import forced_colors_match, forced_variants_match
from backend.app.utils.local_time import to_naive_utc, utcnow_naive
from backend.app.utils.printer_models import (
    PRINTER_MODEL_MAP,
    has_ams3h,
    is_dual_nozzle_model,
    is_gcode_compatible,
    normalize_printer_model,
)

logger = logging.getLogger(__name__)
_MODELS = frozenset(model.upper() for model in PRINTER_MODEL_MAP.values())


async def order_loaded_filament(
    scheduler,
    db: AsyncSession,
    manager,
    items: list[PrintQueueItem],
    unavailable: set[int],
    require_plate_clear: bool,
    *,
    shortest_first: bool = False,
) -> list[PrintQueueItem]:
    if len(items) < 2 or not await scheduler._get_bool_setting(db, "queue_loaded_filament_first"):
        return items
    hours = await scheduler._get_int_setting(db, "queue_max_wait_hours", QUEUE_MAX_WAIT_HOURS_DEFAULT)
    if not QUEUE_MAX_WAIT_HOURS_MIN <= hours <= QUEUE_MAX_WAIT_HOURS_MAX:
        hours = QUEUE_MAX_WAIT_HOURS_DEFAULT
    cutoff = utcnow_naive() - timedelta(hours=hours)

    def group_key(item: PrintQueueItem) -> tuple[int | str, int | None, str | None] | None:
        created = to_naive_utc(item.created_at)
        if (
            item.variants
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
        if item.printer_id is not None:
            return (item.printer_id, item.created_by_id, None) if not item.target_model else None
        model = normalize_printer_model(item.target_model)
        if (
            not model
            or model.upper() not in _MODELS
            or is_dual_nozzle_model(model)
            or has_ams3h(model)
            or shortest_first
            or item.ams_mapping
            or item.filament_overrides
            or (item.waiting_reason and not scheduler._is_busy_only(item.waiting_reason))
            or item.cleanup_library_after_dispatch
        ):
            return None
        return model.upper(), item.created_by_id, item.target_location or None

    def available(printer_id: int) -> bool:
        return (
            printer_id not in unavailable
            and manager.is_connected(printer_id)
            and scheduler._is_printer_idle(printer_id, require_plate_clear)
        )

    ordered: list[PrintQueueItem] = []
    scopes: dict[int | None, set[int] | None] = {}
    for key, group in groupby(items, key=group_key):
        adjacent = list(group)
        if key is not None and len(adjacent) > 1:
            target, owner, location = key
            if isinstance(target, str) or available(target):
                if owner not in scopes:
                    scopes[owner] = await creator_printer_ids(db, owner)
                scope = scopes[owner]
                if isinstance(target, str):
                    adjacent = await _prefer_single_model(
                        scheduler, db, manager, adjacent, target, owner, location, scope, available
                    )
                elif scope is None or target in scope:
                    status = manager.get_status(target)
                    if status is not None:
                        adjacent = await _prefer_confirmed_filament(scheduler, db, adjacent, status)
        ordered.extend(adjacent)
    return ordered


async def _prefer_single_model(scheduler, db, manager, adjacent, model, owner, location, scope, available):
    query = scoped_model_printer_query(model, location, scope).with_only_columns(Printer.id).limit(2)
    printer_ids = (await db.scalars(query)).all()
    if len(printer_ids) != 1 or not available(printer_ids[0]):
        return adjacent
    printer_id = printer_ids[0]
    status = manager.get_status(printer_id)
    nozzles = getattr(status, "nozzles", None) or ()
    if not any(diameter(getattr(n, "nozzle_diameter", None)) for n in nozzles):
        return adjacent
    preferred = await _prefer_confirmed_filament(scheduler, db, adjacent, status, require_model_evidence=True)
    if (
        preferred == adjacent
        or await scheduler._get_bool_setting(db, "disable_filament_warnings")
        or await material_allowlist(db, owner) is not None
    ):
        return adjacent

    for item in adjacent:
        candidates = scheduler._queue_model_candidates(item)
        if len(candidates) != 1:
            return adjacent
        (candidate,) = candidates
        if (
            not isinstance(candidate.sliced_for, str)
            or not candidate.sliced_for
            or not is_gcode_compatible(candidate.sliced_for, candidate.target_model)
            or candidate.nozzle_diameter is None
            or known_nozzle_mismatch(candidate.nozzle_diameter, status, model, candidate.nozzle_flow)
        ):
            return adjacent
        required_types, _ = filament_constraints(candidate)
        if required_types and scheduler._get_missing_filament_types(printer_id, required_types):
            return adjacent
        unmatched_on, _ = scheduler._candidate_filament_checks(db, item, candidate)
        if await unmatched_on(printer_id) or await scheduler._filament_short_on(
            db, item, printer_id, require_known=True
        ):
            return adjacent
    return preferred


def _has_model_filament_details(filament: dict) -> bool:
    grams = filament.get("used_grams")
    return bool(filament.get("type") and reported_rgb(filament.get("color"))) and (
        isinstance(grams, (int, float)) and isfinite(grams) and grams > 0
    )


def _fresh_ams_colours(status, trays, loaded) -> bool:
    report = getattr(getattr(status, "material_feed_evidence", None), "ams", None)
    generation = getattr(status, "connection_generation", None)
    return (
        report is not None
        and generation is not None
        and len(trays) == len(loaded)
        and all(
            not tray["is_external"]
            and report.get(generation, tray["ams_id"], tray["tray_id"]) == tray["type"]
            and reported_rgb(report.get_color(generation, tray["ams_id"], tray["tray_id"])) == tray["reported_color"]
            for tray in trays
        )
    )


async def _prefer_confirmed_filament(
    scheduler, db, adjacent, status, *, require_model_evidence: bool = False
) -> list[PrintQueueItem]:
    try:
        trays = scheduler._build_loaded_filaments(status)
        loaded = {tray["global_tray_id"]: tray for tray in trays if tray["reported_color"]}
        if require_model_evidence and not _fresh_ams_colours(status, trays, loaded):
            return adjacent
    except (AttributeError, KeyError, TypeError, ValueError):
        logger.debug("Skipping loaded-filament preference for an incomplete printer status", exc_info=True)
        return adjacent
    if not loaded:
        return adjacent

    switch_installed = bool(getattr(getattr(status, "fila_switch", None), "installed", False))
    preferred, other = [], []
    for item in adjacent:
        required = await scheduler._get_filament_requirements(db, item)
        if require_model_evidence and (not required or not all(map(_has_model_filament_details, required))):
            return adjacent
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
            if require_model_evidence:
                return adjacent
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
        if not forced_variants_match(preset, tray["tray_info_idx"]):
            return False
        wanted, actual = reported_rgb(filament.get("color")), tray["reported_color"]
        if filament.get("force_color_match"):
            if not forced_colors_match(wanted, actual):
                return False
        elif wanted and wanted != actual and not scheduler._colors_are_similar(wanted, actual):
            return False
        used.add(tray_id)
    return True
