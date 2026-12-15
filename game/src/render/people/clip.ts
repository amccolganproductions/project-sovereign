import { Quaternion, Vector3 } from '@babylonjs/core';

/**
 * Clips — the animation spike (spikes/mannequin/anim/ANIM.md).
 *
 * A clip is ONE file for every body, in the same terms as a pose table:
 *
 *   rot[f][j]   the ABSOLUTE local quaternion of joint j in frame f
 *               (node.rotation = value, as with poses.json)
 *   pelvis[f]   where the midpoint of the two hip sockets is, in LEG LENGTHS
 *               from the figure's root on the floor (x left, y up, z forward)
 *
 * The rest LOCAL rotations are identical on every body (CONTRACT.md), so the
 * rotations need nothing per body; the pelvis track is multiplied by each
 * body's own leg length. Nothing is retargeted at run time.
 */

export interface ClipFile {
  format: string;
  name: string;
  fps: number;
  frames: number;
  duration: number;
  loop: boolean;
  joints: string[];
  rot: number[][][];
  pelvis: number[][];
  /** Root motion over the whole clip, in leg lengths [x, z] (a walk). */
  travel?: [number, number];
  source?: { kind: string; pack?: string; clip?: string };
  note?: string;
  /**
   * An ADDITIVE clip: `rot` holds turns to post-multiply onto whatever the
   * figure is doing (a shrug over a seated idle), `pelvis` an offset to add.
   * It starts and ends at "no change", so it can be dropped in anywhere.
   */
  additive?: boolean;
  /** On a `Mood_<name>` posture clip: how the mood changes the idle under it. */
  mood?: { rate: number; breath: number; breath_rate: number; tremble: number };
  /**
   * On a CARRIAGE clip (spikes/mannequin/anim/carriage.py): whose way of
   * moving it is, and whether the arms hang free (1) or the hands are held
   * somewhere (0: clasped, in the lap) -- a mood's ARM posture is laid over
   * the clip by that much, its trunk, head and shoulders always.
   */
  carriage?: { profile: string; arms_free: number };
  /** On a held clip that is not a carriage clip (a kneel, a solo pose): the same number as `carriage.arms_free`. */
  arms_free?: number;
  /**
   * On an ADDITIVE clip (P3.5): what its ARM joints (upper arm, forearm, hand) mean.
   *   free    turns that read only on arms hanging free: laid on by the share
   *           the clip underneath leaves them (`arms_free`) -- the default
   *   small   small turns (a tremble, a fidget), laid on in full over anything
   *   placed  the joints named in `placed.joints` are not turns at all: `rot`
   *           holds their ABSOLUTE local rotation (the hand put somewhere by
   *           arm IK on the neutral body, against the standing trunk), and the
   *           figure's own arm is blended TOWARD it by `placed.weight[f]`.
   *           One clip then serves standing, seated, kneeling and lying holds.
   */
  arms?: 'free' | 'small' | 'placed';
  placed?: { joints: string[]; weight: number[] };
}

/** An additive clip laid over the figure from `start` (clock seconds). */
export interface Layer {
  clip: ClipFile;
  start: number;
  weight: number;
}

/** A mood on an idle: a held posture offset, and tempo / breath / tremble. */
export interface Mood {
  name: string;
  posture: ClipFile | null;
  rate: number;
  breath: number;
  breathRate: number;
  tremble: number;
}

export const CALM: Mood = { name: 'calm', posture: null, rate: 1, breath: 1, breathRate: 1, tremble: 0 };

/** `Mood_<name>.json` from the clip folder; calm (or nothing) is the plain idle. */
export async function loadMood(name: string | null): Promise<Mood> {
  if (!name || name === 'calm') return CALM;
  const c = await loadClip(`Mood_${name}`);
  const m = c.mood ?? { rate: 1, breath: 1, breath_rate: 1, tremble: 0 };
  return { name, posture: c, rate: m.rate, breath: m.breath, breathRate: m.breath_rate, tremble: m.tremble };
}

/** `?over=Add_Shrug@0.4,Add_Nod@1.9`: additive clips and when each starts. */
export async function loadLayers(spec: string | null): Promise<Layer[]> {
  const out: Layer[] = [];
  for (const part of (spec ?? '').split(',').map((s) => s.trim()).filter(Boolean)) {
    const [name, at] = part.split('@');
    const clip = await loadClip(name);
    if (!clip.additive) throw new Error(`${name} is not an additive clip`);
    const start = parseFloat(at ?? '0');
    out.push({ clip, start: Number.isFinite(start) ? start : 0, weight: 1 });
  }
  return out;
}

const ident = Quaternion.Identity();
const qw = new Quaternion();
const ARM = /^(upperarm|forearm|hand)\./;
const placedIdx = new WeakMap<ClipFile, Set<number>>();

