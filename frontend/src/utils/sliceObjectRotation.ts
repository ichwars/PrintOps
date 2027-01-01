import type { ObjectRotation } from '../api/client/types/settings-slicer';

/** Per-build-item manual edits, keyed by the item's index in the 3MF's `<build>` list. */
export type ObjectRotationMap = Record<number, ObjectRotation>;

export const ZERO_ROTATION: Omit<ObjectRotation, 'instance_index'> = {
  x: 0,
  y: 0,
  z: 0,
  translate_x_mm: 0,
  translate_y_mm: 0,
};

export function isZeroRotation(rotation: ObjectRotation): boolean {
  return (
    rotation.x === 0 &&
    rotation.y === 0 &&
    rotation.z === 0 &&
    rotation.translate_x_mm === 0 &&
    rotation.translate_y_mm === 0
  );
}

/**
 * The edits that actually go to the slicer.
 *
 * An untouched object must not be sent: the backend writes every entry it
 * receives into the model, so a zero entry would replace the source's own
 * transform with nothing. Ordering by index keeps the request stable between
 * renders and between the two slice paths that share it (#760).
 */
export function activeObjectRotations(rotations: ObjectRotationMap): ObjectRotation[] {
  return Object.entries(rotations)
    .map(([index, rotation]) => ({ ...rotation, instance_index: Number(index) }))
    .filter((rotation) => !isZeroRotation(rotation))
    .sort((a, b) => a.instance_index - b.instance_index);
}

/**
 * A typed field value as the number the request carries.
 *
 * An emptied number field reads 0, and the value is kept to a thousandth of a
 * unit so the request says what the field showed. A browser in a
 * comma-decimal locale can hand back `12,5`, which `Number()` rejects, so the
 * separator is folded into a point first.
 */
export function parseFieldValue(raw: string): number {
  const parsed = Number(raw.replace(',', '.'));
  if (!Number.isFinite(parsed)) return 0;
  return Math.round(parsed * 1000) / 1000;
}
