/**
 * TEXTURE PREWARM ORCHESTRATOR — IndexedDB-first hydration + 2-worker parallel
 * cold painting + singleflight deduplication across all tiers.
 */
import PaintWorker from './texPaint.worker?worker&inline';
import type { TexPaintJob, TexPaintResult } from './texPaint.worker';
import { texCache } from './texCache';
import {
  BASE_LAYERS, NATURE_LAYERS, NATURE_PAINT_VER, S as NATURE_SIZE, expectedMipChainBytes,
  getNatureBase, getNatureBuiltOnly, hydrateNatureBase, hydrateNatureBuilt,
  packMipChain, paintTilesYielded, setCobblePixels, unpackMipChain,
} from './natureTilesPaint';
import { KIT_COBBLE_VER, KIT_CORE_KEYS, KIT_PAINTERS, KIT_PAINT_VER, KIT_TILE_BYTES, paintCobble, unpackKitBatch } from './settlementKitPaint';
import { getKitPixels, hasCoreKitPixels, hydrateKitPixels } from './settlementKit';
import { GLASS_KEYS, GLASS_PAINTERS, GLASS_PAINT_VER, GLASS_TOTAL_BYTES, unpackGlassBuffer } from './castleWindowsPaint';
import { hasAllGlassPixels, hydrateGlassPixels } from './castleWindows';
import { BIOME_LAYER_COUNT, BIOME_TILES_VER, TILE_SIZE as BIOME_SIZE, hasBiomeTiles, hydrateBiomeTiles, paintBiomeTiles } from '../world/atlas/biomeTiles';
import { DETAIL_LAYERS, DETAIL_TILES_VER, DETAIL_TILE_SIZE, hasDetailTiles, hydrateDetailTiles, paintDetailTiles } from '../world/county/detailTiles';

const BUILT_LAYERS = NATURE_LAYERS.length - BASE_LAYERS;

/** Explicit version tags per cache family (nature:built embeds BOTH nature + cobble versions). */
export const TEX_SLOT_VERSIONS = {
  'nature:base': String(NATURE_PAINT_VER),
  'nature:built': `${NATURE_PAINT_VER}_${KIT_COBBLE_VER}`,
  'kit:cobble': String(KIT_COBBLE_VER),
  'kit:core11': String(KIT_PAINT_VER),
  'glass:all': String(GLASS_PAINT_VER),
  'atlas:biome': String(BIOME_TILES_VER),
  'county:detail': String(DETAIL_TILES_VER),
} as const;
export type TexSlot = keyof typeof TEX_SLOT_VERSIONS;
export const texCacheKey = (slot: TexSlot): string => `${slot}:v${TEX_SLOT_VERSIONS[slot]}`;

const SESSION_SLOTS: readonly TexSlot[] = ['kit:core11', 'nature:base', 'glass:all', 'nature:built', 'kit:cobble'];
const yieldNow = () => new Promise<void>((r) => setTimeout(r, 0));
const isValidMean = (m: unknown, layers: number): m is [number, number, number][] =>
  Array.isArray(m) && m.length === layers && m.every((c) => Array.isArray(c) && c.length === 3 && c.every((n) => typeof n === 'number' && Number.isFinite(n)));
const isSameKeys = (m: unknown, exp: readonly string[]): boolean =>
  Array.isArray(m) && m.length === exp.length && exp.every((k, i) => m[i] === k);

interface SlotSpec {
  priority: number;
  isHydrated(): boolean;
  validate(bytes: ArrayBuffer, meta: unknown): boolean;
  hydrate(bytes: ArrayBuffer, meta: unknown): boolean;
  job(id: number, coalesceCobble: boolean): TexPaintJob;
  fallback(coalesceCobble: boolean): Promise<{ bytes: ArrayBuffer; meta?: unknown; cobble?: ArrayBuffer }>;
}

