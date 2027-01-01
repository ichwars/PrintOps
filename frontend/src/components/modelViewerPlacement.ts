/**
 * Placement maths for the 3D view (#838).
 *
 * Everything here turns the Slice dialog's `object_rotations` map into scene
 * transforms and back: the rotation about the object's own bounds, the height
 * repair, and the camera basis a drag needs. It follows the backend rule in
 * `_pivot_adjustment` and lives beside `ModelViewer` rather than inside it so
 * the component stays about the scene it builds.
 */

import * as THREE from 'three';
import type { ObjectRotation } from '../api/client/types/settings-slicer';
import { isZeroRotation, type ObjectRotationMap } from '../utils/sliceObjectRotation';
import { forwardMillimetersPerPixel, type PlacementGround } from '../utils/objectPlacement';

const VIEW_AXIS_X = new THREE.Vector3(1, 0, 0);
const VIEW_AXIS_Y = new THREE.Vector3(0, 1, 0);
const VIEW_AXIS_Z = new THREE.Vector3(0, 0, 1);
const SELECTED_EMISSIVE = new THREE.Color(0x1f7a3d);
const VIOLATION_EMISSIVE = new THREE.Color(0x7f1d1d);
const IDLE_EMISSIVE = new THREE.Color(0x000000);

/** How an item is currently marked in the scene. */
export type ItemTint = 'idle' | 'selected' | 'violating';

/**
 * The view-space turn behind the backend's printer-space rotation.
 *
 * `createGeometryFromMesh` swaps the 3MF's Y and Z to reach three.js's Y-up
 * world, and that swap mirrors the space — so each printer axis lands on a
 * view axis with the opposite sign. The backend composes Z, then Y, then X
 * (`Rz @ Ry @ Rx`); mirroring is a homomorphism, so the same order runs here
 * with the axes renamed.
 */
function placementQuaternion(rotation: ObjectRotation): THREE.Quaternion {
  const quarter = (axis: THREE.Vector3, degrees: number) =>
    new THREE.Quaternion().setFromAxisAngle(axis, THREE.MathUtils.degToRad(-degrees));
  return quarter(VIEW_AXIS_Y, rotation.z)
    .multiply(quarter(VIEW_AXIS_Z, rotation.y))
    .multiply(quarter(VIEW_AXIS_X, rotation.x));
}

/**
 * Lowest point of the item once turned, measured from the pivot.
 *
 * Exact rather than an axis-aligned box: a box grown around a turned object
 * would lift it by up to its own diagonal, and the preview would show a height
 * the slice does not produce. Helpers stay out of it for the same reason they
 * stay out of the pivot.
 */
function rotatedBottom(
  item: THREE.Group,
  rotationMatrix: THREE.Matrix4,
  centre: THREE.Vector3,
): number {
  const vertex = new THREE.Vector3();
  let bottom = Number.POSITIVE_INFINITY;
  item.traverse((child) => {
    if (!(child instanceof THREE.Mesh) || child.userData.nonPrinted === true) return;
    const position = child.geometry.getAttribute('position');
    if (!position) return;
    for (let i = 0; i < position.count; i += 1) {
      vertex.fromBufferAttribute(position, i).sub(centre).applyMatrix4(rotationMatrix);
      if (vertex.y < bottom) bottom = vertex.y;
    }
  });
  return bottom;
}

function tintItem(item: THREE.Group, tint: ItemTint): void {
  const emissive =
    tint === 'violating' ? VIOLATION_EMISSIVE : tint === 'selected' ? SELECTED_EMISSIVE : IDLE_EMISSIVE;
  item.traverse((child) => {
    if (!(child instanceof THREE.Mesh)) return;
    const materials = Array.isArray(child.material) ? child.material : [child.material];
    for (const material of materials) {
      if (material instanceof THREE.MeshPhongMaterial) material.emissive.copy(emissive);
    }
  });
}

/**
 * Place one build item the way the slice will.
 *
 * Rotation about the centre of the item's current bounds, then the offsets,
 * then the lift that returns it to the height it started at — the order
 * `_pivot_adjustment` uses, so the preview cannot show a placement the slicer
 * will not produce.
 */
