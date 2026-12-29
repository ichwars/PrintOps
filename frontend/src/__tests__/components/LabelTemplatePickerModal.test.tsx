import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, fireEvent, within } from '@testing-library/react';
import { render, selectComboboxOption } from '../utils';
import { LabelTemplatePickerModal } from '../../components/LabelTemplatePickerModal';
import { api } from '../../api/client';
import { brotherQLApi, type BrotherQLSettings } from '../../api/client/brother-ql';
import { smallPartsApi } from '../../api/smallParts';
import { labelTemplatesApi } from '../../api/client/label-templates';
import { DEFAULT_SHEET } from '../../utils/labelSheetLayout';

vi.mock('../../api/client', () => ({
  getAuthSessionId: () => 0,
  subscribeAuthSession: () => () => {},
  api: {
    printSpoolLabels: vi.fn(),
    previewLabels: vi.fn().mockResolvedValue(new Blob(["png"], { type: "image/png" })),
    printSpoolmanSpoolLabels: vi.fn(),
    getSettings: vi.fn().mockResolvedValue({}),
    getUiFlags: vi.fn().mockResolvedValue({}),
    getAuthStatus: vi.fn().mockResolvedValue({ auth_enabled: false }),
  },
}));

vi.mock('../../api/client/brother-ql', () => ({
  brotherQLApi: { printSpools: vi.fn() },
}));

vi.mock('../../api/smallParts', () => ({
  smallPartsApi: {
    printLabels: vi.fn(),
  },
}));

vi.mock('../../api/client/label-templates', () => ({
  labelTemplatesApi: { list: vi.fn(), save: vi.fn(), remove: vi.fn() },
}));

const PDF_BLOB = new Blob([new Uint8Array([0x25, 0x50, 0x44, 0x46])], { type: 'application/pdf' });

const SPOOLS = [
  { id: 1, material: 'PLA', subtype: 'Basic', brand: 'Polymaker', color_name: 'Red', rgba: 'FF0000FF' },
  { id: 2, material: 'PETG', subtype: null, brand: 'Sunlu', color_name: 'Blue', rgba: '0000FFFF' },
  { id: 3, material: 'ABS', subtype: null, brand: null, color_name: 'Black', rgba: '000000FF' },
  { id: 4, material: 'PLA', subtype: 'Matte', brand: 'Polymaker', color_name: 'Ivory', rgba: 'F5E6D3FF' },
];

const MATERIALS = [
  { id: 7, sku: 'M3-INSERT', name: 'M3 Gewindeeinsatz', category: { id: 1, name: 'Hardware', is_active: true }, unit: { code: 'C62', label: 'Stück', decimal_places: 0, is_active: true } },
  { id: 8, sku: 'A2-SCREW', name: 'A2 Schraube', category: null, unit: { code: 'C62', label: 'Stück', decimal_places: 0, is_active: true } },
];

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  vi.mocked(labelTemplatesApi.list).mockResolvedValue([]);
  vi.mocked(api.getSettings).mockResolvedValue({} as never);
  vi.mocked(api.getAuthStatus).mockResolvedValue({ auth_enabled: false } as never);
  Object.defineProperty(window.URL, 'createObjectURL', {
    value: vi.fn(() => 'blob:mock'),
    configurable: true,
  });
  Object.defineProperty(window.URL, 'revokeObjectURL', {
    value: vi.fn(),
    configurable: true,
  });
  vi.spyOn(window, 'open').mockImplementation(() => ({}) as Window);
});

