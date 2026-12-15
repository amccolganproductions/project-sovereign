import { type AbstractMesh, Mesh, MeshBuilder, type Scene } from '@babylonjs/core';
import { WX, archAlpha } from './archSurface';
import { ROOF, ROOF_TINTS, WALL, settlementKit } from './settlementKit';
import { createDrum } from './settlementMeshes';
import { roadWidth } from './settlementLand';
import type { StructureOutput } from './settlementBuildings';
import type { LayoutRoad, Postern } from '../net/BackendAPI';

/**
 * A CASTLE'S TIMBER (PLAN_CT2 W1; the user on castle_town3 ct02: "should there be some wooden defenses on a castle
 * like this?"):
 *   - HOARDINGS, hung in war only (world_api: the layout's `besieged`, the town wall's `walls.shut`): a boarded
 *     gallery ~1.5 m out from a wall's top on beams run through the wall under its parapet, a post on each beam's end,
 *     a lean-to roof of shingles from over the parapet down past the gallery's front. A curtain run's (hoardRun), a
 *     tower's ring of them on its field side (hoardRing). The callers draw them through `put` into their own buckets.
 *   - A PALISADE round a castle with no stone curtain (buildPalisade): a lone castle unwalled at birth on its reserved
 *     curtain line (where the stone will stand), a town castle unwalled on its ward's edge: sharpened stakes 3.6-4.4 m
 *     on their own ground, a boarded walk on posts behind, an opening where each way crosses it, a timber gate tower
 *     over the widest. Its runs are walk edges, its openings their gaps (SettlementTier.dryRoute), as a revetment's.
 * Every piece keys on its position: the same fort draws the same timber.
 */
type V3 = [number, number, number];
type RGB = readonly [number, number, number];
const UP: V3 = [0, 1, 0];
const TIMBER: RGB = [0.4, 0.29, 0.19];
const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const h01 = (x: number, z: number) => {
  const n = Math.sin(x * 12.9898 + z * 78.233) * 43758.5453;
  return n - Math.floor(n);
};
/** Weathered boards (the wall material's BOARD layer), a shade per piece. */
export const timberCol = (x: number, z: number, dark = 1): number[] => {
  const j = (0.88 + h01(x * 0.53, z * 0.29) * 0.2) * dark;
  return [TIMBER[0] * j, TIMBER[1] * j, TIMBER[2] * j, archAlpha(WALL.BOARD, WX.NONE)];
};
/** Shingles (the roof material's SHINGLE layer). */
export const shingleCol = (x: number, z: number): number[] => {
  const t = ROOF_TINTS[ROOF.SHINGLE][0];
  const j = 0.9 + h01(z * 0.41, x * 0.67) * 0.16;
  return [t[0] * j, t[1] * j, t[2] * j, archAlpha(ROOF.SHINGLE)];
};
/** One timber piece: `roof` true goes to the caller's roof (shingle) source, else its wall (board) source. `ax`, `ay`
 *  and their cross product are the box's axes, `sx..sz` its sizes, `p` its centre. */
export type TimberPut = (roof: boolean, ax: V3, ay: V3, sx: number, sy: number, sz: number, p: V3, col: number[]) => void;

/** A hoarding along a wall run: centre (cx, cz) on the wall's centre line, `u` along it, `o` out to the field, `len`
 *  its length, `top` its walk (the parapet's foot), `T` the wall's thickness. */
