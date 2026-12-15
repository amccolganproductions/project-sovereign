/**
 * SETTLEMENT KIT, THE PAINTING: pure CPU, no Babylon and no DOM, so the
 * unified texture paint worker (texPaint.worker.ts) can run the exact same
 * math off-thread. Upload, materials and healing live in settlementKit.ts.
 */

export const KIT_PAINT_VER = 1;
export const KIT_COBBLE_VER = 1;
export const KIT_SIZE = 512;
export const KIT_TILE_BYTES = KIT_SIZE * KIT_SIZE * 4;
const SIZE = KIT_SIZE;

// ---------------------------------------------------------------------------
// Tileable noise
// ---------------------------------------------------------------------------

function hash2(x: number, y: number, seed: number): number {
  let h = Math.imul(x | 0, 374761393) ^ Math.imul(y | 0, 668265263) ^ Math.imul(seed | 0, 2246822519);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}

const smooth = (t: number) => t * t * (3 - 2 * t);
const mod = (a: number, n: number) => ((a % n) + n) % n;

/** Value noise periodic on [0,1)² with `px` x `py` cells. */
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

/** Fractal value noise, 0..1 centred ~0.5, periodic. */
function fbm(u: number, v: number, px: number, py: number, seed: number, oct = 4): number {
  let s = 0;
  let amp = 0.5;
  let norm = 0;
  for (let o = 0; o < oct; o++) {
    s += vnoise(u, v, px, py, seed + o * 101) * amp;
    norm += amp;
    amp *= 0.5;
    px *= 2;
    py *= 2;
  }
  return s / norm;
}

/** A seeded PRNG for laying out courses (mulberry32). */
function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Split [0,1) into pieces of random relative widths in [lo,hi]; the last
 *  edge is exactly 1 so a course closes on the tile edge. */
function splitRow(r: () => number, lo: number, hi: number): number[] {
  const w: number[] = [];
  let sum = 0;
  while (sum < 1) {
    const x = lo + r() * (hi - lo);
    w.push(x);
    sum += x;
  }
  // Fold a sliver back into its neighbour rather than draw a stone 2 px wide.
  if (w.length > 1 && w[w.length - 1] - (sum - 1) < lo * 0.5) {
    const last = w.pop() as number;
    sum -= last;
  }
  const edges = [0];
  let acc = 0;
  for (const x of w) {
    acc += x / sum;
    edges.push(acc);
  }
  edges[edges.length - 1] = 1;
  return edges;
}

/** Index of the piece of `edges` containing t (edges from splitRow). */
function pieceOf(edges: number[], t: number): number {
  let lo = 0;
  let hi = edges.length - 2;
  while (lo < hi) {
    const m = (lo + hi + 1) >> 1;
    if (edges[m] <= t) lo = m;
    else hi = m - 1;
  }
  return lo;
}

export type KitTexel = [number, number, number];
export type KitPainterFn = (u: number, v: number) => KitTexel;

let grabbing = false;
let grabbed: KitPainterFn | null = null;

/** Paint a SIZE² tile. u runs right, v runs UP (row 0 of the canvas is the
 *  top of the tile — DynamicTexture uploads flipped, so canvas top = v 1). */
function paint(fn: KitPainterFn): Uint8ClampedArray<ArrayBuffer> {
  if (grabbing) {
    // (paintSteps: the painter's own fn, painted there a band at a time; every painter returns paint(fn) as it is)
    grabbed = fn;
    return new Uint8ClampedArray(0);
  }
  const d = new Uint8ClampedArray(SIZE * SIZE * 4);
  paintKitRows(fn, d, 0, SIZE);
  return d;
}

export function grabKitPainter(key: KitTexture): KitPainterFn | null {
  grabbing = true;
  grabbed = null;
  try {
    KIT_PAINTERS[key]();
  } finally {
    grabbing = false;
  }
  const fn = grabbed;
  grabbed = null;
  return fn;
}

export function paintKitRows(fn: KitPainterFn, d: Uint8ClampedArray, y0: number, y1: number): void {
  for (let y = y0; y < y1; y++) {
    const v = 1 - (y + 0.5) / SIZE;
    for (let x = 0; x < SIZE; x++) {
      const u = (x + 0.5) / SIZE;
      const [r, g, b] = fn(u, v);
      const i = (y * SIZE + x) * 4;
      d[i] = r;
      d[i + 1] = g;
      d[i + 2] = b;
      d[i + 3] = 255;
    }
  }
}

const clamp01 = (x: number) => (x < 0 ? 0 : x > 1 ? 1 : x);
/** Smooth 0..1 ramp of x across [a,b]. */
const ramp = (a: number, b: number, x: number) => smooth(clamp01((x - a) / (b - a)));

// ---------------------------------------------------------------------------
// Walls
// ---------------------------------------------------------------------------

/**
 * TIMBER FRAME AND DAUB — one bay (u) by one storey (v), FITTED on both axes
 * so a bay ends on a post and a storey on a rail, and MIRRORED on both so the
 * braces of neighbouring bays meet as chevrons. Posts and the sill/plate are
 * drawn HALF-width at the tile edges; the mirror doubles them at the seam.
 *
 * The window zone (upper panel, centre) is left clear: windows are real
 * geometry placed at bay centres, and a stud through a casement reads wrong.
 */
