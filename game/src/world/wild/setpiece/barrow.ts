import { rngOf } from '../layout';
import type { RGB, SetPieceKit, SetPieceObstacle, V3 } from './kit';
import { rectAlong, vary } from './kit';
import type { RockSet } from './masonry';
import type { VegSet } from './veg';

/**
 * THE BARROW ("Burial Mound", on the server's `site.barrow`): the long turf
 * mound the heightmap already raises (its crown, its ditch) gets what makes it
 * a tomb and not a hill —
 *
 *   the KERB  upright slabs set edge to edge round its foot, just inside the
 *             ditch; weathered, a few leaning out, one or two fallen flat in
 *             the turf, and gaps where they were taken for walls (a lord can
 *             step through those and climb the mound)
 *   the PASSAGE at the end nearer the morning sun: a forecourt between two
 *             tall facade stones, a pair of orthostats either side of a dark
 *             doorway running into the mound, roofed by CAPSTONES, the first
 *             of them the great lintel; the dark beyond it is the tomb
 *
 * The standing stones about it are the props' (layStandingStone, snapped to a
 * ring round the barrow by the caller). Everything is the place's own rock.
 */

export interface Barrow {
  x: number;
  z: number;
  len: number;
  w: number;
  h: number;
  yaw: number;
}

/** The barrow's frame: EZ along its length, EX across (the server's: yaw degrees). */
export function barrowFrame(b: Barrow) {
  const t = (b.yaw * Math.PI) / 180;
  const EX: [number, number] = [Math.cos(t), Math.sin(t)];
  const EZ: [number, number] = [-Math.sin(t), Math.cos(t)];
  return { EX, EZ, a: b.len / 2, bw: b.w / 2 };
}

/** The distance from the barrow's centre to its foot (q = 1) along the bearing `ang` (radians, +x toward +z). */
export function barrowRadius(b: Barrow, ang: number): number {
  const { EX, EZ, a, bw } = barrowFrame(b);
  const dx = Math.cos(ang);
  const dz = Math.sin(ang);
  const u = dx * EZ[0] + dz * EZ[1];
  const v = dx * EX[0] + dz * EX[1];
  return 1 / Math.hypot(u / a, v / bw);
}

const DARK: RGB = [0.035, 0.03, 0.028];

