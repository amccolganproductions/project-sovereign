import type { LodgingKey, TravelPreview, TravelRoutePref } from '../net/BackendAPI';

/**
 * The journey-planning session — one module-level singleton (the worldStore
 * lifetime pattern), NOT TierParams: params die on every goto, and planning
 * must survive the player drilling overworld → county → settlement with the
 * ordinary left-click descends. Tiers read `planSession.active` at create()
 * to swap into targeting behavior (right-click sets the destination, live
 * wisps stand down) and subscribe to redraw the route layer; the dock
 * (RoutePlannerPanel) owns mutation and preview fetching.
 */

export interface PlanTarget {
  id: string;
  name: string;
}

export interface PlanSessionState {
  active: boolean;
  /** The road home: preticks the outbound party, titles the dock. */
  returnMode: boolean;
  /** Edit route (2026-09-23): re-planning the road AHEAD of a party halted
   *  for the night. The origin is fixed to tonight's halt; the mode, party
   *  and provisions are the live journey's; confirming amends the journey
   *  instead of mustering a new one. */
  amend: boolean;
  /** Tonight's halt, for the dock's "from" line (amend mode only). */
  origin: PlanTarget | null;
  destination: PlanTarget | null;
  /** "By way of…" — one optional waypoint the road bends through. */
  via: PlanTarget | null;
  /** Armed: the NEXT map pick fills the via slot instead of the destination. */
  pickingVia: boolean;
  /** Night whose stop alternatives show as clickable map markers. */
  swapNight: number | null;
  mode: 'foot' | 'horse' | 'carriage';
  /** Fastest roads, bend around lawless counties (banditry mechanic), or
   *  ride around the toll houses ("Spare the purse"). */
  routePref: TravelRoutePref;
  companions: Set<string>;
  guards: number;
  provisionDays: number;
  /** The provision TIER the player chose, as an offset over the road's
   *  days (Lean/Standard/Generous = +0/+1/+2). provisionDays follows it:
   *  a hard ride that drops a day must not silently move Standard to
   *  Generous (2026-09-22). */
  provisionTier: number;
  stopChoices: (string | null)[];
  /** How the party beds down on each night that sleeps under a roof (indexed
   *  by night like stopChoices; null = the house's default). Sent with the
   *  stop as one token, "<halt id>#<lodging>" — see stopTokens(). Cleared with
   *  the stops: a different road lands its nights in other inns. */
  lodgingChoices: (LodgingKey | null)[];
  /** Kept under wraps: only those riding know the road is planned. */
  secret: boolean;
  preview: TravelPreview | null;
}

/** The per-night `stops` the server takes: a halt id, optionally carrying the
 *  night's lodging as "<halt id>#<lodging>" ("#<lodging>" alone keeps the road's
 *  own halt and sets only the lodging). */
export function stopTokens(
  stops: readonly (string | null)[],
  lodging: readonly (LodgingKey | null)[],
): (string | null)[] {
  const n = Math.max(stops.length, lodging.length);
  const out: (string | null)[] = [];
  for (let i = 0; i < n; i++) {
    const halt = stops[i] ?? null;
    const lod = lodging[i] ?? null;
    out.push(lod ? `${halt ?? ''}#${lod}` : halt);
  }
  return out;
}

function fresh(): PlanSessionState {
  return {
    active: false,
    returnMode: false,
    amend: false,
    origin: null,
    destination: null,
    via: null,
    pickingVia: false,
    swapNight: null,
    mode: 'horse',
    routePref: 'fastest',
    companions: new Set(),
    guards: 0,
    provisionDays: 4,
    provisionTier: 1,
    stopChoices: [],
    lodgingChoices: [],
    secret: false,
    preview: null,
  };
}

class PlanSessionStore {
  private s: PlanSessionState = fresh();
  private readonly subs = new Set<() => void>();

  get state(): Readonly<PlanSessionState> {
    return this.s;
  }

