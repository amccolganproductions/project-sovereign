import {
  Color3,
  Mesh,
  MeshBuilder,
  Scene,
  StandardMaterial,
  TransformNode,
  Vector3,
  VertexBuffer,
} from '@babylonjs/core';
import { HOUSE_AMBIENT } from './palette';

/**
 * MUSIC YOU CAN SEE (the Living Inn epic). There is no audio, so a performer
 * reads by three things only: the INSTRUMENT held in front of the body at
 * chest height, a looping PLAYING motion, and the room turned toward them —
 * listeners twist on their seats, some sway, some keep time.
 *
 * THE SEAM FOR REAL BODIES. Everything a body does to play or to listen is
 * computed HERE, as data (`BodyMotion`), and nothing here knows what kind of
 * body receives it:
 *
 *   - `armL` / `armR`  where each arm goes — swing (.x, negative is
 *                      forward/up) and spread (.z, positive is out for the
 *                      left, negative out for the right): pose.ts's
 *                      poseArms convention exactly;
 *   - `bend` / `sway`  spine pitch and shoulder yaw, radians (the pose rig's
 *                      gesture channels);
 *   - `mover`          -1..1, the moving part of the instrument (the bow's
 *                      stroke, the stick's fall);
 *   - `twist`          a listener's held shoulder turn toward the music.
 *
 * TODAY'S BODY is the limbless cloak wisp (render/wisps.ts): it pours armL /
 * armR into the cloak-lobe uniforms (uArmL/uArmR — the same two the
 * poses use, so no new vertex stream: the WebGPU law is at most eight vertex
 * buffers per pipeline, and a ninth blacked out every frame once), adds bend
 * / sway / twist to the four-bone rig, and carries the instrument on the
 * torso through `INSTRUMENT_HOLD` (a point and a turn in the torso bone's
 * own frame). THE MANNEQUIN BODY, when it lands, consumes the same
 * BodyMotion — armL / armR onto real shoulder and elbow bones, and the
 * instrument re-parented to its hand bone (`InstrumentProp.root`) instead of
 * the torso hold — and nothing on this side changes. The swap is one call
 * site: wisps.ts `applyActivity`.
 *
 * STIR. Like every idle motion, the playing and the swaying scale with the
 * world's stir (wisps.ts setStir): a stopped world holds its breath, and the
 * player standing still stops the clock. The HELD part (the instrument up,
 * the bow arm out, the listener turned to the corner) never stirs and always
 * reads; only the strumming, bowing, tapping and swaying still with the
 * room. PLAY_STILL_FLOOR is the one knob if the music should keep moving in
 * a stopped world (0 = the house law: it holds its breath with everyone).
 */

export type Instrument = 'lute' | 'fiddle' | 'pipe' | 'tabor';
export const INSTRUMENTS: readonly Instrument[] = ['lute', 'fiddle', 'pipe', 'tabor'];

/** How a listener keeps time: a held turn only, a slow sway, or a clap-sway. */
export type ListenStyle = 'still' | 'sway' | 'clap';

/** See the header: what a body does this frame, for any kind of body. */
export interface BodyMotion {
  armL: Vector3;
  armR: Vector3;
  bend: number;
  sway: number;
  mover: number;
}

/** The share of the playing motion left in a stopped world (see STIR). */
export const PLAY_STILL_FLOOR = 0;

/** The server's word (venue_life.INSTRUMENTS, castle musicians alike) to ours. */
export function instrumentOf(word: string | null | undefined): Instrument | null {
  const w = (word ?? '').toLowerCase();
  if (/lute|gittern|harp|cittern/.test(w)) return 'lute';
  if (/fiddle|vielle|rebec|viol/.test(w)) return 'fiddle';
  if (/pipe|flute|recorder|shawm|whistle/.test(w)) return 'pipe';
  if (/tabor|drum|timbrel|tambour/.test(w)) return 'tabor';
  return w ? 'lute' : null;
}

