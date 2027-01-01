"""Dunning ladder: which stage is next, when it is due and raising it once."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from backend.app.services.dunning import (
    DunningError,
    _interest,
    _status,
    dunning_status,
    kind_for_level,
)


def _stage(level: int, wait_days: int, *, fee: str = "5.00", interest: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        level=level,
        wait_days=wait_days,
        fee=Decimal(fee),
        charge_interest=interest,
        new_due_days=14,
        escalation_hint=None,
    )


def _policy(*stages: SimpleNamespace, enabled: bool = True) -> SimpleNamespace:
    return SimpleNamespace(enabled=enabled, annual_interest_rate=Decimal("9.0000"), stages=list(stages))


def _document(**overrides) -> SimpleNamespace:
    fields = {
        "id": 1,
        "payment_status": "unpaid",
        "open_amount": Decimal("119.00"),
        "total_amount": Decimal("119.00"),
        "due_date": date(2026, 7, 1),
        "technical_status": "issued",
        "document_type": "invoice",
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _notice(level: int, raised_on: date) -> SimpleNamespace:
    return SimpleNamespace(level=level, raised_on=raised_on, notice_document_id=None)


def test_the_first_stage_is_a_reminder_and_every_later_stage_a_notice():
    assert kind_for_level(1) == "payment_reminder"
    assert kind_for_level(2) == "dunning_notice"
    assert kind_for_level(5) == "dunning_notice"


def test_a_clean_ladder_names_the_first_stage_as_due():
    status = _status(_document(), _policy(_stage(1, 7), _stage(2, 7)), [], date(2026, 7, 20))

    assert status.current_level == 0
    assert status.next_level == 1
    assert status.next_kind == "payment_reminder"
    assert status.due_now is True
    assert status.blocked_reason is None
    assert status.overdue_days == 19


def test_a_stage_inside_its_deadline_is_not_due_yet():
    status = _status(
        _document(due_date=date(2026, 7, 18)),
        _policy(_stage(1, 7)),
        [],
        date(2026, 7, 20),
    )

    assert status.due_now is False
    assert status.blocked_reason == "deadline_not_reached"


def test_the_deadline_runs_from_the_last_raised_stage():
    status = _status(
        _document(due_date=date(2026, 6, 1)),
        _policy(_stage(1, 7), _stage(2, 10)),
        [_notice(1, date(2026, 7, 15))],
        date(2026, 7, 20),
    )

    assert status.current_level == 1
    assert status.next_level == 2
    assert status.next_kind == "dunning_notice"
    assert status.due_now is False
    assert status.blocked_reason == "deadline_not_reached"


def test_a_document_without_a_stage_has_nothing_to_raise():
    status = _status(_document(), _policy(), [], date(2026, 7, 20))

    assert status.stages == []
    assert status.next_level is None
    assert status.blocked_reason == "no_dunning_stages"


def test_a_disabled_policy_grants_no_stages():
    status = _status(_document(), _policy(_stage(1, 7), enabled=False), [], date(2026, 7, 20))

    assert status.stages == []
    assert status.blocked_reason == "no_dunning_stages"


def test_a_settled_document_has_nothing_open():
    status = _status(_document(open_amount=Decimal("0.00")), _policy(_stage(1, 7)), [], date(2026, 7, 20))

    assert status.blocked_reason == "nothing_open"


def test_the_final_stage_leaves_no_successor():
    status = _status(
        _document(due_date=date(2026, 6, 1)),
        _policy(_stage(1, 7)),
        [_notice(1, date(2026, 6, 10))],
        date(2026, 7, 20),
    )

    assert status.next_level is None
    assert status.blocked_reason == "final_stage_reached"


def test_a_document_that_is_not_an_invoice_is_never_dunned():
    status = _status(
        _document(document_type="quotation"),
        _policy(_stage(1, 7)),
        [],
        date(2026, 7, 20),
    )

    assert status.blocked_reason == "document_not_dunnable"


def test_interest_only_accrues_when_the_stage_charges_it():
    policy = _policy(_stage(1, 7))

    assert _interest(_document(), _stage(1, 7), policy, 30) == Decimal("0.00")


def test_interest_follows_the_configured_rate_and_the_days_since_the_base_date():
    policy = _policy(_stage(1, 7))

    interest = _interest(_document(), _stage(1, 7, interest=True), policy, 365)

    assert interest == Decimal("10.71")


async def test_status_refuses_an_unknown_document(db_session):
    with pytest.raises(Exception) as failure:
        await dunning_status(db_session, 4711)

    assert "not found" in str(failure.value)


def test_dunning_errors_are_command_errors():
    assert issubclass(DunningError, ValueError)


def test_a_stage_without_wait_still_waits_for_the_due_date():
    status = _status(
        _document(due_date=date(2026, 7, 25)),
        _policy(_stage(1, 0)),
        [],
        date(2026, 7, 20),
    )

    assert status.due_now is False
    assert status.blocked_reason == "deadline_not_reached"


def test_a_document_without_a_due_date_has_no_boundary():
    status = _status(_document(due_date=None), _policy(_stage(1, 7)), [], date(2026, 7, 20))

    assert status.due_now is False
    assert status.blocked_reason == "no_due_date"


def test_a_type_the_catalogue_grants_no_reminder_is_never_dunned():
    status = _status(
        _document(document_type="advance_invoice"),
        _policy(_stage(1, 0)),
        [],
        date(2026, 7, 20),
    )

    assert status.blocked_reason == "document_not_dunnable"


def test_interest_uses_the_configured_rate_with_all_its_decimals():
    policy = SimpleNamespace(
        enabled=True,
        annual_interest_rate=Decimal("9.1250"),
        stages=[_stage(1, 7)],
    )

    interest = _interest(_document(open_amount=Decimal("100000.00")), _stage(1, 7, interest=True), policy, 365)

    assert interest == Decimal("9125.00")
