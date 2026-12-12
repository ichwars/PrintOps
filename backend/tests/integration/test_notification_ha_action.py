"""Home Assistant actions require explicit approval and only reach a simulated HA service."""

import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select

from backend.app.core.auth import create_access_token, generate_api_key
from backend.app.models.api_key import APIKey
from backend.app.models.group import Group
from backend.app.models.notification import NotificationDigestQueue, NotificationLog, NotificationProvider
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.services.notification_service import notification_service
from backend.app.utils.local_time import utcnow_naive
from backend.tests.integration.test_long_lived_tokens_api import _setup_admin

PROVIDERS = "/api/v1/notifications/"
OPT_IN = "homeassistant_action_enabled"
CONFIG = {"action_entity": "script.synthetic_print_signal", "service": "notify.synthetic_device"}
PROVIDER = {"name": "Synthetic Home Assistant script", "provider_type": "homeassistant", "config": CONFIG}


@pytest.fixture
async def homeassistant(db_session, monkeypatch):
    monkeypatch.delenv("HA_URL", raising=False)
    monkeypatch.delenv("HA_TOKEN", raising=False)
    settings = {
        key: Settings(key=key, value=value)
        for key, value in {
            "ha_enabled": "true",
            "ha_url": "https://homeassistant.example.test:8123",
            "ha_token": "fixture-ha-token",
        }.items()
    }
    db_session.add_all(settings.values())
    await db_session.commit()
    calls = []
    status = {"code": 200}

    def transport(request):
        calls.append(request)
        return httpx.Response(
            status["code"],
            headers={"Location": "https://different.example.test/other"} if status["code"] == 302 else {},
            text="fixture-ha-secret in an upstream body",
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport), follow_redirects=True) as client:
        monkeypatch.setattr(notification_service, "_get_client", AsyncMock(return_value=client))
        yield settings, calls, status


async def test_requires_an_authenticated_admin_and_strict_opt_in(async_client, db_session, homeassistant):
    assert (await async_client.post(PROVIDERS, json={**PROVIDER, OPT_IN: True})).status_code == 403
    admin_token = await _setup_admin(async_client)
    admin = {"Authorization": f"Bearer {admin_token}"}
    editor = User(
        username="ha-notification-editor",
        groups=[Group(name="HA notification editors", permissions=["notifications:create", "notifications:update"])],
    )
    key, key_hash, prefix = generate_api_key()
    db_session.add_all([editor, APIKey(name="Fixture key", key_hash=key_hash, key_prefix=prefix)])
    await db_session.commit()
    for credential, expected in (
        ({}, 401),
        ({"Authorization": "Bearer invalid"}, 401),
        (
            {
                "Authorization": f"Bearer {create_access_token({'sub': 'admin', 'type': 'access'}, expires_delta=timedelta(seconds=-5))}"
            },
            401,
        ),
        ({"Authorization": f"Bearer {create_access_token({'sub': editor.username})}"}, 403),
        ({"X-API-Key": key}, 403),
    ):
        response = await async_client.post(PROVIDERS, headers=credential, json={**PROVIDER, OPT_IN: True})
        assert response.status_code == expected

    for invalid_flag in ("true", 1, None):
        assert (
            await async_client.post(PROVIDERS, headers=admin, json={**PROVIDER, OPT_IN: invalid_flag})
        ).status_code == 422
    for invalid_config in ({}, {"action_entity": "switch.fixture"}, {"action_entity": ["script.fixture"]}):
        assert (
            await async_client.post(PROVIDERS, headers=admin, json={**PROVIDER, OPT_IN: True, "config": invalid_config})
        ).status_code == 400

    legacy = {**PROVIDER, "config": {**CONFIG, "mode": "action", OPT_IN: True}}
    response = await async_client.post(PROVIDERS, headers=admin, json=legacy)
    assert response.status_code == 200 and response.json()[OPT_IN] is False
    provider_url = PROVIDERS + str(response.json()["id"])
    approved = await async_client.patch(provider_url, headers=admin, json={OPT_IN: True})
    assert approved.status_code == 200 and approved.json()[OPT_IN] is True
    assert "homeassistant_action_approval" not in approved.json()
    new_script = {**CONFIG, "action_entity": "script.other_fixture"}
    assert (await async_client.patch(provider_url, headers=admin, json={"config": new_script})).status_code == 400

    editor_headers = {"Authorization": f"Bearer {create_access_token({'sub': editor.username})}"}
    for update in ({"enabled": False}, {"printer_id": None}, {"config": CONFIG}, {OPT_IN: False}):
        assert (await async_client.patch(provider_url, headers=editor_headers, json=update)).status_code == 403
    assert (await async_client.patch(provider_url, headers=admin, json={OPT_IN: False})).status_code == 200
    assert homeassistant[1] == []


