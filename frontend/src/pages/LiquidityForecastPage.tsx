import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, Download, Printer, RefreshCw, TrendingUp } from 'lucide-react';
import { Link } from 'react-router';
import { Bar, BarChart, CartesianGrid, Legend, Tooltip, XAxis, YAxis } from 'recharts';

import {
  documentManagementApi,
  type LiquidityCurrencyForecast,
} from '../api/documentManagement';
import { Button } from '../components/Button';
import { MeasuredResponsiveContainer } from '../components/charts/MeasuredResponsiveContainer';
import { dashboardStyles } from '../components/dashboardStyles';
import { OrderHeader, OrderTable, OrderTableRow, orderPageClass, orderPanelClass } from '../components/orders/OrderLayout';
import { tableBodyCellClass, tableHeaderClass, tableHeaderRowClass } from '../components/ui/tableStyles';
import { downloadTextFile } from '../utils/clipboard';
import {
  liquidityForecastCsv,
  liquidityForecastFileName,
  scheduledAmount,
} from '../utils/liquidityForecast';

/** The horizons a clerk actually plans with: a month, a quarter, half a year. */
const HORIZONS = [30, 90, 180] as const;

const DEFAULT_HORIZON = 90;

const OVERDUE_COLOR = '#f59e0b';
const SCHEDULED_COLOR = '#00ae42';

/** A bucket edge as `dd.mm`, short enough for an axis tick. */
function dayLabel(isoDate: string): string {
  const parts = isoDate.split('-');
  return parts.length === 3 ? `${parts[2]}.${parts[1]}` : isoDate;
}

function bucketRows(forecast: LiquidityCurrencyForecast) {
  return forecast.buckets.map((bucket) => ({
    key: bucket.index,
    label: `${dayLabel(bucket.start_date)} – ${dayLabel(bucket.end_date)}`,
    overdue: Number(bucket.overdue_amount),
    scheduled: scheduledAmount(bucket),
    // The overdue part already has its own column; adding it again here would
    // imply money that is both late and on schedule.
    scheduledText: scheduledAmount(bucket).toFixed(2),
    itemCount: bucket.item_count,
    overdueAmount: bucket.overdue_amount,
  }));
}

/**
 * When the money behind the open items is expected to arrive (#641).
 *
 * Read-only like the receivables view: the curve is derived from the open items
 * on every request, so a recorded payment moves it without anyone re-planning.
 * Currencies stay on their own line because 100 EUR and 100 USD are not the same
 * money, and overdue items open the curve instead of vanishing into it.
 */
