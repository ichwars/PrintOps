import { forcedColorsMatch } from './amsHelpers';

export const IDLE_PRINTER_STATES = new Set(['IDLE', 'FINISH', 'FAILED']);
export const ACTIVE_PRINT_STATES = new Set(['RUNNING', 'PAUSE', 'PREPARE', 'SLICING']);

const NOZZLE_OFFSET_MODELS = new Set([
  'H2D', 'H2DPRO', 'H2C', 'X2D', 'O1D', 'O1E', 'O2D', 'O1C', 'O1C2', 'N6',
  'H3C', 'N10', 'P3C', 'N11',
]);

export function supportsNozzleOffsetCali(printer: { model?: string | null; nozzle_count?: number | null }): boolean {
  const model = printer.model?.toUpperCase().replace(/[\s-]/g, '') ?? '';
  return printer.nozzle_count === 2 || NOZZLE_OFFSET_MODELS.has(model);
}

const extraPrinterImages = new Map([
  ['crealityender3v3ke', 'creality-ender-3-v3-ke.webp'],
  ['ender3v3ke', 'creality-ender-3-v3-ke.webp'],
  ['prusamk4s', 'prusa-mk4s.webp'],
  ['originalprusamk4s', 'prusa-mk4s.webp'],
  ['mk4s', 'prusa-mk4s.webp'],
  ['prusamk3s+', 'prusa-mk3s-plus.webp'],
  ['prusai3mk3s+', 'prusa-mk3s-plus.webp'],
  ['originalprusai3mk3s+', 'prusa-mk3s-plus.webp'],
  ['mk3s+', 'prusa-mk3s-plus.webp'],
]);

export function getPrinterImage(model: string | null | undefined, bambu = true): string {
  const fallback = '/img/printers/default.png';
  if (!model) return fallback;
  const m = model.toLowerCase().replace(/\s+/g, '');
  const extraImage = extraPrinterImages.get(m.replaceAll('-', ''));
  if (extraImage) return '/img/printers/' + extraImage;
  if (!bambu) return fallback;
  if (m.includes('x1e')) return '/img/printers/x1e.png';
  if (m.includes('x1c') || m.includes('x1carbon')) return '/img/printers/x1c.png';
  if (m.includes('x1')) return '/img/printers/x1c.png';
  if (m.includes('x2d') || m === 'n6') return '/img/printers/x2d.png';
  if (m.includes('h2dpro') || m.includes('h2d-pro')) return '/img/printers/h2dpro.png';
  if (m.includes('h2d')) return '/img/printers/h2d.png';
  if (m.includes('h2c')) return '/img/printers/h2c.png';
  // Bambu Studio 02.09's own H3C render (resources/images/printer_thumbnail_N10_png.png).
  if (m.includes('h3c') || m === 'n10') return '/img/printers/h3c.png';
  // P3C: no dedicated artwork yet; the P3C shares the H3C's chassis design,
  // so it reuses the H3C render (same precedent as H2S reusing h2d.png).
  if (m.includes('p3c') || m === 'n11') return '/img/printers/h3c.png';
  if (m.includes('h2s')) return '/img/printers/h2d.png';
  if (m.includes('p2s')) return '/img/printers/p1s.png';
  if (m.includes('p1s')) return '/img/printers/p1s.png';
  if (m.includes('p1p')) return '/img/printers/p1p.png';
  if (m.includes('a2l') || m === 'n9') return '/img/printers/a2l.png';
  if (m.includes('a1mini')) return '/img/printers/a1mini.png';
  if (m.includes('a1')) return '/img/printers/a1.png';
  return '/img/printers/default.png';
}

export function getWifiStrength(rssi: number): { labelKey: string; color: string; bars: number } {
  if (rssi >= -50) return { labelKey: 'printers.wifiSignal.excellent', color: 'text-bambu-green', bars: 4 };
  if (rssi >= -60) return { labelKey: 'printers.wifiSignal.good', color: 'text-bambu-green', bars: 3 };
  if (rssi >= -70) return { labelKey: 'printers.wifiSignal.fair', color: 'text-yellow-400', bars: 2 };
  if (rssi >= -80) return { labelKey: 'printers.wifiSignal.weak', color: 'text-orange-400', bars: 1 };
  return { labelKey: 'printers.wifiSignal.veryWeak', color: 'text-red-400', bars: 1 };
}

