/**
 * PERSISTENT TEXTURE BLOB CACHE — IndexedDB (`sovereign-tex-cache` v1, store `blobs`).
 * Fail-open on missing indexedDB, file:// SecurityError, private browsing, blocked open, or quota errors.
 */
export const TEX_CACHE_DB = 'sovereign-tex-cache';
export const TEX_CACHE_VERSION = 1;
export const TEX_CACHE_STORE = 'blobs';
export const TEX_CACHE_MAX_BYTES = 64 * 1024 * 1024;

export interface TexCacheRecord { key: string; family: string; ver: string; bytes: ArrayBuffer; meta?: unknown; size: number; touchedAt: number }
export interface TexCacheHit { bytes: ArrayBuffer; meta: unknown }
export type TexCacheValidator = (bytes: ArrayBuffer, meta: unknown) => boolean;
export interface TexCacheOptions {
  idb?: IDBFactory | null; maxBytes?: number; touchIntervalMs?: number; openTimeoutMs?: number;
  noCache?: () => boolean; now?: () => number;
}
export interface TexCache {
  readonly isDisabled: () => boolean;
  get(key: string, validate?: TexCacheValidator): Promise<TexCacheHit | null>;
  getMany(queries: readonly { key: string; validate?: TexCacheValidator }[]): Promise<Map<string, TexCacheHit>>;
  put(entry: Omit<TexCacheRecord, 'size' | 'touchedAt'>): Promise<void>;
  sweepStale(currentVersions: Readonly<Record<string, string>>): Promise<number>;
  clear(): Promise<void>;
}

const defaultNoCache = (): boolean => {
  try { return typeof location !== 'undefined' && new URLSearchParams(location.search).get('nocache') === '1'; } catch { return false; }
};
const isValid = (rec: unknown, validate?: TexCacheValidator): rec is TexCacheRecord => {
  if (!rec || typeof rec !== 'object') return false;
  const r = rec as Partial<TexCacheRecord>;
  return r.bytes instanceof ArrayBuffer && (typeof r.size !== 'number' || r.bytes.byteLength === r.size) && (!validate || validate(r.bytes, r.meta));
};
const reqP = <T>(r: IDBRequest<T>) => new Promise<T>((res, rej) => { r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error ?? new Error('idb')); });
const txDone = (tx: IDBTransaction) => new Promise<void>((res, rej) => { tx.oncomplete = () => res(); tx.onerror = tx.onabort = () => rej(tx.error ?? new Error('tx')); });

async function walkRW(db: IDBDatabase, onRow: (c: IDBCursorWithValue) => void, onEnd?: (s: IDBObjectStore) => void): Promise<void> {
  const tx = db.transaction(TEX_CACHE_STORE, 'readwrite');
  const store = tx.objectStore(TEX_CACHE_STORE);
  await new Promise<void>((res, rej) => {
    const cur = store.openCursor();
    cur.onsuccess = () => { const c = cur.result; if (!c) { onEnd?.(store); res(); return; } onRow(c); c.continue(); };
    cur.onerror = () => rej(cur.error ?? new Error('cursor'));
  });
  await txDone(tx);
}

