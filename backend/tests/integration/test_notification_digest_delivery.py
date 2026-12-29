"""A daily digest retains failed deliveries and runs at its configured time."""

import logging
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.core import database
from backend.app.models.notification import NotificationDigestQueue, NotificationLog
from backend.app.services.notification_service import NotificationService
from backend.app.utils.local_time import utcnow_naive


async def test_digest_bypasses_quiet_hours_and_keeps_failed_events(
    db_session, test_engine, notification_provider_factory, monkeypatch
):
    provider = await notification_provider_factory(daily_digest_enabled=True, quiet_hours_enabled=True)
    service = NotificationService()
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    monkeypatch.setattr(database, "async_session", sessions)
    monkeypatch.setattr(service, "_is_in_quiet_hours", lambda _: True)
    send = AsyncMock(side_effect=[(False, "temporary failure"), (True, "sent")])
    monkeypatch.setattr(service, "_send_ntfy", send)
    now = utcnow_naive()
    db_session.add_all(
        NotificationDigestQueue(
            provider_id=provider.id,
            event_type="print_complete",
            title=title,
            message=title,
            created_at=now - timedelta(hours=age),
        )
        for age, title in ((49, "Expired"), (25, "Yesterday"), (0, "Today"))
    )
    await db_session.commit()

    await service.send_digest(provider.id)
    assert send.await_count == 1
    assert "Expired" not in send.await_args.args[2]
    assert "Yesterday" in send.await_args.args[2]
    assert "Today" in send.await_args.args[2]
    titles = select(NotificationDigestQueue.title).order_by(NotificationDigestQueue.created_at)
    async with sessions() as read:
        assert list(await read.scalars(titles)) == ["Yesterday", "Today"]

    await service.send_digest(provider.id)
    assert send.await_count == 2
    async with sessions() as read:
        assert list(await read.scalars(titles)) == []
        results = select(NotificationLog.success).order_by(NotificationLog.id)
        assert list(await read.scalars(results)) == [False, True]


