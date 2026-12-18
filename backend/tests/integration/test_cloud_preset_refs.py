import json

import httpx
import pytest

from backend.app.api.routes import cloud as cloud_routes, slicer_presets
from backend.app.models.filament_profile_default import FilamentProfileDefault
from backend.app.models.slicer_pipeline import SlicerPipeline
from backend.app.models.slot_preset import SlotPresetMapping
from backend.app.models.spool import Spool
from backend.app.models.user import User
from backend.app.services.bambu_cloud import BambuCloudService
from backend.app.services.cloud_preset_refs import follow_cloud_preset


def make_pipeline(name, refs, owner=None):
    return SlicerPipeline(
        name=name,
        printer_preset_source="local",
        printer_preset_id="10",
        process_preset_source="standard",
        process_preset_id="process",
        filament_presets_json=json.dumps(refs),
        created_by=owner,
    )


@pytest.mark.integration
@pytest.mark.parametrize("provider_refuses", [False, True])
async def test_cloud_edit_follows_new_id_even_after_restore(
    async_client, db_session, printer_factory, monkeypatch, provider_refuses
):
    old_id = "PFUS-old"
    new_id = "PFUS-restored" if provider_refuses else "PFUS-new"
    old_name = "Original"
    edit_name = "Edited"
    expected_name = old_name if provider_refuses else edit_name
    posts = []
    old_setting = {"type": "filament", "name": old_name, "base_id": "base", "setting": {"filament_max": "220"}}

    def cloud_response(request):
        if request.method == "GET":
            return httpx.Response(200, json=old_setting)
        if request.method == "DELETE":
            return httpx.Response(204)
        assert request.method == "POST"
        posts.append(json.loads(request.content))
        if provider_refuses and len(posts) == 1:
            return httpx.Response(400, json={"message": "Rejected by test provider"})
        return httpx.Response(201, json={"setting_id": new_id})

    original_refs = [{"source": "cloud", "id": old_id}, {"source": "local", "id": old_id}]
    pipeline = make_pipeline("Fixture pipeline", original_refs)
    printer = await printer_factory()
    slot = SlotPresetMapping(
        printer_id=printer.id, ams_id=0, tray_id=0, preset_id=old_id, preset_name=old_name, preset_source="cloud"
    )
    spool = Spool(material="PLA", slicer_filament=old_id, slicer_filament_name=old_name)
    profile = FilamentProfileDefault(
        product_key="test-product",
        material="PLA",
        slicer_filament=old_id,
        slicer_filament_name=old_name,
        presets=[{"printer_model": "P2S", "slicer_filament": old_id, "slicer_filament_name": old_name}],
    )
    db_session.add_all([pipeline, slot, spool, profile])
    await db_session.commit()
    monkeypatch.setattr(slicer_presets, "_cloud_cache", {(0, "test"): (0, {}), (17, "other"): (0, {})})
    monkeypatch.setattr(cloud_routes, "_filament_cache", {None: {}, 17: {}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(cloud_response)) as provider:
        cloud = BambuCloudService(client=provider)
        cloud.access_token = "fake-cloud-token"

        async def authenticated_cloud(db, user):
            return cloud

        monkeypatch.setattr(cloud_routes, "build_authenticated_cloud", authenticated_cloud)
        result = await async_client.put(
            f"/api/v1/cloud/settings/{old_id}",
            json={"name": edit_name, "setting": {"filament_max": "230"}},
        )

    assert result.status_code == (502 if provider_refuses else 200)
    assert posts[0]["setting"]["filament_max"] == "230"
    if provider_refuses:
        restored_settings = posts[1]["setting"].copy()
        assert restored_settings.pop("updated_time").isdigit()
        assert restored_settings == old_setting["setting"]
        assert "previous preset was restored" in result.json()["detail"]
    assert set(slicer_presets._cloud_cache) == {(17, "other")}
    assert set(cloud_routes._filament_cache) == {17}

    for record in (pipeline, slot, spool, profile):
        await db_session.refresh(record)
    assert json.loads(pipeline.filament_presets_json) == [
        {"source": "cloud", "id": new_id},
        {"source": "local", "id": old_id},
    ]
    assert (slot.preset_id, slot.preset_name) == (new_id, expected_name)
    assert (spool.slicer_filament, spool.slicer_filament_name) == (new_id, expected_name)
    assert profile.presets[0]["slicer_filament"] == new_id


@pytest.mark.integration
async def test_cloud_preset_migration_updates_only_the_callers_pipeline_and_printer_scope(db_session, printer_factory):
    printer = await printer_factory()
    other_printer = await printer_factory()
    actor = User(username="editing-user", role="admin", allowed_printer_ids=[printer.id])
    other = User(username="another-user", role="admin")
    db_session.add_all([actor, other])
    await db_session.flush()

    refs = [{"source": "cloud", "id": "test-old"}]
    own_pipeline = make_pipeline("Own pipeline", refs, actor.id)
    other_pipeline = make_pipeline("Other pipeline", refs, other.id)
    slots = [
        SlotPresetMapping(printer_id=p.id, ams_id=0, tray_id=0, preset_id="test-old", preset_name="Old")
        for p in (printer, other_printer)
    ]
    db_session.add_all([own_pipeline, other_pipeline, *slots])
    await db_session.commit()

    await follow_cloud_preset(db_session, actor, None, "test-old", "test-new", "filament")
    assert json.loads(own_pipeline.filament_presets_json)[0]["id"] == "test-new"
    assert json.loads(other_pipeline.filament_presets_json)[0]["id"] == "test-old"
    assert [slot.preset_id for slot in slots] == ["test-new", "test-old"]