function paintFrame(): Uint8ClampedArray<ArrayBuffer> {
  const BAY = 2.4; // metres, for making member widths physical
  const ST = 2.8;
  const post = 0.12 / BAY; // half-post at each edge
  const sill = 0.13 / ST;
  const rail0 = 0.3;
  const rail1 = 0.3 + 0.17 / ST;
  const stud = 0.075 / BAY;
  const studU = 0.2;
  const brace = 0.085; // metres, half-thickness of the brace
  // brace from the post at the rail down to the sill toward the bay centre
  const bx0 = post;
  const by0 = rail0;
  const bx1 = 0.44;
  const by1 = sill;
  const bdx = (bx1 - bx0) * BAY;
  const bdy = (by1 - by0) * ST;
  const blen = Math.hypot(bdx, bdy);
  return paint((u, v) => {
    // Distances (metres) to each member; negative inside.
    const dPost = (Math.min(u, 1 - u) - post) * BAY;
    const dSill = (v - sill) * ST;
    const dPlate = (1 - v - sill) * ST;
    const dRail = Math.max(rail0 - v, v - rail1) * ST;
    const dStud =
      v > rail1 ? (Math.min(Math.abs(u - studU), Math.abs(u - (1 - studU))) - stud) * BAY : 9;
    // brace: distance to the segment, only in the lower panel
    let dBrace = 9;
    if (v < rail0 && v > sill) {
      const px = (u - bx0) * BAY;
      const py = (v - by0) * ST;
      const t = clamp01((px * bdx + py * bdy) / (blen * blen));
      dBrace = Math.hypot(px - bdx * t, py - bdy * t) - brace;
    }
    const dCentreStud = v < rail0 ? (Math.abs(u - 0.5) * BAY - 0.07) : 9;
    const dT = Math.min(dPost, dSill, dPlate, dRail, dStud, dBrace, dCentreStud);
    const timber = dT < 0;

    // daub
    const mott = fbm(u, v, 6, 7, 11) - 0.5;
    const fine = vnoise(u, v, 48, 56, 12) - 0.5;
    let daub = 158 + mott * 26 + fine * 8;
    daub -= 26 * (1 - ramp(0, 0.03, dT)); // crevice beside the timbers
    daub -= 14 * (1 - ramp(0, 0.16, v)); // splash at the foot of the storey
    // timber: grain along the member, a bevel darkening at its edges
    const vertical = dT === dPost || dT === dStud || dT === dCentreStud;
    const grain = vertical
      ? vnoise(u, v, 96, 5, 21) - 0.5
      : vnoise(u, v, 4, 110, 22) - 0.5;
    const knot = fbm(u, v, 5, 5, 23, 2) - 0.5;
    let wood = 150 + grain * 34 + knot * 18;
    wood -= 30 * ramp(-0.035, 0, dT); // the arris
    const edge = timber ? 1 : 1 - ramp(0, 0.012, dT); // 1-2 texel soft join
    return [daub, Math.round(edge * 255), wood];
  });
}

/**
 * CLOSE-STUDDED FRAME — the town's other half-timbering: upright studs a
 * hand-span apart, a rail at sill height, no braces. Same bay-and-storey
 * contract and window clearance as paintFrame, so the two share every
 * placement rule and a street of them does not read as one house repeated.
 */
function paintFrame2(): Uint8ClampedArray<ArrayBuffer> {
  const BAY = 2.4;
  const ST = 2.8;
  const post = 0.12 / BAY;
  const sill = 0.13 / ST;
  const rail0 = 0.3;
  const rail1 = 0.3 + 0.16 / ST;
  const studHalf = 0.055 / BAY;
  const lower = [1 / 6, 2 / 6, 3 / 6, 4 / 6, 5 / 6];
  const upper = [1 / 6, 2 / 6 - 0.03, 4 / 6 + 0.03, 5 / 6];
  return paint((u, v) => {
    const dPost = (Math.min(u, 1 - u) - post) * BAY;
    const dSill = (v - sill) * ST;
    const dPlate = (1 - v - sill) * ST;
    const dRail = Math.max(rail0 - v, v - rail1) * ST;
    const studs = v < rail0 ? lower : upper;
    let dStud = 9;
    for (const x of studs) dStud = Math.min(dStud, (Math.abs(u - x) - studHalf) * BAY);
    const dT = Math.min(dPost, dSill, dPlate, dRail, dStud);
    const timber = dT < 0;
    const mott = fbm(u, v, 6, 7, 211) - 0.5;
    const fine = vnoise(u, v, 48, 56, 212) - 0.5;
    let daub = 158 + mott * 26 + fine * 8;
    daub -= 24 * (1 - ramp(0, 0.03, dT));
    daub -= 14 * (1 - ramp(0, 0.16, v));
    const vertical = dT === dPost || dT === dStud;
    const grain = vertical ? vnoise(u, v, 96, 5, 221) - 0.5 : vnoise(u, v, 4, 110, 222) - 0.5;
    const knot = fbm(u, v, 5, 5, 223, 2) - 0.5;
    let wood = 146 + grain * 34 + knot * 18;
    wood -= 30 * ramp(-0.03, 0, dT);
    const edge = timber ? 1 : 1 - ramp(0, 0.012, dT);
    return [daub, Math.round(edge * 255), wood];
  });
}

/**
 * RUBBLE — roughly coursed field stone, the walls of a village smithy or a
 * castle's barracks. Rows of uneven height, stones of uneven width, soft
 * irregular edges and a lit-from-above bevel so the relief survives at 60 m.
 */
