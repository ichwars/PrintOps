"""Maintenance tracking API routes."""

import csv
import logging
from contextlib import aclosing
from datetime import datetime, timezone
from io import StringIO

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.core.auth import OwnershipAccess, RequirePermissionIfAuthEnabled, require_permission_with_key
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.models.maintenance import MaintenanceHistory, MaintenanceType, PrinterMaintenance
from backend.app.models.printer import Printer
from backend.app.models.user import User
from backend.app.schemas.maintenance import (
    MaintenanceHistoryResponse,
    MaintenanceStatus,
    MaintenanceTypeCreate,
    MaintenanceTypeResponse,
    MaintenanceTypeUpdate,
    PerformMaintenanceRequest,
    PrinterMaintenanceHistoryResponse,
    PrinterMaintenanceOverview,
    PrinterMaintenanceResponse,
    PrinterMaintenanceUpdate,
    UncountedPrintsResponse,
)
from backend.app.services.maintenance_print_counter import (
    confirmed_prints_count,
    get_confirmed_prints,
    get_uncounted_prints,
)
from backend.app.services.notification_service import notification_service
from backend.app.utils.printer_models import get_rod_type, normalize_printer_model_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/maintenance", tags=["maintenance"])

# Default maintenance types
DEFAULT_MAINTENANCE_TYPES = [
    # Carbon rod models only (X1/P1)
    # Note: carbon rods must NOT be lubricated — they use plain bearings
    # and lubrication degrades print quality. Only cleaning is offered.
    {
        "name": "Clean Carbon Rods",
        "description": "Wipe carbon rods with a dry cloth",
        "default_interval_hours": 100.0,
        "icon": "Sparkles",
    },
    # Steel rod models only (P2S)
    {
        "name": "Lubricate Steel Rods",
        "description": "Apply lubricant to steel rods for smooth motion",
        "default_interval_hours": 50.0,
        "icon": "Droplet",
    },
    {
        "name": "Clean Steel Rods",
        "description": "Wipe steel rods with a dry cloth",
        "default_interval_hours": 100.0,
        "icon": "Sparkles",
    },
    # Linear rail models only (A1/H2)
    {
        "name": "Lubricate Linear Rails",
        "description": "Apply lubricant to linear rails for smooth motion",
        "default_interval_hours": 50.0,
        "icon": "Droplet",
    },
    {
        "name": "Clean Linear Rails",
        "description": "Wipe linear rails with a dry cloth to remove dust and debris",
        "default_interval_hours": 100.0,
        "icon": "Sparkles",
    },
    # Universal (all models)
    {
        "name": "Clean Nozzle/Hotend",
        "description": "Clean nozzle exterior and perform cold pull if needed",
        "default_interval_hours": 100.0,
        "icon": "Flame",
    },
    {
        "name": "Check Belt Tension",
        "description": "Verify and adjust belt tension for X/Y axes",
        "default_interval_hours": 200.0,
        "icon": "Ruler",
    },
    {
        "name": "Clean Build Plate",
        "description": "Deep clean build plate with IPA or soap",
        "default_interval_hours": 25.0,
        "icon": "Square",
    },
    {
        "name": "Check PTFE Tube",
        "description": "Inspect PTFE tube for wear or discoloration",
        "default_interval_hours": 500.0,
        "icon": "Cable",
    },
]

