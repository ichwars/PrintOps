import type { PlacementCheckResponse, PresetRef } from '../api/client/types/settings-slicer';
import type { ObjectRotationMap } from './sliceObjectRotation';

/**
 * The layout preflight's refusal of one placement (#838).
 *
 * Carries the preflight's own sentence — the same one the slice refuses with —
 * and the build items it names, so the dialog can mark the objects instead of
 * only printing a sentence about them.
 */
export interface PlacementFeedback {
  /** Key of the placement that was judged; a newer map makes this stale. */
  forKey: string;
  message: string;
  /** `outside_bed` or `overlap`, empty when the backend named none. */
  kind: string;
  instances: number[];
}

/**
 * What else the verdict depends on besides the edits themselves.
 *
 * The same map answers differently against another printer's bed, and the slice
 * sends something else entirely once auto orient, auto arrange or more than one
 * copy is on. A refusal belongs to one such combination; carrying it over to
 * the next would block a layout the backend accepts.
 */
export interface PlacementScope {
  /** The bed that decides; null while the file's own settings carry it. */
  printerPreset: PresetRef | null;
  useEmbeddedSettings: boolean;
  plate: number | null;
  autoOrient: boolean;
  autoArrange: boolean;
  copies: number;
}

function scopeKey(scope: PlacementScope): string {
  const preset = scope.printerPreset ? `${scope.printerPreset.source}:${scope.printerPreset.id}` : '';
  return [
    preset,
    scope.useEmbeddedSettings ? 'embedded' : 'profile',
    scope.plate ?? 'first',
    scope.autoOrient ? 'orient' : '-',
    scope.autoArrange ? 'arrange' : '-',
    scope.copies,
  ].join('|');
}

/**
 * A stable key for one placement.
 *
 * Sorted by build index and folded into plain numbers, so the same edits give
 * the same key no matter which field was typed last — and a refusal can be
 * traced back to the placement it belongs to instead of to whatever is on
 * screen when the answer lands. The scope is folded in after the edits, so a
 * printer switch or an arrange toggle also retires the old verdict.
 */
export function placementKey(rotations: ObjectRotationMap, scope?: PlacementScope | null): string {
  const edits = Object.entries(rotations)
    .sort(([left], [right]) => Number(left) - Number(right))
    .map(
      ([index, rotation]) =>
        `${index}:${rotation.x},${rotation.y},${rotation.z},${rotation.translate_x_mm},${rotation.translate_y_mm}`,
    )
    .join(';');
  return scope ? `${edits}#${scopeKey(scope)}` : edits;
}

/**
 * The refusal inside an answer, or null when there is nothing to report.
 *
 * `checked: false` is not a pass: it means the preflight could not judge this
 * placement at all (no printable area, an unreadable model), and reporting it
 * had passed would be a lie.
 */
export function feedbackFrom(answer: PlacementCheckResponse, forKey: string): PlacementFeedback | null {
  if (!answer.checked || !answer.violation) return null;
  return {
    forKey,
    message: answer.violation.message,
    kind: answer.violation.kind,
    instances: [...answer.violation.instance_indices],
  };
}

/**
 * The refusal that still describes the placement on screen.
 *
 * A debounced answer can trail the map it judged by one edit; that answer must
 * not keep a corrected layout from being sliced.
 */
export function currentFeedback(
  feedback: PlacementFeedback | null,
  rotations: ObjectRotationMap,
  scope?: PlacementScope | null,
): PlacementFeedback | null {
  if (!feedback) return null;
  return feedback.forKey === placementKey(rotations, scope) ? feedback : null;
}
