import type { BackendAPI, BuildingPayload, CastleEntry } from '../net/BackendAPI';
import { landWhereHeld, withSally } from '../ui/sally';

/**
 * WHERE A BUILDING'S WAY OUT LEADS (Open Country, R1.5 — the client half).
 *
 * Backspace, the breadcrumb and the glowing threshold all leave an interior,
 * and until the open country they all assumed ONE answer: the building's
 * parent is a town, so `goto('settlement')`. A wild place's parent is not a
 * town. The server names the difference with the parent's `type`
 * (world_api.world_building): a town's parent is `{id, name}` with NO type
 * ("absent type = a settlement", exactly as before); a wild place's is typed.
 *
 *   town            no type, or a settlement type  -> the settlement tier, as ever
 *   point's scene   the point's own open-air room  -> the COUNTY map (the point
 *                   is a cairn on it; there is no town to surface into)
 *   landmark        a hunter's cabin, a lighthouse, an outdoor landmark's own
 *                   scene; its parent is its POINT -> the point's scene, the
 *                   open ground you came in across (the server serves a point's
 *                   id as its scene) — an OLD landmark only: one that hosts
 *                   its place (a wild host) is a point scene above
 *   county inn      parent is its Traveler's Inn POI (or the County) -> the
 *                   COUNTY map
 *   none            no parent at all -> the overworld, as ever
 *
 * Never `goto('settlement')` with a non-town parent: the settlement tier asks
 * the server for a SETTLEMENT payload and a point or a POI is not one.
 */
export type WayOut =
  | { kind: 'overworld' }
  | { kind: 'town'; parentId: string }
  | { kind: 'county'; travelId: string; countyId: string | null }
  | { kind: 'point'; pointId: string; countyId: string | null };

/** Parent types the server never tags but a hand-rolled payload might. */
const TOWN_TYPES: ReadonlySet<string> = new Set(['Settlement', 'Village', 'Fortification']);

/** A point's own open-air scene: the server mints it as `<point>_scene` with
 *  `blob.point_scene` (db/open_country.ensure_point_scene).
 *
 *  ...and, since the Open Country look (S1), a WILD HOST: a landmark that hosts
 *  its point's place, open ground and all (`wild_layout` served, or
 *  `blob.wild_host`). Its parent is its point, and the point resolves BACK to
 *  this very host — so "out onto the point" would walk the lord into the place
 *  he is leaving. Out of a wild host's open ground is the COUNTY map, as out of
 *  a point's scene; out of its rooms is its own open ground (InteriorTier's
 *  way out, within the scene). */
export function isPointScene(payload: BuildingPayload): boolean {
  const blob = payload.building.blob as { point_scene?: boolean; wild_host?: boolean } | null;
  return blob?.point_scene === true || blob?.wild_host === true || !!payload.wild_layout
    || payload.building.id.endsWith('_scene');
}

export function wayOutOf(payload: BuildingPayload): WayOut {
  const parent = payload.parent;
  if (!parent) return { kind: 'overworld' };
  if (!parent.type || TOWN_TYPES.has(parent.type)) return { kind: 'town', parentId: parent.id };
  const countyId = parent.county?.id ?? null;
  // A county inn (the POI, or the County itself) and a point's own scene both
  // surface onto the county map; only a LANDMARK steps out onto its point.
  if (isPointScene(payload) || parent.type === "Traveler's Inn" || parent.type === 'County') {
    return { kind: 'county', travelId: parent.id, countyId };
  }
  return { kind: 'point', pointId: parent.id, countyId };
}

/** (PLAN_CT2 T7b) Out of a keep or a bailey building of a castle the TOWN draws: the door's place in the town's
 *  metres (the server's parent.door: the keep's stand before its steps, an outbuilding's sill), else null - and
 *  then the building's own local_x/angle are the FORT's frame and must not be posed in the town. */
export function townDoorOf(payload: BuildingPayload): [number, number] | null {
  const d = payload.parent?.fort_id ? payload.parent.door : null;
  const p = d?.stand ?? d?.sill ?? null;
  return p && Number.isFinite(p[0]) && Number.isFinite(p[1]) ? [p[0], p[1]] : null;
}

/** Where he stands on leaving by the building's front door, in the PARENT scene's metres — you exit where the
 *  door is, not into the middle of some field. (PLAN_CT2 T7b) a castle the town draws: its door in the TOWN's
 *  metres (the blob's are the fort's frame). Moved out of InteriorTier.stepOutside (on-foot P1.3): Backspace and
 *  the breadcrumb stand him there too. */
export function exitDoorOf(payload: BuildingPayload): [number, number] {
  const townDoor = townDoorOf(payload);
  if (townDoor) return townDoor;
  const blob = payload.building.blob as Record<string, unknown> | null;
  const lx = Number(blob?.local_x ?? payload.building.local_x ?? 50);
  const lz = Number(blob?.local_y ?? payload.building.local_y ?? 50);
  const ang = (Number(blob?.angle ?? 0) * Math.PI) / 180;
  const halfL = (payload.building.height || 8) / 2;
  return [lx + (halfL + 1.6) * Math.sin(ang), lz - (halfL + 1.6) * Math.cos(ang)];
}

/** (PLAN_ESTATES E5d) Forts whose entry answered `building` (a lone castle's lands still being planned): the
 *  settlement scene's veil says so while it waits. */
export const estateLooks = new Set<string>();

/** (PLAN_CT2 T7b, D9) Entering a fort whose castle its town lays out: the town and the landing (CastleEntry), or
 *  null for every other fort (it keeps its own castle scene) and on any failure (the old path, as before). */
export async function townCastleEntry(api: BackendAPI, fortId: string): Promise<CastleEntry | null> {
  try {
    const e = await api.castleEntry(fortId);
    if (e.building) estateLooks.add(fortId);
    return e.town_id && e.at ? e : null;
  } catch {
    return null;
  }
}

/** Stand the lord at a town point (he is moving there): onto the town's node, then his pose in its metres (the
 *  pose's ref must be his node or above it, so the travel goes first). A refusal (a barred gate) leaves him put.
 *  (PLAN_SALLY) Out of a besieged castle into its free town is a sally: the room travel goes through the sally port
 *  (ui/sally.ts) and -> null when the siege stopped it (its line `say`-n, declined, or seen: no descent then). */
export async function standInTown(api: BackendAPI, townId: string, at: [number, number],
                                  say: (t: string) => void = (t) => console.info(`[sally] ${t}`),
                                  toName?: string,
                                  out?: { parley_kept?: boolean }): Promise<boolean | null> {
  try {
    // toName: the town he steps into; unknown -> null, so the card never names the back way's far place for it
    const t = await withSally((c) => api.travel(townId, { sally_confirm: c }), {
      toName: toName || null, say: (m) => say(`(${m})`), land: () => landWhereHeld(api) });
    if (!t) return null;
    // (on-foot P3.8) the step's own word on a talk carried onto it (HUDBar.gotoNav's second move)
    if (out) out.parley_kept = t.parley_kept === true;
    await api.setPose(at[0], at[1], undefined, 0, townId);
    window.dispatchEvent(new Event('sovereign:moved'));
    return true;
  } catch {
    return false;
  }
}
