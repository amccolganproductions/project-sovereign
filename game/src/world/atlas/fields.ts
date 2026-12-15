import { Constants, RawTexture, Scene, Texture } from '@babylonjs/core';
import type { TerrainRegion } from '../Heightfield';

/**
 * The atlas's CPU fields — the shared plumbing under coast, landcover, the
 * political paint, the terrain material and the sea.
 *
 * A FieldGrid is a raster over a world rectangle. Texel (i, j) stands AT
 * world (x0 + i*texel, z0 + j*texel) — its centre — so a grid built with
 * `x0 = z0 = 0, texel = 1` over the overworld sits exactly on the
 * heightfield's own samples (Heightfield.at(col, row) is world (col, row)),
 * and a field baked from the heightfield needs no resampling. A county-scale
 * reuse passes its county rectangle and a finer texel (gridOver).
 *
 * The shader reads a grid with `uv = (xz - origin) * invSpan`, where the
 * origin is half a texel before the first centre (gridRect).
 */
export interface FieldGrid {
  /** World position of texel (0, 0)'s centre. */
  x0: number;
  z0: number;
  /** World units per texel. */
  texel: number;
  W: number;
  H: number;
}

/** A grid of `texel`-sized cells whose centres cover `region`, W rounded up
 *  to a multiple of 64 (256-byte RGBA rows: every backend's upload path is
 *  happy with that). */
export function gridOver(region: TerrainRegion, texel: number): FieldGrid {
  const W = Math.max(64, Math.ceil((region.maxX - region.minX) / texel / 64) * 64);
  const H = Math.max(1, Math.ceil((region.maxZ - region.minZ) / texel));
  return { x0: region.minX, z0: region.minZ, texel, W, H };
}

/** The shader's `(origin.x, origin.z, 1/spanX, 1/spanZ)` for a grid. */
export function gridRect(g: FieldGrid): [number, number, number, number] {
  return [g.x0 - g.texel / 2, g.z0 - g.texel / 2, 1 / (g.W * g.texel), 1 / (g.H * g.texel)];
}

/** FNV-1a over a string — the atlas's stable per-world seed. */
export function hashString(s: string, h = 2166136261): number {
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619) >>> 0;
  return h >>> 0;
}

/** Integer lattice hash to 0..1. */
export function ihash(x: number, y: number, seed: number): number {
  let h = Math.imul(x | 0, 374761393) ^ Math.imul(y | 0, 668265263) ^ Math.imul(seed | 0, 2246822519);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}

/** Smooth 2D value noise, 0..1, one lattice cell per unit. */
export function vnoise(x: number, y: number, seed: number): number {
  const x0 = Math.floor(x);
  const y0 = Math.floor(y);
  let fx = x - x0;
  let fy = y - y0;
  fx = fx * fx * (3 - 2 * fx);
  fy = fy * fy * (3 - 2 * fy);
  const a = ihash(x0, y0, seed);
  const b = ihash(x0 + 1, y0, seed);
  const c = ihash(x0, y0 + 1, seed);
  const d = ihash(x0 + 1, y0 + 1, seed);
  return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy;
}

/** Two-octave value noise, 0..1. */
export function fbm2(x: number, y: number, seed: number): number {
  return vnoise(x, y, seed) * 0.66 + vnoise(x * 2.03 + 17.1, y * 2.03 - 9.4, seed + 1) * 0.34;
}

export const smooth01 = (a: number, b: number, x: number): number => {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return t * t * (3 - 2 * t);
};

// ---------------------------------------------------------------------------
// Distance transforms
// ---------------------------------------------------------------------------

const EDT_INF = 1e20;

/** Felzenszwalb-Huttenlocher 1D squared distance transform of f (length n). */
function edt1d(f: Float64Array, n: number, d: Float64Array, v: Int32Array, z: Float64Array): void {
  let k = 0;
  v[0] = 0;
  z[0] = -EDT_INF;
  z[1] = EDT_INF;
  for (let q = 1; q < n; q++) {
    const fq = f[q] + q * q;
    let vk = v[k];
    let s = (fq - (f[vk] + vk * vk)) / (2 * q - 2 * vk);
    while (s <= z[k]) {
      k--;
      vk = v[k];
      s = (fq - (f[vk] + vk * vk)) / (2 * q - 2 * vk);
    }
    k++;
    v[k] = q;
    z[k] = s;
    z[k + 1] = EDT_INF;
  }
  k = 0;
  for (let q = 0; q < n; q++) {
    while (z[k + 1] < q) k++;
    const dq = q - v[k];
    d[q] = dq * dq + f[v[k]];
  }
}

/**
 * Exact Euclidean distance (in texels) from every texel to the nearest texel
 * where `mask[i] === site`. Two separable passes (columns, then rows).
 */
