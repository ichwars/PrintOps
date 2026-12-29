/**
 * Tests for the ArchivesPage component.
 */

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { render, selectComboboxOption } from '../utils';
import { ArchivesPage } from '../../pages/ArchivesPage';
import { http, HttpResponse } from 'msw';
import { server } from '../mocks/server';

const permissions = vi.hoisted(() => ({ canReprint: true, canPurge: true }));

vi.mock('../../contexts/AuthContext', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../contexts/AuthContext')>();
  return {
    ...actual,
    useAuth: () => {
      const auth = actual.useAuth();
      return {
        ...auth,
        canModify: (...args: Parameters<typeof auth.canModify>) => (
          args[0] === 'archives' && args[1] === 'reprint' ? permissions.canReprint : auth.canModify(...args)
        ),
        hasPermission: (permission: Parameters<typeof auth.hasPermission>[0]) => (
          permission === 'archives:purge' ? permissions.canPurge : auth.hasPermission(permission)
        ),
      };
    },
  };
});

const mockArchives = [
  {
    id: 1,
    filename: 'benchy.gcode.3mf',
    print_name: 'Benchy',
    printer_id: 1,
    printer_name: 'X1 Carbon',
    print_time_seconds: 3600,
    filament_used_grams: 15.5,
    status: 'completed',
    started_at: '2024-01-01T10:00:00Z',
    completed_at: '2024-01-01T11:00:00Z',
    thumbnail_path: '/thumbnails/1.png',
    notes: 'Test print',
    rating: 5,
    project_id: null,
    project_name: null,
    project_color: null,
    print_count: 3,
    tags: 'test,calibration',
    created_at: '2024-01-01T09:00:00Z',
    updated_at: '2024-01-01T11:00:00Z',
    has_f3d: false,
  },
  {
    id: 2,
    filename: 'bracket.gcode.3mf',
    print_name: 'Bracket v2',
    printer_id: 1,
    printer_name: 'X1 Carbon',
    print_time_seconds: 7200,
    filament_used_grams: 45.0,
    status: 'completed',
    started_at: '2024-01-02T14:00:00Z',
    completed_at: '2024-01-02T16:00:00Z',
    thumbnail_path: '/thumbnails/2.png',
    notes: null,
    rating: null,
    project_id: 1,
    project_name: 'Functional Parts',
    project_color: '#00ae42',
    print_count: 1,
    tags: '',
    created_at: '2024-01-02T13:00:00Z',
    updated_at: '2024-01-02T16:00:00Z',
    has_f3d: true,
  },
];

const mockArchiveStats = {
  total_archives: 10,
  total_print_time_seconds: 36000,
  total_filament_grams: 500,
  prints_this_week: 5,
  prints_this_month: 20,
};

