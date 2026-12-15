import { BoundingInfo, Matrix, Quaternion, TransformNode, Vector3 } from '@babylonjs/core';
import type { AssetContainer, Mesh, Scene } from '@babylonjs/core';
import { moodMotion } from '../mood';
import { lyingSide, type PoseKind } from '../pose';
import { CALM, ClipPose, loadClip, loadMood, sampleClip, type ClipFile, type Layer, type Mood } from './clip';
import { Figure, hash, type LodLevel } from './figure';
import { gateMaterial } from './gpuGate';
import type { BodyPalette } from './style';
import {
  CARRY_BABE_CLIP, clipName, emoteTable, holdFor, MOOD_LAYERS, transitionClip,
  type Carriage, type Hold, type HoldFamily, type KneelManner,
} from './catalog';

/**
 * ONE 3D PERSON (people-look P4): a met soul's baked, packed body under its
 * wisp's root, driven from what the wisp already knows — its posture, its
 * walk and pace, its mood, its emotes, a listener's or a glance's turn.
 *
 * The wisp keeps its ghost figure underneath, hidden, so every ghost-era
 * mechanism (the settle, the contact, the instrument and blade holds, the
 * crown) still runs exactly as before; this class only decides what the
 * person's own joints do and where the body stands relative to the root.
 *
 * The clip rules are spikes/mannequin/anim/ANIM.md: the clip IS the carriage,
 * the mood's posture is laid over it first, then the beats in the order they
 * started (placed joints last-writer-wins); every additive one-shot starts and
 * ends at "no change", and every frame is sampled afresh, so nothing can be
 * left bent — an interrupted beat simply fades out.
 */

/** The height step of Person.front (m). */
export const FRONT_BIN = 0.05;

/**
 * THE BODY'S FRONT, read off its own rest-pose mesh (bugs-1130 EMBRACE: an
 * embrace stood every pair at one fixed 0.45 m, anchor to anchor, so a slight
 * pair met with a hand's breadth of air between their chests and their arms
 * reached at each other's fronts instead of round them). Only the trunk is
 * read: vertices within 12 cm of the midline (the rest pose's arms hang
 * wider), and only what stands out on BOTH sides of it, mirrored within
 * 2 cm (a bust, a belly, a chest) - a purse on one hip is no trunk (bench,
 * bugs-1130: two belt purses held a stout pair 0.5 m apart). Forward is the
 * side the feet point to (the soles' mean).
 */
function frontProfile(meshes: Mesh[]): Float32Array {
  const BINS = 48;
  const SIDE = 6;   // 2 cm columns either side of the midline
  const half = new Float32Array(BINS * SIDE * 2).fill(-9);
  const v = new Vector3();
  const pts: number[] = [];
  let toe = 0;
  for (const mesh of meshes) {
    const pos = mesh.getPositionData(false, false);
    if (!pos) continue;
    const m = mesh.computeWorldMatrix(true);
    for (let i = 0; i + 2 < pos.length; i += 3) {
      Vector3.TransformCoordinatesFromFloatsToRef(pos[i], pos[i + 1], pos[i + 2], m, v);
      if (v.y < 0.05) toe += v.z;
      if (Math.abs(v.x) < 0.12) pts.push(v.y, v.z, v.x);
    }
  }
  const s = toe >= 0 ? 1 : -1;
  for (let i = 0; i < pts.length; i += 3) {
    const b = Math.floor(pts[i] / FRONT_BIN);
    if (b < 0 || b >= BINS) continue;
    const k = ((b * SIDE + Math.min(SIDE - 1, Math.floor(Math.abs(pts[i + 2]) / 0.02))) * 2) + (pts[i + 2] < 0 ? 1 : 0);
    half[k] = Math.max(half[k], s * pts[i + 1]);
  }
  const out = new Float32Array(BINS).fill(-1);
  for (let b = 0; b < BINS; b++) {
    for (let c = 0; c < SIDE; c++) {
      const k = (b * SIDE + c) * 2;
      // this column's side against the other side's column and its neighbours
      for (const [mine, other] of [[k, k + 1], [k + 1, k]]) {
        let o = half[other];
        if (c > 0) o = Math.max(o, half[other - 2]);
        if (c < SIDE - 1) o = Math.max(o, half[other + 2]);
        if (half[mine] > -9 && o > -9) out[b] = Math.max(out[b], Math.min(half[mine], o));
      }
    }
  }
  return out;
}

