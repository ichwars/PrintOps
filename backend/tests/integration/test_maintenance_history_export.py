"""Fleet maintenance exports use visible, persisted reset records."""

import csv
from datetime import datetime, timedelta
from io import StringIO

import pytest

from backend.app.core.auth import create_access_token, generate_api_key
from backend.app.core.permissions import Permission
from backend.app.models.api_key import APIKey
from backend.app.models.group import Group
from backend.app.models.maintenance import MaintenanceHistory, MaintenanceType, PrinterMaintenance
from backend.app.models.settings import Settings
from backend.app.models.user import User

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
EXPORT = "/api/v1/maintenance/history/export"


async def add_history(db, printer, task, *, when=datetime(2025, 1, 2, 3, 4), notes=None):
    item = PrinterMaintenance(printer_id=printer.id, maintenance_type_id=task.id)
    db.add(item)
    await db.flush()
    entry = MaintenanceHistory(
        printer_maintenance_id=item.id, performed_at=when, hours_at_maintenance=12.5, notes=notes
    )
    db.add(entry)
    await db.flush()
    return entry


def rows(response):
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == 'attachment; filename="maintenance-history.csv"'
    assert response.headers["cache-control"] == "no-store"
    assert response.content.startswith(b"\xef\xbb\xbf")
    return list(csv.DictReader(StringIO(response.content.decode("utf-8-sig"))))


async def test_fleet_csv_only_contains_retained_visible_resets(async_client, db_session, printer_factory):
    first = await printer_factory(name="H2C Prüfstand", model="H2C")
    second = await printer_factory(name="\t=Test name")
    inactive = await printer_factory(name="Inactive", is_active=False)
    task = MaintenanceType(name=" +Inspection")
    hidden = MaintenanceType(name="Deleted system task", is_deleted=True, is_system=True)
    other_model = MaintenanceType(name="Clean Carbon Rods", is_system=True)
    db_session.add_all([task, hidden, other_model])
    await db_session.flush()
    earlier = await add_history(db_session, first, task, notes='=Test,"quoted"\nsecond line')
    latest = await add_history(db_session, second, task, when=datetime(2025, 2, 3, 4, 5))
    await add_history(db_session, inactive, task)
    await add_history(db_session, first, hidden)
    await add_history(db_session, first, other_model)
    await db_session.commit()

    report = rows(await async_client.get(EXPORT))
    assert report == [
        {
            "history_id": str(latest.id),
            "printer_id": str(second.id),
            "printer_name": "'\t=Test name",
            "maintenance_item_id": str(latest.printer_maintenance_id),
            "maintenance_type_id": str(task.id),
            "maintenance_type_name": "' +Inspection",
            "performed_at_utc": "2025-02-03T04:05:00Z",
            "print_hours": "12.5",
            "notes": "",
            "performed_by": "",
        },
        {
            "history_id": str(earlier.id),
            "printer_id": str(first.id),
            "printer_name": "H2C Prüfstand",
            "maintenance_item_id": str(earlier.printer_maintenance_id),
            "maintenance_type_id": str(task.id),
            "maintenance_type_name": "' +Inspection",
            "performed_at_utc": "2025-01-02T03:04:00Z",
            "print_hours": "12.5",
            "notes": '\'=Test,"quoted"\nsecond line',
            "performed_by": "",
        },
    ]

    assert rows(await async_client.get(EXPORT, params={"printer_id": first.id})) == report[1:]
    assert rows(await async_client.get(EXPORT, params={"printer_id": inactive.id})) == []
    assert rows(await async_client.get(EXPORT, params={"printer_id": 987654})) == []
    assert (await async_client.get(EXPORT, params={"printer_id": 0})).status_code == 422
    history = await async_client.get("/api/v1/maintenance/history", params={"printer_id": first.id})
    assert history.status_code == 200
    [entry] = history.json()
    assert entry["id"] == earlier.id
    assert entry["printer_name"] == "H2C Prüfstand"
    assert entry["maintenance_type_name"] == " +Inspection"
    assert entry["maintenance_type_is_system"] is False


