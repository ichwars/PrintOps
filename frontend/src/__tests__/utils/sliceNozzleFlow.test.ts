import { describe, it, expect } from 'vitest';
import type { LoadedSpoolPrinter } from '../../api/client';
import {
  defaultNozzleFlows,
  extruderCount,
  hasNozzleFlowChoice,
  profileNozzleDiameter,
} from '../../utils/sliceNozzleFlow';

function printer(model: string, nozzles: LoadedSpoolPrinter['nozzles']): LoadedSpoolPrinter {
  return { id: 1, name: 'Attic', model, ams: [], external: [], external_holders: 1, nozzles };
}

describe('sliceNozzleFlow — model spellings (#438)', () => {
  it('resolves the internal codes the printer and 3MF metadata report', () => {
    // N10 is the H3C, N11 the P3C, N6 the X2D, N7 the P2S.
    expect(hasNozzleFlowChoice('N10')).toBe(false);
    expect(hasNozzleFlowChoice('N11')).toBe(false);
    expect(hasNozzleFlowChoice('N6')).toBe(true);
    expect(extruderCount('N6')).toBe(2);
    expect(extruderCount('N10')).toBe(1);
  });

  it('offers nothing where there is nothing to choose', () => {
    for (const model of ['A1', 'A1M', 'A1 Mini', 'P3C', 'N11']) expect(hasNozzleFlowChoice(model)).toBe(false);
  });

  it('offers nothing on a hotend rack, whose flow comes from the rack', () => {
    for (const model of ['H2C', 'O1C', 'O1C2', 'H3C', 'N10', 'Bambu Lab H3C']) {
      expect(hasNozzleFlowChoice(model)).toBe(false);
    }
  });

  it('offers the choice on a printer sold with both flows', () => {
    for (const model of ['P2S', 'N7', 'H2D', 'X2D', 'Bambu Lab P2S']) expect(hasNozzleFlowChoice(model)).toBe(true);
  });

  it('counts a dual-nozzle printer’s extruders by its code or name', () => {
    expect(extruderCount('Bambu Lab H2D')).toBe(2);
    expect(extruderCount('O1D')).toBe(2);
    expect(extruderCount('P2S')).toBe(1);
  });

  it('takes no flow from a rack printer’s single nozzle report', () => {
    const rack = printer('H2C', [
      { extruder_id: 1, diameter: '0.4', flow: 'High Flow' },
      { extruder_id: 0, diameter: '0.4', flow: 'Standard' },
    ]);
    expect(defaultNozzleFlows([rack], 'H2C', '0.4')).toBeNull();
    expect(defaultNozzleFlows([rack], 'N10', '0.4')).toBeNull();
  });

  it('still reads one flow per extruder of a normal printer', () => {
    const p2s = printer('P2S', [{ extruder_id: 0, diameter: '0.8', flow: 'High Flow' }]);
    expect(defaultNozzleFlows([p2s], 'P2S', '0.8')).toEqual({ flows: ['High Flow'], printerName: 'Attic' });
    const h2d = printer('H2D', [
      { extruder_id: 1, diameter: '0.4', flow: 'High Flow' },
      { extruder_id: 0, diameter: '0.4', flow: 'Standard' },
    ]);
    expect(defaultNozzleFlows([h2d], 'H2D', '0.4')?.flows).toEqual(['High Flow', 'Standard']);
  });

  it('reads the nozzle size from the profile name', () => {
    expect(profileNozzleDiameter('Bambu Lab P2S 0.8 nozzle')).toBe('0.8');
    expect(profileNozzleDiameter('Bambu Lab P2S')).toBeNull();
    expect(profileNozzleDiameter(null)).toBeNull();
  });
});