describe('LabelTemplatePickerModal', () => {
  it('prints selected Spoolman labels with a valid continuous cut length', async () => {
    const printer: BrotherQLSettings = {
      model: 'QL-820NWB', media: 'DK-22223', width_mm: 50, length_mm: 40,
      min_length_mm: 20, max_length_mm: 200, max_labels: 10,
    };
    vi.mocked(brotherQLApi.printSpools).mockResolvedValue({ submitted: 2, confirmed: 0 });
    render(<LabelTemplatePickerModal isOpen onClose={vi.fn()} availableSpools={SPOOLS}
      initialSelectedIds={[2, 1]} spoolmanMode brotherQL={printer} />);
    const print = screen.getByRole('button', { name: 'Print on Brother QL' });
    const length = screen.getByRole('spinbutton', { name: 'Cut length' });
    fireEvent.change(length, { target: { value: '19' } });
    expect(print).toBeDisabled();
    fireEvent.change(length, { target: { value: '20' } });
    fireEvent.click(print);
    await waitFor(() => expect(brotherQLApi.printSpools).toHaveBeenCalledWith(
      true, [1, 2], expect.arrayContaining(['name', 'qr']), 20,
    ));
    expect(await screen.findByText('Sent 2 labels to Brother QL. Printer confirmed 0.')).toBeInTheDocument();
    expect(api.printSpoolmanSpoolLabels).not.toHaveBeenCalled();
  });

  it('offers the established PDF templates without a configured Brother QL', () => {
    render(<LabelTemplatePickerModal isOpen onClose={vi.fn()} availableSpools={SPOOLS} initialSelectedIds={[1]} />);
    expect(screen.queryByRole('button', { name: 'Print on Brother QL' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Box label.*62/i })).toBeEnabled();
  });

  it('validates geometry and the first slot, previews a custom cell and prints the chosen geometry', async () => {
    vi.mocked(api.printSpoolLabels).mockResolvedValue(PDF_BLOB);
    render(<LabelTemplatePickerModal isOpen onClose={vi.fn()} availableSpools={SPOOLS} initialSelectedIds={[1, 2]} />);
    fireEvent.click(screen.getByRole('button', { name: 'Custom sheet' }));
    const width = screen.getByRole('spinbutton', { name: 'Label width (mm)' });
    const print = screen.getByRole('button', { name: 'Print custom sheet' });
    expect(screen.getByRole('img', { name: 'Sheet layout preview' })).toBeInTheDocument();
    fireEvent.change(width, { target: { value: '100' } });
    expect(print).toBeDisabled();
    fireEvent.change(width, { target: { value: '62.5' } });
    selectComboboxOption(screen.getByRole('combobox', { name: 'Paper size' }), /US Letter/);
    expect(print).toBeDisabled();
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Rows' }), { target: { value: '6' } });
    const position = screen.getByRole('spinbutton', { name: 'Start position', exact: true });
    fireEvent.change(position, { target: { value: '19' } });
    expect(print).toBeDisabled();
    fireEvent.change(position, { target: { value: '18' } });
    const layout = { ...DEFAULT_SHEET, page: 'letter', label_w_mm: 62.5, rows: 6 };
    await waitFor(() => expect(api.previewLabels).toHaveBeenCalledWith('inventory', expect.objectContaining({
      template: 'custom', layout,
    })));
    fireEvent.click(print);
    await waitFor(() => expect(api.printSpoolLabels).toHaveBeenCalledWith(expect.objectContaining({
      spool_ids: [1, 2], template: 'custom', layout, start_position: 18,
    })));
  });

  it('loads, saves, updates and deletes a named sheet', async () => {
    const saved = { id: 8, name: 'Workroom', layout: { ...DEFAULT_SHEET, label_w_mm: 60 } };
    vi.mocked(labelTemplatesApi.list).mockResolvedValue([saved]);
    render(<LabelTemplatePickerModal isOpen onClose={vi.fn()} availableSpools={SPOOLS} initialSelectedIds={[1]} />);
    fireEvent.click(screen.getByRole('button', { name: 'Custom sheet' }));
    fireEvent.click(screen.getByRole('combobox', { name: 'Saved label templates' }));
    fireEvent.click(await screen.findByRole('option', { name: 'Workroom' }));
    expect(screen.getByRole('spinbutton', { name: 'Label width (mm)' })).toHaveValue(60);
    const name = screen.getByRole('textbox', { name: 'Template name' });
    fireEvent.change(name, { target: { value: 'Office' } });
    const office = { id: 9, name: 'Office', layout: saved.layout };
    vi.mocked(labelTemplatesApi.list).mockResolvedValue([saved, office]);
    vi.mocked(labelTemplatesApi.save).mockResolvedValueOnce(office);
    fireEvent.click(screen.getByRole('button', { name: 'Save as new template' }));
    await waitFor(() => expect(labelTemplatesApi.save).toHaveBeenCalledWith(
      { name: office.name, layout: office.layout }, undefined,
    ));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled());
    const renamed = { ...office, name: 'New office' };
    vi.mocked(labelTemplatesApi.list).mockResolvedValue([saved, renamed]);
    vi.mocked(labelTemplatesApi.save).mockResolvedValueOnce(renamed);
    fireEvent.change(name, { target: { value: renamed.name } });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(labelTemplatesApi.save).toHaveBeenLastCalledWith(
      { name: renamed.name, layout: renamed.layout }, renamed.id,
    ));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Delete', exact: true })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Delete', exact: true }));
    vi.mocked(labelTemplatesApi.list).mockResolvedValue([saved]);
    vi.mocked(labelTemplatesApi.remove).mockResolvedValueOnce({ status: 'deleted' });
    const confirm = await screen.findByRole('dialog', { name: 'Delete label template' });
    fireEvent.click(within(confirm).getByRole('button', { name: 'Delete', exact: true }));
    await waitFor(() => expect(labelTemplatesApi.remove).toHaveBeenCalledWith(renamed.id));
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Delete label template' })).not.toBeInTheDocument());
  });

  it.each(['local', 'spoolman', 'material'] as const)('sends the chosen sheet position for %s labels', async (source) => {
    const print = source === 'material' ? smallPartsApi.printLabels : source === 'spoolman' ? api.printSpoolmanSpoolLabels : api.printSpoolLabels;
    vi.mocked(print).mockResolvedValue(PDF_BLOB);
    render(<LabelTemplatePickerModal isOpen onClose={vi.fn()} availableSpools={SPOOLS}
      availableMaterials={MATERIALS} initialSelectedIds={source === 'material' ? [7] : [1]}
      resourceType={source === 'material' ? 'material' : 'spool'} spoolmanMode={source === 'spoolman'} />);
    fireEvent.change(screen.getByRole('spinbutton', { name: /Start position.*L7160/i }), { target: { value: '21' } });
    fireEvent.click(screen.getByRole('button', { name: /Avery L7160/i }));
    await waitFor(() => expect(print).toHaveBeenCalledWith(expect.objectContaining({ template: 'avery_l7160', start_position: 21 })));
  });

  it('rejects blank, fractional and out-of-range positions without disabling single-label printing', () => {
    render(<LabelTemplatePickerModal isOpen onClose={vi.fn()} availableSpools={SPOOLS} initialSelectedIds={[1]} />);
    const field = screen.getByRole('spinbutton', { name: /Start position.*L7160/i });
    for (const value of ['', '0', '22', '1.5']) {
      fireEvent.change(field, { target: { value } });
      expect(field).toHaveAttribute('aria-invalid', 'true');
      expect(screen.getByRole('button', { name: /Avery L7160/i })).toBeDisabled();
      expect(screen.getByRole('button', { name: /Box label.*62/i })).toBeEnabled();
    }
    fireEvent.change(field, { target: { value: '21' } });
    expect(screen.getByRole('button', { name: /Avery L7160/i })).toBeEnabled();
    expect(screen.getByRole('spinbutton', { name: /Start position.*5160/i })).toHaveValue(1);
  });

  it('does not render when closed', () => {
    render(
      <LabelTemplatePickerModal
        isOpen={false}
        onClose={vi.fn()}
        availableSpools={SPOOLS}
        initialSelectedIds={[1]}
        spoolmanMode={false}
      />,
    );
    expect(screen.queryByText(/Print spool labels/i)).not.toBeInTheDocument();
  });

  it('lists all available spools by default', () => {
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableSpools={SPOOLS}
        initialSelectedIds={[1]}
        spoolmanMode={false}
      />,
    );
    expect(screen.getByText(/Red · Polymaker/)).toBeInTheDocument();
    expect(screen.getByText(/Blue · Sunlu/)).toBeInTheDocument();
    expect(screen.getByText(/Black/)).toBeInTheDocument();
    expect(screen.getByText(/Ivory · Polymaker/)).toBeInTheDocument();
  });

  it('shows the live selected count in the header', () => {
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableSpools={SPOOLS}
        initialSelectedIds={[1, 4]}
        spoolmanMode={false}
      />,
    );
    expect(screen.getByText(/2 selected/i)).toBeInTheDocument();
  });

  it('search narrows the list but preserves selection state', () => {
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableSpools={SPOOLS}
        initialSelectedIds={[3]}  // Black ABS pre-selected
        spoolmanMode={false}
      />,
    );
    const searchInput = screen.getByPlaceholderText(/Search name, brand, or #ID/i);
    fireEvent.change(searchInput, { target: { value: 'polymaker' } });
    // Polymaker spools (Red, Ivory) visible; Sunlu/no-brand hidden
    expect(screen.getByText(/Red · Polymaker/)).toBeInTheDocument();
    expect(screen.getByText(/Ivory · Polymaker/)).toBeInTheDocument();
    expect(screen.queryByText(/Blue · Sunlu/)).not.toBeInTheDocument();
    expect(screen.queryByText(/^Black$/)).not.toBeInTheDocument();
    // Selection still includes the now-hidden Black ABS
    expect(screen.getByText(/1 selected/i)).toBeInTheDocument();
  });

  it('search by spool ID works', () => {
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableSpools={SPOOLS}
        initialSelectedIds={[]}
        spoolmanMode={false}
      />,
    );
    fireEvent.change(screen.getByPlaceholderText(/Search/i), { target: { value: '#2' } });
    expect(screen.getByText(/Blue · Sunlu/)).toBeInTheDocument();
    expect(screen.queryByText(/Red · Polymaker/)).not.toBeInTheDocument();
  });

  it('material chip narrows the visible list', () => {
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableSpools={SPOOLS}
        initialSelectedIds={[]}
        spoolmanMode={false}
      />,
    );
    // Pick the "PLA" chip
    fireEvent.click(screen.getByRole('button', { name: 'PLA' }));
    expect(screen.getByText(/Red · Polymaker/)).toBeInTheDocument();
    expect(screen.getByText(/Ivory · Polymaker/)).toBeInTheDocument();
    expect(screen.queryByText(/Blue · Sunlu/)).not.toBeInTheDocument();
  });

  it('Select all visible only adds visible spools to the selection', () => {
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableSpools={SPOOLS}
        initialSelectedIds={[3]}  // start with Black ABS selected
        spoolmanMode={false}
      />,
    );
    // Filter to PLA, then Select all visible — should add the 2 PLA spools to
    // the selection without dropping Black ABS.
    fireEvent.click(screen.getByRole('button', { name: 'PLA' }));
    fireEvent.click(screen.getByText(/Select all visible/i));
    expect(screen.getByText(/3 selected/i)).toBeInTheDocument();
  });

  it('Clear all empties the selection regardless of filter', () => {
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableSpools={SPOOLS}
        initialSelectedIds={[1, 2, 3, 4]}
        spoolmanMode={false}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'PLA' }));
    fireEvent.click(screen.getByText(/Clear all/i));
    // Header count badge disappears once selection hits 0
    // The hint texts of the templates mention the word "selected" too, so ask
    // for the count badge itself.
    expect(screen.queryByText(/^\d+ selected$/i)).not.toBeInTheDocument();
  });

  it('template buttons disabled when nothing is selected', () => {
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableSpools={SPOOLS}
        initialSelectedIds={[]}
        spoolmanMode={false}
      />,
    );
    // Two AMS holder variants exist (#1426). Both must be disabled when no
    // spools are selected — the empty-selection guard is global, not per-template.
    const amsButtons = screen.getAllByRole("button", { name: /AMS holder/i });
    expect(amsButtons).toHaveLength(2);
    for (const btn of amsButtons) {
      expect(btn).toBeDisabled();
    }
  });

  it('sends only the currently checked IDs to the local endpoint', async () => {
    vi.mocked(api.printSpoolLabels).mockResolvedValue(PDF_BLOB);
    const onClose = vi.fn();
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={onClose}
        availableSpools={SPOOLS}
        initialSelectedIds={[1, 2, 3]}
        spoolmanMode={false}
      />,
    );

    fireEvent.click(screen.getByText(/Blue · Sunlu/));  // uncheck spool 2
    // Two "Box label …" templates exist now (40×30 and 62×29) — pin the
    // specific one we want to send so the assertion below stays meaningful.
    fireEvent.click(screen.getByRole("button", { name: /Box label \(62 × 29 mm\)/i }));

    await waitFor(() => {
      expect(api.printSpoolLabels).toHaveBeenCalledWith({
        spool_ids: [1, 3],
        template: 'box_62x29',
        monochrome: false,
      });
    });
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });

  it('routes to the Spoolman endpoint when spoolmanMode is true', async () => {
    vi.mocked(api.printSpoolmanSpoolLabels).mockResolvedValue(PDF_BLOB);
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableSpools={SPOOLS}
        initialSelectedIds={[1]}
        spoolmanMode={true}
      />,
    );

    // Pick the larger AMS holder variant explicitly (#1426: two AMS templates
     // exist now — pin which one the test sends so the assertion stays meaningful).
    fireEvent.click(screen.getByRole("button", { name: /AMS holder — large \(75 × 55 mm\)/i }));

    await waitFor(() => {
      expect(api.printSpoolmanSpoolLabels).toHaveBeenCalledWith({
        spool_ids: [1],
        template: 'ams_holder_75x55',
        monochrome: false,
      });
    });
    expect(api.printSpoolLabels).not.toHaveBeenCalled();
  });

  it('keeps the modal open and shows error when the API rejects', async () => {
    vi.mocked(api.printSpoolLabels).mockRejectedValue(new Error('boom'));
    const onClose = vi.fn();
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={onClose}
        availableSpools={SPOOLS}
        initialSelectedIds={[1]}
        spoolmanMode={false}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /Avery L7160/i }));

    await waitFor(() => {
      expect(api.printSpoolLabels).toHaveBeenCalled();
    });
    expect(onClose).not.toHaveBeenCalled();
  });

  it('shows empty-state message when no spools are available at all', () => {
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableSpools={[]}
        initialSelectedIds={[]}
        spoolmanMode={false}
      />,
    );
    expect(screen.getByText(/No spools to show/i)).toBeInTheDocument();
  });

  it('shows no-matches message when search excludes everything', () => {
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableSpools={SPOOLS}
        initialSelectedIds={[]}
        spoolmanMode={false}
      />,
    );
    fireEvent.change(screen.getByPlaceholderText(/Search/i), { target: { value: 'zzz-no-match' } });
    expect(screen.getByText(/No spools match/i)).toBeInTheDocument();
  });

  it('packs templates into a 2-column grid so they plus Cancel fit on short viewports (#1230)', () => {
    // Regression for #1230: with templates stacked vertically (~310-390px) plus
    // header/search/action bar/footer, the modal blew past max-h-[90vh] on
    // Windows-11 + Brave-style viewports where browser chrome eats into 90vh.
    // overflow-hidden on the modal then clipped the bottom templates and the
    // Cancel footer with no scroll path. The fix uses sm:grid-cols-2 so the
    // templates render as a 2-column grid, trimming ~150px of vertical and
    // leaving room for the footer. The earlier min-h-0 on the spool list is
    // kept so it still yields any remaining slack.
    const { container } = render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableSpools={SPOOLS}
        initialSelectedIds={[]}
        spoolmanMode={false}
      />,
    );

    // All eight templates must be in the DOM (#1426 added two AMS variants,
    // #745 the two DYMO ones).
    // Use the dimension suffix to disambiguate same-family entries.
    expect(screen.getByRole("button", { name: /AMS holder — small \(74 × 33 mm\)/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /AMS holder — large \(75 × 55 mm\)/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Box label \(40 × 30 mm\)/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Box label \(62 × 29 mm\)/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Avery L7160/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Avery 5160/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /DYMO 11352/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /DYMO 99012/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Cancel/i })).toBeInTheDocument();

    // Templates section must be a responsive grid (single column on mobile,
    // two columns from sm: up) — a future refactor that drops the grid and
    // reintroduces stacked rows fails CI.
    const templatesSection = container.querySelector('div.grid.sm\\:grid-cols-2');
    expect(templatesSection).not.toBeNull();
    expect(templatesSection!.className).toContain('grid-cols-1');
    expect(templatesSection!.querySelectorAll('button[title]').length).toBe(8);

    // Spool list still uses min-h-0 so it can yield further on very tight viewports.
    const spoolListScroller = container.querySelector('div.flex-1.overflow-y-auto');
    expect(spoolListScroller).not.toBeNull();
    expect(spoolListScroller!.className).toContain('min-h-0');
    expect(spoolListScroller!.className).not.toMatch(/min-h-\[\d/);
  });

  // #1410: an "ID | colour" sort toggle in the modal must flow through to the
  // PDF — the backend (labels.py) prints in the order it receives spool_ids,
  // so the modal's "submit in ID order" default was forcing every PDF to
  // appear in spool-number order regardless of user choice. Toggling to
  // colour mode must reorder both the visible list AND the payload so the
  // printed sheet groups colours together.
  it('sorts the submit payload by HSL hue when sort mode is "By colour" (#1410)', async () => {
    vi.mocked(api.printSpoolLabels).mockResolvedValue(PDF_BLOB);
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableSpools={SPOOLS}
        initialSelectedIds={[1, 2, 3, 4]}  // Red / Blue / Black / Ivory all picked
        spoolmanMode={false}
      />,
    );

    // Default is ID-sorted; flip to colour.
    fireEvent.click(screen.getByRole('button', { name: 'By colour' }));
    fireEvent.click(screen.getByRole("button", { name: /Box label \(62 × 29 mm\)/i }));

    await waitFor(() => {
      // Expected colour-sort order for the SPOOLS fixture:
      //   Red    (1) — hue 0°   — chromatic
      //   Ivory  (4) — hue ≈34° — chromatic
      //   Blue   (2) — hue 240° — chromatic
      //   Black  (3) — saturation ≈0 → neutrals bucket, lightness 0 → last
      // Rainbow first, then neutrals (dark→light) per design choice for #1410.
      expect(api.printSpoolLabels).toHaveBeenCalledWith({
        spool_ids: [1, 4, 2, 3],
        template: 'box_62x29',
        monochrome: false,
      });
    });
  });

  it('keeps ID-order submission by default (#1410 regression guard)', async () => {
    // Adding the sort toggle must NOT change the default behaviour — IDs go
    // in ascending order unless the user explicitly clicks "By colour".
    vi.mocked(api.printSpoolLabels).mockResolvedValue(PDF_BLOB);
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableSpools={SPOOLS}
        initialSelectedIds={[1, 2, 3, 4]}
        spoolmanMode={false}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /Box label \(40 × 30 mm\)/i }));

    await waitFor(() => {
      expect(api.printSpoolLabels).toHaveBeenCalledWith({
        spool_ids: [1, 2, 3, 4],
        template: 'box_40x30',
        monochrome: false,
      });
    });
  });

  it('sends monochrome:true when the black & white checkbox is ticked (#1870)', async () => {
    vi.mocked(api.printSpoolLabels).mockResolvedValue(PDF_BLOB);
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableSpools={SPOOLS}
        initialSelectedIds={[1]}
        spoolmanMode={false}
      />,
    );

    fireEvent.click(screen.getByText(/black & white printer/i));
    fireEvent.click(screen.getByRole("button", { name: /Box label \(40 × 30 mm\)/i }));

    await waitFor(() => {
      expect(api.printSpoolLabels).toHaveBeenCalledWith({
        spool_ids: [1],
        template: 'box_40x30',
        monochrome: true,
      });
    });
  });

  it('routes material label printing to the material endpoint', async () => {
    vi.mocked(smallPartsApi.printLabels).mockResolvedValue(PDF_BLOB);
    render(
      <LabelTemplatePickerModal
        isOpen={true}
        onClose={vi.fn()}
        availableMaterials={MATERIALS}
        initialSelectedIds={[7, 8]}
        resourceType="material"
      />,
    );

    expect(screen.getByText('Print material labels')).toBeInTheDocument();
    expect(screen.getByText(/M3 Gewindeeinsatz/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Box label \(62 × 29 mm\)/i }));

    await waitFor(() => {
      expect(smallPartsApi.printLabels).toHaveBeenCalledWith({
        small_part_ids: [7, 8],
        template: 'box_62x29',
        monochrome: false,
      });
    });
    expect(api.printSpoolLabels).not.toHaveBeenCalled();
  });
});

