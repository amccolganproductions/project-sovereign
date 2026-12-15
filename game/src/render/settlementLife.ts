import {
  BoundingInfo,
  Color3,
  DynamicTexture,
  Engine,
  Matrix,
  Mesh,
  MeshBuilder,
  type Scene,
  StandardMaterial,
  Vector3,
  VertexBuffer,
  VertexData,
} from '@babylonjs/core';
import type { LayoutBuilding, SettlementLayout } from '../net/BackendAPI';
import { settings } from '../core/settings';
import { bedtime, rising, sunTimes } from '../core/sun';
import { worldDateKey, worldMinute } from '../core/timeBus';
import { buildChains, chaikin, junctionStops } from '../world/roads';
import { atmosphereOf } from './atmosphere';
import { terrainSegments } from './castleMoat';
import { rawImageProcessing } from './palette';
import type { Hearth } from './settlementBuildings';
import { type DoorApron, type PermStocksCtrl, inDoorApron } from './settlementDressing';
import type { GroundField } from './settlementGround';
import { settlementKit } from './settlementKit';
import { settlementRoads } from './settlementLand';
import { createBarrel, createCart, createProduce } from './settlementProps';
import * as P from './settlementLifeProps';
import { effectiveWeather, pickWeather } from './weather';

/**
 * THE TOWN'S LIFE — the signs that people live and work here.
 *
 * The user, 2026-09-25: "I basically want you to improve the feel of them. I
 * want them to feel more lived in, basically, so I think it's a little
 * beyond just vegetation and fences." Trees, hedges, gardens, fences and the
 * night lights are other modules' (settlementDressing, the plots and the
 * town lights); this one is USE:
 *
 *  1. SMOKE. Every inhabited house keeps a fire. Most houses of 1066 had no
 *     chimney — the smoke found its way out through a louvre in the ridge or
 *     simply through the thatch — so a house with a chimney (settlementBuildings
 *     models them) sends up a plume, and a house without one breathes a thin
 *     haze along its ridge. A forge, a bakehouse, a charcoal burner's clamp
 *     and a potter's kiln on a firing day send up a heavier, sootier plume
 *     while they work. The wind is one wind per town per day. Thicker in the
 *     morning and the evening and in winter, thinner at a summer noon, faint
 *     or none at night; not every house every hour — each household's fire
 *     is its own roll per hour and a half.
 *  2. TRADE YARDS by the lot's trade: the smith's anvil and quench tub before
 *     his door, the tanner's pits and a hide on its frame, the dyer's vats and
 *     cloth on the tenters, the potter's kiln and his pots, the carpenter's
 *     timber and sawing trestles, the woodcutter's logs and block, the
 *     cooper's and the brewer's barrels, the baker's faggots, the mason's
 *     blocks, the charcoal burner's clamp, and at an alehouse the ALE-STAKE —
 *     a pole over the door with a bush of greenery on it, the period's sign
 *     that there was ale to be had — with a bench and a hitching rail. Now and
 *     then a thatched house is being mended: a ladder at its eaves, reed
 *     bundles stood by.
 *  3. WEAR. Mud at every doorstep; desire paths trodden across the grass
 *     between the doors and the places everyone goes (the well, the market,
 *     the church, the alehouse); cart ruts down the main street, and water
 *     standing in them on a wet day.
 *  4. ANIMALS. Hens and geese about the doors, a pig rooting, a dog lying by
 *     a door, a horse tethered at the inn, sheep and a cow on a village's
 *     green, sheep in a shepherd's fold. Few at night: they are penned.
 *  5. THE COMMON PLACES. A trough and a bucket at every wellhouse, an open
 *     well on a village green or by a town's market, the market cross, a
 *     bench by the church door; on the town's MARKET DAY (its weekday is a
 *     roll of the town's id) sacks, baskets, crates and carts about the stalls
 *     and a fold of sheep brought in to sell.
 *
 * COST. The yards and the common places are BAKED into one merged mesh (one
 * draw, one per shadow cascade), the market day into a second, the animals
 * into a third posed on the CPU each frame (a few thousand vertices), the
 * smoke is one thin-instanced layer of camera-facing puffs, and the ruts and
 * the puddles are one draped decal mesh each: six draws in the main pass,
 * nine more in the shadow cascades on medium. Everything is a hash of the
 * layout and the date — never Math.random — so a town looks the same on
 * every visit on the same day.
 *
 * PLACEMENT LAWS — the dressing's (settlementDressing.ts), and for the same
 * reasons: never on a road (the street life walks the lanes), never before a
 * door, never inside a footprint, never on another prop (the dressing's own
 * props are read back from their instances into this module's occupancy
 * grid, so a yard cannot stand in a woodpile), never pickable.
 *
 * Castle grounds get NONE of it: the castles' look is under the user's A/B
 * rule (a look change ships only after he has seen before/after pairs).
 */

export interface LifeInput {
  scene: Scene;
  layout: SettlementLayout;
  doors: Record<string, [number, number]>;
  groundAt: (x: number, z: number) => number;
  field: GroundField;
  extentX: number;
  extentZ: number;
  rural: boolean;
  isCastle: boolean;
  hasCoast: boolean;
  /** The settlement's id: the day's wind and market day are seeded by it. */
  placeKey: string;
  /** The county whose sky this town shows (the server's weather via the client store). */
  county: string | null;
  /** Every roof the buildings raised: its chimney's mouth, or its ridge
   *  (settlementBuildings.StructureOutput.hearths). */
  hearths: readonly Hearth[];
  /** The shadow lists the tier hands installSunShadows after this runs (the
   *  dressing's output): the life's solid meshes join them. */
  shadows: { casters: Mesh[]; receivers: Mesh[] };
  /** (PLAN_CT2 T5b) In the river or a stream (its channel and the bank's lip): nothing of the town's life stands there. */
  wet?: (x: number, z: number) => boolean;
  /** (PLAN_CT2 D1) Every door as drawn: no yard's kit stands in the apron before it (settlementDressing.inDoorApron). */
  aprons?: readonly DoorApron[];
}

export interface LifeOutput {
  counts: Record<string, number>;
  /** Whether this layer stood something within `r` of (x, z): the market
   *  cross, a well, a trade yard's props, the market day's carts and fold
   *  (its 1 m occupancy grid). The street life steps its people off these
   *  (WP-M). Absent on castle grounds. */
  occupied?: (x: number, z: number, r: number) => boolean;
  /** Every bench this layer stood (on-foot P2.2a.2, S3.8): its key (the lot's index and the
   *  door side it stands on: `b<lot>_l` / `b<lot>_r`, the server's `[a-z0-9_]`), where it stands
   *  and its drawn yaw (place()'s convention: local +z, the way a sitter faces, out from the
   *  wall). The street POSTs them once per load (the furniture route mints AssetPoints) and seats
   *  bodies on them. Absent on castle grounds. */
  benches?: { key: string; x: number; z: number; yaw: number }[];
  /** Placed market cross position (world), for pickable Market Cross & Notice Board. */
  crossAt?: { x: number; z: number; yaw: number } | null;
  /** Placed permanent empty stocks beside the market cross or village green (OI-884). */
  permStocksAt?: { x: number; z: number; yaw: number } | null;
  /** Suppress or restore the permanent empty stocks (e.g. when an active JusticeProp stands there). */
  setPermStocksSuppressed?: (suppressed: boolean) => void;
  /** Placed open town/village well positions (world), for pickable Town Wells. */
  wellsAt?: { x: number; z: number }[];
  /** Sync fair-day market goods/sheep open window from server `market_hours`. */
  setMarketHours?: (h: { open_min: number; close_min: number; is_fair?: boolean; is_market_day?: boolean } | null) => void;
}

type RGB = P.RGB;
const DEG = Math.PI / 180;
const TAU = Math.PI * 2;

/** The dressing's hash, so a lot rolls the same kind of numbers here. */
function hh(a: number, b: number, c = 0): number {
  const n = Math.sin(a * 12.9898 + b * 78.233 + c * 37.719) * 43758.5453;
  return n - Math.floor(n);
}
/** A string's FNV-1a hash to 0..1. */
function sh01(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0) / 4294967296;
}
const smooth = (a: number, b: number, x: number): number => {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return t * t * (3 - 2 * t);
};
const pick = <T>(list: readonly T[], roll: number): T => list[Math.min(list.length - 1, Math.floor(roll * list.length))];
const angDiff = (a: number, b: number): number => Math.atan2(Math.sin(b - a), Math.cos(b - a));

/** zlib's crc32 of a string's UTF-8 bytes (Python's zlib.crc32), unsigned. */
let CRC_TABLE: Uint32Array | null = null;
function crc32(s: string): number {
  if (!CRC_TABLE) {
    CRC_TABLE = new Uint32Array(256);
    for (let n = 0; n < 256; n++) {
      let c = n;
      for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
      CRC_TABLE[n] = c >>> 0;
    }
  }
  let crc = 0xffffffff;
  for (const b of new TextEncoder().encode(s)) crc = CRC_TABLE[(crc ^ b) & 0xff] ^ (crc >>> 8);
  return (crc ^ 0xffffffff) >>> 0;
}

/** The weekday (0 Sunday) a place keeps its market on — the SERVER'S oracle,
 *  mirrored (MIRROR: backend/db/schedule_model._is_market_day, the day the
 *  schedule sends the parish to the square and street_crowd raises the
 *  street's budget): `toordinal() % 7` is JS's getUTCDay. Until WP-M the
 *  client rolled its own weekday from an FNV hash of the id, so the goods
 *  and the carts came out on one day and the crowd on another. */
export function marketWeekdayOf(placeKey: string): number {
  return Math.floor(((crc32(`mkt|${placeKey}`) % 100000) / 100000) * 7);
}

/** Days since 1 Jan 1 (proleptic), and the weekday (0 Sunday), from a
 *  canonical 'YYYY-MM-DD' key; null for a key that is not one. */
function dayOf(dk: string | null): { index: number; weekday: number; month: number } | null {
  const m = dk ? /^(\d{4})-(\d{2})-(\d{2})$/.exec(dk) : null;
  if (!m) return null;
  const d = new Date(0);
  d.setUTCFullYear(+m[1], +m[2] - 1, +m[3]);
  const index = Math.floor(d.getTime() / 86400000);
  return { index, weekday: d.getUTCDay(), month: +m[2] };
}

// ---------------------------------------------------------------------------
// What a lot is, by its name
// ---------------------------------------------------------------------------

type Trade =
  | 'smith' | 'tanner' | 'dyer' | 'potter' | 'carpenter' | 'woodcutter' | 'cooper' | 'brewer' | 'baker'
  | 'ale' | 'stable' | 'mason' | 'charcoal' | 'shepherd' | 'wellhouse' | 'farm' | 'house' | 'none';

// MIRROR: backend/db/schedule_model.py _YARD_TRADE_RE (the yard trades whose folk work at their door, P2.1d)
function tradeOf(slot: LayoutBuilding): Trade {
  const n = slot.name;
  if (/smith|forge|armou?r/i.test(n)) return 'smith';
  if (/tann/i.test(n)) return 'tanner';
  if (/weav|dye|fuller/i.test(n)) return 'dyer';
  if (/potter|glass/i.test(n)) return 'potter';
  if (/carpent|wright|joiner/i.test(n)) return 'carpenter';
  if (/woodcutter/i.test(n)) return 'woodcutter';
  if (/cooper/i.test(n)) return 'cooper';
  if (/brew|distill/i.test(n)) return 'brewer';
  if (/bake/i.test(n)) return 'baker';
  if (/tavern|\binn\b|alehouse/i.test(n)) return 'ale';
  if (/stable/i.test(n)) return 'stable';
  if (/mason|stonecutter|quarry/i.test(n)) return 'mason';
  if (/charcoal/i.test(n)) return 'charcoal';
  if (/shepherd/i.test(n)) return 'shepherd';
  if (/wellhouse|well\b/i.test(n)) return 'wellhouse';
  if (/farm/i.test(n)) return 'farm';
  if (slot.district === 'Temple' || /church|chapel|cathedral|abbey|shrine|monaster|priory/i.test(n)) return 'none';
  if (/market|granary|storehouse|warehouse|mill|apiary|barn|byre|kennel|shed|gaol|prison|watchtower|pier|dock|boathouse|salt pan/i.test(n)) return 'none';
  return 'house';
}

/** Whose fire burns when (see fireTarget). */
type Sched = 'house' | 'smith' | 'baker' | 'brewer' | 'always' | 'kiln' | 'none';

function schedOf(t: Trade): Sched {
  switch (t) {
    case 'smith': return 'smith';
    case 'baker': return 'baker';
    case 'brewer': return 'brewer';
    case 'charcoal': return 'always';
    case 'potter': return 'kiln';
    case 'none':
    case 'wellhouse':
    case 'stable':
      return 'none';
    default:
      return 'house';
  }
}

// ---------------------------------------------------------------------------

