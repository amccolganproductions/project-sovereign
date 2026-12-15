import test from 'node:test';
import assert from 'node:assert/strict';
import {
  KIT_COBBLE_VER, KIT_CORE_KEYS, KIT_PAINTERS, KIT_PAINT_VER, KIT_SIZE, KIT_TILE_BYTES,
  grabKitPainter, paintCobble, paintKitBatch, paintKitRows, unpackKitBatch, type KitTexture,
} from '../src/render/settlementKitPaint';
import {
  GLASS_KEYS, GLASS_PAINTERS, GLASS_PAINT_VER, GLASS_SIZES, GLASS_TOTAL_BYTES,
  paintAllGlass, paintLeaded, paintShutter, paintStained, unpackGlassBuffer,
} from '../src/render/castleWindowsPaint';
import {
  BASE_LAYERS, NATURE_LAYERS, NATURE_PAINT_VER, S as NATURE_SIZE,
  expectedMipChainBytes, packMipChain, paintTiles, setCobblePixels, unpackMipChain,
} from '../src/render/natureTilesPaint';
import { BIOME_LAYER_COUNT, BIOME_TILES_VER, TILE_SIZE as BIOME_SIZE, biomeTiles, hasBiomeTiles, paintBiomeTiles } from '../src/world/atlas/biomeTiles';
import { BIOME_LAYERS } from '../src/world/atlas/landcover';
import { DETAIL_LAYERS, DETAIL_TILES_VER, DETAIL_TILE_SIZE, detailTiles, hasDetailTiles, paintDetailTiles } from '../src/world/county/detailTiles';
import { createTexCache, TEX_CACHE_STORE } from '../src/render/texCache';
import { TEX_SLOT_VERSIONS, prewarmAtlasTiles, prewarmCountyTiles, texCacheKey } from '../src/render/texPrewarm';

function makeMockIdb(opts: { throwOnOpen?: Error; failOnPut?: boolean; blocked?: boolean } = {}) {
  const store = new Map<string, unknown>();
  const stores = new Set<string>();
  let openCalls = 0;
  const makeReq = <T>(exec: (ok: (v: T) => void, fail: (e: Error) => void) => void): IDBRequest<T> => {
    const req = { result: undefined as T, error: null, onsuccess: null, onerror: null } as unknown as IDBRequest<T>;
    queueMicrotask(() => exec(
      (v) => { (req as { result: T }).result = v; req.onsuccess?.({ target: req } as unknown as Event); },
      (e) => { (req as { error: unknown }).error = e; req.onerror?.({ target: req } as unknown as Event); },
    ));
    return req;
  };
  const makeDb = (): IDBDatabase => ({
    objectStoreNames: { contains: (n: string) => stores.has(n) } as DOMStringList,
    createObjectStore: (n: string) => { stores.add(n); return {} as IDBObjectStore; },
    close: () => undefined,
    transaction: () => {
      let pending = 0, aborted = false;
      const tx = { oncomplete: null, onerror: null, onabort: null, error: null } as unknown as IDBTransaction;
      const doneOne = () => { if (--pending === 0 && !aborted) queueMicrotask(() => tx.oncomplete?.({} as Event)); };
      const failTx = (e: Error) => { if (!aborted) { aborted = true; (tx as { error: unknown }).error = e; queueMicrotask(() => tx.onerror?.({} as Event)); } };
      const objStore = {
        get: (k: string) => { pending++; return makeReq((ok) => { ok(store.get(k)); doneOne(); }); },
        put: (v: { key: string }) => { pending++; return makeReq((ok, fail) => { if (opts.failOnPut) { const e = new Error('QuotaExceededError'); fail(e); failTx(e); return; } store.set(v.key, v); ok(v.key); doneOne(); }); },
        delete: (k: string) => { pending++; return makeReq((ok) => { store.delete(k); ok(undefined); doneOne(); }); },
        clear: () => { pending++; return makeReq((ok) => { store.clear(); ok(undefined); doneOne(); }); },
        openCursor: () => {
          pending++;
          const entries = [...store.entries()];
          let idx = 0;
          const req = { result: null, error: null, onsuccess: null, onerror: null } as unknown as IDBRequest<IDBCursorWithValue | null>;
          const step = () => {
            if (idx >= entries.length) { (req as { result: null }).result = null; req.onsuccess?.({ target: req } as unknown as Event); doneOne(); return; }
            const [k, val] = entries[idx++];
            (req as { result: IDBCursorWithValue }).result = { key: k, value: val, delete: () => { store.delete(k); return makeReq((ok) => ok(undefined)); }, continue: () => queueMicrotask(step) } as unknown as IDBCursorWithValue;
            req.onsuccess?.({ target: req } as unknown as Event);
          };
          queueMicrotask(step);
          return req;
        },
      };
      return Object.assign(tx, { objectStore: () => objStore }) as unknown as IDBTransaction;
    },
  } as unknown as IDBDatabase);
  const idb = {
    open: () => {
      openCalls++;
      if (opts.throwOnOpen) throw opts.throwOnOpen;
      const req = { result: null, error: null, onupgradeneeded: null, onsuccess: null, onerror: null, onblocked: null } as unknown as IDBOpenDBRequest;
      queueMicrotask(() => {
        if (opts.blocked) { req.onblocked?.({} as IDBVersionChangeEvent); return; }
        (req as { result: IDBDatabase }).result = makeDb();
        if (!stores.has(TEX_CACHE_STORE)) req.onupgradeneeded?.({} as IDBVersionChangeEvent);
        req.onsuccess?.({} as Event);
      });
      return req;
    },
  } as unknown as IDBFactory;
  return { idb, store, getOpenCalls: () => openCalls };
}

