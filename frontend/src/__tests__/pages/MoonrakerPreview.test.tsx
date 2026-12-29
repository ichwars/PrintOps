import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { QueryClientProvider, useQuery } from '@tanstack/react-query';
import { http, HttpResponse } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { previewProviders, printerOverviewKey, type PreviewPrinter, type PreviewProvider } from '../../api/client/printer-previews';
import i18n from '../../i18n';
import { PrinterProviderBetaSettings } from '../../components/settings/PrinterProviderBetaSettings';
import { PrinterProviderCard } from '../../pages/printers/PrinterProviderPreview';
import { AddPrinterModal } from '../../pages/printers/AddPrinterModal';
import { usePrinterOverview } from '../../pages/printers/usePrinterOverview';
import { server } from '../mocks/server';
import { createTestQueryClient, render } from '../utils';

function renderCard(printer: PreviewPrinter, canManage = true, canViewCamera = false) {
  return <PrinterProviderCard key={printer.id} printer={printer} canManage={canManage}
    canViewCamera={canViewCamera} cardSize={1} viewMode="expanded" />;
}

function openEditor() {
  fireEvent.click(screen.getByRole('button', { name: 'Actions' }));
  fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
}

function OverviewPreview({ canManage }: { canManage: boolean }) {
  const { readBambuStatus, ...preview } = usePrinterOverview([7], true);
  const status = useQuery({
    queryKey: ['printerStatus', 7],
    queryFn: () => readBambuStatus!(7),
    enabled: readBambuStatus !== undefined,
  });
  return <>
    {status.data?.connected && <span>Bambu online</span>}
    {preview.enabled && preview.previews?.map((printer) => renderCard(printer, canManage))}
  </>;
}

it('loads both statuses in one request and exposes the preview configuration actions', async () => {
  let overviewReads = 0;
  server.use(
    http.get('/api/v1/printer-previews/configuration', () => HttpResponse.json({ enabled: true, providers: { moonraker: true } })),
    http.get('/api/v1/bulk/printer-overview', ({ request }) => {
      overviewReads++;
      expect(new URL(request.url).searchParams.get('ids')).toBe('7');
      return HttpResponse.json({ bambu: [{ id: 7, connected: true }], moonraker_enabled: true, moonraker: [{
        id: 1,
        name: 'Klipper test printer',
        provider: 'moonraker',
        url: 'http://printer.local:7125',
        has_api_key: true,
        status: {
          freshness: 'stale',
          observed_at: '2026-12-13T06:00:00Z',
          error: 'unreachable',
          observation: {
            activity: 'printing',
            provider_version: 'v0.9.3',
            api_version: '1.5.0',
            filename: 'test.gcode',
            progress: 60,
            nozzle_temperature: 201,
            bed_temperature: null,
          },
        },
      }] });
    }),
  );

  render(<OverviewPreview canManage />);

  expect(await screen.findByText('Klipper test printer')).toBeInTheDocument();
  expect(await screen.findByText('Bambu online')).toBeInTheDocument();
  expect(screen.getByRole('img', { name: 'Printer' })).toHaveAttribute('src', '/img/printers/default.png');
  expect(overviewReads).toBe(1);
  expect(screen.getByText(/Status is stale/)).toBeInTheDocument();
  expect(screen.getByText('60%')).toBeInTheDocument();
  expect(screen.getByText('Moonraker could not be reached.')).toBeInTheDocument();
  expect(screen.getByRole('alert')).toHaveTextContent('Moonraker could not be reached.');
  expect(screen.queryByRole('button', { name: /start print/i })).not.toBeInTheDocument();
  openEditor();
  expect(screen.getByLabelText('API key (optional)')).toHaveValue('');
  expect(screen.getByRole('button', { name: 'Test connection' })).toBeDisabled();
});

