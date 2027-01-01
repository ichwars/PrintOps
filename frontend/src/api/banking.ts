import { ApiError, getAuthToken, request } from './client';
import { API_BASE } from './client/core';

/** One imported bank entry, the invoice proposed for it, and whether it is settled. */
export interface BankTransaction {
  id: number;
  account_iban: string | null;
  booked_on: string;
  valued_on: string | null;
  amount: string;
  currency: string;
  counterparty: string | null;
  remittance: string | null;
  end_to_end_id: string | null;
  status: 'proposed' | 'unmatched' | 'confirmed' | string;
  proposed_document_id: number | null;
  proposal_reason: string | null;
  confirmed_document_id: number | null;
  payment_id: number | null;
  confirmed_at: string | null;
}

export interface StatementImportResult {
  imported: number;
  duplicates: number;
  proposed: number;
  unmatched: number;
  transactions: BankTransaction[];
}

export interface ConfirmTransactionInput {
  document_id: number;
  paid_on?: string | null;
  note?: string | null;
}

/**
 * Upload a CAMT statement. The import only prepares decisions: an entry becomes a
 * payment when its match is confirmed, so nothing here changes a document.
 */
async function importStatement(file: File): Promise<StatementImportResult> {
  const form = new FormData();
  form.append('file', file);
  const headers: Record<string, string> = {};
  const token = getAuthToken();
  if (token) headers['Authorization'] = `Bearer ${token}`;
  const response = await fetch(`${API_BASE}/bank-transactions/camt`, { method: 'POST', headers, body: form });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    // `detail` is either a plain string or {code, message} (413, 422 refusals).
    const detail = error?.detail;
    const message = typeof detail === 'string' ? detail : detail?.message;
    const code = typeof detail?.code === "string" ? detail.code : null;
    throw new ApiError(message || `HTTP ${response.status}`, response.status, code);
  }
  return response.json();
}

export const bankingApi = {
  importStatement,
  list: (params: { status?: string; limit?: number; offset?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.status) search.set('status', params.status);
    if (params.limit) search.set('limit', String(params.limit));
    if (params.offset) search.set('offset', String(params.offset));
    const query = search.toString();
    return request<BankTransaction[]>(`/bank-transactions${query ? `?${query}` : ''}`);
  },
  confirm: (transactionId: number, input: ConfirmTransactionInput) =>
    request<BankTransaction>(`/bank-transactions/${transactionId}/confirm`, {
      method: 'POST',
      body: JSON.stringify(input),
    }),
};