export function createTexCache(opts: TexCacheOptions = {}): TexCache {
  const maxBytes = opts.maxBytes ?? TEX_CACHE_MAX_BYTES;
  const touchIntervalMs = opts.touchIntervalMs ?? 24 * 60 * 60 * 1000;
  const openTimeoutMs = opts.openTimeoutMs ?? 2500;
  const noCache = opts.noCache ?? defaultNoCache;
  const now = opts.now ?? (() => Date.now());
  const getIdb = () => (opts.idb !== undefined ? opts.idb : typeof indexedDB !== 'undefined' ? indexedDB : null);

  let disabled = false;
  let dbPromise: Promise<IDBDatabase | null> | null = null;

  function openDb(allowNoCache = false): Promise<IDBDatabase | null> {
    if (disabled || (!allowNoCache && noCache())) return Promise.resolve(null);
    if (dbPromise) return dbPromise;
    const idb = getIdb();
    if (!idb) { disabled = true; return Promise.resolve(null); }
    dbPromise = new Promise<IDBDatabase | null>((resolve) => {
      let settled = false;
      const done = (db: IDBDatabase | null, fail = false) => {
        if (settled) return;
        settled = true; clearTimeout(timer);
        if (fail) { disabled = true; dbPromise = null; }
        resolve(db);
      };
      const timer = setTimeout(() => done(null, true), openTimeoutMs);
      (timer as unknown as { unref?: () => void }).unref?.();
      try {
        const req = idb.open(TEX_CACHE_DB, TEX_CACHE_VERSION);
        req.onupgradeneeded = () => { if (!req.result.objectStoreNames.contains(TEX_CACHE_STORE)) req.result.createObjectStore(TEX_CACHE_STORE, { keyPath: 'key' }); };
        req.onsuccess = () => {
          const db = req.result;
          db.onversionchange = () => { try { db.close(); } catch { /* ignore */ } dbPromise = null; };
          done(db);
        };
        req.onerror = req.onblocked = () => done(null, true);
      } catch { done(null, true); }
    });
    return dbPromise;
  }

  async function getMany(queries: readonly { key: string; validate?: TexCacheValidator }[]): Promise<Map<string, TexCacheHit>> {
    const out = new Map<string, TexCacheHit>();
    if (queries.length === 0 || disabled || noCache()) return out;
    const db = await openDb();
    if (!db) return out;
    const bad: string[] = [];
    const touch: TexCacheRecord[] = [];
    try {
      const store = db.transaction(TEX_CACHE_STORE, 'readonly').objectStore(TEX_CACHE_STORE);
      const rows = await Promise.all(queries.map((q) => reqP<unknown>(store.get(q.key))));
      const ts = now();
      for (let i = 0; i < queries.length; i++) {
        const rec = rows[i];
        if (rec === undefined) continue;
        if (isValid(rec, queries[i].validate)) {
          out.set(queries[i].key, { bytes: rec.bytes, meta: rec.meta });
          if (ts - (rec.touchedAt ?? 0) >= touchIntervalMs) touch.push(rec);
        } else bad.push(queries[i].key);
      }
    } catch { return out; }
    if (bad.length > 0 || touch.length > 0) {
      try {
        const ts = now();
        const tx = db.transaction(TEX_CACHE_STORE, 'readwrite');
        const store = tx.objectStore(TEX_CACHE_STORE);
        for (const k of bad) store.delete(k);
        for (const r of touch) store.put({ ...r, touchedAt: ts });
        await txDone(tx);
      } catch { /* fail open */ }
    }
    return out;
  }

  async function put(entry: Omit<TexCacheRecord, 'size' | 'touchedAt'>): Promise<void> {
    if (disabled || noCache() || entry.bytes.byteLength > maxBytes) return;
    const db = await openDb();
    if (!db) return;
    try {
      const tx = db.transaction(TEX_CACHE_STORE, 'readwrite');
      tx.objectStore(TEX_CACHE_STORE).put({ ...entry, size: entry.bytes.byteLength, touchedAt: now() });
      await txDone(tx);
    } catch { return; }
    try {
      const meta: { key: string; size: number; touchedAt: number }[] = [];
      let total = 0;
      await walkRW(db, (c) => {
        const v = c.value as Partial<TexCacheRecord> | undefined;
        const sz = typeof v?.size === 'number' ? v.size : (v?.bytes instanceof ArrayBuffer ? v.bytes.byteLength : 0);
        if (typeof v?.key === 'string') { meta.push({ key: v.key, size: sz, touchedAt: v.touchedAt ?? 0 }); total += sz; }
      }, (store) => {
        if (total <= maxBytes) return;
        meta.sort((a, b) => a.touchedAt - b.touchedAt);
        for (const m of meta) {
          if (total <= maxBytes) break;
          if (m.key !== entry.key) { store.delete(m.key); total -= m.size; }
        }
      });
    } catch { /* fail open */ }
  }

  async function sweepStale(currentVersions: Readonly<Record<string, string>>): Promise<number> {
    if (disabled || noCache()) return 0;
    const db = await openDb();
    if (!db) return 0;
    let removed = 0;
    try {
      await walkRW(db, (c) => {
        const v = c.value as Partial<TexCacheRecord> | undefined;
        if (typeof v?.family === 'string' && Object.prototype.hasOwnProperty.call(currentVersions, v.family) && String(v.ver ?? '') !== currentVersions[v.family]) {
          c.delete(); removed++;
        }
      });
    } catch { /* fail open */ }
    return removed;
  }

  async function clear(): Promise<void> {
    const db = await openDb(true);
    if (!db) return;
    try { const tx = db.transaction(TEX_CACHE_STORE, 'readwrite'); tx.objectStore(TEX_CACHE_STORE).clear(); await txDone(tx); } catch { /* fail open */ }
  }

  return { isDisabled: () => disabled, get: async (k, v) => (await getMany([{ key: k, validate: v }])).get(k) ?? null, getMany, put, sweepStale, clear };
}

export const texCache: TexCache = createTexCache();
