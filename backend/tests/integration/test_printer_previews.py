import asyncio
from datetime import timedelta
from io import BytesIO
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from PIL import Image
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from backend.app.core.auth import create_access_token, generate_api_key
from backend.app.core.database import _safe_execute
from backend.app.core.permissions import Permission
from backend.app.core.printer_associations import OBICO_PRINTERS_KEY
from backend.app.core.printer_provider_migration import (
    backfill_preview_printer_ids,
    migrate_printer_provider_columns,
    moonraker_identity_fields,
)
from backend.app.models.api_key import APIKey
from backend.app.models.group import Group
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import MoonrakerPrinter, Printer
from backend.app.models.printer_preview import PrinterPreview
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.services import camera_source_security, external_camera
from backend.app.services.printer_providers import monitor, transport
from backend.app.services.printer_providers.observation import PrinterObservation

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
BASE = "/api/v1/printer-previews"


@pytest.fixture
async def preview_users(db_session, monkeypatch):
    viewers = await db_session.scalar(select(Group).where(Group.name == "Viewers"))
    assert viewers is not None
    db_session.add_all(
        [
            User(username="preview-admin", role="admin"),
            User(username="preview-viewer", groups=[viewers], allowed_printer_ids=[]),
            Settings(key="auth_enabled", value="true"),
            Settings(key=monitor.MOONRAKER_BETA_KEY, value="true"),
        ]
    )
    await db_session.commit()
    observer = AsyncMock(return_value=PrinterObservation(activity="idle"))
    monkeypatch.setitem(monitor._OBSERVERS, "moonraker", observer)
    try:
        yield {
            "admin": {"Authorization": f"Bearer {create_access_token({'sub': 'preview-admin'})}"},
            "viewer": {"Authorization": f"Bearer {create_access_token({'sub': 'preview-viewer'})}"},
            "expired": {
                "Authorization": f"Bearer {create_access_token({'sub': 'preview-admin'}, expires_delta=timedelta(seconds=-5))}"
            },
            "observer": observer,
        }
    finally:
        await monitor.printer_preview_monitor.close()


async def test_probes_require_active_beta_and_authenticated_admin(async_client, preview_users):
    payload = {"url": "http://192.168.21.15:7125", "api_key": "test-key"}
    for headers, expected in (
        ({}, 401),
        ({"Authorization": "Bearer invalid"}, 401),
        (preview_users["expired"], 401),
        (preview_users["viewer"], 403),
        ({"X-API-Key": "any-key"}, 403),
    ):
        result = await async_client.post(BASE + "/test", headers=headers, json=payload)
        assert result.status_code == expected
    result = await async_client.put(
        "/api/v1/settings/moonraker-beta", headers=preview_users["admin"], json={"enabled": False}
    )
    assert result.status_code == 200
    result = await async_client.post(BASE + "/test", headers=preview_users["admin"], json=payload)
    assert result.status_code == 403
    preview_users["observer"].assert_not_called()


async def test_auth_disabled_blocks_probe(async_client):
    response = await async_client.get(BASE + "/configuration")
    assert response.status_code == 200 and response.json() == {"enabled": False}
    response = await async_client.post(BASE + "/test", json={"url": "http://192.168.21.15:7125"})
    assert response.status_code == 403
    assert (await async_client.put("/api/v1/settings/moonraker-beta", json={"enabled": True})).status_code == 403
    assert (await async_client.get(BASE + "/42/status")).status_code == 403
    assert (await async_client.post(BASE + "/42/refresh-status")).status_code == 403
    assert (await async_client.post(BASE + "/42/test")).status_code == 403
    assert (await async_client.get(BASE + "/42/camera/snapshot")).status_code == 403
    response = await async_client.put(
        BASE + "/42/gcode-profile/approval", json={"profile_sha256": "a" * 64, "approved": True}
    )
    assert response.status_code == 403


@pytest.mark.parametrize("provider", ["moonraker", "prusalink", "octoprint"])
async def test_saved_device_refresh_and_probe(async_client, db_session, preview_users, monkeypatch, provider):
    admin = preview_users["admin"]
    viewer = preview_users["viewer"]
    switch = f"/api/v1/settings/{provider}-beta"
    if provider != "moonraker":
        assert (await async_client.put(switch, headers=admin, json={"enabled": True})).status_code == 200
    observer = AsyncMock(return_value=PrinterObservation(activity="idle"))
    monkeypatch.setitem(monitor._OBSERVERS, provider, observer)
    if provider != "moonraker":
        probe = AsyncMock(return_value=PrinterObservation(activity="idle", provider_version="test-version"))
        monkeypatch.setattr(monitor, f"probe_{provider}", probe)
    else:
        probe = observer
    payload = {"name": "Beta printer", "url": "http://192.168.21.25", "api_key": "fixture-key", "provider": provider}
    created = await async_client.post(BASE + "/", headers=admin, json=payload)
    assert created.status_code == 201, created.text
    printer_id = created.json()["id"]
    refresh_path = f"{BASE}/{printer_id}/refresh-status"
    test_path = f"{BASE}/{printer_id}/test"

    assert (await async_client.post(refresh_path)).status_code == 401
    assert (await async_client.post(test_path)).status_code == 401
    assert (await async_client.post(refresh_path, headers=viewer)).status_code == 404
    user = await db_session.scalar(select(User).where(User.username == "preview-viewer"))
    user.allowed_printer_ids = [printer_id]
    db_session.add(User(username="limited-admin", role="admin", allowed_printer_ids=[]))
    await db_session.commit()
    limited = {"Authorization": f"Bearer {create_access_token({'sub': 'limited-admin'})}"}
    assert (await async_client.post(test_path, headers=limited)).status_code == 404
    assert (await async_client.post(test_path, headers=viewer)).status_code == 403
    assert (await async_client.post(test_path, headers={"X-API-Key": "any-key"})).status_code == 403

    assert (await async_client.post(refresh_path, headers=viewer)).status_code == 200
    calls = observer.await_count
    later = monitor.monotonic() + 2
    monkeypatch.setattr(monitor, "monotonic", lambda: later)
    observer.return_value = PrinterObservation(activity="printing", filename="new.gcode")
    refreshed = await async_client.post(refresh_path, headers=viewer)
    assert refreshed.status_code == 200
    assert refreshed.json()["observation"]["filename"] == "new.gcode"
    assert observer.await_count == calls + 1
    assert (await async_client.post(refresh_path, headers=viewer)).json() == refreshed.json()
    assert observer.await_count == calls + 1
    assert payload["api_key"] not in refreshed.text

    calls = probe.await_count
    tested = await async_client.post(test_path, headers=admin)
    assert tested.status_code == 200 and payload["api_key"] not in tested.text
    assert probe.await_count == calls + 1
    assert probe.await_args.args[1] == payload["api_key"]

    assert (await async_client.put(switch, headers=admin, json={"enabled": False})).status_code == 200
    assert (await async_client.post(refresh_path, headers=viewer)).status_code == 403
    assert (await async_client.post(test_path, headers=admin)).status_code == 403
    assert probe.await_count == calls + 1