function paintRubble(): Uint8ClampedArray<ArrayBuffer> {
  const T = 2.0; // metres per tile
  const r = rng(707);
  const rows = splitRow(r, 0.13, 0.2);
  const rowStones = rows.slice(0, -1).map((_, i) => ({
    edges: splitRow(r, 0.16, 0.34),
    phase: r(),
    seed: 900 + i * 37,
  }));
  const mortar = 0.022; // metres
  return paint((u, v) => {
    const ri = pieceOf(rows, v);
    const y0 = rows[ri];
    const y1 = rows[ri + 1];
    const row = rowStones[ri];
    const us = (u + row.phase) % 1;
    const si = pieceOf(row.edges, us);
    const x0 = row.edges[si];
    const x1 = row.edges[si + 1];
    const wob = (fbm(u, v, 14, 14, 31, 3) - 0.5) * 0.05; // metres
    const dx = Math.min(us - x0, x1 - us) * T;
    const dy = Math.min(v - y0, y1 - v) * T;
    // rounded-corner distance inside the stone
    const k = 0.06;
    const inner = Math.min(dx, dy) < k ? k - Math.hypot(Math.max(k - dx, 0), Math.max(k - dy, 0)) : Math.min(dx, dy);
    const d = inner + wob - mortar;
    const tone = (hash2(si + 1, ri + 1, row.seed) - 0.5) * 46;
    const grit = (vnoise(u, v, 80, 80, 33) - 0.5) * 14;
    const cloud = (fbm(u, v, 8, 8, 34) - 0.5) * 16;
    // lit from above: brighter along the stone's top, shaded along its foot
    const tv = (v - y0) / (y1 - y0);
    const bevel = (tv - 0.5) * 22 * (1 - ramp(0.02, 0.1, d * 2));
    const stone = 150 + tone + grit + cloud + bevel - 18 * (1 - ramp(0, 0.05, d));
    const m = 1 - ramp(-0.012, 0.004, d);
    const mort = 150 + (vnoise(u, v, 60, 60, 35) - 0.5) * 20;
    return [stone, Math.round(m * 255), mort];
  });
}

/**
 * ASHLAR — dressed, squared blocks in regular courses: the curtain walls,
 * the towers and the keep. Quiet on purpose; the castle is big and a loud
 * pattern at that scale turns into a checkerboard.
 */
function paintAshlar(): Uint8ClampedArray<ArrayBuffer> {
  const TU = 2.4;
  const TV = 1.8;
  const courses = 3;
  const r = rng(4242);
  const rowEdges = Array.from({ length: courses }, () => splitRow(r, 0.3, 0.5));
  const phases = Array.from({ length: courses }, () => r());
  const joint = 0.008; // metres (half)
  return paint((u, v) => {
    const ci = Math.min(courses - 1, Math.floor(v * courses));
    const tv = v * courses - ci;
    const edges = rowEdges[ci];
    const us = (u + phases[ci]) % 1;
    const bi = pieceOf(edges, us);
    const dx = Math.min(us - edges[bi], edges[bi + 1] - us) * TU;
    const dy = Math.min(tv, 1 - tv) * (TV / courses);
    const d = Math.min(dx, dy) - joint;
    // Quiet: at castle scale a loud block pattern turns into brickwork.
    const tone = (hash2(bi + 3, ci + 5, 77) - 0.5) * 16;
    const cloud = (fbm(u, v, 5, 4, 41) - 0.5) * 22;
    const grit = (vnoise(u, v, 90, 70, 42) - 0.5) * 9;
    const bevel = (tv - 0.5) * 8 * (1 - ramp(0.01, 0.05, d));
    const stone = 156 + tone + cloud + grit + bevel - 8 * (1 - ramp(0, 0.02, d));
    const m = 1 - ramp(-0.005, 0.003, d);
    return [stone, Math.round(m * 255), 150 + grit];
  });
}

/**
 * RANDOM RUBBLE — uncoursed field stone, the walls of a poor lord's keep or a
 * border hold. Stones of every size bedded roughly flat (a Voronoi of jittered
 * cells, its metric squashed so they lie wider than tall), wide sunk joints,
 * strong stone-to-stone tone. At a glance it is not the coursed rubble of a
 * count's castle, and nothing like ashlar — which is the whole point of it.
 */
function paintRough(): Uint8ClampedArray<ArrayBuffer> {
  const T = 2.4; // metres per tile
  const NX = 6;
  const NY = 7;
  const r = rng(3131);
  const jit = Array.from({ length: NX * NY }, () => [0.12 + r() * 0.76, 0.12 + r() * 0.76]);
  const mortar = 0.024; // metres (half the joint)
  const cw = T / NX;
  const ch = (T / NY) * 1.3; // the squash: a stone is wider than it is tall
  return paint((u, v) => {
    const x = u * NX;
    const y = v * NY;
    const cx = Math.floor(x);
    const cy = Math.floor(y);
    let d1 = 9;
    let d2 = 9;
    let id = 0;
    let rel = 0;
    for (let oy = -1; oy <= 1; oy++) {
      for (let ox = -1; ox <= 1; ox++) {
        const gx = cx + ox;
        const gy = cy + oy;
        const k = mod(gx, NX) + mod(gy, NY) * NX;
        const dx = (x - (gx + jit[k][0])) * cw;
        const dy = (y - (gy + jit[k][1])) * ch;
        const d = Math.hypot(dx, dy);
        if (d < d1) {
          d2 = d1;
          d1 = d;
          id = k;
          rel = dy;
        } else if (d < d2) {
          d2 = d;
        }
      }
    }
    const wob = (fbm(u, v, 12, 12, 3141, 3) - 0.5) * 0.05;
    const d = (d2 - d1) * 0.5 + wob - mortar;
    const tone = (hash2(id, 7, 3132) - 0.5) * 46;
    const grit = (vnoise(u, v, 80, 80, 3133) - 0.5) * 16;
    const cloud = (fbm(u, v, 8, 8, 3134) - 0.5) * 18;
    // lit from above: the upper part of each stone brighter, its foot shaded
    const bevel = Math.max(-1, Math.min(1, rel / 0.14)) * 12 * (1 - ramp(0.03, 0.12, d));
    const stone = 148 + tone + grit + cloud + bevel - 14 * (1 - ramp(0, 0.05, d));
    const m = 1 - ramp(-0.012, 0.005, d);
    const mort = 146 + (vnoise(u, v, 60, 60, 3135) - 0.5) * 24 - 16 * ramp(-0.03, 0, d);
    return [stone, Math.round(m * 255), mort];
  });
}

