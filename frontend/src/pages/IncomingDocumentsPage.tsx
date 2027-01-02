import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Inbox, MailPlus, RefreshCw } from 'lucide-react';

import {
  incomingDocumentsApi,
  type IncomingDocument,
  type IncomingDocumentDetail,
  type IncomingValidationReport,
  incomingMailApi,
  type IncomingMailRun,
} from '../api/incomingDocuments';
import { suppliersApi, warehousePurchaseOrdersApi } from '../api/procurement';
import { Button } from '../components/Button';
import { dashboardStyles } from '../components/dashboardStyles';
import { ReceiptScanPanel } from '../components/incoming/ReceiptScanPanel';
import { ScanConfirmationSection } from '../components/incoming/ScanConfirmationSection';
import {
  OrderHeader,
  OrderStatus,
  OrderTable,
  OrderTableRow,
  orderPageClass,
  orderPanelClass,
} from '../components/orders/OrderLayout';
import { FileInput, Modal, Select, TextField } from '../components/ui';
import { tableBodyCellClass, tableHeaderClass, tableHeaderRowClass, tableIdentifierClass } from '../components/ui/tableStyles';
import { useAuth } from '../contexts/AuthContext';
import { downloadBlob } from '../utils/clipboard';

/**
 * An accepted document can still carry warnings, and the backend records every
 * accepted import as `valid`, so the findings are counted instead of trusted
 * from the status.
 */
function warningCount(document: { validation_report?: IncomingValidationReport | null }): number {
  return (document.validation_report?.findings ?? []).filter((finding) => finding.severity === 'warning').length;
}

function warningFindings(document: { validation_report?: IncomingValidationReport | null }) {
  return (document.validation_report?.findings ?? []).filter((finding) => finding.severity === 'warning');
}

/**
 * Incoming e-invoices (#639): what arrived, what it probably belongs to, and
 * the confirmation that files it. The list never writes; only "Ablegen" does.
 */
