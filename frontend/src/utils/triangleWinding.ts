/** Keep a triangle's visible side when a transform reverses coordinate orientation. */
export function transformedTriangleWinding(triangles: number[], determinant: number): number[] {
  if (determinant >= 0) return triangles;
  const result = [...triangles];
  for (let index = 0; index + 2 < triangles.length; index += 3) {
    result[index + 1] = triangles[index + 2];
    result[index + 2] = triangles[index + 1];
  }
  return result;
}
