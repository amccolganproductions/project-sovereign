import { Matrix, type Mesh, MeshBuilder, type Scene } from '@babylonjs/core';
import type { LayoutBuilding, SettlementLayout } from '../net/BackendAPI';
import type { EstateHamlet } from '../world/wild/estateWorks';
import type { NatureSpecies } from './natureTrees';
import type { OutdoorLight } from './settlementGlow';
import { settlementKit } from './settlementKit';
import { GroundField, type GroundRect, rectDistance, valueNoise } from './settlementGround';
import { createFlag } from './settlementMeshes';
import { moatSdf, moatShape } from './castleMoat';
import { layPlotsSteps, palisadeClear, palisadeSegs } from './settlementPlots';
import {
  Baker,
  GALLOWS_DECK_Y,
  type Geo,
  STOCKS_SEAT_Y,
  gallowsGeo,
  pilloryGeo,
  place as placeGeo,
  stocksGeo,
  whippingPostGeo,
} from './settlementLifeProps';
import {
  createAwning,
  createBarrel,
  createBush,
  createCart,
  createConifer,
  createCrown,
  createCrownShadow,
  createHaystack,
  createHurdle,
  createProduce,
  createStallFrame,
  createTrunk,
  createWoodpile,
} from './settlementProps';

/**
 * THE SETTLEMENT'S DRESSING — trees and copses, bushes and hedge fragments,
 * wattle-fenced kitchen gardens, woodpiles, barrels, carts, haystacks, the
 * market's stalls and a castle's garden beds. One thin-instanced source per
 * kind (settlementProps.ts), every one drawn with the kit's detail material.
 *
 * PLACEMENT LAWS (each is a bug a player would meet):
 *
 * - Deterministic. Everything is a hash of lot indices and positions, never
 *   Math.random: the same town looks the same on every visit.
 * - Never on a road: the ground field's distance to the nearest lane or
 *   paving (GroundField.roadAt) must clear the item's radius plus a margin
 *   (1.2 m for anything free-standing) — the street life walks those lanes.
 * - Never in front of a door: 2 m clear of every payload door, plus radius.
 * - Never inside a footprint: the field's footprint distance must clear the
 *   radius (props that lean ON a wall — a woodpile, a water butt — ask for
 *   exactly their own standoff and no more).
 * - Never on another piece of dressing: a coarse occupancy grid.
 * - Never pickable. The ground and the one building mesh own every click;
 *   a pickable tree would steal "Walk here" from the grass under it.
 *
 * Load cost is linear in lots and candidates (a few ms on the largest town;
 * SettlementTier logs it), and the triangle cost is capped: a town plants
 * at most a few hundred trees of ~150 triangles.
 */

export interface DressingInput {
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
  /** The bailey's hull (castle grounds with a curtain), for "outside". */
  bailey: [number, number][] | null;
  /** Stand the settlement's OUTDOOR LIGHTS (the room-lighting epic): a
   *  lantern by a tavern's door, braziers at the town's gates and its
   *  market, a lamp at the church door, a lantern on a few great houses; in
   *  a village a lantern at the alehouse and a brazier on the green; in a
   *  castle's template bailey two braziers. Their iron is drawn here and
   *  they come back as `lights` (settlementGlow.installOutdoorLights burns
   *  them). The settlement tier's own; off, nothing changes. */
  outdoorLights?: boolean;
  /** (PLAN_CT2 R1) In a castle's river (its channel and the bank's lip): no tree or bush of the grounds' own.
   *  (T5b) Nor any prop: a rick, a woodpile, a cart. */
  wet?: (x: number, z: number) => boolean;
  /** (PLAN_CT2 T5b) A town on the open-country renderer: its trees come back as `wildTrees` for wild's kit to draw
   *  in their season (in leaf in June, bare in January), and the land outside it is the server's (its woods). */
  wildTrees?: boolean;
  /** (PLAN_CT2 D1) Every door as drawn (settlementBuildings.drawnDoors): no prop stands in the apron before it. */
  aprons?: readonly DoorApron[];
}

/** (PLAN_CT2 D1) A drawn door's sill (its outer edge), outward normal and width. */
export interface DoorApron {
  x: number;
  z: number;
  nx: number;
  nz: number;
  w?: number;
}

/** (PLAN_CT2 D1, af85b325: "Are there logs blocking the door?") A door's APRON: DOOR_APRON_M deep from its sill, its
 *  width and a metre either side. Whether a prop of radius r at (x, z) stands in any of `aprons`. */
const DOOR_APRON_M = 4.0;
export function inDoorApron(aprons: readonly DoorApron[], x: number, z: number, r: number): boolean {
  for (const d of aprons) {
    const [dx, dz] = [x - d.x, z - d.z];
    if (Math.abs(dx) > DOOR_APRON_M + 4 + r || Math.abs(dz) > DOOR_APRON_M + 4 + r) continue;
    const out = dx * d.nx + dz * d.nz;
    if (out > -r && out < DOOR_APRON_M + r && Math.abs(dz * d.nx - dx * d.nz) < (d.w ?? 1.2) / 2 + 1 + r) return true;
  }
  return false;
}

/** A market stall as stood: its middle on the ground and its yaw. In the
 *  stall's own frame (`stallPoint`) local +z is the CUSTOMERS' side (the
 *  counter at z 0.3..0.92, the wares on it), local -z the back shelf
 *  (z -0.84..-0.4): a seller stands between the two, facing +z. */
export interface StallSpot {
  x: number;
  z: number;
  yaw: number;
}

/** A point in a stall's own frame, in world (x, z): the same turn the
 *  dressing stands the stall's frame, awning, wares and barrels by. */
export function stallPoint(st: StallSpot, lx: number, lz: number): [number, number] {
  const c = Math.cos(st.yaw);
  const s = Math.sin(st.yaw);
  return [st.x + lx * c + lz * s, st.z - lx * s + lz * c];
}

/** World (x, z) into a stall's own frame: the inverse of stallPoint. */
export function stallLocal(st: StallSpot, x: number, z: number): [number, number] {
  const c = Math.cos(st.yaw);
  const s = Math.sin(st.yaw);
  const dx = x - st.x;
  const dz = z - st.z;
  return [dx * c - dz * s, dx * s + dz * c];
}

export interface MarketStallVisual {
  id?: string; x: number; z: number; yaw: number; open: boolean;
  banner?: { field: readonly [number, number, number]; charge: readonly [number, number, number] } | null;
}

export interface DressingOutput {
  casters: Mesh[];
  receivers: Mesh[];
  counts: Record<string, number>;
  /** The outdoor lights stood (inp.outdoorLights), world space. */
  lights: OutdoorLight[];
  stalls: StallSpot[];
  stallMeshes: Mesh[];
  stallWaresMesh: Mesh;
  stallWareOwner: number[];
  syncMarketStalls(serverStalls: readonly MarketStallVisual[] | null, openDefault?: boolean): void;
  /** (T5b, inp.wildTrees) The yards', gardens' and hedgerows' trees, for wild to draw (BuiltGround.trees). */
  wildTrees: { sp: NatureSpecies; x: number; z: number; h: number }[];
}

const DEG = Math.PI / 180;
type RGB = readonly [number, number, number];

/** Integer-free hash to 0..1 of a few numbers. */
function hh(a: number, b: number, c = 0): number {
  const n = Math.sin(a * 12.9898 + b * 78.233 + c * 37.719) * 43758.5453;
  return n - Math.floor(n);
}

class Bucket {
  readonly mats: number[] = [];
  readonly cols: number[] = [];
  constructor(
    readonly mesh: Mesh,
    readonly colored: boolean,
  ) {
    mesh.isPickable = false;
  }
  /** Upright, turned by yaw, scaled per axis, base at (x, y, z). */
  put(x: number, y: number, z: number, yaw: number, sx: number, sy: number, sz: number, col?: RGB): void {
    const c = Math.cos(yaw);
    const s = Math.sin(yaw);
    this.mats.push(c * sx, 0, -s * sx, 0, 0, sy, 0, 0, s * sz, 0, c * sz, 0, x, y, z, 1);
    if (this.colored) {
      const k = col ?? [1, 1, 1];
      this.cols.push(k[0], k[1], k[2], 1);
    }
  }
  get count(): number {
    return this.mats.length / 16;
  }
  commit(dynamic = false): void {
    if (this.mats.length === 0) {
      this.mesh.setEnabled(false);
      return;
    }
    this.mesh.thinInstanceSetBuffer('matrix', new Float32Array(this.mats), 16, !dynamic);
    if (this.colored) this.mesh.thinInstanceSetBuffer('color', new Float32Array(this.cols), 4, !dynamic);
  }
}

// Colours: albedo-like, tuned under the house grade.
const LEAF: RGB[] = [
  [0.25, 0.35, 0.14],
  [0.21, 0.31, 0.13],
  [0.29, 0.37, 0.15],
  [0.27, 0.33, 0.12], // oak, going olive
  [0.32, 0.36, 0.14], // a yellowing ash
  [0.2, 0.3, 0.16], // bluer, a lime
];
const PINE: RGB[] = [
  [0.14, 0.24, 0.14],
  [0.16, 0.27, 0.16],
  [0.12, 0.22, 0.13],
];
const BUSH: RGB[] = [
  [0.26, 0.36, 0.14],
  [0.3, 0.39, 0.16],
  [0.24, 0.33, 0.14],
  [0.31, 0.35, 0.15], // hawthorn, duller
];
const AWNING: RGB[] = [
  [0.62, 0.2, 0.16], // madder
  [0.22, 0.32, 0.52], // woad
  [0.8, 0.64, 0.22], // weld
  [0.32, 0.44, 0.24], // green
  [0.84, 0.79, 0.67], // undyed linen
  [0.52, 0.36, 0.24], // walnut
];
const PRODUCE: RGB[] = [
  [0.62, 0.14, 0.09], // apples
  [0.36, 0.5, 0.2], // cabbages
  [0.78, 0.56, 0.26], // onions
  [0.7, 0.5, 0.28], // loaves
  [0.82, 0.76, 0.66], // turnips
  [0.6, 0.62, 0.64], // fish
  [0.45, 0.2, 0.3], // plums
];
const VEG: RGB[] = [
  [0.3, 0.46, 0.2],
  [0.36, 0.5, 0.24],
  [0.26, 0.4, 0.2],
];
const HAY: RGB[] = [
  [0.66, 0.56, 0.34],
  [0.61, 0.52, 0.32],
  [0.55, 0.5, 0.37], // weathered
];

const pick = <T>(list: readonly T[], roll: number): T => list[Math.min(list.length - 1, Math.floor(roll * list.length))];

const isBarnish = (n: string) => /stable|granary|storehouse|barn|mill|farm|woodcutter|charcoal|warehouse|kennel/i.test(n);
const isTrade = (n: string) => /tavern|inn\b|brew|cooper|bakery|tanner|potter|smith|forge|storehouse|granary|kitchen|fish/i.test(n);
const isFarm = (n: string) => /farm|barn|stable|shepherd|granary/i.test(n);

export function buildSettlementDressing(inp: DressingInput): DressingOutput {
  const steps = buildSettlementDressingSteps(inp);
  for (;;) {
    const r = steps.next();
    if (r.done) return r.value;
  }
}

/** buildSettlementDressing a section at a time (12-02): a town's backdrop round a house (castleBackdrop) spreads it
 *  over frames (each step's meshes collected as it runs). buildSettlementDressing drains it at once, as ever. */
