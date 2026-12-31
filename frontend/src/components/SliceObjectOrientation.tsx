import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDown, ChevronRight, Loader2, RotateCcw } from 'lucide-react';
import { api } from '../api/client';
import type { ObjectRotation } from '../api/client/types/settings-slicer';
import type { LibraryObjectInstance } from '../types/plates';
import {
  activeObjectRotations,
  isZeroRotation,
  ZERO_ROTATION,
  type ObjectRotationMap,
} from '../utils/sliceObjectRotation';


interface SliceObjectOrientationProps {
  fileId: number | null;
  /** One-based slicer plate number; null asks for the first plate. */
  plate: number | null;
  rotations: ObjectRotationMap;
  disabled?: boolean;
  onChange: (next: ObjectRotationMap) => void;
}

const FIELDS = ['x', 'y', 'z', 'translate_x_mm', 'translate_y_mm'] as const;

type Field = (typeof FIELDS)[number];

const FIELD_LABELS: Record<Field, string> = {
  x: 'X°',
  y: 'Y°',
  z: 'Z°',
  translate_x_mm: 'X mm',
  translate_y_mm: 'Y mm',
};

function toNumber(raw: string): number {
  const parsed = Number(raw.replace(',', '.'));
  if (!Number.isFinite(parsed)) return 0;
  return Math.round(parsed * 1000) / 1000;
}

export function SliceObjectOrientation({
  fileId,
  plate,
  rotations,
  disabled = false,
  onChange,
}: SliceObjectOrientationProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [instances, setInstances] = useState<LibraryObjectInstance[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // A late answer for the plate the user already left would show the wrong
  // objects under the right heading, so only the newest request may land.
  const requestGeneration = useRef(0);

  const load = useCallback(async () => {
    if (fileId == null) return;
    const generation = ++requestGeneration.current;
    setLoading(true);
    setError(null);
    try {
      const answer = await api.getLibraryFileObjectInstances(fileId, plate);
      if (generation === requestGeneration.current) setInstances(answer);
    } catch (err) {
      if (generation !== requestGeneration.current) return;
      setInstances([]);
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (generation === requestGeneration.current) setLoading(false);
    }
  }, [fileId, plate]);

  useEffect(() => {
    if (!open) return;
    void load();
  }, [open, load]);

  const setField = (index: number, field: Field, value: number) => {
    const current = rotations[index] ?? { instance_index: index, ...ZERO_ROTATION };
    const next: ObjectRotation = { ...current, [field]: value };
    onChange({ ...rotations, [index]: next });
  };

  const resetOne = (index: number) => {
    const next = { ...rotations };
    delete next[index];
    onChange(next);
  };

  // A source with no build items to read (an archive, whose bytes the read
  // endpoint does not serve) gets no section at all.
  if (fileId == null) return null;

  return (
    <div className="rounded border border-bambu-dark-tertiary/60">
      <button
        type="button"
        onClick={() => setOpen((current) => !current)}
        className="w-full flex items-center justify-between gap-2 px-3 py-2 text-left text-sm text-white hover:bg-bambu-dark-tertiary/30 transition-colors"
        aria-expanded={open}
      >
        <span className="flex items-center gap-2">
          {open ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
          {t('slice.objects.title')}
        </span>
        {activeObjectRotations(rotations).length > 0 ? (
          <span className="text-xs text-bambu-green">
            {t('slice.objects.edited', { total: activeObjectRotations(rotations).length })}
          </span>
        ) : null}
      </button>

      {open ? (
        <div className="px-3 pb-3 space-y-2">
          <p className="text-xs text-bambu-gray">{t('slice.objects.hint')}</p>
          {loading ? (
            <p className="flex items-center gap-2 text-xs text-bambu-gray">
              <Loader2 className="w-3 h-3 animate-spin" />
              {t('slice.objects.loading')}
            </p>
          ) : error ? (
            <p className="text-xs text-red-400">{t('slice.objects.error', { message: error })}</p>
          ) : instances.length === 0 ? (
            <p className="text-xs text-bambu-gray">{t('slice.objects.empty')}</p>
          ) : (
            <>
              <div className="space-y-2">
                {instances.map((instance) => {
                  const rotation = rotations[instance.instance_index] ?? {
                    instance_index: instance.instance_index,
                    ...ZERO_ROTATION,
                  };
                  const edited = !isZeroRotation(rotation);
                  return (
                    <div
                      key={instance.instance_index}
                      className="rounded bg-bambu-dark-tertiary/30 px-2 py-2 space-y-1"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs text-white">
                          {t('slice.objects.object', { index: instance.instance_index + 1 })}
                        </span>
                        <span className="text-[11px] text-bambu-gray">
                          {t('slice.objects.bounds', {
                            x: (instance.max_x - instance.min_x).toFixed(1),
                            y: (instance.max_y - instance.min_y).toFixed(1),
                            z: (instance.max_z - instance.min_z).toFixed(1),
                          })}
                        </span>
                        <button
                          type="button"
                          onClick={() => resetOne(instance.instance_index)}
                          disabled={disabled || !edited}
                          className="flex items-center gap-1 text-[11px] text-bambu-gray hover:text-white transition-colors disabled:opacity-40"
                          aria-label={t('slice.objects.resetObject', { index: instance.instance_index + 1 })}
                        >
                          <RotateCcw className="w-3 h-3" />
                          {t('slice.objects.reset')}
                        </button>
                      </div>
                      <div className="grid grid-cols-5 gap-1">
                        {FIELDS.map((field) => (
                          <label key={field} className="flex flex-col gap-0.5">
                            <span className="text-[10px] text-bambu-gray">{FIELD_LABELS[field]}</span>
                            <input
                              type="number"
                              step="1"
                              inputMode="decimal"
                              value={rotation[field]}
                              disabled={disabled}
                              onChange={(event) => setField(instance.instance_index, field, toNumber(event.target.value))}
                              className="w-full rounded bg-bambu-dark px-1 py-0.5 text-xs text-white border border-bambu-dark-tertiary/60 focus:border-bambu-green focus:outline-none disabled:opacity-50"
                              aria-label={`${FIELD_LABELS[field]} ${t('slice.objects.object', {
                                index: instance.instance_index + 1,
                              })}`}
                            />
                          </label>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>
              <button
                type="button"
                onClick={() => onChange({})}
                disabled={disabled || Object.keys(rotations).length === 0}
                className="flex items-center gap-1 text-xs text-bambu-gray hover:text-white transition-colors disabled:opacity-40"
              >
                <RotateCcw className="w-3 h-3" />
                {t('slice.objects.resetAll')}
              </button>
            </>
          )}
        </div>
      ) : null}
    </div>
  );
}
