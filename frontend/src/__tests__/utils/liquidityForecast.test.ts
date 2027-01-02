import { describe, expect, it } from 'vitest';

import type {
  LiquidityBucket,
  LiquidityCurrencyForecast,
  LiquidityForecast,
} from '../../api/documentManagement';
import {
  liquidityForecastCsv,
  liquidityForecastFileName,
  scheduledAmount,
} from '../../utils/liquidityForecast';

const labels = {
  currency: 'Currency',
  period: 'Period',
  items: 'Documents',
  overdue: 'Overdue',
  expected: 'Expected',
  fromExperience: 'From experience',
};

const firstWeek: LiquidityBucket = {
  index: 0,
  start_date: '2026-07-20',
  end_date: '2026-07-26',
  item_count: 1,
  open_amount: '119.00',
  overdue_amount: '119.00',
  shifted_item_count: 0,
};

const secondWeek: LiquidityBucket = {
  index: 1,
  start_date: '2026-07-27',
  end_date: '2026-08-02',
  item_count: 1,
  open_amount: '100.00',
  overdue_amount: '0.00',
  shifted_item_count: 1,
};

const eur: LiquidityCurrencyForecast = {
  currency: 'EUR',
  item_count: 2,
  open_total: '219.00',
  overdue_total: '119.00',
  overdue_item_count: 1,
  overdue_within_horizon: '119.00',
  overdue_beyond_horizon: '0.00',
  expected_within_horizon: '100.00',
  expected_beyond_horizon: '0.00',
  no_due_date_total: '0.00',
  no_due_date_count: 0,
  payment_behaviour_applied: true,
  shifted_item_count: 1,
  payments: { paid_amount: '7.00', discount_total: '1.00' },
  buckets: [firstWeek, secondWeek],
};

const forecast: LiquidityForecast = {
  as_of: '2026-07-20',
  horizon_days: 90,
  bucket_days: 7,
  payments_included: true,
  item_count: 2,
  currencies: [eur],
};

describe('liquidityForecastCsv', () => {
  it('writes one row per week and keeps the overdue part out of the expected column', () => {
    const lines = liquidityForecastCsv(forecast, labels).split('\r\n');

    expect(lines[0]).toBe('"Currency","Period","Documents","Overdue","Expected","From experience"');
    expect(lines[1]).toBe('"EUR","2026-07-20 – 2026-07-26","1","119.00","0.00","0"');
    expect(lines[2]).toBe('"EUR","2026-07-27 – 2026-08-02","1","0.00","100.00","1"');
    expect(lines).toHaveLength(3);
  });

  it('lists currencies next to each other and never adds them up', () => {
    const usd: LiquidityCurrencyForecast = { ...eur, currency: 'USD', open_total: '500.00' };
    const lines = liquidityForecastCsv({ ...forecast, currencies: [eur, usd] }, labels).split('\r\n');

    expect(lines).toHaveLength(5);
    expect(lines.filter((line) => line.startsWith('"EUR"'))).toHaveLength(2);
    expect(lines.filter((line) => line.startsWith('"USD"'))).toHaveLength(2);
    expect(lines.some((line) => line.includes('719.00'))).toBe(false);
  });

  it('carries no payment shares, because they belong to a currency and not to a week', () => {
    const lines = liquidityForecastCsv(forecast, labels).split('\r\n');
    const columnCount = lines[0].split(',').length;

    expect(columnCount).toBe(6);
    for (const line of lines) {
      expect(line.split(',')).toHaveLength(columnCount);
    }
    // The paid and discount amounts of the currency must not leak into a week.
    expect(lines.join('\n')).not.toContain('"7.00"');
    expect(lines.join('\n')).not.toContain('"1.00"');
  });

  it('names the as-of date and the horizon in the file name', () => {
    expect(liquidityForecastFileName({ ...forecast, horizon_days: 180 })).toBe(
      'liquidity-forecast-2026-07-20-180d.csv',
    );
  });
});

describe('scheduledAmount', () => {
  it('takes the overdue part out of the bucket', () => {
    expect(scheduledAmount({ ...firstWeek, open_amount: '220.00', overdue_amount: '120.00' })).toBe(100);
  });

  it('never reports a negative expectation', () => {
    expect(scheduledAmount({ ...firstWeek, open_amount: '100.00', overdue_amount: '120.00' })).toBe(0);
  });
});
