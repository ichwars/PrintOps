import { useQueryClient, type QueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ProfilesPage } from '../../pages/ProfilesPage';
import { server } from '../mocks/server';
import { act, render, screen, waitFor, within } from '../utils';

const customPreset = {
  setting_id: 'PFUS380custom',
  name: 'Existing material profile',
  type: 'filament',
  is_custom: true,
};
const basePreset = {
  setting_id: 'GFSA00',
  name: 'Bambu PLA Basic @BBL X1C',
  type: 'filament',
  is_custom: false,
};
const materialField = {
  key: 'filament_type',
  label: 'Filament Type',
  type: 'select',
  category: 'basic',
  options: [{ value: 'PLA', label: 'PLA' }],
};
type Slicer = 'bambu_studio' | 'orcaslicer';
const uiFlags = (preferred_slicer: Slicer) => ({
  preferred_slicer,
  open_in_slicer: preferred_slicer === 'bambu_studio' ? 'orcaslicer' : 'bambu_studio',
});

let preferredSlicer: Slicer;
let savedMaterial: string | string[];
const savePreset = vi.fn();

function presetDetail(id: string) {
  return {
    ...(id === customPreset.setting_id ? customPreset : basePreset),
    base_id: basePreset.setting_id,
    setting: id === customPreset.setting_id
      ? { inherits: basePreset.name, filament_type: savedMaterial }
      : { filament_type: 'PLA' },
  };
}

beforeEach(() => {
  preferredSlicer = 'bambu_studio';
  savedMaterial = 'HSPLA+2.0';
  savePreset.mockClear();
  server.use(
    http.get('*/api/v1/cloud/status', () => HttpResponse.json({ is_authenticated: true })),
    http.get('*/api/v1/cloud/settings', () =>
      HttpResponse.json({ filament: [customPreset, basePreset], process: [], printer: [] }),
    ),
    http.get('*/api/v1/cloud/settings/:id', ({ params }) => HttpResponse.json(presetDetail(String(params.id)))),
    http.put('*/api/v1/cloud/settings/:id', async ({ params, request }) => {
      savePreset(await request.json());
      return HttpResponse.json(presetDetail(String(params.id)));
    }),
    http.get('*/api/v1/cloud/fields/filament', () =>
      HttpResponse.json({ version: '1', description: '', fields: [materialField] }),
    ),
    http.get('*/api/v1/settings/ui-flags', () => HttpResponse.json(uiFlags(preferredSlicer))),
  );
});

async function openMaterialOptions(user: ReturnType<typeof userEvent.setup>) {
  const field = await screen.findByRole('combobox', { name: 'Filament Type' });
  await waitFor(() => expect(field).toBeEnabled());
  await user.click(field);
  return within(await screen.findByRole('listbox'));
}

describe('Filament material types in the profile editor', () => {
  it.each([
    { slicer: 'bambu_studio', count: 33, own: ['TPU-AMS'], other: 'SBS' },
    { slicer: 'orcaslicer', count: 75, own: ['SBS', 'PA11', 'PA12'], other: 'TPU-AMS' },
  ] as const)('uses the options for $slicer', async ({ slicer, count, own, other }) => {
    preferredSlicer = slicer;
    const user = userEvent.setup();
    render(<ProfilesPage />);
    await user.click(await screen.findByRole('button', { name: 'New Preset' }));

    const options = await openMaterialOptions(user);
    expect(options.getAllByRole('option')).toHaveLength(count + 1);
    expect(options.getByRole('option', { name: 'PLA', exact: true })).toBeVisible();
    for (const name of own) expect(options.getByRole('option', { name, exact: true })).toBeVisible();
    expect(options.queryByRole('option', { name: other, exact: true })).not.toBeInTheDocument();
  });

  it.each([
    { value: 'HSPLA+2.0', label: 'HSPLA+2.0' },
    { value: ['HSPLA+2.0'], label: 'HSPLA+2.0' },
    { value: 'TPU-AMS', label: 'TPU-AMS' },
  ])('preserves $value when the setting changes and the profile is saved', async ({ value, label }) => {
    savedMaterial = value;
    let cache: QueryClient | undefined;
    function GetSettingsCache() {
      const client = useQueryClient();
      useEffect(() => { cache = client; }, [client]);
      return null;
    }
    const user = userEvent.setup();
    render(<><GetSettingsCache /><ProfilesPage /></>);
    await user.click(await screen.findByText(customPreset.name));
    await user.click(await screen.findByRole('button', { name: 'Edit', exact: true }));

    const options = await openMaterialOptions(user);
    expect(options.getByRole('option', { name: label, selected: true })).toBeVisible();
    expect(options.getAllByRole('option', { name: 'TPU-AMS', exact: true })).toHaveLength(1);
    act(() => {
      cache!.setQueryData(['settings', 'ui-flags'], uiFlags('orcaslicer'));
    });

    expect(await options.findByRole('option', { name: 'PA12', exact: true })).toBeVisible();
    expect(options.getByRole('option', { name: label, selected: true })).toBeVisible();
    if (label !== 'TPU-AMS') expect(options.queryByRole('option', { name: 'TPU-AMS' })).toBeNull();
    expect(savePreset).not.toHaveBeenCalled();
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: 'Save', exact: true }));
    await waitFor(() => expect(savePreset).toHaveBeenCalledWith(
      expect.objectContaining({ setting: expect.objectContaining({ filament_type: value }) }),
    ));
  });
});
