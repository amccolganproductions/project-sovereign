import { ArcRotateCamera, type Mesh, type Scene, ShadowGenerator } from '@babylonjs/core';
import type { LayoutBuilding, SettlementLayout } from '../net/BackendAPI';
import { worldDateKey } from '../core/timeBus';
import { atmosphereOf } from './atmosphere';
import { settlementKit } from './settlementKit';
import type { GroundField, GroundRect } from './settlementGround';
import { roadWidth } from './settlementLand';
import {
  createPlotBed,
  createPlotFence,
  createPlotHedge,
  createPlotRow,
  createPlotShed,
  createPlotStick,
  createPlotWall,
} from './settlementPlotProps';

/**
 * TOFTS AND CROFTS — every house's plot bounded, its back land worked.
 *
 * The user, 2026-09-26: "The towns read empty still. I think it's missing
 * borders for the plots, maybe fences or hedges, with things going on in the
 * garden land. Obviously there will be places with more grassy leaning
 * places, but also ones with a lot more vegetation. We could roll for the
 * towns."
 *
 * THE PLOTS ARE DERIVED, NOT SERVED. The layout generator (backend
 * db/test_tier3_voronoi.py) cuts the land into Voronoi cells, runs the lanes
 * down the cell edges and stands each building at its cell's centroid — but
 * only the buildings and the lanes reach the client; the cells do not. So a
 * plot here is the house's own frame grown by a toft in front, a strip each
 * side and a croft behind (the reaches scale with how far apart the houses
 * stand, and shrink toward a town's centre), then cut back:
 *   - by every neighbouring building — on the line halfway across the GAP
 *     between the two footprints (not between the centres, or a great house
 *     would lose its eaves to a cottage's garden), the same line from both
 *     sides, so two plots meet on one fence;
 *   - by every lane that crosses it — the fence stands a verge back from the
 *     lane's edge (a door's spur does not cut a plot; it is its gate).
 * Every cut is a half-plane, so a plot stays convex, and each edge remembers
 * what made it: a neighbour (a shared boundary, laid once), a lane (the
 * frontage), or the reach (the croft's back and sides, onto open ground).
 *
 * THE ROLL. Per settlement, a hash of its id (crc32, never Math.random):
 *   - greenness, 0 open and grassy (low trimmed boundaries, few trees, bare
 *     turf) .. 1 lush and overgrown (tall thick hedges with trees standing
 *     out of them, orchards, scrub and brambles in the corners); a village
 *     leans greener than a town, a river lusher, hill country barer;
 *   - the boundary style, hurdles / hedges / walls / mixed, weighted by the
 *     land: drystone in hill country and on a coast, hedges in the lowlands,
 *     wattle between a town's tofts.
 * A town centre stays tight: small plots, fenced to the street, little
 * green. Villages (crofts are the essence of a village) run bigger and
 * looser, and often leave the toft open to the lane.
 *
 * THE GARDEN LAND is a mix per plot, from its size and the household's kind:
 * a house has raised beds in rows (bare earth in winter, young rows in
 * spring), herbs, a fruit tree or an orchard, a hen house, a pigsty with its
 * pen and a dung heap, skeps on a bench, a woodpile along the fence, a water
 * butt, washing on a line; a farm is its yard's beasts' houses; an apiary is
 * its skeps; a churchyard is its wall and a yew. A trade's lot is only
 * bounded — its yard is the town-life pass's, not this one's.
 *
 * PLACEMENT LAWS are the dressing's (settlementDressing.ts) and run through
 * its own `clear` and occupancy grid: never on a lane, never before a door,
 * never in a footprint, never on another piece of dressing, never pickable.
 * This pass runs BEFORE the dressing's own yards, so the gardens, woodpiles
 * and carts it places afterwards find the plots' land taken and go round it.
 *
 * COST. Thin instances throughout. Pieces that match the dressing's own
 * sources (hurdle pens, bushes, fruit trees, woodpiles, barrels, heaps,
 * skeps) go into ITS buckets — no new draw at all; the rest are seven new
 * sources (fence, wall, hedge, shed; bed, row, stick) plus ONE shadow caster:
 * a plain box per boundary piece and shed, on a layer the camera does not
 * draw (the dressing's crownShadows trick), so the boundaries throw their
 * shadows for 10 triangles a piece in each cascade. The small detail (rows of
 * greens, sticks) is switched off past a camera radius where it is sub-pixel.
 * Measured on the look bench (gfx medium): +8..+18 draws; no texture, no
 * render target.
 *
 * SEASON. Read once, when the settlement is built (the world's date, or the
 * `?season=` look-dev hatch): winter beds are dug earth with a row or two of
 * worts and leeks, spring's rows are young, summer's full, autumn's thinning.
 */

type RGB = readonly [number, number, number];
type P2 = [number, number];

/** A dressing bucket, as settlementDressing.ts's Bucket is. */
export interface PlotSink {
  put(x: number, y: number, z: number, yaw: number, sx: number, sy: number, sz: number, col?: RGB): void;
}

export interface PlotInput {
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
  /** The dressing's placement tests (settlementDressing.ts). */
  clear: (x: number, z: number, r: number, o?: { road?: number; foot?: number; door?: number; ignoreOcc?: boolean }) => boolean;
  occupied: (x: number, z: number, r: number) => boolean;
  occupy: (x: number, z: number, r: number) => void;
  nearDoor: (x: number, z: number, r: number) => boolean;
  baseY: (x: number, z: number, r: number) => number;
  /** (PLAN_CT2 R7) By a moat's or a ditch's lip, or on a cut (the dressing's test): no boundary piece stands there. */
  onCut?: (x: number, z: number, r?: number) => boolean;
  /** The dressing's own sources, for the pieces that match them. */
  into: {
    hurdles: PlotSink;
    bushes: PlotSink;
    trunks: PlotSink;
    crowns: PlotSink;
    crownShadows: PlotSink;
    woodpiles: PlotSink;
    barrels: PlotSink;
    produce: PlotSink;
  };
}

export type BoundaryStyle = 'hurdles' | 'hedges' | 'walls' | 'mixed';

export interface PlotRoll {
  key: string;
  /** 0 open and grassy .. 1 lush and overgrown. */
  greenness: number;
  boundary: BoundaryStyle;
  hills: boolean;
}

// ---------------------------------------------------------------------------
// The roll
// ---------------------------------------------------------------------------

