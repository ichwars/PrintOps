"""Simulated H2C same-slot remove/reinsert, based on Bambuddy #3773/#3774."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.auth import create_access_token
from backend.app.core.permissions import Permission
from backend.app.models.group import Group
from backend.app.models.spool import Spool
from backend.app.models.spool_assignment import SpoolAssignment
from backend.app.models.spoolbuddy_device import SpoolBuddyDevice
from backend.app.models.user import User
from backend.app.services import weighed_spool_load
from backend.app.services.bambu_mqtt import BambuMQTTClient
from backend.app.services.printer_manager import printer_manager
from backend.tests.integration.test_media_tokens import _admin_token

ROOT = "/api/v1/spoolbuddy/devices/sb-469/pending-load"
pytestmark = pytest.mark.integration


@pytest.fixture
async def reservation(test_engine, db_session, printer_factory, monkeypatch):
    printer = await printer_factory(model="H2C")
    spool = Spool(
        material="PETG",
        brand="SUNLU",
        color_name="Black",
        label_weight=1000,
        last_weighed_at=datetime.now(timezone.utc),
        last_scale_weight=750,
        weight_locked=True,
    )
    db_session.add(spool)
    db_session.add(
        SpoolBuddyDevice(
            device_id="sb-469",
            hostname="test-sb",
            ip_address="192.0.2.31",
            last_seen=datetime.now(timezone.utc),
        )
    )
    await db_session.commit()
    mqtt = BambuMQTTClient("127.0.0.1", "TEST-H2C", "test", model="O1C2")
    mqtt._client = MagicMock()
    mqtt.state.state = "IDLE"
    mqtt.state.connected = True
    monkeypatch.setattr(printer_manager, "get_status", lambda pid: mqtt.state if pid == printer.id else None)
    apply_preset = AsyncMock(return_value=True)
    monkeypatch.setattr("backend.app.api.routes.inventory.apply_spool_to_slot_via_mqtt", apply_preset)
    service = weighed_spool_load.WeighedSpoolLoads()
    sessions = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(weighed_spool_load, "async_session", sessions)
    monkeypatch.setattr("backend.app.api.routes.spoolbuddy_load.weighed_spool_loads", service)
    monkeypatch.setattr(weighed_spool_load, "SETTLE_SECONDS", 0.01)
    yield printer.id, spool.id, mqtt, service, apply_preset
    for load in service.loads.values():
        service.cancel(load)
        if load.task is not None:
            await load.task


def _report(mqtt, *, missing=(), phase=11, tagged=False, live=True):
    # The source capture has two AMS 2 Pro and an AMS HT. Tray 1.2 is bit 6.
    mask = 0x100FF
    for bit in missing:
        mask &= ~(1 << bit)
    units = []
    for unit_id, info, count in ((0, "3", 4), (1, "3", 4), (128, "4", 1)):
        trays = []
        for slot in range(count):
            if (unit_id, slot) == (1, 2):
                if 6 in missing:
                    trays.append({"id": "2", "state": 10})
                    continue
                if phase != 11:
                    trays.append({"id": "2", "state": phase})
                    continue
            trays.append(
                {
                    "id": str(slot),
                    "state": 11,
                    "tag_uid": "00221100" if tagged and (unit_id, slot) == (1, 2) else "0000000000000000",
                    "tray_uuid": "00000000000000000000000000000000",
                    "tray_type": "PETG",
                    "tray_info_idx": "SUN22003",
                    "tray_color": "000000FF",
                }
            )
        units.append({"id": str(unit_id), "info": info, "tray": trays})
    ams = {"ams_exist_bits": "13", "tray_exist_bits": f"{mask:x}", "ams": units}
    mqtt._process_message({"print": {"command": "push_status", "ams": ams}}, live_report=live)


async def _start(async_client, printer_id, spool_id, headers=None):
    response = await async_client.post(ROOT, json={"printer_id": printer_id, "spool_id": spool_id}, headers=headers)
    assert response.status_code == 200, response.text
    return f"{ROOT}/{response.json()['id']}"


async def _status(async_client, url, expected):
    for _ in range(60):
        response = await async_client.get(url)
        assert response.status_code == 200
        if response.json()["status"] == expected:
            return response.json()
        await asyncio.sleep(0.025)
    pytest.fail(f"{expected}: last status {response.json()}")


async def test_full_rack_same_slot_uses_normal_preset_after_settling(async_client, db_session, reservation):
    printer_id, spool_id, mqtt, _, apply_preset = reservation
    url = await _start(async_client, printer_id, spool_id)
    _report(mqtt, live=False)
    await _status(async_client, url, "waiting")
    _report(mqtt)
    await _status(async_client, url, "armed")
    _report(mqtt)
    await _status(async_client, url, "armed")
    _report(mqtt, missing=(6,))
    _report(mqtt, phase=1)
    _report(mqtt, phase=17)
    _report(mqtt, phase=21)
    _report(mqtt, phase=5)
    pending = await _status(async_client, url, "settling")
    assert (pending["ams_id"], pending["tray_id"]) == (1, 2)
    apply_preset.assert_not_awaited()
    _report(mqtt)
    ready = await _status(async_client, url, "assigned")
    assert ready["configured"] is True
    assignment = await db_session.scalar(select(SpoolAssignment).where(SpoolAssignment.spool_id == spool_id))
    assert assignment is not None and (assignment.ams_id, assignment.tray_id) == (1, 2)
    apply_preset.assert_awaited_once()
    assert apply_preset.call_args.kwargs["current_tray_info_idx"] == "SUN22003"
    assert apply_preset.call_args.kwargs["spool"].id == spool_id


async def test_committed_assignment_is_reported_when_the_followup_fails(
    async_client, db_session, reservation, monkeypatch
):
    printer_id, spool_id, mqtt, _, apply_preset = reservation
    monkeypatch.setattr(
        "backend.app.api.routes.inventory.announce_freed_slots",
        AsyncMock(side_effect=RuntimeError("simulated failure after commit")),
    )
    url = await _start(async_client, printer_id, spool_id)
    _report(mqtt)
    await _status(async_client, url, "armed")
    _report(mqtt, missing=(6,))
    _report(mqtt)
    receipt = await _status(async_client, url, "assigned")
    assert receipt["configured"] is False
    assert (await async_client.delete(url)).json()["status"] == "assigned"
    assert await db_session.scalar(select(SpoolAssignment.id).where(SpoolAssignment.spool_id == spool_id)) is not None
    apply_preset.assert_awaited_once()


@pytest.mark.parametrize("event", ["rfid", "two_slots", "reconnect", "cancel", "drying", "occupied"])
async def test_competing_or_unsupported_insertions_leave_assignments_unchanged(
    async_client, db_session, reservation, event
):
    printer_id, spool_id, mqtt, _, apply_preset = reservation
    url = await _start(async_client, printer_id, spool_id)
    _report(mqtt)
    await _status(async_client, url, "armed")
    _report(mqtt, missing=(6, 7) if event == "two_slots" else (6,))
    expected = "failed"
    if event == "cancel":
        assert (await async_client.delete(url)).json()["status"] == "cancelled"
        expected = "cancelled"
    elif event == "reconnect":
        mqtt.state.connection_generation += 1
    elif event == "drying":
        mqtt.state.raw_data["ams"][0]["dry_time"] = 20
    elif event == "occupied":
        other = Spool(material="PLA", label_weight=1000)
        db_session.add(other)
        await db_session.flush()
        db_session.add(SpoolAssignment(spool_id=other.id, printer_id=printer_id, ams_id=1, tray_id=2))
        await db_session.commit()
    _report(mqtt, tagged=event == "rfid")
    await _status(async_client, url, expected)
    apply_preset.assert_not_awaited()
    assert await db_session.scalar(select(SpoolAssignment).where(SpoolAssignment.spool_id == spool_id)) is None


async def test_printer_scope_and_reservation_owner_are_enforced(async_client, db_session, reservation):
    printer_id, spool_id, _, _, _ = reservation
    admin = {"Authorization": f"Bearer {await _admin_token(async_client, 'spoolbuddy_469_admin')}"}
    restricted = User(
        username="spoolbuddy_469_restricted",
        allowed_printer_ids=[],
        groups=[Group(name="SpoolBuddy scoped", permissions=[Permission.INVENTORY_UPDATE.value])],
    )
    db_session.add(restricted)
    await db_session.commit()
    headers = {"Authorization": f"Bearer {create_access_token({'sub': restricted.username})}"}
    body = {"printer_id": printer_id, "spool_id": spool_id}
    assert (await async_client.post(ROOT, json=body)).status_code == 401
    assert (await async_client.post(ROOT, json=body, headers=headers)).status_code == 404
    url = await _start(async_client, printer_id, spool_id, admin)
    assert (await async_client.delete(url, headers=headers)).status_code == 404
    assert (await async_client.post(ROOT, json=body, headers=admin)).status_code == 409


async def test_expired_reservation_ignores_later_insertions(async_client, reservation, monkeypatch):
    printer_id, spool_id, mqtt, _, apply_preset = reservation
    monkeypatch.setattr(weighed_spool_load, "WAIT_SECONDS", 0.02)
    url = await _start(async_client, printer_id, spool_id)
    await _status(async_client, url, "expired")
    _report(mqtt, missing=(6,))
    _report(mqtt)
    apply_preset.assert_not_awaited()
