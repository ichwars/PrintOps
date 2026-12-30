/**
 * The archive cost row separates material, energy and the machine share
 * (#633). A run without a measured duration has no machine share and shows
 * none — not a zero.
 */

import { describe, it, expect, beforeEach } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import { render } from '../utils';
import { ArchivesPage } from '../../pages/ArchivesPage';
import { http, HttpResponse } from 'msw';
import { server } from '../mocks/server';
import { setAuthToken } from '../../api/client';

const baseArchive = {
  printer_id: 1,
  printer_name: 'H2S',
  print_time_seconds: 7200,
  filament_used_grams: 12.5,
  thumbnail_path: null,
  notes: null,
  rating: null,
  project_id: null,
  project_name: null,
  project_color: null,
  print_count: 1,
  tags: '',
  has_f3d: false,
  started_at: '2026-10-07T10:00:00Z',
  completed_at: '2026-10-07T12:00:00Z',
  created_at: '2026-10-07T10:00:00Z',
  updated_at: '2026-10-07T10:00:00Z',
};

const archives = [
  {
    ...baseArchive,
    id: 1,
    filename: 'priced.gcode.3mf',
    print_name: 'Priced run',
    status: 'completed',
    cost: 4.5,
    energy_cost: 0.9,
    energy_kwh: 6,
    machine_hourly_rate: 0.1,
    machine_duration_seconds: 7200,
    machine_cost: 0.2,
    total_machine_cost: 0.2,
  },
  {
    ...baseArchive,
    id: 2,
    filename: 'unknown-duration.gcode.3mf',
    print_name: 'Unknown duration',
    status: 'completed',
    cost: 4.5,
    energy_cost: null,
    energy_kwh: null,
    machine_hourly_rate: 0.1,
    machine_duration_seconds: null,
    machine_cost: null,
    total_machine_cost: null,
  },
];

describe('ArchivesPage machine cost position (#633)', () => {
  beforeEach(() => {
    setAuthToken(null);
    server.use(
      http.get('/api/v1/archives/', () => HttpResponse.json(archives)),
      http.get('/api/v1/archives/stats', () =>
        HttpResponse.json({
          total_archives: 2,
          total_print_time_seconds: 7200,
          total_filament_grams: 25,
          prints_this_week: 2,
          prints_this_month: 2,
        })
      ),
      http.get('/api/v1/printers/', () => HttpResponse.json([{ id: 1, name: 'H2S' }])),
      http.get('/api/v1/projects/', () => HttpResponse.json([])),
      http.get('/api/v1/archives/tags', () => HttpResponse.json([]))
    );
  });

  it('shows the machine share as its own position and omits it when unknown', async () => {
    render(<ArchivesPage />);

    await waitFor(() => expect(screen.getAllByTestId('archive-costs')).toHaveLength(2));

    const machine = screen.getAllByTestId('archive-machine-cost');
    expect(machine).toHaveLength(1);
    expect(machine[0].textContent).toMatch(/0\.20$/);
    expect(machine[0]).toHaveAttribute('title', 'Machine cost (print time × hourly rate)');
    expect(screen.getAllByTestId('archive-energy-cost')).toHaveLength(1);
  });
});
