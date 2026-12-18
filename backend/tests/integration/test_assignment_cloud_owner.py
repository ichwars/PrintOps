from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from backend.app.api.routes.inventory import apply_spool_to_slot_via_mqtt
from backend.app.core.auth import generate_api_key
from backend.app.core.database import _safe_execute
from backend.app.core.spool_assignment_cloud_migration import add_spool_assignment_cloud_references
from backend.app.models.api_key import APIKey
from backend.app.models.spool_assignment import SpoolAssignment
from backend.app.models.user import User
from backend.app.services.slicer_filament_resolver import resolve_slicer_filament
from backend.app.services.spool_assignment_cloud import assignment_preset_user
from backend.tests.integration.test_inventory_assign import _make_mock_status, spool_factory  # noqa: F401
from backend.tests.integration.test_media_tokens import _admin_token

PRESET = "PFUSfixture"
ASSIGN = "/api/v1/inventory/assignments"


async def _key_fixture(db, cloud_allowed):
    actor = await db.scalar(select(User).where(User.username == "mediaadminassignment"))
    raw, hashed, prefix = generate_api_key()
    key = APIKey(
        name="Fixture scope",
        key_hash=hashed,
        key_prefix=prefix,
        user_id=actor.id,
        can_access_cloud=cloud_allowed,
        can_manage_inventory=True,
    )
    db.add(key)
    await db.commit()
    return raw, actor, key


@pytest.mark.parametrize("cloud_allowed", [True, False])
async def test_assignment_uses_only_the_eligible_key_owner(
    async_client, db_session, printer_factory, spool_factory, cloud_allowed
):
    await _admin_token(async_client, "assignment")
    printer = await printer_factory()
    spool = await spool_factory(slicer_filament=PRESET, material="PLA")
    raw, actor, key = await _key_fixture(db_session, cloud_allowed)
    apply = AsyncMock(return_value=True)
    with (
        patch("backend.app.api.routes.inventory.apply_spool_to_slot_via_mqtt", apply),
        patch("backend.app.services.printer_manager.printer_manager") as pm,
    ):
        pm.get_status.return_value = MagicMock(connected=True, raw_data={})
        response = await async_client.post(
            ASSIGN,
            json={"spool_id": spool.id, "printer_id": printer.id, "ams_id": 0, "tray_id": 0},
            headers={"X-API-Key": raw},
        )
    assert response.status_code == 200, response.text
    apply.assert_awaited_once()
    found = apply.await_args.kwargs["current_user"]
    assert (found.id if found else None) == (actor.id if cloud_allowed else None)
    row = await db_session.get(SpoolAssignment, response.json()["id"])
    assert row.cloud_preset_id == PRESET
    assert row.cloud_user_id is None
    assert row.cloud_api_key_id == (key.id if cloud_allowed else None)
    if cloud_allowed:
        key.enabled = False
        await db_session.commit()
        assert await assignment_preset_user(db_session, row) is None


async def test_deferred_assignment_uses_the_same_key_owner(async_client, db_session, printer_factory, spool_factory):
    from backend.app.main import on_ams_change

    await _admin_token(async_client, "assignment")
    printer = await printer_factory(name="A1 Mini")
    spool = await spool_factory(slicer_filament=PRESET, material="PLA")
    _, actor, key = await _key_fixture(db_session, True)
    row = SpoolAssignment(
        spool_id=spool.id, printer_id=printer.id, ams_id=2, tray_id=3, cloud_preset_id=PRESET, cloud_api_key_id=key.id
    )
    db_session.add(row)
    await db_session.commit()
    ams_data = [{"id": 2, "tray": [{"id": 3, "tray_type": "PLA", "tray_color": "FF0000FF", "state": 11}]}]

    apply = AsyncMock(return_value=True)
    with (
        patch("backend.app.api.routes.inventory.apply_spool_to_slot_via_mqtt", apply),
        patch("backend.app.main.printer_manager") as pm,
        patch("backend.app.main.mqtt_relay") as relay,
        patch("backend.app.main.ws_manager") as ws,
    ):
        pm.get_printer.return_value = MagicMock(name="A1 Mini", serial_number="0309CA000000001")
        pm.get_status.return_value = _make_mock_status(ams_data=ams_data)
        pm.get_model.return_value = "A1 Mini"
        relay.on_ams_change = AsyncMock()
        ws.send_printer_status = AsyncMock()
        ws.broadcast = AsyncMock()
        await on_ams_change(printer.id, ams_data)
    apply.assert_awaited_once()
    assert apply.await_args.kwargs["current_user"].id == actor.id


