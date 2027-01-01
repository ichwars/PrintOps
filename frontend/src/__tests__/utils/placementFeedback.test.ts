import { describe, it, expect } from 'vitest';
import {
  currentFeedback,
  feedbackFrom,
  placementKey,
  type PlacementFeedback,
  type PlacementScope,
} from '../../utils/placementFeedback';
import type { ObjectRotationMap } from '../../utils/sliceObjectRotation';
import type { PlacementCheckResponse } from '../../api/client/types/settings-slicer';

const edit = (index: number, values: Partial<ObjectRotationMap[number]> = {}) => ({
  instance_index: index,
  x: 0,
  y: 0,
  z: 0,
  translate_x_mm: 0,
  translate_y_mm: 0,
  ...values,
});

const refused: PlacementCheckResponse = {
  checked: true,
  violation: {
    message: 'Plate 1: object #1 is outside the selected-printer bed. Move it inside the bed.',
    kind: 'outside_bed',
    instance_indices: [0],
  },
};

describe('placementFeedback', () => {
  it('keys a placement by its edits, in build order', () => {
    const first: ObjectRotationMap = { 2: edit(2, { z: 90 }), 0: edit(0, { translate_x_mm: -5 }) };
    const second: ObjectRotationMap = { 0: edit(0, { translate_x_mm: -5 }), 2: edit(2, { z: 90 }) };
    expect(placementKey(first)).toBe(placementKey(second));
    expect(placementKey(first)).not.toBe(placementKey({ 0: edit(0, { translate_x_mm: -4 }) }));
    // No entry and an untouched entry are the same placement: neither is sent.
    expect(placementKey({})).toBe('');
  });

  it('reports the refusal with the objects it names', () => {
    const feedback = feedbackFrom(refused, 'k');
    expect(feedback).toEqual({
      forKey: 'k',
      message: refused.violation!.message,
      kind: 'outside_bed',
      instances: [0],
    });
  });

  it('says nothing when the preflight passed or could not judge', () => {
    expect(feedbackFrom({ checked: true, violation: null }, 'k')).toBeNull();
    // `checked: false` means nobody looked — not that the layout is fine.
    expect(feedbackFrom({ checked: false, violation: null }, 'k')).toBeNull();
  });

  it('drops a refusal that no longer describes the placement on screen', () => {
    const rotations: ObjectRotationMap = { 0: edit(0, { translate_x_mm: -5 }) };
    const feedback: PlacementFeedback = {
      forKey: placementKey(rotations),
      message: 'no',
      kind: 'outside_bed',
      instances: [0],
    };
    expect(currentFeedback(feedback, rotations)).toBe(feedback);
    expect(currentFeedback(feedback, { 0: edit(0, { translate_x_mm: 5 }) })).toBeNull();
    expect(currentFeedback(null, rotations)).toBeNull();
  });

  it('retires a refusal that belongs to another printer or another layout switch', () => {
    const rotations: ObjectRotationMap = { 0: edit(0, { translate_x_mm: -5 }) };
    const scope: PlacementScope = {
      printerPreset: { source: 'local', id: '1' },
      useEmbeddedSettings: false,
      plate: 1,
      autoOrient: false,
      autoArrange: false,
      copies: 1,
    };
    const feedback: PlacementFeedback = {
      forKey: placementKey(rotations, scope),
      message: 'no',
      kind: 'outside_bed',
      instances: [0],
    };

    expect(currentFeedback(feedback, rotations, scope)).toBe(feedback);
    // A printer with a larger bed must be asked again, not inherit the verdict.
    expect(
      currentFeedback(feedback, rotations, { ...scope, printerPreset: { source: 'local', id: '2' } }),
    ).toBeNull();
    // Nor may a refusal outlive the slice geometry it judged.
    expect(currentFeedback(feedback, rotations, { ...scope, autoOrient: true })).toBeNull();
    expect(currentFeedback(feedback, rotations, { ...scope, copies: 2 })).toBeNull();
  });
});