async def test_profile_approval_requires_scoped_admin_and_exact_saved_version(async_client, db_session, preview_users):
    admin = preview_users["admin"]
    key, digest, prefix = generate_api_key()
    db_session.add_all(
        [
            User(username="approval-outsider", role="admin", allowed_printer_ids=[]),
            APIKey(name="approval-denied", key_hash=digest, key_prefix=prefix, can_read_status=True, enabled=True),
        ]
    )
    await db_session.commit()
    enrolled = await async_client.post(
        BASE + "/", headers=admin, json={"name": "Profile", "url": "http://192.168.21.15:7125"}
    )
    assert enrolled.status_code == 201
    profile_path = f"{BASE}/{enrolled.json()['id']}/gcode-profile"
    approval_path = profile_path + "/approval"
    data = {"profile_sha256": "a" * 64, "approved": True}
    outsider = {"Authorization": f"Bearer {create_access_token({'sub': 'approval-outsider'})}"}
    for headers, status in (
        ({}, 401),
        ({"Authorization": "Bearer invalid"}, 401),
        (preview_users["expired"], 401),
        (preview_users["viewer"], 403),
        ({"X-API-Key": key}, 403),
        (outsider, 404),
    ):
        for approved in (True, False):
            result = await async_client.put(approval_path, headers=headers, json={**data, "approved": approved})
            assert result.status_code == status, result.text
    result = await async_client.put(approval_path, headers=admin, json=data)
    assert (result.status_code, result.json()["detail"]["code"]) == (409, "profile_required")
    assert (await async_client.put(approval_path, headers=admin, json={**data, "approved": 1})).status_code == 422

    profile = {"name": "Saved", "printer_model": "Sample", "nozzle_mm": 0.4}
    saved = await async_client.put(profile_path, headers=admin, json=profile)
    assert saved.status_code == 200 and saved.json()["can_dispatch_raw_gcode"] is False
    data["profile_sha256"] = saved.json()["raw_gcode_profile"]["sha256"]
    for _ in range(2):
        result = await async_client.put(approval_path, headers=admin, json=data)
        assert result.status_code == 200 and result.json() == data

    changed = await async_client.put(profile_path, headers=admin, json={**profile, "nozzle_mm": 0.6})
    assert changed.status_code == 200 and changed.json()["can_dispatch_raw_gcode"] is False
    for approved in (True, False):
        result = await async_client.put(approval_path, headers=admin, json={**data, "approved": approved})
        assert (result.status_code, result.json()["detail"]["code"]) == (409, "profile_changed")
    data["profile_sha256"] = changed.json()["raw_gcode_profile"]["sha256"]
    assert (await async_client.put(approval_path, headers=admin, json=data)).status_code == 200

    switch = await async_client.put("/api/v1/settings/moonraker-beta", headers=admin, json={"enabled": False})
    assert switch.status_code == 200
    data["approved"] = False
    for _ in range(2):
        result = await async_client.put(approval_path, headers=admin, json=data)
        assert result.status_code == 200 and result.json() == data
    result = await async_client.put(approval_path, headers=admin, json={**data, "approved": True})
    assert (result.status_code, result.json()["detail"]["code"]) == (403, "preview_disabled")
    assert await db_session.scalar(select(PrinterPreview.approved_dispatch_profile_sha256)) is None


async def test_preview_key_is_encrypted_and_not_reused_for_another_endpoint(
    async_client,
    db_session,
    preview_users,
    monkeypatch,
    tmp_path,
):
    from backend.app.core import encryption

    monkeypatch.setattr(encryption, "_fernet_instance", None)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    headers = preview_users["admin"]
    response = await async_client.post(
        BASE + "/",
        headers=headers,
        json={
            "name": "Klipper",
            "model": "Creality Ender-3 V3 KE",
            "url": "http://192.168.21.15:7125",
            "api_key": "test-key",
        },
    )
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["has_api_key"] is True
    assert result["model"] == "Creality Ender-3 V3 KE"
    assert "test-key" not in response.text
    stored = await db_session.scalar(select(PrinterPreview).where(PrinterPreview.printer_id == result["id"]))
    assert stored is not None and stored.encrypted_key.startswith("fernet:")
    assert (await async_client.get(BASE + "/", headers=headers)).json()[0]["id"] == result["id"]

    edit = {"name": "Klipper", "url": "http://192.168.21.16:7125"}
    response = await async_client.patch(f"{BASE}/{result['id']}", headers=headers, json=edit)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "credentials_required"
    response = await async_client.patch(f"{BASE}/{result['id']}", headers=headers, json={**edit, "api_key": None})
    assert response.status_code == 200
    assert response.json()["has_api_key"] is False
    assert response.json()["model"] == "Creality Ender-3 V3 KE"
    for call in preview_users["observer"].call_args_list:
        target, key = call.args
        if target.address == "192.168.21.16":
            assert key is None

    assert (await async_client.delete(f"{BASE}/{result['id']}", headers=headers)).status_code == 204
    assert await db_session.scalar(select(PrinterPreview.id)) is None


