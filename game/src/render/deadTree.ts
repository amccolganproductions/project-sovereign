import { Color3 } from '@babylonjs/core';
import { IconBuilder } from '../world/mapMarkers';

/**
 * DEAD WOOD — a snag that reads as a dead tree and not a lollipop with its
 * crown pulled off, plus the stump and the fallen log a wood is littered with.
 *
 * The heart of it is `branchSkeleton`: a trunk that leans and kinks, limbs
 * that leave it at a real crotch angle, fork two or three ways and taper,
 * each segment a faceted tapered prism (the house's low-poly hand). Dead,
 * the limbs are fewer, thicker and SNAPPED — broken off short, the top gone,
 * the bark silvered and peeling to pale heartwood. Alive and bare (a
 * broadleaf in winter, natureTrees.ts), the same grower makes a fine crown
 * of twigs instead.
 *
 * Model units: height ~1 (base at y = 0, a little root flare sunk below);
 * instances scale to metres.
 */

type V3 = [number, number, number];

export interface SkeletonOpts {
  /** Trunk height (units) before the crown begins. */
  trunk: number;
  /** Trunk radius at the base. */
  radius: number;
  /** Recursion depth for limbs. */
  depth: number;
  /** Children per fork (min, max). */
  forks: [number, number];
  /** Limb length relative to its parent. */
  shrink: number;
  /** Angle (radians) a limb leaves its parent at. */
  spread: number;
  /** Chance a limb is snapped short (dead wood). */
  snap: number;
  /** Bark colours (dark, lit) and the broken heartwood. */
  bark: Color3;
  barkLit: Color3;
  heart: Color3;
  /** How much the limbs reach upward (0 = spreading, 1 = fastigiate). */
  rise: number;
  /** Sides on the trunk (limbs use fewer). */
  sides: number;
  /** Total height the crown reaches toward (units). */
  height: number;
  /** Skip limbs thinner than this (units). */
  minRadius: number;
}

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

const add = (a: V3, b: V3): V3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const scl = (a: V3, k: number): V3 => [a[0] * k, a[1] * k, a[2] * k];
const nrm = (a: V3): V3 => {
  const l = Math.hypot(a[0], a[1], a[2]) || 1;
  return [a[0] / l, a[1] / l, a[2] / l];
};
const crs = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];

/** A frame round axis `d`. */
function frame(d: V3): [V3, V3] {
  const ref: V3 = Math.abs(d[1]) < 0.9 ? [0, 1, 0] : [1, 0, 0];
  const u = nrm(crs(d, ref));
  const v = nrm(crs(d, u));
  return [u, v];
}

/** A tapered faceted prism from a (radius ra) to b (radius rb). */
export function limb(b: IconBuilder, a: V3, e: V3, ra: number, rb: number, sides: number, dark: Color3, lit: Color3, capEnd?: Color3): void {
  const d = nrm([e[0] - a[0], e[1] - a[1], e[2] - a[2]]);
  const [u, v] = frame(d);
  const ring = (c: V3, r: number, i: number): V3 => {
    const t = (i / sides) * Math.PI * 2;
    return add(c, add(scl(u, Math.cos(t) * r), scl(v, Math.sin(t) * r)));
  };
  for (let i = 0; i < sides; i++) {
    const tm = ((i + 0.5) / sides) * Math.PI * 2;
    const out = nrm(add(scl(u, Math.cos(tm)), scl(v, Math.sin(tm))));
    // light from above: faces turned up are the lit bark
    const c = out[1] > 0.15 ? lit : dark;
    b.quad(ring(a, ra, i), ring(a, ra, i + 1), ring(e, rb, i + 1), ring(e, rb, i), c, out);
  }
  if (capEnd && rb > 0.004) {
    // a broken end: the pale heartwood, a little splintered
    const pts: V3[] = [];
    for (let i = 0; i < sides; i++) pts.push(ring(e, rb, i));
    const tip = add(e, scl(d, rb * 0.6));
    for (let i = 0; i < sides; i++) b.tri(pts[i], pts[(i + 1) % sides], i % 2 ? tip : e, capEnd, d);
  }
}

/**
 * Grow a trunk and its limbs into `b`. Returns the tips (where a live tree
 * hangs its foliage) with their radii.
 */
