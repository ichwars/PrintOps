"""The AMS remain% fallback at print completion, and the ceiling it needs (#627).

The 3MF path books the slicer's per-filament estimate. Whatever it does not
claim — a tray the file never names, an external holder that only reports
``tray_now 254`` — is booked here from the remain% drop the printer reported.

Two readings of the same run must not be added: upstream #3860 booked 428.5 g
for a 293.6 g print, because the emptied AMS trays lost their remain% while the
holder had already been charged the whole estimate. The booking is therefore
capped against the weight the run was sliced for — what the 3MF path claims
first, the fallback may only fill the rest.

Nothing here runs when no estimate is on record: without a 3MF the remain% drop
is the only reading there is, and it stays uncapped.
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.spool import Spool
from backend.app.models.spool_usage_history import SpoolUsageHistory
from backend.app.services import spool_swaps
from backend.app.services.nozzle_attribution import live_slot_extruder
from backend.app.services.print_usage_lifecycle import read_remain_delta
from backend.app.services.usage_tracker import (
    EXTERNAL_AMS_ID,
    PrintSession,
    _charge_spool,
    _global_tray_to_assignment_key,
    _resolve_spool_id_for_tray,
    _spool_color_to_hex,
)
from backend.app.utils.tray_ids import external_slot_index

logger = logging.getLogger(__name__)

# A capped charge below this is rounding noise, not filament.
MIN_CHARGE_GRAMS = 0.1


def cap_against_estimate(estimate_grams: float | None, booked_grams: float, grams: float) -> float | None:
    """Return how many grams the fallback may still book, ``None`` when nothing is left.

    ``estimate_grams`` is the weight the run was sliced for, ``booked_grams`` what
    this completion already charged (3MF rows plus earlier fallback rows). Without
    an estimate the caller keeps the uncapped reading.
    """
    if not estimate_grams or estimate_grams <= 0:
        return grams
    headroom = estimate_grams - booked_grams
    if headroom < MIN_CHARGE_GRAMS:
        return None
    return min(grams, headroom)


async def slicer_estimate_grams(db: AsyncSession, archive_id: int | None) -> float | None:
    """The weight the run was sliced for, or ``None`` when no 3MF is on record."""
    if not archive_id:
        return None
    from backend.app.models.archive import PrintArchive

    result = await db.execute(select(PrintArchive).where(PrintArchive.id == archive_id))
    archive = result.scalar_one_or_none()
    grams = getattr(archive, "filament_used_grams", None) if archive is not None else None
    return float(grams) if grams else None


async def apply_remain_fallback(
    *,
    printer_id: int,
    status: str,
    data: dict,
    session: PrintSession | None,
    ams_mapping: list[int] | None,
    printer_manager,
    db: AsyncSession,
    archive_id: int | None,
    default_filament_cost: float,
    handled_trays: set[tuple[int, int]],
    results: list[dict],
) -> None:
    """Book the remain% drop of every tray the 3MF path did not claim.

    Appends one row per charged spool to ``results`` and marks the tray as handled;
    the caller commits. The sum is capped against the slicer estimate, so a run can
    never book more filament than it was sliced for.
    """
    if session is None or not read_remain_delta(session, status, data, ams_mapping):
        return

    estimate_grams = await slicer_estimate_grams(db, archive_id)
    booked_grams = sum(row.get("weight_used", 0) or 0 for row in results)

    state = printer_manager.get_status(printer_id)
    if state and state.raw_data:
        ams_raw = state.raw_data.get("ams", [])
        ams_data = ams_raw.get("ams", []) if isinstance(ams_raw, dict) else ams_raw if isinstance(ams_raw, list) else []

        # Build set of trays actually involved in this print (#1269).
        # Without this guard, swapping a spool in an UNUSED slot mid-print
        # makes that slot's remain% drop to 0, which the fallback below
        # would otherwise charge to the originally-assigned spool.
        print_used_keys: set[tuple[int, int]] = set()
        if ams_mapping:
            for gid in ams_mapping:
                if isinstance(gid, int) and gid >= 0:
                    print_used_keys.add(_global_tray_to_assignment_key(gid))
        for change in getattr(state, "tray_change_log", None) or []:
            if isinstance(change, (tuple, list)) and len(change) >= 1:
                gid = change[0]
                if isinstance(gid, int) and gid >= 0:
                    print_used_keys.add(_global_tray_to_assignment_key(gid))
        if session.tray_now_at_start is not None and session.tray_now_at_start >= 0:
            print_used_keys.add(_global_tray_to_assignment_key(session.tray_now_at_start))

        # Collect all trays to check: AMS trays + VT (external) trays
        # Each entry: (ams_id_for_assignment, tray_id_for_assignment, current_remain, label)
        trays_to_check: list[tuple[int, int, int, str]] = []

        for ams_unit in ams_data:
            ams_id = int(ams_unit.get("id", 0))
            for tray in ams_unit.get("tray", []):
                tray_id = int(tray.get("id", 0))
                remain = tray.get("remain", -1)
                trays_to_check.append((ams_id, tray_id, remain, f"AMS{ams_id}-T{tray_id}"))

        # VT (external) trays — same remain% delta logic
        vt_tray_raw = state.raw_data.get("vt_tray") or []
        if isinstance(vt_tray_raw, dict):
            vt_tray_raw = [vt_tray_raw]
        for vt in vt_tray_raw:
            if not isinstance(vt, dict):
                continue
            vt_id = int(vt.get("id", 254))
            vt_tray_id = external_slot_index(vt_id)  # 254→0, 255→1, rack 247-253→2-8
            remain = vt.get("remain", -1)
            trays_to_check.append((EXTERNAL_AMS_ID, vt_tray_id, remain, f"VT{vt_id}"))

        for assign_ams_id, assign_tray_id, current_remain, tray_label in trays_to_check:
            key = (assign_ams_id, assign_tray_id)

            if key in handled_trays:
                continue  # Already tracked via 3MF

            if key not in session.tray_remain_start:
                continue

            # Skip trays the print never touched. Only enforce when we have
            # evidence of which trays the print used; if print_used_keys is
            # empty (no mapping, no change log, no tray_now_at_start) keep
            # the legacy behavior of scanning every tray.
            if print_used_keys and key not in print_used_keys:
                logger.info(
                    "[UsageTracker] %s: not in print mapping/tray_change_log — skipping fallback for printer %d",
                    tray_label,
                    printer_id,
                )
                continue

            if not isinstance(current_remain, int) or current_remain < 0 or current_remain > 100:
                logger.info(
                    "[UsageTracker] %s: invalid remain%% at completion (%s), skipping fallback for printer %d",
                    tray_label,
                    current_remain,
                    printer_id,
                )
                continue

            start_remain = session.tray_remain_start[key]
            delta_pct = start_remain - current_remain

            if delta_pct <= 0:
                continue  # No consumption or tray was refilled

            swap_log = (
                session.spool_change_log
                if session and session.spool_change_log is not None
                else getattr(state, "spool_change_log", None)
            )
            if spool_swaps.changed_after_start(swap_log, spool_swaps.INVENTORY, assign_ams_id, assign_tray_id):
                logger.warning("[UsageTracker] %s: spool swapped, remain%% delta not charged", tray_label)
                continue

            spool_id = await _resolve_spool_id_for_tray(
                printer_id=printer_id,
                ams_id=assign_ams_id,
                tray_id=assign_tray_id,
                db=db,
                spool_assignments_snapshot=session.spool_assignments,
                print_started_at=session.started_at,
            )
            if spool_id is None:
                logger.info(
                    "[UsageTracker] %s: no spool assigned, skipping fallback for printer %d",
                    tray_label,
                    printer_id,
                )
                continue

            # Load spool
            spool_result = await db.execute(select(Spool).where(Spool.id == spool_id))
            spool = spool_result.scalar_one_or_none()
            if not spool:
                continue

            # Compute weight consumed
            weight_grams = (delta_pct / 100.0) * spool.label_weight

            # Two readings of one run must not be added (#627): what the 3MF path
            # already claimed counts against the weight the run was sliced for.
            allowed_grams = cap_against_estimate(estimate_grams, booked_grams, weight_grams)
            if allowed_grams is None:
                logger.info(
                    "[UsageTracker] %s: run already booked its %.1fg estimate, fallback skipped for printer %d",
                    tray_label,
                    estimate_grams,
                    printer_id,
                )
                continue
            if allowed_grams < weight_grams:
                logger.info(
                    "[UsageTracker] %s: remain%% drop %.1fg capped to %.1fg of the %.1fg estimate (printer %d)",
                    tray_label,
                    weight_grams,
                    allowed_grams,
                    estimate_grams,
                    printer_id,
                )
                weight_grams = allowed_grams
                percent_used = round((weight_grams / spool.label_weight) * 100, 1) if spool.label_weight else delta_pct
            else:
                percent_used = delta_pct

            # Update spool
            if not await _charge_spool(db, spool, weight_grams):
                continue

            # Calculate cost for this usage
            cost = None
            cost_per_kg = spool.cost_per_kg if spool.cost_per_kg is not None else default_filament_cost
            if cost_per_kg >= 0:
                cost = round((weight_grams / 1000.0) * cost_per_kg, 2)

            # Insert usage history record
            history = SpoolUsageHistory(
                spool_id=spool.id,
                printer_id=printer_id,
                print_name=session.print_name,
                weight_used=round(weight_grams, 1),
                percent_used=percent_used,
                status=status,
                cost=cost,
                archive_id=archive_id,
                extruder=live_slot_extruder(printer_id, assign_ams_id, assign_tray_id),
            )
            db.add(history)

            handled_trays.add(key)
            results.append(
                {
                    "spool_id": spool.id,
                    "weight_used": round(weight_grams, 1),
                    "percent_used": percent_used,
                    "ams_id": assign_ams_id,
                    "tray_id": assign_tray_id,
                    "material": spool.material,
                    "cost": cost,
                    # AMS remain%-delta fallback has no 3MF slot — slot_id
                    # stays None so it is excluded from the colour rewrite.
                    "slot_id": None,
                    "color": _spool_color_to_hex(spool.rgba),
                }
            )
            booked_grams += weight_grams

            logger.info(
                "[UsageTracker] Spool %d consumed %.1fg (%d%%) on printer %d %s (AMS fallback, %s)",
                spool.id,
                weight_grams,
                percent_used,
                printer_id,
                tray_label,
                status,
            )
