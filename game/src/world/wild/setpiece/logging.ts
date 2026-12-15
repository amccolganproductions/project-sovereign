import { rngOf } from '../layout';
import type { RGB, SetPieceKit, SetPieceObstacle, ShapeGroup, V3 } from './kit';
import { groupBase, rectAlong, vary, wind } from './kit';

/**
 * THE LOGGING CAMP — the clearing the fellers made:
 *
 *   STUMPS      every one of the server's `site.stumps`, cut flat at knee
 *               height, its root flare running into the ground, the cut face
 *               pale with its growth RINGS (a disc of rings, one mesh for every
 *               stump in the place), the newer ones fresher
 *   "Sawpit"    a pit lined with planks, two cross-sleepers over it and a log
 *               lying along them half sawn through, the long pit-saw standing
 *               in its cut; sawdust heaped in the pit's mouth
 *   "Log Stack" trunks stacked as a pyramid on two bearers, chocked, their cut
 *               ends pale
 *   "Woodpile"  split billets stacked between end posts
 *   the felled trunk (with the first piece laid): a whole tree down along
 *               the clearing's edge, its branches lopped, its butt by its
 *               stump; and WOOD CHIPS scattered pale over the trodden ground
 */

type Ground = (x: number, z: number) => number;
const BARK: RGB = [0.29, 0.25, 0.2];
const CUT: RGB = [0.78, 0.66, 0.48];
const UP: V3 = [0, 1, 0];

/** A disc of growth rings on a cut face: centre c, normal n, radius R (into `g`). */
export function ringDisc(g: ShapeGroup, c: V3, n: V3, R: number, fresh: number, seed: number): void {
  const r = rngOf(seed * 11 + 1);
  const u: V3 = Math.abs(n[1]) > 0.9 ? [1, 0, 0] : (() => {
    const l = Math.hypot(n[2], n[0]) || 1;
    return [-n[2] / l, 0, n[0] / l] as V3;
  })();
  const v: V3 = [n[1] * u[2] - n[2] * u[1], n[2] * u[0] - n[0] * u[2], n[0] * u[1] - n[1] * u[0]];
  const seg = 16;
  const rings = 6;
  const b0 = groupBase(g);
  // weathered grey-brown when old, pale and warm when fresh
  const base: RGB = [CUT[0] * (0.6 + 0.4 * fresh), CUT[1] * (0.62 + 0.38 * fresh), CUT[2] * (0.68 + 0.32 * fresh)];
  const off = [(r() - 0.5) * 0.15 * R, (r() - 0.5) * 0.15 * R];
  g.pos.push(c[0] + u[0] * off[0] + v[0] * off[1], c[1] + u[1] * off[0] + v[1] * off[1], c[2] + u[2] * off[0] + v[2] * off[1]);
  g.col.push(base[0] * 0.8, base[1] * 0.75, base[2] * 0.7, 1);
  for (let k = 1; k <= rings; k++) {
    const t = k / rings;
    const dark = k % 2 ? 0.86 : 1.04;
    const rim = k === rings;
    for (let i = 0; i < seg; i++) {
      const a = (i / seg) * Math.PI * 2;
      const wob = 1 + (r() - 0.5) * 0.06;
      const rr = R * t * wob;
      const ox = off[0] * (1 - t);
      const oz = off[1] * (1 - t);
      g.pos.push(c[0] + u[0] * (Math.cos(a) * rr + ox) + v[0] * (Math.sin(a) * rr + oz), c[1] + u[1] * (Math.cos(a) * rr + ox) + v[1] * (Math.sin(a) * rr + oz), c[2] + u[2] * (Math.cos(a) * rr + ox) + v[2] * (Math.sin(a) * rr + oz));
      const col: RGB = rim ? [base[0] * 0.55, base[1] * 0.5, base[2] * 0.45] : [base[0] * dark, base[1] * dark, base[2] * dark];
      g.col.push(Math.min(1, col[0]), Math.min(1, col[1]), Math.min(1, col[2]), 1);
    }
  }
  for (let i = 0; i < seg; i++) wind(g.pos, g.idx, b0, b0 + 1 + i, b0 + 1 + ((i + 1) % seg), n);
  for (let k = 1; k < rings; k++) {
    const a0 = b0 + 1 + (k - 1) * seg;
    const a1 = b0 + 1 + k * seg;
    for (let i = 0; i < seg; i++) {
      const i1 = (i + 1) % seg;
      wind(g.pos, g.idx, a0 + i, a1 + i, a1 + i1, n);
      wind(g.pos, g.idx, a0 + i, a1 + i1, a0 + i1, n);
    }
  }
}

