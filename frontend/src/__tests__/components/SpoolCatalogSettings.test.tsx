import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '../utils';
import { SpoolCatalogSettings } from '../../components/SpoolCatalogSettings';

vi.mock('react-i18next', () => {
  const t = (key: string, fallback?: unknown) => typeof fallback === 'string' ? fallback : key;
  return { useTranslation: () => ({ t }) };
});

const mockShowToast = vi.fn();
vi.mock('../../contexts/ToastContext', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../contexts/ToastContext')>();
  return { ...actual, useToast: () => ({ showToast: mockShowToast }) };
});

vi.mock('../../api/client', () => ({
  getAuthSessionId: () => 0,
  subscribeAuthSession: () => () => {},
  api: {
    getUiFlags: async () => ({}),
    getSettings: vi.fn().mockResolvedValue({}),
    getSpoolCatalog: vi.fn().mockResolvedValue([]),
    updateCatalogEntry: vi.fn(),
    deleteCatalogEntry: vi.fn().mockResolvedValue(undefined),
  },
  ApiError: class ApiError extends Error {
    status: number;
    constructor(message: string, status: number) {
      super(message);
      this.status = status;
    }
  },
}));

import { api } from '../../api/client';

describe('SpoolCatalogSettings — local catalog UI', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getSpoolCatalog).mockResolvedValue([]);
  });

  it('shows local CRUD buttons regardless of Spoolman state', async () => {
    render(<SpoolCatalogSettings />);

    await waitFor(() => {
      expect(screen.getByText('common.add')).toBeTruthy();
    });

    expect(screen.getByText('common.export')).toBeTruthy();
    expect(screen.getByText('common.import')).toBeTruthy();
    expect(screen.getByText('common.reset')).toBeTruthy();
  });

  it('renders the local Spool Catalog header and column layout', async () => {
    render(<SpoolCatalogSettings />);

    await waitFor(() => {
      expect(screen.getByText('settings.catalog.spoolCatalog')).toBeTruthy();
    });

    expect(screen.getByText('common.name')).toBeTruthy();
    expect(screen.getByText('settings.catalog.weight')).toBeTruthy();
    expect(screen.getByText('settings.catalog.type')).toBeTruthy();

    // No Spoolman-only columns leak in
    expect(screen.queryByText('settings.catalog.material')).toBeNull();
    expect(screen.queryByText('settings.catalog.spoolWeight')).toBeNull();
    expect(screen.queryByText('settings.spoolmanFilamentCatalogTitle')).toBeNull();
  });
});

describe('SpoolCatalogSettings row focus', () => {
  it('restores focus on cancel and save, then selects the remaining row or Add after deletion', async () => {
    const user = userEvent.setup();
    const alpha = { id: 1, name: 'Alpha', weight: 150, is_default: false };
    const beta = { id: 2, name: 'Beta', weight: 200, is_default: false };
    vi.mocked(api.getSpoolCatalog).mockResolvedValueOnce([alpha, beta]);
    vi.mocked(api.updateCatalogEntry).mockResolvedValueOnce({ ...alpha, name: 'Gamma' });
    render(<SpoolCatalogSettings />);

    await user.click(await screen.findByRole('button', { name: 'common.edit · Alpha' }));
    await user.click(screen.getByRole('button', { name: 'common.cancel' }));
    expect(screen.getByRole('button', { name: 'common.edit · Alpha' })).toHaveFocus();

    await user.keyboard('{Enter}');
    const name = screen.getByDisplayValue('Alpha');
    await user.clear(name);
    await user.type(name, 'Gamma');
    await user.click(screen.getByRole('button', { name: 'common.save' }));
    expect(await screen.findByRole('button', { name: 'common.edit · Gamma' })).toHaveFocus();

    const remove = async (label: string) => {
      await user.click(screen.getByRole('button', { name: `common.delete · ${label}` }));
      await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'common.delete' }));
    };
    await remove('Gamma');
    await waitFor(() => expect(screen.getByRole('button', { name: 'common.delete · Beta' })).toHaveFocus());
    await remove('Beta');
    await waitFor(() => expect(screen.getByRole('button', { name: 'common.add' })).toHaveFocus());
  });
});
