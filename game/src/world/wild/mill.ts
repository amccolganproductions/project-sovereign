import type { Material, Scene } from '@babylonjs/core';
import { Matrix, Mesh, Quaternion, TransformNode, Vector3, VertexData } from '@babylonjs/core';
import { frontWinding } from '../../render/settlementMeshes';
import type { DriveSource } from '../machines/drive';
import type { WildMass, WildWater, XZ } from './layout';
import { lineDist, segDist, waterLevelAt } from './layout';

/**
 * THE MILLS' MOVING PARTS (S3b) — a windmill's SAILS and a watermill's
 * WHEEL, each one mesh in its own frame turning slowly about its shaft (a
 * rotation per frame, no physics), on the settlement kit's detail material
 * (the timbers of the wreck and the jetties: the same grade, cloud shade,
 * lying snow and shadows).
 *
 *   sails   four lattice sails on two crossed stocks through the poll end of
 *           the windshaft: each a whip with its bars and hemlaths, sailcloth
 *           spread on one opposite pair, the other two bare lattice (the
 *           miller has reefed them). The shaft is tilted up a few degrees and
 *           run out far enough that the sails' sweep clears the tower's
 *           taper; their tips never come lower than a man's reach over the
 *           ground under them.
 *   wheel   two shrouds of felloes, the spokes, a hub on its axle, the
 *           floats (paddles) between the shrouds — an overshot wheel's
 *           buckets get their sole boards too.
 *
 * Frames (the server's, db/wild_map S3b): sails face −EZ = (sin yaw, −cos
 * yaw), sweeping in the EX–up plane; a wheel's axle is EX and it turns in
 * the EZ–up plane.
 *
 * THE MILL'S DRIVE (the mill slice): a mill the server describes a machine for
 * hands each a DriveSource (world/machines/drive.ts) — the pace of the moment,
 * eased, 0 standing still — and the gear train inside turns by the same one.
 * Without one (every old mill) the pace is today's, exactly.
 */

type V3 = [number, number, number];
type RGBA = readonly [number, number, number, number];

