import { GPUMultiPickReadbackStrategy, GPUPicker, PickingInfo, Vector3 } from '@babylonjs/core';
import type { AbstractMesh, IVector2Like, Scene } from '@babylonjs/core';

/**
 * Pixel-exact hit testing: whatever the pixel under the cursor is SHOWING is
 * what gets picked. A ray test can only ask a bounding volume, so a click
 * 10cm of floor away from a soul still landed on her invisible pick column —
 * and a skinned body's box is its REST pose, so it never told the truth about
 * a seated or sleeping figure either. The GPU renders the same posed geometry
 * the player is looking at and reads back one pixel, which cannot be wrong.
 *
 * Souls, and only souls, keep a few pixels of forgiveness: a near-miss ring
 * around the click point catches a hand that was a hair off a thin arm.
 * Furniture gets none — that is the whole point of the complaint.
 */

/** Hover may re-read the world this often; a click always re-reads. */
const LIST_REFRESH_MS = 250;
/** A GPU pick that has not answered by then is abandoned and the picker
 *  rebuilt. The FIRST pick after a (re)build waits for the picking shaders
 *  to compile — GPUPicker polls up to 200 frames for that, 8 s at 25 fps —
 *  so it gets the long budget; a hung pick after that stalls the queue (and
 *  every click and hover behind it) only for the short one. */
const GPU_TIMEOUT_FIRST_MS = 8000;
const GPU_TIMEOUT_MS = 2500;
/** Screen-space forgiveness for a soul, in CSS pixels. */
const NEAR_MISS_PX = 6;
/**
 * How much NEARER a wall must be than a GPU-picked body before the body
 * counts as hidden behind it, in metres.
 *
 * The ID pass carries no masonry (an invisible proxy renders SOLID in it, so
 * only drawn bodies and glints may be listed), which means a soul in the next
 * room answers a click through a solid wall. The CPU ray is the only thing
 * that can say where the wall is — but it can only ask a skinned body's REST
 * pose, so a seated or sleeping figure's measured distance is worth about a
 * metre. The slack keeps the comparison FAIL-OPEN: an honest doubt leaves the
 * click working, exactly as it did before this test existed.
 */
const WALL_SLACK_M = 0.5;
/** Every wall mesh in the interior is named this way (InteriorTier's wall build). */
const WALL_PREFIX = 'walls:';
const RING_POINTS = 8;
/** GPUPicker's render target name (Collisions/gpuPicker.js `_createRenderTarget`). */
const PICKING_TEXTURE_NAME = 'pickingTexture';

interface SoulMeta {
  liveNpc?: unknown;
  selfWisp?: unknown;
  throughDoorNpc?: unknown;
}

const PICKERS = new WeakMap<Scene, PixelPicker>();

/**
 * Meshes that stop a click the way a wall does, without a `walls:` name —
 * a wild landmark's exterior shell (C7: the Open Country look). The cabin
 * standing in the way hides the soul inside it and the ground behind it, as
 * masonry does; once the shell is lifted (hidden, or faded past half) it
 * stops nothing. Registered per scene; none anywhere else.
 */
const OCCLUDERS = new WeakMap<Scene, Set<AbstractMesh>>();

/** Register (or, with null, clear) a scene's extra pick occluders. */
export function setPickOccluders(scene: Scene, meshes: readonly AbstractMesh[] | null): void {
  if (!meshes || meshes.length === 0) OCCLUDERS.delete(scene);
  else OCCLUDERS.set(scene, new Set(meshes));
}

/** Add to a scene's extra pick occluders (a shell built later than the
 *  scene: render/keepCover.ts's cut shells, one per storey on first show).
 *  setPickOccluders(scene, null) still clears them all. */
export function addPickOccluders(scene: Scene, meshes: readonly AbstractMesh[]): void {
  if (meshes.length === 0) return;
  const set = OCCLUDERS.get(scene) ?? new Set<AbstractMesh>();
  for (const m of meshes) set.add(m);
  OCCLUDERS.set(scene, set);
}

/** Does this mesh stop a click, as a wall (by name) or a standing shell? */
function occludes(scene: Scene, m: AbstractMesh): boolean {
  if (m.name.startsWith(WALL_PREFIX)) return true;
  const extra = OCCLUDERS.get(scene);
  // (a shell casting unseen on the shadow-only layer is not there to the eye:
  // render/keepShell.ts LAYER_SHADOW_ONLY)
  return !!extra && extra.has(m) && m.isVisible && m.visibility > 0.5 && (m.layerMask & 0x0fffffff) !== 0;
}

/** The same test, for a ray of the tier's own that must not see through
 *  masonry (InteriorTier's room-name hover). */
export function isPickOccluder(scene: Scene, m: AbstractMesh): boolean {
  return occludes(scene, m);
}