# H3C tasks, from Bambu's H3C and AMS 3H maintenance guides. Those give an
# interval only for the air filter (1440 h of printing); the others follow
# Bambu's H2C table (/en/h2c/maintenance/period-maintenance), and the AMS 3H
# ones, which have none published, use conservative defaults. All intervals are
# editable per printer.
_H3C_WIKI = "https://wiki.bambulab.com/en/h3c"
H3C_MAINTENANCE_TYPES = [
    {
        "name": "Lubricate X/Y Rails (H3C)",
        "description": "Wipe old oil and dust off the X and Y guide rails, put a drop of lubricant oil along "
        "each (oil only, no grease), then run Vibration Compensation",
        "default_interval_hours": 30.0,
        "interval_type": "days",
        "icon": "Droplet",
        "wiki_url": f"{_H3C_WIKI}/maintenance/lubricate-x-y-z-axis",
    },
    {
        "name": "Grease Z Screws (H3C)",
        "description": "Wipe and lightly grease all three Z lead screws, wipe and oil the Z linear rods, "
        "then run Vibration Compensation",
        "default_interval_hours": 90.0,
        "interval_type": "days",
        "icon": "Droplet",
        "wiki_url": f"{_H3C_WIKI}/maintenance/lubricate-x-y-z-axis",
    },
    {
        "name": "Oil XY Idler Pulleys (H3C)",
        "description": "Wipe the 12 XY idler pulleys and oil their bearings; sooner if the toolhead gets noisy",
        "default_interval_hours": 90.0,
        "interval_type": "days",
        "icon": "Cog",
        "wiki_url": f"{_H3C_WIKI}/maintenance/idle-gear",
    },
    {
        "name": "Grease Toolhead (H3C)",
        "description": "Take off the toolhead front-left cover, grease the pitch change cam and the ToolLock pin, "
        "and turn both motors with the release socket to spread it",
        "default_interval_hours": 90.0,
        "interval_type": "days",
        "icon": "Wrench",
        "wiki_url": f"{_H3C_WIKI}/maintenance/periodic-maintenance",
    },
    {
        "name": "Oil SwapTek Rack (H3C)",
        "description": "Wipe both ends of the SwapTek rack hanger, add a drop of lubricating oil to each bearing "
        "and push the hanger up and down",
        "default_interval_hours": 30.0,
        "interval_type": "days",
        "icon": "Layers",
        "wiki_url": f"{_H3C_WIKI}/maintenance/periodic-maintenance",
    },
    {
        "name": "Clean Hotends (H3C)",
        "description": "Fetch each hotend, heat it above the filament's softening point and wipe it "
        "with the nozzle cleaning sponge",
        "default_interval_hours": 100.0,
        "interval_type": "hours",
        "icon": "Flame",
        "wiki_url": f"{_H3C_WIKI}/maintenance/periodic-maintenance",
    },
    {
        "name": "Clean Extruder Wheel (H3C)",
        "description": "Check the toolhead extruder wheel for filament debris and brush it clean",
        "default_interval_hours": 7.0,
        "interval_type": "days",
        "icon": "CircleDot",
        "wiki_url": f"{_H3C_WIKI}/troubleshooting/extruder-cleaning-guide",
    },
    {
        "name": "Clean Cameras (H3C)",
        "description": "Wipe the live view, toolhead and BirdsEye camera lenses with a cleaning wipe",
        "default_interval_hours": 90.0,
        "interval_type": "days",
        "icon": "Target",
        "wiki_url": f"{_H3C_WIKI}/maintenance/periodic-maintenance",
    },
    {
        "name": "Clean Fans (H3C)",
        "description": "Brush the dust off the part cooling, hotend cooling and chamber cooling fans",
        "default_interval_hours": 90.0,
        "interval_type": "days",
        "icon": "Fan",
        "wiki_url": f"{_H3C_WIKI}/maintenance/periodic-maintenance",
    },
    {
        "name": "Replace Air Filter (H3C)",
        "description": "Bambu rates the filter for 1440 hours of printing (about 60 days)",
        "default_interval_hours": 1440.0,
        "interval_type": "hours",
        "icon": "Filter",
        "wiki_url": f"{_H3C_WIKI}/maintenance/replace-air-filter",
    },
    {
        "name": "Check Filament Tubes (H3C)",
        "description": "Look for tubes bent out of shape behind the purge wiper and for worn AMS 3H tubes; "
        "straighten or replace them",
        "default_interval_hours": 500.0,
        "interval_type": "hours",
        "icon": "Cable",
        "wiki_url": f"{_H3C_WIKI}/maintenance/periodic-maintenance",
    },
    {
        "name": "AMS 3H: Check Desiccant",
        "description": "Check the desiccant on the drying chamber cover; dry or replace it when it is spent",
        "default_interval_hours": 30.0,
        "interval_type": "days",
        "icon": "Wind",
        "wiki_url": f"{_H3C_WIKI}/maintenance/ams_3h",
    },
    {
        "name": "AMS 3H: Inlets & Gears",
        "description": "Clear filament debris from the inlet funnels, grease the loading gears and the "
        "air inlet/outlet flap gears",
        "default_interval_hours": 90.0,
        "interval_type": "days",
        "icon": "Box",
        "wiki_url": f"{_H3C_WIKI}/maintenance/ams_3h",
    },
    {
        "name": "AMS 3H: Clean Dryer Fans",
        "description": "Unload all filament, lift the AMS 3H off and brush the dust off the heating unit fans",
        "default_interval_hours": 180.0,
        "interval_type": "days",
        "icon": "Thermometer",
        "wiki_url": f"{_H3C_WIKI}/maintenance/ams_3h",
    },
]
# System types of one model (short name): seeded and listed only while a
# printer of that model exists, so other installs see just the defaults above.
MODEL_MAINTENANCE_TYPES: dict[str, list[dict]] = {"H3C": H3C_MAINTENANCE_TYPES}
_MODEL_ONLY_TYPES: dict[str, str] = {t["name"]: m for m, types in MODEL_MAINTENANCE_TYPES.items() for t in types}

_H3C_MODELS = frozenset(["H3C"])
# Generic system types a model's own one replaces there. The H3C runs on
# metal linear rods (rods class), so its own X/Y-rail tasks replace BOTH
# the generic rail tasks and the generic steel-rod tasks.
_REPLACED_ON_MODELS: dict[str, frozenset[str]] = {
    "Lubricate Linear Rails": _H3C_MODELS,  # -> X/Y rails + Z lead screws
    "Clean Linear Rails": _H3C_MODELS,  # -> X/Y rails (wiped before oiling)
    "Lubricate Steel Rods": _H3C_MODELS,  # same physical X/Y rods
    "Clean Steel Rods": _H3C_MODELS,
    "Clean Nozzle/Hotend": _H3C_MODELS,  # -> Clean Hotends
    "Check PTFE Tube": _H3C_MODELS,  # -> Check Filament Tubes
}

