import { rngOf } from '../layout';
import type { RGB, SetPieceKit, SetPieceObstacle, V3 } from './kit';
import { cross, norm, rectAlong, vary } from './kit';
import type { RockSet } from './masonry';

/**
 * THE ANCIENT BATTLEFIELD — what is left lying where a fight was lost long
 * ago, on the grassed burial mounds of the dead the heightmap raises
 * (`site.mounds`):
 *
 *   "Rusted Arms"   a sword or two driven into the turf at a slant, a spear's
 *                   shaft broken and leaning, a SHIELD'S iron rim half sunk in
 *                   the grass with a board or two of it left, a helmet's bowl
 *   the cart        (the battlefield's "Burial Mound" prop, its mounds being
 *                   the heightmap's) a baggage cart over on its side, a wheel
 *                   off and lying flat, a shaft snapped; and the CROWS — a few
 *                   on the ground, one on the cart
 *   the mounds      a marker stone on the crown of one or two, a broken spear
 *                   stuck in another
 *
 * Bleak, unpeopled. The arms are walked round (a small rect each); the cart
 * is a solid.
 */

type Ground = (x: number, z: number) => number;
const RUST: RGB = [0.36, 0.22, 0.13];
const IRON: RGB = [0.24, 0.22, 0.21];
const OLDWOOD: RGB = [0.42, 0.39, 0.34];
const UP: V3 = [0, 1, 0];

/** A blade driven in at a slant: its point in the turf, the hilt standing. */
function sword(kit: SetPieceKit, x: number, z: number, g: number, r: () => number): void {
  const a = r() * Math.PI * 2;
  const tilt = 0.25 + r() * 0.5;
  const dir: V3 = norm([Math.cos(a) * Math.sin(tilt), Math.cos(tilt), Math.sin(a) * Math.sin(tilt)]);
  const sunk = 0.25 + r() * 0.25;
  const L = 0.85;
  const p0: V3 = [x - dir[0] * sunk, g - dir[1] * sunk, z - dir[2] * sunk];
  const p1: V3 = [p0[0] + dir[0] * L, p0[1] + dir[1] * L, p0[2] + dir[2] * L];
  const side = norm(cross(dir, [Math.cos(a + 1.2), 0, Math.sin(a + 1.2)]));
  kit.beam(p0, p1, 0.055, 0.012, side, vary(RUST, r(), 0.2));
  // crossguard and grip, a pommel
  const guard: V3 = p1;
  const gx = norm(cross(dir, side));
  kit.beam([guard[0] - gx[0] * 0.11, guard[1] - gx[1] * 0.11, guard[2] - gx[2] * 0.11], [guard[0] + gx[0] * 0.11, guard[1] + gx[1] * 0.11, guard[2] + gx[2] * 0.11], 0.03, 0.03, dir, IRON);
  const grip: V3 = [p1[0] + dir[0] * 0.14, p1[1] + dir[1] * 0.14, p1[2] + dir[2] * 0.14];
  kit.pole(p1, grip, 0.035, [0.22, 0.17, 0.13]);
  kit.box(grip, gx, dir, 0.06, 0.05, 0.06, IRON);
}

/** A spear: a shaft broken short, leaning in the grass or stuck in the turf, the rusted head on. */
function spear(kit: SetPieceKit, x: number, z: number, g: number, r: () => number, stuck: boolean): void {
  const a = r() * Math.PI * 2;
  const tilt = stuck ? 0.15 + r() * 0.45 : 1.25 + r() * 0.25;
  const dir: V3 = norm([Math.cos(a) * Math.sin(tilt), Math.cos(tilt), Math.sin(a) * Math.sin(tilt)]);
  const L = stuck ? 1.2 + r() * 0.8 : 1.6 + r() * 0.8;
  const p0: V3 = [x - dir[0] * 0.3, g - dir[1] * 0.3 + (stuck ? 0 : 0.03), z - dir[2] * 0.3];
  const p1: V3 = [p0[0] + dir[0] * L, p0[1] + dir[1] * L, p0[2] + dir[2] * L];
  kit.pole(p0, p1, 0.04, vary(OLDWOOD, r(), 0.15));
  if (!stuck || r() < 0.5) {
    // the head at the free end (a stuck one had its butt driven in)
    const h: V3 = [p1[0] + dir[0] * 0.28, p1[1] + dir[1] * 0.28, p1[2] + dir[2] * 0.28];
    const side = norm(cross(dir, [0, 1, 0.01]));
    kit.beam(p1, h, 0.07, 0.016, cross(dir, side), vary(RUST, r(), 0.2));
    void side;
  } else {
    // splintered
    kit.pole(p1, [p1[0] + dir[0] * 0.12 + 0.02, p1[1] + dir[1] * 0.12, p1[2] + dir[2] * 0.12], 0.02, OLDWOOD);
  }
}

