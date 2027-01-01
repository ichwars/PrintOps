import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api, type PresetRef } from '../api/client';
import type { PlacementMode } from '../utils/objectPlacement';
import {
  currentFeedback,
  feedbackFrom,
  placementKey,
  type PlacementFeedback,
} from '../utils/placementFeedback';
import { activeObjectRotations, type ObjectRotationMap } from '../utils/sliceObjectRotation';
import { Button } from './Button';
import { ModelViewer, type PlacementIssue } from './ModelViewer';
import { SliceObjectOrientation } from './SliceObjectOrientation';

// A gesture may rest this long before the layout preflight is asked (#838).
// Long enough that a drag asks once instead of per pixel, short enough that a
// released object reports before the hand moves on.
const CHECK_DELAY_MS = 500;

interface SliceObjectPlacementProps {
  fileId: number;
  /** One-based slicer plate number; null asks for the first plate. */
  plate: number | null;
  rotations: ObjectRotationMap;
  disabled?: boolean;
  onChange: (next: ObjectRotationMap) => void;
  /** The printer whose bed decides. Null while none is picked or in embedded mode. */
  printerPreset: PresetRef | null;
  useEmbeddedSettings: boolean;
  /** Off while the slicer arranges the plate itself — placement is then its own. */
  checkLayout: boolean;
  /** The refusal of the placement on screen, so the dialog can refuse to send it. */
  onViolationChange?: (message: string | null) => void;
}

/**
 * Drag handles for one plate's objects (#838).
 *
 * The 3D view and the number fields below it are two faces of the same map: a
 * drag writes the build item's index the backend keys `object_rotations` by, a
 * typed number writes that same index, and neither keeps a copy of its own.
 *
 * A placement is judged by the layout preflight that guards the slice (#834),
 * asked once the hand rests: same bed, same rule, same wording. Nothing here
 * decides whether a layout fits — it reports what the preflight said and leaves
 * every value editable.
 */
