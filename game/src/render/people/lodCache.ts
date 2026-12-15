/** Fail-open IndexedDB cache (`sovereign-lod-cache` v1, 32 MiB LRU, `lod:v1:${key}`, `?nocache=1`). */
import type { IndexArray, LodResult } from './decimate';

const DB_NAME = 'sovereign-lod-cache', STORE = 'lods', DEFAULT_MAX = 32 * 1024 * 1024;
interface LodRec { key: string; ts: number; bytes: number; u32: boolean; lod0Count: number; vCount: number; lod1: ArrayBuffer; lod2: ArrayBuffer; }
export interface LodCache { get(k: string, n0: number, nV: number): Promise<LodResult | null>; put(k: string, r: LodResult, n0: number, nV: number): Promise<void>; }
export interface LodCacheOptions { idb?: IDBFactory | null; maxBytes?: number; bypass?: () => boolean; }

const reqP = <T>(r: IDBRequest<T>) => new Promise<T>((res, rej) => { r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error ?? new Error('idb')); });
const copyBuf = (a: IndexArray) => { const b = new ArrayBuffer(a.byteLength); new Uint8Array(b).set(new Uint8Array(a.buffer, a.byteOffset, a.byteLength)); return b; };
function validSlice(buf: unknown, u32: boolean, vCount: number, allowEmpty: boolean): IndexArray | null {
  if (!(buf instanceof ArrayBuffer)) return null;
  if (buf.byteLength % ((u32 ? 4 : 2) * 3) !== 0 || (!allowEmpty && !buf.byteLength)) return null;
  const arr: IndexArray = u32 ? new Uint32Array(buf) : new Uint16Array(buf);
  for (let i = 0; i < arr.length; i++) if (arr[i] >= vCount) return null;
  return arr;
}

export function createLodCache(opts: LodCacheOptions = {}): LodCache {
  const maxBytes = opts.maxBytes ?? DEFAULT_MAX;
  const bypass = opts.bypass ?? (() => { try { return new URLSearchParams(location.search).get('nocache') === '1'; } catch { return false; } });
  let dbP: Promise<IDBDatabase | null> | null = null, lastTs = 0;
  const nextTs = () => (lastTs = Math.max(Date.now(), lastTs + 1));
  const open = (): Promise<IDBDatabase | null> => {
    if (bypass()) return Promise.resolve(null);
    if (dbP) return dbP;
    const f = opts.idb !== undefined ? opts.idb : (typeof indexedDB !== 'undefined' ? indexedDB : null);
    if (!f) return (dbP = Promise.resolve(null));
    return (dbP = new Promise((res) => {
      try {
        const r = f.open(DB_NAME, 1);
        r.onupgradeneeded = () => { if (!r.result.objectStoreNames.contains(STORE)) r.result.createObjectStore(STORE, { keyPath: 'key' }); };
        r.onsuccess = () => res(r.result); r.onerror = () => res(null); r.onblocked = () => res(null);
      } catch { res(null); }
    }));
  };
  return {
    async get(key, lod0Count, vCount) {
      try {
        const db = await open(); if (!db) return null;
        const rec = (await reqP(db.transaction(STORE, 'readonly').objectStore(STORE).get(`lod:v1:${key}`))) as LodRec | undefined;
        if (!rec || rec.lod0Count !== lod0Count || rec.vCount !== vCount || typeof rec.u32 !== 'boolean') return null;
        const lod1 = validSlice(rec.lod1, rec.u32, vCount, false), lod2 = validSlice(rec.lod2, rec.u32, vCount, true);
        if (!lod1 || !lod2 || rec.bytes !== lod1.byteLength + lod2.byteLength) return null;
        try { db.transaction(STORE, 'readwrite').objectStore(STORE).put({ ...rec, ts: nextTs() }); } catch { /* ignore */ }
        return { lod1, lod2 };
      } catch { return null; }
    },
    async put(key, result, lod0Count, vCount) {
      try {
        const db = await open(); if (!db) return;
        const bytes = result.lod1.byteLength + result.lod2.byteLength; if (!bytes || bytes > maxBytes) return;
        const fullKey = `lod:v1:${key}`, tx = db.transaction(STORE, 'readwrite'), st = tx.objectStore(STORE);
        const done = new Promise<void>((res) => { tx.oncomplete = () => res(); tx.onerror = () => res(); tx.onabort = () => res(); });
        st.put({ key: fullKey, ts: nextTs(), bytes, lod0Count, vCount, u32: result.lod1 instanceof Uint32Array || result.lod2 instanceof Uint32Array, lod1: copyBuf(result.lod1), lod2: copyBuf(result.lod2) } as LodRec);
        const all = (await reqP(st.getAll())) as LodRec[];
        let total = 0; for (const r of all) total += typeof r.bytes === 'number' ? r.bytes : 0;
        if (total > maxBytes) {
          all.sort((a, b) => (a.ts ?? 0) - (b.ts ?? 0));
          for (const r of all) { if (total <= maxBytes) break; if (r.key !== fullKey) { st.delete(r.key); total -= typeof r.bytes === 'number' ? r.bytes : 0; } }
        }
        await done;
      } catch { /* fail-open */ }
    },
  };
}
const shared = createLodCache();
export const getCachedLod = (k: string, n0: number, nV: number) => shared.get(k, n0, nV);
export const putCachedLod = (k: string, r: LodResult, n0: number, nV: number) => shared.put(k, r, n0, nV);