export function layBarrow(kit: SetPieceKit, rocks: RockSet, veg: VegSet, b: Barrow, groundAt: (x: number, z: number) => number, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 17 + 101);
  const { EX, EZ, a, bw } = barrowFrame(b);
  const P = (u: number, v: number): [number, number] => [b.x + EZ[0] * u + EX[0] * v, b.z + EZ[1] * u + EX[1] * v];
  const out: SetPieceObstacle[] = [];
  // the passage end: whichever end looks more to the east (+x)
  const pe = EZ[0] >= 0 ? 1 : -1;
  const pAng = Math.atan2(EZ[1] * pe, EZ[0] * pe);
  // --- the kerb: walk the ellipse just inside q = 1, a slab every ~1.1 m
  const steps = 400;
  const pts: { x: number; z: number; tx: number; tz: number; ang: number }[] = [];
  let acc = 0;
  let prev: [number, number] | null = null;
  let want = 0;
  for (let i = 0; i <= steps; i++) {
    const th = (i / steps) * Math.PI * 2;
    const q = 0.985;
    const p = P(Math.cos(th) * a * q, Math.sin(th) * bw * q);
    if (prev) acc += Math.hypot(p[0] - prev[0], p[1] - prev[1]);
    if (acc >= want) {
      const th2 = th + 0.01;
      const p2 = P(Math.cos(th2) * a * q, Math.sin(th2) * bw * q);
      const tl = Math.hypot(p2[0] - p[0], p2[1] - p[1]) || 1;
      pts.push({ x: p[0], z: p[1], tx: (p2[0] - p[0]) / tl, tz: (p2[1] - p[1]) / tl, ang: Math.atan2(p[1] - b.z, p[0] - b.x) });
      want = acc + 1.0 + r() * 0.25;
    }
    prev = p;
  }
  // gaps: two or three where the kerb was robbed (never at the passage), wide enough to walk through
  const gapAt: number[] = [];
  const nGap = 2 + Math.floor(r() * 2);
  for (let g = 0; g < nGap; g++) gapAt.push(pAng + Math.PI * (0.45 + (g / nGap) * 1.1) + (r() - 0.5) * 0.3);
  const angD = (x: number, y: number) => Math.abs(Math.atan2(Math.sin(x - y), Math.cos(x - y)));
  for (const k of pts) {
    // the passage's forecourt is open, flanked by the facade stones (laid below)
    if (angD(k.ang, pAng) < 0.24) continue;
    if (gapAt.some((g) => angD(k.ang, g) < 0.13)) continue;
    const roll = r();
    if (roll < 0.06) continue; // gone
    const nx = k.x - b.x;
    const nz = k.z - b.z;
    const nl = Math.hypot(nx, nz) || 1;
    const out2: [number, number] = [nx / nl, nz / nl];
    const wS = 0.75 + r() * 0.45;
    const hS = 1.0 + r() * 0.75;
    const tS = 0.26 + r() * 0.12;
    const yaw = -Math.atan2(k.tz, k.tx);
    if (roll < 0.12) {
      // fallen outward, lying in the ditch's lip
      const fx = k.x + out2[0] * (hS * 0.5);
      const fz = k.z + out2[1] * (hS * 0.5);
      rocks.put('slab', r() * 4, fx, groundAt(fx, fz) - 0.12, fz, wS, tS, hS, yaw, (r() - 0.5) * 0.15, r() * 6.28);
      continue;
    }
    const g = Math.min(groundAt(k.x, k.z), groundAt(k.x + out2[0] * 0.3, k.z + out2[1] * 0.3));
    // most stand true; some lean out (the mound pushing behind them)
    const lean = roll < 0.3 ? 0.12 + r() * 0.22 : (r() - 0.5) * 0.08;
    rocks.put('block', r() * 4, k.x, g - 0.28, k.z, wS, hS + 0.28, tS, yaw, lean, Math.atan2(k.tz, k.tx));
    out.push(rectAlong(k.x, k.z, k.tx, k.tz, wS / 2, 0.22));
    // grass and a fern at the foot of the odd stone
    if (r() < 0.12) veg.put('fern', k.x + out2[0] * 0.45, groundAt(k.x + out2[0] * 0.45, k.z + out2[1] * 0.45) - 0.05, k.z + out2[1] * 0.45, 0.7, 0.5);
  }
  // --- the passage
  // u along the barrow toward the passage end (pe), v across; the mouth just inside the kerb
  const U = (u: number) => u * pe;
  const mouth = a * 0.97;
  const half = 0.58;
  const pairs = 3;
  const depth = 1.15;
  const yaw = -Math.atan2(EZ[1], EZ[0]);
  const gMouth = groundAt(...P(U(mouth), 0));
  for (let i = 0; i < pairs; i++) {
    const u = mouth - 0.45 - i * depth;
    for (const sd of [-1, 1]) {
      const [x, z] = P(U(u), sd * (half + 0.2));
      const g = Math.min(groundAt(x, z), gMouth);
      // the orthostats: slabs on edge along the passage
      rocks.put('slab', i * 2 + (sd > 0 ? 1 : 0), x, g - 0.35, z, depth * 0.95, 1.75 + r() * 0.2, 0.36, yaw, (r() - 0.5) * 0.05, yaw);
      out.push(rectAlong(x, z, EZ[0], EZ[1], depth / 2, 0.25));
    }
    // a capstone over each pair, the outer one the biggest
    const [cx, cz] = P(U(u), 0);
    const big = i === 0 ? 1.25 : 1;
    rocks.put('slab', i + 2, cx, gMouth + 1.36, cz, (half * 2 + 0.95) * big, 0.42 * big, depth * 1.05 * big, yaw + Math.PI / 2 + (r() - 0.5) * 0.1, (r() - 0.5) * 0.06, yaw);
  }
  // the dark of the tomb: a black chamber behind the doorway, its face at the mouth
  {
    const uIn = mouth - 0.1 - (pairs * depth - 0.3) / 2;
    const [cx, cz] = P(U(uIn), 0);
    const len = pairs * depth - 0.3;
    const up: V3 = [0, 1, 0];
    kit.box([cx, gMouth + 0.55, cz], [EZ[0], 0, EZ[1]], up, len, 1.5, half * 2 + 0.08, DARK);
    // the floor of the passage, trodden earth and a few stones
    kit.box([cx + EZ[0] * pe * 0.2, gMouth - 0.13, cz + EZ[1] * pe * 0.2], [EZ[0], 0, EZ[1]], up, len + 0.4, 0.36, half * 2, [0.24, 0.21, 0.18]);
    out.push(rectAlong(cx, cz, EZ[0], EZ[1], len / 2, half));
  }
  // the facade: a tall stone either side of the forecourt, a little out from the mouth
  for (const sd of [-1, 1]) {
    const [x, z] = P(U(mouth + 0.15), sd * (half + 1.45));
    const g = groundAt(x, z);
    rocks.put('block', 2 + (sd > 0 ? 1 : 0), x, g - 0.35, z, 1.1 + r() * 0.3, 2.3 + r() * 0.5, 0.5, yaw + Math.PI / 2 + sd * 0.35, (r() - 0.5) * 0.08, yaw);
    out.push({ x, z, hw: 0.55, hl: 0.35, yaw: 0 });
  }
  // a blocking stone left lying in the forecourt, rolled aside
  {
    const [x, z] = P(U(mouth + 1.6), (r() - 0.5) * 1.2 + 1.1);
    rocks.put('slab', 3, x, groundAt(x, z) - 0.15, z, 1.3, 0.38, 1.0, r() * 6.28, 0.08, r() * 6.28);
  }
  void vary;
  return out;
}

