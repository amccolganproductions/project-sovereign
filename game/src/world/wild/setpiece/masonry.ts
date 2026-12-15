import type { Mesh, Scene, StandardMaterial } from '@babylonjs/core';
import { Matrix, Quaternion, Vector3 } from '@babylonjs/core';
import { type RockShape, createRock } from '../../../render/triplanarRock';
import type { XZ } from '../layout';
import { hash2, rngOf } from '../layout';
import type { RGB, SetPieceKit, SetPieceObstacle, V3 } from './kit';
import { rectAlong, vary } from './kit';

/**
 * STONE FOR THE OLD PLACES — the two kinds of stone Open Country's ruins and
 * monuments are made of.
 *
 * NATURAL STONE (`RockSet`): the place's own rock (the triplanar, stratified,
 * lichened material the outcrops and tors are drawn with, render/
 * triplanarRock.ts), as slabs, blocks and boulders thin-instanced one draw a
 * shape: a barrow's kerb and its passage's orthostats, standing stones, a
 * cairn's heap, the ravine's blocks. Sizes are the stone's real extents.
 *
 * DRESSED STONE (`layRun`, `layRing`): walls built STONE BY STONE on the
 * set-piece kit's box (one draw for every stone in the place), each a
 * coloured box in its course with the dark rubble core behind it, so a
 * broken wall top is really ragged, a fallen course really leaves its gap,
 * and the lying snow settles on every ledge. Courses run level (a wall on a
 * slope buries its lower courses, as a real one does); the top follows the
 * caller's height profile quantised to whole courses; the top may be turfed
 * (a ruin's grassed wall heads) or coped with stones on edge (a dry-stone
 * fold). Openings (a door, a breach) are left out of every course.
 */

type Ground = (x: number, z: number) => number;

// ---------------------------------------------------------------------------
// natural stone
// ---------------------------------------------------------------------------

interface RockSrc {
  mesh: Mesh;
  mats: number[];
  /** The model's extents (x, y, z) and its bottom, so a put can size it in metres. */
  ext: V3;
  minY: number;
}

export class RockSet {
  private readonly src = new Map<RockShape, RockSrc[]>();
  private dirty = false;

  constructor(scene: Scene, mat: StandardMaterial) {
    const SH: [RockShape, number][] = [
      ['slab', 21],
      ['slab', 23],
      ['block', 25],
      ['block', 27],
      ['boulder', 29],
    ];
    for (const [shape, seed] of SH) {
      const m = createRock(scene, `wild:sp:rock:${shape}${seed}`, shape, seed);
      m.material = mat;
      m.isPickable = false;
      m.receiveShadows = true;
      m.setEnabled(false);
      const bb = m.getBoundingInfo().boundingBox;
      const ext: V3 = [bb.maximum.x - bb.minimum.x, bb.maximum.y - bb.minimum.y, bb.maximum.z - bb.minimum.z];
      const list = this.src.get(shape) ?? [];
      list.push({ mesh: m, mats: [], ext, minY: bb.minimum.y });
      this.src.set(shape, list);
    }
  }

  /**
   * A stone of `shape` (variant by `v`), `sx` x `sy` x `sz` metres (sy up),
   * its bottom at `y`, turned `yaw` about the vertical, then tipped `tilt`
   * radians about the horizontal axis at `tiltDir` (its top leans toward
   * tiltDir + 90 deg).
   */
  put(shape: RockShape, v: number, x: number, y: number, z: number, sx: number, sy: number, sz: number, yaw: number, tilt = 0, tiltDir = 0): void {
    const list = this.src.get(shape)!;
    const s = list[Math.abs(Math.floor(v)) % list.length];
    const kx = sx / s.ext[0];
    const ky = sy / s.ext[1];
    const kz = sz / s.ext[2];
    const q = Quaternion.RotationAxis(new Vector3(Math.cos(tiltDir), 0, Math.sin(tiltDir)), tilt).multiply(Quaternion.RotationAxis(Vector3.Up(), yaw));
    // the bottom of the model at y: the pivot sits -minY above it (before the tip, near enough)
    const m = Matrix.Compose(new Vector3(kx, ky, kz), q, new Vector3(x, y - s.minY * ky, z));
    m.copyToArray(s.mats, s.mats.length);
    this.dirty = true;
  }

