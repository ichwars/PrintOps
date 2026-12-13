from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import func, select

from backend.app.models.spool import Spool
from backend.tests._fixtures.spoolbuddy_ndef import (
    REAL_FILAMAN_SYSTEM_NFC_TOOLS,
    REAL_OPENSPOOL_NFC_TOOLS,
    REAL_OPENTAG3D_V2_BAMBUDDY,
)

SCAN = "/api/v1/spoolbuddy/nfc/tag-scanned"
BODY = {"device_id": "fixture", "tag_uid": "04A1B2C3D4E5F6"}


@pytest.mark.integration
@pytest.mark.parametrize("spoolman_mode", [False, True])
@pytest.mark.parametrize(
    ("raw", "tag_format", "material"),
    [
        (REAL_OPENSPOOL_NFC_TOOLS, "openspool", "PLA"),
        (REAL_FILAMAN_SYSTEM_NFC_TOOLS, "filaman_system", "PLA"),
        (REAL_OPENTAG3D_V2_BAMBUDDY, "opentag3d", "PETG"),
        (b"\x03\x00\xfe", "blank", None),
    ],
)
async def test_unmatched_scan_previews_without_creating_inventory(
    async_client, db_session, spoolman_mode, raw, tag_format, material
):
    spoolman = AsyncMock()
    spoolman.get_spools.return_value = []
    spoolman.find_spool_by_tag.return_value = None
    with (
        patch("backend.app.api.routes.spoolbuddy.spoolman_owns_assignments", return_value=spoolman_mode),
        patch("backend.app.api.routes.spoolbuddy._get_spoolman_client_or_none", return_value=spoolman),
        patch("backend.app.api.routes.spoolbuddy.get_spool_by_tag", return_value=None) as local_match,
        patch("backend.app.api.routes.spoolbuddy.ws_manager.broadcast", new_callable=AsyncMock) as broadcast,
    ):
        response = await async_client.post(SCAN, json={**BODY, "ndef_hex": raw.hex()})
    assert response.status_code == 200
    result = response.json()
    assert result["matched"] is False and result["tag_format"] == tag_format
    tag_data = result["tag_data"]
    assert (tag_data and tag_data["material"]) == material
    assert broadcast.await_args.args[0]["tag_data"] == tag_data
    assert broadcast.await_args.args[0]["tag_format"] == tag_format
    if spoolman_mode:
        local_match.assert_not_awaited()
        spoolman.find_spool_by_tag.assert_awaited_once_with(BODY["tag_uid"], cached_spools=[])
    else:
        spoolman.find_spool_by_tag.assert_not_awaited()
        local_match.assert_awaited_once()
    assert await db_session.scalar(select(func.count()).select_from(Spool)) == 0


@pytest.mark.integration
async def test_bad_hex_is_rejected_without_broadcast(async_client):
    with patch("backend.app.api.routes.spoolbuddy.ws_manager.broadcast", new_callable=AsyncMock) as broadcast:
        response = await async_client.post(SCAN, json={**BODY, "ndef_hex": "03 00 fe"})
    assert response.status_code == 422
    broadcast.assert_not_awaited()


@pytest.mark.integration
async def test_confirmed_ntag_details_create_a_local_spool_for_the_same_uid(async_client):
    body = {**BODY, "ndef_hex": REAL_OPENTAG3D_V2_BAMBUDDY.hex()}
    preview = await async_client.post(SCAN, json=body)
    assert preview.status_code == 200 and preview.json()["matched"] is False
    created = await async_client.post(
        "/api/v1/inventory/spools",
        json={**preview.json()["tag_data"], "tag_uid": BODY["tag_uid"], "data_origin": "spoolbuddy"},
    )
    assert created.status_code == 200, created.text
    spool = created.json()
    assert (spool["material"], spool["subtype"], spool["brand"], spool["rgba"], spool["core_weight"]) == (
        "PETG",
        "Matte",
        "Sunlu",
        "3F4141FF",
        250,
    )
    existing = await async_client.post(SCAN, json=body)
    assert existing.status_code == 200
    assert existing.json() == {"status": "ok", "matched": True, "spool_id": spool["id"]}


@pytest.mark.integration
async def test_scan_only_key_can_submit_but_cannot_receive_ndef_details(async_client, db_session):
    from backend.app.core.auth import generate_api_key
    from backend.app.models.api_key import APIKey
    from backend.tests.integration.test_long_lived_tokens_api import _setup_admin

    await _setup_admin(async_client)
    body = {**BODY, "ndef_hex": REAL_OPENSPOOL_NFC_TOOLS.hex()}
    for scope, expected in (
        ({}, 401),
        ({"can_read_status": True}, 403),
        ({"can_manage_inventory": True}, 200),
        ({"can_manage_inventory": True, "can_read_status": True}, 200),
    ):
        headers = {}
        if scope:
            secret, key_hash, prefix = generate_api_key()
            db_session.add(
                APIKey(
                    name="NFC fixture",
                    key_hash=key_hash,
                    key_prefix=prefix,
                    can_read_status=bool(scope.get("can_read_status")),
                    can_manage_inventory=bool(scope.get("can_manage_inventory")),
                )
            )
            await db_session.commit()
            headers = {"X-API-Key": secret}
        response = await async_client.post(SCAN, json=body, headers=headers)
        assert response.status_code == expected
        if expected == 200:
            payload = response.json()
            assert ("tag_data" in payload) is bool(scope.get("can_read_status"))
