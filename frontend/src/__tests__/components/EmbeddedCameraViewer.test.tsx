import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { EmbeddedCameraViewer } from '../../components/EmbeddedCameraViewer';
import { render, selectComboboxOption } from '../utils';
import { server } from '../mocks/server';

describe('EmbeddedCameraViewer camera defaults', () => {
  beforeEach(() => {
    const storage = new Map<string, string>([
      ['printops:camera-view:v2:http%3A%2F%2Flocalhost%3A3000:appliance:printer:serial-workshop', JSON.stringify({ version: 1, mode: 'snapshot' })],
    ]);
    vi.mocked(localStorage.getItem).mockImplementation(key => storage.get(key) ?? null);
    vi.mocked(localStorage.setItem).mockImplementation((key, value) => { storage.set(key, value); });
    vi.mocked(localStorage.removeItem).mockImplementation(key => { storage.delete(key); });
    server.use(
      http.get('*/api/v1/printers/1', () => HttpResponse.json({ id: 1, name: 'Workshop', serial_number: 'serial-workshop', model: 'X1C' })),
      http.get('*/api/v1/printers/1/status', () => HttpResponse.json({ connected: true, state: 'IDLE' })),
      http.post('*/api/v1/printers/1/camera/stop', () => HttpResponse.json({ success: true })),
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.mocked(localStorage.getItem).mockReset();
    vi.mocked(localStorage.setItem).mockReset();
    vi.mocked(localStorage.removeItem).mockReset();
  });

  it('waits for hardware identity before starting the saved camera content', async () => {
    let release!: () => void;
    const pending = new Promise<void>(resolve => { release = resolve; });
    let requested = false;
    server.use(http.get('*/api/v1/printers/1', async () => {
      requested = true; await pending;
      return HttpResponse.json({ id: 1, name: 'Workshop', serial_number: 'serial-workshop', model: 'X1C' });
    }));
    render(<EmbeddedCameraViewer printerId={1} printerName="Workshop" onClose={() => {}} />);
    await waitFor(() => expect(requested).toBe(true));
    expect(document.querySelector('img')?.getAttribute('src') ?? '').not.toContain('/camera/stream');
    release();
    await waitFor(() => expect(document.querySelector('img')?.getAttribute('src')).toContain('/camera/snapshot'));
  });

  it('disables the content selector until the first printer lookup resolves, then preserves a selectable mode', async () => {
    let release!: () => void;
    const pending = new Promise<void>(resolve => { release = resolve; });
    let requested = false;
    server.use(http.get('*/api/v1/printers/1', async () => {
      requested = true; await pending;
      return HttpResponse.json({ id: 1, name: 'Workshop', serial_number: 'serial-workshop', model: 'X1C' });
    }));
    render(<EmbeddedCameraViewer printerId={1} printerName="Workshop" onClose={() => {}} />);
    await waitFor(() => expect(requested).toBe(true));
    const control = screen.getByRole('combobox', { name: 'Default camera view' });
    expect(control).toBeDisabled();
    release();
    await waitFor(() => expect(control).toBeEnabled());
    selectComboboxOption(control, 'Stream');
    expect(control).toHaveAttribute('data-value', 'stream');
    expect(localStorage.getItem('printops:camera-view:v2:http%3A%2F%2Flocalhost%3A3000:appliance:printer:serial-workshop')).toBe('{"version":1,"mode":"stream"}');
  });

  it('keeps transient content selection usable after a successful lookup with no serial', async () => {
    server.use(http.get('*/api/v1/printers/1', () => HttpResponse.json({ id: 1, name: 'Workshop', serial_number: '', model: 'X1C' })));
    render(<EmbeddedCameraViewer printerId={1} printerName="Workshop" onClose={() => {}} />);
    const control = screen.getByRole('combobox', { name: 'Default camera view' });
    await waitFor(() => expect(control).toBeEnabled());
    selectComboboxOption(control, 'Snapshot');
    await waitFor(() => expect(document.querySelector('img')?.getAttribute('src')).toContain('/camera/snapshot'));
    expect(control).toHaveAttribute('data-value', 'snapshot');
    expect(localStorage.setItem).not.toHaveBeenCalledWith(expect.stringContaining('printops:camera-view:'), expect.anything());
  });

  it('honors the saved snapshot in the existing embedded viewer', async () => {
    render(<EmbeddedCameraViewer printerId={1} printerName="Workshop" onClose={() => {}} />);
    await waitFor(() => {
      expect(document.querySelector('img')?.getAttribute('src')).toContain('/camera/snapshot');
    });
    expect(document.querySelector('video')).toBeNull();
    expect(screen.getByRole('combobox', { name: 'Default camera view' })).toHaveAttribute('data-value', 'snapshot');
  });

  it('releases the external camera image when minimized and when closed', async () => {
    vi.mocked(localStorage.getItem).mockReturnValue(null);
    server.use(http.get('*/api/v1/printers/1', () => HttpResponse.json({
      id: 1, name: 'Workshop', serial_number: 'serial-workshop', model: 'X1C', external_camera_enabled: true,
    })));
    const view = render(<EmbeddedCameraViewer printerId={1} printerName="Workshop" onClose={() => {}} />);
    await waitFor(() => expect(view.container.querySelector('img')).toHaveAttribute('src', expect.stringContaining('/camera/stream')));
    const first = view.container.querySelector('img')!;
    fireEvent.click(screen.getByTitle('Minimize'));
    expect(first).not.toHaveAttribute('src');
    expect(view.container.querySelector('img')).toBeNull();
    fireEvent.click(screen.getByTitle('Expand'));
    const restored = view.container.querySelector('img')!;
    expect(restored).toHaveAttribute('src', expect.stringContaining('/camera/stream'));
    view.unmount();
    expect(restored).not.toHaveAttribute('src');
  });

  it('closes the MSE socket on minimize and opens a fresh socket on restore', async () => {
    vi.mocked(localStorage.getItem).mockReturnValue(null);
    const sockets: Array<{ close: ReturnType<typeof vi.fn> }> = [];
    vi.stubGlobal('MediaSource', class extends EventTarget {
      readyState = 'closed';
      static isTypeSupported() { return true; }
    });
    vi.stubGlobal('WebSocket', class {
      close = vi.fn();
      constructor(url: string) {
        if (url.includes('/camera/mse')) sockets.push(this);
      }
    });
    vi.stubGlobal('URL', class extends URL {
      static createObjectURL() { return 'blob:camera-test'; }
      static revokeObjectURL() {}
    });
    const load = vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {});
    try {
      const view = render(<EmbeddedCameraViewer printerId={1} printerName="Workshop" onClose={() => {}} />);
      await waitFor(() => expect(sockets).toHaveLength(1));
      fireEvent.click(screen.getByTitle('Minimize'));
      expect(sockets[0].close).toHaveBeenCalledOnce();
      expect(view.container.querySelector('video')).toBeNull();
      fireEvent.click(screen.getByTitle('Expand'));
      await waitFor(() => expect(sockets).toHaveLength(2));
      view.unmount();
      expect(sockets[1].close).toHaveBeenCalledOnce();
    } finally {
      load.mockRestore();
    }
  });

  it('changes and resets the default through the owned camera combobox', async () => {
    render(<EmbeddedCameraViewer printerId={1} printerName="Workshop" onClose={() => {}} />);
    await waitFor(() => expect(document.querySelector('img')?.getAttribute('src')).toContain('/camera/snapshot'));
    const control = screen.getByRole('combobox', { name: 'Default camera view' });
    selectComboboxOption(control, 'Stream');
    expect(control).toHaveAttribute('data-value', 'stream');
    await waitFor(() => expect(document.querySelector('img')?.getAttribute('src')).toContain('/camera/stream'));
    selectComboboxOption(control, 'Default (Stream)');
    expect(control).toHaveAttribute('data-value', 'default');
    expect(localStorage.getItem('printops:camera-view:v2:http%3A%2F%2Flocalhost%3A3000:appliance:printer:serial-workshop')).toBeNull();
  });

  it('keeps camera choices inside the actual viewer fullscreen element', async () => {
    const originalFullscreenDescriptor = Object.getOwnPropertyDescriptor(document, 'fullscreenElement');
    let fullscreenElement: Element | null = null;
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, get: () => fullscreenElement });
    try {
      render(<EmbeddedCameraViewer printerId={1} printerName="Workshop" onClose={() => {}} />);
      await waitFor(() => expect(document.querySelector('img')?.getAttribute('src')).toContain('/camera/snapshot'));
      const control = screen.getByRole('combobox', { name: 'Default camera view' });
      const viewer = control.closest('div.fixed') as HTMLElement;
      const requestFullscreen = vi.fn(() => {
        fullscreenElement = viewer;
        fireEvent(document, new Event('fullscreenchange'));
        return Promise.resolve();
      });
      Object.defineProperty(viewer, 'requestFullscreen', { configurable: true, value: requestFullscreen });
      fireEvent.click(screen.getByTitle('Fullscreen'));
      expect(requestFullscreen).toHaveBeenCalledOnce();
      expect(document.fullscreenElement).toBe(viewer);
      fireEvent.click(control);
      expect(screen.getByRole('listbox').parentElement?.parentElement).toBe(viewer);
      fireEvent.click(screen.getByRole('option', { name: 'Stream' }));
      expect(control).toHaveAttribute('data-value', 'stream');
      await waitFor(() => expect(document.querySelector('img')?.getAttribute('src')).toContain('/camera/stream'));
    } finally {
      if (originalFullscreenDescriptor) Object.defineProperty(document, 'fullscreenElement', originalFullscreenDescriptor);
      else Reflect.deleteProperty(document, 'fullscreenElement');
    }
  });

  it('keeps new and restored viewers inside a mobile viewport after resizing', async () => {
    vi.stubGlobal('innerWidth', 390);
    vi.stubGlobal('innerHeight', 844);
    const first = render(<EmbeddedCameraViewer printerId={1} printerName="Workshop" onClose={() => {}} />);
    const viewer = screen.getByRole('combobox', { name: 'Default camera view' }).closest('div.fixed') as HTMLElement;
    expect(Number.parseFloat(viewer.style.left) + Number.parseFloat(viewer.style.width)).toBeLessThanOrEqual(390);
    expect(viewer.style.width).toBe('370px');
    first.unmount();

    vi.mocked(localStorage.getItem).mockImplementation((key) => key === 'embeddedCameraState_1'
      ? JSON.stringify({ x: 700, y: 500, width: 400, height: 300 }) : null);
    vi.stubGlobal('innerWidth', 1200);
    render(<EmbeddedCameraViewer printerId={1} printerName="Workshop" onClose={() => {}} />);
    const restoredViewer = screen.getByRole('combobox', { name: 'Default camera view' }).closest('div.fixed') as HTMLElement;
    vi.stubGlobal('innerWidth', 390);
    fireEvent(window, new Event('resize'));
    expect(Number.parseFloat(restoredViewer.style.left) + Number.parseFloat(restoredViewer.style.width)).toBeLessThanOrEqual(390);
    expect(Number.parseFloat(restoredViewer.style.top) + Number.parseFloat(restoredViewer.style.height)).toBeLessThanOrEqual(844);
    await waitFor(() => expect(document.querySelector('img')).toBeInTheDocument());
  });

  describe('safe area', () => {
    // jsdom resolves neither env() nor var(), so answer for the inset probe.
    function stubInsets(top: number, right: number, bottom: number, left: number) {
      const real = window.getComputedStyle.bind(window);
      vi.spyOn(window, 'getComputedStyle').mockImplementation((element, pseudo) =>
        element instanceof HTMLElement && 'safeAreaProbe' in element.dataset
          ? { paddingTop: `${top}px`, paddingRight: `${right}px`, paddingBottom: `${bottom}px`, paddingLeft: `${left}px` } as CSSStyleDeclaration
          : real(element, pseudo));
    }
    function renderSaved(x: number, y: number) {
      vi.stubGlobal('innerWidth', 390);
      vi.stubGlobal('innerHeight', 844);
      vi.mocked(localStorage.getItem).mockImplementation(key => key === 'embeddedCameraState_1'
        ? JSON.stringify({ x, y, width: 300, height: 300 }) : null);
      render(<EmbeddedCameraViewer printerId={1} printerName="Workshop" onClose={() => {}} />);
      const viewer = screen.getByTitle('Close').closest('div.fixed') as HTMLElement;
      return { viewer, header: screen.getByTitle('Close').parentElement!.parentElement! };
    }
    afterEach(() => vi.restoreAllMocks());

    it('moves a saved position out from under the status bar', () => {
      stubInsets(59, 0, 34, 0);
      const { viewer } = renderSaved(0, 0);
      expect(viewer.style.top).toBe('59px');
    });

    it('keeps new windows staggered below the status bar', () => {
      stubInsets(59, 0, 34, 0);
      vi.stubGlobal('innerWidth', 390);
      vi.stubGlobal('innerHeight', 844);
      render(<EmbeddedCameraViewer printerId={1} printerName="Workshop" viewerIndex={1} onClose={() => {}} />);
      const viewer = screen.getByTitle('Close').closest('div.fixed') as HTMLElement;
      expect(viewer.style.top).toBe('109px');
    });

    it('keeps mouse and touch drags and resizing inside the insets', () => {
      stubInsets(59, 20, 34, 10);
      const { viewer, header } = renderSaved(50, 100);

      fireEvent.mouseDown(header, { clientX: 60, clientY: 110 });
      fireEvent.mouseMove(document, { clientX: -500, clientY: -500 });
      fireEvent.mouseUp(document);
      expect([viewer.style.left, viewer.style.top]).toEqual(['10px', '59px']);

      fireEvent.touchStart(header, { touches: [{ clientX: 20, clientY: 70 }] });
      fireEvent.touchMove(document, { touches: [{ clientX: 900, clientY: 900 }] });
      fireEvent.touchEnd(document);
      expect([viewer.style.left, viewer.style.top]).toEqual(['70px', '510px']);

      fireEvent.mouseDown(screen.getByTitle(/resize/i));
      fireEvent.mouseMove(document, { clientX: 900, clientY: 900 });
      fireEvent.mouseUp(document);
      expect([viewer.style.width, viewer.style.height]).toEqual(['290px', '290px']);
    });

    it('clamps to the plain viewport when all insets are zero', () => {
      stubInsets(0, 0, 0, 0);
      const { viewer, header } = renderSaved(0, 0);
      expect([viewer.style.left, viewer.style.top]).toEqual(['0px', '0px']);
      fireEvent.mouseDown(header, { clientX: 0, clientY: 0 });
      fireEvent.mouseMove(document, { clientX: 900, clientY: 900 });
      fireEvent.mouseUp(document);
      expect([viewer.style.left, viewer.style.top]).toEqual(['90px', '544px']);
    });
  });

  it('keeps failed snapshots out of the automatic live-stream retry loop', async () => {
    render(<EmbeddedCameraViewer printerId={1} printerName="Workshop" onClose={() => {}} />);
    await waitFor(() => {
      expect(document.querySelector('img')?.getAttribute('src')).toContain('/camera/snapshot');
    });
    fireEvent.error(document.querySelector('img')!);
    expect(await screen.findByText('Camera unavailable')).toBeInTheDocument();
    expect(screen.queryByText(/Reconnecting in/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => {
      expect(document.querySelector('img')?.getAttribute('src')).toContain('/camera/snapshot');
    });
  });

  it('releases the stream while the tab is hidden and restores it on return', async () => {
    vi.mocked(localStorage.getItem).mockReturnValue(null);
    server.use(http.get('*/api/v1/printers/1', () => HttpResponse.json({
      id: 1, name: 'Workshop', serial_number: 'serial-workshop', model: 'X1C', external_camera_enabled: true,
    })));
    const setVisibility = (state: DocumentVisibilityState) => {
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state });
      act(() => {
        document.dispatchEvent(new Event('visibilitychange'));
      });
    };
    const view = render(<EmbeddedCameraViewer printerId={1} printerName="Workshop" onClose={() => {}} />);
    await waitFor(() => expect(view.container.querySelector('img')).toHaveAttribute('src', expect.stringContaining('/camera/stream')));
    const img = view.container.querySelector('img')!;
    setVisibility('hidden');
    // A background tab keeps burning transcoder CPU and battery — the img
    // must lose its src so the MJPEG pull actually stops.
    expect(img).not.toHaveAttribute('src');
    setVisibility('visible');
    await waitFor(() => expect(view.container.querySelector('img')).toHaveAttribute('src', expect.stringContaining('/camera/stream')));
  });

  it('surfaces a stream that never delivers a frame as a retryable error', async () => {
    vi.mocked(localStorage.getItem).mockReturnValue(null);
    server.use(http.get('*/api/v1/printers/1', () => HttpResponse.json({
      id: 1, name: 'Workshop', serial_number: 'serial-workshop', model: 'X1C', external_camera_enabled: true,
    })));
    render(<EmbeddedCameraViewer printerId={1} printerName="Workshop" onClose={() => {}} />);
    await waitFor(() => expect(document.querySelector('img')?.getAttribute('src')).toContain('/camera/stream'));
    // No frame ever arrives (the img neither loads nor errors). The loading
    // timeout must end on the retryable "Camera unavailable" UI — not on a
    // silent black viewport with no spinner and no way forward.
    expect(await screen.findByText('Camera unavailable', {}, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });
});
