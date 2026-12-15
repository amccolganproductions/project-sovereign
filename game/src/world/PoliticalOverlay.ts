/**
 * The world map's political vocabulary: its map modes and the curated
 * realm palette. The painted atlas draws the paint itself
 * (world/atlas/politicalPaint.ts); the classic map's vertex-tint overlay
 * that lived here was retired with the classic map on 2026-09-26.
 * 'economy' (commodities wave 2) tints each county the lord knows by its
 * food band, from /api/finance/econ_map; an unknown county shows bare land.
 */
import type { OverworldPayload } from '../net/BackendAPI';

export type MapMode = 'terrain' | 'kingdom' | 'duchy' | 'county' | 'economy' | 'faith' | 'war';
export const MAP_MODES: MapMode[] = ['terrain', 'kingdom', 'duchy', 'county', 'economy', 'faith', 'war'];

/** Zero-omniscience War mode (W2a): reported county war statuses over terrain;
 *  unreported counties stay bare land. */
export const WAR_STATUS_COLOR: Record<string, [number, number, number]> = {
  own_war: [0.78, 0.22, 0.2], allied: [0.27, 0.5, 0.78], occupied: [0.58, 0.3, 0.6],
  besieged: [0.88, 0.45, 0.16], contested: [0.82, 0.68, 0.24],
};
export const WAR_STATUS_LABEL: Record<string, string> = {
  own_war: 'Own war', allied: 'Allied war', occupied: 'Occupied', besieged: 'Besieged', contested: 'Contested',
};
export const WAR_SIGHTING_LABEL: Record<string, string> = { host: 'Host', siege: 'Siege', supply_cart: 'Supply cart' };
const WAR_SOURCE_WORD: Record<string, string> = {
  self: 'Seen yourself', marshal: "Marshal's word", scout: "Scout's report", courier: "Courier's word", council: 'Council word',
};
export const warAgeLabel = (ageDays: number): string =>
  ageDays <= 0 ? 'today' : ageDays === 1 ? '1 day ago' : `${ageDays} days ago`;
export const warReportStamp = (source: string, ageDays: number): string =>
  `${WAR_SOURCE_WORD[source] ?? (source || 'Report')}, ${warAgeLabel(ageDays)}`;

/** The Faith mode (marriage under strain P6): each county the lord knows, by
 *  the official faith of its count (/api/world/faith_map); an unknown county
 *  shows bare land, as in the Economy mode. One colour per faith, readable
 *  over terrain; a faith not listed falls back to the realm palette's hash. */
export const FAITH_COLOR: Record<string, [number, number, number]> = {
  rel_catholic: [0.86, 0.76, 0.36],
  rel_orthodox: [0.6, 0.34, 0.62],
  rel_sunni: [0.25, 0.55, 0.35],
  rel_jewish: [0.3, 0.45, 0.75],
  rel_norse: [0.72, 0.3, 0.25],
  rel_tengri: [0.36, 0.66, 0.8],
  rel_slavic: [0.85, 0.5, 0.22],
  rel_cathar: [0.88, 0.87, 0.8],
  rel_matriarchal: [0.7, 0.72, 0.88],
  rel_atheism: [0.26, 0.26, 0.29],
};
export function faithColor(id: string): [number, number, number] {
  return FAITH_COLOR[id] ?? realmColor(id);
}

/** The food bands' map colours (Plenty → Famine): green through amber to a
 *  dried-blood red, readable over terrain like the realm palette. */
export const FOOD_BAND_COLOR: Record<string, [number, number, number]> = {
  plenty: [0.33, 0.6, 0.3],
  enough: [0.62, 0.66, 0.34],
  lean: [0.85, 0.64, 0.26],
  dearth: [0.8, 0.38, 0.2],
  famine: [0.56, 0.13, 0.13],
};
export const FOOD_BAND_LABEL: Record<string, string> = {
  plenty: 'Plenty',
  enough: 'Enough',
  lean: 'Lean',
  dearth: 'Dearth',
  famine: 'Famine',
};

