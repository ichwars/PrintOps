/**
 * The filament card's BBL/GEN badge without a read tag (#685).
 *
 * The external slot has no tag reader, so a Bambu Lab spool there read GEN
 * next to its Bambu preset, which looked as if the generic profile had been
 * picked. Without a tag, the assigned spool's brand (inventory or Spoolman)
 * decides; the preset does not, as a Bambu preset on another maker's spool is
 * common. A read tag still reads BBL whatever spool is assigned.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { isBambuLabBrand } from '../../utils/amsHelpers';

const SRC = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const source = (path: string) => readFileSync(join(SRC, path), 'utf8');

describe('isBambuLabBrand', () => {
  it('matches the brand, not a word that starts like it', () => {
    expect(['Bambu Lab', ' BAMBU LAB ', 'BambuLab', 'Bambu'].map(isBambuLabBrand)).toEqual([true, true, true, true]);
    expect(['Bambuddy spools', 'Sunlu', '', null, undefined].map(isBambuLabBrand)).toEqual([
      false,
      false,
      false,
      false,
      false,
    ]);
  });
});

describe('the filament card badge', () => {
  const card = source('components/FilamentHoverCard.tsx');

  it('goes by the tag, then by the assigned spool brand', () => {
    expect(card).toContain("const isBambuLab = data.vendor === 'Bambu Lab' || isBambuLabBrand(inventory?.assignedSpool?.brand)");
    expect(card).toContain("{isBambuLab ? 'BBL' : 'GEN'}");
    // The badge must not go back to the bare vendor check.
    expect(card).not.toContain("{data.vendor === 'Bambu Lab' ? 'BBL' : 'GEN'}");
  });
});
