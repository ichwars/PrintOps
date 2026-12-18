"""Direct label printing routes with a simulated Brother QL sink."""

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from backend.app.core.auth import create_access_token, generate_api_key
from backend.app.core.permissions import Permission
from backend.app.models.api_key import APIKey
from backend.app.models.group import Group
from backend.app.models.project import Project
from backend.app.models.spool import Spool
from backend.app.models.user import User
from backend.app.services import brother_ql
from backend.tests.integration.test_media_tokens import _admin_token

pytestmark = pytest.mark.integration
SPOOL_ROUTE = "/api/v1/inventory/labels/brother-ql"


@pytest.fixture
def printer(monkeypatch):
    monkeypatch.setattr(brother_ql.settings, "printops_brother_ql_address", "192.168.35.19")
    monkeypatch.setattr(brother_ql.settings, "printops_brother_ql_media", "DK-11209")
    transport = AsyncMock(side_effect=lambda printer, job, count, length_mm: count)
    monkeypatch.setattr(brother_ql, "_send", transport)
    return transport


async def test_authorization_and_unknown_targets_rejected_before_transport(async_client, db_session, printer):
    headers = {"Authorization": f"Bearer {await _admin_token(async_client, 'brother_security')}"}
    reader = User(
        username="brother_inventory_reader",
        groups=[Group(name="Brother inventory reader", permissions=[Permission.INVENTORY_READ.value])],
    )
    db_session.add(reader)
    await db_session.commit()
    body = {"spool_ids": [1]}
    assert (await async_client.post(SPOOL_ROUTE, json=body)).status_code == 401
    assert (
        await async_client.post(SPOOL_ROUTE, json=body, headers={"Authorization": "Bearer invalid"})
    ).status_code == 401
    expired = create_access_token({"sub": reader.username}, expires_delta=timedelta(seconds=-5))
    assert (
        await async_client.post(SPOOL_ROUTE, json=body, headers={"Authorization": f"Bearer {expired}"})
    ).status_code == 401
    token = create_access_token({"sub": reader.username})
    assert (
        await async_client.post(SPOOL_ROUTE, json=body, headers={"Authorization": f"Bearer {token}"})
    ).status_code == 403
    response = await async_client.post(SPOOL_ROUTE, json={**body, "address": "127.0.0.1"}, headers=headers)
    assert response.status_code == 422
    assert (await async_client.post(SPOOL_ROUTE, json=body, headers=headers)).status_code == 404
    assert (
        await async_client.post(SPOOL_ROUTE, json={"spool_ids": list(range(1, 12))}, headers=headers)
    ).status_code == 422
    printer.assert_not_awaited()


async def test_global_label_printer_rejects_scoped_users_and_api_keys(async_client, db_session, printer):
    await _admin_token(async_client, "brother_global_scope")
    scoped_user = User(
        username="brother_scope",
        allowed_printer_ids=[1],
        groups=[
            Group(
                name="Brother label config and print",
                permissions=[
                    Permission.INVENTORY_READ.value,
                    Permission.INVENTORY_UPDATE.value,
                    Permission.PROJECTS_READ.value,
                    Permission.PROJECTS_UPDATE.value,
                    Permission.SETTINGS_UPDATE.value,
                ],
            )
        ],
    )
    api_key, digest, prefix = generate_api_key()
    db_session.add_all(
        [
            scoped_user,
            APIKey(
                name="Brother scoped inventory and project key",
                key_hash=digest,
                key_prefix=prefix,
                can_read_status=True,
                can_manage_inventory=True,
                can_manage_projects=True,
                printer_ids=[1],
                enabled=True,
            ),
        ]
    )
    await db_session.commit()
    scoped_headers = {"Authorization": f"Bearer {create_access_token({'sub': scoped_user.username})}"}
    for headers in (scoped_headers, {"X-API-Key": api_key}, {"Authorization": f"Bearer {api_key}"}):
        for route, body in (
            (SPOOL_ROUTE, {"spool_ids": [1]}),
            ("/api/v1/spoolman/labels/brother-ql", {"spool_ids": [1]}),
            ("/api/v1/projects/1/label/brother-ql", {}),
        ):
            response = await async_client.post(route, json=body, headers=headers)
            assert response.status_code == 403
            assert response.json()["detail"] == "printer_scope"
    response = await async_client.post("/api/v1/settings/label-printer/test", json={}, headers=scoped_headers)
    assert response.status_code == 403
    flags = await async_client.get("/api/v1/settings/ui-flags", headers=scoped_headers)
    assert flags.json()["brother_ql"] is None
    printer.assert_not_awaited()


async def test_configured_spool_and_project_labels_use_native_rendering(async_client, db_session, printer):
    headers = {"Authorization": f"Bearer {await _admin_token(async_client, 'brother_render')}"}
    flags = await async_client.get("/api/v1/settings/ui-flags", headers=headers)
    assert flags.json()["brother_ql"]["media"] == "DK-11209"
    assert "192.168.35.19" not in flags.text
    spool = Spool(material="PLA", brand="Sample", color_name="White", rgba="FFFFFF", label_weight=750, weight_used=0)
    project = Project(name="Werkstatt Lager")
    db_session.add_all([spool, project])
    await db_session.commit()
    spool_result = await async_client.post(SPOOL_ROUTE, json={"spool_ids": [spool.id]}, headers=headers)
    assert spool_result.json() == {"submitted": 1, "confirmed": 1}
    route = f"/api/v1/projects/{project.id}/label/brother-ql"
    response = await async_client.post(route, json={"copies": 2}, headers=headers)
    assert response.json() == {"submitted": 2, "confirmed": 2}
    response = await async_client.post(route, json={"length_mm": 35}, headers=headers)
    assert response.status_code == 422
    test_result = await async_client.post("/api/v1/settings/label-printer/test", json={}, headers=headers)
    assert test_result.json() == {"submitted": 1, "confirmed": 1}
    assert [call.args[2] for call in printer.await_args_list] == [1, 2, 1]
    for call in printer.await_args_list:
        assert call.args[1].startswith(bytes(400) + b"\x1b@\x1bia\x01\x1biz\xce\x0b\x3e\x1d")


async def test_direct_print_is_off_in_an_unauthenticated_install(async_client, printer):
    flags = await async_client.get("/api/v1/settings/ui-flags")
    assert flags.json()["brother_ql"] is None
    response = await async_client.post("/api/v1/settings/label-printer/test", json={})
    assert response.status_code == 401
    printer.assert_not_awaited()
