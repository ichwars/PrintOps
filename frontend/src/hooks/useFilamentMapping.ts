import { useMemo } from 'react';
import { colorDistance } from '../utils/colorDistance';
import { getColorName } from '../utils/colors';
import {
  normalizeColor,
  normalizeColorForCompare,
  colorsAreSimilar,
  filamentTypesCompatible,
  formatSlotLabel,
  getGlobalTrayId,
  isAmsHtUnit,
  preferLowestSortKey,
  compareSortKeys,
  rackExternalLabel,
} from '../utils/amsHelpers';
import { externalSlotIndex, trayLayoutOf } from '../utils/trayIds';
import type { PrinterStatus } from '../api/client';

/**
 * Build loaded filaments list from printer status (non-hook version).
 * Extracts filaments from all AMS units (regular and HT) and external spool.
 */
export function buildLoadedFilaments(printerStatus: PrinterStatus | undefined): LoadedFilament[] {
  const filaments: LoadedFilament[] = [];
  const amsExtruderMap = printerStatus?.ams_extruder_map;
  // Dual-nozzle detection. The backend always emits a 2-entry nozzles array
  // (default-stub second entry for single-nozzle printers), so length is not
  // a reliable signal. Real second-nozzle hardware sets `nozzle_diameter` from
  // the MQTT `right_nozzle_diameter` field (bambu_mqtt.py:2619-2621); without
  // that field, nozzles[1] stays at its empty default. Belt-and-braces: a
  // populated ams_extruder_map (dual-nozzle with AMS) and >1 vt_tray (only
  // dual-nozzle hardware exposes multiple external feeds) each independently
  // imply dual-nozzle — keep them as fallbacks for any firmware rev that
  // surfaces one signal but not the other. (#1257)
  // A rack printer (H3C) has nine external inputs but one extruder.
  const rackExternals = trayLayoutOf(printerStatus?.ams, printerStatus?.vt_tray).rack;
  const hasDualNozzle =
    Boolean(printerStatus?.nozzles?.[1]?.nozzle_diameter)
    || (amsExtruderMap && Object.keys(amsExtruderMap).length > 0)
    || ((printerStatus?.vt_tray?.length ?? 0) > 1 && !rackExternals);

  // Add filaments from all AMS units (regular and HT)
  printerStatus?.ams?.forEach((amsUnit) => {
    const isHt = isAmsHtUnit(amsUnit.id);
    amsUnit.tray.forEach((tray) => {
      if (tray.tray_type) {
        const color = normalizeColor(tray.tray_color);
        filaments.push({
          type: tray.tray_type,
          color,
          colorName: getColorName(color, tray.tray_sub_brands, tray.tray_info_idx),
          amsId: amsUnit.id,
          trayId: tray.id,
          isHt,
          isExternal: false,
          label: formatSlotLabel(amsUnit.id, tray.id, isHt, false, amsUnit.ams_type),
          globalTrayId: getGlobalTrayId(amsUnit.id, tray.id, false),
          trayInfoIdx: tray.tray_info_idx || '',
          traySubBrands: tray.tray_sub_brands || '',
          extruderId: amsExtruderMap?.[String(amsUnit.id)],
          remain: tray.remain ?? -1,
        });
      }
    });
  });

  // Add external spool(s) if loaded
  for (const extTray of printerStatus?.vt_tray ?? []) {
    if (extTray.tray_type) {
      const color = normalizeColor(extTray.tray_color);
      const trayId = extTray.id ?? 254;
      const hasDualExternal = (printerStatus?.vt_tray?.length ?? 0) > 1 && !rackExternals;
      filaments.push({
        type: extTray.tray_type,
        color,
        colorName: getColorName(color, extTray.tray_sub_brands, extTray.tray_info_idx),
        amsId: -1,
        trayId: externalSlotIndex(trayId),
        isHt: false,
        isExternal: true,
        label: rackExternals ? rackExternalLabel(trayId) : hasDualExternal ? (trayId === 254 ? 'Ext-L' : 'Ext-R') : 'External',
        globalTrayId: trayId,
        trayInfoIdx: extTray.tray_info_idx || '',
        traySubBrands: extTray.tray_sub_brands || '',
        extruderId: hasDualNozzle ? (255 - trayId) : undefined,
        remain: extTray.remain ?? -1,
      });
    }
  }

  return filaments;
}