export function LiquidityForecastPage() {
  const { t } = useTranslation();
  const text = (key: string) => t(`orders.runtimeDomain.liquidity.${key}`);
  const [horizonDays, setHorizonDays] = useState<number>(DEFAULT_HORIZON);

  const forecast = useQuery({
    queryKey: ['commercial-documents', 'liquidity-forecast', horizonDays],
    queryFn: () => documentManagementApi.listLiquidityForecast({ horizonDays }),
  });

  const currencies = useMemo(() => forecast.data?.currencies ?? [], [forecast.data]);

  const exportCsv = () => {
    if (!forecast.data) return;
    const csv = liquidityForecastCsv(forecast.data, {
      currency: text('currency'),
      period: text('period'),
      items: text('items'),
      overdue: text('bucketOverdue'),
      expected: text('expected'),
      fromExperience: text('fromExperience'),
    });
    downloadTextFile(csv, liquidityForecastFileName(forecast.data), 'text/csv');
  };

  return (
    <div className={orderPageClass}>
      <OrderHeader icon={TrendingUp} title={text('title')} description={text('description')}>
        <Button variant="secondary" className="print:hidden" disabled={!forecast.data} onClick={exportCsv}>
          <Download aria-hidden="true" size={16} />
          {text('exportCsv')}
        </Button>
        <Button variant="secondary" className="print:hidden" disabled={!forecast.data} onClick={() => window.print()}>
          <Printer aria-hidden="true" size={16} />
          {text('print')}
        </Button>
        <Button
          variant="secondary"
          className="print:hidden"
          onClick={() => void forecast.refetch()}
          loading={forecast.isFetching}
        >
          <RefreshCw aria-hidden="true" size={16} />
          {text('refresh')}
        </Button>
      </OrderHeader>

      <div className="flex flex-wrap items-center gap-4">
        <div
          role="group"
          aria-label={text('horizon')}
          className="flex flex-wrap items-center gap-2 print:hidden"
        >
          <span className="text-sm text-table-secondary">{text('horizon')}</span>
          {HORIZONS.map((option) => (
            <Button
              key={option}
              size="sm"
              variant={option === horizonDays ? 'primary' : 'secondary'}
              aria-pressed={option === horizonDays}
              onClick={() => setHorizonDays(option)}
            >
              {text(`horizon_${option}`)}
            </Button>
          ))}
        </div>
        {forecast.data && (
          // Stays on the printed sheet: without it a saved PDF carries no
          // reference date and no horizon to read the totals against.
          <p className="text-sm text-table-secondary">
            {text('asOf')} {forecast.data.as_of} · {text(`horizon_${forecast.data.horizon_days}`)} ·{' '}
            {forecast.data.item_count} {text('items')}
          </p>
        )}
        <Link
          to="/orders/receivables"
          className="text-sm text-bambu-green hover:underline print:hidden"
        >
          {text('toOpenItems')}
        </Link>
      </div>

      {forecast.isLoading && <p role="status">{text('loading')}</p>}
      {forecast.isError && (
        <p role="alert">
          {text('error')}{' '}
          <Button variant="ghost" onClick={() => void forecast.refetch()}>
            {text('retry')}
          </Button>
        </p>
      )}

      {forecast.data && currencies.length === 0 && <p className={orderPanelClass}>{text('empty')}</p>}

      {currencies.map((currency) => (
        <section
          key={currency.currency}
          className={`${orderPanelClass} space-y-4`}
          aria-label={`${text('title')} ${currency.currency}`}
        >
          <h2 className={dashboardStyles.cardTitle}>
            {text('currency')} {currency.currency}
          </h2>

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-lg bg-bambu-dark p-4">
              <p className="text-sm text-table-secondary">{text('openTotal')}</p>
              <p className={dashboardStyles.metricValue}>
                {currency.open_total} {currency.currency}
              </p>
            </div>
            <div className="rounded-lg bg-bambu-dark p-4">
              <p className="text-sm text-table-secondary">{text('overdue')}</p>
              <p className={dashboardStyles.metricValue}>
                {currency.overdue_total} {currency.currency}
              </p>
              {currency.overdue_item_count > 0 && (
                <p className="flex items-center gap-1 text-xs text-amber-800 dark:text-amber-300">
                  <AlertTriangle aria-hidden="true" size={12} />
                  {currency.overdue_item_count} {text('overdueItems')}
                </p>
              )}
            </div>
            <div className="rounded-lg bg-bambu-dark p-4">
              <p className="text-sm text-table-secondary">{text('withinHorizon')}</p>
              <p className={dashboardStyles.metricValue}>
                {currency.expected_within_horizon} {currency.currency}
              </p>
            </div>
            <div className="rounded-lg bg-bambu-dark p-4">
              <p className="text-sm text-table-secondary">{text('beyondHorizon')}</p>
              <p className={dashboardStyles.metricValue}>
                {currency.expected_beyond_horizon} {currency.currency}
              </p>
            </div>
          </div>

          {currency.overdue_item_count > 0 && (
            <p className="text-sm text-amber-800 dark:text-amber-300">{text('overdueHint')}</p>
          )}
          {Number(currency.overdue_beyond_horizon) > 0 && (
            <p className="text-sm text-amber-800 dark:text-amber-300">
              {text('overdueBeyondHorizon')}: {currency.overdue_beyond_horizon} {currency.currency}
            </p>
          )}
          {currency.payment_behaviour_applied && (
            <p className="text-sm text-table-secondary">
              {currency.shifted_item_count} {text('behaviourApplied')}
            </p>
          )}
          {currency.no_due_date_count > 0 && (
            <p className="text-sm text-table-secondary">
              {text('noDueDate')}: {currency.no_due_date_total} {currency.currency} ·{' '}
              {currency.no_due_date_count} {text('items')} — {text('noDueDateHint')}
            </p>
          )}
          {currency.payments ? (
            <p className="text-sm text-table-secondary">
              {text('paid')}: {currency.payments.paid_amount} {currency.currency} · {text('discount')}:{' '}
              {currency.payments.discount_total} {currency.currency}
            </p>
          ) : (
            <p className="text-sm text-table-secondary">{text('paymentsHidden')}</p>
          )}

          <div className="h-64 min-w-0">
            <MeasuredResponsiveContainer width="100%" height="100%">
              <BarChart data={bucketRows(currency)}>
                <CartesianGrid strokeDasharray="3 3" stroke="#3d3d3d" />
                <XAxis dataKey="label" stroke="#9ca3af" tick={{ fontSize: 12 }} interval="preserveStartEnd" />
                <YAxis stroke="#9ca3af" tick={{ fontSize: 12 }} width={80} />
                <Tooltip
                  formatter={(value, name) => `${Number(value ?? 0).toFixed(2)} ${currency.currency} — ${String(name)}`}
                />
                <Legend />
                <Bar dataKey="overdue" name={text('bucketOverdue')} stackId="cash" fill={OVERDUE_COLOR} />
                <Bar dataKey="scheduled" name={text('bucketScheduled')} stackId="cash" fill={SCHEDULED_COLOR} />
              </BarChart>
            </MeasuredResponsiveContainer>
          </div>

          <OrderTable label={`${text('buckets')} ${currency.currency}`}>
            <table className="w-full min-w-[640px] text-sm">
              <thead className={tableHeaderClass}>
                <tr className={tableHeaderRowClass}>
                  <th scope="col">{text('period')}</th>
                  <th scope="col">{text('items')}</th>
                  <th scope="col">{text('bucketOverdue')}</th>
                  <th scope="col">{text('expected')}</th>
                </tr>
              </thead>
              <tbody>
                {bucketRows(currency).map((row) => (
                  <OrderTableRow key={row.key}>
                    <td className={`${tableBodyCellClass} whitespace-nowrap tabular-nums text-white`}>{row.label}</td>
                    <td className={`${tableBodyCellClass} tabular-nums`}>{row.itemCount}</td>
                    <td className={`${tableBodyCellClass} whitespace-nowrap text-right tabular-nums`}>
                      {row.overdueAmount} {currency.currency}
                    </td>
                    <td className={`${tableBodyCellClass} whitespace-nowrap text-right tabular-nums text-white`}>
                      {row.scheduledText} {currency.currency}
                    </td>
                  </OrderTableRow>
                ))}
              </tbody>
            </table>
          </OrderTable>
        </section>
      ))}
    </div>
  );
}