function mipSpec(
  priority: number, size: number, layers: number, isHydrated: () => boolean,
  apply: (t: { size: number; layers: number; mips: Uint8Array<ArrayBuffer>[]; mean: [number, number, number][] }) => void,
  job: SlotSpec['job'],
  paint: () => Promise<{ mips: Uint8Array[]; mean: [number, number, number][]; cobble?: ArrayBuffer }>,
): SlotSpec {
  const bytesLen = expectedMipChainBytes(size, layers);
  return {
    priority, isHydrated,
    validate: (b, m) => b.byteLength === bytesLen && isValidMean(m, layers),
    hydrate: (b, m) => {
      const mips = isValidMean(m, layers) ? unpackMipChain(b, size, layers) : null;
      if (!mips) return false;
      apply({ size, layers, mips, mean: m as [number, number, number][] });
      return true;
    },
    job,
    fallback: async () => { const t = await paint(); return { bytes: packMipChain(t.mips), meta: t.mean, cobble: t.cobble }; },
  };
}

const SLOTS: Record<TexSlot, SlotSpec> = {
  'kit:core11': {
    priority: 0, isHydrated: hasCoreKitPixels,
    validate: (b, m) => b.byteLength === KIT_CORE_KEYS.length * KIT_TILE_BYTES && isSameKeys(m, KIT_CORE_KEYS),
    hydrate: (b, m) => {
      const map = isSameKeys(m, KIT_CORE_KEYS) ? unpackKitBatch(b, KIT_CORE_KEYS) : null;
      if (!map) return false;
      for (const [k, px] of map) hydrateKitPixels(k, px);
      return true;
    },
    job: (id) => ({ id, kind: 'kit-batch', keys: [...KIT_CORE_KEYS] }),
    fallback: async () => {
      const out = new Uint8ClampedArray(KIT_CORE_KEYS.length * KIT_TILE_BYTES);
      for (let i = 0; i < KIT_CORE_KEYS.length; i++) { out.set(getKitPixels(KIT_CORE_KEYS[i]) ?? KIT_PAINTERS[KIT_CORE_KEYS[i]](), i * KIT_TILE_BYTES); await yieldNow(); }
      return { bytes: out.buffer, meta: [...KIT_CORE_KEYS] };
    },
  },
  'nature:base': mipSpec(1, NATURE_SIZE, BASE_LAYERS, () => !!getNatureBase(), hydrateNatureBase, (id) => ({ id, kind: 'nature-base' }), () => paintTilesYielded(0, BASE_LAYERS)),
  'glass:all': {
    priority: 2, isHydrated: hasAllGlassPixels,
    validate: (b, m) => b.byteLength === GLASS_TOTAL_BYTES && isSameKeys(m, GLASS_KEYS),
    hydrate: (b, m) => {
      const map = isSameKeys(m, GLASS_KEYS) ? unpackGlassBuffer(b) : null;
      if (!map) return false;
      for (const k of GLASS_KEYS) hydrateGlassPixels(k, map[k]);
      return true;
    },
    job: (id) => ({ id, kind: 'glass' }),
    fallback: async () => {
      const out = new Uint8ClampedArray(GLASS_TOTAL_BYTES);
      let off = 0;
      for (const k of GLASS_KEYS) { const px = GLASS_PAINTERS[k](); out.set(px, off); off += px.byteLength; await yieldNow(); }
      return { bytes: out.buffer, meta: [...GLASS_KEYS] };
    },
  },
  'nature:built': mipSpec(
    3, NATURE_SIZE, BUILT_LAYERS, () => !!getNatureBuiltOnly(), hydrateNatureBuilt,
    (id, c) => ({ id, kind: 'nature-built', cobble: c ? undefined : getKitPixels('cobble') }),
    async () => {
      let cobble = getKitPixels('cobble');
      let freshBuf: ArrayBuffer | undefined;
      if (!cobble) { const fresh = paintCobble(); cobble = fresh; freshBuf = fresh.buffer; await yieldNow(); }
      setCobblePixels(cobble);
      const tiles = await paintTilesYielded(BASE_LAYERS, NATURE_LAYERS.length);
      setCobblePixels(null);
      return { mips: tiles.mips, mean: tiles.mean, cobble: freshBuf };
    },
  ),
  'kit:cobble': {
    priority: 4, isHydrated: () => !!getKitPixels('cobble'),
    validate: (b) => b.byteLength === KIT_TILE_BYTES,
    hydrate: (b) => { if (b.byteLength !== KIT_TILE_BYTES) return false; hydrateKitPixels('cobble', new Uint8ClampedArray(b)); return true; },
    job: (id) => ({ id, kind: 'kit-cobble' }),
    fallback: async () => ({ bytes: paintCobble().buffer }),
  },
  'atlas:biome': mipSpec(5, BIOME_SIZE, BIOME_LAYER_COUNT, hasBiomeTiles, hydrateBiomeTiles, (id) => ({ id, kind: 'atlas-biome' }), async () => paintBiomeTiles()),
  'county:detail': mipSpec(6, DETAIL_TILE_SIZE, DETAIL_LAYERS.length, hasDetailTiles, hydrateDetailTiles, (id) => ({ id, kind: 'county-detail' }), async () => paintDetailTiles()),
};

