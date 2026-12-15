import type { Mesh, Scene } from '@babylonjs/core';
import { Color3, StandardMaterial } from '@babylonjs/core';
import { addCloudShadow } from '../../render/cloudShadow';
import { addSnow, sceneSnow } from '../../render/snowCover';
import type { GroundMark } from './groundField';
import type { WildLandmark, WildLayout, WildMass, XZ } from './layout';
import { hash2, insidePoly, rngOf, segDist } from './layout';
import type { MillDrive } from '../machines/drive';
import { type Spinner, buildWheel, wheelWaterOf } from './mill';
import type { PlumeVent } from './plume';
import type { RGB, SetPieceKit, SetPieceObstacle, ShapeGroup, V3 } from './setpiece/kit';
import { cross, groupBase, norm, rectAlong, vary, wind } from './setpiece/kit';
import type { MasonryLook } from './setpiece/masonry';
import { layRun } from './setpiece/masonry';
import { type WayLine, spansLess, wayClearance, wayGaps, waysOf } from './ways';

/**
 * THE LOWLAND'S WORKS (S3b) — what the lowland built landmarks and the
 * branch kinds stand round their buildings, from the server's `massing`
 * (db/wild_map's S3b contract), on the SET-PIECE KIT (the settlement kit's
 * detail material: the same grade, cloud shade, lying snow and shadows as
 * the wreck and the jetties):
 *
 *   clamp     a charcoal burner's clamp: a dome of stacked billets under its
 *             skin of turf and dust, the billets showing where the skin has
 *             slipped, vents round its foot and its crown seeping thin smoke
 *             (wild/plume.ts), a ladder against it, hurdle screens on its
 *             windward side, the ground charred black round it. The SPENT
 *             clamp (h 0.3) is a black ring of charcoal and grey ash, the
 *             drawn charcoal heaped beside it and the rake left on the heap.
 *   palisade  a closed ring with one gate: TIMBER h >= 1.7 is a palisade of
 *             sharpened stakes of varying height, leaning a little out, two
 *             rails lashed along the inside and raking shores, the gate two
 *             taller posts under a lintel with a pair of hurdle leaves swung
 *             in; TIMBER under 1.7 is a farmyard's post-and-rail fence with a
 *             five-bar field gate hung open; STONE is a cloister's low coped
 *             wall (setpiece/masonry.ts, stone by stone) with dressed piers at
 *             its gateway. Every run is a nav rect (the walk keeps off the
 *             stakes); the gate's gap is left wide enough for the walk's
 *             coarse outdoor grid to pass it.
 *   wheel     a watermill's wheel (wild/mill.ts) turning in its race beside
 *             the mill wall on its axle and outer bearing post, white water
 *             thrown off its floats; an UNDERSHOT wheel in the race (the
 *             server's sculpted mill race, or a river that runs past) has a
 *             sluice across the race upstream, an OVERSHOT one (no water at
 *             the wall) is fed by a timber launder on trestles.
 *   the HIDEOUT's hollow: the floor round the den trodden dark, a fire pit
 *             before the door with its stones, ash, a tripod and pot, a thin
 *             smoke; the FARMSTEAD's yard trodden to mud inside the fence.
 *
 * Old layouts (no such blocks) draw nothing here.
 */

export interface LowWorks {
  obstacles: SetPieceObstacle[];
  /** Where the cover must not grow up through (a clamp, the fire pit). */
  clears: SetPieceObstacle[];
  /** Worked ground for the fields (charred, trodden). */
  marks: GroundMark[];
  /** Smoke and splash. */
  vents: PlumeVent[];
  /** The way the place's smoke drifts (a windmill's sails face the wind), or null for the default. */
  wind: [number, number] | null;
  /** Turning parts (the mill wheel) and their meshes. */
  spinners: Spinner[];
  meshes: Mesh[];
}

const UP: V3 = [0, 1, 0];
const STAKE: RGB = [0.44, 0.38, 0.31];
const STAKE_OLD: RGB = [0.5, 0.47, 0.42];
const HAZEL: RGB = [0.45, 0.39, 0.29];
const RAIL: RGB = [0.4, 0.34, 0.27];
const ROPE: RGB = [0.5, 0.44, 0.33];
const CHAR: RGB = [0.08, 0.075, 0.07];
const ASH: RGB = [0.5, 0.49, 0.47];

type Ground = (x: number, z: number) => number;

export function buildLowWorks(
  kit: SetPieceKit,
  L: WildLayout,
  groundAt: Ground,
  mason: MasonryLook,
  /** A new-plan mill's drive (world/machines/drive.ts): the wheel turns by it, its sluice is drawn by it. */
  mill: MillDrive | null = null,
): LowWorks | null {
  const lm = L.landmark;
  const ws = L.work_state;
  const st = ws?.build_stage != null ? Math.max(0, Math.min(3, Math.floor(ws.build_stage))) : null;
  if (!lm) {
    if (st == null) return null;
    const out: LowWorks = { obstacles: [], clears: [], marks: [], vents: [], wind: null, spinners: [], meshes: [] };
    layConstructionYard(kit, L, groundAt, out, st, !!ws?.abandoned, waysOf(L));
    kit.commit();
    return out;
  }
  const has = (s: string) => lm.massing.some((m) => m.shape === s);
  const hideout = /bandit|hideout/i.test(lm.kind);
  const farm = /farm/i.test(lm.kind);
  const vineyard = lm.kind === 'Vineyard';
  if (!has('clamp') && !has('palisade') && !has('wheel') && !hideout && !vineyard && st == null) return null;
  const workCond = ws?.condition ?? 100;
  const out: LowWorks = { obstacles: [], clears: [], marks: [], vents: [], wind: null, spinners: [], meshes: [] };
  const sails = lm.massing.find((m) => m.shape === 'sails');
  if (sails) {
    // the sails face into the wind: it blows from their face toward the tower's back
    const t = ((sails.yaw ?? lm.yaw) * Math.PI) / 180;
    out.wind = [-Math.sin(t), Math.cos(t)];
  }
  const tips = kit.group('stakeTips');
  const dome = kit.group('clamp');
  // a burning clamp is warm: the snow does not lie on its skin as it lies on the dead one (its own material)
  let hot: ShapeGroup | null = null;
  const hotGroup = () => (hot ??= kit.group('clampHot', { mat: hotClampMaterial(kit.scene) }));
  let k = 0;
  const ways = waysOf(L);
  for (const m of lm.massing) {
    const seed = 7300 + k++ * 131;
    try {
      if (m.shape === 'palisade') layPalisade(kit, tips, m, groundAt, mason, out, seed, farm, ways);
      else if (m.shape === 'clamp') layClamp(kit, m.smoking !== false && m.h > 0.8 && workCond > 0 ? hotGroup() : dome, m, groundAt, out, seed, out.wind ?? [0.8, 0.35], clearOfBuilding(lm), workCond);
      else if (m.shape === 'wheel') layWheel(kit, L, m, groundAt, out, mill);
    } catch (err) {
      // one piece that will not build must not take the place with it
      console.error(`[wild] the ${lm.kind}'s ${m.shape} failed:`, err);
    }
  }
  if (hideout) {
    try {
      layHollow(kit, L, groundAt, out);
    } catch (err) {
      console.error('[wild] the hideout hollow failed:', err);
    }
  }
  if (farm) {
    const fence = lm.massing.find((m) => m.shape === 'palisade' && m.ring && m.ring.length >= 4);
    if (fence) out.marks.push({ x: fence.x, z: fence.z, r0: 2.2, r1: 2.2, poly: fence.ring!.slice(0, -1), wear: 0.42, contact: 0.12 });
  }
  if (vineyard) {
    try {
      layVineyardRows(kit, L, groundAt, out, ways);
    } catch (err) {
      console.error('[wild] the vineyard terraces failed:', err);
    }
  }
  if (st != null) layConstructionYard(kit, L, groundAt, out, st, !!ws?.abandoned, ways);
  kit.commit();
  console.info(
    `[wild] the ${lm.kind}'s works: ${lm.massing.filter((m) => m.shape === 'palisade').length} palisades, ${lm.massing.filter((m) => m.shape === 'clamp').length} clamps${has('wheel') ? ', a mill wheel' : ''}; ${out.obstacles.length} nav rects, ${out.vents.length} vents`,
  );
  return out;
}

/** The settlement kit's detail material (render/settlementKit detailOf) but holding hardly any snow. */
function hotClampMaterial(scene: Scene): StandardMaterial {
  const m = new StandardMaterial('mat:wild:clampHot', scene);
  m.diffuseColor = Color3.White();
  m.specularColor = Color3.Black();
  m.ambientColor = Color3.White();
  m.maxSimultaneousLights = 8;
  addCloudShadow(m, { outdoorOnly: true });
  addSnow(m, sceneSnow(scene), { hold: 0.15 });
  return m;
}

// ---------------------------------------------------------------------------
// small shapes
// ---------------------------------------------------------------------------