it('keeps the form hidden while the preview is disabled', async () => {
  server.use(
    http.get('/api/v1/printer-previews/configuration', () => HttpResponse.json({ enabled: false, providers: { moonraker: false } })),
  );

  const queryClient = createTestQueryClient();
  render(<QueryClientProvider client={queryClient}><OverviewPreview canManage /></QueryClientProvider>);
  await waitFor(() => {
    expect(queryClient.getQueriesData({ queryKey: ['preview-configuration'] })[0]?.[1]).toEqual({ enabled: false, providers: { moonraker: false } });
  });
  expect(screen.queryByRole('heading', { name: 'Moonraker beta' })).not.toBeInTheDocument();
});

it('changes the live setting and renders scoped cards without edit actions', async () => {
  let enabled = false;
  server.use(
    http.get('/api/v1/printer-previews/configuration', () => HttpResponse.json({ enabled, providers: { moonraker: enabled } })),
    http.put('/api/v1/settings/moonraker-beta', async ({ request }) => {
      const update = await request.json() as { enabled: boolean };
      enabled = update.enabled;
      return HttpResponse.json({ enabled });
    }),
    http.get('/api/v1/bulk/printer-overview', () => HttpResponse.json({
      bambu: [{ id: 7, connected: true }], moonraker_enabled: enabled, moonraker: enabled ? [{
        id: 52,
        name: 'Assigned Klipper',
        provider: 'moonraker',
        status: { freshness: 'connecting', observation: null, observed_at: null, error: null },
      }] : [],
    })),
  );

  render(<><PrinterProviderBetaSettings /><OverviewPreview canManage={false} /></>);
  const toggle = await screen.findByRole('switch', { name: 'Enable Moonraker beta' });

  await waitFor(() => expect(toggle).not.toBeDisabled());
  fireEvent.click(toggle);
  expect(await screen.findByText('Assigned Klipper')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Edit' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Add Moonraker printer' })).not.toBeInTheDocument();
  await waitFor(() => expect(toggle).not.toBeDisabled());
  fireEvent.click(toggle);
  await waitFor(() => expect(screen.queryByText('Assigned Klipper')).not.toBeInTheDocument());
});

const scopedCameraPrinter: PreviewPrinter = {
  id: 52,
  name: 'Assigned Klipper',
  provider: 'moonraker',
  has_camera: true,
  status: { freshness: 'connecting', observation: null, observed_at: null, error: null },
};

it.each(previewProviders)('opens printer information and runs saved actions for %s', async (provider) => {
  const observation = { activity: 'idle', provider_version: 'demo-version' };
  const refresh = vi.fn(() => HttpResponse.json({ ...scopedCameraPrinter.status, observation }));
  const test = vi.fn(() => HttpResponse.json(observation));
  server.use(
    http.post('/api/v1/printer-previews/52/refresh-status', refresh),
    http.post('/api/v1/printer-previews/52/test', test),
  );
  const printer = { ...scopedCameraPrinter, provider, url: 'http://printer.local', model: 'Demo model' };
  render(renderCard(printer));
  const menu = screen.getByRole('button', { name: 'Actions' });
  fireEvent.click(menu);
  expect(screen.queryByRole('button', { name: /MQTT/ })).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: 'Printer Information' }));
  const info = screen.getByRole('dialog', { name: 'Printer Information' });
  expect(within(info).getByText('Demo model')).toBeInTheDocument();
  fireEvent.click(within(info).getByRole('button', { name: 'Close' }));
  expect(refresh).not.toHaveBeenCalled();
  expect(test).not.toHaveBeenCalled();

  fireEvent.click(menu);
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
  expect(await screen.findByText('Refresh requested')).toBeInTheDocument();
  expect(refresh).toHaveBeenCalledTimes(1);
  fireEvent.click(menu);
  fireEvent.click(screen.getByRole('button', { name: 'Test connection' }));
  expect(await screen.findByText(/demo-version/)).toBeInTheDocument();
  expect(test).toHaveBeenCalledTimes(1);
});

it('shows only reading actions for a viewer of an assigned printer', () => {
  render(renderCard(scopedCameraPrinter, false));
  fireEvent.click(screen.getByRole('button', { name: 'Actions' }));
  expect(screen.getByRole('button', { name: 'Printer Information' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'Refresh' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Test connection' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Edit' })).not.toBeInTheDocument();
});

