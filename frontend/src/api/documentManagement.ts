import { ApiError, getAuthToken, request } from './client';

export type DocumentType =
  | 'quotation'
  | 'order_confirmation'
  | 'delivery_note'
  | 'advance_invoice'
  | 'progress_invoice'
  | 'final_invoice'
  | 'eu_invoice'
  | 'invoice'
  | 'cancellation_invoice'
  | 'invoice_correction'
  | 'commercial_credit_note'
  | 'payment_reminder'
  | 'dunning_notice'
  | 'self_billing';

export type ConfigurationStatus = 'draft' | 'scheduled' | 'active' | 'superseded';
export type ReadinessStatus = 'ready' | 'warnings' | 'blocked';

export interface DocumentCatalogItem {
  key: DocumentType;
  einvoice: boolean;
  issuer_role: 'seller' | 'buyer';
  has_payment_terms: boolean;
  has_tax: boolean;
  allowed_successors: DocumentType[];
}

export interface DocumentCatalogResponse {
  document_types: DocumentCatalogItem[];
  tax_rule_version: string;
  einvoice_rule_versions: Record<string, string>;
}

export interface PlaceholderCatalogResponse {
  placeholders: string[];
  text_block_purposes: string[];
}

export interface DocumentConfigurationSummary {
  id: number;
  business_profile_id: number;
  document_type: DocumentType;
  language: string;
  version: number;
  status: ConfigurationStatus;
  effective_from: string | null;
  lock_version: number;
  change_reason: string | null;
  created_by_id: number | null;
  published_by_id: number | null;
  created_at: string;
  updated_at: string;
  published_at: string | null;
  publication_validation_status: string | null;
  rule_versions: Record<string, string>;
}

export interface DocumentAuditEvent {
  id: number;
  action: string;
  object_type: string;
  object_id: number;
  actor_id: number | null;
  reason: string | null;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  correlation_id: string;
  created_at: string;
}

export interface PaymentPolicyDraft {
  payment_term_days: number;
  currency: string;
  due_date_basis: string;
  payment_methods: string[];
  discount_days: number;
  discount_percent: string;
  installments: Array<{ percent: string; due_days: number }>;
  prepayment_percent: string;
  installment_enabled: boolean;
  bank_account_id: number | null;
  bank_assignments: Array<{ bank_account_id: number; is_default: boolean }>;
  use_term_in_invoice_text: boolean;
}

export interface BasicPolicyDraft {
  subject: string;
  validity_days: number | null;
  date_rule: string;
  rounding_mode: string;
  reference_requirements: Record<string, boolean>;
  allowed_successors: DocumentType[];
}

export interface ContentPolicyDraft {
  include_calculation_data: boolean;
  visible_content: Record<string, boolean>;
}

export interface TaxPolicyDraft {
  allowed_cases: string[];
  decision_rules: Record<string, unknown>;
  allow_override: boolean;
}

export interface EInvoicePolicyDraft {
  requirement: string;
  en16931_version: string;
  cius_name: string;
  cius_version: string;
  syntax: string;
  zugferd_profile: string;
  process_identifier: string | null;
  seller_identifier: string | null;
  seller_identifier_scheme: string | null;
  default_payment_method: string | null;
  bank_account_id: number | null;
  recipient_requirements: Record<string, unknown>;
}

export interface DunningPolicyDraft {
  enabled: boolean;
  annual_interest_rate: string;
  flat_fee: string;
  stages: Array<{
    level: number;
    wait_days: number;
    fee: string;
    charge_interest: boolean;
    new_due_days: number;
    body: string;
    escalation_hint: string | null;
  }>;
}

export interface DocumentConfigurationDraft {
  document_type: DocumentType;
  language: string;
  basic: BasicPolicyDraft;
  payment: PaymentPolicyDraft;
  dunning: DunningPolicyDraft;
  content: ContentPolicyDraft;
  tax: TaxPolicyDraft;
  einvoice: EInvoicePolicyDraft;
  text_blocks: Array<{
    purpose: string;
    body: string;
    condition: Record<string, unknown> | null;
    position: number;
  }>;
}

export interface PolicyFinding {
  severity: 'warning' | 'blocker';
  code: string;
  field_path: string;
  message_key: string;
  rule_id: string | null;
}

export interface ReadinessFinding extends PolicyFinding {
  correction: string;
}