/** A pointed tip: a six-sided cone from `base` along unit `dir`, `r` its base radius. */
function cone(g: ShapeGroup, base: V3, dir: V3, r: number, len: number, col: RGB): void {
  const a = norm(Math.abs(dir[1]) > 0.9 ? cross([1, 0, 0], dir) : cross(UP, dir));
  const b = cross(dir, a);
  const n = 6;
  const b0 = groupBase(g);
  for (let i = 0; i < n; i++) {
    const t = (i / n) * Math.PI * 2;
    g.pos.push(base[0] + (a[0] * Math.cos(t) + b[0] * Math.sin(t)) * r, base[1] + (a[1] * Math.cos(t) + b[1] * Math.sin(t)) * r, base[2] + (a[2] * Math.cos(t) + b[2] * Math.sin(t)) * r);
    g.col.push(col[0], col[1], col[2], 1);
  }
  g.pos.push(base[0] + dir[0] * len, base[1] + dir[1] * len, base[2] + dir[2] * len);
  g.col.push(col[0] * 0.9, col[1] * 0.9, col[2] * 0.9, 1);
  const tip = b0 + n;
  for (let i = 0; i < n; i++) {
    const p = b0 + i;
    const q = b0 + ((i + 1) % n);
    const t = ((i + 0.5) / n) * Math.PI * 2;
    wind(g.pos, g.idx, p, q, tip, [a[0] * Math.cos(t) + b[0] * Math.sin(t), a[1] * Math.cos(t) + b[1] * Math.sin(t), a[2] * Math.cos(t) + b[2] * Math.sin(t)]);
  }
}

/** A woven hurdle leaf from its hinge `p0` along unit (horizontal) `dir`, `w` wide, `h` tall. */
function hurdle(kit: SetPieceKit, p0: XZ, dir: XZ, w: number, h: number, groundAt: Ground, r: () => number): void {
  const at = (s: number, y: number): V3 => {
    const x = p0[0] + dir[0] * s;
    const z = p0[1] + dir[1] * s;
    return [x, groundAt(x, z) + y, z];
  };
  // the stiles and the zales (the uprights the rods are woven round)
  const n = Math.max(5, Math.round(w / 0.2));
  for (let i = 0; i <= n; i++) {
    const s = (i / n) * w;
    const stile = i === 0 || i === n;
    kit.pole(at(s, stile ? -0.1 : 0.05), at(s, h + (stile ? 0.12 : 0.02)), stile ? 0.075 : 0.035, vary(HAZEL, r(), 0.15));
  }
  // the weave: rods round the zales in bands, alternately in and out
  const nx = -dir[1];
  const nz = dir[0];
  for (let y = 0.12; y < h; y += 0.11) {
    const o = (Math.round(y / 0.11) % 2 ? 1 : -1) * 0.02;
    const a = at(0.02, y);
    const b = at(w - 0.02, y);
    kit.pole([a[0] + nx * o, a[1], a[2] + nz * o], [b[0] + nx * o, b[1], b[2] + nz * o], 0.045, vary(HAZEL, r(), 0.2));
  }
}

// ---------------------------------------------------------------------------
// the palisade, the fence and the cloister wall
// ---------------------------------------------------------------------------

function layPalisade(kit: SetPieceKit, tips: ShapeGroup, m: WildMass, groundAt: Ground, mason: MasonryLook, out: LowWorks, seed: number, farm: boolean, ways: readonly WayLine[]): void {
  const ring0 = m.ring;
  if (!ring0 || ring0.length < 4) {
    console.warn('[wild] a palisade with no ring is not drawn');
    return;
  }
  const pts: XZ[] = ring0.map((p) => [p[0], p[1]] as XZ);
  const f0 = pts[0];
  const fl = pts[pts.length - 1];
  if (Math.hypot(f0[0] - fl[0], f0[1] - fl[1]) > 0.05) pts.push([f0[0], f0[1]]);
  const n = pts.length - 1;
  let cx = 0;
  let cz = 0;
  for (let i = 0; i < n; i++) {
    cx += pts[i][0] / n;
    cz += pts[i][1] / n;
  }
  const H = Math.max(0.9, m.h || 2.4);
  const kind: 'stakes' | 'fence' | 'stone' = m.material === 'stone' ? 'stone' : H < 1.7 || farm ? 'fence' : 'stakes';
  // the gate's half width: wide enough that the walk's 1.5-3 m outdoor cells still pass it
  const gapHalf = kind === 'stone' ? 1.6 : kind === 'fence' ? 1.85 : 1.75;
  let gi = -1;
  let gs = 0;
  if (m.gate) {
    let bd = Infinity;
    for (let i = 0; i < n; i++) {
      const q = segDist(m.gate[0], m.gate[1], pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]);
      if (q.d < bd) {
        bd = q.d;
        gi = i;
        gs = q.t * Math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]);
      }
    }
  }
  const r = rngOf(seed);
  const look: MasonryLook = { ...mason, cope: true, turf: null };
  for (let i = 0; i < n; i++) {
    const a = pts[i];
    const b = pts[i + 1];
    const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
    if (len < 0.3) continue;
    const u: XZ = [(b[0] - a[0]) / len, (b[1] - a[1]) / len];
    // outward: away from the ring's middle
    let nv: XZ = [-u[1], u[0]];
    const mx = (a[0] + b[0]) / 2;
    const mz = (a[1] + b[1]) / 2;
    if ((mx - cx) * nv[0] + (mz - cz) * nv[1] < 0) nv = [-nv[0], -nv[1]];
    let g0 = 0;
    let g1 = 0;
    const holes: [number, number][] = [];
    if (i === gi) {
      g0 = Math.max(0, gs - gapHalf);
      g1 = Math.min(len, gs + gapHalf);
      holes.push([g0, g1]);
    }
    // A FENCE NEVER RUNS ACROSS A WAY (bug 10-29): wherever a road, the track or a path crosses or
    // joins this run (the server routes the track through the gate, but a door's path, a road that
    // skirts the yard or an old map's track may still meet it), the run opens there, a body's width
    // either side, and the runs either side end in stout posts. The gate's own gap needs nothing more.
    const crossings = wayGaps(ways, a, b, 0.7).filter(([c0, c1]) => !(i === gi && c0 >= g0 - 0.6 && c1 <= g1 + 0.6));
    holes.push(...crossings);
    const merged: [number, number][] = [];
    for (const h of [...holes].sort((p, q) => p[0] - q[0])) {
      const last = merged[merged.length - 1];
      if (last && h[0] <= last[1] + 0.4) last[1] = Math.max(last[1], h[1]);
      else merged.push([h[0], h[1]]);
    }
    const spans = spansLess(len, merged);
    if (kind !== 'stone' && crossings.length) {
      for (const [c0, c1] of merged) {
        for (const s of [c0, c1]) {
          // the run's ends (a corner stands there) and the gate's own posts need none
          if (s < 0.05 || s > len - 0.05) continue;
          if (i === gi && Math.abs(s - g0) < 0.05 && c0 >= g0 - 0.05) continue;
          if (i === gi && Math.abs(s - g1) < 0.05 && c1 <= g1 + 0.05) continue;
          const px = a[0] + u[0] * s;
          const pz = a[1] + u[1] * s;
          const gy = groundAt(px, pz);
          kit.beam([px, gy - 0.5, pz], [px, gy + H + 0.25, pz], 0.24, 0.24, [nv[0], 0, nv[1]], vary(STAKE, r(), 0.12));
        }
      }
    }
    for (const [s0, s1] of spans) {
      if (s1 - s0 < 0.25) continue;
      const A: XZ = [a[0] + u[0] * s0, a[1] + u[1] * s0];
      const B: XZ = [a[0] + u[0] * s1, a[1] + u[1] * s1];
      if (kind === 'stone') {
        const res = layRun(kit, A, B, 0.55, () => H, look, groundAt, seed + i * 17 + Math.round(s0 * 3), { ext: 0.28 });
        out.obstacles.push(...res.obstacles);
        if (!res.obstacles.length) out.obstacles.push(rectAlong((A[0] + B[0]) / 2, (A[1] + B[1]) / 2, u[0], u[1], (s1 - s0) / 2, 0.4));
      } else {
        if (kind === 'stakes') layStakes(kit, tips, A, B, u, nv, H, groundAt, r);
        else layFence(kit, A, B, u, nv, H, groundAt, r);
        out.obstacles.push(rectAlong((A[0] + B[0]) / 2, (A[1] + B[1]) / 2, u[0], u[1], (s1 - s0) / 2 + 0.1, kind === 'stakes' ? 0.35 : 0.2));
      }
    }
    if (i === gi) layGate(kit, kind, a, u, nv, g0, g1, H, groundAt, look, out, r);
  }
}