it('exports selected fields as a 600 dpi PNG while preserving material sheet positions', async () => {
  vi.mocked(smallPartsApi.printLabels).mockResolvedValue(new Blob(['png'], { type: 'image/png' }));
  render(<LabelTemplatePickerModal isOpen onClose={vi.fn()} availableMaterials={MATERIALS}
    initialSelectedIds={[7]} resourceType="material" />);
  fireEvent.click(screen.getByRole('checkbox', { name: /Brand/i }));
  selectComboboxOption(screen.getByRole('combobox', { name: /Output/i }), 'PNG / ZIP');
  selectComboboxOption(screen.getByRole('combobox', { name: /Resolution/i }), '600 dpi');
  fireEvent.change(screen.getByRole('spinbutton', { name: /Start position.*L7160/i }), { target: { value: '21' } });
  fireEvent.click(screen.getByRole('button', { name: /Avery L7160/i }));
  await waitFor(() => expect(smallPartsApi.printLabels).toHaveBeenCalledWith(expect.objectContaining({
    small_part_ids: [7], template: 'avery_l7160', start_position: 21, format: 'png', dpi: 600,
    fields: expect.not.arrayContaining(['brand']),
  })));
});

it('requests an authenticated preview for one selected resource with the chosen fields', async () => {
  render(<LabelTemplatePickerModal isOpen onClose={vi.fn()} availableSpools={SPOOLS} initialSelectedIds={[2, 1]} />);
  fireEvent.click(screen.getByRole('checkbox', { name: /Brand/i }));
  await waitFor(() => expect(api.previewLabels).toHaveBeenCalledWith('inventory', expect.objectContaining({
    spool_ids: [1], template: 'box_40x30', fields: expect.not.arrayContaining(['brand']),
  })));
  await waitFor(() => expect(screen.getByRole('img', { name: /Label preview/i })).toHaveAttribute('src', 'blob:mock'));
});