  commit(): void {
    if (!this.dirty) return;
    this.dirty = false;
    for (const list of this.src.values()) {
      for (const s of list) {
        if (!s.mats.length) {
          s.mesh.setEnabled(false);
          continue;
        }
        s.mesh.setEnabled(true);
        s.mesh.thinInstanceSetBuffer('matrix', new Float32Array(s.mats), 16, true);
        s.mesh.thinInstanceRefreshBoundingInfo(false);
      }
    }
  }

  meshes(): Mesh[] {
    return [...this.src.values()].flat().map((s) => s.mesh);
  }

  dispose(): void {
    for (const m of this.meshes()) m.dispose();
  }
}

/** A cairn: a heap of rounded stones, `r` across its foot, `h` high, a bigger stone or two at its crown. */
export function layCairn(rocks: RockSet, x: number, z: number, r: number, h: number, groundAt: Ground, seed: number): SetPieceObstacle[] {
  const rr = rngOf(seed * 53 + 11);
  const g = Math.min(groundAt(x, z), groundAt(x + r * 0.7, z), groundAt(x - r * 0.7, z), groundAt(x, z + r * 0.7), groundAt(x, z - r * 0.7));
  const layers = Math.max(3, Math.round(h / 0.26));
  for (let k = 0; k < layers; k++) {
    const f = k / layers;
    const R = r * (1 - f * f * 0.8);
    const y = g - 0.12 + f * h;
    const n = Math.max(1, Math.round((Math.PI * R * R) / 0.13));
    for (let i = 0; i < n; i++) {
      const a = rr() * Math.PI * 2;
      const d = R * Math.sqrt(rr());
      const s = 0.28 + rr() * 0.3;
      rocks.put(rr() < 0.55 ? 'boulder' : 'block', i, x + Math.cos(a) * d, y - s * 0.25, z + Math.sin(a) * d, s * 1.3, s * 0.85, s, rr() * 6.28, (rr() - 0.5) * 0.6, rr() * 6.28);
    }
  }
  // the crown stone, set on end
  rocks.put('block', seed, x, g + h * 0.86, z, 0.42, 0.55, 0.32, rr() * 6.28, (rr() - 0.5) * 0.2, rr() * 6.28);
  return [{ x, z, hw: r * 0.75, hl: r * 0.75, yaw: 0 }];
}

// ---------------------------------------------------------------------------
// dressed stone: walls stone by stone
// ---------------------------------------------------------------------------

/** The stone of a wall: a base tone, and the darker stain of damp and core. */
export interface MasonryLook {
  stone: RGB;
  /** The rubble core showing in the gaps (dark). */
  core: RGB;
  /** The turf on a ruin's wall head (null: none). */
  turf: RGB | null;
  /** Stones on edge along the top (a dry-stone wall's cope). */
  cope?: boolean;
  /** Dry stone: smaller courses, no mortar, rougher faces. */
  dry?: boolean;
}

/** 1-D value noise, 0..1. */
export function vn1(s: number, seed: number): number {
  const i = Math.floor(s);
  const f = s - i;
  const a = hash2(i, 17, seed);
  const b = hash2(i + 1, 17, seed);
  const t = f * f * (3 - 2 * f);
  return a + (b - a) * t;
}

/** The course heights of a wall: level beds, each its own thickness, from the base up. */
function coursesOf(n: number, dry: boolean, seed: number): number[] {
  const r = rngOf(seed * 7 + 3);
  const cum = [0];
  // rubble courses: mostly middling, now and then a deep one (a big stone's bed) or a thin levelling course
  for (let k = 0; k < n; k++) {
    const q = r();
    cum.push(cum[k] + (dry ? 0.14 + r() * 0.12 : q < 0.15 ? 0.36 + r() * 0.1 : q < 0.3 ? 0.14 + r() * 0.04 : 0.2 + r() * 0.1));
  }
  return cum;
}