export function branchSkeleton(b: IconBuilder, seed: number, o: SkeletonOpts): { p: V3; r: number }[] {
  const r = rng(seed);
  const tips: { p: V3; r: number }[] = [];
  // the trunk: a few kinked segments leaning a little
  const lean: V3 = [(r() - 0.5) * 0.12, 1, (r() - 0.5) * 0.12];
  const segs = 4;
  let p: V3 = [0, -0.08, 0];
  let rad = o.radius;
  // root flare
  limb(b, [0, -0.12, 0], [0, 0.05, 0], o.radius * 1.55, o.radius * 1.05, o.sides, o.bark, o.barkLit);
  const trunkTop = o.trunk;
  let dir = nrm(lean);
  const trunkPts: { p: V3; r: number; d: V3 }[] = [];
  for (let s = 0; s < segs; s++) {
    const len = trunkTop / segs;
    dir = nrm(add(dir, [(r() - 0.5) * 0.18, 0, (r() - 0.5) * 0.18]));
    const q = add(p, scl(dir, len + (s === 0 ? 0.08 : 0)));
    const r2 = o.radius * (1 - 0.4 * ((s + 1) / segs));
    limb(b, p, q, rad, r2, o.sides, o.bark, o.barkLit);
    trunkPts.push({ p: q, r: r2, d: dir });
    p = q;
    rad = r2;
  }
  // limbs: from the upper trunk, round it, and from the top
  const grow = (from: V3, d: V3, len: number, rr: number, depth: number) => {
    if (rr < o.minRadius) {
      tips.push({ p: from, r: rr });
      return;
    }
    const snapped = depth < o.depth && r() < o.snap;
    const L = snapped ? len * (0.25 + 0.35 * r()) : len;
    // a limb bends: two segments, the second turning upward (or drooping)
    const mid = add(from, scl(d, L * 0.5));
    const bend = nrm(add(d, [(r() - 0.5) * 0.35, (o.rise - 0.3) * 0.5, (r() - 0.5) * 0.35]));
    const end = add(mid, scl(bend, L * 0.5));
    const rm = rr * 0.82;
    const re = rr * (snapped ? 0.7 : 0.62);
    limb(b, from, mid, rr, rm, Math.max(3, o.sides - 2), o.bark, o.barkLit);
    limb(b, mid, end, rm, re, Math.max(3, o.sides - 2), o.bark, o.barkLit, snapped ? o.heart : undefined);
    if (snapped || depth <= 0) {
      if (!snapped) tips.push({ p: end, r: re });
      return;
    }
    const n = o.forks[0] + Math.floor(r() * (o.forks[1] - o.forks[0] + 1));
    const phase = r() * Math.PI * 2;
    for (let k = 0; k < n; k++) {
      const [u, v] = frame(bend);
      const a = phase + (k / n) * Math.PI * 2 + (r() - 0.5) * 0.6;
      const spread = o.spread * (0.7 + 0.6 * r());
      const side = add(scl(u, Math.cos(a)), scl(v, Math.sin(a)));
      let nd = nrm(add(scl(bend, Math.cos(spread)), scl(side, Math.sin(spread))));
      nd = nrm(add(nd, [0, o.rise * 0.35, 0]));
      grow(end, nd, len * o.shrink * (0.8 + 0.4 * r()), re * (0.7 + 0.15 * r()), depth - 1);
    }
  };
  // main limbs leave the upper half of the trunk
  const top = trunkPts[trunkPts.length - 1];
  const mains = 3 + Math.floor(r() * 3);
  const crownLen = Math.max(0.15, o.height - o.trunk);
  for (let k = 0; k < mains; k++) {
    const at = trunkPts[Math.min(trunkPts.length - 1, 1 + Math.floor(r() * (trunkPts.length - 1)))];
    const a = (k / mains) * Math.PI * 2 + r() * 0.8;
    const out: V3 = [Math.cos(a), 0, Math.sin(a)];
    const d = nrm(add(scl(at.d, 0.55 + o.rise * 0.6), scl(out, 0.85)));
    grow(at.p, d, crownLen * (0.55 + 0.3 * r()), at.r * (0.55 + 0.15 * r()), o.depth);
  }
  // the leader
  grow(top.p, nrm(add(top.d, [(r() - 0.5) * 0.3, 0.6, (r() - 0.5) * 0.3])), crownLen * 0.6, top.r * 0.8, o.depth);
  return tips;
}