export function SliceObjectPlacement({
  fileId,
  plate,
  rotations,
  disabled = false,
  onChange,
  printerPreset,
  useEmbeddedSettings,
  checkLayout,
  onViolationChange,
}: SliceObjectPlacementProps) {
  const { t } = useTranslation();
  const [mode, setMode] = useState<PlacementMode>('move');
  const [selected, setSelected] = useState<number | null>(null);
  // The backend's own instance list for this plate. The preview reads plate
  // membership per object and cannot tell two copies of one object apart, so
  // this is what keeps a drag on one plate's item out of another plate's model.
  const [editable, setEditable] = useState<number[] | null>(null);
  const [feedback, setFeedback] = useState<PlacementFeedback | null>(null);
  // Read inside the debounced call, kept current without restarting its timer:
  // a preset object with a new identity must not cancel the question.
  const presetRef = useRef(printerPreset);
  useEffect(() => {
    presetRef.current = printerPreset;
  });

  // A build index only means something on the plate it was read from, so a
  // change of plate starts without a selection instead of highlighting the
  // object that used to sit at that index.
  useEffect(() => {
    setSelected(null);
    let cancelled = false;
    setEditable(null);
    const readInstances = async () => {
      try {
        const instances = await api.getLibraryFileObjectInstances(fileId, plate);
        if (cancelled) return;
        setEditable(instances.map((instance) => instance.instance_index));
      } catch {
        // An unreadable list must not lock the view: falling back to every
        // build item is what the preview did before this cut.
        if (!cancelled) setEditable(null);
      }
    };
    void readInstances();
    return () => {
      cancelled = true;
    };
  }, [fileId, plate]);

  useEffect(() => {
    if (!checkLayout || disabled) {
      setFeedback(null);
      return;
    }
    const edits = activeObjectRotations(rotations);
    if (edits.length === 0) {
      setFeedback(null);
      return;
    }
    let cancelled = false;
    const timer = setTimeout(() => {
      const ask = async () => {
        try {
          const answer = await api.checkLibraryFilePlacement(fileId, {
            plate,
            object_rotations: edits,
            printer_preset: presetRef.current,
            use_embedded_settings: useEmbeddedSettings,
          });
          if (!cancelled) setFeedback(feedbackFrom(answer, placementKey(rotations)));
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
  }, [rotations, fileId, plate, useEmbeddedSettings, checkLayout, disabled]);

  const live = currentFeedback(feedback, rotations);
  const reason = live
    ? live.kind === 'overlap'
      ? t('slice.objects.violationOverlap')
      : live.kind === 'outside_bed'
        ? t('slice.objects.violationOutsideBed')
        : t('slice.objects.violationPlacement')
    : null;
  const issues: PlacementIssue[] | undefined =
    live && reason
      ? live.instances.map((instanceIndex) => ({ instanceIndex, label: reason }))
      : undefined;
  const violations = issues
    ? Object.fromEntries(issues.map((issue) => [issue.instanceIndex, issue.label]))
    : undefined;

  // Hand the refusal to the dialog so a slice cannot leave with a layout the
  // preflight already refused; a corrected map clears it again. Unmounting the
  // editor clears it too, or a hidden verdict would block a later slice.
  const notify = useRef(onViolationChange);
  useEffect(() => {
    notify.current = onViolationChange;
  });
  const liveMessage = live?.message ?? null;
  useEffect(() => {
    notify.current?.(liveMessage);
  }, [liveMessage]);
  useEffect(() => () => notify.current?.(null), []);

  return (
    <div className="space-y-2">
      <div className="rounded border border-bambu-dark-tertiary/60">
        <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
          <span className="text-sm text-white">{t('slice.objects.placementTitle')}</span>
          <div className="flex gap-1">
            <Button
              variant={mode === 'move' ? 'primary' : 'secondary'}
              size="sm"
              aria-pressed={mode === 'move'}
              onClick={() => setMode('move')}
              disabled={disabled}
            >
              {t('slice.objects.placementMove')}
            </Button>
            <Button
              variant={mode === 'rotate' ? 'primary' : 'secondary'}
              size="sm"
              aria-pressed={mode === 'rotate'}
              onClick={() => setMode('rotate')}
              disabled={disabled}
            >
              {t('slice.objects.placementRotate')}
            </Button>
          </div>
        </div>
        <div className="px-3 pb-3 space-y-2">
          {live ? (
            <div
              className="rounded border border-red-500/50 bg-red-950/40 px-2 py-1.5 space-y-0.5"
              role="alert"
            >
              <p className="text-xs font-medium text-red-200">{t('slice.objects.blockedTitle')}</p>
              {/* The preflight's own sentence, the same one the slice refuses
                  with — the backend owns that wording, not this dialog. */}
              <p className="text-[11px] leading-snug text-red-200/90">{live.message}</p>
              <p className="text-[11px] text-bambu-gray">{t('slice.objects.blockedHint')}</p>
            </div>
          ) : null}
          <p className="text-xs text-bambu-gray">
            {selected == null
              ? t('slice.objects.placementHint')
              : t('slice.objects.placementSelected', { index: selected + 1 })}
          </p>
          <ModelViewer
            url={api.getLibraryFileDownloadUrl(fileId)}
            fileType="3mf"
            selectedPlateId={plate}
            className="h-[400px] rounded overflow-hidden bg-bambu-dark"
            objectRotations={rotations}
            mode={mode}
            selectedObjectIndex={selected}
            onSelectObject={setSelected}
            onObjectRotationsChange={disabled ? undefined : onChange}
            editableObjectIndices={editable ?? undefined}
            objectIssues={issues}
          />
        </div>
      </div>
      <SliceObjectOrientation
        fileId={fileId}
        plate={plate}
        rotations={rotations}
        onChange={onChange}
        disabled={disabled}
        violations={violations}
      />
    </div>
  );
}