export interface DocumentConfigurationDetail extends DocumentConfigurationSummary {
  policy: DocumentConfigurationDraft | null;
  validation_findings: PolicyFinding[];
}

export interface ReadinessReport {
  context: 'configuration' | 'document';
  status: ReadinessStatus;
  findings: ReadinessFinding[];
}

export interface SourcedValue<T> {
  value: T;
  source: 'system' | 'business_profile' | 'customer' | 'configuration' | 'document';
  overridable: boolean;
}

export interface EffectiveDocumentPolicy {
  configuration_id: number;
  configuration_version: number;
  basic: Record<string, SourcedValue<unknown>>;
  payment: Record<string, SourcedValue<unknown>>;
  content: Record<string, SourcedValue<unknown>>;
  tax: Record<string, SourcedValue<unknown>>;
  einvoice: Record<string, SourcedValue<unknown>>;
  text_blocks: Array<{
    purpose: string;
    body: SourcedValue<string>;
    condition: Record<string, unknown> | null;
    position: number;
  }>;
}

export interface EffectivePolicyContext {
  business_profile_id: number;
  customer_id?: number | null;
  document_type: DocumentType;
  language: string;
  document_overrides?: Record<string, unknown>;
}

export interface EInvoiceArtifact {
  id: number;
  document_id: number;
  document_number: string | null;
  kind: string;
  content_type: string;
  sha256: string;
  validation_status: string;
  rule_versions: Record<string, unknown>;
  original_role: 'original' | 'visual_copy' | 'component';
  export_manifest: Record<string, unknown>;
  created_at: string;
}

export interface CommercialDocumentArtifact {
  id: number;
  kind: 'pdf' | 'xrechnung_xml' | 'zugferd_xml' | string;
  content_type: string;
  sha256: string;
  validation_status: string;
  rule_versions: Record<string, unknown>;
  original_role: 'original' | 'visual_copy' | 'component';
  layout_configuration_id: number | null;
  layout_version: number | null;
  layout_effective_sha256: string | null;
  renderer_version: string | null;
  validator_version: string | null;
  export_manifest: Record<string, unknown>;
  created_at: string;
}

export type EInvoiceStandard = 'xrechnung' | 'zugferd';
export type EInvoiceSyntax = 'ubl_2_1' | 'cii';
export type EInvoiceProfile = 'xrechnung' | 'en16931';

export interface EInvoiceArtifactInput {
  standard: EInvoiceStandard;
  syntax: EInvoiceSyntax;
  profile: EInvoiceProfile;
}

export type PaymentStatus = 'not_applicable' | 'unpaid' | 'partially_paid' | 'paid' | 'overpaid' | 'written_off';
export type PaymentMethod = 'bank_transfer' | 'cash' | 'card' | 'paypal' | 'other';

export interface DocumentPayment {
  id: number;
  document_id: number;
  amount: string;
  /** Early-payment discount granted with this payment; settles the same way. */
  discount_amount: string;
  currency: string;
  paid_at: string;
  method: PaymentMethod;
  reference: string | null;
  note: string | null;
  recorded_by_id: number | null;
  created_at: string;
}

export interface CommercialDocumentLine {
  id: number;
  position: number;
  description: string;
  quantity: string;
  unit_code: string;
  unit_price: string;
  net_amount: string;
  tax_category_code: string;
  tax_rate: string;
  product_identifier: string | null;
  line_kind: string;
  warehouse_article_id: number | null;
}

export interface DocumentRelation {
  id: number;
  direction: 'predecessor' | 'successor';
  relation_type: string;
  document_id: number;
  document_type: DocumentType | null;
  number: string | null;
  relation_data: Record<string, unknown>;
}

export interface CommercialDocument {
  id: number;
  document_type: DocumentType;
  business_profile_id: number;
  customer_id: number | null;
  customer_display_name?: string | null;
  source_offer_id: number | null;
  source_order_id: number | null;
  number: string | null;
  external_issuer_number: string | null;
  technical_status: string;
  business_status: string;
  payment_status: PaymentStatus;
  issue_date: string | null;
  service_date: string | null;
  due_date: string | null;
  language: string;
  currency: string;
  subtotal_amount: string;
  tax_amount: string;
  total_amount: string;
  open_amount: string;
  content_options: Record<string, unknown>;
  tax_decision: Record<string, unknown>;
  lock_version: number;
  created_at: string;
  updated_at: string;
  lines: CommercialDocumentLine[];
  artifacts: CommercialDocumentArtifact[];
  payments: DocumentPayment[];
  // Where this document sits in the chain: the one it came from and the ones
  // made from it (#638). Absent on a server that predates the relation read
  // model, and empty on a document that stands alone.
  relations?: DocumentRelation[];
  snapshot_sha256: string | null;
}

