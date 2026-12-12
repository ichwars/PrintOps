from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select

from backend.app.models.spoolman_slot_assignment import SpoolmanSlotAssignment
from backend.app.services.spoolman import SpoolmanClient
from backend.tests.integration.test_spoolman_ams_sync_broadcast import _enable_spoolman, _run_ams_change
from backend.tests.integration.test_spoolman_slot_sync_writes import PATHS

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

TRAY = {
    "id": 0,
    "tray_type": "PLA",
    "tray_color": "042F56FF",
    "tray_sub_brands": "PLA Matte",
    "tag_uid": "7757EF0100000100",
    "tray_uuid": "EB335968299543078925C71D83DA3864",
    "tray_info_idx": "GFA01",
}
AMS = [{"id": 0, "tray": [TRAY]}]


async def _configure(http, db, printer_factory, enabled):
    await _enable_spoolman(db)
    printer = await printer_factory()
    value = "true" if enabled else "false"
    result = await http.put("/api/v1/settings/spoolman", json={"auto_add_unknown_rfid": value})
    assert result.status_code == 200 and result.json()["auto_add_unknown_rfid"] == value
    readback = await http.get("/api/v1/settings/spoolman")
    assert readback.status_code == 200 and readback.json()["auto_add_unknown_rfid"] == value
    return printer.id


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("enabled,known", [(False, False), (False, True), (True, False)])
async def test_manual_sync_uses_persisted_rfid_setting(async_client, db_session, printer_factory, path, enabled, known):
    printer_id = await _configure(async_client, db_session, printer_factory, enabled)
    spool = {"id": 81, "extra": {"bambu_tray_uuid": TRAY["tray_uuid"]}}
    sm = SpoolmanClient("http://spoolman.invalid:7912")
    state = SimpleNamespace(connected=True, state="IDLE", raw_data={"ams": AMS})
    with (
        patch.object(sm, "health_check", AsyncMock(return_value=True)),
        patch.object(sm, "get_spools", AsyncMock(return_value=[spool] if known else [])),
        patch.object(sm, "_find_or_create_filament", AsyncMock(return_value={"id": 31})) as filament,
        patch.object(sm, "create_spool", AsyncMock(return_value=spool)) as create,
        patch.object(sm, "update_spool", AsyncMock(return_value=spool)) as update,
        patch.object(sm, "_fill_missing_tray_preset", AsyncMock()),
        patch("backend.app.services.filament_profile_defaults.apply_product_defaults", AsyncMock()),
        patch("backend.app.api.routes.spoolman.get_spoolman_client", AsyncMock(return_value=sm)),
        patch("backend.app.api.routes.spoolman.printer_manager") as manager,
        patch("backend.app.services.spoolman_slot_sync.ws_manager") as websocket,
        patch("backend.app.services.slot_preset_writer.upsert_slot_preset_for_spoolman_spool", AsyncMock()),
    ):
        websocket.broadcast = AsyncMock()
        manager.get_status.return_value = state
        manager.get_all_statuses.return_value = {printer_id: state}
        response = await async_client.post(path.format(printer_id=printer_id))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["success"], result
    assert result["synced_count"] == int(enabled or known), result
    assert result["skipped_count"] == int(not (enabled or known)), result
    assert result["errors"] == []
    if not enabled and not known:
        assert result["skipped"][0]["reason"] == "Auto-add disabled; add to inventory manually"
    assert create.await_count == int(enabled and not known)
    assert filament.await_count == int(enabled and not known)
    assert update.await_count == int(known)


async def test_automatic_mqtt_sync_prompts_without_creating(async_client, db_session, printer_factory):
    printer_id = await _configure(async_client, db_session, printer_factory, False)
    sm = SpoolmanClient("http://spoolman.invalid:7912")
    with (
        patch.object(sm, "create_spool", AsyncMock()) as create,
        patch.object(sm, "_find_or_create_filament", AsyncMock()) as filament,
        patch("backend.app.main._broadcast_unknown_tag", AsyncMock()) as prompt,
    ):
        await _run_ams_change(
            printer_id,
            AMS,
            parsed={(0, 0): sm.parse_ams_tray(0, TRAY)},
            sync=AsyncMock(wraps=sm.sync_ams_tray),
        )
    create.assert_not_awaited()
    filament.assert_not_awaited()
    prompt.assert_awaited_once()
    assert prompt.await_args.kwargs["tray_uuid"] == TRAY["tray_uuid"]
    assert (await db_session.scalars(select(SpoolmanSlotAssignment))).first() is None
