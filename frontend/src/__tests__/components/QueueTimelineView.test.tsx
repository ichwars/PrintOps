import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { PrintQueueItem } from '../../api/client';
import { QueueTimelineView } from '../../components/QueueTimelineView';

const start = new Date(2026, 11, 12, 10).getTime();

function job(id: number, minutesFromStart: number): PrintQueueItem {
  return {
    id,
    position: id,
    archive_id: id,
    archive_name: `Short job ${id}`,
    target_model: 'P2S',
    status: 'pending',
    scheduled_time: new Date(start + minutesFromStart * 60_000).toISOString(),
    print_time_seconds: 120,
  } as PrintQueueItem;
}

function renderTimeline(onItemClick = vi.fn()) {
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(480);
  vi.setSystemTime(start);
  const items = [job(1, 0), job(2, 2), job(3, 10), job(4, 240), job(5, 1438)];
  render(
    <QueueTimelineView
      queueItems={items}
      printers={[]}
      printerStatuses={{}}
      onItemClick={onItemClick}
      t={(key) => key}
    />,
  );
  return items;
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe('Queue timeline', () => {
  it('keeps neighbouring and edge jobs individually actionable', () => {
    const onClick = vi.fn();
    const items = renderTimeline(onClick);
    const first = screen.getByRole('button', { name: /Short job 1/ });
    const second = screen.getByRole('button', { name: /Short job 2/ });
    const last = screen.getByRole('button', { name: /Short job 5/ });
    expect(first.style.top).not.toBe(second.style.top);
    expect(parseFloat(last.style.left) + parseFloat(last.style.width)).toBeLessThanOrEqual(480);
    fireEvent.click(first);
    fireEvent.click(second);
    expect(onClick.mock.calls).toEqual([[items[0]], [items[1]]]);
  });

  it('zooms around the current time and retains short jobs', () => {
    renderTimeline();
    const range = screen.getByRole('combobox', { name: 'queue.timeline.window.range' });
    expect(range).toHaveValue('24');
    expect(screen.getByRole('button', { name: /Short job 4/ })).toBeVisible();
    fireEvent.change(range, { target: { value: '2' } });
    expect(range).toHaveValue('2');
    expect(screen.queryByRole('button', { name: /Short job 4/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Short job 1/ })).toBeVisible();
    expect(screen.getByRole('button', { name: /Short job 2/ })).toBeVisible();
    expect(screen.getByRole('button', { name: /Short job 3/ })).toBeVisible();
  });
});
