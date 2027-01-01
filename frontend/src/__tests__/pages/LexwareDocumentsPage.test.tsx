import i18n from '../../i18n';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import LexwareDocumentsPage from '../../pages/LexwareDocumentsPage';
import { lexwareDocumentsApi } from '../../api/client/lexware-documents';
import { documentManagementApi } from '../../api/documentManagement';
import * as clipboard from '../../utils/clipboard';
import { setAuthToken } from '../../api/client/core';
import { render } from '../utils';
import { server } from '../mocks/server';

const auth = vi.hoisted(() => ({ permissions: new Set<string>() }));
vi.mock('../../contexts/AuthContext', async () => ({
  ...await vi.importActual<typeof import('../../contexts/AuthContext')>('../../contexts/AuthContext'),
  useAuth: () => ({ hasPermission: (permission: string) => auth.permissions.has(permission) }),
}));

const document = {
  id: 12, connection_id: 4, business_profile_id: 2, company_name: 'External Co', source: 'lexware',
  external_id: 'b1895cec-754f-4d78-a7ae-a6c56609c5a2', voucher_type: 'invoice', voucher_status: 'paid',
  voucher_number: 'LX-42', voucher_date: '2026-08-01', due_date: '2026-08-14', contact_name: 'Customer Co',
  supported: true, archived: false, in_latest_sync: true, connection_enabled: true, sync_status: 'success',
  last_success_at: '2026-08-31T12:00:00Z', updated_at: '2026-08-31T12:00:00Z', version: 3, local_document_id: null,
  finance: { currency: 'EUR', total_amount: '123.45', open_amount: null, payment_state: 'unknown', payment_status: null,
    direction: 'receivable', credit: false, overdue: null, included_in_totals: false, exclusion_reason: 'unknown_payment', payment_items: [] },
  files: [],
};
const finance = { source: 'lexware', as_of: '2026-08-31', totals: [], included_count: 0, linked_count: 0, unknown_count: 1, excluded_count: 1, unsupported_count: 0, stale_connection_count: 0 };

beforeEach(async () => {
  await i18n.changeLanguage('en');
  auth.permissions = new Set(['commercial_documents:read', 'payments:read', 'commercial_documents:draft']);
  setAuthToken(null);
  server.use(
    http.get('/api/v1/business-profiles/options', () => HttpResponse.json([{ id: 2, name: 'Main profile' }])),
    http.get('/api/v1/lexware/documents', () => HttpResponse.json({ items: [document], total: 1 })),
    http.get('/api/v1/lexware/documents/12', () => HttpResponse.json(document)),
    http.get('/api/v1/lexware/finance', () => HttpResponse.json(finance)),
    http.get('/api/v1/commercial-documents', () => HttpResponse.json([{ id: 6, number: 'LOCAL-6', document_type: 'invoice', technical_status: 'issued', total_amount: '123.45', currency: 'EUR' }])),
  );
});

afterEach(() => {
  vi.restoreAllMocks();
  window.history.pushState({}, '', '/');
});

