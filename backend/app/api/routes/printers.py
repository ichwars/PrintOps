import asyncio
import logging
import re
import zipfile
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import (
    OwnershipAccess,
    RequirePermissionIfAuthEnabled,
    RequirePrinterPermissionIfAuthEnabled,
    is_auth_enabled,
    require_media_token_printer_permission,
    require_permission_with_key,
)
from backend.app.core.config import settings
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.core.user_printer_scope import printer_scope_delete_db
from backend.app.models.printer import Printer, PrinterIdentity
from backend.app.models.user import User
from backend.app.schemas.printer import (
    PrinterCostEntry,
    PrinterCostInventory,
    PrinterCostUpdate,
    PrinterCreate,
    PrinterResponse,
    PrinterResponseWithSecret,
    PrinterUpdate,
    WLEDConnectionInfo,
    WLEDPreset,
    WLEDPresetListRequest,
    WLEDPresetTestRequest,
)
from backend.app.services import plate_clear
from backend.app.services.bambu_ftp import (
    RECOVERY_DOWNLOAD_MAX_TIMEOUT,
    DownloadDeadlineExceeded,
    FtpsCooldownActive,
    cache_3mf_download,
    download_file_try_paths_async,
    get_cached_3mf,
)
from backend.app.services.drying_ownership import printer_operation_guard
from backend.app.services.printer_filaments import collect_available_filaments
from backend.app.services.printer_file_cache import printer_file_cache
from backend.app.services.printer_manager import (
    printer_manager,
    resolve_plate_id,
)
from backend.app.services.printer_providers.beta import enabled_beta_providers, provider_beta_enabled
from backend.app.services.wled import WLEDResponseError, wled_manager
from backend.app.utils.printer_models import supports_nozzle_flow_type
from backend.app.utils.safe_path import safe_join_under

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/printers", tags=["printers"])

# Seconds the /hms/execute-action route waits for a printer status push
# confirming the command landed before reporting 502 to the UI. Module-level
# so tests can monkeypatch a near-zero value instead of mocking asyncio.sleep.
HMS_ACTION_ACK_WAIT_SECONDS = 2.5


async def _caller_can_view_printer_secrets(user: User | None, db: AsyncSession) -> bool:
    """Whether the caller is trusted enough to see ``access_code`` on a printer
    response. Fail-CLOSED: anything that isn't an authenticated user holding
    PRINTERS_UPDATE returns False.

    - Auth disabled  → True (single trust domain — same as today's local UI).
    - JWT user with PRINTERS_UPDATE → True (Admin or Operator; the same roles
      that already manage printers and the Virtual Printer card UX that
      surfaces a target's code for slicer configuration).
    - JWT Viewer → False (the bug fix: Viewers must not be able to read
      access_code via PRINTERS_READ and then go around PrintOps to MQTT).
    - API-key principal (``user is None`` because the dep returns None for
      API keys) → False. PRINTERS_UPDATE is admin-only and absent from
      ``_APIKEY_SCOPE_BY_PERMISSION``, so no API key can hold it.
    """
    if not await is_auth_enabled(db):
        return True
    if user is None:
        return False
    return user.has_permission(Permission.PRINTERS_UPDATE.value)


def _serialize_printer(printer: Printer, *, include_secret: bool):
    """Build the response shape that matches the caller's authority."""
    response_type = PrinterResponseWithSecret if include_secret else PrinterResponse
    response = response_type.model_validate(printer)
    return response.model_copy(update={"supports_nozzle_flow_type": supports_nozzle_flow_type(printer.model)})


@router.get("/")
async def list_printers(
    access: OwnershipAccess = Depends(require_permission_with_key(Permission.PRINTERS_READ)),
    db: AsyncSession = DB_SESSION,
):
    """List configured printers in the caller’s printer scope.

    ``access_code`` is included in each item only when the caller is trusted
    to see it (Admin / Operator JWT, or auth-disabled mode). Viewers and
    API keys never receive it.
    """
    query = select(Printer).order_by(Printer.name)
    if (printer_scope := access.printer_ids) is not None:
        query = query.where(Printer.id.in_(printer_scope))
    result = await db.execute(query)
    printers = list(result.scalars().all())
    include_secret = await _caller_can_view_printer_secrets(access.user, db)
    return [_serialize_printer(p, include_secret=include_secret) for p in printers]


