/**
 * Tests for the SpoolFormModal weightTouched behavior.
 *
 * Verifies that weight_used is only included in the PATCH payload when the user
 * explicitly changes the remaining weight field. This prevents stale React Query
 * cache values from overwriting usage-tracked weight data on the backend.
 */

import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, fireEvent } from '@testing-library/react';
import { render, selectComboboxOption } from '../utils';
import { SpoolFormModal } from '../../components/SpoolFormModal';
import type { InventorySpool } from '../../api/client';

// Mock the API client
vi.mock('../../api/client', () => ({
  getAuthSessionId: () => 0,
  subscribeAuthSession: () => () => {},
  api: {
    getSettings: vi.fn().mockResolvedValue({}),
    getUiFlags: vi.fn().mockResolvedValue({}),
    getAuthStatus: vi.fn().mockResolvedValue({ auth_enabled: false }),
    getCloudStatus: vi.fn().mockResolvedValue({ is_authenticated: false }),
    getFilamentPresets: vi.fn().mockResolvedValue([]),
    getPresetNozzleRange: vi.fn().mockResolvedValue({ nozzle_temp_min: null, nozzle_temp_max: null }),
    getSpoolCatalog: vi.fn().mockResolvedValue([]),
    getLocations: vi.fn().mockResolvedValue([]),
    getColorCatalog: vi.fn().mockResolvedValue([]),
    getLocalPresets: vi.fn().mockResolvedValue({ filament: [] }),
    getBuiltinFilaments: vi.fn().mockResolvedValue([]),
    getPrinters: vi.fn().mockResolvedValue([]),
    getSlicerPrinterModels: vi.fn().mockResolvedValue({ 'Bambu Lab P2S': 'P2S', 'Bambu Lab X1 Carbon': 'X1C' }),
    getSpoolFilamentPresets: vi.fn().mockResolvedValue([]),
    saveSpoolFilamentPresets: vi.fn().mockResolvedValue([]),
    getSpoolmanFilamentPresets: vi.fn().mockResolvedValue([]),
    saveSpoolmanFilamentPresets: vi.fn().mockResolvedValue([]),
    getSpoolUsageHistory: vi.fn().mockResolvedValue([]),
    createSpool: vi.fn().mockResolvedValue({ id: 99 }),
    bulkCreateSpools: vi.fn().mockResolvedValue([{ id: 99 }, { id: 100 }]),
    createSpoolmanInventorySpool: vi.fn().mockResolvedValue({ id: 88 }),
    updateSpool: vi.fn().mockResolvedValue({ id: 1 }),
    saveSpoolKProfiles: vi.fn().mockResolvedValue([]),
    saveSpoolmanKProfiles: vi.fn().mockResolvedValue([]),
    updateSpoolmanInventorySpool: vi.fn().mockResolvedValue({ id: 42 }),
    bulkCreateSpoolmanInventorySpools: vi.fn().mockResolvedValue({
      created: [{ id: 1, material: 'PLA' }],
      requested_count: 1,
      failed_count: 0,
    }),
    getSpoolmanInventoryFilaments: vi.fn().mockResolvedValue([]),
    getAssignments: vi.fn().mockResolvedValue([]),
    getSpoolmanSlotAssignments: vi.fn().mockResolvedValue([]),
    unassignSpool: vi.fn().mockResolvedValue({}),
    unassignSpoolmanSlot: vi.fn().mockResolvedValue({}),
  },
  ApiError: class ApiError extends Error {
    status: number;
    constructor(message: string, status: number) {
      super(message);
      this.status = status;
    }
  },
}));

vi.mock('../../api/procurement', () => ({
  suppliersApi: { list: vi.fn().mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 }) },
  procurementOffersApi: {
    list: vi.fn().mockResolvedValue([]),
    replace: vi.fn().mockResolvedValue([]),
  },
}));

// Mock validateForm so we can bypass validation for the create-mode test
// (editing tests pass validation naturally since the spool has material + slicer_filament)
vi.mock('../../components/spool-form/types', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../components/spool-form/types')>();
  return {
    ...actual,
    validateForm: vi.fn().mockReturnValue({ isValid: true, errors: {} }),
  };
});

// Mock the toast context
const mockShowToast = vi.fn();
vi.mock('../../contexts/ToastContext', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../contexts/ToastContext')>();
  return {
    ...actual,
    useToast: () => ({ showToast: mockShowToast }),
  };
});

import { api } from '../../api/client';
import { procurementOffersApi, suppliersApi } from '../../api/procurement';

const existingSpool: InventorySpool = {
  id: 1,
  material: 'PLA',
  subtype: 'Basic',
  brand: 'Polymaker',
  color_name: 'Red',
  rgba: 'FF0000FF',
  extra_colors: null,
  effect_type: null,
  label_weight: 1000,
  core_weight: 250,
  core_weight_catalog_id: null,
  weight_used: 300,
  slicer_filament: 'GFL99',
  slicer_filament_name: 'Generic PLA',
  nozzle_temp_min: null,
  nozzle_temp_max: null,
  note: null,
  added_full: null,
  last_used: null,
  encode_time: null,
  tag_uid: null,
  tray_uuid: null,
  data_origin: null,
  tag_type: null,
  archived_at: null,
  created_at: '2025-01-01T00:00:00Z',
  updated_at: '2025-01-01T00:00:00Z',
  k_profiles: [],
};

