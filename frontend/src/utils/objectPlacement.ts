import type { ObjectRotation } from '../api/client/types/settings-slicer';

/** The five values `ObjectRotation` carries; the instance index stays with the map. */
export type PlacementValues = Omit<ObjectRotation, 'instance_index'>;

export type PlacementMode = 'move' | 'rotate';

/**
 * One of the object's own axes, in the printer's coordinates.
 *
 * A rotation may turn about any of the three; a translation only moves along
 * X and Y, because the object keeps its relationship to the bed.
 */
export type PlacementAxis = 'x' | 'y' | 'z';

export interface PlacementPoint {
  x: number;
  y: number;
  z: number;
}

/** A direction on the plate, in the printer's own X/Y. */
export interface PlacementDirection {
  x: number;
  y: number;
}

/** Axis-aligned bounds, in the viewer's own coordinates. */
export interface PlacementBounds {
  min: PlacementPoint;
  max: PlacementPoint;
}

export interface PlacementGround {
  /** Unit direction on the plate that a rightward drag pushes the object. */
  right: PlacementDirection;
  /** Unit direction that a drag towards the top of the screen pushes it. */
  forward: PlacementDirection;
  /**
   * Millimetres per pixel for the vertical drag.
   *
   * A pixel of screen height covers more plate than a pixel of screen width
   * once the camera tilts, by the same angle the plate is foreshortened by.
   */
  forwardMmPerPixel: number;
}

export interface PlacementDrag {
  mode: PlacementMode;
  /**
   * The axis the hand has locked, if any.
   *
   * A drag without a lock has to guess: a horizontal pull yaws, a vertical one
   * tips. Locking an axis is what puts the other four values within reach of
   * the mouse alone — the guess can only ever produce two of them, and a
   * translation is the same drag as a rotation.
   */
  axis?: PlacementAxis | null;
  /** Horizontal drag since the gesture started, in screen pixels, right positive. */
  deltaX: number;
  /** Vertical drag since the gesture started, in screen pixels, down positive. */
  deltaY: number;
  /** Millimetres one pixel covers at the depth of the object being dragged. */
  mmPerPixel: number;
  /**
   * Where the screen points on the plate, once the camera has been orbited.
   *
   * Left out, a rightward drag is printer +X and a drag towards the top of the
   * screen is printer +Y. A viewer that knows its camera passes the plate
   * directions it sees instead, so the object keeps following the cursor after
   * the view was turned — without this, orbiting to the far side makes a
   * rightward drag move the object left.
   */
  ground?: PlacementGround;
}

const PLATE_RIGHT: PlacementDirection = { x: 1, y: 0 };
const PLATE_FORWARD: PlacementDirection = { x: 0, y: 1 };
// Floor for the camera's elevation sine, so a view almost parallel to the
// plate cannot blow the vertical drag up to a full bed per pixel.
const MIN_VIEW_SINE = 0.1;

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

/**
 * Millimetres per pixel for the vertical drag of an orbited camera.
 *
 * The plate is seen at the camera's elevation: flat from above, edge-on from
 * the side. A pixel of screen height therefore covers `1 / sin(elevation)`
 * times the ground a pixel of width covers. The sine is floored so a camera
 * grazing the plate cannot turn a small wobble into a jump across the bed.
 */
export function forwardMillimetersPerPixel(mmPerPixel: number, elevation: number): number {
  if (!Number.isFinite(mmPerPixel) || !Number.isFinite(elevation)) return 0;
  const sine = Math.max(MIN_VIEW_SINE, Math.abs(Math.sin(elevation)));
  return mmPerPixel / sine;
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
 * A locked axis wins, which is how Y becomes reachable: no drag direction
 * belongs to it on its own. Unlocked, a mostly horizontal pull yaws the object
 * (printer Z) and a mostly vertical one tips it over (printer X). The tie goes
 * to the yaw, so a small jitter out of a horizontal drag does not flip the axis
 * under the hand.
 */
export function rotationAxisForDrag(
  deltaX: number,
  deltaY: number,
  locked?: PlacementAxis | null,
): PlacementAxis {
  if (locked) return locked;
  return Math.abs(deltaX) >= Math.abs(deltaY) ? 'z' : 'x';
}

/**
 * The pixel delta that turns the object about `axis`.
 *
 * Z is the turntable — its handle is the horizontal pull, seen from above — and
 * X and Y both tip the object over, which the screen shows vertically. One
 * delta per axis, never the dominant of the two: which of them is larger can
 * change in the middle of a gesture, and a turn that swaps its input halfway
 * through jumps instead of following the hand.
 */
export function rotationDragPixels(deltaX: number, deltaY: number, axis: PlacementAxis): number {
  return axis === 'z' ? deltaX : deltaY;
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
  const locked = drag.axis ?? null;
  if (drag.mode === 'move') {
    const right = drag.ground?.right ?? PLATE_RIGHT;
    const forward = drag.ground?.forward ?? PLATE_FORWARD;
    const rightward = screenDeltaToMillimeters(drag.deltaX, drag.mmPerPixel);
    // Dragging up pushes the object away from the camera; the screen reports
    // the opposite sign.
    const awayward = screenDeltaToMillimeters(
      -drag.deltaY,
      drag.ground?.forwardMmPerPixel ?? drag.mmPerPixel,
    );
    // The drag projected onto each plate axis. Locked, only the locked one is
    // written, so the other offset keeps the number it had.
    const alongX = rightward * right.x + awayward * forward.x;
    const alongY = rightward * right.y + awayward * forward.y;
    const onlyX = locked === 'x';
    const onlyY = locked === 'y';
    const moved: PlacementValues = { ...current };
    if (!onlyY) moved.translate_x_mm = roundToThousandth(current.translate_x_mm + alongX);
    if (!onlyX) moved.translate_y_mm = roundToThousandth(current.translate_y_mm + alongY);
    return moved;
  }

  const axis = rotationAxisForDrag(drag.deltaX, drag.deltaY, locked);
  const degrees = screenDeltaToDegrees(rotationDragPixels(drag.deltaX, drag.deltaY, axis));
  const turned: PlacementValues = { ...current };
  turned[axis] = roundToThousandth(current[axis] + degrees);
  return turned;
}
