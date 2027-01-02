/**
 * The incoming invoices page (#639): a proposal is shown, an import keeps what
 * the backend accepted, and nothing is filed without the confirmation.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import { IncomingDocumentsPage } from '../../pages/IncomingDocumentsPage';
import i18n from '../../i18n';
import { server } from '../mocks/server';
import { render } from '../utils';

const auth = vi.hoisted(() => ({ permissions: new Set<string>() }));
vi.mock('../../contexts/AuthContext', async () => ({
  ...await vi.importActual<typeof import('../../contexts/AuthContext')>('../../contexts/AuthContext'),
  useAuth: () => ({ hasPermission: (permission: string) => auth.permissions.has(permission) }),
}));

const document = {
  id: 7,
  sha256: 'a'.repeat(64),
  source_kind: 'upload',
  original_filename: 'rechnung.xml',
  content_type: 'application/xml',
  byte_size: 2048,
  standard: 'xrechnung',
  syntax: 'ubl',
  profile: 'xrechnung',
  document_type_code: '380',
  document_number: 'LR-2026-0042',
  issue_date: '2026-12-20',
  due_date: '2027-01-03',
  delivery_date: null,
  currency: 'EUR',
  seller_name: 'Lieferant Nord GmbH',
  seller_vat_id: 'DE123456789',
  buyer_name: 'PrintOps',
  buyer_vat_id: null,
  buyer_reference: null,
  order_reference: null,
  line_net: '100.00',
  tax_total: '19.00',
  grand_total: '119.00',
  payable_amount: '119.00',
  validation_status: 'valid',
  rule_versions: {},
  status: 'imported',
  imported_by_id: 1,
  imported_at: '2026-12-21T09:00:00Z',
};

const detail = {
  ...document,
  assignment: null,
  supplier_proposal: {
    supplier_id: 4,
    name: 'Lieferant Nord GmbH',
    reason: 'seller_name',
  },
  purchase_order_proposal: null,
};

function listHandler(rows: unknown[] = [document]) {
  return http.get('/api/v1/incoming-documents', () => HttpResponse.json(rows));
}

function detailHandler() {
  return http.get('/api/v1/incoming-documents/7', () => HttpResponse.json(detail));
}

function historyHandler(rows: unknown[] = [
  { id: 1, action: 'incoming_document_imported', at: '2026-12-21T09:00:00Z', actor_id: 1, actor_username: 'ichwars', reason: null },
]) {
  return http.get('/api/v1/incoming-documents/7/history', () => HttpResponse.json(rows));
}

function optionsHandlers() {
  return [
    http.get('*/suppliers*', () => HttpResponse.json({ items: [{ id: 4, name: 'Lieferant Nord GmbH' }], total: 1, limit: 200, offset: 0 })),
    http.get('*/warehouse-purchase-orders', () => HttpResponse.json([])),
  ];
}

