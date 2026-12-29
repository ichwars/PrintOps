import asyncio
import logging
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.routes.cloud import build_authenticated_cloud, resolve_api_key_cloud_owner
from backend.app.core.auth import (
    RequireAdminIfAuthEnabled,
    RequirePermissionIfAuthEnabled,
    RequirePrinterPermissionIfAuthEnabled,
    check_printer_access,
    is_auth_enabled,
    resolve_optional_api_key,
    user_can_access_printer,
)
from backend.app.core.config import settings
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.models.printer import Printer
from backend.app.models.user import User
from backend.app.schemas.printer import (
    HmsActionBody,
)
from backend.app.services.bambu_cloud import BambuCloudAuthError, BambuCloudError
from backend.app.services.drying_ownership import printer_operation_guard
from backend.app.services.printer_manager import (
    supports_chamber_heater,
)
from backend.app.services.printer_providers.moonraker_jobs import JobControl
from backend.app.utils.printer_models import aux_fan_sides, uses_exhaust_fan_label
from backend.app.utils.safe_path import safe_join_under

logger = logging.getLogger(__name__)
router = APIRouter(tags=["printers"])


class _PrinterManagerProxy:
    def __getattr__(self, name: str):
        from backend.app.api.routes import printers as printers_routes

        return getattr(printers_routes.printer_manager, name)


printer_manager = _PrinterManagerProxy()


def _hms_action_ack_wait_seconds() -> float:
    from backend.app.api.routes import printers as printers_routes

    return printers_routes.HMS_ACTION_ACK_WAIT_SECONDS


async def _publish_cloud_print_command(
    printer: Printer,
    payload: dict | list[dict],
    db: AsyncSession,
    current_user: User | None,
) -> dict:
    if current_user is None and await is_auth_enabled(db):
        raise HTTPException(
            403,
            {
                "code": "cloud_control_scope_required",
                "message": "Cloud control requires a signed-in user or an API key with cloud access.",
            },
        )
    cloud = await build_authenticated_cloud(db, current_user)
    if cloud is None or not cloud.is_authenticated:
        raise HTTPException(
            400,
            {
                "code": "cloud_control_not_configured",
                "message": "Bambu Cloud is not configured for this user.",
            },
        )
    try:
        payloads = payload if isinstance(payload, list) else [payload]
        for command_payload in payloads:
            await cloud.publish_mqtt_command(printer.serial_number, command_payload)
        return {"success": True, "control_channel": "cloud"}
    except BambuCloudAuthError as exc:
        raise HTTPException(
            401,
            {
                "code": "cloud_control_auth_failed",
                "message": str(exc),
            },
        ) from exc
    except BambuCloudError as exc:
        raise HTTPException(
            502,
            {
                "code": "cloud_control_failed",
                "message": str(exc),
            },
        ) from exc
    finally:
        await cloud.close()


async def _send_print_command_with_cloud_fallback(
    printer_id: int,
    *,
    command: dict | list[dict],
    local_send,
    local_failure_message: str,
    success_message: str,
    db: AsyncSession,
    current_user: User | None,
    manual_heater: str | None = None,
) -> dict:
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    state = printer_manager.get_status(printer_id)
    client = printer_manager.get_client(printer_id)
    if client and state and state.connected and state.developer_mode is not False:
        success = local_send(client)
        if not success:
            raise HTTPException(500, local_failure_message)
        return {"success": True, "message": success_message, "control_channel": "local"}

    if state and state.connected and state.developer_mode is False:
        if manual_heater and client:
            # Cloud delivery can be uncertain. Supersede queue rollback before
            # its first await, even when the manual target has the same value.
            revisions = getattr(client, "_heater_command_revisions", None)
            if not isinstance(revisions, dict):
                revisions = client._heater_command_revisions = {}
            revisions[manual_heater] = revisions.get(manual_heater, 0) + 1
        cloud_result = await _publish_cloud_print_command(printer, command, db, current_user)
        return {
            **cloud_result,
            "message": f"{success_message} via Bambu Cloud",
        }

    if not client:
        raise HTTPException(400, "Printer not connected")

    raise HTTPException(400, "Local printer control unavailable")


class BetaStartRequest(BaseModel):
    plate_confirmed: bool = Field(strict=True)


def _provider_command_error(error: Exception) -> HTTPException:
    # Shared semantics with the preview routes; the dispatch commands keep 409 as
    # the status for codes the central table does not classify, so an unreachable
    # printer stops looking like a conflict.
    from backend.app.api.routes.printer_previews import provider_error_response

    # These credentials come from the database, so the caller cannot correct them
    # by editing the request: a rejection by the device is an upstream failure.
    if str(error) == "access_denied":
        return HTTPException(502, detail={"code": "access_denied"})
    return provider_error_response(error, unmapped_status=409)


