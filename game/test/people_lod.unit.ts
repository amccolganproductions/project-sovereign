import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { AssetContainer, BoundingInfo, Mesh, NullEngine, Scene, Vector3, VertexBuffer, VertexData } from '@babylonjs/core';
import { decimatePacked, type IndexArray, type LodPartMeta } from '../src/render/people/decimate';
import { createLodCache } from '../src/render/people/lodCache';
import { attachContainerLod } from '../src/render/people/figure';
import { PeopleHost } from '../src/render/people/host';
import { lodModeFromSearch, nextLodLevel, Person } from '../src/render/people/person';
import { DEFAULT_FIGURE, makeFigureMesh } from '../src/render/ghostFigure';

function checkTris(indices: IndexArray, colors: Float32Array, nV: number): Map<number, number> {
  assert.equal(indices.length % 3, 0);
  const byPart = new Map<number, number>();
  for (let i = 0; i < indices.length; i += 3) {
    const a = indices[i], b = indices[i + 1], c = indices[i + 2];
    assert.ok(a < nV && b < nV && c < nV && a !== b && b !== c && c !== a);
    const pa = Math.round(colors[a * 4 + 3] * 255);
    assert.ok(pa === Math.round(colors[b * 4 + 3] * 255) && pa === Math.round(colors[c * 4 + 3] * 255));
    byPart.set(pa, (byPart.get(pa) ?? 0) + 1);
  }
  return byPart;
}

test('decimatePacked invariants, COLOR_0.a/b separation, LOD2 accessory cull, determinism', () => {
  const pos: number[] = [], col: number[] = [], idx: number[] = [];
  const grid = (nx: number, ny: number, ox: number, part: number, band: (ix: number) => number) => {
    const base = pos.length / 3, st = nx + 1;
    for (let iy = 0; iy <= ny; iy++) for (let ix = 0; ix <= nx; ix++) { pos.push(ox + ix / nx, iy / ny, 0.08 * Math.sin((ix / nx) * Math.PI) * Math.sin((iy / ny) * Math.PI)); col.push(0, 1, band(ix), part / 255); }
    for (let iy = 0; iy < ny; iy++) for (let ix = 0; ix < nx; ix++) { const a = base + iy * st + ix; idx.push(a, a + 1, a + st, a + 1, a + st + 1, a + st); }
  };
  grid(10, 10, 0, 0, () => 0); grid(12, 10, 2, 1, (ix) => (ix < 6 ? 1 : 0.5));
  grid(14, 12, 4, 2, () => 1); grid(8, 8, 6, 3, () => 1); idx.push(0, 0, 1);
  const positions = new Float32Array(pos), colors = new Float32Array(col), indices = new Uint16Array(idx);
  const parts: LodPartMeta[] = [
    { index: 0, name: 'body', extras: { part: 'body' } }, { index: 1, extras: { garment: 'kirtle', slot: 'body' } },
    { index: 2, extras: { garment: 'hair:plaits', slot: 'hair' } }, { index: 3, extras: { garment: 'pouch', slot: 'belt' } },
  ];
  const rA = decimatePacked(positions, colors, indices, parts), rB = decimatePacked(positions, colors, indices, parts);
  assert.deepEqual(rA.lod1, rB.lod1); assert.deepEqual(rA.lod2, rB.lod2);
  const p1 = checkTris(rA.lod1, colors, positions.length / 3), p2 = checkTris(rA.lod2, colors, positions.length / 3), origT = Math.floor(indices.length / 3) - 1;
  assert.ok(rA.lod1.length / 3 < origT * 0.45 && rA.lod2.length / 3 < (rA.lod1.length / 3) * 0.55 && (p1.get(3) ?? 0) > 0 && (p2.get(3) ?? 0) === 0);
  let trim = false, cloth = false;
  for (const v of rA.lod1) if (Math.round(colors[v * 4 + 3] * 255) === 1) { if (colors[v * 4 + 2] <= 0.75) trim = true; else cloth = true; }
  assert.ok(trim && cloth);
});

