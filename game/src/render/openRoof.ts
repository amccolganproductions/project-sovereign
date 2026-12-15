import {
  Color3,
  MaterialPluginBase,
  Matrix,
  Mesh,
  MeshBuilder,
  Quaternion,
  ShaderLanguage,
  StandardMaterial,
  Vector3,
  VertexData,
  type AbstractEngine,
  type AbstractMesh,
  type Material,
  type MaterialDefines,
  type Nullable,
  type Scene,
  type SubMesh,
  type UniformBuffer,
} from '@babylonjs/core';
import { ArchSurfacePlugin } from './archSurface';
import { kitRoofTexture, kitWallTexture } from './settlementKit';
import { frontWinding } from './settlementMeshes';

/**
 * A ROOM OPEN TO ITS ROOF — the interior tier's great hall or chapel on the
 * top storey of its block (backend db/keep_dims.py `open_roof`).
 *
 * Such a room does not lift its storey (which would lift the eaves the
 * settlement tier draws — a manor's ranges grew three metres for an
 * upper-floor chapel). Its walls rise to the eaves the exterior already has,
 * and above them the room is open to the roof: the gable ends stand on its
 * end walls up to the roof line, and the roof's underside closes it over.
 *
 * - The underside is ONE-SIDED, facing down into the room: the dollhouse
 *   camera looks down on it from above and sees nothing (its back is
 *   culled), a low camera inside the room sees the roof pitched over it.
 * - Nothing overlaps coplanar: a gable sits ON its wall's top (its bottom is
 *   left open), the underside starts at the long walls' top edge and ends at
 *   the gables' inner faces — every join abuts, none overlaps.
 *
 * Built per room in the ROOM's plan frame (the keep block's): `r` runs along
 * the ridge, `a` across it, heights are world y.
 */

type V3 = [number, number, number];

/** The roof over one open room. */
export interface OpenRoofFrame {
  /** plan (u, v) -> world (x, z): the frame the rooms were laid in. */
  toWorld(u: number, v: number): [number, number];
  /** The ridge runs along plan u (else along plan v). */
  alongU: boolean;
  /** The ridge line's across coordinate, the half span, the rise. */
  am: number;
  half: number;
  rise: number;
  /** World y of the eaves (the room's wall tops). */
  eaveY: number;
}

/**
 * The rise of a keep block's gable roof over a span — MIRROR:
 * settlementBuildings keepBlock (`pitch = min(46 deg, atan(min(6, span *
 * 0.45) / (span / 2)))`), which keep_dims_probe pins.
 */
export function gableRise(span: number): number {
  const pitch = Math.min(46 * (Math.PI / 180), Math.atan(Math.min(6, span * 0.45) / (span / 2)));
  return (span / 2) * Math.tan(pitch);
}