/** LIME RENDER — a whitewashed or ochre-washed wall: mottling, a few hairline
 *  cracks, rain streaks. World-anchored (not fitted). */
function paintRender(): Uint8ClampedArray<ArrayBuffer> {
  return paint((u, v) => {
    const mott = (fbm(u, v, 5, 5, 51) - 0.5) * 22;
    const mid = (fbm(u, v, 16, 16, 52, 3) - 0.5) * 10;
    const streak = (vnoise(u, v, 60, 3, 53) - 0.5) * 12;
    // cracks: thin ridges of a warped noise, kept rare
    const n = fbm(u + (fbm(u, v, 4, 4, 54, 2) - 0.5) * 0.2, v, 7, 7, 55, 3);
    const crack = Math.max(0, 1 - Math.abs(n - 0.5) / 0.012) * ramp(0.55, 0.7, fbm(u, v, 3, 3, 56, 2));
    const shade = 160 + mott + mid + streak - crack * 24;
    return [shade, 0, 150];
  });
}

/** WEATHERBOARD — lapped horizontal boards with a shadow under every lap and
 *  butt joints at random places. */
function paintBoard(): Uint8ClampedArray<ArrayBuffer> {
  const boards = 8;
  const r = rng(1337);
  const joints = Array.from({ length: boards }, () => [r(), r() < 0.5 ? r() : -1]);
  return paint((u, v) => {
    const bi = Math.min(boards - 1, Math.floor(v * boards));
    const t = v * boards - bi;
    const grain = (vnoise(u, v, 6, 140, 61) - 0.5) * 26;
    const tone = (hash2(bi, 3, 62) - 0.5) * 30;
    const slope = (0.5 - t) * 26; // the board leans out at its foot
    let shade = 150 + grain + tone + slope;
    const [j0, j1] = joints[bi];
    const dj = Math.min(Math.abs(u - j0), j1 >= 0 ? Math.abs(u - j1) : 9, Math.abs(u - j0 - 1), Math.abs(u - j0 + 1));
    shade -= 50 * (1 - ramp(0.001, 0.004, dj));
    const lap = ramp(0.8, 0.95, t);
    return [shade, Math.round(lap * 255), 60 + grain * 0.5];
  });
}

/**
 * PLANKING — upright boards butted edge to edge, the inside of a mill or a
 * boarded barn (render/wallKits.ts; the settlement's own walls never use it).
 * Six boards to a 1.5 m tile, each its own width, tone and grain, a dark gap
 * at every joint (G), a nail pair where the hidden rails cross them, and the
 * odd knot. Unfitted: a wall of any length is boarded the same.
 */
function paintPlank(): Uint8ClampedArray<ArrayBuffer> {
  const r = rng(2468);
  const edges = splitRow(r, 0.13, 0.2);
  const seeds = edges.map(() => Math.floor(r() * 1000));
  const T = 1.5; // metres per tile, across
  const H = 2.4; // metres per tile, up
  const gap = 0.006; // metres (half the joint)
  return paint((u, v) => {
    const bi = pieceOf(edges, u);
    const dx = Math.min(u - edges[bi], edges[bi + 1] - u) * T;
    const seed = seeds[bi] ?? 0;
    // grain runs UP the board, wavering; the tone is the board's own
    const grain = (vnoise(u + (fbm(u, v, 3, 2, seed, 2) - 0.5) * 0.02, v, 140, 6, seed + 1) - 0.5) * 30;
    const tone = (hash2(bi, 5, 2469) - 0.5) * 34;
    const cloud = (fbm(u, v, 6, 4, 2470) - 0.5) * 14;
    // the board's edges round off into the joint
    let shade = 152 + grain + tone + cloud - 22 * (1 - ramp(0, 0.025, dx - gap));
    // nail heads where the rails behind cross each board (two rails a storey)
    for (const ry of [0.18, 0.78]) {
      const ny = (v - ry) * H;
      const nx = (u - (edges[bi] + edges[bi + 1]) / 2) * T;
      for (const off of [-0.035, 0.035]) {
        const d = Math.hypot(nx - off, ny);
        shade -= 46 * (1 - ramp(0.004, 0.009, d));
      }
    }
    // a knot or two, on some boards only
    const kn = fbm(u, v, 4, 3, seed + 7, 2);
    if (hash2(bi, 9, 2471) > 0.55) shade -= 30 * ramp(0.68, 0.76, kn);
    const joint = 1 - ramp(gap - 0.002, gap + 0.002, dx);
    return [shade, Math.round(joint * 255), 40 + grain * 0.4];
  });
}

/**
 * LOG COURSES — round logs laid one on another, the inside of a hunter's
 * cabin or a ranger's outpost (render/wallKits.ts `log`; P1). Four logs to a
 * 1.0 m tile, each a lit-from-above cylinder (bright crown, a shaded belly
 * curving away), its bark-stripped grain running ALONG it, checks and the odd
 * knot; between each pair the CHINKING (G: clay and moss stuffed in the
 * seam), its width wandering along the wall. Unfitted both ways: the courses
 * are anchored to the world's height (the kit material's world courses), so a
 * log runs on unbroken over a door and under a window.
 */
