/**
 * Tests for the MaintenancePage component.
 */

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { render } from '../utils';
import { MaintenancePage } from '../../pages/MaintenancePage';
import { http, HttpResponse } from 'msw';
import { server } from '../mocks/server';
import { setAuthToken } from '../../api/client';
import * as downloads from '../../utils/clipboard';
import i18n from '../../i18n';

const mockPrinters = [
  {
    id: 1,
    name: 'X1 Carbon',
    model: 'X1C',
    serial_number: '00M09A350100001',
  },
];

const mockMaintenanceTypes = [
  {
    id: 1,
    name: 'Clean Nozzle',
    description: 'Clean the printer nozzle',
    default_interval_hours: 50,
    applies_to_models: ['X1C', 'P1S'],
  },
  {
    id: 2,
    name: 'Lubricate Rods',
    description: 'Lubricate linear rods',
    default_interval_hours: 200,
    applies_to_models: ['X1C', 'P1S'],
  },
];

const mockMaintenanceTasks = [
  {
    id: 1,
    printer_id: 1,
    maintenance_type_id: 1,
    maintenance_type_name: 'Clean Nozzle',
    interval_hours: 50,
    last_completed_at: '2024-01-01T00:00:00Z',
    next_due_at: '2024-01-03T00:00:00Z',
    hours_until_due: 10,
    is_due: false,
    notes: null,
  },
  {
    id: 2,
    printer_id: 1,
    maintenance_type_id: 2,
    maintenance_type_name: 'Lubricate Rods',
    interval_hours: 200,
    last_completed_at: '2023-12-01T00:00:00Z',
    next_due_at: '2023-12-15T00:00:00Z',
    hours_until_due: -100,
    is_due: true,
    notes: 'Use PTFE lubricant',
  },
];

