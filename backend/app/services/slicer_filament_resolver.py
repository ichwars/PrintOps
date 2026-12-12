"""Shared spool ``slicer_filament`` → ``(tray_info_idx, setting_id)`` resolver.

The internal-inventory and Spoolman-inventory routes both need to translate
a spool's stored slicer-preset reference (cloud preset ID / local preset ID /
GF-prefix Bambu filament ID / free-text material name) into the two MQTT
fields ``ams_filament_setting`` consumes: the printer-side ``tray_info_idx``
(filament_id) and the slicer-side ``setting_id``. The two routes were drifting
in lockstep before #1713 — internal mode resolved everything, Spoolman mode
silently dropped slicer_filament on the floor and only the generic-material
fallback fired. This module is the single chokepoint so the two flows can't
diverge again.

Resolver outcomes:

- Returns ``("", "", None)`` when ``slicer_filament`` is empty, unresolvable,
  or sanitised away as a slicer-rejected value (literal material name,
  PFUS / PFCN cloud setting_id). The caller is responsible for the
  generic-material fallback when this happens.
- Returns ``(tray_info_idx, setting_id, sub_brand_override)`` otherwise.
  The third element is non-empty when a cloud-detail lookup or a local-
  preset name provides a more specific brand label than the spool's own
  ``"<brand> <material> <subtype>"`` concatenation — the caller should
  prefer it over its computed default.

Cloud profiles are read with the caller's authorized identity. With
application authentication disabled, cloud lookup can use the installation's
global pairing. An unavailable cloud profile falls back to local identity
resolution.
"""

from __future__ import annotations

import json
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import is_auth_enabled
from backend.app.core.permissions import Permission
from backend.app.models.user import User
from backend.app.services.orca_filament_lookup import (
    _ORCA_PROFILE_ID,
    OrcaFilamentLookup,  # noqa: F401 - import compatibility
    _orca_generic_filament_id,
    lookup_orca_filament_id,
)
from backend.app.utils.filament_finish import different_finish
from backend.app.utils.filament_ids import (
    GENERIC_FILAMENT_IDS,
    filament_id_to_setting_id,
    normalize_slicer_filament,
    orca_to_bambu_filament_id,
    setting_id_to_filament_id,
)
from backend.app.utils.filament_types import (
    is_material_name,
    printer_filament_type,
    repair_legacy_bambu_filament_id,
    support_filament_type,
)
from backend.app.utils.slicer_strings import first_slicer_string as _preset_filament_type

logger = logging.getLogger(__name__)


