import { Vector3 } from '@babylonjs/core';
import type { BuildingAsset } from '../net/BackendAPI';
import type { OrientedRect } from './interiorNav';
import { assetLook, propFootprint, propSurfaces, specKeyFor } from '../tiers/interiorProps';
import { pointInRing } from '../world/geometry';

/**
 * Stations & spacing — where a body can meaningfully BE in a room. Asset
 * points become claimable stations (sit on the chair, warm at the hearth,
 * rest on the bed, stand at the table, gaze from the window); free-floor
 * spots space out via a golden-angle spiral so wisps never stack.
 */

export type StationKind = 'seat' | 'warm' | 'rest' | 'stand' | 'gaze' | 'work' | 'light'
  | 'cradle';

export interface Station {
  id: string;
  kind: StationKind;
  pos: Vector3;
  roomId: string;
  level: number;
  /** Source asset name — lets special furniture (the map table) offer custom verbs. */
  name?: string;
  /**
   * Which way a body at this station FACES, in radians — the same convention
   * `wisp.face()` and `root.rotation.y` already use. This is the yaw the PROP
   * MESH is actually drawn at, which is NOT always `asset.yaw`: when the
   * generator sends null, InteriorTier guesses a wall normal for the mesh, and
   * a station laid out off the raw yaw then sits crosswise to the bench you
   * can see.
   */
  faceYaw: number;
  /**
   * WORLD y of the surface this body makes contact with — the seat top for a
   * seat, the mattress for a bed, the floor for anything you do on your feet.
   * This is what replaces the magic -0.35 / -0.62 drops.
   */
  surfaceY: number;
  /**
   * Where a body SITS at this station, when sitting is a different place from
   * being at it. Only beds have one. A PROPER bed (half-width >= 0.55 m) is
   * sat on at a LONG SIDE that is clear of walls and furniture, both sitters
   * along that one side, facing out (the user, 2026-12-02: "sit on the side
   * of the bed rather than at the end"); with neither side clear, and on
   * every pallet or cot, at the FOOT edge of her half, facing out over the
   * foot (seatBeds).
   */
  seat?: { pos: Vector3; faceYaw: number; surfaceY: number };
  /**
   * Where she sits instead while the OTHER half's body LIES (rev_bed R8: a
   * lone sitter never perches on a lying partner's half): her own half's long
   * side if clear, else her half's foot. Absent when `seat` is already on her
   * own half. InteriorTier's bedSeatOf chooses.
   */
  seatSolo?: { pos: Vector3; faceYaw: number; surfaceY: number };
  /**
   * The PROP'S OWN centre and drawn yaw, for the stations whose `pos` stands
   * a body clear of the furniture (stand/work/warm/gaze). `pos` is where the
   * FEET go — a metre out in front — so a pick target built at `pos` floats
   * beside the thing it is supposed to be. Anything that wants to click the
   * furniture ITSELF (the map table) builds its target here instead. Never
   * use this for walking: the body would stand inside the table.
   */
  anchor?: { pos: Vector3; yaw: number };
}

