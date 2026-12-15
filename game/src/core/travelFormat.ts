/**
 * Travel vocabulary + formatting, single-sourced (the core/money.ts pattern).
 * The mode / road-type / stance unions mirror the server's travel_model /
 * travel_events constants — a new value is a one-file client edit here.
 * JourneyBar, RoutePlannerPanel and the plan-route map layer all render stop
 * icons/labels through these helpers so the wordings can't drift apart.
 */

/** The LAND modes: the only ones the route planner may offer. */
export const MODES = ['foot', 'horse', 'carriage'] as const;
export type TravelMode = (typeof MODES)[number];
/** A live journey's mode as the server reports it: a land mode, or 'ship' for a
 *  passage taken at the Docks (backend db/passage.py). DISPLAY only — 'ship' is
 *  never planned on the land planner (isPlannableMode). */
export type JourneyMode = TravelMode | 'ship';
export const MODE_LABEL: Record<string, string> = {
  foot: 'On foot',
  horse: 'Horse',
  carriage: 'Carriage',
  ship: 'By ship',
};

/** May the land route planner offer this mode? Never 'ship' (a voyage is booked at the Docks). */
export function isPlannableMode(m: string): m is TravelMode {
  return (MODES as readonly string[]).includes(m);
}

export const ROAD_TYPES = ['kings', 'local', 'mountain', 'offroad', 'mixed'] as const;
export type RoadType = (typeof ROAD_TYPES)[number];
export const ROAD_LABEL: Record<string, string> = {
  kings: "the King's Road",
  local: 'county roads',
  mountain: 'the mountain pass',
  offroad: 'open country',
  mixed: 'mixed roads',
};

/** Realm border stance (server: travel_model.realm_stance). */
export const STANCES = ['open', 'wary', 'closed'] as const;
export type RealmStance = (typeof STANCES)[number];
/** Border-pylon tint per stance (map layer). */
export const STANCE_TINT_HEX: Record<RealmStance, string> = {
  open: '#A6926F',
  wary: '#E8C95C',
  closed: '#B0483A',
};

/** The name sea_lanes.itinerary gives a night halt at sea (its stop is typed 'camp'). */
export const SEA_STOP_NAME = 'At sea';

/** Is this halt a night at sea (a voyage's leg end)? */
export function isSeaStop(stop: StopLike | null | undefined): boolean {
  if (!stop) return false;
  // The server's own flag (sea_lanes.itinerary marks the halt `sea: true`); the name stays as the
  // fallback for a voyage row saved before the flag existed.
  if (stop.sea === true) return true;
  return stop.type === 'camp' && stop.name === SEA_STOP_NAME;
}

/** Structural stop shape — matches net/BackendAPI's TravelStop. */
export interface StopLike {
  type: string;
  name?: string | null;
  sea?: boolean;
}

export function stopIcon(t: string): string {
  return t === 'arrive' ? '🏁' : t === 'inn' ? '🛏' : t === 'settlement' ? '🏘' : '🏕';
}

/** Itinerary-row label (planner casing is canonical). */
export function stopLabel(stop: StopLike): string {
  if (stop.type === 'arrive') return '🏁 Arrival';
  if (stop.type === 'inn') return `🛏 ${stop.name ?? 'A roadside inn'}`;
  if (stop.type === 'settlement') return `🏘 ${stop.name ?? 'A settlement'}`;
  if (isSeaStop(stop)) return '🌙 A night at sea';
  return '🏕 Camp under the stars';
}

/** Lowercase in-sentence phrase (map night labels: "Night 1 — a roadside inn"). */
export function stopPhrase(stop: StopLike): string {
  if (stop.type === 'inn') return stop.name ?? 'a roadside inn';
  // A night halt at sea is typed 'camp' and named "At sea" (sea_lanes.itinerary).
  if (isSeaStop(stop)) return 'at sea';
  if (stop.type === 'camp') return 'camp';
  return stop.name ?? 'a settlement';
}
