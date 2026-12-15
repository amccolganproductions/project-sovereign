import { Quaternion, Vector3 } from '@babylonjs/core';

/**
 * Poses as bone-rotation tables — ONE table for every body.
 *
 * The bake gives every joint Anny's shared reference orientation, so the rest
 * LOCAL rotation of each joint is identical on all bodies and a delta about a
 * joint's own local axes means the same motion on a giant and on a child
 * (CONTRACT.md "Posing"). A pose here is a base table from the bake's
 * poses.json (`rest`, `arms_down`, `seated`) plus deltas in DEGREES about the
 * joint's local X/Y/Z, post-multiplied (node.rotation = base * delta), read off
 * the contract's measured axis table:
 *
 *   spine/neck/head +X  forward bend (head: nod down)
 *   hips            +X  whole figure tips forward (legs go back with it)
 *   upperarm        +X  swings forward+up;  L +Z / R -Z raise sideways
 *   forearm         +X  elbow flexes;       +Y twist
 *   thigh           +X  swings BACK (hip flexion is -X)
 *   shin            +X  knee flexes
 *   foot            +X  toes down
 *   clavicle.L +Z / .R -Z  shrug up
 */

export type Quat4 = [number, number, number, number];
export type Table = Record<string, Quat4>;
type Axis = 'x' | 'y' | 'z';
type Delta = Record<string, Array<[Axis, number]>>;

export type PoseName = 'stand' | 'glide' | 'sit' | 'kneel' | 'bow' | 'gesture' | 'rest' | 'arms_down' | 'seated';

export interface PoseDef {
  base: 'rest' | 'arms_down' | 'seated';
  delta: Delta;
  /** What the figure is stood on: its lowest point, or its seat. */
  contact: 'lowest' | 'seat';
  /** Metres above the contact (the glide's hover). */
  hover: number;
  /** Default leg fade in this pose (0 none .. 1 knee-down gone). */
  fade: number;
}

/** Mirror a left-side delta onto the right: X is the same motion both sides,
 *  Y (twist) and Z (side raise) are mirrored. */
function both(l: string, r: string, d: Array<[Axis, number]>, out: Delta): void {
  out[l] = d;
  out[r] = d.map(([a, v]) => [a, a === 'x' ? v : -v] as [Axis, number]);
}

function withBoth(d: Delta, pairs: Array<[string, Array<[Axis, number]>]>): Delta {
  for (const [j, v] of pairs) both(`${j}.L`, `${j}.R`, v, d);
  return d;
}

export const POSES: Record<PoseName, PoseDef> = {
  rest: { base: 'rest', delta: {}, contact: 'lowest', hover: 0, fade: 0 },
  arms_down: { base: 'arms_down', delta: {}, contact: 'lowest', hover: 0, fade: 0 },
  seated: { base: 'seated', delta: {}, contact: 'seat', hover: 0, fade: 0 },
  // Arms relaxed at the sides: the bake's arms_down brought a little closer
  // in, the elbows soft, the weight a touch back on the heels.
  stand: {
    base: 'arms_down',
    delta: withBoth({ head: [['x', -2]] }, [
      ['upperarm', [['z', -10], ['x', 3]]],
      ['forearm', [['x', 9], ['y', -35]]],
      ['hand', [['x', 4]]],
    ]),
    contact: 'lowest', hover: 0, fade: 0,
  },
  // In motion without a stride: the whole figure tipped a little into the
  // direction of travel, arms eased back, knees soft, toes pointed like a
  // floating figure, the legs dissolving from the knee down.
  glide: {
    base: 'arms_down',
    delta: {
      ...withBoth({
        hips: [['x', 7]],
        spine_lower: [['x', -1]],
        chest: [['x', 1]],
        neck: [['x', -3]],
        head: [['x', -4]],
      }, [
        ['upperarm', [['x', -16], ['z', -3]]],
        ['forearm', [['x', 14]]],
        ['hand', [['x', -6]]],
      ]),
      'thigh.L': [['x', 4]],
      'thigh.R': [['x', -6]],
      'shin.L': [['x', 16]],
      'shin.R': [['x', 9]],
      'foot.L': [['x', 34]],
      'foot.R': [['x', 30]],
    },
    contact: 'lowest', hover: 0.07, fade: 1,
  },
  // On the bench, hands in the lap: the bake's seated legs, the arms brought
  // in so both hands rest on the thighs near the middle.
  sit: {
    base: 'seated',
    delta: withBoth({ spine_lower: [['x', 3]], neck: [['x', 3]], head: [['x', 2]] }, [
      ['upperarm', [['x', -12], ['z', -9]]],
      ['forearm', [['x', 22], ['y', 24]]],
      ['hand', [['x', -8]]],
    ]),
    contact: 'seat', hover: 0, fade: 0,
  },
  // On the right knee before his lord: left foot planted, right shin on the
  // floor, head bowed, the left forearm across the raised knee and the right
  // hand on the heart.
  kneel: {
    base: 'arms_down',
    delta: {
      'thigh.L': [['x', -72]],
      'shin.L': [['x', 74]],
      'foot.L': [['x', -2]],
      'thigh.R': [['x', 14]],
      'shin.R': [['x', 100]],
      'foot.R': [['x', 48]],
      hips: [['x', -3]],
      spine_lower: [['x', 4]],
      chest: [['x', 4]],
      neck: [['x', 10]],
      head: [['x', 18]],
      'upperarm.L': [['x', 34], ['z', -2]],
      'forearm.L': [['x', 18], ['y', -30]],
      'hand.L': [['x', 16]],
      'upperarm.R': [['x', -6], ['z', 18]],
      'forearm.R': [['x', 128], ['y', -30]],
      'hand.R': [['x', -10]],
    },
    contact: 'lowest', hover: 0, fade: 0,
  },
  // A courtly bow from the waist, the right hand to the breast, the left
  // arm swept a little back.
  bow: {
    base: 'arms_down',
    delta: {
      hips: [['x', 4]],
      spine_lower: [['x', 18]],
      spine_mid: [['x', 12]],
      chest: [['x', 8]],
      neck: [['x', 6]],
      head: [['x', 12]],
      'upperarm.R': [['x', -4], ['z', 18]],
      'forearm.R': [['x', 128], ['y', -30]],
      'hand.R': [['x', -10]],
      'upperarm.L': [['x', -42], ['z', 6]],
      'forearm.L': [['x', 10]],
      'thigh.L': [['x', -2]],
      'thigh.R': [['x', 6]],
    },
    contact: 'lowest', hover: 0, fade: 0,
  },
  // Talking: the right forearm raised, open hand turned up; the left hand at
  // the girdle; the head turned a touch toward the listener.
  gesture: {
    base: 'arms_down',
    delta: {
      chest: [['x', -2]],
      head: [['y', 8], ['x', -3]],
      'upperarm.R': [['x', 12], ['z', -16]],
      'forearm.R': [['x', 118], ['y', 40]],
      'hand.R': [['x', -30]],
      'upperarm.L': [['x', 4], ['z', 3]],
      'forearm.L': [['x', 84], ['y', 60]],
      'hand.L': [['x', -10]],
      'thigh.R': [['x', -4]],
    },
    contact: 'lowest', hover: 0, fade: 0,
  },
};