async def test_script_only_receives_authorized_lifecycle_events(
    async_client, db_session, printer_factory, homeassistant
):
    _, calls, status = homeassistant
    admin = {"Authorization": f"Bearer {await _setup_admin(async_client)}"}
    printer, other = await printer_factory(), await printer_factory()
    result = await async_client.post(
        PROVIDERS,
        headers=admin,
        json={**PROVIDER, OPT_IN: True, "printer_id": printer.id, "on_print_start": True},
    )
    assert result.status_code == 200 and result.json()[OPT_IN] is True
    provider_id = result.json()["id"]
    fixture = {"filename": "{dummy} print.3mf"}

    await notification_service.on_print_start(other.id, other.name, fixture, db_session)
    await notification_service.on_print_complete(printer.id, printer.name, "unknown", fixture, db_session)
    assert calls == []
    await notification_service.on_print_start(printer.id, printer.name, fixture, db_session)
    for phase in ("completed", "failed", "stopped"):
        await notification_service.on_print_complete(printer.id, printer.name, phase, fixture, db_session)

    assert len(calls) == 4
    for request in calls:
        assert str(request.url) == "https://homeassistant.example.test:8123/api/services/script/turn_on"
        assert request.headers["Authorization"] == "Bearer fixture-ha-token"
        assert json.loads(request.content) == {"entity_id": CONFIG["action_entity"]}

    action = await db_session.get(NotificationProvider, provider_id)
    assert action is not None
    action.quiet_hours_enabled = True
    now = datetime.now()
    action.quiet_hours_start = (now - timedelta(minutes=2)).strftime("%H:%M")
    action.quiet_hours_end = (now + timedelta(minutes=2)).strftime("%H:%M")
    await db_session.commit()
    await notification_service.on_print_start(printer.id, printer.name, fixture, db_session)
    assert len(calls) == 4

    status["code"] = 503
    action.quiet_hours_enabled = False
    await db_session.commit()
    await notification_service.on_print_start(printer.id, printer.name, fixture, db_session)
    failure = await db_session.scalar(select(NotificationLog).where(NotificationLog.success.is_(False)))
    assert failure is not None and "503" in (failure.error_message or "")
    assert "fixture-ha-secret" not in (failure.error_message or "")

    status["code"] = 302
    await notification_service.on_print_start(printer.id, printer.name, fixture, db_session)
    assert len(calls) == 6
    assert all(call.url.host == "homeassistant.example.test" for call in calls)


async def test_action_is_not_run_by_tests_digests_or_changed_connection(
    async_client, db_session, printer_factory, homeassistant
):
    settings, calls, _ = homeassistant
    admin = {"Authorization": f"Bearer {await _setup_admin(async_client)}"}
    printer = await printer_factory()
    result = await async_client.post(
        PROVIDERS,
        headers=admin,
        json={**PROVIDER, OPT_IN: True, "daily_digest_enabled": True, "daily_digest_time": "07:00"},
    )
    assert result.status_code == 200 and result.json()[OPT_IN] is True
    provider_id = result.json()["id"]
    provider_url = PROVIDERS + str(provider_id)

    for path, data in (
        (PROVIDERS + "test-config", {"provider_type": "homeassistant", "config": CONFIG, OPT_IN: True}),
        (PROVIDERS + "test-config", {"provider_type": "homeassistant", "config": CONFIG, "provider_id": provider_id}),
        (provider_url + "/test", {}),
    ):
        response = await async_client.post(path, headers=admin, json=data)
        assert response.status_code == 200 and response.json()["success"] is False
    assert (await async_client.post(PROVIDERS + "test-all", headers=admin)).json()["tested"] == 0

    db_session.add(
        NotificationDigestQueue(
            provider_id=provider_id, event_type="print_complete", title="Old", message="Old", created_at=utcnow_naive()
        )
    )
    await db_session.commit()
    await notification_service.send_digest(provider_id)
    assert calls == []

    auth_mode = await db_session.scalar(select(Settings).where(Settings.key == "auth_enabled"))
    assert auth_mode is not None
    auth_mode.value = "false"
    await db_session.commit()
    fixture = {"filename": "part.3mf"}
    await notification_service.on_print_complete(printer.id, printer.name, "completed", fixture, db_session)
    assert calls == []
    auth_mode.value = "true"
    settings["ha_token"].value = "fixture-rotated-token"
    await db_session.commit()
    await notification_service.on_print_complete(printer.id, printer.name, "completed", fixture, db_session)
    assert calls == []

    approved = await async_client.patch(provider_url, headers=admin, json={OPT_IN: True})
    assert approved.status_code == 200 and approved.json()[OPT_IN] is True
    await notification_service.on_print_complete(printer.id, printer.name, "completed", fixture, db_session)
    assert len(calls) == 1 and calls[0].headers["Authorization"] == "Bearer fixture-rotated-token"
    assert len((await db_session.scalars(select(NotificationDigestQueue))).all()) == 1

    settings["ha_url"].value = "https://other.example.test:8123"
    await db_session.commit()
    await notification_service.on_print_complete(printer.id, printer.name, "completed", fixture, db_session)
    assert len(calls) == 1


@pytest.mark.parametrize(
    "url",
    (
        "https://account:fixture@homeassistant.example.test",
        "https://homeassistant.example.test/internal/path",
        "https://homeassistant.example.test?fixture=1",
        "https://homeassistant.example.test:70000",
        "file:///fixture",
    ),
)
async def test_script_approval_rejects_non_origin_addresses(async_client, db_session, homeassistant, url):
    settings, calls, _ = homeassistant
    admin = {"Authorization": f"Bearer {await _setup_admin(async_client)}"}
    settings["ha_url"].value = url
    await db_session.commit()
    response = await async_client.post(PROVIDERS, headers=admin, json={**PROVIDER, OPT_IN: True})
    assert response.status_code == 400
    assert calls == []


async def test_old_ha_configuration_keeps_text_delivery(async_client, db_session, printer_factory, homeassistant):
    _, calls, _ = homeassistant
    printer = await printer_factory()
    result = await async_client.post(
        PROVIDERS,
        json={**PROVIDER, "config": {**CONFIG, "mode": "action", OPT_IN: True}},
    )
    assert result.status_code == 200 and result.json()[OPT_IN] is False
    await notification_service.on_print_complete(
        printer.id, printer.name, "completed", {"filename": "part.3mf"}, db_session
    )
    assert len(calls) == 1
    assert calls[0].url.path == "/api/services/notify/synthetic_device"
    assert set(json.loads(calls[0].content)) == {"title", "message"}