@router.get("/costs", response_model=PrinterCostInventory)
async def list_printer_costs(
    access: OwnershipAccess = Depends(require_permission_with_key(Permission.PRINTERS_READ)),
    db: AsyncSession = DB_SESSION,
):
    beta_providers = (
        await enabled_beta_providers(db) if access.user is not None or access.api_key is not None else set()
    )
    query = (
        select(PrinterIdentity)
        .where(PrinterIdentity.provider.in_({"bambu", *beta_providers}))
        .order_by(PrinterIdentity.name, PrinterIdentity.id)
    )
    if (scope := access.printer_ids) is not None:
        query = query.where(PrinterIdentity.id.in_(scope))
    printers = [PrinterCostEntry.model_validate(printer) for printer in await db.scalars(query)]
    return PrinterCostInventory(printers=printers, beta_providers=beta_providers)


@router.patch("/{printer_id}/costs", response_model=PrinterCostEntry)
async def update_printer_costs(
    printer_id: int,
    costs: PrinterCostUpdate,
    actor: User | None = RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_UPDATE),
    db: AsyncSession = DB_SESSION,
):
    printer = await db.get(PrinterIdentity, printer_id)
    if printer is None or (
        printer.provider != "bambu" and (actor is None or not await provider_beta_enabled(db, printer.provider))
    ):
        raise HTTPException(404, "Printer not found")
    for field, value in costs.model_dump(exclude_unset=True).items():
        setattr(printer, field, value)
    await db.commit()
    await db.refresh(printer)
    return printer


@router.get("/scope-options")
async def list_printer_scope_options(
    access: OwnershipAccess = Depends(require_permission_with_key(Permission.PRINTERS_READ)),
    db: AsyncSession = DB_SESSION,
):
    """Offer shared identities for grants without adding them to legacy printer selectors."""
    query = select(PrinterIdentity.id, PrinterIdentity.name).order_by(PrinterIdentity.name, PrinterIdentity.id)
    if access.user is None and access.api_key is None:
        query = query.where(PrinterIdentity.provider == "bambu")
    if (scope := access.printer_ids) is not None:
        query = query.where(PrinterIdentity.id.in_(scope))
    return [{"id": printer_id, "name": name} for printer_id, name in await db.execute(query)]


@router.post("/", response_model=PrinterResponse)
async def create_printer(
    printer_data: PrinterCreate,
    actor: User | None = RequirePermissionIfAuthEnabled(Permission.PRINTERS_CREATE),
    db: AsyncSession = DB_SESSION,
):
    """Add a new printer.

    Verifies the MQTT connection succeeds before persisting. A wrong access
    code or unreachable IP would otherwise create a printer row that shows
    as an empty / never-connecting card on the dashboard — those reports
    were turning into support tickets that all traced back to a mistyped
    access code.
    """
    # Check if serial number already exists
    result = await db.execute(select(Printer).where(Printer.serial_number == printer_data.serial_number))
    if result.scalar_one_or_none():
        raise HTTPException(400, "Printer with this serial number already exists")

    test_result = await printer_manager.test_connection(
        ip_address=printer_data.ip_address,
        serial_number=printer_data.serial_number,
        access_code=printer_data.access_code,
    )
    if not test_result.get("success"):
        # The frontend renders the user-facing message via i18n on `code`;
        # `message` is an English fallback for non-UI clients (curl / scripts).
        raise HTTPException(
            status_code=400,
            detail={
                "code": "printer_connection_failed",
                "message": (
                    "Could not connect to the printer. Verify IP address, serial number, "
                    "and access code. "
                    "The printer was not added."
                ),
            },
        )

    if printer_data.require_plate_clear is not None:
        await _require_plate_clear_configuration(actor, db)
    printer = Printer(**printer_data.model_dump())
    db.add(printer)
    await db.commit()
    await db.refresh(printer)
    plate_clear.set_override(printer.id, printer.require_plate_clear)

    from backend.app.services.plate_detection import remove_printer_references

    remove_printer_references(printer.id)

    wled_manager.configure_printer(printer.id, printer.wled_config)

    # Connect to the printer
    if printer.is_active:
        await printer_manager.connect_printer(printer)

    return printer


@router.post("/{printer_id}/wled/presets", response_model=list[WLEDPreset])
async def list_wled_presets(
    printer_id: int,
    request: WLEDPresetListRequest,
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_UPDATE),
    db: AsyncSession = DB_SESSION,
):
    """Read existing presets from WLED without changing its configuration."""
    if not await db.scalar(select(Printer.id).where(Printer.id == printer_id)):
        raise HTTPException(404, "Printer not found")
    try:
        return await wled_manager.list_presets(request.base_url)
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f"WLED returned HTTP {exc.response.status_code}") from exc
    except (httpx.HTTPError, WLEDResponseError) as exc:
        raise HTTPException(502, "Could not load WLED presets") from exc


