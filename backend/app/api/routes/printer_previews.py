"""Scoped observation and administrator enrollment for printer previews."""

import asyncio
import logging
from dataclasses import asdict
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import (
    OwnershipAccess,
    RequireAdminIfAuthEnabled,
    require_permission_with_key,
    user_can_access_printer,
)
from backend.app.core.database import DB_SESSION
from backend.app.core.encryption import is_encryption_active, mfa_encrypt
from backend.app.core.permissions import Permission
from backend.app.core.printer_provider_migration import preview_identity_fields
from backend.app.core.row_visibility import resolve_printer_visibility
from backend.app.core.user_printer_scope import prepare_printer_scope_write
from backend.app.models.printer import MoonrakerPrinter, OctoPrintPrinter, PrinterIdentity, PrusaLinkPrinter
from backend.app.models.printer_preview import PrinterPreview
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.services.camera_source_security import validate_local_http_camera
from backend.app.services.printer_deletion import delete_printer_identity_rows, forget_deleted_printer
from backend.app.services.printer_providers.beta import (
    BETA_SETTING_KEYS,
    PreviewProvider,
    enabled_beta_providers,
    preview_printer_query,
    provider_beta_enabled,
    raw_gcode_format_allowed,
)
from backend.app.services.printer_providers.monitor import MonitorConnection, printer_preview_monitor
from backend.app.services.printer_providers.observation import PrinterObservation
from backend.app.services.printer_providers.transport import PrinterTarget, ProviderError, resolve_target
from backend.app.services.provider_dispatch_state import active_for_printer, revoke_profile_attempts
from backend.app.services.raw_gcode_compatibility import (
    RawGcodePrinterProfile,
    StoredRawGcodePrinterProfile,
    parse_stored_profile,
)

_logger = logging.getLogger(__name__)
router = APIRouter(prefix="/printer-previews", tags=["printer-previews"])
ReadAccess = Annotated[OwnershipAccess, Depends(require_permission_with_key(Permission.PRINTERS_READ))]
Admin = Annotated[User | None, RequireAdminIfAuthEnabled()]
CameraAccess = Annotated[OwnershipAccess, Depends(require_permission_with_key(Permission.CAMERA_VIEW))]
_PREVIEW_PRINTERS = {"moonraker": MoonrakerPrinter, "prusalink": PrusaLinkPrinter, "octoprint": OctoPrintPrinter}


class ConnectionDetails(BaseModel):
    # URL is treated as sensitive input until parsing has rejected userinfo and queries.
    url: SecretStr
    api_key: SecretStr | None = None
    provider: PreviewProvider = "moonraker"


class PreviewCameraInput(BaseModel):
    url: SecretStr
    kind: Literal["snapshot", "mjpeg"]


class PreviewPrinterInput(ConnectionDetails):
    camera: PreviewCameraInput | None = None
    name: str = Field(min_length=1, max_length=100)
    model: str | None = Field(default=None, max_length=50)
    location: str | None = Field(default=None, max_length=100)


class PreviewPrinterUpdate(BaseModel):
    # A silently dropped field makes an edit look saved when it is not.
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    model: str | None = Field(default=None, max_length=50)
    location: str | None = Field(default=None, max_length=100)
    url: SecretStr | None = None
    api_key: SecretStr | None = None
    camera: PreviewCameraInput | None = None


class DispatchProfileApproval(BaseModel):
    profile_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    approved: bool = Field(strict=True)


def _disabled() -> HTTPException:
    return HTTPException(403, detail={"code": "preview_disabled"})


def _missing() -> HTTPException:
    return HTTPException(404, detail={"code": "preview_not_found"})