describe('Incoming documents page', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
    auth.permissions = new Set(['incoming_documents:read', 'incoming_documents:import', 'inventory:read']);
  });

  it('shows what arrived and what it probably belongs to', async () => {
    server.use(listHandler(), detailHandler(), historyHandler(), ...optionsHandlers());

    render(<IncomingDocumentsPage />);

    expect(await screen.findByText('LR-2026-0042')).toBeInTheDocument();
    expect(screen.getByText('Lieferant Nord GmbH')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'LR-2026-0042' }));

    const proposal = await screen.findByRole('region', { name: 'Probably belongs to' });
    expect(within(proposal).getByText('Lieferant Nord GmbH')).toBeInTheDocument();
    // The history names the step and who took it, instead of printing its code.
    const history = await screen.findByRole('region', { name: 'History' });
    expect(await within(history).findByText('Imported')).toBeInTheDocument();
    expect(within(history).getByText(/ichwars · 2026-12-21T09:00:00Z/)).toBeInTheDocument();
  });

  it('files nothing until the confirmation names a target', async () => {
    const posts: unknown[] = [];
    server.use(
      listHandler(),
      detailHandler(),
      historyHandler(),
      ...optionsHandlers(),
      http.post('/api/v1/incoming-documents/7/assignment', async ({ request }) => {
        posts.push(await request.json());
        return HttpResponse.json({ ...detail, status: 'assigned' });
      }),
    );

    render(<IncomingDocumentsPage />);

    await screen.findByText('LR-2026-0042');
    await userEvent.click(screen.getByRole('button', { name: 'LR-2026-0042' }));

    const confirm = await screen.findByRole('button', { name: 'File' });
    // Nothing chosen yet: the button stays away from a post.
    expect(confirm).toBeDisabled();
    expect(posts).toEqual([]);
  });

  it('uploads the chosen file and names what the backend accepted', async () => {
    const sizes: number[] = [];
    server.use(
      listHandler([]),
      optionsHandlers()[0],
      optionsHandlers()[1],
      http.post('/api/v1/incoming-documents', async ({ request }) => {
        const body = await request.formData();
        // jsdom hands the entry back as a Blob-like object without the name the
        // browser would send, so the test checks that the file itself arrived.
        const file = body.get('file') as { size?: number } | null;
        sizes.push(file?.size ?? 0);
        return HttpResponse.json(
          {
            ...document,
            validation_report: {
              findings: [
                { rule_id: 'BR-DE-17', severity: 'warning', message: 'Leitweg-ID is missing', field_path: 'BT-10' },
              ],
            },
          },
          { status: 201 },
        );
      }),
    );

    render(<IncomingDocumentsPage />);

    const input = await screen.findByLabelText('Import');
    await userEvent.upload(input, new File(['<xml/>'], 'rechnung.xml', { type: 'application/xml' }));

    await waitFor(() => expect(sizes).toHaveLength(1));
    expect(sizes[0]).toBeGreaterThan(0);
    expect(await screen.findByText(/Imported: LR-2026-0042/)).toBeInTheDocument();
    // An accepted invoice can still warn; the status alone would hide it.
    expect(screen.getByText(/Warnings: 1/)).toBeInTheDocument();
  });

  it('names the missing inventory permission instead of an empty picker', async () => {
    auth.permissions = new Set(['incoming_documents:read', 'incoming_documents:import']);
    let supplierReads = 0;
    server.use(
      listHandler(),
      detailHandler(),
      historyHandler(),
      http.get('/api/v1/suppliers*', () => {
        supplierReads += 1;
        return HttpResponse.json({ items: [], total: 0, limit: 200, offset: 0 });
      }),
    );

    render(<IncomingDocumentsPage />);

    await screen.findByText('LR-2026-0042');
    await userEvent.click(screen.getByRole('button', { name: 'LR-2026-0042' }));

    expect(await screen.findByText(/requires inventory read permission/)).toBeInTheDocument();
    expect(supplierReads).toBe(0);
  });

  it('keeps a rejected document without a record', async () => {
    server.use(
      listHandler([]),
      optionsHandlers()[0],
      optionsHandlers()[1],
      http.post('/api/v1/incoming-documents', () =>
        HttpResponse.json(
          { detail: { code: 'INCOMING_DOCUMENT_INVALID', message: 'The invoice failed the rules' } },
          { status: 422 },
        )),
    );

    render(<IncomingDocumentsPage />);

    const input = await screen.findByLabelText('Import');
    await userEvent.upload(input, new File(['<xml/>'], 'broken.xml', { type: 'application/xml' }));

    expect(await screen.findByText('The invoice failed the rules')).toBeInTheDocument();
    expect(screen.queryByText(/Imported:/)).not.toBeInTheDocument();
  });

  it('reads the mailbox on demand and reports what the run did', async () => {
    auth.permissions = new Set(['incoming_documents:read', 'incoming_documents:import', 'settings:update']);
    let fetched = 0;
    server.use(
      listHandler(),
      http.post('/api/v1/incoming-documents/mail/fetch', () => {
        fetched += 1;
        return HttpResponse.json({
          status: 'ok',
          error: null,
          trigger: 'manual',
          messages_read: 3,
          messages_filed: 2,
          messages_skipped: 0,
          documents_imported: 2,
          documents_existing: 0,
          attachments_refused: 0,
          messages: [],
        });
      }),
    );

    render(<IncomingDocumentsPage />);
    await userEvent.click(await screen.findByRole('button', { name: 'Fetch mail now' }));

    await waitFor(() => expect(fetched).toBe(1));
    expect(await screen.findByText(/Mails read: 3/)).toBeInTheDocument();
  });

  it('says a failed fetch failed instead of showing empty counters', async () => {
    auth.permissions = new Set(['incoming_documents:read', 'incoming_documents:import', 'settings:update']);
    server.use(
      listHandler(),
      http.post('/api/v1/incoming-documents/mail/fetch', () =>
        HttpResponse.json({
          status: 'error',
          error: 'INCOMING_MAIL_AUTH_FAILED: authentication failed',
          trigger: 'manual',
          messages_read: 0,
          messages_filed: 0,
          messages_skipped: 0,
          documents_imported: 0,
          documents_existing: 0,
          attachments_refused: 0,
          messages: [],
        }),
      ),
    );

    render(<IncomingDocumentsPage />);
    await userEvent.click(await screen.findByRole('button', { name: 'Fetch mail now' }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The fetch failed (error)');
    expect(alert).toHaveTextContent('INCOMING_MAIL_AUTH_FAILED');
  });
});
