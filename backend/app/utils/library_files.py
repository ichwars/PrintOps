"""Canonical library-file classification helpers."""

import math
import re
from io import BytesIO
from pathlib import Path

from backend.app.utils.threemf_tools import inspect_3mf_gcode


def classify_file_type(filename: str, file_path: Path | str | None = None) -> str:
    """Classify readable 3MFs by content and fall back to the name otherwise."""
    lower = filename.lower()
    if lower.endswith(".3mf"):
        has_gcode = inspect_3mf_gcode(file_path) if file_path is not None else None
        if has_gcode is None:
            has_gcode = lower.endswith(".gcode.3mf")
        return "gcode.3mf" if has_gcode else "3mf"
    suffix = Path(lower).suffix
    return suffix[1:] if suffix else "unknown"


def is_sliced_file(filename: str, file_type: str | None = None) -> bool:
    """Return whether a library file carries printable G-code.

    The stored 3MF type takes precedence. Rows without a recognized type
    still support the filename convention.
    """
    normalized_type = (file_type or "").lower()
    if normalized_type in ("gcode", "gcode.3mf"):
        return True
    if normalized_type == "3mf":
        return False
    lower = filename.lower()
    return lower.endswith(".gcode") or lower.endswith(".gcode.3mf")


MAX_RAW_GCODE_BYTES = 64 * 1024 * 1024
_MAX_GCODE_LINE = 16 * 1024
_GCODE_LINE = re.compile(
    r"(?:N[0-9]+\s*)?(?:(?P<letter>[GMT])(?P<number>[0-9]{1,6}(?:\.[0-9]{1,4})?)(?=\s|[A-Z*]|$)"
    r"|(?P<macro>[A-Z_][A-Z0-9_]{0,62})(?=\s|$))",
    re.ASCII | re.IGNORECASE,
)
_EXTRUDER = re.compile(r"(?:^|\s)EXTRUDER=(extruder(?:[0-9]{1,6})?)(?=\s|$)", re.IGNORECASE)
_METADATA_KEYS = {
    "printer_model": "printer_model",
    "printer_settings_id": "printer_profile",
    "nozzle_diameter": "nozzle_diameters_mm",
    "filament_type": "filament_types",
    "filament used [g]": "filament_used_grams",
}


class RawGcodeError(ValueError):
    """The upload cannot be treated as bounded textual G-code."""


def _decimal_list(value: str) -> list[float] | None:
    parts = re.split(r"[,;]", value)
    if len(parts) > 16:
        return None
    try:
        result = [float(part) for part in parts]
    except (ValueError, OverflowError):
        return None
    return result if all(math.isfinite(number) and number >= 0 for number in result) else None


def _record_gcode_comment(comment: str, declared: dict, conflicts: set[str]) -> None:
    key, equals, value = comment.partition("=")
    field = _METADATA_KEYS.get(key.strip().lower())
    value = value.strip().strip('"')
    if not equals or not field or not value:
        return
    if len(value) > 500:
        conflicts.add(field)
        return
    if field in ("nozzle_diameters_mm", "filament_used_grams"):
        parsed = _decimal_list(value)
        if field == "nozzle_diameters_mm" and parsed is not None and not all(0 < item <= 5 for item in parsed):
            parsed = None
    elif field == "filament_types":
        parsed = [part.strip().strip('"') for part in value.split(";")]
        if len(parsed) > 16 or not all(0 < len(part) <= 64 for part in parsed):
            parsed = None
    else:
        parsed = value
    if parsed is None or (field in declared and declared[field] != parsed):
        conflicts.add(field)
        return
    declared[field] = parsed


def inspect_raw_gcode(content: bytes) -> dict:
    """Check text structure and collect declared hints without certifying a target profile."""
    if not 0 < len(content) <= MAX_RAW_GCODE_BYTES:
        raise RawGcodeError("Raw G-code must be between 1 byte and 64 MiB.")
    handle = BytesIO(content)
    if handle.read(3) != b"\xef\xbb\xbf":
        handle.seek(0)
    declared: dict = {}
    conflicts: set[str] = set()
    tools: set[str] = set()
    has_command = False
    while raw := handle.readline(_MAX_GCODE_LINE + 3):
        line_bytes = raw.removesuffix(b"\n").removesuffix(b"\r")
        if len(line_bytes) > _MAX_GCODE_LINE:
            raise RawGcodeError("Raw G-code contains a line longer than 16 KiB.")
        try:
            line = line_bytes.decode("utf-8").expandtabs(1)
        except UnicodeDecodeError:
            raise RawGcodeError("Raw G-code must contain valid UTF-8 text.") from None
        if line and not line.isprintable():
            raise RawGcodeError("Raw G-code contains a binary or control character.")
        command, separator, comment = line.partition(";")
        command = command.strip()
        if separator and not command:
            _record_gcode_comment(comment, declared, conflicts)
        if not command or (command.startswith("(") and command.endswith(")")):
            continue
        match = _GCODE_LINE.match(command)
        if match is None:
            raise RawGcodeError("Raw G-code contains an invalid command line.")
        letter = (match["letter"] or "").upper()
        has_command |= letter in ("G", "M")
        if letter == "T":
            tools.add("T" + match["number"])
        elif (match["macro"] or "").upper() == "ACTIVATE_EXTRUDER":
            extruder = _EXTRUDER.search(command[match.end() :])
            tools.add(extruder[1].lower() if extruder else "unknown-extruder")
        if len(tools) > 16:
            raise RawGcodeError("Raw G-code contains too many tool identifiers.")
    if not has_command:
        raise RawGcodeError("Raw G-code contains no numeric G-code or M-code commands.")
    return {
        "declared": {key: value for key, value in declared.items() if key not in conflicts},
        "conflicting_fields": sorted(conflicts),
        "observed_tools": sorted(tools),
    }