export class PixelPicker {
  private readonly scene: Scene;
  private readonly provider: () => AbstractMesh[];
  /** Rebuilt whenever a pick fails or times out — see `guarded`. */
  private gpu: GPUPicker | null = new GPUPicker();
  /** True until the current GPUPicker has answered once (shaders compiled). */
  private fresh = true;
  /** The list last handed to setPickingList — a FULL teardown+rebuild, so it
   *  is only re-handed when the meshes themselves have actually changed. */
  private list: AbstractMesh[] = [];
  private listAt = 0;
  private dirty = true;
  /** Every readback runs through one chain: a second pick while one is in
   *  flight is refused outright by GPUPicker. */
  private queue: Promise<unknown> = Promise.resolve();
  private hoverSeq = 0;
  private disposed = false;
  private busyCount = 0;
  private gpuInFlight = false;
  private consecutiveTimeouts = 0;
  private cooldownUntil = 0;

  constructor(scene: Scene, provider: () => AbstractMesh[]) {
    this.scene = scene;
    this.provider = provider;
  }

  /** Hold hover GPU picking off while scene/backdrop warms up; idempotent release. */
  holdBusy(): () => void {
    this.busyCount++;
    let done = false;
    return () => { if (!done) { done = true; this.busyCount = Math.max(0, this.busyCount - 1); } };
  }

  /** Click pick: GPU pixel first; soul near-miss ring second; CPU ray last. */
  async pick(x: number, y: number, opts?: { nearMissPx?: number }): Promise<PickingInfo> {
    const radius = opts?.nearMissPx ?? NEAR_MISS_PX;
    let mesh: AbstractMesh | null = null;
    if (!this.disposed) {
      mesh = await this.run(() => {
        if (this.disposed) return Promise.resolve(null);
        return this.guarded(async () => {
          if (this.disposed) return null;
          this.syncList(false);
          if (this.list.length === 0 || this.disposed) return null;
          const g = this.ensureGpu();
          if (!g) return null;
          const gpu = await g.pickAsync(x, this.pickY(y));
          if (this.disposed || this.gpu !== g) return null;
          const res = gpu?.mesh ? gpu.mesh : await this.nearMiss(x, y, radius);
          if (this.disposed || this.gpu !== g) return null;
          this.fresh = false; this.consecutiveTimeouts = 0; this.cooldownUntil = 0;
          return res;
        });
      });
    }
    if (this.disposed) return new PickingInfo();
    // The wisp proxies are excluded on purpose: a floor click 10cm from a hem
    // must be the floor, and the GPU has already answered for the souls.
    //
    // WALLS RIDE ALONG AS OCCLUDERS. They stay `isPickable = false` (nothing
    // may ever select a wall), so the name test has to come before the
    // pickable one — and because a station's pick target is an invisible box
    // the ray hits happily, a right click on solid masonry used to open the
    // menu of the chair in the next room (playtest 2026-09-20).
    const cpu = this.scene.pick(x, y, (m) => {
      if (!m.isEnabled(true)) return false; // the storey on show, and only it
      if (occludes(this.scene, m)) return true;
      return m.isPickable && !m.name.startsWith('wisp:');
    });
    const cpuIsWall = !!cpu?.hit && !!cpu.pickedMesh && occludes(this.scene, cpu.pickedMesh);
    if (!mesh) {
      // The wall won the ray: the click lands on NOTHING, rather than on
      // whatever stands behind it.
      return cpuIsWall ? new PickingInfo() : (cpu ?? new PickingInfo());
    }
    // The GPU answered with a drawn body or glint, and the ID pass has no
    // masonry in it — so ask the ray whether a wall stands in front of it.
    if (this.behindWall(x, y, mesh)) return new PickingInfo();
    const info = new PickingInfo();
    info.hit = true;
    info.pickedMesh = mesh;
    // A wall's own surface point is not this body's point, and no caller
    // wants it: the point/ray/distance are the CPU hit's, when that hit was
    // a real target.
    if (cpu?.hit && !cpuIsWall) {
      info.pickedPoint = cpu.pickedPoint;
      info.ray = cpu.ray;
      info.distance = cpu.distance;
    }
    return info;
  }

  /**
   * Is `mesh` drawn BEHIND a wall at this pixel?
   *
   * Only the closest wall matters, and it is asked for separately: the CPU
   * pick above returns the nearest hit of any kind, so a station proxy in
   * front of the wall would hide the wall from that answer. Walls are
   * `isPickable = false` and only the storey on show is enabled, so this
   * predicate sees exactly the masonry the player is looking at.
   */
  private behindWall(x: number, y: number, mesh: AbstractMesh): boolean {
    const wall = this.scene.pick(
      x,
      y,
      (m) => m.isEnabled(true) && occludes(this.scene, m),
    );
    if (!wall?.hit) return false;
    // The body's own distance. Triangle-exact for a glint; for a skinned
    // figure the ray meets her REST pose, and where a posed body has moved
    // clean off it the ray misses her altogether — then the bounding sphere's
    // centre (which rides her root, so it is at her feet in plan) stands in.
    const own = this.scene.pick(x, y, (m) => m === mesh);
    let dist: number;
    if (own?.hit) dist = own.distance;
    else {
      const eye = this.scene.activeCamera?.globalPosition;
      if (!eye) return false;
      dist = Vector3.Distance(eye, mesh.getBoundingInfo().boundingSphere.centerWorld);
    }
    return wall.distance + WALL_SLACK_M < dist;
  }