async def test_digest_fires_for_stored_twelve_hour_time(
    db_session, test_engine, notification_provider_factory, monkeypatch
):
    from backend.app.services import notification_digests

    provider = await notification_provider_factory(daily_digest_enabled=True, daily_digest_time="8:00 PM")
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    monkeypatch.setattr(database, "async_session", sessions)
    service = NotificationService()
    send_digest = AsyncMock()
    monkeypatch.setattr(service, "send_digest", send_digest)

    class _DigestTime(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ARG003 - mirror the datetime API
            return cls(2026, 1, 1, 20, 0)

    monkeypatch.setattr(notification_digests, "datetime", _DigestTime)

    await service.check_and_send_digests()

    send_digest.assert_awaited_once_with(provider.id)


async def test_invalid_stored_digest_time_is_skipped_without_a_warning_per_pass(
    db_session, test_engine, notification_provider_factory, monkeypatch, caplog
):
    from backend.app.services import notification_digests

    await notification_provider_factory(daily_digest_enabled=True, daily_digest_time="garbage")
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    monkeypatch.setattr(database, "async_session", sessions)
    service = NotificationService()
    send_digest = AsyncMock()
    monkeypatch.setattr(service, "send_digest", send_digest)

    with caplog.at_level(logging.WARNING, logger="backend.app.services.notification_digests"):
        await service.check_and_send_digests()

    send_digest.assert_not_awaited()
    assert "Invalid daily digest time" not in caplog.text


async def test_a_stalled_digest_check_catches_up_its_minute(
    db_session, test_engine, notification_provider_factory, monkeypatch
):
    from backend.app.services import notification_digests as digest_module

    provider = await notification_provider_factory(daily_digest_enabled=True, daily_digest_time="08:01")
    service = NotificationService()
    monkeypatch.setattr(database, "async_session", async_sessionmaker(test_engine, expire_on_commit=False))
    clock = Mock()
    clock.now.return_value = datetime(2026, 12, 28, 8, 0, 50)
    monkeypatch.setattr(digest_module, "datetime", clock)
    send = AsyncMock()
    monkeypatch.setattr(service, "send_digest", send)

    await service.check_and_send_digests()
    assert send.await_count == 0

    # A slow delivery pushed the next check past the whole 08:01 minute.
    clock.now.return_value = datetime(2026, 12, 28, 8, 2, 20)
    await service.check_and_send_digests()

    assert [call.args[0] for call in send.await_args_list] == [provider.id]
    await service.check_and_send_digests()
    assert send.await_count == 1


async def test_the_first_digest_check_takes_only_its_own_minute(
    db_session, test_engine, notification_provider_factory, monkeypatch
):
    from backend.app.services import notification_digests as digest_module

    await notification_provider_factory(daily_digest_enabled=True, daily_digest_time="08:00")
    service = NotificationService()
    monkeypatch.setattr(database, "async_session", async_sessionmaker(test_engine, expire_on_commit=False))
    clock = Mock()
    clock.now.return_value = datetime(2026, 12, 28, 8, 30)
    monkeypatch.setattr(digest_module, "datetime", clock)
    send = AsyncMock()
    monkeypatch.setattr(service, "send_digest", send)

    await service.check_and_send_digests()

    assert send.await_count == 0


async def test_template_editor_lists_all_defaults_and_previews_quality(async_client):
    from backend.app.models.notification_template import DEFAULT_TEMPLATES

    response = await async_client.get("/api/v1/notification-templates/variables")
    assert response.status_code == 200, response.text
    names = {row["event_type"]: row["event_name"] for row in response.json()}
    assert names == {row["event_type"]: row["name"] for row in DEFAULT_TEMPLATES}
    preview = await async_client.post(
        "/api/v1/notification-templates/preview",
        json={
            "event_type": "print_confirm_request",
            "title_template": "{printer}",
            "body_template": "{filename} {run_id} {confirm_url}",
        },
    )
    assert preview.status_code == 200, preview.text
    assert "Mounting bracket 19 https://printops.example/archives?confirm=42&run=19" in preview.json().values()


async def test_queue_notifications_respect_printer_scope_and_fleet_events(
    db_session, printer_factory, notification_provider_factory, monkeypatch
):
    first, second = await printer_factory(), await printer_factory()
    fleet = await notification_provider_factory(
        name="Fleet", on_queue_job_added=True, on_queue_job_waiting=True, on_queue_completed=True
    )
    scoped = await notification_provider_factory(
        name="First",
        printer_id=first.id,
        on_queue_job_added=True,
        on_queue_job_waiting=True,
        on_queue_completed=True,
    )
    service = NotificationService()
    send = AsyncMock()
    monkeypatch.setattr(service, "_send_to_providers", send)

    await service.on_queue_job_added("Bracket", "Any X1C", db_session)
    assert [row.id for row in send.await_args.args[0]] == [fleet.id]

    await service.on_queue_job_waiting("Bracket", "X1C", "needs PLA", db_session, printer_id=first.id)
    assert {row.id for row in send.await_args.args[0]} == {fleet.id, scoped.id}
    assert send.await_args.kwargs["printer_id"] == first.id

    await service.on_queue_job_waiting("Bracket", "X1C", "needs PLA", db_session, printer_id=second.id)
    assert [row.id for row in send.await_args.args[0]] == [fleet.id]

    await service.on_queue_completed(1, db_session)
    assert {row.id for row in send.await_args.args[0]} == {fleet.id, scoped.id}


async def test_queue_wait_uses_detail_for_message_and_keeps_code_in_webhook(
    db_session, printer_factory, notification_provider_factory, monkeypatch
):
    printer = await printer_factory()
    await notification_provider_factory(
        printer_id=printer.id,
        provider_type="webhook",
        config={"webhook_url": "https://webhook.example.test/notify"},
        on_queue_job_waiting=True,
    )
    service = NotificationService()
    post = AsyncMock(return_value=SimpleNamespace(status_code=200, text=""))
    monkeypatch.setattr(service, "_get_client", AsyncMock(return_value=SimpleNamespace(post=post)))
    monkeypatch.setattr("backend.app.services.notification_service._assert_safe_provider_url", lambda *a, **kw: None)

    detail = "Not enough filament on Workshop X1C: PLA in A2 (12 g left, needs 40 g)"
    await service.on_queue_job_waiting("Bracket", "X1C", "filament_short", db_session, printer.id, reason_detail=detail)

    post.assert_awaited_once()
    payload = post.await_args.kwargs["json"]
    assert payload["message"] == f"Bracket waiting for X1C\n{detail}"
    assert payload["event"] == "queue_job_waiting"
    assert payload["waiting_reason"] == "filament_short"
    assert payload["waiting_detail"] == detail
    assert payload["app_name"] == "PrintOps"