# System types that only apply to printers with a specific rod/rail type.
# "carbon" = X1/P1 series (carbon rods), "steel_rod" = P2S (steel rods),
# "linear_rail" = A1/H2 series. Types not listed here apply to all printers.
_ROD_TYPE_REQUIREMENTS: dict[str, str] = {
    "Clean Carbon Rods": "carbon",
    "Lubricate Steel Rods": "steel_rod",
    "Clean Steel Rods": "steel_rod",
    "Lubricate Linear Rails": "linear_rail",
    "Clean Linear Rails": "linear_rail",
}


def _short_model(printer_model: str | None) -> str:
    """ "N10" or "H3C" -> "H3C": the short name, uppercase, no spaces or dashes."""
    if not printer_model:
        return ""
    short = normalize_printer_model_id(printer_model.strip()) or ""
    return short.upper().replace(" ", "").replace("-", "")


def _should_apply_to_printer(type_name: str, printer_model: str | None) -> bool:
    """Check if a system maintenance type should apply to a given printer model."""
    model = _short_model(printer_model)
    only_on = _MODEL_ONLY_TYPES.get(type_name)
    if only_on is not None:
        return model == only_on
    if model in _REPLACED_ON_MODELS.get(type_name, frozenset()):
        return False

    rod_requirement = _ROD_TYPE_REQUIREMENTS.get(type_name)
    if rod_requirement is None:
        return True  # Not model-specific, applies to all

    rod_type = get_rod_type(printer_model)
    if rod_type is None:
        # Unknown model — default to carbon rods (legacy behavior)
        return rod_requirement == "carbon"

    return rod_type == rod_requirement


async def get_printer_total_hours(db: AsyncSession, printer_id: int) -> float:
    """Calculate total active hours for a printer from runtime counter plus offset.

    Uses the runtime_seconds counter which tracks actual machine active time
    (RUNNING state only — paused time is excluded since maintenance intervals
    measure mechanical wear, not wall-clock active time, see #1521).
    """
    # Get printer runtime and offset
    result = await db.execute(
        select(Printer.runtime_seconds, Printer.print_hours_offset).where(Printer.id == printer_id)
    )
    row = result.one_or_none()
    if not row:
        return 0.0

    runtime_seconds = row[0] or 0
    offset = row[1] or 0.0

    runtime_hours = runtime_seconds / 3600.0
    return runtime_hours + offset


async def _printer_models_present(db: AsyncSession) -> set[str]:
    """The short model names of the printers this install has."""
    models = (await db.execute(select(Printer.model).distinct())).scalars().all()
    return {_short_model(m) for m in models if m}


def _hidden_model_type(maint_type: MaintenanceType, models_present: set[str]) -> bool:
    """A model's own system type while no printer of that model exists."""
    model = _MODEL_ONLY_TYPES.get(maint_type.name)
    return bool(maint_type.is_system) and model is not None and model not in models_present


async def ensure_default_types(db: AsyncSession) -> None:
    """Ensure default maintenance types exist, remove stale/duplicate ones."""
    query = select(MaintenanceType).where(MaintenanceType.is_system.is_(True)).order_by(MaintenanceType.id)
    existing = (await db.scalars(query)).all()
    models_present = await _printer_models_present(db)
    wanted = DEFAULT_MAINTENANCE_TYPES + [
        type_def for model, types in MODEL_MAINTENANCE_TYPES.items() if model in models_present for type_def in types
    ]
    # A model's types are kept (hidden) while no printer of it exists.
    default_names = {t["name"] for t in DEFAULT_MAINTENANCE_TYPES} | set(_MODEL_ONLY_TYPES)
    if len(existing) == len(default_names) and {item.name for item in existing} == default_names:
        return

    # Serialize first-use initialization across dashboard readers and the
    # background checker. Re-read after locking so both use the same type ids.
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtext('printops.maintenance_types'))"))
    else:
        await db.execute(text("UPDATE maintenance_types SET id = id WHERE 0"))
    existing = (await db.scalars(query)).all()

    # Remove stale system types no longer in defaults (e.g. renamed types)
    # and deduplicate: if concurrent requests created the same type twice,
    # keep only the first (lowest id) and delete the rest.
    seen_names: set[str] = set()
    for t in existing:
        if t.name not in default_names or t.name in seen_names:
            await db.delete(t)
        else:
            seen_names.add(t.name)

    # Create any missing default types
    for type_def in wanted:
        if type_def["name"] not in seen_names:
            new_type = MaintenanceType(
                name=type_def["name"],
                description=type_def["description"],
                default_interval_hours=type_def["default_interval_hours"],
                interval_type=type_def.get("interval_type", "hours"),
                icon=type_def["icon"],
                wiki_url=type_def.get("wiki_url"),
                is_system=True,
            )
            db.add(new_type)

    await db.commit()