@router.post("/{printer_id}/wled/test-connection", response_model=WLEDConnectionInfo)
async def test_wled_connection(
    printer_id: int,
    request: WLEDPresetListRequest,
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_UPDATE),
    db: AsyncSession = DB_SESSION,
):
    """Check WLED connectivity and return its optional identity."""
    if not await db.scalar(select(Printer.id).where(Printer.id == printer_id)):
        raise HTTPException(404, "Printer not found")
    try:
        return await wled_manager.get_info(request.base_url)
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f"WLED returned HTTP {exc.response.status_code}") from exc
    except (httpx.HTTPError, WLEDResponseError) as exc:
        raise HTTPException(502, "Could not connect to WLED") from exc


@router.post("/{printer_id}/wled/test-preset")
async def test_wled_preset(
    printer_id: int,
    request: WLEDPresetTestRequest,
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_UPDATE),
    db: AsyncSession = DB_SESSION,
):
    """Activate one validated preset without changing stored configuration."""
    if not await db.scalar(select(Printer.id).where(Printer.id == printer_id)):
        raise HTTPException(404, "Printer not found")
    if not await wled_manager.test_preset(printer_id, request.base_url, request.preset_id):
        raise HTTPException(502, "Could not activate WLED preset")
    return {"success": True}


@router.get("/usb-cameras")
async def list_usb_cameras(
    _=RequirePermissionIfAuthEnabled(Permission.PRINTERS_READ),
):
    """List available USB cameras connected to the system.

    Returns a list of detected V4L2 video devices with their info.
    Only works on Linux systems with V4L2 support.

    Returns:
        List of dicts with {device: str, name: str, capabilities: list, formats?: list}
    """
    from backend.app.services.external_camera import list_usb_cameras

    cameras = await asyncio.to_thread(list_usb_cameras)
    return {"cameras": cameras}


@router.get("/available-filaments")
async def get_available_filaments(
    model: str = Query(..., description="Target printer model"),
    location: str | None = Query(None, description="Optional location filter"),
    _=RequirePermissionIfAuthEnabled(Permission.QUEUE_CREATE),
    db: AsyncSession = DB_SESSION,
):
    """Get deduplicated list of filaments loaded across all active printers of a given model.

    Used by the frontend to offer filament override options for model-based queue assignment.
    """
    from backend.app.utils.printer_models import normalize_printer_model, normalize_printer_model_id

    # Normalize model name
    normalized_model = normalize_printer_model(model) or normalize_printer_model_id(model) or model

    query = (
        select(Printer).where(func.lower(Printer.model) == normalized_model.lower()).where(Printer.is_active == True)  # noqa: E712
    )
    if location:
        query = query.where(Printer.location == location)

    result = await db.execute(query)
    printers_list = list(result.scalars().all())

    return collect_available_filaments(printers_list, printer_manager.get_status)


@router.get("/developer-mode-warnings")
async def get_developer_mode_warnings(
    _=RequirePermissionIfAuthEnabled(Permission.PRINTERS_READ),
    db: AsyncSession = DB_SESSION,
):
    """Check if any connected printer lacks developer LAN mode."""
    result = await db.execute(select(Printer).where(Printer.is_active == True))  # noqa: E712
    printers = result.scalars().all()
    statuses = printer_manager.get_all_statuses()

    warnings = []
    for printer in printers:
        state = statuses.get(printer.id)
        if state and state.connected and state.developer_mode is False:
            warnings.append(
                {
                    "printer_id": printer.id,
                    "name": printer.name,
                }
            )
    return warnings


@router.get("/{printer_id}")
async def get_printer(
    printer_id: int,
    user: User | None = RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_READ),
    db: AsyncSession = DB_SESSION,
):
    """Get a specific printer.

    ``access_code`` is included only when the caller is trusted to see it
    (Admin / Operator JWT, or auth-disabled mode). Viewers and API keys
    never receive it.
    """
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")
    include_secret = await _caller_can_view_printer_secrets(user, db)
    return _serialize_printer(printer, include_secret=include_secret)


async def _require_plate_clear_configuration(actor: User | None, db: AsyncSession) -> None:
    if await is_auth_enabled(db) and (actor is None or not actor.has_permission(Permission.PRINTERS_CLEAR_PLATE)):
        raise HTTPException(403, "Missing permission: printers:clear_plate")


