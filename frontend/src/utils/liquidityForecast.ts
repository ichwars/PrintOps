import type { LiquidityBucket, LiquidityForecast } from '../api/documentManagement';
import { formatSpreadsheetCsvCell } from './spreadsheetCsv';

/** The amount still expected after the overdue part of the bucket is taken out. */
export function scheduledAmount(bucket: LiquidityBucket): number {
  return Math.max(Number(bucket.open_amount) - Number(bucket.overdue_amount), 0);
}

/** Column names the export borrows from the interface, so it speaks the user's language. */
export interface LiquidityForecastCsvLabels {
  currency: string;
  period: string;
  items: string;
  overdue: string;
  expected: string;
  fromExperience: string;
}

/**
 * The bucket table as CSV: one row per currency and one per week.
 *
 * Payment shares stay out on purpose. They are a figure per currency, not per
 * week; repeating them on every row would let a spreadsheet sum the same money
 * several times. Currencies never share a row either, and no row adds them up.
 */
export function liquidityForecastCsv(
  forecast: LiquidityForecast,
  labels: LiquidityForecastCsvLabels,
): string {
  const header = [
    labels.currency,
    labels.period,
    labels.items,
    labels.overdue,
    labels.expected,
    labels.fromExperience,
  ];
  const rows = forecast.currencies.flatMap((entry) =>
    entry.buckets.map((bucket) => [
      entry.currency,
      `${bucket.start_date} – ${bucket.end_date}`,
      bucket.item_count,
      bucket.overdue_amount,
      scheduledAmount(bucket).toFixed(2),
      bucket.shifted_item_count,
    ]),
  );
  return [header, ...rows].map((row) => row.map(formatSpreadsheetCsvCell).join(',')).join('\r\n');
}

/** A file name that names the as-of date and the horizon, so two exports never collide. */
export function liquidityForecastFileName(forecast: LiquidityForecast): string {
  return `liquidity-forecast-${forecast.as_of}-${forecast.horizon_days}d.csv`;
}