test('decimatePacked ratios and invariants on real baked GLBs', (t) => {
  const files: string[] = [];
  const walk = (d: string, k: number): void => {
    if (files.length >= 8 || k > 4 || !fs.existsSync(d)) return;
    for (const e of fs.readdirSync(d, { withFileTypes: true })) {
      const p = path.join(d, e.name);
      if (e.isDirectory()) walk(p, k + 1); else if (e.name.endsWith('.glb') && p.includes('bodies')) files.push(p);
      if (files.length >= 8) break;
    }
  };
  walk('C:\\Users\\afoot\\Documents\\Project Sovereign\\backend\\worlds', 0);
  if (!files.length) walk(path.resolve(process.cwd(), 'backend', 'worlds'), 0);
  if (!files.length) { t.skip('no real GLBs present'); return; }
  const r1s: number[] = [], r2s: number[] = [], ms: number[] = [];
  for (const f of files) {
    const buf = fs.readFileSync(f), jLen = buf.readUInt32LE(12), js = JSON.parse(buf.subarray(20, 20 + jLen).toString('utf8')), prim = js.meshes[0].primitives[0], bin = 28 + jLen;
    const acc = (ai: number) => {
      const a = js.accessors[ai], bv = js.bufferViews[a.bufferView], off = bin + (bv.byteOffset ?? 0) + (a.byteOffset ?? 0), cnt = ({ SCALAR: 1, VEC3: 3, VEC4: 4 } as Record<string, number>)[a.type] * a.count;
      const ab = buf.buffer.slice(buf.byteOffset + off, buf.byteOffset + off + cnt * (a.componentType === 5123 ? 2 : 4));
      return a.componentType === 5123 ? new Uint16Array(ab) : a.componentType === 5125 ? new Uint32Array(ab) : new Float32Array(ab);
    };
    const pos = acc(prim.attributes.POSITION) as Float32Array, col = acc(prim.attributes.COLOR_0) as Float32Array, idx = acc(prim.indices) as IndexArray, parts = (js.extras?.parts ?? []) as LodPartMeta[];
    const t0 = performance.now(), res = decimatePacked(pos, col, idx, parts); ms.push(performance.now() - t0);
    checkTris(res.lod1, col, pos.length / 3); const p2 = checkTris(res.lod2, col, pos.length / 3);
    r1s.push(res.lod1.length / idx.length); r2s.push(res.lod2.length / idx.length);
    for (const p of parts) if (['pouch', 'waist_belt', 'girdle', 'eating_knife', 'slavic_lunnitsa', 'thor_hammer'].includes(p.extras?.garment ?? '')) assert.equal(p2.get(p.index) ?? 0, 0);
  }
  const med = (a: number[]) => [...a].sort((x, y) => x - y)[Math.floor(a.length / 2)], m1 = med(r1s), m2 = med(r2s);
  console.log(`[people_lod] ${files.length} real GLBs: median LOD1=${(m1 * 100).toFixed(1)}% LOD2=${(m2 * 100).toFixed(1)}% time=${med(ms).toFixed(1)}ms`);
  assert.ok(m1 >= 0.22 && m1 <= 0.34 && m2 >= 0.06 && m2 <= 0.13);
});

