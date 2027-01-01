import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';

import { render } from '../../utils';
import { server } from '../../mocks/server';
import { BatchInvoiceDialog } from '../../../components/orders/BatchInvoiceDialog';
import i18n from '../../../i18n';
import { setAuthToken } from '../../../api/client';

const pricedOrder = {
  order_id: 41,
  order_number: 'AUF-2026-00001',
  ordered_on: '2026-05-04',
  net_amount: '50.00',
  currency: 'EUR',
  billable: true,
  reason: null,
  lines: [
    {
      position: 1,
      description: 'Namensschild 120 mm',
      quantity: '2',
      unit_code: 'C62',
      unit_price: '25.00',
      net_amount: '50.00',
      tax_category_code: 'S',
      tax_rate: '19.00',
      order_id: 41,
      order_number: 'AUF-2026-00001',
    },
  ],
};

const secondOrder = {
  ...pricedOrder,
  order_id: 42,
  order_number: 'AUF-2026-00002',
  net_amount: '56.50',
  lines: [
    {
      ...pricedOrder.lines[0],
      position: 1,
      description: 'Gehaeuse',
      quantity: '1',
      unit_price: '40.00',
      net_amount: '40.00',
      order_id: 42,
      order_number: 'AUF-2026-00002',
    },
    {
      ...pricedOrder.lines[0],
      position: 2,
      description: 'Montage',
      quantity: '3',
      unit_price: '5.50',
      net_amount: '16.50',
      order_id: 42,
      order_number: 'AUF-2026-00002',
    },
  ],
};

const blockedOrder = {
  order_id: 43,
  order_number: 'AUF-2026-00003',
  ordered_on: '2026-05-05',
  net_amount: '0.00',
  currency: 'EUR',
  billable: false,
  reason: 'missing_unit_price',
  lines: [],
};

function previewResponse(candidates: readonly object[], truncated = false) {
  return { customer_id: 11, business_profile_id: 3, currency: 'EUR', net_total: '106.50', billable_count: 2, truncated, candidates };
}

const createdDraft = {
  document_id: 900,
  document_type: 'invoice',
  customer_id: 11,
  business_profile_id: 3,
  language: 'de-DE',
  currency: 'EUR',
  net_amount: '106.50',
  tax_amount: '13.46',
  total_amount: '119.96',
  line_count: 3,
  order_ids: [41, 42],
  target_path: '/orders/lexware?document=900',
};

const sumText = () => screen.getByTestId('batch-invoice-total').textContent ?? '';

describe('batch invoice dialog', () => {
  beforeEach(() => {
    setAuthToken(null);
    server.use(http.get('/api/v1/customers/11/batch-invoice', () => HttpResponse.json(previewResponse([pricedOrder, secondOrder]))));
  });

  afterEach(async () => {
    cleanup();
    vi.restoreAllMocks();
    await i18n.changeLanguage('en');
  });

  it('preselects every billable order and sums them', async () => {
    render(<BatchInvoiceDialog customerId={11} onClose={() => {}} />);

    expect(await screen.findByText(/AUF-2026-00001/)).toBeInTheDocument();
    expect(sumText()).toMatch(/106[.,]50/);
  });

  it('drops a deselected order from the sum', async () => {
    render(<BatchInvoiceDialog customerId={11} onClose={() => {}} />);

    const checkbox = await screen.findByRole('checkbox', { name: 'AUF-2026-00002' });
    fireEvent.click(checkbox);

    await waitFor(() => expect(sumText()).toMatch(/50[.,]00/));
  });

  it('posts the chosen orders and shows the created draft', async () => {
    const bodies: Array<Record<string, unknown>> = [];
    server.use(
      http.post('/api/v1/customers/11/batch-invoice', async ({ request }) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json(createdDraft, { status: 201 });
      }),
    );

    render(<BatchInvoiceDialog customerId={11} onClose={() => {}} />);

    // The button stays disabled until the preview has selected the orders.
    await screen.findByText(/AUF-2026-00001/);
    fireEvent.click(screen.getByRole('button', { name: 'Create draft' }));

    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ order_ids: [41, 42] });
    expect(await screen.findByText(/Draft created/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open draft' })).toHaveAttribute(
      'href',
      '/orders/lexware?document=900',
    );
  });

  it('leaves an order without a usable position out of the selection', async () => {
    server.use(
      http.get('/api/v1/customers/11/batch-invoice', () =>
        HttpResponse.json(previewResponse([pricedOrder, blockedOrder])),
      ),
    );

    render(<BatchInvoiceDialog customerId={11} onClose={() => {}} />);

    const blocked = await screen.findByRole('checkbox', { name: 'AUF-2026-00003' });
    expect(blocked).toBeDisabled();
    expect(screen.getByText(/no unit price/i)).toBeInTheDocument();
    await waitFor(() => expect(sumText()).toMatch(/50[.,]00/));
  });

  it('reports a failed create instead of pretending it worked', async () => {
    server.use(
      http.post('/api/v1/customers/11/batch-invoice', () =>
        HttpResponse.json({ detail: { code: 'resource_in_use', message: 'not billable' } }, { status: 409 }),
      ),
    );

    render(<BatchInvoiceDialog customerId={11} onClose={() => {}} />);

    await screen.findByText(/AUF-2026-00001/);
    fireEvent.click(screen.getByRole('button', { name: 'Create draft' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(/could not be created/i);
    expect(screen.queryByRole('link', { name: 'Open draft' })).not.toBeInTheDocument();
  });
});