/**
 * Curated realm palette — bright, regal, all readable over terrain (random
 * hues kept rolling murky navies). Realms hash into it; repeats are fine,
 * borders keep neighbors apart.
 */
export const REALM_PALETTE: [number, number, number][] = [
  [0.75, 0.29, 0.27], // crimson
  [0.83, 0.66, 0.25], // gold
  [0.38, 0.6, 0.32], // forest
  [0.3, 0.62, 0.61], // teal
  [0.36, 0.51, 0.75], // azure
  [0.6, 0.42, 0.72], // amethyst
  [0.82, 0.51, 0.28], // amber
  [0.78, 0.45, 0.58], // rose
  [0.55, 0.6, 0.29], // olive
  [0.44, 0.36, 0.65], // indigo
  [0.71, 0.56, 0.42], // tawny
  [0.35, 0.55, 0.47], // jade
];

export function realmColor(id: string): [number, number, number] {
  let h = 2166136261;
  for (let i = 0; i < id.length; i++) {
    h = ((h ^ id.charCodeAt(i)) * 16777619) >>> 0;
  }
  return REALM_PALETTE[h % REALM_PALETTE.length];
}

/** One realm seat the map marks in a political mode (bug inbox 10-23:
 *  "kingdom view > kingdom capitals, duchy view > duchy capitals"). */
export interface SeatMark {
  /** The holding marked (a castle; a town where the seat county has none). */
  holding: string;
  /** The realm(s) seated there, for the hover ("Seat of …"). */
  realms: string[];
  style: 'crown' | 'coronet';
}

/** The seats a political mode marks, read off the realms the paint draws
 *  (atlas/politicalPaint.ts: each county's DE FACTO chain of titles):
 *  - kingdom: the top of every chain — a king's, and an independent duke's
 *    or count's, whoever answers to no one — under a crown;
 *  - duchy: the first duke of every chain, and a count with no liege at all,
 *    under a coronet. A county held straight under a crown is painted as its
 *    de jure duchy, which has no duke: no mark.
 *  Any other mode marks nothing. The seat is the backend's LIVE one
 *  (`realm_seats`), so a conquest, a usurpation or a new holder moves it. */
export function realmSeatMarks(world: OverworldPayload, mode: MapMode): SeatMark[] {
  if (mode !== 'kingdom' && mode !== 'duchy') return [];
  const seats = world.realm_seats ?? [];
  if (seats.length === 0) return [];
  const typeOf = new Map(world.locations.map((l) => [l.id, l.type]));
  const tierOf = new Map(world.titles.map((t) => [t.id, t.tier]));
  const nameOf = new Map(world.titles.map((t) => [t.id, t.name]));
  const lieges = new Map<string, string>();
  for (const [v, l] of world.title_edges?.de_facto ?? []) lieges.set(v, l);
  const want = new Set<string>();
  for (const [t, loc] of world.title_edges?.capitals ?? []) {
    if (tierOf.get(t) !== 'Count' || typeOf.get(loc) !== 'County') continue;
    // the same walk as politicalPaint's chainOf
    const chain = [t];
    for (let cur = lieges.get(t); cur && !chain.includes(cur) && chain.length < 6; cur = lieges.get(cur)) chain.push(cur);
    if (mode === 'kingdom') want.add(chain[chain.length - 1]);
    else {
      const duke = chain.find((c) => tierOf.get(c) === 'Duke');
      if (duke) want.add(duke);
      else if (chain.length === 1) want.add(t);
    }
  }
  const style = mode === 'kingdom' ? 'crown' : 'coronet';
  const byHolding = new Map<string, SeatMark>();
  for (const s of seats) {
    if (!want.has(s.title)) continue;
    const name = nameOf.get(s.title) ?? s.title;
    const had = byHolding.get(s.holding);
    if (had) {
      if (!had.realms.includes(name)) had.realms.push(name);
    } else byHolding.set(s.holding, { holding: s.holding, realms: [name], style });
  }
  return [...byHolding.values()];
}
