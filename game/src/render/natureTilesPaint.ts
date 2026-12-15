/**
 * NATURE TILES, THE PAINTING: pure CPU, no Babylon and no DOM, so the unified
 * texture paint worker (texPaint.worker.ts) can import it and the main thread's
 * fallback runs the very same code. The tile set, its layers and its uses: natureTiles.ts.
 */
import { paintCobble } from './settlementKitPaint';

export const NATURE_PAINT_VER = 1;
export const NATURE_LAYERS = ['grass', 'forest', 'heath', 'rock', 'scree', 'sand', 'shingle', 'earth', 'mud', 'noise', 'setts', 'flags'] as const;
/** The open country's ten: every scene that binds the tiles paints these. */
export const BASE_LAYERS = 10;
export type NatureLayer = (typeof NATURE_LAYERS)[number];
export const NL: Record<NatureLayer, number> = Object.fromEntries(NATURE_LAYERS.map((n, i) => [n, i])) as Record<NatureLayer, number>;

/** Metres per repeat each tile is painted for. */
export const NATURE_TILE_M: Record<NatureLayer, number> = {
  grass: 2.4,
  forest: 3.0,
  heath: 2.8,
  rock: 4.5,
  scree: 3.2,
  sand: 3.6,
  shingle: 2.2,
  earth: 2.6,
  mud: 3.0,
  noise: 64,
  setts: 2.2,
  flags: 2.0,
};

export const S = 512;
const MASK = S - 1;

// ---------------------------------------------------------------------------
// Fast periodic noise: lattices of power-of-two period, cached
// ---------------------------------------------------------------------------

function ihash(x: number, y: number, seed: number): number {
  let h = Math.imul(x | 0, 374761393) ^ Math.imul(y | 0, 668265263) ^ Math.imul(seed | 0, 2246822519);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}

const lattices = new Map<number, Float32Array>();
function lattice(p: number, seed: number): Float32Array {
  const key = p * 100003 + seed;
  let l = lattices.get(key);
  if (!l) {
    l = new Float32Array(p * p);
    for (let y = 0; y < p; y++) for (let x = 0; x < p; x++) l[y * p + x] = ihash(x, y, seed);
    lattices.set(key, l);
  }
  return l;
}

/** Periodic value noise on [0,1)², `p` cells across (a power of two). */
function vn(u: number, v: number, p: number, seed: number): number {
  const l = lattice(p, seed);
  const m = p - 1;
  const x = u * p;
  const y = v * p;
  const xi = Math.floor(x);
  const yi = Math.floor(y);
  let fx = x - xi;
  let fy = y - yi;
  fx = fx * fx * (3 - 2 * fx);
  fy = fy * fy * (3 - 2 * fy);
  const x0 = xi & m;
  const y0 = yi & m;
  const x1 = (xi + 1) & m;
  const y1 = (yi + 1) & m;
  const a = l[y0 * p + x0];
  const b = l[y0 * p + x1];
  const c = l[y1 * p + x0];
  const d = l[y1 * p + x1];
  return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy;
}

/** Periodic fbm, ~0..1. */
function fb(u: number, v: number, p: number, oct: number, seed: number): number {
  let s = 0;
  let a = 0.5;
  let n = 0;
  for (let o = 0; o < oct; o++) {
    s += vn(u, v, p, seed + o * 101) * a;
    n += a;
    a *= 0.5;
    p *= 2;
  }
  return s / n;
}

/** Anisotropic periodic noise: px cells across u, py along v (powers of two). */
function vn2(u: number, v: number, px: number, py: number, seed: number): number {
  // a px*py lattice: index by (x & (px-1)) + (y & (py-1)) * px
  const key = px * 7919 + py * 104729 + seed;
  let l = lattices.get(key);
  if (!l) {
    l = new Float32Array(px * py);
    for (let y = 0; y < py; y++) for (let x = 0; x < px; x++) l[y * px + x] = ihash(x, y, seed);
    lattices.set(key, l);
  }
  const x = u * px;
  const y = v * py;
  const xi = Math.floor(x);
  const yi = Math.floor(y);
  let fx = x - xi;
  let fy = y - yi;
  fx = fx * fx * (3 - 2 * fx);
  fy = fy * fy * (3 - 2 * fy);
  const mx = px - 1;
  const my = py - 1;
  const a = l[(yi & my) * px + (xi & mx)];
  const b = l[(yi & my) * px + ((xi + 1) & mx)];
  const c = l[((yi + 1) & my) * px + (xi & mx)];
  const d = l[((yi + 1) & my) * px + ((xi + 1) & mx)];
  return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy;
}

