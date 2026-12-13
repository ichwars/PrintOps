import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/client';
import { Circle, RotateCcw, Palette } from 'lucide-react';
import { getColorName } from '../../utils/colors';
import { canonicalFilamentType } from '../../utils/amsHelpers';
import { useFilamentLabels } from './useFilamentLabels';
import type { FilamentOverrideChoice, FilamentReqsData } from './types';
import { Checkbox, LegacySelect } from '../ui';

interface FilamentOverrideProps {
  filamentReqs: FilamentReqsData | undefined;
  availableFilaments: Array<{ type: string; color: string; tray_info_idx: string; tray_sub_brands: string; extruder_id: number | null }>;
  canPickInventorySpool?: boolean;
  overrides: Record<number, FilamentOverrideChoice>;
  onChange: (overrides: Record<number, FilamentOverrideChoice>) => void;

  /** Per-slot force color match flags. Defaults to false (opt-in) when not provided. */
  forceColorMatch?: Record<number, boolean>;
  /** Called when a slot's force color match checkbox is toggled. */
  onForceColorMatchChange?: (slotId: number, value: boolean) => void;
}

type SlotChoice = FilamentOverrideChoice & { inventoryLabel?: string };

const choiceValue = ({ type, color, tray_info_idx, tray_sub_brands, inventory_spool_id }: FilamentOverrideChoice) =>
  JSON.stringify([type, color, tray_info_idx ?? '', tray_sub_brands ?? '', ...(inventory_spool_id === undefined ? [] : [inventory_spool_id])]);

function validRfid(value: string | null, length: number) {
  return !!value && value.length === length && /^[a-f0-9]+$/i.test(value) && /[^0]/.test(value);
}

/**
 * Filament override UI for model-based queue assignment.
 * Allows users to override the 3MF's original filament choices with
 * filaments available across printers of the selected model.
 */