export function* buildSettlementDressingSteps(inp: DressingInput): Generator<void, DressingOutput> {
  const { scene, layout, field, groundAt } = inp;
  const kit = settlementKit(scene);
  const mat = kit.detailMat;
  const src = (m: Mesh, colored: boolean, leafy = false) => {
    // Broadleaf crowns and bushes stand BARE under lying snow (the kit's
    // foliage material); everything else on the detail material.
    m.material = leafy ? kit.foliageMat : mat;
    return new Bucket(m, colored);
  };
  const trunks = src(createTrunk(scene, 'dress:trunks'), false);
  const crowns = src(createCrown(scene, 'dress:crowns'), true, true);
  // Shadow-only (see createCrownShadow): a layer the camera does not have.
  const crownShadows = src(createCrownShadow(scene, 'dress:crownShadows'), false);
  crownShadows.mesh.layerMask = 0x10000000;
  const bushes = src(createBush(scene, 'dress:bushes'), true, true);
  const conifers = src(createConifer(scene, 'dress:conifers'), true);
  const hurdles = src(createHurdle(scene, 'dress:hurdles'), false);
  const woodpiles = src(createWoodpile(scene, 'dress:woodpiles'), false);
  const barrels = src(createBarrel(scene, 'dress:barrels'), false);
  const carts = src(createCart(scene, 'dress:carts'), false);
  const hay = src(createHaystack(scene, 'dress:haystacks'), true);
  const stalls = src(createStallFrame(scene, 'dress:stalls'), false);
  const awnings = src(createAwning(scene, 'dress:awnings'), true);
  const produce = src(createProduce(scene, 'dress:produce'), true);
  // Dedicated market-stall wares bucket (never toggles garden `produce`!).
  const stallWares = src(createProduce(scene, 'dress:stallWares'), true);
  const stallWareOwner: number[] = [];

  const EX = inp.extentX;
  const EZ = inp.extentZ;
  const seed = (layout.seed | 0) % 100000;

  // --- occupancy ------------------------------------------------------------
  const OW = Math.ceil(EX);
  const OH = Math.ceil(EZ);
  const occ = new Uint8Array(OW * OH);
  const occupied = (x: number, z: number, r: number): boolean => {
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

  // --- doors ----------------------------------------------------------------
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
  // (PLAN_CT2 R7, the user on ct02: "That garden on the right is falling into the ditch") nothing of a yard's, a
  // garden's or a plot's stands within 2 m of a moat's or a ditch's lip (3 m: its rounding over the lip), nor on a
  // cut: the ground falling or rising more than about 0.3 in 1 within 2.5 m, or a ditch's depth within 4.5 m
  const moatSh = moatShape(layout);
  const pal = palisadeSegs(layout);
  const onCut = (x: number, z: number, r = 0): boolean => {
    if (moatSh && moatSdf(moatSh, x, z) > -(3 + r)) return true;
    const y = groundAt(x, z);
    for (const [d, lim] of [[r + 2.5, 0.3 * (r + 2.5) + 0.15], [r + 4.5, 0.3 * (r + 4.5) + 0.3]]) {
      for (let i = 0; i < 8; i++) {
        const a = i * (Math.PI / 4);
        if (Math.abs(groundAt(x + Math.cos(a) * d, z + Math.sin(a) * d) - y) > lim) return true;
      }
    }
    return false;
  };
  const clear = (x: number, z: number, r: number, o: ClearOpts = {}): boolean => {
    if (x < r + 2 || z < r + 2 || x > EX - r - 2 || z > EZ - r - 2) return false;
    if (field.roadAt(x, z) < r + (o.road ?? 1.2)) return false;
    if (field.footAt(x, z) < r + (o.foot ?? 0.8)) return false;
    if (nearDoor(x, z, r + (o.door ?? 2.0))) return false;
    if (inp.aprons && inDoorApron(inp.aprons, x, z, r)) return false;
    if (inp.hasCoast && groundAt(x, z) < 1.5) return false;
    if (inp.wet?.(x, z)) return false;
    if (!o.ignoreOcc && occupied(x, z, r)) return false;
    if (onCut(x, z, Math.min(r, 1.5))) return false;
    // (the user on castle_town5, 11-19) nothing of a garden's, a yard's or a tree stands under a castle's palisade or
    // on its walk: a kitchen garden that would is tried on another side of its house, else the house has none
    if (!palisadeClear(pal, x, z, r)) return false;
    return true;
  };
  /** Base height for an item of radius r: the lowest ground under it, a
   *  little buried, so a foot on a slope never floats. */
  const baseY = (x: number, z: number, r: number): number => {
    let y = groundAt(x, z);
    if (r > 0.4) {
      y = Math.min(y, groundAt(x + r, z), groundAt(x - r, z), groundAt(x, z + r), groundAt(x, z - r));
    }
    return y - 0.06;
  };

  yield;
  // --- trees ----------------------------------------------------------------
  // Two pools, so the woods at the edge can never starve the yards of their
  // fruit trees (the yards are planted first either way).
  const pool = {
    yard: inp.isCastle ? 6 : inp.rural ? 110 : 150,
    wood: inp.isCastle ? 150 : inp.rural ? 340 : 400,
    hedge: inp.isCastle ? 0 : inp.rural ? 60 : 40,
  };
  let treesLeft = 0;
  // (T5b) on wild: where each tree stands is the dressing's, its look and season wild's kit's
  const wildTrees: DressingOutput['wildTrees'] = [];
  const broadleaf = (x: number, z: number, k: number, small = false): boolean => {
    if (treesLeft <= 0) return false;
    const th = small ? 1.5 + hh(k, 1) * 0.6 : 2.1 + hh(k, 1) * 1.1;
    const cs = small ? 1.35 + hh(k, 2) * 0.55 : 2.2 + hh(k, 2) * 1.3;
    const r = cs * 0.95;
    const y = baseY(x, z, 0.3);
    const yaw = hh(k, 3) * Math.PI * 2;
    const lean = 0.9 + hh(k, 4) * 0.2;
    const cy = cs * (0.95 + hh(k, 5) * 0.2);
    if (inp.wildTrees) {
      wildTrees.push({ sp: small || hh(k, 6) < 0.55 ? 'oak' : hh(k, 6) < 0.85 ? 'lime' : 'birch', x, z, h: th + cy });
    } else {
      trunks.put(x, y, z, yaw, 0.2 + cs * 0.05, th + cs * 0.35, 0.2 + cs * 0.05);
      crowns.put(x, y + th - cs * 0.12, z, yaw, cs * lean, cy, cs / lean, pick(LEAF, hh(k, 6)));
      crownShadows.put(x, y + th - cs * 0.12, z, yaw, cs * lean, cy, cs / lean);
    }
    occupy(x, z, r * 0.6);
    treesLeft--;
    return true;
  };
  const conifer = (x: number, z: number, k: number): boolean => {
    if (treesLeft <= 0) return false;
    const H = 8 + hh(k, 7) * 6;
    const w = H * (0.62 + hh(k, 8) * 0.18);
    const y = baseY(x, z, 0.3);
    const yaw = hh(k, 9) * Math.PI * 2;
    if (inp.wildTrees) wildTrees.push({ sp: 'pine', x, z, h: H });
    else {
      trunks.put(x, y, z, yaw, 0.26, H * 0.3, 0.26);
      conifers.put(x, y, z, yaw, w, H, w, pick(PINE, hh(k, 10)));
    }
    occupy(x, z, w * 0.3);
    treesLeft--;
    return true;
  };
  const bush = (x: number, z: number, k: number, scale = 1, yaw = hh(k, 12) * 6.28): void => {
    const s = (1.5 + hh(k, 11) * 0.9) * scale;
    const y = baseY(x, z, 0.3) - 0.06 * s;
    if (inp.wildTrees) wildTrees.push({ sp: 'bush', x, z, h: s * (0.8 + hh(k, 15) * 0.4) * 1.3 });
    else bushes.put(x, y, z, yaw, s * (1 + hh(k, 13) * 0.35), s * (0.8 + hh(k, 15) * 0.4), s, pick(BUSH, hh(k, 14)));
    occupy(x, z, s * 0.45);
  };

  // Distance from every point to the nearest building, on a coarse grid —
  // what "the edge of the village" means for woods and fields.
  const CELL = 12;
  const CW = Math.ceil(EX / CELL);
  const CH = Math.ceil(EZ / CELL);
  const builtDist = new Float32Array(CW * CH).fill(1e9);
  {
    // Distance to each lot's own rectangle — a long curtain wall is a
    // thin line, not a disc as wide as it is long.
    const rects: GroundRect[] = layout.buildings
      .filter((b) => b.shape !== 'garden' && b.shape !== 'well' && b.shape !== 'moat')
      .map((b) => {
        const yaw = -b.angle * DEG;
        return { x: b.x, z: b.z, ux: Math.cos(yaw), uz: -Math.sin(yaw), vx: Math.sin(yaw), vz: Math.cos(yaw), hw: b.w / 2, hl: b.l / 2 };
      });
    for (let j = 0; j < CH; j++) {
      if (j && !(j & 15)) yield;
      for (let i = 0; i < CW; i++) {
        const x = (i + 0.5) * CELL;
        const z = (j + 0.5) * CELL;
        let best = 1e9;
        for (const q of rects) {
          const d = rectDistance(q, x, z);
          if (d < best) best = d;
        }
        builtDist[j * CW + i] = best;
      }
    }
  }
  yield;
  const builtAt = (x: number, z: number): number => {
    // bilinear over the coarse grid
    const fx = Math.min(CW - 1.001, Math.max(0, x / CELL - 0.5));
    const fz = Math.min(CH - 1.001, Math.max(0, z / CELL - 0.5));
    const i = Math.floor(fx);
    const j = Math.floor(fz);
    const tx = fx - i;
    const tz = fz - j;
    const at = (a: number, b: number) => builtDist[Math.min(CH - 1, b) * CW + Math.min(CW - 1, a)];
    return (at(i, j) * (1 - tx) + at(i + 1, j) * tx) * (1 - tz) + (at(i, j + 1) * (1 - tx) + at(i + 1, j + 1) * tx) * tz;
  };
  const insideBailey = (x: number, z: number, margin: number): boolean => {
    const poly = inp.bailey;
    if (!poly || poly.length < 3) return false;
    for (let k = 0; k < poly.length; k++) {
      const [ax, az] = poly[k];
      const [bx, bz] = poly[(k + 1) % poly.length];
      const ex = bx - ax;
      const ez = bz - az;
      const l = Math.hypot(ex, ez) || 1;
      // counter-clockwise: inside is left of every edge by more than -margin
      if ((ex * (z - az) - ez * (x - ax)) / l < -margin) return false;
    }
    return true;
  };

  // Hedge fragments along the lanes beyond the houses — every lane of a
  // village, a town's tracks on its outskirts.
  if (!inp.isCastle) {
    let left = inp.rural ? 160 : 150;
    const done = new Set<string>();
    let ri = 0;
    for (const r of layout.roads) {
      if (++ri % 16 === 0) yield;
      if (left <= 0) break;
      const dx = r.x2 - r.x1;
      const dz = r.z2 - r.z1;
      const len = Math.hypot(dx, dz);
      if (len < 6) continue;
      if (!inp.rural && r.type !== 'track') continue;
      if (r.castle) continue; // (T6b) no hedge along a town castle's bailey ways
      const ux = dx / len;
      const uz = dz / len;
      const width = ({ kings_road: 5.4, arterial: 3.6, street: 2.4, track: 1.3 } as Record<string, number>)[r.type] ?? 2.2;
      const hw = width / 2;
      for (let t = 3; t < len - 3 && left > 0; t += 9) {
        const k = r.x1 * 0.3 + r.z1 * 0.7 + t;
        if (hh(k, 41) > 0.28) continue;
        const side = hh(k, 42) < 0.5 ? -1 : 1;
        const off = hw + 1.8 + hh(k, 43) * 0.5;
        const n = 3 + Math.floor(hh(k, 44) * 3);
        const along0 = t;
        const hedgeYaw = Math.atan2(-uz, ux);
        let laid = 0;
        for (let i = 0; i < n && left > 0; i++) {
          const along = along0 + i * 1.3;
          if (along > len - 2) break;
          const wob = (hh(k + i, 45) - 0.5) * 0.5;
          const px = r.x1 + ux * along - uz * (off + wob) * side;
          const pz = r.z1 + uz * along + ux * (off + wob) * side;
          const key = `${Math.round(px)}:${Math.round(pz)}`;
          if (done.has(key)) continue;
          if (builtAt(px, pz) < (inp.rural ? 8 : 14)) continue;
          if (!clear(px, pz, 0.7, { road: 0.9, foot: 2, ignoreOcc: i > 0 })) break;
          done.add(key);
          bush(px, pz, k + i, 0.7 + hh(k + i, 46) * 0.4, hedgeYaw + (hh(k, i) - 0.5) * 0.8);
          left--;
          laid++;
        }
        // a hedgerow tree standing out of the hedge now and then
        if (laid >= 3 && pool.hedge > 0 && hh(k, 47) < 0.45) {
          const along = along0 + laid * 1.3 + 1.2;
          const px = r.x1 + ux * along - uz * (off + 0.6) * side;
          const pz = r.z1 + uz * along + ux * (off + 0.6) * side;
          if (along < len - 2 && clear(px, pz, 1.2, { road: 1.4, foot: 3 })) {
            treesLeft = pool.hedge;
            if (broadleaf(px, pz, k * 1.7)) pool.hedge--;
          }
        }
      }
    }
  }

  // Tofts and crofts: every house's plot bounded and its garden land worked (settlementPlots.ts), before the yards below.
  // (T5b, on wild) the plots' fruit, hedgerow and churchyard trees go to wild's kit too: a crown is its tree (its top
  // above the ground), its trunk and shadow stand-in with it
  const none = { put: () => {} };
  const wildCrowns = { put: (x: number, y: number, z: number, _yaw: number, sx: number, sy: number) => {
    wildTrees.push({ sp: sx < 1.9 ? 'oak' : 'lime', x, z, h: y + sy - groundAt(x, z) });
  } };
  yield;
  yield* layPlotsSteps({ ...inp, clear, occupied, occupy, nearDoor, baseY, onCut, into: inp.wildTrees
    ? { hurdles, bushes, trunks: none, crowns: wildCrowns, crownShadows: none, woodpiles, barrels, produce }
    : { hurdles, bushes, trunks, crowns, crownShadows, woodpiles, barrels, produce } });

  yield;
  // --- lots: yards, gardens, woodpiles, barrels, carts, haystacks ------------
  const hurdleRun = (ax: number, az: number, bx: number, bz: number, h: number, skipAt: number | null, k: number): void => {
    const len = Math.hypot(bx - ax, bz - az);
    const n = Math.max(1, Math.round(len / 1.8));
    const yaw = Math.atan2(-(bz - az), bx - ax);
    for (let i = 0; i < n; i++) {
      if (skipAt !== null && i === skipAt) continue;
      const t = (i + 0.5) / n;
      const x = ax + (bx - ax) * t;
      const z = az + (bz - az) * t;
      if (field.roadAt(x, z) < 0.7 || nearDoor(x, z, 1.4) || field.footAt(x, z) < 0.3 || onCut(x, z)) continue;
      if (!palisadeClear(pal, x, z, 0.1)) continue; // (review: never a hurdle under the stakes or on their walk)
      const lean = (hh(k, i) - 0.5) * 0.05;
      hurdles.put(x, groundAt(x, z) - 0.04, z, yaw + lean, len / n + 0.04, h * (0.94 + hh(k, i + 9) * 0.1), 1);
    }
  };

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
  }
  const at = (lot: Lot, lx: number, lz: number): [number, number] => [
    lot.slot.x + lx * lot.c + lz * lot.s,
    lot.slot.z - lx * lot.s + lz * lot.c,
  ];
  const FACE_N: [number, number][] = [[1, 0], [-1, 0], [0, 1], [0, -1]];
  const halfAcross = (lot: Lot, f: number) => (f < 2 ? lot.W / 2 : lot.L / 2);
  const halfAlong = (lot: Lot, f: number) => (f < 2 ? lot.L / 2 : lot.W / 2);
  /** A point `out` metres beyond face f, `along` along it, world coords. */
  const facePt = (lot: Lot, f: number, along: number, out: number): [number, number] => {
    const [nx, nz] = FACE_N[f];
    const off = halfAcross(lot, f) + out;
    return f < 2 ? at(lot, nx * off, along) : at(lot, along, nz * off);
  };
  /** World yaw of a thing whose local +x runs along face f. */
  const faceYaw = (lot: Lot, f: number): number => {
    const base = Math.atan2(-(-lot.s), lot.c); // the lot's own yaw: local x = (c, -s)
    return f < 2 ? base + Math.PI / 2 : base;
  };

  const lots: Lot[] = [];
  layout.buildings.forEach((slot, idx) => {
    if (slot.shape !== 'rect' && slot.shape !== 'cross') return;
    if (/market/i.test(slot.name) || slot.name === 'Keep') return;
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
    lots.push({ slot, idx, c, s, W, L, door, doorFace });
  });

  let gardens = 0;
  let orchards = 0;
  treesLeft = pool.yard;
  // (review) by a palisade a house's garden may be retried on a side wall: the castle's own gardens are taken first
  if (pal.length) {
    for (const b of layout.buildings) {
      if ((inp.isCastle || b.fort_lot) && b.shape === 'garden' && !b.dropped) occupy(b.x, b.z, Math.max(b.w, b.l) / 2 + 0.5);
    }
  }
  for (const lot of lots) {
    const { slot, idx } = lot;
    const k = idx * 7.77 + seed * 0.013;
    const name = slot.name;
    const church = slot.district === 'Temple' || /church|chapel|cathedral|abbey/i.test(name);
    const back = lot.doorFace ^ 1;
    const sides = lot.doorFace < 2 ? [2, 3] : [0, 1];
    // (T6b) a town castle's outbuilding is dressed as the castle grounds dress theirs
    const isCastle = inp.isCastle || !!slot.fort_lot;
    const house = !isCastle && !church && slot.district === 'Residential';

    // Kitchen garden or a couple of fruit trees behind the house.
    const roll = hh(k, 51);
    const gardenP = inp.rural ? 0.5 : 0.2;
    const orchardP = inp.rural ? 0.3 : 0.24;
    if (house && roll < gardenP) {
      for (const f of [back, ...sides]) {
        const D = 4.5 + hh(k, 52) * 3;
        const Wp = Math.min(9, halfAlong(lot, f) * 2 * (0.8 + hh(k, 53) * 0.3));
        const gap = 1.2;
        const [cx, cz] = facePt(lot, f, 0, gap + D / 2);
        const yaw = faceYaw(lot, f);
        const ux = Math.cos(yaw);
        const uz = -Math.sin(yaw);
        const vx = Math.sin(yaw);
        const vz = Math.cos(yaw);
        const q: GroundRect = { x: cx, z: cz, ux, uz, vx, vz, hw: Wp / 2, hl: D / 2 };
        // every point of the plot (and its fence line) must be clear
        let ok = true;
        // (review) by a palisade, sampled a metre or finer: a garden retried on a side wall must not step over a
        // neighbour's plot fence (its occupancy 0.2 m) - elsewhere the 5 x 5 as ever
        const sa = pal.length ? 2 / Math.max(4, Math.ceil(Wp + 0.6)) : 0.5;
        const sb = pal.length ? 2 / Math.max(4, Math.ceil(D + 0.6)) : 0.5;
        for (let a = -1; a <= 1 + 1e-9 && ok; a += sa) {
          for (let b = -1; b <= 1 + 1e-9 && ok; b += sb) {
            const px = cx + ux * a * (Wp / 2 + 0.3) + vx * b * (D / 2 + 0.3);
            const pz = cz + uz * a * (Wp / 2 + 0.3) + vz * b * (D / 2 + 0.3);
            if (!clear(px, pz, 0.4, { road: 0.7, foot: 0.3, door: 1.6 })) ok = false;
          }
        }
        if (!ok) continue;
        // hurdles on the three sides away from the house, a gap by the house
        const corner = (a: number, b: number): [number, number] => [
          cx + ux * a * (Wp / 2) + vx * b * (D / 2),
          cz + uz * a * (Wp / 2) + vz * b * (D / 2),
        ];
        // which local-v side faces away from the house?
        const [hx, hz] = [slot.x - cx, slot.z - cz];
        const away = hx * vx + hz * vz > 0 ? -1 : 1;
        const hgt = 0.85 + hh(k, 54) * 0.2;
        const [a0x, a0z] = corner(-1, -away);
        const [a1x, a1z] = corner(-1, away);
        const [b1x, b1z] = corner(1, away);
        const [b0x, b0z] = corner(1, -away);
        hurdleRun(a0x, a0z, a1x, a1z, hgt, 0, k + 1);
        hurdleRun(a1x, a1z, b1x, b1z, hgt, null, k + 2);
        hurdleRun(b1x, b1z, b0x, b0z, hgt, null, k + 3);
        field.wearRect({ ...q, hw: Wp / 2 - 0.3, hl: D / 2 - 0.3 }, 1, 0.5);
        // rows of greens
        const rows = Math.max(2, Math.floor((D - 1) / 1.0));
        const per = Math.max(2, Math.floor((Wp - 1) / 0.8));
        for (let r = 0; r < rows; r++) {
          if (hh(k + r, 55) < 0.2) continue; // a fallow row
          const col = pick(VEG, hh(k + r, 56));
          for (let i = 0; i < per; i++) {
            const a = ((i + 0.5) / per - 0.5) * (Wp - 1.2);
            const b = ((r + 0.5) / rows - 0.5) * (D - 1.2);
            const px = cx + ux * a + vx * b;
            const pz = cz + uz * a + vz * b;
            const sc = 0.22 + hh(k + r, i) * 0.1;
            produce.put(px, groundAt(px, pz) - 0.03, pz, hh(i, r) * 6.28, sc, sc * 0.9, sc, col);
          }
        }
        occupy(cx, cz, Math.max(Wp, D) / 2 + 0.4);
        gardens++;
        break;
      }
    } else if (house && roll < gardenP + orchardP) {
      const n = 1 + Math.floor(hh(k, 57) * 3);
      let planted = 0;
      for (let i = 0; i < n * 3 && planted < n; i++) {
        const f = i % 3 === 0 ? back : sides[i % 2];
        const along = (hh(k + i, 58) - 0.5) * halfAlong(lot, f) * 1.6;
        const [px, pz] = facePt(lot, f, along, 3.2 + hh(k + i, 59) * 3.5);
        if (!clear(px, pz, 2, { road: 1.2, foot: 1.6 })) continue;
        if (broadleaf(px, pz, k * 3 + i, true)) planted++;
      }
      if (planted) orchards++;
    }

    // A woodpile against a side wall.
    const woodP = isCastle ? (/smith|kitchen|barracks|bake/i.test(name) ? 1 : 0.3) : inp.rural ? 0.4 : 0.28;
    if (!church && hh(k, 61) < woodP) {
      for (const f of [sides[hh(k, 62) < 0.5 ? 0 : 1], sides[hh(k, 62) < 0.5 ? 1 : 0], back]) {
        const len = 1.4 + hh(k, 63) * 1.2;
        const lim = halfAlong(lot, f) - len / 2 - 0.4;
        if (lim < 0) continue;
        const along = (hh(k, 64) - 0.5) * 2 * lim;
        const depth = 0.75;
        const [px, pz] = facePt(lot, f, along, 0.14 + depth / 2);
        if (!clear(px, pz, 0.3, { road: 0.5 + len / 2, foot: 0.1, door: 1.2 + len / 2 })) continue;
        const yaw = faceYaw(lot, f);
        woodpiles.put(px, groundAt(px, pz) - 0.03, pz, yaw, len, 0.9 + hh(k, 65) * 0.35, depth);
        occupy(px, pz, len / 2);
        break;
      }
    }

    // Barrels: a trade's stock by its door, a water butt at a house corner.
    const trade = isTrade(name);
    if (!church && (trade || hh(k, 71) < (isCastle ? 0.2 : 0.12))) {
      const n = trade ? 2 + Math.floor(hh(k, 72) * 3) : 1;
      const f = trade ? lot.doorFace : sides[hh(k, 73) < 0.5 ? 0 : 1];
      const end = hh(k, 74) < 0.5 ? -1 : 1;
      const along0 = end * (halfAlong(lot, f) - 0.5);
      for (let i = 0; i < n; i++) {
        const along = along0 - end * (i % 2) * 0.72;
        const out = 0.5 + Math.floor(i / 2) * 0.72;
        const [px, pz] = facePt(lot, f, along, out);
        if (!clear(px, pz, 0.3, { road: 0.5, foot: 0.15, door: 1.6 })) continue;
        const sc = 0.95 + hh(k + i, 75) * 0.12;
        barrels.put(px, groundAt(px, pz) - 0.02, pz, hh(k + i, 76) * 6.28, 0.62 * sc, 0.9 * sc, 0.62 * sc);
        occupy(px, pz, 0.35);
      }
    }

    // A cart by a barn, a mill, a farm or a stable.
    const cartP = isBarnish(name) ? 0.8 : inp.rural && house ? 0.06 : 0;
    if (!church && hh(k, 81) < cartP) {
      for (const f of [...sides, back]) {
        const along = (hh(k, 82) - 0.5) * Math.max(0, halfAlong(lot, f) * 2 - 3.4);
        const [px, pz] = facePt(lot, f, along, 1.9);
        if (!clear(px, pz, 1.5, { road: 0.6, foot: 0.3, door: 2 })) continue;
        const yaw = faceYaw(lot, f) + (hh(k, 83) < 0.5 ? 0 : Math.PI) + (hh(k, 84) - 0.5) * 0.3;
        carts.put(px, groundAt(px, pz) - 0.02, pz, yaw, 1, 1, 1);
        occupy(px, pz, 1.6);
        break;
      }
    }

    // Haystacks behind a farm, a barn, a stable, a shepherd's hut.
    if (isFarm(name) && hh(k, 91) < 0.85) {
      const n = 1 + Math.floor(hh(k, 92) * 2.2);
      for (let i = 0, put = 0; i < 6 && put < n; i++) {
        const f = i < 3 ? back : sides[i % 2];
        const along = (hh(k + i, 93) - 0.5) * halfAlong(lot, f) * 1.8;
        const R = 1.2 + hh(k + i, 94) * 0.6;
        const [px, pz] = facePt(lot, f, along, 2.2 + R + hh(k + i, 95) * 3);
        if (!clear(px, pz, R, { road: 0.8, foot: 0.8, door: 2 })) continue;
        const H = 1.7 + hh(k + i, 96) * 0.9;
        hay.put(px, baseY(px, pz, R), pz, hh(k + i, 97) * 6.28, R, H / 1.45, R, pick(HAY, hh(k + i, 98)));
        field.wearDisc({ x: px, z: pz, r: R }, 0.7, 1.4);
        occupy(px, pz, R + 0.3);
        put++;
      }
    }
  }

  // Woods and copses beyond the last houses, clearings between; a lone tree
  // standing in a field now and then. Candidates on a jittered grid, taken
  // in hash order so a cap trims evenly rather than from one edge.
  // (T5b: a town on wild has the server's lordship out there instead, settlement_dress.town_stands)
  if (!inp.wildTrees) {
    const step = inp.isCastle ? 6 : 6.5;
    const inner = inp.isCastle ? 3 : inp.rural ? 30 : 40;
    const reach = inp.isCastle ? 16 : 55;
    const cands: { x: number; z: number; k: number; order: number; conifer: boolean }[] = [];
    for (let z = step / 2; z < EZ; z += step) {
      for (let x = step / 2; x < EX; x += step) {
        const k = x * 0.137 + z * 7.31 + seed;
        const px = x + (hh(k, 21) - 0.5) * step * 0.9;
        const pz = z + (hh(k, 22) - 0.5) * step * 0.9;
        if (inp.isCastle && insideBailey(px, pz, 3.5)) continue;
        const d = builtAt(px, pz);
        const wood = smooth(inner, inner + reach, d);
        const grove = valueNoise(px / 60, pz / 60, seed + 3) * 0.65 + valueNoise(px / 21, pz / 21, seed + 4) * 0.35;
        const dens = wood * smooth(0.44, 0.66, grove);
        const lone = d > (inp.isCastle ? 8 : 22) ? (inp.isCastle ? 0.018 : 0.03) : 0;
        if (hh(k, 23) > dens * 0.92 + lone) continue;
        cands.push({ x: px, z: pz, k, order: hh(k, 24), conifer: valueNoise(px / 95, pz / 95, seed + 5) > 0.6 && hh(k, 25) < 0.85 });
      }
    }
    cands.sort((a, b) => a.order - b.order);
    treesLeft = pool.wood;
    for (const c of cands) {
      if (treesLeft <= 0) break;
      const r = c.conifer ? 2.2 : 2.6;
      if (!clear(c.x, c.z, r, { road: 1.4, foot: inp.isCastle ? 3.5 : 3, door: 3 })) continue;
      if (inp.wet?.(c.x, c.z)) continue;
      if (c.conifer) conifer(c.x, c.z, c.k);
      else broadleaf(c.x, c.z, c.k);
    }
    // Wood edges: bushes where the copse thins out.
    let bushesLeft = inp.isCastle ? 50 : 220;
    for (let z = 4; z < EZ && bushesLeft > 0; z += 9) {
      for (let x = 4; x < EX && bushesLeft > 0; x += 9) {
        const k = x * 0.71 + z * 3.3 + seed + 11;
        const px = x + (hh(k, 31) - 0.5) * 7;
        const pz = z + (hh(k, 32) - 0.5) * 7;
        if (inp.isCastle && insideBailey(px, pz, 4)) continue;
        const d = builtAt(px, pz);
        const grove = valueNoise(px / 60, pz / 60, seed + 3) * 0.65 + valueNoise(px / 21, pz / 21, seed + 4) * 0.35;
        const edge = smooth(inner - 10, inner + 10, d) * smooth(0.36, 0.46, grove) * (1 - smooth(0.58, 0.7, grove));
        if (hh(k, 33) > edge * 0.8) continue;
        if (!clear(px, pz, 1.1, { road: 1.2, foot: 2.5 }) || inp.wet?.(px, pz)) continue;
        bush(px, pz, k, 1.15);
        bushesLeft--;
      }
    }
  }

  // A few ricks standing out in a village's fields (never round a castle: an estate's are its fields, E6 review).
  if (inp.rural && !inp.isCastle) {
    let left = 7;
    for (let i = 0; i < 400 && left > 0; i++) {
      const px = 20 + hh(i, seed, 1) * (EX - 40);
      const pz = 20 + hh(i, seed, 2) * (EZ - 40);
      const d = builtAt(px, pz);
      if (d < 18 || d > 70) continue;
      const R = 1.4 + hh(i, 3) * 0.5;
      if (!clear(px, pz, R + 1.5, { road: 1.5, foot: 3 })) continue;
      const n = 1 + (hh(i, 4) < 0.4 ? 1 : 0);
      for (let j = 0; j < n; j++) {
        const x = px + j * (R * 2.3);
        if (j > 0 && !clear(x, pz, R, { road: 1.5, foot: 3 })) break;
        hay.put(x, baseY(x, pz, R), pz, hh(i, j + 5) * 6.28, R, (1.8 + hh(i, j + 6) * 0.6) / 1.45, R, pick(HAY, hh(i, j + 7)));
        field.wearDisc({ x, z: pz, r: R }, 0.6, 1.2);
        occupy(x, pz, R + 0.4);
      }
      left--;
    }
  }

  yield;
  // --- castle gardens: beds edged with low hurdles, rows of greens ----------
  layout.buildings.forEach((slot, idx) => {
    // (a garden the palisade left too small is served `dropped`: db/palisade.fit_gardens)
    if (!(inp.isCastle || slot.fort_lot) || slot.shape !== 'garden' || slot.dropped) return;
    const yaw = -slot.angle * DEG;
    const ux = Math.cos(yaw);
    const uz = -Math.sin(yaw);
    const vx = Math.sin(yaw);
    const vz = Math.cos(yaw);
    const W = slot.w;
    const L = slot.l;
    const k = idx * 13.1;
    field.wearRect({ x: slot.x, z: slot.z, ux, uz, vx, vz, hw: W / 2 - 0.2, hl: L / 2 - 0.2 }, 1, 0.6);
    const corner = (a: number, b: number): [number, number] => [
      slot.x + ux * a * (W / 2) + vx * b * (L / 2),
      slot.z + uz * a * (W / 2) + vz * b * (L / 2),
    ];
    const cs = [corner(-1, -1), corner(1, -1), corner(1, 1), corner(-1, 1)];
    // the gap in the edging faces the nearest lane
    let gapSide = 0;
    let best = Infinity;
    for (let e = 0; e < 4; e++) {
      const [ax, az] = cs[e];
      const [bx, bz] = cs[(e + 1) % 4];
      const d = field.roadAt((ax + bx) / 2, (az + bz) / 2);
      if (d < best) {
        best = d;
        gapSide = e;
      }
    }
    for (let e = 0; e < 4; e++) {
      const [ax, az] = cs[e];
      const [bx, bz] = cs[(e + 1) % 4];
      const n = Math.max(1, Math.round(Math.hypot(bx - ax, bz - az) / 1.8));
      hurdleRun(ax, az, bx, bz, 0.55, e === gapSide ? Math.floor(n / 2) : null, k + e);
    }
    // rows run along the bed's long side
    const alongW = W >= L;
    const rows = Math.max(2, Math.floor(((alongW ? L : W) - 1) / 1.1));
    const per = Math.max(3, Math.floor(((alongW ? W : L) - 1) / 0.75));
    for (let r = 0; r < rows; r++) {
      const col = pick(VEG, hh(k + r, 3));
      for (let i = 0; i < per; i++) {
        const t = ((i + 0.5) / per - 0.5) * ((alongW ? W : L) - 1.2);
        const u = ((r + 0.5) / rows - 0.5) * ((alongW ? L : W) - 1.2);
        const a = alongW ? t : u;
        const b = alongW ? u : t;
        const px = slot.x + ux * a + vx * b;
        const pz = slot.z + uz * a + vz * b;
        const sc = 0.24 + hh(i, r + k) * 0.1;
        if (onCut(px, pz) || !palisadeClear(pal, px, pz, 0.2)) continue;
        produce.put(px, groundAt(px, pz) - 0.03, pz, hh(r, i) * 6.28, sc, sc * 0.9, sc, col);
      }
    }
    occupy(slot.x, slot.z, Math.max(W, L) / 2 + 0.5);
  });

  // --- (estates-scene2) an estate hamlet's gardens: each cottage's served plot (db/estate.hamlet) dug in rows, a
  // fallow row here and there, hurdled round with its gap on the cottage's side
  const hamLots = layout.kind === 'estate' ? ((layout as { hamlet?: EstateHamlet }).hamlet?.lots ?? []) : [];
  hamLots.forEach((lot, li) => {
    const g = lot.garden;
    if (!g || g.length < 3) return;
    const inPoly = (x: number, z: number): boolean => {
      let c = false;
      for (let i = 0, j = g.length - 1; i < g.length; j = i++) {
        const [[xi, zi], [xj, zj]] = [g[i], g[j]];
        if (zi > z !== zj > z && x < ((xj - xi) * (z - zi)) / (zj - zi) + xi) c = !c;
      }
      return c;
    };
    const k = 9000 + li * 17.3;
    field.wearPolygon(g, 0.85, 0.6);
    const mid = (e: number): [number, number] => [(g[e][0] + g[(e + 1) % g.length][0]) / 2, (g[e][1] + g[(e + 1) % g.length][1]) / 2];
    const gate = g.reduce((b, _, e) => (Math.hypot(mid(e)[0] - lot.x, mid(e)[1] - lot.z) < Math.hypot(mid(b)[0] - lot.x, mid(b)[1] - lot.z) ? e : b), 0);
    g.forEach(([ax, az], e) => {
      const [bx, bz] = g[(e + 1) % g.length];
      hurdleRun(ax, az, bx, bz, 0.95, e === gate ? Math.floor(Math.max(1, Math.round(Math.hypot(bx - ax, bz - az) / 1.8)) / 2) : null, k + e);
    });
    const yaw = -lot.angle * DEG;
    const [ux, uz, vx, vz] = [Math.cos(yaw), -Math.sin(yaw), Math.sin(yaw), Math.cos(yaw)];
    const us = g.map(([x, z]) => (x - lot.x) * ux + (z - lot.z) * uz);
    const vs = g.map(([x, z]) => (x - lot.x) * vx + (z - lot.z) * vz);
    for (let v = Math.min(...vs) + 0.9, r = 0; v < Math.max(...vs) - 0.7; v += 1.05, r++) {
      if (hh(k + r, 55) < 0.22) continue;
      const col = pick(VEG, hh(k + r, 56));
      for (let u = Math.min(...us) + 0.8, i = 0; u < Math.max(...us) - 0.6; u += 0.8, i++) {
        const [px, pz] = [lot.x + ux * u + vx * v, lot.z + uz * u + vz * v];
        if (!inPoly(px, pz) || field.footAt(px, pz) < 0.5) continue;
        const sc = 0.22 + hh(k + r, i) * 0.1;
        produce.put(px, groundAt(px, pz) - 0.03, pz, hh(i, r) * 6.28, sc, sc * 0.9, sc, col);
      }
    }
    occupy(g.reduce((a, p) => a + p[0], 0) / g.length, g.reduce((a, p) => a + p[1], 0) / g.length, 3);
  });

  yield;
  // --- the market: stalls in aisles, awnings in the dyer's colours ----------
  let stallCount = 0;
  const stallSpots: StallSpot[] = [];
  /** A stall's clearance from any building, metres (about a pace). */
  const STALL_CLEAR = 0.8;
  layout.buildings.forEach((slot, idx) => {
    if (inp.isCastle || !/market/i.test(slot.name) || /fish ?market/i.test(slot.name)) return;
    const yaw = -slot.angle * DEG;
    const c = Math.cos(yaw);
    const s = Math.sin(yaw);
    const toWorld = (ox: number, oz: number): [number, number] => [slot.x + ox * c + oz * s, slot.z - ox * s + oz * c];
    const cols = Math.max(2, Math.min(5, Math.floor(slot.w / 7)));
    const rows = Math.max(2, Math.min(4, Math.floor(slot.l / 8)));
    for (let r = 0; r < rows; r++) {
      for (let cc = 0; cc < cols; cc++) {
        const k = idx * 31 + r * 7 + cc;
        if (hh(k, 1) < 0.12) continue; // an empty pitch
        const ox = (cc + 0.5 - cols / 2) * (slot.w / cols) * 0.86 + (hh(k, 2) - 0.5) * 1.0;
        const oz = (r + 0.5 - rows / 2) * (slot.l / rows) * 0.86 + (hh(k, 3) - 0.5) * 0.8;
        const [x, z] = toWorld(ox, oz);
        // rows face each other across the aisles
        const sYaw = yaw + (r % 2 === 0 ? 0 : Math.PI) + (hh(k, 4) - 0.5) * 0.24;
        const sc = Math.cos(sYaw);
        const ss = Math.sin(sYaw);
        const local = (lx: number, lz: number): [number, number] => [x + lx * sc + lz * ss, z - lx * ss + lz * sc];
        // Never in a building nor within a pace of one (the owner saw stalls
        // through a wall at the square's edge): the stall's own rotated
        // rectangle — the awning's reach, and the barrels' side — sampled on
        // a ~0.45 m grid against the ground field's footprint distance (the
        // buildings' real body boxes; the market's own proxy is not one). A
        // pitch that fails stays empty rather than clip.
        let clips = false;
        for (let i = 0; i <= 7 && !clips; i++) {
          for (let j = 0; j <= 4; j++) {
            const [qx, qz] = local(-1.35 + (i / 7) * 3.3, -1.0 + (j / 4) * 2.15);
            if (field.footAt(qx, qz) < STALL_CLEAR) {
              clips = true;
              break;
            }
          }
        }
        if (clips) continue;
        const y = groundAt(x, z) - 0.02;
        stalls.put(x, y, z, sYaw, 1, 1, 1);
        stallSpots.push({ x, z, yaw: sYaw });
        awnings.put(x, y, z, sYaw, 1, 1, 1, pick(AWNING, hh(k, 5)));
        const wares = 2 + Math.floor(hh(k, 6) * 2);
        const ware = pick(PRODUCE, hh(k, 7));
        for (let i = 0; i < wares; i++) {
          const [px, pz] = local(((i + 0.5) / wares - 0.5) * 1.6, 0.6);
          const sz = 0.26 + hh(k, 8 + i) * 0.08;
          stallWares.put(px, y + 0.9, pz, hh(k, 9 + i) * 6.28, sz, sz * 0.8, sz, i === 1 && hh(k, 12) < 0.4 ? pick(PRODUCE, hh(k, 13)) : ware);
          stallWareOwner.push(stallCount);
        }
        stallCount++;
      }
    }
  });

  yield;
  // --- the outdoor lights (the room-lighting epic, WP-OUT) --------------------
  // The user: "I think we need to add braziers and such outdoors ... I would
  // also like to see them in towns." A town at night reads as a few warm
  // points and pools along its streets, not a festival: a lantern by each
  // tavern's door, a pair of braziers where the great road comes in, two at
  // the market, a lamp at the church door, a lantern on a few of the largest
  // houses. A village: a lantern at its alehouse and a fire on its green, no
  // more. A castle whose bailey is the grounds' template ring (no court of
  // the plan's own): a brazier inside the gate and one by the keep door.
  // Everything a hash of the layout, clear of lanes and doors, as the rest of
  // the dressing; the fires are settlementGlow's, lit by each one's schedule.
  //
  // WP-TOWNLIGHTS (the user, 2026-09-26: "in the town, there are no external
  // lights ... Some torches on the main road? Outside the inn or church or
  // other places that might still be active at night? I see you have some by
  // the alehouse, but I can't actually see a difference in the shot"). There
  // was no street lighting in 1066: after the curfew bell fires were covered
  // and people kept indoors — so NO rows of torches along the roads. Light
  // stands where life still goes on at night, and it is drawn to be SEEN
  // (settlementGlow TOWN_LOOK):
  //  - an alehouse: a lantern by its door (a second at a big inn) and its
  //    open door spilling light onto the street, burning LATE (sun.ts `late`:
  //    to max(bedtime + 150 min, 23:30));
  //  - a church: a lamp over its door burning all night (`sacred`) — and its
  //    windows' faint glow (settlementBuildings, the sanctuary lamp);
  //  - a smithy: the forge's glow out of its door, dusk to bedtime;
  //  - a bakehouse: its oven's glow before dawn (`early`);
  //  - the lord's house or the largest hall: a torch either side of its door;
  //  - the market cross: one cresset; the gates: their braziers (the watch);
  //  - the WATCH: one or two watchmen walking the main street with lanterns.
  // A village: its alehouse's lantern and door, the fire on its green, its
  // church's lamp, and a smithy's or a bakehouse's glow. No more: a town of
  // forty lots shows ten to eighteen points of light. By day nothing but the
  // iron (brackets, the cresset on its post) is to be seen.
  const lights: OutdoorLight[] = [];
  const ironMesh = (m: Mesh): Mesh => {
    // base at y = 0, as every dressing source stands (Bucket.put)
    m.bakeTransformIntoVertices(Matrix.Translation(0, 0.5, 0));
    return m;
  };
  const ironBox = src(ironMesh(MeshBuilder.CreateBox('dress:ironBox', { size: 1 }, scene)), true);
  const ironDrum = src(ironMesh(MeshBuilder.CreateCylinder('dress:ironDrum', { diameter: 1, height: 1, tessellation: 10 }, scene)), true);
  if (inp.outdoorLights) {
    const IRON: RGB = [0.15, 0.15, 0.16];
    const IRON_LIT: RGB = [0.2, 0.19, 0.18];
    const COALS: RGB = [0.11, 0.075, 0.06];
    const WOOD: RGB = [0.24, 0.17, 0.11];
    const PITCH: RGB = [0.09, 0.07, 0.05];
    /** A town's or a village's light is drawn by settlementGlow's TOWN_LOOK
     *  (to be seen from the settlement's camera); a castle's keeps its own. */
    const town = inp.isCastle ? undefined : ('town' as const);
    /** Where a town light's pool lies: the HIGHEST ground under its bright
     *  part (`r` its reach) — a flat pool nine metres across on a
     *  heightfield sinks out of sight wherever the ground rises; floating a
     *  hand over a dip is never seen. A castle's lie where they always did. */
    const poolFloor = (x: number, z: number, r: number): number => {
      let y = groundAt(x, z);
      if (!town) return y;
      for (let k = 0; k < 8; k++) {
        const a = (k / 8) * Math.PI * 2;
        y = Math.max(y, groundAt(x + Math.cos(a) * r * 0.55, z + Math.sin(a) * r * 0.55));
      }
      return y;
    };
    /** A brazier on three legs, its fire's base at the coals (~1 m up). */
    const brazier = (id: string, x: number, z: number, cls: string): void => {
      const y = baseY(x, z, 0.4) + 0.04;
      for (let k = 0; k < 3; k++) {
        const a = (k / 3) * Math.PI * 2 + 0.5;
        ironBox.put(x + Math.cos(a) * 0.22, y, z + Math.sin(a) * 0.22, 0, 0.055, 0.82, 0.055, IRON);
      }
      ironDrum.put(x, y + 0.42, z, 0, 0.34, 0.06, 0.34, IRON);
      ironDrum.put(x, y + 0.74, z, 0, 0.7, 0.24, 0.7, IRON_LIT);
      ironDrum.put(x, y + 0.96, z, 0, 0.6, 0.03, 0.6, COALS);
      lights.push({ id, x, y: y + 0.98, z, kind: 'brazier', cls, idx: 0, name: 'Brazier', floorY: poolFloor(x, z, 9), look: town });
      occupy(x, z, 0.7);
    };
    /** A lantern on an iron bracket, hung on a wall: (wx, wz) ON the wall's
     *  face, (nx, nz) its outward normal, `y` the bracket's height. */
    const bracketLantern = (id: string, wx: number, y: number, wz: number, nx: number, nz: number, cls: string, name: string): void => {
      const yaw = Math.atan2(nx, nz);
      const out = 0.42;
      ironBox.put(wx + nx * 0.015, y - 0.12, wz + nz * 0.015, yaw, 0.16, 0.24, 0.03, IRON);
      ironBox.put(wx + nx * (out / 2), y + 0.06, wz + nz * (out / 2), yaw, 0.04, 0.04, out, IRON);
      const lx = wx + nx * out;
      const lz = wz + nz * out;
      ironBox.put(lx, y - 0.27, lz, yaw, 0.2, 0.26, 0.2, IRON_LIT);
      ironBox.put(lx, y - 0.02, lz, yaw, 0.25, 0.05, 0.25, IRON);
      lights.push({
        id, x: lx, y: y - 0.2, z: lz, kind: 'lantern', cls, idx: 0, name, floorY: poolFloor(lx, lz, 5.6),
        wall: { nx, nz, d: out, mounted: true }, look: town,
      });
    };
    /** A lantern on its own iron post (a church whose door is on a nave
     *  narrower than its lot: there is no known wall to hang it on). */
    const postLantern = (id: string, x: number, z: number, cls: string, name: string): void => {
      const y = baseY(x, z, 0.2) + 0.04;
      ironDrum.put(x, y, z, 0, 0.22, 0.12, 0.22, IRON);
      ironBox.put(x, y, z, 0, 0.07, 2.3, 0.07, IRON);
      ironBox.put(x, y + 2.27, z, 0, 0.2, 0.26, 0.2, IRON_LIT);
      ironBox.put(x, y + 2.52, z, 0, 0.25, 0.05, 0.25, IRON);
      lights.push({ id, x, y: y + 2.34, z, kind: 'lantern', cls, idx: 0, name, floorY: poolFloor(x, z, 5.6), look: town });
      occupy(x, z, 0.4);
    };
    /** A torch in an iron ring on a wall bracket: (wx, wz) ON the wall's
     *  face, (nx, nz) its outward normal, `y` the head of the torch. */
    const torchBracket = (id: string, wx: number, y: number, wz: number, nx: number, nz: number, cls: string): void => {
      const yaw = Math.atan2(nx, nz);
      const out = 0.28;
      const tx = wx + nx * out;
      const tz = wz + nz * out;
      ironBox.put(wx + nx * 0.015, y - 0.52, wz + nz * 0.015, yaw, 0.13, 0.36, 0.03, IRON);
      ironBox.put(wx + nx * (out / 2), y - 0.4, wz + nz * (out / 2), yaw, 0.035, 0.035, out, IRON);
      ironDrum.put(tx, y - 0.44, tz, 0, 0.12, 0.05, 0.12, IRON);
      ironDrum.put(tx, y - 0.72, tz, 0, 0.055, 0.62, 0.055, WOOD);
      ironDrum.put(tx, y - 0.12, tz, 0, 0.11, 0.14, 0.11, PITCH);
      lights.push({
        id, x: tx, y: y + 0.02, z: tz, kind: 'torch', cls, idx: 0, name: 'Torch Bracket', floorY: poolFloor(tx, tz, 5.5),
        wall: { nx, nz, d: out, mounted: true }, look: town,
      });
    };
    /** A cresset: an iron basket of fire on a tall post (the market cross). */
    const cresset = (id: string, x: number, z: number, cls: string): void => {
      const y = baseY(x, z, 0.3) + 0.04;
      ironDrum.put(x, y, z, 0, 0.34, 0.12, 0.34, IRON);
      ironBox.put(x, y, z, 0, 0.1, 2.45, 0.1, IRON);
      ironDrum.put(x, y + 2.38, z, 0, 0.66, 0.3, 0.66, IRON_LIT);
      ironDrum.put(x, y + 2.66, z, 0, 0.56, 0.03, 0.56, COALS);
      lights.push({ id, x, y: y + 2.68, z, kind: 'cresset', cls, idx: 0, name: 'Cresset', floorY: poolFloor(x, z, 8.5), look: town });
      occupy(x, z, 0.6);
    };
    /**
     * The lot's door AS THE HOUSE DRAWS IT (settlementBuildings.ordinary:
     * snapToRect on its body — a cross church's nave — with the margin it
     * keeps from a corner, and the door its kind gets): the point on the
     * wall's face, the face's outward normal in the world, the face's frame
     * (which face of which rect, how far along it, half its length) and the
     * door's size. Null for a lot with no door. The payload's door is only
     * where the lot is ENTERED from; a light hung by it must sit by the door
     * the player sees.
     */
    interface Drawn {
      x: number;
      z: number;
      nx: number;
      nz: number;
      face: number;
      along: number;
      half: number;
      /** The rect the door is on, frame-local (a nave, or the lot's body). */
      W: number;
      L: number;
      w: number;
      h: number;
      /** How far the door leaf stands proud of the wall (settlementMeshes). */
      leaf: number;
      ground: number;
    }
    const drawnDoor = (lot: Lot): Drawn | null => {
      if (!lot.door) return null;
      const name = lot.slot.name;
      const temple = lot.slot.district === 'Temple' && !/house/i.test(name);
      const church = temple || /church|chapel|cathedral|abbey|priory/i.test(name);
      const grand = /keep|hall|manor|palace|cathedral|temple|guildhall|academy|mosque|synagogue|hof\b|ovoo/i.test(name);
      const barn = /stable|granary|storehouse|barn|mill|kennel|apiary|charcoal|woodcutter|warehouse|byre|shed/i.test(name);
      let W = lot.W;
      let L = lot.L;
      if (lot.slot.shape === 'cross') {
        const alongX = lot.slot.w >= lot.slot.l;
        const long = Math.max(W, L);
        const short = Math.min(W, L) * 0.5;
        W = alongX ? long : short;
        L = alongX ? short : long;
      }
      const margin = church ? 1.4 : 0.9;
      const dx = lot.door[0] - lot.slot.x;
      const dz = lot.door[1] - lot.slot.z;
      const px = dx * lot.c - dz * lot.s;
      const pz = dx * lot.s + dz * lot.c;
      let best = { face: 0, along: 0, dist: Infinity };
      for (let k = 0; k < 4; k++) {
        const len = k < 2 ? L : W;
        const [fnx, fnz] = FACE_N[k];
        const off = k < 2 ? W / 2 : L / 2;
        const alongRaw = k < 2 ? pz : px;
        const across = k < 2 ? px * fnx : pz * fnz;
        const lim = Math.max(0, len / 2 - margin);
        const along = Math.max(-lim, Math.min(lim, alongRaw));
        const dist = Math.hypot(across - off, alongRaw - along) + (across < off - 0.5 ? 2 : 0);
        if (dist < best.dist) best = { face: k, along, dist };
      }
      const k = best.face;
      const [fnx, fnz] = FACE_N[k];
      const [x, z] = k < 2 ? at(lot, fnx * (W / 2), best.along) : at(lot, best.along, fnz * (L / 2));
      const arch = church || grand;
      const aw = Math.min(2.0, (k < 2 ? L : W) * 0.3);
      return {
        x, z,
        nx: fnx * lot.c + fnz * lot.s,
        nz: -fnx * lot.s + fnz * lot.c,
        face: k, along: best.along, half: (k < 2 ? L : W) / 2, W, L,
        w: arch ? aw : barn ? 1.9 : 1.05,
        h: arch ? aw / 0.7 : barn ? 2.5 : 2.0,
        leaf: arch ? 0.22 : 0.14,
        ground: groundAt(x, z),
      };
    };
    /** A point on the drawn door's face, `along` it (the door's own frame). */
    const onDoorFace = (lot: Lot, d: Drawn, along: number): [number, number] => {
      const [fnx, fnz] = FACE_N[d.face];
      return d.face < 2 ? at(lot, fnx * (d.W / 2), along) : at(lot, along, fnz * (d.L / 2));
    };
    /** A lantern on the wall beside a lot's drawn door (clear of its frame,
     *  the hash's side first, else the other; `both`: either side, a big
     *  inn's pair): how many were hung. */
    const doorLantern = (lot: Lot, id: string, cls: string, name: string, both = false): number => {
      const d = drawnDoor(lot);
      if (!d) return 0;
      const first = hh(lot.idx * 3.1 + seed * 0.01, 131) < 0.5 ? -1 : 1;
      const off = Math.max(1.2, d.w / 2 + 0.55);
      let hung = 0;
      for (const side of [first, -first]) {
        const along = d.along + side * off;
        if (Math.abs(along) > d.half - 0.35) continue;
        const [wx, wz] = onDoorFace(lot, d, along);
        if (nearDoor(wx + d.nx * 0.4, wz + d.nz * 0.4, 0.9) && Math.hypot(wx - d.x, wz - d.z) > 1.6) continue;
        bracketLantern(hung ? `${id}:b` : id, wx, d.ground + Math.max(2.35, d.h + 0.4), wz, d.nx, d.nz, cls, name);
        hung++;
        if (!both) break;
      }
      return hung;
    };
    /** A lamp hung over the drawn door (a church's: over its arch). */
    const lampOverDoor = (lot: Lot, id: string, cls: string, name: string): boolean => {
      const d = drawnDoor(lot);
      if (!d) return false;
      bracketLantern(id, d.x, d.ground + d.h + 0.62, d.z, d.nx, d.nz, cls, name);
      return true;
    };
    /** The drawn door lit from within (settlementGlow OutdoorLight.doorway):
     *  its leaf glowing, its light spilling out onto the ground. `kind` gives
     *  the light's colour and flicker (a lantern's steady warmth, a forge's
     *  or an oven's orange). */
    const doorway = (lot: Lot, id: string, kind: 'lantern' | 'hearth' | 'oven', cls: string, spill: number, glow: number): boolean => {
      const d = drawnDoor(lot);
      if (!d) return false;
      const x = d.x + d.nx * d.leaf;
      const z = d.z + d.nz * d.leaf;
      const h = d.h * 0.94;
      // The spill lies on the highest ground before the door (poolFloor);
      // the opening's glow stands on the sill (`y` its middle).
      const floorY = Math.max(d.ground, poolFloor(x + d.nx * spill * 0.45, z + d.nz * spill * 0.45, spill));
      lights.push({
        id, x, y: d.ground + 0.02 + h / 2, z, kind, cls, idx: 0, name: kind === 'lantern' ? 'Lantern' : kind === 'oven' ? 'Oven' : 'Forge',
        floorY, wall: { nx: d.nx, nz: d.nz, d: 0, mounted: false }, look: town,
        doorway: { w: d.w * 0.92, h, spill, glow },
      });
      return true;
    };
    /** The first clear spot for a fire on rings round (x, z), from `r0` out
     *  to `r1`, the angles taken from `a0` (toward, usually, the open side). */
    const clearNear = (x: number, z: number, r0: number, r1: number, a0: number, o: ClearOpts): [number, number] | null => {
      for (let r = r0; r <= r1; r += 1) {
        for (let k = 0; k < 16; k++) {
          const a = a0 + ((k % 2 ? 1 : -1) * Math.ceil(k / 2) * Math.PI) / 8;
          const px = x + Math.cos(a) * r;
          const pz = z + Math.sin(a) * r;
          if (clear(px, pz, 0.6, o)) return [px, pz];
        }
      }
      return null;
    };
    const isChurch = (n: string) => /church|chapel|cathedral|abbey|temple|mosque|synagogue|shrine|kirk/i.test(n);
    const isAlehouse = (n: string) => /tavern|\binn\b|alehouse/i.test(n);

    if (inp.isCastle) {
      // THE TEMPLATE BAILEY: the grounds' own ring (a 'gate' lot) round a
      // keep whose plan has no court of its own (its served lights hold no
      // common, grade-level fire) — the bailey IS the court.
      const keepSlot = layout.buildings.find((b) => b.name === 'Keep');
      const served = (keepSlot as (LayoutBuilding & { outdoor_lights?: { cls?: string; fy?: number | null }[] }) | undefined)?.outdoor_lights;
      const planCourt = Array.isArray(served) && served.some((l) => l.cls === 'common' && Math.abs(l.fy ?? 0) < 0.5);
      const gateIdx = layout.buildings.findIndex((b) => b.shape === 'gate');
      if (keepSlot && gateIdx >= 0 && !planCourt) {
        // (the grounds' middle, as settlementBuildings reads a gate's outside)
        // (an estate's castle stands off its map's middle: its keep then, E6 review)
        const cx = layout.kind === 'estate' ? keepSlot.x : layout.size / 2;
        const cz = layout.kind === 'estate' ? keepSlot.z : layout.size / 2;
        const gate = layout.buildings[gateIdx];
        // inside the gate: its bailey face, a few metres in
        const gy = -gate.angle * DEG;
        const gez: [number, number] = [Math.sin(gy), Math.cos(gy)];
        const outS = Math.sign((gate.x - cx) * gez[0] + (gate.z - cz) * gez[1]) || -1;
        const ix = gate.x - gez[0] * outS * (gate.l / 2 + 3.2);
        const iz = gate.z - gez[1] * outS * (gate.l / 2 + 3.2);
        const clearO: ClearOpts = { road: 1.3, foot: 0.8, door: 2.2 };
        const g = clearNear(ix, iz, 1, 7, Math.atan2(-gez[1] * outS, -gez[0] * outS) + Math.PI / 2, clearO);
        if (g) brazier(`d:bailey:gate`, g[0], g[1], 'common');
        // by the keep door
        const kd = inp.doors[keepSlot.structure_id || `lot:${layout.buildings.indexOf(keepSlot)}`];
        if (kd) {
          const ka = Math.atan2(kd[1] - keepSlot.z, kd[0] - keepSlot.x);
          const k = clearNear(kd[0], kd[1], 2.5, 8, ka + Math.PI / 3, clearO);
          if (k) brazier(`d:bailey:keep`, k[0], k[1], 'common');
        }
      }
    } else {
      // A TOWN or a VILLAGE (WP-TOWNLIGHTS; the header above says what and why).
      const mx = lots.reduce((acc, l) => acc + l.slot.x, 0) / Math.max(1, lots.length);
      const mz = lots.reduce((acc, l) => acc + l.slot.z, 0) / Math.max(1, lots.length);
      const byMiddle = (p: Lot, q: Lot) =>
        Math.hypot(p.slot.x - mx, p.slot.z - mz) - Math.hypot(q.slot.x - mx, q.slot.z - mz) || p.idx - q.idx;
      const bySize = (p: Lot, q: Lot) => q.slot.w * q.slot.l - p.slot.w * p.slot.l || p.idx - q.idx;
      const isSmithy = (n: string) => /smith|forge/i.test(n);
      const isBakery = (n: string) => /bak(er|ery|ehouse|house)/i.test(n);
      const rural = inp.rural;

      // THE ALEHOUSES: a lantern by the door (a pair at a big inn) and the
      // open door's light on the street, until it shuts (late). A village
      // has the one nearest its middle.
      const ales = lots.filter((l) => isAlehouse(l.slot.name)).sort(byMiddle);
      for (const l of rural ? ales.slice(0, 1) : ales.slice(0, 4)) {
        const big = /\binn\b/i.test(l.slot.name) || l.slot.w * l.slot.l >= 180;
        doorLantern(l, `d:ale:${l.idx}`, 'late', 'Lantern', big);
        doorway(l, `d:ale:${l.idx}:door`, 'lantern', 'late', 4.2, 0.78);
      }

      // THE CHURCH: a lamp over its door, all night (sacred: a LAMP burns
      // whatever the hour; out of doors, whenever it is dark). The largest
      // three in a town, one in a village. A lot with no door of its own
      // has it on a post beside the entrance instead.
      const churches = lots.filter((l) => isChurch(l.slot.name)).sort(bySize).slice(0, rural ? 1 : 3);
      for (const l of churches) {
        if (lampOverDoor(l, `d:church:${l.idx}`, 'sacred', 'Church Lamp')) continue;
        if (!l.door) continue;
        const side = hh(l.idx, 151) < 0.5 ? -1 : 1;
        const [fnx, fnz] = FACE_N[l.doorFace];
        const nx = fnx * l.c + fnz * l.s;
        const nz = -fnx * l.s + fnz * l.c;
        const px = l.door[0] + nx * 1.0 + -nz * side * 1.6;
        const pz = l.door[1] + nz * 1.0 + nx * side * 1.6;
        if (clear(px, pz, 0.3, { road: 0.6, foot: 0.3, door: 1.0 })) postLantern(`d:church:${l.idx}`, px, pz, 'sacred', 'Church Lamp');
      }

      // THE SMITHY: the forge's glow out of its open door, flickering,
      // dusk to bedtime. THE BAKEHOUSE: its oven's, before dawn (early).
      const smithies = lots.filter((l) => isSmithy(l.slot.name)).sort(byMiddle).slice(0, rural ? 1 : 3);
      for (const l of smithies) doorway(l, `d:forge:${l.idx}`, 'hearth', 'common', 4.4, 0.85);
      const bakeries = lots.filter((l) => isBakery(l.slot.name)).sort(byMiddle).slice(0, rural ? 1 : 3);
      for (const l of bakeries) doorway(l, `d:oven:${l.idx}`, 'oven', 'early', 3.2, 0.8);

      if (rural) {
        // THE GREEN: a fire on the clear ground nearest the middle.
        const green = clearNear(mx, mz, 0, 45, hh(seed, 141) * Math.PI * 2, { road: 1.6, foot: 3, door: 3 });
        if (green) brazier('d:green', green[0], green[1], 'common');
      } else {
        // THE LORD'S HOUSE, or the largest hall in the town: a torch either
        // side of its door, dusk to bedtime. (A town's lord, where it has
        // one, lives in the manor or the hall; else the greatest house.)
        const hallish = lots.filter((l) => /manor|lord|palace|guildhall|\bhall\b/i.test(l.slot.name)).sort(bySize);
        const houses = lots.filter((l) => l.slot.district === 'Residential' && /house/i.test(l.slot.name)).sort(bySize);
        const lord = hallish[0] ?? houses[0];
        const ld = lord ? drawnDoor(lord) : null;
        if (lord && ld) {
          const off = ld.w / 2 + 0.6;
          for (const side of [-1, 1]) {
            const along = ld.along + side * off;
            if (Math.abs(along) > ld.half - 0.3) continue;
            const [wx, wz] = onDoorFace(lord, ld, along);
            torchBracket(`d:lord:${lord.idx}:${side}`, wx, ld.ground + Math.max(2.3, ld.h + 0.25), wz, ld.nx, ld.nz, 'common');
          }
        }

        // THE MARKET CROSS: one cresset in the middle of the market place —
        // in the aisle between its middle rows of stalls (the stalls above
        // lay their rows across the square's length), dusk to bedtime.
        layout.buildings.forEach((slot, idx) => {
          if (!/market/i.test(slot.name)) return;
          if (lights.some((l) => l.id.startsWith('d:market:'))) return;
          const yaw = -slot.angle * DEG;
          const c = Math.cos(yaw);
          const s = Math.sin(yaw);
          const rows = Math.max(2, Math.min(4, Math.floor(slot.l / 8)));
          const oz = rows % 2 === 0 ? 0 : 0.5 * (slot.l / rows) * 0.86;
          const x = slot.x + oz * s;
          const z = slot.z + oz * c;
          // (the stalls' clearance from any building, as above)
          if (nearDoor(x, z, 2.5) || field.footAt(x, z) < STALL_CLEAR) return;
          cresset(`d:market:${idx}`, x, z, 'common');
        });

        // THE GATES: where the town's great roads END — the far ends of the
        // king's road and the arterials, where they give out into the tracks
        // (a town has no wall; this is where one comes in) — a brazier either
        // side of the road, a few paces in, the watch's (all night). The two
        // most apart, the king's road's first, then the farthest out.
        const home = lots.filter((l) => l.slot.district === 'Residential');
        const mk = layout.buildings.find((b) => /market/i.test(b.name));
        const tx = mk ? mk.x : home.reduce((acc, l) => acc + l.slot.x, 0) / Math.max(1, home.length);
        const tz = mk ? mk.z : home.reduce((acc, l) => acc + l.slot.z, 0) / Math.max(1, home.length);
        const rank: Record<string, number> = { kings_road: 0, arterial: 1 };
        const mains = layout.roads.filter((r) => r.type in rank);
        const endKey = (x: number, z: number) => `${Math.round(x * 10)}:${Math.round(z * 10)}`;
        const degree = new Map<string, number>();
        for (const r of mains) {
          for (const k of [endKey(r.x1, r.z1), endKey(r.x2, r.z2)]) degree.set(k, (degree.get(k) ?? 0) + 1);
        }
        const gates: { x: number; z: number; ux: number; uz: number; hw: number; a: number; d: number; rank: number }[] = [];
        for (const r of mains) {
          const len = Math.hypot(r.x2 - r.x1, r.z2 - r.z1);
          if (len < 4) continue;
          const width = ({ kings_road: 5.4, arterial: 3.6 } as Record<string, number>)[r.type] ?? 3.6;
          for (const [ex, ez, ox, oz] of [[r.x1, r.z1, r.x2, r.z2], [r.x2, r.z2, r.x1, r.z1]]) {
            if (degree.get(endKey(ex, ez)) !== 1) continue;
            const d = Math.hypot(ex - tx, ez - tz);
            if (d < 60) continue;
            // (u points OUT of the town, along the road's last run)
            gates.push({ x: ex, z: ez, ux: (ex - ox) / len, uz: (ez - oz) / len, hw: width / 2, a: Math.atan2(ez - tz, ex - tx), d, rank: rank[r.type] });
          }
        }
        gates.sort((p, q) => p.rank - q.rank || q.d - p.d || p.a - q.a);
        const taken: typeof gates = [];
        for (const g of gates) {
          if (taken.length >= 2) break;
          if (taken.some((t) => Math.abs(Math.atan2(Math.sin(g.a - t.a), Math.cos(g.a - t.a))) < Math.PI / 2)) continue;
          let both = 0;
          for (const side of [-1, 1]) {
            for (const back of [3, 5, 7, 9, 1]) {
              const x = g.x - g.ux * back + -g.uz * side * (g.hw + 1.5);
              const z = g.z - g.uz * back + g.ux * side * (g.hw + 1.5);
              if (!clear(x, z, 0.5, { road: 0.8, foot: 1.0, door: 2.0 })) continue;
              brazier(`d:gate:${taken.length}:${side}`, x, z, 'watch');
              both++;
              break;
            }
          }
          if (both) taken.push(g);
        }
      }
    }
  }

  yield;
  const all = [trunks, crowns, crownShadows, bushes, conifers, hurdles, woodpiles, barrels, carts, hay, stalls, awnings, produce, stallWares, ironBox, ironDrum];
  const dynamicBuckets = new Set([stalls, awnings, stallWares]);
  for (const b of all) b.commit(dynamicBuckets.has(b));
  // (MKT-b) a stall answers a click on its frame, awning, or counter wares by thin instance
  const stallMeshes = !inp.isCastle ? [stalls.mesh, awnings.mesh, stallWares.mesh] : [];
  for (const m of stallMeshes) m.thinInstanceEnablePicking = true;

  const flagField = createFlag(scene, 'dress:stallFlagField', 'field');
  const flagCharge = createFlag(scene, 'dress:stallFlagCharge', 'charge');
  const flagPole = MeshBuilder.CreateBox('dress:stallFlagPole', { size: 1 }, scene);
  for (const fm of [flagField, flagCharge, flagPole]) { fm.material = mat; fm.isPickable = false; fm.setEnabled(false); }
  const windA = hh(seed, 77) * Math.PI * 2;
  const [wx, wz] = [Math.cos(windA), Math.sin(windA)];
  let lastStallSyncKey = '';
  const syncMarketStalls = (serverStalls: readonly MarketStallVisual[] | null, openDefault = true): void => {
    if (!serverStalls?.length) {
      const show = openDefault && stallSpots.length > 0;
      awnings.mesh.setEnabled(show); stallWares.mesh.setEnabled(show);
      flagField.setEnabled(false); flagCharge.setEnabled(false); flagPole.setEnabled(false);
      lastStallSyncKey = `fb:${show ? 1 : 0}`;
      return;
    }
    const key = serverStalls.map((s) => `${s.x.toFixed(1)},${s.z.toFixed(1)},${s.yaw.toFixed(2)},${s.open ? 1 : 0},${s.banner ? `${s.banner.field.join(',')}:${s.banner.charge.join(',')}` : ''}`).join('|');
    if (key === lastStallSyncKey) return;
    lastStallSyncKey = key;
    const sMats: number[] = [], aMats: number[] = [], aCols: number[] = [], wMats: number[] = [], wCols: number[] = [];
    const pMats: number[] = [], pCols: number[] = [], fMats: number[] = [], fFieldCols: number[] = [], fChargeCols: number[] = [];
    stallSpots.length = 0; stallWareOwner.length = 0;
    let anyOpen = false;
    const pushYaw = (arr: number[], x: number, y: number, z: number, yaw: number, sx: number, sy: number, sz: number) => {
      const c = Math.cos(yaw), s = Math.sin(yaw);
      arr.push(c * sx, 0, -s * sx, 0, 0, sy, 0, 0, s * sz, 0, c * sz, 0, x, y, z, 1);
    };
    serverStalls.forEach((st, i) => {
      const y = groundAt(st.x, st.z) - 0.02;
      stallSpots.push({ x: st.x, z: st.z, yaw: st.yaw });
      pushYaw(sMats, st.x, y, st.z, st.yaw, 1, 1, 1);
      const awnCol = pick(AWNING, hh(i * 19 + seed, 5));
      if (st.open) { anyOpen = true; pushYaw(aMats, st.x, y, st.z, st.yaw, 1, 1, 1); }
      else aMats.push(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, st.x, y - 5, st.z, 1);
      aCols.push(awnCol[0], awnCol[1], awnCol[2], 1);
      const sc = Math.cos(st.yaw), ss = Math.sin(st.yaw);
      const wares = 2 + Math.floor(hh(i * 19 + seed, 6) * 2), ware = pick(PRODUCE, hh(i * 19 + seed, 7));
      for (let j = 0; j < wares; j++) {
        const lx = ((j + 0.5) / wares - 0.5) * 1.6, px = st.x + lx * sc + 0.6 * ss, pz = st.z - lx * ss + 0.6 * sc;
        const sz = 0.26 + hh(i * 19 + seed, 8 + j) * 0.08;
        const col = j === 1 && hh(i * 19 + seed, 12) < 0.4 ? pick(PRODUCE, hh(i * 19 + seed, 13)) : ware;
        if (st.open) pushYaw(wMats, px, y + 0.9, pz, hh(i * 19 + seed, 9 + j) * 6.28, sz, sz * 0.8, sz);
        else wMats.push(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, px, y - 5, pz, 1);
        wCols.push(col[0], col[1], col[2], 1);
        stallWareOwner.push(i);
      }
      if (st.open && st.banner) {
        const [fx, fz] = stallPoint(st, 1.08, 0.86), fy = groundAt(fx, fz) + 2.18, poleH = 1.35, len = 0.95;
        pMats.push(0.055, 0, 0, 0, 0, poleH, 0, 0, 0, 0, 0.055, 0, fx, fy + poleH / 2, fz, 1);
        pCols.push(0.27, 0.19, 0.12, 1);
        fMats.push(wx * len, 0, wz * len, 0, 0, len * 0.56, 0, 0, -wz * len, 0, wx * len, 0, fx, fy + poleH - len * 0.3, fz, 1);
        fFieldCols.push(st.banner.field[0] * 0.85, st.banner.field[1] * 0.85, st.banner.field[2] * 0.85, 1);
        fChargeCols.push(st.banner.charge[0] * 0.85, st.banner.charge[1] * 0.85, st.banner.charge[2] * 0.85, 1);
      }
    });
    const setBuf = (m: Mesh, mats: number[], cols?: number[], enable = true) => {
      m.setEnabled(enable);
      if (!mats.length) return;
      m.thinInstanceSetBuffer('matrix', new Float32Array(mats), 16, false);
      if (cols) m.thinInstanceSetBuffer('color', new Float32Array(cols), 4, false);
      if (enable) m.thinInstanceRefreshBoundingInfo(false);
    };
    setBuf(stalls.mesh, sMats, undefined, true);
    setBuf(awnings.mesh, aMats, aCols, anyOpen);
    setBuf(stallWares.mesh, wMats, wCols, anyOpen && wMats.length > 0);
    const hasFlags = fMats.length > 0;
    setBuf(flagPole, pMats, pCols, hasFlags);
    setBuf(flagField, fMats, fFieldCols, hasFlags);
    setBuf(flagCharge, fMats, fChargeCols, hasFlags);
  };
  const counts: Record<string, number> = {};
  let tris = 0;
  for (const b of all) {
    counts[b.mesh.name.replace('dress:', '')] = b.count;
    if (b !== crownShadows) tris += (b.mesh.getTotalIndices() / 3) * b.count;
  }
  counts.triangles = Math.round(tris);
  counts.gardens = gardens;
  counts.orchards = orchards;
  counts.stallsBuilt = stallCount;

  // Trees and awnings cast (a crown's shadow on a lane is half of what
  // makes it read as a tree) — a crown through its 20-triangle stand-in, a
  // trunk not at all (a line the width of a shadow texel). Everything
  // receives, or a barrel in a house's shadow would glow sunlit.
  //
  // What else casts is the SOLID small things, whose shadow is what sets
  // them on the ground: bushes (a bush without one floats — the user,
  // 2026-09-25: "some outside objects are not currently casting shadows,
  // like certain bushes"), haystacks and carts (a rick is a dome two metres
  // across, a cart's wheels and bed are its shape), and the wattle hurdles
  // (a fence line across a garden is a band of shade from any low sun). Each
  // source is one draw per cascade however many it holds (thin instances,
  // no per-instance culling in the explicit list) — +12 on medium, +16 on
  // high — and all four are a few thousand triangles in a castle's grounds.
  // Still nothing: woodpiles (they lean on a wall, in its shade), stall
  // frames (posts under an awning that already casts), barrels and produce
  // (a texel or two), and the gable ends in settlementBuildings (a house's
  // walls and roof slopes already throw the whole gable's shadow).
  const casters = [
    crownShadows.mesh, conifers.mesh, awnings.mesh,
    bushes.mesh, hay.mesh, carts.mesh, hurdles.mesh,
  ].filter((m) => m.isEnabled() || m === awnings.mesh);
  const receivers = [...all.filter((b) => b !== crownShadows).map((b) => b.mesh), flagField, flagCharge, flagPole]
    .filter((m) => m.isEnabled() || m === awnings.mesh || m === stalls.mesh || m === stallWares.mesh || m === flagField || m === flagCharge || m === flagPole);
  counts.lights = lights.length;
  return {
    casters, receivers, counts, lights,
    stalls: stallSpots, stallMeshes, stallWaresMesh: stallWares.mesh, stallWareOwner, syncMarketStalls, wildTrees,
  };
}

