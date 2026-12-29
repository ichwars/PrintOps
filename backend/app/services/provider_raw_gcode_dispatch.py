"""Run an explicit, reserved raw-file job through a configured provider."""

import asyncio
from datetime import UTC, datetime, timedelta
from weakref import WeakValueDictionary

import httpx
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.auth import user_can_access_printer
from backend.app.core.encryption import mfa_decrypt
from backend.app.core.permissions import Permission
from backend.app.core.row_visibility import RowVisibility, require_archive_source, require_library_source
from backend.app.core.user_printer_scope import prepare_printer_scope_write
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import PrinterIdentity
from backend.app.models.printer_preview import PrinterPreview
from backend.app.models.provider_dispatch import DispatchPhase, ProviderDispatchAttempt
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.services.library_dispatch_archive import archive_raw_gcode_dispatch
from backend.app.services.printer_providers.beta import (
    BETA_SETTING_KEYS,
    preview_printer_query,
    raw_gcode_format_allowed,
)
from backend.app.services.printer_providers.monitor import printer_preview_monitor
from backend.app.services.printer_providers.moonraker_jobs import JobControl, MoonrakerJobClient
from backend.app.services.printer_providers.octoprint import OctoPrintClient
from backend.app.services.printer_providers.prusalink import PrusaLinkClient, PrusaLinkUsbFile
from backend.app.services.printer_providers.transport import PrinterTarget, ProviderError
from backend.app.services.provider_dispatch_state import (
    mark_upload_verified,
    matches_reconciliation_profile,
    open_start_window,
    quarantine_upload,
    record_start_response,
    release_before_start,
    reserve_attempt,
)
from backend.app.services.queue_material_policy import material_allowlist
from backend.app.services.queue_source_metadata import resolve_verified_raw_gcode
from backend.app.services.raw_gcode_compatibility import missing_compatibility_fields, parse_stored_profile
from backend.app.utils.library_files import RawGcodeError

_octoprint_controls: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()


def _provider_key(preview: PrinterPreview) -> str | None:
    try:
        return mfa_decrypt(preview.encrypted_key) if preview.encrypted_key else None
    except RuntimeError:
        raise ProviderError("provider_credentials_unavailable") from None


def _matches_preview_device(preview: PrinterPreview, attempt: ProviderDispatchAttempt) -> bool:
    """True while *preview* still targets the device and profile of *attempt*.

    Identity only, no approval: provider plus the hash of the stored raw-G-code
    profile. A preview that was re-pointed at another device, or re-bound to a
    different profile, fails this check, so a stale attempt can never steer an
    unrelated printer. An unparsable stored profile counts as a mismatch.
    """
    if preview.provider != attempt.provider:
        return False
    profile = parse_stored_profile(preview.raw_gcode_profile, printer_id=preview.printer_id)
    return profile is not None and profile.sha256 == attempt.profile_sha256