const sub = (a: V3, b: V3): V3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const dot = (a: V3, b: V3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const norm = (a: V3): V3 => {
  const l = Math.hypot(a[0], a[1], a[2]) || 1;
  return [a[0] / l, a[1] / l, a[2] / l];
};

/** Metres of wall per texture repeat (render/wallUV.ts WALL_TILE_U / V). */
const TILE_U = 1.56;
const TILE_V = 2.0;

class Faces {
  readonly pos: number[] = [];
  readonly nrm: number[] = [];
  readonly uv: number[] = [];
  readonly idx: number[] = [];
  /** A flat convex polygon facing `out`; uv in metres along `uAxis` and up. */
  poly(pts: V3[], out: V3, uAxis: V3): void {
    if (pts.length < 3) return;
    let n = norm(cross(sub(pts[1], pts[0]), sub(pts[2], pts[0])));
    if (dot(n, out) < 0) n = [-n[0], -n[1], -n[2]];
    const base = this.pos.length / 3;
    for (const p of pts) {
      this.pos.push(p[0], p[1], p[2]);
      this.nrm.push(n[0], n[1], n[2]);
      this.uv.push(dot(p, uAxis) / TILE_U, p[1] / TILE_V);
    }
    for (let i = 1; i + 1 < pts.length; i++) {
      const g = dot(cross(sub(pts[i], pts[0]), sub(pts[i + 1], pts[0])), n) * frontWinding();
      if (g >= 0) this.idx.push(base, base + i, base + i + 1);
      else this.idx.push(base, base + i + 1, base + i);
    }
  }
  mesh(name: string, scene: Scene): Mesh | null {
    if (this.idx.length === 0) return null;
    const m = new Mesh(name, scene);
    const vd = new VertexData();
    vd.positions = this.pos;
    vd.normals = this.nrm;
    vd.uvs = this.uv;
    vd.indices = this.idx;
    vd.applyToMesh(m);
    m.isPickable = false;
    return m;
  }
}

function helpers(f: OpenRoofFrame) {
  const P = (r: number, a: number, y: number): V3 => {
    const [x, z] = f.alongU ? f.toWorld(r, a) : f.toWorld(a, r);
    return [x, y, z];
  };
  /** World direction of +r and of +a (horizontal unit vectors). */
  const o = P(0, 0, 0);
  const dR = norm(sub(P(1, 0, 0), o));
  const dA = norm(sub(P(0, 1, 0), o));
  const yRoof = (a: number) => f.eaveY + f.rise * Math.max(0, 1 - Math.abs(a - f.am) / f.half);
  /** Across breakpoints over [a0, a1]: its ends and the ridge if inside. */
  const breaks = (a0: number, a1: number) =>
    f.am > a0 + 0.01 && f.am < a1 - 0.01 ? [a0, f.am, a1] : [a0, a1];
  return { P, dR, dA, yRoof, breaks };
}

/** The roof's underside over [r0, r1] x [a0, a1], facing down. */
export function roofUnderside(scene: Scene, name: string, f: OpenRoofFrame,
  r0: number, r1: number, a0: number, a1: number): Mesh | null {
  if (r1 - r0 < 0.2 || a1 - a0 < 0.2) return null;
  const { P, dR, yRoof, breaks } = helpers(f);
  const g = new Faces();
  const bs = breaks(a0, a1);
  for (let i = 0; i + 1 < bs.length; i++) {
    const [aa, ab] = [bs[i], bs[i + 1]];
    g.poly([P(r0, aa, yRoof(aa)), P(r1, aa, yRoof(aa)), P(r1, ab, yRoof(ab)), P(r0, ab, yRoof(ab))], [0, -1, 0], dR);
  }
  return g.mesh(name, scene);
}

/**
 * A gable on the end wall at ridge coordinate `at` (the room's end), its
 * outside toward `dir` (+1: +r), from `inner` metres inside the end to
 * `outer` metres outside it (the wall's own faces), over [a0, a1] and from
 * the eaves up to the roof line. `inside` is the face toward the room (the
 * room's finish); `outside` every other face (the castle's stone). Its
 * bottom sits on the wall top and is left open.
 */
export function gablePrism(scene: Scene, name: string, f: OpenRoofFrame,
  at: number, dir: 1 | -1, inner: number, outer: number, a0: number, a1: number):
  { inside: Mesh | null; outside: Mesh | null } {
  const { P, dR, dA, yRoof, breaks } = helpers(f);
  const rIn = at - dir * inner;
  const rOut = at + dir * outer;
  const bs = breaks(a0, a1);
  const same = (p: V3, q: V3) => Math.abs(p[1] - q[1]) < 1e-4 && Math.hypot(p[0] - q[0], p[2] - q[2]) < 1e-4;
  const face = (r: number): V3[] => {
    const pts = [
      P(r, a0, f.eaveY), P(r, a1, f.eaveY),
      ...[...bs].reverse().map((a) => P(r, a, yRoof(a))),
    ].filter((p, i, arr) => i === 0 || !same(p, arr[i - 1]));
    if (pts.length > 1 && same(pts[0], pts[pts.length - 1])) pts.pop();
    return pts;
  };
  const inG = new Faces();
  const outG = new Faces();
  const toward = (s: number): V3 => [dR[0] * s, 0, dR[2] * s];
  inG.poly(face(rIn), toward(-dir), dA);
  outG.poly(face(rOut), toward(dir), dA);
  // the roof-line tops
  for (let i = 0; i + 1 < bs.length; i++) {
    const [aa, ab] = [bs[i], bs[i + 1]];
    const up: V3 = [0, 1, 0];
    outG.poly([P(rIn, aa, yRoof(aa)), P(rOut, aa, yRoof(aa)), P(rOut, ab, yRoof(ab)), P(rIn, ab, yRoof(ab))], up, dR);
  }
  // the sides, where the room is narrower than the roof
  for (const [a, s] of [[a0, -1], [a1, 1]] as const) {
    if (yRoof(a) - f.eaveY < 0.01) continue;
    outG.poly([P(rIn, a, f.eaveY), P(rOut, a, f.eaveY), P(rOut, a, yRoof(a)), P(rIn, a, yRoof(a))],
      [dA[0] * s, 0, dA[2] * s], dR);
  }
  return { inside: inG.mesh(`${name}:in`, scene), outside: outG.mesh(`${name}:out`, scene) };
}

// ===========================================================================
// A LANDMARK ROOM'S ROOF, SEEN FROM INSIDE (P1; logs/poi-p1/CONTRACT.md
// section 2, the Argon P1 review F4/F5). The castle's open halls above keep
// their one-mesh underside and their own cutaway rule, exactly as they were;
// a landmark's roof is built in PITCHES, each its own unit the cutaway can
// take away alone:
//
// - each pitch: its covering's underside (one-sided, facing down into the
//   room: the thatch, shingle, slate or turf's boards), and its TIMBERS —
//   rafters, the battens across them and the purlins under them;
// - the RIDGE beam (or a lean-to's high plate), shown while any pitch is;
// - the COLLAR TIES between the two pitches, shown only while both are (a
//   tie with one of its rafters gone juts into the air);
// - gable ends on the end walls (a lean-to's two sides, and the strip of
//   wall over its high eave), in the room's own wall kit, going with their
//   walls.
//
// Built in a plan frame of the ridge's own: `r` runs along the ridge (or the
// lean-to's high edge), `a` across it, heights are world y.
// ===========================================================================

/** A pitched roof over one room, in its own plan frame. */
export interface PitchedRoofFrame {
  mode: 'gable' | 'lean_to';
  /** World XZ of the frame's origin, the unit along the ridge (r) and the
   *  unit across it (a). */
  ox: number;
  oz: number;
  ux: number;
  uz: number;
  vx: number;
  vz: number;
  /** The room's extent in the frame: [r0, r1] along, [a0, a1] across. */
  r0: number;
  r1: number;
  a0: number;
  a1: number;
  /** gable: the ridge's across coordinate. A lean-to rises toward a1. */
  am: number;
  /** World y of the eaves (the wall heads) and the rise to the ridge. */
  eaveY: number;
  rise: number;
}

/** World (x, y, z) of a frame point. */
const framePoint = (f: PitchedRoofFrame, r: number, a: number, y: number): V3 =>
  [f.ox + f.ux * r + f.vx * a, y, f.oz + f.uz * r + f.vz * a];

/** The roof's height (world y) over across-coordinate `a`. */
export function pitchedRoofY(f: PitchedRoofFrame, a: number): number {
  if (f.mode === 'lean_to') {
    const t = (a - f.a0) / Math.max(0.01, f.a1 - f.a0);
    return f.eaveY + f.rise * Math.max(0, Math.min(1, t));
  }
  const t = a <= f.am
    ? (a - f.a0) / Math.max(0.01, f.am - f.a0)
    : (f.a1 - a) / Math.max(0.01, f.a1 - f.am);
  return f.eaveY + f.rise * Math.max(0, Math.min(1, t));
}

/** The frame's (r, a) of a world point. */
export function pitchedRoofPlan(f: PitchedRoofFrame, x: number, z: number): [number, number] {
  const dx = x - f.ox;
  const dz = z - f.oz;
  return [dx * f.ux + dz * f.uz, dx * f.vx + dz * f.vz];
}

/** One pitch of a landmark roof, as the cutaway reads it. */
export interface RoofPitch {
  /** The underside and the timbers under it: shown and hidden together. */
  meshes: Mesh[];
  /** The plane's outward (upper) unit normal, and a point on it. */
  n: V3;
  p: V3;
  /** Its horizontal outward direction (unit): the side it falls to. */
  hx: number;
  hz: number;
  /** Its footprint in plan (world XZ), the across range it covers. */
  foot: [number, number][];
  aLo: number;
  aHi: number;
  eaveY: number;
}

export interface PitchedRoofBuilt {
  pitches: RoofPitch[];
  /** The ridge beam (a lean-to's high plate): shown while any pitch is. */
  ridge: Mesh | null;
  /** The collar ties: shown only while every pitch is. */
  collar: Mesh | null;
  /** World y of the collar ties (gable), else NaN. */
  collarY: number;
}

/** Timber sections (metres): batten, rafter, purlin; the rafters' spacing. */
const BATTEN_T = 0.03;
const RAFTER_D = 0.13;
const RAFTER_W = 0.09;
const RAFTER_STEP = 0.55;
const PURLIN_D = 0.15;
/** How far under the roof plane a rafter's lower face hangs (a hook's depth). */
export const ROOF_FRAME_DROP = BATTEN_T + RAFTER_D;

/** A box source with thin instances (unit box, posed by matrices). */
function boxesMesh(scene: Scene, name: string, mats: number[], material: Material): Mesh | null {
  if (mats.length === 0) return null;
  const m = MeshBuilder.CreateBox(name, { size: 1 }, scene);
  m.material = material;
  m.isPickable = false;
  m.thinInstanceSetBuffer('matrix', new Float32Array(mats), 16);
  return m;
}

/** A unit box laid along `x` (world unit), `y` its second axis (unit, square
 *  to x), sized (sx along x, sy along y, sz along x × y), centred at c. */
function poseBox(out: number[], x: V3, y: V3, sx: number, sy: number, sz: number, c: V3): void {
  const z = norm(cross(x, y));
  const q = Quaternion.RotationQuaternionFromAxis(
    new Vector3(x[0], x[1], x[2]), new Vector3(y[0], y[1], y[2]), new Vector3(z[0], z[1], z[2]),
  );
  Matrix.Compose(new Vector3(sx, sy, sz), q, new Vector3(c[0], c[1], c[2])).copyToArray(out, out.length);
}

/**
 * The roof over one landmark room: its pitches (underside + timbers), its
 * ridge and its collar ties. `inset` trims the pitches along the ridge to the
 * end walls' inner faces (the gables stand there). Every mesh is unpickable.
 */
export function buildPitchedRoof(
  scene: Scene,
  name: string,
  f: PitchedRoofFrame,
  inset: number,
  underMat: Material,
  timberMat: Material,
): PitchedRoofBuilt {
  const R: V3 = [f.ux, 0, f.uz];
  const V: V3 = [f.vx, 0, f.vz];
  const rA = f.r0 + inset;
  const rB = f.r1 - inset;
  const rLen = rB - rA;
  const out: PitchedRoofBuilt = { pitches: [], ridge: null, collar: null, collarY: NaN };
  if (rLen < 0.4 || f.a1 - f.a0 < 0.4) return out;
  const spans: [number, number][] = f.mode === 'lean_to' ? [[f.a0, f.a1]] : [[f.a0, f.am], [f.am, f.a1]];
  spans.forEach(([aLo, aHi], k) => {
    if (aHi - aLo < 0.2) return;
    const yLo = pitchedRoofY(f, aLo);
    const yHi = pitchedRoofY(f, aHi);
    // The plane's upper normal: across the pitch it rises (yHi - yLo) over
    // (aHi - aLo); its normal leans to the low side.
    const slope = (yHi - yLo) / (aHi - aLo);
    const n = norm([-slope * V[0], 1, -slope * V[2]]);
    const inward: V3 = [-n[0], -n[1], -n[2]];
    const p0 = framePoint(f, (rA + rB) / 2, aLo, yLo);
    const p1 = framePoint(f, (rA + rB) / 2, aHi, yHi);
    const along = sub(p1, p0);
    const L = Math.hypot(along[0], along[1], along[2]);
    // the slope's direction, the rafters' long axis
    const at = (r: number, t: number, drop: number): V3 => {
      const a = aLo + (aHi - aLo) * t;
      const q = framePoint(f, r, a, pitchedRoofY(f, a));
      return [q[0] + inward[0] * drop, q[1] + inward[1] * drop, q[2] + inward[2] * drop];
    };
    // --- the covering's underside ---
    const g = new Faces();
    g.poly([
      framePoint(f, rA, aLo, yLo), framePoint(f, rB, aLo, yLo),
      framePoint(f, rB, aHi, yHi), framePoint(f, rA, aHi, yHi),
    ], inward, R);
    const under = g.mesh(`${name}:under:${k}`, scene);
    if (under) under.material = underMat;
    // --- its timbers: battens under the covering, rafters under them,
    // purlins under the rafters ---
    const mats: number[] = [];
    const nB = Math.max(2, Math.round(L / 0.33));
    for (let i = 0; i < nB; i++) {
      const t = (i + 0.5) / nB;
      poseBox(mats, R, n, rLen, BATTEN_T, 0.05, at((rA + rB) / 2, t, BATTEN_T / 2 + 0.004));
    }
    const nR = Math.max(2, Math.round(rLen / RAFTER_STEP) + 1);
    for (let i = 0; i < nR; i++) {
      const r = rA + RAFTER_W / 2 + (rLen - RAFTER_W) * (i / (nR - 1));
      poseBox(mats, R, n, RAFTER_W, RAFTER_D, L, at(r, 0.5, BATTEN_T + RAFTER_D / 2 + 0.004));
    }
    const purlinTs = L > 2.4 ? [0.36, 0.7] : [0.55];
    for (const t of purlinTs) {
      poseBox(mats, R, n, rLen, PURLIN_D, 0.12, at((rA + rB) / 2, t, BATTEN_T + RAFTER_D + PURLIN_D / 2 + 0.004));
    }
    const timbers = boxesMesh(scene, `${name}:timbers:${k}`, mats, timberMat);
    const meshes = [under, timbers].filter((m): m is Mesh => m !== null);
    // The side it falls to: the plane's normal, horizontally.
    const hl = Math.hypot(n[0], n[2]) || 1;
    const corners: [number, number][] = [
      [framePoint(f, f.r0, aLo, 0)[0], framePoint(f, f.r0, aLo, 0)[2]],
      [framePoint(f, f.r1, aLo, 0)[0], framePoint(f, f.r1, aLo, 0)[2]],
      [framePoint(f, f.r1, aHi, 0)[0], framePoint(f, f.r1, aHi, 0)[2]],
      [framePoint(f, f.r0, aHi, 0)[0], framePoint(f, f.r0, aHi, 0)[2]],
    ];
    out.pitches.push({
      meshes,
      n,
      p: p0,
      hx: n[0] / hl,
      hz: n[2] / hl,
      foot: corners,
      aLo,
      aHi,
      eaveY: f.eaveY,
    });
  });
  // --- the ridge beam, or a lean-to's high plate ---
  const yaw: V3 = R;
  const up: V3 = [0, 1, 0];
  const ridgeMats: number[] = [];
  if (f.mode === 'gable') {
    poseBox(ridgeMats, yaw, up, rLen, 0.2, 0.16, framePoint(f, (rA + rB) / 2, f.am, f.eaveY + f.rise - BATTEN_T - 0.1));
  } else {
    poseBox(ridgeMats, yaw, up, rLen, 0.18, 0.2, framePoint(f, (rA + rB) / 2, f.a1 - 0.12, f.eaveY + f.rise - BATTEN_T - 0.16));
  }
  out.ridge = boxesMesh(scene, `${name}:ridge`, ridgeMats, timberMat);
  // --- collar ties, beside every third rafter pair ---
  if (f.mode === 'gable' && out.pitches.length === 2) {
    const k = 0.58;
    const yc = f.eaveY + f.rise * k;
    // where each pitch's rafters' lower face meets the tie's height
    const drop = (BATTEN_T + RAFTER_D) * 1.1;
    const aL = f.a0 + (f.am - f.a0) * k + drop;
    const aR = f.a1 - (f.a1 - f.am) * k - drop;
    if (aR - aL > 0.4) {
      const tieMats: number[] = [];
      const nR = Math.max(2, Math.round(rLen / RAFTER_STEP) + 1);
      for (let i = 1; i < nR - 1; i += 3) {
        const r = rA + RAFTER_W / 2 + (rLen - RAFTER_W) * (i / (nR - 1)) + RAFTER_W;
        poseBox(tieMats, V, up, aR - aL, 0.14, 0.08, framePoint(f, r, (aL + aR) / 2, yc));
      }
      out.collar = boxesMesh(scene, `${name}:collar`, tieMats, timberMat);
      out.collarY = yc;
    }
  }
  return out;
}

/** One end of a landmark roof: the wall that closes it, posed with its wall. */
export interface RoofEndWall {
  mesh: Mesh;
  /** The wall line it stands on: its midpoint, length, yaw, outward normal. */
  midX: number;
  midZ: number;
  len: number;
  yaw: number;
  nx: number;
  nz: number;
}

/**
 * The walls that close a landmark roof over its wall heads, in UNIT local
 * space posed by the mesh's own transform — so the kit material's analytic
 * surface (render/archSurface.ts: every source a unit cube scaled to size)
 * measures them as it measures a wall box, and a timber frame fits its bays
 * across a gable as it does across the wall under it.
 *
 * - gable: a triangle on each end wall (r0 and r1), eaves to ridge;
 * - lean_to: a sloping triangle on each side wall (r0 and r1), and a strip of
 *   wall the full rise tall over the high eave (a1).
 *
 * `inner`/`outer`: how far the walls stand inside and outside the room's ring.
 */
export function buildRoofEnds(
  scene: Scene,
  name: string,
  f: PitchedRoofFrame,
  inner: number,
  outer: number,
): RoofEndWall[] {
  const out: RoofEndWall[] = [];
  const W = f.a1 - f.a0;
  const D = inner + outer;
  if (W < 0.4 || f.rise < 0.05 || D < 0.02) return out;
  const X: V3 = [f.vx, 0, f.vz];
  const Y: V3 = [0, 1, 0];
  const Z = norm(cross(X, Y)); // along the ridge (+R or -R, by the frame's handedness)
  const rz = f.ux * Z[0] + f.uz * Z[2]; // +1 or -1
  // The roof line across the end, in unit coords (x across, y up).
  const ux = (a: number) => (a - f.a0) / W - 0.5;
  const line: [number, number][] = f.mode === 'gable'
    ? [[-0.5, -0.5], [0.5, -0.5], [ux(f.am), 0.5]]
    : [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5]];
  for (const end of [0, 1] as const) {
    const dir = end === 1 ? 1 : -1;
    const rEnd = end === 1 ? f.r1 : f.r0;
    // world r of the inner and outer faces, and the centre between them
    const rIn = rEnd - dir * inner;
    const rOut = rEnd + dir * outer;
    const rc = (rIn + rOut) / 2;
    // local z of a world r (local +z is world rz * R)
    const zOf = (r: number) => ((r - rc) * rz) / D;
    const zIn = zOf(rIn);
    const zOut = zOf(rOut);
    const g = new Faces();
    const pt = (x: number, y: number, z: number): V3 => [x, y, z];
    // the room lies toward world -dir * R
    const towardRoom: V3 = [0, 0, -dir * rz];
    g.poly(line.map(([x, y]) => pt(x, y, zIn)), towardRoom, [1, 0, 0]);
    g.poly(line.map(([x, y]) => pt(x, y, zOut)), [0, 0, dir * rz], [1, 0, 0]);
    // the roof-line tops and (lean-to) the high side
    for (let i = 1; i < line.length; i++) {
      const [x1, y1] = line[i];
      const [x2, y2] = line[(i + 1) % line.length];
      // outward in the (x, y) plane: away from the triangle's centroid
      const cx = (line[0][0] + line[1][0] + line[2][0]) / 3;
      const cy = (line[0][1] + line[1][1] + line[2][1]) / 3;
      let ox = -(y2 - y1);
      let oy = x2 - x1;
      if (ox * ((x1 + x2) / 2 - cx) + oy * ((y1 + y2) / 2 - cy) < 0) {
        ox = -ox;
        oy = -oy;
      }
      g.poly([pt(x1, y1, zIn), pt(x2, y2, zIn), pt(x2, y2, zOut), pt(x1, y1, zOut)], [ox, oy, 0], [1, 0, 0]);
    }
    const mesh = g.mesh(`${name}:end:${end}`, scene);
    if (!mesh) continue;
    const c = framePoint(f, rc, (f.a0 + f.a1) / 2, f.eaveY + f.rise / 2);
    mesh.position.set(c[0], c[1], c[2]);
    mesh.rotationQuaternion = Quaternion.RotationQuaternionFromAxis(
      new Vector3(X[0], X[1], X[2]), new Vector3(Y[0], Y[1], Y[2]), new Vector3(Z[0], Z[1], Z[2]),
    );
    mesh.scaling.set(W, f.rise, D);
    const m0 = framePoint(f, rEnd, (f.a0 + f.a1) / 2, 0);
    const pa = framePoint(f, rEnd, f.a0, 0);
    const pb = framePoint(f, rEnd, f.a1, 0);
    out.push({
      mesh,
      midX: m0[0],
      midZ: m0[2],
      len: W,
      yaw: -Math.atan2(pb[2] - pa[2], pb[0] - pa[0]),
      nx: f.ux * dir,
      nz: f.uz * dir,
    });
  }
  if (f.mode === 'lean_to') {
    // The strip of wall over the high eave, between the side walls' inner faces.
    const rA = f.r0 + inner;
    const rB = f.r1 - inner;
    if (rB - rA > 0.2) {
      const mesh = MeshBuilder.CreateBox(`${name}:high`, { size: 1 }, scene);
      mesh.isPickable = false;
      const aIn = f.a1 - inner;
      const aOut = f.a1 + outer;
      const c = framePoint(f, (rA + rB) / 2, (aIn + aOut) / 2, f.eaveY + f.rise / 2);
      const RX: V3 = [f.ux, 0, f.uz];
      const RZ = norm(cross(RX, Y));
      mesh.position.set(c[0], c[1], c[2]);
      mesh.rotationQuaternion = Quaternion.RotationQuaternionFromAxis(
        new Vector3(RX[0], RX[1], RX[2]), new Vector3(0, 1, 0), new Vector3(RZ[0], RZ[1], RZ[2]),
      );
      mesh.scaling.set(rB - rA, f.rise, D);
      const m0 = framePoint(f, (rA + rB) / 2, f.a1, 0);
      const pa = framePoint(f, rA, f.a1, 0);
      const pb = framePoint(f, rB, f.a1, 0);
      out.push({
        mesh,
        midX: m0[0],
        midZ: m0[2],
        len: rB - rA,
        yaw: -Math.atan2(pb[2] - pa[2], pb[0] - pa[0]),
        nx: f.vx,
        nz: f.vz,
      });
    }
  }
  return out;
}