/** The stocks' plank seat top and gallows' scaffold deck top above ground (re-exported for SettlementTier). */
export { GALLOWS_DECK_Y, STOCKS_SEAT_Y };

export type JusticePropKind = 'stocks' | 'pillory' | 'flog' | 'gallows';
/** One held subject's prop: `x, z` where his body is held, `yaw` the way he faces (the square). */
export interface JusticeProp { kind: JusticePropKind; x: number; z: number; yaw: number }
/** Active justice prop spot with its subject floor lift (`STOCKS_SEAT_Y`, `GALLOWS_DECK_Y`, or `0`). */
export interface JusticeSpot extends JusticeProp { liftY: number }
/** Output of `buildJusticeProps`: 1 merged WebGPU-safe mesh, walker collision footprints, and active spots. */
export interface JusticePropsOutput {
  mesh: Mesh | null;
  solid: [number, number][];
  spots: JusticeSpot[];
  dispose(): void;
}
/** Hook registered on `scene.metadata.lifePermStocks` by settlementLife to suppress permanent empty stocks. */
export interface PermStocksCtrl {
  readonly x: number;
  readonly z: number;
  setSuppressed(suppressed: boolean, owner?: number): void;
  release(owner: number): void;
}

const justiceGeoCache: Partial<Record<JusticePropKind, Geo>> = {};
function justiceGeoFor(kind: JusticePropKind): Geo {
  let g = justiceGeoCache[kind];
  if (!g) {
    g = kind === 'stocks' ? stocksGeo()
      : kind === 'pillory' ? pilloryGeo()
        : kind === 'gallows' ? gallowsGeo()
          : whippingPostGeo();
    justiceGeoCache[kind] = g;
  }
  return g;
}