async def _check_current_job(
    db: AsyncSession, queue_id: int, printer_id: int, operator_id: int, *, lock_switch: bool = False
) -> tuple[PrintQueueItem, PrinterPreview, dict]:
    if lock_switch:
        try:
            await prepare_printer_scope_write(db)
        except HTTPException:
            raise ProviderError("dispatch_cancelled") from None
    item = await db.get(PrintQueueItem, queue_id)
    if (
        item is None
        or item.printer_id != printer_id
        or item.status != "pending"
        or not item.manual_start
        or not item.raw_gcode_binding
        or not item.raw_gcode_binding.get("plate_ready")
        or (item.scheduled_time and item.scheduled_time > datetime.now(UTC).replace(tzinfo=None))
    ):
        raise ProviderError("invalid_dispatch_binding")
    owner = await db.get(User, item.created_by_id) if item.created_by_id is not None else None
    operator = owner if item.created_by_id == operator_id else await db.get(User, operator_id)
    if (
        owner is None
        or not owner.is_active
        or not owner.has_permission(Permission.QUEUE_CREATE.value)
        or not owner.has_permission(Permission.PRINTERS_READ.value)
        or not user_can_access_printer(owner, printer_id)
        or operator is None
        or not operator.is_active
        or not user_can_access_printer(operator, printer_id)
        or not operator.has_permission(Permission.PRINTERS_CONTROL.value)
        or not operator.has_permission(Permission.PRINTERS_FILES.value)
        or not (
            operator.has_permission(Permission.QUEUE_UPDATE_ALL.value)
            or (operator.id == owner.id and operator.has_permission(Permission.QUEUE_UPDATE_OWN.value))
        )
    ):
        raise ProviderError("dispatch_access_denied")
    binding = item.raw_gcode_binding
    if binding["confirmed_metadata_fields"] and not owner.has_permission(Permission.PRINTERS_UPDATE.value):
        raise ProviderError("dispatch_access_denied")

    query = preview_printer_query().where(PrinterIdentity.id == printer_id)
    if lock_switch:
        query = query.with_for_update()
    result = await db.execute(query)
    target = result.one_or_none()
    if target is None:
        raise ProviderError("printer_not_found")
    printer, preview = target
    enabled_query = select(Settings.value).where(Settings.key == BETA_SETTING_KEYS[preview.provider])
    if lock_switch:
        enabled_query = enabled_query.with_for_update()
    if await db.scalar(enabled_query) != "true":
        raise ProviderError("provider_beta_disabled")
    profile = parse_stored_profile(preview.raw_gcode_profile, printer_id=printer_id)
    if profile is None or printer.awaiting_plate_clear:
        raise ProviderError("printer_not_ready")
    if binding["printer_id"] != printer_id or binding["profile_sha256"] != profile.sha256:
        raise ProviderError("profile_changed")
    file_type = binding.get("file_type", "gcode")
    if not raw_gcode_format_allowed(preview.provider, file_type):
        raise ProviderError("unverified_source")
    if preview.approved_profile_for(file_type) != profile.sha256:
        raise ProviderError("provider_dispatch_unapproved")
    allowed = await material_allowlist(db, owner.id)
    if allowed is not None and binding["material"] not in allowed:
        raise ProviderError("material_policy_restricted")

    visibility = RowVisibility(owner, None, False)
    try:
        if item.archive_id is not None:
            row = await require_archive_source(db, item.archive_id, visibility)
            source_hash = row.content_hash
        elif item.library_file_id is not None:
            row = await require_library_source(db, item.library_file_id, visibility)
            source_hash = row.file_hash
        else:
            raise ProviderError("invalid_dispatch_binding")
    except HTTPException:
        raise ProviderError("dispatch_access_denied") from None
    if source_hash != binding["source_sha256"]:
        raise ProviderError("source_changed")
    return item, preview, binding


