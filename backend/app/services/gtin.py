"""Global trade item numbers: what a barcode reads as, and whether it is one.

A GTIN identifies the article, not the spool: every spool of the same filament
carries the same number, which is exactly what makes it useful for recognising
an article from a scan. The check digit is part of the number, so a mistyped
digit is caught at the edge instead of becoming a lookup that finds nothing.

Supported are the lengths a filament box actually carries: GTIN-8 (EAN-8),
GTIN-12 (UPC-A), GTIN-13 (EAN-13) and GTIN-14 (carton). Shorter codes exist in
the wild but are not GTINs, so they are refused rather than padded.
"""

from __future__ import annotations

import re

GTIN_LENGTHS = (8, 12, 13, 14)

_SEPARATORS = re.compile(r"[\s\-_.]")
_NOT_A_DIGIT = re.compile(r"[^0-9]")


def normalize_gtin(value: str | None) -> str | None:
    """Return the bare digits of a scanned or typed code, or `None` when empty.

    Barcodes get typed with spaces and printed with hyphens, so the separators
    are dropped before anything is judged. Anything else that is not a digit is
    an error and not silently removed.
    """
    if value is None:
        return None
    digits = _SEPARATORS.sub("", value)
    if not digits:
        return None
    if _NOT_A_DIGIT.search(digits):
        raise ValueError("A GTIN contains digits only")
    return digits


def gtin_check_digit(digits: str) -> int:
    """Return the check digit the leading digits demand.

    Weights alternate 3 and 1 from the rightmost leading digit, which is the
    same rule for every GTIN length — that is why one implementation covers
    EAN-8 through GTIN-14.
    """
    total = 0
    for position, character in enumerate(reversed(digits)):
        weight = 3 if position % 2 == 0 else 1
        total += int(character) * weight
    return (10 - total % 10) % 10


def is_valid_gtin(value: str | None) -> bool:
    """Whether the value is a complete GTIN with a correct check digit."""
    try:
        digits = normalize_gtin(value)
    except ValueError:
        return False
    if digits is None or len(digits) not in GTIN_LENGTHS:
        return False
    return gtin_check_digit(digits[:-1]) == int(digits[-1])


__all__ = ["GTIN_LENGTHS", "gtin_check_digit", "is_valid_gtin", "normalize_gtin"]
