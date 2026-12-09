import { useTranslation } from 'react-i18next';
import { LegacySelect } from './ui';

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
      <LegacySelect
        label={label}
        className={controlClassName}
        value={model}
        disabled={disabled}
        onChange={(event) => {
          const nextModel = event.target.value;
          onChange({ model: nextModel, model_code: nextModel === 'H2C' ? modelCode : '' });
        }}
      >
        <option value="">{t('printers.modal.selectModel')}</option>
        <optgroup label="A1 Series">
          <option value="A1">A1</option>
          <option value="A1 Mini">A1 Mini</option>
        </optgroup>
        <optgroup label="A2 Series">
          <option value="A2L">A2L</option>
        </optgroup>
        <optgroup label="H2 Series">
          <option value="H2C">H2C</option>
          <option value="H2D">H2D</option>
          <option value="H2D Pro">H2D Pro</option>
          <option value="H2S">H2S</option>
        </optgroup>
        <optgroup label="H3 Series">
          <option value="H3C">H3C</option>
        </optgroup>
        <optgroup label="P Series">
          <option value="P1P">P1P</option>
          <option value="P1S">P1S</option>
          <option value="P2S">P2S</option>
          <option value="P3C">P3C</option>
        </optgroup>
        <optgroup label="X1 Series">
          <option value="X1">X1</option>
          <option value="X1C">X1 Carbon</option>
          <option value="X1E">X1E</option>
        </optgroup>
        <optgroup label="X2 Series">
          <option value="X2D">X2D</option>
        </optgroup>
      </LegacySelect>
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
