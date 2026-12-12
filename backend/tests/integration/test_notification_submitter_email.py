"""Submitter email requires a consenting administrator and stays in the approved delivery."""

import json
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select

from backend.app.core.auth import create_access_token
from backend.app.models.group import Group
from backend.app.models.notification import NotificationDigestQueue, NotificationLog
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.services.notification_service import NotificationService
from backend.tests.integration.test_long_lived_tokens_api import _setup_admin

PROVIDERS = "/api/v1/notifications/"
OPT_IN = "webhook_include_submitter_email"
WEBHOOK = {
    "name": "Synthetic webhook",
    "provider_type": "webhook",
    "config": {"webhook_url": "https://example.test/approved"},
}


async def test_only_admin_can_enable_email_and_edit_approved_webhook(async_client, db_session, printer_factory):
    no_auth = await async_client.post(PROVIDERS, json={**WEBHOOK, OPT_IN: True})
    assert no_auth.status_code == 403

    token = await _setup_admin(async_client)
    admin = {"Authorization": f"Bearer {token}"}
    editor = User(
        username="notification-editor",
        groups=[Group(name="Notification editors", permissions=["notifications:create", "notifications:update"])],
    )
    db_session.add(editor)
    await db_session.commit()
    editor_token = create_access_token({"sub": editor.username})
    headers = {"Authorization": f"Bearer {editor_token}"}

    ordinary = await async_client.post(PROVIDERS, headers=headers, json=WEBHOOK)
    assert ordinary.status_code == 200 and ordinary.json()[OPT_IN] is False
    ordinary_url = PROVIDERS + str(ordinary.json()["id"])
    assert (await async_client.patch(ordinary_url, headers=headers, json={OPT_IN: True})).status_code == 403
    assert (await async_client.post(PROVIDERS, headers=headers, json={**WEBHOOK, OPT_IN: True})).status_code == 403

    approved = await async_client.patch(ordinary_url, headers=admin, json={OPT_IN: True})
    assert approved.status_code == 200 and approved.json()[OPT_IN] is True
    destination = {"webhook_url": "https://example.test/other"}
    assert (await async_client.patch(ordinary_url, headers=headers, json={"config": destination})).status_code == 403
    printer = await printer_factory()
    assert (await async_client.patch(ordinary_url, headers=headers, json={"printer_id": printer.id})).status_code == 403
    assert (await async_client.patch(ordinary_url, headers=headers, json={"name": "New name"})).status_code == 200
    assert (await async_client.patch(ordinary_url, headers=admin, json={OPT_IN: False})).status_code == 200
    assert (await async_client.patch(ordinary_url, headers=headers, json={"config": destination})).status_code == 200


async def test_slack_webhook_cannot_opt_in(async_client):
    admin = {"Authorization": f"Bearer {await _setup_admin(async_client)}"}
    config = {**WEBHOOK["config"], "payload_format": "slack"}
    response = await async_client.post(PROVIDERS, headers=admin, json={**WEBHOOK, "config": config, OPT_IN: True})
    assert response.status_code == 400


@pytest.mark.parametrize(("auth_enabled", "user_active"), [(True, True), (False, True), (True, False)])
async def test_email_payload_is_limited_to_approved_webhook_and_never_used_for_history(
    db_session, notification_provider_factory, printer_factory, monkeypatch, caplog, auth_enabled, user_active
):
    db_session.add(Settings(key="auth_enabled", value=str(auth_enabled).lower()))
    sender = User(username="synthetic-sender", email="sender@example.test", is_active=user_active)
    db_session.add(sender)
    await db_session.commit()
    for path, opted_in in (("approved", True), ("other", False)):
        await notification_provider_factory(
            name=path,
            provider_type="webhook",
            config=json.dumps({"webhook_url": f"https://example.test/{path}"}),
            webhook_include_submitter_email=opted_in,
            on_print_start=True,
            daily_digest_enabled=True,
            daily_digest_time="12:00",
        )

    printer = await printer_factory()
    payloads = {}

    def transport(request):
        payloads[request.url.path] = json.loads(request.content)
        return httpx.Response(400, text=sender.email) if request.url.path == "/approved" else httpx.Response(204)

    service = NotificationService()
    with caplog.at_level("DEBUG", logger="backend.app.services.notification_service"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
            monkeypatch.setattr(service, "_get_client", AsyncMock(return_value=client))
            await service.on_print_start(
                printer.id, "Synthetic printer", {"filename": "case.3mf"}, db_session, {"created_by_id": sender.id}
            )

    assert set(payloads) == {"/approved", "/other"}
    expected = sender.email if auth_enabled and user_active else None
    assert payloads["/approved"].get("submitted_by_email") == expected
    assert "submitted_by_email" not in payloads["/other"]
    if expected:
        assert expected not in caplog.text
    for records in (
        (await db_session.scalars(select(NotificationLog))).all(),
        (await db_session.scalars(select(NotificationDigestQueue))).all(),
    ):
        assert records
        assert all(sender.email not in f"{item.title} {item.message}" for item in records)
