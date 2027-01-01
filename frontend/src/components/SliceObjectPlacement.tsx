import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api } from '../api/client';
import type { PlacementFeedback } from '../utils/placementFeedback';
import type { PlacementAxis, PlacementMode } from '../utils/objectPlacement';
import type { ObjectRotationMap } from '../utils/sliceObjectRotation';
import { Button } from './Button';
import { ModelViewer, type PlacementIssue } from './ModelViewer';
import { SliceObjectOrientation } from './SliceObjectOrientation';

interface SliceObjectPlacementProps {
  fileId: number;
  /** One-based slicer plate number; null asks for the first plate. */
  plate: number | null;
  rotations: ObjectRotationMap;
  disabled?: boolean;
  onChange: (next: ObjectRotationMap) => void;
  /**
   * The layout preflight's refusal of this placement (#838), asked for by the
   * dialog that also refuses to slice on it. Shown here, never decided here.
   */
  feedback?: PlacementFeedback | null;
}

/**
 * Drag handles for one plate's objects (#838).
 *
 * The 3D view and the number fields below it are two faces of the same map: a
 * drag writes the build item's index the backend keys `object_rotations` by, a
 * typed number writes that same index, and neither keeps a copy of its own.
 *
 * A refused placement is marked on the object and next to the numbers. Nothing
 * is disabled: the values stay editable, and the reason comes from the layout
 * preflight (#834) rather than from a guess made here.
 */
export function SliceObjectPlacement({
  fileId,
  plate,
  rotations,
  disabled = false,
  onChange,
  feedback,
}: SliceObjectPlacementProps) {
  const { t } = useTranslation();
  const [mode, setMode] = useState<PlacementMode>('move');
  // Which single axis a drag edits (#838). Null means "let the drag decide",
  // which is the old behaviour and still the quickest way to yaw or tip.
  const [axis, setAxis] = useState<PlacementAxis | null>(null);
  const axes: PlacementAxis[] = mode === 'rotate' ? ['x', 'y', 'z'] : ['x', 'y'];
  const chooseMode = (next: PlacementMode) => {
    setMode(next);
    // A translation cannot follow Z: the object keeps its height above the bed.
    setAxis((current) => (next === 'move' && current === 'z' ? null : current));
  };
  const [selected, setSelected] = useState<number | null>(null);
  // The backend's own instance list for this plate. The preview reads plate
  // membership per object and cannot tell two copies of one object apart, so
  // this is what keeps a drag on one plate's item out of another plate's model.
  const [editable, setEditable] = useState<number[] | null>(null);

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

  const reason = feedback
    ? feedback.kind === 'overlap'
      ? t('slice.objects.violationOverlap')
      : feedback.kind === 'outside_bed'
        ? t('slice.objects.violationOutsideBed')
        : t('slice.objects.violationPlacement')
    : null;
  const issues: PlacementIssue[] | undefined =
    feedback && reason
      ? feedback.instances.map((instanceIndex) => ({ instanceIndex, label: reason }))
      : undefined;
  const violations = issues
    ? Object.fromEntries(issues.map((issue) => [issue.instanceIndex, issue.label]))
    : undefined;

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
              onClick={() => chooseMode('move')}
              disabled={disabled}
            >
              {t('slice.objects.placementMove')}
            </Button>
            <Button
              variant={mode === 'rotate' ? 'primary' : 'secondary'}
              size="sm"
              aria-pressed={mode === 'rotate'}
              onClick={() => chooseMode('rotate')}
              disabled={disabled}
            >
              {t('slice.objects.placementRotate')}
            </Button>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2 border-t border-bambu-dark-tertiary/40 px-3 py-2">
          {/* The axis lock (#838). A free drag can only guess between yaw and
              tip, so the third turning axis would stay out of reach of the
              mouse; every axis the mode allows is one here, and the drag then
              edits only that one. */}
          <span className="text-xs text-bambu-gray">{t('slice.objects.placementAxis')}</span>
          <div className="flex gap-1">
            {axes.map((candidate) => (
              <Button
                key={candidate}
                variant={axis === candidate ? 'primary' : 'secondary'}
                size="sm"
                aria-pressed={axis === candidate}
                aria-label={t('slice.objects.placementAxisLock', { axis: candidate.toUpperCase() })}
                onClick={() => setAxis(axis === candidate ? null : candidate)}
                disabled={disabled}
              >
                {candidate.toUpperCase()}
              </Button>
            ))}
          </div>
        </div>
        <div className="px-3 pb-3 space-y-2">
          {feedback ? (
            <div
              className="rounded border border-red-500/50 bg-red-950/40 px-2 py-1.5 space-y-0.5"
              role="alert"
            >
              <p className="text-xs font-medium text-red-200">{t('slice.objects.blockedTitle')}</p>
              {/* The preflight's own sentence, the same one the slice refuses
                  with — the backend owns that wording, not this dialog. */}
              <p className="text-[11px] leading-snug text-red-200/90">{feedback.message}</p>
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
            axis={axis}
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