@router.patch("/{printer_id}", response_model=PrinterResponse)
async def update_printer(
    printer_id: int,
    printer_data: PrinterUpdate,
    actor: User | None = RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_UPDATE),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Update a printer."""
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    update_data = printer_data.model_dump(exclude_unset=True)
    if "require_plate_clear" in update_data and update_data["require_plate_clear"] != printer.require_plate_clear:
        await _require_plate_clear_configuration(actor, db)

    effective_model = update_data.get("model", printer.model)
    effective_model_code = update_data.get("model_code", printer.model_code)
    if (effective_model or "").strip().upper() == "H2C" and effective_model_code not in {"O1C", "O1C2"}:
        raise HTTPException(400, "H2C printers require raw model_code O1C or O1C2")

    # Handle nested ROI object - flatten to individual columns
    if "plate_detection_roi" in update_data:
        roi = update_data.pop("plate_detection_roi")
        if roi:
            update_data["plate_detection_roi_x"] = roi.get("x")
            update_data["plate_detection_roi_y"] = roi.get("y")
            update_data["plate_detection_roi_w"] = roi.get("w")
            update_data["plate_detection_roi_h"] = roi.get("h")
        else:
            # Clear ROI if set to null
            update_data["plate_detection_roi_x"] = None
            update_data["plate_detection_roi_y"] = None
            update_data["plate_detection_roi_w"] = None
            update_data["plate_detection_roi_h"] = None

    proxy_target_changed = any(
        field in update_data and update_data[field] != getattr(printer, field)
        for field in ("ip_address", "serial_number")
    )
    for field, value in update_data.items():
        setattr(printer, field, value)

    await db.commit()
    await db.refresh(printer)
    plate_clear.set_override(printer.id, printer.require_plate_clear)

    if proxy_target_changed:
        from backend.app.services.virtual_printer import virtual_printer_manager

        try:
            await virtual_printer_manager.sync_from_db()
        except Exception:
            logger.exception("Could not synchronize virtual printers after updating printer %s", printer_id)

    # Reconnect if connection settings changed
    if "wled_config" in update_data or "require_plate_clear" in update_data:
        wled_manager.configure_printer(printer_id, printer.wled_config)
        state = printer_manager.get_status(printer_id)
        if state and printer.is_active:
            wled_manager.handle_status(
                printer_id,
                state,
                awaiting_plate_clear=printer_manager.is_awaiting_plate_clear(printer_id),
            )

    if any(k in update_data for k in ["ip_address", "access_code", "model", "model_code", "is_active"]):
        printer_file_cache.forget_printer(printer_id)
        printer_manager.disconnect_printer(printer_id)
        if printer.is_active:
            await printer_manager.connect_printer(printer)
        elif "is_active" in update_data:
            wled_manager.handle_offline(printer_id)

    return printer


@router.delete("/{printer_id}")
async def delete_printer(
    printer_id: int,
    delete_archives: bool = True,
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_DELETE),
    db: AsyncSession = Depends(printer_scope_delete_db),
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Delete a printer.

    Args:
        printer_id: ID of the printer to delete
        delete_archives: If True (default), delete all print archives for this printer.
                        If False, keep archives but remove their printer association.
    """
    from sqlalchemy import delete as sql_delete, update

    from backend.app.api.routes.smart_plugs import forget_deleted_smart_plug
    from backend.app.api.routes.virtual_printers import finish_virtual_printer_deletions, stage_virtual_printer_deletion
    from backend.app.core.printer_associations import (
        clear_legacy_virtual_printer_target,
        delete_notification_provider_rows,
        delete_smart_plug_rows,
        prune_printer_lists,
    )
    from backend.app.core.user_printer_scope import remove_printer_grants
    from backend.app.core.websocket import ws_manager
    from backend.app.models.active_print_session import ActivePrintSession
    from backend.app.models.active_print_spoolman import ActivePrintSpoolman
    from backend.app.models.archive import PrintArchive
    from backend.app.models.maintenance import MaintenanceHistory, PrinterMaintenance, PrinterMaintenancePrint
    from backend.app.models.notification import NotificationProvider
    from backend.app.models.pipeline_run import PipelineJob
    from backend.app.models.slicer_pipeline import SlicerPipeline
    from backend.app.models.smart_plug import SmartPlug
    from backend.app.models.spool_assignment import SpoolAssignment
    from backend.app.models.spoolman_slot_assignment import SpoolmanSlotAssignment
    from backend.app.models.virtual_printer import VirtualPrinter
    from backend.app.services.archive import lock_archive_queue_for_deletion
    from backend.app.services.printer_deletion import (
        archive_deletion_guard_on_printer,
        detach_printers_archives,
        exclusive_archives_on_printer,
        forget_deleted_printer,
    )

    result = await db.execute(select(Printer).where(Printer.id == printer_id).with_for_update())
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    exclusive_archives = exclusive_archives_on_printer(printer_id)
    if delete_archives and await lock_archive_queue_for_deletion(db, archive_deletion_guard_on_printer(printer_id)):
        raise HTTPException(409, "A print is using this printer's archives. Keep the archives or stop the print first.")

    # Remove bound providers before archives, including Telegram reaction grants.
    provider_ids = await db.scalars(
        select(NotificationProvider.id).where(NotificationProvider.printer_id == printer_id).with_for_update()
    )
    for provider_id in provider_ids.all():
        await delete_notification_provider_rows(db, provider_id)

    plugs = (
        await db.execute(
            select(SmartPlug.id, SmartPlug.plug_type).where(SmartPlug.printer_id == printer_id).with_for_update()
        )
    ).all()
    for plug_id, _plug_type in plugs:
        await delete_smart_plug_rows(db, plug_id)

    virtual_printer_ids = await db.scalars(
        select(VirtualPrinter.id).where(VirtualPrinter.target_printer_id == printer_id).with_for_update()
    )
    upload_dirs = {vp_id: await stage_virtual_printer_deletion(db, vp_id) for vp_id in virtual_printer_ids.all()}

    # SQLite does not enforce these printer foreign keys.
    await db.execute(sql_delete(ActivePrintSession).where(ActivePrintSession.printer_id == printer_id))
    await db.execute(sql_delete(ActivePrintSpoolman).where(ActivePrintSpoolman.printer_id == printer_id))
    await db.execute(
        update(PipelineJob).where(PipelineJob.assigned_printer_id == printer_id).values(assigned_printer_id=None)
    )
    await db.execute(
        update(SlicerPipeline).where(SlicerPipeline.target_printer_id == printer_id).values(target_printer_id=None)
    )

    if delete_archives:
        await db.execute(sql_delete(PrintArchive).where(exclusive_archives))
    await detach_printers_archives(db, printer_id)

    await db.execute(sql_delete(SpoolAssignment).where(SpoolAssignment.printer_id == printer_id))

    from backend.app.models.hms_notified_fault import HmsNotifiedFault

    await db.execute(sql_delete(HmsNotifiedFault).where(HmsNotifiedFault.printer_id == printer_id))
    # Delete slot assignments for this printer (SQLite doesn't enforce FK cascades)
    await db.execute(sql_delete(SpoolmanSlotAssignment).where(SpoolmanSlotAssignment.printer_id == printer_id))

    # SQLite does not enforce FK cascades for maintenance.
    await db.execute(sql_delete(PrinterMaintenancePrint).where(PrinterMaintenancePrint.printer_id == printer_id))
    maintenance_ids = (
        (await db.execute(select(PrinterMaintenance.id).where(PrinterMaintenance.printer_id == printer_id)))
        .scalars()
        .all()
    )
    if maintenance_ids:
        await db.execute(
            sql_delete(MaintenanceHistory).where(MaintenanceHistory.printer_maintenance_id.in_(maintenance_ids))
        )
        await db.execute(sql_delete(PrinterMaintenance).where(PrinterMaintenance.printer_id == printer_id))

    await remove_printer_grants(db, printer_id)
    await prune_printer_lists(db, deleting=printer_id)
    await clear_legacy_virtual_printer_target(db, deleting=printer_id)
    await db.delete(printer)
    await db.commit()
    plate_clear.set_override(printer_id, None)

    for plug_id, plug_type in plugs:
        forget_deleted_smart_plug(plug_id, plug_type)
    printer_manager.disconnect_printer(printer_id)

    from backend.app.services.mqtt_relay import mqtt_relay

    mqtt_relay.discovery.remove_printer(printer.serial_number)
    await ws_manager.refresh_live_access()
    await finish_virtual_printer_deletions(upload_dirs)
    await forget_deleted_printer(printer_id)
    return {"status": "deleted", "archives_deleted": delete_archives}


