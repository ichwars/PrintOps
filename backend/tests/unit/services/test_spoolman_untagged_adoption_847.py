"""An unknown tag must not duplicate a spool the user already has (#847).

The spool is often logged in Spoolman by hand while it still sits in storage —
no tag, no AMS read yet. When the AMS reads its RFID later, creating a second
spool leaves the user with a duplicate plus a manual extra-field edit, which is
exactly what the report describes.

The adoption is only taken when it is unambiguous: one tagless spool whose
Bambu Lab filament is the reported material and colour.
"""

import json
from unittest.mock import AsyncMock, patch

import pytest

from backend.app.services.color_catalog_lookup import CatalogColor
from backend.app.services.spoolman import AMSTray, SpoolmanClient, SpoolmanUnavailableError

TRAY_KWARGS = {
    "ams_id": 0,
    "tray_id": 0,
    "tray_type": "PLA",
    "tray_sub_brands": "PLA Matte",
    "tray_color": "042F56FF",
    "remain": 90,
    "tag_uid": "7757EF0100000100",
    "tray_uuid": "EB335968299543078925C71D83DA3864",
    "tray_info_idx": "GFA01",
    "tray_weight": 1000,
}


def _spool(
    spool_id: int,
    *,
    extra: dict | None = None,
    material="PLA",
    color="042F56",
    vendor="Bambu Lab",
    archived=False,
    name="PLA Matte",
):
    return {
        "id": spool_id,
        "archived": archived,
        "remaining_weight": 900.0,
        "initial_weight": 1000.0,
        "spool_weight": 250.0,
        "extra": extra or {},
        "filament": {
            "id": 7,
            "name": name,
            "material": material,
            "color_hex": color,
            "weight": 1000.0,
            "vendor": {"id": 1, "name": vendor},
        },
    }


@pytest.fixture
def client():
    return SpoolmanClient("http://spoolman.invalid:7912")


@pytest.fixture
def tray():
    return AMSTray(**TRAY_KWARGS)


# -- find_untagged_spool_for_tray -------------------------------------------


@pytest.mark.asyncio
async def test_the_one_untagged_spool_of_that_filament_is_the_candidate(client, tray):
    stored = _spool(81)

    with patch.object(client, "get_spools", AsyncMock(return_value=[stored])):
        found = await client.find_untagged_spool_for_tray(tray)

    assert found is stored


@pytest.mark.asyncio
async def test_a_spool_that_already_carries_a_tag_is_not_a_candidate(client, tray):
    tagged = _spool(81, extra={"bambu_tag_uid": json.dumps("AAAA1111BBBB2222")})

    with patch.object(client, "get_spools", AsyncMock(return_value=[tagged])):
        assert await client.find_untagged_spool_for_tray(tray) is None


@pytest.mark.asyncio
async def test_two_identical_untagged_spools_leave_the_choice_to_the_user(client, tray):
    """Which of two identical rolls the tag belongs to is not ours to guess."""
    spools = [_spool(81), _spool(82)]

    with patch.object(client, "get_spools", AsyncMock(return_value=spools)):
        assert await client.find_untagged_spool_for_tray(tray) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "spool",
    [
        pytest.param(_spool(81, color="FFFFFF"), id="another_colour"),
        pytest.param(_spool(81, material="PETG"), id="another_material"),
        pytest.param(_spool(81, vendor="Polymaker"), id="another_vendor"),
        pytest.param(_spool(81, archived=True), id="archived"),
        pytest.param(_spool(81, extra={"tag": json.dumps("DEADBEEFDEADBEEF")}), id="tag_in_legacy_field"),
    ],
)
async def test_a_spool_of_another_filament_or_holder_is_not_a_candidate(client, tray, spool):
    with patch.object(client, "get_spools", AsyncMock(return_value=[spool])):
        assert await client.find_untagged_spool_for_tray(tray) is None


@pytest.mark.asyncio
async def test_the_cached_spools_are_used_instead_of_a_second_fetch(client, tray):
    with patch.object(client, "get_spools", AsyncMock()) as fetch:
        found = await client.find_untagged_spool_for_tray(tray, cached_spools=[_spool(81)])

    assert found["id"] == 81
    fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_unreadable_spool_list_does_not_fail_the_lookup(client, tray):
    """The sync keeps its tray; an unreachable Spoolman fails the create below."""
    with patch.object(client, "get_spools", AsyncMock(side_effect=SpoolmanUnavailableError("down"))):
        assert await client.find_untagged_spool_for_tray(tray) is None


@pytest.mark.parametrize(
    "spool",
    [
        pytest.param(_spool(81, name="PLA Basic"), id="another_line"),
        pytest.param(_spool(81, name="Basic Black"), id="another_line_folded_into_the_colour"),
        pytest.param(_spool(81, name="Black"), id="bare_colour_name"),
    ],
)
@pytest.mark.asyncio
async def test_a_spool_of_another_product_line_is_not_a_candidate(client, tray, spool):
    """PLA Basic Black and PLA Matte Charcoal are both PLA at #000000.

    Binding the Matte roll's tag to the Basic spool is as wrong as creating a
    duplicate: material and colour alone cannot tell the lines apart, so a roll
    that reports one only matches a filament whose name carries it.
    """
    with patch.object(client, "get_spools", AsyncMock(return_value=[spool])):
        assert await client.find_untagged_spool_for_tray(tray, catalog_color=CatalogColor("Charcoal")) is None