/** A shield's iron rim half in the turf, the boss, a board or two of it left. */
function shield(kit: SetPieceKit, x: number, z: number, g: number, r: () => number): void {
  const R = 0.42 + r() * 0.06;
  const yaw = r() * Math.PI * 2;
  const tilt = 0.15 + r() * 0.5;
  // the shield's plane: normal mostly up, tipped toward yaw
  const n: V3 = norm([Math.cos(yaw) * Math.sin(tilt), Math.cos(tilt), Math.sin(yaw) * Math.sin(tilt)]);
  const u = norm(cross(n, [0, 0, 1]));
  const v = cross(n, u);
  // its centre: sunk so the low side of the rim is in the grass
  const c: V3 = [x, g + R * Math.sin(tilt) * 0.2 - 0.04, z];
  const seg = 18;
  const missing = Math.floor(r() * seg);
  for (let i = 0; i < seg; i++) {
    if (i === missing || i === (missing + 1) % seg) continue; // rusted through
    const a0 = (i / seg) * Math.PI * 2;
    const a1 = ((i + 1) / seg) * Math.PI * 2;
    const p0: V3 = [c[0] + (u[0] * Math.cos(a0) + v[0] * Math.sin(a0)) * R, c[1] + (u[1] * Math.cos(a0) + v[1] * Math.sin(a0)) * R, c[2] + (u[2] * Math.cos(a0) + v[2] * Math.sin(a0)) * R];
    const p1: V3 = [c[0] + (u[0] * Math.cos(a1) + v[0] * Math.sin(a1)) * R, c[1] + (u[1] * Math.cos(a1) + v[1] * Math.sin(a1)) * R, c[2] + (u[2] * Math.cos(a1) + v[2] * Math.sin(a1)) * R];
    kit.beam(p0, p1, 0.035, 0.03, n, vary(RUST, r(), 0.25));
  }
  // the boss
  kit.box([c[0] + n[0] * 0.05, c[1] + n[1] * 0.05, c[2] + n[2] * 0.05], u, n, 0.16, 0.08, 0.16, vary(IRON, r(), 0.2));
  // what is left of the boards, grey and split
  const boards = 1 + Math.floor(r() * 3);
  for (let b = 0; b < boards; b++) {
    const off = (b - (boards - 1) / 2) * 0.14 + (r() - 0.5) * 0.04;
    const half = Math.sqrt(Math.max(0, R * R - off * off)) * (0.6 + r() * 0.35);
    const p0: V3 = [c[0] + v[0] * off - u[0] * half, c[1] + v[1] * off - u[1] * half, c[2] + v[2] * off - u[2] * half];
    const p1: V3 = [c[0] + v[0] * off + u[0] * half, c[1] + v[1] * off + u[1] * half, c[2] + v[2] * off + u[2] * half];
    kit.beam(p0, p1, 0.12, 0.02, n, vary([0.38, 0.35, 0.3], r(), 0.15));
  }
}

