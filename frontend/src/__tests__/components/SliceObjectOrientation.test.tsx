import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { render } from '../utils';
import { SliceObjectOrientation } from '../../components/SliceObjectOrientation';
import { api } from '../../api/client';
import type { ObjectRotationMap } from '../../utils/sliceObjectRotation';

vi.mock('../../api/client', () => ({
  getAuthSessionId: () => 0,
  subscribeAuthSession: () => () => {},
  api: {
    getLibraryFileObjectInstances: vi.fn(),
    getSettings: vi.fn().mockResolvedValue({}),
    getUiFlags: vi.fn().mockResolvedValue({}),
    getAuthStatus: vi.fn().mockResolvedValue({ auth_enabled: false }),
  },
}));

const MockApi = api as unknown as { getLibraryFileObjectInstances: ReturnType<typeof vi.fn> };

const INSTANCES = [
  { instance_index: 0, plate_id: 1, min_x: 10, min_y: 20, min_z: 0, max_x: 12, max_y: 24, max_z: 2 },
  { instance_index: 2, plate_id: 1, min_x: 40, min_y: 20, min_z: 0, max_x: 60, max_y: 44, max_z: 7 },
];

function renderEditor(overrides: Partial<Parameters<typeof SliceObjectOrientation>[0]> = {}) {
  const onChange = vi.fn();
  const rotations: ObjectRotationMap = {};
  const utils = render(
    <SliceObjectOrientation
      fileId={100}
      plate={3}
      rotations={rotations}
      onChange={onChange}
      {...overrides}
    />,
  );
  return { ...utils, onChange };
}

describe('SliceObjectOrientation', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    MockApi.getLibraryFileObjectInstances.mockResolvedValue(INSTANCES);
  });

  it('reads nothing until the section is opened', () => {
    renderEditor();
    expect(MockApi.getLibraryFileObjectInstances).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: /Objects on the plate/ })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
  });

  it('reads the plate it was given and shows each object with its size', async () => {
    renderEditor();
    fireEvent.click(screen.getByRole('button', { name: /Objects on the plate/ }));

    // The plate number is the slicer's one-based number, so it travels as-is.
    await waitFor(() => expect(MockApi.getLibraryFileObjectInstances).toHaveBeenCalledWith(100, 3));
    expect(await screen.findByText('Object 1')).toBeInTheDocument();
    expect(screen.getByText('Object 3')).toBeInTheDocument();
    expect(screen.getByText('2.0 × 4.0 × 2.0 mm')).toBeInTheDocument();
    expect(screen.getByText('20.0 × 24.0 × 7.0 mm')).toBeInTheDocument();
  });

  it('reports a typed angle for the object it belongs to', async () => {
    const { onChange } = renderEditor();
    fireEvent.click(screen.getByRole('button', { name: /Objects on the plate/ }));
    const field = await screen.findByRole('spinbutton', { name: 'X° Object 3' });

    fireEvent.change(field, { target: { value: '45' } });

    expect(onChange).toHaveBeenCalledWith({
      2: { instance_index: 2, x: 45, y: 0, z: 0, translate_x_mm: 0, translate_y_mm: 0 },
    });
  });

  it('keeps the other fields when one of them is cleared', async () => {
    const { onChange } = renderEditor({
      rotations: { 2: { instance_index: 2, x: 15, y: 0, z: 0, translate_x_mm: 0, translate_y_mm: 0 } },
    });
    fireEvent.click(screen.getByRole('button', { name: /Objects on the plate/ }));

    const field = await screen.findByRole('spinbutton', { name: 'Y mm Object 3' });
    fireEvent.change(field, { target: { value: '12' } });
    fireEvent.change(field, { target: { value: '' } });

    // An emptied number field reads 0 rather than discarding the object.
    expect(onChange).toHaveBeenLastCalledWith({
      2: { instance_index: 2, x: 15, y: 0, z: 0, translate_x_mm: 0, translate_y_mm: 0 },
    });
  });

  it('drops an object from the map when it is reset', async () => {
    const { onChange } = renderEditor({
      rotations: { 0: { instance_index: 0, x: 30, y: 0, z: 0, translate_x_mm: 0, translate_y_mm: 0 } },
    });
    fireEvent.click(screen.getByRole('button', { name: /Objects on the plate/ }));

    fireEvent.click(await screen.findByRole('button', { name: 'Reset object 1' }));

    expect(onChange).toHaveBeenCalledWith({});
  });

  it('counts the edited objects in the header', () => {
    renderEditor({
      rotations: { 0: { instance_index: 0, x: 30, y: 0, z: 0, translate_x_mm: 0, translate_y_mm: 0 } },
    });
    expect(screen.getByText('1 edited')).toBeInTheDocument();
  });

  it('says so when the plate has nothing to edit', async () => {
    MockApi.getLibraryFileObjectInstances.mockResolvedValue([]);
    renderEditor();
    fireEvent.click(screen.getByRole('button', { name: /Objects on the plate/ }));

    expect(await screen.findByText('This plate has no objects.')).toBeInTheDocument();
  });

  it('shows the backend reason when the file cannot be read', async () => {
    MockApi.getLibraryFileObjectInstances.mockRejectedValue(new Error('Not a 3MF project'));
    renderEditor();
    fireEvent.click(screen.getByRole('button', { name: /Objects on the plate/ }));

    expect(await screen.findByText('The objects could not be read: Not a 3MF project')).toBeInTheDocument();
  });

  it('has no editor for an archive, whose source the endpoint cannot read', () => {
    renderEditor({ fileId: null });
    expect(screen.queryByRole('button', { name: /Objects on the plate/ })).not.toBeInTheDocument();
  });
});