describe('MaintenancePage', () => {
  beforeEach(() => {
    server.use(
      http.get('/api/v1/printers/', () => {
        return HttpResponse.json(mockPrinters);
      }),
      http.get('/api/v1/maintenance/types', () => {
        return HttpResponse.json(mockMaintenanceTypes);
      }),
      http.get('/api/v1/maintenance/', () => {
        return HttpResponse.json(mockMaintenanceTasks);
      }),
      http.get('/api/v1/maintenance/overview', () => {
        // Overview is an array of printer summaries
        return HttpResponse.json([
          {
            printer_id: 1,
            printer_name: 'X1 Carbon',
            due_count: 1,
            warning_count: 0,
            total_print_hours: 100,
            maintenance_items: [
              {
                id: 1,
                maintenance_type_id: 1,
                printer_name: 'X1 Carbon',
                enabled: true,
                maintenance_type_name: 'Clean Nozzle',
                interval_hours: 50,
                hours_since_last: 45,
                hours_until_due: 5,
                is_due: false,
                is_warning: false,
              },
              {
                id: 2,
                maintenance_type_id: 2,
                printer_name: 'X1 Carbon',
                enabled: true,
                maintenance_type_name: 'Lubricate Rods',
                interval_hours: 200,
                hours_since_last: 250,
                hours_until_due: -50,
                is_due: true,
                is_warning: false,
              },
            ],
          },
        ]);
      }),
      http.post('/api/v1/maintenance/', async ({ request }) => {
        const body = await request.json() as { name: string };
        return HttpResponse.json({ id: 3, ...body });
      }),
      http.post('/api/v1/maintenance/:id/complete', () => {
        return HttpResponse.json({ success: true });
      })
    );
  });

  it('downloads the reset history of the selected printer', async () => {
    const report = vi.fn(({ request }: { request: Request }) => new HttpResponse(
      `printer_id,notes\r\n${new URL(request.url).searchParams.get('printer_id')},Done\r\n`,
      { headers: { 'Content-Type': 'text/csv; charset=utf-8' } },
    ));
    server.use(http.get('/api/v1/maintenance/history/export', report));
    const download = vi.spyOn(downloads, 'downloadBlob').mockImplementation(() => undefined);
    try {
      render(<MaintenancePage />);
      fireEvent.click(await screen.findByRole('button', { name: 'Expand' }));
      fireEvent.click(screen.getByRole('button', { name: 'Download history CSV for X1 Carbon' }));
      await waitFor(() => expect(download).toHaveBeenCalledWith(expect.anything(), 'maintenance-history-1.csv'));
      expect(new URL(report.mock.calls[0][0].request.url).searchParams.get('printer_id')).toBe('1');
      expect(report).toHaveBeenCalledTimes(1);
    } finally {
      download.mockRestore();
    }
  });

  it('localizes system tasks and durations across the overview, dialogs and settings', async () => {
    const name = 'Lubricate Steel Rods';
    const types = [
      { id: 1, name, is_system: true, interval_type: 'hours', default_interval_hours: 50.5 },
      { id: 2, name, is_system: false, interval_type: 'hours', default_interval_hours: 100 },
      { id: 3, name: 'AMS 3H: Check Desiccant', is_system: true, interval_type: 'days', default_interval_hours: 30 },
    ];
    server.use(
      http.get('/api/v1/maintenance/types', () => HttpResponse.json(types)),
      http.get('/api/v1/maintenance/overview', () => HttpResponse.json([{
        printer_id: 1, printer_name: 'P2S', printer_model: 'P2S', due_count: 2, warning_count: 0, total_print_hours: 723,
        maintenance_items: types.map(type => ({
          id: type.id, maintenance_type_id: type.id, printer_name: 'P2S', printer_model: 'P2S', enabled: true,
          maintenance_type_name: type.name, maintenance_type_is_system: type.is_system,
          interval_hours: type.default_interval_hours, interval_type: type.interval_type,
          hours_until_due: type.id === 1 ? -218 : 28.5, days_until_due: -30,
          is_due: type.id !== 2, is_warning: false,
        })),
      }])),
      http.get('/api/v1/maintenance/items/1/history', () => HttpResponse.json([])),
    );

    await i18n.changeLanguage('de');
    try {
      render(<MaintenancePage />);
      expect(await screen.findByText('Stahlstangen schmieren')).toBeInTheDocument();
      expect(screen.getByText('2 Aufgaben fällig')).toBeInTheDocument();
      fireEvent.click(await screen.findByRole('button', { name: 'Ausklappen' }));
      expect(screen.getByText('Lubricate Steel Rods')).toBeInTheDocument();
      expect(screen.getByText('AMS 3H: Trockenmittel prüfen')).toBeInTheDocument();
      expect(screen.getByText(/Überfällig um 1,3/)).toHaveTextContent('Wo.');
      expect(screen.getByText(/1,2.*verbleibend/)).toHaveTextContent('Tg.');
      expect(screen.getAllByRole('link', { name: 'Dokumentation anzeigen' }).some(link =>
        link.getAttribute('href')?.includes('/p2s/'),
      )).toBe(true);

      fireEvent.click(screen.getByRole('button', { name: 'Verlauf: Stahlstangen schmieren' }));
      let dialog = await screen.findByRole('dialog');
      expect(within(dialog).getByText('P2S · Stahlstangen schmieren')).toBeInTheDocument();
      fireEvent.keyDown(dialog, { key: 'Escape' });
      await waitFor(() => expect(dialog).not.toBeInTheDocument());

      fireEvent.click(screen.getAllByRole('button', { name: 'Zurücksetzen' })[0]);
      dialog = await screen.findByRole('dialog');
      expect(within(dialog).getByText(/„Stahlstangen schmieren“/)).toBeInTheDocument();
      fireEvent.keyDown(dialog, { key: 'Escape' });
      await waitFor(() => expect(dialog).not.toBeInTheDocument());

      fireEvent.click(screen.getByText('Einstellungen'));
      expect(await screen.findAllByText('Stahlstangen schmieren')).toHaveLength(2);
      expect(screen.getAllByText(/50,5.*Std\./)).toHaveLength(2);
      fireEvent.click(screen.getByRole('button', { name: '"Stahlstangen schmieren" löschen?' }));
      dialog = await screen.findByRole('dialog');
      expect(within(dialog).getByText(/"Stahlstangen schmieren"/)).toBeInTheDocument();

      await act(async () => { await i18n.changeLanguage('en'); });
      expect(within(dialog).getByText(/"Lubricate Steel Rods"/)).toBeInTheDocument();
    } finally {
      await act(async () => { await i18n.changeLanguage('en'); });
    }
  });

  describe('rendering', () => {
    it('renders the page title', async () => {
      render(<MaintenancePage />);

      await waitFor(() => {
        expect(screen.getByText('Maintenance')).toBeInTheDocument();
      });
    });

    it('renders maintenance page content', async () => {
      render(<MaintenancePage />);

      await waitFor(() => {
        // Page should render with printer tabs or tasks
        expect(screen.getByText('Maintenance')).toBeInTheDocument();
      });
    });
  });

  it('describes the scope and history when deleting a custom maintenance task', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    try {
      render(<MaintenancePage />);
      fireEvent.click(await screen.findByText('Settings'));
      fireEvent.click(await screen.findByRole('button', { name: 'Delete "Clean Nozzle"?' }));
      expect(confirm).toHaveBeenCalledWith(expect.stringContaining('its history from every printer'));
    } finally {
      confirm.mockRestore();
    }
  });

  it('loads one task history on demand and exports its spreadsheet-safe rows', async () => {
    const history = vi.fn(() => HttpResponse.json([
      {
        id: 8, printer_maintenance_id: 1, performed_at: '2026-03-15T10:20:00',
        performed_by: '@fixture-technician',
        hours_at_maintenance: 112.5, notes: '=example,"quoted"\nsecond line',
      },
      {
        id: 7, printer_maintenance_id: 1, performed_at: '2026-03-12T10:20:00',
        hours_at_maintenance: 101, notes: null,
      },
    ]));
    server.use(http.get('/api/v1/maintenance/items/1/history', history));
    const download = vi.spyOn(downloads, 'downloadTextFile').mockImplementation(() => undefined);
    try {
      render(<MaintenancePage />);
      fireEvent.click(await screen.findByRole('button', { name: 'Expand' }));
      expect(history).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole('button', { name: 'History: Clean Nozzle' }));
      const dialog = await screen.findByRole('dialog', { name: 'History' });
      expect(within(dialog).getByText('X1 Carbon · Clean Nozzle')).toBeInTheDocument();
      expect(await within(dialog).findByText(/second line/)).toBeInTheDocument();
      expect(within(dialog).getByText('Username · @fixture-technician')).toBeInTheDocument();
      expect(history).toHaveBeenCalledTimes(1);

      fireEvent.click(within(dialog).getByRole('button', { name: 'Download CSV' }));
      expect(download).toHaveBeenCalledWith(
        expect.stringContaining('"2026-03-15T10:20:00.000Z","112.5","\'=example,""quoted""\nsecond line"'),
        'maintenance-history-1.csv',
        'text/csv;charset=utf-8',
      );
      expect(download.mock.calls[0][0]).toContain('"2026-03-12T10:20:00.000Z","101","",""');
      expect(download.mock.calls[0][0]).toContain("\"'@fixture-technician\"");
    } finally {
      download.mockRestore();
    }
  });

  it('opens the latest printer history and exports the same printer on demand', async () => {
    const history = vi.fn(({ request }: { request: Request }) => {
      expect(new URL(request.url).searchParams.get('printer_id')).toBe('1');
      return HttpResponse.json([{
        id: 8, printer_maintenance_id: 1, printer_id: 1, printer_name: 'X1 Carbon',
        maintenance_type_name: 'Historic task', maintenance_type_is_system: false,
        performed_at: '2026-03-15T10:20:00', hours_at_maintenance: 45, notes: 'First task',
        performed_by: 'fixture-worker',
      }]);
    });
    const report = vi.fn(({ request }: { request: Request }) => {
      expect(new URL(request.url).searchParams.get('printer_id')).toBe('1');
      return new HttpResponse('printer_id,notes\r\n1,Done\r\n');
    });
    server.use(http.get('/api/v1/maintenance/history', history), http.get('/api/v1/maintenance/history/export', report));
    const download = vi.spyOn(downloads, 'downloadBlob').mockImplementation(() => undefined);
    try {
      render(<MaintenancePage />);
      fireEvent.click(await screen.findByRole('button', { name: 'Expand' }));
      expect(history).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole('button', { name: 'History · X1 Carbon' }));
      const dialog = await screen.findByRole('dialog', { name: 'History' });
      expect(await within(dialog).findByText('Historic task')).toBeInTheDocument();
      expect(within(dialog).getByText('Username · fixture-worker')).toBeInTheDocument();
      fireEvent.click(within(dialog).getByRole('button', { name: 'Download CSV' }));
      await waitFor(() => expect(report).toHaveBeenCalledTimes(1));
    } finally {
      download.mockRestore();
    }
  });

  it('downloads the fleet reset history only when requested', async () => {
    let completeReport!: () => void;
    const reportReady = new Promise<void>(resolve => { completeReport = resolve; });
    const report = vi.fn(async () => {
      await reportReady;
      return new HttpResponse('printer_id,notes\r\n1,Done\r\n', {
        headers: { 'Content-Type': 'text/csv; charset=utf-8' },
      });
    });
    server.use(http.get('/api/v1/maintenance/history/export', report));
    const download = vi.spyOn(downloads, 'downloadBlob').mockImplementation(() => undefined);
    try {
      render(<MaintenancePage />);
      const button = await screen.findByRole('button', { name: 'Download maintenance history CSV' });
      expect(report).not.toHaveBeenCalled();
      fireEvent.click(button);
      await waitFor(() => expect(button).toHaveAttribute('aria-busy', 'true'));
      expect(button).toBeDisabled();
      completeReport();
      await waitFor(() => expect(download).toHaveBeenCalledWith(expect.anything(), 'maintenance-history.csv'));
      expect(report).toHaveBeenCalledTimes(1);
    } finally {
      completeReport();
      download.mockRestore();
    }
  });

  it('keeps the history available in a read-only account', async () => {
    setAuthToken('maintenance-reader-fixture');
    server.use(
      http.get('/api/v1/auth/status', () => HttpResponse.json({ auth_enabled: true, requires_setup: false })),
      http.get('/api/v1/auth/me', () => HttpResponse.json({
        id: 2, username: 'viewer', is_admin: false, is_active: true, role: 'user',
        groups: [], permissions: ['maintenance:read'],
      })),
      http.get('/api/v1/maintenance/items/1/history', () => HttpResponse.json([])),
    );
    try {
      render(<MaintenancePage />);
      fireEvent.click(await screen.findByRole('button', { name: 'Expand' }));
      await waitFor(() => expect(screen.getAllByRole('button', { name: 'Reset' })[0]).toBeDisabled());
      fireEvent.click(await screen.findByRole('button', { name: 'History: Clean Nozzle' }));
      const dialog = await screen.findByRole('dialog', { name: 'History' });
      expect(await within(dialog).findByText('No maintenance history')).toBeInTheDocument();
      expect(within(dialog).getByRole('button', { name: 'Download CSV' })).toBeDisabled();
    } finally {
      setAuthToken(null);
    }
  });

  it('records an optional note only when reset is confirmed', async () => {
    const perform = vi.fn(async ({ request }: { request: Request }) => {
      expect(await request.json()).toEqual({ notes: 'Replaced nozzle' });
      return HttpResponse.json({ id: 1 });
    });
    server.use(http.post('/api/v1/maintenance/items/1/perform', perform));
    render(<MaintenancePage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Expand' }));
    const card = screen.getByRole('heading', { name: 'Clean Nozzle' }).closest('.rounded-xl') as HTMLElement;
    const reset = within(card).getByRole('button', { name: 'Reset' });
    await waitFor(() => expect(reset).toBeEnabled());
    fireEvent.click(reset);
    let dialog = await screen.findByRole('dialog', { name: 'Reset' });
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'Optional note' }), { target: { value: 'Discarded' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(perform).not.toHaveBeenCalled();
    fireEvent.click(reset);
    dialog = await screen.findByRole('dialog', { name: 'Reset' });
    const input = within(dialog).getByRole('textbox', { name: 'Optional note' });
    expect(input).toHaveValue('');
    fireEvent.change(input, { target: { value: '  Replaced nozzle  ' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Reset' }));
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Reset' })).not.toBeInTheDocument());
    expect(perform).toHaveBeenCalledTimes(1);
  });

  it('shows remaining confirmed prints for a print-count interval', async () => {
    server.use(http.get('/api/v1/maintenance/overview', () => HttpResponse.json([{
      printer_id: 1, printer_name: 'X1 Carbon', due_count: 0, warning_count: 0, total_print_hours: 100,
      maintenance_items: [{
        id: 1, printer_id: 1, maintenance_type_id: 1, maintenance_type_name: 'Clean Nozzle',
        enabled: true, interval_hours: 5, interval_type: 'prints', hours_since_maintenance: 45,
        hours_until_due: 0, prints_since_maintenance: 2, prints_until_due: 3, is_due: false, is_warning: false,
      }],
    }])));
    render(<MaintenancePage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Expand' }));
    expect(await screen.findByText('3 prints left')).toBeInTheDocument();
  });

  it('offers print count alongside the existing hour and day intervals', async () => {
    render(<MaintenancePage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Settings' }));
    const add = await screen.findByRole('button', { name: 'Add Custom Type' });
    await waitFor(() => expect(add).toBeEnabled());
    fireEvent.click(add);
    fireEvent.click(screen.getByRole('combobox'));
    expect(screen.getByRole('option', { name: 'Print Hours' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Calendar Days' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('option', { name: 'Confirmed Prints' }));
    expect(screen.getByRole('combobox')).toHaveTextContent('Confirmed Prints');
  });

  describe('printer tabs', () => {
    it('shows printer tabs when printers exist', async () => {
      render(<MaintenancePage />);

      await waitFor(() => {
        // Should show printer name in tabs
        expect(screen.getByText('X1 Carbon')).toBeInTheDocument();
      });
    });
  });

  it('reports the runs the print counter left out, with their reasons (#865)', async () => {
    server.use(
      http.get('/api/v1/maintenance/overview', () => HttpResponse.json([
        {
          printer_id: 1,
          printer_name: 'X1 Carbon',
          due_count: 0,
          warning_count: 0,
          total_print_hours: 100,
          prints_uncounted: {
            total: 3,
            ended_offline: 1,
            unmeasured_duration: 1,
            unmatched_start: 1,
            unknown_legacy: 0,
          },
          maintenance_items: [
            {
              id: 1,
              maintenance_type_id: 1,
              printer_name: 'X1 Carbon',
              enabled: true,
              maintenance_type_name: 'Clean Nozzle',
              interval_hours: 50,
              interval_type: 'prints',
              prints_since_maintenance: 10,
              prints_until_due: 40,
              hours_until_due: 40,
              is_due: false,
              is_warning: false,
            },
          ],
        },
      ])),
    );

    render(<MaintenancePage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Expand' }));

    const line = await screen.findByText('3 runs not counted');
    expect(line).toHaveAttribute(
      'title',
      expect.stringContaining('without a matched start: 1'),
    );
  });

  it('shows no uncounted line when every run was counted (#865)', async () => {
    server.use(
      http.get('/api/v1/maintenance/overview', () => HttpResponse.json([
        {
          printer_id: 1,
          printer_name: 'X1 Carbon',
          due_count: 0,
          warning_count: 0,
          total_print_hours: 100,
          prints_uncounted: {
            total: 0,
            ended_offline: 0,
            unmeasured_duration: 0,
            unmatched_start: 0,
            unknown_legacy: 0,
          },
          maintenance_items: [
            {
              id: 1,
              maintenance_type_id: 1,
              printer_name: 'X1 Carbon',
              enabled: true,
              maintenance_type_name: 'Clean Nozzle',
              interval_hours: 50,
              interval_type: 'prints',
              prints_since_maintenance: 10,
              prints_until_due: 40,
              hours_until_due: 40,
              is_due: false,
              is_warning: false,
            },
          ],
        },
      ])),
    );

    render(<MaintenancePage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Expand' }));

    expect(await screen.findByText('Clean Nozzle')).toBeInTheDocument();
    expect(screen.queryByText(/runs not counted/)).not.toBeInTheDocument();
  });
});