/** `placed.weight` at t seconds (a loop wraps, a one-shot holds its ends). */
function placedWeight(c: ClipFile, t: number): number {
  const w = c.placed?.weight;
  if (!w || w.length === 0) return 0;
  const n = w.length;
  let f = t * c.fps;
  if (c.loop) {
    f = ((f % n) + n) % n;
    const i0 = Math.floor(f);
    return w[i0] + (w[(i0 + 1) % n] - w[i0]) * (f - i0);
  }
  f = Math.min(Math.max(f, 0), n - 1);
  const i0 = Math.floor(f);
  return w[i0] + (w[Math.min(i0 + 1, n - 1)] - w[i0]) * (f - i0);
}

/**
 * Lay an additive clip's instant over a pose: every joint is turned about its
 * OWN axes by the clip's delta (pose = pose * delta), the pelvis shifted.
 * A one-shot outside its span adds nothing; a loop (a held posture) always does.
 * `armsFree` is how far the clip UNDERNEATH leaves the arms free (1 hanging,
 * 0 held): a mood's posture and a `free` beat take that share on the arm
 * joints, a `small` beat all of it; `placed` joints are blended toward the
 * clip's absolute rotation instead of turned (see ClipFile.arms).
 */
export function addLayer(pose: ClipPose, clip: ClipFile, t: number, weight: number, scratch: ClipPose, armsFree = 1): void {
  if (!clip.loop && (t < 0 || t > clip.duration)) return;
  sampleClip(clip, t, clip.loop, scratch);
  const armWeight = clip.arms === 'small' ? 1 : armsFree;
  let placed: Set<number> | null = null;
  let pw = 0;
  if (clip.placed) {
    placed = placedIdx.get(clip) ?? null;
    if (!placed) {
      placed = new Set(clip.placed.joints.map((j) => clip.joints.indexOf(j)).filter((k) => k >= 0));
      placedIdx.set(clip, placed);
    }
    pw = Math.min(1, Math.max(0, weight * placedWeight(clip, t)));
  }
  for (let j = 0; j < pose.rot.length; j++) {
    if (placed?.has(j)) {
      // a PLACED hand: the arm goes toward where the clip puts it, whatever it was doing
      if (pw > 0) {
        Quaternion.SlerpToRef(pose.rot[j], scratch.rot[j], pw, qw);
        pose.rot[j].copyFrom(qw);
      }
      continue;
    }
    // held hands (a clip with arms_free 0) keep their place: the arm joints take less of the layer
    const w = armWeight < 1 && ARM.test(clip.joints[j]) ? weight * armWeight : weight;
    if (w <= 0) continue;
    if (w >= 1) pose.rot[j].multiplyInPlace(scratch.rot[j]);
    else {
      Quaternion.SlerpToRef(ident, scratch.rot[j], w, qw);
      pose.rot[j].multiplyInPlace(qw);
    }
  }
  pose.pelvis.addInPlace(scratch.pelvis.scale(weight));
}

/** One sampled instant: a rotation per joint (clip.joints order) and the pelvis. */
export class ClipPose {
  readonly rot: Quaternion[];
  readonly pelvis = new Vector3();
  constructor(n: number) {
    this.rot = Array.from({ length: n }, () => new Quaternion());
  }
}

const cache = new Map<string, Promise<ClipFile>>();

/** Where the clip files are served: the game ships them under
 *  `game/public/people/anim/` (spikes/mannequin/anim/ship_clips.py); the dev
 *  viewer's runner serves its own copy at /mq/anim/ and says so at boot. */
let clipBase = '/people/anim/';
export function setClipBase(base: string): void {
  if (base !== clipBase) {
    clipBase = base;
    cache.clear();
  }
}

/** Fetch a clip by name (once; a failed fetch is forgotten so it may be asked again). */
export function loadClip(name: string): Promise<ClipFile> {
  let p = cache.get(name);
  if (!p) {
    // the dev runner rebuilds its clips in place; the game's copies are fixed files
    const opts: RequestInit = clipBase.startsWith('/mq/') ? { cache: 'no-store' } : {};
    const key = name;
    p = fetch(`${clipBase}${encodeURIComponent(name)}.json`, opts).then(async (r) => {
      if (!r.ok) throw new Error(`clip ${name}: HTTP ${r.status} (run spikes/mannequin/anim/retarget.py and pass --anim to render_all.mjs)`);
      const c = (await r.json()) as ClipFile;
      if (c.format !== 'sovereign-clip-1') throw new Error(`clip ${name}: unknown format ${c.format}`);
      return c;
    });
    p.catch(() => {
      if (cache.get(key) === p) cache.delete(key);
    });
    cache.set(name, p);
  }
  return p;
}

const qa = new Quaternion();
const qb = new Quaternion();

/** Sample a clip at t seconds. A loop wraps; a one-shot holds its ends. */
export function sampleClip(c: ClipFile, t: number, loop: boolean, out: ClipPose): void {
  const n = c.frames;
  let f = t * c.fps;
  let i0: number;
  let i1: number;
  if (loop) {
    f = ((f % n) + n) % n;
    i0 = Math.floor(f);
    i1 = (i0 + 1) % n;
  } else {
    f = Math.min(Math.max(f, 0), n - 1);
    i0 = Math.floor(f);
    i1 = Math.min(i0 + 1, n - 1);
  }
  const u = f - i0;
  const r0 = c.rot[i0];
  const r1 = c.rot[i1];
  for (let j = 0; j < r0.length; j++) {
    qa.set(r0[j][0], r0[j][1], r0[j][2], r0[j][3]);
    qb.set(r1[j][0], r1[j][1], r1[j][2], r1[j][3]);
    Quaternion.SlerpToRef(qa, qb, u, out.rot[j]);
  }
  const p0 = c.pelvis[i0];
  const p1 = c.pelvis[i1];
  out.pelvis.set(p0[0] + (p1[0] - p0[0]) * u, p0[1] + (p1[1] - p0[1]) * u, p0[2] + (p1[2] - p0[2]) * u);
}