// --- 2-worker pool (terminates cleanly when idle) --------------------------
const MAX_WORKERS = 2;
const idleWorkers: Worker[] = [];
const jobQueue: { job: TexPaintJob; resolve: (r: TexPaintResult) => void; reject: (e: Error) => void }[] = [];
let busyWorkers = 0, nextJobId = 1, idleTimer: ReturnType<typeof setTimeout> | null = null;
let workersBroken = typeof PaintWorker !== 'function';

function scheduleIdleShutdown(): void {
  if (busyWorkers > 0 || jobQueue.length > 0 || idleWorkers.length === 0) return;
  if (idleTimer !== null) clearTimeout(idleTimer);
  idleTimer = setTimeout(() => { idleTimer = null; while (idleWorkers.length > 0) { try { idleWorkers.pop()!.terminate(); } catch { /* ignore */ } } }, 600);
  (idleTimer as unknown as { unref?: () => void }).unref?.();
}

function pumpWorkers(): void {
  if (idleTimer !== null && (jobQueue.length > 0 || busyWorkers > 0)) { clearTimeout(idleTimer); idleTimer = null; }
  while (jobQueue.length > 0 && (idleWorkers.length > 0 || busyWorkers < MAX_WORKERS)) {
    let w = idleWorkers.pop();
    if (!w) {
      try { w = new PaintWorker(); } catch (err) {
        workersBroken = true;
        const e = err instanceof Error ? err : new Error(String(err));
        while (jobQueue.length > 0) jobQueue.shift()!.reject(e);
        return;
      }
    }
    const item = jobQueue.shift()!;
    busyWorkers++;
    const worker = w;
    const finish = (ok: boolean, payload: TexPaintResult | Error) => {
      worker.onmessage = worker.onerror = worker.onmessageerror = null;
      busyWorkers--;
      if (ok) { idleWorkers.push(worker); item.resolve(payload as TexPaintResult); }
      else { try { worker.terminate(); } catch { /* ignore */ } item.reject(payload as Error); }
      pumpWorkers(); scheduleIdleShutdown();
    };
    worker.onmessage = (ev: MessageEvent<TexPaintResult>) => ev.data.ok ? finish(true, ev.data) : finish(false, new Error(ev.data.error));
    worker.onerror = (ev) => finish(false, new Error(ev.message || 'worker error'));
    worker.onmessageerror = () => finish(false, new Error('worker message error'));
    try { worker.postMessage(item.job); } catch (err) { finish(false, err instanceof Error ? err : new Error(String(err))); }
  }
}

const runWorkerJob = (job: TexPaintJob): Promise<TexPaintResult> =>
  workersBroken ? Promise.reject(new Error('worker unavailable')) : new Promise((resolve, reject) => { jobQueue.push({ job, resolve, reject }); pumpWorkers(); });

// --- Singleflight IDB-first orchestration ----------------------------------
const inflight = new Map<TexSlot, Promise<void>>();
let sweptOnce = false, sessionStarted = false;
const persist = (slot: TexSlot, bytes: ArrayBuffer, meta?: unknown) => { void texCache.put({ key: texCacheKey(slot), family: slot, ver: TEX_SLOT_VERSIONS[slot], bytes, meta }); };

