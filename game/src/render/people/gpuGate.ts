import type { AbstractEngine, AbstractMesh, Effect, Material, Scene, SubMesh } from '@babylonjs/core';
import { ShaderLanguage } from '@babylonjs/core';

/**
 * THE 3D PEOPLE ON WEBGPU: a fail-safe, so one bad figure can never black out
 * the world (the 2026-11-14 blocker).
 *
 * What happened (2026-11-14): previously `style.ts` used `forceGLSL` on WebGPU,
 * which bound 5 fixed UBOs (Internals, Material, Scene, Mesh, LeftOver) + 8
 * lights = 13 > 12 (`maxUniformBuffersPerShaderStage`), blacking out the frame.
 * Native WGSL (`OI-4801`) merges Material + plugin + bones into LeftOver (4
 * fixed UBOs), restoring all 8 lights while keeping the 7-light fallback for
 * `forceGLSL` materials (`pinGlslLights`) and retaining `gateMaterial`.
 *
 * Three parts:
 *   - `personLights` / `pinPersonLights`: the light cap that keeps the
 *     material inside the limit (the cause, fixed where the material is
 *     made), pinned against the glTF loader's sweep that raised it back;
 *   - `gateMaterial`: before a person's material draws with an effect it has
 *     not drawn with before (a new room's lights, fog, a floor's clip planes),
 *     that effect's pipeline layout and shader modules are validated in an
 *     error scope of their own; until the answer comes the mesh is simply not
 *     ready (not drawn), and a refusal hands the figure back to its ghost;
 *   - `surfaceGpuErrors`: WebGPU's own validation errors go to console.warn
 *     as `[webgpu] ...`. Babylon logs them through a console reference it took
 *     at load, BEFORE the F8 bug report wrapped the console, so the 11-14
 *     report carried none of them.
 *
 * WebGL2 is untouched by all of it (no device, no gate).
 */

interface GpuErrorLike { message?: string }
interface GpuDeviceLike {
  limits?: { maxUniformBuffersPerShaderStage?: number };
  pushErrorScope(filter: 'validation' | 'out-of-memory' | 'internal'): void;
  popErrorScope(): Promise<GpuErrorLike | null>;
  createBindGroupLayout(desc: { entries: unknown[] }): unknown;
  createPipelineLayout(desc: { bindGroupLayouts: unknown[] }): unknown;
  addEventListener(type: 'uncapturederror', fn: (ev: { error?: GpuErrorLike }) => void): void;
}
interface ModuleLike {
  getCompilationInfo?(): Promise<{ messages: ReadonlyArray<{ type: string; message: string }> }>;
}
interface PipelineContextLike {
  shaderProcessingContext?: { bindGroupLayoutEntries?: Array<unknown[] | undefined>; availableBuffers?: Record<string, unknown> };
  stages?: { vertexStage?: { module?: ModuleLike }; fragmentStage?: { module?: ModuleLike } };
}

/** The engine's WebGPU device, or null on WebGL. */
export function webgpuDevice(engine: AbstractEngine): GpuDeviceLike | null {
  if (!engine.isWebGPU) return null;
  return (engine as unknown as { _device?: GpuDeviceLike })._device ?? null;
}

/**
 * Uniform buffers bound besides lights on WebGPU:
 *   - Native WGSL StandardMaterial (`MannequinPlugin` WGSL twin, OI-4801):
 *     Internals, Scene, Mesh, LeftOver (Material + plugin + bones merge into LeftOver) = 4,
 *     leaving 12 - 4 = 8 lights (the full house cap).
 *   - `forceGLSL` transpiled StandardMaterial (nature/water GLSL-only plugins, or fallback):
 *     Internals, Material, Scene, Mesh, LeftOver = 5 -> 7 lights on a 12-UBO device.
 */
const FIXED_UBOS_WGSL = 4;
const FIXED_UBOS_GLSL = 5;
/** The house rule for anything standing in a room (palette.ts flatMat). */
const HOUSE_LIGHTS = 8;

function lightsFor(scene: Scene, fixedUbos: number): number {
  const dev = webgpuDevice(scene.getEngine());
  if (!dev) return HOUSE_LIGHTS;
  const limit = dev.limits?.maxUniformBuffersPerShaderStage ?? 12;
  return Math.max(1, Math.min(HOUSE_LIGHTS, limit - fixedUbos));
}

/** How many lights a person material may take on this engine (8 on native WGSL, 7 if GLSL fallback). */
export function personLights(scene: Scene, nativeWgsl = true): number {
  return lightsFor(scene, nativeWgsl ? FIXED_UBOS_WGSL : FIXED_UBOS_GLSL);
}

function pinLights(mat: Material, n: number): void {
  (mat as unknown as { maxSimultaneousLights: number }).maxSimultaneousLights = n;
  Object.defineProperty(mat, '_maxSimultaneousLights', {
    configurable: true,
    get: () => n,
    set: () => { /* pinned against glTF loader sweep */ },
  });
}

/**
 * Set a person material's light cap and PIN it there. Native WGSL restores all
 * 8 lights on WebGPU; if ever non-WGSL (e.g. StandardMaterial.ForceGLSL), it
 * drops cleanly to 7. The pin stops Babylon's glTF loader from raising it past
 * the device's uniform-buffer limit on later body loads.
 */
