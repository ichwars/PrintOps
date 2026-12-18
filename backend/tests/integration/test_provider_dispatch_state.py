"""Provider attempt locks survive process and database session boundaries."""

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.core.printer_provider_migration import moonraker_identity_fields
from backend.app.models.archive import PrintArchive
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import MoonrakerPrinter
from backend.app.models.printer_preview import PrinterPreview
from backend.app.models.provider_dispatch import DispatchPhase, ProviderDispatchAttempt
from backend.app.models.user import User
from backend.app.services.archive import _count_related_queue_items, lock_archive_queue_for_deletion
from backend.app.services.printer_providers.transport import ProviderError
from backend.app.services.provider_dispatch_state import (
    active_for_printer,
    cancel_pending_raw_item,
    mark_upload_verified,
    open_start_window,
    record_start_response,
    release_before_start,
    reserve_attempt,
)
from backend.app.services.provider_raw_gcode_dispatch import control_active_raw_job
from backend.app.services.raw_gcode_compatibility import StoredRawGcodePrinterProfile

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.integration,
    pytest.mark.parametrize("test_engine", ["file"], indirect=True),
]


async def _staged_jobs(session):
    printer = MoonrakerPrinter(**moonraker_identity_fields("Simulated"))
    user = User(username="simulated-dispatch-owner")
    session.add_all((printer, user))
    await session.flush()
    archive = PrintArchive(
        printer_id=printer.id,
        filename="fixture.gcode",
        file_path="fixture.gcode",
        file_size=20,
        status="archived",
        content_hash="a" * 64,
        extra_data={"raw_gcode": {}},
        created_by_id=user.id,
    )
    session.add(archive)
    await session.flush()
    jobs = [
        PrintQueueItem(
            printer_id=printer.id,
            archive_id=archive.id,
            created_by_id=user.id,
            manual_start=True,
            raw_gcode_binding={
                "printer_id": printer.id,
                "source_sha256": archive.content_hash,
                "profile_sha256": "b" * 64,
            },
        )
        for _ in range(2)
    ]
    session.add_all(jobs)
    await session.commit()
    return printer.id, archive.id, jobs[0].id, jobs[1].id


async def test_attempt_claim_and_start_window_are_single_winner_across_sessions(test_engine, db_session):
    printer_id, archive_id, first_id, second_id = await _staged_jobs(db_session)
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)

    async def reserve(queue_id):
        async with sessions() as session:
            return await reserve_attempt(session, queue_id=queue_id, printer_id=printer_id, archive_id=archive_id)

    results = await asyncio.gather(reserve(first_id), reserve(first_id), reserve(second_id))
    (attempt,) = [claim for claim in results if claim is not None]
    other_id = second_id if attempt.queue_id == first_id else first_id
    assert attempt.remote_path == f"printops-{attempt.id}.gcode"

    async with sessions() as session:
        assert await mark_upload_verified(session, attempt.id)

    async def open_window():
        async with sessions() as session:
            return await open_start_window(session, attempt.id)

    assert sorted(await asyncio.gather(open_window(), open_window())) == [False, True]
    async with sessions() as restarted:
        current = await restarted.get(ProviderDispatchAttempt, attempt.id)
        assert current.phase == DispatchPhase.START_WINDOW and current.start_window_at
        assert not await release_before_start(restarted, attempt.id)
        assert not await cancel_pending_raw_item(restarted, attempt.queue_id)
        assert await record_start_response(restarted, attempt.id, accepted=False)
        await restarted.refresh(current)
        assert current.phase == DispatchPhase.UNKNOWN and current.acknowledged_at is None
        assert await active_for_printer(restarted, printer_id)
        assert (
            await restarted.scalar(select(PrintQueueItem.status).where(PrintQueueItem.id == attempt.queue_id))
            == "pending"
        )
    assert await reserve(other_id) is None


