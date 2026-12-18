import { describe, expect, it } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { render } from '../utils';
import { server } from '../mocks/server';
import {
  DryerManagementCard,
  PrinterManagementCard,
} from '../../components/settings/DeviceManagement';

const printer = {
  id: 1,
  name: 'X1 Carbon',
  serial_number: '01S00A000000001',
  ip_address: '192.168.1.40',
  model: 'X1C',
  location: null,
  nozzle_count: 1,
  is_active: true,
  auto_archive: true,
  external_camera_url: null,
  external_camera_type: null,
  external_camera_enabled: false,
  external_camera_snapshot_url: null,
  camera_rotation: 0,
  plate_detection_enabled: false,
  created_at: '2026-07-01T00:00:00Z',
  updated_at: '2026-07-01T00:00:00Z',
  acquisition_date: '2025-01-15',
  acquisition_value: '1400.00',
  service_years: '5.00',
  annual_hours: '1200.00',
  maintenance_rate: '0.10',
  nominal_power_watts: '350.00',
  residual_value: '1120.00',
  hourly_rate: '0.48',
};

const dryer = {
  id: 7,
  equipment_type: 'dryer' as const,
  name: 'Filament Dryer Pro',
  is_active: true,
  acquisition_date: '2025-02-01',
  acquisition_value: '190.00',
  service_years: '4.00',
  annual_hours: '500.00',
  maintenance_rate: '0.10',
  nominal_power_watts: '250.00',
  residual_value: '142.50',
  hourly_rate: '0.12',
  created_at: '2026-07-01T00:00:00Z',
  updated_at: '2026-07-01T00:00:00Z',
};

function useDeviceHandlers() {
  server.use(
    http.get('/api/v1/printers/costs', () => HttpResponse.json({
      printers: [{ ...printer, provider: 'bambu' }], beta_providers: [],
    })),
    http.get('/api/v1/printers/', () => HttpResponse.json([printer])),
    http.get('/api/v1/equipment/', () => HttpResponse.json([dryer])),
  );
}

