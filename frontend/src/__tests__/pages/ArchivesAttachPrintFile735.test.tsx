/**
 * An archive recorded without its print file is completed from an upload (#735).
 *
 * The printer reports only the project title and `plate_N.gcode`, so a file
 * renamed in the slicer's Send dialog is not found and the archive is kept
 * without it. The card offers the upload only while that file is missing.
 */

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';

import { render } from '../utils';
import { server } from '../mocks/server';
import { ArchivesPage } from '../../pages/ArchivesPage';

const archive = (overrides: Record<string, unknown>) => ({
  id: 1,
  filename: '/data/Metadata/plate_2.gcode',
  print_name: 'Health and Mana potion lamps (HP & MP lamps)',
  printer_id: 1,
  printer_name: 'X1 Carbon',
  print_time_seconds: 3600,
  filament_used_grams: 15.5,
  status: 'completed',
  started_at: '2024-01-01T10:00:00Z',
  completed_at: '2024-01-01T11:00:00Z',
  thumbnail_path: '/thumbnails/1.png',
  notes: null,
  rating: null,
  project_id: null,
  project_name: null,
  project_color: null,
  print_count: 1,
  tags: '',
  created_at: '2024-01-01T09:00:00Z',
  updated_at: '2024-01-01T11:00:00Z',
  has_f3d: false,
  file_path: '',
  ...overrides,
});

const stats = {
  total_archives: 2,
  total_print_time_seconds: 36000,
  total_filament_grams: 500,
  prints_this_week: 5,
  prints_this_month: 20,
};

describe('ArchivesPage - attach the print file (#735)', () => {
  beforeEach(() => {
    window.history.replaceState({}, '', '/archives');
    server.use(
      http.get('/api/v1/archives/', () =>
        HttpResponse.json([
          archive({ id: 1, print_name: 'Recorded without its file' }),
          archive({ id: 2, print_name: 'Recorded with its file', file_path: 'archives/1/b.gcode.3mf' }),
        ]),
      ),
      http.get('/api/v1/archives/stats', () => HttpResponse.json(stats)),
      http.get('/api/v1/printers/', () => HttpResponse.json([{ id: 1, name: 'X1 Carbon' }])),
      http.get('/api/v1/projects/', () => HttpResponse.json([])),
      http.get('/api/v1/archives/tags', () => HttpResponse.json([])),
      http.get('/api/v1/archives/:id/plates', () =>
        HttpResponse.json({ archive_id: 1, filename: 'sample.3mf', plates: [], is_multi_plate: false }),
      ),
      http.get('/api/v1/archives/:id/filament-requirements', () => HttpResponse.json([])),
    );
  });

  it('offers the upload only for an archive without its print file', async () => {
    render(<ArchivesPage />);

    const inputs = await screen.findAllByTestId('attach-print-file-input');
    expect(inputs).toHaveLength(1);
    expect(inputs[0]).toHaveAttribute('accept', '.3mf');
  });

  it('posts the picked file and confirms it', async () => {
    const calls = vi.fn();
    server.use(
      http.post('/api/v1/archives/:id/print-file', async ({ params, request }) => {
        calls({ id: Number(params.id), hasFile: (await request.formData()).has('file') });
        return HttpResponse.json({ status: 'attached', print_name: 'Recorded without its file', plate_id: 2 });
      }),
    );
    render(<ArchivesPage />);

    const input = (await screen.findAllByTestId('attach-print-file-input'))[0];
    const file = new File([new Uint8Array([1, 2, 3])], 'lamps.gcode.3mf', { type: 'application/octet-stream' });
    fireEvent.change(input, { target: { files: [file] } });

    await waitFor(() => expect(calls).toHaveBeenCalledWith({ id: 1, hasFile: true }));
    expect(await screen.findByText('Print file attached')).toBeInTheDocument();
  });
});
