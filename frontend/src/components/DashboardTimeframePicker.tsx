import { Calendar, ChevronDown } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { localDateKey } from '../utils/date';
import { TIMEFRAME_PRESETS, type TimeframeState } from '../utils/dashboardTimeframe';
import { Button, LegacyDatePicker } from './ui';

export function DashboardTimeframePicker({ value, onChange, label, today = new Date() }: {
  value: TimeframeState;
  onChange: (value: TimeframeState) => void;
  label?: string;
  today?: Date;
}) {
  const { t } = useTranslation();
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [custom, setCustom] = useState<TimeframeState>();
  const options = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return undefined;
    const frame = requestAnimationFrame(() => {
      const buttons = options.current;
      (buttons?.querySelector<HTMLButtonElement>('[aria-pressed="true"]') ?? buttons?.querySelector('button'))?.focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [open]);
  const todayKey = localDateKey(today);
  const active = custom?.preset ?? value.preset;
  const dismiss = () => {
    setOpen(false);
    setCustom(undefined);
  };
  const select = (selection: TimeframeState) => {
    onChange(selection);
    dismiss();
    trigger.current?.focus();
  };
  const optionClass = (selected: boolean) => `w-full rounded-md px-3 py-2 text-start text-sm transition-colors focus-visible:outline-2 focus-visible:outline-accent-foreground ${selected ? 'bg-bambu-green text-black!' : 'text-white hover:bg-bambu-dark-tertiary'}`;

  return (
    <div className="relative">
      <Button
        ref={trigger}
        type="button"
        variant="secondary"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => open ? dismiss() : setOpen(true)}
      >
        <Calendar aria-hidden="true" className="h-4 w-4" />
        {label ?? t(`stats.timeframe.${value.preset}`)}
        <ChevronDown aria-hidden="true" className="h-3 w-3" />
      </Button>
      {open && (
        <>
          <div className="fixed inset-0 z-30" aria-hidden="true" onClick={dismiss} />
          <div
            ref={options}
            id={id}
            role="group"
            aria-label={t('orders.runtimeDashboard.period2')}
            onKeyDown={(event) => {
              if (event.key === 'Escape' && event.currentTarget.contains(event.target as Node)) {
                event.preventDefault();
                dismiss();
                trigger.current?.focus();
              }
            }}
            className="absolute end-0 top-full z-40 mt-1 max-h-[75vh] w-60 max-w-[calc(100vw-2rem)] overflow-auto rounded-lg border border-bambu-dark-tertiary bg-bambu-dark-secondary p-2 shadow-xl"
          >
            {TIMEFRAME_PRESETS.map(preset => (
              <button type="button" key={preset} className={optionClass(active === preset)} aria-pressed={active === preset}
                onClick={() => select({ preset, dateFrom: undefined, dateTo: undefined })}>
                {t(`stats.timeframe.${preset}`)}
              </button>
            ))}
            <div className="my-1 border-t border-bambu-dark-tertiary" />
            <button type="button" className={optionClass(active === 'custom')} aria-pressed={active === 'custom'}
              onClick={() => setCustom(value.preset === 'custom' ? value : { preset: 'custom', dateFrom: undefined, dateTo: undefined })}>
              {t('stats.timeframe.custom')}
            </button>
            {custom && (
              <div className="space-y-2 px-1 pb-1 pt-2">
                <LegacyDatePicker label={t('stats.timeframe.from')} value={custom.dateFrom ?? ''}
                  max={custom.dateTo || todayKey}
                  onChange={(event) => setCustom({ ...custom, dateFrom: event.target.value || undefined })} />
                <LegacyDatePicker label={t('stats.timeframe.to')} value={custom.dateTo ?? ''}
                  min={custom.dateFrom} max={todayKey}
                  onChange={(event) => setCustom({ ...custom, dateTo: event.target.value || undefined })} />
                <Button type="button" className="w-full" onClick={() => select(custom)}
                  disabled={Boolean(custom.dateFrom && custom.dateTo && custom.dateFrom > custom.dateTo)}>
                  {t('common.apply')}
                </Button>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