function paintLog(): Uint8ClampedArray<ArrayBuffer> {
  const logs = 4;
  const H = 1.0; // metres per tile, up (2.4 along)
  const r = rng(8642);
  const seeds = Array.from({ length: logs }, () => Math.floor(r() * 1000));
  const tones = Array.from({ length: logs }, () => (r() - 0.5) * 30);
  return paint((u, v) => {
    // the seam between logs wanders a little along the wall
    const wob = (vnoise(u, v, 5, 1, 8643) - 0.5) * 0.06;
    const cv = v * logs + wob;
    const li = mod(Math.floor(cv), logs);
    const t = cv - Math.floor(cv); // 0 at the log's foot, 1 at its crown
    const seed = seeds[li];
    const n = (t - 0.5) * 2; // -1 belly .. 1 crown
    const rim = Math.sqrt(Math.max(0, 1 - n * n));
    // the crown lit, the belly turning away into shade
    const light = 0.62 + 0.3 * n * rim + 0.18 * rim;
    const grain = (vnoise(u + (fbm(u, v, 2, 3, seed, 2) - 0.5) * 0.03, v, 10, 220, seed + 1) - 0.5) * 34;
    const fibre = (vnoise(u, v, 40, 480, seed + 2) - 0.5) * 12;
    const cloud = (fbm(u, v, 6, 4, seed + 3) - 0.5) * 18;
    // checks: thin dark splits along the log, on its face
    const ck = Math.abs(vnoise(u, v, 3, 60, seed + 4) - 0.5);
    const check = (1 - ramp(0.0, 0.012, ck)) * ramp(0.25, 0.4, rim) * 40;
    // a knot here and there
    const kn = fbm(u, v, 9, 4, seed + 5, 2);
    const knot = ramp(0.7, 0.78, kn) * 34;
    let shade = (150 + tones[li] + grain + fibre + cloud) * light + 18 - check - knot;
    shade -= 26 * (1 - ramp(0.0, 0.18, rim)); // the seam's shadow
    // CHINKING where the two logs part (a gap of 2-5 cm, wandering)
    const gapW = (0.018 + (vnoise(u, v, 9, 2, 8644) * 0.022)) * logs / H; // in t units
    const dSeam = Math.min(t, 1 - t);
    const chink = 1 - ramp(gapW * 0.6, gapW, dSeam);
    const mossy = (fbm(u, v, 14, 6, 8645, 3) - 0.5) * 30;
    const chinkShade = 138 + mossy + (vnoise(u, v, 70, 30, 8646) - 0.5) * 20;
    return [shade, Math.round(chink * 255), chinkShade];
  });
}

/**
 * WATTLE AND DAUB — a hurdle of split rods woven between upright stakes, the
 * daub over it fallen away in patches (render/wallKits.ts `wattle`; P1: the
 * shepherd's hut, the fishing shack, the charcoal burner's and the witch's).
 * The DAUB is the primary (the room tints it: raw clay, a limewash gone grey);
 * the woven rods are the secondary (G), showing only where the daub fell, in
 * their own wood colour. The weave: stakes every 0.3 m, each rod passing in
 * front of one and behind the next, the next rod the other way round — so a
 * bare patch reads as a basket, not as boards.
 */
function paintWattle(): Uint8ClampedArray<ArrayBuffer> {
  const T = 1.8; // metres per tile, both ways
  const stakes = 6; // per tile (0.3 m)
  const rods = 44; // per tile (4 cm)
  return paint((u, v) => {
    // --- the weave ---
    const su = u * stakes;
    const si = Math.floor(su);
    const st = su - si; // 0..1 across a stake bay
    const rv = v * rods;
    const ri = Math.floor(rv);
    const rt = rv - ri;
    // a rod is round: lit on its crown
    const rodN = (rt - 0.5) * 2;
    const rodRim = Math.sqrt(Math.max(0, 1 - rodN * rodN));
    // over/under: in front between this stake and the next on alternate rods
    const front = (si + ri) % 2 === 0;
    const bulge = Math.sin(st * Math.PI); // proud mid-bay when in front
    const depth = front ? bulge : 1 - bulge;
    let rod = 128 + 34 * rodRim + 16 * rodN * rodRim + depth * 22;
    rod += (vnoise(u, v, 24, rods, 9101 + ri) - 0.5) * 26; // bark along the rod
    rod -= 40 * (1 - ramp(0.0, 0.16, rodRim)); // the gap between rods
    // the stake itself shows where the rods pass behind it
    const stakeD = Math.min(st, 1 - st) * (T / stakes);
    const stakeShow = 1 - ramp(0.02, 0.03, stakeD);
    rod = rod * (1 - stakeShow) + (120 + (vnoise(u, v, 4, 40, 9102) - 0.5) * 20 + 10) * stakeShow;
    // --- the daub, and where it has fallen ---
    const fall = fbm(u, v, 2, 2, 9103, 4);
    const edgeN = (fbm(u, v, 18, 18, 9104, 3) - 0.5) * 0.06;
    const bare = ramp(0.6, 0.63, fall + edgeN);
    const mott = (fbm(u, v, 6, 6, 9105) - 0.5) * 24;
    const grit = (vnoise(u, v, 90, 90, 9106) - 0.5) * 14;
    // straw in the daub, and fine cracks
    const straw = (1 - ramp(0.0, 0.01, Math.abs(vnoise(u, v, 60, 9, 9107) - 0.5))) * 10;
    const cn = fbm(u + (fbm(u, v, 4, 4, 9108, 2) - 0.5) * 0.2, v, 6, 6, 9109, 3);
    const crack = Math.max(0, 1 - Math.abs(cn - 0.5) / 0.01) * 26;
    // the daub's broken lip around a bare patch stands proud and catches light
    const lip = ramp(0.52, 0.6, fall + edgeN) * (1 - bare) * 18;
    const daub = 156 + mott + grit + straw - crack + lip;
    return [daub, Math.round(bare * 255), rod];
  });
}