async def resolve_slicer_filament(
    *,
    db: AsyncSession,
    current_user: User | None,
    slicer_filament: str | None,
    slicer_filament_name: str | None,
    material: str | None,
    cloud_lookup_allowed: bool = True,
    orca_generic_fallback: bool = True,
) -> tuple[str, str, str | None, str | None]:
    """Resolve a spool's slicer-preset reference to printer-side ids.

    ``slicer_filament``: the spool's stored reference (e.g. ``"GFA01"``,
    ``"PFUS990b6e19965353"``, ``"38"`` for a numeric LocalPreset id, or
    free-text). May be empty or None — returns the empty tuple in that case.

    ``slicer_filament_name``: optional builtin-name realignment hint. When
    set and the resolved tray_info_idx maps to a different builtin name,
    the resolver swaps to the builtin whose name matches (e.g. user picked
    "Bambu PLA Matte" but the cloud lookup landed on "Bambu PLA Basic").

    ``material``: spool material string for the local-preset fallback
    branch when the LocalPreset's setting JSON doesn't carry a filament_id.

    ``cloud_lookup_allowed`` carries the request cloud-scope fence. False
    resolves both Bambu and Orca profiles without reading a stored pairing.
    Background callers disable ``orca_generic_fallback`` to preserve their
    reported-tray fallback when no caller-owned lookup can resolve the profile.

    Returns the two preset IDs plus optional descriptive-name and protocol-type
    overrides supplied by the resolved slicer preset.
    """
    sf = repair_legacy_bambu_filament_id((slicer_filament or "").strip(), slicer_filament_name)
    if not sf:
        return ("", "", None, None)

    tray_info_idx = ""
    setting_id = ""
    sub_brand_override: str | None = None
    type_override: str | None = None

    base_sf = sf.split("_")[0] if "_" in sf else sf

    # Cloud-side preset IDs in three known shapes:
    #   GFS…   — Bambu official cloud preset
    #   PFUS…  — cloud user-created preset
    #   PFCN…  — cloud shared / partner preset (e.g. Polymaker's "(Custom)"
    #            Bambu Lab H2D variant, #1648)
    # All three need a cloud-detail lookup to extract the underlying
    # filament_id; without it the raw cloud id ends up in tray_info_idx
    # and the printer's calibration table can't resolve it.
    orca_id = sf.removeprefix("orca_")
    if _ORCA_PROFILE_ID.fullmatch(orca_id):
        found = (
            await lookup_orca_filament_id(db, current_user, orca_id)
            if cloud_lookup_allowed
            else OrcaFilamentLookup(reason="no_permission")
        )
        tray_info_idx = found.filament_id
        setting_id = filament_id_to_setting_id(tray_info_idx) if tray_info_idx else ""
        sub_brand_override = found.name.split("@")[0].strip() if found.name else None
        type_override = found.filament_type
        if not tray_info_idx and orca_generic_fallback:
            tray_info_idx = _orca_generic_filament_id(type_override or material or "")
            if not tray_info_idx:
                raise ValueError(f"No safe generic filament ID for Orca material {type_override or material!r}")
    elif base_sf.startswith("GFS") or base_sf.startswith("PFUS") or base_sf.startswith("PFCN"):
        setting_id = base_sf
        try:
            from backend.app.api.routes.cloud import build_authenticated_cloud

            permitted = (
                current_user.has_permission(Permission.CLOUD_AUTH.value)
                if current_user is not None
                else not await is_auth_enabled(db)
            )
            cloud = await build_authenticated_cloud(db, current_user) if cloud_lookup_allowed and permitted else None
            if cloud is not None and cloud.is_authenticated:
                try:
                    detail = await cloud.get_setting_detail(base_sf)
                    nested = detail.get("setting")
                    source = nested if isinstance(nested, dict) else detail
                    type_override = _preset_filament_type(source.get("filament_type"))
                    own_id = source.get("filament_id") or detail.get("filament_id")
                    if isinstance(own_id, list):
                        own_id = own_id[0] if own_id else None
                    own_id = orca_to_bambu_filament_id(own_id.strip()) if isinstance(own_id, str) else ""
                    official = setting_id_to_filament_id(sf) if base_sf.startswith("GFS") else ""
                    cloud_name = detail.get("name", "")
                    if (
                        official
                        and own_id
                        and cloud_name
                        and cloud_name.strip() == (slicer_filament_name or "").strip()
                    ):
                        official = own_id
                    tray_info_idx = official or own_id or setting_id_to_filament_id(detail.get("base_id") or "")
                    if official and own_id and official != own_id:
                        type_override = None
                    elif cloud_name:
                        sub_brand_override = cloud_name.split("@")[0].strip()
                finally:
                    await cloud.close()
            elif cloud is not None:
                await cloud.close()
        except Exception as e:
            logger.warning("Slicer-filament resolve: cloud lookup failed for %r: %s", sf, e)

        if not tray_info_idx:
            tray_info_idx, setting_id = normalize_slicer_filament(sf)
    elif base_sf.startswith("GF"):
        tray_info_idx, setting_id = normalize_slicer_filament(sf)
    else:
        try:
            local_id = int(sf)
            from backend.app.models.local_preset import LocalPreset as LP

            lp_result = await db.execute(select(LP).where(LP.id == local_id, LP.preset_type == "filament"))
            lp = lp_result.scalar_one_or_none()
            if lp:
                type_override = _preset_filament_type(lp.filament_type)
                # Local preset's setting JSON carries the printer-recognized
                # filament_id (e.g. "P4d64437") — use that directly so the
                # slicer can resolve the specific preset. Falls through to
                # generic material id only when the JSON doesn't carry one.
                lp_filament_id = ""
                if lp.setting:
                    try:
                        setting_data = json.loads(lp.setting)
                        raw_fid = setting_data.get("filament_id")
                        if isinstance(raw_fid, list):
                            raw_fid = raw_fid[0] if raw_fid else None
                        if isinstance(raw_fid, str) and raw_fid:
                            lp_filament_id = orca_to_bambu_filament_id(raw_fid.strip())
                    except (json.JSONDecodeError, AttributeError):
                        pass
                if lp_filament_id:
                    tray_info_idx = lp_filament_id
                    setting_id = filament_id_to_setting_id(lp_filament_id)
                else:
                    mat = (material or lp.filament_type or "").upper().strip()
                    tray_info_idx = (
                        GENERIC_FILAMENT_IDS.get(mat) or GENERIC_FILAMENT_IDS.get(mat.split("-")[0].split(" ")[0]) or ""
                    )
                if lp.name:
                    sub_brand_override = lp.name.split("@")[0].strip()
        except (ValueError, TypeError):
            tray_info_idx, setting_id = normalize_slicer_filament(sf)

    # Realign tray_info_idx to a builtin whose name matches slicer_filament_name
    # when the current resolution lands on a builtin with a different name
    # (e.g. cloud detail returned PLA Basic but the spool was labelled PLA Matte).
    if tray_info_idx and slicer_filament_name:
        from backend.app.api.routes.cloud import _BUILTIN_FILAMENT_NAMES

        expected_name = _BUILTIN_FILAMENT_NAMES.get(tray_info_idx, "")
        if expected_name and expected_name != slicer_filament_name:
            for fid, fname in _BUILTIN_FILAMENT_NAMES.items():
                if fname == slicer_filament_name:
                    tray_info_idx = fid
                    setting_id = filament_id_to_setting_id(fid)
                    break

    # Defend against tray_info_idx values the slicer cannot resolve. Three
    # shapes leak through and must be discarded so the caller's generic-
    # material fallback can rescue the slot:
    #   1. Literal material names ("PLA", "PETG-CF") that pass through
    #      normalize_slicer_filament unchanged when the spool's slicer_filament
    #      is free-text rather than a real preset ID.
    #   2. PFUS-prefix cloud setting_ids — valid as setting_id but rejected
    #      by the slicer as tray_info_idx (the printer's calibration table
    #      indexes by filament_id, and a PFUS isn't one). This normally gets
    #      realigned to a P-prefix local id via the caller's printer_kp
    #      lookup, but on the replay path in main.py.on_ams_change
    #      a missing cloud context leaves the raw PFUS in
    #      tray_info_idx — overwriting the correctly-configured slot from
    #      the original assign.
    #   3. PFCN-prefix cloud shared / partner presets (e.g. Polymaker's
    #      "(Custom)" H2D variants, #1648) — same shape problem as PFUS.
    # Valid tray_info_idx values: "GF" + letter + digits (Bambu official) or
    # "P" followed by hex (user/local presets, NOT "PFUS" or "PFCN").
    if tray_info_idx and (
        is_material_name(tray_info_idx) or tray_info_idx.startswith("PFUS") or tray_info_idx.startswith("PFCN")
    ):
        tray_info_idx = ""
        # Preserve setting_id when it's still a valid slicer reference
        # (PFUS / PFCN cloud user/shared preset, or GFS Bambu official
        # preset). The slicer accepts these as setting_id even though
        # they're rejected as tray_info_idx; without preservation the
        # slicer falls back to whatever generic filament the caller's
        # tray_info_idx fallback produces and shows "Generic <Material>"
        # instead of the user's actual custom preset (#1815). Material-name
        # leaks (e.g. setting_id="PETG") are still cleared — those are
        # never valid slicer references.
        if not (
            setting_id
            and (setting_id.startswith("PFUS") or setting_id.startswith("PFCN") or setting_id.startswith("GFS"))
        ):
            setting_id = ""

    material_type = printer_filament_type(type_override or material)
    support_type = support_filament_type(material_type, tray_info_idx, sub_brand_override or slicer_filament_name)
    if support_type != material_type:
        type_override = support_type

    return (tray_info_idx, setting_id, sub_brand_override, type_override)


