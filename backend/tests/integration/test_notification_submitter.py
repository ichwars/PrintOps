"""When configured in a template, print notifications can name their submitter."""

from unittest.mock import AsyncMock

import pytest

from backend.app.models.notification_template import NotificationTemplate
from backend.app.models.user import User
from backend.app.services.notification_service import NotificationService


@pytest.mark.parametrize(
    ("status", "event_type"),
    [(None, "print_start"), ("completed", "print_complete"), ("failed", "print_failed"), ("aborted", "print_stopped")],
)
async def test_template_uses_submitter_without_widening_structured_payload(
    db_session, notification_provider_factory, monkeypatch, status, event_type
):
    creator = User(username="synthetic-maker", email="private-fixture@example.test")
    db_session.add_all(
        [
            creator,
            NotificationTemplate(
                event_type=event_type,
                name="Fixture",
                title_template="Print by {submitted_by}",
                body_template="File: {filename}",
            ),
        ]
    )
    await db_session.commit()
    await notification_provider_factory(**{f"on_{event_type}": True})
    service = NotificationService()
    fanout = AsyncMock()
    monkeypatch.setattr(service, "_send_to_providers", fanout)
    archive_data = {"created_by_id": creator.id}
    if status is None:
        await service.on_print_start(1, "Fixture", {"filename": "test.3mf"}, db_session, archive_data=archive_data)
    else:
        await service.on_print_complete(
            1, "Fixture", status, {"filename": "test.3mf"}, db_session, archive_data=archive_data
        )

    assert fanout.await_args.args[1] == "Print by synthetic-maker"
    assert fanout.await_args.args[2] == "File: test"
    assert "submitted_by" not in fanout.await_args.kwargs["variables"]
    assert creator.email not in repr(fanout.await_args.kwargs["variables"])


@pytest.mark.parametrize("creator_state", ["missing", "inactive"])
async def test_template_leaves_unknown_or_inactive_submitter_empty(
    db_session, notification_provider_factory, monkeypatch, creator_state
):
    creator = User(username="no-longer-active", is_active=False)
    db_session.add_all(
        [
            creator,
            NotificationTemplate(
                event_type="print_start", name="Fixture", title_template="Title", body_template="By: {submitted_by}"
            ),
        ]
    )
    await db_session.commit()
    await notification_provider_factory(on_print_start=True)
    service = NotificationService()
    fanout = AsyncMock()
    monkeypatch.setattr(service, "_send_to_providers", fanout)
    archive_data = {} if creator_state == "missing" else {"created_by_id": creator.id}
    await service.on_print_start(1, "Fixture", {"filename": "test.3mf"}, db_session, archive_data=archive_data)

    assert fanout.await_args.args[2].strip() == "By:"
