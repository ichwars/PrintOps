import { Search, X } from 'lucide-react';
import { useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  type PresetRef,
  type UnifiedPreset,
  type UnifiedPresetsBySlot,
  type UnifiedPresetsResponse,
} from '../api/client';
import { EMPTY_COMPATIBILITY_INDEX, presetCompatibility, type PrinterCompatibilityIndex } from '../utils/slicerPrinterMatch';
import { listedPresetRef, type Slot } from '../utils/slicePresetPicker';
import { colourInputValue, fromRefValue, hasFilamentColour, toRefValue } from '../utils/slicePresetRefs';
import { ColorInput, LegacySelect, TextField } from './ui';

export interface PresetDropdownProps {
  label: string;
  slot: Slot;
  data: UnifiedPresetsResponse;
  value: PresetRef | null;
  onChange: (ref: PresetRef | null) => void;
  disabled?: boolean;
  // Optional colour swatch shown next to the label — used for multi-color
  // filament slots so the user can see at a glance which slot they're
  // configuring against the source 3MF's per-slot colour.
  swatchColor?: string;
  onSwatchColorChange?: (colour: string) => void;
  // Selected printer context (#1325). When provided for a process / filament
  // slot, presets that resolve to a different printer (per compatIndex) move
  // into a trailing "Other printers" group instead of the main tier list.
  selectedPrinterName?: string | null;
  compatIndex?: PrinterCompatibilityIndex;
  filter?: (preset: UnifiedPreset) => boolean;
}