test('extracted settlementKit and castleWindows painters are bit-identical across batch, row-step and direct paths', () => {
  const batch = paintKitBatch(KIT_CORE_KEYS);
  assert.equal(batch.buffer.byteLength, KIT_CORE_KEYS.length * KIT_TILE_BYTES);
  const unpacked = unpackKitBatch(batch.buffer, KIT_CORE_KEYS);
  assert.ok(unpacked);
  for (const k of KIT_CORE_KEYS) {
    const direct = KIT_PAINTERS[k]();
    assert.equal(direct.byteLength, KIT_TILE_BYTES);
    assert.deepEqual(unpacked.get(k), direct, `kit batch mismatch on ${k}`);
  }
  for (const k of ['frame', 'rubble', 'tile', 'cobble'] as KitTexture[]) {
    const fn = grabKitPainter(k);
    assert.ok(fn);
    const stepped = new Uint8ClampedArray(KIT_SIZE * KIT_SIZE * 4);
    for (let y = 0; y < KIT_SIZE; y += 64) paintKitRows(fn, stepped, y, Math.min(KIT_SIZE, y + 64));
    assert.deepEqual(stepped, KIT_PAINTERS[k](), `paintSteps mismatch on ${k}`);
  }
  const glass = paintAllGlass();
  assert.equal(glass.buffer.byteLength, GLASS_TOTAL_BYTES);
  const gUnpacked = unpackGlassBuffer(glass.buffer);
  assert.ok(gUnpacked);
  assert.deepEqual(gUnpacked.leaded, paintLeaded());
  assert.deepEqual(gUnpacked.stained, paintStained());
  assert.deepEqual(gUnpacked.shutter, paintShutter());
  for (const k of GLASS_KEYS) assert.equal(GLASS_PAINTERS[k]().byteLength, GLASS_SIZES[k] ** 2 * 4);
});

test('nature built tiles auto-cobble matches explicit cobble and mip-chain pack/unpack round-trips', () => {
  setCobblePixels(paintCobble());
  const withExplicit = paintTiles(BASE_LAYERS, NATURE_LAYERS.length);
  setCobblePixels(null);
  const withAuto = paintTiles(BASE_LAYERS, NATURE_LAYERS.length);
  assert.equal(withExplicit.mips.length, withAuto.mips.length);
  for (let i = 0; i < withExplicit.mips.length; i++) assert.deepEqual(withAuto.mips[i], withExplicit.mips[i]);
  const packed = packMipChain(withExplicit.mips);
  assert.equal(packed.byteLength, expectedMipChainBytes(NATURE_SIZE, NATURE_LAYERS.length - BASE_LAYERS));
  const round = unpackMipChain(packed, NATURE_SIZE, NATURE_LAYERS.length - BASE_LAYERS);
  assert.ok(round);
  for (let i = 0; i < round.length; i++) assert.deepEqual(round[i], withExplicit.mips[i]);
  assert.equal(unpackMipChain(new ArrayBuffer(16), NATURE_SIZE, 2), null);
  assert.equal(BIOME_LAYER_COUNT, BIOME_LAYERS.length);
});

test('cache keys embed explicit integer *_VER versions and nature:built embeds both nature + cobble', () => {
  for (const v of [NATURE_PAINT_VER, KIT_PAINT_VER, KIT_COBBLE_VER, GLASS_PAINT_VER, BIOME_TILES_VER, DETAIL_TILES_VER]) {
    assert.equal(Number.isInteger(v) && v >= 1, true);
  }
  assert.equal(texCacheKey('nature:base'), `nature:base:v${NATURE_PAINT_VER}`);
  assert.equal(texCacheKey('nature:built'), `nature:built:v${NATURE_PAINT_VER}_${KIT_COBBLE_VER}`);
  assert.equal(texCacheKey('kit:cobble'), `kit:cobble:v${KIT_COBBLE_VER}`);
  assert.equal(texCacheKey('kit:core11'), `kit:core11:v${KIT_PAINT_VER}`);
  assert.equal(texCacheKey('glass:all'), `glass:all:v${GLASS_PAINT_VER}`);
});

