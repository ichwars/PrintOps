"""Physical printer permissions use real HTTP authentication and inert devices."""

from datetime import timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import select

from backend.app.api.routes import printers, printers_status
from backend.app.core.auth import create_access_token, generate_api_key
from backend.app.models.api_key import APIKey
from backend.app.models.group import Group
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.schemas.printer import PrinterDiagnosticResult
from backend.app.services.bambu_state import PrinterState

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.fixture
async def printer_access(db_session, printer_factory):
    assigned = await printer_factory()
    other = await printer_factory()
    viewer_group = await db_session.scalar(select(Group).where(Group.name == "Viewers"))
    operator_group = await db_session.scalar(select(Group).where(Group.name == "Operators"))
    viewer = User(username="device-viewer", groups=[viewer_group], allowed_printer_ids=[assigned.id])
    operator = User(username="device-operator", groups=[operator_group], allowed_printer_ids=[assigned.id])
    admin = User(username="device-admin", role="admin")
    credentials = {}
    for name, reads, controls, enabled in (
        ("status", True, False, True),
        ("control", False, True, True),
        ("revoked", True, True, False),
    ):
        token, key_hash, prefix = generate_api_key()
        db_session.add(
            APIKey(
                name=name,
                key_hash=key_hash,
                key_prefix=prefix,
                can_read_status=reads,
                can_control_printer=controls,
                printer_ids=[assigned.id],
                enabled=enabled,
            )
        )
        credentials[name] = {"X-API-Key": token}
        credentials[f"{name}-bearer"] = {"Authorization": f"Bearer {token}"}
    db_session.add_all([viewer, operator, admin, Settings(key="auth_enabled", value="true")])
    await db_session.commit()
    credentials.update(
        {
            role: {"Authorization": f"Bearer {create_access_token({'sub': user.username})}"}
            for role, user in (("viewer", viewer), ("operator", operator), ("admin", admin))
        }
    )
    expired = create_access_token({"sub": operator.username}, expires_delta=timedelta(seconds=-30))
    credentials["expired"] = {"Authorization": f"Bearer {expired}"}
    return assigned, other, credentials


@pytest.mark.parametrize(
    "method,suffix,permitted,wrong_scope",
    [
        ("POST", "print/pause", ("operator", "control", "control-bearer"), ("viewer", "status", "status-bearer")),
        ("GET", "diagnostic", ("viewer", "status", "status-bearer"), ("control", "control-bearer")),
    ],
)
async def test_printer_action_requires_permission_and_assigned_device(
    async_client, printer_access, monkeypatch, method, suffix, permitted, wrong_scope
):
    assigned, other, credentials = printer_access
    client = Mock()
    client.pause_print.return_value = True
    get_client = Mock(return_value=client)
    monkeypatch.setattr(printers.printer_manager, "get_client", get_client)
    state = PrinterState(connected=True, developer_mode=True)
    monkeypatch.setattr(printers.printer_manager, "get_status", lambda _id: state)

    async def diagnose(ip_address, *, printer, wait_for_publish_seconds):
        return PrinterDiagnosticResult(printer_id=printer.id, ip_address=ip_address, overall="ok", checks=[])

    probe = AsyncMock(side_effect=diagnose)
    monkeypatch.setattr(printers_status, "run_connection_diagnostic", probe)

    def path(printer):
        return f"/api/v1/printers/{printer.id}/{suffix}"

    for headers in ({}, {"X-API-Key": "invalid"}, credentials["expired"], credentials["revoked"]):
        assert (await async_client.request(method, path(assigned), headers=headers)).status_code == 401
    for role in wrong_scope:
        assert (await async_client.request(method, path(assigned), headers=credentials[role])).status_code == 403
    for role in permitted:
        assert (await async_client.request(method, path(other), headers=credentials[role])).status_code == 404
    get_client.assert_not_called()
    probe.assert_not_awaited()

    for printer, role in [(assigned, role) for role in permitted] + [(other, "admin")]:
        response = await async_client.request(method, path(printer), headers=credentials[role])
        assert response.status_code == 200, response.text
    assert (client.pause_print.call_count, probe.await_count) == (
        (len(permitted) + 1, 0) if method == "POST" else (0, len(permitted) + 1)
    )


async def test_bulk_unload_requires_control_and_an_assigned_printer(async_client, printer_access, monkeypatch):
    assigned, other, credentials = printer_access
    get_client = Mock()
    monkeypatch.setattr(printers.printer_manager, "get_client", get_client)
    suffix = "ams/unload-all?ams_id=32"

    assert (await async_client.post(f"/api/v1/printers/{assigned.id}/{suffix}")).status_code == 401
    assert (
        await async_client.post(f"/api/v1/printers/{assigned.id}/{suffix}", headers=credentials["viewer"])
    ).status_code == 403
    assert (
        await async_client.post(f"/api/v1/printers/{other.id}/{suffix}", headers=credentials["operator"])
    ).status_code == 404
    get_client.assert_not_called()


async def test_pre_save_diagnostics_keep_the_printer_creation_permission(async_client, printer_access, monkeypatch):
    assigned, _, credentials = printer_access
    probe = AsyncMock(return_value=PrinterDiagnosticResult(ip_address=assigned.ip_address, overall="ok", checks=[]))
    monkeypatch.setattr(printers_status, "run_connection_diagnostic", probe)
    path = "/api/v1/printers/diagnostic"
    payload = {"ip_address": assigned.ip_address}

    for role in ("viewer", "control", "status-bearer"):
        assert (await async_client.post(path, json=payload, headers=credentials[role])).status_code == 403
    probe.assert_not_awaited()
    assert (await async_client.post(path, json=payload, headers=credentials["operator"])).status_code == 200
    probe.assert_awaited_once()


async def test_printer_delete_with_archives_requires_archive_delete_all(
    async_client, printer_access, archive_factory, db_session
):
    """The default delete removes every archive of the printer, so it needs
    ``archives:delete_all`` on top of ``printers:delete``."""
    from backend.app.models.archive import PrintArchive

    assigned, _, credentials = printer_access
    archive = await archive_factory(assigned.id)

    denied = await async_client.delete(f"/api/v1/printers/{assigned.id}", headers=credentials["operator"])
    assert denied.status_code == 403
    assert "archives:delete_all" in denied.json()["detail"]
    await db_session.refresh(archive)
    assert await db_session.get(PrintArchive, archive.id) is not None

    kept = await async_client.delete(
        f"/api/v1/printers/{assigned.id}", params={"delete_archives": "false"}, headers=credentials["operator"]
    )
    assert kept.status_code == 200
    assert kept.json()["archives_deleted"] is False
    await db_session.refresh(archive)
    assert archive.printer_id is None


async def test_admin_can_delete_printer_with_archives(async_client, printer_access, archive_factory, db_session):
    from backend.app.models.archive import PrintArchive

    assigned, _, credentials = printer_access
    archive_id = (await archive_factory(assigned.id)).id

    response = await async_client.delete(f"/api/v1/printers/{assigned.id}", headers=credentials["admin"])
    assert response.status_code == 200
    assert response.json()["archives_deleted"] is True
    db_session.expire_all()
    assert await db_session.get(PrintArchive, archive_id) is None


async def test_api_key_cannot_delete_printer_with_archives(async_client, printer_access, archive_factory):
    """API keys never hold ``printers:delete``, so they stay locked out."""
    assigned, _, credentials = printer_access
    await archive_factory(assigned.id)

    response = await async_client.delete(
        f"/api/v1/printers/{assigned.id}", params={"delete_archives": "false"}, headers=credentials["status"]
    )
    assert response.status_code == 403