/**
 * A STANDING STONE: a weathered upright of the place's rock, 1.4-3.4 m,
 * often leaning, its foot packed with small stones; now and then one long
 * fallen. A solid to the walk.
 */
export function layStandingStone(rocks: RockSet, x: number, z: number, groundAt: (x: number, z: number) => number, seed: number, toward?: number): SetPieceObstacle[] {
  const r = rngOf(seed * 41 + 3);
  const g = Math.min(groundAt(x, z), groundAt(x + 0.4, z), groundAt(x - 0.4, z), groundAt(x, z + 0.4), groundAt(x, z - 0.4));
  const h = 1.5 + r() * 1.9;
  const w = 0.7 + r() * 0.5;
  const t = 0.4 + r() * 0.25;
  const yaw = toward ?? r() * Math.PI;
  if (r() < 0.12) {
    // fallen, half in the turf
    rocks.put('block', Math.floor(r() * 2), x, g - t * 0.4, z, w, t, h, yaw, (r() - 0.5) * 0.1, r() * 6.28);
    return [rectAlong(x, z, Math.sin(yaw), Math.cos(yaw), h / 2, w / 2)];
  }
  const lean = r() < 0.4 ? 0.08 + r() * 0.16 : (r() - 0.5) * 0.06;
  rocks.put(r() < 0.6 ? 'block' : 'slab', Math.floor(r() * 2), x, g - 0.45, z, w, h + 0.45, t, yaw, lean, r() * 6.28);
  // packing stones at the foot
  for (let i = 0; i < 4; i++) {
    const a = r() * 6.28;
    const s = 0.18 + r() * 0.16;
    rocks.put('boulder', i, x + Math.cos(a) * (w * 0.55), g - s * 0.4, z + Math.sin(a) * (w * 0.55), s * 1.3, s * 0.7, s, r() * 6.28);
  }
  return [{ x, z, hw: w / 2 + 0.05, hl: w / 2 + 0.05, yaw: 0 }];
}