export function buildSettlementLife(inp: LifeInput): LifeOutput {
  const counts: Record<string, number> = {};
  if (inp.isCastle) return { counts };
  const t0 = performance.now();
  const { scene, layout, field, groundAt } = inp;
  const EX = inp.extentX;
  const EZ = inp.extentZ;
  const seed = (layout.seed | 0) % 100000;
  const rural = inp.rural;

  // --- the ground's own surface --------------------------------------------
  // The terrain mesh is a grid of `terrainSegments` quads split on one
  // diagonal (world/Heightfield buildTerrainMesh), its vertices sampled from
  // the heightfield. Between vertices the drawn ground is those flat
  // triangles, not the heightfield's bilinear — on a town's 4 m grid the two
  // part by several centimetres on a slope, which is a hen's feet in the
  // earth or a rut floating over it. Decals and animals stand on THIS.
  const segs = terrainSegments(layout);
  const cellX = EX / segs;
  const cellZ = EZ / segs;
  const surfaceAt = (x: number, z: number): number => {
    const gx = Math.min(segs - 1e-6, Math.max(0, x / cellX));
    const gz = Math.min(segs - 1e-6, Math.max(0, z / cellZ));
    const i = Math.floor(gx);
    const j = Math.floor(gz);
    const fx = gx - i;
    const fz = gz - j;
    const hb = groundAt((i + 1) * cellX, j * cellZ);
    const hc = groundAt(i * cellX, (j + 1) * cellZ);
    if (fx + fz <= 1) {
      const ha = groundAt(i * cellX, j * cellZ);
      return ha + (hb - ha) * fx + (hc - ha) * fz;
    }
    const hd = groundAt((i + 1) * cellX, (j + 1) * cellZ);
    return hd + (hc - hd) * (1 - fx) + (hb - hd) * (1 - fz);
  };
  /** The lowest drawn ground under an item of radius r, a little buried. */
  const baseY = (x: number, z: number, r: number): number => {
    let y = surfaceAt(x, z);
    if (r > 0.3) y = Math.min(y, surfaceAt(x + r, z), surfaceAt(x - r, z), surfaceAt(x, z + r), surfaceAt(x, z - r));
    return y - 0.04;
  };

  // --- occupancy -------------------------------------------------------------
  // One-metre cells, seeded with every prop the dressing already stood (read
  // back from the instances, so the two modules cannot disagree about where
  // a woodpile is). Anything whose foot is over head height (a crown, a
  // lantern on its bracket) does not occupy the ground.
  const OW = Math.ceil(EX);
  const OH = Math.ceil(EZ);
  const occ = new Uint8Array(OW * OH);
  let permStocksAt: { x: number; z: number; yaw: number } | null = null;
  let permStocksSuppressed = false;
  const occupied = (x: number, z: number, r: number): boolean => {
    if (permStocksAt && !permStocksSuppressed && Math.hypot(x - permStocksAt.x, z - permStocksAt.z) < 0.9 + r) return true;
    const c0 = Math.max(0, Math.floor(x - r));
    const c1 = Math.min(OW - 1, Math.floor(x + r));
    const r0 = Math.max(0, Math.floor(z - r));
    const r1 = Math.min(OH - 1, Math.floor(z + r));
    for (let rr = r0; rr <= r1; rr++) for (let cc = c0; cc <= c1; cc++) if (occ[rr * OW + cc]) return true;
    return false;
  };
  const occupy = (x: number, z: number, r: number): void => {
    const c0 = Math.max(0, Math.floor(x - r));
    const c1 = Math.min(OW - 1, Math.floor(x + r));
    const r0 = Math.max(0, Math.floor(z - r));
    const r1 = Math.min(OH - 1, Math.floor(z + r));
    for (let rr = r0; rr <= r1; rr++) for (let cc = c0; cc <= c1; cc++) occ[rr * OW + cc] = 1;
  };
  {
    let stamped = 0;
    for (const m of scene.meshes) {
      if (!(m instanceof Mesh) || !/^(dress|plot|plots|garden|townlight|tl):/i.test(m.name)) continue;
      if (m.layerMask === 0x10000000 || !m.isEnabled() || m.thinInstanceCount <= 0) continue;
      const vp = m.getVerticesData(VertexBuffer.PositionKind);
      if (!vp) continue;
      let lx0 = Infinity, ly0 = Infinity, lz0 = Infinity, lx1 = -Infinity, ly1 = -Infinity, lz1 = -Infinity;
      for (let i = 0; i < vp.length; i += 3) {
        lx0 = Math.min(lx0, vp[i]); lx1 = Math.max(lx1, vp[i]);
        ly0 = Math.min(ly0, vp[i + 1]); ly1 = Math.max(ly1, vp[i + 1]);
        lz0 = Math.min(lz0, vp[i + 2]); lz1 = Math.max(lz1, vp[i + 2]);
      }
      const corners = [[lx0, ly0, lz0], [lx1, ly0, lz0], [lx0, ly0, lz1], [lx1, ly0, lz1], [lx0, ly1, lz0], [lx1, ly1, lz0], [lx0, ly1, lz1], [lx1, ly1, lz1]];
      for (const w of m.thinInstanceGetWorldMatrices()) {
        const e = w.m;
        let x0 = Infinity, y0 = Infinity, z0 = Infinity, x1 = -Infinity, z1 = -Infinity;
        for (const [cx, cy, cz] of corners) {
          const wx = cx * e[0] + cy * e[4] + cz * e[8] + e[12];
          const wy = cx * e[1] + cy * e[5] + cz * e[9] + e[13];
          const wz = cx * e[2] + cy * e[6] + cz * e[10] + e[14];
          x0 = Math.min(x0, wx); x1 = Math.max(x1, wx);
          z0 = Math.min(z0, wz); z1 = Math.max(z1, wz);
          y0 = Math.min(y0, wy);
        }
        if (!(x1 - x0 < 30 && z1 - z0 < 30)) continue;
        const cxm = (x0 + x1) / 2;
        const czm = (z0 + z1) / 2;
        if (y0 > groundAt(cxm, czm) + 1.4) continue;
        const c0 = Math.max(0, Math.floor(x0 - 0.2));
        const c1 = Math.min(OW - 1, Math.floor(x1 + 0.2));
        const r0 = Math.max(0, Math.floor(z0 - 0.2));
        const r1 = Math.min(OH - 1, Math.floor(z1 + 0.2));
        for (let rr = r0; rr <= r1; rr++) for (let cc = c0; cc <= c1; cc++) occ[rr * OW + cc] = 1;
        stamped++;
      }
    }
    counts.occupants = stamped;
  }

  // --- doors -------------------------------------------------------------------
  const DOOR_CELL = 8;
  const doorGrid = new Map<string, [number, number][]>();
  for (const d of Object.values(inp.doors)) {
    const k = `${Math.floor(d[0] / DOOR_CELL)}:${Math.floor(d[1] / DOOR_CELL)}`;
    const list = doorGrid.get(k) ?? [];
    list.push(d);
    doorGrid.set(k, list);
  }
  const nearDoor = (x: number, z: number, r: number): boolean => {
    const cx = Math.floor(x / DOOR_CELL);
    const cz = Math.floor(z / DOOR_CELL);
    const span = Math.ceil(r / DOOR_CELL);
    for (let i = -span; i <= span; i++) {
      for (let j = -span; j <= span; j++) {
        for (const d of doorGrid.get(`${cx + i}:${cz + j}`) ?? []) {
          if (Math.hypot(d[0] - x, d[1] - z) < r) return true;
        }
      }
    }
    return false;
  };

  interface ClearOpts {
    road?: number;
    foot?: number;
    door?: number;
    ignoreOcc?: boolean;
  }
  const clear = (x: number, z: number, r: number, o: ClearOpts = {}): boolean => {
    if (x < r + 2 || z < r + 2 || x > EX - r - 2 || z > EZ - r - 2) return false;
    if (field.roadAt(x, z) < r + (o.road ?? 1.0)) return false;
    if (field.footAt(x, z) < r + (o.foot ?? 0.3)) return false;
    if (nearDoor(x, z, r + (o.door ?? 1.8))) return false;
    if (inp.aprons && inDoorApron(inp.aprons, x, z, r)) return false;
    if (inp.hasCoast && groundAt(x, z) < 1.5) return false;
    if (inp.wet?.(x, z)) return false;
    if (!o.ignoreOcc && occupied(x, z, r)) return false;
    return true;
  };

  // --- lots (settlementDressing's frame arithmetic) -------------------------
  interface Lot {
    slot: LayoutBuilding;
    idx: number;
    c: number;
    s: number;
    W: number;
    L: number;
    door: [number, number] | null;
    /** Door face: 0 +x, 1 -x, 2 +z, 3 -z (frame-local). */
    doorFace: number;
    trade: Trade;
  }
  const at = (lot: Lot, lx: number, lz: number): [number, number] => [
    lot.slot.x + lx * lot.c + lz * lot.s,
    lot.slot.z - lx * lot.s + lz * lot.c,
  ];
  const FACE_N: [number, number][] = [[1, 0], [-1, 0], [0, 1], [0, -1]];
  const halfAcross = (lot: Lot, f: number) => (f < 2 ? lot.W / 2 : lot.L / 2);
  const halfAlong = (lot: Lot, f: number) => (f < 2 ? lot.L / 2 : lot.W / 2);
  const facePt = (lot: Lot, f: number, along: number, out: number): [number, number] => {
    const [nx, nz] = FACE_N[f];
    const off = halfAcross(lot, f) + out;
    return f < 2 ? at(lot, nx * off, along) : at(lot, along, nz * off);
  };
  /** World unit normal out of face f, and the unit along it. */
  const faceAxes = (lot: Lot, f: number): { nx: number; nz: number; ux: number; uz: number } => {
    const [fnx, fnz] = FACE_N[f];
    const nx = fnx * lot.c + fnz * lot.s;
    const nz = -fnx * lot.s + fnz * lot.c;
    // along: local z for faces 0/1, local x for 2/3
    const ux = f < 2 ? lot.s : lot.c;
    const uz = f < 2 ? lot.c : -lot.s;
    return { nx, nz, ux, uz };
  };
  /** The yaw (place() convention) that turns local +z to point along (nx, nz)
   *  and local +x along the face. */
  const yawFacing = (nx: number, nz: number): number => Math.atan2(nx, nz);

  const lots: Lot[] = [];
  layout.buildings.forEach((slot, idx) => {
    if (slot.shape !== 'rect' && slot.shape !== 'cross') return;
    const yaw = -slot.angle * DEG;
    const c = Math.cos(yaw);
    const s = Math.sin(yaw);
    const door = inp.doors[slot.structure_id || `lot:${idx}`] ?? inp.doors[`lot:${idx}`] ?? null;
    const W = slot.w * 0.94;
    const L = slot.l * 0.94;
    let doorFace = 3;
    if (door) {
      const dx = door[0] - slot.x;
      const dz = door[1] - slot.z;
      const lx = dx * c - dz * s;
      const lz = dx * s + dz * c;
      doorFace = Math.abs(lx) / (W / 2) > Math.abs(lz) / (L / 2) ? (lx > 0 ? 0 : 1) : lz > 0 ? 2 : 3;
    }
    lots.push({ slot, idx, c, s, W, L, door, doorFace, trade: tradeOf(slot) });
  });
  const lotByIdx = new Map(lots.map((l) => [l.idx, l]));
  const market = layout.buildings.find((b) => /market/i.test(b.name) && b.shape === 'rect') ?? null;
  const mx = lots.reduce((a, l) => a + l.slot.x, 0) / Math.max(1, lots.length);
  const mz = lots.reduce((a, l) => a + l.slot.z, 0) / Math.max(1, lots.length);

  // --- the bakers: one for the yards, one for the market day --------------
  const yards = new P.Baker();
  const fair = new P.Baker();
  // Dressing props reused as templates (their meshes read back, then gone).
  const tpl = {
    barrel: P.geoOfMesh(createBarrel(scene, 'life:tpl:barrel')),
    cart: P.geoOfMesh(createCart(scene, 'life:tpl:cart')),
    heap: P.geoOfMesh(createProduce(scene, 'life:tpl:heap')),
    anvil: P.anvilGeo(),
    bucket: P.bucketGeo(),
    bench: P.benchGeo(1.7),
    grind: P.grindstoneGeo(),
    wheel: P.wheelGeo(),
    well: P.wellGeo(),
    cross: P.marketCrossGeo(),
    kiln: P.kilnGeo(),
    chop: P.chopBlockGeo(),
    crate: P.crateGeo(),
  };
  const put = (b: P.Baker, g: P.Geo, x: number, z: number, yaw: number, s = 1, tint?: RGB, r = 0.4, y?: number): void => {
    b.add(g, P.place(x, y ?? baseY(x, z, r), z, yaw, s), tint);
  };

  /**
   * A clear spot for a kit of radius R by a lot, and its frame: faces tried
   * in `faces` order, along each outward from `prefer` (metres along the
   * face from its middle), `out` metres off the wall. The door's own stretch
   * of wall is skipped (`doorGap` either side of it, plus R).
   */
  interface Spot {
    x: number;
    z: number;
    f: number;
    nx: number;
    nz: number;
    ux: number;
    uz: number;
    along: number;
  }
  const spotBy = (lot: Lot, faces: number[], out: number, R: number, o: ClearOpts = {}, doorGap = 2.2, prefer = 0): Spot | null => {
    for (const f of faces) {
      const half = halfAlong(lot, f);
      const lim = half + 0.3;
      let doorAlong: number | null = null;
      if (lot.door && f === lot.doorFace) {
        const dx = lot.door[0] - lot.slot.x;
        const dz = lot.door[1] - lot.slot.z;
        const lx = dx * lot.c - dz * lot.s;
        const lz = dx * lot.s + dz * lot.c;
        doorAlong = f < 2 ? lz : lx;
      }
      const cands: number[] = [];
      for (let a = 0; a <= lim; a += 0.7) {
        cands.push(prefer + a);
        if (a > 0) cands.push(prefer - a);
      }
      for (const along of cands) {
        if (Math.abs(along) > lim) continue;
        if (doorAlong !== null && Math.abs(along - doorAlong) < doorGap + R) continue;
        const [x, z] = facePt(lot, f, along, out);
        if (!clear(x, z, R, o)) continue;
        return { x, z, f, along, ...faceAxes(lot, f) };
      }
    }
    return null;
  };
  /** A point in a spot's frame: `u` along the wall, `v` out from it. */
  const inSpot = (sp: Spot, u: number, v: number): [number, number] => [sp.x + sp.ux * u + sp.nx * v, sp.z + sp.uz * u + sp.nz * v];
  /** The point on the lot's WALL under its door: the payload's door stands
   *  on the lot's edge, a little proud of the body (0.94 of the lot). */
  const doorWall = (lot: Lot): [number, number] => {
    const dx = lot.door![0] - lot.slot.x;
    const dz = lot.door![1] - lot.slot.z;
    const lx = dx * lot.c - dz * lot.s;
    const lz = dx * lot.s + dz * lot.c;
    return facePt(lot, lot.doorFace, lot.doorFace < 2 ? lz : lx, 0);
  };
  const sidesOf = (lot: Lot): number[] => (lot.doorFace < 2 ? [2, 3] : [0, 1]);
  const backOf = (lot: Lot): number => lot.doorFace ^ 1;

  // --- WEAR ------------------------------------------------------------------
  // Written into the ground field before it is packed (the tier calls this
  // between the dressing and packLandField): the ground shader turns wear
  // into trodden grass and then bare earth, broken by its own noise.
  const wearLine = (ax: number, az: number, bx: number, bz: number, half: number, amount: number, feather: number): void => {
    const t = field.texel;
    const dx = bx - ax;
    const dz = bz - az;
    const len2 = dx * dx + dz * dz;
    const reach = half + feather;
    const c0 = Math.max(0, Math.floor((Math.min(ax, bx) - reach) / t));
    const c1 = Math.min(field.W - 1, Math.floor((Math.max(ax, bx) + reach) / t));
    const r0 = Math.max(0, Math.floor((Math.min(az, bz) - reach) / t));
    const r1 = Math.min(field.H - 1, Math.floor((Math.max(az, bz) + reach) / t));
    for (let r = r0; r <= r1; r++) {
      const pz = (r + 0.5) * t;
      for (let c = c0; c <= c1; c++) {
        const px = (c + 0.5) * t;
        let s = len2 > 1e-9 ? ((px - ax) * dx + (pz - az) * dz) / len2 : 0;
        s = s < 0 ? 0 : s > 1 ? 1 : s;
        const d = Math.hypot(px - (ax + dx * s), pz - (az + dz * s)) - half;
        const w = amount * (1 - smooth(0, feather, d));
        const i = r * field.W + c;
        if (w > field.wear[i]) field.wear[i] = w;
      }
    }
  };
  let wornDoors = 0;
  for (const lot of lots) {
    if (!lot.door || /market/i.test(lot.slot.name)) continue;
    const { nx, nz } = faceAxes(lot, lot.doorFace);
    // the doorstep, and a muddy apron where the feet turn toward the lane
    field.wearDisc({ x: lot.door[0] + nx * 0.7, z: lot.door[1] + nz * 0.7, r: 0.75 }, 0.9, 1.1);
    field.wearDisc({ x: lot.door[0] + nx * 1.9, z: lot.door[1] + nz * 1.9, r: 1.0 }, 0.62, 1.6);
    wornDoors++;
  }
  counts.doorsteps = wornDoors;

  /** A desire path: a trodden line across the grass, bowed a little so it is
   *  not ruled, skipped where it would cross a wall or a prop or merely run
   *  along a lane that is already there. */
  let paths = 0;
  const desirePath = (ax: number, az: number, bx: number, bz: number, k: number): boolean => {
    const len = Math.hypot(bx - ax, bz - az);
    if (len < 6) return false;
    const bow = (hh(k, 3) - 0.5) * Math.min(6, len * 0.15);
    const nx = -(bz - az) / len;
    const nz = (bx - ax) / len;
    const pts: [number, number][] = [];
    const n = Math.max(4, Math.ceil(len / 3));
    for (let i = 0; i <= n; i++) {
      const t = i / n;
      const b = Math.sin(t * Math.PI) * bow;
      pts.push([ax + (bx - ax) * t + nx * b, az + (bz - az) * t + nz * b]);
    }
    let onRoad = 0;
    let samples = 0;
    for (let i = 0; i < pts.length - 1; i++) {
      for (let s = 0; s < 1; s += 0.34) {
        const x = pts[i][0] + (pts[i + 1][0] - pts[i][0]) * s;
        const z = pts[i][1] + (pts[i + 1][1] - pts[i][1]) * s;
        const tEnd = (i + s) / (pts.length - 1);
        samples++;
        if (field.roadAt(x, z) < 0.8) onRoad++;
        // the ends are at doors (inside the wall's reach): only the middle
        // must keep off walls and props
        if (tEnd > 0.12 && tEnd < 0.88) {
          if (field.footAt(x, z) < 0.6) return false;
          if (occupied(x, z, 0.2)) return false;
        }
      }
    }
    if (onRoad / Math.max(1, samples) > 0.55) return false;
    for (let i = 0; i < pts.length - 1; i++) wearLine(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], 0.36, 0.68, 0.8);
    paths++;
    return true;
  };
  const doorOut = (lot: Lot, d = 1.2): [number, number] | null => {
    if (!lot.door) return null;
    const { nx, nz } = faceAxes(lot, lot.doorFace);
    return [lot.door[0] + nx * d, lot.door[1] + nz * d];
  };

  // --- the common places --------------------------------------------------------
  /** Where everyone goes: [x, z, how many doors to draw a path from]. */
  const attractors: { x: number; z: number; n: number; reach: number; k: number }[] = [];
  let wells = 0;
  let troughs = 0;
  let benches = 0;
  /** The benches as stood (LifeOutput.benches): the street makes them furniture. */
  const benchesPlaced: { key: string; x: number; z: number; yaw: number }[] = [];
  let crossAt: { x: number; z: number; yaw: number } | null = null;
  const wellsAt: { x: number; z: number }[] = [];
  // A trough and a bucket at every wellhouse door, the ground about it wet
  // and trodden.
  for (const lot of lots) {
    if (lot.trade !== 'wellhouse' || !lot.door) continue;
    const sp = spotBy(lot, [lot.doorFace, ...sidesOf(lot)], 0.75, 0.5, { road: 0.5, foot: 0.1, door: 0.9 }, 1.3);
    if (sp) {
      const [tx, tz] = inSpot(sp, 0, 0.1);
      put(yards, P.troughGeo(1.8, true), tx, tz, yawFacing(sp.nx, sp.nz), 1, undefined, 0.9);
      occupy(tx, tz, 1.0);
      troughs++;
      const [bx, bz] = inSpot(sp, 1.3, 0.1);
      if (clear(bx, bz, 0.2, { road: 0.3, foot: 0.05, door: 0.8 })) put(yards, tpl.bucket, bx, bz, hh(lot.idx, 5) * TAU, 1, undefined, 0.2);
      field.wearDisc({ x: tx, z: tz, r: 1.4 }, 0.8, 1.6);
    }
    const o = doorOut(lot, 1.2);
    if (o) attractors.push({ x: o[0], z: o[1], n: rural ? 7 : 6, reach: rural ? 70 : 45, k: lot.idx * 3.7 });
  }
  /** An open well (with a trough beside it) on the clear ground nearest
   *  (x, z): a village's green, or a town square's edge. */
  const openWell = (x: number, z: number, r0: number, r1: number, k: number): [number, number] | null => {
    for (let r = r0; r <= r1; r += 1.5) {
      for (let a = 0; a < 16; a++) {
        const ang = hh(k, a) * 0.3 + (a / 16) * TAU;
        const px = x + Math.cos(ang) * r;
        const pz = z + Math.sin(ang) * r;
        if (!clear(px, pz, 2.2, { road: 0.6, foot: 1.2, door: 2.5 })) continue;
        const yaw = hh(k, 9) * TAU;
        put(yards, tpl.well, px, pz, yaw, 1, undefined, 0.8);
        occupy(px, pz, 1.2);
        // the trough beside it, turned to the well
        const tx = px + Math.cos(yaw + 0.9) * 1.9;
        const tz = pz - Math.sin(yaw + 0.9) * 1.9;
        if (clear(tx, tz, 0.8, { road: 0.4, foot: 0.5, door: 1.5 })) {
          put(yards, P.troughGeo(1.9, false), tx, tz, yaw + 0.9 + Math.PI / 2, 1, undefined, 0.9);
          occupy(tx, tz, 1.0);
          troughs++;
        }
        const bx = px + Math.cos(yaw - 0.7) * 1.15;
        const bz = pz - Math.sin(yaw - 0.7) * 1.15;
        put(yards, tpl.bucket, bx, bz, hh(k, 11) * TAU, 1, undefined, 0.2);
        field.wearDisc({ x: px, z: pz, r: 1.6 }, 0.85, 2.2);
        wells++;
        wellsAt.push({ x: px, z: pz });
        return [px, pz];
      }
    }
    return null;
  };

  // The market: its cross in the square (the aisle crossing nearest the
  // middle), an open well at its edge when no wellhouse is near.
  let crosses = 0;
  if (market && !rural) {
    const yaw = -market.angle * DEG;
    const c = Math.cos(yaw);
    const s = Math.sin(yaw);
    const toW = (ox: number, oz: number): [number, number] => [market.x + ox * c + oz * s, market.z - ox * s + oz * c];
    let placed = false;
    for (let ring = 0; ring < 6 && !placed; ring++) {
      for (let k = 0; k < 8 && !placed; k++) {
        const ang = (k / 8) * TAU;
        const [px, pz] = toW(Math.cos(ang) * ring * 1.6, Math.sin(ang) * ring * 1.6);
        if ((ring > 0 && occupied(px, pz, 1.5)) || nearDoor(px, pz, 3) || field.footAt(px, pz) < 2) continue;
        put(yards, tpl.cross, px, pz, yaw, 1, undefined, 1.1);
        occupy(px, pz, 1.6);
        crossAt = { x: px, z: pz, yaw };
        crosses++;
        placed = true;
      }
    }
    // Permanent empty stocks beside the market cross (OI-884; gallows is event-raised ONLY).
    const anchorX = crossAt?.x ?? market.x;
    const anchorZ = crossAt?.z ?? market.z;
    const stockCands: [number, number][] = [toW(Math.min(2.6, Math.max(1.8, market.w / 2 - 1.5)), 0)];
    for (const r of [2.6, 3.6, 4.8, 6.2]) {
      for (let k = 0; k < 8; k++) {
        const ang = (k / 8) * TAU;
        stockCands.push([anchorX + Math.cos(ang) * r, anchorZ + Math.sin(ang) * r]);
      }
    }
    for (const [px, pz] of stockCands) {
      if (px < 3 || pz < 3 || px > EX - 3 || pz > EZ - 3) continue;
      if (crossAt && Math.hypot(px - crossAt.x, pz - crossAt.z) < 2.2) continue;
      if (occupied(px, pz, 1.1) || nearDoor(px, pz, 2.5) || field.footAt(px, pz) < 1.4) continue;
      if (inp.aprons && inDoorApron(inp.aprons, px, pz, 1.0)) continue;
      if (inp.wet?.(px, pz) || (inp.hasCoast && groundAt(px, pz) < 1.5)) continue;
      const pyaw = Math.hypot(market.x - px, market.z - pz) > 0.5 ? Math.atan2(market.x - px, market.z - pz) : yaw;
      permStocksAt = { x: px, z: pz, yaw: pyaw };
      field.wearDisc({ x: px, z: pz, r: 1.2 }, 0.65, 1.3);
      break;
    }
    const nearWell = lots.some((l) => l.trade === 'wellhouse' && Math.hypot(l.slot.x - market.x, l.slot.z - market.z) < 50);
    if (!nearWell) {
      const w = openWell(market.x, market.z, Math.max(market.w, market.l) / 2 + 2, Math.max(market.w, market.l) / 2 + 14, 71.3);
      if (w) attractors.push({ x: w[0], z: w[1], n: 6, reach: 45, k: 71.3 });
    }
    attractors.push({ x: market.x, z: market.z, n: 8, reach: 60, k: 13.1 });
  }

  // A village's green: the clear ground nearest the middle of its houses —
  // an open well there when no wellhouse stands near, and the geese, a few
  // sheep and a cow grazing it (below).
  let green: [number, number] | null = null;
  if (rural) {
    for (const R of [6, 4.5]) {
      for (let r = 0; r <= 90 && !green; r += 2) {
        for (let a = 0; a < 20 && !green; a++) {
          const ang = hh(seed, 141 + a) * 0.2 + (a / 20) * TAU;
          const px = mx + Math.cos(ang) * r;
          const pz = mz + Math.sin(ang) * r;
          if (clear(px, pz, R, { road: 0.5, foot: 2.0, door: 3 })) green = [px, pz];
        }
      }
    }
    const nearWell = lots.some((l) => l.trade === 'wellhouse' && green && Math.hypot(l.slot.x - green[0], l.slot.z - green[1]) < 70);
    if (green && !nearWell) {
      const w = openWell(green[0], green[1], 0, 10, 88.8);
      if (w) attractors.push({ x: w[0], z: w[1], n: 8, reach: 70, k: 88.8 });
    }
    // Permanent empty stocks on the village green (OI-884; gallows is event-raised ONLY).
    if (green) {
      for (const r of [0, 2.2, 3.6, 5.0, 6.5]) {
        if (permStocksAt) break;
        const steps = r === 0 ? 1 : 12;
        for (let a = 0; a < steps; a++) {
          const ang = (a / steps) * TAU + hh(seed, 191 + a) * 0.2;
          const px = green[0] + Math.cos(ang) * r;
          const pz = green[1] + Math.sin(ang) * r;
          if (!clear(px, pz, 1.3, { road: 0.6, foot: 1.2, door: 2.5 })) continue;
          const pyaw = Math.hypot(mx - px, mz - pz) > 0.5 ? Math.atan2(mx - px, mz - pz) : hh(seed, 193) * TAU;
          permStocksAt = { x: px, z: pz, yaw: pyaw };
          field.wearDisc({ x: px, z: pz, r: 1.2 }, 0.65, 1.3);
          break;
        }
      }
    }
  }

  // A bench by the church door and by the alehouse's, against the wall.
  const benchBy = (lot: Lot): boolean => {
    if (!lot.door) return false;
    const { nx, nz, ux, uz } = faceAxes(lot, lot.doorFace);
    const first = hh(lot.idx, 181) < 0.5 ? -1 : 1;
    for (const side of [first, -first]) {
      for (const off of [2.0, 2.6, 3.2]) {
        const x = lot.door[0] + ux * side * off + nx * 0.42;
        const z = lot.door[1] + uz * side * off + nz * 0.42;
        const fa = field.footAt(x, z);
        if (fa < 0.1 || fa > 0.9) continue; // on the wall's face, or no wall here
        if (field.roadAt(x, z) < 0.5 || occupied(x, z, 0.5)) continue;
        put(yards, tpl.bench, x, z, yawFacing(nx, nz), 1, undefined, 0.8);
        occupy(x, z, 0.9);
        benches++;
        benchesPlaced.push({ key: `b${lot.idx}_${side < 0 ? 'l' : 'r'}`, x, z, yaw: yawFacing(nx, nz) });
        return true;
      }
    }
    return false;
  };
  for (const lot of lots) {
    const church = lot.slot.district === 'Temple' && /church|chapel|cathedral|abbey|shrine/i.test(lot.slot.name);
    if (church) {
      benchBy(lot);
      const o = doorOut(lot, 1.5);
      if (o) attractors.push({ x: o[0], z: o[1], n: 5, reach: rural ? 70 : 50, k: lot.idx * 5.3 });
    }
  }

  // --- TRADE YARDS --------------------------------------------------------------
  const yardCount: Record<string, number> = {};
  const noteYard = (k: string) => (yardCount[k] = (yardCount[k] ?? 0) + 1);
  /** Extra smoke the yards make (a clamp, a kiln), beside the roofs'. */
  const extraSmoke: { x: number; y: number; z: number; kind: SmokeKind; sched: Sched; lot: number }[] = [];
  /** Beasts the yards imply (a horse at the rail, sheep in the fold). */
  const pendingBeasts: BeastSpec[] = [];

  const yardFaces = (lot: Lot): number[] => [lot.doorFace, ...sidesOf(lot)];
  /** A hitching rail by a lot and `n` horses tied to it, each facing the
   *  rail with its head over it: their standing is found first (2.7 m off
   *  the wall, clear of the lanes), the rail between them and the wall.
   *  Returns how many were tied (no horse, no rail). */
  const tetherBy = (lot: Lot, n: number, prefer: number, k: number): number => {
    const sp = spotBy(lot, [lot.doorFace, ...sidesOf(lot)], 2.7, 0.9 + 0.6 * (n - 1), { road: 0.4, foot: 0.3, door: 1.2 }, 2.6, prefer);
    if (!sp) return 0;
    const [rx, rz] = inSpot(sp, 0, -1.2);
    put(yards, P.railGeo(n > 1 ? 3.0 : 2.2), rx, rz, yawFacing(sp.nx, sp.nz), 1, undefined, 0.2);
    for (let i = 0; i < n; i++) {
      const [hx, hz] = inSpot(sp, (i - (n - 1) / 2) * 1.3, 0);
      pendingBeasts.push({ kind: 'horse', x: hx, z: hz, heading: Math.atan2(-sp.nz, -sp.nx) + (hh(k, 53 + i) - 0.5) * 0.35, wander: 0, seed: k + i * 3.1, tethered: true, lot: lot.idx });
    }
    occupy(sp.x, sp.z, 1.2 + 0.6 * (n - 1));
    occupy(rx, rz, 1.2);
    field.wearRect({ x: sp.x, z: sp.z, ux: sp.ux, uz: sp.uz, vx: sp.nx, vz: sp.nz, hw: 1.0 + 0.65 * (n - 1), hl: 1.4 }, 0.8, 1.0);
    return n;
  };
  const workYard = (sp: Spot, hw: number, hl: number, amount = 0.7): void => {
    const [cx, cz] = inSpot(sp, 0, 0);
    field.wearRect({ x: cx, z: cz, ux: sp.ux, uz: sp.uz, vx: sp.nx, vz: sp.nz, hw, hl }, amount, 1.2);
  };

  for (const lot of lots) {
    const k = lot.idx * 7.77 + seed * 0.013;
    const faceYawOf = (sp: Spot) => yawFacing(sp.nx, sp.nz);
    switch (lot.trade) {
      case 'smith': {
        // Before his door, under the eaves: the anvil on its stump, the tub
        // he quenches in, a heap of charcoal.
        const sp = spotBy(lot, yardFaces(lot), 1.9, 1.3, { road: 0.5, foot: 0.2 }, 2.2);
        if (!sp) break;
        const y0 = faceYawOf(sp);
        const [ax, az] = inSpot(sp, 0, 0);
        put(yards, tpl.anvil, ax, az, y0 + Math.PI / 2 + (hh(k, 1) - 0.5) * 0.5, 1, undefined, 0.3);
        const [qx, qz] = inSpot(sp, 1.05, 0.25);
        put(yards, P.tubGeo(0.34, 0.5, P.WATER), qx, qz, hh(k, 2) * TAU, 1, undefined, 0.35);
        const [cx, cz] = inSpot(sp, -1.0, -0.2);
        yards.add(tpl.heap, P.place(cx, baseY(cx, cz, 0.4), cz, hh(k, 3) * TAU, 0.45, 0.5, 0.45), [0.16, 0.15, 0.14]);
        // his grindstone, and a cart's wheel brought in for its tyre, leant
        // against the wall
        const [gx, gz] = inSpot(sp, -2.0, 0.2);
        if (clear(gx, gz, 0.5, { road: 0.4, foot: 0.1, door: 1.2 })) put(yards, tpl.grind, gx, gz, y0 + (hh(k, 4) - 0.5) * 0.4, 1, undefined, 0.4);
        const [wx, wz] = inSpot(sp, 2.0, -1.9 + 0.22);
        if (field.roadAt(wx, wz) > 0.5 && field.footAt(wx, wz) > 0.05) yards.add(tpl.wheel, P.place(wx, baseY(wx, wz, 0.2), wz, y0, 1, 1, 1, 0, -0.2));
        occupy(ax, az, 1.4);
        workYard(sp, 1.8, 1.4, 0.8);
        noteYard('smith');
        break;
      }
      case 'tanner': {
        // Round the back: the pits, sunk in trodden mud, and a hide on its
        // frame beside them.
        const sp = spotBy(lot, [backOf(lot), ...sidesOf(lot)], 2.6, 2.3, { road: 0.6, foot: 0.3 }, 2.2);
        if (!sp) break;
        const y0 = faceYawOf(sp);
        const liquor: RGB[] = [[0.27, 0.2, 0.11], [0.22, 0.17, 0.1], [0.33, 0.27, 0.16], [0.16, 0.14, 0.1]];
        let pits = 0;
        for (const [u, v] of [[-0.85, -0.55], [0.85, -0.55], [-0.85, 0.75], [0.85, 0.75]]) {
          const [px, pz] = inSpot(sp, u, v);
          if (field.roadAt(px, pz) < 1.0 || field.footAt(px, pz) < 0.8) continue;
          put(yards, P.pitGeo(1.3, 0.95, pick(liquor, hh(k, u + v * 3))), px, pz, y0, 1, undefined, 0.8, surfaceAt(px, pz));
          pits++;
        }
        const [fx, fz] = inSpot(sp, 2.6, 0.1);
        if (clear(fx, fz, 0.9, { road: 0.5, foot: 0.2, ignoreOcc: false })) {
          put(yards, P.frameGeo(1.8, 1.8, [0.46, 0.33, 0.22], 1.2), fx, fz, y0 + Math.PI / 2, 1, undefined, 0.3);
          occupy(fx, fz, 1.0);
        }
        occupy(sp.x, sp.z, 2.2);
        if (pits) workYard(sp, 2.2, 1.9, 0.9);
        noteYard('tanner');
        break;
      }
      case 'dyer': {
        // The vats by the door; the cloth on its tenters on the open side.
        const sp = spotBy(lot, yardFaces(lot), 1.2, 0.9, { road: 0.5, foot: 0.1 }, 2.0);
        if (sp) {
          const n = 2 + Math.floor(hh(k, 4) * 2);
          for (let i = 0; i < n; i++) {
            const [vx, vz] = inSpot(sp, (i - (n - 1) / 2) * 1.05, 0);
            if (!clear(vx, vz, 0.45, { road: 0.4, foot: 0.05, door: 1.2, ignoreOcc: true })) continue;
            const d = Math.floor(hh(k, 5 + i) * P.DYE_LIQUOR.length);
            put(yards, P.tubGeo(0.44, 0.72, P.DYE_LIQUOR[d]), vx, vz, hh(k, 9 + i) * TAU, 1, undefined, 0.45);
            occupy(vx, vz, 0.5);
          }
          noteYard('dyer');
        }
        const tp = spotBy(lot, [...sidesOf(lot), backOf(lot)], 2.2, 1.9, { road: 0.5, foot: 0.2 }, 2.4);
        if (tp) {
          for (let i = 0; i < 2; i++) {
            const [tx, tz] = inSpot(tp, 0, i * 1.3);
            if (i > 0 && !clear(tx, tz, 1.9, { road: 0.5, foot: 0.2 })) break;
            put(yards, P.frameGeo(3.6, 1.7, pick(P.DYES, hh(k, 21 + i))), tx, tz, faceYawOf(tp), 1, undefined, 0.3);
            occupy(tx, tz, 1.9);
          }
        }
        break;
      }
      case 'potter': {
        // The kiln to one side (it smokes on a firing day), the pots in rows
        // before the door waiting to be sold or fired.
        const kp = spotBy(lot, [...sidesOf(lot), backOf(lot)], 2.2, 1.4, { road: 0.6, foot: 0.3 }, 2.4);
        if (kp) {
          put(yards, tpl.kiln, kp.x, kp.z, faceYawOf(kp) - Math.PI / 2, 1, undefined, 1.0);
          occupy(kp.x, kp.z, 1.5);
          extraSmoke.push({ x: kp.x, y: baseY(kp.x, kp.z, 1) + 1.6, z: kp.z, kind: 'kiln', sched: 'kiln', lot: lot.idx });
          field.wearDisc({ x: kp.x, z: kp.z, r: 1.6 }, 0.75, 1.5);
        }
        const sp = spotBy(lot, [lot.doorFace, ...sidesOf(lot)], 0.9, 0.8, { road: 0.4, foot: 0.05 }, 1.8);
        if (sp) {
          const wares: RGB[] = [P.CLAY, [0.5, 0.47, 0.43], [0.66, 0.44, 0.3], [0.44, 0.3, 0.22]];
          for (let row = 0; row < 2; row++) {
            for (let i = 0; i < 5; i++) {
              const [px, pz] = inSpot(sp, (i - 2) * 0.42, row * 0.4);
              if (field.roadAt(px, pz) < 0.4) continue;
              const r = 0.13 + hh(k + i, row) * 0.07;
              put(yards, P.potGeo(r, r * (1.6 + hh(i, row + k) * 0.8), pick(wares, hh(k, i + row * 5)), i + row), px, pz, hh(i, k) * TAU, 1, undefined, 0.1);
            }
          }
          occupy(sp.x, sp.z, 1.2);
        }
        noteYard('potter');
        break;
      }
      case 'carpenter': {
        const sp = spotBy(lot, [...sidesOf(lot), lot.doorFace, backOf(lot)], 1.1, 1.8, { road: 0.5, foot: 0.05 }, 2.2);
        if (sp) {
          put(yards, P.timberGeo(3.4, 2 + Math.floor(hh(k, 30) * 2), k), sp.x, sp.z, faceYawOf(sp), 1, undefined, 0.5);
          occupy(sp.x, sp.z, 1.8);
        }
        const tp = spotBy(lot, [lot.doorFace, ...sidesOf(lot)], 2.8, 1.7, { road: 0.5, foot: 0.3 }, 2.4);
        if (tp) {
          put(yards, P.sawTrestleGeo(k), tp.x, tp.z, faceYawOf(tp), 1, undefined, 0.6);
          occupy(tp.x, tp.z, 1.7);
          workYard(tp, 1.8, 1.0, 0.6);
        }
        if (sp || tp) noteYard('carpenter');
        break;
      }
      case 'woodcutter': {
        const sp = spotBy(lot, [...sidesOf(lot), backOf(lot)], 1.0, 1.6, { road: 0.5, foot: 0.05 }, 2.2);
        if (sp) {
          put(yards, P.logPileGeo(2.8, k), sp.x, sp.z, faceYawOf(sp), 1, undefined, 0.5);
          occupy(sp.x, sp.z, 1.6);
        }
        const cp = spotBy(lot, [lot.doorFace, ...sidesOf(lot)], 2.2, 0.6, { road: 0.5, foot: 0.3 }, 2.2);
        if (cp) {
          put(yards, tpl.chop, cp.x, cp.z, hh(k, 31) * TAU, 1, undefined, 0.3);
          occupy(cp.x, cp.z, 0.6);
          workYard(cp, 1.0, 1.0, 0.6);
        }
        if (sp || cp) noteYard('woodcutter');
        break;
      }
      case 'cooper':
      case 'brewer': {
        // A rack of barrels lying two high by a side wall.
        const sp = spotBy(lot, [...sidesOf(lot), lot.doorFace], 0.95, 1.3, { road: 0.4, foot: 0.05 }, 2.0);
        if (!sp) break;
        const y0 = faceYawOf(sp);
        // Barrels lying on their sides in a rack two high, each axis out from
        // the wall (the barrel's own +y turned onto local -x, which the yaw
        // points outward), its head a hand's breadth off the wall.
        const R = 0.29;
        for (let i = 0; i < 3; i++) {
          const [bx, bz] = inSpot(sp, (i - 1) * 0.62, -0.8);
          yards.add(tpl.barrel, P.place(bx, baseY(bx, bz, 0.3) + R, bz, y0 + Math.PI / 2, 0.58, 0.85, 0.58, Math.PI / 2, 0));
        }
        for (let i = 0; i < 2; i++) {
          const [bx, bz] = inSpot(sp, (i - 0.5) * 0.62, -0.8);
          yards.add(tpl.barrel, P.place(bx, baseY(bx, bz, 0.3) + R + 0.5, bz, y0 + Math.PI / 2, 0.58, 0.85, 0.58, Math.PI / 2, 0));
        }
        if (lot.trade === 'cooper') {
          // staves stacked against the wall and a hoop or two
          const [sx, sz] = inSpot(sp, 1.6, -0.15);
          if (clear(sx, sz, 0.35, { road: 0.4, foot: -0.2, ignoreOcc: false, door: 1.2 })) {
            put(yards, P.bundleGeo(1.1, 0.16, P.WOOD_PALE, P.IRON), sx, sz, y0, 1, undefined, 0.3);
          }
        }
        occupy(sp.x, sp.z, 1.3);
        noteYard(lot.trade);
        break;
      }
      case 'baker': {
        // Faggots of brushwood for the oven, stacked against a side wall.
        const sp = spotBy(lot, [...sidesOf(lot), backOf(lot)], 0.85, 1.3, { road: 0.4, foot: 0.02 }, 2.0);
        if (!sp) break;
        const y0 = faceYawOf(sp);
        for (let row = 0; row < 3; row++) {
          for (let i = 0; i < 4 - row; i++) {
            const [fx, fz] = inSpot(sp, (i - (3 - row) / 2) * 0.46 + (hh(k, i + row) - 0.5) * 0.08, 0);
            yards.add(P.bundleGeo(1.4, 0.21, P.BRUSH, [0.3, 0.24, 0.16]), P.place(fx, baseY(fx, fz, 0.2) + row * 0.36, fz, y0 + Math.PI / 2 + (hh(i, row + k) - 0.5) * 0.12));
          }
        }
        occupy(sp.x, sp.z, 1.3);
        noteYard('baker');
        break;
      }
      case 'mason': {
        const sp = spotBy(lot, yardFaces(lot), 1.8, 1.6, { road: 0.5, foot: 0.2 }, 2.2);
        if (!sp) break;
        const y0 = faceYawOf(sp);
        for (let i = 0; i < 5; i++) {
          const [bx, bz] = inSpot(sp, (i % 3 - 1) * 0.85, i < 3 ? 0 : 0.8);
          const w = 0.6 + hh(k, i) * 0.4;
          put(yards, P.stoneBlockGeo(w, 0.4 + hh(i, k) * 0.2, 0.5), bx, bz, y0 + (hh(k, i + 9) - 0.5) * 0.3, 1, undefined, 0.3);
        }
        occupy(sp.x, sp.z, 1.6);
        workYard(sp, 1.6, 1.2, 0.8);
        noteYard('mason');
        break;
      }
      case 'charcoal': {
        // The burner's clamp, smoking day and night, and his cordwood.
        const sp = spotBy(lot, [backOf(lot), ...sidesOf(lot)], 3.2, 2.0, { road: 0.8, foot: 0.4 }, 2.4);
        if (!sp) break;
        const cy = baseY(sp.x, sp.z, 1.4);
        put(yards, P.clampGeo(k), sp.x, sp.z, hh(k, 40) * TAU, 1, undefined, 1.4, cy);
        occupy(sp.x, sp.z, 2.0);
        extraSmoke.push({ x: sp.x, y: cy + 1.25, z: sp.z, kind: 'clamp', sched: 'always', lot: lot.idx });
        field.wearDisc({ x: sp.x, z: sp.z, r: 2.2 }, 0.9, 1.8);
        const wp = spotBy(lot, sidesOf(lot), 1.0, 1.4, { road: 0.5, foot: 0.05 }, 2.0);
        if (wp) {
          put(yards, P.logPileGeo(2.4, k + 3), wp.x, wp.z, faceYawOf(wp), 1, undefined, 0.5);
          occupy(wp.x, wp.z, 1.4);
        }
        noteYard('charcoal');
        break;
      }
      case 'ale': {
        // THE ALE-STAKE: a pole out over the door with its bush. Above the
        // door on the wall, clear of the lantern's bracket (which hangs to
        // one side of the door, lower down).
        if (lot.door) {
          const { nx, nz } = faceAxes(lot, lot.doorFace);
          const [wx, wz] = doorWall(lot);
          const gy = surfaceAt(lot.door[0], lot.door[1]);
          const reach = 2.2 + hh(k, 50) * 0.5;
          // as high over the door as the wall allows: under the eaves on a
          // side wall, up the gable on an end wall
          const roof = inp.hearths.find((h) => h.lot === lot.idx);
          const y0 = Math.max(2.45, Math.min(3.1, (roof ? roof.eaves - gy : 3.1) - 0.3));
          yards.add(P.aleStakeGeo(y0, reach), P.place(wx, gy, wz, yawFacing(nx, nz)));
          noteYard('ale-stake');
        }
        benchBy(lot);
        // A hitching rail beside the door, a horse or two tied to it.
        const want = /inn|great/i.test(lot.slot.name) ? 2 : hh(k, 51) < (rural ? 0.6 : 0.8) ? 1 : 0;
        if (want) tetherBy(lot, want, hh(k, 52) < 0.5 ? 3 : -3, k);
        const o = doorOut(lot, 1.4);
        if (o) attractors.push({ x: o[0], z: o[1], n: 5, reach: rural ? 70 : 45, k: lot.idx * 2.9 });
        break;
      }
      case 'stable': {
        if (tetherBy(lot, 2, 3, k)) noteYard('stable');
        break;
      }
      case 'shepherd': {
        // A fold of hurdles with his sheep in it.
        const sp = spotBy(lot, [...sidesOf(lot), backOf(lot)], 3.6, 2.6, { road: 0.8, foot: 0.4 }, 2.4);
        if (!sp) break;
        const y0 = faceYawOf(sp);
        put(yards, P.foldGeo(4.6, 3.6), sp.x, sp.z, y0, 1, undefined, 2.2);
        occupy(sp.x, sp.z, 2.7);
        field.wearRect({ x: sp.x, z: sp.z, ux: sp.ux, uz: sp.uz, vx: sp.nx, vz: sp.nz, hw: 2.1, hl: 1.6 }, 0.85, 0.8);
        const n = 3 + Math.floor(hh(k, 60) * 3);
        for (let i = 0; i < n; i++) {
          const [sx, sz] = inSpot(sp, (hh(k, 61 + i) - 0.5) * 3.2, (hh(k, 71 + i) - 0.5) * 2.2);
          pendingBeasts.push({ kind: 'sheep', x: sx, z: sz, heading: hh(k, 81 + i) * TAU, wander: 0, seed: k + i * 1.9, pen: { x: sp.x, z: sp.z, ux: sp.ux, uz: sp.uz, nx: sp.nx, nz: sp.nz, hw: 1.9, hl: 1.4 }, lot: lot.idx });
        }
        noteYard('fold');
        break;
      }
      default:
        break;
    }
  }

  // A thatched house being mended: a ladder up to the eaves, reed bundles
  // stood by. A few in a town, one or two in a village.
  const thatchLots = new Set(inp.hearths.filter((h) => h.thatch).map((h) => h.lot));
  let mending = 0;
  const mendCap = rural ? 2 : 4;
  for (const lot of lots) {
    if (mending >= mendCap) break;
    if (!thatchLots.has(lot.idx) || (lot.trade !== 'house' && lot.trade !== 'farm')) continue;
    if (hh(lot.idx, seed * 0.01, 91) > (rural ? 0.22 : 0.1)) continue;
    const hearth = inp.hearths.find((h) => h.lot === lot.idx);
    if (!hearth) continue;
    const eaves = hearth.eaves - surfaceAt(lot.slot.x, lot.slot.z);
    // the eaves run along the ridge: a face whose along is the ridge's
    const ridgeAlongLocalX = Math.abs(hearth.rx * lot.c - hearth.rz * lot.s) > 0.7;
    const eaveFaces = ridgeAlongLocalX ? [2, 3] : [0, 1];
    // the ladder leans 0.3 rad off the wall: its foot that far out that its
    // rails meet the wall at the eaves, and its head goes on up onto the thatch
    const LEAN = 0.3;
    const foot = eaves * Math.tan(LEAN) + 0.05;
    const sp = spotBy(lot, eaveFaces.filter((f) => f !== lot.doorFace).concat(eaveFaces), foot, 0.4, { road: 0.5, foot: 0 }, 2.2);
    if (!sp) continue;
    const len = eaves / Math.cos(LEAN) + 0.7;
    const y0 = faceYawOf2(sp);
    yards.add(P.ladderGeo(len), P.place(sp.x, baseY(sp.x, sp.z, 0.2), sp.z, y0, 1, 1, 1, 0, -LEAN));
    // reed bundles stood on end against the wall beside it
    for (let i = 0; i < 5; i++) {
      const [bx, bz] = inSpot(sp, 0.75 + i * 0.3, 0.42 - foot + (i % 2) * 0.1);
      if (field.roadAt(bx, bz) < 0.3 || field.footAt(bx, bz) < 0.2) continue;
      // local +x (the bundle's axis) pitched up, its lean toward the wall
      yards.add(P.bundleGeo(1.5, 0.13, P.STRAW, [0.45, 0.38, 0.22], true), P.place(bx, baseY(bx, bz, 0.1), bz, y0 + Math.PI / 2 + (hh(i, lot.idx) - 0.5) * 0.3, 1, 1, 1, Math.PI / 2 - 0.2, 0));
    }
    occupy(sp.x, sp.z, 1.3);
    mending++;
  }
  counts.mending = mending;

  function faceYawOf2(sp: Spot): number {
    return yawFacing(sp.nx, sp.nz);
  }

  // --- desire paths (after the yards, so they route round them) -----------
  for (const a of attractors) {
    const near = lots
      .filter((l) => l.door && l.trade !== 'none' && Math.hypot(l.door[0] - a.x, l.door[1] - a.z) < a.reach)
      .sort((p, q) => Math.hypot(p.door![0] - a.x, p.door![1] - a.z) - Math.hypot(q.door![0] - a.x, q.door![1] - a.z));
    let made = 0;
    for (const l of near) {
      if (made >= a.n) break;
      const o = doorOut(l, 1.0)!;
      if (desirePath(o[0], o[1], a.x, a.z, a.k + l.idx)) made++;
    }
  }
  counts.desirePaths = paths;

  // --- MARKET DAY -------------------------------------------------------------
  // The town's market weekday is a roll of its id (charters named the day;
  // Sunday markets were common enough before the Conquest, so any day) — the
  // server's roll (marketWeekdayOf), so the goods come out on the day the
  // schedule fills the square.
  const marketWeekday = marketWeekdayOf(inp.placeKey);
  let marketGoods = 0;
  const fairBeasts: BeastSpec[] = [];
  const stallMesh = scene.getMeshByName('dress:stalls');
  if (market && !rural && stallMesh instanceof Mesh && stallMesh.thinInstanceCount > 0) {
    const stalls = stallMesh.thinInstanceGetWorldMatrices();
    const wares: RGB[] = [[0.62, 0.14, 0.09], [0.36, 0.5, 0.2], [0.78, 0.56, 0.26], [0.7, 0.5, 0.28], [0.82, 0.76, 0.66], [0.45, 0.2, 0.3]];
    stalls.forEach((m, i) => {
      const e = m.m;
      const sx = e[12];
      const sz = e[14];
      // the stall's local +z (the customers' side) and +x in the world
      const zx = e[8];
      const zz = e[10];
      const xx = e[0];
      const xz = e[2];
      const k = i * 3.3 + seed * 0.01;
      const loc = (lx: number, lz: number): [number, number] => [sx + xx * lx + zx * lz, sz + xz * lx + zz * lz];
      // sacks and baskets out front, a crate or two at the side
      const n = 2 + Math.floor(hh(k, 1) * 3);
      for (let j = 0; j < n; j++) {
        const [px, pz] = loc(-0.9 + j * 0.62 + (hh(k, j) - 0.5) * 0.2, 1.45 + (hh(k, j + 5) - 0.5) * 0.3);
        if (field.footAt(px, pz) < 0.4) continue;
        const y = baseY(px, pz, 0.2);
        if (hh(k, j + 11) < 0.5) fair.add(P.sackGeo(k + j), P.place(px, y, pz, hh(k, j + 3) * TAU, 0.9 + hh(j, k) * 0.2));
        else fair.add(P.basketGeo(pick(wares, hh(k, j + 7))), P.place(px, y, pz, hh(k, j + 3) * TAU));
        marketGoods++;
      }
      if (hh(k, 20) < 0.6) {
        const [cx, cz] = loc(-1.7, -0.3);
        if (field.footAt(cx, cz) > 0.4) {
          const y = baseY(cx, cz, 0.3);
          fair.add(tpl.crate, P.place(cx, y, cz, Math.atan2(xz, xx) * -1 + (hh(k, 21) - 0.5) * 0.4));
          if (hh(k, 22) < 0.5) fair.add(tpl.crate, P.place(cx, y + 0.45, cz, -Math.atan2(xz, xx) + (hh(k, 23) - 0.5) * 0.5));
          marketGoods++;
        }
      }
    });
    // carts brought in, parked on the square's edge
    const yaw = -market.angle * DEG;
    const c = Math.cos(yaw);
    const s = Math.sin(yaw);
    const toW = (ox: number, oz: number): [number, number] => [market.x + ox * c + oz * s, market.z - ox * s + oz * c];
    let carts = 0;
    for (let k = 0; k < 24 && carts < 3; k++) {
      const side = k % 4;
      const t = (hh(k, 31) - 0.5) * 0.8;
      const hw = market.w / 2 - 1.8;
      const hl = market.l / 2 - 1.8;
      const [ox, oz] = side === 0 ? [hw, t * market.l] : side === 1 ? [-hw, t * market.l] : side === 2 ? [t * market.w, hl] : [t * market.w, -hl];
      const [px, pz] = toW(ox, oz);
      if (occupied(px, pz, 1.6) || nearDoor(px, pz, 3)) continue;
      const along = side < 2 ? yaw + Math.PI / 2 : yaw;
      fair.add(tpl.cart, P.place(px, baseY(px, pz, 1), pz, along + (hh(k, 33) < 0.5 ? 0 : Math.PI) + (hh(k, 34) - 0.5) * 0.3));
      // a load of sacks in its bed
      for (let j = 0; j < 3; j++) {
        const lx = -0.7 + j * 0.45;
        const cy = Math.cos(along);
        const sy = Math.sin(along);
        fair.add(P.sackGeo(k + j * 7), P.place(px + lx * cy, baseY(px, pz, 1) + 0.66, pz - lx * sy, hh(j, k) * TAU, 0.8));
      }
      occupy(px, pz, 1.8);
      carts++;
    }
    // a fold of sheep brought in to sell: in a corner of the square if one
    // is free, else on the open ground just off one of its sides
    const foldAt: [number, number][] = [];
    for (let k = 0; k < 4; k++) {
      const [ox, oz] = [[1, 1], [-1, 1], [1, -1], [-1, -1]][(k + Math.floor(hh(seed, 3) * 4)) % 4];
      foldAt.push(toW(ox * (market.w / 2 - 2.8), oz * (market.l / 2 - 2.4)));
    }
    for (let k = 0; k < 24; k++) {
      const side = k % 4;
      const t = (hh(k, 41) - 0.5) * 0.8;
      const [ox, oz] = side === 0 ? [market.w / 2 + 3.5, t * market.l] : side === 1 ? [-market.w / 2 - 3.5, t * market.l]
        : side === 2 ? [t * market.w, market.l / 2 + 3.5] : [t * market.w, -market.l / 2 - 3.5];
      foldAt.push(toW(ox, oz));
    }
    for (const [px, pz] of foldAt) {
      if (occupied(px, pz, 2.2) || nearDoor(px, pz, 3.5)) continue;
      if (field.footAt(px, pz) < 2.6) continue;
      const inSquare = Math.abs((px - market.x) * c - (pz - market.z) * s) < market.w / 2 && Math.abs((px - market.x) * s + (pz - market.z) * c) < market.l / 2;
      if (!inSquare && field.roadAt(px, pz) < 2.3) continue;
      fair.add(P.foldGeo(3.6, 3.0), P.place(px, baseY(px, pz, 1.8), pz, yaw));
      occupy(px, pz, 2.3);
      const ux = c;
      const uz = -s;
      const vx = s;
      const vz = c;
      for (let i = 0; i < 4; i++) {
        fairBeasts.push({
          kind: 'sheep', x: px + ux * (hh(i, 5) - 0.5) * 2.4 + vx * (hh(i, 6) - 0.5) * 1.8, z: pz + uz * (hh(i, 5) - 0.5) * 2.4 + vz * (hh(i, 6) - 0.5) * 1.8,
          heading: hh(i, 7) * TAU, wander: 0, seed: 400 + i * 2.3, pen: { x: px, z: pz, ux, uz, nx: vx, nz: vz, hw: 1.5, hl: 1.2 }, market: true,
        });
      }
      break;
    }
    counts.marketCarts = carts;
  }
  counts.marketGoods = marketGoods;

  // --- the yards' mesh, the market day's ------------------------------------------
  const kit = settlementKit(scene);
  const yardMesh = yards.mesh('life:yards', scene);
  if (yardMesh) {
    yardMesh.material = kit.detailMat;
    inp.shadows.casters.push(yardMesh);
    inp.shadows.receivers.push(yardMesh);
  }
  const fairMesh = fair.mesh('life:market', scene);
  if (fairMesh) {
    fairMesh.material = kit.detailMat;
    fairMesh.setEnabled(false);
    inp.shadows.casters.push(fairMesh);
    inp.shadows.receivers.push(fairMesh);
  }
  let permStocksMesh: Mesh | null = null;
  if (permStocksAt) {
    const pb = new P.Baker();
    pb.add(P.stocksGeo(), P.place(permStocksAt.x, baseY(permStocksAt.x, permStocksAt.z, 0.7), permStocksAt.z, permStocksAt.yaw));
    permStocksMesh = pb.mesh('life:permStocks', scene);
    if (permStocksMesh) {
      permStocksMesh.material = kit.detailMat;
      inp.shadows.casters.push(permStocksMesh);
      inp.shadows.receivers.push(permStocksMesh);
    }
  }
  let permStocksOwner = 0;
  const setPermStocksSuppressed = (suppressed: boolean, owner = 0): void => {
    permStocksSuppressed = suppressed;
    permStocksOwner = suppressed ? owner : 0;
    if (permStocksMesh && !permStocksMesh.isDisposed()) permStocksMesh.setEnabled(!suppressed);
  };
  if (permStocksAt) {
    const lifePermStocks: PermStocksCtrl = {
      x: permStocksAt.x,
      z: permStocksAt.z,
      setSuppressed: (suppressed, owner = 0) => setPermStocksSuppressed(suppressed, owner),
      release: (owner) => { if (permStocksOwner === owner) setPermStocksSuppressed(false, 0); },
    };
    Object.assign((scene.metadata ??= {}), { lifePermStocks });
  }
  counts.permStocks = permStocksAt ? 1 : 0;
  counts.yardTriangles = yards.triangles;
  counts.marketTriangles = fair.triangles;
  Object.assign(counts, Object.fromEntries(Object.entries(yardCount).map(([k, v]) => [`yard_${k}`, v])));
  counts.wells = wells;
  counts.troughs = troughs;
  counts.benches = benches;
  counts.crosses = crosses;

  // --- ANIMALS ---------------------------------------------------------------------
  const beasts: BeastSpec[] = [...pendingBeasts];
  const cap = rural ? 80 : 190;
  /** A home for a flock by a lot: a clear point on the given faces. */
  const homeBy = (lot: Lot, faces: number[], out: number, r: number): [number, number] | null => {
    const sp = spotBy(lot, faces, out, r, { road: 0.5, foot: 0.3, door: 1.2 }, 1.6, (hh(lot.idx, 201) - 0.5) * 4);
    return sp ? [sp.x, sp.z] : null;
  };
  const flock = (kind: BeastKind, lot: Lot | null, x: number, z: number, n: number, k: number): void => {
    for (let i = 0; i < n && beasts.length < cap; i++) {
      const a = hh(k, i * 2 + 1) * TAU;
      const r = 0.4 + hh(k, i * 2 + 2) * 1.3;
      beasts.push({ kind, x: x + Math.cos(a) * r, z: z + Math.sin(a) * r, heading: hh(k, i + 31) * TAU, wander: kind === 'hen' ? 2.3 : kind === 'goose' ? 2.8 : 3.2, seed: k + i * 1.37, lot: lot?.idx });
    }
  };
  for (const lot of lots) {
    if (beasts.length >= cap) break;
    const k = lot.idx * 5.31 + seed * 0.017;
    const house = lot.trade === 'house' || lot.trade === 'farm';
    const farm = lot.trade === 'farm';
    if (!house && lot.trade !== 'ale' && lot.trade !== 'baker') continue;
    // hens about the door or the side
    const henP = farm ? 0.75 : rural ? 0.4 : 0.22;
    if (hh(k, 1) < henP) {
      const hm = homeBy(lot, [lot.doorFace, ...sidesOf(lot)], 2.8, 1.2);
      if (hm) {
        flock('hen', lot, hm[0], hm[1], 2 + Math.floor(hh(k, 2) * (farm ? 5 : 3)), k);
        field.wearDisc({ x: hm[0], z: hm[1], r: 1.6 }, 0.45, 1.5);
      }
    }
    // a pig or two rooting round the back
    const pigP = farm ? 0.45 : rural ? 0.14 : 0.06;
    if (house && hh(k, 3) < pigP) {
      const hm = homeBy(lot, [backOf(lot), ...sidesOf(lot)], 3.5, 1.6);
      if (hm) {
        flock('pig', lot, hm[0], hm[1], 1 + (hh(k, 4) < 0.35 ? 1 : 0), k + 50);
        field.wearDisc({ x: hm[0], z: hm[1], r: 1.8 }, 0.85, 1.4);
      }
    }
    // geese
    const gooseP = farm ? 0.25 : rural ? 0.08 : 0.06;
    if (house && hh(k, 5) < gooseP) {
      const hm = homeBy(lot, [...sidesOf(lot), backOf(lot)], 3.2, 1.4);
      if (hm) flock('goose', lot, hm[0], hm[1], 2 + Math.floor(hh(k, 6) * 3), k + 90);
    }
    // a cow on a farm, grazing out behind
    if (farm && hh(k, 7) < 0.3) {
      const hm = homeBy(lot, [backOf(lot), ...sidesOf(lot)], 6, 2.2);
      if (hm) beasts.push({ kind: 'cow', x: hm[0], z: hm[1], heading: hh(k, 8) * TAU, wander: 3.5, seed: k + 7.7, lot: lot.idx });
    }
    // a dog lying by the door, out of its way
    const dogP = lot.trade === 'ale' ? 0.7 : farm ? 0.35 : rural ? 0.14 : 0.12;
    if (lot.door && hh(k, 9) < dogP) {
      const { nx, nz, ux, uz } = faceAxes(lot, lot.doorFace);
      const side = hh(k, 10) < 0.5 ? -1 : 1;
      const dx = lot.door[0] + ux * side * 1.05 + nx * 0.62;
      const dz = lot.door[1] + uz * side * 1.05 + nz * 0.62;
      if (field.roadAt(dx, dz) > 0.25 && !occupied(dx, dz, 0.3) && field.footAt(dx, dz) > 0.25) {
        // lying along the wall, head toward the door or away
        const along = Math.atan2(uz * -side, ux * -side) + (hh(k, 11) < 0.5 ? 0 : Math.PI);
        beasts.push({ kind: 'dogLying', x: dx, z: dz, heading: along + (hh(k, 12) - 0.5) * 0.5, wander: 0, seed: k + 3.3, lot: lot.idx });
        occupy(dx, dz, 0.4);
      }
    }
  }
  // A town's pigs root about its waste corners; a dog or two trots about.
  if (!rural) {
    for (let i = 0, put2 = 0; i < 120 && put2 < 8 && beasts.length < cap; i++) {
      const l = lots[Math.floor(hh(seed, i, 7) * lots.length)];
      if (!l || l.trade === 'none') continue;
      const hm = homeBy(l, [backOf(l), ...sidesOf(l)], 4, 1.8);
      if (!hm) continue;
      beasts.push({ kind: 'pig', x: hm[0], z: hm[1], heading: hh(i, 3) * TAU, wander: 4, seed: 900 + i, lot: l.idx });
      field.wearDisc({ x: hm[0], z: hm[1], r: 1.6 }, 0.8, 1.4);
      put2++;
    }
  }
  for (let i = 0, put2 = 0; i < 60 && put2 < (rural ? 1 : 3) && beasts.length < cap; i++) {
    const l = lots[Math.floor(hh(seed, i, 9) * lots.length)];
    if (!l || l.trade === 'none') continue;
    const hm = homeBy(l, [l.doorFace, ...sidesOf(l)], 3.2, 1.2);
    if (!hm) continue;
    beasts.push({ kind: 'dog', x: hm[0], z: hm[1], heading: hh(i, 4) * TAU, wander: 4, seed: 700 + i, lot: l.idx });
    put2++;
  }
  // A village's green: geese, a few sheep, a cow.
  if (green) {
    const [gx, gz] = green;
    flock('goose', null, gx + 4, gz - 3, 3 + Math.floor(hh(seed, 5) * 3), seed + 13);
    for (let i = 0; i < 4 + Math.floor(hh(seed, 6) * 3) && beasts.length < cap; i++) {
      const a = hh(seed, 20 + i) * TAU;
      const r = 3 + hh(seed, 30 + i) * 6;
      beasts.push({ kind: 'sheep', x: gx + Math.cos(a) * r, z: gz + Math.sin(a) * r, heading: hh(seed, 40 + i) * TAU, wander: 3.5, seed: seed + i * 2.9 });
    }
    for (let i = 0; i < 1 + (hh(seed, 7) < 0.5 ? 1 : 0); i++) {
      beasts.push({ kind: 'cow', x: gx - 5 + i * 3, z: gz + 5 - i * 2, heading: hh(seed, 50 + i) * TAU, wander: 4, seed: seed + 60 + i });
    }
  }
  if (green) counts.greenX = Math.round(green[0]), counts.greenZ = Math.round(green[1]);
  beasts.push(...fairBeasts);
  const herd = buildHerd(scene, beasts, {
    surfaceAt,
    clear: (x, z, r, kind) => clear(x, z, r, kind === 'hen' || kind === 'goose'
      ? { road: 0.35, foot: 0.25, door: 0.9, ignoreOcc: false }
      : { road: 0.6, foot: 0.4, door: 1.2, ignoreOcc: false }),
    extent: [EX, EZ],
  });
  if (herd) {
    herd.mesh.material = kit.detailMat;
    inp.shadows.casters.push(herd.mesh);
    inp.shadows.receivers.push(herd.mesh);
  }
  counts.animals = beasts.length;

  // --- RUTS AND PUDDLES ---------------------------------------------------------------
  const decals = buildRuts(scene, {
    layout, doors: inp.doors, field, surfaceAt, rural, market, centre: [mx, mz], seed,
    doorsteps: lots.filter((l) => l.door && l.trade !== 'none').map((l) => {
      const { nx, nz } = faceAxes(l, l.doorFace);
      return [l.door![0] + nx * 1.4, l.door![1] + nz * 1.4, l.idx] as [number, number, number];
    }),
  });
  if (decals.ruts) inp.shadows.receivers.push(decals.ruts);
  counts.rutMetres = decals.metres;
  counts.puddles = decals.puddles;

  // --- SMOKE --------------------------------------------------------------------------------
  const sources: SmokeSrc[] = [];
  for (const h of inp.hearths) {
    const lot = lotByIdx.get(h.lot);
    if (!lot) continue;
    const sched = schedOf(lot.trade);
    if (sched === 'none') continue;
    const kind: SmokeKind = h.chimney === 2 ? 'forge' : h.chimney === 1 ? 'chimney' : 'ridge';
    // A trade's second roof (a transept) never smokes twice.
    if (sources.some((s) => s.lot === h.lot && s.kind !== 'clamp' && s.kind !== 'kiln')) continue;
    sources.push({
      x: h.x, y: h.y, z: h.z, rx: h.rx, rz: h.rz, len: kind === 'ridge' ? Math.max(0, h.len - 1.2) : 0,
      // A forge's chimney only where the trade works a fire (a fletcher's
      // "industrial" chimney smokes as a house's); a burner's hut and a
      // potter's house keep a house's hearth (their clamp and kiln smoke
      // for themselves, below).
      kind: kind === 'forge' && (sched === 'house' || sched === 'always' || sched === 'kiln') ? 'chimney' : kind,
      sched: sched === 'always' || sched === 'kiln' ? 'house' : sched,
      lot: h.lot, seed: hh(h.lot, 3.3, seed * 0.01), level: 0, target: 0,
    });
  }
  for (const e of extraSmoke) {
    sources.push({ x: e.x, y: e.y, z: e.z, rx: 1, rz: 0, len: 0, kind: e.kind, sched: e.sched, lot: e.lot, seed: hh(e.lot, 7.1, seed * 0.01), level: 0, target: 0 });
  }
  const smoke = new SmokeField(scene, sources);
  counts.smokeSources = sources.length;

  // --- THE CLOCK -------------------------------------------------------------------------------
  // Everything above that changes with the hour is re-derived when the world
  // minute, the date or a setting changes — never on a timer. Motion (smoke
  // rising, a hen pecking) runs on real time, as the hearth's flicker does.
  let lastKey = '';
  let first = true;
  let serverMarketHours: { open_min: number; close_min: number; is_fair?: boolean; is_market_day?: boolean } | null = null;
  const rederive = (): void => {
    const dk = worldDateKey();
    const raw = worldMinute();
    // The day/night toggle parks the world at noon (atmosphere.resolve), and
    // everything here follows the light the player is shown.
    const minute = settings.current.dayNight ? (raw ?? 720) : 720;
    const hKey = serverMarketHours ? `${serverMarketHours.open_min}-${serverMarketHours.close_min}-${serverMarketHours.is_fair ? 1 : 0}-${serverMarketHours.is_market_day ? 1 : 0}` : '';
    const key = `${dk}|${minute}|${settings.current.dayNight}|${settings.current.weather}|${hKey}`;
    if (key === lastKey) return;
    lastKey = key;
    const day = dayOf(dk);
    const st = sunTimes(dk);
    const up = rising(dk);
    const bed = bedtime(dk);
    const dayLen = st.sunset - st.sunrise;
    // 1 at midwinter (~7.8 h of sun), 0 at midsummer (~16.5 h)
    const cold = Math.min(1, Math.max(0, (990 - dayLen) / (990 - 470)));
    const night = minute >= bed || minute < up;
    const dark = minute >= st.civil_dusk || minute < st.civil_dawn;
    const dayIdx = day?.index ?? 0;
    const sunday = day?.weekday === 0;
    // --- fires
    const block = Math.floor(minute / 90);
    for (const s of sources) {
      s.target = fireTarget(s, { minute, up, bed, sunrise: st.sunrise, sunset: st.sunset, cold, night, sunday, dayIdx, block });
      if (first) s.level = s.target;
    }
    first = false;
    smoke.wind = windOf(dk, inp.placeKey);
    // Seasonal market open window (server `market_hours` when served, else daylight fallback).
    const mktOpen = serverMarketHours ? serverMarketHours.open_min : Math.min(8 * 60 + 30, Math.max(7 * 60, Math.floor(st.civil_dawn) + 30));
    const mktClose = serverMarketHours ? serverMarketHours.close_min : Math.min(17 * 60 + 30, Math.floor(st.civil_dusk));
    const mktActiveDay = serverMarketHours
      ? !!(serverMarketHours.is_market_day || serverMarketHours.is_fair)
      : !!day && day.weekday === marketWeekday;
    // --- animals: out by day, penned by night (a dog keeps its doorstep)
    if (herd) {
      const marketOn = mktActiveDay && minute >= mktOpen && minute < mktClose;
      herd.setOut((b, i) => {
        if (b.market) return marketOn;
        if (b.pen) return true; // folded for the night where they stand
        if (b.kind === 'dogLying') return !dark || hh(i, 1) < 0.6;
        if (dark || night) return b.kind === 'horse' ? hh(i, dayIdx) < 0.25 && minute < bed : false;
        // up with the household: out a little after rising, in by dusk
        const jitter = hh(i, 2) * 50;
        return minute >= up + 20 + jitter && minute < st.sunset + 10 - jitter * 0.5;
      });
    }
    // --- the market day's goods
    if (fairMesh) {
      const on = mktActiveDay && minute >= mktOpen - 15 && minute < mktClose;
      fairMesh.setEnabled(on);
    }
    // --- the day's wet
    const w = effectiveWeather(pickWeather(inp.county));
    const wet = w.sky === 'rain' ? 0.6 + 0.4 * w.strength : w.sky === 'overcast' && sh01(`${dk}|${inp.placeKey}|damp`) < 0.4 ? 0.45 : 0;
    decals.setWet(wet);
  };
  rederive();

  scene.onBeforeRenderObservable.add(() => {
    rederive();
    const dt = Math.min(0.1, scene.getEngine().getDeltaTime() / 1000);
    const t = performance.now() / 1000;
    const st = atmosphereOf(scene)?.state ?? null;
    smoke.step(dt, t, st);
    herd?.step(t);
    decals.step(st);
  });

  // For the look bench and the console: what the town's life holds.
  Object.assign((scene.metadata ??= {}), { life: { counts, smoke, herd, sources } });
  counts.ms = Math.round(performance.now() - t0);
  console.info(`[settlement] life in ${counts.ms} ms: ${JSON.stringify(counts)}`);
  return {
    counts, occupied, benches: benchesPlaced, crossAt, permStocksAt,
    setPermStocksSuppressed: (s) => setPermStocksSuppressed(s, 0), wellsAt,
    setMarketHours: (h) => { serverMarketHours = h; rederive(); },
  };
}