interface Blob {
  /** 1 at the centre, 0 at the rim (a dome, 1 - d²). */
  dome: number;
  /** Offset from the centre in radii (-1..1), for lit-from-above shading. */
  dx: number;
  dy: number;
  id: number;
  /** Normalised distance to the nearest OTHER feature edge (Worley F2-F1). */
  edge: number;
}

/**
 * A jittered scatter of round-ish blobs, `n` cells across (periodic).
 * `fill` is the chance a cell holds one; radii in cell units.
 */
function scatter(u: number, v: number, n: number, fill: number, rMin: number, rMax: number, seed: number, squash = 1, angle = 0): Blob | null {
  const x = u * n;
  const y = v * n;
  const cx = Math.floor(x);
  const cy = Math.floor(y);
  let best: Blob | null = null;
  let bestD = Infinity;
  const ca = Math.cos(angle);
  const sa = Math.sin(angle);
  for (let oy = -1; oy <= 1; oy++) {
    for (let ox = -1; ox <= 1; ox++) {
      const gx = cx + ox;
      const gy = cy + oy;
      const wx = ((gx % n) + n) % n;
      const wy = ((gy % n) + n) % n;
      if (ihash(wx, wy, seed) > fill) continue;
      const px = gx + 0.15 + 0.7 * ihash(wx, wy, seed + 1);
      const py = gy + 0.15 + 0.7 * ihash(wx, wy, seed + 2);
      const r = rMin + (rMax - rMin) * ihash(wx, wy, seed + 3);
      let dx = x - px;
      let dy = y - py;
      // orientation & squash (pebbles lie long, leaves point every way)
      const a2 = angle === 0 ? ihash(wx, wy, seed + 4) * Math.PI : angle;
      const c2 = angle === 0 ? Math.cos(a2) : ca;
      const s2 = angle === 0 ? Math.sin(a2) : sa;
      const rx = dx * c2 + dy * s2;
      const ry = (-dx * s2 + dy * c2) * squash;
      const d = Math.hypot(rx, ry) / r;
      if (d < 1 && d < bestD) {
        bestD = d;
        dx = rx / r;
        dy = ry / r;
        best = { dome: 1 - d * d, dx, dy, id: wx + wy * 977, edge: 1 - d };
      }
    }
  }
  return best;
}

/** Worley F1 and F2 (periodic), in cell units. */
function worley(u: number, v: number, n: number, seed: number): [number, number, number] {
  const x = u * n;
  const y = v * n;
  const cx = Math.floor(x);
  const cy = Math.floor(y);
  let f1 = 9;
  let f2 = 9;
  let id = 0;
  for (let oy = -1; oy <= 1; oy++) {
    for (let ox = -1; ox <= 1; ox++) {
      const gx = cx + ox;
      const gy = cy + oy;
      const wx = ((gx % n) + n) % n;
      const wy = ((gy % n) + n) % n;
      const px = gx + ihash(wx, wy, seed);
      const py = gy + ihash(wx, wy, seed + 7);
      const d = Math.hypot(x - px, y - py);
      if (d < f1) {
        f2 = f1;
        f1 = d;
        id = wx + wy * 911;
      } else if (d < f2) f2 = d;
    }
  }
  return [f1, f2, id];
}

const sm = (a: number, b: number, x: number) => {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return t * t * (3 - 2 * t);
};
const mix = (a: number, b: number, t: number) => a + (b - a) * t;

type Painter = (u: number, v: number, x: number, y: number, out: Float32Array) => void;

function put(out: Float32Array, r: number, g: number, b: number, h: number): void {
  out[0] = r;
  out[1] = g;
  out[2] = b;
  out[3] = h;
}

