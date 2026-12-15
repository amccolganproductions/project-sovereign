import type { Bone, Skeleton, TransformNode } from '@babylonjs/core';
import { Matrix } from '@babylonjs/core';

/**
 * How skinned cloth MOVES (spikes/mannequin/CONTRACT.md, "Cloth helper joints").
 *
 * Cloth is skinned, not simulated. A dressed figure carries up to five
 * garment-only joints after its 21 body joints; hanging cloth is weighted to
 * them instead of to the legs (spikes/mannequin/garments/motion.py):
 *
 *   skirt_thigh.L/.R   the skirt from the hips to the knee line
 *   skirt_shin.L/.R    the skirt below the knee line
 *   cloak              the lower half of a cloak
 *
 * Nothing animates them and no clip names them. Every frame, after the body is
 * posed, this file places them from the body's pose alone — a pure function
 * of the pose, no state, no simulation:
 *
 *   - the upper skirt goes with its thigh's SWING (not its twist), so a seat
 *     is a lap and a stride pushes the skirt;
 *   - the lower skirt HANGS from the knee line as it hung at rest: it never
 *     follows the shin's tilt. The foot pushes its hem along the floor (a
 *     shear: the hem stays level and cannot flip up) once it has used up the
 *     play the hem had round the feet at rest; a knee coming down gathers it
 *     (it shortens), and only a knee near the floor lays it over along the
 *     shin, pressed low;
 *   - a cloak's lower half hangs from where the hips are, turned with them,
 *     never with the legs; a heel or a knee coming back through it pushes its
 *     hem back.
 *
 * All of it is computed in the skeleton's own space (the glTF frame: x left,
 * y up, z forward, the floor at y = 0 under the root), in plain numbers.
 */

type V3 = [number, number, number];
type Q = [number, number, number, number]; // x, y, z, w
type M3 = [number, number, number, number, number, number, number, number, number]; // row-major

/** What the bake measured on this figure's cloth at rest (file extras `cloth`), metres. */
export interface ClothExtras {
  version?: number;
  /** The foot at rest: how far the toe tip and the back of the heel stand from the ankle joint (level). */
  foot?: { toe: number; heel: number };
  /** A long skirt: how far its hem stands off the toes, the heels and the outside of the feet. */
  skirt?: { front: number; back: number; side: number };
  /** A cloak: its hem's depth below the hips joint, and [depth, clearance behind the legs] pairs. */
  cloak?: { hem: number; clear: Array<[number, number]> };
}

/** The rule's own numbers (one set for every figure). */
export const CLOTH = {
  /**
   * How much of a thigh's swing the upper skirt's cross-sections turn with in
   * a stride (the rest is a slide: the rings stay level and a knee-length hem
   * does not tip up over a lifted thigh). Past ~75 degrees — a seat, a lap —
   * the skirt turns with the thigh entirely.
   */
  level: 0.35,
  /** The thigh's swing (radians from how it hung) up to which it is a stride, and from which it is a lap. */
  stride: 0.52,
  lap: 1.31,
  /** How short a gathered lower skirt may get before it starts to lie over (a curtsey gathers, a kneel lies). */
  gather: 0.72,
  /** A lower skirt laid along a lying shin is pressed down to this share of its depth. */
  press: 0.42,
  /** The same for a skirt laid along a lying thigh (a body on the floor). */
  pressThigh: 0.55,
  /**
   * The front of the knee, from the knee joint, in leg lengths: a lifted
   * thigh brings its thick end forward over the knee, and cloth hanging from
   * the knee line is moved forward by as much as that gains.
   */
  knee: 0.085,
};