// ===========================================================================
// SMOKE
// ===========================================================================

type SmokeKind = 'chimney' | 'forge' | 'ridge' | 'clamp' | 'kiln';

interface SmokeSrc {
  x: number;
  y: number;
  z: number;
  /** The ridge's direction and length (a ridge's haze spreads along it). */
  rx: number;
  rz: number;
  len: number;
  kind: SmokeKind;
  sched: Sched;
  lot: number;
  seed: number;
  /** 0..1 now, eased toward target on real time. */
  level: number;
  target: number;
}

interface PuffLook {
  puffs: number;
  life: number;
  rise: number;
  s0: number;
  s1: number;
  alpha: number;
  /** How sooty: multiplies the lit colour. */
  shade: number;
}

/**
 * A PLUME IS A COLUMN, NOT A NECKLACE. The first cut spaced a dozen round
 * puffs along a clean arc, rising fastest at the mouth where they were
 * smallest — and every plume in the town read as a string of beads. What
 * makes a column is OVERLAP: consecutive puffs must sit well inside one
 * another's soft radius all the way up. So there are enough of them, they
 * leave the mouth slowly (the gap between two puffs is the path's speed over
 * the count) and speed up as they swell, a puff's growth is front-loaded
 * (size ~ ph^0.75), and the texture is a soft bell with no plateau and no
 * rim. The check, per kind: the path's speed at the mouth, 0.35 x rise, over
 * `puffs`, is under a third of s0 (chimney 2.8 m/s / 20 = 0.14 m against
 * 0.28 m), and at the top the widest wind's drift over `puffs` is under a
 * third of s1.
 */