/** A helmet's bowl, rusted, lying tipped in the grass. */
function helm(kit: SetPieceKit, x: number, z: number, g: number, r: () => number): void {
  const yaw = r() * Math.PI;
  const ax: V3 = [Math.cos(yaw), 0, Math.sin(yaw)];
  const tip = 0.5 + r() * 0.6;
  const ay: V3 = [Math.sin(tip) * ax[2], Math.cos(tip), -Math.sin(tip) * ax[0]];
  // a conical helm: three stacked, narrowing bands and a nasal
  for (let k = 0; k < 3; k++) {
    const s = 0.22 - k * 0.06;
    kit.box([x + ay[0] * k * 0.06, g + 0.06 + ay[1] * k * 0.06, z + ay[2] * k * 0.06], ax, ay, s, 0.07, s, vary(RUST, r(), 0.2));
  }
}

export function layArms(kit: SetPieceKit, x: number, z: number, groundAt: Ground, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 71 + 5);
  const n = 2 + Math.floor(r() * 3);
  for (let i = 0; i < n; i++) {
    const a = r() * Math.PI * 2;
    const d = r() * 1.4;
    const px = x + Math.cos(a) * d;
    const pz = z + Math.sin(a) * d;
    const g = groundAt(px, pz);
    const k = r();
    if (k < 0.3) sword(kit, px, pz, g, r);
    else if (k < 0.55) spear(kit, px, pz, g, r, r() < 0.5);
    else if (k < 0.88) shield(kit, px, pz, g, r);
    else helm(kit, px, pz, g, r);
  }
  return [{ x, z, hw: 0.45, hl: 0.45, yaw: 0 }];
}

/** A wheel: an iron-shod rim of felloes, spokes, a hub. `n` its axle (unit), centre c. */
function wheel(kit: SetPieceKit, c: V3, n: V3, R: number, r: () => number, broken: boolean): void {
  const u = norm(cross(n, Math.abs(n[1]) > 0.9 ? [1, 0, 0] : [0, 1, 0]));
  const v = cross(n, u);
  const seg = 12;
  const gone = broken ? Math.floor(r() * seg) : -1;
  const at = (a: number, rad: number): V3 => [c[0] + (u[0] * Math.cos(a) + v[0] * Math.sin(a)) * rad, c[1] + (u[1] * Math.cos(a) + v[1] * Math.sin(a)) * rad, c[2] + (u[2] * Math.cos(a) + v[2] * Math.sin(a)) * rad];
  for (let i = 0; i < seg; i++) {
    if (i === gone || (broken && i === (gone + 1) % seg)) continue;
    const a0 = (i / seg) * Math.PI * 2;
    const a1 = ((i + 1) / seg) * Math.PI * 2;
    kit.beam(at(a0, R), at(a1, R), 0.09, 0.07, n, vary(OLDWOOD, r(), 0.15));
    kit.beam(at(a0, R + 0.015), at(a1, R + 0.015), 0.07, 0.072, n, vary(RUST, r(), 0.2));
  }
  for (let s = 0; s < 8; s++) {
    if (broken && r() < 0.3) continue;
    const a = (s / 8) * Math.PI * 2;
    kit.beam(at(a, 0.09), at(a, R - 0.04), 0.045, 0.04, n, vary(OLDWOOD, r(), 0.15));
  }
  kit.pole([c[0] - n[0] * 0.12, c[1] - n[1] * 0.12, c[2] - n[2] * 0.12], [c[0] + n[0] * 0.12, c[1] + n[1] * 0.12, c[2] + n[2] * 0.12], 0.2, vary(OLDWOOD, r(), 0.1));
}