/** A run of sharpened stakes from A to B (outward `nv`), `H` high, rails and shores on the inside. */
function layStakes(kit: SetPieceKit, tips: ShapeGroup, A: XZ, B: XZ, u: XZ, nv: XZ, H: number, groundAt: Ground, r: () => number): void {
  const len = Math.hypot(B[0] - A[0], B[1] - A[1]);
  const step = 0.27;
  const count = Math.max(1, Math.round(len / step));
  // the whole run leans a touch outward, each stake its own way a little more
  const lean0 = 0.035;
  for (let k = 0; k < count; k++) {
    const s = ((k + 0.5) / count) * len;
    const x = A[0] + u[0] * s + nv[0] * (r() - 0.5) * 0.06;
    const z = A[1] + u[1] * s + nv[1] * (r() - 0.5) * 0.06;
    const g = groundAt(x, z);
    const d = 0.21 + r() * 0.08;
    const hh = H * (0.84 + r() * 0.26);
    const lo = lean0 + (r() - 0.5) * 0.05;
    const la = (r() - 0.5) * 0.04;
    const dir = norm([nv[0] * lo + u[0] * la, 1, nv[1] * lo + u[1] * la]);
    const foot: V3 = [x, g - 0.5, z];
    const shaft = hh + 0.5 - 0.3;
    const top: V3 = [foot[0] + dir[0] * shaft, foot[1] + dir[1] * shaft, foot[2] + dir[2] * shaft];
    const c = vary(r() < 0.18 ? STAKE_OLD : STAKE, r(), 0.16);
    kit.pole(foot, top, d, c);
    cone(tips, top, dir, d * 0.5, 0.3 + r() * 0.08, [c[0] * 1.08, c[1] * 1.05, c[2]]);
  }
  // the rails along the inside, lashed to the stakes; raking shores every few metres
  const inX = -nv[0] * 0.24;
  const inZ = -nv[1] * 0.24;
  const bays = Math.max(1, Math.round(len / 2.6));
  for (const hr of [0.75, H - 0.5]) {
    let prev: V3 | null = null;
    for (let j = 0; j <= bays; j++) {
      const s = (j / bays) * len;
      const x = A[0] + u[0] * s + inX;
      const z = A[1] + u[1] * s + inZ;
      const p: V3 = [x, groundAt(x, z) + hr, z];
      if (prev) kit.pole(prev, p, 0.12, vary(RAIL, r(), 0.12));
      // a lashing round the rail at a stake
      kit.box([p[0], p[1], p[2]], [u[0], 0, u[1]], UP, 0.09, 0.17, 0.2, vary(ROPE, r(), 0.15));
      prev = p;
    }
  }
  for (let s = 1.6; s < len - 0.8; s += 5.5 + r() * 2) {
    const x = A[0] + u[0] * s + inX;
    const z = A[1] + u[1] * s + inZ;
    const top: V3 = [x, groundAt(x, z) + H * 0.62, z];
    const fx = x - nv[0] * 1.5;
    const fz = z - nv[1] * 1.5;
    kit.pole([fx, groundAt(fx, fz) - 0.15, fz], top, 0.13, vary(RAIL, r(), 0.15));
  }
}

/** A post-and-rail fence from A to B: posts every ~2.4 m, three split rails between them. */
function layFence(kit: SetPieceKit, A: XZ, B: XZ, u: XZ, nv: XZ, H: number, groundAt: Ground, r: () => number): void {
  const len = Math.hypot(B[0] - A[0], B[1] - A[1]);
  const bays = Math.max(1, Math.round(len / 2.4));
  const posts: V3[] = [];
  for (let j = 0; j <= bays; j++) {
    const s = (j / bays) * len;
    const x = A[0] + u[0] * s;
    const z = A[1] + u[1] * s;
    const g = groundAt(x, z);
    const ph = H + 0.08 + r() * 0.1;
    const lean = (r() - 0.5) * 0.05;
    const top: V3 = [x + nv[0] * lean, g + ph, z + nv[1] * lean];
    kit.beam([x, g - 0.5, z], top, 0.15, 0.15, [nv[0], 0, nv[1]], vary(STAKE, r(), 0.16));
    posts.push([x, g, z]);
  }
  for (let j = 0; j < bays; j++) {
    const p = posts[j];
    const q = posts[j + 1];
    for (const fr of [0.33, 0.64, 0.93]) {
      const sag = (r() - 0.5) * 0.05;
      const a: V3 = [p[0] - u[0] * 0.08 + nv[0] * 0.09, p[1] + H * fr, p[2] - u[1] * 0.08 + nv[1] * 0.09];
      const b: V3 = [q[0] + u[0] * 0.08 + nv[0] * 0.09, q[1] + H * fr + sag, q[2] + u[1] * 0.08 + nv[1] * 0.09];
      kit.beam(a, b, 0.11, 0.055, [nv[0], 0, nv[1]], vary(RAIL, r(), 0.18));
    }
  }
}

/** The gateway between s = g0 and g1 along the run from `a` (unit u, outward nv). */
function layGate(kit: SetPieceKit, kind: 'stakes' | 'fence' | 'stone', a: XZ, u: XZ, nv: XZ, g0: number, g1: number, H: number, groundAt: Ground, look: MasonryLook, out: LowWorks, r: () => number): void {
  const P = (s: number): XZ => [a[0] + u[0] * s, a[1] + u[1] * s];
  const p0 = P(g0);
  const p1 = P(g1);
  const w = g1 - g0;
  const inward: XZ = [-nv[0], -nv[1]];
  // a leaf hung at `hinge`, swung `ang` radians in from the run's line toward the inside
  const swing = (sgn: number, ang: number): XZ => [u[0] * sgn * Math.cos(ang) + inward[0] * Math.sin(ang), u[1] * sgn * Math.cos(ang) + inward[1] * Math.sin(ang)];
  if (kind === 'stakes') {
    const ph = H + 0.95;
    const posts: V3[] = [];
    for (const p of [p0, p1]) {
      const g = groundAt(p[0], p[1]);
      kit.pole([p[0], g - 0.6, p[1]], [p[0], g + ph, p[1]], 0.36, vary(STAKE, r(), 0.1));
      posts.push([p[0], g + ph, p[1]]);
      out.obstacles.push({ x: p[0], z: p[1], hw: 0.3, hl: 0.3, yaw: 0 });
    }
    // the lintel over the way in, pinned through the posts' heads
    const ly = Math.min(posts[0][1], posts[1][1]) - 0.25;
    kit.pole([p0[0] - u[0] * 0.35, ly, p0[1] - u[1] * 0.35], [p1[0] + u[0] * 0.35, ly, p1[1] + u[1] * 0.35], 0.26, vary(RAIL, r(), 0.1));
    // two hurdle leaves, swung in against the inside of the palisade
    const lw = w / 2 - 0.12;
    const ang = 1.25;
    const d0 = swing(1, ang);
    const d1 = swing(-1, ang);
    hurdle(kit, [p0[0] + u[0] * 0.2, p0[1] + u[1] * 0.2], d0, lw, 1.75, groundAt, r);
    hurdle(kit, [p1[0] - u[0] * 0.2, p1[1] - u[1] * 0.2], d1, lw, 1.75, groundAt, r);
    for (const [h0, d] of [[p0, d0], [p1, d1]] as [XZ, XZ][]) out.obstacles.push(rectAlong(h0[0] + d[0] * lw * 0.5, h0[1] + d[1] * lw * 0.5, d[0], d[1], lw * 0.5, 0.12));
    return;
  }
  if (kind === 'fence') {
    // the hanging post and the shutting post, a five-bar gate hung open into the yard
    for (const p of [p0, p1]) {
      const g = groundAt(p[0], p[1]);
      kit.beam([p[0], g - 0.6, p[1]], [p[0], g + H + 0.3, p[1]], 0.22, 0.22, [nv[0], 0, nv[1]], vary(STAKE, r(), 0.1));
      out.obstacles.push({ x: p[0], z: p[1], hw: 0.2, hl: 0.2, yaw: 0 });
    }
    const gw = w - 0.3;
    const d = swing(1, 1.35);
    const h0: XZ = [p0[0] + u[0] * 0.15, p0[1] + u[1] * 0.15];
    const at = (s: number, y: number): V3 => {
      const x = h0[0] + d[0] * s;
      const z = h0[1] + d[1] * s;
      return [x, groundAt(h0[0], h0[1]) + y, z];
    };
    const n3: V3 = [-d[1], 0, d[0]];
    const gh = Math.min(1.25, H);
    kit.beam(at(0, 0.12), at(0, gh + 0.05), 0.12, 0.1, n3, RAIL);
    kit.beam(at(gw, 0.15), at(gw, gh), 0.09, 0.08, n3, RAIL);
    for (let b = 0; b < 5; b++) {
      const y = 0.22 + (b / 4) * (gh - 0.27);
      kit.beam(at(0, y), at(gw, y), b === 4 ? 0.11 : 0.085, 0.045, n3, vary(RAIL, r(), 0.1));
    }
    kit.beam(at(0.05, 0.22), at(gw - 0.05, gh - 0.05), 0.08, 0.045, n3, RAIL);
    out.obstacles.push(rectAlong(h0[0] + d[0] * gw * 0.5, h0[1] + d[1] * gw * 0.5, d[0], d[1], gw * 0.5, 0.1));
    return;
  }
  // the cloister's gateway: two dressed piers with their cap stones
  for (const p of [p0, p1]) {
    const g = Math.min(groundAt(p[0], p[1]), groundAt(p[0] + u[0] * 0.4, p[1] + u[1] * 0.4), groundAt(p[0] - u[0] * 0.4, p[1] - u[1] * 0.4));
    const ph = H + 0.5;
    kit.box([p[0], g - 0.3 + (ph + 0.3) / 2, p[1]], [u[0], 0, u[1]], UP, 0.72, ph + 0.3, 0.72, vary(look.stone, r(), 0.06));
    kit.box([p[0], g + ph + 0.08, p[1]], [u[0], 0, u[1]], UP, 0.86, 0.16, 0.86, vary(look.stone, r(), 0.06));
    kit.box([p[0], g + ph + 0.24, p[1]], [u[0], 0, u[1]], UP, 0.4, 0.18, 0.4, vary(look.stone, r(), 0.06));
    out.obstacles.push({ x: p[0], z: p[1], hw: 0.4, hl: 0.4, yaw: 0 });
  }
}