# Single source of truth for provider error semantics: an unreachable printer
# must not look like a validation error on one route and an upstream failure on
# another. Every code raised by ``services/printer_providers`` or the dispatch
# services is classified here; anything missing answers 500 and is logged.
PROVIDER_ERROR_STATUS = {
    # 400 - the caller's own input is unusable: endpoint, credential or field.
    "invalid_target": 400,  # not a plain http(s) LAN endpoint
    "invalid_key": 400,  # key value outside the accepted alphabet
    "invalid_upload_size": 400,  # empty file or above the device limit
    "unsupported_source": 400,  # staged G-code source kind cannot be dispatched
    "raw_gcode_unavailable": 400,  # the requested raw G-code is not available
    "prusalink_credentials_required": 400,  # enrollment/probe sent no PrusaLink key
    "octoprint_credentials_required": 400,  # enrollment/probe sent no OctoPrint key
    # The device rejected the credential the caller configured or entered; that is
    # an input problem (same class as invalid_key), not the caller's permission.
    # Missing permissions are dispatch_access_denied below. Control routes take
    # the credential from the stored profile instead, so there they answer 502
    # (``printers_controls._provider_command_error``): the caller cannot fix it.
    "access_denied": 400,
    "resolution_reason_required": 400,  # resolving an uncertain job needs a reason
    "unsupported_provider": 400,  # provider without observer or dispatch client
    # 403 - the authenticated caller may not use this printer or this feature.
    "dispatch_access_denied": 403,  # no printer grant or permission for dispatch
    "provider_dispatch_unapproved": 403,  # an admin has not approved the profile
    "provider_beta_disabled": 403,  # the provider beta switch is off
    # 409 - device state or a concurrent change blocks the request.
    "different_device_job": 409,  # the device reports another job
    "invalid_dispatch_binding": 409,  # the staged binding is incomplete
    "profile_changed": 409,  # staged profile hash differs from the stored one
    "profile_required": 409,  # no usable stored profile
    "dispatch_active": 409,  # another dispatch attempt is active
    "printer_not_idle": 409,  # the device is not idle
    "plate_confirmation_required": 409,  # the operator must confirm the plate
    "start_not_authorized": 409,  # the device refused to start the job
    "dispatch_cancelled": 409,  # the attempt was cancelled
    "printer_not_ready": 409,  # profile missing or plate not cleared
    "dispatch_not_resolvable": 409,  # the uncertain attempt cannot be resolved
    "ambiguous_storage": 409,  # local and USB revisions disagree
    "invalid_attempt_path": 409,  # stored remote path fails validation (stale attempt)
    "device_or_job_already_claimed": 409,  # another attempt owns the device job
    "dispatch_changed": 409,  # the attempt changed while it was resolved
    "material_policy_restricted": 403,  # material is outside the operator's policy
    "printer_not_found": 409,  # the staged binding points at a deleted printer
    "source_changed": 409,  # source bytes changed after staging
    "unverified_source": 409,  # the staged source hash could not be confirmed
    # The device reports no usable storage for this attempt. Kept as a conflict
    # like the other device-state codes; the queue item stays retryable.
    "storage_unavailable": 409,
    # 502 - the device, not the request, failed; retrying later may succeed.
    "unreachable": 502,  # the connection failed
    "tls_untrusted": 502,  # the device certificate was rejected
    "invalid_response": 502,  # the device answered outside the expected shape
    "unverified_remote_file": 502,  # the remote file could not be verified
    "unverified_upload": 502,  # the upload could not be verified
    "unexpected_upload_start": 502,  # the device started before it was authorized
    "upload_not_confirmed": 502,  # upload answered without confirming the file
    "command_not_confirmed": 502,  # a control command never showed its effect
    "poll_io_closed": 502,  # the poll worker was shut down mid-request
    # Our stored device credential cannot be decrypted (missing or rotated
    # encryption key), so the device is unreachable. Enrollment-time encryption
    # problems are a local precondition and stay 503 in ``_encrypt_key``.
    "credentials_unavailable": 502,
    "provider_credentials_unavailable": 502,
    # 503 - a local dependency is temporarily exhausted.
    "camera_busy": 503,  # the camera relay is at its concurrency limit
}


def provider_error_response(error: Exception, *, unmapped_status: int | None = None) -> HTTPException:
    """Translate a provider error code into its documented HTTP status.

    Args:
        error: Provider error whose text is a stable code such as ``unreachable``.
        unmapped_status: Status for codes this table does not classify. Callers
            with an established contract (the raw dispatch commands) pass their
            own conflict status instead of surfacing a generic failure.
    """
    code = str(error)
    status = PROVIDER_ERROR_STATUS.get(code)
    if status is None:
        if unmapped_status is not None:
            return HTTPException(unmapped_status, detail={"code": code})
        _logger.error("Unmapped provider error code reached the API: %s", code)
        return HTTPException(500, detail={"code": "provider_error"})
    return HTTPException(status, detail={"code": code})


async def _require_enabled(db: AsyncSession, authenticated: bool, provider: str, generation: int | None = None) -> int:
    current = printer_preview_monitor.generation(provider)
    if (
        not authenticated
        or (generation is not None and current != generation)
        or not await provider_beta_enabled(db, provider)
    ):
        raise _disabled()
    return current


