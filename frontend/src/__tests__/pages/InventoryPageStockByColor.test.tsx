import { describe, it, expect, beforeEach } from 'vitest';
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { render } from '../utils';
import InventoryPageRouter from '../../pages/InventoryPage';
import { server } from '../mocks/server';

const baseSpool = {
  id: 1,
  material: 'PLA',
  subtype: null,
  brand: 'Polymaker',
  color_name: 'Red',
  rgba: 'FF0000FF',
  extra_colors: null,
  effect_type: null,
  label_weight: 1000,
  core_weight: 250,
  core_weight_catalog_id: null,
  weight_used: 300,
  weight_used_baseline: 0,
  slicer_filament: null,
  slicer_filament_name: null,
  nozzle_temp_min: null,
  nozzle_temp_max: null,
  note: null,
  added_full: null,
  last_used: null,
  encode_time: null,
  tag_uid: null,
  tray_uuid: null,
  data_origin: null,
  tag_type: null,
  archived_at: null,
  created_at: '2025-01-01T00:00:00Z',
  updated_at: '2025-01-01T00:00:00Z',
  k_profiles: [],
  cost_per_kg: null,
  last_scale_weight: null,
  last_weighed_at: null,
  stock_checked_at: null,
};

const spool = (over: Record<string, unknown>) => ({ ...baseSpool, ...over });

const mockSpools = [
  spool({ id: 1, material: 'PLA', subtype: 'Basic', brand: 'Bambu Lab', color_name: 'Black', rgba: '000000FF', weight_used: 200 }),
  spool({ id: 2, material: 'PLA', subtype: 'Basic', brand: 'Polymaker', color_name: 'black', rgba: '101010FF', weight_used: 0 }),
  spool({ id: 3, material: 'PLA', subtype: 'Matte', brand: 'Bambu Lab', color_name: 'Black', rgba: '000000FF', weight_used: 0 }),
  spool({ id: 6, material: 'PLA', subtype: 'Basic', brand: 'Bambu Lab', color_name: 'White', rgba: 'FFFFFFFF', weight_used: 600 }),
  spool({ id: 4, material: 'PETG', subtype: null, brand: 'eSun', color_name: 'Blue', rgba: '0000FFFF', weight_used: 0 }),
  spool({ id: 5, material: 'PLA', subtype: 'Basic', brand: 'Bambu Lab', color_name: 'Black', rgba: '000000FF', weight_used: 0, archived_at: '2026-04-01T00:00:00Z' }),
];

describe('InventoryPage stock by colour', () => {
  beforeEach(() => {
    server.use(
      http.get('/api/v1/settings/spoolman', () => HttpResponse.json({
        spoolman_enabled: 'false',
        spoolman_url: '',
        spoolman_sync_mode: 'auto',
        spoolman_disable_weight_sync: 'false',
        spoolman_report_partial_usage: 'true',
      })),
      http.get('/api/v1/inventory/spools', () => HttpResponse.json(mockSpools)),
      http.get('/api/v1/inventory/assignments', () => HttpResponse.json([])),
    );
  });

  it('sums each material, subtype and colour over active spools', async () => {
    const user = userEvent.setup();
    render(<InventoryPageRouter />);

    await user.click(await screen.findByRole('button', { name: 'By colour' }));

    const panel = screen.getByRole('region', { name: 'Stock by colour' });
    const rows = within(panel)
      .getAllByTestId('stock-by-color-row')
      .map((row) => Array.from(row.querySelectorAll('td')).map((td) => td.textContent?.trim()));
    expect(rows).toEqual([
      ['PLA Basic', 'Black', '2', '1.8 kg'],
      ['PLA Matte', 'Black', '1', '1.0 kg'],
      ['PLA Basic', 'White', '1', '400 g'],
      ['PETG', 'Blue', '1', '1.0 kg'],
    ]);
  });

  it('lists the brands a row adds up', async () => {
    const user = userEvent.setup();
    render(<InventoryPageRouter />);

    await user.click(await screen.findByRole('button', { name: 'By colour' }));

    expect(screen.getByTitle('Brands: Bambu Lab, Polymaker')).toBeInTheDocument();
  });

  it('closes again', async () => {
    const user = userEvent.setup();
    render(<InventoryPageRouter />);

    await user.click(await screen.findByRole('button', { name: 'By colour' }));
    const panel = screen.getByRole('region', { name: 'Stock by colour' });
    await user.click(within(panel).getByRole('button', { name: 'Close' }));

    expect(screen.queryByRole('region', { name: 'Stock by colour' })).not.toBeInTheDocument();
  });
});
