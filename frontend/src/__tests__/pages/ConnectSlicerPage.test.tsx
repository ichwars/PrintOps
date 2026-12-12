import { beforeEach, describe, expect, it, vi } from 'vitest';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { ConnectSlicerPage } from '../../pages/ConnectSlicerPage';
import { render, screen } from '../utils';
import { server } from '../mocks/server';

const account = vi.hoisted(() => ({ user: { id: 21 }, authEnabled: true }));

vi.mock('../../contexts/AuthContext', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../contexts/AuthContext')>();
  return { ...actual, useAuth: () => account };
});

describe('Connect slicer', () => {
  beforeEach(() => {
    account.user = { id: 21 };
    account.authEnabled = true;
  });

  it('only displays the newly issued code in the active account view', async () => {
    server.use(
      http.get('/api/v1/virtual-printers/connect-info', () => HttpResponse.json({
        has_personal_code: true,
        printers: [{
          id: 7, name: 'Slicer queue', model_name: 'X1C', serial: 'FIXTURE-VP',
          advertised_ip: '192.0.2.10', bind_ip: null, remote_interface_ip: null,
        }],
      })),
      http.post('/api/v1/virtual-printers/personal-access-code', () =>
        HttpResponse.json({ access_code: 'TEST2ABC' })),
    );
    const view = render(<ConnectSlicerPage />);
    expect(await screen.findByText('FIXTURE-VP')).toBeInTheDocument();
    expect(screen.queryByText('TEST2ABC')).not.toBeInTheDocument();
    expect(screen.getByText('192.0.2.10')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Generate new code' }));
    expect(await screen.findByText('TEST2ABC')).toBeInTheDocument();

    account.user = { id: 22 };
    view.rerender(<ConnectSlicerPage />);
    expect(screen.queryByText('TEST2ABC')).not.toBeInTheDocument();
  });

  it('has no code-generation action for an account with no eligible printers', async () => {
    server.use(http.get('/api/v1/virtual-printers/connect-info', () =>
      HttpResponse.json({ has_personal_code: false, printers: [] })));
    render(<ConnectSlicerPage />);
    expect(await screen.findByText('No virtual printers are available for this account.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Generate new code' })).not.toBeInTheDocument();
  });
});