// MIRROR: keep in sync with backend/db/posture.py (FURNITURE_KINDS) — the
// server states these postures as FACT in the dialogue prompt.
//
// 'cradle' is the ONE kind with no row over there, and deliberately so: it
// is not a posture any body can hold. Nobody stands, sits or lies at a
// cradle — it is where a babe in arms is, and a babe in arms has no pose
// book entry, no idle turn and no line in the prompt. Adding it to
// FURNITURE_KINDS would invent a stance the server has no phrase for.
const STATION_KINDS: [RegExp, StationKind][] = [
  // Before the seat row: a cradle is not furniture anyone uses.
  [/cradle/i, 'cradle'],
  // (?<!work)bench: a WORKbench is a labour surface, not a pew.
  // A DAIS IS NOT A SEAT (bug inbox 10-31): it is the 0.22 m platform the
  // throne stands on, with no seat top, so its "seat" put the body at chair
  // height on the dais's centre — inside the throne. MIRROR: posture.py.
  // A TRADE BENCH IS NOT A SEAT either (P1, CONTRACT section 4): a skinning
  // or fletching bench is a bloody worktable, not a three-place pew.
  [/chair|(?<!work)(?<!skinning )(?<!fletching )bench|pew|throne|stool/i, 'seat'],
  [/hearth|brazier|oven|furnace|forge|campfire|fire ?pit/i, 'warm'],
  // cots, straw pallets and bedrolls are beds too — sleepers must lie down
  [/bed|\bcot\b|pallet|sleeping mat/i, 'rest'],
  // labour stations before the generic tables — "Counting Table" is work.
  // A WRITING desk is a labour surface too; it sat in the generic table row
  // below and so could only ever offer 'stand'. A bare "Desk" keeps that.
  // "writing TABLE" is the same piece of furniture as a writing desk and was
  // falling to the generic table row — which is how one came to be treated as
  // a seat and put the player on the floor beside it.
  // The landmarks' trades (P1, CONTRACT section 4) are WORK stations too —
  // above the stand row, whose desk/workbench would eat "Log Desk".
  [/cook's table|butcher block|wash tub|dough table|counting table|training post|watch post|broom|writing desk|writing table|escritoire|lectern|skinning|fletching|cheese press|butter churn|salting tub|grindstone|mending frame|log desk|well head|wellhead|anvil|quench tub|cauldron|cook ?pot|steam box|still|alembic/i, 'work'],
  // A CANDLE STAND IS A THING YOU LIGHT (Track C). This row existed only on
  // the server, so no light ever got a station — no pick target, no menu —
  // and the "Set a flame to it" / "Pinch it out" wheel was unreachable. Above
  // the generic stand row, or "Candle Stand" is eaten by it; "candelabr" and
  // "rushlight" because neither a Candelabrum nor a Rushlight Holder says
  // "candle". A brazier, a hearth, an oven are the warm row's: KEPT fires,
  // not lights you put out.
  [/candle|candelabr|rushlight|taper|sconce|torch|lantern|lamp|cresset/i, 'light'],
  [/table|counter|bar\b|desk|workbench|altar|market stall|bier|catafalque|tomb|sarcophagus|gravestone|headstone/i, 'stand'],
  [/window/i, 'gaze'],
];

/** Which station suits what someone is doing (schedule activity text).
 *  MIRROR: keep in sync with backend/db/posture.py (ACTIVITY_STANCES).
 *  Fallback only — the room payload's server-computed `posture` wins. */
export function stationKindForActivity(activity: string | null | undefined): StationKind | null {
  if (!activity) return null;
  // "On her half-day, with her kin in <town>" (backend/db/outings.py): first, the label carries a
  // town's name that must not match a row below.
  if (/half-day/i.test(activity)) return 'seat';
  if (/asleep|abed|lying|resting/i.test(activity)) return 'rest';
  if (/hearth|warm/i.test(activity)) return 'warm';
  if (/prayer|worship|offices|at the holy office|wedding rite|baptism|naming rite|funeral rite|standing at the rites|at the ceremony|oaths/i.test(activity)) return 'seat';
  // "supper" bare: the servers' second sitting ("At the servers' supper") sits too.
  // "evening cup": a thin tavern patron's bare "An evening cup" (posture.py).
  if (/dining|at table|supper|breaking their fast|cup at|evening cup/i.test(activity)) return 'seat';
  // A council SITS — it is the one duty defined by being round a board.
  if (/council|at the board|in session/i.test(activity)) return 'seat';
  // "At leisure" (the family's afternoon, the day rooms' off hours) sits too:
  // standing, nobody had a seat to rise from when the lord came in (posture.py).
  if (/leisure/i.test(activity)) return 'seat';
  if (
    /spit|scrubbing|pots|wash|tidying|inspect|drill|mash|ovens|loaves|butts|stalls|hounds|hawks|wardrobe|arms|lessons|serving/i.test(
      activity,
    )
  )
    return 'work';
  // Letters and ledgers are work, not loitering.
  if (/ledgers|letters|accounts|correspondence/i.test(activity)) return 'work';
  if (/on watch|keeping the gate/i.test(activity)) return 'stand';
  if (/labour|court|toilette/i.test(activity)) return 'stand';
  return null;
}

/** Which station a parley move_to verb wants. */
export function stationKindForMove(moveTo: string): StationKind | null {
  switch (moveTo) {
    case 'hearth':
      return 'warm';
    case 'seat':
      return 'seat';
    case 'window':
      return 'gaze';
    default:
      return null;
  }
}

const GOLDEN = Math.PI * (3 - Math.sqrt(5));

/** One furnishing's ground rect, in the DRAWN frame — what freeSpot refuses
 *  to stand a body inside. */
/** A bed as laid out, for its sitting edge (seatBeds). */
interface BedRec {
  places: [Station, Station];
  x: number; z: number; yaw: number;
  fp: { cx: number; cz: number; hw: number; hl: number } | null;
}

/** A bed narrower than this (a pallet, a cot) is sat on at its foot only
 *  (rev_bed R8): its sides are no edge to perch on. */
const BED_SIDE_MIN_HW = 0.55;

interface PropBlock {
  x: number; z: number; floorY: number;
  c: number; s: number;
  cx: number; cz: number; hw: number; hl: number;
  radius?: number;
  assetId?: string;
  tag?: string;
  /** Stands out of doors on a wild host's terrain: a body's height there says
   *  nothing of its storey, so the block is never skipped by height. */
  terrain?: boolean;
}

/**
 * A WILD HOST'S GROUND (the Open Country look): the interior tier hosts open
 * country on real terrain, and a station out there stands on the hill, not
 * on the pad. InteriorTier supplies this; without it (every walled interior)
 * every floor is flat at its level's height, exactly as before.
 */
export interface SpotGround {
  /** Ground height above `level`'s floor at (x, z) — 0 under a roof. */
  delta(x: number, z: number, level: number): number;
  /** Out of doors on the terrain. */
  outdoor(x: number, z: number): boolean;
  /** Can a body stand at (x, z) of this room? False on water, a cliff face
   *  or inside the landmark's walls; true everywhere a room has floor. */
  standable(roomId: string, x: number, z: number): boolean;
}

type Pt = [number, number];

/**
 * A room's floor as the crowd layout reads it (the room-spread epic).
 *
 * The free-floor spiral measured a room by the distance from its centroid to
 * the NEAREST wall — in the 4.5 m x 30 m Long Gallery that is 1.65 m, so the
 * spiral never left a small disc in the middle and fifteen souls stood in one
 * knot there while 27 m of gallery stood empty. Placement now samples the
 * floor POLYGON across its whole extent.
 */
export interface FloorShape {
  /** The room — candidate grid and feature lookups are keyed on it. */
  roomId: string;
  ring: Pt[];
  /** Anchor height of a body standing on this floor (floor + 1.05). */
  y: number;
  /** Clearance from the wall's line (the tier's 0.35 m + a tall castle's
   *  deeper inner faces). */
  margin: number;
  /** Doorways and stair heads: their lanes are kept clear of knots. */
  doors: Pt[];
}

/** One party on open floor: a knot of talk (or a solo), or a drill. */
export interface CrowdGroup {
  ids: string[];
  kind: 'cluster' | 'rows';
  /** rows only: who stands out in front, facing the ranks. */
  leader?: string | null;
}

/** Where one soul of the crowd stands, and which way it faces at rest. */
export interface CrowdPlace {
  x: number;
  z: number;
  /** Wisp yaw convention, atan2(dx, dz). */
  faceYaw: number;
  /** The group's centre: a member of a knot faces it, a drift stays near it. */
  ax: number;
  az: number;
  /** How far from the anchor a drift may carry this body (0 = hold rank). */
  within: number;
  /** A knot member: re-aim at the anchor after any drift. */
  facesAnchor: boolean;
}

/** A sampled standing point, with the distance to the wall and the wall's
 *  inward normal there. */
interface FloorCand { x: number; z: number; d: number; nx: number; nz: number }

/** Grid step for floor candidates — finer than the 0.75 m body spacing. */
const FLOOR_STEP = 0.45;
/** Above this many grid points a huge yard is sampled more coarsely. */
const FLOOR_MAX_CANDS = 2600;
/** Ring radius of a knot of talk, by its size. */
const KNOT_R = [0, 0, 0.55, 0.8, 0.9, 1.0];
/** Drill: spacing along a rank, between ranks, and the leader's stand-off. */
const RANK_SX = 1.1;
const RANK_SZ = 1.2;
const RANK_LEAD = 2.0;
/** Bodies never closer than this (the old spiral's own 0.75). */
const BODY_GAP = 0.75;

/** Split a list into runs of `size` (the last may be shorter). */
function chunk<T>(xs: T[], size: number): T[][] {
  const out: T[][] = [];
  for (let i = 0; i < xs.length; i += size) out.push(xs.slice(i, i + size));
  return out;
}

/** Distance from (x, z) to the nearest door lane — the segment from a door
 *  to the floor's centre (fx, fz). 99 with no doors. */
function laneDist(x: number, z: number, doors: Pt[], fx: number, fz: number): number {
  let best = 99;
  for (const [ax, az] of doors) {
    const vx = fx - ax;
    const vz = fz - az;
    const len2 = vx * vx + vz * vz;
    let t = len2 > 0 ? ((x - ax) * vx + (z - az) * vz) / len2 : 0;
    t = t < 0 ? 0 : t > 1 ? 1 : t;
    const d = Math.hypot(x - (ax + t * vx), z - (az + t * vz));
    if (d < best) best = d;
  }
  return best;
}

/** FNV-1a — the seeded tie-breaks and size draws. */
export function hashStr(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

/** Distance to the nearest wall segment and the unit normal from it toward
 *  the point (into the room, for a point inside). */
function nearestWall(x: number, z: number, ring: Pt[]): { d: number; nx: number; nz: number } {
  let best = Infinity;
  let bx = 0;
  let bz = 0;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [ax, az] = ring[j];
    const [cx, cz] = ring[i];
    const vx = cx - ax;
    const vz = cz - az;
    const len2 = vx * vx + vz * vz;
    let t = len2 > 0 ? ((x - ax) * vx + (z - az) * vz) / len2 : 0;
    t = t < 0 ? 0 : t > 1 ? 1 : t;
    const px = ax + t * vx;
    const pz = az + t * vz;
    const d2 = (x - px) * (x - px) + (z - pz) * (z - pz);
    if (d2 < best) {
      best = d2;
      bx = px;
      bz = pz;
    }
  }
  const d = Math.sqrt(best);
  return d > 1e-6 ? { d, nx: (x - bx) / d, nz: (z - bz) / d } : { d, nx: 0, nz: 1 };
}

export class SpotManager {
  private readonly stations: Station[] = [];
  private readonly stationOf = new Map<string, string>(); // charId -> stationId
  private readonly occupied = new Set<string>();
  private readonly blocks: PropBlock[] = [];
  /** Every furnishing but the lights, by room — what a solo turns to look
   *  at, and what knots of talk gather beside (the room-spread epic). */
  private readonly features: { roomId: string; x: number; z: number }[] = [];
  /** Floor candidates per room (static: walls and props do not move). */
  private readonly floorCache = new Map<string, { cands: FloorCand[]; margin: number }>();
  /** The last few crowd layouts — a glimpse plan re-reads the same room on
   *  every roster read, and the answer must not cost a layout each time. */
  private readonly layoutMemo = new Map<string, Map<string, CrowdPlace>>();
  /** A wild host's terrain (see SpotGround); null everywhere else. */
  private ground: SpotGround | null = null;
  /** Each bed's two places and its frame, for seatBeds. */
  private readonly beds: BedRec[] = [];
  /** The host's floor-clearance test (the nav's walls and props); optional. */
  private clearAt: ((x: number, z: number, y: number, roomId: string) => boolean) | null = null;

  /** Tell the bed seats where a body's legs can go (InteriorTier: the nav —
   *  in the room, on a free cell). Set BEFORE `addFromAssets`. Optional:
   *  without it only the props' own footprints are asked. */
  setClearance(fn: ((x: number, z: number, y: number, roomId: string) => boolean) | null): void {
    this.clearAt = fn;
  }

  /** Stand the stations and the open floor on a wild host's terrain. Set
   *  BEFORE `addFromAssets`, which reads it. */
  setGround(g: SpotGround | null): void {
    this.ground = g;
    this.floorCache.clear();
    this.layoutMemo.clear();
  }

  /**
   * `yawById` carries the yaw each prop MESH was actually drawn at. Pass it:
   * when the generator sends no yaw, InteriorTier guesses a wall normal for the
   * mesh, and a station laid out off the raw `asset.yaw` then sits crosswise to
   * the bench you can see. Omitting it falls back to the raw yaw, which is the
   * old behaviour and the old bug.
   */
  addFromAssets(
    assets: BuildingAsset[],
    levelY: (z: number) => number,
    yawById?: Map<string, number>,
    roomNameById?: ReadonlyMap<string, string>,
  ): Station[] {
    this.floorCache.clear();
    this.layoutMemo.clear();
    const fromStation = this.stations.length;
    const laundryRoomRe = /laundry|bathhouse|\bbath\b|well|courtyard|kitchen|scullery/i;
    for (const a of assets) {
      // A furnishing worth turning to: anything but a light (a soul does not
      // stand gazing at a candle stand) or a cradle.
      if (!/candle|candelabr|rushlight|taper|sconce|torch|lantern|lamp|cresset|cradle/i.test(a.name)) {
        this.features.push({ roomId: a.room_id, x: a.local_x, z: a.local_y });
      }
      // EVERY bulky prop blocks the floor spiral, stationed or not — a body
      // "placed free" used to be able to stand inside a crate or a table.
      const blockFp = propFootprint(specKeyFor(a.name));
      const sc = assetLook(a).scale ?? 1;
      // Out of doors on a wild host the prop stands on the hill (PropKit
      // lifts it by the same delta): everything about it rides that height.
      const ground = this.ground;
      const dProp = ground?.delta(a.local_x, a.local_y, a.z_level) ?? 0;
      const firstNew = this.stations.length;
      if (blockFp) {
        const drawnYaw = yawById?.get(a.id) ?? (typeof a.yaw === 'number' ? a.yaw : 0);
        this.blocks.push({
          x: a.local_x, z: a.local_y, floorY: levelY(a.z_level) + dProp,
          c: Math.cos(drawnYaw), s: Math.sin(drawnYaw),
          cx: blockFp.cx * sc, cz: blockFp.cz * sc, hw: blockFp.hw * sc, hl: blockFp.hl * sc,
          ...(blockFp.radius !== undefined ? { radius: blockFp.radius * sc } : {}),
          assetId: a.id,
          terrain: !!ground?.outdoor(a.local_x, a.local_y),
        });
      }
      const basketWork = /\bbasket\b/i.test(a.name)
        && (/laundry/i.test(a.name) || laundryRoomRe.test(roomNameById?.get(a.room_id) ?? ''));
      const matchedKind: StationKind | null = basketWork
        ? 'work'
        : (STATION_KINDS.find(([rx]) => rx.test(a.name))?.[1] ?? null);
      if (matchedKind) {
        const kind = matchedKind;
        {
          const floorY = levelY(a.z_level);
          const y = floorY + 1.05;
          const yaw = yawById?.get(a.id) ?? (typeof a.yaw === 'number' ? a.yaw : 0);
          // The prop's own axes in room space. Props face +Z; the bench spread
          // below has always used +X as the long axis, which fixes the mapping.
          const fwdX = Math.sin(yaw);
          const fwdZ = Math.cos(yaw);
          const surf = propSurfaces(specKeyFor(a.name));
          // Where the BODY touches. Only sitting and lying leave the floor —
          // you work at a table standing on the boards, so a work station's
          // contact is the floor, not the tabletop.
          //
          // A cradle's surface is its MATTRESS — nothing is laid on the floor
          // beneath a cradle. Its linen slab is short (0.88m), so propSurfaces
          // reads it as a seat top rather than a deck; take seatY.
          const surfaceY = floorY + (
            kind === 'seat' ? (surf.seatY ?? 0.46)
              : kind === 'rest' ? (surf.deckY ?? 0.45)
                : kind === 'cradle' ? (surf.seatY ?? surf.deckY ?? 0.5)
                  : 0
          );
          // A seat or a bed faces the way the prop faces; everything you do on
          // your feet is done facing the prop, from the other side of it. A
          // cradle is looked INTO, from beside it, like a hearth.
          const faceYaw = kind === 'seat' || kind === 'rest' ? yaw : yaw + Math.PI;

          // Benches and pews seat several — spread stations along the
          // asset's long axis (perpendicular to its facing).
          // MIRROR: posture.py FURNITURE_SLOTS' second row (a trade bench seats nobody).
          if (kind === 'seat' && /(?<!skinning )(?<!fletching )bench|pews?/i.test(a.name)) {
            const ax = Math.cos(yaw);
            const az = -Math.sin(yaw);
            // THE SPREAD FROM THE WOOD (bed-council B1.7): a fixed ±0.85 sat
            // the two end sitters of a 1.6 m plank bench half off its ends
            // and 0.85 m from the middle one. A quarter metre in from each
            // end, never closer than half a metre apart nor wider than 0.8.
            const benchHw = blockFp?.hw ?? 1.1;
            const span = Math.min(0.8, Math.max(0.5, benchHw - 0.25));
            for (const [slot, t] of [['a', -span], ['b', 0], ['c', span]] as const) {
              this.stations.push({
                id: `${a.id}:${slot}`,
                kind,
                pos: new Vector3(a.local_x + ax * t, y, a.local_y + az * t),
                roomId: a.room_id,
                level: a.z_level,
                name: a.name,
                faceYaw,
                surfaceY,
              });
            }
          } else if (kind === 'rest') {
            const ax = Math.cos(yaw);
            const az = -Math.sin(yaw);
            const bedFp = propFootprint(specKeyFor(a.name));
            // The FOOT seat: a bed's side may stand against a wall; its foot
            // never does — the fallback, and a pallet's only edge (seatBeds
            // moves a proper bed's to a clear long side).
            const footT = (bedFp?.cz ?? 0) + (bedFp?.hl ?? 0.9) - 0.28;
            const placesAt = this.stations.length;
            for (const [slot, t] of [['a', -0.3], ['b', 0.3]] as const) {
              const slotX = a.local_x + ax * t;
              const slotZ = a.local_y + az * t;
              this.stations.push({
                id: `${a.id}:${slot}`,
                kind,
                pos: new Vector3(slotX, y, slotZ),
                roomId: a.room_id,
                level: a.z_level,
                name: a.name,
                faceYaw,
                surfaceY,
                seat: {
                  pos: new Vector3(slotX + fwdX * footT, y, slotZ + fwdZ * footT),
                  faceYaw: yaw,
                  surfaceY,
                },
              });
            }
            this.beds.push({
              places: [this.stations[placesAt], this.stations[placesAt + 1]],
              x: a.local_x, z: a.local_y, yaw, fp: bedFp,
            });
          } else {
          // Stand BESIDE the fire, not in it — and clear of the prop's own
          // bulk. This offset used to be applied in UNROTATED room space
          // (local_x + off, local_y + off * 0.4), so for a hearth set against
          // any wall but one it landed inside the fire or in the masonry
          // behind it. Offset along the prop's own forward instead, by its
          // half-depth plus a body's clearance.
          // A light is done on your feet like the rest: you stand before a
          // sconce to light it — a body's clearance past its FRONT edge (a
          // wall fitting's bulk stands out from the wall, cz > 0) — not
          // inside the wall it hangs on.
          const fp = kind === 'warm' || kind === 'stand' || kind === 'work' || kind === 'gaze'
            || kind === 'light'
            ? propFootprint(specKeyFor(a.name))
            : null;
          const off = !fp ? 0
            : (fp.radius !== undefined ? fp.radius : fp.cz + fp.hl) * sc
              + (kind === 'warm' ? 0.55 : 0.4);
          this.stations.push({
            id: a.id,
            kind,
            pos: new Vector3(a.local_x + fwdX * off, y, a.local_y + fwdZ * off),
            roomId: a.room_id,
            level: a.z_level,
            name: a.name,
            faceYaw,
            surfaceY,
            // Only these kinds step `pos` off the prop, so only these need
            // the prop's own place recorded to click the furniture itself.
            ...(fp ? { anchor: { pos: new Vector3(a.local_x, y, a.local_y), yaw } } : {}),
          });
          }
        }
      }
      // ON THE TERRAIN: what a body sits or lies on rides the prop (its
      // centre's ground); what it does on its feet stands on the ground
      // where the feet are.
      if (ground) {
        for (let i = firstNew; i < this.stations.length; i++) {
          const st = this.stations[i];
          const onProp = st.kind === 'seat' || st.kind === 'rest' || st.kind === 'cradle';
          const dFeet = onProp ? dProp : ground.delta(st.pos.x, st.pos.z, st.level);
          if (dFeet === 0 && dProp === 0) continue;
          st.pos.y += dFeet;
          st.surfaceY += dFeet;
          if (st.seat) {
            st.seat.pos.y += dProp;
            st.seat.surfaceY += dProp;
          }
          if (st.anchor) st.anchor.pos.y += dProp;
        }
      }
    }
    // Every prop is blocked now: the beds' sitting edges can ask what is
    // beside them.
    this.seatBeds();
    this.keepStandable(fromStation);
    return this.stations.slice(fromStation);
  }

  /**
   * A STEPPED-OFF PLACE IS GROUND A BODY CAN STAND ON (G#40, on-foot P2.2a.2).
   * Only with a ground that says what is standable (a wild host, the street):
   * a station whose `pos` stands the feet OFF its prop (a hearth, a table, a
   * fitting: it has an `anchor`) on water, a cliff face or inside a wall is
   * pulled back toward the prop, else turned to the prop's other side, else
   * dropped (no place is better than feet in the pond). A bed's sitting edge
   * (`seat`) that is not standable falls back to its own half's edge, else to
   * sitting on the place itself. Indoors `ground` is absent: nothing moves.
   */
  private keepStandable(from: number): void {
    const g = this.ground;
    if (!g) {
      // Indoors: move obstructed stepped-off stations to a clear perimeter spot facing their anchor.
      for (let i = from; i < this.stations.length; i++) {
        const st = this.stations[i], an = st.anchor;
        if (!an) continue;
        const baseId = st.id.replace(/:[a-c]$/, '');
        const ok = (x: number, z: number): boolean =>
          !this.insidePropXZ(x, st.pos.y, z, 0.22, baseId) && (this.clearAt?.(x, z, st.pos.y, st.roomId) ?? true);
        if (ok(st.pos.x, st.pos.z)) continue;
        const ox = st.pos.x - an.pos.x, oz = st.pos.z - an.pos.z, dist = Math.hypot(ox, oz);
        if (dist < 1e-4) continue;
        const fx = ox / dist, fz = oz / dist, rx = Math.cos(an.yaw), rz = -Math.sin(an.yaw);
        const own = this.blocks.find((b) => b.assetId === baseId);
        const sideR = own ? (own.radius ?? own.hw) + 0.42 : dist;
        const backR = own ? (own.radius ?? Math.max(0.2, own.hl - own.cz)) + 0.42 : dist;
        const diagR = Math.max(dist, sideR);
        const tries: [number, number][] = [
          [an.pos.x + fx * (dist + 0.22), an.pos.z + fz * (dist + 0.22)],
          [an.pos.x + fx * (dist + 0.45), an.pos.z + fz * (dist + 0.45)],
          [an.pos.x + rx * sideR, an.pos.z + rz * sideR], [an.pos.x - rx * sideR, an.pos.z - rz * sideR],
          [an.pos.x + (fx * 0.7 + rx * 0.7) * diagR, an.pos.z + (fz * 0.7 + rz * 0.7) * diagR],
          [an.pos.x + (fx * 0.7 - rx * 0.7) * diagR, an.pos.z + (fz * 0.7 - rz * 0.7) * diagR],
          [an.pos.x - fx * backR, an.pos.z - fz * backR],
          [an.pos.x + rx * (sideR + 0.4), an.pos.z + rz * (sideR + 0.4)],
          [an.pos.x - rx * (sideR + 0.4), an.pos.z - rz * (sideR + 0.4)],
        ];
        const hit = tries.find(([x, z]) => ok(x, z));
        if (hit) { st.pos.x = hit[0]; st.pos.z = hit[1]; st.faceYaw = Math.atan2(an.pos.x - hit[0], an.pos.z - hit[1]); }
      }
      return;
    }
    const lift = (st: Station, x: number, z: number): number =>
      g.delta(x, z, st.level) - g.delta(st.pos.x, st.pos.z, st.level);
    const free = (st: Station, x: number, z: number): boolean =>
      g.standable(st.roomId, x, z) && !this.insidePropXZ(x, st.pos.y, z, 0.05);
    const drop = new Set<Station>();
    for (let i = from; i < this.stations.length; i++) {
      const st = this.stations[i];
      if (st.seatSolo && !g.standable(st.roomId, st.seatSolo.pos.x, st.seatSolo.pos.z)) delete st.seatSolo;
      if (st.seat && !g.standable(st.roomId, st.seat.pos.x, st.seat.pos.z)) {
        if (st.seatSolo) st.seat = st.seatSolo;
        else delete st.seat;
        delete st.seatSolo;
      }
      const an = st.anchor;
      if (!an || g.standable(st.roomId, st.pos.x, st.pos.z)) continue;
      const ox = st.pos.x - an.pos.x;
      const oz = st.pos.z - an.pos.z;
      const tries: [number, number, boolean][] = [
        [an.pos.x + ox * 0.75, an.pos.z + oz * 0.75, false],
        [an.pos.x + ox * 0.5, an.pos.z + oz * 0.5, false],
        [an.pos.x - ox, an.pos.z - oz, true],
      ];
      const hit = tries.find(([x, z]) => free(st, x, z));
      if (!hit) {
        drop.add(st);
        continue;
      }
      const [x, z, turned] = hit;
      // (w2+3 review Neon C25 / Carbon C21) the place's contact rides with it: a body set on it
      // (bodySettle's surfaceY) stands on the ground it moved to, never the old point's height
      const dy = lift(st, x, z);
      st.pos.y += dy;
      st.surfaceY += dy;
      st.pos.x = x;
      st.pos.z = z;
      if (turned) st.faceYaw += Math.PI;
    }
    if (!drop.size) return;
    for (let i = this.stations.length - 1; i >= from; i--) {
      if (drop.has(this.stations[i])) this.stations.splice(i, 1);
    }
  }

  /**
   * THE BED IS SAT ON AT ITS SIDE (the user, 2026-12-02; rev_bed R8). For a
   * proper bed, the long side whose leg room (0.4 m out from the edge, at
   * both sitters' places) is clear of the walls and every prop is the
   * sitting edge: both places sit along it, 0.55 m apart, facing out. Both
   * clear: the roomier (a metre out). Neither (an alcove, a dorm row): the
   * foot, as before. A pallet or cot (half-width < 0.55) keeps its foot.
   * Each place's seatSolo is its OWN half's edge, for a sitter whose
   * bed-mate lies on the other half. Once per bed.
   */
  private seatBeds(): void {
    for (const bed of this.beds.splice(0)) {
      const fp = bed.fp;
      if (!fp || fp.hw < BED_SIDE_MIN_HW) continue;
      const [pa, pb] = bed.places;
      const y = pa.pos.y;
      const ax = Math.cos(bed.yaw);
      const az = -Math.sin(bed.yaw);
      const fx = Math.sin(bed.yaw);
      const fz = Math.cos(bed.yaw);
      const at = (lx: number, lz: number): [number, number] =>
        [bed.x + ax * lx + fx * lz, bed.z + az * lx + fz * lz];
      // Along the mattress, the hips of the two sitters (head is -Z): clear
      // of the pillow, a hand's breadth inside the foot.
      const mid = fp.cz + Math.min(0.2, fp.hl - 0.6);
      const zs = [mid - 0.275, mid + 0.275];
      const free = (lx: number, lz: number): boolean => {
        const [px, pz] = at(lx, lz);
        return !this.insidePropXZ(px, y, pz, 0.12) && (this.clearAt?.(px, pz, y, pa.roomId) ?? true);
      };
      const sideClear = (s: number): boolean => zs.every((lz) => free(fp.cx + s * (fp.hw + 0.4), lz));
      const sides = [1, -1].filter(sideClear);
      if (!sides.length) continue;
      const roomier = (s: number): number => (free(fp.cx + s * (fp.hw + 1.0), mid) ? 1 : 0);
      const side = sides.length === 2 ? (roomier(-1) > roomier(1) ? -1 : 1) : sides[0];
      const edge = (s: number, lz: number) => {
        const [sx, sz] = at(fp.cx + s * (fp.hw - 0.28), lz);
        return { pos: new Vector3(sx, y, sz), faceYaw: bed.yaw + s * Math.PI / 2, surfaceY: pa.surfaceY };
      };
      // Place :a lies on the bed's -X half, :b on its +X half.
      ([[pa, -1, zs[0]], [pb, 1, zs[1]]] as const).forEach(([st, own, lz]) => {
        const foot = st.seat;
        st.seat = edge(side, lz);
        if (own !== side) st.seatSolo = sides.includes(own) ? edge(own, mid) : foot;
      });
    }
  }

  /**
   * Floor that no AssetPoint stands for but a body must not stand in: a
   * mill's gear train (world/machines, MachineView.obstacles), each rect on
   * its storey. Blocked exactly as a bulky prop's footprint is, so the floor
   * spiral, the crowd's knots and their drift keep out of the pit wheel,
   * the stone tuns and the meal bins. Call after addFromAssets.
   */
  addKeepOuts(rects: readonly { level: number; rect: OrientedRect }[], levelY: (z: number) => number): void {
    if (!rects.length) return;
    this.floorCache.clear();
    this.layoutMemo.clear();
    for (const { level, rect } of rects) {
      // interiorNav's frame: hw along (cos yaw, sin yaw), hl across it. A
      // block's local x is read along (c, -s), so c = cos(yaw), s = -sin(yaw).
      this.blocks.push({
        x: rect.x, z: rect.z, floorY: levelY(level),
        c: Math.cos(rect.yaw), s: -Math.sin(rect.yaw),
        cx: 0, cz: 0, hw: rect.hw, hl: rect.hl,
        ...(rect.radius !== undefined ? { radius: rect.radius } : {}),
        ...(rect.tag ? { tag: rect.tag } : {}),
      });
    }
  }

  /** Remove all keep-out blocks added with the given `tag` (e.g. night pallets). */
  clearKeepOuts(tag: string): void {
    let removed = false;
    for (let i = this.blocks.length - 1; i >= 0; i--) {
      if (this.blocks[i].tag === tag) { this.blocks.splice(i, 1); removed = true; }
    }
    if (removed) { this.floorCache.clear(); this.layoutMemo.clear(); }
  }

  get all(): readonly Station[] {
    return this.stations;
  }

  /** Who holds a station, or null — the reverse of heldBy. The bed menu
   *  asks this to name the soul already lying there ("Lie beside them"). */
  occupantIdOf(stationId: string): string | null {
    if (!this.occupied.has(stationId)) return null;
    for (const [cid, sid] of this.stationOf) {
      if (sid === stationId) return cid;
    }
    return null;
  }

  /** The other place on the same furnishing (`:a` <-> `:b`), or null. A bed
   *  fans into two places but keeps ONE pick target, so a click always hands
   *  back `:a` — the act lane asks this for the free half. */
  siblingOf(stationId: string): Station | null {
    const m = /^(.*):([ab])$/.exec(stationId);
    if (!m) return null;
    const other = `${m[1]}:${m[2] === 'a' ? 'b' : 'a'}`;
    return this.stations.find((s) => s.id === other) ?? null;
  }

  /** Claim one specific station (clicked directly), if free. */
  claimById(charId: string, stationId: string): Station | null {
    const st = this.stations.find((s) => s.id === stationId);
    if (!st || this.occupied.has(stationId)) return null;
    this.release(charId);
    this.occupied.add(stationId);
    this.stationOf.set(charId, stationId);
    return st;
  }

  /** Claim a free station (optionally by kind/room), nearest to `near`. */
  claim(charId: string, opts: { kind?: StationKind | null; roomId?: string; near?: Vector3 }): Station | null {
    this.release(charId);
    const candidates = this.stations
      .filter((s) => !this.occupied.has(s.id))
      .filter((s) => (opts.roomId ? s.roomId === opts.roomId : true))
      // A CRADLE IS NEVER A CONSOLATION PRIZE. placeLive's last resort is a
      // kindless claim — "any free station in this room" — and without this
      // an adult with nowhere else to go would be seated in the crib, and
      // hold it against the babe the infant pass places afterwards. Only an
      // explicit `kind: 'cradle'` may take one.
      .filter((s) => (s.kind === 'cradle' ? opts.kind === 'cradle' : true))
      // ...NOR IS A LIGHT. Somebody with nowhere else to go does not stand
      // guard over a candle stand; only a soul sent to one explicitly (a
      // 'light' posture from the server) takes it.
      .filter((s) => (s.kind === 'light' ? opts.kind === 'light' : true))
      // ...NOR IS A BED (bug inbox 10-31). A soul with nowhere to sit was
      // handed the lord's bed by the kindless last resort, and drawn perched
      // on its foot or lying where nobody had put him to sleep. A bed is
      // taken only by a soul sent to LIE (an explicit 'rest') or bound to it
      // by id (claimById: the server's book, a chosen sit on its edge).
      .filter((s) => (s.kind === 'rest' ? opts.kind === 'rest' : true))
      .filter((s) => (opts.kind ? s.kind === opts.kind : true));
    if (candidates.length === 0) return null;
    const near = opts.near;
    candidates.sort((a, b) =>
      near ? Vector3.DistanceSquared(a.pos, near) - Vector3.DistanceSquared(b.pos, near) : 0,
    );
    const chosen = candidates[0];
    this.occupied.add(chosen.id);
    this.stationOf.set(charId, chosen.id);
    return chosen;
  }

  /**
   * The claim table as it stands, to put back with restoreClaims. ONLY for
   * a dry run that must decide places exactly as a real placement would and
   * then leave no trace: the open door's glimpses stand at the very places
   * the room-entry preload will claim at the threshold (InteriorTier's
   * placeLive 'plan' mode). The claims a room ENTRY makes are never undone
   * this way — they go through claim/claimById like any other.
   */
  snapshotClaims(): { stationOf: Map<string, string>; occupied: Set<string> } {
    return { stationOf: new Map(this.stationOf), occupied: new Set(this.occupied) };
  }

  restoreClaims(snap: { stationOf: Map<string, string>; occupied: Set<string> }): void {
    this.stationOf.clear();
    for (const [c, s] of snap.stationOf) this.stationOf.set(c, s);
    this.occupied.clear();
    for (const s of snap.occupied) this.occupied.add(s);
  }

  /** The station a character currently holds, if any. */
  heldBy(charId: string): Station | null {
    const sid = this.stationOf.get(charId);
    return sid ? (this.stations.find((s) => s.id === sid) ?? null) : null;
  }

  release(charId: string): void {
    const sid = this.stationOf.get(charId);
    if (sid) {
      this.occupied.delete(sid);
      this.stationOf.delete(charId);
    }
  }

  /**
   * A free spot on open floor: spiral out from the centre until we're at
   * least `minDist` from every taken position. `seedAngle` personalises the
   * spiral per character so refreshes converge on the same spot instead of
   * milling the whole crowd in circles. `maxRadius` (when given) keeps the
   * spiral inside the room — pass the centre's distance to the nearest wall.
   *
   * THE BUG THIS KILLS: the spiral was a fixed 40 candidates at
   * `0.32 * sqrt(i)`, so it never reached beyond ~2.0m — which at 0.75m
   * spacing cannot seat more than about fifteen bodies. Every soul past that
   * fell through to `return center.clone()`, i.e. was placed on the EXACT
   * room centroid, on top of whoever was already standing there. A castle
   * hall routinely holds more than fifteen now that placeholder staff are
   * shown (masked presence), so the overflow was the common case, not the
   * edge. Two fixes: spiral far enough to seat the crowd actually present,
   * and when nowhere is clear stand in the emptiest spot found rather than
   * the middle — the middle is precisely where everyone else already is.
   */
  freeSpot(
    center: Vector3,
    taken: Vector3[],
    minDist = 0.75,
    seedAngle = 0,
    maxRadius = 0,
  ): Vector3 {
    // Enough candidates to seat everyone already here, with room to spare.
    const tries = Math.max(48, (taken.length + 2) * 6);
    // Step scaled to the spacing asked for, so a wider minDist spirals wider
    // instead of testing the same crowded disc more finely.
    const step = Math.max(0.28, minDist * 0.45);
    const min2 = minDist * minDist;
    let best: Vector3 | null = null;
    let bestGap = -1;
    for (let i = 0; i < tries; i++) {
      const r = step * Math.sqrt(i);
      if (maxRadius > 0 && r > maxRadius) break;
      const a = i * GOLDEN + seedAngle;
      const p = new Vector3(center.x + Math.cos(a) * r, center.y, center.z + Math.sin(a) * r);
      // Never stand IN the furniture. Candidate zero is the exact room
      // centroid, and many rooms keep their board exactly there — the player
      // walked in and stood inside the refectory table on every fresh entry.
      if (this.insideProp(p)) continue;
      let gap2 = Infinity;
      for (const t of taken) {
        const d2 = Vector3.DistanceSquared(p, t);
        if (d2 < gap2) gap2 = d2;
      }
      if (gap2 >= min2) return p;
      if (gap2 > bestGap) {
        bestGap = gap2;
        best = p;
      }
    }
    return (best ?? center).clone();
  }

  // ─── THE CROWD ON OPEN FLOOR (the room-spread epic) ──────────────────────
  //
  // Player report: fifteen souls in one knot in the middle of the Long
  // Gallery. "Even if there are a lot of people in a room, I would rather them
  // be a bit more spread out in little groups or solo… even where grouping is
  // important it should have purpose." Three pieces:
  //   floor()       — standing points sampled over the room's whole POLYGON
  //                   (wall margin, props refused), cached per room;
  //   layoutCrowd() — knots of 1-4 spread by farthest-point sampling, leaning
  //                   to the walls and furnishings, centre and door lanes left
  //                   clear; a drill stands in ranks before its leader;
  //   floorSpot()   — one clear point, polygon-aware, never the bare centroid.
  // All three are pure functions of (room, inputs): no clock, no Math.random,
  // so a refresh decides exactly what the last read decided.

  /** The room's standing points (cached — walls and props never move). */
  private floor(shape: FloorShape): { cands: FloorCand[]; margin: number } {
    const key = `${shape.roomId}|${shape.margin.toFixed(3)}|${shape.y.toFixed(2)}|${shape.ring.length}`;
    const hit = this.floorCache.get(key);
    if (hit) return hit;
    const ring = shape.ring;
    let out: { cands: FloorCand[]; margin: number } = { cands: [], margin: shape.margin };
    if (ring.length >= 3) {
      let minX = Infinity;
      let minZ = Infinity;
      let maxX = -Infinity;
      let maxZ = -Infinity;
      for (const [x, z] of ring) {
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (z < minZ) minZ = z;
        if (z > maxZ) maxZ = z;
      }
      const area = (maxX - minX) * (maxZ - minZ);
      const step = Math.max(FLOOR_STEP, Math.sqrt(area / FLOOR_MAX_CANDS));
      // A cell too small for the full margin still has floor: relax it
      // rather than leave the room with nowhere to stand.
      const passes: [number, boolean][] = this.clearAt
        ? [[shape.margin, true], [shape.margin * 0.5, true], [0.12, true], [0.12, false]]
        : [[shape.margin, false], [shape.margin * 0.5, false], [0.12, false]];
      for (const [m, chk] of passes) {
        const cands: FloorCand[] = [];
        for (let x = minX + step / 2; x < maxX; x += step) {
          for (let z = minZ + step / 2; z < maxZ; z += step) {
            if (!pointInRing(x, z, ring)) continue;
            // A wild host's open-air room: never the sea, a cliff face or the
            // inside of the landmark (it stands in the room's square).
            if (this.ground && !this.ground.standable(shape.roomId, x, z)) continue;
            const w = nearestWall(x, z, ring);
            if (w.d < m) continue;
            if (this.insidePropXZ(x, shape.y, z)) continue;
            if (chk && this.clearAt && !this.clearAt(x, z, shape.y, shape.roomId)) continue;
            cands.push({ x, z, d: w.d, nx: w.nx, nz: w.nz });
          }
        }
        out = { cands, margin: m };
        if (cands.length) break;
      }
    }
    this.floorCache.set(key, out);
    return out;
  }

  /** A real standing point of this floor: in the polygon, off the wall, not
   *  in a furnishing. */
  private onFloor(shape: FloorShape, margin: number, x: number, z: number): boolean {
    return pointInRing(x, z, shape.ring)
      && (!this.ground || this.ground.standable(shape.roomId, x, z))
      && nearestWall(x, z, shape.ring).d >= margin
      && !this.insidePropXZ(x, shape.y, z)
      && (!this.clearAt || this.clearAt(x, z, shape.y, shape.roomId));
  }

  /**
   * One clear standing point on this floor, polygon-aware: `near` itself when
   * it is floor and clear, else the clear candidate nearest it (the room's
   * own floor centre when no `near`). Spacing relaxes to 80% before it gives
   * up; a truly full room takes the point FARTHEST from everyone — never the
   * centroid, which is precisely where the crowd already is.
   */
  floorSpot(
    shape: FloorShape,
    taken: Vector3[],
    minDist = BODY_GAP,
    near: { x: number; z: number } | null = null,
    seed = 0,
  ): Vector3 {
    const { cands, margin } = this.floor(shape);
    const gap2 = (x: number, z: number): number => {
      let g = Infinity;
      for (const t of taken) {
        const d2 = (t.x - x) * (t.x - x) + (t.z - z) * (t.z - z);
        if (d2 < g) g = d2;
      }
      return g;
    };
    if (near && this.onFloor(shape, margin, near.x, near.z) && gap2(near.x, near.z) >= minDist * minDist) {
      return new Vector3(near.x, shape.y, near.z);
    }
    if (!cands.length) {
      // A cell with no floor the grid can find (degenerate polygon): the old
      // spiral, bounded by nothing — still better than one fixed point.
      let sx = 0;
      let sz = 0;
      for (const [x, z] of shape.ring) { sx += x; sz += z; }
      const n = Math.max(1, shape.ring.length);
      return this.freeSpot(new Vector3(near?.x ?? sx / n, shape.y, near?.z ?? sz / n), taken, minDist,
                           (seed % 628) / 100);
    }
    let rx = near?.x;
    let rz = near?.z;
    if (rx === undefined || rz === undefined) {
      rx = 0;
      rz = 0;
      for (const c of cands) { rx += c.x; rz += c.z; }
      rx /= cands.length;
      rz /= cands.length;
    }
    for (const md of [minDist, minDist * 0.8]) {
      const md2 = md * md;
      let best: FloorCand | null = null;
      let bestD = Infinity;
      for (let i = 0; i < cands.length; i++) {
        const c = cands[i];
        if (gap2(c.x, c.z) < md2) continue;
        // The seed only breaks exact ties (grid points equidistant from
        // `near`), so two souls asking the same question still differ.
        const d = (c.x - rx) * (c.x - rx) + (c.z - rz) * (c.z - rz)
          + (hashStr(`${seed}|${i}`) % 1000) * 1e-7;
        if (d < bestD) { bestD = d; best = c; }
      }
      if (best) return new Vector3(best.x, shape.y, best.z);
    }
    let best = cands[0];
    let bestG = -1;
    for (const c of cands) {
      const g = gap2(c.x, c.z);
      if (g > bestG) { bestG = g; best = c; }
    }
    return new Vector3(best.x, shape.y, best.z);
  }

  /**
   * Where each soul of the open-floor crowd stands: knots of talk spread over
   * the room, a drill in ranks. Pure in (shape, groups, avoid, seed) and
   * memoised on them. `avoid` is where bodies ALREADY stand (the seated,
   * the workers, souls holding their ground) — never the player, whose feet
   * move every refresh; the caller checks the result against him.
   */
  layoutCrowd(shape: FloorShape, groups: CrowdGroup[], avoid: Pt[], seed: number): Map<string, CrowdPlace> {
    const memoKey = `${shape.roomId}|${shape.margin.toFixed(3)}|${seed}|`
      + groups.map((g) => `${g.kind}:${g.leader ?? ''}:${g.ids.join(',')}`).join(';')
      + '|' + avoid.map(([x, z]) => `${x.toFixed(2)},${z.toFixed(2)}`).join(';');
    const memo = this.layoutMemo.get(memoKey);
    if (memo) return memo;
    const out = new Map<string, CrowdPlace>();
    const { cands, margin } = this.floor(shape);
    if (cands.length && groups.length) this.layout(shape, cands, margin, groups, avoid, seed, out);
    if (this.layoutMemo.size >= 8) {
      const first = this.layoutMemo.keys().next().value;
      if (first !== undefined) this.layoutMemo.delete(first);
    }
    this.layoutMemo.set(memoKey, out);
    return out;
  }

  private layout(
    shape: FloorShape,
    cands: FloorCand[],
    margin: number,
    groups: CrowdGroup[],
    avoid: Pt[],
    seed: number,
    out: Map<string, CrowdPlace>,
  ): void {
    const feats: Pt[] = this.features.filter((f) => f.roomId === shape.roomId).map((f): Pt => [f.x, f.z]);
    // Every station's feet spot, held or not: a knot does not stand where a
    // soul would sit down or warm their hands.
    const stationPts: Pt[] = this.stations.filter((s) => s.roomId === shape.roomId)
      .map((s): Pt => [s.pos.x, s.pos.z]);
    /** Every point a new body must keep BODY_GAP from. */
    const bodies: Pt[] = avoid.map(([x, z]): Pt => [x, z]);
    const anchors: { x: number; z: number; r: number }[] = [];
    let maxD = 0;
    let fcx = 0;
    let fcz = 0;
    for (const c of cands) {
      if (c.d > maxD) maxD = c.d;
      fcx += c.x;
      fcz += c.z;
    }
    fcx /= cands.length;
    fcz /= cands.length;
    const minDistTo = (x: number, z: number, pts: Pt[]): number => {
      let g = Infinity;
      for (const [px, pz] of pts) {
        const d2 = (px - x) * (px - x) + (pz - z) * (pz - z);
        if (d2 < g) g = d2;
      }
      return Math.sqrt(g);
    };
    // Static per-candidate facts, once per layout.
    const featD = cands.map((c) => (feats.length ? minDistTo(c.x, c.z, feats) : 99));
    const doorD = cands.map((c) => (shape.doors.length ? minDistTo(c.x, c.z, shape.doors) : 99));
    // THE DOOR LANES: the walk from each doorway to the middle of the floor,
    // which is where an arrival (and the lord) heads. A knot standing in it
    // is a knot everyone walks through.
    const laneD = cands.map((c) => laneDist(c.x, c.z, shape.doors, fcx, fcz));
    const statD = cands.map((c) => (stationPts.length ? minDistTo(c.x, c.z, stationPts) : 99));
    const jitter = cands.map((_, i) => (hashStr(`${shape.roomId}|${seed}|${i}`) % 1000) * 1e-6);

    /** A free standing point: on the floor and clear of every body. */
    const clear = (x: number, z: number): boolean =>
      this.onFloor(shape, margin, x, z) && minDistTo(x, z, bodies) >= BODY_GAP;
    /** The clear candidate nearest (x, z) — a slot that fell in a wall or a
     *  prop, or on someone. Null in a full room. */
    const snap = (x: number, z: number): Pt | null => {
      let best: Pt | null = null;
      let bestD = Infinity;
      for (const c of cands) {
        if (minDistTo(c.x, c.z, bodies) < BODY_GAP) continue;
        const d = (c.x - x) * (c.x - x) + (c.z - z) * (c.z - z);
        if (d < bestD) { bestD = d; best = [c.x, c.z]; }
      }
      return best;
    };
    /** Last resort in a full room: the point farthest from everyone. */
    const emptiest = (): Pt => {
      let best: Pt = [cands[0].x, cands[0].z];
      let bestG = -1;
      for (const c of cands) {
        const g = minDistTo(c.x, c.z, bodies);
        if (g > bestG) { bestG = g; best = [c.x, c.z]; }
      }
      return best;
    };
    const settle = (want: Pt): Pt => (clear(want[0], want[1]) ? want : (snap(want[0], want[1]) ?? emptiest()));
    /** A solo turns to the furnishing nearest it (a tapestry, a window) when
     *  one is near and not under its nose, else to the room. */
    const soloFace = (x: number, z: number, nx: number, nz: number): number => {
      let fx = 0;
      let fz = 0;
      let fd = Infinity;
      for (const [px, pz] of feats) {
        const d = Math.hypot(px - x, pz - z);
        if (d >= 0.5 && d < fd) { fd = d; fx = px; fz = pz; }
      }
      if (fd < 3.5) return Math.atan2(fx - x, fz - z);
      if (Math.hypot(fcx - x, fcz - z) > 0.3) return Math.atan2(fcx - x, fcz - z);
      return Math.atan2(nx, nz);
    };

    // Drills first (they need the open floor), then the biggest knots.
    const order = groups
      .map((g, i) => ({ g, i }))
      .sort((a, b) => {
        const ra = a.g.kind === 'rows' ? 1 : 0;
        const rb = b.g.kind === 'rows' ? 1 : 0;
        return (rb - ra) || (b.g.ids.length - a.g.ids.length) || (a.i - b.i);
      })
      .map((x) => x.g);

    for (const g of order) {
      if (!g.ids.length) continue;
      if (g.kind === 'rows' && g.ids.length >= 3
          && this.layoutRows(shape, cands, g, bodies, anchors, clear, settle, laneD, out)) {
        continue;
      }
      // A rows group that found no room for its ranks falls back to knots.
      const knots = g.ids.length <= 4 ? [g.ids] : chunk(g.ids, 3);
      for (const ids of knots) {
        const n = ids.length;
        const R = KNOT_R[Math.min(n, KNOT_R.length - 1)];
        const needWall = margin + R * 0.85;
        let pick = -1;
        // Strict: off the walls by the knot's own size, out of the door lanes
        // and doorways, off the stations, a clear gap from every other knot.
        // Then step down a tier at a time: the lane goes first (a gallery is
        // ALL lane — its spine runs door to door), then the doorways and the
        // stations and the gap, then everything but the body spacing.
        for (let tier = 0; tier < 4 && pick < 0; tier++) {
          let bestS = -Infinity;
          for (let i = 0; i < cands.length; i++) {
            const c = cands[i];
            if (tier < 3 && c.d < needWall) continue;
            if (tier === 0 && laneD[i] < 0.5 + R) continue;
            if (tier < 2 && (doorD[i] < 1.5 + R || statD[i] < 0.6 + R)) continue;
            const bodyGap = minDistTo(c.x, c.z, bodies);
            if (bodyGap < (tier < 2 ? R + BODY_GAP : tier === 2 ? BODY_GAP : 0)) continue;
            let sep = 6;
            for (const a of anchors) {
              const s = Math.hypot(a.x - c.x, a.z - c.z) - a.r - R;
              if (s < sep) sep = s;
            }
            if (tier < 2 && sep < (tier === 0 ? 0.6 : 0.3)) continue;
            // Lean to the edges and the furnishings; the middle of the room
            // is for walking through.
            const span = Math.max(0.01, maxD - needWall);
            const depth = Math.min(1, Math.max(0, (c.d - needWall) / span));
            const edge = 1 - depth;
            const feat = Math.exp(-featD[i] / 2);
            const lane = laneD[i] < 0.5 + R ? 0.85 : 1;
            const w = (0.55 + 0.3 * edge + 0.15 * feat) * lane;
            const s = Math.min(sep, 6) * w + (tier === 3 ? bodyGap * 0.01 : 0) + jitter[i];
            if (s > bestS) { bestS = s; pick = i; }
          }
        }
        if (pick < 0) pick = 0;
        const c = cands[pick];
        anchors.push({ x: c.x, z: c.z, r: R + 0.4 });
        if (n === 1) {
          const [x, z] = settle([c.x, c.z]);
          bodies.push([x, z]);
          out.set(ids[0], {
            x, z, faceYaw: soloFace(x, z, c.nx, c.nz), ax: x, az: z, within: 2.5, facesAnchor: false,
          });
          continue;
        }
        // Members round the anchor with the GAP toward the nearest wall: a
        // pair stands side-on to it, a trio opens its circle to it.
        for (let k = 0; k < n; k++) {
          const phi = (k - (n - 1) / 2) * ((Math.PI * 2) / n);
          const dx = c.nx * Math.cos(phi) - c.nz * Math.sin(phi);
          const dz = c.nx * Math.sin(phi) + c.nz * Math.cos(phi);
          const [x, z] = settle([c.x + dx * R, c.z + dz * R]);
          bodies.push([x, z]);
          const face = Math.hypot(c.x - x, c.z - z) > 0.05 ? Math.atan2(c.x - x, c.z - z) : soloFace(x, z, c.nx, c.nz);
          out.set(ids[k], { x, z, faceYaw: face, ax: c.x, az: c.z, within: R + 0.3, facesAnchor: true });
        }
      }
    }
  }

  /**
   * A DRILL: the ranks in 1-3 rows along the room's long axis, all facing
   * their leader, who stands RANK_LEAD in front facing them. The block's
   * centre is the candidate that fits the most slots (then the most open,
   * then the leader farthest from a door — the gate is behind the ranks).
   * False when the yard cannot hold half of them: knots instead.
   */
  private layoutRows(
    shape: FloorShape,
    cands: FloorCand[],
    g: CrowdGroup,
    bodies: Pt[],
    anchors: { x: number; z: number; r: number }[],
    clear: (x: number, z: number) => boolean,
    settle: (want: Pt) => Pt,
    laneD: number[],
    out: Map<string, CrowdPlace>,
  ): boolean {
    const leader = g.leader && g.ids.includes(g.leader) ? g.leader : g.ids[0];
    const ranks = g.ids.filter((id) => id !== leader);
    const n = ranks.length;
    const rowsN = n <= 4 ? 1 : n <= 10 ? 2 : 3;
    const cols = Math.ceil(n / rowsN);
    let minX = Infinity;
    let minZ = Infinity;
    let maxX = -Infinity;
    let maxZ = -Infinity;
    for (const [x, z] of shape.ring) {
      if (x < minX) minX = x;
      if (x > maxX) maxX = x;
      if (z < minZ) minZ = z;
      if (z > maxZ) maxZ = z;
    }
    // Ranks run along the long axis; the leader stands across it.
    const L: Pt = maxX - minX >= maxZ - minZ ? [1, 0] : [0, 1];
    const P: Pt = [-L[1], L[0]];
    const slotsAt = (fx: number, fz: number, ux: number, uz: number): Pt[] => {
      const s: Pt[] = [];
      for (let r = 0; r < rowsN; r++) {
        const cnt = r < rowsN - 1 ? cols : n - cols * (rowsN - 1);
        for (let j = 0; j < cnt; j++) {
          const off = (j - (cnt - 1) / 2) * RANK_SX;
          s.push([fx - ux * r * RANK_SZ + L[0] * off, fz - uz * r * RANK_SZ + L[1] * off]);
        }
      }
      s.push([fx + ux * RANK_LEAD, fz + uz * RANK_LEAD]); // the leader, last
      return s;
    };
    const stride = Math.max(1, Math.floor(cands.length / 400));
    let best: { fx: number; fz: number; ux: number; uz: number } | null = null;
    let bestS = -Infinity;
    for (let i = 0; i < cands.length; i += stride) {
      const c = cands[i];
      for (const sgn of [1, -1]) {
        const ux = P[0] * sgn;
        const uz = P[1] * sgn;
        const slots = slotsAt(c.x, c.z, ux, uz);
        let fit = 0;
        for (const [x, z] of slots) if (clear(x, z)) fit++;
        // The leader at the head of the yard: on the side AWAY from the door,
        // so the gate is behind the ranks.
        const lead = slots[slots.length - 1];
        const back = slots[0];
        let leadDoor = 99;
        let backDoor = 99;
        for (const [dx, dz] of shape.doors) {
          leadDoor = Math.min(leadDoor, Math.hypot(dx - lead[0], dz - lead[1]));
          backDoor = Math.min(backDoor, Math.hypot(dx - back[0], dz - back[1]));
        }
        // Most slots that fit, then the open middle of the yard, a little off
        // the door lanes, the leader's side away from the gate.
        const s = fit * 10 + Math.min(c.d, 6) * 0.5 + Math.min(laneD[i], 3) * 0.3
          + (leadDoor > backDoor ? 0.4 : 0);
        if (s > bestS) { bestS = s; best = { fx: c.x, fz: c.z, ux, uz }; }
      }
    }
    if (!best || bestS < Math.ceil((n + 1) / 2) * 10) return false;
    const slots = slotsAt(best.fx, best.fz, best.ux, best.uz);
    const faceRanks = Math.atan2(best.ux, best.uz);
    const faceLeader = Math.atan2(-best.ux, -best.uz);
    const cx = best.fx - best.ux * ((rowsN - 1) * RANK_SZ) / 2 + best.ux * RANK_LEAD / 2;
    const cz = best.fz - best.uz * ((rowsN - 1) * RANK_SZ) / 2 + best.uz * RANK_LEAD / 2;
    const ids = [...ranks, leader];
    ids.forEach((id, k) => {
      const [x, z] = settle(slots[k]);
      bodies.push([x, z]);
      out.set(id, {
        x, z, faceYaw: id === leader ? faceLeader : faceRanks, ax: x, az: z, within: 0, facesAnchor: false,
      });
    });
    anchors.push({ x: cx, z: cz, r: Math.max(cols * RANK_SX, rowsN * RANK_SZ + RANK_LEAD) / 2 + 0.6 });
    return true;
  }

  /** Is this floor point inside (or hugging) a furnishing's footprint, on its
   *  own floor? Judged in the drawn-yaw frame, 25cm of body clearance. */
  private insideProp(p: Vector3, margin = 0.25): boolean {
    return this.insidePropXZ(p.x, p.y, p.z, margin);
  }

  private insidePropXZ(px: number, py: number, pz: number, margin = 0.30, excludeAssetId?: string): boolean {
    for (const b of this.blocks) {
      if (excludeAssetId && b.assetId === excludeAssetId) continue;
      if (!b.terrain && Math.abs(py - (b.floorY + 1.05)) > 1.8) continue;
      const dx = px - b.x;
      const dz = pz - b.z;
      const lx = dx * b.c - dz * b.s;
      const lz = dx * b.s + dz * b.c;
      if (b.radius !== undefined) {
        if (Math.hypot(lx - b.cx, lz - b.cz) < b.radius + margin) return true;
        continue;
      }
      if (Math.abs(lx - b.cx) < b.hw + margin && Math.abs(lz - b.cz) < b.hl + margin) {
        return true;
      }
    }
    return false;
  }
}
