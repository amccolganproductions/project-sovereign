/**
 * CASTLE WINDOWS, THE PAINTING: pure CPU, no Babylon and no DOM, so the
 * unified texture paint worker (texPaint.worker.ts) can paint leaded glass,
 * stained glass and shutters off-thread. Upload and shader live in castleWindows.ts.
 */

export const GLASS_PAINT_VER = 1;

/** Metres of face per texture repeat: leaded (4 x 4 diamond quarries of
 *  12 x 16 cm), stained (a 12-quarry square round one medallion), shutter
 *  (six boards). */
export const GLASS_TILE = { leaded: [0.48, 0.64], stained: [0.6, 0.6], shutter: [0.72, 0.72] } as const;
export const GLASS_SIZES = { leaded: 512, stained: 512, shutter: 256 } as const;
export const GLASS_KEYS = ['leaded', 'stained', 'shutter'] as const;
export type GlassTex = (typeof GLASS_KEYS)[number];
export const GLASS_TOTAL_BYTES =
  (GLASS_SIZES.leaded ** 2 + GLASS_SIZES.stained ** 2 + GLASS_SIZES.shutter ** 2) * 4;

function hash2(x: number, y: number, seed: number): number {
  let h = Math.imul(x | 0, 374761393) ^ Math.imul(y | 0, 668265263) ^ Math.imul(seed | 0, 2246822519);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}
const mod = (a: number, n: number) => ((a % n) + n) % n;
const smooth = (t: number) => t * t * (3 - 2 * t);
const clamp01 = (x: number) => (x < 0 ? 0 : x > 1 ? 1 : x);
/** Value noise periodic on [0,1)² with px x py cells. */
function vnoise(u: number, v: number, px: number, py: number, seed: number): number {
  const x = u * px;
  const y = v * py;
  const x0 = Math.floor(x);
  const y0 = Math.floor(y);
  const fx = smooth(x - x0);
  const fy = smooth(y - y0);
  const a = hash2(mod(x0, px), mod(y0, py), seed);
  const b = hash2(mod(x0 + 1, px), mod(y0, py), seed);
  const c = hash2(mod(x0, px), mod(y0 + 1, py), seed);
  const d = hash2(mod(x0 + 1, px), mod(y0 + 1, py), seed);
  return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy;
}

type RGB = [number, number, number];

/** Paint a size² tile of 0..1 colours. u runs right, v runs UP (canvas row 0
 *  is v = 1: DynamicTexture uploads flipped). */
function paintRGB(size: number, fn: (u: number, v: number) => RGB): Uint8ClampedArray<ArrayBuffer> {
  const d = new Uint8ClampedArray(size * size * 4);
  for (let y = 0; y < size; y++) {
    const v = 1 - (y + 0.5) / size;
    for (let x = 0; x < size; x++) {
      const [r, g, b] = fn((x + 0.5) / size, v);
      const i = (y * size + x) * 4;
      d[i] = r * 255;
      d[i + 1] = g * 255;
      d[i + 2] = b * 255;
      d[i + 3] = 255;
    }
  }
  return d;
}

/**
 * LEADED GLASS — diamond quarries in lead cames. The colour is the glass by
 * TRANSMISSION (a pale, uneven green, each quarry its own: hand-blown glass
 * never matched), and the cames are pure black: the shader reads black as
 * lead (dark across a lit window, grey by day).
 */
export function paintLeaded(): Uint8ClampedArray<ArrayBuffer> {
  const [TU, TV] = GLASS_TILE.leaded;
  const qw = TU / 4;
  const qh = TV / 4;
  const grad = Math.hypot(1 / qw, 1 / qh);
  const came = 0.0045; // half-width, metres
  return paintRGB(512, (u, v) => {
    const a = (u * TU) / qw + (v * TV) / qh;
    const b = (u * TU) / qw - (v * TV) / qh;
    const d = Math.min(Math.abs(a - Math.round(a)), Math.abs(b - Math.round(b))) / grad;
    const fa = Math.floor(a);
    const fb = Math.floor(b);
    // Periodic quarry key: a tile's shift adds (4, 4) or (4, -4) to (a, b).
    const k1 = mod(fa + fb, 8);
    const k2 = mod(fa - fb, 8);
    const h = hash2(k1, k2, 71);
    const h2 = hash2(k1, k2, 72);
    const h3 = hash2(k1, k2, 73);
    const bright = 0.82 + h * 0.2;
    const ripple = (vnoise(u, v, 24, 32, 74) - 0.5) * 0.12;
    const tilt = (a - fa - 0.5) * (h3 - 0.5) * 0.16;
    const seed = hash2(Math.floor(u * 512), Math.floor(v * 512), 75) > 0.997 ? 0.1 : 0;
    const k = bright * (1 + ripple + tilt + seed);
    const lead = clamp01((came + 0.0008 - d) / 0.0016);
    const glass: RGB = [(0.7 + (h2 - 0.5) * 0.1) * k, 0.8 * k, (0.66 + (h3 - 0.5) * 0.12) * k];
    return [glass[0] * (1 - lead), glass[1] * (1 - lead), glass[2] * (1 - lead)];
  });
}

const SG = {
  blue: [0.1, 0.2, 0.62] as RGB,
  blue2: [0.14, 0.27, 0.72] as RGB,
  red: [0.68, 0.08, 0.07] as RGB,
  ruby: [0.52, 0.05, 0.1] as RGB,
  gold: [0.9, 0.68, 0.16] as RGB,
  green: [0.13, 0.46, 0.2] as RGB,
  white: [0.84, 0.82, 0.72] as RGB,
  purple: [0.4, 0.14, 0.46] as RGB,
};
function pickC(r: number, table: [RGB, number][]): RGB {
  const total = table.reduce((s, [, w]) => s + w, 0);
  let acc = 0;
  for (const [c, w] of table) {
    acc += w / total;
    if (r < acc) return c;
  }
  return table[table.length - 1][0];
}

