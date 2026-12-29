/**
 * Whether this browser can give us a WebGL context (#704).
 *
 * The 3D viewers draw with WebGL: three.js for the model preview, the
 * `gcode-preview` library for the toolpath. Without WebGL both would show an
 * empty canvas and a spinner that never ends, so each viewer asks here first
 * and says why the view stays empty.
 *
 * Three.js refuses WebGL 1 since r163 and the bundled `gcode-preview` draws
 * with WebGL as well, so only a WebGL 2 context counts. The probe takes one
 * from a scratch canvas and drops it again; some browsers throw from
 * `getContext` when WebGL is disabled by policy, which counts as unavailable.
 */
export function isWebGLAvailable(): boolean {
  try {
    const canvas = document.createElement('canvas');
    const context = canvas.getContext('webgl2');
    if (!context) return false;
    // Release the scratch context so the probe does not use one of the
    // browser's small number of live WebGL contexts.
    const lose = (context as WebGLRenderingContext).getExtension('WEBGL_lose_context');
    lose?.loseContext();
    return true;
  } catch {
    return false;
  }
}