/**
 * TURF — cut turves built up in courses, the walls of an upland shepherd's
 * hut or a northern den (render/wallKits.ts `turf`; P1). Two kinds of course
 * in turn, the way such walls are laid: a STRIP course of long flat turves,
 * and a HERRINGBONE course of slabs set on edge, leaning one way, the next
 * herringbone course the other. The peat body is the primary (tinted per
 * room); the root mat and the dry grass at every joint are the secondary (G).
 */
function paintTurf(): Uint8ClampedArray<ArrayBuffer> {
  const TU = 1.6;
  const rowsH = [0.14, 0.26, 0.14, 0.26]; // metres: strip, herring, strip, herring
  const TV = rowsH.reduce((a, b) => a + b, 0); // 0.8
  const edgesV = [0];
  for (const h of rowsH) edgesV.push(edgesV[edgesV.length - 1] + h / TV);
  edgesV[edgesV.length - 1] = 1;
  const r = rng(7311);
  const stripJoints = [splitRow(r, 0.35, 0.55), splitRow(r, 0.35, 0.55)];
  const phases = [r(), r()];
  return paint((u, v) => {
    const ri = Math.min(rowsH.length - 1, pieceOf(edgesV, v));
    const y0 = edgesV[ri];
    const y1 = edgesV[ri + 1];
    const tv = (v - y0) / (y1 - y0); // 0 foot .. 1 top of the course
    const hm = rowsH[ri];
    const peatN = (fbm(u, v, 10, 6, 7312, 4) - 0.5) * 30;
    const grit = (vnoise(u, v, 100, 60, 7313) - 0.5) * 16;
    let shade = 140 + peatN + grit;
    let mask = 0;
    if (ri % 2 === 0) {
      // STRIP: a long turf, its grassy skin a dark band along its top,
      // butt joints between turves
      const k = ri / 2;
      const us = (u + phases[k]) % 1;
      const ji = pieceOf(stripJoints[k], us);
      const dj = Math.min(us - stripJoints[k][ji], stripJoints[k][ji + 1] - us) * TU;
      const bulge = Math.sin(tv * Math.PI);
      shade += bulge * 16 - 10 + (hash2(ji, k, 7314) - 0.5) * 24;
      shade -= 40 * (1 - ramp(0.0, 0.02, dj));
      mask = ramp(0.68, 0.8, tv + (vnoise(u, v, 30, 4, 7315) - 0.5) * 0.12);
    } else {
      // HERRINGBONE: slabs on edge, 0.12 m thick, leaning +/-45 deg
      const dir = ri === 1 ? 1 : -1;
      const s = u * TU + dir * tv * hm;
      const w = 0.12;
      const bi = Math.floor(s / w);
      const bt = s / w - bi; // across the slab
      const slabTone = (hash2(mod(bi, Math.round(TU / w)), ri, 7316) - 0.5) * 28;
      shade += slabTone + Math.sin(bt * Math.PI) * 14 - 6;
      // the slab's grassy face shows as a dark-and-straw band on one side
      mask = ramp(0.74, 0.86, bt + (vnoise(u, v, 40, 8, 7317) - 0.5) * 0.1);
      shade -= 30 * (1 - ramp(0.0, 0.08, Math.min(bt, 1 - bt)));
    }
    // the course joints: dark, with dry grass bristling out of them
    const dc = Math.min(tv, 1 - tv) * hm;
    shade -= 34 * (1 - ramp(0.0, 0.018, dc));
    const bristle = (1 - ramp(0.0, 0.03, dc)) * ramp(0.55, 0.75, vnoise(u, v, 120, 10, 7318));
    mask = Math.max(mask, bristle);
    const grass = 130 + (vnoise(u, v, 160, 20, 7319) - 0.5) * 50;
    return [shade, Math.round(clamp01(mask) * 255), grass];
  });
}

// ---------------------------------------------------------------------------
// Roofs — v runs UP the slope, so t = 0 is a course's exposed lower lip and
// t -> 1 runs under the course above, where its lip throws a shadow.
// ---------------------------------------------------------------------------

/** CLAY TILE — staggered plain tiles, strong per-tile variation (fired clay
 *  never matches), a lip and a lap shadow on every course. */
function paintTile(): Uint8ClampedArray<ArrayBuffer> {
  const courses = 6;
  const perRow = 5;
  return paint((u, v) => {
    const ci = Math.min(courses - 1, Math.floor(v * courses));
    const t = v * courses - ci;
    const us = u * perRow + (ci % 2) * 0.5;
    const ti = Math.floor(us);
    const tu = us - ti;
    const tone = (hash2(mod(ti, perRow), ci, 71) - 0.5) * 34;
    const camber = -Math.pow(Math.abs(tu - 0.5) * 2, 3) * 22;
    const grit = (vnoise(u, v, 90, 90, 72) - 0.5) * 12;
    const lip = (1 - ramp(0, 0.1, t)) * 18;
    const shadow = ramp(0.62, 0.98, t);
    const shade = 150 + tone + camber + grit + lip - shadow * 55;
    const gap = 1 - ramp(0.012, 0.03, Math.min(tu, 1 - tu));
    return [shade, Math.round(Math.max(gap, ramp(0.95, 1, t)) * 255), 40];
  });
}