it('lets an admin grant and revoke only the saved profile version', async () => {
  const submitted: unknown[] = [];
  const digest = 'a'.repeat(64);
  server.use(http.put('/api/v1/printer-previews/52/gcode-profile/approval', async ({ request }) => {
    const payload = await request.json();
    submitted.push(payload);
    return HttpResponse.json(payload);
  }));

  render(renderCard({
    ...scopedCameraPrinter,
    url: 'http://printer.local:7125',
    raw_gcode_profile: { name: 'Saved profile', printer_model: 'Test', nozzle_mm: 0.4, sha256: digest },
    can_dispatch_raw_gcode: false,
  }));

  openEditor();
  for (const action of ['Approve profile', 'Revoke profile approval']) {
    fireEvent.click(await screen.findByRole('button', { name: action }));
    const dialog = screen.getByRole('dialog', { name: action });
    expect(within(dialog).getByText(/Saved profile/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: action }));
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
  }
  expect(screen.getByText(/Blocked for print starts/)).toBeInTheDocument();
  expect(submitted).toEqual([
    { profile_sha256: digest, approved: true },
    { profile_sha256: digest, approved: false },
  ]);
});

const binaryApprovalPrinter: PreviewPrinter = {
  ...scopedCameraPrinter,
  provider: 'prusalink',
  url: 'http://printer.local',
  raw_gcode_profile: { name: 'Saved profile', printer_model: 'Test', nozzle_mm: 0.4, sha256: 'a'.repeat(64) },
  can_dispatch_raw_gcode: true,
  bgcode_approval_available: true,
  bgcode_profile_approved: false,
};

it('grants and revokes only the binary approval in the existing PrusaLink editor', async () => {
  const submitted: unknown[] = [];
  server.use(http.put('/api/v1/printer-previews/52/gcode-profile/approval', async ({ request }) => {
    expect(new URL(request.url).searchParams.get('file_type')).toBe('bgcode');
    const payload = await request.json();
    submitted.push(payload);
    return HttpResponse.json(payload);
  }));
  render(renderCard(binaryApprovalPrinter));
  openEditor();

  for (const action of ['Approve .bgcode', 'Revoke .bgcode approval']) {
    fireEvent.click(await screen.findByRole('button', { name: action, exact: true }));
    const dialog = screen.getByRole('dialog', { name: action });
    expect(within(dialog).getByText(/Saved profile/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: action, exact: true }));
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'Revoke profile approval', exact: true })).toBeVisible();
  }
  expect(screen.getByRole('button', { name: 'Approve .bgcode', exact: true })).toBeEnabled();
  expect(submitted).toEqual([
    { profile_sha256: 'a'.repeat(64), approved: true },
    { profile_sha256: 'a'.repeat(64), approved: false },
  ]);
});

it('blocks binary approval when the device release is unavailable', () => {
  render(renderCard({ ...binaryApprovalPrinter, bgcode_approval_available: false }));
  openEditor();
  expect(screen.getByText(/Device release pending/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Approve .bgcode', exact: true })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Revoke profile approval', exact: true })).toBeEnabled();
});