describe('DeviceManagement cards', () => {
  it('renders separate printer and dryer cards with approved accents', async () => {
    useDeviceHandlers();
    const { container } = render(
      <>
        <PrinterManagementCard locale="de" />
        <DryerManagementCard locale="de" />
      </>,
    );

    expect(await screen.findByRole('heading', { name: 'Drucker' })).toBeInTheDocument();
    expect(await screen.findByRole('heading', { name: 'Trockner' })).toBeInTheDocument();
    expect(screen.getByText('X1 Carbon')).toBeInTheDocument();
    expect(screen.getByText('Filament Dryer Pro')).toBeInTheDocument();
    expect(screen.getByText(/1\.120,00\s€/)).toBeInTheDocument();
    expect(screen.getByText(/142,50\s€/)).toBeInTheDocument();

    expect(container.querySelector('[data-device-card="printers"]')).toHaveClass(
      'border-bambu-dark-tertiary',
    );
    expect(container.querySelector('[data-device-accent="printer"]')).toHaveClass(
      'text-bambu-green',
    );
    expect(container.querySelector('[data-device-accent="dryer"]')).toHaveClass(
      'text-cyan-700',
      'dark:text-cyan-400',
    );
    expect(container.querySelector('.bg-bambu-orange')).toBeNull();
  });

  it('opens the shared app-locale printer dialog and the German dryer form without submitting', async () => {
    useDeviceHandlers();
    const user = userEvent.setup();
    render(
      <>
        <PrinterManagementCard locale="de" />
        <DryerManagementCard locale="de" />
      </>,
    );

    // The card labels follow the requested locale; the shared add-printer
    // dialog is the one from the printers page and follows the app locale
    // (English in tests).
    await user.click(await screen.findByRole('button', { name: 'Drucker hinzufügen' }));
    const dialog = within(screen.getByRole('dialog'));
    expect(dialog.getByPlaceholderText('01P00A000000000')).toBeInTheDocument();
    await user.click(dialog.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Trockner hinzufügen' }));
    expect(screen.getByLabelText('Bezeichnung')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Abbrechen' }));
    expect(screen.queryByLabelText('Bezeichnung')).not.toBeInTheDocument();
  });

  it('keeps the printer dialog open and reports the failed connection on a rejected add', async () => {
    useDeviceHandlers();
    const submissions: Record<string, unknown>[] = [];
    server.use(
      http.post('/api/v1/printers/diagnostic', () => HttpResponse.json({
        printer_id: null,
        ip_address: '192.0.2.1',
        overall: 'ok',
        checks: [],
      })),
      http.post('/api/v1/printers/', async ({ request }) => {
        submissions.push(await request.json() as Record<string, unknown>);
        return HttpResponse.json({
          detail: { code: 'printer_connection_failed', message: 'MQTT probe failed' },
        }, { status: 400 });
      }),
    );
    const user = userEvent.setup();
    render(<PrinterManagementCard locale="de-DE" />);

    await user.click(await screen.findByRole('button', { name: 'Drucker hinzufügen' }));
    const dialog = within(screen.getByRole('dialog'));
    await user.type(dialog.getByPlaceholderText('My Printer'), 'Testdrucker');
    await user.type(dialog.getByPlaceholderText('192.168.1.100 or printer.local'), '192.0.2.1');
    await user.type(dialog.getByPlaceholderText('01P00A000000000'), 'TESTP2S00000001');
    await user.type(dialog.getByPlaceholderText('From printer settings'), 'testcode');
    await user.click(dialog.getByRole('button', { name: 'Add Printer' }));

    await waitFor(() => expect(submissions).toHaveLength(1));
    expect(submissions[0]).toMatchObject({
      name: 'Testdrucker',
      serial_number: 'TESTP2S00000001',
      ip_address: '192.0.2.1',
    });
    // The dialog stays open so the operator can correct the input, and the
    // toast uses the locale of the card for this exact error code.
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(await screen.findByText(/Keine Verbindung zum Drucker möglich/)).toBeInTheDocument();
  });

  it('lists Beta printers with costs and opens the same provider and model selection', async () => {
    useDeviceHandlers();
    const update: unknown[] = [];
    const preview = { ...printer, id: 8, provider: 'prusalink', name: 'Prusa Simulator', model: 'Prusa MK4S' };
    server.use(
      http.get('/api/v1/printers/costs', () => HttpResponse.json({
        printers: [{ ...printer, provider: 'bambu' }, preview],
        beta_providers: ['moonraker', 'prusalink', 'octoprint'],
      })),
      http.patch('/api/v1/printers/8/costs', async ({ request }) => {
        update.push(await request.json());
        return HttpResponse.json(preview);
      }),
    );
    const user = userEvent.setup();
    render(<PrinterManagementCard locale="de-DE" />);

    const costCard = within((await screen.findByRole('heading', { name: 'Prusa Simulator' })).closest('article')!);
    expect(costCard.getByText('Prusa MK4S · PrusaLink')).toBeInTheDocument();
    const hours = costCard.getByLabelText('Betriebsstunden/Jahr');
    await user.clear(hours);
    await user.type(hours, '900');
    await user.click(costCard.getByRole('button', { name: 'Kostenwerte speichern' }));
    await waitFor(() => expect(update).toEqual([expect.objectContaining({ annual_hours: '900' })]));

    await user.click(screen.getByRole('button', { name: 'Drucker hinzufügen' }));
    const dialog = within(screen.getByRole('dialog'));
    await user.click(dialog.getByRole('combobox', { name: 'Connection type' }));
    for (const provider of ['Bambu Lab', 'Moonraker', 'PrusaLink', 'OctoPrint']) {
      expect(screen.getByRole('option', { name: provider, exact: true })).toBeVisible();
    }
    await user.click(screen.getByRole('option', { name: 'PrusaLink' }));
    await user.type(dialog.getByRole('combobox', { name: 'Model (optional)' }), 'mk4s');
    expect(screen.getByRole('option', { name: 'Prusa MK4S' })).toBeVisible();
  });

  it('renders Dutch device labels and keeps the shared add-printer dialog in the app locale', async () => {
    useDeviceHandlers();
    const user = userEvent.setup();
    render(
      <>
        <PrinterManagementCard locale="nl-NL" />
        <DryerManagementCard locale="nl-NL" />
      </>,
    );

    expect(await screen.findByRole('heading', { name: 'Printers' })).toBeInTheDocument();
    expect(await screen.findByRole('heading', { name: 'Drogers' })).toBeInTheDocument();
    expect(await screen.findByText('X1 Carbon')).toBeInTheDocument();
    expect(screen.getAllByText('Restwaarde')).toHaveLength(2);
    expect(screen.getAllByText('Uurtarief')).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Droger bewerken' })).toBeInTheDocument();

    // The card is Dutch; the shared add-printer dialog keeps the app locale
    // (English in tests), so its labels are asserted in English on purpose.
    await user.click(screen.getByRole('button', { name: 'Printer toevoegen' }));
    const dialog = within(screen.getByRole('dialog'));
    expect(dialog.getByPlaceholderText('01P00A000000000')).toBeInTheDocument();
    await user.click(dialog.getByRole('button', { name: 'Cancel' }));

    await user.click(screen.getByRole('button', { name: 'Droger toevoegen' }));
    const dryerCard = within(screen.getByRole('heading', { name: 'Drogers' }).closest('section')!);
    expect(screen.getByLabelText('Naam')).toBeInTheDocument();
    expect(dryerCard.getByRole('button', { name: 'Aanschafdatum' })).toBeInTheDocument();
    expect(dryerCard.getByLabelText('Vermogen in watt')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Annuleren' }));
    expect(screen.queryByLabelText('Naam')).not.toBeInTheDocument();
  });

  it('selects a dryer acquisition date through the calendar and preserves the payload key', async () => {
    useDeviceHandlers();
    let submitted: Record<string, unknown> | undefined;
    server.use(
      http.post('/api/v1/equipment/', async ({ request }) => {
        submitted = await request.json() as Record<string, unknown>;
        return HttpResponse.json(dryer, { status: 201 });
      }),
    );
    const user = userEvent.setup();
    render(<DryerManagementCard locale="de-DE" />);

    await user.click(await screen.findByRole('button', { name: 'Trockner hinzufügen' }));
    await user.type(screen.getByLabelText('Bezeichnung'), 'Backup-Trockner');
    const target = new Date();
    target.setUTCDate(target.getUTCDate() + 1);
    const targetKey = target.toISOString().slice(0, 10);
    const targetLabel = new Intl.DateTimeFormat('de-DE', {
      day: 'numeric',
      month: 'long',
      year: 'numeric',
      timeZone: 'UTC',
    }).format(target);

    await user.click(screen.getByRole('button', { name: 'Anschaffungsdatum' }));
    await user.click(screen.getByRole('button', { name: targetLabel }));
    await user.click(screen.getByRole('button', { name: 'Speichern' }));

    await waitFor(() => expect(submitted).toMatchObject({
      equipment_type: 'dryer',
      name: 'Backup-Trockner',
      acquisition_date: targetKey,
    }));
  });
});
