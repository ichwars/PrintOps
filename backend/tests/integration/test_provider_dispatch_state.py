"""Provider attempt locks survive process and database session boundaries."""

import asyncio

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.core.printer_provider_migration import moonraker_identity_fields
from backend.app.models.archive import PrintArchive
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import MoonrakerPrinter
from backend.app.models.provider_dispatch import DispatchPhase, ProviderDispatchAttempt
from backend.app.models.user import User
from backend.app.services.provider_dispatch_state import (
    active_for_printer,
    cancel_pending_raw_item,
    mark_upload_verified,
    open_start_window,
    record_start_response,
    release_before_start,
    reserve_attempt,
)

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