/** Boxes merged into one vertex-coloured mesh, in a local frame. */
export class BoxGeo {
  readonly pos: number[] = [];
  readonly nrm: number[] = [];
  readonly col: number[] = [];
  readonly idx: number[] = [];
  private readonly w = frontWinding();
  /** A box at `c` with unit axes a, b (c = a x b) and full sizes sa, sb, sc. */
  box(c: V3, a: V3, b: V3, sa: number, sb: number, sc: number, col: RGBA): void {
    const n3: V3 = [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
    const A = [a[0] * sa * 0.5, a[1] * sa * 0.5, a[2] * sa * 0.5];
    const B = [b[0] * sb * 0.5, b[1] * sb * 0.5, b[2] * sb * 0.5];
    const C = [n3[0] * sc * 0.5, n3[1] * sc * 0.5, n3[2] * sc * 0.5];
    const P = (i: number, j: number, k: number): V3 => [c[0] + A[0] * i + B[0] * j + C[0] * k, c[1] + A[1] * i + B[1] * j + C[1] * k, c[2] + A[2] * i + B[2] * j + C[2] * k];
    const faces: [V3, V3[]][] = [
      [a, [P(1, -1, -1), P(1, 1, -1), P(1, 1, 1), P(1, -1, 1)]],
      [[-a[0], -a[1], -a[2]], [P(-1, -1, -1), P(-1, -1, 1), P(-1, 1, 1), P(-1, 1, -1)]],
      [b, [P(-1, 1, -1), P(-1, 1, 1), P(1, 1, 1), P(1, 1, -1)]],
      [[-b[0], -b[1], -b[2]], [P(-1, -1, -1), P(1, -1, -1), P(1, -1, 1), P(-1, -1, 1)]],
      [n3, [P(-1, -1, 1), P(1, -1, 1), P(1, 1, 1), P(-1, 1, 1)]],
      [[-n3[0], -n3[1], -n3[2]], [P(-1, -1, -1), P(-1, 1, -1), P(1, 1, -1), P(1, -1, -1)]],
    ];
    for (const [n, q] of faces) this.quad(q, n, col);
  }
  private quad(q: V3[], n: V3, col: RGBA): void {
    const b0 = this.pos.length / 3;
    for (const p of q) {
      this.pos.push(p[0], p[1], p[2]);
      this.nrm.push(n[0], n[1], n[2]);
      this.col.push(col[0], col[1], col[2], col[3]);
    }
    const e1 = [q[1][0] - q[0][0], q[1][1] - q[0][1], q[1][2] - q[0][2]];
    const e2 = [q[2][0] - q[0][0], q[2][1] - q[0][1], q[2][2] - q[0][2]];
    const cr = [e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]];
    const s = (cr[0] * n[0] + cr[1] * n[1] + cr[2] * n[2]) * this.w >= 0;
    if (s) this.idx.push(b0, b0 + 1, b0 + 2, b0, b0 + 2, b0 + 3);
    else this.idx.push(b0, b0 + 2, b0 + 1, b0, b0 + 3, b0 + 2);
  }
  /** A bar from p to q (local), `t1` x `t2` in section, its first section axis near `hint`. */
  bar(p: V3, q: V3, t1: number, t2: number, hint: V3, col: RGBA): void {
    const d: V3 = [q[0] - p[0], q[1] - p[1], q[2] - p[2]];
    const len = Math.hypot(d[0], d[1], d[2]);
    if (len < 1e-4) return;
    const a: V3 = [d[0] / len, d[1] / len, d[2] / len];
    // b: the hint made square to a
    const k = hint[0] * a[0] + hint[1] * a[1] + hint[2] * a[2];
    let b: V3 = [hint[0] - a[0] * k, hint[1] - a[1] * k, hint[2] - a[2] * k];
    const bl = Math.hypot(b[0], b[1], b[2]);
    if (bl < 1e-4) b = Math.abs(a[1]) < 0.9 ? [0, 1, 0] : [1, 0, 0];
    else b = [b[0] / bl, b[1] / bl, b[2] / bl];
    this.box([(p[0] + q[0]) / 2, (p[1] + q[1]) / 2, (p[2] + q[2]) / 2], a, b, len, t1, t2, col);
  }
  mesh(name: string, scene: Scene, mat: Material): Mesh {
    const m = new Mesh(name, scene);
    const vd = new VertexData();
    vd.positions = this.pos;
    vd.normals = this.nrm;
    vd.colors = this.col;
    vd.indices = this.idx;
    vd.applyToMesh(m);
    m.material = mat;
    m.isPickable = false;
    m.receiveShadows = true;
    return m;
  }
}

/** A turning part: its pivot (placed and oriented once), the mesh that spins about the pivot's local axis. */
export interface Spinner {
  pivot: TransformNode;
  mesh: Mesh;
  /** Advance by dt seconds. */
  step(dt: number): void;
  /** Its angle now (radians, about the axis its mesh turns about). */
  angle(): number;
  dispose(): void;
}

/** A pivot at `at` whose local x, y, z are the given world axes (z = x cross y, so it is a true rotation). */
function pivotOf(scene: Scene, name: string, at: V3, X: V3, Y: V3): TransformNode {
  const Z: V3 = [X[1] * Y[2] - X[2] * Y[1], X[2] * Y[0] - X[0] * Y[2], X[0] * Y[1] - X[1] * Y[0]];
  const m = Matrix.Identity();
  Matrix.FromXYZAxesToRef(new Vector3(X[0], X[1], X[2]), new Vector3(Y[0], Y[1], Y[2]), new Vector3(Z[0], Z[1], Z[2]), m);
  const p = new TransformNode(name, scene);
  p.rotationQuaternion = Quaternion.FromRotationMatrix(m);
  p.position.set(at[0], at[1], at[2]);
  return p;
}

const SAIL_WOOD: RGBA = [0.43, 0.37, 0.3, 1];
const SAIL_DARK: RGBA = [0.3, 0.26, 0.21, 1];
const CLOTH: RGBA = [0.8, 0.74, 0.62, 1];