const sub = (a: V3, b: V3): V3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const dot = (a: V3, b: V3): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const len = (a: V3): number => Math.hypot(a[0], a[1], a[2]);
const norm = (a: V3): V3 => {
  const l = len(a) || 1;
  return [a[0] / l, a[1] / l, a[2] / l];
};
const qmul = (a: Q, b: Q): Q => [
  a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1],
  a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0],
  a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3],
  a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2],
];
const qconj = (a: Q): Q => [-a[0], -a[1], -a[2], a[3]];
const qslerp = (a: Q, b: Q, t: number): Q => {
  let d = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3];
  const s = d < 0 ? -1 : 1;
  d *= s;
  let wa = 1 - t;
  let wb = t;
  if (d < 0.9995) {
    const th = Math.acos(d);
    wa = Math.sin((1 - t) * th) / Math.sin(th);
    wb = Math.sin(t * th) / Math.sin(th);
  }
  const q: Q = [wa * a[0] + s * wb * b[0], wa * a[1] + s * wb * b[1], wa * a[2] + s * wb * b[2], wa * a[3] + s * wb * b[3]];
  const l = Math.hypot(q[0], q[1], q[2], q[3]) || 1;
  return [q[0] / l, q[1] / l, q[2] / l, q[3] / l];
};
const qrot = (q: Q, v: V3): V3 => {
  const u: V3 = [q[0], q[1], q[2]];
  const t = cross(u, v);
  const t2: V3 = [2 * t[0], 2 * t[1], 2 * t[2]];
  const c = cross(u, t2);
  return [v[0] + q[3] * t2[0] + c[0], v[1] + q[3] * t2[1] + c[1], v[2] + q[3] * t2[2] + c[2]];
};
/** The smallest turn taking unit a onto unit b. */
const qbetween = (a: V3, b: V3): Q => {
  const d = dot(a, b);
  if (d < -0.999999) {
    const ax = norm(Math.abs(a[0]) < 0.9 ? cross(a, [1, 0, 0]) : cross(a, [0, 1, 0]));
    return [ax[0], ax[1], ax[2], 0];
  }
  const c = cross(a, b);
  const q: Q = [c[0], c[1], c[2], 1 + d];
  const l = Math.hypot(q[0], q[1], q[2], q[3]) || 1;
  return [q[0] / l, q[1] / l, q[2] / l, q[3] / l];
};
const m3q = (q: Q): M3 => {
  const [x, y, z, w] = q;
  return [
    1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w),
    2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w),
    2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y),
  ];
};
const m3mul = (a: M3, b: M3): M3 => {
  const o = [0, 0, 0, 0, 0, 0, 0, 0, 0] as M3;
  for (let r = 0; r < 3; r++) for (let c = 0; c < 3; c++) o[r * 3 + c] = a[r * 3] * b[c] + a[r * 3 + 1] * b[3 + c] + a[r * 3 + 2] * b[6 + c];
  return o;
};
/** I + k * (u outer v): a squash along u (v = u, k = scale - 1) or a shear (u the push, v what it grows along). */
const m3outer = (u: V3, v: V3, k: number): M3 => [
  1 + k * u[0] * v[0], k * u[0] * v[1], k * u[0] * v[2],
  k * u[1] * v[0], 1 + k * u[1] * v[1], k * u[1] * v[2],
  k * u[2] * v[0], k * u[2] * v[1], 1 + k * u[2] * v[2],
];
const smooth = (e0: number, e1: number, x: number): number => {
  const t = Math.min(1, Math.max(0, (x - e0) / (e1 - e0)));
  return t * t * (3 - 2 * t);
};
const clamp = (x: number, lo: number, hi: number): number => Math.min(hi, Math.max(lo, x));

interface Pose { p: V3; q: Q }

const CHAIN = ['root', 'hips', 'thigh.L', 'shin.L', 'foot.L', 'thigh.R', 'shin.R', 'foot.R'] as const;
const PARENT: Record<string, string | null> = {
  root: null, hips: 'root', 'thigh.L': 'hips', 'shin.L': 'thigh.L', 'foot.L': 'shin.L',
  'thigh.R': 'hips', 'shin.R': 'thigh.R', 'foot.R': 'shin.R',
};
const HELPERS: Array<[string, string]> = [
  ['skirt_thigh.L', 'thigh.L'], ['skirt_shin.L', 'shin.L'], ['skirt_thigh.R', 'thigh.R'], ['skirt_shin.R', 'shin.R'],
  ['cloak', 'hips'],
];
export const CLOTH_JOINTS = HELPERS.map((h) => h[0]);

/**
 * One figure's cloth helper joints. Built once from the bind pose; `update`
 * after the body's joints are posed and before the skeleton is prepared.
 */
export class ClothRig {
  private readonly rest = new Map<string, Pose>();
  private readonly now = new Map<string, Pose>();
  private readonly bones = new Map<string, Bone>();
  private readonly mat = new Matrix();
  /** Set false to leave the helpers where the legs put them (the old motion): an A/B switch. */
  enabled = true;

  /** null when the figure carries no helper joint (a bare body, an older bake). */
  static make(joints: Map<string, TransformNode>, skeleton: Skeleton, extras: ClothExtras | null): ClothRig | null {
    if (!HELPERS.some(([h]) => joints.has(h))) return null;
    for (const j of CHAIN) if (!joints.has(j)) return null;
    return new ClothRig(joints, skeleton, extras ?? {});
  }

