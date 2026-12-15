import type { BiomeTiles } from '../atlas/biomeTiles';
import { tileFbm as tf, tileHash as ih, tileNoise as tn, tileScatter as scatter } from '../atlas/biomeTiles';

/**
 * THE CLOSE TILES — the county map's second, CLOSE scale of ground texture
 * (the County Atlas epic, design B).
 *
 * The atlas's biome tiles (atlas/biomeTiles.ts) are painted for a repeat of
 * 9-16 map units: from the county map's closer camera a meadow tile is a
 * soft wash and a forest tile a decal of crowns. These are painted for a
 * repeat of 2-3 units — grass in tufts and clumps, leaf litter and moss,
 * heather, scree, rippled sand, shingle, reeds and pools, a metalled road's
 * gravel and a track's packed earth, STONY ground (short turf and heather
 * with flat stones and lichened boulders breaking through: what the map's
 * rock reads as where the land is flat and low — no gravel pit in a
 * meadow) (the fields' furrows are the material's own, turned to each
 * parcel's grain) — and
 * the county terrain material (countyTerrainMaterial.ts) blends them in OVER
 * the map-scale tiles as the camera comes close, as a modulation of the
 * map's own colour (each tile's ratio to its mean), so the county keeps the
 * atlas's palette and gains the grain.
 *
 * Tileable, deterministic, world-independent: painted once per session.
 * RGB albedo in the house grade's gamma space; A a 0..1 height for the
 * material's surface-gradient relief.
 */

export const DETAIL_LAYERS = [
  'grass',
  'forestFloor',
  'heath',
  'scree',
  'sand',
  'shingle',
  'marsh',
  'gravel',
  'earth',
  'stony',
] as const;
export type DetailLayer = (typeof DETAIL_LAYERS)[number];

/** Map units per repeat. */
export const DETAIL_WORLD: Record<DetailLayer, number> = {
  grass: 2.3,
  forestFloor: 2.7,
  heath: 2.5,
  scree: 2.9,
  sand: 3.1,
  shingle: 2.1,
  marsh: 2.9,
  gravel: 1.7,
  earth: 2.2,
  stony: 3.3,
};

/** Relief (map units) each tile's height stands for. */
export const DETAIL_BUMP: Record<DetailLayer, number> = {
  grass: 0.025,
  forestFloor: 0.03,
  heath: 0.035,
  scree: 0.06,
  sand: 0.015,
  shingle: 0.04,
  marsh: 0.025,
  gravel: 0.02,
  earth: 0.025,
  stony: 0.05,
};

export const DETAIL_TILES_VER = 1;
export const DETAIL_TILE_SIZE = 256;
const SIZE = DETAIL_TILE_SIZE;

type RGB = [number, number, number];
type Painter = (u: number, v: number, out: Float32Array) => void;

const sm = (a: number, b: number, x: number) => {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return t * t * (3 - 2 * t);
};
const mix3 = (a: RGB, b: RGB, t: number): RGB => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
const set = (out: Float32Array, c: RGB, k: number, h: number) => {
  out[0] = c[0] * k;
  out[1] = c[1] * k;
  out[2] = c[2] * k;
  out[3] = h;
};

const grass: Painter = (u, v, out) => {
  const n1 = tf(u, v, 6, 3, 401);
  const blades = tn(u, v, 160, 403);
  const blades2 = tn(u, v, 96, 405);
  let c: RGB = mix3([0.36, 0.45, 0.22], [0.46, 0.53, 0.27], sm(0.3, 0.7, n1));
  let k = 0.86 + 0.2 * blades * blades2 + 0.08 * blades;
  let h = 0.35 + 0.4 * blades * blades2;
  // tussocks: darker clumps with a lit crown
  const t = scatter(u, v, 18, 1, 0.55, 0.22, 0.42, 407);
  if (t) {
    c = mix3(c, [0.3, 0.4, 0.18], 0.45 * t.dome);
    k *= 0.9 + 0.25 * t.dome - 0.1 * t.dy;
    h = Math.max(h, 0.45 + 0.5 * t.dome);
  }
  // a few flowers
  const f = scatter(u, v, 40, 1, 0.12, 0.08, 0.14, 409);
  if (f && f.dome > 0.3) {
    c = (f.id & 3) === 0 ? [0.88, 0.86, 0.72] : (f.id & 3) === 1 ? [0.85, 0.74, 0.3] : c;
  }
  set(out, c, k, h);
};

