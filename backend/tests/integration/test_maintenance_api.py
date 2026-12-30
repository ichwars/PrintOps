"""Integration tests for Maintenance API endpoints."""

from datetime import datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from backend.app.models.maintenance import PrinterMaintenance
from backend.app.models.print_log import RUN_OPEN
from backend.app.services.maintenance_print_counter import get_confirmed_prints
from backend.app.services.print_log import write_log_entry

START = datetime(2026, 11, 12, 12)


async def system_type(client, *, name=None, interval_type=None):
    response = await client.get("/api/v1/maintenance/types")
    assert response.status_code == 200
    return next(
        t
        for t in response.json()
        if t["is_system"]
        and (name is None or t["name"] == name)
        and (interval_type is None or t["interval_type"] == interval_type)
    )


async def overview_item(client, printer_id, item_id):
    response = await client.get(f"/api/v1/maintenance/printers/{printer_id}")
    assert response.status_code == 200
    return next(item for item in response.json()["maintenance_items"] if item["id"] == item_id)


async def finish_run(db, archive, *, when):
    fields = {"archive_id": archive.id, "printer_id": archive.printer_id, "started_at": when}
    opened = await write_log_entry(db, status=RUN_OPEN, **fields)
    await write_log_entry(db, run_id=opened.id, status="completed", completed_at=when + timedelta(minutes=5), **fields)
    await db.commit()


class TestMaintenanceTypesAPI:
    """Integration tests for /api/v1/maintenance/types endpoints."""

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_list_maintenance_types(self, async_client: AsyncClient):
        """Verify maintenance types list returns data with defaults."""
        response = await async_client.get("/api/v1/maintenance/types")
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        # Should have default system types
        assert len(data) >= 1

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_list_includes_system_types(self, async_client: AsyncClient):
        """Verify default system types are created."""
        response = await async_client.get("/api/v1/maintenance/types")
        assert response.status_code == 200
        data = response.json()
        names = [t["name"] for t in data]
        # Check for some default types
        assert "Lubricate Linear Rails" in names or len(data) > 0

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_create_custom_maintenance_type(self, async_client: AsyncClient):
        """Verify custom maintenance type can be created."""
        data = {
            "name": "Custom Test Task",
            "description": "Test description",
            "default_interval_hours": 200.0,
            "interval_type": "hours",
            "icon": "Wrench",
        }
        response = await async_client.post("/api/v1/maintenance/types", json=data)
        assert response.status_code == 200
        result = response.json()
        assert result["name"] == "Custom Test Task"
        assert result["is_system"] is False

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_create_custom_type_persists_wiki_url(self, async_client: AsyncClient):
        """#1596: pre-fix, the POST handler hard-coded every constructor field
        by name and silently dropped `wiki_url`. The schema accepted the value,
        the response echoed `null`, and the row landed without it. Pin the
        contract so the constructor doesn't drift again."""
        data = {
            "name": "Wiki URL Persistence Test",
            "default_interval_hours": 50.0,
            "interval_type": "hours",
            "wiki_url": "https://wiki.example.com/lubrication",
        }
        response = await async_client.post("/api/v1/maintenance/types", json=data)
        assert response.status_code == 200
        assert response.json()["wiki_url"] == "https://wiki.example.com/lubrication"

        # Verify it persists through a separate GET round-trip — the POST
        # response could have echoed the request body without committing.
        list_response = await async_client.get("/api/v1/maintenance/types")
        assert list_response.status_code == 200
        matching = [t for t in list_response.json() if t["name"] == data["name"]]
        assert len(matching) == 1
        assert matching[0]["wiki_url"] == "https://wiki.example.com/lubrication"

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_update_maintenance_type(self, async_client: AsyncClient):
        """Verify maintenance type can be updated."""
        # First create a custom type
        create_data = {
            "name": "Update Test",
            "description": "Original",
            "default_interval_hours": 100.0,
        }
        create_response = await async_client.post("/api/v1/maintenance/types", json=create_data)
        assert create_response.status_code == 200
        type_id = create_response.json()["id"]

        # Update it
        update_data = {"description": "Updated description"}
        response = await async_client.patch(f"/api/v1/maintenance/types/{type_id}", json=update_data)
        assert response.status_code == 200
        assert response.json()["description"] == "Updated description"

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_delete_custom_maintenance_type(self, async_client: AsyncClient):
        """Verify custom maintenance type can be deleted."""
        # Create a custom type
        create_data = {
            "name": "Delete Test",
            "description": "To be deleted",
            "default_interval_hours": 50.0,
        }
        create_response = await async_client.post("/api/v1/maintenance/types", json=create_data)
        type_id = create_response.json()["id"]

        # Delete it
        response = await async_client.delete(f"/api/v1/maintenance/types/{type_id}")
        assert response.status_code == 200