  private constructor(
    private readonly joints: Map<string, TransformNode>,
    skeleton: Skeleton,
    private readonly extras: ClothExtras,
  ) {
    this.fk(this.rest);
    for (const [h] of HELPERS) {
      const node = joints.get(h);
      if (!node) continue;
      const bone = skeleton.bones.find((b) => b.getTransformNode() === node);
      if (!bone) continue;
      // The helper is ours to place, with a matrix a TransformNode cannot hold
      // (a shear): the bone is cut loose from its node and given its local
      // matrix directly, relative to the body joint it hangs under.
      bone.linkTransformNode(null);
      this.bones.set(h, bone);
    }
  }

  /** The legs' joints in the skeleton's space, from the nodes' own local transforms. */
  private fk(out: Map<string, Pose>): void {
    for (const j of CHAIN) {
      const n = this.joints.get(j)!;
      const rq = n.rotationQuaternion;
      const q: Q = rq ? [rq.x, rq.y, rq.z, rq.w] : [0, 0, 0, 1];
      const p: V3 = [n.position.x, n.position.y, n.position.z];
      const par = PARENT[j];
      if (!par) {
        out.set(j, { p, q });
        continue;
      }
      const P = out.get(par)!;
      const pr = qrot(P.q, p);
      out.set(j, { p: [P.p[0] + pr[0], P.p[1] + pr[1], P.p[2] + pr[2]], q: qmul(P.q, q) });
    }
  }

  /** The helper's local matrix: (parent now)^-1 . B . (parent at rest), no translation. */
  private put(helper: string, parent: string, B: M3, shift?: V3): void {
    const bone = this.bones.get(helper);
    if (!bone) return;
    const inv = qconj(this.now.get(parent)!.q);
    const L = m3mul(m3q(inv), m3mul(B, m3q(this.rest.get(parent)!.q)));
    const t = shift ? qrot(inv, shift) : [0, 0, 0];
    // Babylon's Matrix is the column-vector matrix stored column by column
    Matrix.FromValuesToRef(L[0], L[3], L[6], 0, L[1], L[4], L[7], 0, L[2], L[5], L[8], 0, t[0], t[1], t[2], 1, this.mat);
    (bone as unknown as { _matrix: Matrix })._matrix = this.mat;
  }