@router.post("/{printer_id}/beta-jobs/{queue_id}/start", status_code=202)
async def start_beta_job(
    printer_id: int,
    queue_id: int,
    data: BetaStartRequest,
    operator: User | None = RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
):
    from backend.app.core.database import async_session
    from backend.app.services.printer_providers.transport import ProviderError, printer_http_client
    from backend.app.services.provider_raw_gcode_dispatch import dispatch_staged_raw_job

    if operator is None:
        raise HTTPException(403, detail={"code": "dispatch_access_denied"})
    async with printer_http_client() as client:
        try:
            attempt_id = await dispatch_staged_raw_job(
                async_session,
                client,
                queue_id=queue_id,
                printer_id=printer_id,
                operator_id=operator.id,
                plate_confirmed=data.plate_confirmed,
            )
        except ProviderError as exc:
            raise _provider_command_error(exc) from exc
    return {"attempt_id": attempt_id, "phase": "awaiting_observation"}


@router.post("/{printer_id}/beta-jobs/{queue_id}/controls/{action}", status_code=202)
async def control_beta_job(
    printer_id: int,
    queue_id: int,
    action: JobControl,
    operator: User | None = RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
):
    from backend.app.core.database import async_session
    from backend.app.services.printer_providers.transport import ProviderError, printer_http_client
    from backend.app.services.provider_raw_gcode_dispatch import control_active_raw_job

    if operator is None:
        raise HTTPException(403, detail={"code": "dispatch_access_denied"})
    async with printer_http_client() as client:
        try:
            attempt_id = await control_active_raw_job(
                async_session,
                client,
                queue_id=queue_id,
                printer_id=printer_id,
                operator_id=operator.id,
                action=action,
            )
        except ProviderError as exc:
            raise _provider_command_error(exc) from exc
    return {"attempt_id": attempt_id, "phase": "awaiting_observation"}


class BetaResolutionRequest(BaseModel):
    reason: str = Field(min_length=8, max_length=500)


@router.post("/{printer_id}/beta-jobs/{queue_id}/resolve")
async def resolve_beta_job(
    printer_id: int,
    queue_id: int,
    data: BetaResolutionRequest,
    admin: User | None = RequireAdminIfAuthEnabled(),
):
    from backend.app.core.database import async_session
    from backend.app.services.printer_providers.transport import ProviderError, printer_http_client
    from backend.app.services.provider_raw_gcode_dispatch import resolve_uncertain_raw_job

    if admin is None:
        raise HTTPException(403, detail={"code": "dispatch_access_denied"})
    async with printer_http_client() as client:
        try:
            attempt_id = await resolve_uncertain_raw_job(
                async_session,
                client,
                queue_id=queue_id,
                printer_id=printer_id,
                operator_id=admin.id,
                reason=data.reason,
            )
        except ProviderError as exc:
            raise _provider_command_error(exc) from exc
    return {"attempt_id": attempt_id, "phase": "resolved"}