describe('SpoolFormModal weightTouched', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(suppliersApi.list).mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 });
    vi.mocked(procurementOffersApi.list).mockResolvedValue([]);
    vi.mocked(procurementOffersApi.replace).mockResolvedValue([]);
  });

  it.each([false, true])('updates drying date in inventory mode %s', async (spoolmanMode) => {
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="edit" currencySymbol="$"
      spoolmanMode={spoolmanMode} spool={{ ...existingSpool, last_dried_at: '2026-10-30T12:00:00Z', last_dried_temp: 65, last_dried_hours: 8 }} />);
    const date = await screen.findByLabelText('Last dried');
    expect(screen.getByText('65 °C · 8 h')).toBeInTheDocument();
    fireEvent.click(date);
    fireEvent.click(screen.getByRole('button', { name: 'Next month' }));
    fireEvent.click(screen.getByRole('button', { name: /November 10, 2026/i }));
    fireEvent.change(screen.getByLabelText('Time'), { target: { value: '10:00' } });
    expect(screen.queryByText('65 °C · 8 h')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^save$/i }));
    const update = spoolmanMode ? api.updateSpoolmanInventorySpool : api.updateSpool;
    await waitFor(() => expect(update).toHaveBeenCalledWith(1, expect.objectContaining({
      last_dried_at: new Date('2026-11-10T10:00').toISOString(),
    })));
  });

  it.each([false, true])('clears only the tray UUID in inventory mode %s', async (spoolmanMode) => {
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="edit" currencySymbol="$"
      spoolmanMode={spoolmanMode} spool={{ ...existingSpool, tag_uid: '04A1B2C3', tray_uuid: 'A'.repeat(32) }} />);
    fireEvent.click(await screen.findByRole('button', { name: /Clear Tray UUID/i }));
    await waitFor(() => expect(spoolmanMode ? api.updateSpoolmanInventorySpool : api.updateSpool)
      .toHaveBeenCalledWith(1, { tray_uuid: null }));
  });

  it('allows clearing an RFID association carried only by a tray UUID', async () => {
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="edit" currencySymbol="$"
      spool={{ ...existingSpool, tray_uuid: 'A'.repeat(32) }} />);
    const clear = await screen.findByRole('button', { name: /Clear RFID Tag/i });
    expect(clear).toBeEnabled();
    fireEvent.click(clear);
    await waitFor(() => expect(api.updateSpool).toHaveBeenCalledWith(1,
      { tag_uid: null, tray_uuid: null, tag_type: null, data_origin: null }));
  });

  it('edits a native Spoolman tare without stamping untouched inherited tare', async () => {
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="edit" currencySymbol="$" spoolmanMode
      spool={{ ...existingSpool, core_weight: 180 }} />);
    const tare = await screen.findByDisplayValue('180');
    fireEvent.change(tare, { target: { value: '0' } });
    fireEvent.click(screen.getByRole('button', { name: /^Save$/i }));
    await waitFor(() => expect(api.updateSpoolmanInventorySpool).toHaveBeenCalledWith(1,
      expect.objectContaining({ core_weight: 0 })));
  });

  it('shows supplier assignment controls when adding a local spool', async () => {
    vi.mocked(suppliersApi.list).mockResolvedValue({
      items: [{
        id: 10,
        name: 'Filament World',
        contact_name: null,
        email: null,
        phone: null,
        website: null,
        address_line1: null,
        address_line2: null,
        postal_code: null,
        city: null,
        country_code: null,
        customer_number: null,
        payment_terms: null,
        default_lead_time_days: 7,
        internal_notes: null,
        is_active: true,
        created_at: '2025-01-01T00:00:00Z',
        updated_at: '2025-01-01T00:00:00Z',
      }],
      total: 1,
      limit: 50,
      offset: 0,
    });

    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        mode="create"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Add Spool' })).toBeInTheDocument();
    });

    expect(screen.getByText('Procurement')).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Add procurement source' })).toBeInTheDocument();
  });

  it('excludes weight_used from PATCH when editing without changing weight', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={existingSpool}
        mode="edit"
        currencySymbol="$"
      />
    );

    // Wait for the modal to render with the edit title
    await waitFor(() => {
      expect(screen.getByText('Edit Spool')).toBeInTheDocument();
    });

    // Click Save without touching the weight field
    const saveButton = screen.getByRole('button', { name: /save/i });
    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(api.updateSpool).toHaveBeenCalledTimes(1);
    });

    const [spoolId, payload] = vi.mocked(api.updateSpool).mock.calls[0];
    expect(spoolId).toBe(1);
    // weight_used must NOT be present in the payload
    expect(payload).not.toHaveProperty('weight_used');
    // Other fields should still be present
    expect(payload).toHaveProperty('material', 'PLA');
    expect(payload).toHaveProperty('label_weight', 1000);
  });

  it('does not replace existing procurement offers when they were not edited', async () => {
    vi.mocked(procurementOffersApi.list).mockResolvedValue([{
      id: 77,
      supplier_id: 10,
      supplier_sku: 'PLA-RED',
      purchase_url: '',
      package_quantity: '1',
      package_unit_code: 'KGM',
      minimum_order_quantity: '1',
      lead_time_days: null,
      net_price: '12',
      gross_price: '14.28',
      is_preferred: true,
      is_active: true,
    }]);

    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={existingSpool}
        mode="edit"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(procurementOffersApi.list).toHaveBeenCalledWith({
        kind: 'filament',
        material: 'PLA',
        subtype: 'Basic',
        brand: 'Polymaker',
        color_name: 'Red',
      });
    });

    fireEvent.click(screen.getByRole('button', { name: /save/i }));

    await waitFor(() => {
      expect(api.updateSpool).toHaveBeenCalledTimes(1);
    });
    expect(procurementOffersApi.replace).not.toHaveBeenCalled();
  });

  it('includes weight_used in PATCH when editing and changing remaining weight', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={existingSpool}
        mode="edit"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByText('Edit Spool')).toBeInTheDocument();
    });

    // The remaining weight is (label_weight - weight_used) = 1000 - 300 = 700.
    // The input is a number input displaying 700. Find it by its displayed value.
    const remainingInput = screen.getByDisplayValue('700');
    expect(remainingInput).toBeInTheDocument();

    // Change the remaining weight from 700 to 500 (weight_used becomes 1000 - 500 = 500)
    fireEvent.change(remainingInput, { target: { value: '500' } });
    // Blur triggers updateField('weight_used', ...) which sets weightTouched
    fireEvent.blur(remainingInput);

    // Click Save
    const saveButton = screen.getByRole('button', { name: /save/i });
    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(api.updateSpool).toHaveBeenCalledTimes(1);
    });

    const [spoolId, payload] = vi.mocked(api.updateSpool).mock.calls[0];
    expect(spoolId).toBe(1);
    // weight_used MUST be present since the user changed the weight
    expect(payload).toHaveProperty('weight_used', 500);
  });

  it('includes weight_used when creating a new spool', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        currencySymbol="$"
      />
    );

    // Wait for the modal to render with the create title
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Add Spool' })).toBeInTheDocument();
    });

    // Click the submit button (validation is mocked to always pass).
    // The default form data has weight_used=0, and for create mode the condition
    //   if (!isEditing || weightTouched) { data.weight_used = formData.weight_used; }
    // always includes weight_used since isEditing is false.
    // The submit button also says "Add Spool" — use getAllByText and pick the button.
    const addButtons = screen.getAllByRole('button', { name: /add spool/i });
    const submitButton = addButtons.find(btn => btn.tagName === 'BUTTON' && btn.querySelector('svg.lucide-save'));
    expect(submitButton).toBeTruthy();
    fireEvent.click(submitButton!);

    await waitFor(() => {
      expect(api.createSpool).toHaveBeenCalledTimes(1);
    });

    const [payload] = vi.mocked(api.createSpool).mock.calls[0];
    // weight_used MUST be included for new spools (default value 0)
    expect(payload).toHaveProperty('weight_used', 0);
  });

  it('preserves core_weight_catalog_id when editing other fields', async () => {
    const spoolWithCatalogId: InventorySpool = {
      ...existingSpool,
      core_weight_catalog_id: 5,
    };

    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={spoolWithCatalogId}
        mode="edit"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByText('Edit Spool')).toBeInTheDocument();
    });

    // Change the note field (unrelated to catalog ID)
    const noteInputs = screen.getAllByPlaceholderText(/note/i);
    expect(noteInputs.length).toBeGreaterThan(0);
    fireEvent.change(noteInputs[0], { target: { value: 'Updated note' } });

    // Click Save
    const saveButton = screen.getByRole('button', { name: /save/i });
    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(api.updateSpool).toHaveBeenCalledTimes(1);
    });

    const [spoolId, payload] = vi.mocked(api.updateSpool).mock.calls[0];
    expect(spoolId).toBe(1);
    // core_weight_catalog_id MUST be preserved when editing other fields
    expect(payload).toHaveProperty('core_weight_catalog_id', 5);
    // Other changes should also be present
    expect(payload).toHaveProperty('note', 'Updated note');
  });

  it('includes core_weight_catalog_id when selecting from catalog', async () => {
    const mockCatalog = [
      { id: 1, name: 'Generic 250g', weight: 250 },
      { id: 2, name: 'Bambu Lab 250g', weight: 250 },
      { id: 3, name: 'Standard 300g', weight: 300 },
    ];

    vi.mocked(api.getSpoolCatalog).mockResolvedValue(mockCatalog);

    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Add Spool' })).toBeInTheDocument();
    });

    // Wait for catalog to load
    await waitFor(() => {
      expect(api.getSpoolCatalog).toHaveBeenCalled();
    });

    // Click on the empty spool weight field to open dropdown
    const weightInputs = screen.getAllByPlaceholderText(/search/i);
    const weightPicker = weightInputs.find(input =>
      input.getAttribute('placeholder')?.toLowerCase().includes('spool')
    );
    expect(weightPicker).toBeTruthy();
    fireEvent.focus(weightPicker!);

    // Click on "Bambu Lab 250g" option
    const bambuOption = await screen.findByText('Bambu Lab 250g');
    fireEvent.click(bambuOption);

    // Click the add spool button
    const addButtons = screen.getAllByRole('button', { name: /add spool/i });
    const submitButton = addButtons.find(btn => btn.tagName === 'BUTTON' && btn.querySelector('svg.lucide-save'));
    expect(submitButton).toBeTruthy();
    fireEvent.click(submitButton!);

    await waitFor(() => {
      expect(api.createSpool).toHaveBeenCalledTimes(1);
    });

    const [payload] = vi.mocked(api.createSpool).mock.calls[0];
    // Both weight AND catalog ID should be sent
    expect(payload).toHaveProperty('core_weight', 250);
    expect(payload).toHaveProperty('core_weight_catalog_id', 2); // ID of "Bambu Lab 250g"
  });

  it('preserves cost_per_kg when editing spool', async () => {
    const spoolWithCost: InventorySpool = {
      ...existingSpool,
      cost_per_kg: 25.50,
    };

    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={spoolWithCost}
        mode="edit"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByText('Edit Spool')).toBeInTheDocument();
    });

    // Click Save without changing cost
    const saveButton = screen.getByRole('button', { name: /save/i });
    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(api.updateSpool).toHaveBeenCalledTimes(1);
    });

    const [spoolId, payload] = vi.mocked(api.updateSpool).mock.calls[0];
    expect(spoolId).toBe(1);
    // cost_per_kg should be preserved in the update payload
    expect(payload).toHaveProperty('cost_per_kg', 25.50);
  });

  it('sends null cost_per_kg when spool has no cost', async () => {
    const spoolWithoutCost: InventorySpool = {
      ...existingSpool,
      cost_per_kg: null,
    };

    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={spoolWithoutCost}
        mode="edit"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByText('Edit Spool')).toBeInTheDocument();
    });

    const saveButton = screen.getByRole('button', { name: /save/i });
    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(api.updateSpool).toHaveBeenCalledTimes(1);
    });

    const [, payload] = vi.mocked(api.updateSpool).mock.calls[0];
    // cost_per_kg should be null when not set
    expect(payload).toHaveProperty('cost_per_kg', null);
  });

  it.each([
    { spoolmanMode: false, code: 'GFS02', name: 'Bambu Support For PLA', material: 'PLA' },
    { spoolmanMode: true, code: 'GFS03', name: 'Bambu Support For PA/PET', material: 'PA' },
    { spoolmanMode: false, code: 'GFS05', name: 'Bambu Support For PLA/PETG', material: 'PETG' },
  ])('saves the Bambu support variant for $name', async ({ spoolmanMode, code, name, material }) => {
    vi.mocked(api.getBuiltinFilaments).mockResolvedValueOnce([{ filament_id: code, name }]);
    render(
      <SpoolFormModal
        isOpen
        onClose={vi.fn()}
        spool={existingSpool}
        mode="edit"
        spoolmanMode={spoolmanMode}
        currencySymbol="$"
      />
    );

    const input = await screen.findByPlaceholderText('Search filament presets...');
    fireEvent.focus(input);
    fireEvent.click(await screen.findByRole('button', { name, exact: true }));
    fireEvent.click(screen.getByRole('button', { name: 'Save', exact: true }));

    const saveSpool = spoolmanMode ? api.updateSpoolmanInventorySpool : api.updateSpool;
    await waitFor(() => {
      expect(saveSpool).toHaveBeenCalledWith(
        existingSpool.id,
        expect.objectContaining({
          brand: 'Bambu',
          material,
          subtype: 'Support',
          slicer_filament: code,
          slicer_filament_name: name,
        }),
      );
    });
  });

  it('preserves the material when saving a legacy PLA-CF spool', async () => {
    vi.mocked(api.getBuiltinFilaments).mockResolvedValueOnce([
      { filament_id: 'GFS00', name: 'Bambu Support W' },
      { filament_id: 'GFA50', name: 'Bambu PLA-CF' },
    ]);
    render(
      <SpoolFormModal
        isOpen
        onClose={vi.fn()}
        spool={{
          ...existingSpool,
          material: 'PLA-CF',
          slicer_filament: 'GFS00',
          slicer_filament_name: 'Bambu PLA-CF',
        }}
        mode="edit"
        currencySymbol="$"
      />
    );

    await screen.findByDisplayValue('Bambu PLA-CF');
    fireEvent.click(screen.getByRole('button', { name: /save/i }));

    await waitFor(() => {
      expect(api.updateSpool).toHaveBeenCalledWith(
        existingSpool.id,
        expect.objectContaining({ slicer_filament: 'GFA50', slicer_filament_name: 'Bambu PLA-CF' }),
      );
    });
  });

  it('normalizes a malformed legacy rgba on edit-form load so PATCH is not rejected (#1055)', async () => {
    // #1055 regression guard: a spool with a legacy 7-char rgba (e.g. 'FFFFFFF')
    // was editable in the UI but any save 422'd because SpoolUpdate now enforces
    // the 8-char pattern. The form must sanitize the loaded value to a valid
    // default so users can edit unrelated fields without being forced to fix
    // a color they may not even have noticed was broken.
    const spoolWithBadRgba: InventorySpool = {
      ...existingSpool,
      rgba: 'FFFFFFF', // 7 chars — the exact #1055 trigger pattern
    };

    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={spoolWithBadRgba}
        mode="edit"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByText('Edit Spool')).toBeInTheDocument();
    });

    const saveButton = screen.getByRole('button', { name: /save/i });
    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(api.updateSpool).toHaveBeenCalledTimes(1);
    });

    const [, payload] = vi.mocked(api.updateSpool).mock.calls[0];
    // The PATCH payload must carry a valid 8-char rgba — never the raw 7-char
    // value loaded from the stale DB row.
    expect(payload).toHaveProperty('rgba');
    expect(typeof (payload as { rgba: unknown }).rgba).toBe('string');
    expect((payload as { rgba: string }).rgba).toMatch(/^[0-9A-Fa-f]{8}$/);
  });

  it('preserves a valid existing rgba on edit (no forced default)', async () => {
    // Sanity: the normalization only kicks in for malformed values. A valid
    // 8-char rgba must round-trip untouched so untouched edits don't quietly
    // reset a user's chosen color.
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={existingSpool} // rgba = 'FF0000FF' (valid)
        mode="edit"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByText('Edit Spool')).toBeInTheDocument();
    });

    const saveButton = screen.getByRole('button', { name: /save/i });
    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(api.updateSpool).toHaveBeenCalledTimes(1);
    });

    const [, payload] = vi.mocked(api.updateSpool).mock.calls[0];
    expect((payload as { rgba: string }).rgba).toBe('FF0000FF');
  });

  it('shows warning toast on partial bulk-create in Spoolman mode (T1/partial)', async () => {
    vi.mocked(api.bulkCreateSpoolmanInventorySpools).mockResolvedValueOnce({
      created: [{ id: 1, material: 'PLA' } as InventorySpool],
      requested_count: 3,
      failed_count: 2,
    });

    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        mode="create"
        currencySymbol="$"
        spoolmanMode={true}
      />
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Add Spool' })).toBeInTheDocument();
    });

    // Enable Quick Add mode so the quantity field appears
    fireEvent.click(screen.getByText('Quick Add (Stock)'));
    expect(screen.getByRole('switch', { name: 'Quick Add (Stock)' })).toBeChecked();

    // Set quantity to 3 (triggers bulkCreateMutation instead of createMutation)
    const quantityContainer = screen.getByText('Quantity').closest('div');
    const quantityInput = quantityContainer?.querySelector('input[type="number"]');
    expect(quantityInput).toBeTruthy();
    fireEvent.change(quantityInput!, { target: { value: '3' } });

    // Click the submit button
    const addButtons = screen.getAllByRole('button', { name: /add spool/i });
    const submitButton = addButtons.find(btn => btn.tagName === 'BUTTON' && btn.querySelector('svg.lucide-save'));
    expect(submitButton).toBeTruthy();
    fireEvent.click(submitButton!);

    await waitFor(() => {
      expect(api.bulkCreateSpoolmanInventorySpools).toHaveBeenCalledTimes(1);
    });

    // Should show a warning toast for partial failure (1 created, 2 failed, 3 requested)
    expect(mockShowToast).toHaveBeenCalledWith(
      expect.stringContaining('1 of 3'),
      'warning',
    );
  });

  it('shows success toast on full bulk-create success in Spoolman mode (T1/success)', async () => {
    vi.mocked(api.bulkCreateSpoolmanInventorySpools).mockResolvedValueOnce({
      created: [
        { id: 1, material: 'PLA' } as InventorySpool,
        { id: 2, material: 'PLA' } as InventorySpool,
        { id: 3, material: 'PLA' } as InventorySpool,
      ],
      requested_count: 3,
      failed_count: 0,
    });

    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        mode="create"
        currencySymbol="$"
        spoolmanMode={true}
      />
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Add Spool' })).toBeInTheDocument();
    });

    // Enable Quick Add mode so the quantity field appears
    fireEvent.click(screen.getByText('Quick Add (Stock)'));
    expect(screen.getByRole('switch', { name: 'Quick Add (Stock)' })).toBeChecked();

    // Set quantity to 3
    const quantityContainer = screen.getByText('Quantity').closest('div');
    const quantityInput = quantityContainer?.querySelector('input[type="number"]');
    expect(quantityInput).toBeTruthy();
    fireEvent.change(quantityInput!, { target: { value: '3' } });

    // Click the submit button
    const addButtons = screen.getAllByRole('button', { name: /add spool/i });
    const submitButton = addButtons.find(btn => btn.tagName === 'BUTTON' && btn.querySelector('svg.lucide-save'));
    expect(submitButton).toBeTruthy();
    fireEvent.click(submitButton!);

    await waitFor(() => {
      expect(api.bulkCreateSpoolmanInventorySpools).toHaveBeenCalledTimes(1);
    });

    // Should show a success toast listing the count of created spools
    expect(mockShowToast).toHaveBeenCalledWith(
      expect.stringContaining('3'),
      'success',
    );
  });

  it('displays correct catalog name when duplicates exist', async () => {
    const spoolWithCatalogId: InventorySpool = {
      ...existingSpool,
      core_weight: 250,
      core_weight_catalog_id: 2, // "Bambu Lab 250g", not the first match
    };

    const mockCatalog = [
      { id: 1, name: 'Generic 250g', weight: 250 },
      { id: 2, name: 'Bambu Lab 250g', weight: 250 },
      { id: 3, name: 'Standard 300g', weight: 300 },
    ];

    vi.mocked(api.getSpoolCatalog).mockResolvedValue(mockCatalog);

    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={spoolWithCatalogId}
        mode="edit"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByText('Edit Spool')).toBeInTheDocument();
    });

    // Wait for catalog to load
    await waitFor(() => {
      expect(api.getSpoolCatalog).toHaveBeenCalled();
    });

    // Should display "Bambu Lab 250g" (by ID), not "Generic 250g" (first match by weight)
    await waitFor(() => {
      const weightInputs = screen.getAllByDisplayValue(/250|Bambu/i);
      const bambuFound = weightInputs.some(input =>
        input.value === 'Bambu Lab 250g' || input.getAttribute('value') === 'Bambu Lab 250g'
      );
      expect(bambuFound).toBeTruthy();
    });
  });
});