describe('Lexware documents', () => {
  it('shows missing payment data as unknown and keeps the local-link action explicit', async () => {
    render(<LexwareDocumentsPage />);
    expect(await screen.findByText('LX-42')).toBeInTheDocument();
    expect(await screen.findByText('Unknown')).toBeInTheDocument();
    expect(screen.getByText(/Not a bank balance/)).toBeInTheDocument();
    await userEvent.click(screen.getByText('LX-42'));
    expect(await screen.findByText('Manual PrintOps linkage')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'LX-42' })).toHaveFocus();
    await userEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.getByRole('row', { name: /LX-42/ })).toHaveFocus();
    expect(screen.queryByText('Settled (not necessarily a bank payment)')).not.toBeInTheDocument();
  });

  it('does not request finance or expose links and originals without payment permission', async () => {
    auth.permissions = new Set(['commercial_documents:read']);
    let financialRequests = 0;
    server.use(http.get('/api/v1/lexware/finance', () => { financialRequests++; return HttpResponse.json(finance); }));
    const { finance: _finance, files: _files, ...redacted } = document;
    server.use(
      http.get('/api/v1/lexware/documents', () => HttpResponse.json({ items: [redacted], total: 1 })),
      http.get('/api/v1/lexware/documents/12', () => HttpResponse.json(redacted)),
    );
    render(<LexwareDocumentsPage />);
    await userEvent.click(await screen.findByRole('button', { name: 'Actions: LX-42' }));
    await userEvent.click(screen.getByRole('menuitem', { name: 'Details' }));
    expect(await screen.findByText('Financial details and original files require payment read permission.')).toBeInTheDocument();
    expect(screen.queryByText('Manual PrintOps linkage')).not.toBeInTheDocument();
    expect(screen.queryByText('Separate Lexware finance')).not.toBeInTheDocument();
    expect(financialRequests).toBe(0);
  });

  it('submits the selected local document and current version; surfaces a stale link conflict', async () => {
    let body: unknown;
    server.use(http.put('/api/v1/lexware/documents/12/link', async ({ request }) => {
      body = await request.json();
      return HttpResponse.json({ detail: 'Changed' }, { status: 409 });
    }));
    render(<LexwareDocumentsPage />);
    await userEvent.click(await screen.findByRole('button', { name: 'Actions: LX-42' }));
    await userEvent.click(screen.getByRole('menuitem', { name: 'Details' }));
    await userEvent.click(screen.getByRole('combobox', { name: 'Choose a local document' }));
    await userEvent.click(await screen.findByRole('option', { name: /LOCAL-6/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Link document' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('The document changed. Reload it before retrying.');
    expect(body).toEqual({ local_document_id: 6, expected_version: 3 });
  });

  it('resets pagination when search filters change and labels unsupported types', async () => {
    const queries: URL[] = [];
    server.use(http.get('/api/v1/lexware/documents', ({ request }) => {
      queries.push(new URL(request.url));
      return HttpResponse.json({ items: [{ ...document, supported: false, voucher_type: 'deliverynote' }], total: 26 });
    }));
    render(<LexwareDocumentsPage />);
    expect(await screen.findByText('Unsupported type — not imported into finance')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Next page' }));
    await waitFor(() => expect(queries.some(query => query.searchParams.get('offset') === '25')).toBe(true));
    await userEvent.type(screen.getByLabelText('Search number or contact'), 'LX');
    await waitFor(() => expect(queries.at(-1)?.searchParams.get('search')).toBe('LX'));
    expect(queries.at(-1)?.searchParams.get('offset')).toBe('0');
  });

  it('opens the associated local document and downloads a single cached original from the row menu', async () => {
    server.use(
      http.get('/api/v1/lexware/documents', () => HttpResponse.json({
        items: [{ ...document, local_document_id: 6, connection_enabled: false, files: [{ file_id: 'original-id', cached: true }] }], total: 1,
      })),
      http.get('/api/v1/commercial-documents/6', () => HttpResponse.json({
        id: 6, number: 'LOCAL-6', document_type: 'invoice', currency: 'EUR', total_amount: '123.45',
        open_amount: '0.00', payment_status: 'paid', lines: [], artifacts: [], payments: [],
      })),
    );
    const blob = new Blob(['document']);
    const request = vi.spyOn(lexwareDocumentsApi, 'download').mockResolvedValue({ blob, filename: 'original.pdf' });
    const saveFile = vi.spyOn(clipboard, 'downloadBlob').mockImplementation(() => {});
    const user = userEvent.setup();
    render(<LexwareDocumentsPage />);
    const menu = await screen.findByRole('button', { name: 'Actions: LX-42' });
    await user.click(menu);
    await user.click(screen.getByRole('menuitem', { name: 'Open document' }));
    expect(await screen.findByRole('dialog', { name: 'Invoice LOCAL-6' })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await user.click(menu);
    await user.click(screen.getByRole('menuitem', { name: 'Download original' }));
    expect(request).toHaveBeenCalledWith(12, 'original-id');
    expect(saveFile).toHaveBeenCalledWith(blob, 'original.pdf');
  });

  it('downloads the binary original with authentication, never a token in the URL', async () => {
    setAuthToken('test-download-token');
    server.use(http.get('/api/v1/lexware/documents/12/files/original-id', ({ request }) => {
      expect(request.headers.get('Authorization')).toBe('Bearer test-download-token');
      expect(new URL(request.url).search).toBe('');
      return new HttpResponse('%PDF-original', { headers: { 'Content-Type': 'application/pdf', 'Content-Disposition': 'attachment; filename="lexware-original.pdf"' } });
    }));
    const result = await lexwareDocumentsApi.download(12, 'original-id');
    expect(result.filename).toBe('lexware-original.pdf');
    expect(result.blob.size).toBe(13);
  });
  it('exports the books as the file the backend names, with authentication', async () => {
    setAuthToken('test-export-token');
    const calls: string[] = [];
    server.use(http.get('/api/v1/accounting-export/documents.csv', ({ request }) => {
      expect(request.headers.get('Authorization')).toBe('Bearer test-export-token');
      calls.push(new URL(request.url).search);
      return new HttpResponse('number,total\n', {
        headers: {
          'Content-Type': 'text/csv',
          'Content-Disposition': 'attachment; filename="printops_belege_20270105.csv"',
        },
      });
    }));
    const saveFile = vi.spyOn(clipboard, 'downloadBlob').mockImplementation(() => {});
    const user = userEvent.setup();
    render(<LexwareDocumentsPage />);
    await screen.findByText('LX-42');
    await user.click(screen.getByRole('button', { name: 'Documents' }));
    await waitFor(() => expect(saveFile).toHaveBeenCalledOnce());
    // The filename comes from the response, not from a guess on screen.
    expect(saveFile.mock.calls[0][1]).toBe('printops_belege_20270105.csv');
    // Without a period the whole book is exported, so no filter is invented.
    expect(calls).toEqual(['']);
  });

  it('reports a refused export instead of an empty file', async () => {
    server.use(http.get('/api/v1/accounting-export/payments.csv', () =>
      HttpResponse.json({ detail: { message: 'Missing permission', code: 'forbidden' } }, { status: 403 })));
    const saveFile = vi.spyOn(clipboard, 'downloadBlob').mockImplementation(() => {});
    const user = userEvent.setup();
    render(<LexwareDocumentsPage />);
    await screen.findByText('LX-42');
    await user.click(screen.getByRole('button', { name: 'Payments' }));
    expect(await screen.findByText('The export could not be downloaded.')).toBeInTheDocument();
    expect(saveFile).not.toHaveBeenCalled();
  });

  it('opens the local document a customer-file link names', async () => {
    const getDocument = vi.spyOn(documentManagementApi, 'getDocument').mockRejectedValue(new Error('unavailable'));
    window.history.pushState({}, '', '/orders/lexware?document=6');
    render(<LexwareDocumentsPage />);
    await waitFor(() => expect(getDocument).toHaveBeenCalledWith(6));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });
});

it('renders Dutch financial separation and unknown payment data in the actual document UI', async () => {
  await i18n.changeLanguage('nl');
  render(<LexwareDocumentsPage />);
  expect(await screen.findByText('LX-42')).toBeInTheDocument();
  expect(screen.getByText('Onbekend')).toBeInTheDocument();
  expect(screen.getByText(/Geen banksaldo/)).toHaveTextContent('Lokale betalingen blijven ongewijzigd.');
  await userEvent.click(screen.getByRole('button', { name: /LX-42/ }));
  await userEvent.click(screen.getByRole('menuitem', { name: 'Gegevens' }));
  expect(await screen.findByText('Handmatige PrintOps-koppeling')).toBeInTheDocument();
  expect(screen.getByRole('combobox', { name: 'Selecteer een lokaal document' })).toBeInTheDocument();
});
