import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { HandCoins, RefreshCw } from 'lucide-react';
import { Link } from 'react-router';

import { documentManagementApi, type OpenItem } from '../api/documentManagement';
import { Button } from '../components/Button';
import { dashboardStyles } from '../components/dashboardStyles';
import {
  OrderHeader,
  OrderStatus,
  OrderTable,
  OrderTableRow,
  orderPageClass,
  orderPanelClass,
} from '../components/orders/OrderLayout';
import { Checkbox } from '../components/ui';
import { tableBodyCellClass, tableHeaderClass, tableHeaderRowClass, tableIdentifierClass } from '../components/ui/tableStyles';

/** Overdue items first, then the ones due soonest. */
function sortByDue(left: OpenItem, right: OpenItem): number {
  const leftDue = left.due_date ?? '9999-12-31';
  const rightDue = right.due_date ?? '9999-12-31';
  return leftDue.localeCompare(rightDue) || (left.document_number ?? '').localeCompare(right.document_number ?? '');
}

const STATUS_TONE: Record<string, 'danger' | 'warning' | 'positive' | 'neutral'> = {
  unpaid: 'warning',
  partially_paid: 'warning',
  paid: 'positive',
  overpaid: 'positive',
  written_off: 'neutral',
  not_applicable: 'neutral',
};

/**
 * What customers still owe, per document and per customer (#640).
 *
 * Read-only on purpose: a payment is recorded where it is decided - in the
 * document dialog or through the bank statement confirmation - so this view can
 * never book money by itself.
 */
export function ReceivablesPage() {
  const { t } = useTranslation();
  const text = (key: string) => t(`orders.runtimeDomain.openItems.${key}`);
  const [overdueOnly, setOverdueOnly] = useState(false);

  const openItems = useQuery({
    queryKey: ['commercial-documents', 'open-items', overdueOnly],
    queryFn: () => documentManagementApi.listOpenItems({ overdueOnly }),
  });
  const byCustomer = useQuery({
    queryKey: ['commercial-documents', 'open-items-by-customer', overdueOnly],
    queryFn: () => documentManagementApi.listOpenItemsByCustomer({ overdueOnly }),
  });

  const items = useMemo(() => [...(openItems.data?.items ?? [])].sort(sortByDue), [openItems.data]);
  const totals = openItems.data?.totals ?? [];

  return (
    <div className={orderPageClass}>
      <OrderHeader icon={HandCoins} title={text('title')} description={text('description')}>
        <Link to="/orders/liquidity" className="text-sm text-bambu-green hover:underline">
          {text('liquidity')}
        </Link>
        <Button
          variant="secondary"
          onClick={() => void Promise.all([openItems.refetch(), byCustomer.refetch()])}
          loading={openItems.isFetching || byCustomer.isFetching}
        >
          <RefreshCw aria-hidden="true" size={16} />
          {text('refresh')}
        </Button>
      </OrderHeader>

      <div className="flex flex-wrap items-center gap-4">
        <Checkbox
          label={text('overdueOnly')}
          checked={overdueOnly}
          onCheckedChange={setOverdueOnly}
        />
        {openItems.data && (
          <p className="text-sm text-table-secondary">
            {text('asOf')} {openItems.data.as_of} · {openItems.data.item_count} {text('items')}
          </p>
        )}
      </div>

      {openItems.isLoading && <p role="status">{text('loading')}</p>}
      {openItems.isError && (
        <p role="alert">
          {text('error')}{' '}
          <Button variant="ghost" onClick={() => void openItems.refetch()}>
            {text('retry')}
          </Button>
        </p>
      )}

      {totals.length > 0 && (
        <section className={`${orderPanelClass} space-y-3`} aria-label={text('totals')}>
          <h2 className={dashboardStyles.cardTitle}>{text('totals')}</h2>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {totals.map((total) => (
              <div key={total.currency} className="rounded-lg bg-bambu-dark p-4">
                <p className="text-sm text-table-secondary">{total.currency}</p>
                <p className={dashboardStyles.metricValue}>
                  {total.open_amount} {total.currency}
                </p>
                <p className="text-xs text-amber-800 dark:text-amber-300">
                  {text('overdue')}: {total.overdue_amount} {total.currency} · {total.overdue_count} {text('overdueItems')}
                </p>
              </div>
            ))}
          </div>
        </section>
      )}

      {byCustomer.data && byCustomer.data.length > 0 && (
        <section className={`${orderPanelClass} space-y-3`} aria-label={text('byCustomer')}>
          <h2 className={dashboardStyles.cardTitle}>{text('byCustomer')}</h2>
          <ul className="space-y-2 text-sm">
            {byCustomer.data.map((entry) => (
              <li
                key={`${entry.customer_id ?? `name:${entry.customer_name ?? 'none'}`}-${entry.currency}`}
                className="flex flex-wrap items-baseline justify-between gap-2 border-t border-bambu-dark-tertiary pt-2 first:border-t-0 first:pt-0"
              >
                <span className="text-white">{entry.customer_name ?? text('noCustomer')}</span>
                <span className="tabular-nums">
                  {entry.open_amount} {entry.currency}
                  {entry.overdue_count > 0 && (
                    <span className="ml-2 text-xs text-amber-800 dark:text-amber-300">
                      {text('overdue')}: {entry.overdue_amount} {entry.currency}
                    </span>
                  )}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {openItems.data && items.length === 0 && <p className={orderPanelClass}>{text('empty')}</p>}

      {items.length > 0 && (
        <OrderTable label={text('title')}>
          <table className="w-full min-w-[900px] text-sm">
            <thead className={tableHeaderClass}>
              <tr className={tableHeaderRowClass}>
                <th scope="col">{text('number')}</th>
                <th scope="col">{text('customer')}</th>
                <th scope="col">{text('issueDate')}</th>
                <th scope="col">{text('dueDate')}</th>
                <th scope="col">{text('total')}</th>
                <th scope="col">{text('paid')}</th>
                <th scope="col">{text('open')}</th>
                <th scope="col">{text('status')}</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <OrderTableRow key={item.document_id}>
                  <td className={tableBodyCellClass}>
                    <span className={`${tableIdentifierClass} text-white`}>{item.document_number ?? '—'}</span>
                  </td>
                  <td className={tableBodyCellClass}>{item.customer_name ?? text('noCustomer')}</td>
                  <td className={`${tableBodyCellClass} whitespace-nowrap tabular-nums`}>{item.issue_date ?? '—'}</td>
                  <td className={`${tableBodyCellClass} whitespace-nowrap tabular-nums`}>{item.due_date ?? '—'}</td>
                  <td className={`${tableBodyCellClass} whitespace-nowrap text-right tabular-nums`}>
                    {item.total_amount} {item.currency}
                  </td>
                  <td className={`${tableBodyCellClass} whitespace-nowrap text-right tabular-nums`}>
                    {item.paid_amount} {item.currency}
                  </td>
                  <td className={`${tableBodyCellClass} whitespace-nowrap text-right tabular-nums text-white`}>
                    {item.open_amount} {item.currency}
                  </td>
                  <td className={tableBodyCellClass}>
                    <OrderStatus tone={STATUS_TONE[item.payment_status] ?? 'neutral'}>
                      {text(`status_${item.payment_status}`)}
                    </OrderStatus>
                    {item.overdue_days > 0 && (
                      <small className="mt-1 block text-xs text-amber-800 dark:text-amber-300">
                        {item.overdue_days} {text('daysOverdue')}
                      </small>
                    )}
                  </td>
                </OrderTableRow>
              ))}
            </tbody>
          </table>
        </OrderTable>
      )}
    </div>
  );
}
