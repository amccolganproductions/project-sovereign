/**
 * TAKE SHIP, after the ship sails (towns M2, 2026-11-13): the voyage's own
 * fields on the payloads the land journey already uses. A voyage is an
 * ordinary party journey with `mode: "ship"` (backend db/passage.py), so the
 * calls are the land ones (travelStatus, travelColumn, travelStop); only the
 * fields below are new, and they are read here so BackendAPI.ts stays the
 * land's (backend travel_api.travel_status / travel_column).
 */
import type { TravelColumnInfo, TravelJourney } from './BackendAPI';

/** The journey status's sea fields (travel_api.travel_status). */
export interface VoyageFields {
  /** Under sail: the bar never says road or saddle, offers no Edit route, never opens RoadTier. */
  by_sea?: boolean;
  /** Where the night halt and the talk on deck sit ("loc_travel_deck_room"); null on land. */
  deck_room_id?: string | null;
  /** A storm drove the ship ashore: the voyage ended at the nearest coastal town. */
  cast_ashore?: boolean;
}

export type VoyageJourney = TravelJourney & VoyageFields;

/** The deck's structure (backend passage.DECK_STRUCT_ID): the interior the talk on deck opens. */
export const DECK_STRUCT_ID = 'loc_travel_deck';

/** Is this journey a voyage? The mode is the server's own test (journey_runtime.is_ship);
 *  `by_sea` is read too so a status from either field reads as the sea. */
export function isVoyage(j: TravelJourney | null | undefined): boolean {
  if (!j) return false;
  const v = j as VoyageJourney;
  return j.mode === 'ship' || v.by_sea === true;
}

/** /api/travel/column at sea answers the deck and `at_sea: true`. */
export function columnAtSea(col: TravelColumnInfo | null | undefined): boolean {
  return !!col && (col as TravelColumnInfo & { at_sea?: boolean }).at_sea === true;
}