def _read_api_key(value: SecretStr | None) -> str | None:
    key = value.get_secret_value() if value is not None else None
    if key is not None and (len(key) > 512 or any(not 33 <= ord(char) <= 126 for char in key)):
        raise HTTPException(400, detail={"code": "invalid_key"})
    return key or None


def _encrypt_key(key: str | None) -> str | None:
    if key is None:
        return None
    if not is_encryption_active():
        raise HTTPException(503, detail={"code": "credentials_unavailable"})
    return mfa_encrypt(key)


def _name(value: str) -> str:
    name = value.strip()
    if not name or any(not char.isprintable() for char in name):
        raise HTTPException(400, detail={"code": "invalid_name"})
    return name


def _label(value: str | None, *, invalid_code: str) -> str | None:
    """Trim an optional label and reject control characters like the name does."""
    label = (value or "").strip()
    if label and any(not char.isprintable() for char in label):
        raise HTTPException(400, detail={"code": invalid_code})
    return label or None


async def _target(url: SecretStr) -> PrinterTarget:
    try:
        return await resolve_target(url.get_secret_value())
    except ProviderError as error:
        raise provider_error_response(error) from None


async def _probe(db: AsyncSession, provider: str, generation: int, target: PrinterTarget, key: str | None) -> dict:
    async with printer_preview_monitor.activation_lock:
        await _require_enabled(db, True, provider, generation)
        await db.rollback()
        task = printer_preview_monitor.start_probe(provider, target, key)
    return await _probe_result(task, provider, generation)


async def _probe_result(task: asyncio.Task[PrinterObservation], provider: str, generation: int) -> dict:
    try:
        observation = await task
        if generation != printer_preview_monitor.generation(provider):
            raise _disabled()
        return asdict(observation)
    except ProviderError as error:
        raise provider_error_response(error) from None
    except asyncio.CancelledError:
        if generation != printer_preview_monitor.generation(provider):
            raise _disabled() from None
        raise


_PREVIEW_URL_CONSTRAINTS = frozenset({"printer_previews_url_key", "ix_printer_previews_url", "uq_printer_previews_url"})


def _is_duplicate_preview_url(error: IntegrityError) -> bool:
    """Recognize the UNIQUE(printer_previews.url) violation on SQLite and PostgreSQL."""
    origin = error.orig
    diag = getattr(origin, "diag", None)
    constraint = getattr(diag, "constraint_name", None)
    if constraint is not None:
        return constraint in _PREVIEW_URL_CONSTRAINTS
    if getattr(diag, "table_name", None) == "printer_previews" and getattr(diag, "column_name", None) == "url":
        return True
    # SQLite has no named constraints and reports "UNIQUE constraint failed: table.column".
    message = str(origin).replace('"', "")
    return "unique" in message.lower() and "printer_previews.url" in message


async def _commit(db: AsyncSession) -> None:
    try:
        await db.commit()
    except IntegrityError as error:
        await db.rollback()
        if _is_duplicate_preview_url(error):
            raise HTTPException(409, detail={"code": "target_exists"}) from None
        # Foreign keys and other unique columns are not a duplicate target.
        _logger.exception("Unexpected integrity error while saving a printer preview")
        raise HTTPException(409, detail={"code": "preview_conflict"}) from None


async def _get_printer(
    printer_id: int, db: AsyncSession, *, lock: bool = False
) -> tuple[PrinterIdentity, PrinterPreview]:
    query = preview_printer_query().where(PrinterIdentity.id == printer_id)
    if lock:
        query = query.with_for_update()
    result = (await db.execute(query)).one_or_none()
    if result is None:
        raise _missing()
    return result.tuple()


def _connection(preview: PrinterPreview) -> MonitorConnection:
    return MonitorConnection(preview.provider, PrinterTarget(preview.url, preview.address), preview.encrypted_key)


def _camera_source(printer: PrinterIdentity) -> tuple[str, str] | None:
    if (
        printer.external_camera_enabled
        and printer.external_camera_url
        and printer.external_camera_type in ("snapshot", "mjpeg")
    ):
        return printer.external_camera_url, printer.external_camera_type
    return None


async def _validated_camera(camera: PreviewCameraInput | None) -> tuple[str, str] | None:
    if camera is None:
        return None
    raw = camera.url.get_secret_value().strip()
    url = await validate_local_http_camera(raw) if len(raw) <= 500 else None
    if not url or len(url) > 500:
        raise HTTPException(400, detail={"code": "invalid_camera_target"})
    return url, camera.kind


