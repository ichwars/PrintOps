import { act, renderHook } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { useCameraFeedRecovery } from '../../hooks/useCameraFeedRecovery';

afterEach(() => vi.useRealTimers());
it('renews a silent connection at most three times without a successful load', async () => {
  vi.useFakeTimers();
  const { result } = renderHook(() => useCameraFeedRecovery(true, '1:bblt_fixture:15'));
  for (const key of [1, 2, 3]) {
    await act(() => vi.advanceTimersByTimeAsync(60000));
    expect(result.current.imageKey).toBe(key);
  }
  act(() => result.current.onLoad());
  await act(() => vi.advanceTimersByTimeAsync(60000));
  expect(result.current.imageKey).toBe(4);
  await act(() => vi.advanceTimersByTimeAsync(600000));
  expect(result.current.imageKey).toBe(6);
  expect(result.current.failed).toBe(true);
});
it('coalesces errors and cancels pending recovery when camera is hidden or unmounted', async () => {
  vi.useFakeTimers();
  const { result, rerender, unmount } = renderHook(({ enabled }) => useCameraFeedRecovery(enabled, '1'), { initialProps: { enabled: true } });
  act(() => { result.current.onError(); result.current.onError(); });
  await act(() => vi.advanceTimersByTimeAsync(3000));
  expect(result.current.imageKey).toBe(1);
  rerender({ enabled: false });
  await act(() => vi.advanceTimersByTimeAsync(120000));
  expect(result.current.imageKey).toBe(1);
  rerender({ enabled: true });
  unmount();
  expect(vi.getTimerCount()).toBe(0);
});

it('drops retained frames on load, identity changes and timeout', async () => {
  vi.useFakeTimers();
  const { result, rerender } = renderHook(({ identity }) => useCameraFeedRecovery(true, identity), {
    initialProps: { identity: 'printer-1' },
  });
  const image = document.createElement('img');
  Object.defineProperties(image, { naturalWidth: { value: 160 }, naturalHeight: { value: 90 } });
  const canvas = document.createElement('canvas');
  const drawImage = vi.fn();
  const context = vi.spyOn(canvas, 'getContext')
    .mockReturnValue({ drawImage } as unknown as CanvasRenderingContext2D);
  try {
    result.current.imageRef.current = image;
    result.current.lastFrameRef.current = canvas;
    await act(() => vi.advanceTimersByTimeAsync(60000));
    expect(canvas.hidden).toBe(false);
    act(() => result.current.onLoad());
    expect(canvas.hidden).toBe(true);
    expect(canvas.width).toBe(0);

    await act(() => vi.advanceTimersByTimeAsync(60000));
    expect(canvas.hidden).toBe(false);
    rerender({ identity: 'printer-2' });
    expect(canvas.hidden).toBe(true);
    expect(canvas.width).toBe(0);

    await act(() => vi.advanceTimersByTimeAsync(60000));
    expect(canvas.hidden).toBe(false);
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(canvas.hidden).toBe(true);
    expect(canvas.width).toBe(0);
  } finally {
    context.mockRestore();
  }
});