// ---------------------------------------------------------------------------
// the charcoal clamps
// ---------------------------------------------------------------------------

/** How far (x, z) stands from the nearest of the landmark's walled masses (its
 *  house, a lean-to, a tower), and from its front door: a free-standing piece
 *  laid round a clamp or a pen keeps that much clear of a wall a door may be in. */
function clearOfBuilding(lm: WildLandmark): (x: number, z: number) => number {
  const walled = lm.massing.filter((b) => b.shape !== 'clamp' && b.shape !== 'palisade' && b.shape !== 'wheel' && b.shape !== 'sails' && b.w > 0 && b.d > 0);
  return (x, z) => {
    let best = Math.hypot(x - lm.door[0], z - lm.door[1]) - 1.0;
    for (const b of walled) {
      if (b.shape === 'tower') {
        best = Math.min(best, Math.hypot(x - b.x, z - b.z) - (b.r_base ?? b.w / 2));
        continue;
      }
      const t = ((b.yaw ?? lm.yaw) * Math.PI) / 180;
      const dx = x - b.x;
      const dz = z - b.z;
      const qx = Math.abs(dx * Math.cos(t) + dz * Math.sin(t)) - b.w / 2;
      const qz = Math.abs(-dx * Math.sin(t) + dz * Math.cos(t)) - b.d / 2;
      best = Math.min(best, Math.hypot(Math.max(qx, 0), Math.max(qz, 0)) + Math.min(Math.max(qx, qz), 0));
    }
    return best;
  };
}

function layClamp(kit: SetPieceKit, dome: ShapeGroup, m: WildMass, groundAt: Ground, out: LowWorks, seed: number, windDir: [number, number], clearOf: (x: number, z: number) => number = () => Infinity, cond = 100): void {
  const R = Math.max(1.5, m.r ?? m.w / 2);
  const live = m.smoking !== false && m.h > 0.8 && cond > 0;
  const smokeK = cond < 40 ? 0.5 : 1;
  const H = live ? Math.max(1.2, m.h) : Math.max(0.2, Math.min(0.5, m.h));
  const r = rngOf(seed);
  const NA = 64;
  const NR = 16;
  const prof = live
    ? (rho: number) => (rho >= R ? 0 : H * Math.pow(1 - (rho / R) * (rho / R), 0.62))
    : (rho: number) => {
        // the spent ring: a low bank of charcoal, dished where the burnt core was raked out
        const t = rho / R;
        return H * (0.45 + 0.55 * Math.min(1, t / 0.55)) * (1 - Math.min(1, Math.max(0, (t - 0.82) / 0.24)));
      };
  const b0 = groupBase(dome);
  for (let i = 0; i <= NR; i++) {
    const rho = (R * 1.07 * i) / NR;
    for (let j = 0; j < NA; j++) {
      const a = (j / NA) * Math.PI * 2;
      const x = m.x + Math.cos(a) * rho;
      const z = m.z + Math.sin(a) * rho;
      // the sods: lumpy, a hand's height between them
      const bump = i > 0 && i < NR ? (hash2(i, j, seed) - 0.5) * (live ? 0.13 : 0.06) + (hash2(Math.floor(i / 2), Math.floor(j / 2), seed + 3) - 0.5) * (live ? 0.1 : 0.03) : 0;
      const y = groundAt(x, z) + (i === NR ? -0.06 : prof(rho) + bump);
      dome.pos.push(x, y, z);
      const n1 = hash2(i, j, seed + 5) * 0.6 + hash2(Math.floor(i / 3), Math.floor(j / 4), seed + 7) * 0.4;
      const n2 = hash2(i, j, seed + 9);
      let c: RGB;
      if (live) {
        // the skin: turf sods and dust over the billets, charred where it has burnt through
        const turf: RGB = [0.3, 0.3, 0.19];
        const earth: RGB = [0.33, 0.28, 0.22];
        const dust: RGB = [0.44, 0.42, 0.39];
        // mostly earth and dust (the burner damps the skin with it), the odd sod still green, burnt through here and there
        c = n1 < 0.2 ? turf : n1 < 0.68 ? earth : dust;
        if (n2 < 0.1) c = [0.14, 0.13, 0.12];
        // the crown is dustier and scorched round its vent
        if (rho < R * 0.25) c = n2 < 0.5 ? dust : [0.18, 0.17, 0.16];
        if (rho > R * 0.9) c = [c[0] * 0.8, c[1] * 0.8, c[2] * 0.78];
      } else {
        c = n1 < 0.3 ? ASH : n1 < 0.55 ? [0.26, 0.25, 0.24] : CHAR;
        if (rho < R * 0.35 && n2 < 0.6) c = ASH;
      }
      c = vary(c, n2, 0.12);
      dome.col.push(c[0], c[1], c[2], 1);
    }
  }
  for (let i = 0; i < NR; i++) {
    for (let j = 0; j < NA; j++) {
      const a = b0 + i * NA + j;
      const b = b0 + i * NA + ((j + 1) % NA);
      wind(dome.pos, dome.idx, a, a + NA, b + NA, UP);
      wind(dome.pos, dome.idx, a, b + NA, b, UP);
    }
  }
  const surf = (a: number, rho: number, off = 0.04): V3 => {
    const x = m.x + Math.cos(a) * rho;
    const z = m.z + Math.sin(a) * rho;
    return [x, groundAt(x, z) + prof(rho) + off, z];
  };
  const windA = Math.atan2(windDir[1], windDir[0]);
  if (live) {
    // where the skin has slipped: the billets stacked on end, leaning in to the crown
    const aw = windA + Math.PI * 0.6 + (r() - 0.5);
    for (let k = 0; k < 16; k++) {
      const a = aw + (k / 16 - 0.5) * 0.7;
      const lo = surf(a, R * 0.97, 0.02);
      const hi = surf(a, R * 0.6, 0.1);
      kit.pole(lo, hi, 0.1 + r() * 0.05, vary([0.36, 0.29, 0.2], r(), 0.2));
    }
    // the vents round its foot and one at the crown, each seeping a thin smoke
    const nv = 6;
    for (let k = 0; k < nv; k++) {
      const a = (k / nv) * Math.PI * 2 + r() * 0.5;
      const p = surf(a, R * 0.86, 0.0);
      kit.box(p, [-Math.sin(a), 0, Math.cos(a)], UP, 0.22, 0.16, 0.2, CHAR);
      out.vents.push({ x: p[0] + Math.cos(a) * 0.15, y: p[1] + 0.05, z: p[2] + Math.sin(a) * 0.15, kind: 'smoke', k: (0.7 + r() * 0.4) * smokeK });
    }
    const crown = surf(0, 0, 0.0);
    kit.box(crown, [1, 0, 0], UP, 0.35, 0.12, 0.35, CHAR);
    out.vents.push({ x: crown[0], y: crown[1] + 0.05, z: crown[2], kind: 'smoke', k: 1.2 * smokeK });
    // the burner's ladder against its flank (he climbs it to tend the crown)
    const al = windA + Math.PI + 0.9;
    const tA = surf(al, R * 0.32, 0.15);
    const fA: V3 = [m.x + Math.cos(al) * (R + 0.9), 0, m.z + Math.sin(al) * (R + 0.9)];
    fA[1] = groundAt(fA[0], fA[2]) - 0.05;
    const side: V3 = [-Math.sin(al) * 0.24, 0, Math.cos(al) * 0.24];
    for (const sd of [-1, 1]) kit.pole([fA[0] + side[0] * sd, fA[1], fA[2] + side[2] * sd], [tA[0] + side[0] * sd, tA[1], tA[2] + side[2] * sd], 0.07, vary(HAZEL, r(), 0.1));
    for (let t = 0.12; t < 0.95; t += 0.14) {
      const c: V3 = [fA[0] + (tA[0] - fA[0]) * t, fA[1] + (tA[1] - fA[1]) * t, fA[2] + (tA[2] - fA[2]) * t];
      kit.pole([c[0] - side[0], c[1], c[2] - side[2]], [c[0] + side[0], c[1], c[2] + side[2]], 0.04, HAZEL);
    }
    // hurdle screens on the windward side (the burner keeps the wind off his fire)
    // — never against the house (user, P1 11-01: "there is a grate in the way
    // of the door again": a screen stood in the hut's yard doorway, the clamp
    // being laid hard by the hut). A screen whose span comes within 1.4 m of a
    // wall or the front door swings on round the clamp, away from the wind's
    // side a step at a time; with nowhere clear it is not laid.
    const w = 2.1;
    for (let k = -1; k <= 1; k += 2) {
      let at: { cxp: number; czp: number; tg: XZ } | null = null;
      for (let j = 0; j <= 5 && !at; j++) {
        const a = windA + Math.PI + k * (0.42 + 0.32 * j);
        const cxp = m.x + Math.cos(a) * (R + 1.8);
        const czp = m.z + Math.sin(a) * (R + 1.8);
        const tg: XZ = [-Math.sin(a), Math.cos(a)];
        const clear = [-0.5, 0, 0.5].every((f) => clearOf(cxp + tg[0] * w * f, czp + tg[1] * w * f) >= 1.4);
        if (clear) at = { cxp, czp, tg };
      }
      if (!at) continue;
      const { cxp, czp, tg } = at;
      hurdle(kit, [cxp - tg[0] * w * 0.5, czp - tg[1] * w * 0.5], tg, w, 1.5, groundAt, r);
      out.obstacles.push(rectAlong(cxp, czp, tg[0], tg[1], w * 0.5, 0.15));
    }
    out.marks.push({ x: m.x, z: m.z, r0: R + 0.9, r1: R + 2.6, ring: R * 0.8, contact: 0.8, wear: 0.65, occl: 0.85 });
    out.obstacles.push({ x: m.x, z: m.z, hw: R * 0.82, hl: R * 0.82, yaw: 0 });
  } else {
    // the charcoal drawn out of it: lumps scattered about, a heap of it beside the ring, the rake on the heap
    for (let k = 0; k < 70; k++) {
      const a = r() * Math.PI * 2;
      const rho = R * (0.3 + r() * 1.05);
      const x = m.x + Math.cos(a) * rho;
      const z = m.z + Math.sin(a) * rho;
      const y = groundAt(x, z) + (rho < R ? prof(rho) : 0) + 0.02;
      const s = 0.06 + r() * 0.12;
      kit.box([x, y, z], norm([Math.cos(r() * 6), 0, Math.sin(r() * 6)]), UP, s * 1.5, s, s, vary(CHAR, r(), 0.3));
    }
    const ha = windA + 1.3;
    const hx = m.x + Math.cos(ha) * (R + 1.2);
    const hz = m.z + Math.sin(ha) * (R + 1.2);
    const hr = 0.85;
    const hh = 0.55;
    const heap = kit.group('clamp');
    const hb = groupBase(heap);
    const N = 14;
    for (let i = 0; i <= 3; i++) {
      const rho = (hr * 1.05 * i) / 3;
      for (let j = 0; j < N; j++) {
        const a = (j / N) * Math.PI * 2;
        const x = hx + Math.cos(a) * rho;
        const z = hz + Math.sin(a) * rho;
        heap.pos.push(x, groundAt(x, z) + (i === 3 ? -0.04 : hh * (1 - (rho / hr) ** 1.4)) + (hash2(i, j, seed + 21) - 0.5) * 0.06, z);
        const c = vary(CHAR, hash2(i, j, seed + 23), 0.4);
        heap.col.push(c[0], c[1], c[2], 1);
      }
    }
    for (let i = 0; i < 3; i++) {
      for (let j = 0; j < N; j++) {
        const a = hb + i * N + j;
        const b = hb + i * N + ((j + 1) % N);
        wind(heap.pos, heap.idx, a, a + N, b + N, UP);
        wind(heap.pos, heap.idx, a, b + N, b, UP);
      }
    }
    // the rake: its head on the heap, its handle to the ground
    const top: V3 = [hx, groundAt(hx, hz) + hh * 0.75, hz];
    const fx = hx + Math.cos(ha + 0.4) * 2.1;
    const fz = hz + Math.sin(ha + 0.4) * 2.1;
    const foot: V3 = [fx, groundAt(fx, fz) + 0.03, fz];
    kit.pole(foot, top, 0.045, vary(HAZEL, r(), 0.1));
    const hd = norm(cross([top[0] - foot[0], top[1] - foot[1], top[2] - foot[2]], UP));
    const head0: V3 = [top[0] - hd[0] * 0.32, top[1], top[2] - hd[2] * 0.32];
    const head1: V3 = [top[0] + hd[0] * 0.32, top[1], top[2] + hd[2] * 0.32];
    kit.pole(head0, head1, 0.06, RAIL);
    for (let t = 0; t <= 1.001; t += 0.125) {
      const p: V3 = [head0[0] + (head1[0] - head0[0]) * t, top[1], head0[2] + (head1[2] - head0[2]) * t];
      kit.pole(p, [p[0], p[1] - 0.16, p[2]], 0.02, RAIL);
    }
    out.marks.push({ x: m.x, z: m.z, r0: R + 0.4, r1: R + 2.0, contact: 0.9, wear: 0.7, occl: 0.82 });
    out.marks.push({ x: hx, z: hz, r0: hr + 0.2, r1: hr + 1.0, contact: 0.8, wear: 0.5 });
    out.obstacles.push({ x: m.x, z: m.z, hw: R * 0.72, hl: R * 0.72, yaw: 0 });
    out.obstacles.push({ x: hx, z: hz, hw: hr * 0.8, hl: hr * 0.8, yaw: 0 });
  }
  out.clears.push({ x: m.x, z: m.z, hw: R + 2.4, hl: R + 2.4, yaw: 0 });
}