const forestFloor: Painter = (u, v, out) => {
  const n1 = tf(u, v, 5, 3, 421);
  const n2 = tn(u, v, 120, 423);
  let c: RGB = mix3([0.24, 0.22, 0.13], [0.3, 0.3, 0.16], sm(0.3, 0.7, n1));
  // moss
  c = mix3(c, [0.24, 0.34, 0.14], sm(0.55, 0.75, tf(u, v, 9, 2, 425)) * 0.7);
  let k = 0.85 + 0.25 * n2;
  let h = 0.3 + 0.3 * n1;
  // leaf litter flecks and fallen twigs
  const l = scatter(u, v, 48, 2, 0.6, 0.15, 0.3, 427);
  if (l) {
    c = mix3(c, (l.id & 1) ? [0.42, 0.3, 0.16] : [0.36, 0.33, 0.17], 0.6 * l.dome);
    h += 0.15 * l.dome;
  }
  // a stone now and then
  const s = scatter(u, v, 12, 1, 0.25, 0.18, 0.3, 429);
  if (s) {
    c = mix3(c, [0.5, 0.48, 0.42], s.dome > 0.2 ? 0.85 : 0);
    k = 0.7 + 0.4 * s.dome - 0.15 * s.dy;
    h = Math.max(h, 0.5 + 0.5 * s.dome);
  }
  set(out, c, k, h);
};

const heath: Painter = (u, v, out) => {
  const n1 = tf(u, v, 6, 3, 441);
  const n3 = tn(u, v, 150, 443);
  let c: RGB = mix3([0.42, 0.33, 0.33], [0.46, 0.4, 0.28], sm(0.35, 0.65, n1));
  let k = 0.88 + 0.2 * n3;
  let h = 0.3 + 0.3 * n3;
  // heather cushions, purple to bronze
  const b = scatter(u, v, 22, 2, 0.75, 0.2, 0.36, 445);
  if (b) {
    const purple = ih(b.id, 3, 7) < 0.6;
    c = mix3(c, purple ? [0.5, 0.33, 0.42] : [0.42, 0.44, 0.24], 0.75 * b.dome);
    k = 0.75 + 0.35 * b.dome - 0.1 * b.dy;
    h = 0.35 + 0.6 * b.dome;
  }
  // gorse in flower
  const g = scatter(u, v, 34, 1, 0.18, 0.12, 0.2, 447);
  if (g && g.dome > 0.25) c = mix3(c, [0.8, 0.7, 0.24], 0.8);
  set(out, c, k, h);
};

const scree: Painter = (u, v, out) => {
  const n1 = tf(u, v, 5, 3, 461);
  let c: RGB = mix3([0.46, 0.43, 0.39], [0.56, 0.53, 0.48], n1);
  let k = 0.82;
  let h = 0.15;
  // angular stones: flat-faced by a stepped dome
  const s = scatter(u, v, 20, 2, 0.95, 0.25, 0.48, 463);
  if (s) {
    const face = Math.floor(s.dome * 3) / 3;
    const tone = ih(s.id, 5, 11);
    c = mix3([0.5, 0.47, 0.43], [0.66, 0.63, 0.57], tone);
    k = 0.72 + 0.32 * face - 0.12 * s.dy + 0.08 * s.dx;
    h = 0.3 + 0.7 * s.dome;
  }
  // lichen
  c = mix3(c, [0.55, 0.56, 0.4], sm(0.68, 0.8, tf(u, v, 11, 2, 465)) * 0.4);
  set(out, c, k, h);
};

const sand: Painter = (u, v, out) => {
  const w = tf(u, v, 4, 2, 481);
  const ripple = 0.5 + 0.5 * Math.sin((v + (w - 0.5) * 0.12) * Math.PI * 2 * 14);
  const speck = tn(u, v, 200, 483);
  const c = mix3([0.82, 0.75, 0.56], [0.74, 0.66, 0.49], sm(0.4, 0.75, tf(u, v, 5, 2, 485)) * 0.6);
  set(out, c, (0.94 + 0.08 * ripple) * (0.95 + 0.1 * speck), 0.3 + 0.5 * ripple);
};