@pytest.mark.asyncio
async def test_the_trays_own_line_is_still_adopted(client, tray):
    """The gate must not cost the common case: a spool named for the line matches."""
    stored = _spool(81, name="Matte Charcoal")

    with patch.object(client, "get_spools", AsyncMock(return_value=[stored])):
        found = await client.find_untagged_spool_for_tray(tray, catalog_color=CatalogColor("Charcoal"))

    assert found["id"] == 81


# -- sync_ams_tray -----------------------------------------------------------


@pytest.mark.asyncio
async def test_the_stored_spool_is_given_the_tag_instead_of_a_second_spool(client, tray):
    stored = _spool(81)
    merged = _spool(81, extra={"bambu_tag_uid": json.dumps(tray.tag_uid.upper())})

    with (
        patch.object(client, "get_spools", AsyncMock(return_value=[stored])),
        patch.object(client, "ensure_tag_extra_field", AsyncMock(return_value=True)),
        patch.object(client, "merge_spool_extra", AsyncMock(return_value=merged)) as merge,
        patch.object(client, "_fill_missing_tray_preset", AsyncMock()),
        patch.object(client, "create_spool", AsyncMock()) as create,
    ):
        result = await client.sync_ams_tray(tray, "X2D", cached_spools=[stored])

    create.assert_not_awaited()
    assert result["id"] == 81
    assert merge.await_args.args[0] == 81
    written = merge.await_args.args[1]
    assert written["bambu_tray_uuid"] == json.dumps(tray.tray_uuid.upper())
    assert written["bambu_tag_uid"] == json.dumps(tray.tag_uid.upper())
    # The cached dict carries the tag from now on, so the remaining trays of
    # the same push match by tag instead of adopting the spool a second time.
    assert stored["extra"]["bambu_tag_uid"] == json.dumps(tray.tag_uid.upper())


@pytest.mark.asyncio
async def test_a_new_spool_is_created_when_two_candidates_are_ambiguous(client, tray):
    spools = [_spool(81), _spool(82)]

    with (
        patch.object(client, "get_spools", AsyncMock(return_value=spools)),
        patch.object(client, "_find_or_create_filament", AsyncMock(return_value={"id": 7})),
        patch.object(client, "create_spool", AsyncMock(return_value={"id": 99})) as create,
        patch.object(client, "merge_spool_extra", AsyncMock()) as merge,
    ):
        result = await client.sync_ams_tray(tray, "X2D", cached_spools=spools, db=None)

    create.assert_awaited_once()
    merge.assert_not_awaited()
    assert result["id"] == 99


@pytest.mark.asyncio
async def test_the_adoption_survives_the_auto_add_setting_being_off(client, tray):
    """Linking an existing spool is not adding one, so the opt-out does not apply."""
    stored = _spool(81)
    merged = _spool(81, extra={"bambu_tag_uid": json.dumps(tray.tag_uid.upper())})

    with (
        patch.object(client, "get_spools", AsyncMock(return_value=[stored])),
        patch.object(client, "ensure_tag_extra_field", AsyncMock(return_value=True)),
        patch.object(client, "merge_spool_extra", AsyncMock(return_value=merged)),
        patch.object(client, "_fill_missing_tray_preset", AsyncMock()),
        patch.object(client, "create_spool", AsyncMock()) as create,
    ):
        result = await client.sync_ams_tray(tray, "X2D", cached_spools=[stored], auto_add_unknown_rfid=False)

    create.assert_not_awaited()
    assert result["id"] == 81


@pytest.mark.asyncio
async def test_a_spool_that_cannot_take_the_tag_is_not_reported_as_linked(client, tray):
    """An unwritable extra field must fail the tray, not quietly create a duplicate."""
    stored = _spool(81)

    with (
        patch.object(client, "get_spools", AsyncMock(return_value=[stored])),
        patch.object(client, "ensure_tag_extra_field", AsyncMock(return_value=False)),
        patch.object(client, "create_spool", AsyncMock()) as create,
        pytest.raises(SpoolmanUnavailableError),
    ):
        await client.sync_ams_tray(tray, "X2D", cached_spools=[stored])

    create.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_spool_claimed_by_another_sync_is_not_overwritten(client, tray):
    """Two printers can read two tags at once and match the same tagless spool.

    The write refuses once the spool carries a tag, so the second sync creates a
    spool for the tag it holds instead of replacing the first one's tag with it.
    """
    stored = _spool(81)
    tagged = _spool(81, extra={"bambu_tag_uid": json.dumps("AABBCCDDEEFF0011")})

    async def merged_in_the_meantime(_spool_id, _fields, **_kwargs):
        stored.update(tagged)  # the other sync got there first
        return None

    with (
        patch.object(client, "get_spools", AsyncMock(return_value=[stored])),
        patch.object(client, "ensure_tag_extra_field", AsyncMock(return_value=True)),
        patch.object(client, "merge_spool_extra", AsyncMock(side_effect=merged_in_the_meantime)) as merge,
        patch.object(client, "_find_or_create_filament", AsyncMock(return_value={"id": 7})),
        patch.object(client, "create_spool", AsyncMock(return_value={"id": 99})) as create,
    ):
        result = await client.sync_ams_tray(tray, "X2D", cached_spools=[stored], db=None)

    assert merge.await_args.kwargs["unless_any_present"] == ("tag", "bambu_tray_uuid", "bambu_tag_uid")
    create.assert_awaited_once()
    assert result["id"] == 99