export function hoardRun(
  put: TimberPut, cx: number, cz: number, ux: number, uz: number, ox: number, oz: number, len: number, top: number, T: number,
): void {
  if (len < 1.2) return;
  const U: V3 = [ux, 0, uz];
  const O: V3 = [ox, 0, oz];
  const at = (s: number, o: number, y: number): V3 => [cx + ux * s + ox * o, y, cz + uz * s + oz * o];
  const D = 1.5; // the gallery's reach past the wall's face
  const f0 = T / 2;
  const n = Math.max(2, Math.round(len / 1.7) + 1);
  for (let k = 0; k < n; k++) {
    const s = (k / (n - 1) - 0.5) * (len - 0.3);
    const [bx, , bz] = at(s, f0, 0);
    // the beam through the wall under the parapet (its butt flush with the walk side), the post on its end
    put(false, O, UP, T + D + 0.1, 0.24, 0.24, at(s, (D + 0.1) / 2, top - 0.42), timberCol(bx, bz, 0.8));
    put(false, U, UP, 0.16, 2.5, 0.16, at(s, f0 + D - 0.05, top + 0.85), timberCol(bz, bx, 0.85));
  }
  put(false, U, UP, len, 0.1, D, at(0, f0 + D / 2, top - 0.25), timberCol(cx, cz, 0.9));
  // the front: boards to under the eave (the gap under it is the shooting slot)
  put(false, U, UP, len, 2.15, 0.08, at(0, f0 + D, top + 0.8), timberCol(cz, cx));
  // the lean-to roof from over the parapet down past the front
  const oIn = f0 - 0.5;
  const oOut = f0 + D + 0.35;
  const drop = 0.8;
  const S = Math.hypot(oOut - oIn, drop);
  const N: V3 = [(ox * drop) / S, (oOut - oIn) / S, (oz * drop) / S];
  const m = at(0, (oIn + oOut) / 2, top + 2.75 - drop / 2);
  put(true, U, N, len + 0.3, 0.08, S + 0.1, [m[0] - N[0] * 0.04, m[1] - N[1] * 0.04, m[2] - N[2] * 0.04], shingleCol(cx, cz));
}

/** A tower's hoarding: `n` runs round its parapet (radius `r` at the faces' middles, the first face's middle at
 *  bearing `phi`), on its walk `top`; `keep(ox, oz)` false leaves a face bare (the bailey's side). */
export function hoardRing(
  put: TimberPut, x: number, z: number, r: number, top: number, n: number, phi: number, keep: (ox: number, oz: number) => boolean,
): void {
  const len = 2 * (r + 1.5) * Math.tan(Math.PI / n);
  for (let k = 0; k < n; k++) {
    const a = phi + (k * Math.PI * 2) / n;
    const ox = Math.cos(a);
    const oz = Math.sin(a);
    if (!keep(ox, oz)) continue;
    hoardRun(put, x + ox * r, z + oz * r, -oz, ox, ox, oz, len, top, 0);
  }
}

/** (PLAN_SALLY S2b) What a postern's pickable box carries (SettlementTier's right-click: "Slip out by the sally port"
 *  -> player_travel(out_to, sally_confirm)); `out_to` null in peace: the door stays barred. */
export type PosternPick = { postern: { x: number; z: number; out_to: string | null; out?: [number, number] } };

/** The postern's own pickable box (never a Bucket: those are unpickable), unseen, over its door way; `out` its way out
 *  (a unit [x, z]: which side of it he stands). */
export function posternHit(scene: Scene, x: number, y: number, z: number, ux: number, uz: number, w: number, h: number, outTo?: string | null, out?: [number, number]): Mesh {
  const m = MeshBuilder.CreateBox('postern:hit', { width: w + 0.8, height: h, depth: 1.8 }, scene);
  m.position.set(x, y + h / 2, z);
  m.rotation.y = Math.atan2(-uz, ux);
  m.visibility = 0;
  // (S2 review) pickable only where he stands in the scene (SettlementTier's presence build turns it on): in the
  // spyglass or the planner's chart it would swallow the click meant for the house behind it
  m.isPickable = false;
  m.metadata = { postern: { x, z, out_to: outTo ?? null, out } } satisfies PosternPick;
  return m;
}

/** (S2 review) Is this postern's box SEEN under the pointer, not behind a wall? The walls are unpickable (the walk lane
 *  and bare picks ignore them), so - HoverLabel's `walls:` rule - they join this one ray as occluders only. */
export function posternSeen(scene: Scene, box: AbstractMesh): boolean {
  const wall = (m: AbstractMesh) => m.name.startsWith('townWall:') || m.name.startsWith('palisade:') || m.name.startsWith('walls:');
  // (final review B3) the walls are thin-instanced Buckets: a ray tests their instances only with
  // thinInstanceEnablePicking on - turned on for THIS ray alone (every other pick still passes through them)
  const thin = scene.meshes.filter((m): m is Mesh => m instanceof Mesh && m.hasThinInstances && !m.thinInstanceEnablePicking && wall(m));
  for (const m of thin) m.thinInstanceEnablePicking = true;
  try {
    const hit = scene.pick(scene.pointerX, scene.pointerY, (m) => m.isEnabled(true) && (m === box || wall(m)));
    return hit?.pickedMesh === box;
  } finally {
    for (const m of thin) m.thinInstanceEnablePicking = false;
  }
}

