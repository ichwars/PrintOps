"""Pure helper functions for Spoolman spool mapping.

No heavy dependencies — importable in unit tests without the full backend stack.
"""

from __future__ import annotations

import json
import logging
import math
import re
from datetime import datetime
from typing import Any

from typing_extensions import TypedDict

from backend.app.api.routes._url_safety import assert_safe_lan_service_url
from backend.app.services.spoolman import BAMBU_WEIGHT_USED_BASELINE_KEY
from backend.app.services.spoolman_costs import cost_per_kg_from_spoolman_full_price, spoolman_usage_cost
from backend.app.services.spoolman_weights import spoolman_net_weight, spoolman_price_weight, spoolman_tare
from backend.app.utils.local_time import to_naive_utc
from backend.app.utils.spoolman_filament_name import split_spoolman_filament_name

logger = logging.getLogger(__name__)


class MappedSpoolFields(TypedDict):
    """Full shape of the dict returned by _map_spoolman_spool (InventorySpool-compatible)."""

    id: int
    material: str | None
    subtype: str | None
    brand: str | None
    color_name: str | None
    color_name_is_synthesized: bool
    rgba: str | None
    label_weight: int | None
    core_weight: int | None
    core_weight_is_inherited: bool
    core_weight_catalog_id: None
    weight_used: float | None
    weight_used_baseline: float | None
    usage_reset_baseline: float
    weight_locked: bool
    last_scale_weight: None
    last_weighed_at: None
    slicer_filament: None
    slicer_filament_name: str | None
    nozzle_temp_min: int | None
    nozzle_temp_max: None
    note: str | None
    added_full: None
    last_used: str | None
    last_dried_at: str | None
    last_dried_temp: int | None
    last_dried_hours: float | None
    first_used_at: str | None
    encode_time: str | None
    tag_uid: str | None
    tray_uuid: str | None
    data_origin: str | None
    tag_type: str | None
    archived_at: str | None
    created_at: str | None  # None when Spoolman spool has no registered timestamp
    updated_at: str | None
    cost_per_kg: float | None
    effective_cost_per_kg: float | None
    storage_location: str | None
    location_id: int | None
    k_profiles: list[Any]


class NormalizedVendorRef(TypedDict):
    """Vendor reference embedded in a NormalizedFilament."""

    id: int
    name: str


class NormalizedFilament(TypedDict):
    """Normalised Spoolman filament dict returned by the /filaments catalog endpoint."""

    id: int
    name: str
    material: str | None
    subtype: str | None
    color_hex: str | None
    color_name: str | None
    weight: int | None
    spool_weight: float | None
    vendor: NormalizedVendorRef | None


def assert_safe_spoolman_url(url: str) -> None:
    """Raise ValueError if *url* should be blocked as an SSRF risk.

    Thin wrapper over the shared LAN-service policy. Kept as a named function
    because the "Spoolman URL ..." wording in errors is user-facing.
    """
    assert_safe_lan_service_url(url, label="Spoolman URL")


_COLOR_HEX_RE = re.compile(r"^[0-9A-Fa-f]{6}$")
_TAG_HEX_RE = re.compile(r"^[0-9A-F]+$")


def _safe_int(value: object, fallback: int) -> int:
    """Convert value to int, returning fallback for None/NaN/Inf/non-numeric."""
    try:
        f = float(value)  # type: ignore[arg-type]
        if math.isfinite(f):
            return int(f)
    except (TypeError, ValueError):
        pass
    return fallback


def _safe_float(value: object, fallback: float) -> float:
    """Convert value to float, returning fallback for None/NaN/Inf/non-numeric."""
    try:
        f = float(value)  # type: ignore[arg-type]
        if math.isfinite(f):
            return f
    except (TypeError, ValueError):
        pass
    return fallback


def _safe_optional_float(value: object) -> float | None:
    """Convert value to finite float, or None if missing/NaN/Infinite/non-numeric.

    Used for optional monetary fields (price) to prevent Infinity/NaN from
    reaching JSON serialisation, which raises ValueError with allow_nan=False.
    """
    if value is None:
        return None
    try:
        f = float(value)  # type: ignore[arg-type]
        if math.isfinite(f):
            return f
    except (TypeError, ValueError):
        pass
    return None


def _extract_extra_str(extra: dict, key: str, *, default: str = "") -> str:
    """Read a Spoolman extra string while preserving an explicitly empty value.

    Spoolman normally stores JSON-encoded strings. Accept legacy bare strings
    and use the default when the key is absent or its value is not a string.
    """
    raw = extra.get(key)
    if not isinstance(raw, str):
        return default
    try:
        decoded = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        # Tolerate bare-string values written without JSON encoding.
        return raw
    return decoded if isinstance(decoded, str) else default


def _extract_extra_float(extra: dict, key: str) -> float | None:
    """Read finite numbers from either Spoolman JSON text or legacy numeric extras."""
    value = extra.get(key)
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return None
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


BAMBU_LAST_DRIED_AT_KEY = "bambu_last_dried_at"
BAMBU_LAST_DRIED_TEMP_KEY = "bambu_last_dried_temp"
BAMBU_LAST_DRIED_HOURS_KEY = "bambu_last_dried_hours"