async def dispatch_staged_raw_job(
    sessions: async_sessionmaker[AsyncSession],
    client: httpx.AsyncClient,
    *,
    queue_id: int,
    printer_id: int,
    operator_id: int,
    plate_confirmed: bool,
) -> str:
    """Reserve, transfer and send once. The caller owns the write rollout gate."""
    if plate_confirmed is not True:
        raise ProviderError("plate_confirmation_required")
    try:
        async with sessions() as db:
            item, _, binding = await _check_current_job(db, queue_id, printer_id, operator_id)
            source_hash = binding["source_sha256"]
            archive = await archive_raw_gcode_dispatch(db, item, source_hash)
            archive_id = archive.id
        async with printer_preview_monitor.activation_lock, sessions() as db:
            await _check_current_job(db, queue_id, printer_id, operator_id, lock_switch=True)
            attempt = await reserve_attempt(db, queue_id=queue_id, printer_id=printer_id, archive_id=archive_id)
    except RawGcodeError:
        raise ProviderError("unverified_source") from None
    if attempt is None:
        raise ProviderError("device_or_job_already_claimed")

    sent = False
    try:
        async with sessions() as db:
            _, preview, binding = await _check_current_job(db, queue_id, printer_id, operator_id)
            file_type = binding.get("file_type", "gcode")
            source = await resolve_verified_raw_gcode(
                db, PrintQueueItem(archive_id=archive_id), attempt.source_sha256, allow_bgcode=file_type == "bgcode"
            )
            if source.file_type != file_type or not attempt.remote_path.endswith(f".{file_type}"):
                raise ProviderError("unverified_source")
            profile = parse_stored_profile(preview.raw_gcode_profile, printer_id=printer_id)
            if profile is None:
                # The stored profile changed between the two reads of this dispatch.
                raise ProviderError("profile_changed")
            if (
                missing_compatibility_fields(source.compatibility_metadata, profile, binding["material"])
                != binding["confirmed_metadata_fields"]
            ):
                raise ProviderError("unverified_source")
            target = PrinterTarget(preview.url, preview.address, prusalink_bgcode=file_type == "bgcode")
            key = _provider_key(preview)
            provider = preview.provider
            encrypted_key = preview.encrypted_key
        if provider != attempt.provider:
            raise ProviderError("profile_changed")
        prusa = PrusaLinkClient(client, target, api_key=key) if provider == "prusalink" else None
        moonraker = MoonrakerJobClient(client, target, key) if provider == "moonraker" else None
        octoprint = OctoPrintClient(client, target, key) if provider == "octoprint" else None
        if octoprint is not None:
            await octoprint.identify()
        async with printer_preview_monitor.activation_lock, sessions() as db:
            _, current, current_binding = await _check_current_job(
                db, queue_id, printer_id, operator_id, lock_switch=True
            )
            if (current.provider, current.url, current.address, current.encrypted_key) != (
                provider,
                target.url,
                target.address,
                encrypted_key,
            ) or current_binding.get("file_type", "gcode") != file_type:
                raise ProviderError("profile_changed")
            revoked = await db.scalar(
                select(ProviderDispatchAttempt.approval_revoked).where(ProviderDispatchAttempt.id == attempt.id)
            )
            if revoked is not False:
                raise ProviderError("dispatch_cancelled")
            if prusa is not None:
                upload = prusa.upload("/usb", attempt.remote_path, source.content)
            elif moonraker is not None:
                upload = moonraker.upload(attempt.remote_path, source.content, attempt.source_sha256)
            elif octoprint is not None:
                upload = octoprint.upload(attempt.remote_path, source.content)
            else:
                raise ProviderError("unsupported_provider")
            uploading = asyncio.create_task(upload)
        await uploading
        async with sessions() as db:
            if not await mark_upload_verified(db, attempt.id):
                raise ProviderError("dispatch_cancelled")

        async def open_window(remote_file_alias: str | None = None) -> bool:
            nonlocal sent
            async with printer_preview_monitor.activation_lock, sessions() as db:
                _, current, current_binding = await _check_current_job(
                    db, queue_id, printer_id, operator_id, lock_switch=True
                )
                if (current.provider, current.url, current.address, current.encrypted_key) != (
                    provider,
                    target.url,
                    target.address,
                    encrypted_key,
                ) or current_binding.get("file_type", "gcode") != file_type:
                    raise ProviderError("profile_changed")
                sent = await open_start_window(db, attempt.id, remote_file_alias=remote_file_alias)
                return sent

        if prusa is not None:
            await prusa.start_usb(
                attempt.remote_path, attempt.source_sha256, len(source.content), open_window=open_window
            )
        elif moonraker is not None:
            await moonraker.start(
                attempt.remote_path, attempt.source_sha256, len(source.content), open_window=open_window
            )
        elif octoprint is not None:
            await octoprint.start(
                attempt.remote_path, attempt.source_sha256, len(source.content), open_window=open_window
            )
    except (ProviderError, RawGcodeError) as exc:
        async with sessions() as db:
            if sent:
                await record_start_response(db, attempt.id, accepted=False)
            elif isinstance(exc, ProviderError) and str(exc) == "unexpected_upload_start":
                await quarantine_upload(db, attempt.id)
            else:
                await release_before_start(db, attempt.id)
        if isinstance(exc, RawGcodeError):
            raise ProviderError("unverified_source") from None
        raise

    async with sessions() as db:
        await record_start_response(db, attempt.id, accepted=True)
    return attempt.id