const shingle: Painter = (u, v, out) => {
  let c: RGB = [0.5, 0.47, 0.42];
  let k = 0.7;
  let h = 0.1;
  const s = scatter(u, v, 26, 2, 0.98, 0.32, 0.5, 501);
  if (s) {
    const tone = ih(s.id, 9, 3);
    c = mix3(mix3([0.55, 0.52, 0.47], [0.7, 0.67, 0.6], tone), [0.62, 0.55, 0.45], ih(s.id, 2, 5) * 0.5);
    k = 0.72 + 0.38 * s.dome - 0.12 * s.dy;
    h = 0.2 + 0.8 * s.dome;
  }
  set(out, c, k, h);
};

const marsh: Painter = (u, v, out) => {
  const n1 = tf(u, v, 4, 3, 521);
  const n2 = tf(u, v, 12, 2, 523);
  let c: RGB = mix3([0.33, 0.4, 0.21], [0.43, 0.44, 0.24], sm(0.35, 0.65, n2));
  let k = 0.9 + 0.15 * tn(u, v, 140, 525);
  let h = 0.4 + 0.3 * n2;
  // reed tufts
  const r = scatter(u, v, 30, 2, 0.6, 0.12, 0.22, 527);
  if (r) {
    c = mix3(c, [0.55, 0.52, 0.3], 0.6 * r.dome);
    k = 0.8 + 0.35 * r.dome;
    h = 0.45 + 0.55 * r.dome;
  }
  // standing water
  const pool = sm(0.62, 0.66, n1);
  c = mix3(c, [0.18, 0.25, 0.27], pool);
  k = k + (0.9 - k) * pool;
  h = h * (1 - pool) + 0.05 * pool;
  set(out, c, k, h);
};

const gravel: Painter = (u, v, out) => {
  const n1 = tf(u, v, 6, 2, 561);
  let c: RGB = mix3([0.66, 0.62, 0.53], [0.74, 0.7, 0.6], n1);
  let k = 0.9 + 0.12 * tn(u, v, 200, 563);
  let h = 0.3;
  const s = scatter(u, v, 36, 2, 0.8, 0.22, 0.4, 565);
  if (s) {
    c = mix3(c, ih(s.id, 1, 1) < 0.5 ? [0.56, 0.53, 0.47] : [0.78, 0.74, 0.65], 0.7);
    k = 0.8 + 0.3 * s.dome;
    h = 0.35 + 0.5 * s.dome;
  }
  set(out, c, k, h);
};

const earth: Painter = (u, v, out) => {
  const n1 = tf(u, v, 5, 3, 581);
  const n3 = tn(u, v, 170, 583);
  let c: RGB = mix3([0.47, 0.39, 0.27], [0.55, 0.47, 0.33], n1);
  let k = 0.9 + 0.14 * n3;
  let h = 0.4 + 0.2 * n1;
  // dried-mud cracks and a few stones
  const crack = 1 - sm(0.0, 0.035, Math.abs(tf(u, v, 8, 2, 585) - 0.5));
  c = mix3(c, [0.36, 0.3, 0.21], crack * 0.45);
  h -= 0.2 * crack;
  const s = scatter(u, v, 22, 1, 0.3, 0.12, 0.22, 587);
  if (s) {
    c = mix3(c, [0.6, 0.57, 0.5], 0.8 * (s.dome > 0.2 ? 1 : 0));
    k = 0.8 + 0.3 * s.dome;
    h = Math.max(h, 0.5 + 0.5 * s.dome);
  }
  set(out, c, k, h);
};

