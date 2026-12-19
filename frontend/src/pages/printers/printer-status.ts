import type { PreviewPrinter } from '../../api/client/printer-previews';
import type { Printer } from '../../api/client';
import type { HMSError } from '../../api/client';
import { type PrinterState } from '../../components/BulkPrinterToolbar';
import { filterKnownHMSErrors } from '../../components/HMSErrorModal';

export type GridPrinter = Printer | PreviewPrinter;

export function isPreviewPrinter(printer: GridPrinter): printer is PreviewPrinter {
  return !('serial_number' in printer);
}

export function previewStatusGroup({ status }: PreviewPrinter): PrinterState {
  // 'connecting' and 'offline' carry no usable observation and can only be
  // reported as offline. A 'stale' printer still shows its last known job on
  // the card (progress, filename) next to the "status is stale" hint, so the
  // summary and sorting must group it by that observation too — otherwise the
  // header claims the printer is idle while its card reports a running job.
  if (status.freshness === 'connecting' || status.freshness === 'offline') return 'offline';
  switch (status.observation?.activity) {
    case 'printing': return 'printing';
    case 'paused': return 'paused';
    case 'complete':
    case 'cancelled': return 'finished';
    case 'error': return 'error';
    default: return 'idle';
  }
}

export const STATUS_GROUP_ORDER: string[] = ['error', 'printing', 'paused', 'finished', 'idle', 'offline'];

export const STATUS_GROUP_META: Record<string, { labelKey: string; dot: string }> = {
  error:    { labelKey: 'printers.status.problem',   dot: 'bg-status-error' },
  printing: { labelKey: 'printers.status.printing',  dot: 'bg-bambu-green animate-pulse' },
  paused:   { labelKey: 'printers.status.paused',    dot: 'bg-status-warning' },
  finished: { labelKey: 'printers.status.finished',  dot: 'bg-blue-400' },
  idle:     { labelKey: 'printers.status.idle',       dot: 'bg-bambu-green' },
  offline:  { labelKey: 'printers.status.offline',   dot: 'bg-gray-400' },
};

/** Classify a printer into one of the UI status buckets. */
export function classifyPrinterStatus(
  status: { connected: boolean; state: string | null; hms_errors?: HMSError[] } | undefined,
): PrinterState {
  if (!status?.connected) return 'offline';
  const hmsErrors = status.hms_errors ? filterKnownHMSErrors(status.hms_errors) : [];
  if (hmsErrors.length > 0) return 'error';
  switch (status.state) {
    case 'RUNNING': return 'printing';
    case 'PAUSE':   return 'paused';
    case 'FINISH':  return 'finished';
    // FAILED without an active HMS error is the printer's terminal state after
    // any unsuccessful end — including user-cancellations. Treat the same as
    // FINISH for grouping/badging purposes; only escalate to "error" when an
    // HMS code is actually attached (handled by the early-return above).
    case 'FAILED':  return 'finished';
    default:        return 'idle';
  }
}

/**
 * Get human-readable status display text for a printer.
 * Uses stg_cur_name for detailed calibration/preparation stages,
 * otherwise formats the gcode_state nicely.
 */
export function getStatusDisplay(state: string | null | undefined, stg_cur_name: string | null | undefined): string {
  // If we have a specific stage name (calibration, heating, etc.), use it
  if (stg_cur_name) {
    return stg_cur_name;
  }

  // Format the gcode_state nicely
  switch (state) {
    case 'RUNNING':
      return 'Printing';
    case 'PAUSE':
      return 'Paused';
    case 'FINISH':
      return 'Finished';
    case 'FAILED':
      return 'Failed';
    case 'IDLE':
      return 'Idle';
    default:
      return state ? state.charAt(0) + state.slice(1).toLowerCase() : 'Idle';
  }
}

// Enclosed models that label fan 3 as the chamber fan. The exhaust models
// use the same firmware speed field and are handled separately.
export const MODELS_WITH_CHAMBER_FAN: ReadonlySet<string> = new Set([
  'X1C',
  'X1',
  'X1E',
  'P1S',
]);

// Map SSDP model codes to display names
export function mapModelCode(ssdpModel: string | null): string {
  if (!ssdpModel) return '';
  const modelMap: Record<string, string> = {
    // H2 Series
    'O1D': 'H2D',
    'O1E': 'H2D Pro',
    'O2D': 'H2D Pro',
    'O1C': 'H2C',
    'O1C2': 'H2C',
    'O1S': 'H2S',
    // H3 Series
    'N10': 'H3C',
    // X1 Series
    'BL-P001': 'X1C',
    'BL-P002': 'X1',
    'BL-P003': 'X1E',
    // X2 Series
    'N6': 'X2D',
    // A2 Series
    'N9': 'A2L',
    // P Series
    'C11': 'P1P',
    'C12': 'P1S',
    'C13': 'X1E',
    'N7': 'P2S',
    'N11': 'P3C',
    // A1 Series
    'N2S': 'A1',
    'N1': 'A1 Mini',
    'A04': 'A1 Mini',
    'A11': 'A1',
    'A12': 'A1 Mini',
    // Direct matches
    'X1C': 'X1C',
    'X1': 'X1',
    'X1E': 'X1E',
    'X2D': 'X2D',
    'P1S': 'P1S',
    'P1P': 'P1P',
    'P2S': 'P2S',
    'A1': 'A1',
    'A1 Mini': 'A1 Mini',
    'A2L': 'A2L',
    'H2D': 'H2D',
    'H2D Pro': 'H2D Pro',
    'H2C': 'H2C',
    'H2S': 'H2S',
    'H3C': 'H3C',
    'P3C': 'P3C',
  };
  return modelMap[ssdpModel] || ssdpModel;
}
