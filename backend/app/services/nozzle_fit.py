"""Send the nozzle-size map when the profile's nozzle fits only one side (#729).

A dual-nozzle printer can carry two nozzle sizes, an X2D with 0.6 mm on the
left and 0.4 mm on the right. Without a ``filamentMap`` the slicers pick the
sides themselves: Bambu Studio's CLI puts every filament on extruder 1,
OrcaSlicer spreads them over both. A slice with "Bambu Lab X2D 0.6 nozzle"
therefore ended up with a filament on the 0.4 mm right nozzle although the
slice dialog showed "Auto: Left". The map is derived here from the printer
profiles sent to the slicer and the nozzle sizes the connected printers
report.

Only a map the sizes decide is sent: when one side has the profile's nozzle
size and the other another size, every filament is placed on the fitting
side, even when the slicer's default (all on extruder 1) would have been the
same. That is the #4054 fix — left to itself, OrcaSlicer may still choose the
other side. When both sides fit, or no printer reports its sizes, the slice
is sent exactly as before (no map).

A printer whose nozzles both fit, or whose sizes are unknown, has no say in
``fit_for_printers``: a slice without a target printer may print on any
connected printer of the model, and one that suits every map must not veto
the map another printer needs.

This module is the nozzle-size stage only. ``filament_map.plan_filament_map``
is the single planner that calls it, for every dual-nozzle model whose
extruders are not a nozzle rack; the constants shared between both stages
(``HOME_EXTRUDER``, ``AUX_EXTRUDER``, ``DEFAULT_PHYSICAL_EXTRUDER_MAP``,
``NOZZLE_RACK_MODELS``) live in ``filament_map``.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.printer import Printer
from backend.app.services.filament_map import (
    AUX_EXTRUDER,
    DEFAULT_PHYSICAL_EXTRUDER_MAP,
    HOME_EXTRUDER,
    is_nozzle_rack_model,
)
from backend.app.services.printer_manager import printer_manager

logger = logging.getLogger(__name__)

# PrintOps' ``PrinterState.nozzles`` is ordered [left, right]: the MQTT
# ``left_nozzle_*`` fields fill index 0. The ids used by
# ``physical_extruder_map`` and ``filament_map`` are the other way round —
# 0 is the right/main extruder, 1 the left/deputy.
_STATE_INDEX_TO_EXTRUDER_ID = (1, 0)

_NOZZLE_IN_NAME = re.compile(r"(\d+(?:\.\d+)?)\s*nozzle", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class FittedNozzle:
    """One nozzle as the printer reports it. ``extruder_id`` is the MQTT id."""

    extruder_id: int
    diameter: str | None


def _same_size(a: object, b: object) -> bool:
    try:
        return abs(float(str(a)) - float(str(b))) < 1e-6
    except (TypeError, ValueError):
        return False


def _size_in_name(profile: dict) -> str | None:
    """The nozzle size a stock preset's name states ("Bambu Lab H2D 0.4 nozzle")."""
    for key in ("printer_settings_id", "name", "inherits"):
        value = profile.get(key)
        match = _NOZZLE_IN_NAME.search(value) if isinstance(value, str) else None
        if match:
            return match.group(1)
    return None


def profile_extruders(printer_json: str, model: str | None = None) -> list[tuple[str, int]] | None:
    """``(nozzle size, MQTT extruder id)`` per slicer extruder, or None.

    A full profile states the sizes in ``nozzle_diameter``. A stock preset
    reaches the slice route as an ``inherits`` stub the sidecar expands later,
    so only its name is here: the size is read from it, once per extruder of
    ``model``. None when neither says, or when the profile is unreadable.
    """
    try:
        profile = json.loads(printer_json)
    except (TypeError, ValueError):
        return None
    if not isinstance(profile, dict):
        return None
    sizes = profile.get("nozzle_diameter")
    if not isinstance(sizes, list) or not sizes:
        from backend.app.utils.printer_models import is_dual_nozzle_model

        size = _size_in_name(profile)
        if size is None:
            return None
        sizes = [size, size] if is_dual_nozzle_model(model) else [size]
    if len(sizes) == 1:
        physical: list[object] = ["0"]
    else:
        physical = profile.get("physical_extruder_map") or list(DEFAULT_PHYSICAL_EXTRUDER_MAP)
        if not isinstance(physical, list) or len(physical) != len(sizes):
            return None
    out: list[tuple[str, int]] = []
    for size, mqtt_id in zip(sizes, physical, strict=True):
        try:
            out.append((str(size), int(str(mqtt_id))))
        except ValueError:
            return None
    return out


def fitted_nozzles(status: object, nozzle_count: int = 2) -> list[FittedNozzle]:
    """The nozzles a printer has fitted, from its live status.

    ``status.nozzles`` always has two entries, so a single-nozzle printer's
    second one is ignored. Its order is [left, right], while ``extruder_id``
    is the MQTT id (0 right, 1 left) that ``physical_extruder_map`` uses.
    """
    nozzles = getattr(status, "nozzles", None) or []
    out: list[FittedNozzle] = []
    for state_index, nozzle in enumerate(nozzles[: max(1, nozzle_count)]):
        extruder_id = _STATE_INDEX_TO_EXTRUDER_ID[state_index] if state_index < 2 else state_index
        diameter = str(getattr(nozzle, "nozzle_diameter", "") or "").strip() or None
        out.append(FittedNozzle(extruder_id, diameter))
    return out