/**
 * Where the instrument rides, in the TORSO BONE's own frame (origin at the
 * waist, +Y up the spine, +Z the body's front, +X its right): `pos` in
 * fractions of the figure's stature H, `rot` Euler radians (applied Y, X, Z
 * as Babylon does). `mover` is the axis the moving part slides along, in the
 * instrument's own frame, and how far (metres) a full stroke carries it.
 */
export interface InstrumentHold {
  pos: [number, number, number];
  rot: [number, number, number];
  mover?: { axis: [number, number, number]; reach: number };
}

/** Chest-bone-anchored hold on a 3D Person (mirror-corrected +X right, +Y up, +Z forward; m at leg 0.873). */
export interface PersonInstrumentHold {
  pos: [number, number, number];
  rot: [number, number, number];
  clearPad: number;
}

export const PERSON_INSTRUMENT_HOLD: Record<Instrument, PersonInstrumentHold> = {
  lute:   { pos: [0.04, -0.16, 0.19],  rot: [0.15, -0.25, 0.95],    clearPad: 0.06 },
  fiddle: { pos: [-0.14, 0.09, 0.16],  rot: [0.55, 0.25, 1.1],      clearPad: 0.04 },
  pipe:   { pos: [0.0, 0.21, 0.16],    rot: [-0.8, 0, 0],           clearPad: 0.03 },
  tabor:  { pos: [-0.14, -0.24, 0.19], rot: [Math.PI / 2, 0.25, 0], clearPad: 0.06 },
};

export type PlayJointName =
  | 'chest' | 'head' | 'upperarm.L' | 'forearm.L' | 'hand.L' | 'upperarm.R' | 'forearm.R' | 'hand.R';
export type PersonPlayAngles = Record<PlayJointName, [number, number, number]>;

export function createPersonPlayAngles(): PersonPlayAngles {
  return {
    chest: [0, 0, 0], head: [0, 0, 0],
    'upperarm.L': [0, 0, 0], 'forearm.L': [0, 0, 0], 'hand.L': [0, 0, 0],
    'upperarm.R': [0, 0, 0], 'forearm.R': [0, 0, 0], 'hand.R': [0, 0, 0],
  };
}

