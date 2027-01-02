"""#884: PRINTOPS_PUBLIC_ORIGIN must be a bare http(s) origin.

The value replaces the request-derived host/scheme comparison in
``same_browser_origin``, so anything with a path, query, credentials or a
non-http scheme would silently never match; reject it at startup instead.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.app.core.config import Settings


@pytest.mark.unit
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://print.example.com", "https://print.example.com"),
        ("  https://print.example.com/  ", "https://print.example.com"),
        ("https://print.example.com:8443", "https://print.example.com:8443"),
        ("http://192.0.2.10:8000", "http://192.0.2.10:8000"),
        ("", ""),
        ("   ", ""),
    ],
)
def test_public_origin_is_normalised(value, expected):
    """Trailing slashes and surrounding blanks are trimmed; the origin is kept."""
    assert Settings(printops_public_origin=value).printops_public_origin == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    "value",
    [
        "print.example.com",  # no scheme — the browser would never send it
        "https://print.example.com/printops",  # path
        "https://print.example.com/?a=b",  # query
        "https://print.example.com/#top",  # fragment
        "https://user:pw@print.example.com",  # credentials
        "ftp://print.example.com",  # not a browser origin
        "https:///",  # no host
        "https://print.example.com:abc",  # unreadable port
        "https://print.example.com:65536",  # port out of range
        "https://print.example.com:0",  # port 0 is never an origin
        "null",
    ],
)
def test_other_values_are_rejected_at_startup(value):
    """Fail closed: a typo must stop the app, not silently disable the guard."""
    with pytest.raises(ValidationError):
        Settings(printops_public_origin=value)
