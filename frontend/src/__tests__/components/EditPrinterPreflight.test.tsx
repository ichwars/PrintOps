/**
 * Tests for the Edit-Printer setup-time pre-flight.
 *
 * Editing a printer runs the same connection diagnostic on save as the
 * Add-Printer dialog, and warns (rather than blocks) when a check fails.
 */

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '../utils';
import { PrintersPage } from '../../pages/PrintersPage';
import { api } from '../../api/client';
import type { PrinterDiagnosticResult } from '../../api/client';
import { http, HttpResponse } from 'msw';
import { server } from '../mocks/server';

const mockPrinter = {
  id: 1,
  name: 'X1 Carbon',
  ip_address: '192.168.1.100',
  serial_number: '00M09A350100001',
  access_code: '12345678',
  model: 'X1C',
  enabled: true,
  nozzle_diameter: 0.4,
  nozzle_type: 'hardened_steel',
  location: null,
  auto_archive: true,
  created_at: '2024-01-01T00:00:00Z',
  updated_at: '2024-01-01T00:00:00Z',
};

const mockStatus = {
  connected: true,
  state: 'IDLE',
  progress: 0,
  layer_num: 0,
  total_layers: 0,
  temperatures: { nozzle: 25, bed: 25, chamber: 25 },
  remaining_time: 0,
  filename: null,
  wifi_signal: -50,
  vt_tray: [],
};

async function openEditModal() {
  render(<PrintersPage />);
  await waitFor(() => expect(screen.getByText('X1 Carbon')).toBeInTheDocument());

  // Open the per-printer actions menu (kebab button), then click Edit.
  const menuBtn = [...document.querySelectorAll('button')].find((b) =>
    b.querySelector('.lucide-ellipsis-vertical'),
  )!;
  await userEvent.click(menuBtn);
  await userEvent.click(await screen.findByRole('button', { name: /^edit$/i }));
  await screen.findByText('Edit Printer');
}

