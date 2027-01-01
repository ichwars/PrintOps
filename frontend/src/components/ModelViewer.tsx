import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { transformedTriangleWinding } from '../utils/triangleWinding';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js';
import JSZip from 'jszip';
import { Loader2, RotateCcw, ZoomIn, ZoomOut } from 'lucide-react';
import { Button } from './Button';
import { isWebGLAvailable } from '../utils/webglSupport';
import { loadStepPreview, type StepMesh } from '../utils/stepPreview';
import { getAuthToken } from '../api/client';
import type { ObjectRotation } from '../api/client/types/settings-slicer';
import { isZeroRotation, ZERO_ROTATION, type ObjectRotationMap } from '../utils/sliceObjectRotation';
import {
  draggedPlacement,
  forwardMillimetersPerPixel,
  millimetersPerPixel,
  type PlacementGround,
  type PlacementMode,
  type PlacementValues,
} from '../utils/objectPlacement';

const DEFAULT_BUILD_VOLUME = { x: 256, y: 256, z: 256 };

// The volume types the backend leaves out of its pivot and its height repair
// (`_NON_PRINTED_PART_TYPES`). An off-centre helper must not move the point an
// object turns about, or the preview would show a placement the slice cannot.
const NON_PRINTED_PART_TYPES = new Set([
  'modifier_part',
  'negative_part',
  'support_enforcer',
  'support_blocker',
]);

interface BuildVolume {
  x: number;
  y: number;
  z: number;
}

interface ModelViewerProps {
  url: string;
  onSnapshot?: (blob: Blob) => void;
  fileType?: string;
  buildVolume?: BuildVolume;
  filamentColors?: string[];
  selectedPlateId?: number | null;
  className?: string;
  /**
   * Per-object edits, keyed by the build item's index — the same map the
   * number fields write (#760). Supplying it places the objects here; leaving
   * it out leaves the view exactly as the file placed them.
   */
  objectRotations?: ObjectRotationMap;
  /** What a drag on an object does. Ignored without `onObjectRotationsChange`. */
  mode?: PlacementMode;
  selectedObjectIndex?: number | null;
  onSelectObject?: (index: number | null) => void;
  /**
   * Present means the view is an editor: a press on an object selects it and
   * drags it, a press anywhere else orbits the camera as before.
   */
  onObjectRotationsChange?: (next: ObjectRotationMap) => void;
  /**
   * The build items that belong to the plate on screen, from the backend's
   * own instance list. The preview reads plate membership per object, which
   * cannot tell two copies of one object apart, so an item outside this list
   * stays unpickable — better a dead click than an edit on another plate.
   */
  editableObjectIndices?: number[];
}

interface MeshData {
  vertices: number[];
  triangles: number[];
  extruder: number; // Per-mesh extruder index for coloring
  // A modifier, negative or support volume: drawn, but never printed, so it
  // must not decide where the object's pivot or its height sits.
  nonPrinted?: boolean;
}

interface ObjectData {
  id: string;
  meshes: MeshData[];
  defaultExtruder: number; // Default extruder for object (used if mesh doesn't have specific one)
  plateId?: number | null;
}

interface BuildItem {
  /** Position of this item in the 3MF's `<build>` list — the key of `object_rotations`. */
  instanceIndex: number;
  objectId: string;
  transform: THREE.Matrix4;
  extruder?: number; // Can override object's extruder
  plateId?: number | null;
}

interface Parsed3MFData {
  objects: Map<string, ObjectData>;
  buildItems: BuildItem[];
  plateBounds: Map<number, { minX: number; minY: number; maxX: number; maxY: number }>;
  plateOffsets: Map<number, { offsetX: number; offsetY: number }>;
}