async def test_shared_id_is_scoped_and_excluded_from_bambu_operations(
    async_client,
    db_session,
    preview_users,
    printer_factory,
):
    bambu = await printer_factory()
    admin = preview_users["admin"]
    viewer = preview_users["viewer"]
    response = await async_client.post(
        BASE + "/",
        headers=admin,
        json={"name": "Klipper", "url": "http://192.168.21.15:7125"},
    )
    assert response.status_code == 201, response.text
    preview_id = response.json()["id"]
    assert preview_id != bambu.id
    assert await db_session.get(MoonrakerPrinter, preview_id) is not None
    assert await db_session.get(Printer, preview_id) is None

    assert (await async_client.get(BASE + "/", headers=viewer)).json() == []
    assert (await async_client.get(f"{BASE}/{preview_id}/status", headers=viewer)).status_code == 404
    assert (await async_client.post(f"/api/v1/printers/{preview_id}/connect", headers=admin)).status_code == 404
    assert (await async_client.get(f"/api/v1/printers/{preview_id}", headers=admin)).status_code == 404

    cost_url = "/api/v1/printers/costs"
    assert (await async_client.get(cost_url)).status_code == 401
    inventory = (await async_client.get(cost_url, headers=admin)).json()
    assert inventory["beta_providers"] == ["moonraker"]
    assert {row["id"] for row in inventory["printers"]} == {bambu.id, preview_id}
    assert all("access_code" not in row and "serial_number" not in row for row in inventory["printers"])
    assert (await async_client.get(cost_url, headers=viewer)).json()["printers"] == []

    cost_update_url = f"/api/v1/printers/{preview_id}/costs"
    saved = await async_client.patch(
        cost_update_url, headers=admin, json={"annual_hours": "1000", "service_years": "4", "acquisition_value": "1200"}
    )
    assert saved.status_code == 200 and saved.json()["hourly_rate"] == "0.300000"
    assert (
        await async_client.patch(cost_update_url, headers=admin, json={"ip_address": "example.com"})
    ).status_code == 422
    assert (await async_client.patch(cost_update_url, headers=viewer, json={"annual_hours": "900"})).status_code == 403

    options = (await async_client.get("/api/v1/printers/scope-options", headers=admin)).json()
    assert {row["id"] for row in options} == {bambu.id, preview_id}
    legacy = (await async_client.get("/api/v1/printers/", headers=admin)).json()
    assert {row["id"] for row in legacy} == {bambu.id}

    target_user = await db_session.scalar(select(User).where(User.username == "preview-viewer"))
    assert target_user is not None
    updated = await async_client.patch(
        f"/api/v1/users/{target_user.id}",
        headers=admin,
        json={"allowed_printer_ids": [preview_id]},
    )
    assert updated.status_code == 200, updated.text
    viewer = {"Authorization": f"Bearer {create_access_token({'sub': 'preview-viewer'})}"}
    for scope, read, enabled, expected in (
        ([preview_id], True, True, 200),
        ([bambu.id], True, True, 404),
        ([preview_id], False, True, 403),
        ([preview_id], True, False, 401),
    ):
        token, token_hash, prefix = generate_api_key()
        db_session.add(
            APIKey(
                name=f"preview-{expected}",
                key_hash=token_hash,
                key_prefix=prefix,
                can_read_status=read,
                printer_ids=scope,
                enabled=enabled,
            )
        )
        await db_session.commit()
        key_access = {"Authorization": f"Bearer {token}"}
        result = await async_client.get(f"{BASE}/{preview_id}/status", headers=key_access)
        assert result.status_code == expected
        if expected == 200:
            assert "url" not in result.json() and "has_api_key" not in result.json()

    scoped = await async_client.get(BASE + "/", headers=viewer)
    assert [row["id"] for row in scoped.json()] == [preview_id]
    assert "url" not in scoped.json()[0]
    costs = (await async_client.get(cost_url, headers=viewer)).json()["printers"]
    assert [row["id"] for row in costs] == [preview_id]
    assert (await async_client.patch(f"{BASE}/{preview_id}", headers=viewer, json={"name": "Other"})).status_code == 403
    assert (await async_client.delete(f"{BASE}/{preview_id}", headers=admin)).status_code == 204

    await db_session.refresh(target_user)
    assert target_user.allowed_printer_ids == []
    assert await db_session.get(MoonrakerPrinter, preview_id) is None


