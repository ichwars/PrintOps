import { useEffect, useState } from 'react';
import { api, type SpoolFilamentPreset } from '../../api/client';
import { repairLegacyBambuFilamentId } from './utils';
import { buildCompatibilityIndex } from '../../utils/slicerPrinterMatch';

export function useModelPresets(isOpen: boolean, sourceId: number | undefined, spoolman: boolean) {
  const [presets, setPresets] = useState<SpoolFilamentPreset[]>([]);
  const [registry, setRegistry] = useState<Record<string, string>>({});
  const models = [...new Set(Object.values(registry))].sort();
  const [touched, setTouched] = useState(false);
  const [loading, setLoading] = useState(!!sourceId);
  const [error, setError] = useState(false);
  const [revision, setRevision] = useState(0);
  const [loadedFor, setLoadedFor] = useState('');
  const context = `${spoolman}:${sourceId ?? 'new'}`;
  const pending = loading || (!!sourceId && loadedFor !== context && !error);

  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    setPresets([]);
    setTouched(false);
    setError(false);
    setLoading(!!sourceId);
    setLoadedFor('');
    api.getSlicerPrinterModels().then(registry => {
      if (!cancelled) setRegistry(registry);
    }).catch(() => { if (!cancelled) setRegistry({}); });
    if (sourceId) {
      const get = spoolman ? api.getSpoolmanFilamentPresets : api.getSpoolFilamentPresets;
      get(sourceId).then(rows => {
        if (!cancelled) {
          setPresets(rows.map(row => ({
            ...row,
            slicer_filament: repairLegacyBambuFilamentId(row.slicer_filament, row.slicer_filament_name) || null,
          })));
          setLoadedFor(`${spoolman}:${sourceId}`);
        }
      }).catch(() => {
        if (!cancelled) setError(true);
      }).finally(() => {
        if (!cancelled) setLoading(false);
      });
    }
    return () => { cancelled = true; };
  }, [isOpen, sourceId, spoolman, revision]);

  const update = (rows: SpoolFilamentPreset[]) => { setPresets(rows); setTouched(true); };
  const save = async (targetId: number) => {
    // Ordinary edits never replace a map that the user has not changed.
    if (!touched && targetId === sourceId) return;
    if (sourceId && (pending || error || loadedFor !== context)) throw new Error('Preset overrides were not loaded');
    if (!touched && presets.length === 0) return;
    const put = spoolman ? api.saveSpoolmanFilamentPresets : api.saveSpoolFilamentPresets;
    await put(targetId, presets);
  };

  return { presets, models, compatibilityIndex: buildCompatibilityIndex(registry), touched, loading: pending, error, update, save, retry: () => setRevision(v => v + 1) };
}