/** What a run of wall is, to the walk and to the cover. */
export interface WallResult {
  /** Rects the walk keeps out of (the wall where it stands knee high or more). */
  obstacles: SetPieceObstacle[];
  /** Low courses (a wall head under 0.55 m): stepped over, never walked through. */
  low: { x: number; z: number; ax: number; az: number; hl: number; hw: number; y: number }[];
  /** Points on the faces with the wall's height there (for ivy and the tumble at its foot). */
  faces: { x: number; z: number; nx: number; nz: number; foot: number; top: number }[];
}

const UP: V3 = [0, 1, 0];

/** Put one dressed stone: centre `p`, along unit `T` (horizontal), sizes l (along), h (up), d (deep). */
function stoneAt(kit: SetPieceKit, p: V3, T: V3, l: number, h: number, d: number, col: RGB, tip = 0, r?: () => number): void {
  let ax: V3 = T;
  let ay: V3 = UP;
  if (tip > 0 && r) {
    // a loose stone: turned and tipped a little
    const a = (r() - 0.5) * tip;
    const b = (r() - 0.5) * tip;
    const c = Math.cos(a);
    const s = Math.sin(a);
    ax = [T[0] * c - T[2] * s, 0, T[0] * s + T[2] * c];
    ay = [Math.sin(b) * ax[2], Math.cos(b), -Math.sin(b) * ax[0]];
    const l2 = Math.hypot(ay[0], ay[1], ay[2]);
    ay = [ay[0] / l2, ay[1] / l2, ay[2] / l2];
    // re-orthogonalise ax against ay
    const dt = ax[0] * ay[0] + ax[1] * ay[1] + ax[2] * ay[2];
    ax = [ax[0] - ay[0] * dt, ax[1] - ay[1] * dt, ax[2] - ay[2] * dt];
    const l3 = Math.hypot(ax[0], ax[1], ax[2]) || 1;
    ax = [ax[0] / l3, ax[1] / l3, ax[2] / l3];
  }
  kit.box(p, ax, ay, l, h, d, col);
}

/** A stone's tone in a wall: the base varied, damper toward the foot, lichen-pale or mossy here and there. */
function toneOf(look: MasonryLook, k: number, ofTop: boolean, r: () => number): RGB {
  let c = vary(look.stone, r(), 0.1);
  // each stone its own: warmer or cooler a little, never a chequer
  const w = (r() - 0.5) * 0.08;
  c = [Math.min(1, c[0] * (1 + w)), c[1], Math.min(1, c[2] * (1 - w))];
  const q = r();
  if (q < 0.1) c = [c[0] * 0.86, c[1] * 0.92, c[2] * 0.72]; // a mossy stone
  else if (q < 0.18) c = [Math.min(1, c[0] * 1.08), Math.min(1, c[1] * 1.08), Math.min(1, c[2] * 0.98)]; // lichen-pale
  if (k < 2) c = [c[0] * 0.9, c[1] * 0.9, c[2] * 0.88];
  if (ofTop && r() < 0.35) c = [c[0] * 0.92, c[1] * 0.98, c[2] * 0.8];
  return c;
}

/**
 * A straight RUN of wall from a to b (x, z), `t` thick, its visible height
 * over the ground at s metres along it given by `top(s)` (<= 0: nothing
 * stands there). `gaps` are [s0, s1] stretches left open full height (a
 * doorway). `ext` carries the courses past each end (corners close).
 */
