import { useState, useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Calendar, Clock, Hand, Power, Layers, Code, ListOrdered } from 'lucide-react';
import { Checkbox, DatePicker, NumberField, TimeField, type DateKey } from '../ui';
import { parseDateKey } from '../ui/dateMath';
import type { ScheduleOptionsProps, ScheduleType } from './types';
import {
  formatTimeInput,
  parseTimeInput,
  getTimePlaceholder,
  localDateKey,
} from '../../utils/date';

/**
 * Schedule options component for queue items.
 * Includes schedule type (ASAP/Queue/Schedule), datetime picker,
 * and options for require previous success and auto power off.
 */
export function ScheduleOptionsPanel({
  options,
  onChange,
  timeFormat = 'system',
  canControlPrinter = true,
  showStagger = false,
  printerCount = 0,
  hasGcodeSnippets = false,
}: ScheduleOptionsProps) {
  const { t, i18n } = useTranslation();
  const [dateValue, setDateValue] = useState<DateKey>('');
  const [timeValue, setTimeValue] = useState('');
  const [isDateValid, setIsDateValid] = useState(true);
  const [isTimeValid, setIsTimeValid] = useState(true);
  const isInitializedRef = useRef(false);

  useEffect(() => {
    if (options.scheduleType !== 'scheduled') {
      isInitializedRef.current = false;
      return;
    }
    if (isInitializedRef.current) return;
    isInitializedRef.current = true;

    const now = new Date();
    const date = options.scheduledTime ? new Date(options.scheduledTime) : new Date(now);
    if (!options.scheduledTime) {
      date.setHours(date.getHours() + 1, 0, 0, 0);
      onChange({ ...options, scheduledTime: date.toISOString() });
    }

    const readable = Number.isFinite(date.getTime());
    const day = readable ? localDateKey(date) : '';
    const dateIsValid = readable && day >= localDateKey(now);
    setDateValue(day);
    setTimeValue(readable ? formatTimeInput(date, timeFormat) : '');
    setIsDateValid(dateIsValid);
    setIsTimeValid(dateIsValid && date > now);
  }, [options.scheduleType, options.scheduledTime, timeFormat, onChange, options]);

  const handleScheduleTypeChange = (scheduleType: ScheduleType) => {
    onChange({
      ...options,
      scheduleType,
      requireManualStart: scheduleType === 'queue' ? options.requireManualStart : false,
    });
  };

  const updateScheduledTime = (day: DateKey, value: string) => {
    const localDay = parseDateKey(day);
    const time = parseTimeInput(value);
    const now = new Date();
    const dateIsValid = Boolean(localDay) && day >= localDateKey(now);
    let scheduledTime = '';

    if (localDay && time && dateIsValid) {
      const candidate = new Date(
        localDay.getUTCFullYear(), localDay.getUTCMonth(), localDay.getUTCDate(), time.hours, time.minutes,
      );
      // A skipped hour rolls forward in Date. Reject that instead of saving a different wall time.
      if (localDateKey(candidate) === day && candidate.getHours() === time.hours && candidate.getMinutes() === time.minutes) {
        const previous = new Date(options.scheduledTime);
        // During a repeated hour, keep the original occurrence if the visible fields still match.
        const chosen = localDateKey(previous) === day && previous.getHours() === time.hours
          && previous.getMinutes() === time.minutes ? previous : candidate;
        if (chosen > now) scheduledTime = chosen.toISOString();
      }
    }

    setIsDateValid(dateIsValid);
    setIsTimeValid(Boolean(time) && (!dateIsValid || Boolean(scheduledTime)));
    onChange({ ...options, scheduledTime });
  };

  const handleTimeChange = (value: string) => {
    setTimeValue(value);
    updateScheduledTime(dateValue, value);
  };

  const handleCalendarDateChange = (value: DateKey) => {
    setDateValue(value);
    updateScheduledTime(value, timeValue);
  };

  return (
    <div className="space-y-4">
      {/* Schedule type */}
      <div>
        <label className="block text-sm text-bambu-gray mb-2">{t('printModal.whenToPrint')}</label>
        <div className="flex gap-2">
          <button
            type="button"
            className={`flex-1 px-2 py-2 rounded-lg border text-sm flex items-center justify-center gap-1.5 transition-colors ${
              options.scheduleType === 'asap'
                ? 'bg-bambu-green border-bambu-green text-white'
                : 'bg-bambu-dark border-bambu-dark-tertiary text-bambu-gray hover:text-white'
            }`}
            onClick={() => handleScheduleTypeChange('asap')}
          >
            <Clock className="w-4 h-4" />
            {t('printModal.asap')}
          </button>
          <button
            type="button"
            className={`flex-1 px-2 py-2 rounded-lg border text-sm flex items-center justify-center gap-1.5 transition-colors ${
              options.scheduleType === 'queue'
                ? 'bg-bambu-green border-bambu-green text-white'
                : 'bg-bambu-dark border-bambu-dark-tertiary text-bambu-gray hover:text-white'
            }`}
            onClick={() => handleScheduleTypeChange('queue')}
          >
            <ListOrdered className="w-4 h-4" />
            {t('printModal.queue')}
          </button>
          <button
            type="button"
            className={`flex-1 px-2 py-2 rounded-lg border text-sm flex items-center justify-center gap-1.5 transition-colors ${
              options.scheduleType === 'scheduled'
                ? 'bg-bambu-green border-bambu-green text-white'
                : 'bg-bambu-dark border-bambu-dark-tertiary text-bambu-gray hover:text-white'
            }`}
            onClick={() => handleScheduleTypeChange('scheduled')}
          >
            <Calendar className="w-4 h-4" />
            {t('printModal.schedule')}
          </button>
        </div>
      </div>

      {/* Scheduled time input */}
      {options.scheduleType === 'scheduled' && (
        <div>
          <label className="block text-sm text-bambu-gray mb-1">{t('printModal.dateTime')}</label>
          <div className="flex gap-2">
            {/* Date input */}
            <div className="flex-1">
              <DatePicker
                ariaLabel={t('printModal.openCalendar')}
                locale={i18n.resolvedLanguage ?? i18n.language}
                value={dateValue}
                onValueChange={handleCalendarDateChange}
              />
            </div>
            {/* Time input */}
            <div className="w-32">
              <TimeField
                aria-label={t('common.time', 'Time')}
                aria-invalid={!isTimeValid || undefined}
                className={`w-full px-3 py-2 bg-bambu-dark border rounded-lg text-white focus:outline-none ${
                  isTimeValid
                    ? 'border-bambu-dark-tertiary focus:border-bambu-green'
                    : 'border-red-500'
                }`}
                value={timeValue}
                onChange={(e) => handleTimeChange(e.target.value)}
                placeholder={getTimePlaceholder(timeFormat)}
              />
            </div>
          </div>
          {(!isDateValid || !isTimeValid) && (
            <p role="alert" className="mt-1 text-xs text-red-700 dark:text-red-400">
              {t('printModal.invalidDateTime')}
            </p>
          )}
        </div>
      )}

      {/* Manual start */}
      {options.scheduleType === 'queue' && (
        <div className="flex items-center gap-2">
          <Checkbox
            id="requireManualStart"
            checked={options.requireManualStart}
            onChange={(e) => onChange({ ...options, requireManualStart: e.target.checked })}
          />
          <label htmlFor="requireManualStart" className="text-sm flex items-center gap-1 text-bambu-gray">
            <Hand className="w-3.5 h-3.5" />
            {t('printModal.requireManualStart')}
          </label>
        </div>
      )}

      {/* Require previous success */}
      <div className="flex items-center gap-2">
        <Checkbox
          id="requirePrevious"
          checked={options.requirePreviousSuccess}
          onChange={(e) => onChange({ ...options, requirePreviousSuccess: e.target.checked })}
        />
        <label htmlFor="requirePrevious" className="text-sm text-bambu-gray">
          {t('printModal.requirePreviousSuccess')}
        </label>
      </div>

      {/* Auto power off */}
      <div className="flex items-center gap-2">
        <Checkbox
          id="autoOffAfter"
          checked={options.autoOffAfter}
          onChange={(e) => onChange({ ...options, autoOffAfter: e.target.checked })}
          disabled={!canControlPrinter}
        />
        <label htmlFor="autoOffAfter" className={`text-sm flex items-center gap-1 ${canControlPrinter ? 'text-bambu-gray' : 'text-bambu-gray/50'}`}>
          <Power className="w-3.5 h-3.5" />
          {t('printModal.autoOffAfter')}
        </label>
      </div>

      {/* G-code injection */}
      {hasGcodeSnippets && (
        <div className="flex items-center gap-2">
          <Checkbox
            id="gcodeInjection"
            checked={options.gcodeInjection}
            onChange={(e) => onChange({ ...options, gcodeInjection: e.target.checked })}
          />
          <label htmlFor="gcodeInjection" className="text-sm flex items-center gap-1 text-bambu-gray">
            <Code className="w-3.5 h-3.5" />
            {t('printModal.gcodeInjection', 'Inject auto-print G-code')}
          </label>
        </div>
      )}

      {/* Stagger start */}
      {showStagger && options.scheduleType !== 'queue' && (
        <div className="space-y-3">
          <div className="flex items-center gap-2">
            <Checkbox
              id="staggerEnabled"
              checked={options.staggerEnabled}
              onChange={(e) => onChange({ ...options, staggerEnabled: e.target.checked })}
            />
            <label htmlFor="staggerEnabled" className="text-sm flex items-center gap-1 text-bambu-gray">
              <Layers className="w-3.5 h-3.5" />
              {t('printModal.staggerPrinterStarts', 'Stagger printer starts')}
            </label>
          </div>

          {options.staggerEnabled && (
            <div className="ml-6 space-y-3">
              <div className="flex gap-3">
                <div className="flex-1">
                  <label className="block text-xs text-bambu-gray mb-1">{t('printModal.staggerGroupSize', 'Group size')}</label>
                  <NumberField
                    min={1}
                    max={printerCount}
                    value={options.staggerGroupSize}
                    onChange={(e) => onChange({ ...options, staggerGroupSize: Math.max(1, parseInt(e.target.value) || 1) })}
                    className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm focus:outline-none focus:border-bambu-green"
                  />
                </div>
                <div className="flex-1">
                  <label className="block text-xs text-bambu-gray mb-1">{t('printModal.staggerInterval', 'Interval (min)')}</label>
                  <NumberField
                    min={1}
                    max={60}
                    value={options.staggerIntervalMinutes}
                    onChange={(e) => onChange({ ...options, staggerIntervalMinutes: Math.max(1, parseInt(e.target.value) || 1) })}
                    className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm focus:outline-none focus:border-bambu-green"
                  />
                </div>
              </div>
              {printerCount > 0 && (() => {
                const groupCount = Math.ceil(printerCount / options.staggerGroupSize);
                const lastGroupSize = printerCount % options.staggerGroupSize;
                const totalMinutes = (groupCount - 1) * options.staggerIntervalMinutes;
                return (
                  <p className="text-xs text-bambu-gray">
                    {t('printModal.staggerPreview', '{{printers}} printers → {{groups}} groups of {{size}}, starting every {{interval}} min', {
                      printers: printerCount,
                      groups: groupCount,
                      size: options.staggerGroupSize,
                      interval: options.staggerIntervalMinutes,
                    })}
                    {lastGroupSize !== 0 && options.staggerGroupSize < printerCount
                      ? ` (${t('printModal.staggerLastGroup', 'last group: {{count}}', { count: lastGroupSize })})`
                      : ''}
                    {groupCount > 1
                      ? ` (${t('printModal.staggerTotal', 'total: {{minutes}} min', { minutes: totalMinutes })})`
                      : ''}
                  </p>
                );
              })()}
            </div>
          )}
        </div>
      )}

      {/* Help text */}
      <p className="text-xs text-bambu-gray">
        {options.scheduleType === 'asap'
          ? t('printModal.helpAsap')
          : options.scheduleType === 'scheduled'
          ? t('printModal.helpSchedule')
          : t('printModal.helpQueue')}
      </p>
    </div>
  );
}