# Cache for cover images (printer_id -> {(subtask_name, view_key) -> image_bytes}).
# Cleared on every print start by main.py::on_print_start, so re-dispatches with
# different plates always fetch a fresh thumbnail without needing plate in the key.
_cover_cache: dict[int, dict[tuple[str, str], bytes]] = {}

# Negative cache (#1420): when a cover lookup exhausts every FTP path with 550
# (file sliced on SD card, not on printer storage), remember the failure so the
# next request short-circuits to 404 instead of re-hammering FTP 8 paths deep.
# Cleared on print start alongside _cover_cache.
_cover_404_cache: dict[int, set[tuple[str, str, int | None]]] = {}


def clear_cover_cache(printer_id: int) -> None:
    """Clear cached cover images for a printer. Call on print start to avoid stale thumbnails."""
    _cover_cache.pop(printer_id, None)
    _cover_404_cache.pop(printer_id, None)


@router.get("/{printer_id}/cover")
async def get_printer_cover(
    printer_id: int,
    view: str | None = None,
    db: AsyncSession = DB_SESSION,
    _: User | None = Depends(require_media_token_printer_permission(Permission.PRINTERS_READ)),
):
    """Get the cover image for the current print job.

    Args:
        view: Optional view type. Use "top" for top-down build plate view or
              "pick" for the slicer's object-ID mask used by skip objects.
              Default returns angled 3D perspective view.
    """
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    state = printer_manager.get_status(printer_id)
    if not state:
        raise HTTPException(404, "Printer not connected")

    # Use subtask_name as the 3MF filename (gcode_file is the path inside the 3MF)
    subtask_name = state.subtask_name
    if not subtask_name:
        raise HTTPException(404, f"No subtask_name in printer state (state={state.state})")

    # Resolve the active plate. Precedence (#1166):
    #   1. The plate PrintOps dispatched (authoritative when we sent the print)
    #   2. plate_(\d+)\.gcode regex on state.gcode_file (works on firmware that
    #      reflects the full path, e.g. some X1C builds)
    #   3. Scan the downloaded 3MF for a unique Metadata/plate_*.gcode (covers
    #      per-plate archives sliced separately in Bambu Studio, where the
    #      printer's gcode_file echo is just the .3mf filename)
    #   4. Fall back to plate 1
    # The 3MF-scan fallback runs later — after the file is on disk.
    plate_num = resolve_plate_id(state)
    if plate_num is not None:
        logger.info("Cover: resolved plate %s before download (subtask=%s)", plate_num, subtask_name)

    # Normalize view parameter
    view_key = view or "default"

    # Check cache. Cache by (subtask_name, view_key) only — clear_cover_cache()
    # runs on every print start, so a re-dispatch with a different plate gets
    # a fresh image regardless. Pre-#1166 the key included plate_num, but with
    # late plate resolution the cache check would always miss.
    cache_key = (subtask_name, view_key)
    if printer_id in _cover_cache and cache_key in _cover_cache[printer_id]:
        return Response(content=_cover_cache[printer_id][cache_key], media_type="image/png")

    # Build possible 3MF filenames from subtask_name
    # Bambu printers may store files as "name.gcode.3mf" (sliced via Bambu Studio)
    # or just "name.3mf" (uploaded directly)
    possible_filenames = []
    if subtask_name.endswith(".3mf"):
        possible_filenames.append(subtask_name)
    else:
        # Try both naming patterns
        possible_filenames.append(f"{subtask_name}.gcode.3mf")
        possible_filenames.append(f"{subtask_name}.3mf")

    # Also try with spaces converted to underscores (Bambu Studio may normalize filenames)
    if " " in subtask_name:
        normalized = subtask_name.replace(" ", "_")
        if normalized.endswith(".3mf"):
            possible_filenames.append(normalized)
        else:
            possible_filenames.append(f"{normalized}.gcode.3mf")
            possible_filenames.append(f"{normalized}.3mf")

    # Build list of all remote paths to try
    remote_paths = []
    for filename in possible_filenames:
        remote_paths.extend(
            [
                f"/{filename}",  # Root directory (most common)
                f"/cache/{filename}",
                f"/model/{filename}",
                f"/data/{filename}",
            ]
        )

    temp_filename = possible_filenames[0]
    temp_path = safe_join_under(settings.archive_dir / "temp", f"cover_{printer_id}_{uuid4().hex}.3mf")
    temp_path.parent.mkdir(parents=True, exist_ok=True)

    # Cache check (#972): the archive-metadata flow in main.py may have already
    # downloaded this 3MF during the print-start handler. Reusing that file
    # avoids a second 36MB transfer competing with the printer's single FTP
    # socket (which produces the 425 errors that feed the retry storm).
    downloaded = False
    using_cached = False

    def _reuse_cached_download() -> bool:
        nonlocal downloaded, temp_path, using_cached
        for candidate_name in possible_filenames:
            cached = get_cached_3mf(printer_id, candidate_name)
            if cached:
                logger.info("Cover using cached 3MF from %s (avoided duplicate FTP)", cached)
                temp_path = cached
                downloaded = True
                using_cached = True
                return True
        return False

    _reuse_cached_download()
    recovery_archive_id = None
    if not downloaded and state.state in ("RUNNING", "PAUSE", "PREPARE", "SLICING"):
        from backend.app.main import _active_prints
        from backend.app.services.running_print_archive import find_running_archive, local_archive_file

        archive = await find_running_archive(
            db,
            printer_id,
            state,
            bindings=_active_prints,
            printing_only=True,
            by_name=True,
        )
        archived_file = local_archive_file(archive, settings.base_dir)
        if archived_file is not None:
            temp_path, downloaded, using_cached = archived_file, True, True
        elif archive is not None and not (archive.file_path or "").strip():
            recovery_archive_id = archive.id
    await db.close()
    # A new fallback archive may need recovery after an earlier cover miss.
    negative_cache_key = (*cache_key, recovery_archive_id)
    if not downloaded and negative_cache_key in _cover_404_cache.get(printer_id, ()):
        raise HTTPException(404, f"No cover available for '{subtask_name}' (cached)")

    if not downloaded:
        logger.info(
            f"Trying to download cover for '{subtask_name}' from {printer.ip_address} (trying {len(remote_paths)} paths)"
        )

        # Retry logic for transient FTP failures
        max_retries = 2
        last_error = None

        for attempt in range(max_retries + 1):
            # The archive flow may have completed while the previous FTP
            # attempt was running. Re-check before opening another connection.
            if _reuse_cached_download():
                break
            try:
                downloaded = await download_file_try_paths_async(
                    printer.ip_address,
                    printer.access_code,
                    remote_paths,
                    temp_path,
                    printer_model=printer.model,
                    max_total_timeout=RECOVERY_DOWNLOAD_MAX_TIMEOUT if recovery_archive_id is not None else None,
                )
                if downloaded:
                    break
            except DownloadDeadlineExceeded as e:
                last_error = e
                break
            except FtpsCooldownActive as e:
                # Printer's FTPS TLS handshake is already known broken and
                # cooling down (#88) — retrying here would just repeat the
                # same doomed handshake.
                last_error = e
                logger.warning("FTP download for %s skipped: %s", subtask_name, e)
                break
            except Exception as e:
                last_error = e
                if attempt < max_retries:
                    logger.warning("FTP download attempt %s failed: %s, retrying...", attempt + 1, e)
                    await asyncio.sleep(0.5 * (attempt + 1))  # Brief backoff
                else:
                    logger.error("FTP download failed after %s attempts: %s", max_retries + 1, e)

        if last_error and not downloaded:
            raise HTTPException(503, f"FTP download temporarily unavailable: {last_error}")

        if not downloaded:
            # Remember this failure so subsequent requests for the same print
            # skip the 8-path FTP fan-out (#1420).
            _cover_404_cache.setdefault(printer_id, set()).add(negative_cache_key)
            raise HTTPException(
                404,
                f"Could not download 3MF file for '{subtask_name}' from printer {printer.ip_address}. Tried: {possible_filenames}",
            )

        # Share the fresh download with the archive flow.
        cache_3mf_download(printer_id, temp_filename, temp_path)

    # Verify file actually exists and has content
    if not temp_path.exists():
        raise HTTPException(500, f"Download reported success but file not found: {temp_path}")

    file_size = temp_path.stat().st_size
    logger.info("Downloaded file size: %s bytes", file_size)

    if file_size == 0:
        if not using_cached:
            temp_path.unlink()
        raise HTTPException(500, f"Downloaded file is empty for '{subtask_name}'")

    try:
        # Extract thumbnail from 3MF (which is a ZIP file)
        try:
            zf = zipfile.ZipFile(temp_path, "r")
        except zipfile.BadZipFile:
            raise HTTPException(500, "Downloaded file is not a valid 3MF/ZIP archive")
        except OSError as e:
            logger.error("Failed to open 3MF file: %s", e, exc_info=True)
            raise HTTPException(500, "Failed to open 3MF file. Check server logs for details.")

        try:
            # 3MF-scan fallback for plate detection (#1166). Per-plate archives
            # sliced separately in Bambu Studio contain a single
            # Metadata/plate_N.gcode for the active plate, even though
            # thumbnails for all plates are bundled. Using that gcode's plate
            # number prevents falling back to plate_1.png.
            try:
                from backend.app.services.fallback_archive_recovery import try_recover_fallback_archive

                await try_recover_fallback_archive(db, printer_id, temp_filename, temp_path)
            except Exception as recovery_error:
                logger.warning("Cover-triggered fallback recovery failed: %s", recovery_error)

            if plate_num is None:
                plate_gcodes = [name for name in zf.namelist() if re.match(r"^Metadata/plate_\d+\.gcode$", name)]
                if len(plate_gcodes) == 1:
                    match = re.search(r"plate_(\d+)\.gcode", plate_gcodes[0])
                    if match:
                        plate_num = int(match.group(1))
                        logger.info("Cover: detected plate %s from 3MF contents", plate_num)
            if plate_num is None:
                plate_num = 1

            # Try common thumbnail paths in 3MF files. view=pick must never
            # fall back to a thumbnail: the UI decodes object IDs from pixels.
            if view == "pick":
                thumbnail_paths = [f"Metadata/pick_{plate_num}.png"]
            elif view == "top":
                thumbnail_paths = [
                    f"Metadata/top_{plate_num}.png",
                    # Fall back to plate 1 if specific plate not found
                    "Metadata/top_1.png",
                    f"Metadata/plate_{plate_num}.png",
                    "Metadata/plate_1.png",
                    "Metadata/thumbnail.png",
                ]
            else:
                thumbnail_paths = [
                    f"Metadata/plate_{plate_num}.png",
                    # Fall back to plate 1 if specific plate not found
                    "Metadata/plate_1.png",
                    "Metadata/thumbnail.png",
                    f"Metadata/plate_{plate_num}_small.png",
                    "Metadata/plate_1_small.png",
                    "Thumbnails/thumbnail.png",
                    "thumbnail.png",
                ]

            for thumb_path in thumbnail_paths:
                try:
                    image_data = zf.read(thumb_path)
                    if printer_id not in _cover_cache:
                        _cover_cache[printer_id] = {}
                    _cover_cache[printer_id][(subtask_name, view_key)] = image_data
                    return Response(content=image_data, media_type="image/png")
                except KeyError:
                    continue

            if view == "pick":
                _cover_404_cache.setdefault(printer_id, set()).add(negative_cache_key)
                raise HTTPException(404, f"No object pick mask found for plate {plate_num}")

            # If no specific thumbnail found, try any PNG in Metadata
            for name in zf.namelist():
                if name.startswith("Metadata/") and name.endswith(".png"):
                    image_data = zf.read(name)
                    if printer_id not in _cover_cache:
                        _cover_cache[printer_id] = {}
                    _cover_cache[printer_id][(subtask_name, view_key)] = image_data
                    return Response(content=image_data, media_type="image/png")

            _cover_404_cache.setdefault(printer_id, set()).add(negative_cache_key)
            raise HTTPException(404, "No thumbnail found in 3MF file")
        finally:
            zf.close()

    finally:
        # Only delete when this invocation owns the file. A cached path is
        # shared with the archive flow — removing it would force a refetch
        # the next time either flow needs the 3MF.
        if not using_cached and temp_path.exists():
            temp_path.unlink()


# Split routers keep the public /printers URL surface while limiting this
# compatibility facade to core CRUD and cover-cache behavior.
from backend.app.api.routes.drying_schedules import router as drying_schedules_router  # noqa: E402
from backend.app.api.routes.printers_ams import (  # noqa: E402
    _apply_pa_after_refresh,
    router as ams_router,
)
from backend.app.api.routes.printers_controls import router as controls_router  # noqa: E402
from backend.app.api.routes.printers_operations import (  # noqa: E402
    _slot_preset_key,
    get_inventory_remain,
    router as operations_router,
)
from backend.app.api.routes.printers_status import router as status_router  # noqa: E402

__all__ = [
    "HMS_ACTION_ACK_WAIT_SECONDS",
    "_apply_pa_after_refresh",
    "_slot_preset_key",
    "clear_cover_cache",
    "get_inventory_remain",
    "printer_manager",
    "router",
]

router.include_router(status_router)
router.include_router(operations_router)
router.include_router(ams_router)
router.include_router(controls_router)
router.include_router(drying_schedules_router)