const PUFF: Record<SmokeKind, PuffLook> = {
  chimney: { puffs: 20, life: 13, rise: 8.5, s0: 0.85, s1: 4.6, alpha: 0.72, shade: 1.0 },
  forge: { puffs: 22, life: 14, rise: 10.5, s0: 1.1, s1: 5.4, alpha: 0.85, shade: 0.74 },
  ridge: { puffs: 12, life: 10, rise: 4, s0: 1.8, s1: 4.4, alpha: 0.32, shade: 1.04 },
  clamp: { puffs: 22, life: 16, rise: 8.5, s0: 1.6, s1: 6.0, alpha: 0.75, shade: 0.82 },
  kiln: { puffs: 20, life: 14, rise: 9.5, s0: 1.0, s1: 4.8, alpha: 0.8, shade: 0.78 },
};

interface FireClock {
  minute: number;
  up: number;
  bed: number;
  sunrise: number;
  sunset: number;
  cold: number;
  night: boolean;
  sunday: boolean;
  dayIdx: number;
  block: number;
}

/**
 * How hard a hearth is burning now, 0..1. A household's fire is lit at
 * rising and cooks the morning's food; at midday it may be let down (more
 * often in summer); it is built up for the evening meal and banked at
 * bedtime, when a few still show a thread of smoke. Each household rolls its
 * own state per hour and a half, so the town never switches as one.
 */