// ---------------------------------------------------------------------------
// The painters (u, v in 0..1; x, y the pixel)
// ---------------------------------------------------------------------------

const grass: Painter = (u, v, x, y, out) => {
  // blades lying every way, seen from above: two layers of thin strokes
  // (a scatter squashed to blades, each turned its own way), over a dark mat
  const clump = fb(u, v, 8, 3, 13);
  const dryN = fb(u, v, 16, 3, 14);
  const fine = ihash(x, y, 15);
  let blades = 0.15 * vn(u, v, 128, 11) + 0.12 * vn2(u, v, 256, 64, 12);
  for (const [n, seed] of [[40, 17], [72, 18]] as const) {
    const bl = scatter(u, v, n, 0.98, 0.5, 0.9, seed, 7);
    if (bl) blades = Math.max(blades, (0.55 + 0.45 * ihash(bl.id, 3, seed)) * Math.min(1, bl.dome * 3) * (0.75 + 0.25 * (bl.dx * 0.5 + 0.5)));
  }
  const b1 = blades;
  // green from shade to sunlit blade
  let r = mix(0.17, 0.33, blades);
  let g = mix(0.24, 0.43, blades);
  let b = mix(0.09, 0.17, blades);
  // darker tussock clumps
  const t = scatter(u, v, 16, 0.7, 0.25, 0.48, 16);
  let h = 0.3 + 0.45 * blades;
  if (t) {
    const k = 0.78 + 0.3 * t.dome - 0.12 * t.dy;
    r *= k;
    g *= k;
    b *= k;
    h = Math.max(h, 0.4 + 0.5 * t.dome * blades);
  }
  // dry straw blades
  const dry = sm(0.58, 0.8, dryN) * sm(0.55, 0.9, b1);
  r = mix(r, 0.56, dry * 0.6);
  g = mix(g, 0.5, dry * 0.6);
  b = mix(b, 0.28, dry * 0.6);
  // soil peeping through between blades
  const gap = (1 - blades) * sm(0.55, 0.85, clump) * 0.5;
  r = mix(r, 0.27, gap);
  g = mix(g, 0.22, gap);
  b = mix(b, 0.14, gap);
  h -= gap * 0.3;
  // clover and the odd flower
  const f = scatter(u, v, 48, 0.18, 0.1, 0.18, 17);
  if (f && f.dome > 0.25) {
    const kind = f.id % 5;
    if (kind === 0) put(out, 0.86, 0.84, 0.72, 0.8);
    else if (kind === 1) put(out, 0.82, 0.7, 0.24, 0.8);
    else put(out, r * 1.2, g * 1.25, b * 1.1, h + 0.1);
    return;
  }
  const k = 0.93 + 0.14 * fine;
  put(out, r * k, g * k, b * k, h);
};

