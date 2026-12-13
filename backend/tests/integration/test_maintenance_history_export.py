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
        },
    ]

    assert rows(await async_client.get(EXPORT, params={"printer_id": first.id})) == report[1:]
    assert rows(await async_client.get(EXPORT, params={"printer_id": inactive.id})) == []
    assert rows(await async_client.get(EXPORT, params={"printer_id": 987654})) == []
    assert (await async_client.get(EXPORT, params={"printer_id": 0})).status_code == 422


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
    await add_history(db_session, allowed, task)
    await add_history(db_session, hidden, task)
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