let crcTable: Uint32Array | null = null;
function crc32(s: string): number {
  if (!crcTable) {
    crcTable = new Uint32Array(256);
    for (let n = 0; n < 256; n++) {
      let c = n;
      for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
      crcTable[n] = c >>> 0;
    }
  }
  let c = 0xffffffff;
  for (let i = 0; i < s.length; i++) c = crcTable[(c ^ s.charCodeAt(i)) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

/** A 0..1 roll of the settlement's key and a salt (zlib.crc32-compatible). */
const roll01 = (key: string, salt: string): number => crc32(`${key}|${salt}`) / 4294967296;

const clamp01 = (x: number): number => Math.min(1, Math.max(0, x));

function pickW<T extends string>(r: number, w: Record<T, number>): T {
  const keys = Object.keys(w) as T[];
  const total = keys.reduce((a, k) => a + Math.max(0, w[k]), 0);
  let acc = 0;
  for (const k of keys) {
    acc += Math.max(0, w[k]);
    if (r * total < acc) return k;
  }
  return keys[keys.length - 1];
}

/**
 * The settlement's roll: its id (the layout's name carries it, "Town_loc_…")
 * hashed with crc32, so a town reads the same on every visit and no two read
 * alike.
 */
export function rollPlots(layout: SettlementLayout, rural: boolean): PlotRoll {
  const key = /loc_[0-9a-f-]+/i.exec(layout.name ?? '')?.[0] ?? `${layout.name ?? 'settlement'}|${layout.seed | 0}`;
  const hills = layout.elevation_type === 'hills' || layout.elevation_type === 'mountains';
  let g = roll01(key, 'green');
  g = rural ? 0.2 + 0.8 * g : 0.85 * g;
  if (layout.has_river) g += 0.08;
  if (hills) g -= 0.1;
  g = clamp01(g);
  const w: Record<BoundaryStyle, number> = { hurdles: 1.0, hedges: 1.0, walls: 0.25, mixed: 0.9 };
  if (hills) {
    w.walls += 1.8;
    w.hedges *= 0.6;
  } else {
    w.hedges += 0.6;
  }
  if (layout.has_coast) w.walls += 0.6;
  if (!rural) w.hurdles += 0.5;
  w.hedges += g * 0.8;
  return { key, greenness: g, boundary: pickW(roll01(key, 'bound'), w), hills };
}

type Season = 'winter' | 'spring' | 'summer' | 'autumn';

/** The season of the world's date ('YYYY-MM-DD', timeBus.worldDateKey); an
 *  unknown date is early March, as sun.ts's fallback is. Look-dev hatch in
 *  the ?sky= convention: `?season=summer` forces one. */
function seasonNow(): Season {
  try {
    const q = new URLSearchParams(location.search).get('season');
    if (q === 'winter' || q === 'spring' || q === 'summer' || q === 'autumn') return q;
  } catch {
    /* headless tooling */
  }
  const m = /^\d{4}-(\d{2})-/.exec(worldDateKey() ?? '');
  const month = m ? parseInt(m[1], 10) : 3;
  if (month === 11 || month === 12 || month <= 2) return 'winter';
  if (month <= 4) return 'spring';
  if (month <= 8) return 'summer';
  return 'autumn';
}

// ---------------------------------------------------------------------------
// Convex polygons with tagged edges
// ---------------------------------------------------------------------------

/** Edge tags: a neighbour's building index (>= 0), or one of these. */
const TAG_REACH = -1;
const TAG_ROAD = -2;
const TAG_PAL = -3;

// (the user on castle_town5, 11-19: "Could those particular buildings cope with either no garden or a garden that's
// cut to fit? ... moving the walls more isn't reasonable") A castle's PALISADE as served (db/palisade.py) is never
// moved for ground: a plot it crosses is cut to its own side - PAL_IN clear inside (the stakes, their walk 1.25 m in,
// timberWorks.ts, and a metre), PAL_OUT outside - and one cut under PAL_KEEP of its area is dropped (the house keeps
// no garden). The served castle gardens are cut the same way, server side (palisade.fit_gardens).
const PAL_IN = 2.25;
const PAL_OUT = 1.2;
const PAL_KEEP = 0.4;

/** A served palisade's segments [ax, az, bx, bz, ix, iz] (`i` into the ward: each run has its ward on its left). */
export function palisadeSegs(layout: SettlementLayout): number[][] {
  const out: number[][] = [];
  for (const r of layout.town_castle?.palisadeRuns ?? layout.palisade ?? []) {
    const n = r.closed ? r.pts.length : r.pts.length - 1;
    for (let k = 0; k < n; k++) {
      const [ax, az] = r.pts[k];
      const [bx, bz] = r.pts[(k + 1) % r.pts.length];
      const L = Math.hypot(bx - ax, bz - az);
      if (L > 0.05) out.push([ax, az, bx, bz, -(bz - az) / L, (bx - ax) / L]);
    }
  }
  return out;
}

/** The nearest segment's distance from (x, z) and whether the point stands on its ward side. */
export function palisadeNear(segs: number[][], x: number, z: number): { d: number; inside: boolean; s: number[] | null } {
  let best = { d: Infinity, inside: false, s: null as number[] | null };
  for (const s of segs) {
    const [ax, az, bx, bz, ix, iz] = s;
    const dx = bx - ax;
    const dz = bz - az;
    const t = Math.max(0, Math.min(1, ((x - ax) * dx + (z - az) * dz) / (dx * dx + dz * dz)));
    const d = Math.hypot(x - ax - dx * t, z - az - dz * t);
    if (d < best.d) best = { d, inside: (x - ax) * ix + (z - az) * iz > 0, s };
  }
  return best;
}

/** Whether (x, z) with radius r keeps clear of the stakes and their walk (PAL_IN / PAL_OUT). */
export function palisadeClear(segs: number[][], x: number, z: number, r: number): boolean {
  if (!segs.length) return true;
  const n = palisadeNear(segs, x, z);
  return n.d >= r + (n.inside ? PAL_IN : PAL_OUT);
}

/** A convex polygon, counter-clockwise in (x, z); t[k] tags edge p[k]->p[k+1]. */
interface TPoly {
  p: P2[];
  t: number[];
}

/** Keep the side of the line through (ox, oz) where (q - o) . n <= 0. */
function clipHalf(poly: TPoly, ox: number, oz: number, nx: number, nz: number, tag: number): TPoly {
  const out: TPoly = { p: [], t: [] };
  const n = poly.p.length;
  const side = (q: P2) => (q[0] - ox) * nx + (q[1] - oz) * nz;
  for (let k = 0; k < n; k++) {
    const a = poly.p[k];
    const b = poly.p[(k + 1) % n];
    const sa = side(a);
    const sb = side(b);
    const cut = (): P2 => {
      const f = sa / (sa - sb);
      return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f];
    };
    if (sa <= 0) {
      out.p.push(a);
      out.t.push(poly.t[k]);
      if (sb > 0) {
        out.p.push(cut());
        out.t.push(tag);
      }
    } else if (sb <= 0) {
      out.p.push(cut());
      out.t.push(poly.t[k]);
    }
  }
  // drop zero-length edges
  const q: TPoly = { p: [], t: [] };
  for (let k = 0; k < out.p.length; k++) {
    const a = out.p[k];
    const b = out.p[(k + 1) % out.p.length];
    if (Math.hypot(b[0] - a[0], b[1] - a[1]) < 1e-4) continue;
    q.p.push(a);
    q.t.push(out.t[k]);
  }
  return q;
}

function area(p: P2[]): number {
  let a = 0;
  for (let k = 0; k < p.length; k++) {
    const [x0, z0] = p[k];
    const [x1, z1] = p[(k + 1) % p.length];
    a += x0 * z1 - x1 * z0;
  }
  return a / 2;
}

/** Signed distance INTO a counter-clockwise convex polygon (positive
 *  inside: the nearest edge's clearance; negative outside, approximately). */
function inDepth(p: P2[], x: number, z: number): number {
  let d = Infinity;
  for (let k = 0; k < p.length; k++) {
    const [ax, az] = p[k];
    const [bx, bz] = p[(k + 1) % p.length];
    const ex = bx - ax;
    const ez = bz - az;
    const l = Math.hypot(ex, ez) || 1;
    // the inward normal of a CCW edge is its left normal (-ez, ex)
    const s = ((x - ax) * -ez + (z - az) * ex) / l;
    if (s < d) d = s;
  }
  return d;
}

// ---------------------------------------------------------------------------
// Buckets (this pass's own sources)
// ---------------------------------------------------------------------------

class Bucket implements PlotSink {
  readonly mats: number[] = [];
  readonly cols: number[] = [];
  constructor(readonly mesh: Mesh) {
    mesh.isPickable = false;
  }
  put(x: number, y: number, z: number, yaw: number, sx: number, sy: number, sz: number, col?: RGB): void {
    const c = Math.cos(yaw);
    const s = Math.sin(yaw);
    this.mats.push(c * sx, 0, -s * sx, 0, 0, sy, 0, 0, s * sz, 0, c * sz, 0, x, y, z, 1);
    const k = col ?? [1, 1, 1];
    this.cols.push(k[0], k[1], k[2], 1);
  }
  get count(): number {
    return this.mats.length / 16;
  }
  commit(): void {
    if (this.mats.length === 0) {
      this.mesh.setEnabled(false);
      return;
    }
    this.mesh.thinInstanceSetBuffer('matrix', new Float32Array(this.mats), 16);
    this.mesh.thinInstanceSetBuffer('color', new Float32Array(this.cols), 4);
    // Everything receives: a bed in a house's shadow would glow sunlit.
    this.mesh.receiveShadows = true;
  }
}

/** Integer-free hash to 0..1 of a few numbers (the dressing's). */
function hh(a: number, b: number, c = 0): number {
  const n = Math.sin(a * 12.9898 + b * 78.233 + c * 37.719) * 43758.5453;
  return n - Math.floor(n);
}
const pick = <T>(list: readonly T[], r: number): T => list[Math.min(list.length - 1, Math.floor(r * list.length))];
const mul = (c: RGB, k: number): RGB => [c[0] * k, c[1] * k, c[2] * k];
const lerpC = (a: RGB, b: RGB, t: number): RGB => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
/** World yaw that lays a thing's local +x along (dx, dz) (Bucket.put's). */
const yawAlong = (dx: number, dz: number): number => Math.atan2(-dz, dx);

// Colours: albedo-like, tuned under the house grade (ACES, exposure 1.45).
const WITHY_TINTS: RGB[] = [
  [1.0, 1.0, 1.0],
  [0.92, 0.9, 0.86],
  [0.84, 0.84, 0.86], // silvered, an old run
  [1.04, 0.98, 0.9],
];
const HEDGE: RGB[] = [
  [0.25, 0.34, 0.14], // hawthorn
  [0.22, 0.31, 0.13],
  [0.2, 0.28, 0.14], // blackthorn, darker
  [0.27, 0.35, 0.15],
  [0.24, 0.32, 0.15], // hazel
];
const STONE_LOW: RGB[] = [
  [0.6, 0.58, 0.54], // limestone rubble
  [0.56, 0.55, 0.53],
  [0.58, 0.54, 0.48], // sandstone
];
const STONE_HILL: RGB[] = [
  [0.5, 0.5, 0.49], // gritstone, darker
  [0.54, 0.53, 0.51],
  [0.47, 0.47, 0.46],
];
const EARTH: RGB[] = [
  [0.42, 0.31, 0.21],
  [0.38, 0.29, 0.2],
  [0.45, 0.34, 0.23],
];
const LEAF: RGB[] = [
  [0.25, 0.35, 0.14],
  [0.22, 0.33, 0.13],
  [0.27, 0.36, 0.15],
  [0.24, 0.32, 0.12],
];
const YEW: RGB = [0.1, 0.17, 0.09];
const BRAMBLE: RGB[] = [
  [0.19, 0.26, 0.11],
  [0.24, 0.33, 0.13], // nettles
  [0.3, 0.33, 0.14], // dock and long grass
];
const TUSSOCK: RGB = [0.44, 0.47, 0.25];
const STRAW: RGB = [0.74, 0.62, 0.37];
const DUNG: RGB = [0.24, 0.18, 0.12];
const TIMBER: RGB = [0.4, 0.31, 0.22];
const TIMBER_DARK: RGB = [0.3, 0.23, 0.17];
const LINE: RGB = [0.55, 0.5, 0.4];
const CLOTH: RGB[] = [
  [0.88, 0.85, 0.76], // linen
  [0.8, 0.74, 0.62], // undyed wool
  [0.72, 0.42, 0.34], // madder, washed out
  [0.48, 0.55, 0.64], // woad, washed out
  [0.86, 0.8, 0.6], // weld
];

interface Crop {
  col: RGB;
  h: number;
  w: number;
}
const CROPS: Crop[] = [
  { col: [0.3, 0.42, 0.31], h: 0.3, w: 0.44 }, // worts, cabbage: blue-green, broad
  { col: [0.4, 0.48, 0.33], h: 0.4, w: 0.16 }, // leeks and onions: grey-green, upright
  { col: [0.22, 0.36, 0.15], h: 0.75, w: 0.3 }, // beans: dark and tall
  { col: [0.34, 0.5, 0.2], h: 0.32, w: 0.3 }, // parsnips, skirrets: bright
  { col: [0.29, 0.44, 0.18], h: 0.5, w: 0.34 }, // peas on their twigs
];
const HERBS: RGB[] = [
  [0.48, 0.54, 0.44], // sage
  [0.44, 0.4, 0.46], // thyme in flower
  [0.52, 0.58, 0.3], // fennel
  [0.36, 0.46, 0.3], // rue
  [0.58, 0.52, 0.34], // tansy
];
const WINTER_CROPS = [0, 1]; // worts and leeks stand the winter

// ---------------------------------------------------------------------------
// Kinds of household
// ---------------------------------------------------------------------------

type PlotKind = 'house' | 'farm' | 'apiary' | 'church' | 'trade' | 'herbal' | 'fold';

const RX = {
  church: /church|chapel|cathedral|abbey|priory|monastery|minster|nunnery|temple/i,
  cloister: /monastery|abbey|priory|nunnery/i,
  apiary: /apiary|bee/i,
  fold: /shepherd/i,
  farm: /farm|barn|stable|granary|byre|dairy/i,
  herbal: /alchemist|apothecary|physician|herbal|infirmar/i,
  trade: /smith|forge|tanner|potter|cooper|dyer|carpent|wright|mason|weaver|fuller|tavern|\binn\b|alehouse|brew|baker|butcher|fish|kiln|charcoal|woodcutter|mill|fletcher|bowyer|armou?r|saddler|chandler|glass|storehouse|warehouse|workshop/i,
  // (a wayside shrine and a wellhouse stand in the open; a keep, a gaol, a
  // town hall keep no garden)
  none: /market|wellhouse|\bwell\b|\bkeep\b|gaol|jail|town hall|guildhall|post house|castle|shrine|tower|gate|\bwall\b/i,
};

function kindOf(slot: LayoutBuilding): PlotKind | null {
  const n = slot.name;
  if (slot.shape !== 'rect' && slot.shape !== 'cross') return null;
  if (RX.none.test(n)) return null;
  if ((slot.district === 'Temple' && !/house/i.test(n)) || RX.church.test(n)) return 'church';
  if (RX.apiary.test(n)) return 'apiary';
  if (RX.fold.test(n)) return 'fold';
  if (RX.farm.test(n)) return 'farm';
  if (RX.herbal.test(n)) return 'herbal';
  if (RX.trade.test(n)) return 'trade';
  return 'house';
}

// ---------------------------------------------------------------------------
// The pass
// ---------------------------------------------------------------------------

interface Site {
  idx: number;
  slot: LayoutBuilding;
  x: number;
  z: number;
  /** World directions of the lot's local x and z. */
  ux: number;
  uz: number;
  vx: number;
  vz: number;
  /** Half extents of the footprint along u and v. */
  hw: number;
  hl: number;
}

interface Plot {
  site: Site;
  kind: PlotKind;
  poly: TPoly;
  /** Front (the door side) and back, lateral: world unit vectors. */
  fx: number;
  fz: number;
  lx: number;
  lz: number;
  /** The footprint's half depth along the front axis and half width across. */
  hd: number;
  hwid: number;
  /** 1 at a town's heart .. 0 at its edge (a village: 0). */
  core: number;
  /** A per-plot hash seed. */
  k: number;
  area: number;
  /** (PLAN_CT2 T14) A walled town's long burgage (its croft drawn to its served plot): worked in strips. */
  burg?: boolean;
}

type EdgeStyle = 'fence' | 'hedge' | 'wall' | 'open';

export interface PlotStats {
  plots: number;
  fence: number;
  hedge: number;
  wall: number;
  beds: number;
  rows: number;
  sheds: number;
  sticks: number;
  trees: number;
  skeps: number;
  heaps: number;
  roll: PlotRoll;
  season: Season;
}

const DEG = Math.PI / 180;
const FACE_N: P2[] = [[1, 0], [-1, 0], [0, 1], [0, -1]];
/** Past this camera radius the small detail (rows, sticks) is sub-pixel. */
const DETAIL_RADIUS = 240;
/** (PLAN_CT2 T14) The longest burgage croft drawn behind a house (the backend's T14_BURGAGE_D, 80 m, and a margin). */
const BURGAGE_MAX = 90;

export function layPlots(inp: PlotInput): PlotStats | null {
  const steps = layPlotsSteps(inp);
  for (;;) {
    const r = steps.next();
    if (r.done) return r.value;
  }
}

/** layPlots a few plots at a time (12-02): a town's backdrop round a house (castleBackdrop, through
 *  buildSettlementDressingSteps) spreads it over frames. layPlots drains it at once: the same plots, only when. */
export function* layPlotsSteps(inp: PlotInput): Generator<void, PlotStats | null> {
  if (inp.isCastle) return null;
  let ty = 0; // (a step every few items of the slow loops)
  const { scene, layout, field, groundAt } = inp;
  const roll = rollPlots(layout, inp.rural);
  const season = seasonNow();
  const G = roll.greenness;
  const EX = inp.extentX;
  const EZ = inp.extentZ;

  const kit = settlementKit(scene);
  const mk = (m: Mesh): Bucket => {
    m.material = kit.detailMat;
    return new Bucket(m);
  };
  const fences = mk(createPlotFence(scene, 'plots:fence'));
  const walls = mk(createPlotWall(scene, 'plots:wall'));
  const hedges = mk(createPlotHedge(scene, 'plots:hedge'));
  const sheds = mk(createPlotShed(scene, 'plots:shed'));
  const beds = mk(createPlotBed(scene, 'plots:bed'));
  const rows = mk(createPlotRow(scene, 'plots:row'));
  const sticks = mk(createPlotStick(scene, 'plots:stick'));
  // The boundaries' and the sheds' SHADOW: one plain box per piece, on a layer
  // the camera does not have (the dressing's crownShadows trick) — a hedge
  // or a wall throws a box's shadow at a shadow texel's size, for a fraction
  // of the triangles in every cascade.
  const shadowBox = mk(createPlotStick(scene, 'plots:shadow'));
  shadowBox.mesh.layerMask = 0x10000000;
  const { hurdles, bushes, trunks, crowns, crownShadows, woodpiles, barrels, produce } = inp.into;
  const stats = { trees: 0, skeps: 0, heaps: 0 };

  // --- sites ------------------------------------------------------------------
  const sites: Site[] = [];
  layout.buildings.forEach((slot, idx) => {
    if (slot.shape === 'garden' || slot.shape === 'moat' || slot.plot_state === 'spare') return;
    const yaw = -slot.angle * DEG;
    const c = Math.cos(yaw);
    const s = Math.sin(yaw);
    sites.push({ idx, slot, x: slot.x, z: slot.z, ux: c, uz: -s, vx: s, vz: c, hw: (slot.w * 0.94) / 2, hl: (slot.l * 0.94) / 2 });
  });
  const siteOf = new Map<number, Site>(sites.map((s) => [s.idx, s]));
  /** Half extent of a site's footprint along a unit direction. */
  const support = (s: Site, dx: number, dz: number): number =>
    Math.abs(dx * s.ux + dz * s.uz) * s.hw + Math.abs(dx * s.vx + dz * s.vz) * s.hl;

  // How far apart the houses stand (the reaches scale with it), and where
  // the town's heart is (the market, else the middle of the buildings).
  const nn = new Map<number, number>();
  for (const a of sites) {
    let best = Infinity;
    for (const b of sites) {
      if (a === b) continue;
      const d = Math.hypot(a.x - b.x, a.z - b.z);
      if (d < best) best = d;
    }
    nn.set(a.idx, Number.isFinite(best) ? best : 40);
  }
  const market = layout.buildings.find((b) => /market/i.test(b.name));
  const mx = market ? market.x : sites.reduce((a, s) => a + s.x, 0) / Math.max(1, sites.length);
  const mz = market ? market.z : sites.reduce((a, s) => a + s.z, 0) / Math.max(1, sites.length);
  const radii = sites.map((s) => Math.hypot(s.x - mx, s.z - mz)).sort((a, b) => a - b);
  const townR = Math.max(60, radii[Math.floor(radii.length * 0.8)] ?? 60);

  // The pair line: halfway across the GAP between two footprints, on the
  // centre line, the same from both sides (computed from the lower index).
  const pairLine = (a: Site, b: Site): { mx: number; mz: number; ex: number; ez: number } => {
    const lo = a.idx < b.idx ? a : b;
    const hi = lo === a ? b : a;
    const dx = hi.x - lo.x;
    const dz = hi.z - lo.z;
    const d = Math.hypot(dx, dz) || 1e-6;
    const ex = dx / d;
    const ez = dz / d;
    const h0 = support(lo, ex, ez) + 0.35;
    const h1 = support(hi, ex, ez) + 0.35;
    const t0 = h0;
    const t1 = d - h1;
    const t = t0 <= t1 ? Math.min(t1, Math.max(t0, (d + h0 - h1) / 2)) : (t0 + t1) / 2;
    return { mx: lo.x + ex * t, mz: lo.z + ez * t, ex, ez };
  };

  // (PLAN_CT2 T14) a walled town's served burgages (layout.burgages): building index -> its built row plot
  const burgageOf = new Map<number, [number, number][]>();
  if (layout.burgages) {
    for (const p of layout.plots ?? []) {
      if (p.kind === 'row' && p.state === 'built' && p.building != null && p.poly.length >= 3) burgageOf.set(p.building, p.poly);
    }
  }

  // --- plots ------------------------------------------------------------------
  const pal = palisadeSegs(layout);
  const palStat = { crossed: 0, m2: 0, cut: 0, dropped: 0, left: [] as number[] };
  const plots: Plot[] = [];
  const plotOf = new Map<number, Plot>();
  for (const site of sites) {
    if (++ty % 4 === 0) yield;
    const kind = kindOf(site.slot);
    if (!kind) continue;
    const slot = site.slot;
    const door = inp.doors[slot.structure_id || `lot:${site.idx}`] ?? inp.doors[`lot:${site.idx}`] ?? null;
    // the door face: 0 +x, 1 -x, 2 +z, 3 -z (lot-local), as the dressing reads it
    let face = 3;
    if (door) {
      const dx = door[0] - site.x;
      const dz = door[1] - site.z;
      const lx = dx * site.ux + dz * site.uz;
      const lz = dx * site.vx + dz * site.vz;
      face = Math.abs(lx) / site.hw > Math.abs(lz) / site.hl ? (lx > 0 ? 0 : 1) : lz > 0 ? 2 : 3;
    }
    const [fnx, fnz] = FACE_N[face];
    const fx = fnx * site.ux + fnz * site.vx;
    const fz = fnx * site.uz + fnz * site.vz;
    const hd = face < 2 ? site.hw : site.hl;
    const hwid = face < 2 ? site.hl : site.hw;
    const core = inp.rural ? 0 : clamp01(1 - Math.hypot(site.x - mx, site.z - mz) / townR);
    const k = site.idx * 7.77 + ((layout.seed | 0) % 1000) * 0.013;
    // reaches: a toft in front, a strip each side, a croft behind — scaled by
    // how far apart the houses stand, and pulled in toward a town's heart
    const spacing = nn.get(site.idx) ?? 30;
    const tight = 1 - 0.45 * core * core;
    const bigKind = kind === 'farm' || kind === 'fold' || kind === 'church' || kind === 'apiary';
    let back = Math.min(inp.rural ? 26 : 18, Math.max(6, spacing * (inp.rural ? 0.5 : 0.42))) * tight * (0.85 + hh(k, 1) * 0.3) * (bigKind ? 1.2 : 1);
    // (PLAN_CT2 T14) a walled town's burgage: the croft runs back as far as its served plot - the long yard to the
    // back lane or the wall's pomerium (the user on ct04: "a lot of empty space inside the walls")
    const served = burgageOf.get(site.idx);
    if (served) {
      let m = 0;
      for (const [x, z] of served) m = Math.max(m, (x - site.x) * -fx + (z - site.z) * -fz);
      if (m - hd - 0.3 > back) back = Math.min(BURGAGE_MAX, m - hd - 0.3);
    }
    const side = Math.min(inp.rural ? 12 : 8, Math.max(3, spacing * 0.2)) * tight * (0.8 + hh(k, 2) * 0.4) * (bigKind ? 1.15 : 1);
    const front = (kind === 'church' ? 5 : 2.5 + hh(k, 3) * 2) * (inp.rural ? 1.3 : 1);
    const reach = [0, 0, 0, 0].map((_, f) => (f === face ? front : f === (face ^ 1) ? back : side));
    const x0 = -(site.hw + reach[1]);
    const x1 = site.hw + reach[0];
    const z0 = -(site.hl + reach[3]);
    const z1 = site.hl + reach[2];
    const w = (lx: number, lz: number): P2 => [site.x + lx * site.ux + lz * site.vx, site.z + lx * site.uz + lz * site.vz];
    let p: P2[] = [w(x0, z0), w(x1, z0), w(x1, z1), w(x0, z1)];
    if (area(p) < 0) p = p.reverse();
    let poly: TPoly = { p, t: [TAG_REACH, TAG_REACH, TAG_REACH, TAG_REACH] };
    // (the reach rect's corner radius: a neighbour past it plus the largest
    // plot any site could claim cannot meet this one)
    const reachMax = Math.hypot(Math.max(-x0, x1), Math.max(-z0, z1));

    // cut by every neighbour near enough to matter
    for (const o of sites) {
      if (o === site) continue;
      const d = Math.hypot(o.x - site.x, o.z - site.z);
      if (d > reachMax + 80) continue;
      const L = pairLine(site, o);
      // keep this site's side: toward -e from the lower index, +e from the higher
      const sgn = site.idx < o.idx ? 1 : -1;
      poly = clipHalf(poly, L.mx, L.mz, L.ex * sgn, L.ez * sgn, o.idx);
      if (poly.p.length < 3) break;
    }
    if (poly.p.length < 3) continue;

    // cut by every lane that crosses it (not the door spurs: those are gates)
    let bx0 = Infinity;
    let bx1 = -Infinity;
    let bz0 = Infinity;
    let bz1 = -Infinity;
    for (const [x, z] of poly.p) {
      bx0 = Math.min(bx0, x);
      bx1 = Math.max(bx1, x);
      bz0 = Math.min(bz0, z);
      bz1 = Math.max(bz1, z);
    }
    for (const r of layout.roads) {
      const dx = r.x2 - r.x1;
      const dz = r.z2 - r.z1;
      const len = Math.hypot(dx, dz);
      if (len < 0.5) continue;
      const hwR = roadWidth(r.type) / 2;
      const off = hwR * 1.25 + 0.7;
      if (Math.max(r.x1, r.x2) < bx0 - off || Math.min(r.x1, r.x2) > bx1 + off) continue;
      if (Math.max(r.z1, r.z2) < bz0 - off || Math.min(r.z1, r.z2) > bz1 + off) continue;
      // near the polygon at all?
      let near = false;
      const steps = Math.max(1, Math.ceil(len / 2));
      for (let i = 0; i <= steps && !near; i++) {
        const t = i / steps;
        if (inDepth(poly.p, r.x1 + dx * t, r.z1 + dz * t) > -off) near = true;
      }
      if (!near) continue;
      const nx = -dz / len;
      const nz = dx / len;
      const sc = (site.x - r.x1) * nx + (site.z - r.z1) * nz;
      // the cut stands a verge back from the lane — or, where the house
      // itself stands nearer than that, at its wall (never through it)
      const cutAt = Math.min(off, Math.abs(sc) - support(site, nx, nz) - 0.2);
      if (cutAt <= hwR) continue; // the lane runs at the very wall: leave it be
      const sg = Math.sign(sc);
      poly = clipHalf(poly, r.x1 + nx * sg * cutAt, r.z1 + nz * sg * cutAt, -nx * sg, -nz * sg, TAG_ROAD);
      if (poly.p.length < 3) break;
    }
    if (poly.p.length < 3) continue;
    // cut to the palisade (PAL_IN / PAL_OUT on the house's own side of it), every segment the plot comes near
    if (pal.length) {
      const a0 = area(poly.p);
      const inside = palisadeNear(pal, site.x, site.z).inside;
      const off = inside ? PAL_IN : PAL_OUT;
      const sg = inside ? 1 : -1;
      for (const [ax, az, bx, bz, ix, iz] of pal) {
        const L2 = (bx - ax) ** 2 + (bz - az) ** 2;
        const n = Math.max(1, Math.ceil(Math.sqrt(L2)));
        let near = false;
        let stakesIn = false;
        for (let i = 0; i <= n && !stakesIn; i++) {
          const dd = inDepth(poly.p, ax + ((bx - ax) * i) / n, az + ((bz - az) * i) / n);
          if (dd > -off) near = true;
          if (dd > -0.05) stakesIn = true;
        }
        if (!near) continue;
        // (review B1) a segment's line, not the segment: cut only where the house stands on its own side of that line
        // (never through it: at its wall where nearer, as the lanes' cut) - a bend's other leg or an open run's end
        // carried on past itself would slice across the plot, the house too
        const nx = ix * sg;
        const nz = iz * sg;
        const sc = (site.x - ax) * nx + (site.z - az) * nz;
        if (sc <= 0) continue; // (the house across this segment's line: a bend's other leg, or past an open run's end)
        const cutAt = Math.max(0, Math.min(off, sc - support(site, nx, nz) - 0.2));
        if (!stakesIn) {
          // ... and only where the segment itself (within its length) comes near: what the cut would take holds a
          // point beside the segment that stands on the stakes' far side or in their clearance
          const R = clipHalf(poly, ax + nx * cutAt, az + nz * cutAt, nx, nz, TAG_PAL);
          const bad = R.p.some(([x, z]) => {
            const t = ((x - ax) * (bx - ax) + (z - az) * (bz - az)) / L2;
            if (t < 0 || t > 1) return false;
            const q = palisadeNear(pal, x, z);
            return q.inside !== inside || q.d < cutAt - 0.05;
          });
          if (!bad) continue;
        }
        if (cutAt < 0.3) {
          poly = { p: [], t: [] }; // (its house stands at the stakes: no room for a plot - it keeps none, never one over them)
          break;
        }
        poly = clipHalf(poly, ax + nx * cutAt, az + nz * cutAt, -nx, -nz, TAG_PAL);
        if (poly.p.length < 3) break;
      }
      const a1 = poly.p.length < 3 ? 0 : area(poly.p);
      // (the console's check: a plot kept that still reaches over the stakes, or within a metre of them)
      if (a1 >= PAL_KEEP * a0 && poly.p.length >= 3) {
        const m = Math.min(...poly.p.map(([x, z]) => { const q = palisadeNear(pal, x, z); return q.inside === inside ? q.d : -q.d; }));
        if (m < 1) palStat.left.push(Math.round(m * 100) / 100, site.idx);
      }
      if (a1 < a0 - 0.25) {
        palStat.crossed++;
        palStat.m2 += a0 - a1;
        if (a1 < PAL_KEEP * a0 || a1 < site.hw * site.hl * 4 * 1.4) {
          palStat.dropped++;
          continue;
        }
        palStat.cut++;
      }
    }
    if (poly.p.length < 3) continue;
    const a = area(poly.p);
    if (a < site.hw * site.hl * 4 * 1.4) continue; // nothing beyond the walls
    const pl: Plot = { site, kind, poly, fx, fz, lx: -fz, lz: fx, hd, hwid, core, k, area: a, burg: !!served };
    plots.push(pl);
    plotOf.set(site.idx, pl);
  }

  // --- boundaries -------------------------------------------------------------
  // Each edge's style: what made it (a neighbour, a lane, the reach), what the
  // settlement rolled, and where in the town it is.
  const styleFor = (base: BoundaryStyle, r: number): EdgeStyle => {
    if (base === 'hurdles') return r < 0.78 ? 'fence' : 'hedge';
    if (base === 'hedges') return r < 0.72 ? 'hedge' : 'fence';
    if (base === 'walls') return r < 0.7 ? 'wall' : r < 0.88 ? 'fence' : 'hedge';
    // mixed: the land's lean
    const w = roll.hills ? [0.3, 0.2, 0.5] : [0.4, 0.45, 0.15];
    return r < w[0] ? 'fence' : r < w[0] + w[1] ? 'hedge' : 'wall';
  };
  /** A plot's own boundary style (its back and sides onto open ground). */
  const ownStyle = (pl: Plot): EdgeStyle => {
    const s = styleFor(roll.boundary, hh(pl.k, 11));
    // a churchyard is walled (or hedged) all round, one boundary
    if (pl.kind === 'church') return s === 'fence' ? 'wall' : s;
    // lush places hedge their crofts' backs; a town's heart fences them
    if (s === 'fence' && G > 0.55 && pl.core < 0.4 && hh(pl.k, 12) < (G - 0.55) * 1.6) return 'hedge';
    if (s === 'hedge' && pl.core > 0.7) return 'fence';
    return s;
  };
  const frontStyle = (pl: Plot, lane: boolean): EdgeStyle => {
    // the toft onto the lane: a town's heart fences it; a village leaves it
    // open more often than not; the churchyard is walled or hedged all round
    if (pl.kind === 'church') return ownStyle(pl);
    if (pl.kind === 'trade') return 'open';
    const pOpen = inp.rural ? 0.55 - G * 0.2 : 0.45 - pl.core * 0.4;
    if (hh(pl.k, lane ? 13 : 14) < pOpen) return 'open';
    const s = ownStyle(pl);
    return s === 'wall' || hh(pl.k, 15) < 0.6 ? s : 'fence';
  };

  interface Run {
    ax: number;
    az: number;
    bx: number;
    bz: number;
    style: EdgeStyle;
    /** The inward normal (into the plot that lays it). */
    nx: number;
    nz: number;
    kind: 'shared' | 'lane' | 'front' | 'back';
    key: string;
    /** (review) an edge the palisade cut: never a gate onto the stakes, each panel tested at its ends */
    pal?: boolean;
    pl: Plot;
  }
  const runs: Run[] = [];
  for (const pl of plots) {
    if (++ty % 8 === 0) yield;
    const p = pl.poly.p;
    for (let e = 0; e < p.length; e++) {
      const [ax, az] = p[e];
      const [bx, bz] = p[(e + 1) % p.length];
      const len = Math.hypot(bx - ax, bz - az);
      if (len < 0.8) continue;
      const tag = pl.poly.t[e];
      const nx = -(bz - az) / len;
      const nz = (bx - ax) / len;
      const other = tag >= 0 ? plotOf.get(tag) : undefined;
      let style: EdgeStyle;
      let kind: Run['kind'];
      let key = `${pl.site.idx}:${e}`;
      if (other) {
        kind = 'shared';
        const lo = Math.min(pl.site.idx, other.site.idx);
        const hi = Math.max(pl.site.idx, other.site.idx);
        key = `${lo}:${hi}`;
        // both plots roll the same style for their shared line (a churchyard's
        // is the churchyard's own)
        const church = pl.kind === 'church' ? pl : other.kind === 'church' ? other : null;
        style = church ? frontStyle(church, false) : styleFor(roll.boundary, hh(lo * 3.3 + hi * 0.71, 17));
        if (style === 'hedge' && Math.max(pl.core, other.core) > 0.7) style = 'fence';
      } else if (tag === TAG_ROAD) {
        kind = 'lane';
        style = frontStyle(pl, true);
      } else if (tag === TAG_PAL) {
        kind = 'back'; // (a cut garden ends at a fence short of the stakes, never open onto them)
        style = 'fence';
      } else {
        // the reach, or a neighbour with no plot of its own (a market, a well)
        const facing = -nx * pl.fx + -nz * pl.fz; // outward . front
        kind = facing > 0.7 ? 'front' : 'back';
        style = kind === 'front' ? frontStyle(pl, false) : ownStyle(pl);
      }
      if (style === 'open') continue;
      runs.push({ ax, az, bx, bz, style, nx, nz, kind, key, pl, pal: tag === TAG_PAL });
    }
  }

  // Lay them. Every piece is tested against the dressing's lanes, doors and
  // footprints (and the lane hedges it has already planted) — but NOT against
  // each other, so a side fence runs right up to the back fence it meets.
  // Their occupancy is written only once the garden land is laid (below).
  const laidKeys = new Set<string>();
  const occ: [number, number, number][] = [];
  const gatePosts: P2[] = [];
  let hedgeTreesLeft = inp.rural ? 60 : 80;
  const hedgeTreeEvery = 26 - 14 * G; // metres of hedge per standing tree
  const fenceColour = (r: number): RGB => pick(WITHY_TINTS, r);
  const stoneColour = (r: number): RGB => mul(pick(roll.hills ? STONE_HILL : STONE_LOW, r), 0.94 + hh(r, 3) * 0.1);
  const wallH = roll.hills ? 1.15 : 0.95;
  const pieceOk = (x: number, z: number, run: Run, half: number): boolean => {
    if (x < 3 || z < 3 || x > EX - 3 || z > EZ - 3) return false;
    if (field.roadAt(x, z) < half + (run.kind === 'lane' ? 0.35 : 0.6)) return false;
    const footNeed = run.kind === 'lane' || run.kind === 'front' ? 1.8 : half + 0.45;
    if (field.footAt(x, z) < footNeed) return false;
    if (inp.nearDoor(x, z, 1.7 + half)) return false;
    if (inp.occupied(x, z, 0.15)) return false;
    if (inp.hasCoast && groundAt(x, z) < 1.5) return false;
    if (inp.onCut?.(x, z, half)) return false;
    return true;
  };
  let hedgeRun = 0;
  /** Trees and brambles on the hedge lines, planted once every run is laid
   *  (their occupancy must not break the runs they stand on). */
  const later: (() => void)[] = [];
  const halfOf = (run: Run): number => (run.style === 'fence' ? 0.1 : run.style === 'wall' ? 0.4 : 0.7);
  /** May a piece stand here? A hedge or a wall is tested at both ends too. */
  const pieceTest = (run: Run, cx: number, cz: number, yaw: number, len: number, i: number): boolean => {
    const ux = Math.cos(yaw);
    const uz = -Math.sin(yaw);
    const pts: P2[] = [[cx, cz]];
    if (run.style !== 'fence' || run.pal) pts.push([cx - ux * len * 0.4, cz - uz * len * 0.4], [cx + ux * len * 0.4, cz + uz * len * 0.4]);
    for (const [x, z] of pts) if (!pieceOk(x, z, run, halfOf(run))) return false;
    // a hedge is gappy where the land is open and grazed, unbroken where lush
    if (run.style === 'hedge' && G < 0.35 && hh(run.pl.k + i * 0.37 + cx * 0.01, 35) < (0.35 - G) * 0.8) return false;
    return true;
  };
  /** A lone length of hedge or wall with nothing either side of it (a stub
   *  left between two lanes) reads as litter, not as a boundary: drop it. */
  const dropStubs = (ok: boolean[]): void => {
    if (ok.length < 3) return;
    const was = [...ok];
    for (let i = 0; i < ok.length; i++) {
      if (was[i] && !(was[i - 1] ?? false) && !(was[i + 1] ?? false)) ok[i] = false;
    }
  };
  for (const run of runs) {
    if (++ty % 8 === 0) yield;
    const dx = run.bx - run.ax;
    const dz = run.bz - run.az;
    const len = Math.hypot(dx, dz);
    const ux = dx / len;
    const uz = dz / len;
    const seg = run.style === 'fence' ? 2.1 : run.style === 'wall' ? 2.4 : 3.0;
    if (run.kind === 'shared') {
      // A shared line is cut into canonical lengths measured along the pair's
      // own line from its own origin, so both plots lay the same pieces and
      // the second finds each one laid. (Both plots were cut by exactly this
      // line, so the run lies on it.)
      const [loI, hiI] = run.key.split(':').map(Number);
      const L = pairLine(siteOf.get(loI)!, siteOf.get(hiI)!);
      const px = -L.ez;
      const pz = L.ex;
      const sa = (run.ax - L.mx) * px + (run.az - L.mz) * pz;
      const sb = (run.bx - L.mx) * px + (run.bz - L.mz) * pz;
      const s0 = Math.min(sa, sb);
      const s1 = Math.max(sa, sb);
      const yawL = yawAlong(px, pz);
      const pieces: { key: string; kk: number; cx: number; cz: number; len: number }[] = [];
      for (let kk = Math.floor(s0 / seg); kk * seg < s1; kk++) {
        const a = Math.max(s0, kk * seg);
        const b = Math.min(s1, (kk + 1) * seg);
        if (b - a < 0.6) continue;
        const sm = (a + b) / 2;
        pieces.push({ key: `${run.key}:${kk}`, kk, cx: L.mx + px * sm, cz: L.mz + pz * sm, len: b - a });
      }
      // (a piece the other plot laid counts as standing, for the stubs)
      const had = pieces.map((p) => laidKeys.has(p.key));
      const ok = pieces.map((p, i) => had[i] || pieceTest(run, p.cx, p.cz, yawL, p.len, p.kk));
      if (run.style !== 'fence') dropStubs(ok);
      pieces.forEach((p, i) => {
        if (!ok[i] || had[i]) return;
        layPiece(run, p.cx, p.cz, yawL, p.len, p.kk);
        laidKeys.add(p.key);
      });
      continue;
    }
    // the rest: whole pieces from end to end; a gate on some backs
    const yaw = yawAlong(ux, uz);
    const n = Math.max(1, Math.round(len / seg));
    const pieceLen = len / n;
    const gateAt = run.kind === 'back' && !run.pal && n >= 4 && hh(run.pl.k + run.ax, 21) < 0.45 ? 1 + Math.floor(hh(run.pl.k, 22) * (n - 2)) : -1;
    const at = (i: number): P2 => [run.ax + ux * i * pieceLen, run.az + uz * i * pieceLen];
    const ok: boolean[] = [];
    for (let i = 0; i < n; i++) {
      const [cx, cz] = at(i + 0.5);
      ok.push(i !== gateAt && pieceTest(run, cx, cz, yaw, pieceLen, i));
    }
    if (run.style !== 'fence') dropStubs(ok);
    for (let i = 0; i < n; i++) {
      if (!ok[i]) continue;
      const [cx, cz] = at(i + 0.5);
      layPiece(run, cx, cz, yaw, pieceLen, i);
    }
    // gate posts either side of a SHORT break in a fence or a wall (a gate, a
    // door's path) — not at a run's ragged end against a lane
    if (run.style !== 'hedge' && pieceLen > 1) {
      for (let i = 1; i < n; i++) {
        if (!ok[i - 1] || ok[i]) continue;
        let j = i;
        while (j < n && !ok[j]) j++;
        if (j < n && (j - i) * pieceLen <= 4.6) {
          for (const e of [i, j]) {
            const [gx, gz] = at(e);
            if (field.roadAt(gx, gz) > 0.3) gatePosts.push([gx, gz]);
          }
        }
        i = j;
      }
    }
  }

  function layPiece(run: Run, cx: number, cz: number, yaw: number, len: number, i: number): void {
    const ux = Math.cos(yaw);
    const uz = -Math.sin(yaw);
    const k = run.pl.k + i * 0.37 + cx * 0.01;
    if (run.style === 'fence') {
      const h = (run.kind === 'lane' || run.kind === 'front' ? 1.05 : 0.95) * (0.94 + hh(k, 31) * 0.1);
      const y = groundAt(cx, cz) - 0.05;
      fences.put(cx, y, cz, yaw, len + 0.02, h, 1, fenceColour(hh(run.pl.k, 32)));
      shadowBox.put(cx, y, cz, yaw, len, h * 0.95, 0.05);
      for (let s = -0.5; s <= 0.5; s += 0.5) occ.push([cx + ux * s * len, cz + uz * s * len, 0.2]);
    } else if (run.style === 'wall') {
      const h = wallH * (0.9 + hh(k, 33) * 0.16);
      const y = inp.baseY(cx, cz, 0.4) + 0.02;
      walls.put(cx, y, cz, yaw, len + 0.04, h, 1, stoneColour(hh(run.pl.k, 34)));
      shadowBox.put(cx, y, cz, yaw, len, h * 0.9, 0.45);
      for (let s = -0.4; s <= 0.4; s += 0.4) occ.push([cx + ux * s * len, cz + uz * s * len, 0.4]);
    } else {
      // a hedge: its height and bulk from the roll
      const tall = run.kind === 'lane' || run.kind === 'front' ? 0.8 : 1;
      const h = (1.0 + G * 0.95) * tall * (0.85 + hh(k, 36) * 0.3);
      const d = (0.9 + G * 0.7) * (0.9 + hh(k, 37) * 0.2);
      const y = inp.baseY(cx, cz, 0.5) - 0.05;
      hedges.put(cx, y, cz, yaw, len * 1.1, h, d, mul(pick(HEDGE, hh(run.pl.k, 38)), 0.92 + hh(k, 39) * 0.16));
      shadowBox.put(cx, y + 0.05, cz, yaw, len * 1.02, h * 0.86, d * 0.7);
      for (let s = -0.4; s <= 0.4; s += 0.4) occ.push([cx + ux * s * len, cz + uz * s * len, d * 0.5]);
      // a tree standing out of it now and then; a bush or a bramble on its foot
      hedgeRun += len;
      if (hedgeTreesLeft > 0 && hedgeRun > hedgeTreeEvery && hh(k, 40) < 0.5 + G * 0.4) {
        hedgeRun = 0;
        hedgeTreesLeft--;
        const tx = cx + run.nx * 0.2;
        const tz = cz + run.nz * 0.2;
        later.push(() => {
          if (inp.clear(tx, tz, 1.2, { road: 1.4, foot: 2.5, ignoreOcc: true })) tree(tx, tz, k * 1.9, false);
        });
      } else if (G > 0.45 && (inp.rural || run.kind === 'back') && hh(k, 41) < (G - 0.45) * (inp.rural ? 0.9 : 0.45)) {
        const bx = cx + run.nx * (d * 0.5 + 0.4);
        const bz = cz + run.nz * (d * 0.5 + 0.4);
        later.push(() => {
          if (!inp.clear(bx, bz, 0.6, { road: 0.8, foot: 1.2 })) return;
          const s = 0.8 + hh(k, 42) * 0.6;
          bushes.put(bx, inp.baseY(bx, bz, 0.3) - 0.05, bz, hh(k, 43) * 6.28, s * 1.2, s * 0.8, s, pick(BRAMBLE, hh(k, 44)));
          inp.occupy(bx, bz, s * 0.5);
        });
      }
    }
  }

  // Gate posts (a pair where a fence or a wall breaks for a path or a gate).
  for (const [gx, gz] of gatePosts) {
    const y = groundAt(gx, gz) - 0.05;
    sticks.put(gx, y, gz, 0, 0.14, 1.15, 0.14, TIMBER_DARK);
  }
  // The hedgerow trees and brambles now; the boundaries' own occupancy only
  // once the garden land is laid (below) — the garden keeps off the fences
  // by its inset from the plot's edges, and a fence written into the 1 m
  // grid first would push every bed a whole cell further in than it needs.
  for (const f of later) f();
  yield;

  // --- the garden land --------------------------------------------------------
  /** A tree: a fruit tree (small), a hedgerow or a churchyard tree (full). */
  function tree(x: number, z: number, k: number, small: boolean, col?: RGB): void {
    const th = small ? 1.4 + hh(k, 1) * 0.5 : 2.2 + hh(k, 1) * 1.1;
    const cs = small ? 1.3 + hh(k, 2) * 0.5 : 2.3 + hh(k, 2) * 1.2;
    const y = inp.baseY(x, z, 0.3);
    const yaw = hh(k, 3) * Math.PI * 2;
    trunks.put(x, y, z, yaw, 0.2 + cs * 0.05, th + cs * 0.35, 0.2 + cs * 0.05);
    const lean = 0.9 + hh(k, 4) * 0.2;
    const cy = cs * (0.92 + hh(k, 5) * 0.2);
    crowns.put(x, y + th - cs * 0.12, z, yaw, cs * lean, cy, cs / lean, col ?? pick(LEAF, hh(k, 6)));
    crownShadows.put(x, y + th - cs * 0.12, z, yaw, cs * lean, cy, cs / lean);
    inp.occupy(x, z, cs * 0.55);
    stats.trees++;
  }

  const counts = { beds: 0, fillCells: 0, filled: 0 };
  const cropRows = (x: number, z: number, yaw: number, len: number, width: number, top: number, k: number, herb: boolean, strip = false): void => {
    // three rows on the three ridges
    const lx = Math.sin(yaw);
    const lz = Math.cos(yaw);
    const growth = season === 'summer' ? 1 : season === 'autumn' ? 0.85 : season === 'spring' ? 0.5 : 0.6;
    for (let r = -1; r <= 1; r++) {
      const rk = k + r * 1.7;
      let crop: Crop;
      let col: RGB;
      if (herb) {
        crop = { col: pick(HERBS, hh(rk, 61)), h: 0.32, w: 0.34 };
        col = crop.col;
      } else if (strip) {
        // a croft's strip: beans, peas, worts
        crop = CROPS[pick([0, 2, 4], hh(rk, 62))];
        col = crop.col;
      } else {
        const idx = season === 'winter' ? pick(WINTER_CROPS, hh(rk, 62)) : Math.floor(hh(rk, 62) * CROPS.length);
        crop = CROPS[Math.min(CROPS.length - 1, idx)];
        col = crop.col;
      }
      // what stands in the bed this season: winter keeps a row or two of
      // worts and leeks, spring's are small, autumn's are thinning and turning
      const pStand = herb
        ? 0.95
        : strip
          ? { winter: 0.04, spring: 0.45, summer: 0.9, autumn: 0.4 }[season]
          : { winter: 0.3, spring: 0.75, summer: 0.9, autumn: 0.6 }[season];
      if (hh(rk, 63) > pStand) continue;
      if (season === 'autumn' && !herb) col = lerpC(col, [0.5, 0.48, 0.24], 0.35);
      if (season === 'spring' && !herb) col = lerpC(col, [0.4, 0.58, 0.22], 0.35);
      const cx = x + lx * r * width * 0.3;
      const cz = z + lz * r * width * 0.3;
      rows.put(cx, top - 0.02, cz, yaw, len - 0.3, crop.h * growth * (0.9 + hh(rk, 64) * 0.2), Math.min(width * 0.3, crop.w), mul(col, 0.94 + hh(rk, 65) * 0.12));
    }
  };

  /** A rect in a plot's frame: centre at `s` behind the house's middle and
   *  `o` across, half depth `a` (along the back axis), half width `b`. */
  const rectPts = (pl: Plot, s: number, o: number, a: number, b: number): P2[] => {
    const bx = -pl.fx;
    const bz = -pl.fz;
    const out: P2[] = [];
    for (const i of [-1, 0, 1]) {
      for (const j of [-1, 0, 1]) {
        const ss = s + i * a;
        const oo = o + j * b;
        out.push([pl.site.x + bx * ss + pl.lx * oo, pl.site.z + bz * ss + pl.lz * oo]);
      }
    }
    return out;
  };
  const fits = (pl: Plot, pts: P2[], inset: number, r = 0.3): boolean => {
    for (const [x, z] of pts) {
      if (inDepth(pl.poly.p, x, z) < inset) return false;
      if (!inp.clear(x, z, r, { road: 0.8, foot: 0.9, door: 2.0 })) return false;
    }
    return true;
  };
  const occupyRect = (pl: Plot, s: number, o: number, a: number, b: number): void => {
    const bx = -pl.fx;
    const bz = -pl.fz;
    for (let i = -a; i <= a + 1e-6; i += Math.max(0.5, a / Math.ceil(a / 0.8))) {
      for (let j = -b; j <= b + 1e-6; j += Math.max(0.5, b / Math.ceil(b / 0.8))) {
        inp.occupy(pl.site.x + bx * (s + i) + pl.lx * (o + j), pl.site.z + bz * (s + i) + pl.lz * (o + j), 0.3);
      }
    }
  };
  const worldAt = (pl: Plot, s: number, o: number): P2 => [pl.site.x - pl.fx * s + pl.lx * o, pl.site.z - pl.fz * s + pl.lz * o];

  /** How far the plot runs behind the house (from the house's middle). */
  const backDepth = (pl: Plot): number => {
    let m = 0;
    for (const [x, z] of pl.poly.p) m = Math.max(m, (x - pl.site.x) * -pl.fx + (z - pl.site.z) * -pl.fz);
    return m;
  };
  const sideSpan = (pl: Plot, sgn: number): number => {
    let m = 0;
    for (const [x, z] of pl.poly.p) m = Math.max(m, sgn * ((x - pl.site.x) * pl.lx + (z - pl.site.z) * pl.lz));
    return m;
  };

  /**
   * A block of `n` raised beds side by side, each running back from the
   * house: the kitchen garden, a herb bed, or (`strip`) a croft's strips out
   * at the back of a long plot — wide, low, long, and in winter bare dug
   * earth, which is most of what a croft looks like from the lane.
   */
  const bedBlock = (pl: Plot, n: number, opt: { herb?: boolean; strip?: boolean } = {}): boolean => {
    const herb = !!opt.herb;
    const strip = !!opt.strip;
    const k = pl.k + (herb ? 50 : strip ? 90 : 0);
    const bw = strip ? 1.4 + hh(k, 71) * 0.3 : herb ? 1.0 + hh(k, 71) * 0.3 : 1.2 + hh(k, 71) * 0.4;
    const gap = strip ? 0.3 : 0.5;
    const D = backDepth(pl);
    const minLen = strip ? 5 : herb ? 1.4 : 1.8;
    const lenMax = strip ? Math.min(14, D - pl.hd - 2.5) : herb ? 2.2 : Math.max(minLen, Math.min(8, D - pl.hd - 2.6));
    if (lenMax < minLen) return false;
    for (let want = n; want >= (strip ? 3 : 1); want--) {
      const blockW = want * bw + (want - 1) * gap;
      for (let len = lenMax; len >= minLen; len -= strip ? 2 : 1) {
        const a = len / 2 + 0.35;
        const b = blockW / 2 + 0.35;
        // a strip out at the back of the croft; a garden behind the house
        // first, then off to either side
        const tries: [number, number][] = [];
        const along = strip ? [D - 1.2 - a, D - 2.6 - a, pl.hd + 3 + a] : [pl.hd + 1.3 + a, pl.hd + 2.6 + a, pl.hd + 4.2 + a, pl.hd + 6.5 + a];
        for (const s of along) {
          for (const o of [0, 1.6, -1.6, 3.2, -3.2, 5, -5, 7, -7]) tries.push([s, o + (hh(k, 72) - 0.5) * 1.2]);
        }
        for (const sg of strip ? [] : [1, -1]) {
          const span = sideSpan(pl, sg);
          if (span - pl.hwid < b * 2 + 1.6) continue;
          for (const s of [0, pl.hd * 0.5, -pl.hd * 0.4]) tries.push([s, sg * (pl.hwid + 1.2 + b)]);
        }
        for (const [s, o] of tries) {
          // (a garden beside the house stops at its front wall: the toft
          // before the door stays open)
          if (s - a < -pl.hd + 0.3) continue;
          if (!fits(pl, rectPts(pl, s, o, a, b), 0.8)) continue;
          layBeds(pl, k, s, o, a, b, want, bw, gap, len, herb, strip);
          return true;
        }
      }
    }
    return false;
  };
  /** Lay a block of `want` beds (each `bw` wide, `gap` apart, `len` long, running back) centred at (s, o) in the
   *  plot's frame, its paths worn round it over the half extents (a, b), and occupy it. */
  const layBeds = (pl: Plot, k: number, s: number, o: number, a: number, b: number, want: number, bw: number, gap: number,
    len: number, herb: boolean, strip: boolean): void => {
    const blockW = want * bw + (want - 1) * gap;
    // lay it: beds side by side across, each running back
    const yaw = yawAlong(-pl.fx, -pl.fz);
    const earth = pick(EARTH, hh(k, 73));
    for (let i = 0; i < want; i++) {
      const oo = o - blockW / 2 + bw / 2 + i * (bw + gap);
      const hgt = strip ? 0.08 + hh(k + i, 74) * 0.03 : herb ? 0.14 : 0.1 + hh(k + i, 74) * 0.04;
      // A bed a hand high cannot lie flat along ten metres of a slope
      // (one end buries itself — a long strip read as a wedge): lay it
      // in lengths of a few metres, each on the highest ground under
      // it, its skirt running down into the soil.
      const nSeg = Math.max(1, Math.ceil(len / 3.2));
      const segLen = len / nSeg;
      for (let j = 0; j < nSeg; j++) {
        const sj = s - len / 2 + (j + 0.5) * segLen;
        const [x, z] = worldAt(pl, sj, oo);
        const [x0, z0] = worldAt(pl, sj - segLen / 2, oo);
        const [x1, z1] = worldAt(pl, sj + segLen / 2, oo);
        const y = Math.max(groundAt(x, z), groundAt(x0, z0), groundAt(x1, z1)) + 0.01;
        beds.put(x, y, z, yaw, segLen + 0.02, hgt, bw, mul(earth, 0.94 + hh(k + i, 75) * 0.12));
        cropRows(x, z, yaw, segLen + 0.3, bw, y + hgt, k + i * 3.1, herb, strip);
      }
      counts.beds++;
    }
    // the paths between and round the beds: trodden bare
    const [cx, cz] = worldAt(pl, s, o);
    const q: GroundRect = { x: cx, z: cz, ux: -pl.fx, uz: -pl.fz, vx: pl.lx, vz: pl.lz, hw: a + 0.2, hl: b + 0.2 };
    field.wearRect(q, strip ? 0.6 : 0.75, 0.9);
    occupyRect(pl, s, o, a, b);
  };

  /** Candidate spots along the plot's inner edges (inset `inset` from the
   *  boundary), each with the inward normal of its edge, in hash order. */
  const edgeSpots = (pl: Plot, inset: number, k: number): { x: number; z: number; nx: number; nz: number; ex: number; ez: number }[] => {
    const out: { x: number; z: number; nx: number; nz: number; ex: number; ez: number; o: number }[] = [];
    const p = pl.poly.p;
    for (let e = 0; e < p.length; e++) {
      const [ax, az] = p[e];
      const [bx, bz] = p[(e + 1) % p.length];
      const len = Math.hypot(bx - ax, bz - az);
      if (len < 3) continue;
      const ex = (bx - ax) / len;
      const ez = (bz - az) / len;
      const nx = -ez;
      const nz = ex;
      // keep off the front: the toft before the door stays open
      if (-nx * pl.fx + -nz * pl.fz > 0.7) continue;
      for (let t = 1.5; t < len - 1.5; t += 2.5) {
        const x = ax + ex * t + nx * inset;
        const z = az + ez * t + nz * inset;
        // not before the house's front wall (the toft before the door)
        if ((x - pl.site.x) * -pl.fx + (z - pl.site.z) * -pl.fz < -pl.hd - 0.5) continue;
        out.push({ x, z, nx, nz, ex, ez, o: hh(k + e, t) });
      }
    }
    out.sort((a, b) => a.o - b.o);
    return out;
  };
  /** Candidate open spots in the back and side land, in hash order. */
  const openSpots = (pl: Plot, k: number): P2[] => {
    const out: { p: P2; o: number }[] = [];
    const D = backDepth(pl);
    for (let s = -pl.hd; s < D; s += 2.2) {
      for (let o = -18; o <= 18; o += 2.2) {
        const behind = s > pl.hd + 1;
        const beside = Math.abs(o) > pl.hwid + 1.5;
        if (!behind && !beside) continue;
        const [x, z] = worldAt(pl, s + (hh(k + s, o) - 0.5) * 1.2, o + (hh(k + o, s) - 0.5) * 1.2);
        if (inDepth(pl.poly.p, x, z) < 1) continue;
        out.push({ p: [x, z], o: hh(k * 0.3 + s, o * 1.3) });
      }
    }
    out.sort((a, b) => a.o - b.o);
    return out.map((q) => q.p);
  };

  const shed = (x: number, z: number, facingX: number, facingZ: number, w: number, h: number, d: number, k: number, lift = 0): void => {
    const yaw = Math.atan2(facingX, facingZ);
    const y = inp.baseY(x, z, Math.max(w, d) / 2) + 0.02;
    if (lift > 0) {
      // on legs: a hen house off the ground
      const c = Math.cos(yaw);
      const s = Math.sin(yaw);
      for (const [a, b] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
        const lxx = (a * w) / 2 - a * 0.08;
        const lzz = (b * d) / 2 - b * 0.08;
        sticks.put(x + lxx * c + lzz * s, y, z - lxx * s + lzz * c, yaw, 0.07, lift + 0.05, 0.07, TIMBER_DARK);
      }
    }
    sheds.put(x, y + lift, z, yaw, w, h, d, mul([1, 1, 1], 0.9 + hh(k, 81) * 0.16));
    shadowBox.put(x, y + lift, z, yaw, w * 0.95, h * 0.82, d * 0.95);
  };

  /** A pigsty: its shelter against the plot's edge and a low wattle pen in
   *  front, the pen's ground churned to mud; a dung heap beside. */
  const pigsty = (pl: Plot, k: number): boolean => {
    for (const sp of edgeSpots(pl, 1.4, k + 90)) {
      const pw = 3.0;
      const pd = 2.6;
      // shelter at the fence, the pen in front of it (inward)
      const cx = sp.x + sp.nx * (pd / 2 + 0.6);
      const cz = sp.z + sp.nz * (pd / 2 + 0.6);
      let ok = inDepth(pl.poly.p, cx, cz) > pd / 2 + 0.4;
      for (const [a, b] of [[-1, -1], [1, -1], [-1, 1], [1, 1], [0, 0]]) {
        const x = cx + sp.ex * (a * pw) / 2 + sp.nx * (b * pd) / 2;
        const z = cz + sp.ez * (a * pw) / 2 + sp.nz * (b * pd) / 2;
        if (!inp.clear(x, z, 0.5, { road: 1, foot: 1.2, door: 2.2 })) ok = false;
      }
      if (!ok) continue;
      shed(sp.x + sp.nx * 0.2, sp.z + sp.nz * 0.2, sp.nx, sp.nz, 1.9, 1.25, 1.2, k);
      // the pen: three low hurdle sides out from the shelter
      const yawE = yawAlong(sp.ex, sp.ez);
      const yawN = yawAlong(sp.nx, sp.nz);
      const px0 = sp.x + sp.nx * 0.8;
      const pz0 = sp.z + sp.nz * 0.8;
      for (const a of [-1, 1]) {
        const x = px0 + (sp.ex * a * pw) / 2 + (sp.nx * pd) / 2;
        const z = pz0 + (sp.ez * a * pw) / 2 + (sp.nz * pd) / 2;
        hurdles.put(x, groundAt(x, z) - 0.04, z, yawN, pd, 0.78, 1);
      }
      for (const a of [-0.25, 0.25]) {
        const x = px0 + sp.ex * a * pw + sp.nx * pd;
        const z = pz0 + sp.ez * a * pw + sp.nz * pd;
        hurdles.put(x, groundAt(x, z) - 0.04, z, yawE, pw / 2 - 0.02, 0.78, 1);
      }
      field.wearRect({ x: cx, z: cz, ux: sp.ex, uz: sp.ez, vx: sp.nx, vz: sp.nz, hw: pw / 2, hl: pd / 2 + 0.4 }, 1, 0.8);
      for (const [a, b] of [[-1, -1], [1, -1], [-1, 1], [1, 1], [0, 0], [0, 1], [0, -1]]) {
        inp.occupy(cx + (sp.ex * a * pw) / 2 + (sp.nx * b * pd) / 2, cz + (sp.ez * a * pw) / 2 + (sp.nz * b * pd) / 2, 0.8);
      }
      // the dung heap by it
      const hx = cx + sp.ex * (pw / 2 + 1.5);
      const hz = cz + sp.ez * (pw / 2 + 1.5);
      if (hh(k, 91) < 0.7 && inp.clear(hx, hz, 1.0, { road: 1, foot: 1, door: 2.5 }) && inDepth(pl.poly.p, hx, hz) > 1) dungHeap(hx, hz, k);
      return true;
    }
    return false;
  };
  const dungHeap = (x: number, z: number, k: number): void => {
    const s = 0.8 + hh(k, 92) * 0.4;
    produce.put(x, groundAt(x, z) - 0.06, z, hh(k, 93) * 6.28, s * 1.1, s * 0.9, s, mul(DUNG, 0.9 + hh(k, 94) * 0.2));
    field.wearDisc({ x, z, r: s * 1.1 }, 0.9, 1.0);
    inp.occupy(x, z, s * 1.2);
    stats.heaps++;
  };
  const henHouse = (pl: Plot, k: number): boolean => {
    for (const sp of edgeSpots(pl, 1.3, k + 100)) {
      if (!inp.clear(sp.x, sp.z, 1.0, { road: 1, foot: 1, door: 2.2 })) continue;
      if (inDepth(pl.poly.p, sp.x, sp.z) < 1) continue;
      shed(sp.x, sp.z, sp.nx, sp.nz, 1.4, 1.0, 1.15, k, 0.4);
      inp.occupy(sp.x, sp.z, 1.1);
      // a water butt by it, some of the time
      if (hh(k, 101) < 0.4) {
        const bx = sp.x + sp.ex * 1.2;
        const bz = sp.z + sp.ez * 1.2;
        if (inp.clear(bx, bz, 0.35, { road: 0.8, foot: 0.3 })) {
          barrels.put(bx, groundAt(bx, bz) - 0.02, bz, hh(k, 102) * 6.28, 0.6, 0.88, 0.6);
          inp.occupy(bx, bz, 0.4);
        }
      }
      return true;
    }
    return false;
  };
  /** A water butt against the house's back wall, by a corner. */
  const waterButt = (pl: Plot, k: number): boolean => {
    const first = hh(k, 301) < 0.5 ? 1 : -1;
    for (const a of [first, -first]) {
      const [x, z] = worldAt(pl, pl.hd + 0.62, a * (pl.hwid - 0.45));
      if (inDepth(pl.poly.p, x, z) < 0.5) continue;
      if (!inp.clear(x, z, 0.35, { road: 0.8, foot: 0.1, door: 1.8 })) continue;
      barrels.put(x, groundAt(x, z) - 0.02, z, hh(k, 302) * 6.28, 0.6, 0.88, 0.6);
      inp.occupy(x, z, 0.4);
      return true;
    }
    return false;
  };
  /** Skeps on a plank bench along the plot's edge. */
  const skeps = (pl: Plot, k: number, n: number): boolean => {
    for (const sp of edgeSpots(pl, 0.9, k + 110)) {
      const len = n * 0.62 + 0.2;
      let ok = inDepth(pl.poly.p, sp.x, sp.z) > 0.5;
      for (const a of [-0.5, 0, 0.5]) {
        if (!inp.clear(sp.x + sp.ex * a * len, sp.z + sp.ez * a * len, 0.5, { road: 1, foot: 1, door: 2.2 })) ok = false;
      }
      if (!ok) continue;
      const yaw = yawAlong(sp.ex, sp.ez);
      const y = groundAt(sp.x, sp.z) - 0.02;
      for (const a of [-0.42, 0.42]) {
        const x = sp.x + sp.ex * a * len;
        const z = sp.z + sp.ez * a * len;
        sticks.put(x, y, z, yaw, 0.08, 0.4, 0.3, TIMBER_DARK);
      }
      sticks.put(sp.x, y + 0.38, sp.z, yaw, len, 0.06, 0.42, TIMBER);
      for (let i = 0; i < n; i++) {
        const a = (i + 0.5) / n - 0.5;
        const x = sp.x + sp.ex * a * (len - 0.2);
        const z = sp.z + sp.ez * a * (len - 0.2);
        produce.put(x, y + 0.43, z, hh(k + i, 111) * 6.28, 0.26, 0.62 / 0.74 * 0.9, 0.26, mul(STRAW, 0.92 + hh(k + i, 112) * 0.14));
        stats.skeps++;
      }
      for (const a of [-0.5, 0, 0.5]) inp.occupy(sp.x + sp.ex * a * len, sp.z + sp.ez * a * len, 0.5);
      return true;
    }
    return false;
  };
  /** A woodpile stacked along the fence, its back to it. */
  const woodpile = (pl: Plot, k: number): boolean => {
    for (const sp of edgeSpots(pl, 0.65, k + 120)) {
      const len = 1.6 + hh(k, 121) * 1.6;
      let ok = true;
      for (const a of [-0.5, 0, 0.5]) {
        if (!inp.clear(sp.x + sp.ex * a * len, sp.z + sp.ez * a * len, 0.35, { road: 0.8, foot: 0.6, door: 2 })) ok = false;
      }
      if (!ok) continue;
      // local +z inward (the mesh's wall side, -z, to the fence)
      const yaw = yawAlong(sp.ex, sp.ez);
      woodpiles.put(sp.x, groundAt(sp.x, sp.z) - 0.03, sp.z, yaw, len, 0.85 + hh(k, 122) * 0.4, 0.75);
      for (const a of [-0.5, 0, 0.5]) inp.occupy(sp.x + sp.ex * a * len, sp.z + sp.ez * a * len, 0.45);
      return true;
    }
    return false;
  };
  /** Washing on a line between two posts, in the open. */
  const washing = (pl: Plot, k: number): boolean => {
    const spots = openSpots(pl, k + 130);
    for (const [x, z] of spots) {
      const len = 4 + hh(k, 131) * 2.5;
      // run it across the plot (along the lateral axis) or along it
      const across = hh(k, 132) < 0.6;
      const dx = across ? pl.lx : -pl.fx;
      const dz = across ? pl.lz : -pl.fz;
      const ax = x - (dx * len) / 2;
      const az = z - (dz * len) / 2;
      const bx = x + (dx * len) / 2;
      const bz = z + (dz * len) / 2;
      let ok = inDepth(pl.poly.p, ax, az) > 0.8 && inDepth(pl.poly.p, bx, bz) > 0.8;
      for (const t of [0, 0.25, 0.5, 0.75, 1]) {
        if (!ok) break;
        if (!inp.clear(ax + dx * len * t, az + dz * len * t, 0.6, { road: 1, foot: 1, door: 2.2 })) ok = false;
      }
      if (!ok) continue;
      const yaw = yawAlong(dx, dz);
      const y0 = groundAt(x, z);
      for (const [px, pz] of [[ax, az], [bx, bz]]) sticks.put(px, groundAt(px, pz) - 0.05, pz, yaw, 0.08, 1.95, 0.08, TIMBER);
      sticks.put(x, y0 + 1.8, z, yaw, len, 0.022, 0.022, LINE);
      const n = 2 + Math.floor(hh(k, 133) * 3);
      for (let i = 0; i < n; i++) {
        const w = 0.55 + hh(k + i, 134) * 0.5;
        const h = 0.45 + hh(k + i, 135) * 0.4;
        const t = (i + 0.5) / n - 0.5 + (hh(k + i, 136) - 0.5) * 0.12;
        const cx = x + dx * t * (len - 1);
        const cz = z + dz * t * (len - 1);
        sticks.put(cx, y0 + 1.8 - h, cz, yaw, w, h, 0.025, pick(CLOTH, hh(k + i, 137)));
      }
      for (const t of [0, 0.25, 0.5, 0.75, 1]) inp.occupy(ax + dx * len * t, az + dz * len * t, 0.5);
      return true;
    }
    return false;
  };
  /** Fruit trees: one or two, or an orchard in rows on a big plot. */
  const fruitTrees = (pl: Plot, k: number, n: number, orchard: boolean): void => {
    let planted = 0;
    if (orchard) {
      const D = backDepth(pl);
      const sp = 4.6 + hh(k, 141) * 1.0;
      for (let s = pl.hd + 2.5; s < D - 1.5 && planted < n; s += sp) {
        for (let o = -sp; o <= sp + 1e-6 && planted < n; o += sp) {
          const [x, z] = worldAt(pl, s + (hh(k + s, o) - 0.5) * 0.6, o + (hh(k + o, s) - 0.5) * 0.6);
          if (inDepth(pl.poly.p, x, z) < 1.6) continue;
          if (!inp.clear(x, z, 1.5, { road: 1.2, foot: 1.6, door: 2.5 })) continue;
          tree(x, z, k * 3 + planted, true);
          planted++;
        }
      }
    }
    for (const [x, z] of openSpots(pl, k + 150)) {
      if (planted >= n) break;
      if (inDepth(pl.poly.p, x, z) < 1.6) continue;
      if (!inp.clear(x, z, 1.6, { road: 1.2, foot: 1.6, door: 2.5 })) continue;
      tree(x, z, k * 5 + planted, true);
      planted++;
    }
  };
  /** Scrub, nettles and brambles in the corners, long grass along the edges. */
  const scrub = (pl: Plot, k: number, n: number): void => {
    let put = 0;
    for (const sp of edgeSpots(pl, 0.9, k + 160)) {
      if (put >= n) break;
      if (!inp.clear(sp.x, sp.z, 0.6, { road: 1, foot: 1.2, door: 2.2 })) continue;
      const tuss = hh(k + put, 161) < 0.45;
      const s = tuss ? 0.7 + hh(k + put, 162) * 0.4 : 0.8 + hh(k + put, 162) * 0.7;
      bushes.put(sp.x, inp.baseY(sp.x, sp.z, 0.3) - 0.06, sp.z, hh(k + put, 163) * 6.28, s * 1.3, tuss ? s * 0.55 : s * 0.85, s, tuss ? mul(TUSSOCK, 0.92 + hh(k, put) * 0.16) : pick(BRAMBLE, hh(k + put, 164)));
      inp.occupy(sp.x, sp.z, s * 0.55);
      put++;
    }
  };
  /**
   * (PLAN_CT2 R7, the user on ct00: "Gardens on houses should probably fill the plots they are on") Once the kitchen
   * garden and the yard's life are laid, the rest of the house's PLOT is worked - the town planner's plot round it
   * (layout.plots: 300-800 m² a house, where this pass's own toft and croft reach only 6-10 m off the walls), else
   * the toft's own polygon: a grid of cells over it, each a block of beds, a fruit tree, a currant bush or two, or now
   * and then left grass, by the plot's own mix (a market garden of beds, an orchard, a cottage garden of both). A path
   * runs down the garden from the house, the work yard behind the door is left open, the toft before the door stays
   * open as ever, and no block straddles the toft's own fence. The cells are chosen first and laid after, so one
   * cell's occupancy (a 1 m grid) never refuses its neighbour.
   */
  const gardenPolys: P2[][] = [];
  for (const q of layout.plots ?? []) {
    if (++ty % 8 === 0) yield;
    const P = (q.poly ?? []).map(([x, z]) => [x, z] as P2);
    if (P.length < 3) continue;
    // (counter-clockwise, as inDepth reads one: its centroid inside)
    const cx = P.reduce((t, v) => t + v[0], 0) / P.length;
    const cz = P.reduce((t, v) => t + v[1], 0) / P.length;
    if (inDepth(P, cx, cz) < 0) P.reverse();
    gardenPolys.push(P);
  }
  const fillGarden = (pl: Plot, k: number): void => {
    const gp = gardenPolys.find((P) => inDepth(P, pl.site.x, pl.site.z) > 0) ?? pl.poly.p;
    const own = pl.poly.p;
    // (review B2) the served garden is not cut to the palisade: nothing of it is planted past the stakes
    const palSide = pal.length ? palisadeNear(pal, pl.site.x, pl.site.z).inside : false;
    const mix = hh(k, 300);
    const [pBeds, pTree, pBush] = mix < 0.45 ? [0.72, 0.08, 0.08] : mix < 0.7 ? [0.2, 0.5, 0.12] : [0.45, 0.2, 0.2];
    const cell = 2.8 + hh(k, 303) * 0.8;
    const pathO = (hh(k, 301) - 0.5) * pl.hwid;
    const yard = hh(k, 302) < 0.7;
    const bw = 1.0 + hh(k, 304) * 0.3;
    const gap = 0.4;
    const want = Math.max(1, Math.floor((cell - 1.0 + gap) / (bw + gap)));
    const len = cell - 1.3;
    // the plot's reach in the house's frame (s behind, o across)
    let sMax = 0;
    let lo = 0;
    let hi = 0;
    for (const [x, z] of gp) {
      sMax = Math.max(sMax, (x - pl.site.x) * -pl.fx + (z - pl.site.z) * -pl.fz);
      const o = (x - pl.site.x) * pl.lx + (z - pl.site.z) * pl.lz;
      lo = Math.min(lo, o);
      hi = Math.max(hi, o);
    }
    const rowsS: number[] = [];
    for (let s = pl.hd + 0.3 + cell / 2; s < sMax - 0.4; s += cell) rowsS.push(s);
    for (let s = pl.hd + 0.3 - cell / 2; s > -pl.hd + 0.3 + cell / 2; s -= cell) rowsS.push(s);
    // a block wholly in the garden plot, wholly in or wholly out of the toft (its fence is laid along that edge)
    const fitsG = (pts: P2[], inset: number, r = 0.3): boolean => {
      let ins = 0;
      for (const [x, z] of pts) {
        if (inDepth(gp, x, z) < inset) return false;
        if (pal.length && palisadeNear(pal, x, z).inside !== palSide) return false;
        const d = gp === own ? 1 : inDepth(own, x, z);
        if (Math.abs(d) < 0.5) return false;
        if (d > 0) ins++;
        if (!inp.clear(x, z, r, { road: 0.8, foot: 0.9, door: 2.0 })) return false;
      }
      return ins === 0 || ins === pts.length;
    };
    const todo: (() => void)[] = [];
    for (const s of rowsS) {
      for (let o = lo + 0.4 + cell / 2; o < hi - 0.4; o += cell) {
        const behind = s - cell / 2 > pl.hd;
        const beside = Math.abs(o) - cell / 2 > pl.hwid + 0.5;
        if (!behind && !beside) continue;
        // the work yard behind the door (most houses), and the path down the garden from the house
        if (yard && !beside && s - cell / 2 < pl.hd + 0.6 + cell * 0.5) continue;
        if (behind && Math.abs(o - pathO) < cell / 2) continue;
        const ck = k + s * 0.71 + o * 1.37;
        const ss = s + (hh(ck, 305) - 0.5) * 0.5;
        const oo = o + (hh(ck, 306) - 0.5) * 0.5;
        const roll = hh(ck, 307);
        counts.fillCells++;
        let done = false;
        if (roll < pBeds) {
          // the block the cell holds, else a smaller one round what stands there (a tree, a hen house, the plot's edge)
          const herb = hh(ck, 308) < 0.15;
          for (const [w2, l2] of [[want, len], [Math.max(1, want - 1), len * 0.7], [1, Math.min(len, 1.5)]]) {
            const a2 = l2 / 2 + 0.3;
            const b2 = (w2 * bw + (w2 - 1) * gap) / 2 + 0.3;
            if (!fitsG(rectPts(pl, ss, oo, a2, b2), 0.4)) continue;
            todo.push(() => layBeds(pl, k + ck * 0.1, ss, oo, a2, b2, w2, bw, gap, l2, herb, false));
            done = true;
            break;
          }
        } else if (roll < pBeds + pTree) {
          const [x, z] = worldAt(pl, ss, oo);
          if (fitsG([[x, z]], 1.2, 1.2)) {
            todo.push(() => tree(x, z, k * 5 + ck, true));
            done = true;
          }
        }
        // a currant bush or two: the cottage garden's own, and wherever a bed or a tree would not go
        if (!done && (roll < pBeds + pTree + pBush || hh(ck, 315) < 0.6)) {
          const n = 1 + Math.floor(hh(ck, 309) * 3);
          for (let i = 0; i < n; i++) {
            const [x, z] = worldAt(pl, ss + (hh(ck + i, 310) - 0.5) * (cell - 1.6), oo + (hh(ck + i, 311) - 0.5) * (cell - 1.6));
            if (!fitsG([[x, z]], 0.8, 0.5)) continue;
            const sz = 0.55 + hh(ck + i, 312) * 0.35;
            todo.push(() => {
              bushes.put(x, inp.baseY(x, z, 0.3) - 0.05, z, hh(ck + i, 313) * 6.28, sz * 1.2, sz * 0.9, sz, mul(pick(LEAF, hh(ck + i, 314)), 0.85));
              inp.occupy(x, z, sz * 0.5);
            });
          }
        }
      }
    }
    counts.filled += todo.length;
    for (const f of todo) f();
  };

  // Plots in hash order, so any cap trims evenly across the town.
  const order = [...plots].sort((a, b) => hh(a.k, 201) - hh(b.k, 201));
  const village = inp.rural;
  for (const pl of order) {
    if (++ty % 4 === 0) yield;
    const k = pl.k;
    const R = (salt: number) => hh(k, salt);
    const big = pl.area > (village ? 700 : 420);
    const loose = 1 - pl.core;
    switch (pl.kind) {
      case 'church': {
        // a yew in the churchyard, two in a big one
        const yews = big ? 2 : 1;
        let put = 0;
        for (const [x, z] of openSpots(pl, k + 170)) {
          if (put >= yews) break;
          if (inDepth(pl.poly.p, x, z) < 2.2 || !inp.clear(x, z, 2.2, { road: 1.2, foot: 2.5, door: 3 })) continue;
          tree(x, z, k * 7 + put, false, mul(YEW, 0.9 + R(171 + put) * 0.2));
          put++;
        }
        if (RX.cloister.test(pl.site.slot.name)) {
          bedBlock(pl, 3, { herb: true });
          bedBlock(pl, 3);
          fruitTrees(pl, k, 6, true);
        }
        break;
      }
      case 'trade':
        // bounded only: a trade's yard is the town-life pass's
        break;
      case 'apiary':
        skeps(pl, k, 4 + Math.floor(R(180) * 3));
        skeps(pl, k + 7, 3 + Math.floor(R(181) * 3));
        if (big || R(182) < 0.5) skeps(pl, k + 13, 3 + Math.floor(R(183) * 3));
        fruitTrees(pl, k, 3 + Math.floor(G * 4), big);
        if (R(184) < 0.5) bedBlock(pl, 2);
        break;
      case 'fold': {
        // a sheepfold: a hurdle pen in the croft
        for (const [x, z] of openSpots(pl, k + 190)) {
          const pw = 6 + R(191) * 2;
          const pd = 5 + R(192) * 1.5;
          const corners: P2[] = [];
          for (const [a, b] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
            corners.push([x + (pl.lx * a * pw) / 2 - (pl.fx * b * pd) / 2, z + (pl.lz * a * pw) / 2 - (pl.fz * b * pd) / 2]);
          }
          if (!corners.every(([cx, cz]) => inDepth(pl.poly.p, cx, cz) > 0.8 && inp.clear(cx, cz, 0.5, { road: 1, foot: 1, door: 2.5 }))) continue;
          if (!inp.clear(x, z, 1.5, { road: 1, foot: 1 })) continue;
          for (let e = 0; e < 4; e++) {
            const [ax, az] = corners[e];
            const [bx, bz] = corners[(e + 1) % 4];
            const len = Math.hypot(bx - ax, bz - az);
            const nP = Math.max(1, Math.round(len / 1.8));
            const yaw = yawAlong((bx - ax) / len, (bz - az) / len);
            for (let i = 0; i < nP; i++) {
              if (e === 0 && i === Math.floor(nP / 2)) continue; // its hurdle-gate, open
              const t = (i + 0.5) / nP;
              const px = ax + (bx - ax) * t;
              const pz = az + (bz - az) * t;
              hurdles.put(px, groundAt(px, pz) - 0.04, pz, yaw, len / nP + 0.04, 0.95, 1);
              inp.occupy(px, pz, 0.4);
            }
          }
          field.wearRect({ x, z, ux: pl.lx, uz: pl.lz, vx: -pl.fx, vz: -pl.fz, hw: pw / 2 - 0.3, hl: pd / 2 - 0.3 }, 0.55, 0.8);
          inp.occupy(x, z, Math.min(pw, pd) / 2 - 0.3);
          break;
        }
        if (R(193) < 0.5) bedBlock(pl, 1);
        break;
      }
      case 'farm':
        if (R(200) < 0.8) pigsty(pl, k);
        if (R(202) < 0.7) henHouse(pl, k);
        if (R(203) < 0.45) {
          const spots = edgeSpots(pl, 1.4, k + 204);
          const sp = spots.find((s) => inp.clear(s.x, s.z, 1.2, { road: 1.2, foot: 1.2, door: 2.5 }) && inDepth(pl.poly.p, s.x, s.z) > 1.1);
          if (sp) {
            // a lean-to cart shed at the yard's edge
            shed(sp.x + sp.nx * 0.2, sp.z + sp.nz * 0.2, sp.nx, sp.nz, 3.4, 2.1, 2.4, k + 1);
            inp.occupy(sp.x + sp.nx * 0.6, sp.z + sp.nz * 0.6, 1.7);
          }
        }
        if (R(205) < 0.6) {
          const sp = openSpots(pl, k + 206).find(([x, z]) => inp.clear(x, z, 1.1, { road: 1, foot: 1.2, door: 2.5 }));
          if (sp) dungHeap(sp[0], sp[1], k + 2);
        }
        if (R(207) < 0.5) bedBlock(pl, 2);
        if (R(211) < 0.5) bedBlock(pl, 4 + Math.floor(R(212) * 4), { strip: true });
        if (R(208) < 0.4 + G * 0.4) fruitTrees(pl, k, 1 + Math.floor(G * 4), big && G > 0.5);
        if (R(209) < 0.4) woodpile(pl, k);
        if (G > 0.45) scrub(pl, k, Math.floor(1 + G * 4));
        break;
      case 'herbal':
        bedBlock(pl, 3, { herb: true });
        bedBlock(pl, 2, { herb: true });
        if (R(210) < 0.6) fruitTrees(pl, k, 1 + Math.floor(G * 2), false);
        break;
      case 'house': {
        // the kitchen garden: nearly every household, fewer in a town's heart;
        // a croft's strips behind a long village plot
        const pBeds = (village ? 0.95 : 0.85) * (1 - pl.core * 0.35);
        if (R(220) < pBeds) bedBlock(pl, big ? 3 + Math.floor(R(221) * 2) : 2 + Math.floor(R(221) * 2));
        if (R(222) < 0.4) bedBlock(pl, 1 + Math.floor(R(223) * 2), { herb: true });
        if (R(236) < (pl.burg ? 0.8 : (village ? 0.6 : 0.3) * loose)) bedBlock(pl, 4 + Math.floor(R(237) * 4), { strip: true });
        // the yard's life: each by its own chance, and at least one of them
        const yard: [number, () => boolean][] = [
          [(village ? 0.45 : 0.22) * loose + 0.08, () => henHouse(pl, k)],
          [(village ? 0.32 : 0.1) * loose, () => pigsty(pl, k)],
          [0.08 + G * 0.2, () => skeps(pl, k, 2 + Math.floor(R(229) * 3))],
          [0.4, () => woodpile(pl, k)],
          [0.3, () => washing(pl, k)],
          [0.3, () => waterButt(pl, k)],
        ];
        let any = false;
        yard.forEach(([p, f], i) => {
          if (R(240 + i) < p && f()) any = true;
        });
        for (let j = 0; j < yard.length && !any; j++) {
          const [p, f] = yard[(j + Math.floor(R(250) * yard.length)) % yard.length];
          if (p >= 0.1 && f()) any = true;
        }
        if (village && R(226) < 0.2) {
          const sp = openSpots(pl, k + 227).find(([x, z]) => inp.clear(x, z, 1.1, { road: 1, foot: 1.5, door: 2.5 }));
          if (sp) dungHeap(sp[0], sp[1], k + 3);
        }
        // fruit trees by the roll: one now and then where it is open, a few
        // where it is lush, an orchard behind a big croft
        const nTrees = G < 0.3 ? (R(232) < 0.3 + G ? 1 : 0) : 1 + Math.floor(R(233) * (1 + G * 4));
        const orchard = big && G > 0.5 && R(234) < G;
        if (nTrees > 0) fruitTrees(pl, k, orchard ? 4 + Math.floor(G * 5) : nTrees, orchard);
        if (G > 0.5 && pl.core < (village ? 1 : 0.45)) scrub(pl, k, Math.floor((G - 0.35) * (village ? 8 : 5) * R(235)));
        fillGarden(pl, k);
        break;
      }
    }
  }

  for (const [x, z, r] of occ) inp.occupy(x, z, r);

  // --- commit -----------------------------------------------------------------
  const own = [fences, walls, hedges, sheds, beds, rows, sticks, shadowBox];
  for (const b of own) b.commit();
  // The caster: the boundaries' and the sheds' shadow boxes (what sets them
  // on the ground). The shadow generator is installed after the dressing
  // (SettlementTier), so it joins its list on the first frame — the same
  // list, the same cascades; nothing here if shadows are off.
  const casters = [shadowBox.mesh].filter((m) => m.isEnabled());
  if (casters.length) {
    scene.onBeforeRenderObservable.addOnce(() => {
      const gen = atmosphereOf(scene)?.sun?.getShadowGenerator();
      if (gen instanceof ShadowGenerator) for (const m of casters) gen.addShadowCaster(m, false);
    });
  }
  // The small detail goes out past a camera radius where it is sub-pixel.
  const detail = [rows.mesh, sticks.mesh].filter((m) => m.isEnabled());
  if (detail.length) {
    let on = true;
    const obs = scene.onBeforeRenderObservable.add(() => {
      const cam = scene.activeCamera;
      if (!cam) return;
      const r = cam instanceof ArcRotateCamera ? cam.radius : cam.position.y;
      const want = on ? r < DETAIL_RADIUS + 20 : r < DETAIL_RADIUS - 20;
      if (want !== on) {
        on = want;
        for (const m of detail) m.setEnabled(on);
      }
    });
    scene.onDisposeObservable.addOnce(() => scene.onBeforeRenderObservable.remove(obs));
  }

  const out: PlotStats = {
    plots: plots.length,
    fence: fences.count,
    hedge: hedges.count,
    wall: walls.count,
    beds: counts.beds,
    rows: rows.count,
    sheds: sheds.count,
    sticks: sticks.count,
    trees: stats.trees,
    skeps: stats.skeps,
    heaps: stats.heaps,
    roll,
    season,
  };
  if (pal.length) console.info(`[settlement] plots by the palisade: ${JSON.stringify({ ...palStat, m2: Math.round(palStat.m2) })}`);
  console.info(
    `[settlement] plots: ${JSON.stringify({ ...out, roll: undefined })} garden fill ${counts.filled}/${counts.fillCells} roll ${roll.key} greenness ${roll.greenness.toFixed(2)} ${roll.boundary}${roll.hills ? ' (hills)' : ''}, ${season}`,
  );
  return out;
}
