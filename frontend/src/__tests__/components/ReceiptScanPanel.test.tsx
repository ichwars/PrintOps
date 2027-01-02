/**
 * The receipt scan (#641): the camera is offered only when the browser has one,
 * the upload path always works, and nothing is recorded before the operator
 * confirms the proposed fields.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import { ReceiptScanPanel } from '../../components/incoming/ReceiptScanPanel';
import '../../i18n';
import { server } from '../mocks/server';
import { render } from '../utils';

const documentRow = {
  id: 11,
  sha256: 'b'.repeat(64),
  source_kind: 'scan',
  original_filename: 'beleg.png',
  content_type: 'image/png',
  byte_size: 4096,
  standard: 'scan',
  syntax: 'image',
  profile: 'ocr',
  document_type_code: null,
  document_number: null,
  issue_date: null,
  due_date: null,
  delivery_date: null,
  currency: null,
  seller_name: null,
  seller_vat_id: null,
  buyer_name: null,
  buyer_vat_id: null,
  buyer_reference: null,
  order_reference: null,
  line_net: null,
  tax_total: null,
  grand_total: null,
  payable_amount: null,
  validation_status: 'proposed',
  validation_report: { source: 'scan' },
  rule_versions: {},
  payload: {},
  status: 'proposed',
  imported_by_id: 1,
  imported_at: '2026-12-21T09:00:00Z',
};

const scanResult = {
  document: documentRow,
  created: true,
  proposal: {
    language: 'deu+eng',
    text_excerpt: ['Muster & Söhne GmbH', 'Rechnungsdatum: 05.06.2026'],
    confirmed_at: null,
    fields: [
      { key: 'supplier', value: 'muster & söhne gmbh', raw: 'Muster & Söhne GmbH', confidence: 0.72, evidence: ['Muster & Söhne GmbH'] },
      { key: 'date', value: '2026-06-05', raw: '05.06.2026', confidence: 0.99, evidence: ['Rechnungsdatum: 05.06.2026'] },
      { key: 'amount', value: '1234.56', raw: '1.234,56', confidence: 0.98, evidence: ['Gesamtbetrag 1.234,56 EUR'] },
      { key: 'invoice_number', value: 'RE-2026-0001', raw: 'RE-2026-0001', confidence: 0.95, evidence: ['Rechnungsnummer: RE-2026-0001'] },
    ],
  },
};

function withoutCamera() {
  Reflect.deleteProperty(navigator, 'mediaDevices');
}

function withCamera(getUserMedia: ReturnType<typeof vi.fn>) {
  Object.defineProperty(navigator, 'mediaDevices', { value: { getUserMedia }, configurable: true });
}

afterEach(() => {
  withoutCamera();
  vi.restoreAllMocks();
});

describe('receipt capture', () => {
  it('offers the upload path and no camera button on a browser without one', async () => {
    withoutCamera();
    render(<ReceiptScanPanel canImport onStored={vi.fn()} />);

    expect(screen.queryByRole('button', { name: 'Open camera' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Choose a picture')).toBeInTheDocument();
  });

  it('opens the rear camera when the browser offers one', async () => {
    const stop = vi.fn();
    const getUserMedia = vi.fn().mockResolvedValue({ getTracks: () => [{ stop }] });
    withCamera(getUserMedia);
    const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);

    render(<ReceiptScanPanel canImport onStored={vi.fn()} />);
    expect(getUserMedia).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Open camera' }));

    await waitFor(() => expect(play).toHaveBeenCalled());
    expect(getUserMedia).toHaveBeenCalledWith({ video: { facingMode: { ideal: 'environment' } }, audio: false });
    expect(screen.getByLabelText('Camera preview')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Take photo' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Close camera' }));
    expect(stop).toHaveBeenCalledTimes(1);
  });

  it('keeps the upload path when the camera is refused', async () => {
    const getUserMedia = vi.fn().mockRejectedValue(new Error('NotAllowedError'));
    withCamera(getUserMedia);
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);

    render(<ReceiptScanPanel canImport onStored={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Open camera' }));

    expect(await screen.findByText('The camera is not available. Pick a picture instead.')).toBeInTheDocument();
    expect(screen.getByLabelText('Choose a picture')).toBeInTheDocument();
  });
});

describe('scan result', () => {
  it('shows the proposal with its confidence and the line it was read from', async () => {
    server.use(
      http.post('/api/v1/incoming-documents/scan', () => HttpResponse.json(scanResult, { status: 201 })),
    );
    render(<ReceiptScanPanel canImport onStored={vi.fn()} />);

    const input = screen.getByLabelText('Choose a picture');
    await userEvent.upload(input, new File(['picture'], 'beleg.png', { type: 'image/png' }));

    expect(await screen.findByLabelText('Supplier')).toHaveValue('muster & söhne gmbh');
    expect(screen.getByLabelText('Invoice date')).toHaveValue('2026-06-05');
    expect(screen.getByLabelText('Amount')).toHaveValue('1234.56');
    expect(screen.getByLabelText('Invoice number')).toHaveValue('RE-2026-0001');
    // The confidence and its evidence are what lets a human check the guess.
    expect(screen.getByText(/Confidence: 98\s?%/)).toBeInTheDocument();
    expect(screen.getByText(/Gesamtbetrag 1\.234,56 EUR/)).toBeInTheDocument();
  });

  it('sends only what the operator accepted, after the correction', async () => {
    const bodies: unknown[] = [];
    server.use(
      http.post('/api/v1/incoming-documents/scan', () => HttpResponse.json(scanResult, { status: 201 })),
      http.post('/api/v1/incoming-documents/11/scan/confirm', async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json({ ...scanResult, proposal: { ...scanResult.proposal, confirmed_at: '2026-12-21T10:00:00Z' } });
      }),
    );
    render(<ReceiptScanPanel canImport onStored={vi.fn()} />);

    await userEvent.upload(
      screen.getByLabelText('Choose a picture'),
      new File(['picture'], 'beleg.png', { type: 'image/png' }),
    );
    const supplier = await screen.findByLabelText('Supplier');
    await userEvent.clear(supplier);
    await userEvent.type(supplier, 'Muster und Söhne GmbH');
    await userEvent.click(screen.getByRole('button', { name: 'Confirm and record' }));

    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({
      supplier_name: 'Muster und Söhne GmbH',
      issue_date: '2026-06-05',
      amount: '1234.56',
      document_number: 'RE-2026-0001',
    });
    expect(await screen.findByText(/Recorded as document/)).toBeInTheDocument();
  });

  it('names a missing text recognition instead of offering a retry', async () => {
    server.use(
      http.post('/api/v1/incoming-documents/scan', () =>
        HttpResponse.json(
          { detail: { code: 'INCOMING_SCAN_OCR_UNAVAILABLE', message: 'Text recognition is not installed' } },
          { status: 501 },
        ),
      ),
    );
    render(<ReceiptScanPanel canImport onStored={vi.fn()} />);

    await userEvent.upload(
      screen.getByLabelText('Choose a picture'),
      new File(['picture'], 'beleg.png', { type: 'image/png' }),
    );

    expect(
      await screen.findByText('Text recognition is not installed on this server. Upload the e-invoice instead.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Confirm and record' })).not.toBeInTheDocument();
  });

  it('does not offer a second confirmation for an already confirmed scan', async () => {
    server.use(
      http.post('/api/v1/incoming-documents/scan', () =>
        HttpResponse.json(
          {
            document: { ...documentRow, status: 'imported', seller_name: 'Muster & Söhne GmbH' },
            proposal: { ...scanResult.proposal, confirmed_at: '2026-12-21T10:00:00Z' },
            created: false,
          },
          { status: 200 },
        ),
      ),
    );
    render(<ReceiptScanPanel canImport onStored={vi.fn()} />);

    // The same picture arriving again after the confirmation: the stored fields
    // stand, so an editable form would only invite a second, silent edit.
    await userEvent.upload(
      screen.getByLabelText('Choose a picture'),
      new File(['picture'], 'beleg.png', { type: 'image/png' }),
    );

    expect(await screen.findByText(/already confirmed/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Confirm and record' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Supplier')).not.toBeInTheDocument();
  });

  it('reports a file the backend could read as an e-invoice', async () => {
    server.use(
      http.post('/api/v1/incoming-documents/scan', () =>
        HttpResponse.json(
          { document: { ...documentRow, status: 'imported', source_kind: 'xml' }, proposal: null, created: true },
          { status: 201 },
        ),
      ),
    );
    render(<ReceiptScanPanel canImport onStored={vi.fn()} />);

    // The picker offers pictures; a file that turns out to carry an invoice XML
    // comes back without a proposal, because nothing had to be recognized.
    await userEvent.upload(
      screen.getByLabelText('Choose a picture'),
      new File(['picture'], 'beleg.png', { type: 'image/png' }),
    );

    expect(await screen.findByText(/contained a readable e-invoice/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Confirm and record' })).not.toBeInTheDocument();
  });
});
