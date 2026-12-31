"""Open-item figures: discount hints, overdue days and the totals behind them."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from backend.app.schemas.commercial_document import OpenItemRead
from backend.app.services.commercial_documents import _payment_status
from backend.app.services.open_items import _discount_hint, _discount_rule, summarise_by_customer


def _configuration(days, percent) -> SimpleNamespace:
    rule = {"days": days, "percent": percent}
    return SimpleNamespace(payment_policy=SimpleNamespace(early_payment_rules=[rule]))


def _document(**overrides) -> SimpleNamespace:
    fields = {
        "id": 1,
        "total_amount": Decimal("119.00"),
        "issue_date": date(2026, 7, 20),
        "due_date": date(2026, 8, 3),
        "currency": "EUR",
        "number": "RE-2026-0001",
        "document_type": "invoice",
        "business_profile_id": 1,
        "customer_id": 7,
        "payment_status": "unpaid",
        "open_amount": Decimal("119.00"),
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _item(**overrides) -> OpenItemRead:
    fields = {
        "document_id": 1,
        "document_number": "RE-2026-0001",
        "document_type": "invoice",
        "business_profile_id": 1,
        "customer_id": 7,
        "customer_name": "Atelier Nord GmbH",
        "issue_date": date(2026, 7, 20),
        "due_date": date(2026, 8, 3),
        "currency": "EUR",
        "total_amount": Decimal("119.00"),
        "paid_amount": Decimal("0.00"),
        "discount_total": Decimal("0.00"),
        "open_amount": Decimal("119.00"),
        "payment_status": "unpaid",
        "overdue_days": 0,
    }
    fields.update(overrides)
    return OpenItemRead(**fields)


def test_the_first_early_payment_rule_is_the_one_that_counts():
    assert _discount_rule(_configuration(10, "2.00")) == (10, Decimal("2.00"))


def test_a_missing_or_empty_rule_grants_no_discount():
    assert _discount_rule(None) is None
    assert _discount_rule(SimpleNamespace(payment_policy=None)) is None
    assert _discount_rule(SimpleNamespace(payment_policy=SimpleNamespace(early_payment_rules=[]))) is None
    assert _discount_rule(_configuration(0, "2.00")) is None
    assert _discount_rule(_configuration(10, "0")) is None


def test_the_discount_hint_names_deadline_amount_and_expiry():
    hint = _discount_hint(_document(), (10, Decimal("2.00")), date(2026, 7, 25))

    assert hint is not None
    assert hint.deadline == date(2026, 7, 30)
    assert hint.percent == Decimal("2.00")
    assert hint.amount == Decimal("2.38")
    assert hint.expired is False


def test_a_discount_hint_expires_after_its_deadline():
    hint = _discount_hint(_document(), (10, Decimal("2.00")), date(2026, 7, 31))

    assert hint is not None
    assert hint.expired is True


def test_a_document_without_an_issue_date_has_no_discount_hint():
    assert _discount_hint(_document(issue_date=None), (10, Decimal("2.00")), date(2026, 7, 25)) is None


def test_a_granted_discount_settles_the_open_amount_like_a_payment():
    status, open_amount = _payment_status(Decimal("119.00"), Decimal("100.00"), Decimal("19.00"))

    assert status == "paid"
    assert open_amount == Decimal("0.00")


def test_a_discount_alone_still_leaves_the_rest_open():
    status, open_amount = _payment_status(Decimal("119.00"), Decimal("0.00"), Decimal("19.00"))

    assert status == "partially_paid"
    assert open_amount == Decimal("100.00")


def test_nothing_settled_keeps_the_document_unpaid_with_its_full_amount():
    status, open_amount = _payment_status(Decimal("119.00"), Decimal("0.00"), Decimal("0.00"))

    assert status == "unpaid"
    assert open_amount == Decimal("119.00")


def test_the_customer_summary_adds_up_per_customer_and_currency():
    items = [
        _item(document_id=1, open_amount=Decimal("119.00"), overdue_days=12),
        _item(document_id=2, open_amount=Decimal("50.00")),
        _item(document_id=3, customer_id=8, customer_name="Zweite GmbH", open_amount=Decimal("20.00")),
        _item(document_id=4, currency="CHF", open_amount=Decimal("10.00")),
    ]

    summaries = summarise_by_customer(items)
    by_key = {(entry.customer_name, entry.currency): entry for entry in summaries}

    first = by_key[("Atelier Nord GmbH", "EUR")]
    assert first.item_count == 2
    assert first.overdue_count == 1
    assert first.open_amount == Decimal("169.00")
    assert first.overdue_amount == Decimal("119.00")
    assert by_key[("Zweite GmbH", "EUR")].open_amount == Decimal("20.00")
    assert by_key[("Atelier Nord GmbH", "CHF")].item_count == 1
    assert summaries[0].customer_name == "Atelier Nord GmbH"