/** Per-joint local Euler deltas (degrees, CONTRACT.md axes) for 3D Person playing motion, phase-locked with playMotion. */
export function personPlayAngles(
  instrument: Instrument, rt: number, phase: number, stir: number, blend: number, out: PersonPlayAngles,
): void {
  const s = Math.max(stir, PLAY_STILL_FLOOR);
  const set = (j: PlayJointName, x: number, y: number, z: number): void => {
    const t = out[j];
    t[0] = x * blend; t[1] = y * blend; t[2] = z * blend;
  };
  if (instrument === 'lute') {
    const strum = Math.sin(rt * 7.2 + phase), shift = Math.sin(rt * 0.9 + phase * 1.7);
    set('chest', 3 + 2.5 * s * Math.sin(rt * 1.8 + phase), 4 * s * Math.sin(rt * 0.9 + phase), 0);
    set('head', 5 + 2 * s * Math.sin(rt * 1.8 + phase), 0, 0);
    set('upperarm.L', 28 + 3 * s * shift, 0, 10 + 2 * s * shift);
    set('forearm.L', 78 + 4 * s * shift, 20, 0);
    set('hand.L', 8 + 5 * s * Math.sin(rt * 4.2 + phase), 0, 0);
    set('upperarm.R', 18 + 3 * s * strum, 0, 14);
    set('forearm.R', 74 + 10 * s * strum, -25, 0);
    set('hand.R', -6 + 12 * s * strum, 0, 0);
  } else if (instrument === 'fiddle') {
    const bow = Math.sin(rt * 3.4 + phase);
    set('chest', 2.5 + 2 * s * Math.sin(rt * 1.7 + phase), -5 + 3.5 * s * Math.sin(rt * 0.85 + phase), 0);
    set('head', 8, 0, -8);
    set('upperarm.L', 46 + 2 * s * Math.sin(rt * 1.3 + phase), 0, 14);
    set('forearm.L', 96, 25, 0);
    set('hand.L', 10 + 6 * s * Math.sin(rt * 5.5 + phase), 0, 0);
    set('upperarm.R', 32 + 5 * s * bow, 0, -18 - 14 * s * bow);
    set('forearm.R', 64 - 16 * s * bow, -15, 0);
    set('hand.R', 6 * s * bow, 0, 0);
  } else if (instrument === 'pipe') {
    const phrase = Math.sin(rt * 1.25 + phase), flutter = Math.sin(rt * 11 + phase) * Math.sin(rt * 2.3 + phase * 0.7);
    set('chest', -1 + 3 * s * phrase, 3 * s * Math.sin(rt * 0.7 + phase), 0);
    set('head', 4 - 2 * s * phrase, 0, 0);
    set('upperarm.L', 50 + 2 * s * phrase, 0, 6);
    set('forearm.L', 104 + 2 * s * flutter, 20, 0);
    set('hand.L', 10 + 4 * s * flutter, 0, 0);
    set('upperarm.R', 44 + 2 * s * phrase, 0, -6);
    set('forearm.R', 96 - 2 * s * flutter, -20, 0);
    set('hand.R', 8 - 4 * s * flutter, 0, 0);
  } else {
    const beat = (rt * 1.05 + phase / (2 * Math.PI)) % 1;
    const hit = beat < 0.18 ? 1 - beat / 0.18 : (beat - 0.18) / 0.82;
    const lift = s * hit * hit;
    set('chest', 2 + 2.5 * s * (1 - hit), 3.5 * s * Math.sin(rt * 0.6 + phase), 0);
    set('head', 4 + 3 * s * (1 - hit), 0, 0);
    set('upperarm.L', 16, 0, 8);
    set('forearm.L', 62, 15, 0);
    set('hand.L', 0, 0, 0);
    set('upperarm.R', 20 + 12 * lift, 0, 10);
    set('forearm.R', 64 + 24 * lift, -18, 0);
    set('hand.R', -8 + 18 * lift, 0, 0);
  }
}

export const INSTRUMENT_HOLD: Record<Instrument, InstrumentHold> = {
  // Across the body: the bowl at the belly, a touch to the right, the neck
  // rising to the left shoulder. The soundboard faces out.
  lute: { pos: [0.03, 0.03, 0.15], rot: [0.15, -0.25, 0.95] },
  // At the left shoulder, the neck up and out to the left, tipped forward;
  // the bow crosses the strings and strokes along its own length.
  fiddle: { pos: [-0.08, 0.17, 0.12], rot: [0.55, 0.25, 1.1],
            mover: { axis: [1, 0, 0], reach: 0.11 } },
  // At the lips, the pipe falling forward and down to the hands.
  pipe: { pos: [0.0, 0.215, 0.12], rot: [-0.8, 0, 0] },
  // The drum at the left hip, its head facing out; the stick falls on it.
  tabor: { pos: [-0.07, -0.01, 0.15], rot: [Math.PI / 2, 0.25, 0],
           mover: { axis: [0, 1, 0], reach: 0.07 } },
};

/**
 * The playing motion for one instrument. `rt` is the soul's own idle clock
 * (already mood-rated), `phase` de-syncs souls, `stir` the world's breath.
 * Writes into `out` and allocates nothing (called per performer per frame).
 */
