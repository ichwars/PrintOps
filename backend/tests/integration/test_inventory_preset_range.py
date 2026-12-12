from unittest.mock import AsyncMock

import pytest

from backend.app.api.routes import inventory_preset_range
from backend.app.core.permissions import Permission
from backend.app.models.local_preset import LocalPreset
from backend.app.services.bambu_cloud import BambuCloudError
from backend.tests.integration.test_media_tokens import _admin_token, _make_user

PATH = "/api/v1/inventory/preset-nozzle-range"
EMPTY = {"nozzle_temp_min": None, "nozzle_temp_max": None}
RANGE = {"nozzle_temp_min": 195, "nozzle_temp_max": 235}
CONTENT = {"nozzle_temperature_range_low": ["195"], "nozzle_temperature_range_high": ["235"]}


@pytest.mark.parametrize(
    "preset_type, minimum, maximum, expected",
    [
        ("filament", 195, 235, RANGE),
        ("filament", 220, 220, EMPTY),
        ("process", 195, 235, EMPTY),
    ],
)
async def test_local_preset_range(async_client, db_session, preset_type, minimum, maximum, expected):
    preset = LocalPreset(
        name="Fixture", preset_type=preset_type, setting="{}", nozzle_temp_min=minimum, nozzle_temp_max=maximum
    )
    db_session.add(preset)
    await db_session.commit()
    response = await async_client.get(PATH, params={"slicer_filament": str(preset.id)})
    assert response.status_code == 200
    assert response.json() == expected


async def test_system_alias_uses_the_canonical_base_profile(async_client, monkeypatch):
    fetch = AsyncMock(return_value=CONTENT)
    monkeypatch.setattr(inventory_preset_range, "fetch_and_cache_base_profile", fetch)
    response = await async_client.get(PATH, params={"slicer_filament": "GFSA00"})
    assert response.status_code == 200
    assert response.json() == RANGE
    assert fetch.await_args.args[:2] == ("Bambu PLA Basic @base", "filament")


async def test_cloud_lookup_requires_own_cloud_permission(async_client, monkeypatch):
    cloud = AsyncMock()
    cloud.get_setting_detail.return_value = {"setting": CONTENT}
    build = AsyncMock(return_value=cloud)
    monkeypatch.setattr(inventory_preset_range, "build_authenticated_cloud", build)

    admin = await _admin_token(async_client, "nozzle-range")
    reader, _ = await _make_user(
        async_client,
        admin,
        username="nozzlereader",
        permissions=[Permission.INVENTORY_READ.value],
    )
    operator, operator_id = await _make_user(
        async_client,
        admin,
        username="nozzleoperator",
        permissions=[Permission.INVENTORY_READ.value, Permission.CLOUD_AUTH.value],
    )
    params = {"slicer_filament": "PFUSfixture"}
    response = await async_client.get(PATH, params=params, headers={"Authorization": f"Bearer {reader}"})
    assert response.status_code == 200
    assert response.json() == EMPTY
    build.assert_not_awaited()

    response = await async_client.get(PATH, params=params, headers={"Authorization": f"Bearer {operator}"})
    assert response.status_code == 200
    assert response.json() == RANGE
    assert build.await_args.args[1].id == operator_id
    cloud.get_setting_detail.assert_awaited_once_with("PFUSfixture")
    cloud.close.assert_awaited_once()


async def test_cloud_failure_does_not_prevent_editing_spools(async_client, monkeypatch):
    cloud = AsyncMock()
    cloud.get_setting_detail.side_effect = BambuCloudError("Fixture failure")
    monkeypatch.setattr(inventory_preset_range, "build_authenticated_cloud", AsyncMock(return_value=cloud))

    response = await async_client.get(PATH, params={"slicer_filament": "PFCNfixture"})
    assert response.status_code == 200
    assert response.json() == EMPTY
    cloud.close.assert_awaited_once()