def normalize_slot_preset(filament_id: str, setting_id: str, preset_name: str | None) -> tuple[str, str]:
    """Accept filament and setting IDs, keeping known legacy names paired correctly."""
    resolved = setting_id_to_filament_id(filament_id)
    repaired = repair_legacy_bambu_filament_id(resolved, preset_name)
    if repaired != resolved:
        if setting_id_to_filament_id(setting_id) == resolved:
            setting_id = ""
        return repaired, setting_id
    if resolved != filament_id:
        setting_id = setting_id or filament_id
    return resolved, setting_id


def reusable_slot_filament_id(
    current_tray_info_idx: str | None,
    current_tray_type: str | None,
    current_tray_sub_brands: str | None,
    tray_type: str,
    spool_text: str,
) -> str:
    """The slot's own filament id, when a spool without a preset may keep it.

    A spool whose preset is empty or unresolvable would otherwise get the
    generic id for its material, which turns a genuine Bambu PLA Basic into
    Generic PLA. When the slot already holds a specific filament id of the same
    type, keeping it is closer. Shared by both inventory modes (#3433): the
    Spoolman route went straight to the generic id.

    Not kept: a generic id, a cloud user preset (PFUS/PFCN), a material name
    left in that field by a Bambuddy from before #2902, another type, and
    another finish when both name one (a Silk spool does not take a Matte id).
    ``spool_text`` is the spool's material and subtype.
    """
    current = repair_legacy_bambu_filament_id((current_tray_info_idx or "").strip(), current_tray_sub_brands)
    current_type = support_filament_type(printer_filament_type(current_tray_type), current, current_tray_sub_brands)
    if (
        current
        and current not in set(GENERIC_FILAMENT_IDS.values())
        and not current.startswith("PFUS")
        and not current.startswith("PFCN")
        and not is_material_name(current)
        and current_tray_type
        and current_type.upper() == tray_type.upper()
        and not different_finish(spool_text, current_tray_sub_brands)
    ):
        return current
    return ""
