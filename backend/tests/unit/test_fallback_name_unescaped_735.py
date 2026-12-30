"""A title with "&" reaches PrintOps entity-encoded and is decoded (#735)."""

import pytest

from backend.app.services.fallback_archive_recovery import fallback_print_name
from backend.app.utils.filename import unescape_markup


@pytest.mark.parametrize(
    ("reported", "plain"),
    [
        ("HP & MP lamps", "HP & MP lamps"),
        ("HP &amp; MP lamps", "HP & MP lamps"),
        ("HP &amp;amp; MP lamps", "HP & MP lamps"),
        ("Hp+&amp;+Mana+potion+Lamps", "Hp+&+Mana+potion+Lamps"),
    ],
)
def test_entities_are_decoded_however_often_encoded(reported: str, plain: str):
    assert unescape_markup(reported) == plain


def test_a_name_without_entities_is_left_alone():
    assert unescape_markup("Health and Mana potion lamps") == "Health and Mana potion lamps"


@pytest.mark.parametrize(
    ("filename", "subtask_name", "expected"),
    [
        (
            "/data/Metadata/plate_2.gcode",
            "Hp+&amp;+Mana+potion+Lamps",
            "Hp+&+Mana+potion+Lamps",
        ),
        ("Hp+&amp;+Mana+potion+Lamps.gcode.3mf", None, "Hp+&+Mana+potion+Lamps"),
        (None, None, "Unknown Print"),
    ],
)
def test_the_archive_name_of_a_print_without_its_file_is_decoded(filename, subtask_name, expected):
    assert fallback_print_name(filename, subtask_name) == expected