/** (PLAN_SALLY S2b) A SALLY DOOR at `p` (its way out along `bearing_deg`): a boarded leaf `p.w` wide, `head` high, set
 *  `inset` back from the line, barred on the inside, its walk edge closed across (never a walk gap), its pickable box;
 *  `frame` (timber) two posts and a lintel; a plank over the ditch where one lies (`plank_at` to `plank` out). */
export function sallyDoor(
  scene: Scene, put: (ax: V3, ay: V3, sx: number, sy: number, sz: number, p: V3, col: readonly number[]) => void,
  groundAt: (x: number, z: number) => number, p: { x: number; z: number; bearing_deg: number; w: number; plank?: number; plank_at?: number; out_to?: string | null },
  head: number, inset: number, frame: boolean, built: Pick<StructureOutput, 'footprints' | 'revetEdges'>,
): Mesh {
  const a = (p.bearing_deg * Math.PI) / 180;
  const N: V3 = [Math.cos(a), 0, Math.sin(a)]; // out
  const U: V3 = [-N[2], 0, N[0]]; // along the line
  const g0 = groundAt(p.x, p.z);
  const at = (s: number, o: number, y: number): V3 => [p.x + U[0] * s + N[0] * o, y, p.z + U[2] * s + N[2] * o];
  if (frame) {
    for (const s of [-1, 1]) put(U, UP, 0.26, head + 0.9, 0.26, at(s * (p.w / 2 + 0.13), 0, g0 + head / 2 - 0.15), timberCol(p.x + s, p.z, 0.85));
    put(U, UP, p.w + 0.8, 0.26, 0.36, at(0, 0, g0 + head + 0.13), timberCol(p.z, p.x, 0.8));
  }
  // the leaf (boards, two ledges and the bar across on the ward's side)
  put(U, UP, p.w - 0.06, head - 0.04, 0.1, at(0, -inset, g0 + head / 2), timberCol(p.x, p.z, 0.9));
  for (const y of [0.35, head - 0.35]) put(U, UP, p.w - 0.16, 0.14, 0.05, at(0, -inset - 0.075, g0 + y), timberCol(p.z, p.x + y, 0.75));
  put(U, UP, p.w + 0.4, 0.15, 0.15, at(0, -inset - 0.2, g0 + head * 0.5), timberCol(p.x + 1, p.z, 0.7));
  const e = p.w / 2 + 0.25;
  built.revetEdges.push([p.x - U[0] * e, p.z - U[2] * e, p.x + U[0] * e, p.z + U[2] * e]);
  built.footprints.rects.push({ x: p.x, z: p.z, ux: U[0], uz: U[2], vx: -U[2], vz: U[0], hw: e, hl: 0.3 });
  if ((p.plank ?? 0) > (p.plank_at ?? 0) + 0.5) {
    // two boards side by side over the ditch, from its near bank to its far one
    const [x0, , z0] = at(0, p.plank_at ?? 0, 0);
    const [x1, , z1] = at(0, p.plank!, 0);
    const y0 = groundAt(x0, z0) + 0.06;
    const y1 = groundAt(x1, z1) + 0.06;
    const L = Math.hypot(x1 - x0, y1 - y0, z1 - z0);
    const A: V3 = [(x1 - x0) / L, (y1 - y0) / L, (z1 - z0) / L];
    const Y = cross(U, A);
    for (const s of [-0.22, 0.22]) {
      put(A, Y, L + 0.2, 0.09, 0.42, [(x0 + x1) / 2 + U[0] * s, (y0 + y1) / 2, (z0 + z1) / 2 + U[2] * s], timberCol(x0 + s, z0, 0.8));
    }
  }
  return posternHit(scene, p.x, g0, p.z, U[0], U[2], p.w, head + 0.6, p.out_to, [N[0], N[2]]);
}

