import zipfile

import pytest

from backend.tests.integration.test_ownership_permissions import TestOwnershipPermissionsSetup
from backend.tests.unit.test_preheat_used_slots import sliced_plates


@pytest.mark.usefixtures("signed_in_setup_operator")
async def test_group_material_allowlist_distinguishes_unrestricted_from_active_empty(async_client):
    created = await async_client.post("/api/v1/groups/", json={"name": "Synthetic filament group"})
    assert created.status_code == 201
    assert created.json()["filament_type_allowlist"] is None
    url = f"/api/v1/groups/{created.json()['id']}"

    active_empty = await async_client.patch(url, json={"filament_type_allowlist": []})
    assert active_empty.status_code == 200
    assert active_empty.json()["filament_type_allowlist"] == []
    saved = await async_client.patch(url, json={"filament_type_allowlist": [" pla ", "PLA", "PETG-CF"]})
    assert saved.status_code == 200
    assert saved.json()["filament_type_allowlist"] == ["PLA", "PETG-CF"]
    omitted = await async_client.patch(url, json={"description": "fixture"})
    assert omitted.json()["filament_type_allowlist"] == ["PLA", "PETG-CF"]
    disabled = await async_client.patch(url, json={"filament_type_allowlist": None})
    assert disabled.json()["filament_type_allowlist"] is None
    reread = await async_client.get(url)
    assert reread.json()["filament_type_allowlist"] is None


class TestMaterialOwnedQueue(TestOwnershipPermissionsSetup):
    async def test_known_types_respect_existing_roles_and_job_owner(
        self, async_client, auth_setup, archive_factory, printer_factory, tmp_path
    ):
        admin = {"Authorization": f"Bearer {auth_setup['admin_token']}"}
        operator = {"Authorization": f"Bearer {auth_setup['operator_token']}"}
        viewer = {"Authorization": f"Bearer {auth_setup['viewer_token']}"}
        groups = (await async_client.get("/api/v1/groups/", headers=admin)).json()
        group_id = next(group["id"] for group in groups if group["name"] == "Operators")
        url = f"/api/v1/groups/{group_id}"
        assert (
            await async_client.patch(url, headers=operator, json={"filament_type_allowlist": None})
        ).status_code == 403
        assert (
            await async_client.patch(url, headers=admin, json={"filament_type_allowlist": ["ASA"]})
        ).status_code == 200

        path = tmp_path / "fixture.gcode.3mf"
        sliced_plates(path)
        with zipfile.ZipFile(path, "a") as container:
            container.writestr("Metadata/plate_1.gcode", "G90\n")
            container.writestr("Metadata/plate_2.gcode", "G90\n")
        printer = await printer_factory()
        archive = await archive_factory(
            printer.id, created_by_id=auth_setup["operator_user"]["id"], file_path=str(path)
        )
        payload = {"printer_id": printer.id, "archive_id": archive.id, "plate_id": 1, "manual_start": True}
        assert (await async_client.post("/api/v1/queue/", headers=viewer, json=payload)).status_code == 403
        made = await async_client.post("/api/v1/queue/", headers=operator, json=payload)
        assert made.status_code == 200, made.text
        wrong_plate = await async_client.post("/api/v1/queue/", headers=operator, json={**payload, "plate_id": 2})
        assert wrong_plate.status_code == 403
        assert wrong_plate.json()["detail"]["code"] == "material_policy_restricted"

        job_url = f"/api/v1/queue/{made.json()['id']}"
        edited = await async_client.patch(job_url, headers=admin, json={"plate_id": 2})
        assert edited.status_code == 403
        assert edited.json()["detail"]["code"] == "material_policy_restricted"
        release = await async_client.patch(url, headers=admin, json={"filament_type_allowlist": None})
        assert release.status_code == 200
        assert (await async_client.patch(job_url, headers=admin, json={"plate_id": 2})).status_code == 200

        tightened = await async_client.patch(url, headers=admin, json={"filament_type_allowlist": ["ASA"]})
        assert tightened.status_code == 200
        denied = await async_client.post(job_url + "/start?skip_filament_check=true", headers=admin)
        assert denied.status_code == 403
        assert denied.json()["detail"]["code"] == "material_policy_restricted"
        staged = await async_client.get(job_url, headers=admin)
        assert staged.json()["manual_start"] is True

        widened = await async_client.patch(url, headers=admin, json={"filament_type_allowlist": ["PA"]})
        assert widened.status_code == 200
        started = await async_client.post(job_url + "/start?skip_filament_check=true", headers=admin)
        assert started.status_code == 200
        assert started.json()["manual_start"] is False