function fireTarget(s: SmokeSrc, c: FireClock): number {
  const roll = (salt: number) => hh(s.seed * 97.1 + salt, c.dayIdx * 0.37 + c.block * 1.91, salt * 0.11);
  const winter = 0.72 + 0.4 * c.cold;
  switch (s.sched) {
    case 'always':
      return 1;
    case 'smith': {
      const working = !c.sunday && c.minute >= c.up + 40 && c.minute < Math.max(c.sunset, 16 * 60);
      if (working) return 1;
      return c.night ? 0 : roll(1) < 0.4 ? 0.3 : 0;
    }
    case 'baker': {
      const baking = c.minute >= c.up - 150 && c.minute < 13 * 60;
      if (baking && !c.sunday) return 1;
      return c.night ? 0 : roll(2) < 0.35 ? 0.3 : 0;
    }
    case 'brewer': {
      const brewing = !c.sunday && c.minute >= c.up && c.minute < c.sunset;
      return brewing ? (roll(3) < 0.7 ? 0.85 : 0.35) : 0;
    }
    case 'kiln': {
      // a firing day, one in three: the kiln burns from morning into the night
      const firing = hh(s.seed, c.dayIdx * 0.71, 9) < 0.34;
      return firing && c.minute >= c.up + 60 && c.minute < c.bed ? 1 : 0;
    }
    case 'house': {
      if (c.night) return roll(4) < 0.22 ? 0.22 : 0;
      const morning = c.minute < c.up + 150;
      const evening = c.minute >= Math.min(c.sunset - 60, 17 * 60);
      const p = morning ? 0.9 : evening ? 0.85 : 0.35 + 0.35 * c.cold;
      if (roll(5) >= p) return 0;
      return Math.min(1, (morning || evening ? 1 : 0.6) * winter);
    }
    default:
      return 0;
  }
}

