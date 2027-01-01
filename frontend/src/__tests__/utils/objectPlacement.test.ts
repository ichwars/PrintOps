import { describe, it, expect } from 'vitest';
import {
  boundsCenter,
  DEGREES_PER_PIXEL,
  draggedPlacement,
  forwardMillimetersPerPixel,
  millimetersPerPixel,
  rotationAxisForDrag,
  rotationDragPixels,
  roundToThousandth,
  screenDeltaToDegrees,
  screenDeltaToMillimeters,
  type PlacementValues,
} from '../../utils/objectPlacement';

const untouched: PlacementValues = {
  x: 0,
  y: 0,
  z: 0,
  translate_x_mm: 0,
  translate_y_mm: 0,
};

describe('objectPlacement', () => {
  it('turns an object about the centre of its current bounds', () => {
    expect(
      boundsCenter({ min: { x: 0, y: 0, z: 0 }, max: { x: 10, y: 20, z: 30 } }),
    ).toEqual({ x: 5, y: 10, z: 15 });
    expect(
      boundsCenter({ min: { x: -4.5, y: 2, z: 0 }, max: { x: -4.5, y: 2, z: 0 } }),
    ).toEqual({ x: -4.5, y: 2, z: 0 });
  });

  it('measures the drag in millimetres at the depth of the object', () => {
    // 200 mm of visible height over 400 px is half a millimetre per pixel.
    expect(millimetersPerPixel(200, 400)).toBe(0.5);
    expect(screenDeltaToMillimeters(40, 0.5)).toBe(20);
    expect(screenDeltaToMillimeters(-40, 0.5)).toBe(-20);
  });

  it('reads a viewport it cannot measure as no movement at all', () => {
    expect(millimetersPerPixel(200, 0)).toBe(0);
    expect(millimetersPerPixel(0, 400)).toBe(0);
    expect(millimetersPerPixel(Number.NaN, 400)).toBe(0);
    expect(screenDeltaToMillimeters(40, 0)).toBe(0);
    expect(screenDeltaToMillimeters(Number.NaN, 0.5)).toBe(0);
  });

  it('rounds to a thousandth, the precision the number fields carry', () => {
    expect(roundToThousandth(0.1 + 0.2)).toBe(0.3);
    expect(roundToThousandth(1.23456)).toBe(1.235);
    expect(roundToThousandth(-1.23456)).toBe(-1.235);
    expect(roundToThousandth(Number.POSITIVE_INFINITY)).toBe(0);
  });

  it('converts a drag to degrees per pixel', () => {
    expect(DEGREES_PER_PIXEL).toBe(0.5);
    expect(screenDeltaToDegrees(90)).toBe(45);
    expect(screenDeltaToDegrees(-90)).toBe(-45);
    expect(screenDeltaToDegrees(90, 1)).toBe(90);
  });

  it('yaws on a horizontal pull and tips on a vertical one', () => {
    expect(rotationAxisForDrag(30, 2)).toBe('z');
    expect(rotationAxisForDrag(2, 30)).toBe('x');
    // A tie belongs to the yaw, so a jitter out of a horizontal drag keeps it.
    expect(rotationAxisForDrag(0, 0)).toBe('z');
    expect(rotationAxisForDrag(-30, 2)).toBe('z');
    expect(rotationAxisForDrag(2, -30)).toBe('x');
  });

  it('leaves an object alone when nothing moves', () => {
    for (const mode of ['move', 'rotate'] as const) {
      expect(
        draggedPlacement(untouched, { mode, deltaX: 0, deltaY: 0, mmPerPixel: 0.5 }),
      ).toEqual(untouched);
    }
  });

  it('moves along the plate, not up the screen', () => {
    const moved = draggedPlacement(untouched, {
      mode: 'move',
      deltaX: 40,
      deltaY: -20,
      mmPerPixel: 0.5,
    });
    expect(moved.translate_x_mm).toBe(20);
    // A drag towards the top of the screen pushes the object away from the
    // camera, which is the printer's +Y.
    expect(moved.translate_y_mm).toBe(10);
    expect(moved.x).toBe(0);
    expect(moved.z).toBe(0);
  });

  it('keeps a move on top of the offsets it started with', () => {
    const moved = draggedPlacement(
      { ...untouched, translate_x_mm: 7.5, translate_y_mm: -3 },
      { mode: 'move', deltaX: 9, deltaY: 0, mmPerPixel: 0.5 },
    );
    expect(moved.translate_x_mm).toBe(12);
    expect(moved.translate_y_mm).toBe(-3);
  });

  it('turns only the axis the pull belongs to', () => {
    const yawed = draggedPlacement(untouched, {
      mode: 'rotate',
      deltaX: 90,
      deltaY: 4,
      mmPerPixel: 0.5,
    });
    expect(yawed.z).toBe(45);
    expect(yawed.x).toBe(0);
    expect(yawed.y).toBe(0);

    const tipped = draggedPlacement(untouched, {
      mode: 'rotate',
      deltaX: 4,
      deltaY: 90,
      mmPerPixel: 0.5,
    });
    expect(tipped.x).toBe(45);
    expect(tipped.z).toBe(0);
  });

  it('rebuilds the angle from the start of the gesture instead of piling up', () => {
    const start = { ...untouched, z: 10 };
    const ended = draggedPlacement(start, {
      mode: 'rotate',
      deltaX: -30,
      deltaY: 0,
      mmPerPixel: 0.5,
    });
    expect(ended.z).toBe(-5);
    expect(draggedPlacement(start, { mode: 'rotate', deltaX: 0, deltaY: 0, mmPerPixel: 0.5 })).toEqual(start);
  });

  it('lands on a value a typed edit would produce', () => {
    const moved = draggedPlacement(untouched, {
      mode: 'move',
      deltaX: 3,
      deltaY: 0,
      mmPerPixel: 0.0007,
    });
    expect(moved.translate_x_mm).toBe(0.002);
    const yawed = draggedPlacement(untouched, {
      mode: 'rotate',
      deltaX: 1,
      deltaY: 0,
      mmPerPixel: 0.5,
    });
    expect(yawed.z).toBe(0.5);
  });

  it('follows the cursor after the camera was orbited', () => {
    // A view turned a quarter around: the plate's right now points at the
    // printer's -Y, and away from the camera is the printer's +X.
    const turned = {
      right: { x: 0, y: -1 },
      forward: { x: 1, y: 0 },
      forwardMmPerPixel: 0.5,
    };
    const moved = draggedPlacement(untouched, {
      mode: 'move',
      deltaX: 40,
      deltaY: -20,
      mmPerPixel: 0.5,
      ground: turned,
    });
    // 20 mm rightward along -Y, 10 mm away from the camera along +X.
    expect(moved.translate_x_mm).toBe(10);
    expect(moved.translate_y_mm).toBe(-20);
  });

  it('covers more plate per vertical pixel as the camera tilts', () => {
    // Seen from straight above the plate is flat and both drags measure the same.
    expect(forwardMillimetersPerPixel(0.5, Math.PI / 2)).toBeCloseTo(0.5, 6);
    // At 45 degrees a pixel of height covers the plate by 1 / sin(45).
    expect(forwardMillimetersPerPixel(0.5, Math.PI / 4)).toBeCloseTo(0.7071, 4);
    // Grazing the plate is clamped instead of jumping across the bed.
    expect(forwardMillimetersPerPixel(0.5, 0)).toBe(5);
    expect(forwardMillimetersPerPixel(Number.NaN, 1)).toBe(0);
  });
});

