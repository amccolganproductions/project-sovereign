import '../style/councilPick.css';
import type { OverworldPayload } from '../net/BackendAPI';

export const PICK_COUNTY_EVENT = 'sovereign:pick-county-on-map';

export interface MapPickTarget { titleId: string; name: string; odds?: string; subtitle?: string; }
export interface MapPickRequest {
  title: string;
  eligible: Map<string, MapPickTarget>;
  selectedId?: string | null;
  onPick: (titleId: string) => void;
  onCancel?: () => void;
}
export interface MapPickState {
  active: boolean;
  title: string;
  eligible: Map<string, MapPickTarget>;
  selectedId: string | null;
  onPick: ((titleId: string) => void) | null;
  onCancel: (() => void) | null;
}
export interface ResolvedPickMap {
  countyToTarget: Map<string, string>;
  countiesOfTarget: Map<string, string[]>;
  seatOfTarget: Map<string, string>;
  ownCounties: Set<string>;
}

const EMPTY = new Map<string, MapPickTarget>();
const fresh = (): MapPickState => ({ active: false, title: '', eligible: EMPTY, selectedId: null, onPick: null, onCancel: null });

class MapPickSessionStore {
  private s: MapPickState = fresh();
  private readonly subs = new Set<() => void>();
  get active(): boolean { return this.s.active; }
  get state(): Readonly<MapPickState> { return this.s; }

  start(req: MapPickRequest): void {
    const eligible = new Map(req.eligible);
    this.s = {
      active: true, title: req.title, eligible,
      selectedId: req.selectedId && eligible.has(req.selectedId) ? req.selectedId : null,
      onPick: req.onPick, onCancel: req.onCancel ?? null,
    };
    this.emit();
  }

  select(titleId: string | null): void {
    if (!this.s.active || (titleId !== null && !this.s.eligible.has(titleId)) || this.s.selectedId === titleId) return;
    this.s.selectedId = titleId;
    this.emit();
  }

  confirm(titleId?: string): boolean {
    const id = titleId ?? this.s.selectedId;
    if (!this.s.active || !id || !this.s.eligible.has(id)) return false;
    const cb = this.s.onPick;
    this.s = fresh();
    this.emit();
    try { cb?.(id); } catch (err) { console.error('[mapPick] onPick failed:', err); }
    return true;
  }

  cancel(): void {
    if (!this.s.active) return;
    const cb = this.s.onCancel;
    this.s = fresh();
    this.emit();
    try { cb?.(); } catch (err) { console.error('[mapPick] onCancel failed:', err); }
  }

  clear(): void { if (this.s.active) { this.s = fresh(); this.emit(); } }
  onChange(cb: () => void): () => void { this.subs.add(cb); return () => this.subs.delete(cb); }
  private emit(): void {
    for (const cb of [...this.subs]) try { cb(); } catch (err) { console.error('[mapPick] subscriber failed:', err); }
  }
}

export const mapPickSession = new MapPickSessionStore();
export function requestCountyMapPick(req: MapPickRequest): void {
  window.dispatchEvent(new CustomEvent<MapPickRequest>(PICK_COUNTY_EVENT, { detail: req }));
}

const ODDS_COLOR: Record<string, [number, number, number]> = {
  'all but certain': [0.24, 0.68, 0.36], likely: [0.42, 0.68, 0.32],
  'an even chance': [0.82, 0.66, 0.28], 'less than even': [0.84, 0.46, 0.22],
  unlikely: [0.78, 0.3, 0.24], 'a forlorn hope': [0.68, 0.2, 0.22],
};
export const PICK_OWN_RGB: [number, number, number] = [0.24, 0.48, 0.78];

export function pickColorForTarget(target: MapPickTarget, selected: boolean): [number, number, number] {
  if (selected) return [0.95, 0.8, 0.3];
  return ODDS_COLOR[(target.odds ?? '').trim().toLowerCase()] ?? [0.28, 0.62, 0.56];
}

/** Map eligible TitleNode IDs (Count..Emperor) and player titles onto County LocationNode IDs. */
export function resolvePickCounties(
  world: OverworldPayload,
  eligible: ReadonlyMap<string, MapPickTarget>,
  ownTitles?: ReadonlySet<string>,
  homeCountyId?: string | null,
): ResolvedPickMap {
  const countyToTarget = new Map<string, string>();
  const countiesOfTarget = new Map<string, string[]>();
  const seatOfTarget = new Map<string, string>();
  const ownCounties = new Set<string>(homeCountyId ? [homeCountyId] : []);
  const typeOf = new Map(world.locations.map((l) => [l.id, l.type]));
  const tierOf = new Map(world.titles.map((t) => [t.id, t.tier]));
  const countyTitle = new Map<string, string>();
  const directCapital = new Map<string, string>();
  for (const [tid, locId] of world.title_edges?.capitals ?? []) {
    if (typeOf.get(locId) !== 'County') continue;
    if (tierOf.get(tid) === 'Count') countyTitle.set(locId, tid);
    if (eligible.has(tid)) directCapital.set(tid, locId);
    if (ownTitles?.has(tid)) ownCounties.add(locId);
  }
  const liegeOf = new Map<string, string>();
  for (const [v, l] of world.title_edges?.de_facto ?? []) liegeOf.set(v, l);
  const link = (cid: string, tid: string) => {
    if (countyToTarget.has(cid)) return;
    countyToTarget.set(cid, tid);
    const list = countiesOfTarget.get(tid);
    if (list) list.push(cid); else countiesOfTarget.set(tid, [cid]);
  };
  for (const s of world.realm_seats ?? []) {
    if (eligible.has(s.title) && s.county && typeOf.get(s.county) === 'County') {
      seatOfTarget.set(s.title, s.county); link(s.county, s.title);
    }
  }
  for (const [cid, countTid] of countyTitle) {
    const seen = new Set<string>();
    for (let cur: string | undefined = countTid; cur && !seen.has(cur) && seen.size < 6; cur = liegeOf.get(cur)) {
      seen.add(cur);
      if (ownTitles?.has(cur)) ownCounties.add(cid);
      if (!countyToTarget.has(cid) && eligible.has(cur)) link(cid, cur);
      if (ownTitles?.has(cur)) break;
    }
  }
  for (const [tid, cid] of directCapital) { if (!seatOfTarget.has(tid)) seatOfTarget.set(tid, cid); link(cid, tid); }
  return { countyToTarget, countiesOfTarget, seatOfTarget, ownCounties };
}