export interface DocumentFilters {
  businessProfileId?: number;
  customerId?: number;
  documentType?: DocumentType;
  status?: string;
}

/** One unpaid or partially paid document, seen as an open item (#640). */
export interface OpenItem {
  document_id: number;
  document_number: string | null;
  document_type: string;
  business_profile_id: number;
  customer_id: number | null;
  customer_name: string | null;
  issue_date: string | null;
  due_date: string | null;
  currency: string;
  total_amount: string;
  paid_amount: string;
  discount_total: string;
  open_amount: string;
  payment_status: PaymentStatus;
  overdue_days: number;
  discount: Record<string, unknown> | null;
}

export interface OpenItemsTotals {
  currency: string;
  item_count: number;
  overdue_count: number;
  open_amount: string;
  overdue_amount: string;
}

export interface OpenItemsResponse {
  as_of: string;
  item_count: number;
  totals: OpenItemsTotals[];
  items: OpenItem[];
}

/** The open items of one customer, added up per currency (#640). */
export interface CustomerOpenItems {
  customer_id: number | null;
  customer_name: string | null;
  currency: string;
  item_count: number;
  overdue_count: number;
  open_amount: string;
  overdue_amount: string;
}

/** One week of the liquidity forecast (#641). */
export interface LiquidityBucket {
  index: number;
  start_date: string;
  end_date: string;
  item_count: number;
  open_amount: string;
  overdue_amount: string;
  shifted_item_count: number;
}

/** What was already paid on the open items of one currency (#641). */
export interface LiquidityPaymentShare {
  paid_amount: string;
  discount_total: string;
}

/** The expected payment curve of one currency; currencies never mix (#641). */
export interface LiquidityCurrencyForecast {
  currency: string;
  item_count: number;
  open_total: string;
  overdue_total: string;
  overdue_item_count: number;
  overdue_within_horizon: string;
  overdue_beyond_horizon: string;
  expected_within_horizon: string;
  expected_beyond_horizon: string;
  no_due_date_total: string;
  no_due_date_count: number;
  payment_behaviour_applied: boolean;
  shifted_item_count: number;
  payments: LiquidityPaymentShare | null;
  buckets: LiquidityBucket[];
}

export interface LiquidityForecast {
  as_of: string;
  horizon_days: number;
  bucket_days: number;
  payments_included: boolean;
  item_count: number;
  currencies: LiquidityCurrencyForecast[];
}

/** One configured dunning stage: its deadline, fee and interest rule (#640). */
export interface DunningStage {
  level: number;
  wait_days: number;
  fee: string;
  charge_interest: boolean;
  new_due_days: number;
  escalation_hint: string | null;
}

export interface DunningStatus {
  document_id: number;
  payment_status: PaymentStatus;
  open_amount: string;
  due_date: string | null;
  overdue_days: number;
  current_level: number;
  next_level: number | null;
  next_kind: string | null;
  next_stage: DunningStage | null;
  due_now: boolean;
  blocked_reason: string | null;
  stages: DunningStage[];
}

export interface DunningNotice {
  id: number;
  document_id: number;
  notice_document_id: number | null;
  level: number;
  kind: string;
  wait_days: number;
  fee: string;
  interest: string;
  new_due_date: string | null;
  raised_on: string;
}

/** The two files the accounting export offers (#640). */
export type AccountingExportKind = 'documents' | 'payments';

export interface AccountingExportFilter {
  fromDate?: string;
  toDate?: string;
  businessProfileId?: number;
}

export interface RecordPaymentInput {
  amount: string;
  paid_at: string;
  /** Optional early-payment discount that settles part of the open amount. */
  discount_amount?: string;
  method: PaymentMethod;
  reference?: string | null;
  note?: string | null;
}

