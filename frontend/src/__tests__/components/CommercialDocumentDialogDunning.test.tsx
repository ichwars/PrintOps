/**
 * The dunning section of the document dialog (#640): the stage is visible, and a
 * notice is prepared by the click alone, never silently.
 */

import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import { CommercialDocumentDialog } from '../../components/orders/CommercialDocumentDialog';
import i18n from '../../i18n';
import { server } from '../mocks/server';
import { render } from '../utils';

const document = {
  id: 12,
  number: 'RE-2027-0007',
  business_profile_id: 1,
  customer_id: 3,
  customer_display_name: 'Kunde Nord',
  document_type: 'invoice',
  status: 'issued',
  technical_status: 'issued',
  lock_version: 4,
  version: 4,
  currency: 'EUR',
  issue_date: '2026-12-20',
  due_date: '2027-01-03',
  payment_status: 'unpaid',
  open_amount: '119.00',
  paid_amount: '0.00',
  subtotal_amount: '100.00',
  tax_amount: '19.00',
  total_amount: '119.00',
  payments: [],
  lines: [],
  relations: [],
  artifacts: [],
};

const stage = {
  level: 1,
  wait_days: 14,
  fee: '5.00',
  charge_interest: true,
  new_due_days: 14,
  escalation_hint: null,
};

const dunning = {
  document_id: 12,
  payment_status: 'unpaid',
  open_amount: '119.00',
  due_date: '2027-01-03',
  overdue_days: 9,
  current_level: 0,
  next_level: 1,
  next_kind: 'reminder',
  next_stage: stage,
  due_now: true,
  blocked_reason: null,
  stages: [stage],
};

const notice = {
  id: 3,
  document_id: 12,
  notice_document_id: 19,
  level: 1,
  kind: 'reminder',
  wait_days: 14,
  fee: '5.00',
  interest: '1.20',
  new_due_date: '2027-01-17',
  raised_on: '2027-01-12',
};

function documentHandler() {
  return http.get('*/commercial-documents/12', () => HttpResponse.json(document));
}

function catalogHandler() {
  return http.get('*/commercial-documents/catalog', () =>
    HttpResponse.json({
      document_types: [
        {
          key: 'invoice',
          einvoice: true,
          issuer_role: 'seller',
          has_payment_terms: true,
          has_tax: true,
          allowed_successors: [],
        },
      ],
      tax_rule_version: '1',
      einvoice_rule_versions: {},
    }),
  );
}

function dunningHandler(status: Record<string, unknown> = dunning) {
  return http.get('*/commercial-documents/12/dunning', () => HttpResponse.json(status));
}

describe('CommercialDocumentDialog dunning section', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
  });

  afterEach(() => {
    server.resetHandlers();
  });

  it('names the stage and prepares the next one only when asked', async () => {
    const bodies: unknown[] = [];
    server.use(
      documentHandler(),
      catalogHandler(),
      dunningHandler(),
      http.post('*/commercial-documents/12/dunning-notices', async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json(notice);
      }),
    );

    render(<CommercialDocumentDialog id={12} onClose={() => {}} />);

    const section = await screen.findByRole('region', { name: 'Dunning' });
    // "Stage 0 · Next stage 1 (14 days) · 9 days overdue"
    expect(within(section).getByText('Stage')).toBeInTheDocument();
    expect(within(section).getByText('0')).toBeInTheDocument();
    expect(within(section).getByText(/Next stage 1 \(14 days\)/)).toBeInTheDocument();
    expect(bodies).toEqual([]);

    await userEvent.click(screen.getByRole('button', { name: 'Prepare stage 1' }));

    await waitFor(() => expect(bodies).toEqual([{}]));
    expect(await screen.findByText(/Prepared: Stage 1/)).toBeInTheDocument();
    expect(screen.getByText(/1\.20 interest/)).toBeInTheDocument();
  });

  it('explains a blocked stage in words and keeps the button away', async () => {
    server.use(
      documentHandler(),
      catalogHandler(),
      dunningHandler({ ...dunning, due_now: false, blocked_reason: 'deadline_not_reached' }),
    );

    render(<CommercialDocumentDialog id={12} onClose={() => {}} />);

    // The backend code is mapped to a sentence, not printed as an identifier.
    expect(
      await screen.findByText('Not preparable: The waiting period of this stage has not passed yet.'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/deadline_not_reached/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Prepare stage 1' })).not.toBeInTheDocument();
  });
});