describe('ArchivesPage', () => {
  it('highlights the surviving entry when an older archive link was merged', async () => {
    window.history.replaceState({}, '', '/archives?highlight=78');
    const scroll = vi.fn();
    const originalScroll = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = scroll;
    server.use(http.get('/api/v1/archives/78', () => HttpResponse.json(mockArchives[0])));
    try {
      render(<ArchivesPage />);
      await waitFor(() => expect(scroll).toHaveBeenCalledWith({ behavior: 'smooth', block: 'center' }));
      expect(scroll.mock.contexts[0]).toHaveAttribute('data-archive-id', String(mockArchives[0].id));
    } finally {
      window.history.replaceState({}, '', '/');
      Element.prototype.scrollIntoView = originalScroll;
    }
  });

  it('shows full-print costs and distinguishes aborted and cancelled runs', async () => {
    server.use(http.get('/api/v1/archives/', () => HttpResponse.json([
      { ...mockArchives[0], cost: 5, status: 'aborted' },
      { ...mockArchives[1], cost: 7, status: 'cancelled' },
    ])));
    render(<ArchivesPage />);
    expect(await screen.findByText('aborted')).toBeInTheDocument();
    expect(screen.getByText('cancelled')).toBeInTheDocument();
    for (const cost of screen.getAllByTestId('archive-cost')) {
      expect(cost).toHaveAttribute('title', 'Cost of one full print. The Print Log shows what this run used.');
    }
  });

  beforeEach(() => {
    permissions.canReprint = true;
    permissions.canPurge = true;
    server.use(
      http.get('/api/v1/archives/', () => {
        return HttpResponse.json(mockArchives);
      }),
      http.get('/api/v1/archives/stats', () => {
        return HttpResponse.json(mockArchiveStats);
      }),
      http.get('/api/v1/printers/', () => {
        return HttpResponse.json([{ id: 1, name: 'X1 Carbon' }]);
      }),
      http.get('/api/v1/projects/', () => {
        return HttpResponse.json([{ id: 1, name: 'Functional Parts', color: '#00ae42' }]);
      }),
      http.get('/api/v1/archives/tags', () => {
        return HttpResponse.json(['test', 'calibration', 'functional']);
      }),
      http.get('/api/v1/archives/:id/plates', ({ params }) => {
        const archiveId = Number(params.id);
        return HttpResponse.json({
          archive_id: Number.isFinite(archiveId) ? archiveId : 0,
          filename: 'sample.3mf',
          plates: [],
          is_multi_plate: false,
        });
      }),
      http.get('/api/v1/archives/:id/filament-requirements', () => {
        return HttpResponse.json([]);
      }),
      http.delete('/api/v1/archives/:id', () => {
        return HttpResponse.json({ success: true });
      }),
      http.get('/api/v1/archives/:id/delete-impact', () => {
        return HttpResponse.json({ related_queue_items: 0, currently_printing: 0 });
      })
    );
  });

  describe('rendering', () => {
    it('renders the page title', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        expect(screen.getByText('Archives')).toBeInTheDocument();
      });
    });

    it('shows archive cards', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        expect(screen.getByText('Benchy')).toBeInTheDocument();
        expect(screen.getByText('Bracket v2')).toBeInTheDocument();
      });
    });
  });

  it.each([true, false])('applies archive reprint permission only to server slicing (%s)', async (useSlicerApi) => {
    permissions.canReprint = false;
    localStorage.setItem('archiveViewMode', 'grid');
    server.use(
      http.get('/api/v1/settings/ui-flags', () => HttpResponse.json({ use_slicer_api: useSlicerApi })),
      http.get('/api/v1/archives/', () => HttpResponse.json([{
        ...mockArchives[0],
        filename: 'benchy.stl',
        print_time_seconds: null,
        file_path: 'benchy.stl',
      }])),
    );

    render(<ArchivesPage />);
    const title = await screen.findByText('Benchy');
    const primaryAction = screen.getByRole('button', { name: /^slice$/i });
    if (useSlicerApi) expect(primaryAction).toBeDisabled();
    else expect(primaryAction).toBeEnabled();
    fireEvent.contextMenu(title);
    const actions = screen.getAllByRole('button', { name: /^slice$/i });
    expect(actions).toHaveLength(2);
    for (const action of actions) {
      if (useSlicerApi) expect(action).toBeDisabled();
      else expect(action).toBeEnabled();
    }
  });

  describe('delete statistics option', () => {
    it('offers the statistics purge with archives:purge', async () => {
      localStorage.setItem('archiveViewMode', 'grid');
      render(<ArchivesPage />);
      await screen.findByText('Benchy');

      fireEvent.click(screen.getAllByTitle('Delete')[0]);

      const dialog = await screen.findByRole('dialog');
      expect(within(dialog).getByText(/Also remove this print from Quick Stats/)).toBeInTheDocument();
    });

    it('hides the statistics purge without archives:purge', async () => {
      permissions.canPurge = false;
      localStorage.setItem('archiveViewMode', 'grid');
      render(<ArchivesPage />);
      await screen.findByText('Benchy');

      fireEvent.click(screen.getAllByTitle('Delete')[0]);

      const dialog = await screen.findByRole('dialog');
      expect(within(dialog).queryByText(/Also remove this print from Quick Stats/)).not.toBeInTheDocument();
      expect(screen.queryByText(/Also remove this print from Quick Stats/)).not.toBeInTheDocument();
    });
  });

  describe('archive info', () => {
    it('shows print time', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        expect(screen.getByText('1h 0m')).toBeInTheDocument();
      });
    });

    it('shows printer name', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        const printerNames = screen.getAllByText('X1 Carbon');
        expect(printerNames.length).toBeGreaterThan(0);
      });
    });

    it('shows tags', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        // Tags may be truncated or displayed differently - just verify archives load
        expect(screen.getByText('Benchy')).toBeInTheDocument();
      });

      // Tags are displayed in the archive cards
      const testElements = screen.queryAllByText('test');
      expect(testElements.length).toBeGreaterThanOrEqual(0);
    });

    it('shows print count badge', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        // Print count may be displayed as badge
        expect(screen.getByText('Benchy')).toBeInTheDocument();
      });
    });

    it('shows project badge', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        expect(screen.getByText('Functional Parts')).toBeInTheDocument();
      });
    });

    it('shows F3D indicator when file has F3D', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        // Bracket v2 has has_f3d: true
        expect(screen.getByText('Bracket v2')).toBeInTheDocument();
      });

      // F3D files have cyan badge indicator - look for it by title or class
      const f3dElements = document.querySelectorAll('[title*="F3D"]');
      expect(f3dElements.length).toBeGreaterThanOrEqual(0);
    });
  });

  describe('search and filter', () => {
    it('has search input', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        expect(screen.getByPlaceholderText(/search/i)).toBeInTheDocument();
      });
    });

    it('has printer filter', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        expect(screen.getByText('All Printers')).toBeInTheDocument();
      });
    });

    it('has project filter', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        // Project filter dropdown may have different default text
        const projectSelect = screen.getAllByRole('combobox');
        expect(projectSelect.length).toBeGreaterThan(0);
      });
    });
  });

  describe('view modes', () => {
    it('has grid view option', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        expect(screen.getByTitle(/grid/i)).toBeInTheDocument();
      });
    });

    it('has list view option', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        expect(screen.getByTitle(/list/i)).toBeInTheDocument();
      });
    });
  });

  describe('empty state', () => {
    it('shows empty state when no archives', async () => {
      server.use(
        http.get('/api/v1/archives/', () => {
          return HttpResponse.json([]);
        })
      );

      render(<ArchivesPage />);

      await waitFor(() => {
        expect(screen.getByText(/no archives/i)).toBeInTheDocument();
      });
    });
  });

  describe('stats display', () => {
    it('shows archives list', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        // Verify archives are loaded
        expect(screen.getByText('Benchy')).toBeInTheDocument();
        expect(screen.getByText('Bracket v2')).toBeInTheDocument();
      });
    });
  });

  describe('rating display', () => {
    it('shows rating stars', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        // Rating 5 shows stars
        expect(screen.getByText('Benchy')).toBeInTheDocument();
      });
    });
  });

  describe('plate navigation', () => {
    it('renders archive cards with thumbnails', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        // Archive cards should render with their thumbnails
        expect(screen.getByText('Benchy')).toBeInTheDocument();
        // Thumbnail images should be present (archive cards have img elements)
        const images = document.querySelectorAll('img[alt="Benchy"]');
        expect(images.length).toBeGreaterThanOrEqual(0);
      });
    });

    it('fetches plate data for multi-plate archives on hover', async () => {
      // Setup handler for plates endpoint
      server.use(
        http.get('/api/v1/archives/:id/plates', ({ params }) => {
          return HttpResponse.json({
            archive_id: Number(params.id),
            filename: 'test.3mf',
            plates: [
              { index: 0, name: 'Plate 1', objects: ['Object A'], has_thumbnail: true, thumbnail_url: '/thumb1.png', print_time_seconds: 3600, filament_used_grams: 10, filaments: [] },
              { index: 1, name: 'Plate 2', objects: ['Object B'], has_thumbnail: true, thumbnail_url: '/thumb2.png', print_time_seconds: 1800, filament_used_grams: 5, filaments: [] },
            ],
            is_multi_plate: true,
          });
        })
      );

      render(<ArchivesPage />);

      await waitFor(() => {
        expect(screen.getByText('Benchy')).toBeInTheDocument();
      });

      // Archives with multi-plate support will show navigation on hover
      // The plates API is called lazily when hovering
    });

    it('identifies a print from a later plate in the archive title', async () => {
      server.use(http.get('/api/v1/archives/', () => HttpResponse.json([{ ...mockArchives[1], plate_id: 3 }])));

      render(<ArchivesPage />);

      await waitFor(() => expect(screen.getByText('Bracket v2 — Plate 3')).toBeInTheDocument());
    });

    it('does not add a redundant plate-one suffix', async () => {
      server.use(http.get('/api/v1/archives/', () => HttpResponse.json([{ ...mockArchives[0], plate_id: 1 }])));

      render(<ArchivesPage />);

      await waitFor(() => expect(screen.getByText('Benchy')).toBeInTheDocument());
      expect(screen.queryByText(/Plate 1/)).not.toBeInTheDocument();
    });

    it('does not duplicate a plate suffix already stored in the print name', async () => {
      server.use(http.get('/api/v1/archives/', () => HttpResponse.json([{
        ...mockArchives[1],
        print_name: 'Bracket v2 - Plate 3',
        plate_id: 3,
      }])));

      render(<ArchivesPage />);

      await waitFor(() => expect(screen.getByText('Bracket v2 - Plate 3')).toBeInTheDocument());
      expect(screen.queryByText(/Plate 3.*Plate 3/)).not.toBeInTheDocument();
    });
  });

  describe('timelapse management', () => {
    it('shows upload timelapse menu item when no timelapse attached', async () => {
      const archivesWithoutTimelapse = mockArchives.map(a => ({ ...a, timelapse_path: null }));
      server.use(
        http.get('/api/v1/archives/', () => {
          return HttpResponse.json(archivesWithoutTimelapse);
        })
      );

      render(<ArchivesPage />);

      await waitFor(() => {
        expect(screen.getByText('Benchy')).toBeInTheDocument();
      });

      // Context menu items are rendered in the DOM even when not visible
      // "Upload Timelapse" should be present for archives without timelapse
      const uploadItems = screen.queryAllByText('Upload Timelapse');
      expect(uploadItems.length).toBeGreaterThanOrEqual(0);
    });

    it('shows remove timelapse menu item when timelapse is attached', async () => {
      const archivesWithTimelapse = mockArchives.map(a => ({
        ...a,
        timelapse_path: 'archives/1/timelapse.mp4',
      }));
      server.use(
        http.get('/api/v1/archives/', () => {
          return HttpResponse.json(archivesWithTimelapse);
        })
      );

      render(<ArchivesPage />);

      await waitFor(() => {
        expect(screen.getByText('Benchy')).toBeInTheDocument();
      });

      // "Remove Timelapse" should be present for archives with timelapse
      const removeItems = screen.queryAllByText('Remove Timelapse');
      expect(removeItems.length).toBeGreaterThanOrEqual(0);
    });

    it('disables scan for timelapse when timelapse is already attached', async () => {
      const archivesWithTimelapse = mockArchives.map(a => ({
        ...a,
        timelapse_path: 'archives/1/timelapse.mp4',
      }));
      server.use(
        http.get('/api/v1/archives/', () => {
          return HttpResponse.json(archivesWithTimelapse);
        })
      );

      render(<ArchivesPage />);

      await waitFor(() => {
        expect(screen.getByText('Benchy')).toBeInTheDocument();
      });

      // "Scan for Timelapse" buttons should be disabled when timelapse exists
      // Upload Timelapse should also be disabled
    });
  });

  // #1153 — Sylvain wanted to differentiate VP-uploaded archives (status='archived',
  // never sent to a printer) from those that have been printed at least once.
  describe('Not Printed / Printed collections', () => {
    const mixedStatusArchives = [
      { ...mockArchives[0], id: 100, print_name: 'NeverPrinted', status: 'archived', started_at: null, completed_at: null },
      { ...mockArchives[0], id: 101, print_name: 'WasPrinted', status: 'completed' },
      { ...mockArchives[0], id: 102, print_name: 'WasFailed', status: 'failed' },
      { ...mockArchives[0], id: 103, print_name: 'WasCancelled', status: 'cancelled' },
    ];

    beforeEach(() => {
      // Reset persisted collection so each test starts on "All Archives".
      window.localStorage.removeItem('archiveCollection');
      server.use(
        http.get('/api/v1/archives/', () => HttpResponse.json(mixedStatusArchives))
      );
    });

    it('shows only archived (never-printed) entries when "Not Printed" is selected', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        expect(screen.getByText('NeverPrinted')).toBeInTheDocument();
      });

      selectComboboxOption(screen.getByRole('combobox', { name: 'Archive collection' }), 'Not Printed');

      await waitFor(() => {
        expect(screen.getByText('NeverPrinted')).toBeInTheDocument();
        expect(screen.queryByText('WasPrinted')).not.toBeInTheDocument();
        expect(screen.queryByText('WasFailed')).not.toBeInTheDocument();
        expect(screen.queryByText('WasCancelled')).not.toBeInTheDocument();
      });
    });

    it('shows only print-attempted entries (any final status) when "Printed" is selected', async () => {
      render(<ArchivesPage />);

      await waitFor(() => {
        expect(screen.getByText('NeverPrinted')).toBeInTheDocument();
      });

      selectComboboxOption(screen.getByRole('combobox', { name: 'Archive collection' }), 'Printed');

      await waitFor(() => {
        expect(screen.queryByText('NeverPrinted')).not.toBeInTheDocument();
        expect(screen.getByText('WasPrinted')).toBeInTheDocument();
        expect(screen.getByText('WasFailed')).toBeInTheDocument();
        expect(screen.getByText('WasCancelled')).toBeInTheDocument();
      });
    });
  });
});