export function layRun(
  kit: SetPieceKit,
  a: XZ,
  b: XZ,
  t: number,
  top: (s: number) => number,
  look: MasonryLook,
  groundAt: Ground,
  seed: number,
  opts: { gaps?: [number, number][]; ext?: number | [number, number] } = {},
): WallResult {
  const r = rngOf(seed * 131 + 5);
  const dx = b[0] - a[0];
  const dz = b[1] - a[1];
  const len = Math.hypot(dx, dz);
  const out: WallResult = { obstacles: [], low: [], faces: [] };
  if (len < 0.3) return out;
  const T: V3 = [dx / len, 0, dz / len];
  const N: V3 = [-T[2], 0, T[0]];
  // how far the courses run past a (e0) and past b (e1): a corner is closed by ONE run, never two
  const [e0, e1] = typeof opts.ext === 'number' ? [opts.ext, opts.ext] : opts.ext ?? [0, 0];
  const gaps = opts.gaps ?? [];
  const inGap = (s: number, pad = 0) => gaps.some(([g0, g1]) => s > g0 - pad && s < g1 + pad);
  const at = (s: number, c: number): [number, number] => [a[0] + T[0] * s + N[0] * c, a[1] + T[2] * s + N[2] * c];
  // the run's ground and its base (the courses start under the lowest of it)
  const gC = (s: number) => {
    const [x, z] = at(s, 0);
    return groundAt(x, z);
  };
  let gMin = Infinity;
  for (let s = -e0; s <= len + e1 + 1e-6; s += 0.4) for (const c of [-t / 2, 0, t / 2]) gMin = Math.min(gMin, groundAt(...at(s, c)));
  const yB = gMin - 0.32;
  let hMax = 0;
  for (let s = -e0; s <= len + e1; s += 0.3) hMax = Math.max(hMax, gC(s) + top(s) - yB);
  const cum = coursesOf(Math.ceil((hMax + 0.4) / 0.15) + 2, !!look.dry, seed);
  // the wall head at s: the top of the highest whole course under the profile
  const qTop = (s: number): number => {
    const want = gC(s) + top(s);
    if (top(s) <= 0.05) return -Infinity;
    let k = 0;
    while (k + 1 < cum.length && yB + cum[k + 1] <= want + 0.03) k++;
    return yB + cum[k];
  };
  // --- the two faces, course by course
  for (const sd of [-1, 1]) {
    for (let k = 0; k + 1 < cum.length; k++) {
      const y0 = yB + cum[k];
      const y1 = yB + cum[k + 1];
      if (y0 > gMin + hMax) break;
      let s = -e0 + (k % 2 ? 0.18 + r() * 0.12 : r() * 0.1) - 0.2;
      while (s < len + e1) {
        const l = look.dry ? 0.24 + r() * 0.32 : 0.26 + r() * r() * 0.7;
        const s0 = Math.max(-e0, s);
        const s1 = Math.min(len + e1, s + l);
        s += l;
        if (s1 - s0 < 0.12) continue;
        const sc = (s0 + s1) / 2;
        if (inGap(sc, 0.05)) continue;
        const head = qTop(sc);
        if (y1 > head + 0.01) continue;
        const d = 0.22 + r() * 0.1;
        const [fx, fz] = at(sc, sd * (t / 2 - d / 2 + (r() - 0.5) * 0.06));
        if (y1 < groundAt(fx, fz) - 0.03) continue;
        // a stone or two gone near the head, now and then one lower down
        const nearTop = head - y1 < 0.5;
        if (r() < (nearTop ? 0.1 : 0.02)) continue;
        const loose = nearTop ? 0.12 : 0.03;
        stoneAt(kit, [fx, (y0 + y1) / 2, fz], T, s1 - s0 - 0.03, y1 - y0 - 0.02, d, toneOf(look, k, nearTop, r), loose + 0.04, r);
      }
    }
  }
  // --- the core, the head (turf or a cope) and what the walk makes of it
  const piece = 0.5;
  const nP = Math.max(1, Math.ceil((len + e0 + e1) / piece));
  let runStart = -1;
  let runTall = false;
  const flush = (i0: number, i1: number, tall: boolean, hy: number) => {
    const s0 = -e0 + i0 * piece;
    const s1 = Math.min(len + e1, -e0 + i1 * piece);
    const sm = (s0 + s1) / 2;
    const [cx, cz] = at(sm, 0);
    const hl = (s1 - s0) / 2;
    if (hl <= 0.05) return;
    if (tall) out.obstacles.push(rectAlong(cx, cz, T[0], T[2], hl, t / 2 + 0.05));
    else out.low.push({ x: cx, z: cz, ax: T[0], az: T[2], hl, hw: t / 2, y: hy });
  };
  let lowHead = -Infinity;
  for (let i = 0; i < nP; i++) {
    const s0 = -e0 + i * piece;
    const s1 = Math.min(len + e1, s0 + piece);
    const sm = (s0 + s1) / 2;
    const head = Math.min(qTop(s0 + 0.05), qTop(sm), qTop(s1 - 0.05));
    const g = gC(sm);
    const stands = head > g + 0.08 && !inGap(sm, -0.05);
    if (stands) {
      const [cx, cz] = at(sm, 0);
      const ch = head - 0.04 - yB;
      kit.box([cx, yB + ch / 2, cz], T, UP, s1 - s0 + 0.02, ch, t - 0.34, look.core);
      if (look.turf) {
        // the wall head grassed over: a lumpy cap, a tuft standing up out of it
        // in tussocks, not a slab: two or three lumps, turned a little, some of the head left bare
        const tl = s1 - s0;
        for (let q = 0; q < 3; q++) {
          if (r() < 0.3) continue;
          const lump = 0.05 + r() * 0.08;
          const a = (r() - 0.5) * 0.6;
          const ax: V3 = [T[0] * Math.cos(a) - T[2] * Math.sin(a), 0, T[0] * Math.sin(a) + T[2] * Math.cos(a)];
          const [qx, qz] = at(s0 + tl * (0.2 + q * 0.3), (r() - 0.5) * t * 0.35);
          kit.box([qx, head + lump / 2 - 0.03, qz], ax, UP, tl * (0.35 + r() * 0.3), lump, t * (0.35 + r() * 0.35), vary(look.turf, r(), 0.18));
        }
        if (r() < 0.35) {
          const [tx, tz] = at(sm + (r() - 0.5) * 0.3, (r() - 0.5) * t * 0.5);
          kit.box([tx, head + 0.1, tz], T, UP, 0.16 + r() * 0.12, 0.16 + r() * 0.1, 0.16 + r() * 0.12, vary([look.turf[0] * 1.1, look.turf[1] * 1.08, look.turf[2] * 0.9], r(), 0.2));
        }
      } else if (look.cope) {
        // the cope: stones set on edge along the head, leaning a little each way
        for (let s = s0 + 0.07; s < s1; s += 0.13 + r() * 0.04) {
          const [px, pz] = at(s, (r() - 0.5) * 0.04);
          const hh = 0.24 + r() * 0.1;
          const lean = (r() - 0.5) * 0.25;
          const ay = [Math.sin(lean) * T[0], Math.cos(lean), Math.sin(lean) * T[2]] as V3;
          kit.box([px, head + hh / 2 - 0.03, pz], N, ay, t * (0.82 + r() * 0.16), hh, 0.09 + r() * 0.05, vary(look.stone, r(), 0.18));
        }
      } else {
        // a bare head: the core's rubble, a loose stone left lying on it
        if (r() < 0.4) {
          const [px, pz] = at(sm + (r() - 0.5) * 0.3, (r() - 0.5) * t * 0.4);
          stoneAt(kit, [px, head + 0.08, pz], T, 0.3 + r() * 0.2, 0.16, 0.22 + r() * 0.1, toneOf(look, 9, true, r), 0.6, r);
        }
      }
      if (r() < 0.5) for (const sd of [-1, 1]) out.faces.push({ x: at(sm, sd * (t / 2))[0], z: at(sm, sd * (t / 2))[1], nx: N[0] * sd, nz: N[2] * sd, foot: g, top: head });
    }
    // the walk: knee-high wall is a wall; a course or two in the turf is stepped over
    const tall = stands && head - g > 0.55;
    const isLow = stands && !tall;
    const kind = !stands ? 0 : tall ? 2 : 1;
    const prevKind = runStart < 0 ? 0 : runTall ? 2 : 1;
    if (kind !== prevKind) {
      if (runStart >= 0) flush(runStart, i, runTall, lowHead);
      runStart = kind ? i : -1;
      runTall = tall;
      lowHead = -Infinity;
    }
    if (isLow) lowHead = Math.max(lowHead, head + 0.06);
  }
  if (runStart >= 0) flush(runStart, nP, runTall, lowHead);
  return out;
}

