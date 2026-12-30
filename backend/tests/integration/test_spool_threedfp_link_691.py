import pytest
from httpx import AsyncClient

from backend.app.schemas.spool import SpoolCreate, SpoolUpdate


@pytest.mark.asyncio
async def test_threedfp_filament_id_roundtrips_through_inventory_api(async_client: AsyncClient):
    created = await async_client.post(
        "/api/v1/inventory/spools",
        json={"material": "PLA", "threedfp_filament_id": 101},
    )

    assert created.status_code == 200, created.text
    spool_id = created.json()["id"]
    assert created.json()["threedfp_filament_id"] == 101

    stored = await async_client.get(f"/api/v1/inventory/spools/{spool_id}")
    assert stored.status_code == 200, stored.text
    assert stored.json()["threedfp_filament_id"] == 101

    updated = await async_client.patch(
        f"/api/v1/inventory/spools/{spool_id}",
        json={"threedfp_filament_id": 202},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["threedfp_filament_id"] == 202

    cleared = await async_client.patch(
        f"/api/v1/inventory/spools/{spool_id}",
        json={"threedfp_filament_id": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["threedfp_filament_id"] is None


@pytest.mark.parametrize("value", [0, -1])
def test_threedfp_filament_id_must_be_positive(value: int):
    with pytest.raises(ValueError):
        SpoolCreate(material="PLA", threedfp_filament_id=value)
    with pytest.raises(ValueError):
        SpoolUpdate(threedfp_filament_id=value)


@pytest.mark.parametrize("value", [2147483648, 2**40])
def test_threedfp_filament_id_must_fit_int32(value: int):
    with pytest.raises(ValueError):
        SpoolCreate(material="PLA", threedfp_filament_id=value)
    with pytest.raises(ValueError):
        SpoolUpdate(threedfp_filament_id=value)


def test_threedfp_filament_id_accepts_int32_max():
    assert SpoolCreate(material="PLA", threedfp_filament_id=2147483647).threedfp_filament_id == 2147483647
    assert SpoolUpdate(threedfp_filament_id=2147483647).threedfp_filament_id == 2147483647


def test_threedfp_filament_id_patch_distinguishes_unset_from_null():
    assert "threedfp_filament_id" not in SpoolUpdate().model_dump(exclude_unset=True)
    assert SpoolUpdate(threedfp_filament_id=None).model_dump(exclude_unset=True) == {"threedfp_filament_id": None}
