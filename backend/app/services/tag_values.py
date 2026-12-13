"""Checking and normalising the values a filament tag gives.

Tags come from many writers, so every value is checked before it becomes a
spool field: text trimmed and cut to the column size, colours as RRGGBBAA,
numbers from JSON numbers or numeric strings, out-of-range values dropped.
Adapted from Bambuddy #3720 (Paul Traina, aaceca5bd).
"""

import json
import math
import re

from backend.app.schemas.spool import MAX_EXTRA_COLOR_STOPS

_HEX_COLOUR = re.compile(r"[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?")

# Spool column sizes; the colour name is cut to Spoolman's 64 so Quick Add in
# Spoolman mode doesn't fail on it.
MAX_MATERIAL = 50
MAX_SUBTYPE = 50
MAX_BRAND = 100
MAX_COLOR_NAME = 64


class TagDecodeError(ValueError):
    """A record in a known format that holds nothing usable; the message says why."""


def json_object(payload: bytes) -> dict:
    """A JSON record's object. Raises TagDecodeError when it doesn't parse or isn't an object."""
    try:
        doc = json.loads(payload.decode("utf-8-sig"))  # some writers add a BOM
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise TagDecodeError("JSON record does not parse") from exc
    if not isinstance(doc, dict):
        raise TagDecodeError("JSON record is not an object")
    return doc


def text(value: object, limit: int) -> str | None:
    """Printable text, trimmed and cut to *limit*; control characters (NUL padding included) are dropped."""
    if not isinstance(value, str):
        return None
    cleaned = "".join(c for c in value if c.isprintable()).strip()[:limit].strip()
    return cleaned or None


def rgba_from_bytes(raw: bytes) -> str | None:
    """RRGGBBAA, or None for an unset (all-zero) colour."""
    return raw.hex().upper() if any(raw) else None


def rgba_from_hex(value: object) -> str | None:
    """RRGGBBAA from 6 or 8 hex digits, with or without '#'."""
    if not isinstance(value, str):
        return None
    digits = value.strip().removeprefix("#")
    if not _HEX_COLOUR.fullmatch(digits):
        return None
    if len(digits) == 6:
        digits += "FF"
    return digits.upper()


def extra_colors(colours: list[str | None]) -> str | None:
    """Gradient stops as Spool.extra_colors stores them: lowercase, comma-separated, capped by the inventory schema."""
    stops = [c.lower() for c in colours if c][:MAX_EXTRA_COLOR_STOPS]
    return ",".join(stops) or None


def number(value: object) -> float | None:
    """A number from a JSON number or a numeric string (OpenSpool stores strings)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        try:
            result = float(value)
        except OverflowError:  # a JSON integer too big for a float
            return None
    elif isinstance(value, str):
        if "_" in value:  # float() reads "1_000" as 1000
            return None
        try:
            result = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    return result if math.isfinite(result) else None


def temperature(value: float | None) -> int | None:
    """Whole degrees C, 1-500, or None."""
    if value is None:
        return None
    rounded = round(value)
    return rounded if 1 <= rounded <= 500 else None


def weight(value: float | None, *, max_grams: int = 65_535) -> int | None:
    """Whole grams within the supported range, or None."""
    if value is None:
        return None
    rounded = round(value)
    return rounded if 1 <= rounded <= max_grams else None


def diameter(value: float | None) -> float | None:
    if value is None or not 1.0 <= value <= 3.5:
        return None
    return round(value, 2)
