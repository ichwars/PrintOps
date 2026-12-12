import { describe, expect, it } from 'vitest';
import type { ColorCatalogEntry } from '../../api/client';
import { catalogColorsForPreset } from '../../utils/presetCatalogColors';

const entry = (id: number, material: string | null, overrides: Partial<ColorCatalogEntry> = {}): ColorCatalogEntry => ({
  id, material, manufacturer: 'Bambu Lab', color_name: 'Ocean Blue', hex_color: '#1188ff', is_default: true,
  ...overrides,
});

describe('preset colour catalogue', () => {
  it('uses the exact variant and prefers the locally edited item for a duplicate', () => {
    const rows = [
      entry(1, 'TPU 95A HF'),
      entry(2, 'TPU 95A'),
      entry(3, 'TPU 95A', { is_default: false, hex_color: '#6633cc' }),
      entry(4, null, { color_name: 'Custom Pink' }),
      entry(5, 'TPU 95A', { manufacturer: 'Other' }),
    ];
    expect(catalogColorsForPreset(rows, 'Bambu TPU 95A', 'Bambu').map(row => row.id)).toEqual([3, 4]);
  });

  it('keeps the existing material fallback for a variant without exact colours', () => {
    const rows = [entry(1, 'PLA Silk'), entry(2, 'PETG HF')];
    expect(catalogColorsForPreset(rows, 'Bambu PLA Silk+', 'Bambu')).toEqual([rows[0]]);
  });
});