let justiceGen = 0;

/**
 * PUBLIC JUSTICE ON THE GREEN (Epic 2.5 Part B): stocks, pillory, whipping post and gallows,
 * one per active subject, baked into ONE merged vertex-coloured mesh (3 vertex buffers: pos/nrm/col,
 * WebGPU-safe) on the kit's detail material, never pickable. Local frame: subject at origin facing +z.
 * Automatically suppresses any permanent empty stocks (`scene.metadata.lifePermStocks`) occupying the spot.
 */
export function buildJusticeProps(
  scene: Scene, items: readonly JusticeProp[], groundAt: (x: number, z: number) => number,
): JusticePropsOutput {
  const baker = new Baker();
  const solid: [number, number][] = [];
  const spots: JusticeSpot[] = [];
  for (const it of items) {
    const base = groundAt(it.x, it.z);
    baker.add(justiceGeoFor(it.kind), placeGeo(it.x, base, it.z, it.yaw));
    const liftY = it.kind === 'stocks' ? STOCKS_SEAT_Y : it.kind === 'gallows' ? GALLOWS_DECK_Y : 0;
    spots.push({ kind: it.kind, x: it.x, z: it.z, yaw: it.yaw, liftY });
    const c = Math.cos(it.yaw);
    const s = Math.sin(it.yaw);
    const at = (lx: number, lz: number): [number, number] => [it.x + c * lx + s * lz, it.z - s * lx + c * lz];
    if (it.kind === 'stocks') {
      solid.push(at(-0.55, 0.62), at(0, 0.62), at(0.55, 0.62));
    } else if (it.kind === 'pillory') {
      solid.push(at(-0.45, 0.36), at(0, 0.36), at(0.45, 0.36));
    } else if (it.kind === 'gallows') {
      for (const lx of [-1.35, -0.68, 0, 0.68, 1.35]) solid.push(at(lx, 1.2));
      for (const lx of [-1.35, -0.68, 0.68, 1.35]) solid.push(at(lx, -1.2));
      for (const lz of [-0.6, 0, 0.6]) solid.push(at(-1.4, lz), at(1.4, lz));
      solid.push(at(-0.52, -1.65), at(0.52, -1.65), at(-0.52, -2.1), at(0, -2.15), at(0.52, -2.1));
    } else {
      solid.push(at(0, 0.6));
    }
  }
  const mesh = baker.mesh('dress:justice', scene);
  if (mesh) mesh.material = settlementKit(scene).detailMat;
  const token = ++justiceGen;
  const perm = (scene.metadata as { lifePermStocks?: PermStocksCtrl } | null)?.lifePermStocks ?? null;
  const suppresses = !!perm && spots.some((sp) => Math.hypot(sp.x - perm.x, sp.z - perm.z) < 5.5);
  if (perm) perm.setSuppressed(suppresses, token);
  return {
    mesh,
    solid,
    spots,
    dispose: () => {
      mesh?.dispose();
      perm?.release(token);
    },
  };
}

function smooth(a: number, b: number, x: number): number {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return t * t * (3 - 2 * t);
}
