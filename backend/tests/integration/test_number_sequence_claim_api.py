"""Taking over numbers that were issued before PrintOps: the sequence must move past them."""

from __future__ import annotations

from backend.app.models.business_profile import BusinessProfile

BASE = "/api/v1/business-profiles"
SEQUENCES = f"{BASE}/{{profile_id}}/number-sequences"


async def _profile(db_session) -> int:
    profile = BusinessProfile(
        name="Claim profile",
        legal_name="Claim GmbH",
        country_code="DE",
        default_currency="EUR",
        default_locale="de-DE",
    )
    db_session.add(profile)
    await db_session.commit()
    return profile.id


async def _sequence(async_client, profile_id: int, *, pattern: str, next_value: int, reset_policy: str) -> dict:
    created = await async_client.post(
        SEQUENCES.format(profile_id=profile_id),
        json={
            "key": "invoice",
            "prefix": "RE",
            "pattern": pattern,
            "next_value": next_value,
            "reset_policy": reset_policy,
        },
    )
    assert created.status_code == 201, created.text
    return created.json()


def _claim_url(profile_id: int, sequence_id: int) -> str:
    return f"{SEQUENCES.format(profile_id=profile_id)}/{sequence_id}/claim"


async def test_a_claimed_number_moves_the_sequence_past_it(async_client, db_session):
    profile_id = await _profile(db_session)
    sequence = await _sequence(
        async_client, profile_id, pattern="{PREFIX}-{YYYY}-{####}", next_value=1, reset_policy="yearly"
    )

    claimed = await async_client.post(
        _claim_url(profile_id, sequence["id"]),
        json={"number": "RE-2026-0471"},
    )

    assert claimed.status_code == 200, claimed.text
    body = claimed.json()
    # The next number PrintOps issues is 0472, so nothing collides with 0471.
    assert body["next_value"] == 472
    assert body["current_period"] == "2026"
    assert body["version"] == 2


async def test_claiming_an_older_number_changes_nothing(async_client, db_session):
    profile_id = await _profile(db_session)
    sequence = await _sequence(
        async_client, profile_id, pattern="{PREFIX}-{YYYY}-{####}", next_value=1, reset_policy="yearly"
    )
    url = _claim_url(profile_id, sequence["id"])
    await async_client.post(url, json={"number": "RE-2026-0471"})

    repeated = await async_client.post(url, json={"number": "RE-2026-0100"})

    assert repeated.status_code == 200, repeated.text
    # A takeover can be repeated; it must not walk the counter backwards.
    assert repeated.json()["next_value"] == 472
    assert repeated.json()["version"] == 2


async def test_a_number_from_a_closed_period_is_refused(async_client, db_session):
    profile_id = await _profile(db_session)
    sequence = await _sequence(
        async_client, profile_id, pattern="{PREFIX}-{YYYY}-{####}", next_value=1, reset_policy="yearly"
    )
    url = _claim_url(profile_id, sequence["id"])
    await async_client.post(url, json={"number": "RE-2026-0471"})

    closed = await async_client.post(url, json={"number": "RE-2025-0900"})

    assert closed.status_code == 422
    assert closed.json()["detail"]["code"] == "number_claim_invalid"
    # An older period is not reopened by a claim.
    current = (await async_client.get(SEQUENCES.format(profile_id=profile_id))).json()
    assert current[0]["current_period"] == "2026"
    assert current[0]["next_value"] == 472


async def test_a_foreign_number_is_refused_instead_of_guessed(async_client, db_session):
    profile_id = await _profile(db_session)
    sequence = await _sequence(
        async_client, profile_id, pattern="{PREFIX}-{YYYY}-{####}", next_value=1, reset_policy="yearly"
    )

    wrong_prefix = await async_client.post(_claim_url(profile_id, sequence["id"]), json={"number": "AN-2026-0007"})
    no_year = await async_client.post(_claim_url(profile_id, sequence["id"]), json={"number": "RE-0007"})
    empty = await async_client.post(_claim_url(profile_id, sequence["id"]), json={"number": "  "})

    for refused in (wrong_prefix, no_year):
        assert refused.status_code == 422
        assert refused.json()["detail"]["code"] == "number_claim_invalid"
    assert empty.status_code == 422


async def test_a_monthly_sequence_reads_the_month_out_of_the_number(async_client, db_session):
    profile_id = await _profile(db_session)
    sequence = await _sequence(
        async_client, profile_id, pattern="{PREFIX}-{YYMM}-{###}", next_value=1, reset_policy="monthly"
    )

    claimed = await async_client.post(_claim_url(profile_id, sequence["id"]), json={"number": "RE-2607-012"})

    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["next_value"] == 13
    assert claimed.json()["current_period"] == "202607"


async def test_a_sequence_without_reset_counts_on_from_the_number(async_client, db_session):
    profile_id = await _profile(db_session)
    sequence = await _sequence(async_client, profile_id, pattern="{PREFIX}-{#####}", next_value=1, reset_policy="none")

    claimed = await async_client.post(_claim_url(profile_id, sequence["id"]), json={"number": "RE-00042"})

    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["next_value"] == 43
    assert claimed.json()["current_period"] is None


async def test_claiming_on_a_missing_sequence_is_a_not_found(async_client, db_session):
    profile_id = await _profile(db_session)

    missing = await async_client.post(_claim_url(profile_id, 999_999), json={"number": "RE-2026-0001"})

    assert missing.status_code == 404