export interface SailSpec {
  /** The hub (world). */
  hub: V3;
  yawDeg: number;
  /** Hub to tip, as the server gave it. */
  r: number;
  /** The ground under the hub. */
  groundY: number;
  /** The tower: its centre, radius at `y` (for the sweep to clear it). */
  towerAt: XZ;
  radiusAt: (y: number) => number;
  /** The mill's drive (world/machines/drive.ts); absent = today's steady wind. */
  drive?: DriveSource | null;
  /** Every cloth furled on its whip (becalmed, or a gale): all four sails bare lattice. */
  reefed?: boolean;
}

/** A windmill's four sails, turning slowly. */
export function buildSails(scene: Scene, mat: Material, s: SailSpec): Spinner {
  const t = (s.yawDeg * Math.PI) / 180;
  const EX: V3 = [Math.cos(t), 0, Math.sin(t)];
  const OUT: V3 = [Math.sin(t), 0, -Math.cos(t)];
  // the shaft tilts up toward the wind a few degrees (the sails' foot swings out from the tower)
  const tilt = (8 * Math.PI) / 180;
  // a man walks under the sails: their tips stop a good reach over the ground
  const R = Math.max(3, Math.min(s.r, s.hub[1] - s.groundY - 2.4));
  // how far the sail plane stands out from the hub: clear of the tower's taper at the sweep's foot
  const lowY = s.hub[1] - R * Math.cos(tilt);
  const hubOff = Math.hypot(s.hub[0] - s.towerAt[0], s.hub[2] - s.towerAt[1]);
  const need = s.radiusAt(lowY) + 0.55 - (hubOff + R * Math.sin(tilt));
  const front = Math.max(0.75, need);
  // the pivot: local x = EX, y = up leaning back toward the tower (the poll end of the shaft is the
  // higher, so the sweep's foot swings out from the tower), z = along the shaft into the cap
  const Y: V3 = [-OUT[0] * Math.sin(tilt), Math.cos(tilt), -OUT[2] * Math.sin(tilt)];
  const piv = pivotOf(scene, 'wild:lm:sailsPivot', s.hub, EX, Y);
  const g = new BoxGeo();
  const z0 = -front; // the sail plane (local z, toward the wind)
  // the poll end and the windshaft's stub out of the cap
  g.box([0, 0, z0 * 0.5], [1, 0, 0], [0, 1, 0], 0.55, 0.55, Math.abs(z0) + 0.9, SAIL_DARK);
  g.box([0, 0, z0 - 0.05], [1, 0, 0], [0, 1, 0], 0.8, 0.8, 0.5, SAIL_DARK);
  const Ws = Math.max(1.3, Math.min(2.3, R * 0.27));
  const inner = Math.max(0.9, R * 0.2);
  for (let k = 0; k < 4; k++) {
    const a = (k * Math.PI) / 2 + Math.PI / 4;
    const d: V3 = [Math.cos(a), Math.sin(a), 0];
    const sd: V3 = [-Math.sin(a), Math.cos(a), 0];
    const P = (along: number, side: number, z: number): V3 => [d[0] * along + sd[0] * side, d[1] * along + sd[1] * side, z];
    // the stock (two through the poll make the four arms)
    g.bar(P(0.3, 0, z0 - 0.1), P(R * 0.97, 0, z0 - 0.1), 0.26, 0.22, sd, SAIL_DARK);
    // the whip, clamped on the stock's face
    g.bar(P(inner * 0.6, 0, z0 - 0.3), P(R, 0, z0 - 0.3), 0.18, 0.14, sd, SAIL_WOOD);
    // the hemlaths: the frame's outer rails, narrow leading side and the wide driving side
    const lead = -0.28 * Ws;
    const drive = 0.72 * Ws;
    g.bar(P(inner, lead, z0 - 0.38), P(R, lead, z0 - 0.38), 0.07, 0.06, [0, 0, 1], SAIL_WOOD);
    g.bar(P(inner, drive, z0 - 0.38), P(R, drive, z0 - 0.38), 0.08, 0.07, [0, 0, 1], SAIL_WOOD);
    // the bars, across the whip every ~0.45 m
    const nb = Math.max(6, Math.round((R - inner) / 0.45));
    for (let i = 0; i <= nb; i++) {
      const al = inner + ((R - inner) * i) / nb;
      g.bar(P(al, lead, z0 - 0.36), P(al, drive, z0 - 0.36), 0.05, 0.05, [0, 0, 1], SAIL_WOOD);
    }
    // a pair of opposite sails spread with cloth, the other pair bare (reefed);
    // a mill standing reefed has every cloth furled, rolled along its whip
    if (s.reefed) {
      g.bar(P(inner + 0.2, drive * 0.55, z0 - 0.42), P(R - 0.2, drive * 0.55, z0 - 0.42), 0.13, 0.11, [0, 0, 1], CLOTH);
    } else if (k % 2 === 0) {
      const ca = (inner + R) / 2;
      const cs = (lead + drive) / 2;
      const c = P(ca, cs, z0 - 0.45);
      g.box(c, d, sd, R - inner - 0.15, drive - lead - 0.1, 0.02, CLOTH);
      // the cloth's reefing line along its inner edge
      g.bar(P(inner + 0.05, lead, z0 - 0.47), P(inner + 0.05, drive, z0 - 0.47), 0.05, 0.05, [0, 0, 1], [0.6, 0.55, 0.45, 1]);
    }
  }
  const mesh = g.mesh('wild:lm:sails', scene, mat);
  mesh.parent = piv;
  let ang = Math.abs(s.hub[0] * 7 + s.hub[2] * 3) % 6.28;
  mesh.rotation.z = ang;
  // a slow, steady wind: about two and a half turns a minute (at the mill's drive, when it has one)
  const omega = 0.26;
  const driveSrc = s.drive ?? null;
  return {
    pivot: piv,
    mesh,
    step(dt: number) {
      ang = (ang + omega * (driveSrc ? driveSrc.value() : 1) * Math.min(0.1, dt)) % (Math.PI * 2);
      mesh.rotation.z = ang;
    },
    angle: () => ang,
    dispose() {
      mesh.dispose();
      piv.dispose();
    },
  };
}

