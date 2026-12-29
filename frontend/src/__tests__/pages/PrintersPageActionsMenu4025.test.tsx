/**
 * The printer card's "More" menu stays on screen (#4025).
 *
 * It opened upward inside the card, so for a card in the first row of a short
 * window (an offline card opens as a short card there) its top ran past the page
 * and Edit could not be reached. It is now drawn at `position: fixed` in a
 * portal: above the button when it fits, below when it does not, and pinned to
 * the window when neither side has room.
 *
 * jsdom has no layout, so the button's place and the menu's size are given.
 */
import { useState } from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';

import { render } from '../utils';
import { PrinterCardMenu } from '../../pages/printers/printer-card-shared';

const MENU_HEIGHT = 280;
const MENU_WIDTH = 192;
const MARGIN = 8;
const BUTTON = { top: 0, bottom: 32, left: 40, right: 72, width: 32, height: 32 };

function box(rect: { top: number; bottom: number; left: number; right: number; width: number; height: number }): DOMRect {
  return { ...rect, x: rect.left, y: rect.top, toJSON: () => ({}) } as DOMRect;
}

const originalHeight = window.innerHeight;

function place(top: number, windowHeight = 768, left = 40) {
  BUTTON.top = top;
  BUTTON.bottom = top + BUTTON.height;
  BUTTON.left = left;
  BUTTON.right = left + BUTTON.width;
  Object.defineProperty(window, 'innerHeight', { configurable: true, value: windowHeight });
}

beforeEach(() => {
  place(0);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    return box(this.tagName === 'BUTTON' ? BUTTON : { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0 });
  });
  const menuSize = (el: HTMLElement, size: number) => (el.dataset.testid === 'printer-actions-menu' ? size : 0);
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (this: HTMLElement) {
    return menuSize(this, MENU_HEIGHT);
  });
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockImplementation(function (this: HTMLElement) {
    return menuSize(this, MENU_WIDTH);
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  Object.defineProperty(window, 'innerHeight', { configurable: true, value: originalHeight });
});

function Harness() {
  const [open, setOpen] = useState(false);
  return (
    <PrinterCardMenu open={open} onOpenChange={setOpen}>
      <button type="button">Edit</button>
      <button type="button">Delete</button>
    </PrinterCardMenu>
  );
}

function moreButton(): HTMLButtonElement {
  return document.querySelector<HTMLButtonElement>('button[aria-expanded]') as HTMLButtonElement;
}

function menuItem(menu: HTMLElement): HTMLElement {
  return menu.querySelector('button') as HTMLElement;
}

async function openMenu(): Promise<HTMLElement> {
  render(<Harness />);
  fireEvent.click(moreButton());
  const menu = await screen.findByTestId('printer-actions-menu');
  await waitFor(() => expect(menu.style.visibility).toBe('visible'));
  return menu;
}

describe('printer card More menu (#4025)', () => {
  it('opens below the button when there is no room above, outside the card', async () => {
    place(60);
    const menu = await openMenu();

    expect(menu.style.top).toBe('100px');
    expect(menu.style.left).toBe('40px');
    expect(menu.parentElement).toBe(document.body);
  });

  it('opens above the button when it fits', async () => {
    place(600);
    const menu = await openMenu();

    expect(menu.style.top).toBe(`${600 - MARGIN - MENU_HEIGHT}px`);
    expect(menu.style.maxHeight).toBe('');
  });

  it('is pinned to the window and scrolls when neither side has room', async () => {
    place(224, 483);
    const menu = await openMenu();

    expect(menu.style.top).toBe(`${MARGIN}px`);
    expect(menu.style.maxHeight).toBe(`${483 - 2 * MARGIN}px`);
  });

  it('keeps the menu on screen at the right edge', async () => {
    place(60, 768, 1000);
    const menu = await openMenu();

    expect(menu.style.left).toBe(`${window.innerWidth - MENU_WIDTH - MARGIN}px`);
  });

  it('follows its button when the window changes size', async () => {
    place(60);
    const menu = await openMenu();
    expect(menu.style.top).toBe('100px');

    place(600);
    fireEvent(window, new Event('resize'));

    await waitFor(() => expect(menu.style.top).toBe(`${600 - MARGIN - MENU_HEIGHT}px`));
  });

  it('moves focus into the menu and keeps Tab inside it', async () => {
    place(60);
    const menu = await openMenu();
    const items = Array.from(menu.querySelectorAll<HTMLElement>('button'));

    await waitFor(() => expect(document.activeElement).toBe(items[0]));

    fireEvent.keyDown(items[items.length - 1], { key: 'Tab' });
    expect(document.activeElement).toBe(items[0]);

    fireEvent.keyDown(items[0], { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(items[items.length - 1]);
  });

  it('closes on a click outside and when the page scrolls', async () => {
    place(60);
    await openMenu();

    fireEvent.mouseDown(document.body);
    await waitFor(() => expect(screen.queryByTestId('printer-actions-menu')).not.toBeInTheDocument());

    fireEvent.click(moreButton());
    await screen.findByTestId('printer-actions-menu');
    fireEvent.scroll(window);
    await waitFor(() => expect(screen.queryByTestId('printer-actions-menu')).not.toBeInTheDocument());
  });

  it('stays open for a click inside it and closes on Escape', async () => {
    place(60);
    const menu = await openMenu();

    fireEvent.mouseDown(menuItem(menu));
    expect(screen.getByTestId('printer-actions-menu')).toBeInTheDocument();

    fireEvent.keyDown(menuItem(menu), { key: 'Escape' });
    await waitFor(() => expect(screen.queryByTestId('printer-actions-menu')).not.toBeInTheDocument());
    expect(document.activeElement).toBe(moreButton());
  });
});