export function FilamentOverride({
  filamentReqs,
  availableFilaments,
  canPickInventorySpool = false,
  overrides,
  onChange,
  forceColorMatch,
  onForceColorMatchChange,
}: FilamentOverrideProps) {
  const { t } = useTranslation();
  const { data: inventory } = useQuery({
    queryKey: ['spools', false],
    queryFn: () => api.getSpools(false),
    enabled: canPickInventorySpool,
  });
  const inventoryOptions = useMemo(() => (canPickInventorySpool ? inventory ?? [] : [])
    .filter(spool => !spool.archived_at && (validRfid(spool.tray_uuid, 32) || validRfid(spool.tag_uid?.slice(-16) ?? null, 16)))
    .map(spool => ({
      type: spool.material,
      color: spool.rgba ?? '',
      tray_info_idx: spool.slicer_filament ?? undefined,
      inventory_spool_id: spool.id,
      inventoryLabel: [spool.spool_number || `#${spool.id}`, spool.brand, spool.material, spool.color_name]
        .filter(Boolean).join(' · '),
    })), [canPickInventorySpool, inventory]);

  // Per-slot sub-brand + material-disambiguated colour labels (#1718). The
  // shared hook fronts the three queries that power the resolution so this
  // component and ``FilamentMapping`` cannot drift apart on label content.
  const labels = useFilamentLabels(filamentReqs?.filaments);

  // Index available filaments by canonical type for per-slot filtering.
  // Types in the same equivalence group (e.g. PA-CF / PA12-CF / PAHT-CF) share one bucket.
  const filamentsByType = useMemo(() => {
    const map: Record<string, Array<{ type: string; color: string; tray_info_idx: string; tray_sub_brands: string; extruder_id: number | null }>> = {};
    for (const f of availableFilaments) {
      const key = canonicalFilamentType(f.type);
      if (!map[key]) map[key] = [];
      map[key].push(f);
    }
    return map;
  }, [availableFilaments]);

  const filaments = filamentReqs?.filaments;
  if (!filaments?.length || (!availableFilaments.length && !inventoryOptions.length && !Object.keys(overrides).length)) {
    return null;
  }

  const handleChange = (slotId: number, choice?: FilamentOverrideChoice) => {
    const next = { ...overrides };
    if (choice) {
      const { type, color, tray_info_idx, tray_sub_brands, inventory_spool_id } = choice;
      next[slotId] = {
        type, color, tray_info_idx, tray_sub_brands,
        ...(inventory_spool_id === undefined ? {} : { inventory_spool_id }),
      };
    } else {
      delete next[slotId];
    }
    onChange(next);
  };

  return (
    <div className="mb-4">
      <div className="flex items-center gap-2 text-sm text-bambu-gray mb-2">
        <span>{t('printModal.filamentOverride')}</span>
      </div>
      <p className="text-xs text-bambu-gray mb-2">{t('printModal.filamentOverrideHint')}</p>
      <div className="bg-bambu-dark rounded-lg p-3 space-y-2">
        {filaments.map((req, slotIdx) => {
          const override = overrides[req.slot_id];
          const isOverridden = !!override;
          // Only show filaments of the same type AND compatible nozzle/extruder
          const sameType = filamentsByType[canonicalFilamentType(req.type)] || [];
          // On dual-nozzle printers (H2D), filter to filaments on the correct extruder.
          // nozzle_id from 3MF maps to extruder_id from AMS. If nozzle_id is undefined
          // (single-nozzle) or extruder_id is null, no nozzle filtering is needed.
          const compatible = req.nozzle_id != null
            ? sameType.filter((f) => f.extruder_id == null || f.extruder_id === req.nozzle_id)
            : sameType;
          const compatibleInventory = inventoryOptions.filter(spool =>
            canonicalFilamentType(spool.type) === canonicalFilamentType(req.type)
            && !Object.entries(overrides).some(([slot, selected]) =>
              Number(slot) !== req.slot_id && selected.inventory_spool_id === spool.inventory_spool_id),
          );
          const choices: SlotChoice[] = [...compatible, ...compatibleInventory];
          const chosen = override && (override.inventory_spool_id === undefined
            ? compatible.find(f => f.type === override.type && f.color === override.color
              && (!override.tray_info_idx || f.tray_info_idx === override.tray_info_idx))
            : compatibleInventory.find(f => f.inventory_spool_id === override.inventory_spool_id));

          // #1718: sub-brand resolved from the 3MF's tray_info_idx via the
          // builtin / cloud-id maps, plus the material-disambiguated catalogue
          // colour for the hex. Both fall back gracefully (resolvedName →
          // req.type when the SKU is unknown; colorLabel → getColorName(hex)
          // when the by-material lookup hasn't resolved yet, returned null,
          // or errored) so a slow query never blanks out the row.
          const { resolvedName, colorLabel } = labels[slotIdx] ?? { resolvedName: req.type, colorLabel: getColorName(req.color) };

          return (
            <div key={req.slot_id} className="space-y-1">
              <div
                className="grid grid-cols-[16px_minmax(0,1fr)_20px] items-center gap-2 text-xs sm:grid-cols-[16px_minmax(70px,1fr)_auto_2fr_20px]"
              >
                {/* Original color swatch */}
                <span title={`${t('printModal.originalFilament')}: ${resolvedName} - ${colorLabel}`}>
                  <Circle className="w-3 h-3" fill={req.color} stroke={req.color} />
                </span>
                {/* Original type + grams */}
                <span className="col-span-2 truncate text-white sm:col-span-1">
                  {resolvedName} <span className="text-bambu-gray">({req.used_grams}g)</span>
                </span>
                {/* Arrow */}
                <span className="text-bambu-gray">→</span>
                {/* Override dropdown — only compatible (same-type) filaments */}
                <LegacySelect
                  aria-label={`${t('printModal.filamentOverride')} ${req.slot_id}`}
                  value={override ? choiceValue(chosen ?? override) : ''}
                  onChange={(e) => handleChange(req.slot_id, choices.find(f => choiceValue(f) === e.target.value))}
                  disabled={choices.length === 0 && !override}
                  className={`min-w-0 flex-1 px-2 py-1 rounded border text-xs bg-bambu-dark-secondary focus:outline-none focus:ring-1 focus:ring-bambu-green ${
                    isOverridden
                      ? 'border-blue-500/50 dark:border-blue-400/50 text-blue-700 dark:text-blue-400'
                      : 'border-bambu-gray/30 text-bambu-gray'
                  }`}
                >
                  <option value="" className="bg-bambu-dark text-bambu-gray">
                    {t('printModal.originalFilament')}: {resolvedName} ({colorLabel})
                  </option>
                  {override?.inventory_spool_id !== undefined && !chosen && (
                    <option value={choiceValue(override)}>{`#${override.inventory_spool_id} · ${override.type}`}</option>
                  )}
                  {compatibleInventory.length > 0 && (
                    <optgroup label={t('inventory.title')}>
                      {compatibleInventory.map(spool => (
                        <option key={spool.inventory_spool_id} value={choiceValue(spool)}>{spool.inventoryLabel}</option>
                      ))}
                    </optgroup>
                  )}
                  {compatible.map((f, idx) => (
                    <option
                    key={`${f.type}-${f.color}-${f.tray_sub_brands}-${idx}`}
                      value={choiceValue(f)}
                      className="bg-bambu-dark text-white"
                    >
                    {f.tray_sub_brands || f.type} ({getColorName(f.color, f.tray_sub_brands, f.tray_info_idx)})
                    </option>
                  ))}
                </LegacySelect>
                {/* Reset button */}
                {isOverridden ? (
                  <button
                    type="button"
                    onClick={() => handleChange(req.slot_id)}
                    className="text-bambu-gray hover:text-white transition-colors"
                    title={t('printModal.resetToOriginal')}
                  >
                    <RotateCcw className="w-3 h-3" />
                  </button>
                ) : (
                  <span className="w-3" />
                )}
              </div>
              {/* Force Color Match checkbox — shown below each filament row */}
              <label className="inline-flex items-center gap-1.5 text-xs text-bambu-gray cursor-pointer select-none pl-5">
                <Checkbox
                  checked={forceColorMatch?.[req.slot_id] ?? false}
                  onChange={(e) => onForceColorMatchChange?.(req.slot_id, e.target.checked)}
                />
                <Palette className="w-3 h-3" />
                {t('printModal.forceColorMatch')}
              </label>
            </div>
          );
        })}
      </div>
    </div>
  );
}