const forest: Painter = (u, v, x, y, out) => {
  const n1 = fb(u, v, 4, 3, 21);
  const moss = sm(0.55, 0.72, fb(u, v, 8, 3, 22));
  let r = mix(0.24, 0.3, n1);
  let g = mix(0.19, 0.25, n1);
  let b = mix(0.11, 0.14, n1);
  let h = 0.25 + 0.2 * n1;
  // moss patches
  r = mix(r, 0.22, moss * 0.85);
  g = mix(g, 0.33, moss * 0.85);
  b = mix(b, 0.12, moss * 0.85);
  h += moss * 0.15;
  // two layers of fallen leaves, lying every way
  for (const [n, seed, fill] of [[40, 23, 0.85], [64, 24, 0.7]] as const) {
    const l = scatter(u, v, n, fill, 0.3, 0.55, seed, 2.2);
    if (l) {
      const tone = ihash(l.id, 1, seed);
      const lr = tone < 0.33 ? 0.5 : tone < 0.66 ? 0.42 : 0.34;
      const lg = tone < 0.33 ? 0.33 : tone < 0.66 ? 0.32 : 0.24;
      const lb = tone < 0.33 ? 0.15 : tone < 0.66 ? 0.14 : 0.12;
      const vein = 1 - 0.25 * sm(0.0, 0.08, 0.08 - Math.abs(l.dy));
      const k = (0.85 + 0.25 * l.dome) * vein;
      const cover = sm(0.0, 0.15, l.dome) * (1 - moss * 0.6);
      r = mix(r, lr * k, cover);
      g = mix(g, lg * k, cover);
      b = mix(b, lb * k, cover);
      h = Math.max(h, 0.35 + 0.2 * l.dome * cover);
    }
  }
  // twigs: thin dark lines
  const tw = scatter(u, v, 10, 0.5, 0.6, 1.0, 25, 14);
  if (tw && tw.dome > 0.2) {
    r = mix(r, 0.2, 0.7);
    g = mix(g, 0.15, 0.7);
    b = mix(b, 0.1, 0.7);
    h = Math.max(h, 0.55);
  }
  // a stone
  const s = scatter(u, v, 6, 0.3, 0.12, 0.22, 26);
  if (s) {
    const k = 0.75 + 0.35 * s.dome - 0.15 * s.dy;
    r = mix(r, 0.48 * k, sm(0, 0.1, s.dome));
    g = mix(g, 0.46 * k, sm(0, 0.1, s.dome));
    b = mix(b, 0.4 * k, sm(0, 0.1, s.dome));
    h = Math.max(h, 0.5 + 0.5 * s.dome);
  }
  const fine = 0.94 + 0.12 * ihash(x, y, 27);
  put(out, r * fine, g * fine, b * fine, h);
};

const heath: Painter = (u, v, x, y, out) => {
  const n1 = fb(u, v, 8, 3, 31);
  // peaty ground
  let r = 0.24;
  let g = 0.2;
  let b = 0.15;
  let h = 0.15;
  // dense heather cushions: purple, bronze, green
  const c = scatter(u, v, 24, 0.97, 0.45, 0.72, 32);
  if (c) {
    const tone = ihash(c.id, 3, 33);
    const twig = vn(u, v, 256, 34);
    let cr: number;
    let cg: number;
    let cb: number;
    if (tone < 0.2) {
      cr = 0.38;
      cg = 0.25;
      cb = 0.31; // purple bloom
    } else if (tone < 0.45) {
      cr = 0.32;
      cg = 0.3;
      cb = 0.18; // bronze
    } else {
      cr = 0.22;
      cg = 0.29;
      cb = 0.14; // green ling
    }
    const k = (0.72 + 0.4 * c.dome - 0.15 * c.dy) * (0.8 + 0.35 * twig);
    const cov = sm(0.0, 0.2, c.dome);
    r = mix(r, cr * k, cov);
    g = mix(g, cg * k, cov);
    b = mix(b, cb * k, cov);
    h = 0.3 + 0.6 * c.dome * (0.7 + 0.3 * twig);
  }
  // grey lichen and grass between
  const li = sm(0.66, 0.8, n1);
  r = mix(r, 0.52, li * 0.5);
  g = mix(g, 0.52, li * 0.5);
  b = mix(b, 0.44, li * 0.5);
  const fine = 0.93 + 0.14 * ihash(x, y, 35);
  put(out, r * fine, g * fine, b * fine, h);
};

const rock: Painter = (u, v, x, y, out) => {
  // a weathered stone surface: grain, cracks (Worley edges), lichen
  const n1 = fb(u, v, 4, 4, 41);
  const n2 = fb(u, v, 16, 3, 42);
  const [f1, f2] = worley(u, v, 4, 43);
  const crack = (1 - sm(0.0, 0.05, f2 - f1)) * 0.6 * sm(0.35, 0.6, fb(u, v, 8, 2, 48));
  const [g1, g2] = worley(u, v, 12, 44);
  const crack2 = (1 - sm(0.0, 0.04, g2 - g1)) * 0.5;
  const grain = ihash(x, y, 45);
  let t = 0.5 + (n1 - 0.5) * 0.5 + (n2 - 0.5) * 0.3;
  t += (grain - 0.5) * 0.08;
  let r = t * 1.0;
  let g = t * 0.98;
  let b = t * 0.93;
  let h = 0.55 + (n1 - 0.5) * 0.6 + (n2 - 0.5) * 0.2;
  // facets: each Worley cell its own tilt, lit from above
  const facet = (f1 * 0.8) % 1;
  h += (0.5 - facet) * 0.1;
  r *= 1 - 0.55 * crack - 0.3 * crack2;
  g *= 1 - 0.55 * crack - 0.3 * crack2;
  b *= 1 - 0.55 * crack - 0.3 * crack2;
  h -= 0.4 * crack + 0.2 * crack2;
  // lichen: pale yellow-grey and orange crusts
  const ln = fb(u, v, 32, 2, 46);
  const lich = sm(0.62, 0.7, ln) * (1 - crack);
  const orange = ihash(Math.floor(u * 32), Math.floor(v * 32), 47) < 0.2;
  r = mix(r, orange ? 0.72 : 0.68, lich * 0.6);
  g = mix(g, orange ? 0.5 : 0.68, lich * 0.6);
  b = mix(b, orange ? 0.2 : 0.52, lich * 0.6);
  put(out, r, g, b, Math.min(1, Math.max(0, h)));
};