async function paintSlot(slot: TexSlot, coalesceCobble: boolean): Promise<void> {
  const t0 = performance.now(), spec = SLOTS[slot];
  let how = 'worker', result: { bytes: ArrayBuffer; meta?: unknown; cobble?: ArrayBuffer };
  try {
    const res = await runWorkerJob(spec.job(nextJobId++, coalesceCobble));
    if (!res.ok) throw new Error(res.error);
    result = res;
  } catch {
    how = 'main, yielded';
    result = await spec.fallback(coalesceCobble);
  }
  if (result.cobble) { SLOTS['kit:cobble'].hydrate(result.cobble, undefined); persist('kit:cobble', result.cobble); }
  spec.hydrate(result.bytes, result.meta);
  persist(slot, result.bytes, result.meta);
  console.info(`[tex] painted ${slot}${result.cobble ? '+cobble' : ''} in ${Math.round(performance.now() - t0)} ms (${how})`);
}

function ensureSlots(slots: readonly TexSlot[]): Promise<void> {
  const waiters: Promise<void>[] = [], toStart: TexSlot[] = [], resolvers = new Map<TexSlot, () => void>();
  for (const slot of slots) {
    if (SLOTS[slot].isHydrated()) continue;
    const had = inflight.get(slot);
    if (had) { waiters.push(had); continue; }
    let resolve!: () => void;
    const p = new Promise<void>((r) => { resolve = r; }).finally(() => inflight.delete(slot));
    inflight.set(slot, p); resolvers.set(slot, resolve); toStart.push(slot); waiters.push(p);
  }
  if (toStart.length > 0) {
    void (async () => {
      const t0 = performance.now(), misses: TexSlot[] = [];
      let hitsCount = 0;
      try {
        const hits = await texCache.getMany(toStart.map((s) => ({ key: texCacheKey(s), validate: (b, m) => SLOTS[s].validate(b, m) })));
        if (!sweptOnce) { sweptOnce = true; void texCache.sweepStale(TEX_SLOT_VERSIONS).catch(() => undefined); }
        for (const s of toStart) {
          const hit = hits.get(texCacheKey(s));
          if (hit && SLOTS[s].hydrate(hit.bytes, hit.meta)) { hitsCount++; resolvers.get(s)?.(); resolvers.delete(s); }
          else misses.push(s);
        }
        if (hitsCount > 0) console.info(`[tex] hydrated ${hitsCount}/${toStart.length} sets from IDB in ${Math.round(performance.now() - t0)} ms`);
      } catch { misses.push(...toStart.filter((s) => resolvers.has(s))); }
      if (misses.length === 0) return;
      misses.sort((a, b) => SLOTS[a].priority - SLOTS[b].priority);
      const coalesce = misses.includes('nature:built') && misses.includes('kit:cobble');
      await Promise.all(
        misses.filter((s) => !(s === 'kit:cobble' && coalesce)).map((s) =>
          paintSlot(s, s === 'nature:built' && coalesce).catch((err) => console.warn(`[tex] prewarm ${s} failed:`, err)).finally(() => {
            resolvers.get(s)?.(); resolvers.delete(s);
            if (s === 'nature:built' && coalesce) { resolvers.get('kit:cobble')?.(); resolvers.delete('kit:cobble'); }
          }),
        ),
      );
    })().finally(() => { for (const r of resolvers.values()) r(); resolvers.clear(); });
  }
  return waiters.length === 0 ? Promise.resolve() : Promise.all(waiters).then(() => undefined);
}

// --- Public API (locked cross-slice contract) ------------------------------
export function prewarmSessionTextures(): void { if (!sessionStarted) { sessionStarted = true; void ensureSlots(SESSION_SLOTS).catch(() => undefined); } }
export const prewarmKeepTextures = (includeWild: boolean): Promise<void> => ensureSlots(includeWild ? ['kit:core11', 'glass:all', 'nature:base'] : ['kit:core11', 'glass:all']);
export const prewarmSettlementTextures = (): Promise<void> => ensureSlots(SESSION_SLOTS);
export const prewarmAtlasTiles = (): Promise<void> => ensureSlots(['atlas:biome']);
export const prewarmCountyTiles = (): Promise<void> => ensureSlots(['atlas:biome', 'county:detail']);
export const clearTextureCache = (): Promise<void> => texCache.clear();
export const prewarmNatureSlot = (built: boolean): Promise<void> => ensureSlots(built ? ['nature:base', 'nature:built', 'kit:cobble'] : ['nature:base']);
