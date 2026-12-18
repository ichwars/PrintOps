/**
 * Tests for the FileManagerPage component.
 */

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '../utils';
import { FileManagerPage } from '../../pages/FileManagerPage';
import { http, HttpResponse } from 'msw';
import { server } from '../mocks/server';

// Mock data
const mockFolders = [
  {
    id: 1,
    name: 'Functional Parts',
    parent_id: null,
    file_count: 5,
    project_id: null,
    archive_id: null,
    project_name: null,
    archive_name: null,
    children: [
      {
        id: 2,
        name: 'Brackets',
        parent_id: 1,
        file_count: 3,
        project_id: null,
        archive_id: null,
        project_name: null,
        archive_name: null,
        children: [],
      },
    ],
  },
  {
    id: 3,
    name: 'Art Projects',
    parent_id: null,
    file_count: 2,
    project_id: 1,
    archive_id: null,
    project_name: 'My Art Project',
    archive_name: null,
    children: [],
  },
];

const mockFiles = [
  {
    id: 1,
    filename: 'benchy.gcode.3mf',
    file_path: '/library/benchy.gcode.3mf',
    file_size: 1048576,
    file_type: 'gcode.3mf',
    folder_id: null,
    thumbnail_path: '/thumbnails/1.png',
    print_name: 'Benchy',
    print_time_seconds: 3600,
    print_count: 5,
    duplicate_count: 0,
    created_at: '2024-01-01T00:00:00Z',
    // #2680: real on-disk mtime in a distinctive year so the display test can
    // prove fs_modified_at is preferred over created_at (2024).
    fs_modified_at: '2030-06-15T12:00:00Z',
  },
  {
    id: 2,
    filename: 'bracket.stl',
    file_path: '/library/bracket.stl',
    file_size: 524288,
    file_type: 'stl',
    folder_id: null,
    thumbnail_path: null,
    print_name: null,
    print_time_seconds: null,
    print_count: 0,
    duplicate_count: 2,
    created_at: '2024-01-02T00:00:00Z',
  },
  {
    id: 3,
    filename: 'cube.gcode.3mf',
    file_path: '/library/cube.gcode.3mf',
    file_size: 2048576,
    file_type: '3mf',
    folder_id: null,
    thumbnail_path: '/thumbnails/3.png',
    print_name: 'Cube',
    print_time_seconds: 1800,
    print_count: 2,
    duplicate_count: 0,
    created_at: '2024-01-03T00:00:00Z',
  },
];

const mockStats = {
  total_files: 10,
  total_folders: 3,
  total_size_bytes: 104857600,
  disk_free_bytes: 10737418240,
  disk_total_bytes: 107374182400,
};

