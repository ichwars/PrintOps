"""Persistent per-printer plate-clear overrides."""

import pytest


@pytest.mark.asyncio
@pytest.mark.integration
async def test_plate_clear_override_persists_and_can_inherit(async_client, printer_factory, monkeypatch):
    from backend.app.services import plate_clear

    monkeypatch.setattr(plate_clear, "_overrides", {})
    printer = await printer_factory(name="A1 JoBox", model="A1")
    path = f"/api/v1/printers/{printer.id}"
    for override in (True, False, None):
        response = await async_client.patch(path, json={"require_plate_clear": override})
        assert response.status_code == 200
        body = (await async_client.get(path)).json()
        assert body["require_plate_clear"] is override
        for requirement in (True, False):
            assert plate_clear.applies(printer.id, requirement) == (requirement if override is None else override)
