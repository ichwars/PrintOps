/**
 * Customer-portal client (#641).
 *
 * Deliberately separate from `api/client`: this module never attaches a bearer
 * token, never touches the internal token store and only ever talks to
 * `/api/v1/portal`. The portal session is an HttpOnly cookie, so the browser is
 * the only place it exists — a page scriptable enough to leak it would have to
 * be our own page.
 */

const BASE = '/api/v1/portal';

export class PortalApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = 'PortalApiError';
    this.status = status;
  }
}

async function portalRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    ...init,
    credentials: 'same-origin',
    headers: {
      Accept: 'application/json',
      ...(init.body ? { 'Content-Type': 'application/json' } : {}),
      ...(init.headers as Record<string, string> | undefined),
    },
  });

  if (!response.ok) {
    let detail = response.statusText;
    try {
      const payload = (await response.json()) as { detail?: unknown };
      if (typeof payload.detail === 'string') detail = payload.detail;
    } catch {
      // A non-JSON body leaves the status text as the message.
    }
    throw new PortalApiError(response.status, detail);
  }

  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export interface PortalSession {
  email: string;
  display_name: string;
  locale: string;
  expires_at: string;
}

export interface PortalDocument {
  id: number;
  number: string | null;
  document_type: string;
  issue_date: string | null;
  due_date: string | null;
  total_amount: string;
  paid_amount: string;
  open_amount: string;
  currency: string;
  payment_status: string;
  order_id: number | null;
  order_number: string | null;
  artifact_id: number | null;
}

export interface PortalOrder {
  id: number;
  number: string;
  status: string;
  created_on: string | null;
  document_count: number;
  open_amount: string;
  currency: string;
}

export interface PortalPayment {
  id: number;
  paid_at: string;
  document_id: number;
  document_number: string | null;
  amount: string;
  currency: string;
  method: string;
  reference: string | null;
}

export interface PortalAddress {
  kind: string;
  label: string | null;
  street: string;
  postal_code: string;
  city: string;
  country_code: string;
}

export interface PortalMe {
  display_name: string;
  company_name: string | null;
  first_name: string | null;
  last_name: string | null;
  vat_id: string | null;
  email: string;
  phone: string | null;
  locale: string;
  billing: PortalAddress | null;
  delivery: PortalAddress | null;
}

export interface PortalChangeRequest {
  kind: 'billing' | 'delivery' | 'email';
  street?: string;
  postal_code?: string;
  city?: string;
  country_code?: string;
  email?: string;
  note?: string;
}

export const portalApi = {
  login: (email: string, password: string, persistent: boolean) =>
    portalRequest<PortalSession>('/login', {
      method: 'POST',
      body: JSON.stringify({ email, password, persistent }),
    }),

  session: () => portalRequest<PortalSession>('/session'),

  logout: () => portalRequest<void>('/logout', { method: 'POST' }),

  documents: (kind?: string) =>
    portalRequest<{ items: PortalDocument[]; truncated: boolean }>(
      `/documents${kind ? `?kind=${encodeURIComponent(kind)}` : ''}`,
    ),

  documentPdfUrl: (documentId: number) => `${BASE}/documents/${documentId}/pdf`,

  orders: () => portalRequest<PortalOrder[]>('/orders'),

  payments: () => portalRequest<PortalPayment[]>('/payments'),

  me: () => portalRequest<PortalMe>('/me'),

  updatePhone: (phone: string | null) =>
    portalRequest<void>('/me/phone', {
      method: 'PUT',
      body: JSON.stringify({ phone }),
    }),

  requestChange: (payload: PortalChangeRequest) =>
    portalRequest<{ status: string }>('/me/change-request', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  changePassword: (currentPassword: string, newPassword: string) =>
    portalRequest<void>('/me/password', {
      method: 'POST',
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    }),

  closeAccess: (password: string) =>
    portalRequest<void>('/me/close', {
      method: 'POST',
      body: JSON.stringify({ password }),
    }),

  forgotPassword: (email: string) =>
    portalRequest<void>('/password/forgot', {
      method: 'POST',
      body: JSON.stringify({ email }),
    }),

  resetPassword: (token: string, newPassword: string) =>
    portalRequest<void>('/password/reset', {
      method: 'POST',
      body: JSON.stringify({ token, new_password: newPassword }),
    }),

  acceptInvite: (token: string, newPassword: string) =>
    portalRequest<void>('/invite/accept', {
      method: 'POST',
      body: JSON.stringify({ token, new_password: newPassword }),
    }),
};
