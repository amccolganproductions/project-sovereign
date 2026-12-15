import type { AtlasWorld } from '../atlas/atlasWorld';
import { SHADE_RELIEF } from '../atlas/atlasWorld';
import type { Bridge } from '../atlas/bridges';
import { findBridges } from '../atlas/bridges';
import { LAND_EPS } from '../atlas/coast';
import type { FieldGrid } from '../atlas/fields';
import { boxBlur, fillRing, forDisc, forSegment, gridOver, ihash, now, sampleField, smooth01 } from '../atlas/fields';
import type { Landcover } from '../atlas/landcover';
import { buildLandcover } from '../atlas/landcover';
import type { RoadClass, RouteField, RouteRiver } from '../atlas/routes';
import { buildRouteField } from '../atlas/routes';
import { pointInPolygon } from '../geometry';
import type { TerrainRegion } from '../Heightfield';
import { deckProfile } from './nature/countyBridges';

/**
 * THE REGION BAKE — every CPU field the county land (countyLand.ts) draws a
 * world rectangle with, re-baked at county resolution from the session's ONE
 * atlas world (atlas/atlasWorld.ts): the same reshaped land, the same river
 * lines, the same landcover rules and seed, so the county is the world map
 * seen closer and never a different map.
 *
 * Every field sits on ONE grid (`grid`) that covers the WHOLE mesh, apron
 * and all — a field that stopped short would be CLAMP-streaked across the
 * rest. Every field is encoded so a ZEROED texel (VRAM pressure zeroing a
 * mip level, render/textureHeal.ts) reads as plain meadow on flat ground, no
 * road, no river, no border, inside the county (settlementGround.ts's law).
 *
 * THE COMPOSITE HEIGHT. The land under the county map is the atlas's
 * reshaped coast heights (coast.hf), read with a clamped bicubic (smooth at
 * the county's vertex density, never overshooting its four neighbours), plus
 * MICRO-RELIEF: gentle swells on the plains, broken ground in the hills, by
 * how hilly the land is (local relief of the shaped field, and the Hills,
 * Foothills and Mountainside points). The relief is ZERO in an eased corridor
 * round every road, in the river channels, in a disc round every place, in
 * the shore band and out in the apron; it never takes land under LAND_EPS.
 * `composite` is that function; the mesh samples it, the normal map is baked
 * from it, and countyLand.ts's `heightAt` interpolates the mesh it made.
 */

/** Road half-widths on the county map (map units). The atlas's map-scale
 *  ones (0.5 / 0.3 / 0.36) are hairlines from the county's camera; these
 *  carry a column of ~1.5-unit rider tokens two abreast (lateral +-0.45). */
export const COUNTY_ROAD_HW: Record<RoadClass, number> = { kings: 0.9, local: 0.62, pass: 0.64 };
/** A river is drawn at least this wide (half-width) on the county map. */
export const RIVER_MIN_HW = 0.42;
/** A local road crosses a river narrower than this (half-width) by a ford. */
export const FORD_HW = 0.75;
/** The bridges' measure: the abutment ramp past each bank (map units), the
 *  deck's hump over the higher bank, and its camber over the water. */
const BRIDGE = {
  stone: { ramp: 1.15, rise: 0.42, camber: 0.08, edge: 0.25 },
  timber: { ramp: 0.85, rise: 0.26, camber: 0.03, edge: 0.15 },
};
/** The atlas's deck run past each bank (atlas/bridges.ts BANK). */
const ATLAS_BANK = 0.55;

/** Micro-relief: the amplitude (map units) on the flattest plain and its
 *  rise in the hilliest ground — together at most RELIEF.max. */
// Hill raised 0.28 -> 0.75 (bug inbox 10-29: "this county has hills, but
// it doesn't look very hilly"): 0.35 across a 60-80 unit county was a ripple.
export const RELIEF = { base: 0.07, hill: 0.75, max: 0.82 };
/** The corridor (map units from the road's centreline) where the relief is
 *  zero, and where it is back to full. */
const ROAD_FLAT = { zero: 2.5, full: 4.5 };
/** The same beyond a river's edge, and inland from the shore. */
const RIVER_FLAT = { zero: 0.8, full: 3.2 };
const SHORE_FLAT = { zero: 3, full: 7 };
/** Flat discs round places: radius by type (map units), eased over `ease`. */
const PLACE_FLAT: Record<string, number> = {
  Settlement: 8,
  Fortification: 6.5,
  Village: 5.5,
  "Traveler's Inn": 4,
  Mine: 4,
};
/** Every wilderness point keeps a pad this wide. */
const WILD_FLAT = 3.5;
/** ...but a hill point only a seat for its marker: the hills are the point. */
const HILL_FLAT = 1.5;
const PLACE_EASE = 2.5;
const WILD_TYPES = new Set([
  'Plains',
  'Hills',
  'Foothills',
  'Scrubland',
  'Forest',
  'Mountainside',
  'Wetlands',
  'Riverbank',
  'Cliffs',
  'Coastline',
  'Beach',
]);
/** Hilliness from the points: radius (as landcover.ts's blobs) and weight. */
const HILL_POINTS: Record<string, [number, number]> = {
  Hills: [19, 0.85],
  Foothills: [19, 0.7],
  Mountainside: [16, 1],
  Cliffs: [6.5, 0.8],
};
/** Places whose pad keeps the border's ink off (town and castle footprints). */
const INK_PADS: Record<string, number> = { Settlement: 7, Fortification: 5.5, Village: 4.5 };