const scree: Painter = (u, v, x, y, out) => {
  // angular broken stones, gaps dark, packed
  let r = 0.2;
  let g = 0.19;
  let b = 0.17;
  let h = 0.05;
  for (const [n, seed] of [[10, 51], [22, 52]] as const) {
    const [f1, f2, id] = worley(u, v, n, seed);
    const edge = f2 - f1;
    if (edge > 0.08) {
      const tone = ihash(id, 5, seed);
      const face = Math.floor(ihash(id, 9, seed) * 3) / 3;
      const k = (0.62 + 0.38 * tone) * (0.82 + 0.25 * face) * (0.9 + 0.2 * sm(0.08, 0.5, edge));
      const sr = 0.62 * k;
      const sg = 0.6 * k;
      const sb = 0.55 * k;
      const cov = sm(0.08, 0.14, edge);
      if (seed === 51 || cov > 0.5) {
        r = mix(r, sr, cov);
        g = mix(g, sg, cov);
        b = mix(b, sb, cov);
        h = Math.max(h, 0.3 + 0.6 * sm(0.08, 0.45, edge));
      }
    }
  }
  const li = sm(0.68, 0.78, fb(u, v, 16, 2, 53));
  r = mix(r, 0.6, li * 0.35);
  g = mix(g, 0.6, li * 0.35);
  b = mix(b, 0.45, li * 0.35);
  const fine = 0.94 + 0.12 * ihash(x, y, 54);
  put(out, r * fine, g * fine, b * fine, h);
};

const sand: Painter = (u, v, x, y, out) => {
  const w = fb(u, v, 4, 2, 61);
  const w2 = fb(u, v, 8, 2, 62);
  const ph = (v + (w - 0.5) * 0.18 + (w2 - 0.5) * 0.05) * 18 * Math.PI * 2;
  const ripple = 0.5 + 0.5 * Math.sin(ph);
  const sharp = Math.pow(ripple, 1.6);
  const n = fb(u, v, 16, 2, 63);
  const speck = ihash(x, y, 64);
  let r = mix(0.78, 0.7, n * 0.6);
  let g = mix(0.7, 0.62, n * 0.6);
  let b = mix(0.52, 0.45, n * 0.6);
  const k = (0.93 + 0.09 * sharp) * (0.95 + 0.1 * speck);
  r *= k;
  g *= k;
  b *= k;
  // dark grains and shell bits
  if (speck > 0.985) {
    r *= 0.6;
    g *= 0.6;
    b *= 0.6;
  } else if (speck < 0.006) {
    r = 0.92;
    g = 0.9;
    b = 0.84;
  }
  put(out, r, g, b, 0.3 + 0.4 * sharp);
};