describe('SpoolFormModal Spoolman K-profile support', () => {
  const spoolmanSpool: InventorySpool = {
    ...{
      id: 42,
      material: 'PLA',
      subtype: 'Basic',
      brand: 'BrandX',
      color_name: 'Black',
      rgba: '000000FF',
      label_weight: 1000,
      core_weight: 250,
      core_weight_catalog_id: null,
      weight_used: 200,
      slicer_filament: '',
      slicer_filament_name: '',
      nozzle_temp_min: null,
      nozzle_temp_max: null,
      note: null,
      added_full: null,
      last_used: null,
      encode_time: null,
      tag_uid: null,
      tray_uuid: null,
      data_origin: 'spoolman',
      tag_type: 'spoolman',
      archived_at: null,
      created_at: '2025-01-01T00:00:00Z',
      updated_at: '2025-01-01T00:00:00Z',
      k_profiles: [],
    },
  } as InventorySpool;

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows PA Profile tab for Spoolman spools in non-quickAdd mode', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={spoolmanSpool}
        mode="edit"
        currencySymbol="$"
        spoolmanMode={true}
      />
    );

    await waitFor(() => {
      expect(screen.getByText('Edit Spool')).toBeInTheDocument();
    });

    // PA Profile tab should be visible in Spoolman mode
    expect(screen.getByText('Printer profiles')).toBeInTheDocument();
  });

  it('calls saveSpoolmanKProfiles (not saveSpoolKProfiles) on update in Spoolman mode', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={spoolmanSpool}
        mode="edit"
        currencySymbol="$"
        spoolmanMode={true}
      />
    );

    await waitFor(() => {
      expect(screen.getByText('Edit Spool')).toBeInTheDocument();
    });

    const saveButton = screen.getByRole('button', { name: /save/i });
    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(api.updateSpoolmanInventorySpool).toHaveBeenCalledTimes(1);
    });

    // saveSpoolmanKProfiles is always called on update (even with empty list)
    await waitFor(() => {
      expect(api.saveSpoolmanKProfiles).toHaveBeenCalledWith(42, []);
    });
    expect(api.saveSpoolKProfiles).not.toHaveBeenCalled();
  });
});