/** One position of a draft, as the create and update commands take it. */
export interface CommercialDocumentLineInput {
  position: number;
  description: string;
  quantity: string;
  unit_code: string;
  unit_price: string;
  net_amount: string;
  tax_category_code: string;
  tax_rate: string;
  product_identifier?: string | null;
  source_data?: Record<string, unknown>;
  internal_calculation?: Record<string, unknown>;
}

/** Body of `POST /commercial-documents` and, nested, of the update command. */
export interface CommercialDocumentDraftInput {
  document_type: DocumentType;
  business_profile_id: number;
  customer_id?: number | null;
  external_issuer_number?: string | null;
  issue_date?: string | null;
  service_date?: string | null;
  due_date?: string | null;
  language: string;
  currency: string;
  content_options?: Record<string, unknown>;
  tax_decision?: Record<string, unknown>;
  lines: CommercialDocumentLineInput[];
}

export interface EInvoiceValidationReport {
  artifact_id: number;
  sha256: string;
  rule_versions: Record<string, unknown>;
  [key: string]: unknown;
}

export interface ConfigurationFilters {
  businessProfileId?: number;
  documentType?: DocumentType;
  language?: string;
  status?: ConfigurationStatus;
}

function queryString(filters: ConfigurationFilters): string {
  const params = new URLSearchParams();
  if (filters.businessProfileId) params.set('business_profile_id', String(filters.businessProfileId));
  if (filters.documentType) params.set('document_type', filters.documentType);
  if (filters.language) params.set('language', filters.language);
  if (filters.status) params.set('status', filters.status);
  const value = params.toString();
  return value ? `?${value}` : '';
}

function documentQueryString(filters: DocumentFilters): string {
  const params = new URLSearchParams();
  if (filters.businessProfileId) params.set('business_profile_id', String(filters.businessProfileId));
  if (filters.customerId) params.set('customer_id', String(filters.customerId));
  if (filters.documentType) params.set('document_type', filters.documentType);
  if (filters.status) params.set('status', filters.status);
  const value = params.toString();
  return value ? `?${value}` : '';
}

