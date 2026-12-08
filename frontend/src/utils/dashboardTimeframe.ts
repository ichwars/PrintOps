import { localDateKey } from './date';

export type TimeframePreset = 'today' | 'this-week' | 'this-month' | 'last-7' | 'last-30' | 'last-90' | 'this-year' | 'all-time' | 'custom' | 'last-365';

export interface TimeframeState {
  preset: TimeframePreset;
  dateFrom: string | undefined; // YYYY-MM-DD
  dateTo: string | undefined;   // YYYY-MM-DD
}

export function computeDateRange(preset: TimeframePreset, now = new Date()): { dateFrom?: string; dateTo?: string } {
  const y = now.getFullYear(), m = now.getMonth(), d = now.getDate();
  const todayStr = localDateKey(now);

  switch (preset) {
    case 'today':
      return { dateFrom: todayStr, dateTo: todayStr };
    case 'this-week': {
      const day = now.getDay();
      const start = new Date(y, m, d - (day === 0 ? 6 : day - 1));
      return { dateFrom: localDateKey(start), dateTo: todayStr };
    }
    case 'this-month':
      return { dateFrom: localDateKey(new Date(y, m, 1)), dateTo: todayStr };
    case 'last-7':
      return { dateFrom: localDateKey(new Date(y, m, d - 6)), dateTo: todayStr };
    case 'last-30':
      return { dateFrom: localDateKey(new Date(y, m, d - 29)), dateTo: todayStr };
    case 'last-90':
      return { dateFrom: localDateKey(new Date(y, m, d - 89)), dateTo: todayStr };
    case 'last-365':
      return { dateFrom: localDateKey(new Date(y, m, d - 364)), dateTo: todayStr };
    case 'this-year':
      return { dateFrom: localDateKey(new Date(y, 0, 1)), dateTo: todayStr };
    case 'all-time':
      return { dateFrom: undefined, dateTo: undefined };
    case 'custom':
      return {};
  }
}

export const TIMEFRAME_PRESETS = [
  'today', 'this-week', 'this-month',
  'last-7', 'last-30', 'last-90',
  'this-year', 'all-time',
] as const;

export function effectiveDateRange(timeframe: TimeframeState, now?: Date) {
  return timeframe.preset === 'custom'
    ? { dateFrom: timeframe.dateFrom, dateTo: timeframe.dateTo }
    : computeDateRange(timeframe.preset, now);
}

export function isTimeframePreset(value: string | null): value is TimeframePreset {
  return TIMEFRAME_PRESETS.some(preset => preset === value) || value === 'custom' || value === 'last-365';
}