/** What the wisp hands the person every frame. */
export interface PersonFrame {
  /** Real seconds (performance clock); `dt` real delta. */
  t: number;
  dt: number;
  /** The posture wanted (the one held or being eased toward). */
  pose: PoseKind;
  walking: boolean;
  /** m/s along the route while walking. */
  speed: number;
  /** World y of what a seat or a bed puts the body on; null = the floor. */
  surfaceY: number | null;
  /** World y of the floor under the body. */
  floorY: number;
  holdSide: 1 | -1 | 0;
  /** A solo kneel's manner (catalog.KneelManner); null = the plain kneel. */
  manner: KneelManner | null;
  /** Hand in hand walked abreast: Pair_Handhold stays on through the walk. */
  holdWalk?: boolean;
  /** Shoulder turn (radians, yaw sense) from listening and glancing. */
  twist: number;
  /** The kit's idle stir 0..1 (the world holding its breath). */
  stir: number;
  /** A listener's style, or null. */
  listen: 'sway' | 'clap' | 'still' | null;
  /** Head/neck X pitch (degrees: + down, - up) toward a kiss partner. */
  kissPitch?: number;
  /** True when carrying a swaddled babe in arms (layers Carry_Babe_Loop over stand/walk/sit). */
  carryingInfant?: boolean;
}

interface Seg {
  name: string;
  clip: ClipFile;
  local: number;
  loop: boolean;
  /** A one-shot hands over to this hold when it ends. */
  then: string | null;
  family: HoldFamily;
}

interface Beat {
  clip: ClipFile;
  start: number;
  cutAt: number | null;
  placed: boolean;
}

interface Loop {
  clip: ClipFile | null;
  name: string;
  w: number;
  target: number;
  /** A timed interim (a paired emote): its target drops to 0 then. */
  until: number | null;
}

/** Cross-fade between holds (s). */
const FADE = 0.3;
/** A cut beat lets go over this long (s). */
const BEAT_RELEASE = 0.2;
/** Layer weights ease over this long (s). */
const LAYER_EASE = 0.4;
/** A change of mood: the old posture out, the new in, each this long (s). */
const MOOD_EASE = 0.35;
/** The seat clip's seat: 0.42 leg lengths behind the root, 0.59 up (ANIM.md "Speed / The seat"). */
const SEAT_BACK = 0.42;
const SEAT_UP = 0.59;
/** Straddled horseback seat (Ride_Loop): sit-bones fitted to RIDE_UP * leg, hips at z = 0. */
const RIDE_UP = 0.65;
/** Death01's final supine pelvis sits 0.604 leg lengths behind its root (re-centred when snapped/walked-in). */
const DEATH_BACK = 0.604;
const DEATH_CLIP = 'Death01';
/** A body on its side lies 0.25 leg lengths toward that side (ANIM.md round four E). */
const SIDE_SHIFT = 0.25;
/** The crown above the head joint (m). */
const CROWN_UP = 0.17;
/** Walk cadence is matched to the route's pace within these rates (past them the feet slide). */
const WALK_RATE_MIN = 0.6;
const WALK_RATE_MAX = 2.0;

/** The trunk joints a twist is spread over, and each one's share. */
const TWIST: Array<[string, number]> = [['spine_mid', 0.2], ['chest', 0.3], ['neck', 0.25], ['head', 0.25]];
/**
 * The joints' local frames are the glTF file's (right-handed) under the
 * loader's handedness root, which mirrors x: a turn of +a about a vertical
 * joint's own y is a turn of -a in the game's yaw.
 */
const TWIST_SIGN = -1;
const DEG = 180 / Math.PI;

const _m = new Matrix();
const _v = new Vector3();

/** Bounded kiss pitch (deg, +X down / -X up) from mouth/head Y delta and horizontal distance. */
export function computeKissPitchDeg(myHeadY: number, partnerHeadY: number, anchorDistXZ: number): number {
  const deg = Math.atan2(-(partnerHeadY - myHeadY), Math.max(0.35, anchorDistXZ)) * DEG;
  return Math.max(-34, Math.min(24, deg)) || 0;
}

/** The `Mood_<name>` layer a wisp's mood string reads as (render/mood.ts's own aliases), or null for calm. */
export function moodLayerName(m: string | null | undefined): string | null {
  if (!m) return null;
  const mo = moodMotion(m);
  for (const n of MOOD_LAYERS) if (moodMotion(n) === mo) return n;
  return null;
}

export type LodMode = 'auto' | LodLevel;
export function lodModeFromSearch(search?: string): LodMode {
  try {
    const q = new URLSearchParams(search ?? (typeof location !== 'undefined' ? location.search : '')).get('lod');
    return q === '0' ? 0 : q === '1' ? 1 : q === '2' ? 2 : 'auto';
  } catch { return 'auto'; }
}
/** Hysteresis LOD: LOD0 (<14m / return <11.5m), LOD1 (14..26m / return 22m), LOD2 (>26m). */
export function nextLodLevel(cur: LodLevel, distSq: number): LodLevel {
  if (cur === 0) return distSq > 26 * 26 ? 2 : distSq >= 14 * 14 ? 1 : 0;
  if (cur === 1) return distSq > 26 * 26 ? 2 : distSq < 11.5 * 11.5 ? 0 : 1;
  return distSq < 11.5 * 11.5 ? 0 : distSq < 22 * 22 ? 1 : 2;
}