async def test_overview_applies_scope_and_live_beta(async_client, db_session, preview_users, printer_factory):
    bambu, hidden_bambu = await printer_factory(), await printer_factory()
    moonraker, hidden_moonraker = [
        MoonrakerPrinter(**moonraker_identity_fields(name)) for name in ("Visible", "Hidden")
    ]
    db_session.add_all([moonraker, hidden_moonraker])
    await db_session.flush()
    for index, printer in enumerate((moonraker, hidden_moonraker), start=15):
        db_session.add(
            PrinterPreview(
                printer_id=printer.id,
                provider="moonraker",
                name=printer.name,
                url=f"http://192.168.21.{index}:7125",
                address=f"192.168.21.{index}",
            )
        )
    viewer = await db_session.scalar(select(User).where(User.username == "preview-viewer"))
    viewer.allowed_printer_ids = [bambu.id, hidden_bambu.id, moonraker.id]
    key, digest, prefix = generate_api_key()
    row = APIKey(
        name="Overview scoped key",
        key_hash=digest,
        key_prefix=prefix,
        user_id=viewer.id,
        can_read_status=True,
        printer_ids=[bambu.id, moonraker.id, hidden_moonraker.id],
    )
    db_session.add(row)
    await db_session.commit()
    path = f"/api/v1/bulk/printer-overview?ids={bambu.id},{hidden_bambu.id},{moonraker.id},{hidden_moonraker.id}"
    for headers in ({}, {"X-API-Key": "invalid"}, preview_users["expired"]):
        assert (await async_client.get(path, headers=headers)).status_code == 401

    headers = {"X-API-Key": key}
    response = await async_client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    overview = response.json()
    assert overview["moonraker_enabled"] is True
    assert [item["id"] for item in overview["bambu"]] == [bambu.id]
    assert [item["id"] for item in overview["moonraker"]] == [moonraker.id]
    assert "url" not in overview["moonraker"][0] and "has_api_key" not in overview["moonraker"][0]
    assert (await async_client.get(f"{BASE}/{hidden_moonraker.id}/status", headers=headers)).status_code == 404
    legacy = (await async_client.get(BASE + "/", headers=headers)).json()
    assert [item["id"] for item in legacy] == [moonraker.id]

    admin = preview_users["admin"]
    admin_overview = (await async_client.get(path, headers=admin)).json()
    assert {item["id"] for item in admin_overview["bambu"]} == {bambu.id, hidden_bambu.id}
    assert {item["id"] for item in admin_overview["moonraker"]} == {moonraker.id, hidden_moonraker.id}
    assert all(item["url"] and item["has_api_key"] is False for item in admin_overview["moonraker"])

    disabled = await async_client.put("/api/v1/settings/moonraker-beta", headers=admin, json={"enabled": False})
    assert disabled.status_code == 200
    disabled_overview = (await async_client.get(path, headers=headers)).json()
    assert disabled_overview == {
        "bambu": overview["bambu"],
        "moonraker_enabled": False,
        "moonraker": [],
        "prusalink_enabled": False,
        "prusalink": [],
        "octoprint_enabled": False,
        "octoprint": [],
    }
    assert not monitor.printer_preview_monitor._entries

    row.can_read_status = False
    await db_session.commit()
    assert (await async_client.get(path, headers=headers)).status_code == 403
    row.enabled = False
    await db_session.commit()
    assert (await async_client.get(path, headers=headers)).status_code == 401


def _camera_jpeg(color: str) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (12, 12), color).save(buffer, format="JPEG")
    return buffer.getvalue()


async def test_preview_camera_uses_its_own_scoped_lan_source(
    async_client, db_session, preview_users, printer_factory, monkeypatch
):
    frames = {"a": _camera_jpeg("red"), "b": _camera_jpeg("blue")}
    requested = []

    async def serve_image(request):
        name = request.match_info["name"]
        requested.append(name)
        assert "Authorization" not in request.headers and "X-Api-Key" not in request.headers
        if name == "a":
            return web.Response(body=frames[name], content_type="image/jpeg")
        return web.Response(body=frames["a"] + frames[name], content_type="multipart/x-mixed-replace; boundary=fixture")

    app = web.Application()
    app.router.add_get("/{name}", serve_image)
    addresses = {"camera.lan": ("127.0.0.1",)}

    async def resolve_camera(host, _port):
        return addresses.get(host)

    monkeypatch.setattr(camera_source_security, "_resolve_allowed_address", resolve_camera)
    monkeypatch.setattr(transport, "_allowed_address", lambda address: address.startswith(("192.168.", "127.0.0.1")))
    bambu = await printer_factory()
    admin = preview_users["admin"]
    viewer = preview_users["viewer"]
    base = f"{BASE}/"

    async with TestServer(app, host="127.0.0.1") as server:

        async def create(name, address, camera):
            result = await async_client.post(
                base,
                headers=admin,
                json={
                    "name": name,
                    "url": f"http://{address}:7125",
                    "camera": camera,
                },
            )
            assert result.status_code == 201, result.text
            return result.json()

        origin = f"http://camera.lan:{server.port}"
        first = await create("First", "192.168.21.15", {"url": f"{origin}/a?action=snapshot", "kind": "snapshot"})
        second = await create("Second", "192.168.21.16", {"url": f"{origin}/b?action=stream", "kind": "mjpeg"})
        first_id, second_id = first["id"], second["id"]
        assert first["has_camera"] and first["camera"]["url"].endswith("/a?action=snapshot")
        viewer_row = await db_session.scalar(select(User).where(User.username == "preview-viewer"))
        viewer_row.allowed_printer_ids = [first_id]
        key_value, digest, prefix = generate_api_key()
        camera_key = APIKey(
            name="Scoped camera test",
            key_hash=digest,
            key_prefix=prefix,
            user_id=viewer_row.id,
            can_read_status=True,
            printer_ids=[first_id, second_id],
        )
        status_only = Group(name="Status only", permissions=[Permission.PRINTERS_READ.value])
        db_session.add_all([camera_key, User(username="no-camera", groups=[status_only])])
        await db_session.commit()
        key_headers = {"X-API-Key": key_value}
        no_camera = {"Authorization": f"Bearer {create_access_token({'sub': 'no-camera'})}"}

        def snapshot(printer_id):
            return f"{BASE}/{printer_id}/camera/snapshot"

        for headers, status in (
            ({}, 401),
            ({"X-API-Key": "invalid"}, 401),
            (preview_users["expired"], 401),
            (no_camera, 403),
        ):
            assert (await async_client.get(snapshot(first_id), headers=headers)).status_code == status
        assert (await async_client.get(snapshot(second_id), headers=key_headers)).status_code == 404
        assert (await async_client.get(snapshot(bambu.id), headers=admin)).status_code == 404
        assert requested == []
        visible = (await async_client.get(f"{BASE}/{first_id}/status", headers=viewer)).json()
        assert visible["has_camera"] and "camera" not in visible
        response = await async_client.get(snapshot(first_id), headers=key_headers)
        assert response.status_code == 200 and response.content == frames["a"]
        assert response.headers["content-type"] == "image/jpeg" and response.headers["cache-control"] == "no-store"
        response = await async_client.get(snapshot(second_id), headers=admin)
        assert response.status_code == 200 and response.content == frames["b"]
        assert requested == ["a", "b"]

        # A DNS answer may have changed since enrollment. Revalidate it before dialing.
        addresses["camera.lan"] = ("93.184.216.34",)
        assert (await async_client.get(snapshot(first_id), headers=admin)).status_code == 503
        assert requested == ["a", "b"]
        invalid = await async_client.patch(
            f"{BASE}/{first_id}",
            headers=admin,
            json={
                "name": "First",
                "camera": {"url": f"{origin}/a", "kind": "snapshot"},
            },
        )
        assert invalid.status_code == 400 and invalid.json()["detail"]["code"] == "invalid_camera_target"
        addresses["camera.lan"] = ("127.0.0.1",)
        preserved = await async_client.patch(f"{BASE}/{first_id}", headers=admin, json={"name": "Renamed"})
        assert preserved.json()["camera"] == first["camera"]
        removed = await async_client.patch(
            f"{BASE}/{first_id}", headers=admin, json={"name": "Renamed", "camera": None}
        )
        assert removed.json()["has_camera"] is False
        assert (await async_client.get(snapshot(first_id), headers=key_headers)).status_code == 404
        camera_key.enabled = False
        await db_session.commit()
        assert (await async_client.get(snapshot(first_id), headers=key_headers)).status_code == 401