it('can revoke a saved binary approval even while the device release is unavailable', async () => {
  server.use(http.put('/api/v1/printer-previews/52/gcode-profile/approval', async ({ request }) => {
    expect(new URL(request.url).searchParams.get('file_type')).toBe('bgcode');
    const payload = await request.json();
    expect(payload).toEqual({ profile_sha256: 'a'.repeat(64), approved: false });
    return HttpResponse.json(payload);
  }));
  render(renderCard({ ...binaryApprovalPrinter, bgcode_approval_available: false, bgcode_profile_approved: true }));
  openEditor();
  const action = 'Revoke .bgcode approval';
  fireEvent.click(screen.getByRole('button', { name: action, exact: true }));
  const dialog = screen.getByRole('dialog', { name: action });
  fireEvent.click(within(dialog).getByRole('button', { name: action, exact: true }));
  await waitFor(() => expect(dialog).not.toBeInTheDocument());
  expect(screen.getByRole('button', { name: 'Approve .bgcode', exact: true })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Revoke profile approval', exact: true })).toBeEnabled();
});

it('requests the scoped camera image on demand and releases it on close', async () => {
  const create = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:preview-snapshot');
  const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  let requests = 0;
  server.use(http.get('/api/v1/printer-previews/52/camera/snapshot', () => {
    requests++;
    return new HttpResponse(null, { headers: { 'Content-Type': 'image/jpeg' } });
  }));
  try {
    render(renderCard(scopedCameraPrinter, false, true));
    expect(requests).toBe(0);
    fireEvent.click(screen.getByRole('button', { name: 'Snapshot' }));
    const picture = await screen.findByRole('img', { name: 'Snapshot' });
    expect(picture).toHaveAttribute('src', 'blob:preview-snapshot');
    expect(requests).toBe(1);
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('img', { name: 'Snapshot' })).not.toBeInTheDocument();
    expect(revoke).toHaveBeenCalledWith('blob:preview-snapshot');
  } finally {
    create.mockRestore();
    revoke.mockRestore();
  }
});

it('lets an admin remove the manually assigned camera from the same printer', async () => {
  let input: unknown;
  server.use(http.patch('/api/v1/printer-previews/52', async ({ request }) => {
    input = await request.json();
    return HttpResponse.json({ ...scopedCameraPrinter, has_camera: false, camera: null });
  }));
  const configured: PreviewPrinter = {
    ...scopedCameraPrinter,
    url: 'http://printer.local:7125',
    camera: { url: 'http://camera.local/webcam?action=snapshot', kind: 'snapshot' },
  };
  render(renderCard(configured));
  expect(screen.queryByRole('button', { name: 'Snapshot' })).not.toBeInTheDocument();
  openEditor();
  const field = screen.getByLabelText('Camera URL (optional)');
  expect(field).toHaveValue(configured.camera?.url);
  fireEvent.change(field, { target: { value: '' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(input).toMatchObject({ name: 'Assigned Klipper', camera: null }));
});

it('requires a separate API key when enrolling a PrusaLink printer', async () => {
  let input: unknown;
  server.use(http.post('/api/v1/printer-previews/test', async ({ request }) => {
    input = await request.json();
    return HttpResponse.json({ activity: 'idle', provider_version: '6.4.0' });
  }));
  render(<AddPrinterModal betaProviders={['moonraker', 'prusalink', 'octoprint']} existingSerials={[]}
    onAdd={vi.fn()} onClose={vi.fn()} />);
  fireEvent.click(screen.getByRole('combobox', { name: 'Connection type' }));
  fireEvent.click(await screen.findByRole('option', { name: 'PrusaLink' }));
  fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: 'Prusa fixture' } });
  fireEvent.change(screen.getByLabelText(/PrusaLink URL/), { target: { value: 'http://printer.local' } });
  const test = screen.getByRole('button', { name: 'Test connection' });
  expect(test).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Add Printer' })).toBeDisabled();
  const model = screen.getByRole('combobox', { name: /Model/ });
  fireEvent.change(model, { target: { value: 'mk4s' } });
  expect(screen.queryByRole('option', { name: 'Prusa XL' })).not.toBeInTheDocument();
  fireEvent.keyDown(model, { key: 'ArrowDown' });
  fireEvent.keyDown(model, { key: 'Enter' });
  expect(model).toHaveValue('Prusa MK4S');
  fireEvent.change(screen.getByLabelText(/API key/), { target: { value: 'fixture-key' } });
  fireEvent.click(test);
  expect(await screen.findByText(/PrusaLink 6\.4\.0/)).toBeInTheDocument();
  expect(input).toEqual({ provider: 'prusalink', url: 'http://printer.local', api_key: 'fixture-key' });
});

