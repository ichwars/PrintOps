export type CustomerHistoryKind = 'document' | 'order' | 'print_run';

export interface CustomerHistoryEntry {
  kind: CustomerHistoryKind;
  id: number;
  reference: string | null;
  label: string;
  status: string;
  occurred_on: string;
  amount: string | null;
  currency: string | null;
  target_path: string;
}

export interface CustomerHistoryResponse {
  items: CustomerHistoryEntry[];
  total: number;
  limit: number;
  offset: number;
  truncated: boolean;
}

export interface CustomerHistoryParams {
  search?: string;
  kinds?: CustomerHistoryKind[];
  limit?: number;
  offset?: number;
}

export type CustomerTaskKind = 'task' | 'follow_up';
export type CustomerTaskStatus = 'open' | 'done' | 'cancelled';
export type CustomerTaskSortKey = 'due_date' | 'title' | 'status' | 'created_at';

export interface CustomerTask {
  id: number;
  customer_id: number;
  kind: CustomerTaskKind;
  title: string;
  details: string | null;
  due_date: string | null;
  status: CustomerTaskStatus;
  assigned_user_id: number | null;
  completed_at: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface CustomerTaskListItem extends CustomerTask {
  customer_display_name: string;
}

export interface CustomerTaskCreate {
  kind?: CustomerTaskKind;
  title: string;
  details?: string | null;
  due_date?: string | null;
  assigned_user_id?: number | null;
}

export interface CustomerTaskUpdate extends CustomerTaskCreate {
  status: CustomerTaskStatus;
  version: number;
}

export interface CustomerTaskListResponse {
  items: CustomerTaskListItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface CustomerTaskListParams {
  customerId?: number;
  status?: CustomerTaskStatus;
  kind?: CustomerTaskKind;
  search?: string;
  dueBefore?: string;
  sort?: CustomerTaskSortKey;
  direction?: 'asc' | 'desc';
  limit?: number;
  offset?: number;
}

export type BatchInvoiceSkipReason =
  | 'cancelled_order'
  | 'no_accepted_variant'
  | 'no_lines'
  | 'missing_unit_price'
  | 'description_too_long'
  | 'different_business_profile'
  | 'different_currency';

export interface BatchInvoiceLine {
  position: number;
  description: string;
  quantity: string;
  unit_code: string;
  unit_price: string;
  net_amount: string;
  tax_category_code: string;
  tax_rate: string;
  order_id: number;
  order_number: string;
}

export interface BatchInvoiceCandidate {
  order_id: number;
  order_number: string;
  ordered_on: string;
  net_amount: string;
  currency: string;
  billable: boolean;
  reason: BatchInvoiceSkipReason | null;
  lines: BatchInvoiceLine[];
}

export interface BatchInvoicePreview {
  customer_id: number;
  business_profile_id: number | null;
  currency: string | null;
  net_total: string;
  billable_count: number;
  truncated: boolean;
  candidates: BatchInvoiceCandidate[];
}

export interface BatchInvoiceCreate {
  order_ids: number[];
}

export interface BatchInvoiceDraft {
  document_id: number;
  document_type: string;
  customer_id: number | null;
  business_profile_id: number;
  language: string;
  currency: string;
  net_amount: string;
  tax_amount: string;
  total_amount: string;
  line_count: number;
  order_ids: number[];
  target_path: string;
}