/** Compute the AMS mapping used by printer selection and dispatch. */
export function computeAmsMapping(
  requirements: { filaments: FilamentRequirement[] } | undefined,
  status: PrinterStatus | undefined,
  preferLowest?: boolean,
  inventoryByTrayId?: Map<number, number>,
): number[] | undefined {
  const loaded = buildLoadedFilaments(status);
  if (!requirements?.filaments.length || !loaded.length) return undefined;
  return mappingFromComparisons(compareFilamentMappings(
    requirements.filaments, loaded, {}, status?.fila_switch?.installed === true, preferLowest, inventoryByTrayId,
  ));
}

/**
 * Represents a loaded filament in the printer's AMS/HT/External spool holder.
 */
export interface LoadedFilament {
  type: string;
  color: string;
  colorName: string;
  amsId: number;
  trayId: number;
  isHt: boolean;
  isExternal: boolean;
  label: string;
  globalTrayId: number;
  /** Unique spool identifier (e.g., "GFA00", "P4d64437") */
  trayInfoIdx?: string;
  /** Filament subtype name (e.g., "PLA Basic", "PLA Matte", "PETG HF") */
  traySubBrands?: string;
  /** Extruder ID for dual-nozzle printers (0=right, 1=left) */
  extruderId?: number;
  /** Remaining filament percentage (0-100), -1 = unknown */
  remain: number;
}

/**
 * Represents a required filament from the 3MF file.
 */
export interface FilamentRequirement {
  slot_id: number;
  type: string;
  color: string;
  used_grams: number;
  /** Unique spool identifier from slicing (e.g., "GFA00", "P4d64437") */
  tray_info_idx?: string;
  /** Target nozzle for dual-nozzle printers (0=right, 1=left) */
  nozzle_id?: number;
}

/**
 * Status of filament comparison between required and loaded.
 */
export type FilamentStatus = 'match' | 'type_only' | 'mismatch' | 'empty';

/**
 * Result of comparing a required filament with loaded filaments.
 */
export interface FilamentComparison extends FilamentRequirement {
  loaded: LoadedFilament | undefined;
  hasFilament: boolean;
  typeMatch: boolean;
  colorMatch: boolean;
  status: FilamentStatus;
  isManual: boolean;
}

/**
 * Reserve manual trays and good colour matches before assigning distant fallbacks.
 * FTS can route any AMS tray to either nozzle.
 */
export function compareFilamentMappings(
  requirements: FilamentRequirement[],
  filaments: LoadedFilament[],
  manualMappings: Record<number, number>,
  ftsActive: boolean,
  preferLowest?: boolean,
  inventoryByTrayId?: Map<number, number>,
): FilamentComparison[] {
  const used = new Set(Object.values(manualMappings));
  const assignments = new Map<number, LoadedFilament>();
  const manual = new Set<number>();
  const deferred: FilamentRequirement[] = [];
  const loaded = preferLowest
    ? [...filaments].sort((a, b) => compareSortKeys(
        preferLowestSortKey(a, inventoryByTrayId), preferLowestSortKey(b, inventoryByTrayId),
      ))
    : filaments;

  const select = (req: FilamentRequirement, allowFallback: boolean) => {
    const requiredColor = normalizeColorForCompare(req.color);
    let best: LoadedFilament | undefined;
    let bestRank = Infinity;
    let bestDistance = Infinity;
    for (const tray of loaded) {
      if (used.has(tray.globalTrayId) || !filamentTypesCompatible(tray.type, req.type)) continue;
      if (req.nozzle_id != null && !ftsActive && tray.extruderId !== req.nozzle_id) continue;
      const samePreset = Boolean(req.tray_info_idx && req.tray_info_idx === tray.trayInfoIdx);
      const exactColor = normalizeColorForCompare(tray.color) === requiredColor;
      const similarColor = colorsAreSimilar(req.color, tray.color);
      let rank: number;
      if (samePreset && (!req.color || exactColor || similarColor)) {
        rank = 0;
      } else if (exactColor) {
        rank = 1;
      } else if (similarColor) {
        rank = 2;
      } else if (allowFallback) {
        rank = samePreset ? 3 : 4;
      } else {
        continue;
      }
      const distance = colorDistance(req.color, tray.color) ?? Infinity;
      if (rank < bestRank || (rank === bestRank && distance < bestDistance)) {
        best = tray;
        bestRank = rank;
        bestDistance = distance;
      }
    }
    if (best) {
      assignments.set(req.slot_id, best);
      used.add(best.globalTrayId);
    }
    return best;
  };

  for (const req of requirements) {
    const tray = loaded.find((filament) => filament.globalTrayId === manualMappings[req.slot_id]);
    if (tray) {
      assignments.set(req.slot_id, tray);
      manual.add(req.slot_id);
    } else if (!select(req, false)) {
      deferred.push(req);
    }
  }
  for (const req of deferred) select(req, true);

  return requirements.map((req) => {
    const tray = assignments.get(req.slot_id);
    const typeMatch = Boolean(tray && filamentTypesCompatible(tray.type, req.type));
    const colorMatch = Boolean(tray && (
      normalizeColorForCompare(tray.color) === normalizeColorForCompare(req.color)
      || colorsAreSimilar(tray.color, req.color)
      || (!req.color && Boolean(req.tray_info_idx && req.tray_info_idx === tray.trayInfoIdx))
    ));
    const status = typeMatch ? colorMatch ? 'match' : 'type_only' : 'mismatch';
    return { ...req, loaded: tray, hasFilament: Boolean(tray), typeMatch, colorMatch, status, isManual: manual.has(req.slot_id) };
  });
}

