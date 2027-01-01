import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api } from '../api/client';
import type { PlacementMode } from '../utils/objectPlacement';
import type { ObjectRotationMap } from '../utils/sliceObjectRotation';
import { Button } from './Button';
import { ModelViewer } from './ModelViewer';
import { SliceObjectOrientation } from './SliceObjectOrientation';

interface SliceObjectPlacementProps {
  fileId: number;
  /** One-based slicer plate number; null asks for the first plate. */
  plate: number | null;
  rotations: ObjectRotationMap;
  disabled?: boolean;
  onChange: (next: ObjectRotationMap) => void;
}

/**
 * Drag handles for one plate's objects (#838).
 *
 * The 3D view and the number fields below it are two faces of the same map: a
 * drag writes the build item's index the backend keys `object_rotations` by, a
 * typed number writes that same index, and neither keeps a copy of its own.
 * The caller mounts this only where a 3MF can be read back — a library file on
 * one plate — because build items are the only thing the map can name.
 */
export function SliceObjectPlacement({
  fileId,
  plate,
  rotations,
  disabled = false,
  onChange,
}: SliceObjectPlacementProps) {
  const { t } = useTranslation();
  const [mode, setMode] = useState<PlacementMode>('move');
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
          />
        </div>
      </div>
      <SliceObjectOrientation
        fileId={fileId}
        plate={plate}
        rotations={rotations}
        onChange={onChange}
        disabled={disabled}
      />
    </div>
  );
}