/**
 * THATCH — straw combed down the slope. The first cut drew its courses as
 * hard laps and at 60 m the roof read as planking; thatch is a soft,
 * streaked mass, so the courses are only a faint undulation (wobbling, not
 * ruled) and the straw itself carries the texture.
 */
function paintThatch(): Uint8ClampedArray<ArrayBuffer> {
  const courses = 4;
  return paint((u, v) => {
    // a gentle unevenness in each course line — a large wobble reads woven
    const wob = (vnoise(u, v, 5, 2, 84) - 0.5) * 0.1;
    const cv = v * courses + wob;
    const t = cv - Math.floor(cv);
    const straw = (vnoise(u, v, 256, 6, 81) - 0.5) * 50;
    const strand = (vnoise(u, v, 128, 3, 82) - 0.5) * 26;
    const clump = (fbm(u, v, 10, 4, 83, 3) - 0.5) * 22;
    const swell = Math.sin(t * Math.PI) * 5; // each course bellies out a little
    const tuck = ramp(0.86, 1, t) * 10;
    const shade = 146 + straw + strand + clump + swell - tuck;
    return [shade, 0, 70];
  });
}

/** WOOD SHINGLE — small split shingles, silvering unevenly. */
function paintShingle(): Uint8ClampedArray<ArrayBuffer> {
  const courses = 6;
  const r = rng(99);
  const rows = Array.from({ length: courses }, () => splitRow(r, 0.1, 0.2));
  return paint((u, v) => {
    const ci = Math.min(courses - 1, Math.floor(v * courses));
    const t = v * courses - ci;
    const edges = rows[ci];
    const si = pieceOf(edges, u);
    const du = Math.min(u - edges[si], edges[si + 1] - u);
    const tone = (hash2(si, ci, 91) - 0.5) * 42;
    const grain = (vnoise(u, v, 160, 10, 92) - 0.5) * 26;
    const lip = (1 - ramp(0, 0.1, t)) * 14;
    const shadow = ramp(0.55, 0.98, t);
    const shade = 150 + tone + grain + lip - shadow * 50;
    const gap = 1 - ramp(0.003, 0.008, du);
    return [shade, Math.round(Math.max(gap, ramp(0.95, 1, t)) * 255), 36];
  });
}

/** SLATE — larger dark slates, finely split, a faint sheen of variation. */
function paintSlate(): Uint8ClampedArray<ArrayBuffer> {
  const courses = 6;
  const perRow = 5;
  return paint((u, v) => {
    const ci = Math.min(courses - 1, Math.floor(v * courses));
    const t = v * courses - ci;
    const us = u * perRow + (ci % 2) * 0.5;
    const si = Math.floor(us);
    const su = us - si;
    const tone = (hash2(mod(si, perRow), ci, 101) - 0.5) * 30;
    const speck = (vnoise(u, v, 120, 120, 102) - 0.5) * 12;
    const cloud = (fbm(u, v, 8, 8, 103, 3) - 0.5) * 14;
    const lip = (1 - ramp(0, 0.08, t)) * 16;
    const shadow = ramp(0.65, 0.98, t);
    const shade = 150 + tone + speck + cloud + lip - shadow * 48;
    const gap = 1 - ramp(0.006, 0.016, Math.min(su, 1 - su));
    return [shade, Math.round(Math.max(gap, ramp(0.95, 1, t)) * 255), 30];
  });
}

// ---------------------------------------------------------------------------
// Ground — the settlement ground shader's turf, trodden earth and setts
// (settlementGround.ts). Uploaded only by the ground, never by the buildings.
// ---------------------------------------------------------------------------

/**
 * COBBLE — setts of varied size and shape laid anyhow (K4, user 11-16: "very
 * ordered in rows like a grid"): a periodic POWER DIAGRAM of jittered sites,
 * each stone weighted a little larger or smaller than its neighbours, its
 * edge ragged, its joint of its own width with dirt in it. R the stone's tone
 * and dome, G the joint, B the joint's dirt there and, on the stone, a
 * warm/cool hue the ground shader reads per stone (settlementGround.ts).
 */