// ---------------------------------------------------------------------------
// The dead
// ---------------------------------------------------------------------------

const SILVER = new Color3(0.47, 0.45, 0.42);
const SILVER_LIT = new Color3(0.6, 0.58, 0.54);
const HEART = new Color3(0.72, 0.62, 0.48);
const DARK_BARK = new Color3(0.24, 0.2, 0.16);
const DARK_BARK_LIT = new Color3(0.32, 0.27, 0.21);

/** A standing dead tree: silvered, the top snapped, a few stag-headed limbs. */
export function deadTreeModel(seed: number, close: boolean): IconBuilder {
  const b = new IconBuilder();
  branchSkeleton(b, seed, {
    trunk: 0.5,
    radius: 0.055,
    depth: close ? 3 : 1,
    forks: [2, 3],
    shrink: 0.62,
    spread: 0.62,
    snap: 0.42,
    bark: SILVER,
    barkLit: SILVER_LIT,
    heart: HEART,
    rise: 0.75,
    sides: close ? 7 : 5,
    height: 1.0,
    minRadius: close ? 0.004 : 0.012,
  });
  return b;
}

/** A broken stump: a short ragged trunk, the break jagged, bark half gone. */
export function stumpModel(seed: number): IconBuilder {
  const b = new IconBuilder();
  const r = rng(seed);
  const sides = 8;
  const h = 0.35 + r() * 0.25;
  limb(b, [0, -0.1, 0], [0, 0.05, 0], 0.62, 0.48, sides, DARK_BARK, DARK_BARK_LIT);
  limb(b, [0, 0.05, 0], [0, h, 0], 0.48, 0.42, sides, DARK_BARK, DARK_BARK_LIT);
  // the break: a jagged crown of splinters round a pale core
  const top: V3[] = [];
  for (let i = 0; i < sides; i++) {
    const a = (i / sides) * Math.PI * 2;
    top.push([Math.cos(a) * 0.42, h, Math.sin(a) * 0.42]);
  }
  for (let i = 0; i < sides; i++) {
    const a0 = (i / sides) * Math.PI * 2;
    const spl: V3 = [Math.cos(a0 + 0.3) * 0.3, h + 0.08 + r() * 0.35, Math.sin(a0 + 0.3) * 0.3];
    b.tri(top[i], top[(i + 1) % sides], spl, HEART, [Math.cos(a0), 0.4, Math.sin(a0)]);
    b.tri(top[i], spl, [0, h + 0.04, 0], HEART.scale(0.85), [0, 1, 0]);
  }
  return b;
}

/** A fallen log along x (length 1, radius ~0.08), lying on the ground. */
export function logModel(seed: number): IconBuilder {
  const b = new IconBuilder();
  const r = rng(seed);
  const rad = 0.075 + r() * 0.02;
  const a: V3 = [-0.5, rad * 0.85, 0];
  const m: V3 = [0.02, rad * 0.8, (r() - 0.5) * 0.04];
  const e: V3 = [0.5, rad * 0.7, (r() - 0.5) * 0.05];
  limb(b, a, m, rad, rad * 0.92, 7, DARK_BARK, DARK_BARK_LIT);
  limb(b, m, e, rad * 0.92, rad * 0.78, 7, DARK_BARK, DARK_BARK_LIT, HEART);
  // the root plate end
  for (let i = 0; i < 6; i++) {
    const t = (i / 6) * Math.PI * 2;
    limb(b, a, [a[0] - 0.05, a[1] + Math.cos(t) * rad * 1.8, a[2] + Math.sin(t) * rad * 1.8], rad * 0.4, rad * 0.12, 3, DARK_BARK, DARK_BARK_LIT);
  }
  // a snapped side branch
  limb(b, [0.1, rad * 1.5, 0], [0.18, rad * 4.5, 0.06], rad * 0.3, rad * 0.18, 4, DARK_BARK, DARK_BARK_LIT, HEART);
  return b;
}
