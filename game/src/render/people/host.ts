import '@babylonjs/loaders/glTF';
import { LoadAssetContainerAsync, VertexBuffer } from '@babylonjs/core';
import type { AssetContainer, Mesh, Scene } from '@babylonjs/core';
import { settings } from '../../core/settings';
import { attachContainerLod, packedParts, uniformBones } from './figure';
import { catalogReady, type Carriage } from './catalog';
import { lodModeFromSearch, preloadPerson, wearing, type Person } from './person';
import { isRefused, surfaceGpuErrors } from './gpuGate';
import type { BodyPalette, PaletteEntry } from './style';
import { decimatePacked, type IndexArray, type LodPartMeta, type LodResult } from './decimate';
import DecimateWorker from './decimate.worker?worker&inline';
import type { DecimateRequest, DecimateResponse } from './decimate.worker';
import { getCachedLod, putCachedLod } from './lodCache';

/**
 * The 3D people's DATA PATH (people-look P4; the contract is
 * spikes/mannequin/gamemap/GAME_INTERFACE.md, which this follows and may not
 * change):
 *
 *   - a payload's `body: {key, ready}` for a MET soul (or the player);
 *     `body: null` means no body will come: the ghost, exactly as before;
 *   - ready -> GET /api/body/{cid}/{key} (a key never changes its content,
 *     so it is cached by key for the scene's life) and the wisp is upgraded
 *     IN PLACE once the file and its clips are in;
 *   - not ready -> the ghost stays, and ONE poller per host asks
 *     /api/body/status?ids= every 4 s for the pending souls on screen. It is a
 *     plain timer: the idle pulse is disabled under navigator.webdriver and
 *     must never carry this;
 *   - a CHANGED key (new clothes) keeps the old body until the new one has
 *     loaded; never back to a ghost once a person, unless the setting goes off;
 *   - the "3D people" setting (and `?people=0|1`) turns every person back
 *     into its ghost, or back again, live.
 *
 * One host per WispKit (so per tier scene); disposed with the scene.
 */

export interface BodyRef {
  key: string;
  ready: boolean;
  /** The re-dye (`body.palette`): the key covers geometry only, so the same
   *  file can come in other colours. Null when the payload sends none. */
  palette: BodyPalette | null;
  /** The palette, serialised (keys sorted): '' for none. Compared, never the palette itself. */
  palSig: string;
  /** Did the entry carry a `palette` key at all (the status poll may not). */
  hasPalette: boolean;
}

const PAL_KEYS = ['hex', 'dye2_hex', 'trim_hex', 'lining_hex', 'fabric', 'pattern'] as const;

/** A payload's `body.palette`, kept to its known string fields; null if absent or empty. */
function paletteOf(raw: unknown): BodyPalette | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const out: BodyPalette = {};
  let n = 0;
  for (const [g, e] of Object.entries(raw as Record<string, unknown>)) {
    if (!e || typeof e !== 'object') continue;
    const entry: PaletteEntry = {};
    for (const k of PAL_KEYS) {
      const v = (e as Record<string, unknown>)[k];
      if (typeof v === 'string') entry[k] = v;
    }
    out[g] = entry;
    n++;
  }
  return n ? out : null;
}

function paletteSig(p: BodyPalette | null): string {
  if (!p) return '';
  return JSON.stringify(Object.keys(p).sort().map((g) => [g, ...PAL_KEYS.map((k) => p[g][k] ?? null)]));
}

/** Read a payload entry's `body` field, if it carries a well-formed one. */
export function bodyRefOf(entry: unknown): BodyRef | null {
  const b = (entry as { body?: unknown } | null | undefined)?.body as
    { key?: unknown; ready?: unknown; palette?: unknown } | null | undefined;
  if (!b || typeof b.key !== 'string' || !/^[0-9a-f]{16}$/.test(b.key)) return null;
  const palette = paletteOf(b.palette);
  return { key: b.key, ready: b.ready === true, palette, palSig: paletteSig(palette), hasPalette: 'palette' in b };
}

/** The switch: the setting, unless the URL says otherwise (`?people=0|1`). */
export function peopleOn(): boolean {
  try {
    const q = new URLSearchParams(location.search).get('people');
    if (q === '0') return false;
    if (q === '1') return true;
  } catch {
    /* headless tooling: fall through to the setting */
  }
  return settings.current.people3d !== false;
}

/** What the host asks of a wisp (wisps.ts implements it). */
export interface PersonSlot {
  readonly cid: string;
  /** False once the wisp is gone. */
  alive(): boolean;
  /** On show (enabled): only those are polled for. */
  visible(): boolean;
  carriage(): Carriage;
  /** The key of the body it wears now, or null (a ghost). */
  wornKey(): string | null;
  /** Wear this body (an upgrade from the ghost, or a change of clothes). */
  wear(key: string, container: AssetContainer): void;
  /** Back to the ghost (the setting went off). */
  unwear(): void;
}