const shingle: Painter = (u, v, x, y, out) => {
  let r = 0.27;
  let g = 0.26;
  let b = 0.24;
  let h = 0.05;
  for (const [n, seed, sq] of [[14, 71, 1.5], [26, 72, 1.3]] as const) {
    const p = scatter(u, v, n, 0.98, 0.42, 0.6, seed, sq);
    if (p) {
      const tone = ihash(p.id, 1, seed);
      const warm = ihash(p.id, 2, seed);
      const k = (0.55 + 0.45 * tone) * (0.78 + 0.35 * Math.sqrt(p.dome) - 0.18 * p.dy);
      const pr = mix(0.62, 0.7, warm) * k;
      const pg = mix(0.6, 0.62, warm) * k;
      const pb = mix(0.58, 0.52, warm) * k;
      const cov = sm(0.0, 0.18, p.dome);
      const hh = 0.25 + 0.7 * Math.sqrt(p.dome);
      if (hh * cov > h) {
        r = mix(r, pr, cov);
        g = mix(g, pg, cov);
        b = mix(b, pb, cov);
        h = Math.max(h, hh * cov);
      }
    }
  }
  const fine = 0.95 + 0.1 * ihash(x, y, 73);
  put(out, r * fine, g * fine, b * fine, h);
};

const earth: Painter = (u, v, x, y, out) => {
  const n1 = fb(u, v, 4, 3, 81);
  const n2 = fb(u, v, 16, 3, 82);
  let r = mix(0.42, 0.5, n1);
  let g = mix(0.34, 0.41, n1);
  let b = mix(0.23, 0.29, n1);
  let h = 0.35 + 0.25 * n2;
  // grit and small stones pressed in
  const s = scatter(u, v, 28, 0.55, 0.15, 0.35, 83);
  if (s) {
    const k = 0.8 + 0.35 * s.dome - 0.2 * s.dy;
    const tone = ihash(s.id, 4, 84);
    const cov = sm(0, 0.15, s.dome);
    r = mix(r, mix(0.5, 0.62, tone) * k, cov);
    g = mix(g, mix(0.47, 0.58, tone) * k, cov);
    b = mix(b, mix(0.4, 0.5, tone) * k, cov);
    h = Math.max(h, 0.45 + 0.4 * s.dome);
  }
  // dried hoof- and foot-prints: shallow dark dents
  const d = scatter(u, v, 9, 0.45, 0.2, 0.32, 85, 1.6);
  if (d) {
    const k = 1 - 0.15 * d.dome;
    r *= k;
    g *= k;
    b *= k;
    h -= 0.2 * d.dome;
  }
  const fine = 0.94 + 0.12 * ihash(x, y, 86);
  put(out, r * fine, g * fine, b * fine, Math.max(0, h));
};

const mud: Painter = (u, v, x, y, out) => {
  const n1 = fb(u, v, 4, 4, 91);
  const n2 = fb(u, v, 16, 3, 92);
  let r = mix(0.22, 0.3, n2);
  let g = mix(0.18, 0.24, n2);
  let b = mix(0.12, 0.16, n2);
  let h = 0.3 + 0.4 * n1;
  // puddles in the low places (A low; the shader wets them)
  const pool = sm(0.36, 0.3, n1);
  r = mix(r, 0.13, pool);
  g = mix(g, 0.13, pool);
  b = mix(b, 0.12, pool);
  h = mix(h, 0.02, pool);
  // grass tufts on the margins
  const t = scatter(u, v, 20, 0.5, 0.2, 0.4, 93);
  if (t && pool < 0.3) {
    const cov = sm(0, 0.3, t.dome);
    r = mix(r, 0.3, cov);
    g = mix(g, 0.36, cov);
    b = mix(b, 0.16, cov);
    h = Math.max(h, 0.6 * t.dome + 0.3);
  }
  const fine = 0.95 + 0.1 * ihash(x, y, 94);
  put(out, r * fine, g * fine, b * fine, h);
};

const noise: Painter = (u, v, _x, _y, out) => {
  const [f1] = worley(u, v, 8, 101);
  put(out, fb(u, v, 4, 4, 102), fb(u, v, 16, 3, 103), Math.min(1, f1 * 1.2), fb(u, v, 64, 2, 104));
};

/**
 * SETTS: the settlement kit's own stones (settlementKit paintCobble's power
 * diagram), decoded to albedo the way the settlement ground decodes them
 * (settlementGround.ts: the stone tone, each stone's warm or cool cast, the
 * joint's dirt), so a town's street is the same stones on either ground. A:
 * the stone's dome, the joint low.
 */