export class Person {
  readonly fig: Figure;
  readonly mesh: Mesh;
  carriage: Carriage;
  private readonly scene: Scene;
  private readonly lodMode: LodMode;
  private lodTick: number;
  private clock = 0;
  private seg: Seg | null = null;
  private readonly base: ClipPose;
  private readonly from: ClipPose;
  private fadeT = 1;
  private fadeArms = 1;
  private armsNow = 1;
  private beats: Beat[] = [];
  private readonly loops = new Map<string, Loop>();
  private readonly layerList: Layer[] = [];
  private moodWant: string | null = null;
  private moodHave: string | null = null;
  private moodLoading: string | null = null;
  private snapNext = true;
  private worldY: number | null = null;
  private readonly off = new Vector3();
  private family: HoldFamily = 'stand';
  private walking = false;
  private sideHold: { until: number; then: string } | null = null;
  /** The oath beat is wanted until this clock (emote 'swear'); 0 = not. */
  private oathUntil = 0;
  /** Re-centres Death01's final supine hips over the root for walked-in / already-lying corpses. */
  private deathBack = 0;
  private readonly headChain: TransformNode[] = [];
  private readonly tweak: Record<string, Array<['x' | 'y' | 'z', number]>> = {};
  /** How far THIS body's trunk reaches forward of its anchor, per FRONT_BIN of
   *  height over the floor (rest pose; -1 = no trunk there). A standing hold
   *  stands two bodies by it (InteriorTier heldGapFor). */
  readonly front: Float32Array;
  /** The posed crown in the wisp root's own frame, after each tick. */
  readonly crownLocal = new Vector3(0, 1.6, 0);
  /** World-space posed head/mouth position after each tick. */
  readonly headWorld = new Vector3();
  /** True once `headWorld` has been populated from `headChain` on a live tick. */
  headWorldValid = false;
  private kissPitch = 0;
  /** The posed infant-carry nest in the wisp root's own frame, after each tick. */
  readonly carryLocal = new Vector3(0, 1.0, 0.22);
  /** Max rest-pose trunk protrusion across the chest/upper-belly bins (m) for carry clearance. */
  private readonly chestFront: number;
  private disposed = false;
  /** Set by the wisp: this body cannot be drawn on this GPU (gpuGate.ts), so it goes back to its ghost. */
  onRefused: ((why: string) => void) | null = null;

  constructor(
    scene: Scene,
    container: AssetContainer,
    readonly cid: string,
    readonly key: string,
    carriage: Carriage,
    parent: TransformNode,
  ) {
    this.scene = scene;
    this.lodMode = lodModeFromSearch();
    this.lodTick = hash(cid) & 7;
    this.carriage = carriage;
    this.fig = new Figure(scene, { cid, glb: key }, container, 'D', {}, `person:${cid}:${key}`, undefined, handPalette);
    // Measured before the figure is hung under its root: the node is still at the origin.
    this.front = frontProfile(this.fig.parts.map((p) => p.mesh));
    const chestRestY = this.fig.joints.get('chest')?.getAbsolutePosition().y ?? this.fig.hipY * 1.38;
    let cf = 0.12;
    const bLo = Math.max(0, Math.floor((chestRestY - 0.25) / FRONT_BIN));
    const bHi = Math.min(this.front.length - 1, Math.ceil((chestRestY + 0.05) / FRONT_BIN));
    for (let b = bLo; b <= bHi; b++) if (this.front[b] > cf) cf = this.front[b];
    this.chestFront = cf;
    this.fig.node.parent = parent;
    this.fig.clipBreath = 1;
    this.mesh = this.fig.parts[0].mesh;
    // A skinned mesh is culled by its REST box: a body lying, kneeling or set
    // forward on a seat leaves it. A metre of slack all round keeps it drawn.
    const bb = this.mesh.getBoundingInfo();
    this.mesh.setBoundingInfo(new BoundingInfo(
      bb.minimum.subtract(new Vector3(1, 1, 1)), bb.maximum.add(new Vector3(1, 1, 1))));
    this.fig.syncLodBounds();
    if (this.lodMode !== 'auto') this.fig.setLod(this.lodMode);
    this.base = new ClipPose(21);
    this.from = new ClipPose(21);
    // the head and everything above it, root first: forced each frame so the crown is this frame's
    const head = this.fig.joints.get('head');
    for (let n: TransformNode | null = head ?? null; n && n !== this.fig.node; n = n.parent as TransformNode | null) {
      this.headChain.unshift(n);
    }
    for (const [j] of TWIST) this.tweak[j] = j === 'neck' || j === 'head' ? [['y', 0], ['x', 0]] : [['y', 0]];
    this.fig.tweak = this.tweak;
    // WebGPU: never draw with an effect the device has not accepted (one bad
    // pipeline in the main pass blacks out the whole frame: the 11-14 blocker)
    for (const part of this.fig.parts) {
      const mat = part.mesh.material;
      if (mat) gateMaterial(mat, (why) => { if (!this.disposed) this.onRefused?.(why); });
    }
    made = this;
  }