def _set_camera(printer: PrinterIdentity, camera: tuple[str, str] | None) -> None:
    printer.external_camera_url, printer.external_camera_type = camera or (None, None)
    printer.external_camera_enabled = camera is not None


def _stored_profile(raw_profile: dict | None, *, printer_id: int) -> StoredRawGcodePrinterProfile | None:
    """Parse a stored profile through the shared reader (schema drift is not a 500)."""
    return parse_stored_profile(raw_profile, printer_id=printer_id, log=_logger)


def _view_fields(
    *,
    printer_id: int,
    name: str,
    model: str | None,
    location: str | None,
    connection: MonitorConnection,
    camera: tuple[str, str] | None,
    raw_profile: dict | None,
    approved_profile: str | None,
    approved_bgcode_profile: str | None,
    can_manage: bool,
) -> dict:
    status = printer_preview_monitor.status(printer_id, connection)
    result = {
        "id": printer_id,
        "name": name,
        "model": model,
        "location": location,
        "provider": connection.provider,
        "has_camera": camera is not None,
        "status": {
            "freshness": status.freshness,
            "observed_at": status.observed_at,
            "error": status.error,
            "observation": vars(status.observation).copy() if status.observation is not None else None,
        },
    }
    profile = _stored_profile(raw_profile, printer_id=printer_id)
    profile_sha256 = profile.sha256 if profile is not None else None
    if profile is not None:
        result["raw_gcode_profile"] = {**profile.model_dump(exclude={"binding_id"}), "sha256": profile_sha256}
    elif raw_profile is not None:
        # The dashboard must keep working and offer a fresh save, not show a
        # profile that cannot be dispatched with.
        result["profile_invalid"] = True
    bgcode_available = raw_gcode_format_allowed(connection.provider, "bgcode")
    if bgcode_available:
        result["bgcode_staging_available"] = True
    if can_manage:
        result.update(
            url=connection.target.url,
            can_dispatch_raw_gcode=profile_sha256 is not None and approved_profile == profile_sha256,
            has_api_key=connection.encrypted_key is not None,
            camera={"url": camera[0], "kind": camera[1]} if camera else None,
        )
        if connection.provider == "prusalink":
            approved = profile_sha256 is not None and approved_bgcode_profile == profile_sha256
            result.update(
                bgcode_approval_available=bgcode_available,
                bgcode_profile_approved=approved,
                can_dispatch_bgcode=bgcode_available and approved,
            )
    return result


def _view(printer: PrinterIdentity, preview: PrinterPreview, *, can_manage: bool) -> dict:
    return _view_fields(
        printer_id=printer.id,
        name=printer.name,
        model=printer.model,
        location=printer.location,
        connection=_connection(preview),
        camera=_camera_source(printer),
        raw_profile=preview.raw_gcode_profile,
        approved_profile=preview.approved_dispatch_profile_sha256,
        approved_bgcode_profile=preview.approved_bgcode_profile_sha256,
        can_manage=can_manage,
    )


@router.get("/configuration")
async def configuration(
    access: ReadAccess, db: AsyncSession = DB_SESSION, provider: PreviewProvider | Literal["all"] = "moonraker"
) -> dict:
    authenticated = access.user is not None or access.api_key is not None
    if provider == "all":
        enabled = await enabled_beta_providers(db) if authenticated else set()
        return {"enabled": bool(enabled), "providers": {key: key in enabled for key in BETA_SETTING_KEYS}}
    return {"enabled": authenticated and await provider_beta_enabled(db, provider)}


async def read_preview_statuses(
    db: AsyncSession, printer_ids: set[int] | None, *, can_manage: bool, providers: set[str]
) -> list[dict]:
    """Read scoped previews while the caller holds the beta activation lock."""
    query = preview_printer_query().where(PrinterIdentity.provider.in_(providers)).order_by(PrinterIdentity.name)
    if printer_ids is not None:
        query = query.where(PrinterIdentity.id.in_(printer_ids))
    return [_view(printer, preview, can_manage=can_manage) for printer, preview in await db.execute(query)]