// ---------------------------------------------------------------------------
// the mill wheel
// ---------------------------------------------------------------------------

function layWheel(kit: SetPieceKit, L: WildLayout, m0: WildMass, groundAt: Ground, out: LowWorks, mill: MillDrive | null = null): void {
  const lm = L.landmark!;
  const R = Math.max(1.5, Math.min(3.5, m0.r ?? 2.4));
  const W = Math.max(0.6, Math.min(1.6, m0.w || 1));
  const boxes = lm.massing.filter((b) => b.shape === 'box');
  const box = boxes.length ? boxes.reduce((a, b) => (Math.hypot(b.x - m0.x, b.z - m0.z) < Math.hypot(a.x - m0.x, a.z - m0.z) ? b : a)) : null;
  let m: WildMass = m0;
  // A WHEEL HANGS WHERE ITS WATER IS: when the server's wall is dry (it had no stream bearing and took the
  // plan's -x wall) but a river runs within reach, the wheel goes to the wall that faces the river.
  // (Not a new-plan mill's — one with a machine: its gear train inside is planned on the server's wall, and a
  // wheel moved off it would leave the shaft through the wall turning nothing.)
  if (!mill) {
    const w0 = wheelWaterOf(m0, L.water);
    if (box && w0 && w0.gap > R * 0.5 + 0.8 && w0.gap < 45) {
      const bt = ((box.yaw ?? lm.yaw) * Math.PI) / 180;
      const bx: XZ = [Math.cos(bt), Math.sin(bt)];
      const bz: XZ = [-Math.sin(bt), Math.cos(bt)];
      const tx = w0.near[0] - box.x;
      const tz = w0.near[1] - box.z;
      const tl = Math.hypot(tx, tz) || 1;
      const faces: { n: XZ; half: number }[] = [
        { n: bx, half: box.w / 2 },
        { n: [-bx[0], -bx[1]], half: box.w / 2 },
        { n: bz, half: box.d / 2 },
        { n: [-bz[0], -bz[1]], half: box.d / 2 },
      ];
      const f = faces.reduce((a, b) => (b.n[0] * tx + b.n[1] * tz > a.n[0] * tx + a.n[1] * tz ? b : a));
      if (f.n[0] * tx / tl + f.n[1] * tz / tl > 0.3) {
        const off = f.half + W / 2 + 0.1;
        m = { ...m0, x: box.x + f.n[0] * off, z: box.z + f.n[1] * off, yaw: (Math.atan2(f.n[1], f.n[0]) * 180) / Math.PI };
      }
    }
  }
  const yaw = m.yaw ?? lm.yaw;
  const t = (yaw * Math.PI) / 180;
  const EX: XZ = [Math.cos(t), Math.sin(t)];
  const EZ: XZ = [-Math.sin(t), Math.cos(t)];
  // the mill's wall is the nearest box's: the axle runs into it along +-EX
  let toWall = 1;
  if (box) toWall = (box.x - m.x) * EX[0] + (box.z - m.z) * EX[1] >= 0 ? 1 : -1;
  const g0 = groundAt(m.x, m.z);
  const ww = wheelWaterOf(m, L.water);
  const under = !!ww && ww.gap < R * 0.5 + 0.8 && ww.level > g0 - 3 && ww.level < g0 + 1.5;
  // (A new-plan mill's hub is the plan's: its gear train inside hangs on the same axle — world/machines/drive.ts.)
  const hubY = mill?.wheelHubY ?? (under ? ww!.level + R - 0.42 : g0 + R + 0.12);
  const hub: V3 = [m.x, hubY, m.z];
  let omega = 0.42;
  let launderDir: XZ | null = null;
  if (under) {
    // the floats at its foot go with the stream
    const fz = ww!.flow[0] * EZ[0] + ww!.flow[1] * EZ[1];
    omega = fz >= 0 ? -0.42 : 0.42;
  } else {
    // fed from above: the launder comes in from the water's side (else upstream of nothing: the uphill side)
    let sg = 1;
    if (ww) sg = (ww.near[0] - m.x) * EZ[0] + (ww.near[1] - m.z) * EZ[1] >= 0 ? 1 : -1;
    else sg = groundAt(m.x + EZ[0] * 8, m.z + EZ[1] * 8) >= groundAt(m.x - EZ[0] * 8, m.z - EZ[1] * 8) ? 1 : -1;
    launderDir = [EZ[0] * sg, EZ[1] * sg];
    // the loaded side goes down: the top runs away from the launder
    omega = sg > 0 ? -0.42 : 0.42;
  }
  const cond = L.work_state?.condition ?? 100;
  const ruined = cond <= 0;
  const wheelDrive = ruined ? { value: () => 0 } : mill ?? (cond < 40 ? { value: () => 0.4 } : null);
  const spinner = buildWheel(kit.scene, kit.detail, { hub, yawDeg: yaw, r: R, w: W, overshot: !under, omega, drive: wheelDrive });
  out.spinners.push(spinner);
  if (mill) {
    // The inside train's prime mover: this wheel as drawn (buildWheel turns it about EX).
    mill.prime = { hub: [hub[0], hub[1], hub[2]], axis: [EX[0], 0, EX[1]], omega, angle: () => spinner.angle(), r: R, w: W };
  }
  // The sluice let down (heavy lying snow or ruined mill): no water reaches the floats.
  const shut = !!mill?.sluiceShut || ruined;
  out.meshes.push(spinner.mesh);
  // the axle into the wall, the outer bearing on its post
  const ax = (s: number): V3 => [m.x + EX[0] * toWall * s, hubY, m.z + EX[1] * toWall * s];
  kit.pole(ax(-(W / 2 + 0.75)), ax(W / 2 + 0.75), 0.34, [0.24, 0.21, 0.17]);
  const ob = ax(-(W / 2 + 0.55));
  const obG = Math.min(groundAt(ob[0], ob[2]), under ? ww!.level - 0.6 : Infinity);
  kit.box([ob[0], (obG - 0.3 + hubY - 0.2) / 2, ob[2]], [EX[0], 0, EX[1]], UP, 0.34, hubY - 0.2 - (obG - 0.3), 0.42, [0.26, 0.22, 0.17]);
  kit.box([ob[0], hubY - 0.12, ob[2]], [EX[0], 0, EX[1]], UP, 0.42, 0.22, 0.6, [0.2, 0.18, 0.15]);
  out.obstacles.push(rectAlong(m.x, m.z, EZ[0], EZ[1], R + 0.2, W / 2 + 0.5));
  if (under) {
    const fl = ww!.flow;
    const sgn = fl[0] * EZ[0] + fl[1] * EZ[1] >= 0 ? 1 : -1;
    // white water off the floats where they come out of the race, and the churn below it
    for (const ox of shut ? [] : [-W / 3, 0, W / 3]) {
      for (const along of [0.35, 0.85]) {
        out.vents.push({
          x: m.x + EX[0] * ox + EZ[0] * sgn * along * R * 0.6,
          y: ww!.level,
          z: m.z + EX[1] * ox + EZ[1] * sgn * along * R * 0.6,
          kind: 'splash',
          k: along < 0.5 ? 1.1 : 0.7,
        });
      }
    }
    if (!ww!.race) laySluice(kit, m, ww!.near, fl, ww!.level, ww!.width, groundAt, out, R, shut);
  } else if (launderDir) {
    // the launder: along the wall from over the wheel's top, then out to the water (when there is water)
    const y0 = hubY + R + 0.32;
    const a: V3 = [m.x + launderDir[0] * R * 0.25, y0, m.z + launderDir[1] * R * 0.25];
    const b: V3 = [m.x + launderDir[0] * (R + 2.2), y0 + 0.05, m.z + launderDir[1] * (R + 2.2)];
    layLaunderLeg(kit, a, b, W, groundAt, out, false);
    if (ww) {
      const dx = ww.near[0] - b[0];
      const dz = ww.near[1] - b[2];
      const dl = Math.hypot(dx, dz) || 1;
      // to the bank: the water's edge, a little short of its line
      let reach = Math.max(0, dl - 1.2);
      if (ww.width) reach = Math.max(1.5, dl - ww.width / 2 + 0.8);
      const c: V3 = [b[0] + (dx / dl) * reach, y0 + 0.1, b[2] + (dz / dl) * reach];
      if (reach > 1) layLaunderLeg(kit, b, c, W, groundAt, out, true);
    }
    // water spilling over the wheel's top, white where it hits the buckets (none with the launder's board down)
    if (!shut) out.vents.push({ x: m.x + launderDir[0] * R * 0.2, y: hubY + R - 0.1, z: m.z + launderDir[1] * R * 0.2, kind: 'splash', k: 0.8 });
  }
  console.info(`[wild] the mill wheel: ${under ? 'undershot in its water' : 'overshot from a launder'} at (${m.x.toFixed(1)}, ${m.z.toFixed(1)}) hub ${hubY.toFixed(2)}${m !== m0 ? ' (moved to the wall facing the river)' : ''}`);
}