/**
 * A RING of wall (a tower's drum, a fold), centre (cx, cz), outer radius
 * `rOut`, `t` thick, its visible height at angle `a` (radians, from +x toward
 * +z) given by `top(a)`; `gaps` are angle ranges left open below `gapTop`
 * metres over the ground (a doorway: courses close over it) or full height
 * when `gapTop` is Infinity (a fold's gate, a breach).
 */
export function layRing(
  kit: SetPieceKit,
  cx: number,
  cz: number,
  rOut: number,
  t: number,
  top: (a: number) => number,
  look: MasonryLook,
  groundAt: Ground,
  seed: number,
  opts: { gaps?: { a0: number; a1: number; top: number }[]; batter?: number } = {},
): WallResult {
  const r = rngOf(seed * 173 + 9);
  const out: WallResult = { obstacles: [], low: [], faces: [] };
  const gaps = opts.gaps ?? [];
  const angIn = (a: number, a0: number, a1: number) => {
    const d = Math.atan2(Math.sin(a - (a0 + a1) / 2), Math.cos(a - (a0 + a1) / 2));
    return Math.abs(d) < (a1 - a0) / 2;
  };
  const gapAt = (a: number, y: number, g: number): boolean => gaps.some((q) => angIn(a, q.a0, q.a1) && y < g + q.top);
  const rm = rOut - t / 2;
  const pt = (a: number, rad: number): [number, number] => [cx + Math.cos(a) * rad, cz + Math.sin(a) * rad];
  const gAt = (a: number) => groundAt(...pt(a, rm));
  let gMin = Infinity;
  for (let i = 0; i < 48; i++) {
    const a = (i / 48) * Math.PI * 2;
    for (const rr of [rOut, rm, rOut - t]) gMin = Math.min(gMin, groundAt(...pt(a, rr)));
  }
  const yB = gMin - 0.32;
  let hMax = 0;
  for (let i = 0; i < 72; i++) {
    const a = (i / 72) * Math.PI * 2;
    hMax = Math.max(hMax, gAt(a) + top(a) - yB);
  }
  const cum = coursesOf(Math.ceil((hMax + 0.4) / 0.15) + 2, !!look.dry, seed);
  const qTop = (a: number): number => {
    const want = gAt(a) + top(a);
    if (top(a) <= 0.05) return -Infinity;
    let k = 0;
    while (k + 1 < cum.length && yB + cum[k + 1] <= want + 0.03) k++;
    return yB + cum[k];
  };
  const batter = opts.batter ?? 0;
  for (const sd of [1, -1]) {
    for (let k = 0; k + 1 < cum.length; k++) {
      const y0 = yB + cum[k];
      const y1 = yB + cum[k + 1];
      if (y0 > gMin + hMax) break;
      // a battered foot: the lowest courses stand out a hand
      const flare = sd > 0 && y1 - gMin < 0.9 ? batter : 0;
      const face = sd > 0 ? rOut + flare : rOut - t;
      let a = r() * 0.2 + (k % 2 ? 0.07 : 0);
      const end = a + Math.PI * 2;
      while (a < end - 0.02) {
        const l = look.dry ? 0.24 + r() * 0.3 : 0.28 + r() * r() * 0.7;
        const da = Math.min(l / face, end - a);
        const ac = a + da / 2;
        a += da;
        const g = gAt(ac);
        if (gapAt(ac, y0 + 0.05, g)) continue;
        const head = qTop(ac);
        if (y1 > head + 0.01) continue;
        const d = 0.24 + r() * 0.1;
        const rad = face + (sd > 0 ? -d / 2 : d / 2) + (r() - 0.5) * 0.03;
        const [fx, fz] = pt(ac, rad);
        if (y1 < groundAt(fx, fz) - 0.03) continue;
        const nearTop = head - y1 < 0.5;
        if (r() < (nearTop ? 0.1 : 0.015)) continue;
        const T: V3 = [-Math.sin(ac), 0, Math.cos(ac)];
        stoneAt(kit, [fx, (y0 + y1) / 2, fz], T, da * face - 0.03, y1 - y0 - 0.02, d, toneOf(look, k, nearTop, r), nearTop ? 0.14 : 0.06, r);
      }
    }
  }
  // the core, the head, and the walk: one facet per ~0.55 m of the middle circumference
  const nF = Math.max(12, Math.round((Math.PI * 2 * rm) / 0.55));
  for (let i = 0; i < nF; i++) {
    const a0 = (i / nF) * Math.PI * 2;
    const a1 = ((i + 1) / nF) * Math.PI * 2;
    const am = (a0 + a1) / 2;
    const g = gAt(am);
    let head = Math.min(qTop(a0 + 0.01), qTop(am), qTop(a1 - 0.01));
    const T: V3 = [-Math.sin(am), 0, Math.cos(am)];
    const fl = ((a1 - a0) * rm) * 1.06;
    const [px, pz] = pt(am, rm);
    // a doorway: the core stops at the lintel, then carries on over
    const door = gaps.find((q) => angIn(am, q.a0, q.a1));
    let foot = yB;
    if (door) {
      if (!Number.isFinite(door.top)) continue;
      foot = g + door.top;
      if (head < foot + 0.2) continue;
    }
    if (head <= g + 0.08) continue;
    const ch = head - 0.04 - foot;
    kit.box([px, foot + ch / 2, pz], T, UP, fl, ch, t - 0.38, look.core);
    if (look.turf) {
      for (let q = 0; q < 2; q++) {
        if (r() < 0.3) continue;
        const lump = 0.05 + r() * 0.08;
        const s = (q - 0.5) * fl * 0.45;
        kit.box([px + T[0] * s, head + lump / 2 - 0.03, pz + T[2] * s], T, UP, fl * (0.35 + r() * 0.25), lump, t * (0.35 + r() * 0.35), vary(look.turf, r(), 0.18));
      }
      if (r() < 0.3) kit.box([px, head + 0.1, pz], T, UP, 0.2, 0.16 + r() * 0.12, 0.2, vary(look.turf, r(), 0.25));
    } else if (look.cope) {
      for (let s = -fl / 2 + 0.06; s < fl / 2; s += 0.13 + r() * 0.04) {
        const q: V3 = [px + T[0] * s, head, pz + T[2] * s];
        const hh = 0.24 + r() * 0.1;
        const lean = (r() - 0.5) * 0.25;
        const N: V3 = [Math.cos(am), 0, Math.sin(am)];
        const ay = [Math.sin(lean) * T[0], Math.cos(lean), Math.sin(lean) * T[2]] as V3;
        kit.box([q[0], head + hh / 2 - 0.03, q[2]], N, ay, t * (0.82 + r() * 0.16), hh, 0.09 + r() * 0.05, vary(look.stone, r(), 0.18));
      }
    } else if (r() < 0.4) {
      stoneAt(kit, [px, head + 0.08, pz], T, 0.3 + r() * 0.2, 0.16, 0.24, toneOf(look, 9, true, r), 0.6, r);
    }
    if (door) continue;
    if (head - g > 0.55) out.obstacles.push(rectAlong(px, pz, T[0], T[2], fl / 2, t / 2 + 0.05));
    else out.low.push({ x: px, z: pz, ax: T[0], az: T[2], hl: fl / 2, hw: t / 2, y: head + 0.06 });
    if (i % 2 === 0) out.faces.push({ x: pt(am, rOut)[0], z: pt(am, rOut)[1], nx: Math.cos(am), nz: Math.sin(am), foot: g, top: head });
  }
  return out;
}