/** Border proximity reach (map units): the focus border's vector (its ink
 *  line and gilt wash), and the other borders' plain distance (a faint line). */
export const COUNTY_BORDER_REACH = 4;
export const OTHER_BORDER_REACH = 2.5;
const PIECE = 1.0;
const SIDE = 0.9;

export interface RegionPad {
  x: number;
  z: number;
  r: number;
  /** The trees' own keep-out: no TRUNK nearer than this (the model's real
   *  reach + a margin + a crown, places/index.ts treeKeep). Absent: r x 0.8. */
  tree?: number;
  /** What stands there (a county structure's name, e.g. "Grazing Pasture"):
   *  the dressing keeps its flocks by the pastures, huts and farmsteads. */
  name?: string;
  /** What it IS (a new world's stored kind, "Grazing Pasture"): read before
   *  the name, which a new world makes "<nearest place> <Kind>". */
  kind?: string;
}

export interface RegionBakeInput {
  aw: AtlasWorld;
  /** The area of interest (the county's pan bounds, the ride's square). */
  core: TerrainRegion;
  /** How far the mesh runs on past `core` (it fades into the sky there). */
  apron: number;
  /** The county whose border is inked and whose land is undimmed; null
   *  for none (nothing dimmed, no ink). */
  focus: string | null;
  gfx: 'low' | 'medium' | 'high';
  /** Extra places to keep flat (a county payload's structures). */
  pads: RegionPad[];
}

export interface CountyBridge extends Bridge {
  /** Its class, always set here. */
  cls: RoadClass;
  /** The whole length (= span here: ramp to ramp) and the deck profile
   *  along it (nature/countyBridges.ts — the mesh and heightAt read it). */
  length: number;
  profile: number[];
  ground: number[];
  /** The water's surface under it, and the water's length along the road. */
  water: number;
  waterLen: number;
}

export interface RegionMesh {
  /** The graded grid's vertex columns and rows (world x and z). */
  xs: Float64Array;
  zs: Float64Array;
  /** Composite heights, row-major (zs outer). */
  heights: Float32Array;
}

export interface RegionBake {
  core: TerrainRegion;
  /** The mesh's whole rectangle (core + apron). */
  ext: TerrainRegion;
  /** The grid EVERY field sits on. */
  grid: FieldGrid;
  cover: Landcover;
  /** Roads at the county's widths and the rivers, on `grid`. */
  routes: RouteField;
  /** RGBA8: lighting normal x, z (as coast.ts packs them); signed shore
   *  distance; A = place pad (255 inside a town's or a castle's). */
  norm: Uint8Array;
  /** RGBA8: R, G the vector to the focus county's border (+-REACH around
   *  128, 0 0 = none within reach); B = outside the focus county (255); A =
   *  another county border's proximity (1 - d/OTHER_BORDER_REACH). */
  aux: Uint8Array;
  /** RGBA8: R, G the river's flow direction (around 128); B = a ford; A 0. */
  flow: Uint8Array;
  mesh: RegionMesh;
  composite(x: number, z: number): number;
  bridges: CountyBridge[];
  /** The fords: the river's half-width there, the road's heading (yaw, as a
   *  bridge's) and its half-width. */
  fords: { x: number; z: number; hw: number; yaw: number; roadHw: number }[];
  /** Where to name the neighbouring counties: just across the border. */
  neighbours: { id: string; name: string; x: number; z: number }[];
  ms: Record<string, number>;
  stats: { texel: number; W: number; H: number; vx: number; vz: number; tris: number; dense: number };
}

/** Dense mesh spacing per gfx tier (map units between vertices), and the
 *  vertex budget per side of the dense core. */
const MESH = {
  low: { dense: 0.55, coarse: 2.4, maxCore: 360 },
  medium: { dense: 0.3, coarse: 1.6, maxCore: 620 },
  high: { dense: 0.27, coarse: 1.4, maxCore: 720 },
};
/** Field texel bounds, and the most texels a field side may have. */
const FIELD = { min: 0.25, max: 0.6, sideMax: { low: 576, medium: 896, high: 1024 } };

/** A graded axis: `d` spacing over [c0, c1], growing geometrically to `dc`
 *  outward, out to [e0, e1]. No T-junctions: the grid is rectilinear. */