export function IncomingDocumentsPage() {
  const { t } = useTranslation();
  const { hasPermission } = useAuth();
  const queryClient = useQueryClient();
  const text = (key: string) => t(`orders.runtimeDomain.incomingDocuments.${key}`);
  const canImport = hasPermission('incoming_documents:import');
  // A mailbox run writes documents in the operator's name, so it needs the same
  // permission the settings area does.
  const canFetchMail = canImport && hasPermission('settings:update');
  const [selected, setSelected] = useState<number | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const [imported, setImported] = useState<IncomingDocument | null>(null);
  const [downloadError, setDownloadError] = useState(false);

  const listing = useQuery({
    queryKey: ['incoming-documents', 'list'],
    queryFn: () => incomingDocumentsApi.list(),
  });
  const importFile = useMutation({
    mutationFn: (file: File) => incomingDocumentsApi.importFile(file),
    onSuccess: async (result) => {
      setImportError(null);
      setImported(result.document);
      await queryClient.invalidateQueries({ queryKey: ['incoming-documents'] });
    },
    onError: (error: unknown) => {
      setImported(null);
      setImportError(error instanceof Error ? error.message : String(error));
    },
  });
  // The mailbox is the same intake, read by the server: the button only asks for
  // a run now instead of waiting for the configured interval.
  const [mailRun, setMailRun] = useState<IncomingMailRun | null>(null);
  const fetchMail = useMutation({
    mutationFn: incomingMailApi.fetchNow,
    onSuccess: async (result) => {
      setMailRun(result);
      if (result.documents_imported > 0 || result.documents_existing > 0) {
        await queryClient.invalidateQueries({ queryKey: ['incoming-documents'] });
      }
    },
    onError: (error: unknown) => {
      setMailRun(null);
      setImportError(error instanceof Error ? error.message : String(error));
    },
  });

  async function openOriginal(documentId: number) {
    setDownloadError(false);
    try {
      const file = await incomingDocumentsApi.downloadOriginal(documentId);
      downloadBlob(file.blob, file.filename);
    } catch {
      setDownloadError(true);
    }
  }

  const items = listing.data ?? [];

  return (
    <div className={orderPageClass}>
      <OrderHeader icon={Inbox} title={text('title')} description={text('description')}>
        {canFetchMail && (
          <Button onClick={() => fetchMail.mutate()} loading={fetchMail.isPending}>
            <MailPlus aria-hidden="true" size={16} />
            {text('fetchMail')}
          </Button>
        )}
        <Button variant="secondary" onClick={() => void listing.refetch()} loading={listing.isFetching}>
          <RefreshCw aria-hidden="true" size={16} />
          {t('common.refresh')}
        </Button>
      </OrderHeader>

      {mailRun && (
        <div className="space-y-1">
          <p role="status" className="text-sm text-table-secondary">
            {`${text('mailFetched')}: ${mailRun.messages_read} · ${text('mailImported')}: ${mailRun.documents_imported} · ` +
              `${text('mailExisting')}: ${mailRun.documents_existing} · ${text('mailRefused')}: ${mailRun.attachments_refused}`}
          </p>
          {/* A refused connection answers with 200 and zero counters, so the run
              has to say that it failed — otherwise it looks like an empty box. */}
          {mailRun.status !== 'ok' && (
            <p role="alert" className="text-sm text-red-700 dark:text-red-300">
              {`${text('mailFailed')} (${mailRun.status})${mailRun.error ? `: ${mailRun.error}` : ''}`}
            </p>
          )}
        </div>
      )}

      {canImport && (
        <section className={`${orderPanelClass} space-y-2`}>
          <h2 className={dashboardStyles.cardTitle}>{text('import')}</h2>
          <p className="text-sm text-table-secondary">{text('importHint')}</p>
          <FileInput
            accept=".xml,.pdf,application/xml,application/pdf,text/xml"
            aria-label={text('import')}
            disabled={importFile.isPending}
            onChange={(event) => {
              const file = event.target.files?.[0];
              // The same file may be chosen twice; the input keeps no memory.
              event.target.value = '';
              if (file) importFile.mutate(file);
            }}
          />
          {importFile.isPending && <p role="status">{text('importing')}</p>}
          {importError && <p role="alert" className="text-red-700 dark:text-red-300">{importError}</p>}
          {imported && (
            <p role="status" className="text-table-secondary">
              {text('imported')} {imported.document_number ?? `#${imported.id}`}
              {warningCount(imported) > 0 && ` · ${text('validationWarnings')} ${warningCount(imported)}`}
            </p>
          )}
        </section>
      )}

      {canImport && (
        <ReceiptScanPanel
          canImport={canImport}
          onStored={() => queryClient.invalidateQueries({ queryKey: ['incoming-documents'] })}
        />
      )}

      {downloadError && <p role="alert" className="text-red-700 dark:text-red-300">{text('downloadFailed')}</p>}
      {listing.isLoading && <p role="status">{t('common.loading')}</p>}
      {listing.isError && (
        <p role="alert">
          {t('common.errorLoading')}{' '}
          <Button variant="ghost" onClick={() => void listing.refetch()}>{t('common.retry')}</Button>
        </p>
      )}
      {listing.data && items.length === 0 && <p className={orderPanelClass}>{text('empty')}</p>}

      {items.length > 0 && (
        <OrderTable label={text('title')}>
          <table className="w-full min-w-[880px] text-sm">
            <thead className={tableHeaderClass}>
              <tr className={tableHeaderRowClass}>
                <th scope="col">{text('number')}</th>
                <th scope="col">{text('supplier')}</th>
                <th scope="col">{text('issueDate')}</th>
                <th scope="col">{text('total')}</th>
                <th scope="col">{text('status')}</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <OrderTableRow key={item.id} onOpen={() => setSelected(item.id)}>
                  <td className={tableBodyCellClass}>
                    <button
                      type="button"
                      className={`${tableIdentifierClass} text-left text-white underline-offset-2 hover:underline`}
                      onClick={() => setSelected(item.id)}
                    >
                      {item.document_number ?? `#${item.id}`}
                    </button>
                  </td>
                  <td className={tableBodyCellClass}>{item.seller_name ?? '—'}</td>
                  <td className={`${tableBodyCellClass} whitespace-nowrap tabular-nums`}>{item.issue_date ?? '—'}</td>
                  <td className={`${tableBodyCellClass} whitespace-nowrap text-right tabular-nums`}>
                    {item.payable_amount ?? item.grand_total ?? '—'} {item.currency ?? ''}
                  </td>
                  <td className={tableBodyCellClass}>
                    <OrderStatus tone={item.status === 'assigned' ? 'positive' : 'neutral'}>
                      {text(`status_${item.status}`)}
                    </OrderStatus>
                  </td>
                </OrderTableRow>
              ))}
            </tbody>
          </table>
        </OrderTable>
      )}

      {selected !== null && (
        <IncomingDocumentDialog
          key={selected}
          id={selected}
          canImport={canImport}
          onClose={() => setSelected(null)}
          onOpenOriginal={openOriginal}
        />
      )}
    </div>
  );
}