  /** The leg length the clips are scaled by (m). */
  get leg(): number {
    return this.fig.leg;
  }

  /** True once the body holds a clip (until then it is kept burnt away: no bind pose is ever shown). */
  get ready(): boolean {
    return this.seg !== null;
  }

  /** Jump straight into the held clip and the place it holds, no ease (an appearance, an upgrade). */
  snap(): void {
    this.snapNext = true;
  }

  setMood(m: string | null | undefined): void {
    this.moodWant = moodLayerName(m);
  }

  setDissolve(d: number, edge: number): void {
    const p = this.fig.parts[0].plug;
    p.dis[0] = d;
    p.dis[2] = edge;
  }

  setShadow(s: number): void {
    this.fig.parts[0].plug.dis[1] = s;
  }

  /** A clip by name, if it has loaded (the first ask starts its load). */
  private clip(name: string): ClipFile | null {
    const c = clipCache.get(name);
    if (c) return c;
    if (!clipWanted.has(name)) {
      clipWanted.add(name);
      loadClip(name).then((f) => clipCache.set(name, f)).catch((e) => {
        console.warn('[people] clip', name, e);
      });
    }
    return null;
  }

  /** Begin a segment, cross-fading from whatever the body holds now. */
  private start(name: string, clip: ClipFile, then: string | null, family: HoldFamily, fade = FADE): void {
    if (this.seg && fade > 0) {
      for (let j = 0; j < this.base.rot.length; j++) this.from.rot[j].copyFrom(this.base.rot[j]);
      this.from.pelvis.copyFrom(this.base.pelvis);
      this.fadeArms = this.armsNow;
      this.fadeT = 0;
      this.fadeDur = fade;
    } else {
      this.fadeT = 1;
    }
    this.seg = { name, clip, local: 0, loop: clip.loop && then === null, then, family };
  }

  private fadeDur = FADE;

  /**
   * An emote id, through the game's emote table: a face plays nothing; a
   * beat is laid over whatever the body holds; a whole-body clip plays from
   * standing (seated, kneeling, abed or walking its `held` stand-in, an
   * additive, plays instead); a paired emote plays its interim layer a while.
   * A change of posture (sit, kneel, rise) is the tier's to make, not a clip's.
   * A body already in a paired hold (its Pair_* layer on) plays the table's
   * `held.pair` stand-in first, whatever the emote's kind (bed-council BH: a
   * peck inside an embrace, a soul struck while held by someone else).
   * `partner`: this body is the one reached (the reciprocal half of a paired
   * emote): it plays the table's `interim_partner` where one is given.
   */
  emote(id: string, partner = false): void {
    if (this.moodWant === 'dead' || this.moodHave === 'dead') return;
    // THE OATH BEAT (the swearing of fealty): the raised hand, played once the
    // body is down on one knee in homage (tick), within a few seconds.
    if (id === 'swear') {
      this.oathUntil = this.clock + 6;
      return;
    }
    const tab = emoteTable();
    const e = tab?.[id];
    if (!e || this.disposed) return;
    const c = this.carriage;
    if (e.kind === 'face') return;
    if (e.kind === 'beat') {
      if (e.clip) this.beat(clipName(e.clip, c));
      return;
    }
    // the hold the body is in, for the table's `held` stand-ins: a paired hold first
    const fam = this.family === 'seat' ? 'seat' : this.family === 'kneel' ? 'kneel' : this.family === 'rest' ? 'lie' : null;
    let inPair = false;
    for (const L of this.loops.values()) if (L.name.startsWith('Pair_') && L.target > 0 && L.until === null) inPair = true;
    if (inPair && e.held && 'pair' in e.held) {
      const alt = e.held.pair ?? null;
      if (alt && alt.startsWith('Add_')) this.beat(clipName(alt, c));
      return;
    }
    if (e.kind === 'paired_later') {
      // a pose already holding a pair layer says it all (unless the table gave a `pair` stand-in, above)
      if (inPair) return;
      // seated, kneeling or abed: the table's stand-in where it names one (a peck abed: the upright
      // kiss's lean laid over a lying body bent it the wrong way); a missing key keeps the interim
      if (fam && e.held && fam in e.held) {
        const alt = e.held[fam] ?? null;
        if (alt && alt.startsWith('Add_')) this.beat(clipName(alt, c));
        return;
      }
      const interim = (partner ? e.interim_partner : null) ?? e.interim;
      if (!interim) return;
      const name = clipName(interim, c);
      const L = this.loops.get(name) ?? { clip: null, name, w: 0, target: 1, until: null };
      L.target = 1;
      L.until = this.clock + 2.6;
      this.loops.set(name, L);
      return;
    }
    // whole body
    if (id === 'rise' || id === 'stand' || id === 'sit' || id === 'kneel') return;
    const held = fam;
    if (!held && !this.walking && e.clip) {
      const name = clipName(e.clip, c);
      this.whenLoaded(name, (clip) => {
        // still standing still, and still a body: the whole-body clip from the idle and back to it
        if (this.walking || this.disposed) return;
        const hold = this.seg ? (this.seg.then ?? this.seg.name) : null;
        if (hold && this.seg?.family === 'stand') this.start(name, clip, hold, 'stand', 0.25);
      });
      return;
    }
    // seated, kneeling, abed or on the move: the table's stand-in, when it is a layer
    const alt = e.held?.[held ?? 'seat'] ?? null;
    if (alt && alt.startsWith('Add_')) this.beat(clipName(alt, c));
  }