const stony: Painter = (u, v, out) => {
  const n1 = tf(u, v, 5, 3, 601);
  const n2 = tf(u, v, 11, 2, 603);
  const blades = tn(u, v, 150, 605);
  // short turf going to heather and bare earth
  let c: RGB = mix3([0.4, 0.44, 0.25], [0.45, 0.41, 0.3], sm(0.35, 0.7, n1));
  c = mix3(c, [0.44, 0.36, 0.36], sm(0.6, 0.8, n2) * 0.5);
  let k = 0.86 + 0.18 * blades;
  let h = 0.3 + 0.25 * blades;
  // flat stones breaking through the turf
  const s = scatter(u, v, 14, 1, 0.55, 0.16, 0.34, 607);
  if (s && s.dome > 0.08) {
    const face = Math.floor(s.dome * 3) / 3;
    const tone = ih(s.id, 4, 13);
    c = mix3([0.52, 0.5, 0.45], [0.66, 0.64, 0.58], tone);
    // lichen on the stones
    c = mix3(c, [0.62, 0.62, 0.42], sm(0.62, 0.78, tf(u, v, 19, 2, 609)) * 0.5);
    k = 0.74 + 0.3 * face - 0.12 * s.dy + 0.06 * s.dx;
    h = 0.45 + 0.55 * s.dome;
  }
  // pebbles in the turf
  const p = scatter(u, v, 40, 1, 0.22, 0.1, 0.2, 611);
  if (p && p.dome > 0.2 && !(s && s.dome > 0.08)) {
    c = mix3(c, [0.52, 0.5, 0.45], 0.5);
    k = 0.82 + 0.18 * p.dome;
    h = Math.max(h, 0.4 + 0.3 * p.dome);
  }
  set(out, c, k, h);
};

const PAINTERS: Record<DetailLayer, Painter> = {
  grass,
  forestFloor,
  heath,
  scree,
  sand,
  shingle,
  marsh,
  gravel,
  earth,
  stony,
};

let cache: BiomeTiles | null = null;

export const hasDetailTiles = () => cache !== null;
export function hydrateDetailTiles(tiles: BiomeTiles): void {
  cache ??= tiles;
}

/** Pure CPU paint of the ten county close-detail tiles + mip chain (safe in a Web Worker). */
export function paintDetailTiles(): BiomeTiles {
  const S = SIZE;
  const L = DETAIL_LAYERS.length;
  const base = new Uint8Array(S * S * 4 * L);
  const px = new Float32Array(4);
  const mean: RGB[] = [];
  for (let l = 0; l < L; l++) {
    const paint = PAINTERS[DETAIL_LAYERS[l]];
    let mr = 0;
    let mg = 0;
    let mb = 0;
    for (let y = 0; y < S; y++) {
      const v = (y + 0.5) / S;
      for (let x = 0; x < S; x++) {
        paint((x + 0.5) / S, v, px);
        const o = ((l * S + y) * S + x) * 4;
        const r = Math.min(1, Math.max(0, px[0]));
        const g = Math.min(1, Math.max(0, px[1]));
        const b = Math.min(1, Math.max(0, px[2]));
        base[o] = Math.round(r * 255);
        base[o + 1] = Math.round(g * 255);
        base[o + 2] = Math.round(b * 255);
        base[o + 3] = Math.round(Math.min(1, Math.max(0, px[3])) * 255);
        mr += r;
        mg += g;
        mb += b;
      }
    }
    const k = 1 / (S * S);
    mean.push([mr * k, mg * k, mb * k]);
  }
  const mips = [base];
  let size = S;
  while (size > 1) {
    const src = mips[mips.length - 1];
    const half = size >> 1;
    const dst = new Uint8Array(half * half * 4 * L);
    for (let l = 0; l < L; l++) {
      for (let y = 0; y < half; y++) {
        for (let x = 0; x < half; x++) {
          const o = ((l * half + y) * half + x) * 4;
          const s00 = ((l * size + y * 2) * size + x * 2) * 4;
          const s01 = s00 + 4;
          const s10 = s00 + size * 4;
          const s11 = s10 + 4;
          for (let c = 0; c < 4; c++) dst[o + c] = (src[s00 + c] + src[s01 + c] + src[s10 + c] + src[s11 + c] + 2) >> 2;
        }
      }
    }
    mips.push(dst);
    size = half;
  }
  return { size: S, layers: L, mips, mean };
}

/** The ten close tiles, painted once per session (the BiomeTiles shape, so
 *  terrainMaterial.ts's tileArrayTexture uploads them, mips and all). */
export function detailTiles(): BiomeTiles {
  return (cache ??= paintDetailTiles());
}