/**
 * SMOKE-BLACKENING (P1.2): a roof over a fire is sooted where the smoke
 * gathers — hardest straight over the hearth, and the higher the darker
 * (smoke pools under the ridge). ONE vec4 uniform, (hearth x, y, z,
 * strength), and arithmetic in the fragment: no texture, no vertex buffer.
 * Strength 0 draws exactly as without it.
 */
export class RoofSmokePlugin extends MaterialPluginBase {
  /** (hearth x, y, z, strength 0..1). */
  smoke: [number, number, number, number] = [0, 0, 0, 0];

  constructor(material: Material) {
    super(material, 'RoofSmoke', 230, { ROOFSMOKE: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }

  override getClassName(): string {
    return 'RoofSmokePlugin';
  }

  override isCompatible(_l: ShaderLanguage): boolean {
    return true;
  }

  override prepareDefines(defines: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    defines['ROOFSMOKE'] = true;
  }

  override getUniforms(_l?: ShaderLanguage) {
    return {
      ubo: [{ name: 'roofSmoke', size: 4, type: 'vec4' }],
      vertex: '',
      fragment: 'uniform vec4 roofSmoke;\n',
    };
  }

  override bindForSubMesh(ubo: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    const [x, y, z, w] = this.smoke;
    ubo.updateFloat4('roofSmoke', x, y, z, w);
  }

  override getCustomCode(shaderType: string, lang?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'fragment') return null;
    if (lang === ShaderLanguage.WGSL) {
      return {
        CUSTOM_FRAGMENT_UPDATE_DIFFUSE: `
{
  let rs: vec4f = uniforms.roofSmoke;
  if (rs.w > 0.0) {
    let sd: f32 = length(fragmentInputs.vPositionW.xz - rs.xz);
    let sh: f32 = clamp((fragmentInputs.vPositionW.y - rs.y) / 3.0, 0.25, 1.0);
    let sk: f32 = clamp(rs.w * (0.3 + 0.7 * exp(-sd * 0.45)) * sh, 0.0, 0.82);
    baseColor = vec4f(baseColor.rgb * (1.0 - sk), baseColor.a);
  }
}`,
      };
    }
    return {
      CUSTOM_FRAGMENT_UPDATE_DIFFUSE: `
{
  if (roofSmoke.w > 0.0) {
    float sd = length(vPositionW.xz - roofSmoke.xz);
    float sh = clamp((vPositionW.y - roofSmoke.y) / 3.0, 0.25, 1.0);
    float sk = clamp(roofSmoke.w * (0.3 + 0.7 * exp(-sd * 0.45)) * sh, 0.0, 0.82);
    baseColor.rgb *= 1.0 - sk;
  }
}`,
    };
  }
}

/** The covering's underside, per material: its painted tile, how it tiles,
 *  the colour it reads from below (darker than the weather side), and its
 *  joints' colour. A turf roof is boards from below (the turves lie on them). */
const UNDERSIDES: Record<
  'thatch' | 'shingle' | 'slate' | 'turf' | 'tile',
  { tex: 'thatch' | 'shingle' | 'slate' | 'tile' | 'plank'; tu: number; tv: number; tint: [number, number, number]; sec: string; bump: number }
> = {
  thatch: { tex: 'thatch', tu: 1.4, tv: 1.4, tint: [0.66, 0.55, 0.38], sec: '#3B3022', bump: 0.05 },
  shingle: { tex: 'shingle', tu: 0.9, tv: 0.9, tint: [0.56, 0.45, 0.34], sec: '#1C1814', bump: 0.03 },
  slate: { tex: 'slate', tu: 1.3, tv: 1.3, tint: [0.44, 0.44, 0.47], sec: '#1C1814', bump: 0.025 },
  tile: { tex: 'tile', tu: 1.1, tv: 1.1, tint: [0.6, 0.4, 0.3], sec: '#1C1814', bump: 0.03 },
  turf: { tex: 'plank', tu: 1.5, tv: 2.4, tint: [0.5, 0.4, 0.3], sec: '#1E1914', bump: 0.02 },
};

/**
 * One landmark room's two roof materials — the covering's underside (the
 * settlement kit's own roof tile through ArchSurfacePlugin, one layer: no
 * instance colour, so the tint rides the diffuse) and the timbers — each with
 * the room's smoke. Per room, because the smoke's hearth is the room's.
 */
export function landmarkRoofMaterials(
  scene: Scene,
  roomId: string,
  material: 'thatch' | 'shingle' | 'slate' | 'turf' | 'tile',
): { under: StandardMaterial; timber: StandardMaterial; smoke: RoofSmokePlugin[] } {
  const u = UNDERSIDES[material] ?? UNDERSIDES.thatch;
  const under = new StandardMaterial(`mat:roofunder:${roomId}`, scene);
  under.diffuseColor = new Color3(u.tint[0], u.tint[1], u.tint[2]);
  under.specularColor = Color3.Black();
  under.ambientColor = Color3.White();
  under.maxSimultaneousLights = 8;
  const tex = u.tex === 'plank' ? kitWallTexture(scene, 'plank') : kitRoofTexture(scene, u.tex);
  new ArchSurfacePlugin(under, [
    { texture: tex, tileU: u.tu, tileV: u.tv, fitU: false, fitV: false, secondary: Color3.FromHexString(u.sec), bump: u.bump, maskHeight: 0.1 },
  ]);
  const timber = new StandardMaterial(`mat:rooftimber:${roomId}`, scene);
  timber.diffuseColor = new Color3(0.36, 0.26, 0.18);
  timber.specularColor = new Color3(0.04, 0.035, 0.03);
  timber.specularPower = 12;
  timber.ambientColor = Color3.White();
  timber.maxSimultaneousLights = 8;
  return { under, timber, smoke: [new RoofSmokePlugin(under), new RoofSmokePlugin(timber)] };
}