function IncomingDocumentDialog({
  id,
  canImport,
  onClose,
  onOpenOriginal,
}: {
  id: number;
  canImport: boolean;
  onClose: () => void;
  onOpenOriginal: (id: number) => Promise<void>;
}) {
  const { t } = useTranslation();
  const { hasPermission } = useAuth();
  const queryClient = useQueryClient();
  const text = (key: string) => t(`orders.runtimeDomain.incomingDocuments.${key}`);
  /** An action the catalog does not name yet stays readable as its code. */
  const actionLabel = (action: string) => {
    const key = `orders.runtimeDomain.incomingDocuments.action_${action}`;
    const label = t(key);
    return label === key ? action : label;
  };
  const [supplierId, setSupplierId] = useState('');
  const [orderId, setOrderId] = useState('');
  const [note, setNote] = useState('');
  const [formReady, setFormReady] = useState(false);

  const detail = useQuery({
    queryKey: ['incoming-documents', 'detail', id],
    queryFn: () => incomingDocumentsApi.detail(id),
  });
  // The suppliers and orders come from the inventory API, so choosing a target
  // needs that permission on top of importing.
  const canPickTargets = hasPermission('inventory:read');
  const history = useQuery({
    queryKey: ['incoming-documents', 'history', id],
    queryFn: () => incomingDocumentsApi.history(id),
  });
  const suppliers = useQuery({
    queryKey: ['suppliers', 'options'],
    queryFn: () => suppliersApi.list({ limit: 200 }),
    enabled: canImport && canPickTargets,
  });
  const orders = useQuery({
    queryKey: ['warehouse-purchase-orders'],
    queryFn: () => warehousePurchaseOrdersApi.list(),
    enabled: canImport && canPickTargets,
  });
  // The backend replaces the whole assignment, so an omitted field would clear
  // what is already filed. The form therefore starts from what is saved.
  useEffect(() => {
    if (formReady || !detail.data) return;
    const assignment = detail.data.assignment;
    setSupplierId(assignment?.supplier_id === null || assignment?.supplier_id === undefined ? '' : String(assignment.supplier_id));
    setOrderId(assignment?.purchase_order_id === null || assignment?.purchase_order_id === undefined ? '' : String(assignment.purchase_order_id));
    setNote(assignment?.note ?? '');
    setFormReady(true);
  }, [detail.data, formReady]);
  const assign = useMutation({
    mutationFn: (input: { supplier_id?: number; purchase_order_id?: number; note?: string }) =>
      incomingDocumentsApi.assign(id, input),
    onSuccess: async (updated: IncomingDocumentDetail) => {
      queryClient.setQueryData(['incoming-documents', 'detail', id], updated);
      await queryClient.invalidateQueries({ queryKey: ['incoming-documents'] });
    },
  });

  const document = detail.data;
  const nothingChosen = supplierId === '' && orderId === '';
  const supplierOptions = (suppliers.data?.items ?? []).map((item) => ({
    value: String(item.id),
    label: item.name,
  }));
  const orderOptions = (orders.data ?? []).map((order) => ({
    value: String(order.id),
    label: `${order.number} · ${order.name}`,
  }));

  return (
    <Modal
      open
      onClose={onClose}
      title={document?.document_number ?? `#${id}`}
      closeLabel={t('common.close')}
      className="max-w-2xl"
      footer={<Button variant="secondary" onClick={onClose}>{t('common.close')}</Button>}
    >
      <div className="space-y-5 text-sm text-table-secondary">
        {detail.isLoading && <p role="status">{t('common.loading')}</p>}
        {detail.isError && (
          <p role="alert">
            {t('common.errorLoading')}{' '}
            <Button variant="ghost" onClick={() => void detail.refetch()}>{t('common.retry')}</Button>
          </p>
        )}
        {document && (
          <>
            <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3">
              <div className="min-w-0">
                <dt>{text('supplier')}</dt>
                <dd className="wrap-break-word font-semibold text-white">{document.seller_name ?? '—'}</dd>
              </div>
              <div><dt>{text('issueDate')}</dt><dd className="text-white">{document.issue_date ?? '—'}</dd></div>
              <div>
                <dt>{text('total')}</dt>
                <dd className="text-white">
                  {document.payable_amount ?? document.grand_total ?? '—'} {document.currency ?? ''}
                </dd>
              </div>
            </dl>

            <section className="space-y-2" aria-label={text('proposal')}>
              <h3 className="font-semibold text-white">{text('proposal')}</h3>
              {document.supplier_proposal || document.purchase_order_proposal ? (
                <ul className="space-y-1">
                  {document.supplier_proposal && (
                    <li>{text('supplier')}: <span className="text-white">{document.supplier_proposal.name}</span></li>
                  )}
                  {document.purchase_order_proposal && (
                    <li>{text('order')}: <span className="text-white">{document.purchase_order_proposal.number}</span></li>
                  )}
                </ul>
              ) : (
                <p>{text('proposalNone')}</p>
              )}
            </section>

            {/* A scan keeps its proposal until a human confirms it, so the
                dialog is the second place that confirmation can happen. */}
            {document.scan_proposal && document.status === 'proposed' && (
              <section className="space-y-2" aria-label={text('scanProposalTitle')}>
                <h3 className="font-semibold text-white">{text('scanProposalTitle')}</h3>
                <ScanConfirmationSection documentId={id} proposal={document.scan_proposal} />
              </section>
            )}

            <section className="space-y-2" aria-label={text('assignment')}>
              <h3 className="font-semibold text-white">{text('assignment')}</h3>
              {document.assignment && (
                <p>
                  {text('assigned')}{' '}
                  <span className="text-white">
                    {document.assignment.supplier_name ?? '—'}
                    {document.assignment.purchase_order_number && ` · ${document.assignment.purchase_order_number}`}
                  </span>
                </p>
              )}
              {canImport && canPickTargets ? (
                <>
                  <div className="flex flex-wrap items-end gap-2">
                    <Select
                      className="w-56"
                      label={text('supplier')}
                      ariaLabel={text('supplier')}
                      value={supplierId}
                      options={supplierOptions}
                      onValueChange={setSupplierId}
                    />
                    <Select
                      className="w-56"
                      label={text('order')}
                      ariaLabel={text('order')}
                      value={orderId}
                      options={orderOptions}
                      onValueChange={setOrderId}
                    />
                  </div>
                  <TextField
                    label={text('note')}
                    value={note}
                    onChange={(event) => setNote(event.target.value)}
                  />
                  <Button
                    variant="secondary"
                    disabled={nothingChosen || assign.isPending}
                    loading={assign.isPending}
                    onClick={() =>
                      assign.mutate({
                        supplier_id: supplierId === '' ? undefined : Number(supplierId),
                        purchase_order_id: orderId === '' ? undefined : Number(orderId),
                        note: note.trim() === '' ? undefined : note.trim(),
                      })
                    }
                  >
                    {text('assign')}
                  </Button>
                  {assign.isError && (
                    <p role="alert" className="text-red-700 dark:text-red-300">{text('assignFailed')}</p>
                  )}
                </>
              ) : (
                <p>{text(canImport ? 'targetsDenied' : 'assignmentDenied')}</p>
              )}
            </section>

            {warningFindings(document).length > 0 && (
              <section className="space-y-2" aria-label={text('validationWarnings')}>
                <h3 className="font-semibold text-white">
                  {text('validationWarnings')} {warningFindings(document).length}
                </h3>
                <ul className="list-inside list-disc space-y-1">
                  {warningFindings(document).map((finding) => (
                    <li key={`${finding.rule_id}-${finding.field_path}`}>
                      {finding.rule_id}: {finding.message}
                    </li>
                  ))}
                </ul>
              </section>
            )}

            <section className="space-y-2" aria-label={text('history')}>
              <h3 className="font-semibold text-white">{text('history')}</h3>
              {history.data && history.data.length > 0 ? (
                <ul className="divide-y divide-bambu-dark-tertiary">
                  {history.data.map((entry) => (
                    <li key={entry.id} className="flex items-center justify-between gap-4 py-2">
                      <span>{actionLabel(entry.action)}</span>
                      {/* The acceptance asks for the time and the person, so the
                          recorded actor is shown next to the timestamp. */}
                      <span className="whitespace-nowrap text-xs tabular-nums">
                        {entry.actor_username ? `${entry.actor_username} · ` : ''}
                        {entry.at}
                      </span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p>{text('historyEmpty')}</p>
              )}
            </section>

            <Button variant="secondary" onClick={() => void onOpenOriginal(id)}>
              {text('original')}
            </Button>
          </>
        )}
      </div>
    </Modal>
  );
}
