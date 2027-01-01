import { useState } from 'react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router';

import { api } from '../../api/client';
import type { BatchInvoiceCandidate } from '../../api/client/types/customerFile';
import { formatMoney } from '../../utils/calculationFormatting';
import { Button, Checkbox, Modal } from '../ui';

const COPY_KEY = 'orders.customerFile.batchInvoice';

/** Sum in cents so three two-digit amounts cannot drift into 106.49999999. */
function sumCents(values: readonly string[]): number {
  return values.reduce((total, value) => total + Math.round(Number(value) * 100), 0) / 100;
}

export function BatchInvoiceDialog({ customerId, onClose }: { customerId: number; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const locale = i18n.resolvedLanguage ?? i18n.language;
  const queryClient = useQueryClient();
  const [deselected, setDeselected] = useState<Record<number, boolean>>({});

  const preview = useQuery({
    queryKey: ['customer-batch-invoice', customerId],
    queryFn: () => api.getBatchInvoicePreview(customerId),
  });
  const create = useMutation({
    mutationFn: (orderIds: number[]) => api.createBatchInvoice(customerId, { order_ids: orderIds }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['customer-history', customerId] });
    },
  });

  const text = (key: string) => t(`${COPY_KEY}.${key}`);
  const candidates = preview.data?.candidates ?? [];
  const billable = candidates.filter((candidate) => candidate.billable);
  const chosen = billable.filter((candidate) => !deselected[candidate.order_id]);
  const currency = preview.data?.currency ?? 'EUR';
  const total = sumCents(chosen.map((candidate) => candidate.net_amount));
  const draft = create.data;

  const orderLabel = (candidate: BatchInvoiceCandidate) =>
    `${candidate.order_number} · ${candidate.ordered_on} · ${formatMoney(candidate.net_amount, locale, currency)}`;

  const toggle = (candidate: BatchInvoiceCandidate, checked: boolean) =>
    setDeselected((current) => {
      const next = { ...current };
      if (checked) delete next[candidate.order_id];
      else next[candidate.order_id] = true;
      return next;
    });

  return (
    <Modal
      open
      title={text('title')}
      description={text('subtitle')}
      closeLabel={t('common.close')}
      onClose={onClose}
      footer={
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-sm text-table-secondary">
            {text('selection')}:{' '}
            <span data-testid="batch-invoice-total" className="text-white">
              {formatMoney(total, locale, currency)}
            </span>
          </p>
          <div className="flex items-center gap-2">
            {draft && (
              <Link to={draft.target_path} className="text-sm font-medium text-accent-foreground hover:underline">
                {text('openDraft')}
              </Link>
            )}
            <Button variant="secondary" onClick={onClose}>
              {t('common.close')}
            </Button>
            <Button
              disabled={chosen.length === 0 || create.isPending || draft !== undefined}
              loading={create.isPending}
              onClick={() => create.mutate(chosen.map((candidate) => candidate.order_id))}
            >
              {create.isPending ? text('creating') : text('create')}
            </Button>
          </div>
        </div>
      }
    >
      <div className="space-y-3">
        {preview.isError && (
          <p role="alert" className="text-sm text-red-700 dark:text-red-300">
            {t('common.errorLoading')}
          </p>
        )}
        {preview.isLoading && <p className="text-sm text-table-secondary">{t('common.loading')}</p>}

        {draft && (
          <div role="status" className="rounded-lg border border-bambu-dark-tertiary p-3 text-sm">
            <p className="text-white">
              {text('created')}: #{draft.document_id} · {text('positions')}: {draft.line_count} ·{' '}
              {formatMoney(draft.total_amount, locale, draft.currency)}
            </p>
            <p className="text-xs text-table-secondary">{text('createdHint')}</p>
          </div>
        )}

        {create.isError && (
          <p role="alert" className="text-sm text-red-700 dark:text-red-300">
            {text('createFailed')}
          </p>
        )}

        {preview.data?.truncated && (
          <p role="status" className="rounded-md bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-300">
            {text('truncated')}
          </p>
        )}

        {!preview.isLoading && !preview.isError && candidates.length === 0 && (
          <p className="text-sm text-table-secondary">{text('empty')}</p>
        )}

        {candidates.length > 0 && (
          <ul className="space-y-1">
            {candidates.map((candidate) => (
              <li
                key={candidate.order_id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-bambu-dark-tertiary px-3 py-2"
              >
                <Checkbox
                  checked={candidate.billable && !deselected[candidate.order_id]}
                  disabled={!candidate.billable || draft !== undefined}
                  ariaLabel={candidate.order_number}
                  label={orderLabel(candidate)}
                  onCheckedChange={(checked) => toggle(candidate, checked)}
                />
                {!candidate.billable && (
                  <span className="text-xs text-amber-800 dark:text-amber-300">
                    {text('notBillable')}: {t(`${COPY_KEY}.reasons.${candidate.reason ?? 'no_lines'}`)}
                  </span>
                )}
                {candidate.billable && (
                  <span className="text-xs text-table-secondary">
                    {text('positions')}: {candidate.lines.length}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Modal>
  );
}