// T2: SpoolmanFilamentPicker integration with SpoolFormModal

vi.mock('../../components/spool-form/SpoolmanFilamentPicker', () => ({
  SpoolmanFilamentPicker: ({ onSelect, selectedId }: { onSelect: (f: unknown) => void; selectedId: number | null; isLoading: boolean; filaments: unknown[] }) => {
    return (
      <div>
        <span data-testid="picker-selected-id">{selectedId ?? 'none'}</span>
        <button data-testid="picker-select-btn" onClick={() => onSelect({
          id: 7,
          name: 'PLA Basic',
          material: 'PLA',
          color_hex: 'FF0000',
          color_name: 'Red',
          weight: 1000,
          spool_weight: 196,
          vendor: { id: 1, name: 'Bambu Lab' },
        })}>
          Select Filament
        </button>
        <button data-testid="picker-product-name" onClick={() => onSelect({
          id: 8,
          name: 'Matte Scarlet Red',
          material: 'PLA',
          subtype: 'Matte',
          color_hex: 'AA1100',
          color_name: 'Scarlet Red',
          weight: 1000,
        })}>Select product-style filament</button>
      </div>
    );
  },
}));

describe('SpoolFormModal — SpoolmanFilamentPicker integration (T2)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders SpoolmanFilamentPicker in Spoolman create mode', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        currencySymbol="$"
        spoolmanMode={true}
      />
    );

    await waitFor(() => {
      expect(screen.getByTestId('picker-select-btn')).toBeInTheDocument();
    });
  });

  it('does NOT render SpoolmanFilamentPicker in local inventory mode', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        currencySymbol="$"
        spoolmanMode={false}
      />
    );

    await waitFor(() => {
      expect(screen.queryByTestId('picker-select-btn')).not.toBeInTheDocument();
    });
  });

  it('prefills form fields when a filament is selected from the picker', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        currencySymbol="$"
        spoolmanMode={true}
      />
    );

    await waitFor(() => {
      expect(screen.getByTestId('picker-select-btn')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByTestId('picker-select-btn'));

    // After selection, the picker should reflect the selected ID
    await waitFor(() => {
      expect(screen.getByTestId('picker-selected-id').textContent).toBe('7');
    });
  });

  it('uses the catalog subtype and colour when importing a product-style name', async () => {
    render(<SpoolFormModal isOpen onClose={vi.fn()} currencySymbol="$" spoolmanMode />);
    fireEvent.click(await screen.findByTestId('picker-product-name'));
    fireEvent.click(screen.getByRole('button', { name: /save|add spool/i }));
    await waitFor(() => {
      expect(api.createSpoolmanInventorySpool).toHaveBeenCalledWith(expect.objectContaining({
        spoolman_filament_id: 8, subtype: 'Matte', color_name: 'Scarlet Red',
      }));
    });
  });

  it('includes spoolman_filament_id in the submit payload when a filament is pre-selected', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        currencySymbol="$"
        spoolmanMode={true}
        spoolsQueryKey={['spoolman-spools']}
      />
    );

    await waitFor(() => {
      expect(screen.getByTestId('picker-select-btn')).toBeInTheDocument();
    });

    // Select a filament
    fireEvent.click(screen.getByTestId('picker-select-btn'));

    // Submit the form
    const saveButton = screen.getByRole('button', { name: /save|add spool/i });
    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(api.createSpoolmanInventorySpool).toHaveBeenCalledTimes(1);
    });

    const callArg = vi.mocked(api.createSpoolmanInventorySpool).mock.calls[0][0] as Record<string, unknown>;
    expect(callArg.spoolman_filament_id).toBe(7);
  });

  it('clears spoolman_filament_id and shows unlink toast when user edits a linked field', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        currencySymbol="$"
        spoolmanMode={true}
      />
    );

    await waitFor(() => {
      expect(screen.getByTestId('picker-select-btn')).toBeInTheDocument();
    });

    // Select a filament from the catalog picker
    fireEvent.click(screen.getByTestId('picker-select-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('picker-selected-id').textContent).toBe('7');
    });

    // Manually edit the color_name field (a linked field)
    const colorNameInput = screen.getByPlaceholderText('Jade White, Fire Red...');
    fireEvent.change(colorNameInput, { target: { value: 'Custom Blue' } });

    // spoolman_filament_id must be cleared (picker shows 'none')
    await waitFor(() => {
      expect(screen.getByTestId('picker-selected-id').textContent).toBe('none');
    });

    // Unlink toast must have been shown
    expect(mockShowToast).toHaveBeenCalledWith(
      expect.stringContaining('catalog link'),
      'info',
    );
  });
});