/** One wind per town per day: a bearing and a speed (m/s). */
function windOf(dk: string | null, place: string): { x: number; z: number; speed: number } {
  const a = sh01(`${dk}|${place}|wind`) * TAU;
  const speed = 0.25 + sh01(`${dk}|${place}|gust`) * 1.1;
  return { x: Math.cos(a), z: Math.sin(a), speed };
}

/** A soft cloudy puff: a few overlapping blobs, white; the instance colour
 *  tints it. Mips off (the churn rule). */
function puffTexture(scene: Scene): DynamicTexture {
  const name = 'tex:lifesmoke';
  const existing = scene.getTextureByName(name);
  if (existing) return existing as DynamicTexture;
  const size = 64;
  const tex = new DynamicTexture(name, { width: size, height: size }, scene, false);
  const g = tex.getContext() as CanvasRenderingContext2D;
  const img = g.createImageData(size, size);
  // A soft BELL, opaque only at its very centre and nothing by 0.46 of the
  // quad (no plateau, no rim: a plateau clamped to 1 was what gave every
  // puff a hard edge), broken by a slow cloudy noise so overlapping puffs
  // do not stack into rings.
  const cloud = (u: number, v: number): number => {
    let n = 0;
    let amp = 0.6;
    let f = 3;
    for (let o = 0; o < 3; o++) {
      const x = u * f;
      const y = v * f;
      const x0 = Math.floor(x);
      const y0 = Math.floor(y);
      const sx = x - x0;
      const sy = y - y0;
      const ex = sx * sx * (3 - 2 * sx);
      const ey = sy * sy * (3 - 2 * sy);
      const c = (i: number, j: number) => hh(i + o * 17, j + o * 31, 5.5);
      n += amp * ((c(x0, y0) * (1 - ex) + c(x0 + 1, y0) * ex) * (1 - ey) + (c(x0, y0 + 1) * (1 - ex) + c(x0 + 1, y0 + 1) * ex) * ey);
      amp *= 0.5;
      f *= 2;
    }
    return n / 1.05;
  };
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const u = (x + 0.5) / size;
      const v = (y + 0.5) / size;
      const r = Math.hypot(u - 0.5, v - 0.5) / 0.46;
      const bell = r >= 1 ? 0 : (1 - r * r) ** 2;
      const a = bell * (0.55 + 0.45 * cloud(u, v));
      const i = (y * size + x) * 4;
      img.data[i] = 255;
      img.data[i + 1] = 255;
      img.data[i + 2] = 255;
      img.data[i + 3] = Math.round(a * 255);
    }
  }
  g.putImageData(img, 0, 0);
  tex.update();
  tex.hasAlpha = true;
  return tex;
}

/** The column's shape along a puff's life, tabulated once (four powers a
 *  puff a frame was most of this layer's cost): at phase ph in [0, 1],
 *  ALPHA the fade in at the mouth and out as it thins, SIZE the swell
 *  (front-loaded), RISE slow out of the mouth then quicker, DRIFT the lean
 *  with the wind, most of it up top. */
const CURVE_N = 512;
const CURVE = (() => {
  const alpha = new Float32Array(CURVE_N + 1);
  const size = new Float32Array(CURVE_N + 1);
  const rise = new Float32Array(CURVE_N + 1);
  const drift = new Float32Array(CURVE_N + 1);
  for (let k = 0; k <= CURVE_N; k++) {
    const ph = k / CURVE_N;
    alpha[k] = smooth(0, 0.05, ph) * (1 - ph) ** 1.2;
    size[k] = ph ** 0.75;
    rise[k] = 0.35 * ph + 0.65 * ph ** 1.6;
    drift[k] = ph ** 1.8;
  }
  return { alpha, size, rise, drift };
})();

class SmokeField {
  readonly mesh: Mesh;
  private frame = 0;
  readonly buf: Float32Array;
  readonly cols: Float32Array;
  private readonly rot = new Matrix();
  wind = { x: 1, z: 0, speed: 0.8 };

  constructor(
    private readonly scene: Scene,
    private readonly sources: SmokeSrc[],
  ) {
    const m = MeshBuilder.CreatePlane('life:smoke', { size: 1 }, scene);
    m.isPickable = false;
    m.alwaysSelectAsActiveMesh = true;
    m.doNotSyncBoundingInfo = true;
    m.alphaIndex = 0;
    const mat = new StandardMaterial('mat:life:smoke', scene);
    mat.disableLighting = true;
    mat.diffuseColor = Color3.Black();
    mat.specularColor = Color3.Black();
    mat.emissiveColor = Color3.White();
    const tex = puffTexture(scene);
    mat.emissiveTexture = tex;
    mat.opacityTexture = tex;
    // COMBINE, never ADD: smoke over a bright sky is the rectangle trap
    // (weather.ts, wisps.ts) — and smoke is not a light.
    mat.alphaMode = Engine.ALPHA_COMBINE;
    mat.disableDepthWrite = true;
    mat.backFaceCulling = false;
    // Its colour (step) is a pale albedo under the hour's own light, exactly
    // what a lit surface is before the house grade — so it takes the grade
    // like every surface round it. Raw, it glowed over a dusk town.
    m.material = mat;
    const cap = Math.max(1, sources.reduce((a, s) => a + PUFF[s.kind].puffs, 0));
    this.buf = new Float32Array(cap * 16);
    this.cols = new Float32Array(cap * 4);
    m.thinInstanceSetBuffer('matrix', this.buf, 16, false);
    m.thinInstanceSetBuffer('color', this.cols, 4, false);
    m.thinInstanceCount = 0;
    m.setEnabled(false);
    this.mesh = m;
  }

