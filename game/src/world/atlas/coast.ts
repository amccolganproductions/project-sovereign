import { Heightfield } from '../Heightfield';
import type { FieldGrid } from './fields';
import { boxBlur, edt, forDisc, forSegment, sampleField, smooth01 } from './fields';

/**
 * THE COAST, RESHAPED — a COPY of the heightfield whose shores are slopes.
 *
 * What was wrong. The terrain exporter (backend/db/export_terrain.py) sinks
 * everything outside the land mask to -4.5 while the land sits at +1..+10,
 * over a mask blurred by only 1.5 texels: every coast was a ~12-unit wall
 * a few units wide. A render grid of a few units a cell cut that wall into
 * the sawtooth fins and black triangles of the classic map, and a sea plane
 * at y = 0 met it at whatever height the grid happened to land.
 *
 * What this does. A two-pass (exact Euclidean) distance transform gives every
 * texel its signed distance to the shore — positive on land, negative at
 * sea — lightly blurred so the staircase of the texel mask becomes a smooth
 * shoreline. Then:
 *  - land eases DOWN into a beach ramp near the waterline (wider where the
 *    world has a Beach or Coastline, a steep drop where it has Cliffs);
 *  - the sea rises to a shallow shelf that falls away over a few units, so
 *    the land/sea crossing is a slope the sea plane cuts cleanly;
 *  - a relief exaggeration lifts the land (non-linearly: COAST_RELIEF).
 *
 * SIGN-PRESERVING. Every land texel stays >= LAND_EPS and every sea texel
 * <= -SEA_EPS, so nothing standing on land drowns and no sea rises. The one
 * deliberate exception is the PINS: a town, village, castle, inn or mine the
 * generator stood on a sea texel (a handful per world, the POI erosion is
 * only 1.5 units), and the road texels that cut the corner of a bay, are
 * made land — a place on the map never stands in the water, and a road never
 * vanishes under an opaque sea.
 *
 * The heightfield passed in is NEVER mutated: worldStore caches it for the
 * county and road tiers.
 *
 * Sea DEPTH for colouring comes from `shore`, not from the heights: the
 * exporter's sea floor is a flat -4.5 everywhere, so the heights say nothing
 * about depth past the shelf.
 */

/** Land relief exaggeration (1.0 = the exporter's heights). A flat 1.4 won
 *  on the look bench in phase 2 (atlas-p2-relief14 against atlas-p2-c): the
 *  ranges stood up as ranges and the rolling lowland read as rolling at the
 *  survey distances, where 1.0 left most of the land looking flat. Once the
 *  rivers had valleys (valleys.ts) that flat lift sank the river towns
 *  deeper and stood the mountains a little too tall, so it is NON-LINEAR:
 *  x`low` on the lowland, rising to x`high` over the exporter heights
 *  h0..h1 — the plains stay gently rolling, the ranges keep their drama
 *  (atlas-rivers bench). The coast ramp, the pins and the sea shelf are
 *  unaffected (the ramp blends into the lifted land).
 *  User playtest 2026-09-26: the hills and mountains still read too tall
 *  above the river valleys, so the high end now COMPRESSES (x0.9 over the
 *  peaks, about 30% lower than x1.32) while the lowland keeps a small lift.
 *  Still monotone over 0..h1+ (d/dh of h*m(h) stays positive), so floors
 *  and pads stay flat and descending floors keep descending. */
export const COAST_RELIEF = { low: 1.1, high: 0.9, h0: 8, h1: 24 };
export type Relief = typeof COAST_RELIEF;

/** The lifted height of an exporter height (monotone: a flat pad or a
 *  valley floor stays flat, a descending floor keeps descending). */
export const reliefLift = (h: number, r: Relief = COAST_RELIEF): number =>
  h * (r.low + (r.high - r.low) * smooth01(r.h0, r.h1, h));

/** Lowest height a land texel may take (world units). */
export const LAND_EPS = 0.12;
/** Shallowest a sea texel may be. */
const SEA_EPS = 0.06;
/** The exporter's sea floor. */
const SEA_FLOOR = -4.5;

export interface CoastPoint {
  x: number;
  z: number;
}

