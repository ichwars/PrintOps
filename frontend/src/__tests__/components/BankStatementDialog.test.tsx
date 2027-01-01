/**
 * The bank statement dialog (#640): an import only proposes, the payment is
 * recorded by the confirmation alone, and the invoice is chosen by its number.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import { BankStatementDialog } from '../../components/orders/BankStatementDialog';
import i18n from '../../i18n';
import { server } from '../mocks/server';
import { openComboboxOptions, render } from '../utils';

const proposed = {
  id: 5,
  account_iban: 'DE02120300000000202051',
  booked_on: '2027-01-04',
  valued_on: null,
  amount: '119.00',
  currency: 'EUR',
  counterparty: 'Kunde Nord',
  remittance: 'RE-2027-0007',
  end_to_end_id: null,
  status: 'proposed',
  proposed_document_id: 12,
  proposal_reason: 'invoice number in the reference',
  confirmed_document_id: null,
  payment_id: null,
  confirmed_at: null,
};

const unmatched = {
  ...proposed,
  id: 6,
  amount: '25.00',
  counterparty: 'Unbekannt GmbH',
  remittance: 'Sammelüberweisung',
  status: 'unmatched',
  proposed_document_id: null,
  proposal_reason: null,
};

function openItem(documentId: number, documentNumber: string, customerName: string) {
  return {
    document_id: documentId,
    document_number: documentNumber,
    document_type: 'invoice',
    business_profile_id: 1,
    customer_id: 3,
    customer_name: customerName,
    issue_date: '2026-12-20',
    due_date: '2027-01-03',
    currency: 'EUR',
    total_amount: '119.00',
    paid_amount: '0.00',
    discount_total: '0.00',
    open_amount: '119.00',
    payment_status: 'unpaid',
    overdue_days: 1,
    discount: null,
  };
}

const payable = [
  openItem(12, 'RE-2027-0007', 'Kunde Nord'),
  openItem(13, 'RE-2027-0008', 'Kunde Süd'),
];

function openItemsHandler(items: unknown[] = payable) {
  return http.get('*/commercial-documents/open-items', () =>
    HttpResponse.json({ as_of: '2027-01-05', item_count: items.length, totals: [], items }),
  );
}

function listHandler(pages: { rows: unknown[]; offset: number }[]) {
  return http.get('*/bank-transactions', ({ request }) => {
    const offset = Number(new URL(request.url).searchParams.get('offset') ?? '0');
    const page = pages.find((candidate) => candidate.offset === offset);
    return HttpResponse.json(page?.rows ?? []);
  });
}

afterEach(() => {
  server.resetHandlers();
  vi.restoreAllMocks();
});

describe('BankStatementDialog', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
  });

  it('shows the proposed invoice by the number the statement names', async () => {
    server.use(openItemsHandler(), listHandler([{ offset: 0, rows: [proposed, unmatched] }]));

    render(<BankStatementDialog onClose={() => {}} />);

    expect(await screen.findByText('Kunde Nord')).toBeInTheDocument();
    // Resolved from the open items, not the internal id.
    expect(screen.getAllByText('RE-2027-0007').length).toBeGreaterThan(0);
    expect(screen.getAllByText('invoice number in the reference').length).toBeGreaterThan(0);
    expect(screen.getByText('Without match')).toBeInTheDocument();
  });

  it('records the payment of the proposed invoice only after the confirmation', async () => {
    const bodies: unknown[] = [];
    server.use(
      openItemsHandler(),
      listHandler([
        { offset: 0, rows: [proposed] },
      ]),
      http.post('*/bank-transactions/5/confirm', async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json({
          ...proposed,
          status: 'confirmed',
          confirmed_document_id: 12,
          payment_id: 4,
          confirmed_at: '2027-01-04T10:00:00Z',
        });
      }),
    );

    render(<BankStatementDialog onClose={() => {}} />);

    const confirm = await screen.findByRole('button', { name: 'Record payment' });
    expect(bodies).toEqual([]);

    await userEvent.click(confirm);

    await waitFor(() => expect(bodies).toEqual([{ document_id: 12 }]));
  });

  it('lets an entry without a proposal pick its invoice by number', async () => {
    const bodies: unknown[] = [];
    server.use(
      openItemsHandler(),
      listHandler([{ offset: 0, rows: [unmatched] }]),
      http.post('*/bank-transactions/6/confirm', async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json({ ...unmatched, status: 'confirmed', confirmed_document_id: 13 });
      }),
    );

    render(<BankStatementDialog onClose={() => {}} />);

    const row = (await screen.findByText('Unbekannt GmbH')).closest('tr') as HTMLElement;
    const confirm = within(row).getByRole('button', { name: 'Record payment' });
    expect(confirm).toBeDisabled();

    const picker = within(row).getByRole('combobox');
    const options = openComboboxOptions(picker);
    expect(options.map((option) => option.textContent)).toContain('RE-2027-0008 · Kunde Süd · 119.00 EUR');
    await userEvent.click(options.find((option) => option.textContent?.startsWith('RE-2027-0008'))!);

    await waitFor(() => expect(confirm).toBeEnabled());
    await userEvent.click(confirm);

    await waitFor(() => expect(bodies).toEqual([{ document_id: 13 }]));
  });

  it('reports what an import did', async () => {
    server.use(
      openItemsHandler(),
      listHandler([{ offset: 0, rows: [] }]),
      http.post('*/bank-transactions/camt', () =>
        HttpResponse.json({ imported: 3, duplicates: 1, proposed: 2, unmatched: 1, transactions: [] }),
      ),
    );

    render(<BankStatementDialog onClose={() => {}} />);

    const file = new File(['<Document/>'], 'statement.xml', { type: 'application/xml' });
    await userEvent.upload(await screen.findByLabelText('CAMT statement'), file);
    await userEvent.click(screen.getByRole('button', { name: 'Import' }));

    expect(
      await screen.findByText('3 imported · 1 duplicates · 2 with a proposal · 1 without'),
    ).toBeInTheDocument();
  });

  it('loads the next page so an older entry stays reachable', async () => {
    const firstPage = Array.from({ length: 50 }, (_, index) => ({ ...unmatched, id: index + 1 }));
    const older = { ...unmatched, id: 99, counterparty: 'Alter Eintrag' };
    server.use(
      openItemsHandler(),
      listHandler([
        { offset: 0, rows: firstPage },
        { offset: 50, rows: [older] },
      ]),
    );

    render(<BankStatementDialog onClose={() => {}} />);

    expect((await screen.findAllByText('Unbekannt GmbH')).length).toBe(50);
    await userEvent.click(screen.getByRole('button', { name: 'Load more' }));

    expect(await screen.findByText('Alter Eintrag')).toBeInTheDocument();
    // The last page was short, so there is nothing further to fetch.
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument());
  });
});