async def test_live_switch_cancels_camera_snapshot(async_client, preview_users, monkeypatch):
    admin = preview_users["admin"]
    validate = AsyncMock(side_effect=lambda url: url)
    monkeypatch.setattr("backend.app.api.routes.printer_previews.validate_local_http_camera", validate)
    create = await async_client.post(
        BASE + "/",
        headers=admin,
        json={
            "name": "Camera preview",
            "url": "http://192.168.21.15:7125",
            "camera": {"url": "http://camera.lan/snapshot", "kind": "snapshot"},
        },
    )
    assert create.status_code == 201, create.text
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def hold(*_):
        started.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    camera = AsyncMock(side_effect=hold)
    monkeypatch.setattr(external_camera, "capture_local_http_frame", camera)
    path = f"{BASE}/{create.json()['id']}/camera/snapshot"
    snapshot = asyncio.create_task(async_client.get(path, headers=admin))
    await asyncio.wait_for(started.wait(), timeout=3)
    disabled = await async_client.put("/api/v1/settings/moonraker-beta", headers=admin, json={"enabled": False})
    assert disabled.status_code == 200
    assert cancelled.is_set()
    assert (await snapshot).status_code == 403
    assert (await async_client.get(path, headers=admin)).status_code == 403
    camera.assert_awaited_once()


@pytest.mark.parametrize("operation", ["unsaved-test", "saved-test", "refresh-status"])
async def test_live_switch_cancels_running_device_check(async_client, preview_users, monkeypatch, operation):
    admin = preview_users["admin"]
    viewer = preview_users["viewer"]
    path = "/api/v1/settings/moonraker-beta"
    assert (await async_client.put(path, headers=viewer, json={"enabled": False})).status_code == 403
    payload = {"url": "http://192.168.21.15:7125"}
    request_path = BASE + "/test"
    if operation != "unsaved-test":
        created = await async_client.post(BASE + "/", headers=admin, json={**payload, "name": "Klipper"})
        assert created.status_code == 201
        printer_path = f"{BASE}/{created.json()['id']}"
        assert (await async_client.post(printer_path + "/refresh-status", headers=admin)).status_code == 200
        later = monitor.monotonic() + 2
        monkeypatch.setattr(monitor, "monotonic", lambda: later)
        request_path = printer_path + ("/test" if operation == "saved-test" else "/refresh-status")

    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def hold(*_):
        loop.call_soon_threadsafe(started.set)
        try:
            await asyncio.Future()
        finally:
            loop.call_soon_threadsafe(cancelled.set)

    preview_users["observer"].side_effect = hold
    probe = asyncio.create_task(
        async_client.post(request_path, headers=admin, json=payload if operation == "unsaved-test" else None)
    )
    await asyncio.wait_for(started.wait(), timeout=3)
    response = await async_client.put(path, headers=admin, json={"enabled": False})
    assert response.status_code == 200
    await asyncio.wait_for(cancelled.wait(), timeout=3)
    assert (await probe).status_code == 403
    assert (await async_client.get(BASE + "/configuration", headers=viewer)).json() == {"enabled": False}
    assert (await async_client.get(BASE + "/", headers=viewer)).status_code == 403
    assert (await async_client.put(path, headers=admin, json={"enabled": True})).status_code == 200
    assert (await async_client.get(BASE + "/configuration", headers=viewer)).json() == {"enabled": True}


async def test_existing_preview_gets_one_shared_identity_on_repeated_startup(db_session, test_engine, printer_factory):
    bambu = await printer_factory()
    preview = PrinterPreview(
        id=bambu.id,
        name="Legacy preview",
        provider="moonraker",
        url="http://printer.local:7125",
        address="192.168.21.15",
        encrypted_key="fernet:fixture",
    )
    db_session.add(preview)
    await db_session.commit()

    async with test_engine.begin() as conn:
        await backfill_preview_printer_ids(conn)
        await backfill_preview_printer_ids(conn)

    await db_session.refresh(preview)
    assert preview.printer_id is not None and preview.printer_id != bambu.id
    assert preview.encrypted_key == "fernet:fixture"
    assert (await db_session.get(Printer, bambu.id)).name == bambu.name
    assert (await db_session.scalars(select(MoonrakerPrinter.id))).all() == [preview.printer_id]