async function parseDownloadError(response: Response): Promise<ApiError> {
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

export const documentManagementApi = {
  // The document catalog is the one document operators may read: the template
  // catalog asks for document_templates:read and would empty their picker.
  getCatalog: () => request<DocumentCatalogResponse>('/commercial-documents/catalog'),
  getPlaceholders: () => request<PlaceholderCatalogResponse>('/document-configurations/placeholders'),
  listConfigurations: (filters: ConfigurationFilters = {}) =>
    request<DocumentConfigurationSummary[]>(`/document-configurations/${queryString(filters)}`),
  getConfiguration: (configurationId: number) =>
    request<DocumentConfigurationDetail>(`/document-configurations/${configurationId}`),
  createConfiguration: (command: {
    business_profile_id: number;
    document_type: DocumentType;
    language: string;
    change_reason?: string | null;
  }) => request<DocumentConfigurationDetail>('/document-configurations/', {
    method: 'POST',
    body: JSON.stringify(command),
  }),
  updateConfiguration: (configurationId: number, expectedVersion: number, patch: Record<string, unknown>) =>
    request<DocumentConfigurationDetail>(`/document-configurations/${configurationId}`, {
      method: 'PATCH',
      body: JSON.stringify({ expected_version: expectedVersion, patch }),
    }),
  cloneConfiguration: (configurationId: number) =>
    request<DocumentConfigurationDetail>(`/document-configurations/${configurationId}/clone`, { method: 'POST' }),
  getConfigurationReadiness: (configurationId: number) =>
    request<ReadinessReport>(`/document-configurations/${configurationId}/readiness`),
  publishConfiguration: (configurationId: number, expectedVersion: number, effectiveFrom: string, reason: string) =>
    request<DocumentConfigurationDetail>(`/document-configurations/${configurationId}/publish`, {
      method: 'POST',
      body: JSON.stringify({ expected_version: expectedVersion, effective_from: effectiveFrom, reason }),
    }),
  withdrawConfiguration: (configurationId: number, expectedVersion: number, reason: string) =>
    request<DocumentConfigurationDetail>(`/document-configurations/${configurationId}/withdraw`, {
      method: 'POST',
      body: JSON.stringify({ expected_version: expectedVersion, reason }),
    }),
  getConfigurationHistory: (configurationId: number) =>
    request<DocumentConfigurationSummary[]>(`/document-configurations/${configurationId}/history`),
  getConfigurationAudit: (configurationId: number) =>
    request<DocumentAuditEvent[]>(`/document-configurations/${configurationId}/audit`),
  getSelectedConfiguration: async (filters: ConfigurationFilters) => {
    const configurations = await request<DocumentConfigurationSummary[]>(
      `/document-configurations/${queryString(filters)}`,
    );
    return configurations[0]
      ? request<DocumentConfigurationDetail>(`/document-configurations/${configurations[0].id}`)
      : null;
  },
  getEffectivePolicy: (context: EffectivePolicyContext) =>
    request<EffectiveDocumentPolicy>('/document-configurations/effective', {
      method: 'POST',
      body: JSON.stringify({ document_overrides: {}, ...context }),
    }),
  listDocuments: (filters: DocumentFilters = {}) =>
    request<CommercialDocument[]>(`/commercial-documents${documentQueryString(filters)}`),
  // The payable documents behind the bank statement picker: only these can take a
  // payment, and they carry the invoice number the clerk reads off the statement.
  listOpenItems: (params: { overdueOnly?: boolean; currency?: string } = {}) => {
    const search = new URLSearchParams();
    if (params.overdueOnly) search.set('overdue_only', 'true');
    if (params.currency) search.set('currency', params.currency);
    const query = search.toString();
    return request<OpenItemsResponse>(`/commercial-documents/open-items${query ? `?${query}` : ''}`);
  },
  listOpenItemsByCustomer: (params: { overdueOnly?: boolean; currency?: string } = {}) => {
    const search = new URLSearchParams();
    if (params.overdueOnly) search.set('overdue_only', 'true');
    if (params.currency) search.set('currency', params.currency);
    const query = search.toString();
    return request<CustomerOpenItems[]>(
      `/commercial-documents/open-items/by-customer${query ? `?${query}` : ''}`,
    );
  },
  // The expected payment curve of the open items (#641). The horizon is the
  // only knob: every figure is derived, so nothing has to be stored for it.
  listLiquidityForecast: (params: { horizonDays?: number; businessProfileId?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.horizonDays) search.set('horizon_days', String(params.horizonDays));
    if (params.businessProfileId) search.set('business_profile_id', String(params.businessProfileId));
    const query = search.toString();
    return request<LiquidityForecast>(`/commercial-documents/liquidity-forecast${query ? `?${query}` : ''}`);
  },
  getDocument: (documentId: number) => request<CommercialDocument>(`/commercial-documents/${documentId}`),
  // The chain actions (#638). Every command carries the version the caller
  // read, so two people editing the same document cannot overwrite each other.
  createDocument: (document: CommercialDocumentDraftInput) =>
    request<CommercialDocument>('/commercial-documents', {
      method: 'POST',
      body: JSON.stringify(document),
    }),
  updateDocument: (documentId: number, expectedVersion: number, document: CommercialDocumentDraftInput) =>
    request<CommercialDocument>(`/commercial-documents/${documentId}`, {
      method: 'PATCH',
      body: JSON.stringify({ expected_version: expectedVersion, document }),
    }),
  markDocumentReady: (documentId: number, expectedVersion: number) =>
    request<CommercialDocument>(`/commercial-documents/${documentId}/ready`, {
      method: 'POST',
      body: JSON.stringify({ expected_version: expectedVersion }),
    }),
  issueDocument: (documentId: number, expectedVersion: number, idempotencyKey: string) =>
    request<CommercialDocument>(`/commercial-documents/${documentId}/issue`, {
      method: 'POST',
      body: JSON.stringify({ expected_version: expectedVersion, idempotency_key: idempotencyKey }),
    }),
  createDocumentSuccessor: (
    documentId: number,
    expectedVersion: number,
    successorType: DocumentType,
    relationType = 'successor',
  ) =>
    request<CommercialDocument>(`/commercial-documents/${documentId}/successor`, {
      method: 'POST',
      body: JSON.stringify({
        expected_version: expectedVersion,
        successor_type: successorType,
        relation_type: relationType,
      }),
    }),
  getDunningStatus: (documentId: number) =>
    request<DunningStatus>(`/commercial-documents/${documentId}/dunning`),
  prepareDunningNotice: (documentId: number, command: { reason?: string | null } = {}) =>
    request<DunningNotice>(`/commercial-documents/${documentId}/dunning-notices`, {
      method: 'POST',
      body: JSON.stringify(command),
    }),
  listPayments: (documentId: number) =>
    request<DocumentPayment[]>(`/commercial-documents/${documentId}/payments`),
  recordPayment: (documentId: number, input: RecordPaymentInput) =>
    request<CommercialDocument>(`/commercial-documents/${documentId}/payments`, {
      method: 'POST',
      body: JSON.stringify(input),
    }),
  validateDocument: (documentId: number) =>
    request<ReadinessReport>(`/commercial-documents/${documentId}/validate`, { method: 'POST' }),
  getEInvoiceArtifact: (artifactId: number) => request<EInvoiceArtifact>(`/einvoices/${artifactId}`),
  getEInvoiceValidation: (artifactId: number) =>
    request<EInvoiceValidationReport>(`/einvoices/${artifactId}/validation`),
  getEInvoiceManifest: (artifactId: number) =>
    request<{ artifact: EInvoiceArtifact; export_manifest: Record<string, unknown> }>(
      `/einvoices/${artifactId}/manifest`,
    ),
  listDocumentArtifacts: (documentId: number) =>
    request<CommercialDocumentArtifact[]>(`/commercial-documents/${documentId}/artifacts`),
  produceDocumentArtifact: (documentId: number, input: EInvoiceArtifactInput) =>
    request<CommercialDocumentArtifact>(`/commercial-documents/${documentId}/artifacts`, {
      method: 'POST',
      body: JSON.stringify(input),
    }),
  getDocumentArtifactManifest: (documentId: number, artifactId: number) =>
    request<{ artifact: CommercialDocumentArtifact; export_manifest: Record<string, unknown> }>(
      `/commercial-documents/${documentId}/artifacts/${artifactId}/manifest`,
    ),
  downloadDocumentArtifact: async (
    documentId: number,
    artifactId: number,
  ): Promise<{ blob: Blob; filename: string }> => {
    const headers: Record<string, string> = {};
    const token = getAuthToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    const response = await fetch(
      `/api/v1/commercial-documents/${documentId}/artifacts/${artifactId}/download`,
      { headers, cache: 'no-store', credentials: 'include' },
    );
    if (!response.ok) throw await parseDownloadError(response);
    const disposition = response.headers.get('Content-Disposition');
    const filename = disposition?.match(/filename="?([^";]+)"?/i)?.[1] ?? `document-${artifactId}`;
    return { blob: await response.blob(), filename };
  },
  downloadEInvoice: async (artifactId: number): Promise<{ blob: Blob; filename: string }> => {
    const headers: Record<string, string> = {};
    const token = getAuthToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    const response = await fetch(`/api/v1/einvoices/${artifactId}/download`, {
      headers,
      cache: 'no-store',
      credentials: 'include',
    });
    if (!response.ok) throw await parseDownloadError(response);
    const disposition = response.headers.get('Content-Disposition');
    const filename = disposition?.match(/filename="?([^";]+)"?/i)?.[1] ?? `einvoice-${artifactId}.xml`;
    return { blob: await response.blob(), filename };
  },
  /**
   * The accounting export of a period, as the file the backend names.
   *
   * A CSV is not JSON, so it takes the download path: the browser needs the
   * filename from `Content-Disposition` and the auth token from the store, the
   * same way the artifact download does.
   */
  downloadAccountingExport: async (
    kind: AccountingExportKind,
    filter: AccountingExportFilter = {},
  ): Promise<{ blob: Blob; filename: string }> => {
    const query = new URLSearchParams();
    if (filter.fromDate) query.set('from_date', filter.fromDate);
    if (filter.toDate) query.set('to_date', filter.toDate);
    if (filter.businessProfileId !== undefined) {
      query.set('business_profile_id', String(filter.businessProfileId));
    }
    const suffix = query.toString() ? `?${query.toString()}` : '';
    const headers: Record<string, string> = {};
    const token = getAuthToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    const response = await fetch(`/api/v1/accounting-export/${kind}.csv${suffix}`, {
      headers,
      cache: 'no-store',
      credentials: 'include',
    });
    if (!response.ok) throw await parseDownloadError(response);
    const disposition = response.headers.get('Content-Disposition');
    const filename = disposition?.match(/filename="?([^";]+)"?/i)?.[1] ?? `printops_${kind}.csv`;
    return { blob: await response.blob(), filename };
  },
};
