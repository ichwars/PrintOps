import { useEffect, useRef, useState } from 'react';
import { api, type PresetRef } from '../api/client';
import {
  currentFeedback,
  feedbackFrom,
  placementKey,
  type PlacementFeedback,
  type PlacementScope,
} from '../utils/placementFeedback';
import { activeObjectRotations, type ObjectRotationMap } from '../utils/sliceObjectRotation';

// A gesture may rest this long before the layout preflight is asked (#838).
// Long enough that a drag asks once instead of per pixel, short enough that a
// released object reports before the hand moves on.
const CHECK_DELAY_MS = 500;

interface UsePlacementFeedbackArgs {
  fileId: number | null;
  plate: number | null;
  rotations: ObjectRotationMap;
  printerPreset: PresetRef | null;
  useEmbeddedSettings: boolean;
  /** Layout switches of the slice this verdict is for; see `placementKey`. */
  autoOrient: boolean;
  autoArrange: boolean;
  copies: number;
  /** Off while nothing can be judged or a slicer pass owns placement. */
  enabled: boolean;
}

/**
 * The layout preflight's verdict for the placement on screen (#838).
 *
 * The dialog owns this, not the editor that draws it: the verdict is what
 * decides whether a slice may leave, so it has to survive the editor being
 * closed or remounted. Returns the refusal only while it still describes the
 * placement in front of the user — a debounced answer that trailed one edit,
 * or one asked for another printer, must never block a corrected layout.
 *
 * Cost is the preflight's own: the rotations are applied to the whole 3MF and
 * the layout is validated, bounded by `model_layout`'s instance and vertex
 * budgets. Hence the delay, and hence asking nothing while the hand moves.
 */
export function usePlacementFeedback({
  fileId,
  plate,
  rotations,
  printerPreset,
  useEmbeddedSettings,
  autoOrient,
  autoArrange,
  copies,
  enabled,
}: UsePlacementFeedbackArgs): PlacementFeedback | null {
  const [feedback, setFeedback] = useState<PlacementFeedback | null>(null);
  // Read inside the debounced call, kept current without restarting its timer:
  // a preset object with a new identity must not cancel the question.
  const presetRef = useRef(printerPreset);
  useEffect(() => {
    presetRef.current = printerPreset;
  });

  const scope: PlacementScope = {
    printerPreset,
    useEmbeddedSettings,
    plate,
    autoOrient,
    autoArrange,
    copies,
  };
  // The preset as a plain value: the effect re-asks when the bed changes, not
  // every time the dialog hands over a rebuilt object.
  const printerIdentity = printerPreset ? `${printerPreset.source}:${printerPreset.id}` : '';

  useEffect(() => {
    if (!enabled || fileId == null) {
      setFeedback(null);
      return;
    }
    const edits = activeObjectRotations(rotations);
    if (edits.length === 0) {
      setFeedback(null);
      return;
    }
    const forKey = placementKey(rotations, scope);
    let cancelled = false;
    const timer = setTimeout(() => {
      const ask = async () => {
        try {
          const answer = await api.checkLibraryFilePlacement(fileId, {
            plate,
            object_rotations: edits,
            printer_preset: presetRef.current,
            use_embedded_settings: useEmbeddedSettings,
            auto_orient: autoOrient,
            auto_arrange: autoArrange,
            copies,
          });
          if (!cancelled) setFeedback(feedbackFrom(answer, forKey));
        } catch {
          // A preflight that cannot answer is not a refusal; the slice still
          // refuses on its own if the layout really does not fit.
          if (!cancelled) setFeedback(null);
        }
      };
      void ask();
    }, CHECK_DELAY_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
    // `scope` is rebuilt every render; its fields are the dependencies.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rotations, fileId, plate, useEmbeddedSettings, autoOrient, autoArrange, copies, printerIdentity, enabled]);

  return currentFeedback(feedback, rotations, scope);
}