async def test_cancel_before_start_prevents_window_and_frees_the_printer(test_engine, db_session):
    printer_id, archive_id, first_id, second_id = await _staged_jobs(db_session)
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    async with sessions() as first:
        claim = await reserve_attempt(first, queue_id=first_id, printer_id=printer_id, archive_id=archive_id)
        assert claim is not None
        assert await mark_upload_verified(first, claim.id)
    async with sessions() as second:
        assert await cancel_pending_raw_item(second, first_id)
        assert not await open_start_window(second, claim.id)
        assert not await active_for_printer(second, printer_id)
        await second.rollback()
        followup = await reserve_attempt(second, queue_id=second_id, printer_id=printer_id, archive_id=archive_id)
        assert followup is not None and followup.remote_path != claim.remote_path
        assert (await second.get(ProviderDispatchAttempt, claim.id)).phase == DispatchPhase.NOT_STARTED


async def _running_job_with_revoked_approval(session) -> tuple[dict, str, str]:
    """Stage a provider job that already prints while its approval was withdrawn."""
    printer = MoonrakerPrinter(**moonraker_identity_fields("Revoked approval"))
    operator = User(username="revoked-approval-operator", role="admin")
    session.add_all((printer, operator))
    await session.flush()
    profile = StoredRawGcodePrinterProfile(name="Sample", printer_model="Sample", nozzle_mm=0.4, binding_id=uuid4())
    archive = PrintArchive(
        printer_id=printer.id,
        filename="fixture.gcode",
        file_path="fixture.gcode",
        file_size=20,
        status="printing",
        content_hash="d" * 64,
        extra_data={"raw_gcode": {}},
        created_by_id=operator.id,
    )
    session.add(archive)
    await session.flush()
    item = PrintQueueItem(
        printer_id=printer.id,
        archive_id=archive.id,
        created_by_id=operator.id,
        manual_start=True,
        raw_gcode_binding={
            "printer_id": printer.id,
            "source_sha256": archive.content_hash,
            "profile_sha256": profile.sha256,
        },
    )
    session.add(item)
    await session.flush()
    attempt_id = uuid4().hex
    remote_path = f"printops-{attempt_id}.gcode"
    now = datetime.now(UTC).replace(tzinfo=None)
    session.add(
        ProviderDispatchAttempt(
            id=attempt_id,
            queue_id=item.id,
            printer_id=printer.id,
            archive_id=archive.id,
            owner_id=operator.id,
            provider="moonraker",
            profile_sha256=profile.sha256,
            source_sha256=archive.content_hash,
            remote_path=remote_path,
            phase=DispatchPhase.PRINTING,
            reserved_at=now,
            start_window_at=now,
            observed_started_at=now,
        )
    )
    session.add(
        PrinterPreview(
            printer_id=printer.id,
            name="Revoked approval",
            provider="moonraker",
            url="http://revoked-approval.lan:7125",
            address="192.168.100.45",
            raw_gcode_profile=profile.model_dump(mode="json"),
            approved_dispatch_profile_sha256=None,
        )
    )
    await session.commit()
    job = {"queue_id": item.id, "printer_id": printer.id, "operator_id": operator.id}
    return job, remote_path, attempt_id