/** A log from a to b, `d` thick: bark, and pale ringed ends. */
function log(kit: SetPieceKit, rings: ShapeGroup, a: V3, b: V3, d: number, fresh: number, seed: number): void {
  kit.pole(a, b, d, vary(BARK, (seed % 97) / 97, 0.14));
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const dz = b[2] - a[2];
  const l = Math.hypot(dx, dy, dz) || 1;
  const n: V3 = [dx / l, dy / l, dz / l];
  ringDisc(rings, [b[0] + n[0] * 0.004, b[1] + n[1] * 0.004, b[2] + n[2] * 0.004], n, d * 0.47, fresh, seed);
  ringDisc(rings, [a[0] - n[0] * 0.004, a[1] - n[1] * 0.004, a[2] - n[2] * 0.004], [-n[0], -n[1], -n[2]], d * 0.47, fresh, seed + 1);
}

/** The clearing's stumps (site.stumps). */
export function layStumps(kit: SetPieceKit, rings: ShapeGroup, stumps: { x: number; z: number; r: number }[], groundAt: Ground, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 13 + 9);
  const out: SetPieceObstacle[] = [];
  stumps.forEach((s, i) => {
    const g = Math.min(groundAt(s.x, s.z), groundAt(s.x + s.r, s.z), groundAt(s.x - s.r, s.z), groundAt(s.x, s.z + s.r), groundAt(s.x, s.z - s.r));
    const h = 0.3 + r() * 0.35;
    const top = g + h;
    const d = s.r * 2;
    // a little lean to the cut: the feller's notch side lower
    kit.pole([s.x, g - 0.2, s.z], [s.x, top, s.z], d, vary(BARK, r(), 0.16));
    // the root flare: four buttresses running into the ground
    const a0 = r() * Math.PI;
    for (let k = 0; k < 4 + Math.floor(r() * 2); k++) {
      const a = a0 + (k / 4) * Math.PI * 2 + (r() - 0.5) * 0.5;
      const ox = Math.cos(a);
      const oz = Math.sin(a);
      kit.beam([s.x + ox * s.r * 0.6, g + h * 0.55, s.z + oz * s.r * 0.6], [s.x + ox * (s.r + 0.45), groundAt(s.x + ox * (s.r + 0.45), s.z + oz * (s.r + 0.45)) - 0.04, s.z + oz * (s.r + 0.45)], d * 0.32, d * 0.28, [-oz, 0, ox], vary(BARK, r(), 0.16));
    }
    const fresh = r();
    ringDisc(rings, [s.x, top + 0.004, s.z], UP, s.r * 0.94, fresh, seed + i * 7);
    out.push({ x: s.x, z: s.z, hw: s.r + 0.05, hl: s.r + 0.05, yaw: 0 });
  });
  return out;
}

/** Chips of wood scattered pale over the ground round (x, z), thickest at the middle. */
export function layChips(kit: SetPieceKit, x: number, z: number, R: number, n: number, groundAt: Ground, seed: number): void {
  const r = rngOf(seed * 7 + 2);
  for (let i = 0; i < n; i++) {
    const a = r() * Math.PI * 2;
    const d = R * r() * r();
    const px = x + Math.cos(a) * d;
    const pz = z + Math.sin(a) * d;
    const g = groundAt(px, pz);
    const yaw = r() * Math.PI;
    const s = 0.05 + r() * 0.08;
    const ax: V3 = [Math.cos(yaw), 0, Math.sin(yaw)];
    kit.box([px, g + 0.008, pz], ax, UP, s * 1.6, 0.016, s, vary(CUT, r(), 0.18));
  }
}