describe('SpoolFormModal — Unassign button (#1336)', () => {
  const spoolmanSpool: InventorySpool = {
    id: 42,
    material: 'PLA',
    subtype: 'Basic',
    brand: 'BrandX',
    color_name: 'Black',
    rgba: '000000FF',
    extra_colors: null,
    effect_type: null,
    label_weight: 1000,
    core_weight: 250,
    core_weight_catalog_id: null,
    weight_used: 200,
    slicer_filament: '',
    slicer_filament_name: '',
    nozzle_temp_min: null,
    nozzle_temp_max: null,
    note: null,
    added_full: null,
    last_used: null,
    encode_time: null,
    tag_uid: null,
    tray_uuid: null,
    data_origin: 'spoolman',
    tag_type: 'spoolman',
    archived_at: null,
    created_at: '2025-01-01T00:00:00Z',
    updated_at: '2025-01-01T00:00:00Z',
    cost_per_kg: null,
    last_scale_weight: null,
    last_weighed_at: null,
    category: null,
    low_stock_threshold_pct: null,
    k_profiles: [],
  } as InventorySpool;

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('enables Unassign in Spoolman mode when a spoolman_slot_assignment exists for the spool', async () => {
    vi.mocked(api.getSpoolmanSlotAssignments).mockResolvedValueOnce([
      {
        printer_id: 1,
        printer_name: 'Test Printer',
        ams_id: 0,
        tray_id: 2,
        spoolman_spool_id: 42,
        ams_label: 'AMS 1',
      },
    ]);

    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={spoolmanSpool}
        mode="edit"
        currencySymbol="$"
        spoolmanMode={true}
      />
    );

    const unassignBtn = await screen.findByRole('button', { name: /unassign/i });
    await waitFor(() => {
      expect(unassignBtn).not.toBeDisabled();
    });

    fireEvent.click(unassignBtn);

    await waitFor(() => {
      expect(api.unassignSpoolmanSlot).toHaveBeenCalledWith(42);
    });
    expect(api.unassignSpool).not.toHaveBeenCalled();
  });

  it('keeps Unassign disabled in Spoolman mode when no slot assignment exists', async () => {
    vi.mocked(api.getSpoolmanSlotAssignments).mockResolvedValueOnce([]);

    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={spoolmanSpool}
        mode="edit"
        currencySymbol="$"
        spoolmanMode={true}
      />
    );

    const unassignBtn = await screen.findByRole('button', { name: /unassign/i });
    // Wait one tick for the (empty) query result to settle so the disabled state is final.
    await waitFor(() => {
      expect(api.getSpoolmanSlotAssignments).toHaveBeenCalled();
    });
    expect(unassignBtn).toBeDisabled();
  });
});

describe('SpoolFormModal locationIdTouched', () => {
  /**
   * Regression tests for the round-trip bug: saving the edit modal without
   * touching the Storage Location field must NOT include location_id in
   * the PATCH payload, so Spoolman's location field is never overwritten with
   * a stale cached value.
   */
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getLocations).mockResolvedValue([
      { id: 1, name: 'IKEAREGAL', identifier: null, spool_count: 1, created_at: '', updated_at: '' },
      { id: 2, name: 'Shelf B', identifier: null, spool_count: 0, created_at: '', updated_at: '' },
    ]);
  });

  const spoolWithStorageLocation: InventorySpool = {
    ...existingSpool,
    storage_location: 'IKEAREGAL',
    location_id: 1,
  };

  it('excludes storage_location from PATCH when editing without changing it', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={spoolWithStorageLocation}
        mode="edit"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByText('Edit Spool')).toBeInTheDocument();
    });

    // Save without touching the storage location field
    const saveButton = screen.getByRole('button', { name: /save/i });
    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(api.updateSpool).toHaveBeenCalledTimes(1);
    });

    const [spoolId, payload] = vi.mocked(api.updateSpool).mock.calls[0];
    expect(spoolId).toBe(1);
    // storage_location must NOT be in the payload — prevents Spoolman location overwrite
    expect(payload).not.toHaveProperty('storage_location');
    expect(payload).not.toHaveProperty('location_id');
    // Other fields should still be present
    expect(payload).toHaveProperty('material', 'PLA');
  });

  it('includes location_id in PATCH when editing and changing it', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={spoolWithStorageLocation}
        mode="edit"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByText('Edit Spool')).toBeInTheDocument();
    });

    // Change storage location via the catalog dropdown
    const locationSelect = screen.getByLabelText(/storage location/i);
    selectComboboxOption(locationSelect, 'Shelf B');

    const saveButton = screen.getByRole('button', { name: /save/i });
    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(api.updateSpool).toHaveBeenCalledTimes(1);
    });

    const [spoolId, payload] = vi.mocked(api.updateSpool).mock.calls[0];
    expect(spoolId).toBe(1);
    expect(payload).toHaveProperty('location_id', 2);
    expect(payload).not.toHaveProperty('storage_location');
  });

  it('includes location_id when creating a new spool', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Add Spool' })).toBeInTheDocument();
    });

    // Submit without setting storage_location (validation is mocked to pass)
    const addButtons = screen.getAllByRole('button', { name: /add spool/i });
    const submitButton = addButtons.find(btn => btn.tagName === 'BUTTON' && btn.querySelector('svg.lucide-save'));
    expect(submitButton).toBeTruthy();
    fireEvent.click(submitButton!);

    await waitFor(() => {
      expect(api.createSpool).toHaveBeenCalledTimes(1);
    });

    const [payload] = vi.mocked(api.createSpool).mock.calls[0];
    expect(payload).toHaveProperty('location_id', null);
    expect(payload).not.toHaveProperty('storage_location');
  });
});

it('shows a selected preset product line with its subtype once on a new spool', async () => {
  vi.mocked(api.getBuiltinFilaments).mockResolvedValueOnce([{ filament_id: 'GFA01', name: 'Bambu PLA Matte' }]);
  render(<SpoolFormModal isOpen onClose={vi.fn()} mode="create" currencySymbol="$" />);
  const preset = screen.getByPlaceholderText('Search filament presets...');
  fireEvent.focus(preset);
  fireEvent.click(await screen.findByRole('button', { name: 'Bambu PLA Matte' }));

  const material = screen.getByPlaceholderText('Select material...');
  fireEvent.focus(material);
  fireEvent.change(material, { target: { value: 'PLA Matte' } });
  fireEvent.click(screen.getByRole('button', { name: /^(Use custom material: )?PLA Matte$/ }));
  expect(material).toHaveValue('PLA');
  expect(screen.getByPlaceholderText('Basic, Matte, Silk...')).toHaveValue('Matte');
});

it('splits the matching product line when the preset is selected after manual identity fields', async () => {
  vi.mocked(api.getBuiltinFilaments).mockResolvedValueOnce([{ filament_id: 'GFA01', name: 'Bambu PLA Matte' }]);
  render(<SpoolFormModal isOpen onClose={vi.fn()} mode="create" currencySymbol="$" />);

  const material = screen.getByPlaceholderText('Select material...');
  fireEvent.focus(material);
  fireEvent.change(material, { target: { value: 'PLA Matte' } });
  fireEvent.click(screen.getByRole('button', { name: /^(Use custom material: )?PLA Matte$/ }));
  const brand = screen.getByPlaceholderText('Search brand...');
  fireEvent.focus(brand);
  fireEvent.change(brand, { target: { value: 'My supplier' } });
  fireEvent.click(screen.getByRole('button', { name: 'Use "My supplier"' }));

  fireEvent.focus(screen.getByPlaceholderText('Search filament presets...'));
  fireEvent.click(await screen.findByRole('button', { name: 'Bambu PLA Matte' }));

  expect(material).toHaveValue('PLA');
  expect(brand).toHaveValue('My supplier');
  expect(screen.getByPlaceholderText('Basic, Matte, Silk...')).toHaveValue('Matte');
});

it('only replaces preset-filled identity fields when switching presets after another tab', async () => {
  vi.mocked(api.getBuiltinFilaments).mockResolvedValueOnce([
    { filament_id: 'GFA01', name: 'Bambu PLA Matte' },
    { filament_id: 'GFB01', name: 'Bambu PETG Basic' },
  ]);
  render(<SpoolFormModal isOpen onClose={vi.fn()} mode="create" currencySymbol="$" />);

  fireEvent.focus(screen.getByPlaceholderText('Search filament presets...'));
  fireEvent.click(await screen.findByRole('button', { name: 'Bambu PLA Matte' }));
  const subtype = screen.getByPlaceholderText('Basic, Matte, Silk...');
  fireEvent.focus(subtype);
  fireEvent.click(screen.getByRole('button', { name: 'Silk', exact: true }));
  fireEvent.click(screen.getByRole('button', { name: 'Printer profiles' }));
  fireEvent.click(screen.getByRole('button', { name: 'Filament Info', exact: true }));

  fireEvent.focus(screen.getByPlaceholderText('Search filament presets...'));
  fireEvent.click(await screen.findByRole('button', { name: 'Bambu PETG Basic' }));

  expect(screen.getByPlaceholderText('Select material...')).toHaveValue('PETG');
  expect(screen.getByPlaceholderText('Basic, Matte, Silk...')).toHaveValue('Silk');
});