/**
 * TUMBLE: fallen dressed stones lying about (x, z) within `r`, sunk in the
 * turf, a few still bonded in a lump, more of them toward `toward` when given
 * (a spill falls away from its wall).
 */
export function layTumble(kit: SetPieceKit, x: number, z: number, r: number, n: number, look: MasonryLook, groundAt: Ground, seed: number, toward?: [number, number]): void {
  const rr = rngOf(seed * 61 + 13);
  for (let i = 0; i < n; i++) {
    let a = rr() * Math.PI * 2;
    let d = r * Math.sqrt(rr());
    if (toward && rr() < 0.7) {
      a = Math.atan2(toward[1], toward[0]) + (rr() - 0.5) * 1.3;
      d = r * rr();
    }
    const px = x + Math.cos(a) * d;
    const pz = z + Math.sin(a) * d;
    const l = 0.28 + rr() * 0.36;
    const h = 0.16 + rr() * 0.12;
    const dd = 0.2 + rr() * 0.12;
    const g = groundAt(px, pz);
    const yaw = rr() * Math.PI;
    const T: V3 = [Math.cos(yaw), 0, Math.sin(yaw)];
    // sunk: the turf has grown up round most of them
    const sink = h * (0.25 + rr() * 0.45);
    stoneAt(kit, [px, g + h / 2 - sink, pz], T, l, h, dd, toneOf(look, 3, rr() < 0.4, rr), 0.9, rr);
  }
}

