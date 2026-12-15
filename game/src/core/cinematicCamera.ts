import { Vector3 } from '@babylonjs/core';
import type { CameraRig } from './CameraRig';
import { settings } from './settings';

/**
 * The conversation camera.
 *
 * A parley begins and the camera glides down from the strategy view to a
 * near-eye-level two-shot framing both speakers — the one framing in the game
 * where you see faces against a sky instead of hats against a floor. It ends
 * when the conversation does, and `C` toggles it mid-scene.
 *
 * A module singleton with a broadcast event, following followMode exactly:
 * one global piece of state, an event so the HUD chip can render it, and no
 * knowledge of who is talking or why.
 *
 * THE SETTING IS A DEFAULT, NOT A LOCK. `settings.cinematicCamera` decides
 * whether the next conversation opens cinematically; the key toggles the live
 * session without writing anything. That split is deliberate and was asked
 * for in those terms — the options menu holds the preference, the game holds
 * the moment.
 */

export interface TwoShot {
  a: Vector3;
  b: Vector3;
}

/**
 * Eye level is PI/2, and every shot below sits just under or well over it.
 * Under keeps the ground beneath the speakers' feet in frame and stops the
 * far wall filling the picture; over is the high angle.
 *
 * The pads are TIGHTER than the single 3.6 they replace: a conversation
 * framed from that far back read as a wide shot of a room that happened to
 * have two people in it rather than a scene between them. They are still
 * floored, because the bubbles hide rather than clamp when a speaker leaves
 * the viewport (SpeechBubbles.reproject) — too close and a gesture silently
 * drops the other speaker's words.
 */

/**
 * THE SHOT LIST.
 *
 * One framing held for a whole conversation is a security camera, not a
 * scene. These are the angles a director would actually cut between, and
 * they take turns: a two-shot to establish, a single on whoever is talking,
 * and an over-the-room high angle for air. Each carries its own MOVE, so a
 * held shot and a drifting one never look like the same lens.
 *
 *   pad     — how far back (added to the pair's own separation)
 *   beta    — pitch. Larger is higher and looking further down.
 *   lift    — how far above the anchors' feet the camera looks
 *   yawOff  — rotation off the perpendicular. 0 is the flat two-shot;
 *             an angled single is more interesting than a straight one.
 *   on      — 'pair' frames both; 'speaker' frames whoever holds the floor
 *   move    — what the camera does WHILE the shot is held (see MOVES)
 *   hold    — seconds before cutting to the next shot
 */
export type ShotMove = 'still' | 'orbit' | 'push-in' | 'pull-out';

interface Shot {
  name: string;
  pad: number;
  beta: number;
  lift: number;
  yawOff: number;
  on: 'pair' | 'speaker';
  move: ShotMove;
  hold: number;
}

const SHOTS: Shot[] = [
  // Establish: both of them, flat on, barely moving.
  { name: 'two-shot', pad: 2.5, beta: 1.42, lift: 0.35, yawOff: 0,
    on: 'pair', move: 'still', hold: 9 },
  // The speaker, close, angled off the axis, drifting slowly in.
  { name: 'single', pad: 1.5, beta: 1.46, lift: 0.55, yawOff: 0.5,
    on: 'speaker', move: 'push-in', hold: 8 },
  // Air: up and over the pair, orbiting.
  { name: 'high two-shot', pad: 3.2, beta: 1.06, lift: 0.2, yawOff: -0.35,
    on: 'pair', move: 'orbit', hold: 11 },
  // The other side of the line, easing back out.
  { name: 'reverse single', pad: 1.7, beta: 1.44, lift: 0.5, yawOff: -0.75,
    on: 'speaker', move: 'pull-out', hold: 8 },
];

/** How far a slow orbit travels per second, in radians. Deliberately at the
 *  edge of noticeable: you should feel the room turning, never watch it. */
const ORBIT_RATE = 0.055;
/** Metres per second a push-in / pull-out travels. Same principle. */
const DOLLY_RATE = 0.09;
/** ...and how far either may drift in total before it stops, so a long
 *  conversation never ends up inside someone's head or out in the yard. */
const DOLLY_LIMIT = 1.1;

type Framing = (() => TwoShot | null) | null;
/** Who holds the floor right now — set by the parley as turns land, so the
 *  'speaker' shots point at whoever is actually talking. */
type SpeakerFn = (() => Vector3 | null) | null;

let rig: CameraRig | null = null;
let framing: Framing = null;
let speakerAt: SpeakerFn = null;
/** Live for THIS conversation. Seeded from settings, toggled by the key. */
let active = false;
/** A conversation is open — the key has something to toggle. */
let armed = false;
/** Where we are in the shot list, and when this shot started. */
let shotIdx = 0;
let shotStartedMs = 0;
let lastFrameMs = 0;
/** How far the current shot's move has travelled (radians / metres). */
let orbitDrift = 0;
let dollyDrift = 0;

