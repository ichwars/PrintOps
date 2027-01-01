import { useState, useRef, useEffect, useMemo } from 'react';
import { Scale } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { DateTimePicker, formatDateKey, LegacySelect, NumberField, TextArea, TextField } from '../ui';
import { useToast } from '../../contexts/ToastContext';
import type { AdditionalSectionProps } from './types';

function normalizeBrandName(name: string) {
  return name.trim().toLowerCase().split(/[^\p{L}\p{N}]+/u).filter(Boolean).join(' ');
}

function SpoolWeightPicker({
  brand,
  catalog,
  value,
  onChange,
  catalogId,
  onCatalogIdChange,
}: {
  brand: string;
  catalog: { id: number; name: string; weight: number }[];
  value: number;
  onChange: (weight: number) => void;
  catalogId: number | null;
  onCatalogIdChange: (id: number | null) => void;
}) {
  const { t } = useTranslation();
  const [isOpen, setIsOpen] = useState(false);
  const [search, setSearch] = useState('');
  const dropdownRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const handleClick = (e: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target as Node)) {
        setIsOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClick);
    return () => document.removeEventListener('mousedown', handleClick);
  }, []);

  // When value changes, auto-select if there's only one matching entry or keep selection if it still matches
  useEffect(() => {
    // If no catalog loaded yet, skip matching logic
    if (catalog.length === 0) {
      return;
    }

    const matches = catalog.filter(e => e.weight === value);

    // If currently selected entry still matches the weight, keep it selected
    if (catalogId) {
      const selected = catalog.find(e => e.id === catalogId);
      if (selected && selected.weight === value) {
        return; // Keep current selection
      }
    }

    // If exactly one match, auto-select it
    if (matches.length === 1) {
      onCatalogIdChange(matches[0].id);
    } else if (matches.length === 0) {
      // No matches, clear selection to prevent stale catalog ID
      if (catalogId !== null) {
        onCatalogIdChange(null);
      }
    }
    // If multiple matches, don't auto-select - let user choose
  }, [value, catalog, catalogId, onCatalogIdChange]);

  const filtered = useMemo(() => {
    const term = search.toLowerCase();
    const matches = term ? catalog.filter(entry =>
      entry.name.toLowerCase().includes(term) || String(entry.weight).includes(term),
    ) : catalog;
    const normalizedBrand = normalizeBrandName(brand);
    if (!normalizedBrand) return matches;

    const preferred: typeof matches = [];
    const remaining: typeof matches = [];
    for (const entry of matches) {
      const name = normalizeBrandName(entry.name);
      if (name === normalizedBrand || name.startsWith(`${normalizedBrand} `)) {
        preferred.push(entry);
      } else {
        remaining.push(entry);
      }
    }
    return [...preferred, ...remaining];
  }, [brand, catalog, search]);

  // Find all entries matching the current weight
  const matchingEntries = useMemo(() => {
    return catalog.filter(e => e.weight === value);
  }, [catalog, value]);

  // Display value: show catalog name if selected by ID, otherwise show first match
  const displayValue = useMemo(() => {
    if (isOpen) return search;

    // If a catalog ID is explicitly selected, use that
    if (catalogId) {
      const entry = catalog.find(e => e.id === catalogId);
      if (entry) return entry.name;
    }

    // Otherwise, show the first matching entry as a suggestion
    if (matchingEntries.length > 0) {
      return matchingEntries[0].name;
    }

    // Leave empty if there are no matches
    return '';
  }, [isOpen, search, catalogId, catalog, matchingEntries]);

  return (
    <div>
      <label className="block text-sm font-medium text-bambu-gray mb-1">
        <span className="flex items-center gap-2">
          <Scale className="w-3.5 h-3.5 text-bambu-gray" />
          {t('inventory.coreWeight')}
        </span>
      </label>
      <div className="flex gap-2 items-center">
        <div className="flex-1 min-w-0 relative" ref={dropdownRef}>
          <TextField
            ref={inputRef}
            type="text"
            className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm placeholder:text-bambu-gray/50 focus:outline-none focus:border-bambu-green"
            placeholder={t('inventory.searchSpoolWeight')}
            value={displayValue}
            onFocus={() => {
              setIsOpen(true);
              setSearch('');
            }}
            onChange={(e) => {
              setSearch(e.target.value);
              setIsOpen(true);
            }}
          />
          {isOpen && (
            <div className="absolute z-50 w-full mt-1 bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded-lg shadow-lg max-h-64 overflow-y-auto">
              {filtered.length === 0 ? (
                <div className="px-3 py-2 text-sm text-bambu-gray">{t('inventory.noResults')}</div>
              ) : (
                filtered.map(entry => (
                  <button
                    key={entry.id}
                    type="button"
                    className={`w-full px-3 py-2 text-left text-sm hover:bg-bambu-dark-tertiary flex justify-between items-center ${
                      (catalogId ? entry.id === catalogId : entry.weight === value)
                        ? 'bg-bambu-green/10 text-bambu-green'
                        : 'text-white'
                    }`}
                    onClick={() => {
                      onCatalogIdChange(entry.id);
                      onChange(entry.weight);
                      setIsOpen(false);
                      setSearch('');
                    }}
                  >
                    <span className="truncate">{entry.name}</span>
                    <span className="font-mono text-xs text-bambu-gray ml-2 shrink-0">{entry.weight}g</span>
                  </button>
                ))
              )}
            </div>
          )}
        </div>
        <div className="flex items-center gap-1 shrink-0">
          <NumberField
            className="w-16 px-2 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm text-center font-mono focus:outline-none focus:border-bambu-green"
            value={value}
            min={0}
            max={2000}
            onChange={(e) => {
              const val = parseInt(e.target.value);
              if (!isNaN(val) && val >= 0) onChange(val);
            }}
          />
          <span className="text-bambu-gray text-sm">g</span>
        </div>
      </div>
    </div>
  );
}