/** The baggage cart over on its side, a wheel off, the shafts snapped; crows on and about it. */
export function layBrokenCart(kit: SetPieceKit, x: number, z: number, groundAt: Ground, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 89 + 3);
  const yaw = r() * Math.PI * 2;
  const A: V3 = [Math.cos(yaw), 0, Math.sin(yaw)];
  const S: V3 = [-A[2], 0, A[0]];
  const P = (u: number, v: number, y: number): V3 => [x + A[0] * u + S[0] * v, y, z + A[2] * u + S[2] * v];
  const g = groundAt(x, z);
  // over on its side: the bed stands on its edge, its floor facing -S
  const bedL = 2.3;
  const bedH = 1.1;
  const tilt = 1.15; // not quite over: propped on its rail
  const bn: V3 = norm([-S[0] * Math.sin(tilt), Math.cos(tilt), -S[2] * Math.sin(tilt)]);
  const bv = norm(cross(A, bn));
  const c0: V3 = P(0, 0, g + 0.55);
  // the floor boards
  for (let i = 0; i < 6; i++) {
    const off = (i - 2.5) * (bedH / 6);
    if (r() < 0.12) continue;
    const p0: V3 = [c0[0] + bv[0] * off - A[0] * bedL / 2, c0[1] + bv[1] * off, c0[2] + bv[2] * off - A[2] * bedL / 2];
    const p1: V3 = [p0[0] + A[0] * bedL * (0.8 + r() * 0.2), p0[1], p0[2] + A[2] * bedL * (0.8 + r() * 0.2)];
    kit.beam(p0, p1, bedH / 6 - 0.015, 0.05, bn, vary(OLDWOOD, r(), 0.16));
  }
  // the side boards standing up from the floor (one fallen away)
  for (const sd of [-1, 1]) {
    if (sd > 0 && r() < 0.5) continue;
    const e: V3 = [c0[0] + bv[0] * sd * bedH / 2, c0[1] + bv[1] * sd * bedH / 2, c0[2] + bv[2] * sd * bedH / 2];
    for (let k = 0; k < 2; k++) {
      const h = 0.12 + k * 0.2;
      const q: V3 = [e[0] + bn[0] * h, e[1] + bn[1] * h, e[2] + bn[2] * h];
      kit.beam([q[0] - A[0] * bedL / 2, q[1], q[2] - A[2] * bedL / 2], [q[0] + A[0] * bedL / 2, q[1], q[2] + A[2] * bedL / 2], 0.17, 0.045, bv, vary(OLDWOOD, r(), 0.16));
    }
  }
  // the axle and the wheel left on it, up in the air; the other lying flat in the grass
  const axle: V3 = [c0[0] - bn[0] * 0.25, c0[1] - bn[1] * 0.25, c0[2] - bn[2] * 0.25];
  const up: V3 = [axle[0] + bv[0] * 0.9, axle[1] + bv[1] * 0.9, axle[2] + bv[2] * 0.9];
  const down: V3 = [axle[0] - bv[0] * 0.9, axle[1] - bv[1] * 0.9, axle[2] - bv[2] * 0.9];
  kit.beam(down, up, 0.11, 0.11, A, vary(OLDWOOD, r(), 0.1));
  wheel(kit, up, bv, 0.6, r, false);
  {
    const p = P(1.2 + r(), 1.4 + r() * 0.6, 0);
    p[1] = groundAt(p[0], p[2]) + 0.05;
    wheel(kit, p, norm([0.08, 1, 0.05]), 0.6, r, true);
  }
  // the shafts: one snapped short, one lying in the grass
  {
    const f: V3 = [c0[0] + A[0] * bedL / 2, c0[1], c0[2] + A[2] * bedL / 2];
    kit.pole(f, [f[0] + A[0] * 1.0, groundAt(f[0] + A[0], f[2] + A[2]) + 0.25, f[2] + A[2] * 1.0], 0.08, vary(OLDWOOD, r(), 0.12));
    const q = P(bedL / 2 + 0.6, -0.9, 0);
    q[1] = groundAt(q[0], q[2]) + 0.04;
    kit.pole(q, [q[0] + A[0] * 2.4 + S[0] * 0.4, groundAt(q[0] + A[0] * 2.4, q[2] + A[2] * 2.4) + 0.04, q[2] + A[2] * 2.4 + S[2] * 0.4], 0.075, vary(OLDWOOD, r(), 0.12));
  }
  // crows: on the cart's high rail and about it in the grass
  const top: V3 = [c0[0] + bv[0] * bedH / 2 + bn[0] * 0.3, c0[1] + bv[1] * bedH / 2 + bn[1] * 0.3, c0[2] + bv[2] * bedH / 2 + bn[2] * 0.3];
  layCrow(kit, top[0], top[1] + 0.02, top[2], r() * 6.28);
  for (let i = 0; i < 3 + Math.floor(r() * 3); i++) {
    const a = r() * 6.28;
    const d = 2.5 + r() * 6;
    const px = x + Math.cos(a) * d;
    const pz = z + Math.sin(a) * d;
    layCrow(kit, px, groundAt(px, pz), pz, r() * 6.28);
  }
  return [rectAlong(x, z, A[0], A[2], bedL / 2 + 0.3, 1.1)];
}

