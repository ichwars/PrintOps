import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeftRight, Download, FileCheck2, Loader2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import {
  documentManagementApi,
  type CommercialDocument,
  type DocumentRelation,
  type DocumentType,
  type EInvoiceArtifactInput,
} from '../../api/documentManagement';
import { useAuth } from '../../contexts/AuthContext';
import { formatMoney } from '../../utils/calculationFormatting';
import { downloadBlob } from '../../utils/clipboard';
import { Button, Modal, Select } from '../ui';
import { DocumentAmounts } from './DocumentAmounts';

type EInvoiceFormat = 'xrechnung-ubl' | 'zugferd-en16931';

const EINVOICE_FORMATS: { format: EInvoiceFormat; command: EInvoiceArtifactInput }[] = [
  { format: 'xrechnung-ubl', command: { standard: 'xrechnung', syntax: 'ubl_2_1', profile: 'xrechnung' } },
  { format: 'zugferd-en16931', command: { standard: 'zugferd', syntax: 'cii', profile: 'en16931' } },
];

// The format names are product tokens, so they stay the same in every language.
const FORMAT_LABELS: Record<EInvoiceFormat, string> = {
  'xrechnung-ubl': 'XRechnung · UBL 2.1',
  'zugferd-en16931': 'ZUGFeRD · EN 16931',
};

/** The refusal codes `backend/app/services/dunning.py::_status` can report. */
const BLOCKED_REASONS = [
  'deadline_not_reached',
  'nothing_open',
  'document_not_dunnable',
  'final_stage_reached',
  'no_due_date',
  'no_dunning_stages',
];

