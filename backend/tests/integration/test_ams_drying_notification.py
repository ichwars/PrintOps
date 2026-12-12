"""Notify only for observed AMS completion through an opted-in provider."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import text

from backend.app import main
from backend.app.core.database import run_migrations
from backend.app.services.bambu_mqtt import BambuMQTTClient
from backend.app.services.notification_service import NotificationService

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("reports", "interruption", "enabled", "expected"),
    [
        ([0, 60, 2, 0, 0], None, True, 1),
        ([0, 0], None, True, 0),
        ([0, 60, 60], None, True, 0),
        ([0, 480, 60, 0], None, True, 0),  # Substantial drying for spools, but no completion.
        ([0, 60, 2, 0], "stop", True, 0),
        ([0, 60, 2, 0], "power", True, 0),
        ([0, 60, 2, 0], "disconnect", True, 0),
        ([0, 60, 2, 0], None, False, 0),
    ],
)
async def test_mqtt_drying_completion_delivery(
    reports, interruption, enabled, expected, db_session, notification_provider_factory, printer_factory, monkeypatch
):
    printer = await printer_factory(name="Workshop")
    other = await printer_factory()
    await notification_provider_factory(on_ams_drying_complete=enabled, printer_id=printer.id)
    await notification_provider_factory(on_ams_drying_complete=True, printer_id=other.id)
    await notification_provider_factory(on_ams_drying_complete=True, enabled=False)
    records = []
    client = BambuMQTTClient("192.0.2.1", "TEST-DRY", "fixture", on_drying_cycle_end=records.append)
    client.state.connected = True
    client._client = Mock()
    client._client.publish.return_value.rc = 0

    def report(minutes):
        client._handle_ams_data({"ams": [{"id": "128", "dry_time": minutes, "tray": []}]})

    for minutes in reports[:-1]:
        report(minutes)
    if interruption == "stop":
        assert client.send_drying_command(128, 0, 0, mode=0)
    elif interruption == "power":
        assert client.mark_power_off()
    elif interruption == "disconnect":
        client._on_disconnect(None, None, rc=SimpleNamespace(is_failure=True))
    report(reports[-1])

    @asynccontextmanager
    async def session():
        yield db_session

    service = NotificationService()
    transport = AsyncMock(return_value=(True, None))
    monkeypatch.setattr(service, "_send_ntfy", transport)
    monkeypatch.setattr(main, "async_session", session)
    monkeypatch.setattr(main, "notification_service", service)
    monkeypatch.setattr(main.printer_manager, "get_printer", lambda _: printer)
    for record in records:
        await main.on_drying_cycle_end(printer.id, record)

    assert transport.await_count == expected
    if expected:
        (_, title, body), kwargs = transport.await_args
        assert title == "AMS Drying Complete"
        assert "Workshop HT-A" in body
        assert kwargs["event_type"] == "ams_drying_complete"


async def test_completion_provider_option_round_trips(async_client):
    data = {"name": "Workshop", "provider_type": "ntfy", "config": {"server": "https://ntfy.sh", "topic": "fixture"}}
    created = await async_client.post("/api/v1/notifications/", json=data)
    assert created.status_code == 200
    assert created.json()["on_ams_drying_complete"] is False
    url = f"/api/v1/notifications/{created.json()['id']}"

    for enabled in (True, False):
        updated = await async_client.patch(url, json={"on_ams_drying_complete": enabled})
        assert updated.status_code == 200
        assert updated.json()["on_ams_drying_complete"] is enabled
        saved = await async_client.get(url)
        assert saved.json()["on_ams_drying_complete"] is enabled

    explicit = await async_client.post("/api/v1/notifications/", json={**data, "on_ams_drying_complete": True})
    assert explicit.status_code == 200
    assert explicit.json()["on_ams_drying_complete"] is True


async def test_existing_provider_defaults_off_after_repeated_migration(
    db_session, notification_provider_factory, test_engine
):
    provider = await notification_provider_factory()
    provider_id = provider.id
    await db_session.commit()
    async with test_engine.begin() as conn:
        await conn.exec_driver_sql("ALTER TABLE notification_providers DROP COLUMN on_ams_drying_complete")
        await run_migrations(conn)
        migrated_value = await conn.scalar(
            text("SELECT on_ams_drying_complete FROM notification_providers WHERE id = :id"), {"id": provider_id}
        )
        assert migrated_value in (False, 0)
        await conn.execute(
            text("UPDATE notification_providers SET on_ams_drying_complete = TRUE WHERE id = :id"), {"id": provider_id}
        )

    async with test_engine.begin() as conn:
        await run_migrations(conn)
        retained_value = await conn.scalar(
            text("SELECT on_ams_drying_complete FROM notification_providers WHERE id = :id"), {"id": provider_id}
        )
        assert retained_value in (True, 1)