/** A run of dressed wall, freestanding (old layouts' "Ruined Wall", the bailey's broken curtain). */
export function layFragment(kit: SetPieceKit, x: number, z: number, along: [number, number], len: number, peak: number, look: MasonryLook, groundAt: Ground, seed: number): WallResult {
  const a: XZ = [x - (along[0] * len) / 2, z - (along[1] * len) / 2];
  const b: XZ = [x + (along[0] * len) / 2, z + (along[1] * len) / 2];
  const top = (s: number) => {
    const u = s / len;
    // broken at both ends, standing highest somewhere along it
    const env = Math.min(1, u / 0.18, (1 - u) / 0.18);
    return env * peak * (0.55 + 0.45 * vn1(s / 1.3, seed)) + 0.12;
  };
  const res = layRun(kit, a, b, 0.85, top, look, groundAt, seed);
  // what came off it lies at its feet
  const n: [number, number] = [-along[1], along[0]];
  for (const sd of [-1, 1]) layTumble(kit, x + n[0] * sd * 1.2, z + n[1] * sd * 1.2, len * 0.35, Math.round(len * 3), look, groundAt, seed + sd * 7, [n[0] * sd, n[1] * sd]);
  return res;
}

/**
 * IVY up a wall face: a patch of dark leaves from the foot, `w` wide, climbing
 * to `h` (thinning toward its top), each leaf a small tile proud of the face.
 */