export interface Segment {
  clip: ClipFile;
  /** Seconds this segment holds the figure (a loop may run several times, a one-shot may be cut short). */
  dur: number;
  loop: boolean;
}

/**
 * A run of clips, each cross-faded into the next: what the game would do when
 * a soul walks, stops, sits. The pose is a pure function of the time, so a
 * contact sheet can ask for any instant. The fade blends against the OUTGOING
 * clip still running (a walk cut mid-stride keeps striding as it fades).
 */
export class Timeline {
  readonly total: number;
  private readonly starts: number[] = [];
  private readonly a: ClipPose;
  private readonly b: ClipPose;

  constructor(readonly segments: Segment[], readonly fade = 0.25) {
    let t = 0;
    for (const s of segments) {
      this.starts.push(t);
      t += s.dur;
    }
    this.total = t;
    const n = segments[0]?.clip.joints.length ?? 0;
    this.a = new ClipPose(n);
    this.b = new ClipPose(n);
  }

  get joints(): string[] {
    return this.segments[0].clip.joints;
  }

  private segAt(t: number): number {
    let k = this.segments.length - 1;
    while (k > 0 && t < this.starts[k]) k--;
    return k;
  }

  /** The pose at time t (clamped to the run; the last segment carries on if it loops). */
  sample(t: number, out: ClipPose): void {
    const tt = Math.max(0, t);
    const k = this.segAt(tt);
    const s = this.segments[k];
    const local = tt - this.starts[k];
    sampleClip(s.clip, local, s.loop, out);
    if (k > 0 && local < this.fade) {
      const p = this.segments[k - 1];
      sampleClip(p.clip, p.dur + local, p.loop, this.a);
      const x = local / this.fade;
      const w = x * x * (3 - 2 * x);
      for (let j = 0; j < out.rot.length; j++) {
        this.b.rot[j].copyFrom(out.rot[j]);
        Quaternion.SlerpToRef(this.a.rot[j], this.b.rot[j], w, out.rot[j]);
      }
      Vector3.LerpToRef(this.a.pelvis, out.pelvis.clone(), w, out.pelvis);
    }
  }

  /**
   * How far a mood's ARM posture may be laid over the run at time t: 1 where
   * the arms hang free, 0 where the clip holds the hands (its `carriage`),
   * eased across a cross-fade.
   */
  armsFree(t: number): number {
    const tt = Math.max(0, t);
    const k = this.segAt(tt);
    const cur = this.segments[k].clip.carriage?.arms_free ?? this.segments[k].clip.arms_free ?? 1;
    const local = tt - this.starts[k];
    if (k > 0 && local < this.fade) {
      const prev = this.segments[k - 1].clip.carriage?.arms_free ?? this.segments[k - 1].clip.arms_free ?? 1;
      const x = local / this.fade;
      return prev + (cur - prev) * x * x * (3 - 2 * x);
    }
    return cur;
  }

  /** Root motion up to time t, in leg lengths [x, z]: each travelling
   *  segment moves the figure at its clip's own speed. */
  travel(t: number): [number, number] {
    let x = 0;
    let z = 0;
    const tt = Math.max(0, t);
    for (let k = 0; k < this.segments.length; k++) {
      const s = this.segments[k];
      const tv = s.clip.travel;
      if (!tv) continue;
      const last = k === this.segments.length - 1;
      const spent = Math.min(Math.max(tt - this.starts[k], 0), last && s.loop ? Infinity : s.dur);
      const per = s.clip.loop ? s.clip.frames / s.clip.fps : s.clip.duration;
      x += (tv[0] / per) * spent;
      z += (tv[1] / per) * spent;
    }
    return [x, z];
  }
}

/**
 * Parse `?seq=Walk_Loop:2,Sitting_Enter,Sitting_Idle_Loop:3` (name[:seconds];
 * a one-shot without seconds runs its length, a loop without seconds runs once).
 */
export async function loadTimeline(spec: string, fade = 0.25): Promise<Timeline> {
  const segs: Segment[] = [];
  for (const part of spec.split(',').map((s) => s.trim()).filter(Boolean)) {
    const [name, secs] = part.split(':');
    const clip = await loadClip(name);
    const d = parseFloat(secs ?? '');
    const own = clip.loop ? clip.frames / clip.fps : clip.duration;
    segs.push({ clip, dur: Number.isFinite(d) && d > 0 ? d : own, loop: clip.loop });
  }
  if (segs.length === 0) throw new Error(`no clips in "${spec}"`);
  return new Timeline(segs, fade);
}