it('loads the third provider and Bambu through the same overview request', async () => {
  let configurationReads = 0;
  let overviewReads = 0;
  server.use(
    http.get('/api/v1/printer-previews/configuration', ({ request }) => {
      configurationReads++;
      expect(new URL(request.url).searchParams.get('provider')).toBe('all');
      return HttpResponse.json({ enabled: true, providers: { octoprint: true } });
    }),
    http.get('/api/v1/bulk/printer-overview', () => {
      overviewReads++;
      return HttpResponse.json({ bambu: [{ id: 7, connected: true }], octoprint_enabled: true, octoprint: [{
        id: 88,
        name: 'Assigned OctoPrint',
        provider: 'octoprint',
        status: { freshness: 'connecting', observation: null, observed_at: null, error: null },
      }] });
    }),
  );
  function OctoPrintOverview() {
    const overview = usePrinterOverview([7], true);
    const status = useQuery({
      queryKey: ['printerStatus', 7],
      queryFn: () => overview.readBambuStatus!(7),
      enabled: overview.readBambuStatus !== undefined,
    });
    return <>
      {status.data?.connected && <span>Bambu online</span>}
      {overview.octoprintEnabled && overview.octoprintPreviews?.map((printer) => renderCard(printer, false))}
    </>;
  }
  render(<OctoPrintOverview />);
  expect(await screen.findByText('Assigned OctoPrint')).toBeInTheDocument();
  expect(await screen.findByText('Bambu online')).toBeInTheDocument();
  expect(configurationReads).toBe(1);
  expect(overviewReads).toBe(1);
});

