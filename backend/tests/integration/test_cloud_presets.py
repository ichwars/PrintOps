"""Exercise the real Bambu preset service through its API and backup callers."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from backend.app.api.routes import cloud, slicer_presets
from backend.app.models.local_preset import LocalPreset
from backend.app.models.settings import Settings
from backend.app.services import bambu_cloud
from backend.app.services.github_backup import GitHubBackupService

BAMBU_SETTINGS_PATH = "/v1/iot-service/api/slicer/setting"


def preset(setting_id, name):
    return {"setting_id": setting_id, "name": name}


@pytest.fixture
async def bambu_http(db_session, monkeypatch):
    state = SimpleNamespace(
        settings={
            "filament": None,
            "printer": {"private": None, "public": [preset("printer-public", "Cloud Printer")]},
            "print": {"private": [preset("process-private", "Cloud Process")], "public": None},
        },
        settings_status=200,
        details={},
        paths=[],
    )
    db_session.add(Settings(key=cloud.CLOUD_TOKEN_KEY, value="test-bambu-cloud-token"))
    await db_session.commit()
    monkeypatch.setattr(slicer_presets, "_cloud_cache", {})
    monkeypatch.setattr(slicer_presets, "_orca_cloud_cache", {})
    monkeypatch.setattr(slicer_presets, "_bundled_cache", None)
    monkeypatch.setattr(cloud, "_filament_id_name_cache", {})
    monkeypatch.setattr(cloud, "_filament_id_name_cache_time", {})
    monkeypatch.setattr(cloud, "_filament_id_map_inflight", {})

    def send(request):
        path = request.url.path
        state.paths.append(path)
        assert request.url.params["version"] == bambu_cloud._SLICER_API_VERSION
        if path == BAMBU_SETTINGS_PATH:
            return httpx.Response(state.settings_status, json=state.settings)
        detail = state.details.get(path.rsplit("/", 1)[-1])
        return httpx.Response(200, json=detail) if detail is not None else httpx.Response(404, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
        monkeypatch.setattr(bambu_cloud, "_shared_http_client", client)
        yield state


async def test_profile_listing_keeps_valid_siblings_and_order(async_client, bambu_http):
    response = await async_client.get("/api/v1/cloud/settings")
    assert response.status_code == 200
    data = response.json()
    assert data["filament"] == []
    assert [(p["setting_id"], p["type"], p["is_custom"]) for p in data["printer"]] == [
        ("printer-public", "printer", False)
    ]
    assert [(p["setting_id"], p["type"], p["is_custom"]) for p in data["process"]] == [
        ("process-private", "process", True)
    ]

    bambu_http.settings["filament"] = {
        "private": [preset("p1", "PLA private 1"), preset("p2", "PLA private 2")],
        "public": [preset("s1", "PLA public")],
    }
    response = await async_client.get("/api/v1/cloud/filaments")
    assert response.status_code == 200
    assert [(p["setting_id"], p["is_custom"]) for p in response.json()] == [
        ("p1", True),
        ("p2", True),
        ("s1", False),
    ]
    bambu_http.settings["filament"]["public"] = None
    response = await async_client.get("/api/v1/cloud/filaments")
    assert response.status_code == 200
    assert [p["setting_id"] for p in response.json()] == ["p1", "p2"]


async def test_slice_presets_preserve_all_sources_after_refresh(async_client, db_session, bambu_http, monkeypatch):
    db_session.add(
        LocalPreset(preset_type="filament", name="Local PLA", setting=json.dumps({"filament_type": ["PLA"]}))
    )
    db_session.add(Settings(key="bambu_studio_api_url", value="http://slicer.test:3001"))
    await db_session.commit()
    monkeypatch.setattr(
        slicer_presets.SlicerApiService,
        "list_bundled_profiles",
        AsyncMock(return_value={"filament": [{"name": "Bundled PLA", "filament_type": "PLA"}]}),
    )
    monkeypatch.setattr(slicer_presets, "_load_orca_credentials", AsyncMock(return_value=SimpleNamespace(token="orca")))
    monkeypatch.setattr(
        slicer_presets,
        "_build_orca_service",
        AsyncMock(
            return_value=SimpleNamespace(
                list_profiles=AsyncMock(
                    return_value=[{"id": "orca-pla", "name": "Orca PLA", "content": {"type": "filament"}}]
                ),
                close=AsyncMock(),
            )
        ),
    )
    path = "/api/v1/slicer/presets"

    async def listing(url):
        response = await async_client.get(url)
        assert response.status_code == 200
        data = response.json()
        assert data["cloud_status"] == data["orca_cloud_status"] == "ok"
        assert data["cloud"]["filament"] == []
        assert [p["name"] for p in data["local"]["filament"]] == ["Local PLA"]
        assert [p["name"] for p in data["standard"]["filament"]] == ["Bundled PLA"]
        assert [p["name"] for p in data["orca_cloud"]["filament"]] == ["Orca PLA"]
        return data

    before = await listing(path)
    assert [p["id"] for p in before["cloud"]["process"]] == ["process-private"]
    bambu_http.settings["print"]["private"] = [preset("process-refreshed", "Refreshed Process")]
    assert await listing(path) == before
    after = await listing(path + "?refresh=true")
    assert after["cloud"]["printer"] == before["cloud"]["printer"]
    assert [p["id"] for p in after["cloud"]["process"]] == ["process-refreshed"]
    assert await listing(path) == after
    assert bambu_http.paths == [BAMBU_SETTINGS_PATH, BAMBU_SETTINGS_PATH]


@pytest.mark.parametrize("settings", [{"filament": None}, {}, {"filament": {"private": None}}, {"filament": {}}])
async def test_filament_id_map_skips_details_when_private_profiles_are_empty(async_client, bambu_http, settings):
    bambu_http.settings = settings
    response = await async_client.get("/api/v1/cloud/filament-id-map")
    assert response.status_code == 200
    assert response.json() == {}
    assert bambu_http.paths == [BAMBU_SETTINGS_PATH]


async def test_filament_id_map_replaces_expired_cache_only_on_success(async_client, bambu_http):
    path = "/api/v1/cloud/filament-id-map"
    bambu_http.settings["filament"] = {"private": [preset("private-pla", "QA PLA")], "public": None}
    bambu_http.details["private-pla"] = {
        "filament_id": "QA-envelope",
        "name": "QA PLA @Bambu Lab X1 Carbon 0.4 nozzle",
        "setting": {"filament_id": "QA-nested"},
    }

    async def mapping(expected):
        response = await async_client.get(path)
        assert response.status_code == 200
        assert response.json() == expected

    await mapping({"QA-envelope": "QA PLA"})
    cloud._filament_id_name_cache_time[None] -= cloud.FILAMENT_CACHE_TTL + 1
    bambu_http.settings_status = 503
    await mapping({"QA-envelope": "QA PLA"})
    bambu_http.settings_status = 200
    bambu_http.settings["filament"] = None
    await mapping({})
    await mapping({})
    assert bambu_http.paths == [
        BAMBU_SETTINGS_PATH,
        f"{BAMBU_SETTINGS_PATH}/private-pla",
        BAMBU_SETTINGS_PATH,
        BAMBU_SETTINGS_PATH,
    ]


@pytest.mark.parametrize("detail_available", [True, False])
async def test_backup_keeps_other_types_and_requires_details(db_session, bambu_http, monkeypatch, detail_available):
    monkeypatch.setattr("backend.app.services.github_backup._BAMBU_DETAIL_THROTTLE_SECONDS", 0)
    if detail_available:
        bambu_http.details["process-private"] = {"setting": {"id": "process-private"}}
    files = {}
    backup = GitHubBackupService()
    if detail_available:
        counts = await backup._collect_bambu_profiles(db_session, files, "global", None)
        assert counts == {"process": 1}
        assert files["cloud_profiles/bambu/global/process.json"]["profiles"][0]["setting_id"] == "process-private"
    else:
        with pytest.raises(RuntimeError, match="failed preset detail fetches"):
            await backup._collect_bambu_profiles(db_session, files, "global", None)
        assert files == {}
    assert bambu_http.paths == [BAMBU_SETTINGS_PATH, f"{BAMBU_SETTINGS_PATH}/process-private"]