export function edt(mask: Uint8Array, W: number, H: number, site: number): Float32Array {
  const n = Math.max(W, H);
  const f = new Float64Array(n);
  const d = new Float64Array(n);
  const v = new Int32Array(n);
  const z = new Float64Array(n + 1);
  const g = new Float64Array(W * H);
  for (let x = 0; x < W; x++) {
    for (let y = 0; y < H; y++) f[y] = mask[y * W + x] === site ? 0 : EDT_INF;
    edt1d(f, H, d, v, z);
    for (let y = 0; y < H; y++) g[y * W + x] = d[y];
  }
  const out = new Float32Array(W * H);
  for (let y = 0; y < H; y++) {
    const row = y * W;
    for (let x = 0; x < W; x++) f[x] = g[row + x];
    edt1d(f, W, d, v, z);
    for (let x = 0; x < W; x++) out[row + x] = Math.sqrt(d[x]);
  }
  return out;
}

/** In-place separable box blur, radius r texels, `passes` times (3 passes
 *  approximate a gaussian). Edges clamp. */
export function boxBlur(a: Float32Array, W: number, H: number, r: number, passes: number): void {
  const tmp = new Float32Array(Math.max(W, H));
  const inv = 1 / (2 * r + 1);
  for (let p = 0; p < passes; p++) {
    for (let y = 0; y < H; y++) {
      const row = y * W;
      let acc = 0;
      for (let k = -r; k <= r; k++) acc += a[row + Math.min(W - 1, Math.max(0, k))];
      for (let x = 0; x < W; x++) {
        tmp[x] = acc * inv;
        acc += a[row + Math.min(W - 1, x + r + 1)] - a[row + Math.max(0, x - r)];
      }
      a.set(tmp.subarray(0, W), row);
    }
    for (let x = 0; x < W; x++) {
      let acc = 0;
      for (let k = -r; k <= r; k++) acc += a[Math.min(H - 1, Math.max(0, k)) * W + x];
      for (let y = 0; y < H; y++) {
        tmp[y] = acc * inv;
        acc += a[Math.min(H - 1, y + r + 1) * W + x] - a[Math.max(0, y - r) * W + x];
      }
      for (let y = 0; y < H; y++) a[y * W + x] = tmp[y];
    }
  }
}

// ---------------------------------------------------------------------------
// Rasterising
// ---------------------------------------------------------------------------

/**
 * Fill a polygon ring (even-odd, sampled at texel centres) into `target`
 * with `value`. The ring is in world coordinates; `g` places the grid.
 */
export function fillRing(
  target: Uint16Array | Uint8Array | Int32Array,
  g: FieldGrid,
  ring: [number, number][],
  value: number,
): void {
  const n = ring.length;
  if (n < 3) return;
  let minZ = Infinity;
  let maxZ = -Infinity;
  for (const [, z] of ring) {
    if (z < minZ) minZ = z;
    if (z > maxZ) maxZ = z;
  }
  const r0 = Math.max(0, Math.ceil((minZ - g.z0) / g.texel));
  const r1 = Math.min(g.H - 1, Math.floor((maxZ - g.z0) / g.texel));
  const xs: number[] = [];
  for (let r = r0; r <= r1; r++) {
    const pz = g.z0 + r * g.texel;
    xs.length = 0;
    for (let i = 0, j = n - 1; i < n; j = i++) {
      const zi = ring[i][1];
      const zj = ring[j][1];
      if (zi > pz !== zj > pz) {
        xs.push(ring[i][0] + ((pz - zi) * (ring[j][0] - ring[i][0])) / (zj - zi));
      }
    }
    xs.sort((a, b) => a - b);
    const row = r * g.W;
    for (let k = 0; k + 1 < xs.length; k += 2) {
      const c0 = Math.max(0, Math.ceil((xs[k] - g.x0) / g.texel));
      const c1 = Math.min(g.W - 1, Math.floor((xs[k + 1] - g.x0) / g.texel));
      for (let c = c0; c <= c1; c++) target[row + c] = value;
    }
  }
}

/**
 * Visit every texel within `reach` of the segment a-b with its distance to
 * the segment (world units).
 */
export function forSegment(
  g: FieldGrid,
  ax: number,
  az: number,
  bx: number,
  bz: number,
  reach: number,
  visit: (i: number, d: number) => void,
): void {
  const dx = bx - ax;
  const dz = bz - az;
  const len2 = dx * dx + dz * dz;
  const t = g.texel;
  const c0 = Math.max(0, Math.floor((Math.min(ax, bx) - reach - g.x0) / t));
  const c1 = Math.min(g.W - 1, Math.ceil((Math.max(ax, bx) + reach - g.x0) / t));
  const r0 = Math.max(0, Math.floor((Math.min(az, bz) - reach - g.z0) / t));
  const r1 = Math.min(g.H - 1, Math.ceil((Math.max(az, bz) + reach - g.z0) / t));
  for (let r = r0; r <= r1; r++) {
    const pz = g.z0 + r * t;
    const row = r * g.W;
    for (let c = c0; c <= c1; c++) {
      const px = g.x0 + c * t;
      let s = len2 > 1e-12 ? ((px - ax) * dx + (pz - az) * dz) / len2 : 0;
      s = s < 0 ? 0 : s > 1 ? 1 : s;
      const d = Math.hypot(px - (ax + dx * s), pz - (az + dz * s));
      if (d <= reach) visit(row + c, d);
    }
  }
}