/**
 * A CLEAR SHOT (cutaway v2, P5; user 11-21: "our furniture disappeared
 * because our cinematic camera didn't respect it and would clip through").
 * The tier that owns the room says how much stands between a candidate eye
 * and the focus — tall props, and walls the cutaway would leave standing for
 * that eye — and each cut takes the first of the shot's candidate yaws with
 * nothing in the way, else the least obstructed. Picked ONCE per cut, never
 * per frame: a shot that hunted for clearance every frame would be a camera
 * twitching, and an orbit drifting into a wardrobe is the cutaway's to fade.
 */
export type ClearanceFn = (eye: Vector3, target: Vector3) => number;
let clearance: ClearanceFn | null = null;
/** Offsets tried off the shot's own yaw, in order: as written, the other side
 *  of the line, then nudges either way. */
const CLEAR_TRIES = [0, Math.PI, 0.35, -0.35, 0.7, -0.7];
/** Set by every cut; the next apply() with a framing picks the yaw. */
let needsClearance = true;
/** The yaw the current shot holds (its yawOff, or the clear one). */
let yawPick = 0;
/** The last axis the pair had (perpendicular to the line between them), held
 *  across frames: a pair that closes inside 0.05 m (an embrace, a kiss) keeps
 *  it instead of snapping to another yaw. Seeded, when a talk opens with the
 *  pair on one spot, from where the camera already looks. */
let lastAxis: number | undefined;
/** Whether the last frame's 'speaker' shot had a speaker to frame: a change
 *  is a new subject, weighed for a clear line again. */
let hadFocus = false;
/** The last pick's [yaw, obstructions] tries, for the bench and the probes. */
let lastTries: [number, number][] = [];

const announce = (): void => {
  window.dispatchEvent(
    new CustomEvent('sovereign:cinematic', { detail: { active, armed } }),
  );
};

/** Hand back the pitch and let the rig's own zoom-driven pitch resume. */
const release = (): void => {
  if (!rig) return;
  rig.setBetaOverride(null);
  rig.cinematicHold = false;
};

const cutTo = (i: number, nowMs: number): void => {
  shotIdx = i % SHOTS.length;
  shotStartedMs = nowMs;
  orbitDrift = 0;
  dollyDrift = 0;
  needsClearance = true;
};

/** A new talk (or the camera turned back on): nothing carried from the last. */
const fresh = (): void => {
  lastFrameMs = 0;
  lastAxis = undefined;
  hadFocus = false;
  cutTo(0, performance.now());
};

const apply = (): void => {
  if (!rig || !active) return;
  const pair = framing?.();
  if (!pair) return;

  const nowMs = performance.now();
  const dt = lastFrameMs ? Math.min(0.25, (nowMs - lastFrameMs) / 1000) : 0;
  lastFrameMs = nowMs;

  // Time to cut? A shot runs its hold and then the list moves on. Cutting on
  // a timer rather than on dialogue turns keeps the rhythm even through a
  // long speech or a silence.
  const shot = SHOTS[shotIdx] ?? SHOTS[0];
  if (nowMs - shotStartedMs > shot.hold * 1000) {
    cutTo(shotIdx + 1, nowMs);
  }
  const s = SHOTS[shotIdx] ?? SHOTS[0];

  // A 'speaker' shot needs someone talking; with nobody named it degrades to
  // the pair rather than pointing at nothing.
  const focus = s.on === 'speaker' ? speakerAt?.() ?? null : null;
  const a = focus ?? pair.a;
  const b = focus ?? pair.b;
  if ((focus !== null) !== hadFocus) needsClearance = true;
  hadFocus = focus !== null;

  // The MOVE, integrated per frame and clamped so it cannot run away.
  if (s.move === 'orbit') {
    orbitDrift += ORBIT_RATE * dt;
  } else if (s.move === 'push-in') {
    dollyDrift = Math.min(DOLLY_LIMIT, dollyDrift + DOLLY_RATE * dt);
  } else if (s.move === 'pull-out') {
    dollyDrift = Math.max(-DOLLY_LIMIT, dollyDrift - DOLLY_RATE * dt);
  }

  // The axis a shot swings off. A two-shot's is the line between the pair,
  // re-read every frame (they move). A single has none of its own and used to
  // keep whatever yaw the last shot left, its yawOff cancelled — so it could
  // not be turned to a clear angle: it takes the pair's. With no line at all
  // (both anchors on one spot) the last axis they had, held across frames
  // (fix P5/6, F5); a talk that OPENS with them on one spot takes the yaw the
  // camera already holds, less the shot's offset, so nothing swings.
  const pdx = pair.b.x - pair.a.x;
  const pdz = pair.b.z - pair.a.z;
  if (Math.hypot(pdx, pdz) >= 0.05) lastAxis = Math.atan2(pdz, pdx) + Math.PI / 2;
  else if (lastAxis === undefined) lastAxis = rig.yawGoal - s.yawOff;
  const pick = needsClearance;
  const own = Math.hypot(b.x - a.x, b.z - a.z) >= 0.05;
  const axis = own ? undefined : lastAxis;
  if (pick) {
    needsClearance = false;
    yawPick = s.yawOff;
    lastTries = [];
    if (clearance) {
      let best = Infinity;
      for (const off of CLEAR_TRIES) {
        const yaw = s.yawOff + off;
        const p = rig.twoShotPose(a, b, { pad: s.pad, lift: s.lift, yaw, axis });
        const sb = Math.sin(s.beta);
        const eye = new Vector3(
          p.target.x + Math.cos(p.alpha) * sb * p.radius,
          p.target.y + Math.cos(s.beta) * p.radius,
          p.target.z + Math.sin(p.alpha) * sb * p.radius,
        );
        const n = clearance(eye, p.target);
        lastTries.push([yaw, n]);
        if (n < best) {
          best = n;
          yawPick = yaw;
        }
        if (n === 0) break;
      }
    }
  }

  rig.cinematicHold = true;
  rig.setBetaOverride(s.beta);
  rig.frameTwoShot(a, b, {
    pad: Math.max(0.8, s.pad - dollyDrift),
    lift: s.lift,
    yaw: yawPick + orbitDrift,
    axis,
  });
};