function applyItemPlacement(item: THREE.Group, rotation: ObjectRotation | undefined, tint: ItemTint): void {
  tintItem(item, tint);
  const bounds = item.userData.bounds as THREE.Box3 | undefined;
  if (!rotation || isZeroRotation(rotation) || !bounds || bounds.isEmpty()) {
    item.matrix.identity();
    item.matrixWorldNeedsUpdate = true;
    return;
  }

  const centre = bounds.getCenter(new THREE.Vector3());
  const rotationMatrix = new THREE.Matrix4().makeRotationFromQuaternion(
    placementQuaternion(rotation),
  );
  // The lift depends on the angles alone, so a drag that only slides the
  // object along the plate reuses the last pass over its vertices.
  const angleKey = `${rotation.x}|${rotation.y}|${rotation.z}`;
  if (item.userData.placementKey !== angleKey) {
    const bottom = rotatedBottom(item, rotationMatrix, centre);
    item.userData.placementKey = angleKey;
    item.userData.placementLift = Number.isFinite(bottom) ? bounds.min.y - bottom : 0;
  }
  const lift = item.userData.placementLift as number;

  item.matrix
    .makeTranslation(
      centre.x + rotation.translate_x_mm,
      lift,
      centre.z + rotation.translate_y_mm,
    )
    .multiply(rotationMatrix)
    .multiply(new THREE.Matrix4().makeTranslation(-centre.x, -centre.y, -centre.z));
  item.matrixWorldNeedsUpdate = true;
}

/**
 * Walk the model's item groups and give each one its placement and its mark.
 *
 * Grouped by the build index rather than by scene order: the map the number
 * fields write is keyed by that index, so the two paths cannot drift apart.
 * `violating` holds the items the layout preflight refused (#838); they stay
 * editable, they just say so.
 */
export function applyGroupPlacements(
  group: THREE.Group,
  rotations: ObjectRotationMap,
  selectedObjectIndex: number | null,
  violating: readonly number[] = [],
): void {
  for (const child of group.children) {
    if (!(child instanceof THREE.Group)) continue;
    const index: unknown = child.userData.instanceIndex;
    if (typeof index !== 'number') continue;
    const tint: ItemTint = violating.includes(index)
      ? 'violating'
      : selectedObjectIndex === index
        ? 'selected'
        : 'idle';
    applyItemPlacement(child, rotations[index], tint);
  }
}

/** The nearest ancestor that carries a build index — the object a click names. */
export function instanceIndexOf(object: THREE.Object3D | null): number | null {
  let current: THREE.Object3D | null = object;
  while (current) {
    const index: unknown = current.userData.instanceIndex;
    if (typeof index === 'number') return index;
    current = current.parent;
  }
  return null;
}

/** The build item behind a scene object, found by its build index. */
export function itemGroupOf(group: THREE.Object3D | null, instanceIndex: number): THREE.Group | null {
  if (!group) return null;
  for (const child of group.children) {
    if (child instanceof THREE.Group && child.userData.instanceIndex === instanceIndex) return child;
  }
  return null;
}

/**
 * The centre of one item in world coordinates, for pinning a label to it.
 *
 * Returns null when the item has no geometry to measure, so a caller can skip
 * the label rather than park it at the origin.
 */
export function itemWorldAnchor(item: THREE.Group, target: THREE.Vector3): THREE.Vector3 | null {
  const bounds = item.userData.bounds as THREE.Box3 | undefined;
  if (!bounds || bounds.isEmpty()) return null;
  item.updateWorldMatrix(true, false);
  return target.copy(bounds.getCenter(new THREE.Vector3())).applyMatrix4(item.matrixWorld);
}

/**
 * Where the screen points on the plate, for the camera as it stands.
 *
 * The plate is the printer's X/Y, which is the view's X/Z. Screen-right comes
 * from the camera's own basis; screen-up becomes the plate direction pointing
 * away from the camera, shortened by the angle the plate is seen at. A camera
 * looking straight down has no azimuth to read and keeps the plain axes.
 */
export function plateGround(
  camera: THREE.PerspectiveCamera,
  target: THREE.Vector3,
  mmPerPixel: number,
): PlacementGround {
  const ground: PlacementGround = {
    right: { x: 1, y: 0 },
    forward: { x: 0, y: 1 },
    forwardMmPerPixel: mmPerPixel,
  };
  if (target.distanceTo(camera.position) <= 0) return ground;

  const toCamera = new THREE.Vector3().subVectors(camera.position, target);
  const elevation = Math.asin(THREE.MathUtils.clamp(toCamera.clone().normalize().y, -1, 1));
  ground.forwardMmPerPixel = forwardMillimetersPerPixel(mmPerPixel, elevation);

  toCamera.y = 0;
  if (toCamera.lengthSq() <= 1e-6) return ground;
  toCamera.normalize();
  // cross(up, toCamera): a rightward pull follows the camera's own right hand.
  ground.right = { x: toCamera.z, y: -toCamera.x };
  ground.forward = { x: -toCamera.x, y: -toCamera.z };
  return ground;
}