  step(dt: number, t: number, st: import('./atmosphere').AtmosState | null): void {
    const cam = this.scene.activeCamera;
    if (!cam || this.sources.length === 0) return;
    // From a strategic height a puff is a few pixels and its drift sub-pixel
    // a frame: pose every other frame there (the herd does a fifth).
    this.frame++;
    const far = ((cam as unknown as { radius?: number }).radius ?? 0) > 240;
    if (far && this.frame % 2 === 1) {
      for (const s of this.sources) s.level += (s.target - s.level) * (1 - Math.exp(-dt / 2.5));
      return;
    }
    // Lit smoke: a pale, faintly blue albedo under what the sun, the sky
    // and the house's floor put on it. A volume is lit on its sun side at
    // any elevation, but a sun on the horizon lights it far less than a
    // high one (and the town round it is in shade then too).
    // Smoke scatters: it is lit by the whole sky dome as well as the sun,
    // and its albedo is high — over pale setts a darker grey would read as
    // a cloud's shadow crossing the square, not as smoke.
    let lr = 0.68;
    let lg = 0.71;
    let lb = 0.74;
    let night = 0;
    if (st) {
      const sunK = st.sunIntensity * (0.22 + 0.5 * Math.max(0, -st.sunDir.y));
      const skyK = st.skyIntensity * 1.6;
      lr = 0.82 * (st.sunColor.r * sunK + st.skyUp.r * skyK + st.ambient.r);
      lg = 0.83 * (st.sunColor.g * sunK + st.skyUp.g * skyK + st.ambient.g);
      lb = 0.86 * (st.sunColor.b * sunK + st.skyUp.b * skyK + st.ambient.b);
      night = st.night;
    }
    const nightAlpha = 1 - 0.65 * night;
    Matrix.FromQuaternionToRef(cam.absoluteRotation, this.rot);
    const R = this.rot.m;
    // camera right (row 0) and up (row 1) in the world
    const rx = R[0], ry = R[1], rz = R[2];
    const ux = R[4], uy = R[5], uz = R[6];
    const fx = R[8], fy = R[9], fz = R[10];
    const W = this.wind;
    let n = 0;
    const ease = 1 - Math.exp(-dt / 2.5);
    for (const s of this.sources) {
      s.level += (s.target - s.level) * ease;
      if (s.level < 0.01) continue;
      const L = PUFF[s.kind];
      // the column's lean this moment: the day's wind, gusting a little
      const gust = 1 + 0.25 * Math.sin(t * 0.11 + s.seed * 7) + 0.1 * Math.sin(t * 0.43 + s.seed * 3);
      for (let i = 0; i < L.puffs; i++) {
        const ph = (t / L.life + i / L.puffs + s.seed) % 1;
        const cyc = Math.floor(t / L.life + i / L.puffs + s.seed);
        const ci = (ph * CURVE_N) | 0;
        // fading in at the mouth, thinning as it grows
        const a = L.alpha * s.level * CURVE.alpha[ci] * nightAlpha;
        if (a < 0.003) continue;
        const size = L.s0 + (L.s1 - L.s0) * CURVE.size[ci];
        // Where along a ridge (or over a clamp) this puff rises: its own
        // place, evenly shared out, so a ridge breathes as one low sheet.
        const slot = (i * 0.618034 + s.seed) % 1;
        const spread = s.len > 0 ? (slot - 0.5) * s.len : s.kind === 'clamp' ? (slot - 0.5) * 1.8 : 0;
        const across = s.kind === 'clamp' ? (hh(i + 7, s.seed) - 0.5) * 1.4 : 0;
        // Slow out of the mouth, quicker as it swells (see PUFF): the gaps
        // stay inside the puffs all the way up.
        const rise = L.rise * CURVE.rise[ci];
        // bent over by the wind, most of the lean up top
        const drift = W.speed * L.life * 0.45 * gust * CURVE.drift[ci];
        // the column wavers as a whole — a slow wave travelling up it, a
        // function of height and time, never of the puff's index, so
        // neighbours move together — plus a little turbulence of its own
        const waver = Math.sin(t * 0.35 - ph * 4.2 + s.seed * 9) * (0.15 + 0.9 * ph);
        // one hash per puff per frame, three numbers out of it (this loop
        // runs over every puff in the town every frame)
        const r0 = hh(s.seed * 13 + i, cyc);
        const r1 = (r0 * 7.13) % 1;
        const r2 = (r0 * 13.7) % 1;
        const jl = (r0 - 0.5) * size * 0.22;
        const jv = (r1 - 0.5) * size * 0.18;
        const lat = waver + jl;
        const px = s.x + s.rx * spread - s.rz * across + W.x * drift - W.z * lat;
        const py = s.y + rise + jv;
        const pz = s.z + s.rz * spread + s.rx * across + W.z * drift + W.x * lat;
        // turned in the view plane, slowly, so the puffs are not all one way up
        const ang = s.seed * 17 + i * 1.9 + ph * 0.8;
        const ca = Math.cos(ang) * size;
        const sa = Math.sin(ang) * size;
        const o = n * 16;
        const B = this.buf;
        B[o] = rx * ca + ux * sa; B[o + 1] = ry * ca + uy * sa; B[o + 2] = rz * ca + uz * sa; B[o + 3] = 0;
        B[o + 4] = -rx * sa + ux * ca; B[o + 5] = -ry * sa + uy * ca; B[o + 6] = -rz * sa + uz * ca; B[o + 7] = 0;
        B[o + 8] = fx; B[o + 9] = fy; B[o + 10] = fz; B[o + 11] = 0;
        B[o + 12] = px; B[o + 13] = py; B[o + 14] = pz; B[o + 15] = 1;
        // sootier at the mouth, paling as it thins; a little lighter or
        // darker puff by puff, which is what gives a column its body
        const shade = (L.shade + (1 - L.shade) * ph * 0.6) * (0.93 + 0.14 * r2);
        const c = n * 4;
        this.cols[c] = Math.min(0.95, lr * shade);
        this.cols[c + 1] = Math.min(0.95, lg * shade);
        this.cols[c + 2] = Math.min(0.97, lb * shade * 1.02);
        this.cols[c + 3] = a;
        n++;
      }
    }
    if (n === 0) {
      this.mesh.setEnabled(false);
      return;
    }
    this.mesh.setEnabled(true);
    this.mesh.thinInstanceCount = n;
    this.mesh.thinInstanceBufferUpdated('matrix');
    this.mesh.thinInstanceBufferUpdated('color');
  }
}

// ===========================================================================
// ANIMALS — one mesh, posed on the CPU
// ===========================================================================

export type BeastKind = 'hen' | 'goose' | 'pig' | 'dog' | 'dogLying' | 'horse' | 'sheep' | 'cow';

export interface BeastSpec {
  kind: BeastKind;
  x: number;
  z: number;
  /** Facing, radians in the xz plane (atan2(dz, dx)). */
  heading: number;
  /** How far it wanders from home (0: it stays put and only moves its head). */
  wander: number;
  seed: number;
  tethered?: boolean;
  /** Kept inside a fold: its waypoints are drawn inside this rect. */
  pen?: { x: number; z: number; ux: number; uz: number; nx: number; nz: number; hw: number; hl: number };
  /** Only on the market day. */
  market?: boolean;
  lot?: number;
}

interface Beast extends BeastSpec {
  geo: P.AnimalGeo;
  /** Drawn a touch larger than life where life is too small to read. */
  scale: number;
  v0: number;
  nV: number;
  wps: [number, number][];
  period: number;
  move: number;
  out: boolean;
  collapsed: boolean;
}

interface HerdOpts {
  surfaceAt: (x: number, z: number) => number;
  clear: (x: number, z: number, r: number, kind: BeastKind) => boolean;
  extent: [number, number];
}

export interface Herd {
  mesh: Mesh;
  setOut(rule: (b: Beast, i: number) => boolean): void;
  step(t: number): void;
}

const BEAST_TIME: Record<BeastKind, { period: number; move: number; r: number }> = {
  hen: { period: 3.6, move: 0.38, r: 0.15 },
  goose: { period: 5.2, move: 0.4, r: 0.25 },
  pig: { period: 7, move: 0.3, r: 0.45 },
  dog: { period: 6, move: 0.45, r: 0.35 },
  dogLying: { period: 9, move: 0, r: 0.4 },
  horse: { period: 8, move: 0, r: 0.9 },
  sheep: { period: 10, move: 0.25, r: 0.45 },
  cow: { period: 12, move: 0.22, r: 0.8 },
};

function beastGeo(b: BeastSpec): P.AnimalGeo {
  const r = (k: number) => hh(b.seed, k, 3.3);
  switch (b.kind) {
    case 'hen':
      return P.henGeo(pick([[0.55, 0.34, 0.17], [0.86, 0.83, 0.76], [0.2, 0.17, 0.15], [0.66, 0.46, 0.25], [0.47, 0.3, 0.2]] as RGB[], r(1)));
    case 'goose':
      return P.gooseGeo(r(1) < 0.75 ? [0.88, 0.87, 0.83] : [0.56, 0.54, 0.5]);
    case 'pig':
      return P.pigGeo(pick([[0.62, 0.44, 0.37], [0.33, 0.25, 0.21], [0.55, 0.36, 0.26], [0.7, 0.55, 0.47]] as RGB[], r(1)));
    case 'dog':
    case 'dogLying': {
      const coat = pick([[0.42, 0.3, 0.2], [0.18, 0.16, 0.15], [0.6, 0.5, 0.36], [0.5, 0.48, 0.45], [0.66, 0.44, 0.25]] as RGB[], r(1));
      const patch: RGB = r(2) < 0.5 ? [0.85, 0.82, 0.76] : coat;
      return b.kind === 'dog' ? P.dogStandGeo(coat, patch) : P.dogLyingGeo(coat, patch);
    }
    case 'horse': {
      const coat = pick([[0.4, 0.25, 0.15], [0.55, 0.31, 0.16], [0.6, 0.6, 0.57], [0.14, 0.12, 0.11], [0.5, 0.4, 0.28]] as RGB[], r(1));
      const mane: RGB = coat[0] > 0.55 && coat[1] > 0.55 ? [0.8, 0.78, 0.74] : [0.1, 0.09, 0.08];
      const cloth: RGB | null = r(2) < 0.6 ? pick(P.DYES, r(3)) : null;
      return P.horseGeo(coat, mane, cloth);
    }
    case 'sheep':
      return P.sheepGeo(r(1) < 0.8 ? [0.84, 0.81, 0.72] : [0.46, 0.4, 0.34], r(2) < 0.6 ? [0.16, 0.14, 0.13] : [0.72, 0.68, 0.6]);
    case 'cow':
      return P.cowGeo(pick([[0.45, 0.28, 0.18], [0.56, 0.32, 0.18], [0.16, 0.14, 0.13], [0.62, 0.52, 0.38]] as RGB[], r(1)));
  }
}