@pytest.mark.sqlite_only
async def test_provider_columns_upgrade_the_original_sqlite_schema():
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.exec_driver_sql("CREATE TABLE printers (id INTEGER PRIMARY KEY)")
            await conn.exec_driver_sql("CREATE TABLE printer_previews (id INTEGER PRIMARY KEY)")
            await conn.exec_driver_sql("CREATE TABLE provider_dispatch_attempts (id INTEGER PRIMARY KEY)")
            await conn.exec_driver_sql("INSERT INTO printers VALUES (1)")
            await conn.exec_driver_sql("INSERT INTO printer_previews VALUES (1)")
            await conn.exec_driver_sql("INSERT INTO provider_dispatch_attempts VALUES (1)")

            await migrate_printer_provider_columns(conn, _safe_execute)
            await conn.exec_driver_sql("UPDATE printer_previews SET approved_dispatch_profile_sha256 = 'legacy'")
            await migrate_printer_provider_columns(conn, _safe_execute)

            assert (await conn.exec_driver_sql("SELECT id, provider FROM printers")).one() == (1, "bambu")
            assert (await conn.exec_driver_sql("SELECT id, printer_id FROM printer_previews")).one() == (1, None)
            assert (
                await conn.exec_driver_sql(
                    "SELECT approved_dispatch_profile_sha256, approved_bgcode_profile_sha256 FROM printer_previews"
                )
            ).one() == ("legacy", None)
            assert (
                await conn.exec_driver_sql("SELECT remote_file_alias, approval_revoked FROM provider_dispatch_attempts")
            ).one() == (None, 0)
    finally:
        await engine.dispose()


@pytest.mark.parametrize("provider", ["prusalink", "octoprint"])
async def test_provider_preview_has_independent_live_gate_and_shared_permissions(
    async_client, preview_users, monkeypatch, db_session, provider
):
    admin = preview_users["admin"]
    viewer = preview_users["viewer"]
    switch = f"/api/v1/settings/{provider}-beta"
    payload = {
        "name": "Beta printer",
        "url": "http://192.168.21.25",
        "api_key": "fixture-key",
        "provider": provider,
        "model": "Prusa MK4S",
        "location": "Workshop",
    }
    probe = AsyncMock(return_value=PrinterObservation(activity="idle", api_version="1.0.0"))
    monkeypatch.setattr(monitor, f"probe_{provider}", probe)
    monkeypatch.setitem(monitor._OBSERVERS, provider, probe)
    assert (await async_client.post(BASE + "/", headers=admin, json=payload)).status_code == 403
    assert (await async_client.put(switch, headers=viewer, json={"enabled": True})).status_code == 403
    probe.assert_not_called()
    assert (await async_client.put(switch, headers=admin, json={"enabled": True})).status_code == 200
    assert (await async_client.post(BASE + "/test", headers=viewer, json=payload)).status_code == 403
    created = await async_client.post(BASE + "/", headers=admin, json=payload)
    assert created.status_code == 201, created.text
    data = created.json()
    printer_id = data["id"]
    assert data["provider"] == provider and data["has_api_key"]
    assert payload["api_key"] not in created.text
    assert (await async_client.get(f"{BASE}/{printer_id}/status", headers=viewer)).status_code == 404
    user = await db_session.scalar(select(User).where(User.username == "preview-viewer"))
    user.allowed_printer_ids = [printer_id]
    await db_session.commit()
    scoped = await async_client.get(f"{BASE}/{printer_id}/status", headers=viewer)
    assert scoped.status_code == 200 and "url" not in scoped.json() and "has_api_key" not in scoped.json()
    overview_path = "/api/v1/bulk/printer-overview?ids="
    [row] = (await async_client.get(overview_path, headers=viewer)).json()[provider]
    assert (row["id"], row["model"], row["location"]) == (printer_id, "Prusa MK4S", "Workshop")
    edited = await async_client.patch(
        f"{BASE}/{printer_id}", headers=admin, json={"name": "Beta printer", "model": None}
    )
    assert edited.status_code == 200 and edited.json()["model"] is None
    assert edited.json()["location"] == "Workshop"
    switches = (await async_client.get(BASE + "/configuration?provider=all", headers=viewer)).json()["providers"]
    assert {key for key, active in switches.items() if active} == {"moonraker", provider}
    assert (await async_client.put(switch, headers=admin, json={"enabled": False})).status_code == 200
    assert (await async_client.get(f"{BASE}/{printer_id}/status", headers=viewer)).status_code == 403
    result = (await async_client.get(overview_path, headers=viewer)).json()
    assert result["moonraker_enabled"] is True
    assert result[f"{provider}_enabled"] is False and result[provider] == []


async def test_scoped_admin_keeps_the_preview_it_created(async_client, db_session, preview_users):
    """A scoped admin may enrol a device, and the new device joins its own scope."""
    assert (
        await async_client.post(
            BASE + "/", headers=preview_users["admin"], json={"name": "Foreign", "url": "http://192.168.21.61:7125"}
        )
    ).status_code == 201
    db_session.add(User(username="scoped-admin", role="admin", allowed_printer_ids=[]))
    await db_session.commit()
    scoped = {"Authorization": f"Bearer {create_access_token({'sub': 'scoped-admin'})}"}
    listing = await async_client.get(BASE + "/", headers=scoped)
    assert listing.status_code == 200, listing.text
    assert listing.json() == []
    created = await async_client.post(
        BASE + "/", headers=scoped, json={"name": "Own", "url": "http://192.168.21.62:7125"}
    )
    assert created.status_code == 201, created.text
    assert (await async_client.get(f"{BASE}/{created.json()['id']}/status", headers=scoped)).status_code == 200
    row = await db_session.scalar(select(User).where(User.username == "scoped-admin"))
    await db_session.refresh(row)
    assert row.allowed_printer_ids == [created.json()["id"]]