export const cinematicCamera = {
  get active(): boolean {
    return active;
  },
  get armed(): boolean {
    return armed;
  },

  /** Each tier hands over its rig on build; a dead scene hands back null. */
  bind(r: CameraRig | null): void {
    // A conversation never outlives the scene whose rig framed it (fix P5/6,
    // F4): a tier switch closes or suspends the talk (core/parley), and the
    // 'sovereign:tier' end below fires only once the next scene is built.
    if (rig && rig !== r && (active || armed)) cinematicCamera.end();
    if (rig && rig !== r) release();
    // A new rig is a new scene: the last one's clearance test reads a dead
    // room (SettlementTier binds this same singleton and sets none).
    if (rig !== r) clearance = null;
    rig = r;
  },

  /** The tier's clear-shot test (InteriorTier), or null for none: every cut
   *  then holds its yawOff as written. Cleared by bind(). */
  setClearance(fn: ClearanceFn | null): void {
    clearance = fn;
  },

  /**
   * A conversation opened. `frame` is re-read every update, not sampled once:
   * the anchors move (a walk-and-talk is a conversation on the hoof), and a
   * framing frozen at hello would be pointing at where they used to stand.
   */
  begin(frame: Framing, speaker?: SpeakerFn): void {
    framing = frame;
    speakerAt = speaker ?? null;
    // Armed means "there is something to frame", not "a conversation is
    // open". The road column has no wisps and passes null: the chip must not
    // appear there offering a toggle that can do nothing.
    armed = frame !== null;
    active = armed && settings.current.cinematicCamera;
    // Every conversation opens on the establishing two-shot.
    fresh();
    if (active) apply();
    announce();
  },

  /** Who holds the floor — the 'speaker' shots point here. */
  setSpeaker(speaker: SpeakerFn): void {
    speakerAt = speaker;
    needsClearance = true;
  },

  /** Cut to the next shot NOW (a new speaker is a natural edit point). */
  cut(): void {
    if (!active) return;
    cutTo(shotIdx + 1, performance.now());
  },

  /** The current shot's clear-shot pick: the yaw held and every try. */
  get pick(): { yaw: number; tries: [number, number][] } {
    return { yaw: yawPick, tries: lastTries };
  },

  /** The shot being held, for the HUD chip and the probes. */
  get shot(): string {
    return (SHOTS[shotIdx] ?? SHOTS[0]).name;
  },

  /** Follow the speakers while the conversation runs. Cheap and idempotent. */
  update(): void {
    if (active) apply();
  },

  /** The conversation ended (or the tier changed under it). */
  end(): void {
    framing = null;
    speakerAt = null;
    armed = false;
    if (active) release();
    active = false;
    lastFrameMs = 0;
    announce();
  },

  /** The in-game toggle. Returns the new state; no-op with nothing to frame. */
  toggle(): boolean {
    if (!armed) return active;
    active = !active;
    if (active) {
      fresh();
      apply();
    } else {
      release();
    }
    announce();
    return active;
  },
};

// A FRAMING never survives the scene it began in. SceneManager.switchTo now closes a talk
// through closeParley (which ends the camera) or suspends one carried through a door (which
// ends it too); this stays as the backstop for any other box. A talk the new tier already
// resumed is framed again right after this (core/parley's own 'sovereign:tier' listener,
// registered later, runs after this one).
window.addEventListener('sovereign:tier', () => cinematicCamera.end());
