import type { Mesh, Observer, Scene } from '@babylonjs/core';
import { Matrix, Quaternion, TransformNode, Vector3 } from '@babylonjs/core';
import type { MachinePart, MillMachine } from '../../net/BackendAPI';
import type { OrientedRect } from '../../sim/interiorNav';
import type { MillDrive } from './drive';
import { PartGeo, type RGB, type V3, add, cross, dot, hash3, len, machineMats, mul, norm, perp, sub } from './geo';

/**
 * A MILL'S MACHINERY, INSIDE (the mill slice; plan 2.7) — the gear train the
 * server describes (`payload.machine`, CONTRACT section 2) drawn in the rooms
 * and turning with the wheel or the sails outside.
 *
 * Watermill: the wheel shaft comes in through the stream-side wall from the
 * wheel's hub to the PIT WHEEL (a great wooden face gear, its pegged cogs
 * standing out of its face), which turns the WALLOWER (a lantern pinion of
 * staves between two discs) and with it the UPRIGHT SHAFT; high on the shaft
 * the GREAT SPUR WHEEL drives the STONE NUTS, each on the iron spindle of a
 * pair of stones on the floor above: the RUNNER turning over the BED STONE in
 * its tun on the timber HURST, fed from the HOPPER by the shoe the damsel
 * shakes, the meal going down the MEAL SPOUT to the BIN; the SACK HOIST's
 * chain hangs through its trap at the top of the mill. Windmill: sails ->
 * windshaft -> BRAKE WHEEL -> wallower -> the same train.
 *
 * WHAT TURNS AND HOW FAST. Every turning part's angle is a fixed multiple of
 * the PRIME MOVER's (the wheel or sails as drawn outside, MillDrive.prime), so
 * the train is locked to it and stands still exactly when it does (drive 0).
 * Along the `from` chain: a shaft and what it carries turn as one; a pair of
 * gears turns by their teeth (or radii), the sense chosen where they touch so
 * the teeth move together. Nothing is integrated per part, nothing drifts.
 *
 * THE OUTSIDE IS THE TRUTH FOR THE WHEEL: the renderer may have hung the
 * wheel at a height of its own (the water's level), so the pit wheel and its
 * wallower are slid onto the wheel's real axle line, the shaft runs from the
 * real hub, and the rest of the train takes the same small horizontal shift.
 *
 * Built once per visit, every part one merged vertex-coloured mesh on a pivot
 * (the cogs and staves thin instances under it: position, normal, colour, uv
 * and the four matrix columns — seven buffers, under WebGPU's eight), tracked
 * per storey by the tier so a part hides behind the whole shell, shows only
 * on its storey and below, and goes sunless as the rooms do.
 */

export interface MachineHost {
  scene: Scene;
  levelY(z: number): number;
  /** The storey's pitch (floor to the next floor). */
  storeyH(z: number): number;
  levels: readonly number[];
  /** A stable seed (the building id): the parts' starting angles. */
  seed: string;
}

/** Flour in the air over a pair of stones or at a spout's mouth (render/atmosQuads). */
export interface MillDust {
  x: number;
  y: number;
  z: number;
  r: number;
  level: number;
}

export interface MachineView {
  /** Every mesh with the storey it belongs to (the tier tracks them). */
  pieces: { level: number; mesh: Mesh }[];
  /** Where the walk must not go (interiorNav OrientedRect), per storey. */
  obstacles: { level: number; rect: OrientedRect }[];
  dust: MillDust[];
  /** The turning parts' angles now (radians; the bench reads them). */
  angles(): Record<string, number>;
  dispose(): void;
}

// --- colours (x the grain texture on the wood material) --------------------
const OAK: RGB = [0.8, 0.6, 0.41];
const OAK_DARK: RGB = [0.62, 0.45, 0.3];
const OAK_OLD: RGB = [0.72, 0.57, 0.42];
const COG: RGB = [0.9, 0.75, 0.52]; // hornbeam, the cogs' own wood
const IRON: RGB = [0.19, 0.19, 0.2];
const STONE_RUN: RGB = [0.72, 0.69, 0.63];
const STONE_BED: RGB = [0.6, 0.58, 0.54];
const FLOUR: RGB = [0.94, 0.92, 0.86];
const GRAIN: RGB = [0.78, 0.63, 0.34];
const SACK: RGB = [0.72, 0.62, 0.45];
const DARK: RGB = [0.08, 0.07, 0.06];

/** The prime mover's pace (rad/s at drive 1) when no outside wheel or sails stands to lend its own. */
const OWN_OMEGA: Record<string, number> = { watermill: 0.42, windmill: 0.26 };

const ROTATING = new Set(['wheel_shaft', 'windshaft', 'pit_wheel', 'brake_wheel', 'wallower', 'upright_shaft', 'great_spur', 'stone_nut', 'runner_stone']);
const OUTSIDE = new Set(['waterwheel', 'sails']);
const SHAFTS = new Set(['wheel_shaft', 'windshaft', 'upright_shaft']);

interface Node {
  p: MachinePart;
  /** World centre, axis (unit, world). */
  c: V3;
  a: V3;
  /** Angle = k x prime angle + phase. */
  k: number;
  phase: number;
  turning: boolean;
}

/** World axis of a descriptor axis [plan_x, plan_y, up]. */
function worldAxis(ax: unknown): V3 {
  if (Array.isArray(ax) && ax.length === 3 && ax.every((n) => typeof n === 'number' && Number.isFinite(n))) {
    const v: V3 = [ax[0], ax[2], ax[1]];
    if (len(v) > 1e-3) return norm(v);
  }
  return [0, 1, 0];
}

/** The rotation that takes local +Y to `a` (and a stable local X). */
function frameOf(a: V3): Quaternion {
  const Y = norm(a);
  const X = perp(Y);
  const Z = cross(X, Y);
  const m = Matrix.Identity();
  Matrix.FromXYZAxesToRef(new Vector3(X[0], X[1], X[2]), new Vector3(Y[0], Y[1], Y[2]), new Vector3(Z[0], Z[1], Z[2]), m);
  return Quaternion.FromRotationMatrix(m);
}

/** Where a point moves when its body turns by a hair about axis `a` through `c` (Babylon's own sense). */
function nudge(pt: V3, c: V3, a: V3): V3 {
  const q = Quaternion.RotationAxis(new Vector3(a[0], a[1], a[2]), 1e-3);
  const r = new Vector3(pt[0] - c[0], pt[1] - c[1], pt[2] - c[2]);
  const out = new Vector3();
  r.rotateByQuaternionToRef(q, out);
  return [out.x - r.x, out.y - r.y, out.z - r.z];
}

/** Distance from point p to the line through c along unit a. */
function lineDist(p: V3, c: V3, a: V3): number {
  const v = sub(p, c);
  return len(sub(v, mul(a, dot(v, a))));
}