export function laySawpit(kit: SetPieceKit, rings: ShapeGroup, x: number, z: number, yaw: number, groundAt: Ground, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 43 + 1);
  const A: V3 = [Math.cos(yaw), 0, -Math.sin(yaw)];
  const S: V3 = [Math.sin(yaw), 0, Math.cos(yaw)];
  const P = (u: number, v: number, y: number): V3 => [x + A[0] * u + S[0] * v, y, z + A[2] * u + S[2] * v];
  const L = 3.6;
  const W = 1.1;
  let g = Infinity;
  for (const u of [-L / 2, 0, L / 2]) for (const v of [-W / 2, W / 2]) g = Math.min(g, groundAt(P(u, v, 0)[0], P(u, v, 0)[2]));
  // the pit: its dark floor a hand under the grade, its mouth lined with planks
  kit.box(P(0, 0, g - 0.04), A, UP, L, 0.1, W, [0.07, 0.055, 0.04]);
  for (const sd of [-1, 1]) {
    kit.beam(P(-L / 2 - 0.15, sd * (W / 2 + 0.1), g + 0.06), P(L / 2 + 0.15, sd * (W / 2 + 0.1), g + 0.06), 0.24, 0.12, UP, vary([0.4, 0.33, 0.25], r()));
    kit.beam(P(sd * (L / 2 + 0.1), -W / 2 - 0.2, g + 0.06), P(sd * (L / 2 + 0.1), W / 2 + 0.2, g + 0.06), 0.22, 0.12, UP, vary([0.4, 0.33, 0.25], r()));
  }
  // two cross-sleepers over it, the log along them
  const ys = g + 0.2;
  for (const u of [-1.0, 1.1]) kit.beam(P(u, -W / 2 - 0.45, ys), P(u, W / 2 + 0.45, ys), 0.2, 0.18, UP, vary([0.36, 0.3, 0.23], r()));
  const d = 0.48 + r() * 0.1;
  const yl = ys + 0.09 + d / 2;
  log(kit, rings, P(-L / 2 - 0.7, 0, yl), P(L / 2 + 0.6, 0, yl + 0.03), d, 0.9, seed);
  // the saw in its cut: a long blade upright through the log, its tillers top and bottom
  const sc = P(0.4, 0, yl);
  kit.box([sc[0], yl - 0.25, sc[2]], A, UP, 0.16, 2.3, 0.012, [0.45, 0.44, 0.42]);
  kit.pole([sc[0] - S[0] * 0.3, yl + 0.9, sc[2] - S[2] * 0.3], [sc[0] + S[0] * 0.3, yl + 0.9, sc[2] + S[2] * 0.3], 0.05, [0.4, 0.33, 0.24]);
  // the kerf: a dark slot already cut along the top of the log
  kit.box(P(-0.3, 0, yl + d * 0.48), A, UP, 1.4, 0.02, 0.025, [0.1, 0.08, 0.06]);
  // sawdust heaped in the pit, and about it
  for (let i = 0; i < 3; i++) kit.box(P(-0.6 + i * 0.5, (r() - 0.5) * 0.4, g + 0.02), A, UP, 0.7, 0.12, 0.6, vary([0.8, 0.7, 0.52], r(), 0.08));
  layChips(kit, x, z, 3.6, 160, groundAt, seed + 5);
  return [rectAlong(x, z, A[0], A[2], L / 2 + 0.7, W / 2 + 0.5)];
}

export function layLogStack(kit: SetPieceKit, rings: ShapeGroup, x: number, z: number, yaw: number, groundAt: Ground, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 29 + 3);
  const A: V3 = [Math.cos(yaw), 0, -Math.sin(yaw)];
  const S: V3 = [Math.sin(yaw), 0, Math.cos(yaw)];
  const P = (u: number, v: number, y: number): V3 => [x + A[0] * u + S[0] * v, y, z + A[2] * u + S[2] * v];
  const L = 3.8 + r() * 1.6;
  let g = Infinity;
  for (const u of [-L / 2, 0, L / 2]) for (const v of [-1, 1]) g = Math.min(g, groundAt(P(u, v, 0)[0], P(u, v, 0)[2]));
  // two bearers across, so the bottom course is off the wet
  for (const u of [-L * 0.32, L * 0.32]) kit.pole(P(u, -1.2, g + 0.08), P(u, 1.2, g + 0.08), 0.18, vary(BARK, r()));
  const rows = [3 + Math.floor(r() * 2), 0, 0];
  rows[1] = rows[0] - 1;
  rows[2] = r() < 0.6 ? rows[1] - 1 : 0;
  const d = 0.42 + r() * 0.1;
  let y = g + 0.17 + d / 2;
  rows.forEach((n, k) => {
    for (let i = 0; i < n; i++) {
      const v = (i - (n - 1) / 2) * d * 1.02;
      const du = (r() - 0.5) * 0.4;
      log(kit, rings, P(-L / 2 + du, v, y), P(L / 2 + du, v, y + (r() - 0.5) * 0.04), d * (0.9 + r() * 0.2), 0.5 + r() * 0.4, seed + k * 10 + i);
    }
    y += d * 0.87;
  });
  // chocks against the bottom course
  for (const sd of [-1, 1]) for (const u of [-L * 0.32, L * 0.32]) kit.beam(P(u - 0.1, sd * (rows[0] * d * 0.51 + 0.06), g + 0.12), P(u + 0.1, sd * (rows[0] * d * 0.51 + 0.06), g + 0.12), 0.12, 0.14, UP, vary([0.5, 0.42, 0.3], r()));
  return [rectAlong(x, z, A[0], A[2], L / 2 + 0.1, (rows[0] * d) / 2 + 0.15)];
}

