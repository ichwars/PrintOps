/**
 * The bank statement dialog (#640): an import only proposes, and the payment is
 * recorded by the confirmation alone.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import { BankStatementDialog } from '../../components/orders/BankStatementDialog';
import i18n from '../../i18n';
import { server } from '../mocks/server';
import { render } from '../utils';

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

function listHandler(rows: unknown[]) {
  return http.get('*/bank-transactions', () => HttpResponse.json(rows));
}

afterEach(() => {
  server.resetHandlers();
  vi.restoreAllMocks();
});

describe('BankStatementDialog', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
  });

  it('shows the proposal an import left for a decision', async () => {
    server.use(listHandler([proposed, unmatched]));

    render(<BankStatementDialog onClose={() => {}} />);

    expect(await screen.findByText('Kunde Nord')).toBeInTheDocument();
    expect(screen.getByText('invoice number in the reference')).toBeInTheDocument();
    expect(screen.getByText('Without match')).toBeInTheDocument();
  });

  it('records the payment of the proposed invoice only after the confirmation', async () => {
    const bodies: unknown[] = [];
    server.use(
      listHandler([proposed]),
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
      http.get('*/bank-transactions', () => HttpResponse.json([proposed])),
    );

    render(<BankStatementDialog onClose={() => {}} />);

    const confirm = await screen.findByRole('button', { name: 'Record payment' });
    // Nothing has been booked before the click.
    expect(bodies).toEqual([]);

    await userEvent.click(confirm);

    await waitFor(() => expect(bodies).toEqual([{ document_id: 12 }]));
  });

  it('keeps an entry without a proposal out of the confirmation until an invoice is entered', async () => {
    server.use(listHandler([unmatched]));

    render(<BankStatementDialog onClose={() => {}} />);

    const row = (await screen.findByText('Unbekannt GmbH')).closest('tr');
    expect(row).not.toBeNull();
    const confirm = within(row as HTMLElement).getByRole('button', { name: 'Record payment' });
    expect(confirm).toBeDisabled();

    const field = within(row as HTMLElement).getByRole('spinbutton');
    await userEvent.type(field, '42');
    expect(confirm).toBeEnabled();
  });

  it('reports what an import did', async () => {
    server.use(
      listHandler([]),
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
});
