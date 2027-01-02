/**
 * Incoming supplier documents (#639): import, proposals, assignment, original.
 *
 * Nothing here posts a document into the books — an import keeps the original
 * and the fields it could read, and the assignment is the only write a human
 * triggers.
 */

import { ApiError, getAuthToken, request } from './client';

// `request()` prepends the API prefix itself; a raw fetch needs the full path.
const PATH = '/incoming-documents';
const FULL = `/api/v1${PATH}`;

/** One rule the validator reported, kept next to the document it judged. */
export interface IncomingValidationFinding {
  rule_id: string;
  severity: 'error' | 'warning' | string;
  message: string;
  field_path: string;
}

/** An accepted document can still carry warnings, so they are read, not assumed. */
export interface IncomingValidationReport {
  findings?: IncomingValidationFinding[];
  processing_error?: string | null;
  rule_versions?: Record<string, string>;
}

export interface IncomingDocument {
  id: number;
  sha256: string;
  source_kind: string;
  original_filename: string | null;
  content_type: string;
  byte_size: number;
  standard: string;
  syntax: string;
  profile: string;
  document_type_code: string | null;
  document_number: string | null;
  issue_date: string | null;
  due_date: string | null;
  delivery_date: string | null;
  currency: string | null;
  seller_name: string | null;
  seller_vat_id: string | null;
  buyer_name: string | null;
  buyer_vat_id: string | null;
  buyer_reference: string | null;
  order_reference: string | null;
  line_net: string | null;
  tax_total: string | null;
  grand_total: string | null;
  payable_amount: string | null;
  validation_status: string;
  validation_report: IncomingValidationReport | null;
  rule_versions: Record<string, unknown>;
  status: string;
  imported_by_id: number | null;
  imported_at: string;
}

export interface IncomingAssignment {
  supplier_id: number | null;
  supplier_name: string | null;
  purchase_order_id: number | null;
  purchase_order_number: string | null;
  note: string | null;
  assigned_by_id: number | null;
  assigned_at: string;
  updated_at: string;
}

/** What the document probably belongs to. Derived on read, never stored. */
export interface IncomingSupplierProposal {
  supplier_id: number;
  name: string;
  reason: string;
}

export interface IncomingOrderProposal {
  purchase_order_id: number;
  number: string;
  reason: string;
}

export interface IncomingDocumentDetail extends IncomingDocument {
  assignment: IncomingAssignment | null;
  supplier_proposal: IncomingSupplierProposal | null;
  purchase_order_proposal: IncomingOrderProposal | null;
  /** What a receipt scan proposed, with the lines recognition read it from. */
  scan_proposal: IncomingScanProposal | null;
}

/** One field a scan proposes. `confidence` is 0..1, `evidence` the source lines. */
export interface ScannedField {
  key: 'supplier' | 'date' | 'amount' | 'invoice_number' | string;
  value: string | null;
  raw: string | null;
  confidence: number;
  evidence: string[];
}

export interface IncomingScanProposal {
  language: string;
  text_excerpt: string[];
  fields: ScannedField[];
  confirmed_at: string | null;
}

/** What a scan produced: the stored document and the proposal beside it. */
export interface IncomingScanResult {
  document: IncomingDocument;
  proposal: IncomingScanProposal | null;
  created: boolean;
}

/** What a human confirms after checking the scan. Empty fields stay empty. */
export interface IncomingScanConfirmation {
  supplier_name?: string | null;
  issue_date?: string | null;
  amount?: string | null;
  document_number?: string | null;
}

export interface IncomingHistoryEntry {
  id: number;
  action: string;
  at: string;
  actor_id: number | null;
  actor_username: string | null;
  reason: string | null;
}

export interface IncomingAssignmentInput {
  supplier_id?: number | null;
  purchase_order_id?: number | null;
  note?: string | null;
}

/** The mailbox as configured, never with its password, plus the last run. */
export interface IncomingMailStatus {
  enabled: boolean;
  host: string;
  port: number;
  security: 'ssl' | 'starttls' | 'none';
  username: string;
  folder: string;
  interval_minutes: number;
  password_set: boolean;
  last_run_at: string | null;
  last_status: string;
  last_error: string | null;
  last_result: IncomingMailRun | null;
}