export interface CoastOptions {
  /** Land relief exaggeration (COAST_RELIEF). */
  relief?: Relief;
  /** Cliffs wilderness POIs: the drop stays steep near them. */
  cliffs?: CoastPoint[];
  /** Beach POIs: a wide, gentle beach. */
  beaches?: CoastPoint[];
  /** Coastline POIs: a moderately wide beach. */
  coastlines?: CoastPoint[];
  /** Places that must stand on land (markers): discs of radius r. */
  pins?: { x: number; z: number; r: number }[];
  /** Polylines that must run on land (roads). */
  pinPaths?: [number, number][][];
}

export interface Coast {
  /** The reshaped COPY. */
  hf: Heightfield;
  /** The grid every coast field sits on (the heightfield's own samples). */
  grid: FieldGrid;
  /** Signed distance to the shore, map units: + land, - sea. */
  shore: Float32Array;
  /** 1 = land (after pins), 0 = sea. */
  land: Uint8Array;
  /** 0..1: how much a Cliffs POI governs this stretch of coast. */
  cliff: Float32Array;
  /** 0..1: how much a Beach/Coastline POI does (never where a cliff does). */
  beach: Float32Array;
}

const PIN_ROAD_R = 0.9;

export function buildCoast(src: Heightfield, opts: CoastOptions = {}): Coast {
  const W = src.width;
  const H = src.height;
  const n = W * H;
  const grid: FieldGrid = { x0: 0, z0: 0, texel: 1, W, H };
  const orig = src.data;
  const relief = opts.relief ?? COAST_RELIEF;

  // --- the land mask, and the pins -------------------------------------
  const land = new Uint8Array(n);
  for (let i = 0; i < n; i++) land[i] = orig[i] > 0 ? 1 : 0;
  const pinned = new Uint8Array(n);
  const pin = (i: number) => {
    if (!land[i]) {
      land[i] = 1;
      pinned[i] = 1;
    }
  };
  for (const p of opts.pins ?? []) forDisc(grid, p.x, p.z, p.r, pin);
  for (const path of opts.pinPaths ?? []) {
    for (let k = 1; k < path.length; k++) {
      forSegment(grid, path[k - 1][0], path[k - 1][1], path[k][0], path[k][1], PIN_ROAD_R, pin);
    }
  }

  // --- signed distance to the shore ------------------------------------
  const toSea = edt(land, W, H, 0);
  const toLand = edt(land, W, H, 1);
  const shore = new Float32Array(n);
  for (let i = 0; i < n; i++) shore[i] = land[i] ? toSea[i] - 0.5 : -(toLand[i] - 0.5);
  // The texel mask is a staircase; a light blur rounds it into a shoreline
  // (a distance field is locally linear, so the blur keeps it one).
  boxBlur(shore, W, H, 1, 2);
  for (let i = 0; i < n; i++) {
    shore[i] = land[i] ? Math.max(shore[i], 0.05) : Math.min(shore[i], -0.05);
  }

  // --- what the world says about each stretch of coast ------------------
  const cliff = new Float32Array(n);
  const beach = new Float32Array(n);
  const influence = (pts: CoastPoint[] | undefined, into: Float32Array, r0: number, r1: number, k: number) => {
    for (const p of pts ?? []) {
      forDisc(grid, p.x, p.z, r1, (i, d) => {
        const v = k * (1 - smooth01(r0, r1, d));
        if (v > into[i]) into[i] = v;
      });
    }
  };
  influence(opts.cliffs, cliff, 12, 28, 1);
  influence(opts.beaches, beach, 14, 32, 1);
  influence(opts.coastlines, beach, 12, 26, 0.6);
  for (let i = 0; i < n; i++) beach[i] *= 1 - cliff[i];

  // --- the new heights -------------------------------------------------
  const out = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const sd = shore[i];
    const c = cliff[i];
    if (land[i]) {
      const h0 = pinned[i] ? 0.6 : orig[i];
      const hk = reliefLift(h0, relief);
      const b = beach[i];
      // A beach ramp from the waterline, blended into the land over `width`
      // units: gentle and wide at a Beach, a sheer drop at Cliffs.
      const width = (8 + (12 - 8) * b) * (1 - c) + 0.9 * c;
      const slope = (0.16 + (0.08 - 0.16) * b) * (1 - c) + 1.2 * c;
      const ramp = LAND_EPS + slope * sd;
      const blend = ramp + (hk - ramp) * smooth01(0, width, sd);
      // Low land stays low: the ramp may only ever LOWER the coast.
      out[i] = Math.max(LAND_EPS, Math.min(blend, Math.max(hk, LAND_EPS)));
    } else {
      // A shelf: shallow at the waterline, falling to the exporter's floor
      // within a few units (faster under cliffs).
      const x = -sd;
      const depth = Math.min(-SEA_FLOOR, x * (0.5 + 1.4 * c) + 0.07 * x * x);
      out[i] = -Math.max(SEA_EPS, depth);
    }
  }

  return { hf: new Heightfield(out, W, H), grid, shore, land, cliff, beach };
}

