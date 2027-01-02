"""Liquidity forecast over the API: when the open items are expected to pay.

The curve is derived from the open items, so every assertion here is about the
placement of a due date — overdue money opens the curve, dated money lands in its
week, undated money stays out of the buckets, and currencies never add up.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from backend.app.core.auth import create_access_token
from backend.app.models.business_profile import BusinessProfile
from backend.app.models.commercial_document import CommercialDocument, DocumentPayment
from backend.app.models.customer import Customer
from backend.app.models.group import Group
from backend.app.models.user import User

BASE = "/api/v1/commercial-documents"

READ_AND_FINANCE = ["commercial_documents:read", "payments:read"]


async def _headers(db_session, username: str, permissions: list[str]) -> dict[str, str]:
    group = Group(name=f"{username}-liquidity", permissions=permissions)
    user = User(username=username, password_hash="unused", role="user")
    user.groups.append(group)
    db_session.add_all([group, user])
    await db_session.commit()
    token = create_access_token(data={"sub": username})
    return {"Authorization": f"Bearer {token}"}


async def _profile(db_session, name: str = "Liquidity profile") -> BusinessProfile:
    profile = BusinessProfile(
        name=name,
        legal_name=f"{name} GmbH",
        country_code="DE",
        default_currency="EUR",
        default_locale="de-DE",
    )
    db_session.add(profile)
    await db_session.commit()
    return profile


def _document(profile, customer, **overrides) -> CommercialDocument:
    fields = {
        "document_type": "invoice",
        "business_profile_id": profile.id,
        "customer_id": customer.id,
        "language": "de-DE",
        "currency": "EUR",
        "technical_status": "issued",
        "payment_status": "unpaid",
        "issue_date": date(2026, 7, 1),
        "due_date": date(2026, 7, 15),
        "total_amount": Decimal("119.00"),
        "open_amount": Decimal("119.00"),
        "tax_amount": Decimal("19.00"),
        "subtotal_amount": Decimal("100.00"),
        "number": "RE-2026-0001",
    }
    fields.update(overrides)
    return CommercialDocument(**fields)


async def _customer(db_session, name: str = "Atelier Nord GmbH") -> Customer:
    customer = Customer(kind="company", display_name=name)
    db_session.add(customer)
    await db_session.commit()
    return customer


async def test_the_forecast_places_each_open_item_in_its_bucket(async_client, db_session):
    profile = await _profile(db_session)
    customer = await _customer(db_session)
    overdue = _document(profile, customer)
    due_in_first_week = _document(
        profile,
        customer,
        due_date=date(2026, 7, 25),
        total_amount=Decimal("100.00"),
        open_amount=Decimal("100.00"),
        number="RE-2026-0002",
    )
    due_in_second_week = _document(
        profile,
        customer,
        due_date=date(2026, 8, 1),
        total_amount=Decimal("50.00"),
        open_amount=Decimal("50.00"),
        number="RE-2026-0003",
    )
    past_the_horizon = _document(
        profile,
        customer,
        due_date=date(2026, 12, 1),
        total_amount=Decimal("30.00"),
        open_amount=Decimal("30.00"),
        number="RE-2026-0004",
    )
    without_due_date = _document(
        profile,
        customer,
        due_date=None,
        total_amount=Decimal("20.00"),
        open_amount=Decimal("20.00"),
        number="RE-2026-0005",
    )
    db_session.add_all([overdue, due_in_first_week, due_in_second_week, past_the_horizon, without_due_date])
    await db_session.commit()
    headers = await _headers(db_session, "liquidity-buckets", READ_AND_FINANCE)

    response = await async_client.get(
        f"{BASE}/liquidity-forecast",
        headers=headers,
        params={"as_of": "2026-07-20", "horizon_days": 90},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["as_of"] == "2026-07-20"
    assert body["horizon_days"] == 90
    assert body["bucket_days"] == 7
    assert body["payments_included"] is True
    assert body["item_count"] == 5
    assert len(body["currencies"]) == 1
    forecast = body["currencies"][0]
    assert forecast["currency"] == "EUR"
    assert forecast["open_total"] == "319.00"
    assert forecast["overdue_total"] == "119.00"
    assert forecast["overdue_item_count"] == 1
    assert forecast["expected_within_horizon"] == "150.00"
    assert forecast["expected_beyond_horizon"] == "30.00"
    assert forecast["no_due_date_total"] == "20.00"
    assert forecast["no_due_date_count"] == 1
    buckets = forecast["buckets"]
    assert len(buckets) == 13
    assert buckets[0] == {
        "index": 0,
        "start_date": "2026-07-20",
        "end_date": "2026-07-26",
        "item_count": 2,
        "open_amount": "219.00",
        "overdue_amount": "119.00",
        "shifted_item_count": 0,
    }
    assert buckets[1]["start_date"] == "2026-07-27"
    assert buckets[1]["open_amount"] == "50.00"
    assert buckets[1]["item_count"] == 1
    assert buckets[1]["overdue_amount"] == "0.00"
    assert buckets[12]["start_date"] == "2026-10-12"
    assert buckets[12]["end_date"] == "2026-10-17"
    assert sum(Decimal(bucket["open_amount"]) for bucket in buckets) == Decimal("269.00")


async def test_a_shorter_horizon_drops_the_later_buckets_into_the_remainder(async_client, db_session):
    profile = await _profile(db_session, "Short horizon profile")
    customer = await _customer(db_session, "Kurz GmbH")
    db_session.add_all(
        [
            _document(profile, customer, due_date=date(2026, 7, 22)),
            _document(
                profile,
                customer,
                due_date=date(2026, 8, 20),
                total_amount=Decimal("42.00"),
                open_amount=Decimal("42.00"),
                number="RE-2026-0002",
            ),
        ]
    )
    await db_session.commit()
    headers = await _headers(db_session, "liquidity-short-horizon", READ_AND_FINANCE)

    response = await async_client.get(
        f"{BASE}/liquidity-forecast",
        headers=headers,
        params={"as_of": "2026-07-20", "horizon_days": 30},
    )

    assert response.status_code == 200, response.text
    forecast = response.json()["currencies"][0]
    assert len(forecast["buckets"]) == 5
    assert forecast["buckets"][-1]["end_date"] == "2026-08-18"
    assert forecast["expected_within_horizon"] == "119.00"
    assert forecast["expected_beyond_horizon"] == "42.00"


async def test_currencies_stay_on_their_own_line(async_client, db_session):
    profile = await _profile(db_session, "Two currency profile")
    customer = await _customer(db_session, "Zwei Währungen GmbH")
    db_session.add_all(
        [
            _document(profile, customer, open_amount=Decimal("119.00")),
            _document(
                profile,
                customer,
                currency="USD",
                total_amount=Decimal("200.00"),
                open_amount=Decimal("200.00"),
                number="RE-2026-0002",
            ),
        ]
    )
    await db_session.commit()
    headers = await _headers(db_session, "liquidity-currencies", READ_AND_FINANCE)

    response = await async_client.get(
        f"{BASE}/liquidity-forecast",
        headers=headers,
        params={"as_of": "2026-07-20"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert [entry["currency"] for entry in body["currencies"]] == ["EUR", "USD"]
    assert [entry["open_total"] for entry in body["currencies"]] == ["119.00", "200.00"]
    assert body["item_count"] == 2


async def test_a_settled_item_expects_nothing(async_client, db_session):
    profile = await _profile(db_session, "Settled profile")
    customer = await _customer(db_session, "Bezahlt GmbH")
    db_session.add_all(
        [
            _document(profile, customer),
            _document(
                profile,
                customer,
                payment_status="paid",
                total_amount=Decimal("0.00"),
                open_amount=Decimal("0.00"),
                number="RE-2026-0002",
            ),
        ]
    )
    await db_session.commit()
    headers = await _headers(db_session, "liquidity-settled", READ_AND_FINANCE)

    response = await async_client.get(
        f"{BASE}/liquidity-forecast",
        headers=headers,
        params={"as_of": "2026-07-20"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["item_count"] == 1
    assert body["currencies"][0]["open_total"] == "119.00"


async def test_the_payment_shares_need_the_payment_permission(async_client, db_session):
    profile = await _profile(db_session, "Payment share profile")
    customer = await _customer(db_session, "Teilzahlung GmbH")
    document = _document(profile, customer, payment_status="partially_paid", open_amount=Decimal("19.00"))
    db_session.add(document)
    await db_session.flush()
    db_session.add(
        DocumentPayment(
            document_id=document.id,
            amount=Decimal("100.00"),
            currency="EUR",
            paid_at=date(2026, 7, 10),
            method="bank_transfer",
        )
    )
    await db_session.commit()
    reader = await _headers(db_session, "liquidity-reader", ["commercial_documents:read"])
    finance = await _headers(db_session, "liquidity-finance", READ_AND_FINANCE)
    params = {"as_of": "2026-07-20"}

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        without_payments = await async_client.get(f"{BASE}/liquidity-forecast", headers=reader, params=params)
        with_payments = await async_client.get(f"{BASE}/liquidity-forecast", headers=finance, params=params)

    assert without_payments.status_code == 200, without_payments.text
    assert without_payments.json()["payments_included"] is False
    assert without_payments.json()["currencies"][0]["payments"] is None
    assert without_payments.json()["currencies"][0]["open_total"] == "19.00"
    assert with_payments.status_code == 200, with_payments.text
    assert with_payments.json()["payments_included"] is True
    assert with_payments.json()["currencies"][0]["payments"] == {
        "paid_amount": "100.00",
        "discount_total": "0.00",
    }


async def test_the_forecast_can_be_narrowed_to_one_profile(async_client, db_session):
    mine = await _profile(db_session, "Forecast profile")
    other = await _profile(db_session, "Foreign profile")
    customer = await _customer(db_session, "Profil GmbH")
    db_session.add_all(
        [
            _document(mine, customer),
            _document(other, customer, number="RE-2026-0002"),
        ]
    )
    await db_session.commit()
    headers = await _headers(db_session, "liquidity-profile", READ_AND_FINANCE)

    response = await async_client.get(
        f"{BASE}/liquidity-forecast",
        headers=headers,
        params={"as_of": "2026-07-20", "business_profile_id": mine.id},
    )
    foreign = await async_client.get(
        f"{BASE}/liquidity-forecast",
        headers=headers,
        params={"as_of": "2026-07-20", "business_profile_id": 999_999},
    )

    assert response.status_code == 200, response.text
    assert response.json()["item_count"] == 1
    assert response.json()["currencies"][0]["open_total"] == "119.00"
    assert foreign.status_code == 200, foreign.text
    assert foreign.json()["item_count"] == 0
    assert foreign.json()["currencies"] == []


async def test_a_horizon_outside_the_limits_is_refused(async_client, db_session):
    headers = await _headers(db_session, "liquidity-horizon", READ_AND_FINANCE)

    too_short = await async_client.get(f"{BASE}/liquidity-forecast", headers=headers, params={"horizon_days": 0})
    too_long = await async_client.get(f"{BASE}/liquidity-forecast", headers=headers, params={"horizon_days": 731})

    assert too_short.status_code == 422, too_short.text
    assert too_long.status_code == 422, too_long.text


async def _settled_document(
    db_session,
    profile,
    customer,
    *,
    due: date,
    paid: date,
    number: str,
) -> None:
    """Add one closed document whose payment tells how late this customer pays."""
    document = _document(
        profile,
        customer,
        payment_status="paid",
        issue_date=due - timedelta(days=14),
        due_date=due,
        open_amount=Decimal("0.00"),
        number=number,
    )
    db_session.add(document)
    await db_session.flush()
    db_session.add(
        DocumentPayment(
            document_id=document.id,
            amount=Decimal("119.00"),
            currency="EUR",
            paid_at=paid,
            method="bank_transfer",
        )
    )


async def _history_of_late_payments(db_session, profile, customer, *, delay: int, count: int = 3) -> None:
    """Give a customer a payment history that is consistently ``delay`` days late."""
    for index in range(count):
        due = date(2026, 1, 10) + timedelta(days=30 * index)
        await _settled_document(
            db_session,
            profile,
            customer,
            due=due,
            paid=due + timedelta(days=delay),
            number=f"RE-2026-10{index:02d}",
        )


async def test_a_known_late_payer_moves_the_expected_week_but_not_the_amount(async_client, db_session):
    profile = await _profile(db_session, "Behaviour profile")
    customer = await _customer(db_session, "Spaetzahler GmbH")
    await _history_of_late_payments(db_session, profile, customer, delay=10)
    db_session.add(
        _document(
            profile,
            customer,
            due_date=date(2026, 7, 25),
            open_amount=Decimal("100.00"),
            total_amount=Decimal("100.00"),
            number="RE-2026-2001",
        )
    )
    await db_session.commit()
    headers = await _headers(db_session, "liquidity-behaviour", READ_AND_FINANCE)

    response = await async_client.get(f"{BASE}/liquidity-forecast", headers=headers, params={"as_of": "2026-07-20"})

    assert response.status_code == 200, response.text
    forecast = response.json()["currencies"][0]
    assert forecast["payment_behaviour_applied"] is True
    assert forecast["shifted_item_count"] == 1
    assert forecast["overdue_total"] == "0.00"
    assert forecast["open_total"] == "100.00"
    assert forecast["expected_within_horizon"] == "100.00"
    buckets = forecast["buckets"]
    # Due on 25 July, ten days late in the history: the money lands two weeks on.
    assert buckets[0]["open_amount"] == "0.00"
    assert buckets[0]["item_count"] == 0
    assert buckets[0]["shifted_item_count"] == 0
    assert buckets[2]["start_date"] == "2026-08-03"
    assert buckets[2]["open_amount"] == "100.00"
    assert buckets[2]["item_count"] == 1
    assert buckets[2]["shifted_item_count"] == 1


async def test_a_thin_history_keeps_the_due_date(async_client, db_session):
    profile = await _profile(db_session, "Thin history profile")
    customer = await _customer(db_session, "Zwei Belege GmbH")
    await _history_of_late_payments(db_session, profile, customer, delay=10, count=2)
    db_session.add(
        _document(
            profile,
            customer,
            due_date=date(2026, 7, 25),
            open_amount=Decimal("100.00"),
            total_amount=Decimal("100.00"),
            number="RE-2026-2001",
        )
    )
    await db_session.commit()
    headers = await _headers(db_session, "liquidity-thin-history", READ_AND_FINANCE)

    response = await async_client.get(f"{BASE}/liquidity-forecast", headers=headers, params={"as_of": "2026-07-20"})

    assert response.status_code == 200, response.text
    forecast = response.json()["currencies"][0]
    assert forecast["payment_behaviour_applied"] is False
    assert forecast["shifted_item_count"] == 0
    assert forecast["buckets"][0]["open_amount"] == "100.00"
    assert forecast["buckets"][0]["item_count"] == 1
    assert forecast["buckets"][0]["shifted_item_count"] == 0


async def test_overdue_money_can_be_pushed_past_the_horizon(async_client, db_session):
    profile = await _profile(db_session, "Late payer profile")
    customer = await _customer(db_session, "Sehr spaet GmbH")
    await _history_of_late_payments(db_session, profile, customer, delay=60)
    db_session.add(_document(profile, customer, due_date=date(2026, 7, 1), number="RE-2026-2001"))
    await db_session.commit()
    headers = await _headers(db_session, "liquidity-pushed-out", READ_AND_FINANCE)

    response = await async_client.get(
        f"{BASE}/liquidity-forecast",
        headers=headers,
        params={"as_of": "2026-07-20", "horizon_days": 30},
    )

    assert response.status_code == 200, response.text
    forecast = response.json()["currencies"][0]
    assert forecast["overdue_total"] == "119.00"
    assert forecast["overdue_item_count"] == 1
    assert forecast["overdue_within_horizon"] == "0.00"
    assert forecast["overdue_beyond_horizon"] == "119.00"
    assert forecast["expected_within_horizon"] == "0.00"
    assert forecast["expected_beyond_horizon"] == "119.00"
    assert forecast["open_total"] == "119.00"
    assert sum(Decimal(bucket["open_amount"]) for bucket in forecast["buckets"]) == Decimal("0.00")


async def test_the_payment_history_needs_the_payment_permission(async_client, db_session):
    profile = await _profile(db_session, "Behaviour permission profile")
    customer = await _customer(db_session, "Ohne Einsicht GmbH")
    await _history_of_late_payments(db_session, profile, customer, delay=10)
    db_session.add(
        _document(
            profile,
            customer,
            due_date=date(2026, 7, 25),
            open_amount=Decimal("100.00"),
            total_amount=Decimal("100.00"),
            number="RE-2026-2001",
        )
    )
    await db_session.commit()
    reader = await _headers(db_session, "liquidity-behaviour-reader", ["commercial_documents:read"])
    finance = await _headers(db_session, "liquidity-behaviour-finance", READ_AND_FINANCE)
    params = {"as_of": "2026-07-20"}

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        without = await async_client.get(f"{BASE}/liquidity-forecast", headers=reader, params=params)
        with_payments = await async_client.get(f"{BASE}/liquidity-forecast", headers=finance, params=params)

    assert without.status_code == 200, without.text
    plain = without.json()["currencies"][0]
    assert plain["payment_behaviour_applied"] is False
    assert plain["shifted_item_count"] == 0
    assert plain["buckets"][0]["open_amount"] == "100.00"
    assert plain["payments"] is None
    assert with_payments.status_code == 200, with_payments.text
    shifted = with_payments.json()["currencies"][0]
    assert shifted["payment_behaviour_applied"] is True
    assert shifted["buckets"][2]["open_amount"] == "100.00"
