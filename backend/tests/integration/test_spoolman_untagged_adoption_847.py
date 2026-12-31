"""The stored spool ends up in the slot, not a duplicate beside it (#847).

Reported as "new Bambu spool that already exists in Spoolman": the spool was
logged by hand while in storage, the AMS then reads its tag and PrintOps makes a
second spool — and the slot card is wrong until someone edits Spoolman's extra
fields by hand.

Driven through the real ``on_ams_change`` with the real ``SpoolmanClient``, so
the assertion covers the whole chain: no second spool, the tag lands on the
stored one, and the slot points at it.
"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select

from backend.app.models.settings import Settings
from backend.app.models.spoolman_slot_assignment import SpoolmanSlotAssignment
from backend.app.services.spoolman import SpoolmanClient

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.fixture(autouse=True)
def _fresh_prompt_dedup():
    """The unknown_tag dedup is module state; a stale entry would silence a prompt."""
    from backend.app.services import unknown_tag_prompt

    unknown_tag_prompt.last_broadcast.clear()
    yield
    unknown_tag_prompt.last_broadcast.clear()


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


def _stored_spool(**overrides) -> dict:
    """The spool the user entered by hand, still without a tag."""
    spool = {
        "id": 81,
        "archived": False,
        "remaining_weight": 900.0,
        "initial_weight": 1000.0,
        "spool_weight": 250.0,
        "extra": {},
        "filament": {
            "id": 7,
            "name": "PLA Matte",
            "material": "PLA",
            "color_hex": "042F56",
            "weight": 1000.0,
            "vendor": {"id": 1, "name": "Bambu Lab"},
        },
    }
    spool.update(overrides)
    return spool


async def _enable_spoolman(db) -> None:
    db.add(Settings(key="spoolman_enabled", value="true"))
    db.add(Settings(key="spoolman_url", value="http://spoolman.invalid:7912"))
    await db.commit()


async def _run_ams_change(printer_id: int, client: SpoolmanClient):
    """Drive ``on_ams_change`` with the given Spoolman client standing in for the server."""
    from backend.app.main import on_ams_change

    status = MagicMock()
    status.raw_data = {"ams": AMS, "vt_tray": []}
    status.gcode_state = "IDLE"
    ws = MagicMock()

    with (
        patch("backend.app.main.printer_manager") as pm_main,
        patch("backend.app.services.printer_manager.printer_manager") as pm_inv,
        patch("backend.app.main.mqtt_relay") as relay,
        patch("backend.app.main.ws_manager", ws),
        # The prompt broadcasts through its own module reference (#847).
        patch("backend.app.services.unknown_tag_prompt.ws_manager", ws),
        patch("backend.app.services.spoolman_slot_sync.ws_manager", ws),
        patch("backend.app.main.get_spoolman_client", AsyncMock(return_value=client)),
        patch("backend.app.main.refresh_synced_presets", AsyncMock()),
        patch(
            "backend.app.services.slot_preset_writer.upsert_slot_preset_for_spoolman_spool",
            AsyncMock(),
        ),
    ):
        pm_main.get_printer.return_value = MagicMock(name="X2D", serial_number="SER")
        pm_main.get_status.return_value = status
        pm_main.get_client.return_value = MagicMock()
        pm_main.get_model.return_value = "X2D"
        pm_inv.get_status.return_value = status
        pm_inv.get_client.return_value = MagicMock()
        relay.on_ams_change = AsyncMock()
        ws.send_printer_status = AsyncMock()
        ws.broadcast = AsyncMock()
        await on_ams_change(printer_id, AMS)
        return ws.broadcast


async def test_the_stored_spool_takes_the_tag_and_the_slot(async_client, db_session, printer_factory) -> None:
    printer = await printer_factory()
    await _enable_spoolman(db_session)
    stored = _stored_spool()
    tagged = _stored_spool(extra={"bambu_tag_uid": json.dumps(TRAY["tag_uid"].upper())})
    client = SpoolmanClient("http://spoolman.invalid:7912")

    with (
        patch.object(client, "health_check", AsyncMock(return_value=True)),
        patch.object(client, "get_spools", AsyncMock(return_value=[stored])),
        patch.object(client, "ensure_tag_extra_field", AsyncMock(return_value=True)),
        patch.object(client, "merge_spool_extra", AsyncMock(return_value=tagged)) as merge,
        # Covered by its own test; here it would only add a second merge call.
        patch.object(client, "_fill_missing_tray_preset", AsyncMock()),
        patch.object(client, "create_spool", AsyncMock()) as create,
        patch.object(client, "_find_or_create_filament", AsyncMock()) as filament,
    ):
        broadcast = await _run_ams_change(printer.id, client)

    create.assert_not_awaited()
    filament.assert_not_awaited()
    assert merge.await_args.args[0] == 81
    assert merge.await_args.args[1]["bambu_tray_uuid"] == json.dumps(TRAY["tray_uuid"].upper())

    assignment = (await db_session.execute(select(SpoolmanSlotAssignment))).scalars().first()
    assert assignment is not None
    assert (assignment.printer_id, assignment.ams_id, assignment.tray_id) == (printer.id, 0, 0)
    assert assignment.spoolman_spool_id == 81

    # Nothing was added, so there is nothing to announce as a new spool.
    kinds = [call.args[0]["type"] for call in broadcast.call_args_list if call.args]
    assert "unknown_tag" not in kinds
    assert "spoolman_spool_created" not in kinds


async def test_an_ambiguous_pair_still_asks_the_user(async_client, db_session, printer_factory) -> None:
    """Two identical untagged rolls: no adoption, no silent second spool either.

    With auto-add off the slot is surfaced for the dialog, which is where the
    user now picks the spool instead of retyping the tag in Spoolman.
    """
    printer = await printer_factory()
    await _enable_spoolman(db_session)
    db_session.add(Settings(key="auto_add_unknown_rfid", value="false"))
    await db_session.commit()
    spools = [_stored_spool(), _stored_spool(id=82)]
    client = SpoolmanClient("http://spoolman.invalid:7912")

    with (
        patch.object(client, "health_check", AsyncMock(return_value=True)),
        patch.object(client, "get_spools", AsyncMock(return_value=spools)),
        patch.object(client, "merge_spool_extra", AsyncMock()) as merge,
        patch.object(client, "create_spool", AsyncMock()) as create,
    ):
        broadcast = await _run_ams_change(printer.id, client)

    merge.assert_not_awaited()
    create.assert_not_awaited()
    assert (await db_session.execute(select(SpoolmanSlotAssignment))).scalars().first() is None
    prompts = [call.args[0] for call in broadcast.call_args_list if call.args and call.args[0]["type"] == "unknown_tag"]
    assert len(prompts) == 1
    # The dialog needs the tag and the mode to offer "link existing spool".
    assert prompts[0]["tray_uuid"] == TRAY["tray_uuid"]
    assert prompts[0]["spoolman_enabled"] is True
