/**
 * Synthetic places for the wild sandbox — heightmaps and layouts shaped the
 * way THE SPIKE CONTRACT says the server will send them (600 x 600 float32 at
 * 1 m, y = 0 at the host's pad, the sea 40-90 m below a cliff), so the
 * renderer can be looked at before the server half exists. Dev only.
 */
import type { WildLayout, XZ } from '../src/world/wild/layout';

const N = 600;
const HALF = (N - 1) / 2;

function hash(x: number, y: number, s: number): number {
  let h = Math.imul(x | 0, 374761393) ^ Math.imul(y | 0, 668265263) ^ Math.imul(s | 0, 2246822519);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}
function vn(x: number, y: number, s: number): number {
  const xi = Math.floor(x);
  const yi = Math.floor(y);
  let fx = x - xi;
  let fy = y - yi;
  fx = fx * fx * (3 - 2 * fx);
  fy = fy * fy * (3 - 2 * fy);
  const a = hash(xi, yi, s);
  const b = hash(xi + 1, yi, s);
  const c = hash(xi, yi + 1, s);
  const d = hash(xi + 1, yi + 1, s);
  return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy;
}
function fbm(x: number, y: number, s: number, oct = 5): number {
  let t = 0;
  let a = 0.5;
  let n = 0;
  let f = 1;
  for (let o = 0; o < oct; o++) {
    t += (vn(x * f, y * f, s + o * 7) - 0.5) * a;
    n += a;
    a *= 0.5;
    f *= 2.03;
  }
  return t / n; // ~ -0.5..0.5
}
const sm = (a: number, b: number, x: number) => {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return t * t * (3 - 2 * t);
};
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;

function grid(fn: (x: number, z: number) => number): Float32Array {
  const d = new Float32Array(N * N);
  for (let j = 0; j < N; j++) for (let i = 0; i < N; i++) d[j * N + i] = fn(i - HALF, j - HALF);
  return d;
}

function segD(px: number, pz: number, a: XZ, b: XZ): number {
  const dx = b[0] - a[0];
  const dz = b[1] - a[1];
  const l2 = dx * dx + dz * dz || 1;
  let t = ((px - a[0]) * dx + (pz - a[1]) * dz) / l2;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(px - a[0] - dx * t, pz - a[1] - dz * t);
}
function lineD(px: number, pz: number, pts: XZ[]): number {
  let d = Infinity;
  for (let i = 0; i + 1 < pts.length; i++) d = Math.min(d, segD(px, pz, pts[i], pts[i + 1]));
  return d;
}

