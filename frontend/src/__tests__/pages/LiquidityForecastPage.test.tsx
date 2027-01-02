/**
 * The liquidity forecast (#641): the expected payment curve per currency, the
 * horizon switch that narrows the request, the export the planning hands over,
 * and the overdue note that keeps an overdue invoice from being read as a future
 * payment.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import i18n from '../../i18n';
import { LiquidityForecastPage } from '../../pages/LiquidityForecastPage';
import { server } from '../mocks/server';
import { render } from '../utils';

const { downloadTextFile } = vi.hoisted(() => ({ downloadTextFile: vi.fn() }));

vi.mock('../../utils/clipboard', async () => {
  const actual = await vi.importActual<typeof import('../../utils/clipboard')>('../../utils/clipboard');
  return { ...actual, downloadTextFile };
});

const euroForecast = {
  currency: 'EUR',
  item_count: 3,
  open_total: '340.00',
  overdue_total: '120.00',
  overdue_item_count: 1,
  overdue_within_horizon: '120.00',
  overdue_beyond_horizon: '0.00',
  expected_within_horizon: '200.00',
  expected_beyond_horizon: '20.00',
  no_due_date_total: '0.00',
  no_due_date_count: 0,
  payment_behaviour_applied: false,
  shifted_item_count: 0,
  payments: { paid_amount: '19.00', discount_total: '0.00' },
  buckets: [
    {
      index: 0,
      start_date: '2027-01-05',
      end_date: '2027-01-11',
      item_count: 2,
      open_amount: '220.00',
      overdue_amount: '120.00',
      shifted_item_count: 0,
    },
    {
      index: 1,
      start_date: '2027-01-12',
      end_date: '2027-01-18',
      item_count: 1,
      open_amount: '100.00',
      overdue_amount: '0.00',
      shifted_item_count: 0,
    },
  ],
};

type ForecastOverrides = {
  horizon_days?: number;
  payments_included?: boolean;
  item_count?: number;
  currencies?: unknown[];
};

function forecast(overrides: ForecastOverrides = {}) {
  const currencies = overrides.currencies ?? [euroForecast];
  return {
    as_of: '2027-01-05',
    bucket_days: 7,
    horizon_days: 90,
    payments_included: true,
    item_count: currencies.length,
    ...overrides,
    currencies,
  };
}

afterEach(() => {
  server.resetHandlers();
  vi.restoreAllMocks();
});

describe('LiquidityForecastPage', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
  });

  it('shows the totals, the weekly buckets and the overdue note', async () => {
    server.use(
      http.get('*/commercial-documents/liquidity-forecast', () =>
        HttpResponse.json(forecast({ item_count: 3 })),
      ),
    );

    render(<LiquidityForecastPage />);

    expect(await screen.findByText('340.00 EUR')).toBeInTheDocument();
    expect(screen.getByText('200.00 EUR')).toBeInTheDocument();
    expect(screen.getByText('20.00 EUR')).toBeInTheDocument();
    expect(screen.getByText('05.01 – 11.01')).toBeInTheDocument();
    expect(screen.getByText('12.01 – 18.01')).toBeInTheDocument();
    expect(screen.getAllByText('120.00 EUR').length).toBeGreaterThan(0);
    // What is expected in a week never repeats the overdue part of that week.
    expect(screen.getAllByText('100.00 EUR').length).toBe(2);
    expect(screen.queryByText('220.00 EUR')).not.toBeInTheDocument();
    expect(screen.getByText('1 overdue')).toBeInTheDocument();
    expect(screen.getByText(/Overdue money is already past its due date/)).toBeInTheDocument();
    expect(screen.getByText(/Already paid/)).toBeInTheDocument();
    expect(screen.getByText(/3 documents/)).toBeInTheDocument();
  });

  it('asks for the shorter horizon when the switch is used', async () => {
    const horizons: string[] = [];
    server.use(
      http.get('*/commercial-documents/liquidity-forecast', ({ request }) => {
        const horizon = new URL(request.url).searchParams.get('horizon_days') ?? '';
        horizons.push(horizon);
        if (horizon === '30') {
          return HttpResponse.json(
            forecast({ horizon_days: 30, currencies: [{ ...euroForecast, open_total: '199.00' }] }),
          );
        }
        return HttpResponse.json(forecast());
      }),
    );

    render(<LiquidityForecastPage />);
    await screen.findByText('340.00 EUR');

    await userEvent.click(screen.getByRole('button', { name: '30 days' }));

    expect(await screen.findByText('199.00 EUR')).toBeInTheDocument();
    await waitFor(() => expect(horizons).toContain('30'));
    expect(screen.getByRole('button', { name: '30 days' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('keeps two currencies on their own line instead of adding them up', async () => {
    server.use(
      http.get('*/commercial-documents/liquidity-forecast', () =>
        HttpResponse.json(
          forecast({
            currencies: [
              euroForecast,
              {
                ...euroForecast,
                currency: 'USD',
                open_total: '200.00',
                expected_within_horizon: '150.00',
                buckets: [],
              },
            ],
          }),
        ),
      ),
    );

    render(<LiquidityForecastPage />);

    expect(await screen.findByText('340.00 EUR')).toBeInTheDocument();
    expect(screen.getByText('200.00 USD')).toBeInTheDocument();
    expect(screen.queryByText('540.00 EUR')).not.toBeInTheDocument();
  });

  it('names the missing payment permission instead of hiding the curve', async () => {
    server.use(
      http.get('*/commercial-documents/liquidity-forecast', () =>
        HttpResponse.json(
          forecast({
            payments_included: false,
            currencies: [{ ...euroForecast, payments: null }],
          }),
        ),
      ),
    );

    render(<LiquidityForecastPage />);

    expect(await screen.findByText('340.00 EUR')).toBeInTheDocument();
    expect(screen.getByText('Payment figures need the payment permission.')).toBeInTheDocument();
    expect(screen.queryByText(/Already paid/)).not.toBeInTheDocument();
  });

  it('names the payment history and the overdue money the horizon cuts off', async () => {
    server.use(
      http.get('*/commercial-documents/liquidity-forecast', () =>
        HttpResponse.json(
          forecast({
            currencies: [
              {
                ...euroForecast,
                overdue_within_horizon: '70.00',
                overdue_beyond_horizon: '50.00',
                payment_behaviour_applied: true,
                shifted_item_count: 2,
              },
            ],
          }),
        ),
      ),
    );

    render(<LiquidityForecastPage />);

    expect(await screen.findByText('2 documents planned from payment history')).toBeInTheDocument();
    expect(
      screen.getByText('Overdue, expected only after the horizon: 50.00 EUR'),
    ).toBeInTheDocument();
  });

  it('hands the bucket table over as CSV, named after the as-of date and the horizon', async () => {
    server.use(
      http.get('*/commercial-documents/liquidity-forecast', () =>
        HttpResponse.json(forecast({ item_count: 3 })),
      ),
    );

    render(<LiquidityForecastPage />);
    await screen.findByText('340.00 EUR');

    await userEvent.click(screen.getByRole('button', { name: 'Export CSV' }));

    expect(downloadTextFile).toHaveBeenCalled();
    const [text, filename, mimeType] = downloadTextFile.mock.lastCall as [string, string, string];
    expect(filename).toBe('liquidity-forecast-2027-01-05-90d.csv');
    expect(mimeType).toBe('text/csv');
    // The columns speak the language of the page, not a fixed English list.
    expect(text.split('\r\n')[0]).toContain('"From experience"');
    // 220.00 open with 120.00 overdue leaves 100.00 expected in that week.
    expect(text).toContain('"EUR","2027-01-05 – 2027-01-11","2","120.00","100.00","0"');
  });

  it('opens the print dialog instead of a second PDF pipeline', async () => {
    const print = vi.spyOn(window, 'print').mockImplementation(() => {});
    server.use(
      http.get('*/commercial-documents/liquidity-forecast', () =>
        HttpResponse.json(forecast({ item_count: 3 })),
      ),
    );

    render(<LiquidityForecastPage />);
    await screen.findByText('340.00 EUR');

    await userEvent.click(screen.getByRole('button', { name: 'Print / PDF' }));

    expect(print).toHaveBeenCalledTimes(1);
  });

  it('says so when no open item is left to forecast', async () => {
    server.use(
      http.get('*/commercial-documents/liquidity-forecast', () =>
        HttpResponse.json(forecast({ item_count: 0, currencies: [] })),
      ),
    );

    render(<LiquidityForecastPage />);

    expect(await screen.findByText('No open items to forecast.')).toBeInTheDocument();
  });
});