/** What one run did, so the result of a manual fetch needs no second request. */
export interface IncomingMailRun {
  status: string;
  error: string | null;
  trigger: string;
  messages_read: number;
  messages_filed: number;
  messages_skipped: number;
  documents_imported: number;
  documents_existing: number;
  attachments_refused: number;
  messages: Array<{
    message_key?: string;
    subject?: string | null;
    status: string;
    error?: string;
    document_ids?: number[];
    attachments?: Array<{ filename: string | null; status: string; code?: string | null; message?: string }>;
  }>;
}

export interface IncomingMailTest {
  ok: boolean;
  code: string | null;
  message: string | null;
}

function authHeaders(): Record<string, string> {
  const headers: Record<string, string> = {};
  const token = getAuthToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  return headers;
}

/** A refusal keeps the backend's code and findings, so the UI can name a reason. */
async function parseIncomingError(response: Response): Promise<ApiError> {
  const payload = await response.json().catch(() => ({}));
  const detail = payload?.detail;
  if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
    const structured = detail as Record<string, unknown>;
    return new ApiError(
      typeof structured.message === 'string' ? structured.message : `HTTP ${response.status}`,
      response.status,
      typeof structured.code === 'string' ? structured.code : null,
      structured,
    );
  }
  return new ApiError(typeof detail === 'string' ? detail : `HTTP ${response.status}`, response.status);
}

export const incomingDocumentsApi = {
  list: (limit = 50) => request<IncomingDocument[]>(`${PATH}?limit=${limit}`),
  detail: (documentId: number) => request<IncomingDocumentDetail>(`${PATH}/${documentId}`),
  history: (documentId: number) => request<IncomingHistoryEntry[]>(`${PATH}/${documentId}/history`),
  assign: (documentId: number, input: IncomingAssignmentInput) =>
    request<IncomingDocumentDetail>(`${PATH}/${documentId}/assignment`, {
      method: 'POST',
      body: JSON.stringify(input),
    }),
  /**
   * Send one file. `created` is false when the same invoice arrived before: the
   * digest is its identity, so a repeat import answers with the stored record
   * instead of a duplicate.
   */
  importFile: async (file: File): Promise<{ document: IncomingDocument; created: boolean }> => {
    const form = new FormData();
    form.append('file', file, file.name);
    const response = await fetch(FULL, {
      method: 'POST',
      body: form,
      headers: authHeaders(),
      cache: 'no-store',
      credentials: 'include',
    });
    if (!response.ok) throw await parseIncomingError(response);
    return { document: (await response.json()) as IncomingDocument, created: response.status === 201 };
  },
  downloadOriginal: async (documentId: number): Promise<{ blob: Blob; filename: string }> => {
    const response = await fetch(`${FULL}/${documentId}/original`, {
      headers: authHeaders(),
      cache: 'no-store',
      credentials: 'include',
    });
    if (!response.ok) throw await parseIncomingError(response);
    const disposition = response.headers.get('Content-Disposition');
    const filename = disposition?.match(/filename="?([^";]+)"?/i)?.[1] ?? `incoming-${documentId}.xml`;
    return { blob: await response.blob(), filename };
  },
  /**
   * Send a photographed receipt. A readable e-invoice inside the file takes the
   * structured way and comes back without a proposal; a picture comes back with
   * the four fields recognition proposed, none of them recorded yet.
   */
  scan: async (file: File): Promise<IncomingScanResult> => {
    const form = new FormData();
    form.append('file', file, file.name);
    const response = await fetch(`${FULL}/scan`, {
      method: 'POST',
      body: form,
      headers: authHeaders(),
      cache: 'no-store',
      credentials: 'include',
    });
    if (!response.ok) throw await parseIncomingError(response);
    return (await response.json()) as IncomingScanResult;
  },
  /** The human step: what the operator checked, corrected and accepted. */
  confirmScan: (documentId: number, input: IncomingScanConfirmation) =>
    request<IncomingScanResult>(`${PATH}/${documentId}/scan/confirm`, {
      method: 'POST',
      body: JSON.stringify(input),
    }),
};

/**
 * The mailbox that feeds the intake (#641). Configuration travels through the
 * application settings, so only the run itself and its state live here.
 */
export const incomingMailApi = {
  status: () => request<IncomingMailStatus>(`${PATH}/mail/status`),
  /** Read the mailbox now instead of waiting for the configured interval. */
  fetchNow: () => request<IncomingMailRun>(`${PATH}/mail/fetch`, { method: 'POST' }),
  /** Open and close the mailbox with the stored settings. */
  test: () => request<IncomingMailTest>(`${PATH}/mail/test`, { method: 'POST' }),
};