def side_fits(printer_json: str, fitted: Sequence[FittedNozzle], model: str | None) -> dict[int, bool | None] | None:
    """Per 1-based slicer extruder: True when its nozzle is the profile's size,
    False when it is another size, None when the printer does not say.

    None for a profile without two extruders, or one this cannot read.
    """
    extruders = profile_extruders(printer_json, model)
    if extruders is None or len(extruders) != 2:
        return None
    by_id = {n.extruder_id: n for n in fitted}
    fits: dict[int, bool | None] = {}
    for index, (size, mqtt_id) in enumerate(extruders, start=1):
        nozzle = by_id.get(mqtt_id)
        fits[index] = None if nozzle is None or nozzle.diameter is None else _same_size(nozzle.diameter, size)
    return fits


def _sizes_decide(fits: dict[int, bool | None]) -> bool:
    """Whether one side has the profile's nozzle size and the other another size."""
    return sorted(v for v in fits.values() if v is not None) == [False, True]


def fit_filament_map(
    printer_json: str,
    filament_map: list[int] | None,
    filament_count: int,
    fitted: Sequence[FittedNozzle],
    *,
    model: str | None = None,
    used_slots: set[int] | None = None,
    locked: set[int] | frozenset[int] = frozenset(),
) -> list[int] | None:
    """``filament_map`` with every filament on a side of the profile's nozzle size.

    ``filament_map`` is the map so far, ``None`` when the slicer is left to
    pick the sides; it is then fitted as all on extruder 1. ``used_slots``
    are the 1-based slots the plate prints with, ``None`` for all; a stand-in
    for an unused slot stays where it is. ``locked`` are the 0-based
    filaments the caller placed by hand.

    Returns ``filament_map`` itself when nothing moves and the sizes leave
    the sides open, so a slice on a printer whose nozzles both fit is sent
    exactly as before. Without a map, when the sizes decide the side (one
    fits, the other does not), the fitted map is returned even when nothing
    moved: the slicer left to itself may put a filament on the other side
    (OrcaSlicer does, #4054).
    """
    fits = side_fits(printer_json, fitted, model)
    if fits is None or filament_count < 1:
        return filament_map
    base = list(filament_map) if filament_map else [HOME_EXTRUDER] * filament_count
    if len(base) != filament_count:
        return filament_map
    moved = list(base)
    for i, side in enumerate(base):
        if i in locked or (used_slots is not None and (i + 1) not in used_slots):
            continue
        other = AUX_EXTRUDER if side == HOME_EXTRUDER else HOME_EXTRUDER
        if fits.get(side) is False and fits.get(other) is True:
            moved[i] = other
    if moved != base or (filament_map is None and _sizes_decide(fits)):
        return moved
    return filament_map


def _constrains(printer_json: str, nozzles: Sequence[FittedNozzle], model: str | None) -> bool:
    """Whether a printer's nozzles rule out a side: one has another size than the profile's."""
    fits = side_fits(printer_json, nozzles, model)
    return fits is not None and any(v is False for v in fits.values())


async def fitted_nozzles_for(
    db: AsyncSession,
    *,
    target_model: str | None,
    allows: Callable[[int], bool],
) -> list[tuple[str, list[FittedNozzle]]]:
    """The fitted nozzles of each printer a dual-nozzle slice may print on.

    Every connected printer of the model, by name, that reports a size for
    each nozzle, among those ``allows`` lets through. Empty for any other
    model, a nozzle rack (H2C), when no such printer is connected, or on any
    error.
    """
    from backend.app.utils.printer_models import (
        is_dual_nozzle_model,
        normalize_printer_model,
        normalize_printer_model_id,
    )

    if not is_dual_nozzle_model(target_model) or is_nozzle_rack_model(target_model):
        return []
    found: list[tuple[str, list[FittedNozzle]]] = []
    try:
        model = normalize_printer_model(target_model) or normalize_printer_model_id(target_model) or target_model
        query = (
            select(Printer)
            .where(func.lower(Printer.model) == str(model).lower())
            .where(Printer.is_active == True)  # noqa: E712
            .order_by(Printer.name)
        )
        for printer in (await db.execute(query)).scalars().all():
            if not allows(printer.id):
                continue
            status = printer_manager.get_status(printer.id)
            if status is None or not status.connected:
                continue
            nozzles = fitted_nozzles(status, 2)
            if len(nozzles) == 2 and all(n.diameter for n in nozzles):
                found.append((printer.name, nozzles))
    except Exception as exc:
        logger.warning("Fitted nozzle sizes not read, slicing with the map as it is: %s", exc)
        return []
    return found


def fit_for_printers(
    printer_json: str,
    filament_map: list[int] | None,
    filament_count: int,
    printers: Sequence[tuple[str, Sequence[FittedNozzle]]],
    **kwargs,
) -> list[int] | None:
    """``fit_filament_map`` for every printer the slice may print on, when they agree.

    A slice without a target printer may print on any of them. When their
    nozzles call for different sides, no one map suits them all, so the map
    stays as it is. A printer whose nozzles both fit, or whose sizes are
    unknown, suits any map and has no say (#4054).
    """
    model = kwargs.get("model")
    deciding = [(name, nozzles) for name, nozzles in printers if _constrains(printer_json, nozzles, model)]
    fitted = [
        fit_filament_map(printer_json, filament_map, filament_count, nozzles, **kwargs) for _, nozzles in deciding
    ]
    if not fitted or any(f != fitted[0] for f in fitted[1:]):
        return filament_map
    return fitted[0]