# ============== Maintenance Types ==============


@router.get("/types", response_model=list[MaintenanceTypeResponse])
async def get_maintenance_types(
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.MAINTENANCE_READ),
):
    """Get all maintenance types."""
    await ensure_default_types(db)
    result = await db.execute(
        select(MaintenanceType)
        .where(MaintenanceType.is_deleted.is_(False))
        .order_by(MaintenanceType.is_system.desc(), MaintenanceType.name)
    )
    models_present = await _printer_models_present(db)
    return [t for t in result.scalars().all() if not _hidden_model_type(t, models_present)]


@router.post("/types", response_model=MaintenanceTypeResponse)
async def create_maintenance_type(
    data: MaintenanceTypeCreate,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.MAINTENANCE_CREATE),
):
    """Create a custom maintenance type."""
    new_type = MaintenanceType(
        name=data.name,
        description=data.description,
        default_interval_hours=data.default_interval_hours,
        interval_type=data.interval_type,
        icon=data.icon,
        wiki_url=data.wiki_url,
        is_system=False,
    )
    db.add(new_type)
    await db.commit()
    await db.refresh(new_type)
    return new_type


@router.patch("/types/{type_id}", response_model=MaintenanceTypeResponse)
async def update_maintenance_type(
    type_id: int,
    data: MaintenanceTypeUpdate,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.MAINTENANCE_UPDATE),
):
    """Update a maintenance type."""
    result = await db.execute(select(MaintenanceType).where(MaintenanceType.id == type_id))
    maint_type = result.scalar_one_or_none()
    if not maint_type:
        raise HTTPException(status_code=404, detail="Maintenance type not found")

    update_data = data.model_dump(exclude_unset=True)
    if maint_type.is_system and any(
        key in update_data and update_data[key] != getattr(maint_type, key) for key in ("name", "description")
    ):
        raise HTTPException(status_code=400, detail="Cannot change name or description of system maintenance types")
    if update_data.get("interval_type") == "prints" and maint_type.interval_type != "prints":
        inherited_count = confirmed_prints_count(PrinterMaintenance.printer_id).correlate(PrinterMaintenance)
        await db.execute(
            update(PrinterMaintenance)
            .where(
                PrinterMaintenance.maintenance_type_id == maint_type.id,
                or_(PrinterMaintenance.custom_interval_type.is_(None), PrinterMaintenance.custom_interval_type == ""),
            )
            .values(last_performed_prints=inherited_count.scalar_subquery())
        )
    for key, value in update_data.items():
        setattr(maint_type, key, value)

    await db.commit()
    await db.refresh(maint_type)
    return maint_type


@router.delete("/types/{type_id}")
async def delete_maintenance_type(
    type_id: int,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.MAINTENANCE_DELETE),
):
    """Delete a maintenance type."""
    result = await db.execute(select(MaintenanceType).where(MaintenanceType.id == type_id))
    maint_type = result.scalar_one_or_none()
    if not maint_type:
        raise HTTPException(status_code=404, detail="Maintenance type not found")

    if maint_type.is_system:
        maint_type.is_deleted = True
        await db.commit()
        return {"status": "deleted"}

    await db.delete(maint_type)
    await db.commit()
    return {"status": "deleted"}


@router.post("/types/restore-defaults")
async def restore_default_maintenance_types(
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.MAINTENANCE_DELETE),
):
    """Restore deleted default maintenance types."""
    await ensure_default_types(db)
    result = await db.execute(
        select(MaintenanceType).where(MaintenanceType.is_system.is_(True)).where(MaintenanceType.is_deleted.is_(True))
    )
    deleted_types = result.scalars().all()
    for maint_type in deleted_types:
        maint_type.is_deleted = False

    await db.commit()
    return {"restored": len(deleted_types)}


# ============== Printer Maintenance ==============


async def _get_or_create_maintenance_item(
    db: AsyncSession, printer_id: int, type_id: int, *, initial_prints: int = 0
) -> tuple[PrinterMaintenance, bool]:
    item = PrinterMaintenance(
        printer_id=printer_id,
        maintenance_type_id=type_id,
        enabled=True,
        last_performed_hours=0.0,
        last_performed_prints=initial_prints,
    )
    try:
        async with db.begin_nested():
            db.add(item)
            await db.flush()
    except IntegrityError:
        existing = await db.scalar(
            select(PrinterMaintenance).where(
                PrinterMaintenance.printer_id == printer_id,
                PrinterMaintenance.maintenance_type_id == type_id,
            )
        )
        if existing is None:
            raise
        return existing, False
    return item, True


