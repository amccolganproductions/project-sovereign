/**
 * Who bears what arms, asked of the server in batches.
 *
 * Faces are drawn all over the client (~25 places) from little more than a cid
 * and a name. Rather than widen every payload, a face ASKS for its arms here;
 * every ask made while one render runs goes out as ONE `/api/arms` request (a
 * forty-soul family tree is one call), and the answers are cached.
 *
 * The server decides what may be shown (heraldry plan D4), by the rule the
 * room uses for a NAME: a FACE's arms only for a soul the lord has met and
 * can name (or himself, or his kin); a DECLARED soul's - a letter's seal, a
 * ruler on the Rulers roll, contexts that already name him - for one he can
 * name or any title holder. Never a masked figure. An id it refuses is simply
 * absent, cached as "none" for a minute (he may meet or learn the soul).
 * Titles' arms are public.
 */
import type { ArmsSpec } from './index';

export interface ArmsEntry {
  house: string;
  arms: ArmsSpec;
  blazon: string;
  words: string;
}

const HIT_TTL = 10 * 60_000;
const MISS_TTL = 60_000;
const MAX_IDS = 200; // the server's ARMS_MAX_IDS

type Waiter = (v: ArmsEntry | null) => void;
const cache = new Map<string, { at: number; v: ArmsEntry | null }>();
// 'p:<cid>' face, 'd:<cid>' declared, 's:<cid>' a signed letter's seal, 't:<title id>'
const pending = new Map<string, Waiter[]>();
// Monotonic generations guard against an in-flight batch re-caching a stale miss
// after invalidateArms() fires on name-learn or succession.
let globalGen = 0;
const cidGen = new Map<string, number>();
let flushBase = '';
let timer: ReturnType<typeof setTimeout> | null = null;

function ask(base: string, key: string): Promise<ArmsEntry | null> {
  const hit = cache.get(key);
  if (hit && Date.now() - hit.at < (hit.v ? HIT_TTL : MISS_TTL)) return Promise.resolve(hit.v);
  return new Promise((resolve) => {
    const list = pending.get(key);
    if (list) list.push(resolve);
    else pending.set(key, [resolve]);
    flushBase = base;
    timer ??= setTimeout(flush, 0);
  });
}

async function flush(): Promise<void> {
  timer = null;
  const batch = new Map(pending);
  pending.clear();
  const keys = [...batch.keys()];
  for (let i = 0; i < keys.length; i += MAX_IDS) {
    const part = keys.slice(i, i + MAX_IDS);
    const of = (p: string) => part.filter((k) => k.startsWith(p)).map((k) => k.slice(2)).join(',');
    const g0 = globalGen;
    const snap = new Map(part.map((k) => [k, cidGen.get(k.slice(2)) ?? 0]));
    let got: Record<'people' | 'declared' | 'seal' | 'titles', Record<string, ArmsEntry> | undefined> | null = null;
    try {
      const q = `ids=${encodeURIComponent(of('p:'))}&declared=${encodeURIComponent(of('d:'))}` +
        `&seal=${encodeURIComponent(of('s:'))}&titles=${encodeURIComponent(of('t:'))}`;
      const res = await fetch(`${flushBase}/api/arms?${q}`);
      if (res.ok) got = await res.json();
    } catch {
      got = null; // the backend is away: no arms this time, nothing cached
    }
    for (const key of part) {
      const bucket = key.startsWith('p:') ? 'people' : key.startsWith('d:') ? 'declared'
        : key.startsWith('s:') ? 'seal' : 'titles';
      const v = got ? got[bucket]?.[key.slice(2)] ?? null : null;
      const fresh = globalGen === g0 && (cidGen.get(key.slice(2)) ?? 0) === snap.get(key);
      if (got && fresh) cache.set(key, { at: Date.now(), v });
      for (const w of batch.get(key) ?? []) w(v);
    }
  }
}

/** A soul's house arms, if the lord may know them. `declared`: the context
 *  already names him (a letter's seal, the Rulers roll); otherwise he is a
 *  FACE, and needs to have been met as well as named. */
export function armsOf(base: string, cid: string, declared = false): Promise<ArmsEntry | null> {
  return cid ? ask(base, `${declared ? 'd' : 'p'}:${cid}`) : Promise.resolve(null);
}

/** The arms on a SIGNED letter's seal: shown to whoever holds the letter, as
 *  wax is; `house` is '' until he can name the writer (or the writer holds a
 *  title). Never ask this for an unsigned letter - its seal is blind. */
export function sealArmsOf(base: string, cid: string): Promise<ArmsEntry | null> {
  return cid ? ask(base, `s:${cid}`) : Promise.resolve(null);
}

/** A title's own arms (public). */
export function titleArmsOf(base: string, tid: string): Promise<ArmsEntry | null> {
  return tid ? ask(base, `t:${tid}`) : Promise.resolve(null);
}

/** Evict cached arms (especially 60 s misses) when a soul's name is learned or
 *  arms may have changed (OI-2580). Omit `cid` to clear the entire cache. */
export function invalidateArms(cid?: string): void {
  if (cid) {
    for (const p of ['p:', 'd:', 's:', 't:']) cache.delete(p + cid);
    cidGen.set(cid, (cidGen.get(cid) ?? 0) + 1);
  } else {
    cache.clear(); cidGen.clear(); seenPresenceName.clear(); globalGen++;
  }
}

const seenPresenceName = new Map<string, string>();
const hasCachedMiss = (cid: string): boolean =>
  ['p:', 'd:', 's:'].some((p) => { const e = cache.get(p + cid); return !!e && e.v === null; });
if (typeof window !== 'undefined') {
  window.addEventListener('sovereign:presence', (ev) => {
    const npcs = (ev as CustomEvent<{ npcs?: { id?: string; name?: string | null; display_name?: string | null; unidentified?: boolean }[] }>).detail?.npcs;
    if (!Array.isArray(npcs)) return;
    if (seenPresenceName.size > 2000) seenPresenceName.clear();
    for (const n of npcs) {
      if (!n?.id) continue;
      const cur = n.unidentified ? '' : (n.display_name || n.name || '').trim();
      const prev = seenPresenceName.get(n.id);
      if (cur && (prev === '' || (prev !== undefined && prev !== cur) || (prev === undefined && hasCachedMiss(n.id)))) invalidateArms(n.id);
      seenPresenceName.set(n.id, cur);
    }
  });
  window.addEventListener('sovereign:succession', () => invalidateArms());
}

/** "of Fenwick" -> "House of Fenwick"; "de Lacy" -> "House de Lacy". */
export function houseLabel(house: string): string {
  return house ? `House ${house}` : '';
}

/** A shield's hover text: whose it is, then the blazon. */
export function armsTitle(e: ArmsEntry): string {
  return e.house ? `${houseLabel(e.house)}: ${e.blazon}` : e.blazon;
}