it('creates one spool if Quick Add quantity was hidden again', async () => {
  vi.clearAllMocks();
  render(<SpoolFormModal isOpen onClose={vi.fn()} mode="create" currencySymbol="$" />);
  const quickAdd = screen.getByRole('switch', { name: 'Quick Add (Stock)' });
  fireEvent.click(quickAdd);
  fireEvent.change(screen.getByRole('spinbutton', { name: 'Quantity' }), { target: { value: '4' } });
  fireEvent.click(quickAdd);
  expect(screen.queryByRole('spinbutton', { name: 'Quantity' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Add Spool' }));
  await waitFor(() => expect(api.createSpool).toHaveBeenCalledTimes(1));
  expect(api.bulkCreateSpools).not.toHaveBeenCalled();
});

describe('SpoolFormModal copy mode', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows "Copy Spool" as the modal title when spool and mode="copy" are passed', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={existingSpool}
        mode="copy"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Copy Spool' })).toBeInTheDocument();
    });
  });

  it('calls api.createSpool (not api.updateSpool) when saving in copy mode', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={existingSpool}
        mode="copy"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Copy Spool' })).toBeInTheDocument();
    });

    // The save button label is "Copy Spool" in copy mode
    const saveBtn = screen.getAllByRole('button', { name: /copy spool/i })
      .find(btn => btn.tagName === 'BUTTON' && btn.querySelector('svg'));
    expect(saveBtn).toBeTruthy();
    fireEvent.click(saveBtn!);

    await waitFor(() => {
      expect(api.createSpool).toHaveBeenCalledTimes(1);
    });
    expect(api.updateSpool).not.toHaveBeenCalled();
  });

  it('resets the copy amount each time the modal opens', () => {
    const form = (isOpen: boolean) => (
      <SpoolFormModal isOpen={isOpen} onClose={vi.fn()} mode="copy" spool={existingSpool} currencySymbol="$" />
    );
    const { rerender } = render(form(true));
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Quantity' }), { target: { value: '3' } });
    expect(screen.getByRole('button', { name: 'Copy 3 spools' })).toBeInTheDocument();

    rerender(form(false));
    rerender(form(true));

    expect(screen.getByRole('spinbutton', { name: 'Quantity' })).toHaveValue(1);
    expect(screen.getByRole('button', { name: 'Copy Spool' })).toBeInTheDocument();
  });

  it('creates the selected number of fresh copies and copies every saved model preset', async () => {
    const map = [{ printer_model: 'P2S', slicer_filament: 'GFA00', slicer_filament_name: 'Bambu PLA Basic' }];
    const copies = [99, 100].map(id => ({ ...existingSpool, id }));
    vi.mocked(api.getSpoolFilamentPresets).mockResolvedValueOnce(map);
    vi.mocked(api.bulkCreateSpools).mockResolvedValueOnce(copies);
    const onSpoolsCreated = vi.fn();
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="copy" spool={existingSpool}
      currencySymbol="$" onSpoolsCreated={onSpoolsCreated} />);
    const quantity = screen.getByRole('spinbutton', { name: 'Quantity' });
    expect(quantity).toHaveValue(1);
    fireEvent.change(quantity, { target: { value: '2' } });
    const copy = screen.getByRole('button', { name: 'Copy 2 spools' });
    await waitFor(() => expect(copy).toBeEnabled());
    fireEvent.click(copy);

    await waitFor(() => expect(onSpoolsCreated).toHaveBeenCalledWith(copies));
    expect(api.bulkCreateSpools).toHaveBeenCalledWith(expect.objectContaining({ weight_used: 0 }), 2);
    expect(api.saveSpoolFilamentPresets).toHaveBeenCalledWith(99, map);
    expect(api.saveSpoolFilamentPresets).toHaveBeenCalledWith(100, map);
    expect(api.createSpool).not.toHaveBeenCalled();
    expect(api.updateSpool).not.toHaveBeenCalled();
  });

  it('resets weight_used to 0 in the create payload when copying a spool with non-zero usage', async () => {
    // existingSpool has weight_used: 300 — must become 0 on copy
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={existingSpool}
        mode="copy"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Copy Spool' })).toBeInTheDocument();
    });

    const saveBtn = screen.getAllByRole('button', { name: /copy spool/i })
      .find(btn => btn.tagName === 'BUTTON' && btn.querySelector('svg'));
    expect(saveBtn).toBeTruthy();
    fireEvent.click(saveBtn!);

    await waitFor(() => {
      expect(api.createSpool).toHaveBeenCalledTimes(1);
    });

    const [payload] = vi.mocked(api.createSpool).mock.calls[0];
    expect((payload as Record<string, unknown>).weight_used).toBe(0);
  });
});

// The "#<id>" affordance in the modal header (#1385) is only meaningful when
// editing an existing spool — there's no ID yet on create, and the copy path
// is producing a new spool too. Guard all three cases so a future refactor
// can't quietly start leaking the source spool's ID into the Copy modal.
describe('SpoolFormModal header spool ID (#1385)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows #<id> next to the title when editing an existing spool', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={existingSpool}
        mode="edit"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByText('Edit Spool')).toBeInTheDocument();
    });
    // existingSpool.id is 1; render as "#1" in the modal header.
    expect(screen.getByText('#1')).toBeInTheDocument();
  });

  it('does not show an ID when creating a new spool', async () => {
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Add Spool' })).toBeInTheDocument();
    });
    // No spool exists yet → header carries no "#..." token.
    expect(screen.queryByText(/^#\d+$/)).not.toBeInTheDocument();
  });

  it('does not leak the source spool ID when copying', async () => {
    // Copying produces a fresh spool — surfacing the source ID in the
    // "Copy Spool" header would mislead the user into thinking the new
    // spool inherits it.
    render(
      <SpoolFormModal
        isOpen={true}
        onClose={vi.fn()}
        spool={existingSpool}
        mode="copy"
        currencySymbol="$"
      />
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Copy Spool' })).toBeInTheDocument();
    });
    expect(screen.queryByText(/^#\d+$/)).not.toBeInTheDocument();
  });
});


describe('SpoolFormModal general preset', () => {
  const spool = {
    ...existingSpool,
    slicer_filament: 'missing-preset-id',
    slicer_filament_name: 'Saved preset from a missing list',
  };

  it.each(['', 'unsaved search text'])('keeps the saved name after dismissing search %j', async (search) => {
    vi.clearAllMocks();
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="edit" spool={spool} currencySymbol="$" />);
    const preset = screen.getByRole('textbox', { name: 'Slicer Preset' });
    expect(preset).toHaveValue(spool.slicer_filament_name);
    fireEvent.focus(preset);
    expect(preset).toHaveValue('');
    fireEvent.change(preset, { target: { value: search } });
    fireEvent.keyDown(preset, { key: 'Escape' });
    expect(preset).toHaveValue(spool.slicer_filament_name);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.updateSpool).toHaveBeenCalledWith(spool.id, expect.objectContaining({
      slicer_filament: spool.slicer_filament,
      slicer_filament_name: spool.slicer_filament_name,
    })));
  });

  it.each(['edit', 'copy'] as const)('clears the default preset code and name together in %s mode', async (mode) => {
    vi.clearAllMocks();
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode={mode} spool={spool} currencySymbol="$" />);
    fireEvent.click(screen.getByRole('button', { name: 'Remove (Slicer Preset)' }));
    expect(screen.getByRole('textbox', { name: 'Slicer Preset' })).toHaveValue('');
    const save = screen.getByRole('button', { name: mode === 'edit' ? 'Save' : 'Copy Spool' });
    await waitFor(() => expect(save).toBeEnabled());
    fireEvent.click(save);
    const cleared = expect.objectContaining({ slicer_filament: null, slicer_filament_name: null });
    await waitFor(() => {
      if (mode === 'edit') expect(api.updateSpool).toHaveBeenCalledWith(spool.id, cleared);
      else expect(api.createSpool).toHaveBeenCalledWith(cleared);
    });
  });
});

