"""GTINs from a filament box: what is a number, and what merely looks like one."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.app.schemas.spool import SpoolCreate
from backend.app.services.gtin import gtin_check_digit, is_valid_gtin, normalize_gtin


@pytest.mark.parametrize(
    ("code", "length"),
    [
        ("96385074", 8),  # EAN-8
        ("036000291452", 12),  # UPC-A
        ("4006381333931", 13),  # EAN-13
    ],
)
def test_a_real_barcode_validates(code: str, length: int):
    assert len(code) == length
    assert is_valid_gtin(code)


def test_the_check_digit_is_the_one_printed_on_the_box():
    assert gtin_check_digit("400638133393") == 1
    assert gtin_check_digit("9638507") == 4
    assert gtin_check_digit("03600029145") == 2


def test_a_fourteen_digit_carton_number_is_a_gtin_too():
    # Built from the leading digits, so the case does not depend on a fixture
    # somebody typed from memory.
    leading = "1234567890123"
    code = f"{leading}{gtin_check_digit(leading)}"

    assert len(code) == 14
    assert is_valid_gtin(code)


@pytest.mark.parametrize(
    "code",
    [
        "4006381333932",  # one digit off
        "400638133393",  # a digit missing
        "40063813339311",  # too long
        "abcdefgh",  # not digits at all
        "",
        None,
    ],
)
def test_something_that_is_not_a_gtin_is_refused(code: str | None):
    assert not is_valid_gtin(code)


def test_a_typed_barcode_loses_its_separators():
    assert normalize_gtin(" 4006-3813 33931 ") == "4006381333931"
    assert normalize_gtin("4006_3813.3393_1") == "4006381333931"
    assert normalize_gtin("   ") is None
    assert normalize_gtin(None) is None


def test_a_letter_is_not_a_separator():
    with pytest.raises(ValueError):
        normalize_gtin("40063813X3931")


def test_a_spool_takes_a_gtin_from_the_form_and_keeps_the_digits():
    spool = SpoolCreate(material="PLA", gtin="4006 3813 33931")

    assert spool.gtin == "4006381333931"


def test_a_mistyped_gtin_does_not_reach_a_spool():
    with pytest.raises(ValidationError):
        SpoolCreate(material="PLA", gtin="4006381333932")


def test_no_gtin_stays_no_gtin():
    assert SpoolCreate(material="PLA", gtin="").gtin is None
