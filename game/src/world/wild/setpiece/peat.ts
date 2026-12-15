import type { WildLayout, XZ } from '../layout';
import { hash2, lineDist, rngOf } from '../layout';
import { polyDist } from '../groundField';
import type { RGB, SetPieceKit, SetPieceObstacle, ShapeGroup, V3 } from './kit';
import { groupBase, rectAlong, vary, wind } from './kit';

/**
 * PEAT ("Peat Stack" x3-5 and the banks they came from).
 *
 * A STACK is cut turves built up to dry: either a beehive CLAMP — courses of
 * turves laid radially, each course stepped in, sloped to shed the rain, a
 * few stood on end on the crown — or a WALL STACK, two rows of turves laid
 * crosswise in courses with a pitched ridge. Every turf is a box of the
 * set-piece kit (one draw for all of them), dark at the foot, drier and
 * browner up the stack.
 *
 * The BANKS: where the scene has room, one or two lengths of uncut bog stand
 * proud at the edge of the working (turf and heather on top, a black cut face
 * toward the camp with the spade's courses in it), the cut-over floor in
 * front dark and wet, rows of fresh turves laid out on it to dry. They are
 * placed from the layout alone (away from roads, paths, pools and the camp),
 * so they come with the first stack.
 */

const PEAT_WET: RGB = [0.3, 0.22, 0.155];
const PEAT_DRY: RGB = [0.5, 0.39, 0.28];

export function layPeatStack(kit: SetPieceKit, x: number, z: number, yaw: number, groundAt: (x: number, z: number) => number, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 97 + 29);
  const A: V3 = [Math.cos(yaw), 0, -Math.sin(yaw)];
  const S: V3 = [Math.sin(yaw), 0, Math.cos(yaw)];
  const up: V3 = [0, 1, 0];
  let g = Infinity;
  for (const [u, v] of [[0, 0], [1, 0], [-1, 0], [0, 1], [0, -1]]) g = Math.min(g, groundAt(x + A[0] * u + S[0] * v, z + A[2] * u + S[2] * v));
  g -= 0.04;
  const tone = (f: number) => {
    const k = r();
    const c: RGB = [PEAT_WET[0] + (PEAT_DRY[0] - PEAT_WET[0]) * f, PEAT_WET[1] + (PEAT_DRY[1] - PEAT_WET[1]) * f, PEAT_WET[2] + (PEAT_DRY[2] - PEAT_WET[2]) * f];
    return vary(c, k, 0.2);
  };
  if (hash2(seed, 3, 7) < 0.55) {
    // the clamp: a beehive of courses
    const courses = 6;
    for (let c = 0; c < courses; c++) {
      const f = c / courses;
      const R = 0.82 * (1 - f * 0.78);
      const y = g + 0.07 + c * 0.2;
      const count = Math.max(3, Math.round((2 * Math.PI * R) / 0.27));
      const off = r() * Math.PI;
      for (let i = 0; i < count; i++) {
        const a = off + (i / count) * Math.PI * 2;
        const rad: V3 = [Math.cos(a), 0, Math.sin(a)];
        // laid radially, its outer end dipped to shed the rain
        const inner: V3 = [x + rad[0] * (R - 0.32), y + 0.04, z + rad[2] * (R - 0.32)];
        const outer: V3 = [x + rad[0] * (R + 0.04), y - 0.03, z + rad[2] * (R + 0.04)];
        kit.beam(inner, outer, 0.27, 0.19, up, tone(f + 0.1));
      }
    }
    // the crown: a few turves on end, leaning together
    for (let i = 0; i < 4; i++) {
      const a = (i / 4) * Math.PI * 2 + r();
      const foot: V3 = [x + Math.cos(a) * 0.22, g + 0.07 + courses * 0.2 - 0.05, z + Math.sin(a) * 0.22];
      const head: V3 = [x + Math.cos(a) * 0.04, foot[1] + 0.34, z + Math.sin(a) * 0.04];
      kit.beam(foot, head, 0.22, 0.1, [Math.cos(a), 0, Math.sin(a)], tone(1));
    }
    return [{ x, z, hw: 0.95, hl: 0.95, yaw: 0 }];
  }
  // the wall stack: two rows of turves laid crosswise, courses stepped in, a pitched ridge
  const len = 2.0 + r() * 0.6;
  const courses = 5;
  for (let c = 0; c < courses; c++) {
    const f = c / courses;
    const y = g + 0.07 + c * 0.17;
    const inset = c * 0.05;
    const n = Math.round((len - inset * 2) / 0.27);
    for (const sd of [-1, 1]) {
      for (let i = 0; i < n; i++) {
        const u = -len / 2 + inset + 0.135 + i * 0.27 + (c % 2 ? 0.12 : 0) * sd;
        if (Math.abs(u) > len / 2 - inset) continue;
        const v0 = sd * (0.02 + inset * 0.5);
        const v1 = sd * (0.45 - inset);
        const a: V3 = [x + A[0] * u + S[0] * v0, y + 0.02, z + A[2] * u + S[2] * v0];
        const b: V3 = [x + A[0] * u + S[0] * v1, y - 0.02, z + A[2] * u + S[2] * v1];
        // packed close: turves touch, course on course
        kit.beam(a, b, 0.28, 0.17, up, tone(f + 0.15));
      }
    }
  }
  // the ridge: turves leaning together along the top
  const yr = g + 0.07 + courses * 0.17;
  const n = Math.round(len / 0.27);
  for (let i = 0; i < n; i++) {
    const u = -len / 2 + 0.2 + i * 0.27;
    if (Math.abs(u) > len / 2 - 0.15) continue;
    for (const sd of [-1, 1]) {
      const a: V3 = [x + A[0] * u + S[0] * sd * 0.3, yr - 0.02, z + A[2] * u + S[2] * sd * 0.3];
      const b: V3 = [x + A[0] * u + S[0] * sd * 0.03, yr + 0.26, z + A[2] * u + S[2] * sd * 0.03];
      kit.beam(a, b, 0.24, 0.1, [S[0] * sd, 0.6, S[2] * sd], tone(1));
    }
  }
  return [rectAlong(x, z, A[0], A[2], len / 2 + 0.1, 0.55)];
}

