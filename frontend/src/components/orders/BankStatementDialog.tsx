import { useMemo, useState } from 'react';
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Upload } from 'lucide-react';

import { bankingApi, type BankTransaction } from '../../api/banking';
import { documentManagementApi, type OpenItem } from '../../api/documentManagement';
import { Button } from '../ui/Button';
import { FileInput } from '../ui/FileInput';
import { Modal } from '../ui/Modal';
import { Select } from '../ui/Select';
import { tableBodyCellClass, tableHeaderClass, tableHeaderRowClass } from '../ui/tableStyles';

const PAGE_SIZE = 50;

const STATUS_TONE: Record<string, string> = {
  proposed: 'text-amber-800 dark:text-amber-300',
  unmatched: 'text-red-700 dark:text-red-300',
  confirmed: 'text-bambu-green',
};

/**
 * Import a CAMT statement and confirm the payments it proposes.
 *
 * The import never books anything: it proposes an invoice per credit, and only the
 * confirmation in this window records the payment (#640). An entry without a
 * proposal stays visible so it can be assigned by hand or left for later.
 *
 * The picker offers the open items, not raw ids: the statement names an invoice
 * number, so the number is what a clerk can match and verify. It lists every
 * payable document, which is also what the confirmation endpoint accepts.
 */
export function BankStatementDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const text = (key: string) => t(`orders.runtimeDomain.bankStatement.${key}`);
  const [file, setFile] = useState<File | null>(null);
  const [statusFilter, setStatusFilter] = useState('');
  const [documentIds, setDocumentIds] = useState<Record<number, string>>({});

  const transactions = useInfiniteQuery({
    queryKey: ['bank-transactions', statusFilter],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      bankingApi.list({ status: statusFilter || undefined, limit: PAGE_SIZE, offset: pageParam }),
    getNextPageParam: (lastPage, _pages, lastOffset) =>
      lastPage.length === PAGE_SIZE ? lastOffset + PAGE_SIZE : undefined,
  });
  const entries = useMemo(
    () => transactions.data?.pages.flat() ?? [],
    [transactions.data],
  );

  const openItems = useQuery({
    queryKey: ['commercial-documents', 'open-items'],
    queryFn: () => documentManagementApi.listOpenItems(),
  });
  const payable = useMemo(
    () => new Map<number, OpenItem>((openItems.data?.items ?? []).map((item) => [item.document_id, item])),
    [openItems.data],
  );
  const invoiceOptions = useMemo(
    () =>
      (openItems.data?.items ?? []).map((item) => ({
        value: String(item.document_id),
        label: [item.document_number ?? `#${item.document_id}`, item.customer_name, `${item.open_amount} ${item.currency}`]
          .filter(Boolean)
          .join(' · '),
      })),
    [openItems.data],
  );

  const importStatement = useMutation({
    mutationFn: (statement: File) => bankingApi.importStatement(statement),
    onSuccess: async () => {
      setFile(null);
      // The import answers with its own rows; the list is the same data, so reload it.
      await queryClient.invalidateQueries({ queryKey: ['bank-transactions'] });
    },
  });
  const confirm = useMutation({
    mutationFn: ({ id, documentId }: { id: number; documentId: number }) =>
      bankingApi.confirm(id, { document_id: documentId }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['bank-transactions'] });
      await queryClient.invalidateQueries({ queryKey: ['commercial-documents'] });
    },
  });

  const documentIdFor = (entry: BankTransaction) =>
    documentIds[entry.id] ?? (entry.proposed_document_id ? String(entry.proposed_document_id) : '');
  const invoiceLabel = (documentId: number | null) => {
    if (documentId === null) return null;
    const item = payable.get(documentId);
    return item ? item.document_number ?? `#${documentId}` : `#${documentId}`;
  };

  return (
    <Modal
      open
      onClose={onClose}
      title={text('title')}
      description={text('description')}
      closeLabel={text('close')}
      className="max-w-5xl"
      footer={<Button variant="secondary" onClick={onClose}>{text('close')}</Button>}
    >
      <div className="space-y-4">
        <div className="flex flex-wrap items-end gap-3">
          <FileInput
            accept=".xml,.camt,application/xml,text/xml"
            aria-label={text('file')}
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
          />
          <Button
            variant="primary"
            loading={importStatement.isPending}
            disabled={!file}
            onClick={() => file && importStatement.mutate(file)}
          >
            <Upload aria-hidden="true" size={16} />
            {text('import')}
          </Button>
          <Select
            className="w-full sm:w-56"
            label={text('filter')}
            value={statusFilter}
            options={[
              { value: '', label: text('filterAll') },
              { value: 'proposed', label: text('status_proposed') },
              { value: 'unmatched', label: text('status_unmatched') },
              { value: 'confirmed', label: text('status_confirmed') },
            ]}
            onValueChange={setStatusFilter}
          />
        </div>

        {importStatement.isError && (
          <p role="alert" className="text-sm text-red-700 dark:text-red-300">
            {importStatement.error instanceof Error ? importStatement.error.message : text('importFailed')}
          </p>
        )}
        {importStatement.data && (
          <p role="status" className="text-sm text-table-secondary">
            {t('orders.runtimeDomain.bankStatement.importedSummary', {
              imported: importStatement.data.imported,
              duplicates: importStatement.data.duplicates,
              proposed: importStatement.data.proposed,
              unmatched: importStatement.data.unmatched,
            })}
          </p>
        )}
        {confirm.isError && (
          <p role="alert" className="text-sm text-red-700 dark:text-red-300">
            {confirm.error instanceof Error ? confirm.error.message : text('confirmFailed')}
          </p>
        )}

        {transactions.isLoading && <p role="status">{text('loading')}</p>}
        {transactions.isError && (
          <p role="alert">
            {text('loadFailed')}{' '}
            <Button variant="ghost" onClick={() => void transactions.refetch()}>
              {text('retry')}
            </Button>
          </p>
        )}
        {entries.length === 0 && !transactions.isLoading && !importStatement.data && <p>{text('empty')}</p>}

        {entries.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[880px] text-sm" aria-label={text('title')}>
              <thead className={tableHeaderClass}>
                <tr className={tableHeaderRowClass}>
                  <th scope="col">{text('bookedOn')}</th>
                  <th scope="col">{text('counterparty')}</th>
                  <th scope="col">{text('remittance')}</th>
                  <th scope="col">{text('amount')}</th>
                  <th scope="col">{text('status')}</th>
                  <th scope="col">{text('document')}</th>
                </tr>
              </thead>
              <tbody>
                {entries.map((entry) => {
                  const proposed = invoiceLabel(entry.proposed_document_id);
                  const chosen = documentIdFor(entry);
                  const options = [
                    { value: '', label: text('chooseInvoice') },
                    // A proposal outside the open items (already settled, or a
                    // draft) stays visible by its id so the entry is not silent.
                    ...(chosen && !payable.has(Number(chosen)) ? [{ value: chosen, label: `#${chosen}` }] : []),
                    ...invoiceOptions,
                  ];
                  return (
                    <tr key={entry.id} className="border-t border-bambu-dark-tertiary">
                      <td className={`${tableBodyCellClass} whitespace-nowrap tabular-nums`}>{entry.booked_on}</td>
                      <td className={tableBodyCellClass}>{entry.counterparty ?? text('unknown')}</td>
                      <td className={`${tableBodyCellClass} wrap-break-word`}>{entry.remittance ?? '—'}</td>
                      <td className={`${tableBodyCellClass} whitespace-nowrap tabular-nums`}>
                        {entry.amount} {entry.currency}
                      </td>
                      <td className={`${tableBodyCellClass} ${STATUS_TONE[entry.status] ?? ''}`}>
                        {text(`status_${entry.status}`)}
                        {proposed !== null && entry.status !== 'confirmed' && (
                          <small className="block text-xs text-table-secondary">{proposed}</small>
                        )}
                        {entry.proposed_document_id !== null && entry.status !== 'confirmed' && (
                          <small className="block text-xs text-table-secondary">{entry.proposal_reason ?? ''}</small>
                        )}
                        {entry.confirmed_document_id !== null && (
                          <small className="block text-xs text-table-secondary">
                            {text('confirmedFor')} {invoiceLabel(entry.confirmed_document_id) ?? `#${entry.confirmed_document_id}`}
                          </small>
                        )}
                      </td>
                      <td className={tableBodyCellClass}>
                        {entry.status === 'confirmed' ? (
                          <span className="text-xs text-table-secondary">{text('booked')}</span>
                        ) : (
                          <div className="flex items-end gap-2">
                            <Select
                              className="min-w-52"
                              ariaLabel={t('orders.runtimeDomain.bankStatement.documentFor', {
                                counterparty: entry.counterparty ?? entry.id,
                              })}
                              value={chosen}
                              options={options}
                              onValueChange={(value) =>
                                setDocumentIds((current) => ({ ...current, [entry.id]: value }))
                              }
                            />
                            <Button
                              variant="secondary"
                              loading={confirm.isPending && confirm.variables?.id === entry.id}
                              disabled={!Number(chosen)}
                              onClick={() => {
                                const documentId = Number(chosen);
                                if (documentId > 0) confirm.mutate({ id: entry.id, documentId });
                              }}
                            >
                              {text('confirm')}
                            </Button>
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {transactions.hasNextPage && (
              <div className="mt-3">
                <Button
                  variant="secondary"
                  loading={transactions.isFetchingNextPage}
                  onClick={() => void transactions.fetchNextPage()}
                >
                  {text('loadMore')}
                </Button>
              </div>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}
