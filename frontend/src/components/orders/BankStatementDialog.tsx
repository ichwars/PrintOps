import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Upload } from 'lucide-react';

import { bankingApi, type BankTransaction } from '../../api/banking';
import { Button } from '../ui/Button';
import { FileInput } from '../ui/FileInput';
import { Modal } from '../ui/Modal';
import { NumberField } from '../ui/NumberField';
import { tableBodyCellClass, tableHeaderClass, tableHeaderRowClass } from '../ui/tableStyles';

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
 */
export function BankStatementDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const text = (key: string) => t(`orders.runtimeDomain.bankStatement.${key}`);
  const [file, setFile] = useState<File | null>(null);
  const [documentIds, setDocumentIds] = useState<Record<number, string>>({});

  const transactions = useQuery({ queryKey: ['bank-transactions'], queryFn: () => bankingApi.list() });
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
        {transactions.data?.length === 0 && !importStatement.data && <p>{text('empty')}</p>}

        {!!transactions.data?.length && (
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
                {transactions.data.map((entry) => (
                  <tr key={entry.id} className="border-t border-bambu-dark-tertiary">
                    <td className={`${tableBodyCellClass} whitespace-nowrap tabular-nums`}>{entry.booked_on}</td>
                    <td className={tableBodyCellClass}>{entry.counterparty ?? text('unknown')}</td>
                    <td className={`${tableBodyCellClass} wrap-break-word`}>{entry.remittance ?? '—'}</td>
                    <td className={`${tableBodyCellClass} whitespace-nowrap tabular-nums`}>
                      {entry.amount} {entry.currency}
                    </td>
                    <td className={`${tableBodyCellClass} ${STATUS_TONE[entry.status] ?? ''}`}>
                      {text(`status_${entry.status}`)}
                      {entry.proposed_document_id !== null && entry.status !== 'confirmed' && (
                        <small className="block text-xs text-table-secondary">{entry.proposal_reason ?? ''}</small>
                      )}
                      {entry.confirmed_document_id !== null && (
                        <small className="block text-xs text-table-secondary">
                          {text('confirmedFor')} #{entry.confirmed_document_id}
                        </small>
                      )}
                    </td>
                    <td className={tableBodyCellClass}>
                      {entry.status === 'confirmed' ? (
                        <span className="text-xs text-table-secondary">{text('booked')}</span>
                      ) : (
                        <div className="flex items-end gap-2">
                          <NumberField
                            compact
                            min={1}
                            aria-label={t('orders.runtimeDomain.bankStatement.documentFor', {
                              counterparty: entry.counterparty ?? entry.id,
                            })}
                            value={documentIdFor(entry)}
                            onValueChange={(value) =>
                              setDocumentIds((current) => ({ ...current, [entry.id]: value }))
                            }
                          />
                          <Button
                            variant="secondary"
                            loading={confirm.isPending && confirm.variables?.id === entry.id}
                            disabled={!Number(documentIdFor(entry))}
                            onClick={() => {
                              const documentId = Number(documentIdFor(entry));
                              if (documentId > 0) confirm.mutate({ id: entry.id, documentId });
                            }}
                          >
                            {text('confirm')}
                          </Button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Modal>
  );
}