async def read_preview_overview(
    db: AsyncSession, printer_ids: set[int] | None, *, can_manage: bool
) -> tuple[set[str], dict[str, list[dict]]]:
    """Read activation switches and the scoped preview projection in one round trip."""
    gate = select(
        *(
            select(Settings.value).where(Settings.key == key).scalar_subquery().label(provider)
            for provider, key in BETA_SETTING_KEYS.items()
        )
    ).subquery()
    link = or_(
        *(and_(gate.c[provider] == "true", PrinterPreview.provider == provider) for provider in BETA_SETTING_KEYS)
    )
    if printer_ids is not None:
        link = and_(link, PrinterPreview.printer_id.in_(printer_ids))
    query = (
        select(
            *gate.c,
            PrinterIdentity.provider,
            PrinterIdentity.id,
            PrinterIdentity.name,
            PrinterIdentity.model,
            PrinterIdentity.location,
            PrinterIdentity.external_camera_enabled,
            PrinterIdentity.external_camera_url,
            PrinterIdentity.external_camera_type,
            PrinterPreview.url,
            PrinterPreview.address,
            PrinterPreview.encrypted_key,
            PrinterPreview.raw_gcode_profile,
            PrinterPreview.approved_dispatch_profile_sha256,
            PrinterPreview.approved_bgcode_profile_sha256,
        )
        .select_from(gate)
        .outerjoin(PrinterPreview, link)
        .outerjoin(
            PrinterIdentity,
            and_(
                PrinterIdentity.id == PrinterPreview.printer_id,
                PrinterIdentity.provider == PrinterPreview.provider,
            ),
        )
        .order_by(PrinterIdentity.name)
    )
    rows = (await db.execute(query)).tuples().all()
    enabled = {provider for index, provider in enumerate(BETA_SETTING_KEYS) if rows and rows[0][index] == "true"}
    views: dict[str, list[dict]] = {provider: [] for provider in BETA_SETTING_KEYS}
    for row in rows:
        (
            provider,
            printer_id,
            name,
            model,
            location,
            has_camera,
            camera_url,
            camera_type,
            url,
            address,
            key,
            profile,
            approval,
            bgcode_approval,
        ) = row[len(BETA_SETTING_KEYS) :]
        if printer_id is None:
            continue
        camera = (
            (camera_url, camera_type) if has_camera and camera_url and camera_type in ("snapshot", "mjpeg") else None
        )
        views[provider].append(
            _view_fields(
                printer_id=printer_id,
                name=name,
                model=model,
                location=location,
                connection=MonitorConnection(provider, PrinterTarget(url, address), key),
                camera=camera,
                raw_profile=profile,
                approved_profile=approval,
                approved_bgcode_profile=bgcode_approval,
                can_manage=can_manage,
            )
        )
    return enabled, views


@router.get("/")
async def list_previews(
    access: ReadAccess, db: AsyncSession = DB_SESSION, provider: PreviewProvider | Literal["all"] = "moonraker"
) -> list:
    visibility = await resolve_printer_visibility(db, access, Permission.PRINTERS_READ)
    async with printer_preview_monitor.activation_lock:
        if access.user is None and access.api_key is None:
            raise _disabled()
        if provider == "all":
            providers = await enabled_beta_providers(db)
            if not providers:
                raise _disabled()
        else:
            await _require_enabled(db, True, provider)
            providers = {provider}
        can_manage = access.api_key is None and access.user is not None and access.user.is_admin
        return await read_preview_statuses(db, visibility.printer_ids, can_manage=can_manage, providers=providers)


@router.get("/{printer_id}/status")
async def get_preview_status(printer_id: int, access: ReadAccess, db: AsyncSession = DB_SESSION) -> dict:
    if access.user is None and access.api_key is None:
        raise _disabled()
    visibility = await resolve_printer_visibility(db, access, Permission.PRINTERS_READ)
    async with printer_preview_monitor.activation_lock:
        if not visibility.allows_printer(printer_id):
            raise _missing()
        printer, preview = await _get_printer(printer_id, db)
        await _require_enabled(db, True, preview.provider)
        return _view(
            printer, preview, can_manage=access.api_key is None and access.user is not None and access.user.is_admin
        )