@router.post("/{printer_id}/debug/simulate-print-complete")
async def debug_simulate_print_complete(
    printer_id: int,
    db: AsyncSession = DB_SESSION,
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """DEBUG: Simulate print completion to test freeze behavior.

    This triggers the same code path as a real print completion,
    without needing to wait for an actual print to finish.
    """
    from backend.app.main import _active_prints, on_print_complete
    from backend.app.models.archive import PrintArchive

    # Get the most recent archive for this printer
    result = await db.execute(
        select(PrintArchive)
        .where(PrintArchive.printer_id == printer_id)
        .order_by(PrintArchive.created_at.desc())
        .limit(1)
    )
    archive = result.scalar_one_or_none()

    if not archive:
        raise HTTPException(status_code=404, detail="No archives found for this printer")

    # Register this archive as "active" so on_print_complete can find it
    filename = archive.file_path.split("/")[-1] if archive.file_path else "test.3mf"
    subtask_name = archive.print_name or "Test Print"
    _active_prints[(printer_id, filename)] = archive.id
    _active_prints[(printer_id, subtask_name)] = archive.id

    # Simulate print completion data
    data = {
        "status": "completed",
        "filename": filename,
        "subtask_name": subtask_name,
        "timelapse_was_active": False,
    }

    logger.info("Simulating print complete for printer %s, archive %s", printer_id, archive.id)

    # Call the actual on_print_complete handler
    await on_print_complete(printer_id, data)

    return {"success": True, "archive_id": archive.id, "message": "Print completion simulated"}


@router.post("/{printer_id}/print/stop")
async def stop_print(
    printer_id: int,
    current_user: User | None = RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    cloud_owner: User | None = Depends(resolve_api_key_cloud_owner),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Stop/cancel the current print job."""
    from backend.app.services.print_control import STOPPABLE_STATES, mark_stopped_by_user, stop_print_by_user

    state = printer_manager.get_status(printer_id)
    known = str(getattr(state, "state", "") or "").upper()
    mark_stop = known in STOPPABLE_STATES or known in {"", "UNKNOWN", "PREPARE", "SLICING"}
    result = await _send_print_command_with_cloud_fallback(
        printer_id,
        command={"print": {"command": "stop", "sequence_id": "0"}},
        local_send=lambda client: stop_print_by_user(printer_id, send=client.stop_print, should_mark=mark_stop),
        local_failure_message="Failed to stop print",
        success_message="Print stop command sent",
        db=db,
        current_user=current_user or cloud_owner,
    )

    if mark_stop and result["control_channel"] == "cloud":
        mark_stopped_by_user(printer_id)
    return result


@router.post("/{printer_id}/clear-plate")
async def clear_plate(
    printer_id: int,
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CLEAR_PLATE),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Acknowledge that the build plate has been cleared after a finished/failed print.

    Sets a plate-cleared flag so the scheduler can start the next queued print.
    No MQTT command is sent to the printer — the scheduler's start_print command
    will override the FINISH/FAILED state when it sends the next job.
    """
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    # Accept the acknowledgment whenever the printer is awaiting it — not only when the
    # reported state is FINISH/FAILED. After a power cycle the printer boots into IDLE
    # but the awaiting flag persists, and the user still needs a way to ack it (#961).
    # A printer the queue keeps off while it waits for its plate has no connection at
    # all, so the persisted flag alone settles it; only a fresh acknowledgment has to
    # read the reported state (#3345).
    awaiting = printer_manager.is_awaiting_plate_clear(printer_id)
    if not awaiting:
        if not printer_manager.is_connected(printer_id):
            raise HTTPException(400, "Printer not connected")
        state = printer_manager.get_status(printer_id)
        if not state or state.state not in ("FINISH", "FAILED"):
            raise HTTPException(
                400,
                f"Printer is not awaiting plate-clear acknowledgment (state={state.state if state else 'unknown'})",
            )

    printer_manager.set_awaiting_plate_clear(printer_id, False)

    return {"success": True, "message": "Plate cleared, next print will start shortly"}


@router.post("/{printer_id}/print/pause")
async def pause_print(
    printer_id: int,
    current_user: User | None = RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    cloud_owner: User | None = Depends(resolve_api_key_cloud_owner),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Pause the current print job."""
    return await _send_print_command_with_cloud_fallback(
        printer_id,
        command={"print": {"command": "pause", "sequence_id": "0"}},
        local_send=lambda client: client.pause_print(),
        local_failure_message="Failed to pause print",
        success_message="Print pause command sent",
        db=db,
        current_user=current_user or cloud_owner,
    )


@router.post("/{printer_id}/print/resume")
async def resume_print(
    printer_id: int,
    current_user: User | None = RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    cloud_owner: User | None = Depends(resolve_api_key_cloud_owner),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Resume a paused print job."""
    return await _send_print_command_with_cloud_fallback(
        printer_id,
        command={"print": {"command": "resume", "sequence_id": "0"}},
        local_send=lambda client: client.resume_print(),
        local_failure_message="Failed to resume print",
        success_message="Print resume command sent",
        db=db,
        current_user=current_user or cloud_owner,
    )


@router.post("/{printer_id}/print-speed")
async def set_print_speed(
    printer_id: int,
    mode: int = Query(..., description="Speed mode (1=silent, 2=standard, 3=sport, 4=ludicrous)"),
    current_user: User | None = RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    cloud_owner: User | None = Depends(resolve_api_key_cloud_owner),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Set the print speed mode."""
    if mode not in (1, 2, 3, 4):
        raise HTTPException(422, "Invalid speed mode")

    speed_names = {1: "Silent", 2: "Standard", 3: "Sport", 4: "Ludicrous"}
    return await _send_print_command_with_cloud_fallback(
        printer_id,
        command={"print": {"command": "print_speed", "param": str(mode), "sequence_id": "0"}},
        local_send=lambda client: client.set_print_speed(mode),
        local_failure_message="Failed to set print speed",
        success_message=f"Print speed set to {speed_names.get(mode, 'Unknown')}",
        db=db,
        current_user=current_user or cloud_owner,
    )


@router.post("/{printer_id}/temperature/nozzle")
async def set_nozzle_temperature(
    printer_id: int,
    target: int = Query(..., ge=0, le=320, description="Target nozzle temperature in Celsius; 0 turns heating off"),
    nozzle: int = Query(0, ge=0, le=1, description="Nozzle/extruder index (0=right/default, 1=left)"),
    current_user: User | None = RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    cloud_owner: User | None = Depends(resolve_api_key_cloud_owner),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Set a nozzle target temperature."""
    return await _send_print_command_with_cloud_fallback(
        printer_id,
        command={"print": {"command": "gcode_line", "param": f"M104 T{nozzle} S{target}", "sequence_id": "0"}},
        local_send=lambda client: client.set_nozzle_temperature(target, nozzle),
        local_failure_message="Failed to set nozzle temperature",
        success_message=f"Nozzle temperature set to {target}°C",
        db=db,
        current_user=current_user or cloud_owner,
    )


@router.post("/{printer_id}/temperature/bed")
async def set_bed_temperature(
    printer_id: int,
    target: int = Query(..., ge=0, le=140, description="Target bed temperature in Celsius; 0 turns heating off"),
    current_user: User | None = RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    cloud_owner: User | None = Depends(resolve_api_key_cloud_owner),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Set the bed target temperature."""
    return await _send_print_command_with_cloud_fallback(
        printer_id,
        command={"print": {"command": "gcode_line", "param": f"M140 S{target}", "sequence_id": "0"}},
        local_send=lambda client: client.set_bed_temperature(target),
        manual_heater="bed",
        local_failure_message="Failed to set bed temperature",
        success_message=f"Bed temperature set to {target}°C",
        db=db,
        current_user=current_user or cloud_owner,
    )


@router.post("/{printer_id}/temperature/chamber")
async def set_chamber_temperature(
    printer_id: int,
    target: int = Query(..., ge=0, le=60, description="Target chamber temperature in Celsius; 0 turns heating off"),
    current_user: User | None = RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    cloud_owner: User | None = Depends(resolve_api_key_cloud_owner),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Set the chamber target temperature.

    Gated on `supports_chamber_heater(model)`: only H2C, H2D, H2D Pro, H2S,
    X1E and X2D have an active chamber heater. Sensor-only models (X1C,
    P2S) report chamber temp but silently swallow M141, so we 400 here
    rather than send a no-op.
    """
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    if not supports_chamber_heater(printer.model):
        raise HTTPException(400, f"Model {printer.model or 'unknown'} does not have an active chamber heater")

    return await _send_print_command_with_cloud_fallback(
        printer_id,
        command={"print": {"command": "gcode_line", "param": f"M141 S{target}", "sequence_id": "0"}},
        local_send=lambda client: client.set_chamber_temperature(target),
        manual_heater="chamber",
        local_failure_message="Failed to set chamber temperature",
        success_message=f"Chamber temperature set to {target}°C",
        db=db,
        current_user=current_user or cloud_owner,
    )


@router.post("/{printer_id}/fan-speed")
async def set_fan_speed(
    printer_id: int,
    fan: str = Query(..., description="Fan to control: part, aux, aux2 (second auxiliary), or chamber"),
    speed: int = Query(..., ge=0, le=100, description="Fan speed percentage"),
    current_user: User | None = RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    cloud_owner: User | None = Depends(resolve_api_key_cloud_owner),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Set a fan speed by percentage."""
    fan_ids = {"part": 1, "aux": 2, "aux2": 10, "chamber": 3}
    fan_id = fan_ids.get(fan)
    if fan_id is None:
        raise HTTPException(400, "fan must be 'part', 'aux', 'aux2', or 'chamber'")

    pwm_speed = round(speed * 255 / 100)
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if printer is None:
        raise HTTPException(404, "Printer not found")
    if fan == "aux2":
        state = printer_manager.get_status(printer_id)
        if state is None or type(getattr(state, "left_aux_fan_speed", None)) is not int:
            raise HTTPException(400, "This printer does not report a second auxiliary fan (no airduct part 10)")
    aux_side, aux2_side = aux_fan_sides(printer.model)
    fan_names = {
        "part": "Part cooling fan",
        "aux": "Left auxiliary fan" if aux_side == "left" else "Auxiliary fan",
        "aux2": f"{aux2_side.capitalize()} auxiliary fan",
        "chamber": "Exhaust fan" if uses_exhaust_fan_label(printer.model) else "Chamber fan",
    }
    return await _send_print_command_with_cloud_fallback(
        printer_id,
        command={"print": {"command": "gcode_line", "param": f"M106 P{fan_id} S{pwm_speed}", "sequence_id": "0"}},
        local_send=lambda client: client.set_fan_speed(fan_id, pwm_speed),
        local_failure_message="Failed to set fan speed",
        success_message=f"{fan_names[fan]} set to {speed}%",
        db=db,
        current_user=current_user or cloud_owner,
    )


@router.post("/{printer_id}/select-extruder")
async def select_extruder(
    printer_id: int,
    extruder: int = Query(..., ge=0, le=1, description="Extruder index (0=right, 1=left)"),
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Select the active extruder/nozzle on dual-nozzle printers."""
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    client = printer_manager.get_client(printer_id)
    if not client:
        raise HTTPException(400, "Printer not connected")

    success = client.select_extruder(extruder)
    if not success:
        raise HTTPException(500, "Failed to select nozzle")

    return {"success": True, "message": f"{'Left' if extruder == 1 else 'Right'} nozzle selected"}


@router.post("/{printer_id}/airduct-mode")
async def set_airduct_mode(
    printer_id: int,
    mode: str = Query(..., description="Airduct mode: 'cooling' or 'heating'"),
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Set the airduct mode (cooling/heating) on supported printers (P2S/H2*)."""
    if mode not in ("cooling", "heating"):
        raise HTTPException(400, "Mode must be 'cooling' or 'heating'")

    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    client = printer_manager.get_client(printer_id)
    if not client:
        raise HTTPException(400, "Printer not connected")

    success = client.set_airduct_mode(mode)
    if not success:
        raise HTTPException(500, "Failed to set airduct mode")

    return {"success": True, "message": f"Airduct mode set to {mode}"}


@router.post("/{printer_id}/chamber-light")
async def set_chamber_light(
    printer_id: int,
    on: bool = Query(..., description="True to turn on, False to turn off"),
    current_user: User | None = RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    cloud_owner: User | None = Depends(resolve_api_key_cloud_owner),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Turn the chamber light on or off."""
    from backend.app.services.camera_light import hand_back_camera_light

    mode = "on" if on else "off"
    light_commands = [
        {
            "system": {
                "command": "ledctrl",
                "led_node": led_node,
                "led_mode": mode,
                "led_on_time": 500,
                "led_off_time": 500,
                "loop_times": 0,
                "interval_time": 0,
                "sequence_id": str(index),
            }
        }
        for index, led_node in enumerate(["chamber_light", "chamber_light2"])
    ]
    result = await _send_print_command_with_cloud_fallback(
        printer_id,
        command=light_commands,
        local_send=lambda client: client.set_chamber_light(on),
        local_failure_message="Failed to control chamber light",
        success_message=f"Chamber light {'on' if on else 'off'}",
        db=db,
        current_user=current_user or cloud_owner,
    )
    if result.get("success"):
        hand_back_camera_light(printer_id)
    return result


@router.post("/{printer_id}/bed-jog")
async def bed_jog(
    printer_id: int,
    distance: float = Query(
        ...,
        description=(
            "Signed nozzle-bed gap adjustment in mm on every model: positive "
            "opens the gap (more clearance), negative closes it. Sent unchanged "
            "as the G-code Z value, whether Z moves the bed or the toolhead."
        ),
    ),
    force: bool = Query(
        False,
        description="Deprecated compatibility parameter; ignored. Jog commands never change soft endstops.",
        deprecated=True,
    ),
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Adjust the nozzle-bed gap by a relative distance on every model.

    Positive Z opens the gap on both bed-on-Z printers and bed-slingers;
    model-specific arrow direction and labels belong to the frontend.

    Never emit M211, including for legacy ``force=true`` requests. Disabling
    soft endstops globally also removed the touchscreen's protection (#2579).
    A bare move still has no travel-limit guarantee: Bambu firmware ignores
    soft endstops on MQTT G-code and reports no axis position to clamp against.
    The jog panel warns about this; no client-side position clamp exists.
    """
    if distance == 0 or abs(distance) > 200:
        raise HTTPException(400, "Distance must be non-zero and ≤ 200 mm")

    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    client = printer_manager.get_client(printer_id)
    if not client:
        raise HTTPException(400, "Printer not connected")

    # Preserve the signed gap; leave global endstop settings untouched.
    lines = ["G91", f"G1 Z{distance:.2f} F600", "G90"]

    if not client.send_gcode("\n".join(lines)):
        raise HTTPException(500, "Failed to send bed-jog command")

    return {"success": True, "message": f"Bed jog {distance:+.1f} mm sent"}


@router.post("/{printer_id}/xy-jog")
async def xy_jog(
    printer_id: int,
    x: float = Query(0, description="Signed relative X movement in mm"),
    y: float = Query(0, description="Signed relative Y movement in mm"),
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Move the toolhead by a relative X/Y distance.

    As with bed-jog, MQTT moves have no travel-limit guarantee. Never change
    global soft-endstop settings; the jog panel warns about unbounded moves.
    """
    if (x == 0 and y == 0) or abs(x) > 200 or abs(y) > 200:
        raise HTTPException(400, "X/Y movement must be non-zero and ≤ 200 mm per axis")

    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    client = printer_manager.get_client(printer_id)
    if not client:
        raise HTTPException(400, "Printer not connected")

    axes = []
    if x:
        axes.append(f"X{x:.2f}")
    if y:
        axes.append(f"Y{y:.2f}")

    if not client.send_gcode("\n".join(["G91", f"G1 {' '.join(axes)} F6000", "G90"])):
        raise HTTPException(500, "Failed to send XY jog command")

    return {"success": True, "message": f"XY jog X{x:+.1f} Y{y:+.1f} mm sent"}


@router.post("/{printer_id}/extruder-jog")
async def extruder_jog(
    printer_id: int,
    distance: float = Query(
        ..., description="Signed relative extrusion distance in mm. Positive extrudes, negative retracts."
    ),
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Extrude or retract filament by a relative distance.

    No client-side cold-extrude guard: Bambu firmware refuses extrusion
    below its min-extrude temperature, so a cold call is rejected at the
    printer, not silently damaging the extruder gear.
    """
    if distance == 0 or abs(distance) > 100:
        raise HTTPException(400, "Extruder movement must be non-zero and ≤ 100 mm")

    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    client = printer_manager.get_client(printer_id)
    if not client:
        raise HTTPException(400, "Printer not connected")

    if not client.send_gcode("\n".join(["M83", f"G1 E{distance:.2f} F300", "M82"])):
        raise HTTPException(500, "Failed to send extruder jog command")

    return {"success": True, "message": f"Extruder jog {distance:+.1f} mm sent"}


@router.post("/{printer_id}/home-axes")
async def home_axes(
    printer_id: int,
    axes: str = Query(
        "all",
        description="Legacy; accepted values are 'z' | 'xy' | 'all'. Always runs the printer's full auto-home sequence — see below.",
    ),
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Run the printer's full auto-home sequence via bare `G28`.

    Bambu printers (H2C / H2D / H2S / X1 family) home the Z axis by moving
    the BED UP toward an endstop at the top of travel. If the toolhead is
    not already parked out of the way, a bare `G28 Z` will crash the bed
    into the toolhead — #1052 reported exactly that on H2C: the bed rose
    without stopping at a safe height because `G28 Z` skipped the
    toolhead-park step that a full `G28` runs first.

    The endpoint therefore ignores the `axes` argument and always sends a
    bare `G28`, which the firmware expands into a safe multi-step sequence
    (park toolhead → home XY → home Z). The argument is kept only for
    backward-compat with existing clients; sending an invalid value still
    returns 400 so typos surface instead of silently proceeding.
    """
    axes = axes.lower()
    if axes not in ("z", "xy", "all"):
        raise HTTPException(400, "axes must be 'z', 'xy', or 'all'")

    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    client = printer_manager.get_client(printer_id)
    if not client:
        raise HTTPException(400, "Printer not connected")

    if not client.send_gcode("G28"):
        raise HTTPException(500, "Failed to send home command")

    return {"success": True, "message": "Full auto-home sequence sent"}


@router.post("/{printer_id}/hms/clear")
async def clear_hms_errors(
    printer_id: int,
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Clear HMS/print errors on the printer."""
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    client = printer_manager.get_client(printer_id)
    if not client:
        raise HTTPException(400, "Printer not connected")

    success = client.clear_hms_errors()
    if not success:
        raise HTTPException(500, "Failed to clear HMS errors")

    return {"success": True, "message": "HMS errors cleared"}


def _require_object_printer_access(permission: Permission):
    async def check_access(
        printer_id: int,
        user=RequirePermissionIfAuthEnabled(permission),
        api_key=Depends(resolve_optional_api_key),
    ):
        if not user_can_access_printer(user, printer_id):
            raise HTTPException(403, "Printer access denied")
        if api_key is not None:
            check_printer_access(api_key, printer_id)

    return Depends(check_access)


@router.get("/{printer_id}/print/objects")
async def get_printable_objects(
    printer_id: int,
    reload: bool = False,
    _object_access=_require_object_printer_access(Permission.PRINTERS_READ),
    db: AsyncSession = DB_SESSION,
):
    """Get the list of printable objects for the current print.

    Returns a list of objects with id, name, position (if available), and skip status.
    Objects that have already been skipped are marked in the skipped_objects list.

    Args:
        reload: If True, reload objects from the archive file (useful after restart)
    """
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    client = printer_manager.get_client(printer_id)
    if not client:
        raise HTTPException(400, "Printer not connected")

    from backend.app.services.printer_archive_objects import (
        PrintChangedDuringReload,
        load_archive_objects,
        print_identity,
    )

    def check_identity():
        if printer_manager.get_client(printer_id) is not client or print_identity(client.state) != expected_identity:
            raise PrintChangedDuringReload("Print changed while reloading objects")

    if reload or not client.state.printable_objects:
        expected_identity = print_identity(client.state)
        from backend.app.main import _active_prints
        from backend.app.services.running_print_archive import find_running_archive

        archive = await find_running_archive(
            db,
            printer_id,
            client.state,
            bindings=_active_prints,
            printing_only=True,
            by_name=False,
        )
        # Release the read transaction before local file or printer FTP I/O.
        await db.close()
        try:
            check_identity()
            if archive is not None and await load_archive_objects(
                archive,
                client,
                settings.base_dir,
                expected_identity=expected_identity,
                is_current=lambda: printer_manager.get_client(printer_id) is client,
            ):
                reload = False
        except PrintChangedDuringReload as error:
            raise HTTPException(409, str(error)) from error

    # Reload objects from 3MF if requested or no objects loaded
    if reload or not client.state.printable_objects:
        subtask_name = client.state.subtask_name
        if subtask_name:
            from backend.app.services.archive import extract_printable_objects_from_3mf
            from backend.app.services.bambu_ftp import download_file_try_paths_async

            # Build possible 3MF filenames (try both .gcode.3mf and .3mf)
            possible_filenames = []
            if subtask_name.endswith(".3mf"):
                possible_filenames.append(subtask_name)
            else:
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

            # Download 3MF from printer
            temp_path = safe_join_under(settings.archive_dir / "temp", f"objects_{printer_id}_{uuid4().hex}.3mf")
            temp_path.parent.mkdir(parents=True, exist_ok=True)

            # Build list of all remote paths to try
            remote_paths = []
            for filename in possible_filenames:
                remote_paths.extend([f"/{filename}", f"/cache/{filename}", f"/model/{filename}"])

            try:
                downloaded = await download_file_try_paths_async(
                    printer.ip_address,
                    printer.access_code,
                    remote_paths,
                    temp_path,
                    printer_model=printer.model,
                )
                if downloaded and temp_path.exists():
                    with open(temp_path, "rb") as f:
                        data = f.read()
                    objects, bbox_all = extract_printable_objects_from_3mf(
                        data,
                        plate_number=expected_identity[-1],
                        include_positions=True,
                    )
                    check_identity()
                    if objects:
                        client.state.printable_objects = objects
                        client.state.printable_objects_bbox_all = bbox_all
                        logger.info("Reloaded %s objects for printer %s", len(objects), printer_id)
            except PrintChangedDuringReload as error:
                raise HTTPException(409, str(error)) from error
            except Exception as e:
                logger.debug("Failed to reload objects from printer: %s", e)
            finally:
                if temp_path.exists():
                    temp_path.unlink()

    # Return objects with their skip status and position data
    objects = []
    for obj_id, obj_data in client.state.printable_objects.items():
        # Handle both old format (string name) and new format (dict with name, x, y)
        if isinstance(obj_data, dict):
            obj_entry = {
                "id": obj_id,
                "name": obj_data.get("name", f"Object {obj_id}"),
                "x": obj_data.get("x"),
                "y": obj_data.get("y"),
                "skipped": obj_id in client.state.skipped_objects,
            }
        else:
            # Legacy format: obj_data is just the name string
            obj_entry = {
                "id": obj_id,
                "name": obj_data,
                "x": None,
                "y": None,
                "skipped": obj_id in client.state.skipped_objects,
            }
        objects.append(obj_entry)

    return {
        "objects": objects,
        "total": len(objects),
        "skipped_count": len(client.state.skipped_objects),
        "is_printing": client.state.state in ("RUNNING", "PAUSE"),
        "bbox_all": getattr(client.state, "printable_objects_bbox_all", None),
    }


@router.post("/{printer_id}/print/skip-objects")
async def skip_objects(
    printer_id: int,
    object_ids: list[int],
    _object_access=_require_object_printer_access(Permission.PRINTERS_CONTROL),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Skip specific objects during the current print.

    Args:
        object_ids: List of object identify_id values to skip
    """
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    client = printer_manager.get_client(printer_id)
    if not client:
        raise HTTPException(400, "Printer not connected")

    if not object_ids:
        raise HTTPException(400, "No object IDs provided")

    # Validate object IDs exist in printable_objects
    invalid_ids = [oid for oid in object_ids if oid not in client.state.printable_objects]
    if invalid_ids:
        raise HTTPException(400, f"Invalid object IDs: {invalid_ids}")

    success = client.skip_objects(object_ids)
    if not success:
        raise HTTPException(500, "Failed to skip objects")

    # Get names of skipped objects for response (handle both old and new format)
    skipped_names = []
    for oid in object_ids:
        obj_data = client.state.printable_objects.get(oid, str(oid))
        if isinstance(obj_data, dict):
            skipped_names.append(obj_data.get("name", str(oid)))
        else:
            skipped_names.append(obj_data)

    return {
        "success": True,
        "message": f"Skipped {len(object_ids)} object(s): {', '.join(skipped_names)}",
        "skipped_objects": object_ids,
    }


@router.get("/{printer_id}/runtime-debug")
async def get_runtime_debug(
    printer_id: int,
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_READ),
    db: AsyncSession = DB_SESSION,
):
    """Debug endpoint: Get runtime tracking status for a printer."""
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    state = printer_manager.get_status(printer_id)

    return {
        "printer_name": printer.name,
        "runtime_seconds": printer.runtime_seconds,
        "runtime_hours": printer.runtime_seconds / 3600.0 if printer.runtime_seconds else 0,
        "print_hours_offset": printer.print_hours_offset,
        "total_hours": (printer.runtime_seconds / 3600.0 if printer.runtime_seconds else 0)
        + (printer.print_hours_offset or 0),
        "last_runtime_update": printer.last_runtime_update.isoformat() if printer.last_runtime_update else None,
        "mqtt_state": {
            "connected": state.connected if state else False,
            "state": state.state if state else None,
            "progress": state.progress if state else None,
            "gcode_file": state.gcode_file if state else None,
        }
        if state
        else None,
        "is_active": printer.is_active,
    }


@router.post("/{printer_id}/hms/execute-action")
async def execute_hms_action(
    printer_id: int,
    body: HmsActionBody,
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
    db: AsyncSession = DB_SESSION,
    _drying_guard=Depends(printer_operation_guard, scope="function"),
):
    """Execute an HMS action on the printer."""
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    client = printer_manager.get_client(printer_id)
    if not client:
        raise HTTPException(400, "Printer not connected")

    # Snapshot pre-state so we can verify the printer actually acted on the
    # command. publish() success is NOT the same as printer-ack: Bambu's
    # firmware silently rejects malformed HMS commands at QoS 1 (the broker
    # ACKs the publish, but the printer drops it). Verified end-to-end against
    # a live H2D — see #1830 §(3).
    #
    # We probe `_last_message_time` (bumped on every MQTT push) rather than a
    # (gcode_state, hms_errors-length) diff. The old diff missed the
    # wrong-plate IGNORE_RESUME case where the printer briefly resumes and
    # re-pauses with the same fault inside the 2.5s window: both fields
    # round-trip to their pre-publish values → false 502 even though the
    # firmware fully ack'd the resume. Every accepted command triggers a
    # pushall response within ~100-500ms, so a fresh inbound message after
    # the publish is the robust ack signal.
    pre_last_message = client._last_message_time

    from backend.app.services.hms_actions import HMSAction
    from backend.app.services.print_control import stop_print_by_user

    def send_action():
        return client.execute_hms_action(body.print_error, body.action, body.job_id)

    success = (
        stop_print_by_user(printer_id, send=send_action) if body.action == HMSAction.STOP_PRINTING else send_action()
    )
    if not success:
        raise HTTPException(400, "Failed to execute HMS action")

    # Give the printer time to push a state update. The dispatch helper already
    # publishes a pushall after every command, so a fresh status should arrive
    # within ~1s; the default 2.5s covers slower firmware variants without
    # making the UI feel hung. Plain sleep is fine — paho's MQTT callback
    # runs in its own thread and updates state regardless of whether this
    # coroutine is awaiting.
    await asyncio.sleep(_hms_action_ack_wait_seconds())

    acked = client._last_message_time > pre_last_message
    if not acked:
        # Publish succeeded but the printer sent nothing back. Almost always
        # firmware-side silent rejection (err mismatch, command/state mismatch)
        # or a dropped MQTT route. 502 makes it visible at the UI instead of
        # the 200-but-broken loop #1830 reported.
        raise HTTPException(502, "Printer did not acknowledge HMS action within 2.5s")

    return {"success": True, "message": "HMS action executed"}
