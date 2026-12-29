// Pure-function helpers for the SliceModal's per-slot preset selection.
//
// Extracted out of `SliceModal.tsx` so they can be unit-tested directly and
// so the modal component file only exports React components (the
// `react-refresh/only-export-components` lint rule requires this for HMR to
// work correctly — exporting a non-component from a component file breaks
// fast-refresh).
//
// Selection rules:
// - Tier order is local → orca_cloud → cloud → standard. Local imports
//   outrank everything else because the user explicitly imported them
//   for this install; standard (bundled) is the final fallback.
// - Each helper walks the four source tiers in order. Duplicate Bambu stock
//   profiles can resolve through the listing's aliases.
// - `pickProcessDefault` honours a 3MF's embedded process preset when
//   it exists and isn't printer-incompatible, else its equivalent for the
//   selected printer (#4085); otherwise prefers a match-on-printer pick,
//   then unknown-compat, then plain priority.
// - `pickFilamentForSlot` partitions candidates into compatible/unknown
//   vs mismatch buckets and only consults the mismatch bucket when
//   the compatible bucket is empty (#1851).

import type {
  PresetRef,
  PresetSource,
  UnifiedPreset,
  UnifiedPresetsResponse,
} from '../api/client';
import {
  colorsAreSimilar,
  filamentTypesCompatible,
  normalizeColorForCompare,
} from './amsHelpers';
import {
  presetCompatibility,
  type PrinterCompatibilityIndex,
} from './slicerPrinterMatch';

export type Slot = 'printer' | 'process' | 'filament';

export const SLICE_MODAL_TIER_ORDER = ['local', 'orca_cloud', 'cloud', 'standard'] as const;

const TIER_BONUS: Record<PresetSource, number> = {
  local: 1.75,
  orca_cloud: 1.5,
  cloud: 1.0,
  standard: 0.5,
};

export function pickDefault(by: UnifiedPresetsResponse, slot: Slot): PresetRef | null {
  for (const tier of SLICE_MODAL_TIER_ORDER) {
    const list = by[tier][slot];
    if (list.length > 0) {
      return { source: list[0].source, id: list[0].id };
    }
  }
  return null;
}

export function listedPresetRef(by: UnifiedPresetsResponse | undefined, slot: Slot, ref: PresetRef): PresetRef {
  return by?.stock_aliases?.[`${slot}:${ref.source}:${ref.id}`] ?? ref;
}

// Resolve a PresetRef back to its UnifiedPreset within the named slot, or
// null if it no longer resolves (e.g. the preset was deleted between the
// listing fetch and selection).
export function findPreset(
  by: UnifiedPresetsResponse,
  ref: PresetRef | null,
  slot: Slot,
): UnifiedPreset | null {
  if (!ref) return null;
  const listed = listedPresetRef(by, slot, ref);
  return by[listed.source][slot].find((p) => p.id === listed.id) ?? null;
}

// Find a preset by exact name across tiers (local → cloud → standard). Used
// to honour the printer / process preset names a 3MF was prepared with.
export function findPresetByName(
  by: UnifiedPresetsResponse,
  slot: Slot,
  name: string | null | undefined,
): PresetRef | null {
  if (!name) return null;
  for (const tier of SLICE_MODAL_TIER_ORDER) {
    const p = by[tier][slot].find((x) => x.name === name);
    if (p) return { source: p.source, id: p.id };
  }
  return null;
}

export function printerPresetParents(by: UnifiedPresetsResponse, preset: UnifiedPreset): string[] {
  const parents: string[] = [];
  const seen = new Set([preset.name]);
  let current: UnifiedPreset | undefined = preset;
  while (current?.printer_parent && !seen.has(current.printer_parent)) {
    const name: string = current.printer_parent;
    const source: PresetSource = current.source;
    seen.add(name);
    parents.push(name);
    const matches = SLICE_MODAL_TIER_ORDER.flatMap((tier) => by[tier].printer.filter((entry) => entry.name === name));
    current = matches.find((entry) => entry.source === source) ?? (matches.length === 1 ? matches[0] : undefined);
  }
  return parents;
}

// Process default: honour the process preset the 3MF was prepared with
// (preferredName) when it's available and not incompatible with the selected
// printer; otherwise the first preset compatible with the printer in tier
// order, then the first whose compatibility is merely unknown, then plain
// priority. Keeps the pre-pick honest with both the embedded config and the
// printer filter instead of blindly taking list[0] (#1325).
//
// A file prepared for another printer names that printer's process, which
// does not fit (#4085): "0.16mm High Quality @BBL X1C" on an H3C. Its
// equivalent comes first then, the same name for this printer
// ("0.16mm High Quality @BBL H3C"), and else the preset nearest the file's
// layer height. Only without a file process is it the one nearest 0.20 mm.
export function pickProcessDefault(
  by: UnifiedPresetsResponse,
  printerName: string | null,
  compatIndex: PrinterCompatibilityIndex,
  preferredName?: string | null,
): PresetRef | null {
  const preferred = findPresetByName(by, 'process', preferredName);
  if (preferred) {
    const p = findPreset(by, preferred, 'process');
    if (p && presetCompatibility(p, 'process', printerName, compatIndex) !== 'mismatch') {
      return preferred;
    }
  }
  const base = processBaseName(preferredName);
  const targetHeight = layerHeightOf(preferredName) ?? DEFAULT_LAYER_HEIGHT_MM;
  for (const wanted of ['match', 'unknown'] as const) {
    const byTier = SLICE_MODAL_TIER_ORDER.map((tier) =>
      by[tier].process.filter(
        (preset) => presetCompatibility(preset, 'process', printerName, compatIndex) === wanted,
      ),
    );
    if (base) {
      for (const candidates of byTier) {
        const same = candidates.find((preset) => processBaseName(preset.name) === base);
        if (same) return { source: same.source, id: same.id };
      }
    }
    for (const candidates of byTier) {
      const chosen = preferLayerHeight(candidates, targetHeight);
      if (chosen) return { source: chosen.source, id: chosen.id };
    }
  }
  return pickDefault(by, 'process');
}

