import { describe, expect, it, vi } from 'vitest';
import { fireEvent, screen } from '@testing-library/react';
import { AddPrinterModal } from '../../pages/printers/AddPrinterModal';
import { render } from '../utils';

function renderModal() {
  const onClose = vi.fn();
  const onAdd = vi.fn();
  render(<AddPrinterModal onAdd={onAdd} onClose={onClose} existingSerials={[]} />);
  return { dialog: screen.getByRole('dialog'), onClose, onAdd };
}

describe('AddPrinterModal focus handling', () => {
  it('moves focus into the dialog when it opens', () => {
    const { dialog } = renderModal();

    expect(document.activeElement).not.toBe(document.body);
    expect(dialog).toContainElement(document.activeElement as HTMLElement);
  });

  it('keeps Tab inside the dialog', () => {
    const { dialog } = renderModal();
    const focusable = 'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])';
    const controls = Array.from(dialog.querySelectorAll<HTMLElement>(focusable));
    const first = controls[0];
    const last = controls[controls.length - 1];

    last.focus();
    expect(document.activeElement).toBe(last);
    fireEvent.keyDown(last, { key: 'Tab' });
    expect(document.activeElement).toBe(first);

    fireEvent.keyDown(first, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(last);
  });

  it('closes once on Escape pressed inside the dialog', () => {
    const { dialog, onClose } = renderModal();

    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'Escape' });

    expect(dialog).toBeInTheDocument();
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