export function buildHerd(scene: Scene, specs: BeastSpec[], o: HerdOpts): Herd | null {
  if (specs.length === 0) return null;
  const beasts: Beast[] = [];
  let nV = 0;
  const idx: number[] = [];
  const col: number[] = [];
  for (const s of specs) {
    const geo = beastGeo(s);
    const T = BEAST_TIME[s.kind];
    // waypoints: clear points about home (or inside its fold)
    const wps: [number, number][] = [[s.x, s.z]];
    if (s.pen) {
      const p = s.pen;
      for (let i = 0; i < 8; i++) {
        const u = (hh(s.seed, i + 1) - 0.5) * 2 * (p.hw - 0.3);
        const v = (hh(s.seed, i + 11) - 0.5) * 2 * (p.hl - 0.3);
        wps.push([p.x + p.ux * u + p.nx * v, p.z + p.uz * u + p.nz * v]);
      }
    } else if (s.wander > 0) {
      for (let i = 0; i < 14 && wps.length < 7; i++) {
        const a = hh(s.seed, i + 21) * TAU;
        const r = s.wander * (0.35 + 0.65 * hh(s.seed, i + 41));
        const x = s.x + Math.cos(a) * r;
        const z = s.z + Math.sin(a) * r;
        if (o.clear(x, z, T.r, s.kind)) wps.push([x, z]);
      }
    }
    // a home that is not itself clear (a flock scattered onto a lane) is
    // dropped in favour of its first clear waypoint; none at all: no beast
    if (!s.pen && s.wander > 0 && !o.clear(s.x, s.z, T.r, s.kind)) {
      wps.shift();
      if (wps.length === 0) continue;
    }
    const n = geo.pos.length / 3;
    for (const j of geo.idx) idx.push(nV + j);
    for (let i = 0; i < n; i++) col.push(geo.col[i * 4], geo.col[i * 4 + 1], geo.col[i * 4 + 2], 1);
    beasts.push({
      ...s, geo, v0: nV, nV: n, wps,
      scale: s.kind === 'hen' || s.kind === 'goose' ? 1.3 : s.kind === 'horse' || s.kind === 'cow' ? 1.0 : 1.12,
      period: T.period * (0.85 + hh(s.seed, 5) * 0.3),
      move: wps.length > 1 ? T.move : 0,
      out: true, collapsed: false,
    });
    nV += n;
  }
  if (beasts.length === 0) return null;
  const pos = new Float32Array(nV * 3);
  const nrm = new Float32Array(nV * 3);
  const mesh = new Mesh('life:animals', scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.colors = new Float32Array(col);
  vd.indices = nV > 65535 ? new Uint32Array(idx) : new Uint16Array(idx);
  vd.applyToMesh(mesh, true);
  mesh.isPickable = false;
  let y0 = Infinity;
  let y1 = -Infinity;
  for (const b of beasts) {
    const y = o.surfaceAt(b.x, b.z);
    y0 = Math.min(y0, y);
    y1 = Math.max(y1, y);
  }
  mesh.setBoundingInfo(new BoundingInfo(new Vector3(0, y0 - 2, 0), new Vector3(o.extent[0], y1 + 4, o.extent[1])));
  mesh.doNotSyncBoundingInfo = true;

  /** Heading of cycle k: toward that cycle's waypoint from the last one. */
  const wpOf = (b: Beast, k: number): [number, number] => b.wps[Math.floor(hh(b.seed * 13.7, k * 0.61, 5.1) * b.wps.length) % b.wps.length];
  const headingOf = (b: Beast, k: number, depth = 0): number => {
    const A = wpOf(b, k - 1);
    const B = wpOf(b, k);
    const d = Math.hypot(B[0] - A[0], B[1] - A[1]);
    if (d > 0.08) return Math.atan2(B[1] - A[1], B[0] - A[0]);
    if (depth > 2) return b.heading + (hh(b.seed, k, 7) - 0.5) * 1.2;
    return headingOf(b, k - 1, depth + 1) + (hh(b.seed, k, 8) - 0.5) * 0.8;
  };

  let frame = 0;
  const write = (b: Beast, x: number, y: number, z: number, heading: number, headPitch: number, tailYaw: number, bodyPitch: number, breathe: number): void => {
    const g = b.geo;
    // yaw in place()'s convention: local +x -> (cos h, sin h)
    const ch = Math.cos(heading);
    const shd = Math.sin(heading);
    const cb = Math.cos(bodyPitch);
    const sb = Math.sin(bodyPitch);
    const cp = Math.cos(headPitch);
    const sp = Math.sin(headPitch);
    const ct = Math.cos(tailYaw);
    const st = Math.sin(tailYaw);
    const [hx, hy] = g.pivotHead;
    const [tx, , tz] = g.pivotTail;
    const sc = b.scale;
    for (let i = 0; i < b.nV; i++) {
      let px = g.pos[i * 3];
      let py = g.pos[i * 3 + 1];
      let pz = g.pos[i * 3 + 2];
      let nx = g.nrm[i * 3];
      let ny = g.nrm[i * 3 + 1];
      let nz = g.nrm[i * 3 + 2];
      const part = g.part[i];
      if (part === 1) {
        // pitch about local z at the neck (negative: nose down)
        const dx = px - hx;
        const dy = py - hy;
        px = hx + dx * cp - dy * sp;
        py = hy + dx * sp + dy * cp;
        const nnx = nx * cp - ny * sp;
        ny = nx * sp + ny * cp;
        nx = nnx;
      } else if (part === 2) {
        const dx = px - tx;
        const dz = pz - tz;
        px = tx + dx * ct - dz * st;
        pz = tz + dx * st + dz * ct;
        const nnx = nx * ct - nz * st;
        nz = nx * st + nz * ct;
        nx = nnx;
      }
      py *= breathe;
      px *= sc;
      py *= sc;
      pz *= sc;
      // body pitch about local z at the origin
      const bx = px * cb - py * sb;
      const by = px * sb + py * cb;
      const bnx = nx * cb - ny * sb;
      const bny = nx * sb + ny * cb;
      // heading: local x -> (ch, shd), local z -> (-shd, ch)
      const o3 = (b.v0 + i) * 3;
      pos[o3] = x + bx * ch - pz * shd;
      pos[o3 + 1] = y + by;
      pos[o3 + 2] = z + bx * shd + pz * ch;
      nrm[o3] = bnx * ch - nz * shd;
      nrm[o3 + 1] = bny;
      nrm[o3 + 2] = bnx * shd + nz * ch;
    }
  };
  const collapse = (b: Beast): void => {
    for (let i = 0; i < b.nV; i++) {
      const o3 = (b.v0 + i) * 3;
      pos[o3] = b.x;
      pos[o3 + 1] = -500;
      pos[o3 + 2] = b.z;
    }
    b.collapsed = true;
  };

  const herd: Herd = {
    mesh,
    setOut(rule) {
      beasts.forEach((b, i) => {
        b.out = rule(b, i);
        if (!b.out && !b.collapsed) collapse(b);
      });
    },
    step(t) {
      // A strategic view (the camera far out) sees a hen as a pixel: pose
      // at a fifth of the rate there.
      frame++;
      const cam = scene.activeCamera as unknown as { radius?: number } | null;
      const far = (cam?.radius ?? 0) > 240;
      if (far && frame % 5 !== 0) return;
      for (const b of beasts) {
        if (!b.out) continue;
        b.collapsed = false;
        const tt = t / b.period + b.seed * 3.7;
        const k = Math.floor(tt);
        const f = tt - k;
        let x = b.x;
        let z = b.z;
        let heading = b.heading;
        let moving = false;
        if (b.move > 0 && b.wps.length > 1) {
          const A = wpOf(b, k - 1);
          const B = wpOf(b, k);
          const m = smooth(0, b.move, f);
          x = A[0] + (B[0] - A[0]) * m;
          z = A[1] + (B[1] - A[1]) * m;
          moving = f < b.move && Math.hypot(B[0] - A[0], B[1] - A[1]) > 0.08;
          const h1 = headingOf(b, k);
          const h0 = headingOf(b, k - 1);
          heading = h0 + angDiff(h0, h1) * smooth(0, Math.max(0.05, b.move * 0.35), f);
        } else {
          [x, z] = b.wps[0];
        }
        const y = o.surfaceAt(x, z) - 0.02;
        const idle = !moving;
        const ph = b.seed * 11.3;
        let head = 0;
        let tail = 0;
        let pitch = 0;
        let breathe = 1;
        let bob = 0;
        switch (b.kind) {
          case 'hen': {
            if (idle) {
              const peck = Math.max(0, Math.sin(t * 5.3 + ph)) ** 6;
              head = -1.0 * peck;
              pitch = -0.28 * peck;
            } else {
              bob = Math.abs(Math.sin(t * 14 + ph)) * 0.02;
            }
            break;
          }
          case 'goose': {
            const graze = idle && Math.sin(t * 0.7 + ph) > -0.2;
            head = graze ? -0.95 + Math.sin(t * 3.1 + ph) * 0.12 : Math.sin(t * 2.2 + ph) * 0.1;
            bob = moving ? Math.abs(Math.sin(t * 8 + ph)) * 0.015 : 0;
            break;
          }
          case 'pig': {
            head = idle ? -0.3 + Math.sin(t * 2.6 + ph) * 0.12 : -0.1;
            tail = Math.sin(t * 5 + ph) * 0.5;
            bob = moving ? Math.abs(Math.sin(t * 6 + ph)) * 0.02 : 0;
            break;
          }
          case 'dog': {
            head = idle ? -0.45 + Math.sin(t * 1.9 + ph) * 0.15 : 0.05;
            tail = Math.sin(t * 7 + ph) * 0.45;
            bob = moving ? Math.abs(Math.sin(t * 9 + ph)) * 0.025 : 0;
            break;
          }
          case 'dogLying': {
            breathe = 1 + Math.sin(t * 2.4 + ph) * 0.025;
            const lift = Math.sin(t * 0.21 + ph) > 0.7 ? 0.25 : 0;
            head = -0.12 + lift + Math.sin(t * 0.5 + ph) * 0.04;
            tail = Math.sin(t * 0.13 + ph) > 0.85 ? Math.sin(t * 6 + ph) * 0.35 : 0;
            break;
          }
          case 'horse': {
            // weight shifting, the head dropping to nose the ground and
            // coming up again, the tail at the flies
            const down = smooth(0.2, 0.8, Math.sin(t * 0.22 + ph) * 0.5 + 0.5);
            head = -0.75 * down + Math.sin(t * 1.1 + ph) * 0.04;
            tail = Math.sin(t * 1.6 + ph) * (Math.sin(t * 0.3 + ph) > 0.3 ? 0.35 : 0.06);
            x += Math.sin(t * 0.17 + ph) * 0.04;
            break;
          }
          case 'sheep': {
            const graze = idle && Math.sin(t * 0.33 + ph) > -0.45;
            head = graze ? -0.9 + Math.sin(t * 2.3 + ph) * 0.06 : 0.1;
            bob = moving ? Math.abs(Math.sin(t * 7 + ph)) * 0.015 : 0;
            break;
          }
          case 'cow': {
            const graze = idle && Math.sin(t * 0.19 + ph) > -0.4;
            head = graze ? -0.7 + Math.sin(t * 1.3 + ph) * 0.05 : 0.05;
            tail = Math.sin(t * 1.2 + ph) * 0.3;
            break;
          }
        }
        write(b, x, y + bob, z, heading, head, tail, pitch, breathe);
      }
      mesh.updateVerticesData(VertexBuffer.PositionKind, pos, false, false);
      mesh.updateVerticesData(VertexBuffer.NormalKind, nrm, false, false);
    },
  };
  // first pose, so a frame before the clock is read is not a heap at 0,0
  herd.step(0);
  return herd;
}

// ===========================================================================
// RUTS AND PUDDLES — decals draped on the drawn ground
// ===========================================================================

interface RutOpts {
  layout: SettlementLayout;
  doors: Record<string, [number, number]>;
  field: GroundField;
  surfaceAt: (x: number, z: number) => number;
  rural: boolean;
  market: LayoutBuilding | null;
  centre: [number, number];
  seed: number;
  /** Doorsteps where rain stands (x, z, lot). */
  doorsteps: [number, number, number][];
}

interface Decals {
  ruts: Mesh | null;
  metres: number;
  puddles: number;
  setWet(w: number): void;
  step(st: import('./atmosphere').AtmosState | null): void;
}

function buildRuts(scene: Scene, o: RutOpts): Decals {
  const { layout, field, surfaceAt } = o;
  // The lanes as the ground draws them: the welded network, chained and
  // corner-rounded exactly as settlementLand lays it, so a rut runs down the
  // middle of the lane the player sees.
  const roads = settlementRoads(layout, o.doors);
  const chains = buildChains(roads, junctionStops(roads)).map((c) => ({ ...c, pts: chaikin(c.pts) }));
  const lenOf = (pts: [number, number][]) => pts.reduce((a, p, i) => (i ? a + Math.hypot(p[0] - pts[i - 1][0], p[1] - pts[i - 1][1]) : 0), 0);
  const [cx, cz] = o.market ? [o.market.x, o.market.z] : o.centre;
  const distTo = (pts: [number, number][]) => Math.min(...pts.map((p) => Math.hypot(p[0] - cx, p[1] - cz)));
  // THE MAIN STREET: the great roads where there are any; a village's
  // longest lanes through its middle otherwise.
  const rank = (t: string) => (t === 'kings_road' ? 0 : t === 'arterial' ? 1 : t === 'street' ? 2 : 3);
  const cands = chains
    .map((c) => ({ ...c, len: lenOf(c.pts), near: distTo(c.pts) }))
    .filter((c) => c.len > 18)
    .filter((c) => (o.rural ? c.near < 110 : rank(c.type) <= 1 || (rank(c.type) === 2 && c.near < 90)));
  cands.sort((a, b) => rank(a.type) - rank(b.type) || a.near - b.near || b.len - a.len);
  const budget = o.rural ? 700 : 1400;
  const chosen: typeof cands = [];
  let total = 0;
  for (const c of cands) {
    if (total > budget) break;
    if (o.rural && rank(c.type) === 3 && chosen.filter((x) => rank(x.type) === 3).length >= 6) continue;
    chosen.push(c);
    total += c.len;
  }

  const pos: number[] = [];
  const col: number[] = [];
  const idx: number[] = [];
  const pPos: number[] = [];
  const pCol: number[] = [];
  const pIdx: number[] = [];
  let metres = 0;
  let puddles = 0;
  const LIFT = 0.035;
  const puddle = (x: number, z: number, ax: number, az: number, ra: number, rb: number): void => {
    // an ellipse (ra along (ax, az), rb across), a soft rim
    const seg = 12;
    const base = pPos.length / 3;
    pPos.push(x, surfaceAt(x, z) + LIFT + 0.004, z);
    pCol.push(1, 1, 1, 1);
    for (const [ring, alpha] of [[0.72, 0.95], [1, 0]] as const) {
      for (let i = 0; i < seg; i++) {
        const a = (i / seg) * TAU;
        const wob = 0.85 + 0.3 * hh(x * 3.1 + i, z * 1.7 + ring);
        const u = Math.cos(a) * ra * ring * wob;
        const v = Math.sin(a) * rb * ring * wob;
        const px = x + ax * u - az * v;
        const pz = z + az * u + ax * v;
        pPos.push(px, surfaceAt(px, pz) + LIFT + 0.004, pz);
        pCol.push(1, 1, 1, alpha);
      }
    }
    for (let i = 0; i < seg; i++) {
      const j = (i + 1) % seg;
      const i0 = base + 1 + i;
      const j0 = base + 1 + j;
      const i1 = base + 1 + seg + i;
      const j1 = base + 1 + seg + j;
      pIdx.push(base, j0, i0);
      pIdx.push(i0, j0, j1, i0, j1, i1);
    }
    puddles++;
  };
  for (const ch of chosen) {
    const paved = (x: number, z: number) => field.cob[Math.min(field.H - 1, Math.floor(z / field.texel)) * field.W + Math.min(field.W - 1, Math.floor(x / field.texel))] < 0;
    // resample the chain every metre
    const pts = ch.pts;
    const stations: { x: number; z: number; tx: number; tz: number; s: number }[] = [];
    let s = 0;
    for (let i = 0; i < pts.length - 1; i++) {
      const [ax, az] = pts[i];
      const [bx, bz] = pts[i + 1];
      const L = Math.hypot(bx - ax, bz - az);
      if (L < 1e-6) continue;
      const tx = (bx - ax) / L;
      const tz = (bz - az) / L;
      for (let d = i === 0 ? 0 : 1 - (s % 1 || 1); d < L; d += 1) {
        stations.push({ x: ax + tx * d, z: az + tz * d, tx, tz, s: s + d });
      }
      s += L;
    }
    if (stations.length < 4) continue;
    const gauge = ch.type === 'track' ? 0.62 : 0.72;
    const k = ch.pts[0][0] * 0.13 + ch.pts[0][1] * 0.71;
    for (const side of [-1, 1]) {
      let prev: number[] | null = null;
      for (let i = 0; i < stations.length; i++) {
        const st = stations[i];
        const nx = -st.tz;
        const nz = st.tx;
        const g = gauge + (Math.sin(st.s * 0.11 + k) * 0.5 + Math.sin(st.s * 0.037 + k * 2) * 0.5) * 0.08;
        const px = st.x + nx * g * side;
        const pz = st.z + nz * g * side;
        const cob = paved(px, pz);
        const fadeEnds = smooth(0, 4, st.s) * smooth(0, 4, s - st.s);
        const broken = 0.45 + 0.55 * (Math.sin(st.s * 0.53 + k + side) * 0.5 + 0.5) * (Math.sin(st.s * 0.19 + k * 3) * 0.5 + 0.5);
        const a = (cob ? 0.6 : 0.78) * fadeEnds * broken;
        const half = 0.22;
        const ids: number[] = [];
        for (const [off, al] of [[-half, 0], [0, a], [half, 0]] as const) {
          const vx = px + nx * off;
          const vz = pz + nz * off;
          ids.push(pos.length / 3);
          pos.push(vx, surfaceAt(vx, vz) + LIFT, vz);
          // wet earth in the rut: darker than the lane's dust
          col.push(0.22, 0.17, 0.13, al);
        }
        if (prev) {
          idx.push(prev[0], ids[0], ids[1], prev[0], ids[1], prev[1]);
          idx.push(prev[1], ids[1], ids[2], prev[1], ids[2], prev[2]);
        }
        prev = ids;
        // standing water where the rut dips (a local low along it)
        if (i > 2 && i < stations.length - 3 && hh(k + side, i, 13) < 0.16) {
          const here = surfaceAt(px, pz);
          const before = surfaceAt(stations[i - 2].x + nx * g * side, stations[i - 2].z + nz * g * side);
          const after = surfaceAt(stations[i + 2].x + nx * g * side, stations[i + 2].z + nz * g * side);
          // the rut's own low spots, and now and then a long one on the flat
          if ((here <= before + 0.02 && here <= after + 0.02) || hh(k, i, 17) < 0.25) {
            puddle(px, pz, st.tx, st.tz, 0.8 + hh(i, k) * 1.1, 0.3 + hh(k, i) * 0.25);
          }
        }
      }
      metres += stations.length;
    }
  }
  // water standing on some doorsteps too
  for (const [x, z, lot] of o.doorsteps) {
    if (hh(lot, 17, o.seed) > 0.3) continue;
    const a = hh(lot, 19) * TAU;
    puddle(x, z, Math.cos(a), Math.sin(a), 0.7 + hh(lot, 21) * 0.6, 0.4 + hh(lot, 23) * 0.3);
  }

  const mk = (name: string, p: number[], c: number[], ix: number[]): Mesh | null => {
    if (ix.length === 0) return null;
    const m = new Mesh(name, scene);
    const vd = new VertexData();
    vd.positions = p;
    vd.colors = c;
    vd.indices = ix;
    const n: number[] = [];
    VertexData.ComputeNormals(p, ix, n);
    vd.normals = n;
    vd.applyToMesh(m, false);
    m.hasVertexAlpha = true;
    m.isPickable = false;
    return m;
  };
  const ruts = mk('life:ruts', pos, col, idx);
  if (ruts) {
    const mat = new StandardMaterial('mat:life:ruts', scene);
    mat.diffuseColor = Color3.White();
    mat.specularColor = Color3.Black();
    // the house's ambient floor, as the terrain takes it (SettlementTier)
    mat.ambientColor = Color3.White();
    mat.maxSimultaneousLights = 8;
    mat.disableDepthWrite = true;
    mat.zOffset = -2;
    // a decal is seen from above whichever way its strip was wound
    mat.backFaceCulling = false;
    ruts.material = mat;
    ruts.alphaIndex = 0;
  }
  const pools = mk('life:puddles', pPos, pCol, pIdx);
  let pmat: StandardMaterial | null = null;
  if (pools) {
    pmat = new StandardMaterial('mat:life:puddles', scene);
    pmat.disableLighting = true;
    pmat.diffuseColor = Color3.Black();
    pmat.specularColor = Color3.Black();
    pmat.emissiveColor = new Color3(0.5, 0.55, 0.6);
    pmat.disableDepthWrite = true;
    pmat.zOffset = -3;
    pmat.backFaceCulling = false;
    pmat.imageProcessingConfiguration = rawImageProcessing();
    pools.material = pmat;
    pools.alphaIndex = 1;
    pools.setEnabled(false);
  }
  let wet = 0;
  return {
    ruts,
    metres,
    puddles,
    setWet(w: number) {
      wet = w;
      if (pools) pools.setEnabled(w > 0.01);
      if (pmat) pmat.alpha = Math.min(1, w);
      // a wet rut is a darker rut
      const m = ruts?.material as StandardMaterial | undefined;
      if (m) m.diffuseColor.set(1 - 0.35 * w, 1 - 0.35 * w, 1 - 0.3 * w);
    },
    step(st) {
      if (!pmat || wet <= 0.01 || !st) return;
      // standing water shows the sky: its zenith looked at from a slant,
      // taking the horizon's colour — the brightest thing in a wet street by
      // day, a dull gleam at dusk, near black at night
      // (silvered toward grey: a puddle under rain is ruffled, and the
      // zenith's blue would paint it on)
      const k = 0.78;
      const r = st.zenith.r * 0.3 + st.horizon.r * 0.7;
      const g = st.zenith.g * 0.3 + st.horizon.g * 0.7;
      const b = st.zenith.b * 0.3 + st.horizon.b * 0.7;
      const y = (r + g + b) / 3;
      pmat.emissiveColor.set((r * 0.6 + y * 0.4) * k, (g * 0.6 + y * 0.4) * k, (b * 0.6 + y * 0.4) * k);
    },
  };
}