  /**
   * Run `fn` with a clip: now if it has loaded, else when it does, if that is
   * soon enough still to belong to the moment (the first emote of a kind
   * fetches its file).
   */
  private whenLoaded(name: string, fn: (c: ClipFile) => void): void {
    const now = this.clip(name);
    if (now) return fn(now);
    const asked = this.clock;
    loadClip(name).then((c) => {
      clipCache.set(name, c);
      if (!this.disposed && this.clock - asked < 1.5) fn(c);
    }).catch(() => undefined);
  }

  /** Lay an additive one-shot over the body from now. */
  private beat(name: string): void {
    this.whenLoaded(name, (clip) => this.layBeat(clip));
  }

  private layBeat(clip: ClipFile): void {
    if (!clip.additive || this.disposed) return;
    const placed = clip.arms === 'placed';
    for (const b of this.beats) {
      // the same beat again, or a second placed beat fighting for the arms: the older lets go
      if (b.cutAt === null && (b.clip === clip || (placed && b.placed))) b.cutAt = this.clock;
    }
    this.beats.push({ clip, start: this.clock, cutAt: null, placed });
    if (this.beats.length > 6) this.beats.shift();
  }

  /** One frame. The wisp's root is already placed and turned for this frame. */
  tick(f: PersonFrame, root: TransformNode): void {
    if (this.disposed) return;
    const dt = f.dt;
    this.clock += dt;
    this.walking = f.walking;
    const c = this.carriage;
    const leg = this.fig.leg;

    const isDead = this.moodWant === 'dead' || this.moodHave === 'dead';

    // -- which hold, and how to get there ------------------------------------
    let hold: Hold;
    if (isDead) {
      this.sideHold = null;
      this.oathUntil = 0;
      this.beats.length = 0;
      hold = { clip: DEATH_CLIP, family: 'rest', layer: null };
      if (this.seg?.name !== DEATH_CLIP) {
        const dc = this.clip(DEATH_CLIP);
        if (dc) {
          // Live fall plays Death01 once from 0 -> duration; walked-in or already-lying
          // corpses hold the final supine frame immediately without replaying the fall.
          const alreadyDown = !this.seg || this.snapNext || this.seg.family === 'rest';
          this.deathBack = alreadyDown ? DEATH_BACK : 0;
          const fade = !this.seg || this.snapNext ? 0 : (this.seg.family === 'rest' ? FADE : 0.18);
          this.start(DEATH_CLIP, dc, null, 'rest', fade);
          if (alreadyDown) this.seg!.local = dc.duration;
        } else if (!this.seg) {
          const rest = this.clip('Rest_Loop');
          if (rest) this.start('Rest_Loop', rest, null, 'rest', 0);
        }
      }
    } else {
      this.deathBack = 0;
      hold = holdFor(f.pose, f.walking, c, f.surfaceY, f.floorY, f.holdSide, f.manner, f.holdWalk);
      // between the two sides of a bed, by way of the back (a direct blend throws an arm up)
      if (this.sideHold && this.clock < this.sideHold.until && hold.family === 'rest') {
        hold = { ...hold, clip: 'Rest_Loop' };
      } else {
        this.sideHold = null;
      }
      const heading = this.seg ? (this.seg.then ?? this.seg.name) : null;
      if (heading !== hold.clip) {
        const want = this.clip(hold.clip);
        if (want) {
          if (!this.seg || this.snapNext) {
            this.start(hold.clip, want, null, hold.family, 0);
          } else {
            const prevFam = this.seg.family;
            const sideSwap = prevFam === 'rest' && hold.family === 'rest'
              && /^Rest_Side_/.test(heading ?? '') && /^Rest_Side_/.test(hold.clip) && heading !== hold.clip;
            if (sideSwap) {
              this.sideHold = { until: this.clock + 0.8, then: hold.clip };
              const back = this.clip('Rest_Loop');
              if (back) this.start('Rest_Loop', back, null, 'rest');
            } else {
              const tn = transitionClip(prevFam === 'walk' ? 'stand' : prevFam, hold.family, c, heading, hold.clip);
              const tc = !f.walking && tn ? this.clip(tn) : null;
              if (tc) this.start(tn!, tc, hold.clip, hold.family);
              else this.start(hold.clip, want, null, hold.family);
            }
          }
        }
      }
    }
    if (!this.seg) {
      // nothing loaded yet: hold the bind pose still (the wisp waits for the preload before showing us)
      return;
    }
    this.family = this.seg.family;
    // THE OATH BEAT: once down on the knee in homage, the hand raised and laid
    // back on the heart (Kneel_Oath_Swear), then the hold again.
    if (this.oathUntil > 0) {
      if (this.clock > this.oathUntil) this.oathUntil = 0;
      else if (this.seg.name === 'Kneel_Oath_Hold_Loop' && hold.clip === 'Kneel_Oath_Hold_Loop') {
        const sw = this.clip('Kneel_Oath_Swear');
        if (sw) {
          this.start('Kneel_Oath_Swear', sw, 'Kneel_Oath_Hold_Loop', 'kneel');
          this.oathUntil = 0;
        }
      }
    }

    // -- the pair / listener / infant-carry loops ----------------------------
    const wantLoops = new Set<string>();
    if (!isDead) {
      // holdFor gives a walk a layer only for hand in hand walked abreast.
      if (hold.layer) wantLoops.add(hold.layer);
      if (f.carryingInfant && hold.family !== 'rest' && !hold.layer) {
        wantLoops.add(CARRY_BABE_CLIP);
      } else if (f.listen === 'sway') {
        wantLoops.add('Listen_Sway');
      } else if (f.listen === 'clap') {
        wantLoops.add('Listen_Clap');
      }
    }
    for (const name of wantLoops) {
      if (!this.loops.has(name)) this.loops.set(name, { clip: null, name, w: 0, target: 1, until: null });
    }
    for (const L of this.loops.values()) {
      if (isDead) L.until = null;
      // a timed interim (a paired emote) holds until its time; the pose's own layer for as long as the pose
      if (L.until !== null && this.clock >= L.until) L.until = null;
      // ...and gives way to a hold's own pair layer (the hold's verb is played as the hold
      // begins, before its layer is on: an upright Pair_Kiss ran 2.6 s over a lying kiss)
      if (L.until !== null && hold.layer?.startsWith('Pair_') && L.name.startsWith('Pair_') && L.name !== hold.layer) L.until = null;
      L.target = L.until !== null || wantLoops.has(L.name) ? 1 : 0;
      L.clip ??= this.clip(L.name);
      const step = dt / LAYER_EASE;
      L.w += Math.sign(L.target - L.w) * Math.min(Math.abs(L.target - L.w), step);
      if (L.w <= 0 && L.target <= 0) this.loops.delete(L.name);
    }

    // -- the mood --------------------------------------------------------------
    const fig = this.fig;
    const snapDeadMood = isDead && (this.snapNext || this.deathBack > 0);
    if (this.moodWant !== this.moodHave) {
      fig.moodWeight = snapDeadMood ? 0 : Math.max(0, fig.moodWeight - dt / MOOD_EASE);
      if (fig.moodWeight <= 0 || !fig.mood?.posture) {
        const m = this.moodWant ? moodCache.get(this.moodWant) : CALM;
        if (m) {
          fig.mood = m;
          this.moodHave = this.moodWant;
          fig.moodWeight = snapDeadMood ? 1 : 0;
        } else if (this.moodWant && this.moodLoading !== this.moodWant) {
          const name = this.moodWant;
          this.moodLoading = name;
          loadMood(name).then((mm) => moodCache.set(name, mm)).catch(() => moodCache.set(name, CALM));
        }
      }
    } else {
      fig.moodWeight = snapDeadMood ? 1 : Math.min(1, fig.moodWeight + dt / MOOD_EASE);
    }
    const mood = fig.mood;
    const mw = fig.moodWeight;
    // Honour Mood_dead completely (rate = 0); keep the 0.2 floor for living moods.
    const rawMoodRate = 1 + ((mood?.rate ?? 1) - 1) * mw;
    const moodRate = isDead ? 0 : Math.max(0.2, rawMoodRate);

    // -- advance the clip ----------------------------------------------------
    const seg = this.seg;
    let rate = 1;
    if (seg.family === 'walk' && seg.loop) {
      // the cadence follows the route's pace (the clip's own speed on this body's leg)
      const tv = seg.clip.travel?.[1] ?? 0;
      const per = seg.clip.frames / seg.clip.fps;
      const own = tv > 0 ? (tv * leg) / per : 0.8;
      rate = Math.min(WALK_RATE_MAX, Math.max(WALK_RATE_MIN, f.speed / Math.max(0.1, own)));
    } else if (seg.loop) {
      rate = moodRate * (0.3 + 0.7 * f.stir);
    }
    seg.local += dt * rate;
    if (!seg.loop && seg.local >= seg.clip.duration) {
      const next = seg.then ? this.clip(seg.then) : null;
      if (next && seg.then) this.start(seg.then, next, null, seg.family);
      else seg.local = seg.clip.duration;
    }
    const cur = this.seg!;
    sampleClip(cur.clip, cur.local, cur.loop, this.base);
    const arms = cur.clip.carriage?.arms_free ?? cur.clip.arms_free ?? 1;
    if (this.fadeT < 1) {
      this.fadeT = Math.min(1, this.fadeT + dt / this.fadeDur);
      const x = this.fadeT;
      const w = x * x * (3 - 2 * x);
      for (let j = 0; j < this.base.rot.length; j++) {
        Quaternion.SlerpToRef(this.from.rot[j], this.base.rot[j], w, this.base.rot[j]);
      }
      Vector3.LerpToRef(this.from.pelvis, this.base.pelvis, w, this.base.pelvis);
      this.armsNow = this.fadeArms + (arms - this.fadeArms) * w;
    } else {
      this.armsNow = arms;
    }

    // -- the layers: loops (pairs, listeners), then the beats as they started --
    const L = this.layerList;
    L.length = 0;
    for (const lp of this.loops.values()) {
      if (lp.clip && lp.w > 0.001) L.push({ clip: lp.clip, start: 0, weight: lp.w * lp.w * (3 - 2 * lp.w) });
    }
    this.beats = this.beats.filter((b) => {
      const el = this.clock - b.start;
      if (el > b.clip.duration) return false;
      if (b.cutAt !== null && this.clock - b.cutAt >= BEAT_RELEASE) return false;
      return true;
    });
    for (const b of this.beats) {
      const w = b.cutAt === null ? 1 : Math.max(0, 1 - (this.clock - b.cutAt) / BEAT_RELEASE);
      L.push({ clip: b.clip, start: b.start, weight: w });
    }
    fig.layers = L;

    // -- the twist (a listener's, a glance's), spread up the trunk ------------
    const tw = isDead ? 0 : f.twist * TWIST_SIGN * DEG;
    for (const [j, share] of TWIST) this.tweak[j][0][1] = tw * share;
    const pitchTarget = isDead ? 0 : (f.kissPitch ?? 0);
    this.kissPitch = this.snapNext || isDead
      ? pitchTarget
      : this.kissPitch + (pitchTarget - this.kissPitch) * Math.min(1, dt / 0.12);
    if (pitchTarget === 0 && Math.abs(this.kissPitch) < 0.05) this.kissPitch = 0;
    this.tweak.neck[1][1] = this.kissPitch * 0.4;
    this.tweak.head[1][1] = this.kissPitch * 0.6;
    fig.clipBreath = isDead ? 0 : 0.4 + 0.6 * f.stir;

    // a copy of the base for the next cross-fade (drive consumes the pose)
    const pose = scratchPose;
    for (let j = 0; j < this.base.rot.length; j++) pose.rot[j].copyFrom(this.base.rot[j]);
    pose.pelvis.copyFrom(this.base.pelvis);
    fig.drive(pose, cur.clip.joints, this.clock, this.armsNow);

    // -- where the body stands, under the root --------------------------------
    const fam = hold.family;
    let tx = 0;
    let tz = 0;
    let ty = f.floorY;
    if (!isDead && f.pose === 'ride' && f.surfaceY !== null) {
      // Straddled horseback (Ride_Loop): hips centred over saddle (tz = 0),
      // sit-bones fitted to y = RIDE_UP * leg in clip space.
      tz = 0;
      ty = f.surfaceY - RIDE_UP * leg;
    } else if (fam === 'seat' && f.surfaceY !== null) {
      // the clip's seat is behind its root: stand the root that far before the seat
      tz = SEAT_BACK * leg;
      ty = f.surfaceY - SEAT_UP * leg;
    } else if (fam === 'rest') {
      ty = f.surfaceY ?? f.floorY;
      if (isDead && this.seg.name === DEATH_CLIP) {
        tz = this.deathBack * leg;
      } else {
        // side_r / side_l and the lying pair kinds rolled the same way (lie_*, spoon_back_*)
        tx = -lyingSide(f.pose) * SIDE_SHIFT * leg;
      }
    } else if (fam === 'kneel') {
      // A kneel ON something (bed-council BB): the mattress a kneeling hold
      // is given (InteriorTier kneelContact), the top of a lying partner's
      // hips for Astride_Loop; else the floor, as every kneel was before
      // (it knelt on the floor through the mattress; the ghost never did).
      ty = f.surfaceY ?? f.floorY;
    }
    const snapped = this.snapNext;
    if (this.snapNext || this.worldY === null || Math.abs(ty - this.worldY) > 1.0) {
      this.worldY = ty;
      this.off.set(tx, 0, tz);
      this.snapNext = false;
    } else {
      const k = Math.min(1, dt / (f.walking ? 0.08 : 0.4));
      this.worldY += (ty - this.worldY) * k;
      this.off.x += (tx - this.off.x) * k;
      this.off.z += (tz - this.off.z) * k;
    }
    const node = fig.node;
    node.position.set(this.off.x, this.worldY - root.position.y, this.off.z);
    this.updateLod(root, snapped);
    // the cloth helpers, against the floor in the skeleton's own space (skipped at LOD2 >26m)
    if (fig.lod !== 2) {
      const clothFloor = fam === 'rest' || fam === 'kneel' ? (f.surfaceY ?? f.floorY) : f.floorY;
      fig.cloth?.update(clothFloor - this.worldY);
    }

    // -- the crown, in the root's frame (labels, bubbles, the face pip) ------
    root.computeWorldMatrix(true);
    node.computeWorldMatrix(true);
    for (const n of this.headChain) n.computeWorldMatrix(true);
    const head = this.headChain[this.headChain.length - 1];
    if (head) {
      root.getWorldMatrix().invertToRef(_m);
      _v.copyFrom(head.getAbsolutePosition());
      this.headWorld.copyFrom(_v);
      this.headWorldValid = true;
      _v.y += CROWN_UP;
      Vector3.TransformCoordinatesToRef(_v, _m, this.crownLocal);
      const chest = this.fig.joints.get('chest');
      if (chest) {
        _v.copyFrom(chest.getAbsolutePosition());
        Vector3.TransformCoordinatesToRef(_v, _m, this.carryLocal);
        const s = leg / 0.873;
        this.carryLocal.y -= (fam === 'seat' ? 0.155 : 0.145) * s;
        // Offset from the posed chest joint (never this.off.z, which shifts +SEAT_BACK*leg
        // forward during seated clips while the seated torso stays back over the seat).
        this.carryLocal.z += Math.max((fam === 'seat' ? 0.185 : 0.195) * s, this.chestFront + 0.075);
      }
    }
  }

