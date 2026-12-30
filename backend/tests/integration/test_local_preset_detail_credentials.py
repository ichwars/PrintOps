"""Regression tests for local-preset detail credential handling."""

import json
from copy import deepcopy

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from backend.app.core.auth import create_access_token
from backend.app.models.group import Group
from backend.app.models.local_preset import LocalPreset
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.services.secret_fields import SECRET_PLACEHOLDER

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

_ROOT = "/api/v1/local-presets"
_MARKER = "creds-670"
_SETTING = {
    "nozzle_diameter": "0.4",
    "printhost_apikey": "fake-creds-670",
    "printhost_password": "password-creds-670",
    "printhost_user": "user-creds-670",
    "print_host": "http://url-user-creds-670:password@192.0.2.10",
    "nested": {
        "printhost_apikey": "nested-api-creds-670",
        "printhost_password": "nested-password-creds-670",
        "printhost_user": "nested-user-creds-670",
        "print_host": "https://nested-user-creds-670:password@192.0.2.11",
    },
    "items": [
        {
            "printhost_apikey": "list-api-creds-670",
            "print_host": "http://list-user-creds-670:password@192.0.2.12",
        }
    ],
}


@pytest.fixture(autouse=True)
def committing_request_session(async_client, test_engine):
    """Model the production get_db commit after each request."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from backend.app.core.database import get_db
    from backend.app.main import app

    previous = app.dependency_overrides[get_db]
    maker = async_sessionmaker(test_engine, expire_on_commit=False)

    async def session():
        async with maker() as db:
            yield db
            await db.commit()

    app.dependency_overrides[get_db] = session
    yield
    app.dependency_overrides[get_db] = previous


@pytest.fixture
async def credential_preset(db_session):
    preset = LocalPreset(
        name="Credential preset 670",
        preset_type="printer",
        source="manual",
        setting=json.dumps(_SETTING),
    )
    db_session.add(preset)
    await db_session.commit()
    await db_session.refresh(preset)
    return preset


@pytest.fixture
async def credential_auth(async_client, db_session):
    db_session.add(Settings(key="auth_enabled", value="true"))
    viewer_group = await db_session.scalar(select(Group).where(Group.name == "Viewers"))
    admin_group = await db_session.scalar(select(Group).where(Group.name == "Administrators"))
    viewer = User(username="preset-670-viewer", is_active=True)
    administrator = User(username="preset-670-administrator", is_active=True)
    viewer.groups.append(viewer_group)
    administrator.groups.append(admin_group)
    db_session.add_all([viewer, administrator])
    await db_session.commit()
    return {
        role: {"Authorization": f"Bearer {create_access_token({'sub': user.username})}"}
        for role, user in (("viewer", viewer), ("administrator", administrator))
    }


def _assert_masked(response) -> dict:
    assert response.status_code == 200, response.text
    setting = response.json()["setting"]
    for key in ("printhost_apikey", "printhost_password", "printhost_user"):
        assert setting[key] == SECRET_PLACEHOLDER
        assert setting["nested"][key] == SECRET_PLACEHOLDER
    assert setting["items"][0]["printhost_apikey"] == SECRET_PLACEHOLDER
    assert setting["print_host"] == "http://********@192.0.2.10"
    assert setting["nested"]["print_host"] == "https://********@192.0.2.11"
    assert setting["items"][0]["print_host"] == "http://********@192.0.2.12"
    assert _MARKER not in response.text
    return setting


async def _stored_setting(db_session, preset) -> dict:
    await db_session.rollback()
    await db_session.refresh(preset)
    return json.loads(preset.setting)


async def test_viewer_can_list_but_cannot_read_detail(async_client: AsyncClient, credential_preset, credential_auth):
    headers = credential_auth["viewer"]
    listed = await async_client.get(f"{_ROOT}/", headers=headers)
    assert listed.status_code == 200, listed.text
    assert any(item["id"] == credential_preset.id for item in listed.json()["printer"])
    assert all("setting" not in item for group in listed.json().values() for item in group)

    detail = await async_client.get(f"{_ROOT}/{credential_preset.id}", headers=headers)
    assert detail.status_code == 403


async def test_administrator_gets_recursively_masked_detail(
    async_client: AsyncClient, credential_preset, credential_auth
):
    response = await async_client.get(f"{_ROOT}/{credential_preset.id}", headers=credential_auth["administrator"])
    _assert_masked(response)


async def test_masked_read_then_nozzle_update_preserves_all_credentials(
    async_client: AsyncClient, db_session, credential_preset, credential_auth
):
    headers = credential_auth["administrator"]
    detail = await async_client.get(f"{_ROOT}/{credential_preset.id}", headers=headers)
    setting = _assert_masked(detail)
    setting["nozzle_diameter"] = "0.6"

    saved = await async_client.put(f"{_ROOT}/{credential_preset.id}", json={"setting": setting}, headers=headers)
    assert saved.status_code == 200, saved.text
    expected = deepcopy(_SETTING)
    expected["nozzle_diameter"] = "0.6"
    assert await _stored_setting(db_session, credential_preset) == expected, saved.text


async def test_changed_apikey_is_saved_while_other_credentials_remain(
    async_client: AsyncClient, db_session, credential_preset, credential_auth
):
    headers = credential_auth["administrator"]
    detail = await async_client.get(f"{_ROOT}/{credential_preset.id}", headers=headers)
    setting = _assert_masked(detail)
    setting["printhost_apikey"] = "new-api-creds-670"

    saved = await async_client.put(f"{_ROOT}/{credential_preset.id}", json={"setting": setting}, headers=headers)
    assert saved.status_code == 200, saved.text
    expected = deepcopy(_SETTING)
    expected["printhost_apikey"] = "new-api-creds-670"
    assert await _stored_setting(db_session, credential_preset) == expected, saved.text


async def test_auth_disabled_detail_is_also_masked(async_client: AsyncClient, db_session, credential_preset):
    db_session.add(Settings(key="auth_enabled", value="false"))
    await db_session.commit()

    response = await async_client.get(f"{_ROOT}/{credential_preset.id}")
    _assert_masked(response)