def _start_model_task_clock(item: PrinterMaintenance, maint_type: MaintenanceType, printer: Printer, now) -> None:
    """Count a model's own task from when the printer was added, not from "never".

    Otherwise a new printer's calendar tasks all open as overdue. Fills only an
    empty last_performed_at and writes no history row.
    """
    if maint_type.name in _MODEL_ONLY_TYPES and item.last_performed_at is None:
        item.last_performed_at = printer.created_at or now.replace(tzinfo=None)


async def _get_printer_maintenance_internal(
    printer_id: int,
    db: AsyncSession,
    commit: bool = True,
) -> PrinterMaintenanceOverview:
    """Internal helper to get maintenance overview for a specific printer."""
    await ensure_default_types(db)

    # Get printer
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(status_code=404, detail="Printer not found")

    total_hours = await get_printer_total_hours(db, printer_id)

    # Get all maintenance types
    result = await db.execute(select(MaintenanceType).where(MaintenanceType.is_deleted.is_(False)))
    all_types = result.scalars().all()

    # Get printer's maintenance items
    result = await db.execute(
        select(PrinterMaintenance)
        .where(PrinterMaintenance.printer_id == printer_id)
        .options(selectinload(PrinterMaintenance.maintenance_type))
    )
    existing_items = {item.maintenance_type_id: item for item in result.scalars().all()}

    has_print_intervals = any(
        (item.custom_interval_type or item.maintenance_type.interval_type) == "prints"
        for item in existing_items.values()
    ) or any(maint_type.is_system and maint_type.interval_type == "prints" for maint_type in all_types)
    total_prints = await get_confirmed_prints(db, printer_id) if has_print_intervals else 0

    maintenance_items = []
    due_count = 0
    warning_count = 0

    now = datetime.now(timezone.utc)

    for maint_type in all_types:
        # Skip system types that don't apply to this printer model
        # (e.g., "Clean Carbon Rods" for H2D which has steel rods)
        if maint_type.is_system and not _should_apply_to_printer(maint_type.name, printer.model):
            continue

        item = existing_items.get(maint_type.id)
        default_interval_type = getattr(maint_type, "interval_type", "hours") or "hours"

        if item is None:
            if not maint_type.is_system:
                continue
            initial_prints = total_prints if default_interval_type == "prints" else 0
            item, _ = await _get_or_create_maintenance_item(
                db, printer_id, maint_type.id, initial_prints=initial_prints
            )

        _start_model_task_clock(item, maint_type, printer, now)
        interval = item.custom_interval_hours or maint_type.default_interval_hours
        interval_type = item.custom_interval_type or default_interval_type
        enabled = item.enabled
        last_performed_hours = item.last_performed_hours
        last_performed_at = item.last_performed_at
        item_id = item.id

        hours_since = total_hours - last_performed_hours
        hours_until = 0.0
        days_since = days_until = None
        prints_since = prints_until = None

        if last_performed_at and last_performed_at.tzinfo is None:
            last_performed_at = last_performed_at.replace(tzinfo=timezone.utc)

        if interval_type == "prints":
            prints_since = max(0, total_prints - item.last_performed_prints)
            prints_until = remaining = interval - prints_since
        elif interval_type == "days":
            days_since = (now - last_performed_at).total_seconds() / 86400.0 if last_performed_at else interval + 1
            days_until = remaining = interval - days_since
        else:
            hours_until = remaining = interval - hours_since

        is_due = remaining <= 0
        is_warning = not is_due and remaining <= interval * 0.1

        if enabled:
            if is_due:
                due_count += 1
            elif is_warning:
                warning_count += 1

        maintenance_items.append(
            MaintenanceStatus(
                id=item_id,
                printer_id=printer_id,
                printer_name=printer.name,
                printer_model=printer.model,
                maintenance_type_id=maint_type.id,
                maintenance_type_name=maint_type.name,
                maintenance_type_is_system=maint_type.is_system,
                maintenance_type_icon=maint_type.icon,
                maintenance_type_wiki_url=getattr(maint_type, "wiki_url", None),
                enabled=enabled,
                interval_hours=interval,
                interval_type=interval_type,
                current_hours=total_hours,
                hours_since_maintenance=hours_since,
                hours_until_due=hours_until,
                days_since_maintenance=days_since,
                days_until_due=days_until,
                prints_since_maintenance=prints_since,
                prints_until_due=prints_until,
                is_due=is_due,
                is_warning=is_warning,
                last_performed_at=last_performed_at,
            )
        )

    if commit:
        await db.commit()

    uncounted = await get_uncounted_prints(db, printer_id)
    return PrinterMaintenanceOverview(
        printer_id=printer_id,
        printer_name=printer.name,
        printer_model=printer.model,
        total_print_hours=total_hours,
        maintenance_items=maintenance_items,
        due_count=due_count,
        warning_count=warning_count,
        prints_uncounted=UncountedPrintsResponse(
            total=uncounted.total,
            ended_offline=uncounted.ended_offline,
            unmeasured_duration=uncounted.unmeasured_duration,
            unmatched_start=uncounted.unmatched_start,
            unknown_legacy=uncounted.unknown_legacy,
        ),
    )