describe('mirrored Bambu status cache', () => {
  let bulkReads = 0;
  let statusReads = 0;
  let bulkFails = false;
  let bulkState = 'RUNNING';

  // The per-printer fallback answers with a different state than the bulk
  // mirror, so the rendered text shows which source served the card.
  function StatusProbe() {
    const { readBambuStatus, statusFailed } = usePrinterOverview([7], true);
    const status = useQuery({
      queryKey: ['printerStatus', 7],
      queryFn: () => readBambuStatus!(7),
      enabled: readBambuStatus !== undefined,
    });
    return <>
      <span>{status.data?.state ?? 'no state'}</span>
      <span data-testid="overview-failed">{String(statusFailed)}</span>
    </>;
  }

  beforeEach(() => {
    bulkReads = 0;
    statusReads = 0;
    bulkFails = false;
    bulkState = 'RUNNING';
    server.use(
      http.get('/api/v1/printer-previews/configuration', () => HttpResponse.json({ enabled: true, providers: { moonraker: true } })),
      http.get('/api/v1/bulk/printer-overview', () => {
        bulkReads++;
        if (bulkFails) return new HttpResponse(null, { status: 500 });
        return HttpResponse.json({
          bambu: [{ id: 7, connected: true, state: bulkState }],
          moonraker_enabled: true,
          moonraker: [],
        });
      }),
      http.get('/api/v1/printers/7/status', () => {
        statusReads++;
        return HttpResponse.json({ id: 7, connected: true, state: 'IDLE' });
      }),
    );
  });

  it('reuses a fresh mirror instead of a second bulk read', async () => {
    const queryClient = createTestQueryClient();
    render(<QueryClientProvider client={queryClient}><StatusProbe /></QueryClientProvider>);
    expect(await screen.findByText('RUNNING')).toBeInTheDocument();
    expect(bulkReads).toBe(1);

    // Make the overview stale without refetching it: with a fresh mirror the
    // card read must not pull the whole fleet again.
    await queryClient.invalidateQueries({ queryKey: printerOverviewKey, refetchType: 'none' });
    await queryClient.refetchQueries({ queryKey: ['printerStatus', 7] });

    expect(bulkReads).toBe(1);
    expect(statusReads).toBe(0);
    expect(screen.getByText('RUNNING')).toBeInTheDocument();
  });

  it('refetches instead of reusing a mirror older than three polls', async () => {
    const queryClient = createTestQueryClient();
    render(<QueryClientProvider client={queryClient}><StatusProbe /></QueryClientProvider>);
    expect(await screen.findByText('RUNNING')).toBeInTheDocument();

    // A mirror only gets that old when the bulk poll stopped refreshing it, so
    // the cached overview data is stale as well and must not short-circuit the
    // per-printer fallback.
    bulkFails = true;
    await queryClient.invalidateQueries({ queryKey: printerOverviewKey, refetchType: 'none' });
    await queryClient.setQueryData(['printerStatus', 7], { id: 7, connected: true, state: 'RUNNING' }, {
      updatedAt: Date.now() - 20_000,
    });
    await queryClient.refetchQueries({ queryKey: ['printerStatus', 7] });

    expect(statusReads).toBe(1);
    expect(await screen.findByText('IDLE')).toBeInTheDocument();
  });

  it('falls back to the per-printer read while the overview is failing', async () => {
    const queryClient = createTestQueryClient();
    render(<QueryClientProvider client={queryClient}><StatusProbe /></QueryClientProvider>);
    expect(await screen.findByText('RUNNING')).toBeInTheDocument();

    bulkFails = true;
    await act(async () => { await queryClient.refetchQueries({ queryKey: printerOverviewKey }); });
    // The mirror entry is still fresh, but its source is broken.
    const overviewQuery = queryClient.getQueryCache().findAll({ queryKey: printerOverviewKey })[0];
    expect(overviewQuery?.state.status).toBe('error');
    await waitFor(() => expect(screen.getByTestId('overview-failed')).toHaveTextContent('true'));

    await queryClient.refetchQueries({ queryKey: ['printerStatus', 7] });

    expect(statusReads).toBe(1);
    expect(await screen.findByText('IDLE')).toBeInTheDocument();
  });

  it('refetches after a control action invalidated the status entry', async () => {
    const queryClient = createTestQueryClient();
    render(<QueryClientProvider client={queryClient}><StatusProbe /></QueryClientProvider>);
    expect(await screen.findByText('RUNNING')).toBeInTheDocument();

    // The HMS error modal, spool assignment, camera tile controls and the
    // WebSocket handler invalidate exactly this key and expect a real read
    // instead of the entry they just marked stale.
    bulkState = 'PAUSED';
    await queryClient.invalidateQueries({ queryKey: ['printerStatus', 7], refetchType: 'none' });
    await queryClient.invalidateQueries({ queryKey: printerOverviewKey, refetchType: 'none' });
    await queryClient.refetchQueries({ queryKey: ['printerStatus', 7] });

    expect(bulkReads).toBe(2);
    expect(statusReads).toBe(0);
    expect(await screen.findByText('PAUSED')).toBeInTheDocument();
  });
});

it('seeds the raw G-code profile form with the model saved in the dialog', async () => {
  const printer: PreviewPrinter = {
    ...scopedCameraPrinter,
    url: 'http://printer.local:7125',
    model: 'Original model',
  };
  server.use(http.patch('/api/v1/printer-previews/52', async ({ request }) => {
    const update = await request.json() as { model?: string | null };
    return HttpResponse.json({ ...printer, model: update.model });
  }));

  render(renderCard(printer));
  openEditor();
  const model = screen.getByRole('combobox', { name: /Model/ });
  fireEvent.change(model, { target: { value: 'mk4s' } });
  fireEvent.keyDown(model, { key: 'ArrowDown' });
  fireEvent.keyDown(model, { key: 'Enter' });
  expect(model).toHaveValue('Prusa MK4S');
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled());

  fireEvent.click(screen.getByRole('button', { name: 'G-code profile' }));
  const profileForm = screen.getByRole('heading', { name: 'G-code profile' }).closest('form') as HTMLElement;
  // The form seeds its fields on mount, so it has to remount when the dialog
  // saves a different model.
  expect(within(profileForm).getByLabelText(/Slicer printer model/)).toHaveValue('Prusa MK4S');
});

