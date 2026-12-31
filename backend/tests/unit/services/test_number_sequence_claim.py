"""Reading an issued number back through the pattern that would have produced it."""

from __future__ import annotations

from datetime import date

import pytest

from backend.app.services.number_sequence import format_number
from backend.app.services.number_sequence_claim import parse_number


@pytest.mark.parametrize(
    ("pattern", "prefix", "number", "counter"),
    [
        ("{PREFIX}-{#####}", "RE", "RE-00471", 471),
        ("{PREFIX}-{####}", "RE", "RE-123456", 123456),
        ("{PREFIX}/{###}/{YYYY}", "RE", "RE/007/2026", 7),
        ("{YYYY}-{###}", "", "2026-001", 1),
    ],
)
def test_a_number_reads_back_to_the_counter_that_produced_it(pattern: str, prefix: str, number: str, counter: int):
    parsed = parse_number(pattern=pattern, prefix=prefix, number=number)

    assert parsed is not None
    assert parsed.counter == counter


def test_it_reads_back_what_format_number_writes():
    today = date(2026, 7, 20)
    pattern = "{PREFIX}-{YYMM}-{####}"

    written = format_number(pattern=pattern, prefix="RE", value=4711, effective_date=today)
    parsed = parse_number(pattern=pattern, prefix="RE", number=written)

    assert written == "RE-2607-4711"
    assert parsed is not None
    assert (parsed.counter, parsed.year, parsed.month) == (4711, 2026, 7)


def test_a_yearly_pattern_carries_its_year():
    parsed = parse_number(pattern="{PREFIX}-{YYYY}-{###}", prefix="RE", number="RE-1987-0001")

    assert parsed is not None
    assert (parsed.counter, parsed.year, parsed.month) == (1, 1987, None)


@pytest.mark.parametrize(
    "number",
    ["AN-2026-0007", "RE-2026-7", "RE-2026-", "", "RE-2026-0007-x", "re-2026-0007"],
)
def test_something_else_is_not_claimed(number: str):
    assert parse_number(pattern="{PREFIX}-{YYYY}-{####}", prefix="RE", number=number) is None


def test_a_month_that_cannot_exist_is_not_a_number():
    assert parse_number(pattern="{PREFIX}-{YYMM}-{###}", prefix="RE", number="RE-2613-001") is None


def test_a_pattern_that_repeats_the_year_reads_back():
    # The pattern validator accepts a repeated token, so the reader must too.
    parsed = parse_number(pattern="{YYYY}-{YYYY}-{###}", prefix="", number="2026-2026-001")

    assert parsed is not None
    assert (parsed.counter, parsed.year) == (1, 2026)


def test_year_zero_is_not_a_number_printops_could_have_written():
    # `reserve_number` refuses period `0000`, so claiming it would wedge the
    # sequence in a state it cannot count from.
    assert parse_number(pattern="{YYYY}-{###}", prefix="", number="0000-471") is None