@router.get("/printers/{printer_id}", response_model=PrinterMaintenanceOverview)
async def get_printer_maintenance(
    printer_id: int,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.MAINTENANCE_READ),
):
    """Get maintenance overview for a specific printer."""
    return await _get_printer_maintenance_internal(printer_id, db, commit=True)


@router.get("/overview", response_model=list[PrinterMaintenanceOverview])
async def get_all_maintenance_overview(
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.MAINTENANCE_READ),
):
    """Get maintenance overview for all active printers."""
    await ensure_default_types(db)

    result = await db.execute(select(Printer).where(Printer.is_active.is_(True)))
    printers = result.scalars().all()

    overviews = []
    for printer in printers:
        # Don't commit after each printer, commit once at the end
        overview = await _get_printer_maintenance_internal(printer.id, db, commit=False)
        overviews.append(overview)

    # Commit any new maintenance items created
    await db.commit()

    return overviews


@router.patch("/items/{item_id}", response_model=PrinterMaintenanceResponse)
async def update_printer_maintenance(
    item_id: int,
    data: PrinterMaintenanceUpdate,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.MAINTENANCE_UPDATE),
):
    """Update a printer maintenance item (e.g., custom interval, enabled)."""
    result = await db.execute(
        select(PrinterMaintenance)
        .where(PrinterMaintenance.id == item_id)
        .options(selectinload(PrinterMaintenance.maintenance_type))
    )
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Maintenance item not found")

    update_data = data.model_dump(exclude_unset=True)
    current_unit = item.custom_interval_type or item.maintenance_type.interval_type
    new_unit = update_data.get("custom_interval_type", item.custom_interval_type) or item.maintenance_type.interval_type
    if current_unit != "prints" and new_unit == "prints":
        item.last_performed_prints = await get_confirmed_prints(db, item.printer_id)
    for key, value in update_data.items():
        setattr(item, key, value)

    await db.commit()
    await db.refresh(item)
    return item


@router.post("/printers/{printer_id}/assign/{type_id}", response_model=PrinterMaintenanceResponse)
async def assign_maintenance_type(
    printer_id: int,
    type_id: int,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.MAINTENANCE_CREATE),
):
    """Assign a maintenance type to a specific printer (for custom types)."""
    # Verify printer exists
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(status_code=404, detail="Printer not found")

    # Verify maintenance type exists
    result = await db.execute(select(MaintenanceType).where(MaintenanceType.id == type_id))
    maint_type = result.scalar_one_or_none()
    if not maint_type:
        raise HTTPException(status_code=404, detail="Maintenance type not found")

    initial_prints = await get_confirmed_prints(db, printer_id) if maint_type.interval_type == "prints" else 0
    item, created = await _get_or_create_maintenance_item(db, printer_id, type_id, initial_prints=initial_prints)
    if not created:
        raise HTTPException(status_code=400, detail="Maintenance type already assigned to this printer")
    await db.commit()

    # Re-fetch with relationship loaded for response serialization
    from sqlalchemy.orm import selectinload

    result = await db.execute(
        select(PrinterMaintenance)
        .options(selectinload(PrinterMaintenance.maintenance_type))
        .where(PrinterMaintenance.id == item.id)
    )
    item = result.scalar_one()

    return item


@router.delete("/items/{item_id}")
async def remove_maintenance_item(
    item_id: int,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.MAINTENANCE_DELETE),
):
    """Remove a maintenance item (unassign a custom type from a printer)."""
    result = await db.execute(
        select(PrinterMaintenance)
        .where(PrinterMaintenance.id == item_id)
        .options(selectinload(PrinterMaintenance.maintenance_type))
    )
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Maintenance item not found")

    # Only allow removing custom (non-system) types
    if item.maintenance_type.is_system:
        raise HTTPException(status_code=400, detail="Cannot remove system maintenance types")

    await db.delete(item)
    await db.commit()

    return {"status": "removed"}