describe('SpoolFormModal model preset maps', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getSpoolFilamentPresets).mockResolvedValue([
      { printer_model: 'P2S', slicer_filament: 'GFA02', slicer_filament_name: 'P2S PLA' },
      { printer_model: 'X1C', slicer_filament: null, slicer_filament_name: null },
    ]);
  });

  it('copies the saved model map to the new spool while preserving the global preset', async () => {
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="copy" spool={existingSpool} currencySymbol="$" />);
    const copy = screen.getByRole('button', { name: 'Copy Spool' });
    await waitFor(() => expect(copy).not.toBeDisabled());
    fireEvent.click(copy);
    await waitFor(() => expect(api.saveSpoolFilamentPresets).toHaveBeenCalledWith(99, [
      { printer_model: 'P2S', slicer_filament: 'GFA02', slicer_filament_name: 'P2S PLA' },
      { printer_model: 'X1C', slicer_filament: null, slicer_filament_name: null },
    ]));
    expect(api.createSpool).toHaveBeenCalledWith(expect.objectContaining({ slicer_filament: 'GFL99' }));
  });

  it('does not replace the saved model map during an unrelated edit', async () => {
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="edit" spool={existingSpool} currencySymbol="$" />);
    await waitFor(() => expect(api.getSpoolFilamentPresets).toHaveBeenCalledWith(1));
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(api.updateSpool).toHaveBeenCalled());
    expect(api.saveSpoolFilamentPresets).not.toHaveBeenCalled();
  });
});


it('saves a selected calibration within its diameter even when cali_idx is reused', async () => {
  vi.clearAllMocks();
  const spool = { ...existingSpool, k_profiles: [{
    id: 1, spool_id: 1, printer_id: 2, extruder: 0, nozzle_diameter: '0.6', nozzle_type: null,
    cali_idx: 1, setting_id: 'P06', name: 'PLA 0.6', k_value: 0.03, created_at: '2026-10-11',
  }] };
  const printer = { id: 2, name: 'P2S', model: 'P2S', connected: true };
  const calibrations = ['0.4', '0.6'].map(size => ({
    cali_idx: 1, extruder_id: 0, nozzle_diameter: size, name: `PLA ${size}`,
    filament_id: 'GFL99', setting_id: `P${size}`, k_value: size === '0.6' ? 0.03 : 0.01, n_coef: 0,
  }));
  render(<SpoolFormModal isOpen onClose={vi.fn()} mode="edit" spool={spool} currencySymbol="$"
    printersWithCalibrations={[{ printer, calibrations }] as Parameters<typeof SpoolFormModal>[0]['printersWithCalibrations']} />);
  fireEvent.click(screen.getByRole('button', { name: /save/i }));
  await waitFor(() => expect(api.saveSpoolKProfiles).toHaveBeenCalledWith(1, [expect.objectContaining({
    nozzle_diameter: '0.6', k_value: 0.03, setting_id: 'P0.6',
  })]));
});


it('saves a model override on every spool created in bulk', async () => {
  vi.clearAllMocks();
  render(<SpoolFormModal isOpen onClose={vi.fn()} mode="create" currencySymbol="$" />);
  fireEvent.click(screen.getByRole('button', { name: 'Printer profiles' }));
  await waitFor(() => expect(screen.getByRole('combobox', { name: 'Add printer model' })).not.toBeDisabled());
  fireEvent.click(screen.getByRole('combobox', { name: 'Add printer model' }));
  fireEvent.click(screen.getByRole('option', { name: 'P2S' }));
  fireEvent.click(screen.getByRole('combobox', { name: 'P2S' }));
  fireEvent.click(screen.getByRole('option', { name: 'Generic material preset' }));
  fireEvent.click(screen.getByRole('switch', { name: 'Quick Add (Stock)' }));
  fireEvent.change(screen.getByRole('spinbutton', { name: 'Quantity' }), { target: { value: '2' } });
  fireEvent.click(screen.getByRole('button', { name: 'Add Spool' }));
  await waitFor(() => expect(api.bulkCreateSpools).toHaveBeenCalled());
  for (const id of [99, 100]) await waitFor(() => expect(api.saveSpoolFilamentPresets).toHaveBeenCalledWith(id, [
    { printer_model: 'P2S', slicer_filament: null, slicer_filament_name: null },
  ]));
});

it('blocks copying an unavailable model map and allows a successful retry', async () => {
  vi.clearAllMocks();
  vi.mocked(api.getSpoolFilamentPresets).mockRejectedValueOnce(new Error('Unavailable'));
  render(<SpoolFormModal isOpen onClose={vi.fn()} mode="copy" spool={existingSpool} currencySymbol="$" />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not load model presets');
  const copy = screen.getByRole('button', { name: 'Copy Spool' });
  expect(copy).toBeDisabled();
  fireEvent.click(copy);
  expect(api.createSpool).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(copy).not.toBeDisabled());
});


describe('SpoolFormModal retains saved targets after a model preset failure', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getSpoolFilamentPresets).mockResolvedValue([]);
    vi.mocked(api.saveSpoolFilamentPresets).mockResolvedValue([]);
    vi.mocked(api.saveSpoolmanFilamentPresets).mockResolvedValue([]);
  });

  async function chooseGeneric() {
    fireEvent.click(screen.getByRole('button', { name: 'Printer profiles' }));
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Add printer model' })).not.toBeDisabled());
    fireEvent.click(screen.getByRole('combobox', { name: 'Add printer model' }));
    fireEvent.click(screen.getByRole('option', { name: 'P2S' }));
    fireEvent.click(screen.getByRole('combobox', { name: 'P2S' }));
    fireEvent.click(screen.getByRole('option', { name: 'Generic material preset' }));
  }

  it.each(['create', 'copy', 'edit'] as const)('retries %s profiles without rewriting or duplicating the spool', async mode => {
    const onClose = vi.fn();
    const onSpoolsCreated = vi.fn();
    vi.mocked(api.saveSpoolFilamentPresets).mockRejectedValueOnce(new Error('Offline'));
    render(<SpoolFormModal isOpen onClose={onClose} onSpoolsCreated={onSpoolsCreated}
      mode={mode} spool={mode === 'create' ? undefined : existingSpool} currencySymbol="$" />);
    await chooseGeneric();
    const action = mode === 'create' ? 'Add Spool' : mode === 'copy' ? 'Copy Spool' : 'Save';
    fireEvent.click(screen.getByRole('button', { name: action }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Retry saving');
    expect(onClose).not.toHaveBeenCalled();
    expect(onSpoolsCreated).not.toHaveBeenCalled();
    expect(mockShowToast).not.toHaveBeenCalledWith(expect.anything(), 'success');
    expect(screen.getByRole('combobox', { name: 'P2S' })).toHaveTextContent('Generic material preset');
    fireEvent.click(screen.getByRole('combobox', { name: 'P2S' }));
    fireEvent.click(screen.getByRole('option', { name: 'Use general preset' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).not.toBeDisabled());
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    const targetId = mode === 'edit' ? 1 : 99;
    expect(api.saveSpoolFilamentPresets).toHaveBeenLastCalledWith(targetId, []);
    expect(mode === 'edit' ? api.updateSpool : api.createSpool).toHaveBeenCalledTimes(1);
    if (mode !== 'edit') expect(onSpoolsCreated).toHaveBeenCalledWith([expect.objectContaining({ id: 99 })]);
  });

  it('retains every bulk-created target when one model map fails', async () => {
    const onClose = vi.fn();
    const onSpoolsCreated = vi.fn();
    vi.mocked(api.saveSpoolFilamentPresets).mockRejectedValueOnce(new Error('Offline'));
    render(<SpoolFormModal isOpen onClose={onClose} onSpoolsCreated={onSpoolsCreated} mode="create" currencySymbol="$" />);
    await chooseGeneric();
    fireEvent.click(screen.getByRole('switch', { name: 'Quick Add (Stock)' }));
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Quantity' }), { target: { value: '2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add Spool' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Retry saving');
    expect(onClose).not.toHaveBeenCalled();
    expect(onSpoolsCreated).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Printer profiles' }));
    fireEvent.click(screen.getByRole('combobox', { name: 'P2S' }));
    fireEvent.click(screen.getByRole('option', { name: 'Use general preset' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).not.toBeDisabled());
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(api.bulkCreateSpools).toHaveBeenCalledTimes(1);
    expect(api.createSpool).not.toHaveBeenCalled();
    expect(api.saveSpoolFilamentPresets).toHaveBeenCalledTimes(4);
    for (const id of [99, 100]) expect(api.saveSpoolFilamentPresets).toHaveBeenCalledWith(id, []);
    expect(onSpoolsCreated).toHaveBeenCalledWith([{ id: 99 }, { id: 100 }]);
  });

  it('also retains a created Spoolman target while its local map is unavailable', async () => {
    const onClose = vi.fn();
    vi.mocked(api.saveSpoolmanFilamentPresets).mockRejectedValueOnce(new Error('Offline'));
    render(<SpoolFormModal isOpen onClose={onClose} mode="create" spoolmanMode currencySymbol="$" />);
    await chooseGeneric();
    fireEvent.click(screen.getByRole('button', { name: 'Add Spool' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Retry saving');
    expect(onClose).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).not.toBeDisabled());
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(api.createSpoolmanInventorySpool).toHaveBeenCalledTimes(1);
    expect(api.saveSpoolmanFilamentPresets).toHaveBeenLastCalledWith(88, [
      { printer_model: 'P2S', slicer_filament: null, slicer_filament_name: null },
    ]);
  });
});


describe('SpoolFormModal nozzle temperature range', () => {
  const withRange = { ...existingSpool, nozzle_temp_min: 195, nozzle_temp_max: 230 };

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getPresetNozzleRange).mockResolvedValue({ nozzle_temp_min: 200, nozzle_temp_max: 240 });
    vi.mocked(api.getSpoolFilamentPresets).mockResolvedValue([]);
  });

  it('omits the range on an unrelated edit', async () => {
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="edit" spool={withRange} currencySymbol="$" />);
    expect(screen.getByRole('spinbutton', { name: 'Minimum nozzle temperature' })).toHaveValue(195);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.updateSpool).toHaveBeenCalledTimes(1));
    expect(vi.mocked(api.updateSpool).mock.calls[0][1]).not.toHaveProperty('nozzle_temp_min');
    expect(vi.mocked(api.updateSpool).mock.calls[0][1]).not.toHaveProperty('nozzle_temp_max');
    expect(api.getPresetNozzleRange).not.toHaveBeenCalled();
  });

  it('copies a partial stored range without pulling another value from the preset', async () => {
    const source = { ...withRange, nozzle_temp_max: null };
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="copy" spool={source} currencySymbol="$" />);
    const save = screen.getByRole('button', { name: 'Copy Spool' });
    await waitFor(() => expect(save).toBeEnabled());
    fireEvent.click(save);
    await waitFor(() => expect(api.createSpool).toHaveBeenCalledWith(
      expect.objectContaining({ nozzle_temp_min: 195, nozzle_temp_max: null }),
    ));
  });

  it('shows the preset suggestion and saves the values chosen manually', async () => {
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="edit" spool={existingSpool} currencySymbol="$" />);
    const min = screen.getByRole('spinbutton', { name: 'Minimum nozzle temperature' });
    const max = screen.getByRole('spinbutton', { name: 'Maximum nozzle temperature' });
    await waitFor(() => expect(min).toHaveValue(200));
    expect(max).toHaveValue(240);
    const save = screen.getByRole('button', { name: 'Save' });
    fireEvent.change(min, { target: { value: '250' } });
    fireEvent.click(save);
    expect(screen.getByText('Enter positive whole numbers. The minimum must not exceed the maximum.')).toBeVisible();
    expect(api.updateSpool).not.toHaveBeenCalled();
    fireEvent.change(min, { target: { value: '' } });
    fireEvent.change(max, { target: { value: '245' } });
    fireEvent.click(save);
    await waitFor(() => expect(api.updateSpool).toHaveBeenCalledWith(
      existingSpool.id, expect.objectContaining({ nozzle_temp_min: null, nozzle_temp_max: 245 }),
    ));
  });
});