/** A sluice across the race upstream of an undershot wheel: posts on the banks, a head beam, the gate board raised. */
function laySluice(kit: SetPieceKit, m: WildMass, near: XZ, flow: XZ, level: number, wWidth: number, groundAt: Ground, out: LowWorks, R: number, shut = false): void {
  // the race's own width at the wheel
  let width = 3;
  width = Math.min(width, wWidth); // (review: the wheel's own water, read with it)
  const c: XZ = [near[0] - flow[0] * (R + 4.5), near[1] - flow[1] * (R + 4.5)];
  const across: XZ = [-flow[1], flow[0]];
  const hw = width / 2 + 0.35;
  const posts: V3[] = [];
  for (const sd of [-1, 1]) {
    const x = c[0] + across[0] * hw * sd;
    const z = c[1] + across[1] * hw * sd;
    const g = Math.min(groundAt(x, z), level - 0.4);
    kit.beam([x, g - 0.4, z], [x, level + 1.35, z], 0.26, 0.26, [flow[0], 0, flow[1]], [0.26, 0.22, 0.17]);
    posts.push([x, level + 1.35, z]);
    out.obstacles.push({ x, z, hw: 0.25, hl: 0.25, yaw: 0 });
  }
  const n3: V3 = [flow[0], 0, flow[1]];
  kit.beam([posts[0][0], level + 1.25, posts[0][2]], [posts[1][0], level + 1.25, posts[1][2]], 0.24, 0.22, n3, [0.27, 0.23, 0.18]);
  // the gate board: drawn up, the water running under it — or let DOWN into the race (the mill stood idle under
  // heavy snow), its rod sunk with it and the race held back behind it
  const gy = shut ? level - 0.05 : level + 0.55;
  kit.beam([posts[0][0], gy, posts[0][2]], [posts[1][0], gy, posts[1][2]], shut ? 0.9 : 0.6, 0.06, n3, [0.22, 0.2, 0.16]);
  kit.pole([c[0], gy + 0.3, c[1]], [c[0], level + 2.0, c[1]], 0.07, [0.3, 0.26, 0.2]);
  // a plank to walk across on
  for (const sd of [-0.18, 0.18]) {
    const ox = flow[0] * (0.45 + sd);
    const oz = flow[1] * (0.45 + sd);
    kit.beam([posts[0][0] + ox, level + 0.95, posts[0][2] + oz], [posts[1][0] + ox, level + 0.95, posts[1][2] + oz], 0.3, 0.06, UP, [0.4, 0.35, 0.28]);
  }
  void m;
}