@router.post("/items/{item_id}/perform", response_model=MaintenanceStatus)
async def perform_maintenance(
    item_id: int,
    data: PerformMaintenanceRequest,
    db: AsyncSession = DB_SESSION,
    user: User | None = RequirePermissionIfAuthEnabled(Permission.MAINTENANCE_UPDATE),
):
    """Mark maintenance as performed (reset the counter)."""
    result = await db.execute(
        select(PrinterMaintenance)
        .where(PrinterMaintenance.id == item_id)
        .options(selectinload(PrinterMaintenance.maintenance_type))
    )
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Maintenance item not found")

    # Get printer for name
    result = await db.execute(select(Printer).where(Printer.id == item.printer_id))
    printer = result.scalar_one()

    # Get current hours
    current_hours = await get_printer_total_hours(db, item.printer_id)

    # Create history entry
    history = MaintenanceHistory(
        printer_maintenance_id=item.id,
        hours_at_maintenance=current_hours,
        notes=data.notes,
        performed_by=user.username if user is not None else None,
        printer_name_at_reset=printer.name,
        task_name_at_reset=item.maintenance_type.name,
    )
    db.add(history)

    # Update item
    item.last_performed_at = datetime.now(timezone.utc)
    item.last_performed_hours = current_hours
    interval_type = item.custom_interval_type or item.maintenance_type.interval_type or "hours"
    if interval_type == "prints":
        item.last_performed_prints = await get_confirmed_prints(db, item.printer_id)

    await db.commit()

    # MQTT relay - publish maintenance reset
    try:
        from backend.app.services.mqtt_relay import mqtt_relay

        await mqtt_relay.on_maintenance_reset(
            printer_id=item.printer_id,
            printer_name=printer.name,
            maintenance_type=item.maintenance_type.name,
        )
    except Exception:
        pass  # Don't fail if MQTT fails

    # Calculate status
    interval = item.custom_interval_hours or item.maintenance_type.default_interval_hours
    hours_since = current_hours - item.last_performed_hours
    hours_until = interval - hours_since

    return MaintenanceStatus(
        id=item.id,
        printer_id=item.printer_id,
        printer_name=printer.name,
        printer_model=printer.model,
        maintenance_type_id=item.maintenance_type_id,
        maintenance_type_name=item.maintenance_type.name,
        maintenance_type_is_system=item.maintenance_type.is_system,
        maintenance_type_icon=item.maintenance_type.icon,
        maintenance_type_wiki_url=getattr(item.maintenance_type, "wiki_url", None),
        enabled=item.enabled,
        interval_hours=interval,
        interval_type=interval_type,
        current_hours=current_hours,
        hours_since_maintenance=hours_since,
        hours_until_due=hours_until if interval_type == "hours" else 0,
        days_since_maintenance=0 if interval_type == "days" else None,
        days_until_due=interval if interval_type == "days" else None,
        prints_since_maintenance=0 if interval_type == "prints" else None,
        prints_until_due=interval if interval_type == "prints" else None,
        is_due=False,
        is_warning=False,
        last_performed_at=item.last_performed_at,
    )


@router.get("/items/{item_id}/history", response_model=list[MaintenanceHistoryResponse])
async def get_maintenance_history(
    item_id: int,
    db: AsyncSession = DB_SESSION,
    access: OwnershipAccess = Depends(require_permission_with_key(Permission.MAINTENANCE_READ)),
):
    """Get maintenance history for a specific item on a permitted printer."""
    query = (
        select(MaintenanceHistory)
        .join(PrinterMaintenance)
        .where(PrinterMaintenance.id == item_id)
        .order_by(MaintenanceHistory.performed_at.desc(), MaintenanceHistory.id.desc())
    )
    if access.printer_ids is not None:
        query = query.where(PrinterMaintenance.printer_id.in_(access.printer_ids))
    return (await db.scalars(query)).all()