describe('SpoolFormModal 3DFP filament link', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(suppliersApi.list).mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 });
    vi.mocked(procurementOffersApi.list).mockResolvedValue([]);
    vi.mocked(procurementOffersApi.replace).mockResolvedValue([]);
  });

  it('saves the latest id from the ref when input and Add are batched', async () => {
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="create" currencySymbol="$" />);
    const input = await screen.findByRole('spinbutton', { name: '3D Filament Profiles filament ID' });

    React.act(() => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, '202');
      input.dispatchEvent(new Event('input', { bubbles: true }));
      screen.getByRole('button', { name: 'Add Spool' }).click();
    });

    await waitFor(() => expect(api.createSpool).toHaveBeenCalledWith(
      expect.objectContaining({ threedfp_filament_id: 202 }),
    ));
  });

  it('loads an existing id and saves an explicit unlink as null', async () => {
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="edit" currencySymbol="$"
      spool={{ ...existingSpool, threedfp_filament_id: 101 }} />);
    const input = await screen.findByRole('spinbutton', { name: '3D Filament Profiles filament ID' });
    expect(input).toHaveValue(101);

    fireEvent.change(input, { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(api.updateSpool).toHaveBeenCalledWith(1,
      expect.objectContaining({ threedfp_filament_id: null })));
  });

  it('omits an unchanged link from an unrelated edit', async () => {
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="edit" currencySymbol="$"
      spool={{ ...existingSpool, threedfp_filament_id: 101 }} />);
    await screen.findByRole('spinbutton', { name: '3D Filament Profiles filament ID' });

    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(api.updateSpool).toHaveBeenCalledTimes(1));
    expect(vi.mocked(api.updateSpool).mock.calls[0][1]).not.toHaveProperty('threedfp_filament_id');
  });

  it('omits an empty link from a new spool', async () => {
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="create" currencySymbol="$" />);
    await screen.findByRole('spinbutton', { name: '3D Filament Profiles filament ID' });

    fireEvent.click(screen.getByRole('button', { name: 'Add Spool' }));

    await waitFor(() => expect(api.createSpool).toHaveBeenCalledTimes(1));
    expect(vi.mocked(api.createSpool).mock.calls[0][0]).not.toHaveProperty('threedfp_filament_id');
  });

  it('carries an existing link into a copy', async () => {
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="copy" currencySymbol="$"
      spool={{ ...existingSpool, threedfp_filament_id: 101 }} />);
    expect(await screen.findByRole('spinbutton', { name: '3D Filament Profiles filament ID' })).toHaveValue(101);

    fireEvent.click(screen.getByRole('button', { name: 'Copy Spool' }));

    await waitFor(() => expect(api.createSpool).toHaveBeenCalledWith(
      expect.objectContaining({ threedfp_filament_id: 101 }),
    ));
  });

  it('does not show or send the local link in Spoolman mode', async () => {
    render(<SpoolFormModal isOpen onClose={vi.fn()} mode="edit" currencySymbol="$" spoolmanMode
      spool={{ ...existingSpool, threedfp_filament_id: 101 }} />);
    expect(screen.queryByRole('spinbutton', { name: '3D Filament Profiles filament ID' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(api.updateSpoolmanInventorySpool).toHaveBeenCalledTimes(1));
    expect(vi.mocked(api.updateSpoolmanInventorySpool).mock.calls[0][1]).not.toHaveProperty('threedfp_filament_id');
  });
});

describe('SpoolFormModal — GTIN field (#468)', () => {
  it('loads the article number and sends it trimmed', async () => {
    render(
      <SpoolFormModal isOpen onClose={vi.fn()} mode="edit" currencySymbol="$"
        spool={{ ...existingSpool, gtin: '4006381333931' }} />,
    );

    const field = await screen.findByLabelText(/GTIN/i);
    expect(field).toHaveValue('4006381333931');

    fireEvent.change(field, { target: { value: '  4006381333931 ' } });
    fireEvent.click(screen.getByRole('button', { name: /^save$/i }));

    await waitFor(() => expect(api.updateSpool).toHaveBeenCalledWith(1,
      expect.objectContaining({ gtin: '4006381333931' })));
  });

  it('hides the field in Spoolman mode, where the number cannot be stored', async () => {
    render(
      <SpoolFormModal isOpen onClose={vi.fn()} mode="edit" currencySymbol="$" spoolmanMode
        spool={{ ...existingSpool, gtin: '4006381333931' }} />,
    );

    expect(await screen.findByRole('button', { name: /^save$/i })).toBeInTheDocument();
    expect(screen.queryByLabelText(/GTIN/i)).not.toBeInTheDocument();
  });

  it('sends null when the field is emptied instead of an empty string', async () => {
    vi.mocked(api.updateSpool).mockClear();
    render(
      <SpoolFormModal isOpen onClose={vi.fn()} mode="edit" currencySymbol="$"
        spool={{ ...existingSpool, gtin: '4006381333931' }} />,
    );

    const field = await screen.findByLabelText(/GTIN/i);
    fireEvent.change(field, { target: { value: '   ' } });
    fireEvent.click(screen.getByRole('button', { name: /^save$/i }));

    await waitFor(() => expect(api.updateSpool).toHaveBeenCalledWith(1,
      expect.objectContaining({ gtin: null })));
  });
});