  /**
   * Place the helpers for the pose the body's joints now hold.
   * `floorY`: the floor in the skeleton's space (0 under a figure driven by a
   * clip; -Infinity = no floor known, the cloth hangs free).
   */
  update(floorY: number): void {
    this.fk(this.now);
    if (!this.enabled) {
      // rigid with the joint it hangs under: the motion before the helpers existed
      for (const [h, p] of HELPERS) this.put(h, p, m3q(qmul(this.now.get(p)!.q, qconj(this.rest.get(p)!.q))));
      return;
    }
    const hips = this.now.get('hips')!;
    const hips0 = this.rest.get('hips')!;
    // how the hips have turned since rest, and the heading in it (the turn about the vertical)
    const dH = qmul(hips.q, qconj(hips0.q));
    const yl = Math.hypot(dH[1], dH[3]) || 1;
    const yaw: Q = [0, dH[1] / yl, 0, dH[3] / yl];
    const fwd = qrot(yaw, [0, 0, 1]);
    const left = qrot(yaw, [1, 0, 0]);
    const sk = this.extras.skirt ?? { front: 0.03, back: 0.03, side: 0.02 };
    const ft = this.extras.foot ?? { toe: 0.17, heel: 0.06 };
    /** The toe tip (+1) or the back of the heel (-1) of a foot, where the pose has put it. */
    const footEnd = (s: string, which: number): V3 => {
      const F = this.now.get(`foot.${s}`)!;
      const F0 = this.rest.get(`foot.${s}`)!;
      const o = qrot(qmul(F.q, qconj(F0.q)), [0, -F0.p[1], which > 0 ? ft.toe : -ft.heel]);
      return [F.p[0] + o[0], F.p[1] + o[1], F.p[2] + o[2]];
    };

    for (const [s, sgn] of [['L', 1], ['R', -1]] as Array<[string, number]>) {
      const T = this.now.get(`thigh.${s}`)!;
      const S = this.now.get(`shin.${s}`)!;
      const F = this.now.get(`foot.${s}`)!;
      const T0 = this.rest.get(`thigh.${s}`)!;
      const S0 = this.rest.get(`shin.${s}`)!;
      const F0 = this.rest.get(`foot.${s}`)!;

      // -- the upper skirt: the hips' turn, then the thigh's swing (never its twist)
      const dt0 = norm(sub(S0.p, T0.p));
      const dt = norm(sub(S.p, T.p));
      const Rt = qmul(qbetween(qrot(dH, dt0), dt), dH);
      // its rings turn with the thigh only in part while the thigh strides
      // (they stay level and slide along it), wholly once it is a lap:
      //   Bt = R . (I - d0 d0^T) + dt d0^T   (the axis goes with the thigh, always)
      const swing = Math.acos(clamp(dot(qrot(yaw, dt0), dt), -1, 1));
      const turn = CLOTH.level + (1 - CLOTH.level) * smooth(CLOTH.stride, CLOTH.lap, swing);
      const Rr = m3q(turn >= 1 ? Rt : qslerp(yaw, Rt, turn));
      const Rd: V3 = [
        Rr[0] * dt0[0] + Rr[1] * dt0[1] + Rr[2] * dt0[2],
        Rr[3] * dt0[0] + Rr[4] * dt0[1] + Rr[5] * dt0[2],
        Rr[6] * dt0[0] + Rr[7] * dt0[1] + Rr[8] * dt0[2],
      ];
      let Bt = Rr.slice() as M3;
      // a ring that stays more level than its thigh is cut by the thigh on a
      // slant: it is let out along the lean by what the slant adds (1 / cos)
      const cs = clamp(dot(Rd, dt), 0.5, 1);
      if (cs < 0.9999) {
        const e = norm([dt[0] - cs * Rd[0], dt[1] - cs * Rd[1], dt[2] - cs * Rd[2]]);
        Bt = m3mul(m3outer(e, e, 1 / cs - 1), Bt);
      }
      // (the axis itself goes with the thigh)
      const Bd: V3 = [
        Bt[0] * dt0[0] + Bt[1] * dt0[1] + Bt[2] * dt0[2],
        Bt[3] * dt0[0] + Bt[4] * dt0[1] + Bt[5] * dt0[2],
        Bt[6] * dt0[0] + Bt[7] * dt0[1] + Bt[8] * dt0[2],
      ];
      for (let r = 0; r < 3; r++) for (let c = 0; c < 3; c++) Bt[r * 3 + c] += (dt[r] - Bd[r]) * dt0[c];
      // a thigh lying near the floor (a body on the ground): the skirt lies on it, pressed low
      const lieT = smooth(0.5, 0.95, Math.abs(1 + dt[1])) * smooth(0.45, 0.2, (T.p[1] - floorY) / (len(sub(S0.p, T0.p)) || 1));
      if (lieT > 0.001) {
        const up = norm([-dt[1] * dt[0], 1 - dt[1] * dt[1], -dt[1] * dt[2]]);
        Bt = m3mul(m3outer(up, up, (CLOTH.pressThigh - 1) * lieT), Bt);
      }
      this.put(`skirt_thigh.${s}`, `thigh.${s}`, Bt);

      // -- the lower skirt: hangs from the knee as it hung at rest
      const L = len(sub(F0.p, S0.p)) || 1;
      const ds0 = norm(sub(F0.p, S0.p));
      const ds = norm(sub(F.p, S.p));
      const hang = qrot(yaw, ds0);
      const ankle = F0.p[1]; // the ankle joint's rest height over the floor
      const K = S.p;
      // the room under the knee: 1 = as at rest (and a little to spare: a figure
      // stood on the floor to the millimetre must not gather its hem)
      const room = (K[1] - floorY - ankle) / (L * Math.max(0.2, -hang[1])) + 0.02;
      let scale = clamp(room, CLOTH.gather, 1);
      let dir = hang;
      let tilt = 0;
      if (room < CLOTH.gather) {
        // no room to hang even gathered: lay it over toward the shin, as little as the floor asks
        const full = Math.acos(clamp(dot(hang, ds), -1, 1));
        const axis = norm(cross(hang, ds));
        const at = (a: number): V3 => {
          const h = a / 2;
          const sn = Math.sin(h);
          return qrot([axis[0] * sn, axis[1] * sn, axis[2] * sn, Math.cos(h)], hang);
        };
        const sAt = (a: number): number => CLOTH.gather + (1 - CLOTH.gather) * smooth(0.35, 1.25, a);
        const ok = (a: number): boolean => K[1] + sAt(a) * L * at(a)[1] >= floorY + ankle * (1 - 0.5 * smooth(0.3, 1.2, a));
        let lo = 0;
        let hi = full;
        if (full > 1e-4 && !ok(0)) {
          if (ok(full)) {
            for (let i = 0; i < 14; i++) {
              const mid = (lo + hi) / 2;
              if (ok(mid)) hi = mid;
              else lo = mid;
            }
          }
          tilt = hi;
          dir = at(tilt);
          scale = sAt(tilt);
        }
      }
      const Rs = qmul(qbetween(qrot(Rt, ds0), dir), Rt);
      let Bs = m3mul(m3outer(dir, dir, scale - 1), m3q(Rs));
      const lie = smooth(0.45, 1.3, tilt);
      if (lie > 0.001) {
        const up = norm([-dir[1] * dir[0], 1 - dir[1] * dir[1], -dir[1] * dir[2]]);
        Bs = m3mul(m3outer(up, up, (CLOTH.press - 1) * lie), Bs);
      }
      // the foot pushes the hem along the floor once it has used up its play
      const end: V3 = [K[0] + scale * L * dir[0], K[1] + scale * L * dir[1], K[2] + scale * L * dir[2]];
      // (the ankle, the toe and the heel, each against the room it had at rest;
      // a lifted heel is higher up the skirt, where a push at the hem moves less)
      const drop = Math.max(K[1] - end[1], 0.3 * L);
      const a = sub(F.p, end);
      const ao = (a[0] * left[0] + a[2] * left[2]) * sgn; // outward
      const po = ao - clamp(ao, -0.5, sk.side);
      let pf = 0;
      for (const [c, ahead, behind] of [[F.p, sk.front, sk.back], [footEnd(s, 1), sk.front + ft.toe, 1e9],
        [footEnd(s, -1), 1e9, sk.back + ft.heel]] as Array<[V3, number, number]>) {
        const af = (c[0] - end[0]) * fwd[0] + (c[2] - end[2]) * fwd[2];
        const over = af - clamp(af, -behind, ahead);
        const up = Math.min(1.35, drop / clamp(K[1] - c[1], 0.3 * drop, drop));
        if (Math.abs(over * up) > Math.abs(pf)) pf = over * up;
      }
      const free = 1 - smooth(0.5, 1.0, tilt);
      if (free > 0 && (Math.abs(pf) > 1e-5 || Math.abs(po) > 1e-5)) {
        const push: V3 = [(pf * fwd[0] + po * sgn * left[0]) * free, 0, (pf * fwd[2] + po * sgn * left[2]) * free];
        Bs = m3mul(m3outer(push, [0, -1, 0], 1 / drop), Bs);
      }
      // a lifted thigh's thick end comes forward over the knee: the cloth hanging there gives way
      // (not once the thigh is a lap: then the skirt lies on it, and hangs from the knee itself)
      const lean = Math.min(swing, 0.8);
      const gain = CLOTH.knee * (len(sub(S0.p, T0.p)) + L) * (1 / Math.cos(lean) - 1) * (1 - smooth(0.9, 1.35, swing));
      const flat = Math.hypot(dt[0], dt[2]);
      const shift: V3 | undefined = gain > 1e-5 && flat > 1e-4 ? [(dt[0] / flat) * gain, 0, (dt[2] / flat) * gain] : undefined;
      this.put(`skirt_shin.${s}`, `shin.${s}`, Bs, shift);
    }

    // -- the cloak's lower half: hangs from the hips' place, turned with their heading
    if (this.bones.has('cloak')) {
      const ck = this.extras.cloak ?? { hem: 0.6, clear: [[0.4, 0.15], [0.6, 0.18]] as Array<[number, number]> };
      const clearAt = (d: number): number => {
        const c = ck.clear;
        if (!c.length) return 0.15;
        if (c.length === 1 || d <= c[0][0]) return c[0][1];
        const [a, b] = [c[0], c[c.length - 1]];
        return a[1] + (b[1] - a[1]) * clamp((d - a[0]) / Math.max(1e-6, b[0] - a[0]), 0, 1);
      };
      let slope = 0;
      for (const s of ['L', 'R']) {
        // the knee, and the heel (against where the ankle stood: the clearance is the leg's)
        const F0 = this.rest.get(`foot.${s}`)!.p;
        for (const [q, q0] of [[this.now.get(`shin.${s}`)!.p, this.rest.get(`shin.${s}`)!.p], [footEnd(s, -1), F0]] as Array<[V3, V3]>) {
          const r = sub(q, hips.p);
          const back = -(r[0] * fwd[0] + r[2] * fwd[2]) - -(q0[2] - hips0.p[2]);
          const depth = Math.max(0.12, hips.p[1] - q[1]);
          const reach = 1 - smooth(ck.hem - 0.02, ck.hem + 0.12, depth);
          const need = back - clearAt(depth);
          if (need > 0 && reach > 0) slope = Math.max(slope, (need * reach) / depth);
        }
      }
      let Bc = m3q(yaw);
      if (slope > 1e-5) Bc = m3mul(m3outer([-fwd[0] * slope, 0, -fwd[2] * slope], [0, -1, 0], 1), Bc);
      this.put('cloak', 'hips', Bc);
    }
  }
}
