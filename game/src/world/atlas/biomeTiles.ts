import type { Biome } from './landcover';

/** Tile-array layer order — mirrors landcover.ts BIOME_LAYERS without importing Babylon/DOM into workers. */
const BIOME_LAYERS: readonly Biome[] = ['meadow', 'forest', 'farmland', 'heath', 'scrub', 'rock', 'snow', 'sand', 'marsh'] as const;
export const BIOME_TILES_VER = 1;
export const BIOME_LAYER_COUNT = BIOME_LAYERS.length;

/**
 * THE BIOME TILES — nine small painted textures, one per landcover class,
 * painted procedurally at MAP scale and packed into one texture array.
 *
 * Why new painters. The settlement kit's yard tiles are painted at 3.1 m a
 * repeat; a map unit is hundreds of metres, so reused here they would moiré
 * into grey. These are painted for a repeat of 9-16 map units: a forest is a
 * canopy of crowns a few tenths of a unit across, farmland a patchwork of
 * fields a unit or two across with hedgerows between, heath a mottle of
 * heather and gorse, and so on — detail that reads as texture from afar and
 * as the thing itself close in.
 *
 * Every painter is TILEABLE (its noise wraps on the tile's lattice) and
 * deterministic. The bytes are world-independent, so they are painted once
 * per session and cached here.
 *
 * Texel = RGB albedo (authored in the gamma space the house grade expects —
 * render/palette.ts) and A = a 0..1 height the terrain material turns into a
 * small surface-gradient relief.
 */

/** Texels per tile side. */
export const TILE_SIZE = 256;

/** Map units per repeat, per biome (the tile's world size). */
export const TILE_WORLD: Record<Biome, number> = {
  meadow: 12,
  forest: 9,
  farmland: 12,
  heath: 11,
  scrub: 10,
  rock: 13,
  snow: 16,
  sand: 10,
  marsh: 12,
};

/** Relief (map units) a tile's height stands for, per biome. */
export const TILE_BUMP: Record<Biome, number> = {
  meadow: 0.02,
  forest: 0.09,
  farmland: 0.012,
  heath: 0.04,
  scrub: 0.05,
  rock: 0.12,
  snow: 0.05,
  sand: 0.02,
  marsh: 0.03,
};

type RGB = [number, number, number];
type Painter = (u: number, v: number, out: Float32Array) => void;

// --- tileable noise ----------------------------------------------------------

function ih(x: number, y: number, seed: number): number {
  let h = Math.imul(x | 0, 374761393) ^ Math.imul(y | 0, 668265263) ^ Math.imul(seed | 0, 2246822519);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}
const wrap = (a: number, p: number) => ((a % p) + p) % p;

/** Value noise on a lattice of `p` cells across the tile, wrapping. */
function tn(u: number, v: number, p: number, seed: number): number {
  const x = u * p;
  const y = v * p;
  const x0 = Math.floor(x);
  const y0 = Math.floor(y);
  let fx = x - x0;
  let fy = y - y0;
  fx = fx * fx * (3 - 2 * fx);
  fy = fy * fy * (3 - 2 * fy);
  const xa = wrap(x0, p);
  const ya = wrap(y0, p);
  const xb = (xa + 1) % p;
  const yb = (ya + 1) % p;
  const a = ih(xa, ya, seed);
  const b = ih(xb, ya, seed);
  const c = ih(xa, yb, seed);
  const d = ih(xb, yb, seed);
  return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy;
}

/** Tileable fbm, 0..1. */
function tf(u: number, v: number, p: number, octaves: number, seed: number): number {
  let sum = 0;
  let amp = 1;
  let norm = 0;
  for (let o = 0; o < octaves; o++) {
    sum += tn(u, v, p << o, seed + o * 31) * amp;
    norm += amp;
    amp *= 0.5;
  }
  return sum / norm;
}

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

/**
 * Round things scattered on a jittered grid of `g` cells across the tile
 * (crowns, bushes, gorse): the topmost at (u, v), or null. `per` things a
 * cell, each present with probability `p`, radius in cells `r0..r1`.
 */