export function PresetDropdown({
  label,
  slot,
  data,
  value,
  onChange,
  disabled,
  swatchColor,
  onSwatchColorChange,
  selectedPrinterName,
  compatIndex,
  filter,
}: PresetDropdownProps) {
  const { t, i18n } = useTranslation();
  const [searching, setSearching] = useState(false);
  const [query, setQuery] = useState('');
  const searchButton = useRef<HTMLButtonElement>(null);
  const selectedValue = value && toRefValue(listedPresetRef(data, slot, value));
  const collator = useMemo(() => new Intl.Collator(i18n.language, { numeric: true, sensitivity: 'base' }), [i18n.language]);

  // Tier sections (imported → cloud → standard), plus — for a process /
  // filament slot with a selected printer — a trailing group of presets that
  // resolve to a different printer (#1325). Compatibility-unknown presets
  // stay in their tier, so a custom / untagged preset is never hidden, and
  // empty sections collapse out.
  const { sections, otherEntries } = useMemo(() => {
    const tiers: { key: keyof UnifiedPresetsResponse; label: string; fallback: string }[] = [
      { key: 'local', label: 'slice.tier.local', fallback: 'Imported' },
      { key: 'orca_cloud', label: 'slice.tier.orcaCloud', fallback: 'Orca Cloud' },
      { key: 'cloud', label: 'slice.tier.cloud', fallback: 'Bambu Cloud' },
      { key: 'standard', label: 'slice.tier.standard', fallback: 'Standard' },
    ];
    const filterByPrinter = slot !== 'printer';
    const compatSections: { tierLabel: string; entries: UnifiedPreset[] }[] = [];
    const other: UnifiedPreset[] = [];
    for (const { key, label: lk, fallback } of tiers) {
      const entries = (data[key] as UnifiedPresetsBySlot)[slot].filter(
        (preset) => !filter || toRefValue(preset) === selectedValue || filter(preset),
      );
      if (!filterByPrinter) {
        if (entries.length > 0) compatSections.push({ tierLabel: t(lk, fallback), entries });
        continue;
      }
      const compatible: UnifiedPreset[] = [];
      for (const p of entries) {
        if (
          presetCompatibility(
            p,
            // filterByPrinter is true here, so slot is never 'printer'.
            slot as 'process' | 'filament',
            selectedPrinterName ?? null,
            compatIndex ?? EMPTY_COMPATIBILITY_INDEX,
          ) === 'mismatch'
        ) {
          other.push(p);
        } else {
          compatible.push(p);
        }
      }
      if (compatible.length > 0) {
        compatSections.push({ tierLabel: t(lk, fallback), entries: compatible });
      }
    }
    const sorted = (entries: UnifiedPreset[]) => [...entries].sort((left, right) => {
      if (slot === 'process') {
        const height = (name: string) => Number(/^\s*([\d.]+)\s*mm\b/i.exec(name)?.[1]);
        const difference = height(left.name) - height(right.name);
        if (Number.isFinite(difference) && difference !== 0) return difference;
      }
      return collator.compare(left.name, right.name);
    });
    return {
      sections: compatSections.map(section => ({ ...section, entries: sorted(section.entries) })),
      otherEntries: sorted(other),
    };
  }, [data, slot, t, selectedPrinterName, compatIndex, collator, filter, selectedValue]);

  const totalEntries = sections.reduce((sum, section) => sum + section.entries.length, 0) + otherEntries.length;
  const words = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  const matches = (preset: UnifiedPreset) => words.every(word => preset.name.toLocaleLowerCase().includes(word));
  const visible = (entries: UnifiedPreset[]) => entries.filter(preset => toRefValue(preset) === selectedValue || matches(preset));
  const matching = sections.some(section => section.entries.some(matches)) || otherEntries.some(matches);
  const otherVisible = visible(otherEntries);
  const closeSearch = () => { setSearching(false); setQuery(''); };

  return (
    <div className="block">
      <div className="flex items-center gap-2 text-xs text-bambu-gray mb-1">
        {!onSwatchColorChange && swatchColor && (
          <span
            className="inline-block w-3 h-3 rounded-full border border-bambu-dark-tertiary"
            style={{ backgroundColor: swatchColor || 'transparent' }}
            aria-hidden
          />
        )}
        <span>{label}</span>
        {totalEntries > 1 && <button ref={searchButton} type="button" disabled={disabled} aria-expanded={searching}
          className="rounded p-1 hover:text-white disabled:opacity-50"
          aria-label={`${label}: ${t(searching ? 'slice.closeSearch' : 'common.search')}`}
          onClick={() => { if (searching) closeSearch(); else setSearching(true); }}>
          {searching ? <X className="h-3.5 w-3.5" /> : <Search className="h-3.5 w-3.5" />}
        </button>}
        {onSwatchColorChange && (
          <label className="ml-auto flex items-center gap-1.5 font-mono text-white">
            <ColorInput
              value={colourInputValue(swatchColor)}
              onChange={(event) => onSwatchColorChange(event.target.value.toUpperCase())}
              disabled={disabled}
              aria-label={`${label} ${t('slice.filamentColour')}`}
              className="!h-5 !w-5 !rounded !p-0 max-[768px]:!h-5 max-[768px]:!w-5"
            />
            {hasFilamentColour(swatchColor)
              ? colourInputValue(swatchColor)
              : t('slice.filamentColourAuto')}
          </label>
        )}
      </div>
      {searching && <TextField type="search" autoFocus value={query} disabled={disabled}
        className="mb-1 text-xs" placeholder={t('slice.searchPresets')}
        aria-label={`${label}: ${t('slice.searchPresets')}`} onChange={event => setQuery(event.target.value)}
        onKeyDown={event => {
          if (event.key !== 'Escape') return;
          event.stopPropagation();
          closeSearch();
          searchButton.current?.focus();
        }} />}
      {words.length > 0 && !matching && <p role="status" className="text-xs text-bambu-gray">{t('slice.noPresetMatches')}</p>}
      <LegacySelect
        aria-label={label}
        value={selectedValue ?? ''}
        onChange={(e) => onChange(fromRefValue(e.target.value))}
        disabled={disabled || totalEntries === 0}
        className="w-full px-3 py-2 rounded-md bg-bambu-dark border border-bambu-dark-tertiary text-white text-sm focus:outline-none focus:border-bambu-gray disabled:opacity-50"
      >
        <option value="">
          {totalEntries === 0
            ? t('slice.noPresetsForSlot')
            : t('slice.selectPreset')}
        </option>
        {sections.map(section => ({ ...section, entries: visible(section.entries) })).filter(section => section.entries.length > 0).map((section) => (
          <optgroup key={section.tierLabel} label={section.tierLabel}>
            {section.entries.map((p) => (
              <option key={`${p.source}:${p.id}`} value={`${p.source}:${p.id}`}>
                {p.name}
              </option>
            ))}
          </optgroup>
        ))}
        {otherVisible.length > 0 && (
          <optgroup label={t('slice.otherPrinters')}>
            {otherVisible.map((p) => (
              <option key={`${p.source}:${p.id}`} value={`${p.source}:${p.id}`}>
                {p.name}
              </option>
            ))}
          </optgroup>
        )}
      </LegacySelect>
    </div>
  );
}