interface Want {
  slot: PersonSlot;
  ref: BodyRef | null;
  /** The key being fetched for this slot right now. */
  loading: string | null;
  /** The Person this host dressed the slot in (to re-dye it), and what it is painted with now. */
  worn: Person | null;
  paintSig: string;
}

const POLL_MS = 4000;
const STATUS_MAX = 64;
const LOADS_AT_ONCE = 4;
const CID_RE = /^[0-9A-Za-z_-]{8,64}$/;

/**
 * Every material's light cap, held across a body load. Babylon's glTF loader
 * ends every load by raising EVERY material in the scene to the scene's light
 * count (`max(own, scene.lights.length)`); a body loads into the live scene,
 * so without this a body becoming ready would change how the whole room is
 * lit (and can push a material past WebGPU's uniform-buffer limit, which
 * blacks out the frame: gpuGate.ts). Materials made while the load runs are
 * read once their maker has set them (a microtask later).
 */
function holdLightCaps(scene: Scene): { restore(): void } {
  type Lit = { maxSimultaneousLights?: number };
  const held = new Map<Lit, number>();
  const note = (m: Lit): void => {
    if (typeof m.maxSimultaneousLights === 'number' && !held.has(m)) held.set(m, m.maxSimultaneousLights);
  };
  for (const m of scene.materials) note(m as Lit);
  const added = scene.onNewMaterialAddedObservable.add((m) => queueMicrotask(() => note(m as Lit)));
  return {
    restore(): void {
      scene.onNewMaterialAddedObservable.remove(added);
      for (const [m, n] of held) if (m.maxSimultaneousLights !== n) m.maxSimultaneousLights = n;
    },
  };
}

let lodWorker: Worker | null = null, lodWorkerDead = false, lodReqId = 0;
const lodPending = new Map<number, { resolve: (r: LodResult) => void; reject: (e: Error) => void }>();

function decimateOffThread(positions: Float32Array, colors: Float32Array, indices: IndexArray, parts: LodPartMeta[]): Promise<LodResult> {
  if (!lodWorker && !lodWorkerDead && typeof DecimateWorker === 'function') {
    try {
      const w = new DecimateWorker();
      w.onmessage = (e: MessageEvent<DecimateResponse>) => {
        const p = lodPending.get(e.data.id); if (!p) return;
        lodPending.delete(e.data.id);
        if (e.data.ok) p.resolve(e.data.result); else p.reject(new Error(e.data.error));
      };
      w.onerror = (e) => {
        lodWorkerDead = true; lodWorker = null; w.terminate();
        const err = new Error(e.message || 'lod worker error');
        for (const p of lodPending.values()) p.reject(err); lodPending.clear();
      };
      lodWorker = w;
    } catch { lodWorkerDead = true; }
  }
  if (!lodWorker) return new Promise((res) => setTimeout(() => res(decimatePacked(positions, colors, indices, parts)), 0));
  const id = ++lodReqId;
  return new Promise<LodResult>((resolve, reject) => {
    lodPending.set(id, { resolve, reject });
    try { lodWorker!.postMessage({ id, positions, colors, indices, parts } satisfies DecimateRequest, [positions.buffer, colors.buffer, indices.buffer]); }
    catch (err) { lodPending.delete(id); reject(err instanceof Error ? err : new Error(String(err))); }
  });
}

export class PeopleHost {
  private readonly wants = new Map<PersonSlot, Want>();
  private readonly containers = new Map<string, Promise<AssetContainer>>();
  private readonly settled: AssetContainer[] = [];
  private readonly lodStarted = new Set<string>();
  private timer: ReturnType<typeof setInterval> | null = null;
  private polling = false;
  private on = peopleOn();
  private paused = false;
  private disposed = false;
  private active = 0;
  private readonly queue: Array<() => void> = [];
  private readonly onSettings = (): void => this.recheck();

  constructor(private readonly scene: Scene, private readonly base: string) {
    window.addEventListener('sovereign:settings', this.onSettings);
    scene.onDisposeObservable.addOnce(() => this.dispose());
    // WebGPU validation errors reach the console (and so the F8 report)
    surfaceGpuErrors(scene.getEngine());
  }

  /** A payload said this about a wisp's body (null: no body will come). */
  want(slot: PersonSlot, ref: BodyRef | null): void {
    if (this.disposed || !CID_RE.test(slot.cid)) return;
    let w = this.wants.get(slot);
    if (!w) {
      w = { slot, ref: null, loading: null, worn: null, paintSig: '' };
      this.wants.set(slot, w);
    }
    // body: null keeps whatever is worn (never back to a ghost once a person)
    if (!ref) {
      if (!slot.wornKey()) w.ref = null;
      this.ensurePoll();
      return;
    }
    w.ref = ref;
    this.pursue(w);
  }

