/**
 * Tests for the Add-Printer setup-time pre-flight.
 *
 * On save, the modal runs the connection diagnostic; if any check fails it
 * warns (rather than blocks) before the printer is added.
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

describe('AddPrinterModal pre-flight', () => {
  beforeEach(() => {
    server.use(
      http.get('/api/v1/printers/', () => HttpResponse.json([])),
      http.get('/api/v1/queue/', () => HttpResponse.json([])),
      http.get('/api/v1/discovery/info', () =>
        HttpResponse.json({ is_docker: false, ssdp_running: false, scan_running: false, subnets: [] }),
      ),
    );
  });

  it.each([
    ['address', '192.168.1.100 or printer.local', '192.0.2.56', 'ip_address'],
    ['serial number', '01P00A000000000', 'REVISED-SERIAL', 'serial_number'],
    ['access code', 'From printer settings', 'new-code', 'access_code'],
  ])('discards the warning and tests the corrected %s', async (_field, placeholder, value, key) => {
    const user = userEvent.setup();
    const probes: Record<string, string>[] = [];
    let saves = 0;
    let finishSave = () => {};
    const saveResponse = new Promise<void>((resolve) => { finishSave = resolve; });
    server.use(
      http.post('/api/v1/printers/diagnostic', async ({ request }) => {
        const input = await request.json() as Record<string, string>;
        probes.push(input);
        return HttpResponse.json({
          printer_id: null,
          ip_address: input.ip_address,
          overall: 'problems',
          checks: [{ id: 'developer_mode', status: 'fail', params: {} }],
        });
      }),
      http.post('/api/v1/printers/', async () => {
        saves++;
        await saveResponse;
        return HttpResponse.json({ id: 9, name: 'Test Printer' });
      }),
    );

    render(<PrintersPage />);
    await user.click(await screen.findByText(/add printer/i));
    await user.type(screen.getByPlaceholderText('My Printer'), 'Test Printer');
    await user.type(screen.getByPlaceholderText('192.168.1.100 or printer.local'), '192.0.2.55');
    await user.type(screen.getByPlaceholderText('01P00A000000000'), 'MOCK-SERIAL');
    await user.type(screen.getByPlaceholderText('From printer settings'), 'mock-code');

    const submit = () => screen.getAllByRole('button', { name: /^add printer$/i })
      .find((button) => button.getAttribute('type') === 'submit')!;
    await user.click(submit());
    expect(await screen.findByText(/Some connection checks failed/i)).toBeInTheDocument();
    expect(screen.getByText(/LAN Developer Mode/i)).toBeInTheDocument();
    expect(saves).toBe(0);

    const input = screen.getByPlaceholderText(placeholder);
    await user.clear(input);
    await user.type(input, value);
    expect(screen.queryByRole('button', { name: /save anyway/i })).not.toBeInTheDocument();
    await user.click(submit());
    const saveAnyway = await screen.findByRole('button', { name: /save anyway/i });
    expect(probes).toHaveLength(2);
    expect(probes[1][key]).toBe(value);
    expect(saves).toBe(0);

    try {
      await user.click(saveAnyway);
      await waitFor(() => expect(saves).toBe(1));
      const retry = screen.getByRole('button', { name: /^retry$/i });
      expect(retry).toBeDisabled();
      expect(saveAnyway).toBeDisabled();
      await user.click(retry);
      expect(probes).toHaveLength(2);
      expect(saves).toBe(1);
    } finally {
      finishSave();
    }
    await waitFor(() => expect(saveAnyway).not.toBeInTheDocument());
  });

  it('discards a successful retry after the user dismisses the dialog', async () => {
    let finishRetry!: (result: PrinterDiagnosticResult) => void;
    const pending = new Promise<PrinterDiagnosticResult>((resolve) => { finishRetry = resolve; });
    const result: PrinterDiagnosticResult = {
      printer_id: null,
      ip_address: '192.0.2.55',
      overall: 'problems',
      checks: [{ id: 'developer_mode', status: 'fail', params: {} }],
    };
    const diagnose = vi.spyOn(api, 'diagnoseConnection')
      .mockResolvedValueOnce(result)
      .mockReturnValueOnce(pending);
    const save = vi.spyOn(api, 'createPrinter').mockImplementation(async () => ({ id: 9, name: 'Test Printer' } as Awaited<ReturnType<typeof api.createPrinter>>));
    try {
      const user = userEvent.setup();
      render(<PrintersPage />);
      await user.click(await screen.findByText(/add printer/i));
      const name = screen.getByPlaceholderText('My Printer');
      await user.type(name, 'Test Printer');
      await user.type(screen.getByPlaceholderText('192.168.1.100 or printer.local'), '192.0.2.55');
      await user.type(screen.getByPlaceholderText('01P00A000000000'), 'MOCK-SERIAL');
      await user.type(screen.getByPlaceholderText('From printer settings'), 'mock-code');
      const submit = screen.getAllByRole('button', { name: /^add printer$/i })
        .find((button) => button.getAttribute('type') === 'submit')!;
      await user.click(submit);
      await user.click(await screen.findByRole('button', { name: /^retry$/i }));
      expect.soft(name).toBeDisabled();
      await user.click(screen.getByRole('button', { name: /^cancel$/i }));
      expect(name).not.toBeInTheDocument();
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

  it.each(['', 'P3C', 'H3C'])('saves model %j directly when all connection checks pass', async (model) => {
    const user = userEvent.setup();
    const created: Array<{ model?: string }> = [];
    server.use(
      http.post('/api/v1/printers/diagnostic', () =>
        HttpResponse.json({
          printer_id: null,
          ip_address: '192.168.1.55',
          overall: 'ok',
          checks: [{ id: 'developer_mode', status: 'pass', params: {} }],
        }),
      ),
      http.post('/api/v1/printers/', async ({ request }) => {
        created.push(await request.json() as { model?: string });
        return HttpResponse.json({ id: 9, name: 'Test Printer' });
      }),
    );

    render(<PrintersPage />);
    await user.click(await screen.findByText(/add printer/i));

    await user.type(await screen.findByPlaceholderText('My Printer'), 'Test Printer');
    await user.type(screen.getByPlaceholderText('192.168.1.100 or printer.local'), '192.168.1.55');
    await user.type(screen.getByPlaceholderText('01P00A000000000'), '01P00A000000000');
    await user.type(screen.getByPlaceholderText('From printer settings'), '12345678');
    if (model) {
      const modelSearch = screen.getByRole('combobox', { name: /model/i });
      await user.clear(modelSearch);
      await user.type(modelSearch, model);
      await user.click(await screen.findByRole('option', { name: model }));
    }

    const submit = screen
      .getAllByRole('button', { name: /add printer/i })
      .find((b) => b.getAttribute('type') === 'submit')!;
    await user.click(submit);

    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0].model ?? '').toBe(model);
    expect(screen.queryByText(/Some connection checks failed/i)).not.toBeInTheDocument();
  });
});
