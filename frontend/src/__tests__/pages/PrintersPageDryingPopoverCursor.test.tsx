/**
 * Tests for #728 (upstream bambuddy #3975/#3977): the drying popover and the
 * printer card must show the normal cursor outside their controls.
 *
 * The card only gets a click handler (and the pointer cursor) in compact view
 * or selection mode. The popover's backdrop and panel set cursor-default as a
 * safeguard so they never inherit the pointer from the card.
 */

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '../utils';
import { PrintersPage } from '../../pages/PrintersPage';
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
  location: 'Workshop',
  auto_archive: true,
  created_at: '2024-01-01T00:00:00Z',
  updated_at: '2024-01-01T00:00:00Z',
};

const tray = (id: number, color: string) => ({
  id,
  tray_color: color,
  tray_type: 'PLA',
  tray_sub_brands: '',
  tray_id_name: null,
  tray_info_idx: 'GFL99',
  remain: -1,
  k: null,
  cali_idx: null,
  tag_uid: null,
  tray_uuid: null,
  nozzle_temp_min: 190,
  nozzle_temp_max: 230,
  drying_temp: null,
  drying_time: null,
  state: 27,
  exists: true,
});

const ams = {
  id: 0,
  ams_type: 1,
  humidity: 33,
  temp: 27.6,
  is_ams_ht: false,
  serial_number: 'SN001',
  sw_ver: '02.00.32.82',
  dry_time: 0,
  dry_status: 0,
  dry_sub_status: 0,
  dry_sf_reason: [],
  module_type: 'n3f',
  tray: [tray(0, 'DE4343FF'), tray(1, 'FFFFFFFF'), tray(2, '757575FF'), tray(3, '000000FF')],
};

const printerStatus = {
  connected: true,
  state: 'IDLE',
  progress: 0,
  layer_num: 0,
  total_layers: 0,
  temperatures: { nozzle: 25, bed: 25, chamber: 25 },
  remaining_time: 0,
  filename: null,
  wifi_signal: -50,
  speed_level: 2,
  tray_now: 255,
  supports_drying: true,
  drying_screen_only: false,
  ams: [ams],
  vt_tray: [],
};

async function openDryingPopover(user: ReturnType<typeof userEvent.setup>) {
  const trigger = await screen.findByRole('button', { name: 'Start Drying' });
  await user.click(trigger);
  await screen.findByTestId('drying-popover-backdrop');
}

describe('PrintersPage - drying popover cursor (#728)', () => {
  beforeEach(() => {
    server.use(
      http.get('/api/v1/printers/', () => HttpResponse.json([mockPrinter])),
      http.get('/api/v1/printers/:id/status', () => HttpResponse.json(printerStatus)),
      http.get('/api/v1/queue/', () => HttpResponse.json([])),
    );
  });

  afterEach(() => {
    vi.mocked(localStorage.getItem).mockReset();
    vi.mocked(localStorage.setItem).mockReset();
    vi.mocked(localStorage.removeItem).mockReset();
  });

  it('shows cursor-default on the popover backdrop and panel, not the pointer', async () => {
    const user = userEvent.setup();
    render(<PrintersPage />);
    await openDryingPopover(user);

    expect(screen.getByTestId('drying-popover-backdrop')).toHaveClass('cursor-default');
    expect(screen.getByRole('dialog')).toHaveClass('cursor-default');
  });

  it('exposes the start button as drying-start-confirm', async () => {
    const user = userEvent.setup();
    render(<PrintersPage />);
    await openDryingPopover(user);

    expect(screen.getByTestId('drying-start-confirm')).toBeInTheDocument();
    expect(screen.getByTestId('drying-start-confirm')).toBeEnabled();
  });

  it('card has no pointer cursor at the default (expanded) size', async () => {
    render(<PrintersPage />);

    await waitFor(() => expect(document.getElementById('printer-card-1')).not.toBeNull());
    expect(document.getElementById('printer-card-1')).not.toHaveClass('cursor-pointer');
  });

  it('card has the pointer cursor in compact view', async () => {
    vi.mocked(localStorage.getItem).mockImplementation((key: string) =>
      key === 'printerCardSize' ? '1' : null,
    );
    render(<PrintersPage />);

    await waitFor(() => expect(document.getElementById('printer-card-1')).not.toBeNull());
    expect(document.getElementById('printer-card-1')).toHaveClass('cursor-pointer');
  });
});