function gradedAxis(c0: number, c1: number, e0: number, e1: number, d: number, dc: number): Float64Array {
  const n = Math.max(2, Math.ceil((c1 - c0) / d));
  const core: number[] = [];
  for (let i = 0; i <= n; i++) core.push(c0 + ((c1 - c0) * i) / n);
  const step = (c1 - c0) / n;
  const out = (from: number, to: number, dir: number): number[] => {
    const pts: number[] = [];
    let s = step;
    let p = from;
    while (dir * (to - p) > 1e-6) {
      s = Math.min(dc, s * 1.12);
      p += dir * s;
      if (dir * (to - p) < s * 0.5) p = to;
      pts.push(p);
    }
    return pts;
  };
  const left = out(c0, e0, -1).reverse();
  const right = out(c1, e1, 1);
  return Float64Array.from([...left, ...core, ...right]);
}

/** Index of the cell [a[i], a[i+1]] holding v (clamped). */
export function cellOf(a: Float64Array, v: number): number {
  let lo = 0;
  let hi = a.length - 2;
  if (v <= a[0]) return 0;
  if (v >= a[hi + 1]) return hi;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (a[mid] <= v) lo = mid;
    else hi = mid - 1;
  }
  return lo;
}

export function bakeRegion(inp: RegionBakeInput): RegionBake {
  const { aw, core, focus } = inp;
  const world = aw.world;
  const t0 = now();
  let last = t0;
  const ms: Record<string, number> = {};
  const lap = (k: string) => {
    const t = now();
    ms[k] = Math.round(t - last);
    last = t;
  };

  const ext: TerrainRegion = {
    minX: core.minX - inp.apron,
    minZ: core.minZ - inp.apron,
    maxX: core.maxX + inp.apron,
    maxZ: core.maxZ + inp.apron,
  };
  const spanX = ext.maxX - ext.minX;
  const spanZ = ext.maxZ - ext.minZ;
  // (eight texels of the side go to the two-texel margins and gridOver's
  // rounding of W up to a multiple of 64)
  const texel = Math.min(FIELD.max, Math.max(FIELD.min, Math.max(spanX, spanZ) / (FIELD.sideMax[inp.gfx] - 8)));
  // Two texels past the mesh on every side: CLAMP never reaches it.
  const grid = gridOver(
    { minX: ext.minX - 2 * texel, minZ: ext.minZ - 2 * texel, maxX: ext.maxX + 2 * texel, maxZ: ext.maxZ + 2 * texel },
    texel,
  );
  const G = grid;
  const n = G.W * G.H;
  const inExt = (x: number, z: number, m = 0) =>
    x >= ext.minX - m && x <= ext.maxX + m && z >= ext.minZ - m && z <= ext.maxZ + m;

  // --- the places ---------------------------------------------------------
  const places: RegionPad[] = [];
  const inkPads: RegionPad[] = [];
  for (const l of world.locations) {
    if (!inExt(l.x, l.y, 12)) continue;
    const r = PLACE_FLAT[l.type]
      ?? (l.type === 'Hills' || l.type === 'Foothills' ? HILL_FLAT
        : WILD_TYPES.has(l.type) ? WILD_FLAT : 0);
    if (r > 0) places.push({ x: l.x, z: l.y, r });
    const ink = INK_PADS[l.type];
    if (ink) inkPads.push({ x: l.x, z: l.y, r: ink });
  }
  for (const t of world.tolls ?? []) if (inExt(t.x, t.y, 12)) places.push({ x: t.x, z: t.y, r: 3.5 });
  for (const p of inp.pads) if (inExt(p.x, p.z, 12)) places.push(p);

  // --- the landcover, at county resolution, by the SAME rules and seed ----
  const cover = buildLandcover({
    world,
    heights: aw.shaped,
    coast: aw.coast,
    seed: aw.seed,
    rivers: aw.valleys.rivers,
    grid: G,
  });
  lap('landcover');

  // --- roads at the county's widths, and the rivers ----------------------
  const rivers: RouteRiver[] = aw.valleys.rivers.map((r) => ({
    path: r.path,
    hw: r.hw.map((h) => Math.max(h, RIVER_MIN_HW)),
  }));
  const routes = buildRouteField(world, rivers, ext, texel, COUNTY_ROAD_HW, G);
  lap('routes');

  // --- the micro-relief's amplitude ----------------------------------------
  // On a 0.7-unit mask grid over the mesh (every mask eases over 2+ units):
  // hilliness, times the flat masks.
  const mg = gridOver({ minX: ext.minX - 1, minZ: ext.minZ - 1, maxX: ext.maxX + 1, maxZ: ext.maxZ + 1 }, 0.7);
  const mn = mg.W * mg.H;
  // Hilliness: the local standard deviation of the shaped heights (exporter
  // units) over ~10 units, on a 2-unit grid.
  const hg = gridOver({ minX: ext.minX - 4, minZ: ext.minZ - 4, maxX: ext.maxX + 4, maxZ: ext.maxZ + 4 }, 2);
  const hn = hg.W * hg.H;
  const m1 = new Float32Array(hn);
  const m2 = new Float32Array(hn);
  for (let r = 0; r < hg.H; r++) {
    for (let c = 0; c < hg.W; c++) {
      const h = Math.max(0, aw.shaped.sample(hg.x0 + c * hg.texel, hg.z0 + r * hg.texel));
      m1[r * hg.W + c] = h;
      m2[r * hg.W + c] = h * h;
    }
  }
  boxBlur(m1, hg.W, hg.H, 3, 2);
  boxBlur(m2, hg.W, hg.H, 3, 2);
  const hill = new Float32Array(hn);
  for (let i = 0; i < hn; i++) hill[i] = smooth01(0.5, 3.0, Math.sqrt(Math.max(0, m2[i] - m1[i] * m1[i])));
  for (const l of world.locations) {
    const hp = HILL_POINTS[l.type];
    if (!hp || !inExt(l.x, l.y, hp[0])) continue;
    forDisc(hg, l.x, l.y, hp[0], (i, d) => {
      const v = hp[1] * (1 - smooth01(hp[0] * 0.5, hp[0], d));
      if (v > hill[i]) hill[i] = v;
    });
  }
  // The flat masks.
  const roadD = new Float32Array(mn).fill(99);
  for (const road of routes.roads) {
    const p = road.path;
    for (let k = 1; k < p.length; k++) {
      const ax = p[k - 1][0];
      const az = p[k - 1][1];
      const bx = p[k][0];
      const bz = p[k][1];
      if (!inExt(Math.min(ax, bx), Math.min(az, bz), ROAD_FLAT.full + 40) && !inExt(Math.max(ax, bx), Math.max(az, bz), ROAD_FLAT.full + 40)) continue;
      forSegment(mg, ax, az, bx, bz, ROAD_FLAT.full + 0.5, (i, d) => {
        if (d < roadD[i]) roadD[i] = d;
      });
    }
  }
  const riverD = new Float32Array(mn).fill(99);
  for (const rv of rivers) {
    const p = rv.path;
    for (let k = 1; k < p.length; k++) {
      const hw = Math.max(rv.hw[k - 1], rv.hw[k]);
      forSegment(mg, p[k - 1][0], p[k - 1][1], p[k][0], p[k][1], hw + RIVER_FLAT.full + 0.5, (i, d) => {
        const e = d - hw;
        if (e < riverD[i]) riverD[i] = e;
      });
    }
  }
  const placeM = new Float32Array(mn).fill(1);
  for (const p of places) {
    forDisc(mg, p.x, p.z, p.r + PLACE_EASE, (i, d) => {
      const v = smooth01(p.r, p.r + PLACE_EASE, d);
      if (v < placeM[i]) placeM[i] = v;
    });
  }
  // interleaved: amplitude, hilliness (one bilinear read gives both)
  const amp = new Float32Array(mn * 2);
  const shoreG = aw.coast.grid;
  for (let r = 0; r < mg.H; r++) {
    const z = mg.z0 + r * mg.texel;
    for (let c = 0; c < mg.W; c++) {
      const x = mg.x0 + c * mg.texel;
      const i = r * mg.W + c;
      const sh = sampleField(aw.coast.shore, shoreG, x, z);
      if (sh <= 0) continue;
      const hl = sampleField(hill, hg, x, z);
      // out in the apron the relief eases away: the far land is the atlas's
      const out = Math.max(core.minX - x, x - core.maxX, core.minZ - z, z - core.maxZ, 0);
      const mask =
        smooth01(ROAD_FLAT.zero, ROAD_FLAT.full, roadD[i]) *
        smooth01(RIVER_FLAT.zero, RIVER_FLAT.full, riverD[i]) *
        placeM[i] *
        smooth01(SHORE_FLAT.zero, SHORE_FLAT.full, sh) *
        (1 - smooth01(8, 26, out));
      amp[i * 2] = Math.min(RELIEF.max, RELIEF.base + RELIEF.hill * hl) * mask;
      amp[i * 2 + 1] = hl;
    }
  }
  lap('relief');

  // --- the composite height ------------------------------------------------
  const hd = aw.coast.hf.data;
  const HW = aw.coast.hf.width;
  const HH = aw.coast.hf.height;
  /** Clamped Catmull-Rom on the reshaped coast heights (inlined: it runs
   *  for every vertex and every field texel). */
  const base = (x: number, z: number): number => {
    const cx = x < 0 ? 0 : x > HW - 1.001 ? HW - 1.001 : x;
    const cz = z < 0 ? 0 : z > HH - 1.001 ? HH - 1.001 : z;
    const c0 = cx | 0;
    const r0 = cz | 0;
    const tx = cx - c0;
    const tz = cz - r0;
    const tx2 = tx * tx;
    const tx3 = tx2 * tx;
    const tz2 = tz * tz;
    const tz3 = tz2 * tz;
    const x0 = (-tx + 2 * tx2 - tx3) * 0.5;
    const x1 = (2 - 5 * tx2 + 3 * tx3) * 0.5;
    const x2 = (tx + 4 * tx2 - 3 * tx3) * 0.5;
    const x3 = (-tx2 + tx3) * 0.5;
    const z0 = (-tz + 2 * tz2 - tz3) * 0.5;
    const z1 = (2 - 5 * tz2 + 3 * tz3) * 0.5;
    const z2 = (tz + 4 * tz2 - 3 * tz3) * 0.5;
    const z3 = (-tz2 + tz3) * 0.5;
    const cm = c0 > 0 ? c0 - 1 : 0;
    const cp = c0 + 1;
    const cq = c0 + 2 < HW ? c0 + 2 : HW - 1;
    const rm = (r0 > 0 ? r0 - 1 : 0) * HW;
    const ro = r0 * HW;
    const rp = (r0 + 1) * HW;
    const rq = (r0 + 2 < HH ? r0 + 2 : HH - 1) * HW;
    const a = hd[ro + c0];
    const b = hd[ro + cp];
    const c = hd[rp + c0];
    const d = hd[rp + cp];
    const v =
      z0 * (x0 * hd[rm + cm] + x1 * hd[rm + c0] + x2 * hd[rm + cp] + x3 * hd[rm + cq]) +
      z1 * (x0 * hd[ro + cm] + x1 * a + x2 * b + x3 * hd[ro + cq]) +
      z2 * (x0 * hd[rp + cm] + x1 * c + x2 * d + x3 * hd[rp + cq]) +
      z3 * (x0 * hd[rq + cm] + x1 * hd[rq + c0] + x2 * hd[rq + cp] + x3 * hd[rq + cq]);
    const hi = a > b ? (a > c ? (a > d ? a : d) : c > d ? c : d) : b > c ? (b > d ? b : d) : c > d ? c : d;
    const lo = a < b ? (a < c ? (a < d ? a : d) : c < d ? c : d) : b < c ? (b < d ? b : d) : c < d ? c : d;
    return v > hi ? hi : v < lo ? lo : v;
  };
  // The relief's noise: smooth value noise from a seeded 256x256 lattice
  // table (a world-space lattice, so any region of the world reads the same
  // relief at the same point; it repeats every 256 lattice cells — 280+ map
  // units at the finest octave, farther than any county). A table read is a
  // third of the cost of hashing each corner, and this runs ~2M times a bake.
  const NT = 256;
  const table = new Float32Array(NT * NT * 4);
  for (let k = 0; k < 4; k++) {
    for (let j = 0; j < NT; j++) for (let i = 0; i < NT; i++) table[(k * NT + j) * NT + i] = ihash(i, j, aw.seed + 4101 + k);
  }
  const tnoise = (x: number, y: number, k: number): number => {
    const xf = Math.floor(x);
    const yf = Math.floor(y);
    let fx = x - xf;
    let fy = y - yf;
    fx = fx * fx * (3 - 2 * fx);
    fy = fy * fy * (3 - 2 * fy);
    const i0 = xf & 255;
    const j0 = yf & 255;
    const i1 = (i0 + 1) & 255;
    const o0 = (k * NT + j0) * NT;
    const o1 = (k * NT + ((j0 + 1) & 255)) * NT;
    const a = table[o0 + i0];
    const b = table[o0 + i1];
    const c = table[o1 + i0];
    const d = table[o1 + i1];
    return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy;
  };
  const relief = (x: number, z: number): number => {
    const fx = Math.min(mg.W - 1.001, Math.max(0, (x - mg.x0) / mg.texel));
    const fz = Math.min(mg.H - 1.001, Math.max(0, (z - mg.z0) / mg.texel));
    const c = fx | 0;
    const r = fz | 0;
    const tx = fx - c;
    const tz = fz - r;
    const o00 = (r * mg.W + c) * 2;
    const o10 = o00 + 2;
    const o01 = o00 + mg.W * 2;
    const o11 = o01 + 2;
    const w00 = (1 - tx) * (1 - tz);
    const w10 = tx * (1 - tz);
    const w01 = (1 - tx) * tz;
    const w11 = tx * tz;
    const a = amp[o00] * w00 + amp[o10] * w10 + amp[o01] * w01 + amp[o11] * w11;
    if (a <= 1e-4) return 0;
    const hl = amp[o00 + 1] * w00 + amp[o10 + 1] * w10 + amp[o01 + 1] * w01 + amp[o11 + 1] * w11;
    const swell =
      (tnoise(x / 6.5, z / 6.5, 0) - 0.5) * 2 * 0.55 +
      (tnoise(x / 2.6, z / 2.6, 1) - 0.5) * 2 * 0.3 +
      (tnoise(x / 1.1, z / 1.1, 2) - 0.5) * 2 * 0.15;
    // a rounded ridge (1 - u^2, not 1 - |u|: no crease in the hillshade)
    const u = 2 * tnoise(x / 3.4, z / 3.4, 3) - 1;
    const ridge = 1 - u * u;
    const broken = 0.55 * swell + 0.45 * (ridge - 0.45) * 2;
    return a * (swell + (broken - swell) * hl);
  };
  const composite = (x: number, z: number): number => {
    const b = base(x, z);
    if (b <= 0) return b;
    return Math.max(LAND_EPS, b + relief(x, z));
  };

  // --- the mesh: a graded grid, dense over the core -----------------------
  const mspec = MESH[inp.gfx];
  const coreSpan = Math.max(core.maxX - core.minX, core.maxZ - core.minZ);
  const dense = Math.max(mspec.dense, coreSpan / mspec.maxCore);
  const xs = gradedAxis(core.minX, core.maxX, ext.minX, ext.maxX, dense, mspec.coarse);
  const zs = gradedAxis(core.minZ, core.maxZ, ext.minZ, ext.maxZ, dense, mspec.coarse);
  const vx = xs.length;
  const vz = zs.length;
  const heights = new Float32Array(vx * vz);
  for (let r = 0; r < vz; r++) for (let c = 0; c < vx; c++) heights[r * vx + c] = composite(xs[c], zs[r]);
  lap('mesh');

  // --- the lighting normal, the shore, the pads -----------------------------
  const H = new Float32Array(n);
  for (let r = 0; r < G.H; r++) {
    const z = G.z0 + r * G.texel;
    for (let c = 0; c < G.W; c++) H[r * G.W + c] = composite(G.x0 + c * G.texel, z);
  }
  const padM = new Float32Array(n);
  for (const p of inkPads) {
    forDisc(G, p.x, p.z, p.r * 1.25, (i, d) => {
      const v = 1 - smooth01(p.r, p.r * 1.25, d);
      if (v > padM[i]) padM[i] = v;
    });
  }
  const norm = new Uint8Array(n * 4);
  const enc = (v: number) => {
    const s = v < 0 ? -Math.sqrt(-v) : Math.sqrt(v);
    return Math.round((0.5 + 0.5 * Math.max(-1, Math.min(1, s))) * 255);
  };
  const inv2t = (0.5 / G.texel) * SHADE_RELIEF;
  for (let r = 0; r < G.H; r++) {
    const z = G.z0 + r * G.texel;
    const ru = Math.max(0, r - 1) * G.W;
    const rd = Math.min(G.H - 1, r + 1) * G.W;
    for (let c = 0; c < G.W; c++) {
      const i = r * G.W + c;
      const x = G.x0 + c * G.texel;
      const sx = (H[r * G.W + Math.min(G.W - 1, c + 1)] - H[r * G.W + Math.max(0, c - 1)]) * inv2t;
      const sz = (H[rd + c] - H[ru + c]) * inv2t;
      const il = 1 / Math.hypot(sx, 1, sz);
      const o = i * 4;
      norm[o] = enc(-sx * il);
      norm[o + 1] = enc(-sz * il);
      const sh = sampleField(aw.coast.shore, shoreG, x, z);
      norm[o + 2] = enc(Math.max(-128, Math.min(128, sh)) / 128);
      norm[o + 3] = Math.round(padM[i] * 255);
    }
  }
  lap('normals');

  // --- the focus county: inside/outside, its border, the other borders ----
  const aux = new Uint8Array(n * 4);
  const neighbours: RegionBake['neighbours'] = [];
  {
    const typeOf = new Map(world.locations.map((l) => [l.id, l.type]));
    const mountainCounty = new Map<string, string>();
    for (const [a, b] of world.contains) {
      if (typeOf.get(a) === 'County' && typeOf.get(b) === 'Mountain') mountainCounty.set(b, a);
    }
    const counties = world.locations.filter((l) => l.type === 'County' && l.polygon && l.polygon.length > 0);
    const indexOf = new Map<string, number>();
    counties.forEach((c, i) => indexOf.set(c.id, i + 1));
    const focusIdx = focus ? indexOf.get(focus) ?? -1 : -1;
    const raw = new Uint16Array(n);
    for (const c of counties) for (const ring of c.polygon!) fillRing(raw, G, ring, indexOf.get(c.id)!);
    const mountains: { rings: [number, number][][]; v: number }[] = [];
    for (const m of world.locations) {
      if (m.type !== 'Mountain' || !m.polygon) continue;
      const owner = mountainCounty.get(m.id);
      const v = owner ? indexOf.get(owner) : undefined;
      if (!v) continue;
      mountains.push({ rings: m.polygon, v });
      for (const ring of m.polygon) fillRing(raw, G, ring, v);
    }
    // outside the focus, softened over a texel or two (the ink covers it)
    const outside = new Float32Array(n);
    if (focusIdx > 0) for (let i = 0; i < n; i++) outside[i] = raw[i] !== focusIdx ? 1 : 0;
    boxBlur(outside, G.W, G.H, 1, 2);
    const idxAt = (x: number, z: number): number => {
      const c = Math.round((x - G.x0) / G.texel);
      const r = Math.round((z - G.z0) / G.texel);
      if (c < 0 || r < 0 || c >= G.W || r >= G.H) return 0;
      return raw[r * G.W + c];
    };
    const cg = aw.coast.grid;
    const landAt = (x: number, z: number): boolean => {
      const c = Math.round((x - cg.x0) / cg.texel);
      const r = Math.round((z - cg.z0) / cg.texel);
      if (c < 0 || r < 0 || c >= cg.W || r >= cg.H) return false;
      return aw.coast.land[r * cg.W + c] === 1;
    };
    const RF = COUNTY_BORDER_REACH;
    const RO = OTHER_BORDER_REACH;
    const bestF = new Float32Array(n).fill(RF + 1);
    const vecX = new Float32Array(n);
    const vecZ = new Float32Array(n);
    const bestO = new Float32Array(n).fill(RO + 1);
    const stamp = (focusLine: boolean, ax: number, az: number, bx: number, bz: number) => {
      const R = focusLine ? RF : RO;
      const dx = bx - ax;
      const dz = bz - az;
      const len2 = dx * dx + dz * dz;
      const t = G.texel;
      const c0 = Math.max(0, Math.floor((Math.min(ax, bx) - R - G.x0) / t));
      const c1 = Math.min(G.W - 1, Math.ceil((Math.max(ax, bx) + R - G.x0) / t));
      const r0 = Math.max(0, Math.floor((Math.min(az, bz) - R - G.z0) / t));
      const r1 = Math.min(G.H - 1, Math.ceil((Math.max(az, bz) + R - G.z0) / t));
      for (let r = r0; r <= r1; r++) {
        const pz = G.z0 + r * t;
        for (let c = c0; c <= c1; c++) {
          const px = G.x0 + c * t;
          let u = len2 > 1e-12 ? ((px - ax) * dx + (pz - az) * dz) / len2 : 0;
          u = u < 0 ? 0 : u > 1 ? 1 : u;
          const qx = ax + dx * u - px;
          const qz = az + dz * u - pz;
          const d = Math.hypot(qx, qz);
          const i = r * G.W + c;
          if (focusLine) {
            if (d < bestF[i]) {
              bestF[i] = d;
              vecX[i] = qx;
              vecZ[i] = qz;
            }
          } else if (d < bestO[i]) bestO[i] = d;
        }
      }
    };
    const rings: [number, number][][] = [];
    for (const c of counties) rings.push(...c.polygon!);
    for (const m of mountains) rings.push(...m.rings);
    for (const ring of rings) {
      for (let k = 0; k < ring.length; k++) {
        const [ax, az] = ring[k];
        const [bx, bz] = ring[(k + 1) % ring.length];
        if (!inExt(ax, az, RF + 2) && !inExt(bx, bz, RF + 2)) continue;
        const len = Math.hypot(bx - ax, bz - az);
        if (len < 1e-6) continue;
        const nx = -(bz - az) / len;
        const nz = (bx - ax) / len;
        const steps = Math.ceil(len / PIECE);
        for (let s = 0; s < steps; s++) {
          const ta = s / steps;
          const tb = (s + 1) / steps;
          const px = ax + (bx - ax) * (ta + tb) * 0.5;
          const pz = az + (bz - az) * (ta + tb) * 0.5;
          const lx = px + nx * SIDE;
          const lz = pz + nz * SIDE;
          const rx = px - nx * SIDE;
          const rz = pz - nz * SIDE;
          const i1 = idxAt(lx, lz);
          const i2 = idxAt(rx, rz);
          if (!i1 || !i2 || i1 === i2) continue;
          if (!landAt(lx, lz) || !landAt(rx, rz)) continue; // never a border on a coast
          stamp(i1 === focusIdx || i2 === focusIdx, ax + (bx - ax) * ta, az + (bz - az) * ta, ax + (bx - ax) * tb, az + (bz - az) * tb);
        }
      }
    }
    const encV = (v: number) => Math.round((0.5 + 0.5 * Math.max(-1, Math.min(1, v / RF))) * 255);
    const encD = (d: number) => Math.round(Math.max(0, 1 - d / RO) * 255);
    for (let i = 0; i < n; i++) {
      const o = i * 4;
      // no focus line within reach: a far vector, never a false line
      const far = bestF[i] > RF;
      aux[o] = far ? 0 : encV(vecX[i]);
      aux[o + 1] = far ? 0 : encV(vecZ[i]);
      aux[o + 2] = Math.round(Math.min(1, Math.max(0, outside[i])) * 255);
      aux[o + 3] = encD(bestO[i]);
    }

    // The neighbours' names, just across the focus border: probe outward
    // along it; each neighbour is named where its share of the border is
    // most central.
    const fc = focus ? counties.find((c) => c.id === focus) : undefined;
    if (fc) {
      const inFocus = (x: number, z: number) => pointInPolygon(x, z, fc.polygon!);
      const probes = new Map<string, [number, number][]>();
      const cand = counties.filter((c) => c.id !== fc.id);
      for (const ring of fc.polygon!) {
        for (let k = 0; k < ring.length; k++) {
          const [ax, az] = ring[k];
          const [bx, bz] = ring[(k + 1) % ring.length];
          const len = Math.hypot(bx - ax, bz - az);
          if (len < 1e-6) continue;
          const steps = Math.ceil(len / 2);
          for (let s = 0; s < steps; s++) {
            const t = (s + 0.5) / steps;
            const px = ax + (bx - ax) * t;
            const pz = az + (bz - az) * t;
            let nx = -(bz - az) / len;
            let nz = (bx - ax) / len;
            if (inFocus(px + nx * 1.5, pz + nz * 1.5)) {
              nx = -nx;
              nz = -nz;
            }
            const qx = px + nx * 7;
            const qz = pz + nz * 7;
            if (!landAt(qx, qz) || !inExt(qx, qz, -6)) continue;
            const hit = cand.find((c) => pointInPolygon(qx, qz, c.polygon!));
            if (!hit) continue;
            const list = probes.get(hit.id) ?? [];
            list.push([qx, qz]);
            probes.set(hit.id, list);
          }
        }
      }
      for (const [id, list] of probes) {
        if (list.length < 3) continue;
        const pick = list[Math.floor(list.length / 2)];
        const c = counties.find((k) => k.id === id)!;
        neighbours.push({ id, name: c.name, x: pick[0], z: pick[1] });
      }
    }
  }
  lap('borders');

  // --- the rivers' flow, the bridges and the fords -------------------------
  const flow = new Uint8Array(n * 4);
  const bestR = new Float32Array(n).fill(99);
  for (const rv of rivers) {
    const p = rv.path;
    for (let k = 1; k < p.length; k++) {
      const ax = p[k - 1][0];
      const az = p[k - 1][1];
      const bx = p[k][0];
      const bz = p[k][1];
      const reach = Math.max(rv.hw[k - 1], rv.hw[k]) + 1.5;
      if (!inExt(ax, az, reach + 2) && !inExt(bx, bz, reach + 2)) continue;
      const l = Math.hypot(bx - ax, bz - az) || 1;
      const dx = (bx - ax) / l;
      const dz = (bz - az) / l;
      forSegment(G, ax, az, bx, bz, reach, (i, d) => {
        if (d >= bestR[i]) return;
        bestR[i] = d;
        flow[i * 4] = Math.round((0.5 + 0.5 * dx) * 255);
        flow[i * 4 + 1] = Math.round((0.5 + 0.5 * dz) * 255);
      });
    }
  }
  const crossings = findBridges(routes, aw.drapeHf, []);
  const bridges: CountyBridge[] = [];
  const fords: RegionBake['fords'] = [];
  // ?countyford=1 (a look-dev hatch): every crossing off the King's Road is
  // a ford, so the fords can be seen in a county that has none
  const fordAll = typeof location !== 'undefined' && new URLSearchParams(location.search).get('countyford') === '1';
  for (const b of crossings.bridges) {
    if (!inExt(b.x, b.z, 2)) continue;
    const cls = b.cls ?? (b.stone ? 'kings' : 'local');
    const hw = b.hw ?? 1;
    if ((cls === 'local' && hw < FORD_HW) || (fordAll && cls !== 'kings')) {
      fords.push({ x: b.x, z: b.z, hw, yaw: b.yaw, roadHw: COUNTY_ROAD_HW[cls] });
      forDisc(G, b.x, b.z, hw + 1.6, (i, d) => {
        const v = Math.round((1 - smooth01(hw + 0.6, hw + 1.6, d)) * 255);
        if (v > flow[i * 4 + 2]) flow[i * 4 + 2] = v;
      });
      continue;
    }
    // The water's length along the road (the atlas ran its deck BANK past
    // each edge), the ramps past each bank, and the deck's profile from the
    // composite land along the bridge's line.
    const spec = b.stone ? BRIDGE.stone : BRIDGE.timber;
    const waterLen = Math.max(2 * Math.max(hw, RIVER_MIN_HW), b.span - 2 * ATLAS_BANK);
    const length = waterLen + 2 * spec.ramp;
    const dx = Math.sin(b.yaw);
    const dz = Math.cos(b.yaw);
    const along = (a: number) => composite(b.x + dx * a, b.z + dz * a);
    const prof = deckProfile(along, length, waterLen, spec.rise, spec.camber);
    bridges.push({
      ...b,
      cls,
      span: length,
      length,
      width: 2 * COUNTY_ROAD_HW[cls] + 2 * spec.edge,
      deck: prof.crown,
      profile: prof.profile,
      ground: prof.ground,
      water: composite(b.x, b.z),
      waterLen,
    });
  }
  lap('rivers+bridges');

  const total = Math.round(now() - t0);
  ms.total = total;
  return {
    core,
    ext,
    grid: G,
    cover,
    routes,
    norm,
    aux,
    flow,
    mesh: { xs, zs, heights },
    composite,
    bridges,
    fords,
    neighbours,
    ms,
    stats: { texel, W: G.W, H: G.H, vx, vz, tris: (vx - 1) * (vz - 1) * 2, dense },
  };
}