test('lodCache LRU eviction, corruption guard, ?nocache bypass, fail-open', async () => {
  const store = new Map<string, unknown>();
  const mkReq = <T>(v: T) => { const r = { result: v, onsuccess: null as (() => void) | null, onerror: null }; queueMicrotask(() => r.onsuccess?.()); return r as unknown as IDBRequest<T>; };
  const mkIdb = (fail = false) => ({ open: () => {
    if (fail) throw new Error('blocked');
    return mkReq({ objectStoreNames: { contains: () => true }, createObjectStore() {}, transaction: () => {
      const tx = { oncomplete: null as (() => void) | null, onerror: null, onabort: null, objectStore: () => ({
        get: (k: string) => mkReq(store.get(k)), getAll: () => mkReq([...store.values()]),
        put: (v: { key: string }) => { store.set(v.key, v); return mkReq(v.key); }, delete: (k: string) => { store.delete(k); return mkReq(undefined); },
      }) }; setTimeout(() => tx.oncomplete?.(), 0); return tx;
    } }) as unknown as IDBOpenDBRequest;
  } }) as unknown as IDBFactory;
  const cache = createLodCache({ idb: mkIdb(), maxBytes: 40, bypass: () => false });
  const a = { lod1: new Uint16Array([0, 1, 2, 1, 2, 3]), lod2: new Uint16Array([0, 1, 2]) };
  const b = { lod1: new Uint16Array([0, 2, 1, 2, 3, 1]), lod2: new Uint16Array([0, 2, 1]) };
  const c = { lod1: new Uint16Array([1, 2, 3, 0, 1, 3]), lod2: new Uint16Array([1, 2, 3]) };
  await cache.put('kA', a, 24, 10); await cache.put('kB', b, 24, 10);
  assert.deepEqual((await cache.get('kA', 24, 10))?.lod1, a.lod1);
  await cache.put('kC', c, 24, 10);
  assert.ok((await cache.get('kB', 24, 10)) === null && await cache.get('kA', 24, 10) && await cache.get('kC', 24, 10));
  store.set('lod:v1:bad', { key: 'lod:v1:bad', ts: 1, bytes: 5, u32: false, lod0Count: 6, vCount: 4, lod1: new ArrayBuffer(5), lod2: new ArrayBuffer(0) });
  assert.ok((await cache.get('kA', 999, 10)) === null && (await cache.get('bad', 6, 4)) === null && (await createLodCache({ idb: mkIdb(), bypass: () => true }).get('kA', 24, 10)) === null);
  const broken = createLodCache({ idb: mkIdb(true), bypass: () => false });
  await broken.put('x', a, 24, 10); assert.equal(await broken.get('x', 24, 10), null);
  const qIdb = { open: () => mkReq({ objectStoreNames: { contains: () => true }, createObjectStore() {}, transaction: () => {
    const tx = { oncomplete: null as (() => void) | null, onerror: null as (() => void) | null, onabort: null, objectStore: () => ({
      put: () => mkReq(undefined), getAll: () => { const r = { result: null, error: new Error('quota'), onsuccess: null, onerror: null as (() => void) | null }; queueMicrotask(() => { r.onerror?.(); tx.onerror?.(); }); return r as unknown as IDBRequest; },
    }) }; return tx;
  } }) } as unknown as IDBFactory;
  await createLodCache({ idb: qIdb, bypass: () => false }).put('q', a, 24, 10);
});