describe('objectPlacement axis lock (#838)', () => {
  it('lets a locked axis win over the direction the drag points', () => {
    expect(rotationAxisForDrag(30, 2, 'y')).toBe('y');
    expect(rotationAxisForDrag(2, 30, 'x')).toBe('x');
    expect(rotationAxisForDrag(0, 0, 'z')).toBe('z');
    // Without a lock nothing changed: the drag still decides.
    expect(rotationAxisForDrag(30, 2, null)).toBe('z');
  });

  it('turns Z with a horizontal pull and X and Y with a vertical one', () => {
    expect(rotationDragPixels(40, 7, 'z')).toBe(40);
    expect(rotationDragPixels(40, 7, 'x')).toBe(7);
    expect(rotationDragPixels(40, 7, 'y')).toBe(7);
  });

  it('turns about the locked axis and leaves the other two alone', () => {
    const turned = draggedPlacement(untouched, {
      mode: 'rotate',
      axis: 'y',
      deltaX: 90,
      deltaY: 90,
      mmPerPixel: 0.5,
    });
    // Y is a tip, not a turntable: the vertical pull turns it, the horizontal
    // one is not a second axis.
    expect(turned.y).toBe(45);
    expect(turned.x).toBe(0);
    expect(turned.z).toBe(0);

    const sideways = draggedPlacement(untouched, {
      mode: 'rotate',
      axis: 'y',
      deltaX: -40,
      deltaY: 0,
      mmPerPixel: 0.5,
    });
    expect(sideways.y).toBe(0);
  });

  it('follows one delta per axis, so a turn cannot flip mid-gesture', () => {
    // Crossing the diagonal changes which delta is larger. A locked axis that
    // read the larger one would jump from +50 to -50 degrees in one pixel.
    const before = draggedPlacement(untouched, {
      mode: 'rotate',
      axis: 'y',
      deltaX: 100,
      deltaY: -100,
      mmPerPixel: 0.5,
    });
    const after = draggedPlacement(untouched, {
      mode: 'rotate',
      axis: 'y',
      deltaX: 100,
      deltaY: -101,
      mmPerPixel: 0.5,
    });
    expect(before.y).toBe(-50);
    expect(after.y).toBe(-50.5);
  });

  it('moves along the locked plate axis and keeps the other offset', () => {
    const start = { ...untouched, translate_x_mm: 7.5 };
    const along = draggedPlacement(start, {
      mode: 'move',
      axis: 'x',
      deltaX: 40,
      deltaY: -20,
      mmPerPixel: 0.5,
    });
    expect(along.translate_x_mm).toBe(27.5);
    expect(along.translate_y_mm).toBe(0);

    const sideways = draggedPlacement(start, {
      mode: 'move',
      axis: 'y',
      deltaX: 40,
      deltaY: -20,
      mmPerPixel: 0.5,
    });
    // The locked offset takes the drag, the other one keeps its number.
    expect(sideways.translate_x_mm).toBe(7.5);
    expect(sideways.translate_y_mm).toBe(10);
  });

  it('reaches all five values without a number field', () => {
    const drag = (
      mode: 'move' | 'rotate',
      axis: 'x' | 'y' | 'z',
      deltaX: number,
      deltaY: number,
    ) => ({ mode, axis, deltaX, deltaY, mmPerPixel: 0.5 });
    let values: PlacementValues = untouched;
    values = draggedPlacement(values, drag('rotate', 'z', 40, 0));
    values = draggedPlacement(values, drag('rotate', 'x', 0, 40));
    values = draggedPlacement(values, drag('rotate', 'y', 0, -20));
    values = draggedPlacement(values, drag('move', 'x', 40, 0));
    values = draggedPlacement(values, drag('move', 'y', 0, -40));

    expect(values).toEqual({
      x: 20,
      y: -10,
      z: 20,
      translate_x_mm: 20,
      translate_y_mm: 20,
    });
  });
});