  /** Hover pick: GPU pixel only. Resolves null if superseded by a newer one. */
  async pickHover(x: number, y: number): Promise<AbstractMesh | null> {
    const blocked = () => this.disposed || this.busyCount > 0 || !this.scene.isReady() || performance.now() < this.cooldownUntil;
    if (blocked() || this.gpuInFlight || this.scene.getEngine().getDeltaTime() > 100) return null;
    const seq = ++this.hoverSeq;
    const mesh = await this.run(() => seq !== this.hoverSeq || blocked() ? Promise.resolve(null) : this.guarded(async () => {
      if (seq !== this.hoverSeq || this.disposed || this.busyCount > 0) return null;
      this.syncList(true);
      if (this.list.length === 0 || this.disposed) return null;
      const g = this.ensureGpu();
      if (!g) return null;
      const gpu = await g.pickAsync(x, this.pickY(y));
      if (this.disposed || this.gpu !== g || seq !== this.hoverSeq) return null;
      this.fresh = false; this.consecutiveTimeouts = 0; this.cooldownUntil = 0;
      return gpu?.mesh ?? null;
    }));
    // A name over a soul the player cannot see is the same bug as a chair's
    // label through a wall — and the ID pass carries no masonry to hide her.
    if (this.disposed || !mesh || this.behindWall(x, y, mesh)) return null;
    return mesh;
  }

  /** Force the list to be rebuilt on the next pick. */
  invalidate(): void {
    this.dirty = true;
  }

  /** Release the GPUPicker RT while a scene is parked; recreated lazily on next pick. */
  park(): void {
    if (this.disposed) return;
    this.hoverSeq++;
    const old = this.gpu;
    this.gpu = null;
    try { old?.dispose(); } catch { /* A picker mid-readback may refuse to tear down cleanly. */ }
    this.scrubPickingRt();
    this.fresh = true;
    this.list = [];
    this.dirty = true;
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.list = [];
    try { this.gpu?.dispose(); } catch { /* A picker mid-readback may refuse to tear down cleanly. */ }
    this.gpu = null;
    this.scrubPickingRt();
    if (PICKERS.get(this.scene) === this) PICKERS.delete(this.scene);
  }

  private run<T>(job: () => Promise<T>): Promise<T> {
    const next = this.queue.then(job, job);
    this.queue = next.then(
      () => undefined,
      () => undefined,
    );
    return next;
  }

  /**
   * A GPU pick must ANSWER — a null is fine, a rejection or a hang is not.
   * Every pick runs through one serial queue, so a single pick that never
   * settles would park every later click and hover behind it forever; and a
   * pick that throws leaves GPUPicker's own `_pickingInProgress` latched (its
   * dispose does not clear it), after which it refuses every call. This is
   * exactly what killed all clicking on WebGPU on 2026-09-20: the near-miss
   * ring's rectangle readback overflowed (see `nearMiss`), the click's promise
   * rejected, and the picker never answered again. So: any rejection or
   * timeout resolves null (the caller falls back to the CPU ray) and the
   * GPUPicker is dropped until the next non-empty pick.
   */
  private async guarded<T>(job: () => Promise<T>): Promise<T | null> {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const budget = this.fresh ? GPU_TIMEOUT_FIRST_MS : GPU_TIMEOUT_MS;
    const timeout = new Promise<null>((resolve) => {
      timer = setTimeout(() => resolve(null), budget);
    });
    let timedOut = true;
    this.gpuInFlight = true;
    const running = job().then((v) => {
      timedOut = false;
      return v;
    });
    // A job abandoned by the timeout may still reject later (GPUPicker's
    // compile poll keeps running after dispose and then reads a null
    // texture); that late rejection is nobody's business, not an unhandled
    // rejection in the console.
    running.catch(() => undefined);
    try {
      const result = await Promise.race([running, timeout]);
      if (timedOut) this.dropGpu(`timed out after ${budget}ms`);
      return result;
    } catch (err) {
      this.dropGpu(err instanceof Error ? err.message : String(err));
      return null;
    } finally {
      this.gpuInFlight = false;
      clearTimeout(timer);
    }
  }