  get active(): boolean {
    return this.s.active;
  }

  /** Begin planning (fresh state each time). */
  start(opts?: { destination?: PlanTarget; returnMode?: boolean; amend?: boolean; origin?: PlanTarget }): void {
    this.s = fresh();
    this.s.active = true;
    this.s.returnMode = opts?.returnMode === true;
    this.s.amend = opts?.amend === true;
    this.s.origin = opts?.origin ?? null;
    this.s.destination = opts?.destination ?? null;
    this.emit();
  }

  /** End planning (cancel or after a confirmed departure). */
  cancel(): void {
    if (!this.s.active) return;
    this.s = fresh();
    this.emit();
  }

  /** A new destination is a new road: via/stops/preview reset with it. */
  setDestination(t: PlanTarget): void {
    this.s.destination = t;
    this.s.via = null;
    this.s.pickingVia = false;
    this.s.swapNight = null;
    this.s.stopChoices = [];
    this.s.lodgingChoices = [];
    this.s.preview = null;
    this.emit();
  }

  setVia(t: PlanTarget | null): void {
    this.s.via = t;
    this.s.pickingVia = false;
    this.s.swapNight = null;
    this.s.stopChoices = []; // a bent road lands its nights elsewhere
    this.s.lodgingChoices = [];
    this.s.preview = null;
    this.emit();
  }

  setPickingVia(on: boolean): void {
    this.s.pickingVia = on;
    this.emit();
  }

  setStopChoice(night: number, altId: string): void {
    this.s.stopChoices[night] = altId;
    // another house, another price list: the old lodging pick does not follow
    this.s.lodgingChoices[night] = null;
    this.s.swapNight = null;
    this.emit();
  }

  /** Fix a night's halt as the road already has it, WITHOUT touching its
   *  lodging (Edit route: re-laying the nights must keep the inns chosen). */
  pinStopChoice(night: number, altId: string): void {
    this.s.stopChoices[night] = altId;
  }

  /** How the party beds down on one night (null = the house's default). */
  setLodgingChoice(night: number, lodging: LodgingKey | null): void {
    this.s.lodgingChoices[night] = lodging;
    this.emit();
  }

  setSwapNight(n: number | null): void {
    this.s.swapNight = n;
    this.emit();
  }

  setMode(m: 'foot' | 'horse' | 'carriage'): void {
    this.s.mode = m;
    this.s.stopChoices = []; // a new pace shifts every halt
    this.s.lodgingChoices = [];
    this.s.swapNight = null;
    this.emit();
  }

  setRoutePref(p: TravelRoutePref): void {
    this.s.routePref = p;
    this.s.stopChoices = []; // a different road lands its nights elsewhere
    this.s.lodgingChoices = [];
    this.s.swapNight = null;
    this.emit();
  }

  setParty(companions: Set<string>, guards: number): void {
    this.s.companions = companions;
    this.s.guards = guards;
    this.emit();
  }

  setProvisionDays(days: number): void {
    this.s.provisionDays = days;
    this.emit();
  }

  /** Pick a provision tier (offset over the road's days) and its days now. */
  setProvisionTier(tier: number, days: number): void {
    this.s.provisionTier = tier;
    this.s.provisionDays = days;
    this.emit();
  }

  setSecret(on: boolean): void {
    this.s.secret = on;
    this.emit();
  }

  setPreview(p: TravelPreview | null): void {
    this.s.preview = p;
    this.emit();
  }

  /** Subscribe to any change; returns the unsubscribe. Tiers call it in
   *  scene.onDisposeObservable so dead scenes never redraw. */
  onChange(cb: () => void): () => void {
    this.subs.add(cb);
    return () => this.subs.delete(cb);
  }

  private emit(): void {
    for (const cb of [...this.subs]) {
      try {
        cb();
      } catch (err) {
        console.error('[plan] subscriber failed:', err);
      }
    }
  }
}

export const planSession = new PlanSessionStore();