export function layWoodpile(kit: SetPieceKit, x: number, z: number, yaw: number, groundAt: Ground, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 37 + 5);
  const A: V3 = [Math.cos(yaw), 0, -Math.sin(yaw)];
  const S: V3 = [Math.sin(yaw), 0, Math.cos(yaw)];
  const P = (u: number, v: number, y: number): V3 => [x + A[0] * u + S[0] * v, y, z + A[2] * u + S[2] * v];
  const L = 2.0 + r() * 0.8;
  const H = 1.0 + r() * 0.3;
  let g = Infinity;
  for (const u of [-L / 2, L / 2]) for (const v of [-0.3, 0.3]) g = Math.min(g, groundAt(P(u, v, 0)[0], P(u, v, 0)[2]));
  // end posts
  for (const u of [-L / 2 - 0.08, L / 2 + 0.08]) kit.pole(P(u, 0, g - 0.2), P(u, 0, g + H + 0.15), 0.1, vary(BARK, r()));
  // billets: split ends outward, in rows
  const bl = 0.42;
  for (let y = g + 0.06; y < g + H; y += 0.13) {
    for (let u = -L / 2 + 0.07; u < L / 2 - 0.05; u += 0.13 + r() * 0.02) {
      const yy = y + (r() - 0.5) * 0.02;
      // the split ends outward: pale, weathering grey-brown, the odd bark-side face
      const c: RGB = r() < 0.8 ? vary([0.64, 0.55, 0.42], r(), 0.08) : vary([0.56, 0.48, 0.38], r(), 0.08);
      const tw = (r() - 0.5) * 0.3;
      const ax: V3 = [S[0] * Math.cos(tw) + A[0] * Math.sin(tw), 0, S[2] * Math.cos(tw) + A[2] * Math.sin(tw)];
      kit.box(P(u, (r() - 0.5) * 0.06, yy), ax, UP, bl, 0.12, 0.12, c);
    }
  }
  // a chopping block and a few split pieces in front
  const cb = P(0.3, 0.9, g);
  kit.pole([cb[0], g - 0.1, cb[2]], [cb[0], g + 0.42, cb[2]], 0.5, vary(BARK, r()));
  layChips(kit, cb[0], cb[2], 1.6, 50, groundAt, seed + 3);
  return [rectAlong(x, z, A[0], A[2], L / 2 + 0.15, 0.3)];
}

/** The felled tree: down along the clearing's edge from a stump, lopped, its crown's brash heaped at the top end. */
export function layFelled(kit: SetPieceKit, rings: ShapeGroup, from: { x: number; z: number; r: number }, dir: [number, number], groundAt: Ground, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 53 + 3);
  const L = 11 + r() * 5;
  const d0 = Math.max(0.5, from.r * 1.8);
  const bx = from.x + dir[0] * (from.r + 0.5);
  const bz = from.z + dir[1] * (from.r + 0.5);
  const ex = bx + dir[0] * L;
  const ez = bz + dir[1] * L;
  // the bole in two lengths, tapering
  const mx = (bx + ex) / 2;
  const mz = (bz + ez) / 2;
  const ya = groundAt(bx, bz) + d0 * 0.42;
  const ym = groundAt(mx, mz) + d0 * 0.36;
  const ye = groundAt(ex, ez) + d0 * 0.3;
  log(kit, rings, [bx, ya, bz], [mx, ym, mz], d0, 0.9, seed);
  kit.pole([mx, ym, mz], [ex, ye, ez], d0 * 0.72, vary(BARK, r(), 0.12));
  // lopped branch stubs and the brash at the top
  for (let i = 0; i < 6; i++) {
    const t = 0.45 + r() * 0.5;
    const px = bx + (ex - bx) * t;
    const pz = bz + (ez - bz) * t;
    const py = ya + (ye - ya) * t;
    const a = r() * Math.PI * 2;
    kit.pole([px, py, pz], [px + Math.cos(a) * 0.5, py + 0.35 + r() * 0.3, pz + Math.sin(a) * 0.5], 0.12, vary(BARK, r(), 0.15));
  }
  for (let i = 0; i < 16; i++) {
    const a = r() * Math.PI * 2;
    const d = r() * 2.4;
    const px = ex + dir[0] * 1.2 + Math.cos(a) * d;
    const pz = ez + dir[1] * 1.2 + Math.sin(a) * d;
    const g = groundAt(px, pz);
    kit.pole([px, g + 0.1, pz], [px + Math.cos(a + 1) * 1.6, g + 0.25 + r() * 0.5, pz + Math.sin(a + 1) * 1.6], 0.05 + r() * 0.04, vary([0.33, 0.28, 0.22], r(), 0.2));
  }
  return [rectAlong(mx, mz, dir[0], dir[1], L / 2, d0 / 2 + 0.1)];
}