/** The settlement kit's cobble pixels: reused if already painted, or painted directly off-thread. */
let cobblePx: Uint8ClampedArray | null = null;
export const setCobblePixels = (p: Uint8ClampedArray | null) => {
  cobblePx = p;
};
const setts: Painter = (_u, _v, x, y, out) => {
  const px = cobblePx ?? (cobblePx = paintCobble());
  const o = ((S - 1 - y) * S + x) * 4; // the kit paints v up
  const R = px[o] / 255;
  const G = px[o + 1] / 255;
  const B = px[o + 2] / 255;
  const st = (c: number, hue0: number, hue1: number, jt: number) => mix(c * R * 1.6 * mix(hue0, hue1, B), jt * B * 1.6, G);
  put(out, st(0.74, 1.05, 0.94, 0.5), st(0.7, 1.0, 0.99, 0.44), st(0.62, 0.92, 1.07, 0.34), R * (1 - G));
};

/**
 * FLAGS: the interior castle view's courtyard stone (interiorStyles
 * paintStone, the user's "cobblestone look" of a court) at its own scale -
 * half-metre flags in staggered rows, the dark joint between, the lit edge -
 * with a grain and a height for wild's light.
 */
const flags: Painter = (u, v, x, y, out) => {
  const rows = 4;
  const ry = v * rows;
  const row = Math.floor(ry);
  const rx = u * rows + (row % 2) * 0.5;
  const fx = rx - Math.floor(rx);
  const fy = ry - row;
  const id = (Math.floor(rx) % rows) + row * 7;
  const tone = 0.88 + 0.24 * ihash(id, row, 151);
  const grain = fb(u, v, 32, 3, 152);
  const e = Math.min(fx, 1 - fx, fy, 1 - fy);
  const joint = 1 - sm(0.02, 0.04, e);
  const lit = sm(0.03, 0.04, e) * (1 - sm(0.05, 0.065, Math.min(fx, fy))) * 0.1;
  const k = tone * (0.93 + 0.14 * grain);
  const f = 0.96 + 0.08 * ihash(x, y, 153);
  put(out, mix(mix(0.549 * k, 1, lit), 0.337, joint) * f, mix(mix(0.522 * k, 0.98, lit), 0.314, joint) * f, mix(mix(0.455 * k, 0.92, lit), 0.271, joint) * f, mix(0.55 + 0.25 * grain + 0.1 * sm(0, 0.15, e), 0.08, joint));
};

const PAINTERS: Record<NatureLayer, Painter> = { grass, forest, heath, rock, scree, sand, shingle, earth, mud, noise, setts, flags };


export interface NatureTiles {
  size: number;
  layers: number;
  mips: Uint8Array<ArrayBuffer>[];
  /** Mean colour of each layer (gamma space), for far-off ground. */
  mean: [number, number, number][];
}

/** One layer's S x S pixels into `base` (layer slot `l`); returns its mean colour. */
function paintLayer(base: Uint8Array, l: number, layer: NatureLayer): [number, number, number] {
  const paint = PAINTERS[layer];
  const px = new Float32Array(4);
  let mr = 0;
  let mg = 0;
  let mb = 0;
  for (let y = 0; y < S; y++) {
    const v = (y + 0.5) / S;
    for (let x = 0; x < S; x++) {
      paint((x + 0.5) / S, v, x & MASK, y & MASK, px);
      const o = ((l * S + y) * S + x) * 4;
      const r = px[0] < 0 ? 0 : px[0] > 1 ? 1 : px[0];
      const g = px[1] < 0 ? 0 : px[1] > 1 ? 1 : px[1];
      const b = px[2] < 0 ? 0 : px[2] > 1 ? 1 : px[2];
      const a = px[3] < 0 ? 0 : px[3] > 1 ? 1 : px[3];
      base[o] = (r * 255 + 0.5) | 0;
      base[o + 1] = (g * 255 + 0.5) | 0;
      base[o + 2] = (b * 255 + 0.5) | 0;
      base[o + 3] = (a * 255 + 0.5) | 0;
      mr += r;
      mg += g;
      mb += b;
    }
  }
  const k = 1 / (S * S);
  return [mr * k, mg * k, mb * k];
}

