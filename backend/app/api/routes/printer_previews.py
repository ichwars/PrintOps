"""Scoped observation and administrator enrollment for printer previews."""

import asyncio
import logging
from dataclasses import asdict
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, SecretStr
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
from backend.app.core.user_printer_scope import prepare_printer_scope_write, remove_printer_grants
from backend.app.models.printer import MoonrakerPrinter, OctoPrintPrinter, PrinterIdentity, PrusaLinkPrinter
from backend.app.models.printer_preview import PrinterPreview
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.services.camera_source_security import validate_local_http_camera
from backend.app.services.printer_providers.beta import (
    BETA_SETTING_KEYS,
    PreviewProvider,
    enabled_beta_providers,
    preview_printer_query,
    provider_beta_enabled,
)
from backend.app.services.printer_providers.monitor import MonitorConnection, printer_preview_monitor
from backend.app.services.printer_providers.transport import PrinterTarget, ProviderError, resolve_target
from backend.app.services.provider_dispatch_state import active_for_printer, revoke_profile_attempts
from backend.app.services.raw_gcode_compatibility import RawGcodePrinterProfile, StoredRawGcodePrinterProfile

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


async def _target(url: SecretStr) -> PrinterTarget:
    try:
        return await resolve_target(url.get_secret_value())
    except ProviderError as error:
        raise HTTPException(400, detail={"code": str(error)}) from None


async def _probe(db: AsyncSession, provider: str, generation: int, target: PrinterTarget, key: str | None) -> dict:
    try:
        async with printer_preview_monitor.activation_lock:
            await _require_enabled(db, True, provider, generation)
            await db.rollback()
            task = printer_preview_monitor.start_probe(provider, target, key)
        observation = await task
        if generation != printer_preview_monitor.generation(provider):
            raise _disabled()
        return asdict(observation)
    except ProviderError as error:
        raise HTTPException(400, detail={"code": str(error)}) from None
    except asyncio.CancelledError:
        if generation != printer_preview_monitor.generation(provider):
            raise _disabled() from None
        raise


async def _commit(db: AsyncSession) -> None:
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, detail={"code": "target_exists"}) from None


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
    profile_sha256 = None
    if raw_profile is not None:
        profile = StoredRawGcodePrinterProfile.model_validate(raw_profile)
        profile_sha256 = profile.sha256
        result["raw_gcode_profile"] = {**profile.model_dump(exclude={"binding_id"}), "sha256": profile_sha256}
    if can_manage:
        result.update(
            url=connection.target.url,
            can_dispatch_raw_gcode=profile_sha256 is not None and approved_profile == profile_sha256,
            has_api_key=connection.encrypted_key is not None,
            camera={"url": camera[0], "kind": camera[1]} if camera else None,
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
            raise HTTPException(503, detail={"code": str(error)}) from None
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
            model=(data.model or "").strip() or None,
            location=(data.location or "").strip() or None,
        )
        _set_camera(identity, camera)
        db.add(identity)
        await db.flush()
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
        printer.name = preview.name = name
        if "model" in data.model_fields_set:
            printer.model = (data.model or "").strip() or None
        if "location" in data.model_fields_set:
            printer.location = (data.location or "").strip() or None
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
            preview.raw_gcode_profile = StoredRawGcodePrinterProfile(
                **data.model_dump(), binding_id=uuid4()
            ).model_dump(mode="json")
        result = _view(printer, preview, can_manage=True)
        await _commit(db)
    return result


@router.put("/{printer_id}/gcode-profile/approval")
async def set_gcode_profile_approval(
    printer_id: int, data: DispatchProfileApproval, admin: Admin, db: AsyncSession = DB_SESSION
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
        if data.approved:
            await _require_enabled(db, True, preview.provider)
        if preview.raw_gcode_profile is None:
            raise HTTPException(409, detail={"code": "profile_required"})
        profile = StoredRawGcodePrinterProfile.model_validate(preview.raw_gcode_profile)
        if profile.sha256 != data.profile_sha256:
            raise HTTPException(409, detail={"code": "profile_changed"})

        previous = preview.approved_dispatch_profile_sha256
        approved = profile.sha256 if data.approved else None
        if previous == approved:
            return data
        preview.approved_dispatch_profile_sha256 = approved
        if previous == profile.sha256 and approved is None:
            await revoke_profile_attempts(db, preview, profile.sha256)
        await _commit(db)
    _logger.info(
        "Dispatch profile approval changed: printer_id=%s profile_sha256=%s approved=%s actor_id=%s",
        printer_id,
        data.profile_sha256,
        data.approved,
        admin_id,
    )
    return data


@router.delete("/{printer_id}", status_code=204)
async def delete_preview(printer_id: int, admin: Admin, db: AsyncSession = DB_SESSION) -> Response:
    async with printer_preview_monitor.activation_lock:
        if admin is None or not user_can_access_printer(admin, printer_id):
            raise _missing() if admin is not None else _disabled()
        await prepare_printer_scope_write(db)
        printer, preview = await _get_printer(printer_id, db, lock=True)
        await _require_enabled(db, True, preview.provider)
        if await active_for_printer(db, printer_id):
            raise HTTPException(409, detail={"code": "dispatch_active"})
        await remove_printer_grants(db, printer_id)
        # Explicit delete also covers SQLite installations with FK enforcement off.
        await db.delete(preview)
        await db.flush()
        await db.delete(printer)
        await _commit(db)
        printer_preview_monitor.discard(printer_id)
        return Response(status_code=204)
