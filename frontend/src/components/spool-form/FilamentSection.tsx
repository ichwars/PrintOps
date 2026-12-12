import { useState, useRef, useEffect, useId, useMemo } from 'react';
import { Search, Loader2, ChevronDown, Cloud, CloudOff } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { NumberField , TextField} from '../ui';
import type { FilamentSectionProps, FilamentOption, FilamentIdentityField } from './types';
import { KNOWN_VARIANTS } from './constants';
import { parsePresetName } from './utils';

function matchesProductLine(material: string, subtype: string, preset: ReturnType<typeof parsePresetName>) {
  const normalize = (part: string) => part.trim().replace(/\s+/g, ' ').toLowerCase();
  return Boolean(preset.material && preset.variant)
    && normalize(material) === normalize(`${preset.material} ${preset.variant}`)
    && normalize(subtype) === normalize(preset.variant);
}

export function FilamentSection({
  formData,
  updateField,
  cloudAuthenticated,
  loadingCloudPresets,
  presetRequired = false,
  selectedPresetOption,
  filamentOptions,
  availableBrands,
  availableMaterials,
  quickAdd,
  showQuantity = quickAdd,
  presetIdentitySources,
  quantity,
  onQuantityChange,
  errors,
}: FilamentSectionProps) {
  const { t: translateInterface } = useTranslation();
  const { t } = useTranslation();
  const [presetDropdownOpen, setPresetDropdownOpen] = useState(false);
  const [presetSearch, setPresetSearch] = useState('');
  const presetInputId = useId();
  const presetName = formData.slicer_filament_name || selectedPresetOption?.displayName || formData.slicer_filament;
  const [brandDropdownOpen, setBrandDropdownOpen] = useState(false);
  const [subtypeDropdownOpen, setSubtypeDropdownOpen] = useState(false);
  const [materialDropdownOpen, setMaterialDropdownOpen] = useState(false);
  const [brandSearch, setBrandSearch] = useState('');
  const [subtypeSearch, setSubtypeSearch] = useState('');
  const [materialSearch, setMaterialSearch] = useState('');
  const [labelInput, setLabelInput] = useState(String(formData.label_weight));
  const [isLabelFocused, setIsLabelFocused] = useState(false);
  const presetRef = useRef<HTMLDivElement>(null);
  const brandRef = useRef<HTMLDivElement>(null);
  const subtypeRef = useRef<HTMLDivElement>(null);
  const materialRef = useRef<HTMLDivElement>(null);

  // Close dropdowns on outside click
  useEffect(() => {
    const handlePresetPointerDown = (e: PointerEvent) => {
      const target = e.target as Node;
      const keyboardClick = target instanceof Element && target.closest('[data-virtual-keyboard]');
      if (presetRef.current && !presetRef.current.contains(target) && !keyboardClick) {
        setPresetDropdownOpen(false);
      }
    };

    const handleClick = (e: MouseEvent) => {
      if (materialRef.current && !materialRef.current.contains(e.target as Node)) {
        setMaterialDropdownOpen(false);
      }
      if (brandRef.current && !brandRef.current.contains(e.target as Node)) {
        setBrandDropdownOpen(false);
      }
      if (subtypeRef.current && !subtypeRef.current.contains(e.target as Node)) {
        setSubtypeDropdownOpen(false);
      }
    };
    // The kiosk keyboard can dismiss on pointerdown, before mousedown reaches the page.
    document.addEventListener('pointerdown', handlePresetPointerDown, true);
    document.addEventListener('mousedown', handleClick);
    return () => {
      document.removeEventListener('pointerdown', handlePresetPointerDown, true);
      document.removeEventListener('mousedown', handleClick);
    };
  }, []);

  // Filtered presets based on search
  const filteredPresets = useMemo(() => {
    if (!presetSearch) return filamentOptions;
    const search = presetSearch.toLowerCase();
    return filamentOptions.filter(o =>
      o.displayName.toLowerCase().includes(search) ||
      o.code.toLowerCase().includes(search),
    );
  }, [filamentOptions, presetSearch]);

  // Filtered brands
  const filteredBrands = useMemo(() => {
    if (!brandSearch) return availableBrands;
    const search = brandSearch.toLowerCase();
    const filtered = availableBrands.filter(b => b.toLowerCase().includes(search));
    // Sort: exact match first, then others
    return filtered.sort((a, b) => {
      const aExact = a.toLowerCase() === search;
      const bExact = b.toLowerCase() === search;
      if (aExact && !bExact) return -1;
      if (!aExact && bExact) return 1;
      return a.localeCompare(b);
    });
  }, [availableBrands, brandSearch]);

  const filteredVariants = useMemo(() => {
    if (!subtypeSearch) return KNOWN_VARIANTS;
    const search = subtypeSearch.toLowerCase();
    return KNOWN_VARIANTS.filter(v => v.toLowerCase().includes(search));
  }, [subtypeSearch]);

  const filteredMaterials = useMemo(() => {
    if (!materialSearch) return availableMaterials;
    const search = materialSearch.toLowerCase();
    const filtered = availableMaterials.filter(m => m.toLowerCase().includes(search));
    // Sort: exact match first, then others
    return filtered.sort((a, b) => {
      const aExact = a.toLowerCase() === search;
      const bExact = b.toLowerCase() === search;
      if (aExact && !bExact) return -1;
      if (!aExact && bExact) return 1;
      return a.localeCompare(b);
    });
  }, [materialSearch, availableMaterials]);

  useEffect(() => {
    if (!isLabelFocused) {
      setLabelInput(String(formData.label_weight));
    }
  }, [formData.label_weight, isLabelFocused]);

  // Handle preset selection
  const handlePresetSelect = (option: FilamentOption) => {
    updateField('slicer_filament', option.code);
    updateField('slicer_filament_name', option.displayName);
    setPresetDropdownOpen(false);

    const parsed = parsePresetName(option.name);
    const sources = presetIdentitySources?.current;
    const fillsFromPreset = (field: FilamentIdentityField) => !sources || !formData[field] || sources[field] === 'preset';
    const subtype = fillsFromPreset('subtype') && parsed.variant ? parsed.variant : formData.subtype;
    const split = sources && matchesProductLine(formData.material, subtype, parsed);
    const presetValues: [FilamentIdentityField, string][] = [
      ['material', parsed.material],
      ['brand', parsed.brand],
      ['subtype', parsed.variant],
    ];
    for (const [field, value] of presetValues) {
      if (!value || !fillsFromPreset(field)) continue;
      updateField(field, value);
      if (sources) sources[field] = 'preset';
    }
    if (split) {
      updateField('material', parsed.material);
      if (sources) {
        delete sources.material;
        if (sources.subtype === 'preset') sources.subtype = 'product-line';
      }
    }
  };

  const selectIdentity = (field: FilamentIdentityField, value: string) => {
    const sources = presetIdentitySources?.current;
    if (sources) delete sources[field];

    if (field !== 'brand' && sources && selectedPresetOption) {
      const parsed = parsePresetName(selectedPresetOption.name);
      const material = field === 'material' ? value : formData.material;
      const subtype = field === 'subtype' ? value : formData.subtype;
      if (matchesProductLine(material, subtype, parsed)) {
        updateField('material', parsed.material);
        delete sources.material;
        if (sources.subtype === 'preset') sources.subtype = 'product-line';
        if (field === 'material') return;
      } else if (field === 'material' && value !== formData.material && sources.subtype === 'product-line') {
        // The inferred subtype is available to the next preset once its product line changes.
        sources.subtype = 'preset';
      }
    }
    updateField(field, value);
  };

  const openPresetSearch = () => {
    if (!presetDropdownOpen) {
      setPresetSearch('');
      setPresetDropdownOpen(true);
    }
  };

  const clearPreset = () => {
    updateField('slicer_filament', '');
    updateField('slicer_filament_name', null);
    presetRef.current?.focus();
    setPresetDropdownOpen(false);
  };

  return (
    <div className="space-y-4">
      {/* Cloud status indicator */}
      {!quickAdd && (
        <div className="flex items-center gap-2 text-xs text-bambu-gray">
          {loadingCloudPresets ? (
            <><Loader2 className="w-3 h-3 animate-spin" /> {t('inventory.loadingPresets')}</>
          ) : cloudAuthenticated ? (
            <><Cloud className="w-3 h-3 text-bambu-green" /> {t('inventory.cloudConnected')}</>
          ) : (
            <><CloudOff className="w-3 h-3" /> {t('inventory.cloudNotConnected')}</>
          )}
        </div>
      )}

      {/* Slicer Preset (autocomplete) — hidden in quick-add mode */}
      {!quickAdd && (
        <div>
          <div
            ref={presetRef}
            tabIndex={-1}
            onBlur={e => {
              // SpoolBuddy blurs the input when its on-screen keyboard closes.
              if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget)) setPresetDropdownOpen(false);
            }}
            onKeyDown={e => {
              if (e.key === 'Escape' && presetDropdownOpen) {
                e.stopPropagation();
                setPresetDropdownOpen(false);
              }
            }}
          >
            <div className="flex items-center justify-between gap-2 mb-1">
              <label htmlFor={presetInputId} className="text-sm font-medium text-bambu-gray">
                {t('inventory.slicerPreset')}{presetRequired && ' *'}
              </label>
              {!presetRequired && presetName && (
                <button
                  type="button"
                  className="min-h-8 rounded px-2 text-sm text-bambu-gray hover:text-white focus-visible:outline focus-visible:outline-bambu-green"
                  aria-label={`${t('common.remove')} (${t('inventory.slicerPreset')})`}
                  onClick={clearPreset}
                >
                  {t('common.remove')}
                </button>
              )}
            </div>
            <div className="relative">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-bambu-gray/50 pointer-events-none" />
              <TextField
                type="text"
                className="w-full pl-9 pr-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm placeholder:text-bambu-gray/50 focus:outline-none focus:border-bambu-green"
                id={presetInputId}
                aria-required={presetRequired || undefined}
                placeholder={t('inventory.searchPresets')}
                value={presetDropdownOpen ? presetSearch : presetName}
                onChange={(e) => {
                  setPresetSearch(e.target.value);
                  setPresetDropdownOpen(true);
                }}
                onFocus={openPresetSearch}
                onClick={openPresetSearch}
              />
              {presetDropdownOpen && (
                <div className="absolute z-50 w-full mt-1 bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded-lg shadow-lg max-h-64 overflow-y-auto">
                  {filteredPresets.length === 0 ? (
                    <div className="px-3 py-2 text-sm text-bambu-gray">{t('inventory.noPresetsFound')}</div>
                  ) : (
                    filteredPresets.map(option => (
                      <button
                        key={`${option.code}::${option.name}`}
                        type="button"
                        className={`w-full px-3 py-2 text-left text-sm hover:bg-bambu-dark-tertiary truncate ${
                          selectedPresetOption?.code === option.code && presetName === option.displayName
                            ? 'bg-bambu-green/10 text-bambu-green'
                            : 'text-white'
                        }`}
                        onClick={() => handlePresetSelect(option)}
                      >
                        {option.displayName}
                      </button>
                    ))
                  )}
                </div>
              )}
            </div>
          </div>
          {formData.slicer_filament && (
            <div className="mt-1 text-xs text-bambu-gray">
              {t('inventory.selectedPreset')}: <span className="font-mono text-bambu-green">{formData.slicer_filament}</span>
            </div>
          )}
          {errors?.slicer_filament && (
            <p className="mt-1 text-xs text-red-700 dark:text-red-400">{errors.slicer_filament}</p>
          )}
        </div>
      )}

      {/* Material */}
      <div>
        <label className="block text-sm font-medium text-bambu-gray mb-1">{t('inventory.material')} *</label>
        <div className="relative" ref={materialRef}>
          <TextField
            type="text"
            className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm placeholder:text-bambu-gray/50 focus:outline-none focus:border-bambu-green"
            placeholder={t('inventory.selectMaterial')}
            value={materialDropdownOpen ? materialSearch : formData.material}
            onChange={(e) => {
              setMaterialSearch(e.target.value);
              setMaterialDropdownOpen(true);
            }}
            onFocus={() => {
              setMaterialDropdownOpen(true);
              setMaterialSearch('');
            }}
          />
          <ChevronDown className="absolute right-3 top-1/2 -translate-y-1/2 w-4 h-4 text-bambu-gray/50 pointer-events-none" />
          {materialDropdownOpen && (
            <div className="absolute z-50 w-full mt-1 bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded-lg shadow-lg max-h-48 overflow-y-auto">
              {filteredMaterials.length === 0 ? (
                <div className="px-3 py-2 text-sm text-bambu-gray">{t('inventory.noResults')}</div>
              ) : (
                filteredMaterials.map((material) => (
                  <button
                    key={material}
                    type="button"
                    className={`w-full px-3 py-2 text-left text-sm hover:bg-bambu-dark-tertiary ${
                      formData.material === material ? 'bg-bambu-green/10 text-bambu-green' : 'text-white'
                    }`}
                    onClick={() => {
                      selectIdentity('material', material);
                      setMaterialDropdownOpen(false);
                      setMaterialSearch('');
                    }}
                  >
                    {material}
                  </button>
                ))
              )}
              {/* Allow custom material */}
              {materialSearch && !filteredMaterials.includes(materialSearch) && (
                <button
                  type="button"
                  className="w-full px-3 py-2 text-left text-sm hover:bg-bambu-dark-tertiary text-bambu-green border-t border-bambu-dark-tertiary"
                  onClick={() => {
                    selectIdentity('material', materialSearch);
                    setMaterialDropdownOpen(false);
                    setMaterialSearch('');
                  }}
                >
                  {t('inventory.useCustomMaterial', { material: materialSearch })}
                </button>
              )}
            </div>
          )}
        </div>
        {errors?.material && (
          <p className="mt-1 text-xs text-red-700 dark:text-red-400">{errors.material}</p>
        )}
      </div>

      {/* Brand (dropdown with search) */}
      <div>
        <label className="block text-sm font-medium text-bambu-gray mb-1">
          {t('inventory.brand')}{!quickAdd && ' *'}
        </label>
          <div className="relative" ref={brandRef}>
            <TextField
              type="text"
              className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm placeholder:text-bambu-gray/50 focus:outline-none focus:border-bambu-green"
              placeholder={t('inventory.searchBrand')}
              value={brandDropdownOpen ? brandSearch : formData.brand}
              onChange={(e) => {
                setBrandSearch(e.target.value);
                setBrandDropdownOpen(true);
              }}
              onFocus={() => {
                setBrandDropdownOpen(true);
                setBrandSearch('');
              }}
            />
            <ChevronDown className="absolute right-3 top-1/2 -translate-y-1/2 w-4 h-4 text-bambu-gray/50 pointer-events-none" />
            {brandDropdownOpen && (
              <div className="absolute z-50 w-full mt-1 bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded-lg shadow-lg max-h-48 overflow-y-auto">
                {filteredBrands.length === 0 ? (
                  <div className="px-3 py-2 text-sm text-bambu-gray">{t('inventory.noResults')}</div>
                ) : (
                  filteredBrands.map(brand => (
                    <button
                      key={brand}
                      type="button"
                      className={`w-full px-3 py-2 text-left text-sm hover:bg-bambu-dark-tertiary ${
                        formData.brand === brand ? 'bg-bambu-green/10 text-bambu-green' : 'text-white'
                      }`}
                      onClick={() => {
                        selectIdentity('brand', brand);
                        setBrandDropdownOpen(false);
                        setBrandSearch('');
                      }}
                    >
                      {brand}
                    </button>
                  ))
                )}
                {/* Allow custom brand */}
                {brandSearch && !filteredBrands.includes(brandSearch) && (
                  <button
                    type="button"
                    className="w-full px-3 py-2 text-left text-sm hover:bg-bambu-dark-tertiary text-bambu-green border-t border-bambu-dark-tertiary"
                    onClick={() => {
                      selectIdentity('brand', brandSearch);
                      setBrandDropdownOpen(false);
                      setBrandSearch('');
                    }}
                  >
                    {t('inventory.useCustomBrand', { brand: brandSearch })}
                  </button>
                )}
              </div>
            )}
          </div>
          {errors?.brand && (
            <p className="mt-1 text-xs text-red-700 dark:text-red-400">{errors.brand}</p>
          )}
      </div>

      {/* Variant / Subtype */}
      <div>
        <label className="block text-sm font-medium text-bambu-gray mb-1">
          {t('inventory.subtype')}{!quickAdd && ' *'}
        </label>
          <div className="relative" ref={subtypeRef}>
            <TextField
              type="text"
              value={subtypeDropdownOpen ? subtypeSearch : formData.subtype}
              onChange={(e) => {
                setSubtypeSearch(e.target.value);
                setSubtypeDropdownOpen(true);
              }}
              onFocus={() => {
                setSubtypeDropdownOpen(true);
                setSubtypeSearch('');
              }}
              placeholder={translateInterface("orders.runtimeInterface.basicMatteSilk")}
              className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm placeholder:text-bambu-gray/50 focus:outline-none focus:border-bambu-green"
            />
            <ChevronDown className="absolute right-3 top-1/2 -translate-y-1/2 w-4 h-4 text-bambu-gray/50 pointer-events-none" />
            {subtypeDropdownOpen && (
              <div className="absolute z-50 w-full mt-1 bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded-lg shadow-lg max-h-48 overflow-y-auto">
                {filteredVariants.length === 0 ? (
                  <div className="px-3 py-2 text-sm text-bambu-gray">{t('inventory.noResults')}</div>
                ) : (
                  filteredVariants.map(variant => (
                    <button
                      key={variant}
                      type="button"
                      className={`w-full px-3 py-2 text-left text-sm hover:bg-bambu-dark-tertiary ${
                        formData.subtype === variant ? 'bg-bambu-green/10 text-bambu-green' : 'text-white'
                      }`}
                      onClick={() => {
                        selectIdentity('subtype', variant);
                        setSubtypeDropdownOpen(false);
                        setSubtypeSearch('');
                      }}
                    >
                      {variant}
                    </button>
                  ))
                )}
                {subtypeSearch && !KNOWN_VARIANTS.some(v => v.toLowerCase() === subtypeSearch.toLowerCase().trim()) && (
                  <button
                    type="button"
                    className="w-full px-3 py-2 text-left text-sm hover:bg-bambu-dark-tertiary text-bambu-green border-t border-bambu-dark-tertiary"
                    onClick={() => {
                      selectIdentity('subtype', subtypeSearch);
                      setSubtypeDropdownOpen(false);
                      setSubtypeSearch('');
                    }}
                  >
                    {t('inventory.useCustomBrand', { brand: subtypeSearch })}
                  </button>
                )}
              </div>
            )}
          </div>
          {errors?.subtype && (
            <p className="mt-1 text-xs text-red-700 dark:text-red-400">{errors.subtype}</p>
          )}
      </div>

      {/* Label Weight */}
      <div>
        <label className="block text-sm font-medium text-bambu-gray mb-1">{t('inventory.labelWeight')}</label>
        <NumberField
            className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm focus:outline-none focus:border-bambu-green"
            value={labelInput}
            min={0}
            suffix="g"
            onFocus={() => setIsLabelFocused(true)}
            onChange={(e) => setLabelInput(e.target.value)}
            onBlur={() => {
              setIsLabelFocused(false);
              const raw = labelInput.trim();
              const next = Number(raw);
              if (!raw || !Number.isFinite(next) || next < 0) {
                setLabelInput(String(formData.label_weight));
                return;
              }
              const rounded = Math.round(next);
              updateField('label_weight', rounded);
              setLabelInput(String(rounded));
            }}
          />
      </div>

      {showQuantity && (
        <div>
          <label className="block text-sm font-medium text-bambu-gray mb-1">{t('inventory.quantity')}</label>
          <NumberField
            className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm focus:outline-none focus:border-bambu-green"
            value={quantity}
            aria-label={t('inventory.quantity')}
            min={1}
            max={100}
            onChange={(e) => {
              const val = Math.max(1, Math.min(100, parseInt(e.target.value) || 1));
              onQuantityChange(val);
            }}
          />
        </div>
      )}

    </div>
  );
}