export function paintCobble(): Uint8ClampedArray<ArrayBuffer> {
  const G = 9;
  const cell = 1 / G;
  const px = new Float64Array(G * G);
  const pv = new Float64Array(G * G);
  const pw = new Float64Array(G * G);
  for (let j = 0; j < G; j++) {
    for (let i = 0; i < G; i++) {
      const k = j * G + i;
      px[k] = (i + 0.1 + 0.8 * hash2(i, j, 141)) * cell;
      pv[k] = (j + 0.1 + 0.8 * hash2(i, j, 142)) * cell;
      pw[k] = (hash2(i, j, 143) - 0.5) * 0.75 * cell * cell;
    }
  }
  const sx = new Float64Array(25);
  const sv = new Float64Array(25);
  const sw = new Float64Array(25);
  const sk = new Int32Array(25);
  return paint((u, v) => {
    const ci = Math.floor(u * G);
    const cj = Math.floor(v * G);
    let n = 0;
    let best = 0;
    let bp = Infinity;
    for (let dj = -2; dj <= 2; dj++) {
      for (let di = -2; di <= 2; di++) {
        const i = ci + di;
        const j = cj + dj;
        const k = mod(j, G) * G + mod(i, G);
        sx[n] = px[k] + (i - mod(i, G)) * cell;
        sv[n] = pv[k] + (j - mod(j, G)) * cell;
        sw[n] = pw[k];
        sk[n] = k;
        const p = (u - sx[n]) ** 2 + (v - sv[n]) ** 2 - sw[n];
        if (p < bp) {
          bp = p;
          best = n;
        }
        n++;
      }
    }
    // the distance to the stone's nearest edge (the power bisector)
    // (a soft minimum over the bisectors: the corners rounded off)
    let sum = 0;
    for (let m = 0; m < n; m++) {
      if (m === best) continue;
      const L = Math.hypot(sx[m] - sx[best], sv[m] - sv[best]);
      if (L < 1e-9) continue;
      sum += Math.exp(-((u - sx[m]) ** 2 + (v - sv[m]) ** 2 - sw[m] - bp) / (2 * L) / 0.005);
    }
    const k = sk[best];
    const edge = -0.005 * Math.log(sum || 1e-30) + (fbm(u, v, 24, 24, 144, 2) - 0.5) * 0.014;
    const gap = 0.004 + 0.011 * hash2(k, 7, 145);
    const joint = 1 - ramp(gap * 0.5, gap * 1.7, edge);
    const round = smooth(clamp01(edge / (cell * 0.32)));
    const tone = (hash2(k, 3, 146) - 0.5) * 44;
    const dome = round * 24 + ((v - sv[best]) / cell) * 12 * round;
    const shade = 130 + tone + dome + (vnoise(u, v, 90, 90, 147) - 0.5) * 14;
    const dirt = 110 + (vnoise(u, v, 70, 70, 113) - 0.5) * 30;
    const hue = 128 + (hash2(k, 5, 148) - 0.5) * 150;
    // B eases from the stone's hue to the joint's dirt as the joint opens (all
    // dirt a third of the way in): the shader weights the joint's colour by G
    // times B, and a hard switch at G = 0.5 fed the stone's hue into the joint
    // there and under the filtering (C5, branch reviews 11-16).
    const w = smooth(clamp01(joint * 3));
    return [shade, Math.round(joint * 255), Math.round(hue * (1 - w) + dirt * w)];
  });
}

/** DIRT — trodden earth: clods, pebbles, a few ruts. */
function paintDirt(): Uint8ClampedArray<ArrayBuffer> {
  return paint((u, v) => {
    const clod = (fbm(u, v, 6, 6, 121) - 0.5) * 30;
    const fine = (vnoise(u, v, 70, 70, 122) - 0.5) * 18;
    const peb = vnoise(u, v, 40, 40, 123);
    const pebble = peb > 0.82 ? (peb - 0.82) * 180 : 0;
    const rut = Math.max(0, 1 - Math.abs(fbm(u, v, 1, 5, 124, 2) - 0.5) / 0.04) * 16;
    const shade = 150 + clod + fine + pebble - rut;
    return [shade, 0, 120];
  });
}

/**
 * GRASS — close turf, seen from above: grain at two frequencies and darker
 * clumps in R; a scatter of dry, straw-coloured blades as a mask in G; and in
 * B a smooth periodic noise with no job on this tile at all — the ground
 * shader (settlementGround.ts) reads B at three scales for patchiness and
 * ragged edges, so the one texture is also the ground's noise source.
 */
function paintGrass(): Uint8ClampedArray<ArrayBuffer> {
  return paint((u, v) => {
    const clump = (fbm(u, v, 8, 8, 131, 3) - 0.5) * 34;
    const grain = (vnoise(u, v, 96, 96, 132) - 0.5) * 26;
    const fine = (vnoise(u, v, 192, 192, 133) - 0.5) * 22;
    const speck = (hash2(Math.floor(u * SIZE), Math.floor(v * SIZE), 134) - 0.5) * 16;
    const shade = 152 + clump + grain + fine + speck;
    const dryN = vnoise(u, v, 64, 64, 135) * 0.55 + fbm(u, v, 6, 6, 136, 2) * 0.45;
    const dry = ramp(0.56, 0.78, dryN);
    const smoothN = clamp01((fbm(u, v, 4, 4, 137, 4) - 0.5) * 2.3 + 0.5);
    return [shade, Math.round(dry * 255), Math.round(smoothN * 255)];
  });
}

export const KIT_PAINTERS = {
  frame: paintFrame,
  frame2: paintFrame2,
  rubble: paintRubble,
  rough: paintRough,
  ashlar: paintAshlar,
  render: paintRender,
  board: paintBoard,
  plank: paintPlank,
  log: paintLog,
  wattle: paintWattle,
  turf: paintTurf,
  tile: paintTile,
  thatch: paintThatch,
  shingle: paintShingle,
  slate: paintSlate,
  cobble: paintCobble,
  dirt: paintDirt,
  grass: paintGrass,
} as const;
export type KitTexture = keyof typeof KIT_PAINTERS;

export const KIT_CORE_KEYS: readonly KitTexture[] = ['frame', 'rubble', 'ashlar', 'render', 'board', 'frame2', 'rough', 'tile', 'thatch', 'shingle', 'slate'];

export function paintKitBatch(keys: readonly KitTexture[]): { keys: KitTexture[]; buffer: ArrayBuffer } {
  const out = new Uint8ClampedArray(keys.length * KIT_TILE_BYTES);
  for (let i = 0; i < keys.length; i++) out.set(KIT_PAINTERS[keys[i]](), i * KIT_TILE_BYTES);
  return { keys: [...keys], buffer: out.buffer };
}
export function unpackKitBatch(buf: ArrayBuffer, keys: readonly KitTexture[]): Map<KitTexture, Uint8ClampedArray<ArrayBuffer>> | null {
  if (buf.byteLength !== keys.length * KIT_TILE_BYTES) return null;
  const out = new Map<KitTexture, Uint8ClampedArray<ArrayBuffer>>();
  for (let i = 0; i < keys.length; i++) out.set(keys[i], new Uint8ClampedArray(buf, i * KIT_TILE_BYTES, KIT_TILE_BYTES));
  return out;
}