/**
 * STAINED GLASS — a chapel's. Small quarries (5 cm) in a deep blue ground,
 * and at the tile's centre a medallion: a red field with a gold cross, in a
 * gold-and-white band. The shader centres the tile's u on each light, so a
 * lancet shows a column of medallions. Colours by transmission, cames black.
 */
export function paintStained(): Uint8ClampedArray<ArrayBuffer> {
  const [T] = GLASS_TILE.stained;
  const cell = T / 12;
  const R1 = 0.19;
  const R2 = 0.215;
  const lead = 0.0032;
  const outside: [RGB, number][] = [[SG.blue, 45], [SG.blue2, 20], [SG.red, 12], [SG.green, 8], [SG.purple, 8], [SG.gold, 7]];
  const inside: [RGB, number][] = [[SG.red, 50], [SG.ruby, 15], [SG.gold, 10], [SG.green, 10], [SG.blue, 10], [SG.white, 5]];
  return paintRGB(512, (u, v) => {
    const X = (u - 0.5) * T;
    const Y = (v - 0.5) * T;
    const r = Math.hypot(X, Y);
    const gx = X / cell;
    const gy = Y / cell;
    const dGrid = Math.min(Math.abs(gx - Math.round(gx)), Math.abs(gy - Math.round(gy))) * cell;
    const dCirc = Math.min(Math.abs(r - R1), Math.abs(r - R2));
    const inBand = r > R1 && r < R2;
    let dLead: number;
    let col: RGB;
    const cx = mod(Math.floor(gx), 12);
    const cy = mod(Math.floor(gy), 12);
    const h = hash2(cx, cy, 91);
    if (inBand) {
      const ang = Math.atan2(Y, X);
      const seg = Math.PI / 8;
      const k = Math.round(ang / seg);
      const dRad = Math.abs(ang - k * seg) * r;
      dLead = Math.min(dCirc, dRad);
      col = mod(k, 2) === 0 ? SG.gold : SG.white;
    } else {
      dLead = Math.min(dGrid, dCirc);
      if (r < R1) {
        const cross = (Math.abs(X) < 0.028 || Math.abs(Y) < 0.028) && r < 0.155;
        col = cross ? (h < 0.6 ? SG.gold : SG.white) : pickC(h, inside);
      } else {
        col = pickC(h, outside);
      }
    }
    // each quarry its own depth of colour, and a painted shading over it
    const tone = 0.86 + hash2(cx, cy, 92) * 0.24;
    const paint = 0.82 + vnoise(u, v, 10, 10, 93) * 0.26;
    const k = tone * paint;
    const leadAmt = clamp01((lead + 0.0008 - dLead) / 0.0016);
    return [col[0] * k * (1 - leadAmt), col[1] * k * (1 - leadAmt), col[2] * k * (1 - leadAmt)];
  });
}

/** SHUTTERS — six oak boards to a tile, a dark gap between each (black: the
 *  shader leaks a lit room's light through it), two iron straps with nails. */
export function paintShutter(): Uint8ClampedArray<ArrayBuffer> {
  const [T] = GLASS_TILE.shutter;
  const board = T / 6;
  return paintRGB(256, (u, v) => {
    const bu = u * 6;
    const bi = mod(Math.floor(bu), 6);
    const d = Math.abs(bu - Math.round(bu)) * board;
    const gap = clamp01((0.0028 - d) / 0.002);
    const tone = 0.82 + hash2(bi, 5, 101) * 0.3;
    const grain = (vnoise(u, v, 60, 6, 102) - 0.5) * 0.22 + (vnoise(u, v, 180, 12, 103) - 0.5) * 0.1;
    const k = tone * (1 + grain);
    let c: RGB = [0.34 * k, 0.265 * k, 0.19 * k];
    const strapD = Math.min(Math.abs(v - 0.2), Math.abs(v - 0.7)) * T;
    if (strapD < 0.024) {
      const nail = Math.hypot((bu - Math.floor(bu) - 0.5) * board, strapD) < 0.009;
      const s = nail ? 0.26 : 0.15 + (vnoise(u, v, 40, 40, 104) - 0.5) * 0.04;
      c = [s, s * 0.97, s * 0.94];
    }
    return [c[0] * (1 - gap), c[1] * (1 - gap), c[2] * (1 - gap)];
  });
}

export const GLASS_PAINTERS: Record<GlassTex, () => Uint8ClampedArray<ArrayBuffer>> = { leaded: paintLeaded, stained: paintStained, shutter: paintShutter };

export function paintAllGlass(): { buffer: ArrayBuffer } {
  const out = new Uint8ClampedArray(GLASS_TOTAL_BYTES);
  let off = 0;
  for (const k of GLASS_KEYS) { const px = GLASS_PAINTERS[k](); out.set(px, off); off += px.byteLength; }
  return { buffer: out.buffer };
}
export function unpackGlassBuffer(buf: ArrayBuffer): Record<GlassTex, Uint8ClampedArray<ArrayBuffer>> | null {
  if (buf.byteLength !== GLASS_TOTAL_BYTES) return null;
  const out = {} as Record<GlassTex, Uint8ClampedArray<ArrayBuffer>>;
  for (let i = 0, off = 0; i < GLASS_KEYS.length; i++) {
    const k = GLASS_KEYS[i], len = GLASS_SIZES[k] * GLASS_SIZES[k] * 4;
    out[k] = new Uint8ClampedArray(buf, off, len); off += len;
  }
  return out;
}