/**
 * The peat BANKS of a bog scene, placed once from the layout: up to two, 20-25
 * m out from the site, each where no road, path, pool or river comes near.
 */
export function layPeatBanks(kit: SetPieceKit, bank: ShapeGroup, L: WildLayout, groundAt: (x: number, z: number) => number, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 17 + 3);
  const site: XZ = L.site?.at ?? L.center;
  const lines = [...L.roads.map((q) => ({ pts: q.pts, w: q.w })), ...L.paths.map((q) => ({ pts: q.pts, w: q.w }))];
  const pools = L.water.filter((w) => w.poly && w.poly.length > 2);
  const rivers = L.water.filter((w) => w.line && w.width);
  const ok = (x: number, z: number): boolean => {
    for (const l of lines) if (lineDist(x, z, l.pts) < l.w / 2 + 3.5) return false;
    for (const p of pools) if (polyDist(x, z, p.poly!) < 2.5) return false;
    for (const w of rivers) if (lineDist(x, z, w.line!) < (w.width ?? 0) / 2 + 4) return false;
    return true;
  };
  const out: SetPieceObstacle[] = [];
  const used: number[] = [];
  const a0 = r() * Math.PI * 2;
  for (let k = 0; k < 24 && out.length < 2; k++) {
    const a = a0 + (k / 24) * Math.PI * 2;
    if (used.some((u) => Math.abs(Math.atan2(Math.sin(a - u), Math.cos(a - u))) < 1.3)) continue;
    const dist = 20 + r() * 5;
    const N: [number, number] = [Math.cos(a), Math.sin(a)];
    const T: [number, number] = [-N[1], N[0]];
    const len = 10 + r() * 4;
    const cx = site[0] + N[0] * dist;
    const cz = site[1] + N[1] * dist;
    // the whole footprint must be clear and near level
    let good = true;
    let gmin = Infinity;
    let gmax = -Infinity;
    for (let s = -len / 2; s <= len / 2 && good; s += 1.5) {
      for (const d of [-3, 0, 2.5, 4.5]) {
        const px = cx + T[0] * s + N[0] * d;
        const pz = cz + T[1] * s + N[1] * d;
        if (!ok(px, pz)) good = false;
        const gy = groundAt(px, pz);
        gmin = Math.min(gmin, gy);
        gmax = Math.max(gmax, gy);
      }
    }
    if (!good || gmax - gmin > 1.6) continue;
    used.push(a);
    layBank(kit, bank, cx, cz, T, N, len, groundAt, seed + k);
    // the raised bog behind the face blocks the walk; the cut floor in front does not
    out.push(rectAlong(cx + N[0] * 1.9, cz + N[1] * 1.9, T[0], T[1], len / 2, 1.95));
  }
  return out;
}

