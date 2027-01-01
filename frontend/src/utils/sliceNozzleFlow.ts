/**
 * The nozzle flow a slice is cut for: Standard, High Flow or E3D High Flow (#438).
 *
 * Sliced with profiles, the slicer cuts every extruder for a Standard nozzle
 * unless it is told otherwise, and a printer with another flow nozzle then
 * warns that the file does not match it. The Slice dialog offers the choice
 * and takes its default from the first online printer of the profile's model,
 * by name, whose nozzles report their flow at the profile's nozzle size: the
 * same rule the backend uses when a request leaves the flow out.
 *
 * The model lists mirror `backend/app/utils/printer_models.py`
 * (`SINGLE_NOZZLE_FLOW_MODELS`, `DUAL_NOZZLE_MODELS`) and
 * `backend/app/services/filament_map.py` (`NOZZLE_RACK_MODELS`). A model is
 * compared by its short name, so the internal codes are resolved first, as the
 * backend does with `canonical_printer_model` (N10 is the H3C, N11 the P3C).
 */
import type { LoadedSpoolPrinter } from '../api/client';

export const NOZZLE_FLOWS = ['Standard', 'High Flow', 'E3D High Flow'] as const;
export type NozzleFlowName = (typeof NOZZLE_FLOWS)[number];

// `printer_models.PRINTER_MODEL_ID_MAP` and `PRINTER_MODEL_MAP`: the codes the
// printer, its 3MF metadata and SSDP discovery report, and Bambu's terse A1M.
const MODEL_ALIASES: Readonly<Record<string, string>> = {
  BL_P001: 'X1C', BL_P002: 'X1', BL_P003: 'X1E', C11: 'P1P', C12: 'P1S', C13: 'X1E',
  N1: 'A1MINI', N2S: 'A1', N7: 'P2S', N9: 'A2L', N10: 'H3C', N11: 'P3C',
  N6: 'X2D', A04: 'A1MINI', A11: 'A1', A12: 'A1MINI', A1M: 'A1MINI',
  O1D: 'H2D', O1E: 'H2DPRO', O2D: 'H2DPRO', O1S: 'H2S', O1C: 'H2C', O1C2: 'H2C',
};

function normalise(model: string): string {
  const key = model.toUpperCase().replace(/[^A-Z0-9]/g, '');
  const short = key.startsWith('BAMBULAB') ? key.slice('BAMBULAB'.length) : key;
  return MODEL_ALIASES[short] ?? short;
}

// Sold with one nozzle flow only, so there is nothing to choose.
const SINGLE_FLOW_MODELS: ReadonlySet<string> = new Set(['A1', 'A1MINI', 'A2L', 'P3C']);
const DUAL_NOZZLE_MODELS: ReadonlySet<string> = new Set(['H2D', 'H2DPRO', 'H2C', 'X2D']);
// Changes hotends during a print, so no one nozzle's flow is the job's.
const NOZZLE_RACK_MODELS: ReadonlySet<string> = new Set(['H2C', 'H3C', 'O1C', 'O1C2']);

/** Whether a model is sold with both Standard and another nozzle flow. */
export function hasNozzleFlowChoice(model: string | null | undefined): boolean {
  if (!model) return false;
  const key = normalise(model);
  return !SINGLE_FLOW_MODELS.has(key) && !NOZZLE_RACK_MODELS.has(key);
}

/** How many extruders the slicer gives the model. */
export function extruderCount(model: string | null | undefined): number {
  return model && DUAL_NOZZLE_MODELS.has(normalise(model)) ? 2 : 1;
}

/** The nozzle size in a profile name ("Bambu Lab P2S 0.8 nozzle"), or null. */
export function profileNozzleDiameter(name: string | null | undefined): string | null {
  const match = /(\d+(?:\.\d+)?)\s*nozzle/i.exec(name ?? '');
  return match ? match[1] : null;
}

function sameSize(a: string | null | undefined, b: string): boolean {
  const x = Number.parseFloat(a ?? '');
  return Number.isFinite(x) && Math.abs(x - Number.parseFloat(b)) < 1e-6;
}

function isFlowName(value: string | null | undefined): value is NozzleFlowName {
  return NOZZLE_FLOWS.includes(value as NozzleFlowName);
}

/**
 * The flows the first printer that can tell reports, one per slicer extruder,
 * with the printer's name; null when none can.
 *
 * `printers` are the online printers of the profile's model, in the order the
 * backend lists them (by name). Slicer extruder 1 of a Bambu dual-nozzle
 * printer is its left nozzle, MQTT extruder id 1; extruder 2 is id 0.
 */
export function defaultNozzleFlows(
  printers: LoadedSpoolPrinter[],
  model: string | null | undefined,
  diameter: string | null,
): { flows: NozzleFlowName[]; printerName: string } | null {
  if (!hasNozzleFlowChoice(model) || (model && NOZZLE_RACK_MODELS.has(normalise(model)))) return null;
  const mqttIds = extruderCount(model) === 2 ? [1, 0] : [0];
  for (const printer of printers) {
    const flows: NozzleFlowName[] = [];
    for (const id of mqttIds) {
      const nozzle = (printer.nozzles ?? []).find((n) => n.extruder_id === id);
      if (!nozzle || !isFlowName(nozzle.flow)) break;
      if (diameter != null && !sameSize(nozzle.diameter, diameter)) break;
      flows.push(nozzle.flow);
    }
    if (flows.length === mqttIds.length) return { flows, printerName: printer.name };
  }
  return null;
}
