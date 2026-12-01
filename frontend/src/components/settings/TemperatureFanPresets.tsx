import { RotateCcw, Thermometer } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { useActionFeedback } from '../../hooks/useActionFeedback';
import { PRESET_CATEGORIES, parsePresetTriple, type PresetCategory } from '../../utils/temperatureFanPresets';
import { Card, CardContent, CardHeader } from '../Card';
import { Button, NumberField } from '../ui';

const rowLabels = {
  nozzle_temp_presets: 'tempFanPresetsNozzle',
  bed_temp_presets: 'tempFanPresetsBed',
  chamber_temp_presets: 'tempFanPresetsChamber',
  fan_speed_presets: 'tempFanPresetsFan',
} as const;

interface Props {
  settings: Partial<Record<PresetCategory['key'], string | null>> | null | undefined;
  onChange: (key: PresetCategory['key'], value: string) => void;
}

export function TemperatureFanPresets({ settings, onChange }: Props) {
  const { t } = useTranslation();
  const { message, announcement, report } = useActionFeedback();
  const labelFor = (category: PresetCategory) => t(`settings.${rowLabels[category.key]}`);
  const confirmationFor = (category: PresetCategory) =>
    t('settings.tempFanPresetsResetDone', { row: labelFor(category) });

  return (
    <Card id="card-temp-fan-presets">
      <CardHeader>
        <h3 className="flex items-center gap-2 text-base font-semibold text-white">
          <Thermometer aria-hidden="true" className="h-4 w-4 text-bambu-green" />
          {t('settings.tempFanPresetsTitle')}
        </h3>
      </CardHeader>
      <CardContent className="min-w-0 space-y-4">
        <p className="text-xs text-table-secondary">{t('settings.tempFanPresetsDescription')}</p>
        {PRESET_CATEGORIES.map(category => {
          const values = parsePresetTriple(settings?.[category.key], category.defaults, category.lo, category.hi);
          const unit = category.unit === 'C' ? '°C' : '%';
          const rowLabel = labelFor(category);

          return (
            <fieldset key={category.key} className="min-w-0">
              <legend className="mb-1 text-sm text-white">
                {rowLabel} <span className="text-xs text-table-secondary">({unit} · {category.lo}–{category.hi})</span>
              </legend>
              <div className="grid w-full max-w-[19rem] grid-cols-[repeat(3,minmax(0,1fr))_auto] items-center gap-2">
                {values.map((value, index) => (
                  <NumberField
                    key={index}
                    compact
                    stepperTabIndex={-1}
                    aria-label={`${rowLabel} ${index + 1}`}
                    min={category.lo}
                    max={category.hi}
                    value={value}
                    onValueChange={(raw) => {
                      const parsed = Number.parseInt(raw, 10);
                      const next = [...values];
                      next[index] = Math.max(category.lo, Math.min(category.hi, Number.isNaN(parsed) ? category.lo : parsed));
                      onChange(category.key, JSON.stringify(next));
                    }}
                    className="min-w-0 pl-1.5 sm:pl-3"
                  />
                ))}
                <Button
                  type="button"
                  variant="unstyled"
                  aria-label={t('settings.tempFanPresetsResetRow', { row: rowLabel })}
                  title={t('settings.tempFanPresetsReset')}
                  onClick={() => {
                    onChange(category.key, '');
                    report(confirmationFor(category));
                  }}
                  className="grid h-8 w-8 shrink-0 place-items-center rounded text-table-secondary transition-colors hover:bg-bambu-dark-tertiary hover:text-white max-[768px]:h-11 max-[768px]:w-11"
                >
                  <RotateCcw aria-hidden="true" className="h-3.5 w-3.5" />
                </Button>
              </div>
            </fieldset>
          );
        })}
        <div aria-hidden="true" className="grid min-w-0 text-sm wrap-anywhere text-accent-foreground">
          {PRESET_CATEGORIES.map(category => (
            <span key={category.key} className="invisible col-start-1 row-start-1">{confirmationFor(category)}</span>
          ))}
          <span className="col-start-1 row-start-1">{message}</span>
        </div>
        <div className="sr-only" aria-live="polite" aria-relevant="additions">
          {announcement && <span key={announcement.id}>{announcement.text}</span>}
        </div>
      </CardContent>
    </Card>
  );
}
