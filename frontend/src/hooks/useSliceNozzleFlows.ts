/**
 * The nozzle flow the Slice dialog offers (#438).
 *
 * Sliced with profiles, the slicer cuts for a Standard nozzle unless told
 * otherwise, and a High Flow or E3D High Flow printer then warns that the file
 * does not match it. The default comes from the first online printer of the
 * profile's model, by name, that reports its nozzles' flow at the profile's
 * nozzle size; the user may pick another flow per extruder.
 */
import { useMemo, useState } from 'react';
import type { LoadedSpoolPrinter } from '../api/client';
import {
  defaultNozzleFlows,
  extruderCount,
  hasNozzleFlowChoice,
  profileNozzleDiameter,
  type NozzleFlowName,
} from '../utils/sliceNozzleFlow';

export interface SliceNozzleFlows {
  /** Whether this model and mode offer a flow at all. */
  show: boolean;
  /** One flow per slicer extruder, the user's pick or the printer's. */
  flows: NozzleFlowName[];
  extruders: number;
  /**
   * Whether the request carries the flow: the user picked it or a printer
   * said it. Otherwise the backend reads it from the printers the caller may
   * use, which this dialog may not see without printers:read.
   */
  send: boolean;
  /** Whether the flows are the user's own, so no printer hint applies. */
  picked: boolean;
  fromPrinterName: string | null;
  pick: (flows: NozzleFlowName[]) => void;
}

export function useSliceNozzleFlows(opts: {
  printers: LoadedSpoolPrinter[];
  model: string | null | undefined;
  /** Preset names to read the nozzle size from, the most specific first. */
  profileNames: (string | null | undefined)[];
  enabled: boolean;
}): SliceNozzleFlows {
  const { printers, model, profileNames, enabled } = opts;
  let diameter: string | null = null;
  for (const name of profileNames) {
    diameter = diameter ?? profileNozzleDiameter(name);
  }
  const extruders = extruderCount(model);
  const show = enabled && hasNozzleFlowChoice(model);
  const fromPrinter = useMemo(
    () => defaultNozzleFlows(printers, model, diameter),
    [printers, model, diameter],
  );
  // The user's own pick; kept while it fits the profile's extruder count.
  const [chosen, setChosen] = useState<NozzleFlowName[] | null>(null);
  const picked = chosen != null && chosen.length === extruders;
  const flows: NozzleFlowName[] = picked
    ? chosen
    : (fromPrinter?.flows ?? Array<NozzleFlowName>(extruders).fill('Standard'));
  return {
    show,
    flows,
    extruders,
    send: show && (picked || fromPrinter != null),
    picked,
    fromPrinterName: fromPrinter?.printerName ?? null,
    pick: setChosen,
  };
}
