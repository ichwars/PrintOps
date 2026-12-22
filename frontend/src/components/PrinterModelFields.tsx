import { useTranslation } from 'react-i18next';
import { useId, useState } from 'react';
import { LegacySelect, TextField } from './ui';

const bambuModels = [
  'A1', 'A1 Mini', 'A2L', 'H2C', 'H2D', 'H2D Pro', 'H2S', 'H3C',
  'P1P', 'P1S', 'P2S', 'P3C', 'X1', 'X1C', 'X1E', 'X2D',
];
const prusaModels = ['Prusa CORE One', 'Prusa MK4S', 'Prusa MK4', 'Prusa XL', 'Prusa MINI+', 'Prusa MK3.5S', 'Prusa MK3S+'];
const otherModels = [
  'Creality Ender-3 V3 KE', 'Creality Ender-3 V3 SE', 'Creality K1', 'Creality K1 Max',
  'Elegoo Neptune 4', 'Elegoo Neptune 4 Pro', 'Elegoo Neptune 4 Plus', 'Elegoo Neptune 4 Max',
  'Sovol SV06', 'Voron 2.4', 'Voron Trident',
];
const modelLabel = (model: string) => model === 'X1C' ? 'X1 Carbon' : model;
const searchKey = (value: string) => value.toLowerCase().replace(/[\s-]+/g, '');

export function PrinterModelSearch({
  label,
  value,
  onChange,
  provider = 'bambu',
  className,
  disabled,
  language,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  provider?: 'bambu' | 'moonraker' | 'prusalink' | 'octoprint';
  className?: string;
  disabled?: boolean;
  language?: string;
}) {
  const { t } = useTranslation(undefined, { lng: language });
  const listId = useId();
  const [query, setQuery] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const custom = provider !== 'bambu';
  const catalog = provider === 'bambu' ? bambuModels : provider === 'prusalink' ? prusaModels : [...otherModels, ...prusaModels];
  const options = catalog.filter((model) =>
    [model, modelLabel(model)].some((label) => searchKey(label).includes(searchKey(query ?? ''))),
  ).slice(0, 8);
  const expanded = open && options.length > 0;
  const close = () => { setOpen(false); setActive(-1); setQuery(null); };
  const select = (model: string) => { onChange(model); close(); };
  return (
    <div className="relative">
      <TextField
        label={label}
        role="combobox"
        aria-expanded={expanded}
        aria-controls={expanded ? listId : undefined}
        aria-autocomplete="list"
        aria-activedescendant={expanded && active >= 0 ? `${listId}-${active}` : undefined}
        autoComplete="off"
        maxLength={50}
        disabled={disabled}
        className={className}
        value={query ?? modelLabel(value)}
        placeholder={t('printers.modal.modelSearchPlaceholder')}
        onFocus={() => setOpen(true)}
        onBlur={close}
        onChange={(event) => {
          const typed = event.target.value;
          setQuery(typed);
          setOpen(true);
          setActive(-1);
          if (custom || typed === '') onChange(typed);
        }}
        onKeyDown={(event) => {
          if (event.key === 'Escape' && open) {
            event.stopPropagation();
            close();
          } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            setOpen(true);
            setActive(event.key === 'ArrowDown' ? Math.min(active + 1, options.length - 1) : Math.max(active - 1, 0));
          } else if (event.key === 'Enter' && expanded && options[active]) {
            event.preventDefault();
            select(options[active]);
          }
        }}
      />
      {expanded && (
        <ul id={listId} role="listbox" aria-label={label}
          className="absolute z-10 mt-1 max-h-48 w-full overflow-y-auto rounded-lg border border-bambu-dark-tertiary bg-bambu-dark-secondary py-1 shadow-lg">
          {options.map((model, index) => (
            <li key={model} id={`${listId}-${index}`} role="option" aria-selected={value === model}
              className={`cursor-pointer px-3 py-2 text-sm text-white hover:bg-bambu-dark-tertiary ${index === active ? 'bg-bambu-dark-tertiary' : ''}`}
              onMouseDown={(event) => event.preventDefault()} onClick={() => select(model)}>
              {modelLabel(model)}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

type PrinterModelSelection = {
  model: string;
  model_code: string;
};

const defaultControlClass =
  'w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white focus:border-bambu-green focus:outline-none';

export function PrinterModelFields({
  label,
  model = '',
  modelCode = '',
  disabled,
  controlClassName = defaultControlClass,
  language,
  onChange,
}: {
  label: string;
  model?: string;
  modelCode?: string;
  disabled?: boolean;
  controlClassName?: string;
  language?: string;
  onChange: (selection: PrinterModelSelection) => void;
}) {
  const { t } = useTranslation(undefined, { lng: language });

  return (
    <>
      <PrinterModelSearch
        label={label}
        className={controlClassName}
        value={model}
        disabled={disabled}
        language={language}
        onChange={(nextModel) => onChange({ model: nextModel, model_code: nextModel === 'H2C' ? modelCode : '' })}
      />
      {model === 'H2C' && (
        <div>
          <LegacySelect
            label={t('printers.modal.rawModelCode')}
            required
            className={controlClassName}
            value={modelCode}
            disabled={disabled}
            onChange={(event) => onChange({ model, model_code: event.target.value })}
          >
            <option value="">{t('printers.modal.selectRawModelCode')}</option>
            <option value="O1C">O1C</option>
            <option value="O1C2">O1C2 ({t('printers.modal.dualNozzle')})</option>
          </LegacySelect>
          <p className="text-xs text-amber-700 mt-1 dark:text-amber-400">
            {t('printers.modal.h2cMappingSafety')}
          </p>
        </div>
      )}
    </>
  );
}