async def test_fleet_csv_restricts_credentials_and_printer_scope(async_client, db_session, printer_factory):
    allowed = await printer_factory(name="Visible")
    hidden = await printer_factory(name="Private fixture")
    task = MaintenanceType(name="Review history")
    reader_group = Group(name="maintenance-reader-test", permissions=[Permission.MAINTENANCE_READ.value])
    reader = User(username="reader", password_hash="unused", allowed_printer_ids=[allowed.id])
    no_printers = User(username="reader-no-printers", password_hash="unused", allowed_printer_ids=[])
    outsider = User(username="outsider", password_hash="unused")
    reader.groups.append(reader_group)
    no_printers.groups.append(reader_group)
    key, key_hash, key_prefix = generate_api_key()
    api_key = APIKey(name="Reader", key_hash=key_hash, key_prefix=key_prefix, printer_ids=[allowed.id])
    db_session.add_all(
        [task, reader_group, reader, no_printers, outsider, api_key, Settings(key="auth_enabled", value="true")]
    )
    await db_session.flush()
    visible_history = await add_history(db_session, allowed, task)
    private_history = await add_history(db_session, hidden, task)
    await db_session.commit()

    def bearer(user, expiry=None):
        token = create_access_token({"sub": user.username}, expires_delta=expiry)
        return {"Authorization": f"Bearer {token}"}

    for headers, status in (
        ({}, 401),
        ({"Authorization": "Bearer invalid-fixture"}, 401),
        (bearer(reader, timedelta(seconds=-1)), 401),
        (bearer(outsider), 403),
    ):
        response = await async_client.get(EXPORT, headers=headers)
        assert response.status_code == status, response.text
        assert "Private fixture" not in response.text
        assert response.headers.get("content-disposition") is None

    for headers in (bearer(reader), {"X-API-Key": key}):
        report = rows(await async_client.get(EXPORT, headers=headers))
        assert [(row["printer_id"], row["printer_name"]) for row in report] == [(str(allowed.id), "Visible")]
        assert rows(await async_client.get(EXPORT, headers=headers, params={"printer_id": allowed.id})) == report
        response = await async_client.get(EXPORT, headers=headers, params={"printer_id": hidden.id})
        assert rows(response) == []
        assert "Private fixture" not in response.text
    assert rows(await async_client.get(EXPORT, headers=bearer(no_printers))) == []
    history_route = "/api/v1/maintenance/items/{}/history"
    allowed_history = await async_client.get(
        history_route.format(visible_history.printer_maintenance_id), headers=bearer(reader)
    )
    assert [entry["id"] for entry in allowed_history.json()] == [visible_history.id]
    denied_history = await async_client.get(
        history_route.format(private_history.printer_maintenance_id), headers=bearer(reader)
    )
    assert denied_history.status_code == 200 and denied_history.json() == []
    history = await async_client.get(
        "/api/v1/maintenance/history", params={"printer_id": hidden.id}, headers=bearer(reader)
    )
    assert history.status_code == 200 and history.json() == []


async def test_user_and_names_are_recorded_at_reset(async_client, db_session, printer_factory):
    printer = await printer_factory(name="Virtual H3C before rename", model="H3C")
    task = MaintenanceType(name="Fixture maintenance before rename")
    group = Group(name="Fixture technicians", permissions=[Permission.MAINTENANCE_UPDATE.value])
    operator = User(username="@fixture-technician", groups=[group])
    db_session.add_all([task, operator, Settings(key="auth_enabled", value="true")])
    await db_session.flush()
    item = PrinterMaintenance(printer_id=printer.id, maintenance_type_id=task.id)
    db_session.add(item)
    await db_session.commit()

    url = f"/api/v1/maintenance/items/{item.id}"
    token = create_access_token({"sub": operator.username})
    reset = await async_client.post(
        url + "/perform", headers={"Authorization": f"Bearer {token}"}, json={"notes": "Synthetic reset"}
    )
    assert reset.status_code == 200, reset.text
    printer.name = "Renamed H3C"
    task.name = "Renamed fixture maintenance"
    await db_session.delete(operator)
    await db_session.commit()

    reader_group = Group(name="Fixture readers", permissions=[Permission.MAINTENANCE_READ.value])
    reader = User(username="fixture-maintenance-reader", groups=[reader_group])
    db_session.add(reader)
    await db_session.commit()
    headers = {"Authorization": f"Bearer {create_access_token({'sub': reader.username})}"}
    response = await async_client.get(url + "/history", headers=headers)
    assert response.status_code == 200
    [entry] = response.json()
    assert entry["notes"] == "Synthetic reset"
    assert entry["performed_by"] == "@fixture-technician"
    assert entry["printer_name_at_reset"] == "Virtual H3C before rename"
    assert entry["task_name_at_reset"] == "Fixture maintenance before rename"
    [row] = rows(await async_client.get(EXPORT, headers=headers, params={"printer_id": printer.id}))
    assert row["printer_name"] == entry["printer_name_at_reset"]
    assert row["maintenance_type_name"] == entry["task_name_at_reset"]
    assert row["performed_by"] == "'@fixture-technician"


async def test_printer_history_shows_latest_fifty_and_keeps_complete_csv(async_client, db_session, printer_factory):
    printer = await printer_factory(name="Virtual H3C")
    task = MaintenanceType(name="Fixture revisions")
    db_session.add(task)
    await db_session.flush()
    seed = await add_history(db_session, printer, task)
    entries = [
        MaintenanceHistory(
            printer_maintenance_id=seed.printer_maintenance_id,
            performed_at=seed.performed_at + timedelta(minutes=minute),
            notes=str(minute),
        )
        for minute in range(1, 55)
    ]
    db_session.add_all(entries)
    await db_session.commit()
    params = {"printer_id": printer.id}
    response = await async_client.get("/api/v1/maintenance/history", params=params)
    assert response.status_code == 200
    assert [entry["notes"] for entry in response.json()] == [str(minute) for minute in range(54, 4, -1)]
    assert len(rows(await async_client.get(EXPORT, params=params))) == 55
