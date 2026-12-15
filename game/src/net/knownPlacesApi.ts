import type { BackendAPI } from './BackendAPI';

/**
 * A STRANGE TOWN'S PLACES ARE LEARNED (Towns M6 P10, client side).
 *
 * In his own realm the lord knows every town fully (`known.all`). Elsewhere a
 * place is known only once learned: he reads its sign walking past its door,
 * steps inside, is told the way, or trades there. The server keeps the record
 * (backend/db/known_places.py) keyed by LOT INDEX (the index into
 * layout.buildings; an unmaterialised lot has no structure id yet) and serves
 * it as the settlement payload's `known` block; `POST
 * /api/world/settlement/{sid}/learn` records more, and refuses unless he is
 * physically in that settlement.
 *
 * This holds one town's known set for the scene that shows it: learned at
 * once on the client (the label simply appears; no toast), reported to the
 * server in small debounced batches. A payload with no `known` block (an
 * older backend) knows everything, exactly as before.
 */

export interface KnownBlock {
  all: boolean;
  lots: number[];
}

export type LearnHow = 'sign' | 'enter' | 'told' | 'trade';

interface LearnReply {
  ok: boolean;
  not_here?: boolean;
  known?: KnownBlock;
}

/** POST the learned lots; resolves to the server's reply (or throws on HTTP failure). */
export async function learnPlaces(
  api: BackendAPI,
  settlementId: string,
  lots: number[],
  how: LearnHow,
  opts: { keepalive?: boolean } = {},
): Promise<LearnReply> {
  const res = await fetch(`${api.base}/api/world/settlement/${encodeURIComponent(settlementId)}/learn`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ lots, how }),
    // A batch flushed as the scene goes (he stepped through a door) must still land.
    keepalive: opts.keepalive === true,
  });
  if (!res.ok) throw new Error(`POST learn → HTTP ${res.status}`);
  return (await res.json()) as LearnReply;
}

/** Short memory of townKnownWhole's answers: a dusk vignette and the planner may ask twice. */
const WHOLE_TTL_MS = 60_000;
const wholeCache = new Map<string, { at: number; all: boolean }>();

/**
 * Does the lord know EVERY place of this town (his own realm; Q6)? Asked by the screens that sit
 * outside the town scene and would name one of its houses - the journey bar's dusk, the route
 * planner's lodging - so a strange town's inn is called by its kind until he has read its sign.
 *
 * It is a READ: the learn endpoint with no lots writes nothing (known_places.learn returns before
 * saving) and answers the known block even when he stands elsewhere. Any failure answers false:
 * the kind is shown, never a name he was not given.
 */
export async function townKnownWhole(api: BackendAPI, settlementId: string | null | undefined): Promise<boolean> {
  if (!settlementId) return false;
  const hit = wholeCache.get(settlementId);
  if (hit && performance.now() - hit.at < WHOLE_TTL_MS) return hit.all;
  try {
    const r = await learnPlaces(api, settlementId, [], 'sign');
    const all = r.known?.all === true;
    wholeCache.set(settlementId, { at: performance.now(), all });
    return all;
  } catch {
    return false;
  }
}

/** An inn called by what it IS until its sign is read (lodging's `kind`): "the inn",
 *  "the alehouse", "the coaching inn", "the great tavern". UI words only. */
export function innKindWord(kind: string | null | undefined): string {
  const k = String(kind ?? '').trim().toLowerCase().replace(/_/g, ' ');
  return k ? `the ${k}` : 'the inn';
}

/** Quiet before a batch goes: a fast walk past six doors is one call. */
const BATCH_MS = 1500;
/** ...unless it grows this large. */
const BATCH_MAX = 12;

export class KnownPlaces {
  private allKnown: boolean;
  private readonly lots = new Set<number>();
  private readonly listeners = new Set<() => void>();
  private readonly queue = new Map<LearnHow, Set<number>>();
  private timer: number | undefined;
  private disposed = false;

  constructor(
    private readonly api: BackendAPI,
    private readonly settlementId: string,
    known: KnownBlock | null | undefined,
    /** Castle grounds are never gated (the server says so too). */
    forceAll = false,
  ) {
    // No `known` block at all: an older server; everything known, as today.
    this.allKnown = forceAll || !known || known.all === true;
    for (const l of known?.lots ?? []) if (Number.isInteger(l) && l >= 0) this.lots.add(l);
  }

  /** Every place known (his own realm, castle grounds, an older server). */
  get all(): boolean {
    return this.allKnown;
  }

  has(lot: number): boolean {
    return this.allKnown || this.lots.has(lot);
  }

  /** The known set for the UI's filters; null = everything. */
  knownSet(): ReadonlySet<number> | null {
    return this.allKnown ? null : this.lots;
  }

  /** Told whenever the known set grows (or `all` turns true). */
  onChange(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  /** Learn at once on the client; report to the server unless `report` is false
   *  (the server already learned it itself, e.g. on entering). Idempotent. */
  learn(lots: readonly number[], how: LearnHow, report = true): void {
    if (this.allKnown || this.disposed) return;
    const fresh = lots.filter((l) => Number.isInteger(l) && l >= 0 && !this.lots.has(l));
    if (!fresh.length) return;
    for (const l of fresh) this.lots.add(l);
    this.emit();
    if (!report) return;
    let q = this.queue.get(how);
    if (!q) this.queue.set(how, (q = new Set()));
    for (const l of fresh) q.add(l);
    const pending = [...this.queue.values()].reduce((n, s) => n + s.size, 0);
    window.clearTimeout(this.timer);
    if (pending >= BATCH_MAX) this.flush();
    else this.timer = window.setTimeout(() => this.flush(), BATCH_MS);
  }

  /** Send what is queued now (also on dispose, with keepalive). */
  flush(keepalive = false): void {
    window.clearTimeout(this.timer);
    this.timer = undefined;
    for (const [how, set] of this.queue) {
      if (!set.size) continue;
      const lots = [...set].sort((a, b) => a - b);
      set.clear();
      learnPlaces(this.api, this.settlementId, lots, how, { keepalive })
        .then((r) => this.merge(r.known))
        .catch((err) => {
          // A hiccup: try once more with the next batch (a refusal - he is not
          // here - comes back ok:false, not as a throw, and is not retried).
          if (this.disposed) return;
          console.warn('[known places] learn failed; will retry with the next batch:', err);
          let q = this.queue.get(how);
          if (!q) this.queue.set(how, (q = new Set()));
          for (const l of lots) q.add(l);
        });
    }
  }

  /** The server's own view (it may know more: told the way, a county gained). */
  merge(known: KnownBlock | null | undefined): void {
    if (!known || this.allKnown || this.disposed) return;
    let grew = false;
    if (known.all === true) {
      this.allKnown = true;
      grew = true;
    }
    for (const l of known.lots ?? []) {
      if (Number.isInteger(l) && l >= 0 && !this.lots.has(l)) {
        this.lots.add(l);
        grew = true;
      }
    }
    if (grew) this.emit();
  }

  private emit(): void {
    for (const fn of this.listeners) {
      try {
        fn();
      } catch (err) {
        console.error('[known places] listener failed:', err);
      }
    }
  }

  dispose(): void {
    if (this.disposed) return;
    this.flush(true);
    this.disposed = true;
    this.listeners.clear();
  }
}