export function layIvy(kit: SetPieceKit, x: number, z: number, nx: number, nz: number, foot: number, w: number, h: number, seed: number, month: number): void {
  const r = rngOf(seed * 29 + 1);
  const T: V3 = [-nz, 0, nx];
  const N: V3 = [nx, 0, nz];
  const winter = month <= 2 || month >= 12;
  const base: RGB = winter ? [0.24, 0.31, 0.15] : [0.26, 0.38, 0.15];
  const n = Math.round(w * h * 46);
  for (let i = 0; i < n; i++) {
    const v = Math.pow(r(), 0.8);
    const y = foot - 0.05 + v * h;
    // the patch narrows as it climbs, a tongue or two reaching higher
    const half = (w / 2) * (1 - v * 0.6) * (0.7 + 0.3 * vn1(v * 5, seed));
    const u = (r() * 2 - 1) * half;
    const out = 0.02 + r() * 0.06;
    const p: V3 = [x + T[0] * u + N[0] * out, y, z + T[2] * u + N[2] * out];
    const s = 0.12 + r() * 0.12;
    const a = (r() - 0.5) * 1.2;
    const ax: V3 = [T[0] * Math.cos(a), Math.sin(a), T[2] * Math.cos(a)];
    const ay: V3 = [-T[0] * Math.sin(a), Math.cos(a), -T[2] * Math.sin(a)];
    const c = vary(base, r(), 0.3);
    kit.box(p, ax, ay, s, s * (0.8 + r() * 0.3), 0.025, r() < 0.12 ? [c[0] * 1.5, c[1] * 1.35, c[2] * 1.1] : c);
  }
}
