import { useTranslation } from 'react-i18next';
import { isValidNozzleTemperature, MAX_NOZZLE_TEMPERATURE, MIN_NOZZLE_TEMPERATURE } from '../utils/sliceNozzleTemperature';
import { NumberField } from './ui';

interface Props {
  slotLabel: string;
  value: string;
  disabled: boolean;
  onChange: (value: string) => void;
}

export function SliceNozzleTemperature({ slotLabel, value, disabled, onChange }: Props) {
  const { t } = useTranslation();
  const title = t('slice.nozzleTemperature');
  const help = t('slice.nozzleTemperatureHint', { min: MIN_NOZZLE_TEMPERATURE, max: MAX_NOZZLE_TEMPERATURE });
  const invalid = !isValidNozzleTemperature(value);
  return (
    <details className="mt-1 text-sm">
      <summary className={`cursor-pointer py-1 max-[768px]:py-3 ${invalid ? 'text-red-500' : 'text-bambu-gray hover:text-white'}`}>
        {title}{value && ` · ${value} °C`}
      </summary>
      <NumberField
        aria-label={`${slotLabel} · ${title}`}
        min={MIN_NOZZLE_TEMPERATURE}
        max={MAX_NOZZLE_TEMPERATURE}
        step={1}
        stepperTabIndex={-1}
        value={value}
        disabled={disabled}
        onValueChange={onChange}
        helperText={invalid ? undefined : help}
        error={invalid ? help : undefined}
      />
    </details>
  );
}