export function CommercialDocumentDialog({ id, onClose }: { id: number; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const { hasPermission } = useAuth();
  const queryClient = useQueryClient();
  const canRead = hasPermission('commercial_documents:read');
  const canReadPayments = hasPermission('payments:read');
  const canExport = hasPermission('commercial_documents:export');
  const canDraft = hasPermission('commercial_documents:draft');
  const canApprove = hasPermission('commercial_documents:approve');
  const canIssue = hasPermission('commercial_documents:issue');
  // The dialog follows the chain, so opening a predecessor or a successor it
  // names keeps the same window instead of stacking one modal per document.
  const [currentId, setCurrentId] = useState(id);
  const [successorType, setSuccessorType] = useState<DocumentType | ''>('');
  const [format, setFormat] = useState<EInvoiceFormat>('xrechnung-ubl');
  const [downloading, setDownloading] = useState<number | null>(null);
  const [downloadFailed, setDownloadFailed] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const query = useQuery({
    queryKey: ['commercial-documents', 'detail', currentId, canReadPayments],
    queryFn: () => documentManagementApi.getDocument(currentId),
    enabled: canRead,
  });
  const canManagePayments = hasPermission('payments:manage');
  const dunning = useQuery({
    queryKey: ['commercial-documents', 'dunning', currentId],
    queryFn: () => documentManagementApi.getDunningStatus(currentId),
    // The section is gated on the same permission, so the request follows it.
    enabled: canRead && canReadPayments,
  });
  const prepareDunning = useMutation({
    // The document is the variable, so a reported notice can be checked against
    // the document that is on screen after following a chain link.
    mutationFn: (documentId: number) => documentManagementApi.prepareDunningNotice(documentId, {}),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['commercial-documents'] });
    },
  });
  const catalog = useQuery({
    queryKey: ['document-catalog'],
    queryFn: () => documentManagementApi.getCatalog(),
    enabled: canRead,
    staleTime: 300_000,
  });
  const document = query.data;
  const afterAction = (updated: CommercialDocument) => {
    // The ready and issue responses leave the resolved customer name empty, so
    // the one already on screen is kept instead of replaced with "No customer".
    queryClient.setQueryData<CommercialDocument>(
      ['commercial-documents', 'detail', updated.id, canReadPayments],
      previous => (previous ? { ...updated, customer_display_name: previous.customer_display_name } : updated),
    );
    setActionError(null);
    // Dunning counts from `technical_status` and the due date, so a document
    // that just became issued needs a fresh ladder instead of the cached one.
    void queryClient.invalidateQueries({ queryKey: ['commercial-documents', 'dunning', updated.id] });
    void queryClient.invalidateQueries({ queryKey: ['lexware-documents'] });
  };
  const fail = (error: unknown) => {
    setActionError(error instanceof Error ? error.message : String(error));
  };
  const readyMutation = useMutation({
    mutationFn: () => documentManagementApi.markDocumentReady(currentId, document?.lock_version ?? 0),
    onSuccess: afterAction,
    onError: fail,
  });
  const issueMutation = useMutation({
    mutationFn: () =>
      documentManagementApi.issueDocument(
        currentId,
        document?.lock_version ?? 0,
        `issue-${currentId}-${Date.now()}`,
      ),
    onSuccess: afterAction,
    onError: fail,
  });
  const successorMutation = useMutation({
    mutationFn: (type: DocumentType) =>
      documentManagementApi.createDocumentSuccessor(currentId, document?.lock_version ?? 0, type),
    onSuccess: (created) => {
      setSuccessorType('');
      setCurrentId(created.id);
    },
    onError: fail,
  });
  const produceMutation = useMutation({
    mutationFn: () =>
      documentManagementApi.produceDocumentArtifact(
        currentId,
        EINVOICE_FORMATS.find(item => item.format === format)!.command,
      ),
    onSuccess: () => {
      setActionError(null);
      void queryClient.invalidateQueries({
        queryKey: ['commercial-documents', 'detail', currentId, canReadPayments],
      });
    },
    onError: fail,
  });
  if (!canRead) return null;
  const artifactStatus = (value: string) => value === 'valid';
  const artifacts = document?.artifacts.filter(item => artifactStatus(item.validation_status)) ?? [];
  const documentType = (type: DocumentType) => t(`settings.documents.documentTypes.${type}`);
  const type = document ? documentType(document.document_type) : t('orders.runtimeCalculation.document');
  const title = document?.number
    ? `${type} ${document.number}`
    : t('orders.runtimeDomain.nativeInvoices.documentNumber', { id: currentId });
  const isInvoice = document?.document_type.includes('invoice') || document?.document_type === 'self_billing';
  const positionsLabel = t(document?.document_type === 'quotation' ? 'orders.documentDetails.offerPositions'
    : isInvoice ? 'orders.documentDetails.invoicePositions' : 'orders.documentDetails.positions');
  const money = (value: string, currency = document?.currency ?? 'EUR') => formatMoney(value, i18n.language, currency);
  const labels = (key: string) => t(`orders.runtimeDomain.lexwareDocuments.${key}`);
  const dtext = (key: string) => t(`orders.runtimeDomain.dunning.${key}`);
  // The backend names why a stage is not preparable as a machine code; the
  // sentence belongs to the locale, and an unknown code stays readable.
  const blockedText = (reason: string) =>
    BLOCKED_REASONS.includes(reason) ? dtext(`blocked_${reason}`) : reason;
  const catalogItem = catalog.data?.document_types.find(item => item.key === document?.document_type);
  const allowedSuccessors = catalogItem?.allowed_successors ?? [];
  const relations: DocumentRelation[] = document?.relations ?? [];
  const predecessors = relations.filter(link => link.direction === 'predecessor');
  const successors = relations.filter(link => link.direction === 'successor');
  const canMarkReady = canApprove && document?.technical_status === 'draft';
  const canIssueNow = canIssue && document?.technical_status === 'ready';
  const canCreateSuccessor =
    canDraft && document?.technical_status === 'issued' && allowedSuccessors.length > 0;
  const canProduceArtifact =
    canExport && document?.technical_status === 'issued' && catalogItem?.einvoice === true;
  const pending =
    readyMutation.isPending || issueMutation.isPending || successorMutation.isPending || produceMutation.isPending;
  const chainLabel = (link: DocumentRelation) =>
    `${link.document_type ? documentType(link.document_type) : labels('unknown')} ${link.number ?? t('orders.runtimeDomain.nativeInvoices.documentNumber', { id: link.document_id })}`;

  async function download(artifactId: number) {
    setDownloading(artifactId);
    setDownloadFailed(false);
    try {
      const file = await documentManagementApi.downloadDocumentArtifact(currentId, artifactId);
      downloadBlob(file.blob, file.filename);
    } catch {
      setDownloadFailed(true);
    } finally {
      setDownloading(null);
    }
  }

  return (
    <Modal open onClose={onClose} title={title} closeLabel={t('common.close')} className="max-w-2xl"
      footer={<Button variant="secondary" onClick={onClose}>{t('common.close')}</Button>}>
      <div className="space-y-5 text-sm text-table-secondary">
        {query.isPending && <p role="status">{t('common.loading')}</p>}
        {query.isError && <div role="alert" className="flex items-center gap-2">
          <span>{t('common.errorLoading')}</span><Button variant="ghost" onClick={() => void query.refetch()}>{t('common.retry')}</Button>
        </div>}
        {document && <>
          <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3">
            <div className="min-w-0"><dt>{t('orders.customers.customer')}</dt>
              <dd className="wrap-break-word font-semibold text-white">
                {document.customer_display_name || t('orders.runtimeDomain.nativeInvoices.noCustomer')}
              </dd>
            </div>
            <div><dt>{labels('date')}</dt><dd className="text-white">{document.issue_date ?? '—'}</dd></div>
            <div><dt>{labels('due')}</dt><dd className="text-white">{document.due_date ?? '—'}</dd></div>
          </dl>
          {relations.length > 0 && <section className="space-y-2">
            <h3 className="flex items-center gap-2 font-semibold text-white">
              <ArrowLeftRight aria-hidden="true" className="h-4 w-4" />
              {t('orders.documentDetails.chain')}
            </h3>
            <ul className="divide-y divide-bambu-dark-tertiary">
              {[...predecessors, ...successors].map(link => (
                <li key={`${link.direction}-${link.id}`} className="flex items-center justify-between gap-4 py-2">
                  <span className="text-xs uppercase tracking-wide text-bambu-gray">
                    {t(`orders.documentDetails.${link.direction}`)}
                  </span>
                  <Button variant="ghost" size="sm" className="max-[768px]:min-h-[44px]!"
                    onClick={() => setCurrentId(link.document_id)}>
                    {chainLabel(link)}
                  </Button>
                </li>
              ))}
            </ul>
          </section>}
          {(canMarkReady || canIssueNow || canCreateSuccessor) && <section className="space-y-2">
            <h3 className="font-semibold text-white">{t('orders.documentDetails.actions')}</h3>
            <div className="flex flex-wrap items-end gap-2">
              {canMarkReady && <Button variant="secondary" size="sm" disabled={pending}
                loading={readyMutation.isPending} onClick={() => readyMutation.mutate()}>
                {t('orders.documentDetails.markReady')}
              </Button>}
              {canIssueNow && <Button variant="primary" size="sm" disabled={pending}
                loading={issueMutation.isPending} onClick={() => issueMutation.mutate()}>
                {t('orders.documentDetails.issue')}
              </Button>}
              {canCreateSuccessor && <>
                <Select<DocumentType | ''>
                  ariaLabel={t('orders.documentDetails.successorType')}
                  placeholder={t('orders.documentDetails.successorType')}
                  value={successorType}
                  disabled={pending}
                  options={allowedSuccessors.map(type => ({ value: type as DocumentType | '', label: documentType(type) }))}
                  onValueChange={setSuccessorType}
                  className="w-56"
                />
                <Button variant="secondary" size="sm" disabled={pending || successorType === ''}
                  loading={successorMutation.isPending}
                  onClick={() => successorType !== '' && successorMutation.mutate(successorType)}>
                  {t('orders.documentDetails.createSuccessor')}
                </Button>
              </>}
            </div>
            {actionError && <p role="alert" className="text-red-700 dark:text-red-300">{actionError}</p>}
          </section>}
          <DocumentAmounts lines={document.lines} currency={document.currency} locale={i18n.language}
            positionsLabel={positionsLabel}
            amounts={{ subtotal: document.subtotal_amount, tax: document.tax_amount, total: document.total_amount }} />
          {canReadPayments && document.payment_status !== 'not_applicable' && <section className="space-y-2">
            <h3 className="font-semibold text-white">{labels('payments')}</h3>
            <p>{labels('open')} <strong className="text-white">{money(document.open_amount)}</strong></p>
            {document.payments.length === 0 ? <p>{labels('noPayments')}</p> : (
              <ul className="divide-y divide-bambu-dark-tertiary">
                {document.payments.map(payment => <li key={payment.id} className="flex justify-between gap-4 py-2">
                  <span>{payment.paid_at} · {t(`orders.runtimeDomain.paymentMethods.${payment.method}`)}
                    {payment.reference && <span className="block wrap-break-word">{payment.reference}</span>}
                  </span>
                  <span className="whitespace-nowrap tabular-nums text-white">{money(payment.amount, payment.currency)}</span>
                </li>)}
              </ul>
            )}
          </section>}
          {canReadPayments && dunning.data && dunning.data.stages.length > 0 && (
            <section className="space-y-2" aria-label={dtext('title')}>
              <h3 className="font-semibold text-white">{dtext('title')}</h3>
              <p>
                {dtext('currentLevel')} <strong className="text-white">{dunning.data.current_level}</strong>
                {dunning.data.next_stage && (
                  <span className="text-table-secondary">
                    {' · '}
                    {dtext('nextLevel')} {dunning.data.next_stage.level} ({dunning.data.next_stage.wait_days}{' '}
                    {dtext('waitDays')})
                  </span>
                )}
                {dunning.data.overdue_days > 0 && (
                  <span className="text-table-secondary"> · {dunning.data.overdue_days} {t('orders.runtimeDomain.openItems.daysOverdue')}</span>
                )}
              </p>
              {dunning.data.blocked_reason && (
                <p className="text-table-secondary">
                  {dtext('blocked')}: {blockedText(dunning.data.blocked_reason)}
                </p>
              )}
              {canManagePayments && dunning.data.next_level !== null && dunning.data.due_now && (
                <Button
                  variant="secondary"
                  loading={prepareDunning.isPending && prepareDunning.variables === currentId}
                  onClick={() => prepareDunning.mutate(currentId)}
                >
                  {dtext('prepare')} {dunning.data.next_level}
                </Button>
              )}
              {prepareDunning.isError && prepareDunning.variables === currentId && (
                <p role="alert" className="text-red-700 dark:text-red-300">{dtext('prepareFailed')}</p>
              )}
              {prepareDunning.data && prepareDunning.data.document_id === currentId && (
                <p role="status" className="text-table-secondary">
                  {dtext('prepared')}: {dtext('currentLevel')} {prepareDunning.data.level} ·{' '}
                  {money(prepareDunning.data.fee)} {dtext('fee')} · {money(prepareDunning.data.interest)}{' '}
                  {dtext('interest')}
                  {prepareDunning.data.new_due_date && (
                    <> · {dtext('newDue')} {prepareDunning.data.new_due_date}</>
                  )}
                </p>
              )}
            </section>
          )}
          {canExport && <section className="space-y-2">
            <h3 className="font-semibold text-white">{t('common.download')}</h3>
            {canProduceArtifact && (
              <div className="flex flex-wrap items-end gap-2">
                <Select<EInvoiceFormat>
                  ariaLabel={t('orders.documentDetails.einvoiceFormat')}
                  placeholder={t('orders.documentDetails.einvoiceFormat')}
                  value={format}
                  disabled={pending}
                  options={EINVOICE_FORMATS.map(item => ({
                    value: item.format,
                    label: FORMAT_LABELS[item.format],
                  }))}
                  onValueChange={setFormat}
                  className="w-64"
                />
                <Button variant="secondary" size="sm" className="max-[768px]:min-h-[44px]!"
                  disabled={produceMutation.isPending} loading={produceMutation.isPending}
                  onClick={() => produceMutation.mutate()}>
                  <FileCheck2 aria-hidden="true" className="h-4 w-4" />
                  {t('orders.documentDetails.produceEInvoice')}
                </Button>
              </div>
            )}
            {artifacts.length === 0 ? <p>{labels('noFiles')}</p> : (
              <div className="flex flex-wrap gap-2">
                {artifacts.map(artifact => (
                  <Button key={artifact.id} variant="secondary" size="sm" className="max-[768px]:min-h-[44px]!"
                    disabled={downloading !== null} loading={downloading === artifact.id} onClick={() => void download(artifact.id)}>
                    <Download aria-hidden="true" className="h-4 w-4" />
                    {artifact.kind.replaceAll('_', ' ').toUpperCase()}
                  </Button>
                ))}
              </div>
            )}
            {downloadFailed && <p role="alert" className="text-red-700 dark:text-red-300">{labels('actionError')}</p>}
          </section>}
        </>}
        {pending && <p role="status" className="flex items-center gap-2 text-xs text-bambu-gray">
          <Loader2 aria-hidden="true" className="h-3 w-3 animate-spin" />{t('orders.documentDetails.working')}
        </p>}
      </div>
    </Modal>
  );
}
