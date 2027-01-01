import type { ObjectRotation } from '../api/client/types/settings-slicer';

/** The five values `ObjectRotation` carries; the instance index stays with the map. */
export type PlacementValues = Omit<ObjectRotation, 'instance_index'>;

export type PlacementMode = 'move' | 'rotate';

export interface PlacementPoint {
  x: number;
  y: number;
  z: number;
}

/** Axis-aligned bounds, in the viewer's own coordinates. */
export interface PlacementBounds {
  min: PlacementPoint;
  max: PlacementPoint;
}

export interface PlacementDrag {
  mode: PlacementMode;
  /** Horizontal drag since the gesture started, in screen pixels, right positive. */
  deltaX: number;
  /** Vertical drag since the gesture started, in screen pixels, down positive. */
  deltaY: number;
  /** Millimetres one pixel covers at the depth of the object being dragged. */
  mmPerPixel: number;
}

/**
 * Degrees per dragged pixel.
 *
 * A constant rather than a size-relative value: the object keeps turning at the
 * same rate whether the camera is zoomed in or out, which is what a hand
 * expects from a handle. Half a degree is 180 degrees across a 360 px drag.
 */
export const DEGREES_PER_PIXEL = 0.5;

/** Three decimals, the precision the number fields carry (see `parseFieldValue`). */
export function roundToThousandth(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.round(value * 1000) / 1000;
}

/**
 * The point a rotation turns around.
 *
 * The backend turns an object about the centre of its *current* bounds in
 * printer space (`_pivot_matrix`). Rebuilding that centre here keeps the 3D
 * view and the number fields showing the same object in the same place.
 */
export function boundsCenter(bounds: PlacementBounds): PlacementPoint {
  return {
    x: (bounds.min.x + bounds.max.x) / 2,
    y: (bounds.min.y + bounds.max.y) / 2,
    z: (bounds.min.z + bounds.max.z) / 2,
  };
}

/**
 * Millimetres per pixel for a perspective camera.
 *
 * `visibleHeightMm` is the height of the view frustum at the object's depth,
 * so the same drag moves an object the same distance no matter how far the
 * camera sits. A viewport with no height yet cannot be measured and reports 0,
 * which `screenDeltaToMillimeters` turns into "no movement" rather than NaN.
 */
export function millimetersPerPixel(visibleHeightMm: number, viewportHeightPx: number): number {
  if (!Number.isFinite(visibleHeightMm) || !Number.isFinite(viewportHeightPx)) return 0;
  if (visibleHeightMm <= 0 || viewportHeightPx <= 0) return 0;
  return visibleHeightMm / viewportHeightPx;
}

/** A horizontal drag in millimetres of object travel. */
export function screenDeltaToMillimeters(deltaPixels: number, mmPerPixel: number): number {
  if (!Number.isFinite(deltaPixels) || !Number.isFinite(mmPerPixel)) return 0;
  return roundToThousandth(deltaPixels * mmPerPixel);
}

/** A drag in degrees, at `DEGREES_PER_PIXEL` unless the caller says otherwise. */
export function screenDeltaToDegrees(
  deltaPixels: number,
  degreesPerPixel: number = DEGREES_PER_PIXEL,
): number {
  if (!Number.isFinite(deltaPixels) || !Number.isFinite(degreesPerPixel)) return 0;
  return roundToThousandth(deltaPixels * degreesPerPixel);
}

/**
 * The axis a drag turns the object around.
 *
 * A mostly horizontal pull yaws the object (printer Z), a mostly vertical one
 * tips it over (printer X). The tie goes to the yaw, so a small jitter out of a
 * horizontal drag does not flip the axis under the hand.
 */
export function rotationAxisForDrag(deltaX: number, deltaY: number): 'x' | 'z' {
  return Math.abs(deltaX) >= Math.abs(deltaY) ? 'z' : 'x';
}

/**
 * The placement a drag leaves behind, starting from the values it began with.
 *
 * Absolute rather than incremental: every pointer sample rebuilds the values
 * from the start of the gesture, so a dropped frame or a clamped sample cannot
 * leave the object drifting away from the cursor. Values are rounded like the
 * number fields round them, so dragging to a stop lands on the same number a
 * typed edit would.
 */
export function draggedPlacement(current: PlacementValues, drag: PlacementDrag): PlacementValues {
  if (drag.mode === 'move') {
    return {
      ...current,
      translate_x_mm: roundToThousandth(
        current.translate_x_mm + screenDeltaToMillimeters(drag.deltaX, drag.mmPerPixel),
      ),
      // Dragging up pushes the object away from the camera, which is the
      // printer's +Y; the screen reports the opposite sign.
      translate_y_mm: roundToThousandth(
        current.translate_y_mm - screenDeltaToMillimeters(drag.deltaY, drag.mmPerPixel),
      ),
    };
  }

  const axis = rotationAxisForDrag(drag.deltaX, drag.deltaY);
  const degrees = axis === 'z'
    ? screenDeltaToDegrees(drag.deltaX)
    : screenDeltaToDegrees(drag.deltaY);
  return axis === 'z'
    ? { ...current, z: roundToThousandth(current.z + degrees) }
    : { ...current, x: roundToThousandth(current.x + degrees) };
}