describe('EditPrinterModal pre-flight', () => {
  beforeEach(() => {
    server.use(
      http.get('/api/v1/printers/', () => HttpResponse.json([mockPrinter])),
      http.get('/api/v1/printers/:id/status', () => HttpResponse.json(mockStatus)),
      http.get('/api/v1/queue/', () => HttpResponse.json([])),
    );
  });

  it.each([
    ['address', '192.0.2.56', 'ip_address'],
    ['access code', 'changed-code', 'access_code'],
  ])('retries directly and invalidates the warning after the %s changes', async (_field, value, key) => {
    const probes: Record<string, string>[] = [];
    const updates: Record<string, string>[] = [];
    server.use(
      http.post('/api/v1/printers/diagnostic', async ({ request }) => {
        const input = await request.json() as Record<string, string>;
        probes.push(input);
        if (probes.length === 3) return HttpResponse.error();
        if (probes.length === 4) return new HttpResponse(null, { status: 204 });
        return HttpResponse.json({
          printer_id: null,
          ip_address: input.ip_address,
          overall: 'problems',
          checks: [{ id: 'developer_mode', status: 'fail', params: {} }],
        });
      }),
      http.patch('/api/v1/printers/:id', async ({ request }) => {
        updates.push(await request.json() as Record<string, string>);
        return HttpResponse.json(mockPrinter);
      }),
    );

    await openEditModal();
    await userEvent.click(screen.getByRole('button', { name: /save changes/i }));
    expect(await screen.findByText(/Some connection checks failed/i)).toBeInTheDocument();
    expect(updates).toHaveLength(0);

    await userEvent.click(screen.getByRole('button', { name: /^retry$/i }));
    await screen.findByRole('button', { name: /save anyway/i });
    expect(probes).toHaveLength(2);
    expect(probes[1]).toEqual(probes[0]);
    expect(updates).toHaveLength(0);

    await userEvent.click(screen.getByRole('button', { name: /^retry$/i }));
    await screen.findByRole('button', { name: /save anyway/i });
    expect(probes).toHaveLength(3);
    expect(updates).toHaveLength(0);

    await userEvent.click(screen.getByRole('button', { name: /^retry$/i }));
    await screen.findByRole('button', { name: /save anyway/i });
    expect(probes).toHaveLength(4);
    expect(updates).toHaveLength(0);

    const input = key === 'access_code'
      ? document.querySelector<HTMLInputElement>('form input[type="password"]')!
      : screen.getByPlaceholderText('192.168.1.100 or printer.local');
    await userEvent.clear(input);
    await userEvent.type(input, value);
    expect(screen.queryByRole('button', { name: /save anyway/i })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /save changes/i }));
    const saveAnyway = await screen.findByRole('button', { name: /save anyway/i });
    expect(probes[4][key]).toBe(value);
    expect(updates).toHaveLength(0);

    await userEvent.click(saveAnyway);
    await waitFor(() => expect(updates).toHaveLength(1));
    expect(updates[0][key]).toBe(value);
  });

  it('discards a successful retry after the user dismisses the dialog', async () => {
    let finishRetry!: (result: PrinterDiagnosticResult) => void;
    const pending = new Promise<PrinterDiagnosticResult>((resolve) => { finishRetry = resolve; });
    const result: PrinterDiagnosticResult = {
      printer_id: null,
      ip_address: '192.168.1.100',
      overall: 'problems',
      checks: [{ id: 'developer_mode', status: 'fail', params: {} }],
    };
    const diagnose = vi.spyOn(api, 'diagnoseConnection')
      .mockResolvedValueOnce(result)
      .mockReturnValueOnce(pending);
    const save = vi.spyOn(api, 'updatePrinter').mockImplementation(async () => mockPrinter as Awaited<ReturnType<typeof api.updatePrinter>>);
    try {
      await openEditModal();
      await userEvent.click(screen.getByRole('button', { name: /save changes/i }));
      await userEvent.click(await screen.findByRole('button', { name: /^retry$/i }));
      expect.soft(screen.getByDisplayValue(mockPrinter.name)).toBeDisabled();
      await userEvent.keyboard('{Escape}');
      expect(screen.queryByText('Edit Printer')).not.toBeInTheDocument();
      expect(diagnose).toHaveBeenCalledTimes(2);
      await act(async () => {
        finishRetry({ ...result, overall: 'ok', checks: [] });
      });
      expect(save).not.toHaveBeenCalled();
    } finally {
      diagnose.mockRestore();
      save.mockRestore();
    }
  });

  it('saves a printer-specific plate-clear setting', async () => {
    const updated: Array<{ require_plate_clear?: boolean | null }> = [];
    server.use(
      http.post('/api/v1/printers/diagnostic', () =>
        HttpResponse.json({ printer_id: null, ip_address: '192.168.1.100', overall: 'ok', checks: [] }),
      ),
      http.patch('/api/v1/printers/:id', async ({ request }) => {
        updated.push(await request.json() as { require_plate_clear?: boolean | null });
        return HttpResponse.json(mockPrinter);
      }),
    );
    await openEditModal();
    await userEvent.click(screen.getByRole('combobox', { name: /require plate-clear confirmation/i }));
    await userEvent.click(await screen.findByRole('option', { name: /^enabled$/i }));
    await userEvent.click(screen.getByRole('button', { name: /save changes/i }));
    await waitFor(() => expect(updated[0]?.require_plate_clear).toBe(true));
  });

  it.each(['X1C', 'P3C', 'H3C'])('saves model %j directly when all connection checks pass', async (model) => {
    const updated: Array<{ model?: string }> = [];
    server.use(
      http.post('/api/v1/printers/diagnostic', () =>
        HttpResponse.json({
          printer_id: null,
          ip_address: '192.168.1.100',
          overall: 'ok',
          checks: [{ id: 'developer_mode', status: 'pass', params: {} }],
        }),
      ),
      http.patch('/api/v1/printers/:id', async ({ request }) => {
        updated.push(await request.json() as { model?: string });
        return HttpResponse.json({ ...mockPrinter, name: 'X1 Carbon' });
      }),
    );

    await openEditModal();
    if (model !== mockPrinter.model) {
      const modelSearch = screen.getByRole('combobox', { name: /model/i });
      await userEvent.clear(modelSearch);
      await userEvent.type(modelSearch, model);
      await userEvent.click(await screen.findByRole('option', { name: model }));
    }
    await userEvent.click(screen.getByRole('button', { name: /save changes/i }));

    await waitFor(() => expect(updated).toHaveLength(1));
    expect(updated[0].model).toBe(model);
    expect(screen.queryByText(/Some connection checks failed/i)).not.toBeInTheDocument();
  });
});
