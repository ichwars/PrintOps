/**
 * "Say so when the browser cannot start WebGL" (#704).
 *
 * Both 3D viewers draw with WebGL. Without it they would show an empty canvas
 * behind a spinner, so each asks `isWebGLAvailable()` first and reports
 * `common.webglUnavailable` instead of waiting forever.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { isWebGLAvailable } from '../../utils/webglSupport';

const SRC = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const source = (path: string) => readFileSync(join(SRC, path), 'utf8');

describe('webgl support probe', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('reports WebGL 2 as available', () => {
    const loseContext = vi.fn();
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
      getExtension: () => ({ loseContext }),
    } as unknown as WebGL2RenderingContext);

    expect(isWebGLAvailable()).toBe(true);
    // The probe must not keep a live context around.
    expect(loseContext).toHaveBeenCalled();
  });

  it('does not accept a WebGL 1 context', () => {
    // three.js refuses WebGL 1 since r163: a WebGL 1 browser would make the
    // model viewer throw instead of showing the message.
    const contexts: Record<string, unknown> = { webgl: { getExtension: () => null } };
    const getContext = vi
      .spyOn(HTMLCanvasElement.prototype, 'getContext')
      .mockImplementation(((type: string) => contexts[type] ?? null) as typeof HTMLCanvasElement.prototype.getContext);

    expect(isWebGLAvailable()).toBe(false);
    expect(getContext).toHaveBeenCalledWith('webgl2');
  });

  it('reports a browser without WebGL as unavailable', () => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);

    expect(isWebGLAvailable()).toBe(false);
  });

  it('reports a context that throws as unavailable', () => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(() => {
      throw new Error('WebGL is disabled by policy');
    });

    expect(isWebGLAvailable()).toBe(false);
  });

  it('asks before either viewer starts drawing', () => {
    for (const [path, created] of [
      ['components/ModelViewer.tsx', 'new THREE.WebGLRenderer'],
      ['components/GcodeViewer.tsx', 'new WebGLPreview'],
    ]) {
      const text = source(path);
      const guard = text.indexOf('isWebGLAvailable()');
      const renderer = text.indexOf(created);
      expect(guard, `${path} guards before it draws`).toBeGreaterThan(-1);
      expect(renderer, `${path} still creates its renderer`).toBeGreaterThan(-1);
      expect(guard).toBeLessThan(renderer);
      expect(text).toContain('common.webglUnavailable');
    }
  });
});