const WET: RGBA = [0.25, 0.21, 0.16, 1];
const WET2: RGBA = [0.21, 0.2, 0.14, 1];
const HUB: RGBA = [0.22, 0.19, 0.15, 1];

export interface WheelSpec {
  hub: V3;
  yawDeg: number;
  r: number;
  w: number;
  /** Overshot (fed from a launder at its top) or undershot (in the race). */
  overshot: boolean;
  /** Radians a second (its sign is the way it turns). */
  omega: number;
  /** The mill's drive (world/machines/drive.ts); absent = today's steady turn. */
  drive?: DriveSource | null;
}

/** A waterwheel turning in its plane. */
export function buildWheel(scene: Scene, mat: Material, s: WheelSpec): Spinner {
  const t = (s.yawDeg * Math.PI) / 180;
  const EX: V3 = [Math.cos(t), 0, Math.sin(t)];
  const piv = pivotOf(scene, 'wild:wheelPivot', s.hub, EX, [0, 1, 0]);
  const g = new BoxGeo();
  const R = s.r;
  const hw = s.w / 2;
  const N = 16;
  const radial = (a: number, r: number, x: number): V3 => [x, Math.sin(a) * r, Math.cos(a) * r];
  // the shrouds: a ring of felloes each side, and the inner start ring
  for (const x of [-hw, hw]) {
    for (let i = 0; i < N; i++) {
      const a0 = (i / N) * Math.PI * 2;
      const a1 = ((i + 1) / N) * Math.PI * 2;
      g.bar(radial(a0, R - 0.12, x), radial(a1, R - 0.12, x), 0.24, 0.1, [1, 0, 0], i % 2 ? WET : WET2);
      g.bar(radial(a0, R * 0.62, x), radial(a1, R * 0.62, x), 0.12, 0.08, [1, 0, 0], WET);
    }
    // the arms: eight spokes from the hub to the rim
    for (let i = 0; i < 8; i++) {
      const a = (i / 8) * Math.PI * 2 + (x > 0 ? 0 : 0);
      g.bar(radial(a, 0.32, x * 0.9), radial(a, R - 0.2, x), 0.15, 0.12, [1, 0, 0], WET);
    }
  }
  // the hub on the axle
  g.box([0, 0, 0], [1, 0, 0], [0, 1, 0], s.w + 0.35, 0.72, 0.72, HUB);
  // the floats: boards between the shrouds, standing out radially past the rim
  const NF = Math.max(16, Math.round((Math.PI * 2 * R) / 0.62));
  for (let i = 0; i < NF; i++) {
    const a = ((i + 0.5) / NF) * Math.PI * 2;
    const dir: V3 = [0, Math.sin(a), Math.cos(a)];
    const c = radial(a, R - 0.12, 0);
    g.box(c, [1, 0, 0], dir, s.w - 0.04, 0.5, 0.05, i % 3 ? WET : WET2);
    if (s.overshot) {
      // the buckets' sole: boards closing the inside of each bucket
      const a2 = a + Math.PI / NF;
      const c2 = radial(a2, R - 0.38, 0);
      const tang: V3 = [0, Math.cos(a2), -Math.sin(a2)];
      g.box(c2, [1, 0, 0], tang, s.w - 0.04, (Math.PI * 2 * (R - 0.38)) / NF + 0.02, 0.04, WET);
    }
  }
  const mesh = g.mesh('wild:wheel', scene, mat);
  mesh.parent = piv;
  let ang = 0.3;
  mesh.rotation.x = ang;
  const drive = s.drive ?? null;
  return {
    pivot: piv,
    mesh,
    step(dt: number) {
      ang = (ang + s.omega * (drive ? drive.value() : 1) * Math.min(0.1, dt)) % (Math.PI * 2);
      mesh.rotation.x = ang;
    },
    angle: () => ang,
    dispose() {
      mesh.dispose();
      piv.dispose();
    },
  };
}

