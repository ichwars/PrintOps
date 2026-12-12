import { useTranslation } from 'react-i18next';
import {
  isValidFilamentFlowRatio,
  isValidNozzleTemperature,
  isValidSliceFilamentSettings,
  MAX_FILAMENT_FLOW_RATIO,
  MAX_NOZZLE_TEMPERATURE,
  MIN_NOZZLE_TEMPERATURE,
  type SliceFilamentSettingsValues,
} from '../utils/sliceFilamentSettings';
import { NumberField } from './ui';

interface Props {
  slotLabel: string;
  values: SliceFilamentSettingsValues;
  disabled: boolean;
  onChange: (field: keyof SliceFilamentSettingsValues, value: string) => void;
}

export function SliceFilamentSettings({ slotLabel, values, disabled, onChange }: Props) {
  const { t } = useTranslation();
  const title = t('slice.filamentSettings');
  const temperature = {
    min: MIN_NOZZLE_TEMPERATURE,
    max: MAX_NOZZLE_TEMPERATURE,
    step: 1,
    help: t('slice.nozzleTemperatureHint', { min: MIN_NOZZLE_TEMPERATURE, max: MAX_NOZZLE_TEMPERATURE }),
    isValid: isValidNozzleTemperature,
  };
  const fields = [
    { field: 'nozzleTemperature', label: t('slice.nozzleTemperature'), ...temperature },
    { field: 'firstLayerNozzleTemperature', label: t('slice.firstLayerNozzleTemperature'), ...temperature },
    {
      field: 'flowRatio',
      label: t('slice.filamentFlowRatio'),
      min: 0,
      max: MAX_FILAMENT_FLOW_RATIO,
      step: 0.01,
      help: t('slice.filamentFlowRatioHint', { max: MAX_FILAMENT_FLOW_RATIO }),
      isValid: isValidFilamentFlowRatio,
    },
  ] as const;
  const invalid = !isValidSliceFilamentSettings(values);

  return (
    <details className="mt-1 text-sm">
      <summary
        aria-label={`${slotLabel} · ${title}`}
        className={`cursor-pointer py-1 max-[768px]:min-h-[44px] max-[768px]:py-3 ${invalid ? 'text-red-500' : 'text-bambu-gray hover:text-white'}`}
      >
        {title}
      </summary>
      <div className="grid gap-3 sm:grid-cols-2">
        {fields.map(({ field, label, min, max, step, help, isValid }) => {
          const value = values[field];
          const valid = isValid(value);
          return (
            <NumberField
              key={field}
              label={label}
              aria-label={`${slotLabel} · ${label}`}
              min={min}
              max={max}
              step={step}
              stepperTabIndex={-1}
              value={value}
              disabled={disabled}
              onValueChange={(next) => onChange(field, next)}
              helperText={valid ? help : undefined}
              error={valid ? undefined : help}
              className="max-[768px]:min-h-[44px]!"
            />
          );
        })}
      </div>
    </details>
  );
}