def _job_control_transport(remote_path: str, state: str, commands: list[str]):
    async def simulate(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/printer/objects/query":
            return httpx.Response(
                200,
                json={
                    "result": {
                        "status": {
                            "webhooks": {"state": "ready"},
                            "virtual_sdcard": {"is_active": state == "printing"},
                            "print_stats": {"state": state, "filename": remote_path},
                        }
                    }
                },
            )
        commands.append(request.url.path)
        return httpx.Response(200, json={"result": "ok"})

    return httpx.MockTransport(simulate)


async def test_archive_deletion_guard_covers_a_dispatched_job_that_is_not_observed_yet(test_engine, db_session):
    """A job the dispatcher own must block its archive even while still ``pending``."""
    printer_id, archive_id, first_id, second_id = await _staged_jobs(db_session)
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    async with sessions() as db:
        claim = await reserve_attempt(db, queue_id=first_id, printer_id=printer_id, archive_id=archive_id)
        assert claim is not None
    async with sessions() as db:
        # The dispatch claim leaves the queue row ``pending`` until the first
        # live observation, so ``status`` alone would miss the running job.
        assert (await db.get(PrintQueueItem, first_id)).status == "pending"
        assert (await db.get(PrintQueueItem, second_id)).status == "pending"
        assert await lock_archive_queue_for_deletion(db, PrintArchive.id == archive_id) == 1
        assert await _count_related_queue_items(db, archive_id) == (2, 1)
    async with sessions() as db:
        assert await release_before_start(db, claim.id)
    async with sessions() as db:
        assert await lock_archive_queue_for_deletion(db, PrintArchive.id == archive_id) == 0
        assert await _count_related_queue_items(db, archive_id) == (2, 0)


async def test_archive_deletion_guard_still_follows_the_queue_status_for_bambu(db_session, printer_factory):
    """Bambu printers own no attempts, so only ``printing`` blocks their archives."""
    bambu = await printer_factory()
    archive = PrintArchive(
        printer_id=bambu.id,
        filename="bambu.gcode",
        file_path="bambu.gcode",
        file_size=20,
        status="printing",
        content_hash="e" * 64,
    )
    db_session.add(archive)
    await db_session.flush()
    item = PrintQueueItem(printer_id=bambu.id, archive_id=archive.id, status="pending")
    db_session.add(item)
    await db_session.commit()
    assert await lock_archive_queue_for_deletion(db_session, PrintArchive.id == archive.id) == 0
    assert await _count_related_queue_items(db_session, archive.id) == (1, 0)
    item.status = "printing"
    await db_session.commit()
    assert await lock_archive_queue_for_deletion(db_session, PrintArchive.id == archive.id) == 1
    assert await _count_related_queue_items(db_session, archive.id) == (1, 1)


async def test_revoked_profile_approval_still_cancels_the_running_job(test_engine, db_session):
    """Withdrawing the approval must never make a running print unabortable."""
    job, remote_path, attempt_id = await _running_job_with_revoked_approval(db_session)
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    commands: list[str] = []
    async with httpx.AsyncClient(
        transport=_job_control_transport(remote_path, "printing", commands), trust_env=False
    ) as client:
        assert await control_active_raw_job(sessions, client, action="cancel", **job) == attempt_id
    assert commands == ["/printer/print/cancel"]


async def test_revoked_profile_approval_blocks_resuming_the_running_job(test_engine, db_session):
    """Resume restarts motion, so it still requires the live approval match."""
    job, remote_path, attempt_id = await _running_job_with_revoked_approval(db_session)
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    commands: list[str] = []
    async with httpx.AsyncClient(
        transport=_job_control_transport(remote_path, "paused", commands), trust_env=False
    ) as client:
        with pytest.raises(ProviderError, match="different_device_job"):
            await control_active_raw_job(sessions, client, action="resume", **job)
    assert not commands


async def test_drifted_stored_profile_keeps_cancel_at_conflict(test_engine, db_session):
    """A profile written by an older schema must end as 409, not as a 500.

    ``PrinterPreview.raw_gcode_profile`` survives schema changes. Since the
    approval is no longer required for ``cancel``, the stored profile is parsed
    on every control command, so drift has to degrade to
    ``different_device_job`` (409) instead of raising pydantic.ValidationError.
    """
    job, remote_path, _ = await _running_job_with_revoked_approval(db_session)
    preview = await db_session.scalar(select(PrinterPreview).where(PrinterPreview.printer_id == job["printer_id"]))
    preview.raw_gcode_profile = {
        "name": "Legacy profile",
        "printer_model": "Sample",
        "nozzle_mm": "wide",
        "legacy_slot": True,
    }
    await db_session.commit()
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    commands: list[str] = []
    async with httpx.AsyncClient(
        transport=_job_control_transport(remote_path, "printing", commands), trust_env=False
    ) as client:
        with pytest.raises(ProviderError, match="different_device_job"):
            await control_active_raw_job(sessions, client, action="cancel", **job)
    assert not commands