async def test_delete_preview_keeps_archives_of_a_running_print(
    async_client, db_session, preview_users, archive_factory
):
    admin = preview_users["admin"]
    created = await async_client.post(
        BASE + "/", headers=admin, json={"name": "Busy", "url": "http://192.168.21.40:7125"}
    )
    assert created.status_code == 201, created.text
    printer_id = created.json()["id"]
    archive = await archive_factory(printer_id, with_run=False)
    queue = PrintQueueItem(printer_id=printer_id, archive_id=archive.id, status="printing")
    db_session.add(queue)
    await db_session.commit()

    response = await async_client.delete(f"{BASE}/{printer_id}", headers=admin)
    assert response.status_code == 409, response.text
    await db_session.refresh(archive)
    await db_session.refresh(queue)
    assert archive.printer_id == printer_id
    assert (queue.archive_id, queue.status) == (archive.id, "printing")
    assert await db_session.get(MoonrakerPrinter, printer_id) is not None


async def test_delete_preview_detaches_archives_and_prunes_printer_lists(
    async_client, db_session, preview_users, archive_factory
):
    admin = preview_users["admin"]
    created = await async_client.post(
        BASE + "/", headers=admin, json={"name": "Detach", "url": "http://192.168.21.41:7125"}
    )
    assert created.status_code == 201, created.text
    printer_id = created.json()["id"]
    archive = await archive_factory(printer_id, with_run=False)
    _token, digest, prefix = generate_api_key()
    scoped_key = APIKey(name="Preview deletion", key_hash=digest, key_prefix=prefix, printer_ids=[printer_id])
    obico = Settings(key=OBICO_PRINTERS_KEY, value=f"[{printer_id}]")
    db_session.add_all([scoped_key, obico])
    await db_session.commit()

    response = await async_client.delete(f"{BASE}/{printer_id}", headers=admin)
    assert response.status_code == 204, response.text
    await db_session.refresh(archive)
    await db_session.refresh(scoped_key)
    await db_session.refresh(obico)
    assert archive.printer_id is None
    assert scoped_key.printer_ids == []
    assert obico.value == "[]"
    assert await db_session.get(MoonrakerPrinter, printer_id) is None
    assert await db_session.scalar(select(PrinterPreview).where(PrinterPreview.printer_id == printer_id)) is None


async def test_drifted_gcode_profile_cannot_break_the_dashboard(async_client, db_session, preview_users):
    admin = preview_users["admin"]
    created = await async_client.post(
        BASE + "/", headers=admin, json={"name": "Drift", "url": "http://192.168.21.42:7125"}
    )
    assert created.status_code == 201, created.text
    printer_id = created.json()["id"]
    preview = await db_session.scalar(select(PrinterPreview).where(PrinterPreview.printer_id == printer_id))
    assert preview is not None
    preview.raw_gcode_profile = {
        "name": "Saved",
        "printer_model": "Sample",
        "nozzle_mm": 0.4,
        "binding_id": str(uuid4()),
        "retired_field": True,
    }
    await db_session.commit()

    listed = await async_client.get(BASE + "/", headers=admin)
    assert listed.status_code == 200, listed.text
    [row] = listed.json()
    assert "raw_gcode_profile" not in row
    assert row["profile_invalid"] is True
    assert row["can_dispatch_raw_gcode"] is False

    overview = await async_client.get(f"/api/v1/bulk/printer-overview?ids={printer_id}", headers=admin)
    assert overview.status_code == 200, overview.text
    [row] = overview.json()["moonraker"]
    assert "raw_gcode_profile" not in row
    assert row["profile_invalid"] is True


async def test_duplicate_preview_url_is_reported_as_an_existing_target(async_client, db_session, preview_users):
    admin = preview_users["admin"]
    payload = {"name": "First", "url": "http://192.168.21.43:7125"}
    created = await async_client.post(BASE + "/", headers=admin, json=payload)
    assert created.status_code == 201, created.text
    duplicate = await async_client.post(BASE + "/", headers=admin, json={**payload, "name": "Second"})
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["detail"]["code"] == "target_exists"
    assert (await db_session.scalars(select(MoonrakerPrinter.id))).all() == [created.json()["id"]]


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("unreachable", 502),
        ("tls_untrusted", 502),
        ("invalid_response", 502),
        ("credentials_unavailable", 502),
        ("access_denied", 400),
    ],
)
async def test_probe_maps_each_provider_error_to_its_documented_status(async_client, preview_users, code, status):
    admin = preview_users["admin"]
    preview_users["observer"].side_effect = transport.ProviderError(code)
    response = await async_client.post(BASE + "/test", headers=admin, json={"url": "http://192.168.21.44:7125"})
    assert (response.status_code, response.json()["detail"]["code"]) == (status, code), response.text


@pytest.mark.parametrize(
    ("provider", "status", "code"),
    [
        ("prusalink", 400, "prusalink_credentials_required"),
        ("octoprint", 400, "octoprint_credentials_required"),
        # Moonraker needs no key, so an enrollment without one must still probe.
        ("moonraker", 200, None),
    ],
)
async def test_probe_without_a_device_key_reports_the_real_code(async_client, preview_users, provider, status, code):
    admin = preview_users["admin"]
    assert (
        await async_client.put(f"/api/v1/settings/{provider}-beta", headers=admin, json={"enabled": True})
    ).status_code == 200
    # PrusaLink and OctoPrint run their real client here: it rejects a keyless
    # enrollment before any request leaves the process.
    response = await async_client.post(
        BASE + "/test", headers=admin, json={"url": "http://192.168.21.46:7125", "provider": provider}
    )
    assert response.status_code == status, response.text
    if code is not None:
        assert response.json()["detail"]["code"] == code