export function mappingFromComparisons(
  comparisons: FilamentComparison[],
  manualMappings: Record<number, number> = {},
): number[] | undefined {
  const maxSlotId = Math.max(0, ...comparisons.map((req) => req.slot_id || 0));
  if (!maxSlotId) return undefined;
  const mapping = new Array<number>(maxSlotId).fill(-1);
  for (const req of comparisons) {
    if (req.slot_id > 0) mapping[req.slot_id - 1] = manualMappings[req.slot_id] ?? req.loaded?.globalTrayId ?? -1;
  }
  return mapping;
}

interface FilamentRequirementsResponse {
  filaments: FilamentRequirement[];
}

interface UseFilamentMappingResult {
  /** List of all filaments loaded in the printer */
  loadedFilaments: LoadedFilament[];
  /** Comparison results for each required filament */
  filamentComparison: FilamentComparison[];
  /** AMS mapping array for the print command */
  amsMapping: number[] | undefined;
  /** Whether any required filament type is not loaded */
  hasTypeMismatch: boolean;
  /** Whether any required filament has a color mismatch */
  hasColorMismatch: boolean;
}

/**
 * Hook to build loaded filaments list from printer status.
 * Extracts filaments from all AMS units (regular and HT) and external spool.
 */
export function useLoadedFilaments(
  printerStatus: PrinterStatus | undefined
): LoadedFilament[] {
  return useMemo(() => {
    return buildLoadedFilaments(printerStatus);
  }, [printerStatus]);
}

/**
 * Hook to compare required filaments with loaded filaments and build AMS mapping.
 * Handles both auto-matching and manual overrides.
 *
 * @param filamentReqs - Required filaments from the 3MF file
 * @param printerStatus - Current printer status with AMS information
 * @param manualMappings - Manual slot overrides (slot_id -> globalTrayId)
 */
export function useFilamentMapping(
  filamentReqs: FilamentRequirementsResponse | undefined,
  printerStatus: PrinterStatus | undefined,
  manualMappings: Record<number, number>,
  preferLowest?: boolean,
  inventoryByTrayId?: Map<number, number>,
): UseFilamentMappingResult {
  const loadedFilaments = useLoadedFilaments(printerStatus);

  // FTS routes any AMS slot to any extruder, so per-nozzle slot restriction
  // doesn't apply when it's installed (#1162).
  const ftsActive = printerStatus?.fila_switch?.installed === true;

  const filamentComparison = useMemo(() => compareFilamentMappings(
    filamentReqs?.filaments ?? [], loadedFilaments, manualMappings, ftsActive, preferLowest, inventoryByTrayId,
  ), [filamentReqs, loadedFilaments, manualMappings, ftsActive, preferLowest, inventoryByTrayId]);

  const amsMapping = useMemo(() => mappingFromComparisons(filamentComparison), [filamentComparison]);

  const hasTypeMismatch = filamentComparison.some((f) => f.status === 'mismatch');
  const hasColorMismatch = filamentComparison.some((f) => f.status === 'type_only');

  return {
    loadedFilaments,
    filamentComparison,
    amsMapping,
    hasTypeMismatch,
    hasColorMismatch,
  };
}
