import { describe, expect, it } from 'vitest';
import { transformedTriangleWinding } from '../../utils/triangleWinding';

describe('mirrored 3MF parts', () => {
  it('reverses each face only for an orientation-reversing transform', () => {
    const faces = [0, 1, 2, 1, 3, 2];
    expect(transformedTriangleWinding(faces, 1)).toBe(faces);
    expect(transformedTriangleWinding(faces, -1)).toEqual([0, 2, 1, 1, 2, 3]);
    expect(faces).toEqual([0, 1, 2, 1, 3, 2]);
  });

  it('preserves the original face order when two mirrors cancel', () => {
    const faces = [0, 1, 2];
    expect(transformedTriangleWinding(transformedTriangleWinding(faces, -1), -1)).toEqual(faces);
  });
});