  forget(slot: PersonSlot): void {
    this.wants.delete(slot);
  }

  /** Pause/resume polling and settings listener without disposing cached AssetContainers (Idea 2). */
  setPaused(paused: boolean): void {
    if (this.disposed || this.paused === paused) return;
    this.paused = paused;
    if (paused) { this.stopPoll(); window.removeEventListener('sovereign:settings', this.onSettings); }
    else {
      window.addEventListener('sovereign:settings', this.onSettings); this.recheck();
      if (this.on) for (const w of [...this.wants.values()]) if (w.slot.alive()) this.pursue(w);
      this.ensurePoll();
    }
  }

  private pursue(w: Want): void {
    if (!this.on || this.disposed || this.paused || !w.ref) return this.ensurePoll();
    const { key, ready } = w.ref;
    this.repaintWorn(w);
    if (!ready) return this.ensurePoll();
    // a body this GPU refused (gpuGate.ts) stays a ghost for the session
    if (isRefused(key)) return;
    if (w.slot.wornKey() === key || w.loading === key) return this.ensurePoll();
    w.loading = key;
    const cid = w.slot.cid;
    const carriage = w.slot.carriage();
    void Promise.all([this.load(cid, key), preloadPerson(carriage), catalogReady()])
      .then(([c]) => {
        if (w.loading === key) w.loading = null;
        // still wanted, still here, still on, and still the newest clothes asked for
        if (this.disposed || this.paused || !this.on || !w.slot.alive() || this.wants.get(w.slot) !== w) return;
        const r = w.ref;
        if (r?.key !== key) return;
        // painted from the palette asked for NOW (a re-dye may have come while it loaded)
        const p = wearing(r.palette, () => w.slot.wear(key, c));
        if (p && !p.gone && w.slot.wornKey() === key) {
          w.worn = p;
          w.paintSig = r.palSig;
        }
      })
      .catch((e) => {
        if (w.loading === key) w.loading = null;
        console.warn(`[people] body ${cid}/${key} not shown`, e);
      });
    this.ensurePoll();
  }

  /**
   * A re-dye, without a re-bake: the body worn now is repainted IN PLACE (its
   * own palette texture; the cached file is never touched). Detected by the
   * serialised palette, so a payload repeating the same paints costs a string
   * compare.
   *   - the same key: the palette is the body's paint (a garment it no longer
   *     names goes back to the file's colour);
   *   - a NEW key still loading (or baking): the old body keeps showing, and
   *     only the garments the new palette names that this body also wears take
   *     their new colour now; the rest waits for the new body.
   */
  private repaintWorn(w: Want): void {
    const ref = w.ref;
    const p = w.worn;
    if (!ref || !p || p.gone || w.slot.wornKey() !== p.key) return;
    if (p.key === ref.key) {
      if (w.paintSig === ref.palSig) return;
      p.repaint(ref.palette, false);
      w.paintSig = ref.palSig;
    } else if (ref.palette) {
      const sig = `old:${ref.palSig}`;
      if (w.paintSig === sig) return;
      p.repaint(ref.palette, true);
      w.paintSig = sig;
    }
  }

  /** The file for a key, once per scene (a key's content never changes). */
  private load(cid: string, key: string): Promise<AssetContainer> {
    let p = this.containers.get(key);
    if (!p) {
      const url = `${this.base}/api/body/${encodeURIComponent(cid)}/${key}`;
      p = this.slot().then(async (release) => {
        const caps = holdLightCaps(this.scene);
        try {
          const c = await LoadAssetContainerAsync(url, this.scene, { pluginExtension: '.glb' });
          for (const sk of c.skeletons) uniformBones(sk);
          if (this.disposed) {
            c.dispose();
            throw new Error('scene gone');
          }
          this.settled.push(c);
          this.buildLod(key, c);
          return c;
        } finally {
          caps.restore();
          release();
        }
      });
      p.catch(() => {
        if (this.containers.get(key) === p) this.containers.delete(key);
      });
      this.containers.set(key, p);
    }
    return p;
  }

  /** At most LOADS_AT_ONCE files in flight: a hall of thirty does not open thirty sockets. */
  private slot(): Promise<() => void> {
    return new Promise((resolve) => {
      const go = (): void => {
        this.active++;
        resolve(() => {
          this.active--;
          this.queue.shift()?.();
        });
      };
      if (this.active < LOADS_AT_ONCE) go();
      else this.queue.push(go);
    });
  }

