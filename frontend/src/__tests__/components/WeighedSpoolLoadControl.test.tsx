import { fireEvent, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { weighedSpoolLoadApi, type WeighedSpoolLoad } from '../../api/client/weighed-spool-load';
import { WeighedSpoolLoadControl } from '../../components/spoolbuddy/WeighedSpoolLoadControl';
import { render } from '../utils';

vi.mock('../../api/client/weighed-spool-load', () => ({
  weighedSpoolLoadApi: { arm: vi.fn(), get: vi.fn(), cancel: vi.fn() },
}));

const pending: WeighedSpoolLoad = {
  id: 'some-reservation',
  status: 'waiting',
  ams_id: null,
  tray_id: null,
  configured: false,
};

describe('WeighedSpoolLoadControl', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(weighedSpoolLoadApi.arm).mockResolvedValue(pending);
  });

  it('arms the selected device, printer, and spool and cancels that reservation', async () => {
    vi.mocked(weighedSpoolLoadApi.get).mockResolvedValue({ ...pending, status: 'armed' });
    vi.mocked(weighedSpoolLoadApi.cancel).mockResolvedValue({ ...pending, status: 'cancelled' });
    render(<WeighedSpoolLoadControl deviceId="sb1" printerId={42} spoolId={5} alreadyAssigned={false} />);

    fireEvent.click(screen.getByRole('button', { name: 'Assign on insertion' }));
    expect(await screen.findByText(/Insert the weighed spool/)).toBeInTheDocument();
    expect(weighedSpoolLoadApi.arm).toHaveBeenCalledWith('sb1', 42, 5);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(weighedSpoolLoadApi.cancel).toHaveBeenCalledWith('sb1', pending.id));
    expect(await screen.findByRole('button', { name: 'Assign on insertion' })).toBeEnabled();
  });

  it('reports the assigned slot even after inventory updates', async () => {
    vi.mocked(weighedSpoolLoadApi.get).mockResolvedValue({
      ...pending, status: 'assigned', ams_id: 1, tray_id: 2, configured: false,
    });
    const view = render(<WeighedSpoolLoadControl deviceId="sb1" printerId={42} spoolId={5} alreadyAssigned={false} />);
    fireEvent.click(screen.getByRole('button', { name: 'Assign on insertion' }));
    expect(await screen.findByText(/Preset unconfirmed/)).toBeInTheDocument();
    view.rerender(<WeighedSpoolLoadControl deviceId="sb1" printerId={42} spoolId={5} alreadyAssigned />);
    expect(screen.getByText(/Preset unconfirmed/)).toBeInTheDocument();
  });
});