/** One straight leg of a launder: a timber trough on trestles from `a` to `b`, the water in it; `head` ends it with a sluice board. */
function layLaunderLeg(kit: SetPieceKit, a: V3, b: V3, W: number, groundAt: Ground, out: LowWorks, head: boolean): void {
  const dx = b[0] - a[0];
  const dz = b[2] - a[2];
  const len = Math.hypot(dx, dz);
  if (len < 0.3) return;
  const u: XZ = [dx / len, dz / len];
  const nn: V3 = [-u[1], 0, u[0]];
  const tw = Math.min(0.9, W * 0.75);
  const P = (s: number, dy: number): V3 => [a[0] + u[0] * s, a[1] + (b[1] - a[1]) * (s / len) + dy, a[2] + u[1] * s];
  // the bottom and the two sides
  kit.beam(P(-0.15, 0), P(len + 0.15, 0), tw, 0.06, UP, [0.3, 0.26, 0.2]);
  for (const sd of [-1, 1]) {
    const o: V3 = [nn[0] * sd * tw * 0.5, 0.18, nn[2] * sd * tw * 0.5];
    const p = P(-0.15, 0);
    const q = P(len + 0.15, 0);
    kit.beam([p[0] + o[0], p[1] + o[1], p[2] + o[2]], [q[0] + o[0], q[1] + o[1], q[2] + o[2]], 0.36, 0.05, nn, [0.28, 0.24, 0.19]);
  }
  // the water in it, dark and quick
  kit.beam(P(-0.1, 0.12), P(len + 0.1, 0.12), tw - 0.12, 0.02, UP, [0.2, 0.25, 0.27]);
  // the trestles
  for (let s = 1.2; s < len - 0.4; s += 2.4) {
    const p = P(s, -0.05);
    for (const sd of [-1, 1]) {
      const fx = p[0] + nn[0] * sd * (tw * 0.5 + 0.35);
      const fz = p[2] + nn[2] * sd * (tw * 0.5 + 0.35);
      kit.pole([fx, groundAt(fx, fz) - 0.3, fz], [p[0] + nn[0] * sd * tw * 0.5, p[1], p[2] + nn[2] * sd * tw * 0.5], 0.16, [0.3, 0.26, 0.2]);
    }
    kit.beam([p[0] - nn[0] * (tw * 0.5 + 0.2), p[1] - 0.06, p[2] - nn[2] * (tw * 0.5 + 0.2)], [p[0] + nn[0] * (tw * 0.5 + 0.2), p[1] - 0.06, p[2] + nn[2] * (tw * 0.5 + 0.2)], 0.14, 0.14, UP, [0.28, 0.24, 0.19]);
    out.obstacles.push(rectAlong(p[0], p[2], nn[0], nn[2], tw * 0.5 + 0.45, 0.25));
  }
  if (head) {
    // the head: a sluice board in its posts where the launder takes the water
    for (const sd of [-1, 1]) {
      const x = b[0] + nn[0] * sd * (tw * 0.5 + 0.12);
      const z = b[2] + nn[2] * sd * (tw * 0.5 + 0.12);
      kit.beam([x, Math.min(groundAt(x, z), b[1] - 1) - 0.4, z], [x, b[1] + 0.9, z], 0.18, 0.18, [u[0], 0, u[1]], [0.26, 0.22, 0.17]);
    }
    kit.beam([b[0] - nn[0] * (tw * 0.5 + 0.2), b[1] + 0.55, b[2] - nn[2] * (tw * 0.5 + 0.2)], [b[0] + nn[0] * (tw * 0.5 + 0.2), b[1] + 0.55, b[2] + nn[2] * (tw * 0.5 + 0.2)], 0.45, 0.06, [u[0], 0, u[1]], [0.24, 0.21, 0.17]);
  }
}

// ---------------------------------------------------------------------------
// the bandits' hollow
// ---------------------------------------------------------------------------

function layHollow(kit: SetPieceKit, L: WildLayout, groundAt: Ground, out: LowWorks): void {
  const lm = L.landmark!;
  const r = rngOf(7741);
  // the floor round the den, trodden bare and dark under the rim
  if (lm.footprint.length >= 3) out.marks.push({ x: lm.door[0], z: lm.door[1], r0: 1.5, r1: 4.8, poly: lm.footprint, outside: true, wear: 0.85, contact: 0.3, occl: 0.78 });
  const dd: XZ = lm.door_dir ?? [Math.sin((lm.yaw * Math.PI) / 180), -Math.cos((lm.yaw * Math.PI) / 180)];
  const side: XZ = [-dd[1], dd[0]];
  // the fire pit: off to one side of the way down to the door
  let px = lm.door[0] + dd[0] * 3.4 + side[0] * 2.7;
  let pz = lm.door[1] + dd[1] * 3.4 + side[1] * 2.7;
  if (lm.footprint.length >= 3 && insidePoly(px, pz, lm.footprint)) {
    px = lm.door[0] + dd[0] * 4.5;
    pz = lm.door[1] + dd[1] * 4.5;
  }
  const g = groundAt(px, pz);
  const STONE: RGB = [0.5, 0.48, 0.44];
  const n = 10;
  for (let i = 0; i < n; i++) {
    const a = (i / n) * Math.PI * 2 + r() * 0.2;
    const x = px + Math.cos(a) * 0.72;
    const z = pz + Math.sin(a) * 0.72;
    const s = 0.2 + r() * 0.12;
    kit.box([x, groundAt(x, z) + s * 0.3, z], [-Math.sin(a), 0, Math.cos(a)], UP, s * 1.4, s, s, vary(r() < 0.5 ? STONE : [0.3, 0.28, 0.26], r(), 0.15));
  }
  // the ash and the half-burnt logs crossing in it
  const ash = kit.group('ash', { casts: false });
  const b0 = groupBase(ash);
  const NA = 12;
  for (let i = 0; i <= 2; i++) {
    const rho = (0.62 * i) / 2;
    for (let j = 0; j < NA; j++) {
      const a = (j / NA) * Math.PI * 2;
      const x = px + Math.cos(a) * rho;
      const z = pz + Math.sin(a) * rho;
      ash.pos.push(x, groundAt(x, z) + 0.06 - rho * 0.05, z);
      const c = vary(i === 0 ? [0.42, 0.41, 0.39] : [0.22, 0.21, 0.2], hash2(i, j, 77), 0.25);
      ash.col.push(c[0], c[1], c[2], 1);
    }
  }
  for (let i = 0; i < 2; i++) {
    for (let j = 0; j < NA; j++) {
      const a = b0 + i * NA + j;
      const b = b0 + i * NA + ((j + 1) % NA);
      wind(ash.pos, ash.idx, a, a + NA, b + NA, UP);
      wind(ash.pos, ash.idx, a, b + NA, b, UP);
    }
  }
  for (let k = 0; k < 3; k++) {
    const a = (k / 3) * Math.PI + r() * 0.4;
    kit.pole([px - Math.cos(a) * 0.55, g + 0.1, pz - Math.sin(a) * 0.55], [px + Math.cos(a) * 0.5, g + 0.16, pz + Math.sin(a) * 0.5], 0.11, vary([0.12, 0.1, 0.09], r(), 0.3));
  }
  // the tripod and its pot on a chain
  const apex: V3 = [px, g + 1.55, pz];
  for (let k = 0; k < 3; k++) {
    const a = (k / 3) * Math.PI * 2 + 0.4;
    const fx = px + Math.cos(a) * 0.95;
    const fz = pz + Math.sin(a) * 0.95;
    kit.pole([fx, groundAt(fx, fz) - 0.05, fz], [apex[0] + Math.cos(a) * 0.05, apex[1] + 0.12, apex[2] + Math.sin(a) * 0.05], 0.06, vary(HAZEL, r(), 0.15));
  }
  kit.pole(apex, [px, g + 0.78, pz], 0.025, [0.15, 0.14, 0.13]);
  kit.pole([px, g + 0.5, pz], [px, g + 0.8, pz], 0.34, [0.14, 0.13, 0.12]);
  // seats: logs drawn up round it
  for (const a of [Math.atan2(dd[1], dd[0]) + 2.2, Math.atan2(dd[1], dd[0]) + 3.6]) {
    const cx = px + Math.cos(a) * 1.9;
    const cz = pz + Math.sin(a) * 1.9;
    const t: XZ = [-Math.sin(a), Math.cos(a)];
    kit.pole([cx - t[0] * 0.8, groundAt(cx, cz) + 0.16, cz - t[1] * 0.8], [cx + t[0] * 0.8, groundAt(cx, cz) + 0.18, cz + t[1] * 0.8], 0.32, vary([0.38, 0.31, 0.23], r(), 0.15));
    out.obstacles.push(rectAlong(cx, cz, t[0], t[1], 0.85, 0.22));
  }
  out.vents.push({ x: px, y: g + 0.2, z: pz, kind: 'fire', k: 0.8 });
  out.marks.push({ x: px, z: pz, r0: 0.9, r1: 2.0, contact: 0.85, wear: 0.6 });
  out.obstacles.push({ x: px, z: pz, hw: 0.95, hl: 0.95, yaw: 0 });
  out.clears.push({ x: px, z: pz, hw: 2.4, hl: 2.4, yaw: 0 });
}