export function buildMachine(host: MachineHost, machine: MillMachine, drive: MillDrive): MachineView {
  const { scene } = host;
  const mats = machineMats(scene);
  const parts = machine.parts.filter((p) => p && typeof p.id === 'string' && typeof p.part === 'string');
  const byId = new Map<string, Node>();
  const seedN = Math.floor(hash3(host.seed.length, [...host.seed].reduce((h, ch) => (h * 31 + ch.charCodeAt(0)) | 0, 7), 91) * 1e6);
  for (const p of parts) {
    const z = Number.isFinite(p.z_level) ? p.z_level : 0;
    byId.set(p.id, {
      p,
      c: [Number(p.x) || 0, host.levelY(z) + (Number(p.h) || 0), Number(p.y) || 0],
      a: worldAxis(p.axis),
      k: 0,
      phase: 0,
      turning: ROTATING.has(p.part),
    });
  }
  const children = (id: string) => [...byId.values()].filter((n) => n.p.from === id);
  const prime = drive.prime;
  const primeNode = [...byId.values()].find((n) => OUTSIDE.has(n.p.part)) ?? null;
  /** Parts slid UP OR DOWN onto the wheel's axle as drawn (the face gear and its mate). */
  const slidV = new Set<string>();

  // --- THE OUTSIDE IS THE TRUTH FOR THE WHEEL --------------------------------
  // (see the header) The wheel's hub and axle as drawn; the pit wheel (or
  // brake wheel) slid onto that axle line, its mate with it; every other part
  // the same horizontal shift.
  if (prime && primeNode) {
    primeNode.c = [...prime.hub];
    primeNode.a = norm(prime.axis);
    const shaft = children(primeNode.p.id).find((n) => SHAFTS.has(n.p.part)) ?? null;
    const face = shaft ? children(shaft.p.id).find((n) => n.p.part === 'pit_wheel' || n.p.part === 'brake_wheel') ?? null : null;
    if (face) {
      const A = primeNode.a;
      const t = dot(sub(face.c, primeNode.c), A);
      const onLine = add(primeNode.c, mul(A, t));
      const d = sub(onLine, face.c);
      if (len(d) < 3.5) {
        const dh: V3 = [d[0], 0, d[2]];
        for (const n of byId.values()) {
          if (n === primeNode) continue;
          if (n === face || (n.p.from === face.p.id && !SHAFTS.has(n.p.part))) {
            n.c = add(n.c, d);
            if (Math.abs(d[1]) > 0.02) slidV.add(n.p.id);
          } else n.c = add(n.c, dh);
        }
        if (len(d) > 0.05) console.info(`[machine] the train slid ${len(d).toFixed(2)} m onto the wheel's axle as drawn`);
      } else {
        console.warn(`[machine] the wheel outside stands ${len(d).toFixed(1)} m off the pit wheel's axle: the train is left where the plan put it`);
      }
      // the shaft runs from the hub through the pit wheel
      if (shaft) {
        const along = sub(face.c, primeNode.c);
        if (len(along) > 0.3) shaft.a = norm(along);
        shaft.c = mul(add(primeNode.c, face.c), 0.5);
        // ...and the face gear stands square to the shaft it is keyed on: a
        // windmill's windshaft is tilted up into the wind (wild/mill.ts), and
        // a brake wheel left on the plan's level axis stood canted off it.
        // (Its own sense kept: the turn and the side its cogs face read it.)
        const c = dot(shaft.a, face.a);
        if (Math.abs(c) > 0.9) face.a = c >= 0 ? [...shaft.a] : mul(shaft.a, -1);
      }
    }
  }

  // --- what turns, how fast, which way ----------------------------------------
  const seen = new Set<string>();
  const solve = (n: Node, k: number) => {
    if (seen.has(n.p.id)) return;
    seen.add(n.p.id);
    n.k = k;
    // (the whole id: two stone nuts named nut1 and nut2 must not turn in step)
    const idHash = [...n.p.id].reduce((h, ch) => Math.imul(h ^ ch.charCodeAt(0), 16777619), 2166136261);
    n.phase = n === primeNode ? 0 : hash3(seedN, idHash, 3) * Math.PI * 2;
    for (const ch of children(n.p.id)) {
      if (!ch.turning) {
        solve(ch, 0);
        continue;
      }
      if (k === 0) {
        solve(ch, 0);
        continue;
      }
      const parallel = Math.abs(dot(n.a, ch.a)) > 0.95;
      const coaxial = parallel && lineDist(ch.c, n.c, n.a) < 0.35;
      const rigid = coaxial || SHAFTS.has(n.p.part) || SHAFTS.has(ch.p.part) || OUTSIDE.has(n.p.part);
      if (rigid) {
        // one body: the same turn, read about the child's own axis
        solve(ch, k * (dot(n.a, ch.a) >= 0 ? 1 : -1));
        continue;
      }
      // a pair of gears: where they touch, on the driver's pitch circle toward the driven
      const v = sub(ch.c, n.c);
      let vp = sub(v, mul(n.a, dot(v, n.a)));
      if (len(vp) < 1e-3) vp = perp(n.a);
      const P = add(n.c, mul(norm(vp), Math.max(0.05, n.p.r || 0.5)));
      const dA = mul(nudge(P, n.c, n.a), Math.sign(k));
      const dB = nudge(P, ch.c, ch.a);
      const sense = dot(dA, dB) >= 0 ? 1 : -1;
      const tf = n.p.teeth > 0 && ch.p.teeth > 0 ? n.p.teeth / ch.p.teeth : (n.p.r || 1) / (ch.p.r || 1);
      const ratio = Math.max(0.2, Math.min(8, tf));
      solve(ch, sense * Math.abs(k) * ratio);
    }
  };
  if (primeNode) solve(primeNode, 1);
  for (const n of byId.values()) if (!seen.has(n.p.id)) solve(n, 0);
  // Legible, whatever the teeth say: a runner between three and sixteen times the wheel.
  const runners = [...byId.values()].filter((n) => n.p.part === 'runner_stone' && n.k !== 0);
  for (const r of runners) {
    const m = Math.abs(r.k);
    if (m < 3 || m > 16) console.info(`[machine] runner ${r.p.id} turns ${m.toFixed(1)}x the wheel (teeth as served)`);
  }

  // --- the parts ---------------------------------------------------------------
  const pieces: { level: number; mesh: Mesh }[] = [];
  const obstacles: { level: number; rect: OrientedRect }[] = [];
  const dust: MillDust[] = [];
  const nodes: TransformNode[] = [];
  const spinners: { node: Node; mesh: TransformNode }[] = [];
  const shakers: { mesh: TransformNode; node: Node }[] = [];
  const streams: Mesh[] = [];

  /** The storey a world height belongs to. */
  const storeyOf = (y: number): number => {
    let best = host.levels[0] ?? 0;
    for (const z of host.levels) if (host.levelY(z) <= y + 0.02) best = z;
    return best;
  };

  /** A pivot at the part's centre, local +Y on its axis; `spin` a child that turns. */
  const pivotFor = (n: Node, spin: boolean): { pivot: TransformNode; spin: TransformNode } => {
    const pivot = new TransformNode(`machine:${n.p.id}:pivot`, scene);
    pivot.position.set(n.c[0], n.c[1], n.c[2]);
    pivot.rotationQuaternion = frameOf(n.a);
    nodes.push(pivot);
    if (!spin) return { pivot, spin: pivot };
    const s = new TransformNode(`machine:${n.p.id}:spin`, scene);
    s.parent = pivot;
    nodes.push(s);
    spinners.push({ node: n, mesh: s });
    return { pivot, spin: s };
  };

  /** Put a geometry under a node, tracked on `level`. */
  const emit = (g: PartGeo, name: string, parent: TransformNode, level: number, wood = true): Mesh | null => {
    if (g.empty) return null;
    const m = g.mesh(`machine:${name}:z${level}`, scene, wood ? mats.wood : mats.plain);
    m.parent = parent;
    pieces.push({ level, mesh: m });
    return m;
  };

  /** Repeated pieces (cogs, staves): one source, thin instances, under the turning node. */
  const instanced = (g: PartGeo, name: string, parent: TransformNode, level: number, mats4: Matrix[], wood = true): void => {
    if (g.empty || !mats4.length) return;
    const m = g.mesh(`machine:${name}:z${level}`, scene, wood ? mats.wood : mats.plain);
    m.parent = parent;
    const buf = new Float32Array(mats4.length * 16);
    mats4.forEach((mm, i) => mm.copyToArray(buf, i * 16));
    m.thinInstanceSetBuffer('matrix', buf, 16, true);
    pieces.push({ level, mesh: m });
  };

  const rect = (level: number, x: number, z: number, hw: number, hl: number, dirX = 1, dirZ = 0) => {
    obstacles.push({ level, rect: { x, z, hw, hl, yaw: Math.atan2(dirZ, dirX) } });
  };

  const zOf = (n: Node) => (Number.isFinite(n.p.z_level) ? n.p.z_level : 0);

  /**
   * The parts a shaft CARRIES: its children on its own line. A part merely
   * driven off it (an old plan's sack hoist, `from` the upright shaft but
   * standing metres off it) is neither reached nor hooped.
   */
  const onShaft = (n: Node): Node[] => children(n.p.id).filter((ch) => lineDist(ch.c, n.c, n.a) < 0.6);

  /** The axial extent (t along the axis from the centre) a shaft must span. */
  const shaftSpan = (n: Node): [number, number] => {
    const L = Math.max(0, Number(n.p.len) || 0);
    let t0 = -L / 2;
    let t1 = L / 2;
    const reach = (q: Node, pad: number) => {
      const t = dot(sub(q.c, n.c), n.a);
      t0 = Math.min(t0, t - pad);
      t1 = Math.max(t1, t + pad);
    };
    const parent = n.p.from ? byId.get(n.p.from) : undefined;
    if (parent && !OUTSIDE.has(parent.p.part)) reach(parent, 0.3);
    if (parent && OUTSIDE.has(parent.p.part)) reach(parent, 0.1);
    // An upright shaft's head: the plan's length runs to the wallower where
    // the PLAN hung it; slid onto the windshaft as drawn (tilted, so lower),
    // the shaft stood ~0.6 m proud of it. Its head is the wallower's, then,
    // never short of a part it carries.
    let headClamp: number | null = null;
    if (parent && slidV.has(parent.p.id) && Math.abs(n.a[1]) > 0.9) {
      const tp = dot(sub(parent.c, n.c), n.a);
      if (tp * Math.sign(n.a[1]) > 0) headClamp = tp + 0.25 * Math.sign(tp);
    }
    const carried = onShaft(n);
    if (headClamp !== null) {
      if (headClamp > 0) t1 = Math.min(t1, headClamp);
      else t0 = Math.max(t0, headClamp);
    }
    for (const ch of carried) reach(ch, ch.p.part === 'pit_wheel' || ch.p.part === 'brake_wheel' ? 0.45 : 0.3);
    if (Math.abs(n.a[1]) > 0.9) {
      // an upright shaft stands in its footstep on the floor of its storey
      const floor = host.levelY(zOf(n)) - n.c[1];
      t0 = Math.min(t0, floor * Math.sign(n.a[1]));
      t1 = Math.max(t1, floor * Math.sign(n.a[1]));
    }
    return [t0, t1];
  };

  /** Pieces of a vertical run split at the storeys' floors: [t0, t1, level][] (a level run is one piece). */
  const splitByStorey = (n: Node, t0: number, t1: number): [number, number, number][] => {
    if (Math.abs(n.a[1]) < 0.5) return [[t0, t1, zOf(n)]];
    const out: [number, number, number][] = [];
    const yAt = (t: number) => n.c[1] + n.a[1] * t;
    const cuts = host.levels.map((z) => host.levelY(z)).filter((y) => y > Math.min(yAt(t0), yAt(t1)) && y < Math.max(yAt(t0), yAt(t1)));
    const ts = [t0, ...cuts.map((y) => (y - n.c[1]) / n.a[1]), t1].sort((a, b) => a - b);
    for (let i = 0; i + 1 < ts.length; i++) {
      if (ts[i + 1] - ts[i] < 0.01) continue;
      out.push([ts[i], ts[i + 1], storeyOf(yAt((ts[i] + ts[i + 1]) / 2))]);
    }
    return out;
  };

  /** An oak shaft, octagonal, with iron hoops near its ends and at every gear. */
  const buildShaft = (n: Node) => {
    const { spin } = pivotFor(n, true);
    const r = Math.max(0.11, Math.min(0.32, n.p.r || 0.18));
    const [t0, t1] = shaftSpan(n);
    const gears = onShaft(n).map((ch) => dot(sub(ch.c, n.c), n.a));
    const pieces = splitByStorey(n, t0, t1);
    for (const [a, b, level] of pieces) {
      const g = new PartGeo();
      g.prism([0, a, 0], [0, b, 0], r, 8, OAK, { rot: Math.PI / 8 });
      const ironG = new PartGeo();
      const hoops = [t0 + 0.25, t1 - 0.25, ...gears.flatMap((t) => [t - 0.28, t + 0.28])];
      for (const h of hoops) if (h > a + 0.03 && h < b - 0.03) ironG.prism([0, h - 0.035, 0], [0, h + 0.035, 0], r * 1.09, 8, IRON, { rot: Math.PI / 8 });
      emit(g, `${n.p.id}:${level}`, spin, level);
      emit(ironG, `${n.p.id}:iron:${level}`, spin, level, false);
    }
    if (Math.abs(n.a[1]) < 0.5) {
      // a horizontal shaft: the walk keeps off its run (where it is low enough to trip on)
      const yMid = n.c[1] - host.levelY(zOf(n));
      if (yMid < 2.0) {
        const mid = add(n.c, mul(n.a, (t0 + t1) / 2));
        rect(zOf(n), mid[0], mid[2], (t1 - t0) / 2, r + 0.25, n.a[0], n.a[2]);
      }
    } else {
      // an upright shaft is in the way on EVERY storey it stands through, not only at its foot
      const done = new Set<number>();
      for (const [a, b, level] of pieces) {
        if (done.has(level)) continue;
        done.add(level);
        const mid = add(n.c, mul(n.a, (a + b) / 2));
        rect(level, mid[0], mid[2], r + 0.25, r + 0.25);
      }
      if (!done.size) rect(zOf(n), n.c[0], n.c[2], r + 0.25, r + 0.25);
    }
  };

  /** Which side of a gear's face its mate stands (+1 along the axis, or -1). */
  const mateSide = (n: Node): number => {
    const mates = children(n.p.id).filter((ch) => ch.turning && !SHAFTS.has(ch.p.part));
    if (!mates.length) return 1;
    return dot(sub(mates[0].c, n.c), n.a) >= 0 ? 1 : -1;
  };

  /** A rim of felloes (the wheel's ring) at radius R, `T` thick along the axis, `D` deep. */
  const rim = (g: PartGeo, R: number, T: number, D: number, segs: number, y = 0) => {
    for (let i = 0; i < segs; i++) {
      const a0 = (i / segs) * Math.PI * 2;
      const a1 = ((i + 1) / segs) * Math.PI * 2;
      const p: V3 = [Math.cos(a0) * (R - D / 2), y, Math.sin(a0) * (R - D / 2)];
      const q: V3 = [Math.cos(a1) * (R - D / 2), y, Math.sin(a1) * (R - D / 2)];
      // a touch past the joint, so the felloes close
      const d = sub(q, p);
      g.bar(sub(p, mul(d, 0.04)), add(q, mul(d, 0.04)), T, D, [0, 1, 0], i % 2 ? OAK : OAK_OLD);
    }
  };

  /** THE PIT WHEEL (or a windmill's BRAKE WHEEL): a face gear, clasp-armed, pegged cogs out of its face. */
  const buildFaceGear = (n: Node) => {
    const { spin } = pivotFor(n, true);
    const level = zOf(n);
    const R = Math.max(0.6, Math.min(3.2, n.p.r || 1.4));
    const T = 0.2;
    const D = Math.min(0.32, R * 0.18);
    const g = new PartGeo();
    rim(g, R, T, D, 16);
    // clasp arms: two pairs crossing square round the shaft, a little apart along it
    const s = 0.26;
    for (const [dx, y] of [[1, -0.05], [0, 0.05]] as const) {
      for (const off of [-s, s]) {
        const half = Math.sqrt(Math.max(0.1, (R - D * 0.6) ** 2 - off * off));
        const p: V3 = dx ? [-half, y, off] : [off, y, -half];
        const q: V3 = dx ? [half, y, off] : [off, y, half];
        g.bar(p, q, 0.17, 0.2, [0, 1, 0], OAK_DARK);
      }
    }
    // the wedges that key it to its shaft
    for (let i = 0; i < 4; i++) {
      const a = (i / 4) * Math.PI * 2 + Math.PI / 4;
      g.box([Math.cos(a) * 0.2, 0, Math.sin(a) * 0.2], [0, 1, 0], [Math.cos(a), 0, Math.sin(a)], 0.3, 0.06, 0.05, OAK_OLD);
    }
    emit(g, n.p.id, spin, level);
    // the cogs, standing out of the face toward the mate
    const side = mateSide(n);
    const N = n.p.teeth > 0 ? Math.min(160, n.p.teeth) : Math.max(24, Math.round((2 * Math.PI * R) / 0.16));
    const cog = new PartGeo();
    cog.box([0, 0, 0], [0, 1, 0], [1, 0, 0], 0.17, 0.12, 0.085, COG, 0.7);
    const m4: Matrix[] = [];
    for (let i = 0; i < N; i++) {
      const a = (i / N) * Math.PI * 2;
      const rr = R - D * 0.45;
      m4.push(Matrix.Compose(Vector3.One(), Quaternion.RotationAxis(Vector3.Up(), -a), new Vector3(Math.cos(a) * rr, side * (T / 2 + 0.07), Math.sin(a) * rr)));
    }
    instanced(cog, `${n.p.id}:cogs`, spin, level, m4);
    // the walk keeps off its plane (its lower half is down in the wheel pit)
    const across = norm([n.a[2], 0, -n.a[0]]);
    rect(level, n.c[0], n.c[2], R + 0.1, 0.4, across[0], across[2]);
  };

  /** A LANTERN PINION (the wallower, a stone nut): staves between two discs. */
  const buildLantern = (n: Node, height: number) => {
    const { spin } = pivotFor(n, true);
    const level = zOf(n);
    const R = Math.max(0.2, Math.min(1.2, n.p.r || 0.5));
    const g = new PartGeo();
    for (const y of [-height / 2, height / 2]) {
      g.prism([0, y - 0.045, 0], [0, y + 0.045, 0], R + 0.08, 16, OAK_DARK);
    }
    // the boss on its shaft
    g.prism([0, -height / 2 - 0.08, 0], [0, height / 2 + 0.08, 0], Math.min(R * 0.45, 0.26), 8, OAK_OLD);
    emit(g, n.p.id, spin, level);
    const iron = new PartGeo();
    for (const y of [-height / 2, height / 2]) iron.prism([0, y - 0.03, 0], [0, y + 0.03, 0], R + 0.1, 16, IRON);
    emit(iron, `${n.p.id}:hoops`, spin, level, false);
    const N = n.p.teeth > 0 ? Math.min(48, n.p.teeth) : Math.max(8, Math.round((2 * Math.PI * R) / 0.17));
    const stave = new PartGeo();
    stave.prism([0, -height / 2, 0], [0, height / 2, 0], 0.052, 6, COG, { caps: false });
    const m4: Matrix[] = [];
    for (let i = 0; i < N; i++) {
      const a = (i / N) * Math.PI * 2;
      m4.push(Matrix.Translation(Math.cos(a) * R, 0, Math.sin(a) * R));
    }
    instanced(stave, `${n.p.id}:staves`, spin, level, m4);
    return spin;
  };

  /** THE GREAT SPUR WHEEL: armed from its boss, cogs standing out of its rim. */
  const buildSpur = (n: Node) => {
    const { spin } = pivotFor(n, true);
    const level = zOf(n);
    const R = Math.max(0.6, Math.min(2.6, n.p.r || 1.3));
    const T = 0.2;
    const D = Math.min(0.3, R * 0.2);
    const g = new PartGeo();
    rim(g, R, T, D, 16);
    const arms = 8;
    for (let i = 0; i < arms; i++) {
      const a = (i / arms) * Math.PI * 2;
      g.bar([Math.cos(a) * 0.25, 0, Math.sin(a) * 0.25], [Math.cos(a) * (R - D * 0.7), 0, Math.sin(a) * (R - D * 0.7)], 0.16, 0.13, [0, 1, 0], OAK_DARK);
    }
    g.prism([0, -0.16, 0], [0, 0.16, 0], 0.36, 8, OAK_OLD);
    emit(g, n.p.id, spin, level);
    const N = n.p.teeth > 0 ? Math.min(200, n.p.teeth) : Math.max(32, Math.round((2 * Math.PI * R) / 0.15));
    const cog = new PartGeo();
    cog.box([0, 0, 0], [1, 0, 0], [0, 1, 0], 0.16, 0.15, 0.08, COG, 0.7);
    const m4: Matrix[] = [];
    for (let i = 0; i < N; i++) {
      const a = (i / N) * Math.PI * 2;
      m4.push(Matrix.Compose(Vector3.One(), Quaternion.RotationAxis(Vector3.Up(), -a), new Vector3(Math.cos(a) * (R + 0.07), 0, Math.sin(a) * (R + 0.07))));
    }
    instanced(cog, `${n.p.id}:cogs`, spin, level, m4);
    if (n.c[1] - host.levelY(level) - T < 1.9) rect(level, n.c[0], n.c[2], R, R);
  };

  /** A STONE NUT and the iron stone spindle it turns, up through the floor to its runner. */
  const buildNut = (n: Node) => {
    const spin = buildLantern(n, 0.24);
    const runner = children(n.p.id).find((ch) => ch.p.part === 'runner_stone');
    const top = runner ? dot(sub(runner.c, n.c), n.a) + 0.05 : 0.8;
    for (const [a, b, level] of splitByStorey(n, -0.2, top)) {
      const g = new PartGeo();
      g.prism([0, a, 0], [0, b, 0], 0.045, 8, IRON);
      emit(g, `${n.p.id}:spindle:${level}`, spin, level, false);
    }
    // the bridge tree under it, on its post, that carries the spindle's foot
    const level = zOf(n);
    const st = new PartGeo();
    const foot = host.levelY(level) - n.c[1];
    if (foot < -0.5) {
      st.bar([0.0, -0.35, 0], [0.0, foot, 0], 0.14, 0.14, [1, 0, 0], OAK_DARK);
      st.bar([-0.6, -0.3, 0], [0.6, -0.3, 0], 0.16, 0.12, [0, 1, 0], OAK_DARK);
    }
    const { pivot } = pivotFor({ ...n, a: [0, 1, 0] }, false);
    emit(st, `${n.p.id}:bridge`, pivot, level);
  };

  /** A PAIR OF STONES' RUNNER: dressed face up, the eye, the rynd and the damsel; it shows its turning. */
  const buildRunner = (n: Node) => {
    const { spin } = pivotFor(n, true);
    const level = zOf(n);
    const R = Math.max(0.4, Math.min(1.0, n.p.r || 0.65));
    const H = 0.26;
    const g = new PartGeo();
    g.prism([0, -H / 2, 0], [0, H / 2, 0], R, 28, STONE_RUN, { topCol: [0.78, 0.75, 0.69], capShade: 1 });
    // the dressing of its back, the quarters cut and patched unevenly: what the eye catches turning
    for (let i = 0; i < 10; i++) {
      const a = (i / 10) * Math.PI * 2;
      const r0 = R * 0.28;
      const r1 = R * 0.96;
      const skew = 0.32;
      const p: V3 = [Math.cos(a) * r0, H / 2 + 0.004, Math.sin(a) * r0];
      const q: V3 = [Math.cos(a + skew) * r1, H / 2 + 0.004, Math.sin(a + skew) * r1];
      g.bar(p, q, 0.055, 0.006, [0, 1, 0], i % 5 === 0 ? [0.3, 0.28, 0.26] : [0.5, 0.47, 0.43]);
    }
    // a plaster balance patch and a lead weight at the rim: one side unlike the other
    g.box([R * 0.6, H / 2 + 0.006, 0], [1, 0, 0], [0, 1, 0], R * 0.36, 0.012, R * 0.42, [0.97, 0.95, 0.9]);
    g.box([-R * 0.78, H / 2 + 0.012, R * 0.18], [1, 0, 0], [0, 1, 0], 0.16, 0.024, 0.12, [0.22, 0.22, 0.24]);
    emit(g, n.p.id, spin, level, false);
    const iron = new PartGeo();
    // the eye, dark, and the rynd across it, and the hoop round the stone
    iron.prism([0, H / 2 - 0.02, 0], [0, H / 2 + 0.008, 0], R * 0.17, 12, DARK);
    iron.bar([-R * 0.2, H / 2 + 0.03, 0], [R * 0.2, H / 2 + 0.03, 0], 0.05, 0.04, [0, 1, 0], IRON);
    iron.bar([0, H / 2 + 0.03, -R * 0.2], [0, H / 2 + 0.03, R * 0.2], 0.05, 0.04, [0, 1, 0], IRON);
    iron.prism([0, H / 2 - 0.08, 0], [0, H / 2 - 0.02, 0], R + 0.012, 28, IRON, { caps: false });
    // the damsel: an upright iron on the spindle's head that knocks the shoe
    iron.bar([0, H / 2 + 0.03, 0], [0, H / 2 + 0.42, 0], 0.035, 0.035, [1, 0, 0], IRON);
    for (let i = 0; i < 3; i++) {
      const a = (i / 3) * Math.PI * 2;
      iron.bar([0, H / 2 + 0.3, 0], [Math.cos(a) * 0.07, H / 2 + 0.36, Math.sin(a) * 0.07], 0.025, 0.025, [0, 1, 0], IRON);
    }
    emit(iron, `${n.p.id}:iron`, spin, level, false);
    // flour in the air over it while it grinds
    dust.push({ x: n.c[0], y: n.c[1] + 0.25, z: n.c[2], r: R + 0.35, level });
  };

  /** THE BED STONE in its TUN on the HURST, where the runner turns over it. */
  const buildBed = (n: Node) => {
    const level = zOf(n);
    const flat: Node = { ...n, a: [0, 1, 0] };
    const { pivot } = pivotFor(flat, false);
    const R = Math.max(0.45, Math.min(1.05, n.p.r || 0.68));
    const H = 0.26;
    const s = new PartGeo();
    s.prism([0, -H / 2, 0], [0, H / 2, 0], R, 28, STONE_BED);
    emit(s, n.p.id, pivot, level, false);
    const g = new PartGeo();
    // the tun: upright boards round both stones, up to the runner's waist, its rim hooped
    const runner = [...byId.values()].find((q) => q.p.part === 'runner_stone' && Math.hypot(q.c[0] - n.c[0], q.c[2] - n.c[2]) < 0.8);
    const tunTop = runner ? runner.c[1] - n.c[1] : H / 2 + 0.2;
    const staves = 20;
    const tr = R + 0.14;
    for (let i = 0; i < staves; i++) {
      const a = ((i + 0.5) / staves) * Math.PI * 2;
      const c: V3 = [Math.cos(a) * tr, (tunTop - H / 2) / 2 - 0.02, Math.sin(a) * tr];
      const out: V3 = [Math.cos(a), 0, Math.sin(a)];
      const tan: V3 = [-Math.sin(a), 0, Math.cos(a)];
      g.box(c, [0, 1, 0], tan, tunTop + H / 2 + 0.04, (2 * Math.PI * tr) / staves + 0.01, 0.04, i % 3 ? OAK : OAK_OLD);
      void out;
    }
    // the hurst: the frame the stones bed on
    const foot = host.levelY(level) - n.c[1];
    const deckY = -H / 2 - 0.05;
    if (deckY - foot > 0.2) {
      const e = R + 0.3;
      for (const [x, z] of [[-e, -e], [e, -e], [e, e], [-e, e]]) g.bar([x, foot, z], [x, deckY - 0.05, z], 0.2, 0.2, [1, 0, 0], OAK_DARK);
      for (const z of [-e, e]) g.bar([-e - 0.1, deckY - 0.1, z], [e + 0.1, deckY - 0.1, z], 0.22, 0.18, [0, 1, 0], OAK_DARK);
      for (const x of [-e, e]) g.bar([x, deckY - 0.1, -e - 0.1], [x, deckY - 0.1, e + 0.1], 0.2, 0.16, [0, 1, 0], OAK_DARK);
      // braces
      for (const [x, z] of [[-e, -e], [e, e]]) g.bar([x, foot + 0.1, z], [x * 0.2, deckY - 0.12, z], 0.1, 0.1, [0, 1, 0], OAK_OLD);
      // the deck's boards
      const nb = Math.max(5, Math.round((2 * e + 0.3) / 0.24));
      for (let i = 0; i < nb; i++) {
        const x = -e - 0.15 + ((i + 0.5) / nb) * (2 * e + 0.3);
        g.box([x, deckY, 0], [0, 0, 1], [1, 0, 0], 2 * e + 0.3, (2 * e + 0.3) / nb - 0.012, 0.05, i % 2 ? OAK : OAK_OLD);
      }
      // the steps up to it (the miller tends the stones from the deck)
      const st = Math.max(1, Math.round((deckY - foot) / 0.22));
      for (let i = 0; i < st; i++) {
        const y = foot + ((i + 1) / (st + 1)) * (deckY - foot);
        g.box([0, y, e + 0.35 + (st - i) * 0.24], [1, 0, 0], [0, 0, 1], 0.9, 0.24, 0.05, OAK_OLD);
      }
    }
    emit(g, `${n.p.id}:tun`, pivot, level);
    const iron = new PartGeo();
    iron.prism([0, tunTop - 0.06, 0], [0, tunTop - 0.02, 0], tr + 0.03, 20, IRON, { caps: false });
    emit(iron, `${n.p.id}:hoop`, pivot, level, false);
    const e = R + 0.45;
    rect(level, n.c[0], n.c[2], e, e);
  };

  /** THE HOPPER over the runner's eye, on its horse, with the shoe the damsel shakes. */
  const buildHopper = (n: Node) => {
    const level = zOf(n);
    const flat: Node = { ...n, a: [0, 1, 0] };
    const { pivot } = pivotFor(flat, false);
    const top = 0.5;
    const bot = 0.12;
    const H = 0.62;
    const g = new PartGeo();
    for (let k = 0; k < 4; k++) {
      const a = (k / 4) * Math.PI * 2;
      const ox = Math.cos(a);
      const oz = Math.sin(a);
      const tx = -oz;
      const tz = ox;
      const q: V3[] = [
        [ox * bot - tx * bot, -H / 2, oz * bot - tz * bot],
        [ox * bot + tx * bot, -H / 2, oz * bot + tz * bot],
        [ox * top + tx * top, H / 2, oz * top + tz * top],
        [ox * top - tx * top, H / 2, oz * top - tz * top],
      ];
      const nOut = norm(cross(sub(q[1], q[0]), sub(q[3], q[0])));
      const n2: V3 = dot(nOut, [ox, 0, oz]) >= 0 ? nOut : mul(nOut, -1);
      g.quad(q, n2, OAK, [[0, 0], [bot * 2, 0], [top * 2, H], [0, H]]);
      g.quad([q[0], q[3], q[2], q[1]], mul(n2, -1), OAK_OLD, [[0, 0], [0, H], [top * 2, H], [bot * 2, 0]], [0.7, 0.7, 0.7, 0.7]);
      // the rim board
      g.bar(q[3], q[2], 0.06, 0.05, [0, 1, 0], OAK_DARK);
    }
    // the grain in it, heaped a little
    const gy = H / 2 - 0.09;
    const gs = bot + ((top - bot) * (gy + H / 2)) / H - 0.02;
    g.quad([[-gs, gy, -gs], [gs, gy, -gs], [gs, gy, gs], [-gs, gy, gs]], [0, 1, 0], GRAIN, [[0, 0], [1, 0], [1, 1], [0, 1]]);
    g.box([0, gy + 0.03, 0], [1, 0, 0], [0, 1, 0], gs * 1.1, 0.06, gs * 1.1, GRAIN);
    // the horse: four legs down to the tun's rim (or the floor)
    const runner = [...byId.values()].find((q) => q.p.part === 'runner_stone' && Math.hypot(q.c[0] - n.c[0], q.c[2] - n.c[2]) < 1.0);
    const legFoot = runner ? runner.c[1] - n.c[1] - 0.05 : host.levelY(level) - n.c[1];
    const rr = runner ? Math.max(0.4, runner.p.r || 0.65) + 0.14 : 0.7;
    for (const [x, z] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
      const f: V3 = [x * rr * 0.7, legFoot, z * rr * 0.7];
      const t: V3 = [x * (top - 0.04), H / 2 - 0.05, z * (top - 0.04)];
      g.bar(f, t, 0.07, 0.07, [0, 1, 0], OAK_DARK);
    }
    for (const z of [-1, 1]) g.bar([-rr * 0.7, legFoot + 0.12, z * rr * 0.7], [rr * 0.7, legFoot + 0.12, z * rr * 0.7], 0.06, 0.08, [0, 1, 0], OAK_DARK);
    emit(g, n.p.id, pivot, level);
    // the shoe: a trough from the hopper's mouth down toward the eye, shaken by the damsel
    const shoePivot = new TransformNode(`machine:${n.p.id}:shoe`, scene);
    shoePivot.parent = pivot;
    shoePivot.position.set(0.3, -H / 2 - 0.02, 0);
    nodes.push(shoePivot);
    const s = new PartGeo();
    const sl = 0.42;
    const drop = runner ? Math.min(0.3, Math.max(0.08, -legFoot - H / 2 - 0.25)) : 0.15;
    const dir = norm([-sl, -drop, 0]);
    const side = norm(cross(dir, [0, 0, 1]));
    s.box(mul(dir, sl / 2), dir, side, sl, 0.04, 0.2, OAK);
    for (const sz of [-0.1, 0.1]) s.box(add(mul(dir, sl / 2), [0, 0.04, sz]), dir, [0, 1, 0], sl, 0.09, 0.025, OAK_OLD);
    // grain running down it
    s.box(add(mul(dir, sl / 2), mul(side, 0.025)), dir, side, sl * 0.9, 0.012, 0.13, GRAIN);
    emit(s, `${n.p.id}:shoe`, shoePivot, level);
    shakers.push({ mesh: shoePivot, node: runner ?? n });
  };

  /** THE MEAL SPOUT: a boarded chute down into the bin, flour running in it while the stones grind. */
  const buildSpout = (spout: Node) => {
    const nearest = (z: number) =>
      [...byId.values()].filter((q) => q.p.part === 'meal_bin' && zOf(q) === z).sort((a, b) => len(sub(a.c, spout.c)) - len(sub(b.c, spout.c)))[0];
    let level = zOf(spout);
    let n = spout;
    let bin = nearest(level);
    if (!bin) {
      // An older plan hung the spout on the stone floor and its bin on the
      // floor below: drawn there, the chute plunged through the boards and
      // hid with the storey it hung on. It hangs instead from that lower
      // storey's ceiling over its bin, as the server now plans it.
      const below = host.levels.filter((z) => z < level).sort((a, b) => b - a)[0];
      const low = below === undefined ? undefined : nearest(below);
      if (below !== undefined && low) {
        level = below;
        bin = low;
        n = { ...spout, p: { ...spout.p, z_level: below }, c: [spout.c[0], host.levelY(below) + host.storeyH(below) - 0.35, spout.c[2]] };
      }
    }
    const flat: Node = { ...n, a: [0, 1, 0] };
    const { pivot } = pivotFor(flat, false);
    const binTop = bin ? add(sub(bin.c, n.c), [0, 0.45, 0]) : ([0.35, -0.9, 0] as V3);
    const mouth: V3 = bin ? [binTop[0] * 0.75, Math.max(binTop[1] + 0.25, -1.6), binTop[2] * 0.75] : binTop;
    const g = new PartGeo();
    g.bar([0, 0.1, 0], mouth, 0.2, 0.2, [0, 1, 0], OAK);
    g.bar(add(mouth, [0, 0.02, 0]), add(mouth, [0, -0.08, 0]), 0.24, 0.24, [1, 0, 0], OAK_DARK);
    emit(g, n.p.id, pivot, level);
    // the meal falling from its mouth (shown by its height: 0 when the stones stand)
    const stream = new PartGeo();
    const fall = bin ? Math.max(0.2, mouth[1] - (binTop[1] - 0.15)) : 0.5;
    stream.box([0, -fall / 2, 0], [0, 1, 0], [1, 0, 0], fall, 0.07, 0.07, FLOUR);
    const holder = new TransformNode(`machine:${n.p.id}:stream`, scene);
    holder.parent = pivot;
    holder.position.set(mouth[0], mouth[1] - 0.08, mouth[2]);
    nodes.push(holder);
    const sm = emit(stream, `${n.p.id}:stream`, holder, level, false);
    if (sm) streams.push(sm);
    dust.push({ x: n.c[0] + mouth[0], y: n.c[1] + mouth[1] - fall * 0.6, z: n.c[2] + mouth[2], r: 0.35, level });
  };

  /** THE MEAL BIN: a boarded bin with the meal heaped in it and a sack filling beside. */
  const buildBin = (n: Node) => {
    const level = zOf(n);
    const flat: Node = { ...n, a: [0, 1, 0] };
    const { pivot } = pivotFor(flat, false);
    const W = 1.15;
    const D = 0.8;
    const H = 0.78;
    const base = host.levelY(level) - n.c[1];
    const g = new PartGeo();
    for (const [cx, cz, along] of [[0, -D / 2, 1], [0, D / 2, 1], [-W / 2, 0, 0], [W / 2, 0, 0]] as const) {
      const a: V3 = along ? [1, 0, 0] : [0, 0, 1];
      const L = along ? W : D;
      for (let b = 0; b < 3; b++) g.box([cx, base + 0.14 + b * (H / 3), cz], a, [0, 1, 0], L + 0.04, H / 3 - 0.012, 0.045, b % 2 ? OAK : OAK_OLD);
    }
    for (const [x, z] of [[-W / 2, -D / 2], [W / 2, -D / 2], [W / 2, D / 2], [-W / 2, D / 2]]) g.bar([x, base, z], [x, base + H + 0.12, z], 0.08, 0.08, [1, 0, 0], OAK_DARK);
    emit(g, n.p.id, pivot, level);
    const f = new PartGeo();
    // the meal: a soft heap, highest under the spout
    f.box([0, base + H * 0.45, 0], [1, 0, 0], [0, 1, 0], W - 0.06, H * 0.9, D - 0.06, FLOUR);
    f.box([0.1, base + H * 0.92, 0], [1, 0, 0], [0, 1, 0], W * 0.6, 0.12, D * 0.55, FLOUR);
    f.box([0.15, base + H * 1.0, 0.02], [1, 0, 0], [0, 1, 0], W * 0.3, 0.08, D * 0.3, FLOUR);
    // a sack beside it, its neck tied
    f.box([W / 2 + 0.32, base + 0.33, 0.1], [1, 0, 0], [0, 1, 0], 0.46, 0.66, 0.38, SACK);
    f.box([W / 2 + 0.32, base + 0.7, 0.1], [1, 0, 0], [0, 1, 0], 0.16, 0.1, 0.14, SACK);
    emit(f, `${n.p.id}:meal`, pivot, level, false);
    rect(level, n.c[0], n.c[2], W / 2 + 0.6, D / 2 + 0.2);
  };

  /** THE SACK HOIST: a drum and its chain, hanging down through the trap to a sack on the hook. */
  const buildHoist = (n: Node) => {
    const level = zOf(n);
    const flat: Node = { ...n, a: [0, 1, 0] };
    const { pivot } = pivotFor(flat, false);
    const ax = Math.abs(n.a[1]) > 0.9 ? ([1, 0, 0] as V3) : norm([n.a[0], 0, n.a[2]]);
    const L = Math.max(0.6, Math.min(1.6, Number(n.p.len) || 1.0));
    const r = Math.max(0.12, Math.min(0.3, n.p.r || 0.18));
    const g = new PartGeo();
    g.prism(mul(ax, -L / 2), mul(ax, L / 2), r, 10, OAK);
    for (const s of [-1, 1]) {
      // its bearing blocks, hung from the joists
      const at = mul(ax, s * (L / 2 + 0.08));
      g.box(add(at, [0, 0.25, 0]), [0, 1, 0], ax, 0.7, 0.14, 0.16, OAK_DARK);
    }
    emit(g, n.p.id, pivot, level);
    const iron = new PartGeo();
    for (let i = -2; i <= 2; i++) iron.prism(mul(ax, i * 0.1 - 0.03), mul(ax, i * 0.1 + 0.03), r + 0.025, 10, IRON, { caps: false });
    // the chain down to the floor's trap, and a sack on its hook a little over it
    const floor = host.levelY(level) - n.c[1];
    const hookY = floor + 1.15;
    const side = cross(ax, [0, 1, 0]);
    const off = mul(norm(side), r);
    iron.bar(add(off, [0, 0, 0]), add(off, [0, hookY + 0.45, 0]), 0.03, 0.03, ax, IRON);
    // the trap in the floor, its two leaves thrown back
    iron.box(add(off, [0, floor + 0.012, 0]), [1, 0, 0], [0, 1, 0], 0.8, 0.012, 0.8, DARK);
    emit(iron, `${n.p.id}:chain`, pivot, level, false);
    const w = new PartGeo();
    for (const sd of [-1, 1]) {
      w.box(add(off, [sd * 0.62, floor + 0.04, 0]), [1, 0, 0], [0, 1, 0], 0.42, 0.05, 0.8, OAK_OLD);
    }
    emit(w, `${n.p.id}:trap`, pivot, level);
    const sack = new PartGeo();
    sack.box(add(off, [0, hookY + 0.05, 0]), [1, 0, 0], [0, 1, 0], 0.44, 0.72, 0.36, SACK);
    sack.box(add(off, [0, hookY + 0.46, 0]), [1, 0, 0], [0, 1, 0], 0.12, 0.12, 0.1, SACK);
    emit(sack, `${n.p.id}:sack`, pivot, level, false);
    rect(level, n.c[0] + off[0], n.c[2] + off[2], 0.6, 0.6);
  };

  for (const n of byId.values()) {
    try {
      switch (n.p.part) {
        case 'waterwheel':
        case 'sails':
          break; // drawn outside (world/wild/mill.ts)
        case 'wheel_shaft':
        case 'windshaft':
        case 'upright_shaft':
          buildShaft(n);
          break;
        case 'pit_wheel':
        case 'brake_wheel':
          buildFaceGear(n);
          break;
        case 'wallower':
          buildLantern(n, 0.36);
          rect(zOf(n), n.c[0], n.c[2], (n.p.r || 0.5) + 0.2, (n.p.r || 0.5) + 0.2);
          break;
        case 'great_spur':
          buildSpur(n);
          break;
        case 'stone_nut':
          buildNut(n);
          break;
        case 'runner_stone':
          buildRunner(n);
          break;
        case 'bed_stone':
          buildBed(n);
          break;
        case 'hopper':
          buildHopper(n);
          break;
        case 'meal_spout':
          buildSpout(n);
          break;
        case 'meal_bin':
          buildBin(n);
          break;
        case 'sack_hoist':
          buildHoist(n);
          break;
        default:
          console.warn(`[machine] no drawing for a '${n.p.part}' (${n.p.id})`);
      }
    } catch (err) {
      // one part that will not build must not take the mill with it
      console.error(`[machine] the ${n.p.part} ${n.p.id} failed:`, err);
    }
  }

  // --- every frame: the angles off the prime mover --------------------------------
  // (the server's own casing may be 'Watermill': the kind is read whatever its case)
  const kind = String(machine.kind || 'watermill').toLowerCase();
  const ownOmega = prime?.omega ?? OWN_OMEGA[kind] ?? 0.4;
  let ownAngle = 0;
  // The prime's angle UNWRAPPED: the wheel keeps its own angle modulo a turn,
  // and a gear turning 2.5 times as fast would jump at every wrap.
  let lastPrime = prime ? prime.angle() : 0;
  let primeAcc = lastPrime;
  const primeAngle = (): number => (prime ? primeAcc : ownAngle);
  let shake = 0;
  const obs: Observer<Scene> = scene.onBeforeRenderObservable.add(() => {
    const dt = Math.min(0.1, scene.getEngine().getDeltaTime() / 1000);
    const d = drive.value();
    if (!prime) ownAngle += ownOmega * d * dt;
    else {
      const now = prime.angle();
      let step = now - lastPrime;
      if (step > Math.PI) step -= Math.PI * 2;
      else if (step < -Math.PI) step += Math.PI * 2;
      primeAcc += step;
      lastPrime = now;
    }
    const pa = primeAngle();
    for (const s of spinners) s.mesh.rotation.y = (s.node.k * pa + s.node.phase) % (Math.PI * 2);
    // the shoe knocks with every turn of the damsel (three prongs), and stills with the stones
    shake += dt * d * 9;
    for (const s of shakers) s.mesh.rotation.z = Math.sin(shake * 3.1 + s.node.phase) * 0.035 * Math.min(1, d);
    const flow = Math.min(1, d * 1.4);
    for (const m of streams) m.scaling.y = flow > 0.02 ? flow : 0.0001;
  });
  console.info(
    `[machine] ${kind}: ${parts.length} parts, ${spinners.length} turning, ${pieces.length} meshes, ${obstacles.length} keep-outs; drive ${drive.value().toFixed(2)}${prime ? ' (locked to the wheel outside)' : ' (own pace: nothing drawn outside)'}`,
  );

  return {
    pieces,
    obstacles,
    dust,
    angles() {
      const out: Record<string, number> = { prime: primeAngle(), drive: drive.value() };
      for (const s of spinners) out[s.node.p.id] = s.mesh.rotation.y;
      return out;
    },
    dispose() {
      scene.onBeforeRenderObservable.remove(obs);
      for (const p of pieces) p.mesh.dispose();
      for (const t of nodes) t.dispose();
    },
  };
}
