import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ScanLine } from 'lucide-react';

import { ApiError } from '../../api/client';
import { incomingDocumentsApi, type IncomingScanResult } from '../../api/incomingDocuments';
import { Button } from '../Button';
import { dashboardStyles } from '../dashboardStyles';
import { orderPanelClass } from '../orders/OrderLayout';
import { ReceiptCapture } from './ReceiptCapture';
import { ScanConfirmationSection } from './ScanConfirmationSection';

interface Props {
  canImport: boolean;
  /** Called after something was stored, so the list refetches. */
  onStored: () => Promise<void> | void;
}

/**
 * The scan intake (#641): photograph a receipt or pick a picture, read it
 * locally, and confirm what it says. The proposal is never recorded on its own,
 * and the picture stays the preserved original either way.
 */
export function ReceiptScanPanel({ canImport, onStored }: Props) {
  const { t } = useTranslation();
  const text = (key: string) => t(`orders.runtimeDomain.incomingDocuments.${key}`);
  const [scan, setScan] = useState<IncomingScanResult | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [stored, setStored] = useState<number | null>(null);

  const upload = useMutation({
    mutationFn: (file: File) => incomingDocumentsApi.scan(file),
    onSuccess: async (result) => {
      setFailure(null);
      setStored(null);
      setScan(result);
      await onStored();
    },
    onError: (error: unknown) => {
      setScan(null);
      setStored(null);
      // The installation cannot recognize anything: say so instead of offering
      // a retry that would fail the same way.
      if (error instanceof ApiError && error.code === 'INCOMING_SCAN_OCR_UNAVAILABLE') {
        setFailure(text('scanOcrUnavailable'));
        return;
      }
      setFailure(error instanceof Error && error.message ? error.message : text('scanFailed'));
    },
  });

  function reset() {
    setScan(null);
    setFailure(null);
  }

  if (!canImport) return null;

  const proposal = scan?.proposal ?? null;

  return (
    <section className={`${orderPanelClass} space-y-3`}>
      <h2 className={dashboardStyles.cardTitle}>
        <ScanLine aria-hidden="true" className="mr-1 inline" size={16} />
        {text('scanTitle')}
      </h2>

      {!scan && <ReceiptCapture disabled={upload.isPending} onCaptured={(file) => upload.mutate(file)} />}
      {upload.isPending && <p role="status">{text('scanUploading')}</p>}

      {failure && (
        <p role="alert" className="text-sm text-red-700 dark:text-red-300">
          {failure}
        </p>
      )}

      {scan && !proposal && (
        <div className="space-y-2">
          {/* The structured way had precedence: this file was an e-invoice, so
              its fields are read from the document and need no confirmation. */}
          <p role="status" className="text-sm text-table-secondary">
            {text('scanStructuredInstead')}
          </p>
          <Button variant="secondary" onClick={reset}>{text('scanRerecord')}</Button>
        </div>
      )}

      {scan && proposal && proposal.confirmed_at !== null && (
        <div className="space-y-2">
          {/* The same picture arrived again after it was confirmed: the stored
              fields stand, and an empty form would only invite a second edit. */}
          <p role="status" className="text-sm text-table-secondary">
            {text('scanAlreadyConfirmed')}
          </p>
          <Button variant="secondary" onClick={reset}>{text('scanRerecord')}</Button>
        </div>
      )}

      {scan && proposal && proposal.confirmed_at === null && (
        <div className="space-y-2">
          <ScanConfirmationSection
            documentId={scan.document.id}
            proposal={proposal}
            onConfirmed={(documentId) => {
              setStored(documentId);
              reset();
            }}
          />
          <Button variant="ghost" onClick={reset}>{text('scanRerecord')}</Button>
        </div>
      )}

      {stored !== null && (
        <p role="status" className="text-sm text-table-secondary">
          {text('scanConfirmed')} #{stored}
        </p>
      )}
    </section>
  );
}