async def test_provider_error_codes_share_one_status_mapping():
    from backend.app.api.routes.printer_previews import provider_error_response

    expected = {
        "invalid_target": 400,
        "raw_gcode_unavailable": 400,
        "prusalink_credentials_required": 400,
        "octoprint_credentials_required": 400,
        "access_denied": 400,
        "resolution_reason_required": 400,
        "unsupported_provider": 400,
        "dispatch_access_denied": 403,
        "provider_beta_disabled": 403,
        "profile_changed": 409,
        "printer_not_idle": 409,
        "ambiguous_storage": 409,
        "invalid_attempt_path": 409,
        "storage_unavailable": 409,
        "command_not_confirmed": 502,
        "upload_not_confirmed": 502,
        "poll_io_closed": 502,
        "unreachable": 502,
        "tls_untrusted": 502,
        "invalid_response": 502,
        "camera_busy": 503,
    }
    for code, status in expected.items():
        assert provider_error_response(transport.ProviderError(code)).status_code == status, code
    unknown = provider_error_response(transport.ProviderError("not_a_provider_code"))
    assert (unknown.status_code, unknown.detail["code"]) == (500, "provider_error")


async def test_dispatch_commands_keep_their_conflict_contract():
    from backend.app.api.routes.printers_controls import _provider_command_error

    for code, status in (
        ("dispatch_access_denied", 403),
        ("unreachable", 502),
        ("command_not_confirmed", 502),
        ("device_or_job_already_claimed", 409),
        ("storage_unavailable", 409),
        # Stored profile credential: not the caller's to fix, so an upstream failure.
        ("access_denied", 502),
        # A future code stays a conflict instead of becoming a server failure.
        ("not_a_provider_code", 409),
    ):
        assert _provider_command_error(transport.ProviderError(code)).status_code == status, code


async def test_every_reachable_provider_error_code_is_classified():
    """A provider code must never reach the API as an unmapped 500."""
    import pathlib
    import re

    from backend.app.api.routes.printer_previews import PROVIDER_ERROR_STATUS, provider_error_response

    app = pathlib.Path(__file__).resolve().parents[2] / "app"
    modules = sorted(app.rglob("*.py"))
    code_pattern = re.compile(r"""\bProviderError\(\s*["']([a-z_]+)["']\s*\)""")
    raised: set[str] = set()
    for module in modules:
        text = module.read_text(encoding="utf-8")
        for match in re.finditer(r"(?<!class )\bProviderError\(\s*([^\s)])", text):
            # A code assembled from a variable or f-string escapes this guard.
            assert match.group(1) in "\"'", f"{module}: ProviderError argument is not a literal code"
        raised.update(code_pattern.findall(text))
    assert len(raised) >= 40, f"code scan found only {sorted(raised)}; the paths are stale"
    assert raised - set(PROVIDER_ERROR_STATUS) == set()
    for code in sorted(raised):
        assert provider_error_response(transport.ProviderError(code)).status_code != 500, code


async def test_preview_update_rejects_unknown_fields_and_control_characters(async_client, preview_users):
    admin = preview_users["admin"]
    created = await async_client.post(
        BASE + "/", headers=admin, json={"name": "Strict", "url": "http://192.168.21.45:7125"}
    )
    assert created.status_code == 201, created.text
    printer_id = created.json()["id"]
    unknown = await async_client.patch(
        f"{BASE}/{printer_id}", headers=admin, json={"name": "Strict", "provider": "prusalink"}
    )
    assert unknown.status_code == 422, unknown.text
    control = await async_client.patch(
        f"{BASE}/{printer_id}", headers=admin, json={"name": "Strict", "model": "Bad\u0000Model"}
    )
    assert (control.status_code, control.json()["detail"]["code"]) == (400, "invalid_model")
    moved = await async_client.patch(
        f"{BASE}/{printer_id}", headers=admin, json={"name": "Strict", "location": " Hall\u001b "}
    )
    assert (moved.status_code, moved.json()["detail"]["code"]) == (400, "invalid_location")
    renamed = await async_client.patch(
        f"{BASE}/{printer_id}", headers=admin, json={"name": "Strict", "model": " Prusa MK4S ", "location": None}
    )
    assert renamed.status_code == 200 and (renamed.json()["model"], renamed.json()["location"]) == ("Prusa MK4S", None)


async def test_only_a_duplicate_url_counts_as_an_existing_target():
    import sqlite3

    from backend.app.api.routes.printer_previews import _is_duplicate_preview_url

    def integrity_error(origin):
        return IntegrityError("INSERT INTO printer_previews", {}, origin)

    def postgres_error(*, constraint_name=None, table_name=None, column_name=None):
        diag = type("Diag", (), {})()
        diag.constraint_name = constraint_name
        diag.table_name = table_name
        diag.column_name = column_name
        origin = Exception("duplicate key value violates unique constraint")
        origin.diag = diag
        return origin

    url_clash = sqlite3.IntegrityError("UNIQUE constraint failed: printer_previews.url")
    printer_clash = sqlite3.IntegrityError("UNIQUE constraint failed: printer_previews.printer_id")
    assert _is_duplicate_preview_url(integrity_error(url_clash))
    assert not _is_duplicate_preview_url(integrity_error(printer_clash))
    assert not _is_duplicate_preview_url(integrity_error(sqlite3.IntegrityError("FOREIGN KEY constraint failed")))
    assert _is_duplicate_preview_url(integrity_error(postgres_error(constraint_name="printer_previews_url_key")))
    assert not _is_duplicate_preview_url(
        integrity_error(postgres_error(constraint_name="printer_previews_printer_id_key"))
    )
    assert _is_duplicate_preview_url(integrity_error(postgres_error(table_name="printer_previews", column_name="url")))