interface Blob {
  dome: number;
  id: number;
  dx: number;
  dy: number;
}
function scatter(u: number, v: number, g: number, per: number, p: number, r0: number, r1: number, seed: number): Blob | null {
  const x = u * g;
  const y = v * g;
  const cx = Math.floor(x);
  const cy = Math.floor(y);
  let best: Blob | null = null;
  let bestTop = -1;
  for (let j = -1; j <= 1; j++) {
    for (let i = -1; i <= 1; i++) {
      const gx = cx + i;
      const gy = cy + j;
      const wx = wrap(gx, g);
      const wy = wrap(gy, g);
      for (let k = 0; k < per; k++) {
        const s = seed + k * 101;
        if (ih(wx, wy, s + 7) > p) continue;
        const px = gx + ih(wx, wy, s);
        const py = gy + ih(wx, wy, s + 1);
        const r = r0 + (r1 - r0) * ih(wx, wy, s + 2);
        const dx = (x - px) / r;
        const dy = (y - py) / r;
        const d2 = dx * dx + dy * dy;
        if (d2 >= 1) continue;
        const dome = Math.sqrt(1 - d2);
        const top = dome * 0.75 + ih(wx, wy, s + 3) * 0.25;
        if (top > bestTop) {
          bestTop = top;
          best = { dome, id: (wx * 7919 + wy * 104729 + k) >>> 0, dx, dy };
        }
      }
    }
  }
  return best;
}

// --- the painters ------------------------------------------------------------

const meadow: Painter = (u, v, out) => {
  const n1 = tf(u, v, 4, 3, 11);
  const n2 = tf(u, v, 16, 2, 23);
  const n3 = tn(u, v, 96, 37);
  let c = mix3([0.37, 0.45, 0.24], [0.5, 0.55, 0.31], sm(0.3, 0.72, n1));
  c = mix3(c, [0.59, 0.57, 0.35], sm(0.6, 0.82, n2) * 0.45);
  c = mix3(c, [0.32, 0.4, 0.21], sm(0.66, 0.85, 1 - n2) * 0.3);
  set(out, c, 0.93 + 0.14 * n3, 0.35 + 0.35 * n2 + 0.2 * n3);
};

const FOREST_TONES: RGB[] = [
  [0.21, 0.33, 0.15],
  [0.25, 0.37, 0.16],
  [0.31, 0.39, 0.17],
  [0.18, 0.3, 0.18],
  [0.33, 0.43, 0.19],
  [0.23, 0.34, 0.14],
];
const forest: Painter = (u, v, out) => {
  const patch = tf(u, v, 3, 2, 51);
  const b = scatter(u, v, 22, 2, 0.95, 0.42, 0.72, 57);
  if (!b) {
    const g = tn(u, v, 64, 59);
    set(out, [0.11, 0.17, 0.09], 0.85 + 0.3 * g, 0.04);
    return;
  }
  let c = FOREST_TONES[b.id % FOREST_TONES.length];
  // drifts of conifer and of olive through the wood
  c = mix3(c, [0.13, 0.24, 0.14], sm(0.6, 0.78, patch) * 0.55);
  c = mix3(c, [0.3, 0.37, 0.15], sm(0.62, 0.8, 1 - patch) * 0.35);
  // lit from above: the crown's top lighter, its rim into shadow
  const lit = 0.7 + 0.45 * b.dome - 0.1 * b.dy;
  set(out, c, lit, 0.25 + 0.75 * b.dome);
};