/** Visit every texel within `reach` of a point with its distance. */
export function forDisc(
  g: FieldGrid,
  x: number,
  z: number,
  reach: number,
  visit: (i: number, d: number, px: number, pz: number) => void,
): void {
  const t = g.texel;
  const c0 = Math.max(0, Math.floor((x - reach - g.x0) / t));
  const c1 = Math.min(g.W - 1, Math.ceil((x + reach - g.x0) / t));
  const r0 = Math.max(0, Math.floor((z - reach - g.z0) / t));
  const r1 = Math.min(g.H - 1, Math.ceil((z + reach - g.z0) / t));
  for (let r = r0; r <= r1; r++) {
    const pz = g.z0 + r * t;
    const row = r * g.W;
    for (let c = c0; c <= c1; c++) {
      const px = g.x0 + c * t;
      const d = Math.hypot(px - x, pz - z);
      if (d <= reach) visit(row + c, d, px, pz);
    }
  }
}

/** Bilinear read of a float field on a grid at world (x, z). */
export function sampleField(a: Float32Array | Uint8Array, g: FieldGrid, x: number, z: number, stride = 1, channel = 0): number {
  const fx = Math.min(g.W - 1.001, Math.max(0, (x - g.x0) / g.texel));
  const fz = Math.min(g.H - 1.001, Math.max(0, (z - g.z0) / g.texel));
  const c = Math.floor(fx);
  const r = Math.floor(fz);
  const tx = fx - c;
  const tz = fz - r;
  const at = (cc: number, rr: number) => a[(rr * g.W + cc) * stride + channel];
  return (at(c, r) * (1 - tx) + at(c + 1, r) * tx) * (1 - tz) + (at(c, r + 1) * (1 - tx) + at(c + 1, r + 1) * tx) * tz;
}

// ---------------------------------------------------------------------------
// GPU upload
// ---------------------------------------------------------------------------

/**
 * VRAM pressure (llama and the painter share the card) can zero a resident
 * texture's upper mip levels — see render/textureHeal.ts. A raw texture heals
 * by re-uploading its bytes, fast while the scene settles (the likeliest
 * moment for the zeroing), then on a slow heartbeat. Every field is ALSO
 * encoded so a zeroed texel decodes as something harmless (plain grass, flat
 * ground, no border) for the frames in between.
 */
const EARLY_HEAL_FRAMES = new Set([10, 30, 90, 210, 450]);
export function selfHealUpload(scene: Scene, alive: () => boolean, reupload: () => void, every = 900): void {
  let frame = 0;
  const obs = scene.onBeforeRenderObservable.add(() => {
    if (!alive()) {
      scene.onBeforeRenderObservable.remove(obs);
      return;
    }
    ++frame;
    if (EARLY_HEAL_FRAMES.has(frame) || frame % every === 0) reupload();
  });
}

/** An RGBA8 field texture, trilinear with mips, clamped, self-healing. */
export function fieldTexture(scene: Scene, name: string, data: Uint8Array, g: FieldGrid, aniso = 4): RawTexture {
  const tex = RawTexture.CreateRGBATexture(data, g.W, g.H, scene, true, false, Texture.TRILINEAR_SAMPLINGMODE);
  tex.name = name;
  tex.wrapU = Texture.CLAMP_ADDRESSMODE;
  tex.wrapV = Texture.CLAMP_ADDRESSMODE;
  tex.anisotropicFilteringLevel = aniso;
  selfHealUpload(scene, () => !!tex.getInternalTexture(), () => tex.update(data));
  return tex;
}

/** A NEAREST, mip-less texture (an index or a palette): no mips, so nothing
 *  for VRAM pressure to zero; RG8 for a 16-bit index, RGBA8 otherwise. */
export function nearestTexture(scene: Scene, name: string, data: Uint8Array, W: number, H: number, rg: boolean): RawTexture {
  const tex = new RawTexture(
    data,
    W,
    H,
    rg ? Constants.TEXTUREFORMAT_RG : Constants.TEXTUREFORMAT_RGBA,
    scene,
    false,
    false,
    Texture.NEAREST_SAMPLINGMODE,
    Constants.TEXTURETYPE_UNSIGNED_BYTE,
  );
  tex.name = name;
  tex.wrapU = Texture.CLAMP_ADDRESSMODE;
  tex.wrapV = Texture.CLAMP_ADDRESSMODE;
  return tex;
}

/** Wall-clock milliseconds, for the bake log. */
export const now = (): number => (typeof performance !== 'undefined' ? performance.now() : Date.now());
