import { describe, it, expect, vi } from 'vitest';
import { fireEvent, screen } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { server } from '../mocks/server';
import { render } from '../utils';
import { SliceObjectPlacement } from '../../components/SliceObjectPlacement';

/**
 * The axis lock (#838).
 *
 * A free drag can only guess between yaw and tip, so two of the object's five
 * values stay out of reach of the mouse. These cases pin the axes each mode
 * offers and that a lock that the mode cannot honour is dropped.
 */
describe('SliceObjectPlacement axis lock (#838)', () => {
  const mount = () => {
    server.use(
      http.get('/api/v1/library/files/:id/object-instances', () =>
        HttpResponse.json([
          { instance_index: 0, plate_id: 1, min_x: 0, min_y: 0, min_z: 0, max_x: 20, max_y: 20, max_z: 20 },
        ]),
      ),
    );
    render(<SliceObjectPlacement fileId={1} plate={1} rotations={{}} onChange={vi.fn()} />);
  };

  const axisButton = (axis: string) => screen.queryByRole('button', { name: `Lock the ${axis} axis` });

  it('offers the two plate axes to move along and all three to turn about', () => {
    mount();

    expect(axisButton('X')).not.toBeNull();
    expect(axisButton('Y')).not.toBeNull();
    // Moving cannot follow Z: the object keeps its height above the bed.
    expect(axisButton('Z')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Rotate' }));

    expect(axisButton('X')).not.toBeNull();
    expect(axisButton('Y')).not.toBeNull();
    expect(axisButton('Z')).not.toBeNull();
  });

  it('drops a Z lock when the mode goes back to moving', () => {
    mount();
    fireEvent.click(screen.getByRole('button', { name: 'Rotate' }));
    fireEvent.click(screen.getByRole('button', { name: 'Lock the Z axis' }));
    expect(axisButton('Z')?.getAttribute('aria-pressed')).toBe('true');

    fireEvent.click(screen.getByRole('button', { name: 'Move' }));

    expect(axisButton('Z')).toBeNull();
    expect(axisButton('X')?.getAttribute('aria-pressed')).toBe('false');
    expect(axisButton('Y')?.getAttribute('aria-pressed')).toBe('false');
  });
});