// Muted (phase-3 review: the first set read as a vivid quilt) — each crop
// sits close to the meadow's own greens and straws.
const CROPS: RGB[] = [
  [0.66, 0.6, 0.38], // wheat
  [0.64, 0.61, 0.43], // barley
  [0.45, 0.52, 0.28], // green crop
  [0.51, 0.56, 0.32], // young green
  [0.5, 0.43, 0.32], // ploughed
  [0.56, 0.52, 0.37], // fallow
  [0.42, 0.5, 0.27], // pasture
  [0.6, 0.55, 0.35], // stubble
];
/** Field boundaries across the tile: `n` cells with jittered edges. */
function edges(n: number, seed: number): number[] {
  const e = [0];
  for (let i = 1; i < n; i++) e.push((i + (ih(i, 0, seed) - 0.5) * 0.55) / n);
  e.push(1);
  return e;
}
const FX = edges(9, 71);
const FY = edges(8, 73);
const cellOf = (e: number[], t: number): number => {
  let i = 0;
  while (i < e.length - 2 && t >= e[i + 1]) i++;
  return i;
};
const farmland: Painter = (u, v, out) => {
  const cx = cellOf(FX, u);
  const cy = cellOf(FY, v);
  const x0 = FX[cx];
  const x1 = FX[cx + 1];
  const y0 = FY[cy];
  const y1 = FY[cy + 1];
  // each cell split once, along or across, at a hashed fraction
  const split = ih(cx, cy, 77);
  const f = 0.35 + 0.3 * ih(cx, cy, 79);
  let half = 0;
  let dEdge = Math.min(u - x0, x1 - u, v - y0, y1 - v);
  let along = x1 - x0 > y1 - y0 ? 0 : 1;
  if (split < 0.4) {
    const sx = x0 + (x1 - x0) * f;
    half = u < sx ? 0 : 1;
    dEdge = Math.min(dEdge, Math.abs(u - sx));
    along = 1;
  } else if (split < 0.8) {
    const sy = y0 + (y1 - y0) * f;
    half = v < sy ? 0 : 1;
    dEdge = Math.min(dEdge, Math.abs(v - sy));
    along = 0;
  }
  const id = ih(cx * 2 + half, cy, 83);
  let c = CROPS[Math.floor(id * CROPS.length)];
  const g = tn(u, v, 40, 87);
  const grain = tn(u, v, 128, 89);
  // furrows run along the field
  const coord = along === 0 ? v : u;
  const furrow = 0.5 + 0.5 * Math.sin(coord * Math.PI * 2 * 90 + id * 40);
  let k = (0.92 + 0.1 * g) * (0.96 + 0.08 * furrow) * (0.97 + 0.06 * grain);
  // a woodlot or a rough pasture now and then
  if (id > 0.93) c = [0.2, 0.32, 0.13];
  // hedgerows: dark, ragged, with trees along them
  const px = dEdge * TILE_SIZE;
  const gap = tn(u, v, 48, 91);
  const hedge = (1 - sm(0.7, 2.1, px)) * sm(0.28, 0.4, gap);
  const tree = scatter(u, v, 36, 1, 0.5, 0.3, 0.5, 93);
  // The height is the FIELD's own level (terrainMaterial's height blend): at
  // a ring's edge whole fields give way to the meadow, one by one.
  let h = 0.22 + 0.6 * ih(cx * 2 + half, cy, 97) + 0.03 * furrow;
  let col = c;
  if (hedge > 0) {
    col = mix3(c, [0.2, 0.29, 0.12], hedge);
    h += 0.06 * hedge;
    k = mix(k, 0.9 + 0.2 * g, hedge);
  }
  if (tree && px < 5) {
    const t = tree.dome * (1 - sm(3, 5, px));
    col = mix3(col, [0.18, 0.29, 0.12], t);
    k = mix(k, 0.7 + 0.45 * tree.dome, t);
    h += 0.04 * t;
  }
  set(out, col, k, h);
};
function mix(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

const heath: Painter = (u, v, out) => {
  const n1 = tf(u, v, 5, 3, 101);
  const n2 = tf(u, v, 20, 2, 103);
  const n3 = tn(u, v, 110, 105);
  let c = mix3([0.47, 0.36, 0.37], [0.5, 0.42, 0.3], sm(0.35, 0.65, n1));
  c = mix3(c, [0.41, 0.47, 0.27], sm(0.6, 0.8, n2) * 0.6);
  let h = 0.3 + 0.4 * n2;
  const g = scatter(u, v, 30, 1, 0.35, 0.25, 0.4, 107);
  if (g) {
    c = mix3(c, [0.62, 0.57, 0.24], g.dome * 0.85);
    h = Math.max(h, 0.4 + 0.5 * g.dome);
  }
  set(out, c, 0.92 + 0.16 * n3, h);
};

const scrub: Painter = (u, v, out) => {
  const n1 = tf(u, v, 4, 3, 121);
  const n3 = tn(u, v, 120, 123);
  let c = mix3([0.63, 0.58, 0.37], [0.55, 0.53, 0.32], sm(0.35, 0.65, n1));
  let k = 0.93 + 0.14 * n3;
  let h = 0.2 + 0.2 * n1;
  const b = scatter(u, v, 26, 2, 0.6, 0.3, 0.46, 127);
  if (b) {
    c = mix3([0.28, 0.34, 0.17], [0.35, 0.39, 0.2], ih(b.id, 1, 3));
    k = 0.7 + 0.45 * b.dome - 0.08 * b.dy;
    h = 0.3 + 0.7 * b.dome;
  }
  set(out, c, k, h);
};

const rock: Painter = (u, v, out) => {
  const n = tf(u, v, 6, 4, 141);
  const facets = tf(u, v, 12, 2, 143);
  const lichen = tf(u, v, 5, 2, 145);
  const n3 = tn(u, v, 128, 147);
  const crack = (1 - sm(0.0, 0.045, Math.abs(n - 0.5))) * sm(0.38, 0.62, tf(u, v, 9, 2, 149));
  let c = mix3([0.53, 0.49, 0.44], [0.66, 0.62, 0.56], facets);
  c = mix3(c, [0.48, 0.5, 0.38], sm(0.66, 0.8, lichen) * 0.35);
  c = mix3(c, [0.34, 0.31, 0.28], crack * 0.55);
  set(out, c, 0.94 + 0.12 * n3, Math.max(0, 0.5 * facets + 0.4 * n - 0.3 * crack));
};

const snow: Painter = (u, v, out) => {
  const n1 = tf(u, v, 4, 3, 161);
  const n2 = tf(u, v, 14, 2, 163);
  const n3 = tn(u, v, 128, 165);
  let c = mix3([0.95, 0.96, 0.97], [0.77, 0.82, 0.9], sm(0.45, 0.75, n1) * 0.65);
  c = mix3(c, [0.6, 0.58, 0.56], sm(0.74, 0.84, n2) * 0.4);
  set(out, c, 0.98 + 0.04 * n3, 0.3 + 0.5 * n1);
};

const sand: Painter = (u, v, out) => {
  const n1 = tf(u, v, 4, 2, 181);
  const warpN = tf(u, v, 6, 2, 183);
  const n3 = tn(u, v, 128, 185);
  const ripple = 0.5 + 0.5 * Math.sin((v + (warpN - 0.5) * 0.06) * Math.PI * 2 * 34);
  const c = mix3([0.84, 0.76, 0.56], [0.72, 0.64, 0.47], sm(0.4, 0.75, n1) * 0.7);
  set(out, c, (0.96 + 0.07 * ripple) * (0.97 + 0.06 * n3), 0.3 * ripple + 0.4 * n1);
};

const marsh: Painter = (u, v, out) => {
  const n1 = tf(u, v, 5, 3, 201);
  const n2 = tf(u, v, 18, 2, 203);
  const n3 = tn(u, v, 120, 205);
  let c = mix3([0.38, 0.44, 0.25], [0.46, 0.46, 0.27], sm(0.35, 0.65, n2));
  c = mix3(c, [0.3, 0.36, 0.19], sm(0.55, 0.8, n3) * 0.5);
  const pool = sm(0.6, 0.64, n1);
  c = mix3(c, [0.2, 0.28, 0.31], pool);
  set(out, c, 0.94 + 0.1 * n3, (0.4 + 0.3 * n2) * (1 - pool) + 0.05);
};

const PAINTERS: Record<Biome, Painter> = { meadow, forest, farmland, heath, scrub, rock, snow, sand, marsh };

// --- the array -----------------------------------------------------------------

export interface BiomeTiles {
  size: number;
  layers: number;
  /** Mip levels, 0 = full size; each holds every layer (layer-major). */
  mips: Uint8Array[];
  /** Mean colour of each layer (the fallback for a zeroed texel). */
  mean: RGB[];
}

let cache: BiomeTiles | null = null;

export const hasBiomeTiles = () => cache !== null;
export function hydrateBiomeTiles(tiles: BiomeTiles): void {
  cache ??= tiles;
}

/** Pure CPU paint of the nine biome tiles + mip chain (safe in a Web Worker). */
export function paintBiomeTiles(): BiomeTiles {
  const S = TILE_SIZE;
  const L = BIOME_LAYERS.length;
  const base = new Uint8Array(S * S * 4 * L);
  const px = new Float32Array(4);
  const mean: RGB[] = [];
  for (let l = 0; l < L; l++) {
    const paint = PAINTERS[BIOME_LAYERS[l]];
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
  // The mip chain on the CPU: WebGPU's mip generator only fills layer 0 of a
  // raw 2D array (thinWebGPUEngine._generateMipmaps passes faceIndex 0), so
  // the other layers' mips are uploaded by hand (terrainMaterial.ts).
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

/** The nine tiles, painted once per session. */
export function biomeTiles(): BiomeTiles {
  return (cache ??= paintBiomeTiles());
}

/** The tileable-noise kit, for other painted tile sets (the county map's
 *  close-scale detail tiles, world/county/detailTiles.ts). */
export { ih as tileHash, tn as tileNoise, tf as tileFbm, scatter as tileScatter };
export type { Blob as TileBlob };