@router.post("/{printer_id}/refresh-status")
async def refresh_preview_status(printer_id: int, access: ReadAccess, db: AsyncSession = DB_SESSION) -> dict:
    if access.user is None and access.api_key is None:
        raise _disabled()
    await resolve_printer_visibility(db, access, Permission.PRINTERS_READ, printer_id)
    async with printer_preview_monitor.activation_lock:
        _, preview = await _get_printer(printer_id, db)
        connection = _connection(preview)
        provider = connection.provider
        generation = await _require_enabled(db, True, provider)
        await db.rollback()
        task = printer_preview_monitor.start_refresh(printer_id, connection)
    if task is not None:
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if generation != printer_preview_monitor.generation(provider):
                raise _disabled() from None
            if task.cancelled():
                raise HTTPException(409, detail={"code": "preview_changed"}) from None
            raise
    async with printer_preview_monitor.activation_lock:
        await _require_enabled(db, True, provider, generation)
        _, preview = await _get_printer(printer_id, db)
        if connection != _connection(preview):
            raise HTTPException(409, detail={"code": "preview_changed"})
        return asdict(printer_preview_monitor.status(printer_id, connection))


@router.post("/{printer_id}/test")
async def test_saved_connection(printer_id: int, admin: Admin, db: AsyncSession = DB_SESSION) -> dict:
    if admin is None:
        raise _disabled()
    if not user_can_access_printer(admin, printer_id):
        raise _missing()
    async with printer_preview_monitor.activation_lock:
        _, preview = await _get_printer(printer_id, db)
        connection = _connection(preview)
        provider = connection.provider
        generation = await _require_enabled(db, True, provider)
        await db.rollback()
        try:
            key = connection.api_key()
        except ProviderError as error:
            raise HTTPException(503, detail={"code": str(error)}) from None
        task = printer_preview_monitor.start_probe(provider, connection.target, key)
    result = await _probe_result(task, provider, generation)
    async with printer_preview_monitor.activation_lock:
        await _require_enabled(db, True, provider, generation)
        _, preview = await _get_printer(printer_id, db)
        if connection != _connection(preview):
            raise HTTPException(409, detail={"code": "preview_changed"})
    return result


