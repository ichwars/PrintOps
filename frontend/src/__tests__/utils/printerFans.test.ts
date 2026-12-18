import { describe, it, expect } from 'vitest';
import { usesExhaustFanLabel } from '../../pages/printers/printer-fans';

describe('usesExhaustFanLabel', () => {
  it.each(['X1', 'X1C', 'X1E', 'P1S', 'BL-P003'])('labels %s as chamber fan', (model) => {
    expect(usesExhaustFanLabel(model)).toBe(false);
  });

  it.each(['P1P', 'C11', 'P2S', 'X2D', 'H2D', 'H2D Pro', 'H2C', 'H2S', 'H3C', 'N10', 'P3C', 'N11'])(
    'labels %s as exhaust fan',
    (model) => {
      expect(usesExhaustFanLabel(model)).toBe(true);
    }
  );
  it.each(['A1', 'A1 Mini', 'unknown', '', null])('does not enable the exhaust label for %s', (model) => {
    expect(usesExhaustFanLabel(model)).toBe(false);
  });
});
