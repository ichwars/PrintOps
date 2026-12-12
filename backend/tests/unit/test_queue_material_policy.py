import time
import zipfile
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from backend.app.models.group import Group
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.user import User
from backend.tests.unit.test_preheat_external_print_race import external_print  # noqa: F401


@pytest.mark.parametrize(
    ("allowlist", "tray_type", "change", "hold", "uploaded"),
    [
        (None, "", None, None, True),
        (["ASA"], "ASA", None, None, True),
        (["ASA"], "PA", None, "material_policy_restricted", False),
        (["ASA"], "", None, "material_policy_unverified", False),
        ([], "ASA", None, "material_policy_restricted", False),
        (["ASA"], "ASA", "no_plate", "material_policy_unverified", False),
        (["ASA"], "ASA", "additional_map", "material_policy_restricted", False),
        (["ASA"], "ASA", "external", None, True),
        (["ASA"], "ASA", "external_unconfirmed", "material_policy_unverified", False),
        (["ASA"], "ASA", "no_presence_bit", "material_policy_unverified", False),
        (["ASA"], "ASA", "expired", "material_policy_unverified", False),
        (["ASA"], "ASA", "feed", "material_policy_restricted", True),
        (["ASA"], "ASA", "partial", "material_policy_unverified", True),
        (["ASA"], "ASA", "reconnect", "material_policy_unverified", True),
        (None, "ASA", "groups", "material_policy_restricted", True),
    ],
)
async def test_managed_start_checks_job_account_and_feeds_before_upload_and_start(
    external_print, monkeypatch, tmp_path, allowlist, tray_type, change, hold, uploaded
):
    context = external_print
    if change != "no_plate":
        with zipfile.ZipFile(tmp_path / "queue.3mf", "a") as fixture:
            fixture.writestr("Metadata/plate_1.gcode", "G90\n")
    async with context.factory() as db:
        group = Group(name="Synthetic material scope", filament_type_allowlist=allowlist)
        user = User(username="fixture-owner", groups=[group])
        item = await db.get(PrintQueueItem, context.item_id)
        item.created_by = user
        item.ams_mapping = "[0, 1]" if change == "additional_map" else "[0]"
        if change in {"external", "external_unconfirmed"}:
            item.ams_mapping = None
            item.use_ams = False
        item.skip_filament_check = True
        item.preheat_override = "off"
        await db.commit()

    state = context.client.state
    trays = [{"id": "0", "tray_type": tray_type}]
    if change == "additional_map":
        trays.append({"id": "1", "tray_type": "PA"})
    ams_frame = {"ams": [{"id": "0", "tray": trays}]}
    if change != "no_presence_bit":
        ams_frame["tray_exist_bits"] = "3" if len(trays) > 1 else "1"
    context.client._handle_ams_data(ams_frame)
    if change in {"external", "external_unconfirmed"}:
        external = {"id": "254", "tray_type": "ASA"}
        if change == "external":
            external["exists"] = True
        state.raw_data = {"ams": [], "vt_tray": [external]}
        state.material_feed_evidence.observe_external(state.raw_data, state.connection_generation)
    if change == "expired":
        state.material_feed_evidence.ams = replace(state.material_feed_evidence.ams, at=time.monotonic() - 61)
    monkeypatch.setattr(
        "backend.app.services.print_scheduler.printer_manager.get_model", lambda _: "X1C", raising=False
    )
    monkeypatch.setattr("backend.app.services.print_scheduler.delete_file_async", AsyncMock())
    monkeypatch.setattr("backend.app.services.print_scheduler.ws_manager.send_queue_item_failed", AsyncMock())
    original_upload = context.scheduler._upload_print_file

    async def upload(db, *args):
        if change == "feed":
            context.client._handle_ams_data(
                {"tray_exist_bits": "1", "ams": [{"id": "0", "tray": [{"id": "0", "tray_type": "PA"}]}]}
            )
        if change == "partial":
            context.client._handle_ams_data(
                {"tray_exist_bits": "1", "ams": [{"id": "0", "tray": [{"id": "0", "remain": 90}]}]}
            )
            assert state.raw_data["ams"][0]["tray"][0]["tray_type"] == "ASA"
        if change == "reconnect":
            state.connection_generation += 1
            assert state.raw_data["ams"][0]["tray"][0]["tray_type"] == "ASA"
        if change == "groups":
            group = await db.scalar(select(Group).where(Group.name == "Synthetic material scope"))
            group.filament_type_allowlist = []
            await db.commit()
        return await original_upload(db, *args)

    context.scheduler._upload_print_file = upload
    async with context.factory() as db:
        item = await db.get(PrintQueueItem, context.item_id)
        await context.scheduler._dispatch_with_claim(db, item)

    assert original_upload.await_count == int(uploaded)
    assert bool(
        [packet for packet in context.published if packet.get("print", {}).get("command") == "project_file"]
    ) == (hold is None)
    if hold:
        async with context.factory() as db:
            item = await db.get(PrintQueueItem, context.item_id)
            assert item.status == "pending"
            assert item.waiting_reason == hold
            assert item.dispatching_at is None


async def test_group_scope_uses_only_explicit_grants_from_active_groups(db_session):
    from backend.app.services.queue_material_policy import material_allowlist

    unrestricted = Group(name="Fixture unrestricted")
    plastics = Group(name="Fixture plastics", filament_type_allowlist=["PLA"])
    composites = Group(name="Fixture composites", filament_type_allowlist=["PETG-CF"])
    deny_all = Group(name="Fixture deny all", filament_type_allowlist=[])
    member = User(username="fixture-member", groups=[unrestricted, plastics, composites, deny_all])
    db_session.add(member)
    await db_session.commit()
    assert await material_allowlist(db_session, member.id) == {"PLA", "PETG-CF"}
    plastics.filament_type_allowlist = None
    composites.filament_type_allowlist = None
    await db_session.commit()
    assert await material_allowlist(db_session, member.id) == set()
    deny_all.filament_type_allowlist = None
    await db_session.commit()
    assert await material_allowlist(db_session, member.id) is None