@router.get("/{printer_id}/camera/snapshot")
async def preview_camera_snapshot(printer_id: int, access: CameraAccess, db: AsyncSession = DB_SESSION) -> Response:
    if access.user is None and access.api_key is None:
        raise _disabled()
    await resolve_printer_visibility(db, access, Permission.CAMERA_VIEW, printer_id)
    async with printer_preview_monitor.activation_lock:
        printer, preview = await _get_printer(printer_id, db)
        provider = preview.provider
        generation = await _require_enabled(db, True, provider)
        source = _camera_source(printer)
        if source is None:
            raise _missing()
        await db.rollback()
        try:
            task = printer_preview_monitor.start_camera_read(*source, provider)
        except ProviderError as error:
            raise provider_error_response(error) from None
    try:
        frame = await task
    except asyncio.CancelledError:
        if generation != printer_preview_monitor.generation(provider):
            raise _disabled() from None
        raise

    async with printer_preview_monitor.activation_lock:
        await _require_enabled(db, True, provider, generation)
        await resolve_printer_visibility(db, access, Permission.CAMERA_VIEW, printer_id)
        printer, _ = await _get_printer(printer_id, db)
        if source != _camera_source(printer):
            raise _missing()
    if not frame:
        raise HTTPException(503, detail={"code": "camera_unavailable"})
    return Response(frame, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


async def _start_configuration(db: AsyncSession, admin: User | None, provider: str) -> int:
    async with printer_preview_monitor.activation_lock:
        generation = await _require_enabled(db, admin is not None, provider)
        await db.rollback()
        return generation


@router.post("/test")
async def test_connection(data: ConnectionDetails, admin: Admin, db: AsyncSession = DB_SESSION) -> dict:
    generation = await _start_configuration(db, admin, data.provider)
    return await _probe(db, data.provider, generation, await _target(data.url), _read_api_key(data.api_key))


@router.post("/", status_code=201)
async def create_preview(data: PreviewPrinterInput, admin: Admin, db: AsyncSession = DB_SESSION) -> dict:
    provider = data.provider
    generation = await _start_configuration(db, admin, provider)
    name = _name(data.name)
    model = _label(data.model, invalid_code="invalid_model")
    location = _label(data.location, invalid_code="invalid_location")
    target = await _target(data.url)
    key = _read_api_key(data.api_key)
    encrypted_key = _encrypt_key(key)
    camera = await _validated_camera(data.camera)
    await _probe(db, provider, generation, target, key)
    async with printer_preview_monitor.activation_lock:
        await prepare_printer_scope_write(db)
        await _require_enabled(db, True, provider, generation)
        identity = _PREVIEW_PRINTERS[provider](
            **preview_identity_fields(name, provider),
            model=model,
            location=location,
        )
        _set_camera(identity, camera)
        db.add(identity)
        await db.flush()
        if admin is not None and admin.allowed_printer_ids is not None:
            # A scoped admin cannot manage what its own scope excludes, so without
            # this the device it just enrolled is invisible to it. The scope is
            # extended, never replaced, and written only for the caller's own row:
            # this is a self-grant, deliberately not behind USERS_UPDATE.
            scoped_admin = await db.get(User, admin.id, populate_existing=True)
            scope = list(scoped_admin.allowed_printer_ids or []) if scoped_admin is not None else None
            if scoped_admin is not None and scope is not None and identity.id not in scope:
                scoped_admin.allowed_printer_ids = [*scope, identity.id]
                _logger.info(
                    "Preview %s added %s to the printer scope of user %s", identity.id, provider, scoped_admin.id
                )
        preview = PrinterPreview(
            printer_id=identity.id,
            name=name,
            provider=data.provider,
            url=target.url,
            address=target.address,
            encrypted_key=encrypted_key,
        )
        db.add(preview)
        await _commit(db)
        await db.refresh(identity)
        await db.refresh(preview)
        return _view(identity, preview, can_manage=True)


@router.patch("/{printer_id}")
async def update_preview(
    printer_id: int, data: PreviewPrinterUpdate, admin: Admin, db: AsyncSession = DB_SESSION
) -> dict:
    if admin is None:
        raise _disabled()
    if not user_can_access_printer(admin, printer_id):
        raise _missing()
    name = _name(data.name)
    model = _label(data.model, invalid_code="invalid_model") if "model" in data.model_fields_set else None
    location = _label(data.location, invalid_code="invalid_location") if "location" in data.model_fields_set else None
    async with printer_preview_monitor.activation_lock:
        printer, preview = await _get_printer(printer_id, db)
        provider = preview.provider
        generation = await _require_enabled(db, True, provider)
        previous_details = (printer.name, printer.model, printer.location)
        previous = _connection(preview)
        previous_camera = _camera_source(printer)
        await db.rollback()
    camera = await _validated_camera(data.camera) if "camera" in data.model_fields_set else previous_camera
    target = await _target(data.url) if data.url is not None else previous.target
    has_key_input = "api_key" in data.model_fields_set
    if target != previous.target and previous.encrypted_key is not None and not has_key_input:
        raise HTTPException(400, detail={"code": "credentials_required"})
    replacing_key = has_key_input or target != previous.target
    new_secret = previous.encrypted_key
    if replacing_key:
        key = _read_api_key(data.api_key)
        new_secret = _encrypt_key(key)
        await _probe(db, provider, generation, target, key)
    async with printer_preview_monitor.activation_lock:
        await prepare_printer_scope_write(db)
        await _require_enabled(db, True, provider, generation)
        printer, preview = await _get_printer(printer_id, db, lock=True)
        if (
            _connection(preview) != previous
            or (printer.name, printer.model, printer.location) != previous_details
            or _camera_source(printer) != previous_camera
        ):
            raise HTTPException(409, detail={"code": "preview_changed"})
        if replacing_key and await active_for_printer(db, printer_id):
            raise HTTPException(409, detail={"code": "dispatch_active"})
        preview.url = target.url
        preview.address = target.address
        preview.encrypted_key = new_secret
        if replacing_key:
            preview.raw_gcode_profile = None
            preview.approved_dispatch_profile_sha256 = None
            preview.approved_bgcode_profile_sha256 = None
        printer.name = preview.name = name
        if "model" in data.model_fields_set:
            printer.model = model
        if "location" in data.model_fields_set:
            printer.location = location
        _set_camera(printer, camera)
        await _commit(db)
        await db.refresh(printer)
        await db.refresh(preview)
        return _view(printer, preview, can_manage=True)


@router.put("/{printer_id}/gcode-profile")
async def set_gcode_profile(
    printer_id: int, data: RawGcodePrinterProfile, admin: Admin, db: AsyncSession = DB_SESSION
) -> dict:
    admin_id = admin.id if admin is not None else None
    async with printer_preview_monitor.activation_lock:
        await prepare_printer_scope_write(db)
        if admin_id is None:
            raise _disabled()
        current_admin = await db.get(User, admin_id, populate_existing=True)
        if current_admin is None or not current_admin.is_active or not current_admin.is_admin:
            raise HTTPException(403, "Administrator access is required.")
        if not user_can_access_printer(current_admin, printer_id):
            raise _missing()
        printer, preview = await _get_printer(printer_id, db, lock=True)
        await _require_enabled(db, True, preview.provider)
        current = preview.raw_gcode_profile
        if current is None or any(current.get(key) != value for key, value in data.model_dump().items()):
            if await active_for_printer(db, printer_id):
                raise HTTPException(409, detail={"code": "dispatch_active"})
            preview.approved_dispatch_profile_sha256 = None
            preview.approved_bgcode_profile_sha256 = None
            preview.raw_gcode_profile = StoredRawGcodePrinterProfile(
                **data.model_dump(), binding_id=uuid4()
            ).model_dump(mode="json")
        result = _view(printer, preview, can_manage=True)
        await _commit(db)
    return result


@router.put("/{printer_id}/gcode-profile/approval")
async def set_gcode_profile_approval(
    printer_id: int,
    data: DispatchProfileApproval,
    admin: Admin,
    db: AsyncSession = DB_SESSION,
    file_type: Literal["gcode", "bgcode"] = "gcode",
) -> DispatchProfileApproval:
    if admin is None:
        raise _disabled()
    admin_id = admin.id
    async with printer_preview_monitor.activation_lock:
        await prepare_printer_scope_write(db)
        _, preview = await _get_printer(printer_id, db, lock=True)
        current_admin = await db.get(User, admin_id, populate_existing=True)
        if current_admin is None or not current_admin.is_active or not current_admin.is_admin:
            raise HTTPException(403, "Administrator access is required.")
        if not user_can_access_printer(current_admin, printer_id):
            raise _missing()
        if file_type == "bgcode" and preview.provider != "prusalink":
            raise _missing()
        if data.approved:
            if not raw_gcode_format_allowed(preview.provider, file_type):
                raise _disabled()
            await _require_enabled(db, True, preview.provider)
        # A drifted profile is as unusable as a missing one and must be saved again.
        profile = _stored_profile(preview.raw_gcode_profile, printer_id=printer_id)
        if profile is None:
            raise HTTPException(409, detail={"code": "profile_required"})
        if profile.sha256 != data.profile_sha256:
            raise HTTPException(409, detail={"code": "profile_changed"})

        previous = preview.approved_profile_for(file_type)
        approved = profile.sha256 if data.approved else None
        if previous == approved:
            return data
        if file_type == "bgcode":
            preview.approved_bgcode_profile_sha256 = approved
        else:
            preview.approved_dispatch_profile_sha256 = approved
        if previous == profile.sha256 and approved is None:
            await revoke_profile_attempts(db, preview, profile.sha256, file_type=file_type)
        await _commit(db)
    _logger.info(
        "Dispatch profile approval changed: printer_id=%s file_type=%s profile_sha256=%s approved=%s actor_id=%s",
        printer_id,
        file_type,
        data.profile_sha256,
        data.approved,
        admin_id,
    )
    return data


@router.delete("/{printer_id}", status_code=204)
async def delete_preview(printer_id: int, admin: Admin, db: AsyncSession = DB_SESSION) -> Response:
    from backend.app.api.routes.smart_plugs import forget_deleted_smart_plug
    from backend.app.api.routes.virtual_printers import finish_virtual_printer_deletions

    async with printer_preview_monitor.activation_lock:
        if admin is None or not user_can_access_printer(admin, printer_id):
            raise _missing() if admin is not None else _disabled()
        await prepare_printer_scope_write(db)
        printer, preview = await _get_printer(printer_id, db, lock=True)
        # No beta gate here on purpose: switching a provider off must never strand
        # a configured device, otherwise the row can neither be edited nor removed.
        if await active_for_printer(db, printer_id):
            raise HTTPException(409, detail={"code": "dispatch_active"})
        # Archives are observation history, not this preview's property: they are
        # detached instead of deleted, and a running print blocks the removal.
        deletion = await delete_printer_identity_rows(
            db,
            printer,
            delete_archives=False,
            dependent_rows=(preview,),
            guard_running_print=True,
        )
        printer_preview_monitor.discard(printer_id)
    for plug_id, plug_type in deletion.plugs:
        forget_deleted_smart_plug(plug_id, plug_type)
    await finish_virtual_printer_deletions(deletion.upload_dirs)
    await forget_deleted_printer(printer_id)
    return Response(status_code=204)