const DEFAULT_LAYER_HEIGHT_MM = 0.2;
const PROCESS_LAYER_HEIGHT = /^\s*([\d.]+)\s*mm\b/i;

// The printer a process preset is for, from its " @" on: "@BBL X1C",
// "@BBL H2D 0.6 nozzle".
const PROCESS_PRINTER_SUFFIX = /\s*@.*$/;

/** A process preset's name without the printer it is for (#4085), or null. */
function processBaseName(name: string | null | undefined): string | null {
  if (!name || !PROCESS_PRINTER_SUFFIX.test(name)) return null;
  const base = name.replace(PROCESS_PRINTER_SUFFIX, '').trim().toLowerCase();
  return base || null;
}

/** The layer height a process preset's name starts with, or null. */
function layerHeightOf(name: string | null | undefined): number | null {
  const match = name ? PROCESS_LAYER_HEIGHT.exec(name) : null;
  const height = match ? Number.parseFloat(match[1]) : Number.NaN;
  return Number.isFinite(height) && height > 0 ? height : null;
}

function preferLayerHeight(candidates: UnifiedPreset[], target: number): UnifiedPreset | null {
  let best: UnifiedPreset | null = null;
  let bestDistance = Number.POSITIVE_INFINITY;
  let bestHeight = Number.NEGATIVE_INFINITY;
  for (const preset of candidates) {
    const height = layerHeightOf(preset.name);
    const distance = height != null ? Math.abs(height - target) : Number.POSITIVE_INFINITY;
    if (
      best == null ||
      distance < bestDistance ||
      (distance === bestDistance && height != null && height > bestHeight)
    ) {
      best = preset;
      bestDistance = distance;
      bestHeight = height ?? Number.NEGATIVE_INFINITY;
    }
  }
  return best;
}

export function statesDifferentMaterial(
  preset: Pick<UnifiedPreset, 'filament_type'>,
  requiredType: string,
): boolean {
  const required = requiredType.trim().toUpperCase();
  const stated = (preset.filament_type ?? '').trim().toUpperCase();
  return Boolean(required) && Boolean(stated) && !filamentTypesCompatible(required, stated);
}

export function pickFilamentForSlot(
  by: UnifiedPresetsResponse,
  required: { type: string; color: string },
  printerName: string | null,
  compatIndex: PrinterCompatibilityIndex,
): PresetRef | null {
  // Score every filament preset against the plate slot's required (type,
  // colour) and pick the highest. Mirrors the AMS slot-mapping match in the
  // print/schedule modal: type match dominates, exact-colour-match bumps over
  // similar-colour-match, and a small per-tier bonus breaks ties so cloud
  // user customisations win over standard bundled fallbacks of equal merit.
  //
  // Compatibility is a hard partition, not a soft penalty (#1851). The legacy
  // -100 demote let a printer-mismatched preset still win when the plate's
  // (type, colour) happened to match it better than the colour-default
  // standard preset on the right printer — e.g. an unused slot whose embedded
  // colour matched `Generic PLA @BBL H2C` but not the off-the-shelf
  // `Bambu PLA Basic @BBL A1`. The propagated slot-1 then poisoned every
  // unused slot via `substitute_unused_plate_filaments`, and the CLI rejected
  // the slice with "filament preset Generic PLA @BBL H2C (slot 1) is not
  // compatible with printer Bambu Lab A1 0.4 nozzle". Hard-skipping mismatches
  // while we still have any compatible/unknown candidate eliminates that
  // poisoning at the source; the mismatch tier is only consulted when no
  // printer-correct alternative exists, which preserves the graceful-degrade
  // behaviour for presets registries that genuinely have nothing for the
  // selected printer.
  const reqType = required.type.trim().toUpperCase();
  const reqColor = normalizeColorForCompare(required.color);

  // Prefer the requested material first, then printer compatibility within that material tier.
  const bestByCompatibility: Array<{ ref: PresetRef; score: number } | undefined> = Array(4);
  for (const tier of SLICE_MODAL_TIER_ORDER) {
    for (const p of by[tier].filament) {
      let score = 0;
      const presetType = (p.filament_type ?? '').trim().toUpperCase();
      const presetColor = normalizeColorForCompare(p.filament_colour ?? '');
      if (reqType && presetType && filamentTypesCompatible(reqType, presetType)) score += 10;
      if (reqColor && presetColor) {
        if (presetColor === reqColor) score += 5;
        else if (colorsAreSimilar(p.filament_colour ?? '', required.color)) score += 2;
      }
      score += TIER_BONUS[tier];
      const ref = { source: p.source, id: p.id };
      const wrongMaterial = statesDifferentMaterial(p, reqType);
      const wrongPrinter = presetCompatibility(p, 'filament', printerName, compatIndex) === 'mismatch';
      const priority = (wrongMaterial ? 2 : 0) + (wrongPrinter ? 1 : 0);
      const best = bestByCompatibility[priority];
      if (!best || score > best.score) bestByCompatibility[priority] = { ref, score };
    }
  }
  return bestByCompatibility.find((candidate) => candidate != null)?.ref ?? null;
}