  private updateLod(root: TransformNode, force: boolean): void {
    const mode = this.lodMode ?? 'auto';
    if (mode !== 'auto') { if (this.fig.lod !== mode) this.fig.setLod?.(mode); return; }
    if (!force && ((++this.lodTick) & 7) !== 0) return;
    const cam = this.scene?.activeCamera?.globalPosition;
    if (!cam) return;
    const dx = cam.x - (root.position.x ?? 0);
    const dy = cam.y - ((this.worldY ?? root.position.y) + 0.9);
    const dz = cam.z - (root.position.z ?? 0);
    const want = nextLodLevel(this.fig.lod ?? 0, dx * dx + dy * dy + dz * dz);
    if (want !== this.fig.lod) this.fig.setLod?.(want);
  }

  /** Re-dye in place (style.ts repaintPacked): mid-walk, mid-emote, the clip runs on untouched. */
  repaint(palette: BodyPalette | null, keepUnnamed = false): void {
    if (!this.disposed) this.fig.repaint(palette, keepUnnamed);
  }

  /** Disposed (the setting went off, new clothes came, or the wisp went). */
  get gone(): boolean {
    return this.disposed;
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.headWorldValid = false;
    this.fig.dispose();
  }
}

/**
 * The palette hand-off. The wisp (render/wisps.ts) builds its Person inside
 * PersonSlot.wear(key, container), an interface that carries no palette; the
 * host wraps that call in `wearing(palette, ...)` so the Person built inside it
 * (synchronously) is painted from the payload's palette, and gets that Person
 * back to repaint it later. Nothing outlives the call.
 */