async def control_active_raw_job(
    sessions: async_sessionmaker[AsyncSession],
    client: httpx.AsyncClient,
    *,
    queue_id: int,
    printer_id: int,
    operator_id: int,
    action: JobControl,
) -> str:
    """Let authorized operators control only an already observed provider job."""
    async with sessions() as db:
        item = await db.get(PrintQueueItem, queue_id)
        operator = await db.get(User, operator_id)
        if (
            item is None
            or item.printer_id != printer_id
            or not item.raw_gcode_binding
            or operator is None
            or not operator.is_active
            or not user_can_access_printer(operator, printer_id)
            or not operator.has_permission(Permission.PRINTERS_CONTROL.value)
            or not (
                operator.has_permission(Permission.QUEUE_UPDATE_ALL.value)
                or (operator.id == item.created_by_id and operator.has_permission(Permission.QUEUE_UPDATE_OWN.value))
            )
        ):
            raise ProviderError("dispatch_access_denied")
        attempt = await db.scalar(
            select(ProviderDispatchAttempt).where(
                ProviderDispatchAttempt.queue_id == queue_id,
                ProviderDispatchAttempt.printer_id == printer_id,
                ProviderDispatchAttempt.provider.in_(BETA_SETTING_KEYS),
                ProviderDispatchAttempt.phase.in_((DispatchPhase.PRINTING, DispatchPhase.PAUSED)),
            )
        )
        preview = await db.scalar(select(PrinterPreview).where(PrinterPreview.printer_id == printer_id))
        if attempt is None or preview is None or not _matches_preview_device(preview, attempt):
            raise ProviderError("different_device_job")
        if action == "resume" and (
            preview.approved_profile_for(attempt.file_type) != attempt.profile_sha256
            or not raw_gcode_format_allowed(preview.provider, attempt.file_type)
        ):
            raise ProviderError("different_device_job")
        target = PrinterTarget(
            preview.url, preview.address, prusalink_bgcode=attempt.provider == "prusalink" and attempt.is_bgcode
        )
        key = _provider_key(preview)

    async def authorize() -> None:
        # The device status read may have outlasted the approval. Serialize
        # admission of the command with profile revocation after that read.
        #
        # Withdrawing the profile approval must not turn an already running
        # device job into an uncontrollable one. ``cancel`` and ``pause`` only
        # stop motion, so they stay available while the preview still describes
        # this attempt's device (provider plus profile hash, see
        # ``_matches_preview_device``) - the foreign-device protection is kept,
        # the approval requirement is not. ``resume`` restarts motion on a
        # device whose profile the operator just unapproved, so it keeps
        # requiring the live approval match.
        async with printer_preview_monitor.activation_lock, sessions() as db:
            current = await db.scalar(
                select(PrinterPreview)
                .join(ProviderDispatchAttempt, ProviderDispatchAttempt.printer_id == PrinterPreview.printer_id)
                .where(
                    ProviderDispatchAttempt.id == attempt.id,
                    ProviderDispatchAttempt.phase.in_((DispatchPhase.PRINTING, DispatchPhase.PAUSED)),
                    PrinterPreview.provider == attempt.provider,
                )
            )
            if current is None or not _matches_preview_device(current, attempt):
                raise ProviderError("different_device_job")
            if action == "resume" and (
                current.approved_profile_for(attempt.file_type) != attempt.profile_sha256
                or not raw_gcode_format_allowed(current.provider, attempt.file_type)
            ):
                raise ProviderError("different_device_job")

    if attempt.provider == "prusalink":
        if not attempt.remote_file_alias or not attempt.external_job_id or not attempt.external_job_id.isdecimal():
            raise ProviderError("different_device_job")
        await PrusaLinkClient(client, target, api_key=key).control(
            int(attempt.external_job_id),
            action,
            expected_file=PrusaLinkUsbFile(attempt.remote_path, attempt.remote_file_alias),
            authorize=authorize,
        )
    elif attempt.provider == "octoprint":
        async with _octoprint_controls.setdefault(printer_id, asyncio.Lock()):
            await OctoPrintClient(client, target, key).control(attempt.remote_path, action, authorize=authorize)
    else:
        await MoonrakerJobClient(client, target, key).control(attempt.remote_path, action, authorize=authorize)
    return attempt.id


