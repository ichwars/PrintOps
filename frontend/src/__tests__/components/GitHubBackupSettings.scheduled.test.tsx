/**
 * Tests for the Scheduled Local Backup UI in GitHubBackupSettings.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { render } from '../utils';
import { GitHubBackupSettings } from '../../components/GitHubBackupSettings';
import { http, HttpResponse } from 'msw';
import { server } from '../mocks/server';

const mockLocalBackupStatus = {
  enabled: true,
  schedule: 'daily',
  time: '03:00',
  retention: 5,
  path: '',
  default_path: '/data/backups',
  is_running: false,
  last_backup_at: null,
  last_status: null,
  last_message: null,
  next_run: '2026-04-13T03:00:00+00:00',
  timezone: 'Europe/Berlin',
};

const mockLocalBackups = [
  {
    filename: 'printops-backup-20260412-120000.zip',
    size: 52428800,
    created_at: '2026-04-12T12:00:00+00:00',
  },
];

describe('GitHubBackupSettings - Scheduled Backups', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    server.use(
      http.get('/api/v1/local-backup/status', () =>
        HttpResponse.json(mockLocalBackupStatus)
      ),
      http.get('/api/v1/local-backup/backups', () =>
        HttpResponse.json(mockLocalBackups)
      ),
      http.get('/api/v1/github-backup/config', () =>
        HttpResponse.json(null)
      ),
      http.get('/api/v1/github-backup/status', () =>
        HttpResponse.json({ configured: false, enabled: false, is_running: false, progress: null, last_backup_at: null, last_backup_status: null, next_scheduled_run: null })
      ),
      http.get('/api/v1/github-backup/logs', () =>
        HttpResponse.json([])
      ),
      http.get('/api/v1/cloud/status', () =>
        HttpResponse.json({ is_authenticated: false })
      ),
      http.get('/api/v1/printers', () =>
        HttpResponse.json([])
      ),
      http.put('/api/v1/settings/', () =>
        HttpResponse.json({})
      ),
    );
  });

  it('renders Scheduled Backups card title', async () => {
    render(<GitHubBackupSettings />);
    await waitFor(() => {
      expect(screen.getByText('Scheduled Backups')).toBeInTheDocument();
    });
  });

  it('shows frequency dropdown when enabled', async () => {
    render(<GitHubBackupSettings />);
    await waitFor(() => {
      expect(screen.getByText('Frequency')).toBeInTheDocument();
    });
  });

  it('shows retention input when enabled', async () => {
    render(<GitHubBackupSettings />);
    await waitFor(() => {
      expect(screen.getByText('Retention')).toBeInTheDocument();
    });
  });

  it('shows backup file list', async () => {
    render(<GitHubBackupSettings />);
    await waitFor(() => {
      expect(screen.getByText('printops-backup-20260412-120000.zip')).toBeInTheDocument();
    });
  });

  it.each([
    { status: 200, body: { success: false, message: 'Backup volume is read-only' }, error: 'Backup volume is read-only' },
    { status: 500, body: { detail: 'Could not reach backup volume' }, error: 'Could not reach backup volume' },
  ])('shows deletion failure to the user (HTTP $status)', async ({ status, body, error }) => {
    const filename = mockLocalBackups[0].filename;
    server.use(
      http.delete('/api/v1/local-backup/backups/:filename', () => HttpResponse.json(body, { status })),
    );

    render(<GitHubBackupSettings />);
    await screen.findByText(filename);
    fireEvent.click(screen.getByTitle('Delete'));
    const dialog = screen.getByRole('dialog', { name: 'Delete' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));

    expect(await screen.findByText(error)).toBeInTheDocument();
    expect(dialog).not.toBeInTheDocument();
    expect(screen.getByText(filename)).toBeInTheDocument();
  });

  it('saves the backup time on blur only, not on every keystroke', async () => {
    const putBodies: Array<Record<string, unknown>> = [];
    server.use(
      http.put('/api/v1/settings/', async ({ request }) => {
        putBodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({});
      })
    );

    render(<GitHubBackupSettings />);
    const input = await screen.findByLabelText('Time');

    fireEvent.change(input, { target: { value: '8' } });
    fireEvent.change(input, { target: { value: '8:0' } });
    fireEvent.change(input, { target: { value: '8:00 PM' } });
    expect(putBodies).toHaveLength(0);

    fireEvent.blur(input);
    await waitFor(() => expect(putBodies).toHaveLength(1));
    expect(putBodies[0]).toEqual({ local_backup_time: '8:00 PM' });

    // Blurring again without a change must not send another request.
    fireEvent.blur(input);
    expect(putBodies).toHaveLength(1);
  });

  it('shows the validation error and returns to the stored time', async () => {
    const putBodies: Array<Record<string, unknown>> = [];
    server.use(
      http.put('/api/v1/settings/', async ({ request }) => {
        putBodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ detail: 'Time must be in HH:MM format (e.g., 22:00)' }, { status: 422 });
      })
    );

    render(<GitHubBackupSettings />);
    const input = await screen.findByLabelText('Time');
    expect(input).toHaveValue('03:00');

    fireEvent.change(input, { target: { value: '25:00' } });
    fireEvent.blur(input);

    await waitFor(() => expect(putBodies).toHaveLength(1));
    expect(putBodies[0]).toEqual({ local_backup_time: '25:00' });
    expect(await screen.findByText('Time must be in HH:MM format (e.g., 22:00)')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByLabelText('Time')).toHaveValue('03:00'));
  });

  it('shows file size in MB', async () => {
    render(<GitHubBackupSettings />);
    await waitFor(() => {
      expect(screen.getByText(/50\.0 MB/)).toBeInTheDocument();
    });
  });

  it('shows Run Now button', async () => {
    render(<GitHubBackupSettings />);
    await waitFor(() => {
      expect(screen.getByText('Run Now')).toBeInTheDocument();
    });
  });

  it('shows default path when path is empty', async () => {
    render(<GitHubBackupSettings />);
    await waitFor(() => {
      expect(screen.getByText('/data/backups')).toBeInTheDocument();
    });
  });

  it('hides schedule controls when disabled', async () => {
    server.use(
      http.get('/api/v1/local-backup/status', () =>
        HttpResponse.json({ ...mockLocalBackupStatus, enabled: false })
      ),
    );
    render(<GitHubBackupSettings />);
    await waitFor(() => {
      expect(screen.getByText('Scheduled Backups')).toBeInTheDocument();
    });
    expect(screen.queryByText('Frequency')).not.toBeInTheDocument();
    expect(screen.queryByText('Run Now')).not.toBeInTheDocument();
  });

  it('hides time picker when hourly is selected', async () => {
    server.use(
      http.get('/api/v1/local-backup/status', () =>
        HttpResponse.json({ ...mockLocalBackupStatus, schedule: 'hourly' })
      ),
    );
    render(<GitHubBackupSettings />);
    await waitFor(() => {
      expect(screen.getByText('Frequency')).toBeInTheDocument();
    });
    expect(screen.queryByText('Time')).not.toBeInTheDocument();
  });
});
