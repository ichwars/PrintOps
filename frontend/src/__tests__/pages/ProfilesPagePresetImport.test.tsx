import { useQueryClient, type QueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ProfilesPage } from '../../pages/ProfilesPage';
import { server } from '../mocks/server';
import { act, fireEvent, render, screen, waitFor } from '../utils';

function preset(setting_id: string, name: string, type: string, is_custom = false) {
  return { setting_id, name, type, version: null, user_id: null, updated_time: null, is_custom };
}

const BASE = preset('GFSA00', 'Bambu PLA Basic @BBL X1C', 'filament');
const CUSTOM = preset('PFUS380custom', 'Existing material profile', 'filament', true);
const OTHER_BASE = preset('GFSA01', 'Bambu PETG Basic @BBL X1C', 'filament');
const PRESET_FILE = {
  type: 'filament',
  name: 'Geeetech PETG Black @X2D',
  inherits: '',
  from: 'User',
  nozzle_temperature: ['235'],
};

type CreatedPreset = {
  name: string;
  base_id: string;
  setting: Record<string, unknown>;
};

const createPreset = vi.fn<(payload: CreatedPreset) => void>();
const updatePreset = vi.fn<(payload: { setting: Record<string, unknown> }) => void>();
let queryClient: QueryClient;

function GetSettingsCache() {
  const client = useQueryClient();
  useEffect(() => { queryClient = client; }, [client]);
  return null;
}

beforeEach(() => {
  createPreset.mockClear();
  updatePreset.mockClear();
  server.use(
    http.get('*/api/v1/cloud/status', () =>
      HttpResponse.json({ is_authenticated: true, email: 'user@example.com', region: 'global' }),
    ),
    http.get('*/api/v1/printers/', () => HttpResponse.json([])),
    http.get('*/api/v1/settings/ui-flags', () => HttpResponse.json({ preferred_slicer: 'bambu_studio' })),
    http.get('*/api/v1/cloud/settings', () =>
      HttpResponse.json({ filament: [BASE], printer: [], process: [] }),
    ),
    http.get('*/api/v1/cloud/settings/:id', ({ params }) =>
      HttpResponse.json({ setting_id: params.id, name: String(params.id), base_id: '', setting: {} }),
    ),
    http.get('*/api/v1/cloud/fields/:type', () =>
      HttpResponse.json({ version: '1', description: '', fields: [] }),
    ),
    http.post('*/api/v1/cloud/settings', async ({ request }) => {
      const payload = await request.json() as CreatedPreset;
      createPreset(payload);
      return HttpResponse.json({ setting_id: 'PFUS-new', ...payload });
    }),
    http.put('*/api/v1/cloud/settings/:id', async ({ request }) => {
      const payload = await request.json() as { setting: Record<string, unknown> };
      updatePreset(payload);
      return HttpResponse.json({ setting_id: CUSTOM.setting_id, ...payload });
    }),
  );
});

const baseSelect = () => screen.getAllByRole('combobox')[1];
const fileInput = () => document.getElementById('file-import') as HTMLInputElement;
const jsonFile = (content: object) => new File([JSON.stringify(content)], 'preset.json', { type: 'application/json' });

async function openWithBase(user: ReturnType<typeof userEvent.setup>) {
  render(<><GetSettingsCache /><ProfilesPage /></>);
  await user.click(await screen.findByRole('button', { name: 'New Preset' }));
  await screen.findByText('Create New Preset');
  await waitFor(() => expect(baseSelect()).toHaveTextContent('Select base preset...'));
}

async function selectBase(user: ReturnType<typeof userEvent.setup>) {
  await user.click(baseSelect());
  await user.click(await screen.findByRole('option', { name: BASE.name }));
}

async function create(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByPlaceholderText('My custom preset'), 'My PETG');
  await user.click(screen.getByRole('button', { name: /^create$/i }));
  await waitFor(() => expect(createPreset).toHaveBeenCalledTimes(1));
  return createPreset.mock.calls[0][0].setting;
}