import type { PrintQueueItem } from '../api/client';

/**
 * Filters queue items based on printer compatibility (filament types and colors).
 * Mirrors backend _find_idle_printer_for_model() logic.
 * @param items - Array of queue items to filter
 * @param loadedFilamentTypes - Set of loaded filament types (e.g., "PLA", "PETG")
 * @param loadedFilaments - Set of loaded filament type+color pairs (e.g., "PLA:ffffff", "PETG:ff0000")
 * @param loadedVariants - Set of loaded type+color+tray_info_idx triples
 * @returns Array of compatible queue items
 */
export function filterCompatibleQueueItems(
  items: PrintQueueItem[],
  loadedFilamentTypes?: Set<string>,
  loadedFilaments?: Set<string>,
  loadedVariants?: Set<string>,
  printerModel?: string | null,
): PrintQueueItem[] {
  return items.filter(item => {
    const variant = item.printer_id == null && printerModel
      ? item.variants?.find(candidate => candidate.target_model.toLowerCase() === printerModel.toLowerCase())
      : undefined;
    const types = variant ? variant.required_filament_types : item.required_filament_types;
    const overrides = variant ? variant.filament_overrides : item.filament_overrides;
    // Type check: all required filament types must be loaded
    if (types?.length && loadedFilamentTypes !== undefined) {
      if (!types.every(type => loadedFilamentTypes.has(type.toUpperCase()))) {
        return false;
      }
    }

    // Color check: evaluate force_color_match per slot
    // Only apply when loadedFilaments is provided (not undefined).
    // An empty Set means no filaments are loaded — force-matched slots cannot match.
    if (overrides?.length && loadedFilaments !== undefined) {
      const forceOverrides = overrides.filter(o => o.force_color_match === true);
      const prefOverrides = overrides.filter(o => o.force_color_match !== true);

      // Keep the queue list consistent with the scheduler's forced color tolerance.
      if (forceOverrides.length > 0) {
        const allForceMatch = forceOverrides.every(o => {
          const requiredType = (o.type || '').toUpperCase();
          const requiredVariant = o.tray_info_idx || '';
          const candidates = requiredVariant && loadedVariants !== undefined ? loadedVariants : loadedFilaments;
          for (const candidate of candidates) {
            const [type, color, variant] = candidate.split(':');
            if (type !== requiredType || (requiredVariant && variant && requiredVariant !== variant)) continue;
            if (forcedColorsMatch(color, o.color)) return true;
          }
          return false;
        });
        if (!allForceMatch) return false;
      }

      // Preference-only overrides: at least one color must match (existing behaviour)
      if (prefOverrides.length > 0 && forceOverrides.length === 0) {
        const hasColorMatch = prefOverrides.some(o => {
          const oType = (o.type || '').toUpperCase();
          const oColor = (o.color || '').replace('#', '').toLowerCase().slice(0, 6);
          return loadedFilaments.has(`${oType}:${oColor}`);
        });
        if (!hasColorMatch) return false;
      }
    }

    return true;
  });
}

const GCODE_COMPAT_FAMILIES: ReadonlyArray<ReadonlySet<string>> = [
  new Set(['X1', 'X1C', 'X1E', 'P1P', 'P1S']),
];

/** True when G-code sliced for one model may be dispatched to the other.
 *  Unknown/missing metadata on either side returns true (can't validate). */
export function isGcodeCompatible(
  slicedForModel: string | null | undefined,
  targetModel: string | null | undefined,
): boolean {
  if (!slicedForModel || !targetModel) return true;
  const norm = (m: string) => m.trim().toUpperCase().replace(/[\s-]/g, '');
  const a = norm(slicedForModel);
  const b = norm(targetModel);
  if (a === b) return true;
  return GCODE_COMPAT_FAMILIES.some((family) => family.has(a) && family.has(b));
}
