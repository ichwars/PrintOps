import type { PlacementCheckResponse } from '../api/client/types/settings-slicer';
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
 * A stable key for one placement map.
 *
 * Sorted by build index and folded into plain numbers, so the same edits give
 * the same key no matter which field was typed last — and a refusal can be
 * traced back to the placement it belongs to instead of to whatever is on
 * screen when the answer lands.
 */
export function placementKey(rotations: ObjectRotationMap): string {
  return Object.entries(rotations)
    .sort(([left], [right]) => Number(left) - Number(right))
    .map(
      ([index, rotation]) =>
        `${index}:${rotation.x},${rotation.y},${rotation.z},${rotation.translate_x_mm},${rotation.translate_y_mm}`,
    )
    .join(';');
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
): PlacementFeedback | null {
  if (!feedback) return null;
  return feedback.forKey === placementKey(rotations) ? feedback : null;
}