async def test_replay_drops_cloud_identity_if_the_preset_changed(
    async_client, db_session, printer_factory, spool_factory
):
    await _admin_token(async_client, "assignment")
    printer = await printer_factory()
    spool = await spool_factory(slicer_filament="PFUSnewFixture", material="PLA", k_profiles=[])
    _, actor, key = await _key_fixture(db_session, True)
    row = SpoolAssignment(
        spool_id=spool.id, printer_id=printer.id, ams_id=2, tray_id=3, cloud_preset_id=PRESET, cloud_api_key_id=key.id
    )
    db_session.add(row)
    await db_session.commit()
    await db_session.refresh(spool, ["k_profiles"])
    with (
        patch("backend.app.services.printer_manager.printer_manager") as pm,
        patch("backend.app.api.routes.inventory.resolve_slicer_filament", new_callable=AsyncMock) as resolve,
    ):
        pm.get_status.return_value = None
        pm.get_client.return_value.ams_set_filament_setting.return_value = True
        resolve.return_value = ("GFL99", "", None, None)
        assert await apply_spool_to_slot_via_mqtt(
            db=db_session,
            current_user=actor,
            spool=spool,
            printer_id=printer.id,
            ams_id=2,
            tray_id=3,
            assignment=row,
        )
    assert resolve.await_args.kwargs["current_user"] is None
    assert resolve.await_args.kwargs["slicer_filament"] == "PFUSnewFixture"


async def test_legacy_assignment_cloud_migration_preserves_rows_and_clears_deleted_owners():
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.execute(text("PRAGMA foreign_keys=ON"))
            await conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
            await conn.execute(text("CREATE TABLE api_keys (id INTEGER PRIMARY KEY)"))
            await conn.execute(text("CREATE TABLE spool_assignment (id INTEGER PRIMARY KEY)"))
            await conn.execute(text("INSERT INTO spool_assignment (id) VALUES (10)"))
            await add_spool_assignment_cloud_references(conn, _safe_execute)
            await add_spool_assignment_cloud_references(conn, _safe_execute)
            await conn.execute(text("INSERT INTO users (id) VALUES (1)"))
            await conn.execute(text("INSERT INTO api_keys (id) VALUES (2)"))
            await conn.execute(
                text("INSERT INTO spool_assignment (id, cloud_user_id, cloud_api_key_id) VALUES (11, 1, 2)")
            )
            await conn.execute(text("DELETE FROM users WHERE id=1"))
            await conn.execute(text("DELETE FROM api_keys WHERE id=2"))
            rows = await conn.execute(
                text("SELECT id, cloud_preset_id, cloud_user_id, cloud_api_key_id FROM spool_assignment ORDER BY id")
            )
            assert rows.all() == [(10, None, None, None), (11, None, None, None)]
    finally:
        await engine.dispose()


async def test_auth_enabled_without_a_caller_does_not_read_global_cloud(async_client, db_session):
    await _admin_token(async_client, "assignment")
    load_cloud = AsyncMock()
    with patch("backend.app.api.routes.cloud.build_authenticated_cloud", load_cloud):
        await resolve_slicer_filament(
            db=db_session,
            current_user=None,
            slicer_filament=PRESET,
            slicer_filament_name=None,
            material="PLA",
        )
    load_cloud.assert_not_awaited()