/** Carve a road bed: blend the ground toward the line's own smoothed level. */
function stampRoad(h: Float32Array, pts: XZ[], hw: number): void {
  // sample the ground along the line, smooth it, then pull the corridor to it
  const level = (x: number, z: number) => h[Math.round(z + HALF) * N + Math.round(x + HALF)] ?? 0;
  const prof: { p: XZ; y: number }[] = [];
  for (let i = 0; i + 1 < pts.length; i++) {
    const a = pts[i];
    const b = pts[i + 1];
    const L = Math.hypot(b[0] - a[0], b[1] - a[1]);
    const n = Math.max(1, Math.ceil(L / 4));
    for (let k = 0; k < n; k++) {
      const t = k / n;
      const p: XZ = [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
      if (Math.abs(p[0]) < HALF && Math.abs(p[1]) < HALF) prof.push({ p, y: level(p[0], p[1]) });
    }
  }
  const sm2 = prof.map((q, i) => {
    let s = 0;
    let c = 0;
    for (let k = Math.max(0, i - 6); k <= Math.min(prof.length - 1, i + 6); k++) {
      s += prof[k].y;
      c++;
    }
    return { p: q.p, y: s / c };
  });
  const copy = h.slice();
  for (let j = 0; j < N; j++) {
    for (let i = 0; i < N; i++) {
      const x = i - HALF;
      const z = j - HALF;
      let best = Infinity;
      let y = 0;
      for (const q of sm2) {
        const d = Math.hypot(x - q.p[0], z - q.p[1]);
        if (d < best) {
          best = d;
          y = q.y;
        }
      }
      if (best < hw + 6) {
        const k = 1 - sm(hw, hw + 6, best);
        h[j * N + i] = lerp(copy[j * N + i], y - 0.15 * (1 - sm(0, hw, best)), k);
      }
    }
  }
}

function stampPad(h: Float32Array, cx: number, cz: number, r: number, feather: number, y = 0): void {
  for (let j = 0; j < N; j++) {
    for (let i = 0; i < N; i++) {
      const d = Math.hypot(i - HALF - cx, j - HALF - cz);
      if (d < r + feather) {
        const k = 1 - sm(r, r + feather, d);
        h[j * N + i] = lerp(h[j * N + i], y, k);
      }
    }
  }
}

export interface SynthPlace {
  key: string;
  label: string;
  heights: Float32Array;
  side: number;
  layout: WildLayout;
  /** The payload's terrain.origin / terrain.cell (default: centred, 1 m). */
  origin?: [number, number];
  cell?: number;
  /** Camera poses: eye and look-at as [x, z, h]; h is metres above the
   *  ground there unless the `abs` flag for that end is set (then it is y). */
  poses: Record<string, Pose>;
  /** Set-piece props to lay as the tier would (WildScene.placeSetPiece). */
  props?: { name: string; x: number; z: number; yaw: number }[];
}

export interface Pose {
  from: [number, number, number];
  to: [number, number, number];
  fromAbs?: boolean;
  toAbs?: boolean;
  fov?: number;
}

// ---------------------------------------------------------------------------
// 1. Cliffs + Lighthouse
// ---------------------------------------------------------------------------

function cliffs(): SynthPlace {
  const SEA = -58;
  // the cliff-top edge: a headland under the lighthouse, a cove to the east
  const edgeZ = (x: number) => 34 + 0.0011 * x * x + 7 * Math.sin(x / 41) + 3 * Math.sin(x / 13 + 1) + 26 * Math.exp(-((x - 165) * (x - 165)) / (2 * 30 * 30));
  const h = grid((x, z) => {
    const ez = edgeZ(x);
    const inland = ez - z; // > 0 on the land
    // the downs: rising inland, rolling
    let land = 0.6 + Math.max(0, -z - 10) * 0.055 + fbm(x / 160, z / 160, 3) * 18 + fbm(x / 45, z / 45, 5) * 3;
    // the land dips a little toward the edge
    land -= (1 - sm(0, 25, inland)) * 1.5;
    if (inland >= 0) return land;
    // the face: sheer, with a ledge or two, then a talus apron to the sea
    const out = -inland; // metres seaward of the edge
    const ledge = fbm(x / 30, 0.5, 9) * 6;
    const face = land - (land - (SEA + 8 + ledge)) * sm(0, 4.5 + fbm(x / 20, 1, 11) * 4, out);
    const talus = SEA + 8 + ledge - (out - 5) * 0.75;
    const seabed = SEA - 4 - Math.min(26, (out - 18) * 0.22) + fbm(x / 50, z / 50, 13) * 3;
    let y = out < 5 ? face : Math.max(seabed, talus);
    // the cove: a shingle beach at the foot
    const cove = Math.exp(-((x - 165) * (x - 165)) / (2 * 22 * 22));
    if (cove > 0.05 && out > 4) {
      const beach = SEA + 3.2 - (out - 6) * 0.13;
      y = lerp(y, Math.max(beach, seabed), cove * sm(4, 9, out));
    }
    return y;
  });
  const road: XZ[] = [[-300, -262], [-232, -205], [-170, -150], [-112, -104], [-60, -62], [-26, -30], [-6, -12], [0, -4]];
  stampRoad(h, road, 1.6);
  stampPad(h, 0, 6, 13, 7, 0);
  const lm: NonNullable<WildLayout['landmark']> = {
    kind: 'Lighthouse',
    yaw: 0,
    door: [0, 0.6],
    door_dir: [0, -1],
    footprint: Array.from({ length: 24 }, (_, i) => [Math.cos((i / 24) * Math.PI * 2) * 5.4, 6 + Math.sin((i / 24) * Math.PI * 2) * 5.4] as XZ),
    pad_y: 0,
    material: 'stone',
    massing: [
      { shape: 'tower', x: 0, z: 6, w: 10.8, d: 10.8, h: 13.6, yaw: 0, roof: 'gallery', r_base: 5.4, r_top: 4.2, deck_y: 13.6, deck_r: 5.4, parapet: 1.1, lantern_r: 1.75, lantern_h: 3.0, cap_h: 2.8, h_total: 19.4 },
    ],
  };
  const layout: WildLayout = {
    version: 1,
    biome: 'cliffs',
    kind: 'cliffs',
    center: [0, 0],
    heart: 90,
    sea_level: SEA,
    roads: [{ cls: 'track', w: 3.0, pts: road }],
    paths: [
      { w: 1.1, pts: [[0, 1], [6, 16], [12, 30], [16, 38]] },
      { w: 0.9, pts: [[-6, 2], [-22, 0], [-34, -6]] },
      { w: 0.8, pts: [[3, 1], [40, 22], [90, 40], [140, 52], [158, 58]] },
    ],
    water: [{ kind: 'sea', level: SEA, poly: null, line: null, width: null, flow: null }],
    cliff: Array.from({ length: 121 }, (_, i) => {
      const x = -300 + i * 5;
      return [x, edgeZ(x)] as XZ;
    }),
    stands: [
      { species: 'bush', x: -48, z: -40, r: 9, density: 0.7 },
      { species: 'bush', x: -90, z: -70, r: 12, density: 0.6 },
      { species: 'bush', x: 60, z: -20, r: 10, density: 0.5 },
      { species: 'pine', x: -170, z: -210, r: 40, density: 0.6 },
      { species: 'birch', x: 120, z: -150, r: 30, density: 0.5 },
      { species: 'dead', x: -64, z: -30, r: 6, density: 0.4 },
    ],
    rocks: [
      { x: 30, z: 33, r: 2.4, h: 1.6 },
      { x: 36, z: 31, r: 1.4, h: 0.9 },
      { x: -40, z: 30, r: 3.2, h: 2.1 },
      { x: -72, z: 32, r: 1.8, h: 1.1 },
      { x: 92, z: 38, r: 2.6, h: 1.8 },
      { x: -18, z: -36, r: 1.2, h: 0.7 },
    ],
    landmark: lm,
    silhouettes: [
      { kind: 'castle', bearing_deg: 305, dist_m: 2600 },
      { kind: 'village', bearing_deg: 35, dist_m: 1700 },
    ],
    cover: { grass: 0.95, bracken: 0.25, heather: 0.45, marram: 0, reed: 0 },
  };
  return {
    key: 'cliffs',
    label: 'Cliffs + Lighthouse',
    heights: h,
    side: N,
    layout,
    poses: {
      wide: { from: [-95, -75, 45], to: [0, 10, 8] },
      approach: { from: [-30, -34, 1.7], to: [0, 5, 10], fov: 0.95 },
      edge: { from: [38, 27, 2.2], to: [105, 62, -52], toAbs: true },
      cove: { from: [118, 150, -18], fromAbs: true, to: [150, 62, -44], toAbs: true },
      sea: { from: [70, 170, -36], fromAbs: true, to: [0, 8, 6], toAbs: true },
    },
  };
}

// ---------------------------------------------------------------------------
// 2. Forest + Hunter's Cabin
// ---------------------------------------------------------------------------

function forest(): SynthPlace {
  const streamX = (z: number) => 58 + 14 * Math.sin(z / 47) + 6 * Math.sin(z / 17);
  const h = grid((x, z) => {
    let y = fbm(x / 140, z / 140, 21) * 22 + fbm(x / 40, z / 40, 23) * 3;
    // the stream's little valley
    const d = Math.abs(x - streamX(z));
    y -= (1 - sm(3, 30, d)) * 4.5;
    y -= (1 - sm(1.2, 3.2, d)) * 1.2;
    return y + 1.5;
  });
  const road: XZ[] = [[-300, -40], [-200, -46], [-110, -34], [-40, -28], [20, -34], [58, -36], [110, -48], [200, -40], [300, -52]];
  stampRoad(h, road, 1.9);
  stampPad(h, 0, 6, 9, 10, 0);
  // the ford: the stream bed rises to cross the road
  const sl = [] as XZ[];
  for (let z = -300; z <= 300; z += 6) sl.push([streamX(z), z]);
  const stands: WildLayout['stands'] = [];
  // tile the map with stands, leaving the clearing and the road corridor
  for (let j = -5; j <= 5; j++) {
    for (let i = -5; i <= 5; i++) {
      const x = i * 56 + (hash(i, j, 1) - 0.5) * 30;
      const z = j * 56 + (hash(i, j, 2) - 0.5) * 30;
      if (Math.hypot(x, z - 8) < 52) continue;
      if (lineD(x, z, road) < 22) continue;
      const r = hash(i, j, 3);
      const dist = Math.hypot(x, z);
      const species = (dist < 140 ? ['oak', 'oak', 'birch', 'lime', 'oak', 'pine', 'dead'] : ['oak', 'spruce', 'pine', 'birch', 'fir', 'spruce'])[Math.floor(r * (dist < 140 ? 7 : 6))] as WildLayout['stands'][number]['species'];
      stands.push({ species, x, z, r: 30 + hash(i, j, 4) * 14, density: species === 'dead' ? 0.35 : 0.65 + hash(i, j, 5) * 0.3 });
    }
  }
  stands.push({ species: 'birch', x: -30, z: 40, r: 14, density: 0.7 });
  stands.push({ species: 'bush', x: 24, z: -12, r: 8, density: 0.6 });
  stands.push({ species: 'dead', x: -36, z: -6, r: 5, density: 0.5 });
  const layout: WildLayout = {
    version: 1,
    biome: 'forest',
    kind: 'forest',
    center: [0, 0],
    heart: 90,
    sea_level: null,
    roads: [{ cls: 'local', w: 3.6, pts: road }],
    paths: [
      { w: 1.2, pts: [[0, 1], [-2, -10], [-8, -22], [-12, -29]] },
      { w: 0.9, pts: [[3, 2], [16, 8], [30, 12], [50, 14]] },
    ],
    water: [{ kind: 'river', level: -2.4, poly: null, line: sl, width: 4.5, flow: [0, 1] }],
    cliff: null,
    stands,
    rocks: [
      { x: -22, z: 22, r: 1.6, h: 1.0 },
      { x: 34, z: 30, r: 2.2, h: 1.4 },
      { x: 12, z: -60, r: 1.1, h: 0.7 },
    ],
    landmark: {
      kind: "Hunter's Cabin",
      yaw: 0,
      door: [0, 1.5],
      door_dir: [0, -1],
      footprint: [[-3.75, 1.5], [6.0, 1.5], [6.0, 10.5], [-3.75, 10.5]],
      pad_y: 0,
      material: 'timber',
      massing: [
        { shape: 'box', x: 0, z: 6, w: 7.5, d: 9, h: 4.6, yaw: 0, roof: 'thatch', ridge: 'd' },
        { shape: 'lean_to', x: 6.0, z: 6, w: 4.5, d: 9, h: 3.5, yaw: 0, roof: 'thatch', h_low: 2.3, low_dir: [1, 0] },
      ],
    },
    silhouettes: [],
    cover: { grass: 0.65, bracken: 0.85, heather: 0.1, marram: 0, reed: 0.6 },
  };
  return {
    key: 'forest',
    label: "Forest + Hunter's Cabin",
    heights: h,
    side: N,
    layout,
    poses: {
      wide: { from: [-42, -62, 30], to: [0, 6, 3] },
      approach: { from: [-16, -31, 1.7], to: [0, 6, 2.6], fov: 0.95 },
      ford: { from: [36, -52, 1.8], to: [60, -36, 0.4] },
      deep: { from: [-70, 70, 1.7], to: [-100, 100, 5] },
    },
  };
}

// ---------------------------------------------------------------------------
// 3. Hills + Shepherd's Hut
// ---------------------------------------------------------------------------

function hills(): SynthPlace {
  // a valley running SW-NE below the hut, hills rising behind it
  const valley = (x: number, z: number) => (x + z) / Math.SQRT2; // across the valley axis
  const streamC = (x: number, z: number) => valley(x, z) - 60 - 12 * Math.sin((x - z) / 70);
  const h = grid((x, z) => {
    const v = valley(x, z);
    // the valley floor sits ~28 m below the hut; the fell rises to +60
    let y = 0;
    y += -28 * (1 - sm(-30, 110, -v + 40)) + 0; // slope down toward +v (south-east)
    y += Math.max(0, -v - 10) * 0.22; // rising behind the hut
    y += fbm(x / 120, z / 120, 31) * 30 + fbm(x / 36, z / 36, 33) * 4;
    // hill tops (tors)
    y += 18 * Math.exp(-((x + 150) ** 2 + (z + 110) ** 2) / (2 * 60 * 60));
    y += 24 * Math.exp(-((x - 60) ** 2 + (z + 210) ** 2) / (2 * 70 * 70));
    const d = Math.abs(streamC(x, z));
    y -= (1 - sm(1.5, 7, d)) * 1.6;
    return y;
  });
  const road: XZ[] = [[300, 140], [200, 120], [120, 92], [70, 58], [30, 22], [6, 4], [0, -2]];
  stampRoad(h, road, 1.4);
  stampPad(h, 0, 5, 8, 9, 0);
  // the stream's line (sampled along the valley)
  const sl: XZ[] = [];
  for (let t = -420; t <= 420; t += 8) {
    // walk along the valley axis direction (1,-1)/sqrt2 offset 60 across
    const ax = (t + 60) / Math.SQRT2;
    const az = (-t + 60) / Math.SQRT2;
    // nudge onto the meander
    const off = 12 * Math.sin((ax - az) / 70);
    sl.push([ax + off / Math.SQRT2, az + off / Math.SQRT2]);
  }
  let streamLevel = 0;
  {
    // the ground at the stream where the road meets it
    const at = (x: number, z: number) => h[Math.round(z + HALF) * N + Math.round(x + HALF)];
    streamLevel = at(sl[52][0], sl[52][1]) + 0.25;
  }
  const layout: WildLayout = {
    version: 1,
    biome: 'hills',
    kind: 'hills',
    center: [0, 0],
    heart: 90,
    sea_level: null,
    roads: [{ cls: 'track', w: 2.6, pts: road }],
    paths: [
      { w: 0.9, pts: [[0, 1], [-14, 6], [-22, 14]] },
      { w: 0.7, pts: [[2, 1], [-20, -30], [-60, -70], [-120, -104]] },
    ],
    water: [{ kind: 'river', level: streamLevel, poly: null, line: sl, width: 3.2, flow: [0.7, -0.7] }],
    cliff: null,
    stands: [
      { species: 'bush', x: -40, z: 26, r: 10, density: 0.5 },
      { species: 'bush', x: 46, z: 50, r: 12, density: 0.45 },
      { species: 'birch', x: 110, z: 160, r: 30, density: 0.55 },
      { species: 'oak', x: 160, z: 210, r: 40, density: 0.6 },
      { species: 'dead', x: 28, z: -26, r: 5, density: 0.5 },
      { species: 'pine', x: -230, z: 60, r: 36, density: 0.5 },
    ],
    rocks: [
      { x: -150, z: -110, r: 6, h: 4.5 },
      { x: -143, z: -102, r: 3.5, h: 2.6 },
      { x: -158, z: -118, r: 3, h: 2 },
      { x: 60, z: -210, r: 7, h: 5 },
      { x: 52, z: -202, r: 4, h: 3 },
      { x: -30, z: -40, r: 1.6, h: 1 },
      { x: 18, z: -20, r: 1.2, h: 0.8 },
      { x: -64, z: -12, r: 2.2, h: 1.4 },
    ],
    landmark: {
      kind: "Shepherd's Hut",
      yaw: 0,
      door: [0, 1.75],
      door_dir: [0, -1],
      footprint: [[-2.75, 1.75], [2.75, 1.75], [2.75, 8.25], [-2.75, 8.25]],
      pad_y: 0,
      material: 'rubble',
      massing: [{ shape: 'box', x: 0, z: 5, w: 5.5, d: 6.5, h: 2.5, yaw: 0, roof: 'turf', ridge: 'd' }],
    },
    silhouettes: [{ kind: 'village', bearing_deg: 120, dist_m: 2200 }],
    cover: { grass: 0.85, bracken: 0.6, heather: 0.75, marram: 0, reed: 0.3 },
  };
  return {
    key: 'hills',
    label: "Hills + Shepherd's Hut",
    heights: h,
    side: N,
    layout,
    poses: {
      wide: { from: [92, 110, 42], to: [0, 5, 2] },
      approach: { from: [34, 31, 1.7], to: [0, 5, 1.6], fov: 0.95 },
      valley: { from: [-50, -40, 8], to: [130, 150, 0] },
      tor: { from: [-112, -62, 2.5], to: [-150, -110, 3] },
    },
  };
}

export const PLACES: Record<string, () => SynthPlace> = { cliffs, forest, hills, stacks, strand, pans, bog, braided };

// ---------------------------------------------------------------------------
// S1 WATER: places for the set-pieces, the rock kinds and the forms
// ---------------------------------------------------------------------------

/** Carve a pool or lake: level = ground - 0.25 at its centre, `dep` deep, a soft rim. Returns its outline. */
function carvePool(h: Float32Array, cx: number, cz: number, pr: number, dep: number, seed: number): { level: number; poly: XZ[] } {
  const g0 = h[Math.round(cz + HALF) * N + Math.round(cx + HALF)];
  const level = g0 - 0.25;
  for (let j = 0; j < N; j++) {
    for (let i = 0; i < N; i++) {
      const d = Math.hypot(i - HALF - cx, j - HALF - cz);
      const k = j * N + i;
      if (d < pr) h[k] = Math.min(h[k], level - dep * (1 - (d / pr) ** 2));
      else if (d < pr + 4) h[k] = Math.min(h[k], level + 0.05 + (h[k] - level - 0.05) * sm(pr, pr + 4, d));
    }
  }
  const poly: XZ[] = [];
  for (let a = 0; a < 18; a++) {
    const th = (2 * Math.PI * a) / 18;
    const rr = pr * (0.92 + 0.08 * hash(a, seed, 77));
    poly.push([cx + rr * Math.cos(th), cz + rr * Math.sin(th)]);
  }
  return { level, poly };
}

/** Cut a channel along a line: `depth` under the ground there, `w` wide, soft banks. */
function carveChannel(h: Float32Array, line: XZ[], w: number, depth: number): void {
  const copy = h.slice();
  for (let j = 0; j < N; j++) {
    for (let i = 0; i < N; i++) {
      const x = i - HALF;
      const z = j - HALF;
      const d = lineD(x, z, line);
      if (d < w / 2 + 3) h[j * N + i] = copy[j * N + i] - depth * (1 - sm(w / 2 - 0.5, w / 2 + 3, d));
    }
  }
}

/** Cliffs again, with SEA STACKS and rock SHELVES off the foot (rock kinds; spray). */
function stacks(): SynthPlace {
  const p = cliffs();
  const L = p.layout;
  const edgeAt = (x: number) => {
    let best = L.cliff![0];
    for (const q of L.cliff!) if (Math.abs(q[0] - x) < Math.abs(best[0] - x)) best = q;
    return best[1];
  };
  L.rocks = [
    ...L.rocks,
    { x: 62, z: edgeAt(62) + 48, r: 6.5, h: 22, kind: 'stack' },
    { x: 100, z: edgeAt(100) + 40, r: 4.2, h: 13, kind: 'stack' },
    { x: -55, z: edgeAt(-55) + 58, r: 8.5, h: 26, kind: 'stack' },
    { x: 182, z: edgeAt(182) + 26, r: 10, h: 1.2, kind: 'shelf' },
    { x: 140, z: edgeAt(140) + 22, r: 6, h: 0.8, kind: 'shelf' },
  ];
  L.form = 'headland';
  const SEA = L.sea_level!;
  p.key = 'stacks';
  p.label = 'Cliffs + sea stacks (S1)';
  p.poses = {
    stacks: { from: [10, 150, SEA + 14], fromAbs: true, to: [62, edgeAt(62) + 48, SEA + 9], toAbs: true, fov: 0.9 },
    top: { from: [40, edgeAt(40) - 4, 2.2], to: [70, edgeAt(70) + 48, SEA + 12], toAbs: true, fov: 0.95 },
    shelf: { from: [150, 120, SEA + 6], fromAbs: true, to: [182, edgeAt(182) + 26, SEA + 1], toAbs: true },
    big: { from: [-5, edgeAt(-55) + 120, SEA + 9], fromAbs: true, to: [-55, edgeAt(-55) + 58, SEA + 11], toAbs: true, fov: 0.85 },
    near: { from: [78, edgeAt(62) + 82, SEA + 3], fromAbs: true, to: [62, edgeAt(62) + 48, SEA + 8], toAbs: true, fov: 0.95 },
  };
  return p;
}

/** A beach: a WRECK on the sand, a boat drawn up, a net rack, a stream running out across the strand. */
function strand(): SynthPlace {
  const SEA = -1.0;
  const shoreZ = (x: number) => 30 + 6 * Math.sin(x / 70);
  const h = grid((x, z) => {
    const d = z - shoreZ(x); // > 0 seaward
    const land = 2.2 + Math.max(0, -d - 40) * 0.04 + fbm(x / 90, z / 90, 31) * 3 + fbm(x / 20, z / 20, 33) * 0.5;
    const beach = 1.6 - (d + 40) * 0.055;
    const bed = SEA - 0.3 - Math.max(0, d - 10) * 0.09 + fbm(x / 40, z / 40, 35) * 0.6;
    let y = lerp(land, Math.max(beach, bed), sm(-55, -40, d));
    // dunes behind the strand
    if (d < -35 && d > -90) y += sm(-90, -60, d) * (1 - sm(-45, -35, d)) * (2.5 + fbm(x / 25, z / 25, 37) * 3);
    return y;
  });
  const road: XZ[] = [[-300, -200], [-180, -140], [-80, -90], [-20, -40], [0, -6]];
  stampRoad(h, road, 1.6);
  stampPad(h, 0, 0, 9, 8, 0.8);
  // the stream: down from the land, across the sand to the sea
  const stream: XZ[] = [];
  for (let z = -300; z <= 70; z += 6) stream.push([70 + 9 * Math.sin(z / 37), z]);
  carveChannel(h, stream, 4, 0.55);
  const L: WildLayout = {
    version: 1,
    biome: 'Beach',
    kind: 'Shipwreck',
    center: [0, 0],
    heart: 90,
    sea_level: SEA,
    roads: [{ cls: 'track', w: 3, pts: road }],
    paths: [],
    water: [
      { kind: 'sea', level: SEA, poly: null, line: null, width: null, flow: null },
      { kind: 'river', level: 1.6, poly: null, line: stream, width: 4, flow: [0, 1] },
    ],
    cliff: null,
    stands: [{ species: 'bush', x: -70, z: -80, r: 12, density: 0.5 }],
    rocks: [
      { x: -68, z: shoreZ(-68) + 4, r: 8, h: 0.9, kind: 'shelf' },
      { x: -95, z: shoreZ(-95) + 10, r: 6, h: 0.7, kind: 'shelf' },
      { x: 30, z: shoreZ(30) + 95, r: 5, h: 15, kind: 'stack' },
    ],
    landmark: null,
    silhouettes: [{ kind: 'village', bearing_deg: 300, dist_m: 1800 }],
    cover: { grass: 0.6, bracken: 0, heather: 0.1, marram: 0.8, reed: 0.2 },
    water_bearing: 180,
    site: { kind: 'Shipwreck', pad_r: 9, clear_r: 14 },
    form: 'stream_mouth',
  };
  return {
    key: 'strand',
    label: 'Beach + Shipwreck (S1)',
    heights: h,
    side: N,
    layout: L,
    props: [
      { name: 'Wreck Ribs', x: 4, z: shoreZ(4) - 7, yaw: 0.4 },
      { name: 'Rowing Boat', x: -24, z: shoreZ(-24) - 9, yaw: 1.1 },
      { name: 'Drying Rack', x: -30, z: shoreZ(-30) - 22, yaw: 0.3 },
    ],
    poses: {
      wide: { from: [-40, -30, 14], to: [2, 20, 1] },
      wreck: { from: [-12, shoreZ(-12) - 18, 1.8], to: [4, shoreZ(4) - 6, 1.2] },
      hull: { from: [16, shoreZ(16) + 2, 2.4], to: [3, shoreZ(3) - 7, 1.0] },
      boat: { from: [-34, shoreZ(-34) - 15, 1.8], to: [-26, shoreZ(-26) - 12, 0.5] },
      stream: { from: [40, -20, 6], to: [70, 40, 0] },
      sea: { from: [20, 120, 6], fromAbs: true, to: [0, 20, 1] },
    },
  };
}

/** A salt-marsh shore with SALT PANS, creeks, a lagoon behind a shingle ridge. */
function pans(): SynthPlace {
  const SEA = -0.8;
  const h = grid((x, z) => {
    let y = 0.6 + fbm(x / 80, z / 80, 41) * 0.8 + fbm(x / 15, z / 15, 43) * 0.15;
    // the mudflats falling to the sea in the south
    y -= sm(40, 110, z) * 2.4;
    if (z > 110) y = SEA - 0.4 - (z - 110) * 0.05;
    // a shingle ridge with a lagoon behind it, to the east
    const ridge = Math.exp(-((z - 95) ** 2) / (2 * 4 * 4)) * sm(60, 90, x) * 2.2;
    return y + ridge;
  });
  stampPad(h, 0, 0, 10, 8, 0.4);
  const lagoon = carvePool(h, 150, 70, 30, 1.4, 5);
  const creekA: XZ[] = [];
  const creekB: XZ[] = [];
  for (let z = 30; z <= 140; z += 4) {
    creekA.push([-60 + 14 * Math.sin(z / 19), z]);
    creekB.push([-130 + 10 * Math.sin(z / 13 + 1), z]);
  }
  carveChannel(h, creekA, 3, 0.6);
  carveChannel(h, creekB, 2.4, 0.5);
  const road: XZ[] = [[-200, -300], [-120, -180], [-40, -60], [0, -8]];
  stampRoad(h, road, 1.6);
  const L: WildLayout = {
    version: 1,
    biome: 'Coastline',
    kind: 'Salt Pans',
    center: [0, 0],
    heart: 90,
    sea_level: SEA,
    roads: [{ cls: 'track', w: 3, pts: road }],
    paths: [],
    water: [
      { kind: 'sea', level: SEA, poly: null, line: null, width: null, flow: null },
      { kind: 'lake', level: lagoon.level, poly: lagoon.poly, line: null, width: null, flow: null },
      { kind: 'river', level: 0.3, poly: null, line: creekA, width: 3, flow: [0, 1] },
      { kind: 'river', level: 0.3, poly: null, line: creekB, width: 2.4, flow: [0, 1] },
    ],
    cliff: null,
    stands: [],
    rocks: [],
    landmark: null,
    silhouettes: [],
    cover: { grass: 0.8, bracken: 0, heather: 0.1, marram: 0.2, reed: 0.5 },
    water_bearing: 180,
    site: { kind: 'Salt Pans', pad_r: 10, clear_r: 15 },
    form: 'salt_marsh',
    lake_shore: 'reed',
  };
  return {
    key: 'pans',
    label: 'Salt marsh + Salt Pans (S1)',
    heights: h,
    side: N,
    layout: L,
    props: [
      { name: 'Salt Pan', x: 9, z: 8, yaw: 0 },
      { name: 'Salt Pan', x: 13.5, z: 3, yaw: 0 },
      { name: 'Salt Pan', x: 4, z: 12, yaw: 0 },
      { name: 'Salt Pan', x: -6, z: 10.5, yaw: 0 },
    ],
    poses: {
      pans: { from: [-4, -8, 2.2], to: [9, 9, 0.2], fov: 0.9 },
      high: { from: [-18, -22, 12], to: [6, 8, 0] },
      creeks: { from: [-40, 10, 5], to: [-80, 100, 0] },
      lagoon: { from: [110, 30, 4], to: [150, 70, 0] },
    },
  };
}

/** Open fen: dark POOLS with reed margins, PEAT stacks and the banks they were cut from, a mere with a reed bed. */
function bog(): SynthPlace {
  const h = grid((x, z) => 0.3 + fbm(x / 70, z / 70, 51) * 1.2 + fbm(x / 12, z / 12, 53) * 0.12);
  stampPad(h, 0, 0, 12, 8, 0.3);
  const pools: { level: number; poly: XZ[] }[] = [];
  const spots: [number, number, number][] = [[38, 14, 7], [-30, 34, 9], [52, -40, 6], [-60, -26, 12], [90, 40, 10], [20, 70, 8], [-100, 70, 14], [130, -60, 9], [-20, -75, 7]];
  spots.forEach(([x, z, r], i) => pools.push(carvePool(h, x, z, r, 0.7 + (i % 3) * 0.25, i)));
  const mere = carvePool(h, -150, -120, 45, 2.2, 99);
  const road: XZ[] = [[300, -260], [200, -170], [110, -80], [40, -24], [0, -4]];
  stampRoad(h, road, 1.6);
  const L: WildLayout = {
    version: 1,
    biome: 'Wetlands',
    kind: 'Peat Bog',
    center: [0, 0],
    heart: 90,
    sea_level: null,
    roads: [{ cls: 'track', w: 3, pts: road }],
    paths: [],
    water: [
      ...pools.map((p) => ({ kind: 'fen' as const, level: p.level, poly: p.poly, line: null, width: null, flow: null })),
      { kind: 'lake', level: mere.level, poly: mere.poly, line: null, width: null, flow: null },
    ],
    cliff: null,
    stands: [
      { species: 'dead', x: -80, z: 10, r: 14, density: 0.4 },
      { species: 'birch', x: 120, z: 90, r: 22, density: 0.5 },
    ],
    rocks: [],
    landmark: null,
    silhouettes: [],
    cover: { grass: 0.6, bracken: 0, heather: 0.4, marram: 0, reed: 0.8 },
    site: { kind: 'Peat Bog', pad_r: 12, clear_r: 16 },
    form: 'fen',
    lake_shore: 'reed',
  };
  return {
    key: 'bog',
    label: 'Wetlands + Peat Bog (S1)',
    heights: h,
    side: N,
    layout: L,
    props: [
      { name: 'Peat Stack', x: 8, z: 4, yaw: 0.3 },
      { name: 'Peat Stack', x: -9, z: 6, yaw: 1.4 },
      { name: 'Peat Stack', x: 3, z: -11, yaw: 2.2 },
      { name: 'Peat Stack', x: 12, z: -6, yaw: 0.8 },
    ],
    poses: {
      wide: { from: [-35, -40, 12], to: [5, 5, 0] },
      stacks: { from: [-6, -14, 1.8], to: [6, 2, 0.8], fov: 0.95 },
      pools: { from: [10, -6, 1.8], to: [38, 14, 0] },
      mere: { from: [-100, -80, 3], to: [-150, -120, 0] },
    },
  };
}

/** A braided river: GRAVEL BARS (shelf rocks in the river), an oxbow lake with a STONY shore. */
function braided(): SynthPlace {
  const riverZ = (x: number) => 50 + 22 * Math.sin(x / 90);
  const line: XZ[] = [];
  for (let x = -300; x <= 300; x += 6) line.push([x, riverZ(x)]);
  const h = grid((x, z) => 1.0 + fbm(x / 90, z / 90, 61) * 1.4 + fbm(x / 20, z / 20, 63) * 0.2);
  carveChannel(h, line, 32, 1.6);
  stampPad(h, 0, 0, 10, 8, 1.0);
  const ox = carvePool(h, -60, -95, 24, 1.6, 7);
  const LV = -0.2;
  const bars: WildLayout['rocks'] = [];
  for (let k = 0; k < 7; k++) {
    const x = -140 + k * 45 + (hash(k, 1, 9) - 0.5) * 20;
    bars.push({ x, z: riverZ(x) + (hash(k, 2, 9) - 0.5) * 16, r: 4 + hash(k, 3, 9) * 5, h: 0.3 + hash(k, 4, 9) * 0.5, kind: 'shelf' });
  }
  const road: XZ[] = [[-300, -150], [-150, -90], [-50, -30], [0, -6]];
  stampRoad(h, road, 1.6);
  const L: WildLayout = {
    version: 1,
    biome: 'Riverbank',
    kind: 'Riverbank',
    center: [0, 0],
    heart: 90,
    sea_level: null,
    roads: [{ cls: 'track', w: 3, pts: road }],
    paths: [],
    water: [
      { kind: 'river', level: LV, poly: null, line, width: 28, flow: [1, 0] },
      { kind: 'lake', level: ox.level, poly: ox.poly, line: null, width: null, flow: null },
    ],
    cliff: null,
    stands: [
      { species: 'birch', x: 80, z: -40, r: 20, density: 0.6 },
      { species: 'oak', x: -120, z: -10, r: 25, density: 0.5 },
    ],
    rocks: bars,
    landmark: null,
    silhouettes: [],
    cover: { grass: 0.9, bracken: 0.2, heather: 0, marram: 0, reed: 0.5 },
    form: 'braided',
    lake_shore: 'stony',
  };
  return {
    key: 'braided',
    label: 'Riverbank, braided (S1)',
    heights: h,
    side: N,
    layout: L,
    poses: {
      river: { from: [-20, 12, 6], to: [20, 52, 0] },
      bars: { from: [-60, 20, 3], to: [-50, 50, 0] },
      oxbow: { from: [-30, -60, 2], to: [-60, -95, 0] },
    },
  };
}

// ---------------------------------------------------------------------------
// S2 HIGH GROUND: a mountainside with a mine, a quarry, a griffon's crag
// (the server's S2 kinds' contract, before the server half lands)
// ---------------------------------------------------------------------------

/** A mountainside rising to the north (-z): a steady climb, spurs and gullies, crag bands, a level shoulder. */
function mountainGround(seed: number): Float32Array {
  return grid((x, z) => {
    const R = Math.hypot(x, z);
    const S = -z; // up the fall line
    let y = 0.16 * S * sm(30, 80, R) + 0.04 * S;
    y += 11 * Math.sin(x / 38 + fbm(x / 200, z / 200, seed) * 3) * sm(50, 130, R);
    // two broken crag bands, 9-12 m, with their scree fans below
    for (const [s0, hc] of [[120, 11], [-150, 9]] as const) {
      const sc = s0 + 10 * fbm(x / 120, 0.3, seed + 3);
      const mask = sm(0.0, 0.25, fbm(x / 80, s0, seed + 5) + 0.12) * sm(70, 100, R);
      const dS = S - sc;
      y += hc * mask * sm(0, 4.5, dS);
      if (dS < 0 && dS > -28) y += 0.22 * hc * mask * Math.sin(Math.PI * ((dS + 28) / 28) ** 0.8);
    }
    y += fbm(x / 40, z / 40, seed + 7) * 2.5;
    return y;
  });
}

function mine(): SynthPlace {
  const h = mountainGround(301);
  // the adit's face: a 6 m step in the hillside north of the pithead
  for (let j = 0; j < N; j++) {
    for (let i = 0; i < N; i++) {
      const x = i - HALF;
      const z = j - HALF;
      if (Math.abs(x) < 26 && z < -26 && z > -60) {
        const k = 1 - sm(14, 26, Math.abs(x));
        h[j * N + i] += k * 6.5 * sm(-28, -32, z) * (1 - sm(-50, -60, z) * 0);
      }
    }
  }
  stampPad(h, 0, 0, 18, 10, 0);
  stampPad(h, 0, -27, 6, 4, 0);
  const road: XZ[] = [[40, 300], [30, 200], [10, 120], [18, 60], [6, 20], [0, 8]];
  stampRoad(h, road, 1.6);
  const L: WildLayout = {
    version: 1,
    biome: 'Mountainside',
    kind: 'Mine Shaft',
    center: [0, 0],
    heart: 90,
    sea_level: null,
    roads: [{ cls: 'track', w: 3, pts: road }],
    paths: [{ w: 1.2, pts: [[0, 2], [0, -14], [0, -26]], to: 'adit' }],
    water: [],
    cliff: null,
    stands: [{ species: 'spruce', x: 70, z: 60, r: 16, density: 0.6 }],
    rocks: [
      { x: 16, z: -20, r: 7, h: 2.6, kind: 'spoil' },
      { x: -60, z: -130, r: 4, h: 2, kind: 'talus' },
    ],
    landmark: {
      kind: 'Mine Shaft',
      yaw: 0,
      door: [0, -27.2],
      door_dir: [0, 1],
      footprint: [[-12, -6], [12, -6], [12, 10], [-12, 10]],
      pad_y: 0,
      material: 'timber',
      massing: [
        { shape: 'box', x: 8, z: 4, w: 6, d: 4.5, h: 2.6, yaw: 0, roof: 'slate' },
        { shape: 'headframe', x: -7, z: 0, w: 4.4, d: 4.4, h: 10.5, yaw: 0, roof: 'none' },
        { shape: 'adit', x: 0, z: -28.4, w: 2.4, d: 6, h: 2.4, depth: 6, yaw: 180, roof: 'none' },
      ],
    },
    silhouettes: [{ kind: 'mountains', bearing_deg: 350, dist_m: 2600 }],
    cover: { grass: 0.7, bracken: 0.2, heather: 0.5, marram: 0, reed: 0 },
    snow_line: 30,
  };
  return {
    key: 'mine',
    label: 'Mountainside + Mine Shaft (S2)',
    heights: h,
    side: N,
    layout: L,
    poses: {
      wide: { from: [60, 90, 30], to: [0, -20, 4] },
      approach: { from: [14, 40, 1.7], to: [-4, -6, 4], fov: 0.95 },
      adit: { from: [4, -14, 1.7], to: [0, -28, 1.6] },
      mountain: { from: [10, 60, 3], to: [0, -200, 30] },
    },
  };
}

function quarry(): SynthPlace {
  const h = grid((x, z) => 2 + 0.05 * -z + fbm(x / 70, z / 70, 401) * 8);
  stampPad(h, 0, 0, 17, 8, 0);
  // the stepped face to the north: 3 tiers, 4 m risers, 5 m benches, 30 m wide
  const face = { bearing: 0, w: 30, tiers: 3, tier_h: 4, tier_d: 5 };
  for (let j = 0; j < N; j++) {
    for (let i = 0; i < N; i++) {
      const x = i - HALF;
      const z = j - HALF;
      const s = -z;
      const k = 1 - sm(face.w / 2, face.w / 2 + 6, Math.abs(x));
      if (s < 12) continue;
      let step = 0;
      for (let t = 0; t < face.tiers; t++) step += face.tier_h * sm(12 + t * face.tier_d, 12.6 + t * face.tier_d, s);
      const natural = h[j * N + i];
      h[j * N + i] = Math.max(natural * (1 - k), Math.max(natural, step) * k + natural * (1 - k) * 0) * 1;
      if (k > 0) h[j * N + i] = natural * (1 - k) + step * k + Math.max(0, natural - step) * k * sm(12 + face.tiers * face.tier_d, 40, s);
    }
  }
  const road: XZ[] = [[-20, 300], [-10, 160], [0, 60], [0, 10]];
  stampRoad(h, road, 1.5);
  const L: WildLayout = {
    version: 1,
    biome: 'Foothills',
    kind: 'Quarry',
    center: [0, 0],
    heart: 90,
    sea_level: null,
    roads: [{ cls: 'track', w: 3, pts: road }],
    paths: [],
    water: [],
    cliff: null,
    stands: [{ species: 'pine', x: -80, z: -40, r: 20, density: 0.5 }],
    rocks: [],
    landmark: null,
    silhouettes: [],
    cover: { grass: 0.8, bracken: 0.3, heather: 0.4, marram: 0, reed: 0 },
    site: { kind: 'Quarry', pad_r: 17, clear_r: 23, face },
  };
  return {
    key: 'quarry',
    label: 'Foothills Quarry (S2)',
    heights: h,
    side: N,
    layout: L,
    props: [
      { name: 'Stone Block', x: 6, z: -4, yaw: 0.3 },
      { name: 'Stone Block', x: 9, z: -1, yaw: 1.2 },
      { name: 'Stone Block', x: -7, z: 3, yaw: 2.0 },
      { name: 'Quarry Face', x: 0, z: -13, yaw: 0 },
    ],
    poses: {
      wide: { from: [30, 40, 16], to: [0, -18, 4] },
      approach: { from: [8, 30, 1.7], to: [0, -14, 4], fov: 0.95 },
    },
  };
}

function peak(): SynthPlace {
  const h = mountainGround(501);
  // the crag: a knuckle of rock 14 m over the shoulder, steep on three sides
  const px = -6;
  const pz = -46;
  for (let j = 0; j < N; j++) {
    for (let i = 0; i < N; i++) {
      const x = i - HALF;
      const z = j - HALF;
      const d = Math.hypot(x - px, (z - pz) * 0.8);
      h[j * N + i] += 15 * (1 - sm(5, 12, d + fbm(x / 6, z / 6, 503) * 4));
    }
  }
  stampPad(h, 0, 6, 18, 10, 0);
  const at = (x: number, z: number) => h[Math.round(z + HALF) * N + Math.round(x + HALF)];
  const road: XZ[] = [[30, 300], [20, 160], [10, 60], [0, 20]];
  stampRoad(h, road, 1.5);
  const L: WildLayout = {
    version: 1,
    biome: 'Mountainside',
    kind: "Griffon's Peak",
    center: [0, 0],
    heart: 90,
    sea_level: null,
    roads: [{ cls: 'track', w: 2.6, pts: road }],
    paths: [{ w: 0.8, pts: [[0, 6], [8, -20], [-2, -36], [px, pz]], to: 'peak' }],
    water: [],
    cliff: null,
    stands: [],
    rocks: [],
    landmark: null,
    silhouettes: [],
    cover: { grass: 0.6, bracken: 0.1, heather: 0.6, marram: 0, reed: 0 },
    site: { kind: "Griffon's Peak", pad_r: 18, clear_r: 24, peak: { x: px, z: pz, h: at(px, pz), eyrie_r: 4.5 } },
    snow_line: 30,
  };
  return {
    key: 'peak',
    label: "Griffon's Peak (S2)",
    heights: h,
    side: N,
    layout: L,
    poses: {
      wide: { from: [26, 10, 14], to: [px, pz, 4] },
      nest: { from: [px + 7, pz + 6, 4], to: [px, pz, 0.5] },
    },
  };
}

PLACES.mine = mine;
PLACES.quarry = quarry;
PLACES.peak = peak;