def spoolman_last_dried_at(extra: dict) -> datetime | None:
    value = _extract_extra_str(extra, BAMBU_LAST_DRIED_AT_KEY)
    try:
        return to_naive_utc(datetime.fromisoformat(value)) if value else None
    except ValueError:
        return None


def _map_spoolman_spool(spool: dict) -> MappedSpoolFields:
    """Convert a raw Spoolman spool dict to the InventorySpool-compatible format.

    Fields not supported by Spoolman (k_profiles, slicer_filament, …) are
    returned as None / empty so the frontend can still render them without
    errors.  The ``data_origin`` field is set to ``"spoolman"`` so UI code can
    distinguish these spools from local ones.
    """
    raw_id = spool.get("id")
    if raw_id is None:
        raise ValueError("Spoolman spool is missing required 'id' field")
    try:
        spool_id: int = int(raw_id)
    except (TypeError, ValueError):
        raise ValueError(f"Spoolman spool 'id' is not a valid integer: {raw_id!r}")
    if spool_id <= 0:
        raise ValueError(f"Spoolman spool 'id' must be a positive integer, got {spool_id}")

    filament: dict = spool.get("filament") or {}
    if not filament:
        logger.warning(
            "Spoolman spool %s has no filament data — all filament fields will use defaults",
            spool_id,
        )
    vendor: dict = filament.get("vendor") or {}
    extra: dict = spool.get("extra") or {}

    # RFID tags are stored as JSON-encoded strings in Spoolman extra fields.
    # Newer PrintOps versions preserve Bambu Lab's two hardware identifiers
    # separately while still reading the legacy extra.tag fallback.
    raw_tray_uuid: str = _extract_extra_str(extra, "bambu_tray_uuid").upper()
    raw_tag_uid: str = _extract_extra_str(extra, "bambu_tag_uid").upper()
    raw_tag: str = _extract_extra_str(extra, "tag").upper()

    # 32-char hex → Bambu Lab tray UUID; 8–30-char hex → NFC tag UID.
    # Accepting the full realistic UID range (4-byte = 8 chars, 7-byte = 14 chars,
    # 10-byte = 20 chars) avoids silently dropping valid SpoolBuddy-written tags.
    _raw_tag_is_hex = bool(_TAG_HEX_RE.match(raw_tag))
    _raw_tag_uid_is_hex = bool(_TAG_HEX_RE.match(raw_tag_uid))
    _raw_tray_uuid_is_hex = bool(_TAG_HEX_RE.match(raw_tray_uuid))
    tag_uid = raw_tag_uid if _raw_tag_uid_is_hex and 8 <= len(raw_tag_uid) <= 30 else None
    tray_uuid = raw_tray_uuid if _raw_tray_uuid_is_hex and len(raw_tray_uuid) == 32 else None
    if tag_uid is None and _raw_tag_is_hex and 8 <= len(raw_tag) <= 30:
        tag_uid = raw_tag
    if tray_uuid is None and _raw_tag_is_hex and len(raw_tag) == 32:
        tray_uuid = raw_tag

    material: str = (filament.get("material") or "").strip()
    filament_name: str = (filament.get("name") or "").strip()
    subtype, name_color = split_spoolman_filament_name(material, filament_name)

    # Colour: validate as 6-char hex; fall back to neutral grey for invalid values
    raw_color = (filament.get("color_hex") or "").upper().removeprefix("#")
    color_hex: str = raw_color if _COLOR_HEX_RE.match(raw_color) else "808080"
    rgba: str = color_hex + "FF"

    label_weight: int = _safe_int(spoolman_net_weight(spool), 1000)
    real_used_weight: float = _safe_float(spool.get("used_weight"), 0.0)
    # Parity with internal mode (#1390): the InventorySpool shape lets the
    # frontend compute `remaining = label_weight - weight_used` and
    # `consumed = weight_used - weight_used_baseline`. Map Spoolman's two
    # independent fields (used_weight, remaining_weight) onto that shape:
    #   weight_used = label_weight - remaining_weight  (so remaining matches)
    #   baseline    = weight_used - used_weight        (so consumed matches)
    # When remaining_weight is unset (legacy spools, or filament linked but
    # never primed), fall back to the old behaviour: weight_used =
    # used_weight, baseline = 0.
    stored_baseline = max(0.0, _extract_extra_float(extra, BAMBU_WEIGHT_USED_BASELINE_KEY) or 0.0)
    remaining_raw = spool.get("remaining_weight")
    if remaining_raw is not None:
        remaining_weight: float = _safe_float(remaining_raw, 0.0)
        used_weight: float = max(0.0, float(label_weight) - remaining_weight)
        weight_used_baseline: float = max(0.0, used_weight - real_used_weight + stored_baseline)
    else:
        used_weight = real_used_weight
        weight_used_baseline = stored_baseline
    weight_used_baseline = min(weight_used_baseline, used_weight)

    # Archived state – Spoolman uses a boolean ``archived`` field
    archived: bool = spool.get("archived", False)
    archived_at: str | None = None
    if archived:
        archived_at = spool.get("last_used") or spool.get("registered") or "1970-01-01T00:00:00Z"

    created_at: str | None = spool.get("registered") or None

    # Spoolman has no `color_name` field on Filament — confirmed against the
    # FilamentUpdateParameters schema in 0.23.1: name/vendor_id/material/price/
    # density/diameter/weight/spool_weight/article_number/comment/extruder_temp/
    # bed_temp/color_hex/multi_color_hexes/multi_color_direction/external_id/
    # extra, no color_name (#1357). The previous attempt (b8e350c3) was
    # PATCHing a key Spoolman silently discards, which is why color_name
    # never actually persisted from the user's edits.
    #
    # We persist it ourselves under spool.extra.bambu_color_name (JSON-encoded
    # string, same pattern as bambu_slicer_filament). Read order:
    #   1. spool.extra.bambu_color_name (the canonical store)
    #   2. filament.color_name (forward-compat — picks up the value if a
    #      future Spoolman release adds the field, or if an admin populated
    #      it via a custom extra-field they registered themselves)
    #   3. the colour from a product name, unless the canonical field was cleared
    #   4. subtype (synth fallback so the inventory list isn't a sea of
    #      "Unknown color" entries on installs with neither field set)
    #
    # color_name_is_synthesized = True only when we fell back to subtype.
    # The edit form uses it to leave the input blank, so the user doesn't
    # round-trip the synth value back as if they had set it.
    extra_color_name = _extract_extra_str(extra, "bambu_color_name") or None
    explicitly_cleared = extra.get("bambu_color_name") in ("", '""')
    stored_color_name = extra_color_name or filament.get("color_name") or (None if explicitly_cleared else name_color)
    color_name: str | None = stored_color_name or subtype or None
    color_name_is_synthesized: bool = stored_color_name is None and color_name is not None

    nozzle_temp_raw = filament.get("settings_extruder_temp")
    nozzle_temp_min: int | None = _safe_int(nozzle_temp_raw, 0) or None

    dried_at = spoolman_last_dried_at(extra)
    drying_temp = _extract_extra_float(extra, BAMBU_LAST_DRIED_TEMP_KEY) if dried_at is not None else None
    drying_hours = _extract_extra_float(extra, BAMBU_LAST_DRIED_HOURS_KEY) if dried_at is not None else None
    return {
        "id": spool_id,
        "material": material,
        "subtype": subtype,
        "color_name": color_name,
        "color_name_is_synthesized": color_name_is_synthesized,
        "rgba": rgba,
        "brand": vendor.get("name") or None,
        "label_weight": label_weight,
        "core_weight": _safe_int(spoolman_tare(spool)[0], 250),
        "core_weight_is_inherited": spool.get("spool_weight") is None,
        "core_weight_catalog_id": None,
        "weight_used": used_weight,
        "weight_used_baseline": weight_used_baseline,
        "usage_reset_baseline": stored_baseline,
        "weight_locked": False,
        "last_scale_weight": None,
        "last_weighed_at": None,
        # BambuStudio slicer preset — Spoolman has no native field, so the
        # update endpoint persists these under bambu_slicer_filament[_name]
        # in the spool's extra dict. Values are JSON-encoded strings; an
        # empty string ("") means cleared. Use the Spoolman filament name
        # as a legacy fallback when there is no stored preset name.
        "slicer_filament": (_extract_extra_str(extra, "bambu_slicer_filament") or None),
        "slicer_filament_name": _extract_extra_str(extra, "bambu_slicer_filament_name", default=filament_name) or None,
        "nozzle_temp_min": nozzle_temp_min,
        "nozzle_temp_max": None,
        "note": spool.get("comment") or None,
        "added_full": None,
        "last_used": spool.get("last_used"),
        "last_dried_at": dried_at.isoformat() if dried_at is not None else None,
        "last_dried_temp": round(drying_temp) if drying_temp is not None and drying_temp > 0 else None,
        "last_dried_hours": drying_hours if drying_hours is not None and drying_hours >= 0 else None,
        "first_used_at": spool.get("first_used"),
        # encode_time semantics differ: local records NFC write time; Spoolman first_used
        # records first print use — different events; using first_used as best available proxy.
        "encode_time": spool.get("first_used"),
        "tag_uid": tag_uid,
        "tray_uuid": tray_uuid,
        "data_origin": "spoolman",
        "tag_type": "spoolman",
        "archived_at": archived_at,
        "created_at": created_at,
        # Spoolman has no updated_at field; use registered timestamp as best available proxy
        "updated_at": created_at,
        "cost_per_kg": cost_per_kg_from_spoolman_full_price(spool.get("price"), spoolman_price_weight(spool)),
        "effective_cost_per_kg": spoolman_usage_cost(spool, 1000),
        "storage_location": spool.get("location") or None,
        "location_id": None,
        "k_profiles": [],
    }


def _spoolman_is_enabled(settings: dict[str, str]) -> bool:
    return settings.get("spoolman_enabled", "false").lower() == "true"
