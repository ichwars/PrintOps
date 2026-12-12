import { fireEvent, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { QrSpoolScanner } from '../../components/QrSpoolScanner';
import { render } from '../utils';

it('starts the camera on request and releases its stream when stopped', async () => {
  const stop = vi.fn();
  const getUserMedia = vi.fn().mockResolvedValue({ getTracks: () => [{ stop }] });
  const original = Object.getOwnPropertyDescriptor(navigator, 'mediaDevices');
  Object.defineProperty(navigator, 'mediaDevices', { value: { getUserMedia }, configurable: true });
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
  try {
    render(<QrSpoolScanner onPayload={vi.fn()} />);
    expect(getUserMedia).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Start camera' }));
    await waitFor(() => expect(play).toHaveBeenCalled());
    expect(getUserMedia).toHaveBeenCalledWith({ video: { facingMode: { ideal: 'environment' } }, audio: false });
    fireEvent.click(screen.getByRole('button', { name: 'Stop camera' }));
    expect(stop).toHaveBeenCalledTimes(1);
  } finally {
    play.mockRestore();
    if (original) Object.defineProperty(navigator, 'mediaDevices', original);
    else Reflect.deleteProperty(navigator, 'mediaDevices');
  }
});

const readQr = vi.hoisted(() => vi.fn());
vi.mock('jsqr', () => ({ default: readQr }));

it.each([
  { width: 3000, height: 2000, expected: [[1280, 853], [3000, 2000]], decoded: true },
  { width: 6000, height: 4000, expected: [[1280, 853], [4096, 2731]], decoded: false },
  { width: 1100, height: 700, expected: [[1100, 700]], decoded: false },
])('reads a synthetic $width × $height photo at bounded sizes', async ({ width, height, expected, decoded }) => {
  const onPayload = vi.fn();
  const originalURL = URL;
  const revoke = vi.fn();
  const sizes: number[][] = [];
  vi.stubGlobal('URL', class extends originalURL {
    static createObjectURL = () => 'blob:http://fixture.test/photo';
    static revokeObjectURL = revoke;
  });
  vi.stubGlobal('Image', class {
    naturalWidth = width;
    naturalHeight = height;
    decode = async () => {};
  });
  const canvasSpy = vi.spyOn(HTMLCanvasElement.prototype, 'getContext')
    .mockImplementation(() => ({
        drawImage: vi.fn(),
        getImageData: (_x: number, _y: number, w: number, h: number) => ({
          data: new Uint8ClampedArray(4), width: w, height: h,
        }),
    }) as unknown as CanvasRenderingContext2D);
  readQr.mockImplementation((_pixels, w: number, h: number) => {
    sizes.push([w, h]);
    return decoded && w === width ? { data: 'https://fixture.test/inventory?spool=7' } : null;
  });
  try {
    const { container } = render(<QrSpoolScanner onPayload={onPayload} />);
    const file = new File(['photo'], 'fixture.jpg', { type: 'image/jpeg' });
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [file] } });
    await waitFor(() => expect(revoke).toHaveBeenCalledOnce());
    expect(sizes).toEqual(expected);
    if (decoded) expect(onPayload).toHaveBeenCalledWith('https://fixture.test/inventory?spool=7');
    else expect(screen.getByRole('status')).toHaveTextContent('No QR code');
    const [canvas] = canvasSpy.mock.contexts as HTMLCanvasElement[];
    expect(canvas?.width).toBe(0);
    expect(canvas?.height).toBe(0);
  } finally {
    canvasSpy.mockRestore();
    vi.unstubAllGlobals();
    readQr.mockReset();
  }
});