async def resolve_uncertain_raw_job(
    sessions: async_sessionmaker[AsyncSession],
    client: httpx.AsyncClient,
    *,
    queue_id: int,
    printer_id: int,
    operator_id: int,
    reason: str,
) -> str:
    """Close uncertainty after a fresh idle observation and an attributable decision."""
    reason = reason.strip()
    if not 8 <= len(reason) <= 500 or not reason.isprintable():
        raise ProviderError("resolution_reason_required")
    async with sessions() as db:
        operator = await db.get(User, operator_id)
        if (
            operator is None
            or not operator.is_active
            or not operator.is_admin
            or not user_can_access_printer(operator, printer_id)
        ):
            raise ProviderError("dispatch_access_denied")
        attempt = await db.scalar(
            select(ProviderDispatchAttempt).where(
                ProviderDispatchAttempt.queue_id == queue_id,
                ProviderDispatchAttempt.printer_id == printer_id,
                ProviderDispatchAttempt.phase == DispatchPhase.UNKNOWN,
            )
        )
        preview = await db.scalar(select(PrinterPreview).where(PrinterPreview.printer_id == printer_id))
        if (
            attempt is None
            or attempt.provider not in BETA_SETTING_KEYS
            or preview is None
            or not matches_reconciliation_profile(preview, attempt)
            or datetime.now(UTC).replace(tzinfo=None) - (attempt.start_window_at or attempt.reserved_at)
            < timedelta(seconds=30)
        ):
            raise ProviderError("dispatch_not_resolvable")
        target = PrinterTarget(preview.url, preview.address)
        key = _provider_key(preview)
    if attempt.provider == "prusalink":
        snapshot = await PrusaLinkClient(client, target, api_key=key).observe()
        idle = snapshot.observation.activity == "idle"
    elif attempt.provider == "octoprint":
        snapshot = await OctoPrintClient(client, target, key).observe()
        idle = snapshot.observation.activity == "idle"
    else:
        state, _, busy = await MoonrakerJobClient(client, target, key).observe_job()
        idle = not busy and state in {"standby", "complete", "cancelled", "error"}
    if not idle:
        raise ProviderError("printer_not_idle")
    async with sessions() as db:
        now = datetime.now(UTC).replace(tzinfo=None)
        result = await db.scalar(
            update(ProviderDispatchAttempt)
            .where(
                ProviderDispatchAttempt.id == attempt.id,
                ProviderDispatchAttempt.phase == DispatchPhase.UNKNOWN,
                ProviderDispatchAttempt.last_observed_at.is_not_distinct_from(attempt.last_observed_at),
            )
            .values(phase=DispatchPhase.RESOLVED, resolution_note=reason, resolved_by_id=operator_id, closed_at=now)
            .returning(ProviderDispatchAttempt.id)
        )
        if result is None:
            raise ProviderError("dispatch_changed")
        await db.execute(
            update(PrintQueueItem)
            .where(
                PrintQueueItem.id == queue_id,
                PrintQueueItem.printer_id == printer_id,
                PrintQueueItem.status.in_(("printing", "pending")),
            )
            .values(status="cancelled", completed_at=now, waiting_reason=None, error_message=None)
        )
        await db.commit()
    return attempt.id
