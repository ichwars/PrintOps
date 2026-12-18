import { fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { beforeEach, expect, it } from 'vitest';
import { SettingsPage } from '../../pages/SettingsPage';
import { server } from '../mocks/server';
import { render } from '../utils';
import { mockSettings, resetSettingsPage, setSettingsTabUrl } from './settingsPageFixtures';

beforeEach(resetSettingsPage);

it('saves the opt-in and finite wait from Printers & Production', async () => {
  const updates: Array<Record<string, unknown>> = [];
  server.use(http.put('/api/v1/settings/', async ({ request }) => {
    const body = await request.json() as Record<string, unknown>;
    updates.push(body);
    return HttpResponse.json({ ...mockSettings, ...body });
  }));
  setSettingsTabUrl('printers-production', '&sub=print-process');
  render(<SettingsPage />);

  const preference = await screen.findByRole('switch', { name: 'Prefer loaded filament' });
  const wait = screen.getByRole('spinbutton', { name: 'Maximum wait before regular queue order (hours)' });
  expect(preference).not.toBeChecked();
  expect(wait).toHaveValue(48);
  expect(wait).toBeDisabled();

  fireEvent.click(preference);
  expect(wait).toBeEnabled();
  fireEvent.change(wait, { target: { value: '2' } });
  await waitFor(() => expect(updates.at(-1)).toMatchObject({
    queue_loaded_filament_first: true,
    queue_max_wait_hours: 2,
  }));
});