  private pending(): Want[] {
    const out: Want[] = [];
    for (const w of this.wants.values()) {
      if (!w.slot.alive()) {
        this.wants.delete(w.slot);
        continue;
      }
      if (w.ref && !w.ref.ready && w.slot.visible()) out.push(w);
    }
    return out;
  }

  private buildLod(key: string, container: AssetContainer): void {
    if (this.disposed || this.scene.isDisposed || this.lodStarted.has(key) || lodModeFromSearch() === 0) return;
    const parts = packedParts(container), mesh = container.meshes.find((m) => m.getTotalVertices() > 0) as Mesh | undefined;
    const pos = mesh?.geometry ? mesh.getVerticesData(VertexBuffer.PositionKind) : null;
    const col = pos ? mesh!.getVerticesData(VertexBuffer.ColorKind) : null, idx = col ? mesh!.getIndices() : null;
    if (!parts || !pos || !col || !idx || idx.length < 300) return;
    this.lodStarted.add(key);
    const nV = mesh!.getTotalVertices(), n0 = idx.length;
    void (async () => {
      const cached = await getCachedLod(key, n0, nV);
      if (this.disposed || this.scene.isDisposed) return;
      if (cached) { attachContainerLod(container, cached.lod1, cached.lod2); return; }
      const meta: LodPartMeta[] = parts.map((p) => ({ index: p.index, name: p.name, extras: p.extras }));
      const res = await decimateOffThread(new Float32Array(pos), new Float32Array(col), nV <= 65535 ? new Uint16Array(idx) : new Uint32Array(idx), meta);
      void putCachedLod(key, res, n0, nV);
      if (!this.disposed && !this.scene.isDisposed) attachContainerLod(container, res.lod1, res.lod2);
    })().catch((e) => console.warn(`[people] lod ${key} skipped`, e));
  }

  private ensurePoll(): void {
    if (this.disposed || this.paused || !this.on) return this.stopPoll();
    if (this.timer) return;
    if (this.pending().length === 0) return;
    this.timer = setInterval(() => void this.poll(), POLL_MS);
  }

  private stopPoll(): void {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
  }

  private async poll(): Promise<void> {
    if (this.polling || this.disposed || this.paused) return;
    const pend = this.pending();
    if (pend.length === 0 || !this.on) {
      this.stopPoll();
      return;
    }
    this.polling = true;
    try {
      const byCid = new Map<string, Want[]>();
      for (const w of pend) {
        const l = byCid.get(w.slot.cid);
        if (l) l.push(w);
        else byCid.set(w.slot.cid, [w]);
      }
      const ids = [...byCid.keys()].slice(0, STATUS_MAX);
      const r = await fetch(`${this.base}/api/body/status?ids=${ids.map(encodeURIComponent).join(',')}`);
      if (!r.ok || this.disposed || this.paused) return;
      const j = (await r.json()) as { bodies?: Record<string, { key?: unknown; ready?: unknown } | null> };
      if (this.disposed || this.paused) return;
      for (const cid of ids) {
        const b = j.bodies?.[cid];
        for (const w of byCid.get(cid) ?? []) {
          if (b === null) {
            // no body will come (service off, or not met): leave the ghost alone
            w.ref = null;
            continue;
          }
          const ref = bodyRefOf({ body: b });
          if (!ref) continue;
          // a status answer without a palette says nothing about the paint: keep the payload's
          if (!ref.hasPalette && w.ref?.key === ref.key) {
            ref.palette = w.ref.palette;
            ref.palSig = w.ref.palSig;
            ref.hasPalette = w.ref.hasPalette;
          }
          // a newer payload may have asked for other clothes meanwhile: the poll only answers its own key's soul
          w.ref = ref;
          this.pursue(w);
        }
      }
    } catch {
      /* the server may be between worlds: ask again next time */
    } finally {
      this.polling = false;
      if (this.paused || this.pending().length === 0) this.stopPoll();
    }
  }

  /** The setting (or nothing) changed: every person back to a ghost, or back again. */
  private recheck(): void {
    const on = peopleOn();
    if (on === this.on) return;
    this.on = on;
    for (const w of [...this.wants.values()]) {
      if (!w.slot.alive()) {
        this.wants.delete(w.slot);
        continue;
      }
      if (!on) {
        w.loading = null;
        if (w.slot.wornKey()) w.slot.unwear();
      } else {
        this.pursue(w);
      }
    }
    if (on) this.ensurePoll();
    else this.stopPoll();
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.stopPoll();
    window.removeEventListener('sovereign:settings', this.onSettings);
    this.wants.clear();
    this.lodStarted.clear();
    for (const c of this.settled) c.dispose();
    this.settled.length = 0;
    this.containers.clear();
  }
}