export function AdditionalSection({
  formData,
  updateField,
  spoolCatalog,
  currencySymbol,
  availableCategories,
  availableLocations = [],
  onCreateLocation,
  globalLowStockThreshold,
  spoolmanMode = false,
  drying,
}: AdditionalSectionProps) {
  const { t, i18n } = useTranslation();
  const { showToast } = useToast();
  const [measuredInput, setMeasuredInput] = useState('');
  const [isMeasuredFocused, setIsMeasuredFocused] = useState(false);
  const [remainingInput, setRemainingInput] = useState('');
  const [isRemainingFocused, setIsRemainingFocused] = useState(false);
  const [newLocationName, setNewLocationName] = useState('');
  const [creatingLocation, setCreatingLocation] = useState(false);

  const remainingWeight = Math.max(0, formData.label_weight - formData.weight_used);
  const measuredDefault = formData.core_weight + remainingWeight;

  useEffect(() => {
    if (!isMeasuredFocused) {
      setMeasuredInput(String(measuredDefault));
    }
  }, [isMeasuredFocused, measuredDefault]);

  useEffect(() => {
    if (!isRemainingFocused) {
      setRemainingInput(String(remainingWeight));
    }
  }, [isRemainingFocused, remainingWeight]);

  return (
    <div className="space-y-4">
      {/* An explicit edit overrides the tare on this spool. */}
      <SpoolWeightPicker
        brand={formData.brand}
        catalog={spoolCatalog}
        value={formData.core_weight}
        onChange={(weight) => updateField('core_weight', weight)}
        catalogId={formData.core_weight_catalog_id}
        onCatalogIdChange={(id) => updateField('core_weight_catalog_id', id)}
      />

      {/* Current Weight (remaining filament) */}
      <div>
        <label className="block text-sm font-medium text-bambu-gray mb-1">{t('inventory.currentWeight')}</label>
        <div className="flex items-center gap-2">
          <div className="relative flex-1">
            <NumberField
              value={remainingInput}
              min={0}
              max={formData.label_weight}
              suffix="g"
              onFocus={() => setIsRemainingFocused(true)}
              onChange={(e) => {
                setRemainingInput(e.target.value);
              }}
              onBlur={() => {
                setIsRemainingFocused(false);
                const raw = remainingInput.trim();
                const remaining = Number(raw);
                if (!raw || !Number.isFinite(remaining) || remaining < 0 || remaining > formData.label_weight) {
                  setRemainingInput(String(remainingWeight));
                  return;
                }
                const rounded = Math.round(remaining);
                updateField('weight_used', Math.max(0, formData.label_weight - rounded));
                setRemainingInput(String(rounded));
              }}
              className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm focus:outline-none focus:border-bambu-green"
            />
          </div>
          <span className="text-xs text-bambu-gray shrink-0">/ {formData.label_weight}g</span>
        </div>
      </div>

      {/* Measured Weight (empty spool + remaining filament) */}
      <div>
        <label className="block text-sm font-medium text-bambu-gray mb-1">{t('inventory.measuredWeight')}</label>
        <div className="flex items-center gap-2">
          <div className="relative flex-1">
            <NumberField
              value={measuredInput}
              min={0}
              suffix="g"
              onFocus={() => setIsMeasuredFocused(true)}
              onChange={(e) => {
                setMeasuredInput(e.target.value);
              }}
              onBlur={() => {
                setIsMeasuredFocused(false);
                const raw = measuredInput.trim();
                const measured = Number(raw);
                const minAllowed = formData.core_weight;
                const maxAllowed = formData.core_weight + formData.label_weight;

                if (!raw || !Number.isFinite(measured) || measured < minAllowed || measured > maxAllowed) {
                  showToast(t('inventory.measuredWeightError', { min: minAllowed, max: maxAllowed }), 'error');
                  setMeasuredInput(String(measuredDefault));
                  return;
                }

                const rounded = Math.round(measured);
                const remaining = Math.max(0, Math.min(formData.label_weight, rounded - formData.core_weight));
                updateField('weight_used', Math.max(0, formData.label_weight - remaining));
                setMeasuredInput(String(rounded));
              }}
              className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm focus:outline-none focus:border-bambu-green"
            />
          </div>
          <span className="text-xs text-bambu-gray shrink-0">/ {formData.core_weight + formData.label_weight}g</span>
        </div>
      </div>

      {/* Cost per kg */}
      <div>
        <label className="block text-sm font-medium text-bambu-gray mb-1">{t('inventory.costPerKg', 'Cost per kg')}</label>
        <div className="flex items-center gap-2">
          <div className="relative flex-1">
            <span className="absolute left-3 top-1/2 -translate-y-1/2 text-bambu-gray text-sm pointer-events-none">{currencySymbol}</span>
            <NumberField
              value={formData.cost_per_kg ?? ''}
              min={0}
              step={0.01}
              placeholder="0.00"
              onChange={(e) => {
                const value = e.target.value === '' ? null : parseFloat(e.target.value);
                updateField('cost_per_kg', value);
              }}
              style={{ paddingLeft: `${Math.max(2, currencySymbol.length * 0.6 + 1)}rem` }}
              className="w-full py-2 pr-3 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm focus:outline-none focus:border-bambu-green"
            />
          </div>
        </div>
      </div>

      {!spoolmanMode && (
        <NumberField
          id="spool-threedfp-filament-id"
          label={t('inventory.threedfpFilamentId')}
          value={formData.threedfp_filament_id ?? ''}
          min={1}
          step={1}
          onValueChange={(raw) => {
            if (raw === '') {
              updateField('threedfp_filament_id', null);
              return;
            }
            const value = Number(raw);
            if (Number.isSafeInteger(value) && value > 0) {
              updateField('threedfp_filament_id', value);
            }
          }}
        />
      )}

      {/* Category (#729) */}
      <div>
        <label className="block text-sm font-medium text-bambu-gray mb-1" htmlFor="spool-category">
          {t('inventory.category')}
        </label>
        <TextField
          id="spool-category"
          type="text"
          list="spool-category-options"
          className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm placeholder:text-bambu-gray/50 focus:outline-none focus:border-bambu-green"
          placeholder={t('inventory.categoryPlaceholder')}
          value={formData.category}
          maxLength={50}
          onChange={(e) => updateField('category', e.target.value)}
        />
        {availableCategories.length > 0 && (
          <datalist id="spool-category-options">
            {availableCategories.map((c) => <option key={c} value={c} />)}
          </datalist>
        )}
      </div>

      {/* Per-spool low-stock threshold override (#729) */}
      <div>
        <label className="block text-sm font-medium text-bambu-gray mb-1" htmlFor="spool-low-stock-threshold">
          {t('inventory.lowStockThresholdOverride')}
        </label>
        <div className="flex items-center gap-2">
          <div className="relative flex-1">
            <NumberField
              id="spool-low-stock-threshold"
              className="w-full px-3 py-2 pr-8 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm placeholder:text-bambu-gray/50 focus:outline-none focus:border-bambu-green"
              placeholder={String(globalLowStockThreshold)}
              value={formData.low_stock_threshold_pct ?? ''}
              min={1}
              max={99}
              step={1}
              suffix="%"
              onChange={(e) => {
                const raw = e.target.value;
                if (raw === '') {
                  updateField('low_stock_threshold_pct', null);
                  return;
                }
                const n = Number(raw);
                if (Number.isFinite(n)) {
                  updateField('low_stock_threshold_pct', Math.min(99, Math.max(1, Math.round(n))));
                }
              }}
            />
          </div>
        </div>
        <p className="text-xs text-bambu-gray mt-1">
          {t('inventory.lowStockThresholdOverrideHelp', { global: globalLowStockThreshold })}
        </p>
      </div>

      {drying && (
        <DateTimePicker
          dateValue={drying.value.split('T')[0]}
          timeValue={drying.value.split('T')[1] ?? ''}
          locale={i18n.resolvedLanguage ?? i18n.language}
          dateLabel={t('inventory.lastDried')}
          timeLabel={t('common.time')}
          onDateValueChange={(date) => drying.onChange(date ? `${date}T${drying.value.split('T')[1] || '00:00'}` : '')}
          onTimeValueChange={(time) => drying.onChange(time ? `${drying.value.split('T')[0] || formatDateKey(new Date())}T${time}` : '')}
          dateHelperText={drying.details || undefined}
        />
      )}

      {/* Note */}
      <div>
        <label className="block text-sm font-medium text-bambu-gray mb-1">{t('inventory.note')}</label>
        <TextArea
          className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm placeholder:text-bambu-gray/50 focus:outline-none focus:border-bambu-green resize-none min-h-[80px]"
          placeholder={t('inventory.notePlaceholder')}
          value={formData.note}
          onChange={(e) => updateField('note', e.target.value)}
        />
      </div>

      {/* Article number (#468): typed from the box or scanned, so a barcode
          can find this filament again. */}
      <div>
        <label className="block text-sm font-medium text-bambu-gray mb-1" htmlFor="spool-gtin">
          {t('inventory.gtin')}
        </label>
        <input
          id="spool-gtin"
          type="text"
          inputMode="numeric"
          autoComplete="off"
          className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm placeholder:text-bambu-gray/50 focus:outline-none focus:border-bambu-green"
          placeholder={t('inventory.gtinPlaceholder')}
          value={formData.gtin}
          onChange={(e) => updateField('gtin', e.target.value)}
        />
        <p className="mt-1 text-xs text-bambu-gray/70">{t('inventory.gtinHint')}</p>
      </div>

      {/* Storage Location */}
      <div>
        <label className="block text-sm font-medium text-bambu-gray mb-1" htmlFor="spool-storage-location">
          {t('inventory.storageLocation')}
        </label>
        <LegacySelect
          id="spool-storage-location"
          className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm focus:outline-none focus:border-bambu-green"
          value={formData.location_id ?? ''}
          onChange={(e) => {
            const raw = e.target.value;
            if (!raw) {
              updateField('location_id', null);
              return;
            }
            const id = Number(raw);
            updateField('location_id', id);
          }}
        >
          <option value="">{t('inventory.storageLocationNone')}</option>
          {availableLocations.map((loc) => (
            <option key={loc.id} value={loc.id}>{loc.name}</option>
          ))}
        </LegacySelect>
        {onCreateLocation && (
          <div className="mt-2 flex gap-2">
            <TextField
              type="text"
              maxLength={255}
              className="flex-1 px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm placeholder:text-bambu-gray/50 focus:outline-none focus:border-bambu-green"
              placeholder={t('locations.createPlaceholder')}
              value={newLocationName}
              onChange={(e) => setNewLocationName(e.target.value)}
            />
            <button
              type="button"
              className="px-3 py-2 text-sm rounded-lg bg-bambu-dark-tertiary text-white hover:bg-bambu-gray-dark disabled:opacity-50"
              disabled={!newLocationName.trim() || creatingLocation}
              onClick={async () => {
                const trimmed = newLocationName.trim();
                if (!trimmed || !onCreateLocation) return;
                setCreatingLocation(true);
                try {
                  const created = await onCreateLocation(trimmed);
                  if (created) {
                    updateField('location_id', created.id);
                    setNewLocationName('');
                  }
                } finally {
                  setCreatingLocation(false);
                }
              }}
            >
              {t('locations.addShort')}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