/** Where a waterwheel's water is: the nearest river (or the mill race), its level and the way it runs. */
export interface WheelWater {
  level: number;
  /** Metres from the wheel's centre to the water's edge (0 in it). */
  gap: number;
  /** The nearest point on the water's centre line. */
  near: XZ;
  /** Unit flow there (x, z). */
  flow: XZ;
  /** (estates-scene2 review) The water's own width (its level is read at the wheel: no match by level). */
  width: number;
  /** (final review #13) An estate's mill race (its own sluice stands at its intake: none drawn by the wheel). */
  race?: boolean;
}

export function wheelWaterOf(m: WildMass, water: readonly WildWater[]): WheelWater | null {
  let best: WheelWater | null = null;
  let bd = Infinity;
  for (const w of water) {
    if (w.kind !== 'river' || !w.line || w.line.length < 2 || !w.width) continue;
    const d = lineDist(m.x, m.z, w.line);
    if (d >= bd) continue;
    bd = d;
    // the nearest segment: its point and its run
    let sb = Infinity;
    let near: XZ = w.line[0];
    let fl: XZ = [1, 0];
    for (let i = 0; i + 1 < w.line.length; i++) {
      const [ax, az] = w.line[i];
      const [bx, bz] = w.line[i + 1];
      const q = segDist(m.x, m.z, ax, az, bx, bz);
      if (q.d < sb) {
        sb = q.d;
        near = [ax + (bx - ax) * q.t, az + (bz - az) * q.t];
        const l = Math.hypot(bx - ax, bz - az) || 1;
        fl = [(bx - ax) / l, (bz - az) / l];
      }
    }
    if (w.flow && Math.hypot(w.flow[0], w.flow[1]) > 0.1 && fl[0] * w.flow[0] + fl[1] * w.flow[1] < 0) fl = [-fl[0], -fl[1]];
    // (estates-scene2: a falling stream's or a race's own level beside the wheel, not its mean)
    best = { level: waterLevelAt(w, near[0], near[1]), gap: Math.max(0, d - w.width / 2), near, flow: fl, width: w.width, race: w.local === 'race' };
  }
  return best;
}