/**
 * Pack the coast into the RGBA8 field the terrain and the sea both read
 * (atlCoast / seaCoast):
 *   R, G  the lighting normal's x and z, baked from the reshaped heights at
 *         full resolution (a hillshade independent of the mesh's density),
 *         with the slopes scaled by `shadeRelief` for a bolder chart;
 *   B     the signed shore distance, +-128 units;
 *   A     the kingdom border's plain distance, 1 - d/REACH — filled in by
 *         the political paint (politicalPaint.ts `kingdomNear`), which has
 *         nowhere else to put a ninth channel. A ZEROED texel (VRAM
 *         pressure, textureHeal.ts) has RGB all zero, which a live texel
 *         never has (flat ground encodes 128, 128): the shaders read it as
 *         flat ground, open sea and no border.
 * R, G and B are square-root encoded around 0.5 (value = sign(u) * u^2, u =
 * 2e - 1) so the gentle slopes and the waterline get the precision.
 */
export function packCoastField(coast: Coast, shadeRelief: number, alpha: Uint8Array): Uint8Array {
  const { W, H } = coast.grid;
  const h = coast.hf;
  const out = new Uint8Array(W * H * 4);
  const enc = (v: number) => {
    const s = v < 0 ? -Math.sqrt(-v) : Math.sqrt(v);
    return Math.round((0.5 + 0.5 * Math.max(-1, Math.min(1, s))) * 255);
  };
  for (let r = 0; r < H; r++) {
    for (let c = 0; c < W; c++) {
      const i = r * W + c;
      const dx = (h.at(c + 1, r) - h.at(c - 1, r)) * shadeRelief;
      const dz = (h.at(c, r + 1) - h.at(c, r - 1)) * shadeRelief;
      const inv = 1 / Math.hypot(dx, 2, dz);
      const o = i * 4;
      out[o] = enc(-dx * inv);
      out[o + 1] = enc(-dz * inv);
      out[o + 2] = enc(Math.max(-128, Math.min(128, coast.shore[i])) / 128);
      out[o + 3] = alpha[i];
    }
  }
  return out;
}

/** The coast's fields on another grid — a county's rectangle at a finer
 *  texel (fields.gridOver) — read bilinearly from the coast's own. On the
 *  coast's own grid the arrays are returned as they are. */
export function coastOn(coast: Coast, g: FieldGrid): Pick<Coast, 'land' | 'shore' | 'cliff' | 'beach'> {
  if (g === coast.grid) return coast;
  const n = g.W * g.H;
  const land = new Uint8Array(n);
  const shore = new Float32Array(n);
  const cliff = new Float32Array(n);
  const beach = new Float32Array(n);
  for (let r = 0; r < g.H; r++) {
    const z = g.z0 + r * g.texel;
    for (let c = 0; c < g.W; c++) {
      const x = g.x0 + c * g.texel;
      const i = r * g.W + c;
      shore[i] = sampleField(coast.shore, coast.grid, x, z);
      land[i] = shore[i] > 0 ? 1 : 0;
      cliff[i] = sampleField(coast.cliff, coast.grid, x, z);
      beach[i] = sampleField(coast.beach, coast.grid, x, z);
    }
  }
  return { land, shore, cliff, beach };
}
