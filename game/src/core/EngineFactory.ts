import { AbstractEngine, Engine, WebGPUEngine } from '@babylonjs/core';

export interface EngineHandle {
  engine: AbstractEngine;
  kind: 'webgpu' | 'webgl2';
}

/**
 * Prefer WebGPU (lower driver overhead), fall back to WebGL2 — which is
 * also the path headless Playwright takes (SwiftShader). `?gl=1` forces
 * WebGL2 for A/B testing.
 */
export async function createEngine(canvas: HTMLCanvasElement): Promise<EngineHandle> {
  const forceGL = new URLSearchParams(location.search).get('gl') === '1';
  // Probe for an adapter BEFORE constructing the engine: headless browsers
  // expose navigator.gpu with no adapter, and letting WebGPUEngine discover
  // that logs a fatal-looking error the harness would flag.
  const gpu = (navigator as { gpu?: { requestAdapter: () => Promise<object | null> } }).gpu;
  if (!forceGL && gpu) {
    try {
      const adapter = await gpu.requestAdapter();
      if (adapter) {
        const webgpu = new WebGPUEngine(canvas, {
          // MSAA, not FXAA. This world is hard-edged low poly and every
          // silhouette crawled without it. FXAA would also smear the ghost
          // shader's fine fold striations and its deliberately soft fresnel
          // rim — the two things that shader exists to produce — whereas
          // MSAA resolves at the polygon edge and never touches a shaded
          // interior.
          antialias: true,
          adaptToDeviceRatio: false,
          // The mood aura is a HighlightLayer, which masks the silhouette
          // through the stencil buffer. Without one it cannot draw an outline
          // at all — it falls back to washing the whole body in colour.
          stencil: true,
        });
        // Self-hosted GLSL→WGSL toolchain (ghost shader et al.): Babylon
        // otherwise fetches glslang/twgsl from cdn.babylonjs.com at runtime —
        // a hidden network dependency that breaks offline/Electron.
        await webgpu.initAsync(
          { jsPath: '/vendor/glslang/glslang.js', wasmPath: '/vendor/glslang/glslang.wasm' },
          { jsPath: '/vendor/twgsl/twgsl.js', wasmPath: '/vendor/twgsl/twgsl.wasm' },
        );
        console.info('[engine] WebGPU');
        return { engine: webgpu, kind: 'webgpu' };
      }
      console.info('[engine] no WebGPU adapter — using WebGL2');
    } catch (err) {
      console.warn('[engine] WebGPU unavailable, falling back to WebGL2:', err);
    }
  }
  // 2nd arg is antialias — see the WebGPU path above for why it is on.
  const gl = new Engine(canvas, true, {
    adaptToDeviceRatio: false,
    doNotHandleContextLost: true,
    // See above: the ghost figures' mood aura needs a stencil buffer.
    stencil: true,
  });
  console.info('[engine] WebGL2');
  return { engine: gl, kind: 'webgl2' };
}