  /**
   * The row GPUPicker must be asked for. On WebGPU (Babylon 9.14) it reads
   * the MIRROR row: `_readTexturePixelsAsync` un-inverts the y it was given
   * and copies that row from the top of the texture, but Babylon draws its
   * WebGPU render targets bottom-up (so samplers agree with WebGL), so a
   * soul standing at row 300 of 720 is found at row 420. Verified 2026-09-20
   * with a column scan against the CPU ray; WebGL2 reads the right row. Both
   * `pickAsync` and the ring go through here, so the mirror is applied once.
   */
  private pickY(y: number): number {
    const engine = this.scene.getEngine();
    if (!engine.isWebGPU) return y;
    const rect = engine.getRenderingCanvasClientRect();
    const h = rect?.height ?? engine.getRenderHeight() * engine.getHardwareScalingLevel();
    return h - 1 - y;
  }

  private ensureGpu(): GPUPicker | null {
    if (this.disposed) return null;
    if (!this.gpu) { this.gpu = new GPUPicker(); this.fresh = true; this.list = []; this.dirty = true; }
    return this.gpu;
  }

  private scrubPickingRt(): void {
    const rts = this.scene.customRenderTargets;
    if (!rts) return;
    for (let i = rts.length - 1; i >= 0; i--) if (rts[i].name === PICKING_TEXTURE_NAME) rts.splice(i, 1);
  }

  private dropGpu(why: string): void {
    if (this.disposed) return;
    this.consecutiveTimeouts++;
    const wait = Math.min(10_000, 2000 * 2 ** (this.consecutiveTimeouts - 1));
    this.cooldownUntil = performance.now() + wait;
    console.warn(`[pixelPick] GPU pick ${why} — dropping the picker (cooldown ${wait}ms)`);
    const old = this.gpu;
    this.gpu = null;
    try { old?.dispose(); } catch { /* A picker mid-readback may refuse to tear down cleanly. */ }
    this.scrubPickingRt();
    this.fresh = true; this.list = []; this.dirty = true;
  }

  private syncList(throttle: boolean): void {
    if (this.disposed) return;
    const now = performance.now();
    if (!this.dirty && throttle && now - this.listAt < LIST_REFRESH_MS) return;
    this.listAt = now;
    const next: AbstractMesh[] = [];
    for (const m of this.provider()) {
      if (!m || m.isDisposed() || !m.isEnabled(true) || !m.isVisible) continue;
      next.push(m);
    }
    if (next.length === 0) {
      if (this.dirty || this.list.length > 0) {
        this.list = [];
        this.dirty = false;
        this.gpu?.setPickingList(null);
      }
      return;
    }
    const gpu = this.ensureGpu();
    if (!gpu) return;
    if (!this.dirty && next.length === this.list.length) {
      let same = true;
      for (let i = 0; i < next.length; i++) {
        if (next[i] !== this.list[i]) {
          same = false;
          break;
        }
      }
      if (same) return;
    }
    this.list = next;
    this.dirty = false;
    gpu.setPickingList(next.slice());
  }

  private async nearMiss(x: number, y: number, radius: number): Promise<AbstractMesh | null> {
    if (this.disposed || radius <= 0) return null;
    const ring: IVector2Like[] = [];
    for (let i = 0; i < RING_POINTS; i++) {
      const a = (i / RING_POINTS) * Math.PI * 2;
      ring.push({ x: x + Math.cos(a) * radius, y: this.pickY(y + Math.sin(a) * radius) });
    }
    // WebGL reads the ring back as ONE rectangle. WebGPU must NOT: its
    // readback pads every row to 256 bytes, but GPUPicker sizes its buffer
    // for packed rows and (with noDataConversion) copies the whole padded
    // range into it — a 13x13 rectangle overflows and throws "offset is out
    // of bounds" — and its rectangle offset maths assumes packed rows too.
    // A 1x1 readback is one padded row, which does fit, so WebGPU reads the
    // ring point by point.
    const g = this.ensureGpu();
    if (!g || this.disposed) return null;
    const res = await g.multiPickAsync(ring, false, {
      readbackStrategy: this.scene.getEngine().isWebGPU
        ? GPUMultiPickReadbackStrategy.Individual
        : GPUMultiPickReadbackStrategy.Rectangle,
    });
    if (this.disposed || this.gpu !== g || !res) return null;
    for (const m of res.meshes) {
      if (!m) continue;
      const md = m.metadata as SoulMeta | null | undefined;
      if (md?.liveNpc || md?.selfWisp || md?.throughDoorNpc) return m;
    }
    return null;
  }
}

export function setPixelPicker(scene: Scene, picker: PixelPicker | null): void {
  if (picker) PICKERS.set(scene, picker);
  else PICKERS.delete(scene);
}

export function getPixelPicker(scene: Scene): PixelPicker | null {
  return PICKERS.get(scene) ?? null;
}
