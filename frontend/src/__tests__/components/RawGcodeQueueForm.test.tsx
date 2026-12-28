/**
 * Tests for RawGcodeQueueForm.
 *
 * The archive reprint suite replaces this form with a stub, so the staging
 * payload never reached the API there. This file renders the real component
 * and pins the POST body of `/queue/raw-gcode` plus the gating that keeps the
 * form locked until a printer with a G-code profile is selected.
 */

import { fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, it, vi } from 'vitest';
import type { PreviewPrinter } from '../../api/client/printer-previews';
import { RawGcodeQueueForm } from '../../components/PrintModal/RawGcodeQueueForm';
import { server } from '../mocks/server';
import { render, selectComboboxOption } from '../utils';

const sourceSha = 'a'.repeat(64);
const profileSha = 'b'.repeat(64);

function preview(printer: Pick<PreviewPrinter, 'id' | 'name'> & Partial<PreviewPrinter>): PreviewPrinter {
  return {
    provider: 'moonraker',
    status: { freshness: 'fresh', observation: null, observed_at: '2026-12-13T06:00:00Z', error: null },
    ...printer,
  };
}

const staged = preview({
  id: 7,
  name: 'Klipper A',
  raw_gcode_profile: { name: 'PLA 0.4', printer_model: 'Voron 2.4', nozzle_mm: 0.4, sha256: profileSha },
});
const withoutProfile = preview({ id: 9, name: 'Klipper B' });

function serveTargets(printers: PreviewPrinter[]) {
  server.use(http.get('/api/v1/printer-previews/', () => HttpResponse.json(printers)));
}

/** Capture every staging body the form sends. */
function recordStaging() {
  const bodies: unknown[] = [];
  server.use(
    http.post('/api/v1/queue/raw-gcode', async ({ request }) => {
      bodies.push(await request.json());
      return HttpResponse.json({ id: 42 });
    }),
  );
  return bodies;
}

/** Fill the material field and confirm the clear build plate. */
function fillMaterialAndPlate(material = 'PETG') {
  fireEvent.change(screen.getByLabelText('Loaded material'), { target: { value: material } });
  fireEvent.click(screen.getByLabelText('I checked that the build plate is clear and ready.'));
}

/** Only printers with a G-code profile are offered as targets. */
function expectSingleProfileTarget(optionName: string) {
  fireEvent.click(screen.getByRole('combobox', { name: 'Target printer' }));
  expect(screen.getAllByRole('option')).toHaveLength(1);
  expect(screen.queryByRole('option', { name: 'Klipper B' })).toBeNull();
  fireEvent.click(screen.getByRole('option', { name: optionName }));
}

describe('raw G-code queue form', () => {
  it('stages the library file with the bound profile, material and plate confirmation', async () => {
    serveTargets([staged, withoutProfile]);
    const bodies = recordStaging();
    const onQueued = vi.fn();
    render(
      <RawGcodeQueueForm source={{ library_file_id: 12 }} sha256={sourceSha} canAttest={false} onQueued={onQueued} />,
    );

    await screen.findByRole('combobox', { name: 'Target printer' });
    expectSingleProfileTarget('Klipper A (PLA 0.4)');
    fillMaterialAndPlate('  PETG ');
    fireEvent.click(screen.getByRole('button', { name: 'Stage G-code' }));

    await waitFor(() => expect(bodies).toHaveLength(1));
    // The form trims the material and sends the whole attempt payload.
    expect(bodies[0]).toEqual({
      printer_id: 7,
      library_file_id: 12,
      source_sha256: sourceSha,
      profile_sha256: profileSha,
      material: 'PETG',
      plate_ready: true,
      confirm_missing_metadata: false,
    });
    await waitFor(() => expect(onQueued).toHaveBeenCalledTimes(1));
  });

  it('keeps the archive staging payload on the archive ID', async () => {
    serveTargets([staged]);
    const bodies = recordStaging();
    render(
      <RawGcodeQueueForm source={{ archive_id: 21 }} sha256={sourceSha} canAttest onQueued={vi.fn()} />,
    );

    selectComboboxOption(await screen.findByRole('combobox', { name: 'Target printer' }), 'Klipper A (PLA 0.4)');
    fillMaterialAndPlate();
    fireEvent.click(screen.getByRole('button', { name: 'Stage G-code' }));

    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ archive_id: 21, printer_id: 7, profile_sha256: profileSha });
    expect(bodies[0]).not.toHaveProperty('library_file_id');
  });

  it('offers only released PrusaLink targets for a binary source and uses the bound profile', async () => {
    serveTargets([
      { ...staged, bgcode_staging_available: true },
      { ...staged, id: 8, provider: 'prusalink', name: 'Prusa fixture', bgcode_staging_available: true },
      { ...staged, id: 10, provider: 'prusalink', name: 'Prusa unavailable' },
    ]);
    const bodies = recordStaging();
    render(<RawGcodeQueueForm source={{ library_file_id: 12 }} fileType="bgcode" sha256={sourceSha} canAttest onQueued={vi.fn()} />);
    await screen.findByRole('combobox', { name: 'Target printer' });
    expectSingleProfileTarget('Prusa fixture (PLA 0.4)');
    fillMaterialAndPlate();
    fireEvent.click(screen.getByRole('button', { name: 'Stage G-code' }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ library_file_id: 12, printer_id: 8, source_sha256: sourceSha, profile_sha256: profileSha });
  });

  it('stays locked while the target printer is still 0', async () => {
    serveTargets([staged]);
    const bodies = recordStaging();
    render(<RawGcodeQueueForm source={{ library_file_id: 12 }} sha256={sourceSha} canAttest={false} onQueued={vi.fn()} />);

    await screen.findByRole('combobox', { name: 'Target printer' });
    fillMaterialAndPlate();
    const submit = screen.getByRole('button', { name: 'Stage G-code' });
    expect(submit).toBeDisabled();
    fireEvent.click(submit);
    expect(bodies).toHaveLength(0);

    // The selected target carries the profile, so the earlier plate
    // confirmation no longer applies and has to be repeated.
    selectComboboxOption(screen.getByRole('combobox', { name: 'Target printer' }), 'Klipper A (PLA 0.4)');
    expect(submit).toBeDisabled();
    fireEvent.click(screen.getByLabelText('I checked that the build plate is clear and ready.'));
    expect(submit).toBeEnabled();
  });

  it('offers no target for printers without a G-code profile', async () => {
    serveTargets([withoutProfile]);
    render(<RawGcodeQueueForm source={{ library_file_id: 12 }} sha256={sourceSha} canAttest={false} onQueued={vi.fn()} />);

    expect(await screen.findByText('No accessible printer has a G-code profile.')).toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: 'Target printer' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Stage G-code' })).not.toBeInTheDocument();
  });
});
