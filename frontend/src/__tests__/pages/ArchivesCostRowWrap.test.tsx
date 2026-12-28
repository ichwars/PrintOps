/**
 * The cost row of an archive card wraps inside its cell (#3963).
 *
 * A phone shows two cards side by side, so roughly half the width is left for
 * the row. With a long currency and both amounts, the row ran over the
 * neighbouring card instead of wrapping.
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
  print_time_seconds: 3600,
  filament_used_grams: 4.17,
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
  created_at: '2026-10-07T10:00:00Z',
  updated_at: '2026-10-07T10:00:00Z',
};

const archives = [
  {
    ...baseArchive,
    id: 1,
    filename: 'single.gcode.3mf',
    print_name: 'Single',
    status: 'completed',
    completed_at: '2026-10-07T11:00:00Z',
    cost: 1250000.5,
    energy_cost: 250000.25,
    energy_kwh: 1.5,
  },
];

describe('ArchivesPage cost row (#3963)', () => {
  beforeEach(() => {
    setAuthToken(null);
    server.use(
      http.get('/api/v1/archives/', () => HttpResponse.json(archives)),
      http.get('/api/v1/archives/stats', () =>
        HttpResponse.json({
          total_archives: 1,
          total_print_time_seconds: 3600,
          total_filament_grams: 4.17,
          prints_this_week: 1,
          prints_this_month: 1,
        })
      ),
      http.get('/api/v1/printers/', () => HttpResponse.json([{ id: 1, name: 'H2S' }])),
      http.get('/api/v1/projects/', () => HttpResponse.json([])),
      http.get('/api/v1/archives/tags', () => HttpResponse.json([]))
    );
  });

  it('wraps inside its cell instead of running over the next card', async () => {
    render(<ArchivesPage />);
    await waitFor(() => expect(screen.getAllByTestId('archive-cost')).toHaveLength(1));

    const row = screen.getByTestId('archive-costs');

    expect(row).toHaveClass('flex-wrap');
    expect(row).toHaveClass('gap-y-1');
    expect(row).toContainElement(screen.getByTestId('archive-cost'));
  });
});
