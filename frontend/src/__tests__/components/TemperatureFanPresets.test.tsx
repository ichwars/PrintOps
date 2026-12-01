import { act, fireEvent, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { TemperatureFanPresets } from '../../components/settings/TemperatureFanPresets';
import { render } from '../utils';

afterEach(() => vi.useRealTimers());

describe('TemperatureFanPresets', () => {
  it('tabs through the three inputs, Reset and the next row', async () => {
    const user = userEvent.setup();
    const updateSetting = vi.fn();
    render(<TemperatureFanPresets settings={null} onChange={updateSetting} />);
    const nozzle = screen.getByRole('group', { name: /Nozzle temperature/i });
    const inputs = within(nozzle).getAllByRole('spinbutton');
    const reset = within(nozzle).getByRole('button', { name: /Reset Nozzle temperature presets/i });
    inputs[0].focus();
    for (const control of [...inputs.slice(1), reset]) {
      await user.tab();
      expect(control).toHaveFocus();
    }
    await user.keyboard('{Enter}');
    await user.keyboard(' ');
    expect(updateSetting.mock.calls).toEqual([['nozzle_temp_presets', ''], ['nozzle_temp_presets', '']]);
    expect(reset).toHaveFocus();
    await user.tab();
    expect(screen.getByRole('spinbutton', { name: /Bed temperature 1/i })).toHaveFocus();
  });

  it('refreshes visual feedback and presents repeated announcements in order', () => {
    vi.useFakeTimers();
    const { container, unmount } = render(<TemperatureFanPresets settings={null} onChange={vi.fn()} />);
    const resetNozzle = screen.getByRole('button', { name: /Reset Nozzle temperature presets/i });
    const resetBed = screen.getByRole('button', { name: /Reset Bed temperature presets/i });
    const live = container.querySelector('[aria-live="polite"]')!;
    const visible = container.querySelector('[aria-hidden="true"].grid')?.lastElementChild;

    fireEvent.click(resetNozzle);
    act(() => vi.advanceTimersByTime(1000));
    fireEvent.click(resetNozzle);
    fireEvent.click(resetBed);
    expect(live).toHaveTextContent(/Nozzle temperature presets reset/i);
    const first = live.firstChild;
    expect(visible).toHaveTextContent(/Bed temperature presets reset/i);
    act(() => vi.advanceTimersByTime(1000));
    expect(live).toHaveTextContent(/Nozzle temperature presets reset/i);
    expect(live.firstChild).not.toBe(first);
    act(() => vi.advanceTimersByTime(2000));
    expect(live).toHaveTextContent(/Bed temperature presets reset/i);
    expect(visible).toHaveTextContent(/Bed temperature presets reset/i);
    act(() => vi.advanceTimersByTime(500));
    expect(visible).toBeEmptyDOMElement();
    fireEvent.click(resetNozzle);
    unmount();
    act(() => vi.advanceTimersByTime(5000));

    const reopened = render(<TemperatureFanPresets settings={null} onChange={vi.fn()} />);
    expect(reopened.container.querySelector('[aria-live="polite"]')).toBeEmptyDOMElement();
  });
});
