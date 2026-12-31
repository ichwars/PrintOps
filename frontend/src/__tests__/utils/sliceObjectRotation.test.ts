import { describe, it, expect } from 'vitest';
import {
  activeObjectRotations,
  isZeroRotation,
  parseFieldValue,
  ZERO_ROTATION,
} from '../../utils/sliceObjectRotation';

const zero = { instance_index: 0, ...ZERO_ROTATION };

describe('sliceObjectRotation', () => {
  it('treats an object nobody touched as a zero rotation', () => {
    expect(isZeroRotation(zero)).toBe(true);
    expect(isZeroRotation({ ...zero, x: 0.001 })).toBe(false);
    expect(isZeroRotation({ ...zero, translate_y_mm: -2 })).toBe(false);
  });

  it('sends only the edited objects, in build order', () => {
    const rotations = {
      4: { ...zero, instance_index: 4, translate_x_mm: 5 },
      0: { ...zero, instance_index: 0, z: 90 },
      2: zero,
    };

    expect(activeObjectRotations(rotations)).toEqual([
      { instance_index: 0, ...ZERO_ROTATION, z: 90 },
      { instance_index: 4, ...ZERO_ROTATION, translate_x_mm: 5 },
    ]);
  });

  it('sends nothing when every object sits where it came from', () => {
    expect(activeObjectRotations({})).toEqual([]);
    expect(activeObjectRotations({ 1: zero })).toEqual([]);
  });

  it('trusts the map key over a stale instance_index in the entry', () => {
    // The map is keyed by the object the editor drew, so a stale copy of the
    // entry cannot move a different build item on the plate.
    expect(activeObjectRotations({ 3: { ...zero, instance_index: 1, y: 10 } })).toEqual([
      { instance_index: 3, ...ZERO_ROTATION, y: 10 },
    ]);
  });
});

describe('parseFieldValue', () => {
  it('reads a typed value to a thousandth of a unit', () => {
    expect(parseFieldValue('45')).toBe(45);
    expect(parseFieldValue('-12.3456')).toBe(-12.346);
  });

  it('takes a comma as the decimal separator', () => {
    // A browser in a comma-decimal locale hands back "12,5"; Number() alone
    // would turn that into NaN and the field would snap to zero.
    expect(parseFieldValue('12,5')).toBe(12.5);
  });

  it('reads an emptied field as zero', () => {
    expect(parseFieldValue('')).toBe(0);
    expect(parseFieldValue('abc')).toBe(0);
  });
});