/** One bank: the face toward -N, the uncut bog rising behind it, the floor in front. */
function layBank(kit: SetPieceKit, g: ShapeGroup, cx: number, cz: number, T: [number, number], N: [number, number], len: number, groundAt: (x: number, z: number) => number, seed: number): void {
  const r = rngOf(seed * 13 + 1);
  const hb = 0.7 + r() * 0.25;
  // the profile across the bank: d (along N, metres) and height over the ground (scaled by the taper)
  const prof: { d: number; h: number; c: RGB; lift?: number }[] = [
    { d: -3.2, h: 0, c: [0.4, 0.38, 0.24], lift: 0.0 },
    { d: -2.2, h: 0, c: [0.22, 0.17, 0.12], lift: 0.02 },
    { d: -0.12, h: 0, c: [0.2, 0.15, 0.1], lift: 0.02 },
    { d: 0, h: 0.02, c: [0.26, 0.18, 0.12] },
    { d: 0.03, h: 0.35, c: [0.34, 0.24, 0.16] },
    { d: 0.06, h: 0.38, c: [0.25, 0.18, 0.12] },
    { d: 0.09, h: 0.72, c: [0.37, 0.26, 0.17] },
    { d: 0.12, h: 0.78, c: [0.28, 0.2, 0.13] },
    { d: 0.16, h: 1.0, c: [0.42, 0.32, 0.2] },
    { d: 0.45, h: 1.07, c: [0.5, 0.46, 0.28] },
    { d: 2.2, h: 1.0, c: [0.46, 0.47, 0.27] },
    { d: 4.6, h: 0, c: [0.42, 0.45, 0.26], lift: -0.04 },
  ];
  const b0 = groupBase(g);
  const step = 0.5;
  const ns = Math.max(2, Math.round(len / step));
  const P = prof.length;
  for (let i = 0; i <= ns; i++) {
    const s = -len / 2 + (len * i) / ns;
    const e = Math.min(1, (s + len / 2) / 1.4, (len / 2 - s) / 1.4);
    const taper = e * e * (3 - 2 * e);
    for (const p of prof) {
      const px = cx + T[0] * s + N[0] * p.d;
      const pz = cz + T[1] * s + N[1] * p.d;
      const gy = groundAt(px, pz);
      // the face wavers a little along its length (each spit cut by hand)
      const h = p.h * hb * taper + (p.h > 0.3 && p.h < 0.9 ? (hash2(i, Math.round(p.h * 10), seed) - 0.5) * 0.05 : 0);
      g.pos.push(px, gy + (p.lift ?? 0) + h, pz);
      g.col.push(...vary(p.c, hash2(i, Math.round(p.d * 10), seed + 9), 0.12), 1);
    }
  }
  for (let i = 0; i < ns; i++) {
    for (let j = 0; j + 1 < P; j++) {
      const a = b0 + i * P + j;
      const b = b0 + (i + 1) * P + j;
      const dd = prof[j + 1].d - prof[j].d;
      const dh = (prof[j + 1].h - prof[j].h) * hb;
      const out: V3 = [N[0] * -dh, dd, N[1] * -dh];
      wind(g.pos, g.idx, a, b, b + 1, out);
      wind(g.pos, g.idx, a, b + 1, a + 1, out);
    }
  }
  // fresh turves laid out on the cut floor to dry, in rows
  const up: V3 = [0, 1, 0];
  for (let row = 0; row < 3; row++) {
    const d = -0.8 - row * 0.55;
    for (let s = -len / 2 + 1.2; s < len / 2 - 1.2; s += 0.42) {
      if (r() < 0.25) continue;
      const px = cx + T[0] * s + N[0] * d;
      const pz = cz + T[1] * s + N[1] * d;
      const gy = groundAt(px, pz) + 0.05;
      const a: V3 = [px - N[0] * 0.17, gy, pz - N[1] * 0.17];
      const b: V3 = [px + N[0] * 0.17, gy, pz + N[1] * 0.17];
      kit.beam(a, b, 0.22, 0.09, up, vary([0.33, 0.24, 0.16], r(), 0.18));
    }
  }
}