describe('ProfilesPage preset import', () => {
  it("keeps the picked base over the file's empty inherits", async () => {
    const user = userEvent.setup();
    await openWithBase(user);
    await selectBase(user);

    await user.upload(fileInput(), jsonFile(PRESET_FILE));
    await screen.findByText('File imported');

    const setting = await create(user);
    expect(setting.inherits).toBe(BASE.name);
    expect(setting.nozzle_temperature).toEqual(['235']);
  });

  it('keeps a parent the file names itself', async () => {
    const user = userEvent.setup();
    await openWithBase(user);
    await selectBase(user);

    await user.upload(fileInput(), jsonFile({ ...PRESET_FILE, inherits: 'Generic PETG @BBL X2D' }));
    await screen.findByText('File imported');

    expect((await create(user)).inherits).toBe('Generic PETG @BBL X2D');
  });

  it("keeps the picked base over a pasted file's empty inherits", async () => {
    const user = userEvent.setup();
    await openWithBase(user);
    await selectBase(user);

    await user.click(screen.getByRole('button', { name: 'JSON' }));
    fireEvent.change(document.querySelector('textarea')!, { target: { value: JSON.stringify(PRESET_FILE) } });

    expect((await create(user)).inherits).toBe(BASE.name);
  });

  it('keeps the imported values when the base is picked afterwards', async () => {
    const user = userEvent.setup();
    await openWithBase(user);

    await user.upload(fileInput(), jsonFile(PRESET_FILE));
    await screen.findByText('File imported');
    await selectBase(user);

    const setting = await create(user);
    expect(setting.nozzle_temperature).toEqual(['235']);
    expect(setting.inherits).toBe(BASE.name);
  });

  it('keeps the imported values and base when the base list refreshes', async () => {
    const user = userEvent.setup();
    await openWithBase(user);
    await selectBase(user);
    await user.upload(fileInput(), jsonFile({ ...PRESET_FILE, inherits: BASE.name }));
    await screen.findByText('File imported');

    act(() => {
      queryClient.setQueryData(['cloudSettings'], { filament: [BASE, OTHER_BASE], printer: [], process: [] });
    });

    const setting = await create(user);
    expect(setting.nozzle_temperature).toEqual(['235']);
    expect(setting.inherits).toBe(BASE.name);
  });

  it('shows an uploaded file in the JSON tab', async () => {
    const user = userEvent.setup();
    await openWithBase(user);
    await user.click(screen.getByRole('button', { name: 'JSON' }));

    await user.upload(fileInput(), jsonFile(PRESET_FILE));
    await screen.findByText('File imported');

    expect(document.querySelector('textarea')!.value).toContain('"nozzle_temperature"');
  });

  it('leaves imports when editing an existing preset unchanged', async () => {
    server.use(
      http.get('*/api/v1/cloud/settings', () =>
        HttpResponse.json({ filament: [CUSTOM, BASE], printer: [], process: [] }),
      ),
      http.get('*/api/v1/cloud/settings/:id', ({ params }) =>
        HttpResponse.json({
          setting_id: params.id,
          name: String(params.id),
          base_id: BASE.setting_id,
          setting: params.id === CUSTOM.setting_id ? { inherits: BASE.name } : {},
        }),
      ),
    );
    const user = userEvent.setup();
    render(<ProfilesPage />);
    await user.click(await screen.findByText(CUSTOM.name));
    await user.click(await screen.findByRole('button', { name: 'Edit', exact: true }));
    await waitFor(() => expect(screen.getByPlaceholderText('My custom preset')).toHaveValue(CUSTOM.name));

    await user.upload(fileInput(), jsonFile(PRESET_FILE));
    await screen.findByText('File imported');
    await user.click(screen.getByRole('button', { name: 'Save', exact: true }));

    await waitFor(() => expect(updatePreset).toHaveBeenCalledTimes(1));
    expect(updatePreset.mock.calls[0][0].setting).toEqual(expect.objectContaining({
      inherits: '',
      nozzle_temperature: ['235'],
    }));
  });
});