let handPalette: BodyPalette | null = null;
let made: Person | null = null;

export function wearing(palette: BodyPalette | null, wear: () => void): Person | null {
  handPalette = palette;
  made = null;
  try {
    wear();
  } finally {
    handPalette = null;
  }
  const p = made;
  made = null;
  return p;
}

const scratchPose = new ClipPose(21);
/** Loaded clips and moods, shared by every person (render/people/clip.ts caches the fetch). */
const clipCache = new Map<string, ClipFile>();
const clipWanted = new Set<string>();
const moodCache = new Map<string, Mood>();

/** Warm the clip cache with what Person.preload loaded (so the first frame has them). */
export async function preloadPerson(c: Carriage): Promise<void> {
  const names = [
    `${c}_Stand_Idle_Loop`, `${c}_Walk_Loop`, `${c}_Sit_Idle_Loop`,
    'Kneel_Hold_Loop', 'Kneel_Prayer_Hold_Loop', 'Rest_Loop', DEATH_CLIP,
  ];
  const [files, deadMood] = await Promise.all([
    Promise.all(names.map((n) => loadClip(n))),
    moodCache.has('dead') ? Promise.resolve(moodCache.get('dead')!) : loadMood('dead').catch(() => null),
  ]);
  names.forEach((n, i) => {
    clipCache.set(n, files[i]);
    clipWanted.add(n);
  });
  if (deadMood) moodCache.set('dead', deadMood);
  emoteTable();
}