/** A crow on the ground (or a rail): body, head and beak, tail, legs; black with a sheen of grey. */
export function layCrow(kit: SetPieceKit, x: number, y: number, z: number, yaw: number): void {
  const F: V3 = [Math.cos(yaw), 0, Math.sin(yaw)];
  const S: V3 = [-F[2], 0, F[0]];
  const B: RGB = [0.05, 0.05, 0.06];
  const tip = 0.35;
  const fy: V3 = norm([F[0] * Math.sin(tip), Math.cos(tip), F[2] * Math.sin(tip)]);
  const fx = norm(cross(fy, S));
  void fx;
  // legs
  for (const sd of [-1, 1]) kit.beam([x + S[0] * sd * 0.03, y, z + S[2] * sd * 0.03], [x + S[0] * sd * 0.03, y + 0.09, z + S[2] * sd * 0.03], 0.012, 0.012, F, [0.1, 0.1, 0.1]);
  // body: tipped forward, longer than tall
  kit.box([x, y + 0.15, z], S, fy, 0.12, 0.13, 0.27, B);
  kit.box([x - F[0] * 0.02, y + 0.17, z - F[2] * 0.02], S, fy, 0.14, 0.08, 0.2, [0.08, 0.08, 0.09]);
  // tail
  kit.beam([x - F[0] * 0.12, y + 0.17, z - F[2] * 0.12], [x - F[0] * 0.3, y + 0.12, z - F[2] * 0.3], 0.08, 0.02, UP, B);
  // head and beak
  const h: V3 = [x + F[0] * 0.15, y + 0.25, z + F[2] * 0.15];
  kit.box(h, S, UP, 0.08, 0.08, 0.09, B);
  kit.beam(h, [h[0] + F[0] * 0.1, h[1] - 0.015, h[2] + F[2] * 0.1], 0.025, 0.025, UP, [0.08, 0.075, 0.07]);
}

/** The mounds of the dead: a marker stone on the crown of one or two, a spear stuck in another, a crow. */
export function layMounds(kit: SetPieceKit, rocks: RockSet, mounds: { x: number; z: number; r: number; h: number }[], groundAt: Ground, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 31 + 7);
  const out: SetPieceObstacle[] = [];
  mounds.forEach((m, i) => {
    const g = groundAt(m.x, m.z);
    if (i % 2 === 0) {
      rocks.put('block', i, m.x + (r() - 0.5) * 0.4, g - 0.35, m.z + (r() - 0.5) * 0.4, 0.55, 1.05 + r() * 0.4, 0.32, r() * 3.14, 0.06 + r() * 0.1, r() * 6.28);
      out.push({ x: m.x, z: m.z, hw: 0.35, hl: 0.35, yaw: 0 });
    } else {
      spear(kit, m.x, m.z, g, r, true);
    }
    // arms at the mound's foot, half grown over
    for (let k = 0; k < 2; k++) {
      const a = r() * 6.28;
      const px = m.x + Math.cos(a) * m.r * 1.1;
      const pz = m.z + Math.sin(a) * m.r * 1.1;
      const gg = groundAt(px, pz);
      if (r() < 0.6) shield(kit, px, pz, gg, r);
      else sword(kit, px, pz, gg, r);
    }
    if (r() < 0.6) layCrow(kit, m.x + m.r * 0.4, groundAt(m.x + m.r * 0.4, m.z) , m.z, r() * 6.28);
  });
  return out;
}