// Yield to the browser event loop so the main thread can repaint, process
// user input (especially the modal's close button), and avoid the
// "page unresponsive" dialog while we crunch through large 3MFs in
// straight-line JS. setTimeout(_, 0) is sufficient — we don't need rAF
// here, the goal is just to surrender control so queued tasks run.
function nextTick(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

// Yield once per N iterations of a hot loop. Picked so each batch is
// ~5-10 ms of work on a typical desktop — fine-grained enough to keep
// frames flowing, coarse enough not to drown the loop in setTimeout
// dispatch overhead. Adjust if profiling shows otherwise.
const YIELD_EVERY_N_VERTICES = 20000;
const YIELD_EVERY_N_TRIANGLES = 20000;

// Parse 3MF transform - keep in 3MF coordinate space (Z-up)
function parseTransform3MF(transformStr: string | null): THREE.Matrix4 {
  const matrix = new THREE.Matrix4();
  if (!transformStr) {
    return matrix; // Identity matrix
  }

  // 3MF transform is a 3x4 affine matrix in row-major order:
  // "m00 m01 m02 m10 m11 m12 m20 m21 m22 m30 m31 m32"
  // Where (m30, m31, m32) is the translation vector
  const values = transformStr.trim().split(/\s+/).map(parseFloat);
  if (values.length >= 12) {
    // Three.js Matrix4.set takes row-major order arguments:
    // set(n11, n12, n13, n14, n21, n22, n23, n24, n31, n32, n33, n34, n41, n42, n43, n44)
    // 3MF row-major: m00, m01, m02, m10, m11, m12, m20, m21, m22, m30, m31, m32
    matrix.set(
      values[0], values[1], values[2], values[9],   // m00, m01, m02, tx
      values[3], values[4], values[5], values[10],  // m10, m11, m12, ty
      values[6], values[7], values[8], values[11],  // m20, m21, m22, tz
      0, 0, 0, 1
    );
  }
  return matrix;
}

// Alias for backwards compatibility
const parseTransform = parseTransform3MF;

async function parseMeshFromDoc(doc: Document, defaultExtruder: number = 0): Promise<MeshData[]> {
  const meshes: MeshData[] = [];
  const meshElements = doc.getElementsByTagName('mesh');

  for (let j = 0; j < meshElements.length; j++) {
    const meshEl = meshElements[j];
    const vertices: number[] = [];
    const triangles: number[] = [];

    const vertexElements = meshEl.getElementsByTagName('vertex');
    for (let k = 0; k < vertexElements.length; k++) {
      const v = vertexElements[k];
      vertices.push(
        parseFloat(v.getAttribute('x') || '0'),
        parseFloat(v.getAttribute('y') || '0'),
        parseFloat(v.getAttribute('z') || '0')
      );
      if (k > 0 && k % YIELD_EVERY_N_VERTICES === 0) {
        await nextTick();
      }
    }

    const triangleElements = meshEl.getElementsByTagName('triangle');
    for (let k = 0; k < triangleElements.length; k++) {
      const t = triangleElements[k];
      triangles.push(
        parseInt(t.getAttribute('v1') || '0'),
        parseInt(t.getAttribute('v2') || '0'),
        parseInt(t.getAttribute('v3') || '0')
      );
      if (k > 0 && k % YIELD_EVERY_N_TRIANGLES === 0) {
        await nextTick();
      }
    }

    if (vertices.length > 0 && triangles.length > 0) {
      meshes.push({ vertices, triangles, extruder: defaultExtruder });
    }
  }
  return meshes;
}

function parsePlateIdFromAttributes(element: Element): number | null {
  const plateAttribute = Array.from(element.attributes).find((attr) => {
    const name = attr.name.toLowerCase();
    return (
      name === 'plate_id' ||
      name === 'plater_id' ||
      name === 'plateid' ||
      name === 'platerid' ||
      name.endsWith(':plate_id') ||
      name.endsWith(':plater_id')
    );
  });

  if (!plateAttribute?.value) return null;
  const parsed = Number.parseInt(plateAttribute.value, 10);
  return Number.isFinite(parsed) ? parsed : null;
}

async function parse3MF(arrayBuffer: ArrayBuffer): Promise<Parsed3MFData> {
  let zip: JSZip;
  try {
    zip = await JSZip.loadAsync(arrayBuffer);
  } catch {
    throw new Error('Unsupported file format');
  }
  const objects = new Map<string, ObjectData>();
  const buildItems: BuildItem[] = [];
  const plateBounds = new Map<number, { minX: number; minY: number; maxX: number; maxY: number }>();
  const plateOffsets = new Map<number, { offsetX: number; offsetY: number }>();
  const parser = new DOMParser();

  // Helper to load and parse a model file from the zip
  async function loadModelFile(path: string): Promise<Document | null> {
    // Normalize path (remove leading slash)
    const normalizedPath = path.startsWith('/') ? path.slice(1) : path;
    const file = zip.files[normalizedPath];
    if (!file) return null;
    const content = await file.async('string');
    return parser.parseFromString(content, 'application/xml');
  }

  // Parse model_settings.config to get extruder assignments
  // Maps: object ID -> default extruder, and (object ID, part ID) -> part-specific extruder
  const extruderMapById = new Map<string, number>();
  const partExtruderMap = new Map<string, number>(); // Key: "objectId:partId"
  const partVolumeTypeMap = new Map<string, string>(); // Key: "objectId:partId"
  const objectNameById = new Map<string, string>();
  const plateAssignmentsByObjectId = new Map<string, number>();
  const modelSettingsFile = zip.files['Metadata/model_settings.config'];
  if (modelSettingsFile) {
    try {
      const content = await modelSettingsFile.async('string');
      const doc = parser.parseFromString(content, 'application/xml');
      const objectElements = doc.getElementsByTagName('object');
      for (let i = 0; i < objectElements.length; i++) {
        const objEl = objectElements[i];
        const objectId = objEl.getAttribute('id');
        if (!objectId) continue;

        // Find object-level extruder + name
        const directMetadata = Array.from(objEl.children).filter(
          (el) => el.tagName === 'metadata' && el.getAttribute('key') === 'extruder'
        );
        if (directMetadata.length > 0) {
          const extruderVal = directMetadata[0].getAttribute('value');
          if (extruderVal) {
            extruderMapById.set(objectId, Math.max(0, parseInt(extruderVal, 10) - 1));
          }
        }

        const nameMetadata = Array.from(objEl.children).find(
          (el) => el.tagName === 'metadata' && el.getAttribute('key') === 'name'
        );
        const objectName = nameMetadata?.getAttribute('value');
        if (objectName) {
          objectNameById.set(objectId, objectName);
        }

        // Find part-level extruders
        const partElements = objEl.getElementsByTagName('part');
        for (let j = 0; j < partElements.length; j++) {
          const partEl = partElements[j];
          const partId = partEl.getAttribute('id');
          if (!partId) continue;

          const volumeType = partEl.getAttribute('subtype');
          if (volumeType) partVolumeTypeMap.set(`${objectId}:${partId}`, volumeType);

          // Look for extruder in part's direct children
          const partMetadata = Array.from(partEl.children).filter(
            (el) => el.tagName === 'metadata' && el.getAttribute('key') === 'extruder'
          );
          if (partMetadata.length > 0) {
            const extruderVal = partMetadata[0].getAttribute('value');
            if (extruderVal) {
              partExtruderMap.set(`${objectId}:${partId}`, Math.max(0, parseInt(extruderVal, 10) - 1));
            }
          }
        }
      }

      // Parse plate -> object assignments
      const plateElements = doc.getElementsByTagName('plate');
      for (let i = 0; i < plateElements.length; i++) {
        const plateEl = plateElements[i];
        let plateId: number | null = null;
        const metadataElements = plateEl.getElementsByTagName('metadata');
        let plateOffsetX = 0;
        let plateOffsetY = 0;
        for (let j = 0; j < metadataElements.length; j++) {
          const metaEl = metadataElements[j];
          const key = metaEl.getAttribute('key');
          if (key === 'plater_id' || key === 'plate_id') {
            const value = metaEl.getAttribute('value');
            if (value) {
              const parsed = Number.parseInt(value, 10);
              if (Number.isFinite(parsed)) {
                plateId = parsed;
              }
            }
          } else if (key === 'pos_x') {
            const value = metaEl.getAttribute('value');
            const parsed = value ? Number.parseFloat(value) : Number.NaN;
            if (Number.isFinite(parsed)) {
              plateOffsetX = parsed;
            }
          } else if (key === 'pos_y') {
            const value = metaEl.getAttribute('value');
            const parsed = value ? Number.parseFloat(value) : Number.NaN;
            if (Number.isFinite(parsed)) {
              plateOffsetY = parsed;
            }
          }
        }
        if (plateId == null) continue;
        if (plateOffsetX !== 0 || plateOffsetY !== 0) {
          plateOffsets.set(plateId, { offsetX: plateOffsetX, offsetY: plateOffsetY });
        }

        const modelInstances = plateEl.getElementsByTagName('model_instance');
        for (let j = 0; j < modelInstances.length; j++) {
          const instanceEl = modelInstances[j];
          const instanceMetadata = instanceEl.getElementsByTagName('metadata');
          for (let k = 0; k < instanceMetadata.length; k++) {
            const metaEl = instanceMetadata[k];
            if (metaEl.getAttribute('key') === 'object_id') {
              const value = metaEl.getAttribute('value');
              if (value) {
                plateAssignmentsByObjectId.set(value, plateId);
              }
            }
          }
        }
      }
    } catch {
      // Silently ignore model_settings.config parsing errors
    }
  }

  // Parse plate_*.json for plate assignments by object name (source-only / unsliced files)
  const plateAssignmentsByName = new Map<string, number>();
  const plateJsonNames = Object.keys(zip.files).filter(
    (name) => name.startsWith('Metadata/plate_') && name.endsWith('.json')
  );
  for (const name of plateJsonNames) {
    const match = name.match(/^Metadata\/plate_(\d+)\.json$/);
    if (!match) continue;
    const plateIndex = Number.parseInt(match[1], 10);
    if (!Number.isFinite(plateIndex)) continue;
    try {
      const payload = await zip.files[name].async('string');
      const json = JSON.parse(payload) as { bbox_objects?: Array<{ name?: string }>; bbox_all?: number[] };
      const objectsList = json.bbox_objects ?? [];
      for (const entry of objectsList) {
        if (entry?.name) {
          plateAssignmentsByName.set(entry.name, plateIndex);
        }
      }
      if (Array.isArray(json.bbox_all) && json.bbox_all.length >= 4) {
        const [minX, minY, maxX, maxY] = json.bbox_all;
        if ([minX, minY, maxX, maxY].every((value) => Number.isFinite(value))) {
          plateBounds.set(plateIndex, { minX, minY, maxX, maxY });
        }
      }
    } catch {
      // Ignore plate json parsing errors
    }
  }

  // Find the main 3D model file
  const mainModelPath = Object.keys(zip.files).find(
    (name) => name === '3D/3dmodel.model' || name.endsWith('/3dmodel.model')
  );

  if (!mainModelPath) {
    // Fallback: try to find any .model file
    const anyModelPath = Object.keys(zip.files).find((name) => name.endsWith('.model'));
    if (anyModelPath) {
      const doc = await loadModelFile(anyModelPath);
      if (doc) {
        const meshes = await parseMeshFromDoc(doc, 0);
        if (meshes.length > 0) {
          objects.set('1', { id: '1', meshes, defaultExtruder: 0 });
        }
      }
    }
    return { objects, buildItems, plateBounds, plateOffsets };
  }

  const mainDoc = await loadModelFile(mainModelPath);
  if (!mainDoc) return { objects, buildItems, plateBounds, plateOffsets };

  // Parse objects - Bambu Studio uses components to reference external files
  const objectElements = mainDoc.getElementsByTagName('object');
  for (let i = 0; i < objectElements.length; i++) {
    // Yield once per top-level object so the modal stays interactive
    // throughout the parse (#1412). Inner vertex/triangle/component
    // loops yield on their own. See nextTick() comment near the top.
    if (i > 0) {
      await nextTick();
    }
    const objEl = objectElements[i];
    const objectId = objEl.getAttribute('id');
    if (!objectId) continue;

    const objectPlateId = parsePlateIdFromAttributes(objEl) ?? plateAssignmentsByObjectId.get(objectId) ?? null;

    // Get default extruder from model_settings.config map, falling back to attribute or default
    let defaultExtruder = extruderMapById.get(objectId) ?? -1;
    if (defaultExtruder < 0) {
      const extruderAttr = objEl.getAttribute('p:extruder') || objEl.getAttributeNS('http://schemas.microsoft.com/3dmanufacturing/production/2015/06', 'extruder') || '1';
      defaultExtruder = Math.max(0, parseInt(extruderAttr, 10) - 1);
    }

    const meshes: MeshData[] = [];

    // Check for direct mesh in this object
    const objMeshElements = objEl.getElementsByTagName('mesh');
    for (let j = 0; j < objMeshElements.length; j++) {
      const meshEl = objMeshElements[j];
      const vertices: number[] = [];
      const triangles: number[] = [];

      const vertexElements = meshEl.getElementsByTagName('vertex');
      for (let k = 0; k < vertexElements.length; k++) {
        const v = vertexElements[k];
        vertices.push(
          parseFloat(v.getAttribute('x') || '0'),
          parseFloat(v.getAttribute('y') || '0'),
          parseFloat(v.getAttribute('z') || '0')
        );
        if (k > 0 && k % YIELD_EVERY_N_VERTICES === 0) {
          await nextTick();
        }
      }

      const triangleElements = meshEl.getElementsByTagName('triangle');
      for (let k = 0; k < triangleElements.length; k++) {
        const t = triangleElements[k];
        triangles.push(
          parseInt(t.getAttribute('v1') || '0'),
          parseInt(t.getAttribute('v2') || '0'),
          parseInt(t.getAttribute('v3') || '0')
        );
        if (k > 0 && k % YIELD_EVERY_N_TRIANGLES === 0) {
          await nextTick();
        }
      }

      if (vertices.length > 0 && triangles.length > 0) {
        meshes.push({ vertices, triangles, extruder: defaultExtruder });
      }
    }

    // Check for component references (Bambu Studio style)
    const componentElements = objEl.getElementsByTagName('component');
    for (let j = 0; j < componentElements.length; j++) {
      // Yield before each component — each one triggers another async file
      // load + DOM parse + vertex/triangle iteration. Multi-color "parted"
      // statues from MakerWorld can have dozens of components; without
      // this yield the whole chain runs as one long synchronous burst
      // between awaits and freezes the modal close button (#1412).
      await nextTick();
      const compEl = componentElements[j];
      // p:path attribute contains the external file reference
      const extPath = compEl.getAttribute('p:path') || compEl.getAttributeNS('http://schemas.microsoft.com/3dmanufacturing/production/2015/06', 'path');
      // objectid in component corresponds to part id in model_settings
      const compObjectId = compEl.getAttribute('objectid');

      if (extPath) {
        const extDoc = await loadModelFile(extPath);
        if (extDoc) {
          // Look up per-part extruder, falling back to object's default
          const partKey = compObjectId ? `${objectId}:${compObjectId}` : null;
          const compExtruder = partKey ? (partExtruderMap.get(partKey) ?? defaultExtruder) : defaultExtruder;
          const compNonPrinted = partKey
            ? NON_PRINTED_PART_TYPES.has(partVolumeTypeMap.get(partKey) ?? '')
            : false;

          const extMeshes = await parseMeshFromDoc(extDoc, compExtruder);

          // Apply component transform if present
          const compTransformStr = compEl.getAttribute('transform');
          const compTransform = parseTransform(compTransformStr);

          for (const mesh of extMeshes) {
            if (compTransformStr) {
              // Apply transform to vertices (in 3MF coordinate space, before Y/Z swap)
              const transformedVertices: number[] = [];
              for (let k = 0; k < mesh.vertices.length; k += 3) {
                const v = new THREE.Vector3(mesh.vertices[k], mesh.vertices[k + 1], mesh.vertices[k + 2]);
                v.applyMatrix4(compTransform);
                transformedVertices.push(v.x, v.y, v.z);
              }
              meshes.push({
                vertices: transformedVertices,
                triangles: transformedTriangleWinding(mesh.triangles, compTransform.determinant()),
                extruder: mesh.extruder,
                nonPrinted: compNonPrinted,
              });
            } else {
              meshes.push({ ...mesh, nonPrinted: compNonPrinted });
            }
          }
        }
      }
    }

    if (meshes.length > 0) {
      objects.set(objectId, { id: objectId, meshes, defaultExtruder, plateId: objectPlateId });
    }
  }

  // Parse build items (placement on build plate)
  const buildElements = mainDoc.getElementsByTagName('build');
  if (buildElements.length > 0) {
    const itemElements = buildElements[0].getElementsByTagName('item');
    for (let i = 0; i < itemElements.length; i++) {
      const itemEl = itemElements[i];
      const objectId = itemEl.getAttribute('objectid');
      if (!objectId) continue;

      const transform = parseTransform(itemEl.getAttribute('transform'));
      const itemPlateId = parsePlateIdFromAttributes(itemEl);
      const objectPlateId = objects.get(objectId)?.plateId ?? null;
      const objectName = objectNameById.get(objectId);
      const namePlateId = objectName ? plateAssignmentsByName.get(objectName) ?? null : null;
      buildItems.push({
        instanceIndex: i,
        objectId,
        transform,
        plateId: itemPlateId ?? objectPlateId ?? namePlateId ?? null,
      });
    }
  }

  return { objects, buildItems, plateBounds, plateOffsets };
}

function createGeometryFromMesh(mesh: MeshData): THREE.BufferGeometry {
  const geometry = new THREE.BufferGeometry();

  // Convert from 3MF Z-up to Three.js Y-up coordinate system
  // 3MF: X right, Y back, Z up -> Three.js: X right, Y up, Z forward
  const positions = new Float32Array(mesh.vertices.length);
  for (let i = 0; i < mesh.vertices.length; i += 3) {
    positions[i] = mesh.vertices[i];       // X stays X
    positions[i + 1] = mesh.vertices[i + 2]; // Y becomes Z (up)
    positions[i + 2] = mesh.vertices[i + 1]; // Z becomes Y
  }

  geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  // Exchanging Y and Z reverses orientation.
  geometry.setIndex(transformedTriangleWinding(mesh.triangles, -1));

  // Compute normals
  geometry.computeVertexNormals();

  return geometry;
}

function disposeGroup(group: THREE.Group) {
  group.traverse((child) => {
    if (child instanceof THREE.Mesh) {
      child.geometry.dispose();
      if (Array.isArray(child.material)) {
        for (const material of child.material) {
          material.dispose();
        }
      } else {
        child.material.dispose();
      }
    }
  });
}

function createExtruderMaterial(
  extruder: number,
  filamentColors?: string[],
): THREE.MeshPhongMaterial {
  const colorStr = filamentColors?.[extruder] || '#00ae42';
  return new THREE.MeshPhongMaterial({
    color: new THREE.Color(colorStr),
    shininess: 30,
    flatShading: false,
  });
}

// Apply the build transform to vertices still in 3MF space, before the
// coordinate conversion of createGeometryFromMesh.
function applyBuildTransform(vertices: number[], matrix: THREE.Matrix4): number[] {
  const transformed: number[] = [];
  for (let k = 0; k < vertices.length; k += 3) {
    const v = new THREE.Vector3(vertices[k], vertices[k + 1], vertices[k + 2]);
    v.applyMatrix4(matrix);
    transformed.push(v.x, v.y, v.z);
  }
  return transformed;
}

/**
 * One build item as its own group.
 *
 * Merging stops at the item's own meshes. The extruder split is a colour
 * decision inside one object, so it still collapses to a mesh per extruder —
 * but two objects never share one, because a click has to name the object
 * under the cursor and a drag has to move that object alone (#838).
 * `userData.instanceIndex` carries the build index the backend keys
 * `object_rotations` by; `userData.bounds` the box a rotation turns about.
 */
function buildItemGroup(
  instanceIndex: number | null,
  objectData: ObjectData,
  transform: THREE.Matrix4 | null,
  itemExtruder: number | undefined,
  filamentColors?: string[],
): THREE.Group | null {
  const geometriesByKey = new Map<
    string,
    { extruder: number; nonPrinted: boolean; geometries: THREE.BufferGeometry[] }
  >();
  for (const meshData of objectData.meshes) {
    // Use mesh's extruder, or item override, or object default
    const extruder = itemExtruder ?? meshData.extruder;
    const nonPrinted = meshData.nonPrinted === true;
    const geometry = transform
      ? createGeometryFromMesh({
          vertices: applyBuildTransform(meshData.vertices, transform),
          triangles: transformedTriangleWinding(meshData.triangles, transform.determinant()),
          extruder,
        })
      : createGeometryFromMesh(meshData);
    // Printed geometry and helpers merge separately: a merged mesh would hide
    // which vertices may decide the pivot, and the bounds are read per mesh.
    const key = `${extruder}|${nonPrinted ? 'helper' : 'printed'}`;
    const bucket = geometriesByKey.get(key);
    if (bucket) bucket.geometries.push(geometry);
    else geometriesByKey.set(key, { extruder, nonPrinted, geometries: [geometry] });
  }

  if (geometriesByKey.size === 0) return null;

  const group = new THREE.Group();
  // The placement effect owns this group's matrix, so a rebuilt group starts
  // at the file's own placement instead of recomputing one behind its back.
  group.matrixAutoUpdate = false;
  const printedBounds = new THREE.Box3();
  const helperBounds = new THREE.Box3();

  for (const { extruder, nonPrinted, geometries } of geometriesByKey.values()) {
    const merged = geometries.length === 1 ? geometries[0] : mergeGeometries(geometries, false);
    if (merged) {
      const mesh = new THREE.Mesh(merged, createExtruderMaterial(extruder, filamentColors));
      mesh.userData.nonPrinted = nonPrinted;
      group.add(mesh);
      merged.computeBoundingBox();
      if (merged.boundingBox) {
        (nonPrinted ? helperBounds : printedBounds).union(merged.boundingBox);
      }
    }
    // Dispose the individual geometries if merged
    if (geometries.length > 1) {
      for (const geometry of geometries) geometry.dispose();
    }
  }

  if (instanceIndex != null) group.userData.instanceIndex = instanceIndex;
  // An object that is nothing but helpers has no printed geometry to measure;
  // it gets the helpers' own box rather than an empty one that would make the
  // placement vanish.
  group.userData.bounds = printedBounds.isEmpty() ? helperBounds : printedBounds;
  return group;
}

function buildModelGroup(
  parsedData: Parsed3MFData,
  selectedPlateId: number | null,
  filamentColors?: string[],
): THREE.Group {
  const { objects, buildItems } = parsedData;
  const group = new THREE.Group();

  const hasPlateAssignments = buildItems.some((item) => item.plateId != null);
  const plateFilteredItems = selectedPlateId == null || !hasPlateAssignments
    ? buildItems
    : buildItems.filter((item) => item.plateId === selectedPlateId);
  const activeBuildItems = plateFilteredItems.length > 0 ? plateFilteredItems : buildItems;

  if (activeBuildItems.length > 0) {
    for (const item of activeBuildItems) {
      const objectData = objects.get(item.objectId);
      if (!objectData) continue;
      const itemGroup = buildItemGroup(
        item.instanceIndex,
        objectData,
        item.transform,
        item.extruder,
        filamentColors,
      );
      if (itemGroup) group.add(itemGroup);
    }
    return group;
  }

  // Fallback: no build list to place them, so every object gets its own frame
  // without a build index — visible, but nothing to edit.
  for (const objectData of objects.values()) {
    const objectGroup = buildItemGroup(null, objectData, null, undefined, filamentColors);
    if (objectGroup) group.add(objectGroup);
  }
  return group;
}

const VIEW_AXIS_X = new THREE.Vector3(1, 0, 0);
const VIEW_AXIS_Y = new THREE.Vector3(0, 1, 0);
const VIEW_AXIS_Z = new THREE.Vector3(0, 0, 1);
const SELECTED_EMISSIVE = new THREE.Color(0x1f7a3d);
const IDLE_EMISSIVE = new THREE.Color(0x000000);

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

function tintItem(item: THREE.Group, selected: boolean): void {
  item.traverse((child) => {
    if (!(child instanceof THREE.Mesh)) return;
    const materials = Array.isArray(child.material) ? child.material : [child.material];
    for (const material of materials) {
      if (material instanceof THREE.MeshPhongMaterial) {
        material.emissive.copy(selected ? SELECTED_EMISSIVE : IDLE_EMISSIVE);
      }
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
function applyItemPlacement(
  item: THREE.Group,
  rotation: ObjectRotation | undefined,
  selected: boolean,
): void {
  tintItem(item, selected);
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
 * Walk the model's item groups and give each one its placement.
 *
 * Grouped by the build index rather than by scene order: the map the number
 * fields write is keyed by that index, so the two paths cannot drift apart.
 */
function applyGroupPlacements(
  group: THREE.Group,
  rotations: ObjectRotationMap,
  selectedObjectIndex: number | null,
): void {
  for (const child of group.children) {
    if (!(child instanceof THREE.Group)) continue;
    const index: unknown = child.userData.instanceIndex;
    if (typeof index !== 'number') continue;
    applyItemPlacement(child, rotations[index], selectedObjectIndex === index);
  }
}

/**
 * Where the screen points on the plate, for the camera as it stands.
 *
 * The plate is the printer's X/Y, which is the view's X/Z. Screen-right comes
 * from the camera's own basis; screen-up becomes the plate direction pointing
 * away from the camera, shortened by the angle the plate is seen at. A camera
 * looking straight down has no azimuth to read and keeps the plain axes.
 */
function plateGround(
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

// The nearest ancestor that carries a build index — the object a click names.
function instanceIndexOf(object: THREE.Object3D | null): number | null {
  let current: THREE.Object3D | null = object;
  while (current) {
    const index: unknown = current.userData.instanceIndex;
    if (typeof index === 'number') return index;
    current = current.parent;
  }
  return null;
}

export function ModelViewer({
  url,
  fileType,
  buildVolume = DEFAULT_BUILD_VOLUME,
  filamentColors,
  selectedPlateId = null,
  className = '',
  onSnapshot,
  objectRotations,
  mode = 'move',
  selectedObjectIndex = null,
  onSelectObject,
  onObjectRotationsChange,
  editableObjectIndices,
}: ModelViewerProps) {
  const { t } = useTranslation();
  const previewType = (fileType || url.split('?')[0].split('.').pop() || '').toLowerCase();
  const containerRef = useRef<HTMLDivElement>(null);
  const rendererRef = useRef<THREE.WebGLRenderer | null>(null);
  const sceneRef = useRef<THREE.Scene | null>(null);
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null);
  const controlsRef = useRef<OrbitControls | null>(null);
  const modelGroupRef = useRef<THREE.Group | null>(null);
  const plateRef = useRef<THREE.Mesh | null>(null);
  const gridRef = useRef<THREE.GridHelper | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [parsedData, setParsedData] = useState<Parsed3MFData | null>(null);
  const snapshotSent = useRef(false);
  const onSnapshotRef = useRef(onSnapshot);
  useEffect(() => { onSnapshotRef.current = onSnapshot; });
  // The pointer handlers are installed once with the scene (a re-render must
  // not rebuild the model), so they read the current placement props through
  // this ref. `rotations` is the map they extend, kept current between renders
  // so two samples of one drag cannot start from the same stale map.
  const editorRef = useRef({
    mode,
    selectedObjectIndex,
    onSelectObject,
    onObjectRotationsChange,
    rotations: objectRotations ?? {},
    editableObjectIndices,
  });
  useEffect(() => {
    editorRef.current = {
      mode,
      selectedObjectIndex,
      onSelectObject,
      onObjectRotationsChange,
      rotations: objectRotations ?? {},
      editableObjectIndices,
    };
  });
  const [stepMeshes, setStepMeshes] = useState<StepMesh[] | null>(null);
  const [stepElapsed, setStepElapsed] = useState(0);
  const [stlGeometry, setStlGeometry] = useState<THREE.BufferGeometry | null>(null);

  useEffect(() => {
    if (!containerRef.current) return;

    const container = containerRef.current;
    // Without WebGL three.js cannot create its renderer and the preview would
    // stay an empty canvas behind a spinner (#704).
    if (!isWebGLAvailable()) {
      setError(t('common.webglUnavailable'));
      setLoading(false);
      return;
    }

    const width = container.clientWidth;
    const height = container.clientHeight;

    // Scene
    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0x1a1a1a);
    sceneRef.current = scene;

    // Camera
    const camera = new THREE.PerspectiveCamera(45, width / height, 0.1, 10000);
    camera.position.set(150, 150, 150);
    cameraRef.current = camera;

    // Renderer
    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setSize(width, height);
    renderer.setPixelRatio(window.devicePixelRatio);
    container.appendChild(renderer.domElement);
    rendererRef.current = renderer;

    // Controls
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.05;
    controlsRef.current = controls;

    // Object handles (#838). The press handler hangs off the container in the
    // capture phase so it runs before OrbitControls sees the same press: a
    // press on an object becomes a drag of that object, a press anywhere else
    // orbits the camera exactly as before.
    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    let drag: {
      pointerId: number;
      index: number;
      startX: number;
      startY: number;
      values: PlacementValues;
      mmPerPixel: number;
      ground: PlacementGround;
    } | null = null;

    const toPointerCoordinates = (event: PointerEvent): boolean => {
      const rect = renderer.domElement.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return false;
      pointer.set(
        ((event.clientX - rect.left) / rect.width) * 2 - 1,
        -((event.clientY - rect.top) / rect.height) * 2 + 1,
      );
      return true;
    };

    const instanceAt = (event: PointerEvent): number | null => {
      const group = modelGroupRef.current;
      if (!group || !toPointerCoordinates(event)) return null;
      const editable = editorRef.current.editableObjectIndices;
      raycaster.setFromCamera(pointer, camera);
      for (const intersection of raycaster.intersectObject(group, true)) {
        const index = instanceIndexOf(intersection.object);
        if (index == null) continue;
        if (editable && !editable.includes(index)) continue;
        return index;
      }
      return null;
    };

    const emitPlacement = (index: number, values: PlacementValues): void => {
      const editor = editorRef.current;
      const change = editor.onObjectRotationsChange;
      if (!change) return;
      const next: ObjectRotationMap = { ...editor.rotations };
      const entry: ObjectRotation = { instance_index: index, ...values };
      // An object dragged back to where it started is an untouched object:
      // the request carries only placements that really changed.
      if (isZeroRotation(entry)) delete next[index];
      else next[index] = entry;
      editor.rotations = next;
      change(next);
    };

    const handlePointerDown = (event: PointerEvent) => {
      const editor = editorRef.current;
      if (!editor.onObjectRotationsChange || event.button !== 0) return;
      const index = instanceAt(event);
      if (index == null) return;
      const rect = renderer.domElement.getBoundingClientRect();
      const distance = camera.position.distanceTo(controls.target);
      const mmPerPixel = millimetersPerPixel(
        2 * distance * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)),
        rect.height,
      );
      drag = {
        pointerId: event.pointerId,
        index,
        startX: event.clientX,
        startY: event.clientY,
        values: editor.rotations[index] ?? ZERO_ROTATION,
        mmPerPixel,
        ground: plateGround(camera, controls.target, mmPerPixel),
      };
      editor.onSelectObject?.(index);
      // The hand is moving the object, not the camera: keep this press away
      // from OrbitControls so no camera turn rides along with the drag.
      controls.enabled = false;
      // Capture the pointer for the whole gesture. Without it, a release over
      // the modal backdrop becomes a click there — which closes the dialog and
      // throws the placement away.
      container.setPointerCapture(event.pointerId);
      event.preventDefault();
      event.stopPropagation();
    };

    const handlePointerMove = (event: PointerEvent) => {
      if (!drag || event.pointerId !== drag.pointerId) return;
      const editor = editorRef.current;
      if (!editor.onObjectRotationsChange) return;
      emitPlacement(
        drag.index,
        draggedPlacement(drag.values, {
          mode: editor.mode,
          deltaX: event.clientX - drag.startX,
          deltaY: event.clientY - drag.startY,
          mmPerPixel: drag.mmPerPixel,
          ground: drag.ground,
        }),
      );
      event.preventDefault();
    };

    const handlePointerUp = (event: PointerEvent) => {
      if (!drag || event.pointerId !== drag.pointerId) return;
      drag = null;
      controls.enabled = true;
      if (container.hasPointerCapture(event.pointerId)) {
        container.releasePointerCapture(event.pointerId);
      }
    };

    container.addEventListener('pointerdown', handlePointerDown, true);
    window.addEventListener('pointermove', handlePointerMove);
    window.addEventListener('pointerup', handlePointerUp);
    window.addEventListener('pointercancel', handlePointerUp);

    // Lights
    const ambientLight = new THREE.AmbientLight(0xffffff, 0.6);
    scene.add(ambientLight);

    const directionalLight = new THREE.DirectionalLight(0xffffff, 0.8);
    directionalLight.position.set(100, 100, 100);
    scene.add(directionalLight);

    const directionalLight2 = new THREE.DirectionalLight(0xffffff, 0.4);
    directionalLight2.position.set(-100, 50, -100);
    scene.add(directionalLight2);

    // Grid - use the larger dimension for the grid size
    const gridSize = Math.max(buildVolume.x, buildVolume.y);
    const gridDivisions = Math.ceil(gridSize / 16);
    const gridHelper = new THREE.GridHelper(gridSize, gridDivisions, 0x444444, 0x333333);
    scene.add(gridHelper);
    gridRef.current = gridHelper;

    // Build plate indicator
    const plateGeometry = new THREE.PlaneGeometry(buildVolume.x, buildVolume.y);
    const plateMaterial = new THREE.MeshBasicMaterial({
      color: 0x00ae42,
      transparent: true,
      opacity: 0.15,
      side: THREE.DoubleSide,
    });
    const plate = new THREE.Mesh(plateGeometry, plateMaterial);
    plate.rotation.x = -Math.PI / 2;
    plate.position.y = -0.5; // Slightly below Y=0 so models sit on top
    scene.add(plate);
    plateRef.current = plate;

    // Animation loop - keep it simple for reliability
    let animationId: number;
    const animate = () => {
      animationId = requestAnimationFrame(animate);
      controls.update();
      renderer.render(scene, camera);
    };
    animate();

    setLoading(true);
    setError(null);
    setParsedData(null);
    setStlGeometry(null);
    setStepMeshes(null);
    setStepElapsed(0);
    snapshotSent.current = false;
    const previewController = new AbortController();
    let progressTimer: ReturnType<typeof setInterval> | undefined;

    const normalizedType = previewType;

    // Build auth headers for fetch
    const headers: HeadersInit = {};
    const token = getAuthToken();
    if (token) {
      headers['Authorization'] = `Bearer ${token}`;
    }

    if (normalizedType === 'stl') {
      fetch(url, { headers })
        .then((res) => {
          if (!res.ok) throw new Error(t('modelViewer.errors.failedToLoad'));
          return res.arrayBuffer();
        })
        .then((buffer) => {
          const loader = new STLLoader();
          const geometry = loader.parse(buffer);
          geometry.computeVertexNormals();
          geometry.rotateX(-Math.PI / 2);
          setStlGeometry(geometry);
        })
        .catch((err) => {
          setError(err.message);
          setLoading(false);
        });
    } else if (normalizedType === 'step' || normalizedType === 'stp') {
      const startedAt = Date.now();
      progressTimer = setInterval(() => setStepElapsed(Math.floor((Date.now() - startedAt) / 1000)), 1000);
      loadStepPreview(url, headers, previewController.signal)
        .then(setStepMeshes)
        .catch((error: Error) => {
          if (!previewController.signal.aborted) { setError(error.message); setLoading(false); }
        }).finally(() => clearInterval(progressTimer));
    } else if (normalizedType === '3mf') {
      fetch(url, { headers })
        .then((res) => {
          if (!res.ok) throw new Error(t('modelViewer.errors.failedToLoad'));
          return res.arrayBuffer();
        })
        .then(parse3MF)
        .then((parsed) => {
          if (parsed.objects.size === 0) {
            throw new Error(t('modelViewer.errors.noMeshes'));
          }
          setParsedData(parsed);
        })
        .catch((err) => {
          setError(err.message);
          setLoading(false);
        });
    } else {
      setError(t('modelViewer.errors.unsupportedFormat'));
      setLoading(false);
    }

    // Handle resize (window + container)
    const handleResize = () => {
      if (!container) return;
      const w = container.clientWidth;
      const h = container.clientHeight;
      if (w === 0 || h === 0) return;
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h);
    };
    window.addEventListener('resize', handleResize);
    const resizeObserver = new ResizeObserver(() => {
      handleResize();
    });
    resizeObserver.observe(container);

    return () => {
      previewController.abort();
      clearInterval(progressTimer);
      window.removeEventListener('resize', handleResize);
      resizeObserver.disconnect();
      cancelAnimationFrame(animationId);
      controls.dispose();
      renderer.dispose();
      container.removeChild(renderer.domElement);
      container.removeEventListener('pointerdown', handlePointerDown, true);
      window.removeEventListener('pointermove', handlePointerMove);
      window.removeEventListener('pointerup', handlePointerUp);
      window.removeEventListener('pointercancel', handlePointerUp);
      if (modelGroupRef.current) disposeGroup(modelGroupRef.current);
      modelGroupRef.current = null;
      plateRef.current = null;
      gridRef.current = null;
    };
  }, [url, buildVolume, previewType, t]);

  useEffect(() => {
    if (!sceneRef.current || !cameraRef.current || !controlsRef.current) return;
    if (!parsedData && !stlGeometry && !stepMeshes) return;

    if (modelGroupRef.current) {
      sceneRef.current.remove(modelGroupRef.current);
      disposeGroup(modelGroupRef.current);
    }

    const isStlModel = !!stlGeometry || !!stepMeshes;
    const group = isStlModel
      ? (() => {
          const materialColor = filamentColors?.[0] || '#00ae42';
          const material = new THREE.MeshPhongMaterial({ color: new THREE.Color(materialColor), shininess: 30 });
          const stlGroup = new THREE.Group();
          if (stepMeshes) {
            material.dispose();
            for (const data of stepMeshes) {
              const geometry = new THREE.BufferGeometry();
              geometry.setAttribute('position', new THREE.BufferAttribute(data.positions, 3));
              geometry.setIndex(new THREE.BufferAttribute(data.indices, 1));
              if (data.normals) geometry.setAttribute('normal', new THREE.BufferAttribute(data.normals, 3));
              else geometry.computeVertexNormals();
              geometry.rotateX(-Math.PI / 2);
              const color = data.color ? new THREE.Color(...data.color) : new THREE.Color(materialColor);
              stlGroup.add(new THREE.Mesh(geometry, new THREE.MeshPhongMaterial({ color, shininess: 30 })));
            }
          } else stlGroup.add(new THREE.Mesh(stlGeometry!, material));
          return stlGroup;
        })()
      : buildModelGroup(parsedData!, selectedPlateId ?? null, filamentColors);
    modelGroupRef.current = group;
    // A rebuilt group has to carry the edits again before anything measures
    // it, or the framing below would shoot at where the file placed the
    // objects rather than where the user put them.
    applyGroupPlacements(group, editorRef.current.rotations, editorRef.current.selectedObjectIndex);
    sceneRef.current.add(group);

    // Get bounding box to position model
    const box = new THREE.Box3().setFromObject(group);
    const center = box.getCenter(new THREE.Vector3());

    // Always place models on the build plate (Y=0)
    group.position.y = -box.min.y;

    const selectedPlateBounds = (!isStlModel && selectedPlateId != null && parsedData!.buildItems.length > 0)
      ? parsedData!.plateBounds.get(selectedPlateId)
      : undefined;
    const selectedPlateOffset = (!isStlModel && selectedPlateId != null)
      ? parsedData!.plateOffsets.get(selectedPlateId)
      : undefined;
    const shouldCenterOnPlate = isStlModel
      || parsedData!.buildItems.length === 0
      || (selectedPlateId != null && !selectedPlateBounds && !selectedPlateOffset);
    const centerOffsetX = shouldCenterOnPlate ? -center.x : 0;
    const centerOffsetZ = shouldCenterOnPlate ? -center.z : 0;

    let plateOffsetX = 0;
    let plateOffsetZ = 0;
    if (!isStlModel && selectedPlateId != null && parsedData!.buildItems.length > 0 && selectedPlateBounds) {
      const plateBox = new THREE.Box3().setFromObject(group);
      plateOffsetX = plateBox.min.x - selectedPlateBounds.minX;
      plateOffsetZ = plateBox.min.z - selectedPlateBounds.minY;
    }

    const plateCenterX = buildVolume.x / 2;
    const plateCenterZ = buildVolume.y / 2;

    if (!isStlModel && selectedPlateId != null && parsedData!.buildItems.length > 0 && selectedPlateBounds) {
      group.position.x = centerOffsetX - plateOffsetX;
      group.position.z = centerOffsetZ - plateOffsetZ;
    } else if (!isStlModel && selectedPlateId != null && selectedPlateOffset) {
      group.position.x = centerOffsetX + (plateCenterX - selectedPlateOffset.offsetX);
      group.position.z = centerOffsetZ + (plateCenterZ - selectedPlateOffset.offsetY);
    } else if (shouldCenterOnPlate) {
      group.position.x = centerOffsetX + plateCenterX;
      group.position.z = centerOffsetZ + plateCenterZ;
    } else {
      group.position.x = centerOffsetX;
      group.position.z = centerOffsetZ;
    }

    if (plateRef.current) {
      plateRef.current.position.x = plateCenterX;
      plateRef.current.position.z = plateCenterZ;
    }

    if (gridRef.current) {
      gridRef.current.position.x = plateCenterX;
      gridRef.current.position.z = plateCenterZ;
    }

    // Recalculate bounding box after positioning
    const finalBox = new THREE.Box3().setFromObject(group);
    const finalCenter = finalBox.getCenter(new THREE.Vector3());
    const finalSize = finalBox.getSize(new THREE.Vector3());

    // Adjust camera to fit model
    const maxDim = Math.max(finalSize.x, finalSize.y, finalSize.z);
    const cameraDistance = maxDim * 1.8;
    cameraRef.current.position.set(
      finalCenter.x + cameraDistance * 0.7,
      finalCenter.y + cameraDistance * 0.5,
      finalCenter.z + cameraDistance * 0.7
    );
    controlsRef.current.target.copy(finalCenter);
    controlsRef.current.update();

    setLoading(false);
    // One-shot snapshot of the first framed render (#2976). Rendering
    // explicitly right before reading the canvas keeps the WebGL buffer
    // valid without preserveDrawingBuffer.
    if (onSnapshotRef.current && !snapshotSent.current) {
      snapshotSent.current = true;
      requestAnimationFrame(() => {
        const renderer = rendererRef.current;
        const scene = sceneRef.current;
        const camera = cameraRef.current;
        if (!renderer || !scene || !camera) return;
        try {
          renderer.render(scene, camera);
          const source = renderer.domElement;
          const size = 256;
          const side = Math.min(source.width, source.height);
          const target = document.createElement('canvas');
          target.width = size;
          target.height = size;
          const ctx = target.getContext('2d');
          if (!ctx) return;
          ctx.drawImage(source, (source.width - side) / 2, (source.height - side) / 2, side, side, 0, 0, size, size);
          target.toBlob((blob) => {
            if (blob) onSnapshotRef.current?.(blob);
          }, 'image/png');
        } catch {
          // Snapshot is best-effort; the preview itself already rendered.
        }
      });
    }

  }, [parsedData, stlGeometry, stepMeshes, selectedPlateId, filamentColors, buildVolume]);

  // Placement runs on its own, after the model exists: rebuilding the geometry
  // on every drag sample would throw away the meshes (and the framing) faster
  // than a hand can follow.
  useEffect(() => {
    const group = modelGroupRef.current;
    if (!group) return;
    applyGroupPlacements(group, objectRotations ?? {}, selectedObjectIndex);
  }, [objectRotations, selectedObjectIndex]);

  const resetView = () => {
    if (cameraRef.current && controlsRef.current) {
      cameraRef.current.position.set(150, 150, 150);
      controlsRef.current.target.set(0, 50, 0);
      controlsRef.current.update();
    }
  };

  const zoom = (factor: number) => {
    if (cameraRef.current) {
      cameraRef.current.position.multiplyScalar(factor);
    }
  };

  return (
    <div className={`relative ${className}`}>
      <div ref={containerRef} className="w-full h-full min-h-[400px]" />

      {loading && (
        <div className="absolute inset-0 flex items-center justify-center bg-bambu-dark/80">
          <div className="flex flex-col items-center gap-3">
            <Loader2 className="w-8 h-8 text-bambu-green animate-spin" />
            {['step', 'stp'].includes(previewType) &&
              <p className="text-bambu-gray">{t('modelViewer.stepConverting', { seconds: stepElapsed })}</p>}
          </div>
        </div>
      )}

      {error && (
        <div className="absolute inset-0 flex items-center justify-center bg-bambu-dark/80">
          <p className="text-red-400">{error}</p>
        </div>
      )}

      {!loading && !error && (
        <div className="absolute bottom-4 right-4 flex gap-2">
          <Button variant="secondary" size="sm" onClick={() => zoom(0.8)}>
            <ZoomIn className="w-4 h-4" />
          </Button>
          <Button variant="secondary" size="sm" onClick={() => zoom(1.25)}>
            <ZoomOut className="w-4 h-4" />
          </Button>
          <Button variant="secondary" size="sm" onClick={resetView}>
            <RotateCcw className="w-4 h-4" />
          </Button>
        </div>
      )}
    </div>
  );
}