/** Shared outdoor construction yard for active/abandoned wild works (stage 0..3), clear of door & ways. */
function layConstructionYard(
  kit: SetPieceKit, L: WildLayout, groundAt: Ground, out: LowWorks, stage: number, abandoned: boolean, ways: readonly WayLine[],
): void {
  const lm = L.landmark;
  const anchor: XZ = lm ? [lm.door[0], lm.door[1]] : (L.site?.at ?? L.center);
  const yaw = ((lm?.yaw ?? 0) * Math.PI) / 180;
  const clearB = lm ? clearOfBuilding(lm) : () => Infinity;
  let [cx, cz, best] = [anchor[0], anchor[1], -Infinity];
  for (let i = 0; i < 8; i++) for (const dist of [6.2, 8.8]) {
    const [tx, tz] = [anchor[0] + Math.cos(yaw + (i * Math.PI) / 4) * dist, anchor[1] + Math.sin(yaw + (i * Math.PI) / 4) * dist];
    const sc = Math.min(wayClearance(ways, tx, tz), 5) + Math.min(clearB(tx, tz), 5) + (!lm || Math.hypot(tx - lm.door[0], tz - lm.door[1]) > 3.5 ? 2 : -4);
    if (sc > best) [best, cx, cz] = [sc, tx, tz];
  }
  const [EX, EZ]: [V3, V3] = [[Math.cos(yaw), 0, Math.sin(yaw)], [-Math.sin(yaw), 0, Math.cos(yaw)]];
  const at = (lx: number, lz: number, dy: number): V3 => { const x = cx + EX[0] * lx + EZ[0] * lz; const z = cz + EX[2] * lx + EZ[2] * lz; return [x, groundAt(x, z) + dy, z]; };
  const [timber, stone]: [RGB, RGB] = [abandoned ? STAKE_OLD : [0.52, 0.41, 0.28], abandoned ? [0.46, 0.44, 0.41] : [0.59, 0.57, 0.52]];
  for (const sx of [-2.4, 2.4]) for (const sz of [-1.8, 1.8]) kit.pole(at(sx, sz, -0.05), at(sx, sz, 0.9), 0.09, timber);
  for (const sz of [-1.8, 1.8]) kit.beam(at(-2.4, sz, 0.65), at(2.4, sz, 0.65), 0.03, 0.03, UP, ROPE);
  for (const sx of [-2.4, 2.4]) kit.beam(at(sx, -1.8, 0.65), at(sx, 1.8, 0.65), 0.03, 0.03, UP, ROPE);
  for (let k = 0; k < 2; k++) kit.box(at(-1.2, -0.7, 0.22 + k * 0.36), EX, UP, 1.4 - k * 0.2, 0.34, 0.95, stone);
  for (let k = 0; k < 3; k++) kit.box(at(1.1, -0.8, 0.14 + k * 0.18), EX, UP, 1.9, 0.15, 0.68 - k * 0.08, timber);
  if (stage >= 1) {
    for (const ox of [-1.5, -0.85]) kit.pole(at(ox, 0.9, 0), at(ox, 0.9, 0.82), 0.52, [0.37, 0.28, 0.2]);
    kit.box(at(0.9, 0.85, 0.72), EX, UP, 1.5, 0.12, 0.42, timber);
    for (const s of [-0.55, 0.55]) kit.pole(at(0.9 + s, 0.85, 0), at(0.9 + s, 0.85, 0.72), 0.09, timber);
  }
  if (stage >= 2) {
    for (const sx of [-1.8, 1.8]) for (const sz of [-1.4, 1.4]) kit.pole(at(sx, sz, -0.05), at(sx, sz, 2.75), 0.11, timber);
    kit.beam(at(-1.8, 1.4, 1.75), at(1.8, 1.4, 1.75), 0.1, 0.1, UP, timber);
    if (!abandoned) kit.box(at(0, 1.15, 1.82), EX, UP, 3.6, 0.07, 0.55, [0.58, 0.47, 0.32]);
  }
  if (stage >= 3) {
    const apex = at(0, 0, 3.65);
    for (const s of [-1.5, 1.5]) kit.pole(at(s, 0, -0.05), apex, 0.13, timber);
    kit.beam(at(-0.9, 0, 2.1), at(0.9, 0, 2.1), 0.1, 0.1, UP, timber);
    if (!abandoned) { kit.pole(apex, at(0, 0, 1.25), 0.04, ROPE); kit.box(at(0, 0, 1.05), EX, UP, 0.62, 0.45, 0.52, stone); }
  }
  out.clears.push({ x: cx, z: cz, hw: 2.9, hl: 2.3, yaw });
  out.marks.push({ x: cx, z: cz, r0: 2.6, r1: 3.8, wear: 0.46, contact: 0.14 });
  out.obstacles.push(rectAlong(cx, cz, EX[0], EX[2], 2.2, 1.6));
}

const VINE_LEAF: RGB = [0.26, 0.4, 0.18];
const VINE_GRAPE: RGB = [0.27, 0.14, 0.29];

/** Trellised vine rows on the sunny slope beside a Vineyard press-house, clear of door & ways. */
function layVineyardRows(kit: SetPieceKit, L: WildLayout, groundAt: Ground, out: LowWorks, ways: readonly WayLine[]): void {
  const lm = L.landmark!;
  const house = lm.massing.find((m) => m.shape === 'box');
  const ax0 = house?.x ?? lm.centre?.[0] ?? lm.door[0];
  const az0 = house?.z ?? lm.centre?.[1] ?? lm.door[1];
  const yaw = ((lm.yaw ?? 0) * Math.PI) / 180;
  const clearB = clearOfBuilding(lm);
  let [cx, cz, best] = [ax0, az0, -Infinity];
  for (let i = 0; i < 8; i++) for (const dist of [9.5, 13.0]) {
    const a = yaw + (i * Math.PI) / 4;
    const [tx, tz] = [ax0 + Math.cos(a) * dist, az0 + Math.sin(a) * dist];
    const [wc, bc, dc] = [wayClearance(ways, tx, tz), clearB(tx, tz), Math.hypot(tx - lm.door[0], tz - lm.door[1])];
    if (wc < 2.2 || bc < 2.6 || dc < 4.0) continue;
    const sc = Math.min(wc, 6) + Math.min(bc, 6) + (tz - az0) * 0.15;
    if (sc > best) [best, cx, cz] = [sc, tx, tz];
  }
  if (!Number.isFinite(best)) return;
  const [ux, uz]: XZ = [Math.cos(yaw), Math.sin(yaw)];
  const [vx, vz]: XZ = [-uz, ux];
  const ux3: V3 = [ux, 0, uz];
  const r = rngOf(8821 + Math.round(Math.abs(cx * 13 + cz * 7)));
  const [rowLen, bays] = [8.0, 4];
  let laid = 0;
  for (let ri = 0; ri < 4; ri++) {
    const off = (ri - 1.5) * 2.05;
    const pts: XZ[] = [];
    let ok = true;
    for (let b = 0; b <= bays; b++) {
      const s = (b / bays - 0.5) * rowLen;
      const [x, z] = [cx + ux * s + vx * off, cz + uz * s + vz * off];
      if (clearB(x, z) < 1.2 || wayClearance(ways, x, z) < 1.4 || Math.hypot(x - lm.door[0], z - lm.door[1]) < 2.6 || (L.sea_level != null && groundAt(x, z) <= L.sea_level + 0.3)) {
        ok = false; break;
      }
      pts.push([x, z]);
    }
    if (!ok) continue;
    laid++;
    for (let b = 0; b <= bays; b++) {
      const [x, z] = pts[b];
      const g = groundAt(x, z);
      kit.pole([x, g - 0.18, z], [x, g + 1.2 + r() * 0.08, z], 0.08, vary(STAKE, r(), 0.15));
      if (b === 0) continue;
      const [px, pz] = pts[b - 1];
      const pg = groundAt(px, pz);
      for (const hr of [0.5, 1.0]) kit.beam([px, pg + hr, pz], [x, g + hr, z], 0.035, 0.035, UP, vary(RAIL, r(), 0.12));
      for (const f of [0.28, 0.72]) {
        const [mx, mz] = [px + (x - px) * f, pz + (z - pz) * f];
        const mg = groundAt(mx, mz);
        kit.box([mx, mg + 0.78 + (r() - 0.5) * 0.06, mz], ux3, UP, (rowLen / bays) * 0.52, 0.56 + r() * 0.14, 0.38 + r() * 0.1, vary(VINE_LEAF, r(), 0.16));
        if (r() < 0.45) kit.box([mx + vx * 0.16, mg + 0.58, mz + vz * 0.16], ux3, UP, 0.14, 0.18, 0.12, vary(VINE_GRAPE, r(), 0.12));
      }
    }
    out.obstacles.push(rectAlong(cx + vx * off, cz + vz * off, ux, uz, rowLen / 2, 0.32));
  }
  if (laid) {
    out.clears.push({ x: cx, z: cz, hw: rowLen / 2 + 0.9, hl: 4.1, yaw });
    out.marks.push({ x: cx, z: cz, r0: 4.0, r1: 5.8, wear: 0.28, contact: 0.08 });
  }
}
