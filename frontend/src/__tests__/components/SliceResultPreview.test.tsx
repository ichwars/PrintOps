import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { render } from '../utils';
import { SliceResultPreview } from '../../components/SliceResultPreview';

/**
 * "Preview result" (#835).
 *
 * The button is the only thing that starts a slicer run, so the cases pin the
 * two promises it makes: nothing is computed before it is pressed, and the
 * refusal the backend answers with is what the user reads.
 */
describe('SliceResultPreview (#835)', () => {
  beforeEach(() => {
    Object.defineProperty(window.URL, 'createObjectURL', {
      writable: true,
      value: vi.fn(() => 'blob:slice-result'),
    });
    Object.defineProperty(window.URL, 'revokeObjectURL', { writable: true, value: vi.fn() });
  });

  it('asks the slicer only on the button and frees the result when closed', async () => {
    const requestPreview = vi.fn().mockResolvedValue(new Blob([new Uint8Array([1, 2, 3])]));
    render(<SliceResultPreview requestPreview={requestPreview} />);

    expect(requestPreview).not.toHaveBeenCalled();
    expect(screen.queryByText('What will be printed')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Preview result' }));

    expect(await screen.findByText('What will be printed')).toBeTruthy();
    expect(requestPreview).toHaveBeenCalledTimes(1);
    expect(window.URL.createObjectURL).toHaveBeenCalledTimes(1);

    // Both the dialog's own close button and the footer one end the view.
    fireEvent.click(screen.getAllByRole('button', { name: 'Close' })[0]);

    await waitFor(() => expect(screen.queryByText('What will be printed')).toBeNull());
    expect(window.URL.revokeObjectURL).toHaveBeenCalledWith('blob:slice-result');
  });

  it('says why a preview could not be computed', async () => {
    const requestPreview = vi
      .fn()
      .mockRejectedValue(new Error('Too many previews are queued. Try again in a moment.'));
    render(<SliceResultPreview requestPreview={requestPreview} />);

    fireEvent.click(screen.getByRole('button', { name: 'Preview result' }));

    expect(
      await screen.findByText(/Too many previews are queued\. Try again in a moment\./),
    ).toBeTruthy();
  });

  it('stays out of the way while the settings are incomplete', () => {
    render(<SliceResultPreview disabled requestPreview={vi.fn()} />);

    expect(screen.getByRole('button', { name: 'Preview result' })).toBeDisabled();
  });

  it('cancels a run nobody is waiting for any more', () => {
    // A preview holds one of the backend's sixteen queue slots until its
    // caller hangs up, so closing the dialog has to abort, not just ignore.
    let signal: AbortSignal | undefined;
    const requestPreview = vi.fn((given: AbortSignal) => {
      signal = given;
      return new Promise<Blob>(() => {});
    });
    const { unmount } = render(<SliceResultPreview requestPreview={requestPreview} />);

    fireEvent.click(screen.getByRole('button', { name: 'Preview result' }));
    expect(signal?.aborted).toBe(false);

    unmount();

    expect(signal?.aborted).toBe(true);
  });
});
