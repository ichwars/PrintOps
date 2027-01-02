/**
 * Turning a scan proposal into form values and back (#641).
 *
 * The proposal is what recognition read; the form is what a human accepted.
 * Keeping the two apart is what stops a guess from becoming a recorded field.
 */

import type { IncomingScanConfirmation, IncomingScanProposal } from '../api/incomingDocuments';

/** The four header fields as the confirmation form carries them. */
export interface ScanFormValues {
  supplier_name: string;
  issue_date: string;
  amount: string;
  document_number: string;
}

/** The catalogue key of each proposed field, in the order the intake shows them. */
export const SCAN_FIELD_LABELS = {
  supplier: 'scanFieldSupplier',
  date: 'scanFieldDate',
  amount: 'scanFieldAmount',
  invoice_number: 'scanFieldInvoiceNumber',
} as const;

export type ScanFieldKey = keyof typeof SCAN_FIELD_LABELS;

/** Which form value a proposed field fills. */
export const SCAN_VALUE_KEYS: Record<ScanFieldKey, keyof ScanFormValues> = {
  supplier: 'supplier_name',
  date: 'issue_date',
  amount: 'amount',
  invoice_number: 'document_number',
};

/** The proposal as form values: what recognition read, never a guess on top. */
export function proposalValues(proposal: IncomingScanProposal | null): ScanFormValues {
  const field = (key: string) => proposal?.fields.find((item) => item.key === key)?.value ?? '';
  return {
    supplier_name: field('supplier'),
    issue_date: field('date'),
    amount: field('amount'),
    document_number: field('invoice_number'),
  };
}

/** What travels back: an empty field stays empty instead of becoming a zero. */
export function confirmationOf(values: ScanFormValues): IncomingScanConfirmation {
  const trimmed = (value: string) => (value.trim() === '' ? null : value.trim());
  return {
    supplier_name: trimmed(values.supplier_name),
    issue_date: trimmed(values.issue_date),
    amount: trimmed(values.amount),
    document_number: trimmed(values.document_number),
  };
}
