"""Slice inputs that read printer telemetry, and the guard on what comes back.

``_run_slicer_with_fallback`` is one long pipeline. The two inputs it builds
from printer telemetry — the one planned filament map (#4074/#729) and the
nozzle flow per extruder (#438) — plus the check of the returned file live
here, so the route keeps reading as the steps of a slice.

Both inputs follow the same rule: they only read printers the caller may use,
narrowed to the target printer when one is named, and every doubt leaves the
slice exactly as it was before the field existed.
"""

from __future__ import annotations

import json
import logging

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.schemas.slicer import SliceRequest
from backend.app.services import nozzle_volume_type as nozzle_flow
from backend.app.services.slice_output_check import slicer_output_error

logger = logging.getLogger(__name__)


def _scope_allows(printer_scope: set[int] | frozenset[int] | None, target_printer_id: int | None):
    """The caller's printer scope, narrowed to the target printer when named."""

    def allows(printer_id: int) -> bool:
        if target_printer_id is not None and printer_id != target_printer_id:
            return False
        return printer_scope is None or printer_id in printer_scope

    return allows


async def plan_slice_filament_map(
    db: AsyncSession,
    *,
    request: SliceRequest,
    primary_bytes: bytes,
    presets: dict[str, str],
    filament_jsons: list[str],
    embedded: bool,
    is_3mf: bool,
    printer_scope: set[int] | frozenset[int] | None,
    target_printer_id: int | None,
) -> list[int] | None:
    """One planned filament map for the slice, or ``None`` to leave it alone.

    Two printers need it for two different reasons — the H2C's nozzle rack
    takes the side the spool is loaded on, every other dual-nozzle printer the
    side whose nozzle has the profile's size — and ``plan_filament_map``
    decides once which one applies. It reads printer telemetry, so only
    printers in the caller's scope and, when named, only the target printer.
    A Bambu Studio plate the user mapped by hand keeps that map: a planned one
    would overwrite it. A slice of all plates has no plate of its own, so any
    Manual plate map in the file blocks one map for all of them.
    """
    if embedded or not filament_jsons:
        return None
    from backend.app.services.filament_map import plan_filament_map, printer_profile_model

    used_slots: set[int] | None = None
    manual_plate_map = False
    if is_3mf:
        from backend.app.services.slicer_3mf_convert import (
            has_manual_plate_filament_map,
            plate_filament_slots,
        )

        manual_plate_map = has_manual_plate_filament_map(primary_bytes, request.plate or 0)
        if request.plate and not manual_plate_map:
            # Only the sliced plate's own slots count. For slice-all the slots
            # stay ``None``: a map narrowed to one plate's single filament
            # would force that choice onto every other plate.
            used_slots = (
                plate_filament_slots(
                    primary_bytes,
                    request.plate or 1,
                    process_profile_json=presets.get("process"),
                )
                or None
            )
    # An empty scope means the caller may not read printer telemetry at all, so
    # not even a printer lookup is started for the map.
    if manual_plate_map or not (printer_scope is None or printer_scope):
        return None
    return await plan_filament_map(
        db,
        target_model=printer_profile_model(presets["printer"]),
        printer_json=presets["printer"],
        filament_jsons=filament_jsons,
        allows=_scope_allows(printer_scope, target_printer_id),
        used_slots=used_slots,
    )


def profile_extruder_count(printer_json: str) -> int | None:
    """How many extruders a resolved printer profile has, or None if unreadable."""
    try:
        data = json.loads(printer_json)
    except (TypeError, ValueError):
        return None
    sizes = data.get("nozzle_diameter") if isinstance(data, dict) else None
    return len(sizes) if isinstance(sizes, list) and sizes else None


async def resolve_nozzle_volume_type(
    db: AsyncSession,
    *,
    request: SliceRequest,
    printer_json: str,
    embedded: bool,
    printer_scope: set[int] | frozenset[int] | None,
    target_printer_id: int | None,
) -> list[str] | None:
    """The nozzle flow to slice for, one per extruder, or ``None``.

    Without it the CLI slices every extruder for a Standard nozzle, and a
    printer with a High Flow or E3D High Flow nozzle warns that the file does
    not match it. The CLI indexes the list by extruder, so a list that does not
    fit the profile is refused here rather than sent. Left out, the flow is
    read from the printers the caller may use, the target printer when there is
    one. The embedded-settings path keeps the file's own flow, which the CLI
    leaves alone there.
    """
    if embedded or not printer_json:
        return None
    from backend.app.services.filament_map import printer_profile_model

    model = printer_profile_model(printer_json)
    if nozzle_flow.derives_flow_from_rack(model):
        # A hotend rack states each hotend's own flow, and the sidecar prefers
        # it over a per-extruder list (#709/#826): sending one would override
        # the rack. So a rack printer gets none, complete rack or not.
        return None
    if request.nozzle_volume_type is not None:
        extruders = profile_extruder_count(printer_json)
        if extruders is not None and len(request.nozzle_volume_type) != extruders:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"nozzle_volume_type has {len(request.nozzle_volume_type)} entries "
                    f"but the printer profile has {extruders} extruder(s)"
                ),
            )
        return list(request.nozzle_volume_type)
    if printer_scope is not None and not printer_scope:
        return None
    return await nozzle_flow.auto_nozzle_volume_type(
        db,
        target_model=model,
        printer_json=printer_json,
        allows=_scope_allows(printer_scope, target_printer_id),
    )


def guard_slicer_output(
    content: bytes,
    request: SliceRequest,
    embedded: bool,
    *,
    high_flow_profile: bool = False,
    nozzle_volume_type: list[str] | None = None,
    printer_json: str | None = None,
) -> None:
    """Refuse a slice result the printer would reject before it is stored.

    Bundled preset checks apply only while the selected profiles are in use.
    ``nozzle_volume_type`` is the flow the slice was cut for, and the profile's
    own declaration decides when the caller named none, so a sidecar that
    ignored the field cannot hand the printer a mismatched file (#438).
    """
    expected = nozzle_flow.expected_nozzle_volume_type(nozzle_volume_type, printer_json if high_flow_profile else None)
    printer = None if embedded else request.printer_preset
    output_error = slicer_output_error(
        content,
        export_3mf=bool(request.export_3mf),
        printer_preset_name=printer.id if printer is not None and printer.source == "standard" else None,
        filament_preset_names=[]
        if embedded
        else [ref.id if ref.source == "standard" else None for ref in request.filament_presets],
        expected_nozzle_volume_type=expected,
    )
    if output_error:
        logger.error("Refusing unsafe slicer output: %s", output_error)
        raise HTTPException(status_code=502, detail=output_error)