export function pinPersonLights(mat: Material, scene: Scene): void {
  const nativeWgsl = mat.shaderLanguage === ShaderLanguage.WGSL;
  pinLights(mat, personLights(scene, nativeWgsl));
}

/**
 * Cap and pin any lit `forceGLSL` StandardMaterial (open country ground, rocks,
 * trees, ground cover, water): those take the transpiled 5-UBO path (7 lights
 * on WebGPU's 12-buffer limit, 8 on WebGL2).
 */
export function pinGlslLights(mat: Material, scene: Scene): void {
  pinLights(mat, lightsFor(scene, FIXED_UBOS_GLSL));
}

/** Per device: errors surfaced so far (a broken pipeline repeats every frame). */
const surfaced = new WeakMap<object, number>();
const SURFACE_MAX = 8;

/** WebGPU's uncaptured validation errors to the console (once per device; the first few, then one line). */
export function surfaceGpuErrors(engine: AbstractEngine): void {
  const dev = webgpuDevice(engine);
  if (!dev || surfaced.has(dev)) return;
  surfaced.set(dev, 0);
  dev.addEventListener('uncapturederror', (ev) => {
    const n = (surfaced.get(dev) ?? 0) + 1;
    surfaced.set(dev, n);
    if (n <= SURFACE_MAX) {
      console.warn(`[webgpu] ${String(ev.error?.message ?? ev.error).slice(0, 600)}`);
    } else if (n === SURFACE_MAX + 1) {
      console.warn('[webgpu] more validation errors follow; no more are logged');
    }
  });
}

/** An effect's verdict: 'ok', 'pending', or the reason it was refused. */
const verdicts = new WeakMap<Effect, string>();
/** Body keys refused this session (the host does not dress a soul in one again). */
const refusedKeys = new Set<string>();

export function refuseKey(key: string): void {
  refusedKeys.add(key);
}

export function isRefused(key: string): boolean {
  return refusedKeys.has(key);
}

/** Validate one compiled effect's pipeline layout and shader modules, in an error scope of its own. */
async function checkEffect(dev: GpuDeviceLike, effect: Effect): Promise<string | null> {
  const compileErr = effect.getCompilationError?.();
  if (compileErr) return `shader did not compile: ${compileErr.slice(0, 300)}`;
  const pc = effect._pipelineContext as unknown as PipelineContextLike | null;
  const groups = pc?.shaderProcessingContext?.bindGroupLayoutEntries;
  const problems: string[] = [];
  if (groups) {
    // Exactly what Babylon will build for the draw (webgpuCacheRenderPipeline
    // _createPipelineLayout), so a layout over the device's limits fails HERE.
    dev.pushErrorScope('validation');
    let thrown: unknown = null;
    try {
      const layouts = groups.map((entries) => dev.createBindGroupLayout({ entries: entries ?? [] }));
      dev.createPipelineLayout({ bindGroupLayouts: layouts });
    } catch (e) {
      thrown = e;
    }
    const err = await dev.popErrorScope();
    const ubos = Object.keys(pc?.shaderProcessingContext?.availableBuffers ?? {}).join(',');
    const lights = /#define LIGHTCOUNT (\d+)/.exec(effect.defines ?? '')?.[1] ?? '?';
    if (err) problems.push(`pipeline layout: ${(err.message ?? String(err)).split('\n')[0]} [${lights} lights; buffers ${ubos}]`);
    else if (thrown) problems.push(`pipeline layout: ${String(thrown)}`);
  }
  for (const [stage, mod] of [['vertex', pc?.stages?.vertexStage?.module], ['fragment', pc?.stages?.fragmentStage?.module]] as const) {
    if (!mod?.getCompilationInfo) continue;
    try {
      const info = await mod.getCompilationInfo();
      const bad = info.messages.find((m) => m.type === 'error');
      if (bad) problems.push(`${stage} shader: ${bad.message}`);
    } catch {
      /* no compilation info on this browser: the layout check stands */
    }
  }
  return problems.length ? problems.join('; ').slice(0, 700) : null;
}

/**
 * Hold a person material back from drawing with any effect not yet proven
 * valid on this WebGPU device; `onRefuse` (called once, outside the render
 * loop) when one is not. A no-op on WebGL.
 */
export function gateMaterial(mat: Material, onRefuse: (why: string) => void): void {
  const scene = mat.getScene();
  const dev = webgpuDevice(scene.getEngine());
  if (!dev) return;
  surfaceGpuErrors(scene.getEngine());
  const ready = mat.isReadyForSubMesh.bind(mat);
  let refused = false;
  mat.isReadyForSubMesh = (mesh: AbstractMesh, subMesh: SubMesh, useInstances?: boolean): boolean => {
    if (refused) return false;
    if (!ready(mesh, subMesh, useInstances)) return false;
    const effect = subMesh.effect;
    if (!effect) return true;
    const v = verdicts.get(effect);
    if (v === 'ok') return true;
    if (v === undefined) {
      verdicts.set(effect, 'pending');
      void checkEffect(dev, effect)
        .then((why) => verdicts.set(effect, why ?? 'ok'))
        .catch((e) => verdicts.set(effect, `check failed: ${String(e)}`));
      return false;
    }
    if (v === 'pending') return false;
    // refused: never draw it; the figure goes back to its ghost (not from inside the render)
    refused = true;
    setTimeout(() => onRefuse(v), 0);
    return false;
  };
}
