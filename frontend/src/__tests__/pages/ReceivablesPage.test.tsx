/**
 * The open items view (#640): what is owed per document and per customer, and the
 * overdue filter narrows the request instead of hiding rows in the browser.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import i18n from '../../i18n';
import { ReceivablesPage } from '../../pages/ReceivablesPage';
import { server } from '../mocks/server';
import { render } from '../utils';

const item = {
  document_id: 12,
  document_number: 'RE-2027-0007',
  document_type: 'invoice',
  business_profile_id: 1,
  customer_id: 3,
  customer_name: 'Kunde Nord',
  issue_date: '2026-12-20',
  due_date: '2027-01-03',
  currency: 'EUR',
  total_amount: '119.00',
  paid_amount: '19.00',
  discount_total: '0.00',
  open_amount: '100.00',
  payment_status: 'partially_paid',
  overdue_days: 2,
  discount: null,
};

const overdueItem = { ...item, document_id: 13, document_number: 'RE-2026-0042', overdue_days: 30 };

function totals(items: unknown[]) {
  return {
    as_of: '2027-01-05',
    item_count: items.length,
    totals: [
      { currency: 'EUR', item_count: items.length, overdue_count: 1, open_amount: '220.00', overdue_amount: '120.00' },
    ],
    items,
  };
}

function byCustomer(items: unknown[]) {
  return [
    {
      customer_id: 3,
      customer_name: 'Kunde Nord',
      currency: 'EUR',
      item_count: items.length,
      overdue_count: 1,
      open_amount: '220.00',
      overdue_amount: '120.00',
    },
  ];
}

afterEach(() => {
  server.resetHandlers();
  vi.restoreAllMocks();
});

describe('ReceivablesPage', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
  });

  it('shows the totals and the items with what is still open', async () => {
    server.use(
      http.get('*/commercial-documents/open-items', () => HttpResponse.json(totals([item, overdueItem]))),
      http.get('*/commercial-documents/open-items/by-customer', () =>
        HttpResponse.json(byCustomer([item, overdueItem])),
      ),
    );

    render(<ReceivablesPage />);

    expect(await screen.findByText('RE-2027-0007')).toBeInTheDocument();
    expect(screen.getAllByText('100.00 EUR').length).toBe(2);
    expect(screen.getAllByText('220.00 EUR').length).toBeGreaterThan(0);
    expect(screen.getByText('30 days overdue')).toBeInTheDocument();
    // The customer roll-up names the same money once per customer.
    expect(screen.getAllByText('Kunde Nord').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Partially paid').length).toBe(2);
  });

  it('refreshes the customer balances together with the documents', async () => {
    let customerRequests = 0;
    server.use(
      http.get('*/commercial-documents/open-items', () => HttpResponse.json(totals([item]))),
      http.get('*/commercial-documents/open-items/by-customer', () => {
        customerRequests += 1;
        return HttpResponse.json(byCustomer([item]));
      }),
    );

    render(<ReceivablesPage />);
    await screen.findByText('RE-2027-0007');
    await waitFor(() => expect(customerRequests).toBe(1));

    await userEvent.click(screen.getByRole('button', { name: 'Refresh' }));

    await waitFor(() => expect(customerRequests).toBe(2));
  });

  it('asks the backend for the overdue items only', async () => {
    const requests: string[] = [];
    server.use(
      http.get('*/commercial-documents/open-items', ({ request }) => {
        requests.push(request.url);
        const overdueOnly = new URL(request.url).searchParams.get('overdue_only') === 'true';
        return HttpResponse.json(totals(overdueOnly ? [overdueItem] : [item, overdueItem]));
      }),
      http.get('*/commercial-documents/open-items/by-customer', () => HttpResponse.json([])),
    );

    render(<ReceivablesPage />);
    await screen.findByText('RE-2027-0007');

    await userEvent.click(screen.getByLabelText('Overdue only'));

    await waitFor(() => expect(screen.queryByText('RE-2027-0007')).not.toBeInTheDocument());
    expect(await screen.findByText('RE-2026-0042')).toBeInTheDocument();
    expect(requests.some((url) => url.includes('overdue_only=true'))).toBe(true);
  });

  it('says so when nothing is open', async () => {
    server.use(
      http.get('*/commercial-documents/open-items', () => HttpResponse.json(totals([]))),
      http.get('*/commercial-documents/open-items/by-customer', () => HttpResponse.json([])),
    );

    render(<ReceivablesPage />);

    expect(await screen.findByText('No open items.')).toBeInTheDocument();
  });
});