test('texCache validates bytes/meta, deletes corrupt records, sweeps stale versions, evicts LRU, and honours ?nocache=1', async () => {
  const mock = makeMockIdb();
  let clock = 1000, bypass = false;
  const cache = createTexCache({ idb: mock.idb, maxBytes: 100, touchIntervalMs: 0, noCache: () => bypass, now: () => clock });
  await cache.put({ key: 'k:good:v1', family: 'k:good', ver: '1', bytes: new Uint8Array([1, 2, 3, 4]).buffer, meta: { ok: true } });
  const hit = await cache.get('k:good:v1', (b, m) => b.byteLength === 4 && (m as { ok?: boolean })?.ok === true);
  assert.ok(hit && new Uint8Array(hit.bytes)[3] === 4);
  assert.equal(await cache.get('k:good:v1', (b) => b.byteLength === 999), null);
  assert.equal(mock.store.has('k:good:v1'), false);

  clock = 1000; await cache.put({ key: 'a:v1', family: 'a', ver: '1', bytes: new ArrayBuffer(40) });
  clock = 2000; await cache.put({ key: 'b:v1', family: 'b', ver: '1', bytes: new ArrayBuffer(40) });
  clock = 3000; assert.ok(await cache.get('a:v1'));
  clock = 4000; await cache.put({ key: 'c:v1', family: 'c', ver: '1', bytes: new ArrayBuffer(40) });
  assert.equal(mock.store.has('a:v1'), true);
  assert.equal(mock.store.has('b:v1'), false);
  assert.equal(mock.store.has('c:v1'), true);
  await cache.put({ key: 'huge:v1', family: 'huge', ver: '1', bytes: new ArrayBuffer(200) });
  assert.equal(mock.store.has('huge:v1'), false);
  assert.equal(mock.store.has('a:v1'), true);

  await cache.put({ key: 'nature:base:v0', family: 'nature:base', ver: '0', bytes: new ArrayBuffer(8) });
  await cache.put({ key: 'nature:base:v1', family: 'nature:base', ver: '1', bytes: new ArrayBuffer(8) });
  assert.equal(await cache.sweepStale(TEX_SLOT_VERSIONS), 1);
  assert.equal(mock.store.has('nature:base:v0'), false);
  assert.equal(mock.store.has('nature:base:v1'), true);

  bypass = true;
  assert.equal(await cache.get('a:v1'), null);
  await cache.put({ key: 'skip:v1', family: 'skip', ver: '1', bytes: new ArrayBuffer(8) });
  assert.equal(mock.store.has('skip:v1'), false);
  await cache.clear();
  assert.equal(mock.store.size, 0);
});

test('texCache silently fails open on missing IDB, file:// SecurityError, blocked open, and QuotaExceededError', async () => {
  const noIdb = createTexCache({ idb: null });
  assert.equal(await noIdb.get('x'), null);
  await noIdb.put({ key: 'x', family: 'x', ver: '1', bytes: new ArrayBuffer(8) });
  assert.equal(noIdb.isDisabled(), true);

  const secMock = makeMockIdb({ throwOnOpen: new Error('SecurityError: file://') });
  const secCache = createTexCache({ idb: secMock.idb });
  assert.equal(await secCache.get('x'), null);
  assert.equal(secCache.isDisabled(), true);
  assert.equal(await secCache.get('x'), null);
  assert.equal(secMock.getOpenCalls(), 1);

  const blockedCache = createTexCache({ idb: makeMockIdb({ blocked: true }).idb });
  assert.equal(await blockedCache.get('x'), null);
  assert.equal(blockedCache.isDisabled(), true);

  const quotaCache = createTexCache({ idb: makeMockIdb({ failOnPut: true }).idb });
  await quotaCache.put({ key: 'x', family: 'x', ver: '1', bytes: new ArrayBuffer(16) });
  assert.equal(await quotaCache.get('x'), null);
});

test('prewarmAtlasTiles and prewarmCountyTiles fall back cleanly when worker is shimmed and hydrate RAM caches', async () => {
  assert.equal(hasBiomeTiles(), false);
  assert.equal(hasDetailTiles(), false);
  await prewarmAtlasTiles();
  assert.equal(hasBiomeTiles(), true);
  assert.equal(biomeTiles().size, BIOME_SIZE);
  assert.equal(biomeTiles().layers, BIOME_LAYER_COUNT);
  assert.deepEqual(biomeTiles().mips[0], paintBiomeTiles().mips[0]);

  await prewarmCountyTiles();
  assert.equal(hasDetailTiles(), true);
  assert.equal(detailTiles().size, DETAIL_TILE_SIZE);
  assert.equal(detailTiles().layers, DETAIL_LAYERS.length);
  assert.deepEqual(detailTiles().mips[0], paintDetailTiles().mips[0]);
});