export function playMotion(
  instrument: Instrument,
  rt: number,
  phase: number,
  stir: number,
  out: BodyMotion,
): void {
  const s = Math.max(stir, PLAY_STILL_FLOOR);
  const p = phase;
  switch (instrument) {
    case 'lute': {
      // The fretting arm up and forward along the neck, shifting now and
      // then; the strumming arm forward at the bowl, a quick stroke. The
      // body sways to its own tune.
      const strum = Math.sin(rt * 7.2 + p);
      const shift = Math.sin(rt * 0.9 + p * 1.7);
      out.armL.set(-0.58 + 0.04 * s * shift, 0, 0.16 + 0.03 * s * shift);
      out.armR.set(-0.36 + 0.07 * s * strum, 0, -0.02 + 0.03 * s * strum);
      out.bend = 0.05 + 0.03 * s * Math.sin(rt * 1.8 + p);
      out.sway = 0.07 * s * Math.sin(rt * 0.9 + p);
      out.mover = 0;
      break;
    }
    case 'fiddle': {
      // The fingering arm high at the neck; the bow arm out to the right,
      // sawing — swing and spread together, so the cloak's side moves the
      // way a bowing elbow does.
      const bow = Math.sin(rt * 3.4 + p);
      out.armL.set(-0.72 + 0.02 * s * Math.sin(rt * 1.3 + p), 0, 0.2);
      out.armR.set(-0.48 + 0.05 * s * bow, 0, -0.1 - 0.16 * s * bow);
      out.bend = 0.04 + 0.025 * s * Math.sin(rt * 1.7 + p);
      out.sway = -0.1 + 0.06 * s * Math.sin(rt * 0.85 + p);
      out.mover = s * bow;
      break;
    }
    case 'pipe': {
      // Both hands up to the pipe, the fingers' flutter a tremor of the
      // cloth; the body rises and dips with the phrases.
      const phrase = Math.sin(rt * 1.25 + p);
      const flutter = Math.sin(rt * 11 + p) * Math.sin(rt * 2.3 + p * 0.7);
      out.armL.set(-0.8 + 0.02 * s * flutter, 0, 0.04);
      out.armR.set(-0.7 - 0.02 * s * flutter, 0, -0.04);
      out.bend = -0.02 + 0.05 * s * phrase;
      out.sway = 0.05 * s * Math.sin(rt * 0.7 + p);
      out.mover = 0;
      break;
    }
    case 'tabor':
    default: {
      // The drum arm holds it steady; the stick arm rises and falls on the
      // beat — a sharp fall and a slower lift, never a sine.
      const beat = (rt * 1.05 + p / (2 * Math.PI)) % 1;
      const hit = beat < 0.18 ? 1 - beat / 0.18 : (beat - 0.18) / 0.82;
      const lift = s * (hit * hit);
      out.armL.set(-0.32, 0, 0.1);
      out.armR.set(-0.34 - 0.22 * lift, 0, -0.08);
      out.bend = 0.03 + 0.04 * s * (1 - hit);
      out.sway = 0.06 * s * Math.sin(rt * 0.6 + p);
      out.mover = 2 * lift - 1;
      break;
    }
  }
}

/**
 * A listener's motion. The TURN toward the music is not here — it is the
 * caller's (it needs the bodies' places) and it is held, never stirred.
 * Writes arms only for 'clap'; 'still' and 'sway' leave the arms to the
 * body's own pose (zeroed: the caller keeps its own).
 */
export function listenMotion(
  style: ListenStyle,
  rt: number,
  phase: number,
  stir: number,
  out: BodyMotion,
): boolean {
  const s = stir;
  const p = phase;
  out.mover = 0;
  if (style === 'sway') {
    out.bend = 0.02 * s * Math.sin(rt * 2.2 + p);
    out.sway = 0.08 * s * Math.sin(rt * 1.1 + p);
    out.armL.setAll(0);
    out.armR.setAll(0);
    return false;
  }
  if (style === 'clap') {
    // Keeping time: the hands come in together on the beat (spread in, a
    // sharp pulse) with a nod, and the shoulders rock.
    const c = Math.pow(Math.max(0, Math.sin(rt * 5.2 + p)), 6) * s;
    out.armL.set(-0.38 - 0.04 * c, 0, 0.08 - 0.2 * c);
    out.armR.set(-0.38 - 0.04 * c, 0, -0.08 + 0.2 * c);
    out.bend = 0.03 + 0.05 * c;
    out.sway = 0.05 * s * Math.sin(rt * 1.3 + p);
    return true;
  }
  out.bend = 0;
  out.sway = 0;
  out.armL.setAll(0);
  out.armR.setAll(0);
  return false;
}

/** A listener's style, keyed per soul (the same soul keeps time the same way
 *  every evening). About half sway, a quarter clap, the rest just turn. */
