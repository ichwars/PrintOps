import { request } from './core';
import type {
  BatchInvoiceCreate,
  BatchInvoiceDraft,
  BatchInvoicePreview,
  CustomerHistoryParams,
  CustomerHistoryResponse,
  CustomerTask,
  CustomerTaskCreate,
  CustomerTaskListParams,
  CustomerTaskListResponse,
  CustomerTaskUpdate,
} from './types/customerFile';

function taskQuery(params: CustomerTaskListParams): string {
  const search = new URLSearchParams();
  if (params.customerId !== undefined) search.set('customer_id', String(params.customerId));
  if (params.status) search.set('status', params.status);
  if (params.kind) search.set('kind', params.kind);
  if (params.search?.trim()) search.set('search', params.search.trim());
  if (params.dueBefore) search.set('due_before', params.dueBefore);
  if (params.sort) search.set('sort', params.sort);
  if (params.direction) search.set('direction', params.direction);
  if (params.limit !== undefined) search.set('limit', String(params.limit));
  if (params.offset !== undefined) search.set('offset', String(params.offset));
  return search.toString();
}

export const customerFileMethods = {
  getCustomerHistory: (customerId: number, params: CustomerHistoryParams = {}) => {
    const search = new URLSearchParams();
    if (params.search?.trim()) search.set('search', params.search.trim());
    if (params.kinds?.length) search.set('kinds', params.kinds.join(','));
    if (params.limit !== undefined) search.set('limit', String(params.limit));
    if (params.offset !== undefined) search.set('offset', String(params.offset));
    const query = search.toString();
    return request<CustomerHistoryResponse>(`/customers/${customerId}/history${query ? `?${query}` : ''}`);
  },

  getCustomerTasks: (customerId: number, params: CustomerTaskListParams = {}) =>
    request<CustomerTaskListResponse>(`/customers/${customerId}/tasks?${taskQuery(params)}`),

  getTasks: (params: CustomerTaskListParams = {}) =>
    request<CustomerTaskListResponse>(`/customers/tasks?${taskQuery(params)}`),

  createCustomerTask: (customerId: number, data: CustomerTaskCreate) =>
    request<CustomerTask>(`/customers/${customerId}/tasks`, {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  updateCustomerTask: (customerId: number, taskId: number, data: CustomerTaskUpdate) =>
    request<CustomerTask>(`/customers/${customerId}/tasks/${taskId}`, {
      method: 'PUT',
      body: JSON.stringify(data),
    }),

  deleteCustomerTask: (customerId: number, taskId: number) =>
    request<void>(`/customers/${customerId}/tasks/${taskId}`, { method: 'DELETE' }),

  getBatchInvoicePreview: (customerId: number) =>
    request<BatchInvoicePreview>(`/customers/${customerId}/batch-invoice`),

  createBatchInvoice: (customerId: number, data: BatchInvoiceCreate) =>
    request<BatchInvoiceDraft>(`/customers/${customerId}/batch-invoice`, {
      method: 'POST',
      body: JSON.stringify(data),
    }),
};