class TestSystemMaintenanceTypeProtection:
    """Built-in types keep their identity, custom types stay editable (#730)."""

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_system_type_name_and_description_are_read_only(self, async_client: AsyncClient):
        """Renaming or redescribing a built-in type is rejected and changes nothing."""
        maint_type = await system_type(async_client)
        url = f"/api/v1/maintenance/types/{maint_type['id']}"

        renamed = await async_client.patch(url, json={"name": maint_type["name"] + " renamed"})
        assert renamed.status_code == 400, renamed.text

        redescribed = await async_client.patch(url, json={"description": "changed description"})
        assert redescribed.status_code == 400, redescribed.text

        after = await async_client.get("/api/v1/maintenance/types")
        assert after.status_code == 200
        stored = next(t for t in after.json() if t["id"] == maint_type["id"])
        assert (stored["name"], stored["description"]) == (maint_type["name"], maint_type["description"])

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_rejected_rename_keeps_item_and_history(self, async_client, printer_factory, db_session):
        """A rejected rename must not let ensure_default_types drop type, item and history."""
        printer = await printer_factory(name="Rename Guard Printer")
        item = next(
            item
            for item in (await async_client.get(f"/api/v1/maintenance/printers/{printer.id}")).json()[
                "maintenance_items"
            ]
            if item["maintenance_type_is_system"]
        )

        performed = await async_client.post(f"/api/v1/maintenance/items/{item['id']}/perform", json={"notes": "done"})
        assert performed.status_code == 200, performed.text
        item_before = await overview_item(async_client, printer.id, item["id"])
        history_before = (await async_client.get(f"/api/v1/maintenance/items/{item['id']}/history")).json()
        assert len(history_before) == 1

        renamed = await async_client.patch(
            f"/api/v1/maintenance/types/{item['maintenance_type_id']}",
            json={"name": item["maintenance_type_name"] + " renamed"},
        )
        assert renamed.status_code == 400, renamed.text

        # GET /maintenance/types runs ensure_default_types, which used to delete
        # a renamed system type and recreate it under a new id.
        types = await async_client.get("/api/v1/maintenance/types")
        assert types.status_code == 200
        assert item["maintenance_type_id"] in [t["id"] for t in types.json()]

        item_after = await overview_item(async_client, printer.id, item["id"])
        assert item_after["last_performed_at"] == item_before["last_performed_at"]
        history_after = (await async_client.get(f"/api/v1/maintenance/items/{item['id']}/history")).json()
        assert [h["id"] for h in history_after] == [h["id"] for h in history_before]
        assert history_after[0]["task_name_at_reset"] == item["maintenance_type_name"]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_combined_rename_and_prints_switch_is_rejected(
        self, async_client, printer_factory, archive_factory, db_session
    ):
        """The rejected request keeps the hours interval and does not seed last_performed_prints."""
        printer = await printer_factory(name="Prints Guard Printer")
        archive = await archive_factory(printer.id, with_run=False)
        await finish_run(db_session, archive, when=START)
        await finish_run(db_session, archive, when=START + timedelta(hours=1))
        assert await get_confirmed_prints(db_session, printer.id) == 2

        maint_type = await system_type(async_client, name="Check Belt Tension", interval_type="hours")
        item = next(
            item
            for item in (await async_client.get(f"/api/v1/maintenance/printers/{printer.id}")).json()[
                "maintenance_items"
            ]
            if item["maintenance_type_id"] == maint_type["id"]
        )
        row = await db_session.scalar(select(PrinterMaintenance).where(PrinterMaintenance.id == item["id"]))
        assert row.last_performed_prints == 0

        response = await async_client.patch(
            f"/api/v1/maintenance/types/{maint_type['id']}",
            json={"name": "Renamed Built-In", "interval_type": "prints"},
        )
        assert response.status_code == 400, response.text

        types = await async_client.get("/api/v1/maintenance/types")
        assert next(t for t in types.json() if t["id"] == maint_type["id"])["interval_type"] == "hours"
        await db_session.refresh(row)
        assert row.last_performed_prints == 0
        assert (await overview_item(async_client, printer.id, item["id"]))["interval_type"] == "hours"

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_interval_change_with_unchanged_name_is_allowed(self, async_client: AsyncClient):
        """Sending the unchanged name along with an interval change is accepted."""
        maint_type = await system_type(async_client)
        response = await async_client.patch(
            f"/api/v1/maintenance/types/{maint_type['id']}",
            json={
                "name": maint_type["name"],
                "description": maint_type["description"],
                "default_interval_hours": 77.0,
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["default_interval_hours"] == 77.0
        assert response.json()["name"] == maint_type["name"]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_custom_type_can_be_renamed(self, async_client: AsyncClient):
        """Custom types keep their editable name."""
        created = await async_client.post(
            "/api/v1/maintenance/types", json={"name": "Rename Me", "default_interval_hours": 10.0}
        )
        assert created.status_code == 200
        type_id = created.json()["id"]

        renamed = await async_client.patch(f"/api/v1/maintenance/types/{type_id}", json={"name": "Renamed Custom"})
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["name"] == "Renamed Custom"

        listed = await async_client.get("/api/v1/maintenance/types")
        assert "Renamed Custom" in [t["name"] for t in listed.json()]


class TestPrinterMaintenanceAPI:
    """Integration tests for /api/v1/maintenance/printers endpoints."""

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_get_printer_maintenance_not_found(self, async_client: AsyncClient):
        """Verify 404 for non-existent printer."""
        response = await async_client.get("/api/v1/maintenance/printers/9999")
        assert response.status_code == 404

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_get_printer_maintenance(self, async_client: AsyncClient, printer_factory, db_session):
        """Verify maintenance overview for a printer."""
        printer = await printer_factory(name="Maintenance Test Printer")
        response = await async_client.get(f"/api/v1/maintenance/printers/{printer.id}")
        assert response.status_code == 200
        data = response.json()
        assert data["printer_id"] == printer.id
        assert data["printer_name"] == "Maintenance Test Printer"
        assert data["maintenance_items"]
        assert all(item["maintenance_type_is_system"] for item in data["maintenance_items"])
        assert "total_print_hours" in data

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_get_all_maintenance_overview(self, async_client: AsyncClient, printer_factory, db_session):
        """Verify overview endpoint returns all printers."""
        await printer_factory(name="Overview Printer 1")
        await printer_factory(name="Overview Printer 2")
        response = await async_client.get("/api/v1/maintenance/overview")
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_get_maintenance_summary(self, async_client: AsyncClient):
        """Verify summary endpoint returns counts."""
        response = await async_client.get("/api/v1/maintenance/summary")
        assert response.status_code == 200
        data = response.json()
        assert "total_due" in data
        assert "total_warning" in data
        assert "printers_with_issues" in data


class TestMaintenanceItemsAPI:
    """Integration tests for /api/v1/maintenance/items endpoints."""

    @pytest.fixture
    async def maintenance_item(self, async_client: AsyncClient, printer_factory, db_session):
        """Create a maintenance item for testing."""
        printer = await printer_factory(name="Item Test Printer")
        # Get the printer's maintenance overview to create items
        response = await async_client.get(f"/api/v1/maintenance/printers/{printer.id}")
        assert response.status_code == 200
        data = response.json()
        # Return the first maintenance item
        if data["maintenance_items"]:
            return data["maintenance_items"][0]
        return None

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_update_maintenance_item(self, async_client: AsyncClient, maintenance_item):
        """Verify maintenance item can be updated."""
        if not maintenance_item:
            pytest.skip("No maintenance items available")

        item_id = maintenance_item["id"]
        response = await async_client.patch(
            f"/api/v1/maintenance/items/{item_id}", json={"custom_interval_hours": 150.0}
        )
        assert response.status_code == 200

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_disable_maintenance_item(self, async_client: AsyncClient, maintenance_item):
        """Verify maintenance item can be disabled."""
        if not maintenance_item:
            pytest.skip("No maintenance items available")

        item_id = maintenance_item["id"]
        response = await async_client.patch(f"/api/v1/maintenance/items/{item_id}", json={"enabled": False})
        assert response.status_code == 200
        assert response.json()["enabled"] is False

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_perform_maintenance(self, async_client: AsyncClient, maintenance_item):
        """Verify maintenance can be marked as performed."""
        if not maintenance_item:
            pytest.skip("No maintenance items available")

        item_id = maintenance_item["id"]
        response = await async_client.post(
            f"/api/v1/maintenance/items/{item_id}/perform", json={"notes": "Test maintenance performed"}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["last_performed_at"] is not None
        assert data["maintenance_type_is_system"] == maintenance_item["maintenance_type_is_system"]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_performed_maintenance_keeps_the_custom_calendar_interval(self, async_client, maintenance_item):
        item_id = maintenance_item["id"]
        override = await async_client.patch(
            f"/api/v1/maintenance/items/{item_id}",
            json={"custom_interval_hours": 12, "custom_interval_type": "days"},
        )
        assert override.status_code == 200, override.text
        response = await async_client.post(f"/api/v1/maintenance/items/{item_id}/perform", json={})
        assert response.status_code == 200, response.text
        assert response.json()["interval_type"] == "days"
        assert response.json()["days_until_due"] == 12
        assert response.json()["hours_until_due"] == 0

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_get_maintenance_history(self, async_client: AsyncClient, maintenance_item):
        """Verify maintenance history can be retrieved."""
        if not maintenance_item:
            pytest.skip("No maintenance items available")

        item_id = maintenance_item["id"]
        # First perform maintenance to create history
        await async_client.post(f"/api/v1/maintenance/items/{item_id}/perform", json={"notes": "History test"})

        response = await async_client.get(f"/api/v1/maintenance/items/{item_id}/history")
        assert response.status_code == 200
        history = response.json()
        assert isinstance(history, list)

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_update_maintenance_item_not_found(self, async_client: AsyncClient):
        """Verify 404 for non-existent maintenance item."""
        response = await async_client.patch("/api/v1/maintenance/items/9999", json={"enabled": False})
        assert response.status_code == 404


class TestPrinterHoursAPI:
    """Integration tests for /api/v1/maintenance/printers/{id}/hours endpoint."""

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_set_printer_hours(self, async_client: AsyncClient, printer_factory, db_session):
        """Verify printer hours can be set."""
        printer = await printer_factory(name="Hours Test Printer")
        response = await async_client.patch(
            f"/api/v1/maintenance/printers/{printer.id}/hours", params={"total_hours": 500.0}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["total_hours"] == 500.0

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_set_printer_hours_not_found(self, async_client: AsyncClient):
        """Verify 404 for non-existent printer."""
        response = await async_client.patch("/api/v1/maintenance/printers/9999/hours", params={"total_hours": 100.0})
        assert response.status_code == 404