export function listenStyleFor(cid: string): ListenStyle {
  let h = 2166136261;
  for (let i = 0; i < cid.length; i++) {
    h ^= cid.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  const u = ((h >>> 0) % 1000) / 1000;
  return u < 0.5 ? 'sway' : u < 0.75 ? 'clap' : 'still';
}

/** An instrument as the body carries it: the root rides the hold, `mover`
 *  is the moving part (the bow, the stick) or null. */
export interface InstrumentProp {
  root: TransformNode;
  mover: TransformNode | null;
  instrument: Instrument;
}

// Colours (hex, the interior props' family).
const WOOD = '#6B4B32';
const WOOD_DARK = '#3E2B1F';
const WOOD_LIGHT = '#B08A5A';
const SOUNDBOARD = '#D2B47E';
const GUT = '#E8DCC0';
const SKIN = '#E2CFA4';
const BONE_WHITE = '#EFE6D0';

const matCache = new WeakMap<Scene, StandardMaterial>();

/** One vertex-coloured material per scene for every instrument — lit as the
 *  interior props are (ambient not emissive, eight lights). */
function instrumentMaterial(scene: Scene): StandardMaterial {
  let m = matCache.get(scene);
  if (m && scene.materials.includes(m)) return m;
  m = new StandardMaterial('mat:instrument', scene);
  m.diffuseColor = Color3.White();
  m.specularColor = new Color3(0.08, 0.07, 0.05);
  m.ambientColor = new Color3(0.07, 0.06, 0.05).scale(1 / HOUSE_AMBIENT);
  m.maxSimultaneousLights = 8;
  matCache.set(scene, m);
  return m;
}

function tint(m: Mesh, hex: string): Mesh {
  const c = Color3.FromHexString(hex);
  const n = m.getTotalVertices();
  const cols = new Float32Array(n * 4);
  for (let i = 0; i < n; i++) {
    cols[i * 4] = c.r;
    cols[i * 4 + 1] = c.g;
    cols[i * 4 + 2] = c.b;
    cols[i * 4 + 3] = 1;
  }
  m.setVerticesData(VertexBuffer.ColorKind, cols);
  return m;
}

type PartFn = (scene: Scene) => Mesh;

function part(
  scene: Scene,
  make: PartFn,
  pos: [number, number, number],
  rot: [number, number, number],
  hex: string,
): Mesh {
  const m = make(scene);
  m.position.set(pos[0], pos[1], pos[2]);
  m.rotation.set(rot[0], rot[1], rot[2]);
  m.bakeCurrentTransformIntoVertices();
  return tint(m, hex);
}

function merge(name: string, scene: Scene, parts: Mesh[]): Mesh {
  const m = Mesh.MergeMeshes(parts, true, true, undefined, false, false)!;
  m.name = name;
  m.material = instrumentMaterial(scene);
  m.isPickable = false;
  m.receiveShadows = false;
  return m;
}

const sphere = (d: number, sx: number, sy: number, sz: number): PartFn => (scene) => {
  const m = MeshBuilder.CreateSphere('p', { diameter: d, segments: 8 }, scene);
  m.scaling.set(sx, sy, sz);
  return m;
};
const box = (w: number, h: number, d: number): PartFn => (scene) =>
  MeshBuilder.CreateBox('p', { width: w, height: h, depth: d }, scene);
const cyl = (d: number, h: number, t = 10): PartFn => (scene) =>
  MeshBuilder.CreateCylinder('p', { diameter: d, height: h, tessellation: t }, scene);
const flare = (top: number, bottom: number, h: number): PartFn => (scene) =>
  MeshBuilder.CreateCylinder('p', { diameterTop: top, diameterBottom: bottom, height: h, tessellation: 10 }, scene);

/**
 * Build one instrument (metres; the body's scale is applied on the root by
 * the carrier). Each is a handful of primitives merged into ONE mesh (two
 * where a part moves): a performer is one or two draws, whatever he plays.
 * Its own frame: the neck or the pipe along +Y, the playing face toward +Z.
 */
export function makeInstrument(scene: Scene, instrument: Instrument, name: string): InstrumentProp {
  const root = new TransformNode(`${name}:root`, scene);
  let mover: TransformNode | null = null;
  const add = (m: Mesh, parent: TransformNode): void => {
    m.parent = parent;
  };
  switch (instrument) {
    case 'lute': {
      add(merge(`${name}:body`, scene, [
        // The bowl (the back, toward the player) and the soundboard.
        part(scene, sphere(1, 0.3, 0.4, 0.17), [0, 0, -0.03], [0, 0, 0], WOOD),
        part(scene, sphere(1, 0.27, 0.36, 0.05), [0, 0, 0.045], [0, 0, 0], SOUNDBOARD),
        // The rose, the bridge, the neck and the bent-back peg box.
        part(scene, cyl(0.07, 0.006, 12), [0, 0.06, 0.072], [Math.PI / 2, 0, 0], WOOD_DARK),
        part(scene, box(0.1, 0.015, 0.012), [0, -0.1, 0.072], [0, 0, 0], WOOD_DARK),
        part(scene, box(0.055, 0.34, 0.03), [0, 0.33, 0.04], [0, 0, 0], WOOD_DARK),
        part(scene, box(0.06, 0.13, 0.03), [0, 0.53, 0.0], [-0.9, 0, 0], WOOD_DARK),
        // Strings, as one pale strip down the neck.
        part(scene, box(0.03, 0.62, 0.004), [0, 0.2, 0.073], [0, 0, 0], GUT),
      ]), root);
      break;
    }
    case 'fiddle': {
      add(merge(`${name}:body`, scene, [
        // A rebec: a pear of a body tapering into the neck.
        part(scene, sphere(1, 0.16, 0.3, 0.09), [0, 0, 0], [0, 0, 0], WOOD_LIGHT),
        part(scene, sphere(1, 0.14, 0.26, 0.03), [0, 0.005, 0.035], [0, 0, 0], SOUNDBOARD),
        part(scene, box(0.04, 0.16, 0.025), [0, 0.2, 0.02], [0, 0, 0], WOOD_DARK),
        part(scene, box(0.05, 0.07, 0.03), [0, 0.3, 0.0], [-0.5, 0, 0], WOOD_DARK),
        part(scene, box(0.02, 0.36, 0.004), [0, 0.08, 0.052], [0, 0, 0], GUT),
      ]), root);
      // The bow: across the strings below the neck, stroking along +X.
      mover = new TransformNode(`${name}:bow`, scene);
      mover.parent = root;
      add(merge(`${name}:bowmesh`, scene, [
        part(scene, cyl(0.012, 0.46, 6), [0, 0, 0], [0, 0, Math.PI / 2], WOOD_DARK),
        part(scene, box(0.44, 0.006, 0.006), [0, -0.025, 0], [0, 0, 0], GUT),
      ]), mover);
      mover.position.set(0, 0.06, 0.07);
      mover.rotation.set(0, 0, 0.18);
      break;
    }
    case 'pipe': {
      add(merge(`${name}:body`, scene, [
        // The pipe hangs DOWN from the lips (-Y), flaring at its foot.
        part(scene, cyl(0.034, 0.44, 8), [0, -0.22, 0], [0, 0, 0], WOOD_LIGHT),
        part(scene, flare(0.036, 0.07, 0.08), [0, -0.47, 0], [0, 0, 0], WOOD),
        part(scene, cyl(0.04, 0.035, 8), [0, -0.01, 0], [0, 0, 0], BONE_WHITE),
        // finger holes, a dark line down the front
        part(scene, box(0.008, 0.2, 0.008), [0, -0.25, 0.016], [0, 0, 0], WOOD_DARK),
      ]), root);
      break;
    }
    case 'tabor':
    default: {
      add(merge(`${name}:body`, scene, [
        // A small two-headed drum on its strap; its axis is +Y here and the
        // hold turns it to face out.
        part(scene, cyl(0.3, 0.14, 16), [0, 0, 0], [0, 0, 0], WOOD),
        part(scene, cyl(0.305, 0.012, 16), [0, 0.072, 0], [0, 0, 0], SKIN),
        part(scene, cyl(0.305, 0.012, 16), [0, -0.072, 0], [0, 0, 0], SKIN),
        part(scene, box(0.012, 0.14, 0.31), [0, 0, 0], [0, 0.6, 0], WOOD_DARK),
      ]), root);
      // The stick, above the head, falling along +Y (toward the skin) on the beat.
      mover = new TransformNode(`${name}:stick`, scene);
      mover.parent = root;
      add(merge(`${name}:stickmesh`, scene, [
        part(scene, cyl(0.022, 0.3, 6), [0.06, 0, 0], [0, 0, Math.PI / 2 - 0.3], WOOD_LIGHT),
        part(scene, sphere(0.05, 1, 1, 1), [-0.08, -0.045, 0], [0, 0, 0], BONE_WHITE),
      ]), mover);
      mover.position.set(0.04, 0.16, 0.02);
      break;
    }
  }
  root.metadata = { instrument };
  return { root, mover, instrument };
}

/** Apply the mover stroke to an instrument's moving part (bow, stick). */
export function strokeInstrument(prop: InstrumentProp, mover: number, rest: Vector3): void {
  const hold = INSTRUMENT_HOLD[prop.instrument];
  if (!prop.mover || !hold.mover) return;
  const k = mover * hold.mover.reach;
  const [ax, ay, az] = hold.mover.axis;
  prop.mover.position.set(rest.x + ax * k, rest.y + ay * k, rest.z + az * k);
}

// ——— A DRAWN BLADE (Epic B: the fight) ———
//
// The robed figure has no hands, so steel is carried as the instrument is:
// a handful of primitives merged into ONE mesh on the instrument's own
// vertex-coloured material (no texture, no new material — the client's VRAM
// budget), placed every frame in the torso's frame at the sword-arm side.

/** How long the steel is: a knife is a hand's span, a sword an arm, a great
 *  sword more. Clubs, axes and spears are drawn as the sword-length haft. */
export type BladeKind = 'knife' | 'sword' | 'great';

const STEEL = '#3d4148';
const STEEL_EDGE = '#6b717a';
const GRIP = '#2a1d14';

/** Where the hilt sits in the torso's frame (fractions of stature H) and how
 *  the blade leans: held low at the right side, point forward and up. */
export const BLADE_HOLD = {
  pos: [0.11, -0.06, 0.14] as [number, number, number],
  rot: [1.05, 0, -0.12] as [number, number, number],
};

/** Build one blade, hilt at the origin, the blade along +Y. */
export function makeBlade(scene: Scene, kind: BladeKind, name: string): TransformNode {
  const root = new TransformNode(`${name}:root`, scene);
  const len = kind === 'knife' ? 0.24 : kind === 'great' ? 1.05 : 0.72;
  const width = kind === 'knife' ? 0.026 : kind === 'great' ? 0.05 : 0.04;
  const grip = kind === 'great' ? 0.22 : kind === 'knife' ? 0.09 : 0.12;
  const parts: Mesh[] = [
    // The grip below the hilt, the blade above it, a paler edge-line down it.
    part(scene, cyl(0.03, grip, 6), [0, -grip / 2, 0], [0, 0, 0], GRIP),
    part(scene, box(width, len, 0.008), [0, len / 2, 0], [0, 0, 0], STEEL),
    part(scene, box(width * 0.25, len * 0.96, 0.01), [0, len / 2, 0], [0, 0, 0], STEEL_EDGE),
  ];
  // A cross-guard on anything longer than a knife.
  if (kind !== 'knife') {
    parts.push(part(scene, box(kind === 'great' ? 0.2 : 0.14, 0.022, 0.028), [0, 0, 0], [0, 0, 0], STEEL));
  }
  const m = merge(`${name}:blade`, scene, parts);
  m.parent = root;
  root.metadata = { blade: kind };
  return root;
}
