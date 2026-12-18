import { beforeEach, describe, expect, it, vi } from 'vitest';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import type { SmartPlug } from '../../api/client';
import { SmartPlugCard } from '../../components/SmartPlugCard';
import { SwitchbarPopover } from '../../components/SwitchbarPopover';
import { server } from '../mocks/server';
import { render, screen } from '../utils';

const permissions = vi.hoisted(() => new Set<string>());
vi.mock('../../contexts/AuthContext', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../contexts/AuthContext')>();
  return {
    ...actual,
    useAuth: () => ({ ...actual.useAuth(), hasPermission: (permission: string) => permissions.has(permission) }),
  };
});

const plug = {
  id: 21, name: 'Test switch', plug_type: 'tasmota', show_in_switchbar: true, enabled: true,
} as SmartPlug;

describe('Smart plug permission controls', () => {
  beforeEach(() => {
    permissions.clear();
    permissions.add('smart_plugs:read');
    server.use(
      http.get('/api/v1/smart-plugs/', () => HttpResponse.json([plug])),
      http.get('/api/v1/smart-plugs/21/status', () => HttpResponse.json({ reachable: true, state: 'OFF' })),
    );
  });

  it('keeps status visible and hides write actions from a reader', async () => {
    render(<SmartPlugCard plug={plug} onEdit={vi.fn()} />);
    expect(screen.getByText('Test switch')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'On', exact: true })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /automation settings/i })).not.toBeInTheDocument();
  });

  it('allows control independently of editing and deletion', async () => {
    permissions.add('smart_plugs:control');
    render(<SmartPlugCard plug={plug} onEdit={vi.fn()} />);
    const on = await screen.findByRole('button', { name: 'On', exact: true });
    expect(on).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /automation settings/i })).not.toBeInTheDocument();
  });

  it('keeps deletion independently available to a role without update rights', async () => {
    permissions.add('smart_plugs:delete');
    render(<SmartPlugCard plug={plug} onEdit={vi.fn()} />);
    await userEvent.click(screen.getByRole('button', { name: /automation settings/i }));
    expect(screen.getByRole('button', { name: 'Delete', exact: true })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Edit', exact: true })).not.toBeInTheDocument();
    expect(screen.queryByRole('switch', { name: /show in switchbar/i })).not.toBeInTheDocument();
  });

  it('suppresses switchbar commands for a reader', async () => {
    render(<SwitchbarPopover onClose={vi.fn()} />);
    expect(await screen.findByText('Test switch')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Turn On', exact: true })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Turn Off', exact: true })).not.toBeInTheDocument();
  });
});