class Bucket {
  readonly mats: number[] = [];
  readonly cols: number[] = [];
  constructor(readonly mesh: Mesh) {
    mesh.isPickable = false;
  }
  put(ax: V3, ay: V3, sx: number, sy: number, sz: number, p: V3, col: readonly number[]): void {
    const az = cross(ax, ay);
    this.mats.push(ax[0] * sx, ax[1] * sx, ax[2] * sx, 0, ay[0] * sy, ay[1] * sy, ay[2] * sy, 0,
      az[0] * sz, az[1] * sz, az[2] * sz, 0, p[0], p[1], p[2], 1);
    this.cols.push(col[0], col[1], col[2], col[3] ?? 1);
  }
  commit(): void {
    if (!this.mats.length) return void this.mesh.setEnabled(false);
    this.mesh.thinInstanceSetBuffer('matrix', new Float32Array(this.mats), 16);
    this.mesh.thinInstanceSetBuffer('color', new Float32Array(this.cols), 4);
  }
}

/** The palisade along `lines` (world x, z): each closed (either winding) or open (PLAN_CT2 PAL: a served run ending
 *  on a town wall, its ward on its left - db/palisade.py orients it). `inset` > 0 (a raw ward ring, not a served line)
 *  stands a closed line that far inside it. Its meshes, footprints and walk edges and gaps are added to `built`.
 *  (PLAN_SALLY S2b, rebased from ct2-palgate) `shut` (a siege at the castle stage: layout.castle_shut) closes the gate
 *  tower's passage: two barred leaves across it and a walk edge, no gap. `postern` (served, db/palisade.postern): a
 *  sally door through the stakes there, in peace and war (sallyDoor: never a walk gap, its own pickable box).
 *  Returns its instance count. */