def _literal_csv_text(value: str | None) -> str:
    if value and (value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@"))):
        return "'" + value
    return value or ""


async def _visible_history_rows(db: AsyncSession, access: OwnershipAccess, printer_id: int | None):
    """Stream retained resets for visible tasks on permitted active printers."""
    query = (
        select(
            MaintenanceHistory.id,
            Printer.id.label("printer_id"),
            Printer.name.label("printer_name"),
            Printer.model,
            PrinterMaintenance.id.label("maintenance_item_id"),
            MaintenanceType.id.label("maintenance_type_id"),
            MaintenanceType.name.label("maintenance_type_name"),
            MaintenanceType.is_system,
            MaintenanceHistory.performed_at,
            MaintenanceHistory.hours_at_maintenance,
            MaintenanceHistory.notes,
            MaintenanceHistory.performed_by,
            MaintenanceHistory.printer_name_at_reset,
            MaintenanceHistory.task_name_at_reset,
        )
        .select_from(MaintenanceHistory)
        .join(PrinterMaintenance, PrinterMaintenance.id == MaintenanceHistory.printer_maintenance_id)
        .join(Printer, Printer.id == PrinterMaintenance.printer_id)
        .join(MaintenanceType, MaintenanceType.id == PrinterMaintenance.maintenance_type_id)
        .where(Printer.is_active.is_(True), MaintenanceType.is_deleted.is_(False))
        .order_by(MaintenanceHistory.performed_at.desc(), MaintenanceHistory.id.desc())
    )
    if (printer_ids := access.printer_ids) is not None:
        query = query.where(Printer.id.in_(printer_ids))
    if printer_id is not None:
        query = query.where(Printer.id == printer_id)
    rows = await db.stream(query.execution_options(yield_per=100))
    try:
        async for row in rows:
            if not row.is_system or _should_apply_to_printer(row.maintenance_type_name, row.model):
                yield row
    finally:
        await rows.close()


@router.get("/history", response_model=list[PrinterMaintenanceHistoryResponse])
async def list_printer_maintenance_history(
    printer_id: int = Query(gt=0),
    access: OwnershipAccess = Depends(require_permission_with_key(Permission.MAINTENANCE_READ)),
    db: AsyncSession = DB_SESSION,
):
    """Return the latest fifty visible maintenance resets on a printer."""
    history = []
    async with aclosing(_visible_history_rows(db, access, printer_id)) as rows:
        async for row in rows:
            history.append(
                PrinterMaintenanceHistoryResponse(
                    id=row.id,
                    printer_id=row.printer_id,
                    printer_name=row.printer_name_at_reset or row.printer_name,
                    printer_maintenance_id=row.maintenance_item_id,
                    maintenance_type_name=row.task_name_at_reset or row.maintenance_type_name,
                    maintenance_type_is_system=row.is_system,
                    performed_at=row.performed_at,
                    hours_at_maintenance=row.hours_at_maintenance,
                    notes=row.notes,
                    performed_by=row.performed_by,
                )
            )
            if len(history) == 50:
                break
    return history


@router.get("/history/export", response_class=Response)
async def export_maintenance_history(
    printer_id: int | None = Query(None, gt=0),
    access: OwnershipAccess = Depends(require_permission_with_key(Permission.MAINTENANCE_READ)),
    db: AsyncSession = DB_SESSION,
):
    """Export all retained resets that are visible in maintenance history."""
    output = StringIO(newline="")
    output.write("\ufeff")
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    writer.writerow(
        [
            "history_id",
            "printer_id",
            "printer_name",
            "maintenance_item_id",
            "maintenance_type_id",
            "maintenance_type_name",
            "performed_at_utc",
            "print_hours",
            "notes",
            "performed_by",
        ]
    )
    async with aclosing(_visible_history_rows(db, access, printer_id)) as rows:
        async for row in rows:
            when = row.performed_at
            utc = when.astimezone(timezone.utc) if when.tzinfo is not None else when.replace(tzinfo=timezone.utc)
            writer.writerow(
                [
                    row.id,
                    row.printer_id,
                    _literal_csv_text(row.printer_name_at_reset or row.printer_name),
                    row.maintenance_item_id,
                    row.maintenance_type_id,
                    _literal_csv_text(row.task_name_at_reset or row.maintenance_type_name),
                    utc.isoformat().removesuffix("+00:00") + "Z",
                    row.hours_at_maintenance,
                    _literal_csv_text(row.notes),
                    _literal_csv_text(row.performed_by),
                ]
            )
    return Response(
        output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="maintenance-history.csv"', "Cache-Control": "no-store"},
    )


@router.get("/summary")
async def get_maintenance_summary(
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.MAINTENANCE_READ),
):
    """Get a summary of maintenance status across all printers."""
    await ensure_default_types(db)

    result = await db.execute(select(Printer).where(Printer.is_active.is_(True)))
    printers = result.scalars().all()

    total_due = 0
    total_warning = 0
    printers_with_issues = []

    for printer in printers:
        overview = await get_printer_maintenance(printer.id, db)
        total_due += overview.due_count
        total_warning += overview.warning_count
        if overview.due_count > 0 or overview.warning_count > 0:
            printers_with_issues.append(
                {
                    "printer_id": printer.id,
                    "printer_name": printer.name,
                    "due_count": overview.due_count,
                    "warning_count": overview.warning_count,
                }
            )

    return {
        "total_due": total_due,
        "total_warning": total_warning,
        "printers_with_issues": printers_with_issues,
    }


@router.patch("/printers/{printer_id}/hours")
async def set_printer_hours(
    printer_id: int,
    total_hours: float,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.MAINTENANCE_UPDATE),
):
    """Set the total print hours for a printer (adjusts offset to match).

    The offset is calculated as: offset = total_hours - runtime_hours
    Where runtime_hours comes from the runtime_seconds counter that tracks
    actual machine active time (RUNNING state only — paused time excluded, #1521).
    """
    # Get printer
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(status_code=404, detail="Printer not found")

    # Get current runtime hours
    runtime_hours = (printer.runtime_seconds or 0) / 3600.0

    # Calculate needed offset
    printer.print_hours_offset = max(0, total_hours - runtime_hours)

    await db.commit()

    # Check for maintenance items that need attention and send notification
    try:
        await ensure_default_types(db)
        overview = await _get_printer_maintenance_internal(printer_id, db, commit=True)

        items_needing_attention = [
            {
                "name": item.maintenance_type_name,
                "is_due": item.is_due,
                "is_warning": item.is_warning,
            }
            for item in overview.maintenance_items
            if item.enabled and (item.is_due or item.is_warning)
        ]

        if items_needing_attention:
            await notification_service.on_maintenance_due(printer_id, printer.name, items_needing_attention, db)
            logger.info(
                f"Sent maintenance notification for printer {printer_id}: "
                f"{len(items_needing_attention)} items need attention"
            )
    except Exception as e:
        logger.warning("Failed to send maintenance notification: %s", e)

    return {
        "printer_id": printer_id,
        "total_hours": total_hours,
        "runtime_hours": runtime_hours,
        "offset_hours": printer.print_hours_offset,
    }