test('LOD hysteresis, ClothRig LOD2 skip, attachContainerLod, PeopleHost.setPaused, far ghost', async () => {
  assert.ok(lodModeFromSearch('?lod=0') === 0 && lodModeFromSearch('?lod=2') === 2 && lodModeFromSearch('?lod=auto') === 'auto');
  assert.ok(nextLodLevel(0, 169) === 0 && nextLodLevel(0, 196) === 1 && nextLodLevel(1, 144) === 1 && nextLodLevel(1, 121) === 0 && nextLodLevel(1, 729) === 2 && nextLodLevel(2, 529) === 2 && nextLodLevel(2, 441) === 1);
  const fakeClip = { duration: 1, frames: 2, fps: 2, joints: [], rot: [[], []], pelvis: [[0, 0, 0], [0, 0, 0]] };
  let clothRuns = 0, figLod: number = 0; const camPos = new Vector3(0, 1, 30);
  const p = Object.assign(Object.create(Person.prototype), {
    disposed: false, clock: 0, walking: false, carriage: 'D', snapNext: true, worldY: 0, kissPitch: 0,
    scene: { activeCamera: { globalPosition: camPos } }, lodMode: 'auto', lodTick: 0, off: new Vector3(), crownLocal: new Vector3(), headWorld: new Vector3(), headChain: [],
    tweak: { spine_mid: [['y', 0]], chest: [['y', 0]], neck: [['y', 0], ['x', 0]], head: [['y', 0], ['x', 0]] }, loops: new Map(), beats: [], layerList: [], moods: new Map(),
    moodWant: null, moodHave: null, moodLoading: null, fadeT: 1, armsNow: 1, oathUntil: 0, sideHold: null, family: 'stand', base: { rot: [], pelvis: new Vector3() }, from: { rot: [], pelvis: new Vector3() },
    seg: { name: 'Stand_Idle_Loop', clip: fakeClip, local: 0, loop: true, then: null, family: 'stand' }, clip: () => fakeClip,
    fig: { leg: 0.9, node: { position: { set() {} }, computeWorldMatrix() {} }, drive() {}, moodWeight: 1, mood: { rate: 1 }, get lod() { return figLod; }, setLod(l: 0 | 1 | 2) { figLod = l; }, cloth: { update() { clothRuns++; } } },
  }) as Person;
  const root = { position: { x: 0, y: 0, z: 0 }, computeWorldMatrix() {}, getWorldMatrix: () => ({ invertToRef() {} }) };
  const frame = { t: 0, dt: 0.016, pose: 'stand' as const, walking: false, speed: 0, surfaceY: null, floorY: 0, holdSide: 0 as const, manner: null, twist: 0, stir: 1, listen: null };
  p.tick(frame, root as never); assert.equal(figLod, 2); assert.equal(clothRuns, 0);
  camPos.set(0, 1, 5); for (let i = 0; i < 8; i++) p.tick(frame, root as never);
  assert.equal(figLod, 0); assert.ok(clothRuns > 0);
  const engine = new NullEngine(), scene = new Scene(engine);
  try {
    const full = makeFigureMesh(scene, 'g:full', DEFAULT_FIGURE, 'full'), far = makeFigureMesh(scene, 'g:far', DEFAULT_FIGURE, 'far');
    const fT = (full.mesh.getIndices()?.length ?? 0) / 3, rT = (far.mesh.getIndices()?.length ?? 0) / 3;
    console.log(`[ghost_lod] full=${fT} tris -> far=${rT} tris (${(fT / rT).toFixed(1)}x)`);
    assert.ok(rT >= 200 && rT <= 350 && fT > 2000 && !far.mesh.isVerticesDataPresent(VertexBuffer.UVKind) && !far.mesh.isVerticesDataPresent(VertexBuffer.MatricesIndicesKind) && far.mesh.isVerticesDataPresent('aux0') && full.mesh.isVerticesDataPresent(VertexBuffer.MatricesIndicesKind));
    const c = new AssetContainer(scene), m = new Mesh('packed', scene), vd = new VertexData();
    vd.positions = [0, 0, 0, 1, 0, 0, 0, 1, 0, 1, 1, 0]; vd.indices = [0, 1, 2, 1, 3, 2]; vd.applyToMesh(m);
    m.setBoundingInfo(new BoundingInfo(new Vector3(-1, -1, -1), new Vector3(2, 2, 2))); c.meshes.push(m);
    assert.ok(attachContainerLod(c, new Uint16Array([0, 1, 2]), new Uint16Array([1, 3, 2])) && m.getTotalIndices() === 12 && m.subMeshes[0].indexCount === 6 && m.subMeshes[0].getBoundingInfo() === m.getBoundingInfo());
    const origA = window.addEventListener, origR = window.removeEventListener, origF = globalThis.fetch, ev = { added: 0, removed: 0 };
    window.addEventListener = (() => { ev.added++; }) as never; window.removeEventListener = (() => { ev.removed++; }) as never;
    globalThis.fetch = (async () => ({ ok: true, json: async () => ({ format: 'sovereign-clip-1', name: 'x', fps: 2, frames: 1, duration: 0.5, loop: true, joints: [], rot: [[]], pelvis: [[0, 0, 0]], clips: [], emotes: {} }) })) as never;
    try {
      const host = new PeopleHost(scene, ''), st = { worn: null as string | null };
      const slot = { cid: 'soul_12345678', alive: () => true, visible: () => true, carriage: () => 'NobleMan' as const, wornKey: () => st.worn, wear(k: string) { st.worn = k; }, unwear() { st.worn = null; } };
      const pendSlot = { cid: 'soul_87654321', alive: () => true, visible: () => true, carriage: () => 'NobleMan' as const, wornKey: () => null, wear() {}, unwear() {} };
      let resC!: (v: AssetContainer) => void; const k1 = '0123456789abcdef';
      const priv = host as unknown as { containers: Map<string, Promise<AssetContainer>>; on: boolean; timer: unknown };
      priv.on = true; priv.containers.set(k1, new Promise((r) => { resC = r; }));
      host.want(pendSlot, { key: 'fedcba9876543210', ready: false, palette: null, palSig: '', hasPalette: false });
      host.want(slot, { key: k1, ready: true, palette: null, palSig: '', hasPalette: false });
      assert.ok(priv.timer !== null); host.setPaused(true); host.setPaused(true); resC(c);
      await new Promise((r) => setTimeout(r, 15)); assert.equal(st.worn, null); assert.equal(priv.timer, null);
      host.setPaused(false); host.setPaused(false); await new Promise((r) => setTimeout(r, 15));
      assert.equal(st.worn, k1); assert.ok(priv.timer !== null); assert.equal(ev.added, 2); assert.equal(ev.removed, 1);
      host.dispose(); host.setPaused(false); assert.equal(priv.timer, null); assert.equal(ev.added, 2); assert.equal(ev.removed, 2);
    } finally { window.addEventListener = origA; window.removeEventListener = origR; globalThis.fetch = origF; }
  } finally { scene.dispose(); engine.dispose(); }
});