/** The next mip down of an L-layer array whose levels are `size` px. */
function mipDown(src: Uint8Array<ArrayBuffer>, size: number, L: number): Uint8Array<ArrayBuffer> {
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
  return dst;
}

/**
 * Paints layers [from, to) and their CPU mips (WebGPU's generator fills only layer 0 of a raw 2D array). Pure
 * CPU: the worker's entry, and the blocking path of a caller that never prewarmed.
 */
export function paintTiles(from: number, to: number): NatureTiles {
  const L = to - from;
  const base = new Uint8Array(S * S * 4 * L);
  const mean: [number, number, number][] = [];
  for (let l = 0; l < L; l++) mean.push(paintLayer(base, l, NATURE_LAYERS[from + l]));
  const mips = [base];
  for (let size = S; size > 1; size >>= 1) mips.push(mipDown(mips[mips.length - 1], size, L));
  return { size: S, layers: L, mips, mean };
}

/** The same bytes as paintTiles, yielding to the event loop after each layer and each mip, so no block outlasts one layer. */
export async function paintTilesYielded(from: number, to: number): Promise<NatureTiles> {
  const yieldNow = () => new Promise<void>((r) => setTimeout(r, 0));
  const L = to - from;
  const base = new Uint8Array(S * S * 4 * L);
  const mean: [number, number, number][] = [];
  for (let l = 0; l < L; l++) {
    mean.push(paintLayer(base, l, NATURE_LAYERS[from + l]));
    await yieldNow();
  }
  const mips = [base];
  for (let size = S; size > 1; size >>= 1) {
    mips.push(mipDown(mips[mips.length - 1], size, L));
    await yieldNow();
  }
  return { size: S, layers: L, mips, mean };
}

// --- Packed mip-chain serialisation & pure-data session RAM cache ----------

export function expectedMipChainBytes(size: number, layers: number): number {
  let total = 0;
  for (let s = size; s >= 1; s >>= 1) total += s * s * 4 * layers;
  return total;
}
export function packMipChain(mips: readonly Uint8Array[]): ArrayBuffer {
  const out = new Uint8Array(mips.reduce((a, m) => a + m.byteLength, 0));
  let off = 0;
  for (const m of mips) { out.set(m, off); off += m.byteLength; }
  return out.buffer;
}
export function unpackMipChain(buf: ArrayBuffer, size: number, layers: number): Uint8Array<ArrayBuffer>[] | null {
  if (buf.byteLength !== expectedMipChainBytes(size, layers)) return null;
  const mips: Uint8Array<ArrayBuffer>[] = [];
  for (let s = size, off = 0; s >= 1; s >>= 1) {
    const len = s * s * 4 * layers;
    mips.push(new Uint8Array(buf, off, len));
    off += len;
  }
  return mips;
}

let cacheBase: NatureTiles | null = null;
let cacheBuiltOnly: NatureTiles | null = null;
let cacheCombined: NatureTiles | null = null;

export function appendBuilt(base: NatureTiles, more: NatureTiles): NatureTiles {
  const mips = base.mips.map((m, i) => {
    const out = new Uint8Array(m.length + more.mips[i].length);
    out.set(m); out.set(more.mips[i], m.length);
    return out;
  });
  return { size: S, layers: NATURE_LAYERS.length, mips, mean: [...base.mean, ...more.mean] };
}
export const getNatureBase = () => cacheBase;
export const getNatureBuiltOnly = () => cacheBuiltOnly;
export const getNatureCombined = () => cacheCombined;
export function hydrateNatureBase(tiles: NatureTiles): void {
  if (!cacheBase) { cacheBase = tiles; if (cacheBuiltOnly && !cacheCombined) cacheCombined = appendBuilt(cacheBase, cacheBuiltOnly); }
}
export function hydrateNatureBuilt(builtOnly: NatureTiles): void {
  if (!cacheBuiltOnly) { cacheBuiltOnly = builtOnly; if (cacheBase && !cacheCombined) cacheCombined = appendBuilt(cacheBase, cacheBuiltOnly); }
}