it('polls the preview configuration at most once a minute while the beta is disabled', async () => {
  vi.useFakeTimers();
  try {
    let configurationReads = 0;
    server.use(http.get('/api/v1/printer-previews/configuration', () => {
      configurationReads++;
      return HttpResponse.json({ enabled: false, providers: { moonraker: false } });
    }));

    render(<OverviewPreview canManage={false} />);
    await vi.advanceTimersByTimeAsync(100);
    expect(configurationReads).toBe(1);
    // Regression: the flag was re-read every 5 s although the beta settings
    // toggle invalidates it on its own.
    await vi.advanceTimersByTimeAsync(10_000);
    expect(configurationReads).toBe(1);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(configurationReads).toBeGreaterThanOrEqual(2);
  } finally {
    vi.useRealTimers();
  }
});

describe('preview status error codes', () => {
  afterEach(async () => { await i18n.changeLanguage('en'); });

  // Scoped to its own container so one test can render several cards.
  function renderStatusError(provider: PreviewProvider, error: string) {
    const view = render(renderCard({
      id: provider === 'moonraker' ? 71 : provider === 'prusalink' ? 72 : 73,
      name: `${provider} error printer`,
      provider,
      status: { freshness: 'stale', observed_at: '2026-12-13T06:00:00Z', error, observation: null },
    }, false));
    return within(view.container).getByRole('alert');
  }

  it('translates internal_error under the Moonraker prefix', () => {
    expect(renderStatusError('moonraker', 'internal_error'))
      .toHaveTextContent('The status request failed unexpectedly.');
  });

  it('translates poll_io_closed under the PrusaLink prefix', () => {
    expect(renderStatusError('prusalink', 'poll_io_closed'))
      .toHaveTextContent('The status request was stopped. It starts again with the next update.');
  });

  it('translates internal_error under the OctoPrint prefix', () => {
    expect(renderStatusError('octoprint', 'internal_error'))
      .toHaveTextContent('The status request failed unexpectedly.');
  });

  it('serves the translated catalogue for a non-English app language', async () => {
    await i18n.changeLanguage('de');

    expect(renderStatusError('moonraker', 'internal_error'))
      .toHaveTextContent('Die Statusabfrage ist unerwartet fehlgeschlagen.');
    expect(renderStatusError('moonraker', 'profile_invalid'))
      .toHaveTextContent('Der gespeicherte Profilstand ist nicht mehr lesbar.');
  });

  it('translates the validation codes the preview API returns', () => {
    const cases: [PreviewProvider, string, string][] = [
      ['moonraker', 'invalid_model', 'The model contains characters that are not allowed.'],
      ['prusalink', 'invalid_location', 'The location contains characters that are not allowed.'],
      ['octoprint', 'invalid_key', 'The API key is not valid.'],
      ['moonraker', 'profile_invalid', 'The saved G-code profile can no longer be read. Save and approve the profile again.'],
    ];

    for (const [provider, code, text] of cases) {
      const alert = renderStatusError(provider, code);
      expect(alert).toHaveTextContent(text);
      expect(alert).not.toHaveTextContent('The operation failed.');
      expect(alert).not.toHaveTextContent(`errors.${code}`);
    }
  });

  it('translates invalid_model on the form error path', async () => {
    server.use(http.patch('/api/v1/printer-previews/52', () =>
      HttpResponse.json({ detail: { code: 'invalid_model' } }, { status: 400 })));
    render(renderCard({ ...scopedCameraPrinter, url: 'http://printer.local:7125', model: 'Original model' }));
    openEditor();

    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The model contains characters that are not allowed.');
    expect(alert).not.toHaveTextContent('The operation failed.');
  });

  it('falls back to the generic message instead of showing an unknown key', () => {
    const alert = renderStatusError('moonraker', 'brand_new_failure_code');

    expect(alert).toHaveTextContent('The operation failed.');
    expect(alert).not.toHaveTextContent('brand_new_failure_code');
    expect(alert).not.toHaveTextContent('moonrakerPreview.errors');
  });
});
