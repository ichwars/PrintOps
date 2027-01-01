import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';

import { api } from '../../api/client';
import type { CustomerHistoryEntry, CustomerHistoryKind } from '../../api/client/types/customerFile';
import { TextField } from '../ui';
import { TablePagination } from '../ui/TablePagination';
import { OrderStatus, OrderTable, OrderTableRow } from './OrderLayout';
import { tableBodyCellClass, tableHeaderClass, tableHeaderRowClass, tableIdentifierClass } from '../ui/tableStyles';

const PAGE_SIZES = [15, 25, 50, 100];

const kindTone = (kind: CustomerHistoryKind) =>
  kind === 'print_run' ? 'neutral' : kind === 'order' ? 'positive' : 'warning';

export function CustomerHistoryTab({ customerId }: { customerId: number }) {
  const { t } = useTranslation();
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const [pageSize, setPageSize] = useState(25);

  const history = useQuery({
    queryKey: ['customer-history', customerId, search, offset, pageSize],
    queryFn: () => api.getCustomerHistory(customerId, { search, limit: pageSize, offset }),
  });

  const items: CustomerHistoryEntry[] = history.data?.items ?? [];
  const total = history.data?.total ?? 0;
  const kindLabel = (kind: CustomerHistoryKind) => t(`orders.customerFile.kinds.${kind}`);

  return (
    <div className="min-w-0 space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <TextField
          type="search"
          value={search}
          placeholder={t('orders.customerFile.history.search')}
          aria-label={t('orders.customerFile.history.search')}
          className="w-64 text-sm"
          onChange={(event) => {
            setOffset(0);
            setSearch(event.target.value);
          }}
        />
        <p className="text-xs text-table-secondary">{t('orders.customerFile.history.legend')}</p>
      </div>

      {history.data?.truncated && (
        <p role="status" className="rounded-md bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-300">
          {t('orders.customerFile.history.truncated')}
        </p>
      )}

      {history.isError && (
        <p role="alert" className="text-sm text-red-700 dark:text-red-300">
          {t('common.errorLoading')}
        </p>
      )}
      {!history.isLoading && !history.isError && items.length === 0 && (
        <p className="text-sm text-table-secondary">{t('orders.customerFile.history.empty')}</p>
      )}

      {items.length > 0 && (
        <OrderTable
          label={t('orders.customerFile.title')}
          footer={(
            <TablePagination
              total={total}
              offset={offset}
              pageSize={pageSize}
              sizes={PAGE_SIZES}
              busy={history.isPlaceholderData}
              onOffsetChange={setOffset}
              onPageSizeChange={(value) => {
                setOffset(0);
                setPageSize(value);
              }}
            />
          )}
        >
          <table aria-busy={history.isPlaceholderData || undefined} className="w-full min-w-[720px] text-sm">
            <thead className={tableHeaderClass}>
              <tr className={tableHeaderRowClass}>
                <th scope="col" className="px-4 py-3">{t('common.date')}</th>
                <th scope="col" className="px-4 py-3">{t('orders.customerFile.history.kind')}</th>
                <th scope="col" className="px-4 py-3">{t('orders.customerFile.history.reference')}</th>
                <th scope="col" className="px-4 py-3">{t('common.status')}</th>
                <th scope="col" className="px-4 py-3 text-right">{t('orders.customerFile.history.amount')}</th>
              </tr>
            </thead>
            <tbody>
              {items.map((entry) => (
                <OrderTableRow
                  key={`${entry.kind}-${entry.id}`}
                  onOpen={() => {
                    window.location.assign(entry.target_path);
                  }}
                >
                  <td className={tableBodyCellClass}>{entry.occurred_on}</td>
                  <td className={tableBodyCellClass}>
                    <OrderStatus tone={kindTone(entry.kind)}>{kindLabel(entry.kind)}</OrderStatus>
                  </td>
                  <td className={tableBodyCellClass}>
                    <span className={tableIdentifierClass}>{entry.reference ?? '—'}</span>
                    {entry.label !== '' && entry.reference !== entry.label && (
                      <span className="block text-xs text-table-secondary">{entry.label}</span>
                    )}
                  </td>
                  <td className={tableBodyCellClass}>{entry.status}</td>
                  <td className={`${tableBodyCellClass} text-right`}>
                    {entry.amount === null ? '—' : `${entry.amount} ${entry.currency ?? ''}`.trim()}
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