describe('FileManagerPage', () => {
  beforeEach(() => {
    // Clear localStorage to ensure consistent view mode
    localStorage.clear();

    server.use(
      http.get('/api/v1/library/folders', () => {
        return HttpResponse.json(mockFolders);
      }),
      http.get('/api/v1/library/files', () => {
        return HttpResponse.json(mockFiles);
      }),
      http.get('/api/v1/library/stats', () => {
        return HttpResponse.json(mockStats);
      }),
      http.get('/api/v1/settings/ui-flags', () => {
        return HttpResponse.json({
          check_updates: false,
          check_printer_firmware: false,
          library_disk_warning_gb: 5,
        });
      }),
      http.post('/api/v1/library/folders', async ({ request }) => {
        const body = await request.json() as { name: string };
        return HttpResponse.json({ id: 4, name: body.name, parent_id: null, children: [] });
      }),
      http.delete('/api/v1/library/folders/:id', () => {
        return HttpResponse.json({ success: true });
      }),
      http.delete('/api/v1/library/files/:id', () => {
        return HttpResponse.json({ success: true });
      }),
      http.post('/api/v1/library/files/move', () => {
        return HttpResponse.json({ success: true });
      }),
      http.post('/api/v1/library/files/add-to-queue', () => {
        return HttpResponse.json({ added: [{ file_id: 1, queue_id: 1 }], errors: [] });
      }),
      http.get('/api/v1/projects/', () => {
        return HttpResponse.json([{ id: 1, name: 'Test Project', color: '#00ae42' }]);
      }),
      http.get('/api/v1/archives/', () => {
        return HttpResponse.json([{ id: 1, print_name: 'Test Archive', filename: 'test.3mf' }]);
      })
    );
  });

  describe('rendering', () => {
    it('wraps the action buttons and preserves the filename width in list view', async () => {
      render(<FileManagerPage />);
      expect((await screen.findByRole('button', { name: 'Upload' })).parentElement).toHaveClass('flex-wrap');
      await userEvent.click(screen.getByTitle('List view'));
      const row = (await screen.findByText('Benchy')).closest('[data-library-file-id]');
      expect(row?.className).toContain('minmax(240px,1fr)');
      expect(row?.className).toContain('minmax(96px,200px)');
    });

    it('offers a copy-count combine flow for a selected STL', async () => {
      render(<FileManagerPage />);
      await userEvent.click(await screen.findByText('bracket.stl'));
      await userEvent.click(await screen.findByTitle('Combine the selected STLs into one 3MF so they can be sliced on a single plate'));
      expect(await screen.findByLabelText('Copies of bracket.stl')).toHaveValue(1);
    });
    it('opens editable file details from the listing', async () => {
      server.use(http.get('/api/v1/library/files/1', () => HttpResponse.json({
        ...mockFiles[0], notes: 'Use textured plate', external_url: 'https://example.org/design', photos: [],
      })));
      render(<FileManagerPage />);
      await userEvent.click(await screen.findByRole('button', { name: 'Actions: Benchy' }));
      await userEvent.click((await screen.findAllByTitle('File details'))[0]);
      expect(await screen.findByDisplayValue('Use textured plate')).toBeInTheDocument();
      expect(screen.getByDisplayValue('https://example.org/design')).toBeInTheDocument();
    });
    it('renders the page title', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('File Manager')).toBeInTheDocument();
      });
    });

    it('renders the page description', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Organize and manage your print files')).toBeInTheDocument();
      });
    });

    it('shows New Folder button', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('New Folder')).toBeInTheDocument();
      });
    });

    it('shows Upload button', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Upload')).toBeInTheDocument();
      });
    });
  });

  describe('stats display', () => {
    it('shows file count', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Files:')).toBeInTheDocument();
        expect(screen.getByText('10')).toBeInTheDocument();
      });
    });

    it('shows folder count', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Folders:')).toBeInTheDocument();
        // Folder count appears multiple places, just verify the label is present
        const foldersLabel = screen.getByText('Folders:');
        expect(foldersLabel.nextElementSibling?.textContent).toBe('3');
      });
    });

    it('shows total size', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Size:')).toBeInTheDocument();
        expect(screen.getByText('100.0 MB')).toBeInTheDocument();
      });
    });

    it('shows free space', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Free:')).toBeInTheDocument();
      });
    });
  });

  describe('folder sidebar', () => {
    it('moves a folder through the action menu and offers managed destinations only', async () => {
      const moves = vi.fn();
      server.use(
        http.get('/api/v1/library/folders', () => HttpResponse.json([
          ...mockFolders,
          { id: 4, name: 'External storage', is_external: true, parent_id: null, children: [] },
        ])),
        http.put('/api/v1/library/folders/:id', async ({ params, request }) => {
          moves(Number(params.id), await request.json());
          return HttpResponse.json({ id: Number(params.id), parent_id: 3 });
        }),
      );
      render(<FileManagerPage />);
      await userEvent.click(await screen.findByRole('button', { name: 'Actions: Functional Parts' }));
      await userEvent.click(screen.getByRole('menuitem', { name: 'Move folder' }));
      const dialog = await screen.findByRole('dialog', { name: 'Move “Functional Parts”' });
      await userEvent.click(within(dialog).getByRole('combobox', { name: 'Destination folder' }));
      expect(within(dialog).queryByRole('option', { name: 'Brackets' })).not.toBeInTheDocument();
      expect(within(dialog).queryByRole('option', { name: 'External storage' })).not.toBeInTheDocument();
      await userEvent.click(await screen.findByRole('option', { name: 'Art Projects' }));
      await userEvent.click(within(dialog).getByRole('button', { name: 'Move folder' }));
      await waitFor(() => expect(moves).toHaveBeenCalledWith(1, { parent_id: 3 }));
    });

    it('drops a managed subfolder on All Files to move it to the root', async () => {
      const moves = vi.fn();
      server.use(http.put('/api/v1/library/folders/:id', async ({ params, request }) => {
        moves(Number(params.id), await request.json());
        return HttpResponse.json({ id: Number(params.id), parent_id: null });
      }));
      render(<FileManagerPage />);
      const child = await screen.findByText('Brackets');
      const row = child.closest('[draggable="true"]');
      expect(row).not.toBeNull();
      const payload = new Map<string, string>();
      const dataTransfer = {
        get types() { return [...payload.keys()]; },
        setData: (type: string, value: string) => payload.set(type, value),
        getData: (type: string) => payload.get(type) ?? '',
      };
      fireEvent.dragStart(row!, { dataTransfer });
      const root = screen.getByText('All Files');
      fireEvent.dragOver(root, { dataTransfer });
      fireEvent.drop(root, { dataTransfer });
      await waitFor(() => expect(moves).toHaveBeenCalledWith(2, { parent_id: 0 }));
    });

    it('shows All Files option', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('All Files')).toBeInTheDocument();
      });
    });

    it('shows folder tree', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Functional Parts')).toBeInTheDocument();
        expect(screen.getByText('Art Projects')).toBeInTheDocument();
      });
    });

    it('shows nested folders', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Brackets')).toBeInTheDocument();
      });
    });

    it('shows linked folder indicator', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        // Art Projects has a project_id
        expect(screen.getByText('Art Projects')).toBeInTheDocument();
      });
    });
  });

  describe('file display', () => {
    it('renders a bounded page in both modes while keeping selection and filtering across all files', async () => {
      const fixture = Array.from({ length: 205 }, (_, i) => ({
        ...mockFiles[1], id: i + 1, filename: `part-${String(i + 1).padStart(3, '0')}.stl`,
      }));
      server.use(http.get('/api/v1/library/files', () => HttpResponse.json(fixture)));
      const { container } = render(<FileManagerPage />);
      const rows = () => container.querySelectorAll('[data-library-file-id]');
      await screen.findByText('part-001.stl');
      expect(rows()).toHaveLength(200);
      expect(screen.queryByText('part-205.stl')).not.toBeInTheDocument();

      fireEvent.click(screen.getByText('Select All'));
      expect(screen.getByText(/205 selected/)).toBeInTheDocument();
      fireEvent.click(screen.getByTitle('List view'));
      expect(rows()).toHaveLength(200);
      fireEvent.click(screen.getByText('Show more', { selector: 'button' }));
      expect(rows()).toHaveLength(205);

      fireEvent.change(screen.getByPlaceholderText('Search files...'), { target: { value: 'part-205' } });
      expect(rows()).toHaveLength(1);
      expect(screen.getByText('part-205.stl')).toBeInTheDocument();
    });

    it('reveals a deep-linked file outside the initial page', async () => {
      const files = Array.from({ length: 205 }, (_, i) => ({
        ...mockFiles[1], id: i + 1, filename: `part-${String(i + 1).padStart(3, '0')}.stl`,
      }));
      server.use(
        http.get('/api/v1/library/files', () => HttpResponse.json(files)),
        http.get('/api/v1/library/files/205', () => HttpResponse.json(files[204])),
      );
      window.history.pushState({}, '', '/files?highlight=205');
      try {
        const { container } = render(<FileManagerPage />);
        const row = () => container.querySelector('[data-library-file-id="205"]');
        await waitFor(() => expect(row()).toHaveAttribute('data-highlighted', 'true'));
      } finally {
        window.history.replaceState({}, '', '/');
      }
    });

    it('collapses visible versions in grid and list and exposes only returned files', async () => {
      server.use(http.get('/api/v1/library/files', () => HttpResponse.json(mockFiles.map(file =>
        file.id === 1 || file.id === 3 ? { ...file, variant_group_id: 7, variant_count: 3 } : file
      ))));
      const { container } = render(<FileManagerPage />);
      const rows = () => container.querySelectorAll('[data-library-file-id]');
      const versions = await screen.findByRole('button', { name: /2 versions/ });
      expect(versions).toHaveAttribute('aria-expanded', 'false');
      expect(rows()).toHaveLength(2);
      fireEvent.click(versions);
      expect(versions).toHaveAttribute('aria-expanded', 'true');
      expect(rows()).toHaveLength(3);
      expect(screen.getByText('Benchy')).toBeInTheDocument();
      expect(screen.getByText('Cube')).toBeInTheDocument();

      fireEvent.click(screen.getByTitle('List view'));
      expect(rows()).toHaveLength(3);
      fireEvent.click(screen.getByRole('button', { name: /2 versions/ }));
      expect(rows()).toHaveLength(2);
    });

    it('opens and highlights a linked file in its current folder', async () => {
      const fetchedFolders: string[] = [];
      const linked = { ...mockFiles[0], id: 92, folder_id: 2, filename: 'linked.gcode.3mf', print_name: 'Linked print' };
      server.use(
        http.get('/api/v1/library/files/92', () => HttpResponse.json(linked)),
        http.get('/api/v1/library/files', ({ request }) => {
          const folder = new URL(request.url).searchParams.get('folder_id') ?? '';
          fetchedFolders.push(folder);
          return HttpResponse.json(folder === '2' ? [linked] : []);
        }),
      );
      window.history.pushState({}, '', '/files?highlight=92');
      try {
        render(<FileManagerPage />);
        const file = await screen.findByText('Linked print');
        await waitFor(() => expect(file.closest('[data-library-file-id="92"]')).toHaveAttribute('data-highlighted', 'true'));
        expect(fetchedFolders).toContain('2');
      } finally {
        window.history.replaceState({}, '', '/');
      }
    });

    it('shows files in grid', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Benchy')).toBeInTheDocument();
      });
    });

    it('shows file type badges', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        // File type badges show uppercase type
        expect(screen.getAllByText('3MF').length).toBeGreaterThan(0);
        expect(screen.getAllByText('STL').length).toBeGreaterThan(0);
      });
    });

    it('shows print count', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Printed 5x')).toBeInTheDocument();
      });
    });

    it('shows duplicate badge', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        // Duplicate badge shows count, there may be multiple "2"s on the page
        // so we check that at least one element with "2" exists
        const elements = screen.getAllByText('2');
        expect(elements.length).toBeGreaterThan(0);
      });
    });
  });

  describe('view modes', () => {
    it('has grid view button', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByTitle('Grid view')).toBeInTheDocument();
      });
    });

    it('has list view button', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByTitle('List view')).toBeInTheDocument();
      });
    });

    it('can switch to list view', async () => {
      const user = userEvent.setup();
      render(<FileManagerPage />);

      // Wait for files to load first
      await waitFor(() => {
        expect(screen.getByText('Benchy')).toBeInTheDocument();
      });

      // Both view mode buttons should be present and clickable
      const gridButton = screen.getByTitle('Grid view');
      const listButton = screen.getByTitle('List view');

      expect(gridButton).toBeInTheDocument();
      expect(listButton).toBeInTheDocument();

      // Click list view button - verify no errors occur
      await user.click(listButton);

      // Clicking grid button should also work
      await user.click(gridButton);

      // Verify files are still displayed after toggling
      expect(screen.getByText('Benchy')).toBeInTheDocument();
    });
  });

  describe('search and filter', () => {
    it('has search input', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByPlaceholderText('Search files...')).toBeInTheDocument();
      });
    });

    it('has type filter', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('All types')).toBeInTheDocument();
      });
    });

    it('has sort options', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        // Sort dropdown should show Name as default option (persisted to localStorage)
        expect(screen.getAllByRole('combobox').some(
          (combobox) => combobox.textContent?.includes('Name'),
        )).toBe(true);
      });
    });
  });

  describe('selection', () => {
    it('shows select all button', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Select All')).toBeInTheDocument();
      });
    });

    it('can select files', async () => {
      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Benchy')).toBeInTheDocument();
      });

      // Click on the file card to select it
      const fileCard = screen.getByText('Benchy').closest('div[class*="cursor-pointer"]');
      if (fileCard) {
        await user.click(fileCard);
      }

      await waitFor(() => {
        expect(screen.getByText('1 selected')).toBeInTheDocument();
      });
    });

    it('shows bulk actions when files selected', async () => {
      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Select All')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Select All'));

      await waitFor(() => {
        expect(screen.getByText('Move')).toBeInTheDocument();
        expect(screen.getByText('Delete')).toBeInTheDocument();
      });
    });
  });

  describe('new folder modal', () => {
    it('opens new folder modal', async () => {
      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('New Folder')).toBeInTheDocument();
      });

      await user.click(screen.getByText('New Folder'));

      await waitFor(() => {
        expect(screen.getByText('Folder Name')).toBeInTheDocument();
        expect(screen.getByPlaceholderText('e.g., Functional Parts')).toBeInTheDocument();
      });
    });

    it('can create a folder', async () => {
      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('New Folder')).toBeInTheDocument();
      });

      await user.click(screen.getByText('New Folder'));

      await waitFor(() => {
        expect(screen.getByPlaceholderText('e.g., Functional Parts')).toBeInTheDocument();
      });

      const input = screen.getByPlaceholderText('e.g., Functional Parts');
      await user.type(input, 'My New Folder');

      const createButton = screen.getByRole('button', { name: 'Create' });
      await user.click(createButton);

      // Modal should close after creation
      await waitFor(() => {
        expect(screen.queryByText('Folder Name')).not.toBeInTheDocument();
      });
    });
  });

  describe('empty state', () => {
    it('shows empty state when no files', async () => {
      server.use(
        http.get('/api/v1/library/files', () => {
          return HttpResponse.json([]);
        })
      );

      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('No files yet')).toBeInTheDocument();
        expect(screen.getByText('Upload Files')).toBeInTheDocument();
      });
    });
  });

  describe('bulk-action print button', () => {
    // PR #1625 consolidated print actions: the old single-file-selected
    // "Schedule" button now opens the unified PrintModal (which carries
    // schedule options inside). The bulk-action toolbar shows a single
    // "Print" button only when exactly one sliced file is selected, and
    // hides it for multi-selection. The button is targeted by its accessible
    // name ("Print") + role to disambiguate from the file-card dropdown's
    // own Print entry, which stays collapsed unless its kebab is opened.
    it('shows a Print button in the bulk toolbar when one sliced file is selected', async () => {
      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Benchy')).toBeInTheDocument();
      });

      // Select a sliced file (benchy.gcode.3mf) by clicking on its card
      const fileCard = screen.getByText('Benchy').closest('div[class*="cursor-pointer"]');
      if (fileCard) {
        await user.click(fileCard);
      }

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /^Print$/ })).toBeInTheDocument();
      });
    });

    it('uses the detected file type for a sliced 3MF with a plain filename', async () => {
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/library/files', () => {
          return HttpResponse.json([
            {
              ...mockFiles[0],
              id: 132,
              filename: 'Labyrinth - Plate 3.3mf',
              file_type: 'gcode.3mf',
              print_name: null,
            },
          ]);
        })
      );

      render(<FileManagerPage />);

      const fileName = await screen.findByText('Labyrinth - Plate 3.3mf');
      const fileCard = fileName.closest('div[class*="cursor-pointer"]');
      expect(fileCard).not.toBeNull();
      await user.click(fileCard!);

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /^Print$/ })).toBeInTheDocument();
      });
    });

    it('hides the bulk Print button when multiple sliced files are selected', async () => {
      server.use(http.get('/api/v1/library/files', () => HttpResponse.json(
        mockFiles.map(file => file.id === 3 ? { ...file, file_type: 'gcode.3mf' } : file),
      )));
      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Select All')).toBeInTheDocument();
      });

      // Select all files
      await user.click(screen.getByText('Select All'));

      await waitFor(() => {
        expect(screen.queryByRole('button', { name: /^Print$/ })).not.toBeInTheDocument();
      });
    });

    // #3462: an explicit multi-selection may mean several jobs, so the dialog
    // offers the choice; a version group is by definition alternatives.
    describe('printing several sliced files', () => {
    const filesForRequest = (request: Request) => mockFiles.filter(file => {
      const folder = new URL(request.url).searchParams.get('folder_id');
      return !folder || file.folder_id === Number(folder);
    }).map(file => file.id === 3 || file.id === 1 ? {
      ...file, file_type: 'gcode.3mf', sliced_for_model: file.id === 1 ? 'X1C' : 'P1S',
    } : file);
    beforeEach(() => {
      server.use(http.get('/api/v1/library/files', ({ request }) => HttpResponse.json(filesForRequest(request))));
    });
    it('lets a multi-selection become alternatives or separate jobs (#3462)', async () => {
      const user = userEvent.setup();
      render(<FileManagerPage />);
      await waitFor(() => expect(screen.getByText('Benchy')).toBeInTheDocument());

      await user.click(screen.getByText('Benchy').closest('[data-library-file-id]') as HTMLElement);
      await user.click(screen.getByText('Cube').closest('[data-library-file-id]') as HTMLElement);

      await user.click(await screen.findByRole('button', { name: 'Print (2 files)' }));

      const group = await screen.findByRole('radiogroup', { name: 'What the selected files become' });
      expect(within(group).getByRole('radio', { name: /Alternatives/ })).toBeInTheDocument();
      expect(within(group).getByRole('radio', { name: /Separate jobs/ })).toBeInTheDocument();
    });

    // #3471 review: a run closed after a refusal must not queue the files that
    // went through a second time when Print is pressed again.
    it('drops the queued files from the selection when a partly queued run is closed', async () => {
      const posted: Array<Record<string, unknown>> = [];
      server.use(
        http.get('/api/v1/library/files/:id/plates', ({ params }) =>
          HttpResponse.json({ file_id: Number(params.id), filename: 'x', plates: [], is_multi_plate: false })
        ),
        http.post('/api/v1/queue/', async ({ request }) => {
          const body = (await request.json()) as Record<string, unknown>;
          posted.push(body);
          return posted.length === 2
            ? HttpResponse.json({ detail: 'refused' }, { status: 400 })
            : HttpResponse.json({ id: posted.length, status: 'pending' });
        })
      );
      const user = userEvent.setup();
      render(<FileManagerPage />);
      await waitFor(() => expect(screen.getByText('Benchy')).toBeInTheDocument());

      await user.click(screen.getByText('Benchy').closest('[data-library-file-id]') as HTMLElement);
      await user.click(screen.getByText('Cube').closest('[data-library-file-id]') as HTMLElement);
      await user.click(await screen.findByRole('button', { name: 'Print (2 files)' }));
      await user.click(await screen.findByRole('radio', { name: /Separate jobs/ }));
      await screen.findByText('Test Printer');
      // The dialog's Print; with one file selected the toolbar has one too.
      const print = () => screen.getAllByRole('button', { name: /^Print$/ }).at(-1) as HTMLElement;
      await waitFor(() => expect(print()).toBeEnabled());
      await user.click(print());
      await screen.findByText(/Not queued: cube\.gcode\.3mf/);
      expect(posted.map((b) => b.library_file_id)).toEqual([1, 3]);

      await user.click(screen.getByRole('button', { name: 'Cancel' }));
      await waitFor(() =>
        expect(screen.queryByRole('radiogroup', { name: 'What the selected files become' })).not.toBeInTheDocument()
      );

      // Only cube is still selected, and its dialog is the rest of that run.
      const toolbar = () => screen.getByText(/\d selected/).closest('div') as HTMLElement;
      expect(within(toolbar()).getByText('1 selected')).toBeInTheDocument();
      await user.click(within(toolbar()).getByRole('button', { name: /^Print$/ }));
      await screen.findByText('Test Printer');
      await waitFor(() => expect(print()).toBeEnabled());
      await user.click(print());

      await waitFor(() => expect(posted).toHaveLength(3));
      expect(posted[2]).toMatchObject({ library_file_id: 3, printer_id: 1 });
    });

    // #3471 review: with the rest of a run selected, Print on another file's
    // card shows that selection too, so it has to be the run's rest as well:
    // a new run would queue again what a printer already has, and lose the
    // printer, options and ASAP positions the run was submitted with.
    it("resumes a partly queued run from another file's card Print", async () => {
      const extra = [
        { ...mockFiles[2], id: 5, filename: 'gear.gcode.3mf', file_path: '/library/gear.gcode.3mf', print_name: 'Gear' },
        { ...mockFiles[2], id: 6, filename: 'nut.gcode.3mf', file_path: '/library/nut.gcode.3mf', print_name: 'Nut' },
      ];
      const posted: Array<Record<string, unknown>> = [];
      server.use(
        http.get('/api/v1/library/files', ({ request }) =>
          HttpResponse.json(
            new URL(request.url).searchParams.get('folder_id') ? filesForRequest(request) : [...filesForRequest(request), ...extra.map(file => ({ ...file, file_type: 'gcode.3mf', sliced_for_model: 'P1S' }))]
          )
        ),
        http.get('/api/v1/library/files/:id/plates', ({ params }) =>
          HttpResponse.json({ file_id: Number(params.id), filename: 'x', plates: [], is_multi_plate: false })
        ),
        http.post('/api/v1/queue/', async ({ request }) => {
          const body = (await request.json()) as Record<string, unknown>;
          posted.push(body);
          return posted.length === 2
            ? HttpResponse.json({ detail: 'refused' }, { status: 400 })
            : HttpResponse.json({ id: 100 + posted.length, status: 'pending' });
        })
      );
      const user = userEvent.setup();
      render(<FileManagerPage />);
      await waitFor(() => expect(screen.getByText('Nut')).toBeInTheDocument());
      const card = (name: string) => screen.getByText(name).closest('[data-library-file-id]') as HTMLElement;

      for (const name of ['Benchy', 'Cube', 'Gear']) await user.click(card(name));
      await user.click(await screen.findByRole('button', { name: 'Print (3 files)' }));
      await user.click(await screen.findByRole('radio', { name: /Separate jobs/ }));
      // Gear before Cube: the queue order the run keeps.
      await user.click((await screen.findAllByRole('button', { name: 'Move up' }))[2]);
      await screen.findByText('Test Printer');
      const print = () => screen.getAllByRole('button', { name: /^Print$/ }).at(-1) as HTMLElement;
      await waitFor(() => expect(print()).toBeEnabled());
      await user.click(print());
      await screen.findByText(/Not queued: gear\.gcode\.3mf/);
      await user.click(screen.getByRole('button', { name: 'Cancel' }));
      await waitFor(() =>
        expect(screen.queryByRole('radiogroup', { name: 'What the selected files become' })).not.toBeInTheDocument()
      );

      // Cube and Gear are still selected; Print from Nut's card menu.
      const menuButtons = within(card('Nut')).getAllByRole('button');
      await user.click(menuButtons[menuButtons.length - 1]);
      await user.click(await screen.findByRole('menuitem', { name: 'Print' }));

      // The run's rest: no new choice of mode, and the run's printer is still
      // picked, so Print goes straight on with the two files left.
      await screen.findByText('gear.gcode.3mf');
      expect(screen.queryByRole('radiogroup', { name: 'What the selected files become' })).not.toBeInTheDocument();
      await waitFor(() => expect(print()).toBeEnabled());
      await user.click(print());

      await waitFor(() => expect(posted).toHaveLength(4));
      // In the run's order, not the order the files were ticked in.
      expect(posted.slice(2).map((b) => [b.library_file_id, b.printer_id])).toEqual([
        [5, 1],
        [3, 1],
      ]);
    });

    it('shows a version group as alternatives only, without the choice (#3462)', async () => {
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/library/files', ({ request }) =>
          HttpResponse.json(
            filesForRequest(request).map((f: { id: number }) =>
              f.id === 1 || f.id === 3 ? { ...f, variant_group_id: 7 } : f
            )
          )
        ),
        http.get('/api/v1/library/variant-groups/7', () =>
          HttpResponse.json({
            id: 7,
            name: 'Benchy',
            members: [
              { library_file_id: 1, filename: 'benchy.gcode.3mf', target_model: 'X1C', position: 0 },
              { library_file_id: 3, filename: 'cube.gcode.3mf', target_model: 'P1S', position: 1 },
            ],
          })
        )
      );
      render(<FileManagerPage />);
      const versions = await screen.findByRole('button', { name: /2 versions/ });
      await user.click(versions);
      await user.click(screen.getByText('Benchy').closest('[data-library-file-id]') as HTMLElement);
      await user.click(await screen.findByRole('button', { name: /^Print$/ }));

      // The dialog is the multi-file one (the archive name lists both files) ...
      expect(await screen.findByText(/benchy\.gcode\.3mf \+1 more/)).toBeInTheDocument();
      // ... but a group has no "separate jobs" choice.
      expect(screen.queryByRole('radiogroup', { name: 'What the selected files become' })).not.toBeInTheDocument();
    });
    });
  });

  describe('STL thumbnail generation', () => {
    it('shows Generate Thumbnails button', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Generate Thumbnails')).toBeInTheDocument();
      });
    });

    it('Generate Thumbnails button has correct title', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        const button = screen.getByTitle('Generate thumbnails for STL and PDF files missing them');
        expect(button).toBeInTheDocument();
      });
    });

    it('can click Generate Thumbnails button', async () => {
      const user = userEvent.setup();

      server.use(
        http.post('/api/v1/library/generate-stl-thumbnails', () => {
          return HttpResponse.json({
            processed: 1,
            succeeded: 1,
            failed: 0,
            results: [{ file_id: 2, success: true }],
          });
        })
      );

      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Generate Thumbnails')).toBeInTheDocument();
      });

      const button = screen.getByText('Generate Thumbnails');
      await user.click(button);

      // Button should work without error
      await waitFor(() => {
        expect(screen.getByText('Generate Thumbnails')).toBeInTheDocument();
      });
    });

    it('shows STL file without thumbnail in file list', async () => {
      render(<FileManagerPage />);

      await waitFor(() => {
        // bracket.stl has no thumbnail_path
        expect(screen.getByText('bracket.stl')).toBeInTheDocument();
        expect(screen.getAllByText('STL').length).toBeGreaterThan(0);
      });
    });
  });

  describe('upload modal (FileUploadModal)', () => {
    it('opens upload modal when Upload button is clicked', async () => {
      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Upload')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Upload'));

      await waitFor(() => {
        expect(screen.getByText('Upload Files')).toBeInTheDocument();
        expect(screen.getByText(/Drag & drop/)).toBeInTheDocument();
      });
    });

    it('closes upload modal when Cancel is clicked', async () => {
      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Upload')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Upload'));

      await waitFor(() => {
        expect(screen.getByText('Upload Files')).toBeInTheDocument();
      });

      await user.click(screen.getByRole('button', { name: 'Cancel' }));

      await waitFor(() => {
        expect(screen.queryByText('Upload Files')).not.toBeInTheDocument();
      });
    });

    it('shows 3MF extraction info when 3MF file is added', async () => {
      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Upload')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Upload'));

      await waitFor(() => {
        expect(screen.getByText('Upload Files')).toBeInTheDocument();
      });

      const threemfFile = new File(['content'], 'model.gcode.3mf', { type: 'application/octet-stream' });
      const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
      expect(fileInput).toBeInTheDocument();

      await user.upload(fileInput, threemfFile);

      await waitFor(() => {
        expect(screen.getByText('3MF files detected')).toBeInTheDocument();
        expect(screen.getByText(/Printer model.*will be automatically extracted/i)).toBeInTheDocument();
      });
    });

    it('shows STL thumbnail option when STL file is added', async () => {
      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Upload')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Upload'));

      await waitFor(() => {
        expect(screen.getByText('Upload Files')).toBeInTheDocument();
      });

      const stlFile = new File(['solid test'], 'model.stl', { type: 'application/sla' });
      const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
      expect(fileInput).toBeInTheDocument();

      await user.upload(fileInput, stlFile);

      await waitFor(() => {
        expect(screen.getByText('STL thumbnail generation')).toBeInTheDocument();
        expect(screen.getByText(/Thumbnails can be generated/i)).toBeInTheDocument();
      });
    });

    it('shows ZIP options when ZIP file is added', async () => {
      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Upload')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Upload'));

      await waitFor(() => {
        expect(screen.getByText('Upload Files')).toBeInTheDocument();
      });

      const zipFile = new File(['pk'], 'models.zip', { type: 'application/zip' });
      const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
      await user.upload(fileInput, zipFile);

      await waitFor(() => {
        expect(screen.getByText('ZIP files detected')).toBeInTheDocument();
        expect(screen.getByText(/Preserve folder structure/)).toBeInTheDocument();
      });
    });

    it('can add a file via the file input', async () => {
      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Upload')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Upload'));

      await waitFor(() => {
        expect(screen.getByText('Upload Files')).toBeInTheDocument();
      });

      const file = new File(['content'], 'model.3mf', { type: 'application/octet-stream' });
      const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
      await user.upload(fileInput, file);

      await waitFor(() => {
        expect(screen.getByText('model.3mf')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Upload \(1\)/i })).toBeInTheDocument();
      });
    });

    it('uploads file and refreshes file list', async () => {
      server.use(
        http.post('/api/v1/library/files', () => {
          return HttpResponse.json({
            id: 10,
            filename: 'uploaded.3mf',
            file_type: '3mf',
            file_size: 1024,
            thumbnail_path: null,
            duplicate_of: null,
            metadata: null,
          });
        })
      );

      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Upload')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Upload'));

      await waitFor(() => {
        expect(screen.getByText('Upload Files')).toBeInTheDocument();
      });

      const file = new File(['content'], 'uploaded.3mf', { type: 'application/octet-stream' });
      const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
      await user.upload(fileInput, file);

      const uploadButton = screen.getByRole('button', { name: /Upload \(1\)/i });
      await user.click(uploadButton);

      // Modal should auto-close after upload completes
      await waitFor(() => {
        expect(screen.queryByText('Upload Files')).not.toBeInTheDocument();
      });
    });
  });

  describe('authentication-based UI changes', () => {
    it('hides "Uploaded By" column and user filter when auth is disabled', async () => {
      // Mock auth disabled (default)
      server.use(
        http.get('*/api/v1/auth/status', () => {
          return HttpResponse.json({
            auth_enabled: false,
            requires_setup: false,
          });
        }),
        http.get('/api/v1/library/files', () => {
          return HttpResponse.json([
            {
              id: 1,
              filename: 'test.3mf',
              file_path: '/library/test.3mf',
              file_size: 1048576,
              file_type: '3mf',
              folder_id: null,
              thumbnail_path: null,
              print_name: 'Test File',
              print_time_seconds: 3600,
              print_count: 0,
              duplicate_count: 0,
              created_at: '2024-01-01T00:00:00Z',
              created_by_username: 'testuser',
            },
          ]);
        })
      );

      render(<FileManagerPage />);

      // Switch to list view to see the column headers
      await waitFor(() => {
        expect(screen.getByText('Test File')).toBeInTheDocument();
      });

      const user = userEvent.setup();
      const listViewButton = screen.getByRole('button', { name: /list/i });
      await user.click(listViewButton);

      // "Uploaded By" column header should not be present
      await waitFor(() => {
        expect(screen.queryByText('Uploaded By')).not.toBeInTheDocument();
      });

      // User filter dropdown should not be present
      expect(screen.queryByPlaceholderText('Filter by user')).not.toBeInTheDocument();
    });

    it('shows "Uploaded By" column and user filter when auth is enabled', async () => {
      // Mock auth enabled
      server.use(
        http.get('*/api/v1/auth/status', () => {
          return HttpResponse.json({
            auth_enabled: true,
            requires_setup: false,
          });
        }),
        http.get('/api/v1/library/files', () => {
          return HttpResponse.json([
            {
              id: 1,
              filename: 'test.3mf',
              file_path: '/library/test.3mf',
              file_size: 1048576,
              file_type: '3mf',
              folder_id: null,
              thumbnail_path: null,
              print_name: 'Test File',
              print_time_seconds: 3600,
              print_count: 0,
              duplicate_count: 0,
              created_at: '2024-01-01T00:00:00Z',
              created_by_username: 'testuser',
            },
          ]);
        }),
        http.get('/api/v1/users/', () => {
          return HttpResponse.json([
            { id: 1, username: 'testuser' },
            { id: 2, username: 'admin' },
          ]);
        })
      );

      render(<FileManagerPage />);

      // Switch to list view to see the column headers
      await waitFor(() => {
        expect(screen.getByText('Test File')).toBeInTheDocument();
      });

      const user = userEvent.setup();
      const listViewButton = screen.getByRole('button', { name: /list/i });
      await user.click(listViewButton);

      // "Uploaded By" column header should be present
      await waitFor(() => {
        expect(screen.getByText('Uploaded By')).toBeInTheDocument();
      });

      // User filter dropdown should be present
      expect(screen.getByPlaceholderText('Filter by user')).toBeInTheDocument();

      // Username should be displayed in the column
      expect(screen.getByText('testuser')).toBeInTheDocument();
    });
  });

  describe('folder tree collapse preference (#996)', () => {
    // localStorage is globally mocked in setup.ts (returns undefined by default),
    // so we program each test's getItem return value explicitly.
    const getItemMock = localStorage.getItem as ReturnType<typeof vi.fn>;
    const setItemMock = localStorage.setItem as ReturnType<typeof vi.fn>;

    beforeEach(() => {
      getItemMock.mockReset();
      setItemMock.mockReset();
    });

    it('defaults to expanded (nested folders visible) when library-collapse-folders is unset', async () => {
      getItemMock.mockReturnValue(null);
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Functional Parts')).toBeInTheDocument();
      });
      expect(screen.getByText('Brackets')).toBeInTheDocument();
    });

    it('honors library-collapse-folders=true on load (nested folders hidden)', async () => {
      getItemMock.mockImplementation((key: string) =>
        key === 'library-collapse-folders' ? 'true' : null
      );
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Functional Parts')).toBeInTheDocument();
      });
      expect(screen.queryByText('Brackets')).not.toBeInTheDocument();
    });

    it('collapses nested folders and persists preference when Collapse is clicked', async () => {
      getItemMock.mockReturnValue(null);
      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Brackets')).toBeInTheDocument();
      });

      // The Collapse button sits next to Wrap in the sidebar header.
      // Its text content is "Collapse" (from fileManager.collapse).
      await user.click(screen.getByRole('button', { name: 'Collapse' }));

      await waitFor(() => {
        expect(screen.queryByText('Brackets')).not.toBeInTheDocument();
      });
      expect(setItemMock).toHaveBeenCalledWith('library-collapse-folders', 'true');
    });

    it('re-expands nested folders and persists preference when Collapse is toggled off', async () => {
      getItemMock.mockImplementation((key: string) =>
        key === 'library-collapse-folders' ? 'true' : null
      );
      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Functional Parts')).toBeInTheDocument();
      });
      expect(screen.queryByText('Brackets')).not.toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: 'Collapse' }));

      await waitFor(() => {
        expect(screen.getByText('Brackets')).toBeInTheDocument();
      });
      expect(setItemMock).toHaveBeenCalledWith('library-collapse-folders', 'false');
    });
  });

  describe('Internal / External top-level views (#1621)', () => {
    const externalMockFolders = [
      ...mockFolders,
      {
        id: 99,
        name: 'NAS Library',
        parent_id: null,
        file_count: 200,
        project_id: null,
        archive_id: null,
        project_name: null,
        archive_name: null,
        is_external: true,
        external_readonly: false,
        external_path: '/mnt/nas',
        children: [],
      },
    ];

    it('shows the External sidebar entry only when at least one external folder is linked', async () => {
      // Default mockFolders have no is_external entries → no External row.
      const { unmount } = render(<FileManagerPage />);
      await waitFor(() => {
        expect(screen.getByText('All Files')).toBeInTheDocument();
      });
      expect(screen.queryByText('External')).not.toBeInTheDocument();
      unmount();

      // With an external folder linked, the row appears.
      server.use(
        http.get('/api/v1/library/folders', () => HttpResponse.json(externalMockFolders)),
      );
      render(<FileManagerPage />);
      await waitFor(() => {
        expect(screen.getByText('External')).toBeInTheDocument();
      });
    });

    it('sends internal_only=true by default ("All Files" = managed storage only)', async () => {
      const scopes: string[] = [];
      server.use(
        http.get('/api/v1/library/folders', () => HttpResponse.json(externalMockFolders)),
        http.get('/api/v1/library/files', ({ request }) => {
          const url = new URL(request.url);
          scopes.push(
            url.searchParams.get('internal_only') === 'true'
              ? 'internal'
              : url.searchParams.get('external_only') === 'true'
                ? 'external'
                : 'all',
          );
          return HttpResponse.json(mockFiles);
        }),
      );

      render(<FileManagerPage />);
      await waitFor(() => {
        expect(scopes).toContain('internal');
      });
    });

    it('switches to external_only=true when the External sidebar entry is clicked', async () => {
      const scopes: string[] = [];
      server.use(
        http.get('/api/v1/library/folders', () => HttpResponse.json(externalMockFolders)),
        http.get('/api/v1/library/files', ({ request }) => {
          const url = new URL(request.url);
          scopes.push(
            url.searchParams.get('internal_only') === 'true'
              ? 'internal'
              : url.searchParams.get('external_only') === 'true'
                ? 'external'
                : 'all',
          );
          return HttpResponse.json([]);
        }),
      );

      const { default: userEvent } = await import('@testing-library/user-event');
      const user = userEvent.setup();
      render(<FileManagerPage />);
      await waitFor(() => expect(screen.getByText('External')).toBeInTheDocument());

      await user.click(screen.getByText('External'));

      await waitFor(() => {
        expect(scopes).toContain('external');
      });
    });
  });

  describe('"All Files" view (#1499)', () => {
    it('requests every file (include_root=false) so subfolder contents are visible', async () => {
      const rootFile = {
        id: 10,
        filename: 'root-file.3mf',
        file_path: '/library/root-file.3mf',
        file_size: 1024,
        file_type: '3mf',
        folder_id: null,
        thumbnail_path: null,
        print_name: 'Root File',
        print_time_seconds: 0,
        print_count: 0,
        duplicate_count: 0,
        created_at: '2024-01-01T00:00:00Z',
      };
      const nestedFile = {
        ...rootFile,
        id: 11,
        filename: 'nested-file.3mf',
        file_path: '/library/Functional Parts/nested-file.3mf',
        folder_id: 1,
        print_name: 'Nested File',
      };

      const includeRootValues: string[] = [];
      server.use(
        http.get('/api/v1/library/files', ({ request }) => {
          const url = new URL(request.url);
          const includeRoot = url.searchParams.get('include_root');
          includeRootValues.push(includeRoot ?? '');
          // Mirror the backend: include_root=false returns everything; true
          // returns only files with folder_id IS NULL.
          if (includeRoot === 'false') {
            return HttpResponse.json([rootFile, nestedFile]);
          }
          return HttpResponse.json([rootFile]);
        }),
      );

      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Root File')).toBeInTheDocument();
        expect(screen.getByText('Nested File')).toBeInTheDocument();
      });
      // Sanity-check: the buggy call would have sent include_root=true here.
      expect(includeRootValues).toContain('false');
    });
  });

  describe('last-modified date display (#2680)', () => {
    it('is hidden by default and revealed by the toolbar toggle', async () => {
      const user = userEvent.setup();
      render(<FileManagerPage />);

      await waitFor(() => {
        expect(screen.getByText('Benchy')).toBeInTheDocument();
      });

      // Hidden by default.
      expect(screen.queryByText(/2030/)).not.toBeInTheDocument();

      // Toggle on via the toolbar button.
      await user.click(screen.getByTitle('Show modified dates'));

      // benchy carries fs_modified_at in 2030, which must be preferred over its
      // created_at (2024) — proving the real on-disk mtime drives the display.
      await waitFor(() => {
        expect(screen.getByText(/2030/)).toBeInTheDocument();
      });

      // Toggling off hides it again.
      await user.click(screen.getByTitle('Hide modified dates'));
      await waitFor(() => {
        expect(screen.queryByText(/2030/)).not.toBeInTheDocument();
      });
    });
  });
});