export function buildPalisade(
  scene: Scene, lines: { pts: [number, number][]; closed: boolean; ties?: ([number, number] | null)[] }[], roads: LayoutRoad[], groundAt: (x: number, z: number) => number,
  built: Pick<StructureOutput, 'footprints' | 'revetEdges' | 'revetGaps' | 'casters' | 'receivers'>, inset = 0,
  shut = false, postern?: Postern,
): number {
  const kit = settlementKit(scene);
  const mk = (m: Mesh, mat = kit.wallMat) => ((m.material = mat), new Bucket(m));
  const stake = mk(createDrum(scene, 'palisade:stakes', 7));
  const tip = mk(createDrum(scene, 'palisade:tips', 7, 0));
  const box = mk(MeshBuilder.CreateBox('palisade:timber', { size: 1 }, scene));
  const roof = mk(MeshBuilder.CreateBox('palisade:roof', { size: 1 }, scene), kit.roofMat);
  // every way crossing the line: its opening (along the segment) and the widest of them, for the gate tower
  // (`w` the way's own width: the gate tower stands over the king's road before any slant-widened lane; `cot` the
  // way's run along the line per metre across it, for the gate's posts)
  type Cut = { i: number; s: number; hw: number; w: number; cot: number; x: number; z: number; seg: [number, number, number, number] };
  let gate: Cut | null = null;
  let corners = 0;
  let nCuts = 0;
  let posternOn = false;
  const prepLine = (line: (typeof lines)[number]) => {
  const ring = line.pts;
  const pts = ring.filter((p, i) => i === 0 || Math.hypot(p[0] - ring[i - 1][0], p[1] - ring[i - 1][1]) > 0.05);
  if (line.closed && pts.length > 2 && Math.hypot(pts[0][0] - pts[pts.length - 1][0], pts[0][1] - pts[pts.length - 1][1]) < 0.05) pts.pop();
  if (pts.length < (line.closed ? 3 : 2)) return null;
  const nSeg = line.closed ? pts.length : pts.length - 1;
  let area = 0;
  for (let i = 0; i < pts.length; i++) {
    const [ax, az] = pts[i];
    const [bx, bz] = pts[(i + 1) % pts.length];
    area += ax * bz - bx * az;
  }
  const inS = !line.closed || area > 0 ? 1 : -1;
  // the line stands IN metres inside the ring (a ward's edge is a ditch's lip: bench 11-18, the gate tower's outer
  // posts stood down in the ditch), each corner moved along its two sides' inward normals. (A served line already
  // stands its LIP_M off the ditch - db/palisade.py - and comes straight: the miter at a staircase's every step was
  // the zig-zag, castle_town4.)
  const IN = line.closed ? inset : 0;
  const inN = (i: number): [number, number] => {
    const [ax, az] = pts[(i + pts.length) % pts.length];
    const [bx, bz] = pts[(i + 1) % pts.length];
    const L = Math.hypot(bx - ax, bz - az) || 1;
    return [(-(bz - az) / L) * inS, ((bx - ax) / L) * inS];
  };
  if (IN > 0) {
    const moved = pts.map(([x, z], i) => {
      const [n1x, n1z] = inN(i - 1);
      const [n2x, n2z] = inN(i);
      const m = Math.hypot(n1x + n2x, n1z + n2z);
      const k = m > 0.5 ? (IN * 2) / (m * m) : IN; // (the miter, its spike held at a sharp corner)
      return [x + (n1x + n2x) * k, z + (n1z + n2z) * k] as [number, number];
    });
    pts.splice(0, pts.length, ...moved);
  }
  const cuts: Cut[] = [];
  for (let i = 0; i < nSeg; i++) {
    const [ax, az] = pts[i];
    const [bx, bz] = pts[(i + 1) % pts.length];
    for (const r of roads) {
      const dx = bx - ax;
      const dz = bz - az;
      const ex = r.x2 - r.x1;
      const ez = r.z2 - r.z1;
      const den = dx * ez - dz * ex;
      if (Math.abs(den) < 1e-6) continue;
      const t = ((r.x1 - ax) * ez - (r.z1 - az) * ex) / den;
      const v = ((r.x1 - ax) * dz - (r.z1 - az) * dx) / den;
      if (t < 0 || t > 1 || v < 0 || v > 1) continue;
      const L = Math.hypot(dx, dz);
      // (a way meeting the line at a slant opens it wider, to its width across)
      const sin = Math.abs(den) / (L * Math.hypot(ex, ez));
      const cos = (dx * ex + dz * ez) / (L * Math.hypot(ex, ez));
      cuts.push({
        i, s: t * L, hw: Math.min(6, (roadWidth(r.type) / 2 + 0.7) / Math.max(0.35, sin)), w: roadWidth(r.type),
        cot: (den > 0 ? 1 : -1) * cos / Math.max(0.35, sin), x: ax + dx * t, z: az + dz * t, seg: [ax, az, bx, bz],
      });
    }
  }
  return { line, pts, nSeg, inS, cuts };
  };
  const preps = lines.map(prepLine);
  const widest = (g: Cut | null, c: Cut) => (!g || c.w > g.w + 0.01 || (Math.abs(c.w - g.w) <= 0.01 && c.hw > g.hw + 0.01) ? c : g);
  // (S2 review) shut: every way but the gate tower's is closed too - the stakes stand on across it, no gap
  const shutGate = shut ? preps.reduce<Cut | null>((g, p) => (p ? p.cuts.reduce(widest, g) : g), null) : null;
  for (const prep of preps) {
  if (!prep) continue;
  const { line, pts, nSeg, inS } = prep;
  corners += pts.length;
  gate = prep.cuts.reduce(widest, gate);
  nCuts += prep.cuts.length;
  const cuts = shut ? prep.cuts.filter((c) => c.x === shutGate?.x && c.z === shutGate?.z) : prep.cuts;
  for (const c of shut ? [] : cuts) built.revetGaps.push([c.x, c.z]);
  // (review S3) an open run's walk edge carried on from its last stake to the town wall's line (or tower) it butts on
  if (!line.closed) {
    [[pts[0], line.ties?.[0]], [pts[pts.length - 1], line.ties?.[1]]].forEach(([p, q]) => {
      if (p && q) built.revetEdges.push([p[0], p[1], q[0], q[1]]);
    });
  }
  for (let i = 0; i < nSeg; i++) {
    const [ax, az] = pts[i];
    const [bx, bz] = pts[(i + 1) % pts.length];
    const L = Math.hypot(bx - ax, bz - az);
    if (L < 0.2) continue;
    const ux = (bx - ax) / L;
    const uz = (bz - az) / L;
    const ix = -uz * inS; // into the ward
    const iz = ux * inS;
    // (review S4: a way crossing near a bend opens the next segment too - every segment within its half-width of the
    // crossing is opened where it passes that close)
    const open = cuts.flatMap((c): [number, number][] => {
      if (c.i === i) return [[c.s - c.hw, c.s + c.hw]];
      const p = (c.x - ax) * ux + (c.z - az) * uz;
      const d = Math.abs((c.x - ax) * -uz + (c.z - az) * ux);
      if (d >= c.hw || p < -c.hw || p > L + c.hw) return [];
      const h = Math.sqrt(c.hw * c.hw - d * d);
      // (S2 review) shut: the gate's opening carried round a bend is no way through either (the leaves close its own)
      if (shut) built.revetEdges.push([ax + ux * Math.max(0, p - h), az + uz * Math.max(0, p - h), ax + ux * Math.min(L, p + h), az + uz * Math.min(L, p + h)]);
      return [[p - h, p + h]];
    });
    // (PLAN_SALLY S2b) the postern's opening, on the one segment it stands on: no gap (sallyDoor closes it)
    const pp = postern && !posternOn ? (postern.x - ax) * ux + (postern.z - az) * uz : NaN;
    if (postern && Math.abs((postern.x - ax) * -uz + (postern.z - az) * ux) < 0.8 && pp > -0.2 && pp < L + 0.2) {
      open.push([pp - postern.w / 2 - 0.1, pp + postern.w / 2 + 0.1]);
      posternOn = true;
    }
    open.sort((p, q) => p[0] - q[0]);
    const runs: [number, number][] = [];
    let s0 = 0;
    for (const [c0, c1] of open) {
      if (c0 > s0) runs.push([s0, Math.min(c0, L)]);
      s0 = Math.max(s0, c1);
    }
    if (s0 < L) runs.push([s0, L]);
    for (const [r0, r1] of runs) {
      if (r1 - r0 < 0.3) continue;
      const mx = ax + ux * (r0 + r1) / 2;
      const mz = az + uz * (r0 + r1) / 2;
      built.revetEdges.push([ax + ux * r0, az + uz * r0, ax + ux * r1, az + uz * r1]);
      built.footprints.rects.push({ x: mx + ix * 0.5, z: mz + iz * 0.5, ux, uz, vx: -uz, vz: ux, hw: (r1 - r0) / 2, hl: 0.9 });
      for (let s = r0 + 0.17; s < r1; s += 0.34) {
        const x = ax + ux * s;
        const z = az + uz * s;
        const g = groundAt(x, z);
        const h = 3.6 + h01(x, z) * 0.8;
        const d = 0.3 + h01(z, x) * 0.07;
        stake.put([ux, 0, uz], UP, d, h + 0.6, d, [x, g - 0.6 + (h + 0.6) / 2, z], timberCol(x, z));
        tip.put([ux, 0, uz], UP, d, 0.45, d, [x, g + h + 0.22, z], timberCol(z, x, 0.92));
      }
      // the walk behind: boards on posts ~1.3 m under the stakes' tops, ~3 m a piece, stepped on the ground
      const n = Math.max(1, Math.round((r1 - r0) / 3));
      for (let k = 0; k < n; k++) {
        const a = r0 + ((r1 - r0) * k) / n;
        const l = (r1 - r0) / n;
        const px = ax + ux * (a + l / 2) + ix * 0.75;
        const pz = az + uz * (a + l / 2) + iz * 0.75;
        const g = Math.min(groundAt(px - ux * l / 2, pz - uz * l / 2), groundAt(px, pz), groundAt(px + ux * l / 2, pz + uz * l / 2));
        const wy = g + 2.4;
        box.put([ux, 0, uz], UP, l + 0.04, 0.1, 1.0, [px, wy, pz], timberCol(px, pz, 0.95));
        const qx = px - ux * (l / 2 - 0.2) + ix * 0.4;
        const qz = pz - uz * (l / 2 - 0.2) + iz * 0.4;
        const qg = groundAt(qx, qz);
        box.put([ux, 0, uz], UP, 0.18, wy - qg + 0.3, 0.18, [qx, (wy + qg - 0.3) / 2, qz], timberCol(qz, qx, 0.85));
      }
    }
  }
  }
  // the gate tower over the widest way: four posts, a boarded fighting chamber over the passage, a shingled gable
  if (gate) {
    const [ax, az, bx, bz] = gate.seg;
    const L = Math.hypot(bx - ax, bz - az);
    const U: V3 = [(bx - ax) / L, 0, (bz - az) / L];
    const V: V3 = [-U[2], 0, U[0]];
    const g0 = groundAt(gate.x, gate.z);
    const hw = gate.hw - 0.1;
    // (review S4) a slanting way runs along the line as it crosses: the posts 1.4 m before and behind the line stand
    // where it has run to, clear of it, and the chamber is long enough to stand on them
    const k = Math.max(-3, Math.min(3, 1.4 * gate.cot));
    for (const a of [-1, 1]) for (const b of [-1, 1]) {
      const x = gate.x + U[0] * (a * hw + b * k) + V[0] * b * 1.4;
      const z = gate.z + U[2] * (a * hw + b * k) + V[2] * b * 1.4;
      const g = groundAt(x, z);
      box.put(U, UP, 0.4, g0 + 6.6 - g + 0.5, 0.4, [x, (g0 + 6.6 + g - 0.5) / 2, z], timberCol(x, z, 0.85));
    }
    if (shut) {
      // (PLAN_SALLY D10, ct2-palgate rebased) the castle stage: the passage closed by two barred leaves (as
      // townWall's shut gate) and a walk edge across it - no gap (none was pushed)
      const lh = 3.4;
      for (const s of [-1, 1]) {
        const lx = gate.x + U[0] * s * hw / 2;
        const lz = gate.z + U[2] * s * hw / 2;
        box.put(U, UP, hw - 0.05, lh, 0.14, [lx, g0 + lh / 2 + 0.02, lz], timberCol(lx, lz));
      }
      box.put(U, UP, hw * 2 + 0.3, 0.22, 0.2, [gate.x + V[0] * 0.17, g0 + lh * 0.55, gate.z + V[2] * 0.17], timberCol(gate.z, gate.x));
      built.revetEdges.push([gate.x - U[0] * hw, gate.z - U[2] * hw, gate.x + U[0] * hw, gate.z + U[2] * hw]);
      built.footprints.rects.push({ x: gate.x, z: gate.z, ux: U[0], uz: U[2], vx: -U[2], vz: U[0], hw, hl: 0.25 });
    }
    box.put(U, UP, hw * 2 + 0.8 + 2 * Math.abs(k), 2.1, 3.4, [gate.x, g0 + 5.35, gate.z], timberCol(gate.x, gate.z));
    box.put(U, UP, hw * 2 + 1.2 + 2 * Math.abs(k), 0.25, 3.8, [gate.x, g0 + 4.2, gate.z], timberCol(gate.z, gate.x, 0.8));
    const pitch = 0.65;
    const half = 1.9 + 0.4;
    for (const s of [-1, 1]) {
      const N: V3 = [V[0] * s * Math.sin(pitch), Math.cos(pitch), V[2] * s * Math.sin(pitch)];
      const S = half / Math.cos(pitch);
      const rise = half * Math.tan(pitch);
      const c: V3 = [gate.x + V[0] * s * half / 2, g0 + 6.4 + rise / 2 - 0.2, gate.z + V[2] * s * half / 2];
      roof.put(U, N, hw * 2 + 1.4 + 2 * Math.abs(k), 0.1, S, c, shingleCol(gate.x + s, gate.z));
    }
  }
  if (postern && posternOn) {
    // the sally door through the stakes (barred, its box pickable) and the stakes run on short over its lintel
    sallyDoor(scene, (...a) => box.put(...a), groundAt, postern, 2.05, 0, true, built);
    const a = (postern.bearing_deg * Math.PI) / 180;
    const [ux, uz] = [-Math.sin(a), Math.cos(a)];
    const g0 = groundAt(postern.x, postern.z);
    for (let s = -postern.w / 2 - 0.1 + 0.17; s < postern.w / 2 + 0.1; s += 0.34) {
      const x = postern.x + ux * s;
      const z = postern.z + uz * s;
      const h = 3.6 + h01(x, z) * 0.8;
      stake.put([ux, 0, uz], UP, 0.3, h - 2.3, 0.3, [x, g0 + 2.3 + (h - 2.3) / 2, z], timberCol(x, z));
      tip.put([ux, 0, uz], UP, 0.3, 0.45, 0.3, [x, g0 + h + 0.22, z], timberCol(z, x, 0.92));
    }
  }
  const all = [stake, tip, box, roof];
  all.forEach((b) => b.commit());
  const meshes = all.map((b) => b.mesh).filter((m) => m.isEnabled());
  built.casters.push(...meshes);
  built.receivers.push(...meshes);
  const instances = all.reduce((k, b) => k + b.mats.length / 16, 0);
  console.info(`[palisade] ${lines.length} runs, ${corners} corners, ${nCuts} openings, ${instances} instances`);
  return instances;
}