const AXES: Record<Axis, Vector3> = { x: new Vector3(1, 0, 0), y: new Vector3(0, 1, 0), z: new Vector3(0, 0, 1) };
const RAD = Math.PI / 180;

/** Post-multiply deltas (degrees about the joint's own axes) onto q, in place. */
export function turnInPlace(q: Quaternion, d: Array<[Axis, number]> | undefined): void {
  if (!d) return;
  for (const [a, deg] of d) q.multiplyInPlace(Quaternion.RotationAxis(AXES[a], deg * RAD));
}

/** The absolute local rotation of every joint in a pose, plus live deltas
 *  (breathing, the glide's sway) post-multiplied on top. */
export function resolvePose(
  tables: Record<string, Table>,
  name: PoseName,
  extra: Delta | null = null,
): Map<string, Quaternion> {
  const def = POSES[name];
  const rest = tables.rest;
  const base = tables[def.base] ?? {};
  const out = new Map<string, Quaternion>();
  for (const j of Object.keys(rest)) {
    const b = base[j] ?? rest[j];
    let q = new Quaternion(b[0], b[1], b[2], b[3]);
    for (const [a, deg] of def.delta[j] ?? []) q = q.multiply(Quaternion.RotationAxis(AXES[a], deg * RAD));
    for (const [a, deg] of extra?.[j] ?? []) q = q.multiply(Quaternion.RotationAxis(AXES[a], deg * RAD));
    out.set(j, q);
  }
  return out;
}

/**
 * The idle life every pose carries: breath in the chest and a little rise of
 * the shoulders (period ~4.4 s), and for the glide a slow bob (in metres,
 * returned separately), a sway, and the arms drifting.
 */
export function liveDelta(name: PoseName, t: number, phase: number): { delta: Delta; bob: number } {
  const b = Math.sin((t / 4.4) * Math.PI * 2 + phase);
  const delta: Delta = {
    chest: [['x', -1.1 * b]],
    spine_mid: [['x', -0.5 * b]],
    'clavicle.L': [['z', 1.0 * b]],
    'clavicle.R': [['z', -1.0 * b]],
    head: [['x', 0.6 * b]],
  };
  let bob = 0;
  if (name === 'glide') {
    const g = Math.sin((t / 1.6) * Math.PI * 2 + phase);
    const s = Math.sin((t / 3.2) * Math.PI * 2 + phase);
    bob = 0.022 * g;
    delta.hips = [['y', 1.4 * s], ['x', 1.2 * g]];
    delta['upperarm.L'] = [['x', 3 * s]];
    delta['upperarm.R'] = [['x', -3 * s]];
    delta['shin.L'] = [['x', 4 * g]];
    delta['shin.R'] = [['x', -3 * g]];
  }
  return { delta, bob };
}
