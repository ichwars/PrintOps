"""Atomic reservation and command boundary for provider-owned queue items."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import exists, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from backend.app.models.archive import PrintArchive
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import PrinterIdentity
from backend.app.models.printer_preview import PrinterPreview
from backend.app.models.provider_dispatch import ACTIVE_DISPATCH_PHASES, DispatchPhase, ProviderDispatchAttempt
from backend.app.services.printer_providers.beta import BETA_SETTING_KEYS, raw_gcode_format_allowed
from backend.app.services.queue_source_metadata import RAW_GCODE_METADATA_KEYS
from backend.app.services.raw_gcode_compatibility import parse_stored_profile


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def in_flight_queue_item() -> ColumnElement[bool]:
    """Return the SQL predicate marking a queue item as still in flight.

    Single source of truth for "this queue row must survive": the scheduler
    counts it to answer the delete-confirm dialog and re-checks it under the
    row lock before deleting an archive. A queue item is in flight when it is
    ``printing`` *or* when a provider dispatch attempt for it is still in an
    active phase.

    The attempt branch is what closes the data-loss window of the beta raw
    dispatch: a dispatched job keeps its queue row at ``pending`` until the
    first live observation promotes it (``provider_print_reconciliation``
    ``_observe_queue_start``), which can take arbitrarily long without an
    observation. Deleting the archive in that window used to cascade into the
    queue row, after which the start/end observations had nothing left to
    record - no print log and no archive result were ever written.

    Bambu printers never own attempts (``reserve_attempt`` requires a beta
    provider), so for them the predicate degrades to ``status = 'printing'``.
    """
    # Keyed on queue_id alone: the attempt is the authoritative link to the
    # device job, even when the queue row was re-pointed at another printer.
    active_attempt = (
        select(ProviderDispatchAttempt.id)
        .where(
            ProviderDispatchAttempt.queue_id == PrintQueueItem.id,
            ProviderDispatchAttempt.phase.in_(ACTIVE_DISPATCH_PHASES),
        )
        .exists()
    )
    return or_(PrintQueueItem.status == "printing", active_attempt)


async def active_for_printer(db: AsyncSession, printer_id: int) -> bool:
    return bool(
        await db.scalar(
            select(
                exists().where(
                    ProviderDispatchAttempt.printer_id == printer_id,
                    ProviderDispatchAttempt.phase.in_(ACTIVE_DISPATCH_PHASES),
                )
            )
        )
    )


def matches_reconciliation_profile(preview: PrinterPreview, attempt: ProviderDispatchAttempt) -> bool:
    """True while *attempt* may still be observed and resolved on this preview.

    A stored profile written by an older schema cannot belong to the attempt, so
    drift reads as "no match" (see ``parse_stored_profile``) instead of raising
    a validation error out of the reconciliation loop.
    """
    if preview.provider != attempt.provider:
        return False
    if not (attempt.approval_revoked or preview.approved_profile_for(attempt.file_type) == attempt.profile_sha256):
        return False
    profile = parse_stored_profile(preview.raw_gcode_profile, printer_id=preview.printer_id)
    return profile is not None and profile.sha256 == attempt.profile_sha256


async def revoke_profile_attempts(
    db: AsyncSession, preview: PrinterPreview, profile_sha256: str, *, file_type: str
) -> None:
    await db.execute(
        update(ProviderDispatchAttempt)
        .where(
            ProviderDispatchAttempt.printer_id == preview.printer_id,
            ProviderDispatchAttempt.provider == preview.provider,
            ProviderDispatchAttempt.profile_sha256 == profile_sha256,
            ProviderDispatchAttempt.is_bgcode == (file_type == "bgcode"),
            ProviderDispatchAttempt.phase.in_(ACTIVE_DISPATCH_PHASES),
        )
        .values(approval_revoked=True)
    )


async def reserve_attempt(
    db: AsyncSession, *, queue_id: int, printer_id: int, archive_id: int
) -> ProviderDispatchAttempt | None:
    """Reserve one device and one pending job for a verified archive."""
    # The same printer row serializes preview reconfiguration and deletion.
    provider = await db.scalar(
        update(PrinterIdentity)
        .where(PrinterIdentity.id == printer_id, PrinterIdentity.provider.in_(BETA_SETTING_KEYS))
        .values(id=PrinterIdentity.id, updated_at=PrinterIdentity.updated_at)
        .returning(PrinterIdentity.provider)
    )
    if provider is None:
        return None
    item = await db.scalar(
        select(PrintQueueItem)
        .where(
            PrintQueueItem.id == queue_id,
            PrintQueueItem.printer_id == printer_id,
            PrintQueueItem.status == "pending",
            PrintQueueItem.manual_start.is_(True),
        )
        .with_for_update()
    )
    if item is None or not item.raw_gcode_binding or item.created_by_id is None:
        return None
    archive = await db.get(PrintArchive, archive_id, populate_existing=True)
    binding = item.raw_gcode_binding
    file_type = binding.get("file_type", "gcode")
    if (
        binding["printer_id"] != printer_id
        or archive is None
        or archive.deleted_at is not None
        or archive.content_hash != binding["source_sha256"]
        or not raw_gcode_format_allowed(provider, file_type)
        or RAW_GCODE_METADATA_KEYS[file_type] not in (archive.extra_data or {})
        or (item.archive_id is not None and item.archive_id != archive.id)
        or (
            item.archive_id is None
            and (
                archive.source_library_file_id != item.library_file_id
                or archive.printer_id != printer_id
                or archive.created_by_id != item.created_by_id
            )
        )
    ):
        return None
    attempt_id = uuid4().hex
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    attempt = await db.scalar(
        insert(ProviderDispatchAttempt)
        .values(
            id=attempt_id,
            queue_id=item.id,
            printer_id=printer_id,
            archive_id=archive_id,
            owner_id=item.created_by_id,
            provider=provider,
            profile_sha256=binding["profile_sha256"],
            source_sha256=binding["source_sha256"],
            remote_path=f"printops-{attempt_id}.{file_type}",
            phase=DispatchPhase.RESERVED,
            reserved_at=_now(),
        )
        .on_conflict_do_nothing()
        .returning(ProviderDispatchAttempt)
    )
    await db.commit()
    return attempt


async def mark_upload_verified(db: AsyncSession, attempt_id: str) -> bool:
    return await _transition(db, attempt_id, DispatchPhase.RESERVED, DispatchPhase.UPLOADED, uploaded_at=_now())


async def open_start_window(db: AsyncSession, attempt_id: str, *, remote_file_alias: str | None = None) -> bool:
    """Persist before sending. A resumed worker must never resend an open window."""
    result = await db.scalar(
        update(ProviderDispatchAttempt)
        .where(
            ProviderDispatchAttempt.id == attempt_id,
            ProviderDispatchAttempt.phase == DispatchPhase.UPLOADED,
            ProviderDispatchAttempt.approval_revoked.is_(False),
            ProviderDispatchAttempt.provider.in_(("prusalink",) if remote_file_alias else ("moonraker", "octoprint")),
            select(PrintQueueItem.id)
            .where(
                PrintQueueItem.id == ProviderDispatchAttempt.queue_id,
                PrintQueueItem.printer_id == ProviderDispatchAttempt.printer_id,
                PrintQueueItem.status == "pending",
            )
            .exists(),
        )
        .values(phase=DispatchPhase.START_WINDOW, start_window_at=_now(), remote_file_alias=remote_file_alias)
        .returning(ProviderDispatchAttempt.id)
    )
    await db.commit()
    return result is not None


async def record_start_response(db: AsyncSession, attempt_id: str, *, accepted: bool) -> bool:
    if accepted:
        return await _transition(
            db, attempt_id, DispatchPhase.START_WINDOW, DispatchPhase.ACKNOWLEDGED, acknowledged_at=_now()
        )
    return await _transition(db, attempt_id, DispatchPhase.START_WINDOW, DispatchPhase.UNKNOWN)


async def quarantine_upload(db: AsyncSession, attempt_id: str) -> bool:
    """Keep the target reserved if the provider reports an unexpected autostart."""
    return await _transition(db, attempt_id, DispatchPhase.RESERVED, DispatchPhase.UNKNOWN)


async def release_before_start(db: AsyncSession, attempt_id: str) -> bool:
    """Release a claim only while the process can prove no start window opened."""
    return await _transition(
        db,
        attempt_id,
        (DispatchPhase.RESERVED, DispatchPhase.UPLOADED),
        DispatchPhase.NOT_STARTED,
        closed_at=_now(),
    )


async def cancel_pending_raw_item(db: AsyncSession, queue_id: int) -> bool:
    """Compete with the start-window CAS before recording a queue cancellation."""
    row_id = await db.scalar(
        update(PrintQueueItem)
        .where(
            PrintQueueItem.id == queue_id,
            PrintQueueItem.status == "pending",
            PrintQueueItem.raw_gcode_binding.is_not(None),
        )
        .values(status="cancelled", completed_at=_now())
        .returning(PrintQueueItem.id)
    )
    if row_id is None:
        await db.rollback()
        return False
    await db.execute(
        update(ProviderDispatchAttempt)
        .where(
            ProviderDispatchAttempt.queue_id == queue_id,
            ProviderDispatchAttempt.phase.in_((DispatchPhase.RESERVED, DispatchPhase.UPLOADED)),
        )
        .values(phase=DispatchPhase.NOT_STARTED, closed_at=_now())
    )
    if await db.scalar(
        select(
            exists().where(
                ProviderDispatchAttempt.queue_id == queue_id,
                ProviderDispatchAttempt.phase.in_(ACTIVE_DISPATCH_PHASES),
            )
        )
    ):
        await db.rollback()
        return False
    await db.commit()
    return True


async def _transition(db, attempt_id, previous, phase, **values) -> bool:
    if isinstance(previous, DispatchPhase):
        previous = (previous,)
    result = await db.scalar(
        update(ProviderDispatchAttempt)
        .where(ProviderDispatchAttempt.id == attempt_id, ProviderDispatchAttempt.phase.in_(previous))
        .values(phase=phase, **values)
        .returning(ProviderDispatchAttempt.id)
    )
    await db.commit()
    return result is not None
