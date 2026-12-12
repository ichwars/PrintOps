import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it, vi } from 'vitest';
import { ProjectHeaderActions } from '../../pages/projects/ProjectHeaderActions';
import { downloadBlob } from '../../utils/clipboard';
import { server } from '../mocks/server';
import { render, selectComboboxOption } from '../utils';

vi.mock('../../utils/clipboard', () => ({ downloadBlob: vi.fn() }));

async function openProjectLabel() {
  const requests: unknown[] = [];
  server.use(http.post('/api/v1/projects/42/label', async ({ request }) => {
    requests.push(await request.json());
    return new HttpResponse('%PDF', { headers: { 'Content-Type': 'application/pdf' } });
  }));
  vi.mocked(downloadBlob).mockClear();
  const user = userEvent.setup();
  render(<ProjectHeaderActions projectId={42} canRead canEdit={false} onExport={vi.fn()} onEdit={vi.fn()} />);
  await user.click(screen.getByRole('button', { name: 'Project label' }));
  const dialog = within(screen.getByRole('dialog', { name: 'Project label' }));
  return { dialog, requests, user };
}

describe('Project label PDF options', () => {
  it('keeps the existing default size and downloads one PDF', async () => {
    const { dialog, requests, user } = await openProjectLabel();
    await user.click(dialog.getByRole('button', { name: 'Download PDF' }));
    await waitFor(() => expect(downloadBlob).toHaveBeenCalledOnce());
    expect(requests).toEqual([{ template: 'box_40x30', copies: 1, start_position: 1 }]);
    expect(downloadBlob).toHaveBeenCalledWith(expect.anything(), 'printops-project-label-42-box_40x30.pdf');
  });

  it('uses the requested first-sheet slot and copy count for an Avery PDF', async () => {
    const { dialog, requests, user } = await openProjectLabel();
    selectComboboxOption(dialog.getByRole('combobox'), /Avery L7160/);
    const start = dialog.getByRole('spinbutton', { name: 'Start position' });
    await user.clear(start);
    await user.type(start, '22');
    const download = dialog.getByRole('button', { name: 'Download PDF' });
    expect(download).toBeDisabled();
    await user.clear(start);
    await user.type(start, '21');
    const copies = dialog.getByRole('spinbutton', { name: 'Label copies' });
    await user.clear(copies);
    await user.type(copies, '2');
    await user.click(download);
    await waitFor(() => expect(downloadBlob).toHaveBeenCalledOnce());
    expect(requests).toEqual([{ template: 'avery_l7160', copies: 2, start_position: 21 }]);
  });

  it('edits a custom sheet and posts only valid geometry to the existing project route', async () => {
    const { dialog, requests, user } = await openProjectLabel();
    selectComboboxOption(dialog.getByRole('combobox'), 'Custom sheet');
    const width = dialog.getByRole('spinbutton', { name: 'Label width (mm)' });
    const download = dialog.getByRole('button', { name: 'Download PDF' });
    await user.clear(width);
    await user.type(width, '70');
    expect(download).toBeDisabled();
    await user.clear(width);
    await user.type(width, '60');
    const start = dialog.getByRole('spinbutton', { name: 'Start position' });
    await user.clear(start);
    await user.type(start, '22');
    expect(download).toBeDisabled();
    await user.clear(start);
    await user.type(start, '4');
    await user.click(download);
    await waitFor(() => expect(downloadBlob).toHaveBeenCalledOnce());
    expect(requests).toEqual([{
      template: 'custom',
      copies: 1,
      start_position: 4,
      layout: { page: 'a4', label_w_mm: 60, label_h_mm: 38.1, cols: 3, rows: 7,
        top_mm: 15.15, left_mm: 7, col_gap_mm: 2.5, row_gap_mm: 0 },
    }]);
  });
});
