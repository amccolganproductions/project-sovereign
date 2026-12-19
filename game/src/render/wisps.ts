import {
  Color3,
  Constants,
  DynamicTexture,
  HighlightLayer,
  Mesh,
  MeshBuilder,
  Quaternion,
  Scene,
  ShaderMaterial,
  StandardMaterial,
  TransformNode,
  Vector3,
} from '@babylonjs/core';
import type { AbstractMesh, AssetContainer } from '@babylonjs/core';
import type { NavField } from '../sim/interiorNav';
import { createGhostMaterial } from './ghostShader';
import { CALM_MOTION, moodMotion } from './mood';
import type { MoodMotion } from './mood';
import { DEFAULT_FIGURE, figureKey, makeFigureMesh } from './ghostFigure';
import type { BuiltFigure, FigureParams } from './ghostFigure';
import { contactLocalY, makeFigureRig, poseArms, poseDrivesArms, poseFamily, posePlanted, poseOneHand, POSES } from './pose';
import type { FigureRig, PoseKind } from './pose';
import { BlinkTrails } from './blink';
import type { BlinkTrail } from './blink';
import { rawImageProcessing } from './palette';
import { atmosphereOf } from './atmosphere';
import {
  BLADE_HOLD,
  INSTRUMENT_HOLD,
  PERSON_INSTRUMENT_HOLD,
  createPersonPlayAngles,
  listenMotion,
  makeBlade,
  makeInstrument,
  personPlayAngles,
  playMotion,
  strokeInstrument,
} from './performance';
import type { BladeKind, BodyMotion, Instrument, InstrumentProp, ListenStyle, PlayJointName } from './performance';
import { FRONT_BIN, Person, computeKissPitchDeg } from './people/person';
import { PeopleHost, type BodyRef, type PersonSlot } from './people/host';
import { isRefused, refuseKey } from './people/gpuGate';
import { carriageOf, type Carriage, type CarriageFacts, type KneelManner } from './people/catalog';
import { createInfantMesh, type InfantMeshHandle, type InfantVisualInfo } from './infantMesh';

/**
 * What a body is DOING beyond its posture (the Living Inn): playing an
 * instrument, or listening to someone who is. Layered over the held pose —
 * a seated performer stays seated, a listener stays on the bench and turns
 * the shoulders. render/performance.ts holds the motion and the seam for
 * bodies with real arms.
 */
export type BodyActivity =
  | { kind: 'play'; instrument: Instrument }
  /** `at` is read every frame (pass the performer's own root position). */
  | { kind: 'listen'; at: Vector3; style: ListenStyle };

/**
 * Soul-wisps — the visual language for people in the world. Every soul is
 * born a tapered flame-droplet core (one lathe, ~150 tris) wrapped in an
 * additive halo billboard, bobbing and guttering like a candle. A soul the
 * player is ACQUAINTED with wears its second form: the ghost figure — a
 * hooded, translucent robed silhouette (see ghostFigure/ghostShader) that
 * billows, turns to face its road, and sways its sleeves. Deliberately cheap:
 * shared materials per colour, one shared halo texture, a single per-scene
 * animation observable, no particle systems — Gemma owns the machine.
 *
 * Contract: the flame core mesh (`wisp:<id>:core`) is NEVER disposed while
 * the wisp lives — labels, bubbles and DebugAPI anchor to it. A figure-form
 * wisp keeps it at visibility 0, exactly like the pick proxy.
 */

export type WispForm = 'flame' | 'figure' | 'person';

/**
 * Does this form have a BODY (the ghost figure, or the 3D person worn over it)?
 * THE PERSON (people-look P4) is a met soul's baked wooden figure, worn OVER
 * its ghost: the ghost figure stays attached and hidden, so every ghost-era
 * mechanism (the settle and its contact, the crown, the instrument and blade
 * holds, the yaw, the glance) keeps running on it, and render/people/person.ts
 * decides only what the person's own joints do. A test that means "has a
 * body" asks this; the few that mean "the ghost itself" stay binary.
 */
export function hasBody(form: WispForm | undefined): boolean {
  return form === 'figure' || form === 'person';
}

/**
 * How much of the old halo billboard a FIGURE keeps: NONE.
 *
 * The billboard is a flat camera-facing quad that reads as a glow only while
 * it is faint against a dark flame. On a figure it sits behind a large, pale,
 * translucent body in a lit room, and additive blending pushes it out to its
 * own straight edges — a hard-coloured RECTANGLE standing behind the soul.
 * That is the "box around some characters" reported from play; a four-way
 * bisect from one camera (aura on/off x halos on/off) put it beyond doubt,
 * and the boxes tracked the halos every time.
 *
 * Nothing is lost by retiring it. The garment work moved mood onto the
 * silhouette aura precisely because it can only ever be an outline, and the
 * comment this replaces already called the billboard vestigial. Flames keep
 * theirs, where it is the actual glow and looks right.
 */
const FIGURE_HALO = 0;

/**
 * Stand figures on the floor instead of floating them.
 *
 * These bodies have always hung in the air: a wisp root sits at floorY + 1.05
 * and the garment hem 0.107 below that, so the lowest cloth on a standing
 * adult floats 0.94m up — while a tabletop is 0.765. Every soul in the game
 * hovered ABOVE the tables they were supposedly working at, which is why
 * "working at a table" could never be made to read no matter how the body
 * bent. Grounded, a standing adult's crown lands at 1.43m and a seated one's
 * at 1.22, which is what makes the two look like people in one room.
 *
 * A single flag because it changes the look of every interior at once. Only
 * FIGURES ground, and only in a tier that has declared its float via
 * setFigureFloat — nothing else moves.
 */
const GROUND_FIGURES = true;

/** Scratch for the per-pose arm angles, so a per-frame blend allocates nothing. */
const POSE_ARM_L = new Vector3();
const POSE_ARM_R = new Vector3();
/** Scratch for the posed crown, read from the rig once per soul per frame. */
const _crownScratch = new Vector3();
/** Scratch for an activity's motion and the instrument's hold (no per-frame allocation). */
const ACT_MOTION: BodyMotion = { armL: new Vector3(), armR: new Vector3(), bend: 0, sway: 0, mover: 0 };
const _holdPos = new Vector3();
const _holdRot = new Quaternion();
const _propPos = new Vector3();
const _propRot = new Quaternion();
const _playAxisQ = new Quaternion();
const PLAY_ANGLES = createPersonPlayAngles();
const PLAY_JOINTS: readonly PlayJointName[] = [
  'chest', 'head', 'upperarm.L', 'forearm.L', 'hand.L', 'upperarm.R', 'forearm.R', 'hand.R',
];
const PLAY_AXES = [new Vector3(1, 0, 0), new Vector3(0, 1, 0), new Vector3(0, 0, 1)] as const;
const PLAY_RAD = Math.PI / 180;
/** Cradled infant orientation in carrier-root space (+X right, +Y up, +Z forward):
 *  head (-Z) nestled high in carrier's left arm crook (-X), face (+Y) angled +33 deg forward. */
const CARRY_INFANT_ROT = Quaternion.RotationAxis(Vector3.Forward(), -0.32)
  .multiply(Quaternion.RotationAxis(Vector3.Right(), 0.58))
  .multiply(Quaternion.RotationAxis(Vector3.Up(), Math.PI / 2));
const CARRY_ARM_L = new Vector3(-0.46, 0, -0.18);
const CARRY_ARM_R = new Vector3(-0.46, 0, 0.18);
/** How far a listener turns the shoulders toward the music (rad, either way). */
const LISTEN_TWIST_MAX = 0.75;

export interface Wisp {
  /** The wisp's root transform node. */
  readonly root: TransformNode;
  /** Pick target (carries metadata for click-to-talk). */
  readonly core: Mesh;
  /**
   * Make the wisp clickable: stamps metadata on the core AND an invisible
   * oversized pick sphere, so clicks land without pixel-hunting the flame.
   */
  setPickMetadata(md: unknown): void;
  setAnchor(p: Vector3): void;
  /**
   * End any walk in flight, in place: arrive at its destination and resolve
   * the awaiting promise.
   *
   * Call this BEFORE hiding a wisp. `update()` skips disabled roots, so a
   * route on a hidden wisp never advances and whoever awaited `walkTo` waits
   * for ever — which is how peeking another floor mid-stride could strand a
   * walk before it ever reached `travel()`. `walkTo` already takes this exact
   * position for a wisp that is hidden when the walk STARTS ("arrive
   * instantly; the walk was invisible anyway"); this is the same rule for one
   * hidden while it is running.
   *
   * `inPlace` stops the body WHERE IT STANDS instead — what cancelling a walk
   * means. Without it, "stop walking" would still deposit you at the place
   * you had just changed your mind about.
   */
  endRoute(opts?: { inPlace?: boolean }): void;
  /** Glide there like someone walking (optionally via waypoints). */
  walkTo(target: Vector3, opts?: { speed?: number; waypoints?: Vector3[]; roomId?: string }): Promise<void>;
  /** Change the pace of a walk ALREADY in flight (the hasten control). */
  setRouteSpeed(speed: number): void;
  /** Swap the waypoints of a walk ALREADY in flight, keeping its destination and its promise
   *  (a town's late detour round a building). No walk in flight: nothing happens. */
  reroute(waypoints: Vector3[]): void;
  /**
   * AMBLE: every on-screen move of a soul the room moved is a real walk. The
   * server walks NPCs a room per step on every pulse, so this replaces the
   * old Blink with the same guarantees, kept as walking:
   *  - IDEMPOTENT: called again for the same destination while already
   *    heading there, it returns the in-flight promise and does NOT restart
   *    (the roster can be applied twice within 150ms).
   *  - A DIFFERENT destination re-aims smoothly from where the body IS now
   *    (walkTo pre-empts the old walk).
   *  - LANDS EXACTLY on `target`, so a claimed station stays honest.
   *  - HURRIES instead of falling behind: pace = span / AMBLE_WITHIN_S,
   *    floored at a stroll (1.4 m/s) and capped (4 m/s), so any ordinary move
   *    finishes in about one pulse. `pace` forces a speed (keeping beside a
   *    walking player); it is still raised if the span needs a hurry.
   *  - `delayMs` staggers the start so a room ripples rather than strobes.
   */
  amble(target: Vector3, opts?: { waypoints?: Vector3[]; delayMs?: number; pace?: number }): Promise<void>;
  /**
   * THE BLINK: a world minute moved them, so they arrive in a smear of light.
   *
   * Lands EXACTLY on `target` — the position change is one hard cut at the
   * midpoint, so there is no interpolation error and a claimed station stays
   * honest. Pre-empts any walk in flight. Pass `path` (a pathfound route) and
   * the streak turns corners and threads doorways instead of cutting through
   * walls.
   *
   * IDEMPOTENT BY PRE-EMPTION: called again for the same destination while
   * already blinking, it returns the in-flight promise rather than restarting.
   * The roster can be applied twice within 150ms (the sovereign:time debounce
   * plus a pulse refresh), and without this every wisp double-smears.
   */
  blinkTo(target: Vector3, opts?: { path?: Vector3[]; ms?: number; delayMs?: number }): Promise<void>;
  /** Where the wisp currently rests (drift centre). */
  readonly anchor: Vector3;
  /** The rest of the walk in flight — the points still ahead, or null when
   *  it is not walking (a blink never has one). READ ONLY: the door leaves
   *  look along it to open only for a body passing through. */
  readonly route: readonly Vector3[] | null;
  /** Its pace along that route, m/s. */
  readonly routeSpeed: number;
  setEnabled(v: boolean): void;
  /**
   * Restyle in place — swap to another colour's shared materials and
   * optionally rescale (a skulker burns dimmer and lower). Idempotent.
   */
  setStyle(color: Color3, scale?: number): void;
  /**
   * Ease the wisp's colour toward `color` over ~0.6s (mood, Sims-style). Unlike
   * setStyle's instant shared-material swap, this animates a per-wisp material.
   * Pass the mood's NAME as well and the body moves differently too — a sad
   * soul sinks and slows, an angry one snaps, a frightened one shivers.
   */
  setMood(color: Color3, mood?: string | null): void;
  /**
   * Dye the CLOTH — station, not feeling. Independent of setMood, which only
   * lights the rim and the aura: rank is identity and holds for a lifetime,
   * mood changes every turn, and one colour channel cannot carry both.
   * Figures only; an unmet soul is a flame and wears no rank.
   */
  setStation(color: Color3): void;
  /** Rescale in place without touching colour (station via size). */
  setScale(scale: number): void;
  /** Play a one-shot emote animation (a short sway/bob/recoil/…) by name.
   *  `partner`: this body is the one reached (the reciprocal half of a paired emote). */
  playEmote(kind: string, partner?: boolean): void;
  /**
   * Take a posture. The body BENDS (render/pose.ts) and is set down on what it
   * actually touches — `contact.surfaceY` is the world height of the seat top,
   * the mattress or the floor, and `contact.faceYaw` turns it to face the
   * furnishing. Omit `contact` and it settles onto the floor of its own tier.
   *
   * Before the pose rig this only sank the whole mesh by a constant (-0.35
   * seated, -0.62 lying), which is why a seated soul read as sinking.
   */
  setPosture(kind: PoseKind, contact?: { surfaceY?: number; faceYaw?: number }): void;
  /**
   * THE IMMEDIATE SETTLE (the room-entry epic): put this body in its FINAL
   * state on this very frame — the posture setPosture last asked for, fully
   * folded and set down on its contact, turned to its facing, the rig
   * applied at full blend now rather than on the next update. Any walk or
   * blink in flight is ended at its destination.
   *
   * For a body that APPEARS (a new spawn, a soul promoted through a door, the
   * people of a room being entered) — the player never watched it get there,
   * so there is nothing to ease. Changes the player WATCHES (someone sits
   * down mid-scene) keep the eased setPosture. Call after setAnchor and
   * setPosture: the figure (and so its height) is built at make().
   */
  settleNow(): void;
  /** What the body is holding or being eased toward — kind and contact — so
   *  a roster refresh can tell a real change from a repeat (the room-entry
   *  epic: no re-ease on a refresh that changed nothing). */
  readonly postureState: { kind: PoseKind; surfaceY: number | null; faceYaw: number | null };
  /**
   * A node that tracks the top of the HEAD through every pose. Labels and
   * bubbles anchor to the flame core, which sits at the root — fine for a
   * floating spectre whose root is chest-high, wrong the moment a body is
   * grounded (the root is then at its ankles) and wrong again when it lies
   * down. Null on a flame.
   */
  readonly head: TransformNode | null;
  /** Melt away where it stands (flame: visibility ramp; figure: noise-edge
   *  burn), then dispose. */
  dissolve(ms?: number): Promise<void>;
  /** The reverse: kindle from nothing where it stands (flame: visibility
   *  ramp up; figure: noise-edge burn-in). For roster arrivals that were
   *  "already there when you walked in" — a breath of fade instead of a
   *  pop into existence. No-op while dissolving/reforming or hidden. */
  fadeIn(ms?: number): Promise<void>;
  /** Which body this soul currently wears. */
  readonly form: WispForm;
  /** The pose currently HELD (not the one being eased toward) — probes. */
  readonly pose: PoseKind;
  /** The body's real height, H·scale — 0 on a flame. Probes. */
  readonly heightM: number;
  /** The 3D person's trunk front by height (Person.front); null without a person. */
  readonly front: Float32Array | null;
  /**
   * Swap to the ghost figure (acquainted souls). `reform: true` plays the
   * staged flame→figure transition; default is an instant swap for direct
   * spawns. Idempotent; figure→flame is not a thing.
   *
   * figure <-> person: 'person' wears the body setBody last asked for, once it
   * has loaded; a PERSON goes back to its ghost only with `ghost: true` (the
   * setting turned off) — a plain setForm('figure') leaves the person standing,
   * because a person is never turned back into a ghost for anything else.
   */
  setForm(form: WispForm, opts?: { params?: FigureParams; reform?: boolean; ghost?: boolean }): Promise<void>;
  /**
   * Turn the figure toward a point (parley courtesy, a held pose, a bind
   * shape). No-op on flames, and on a body lying (or about to lie) in the
   * rest family — its heading is its contact's; the tier rolls it instead.
   * The facing is HELD: it outranks the
   * furnishing's own facing (setPosture's contact) until clearFace(), a
   * change of posture, or a walk. Before it was held, a seated body that a
   * steer turned every 250 ms was turned straight back by the furnishing
   * every frame between — a 4 Hz twitch.
   */
  face(p: Vector3): void;
  /** Let go of a held facing: the furnishing's facing (if any) resumes. */
  clearFace(): void;
  /**
   * HELD TOGETHER (the bind rigs): two bodies carrying the same non-null tag
   * are one hold — a lap, a bed shared face to face, an embrace from behind —
   * and the still-case de-overlap and the walkers' avoidance leave the pair
   * alone. Without it every hold closer than half a metre was pushed apart
   * (the lap sitter shoved off the lap onto the chair's arm, a kiss held at
   * 0.45 m forced to 0.5). Null (the default) keeps the old behaviour.
   */
  setBound(tag: string | null): void;
  /**
   * ONE HAND IN ONE HAND (walk-together law 8): on which of the body's own
   * sides its hand-in-hand partner stands - +1 the body's +X (R) side, -1 its
   * -X (L) side, 0 unknown. Only the NEAR hand reaches (handhold, seat_hands,
   * rest_hands); the far arm keeps the body's own sway. 0 (the default) keeps
   * the old two-handed reach, for a figure that cannot say.
   * `walk` (bugs-1124 L1): the partner walks abreast, hand in hand - the
   * handhold rig (and Pair_Handhold) stays on through a walk; false (the
   * default) drops it while walking, as a single-file doorway squeeze must.
   */
  setHoldSide(side: 1 | -1 | 0, walk?: boolean): void;
  /**
   * THE MANNER OF A KNEEL (db/pose_book.KNEEL_MANNERS): which hands a solo
   * kneel holds - null plain (on the thighs), 'pray', 'homage' (one knee).
   * Sticky: every server pose the tier applies sets it afresh; it is read
   * only while the body kneels, so a stand needs no clearing.
   */
  setKneelManner(m: string | null | undefined): void;
  /** The body's current heading (radians; forward = (sin, 0, cos)). */
  readonly yaw: number;
  readonly holdSide: 1 | -1 | 0;
  readonly holdWalk: boolean;
  /**
   * PLAYING or LISTENING (the Living Inn), layered over the held posture:
   * a player carries the instrument at the chest and plays it (the arms, a
   * sway, the bow or the stick moving); a listener turns the shoulders
   * toward `at` and sways or keeps time. Null puts the instrument away and
   * eases the body back to its pose. Idempotent: the same activity again
   * keeps the instrument it has. Figures only; a flame ignores it.
   */
  setActivity(a: BodyActivity | null): void;
  /**
   * A GLANCE (bystanders look up, 2026-11-02): the shoulders, and the head
   * that rides them, turn toward `at` for `holdMs`, then ease home. A TORSO
   * twist only: the root yaw, a held facing and a furnishing's facing are
   * never touched, so a seated body stays square to its bench and nothing
   * has to be restored afterwards. It layers over a listener's twist (the
   * two together never pass the twist limit) and over any emote. No-op on a
   * flame and on a body lying in the rest family. A newer glance replaces
   * an older one.
   */
  glance(at: Vector3, holdMs: number): void;
  /**
   * STEEL IN HAND (Epic B): a drawn blade carried at the sword side the way
   * an instrument is carried, swinging with the arm of a `strike`. Null
   * sheathes it (the mesh is disposed). Idempotent; figures only.
   */
  setBlade(kind: BladeKind | null): void;
  /** Steel in hand right now (setBlade). */
  readonly armed: boolean;
  /** The activity held now, or null — probes. */
  readonly activity: BodyActivity | null;
  /**
   * How UNKNOWN this soul is, 0..1. At 1 the cloth desaturates to its own
   * luminance and thins: a stranger, wearing no rank because you know of none.
   * Eased, so meeting someone is a dye bloom rather than a swap. Figures only.
   */
  setUnknown(v: number): void;
  /**
   * How far this soul is a SHAPE IN THE DARK, 0..1 (the room lighting epic):
   * at 1 the figure is near-black with a faint cool rim, and its mood aura is
   * put out — the player sees that someone stands there, not who, and not
   * how they feel. Eased over ~0.4 s. Figures only (a flame has no shape).
   */
  setShadow(v: number): void;
  /**
   * THE 3D PERSON (people-look P4; spikes/mannequin/gamemap/GAME_INTERFACE.md):
   * what the payload says of this soul's baked body (`body`, null = none will
   * come) and the facts its carriage is picked from. A ready body is fetched
   * and worn IN PLACE (the ghost burns out as the person burns in); a pending
   * one is polled for; new clothes keep the old body until the new is in.
   * A no-op until the kit's enablePeople(), and with the "3D people" setting
   * off. `cid` is the soul's id as the server knows it.
   */
  setBody(cid: string, body: BodyRef | null, facts?: CarriageFacts): void;
  /**
   * How far above its floor this wisp's anchor is parked, for a PERSON only
   * (the street parks anchors at ground + 1.1, the lord at + 1.2, and never
   * declares a kit-wide float, which would ground its ghosts). Null: the
   * kit's float, else 1.1.
   */
  setGroundOffset(m: number | null): void;
  /**
   * A FIGURE's own float above its floor, over the kit's (on-foot P2.2b, R-W2 #9): a corpse
   * lies ON the street, whose figures otherwise float (the street never declares a kit-wide
   * float - "Street figures keep FLOATING"). Null (the default): the kit's figureFloat, exactly
   * as before. Corpses only.
   */
  setFigureGround(m: number | null): void;
  /** Carry a swaddled babe visibly in arms (Contract C; null puts the babe down). */
  setCarriedInfant(info: InfantVisualInfo | null): void;
  dispose(): void;
}

interface LiveWisp {
  root: TransformNode;
  core: Mesh;
  halo: Mesh;
  anchor: Vector3;
  phase: number;
  scale: number;
  /** Halo plane was sized at birth; restyles scale it relative to that. */
  haloScale: number;
  /** Held-posture float bias (The Stage M4): current and eased-toward. */
  postureBias: number;
  /** Resting-pair separation, kept and eased across frames (see the de-overlap pass). */
  sepX: number;
  sepZ: number;
  postureTarget: number;
  baseScale: number;
  route: Vector3[] | null;
  routeSpeed: number;
  routeResolve: (() => void) | null;
  /** Seconds still to wait before the route starts (amble's stagger). */
  routeDelay: number;
  /** Destination and promise of the amble in flight (see Wisp.amble). */
  ambleGoal: Vector3 | null;
  amblePromise: Promise<void> | null;
  ambleToken: (() => void) | null;
  fade: { start: number; ms: number; resolve: () => void } | null;
  /** In-flight fade-IN (birth), the inverse of `fade`. */
  birth: { start: number; ms: number; resolve: () => void } | null;
  /** Owned (non-shared) materials, created lazily on first setMood, so the
   *  colour can be eased without disturbing other wisps' shared materials. */
  moodCore: StandardMaterial | null;
  moodHalo: StandardMaterial | null;
  /** Station dye, applied to the garment. Held on the wisp so a figure that
   *  forms later (flame → figure on meeting) is dressed correctly at birth. */
  cloth: Color3 | null;
  moodColor: Color3 | null;   // current displayed colour (eased)
  moodTarget: Color3 | null;  // colour being eased toward
  /** How this mood moves. Eased toward, like the colour — a mood swing that
   *  snapped the idle animation would read as a stutter. */
  motion: MoodMotion;
  motionTarget: MoodMotion;
  emote: { kind: string; start: number; ms: number } | null;
  // --- ghost figure form -----------------------------------------------
  form: WispForm;
  color: Color3;              // birth colour (mood easing starts from here)
  figure: Mesh | null;
  figureKey: string | null;
  ghostMat: ShaderMaterial | null;
  // --- pose rig (the body epic) -------------------------------------------
  rig: FigureRig | null;
  /** The landmarks the drop is measured from. Null until a figure exists. */
  built: BuiltFigure | null;
  /** Tracks the crown through every pose, for labels and bubbles. */
  head: TransformNode | null;
  /** Strangerhood, current and eased-toward. See Wisp.setUnknown. */
  unknown: number;
  unknownTarget: number;
  /** A shape in the dark, current and eased-toward. See Wisp.setShadow. */
  shadow: number;
  shadowTarget: number;
  /** The mood aura is put out while the soul is a shape (shadow > 0.5). */
  auraDark: boolean;
  /** The pose being held, and the one being changed TO. A change ramps the
   *  blend down to nothing first, so a soul rises out of one posture before
   *  folding into the next instead of morphing between them. */
  poseKind: PoseKind;
  poseNext: PoseKind | null;
  /** 0 = rest pose (standing), 1 = fully folded into poseKind. */
  poseBlend: number;
  /** World y of the surface being sat/lain on; null = the tier's own floor. */
  poseSurfaceY: number | null;
  /** Which way the furnishing wants the body turned; null = leave the yaw. */
  poseFace: number | null;
  torsoY: number;             // local halo height for the current form
  tipY: number;               // local hood-tip height (figure only)
  reform: { start: number; ms: number; resolve: () => void } | null;
  yaw: number;
  yawTarget: number | null;
  /** A facing face() asked for and holds over poseFace (Wisp.face). */
  faceHold: number | null;
  /** The hold this body is one half of (Wisp.setBound); null = none. */
  bound: string | null;
  /** Which side the hand-in-hand partner stands (Wisp.setHoldSide). */
  holdSide: 1 | -1 | 0;
  /** A solo kneel's hands (Wisp.setKneelManner). */
  kneelManner: KneelManner | null;
  /** Hand in hand kept through a walk (Wisp.setHoldSide's `walk`). */
  holdWalk: boolean;
  armL: Vector3;              // per-soul arm-pose uniforms (mutated in place)
  armR: Vector3;
  /** Playing / listening (Wisp.setActivity), the blend it rides in on, the
   *  instrument carried, its moving part's rest place, and a listener's
   *  eased shoulder turn. */
  activity: BodyActivity | null;
  actBlend: number;
  prop: InstrumentProp | null;
  propAnchor: TransformNode | null;
  propRest: Vector3;
  /** A drawn blade (Wisp.setBlade), placed every frame from the torso. */
  blade: { root: TransformNode; kind: BladeKind } | null;
  listenTwist: number;
  /** Wisp.glance: where the eyes went and until when (update's clock,
   *  seconds), and the eased shoulder turn it rides on. */
  glance: { x: number; z: number; until: number } | null;
  glanceTwist: number;
  /** In-flight blink (a world-tick move). See Wisp.blinkTo. */
  blink: {
    from: Vector3;
    to: Vector3;
    path: Vector3[];
    start: number;            // seconds, incl. the stagger delay
    ms: number;
    cut: boolean;             // has the hard position cut happened yet?
    resolve: () => void;
    promise: Promise<void>;
  } | null;
  // --- the 3D person (people-look P4) ----------------------------------------
  /** False once disposed or melted (a body still downloading must not land on it). */
  alive: boolean;
  /** The person worn over the hidden ghost, and the body key it was made from. */
  person: Person | null;
  personKey: string | null;
  /** The upgrade's burn: the ghost burns out as the person burns in. */
  personIn: { start: number; ms: number } | null;
  /** Wisp.setGroundOffset (persons only). */
  groundOffset: number | null;
  /** Wisp.setFigureGround (a figure's own float; corpses only). Null: the kit's figureFloat. */
  figureGround: number | null;
  /** The mood NAME last asked for (a person made later starts in it). */
  moodName: string | null;
  carriage: Carriage;
  /** What setBody last said, and this wisp's handle on the kit's people host. */
  bodyRef: BodyRef | null;
  slot: PersonSlot | null;
  /** Carried infant in arms (Wisp.setCarriedInfant, Babies Epic Contract C). */
  carriedInfant: InfantMeshHandle | null;
  carrySig: string;
  carryGen: number;
  carryActive: boolean;
}

// --- The Blink's timings. One place, so the feel is tuned from one place. ---
const BLINK_MS = 420;
/** Burn-out: the body dissolves along its noise field, rim going hot. */
const BLINK_BURN_MS = 120;
/** The hard cut. Before this the body is at `from`, after it at `to`. */
const BLINK_CUT_MS = 300;
/** Hot rim multiplier at full burn — the "bamf". */
const BLINK_RIM_HOT = 3.2;
/** A shuffle shorter than this is beneath theatre: just move. */
const BLINK_MIN_M = 0.35;
/** Amble (Wisp.amble): a stroll, the pulse a move should fit in, the hurry cap. */
const AMBLE_MPS = 1.4;
const AMBLE_WITHIN_S = 6;
const AMBLE_CAP_MPS = 4;
/** Anticipatory lean, metres backwards along the travel direction. */
const BLINK_LEAN_M = 0.12;

/** Droplet silhouette, base at y=0, tip at y≈0.74. */
const PROFILE: [number, number][] = [
  [0.0, 0.0],
  [0.1, 0.03],
  [0.16, 0.1],
  [0.185, 0.2],
  [0.17, 0.32],
  [0.13, 0.44],
  [0.08, 0.55],
  [0.035, 0.65],
  [0.0, 0.74],
];

/**
 * One spec per emote WORD — every word its own motion, composed from the
 * channels a robed, armless, four-boned spectre actually has: spine pitch
 * (bend/pulse), shoulder yaw (sway), root offsets (sink/lift/back/rock/
 * jolt/scale) and the cloak-arm swings. Words still cluster in families —
 * a chuckle is a small laugh — but no two rows are the same numbers, which
 * is the point of offering the model forty of them.
 *
 * `struck` and `flushed` are CLIENT-ONLY reaction specs (what a body does
 * when another body reaches it); they are not model vocabulary.
 */
interface EmoteSpec {
  ms?: number;                    // duration override (default 1200)
  bend?: number;                  // held spine pitch, rad (+folds, −recoils)
  pulse?: [number, number];       // |sin| spine pulses [amp, rate] — nods
  sway?: number;                  // held shoulder yaw
  swayOsc?: [number, number];     // shoulder yaw oscillation [amp, rate]
  sink?: number;                  // root down, enveloped
  lift?: number;                  // root up, enveloped
  back?: number;                  // root retreat (+) or press-in (−)
  scaleD?: number;                // scale delta, enveloped
  rock?: [number, number];        // lateral root oscillation [amp, rate]
  jolt?: [number, number];        // vertical |sin| bounces [amp, rate]
  arms?: [number, number, number, number]; // held [swingL, spreadL, swingR, spreadR]
  armOsc?: [number, number, number];       // swing wobble [ampL, ampR, rate]
  /** A whole-body TURN about the vertical, radians, eased in and out over
   *  the emote and landing exactly where it began (a full turn is 2*PI, and
   *  2*PI is no turn at all) — the dance's spin. One-shot, like every emote:
   *  it is never looped, and a body that ends it faces as it started. */
  turn?: number;
}

const EMOTE_SPECS: Record<string, EmoteSpec> = {
  // -- speech beats --------------------------------------------------------
  speak:   { arms: [0, 0, -0.275, -0.09] },
  talk:    { arms: [0, 0, -0.24, -0.08], armOsc: [0, 0.05, 5] },
  gesture: { arms: [-0.12, 0.06, -0.3, -0.1] },
  // -- bashful / tender ----------------------------------------------------
  shy:     { swayOsc: [0.05, 7], sink: 0.02, armOsc: [0.06, 0.05, 7] },
  coy:     { sway: 0.07, sink: 0.02, arms: [0.04, -0.04, 0.04, 0.04] },
  blush:   { sink: 0.03, sway: 0.04, scaleD: -0.02 },
  pout:    { bend: -0.05, arms: [0.09, -0.06, 0.09, 0.06], ms: 1400 },
  nervous: { swayOsc: [0.04, 9], rock: [0.01, 10] },
  fidget:  { armOsc: [0.06, 0.06, 13], swayOsc: [0.03, 12] },
  // -- fear / grief --------------------------------------------------------
  tremble: { rock: [0.013, 20], armOsc: [0.025, 0.025, 20] },
  shiver:  { rock: [0.01, 17], sink: 0.02, arms: [0.06, -0.05, 0.06, 0.05] },
  afraid:  { rock: [0.013, 14], back: 0.12, bend: -0.08 },
  weep:    { bend: 0.16, rock: [0.008, 15], sink: 0.05, ms: 1600 },
  sob:     { bend: 0.2, jolt: [0.018, 8], sink: 0.05, ms: 1600 },
  pale:    { scaleD: -0.05, rock: [0.005, 10] },
  sniff:   { bend: 0.06, jolt: [0.012, 5], ms: 900 },
  // -- mirth ----------------------------------------------------------------
  // JOLTS CUT TO A THIRD (bug inbox 10-29, "reaction emotes make them shake
  // SO violently"): the laugh bounced the whole body 10 cm at ~3.5 Hz. The
  // rocks were cut in 842faf82; the vertical jolts never were.
  laugh:   { jolt: [0.03, 11], pulse: [0.045, 11], armOsc: [0.07, 0.06, 11] },
  chuckle: { jolt: [0.018, 9], pulse: [0.035, 9] },
  giggle:  { jolt: [0.02, 14], swayOsc: [0.025, 14], ms: 1000 },
  grin:    { lift: 0.04, pulse: [0.03, 4], ms: 900 },
  smile:   { lift: 0.03, ms: 900 },
  // -- assent / dissent ------------------------------------------------------
  nod:     { pulse: [0.12, 9], ms: 900 },
  // A wink: no eyelids on a hooded figure, so a quick sly head-cock and a
  // small nod, read with the line it rides on (user, 2026-11-03).
  wink:    { sway: 0.08, pulse: [0.06, 10], ms: 800 },
  agree:   { pulse: [0.09, 6], ms: 1100 },
  shake:   { swayOsc: [0.035, 26], arms: [0, 0, -0.35, 0], armOsc: [0, 0.06, 10] },
  refuse:  { swayOsc: [0.07, 18], bend: -0.05, arms: [0, 0, -0.3, -0.05] },
  deny:    { swayOsc: [0.05, 22], back: 0.05 },
  // -- displeasure ------------------------------------------------------------
  frown:   { bend: 0.06, ms: 1000 },
  scowl:   { bend: 0.1, sway: 0.05, ms: 1400 },
  glare:   { bend: 0.12, ms: 1600 },             // leans IN, and holds
  stare:   { bend: 0.03, ms: 1800 },             // near-stillness, held
  bristle: { lift: 0.06, bend: -0.12, rock: [0.005, 15] },
  stomp:   { jolt: [0.12, 7], bend: 0.06, arms: [-0.1, 0.05, -0.1, -0.05], ms: 1400 },
  fume:    { rock: [0.008, 12], bend: 0.08, arms: [0.1, -0.08, 0.1, 0.08], ms: 1700 },
  // -- alarm -----------------------------------------------------------------
  flinch:  { back: 0.25, bend: -0.18, arms: [0.1, -0.1, 0.1, 0.1], ms: 800 },
  recoil:  { back: 0.35, bend: -0.25, arms: [0.1, -0.1, 0.1, 0.1] },
  wince:   { bend: 0.1, scaleD: -0.05, ms: 700 },
  gasp:    { lift: 0.06, bend: -0.12, arms: [0.1, -0.1, 0.1, 0.1], ms: 800 },
  startle: { back: 0.2, jolt: [0.06, 18], ms: 800 },
  // -- pride / spirits ---------------------------------------------------------
  proud:    { lift: 0.12, bend: -0.1, arms: [-0.175, 0.125, -0.175, -0.125] },
  brighten: { lift: 0.08, scaleD: 0.06 },
  beam:     { lift: 0.06, scaleD: 0.08 },
  perk:     { lift: 0.1, pulse: [0.04, 12], ms: 700 },
  rise:     { lift: 0.12, bend: -0.08 },
  stand:    { lift: 0.1 },
  // -- weariness / deference ---------------------------------------------------
  sigh:    { bend: 0.18, sink: 0.08, arms: [-0.15, 0.03, -0.15, -0.03], ms: 1500 },
  slump:   { bend: 0.28, sink: 0.12, arms: [-0.2, 0.03, -0.2, -0.03], ms: 1700 },
  wilt:    { bend: 0.24, sink: 0.1, scaleD: -0.04, ms: 1600 },
  weary:   { bend: 0.2, sink: 0.06, swayOsc: [0.02, 5], ms: 1600 },
  shrug:   { arms: [-0.05, 0.14, -0.05, -0.14], lift: 0.03, ms: 800 },
  sit:     { sink: 0.12 },
  kneel:   { sink: 0.14, bend: 0.1 },
  bow:     { bend: 0.55, sink: 0.03, arms: [-0.25, 0.03, -0.25, -0.03] },
  curtsey: { sink: 0.13, bend: 0.16, arms: [-0.06, 0.15, -0.06, -0.15] },
  curtsy:  { sink: 0.13, bend: 0.16, arms: [-0.06, 0.15, -0.06, -0.15] },
  gaze:    { bend: 0.03, ms: 1500 },
  // -- reaching another body (contact actors; the world stages the approach) --
  touch:   { arms: [0, 0, -0.4, -0.06], bend: 0.06, ms: 1300 },
  kiss:    { bend: 0.14, back: -0.06, arms: [0, 0, -0.3, -0.05], ms: 1200 },
  // A light kiss on the cheek (an NPC's `touch` act, do = peck): the kiss's
  // lean, shorter and lighter - never the polite default shimmer.
  peck:    { bend: 0.1, back: -0.04, arms: [0, 0, -0.2, -0.03], ms: 800 },
  stroke:  { arms: [0, 0, -0.38, -0.05], armOsc: [0, 0.06, 6], ms: 1600 },
  caress:  { arms: [0, 0, -0.38, -0.05], armOsc: [0, 0.05, 5], bend: 0.05,
             ms: 1700 },
  punch:   { back: -0.2, arms: [0, 0, -0.5, -0.02], bend: 0.08, ms: 600 },
  // ARM-WRESTLING (the bout, 2026-11-02): lean in, the sword arm raised and
  // forward to meet the other's, shaking with the push — held long enough to
  // read as a contest before the loser's slump. Works seated or standing.
  strain:  { bend: 0.24, back: -0.12, arms: [-0.18, 0.05, -0.75, -0.16], armOsc: [0.03, 0.07, 15],
             rock: [0.014, 16], sink: 0.03, ms: 2000 },
  slap:    { back: -0.12, arms: [0, 0, -0.45, -0.18], ms: 500 },
  shove:   { back: -0.16, arms: [-0.35, 0.08, -0.35, -0.08], ms: 600 },
  kick:    { back: -0.18, jolt: [0.08, 10], bend: -0.06, ms: 700 },
  push:    { back: -0.16, arms: [-0.35, 0.08, -0.35, -0.08], ms: 450 },
  // -- consented two-body deeds (the handshake epic: BOTH bodies play these,
  // the receiver mirrored at the stage offset) ------------------------------
  embrace: { bend: 0.1, back: -0.1, arms: [-0.5, -0.22, -0.5, 0.22], ms: 1800 },
  hug:     { bend: 0.1, back: -0.1, arms: [-0.5, -0.22, -0.5, 0.22], ms: 1800 },
  dance:   { swayOsc: [0.14, 3], arms: [-0.35, -0.3, -0.35, 0.3], lift: 0.03,
             ms: 2400 },
  arm:     { arms: [0, 0, -0.45, 0.3], ms: 1400 },
  // Hand taken in hand (the hold_hands verb; who-moves audit 2026-10-12): the
  // near hand reaches, a small bow of the head. Played once on arrival.
  hold_hands: { arms: [0, 0, -0.4, 0.25], bend: 0.04, ms: 1300 },
  // The dance's spin (bind variant `spin`): one full turn under the joined
  // hands, arm raised. Played once when the spin begins; never looped.
  spin:    { turn: Math.PI * 2, lift: 0.02, ms: 1500 },
  stretch: { lift: 0.05, back: -0.08, arms: [-0.6, -0.35, -0.6, 0.35],
             ms: 1600 },
  // -- being STRUCK (the one reaction the client plays on a receiver: impact
  // is physics, not consent — a tenderness is answered on the receiver's own
  // turn, with whatever word and gesture their model chooses) ----------------
  struck:  { back: 0.3, swayOsc: [0.12, 6], bend: -0.2, ms: 1500 },
  // -- THE FIGHT (Epic B; client-only, never model vocabulary) ---------------
  // A weapon swing: the whole sword side comes up and over, the body turns
  // into it and lunges — a punch's family, but bigger and slower.
  strike:  { back: -0.3, bend: 0.16, sway: -0.16, arms: [0.12, -0.06, -0.9, -0.28],
             armOsc: [0, 0.12, 4], ms: 750 },
  // Arms up before the face, weight back, a little crouch: held, not a beat.
  guard:   { back: 0.14, bend: -0.12, sink: 0.05, arms: [-0.5, 0.14, -0.5, -0.14],
             ms: 1300 },
  // A blow that lands hard: thrown back off the feet and reeling.
  stagger: { back: 0.48, bend: -0.3, sink: 0.07, rock: [0.03, 7], swayOsc: [0.2, 5],
             arms: [0.12, -0.16, 0.12, 0.16], ms: 1600 },
};
/** Unknown word: the old gentle pulse. */
const EMOTE_DEFAULT: EmoteSpec = { scaleD: 0.1 };

/** Global emote tempo: every duration stretches by this much. At 1x a
 *  gesture read as a twitch at play distance — a bow was finished before
 *  the eye arrived on it. Oscillation FREQUENCIES stay true (a tremble
 *  still trembles); only the envelope breathes longer. */
const EMOTE_TEMPO = 1.6;

function emoteSpec(kind: string): EmoteSpec {
  return EMOTE_SPECS[kind] ?? EMOTE_DEFAULT;
}

// Not player-beat vocabulary: the speech defaults, the reaction a body
// only earns by being struck, and the dance's spin (bind choreography).
// The fight's own three (Epic B) are the dice's, never the prose's: "I strike
// the table" in a typed beat must not swing a sword.
const NOT_A_BEAT = new Set(['speak', 'talk', 'gesture', 'struck', 'spin',
  'strike', 'guard', 'stagger']);

/** Strip [bracket] tokens from a line — the ONE copy of this regex (the
 *  composer epic): the transcript echo must never show raw brackets. */
export function stripBrackets(text: string): string {
  return text.replace(/\[([^\]]+)\]/g, '').replace(/\s{2,}/g, ' ').trim();
}

/** The first known emote word in a typed line's *beats* or [brackets] — so
 *  the PLAYER's own prose moves the player's own body. Word forms are
 *  peeled gently ("smiles" → smile, "gazes" → gaze). */
export function emoteWordIn(text: string): string | null {
  const beats = [...text.matchAll(/\*([^*]+)\*/g)].map((m) => m[1]).join(' ')
    + ' '
    + [...text.matchAll(/\[([^\]]+)\]/g)].map((m) => m[1]).join(' ');
  for (const raw of beats.toLowerCase().match(/[a-z]+/g) ?? []) {
    for (const w of [raw, raw.replace(/(?:es|s)$/, '')]) {
      if (w && !NOT_A_BEAT.has(w) && EMOTE_SPECS[w]) return w;
    }
  }
  return null;
}

/** Attack-and-fade envelope for the held gestures: rise over 0.45s,
 *  linear fade over the emote — a beat, not a pose change. */
function emoteEnv(el: number, dur: number): number {
  return Math.sin(Math.min(1, el / 0.45) * Math.PI * 0.5) * (1 - Math.min(1, el / dur));
}

/** The rig channels of an emote: `bend` pitches the spine (negative =
 *  straighten/recoil), `sway` turns the shoulders. This is what makes an
 *  emote a BODY event rather than a bob of the whole mesh — the skeleton
 *  acts, and the aura's mask follows the folding back, same law as the
 *  postures. */
function emoteRig(kind: string, el: number, dur: number): { bend: number; sway: number } {
  const s = emoteSpec(kind);
  const decay = 1 - Math.min(1, el / dur);
  const env = emoteEnv(el, dur);
  let bend = (s.bend ?? 0) * env;
  if (s.pulse) bend += Math.abs(Math.sin(el * s.pulse[1])) * s.pulse[0] * decay;
  let sway = (s.sway ?? 0) * env;
  if (s.swayOsc) sway += Math.sin(el * s.swayOsc[1]) * s.swayOsc[0] * decay;
  return { bend, sway };
}
/** The spin's turn at `el` seconds into an emote of `dur`: a smoothstep from
 *  0 to the spec's `turn`, so it starts and ends at rest. */
function emoteTurn(kind: string, el: number, dur: number): number {
  const t = emoteSpec(kind).turn;
  if (!t) return 0;
  const u = Math.min(1, Math.max(0, el / dur));
  return t * u * u * (3 - 2 * u);
}
interface EmoteMove {
  x: number; y: number; z: number; scale: number;
  /** The OSCILLATING half — a shudder, a sob's heave — kept apart from the
   *  held offsets so a body held by furniture can be damped without also
   *  flattening the lift, sink and lean that give the emote its shape. */
  oscX: number; oscY: number;
}
function emoteOffset(kind: string, el: number, dur: number): EmoteMove {
  const s = emoteSpec(kind);
  const decay = 1 - Math.min(1, el / dur); // oscillations fade over the emote
  const env = emoteEnv(el, dur);           // held offsets attack, then fade
  const y = (s.lift ?? 0) * env - (s.sink ?? 0) * env;
  const oscX = s.rock ? Math.sin(el * s.rock[1]) * s.rock[0] * decay : 0;
  const oscY = s.jolt ? Math.abs(Math.sin(el * s.jolt[1])) * s.jolt[0] * decay : 0;
  return {
    x: 0,
    y,
    z: -(s.back ?? 0) * env,
    scale: 1 + (s.scaleD ?? 0) * env,
    oscX,
    oscY,
  };
}

/**
 * The arm channel of an emote — additive (swing, spread) offsets for each
 * arm, layered over the idle sway. Sign conventions: swing + = backward,
 * − = forward/up; spread + = outward for the LEFT arm, − = outward for the
 * RIGHT. Gestures attack fast and decay with the emote so they read as a
 * beat, not a pose change.
 *
 * These angles now swing the CLOAK, not a sleeve tube — the figure has no
 * separate arms, and the cloth over the arms carries the `arm` attribute
 * instead. A whole garment moving is far more visible than a limb did, so the
 * amplitudes here are deliberately about half what they were when they drove
 * bare sleeves: the same numbers threw the cloak into a semaphore.
 */
function armGesture(kind: string, el: number, dur: number): [number, number, number, number] {
  const s = emoteSpec(kind);
  const decay = 1 - Math.min(1, el / dur);
  const hold = Math.sin(Math.min(1, el / 0.4) * Math.PI * 0.5) * decay;
  const a = s.arms ?? [0, 0, 0, 0];
  let swingL = a[0] * hold;
  let swingR = a[2] * hold;
  if (s.armOsc) {
    // Deliberately incommensurate phases (+0.6 on the right), so the two
    // sides never lock into symmetry — locked arms read as clockwork.
    swingL -= Math.abs(Math.sin(el * s.armOsc[2])) * s.armOsc[0] * decay;
    swingR -= Math.abs(Math.sin(el * s.armOsc[2] + 0.6)) * s.armOsc[1] * decay;
  }
  return [swingL, a[1] * hold, swingR, a[3] * hold];
}

export class WispKit {
  private readonly wisps: LiveWisp[] = [];
  /**
   * How far above its floor this tier parks a wisp's anchor, so a grounded
   * body can work out where the floor IS. InteriorTier's convention is 1.05,
   * hard-coded at some fifteen call sites; rather than chase all of them, the
   * tier declares the number once here. Null means the tier has not opted in
   * and nothing grounds — which is what keeps the outdoor tiers, with their
   * own float, exactly as they are.
   */
  private figureFloat: number | null = null;

  setFigureFloat(v: number | null): void {
    this.figureFloat = v;
  }
  private readonly coreMats = new Map<string, StandardMaterial>();
  private readonly haloMats = new Map<string, StandardMaterial>();
  private halo: DynamicTexture | null = null;
  private aura: HighlightLayer | null = null;
  private auraParked = false;
  private counter = 0;
  private lastT = 0;
  private nav: NavField | null = null;
  /** 0 = the world holds its breath, 1 = full idle life. Eased, never cut. */
  private stir = 1;
  private stirTarget = 1;
  /** The idle-animation clock. Advances only as fast as `stir` allows. */
  private lifeT = 0;
  /** Built on the first blink; one draw call for every streak in the room. */
  private trails: BlinkTrails | null = null;
  private blinkCount = 0;
  /** The 3D people's data path (render/people/host.ts); null until enablePeople. */
  private people: PeopleHost | null = null;

  /**
   * Let met souls wear their baked 3D bodies in this kit (people-look P4).
   * `base` is the backend's address (BackendAPI.base). A tier that never
   * calls it (the road, the intro) keeps every soul a ghost.
   */
  enablePeople(base: string): void {
    if (!this.people) this.people = new PeopleHost(this.scene, base);
  }

  get peopleHost(): PeopleHost | null { return this.people; }

  constructor(private readonly scene: Scene) {
    scene.onBeforeRenderObservable.add(() => this.update(performance.now() / 1000));
  }

  /** Inject the interior collision authority: every walkTo then routes around
   *  furniture and walls. Absent (settlement/overworld) → straight lines. */
  setNav(nav: NavField | null): void {
    this.nav = nav;
  }

  /**
   * How alive the idle world looks: 1 breathing, 0 holding its breath.
   *
   * Set to 0 whenever world time is not moving, so a stopped player sees a
   * genuinely still room. Eased over ~0.35s, so it is a held breath and not
   * a freeze-frame, and floored at a hair of drift so it never reads as a
   * crashed renderer.
   *
   * ONLY idle motion answers to this. Everything commanded keeps real time
   * and must always play out: fades and births and reforms, the route walk,
   * the yaw step, mood-colour easing, emotes, crowd avoidance and the
   * still-case de-overlap. Nothing outside this file is touched at all —
   * camera, cutaway, click marker, texture heal, GUI, the dialogue
   * typewriter and HUD easing all read performance.now() and stay live.
   *
   * Defaults to 1, and only the interior tier calls it, so the outdoor
   * tiers and the intro keep breathing exactly as they always have.
   */
  setStir(v: number): void {
    this.stirTarget = Math.max(0, Math.min(1, v));
  }

  /** The current eased stir — probes read this. */
  stirNow(): number {
    return this.stir;
  }

  /** How many souls are mid-blink right now. A probe hook. */
  blinksActive(): number {
    let n = 0;
    for (const w of this.wisps) if (w.blink) n++;
    return n;
  }

  /** Blinks begun since this kit was made. A probe hook: proves a repeated
   *  roster apply does NOT restart a blink that is already in flight. */
  blinksStarted(): number {
    return this.blinkCount;
  }

  /** Every visible soul's CURRENT body: the posed figure where one is worn,
   *  else the flame core. Never the invisible pick proxy, never the halo —
   *  this list is what the pixel picker draws to decide who a pixel is. */
  pickBodies(): AbstractMesh[] {
    const out: AbstractMesh[] = [];
    for (const w of this.wisps) {
      if (!w.root.isEnabled()) continue;
      out.push(w.person ? w.person.mesh : hasBody(w.form) && w.built ? w.built.mesh : w.core);
    }
    return out;
  }

  make(id: string, color: Color3, scale = 1, opts?: { form?: WispForm; params?: FigureParams }): Wisp {
    const scene = this.scene;
    const root = new TransformNode(`wisp:${id}`, scene);

    const core = MeshBuilder.CreateLathe(
      `wisp:${id}:core`,
      { shape: PROFILE.map(([r, y]) => new Vector3(r, y, 0)), tessellation: 10, cap: Mesh.CAP_START },
      scene,
    );
    core.material = this.coreMat(color);
    core.parent = root;
    core.scaling.setAll(scale);
    core.isPickable = false;

    const halo = MeshBuilder.CreatePlane(`wisp:${id}:halo`, { size: 1.15 * scale }, scene);
    halo.material = this.haloMat(color);
    halo.billboardMode = Mesh.BILLBOARDMODE_ALL;
    halo.parent = root;
    halo.position.y = 0.37 * scale;
    halo.isPickable = false;

    // Invisible pick proxy: the flame core is ~0.4u wide, far too fiddly a
    // click target. visibility=0 skips rendering but keeps scene.pick hits.
    // A body-sized column, not a 2.2u sphere: souls stand 0.75u apart, so a
    // 1.1u radius reached into the neighbour and over the bed beside her.
    const pick = MeshBuilder.CreateCylinder(
      `wisp:${id}:pick`,
      { height: 1.6 * scale, diameter: 0.7 * scale, tessellation: 8 },
      scene,
    );
    pick.parent = root;
    pick.position.y = 0.5 * scale;
    pick.visibility = 0;
    pick.isPickable = false;

    const wisp: LiveWisp = {
      root,
      core,
      halo,
      anchor: root.position.clone(),
      phase: this.counter++ * 1.73,
      scale,
      haloScale: 1,
      postureBias: 0,
      sepX: 0,
      sepZ: 0,
      postureTarget: 0,
      rig: null,
      built: null,
      head: null,
      unknown: 0,
      unknownTarget: 0,
      shadow: 0,
      shadowTarget: 0,
      auraDark: false,
      poseKind: 'stand',
      poseNext: null,
      poseBlend: 0,
      poseSurfaceY: null,
      poseFace: null,
      baseScale: scale,
      route: null,
      routeSpeed: 2.2,
      routeResolve: null,
      routeDelay: 0,
      ambleGoal: null,
      amblePromise: null,
      ambleToken: null,
      fade: null,
      birth: null,
      cloth: null,
      moodCore: null,
      moodHalo: null,
      motion: { ...CALM_MOTION },
      motionTarget: CALM_MOTION,
      moodColor: null,
      moodTarget: null,
      emote: null,
      form: 'flame',
      color: color.clone(),
      figure: null,
      figureKey: null,
      ghostMat: null,
      torsoY: 0.37,
      tipY: 0.74,
      reform: null,
      yaw: 0,
      yawTarget: null,
      faceHold: null,
      bound: null,
      holdSide: 0,
      kneelManner: null,
      holdWalk: false,
      armL: new Vector3(),
      armR: new Vector3(),
      activity: null,
      actBlend: 0,
      prop: null,
      propAnchor: null,
      propRest: new Vector3(),
      blade: null,
      listenTwist: 0,
      glance: null,
      glanceTwist: 0,
      blink: null,
      alive: true,
      person: null,
      personKey: null,
      personIn: null,
      groundOffset: null,
      figureGround: null,
      moodName: null,
      carriage: 'CommonMan',
      bodyRef: null,
      slot: null,
      carriedInfant: null,
      carrySig: '',
      carryGen: 0,
      carryActive: false,
    };
    this.wisps.push(wisp);
    // PROBES ONLY (room-entry-stability.spec): where the body is PLACED and
    // how it is held, without the idle drift and breath the root carries.
    // Read-only; nothing in the game reads it.
    root.metadata = {
      wispProbe: () => ({
        x: wisp.anchor.x, y: wisp.anchor.y, z: wisp.anchor.z,
        yaw: wisp.yaw, pose: wisp.poseKind, blend: wisp.poseBlend,
        bias: wisp.postureBias, enabled: root.isEnabled(),
        // the Living Inn: playing / listening, and a listener's shoulder turn
        activity: wisp.activity?.kind ?? null,
        instrument: wisp.activity?.kind === 'play' ? wisp.activity.instrument : null,
        style: wisp.activity?.kind === 'listen' ? wisp.activity.style : null,
        twist: Math.round(wisp.listenTwist * 100) / 100,
        // a bystander's glance (Wisp.glance): its shoulder turn right now
        glance: Math.round(wisp.glanceTwist * 100) / 100,
      }),
    };

    // Acquainted from birth: wear the figure straight away, no theater.
    if (hasBody(opts?.form)) {
      // (a person is only ever worn later, over this ghost: setBody)
      this.attachFigure(wisp, id, opts?.params ?? DEFAULT_FIGURE);
      core.visibility = 0;
      wisp.form = 'figure';
    }

    const handle: Wisp = {
      root,
      core,
      anchor: wisp.anchor,
      setPickMetadata: (md: unknown) => {
        // THE CROWN TRAVELS WITH THE METADATA.
        //
        // Whoever picks this body gets a way to find the top of its head, so a
        // floating name can hang where the face does instead of off the pick
        // box — which is a fixed 1.2m collar and reads as the WAIST once the
        // camera is close. A live accessor, not a captured node: `head` is
        // rebuilt whenever a wisp reforms, and a stale reference would pin the
        // name to a body that no longer exists.
        const tagged =
          md && typeof md === 'object'
            ? { ...(md as object), crown: () => wisp.head ?? core }
            : md;
        core.metadata = tagged;
        pick.metadata = tagged;
        // The posed body answers the pixel pick, so it needs the same tag —
        // but isPickable STAYS false: its bounding box is the REST pose, so
        // the CPU ray must go on ignoring it.
        if (wisp.built) wisp.built.mesh.metadata = tagged;
        if (wisp.person) wisp.person.mesh.metadata = tagged;
        core.isPickable = true;
        pick.isPickable = true;
      },
      setAnchor: (p: Vector3) => {
        wisp.route = null;
        wisp.routeResolve?.();
        wisp.routeResolve = null;
        wisp.anchor.copyFrom(p);
        root.position.copyFrom(p);
      },
      setRouteSpeed: (speed: number) => {
        if (speed > 0) wisp.routeSpeed = speed;
      },
      reroute: (waypoints: Vector3[]) => {
        if (!wisp.route?.length) return;
        const target = wisp.route[wisp.route.length - 1];
        wisp.route = [...waypoints.map((v) => v.clone()), target];
      },
      endRoute: (opts?: { inPlace?: boolean }) => {
        const dest = !opts?.inPlace && wisp.route?.length
          ? wisp.route[wisp.route.length - 1]
          : null;
        wisp.route = null;
        if (dest) {
          wisp.anchor.copyFrom(dest);
          root.position.copyFrom(dest);
        } else if (opts?.inPlace && !posePlanted(wisp.poseKind) && wisp.poseNext === null
            && wisp.poseSurfaceY === null && this.nav?.isObstacleClear && this.nav.nearestFree
            && !this.nav.inDoorway?.(wisp.anchor) && !this.nav.isObstacleClear(wisp.anchor, 0.14)) {
          const free = this.nav.nearestFree(wisp.anchor, 1.5);
          if (free && Math.hypot(free.x - wisp.anchor.x, free.z - wisp.anchor.z) <= 1.2) {
            wisp.anchor.copyFrom(free);
            root.position.copyFrom(free);
          }
        }
        wisp.routeResolve?.();
        wisp.routeResolve = null;
      },
      walkTo: (target: Vector3, opts?: { speed?: number; waypoints?: Vector3[]; roomId?: string }) =>
        new Promise<void>((resolve) => {
          wisp.routeResolve?.(); // pre-empt an unfinished walk
          wisp.routeDelay = 0;
          // A body that walks off has stopped facing whatever it faced.
          wisp.faceHold = null;
          // A walking body stands up out of whatever chair, bed or prie-dieu
          // it was holding — riders stay in the saddle. Without this, a seated
          // NPC arriving at the player renders seated in mid-air at the old
          // chair height.
          // Hand in hand walking abreast keeps its rig (bugs-1124 L1).
          const handWalk = wisp.holdWalk && wisp.poseKind === 'handhold' && wisp.poseSurfaceY === null;
          if (wisp.poseKind !== 'ride' && !handWalk
              && (wisp.poseKind !== 'stand' || wisp.poseSurfaceY !== null)) {
            handle.setPosture('stand');
          }
          if (!root.isEnabled()) {
            // A hidden wisp never advances its route (update() skips
            // disabled roots) — a walk awaited on one would hang forever.
            // Arrive instantly instead; the walk was invisible anyway.
            if (wisp.poseKind !== 'ride') {
              wisp.poseKind = 'stand';
              wisp.poseNext = null;
              wisp.poseBlend = 1;
              wisp.poseSurfaceY = null;
              wisp.poseFace = null;
            }
            wisp.route = null;
            wisp.routeResolve = null;
            wisp.anchor.copyFrom(target);
            root.position.copyFrom(target);
            resolve();
            return;
          }
          const raw = [...(opts?.waypoints ?? []), target].map((v) => v.clone());
          // Route around furniture and walls when a nav is present (interior);
          // otherwise the raw waypoints are the path, exactly as before.
          wisp.route = this.nav ? this.nav.refine(wisp.anchor, raw, opts?.roomId) : raw;
          wisp.routeSpeed = opts?.speed ?? 2.2;
          wisp.routeResolve = resolve;
        }),
      amble: (target: Vector3, o?: { waypoints?: Vector3[]; delayMs?: number; pace?: number }) => {
        // Same destination, already under way (or waiting out its stagger)?
        // Do NOT restart: placeLive runs twice within 150ms.
        if (
          wisp.ambleGoal && wisp.amblePromise && wisp.ambleToken
          && wisp.routeResolve === wisp.ambleToken
          && Vector3.DistanceSquared(wisp.ambleGoal, target) < 0.0025
        ) {
          return wisp.amblePromise;
        }
        // Hurry: span over the straight legs, scaled to one pulse, bounded.
        let span = 0;
        let at = wisp.anchor;
        for (const p of [...(o?.waypoints ?? []), target]) {
          span += Math.hypot(p.x - at.x, p.z - at.z);
          at = p;
        }
        // The cap bounds a HURRY, never the player's own pace: an escort walking
        // beside a hastening lord keeps his speed, uncapped, as before amble.
        const speed = Math.max(o?.pace ?? 0,
          Math.min(AMBLE_CAP_MPS, Math.max(AMBLE_MPS, span / AMBLE_WITHIN_S)));
        const promise = handle.walkTo(target, { speed, waypoints: o?.waypoints });
        // walkTo has just installed its resolver (or arrived at once if the
        // wisp is hidden, in which case routeResolve is null and nothing is
        // left to be idempotent about).
        wisp.ambleGoal = target.clone();
        wisp.amblePromise = promise;
        wisp.ambleToken = wisp.routeResolve;
        wisp.routeDelay = wisp.route && o?.delayMs ? o.delayMs / 1000 : 0;
        return promise;
      },
      blinkTo: (target: Vector3, o?: { path?: Vector3[]; ms?: number; delayMs?: number }) => {
        // Same destination, already in flight? Do NOT restart. placeLive can
        // run twice within 150ms (the sovereign:time debounce plus a pulse
        // refresh) and a restart would double-smear the whole room. This
        // guard is the single highest-risk thing in the feature.
        if (wisp.blink && Vector3.DistanceSquared(wisp.blink.to, target) < 0.0025) {
          return wisp.blink.promise;
        }
        const from = wisp.blink && !wisp.blink.cut
          ? wisp.blink.from.clone()      // re-aim from where the body still IS
          : wisp.anchor.clone();
        wisp.faceHold = null;            // moved on: the held facing lapses
        // A hidden wisp never advances (update() skips disabled roots), and a
        // shuffle too short to read is not worth theatre: cut and be done.
        const far = Vector3.Distance(from, target) >= BLINK_MIN_M;
        if (!root.isEnabled() || !far) {
          wisp.blink?.resolve();
          wisp.blink = null;
          wisp.route = null;
          wisp.routeResolve?.();
          wisp.routeResolve = null;
          wisp.anchor.copyFrom(target);
          root.position.copyFrom(target);
          return Promise.resolve();
        }
        wisp.blink?.resolve();          // a different destination pre-empts
        wisp.route = null;             // a blink is not a walk
        wisp.routeResolve?.();
        wisp.routeResolve = null;
        let settle: () => void = () => undefined;
        const promise = new Promise<void>((res) => {
          settle = res;
        });
        const path = (o?.path && o.path.length > 0
          ? [from, ...o.path.map((v) => v.clone())]
          : [from, target.clone()]);
        // Drop a duplicated first point if the caller's path already began
        // where we stand, or the ribbon starts with a zero-length segment.
        if (path.length > 2 && Vector3.DistanceSquared(path[0], path[1]) < 1e-6) {
          path.splice(1, 1);
        }
        this.blinkCount++;
        wisp.blink = {
          from,
          to: target.clone(),
          path,
          start: performance.now() / 1000 + (o?.delayMs ?? 0) / 1000,
          ms: o?.ms ?? BLINK_MS,
          cut: false,
          resolve: settle,
          promise,
        };
        return promise;
      },
      setEnabled: (v: boolean) => {
        // A body hidden MID-WALK never advances again (update() skips disabled roots), so its walk
        // would hang every await on it - the same law walkTo keeps for a hidden body: it arrives.
        if (!v && wisp.routeResolve) {
          if (wisp.route?.length) {
            wisp.anchor.copyFrom(wisp.route[wisp.route.length - 1]);
            root.position.copyFrom(wisp.anchor);
          }
          wisp.route = null;
          const done = wisp.routeResolve;
          wisp.routeResolve = null;
          done();
        }
        root.setEnabled(v);
      },
      setStyle: (c: Color3, s?: number) => {
        // Instant swap. Skipped once the wisp owns mood materials/easing
        // (setMood drives colour then); scale still applies.
        wisp.color = c.clone();
        if (hasBody(wisp.form)) {
          if (!wisp.moodTarget) wisp.ghostMat?.setColor3('uMood', c);
          if (!wisp.moodHalo) halo.material = this.haloMat(c);
        } else if (!wisp.moodCore) {
          core.material = this.coreMat(c);
          halo.material = this.haloMat(c);
        }
        if (s !== undefined && s > 0) {
          wisp.scale = s;
          wisp.haloScale = s / wisp.baseScale;
          halo.position.y = (hasBody(wisp.form) ? wisp.torsoY : 0.37) * s;
        }
      },
      setScale: (s: number) => {
        if (s > 0) {
          wisp.scale = s;
          wisp.haloScale = s / wisp.baseScale;
          halo.position.y = (hasBody(wisp.form) ? wisp.torsoY : 0.37) * s;
        }
      },
      setMood: (c: Color3, mood?: string | null) => {
        wisp.motionTarget = moodMotion(mood);
        wisp.moodName = mood ?? null;
        wisp.person?.setMood(mood);
        if (hasBody(wisp.form)) {
          // The figure's colour is a shader uniform; only the halo billboard
          // needs an owned material to ease along with it.
          if (!wisp.moodHalo) {
            wisp.moodHalo = this.ownedHaloMat(id, wisp.color);
            halo.material = wisp.moodHalo;
          }
          if (!wisp.moodColor) wisp.moodColor = wisp.color.clone();
          wisp.moodTarget = c.clone();
          return;
        }
        if (!wisp.moodCore) {
          // First mood: owned materials we can ease. BUILT, not cloned — a
          // cloned halo lost its gradient and became a solid rectangle.
          wisp.moodCore = this.ownedCoreMat(id, wisp.color);
          wisp.moodHalo = this.ownedHaloMat(id, wisp.color);
          core.material = wisp.moodCore;
          halo.material = wisp.moodHalo;
          wisp.moodColor = wisp.moodCore.emissiveColor.clone();
        }
        wisp.moodTarget = c.clone();
      },
      setStation: (c: Color3) => {
        wisp.cloth = c.clone();
        wisp.ghostMat?.setColor3('uCloth', wisp.cloth);
      },
      playEmote: (kind: string, partner = false) => {
        const k = (kind || '').toLowerCase();
        // Each word carries its own tempo — a slap is quicker than a slump
        // — all stretched by the global EMOTE_TEMPO.
        wisp.emote = { kind: k, start: performance.now() / 1000,
                       ms: Math.round((emoteSpec(k).ms ?? 1200) * EMOTE_TEMPO) };
        // a person plays the emote table's clip instead (a face id plays nothing);
        // the ghost's own emote still runs on the hidden ghost (a blade's swing rides it)
        wisp.person?.emote(k, partner);
      },
      setPosture: (kind: PoseKind, contact?: { surfaceY?: number; faceYaw?: number }) => {
        // The contact can be refreshed under a held pose (the roster re-reads
        // it every pulse) without restarting the settle.
        const nextFace = contact?.faceYaw ?? null;
        // A CHANGE of posture (or of the furnishing's facing) ends a held
        // face(); a repeat of the same one keeps it (Wisp.face).
        if (kind !== (wisp.poseNext ?? wisp.poseKind) || nextFace !== wisp.poseFace) {
          wisp.faceHold = null;
        }
        wisp.poseSurfaceY = contact?.surfaceY ?? null;
        wisp.poseFace = nextFace;
        if (kind !== wisp.poseKind) wisp.poseNext = kind;
        else wisp.poseNext = null;
        // The legacy float, kept exactly as it was so GROUND_FIGURES is a true
        // one-word revert rather than a rewrite.
        const fam = poseFamily(kind);
        wisp.postureTarget =
          fam === 'rest' ? -0.62 : fam === 'seat' ? -0.35 : fam === 'kneel' ? -0.45 : 0;
        // THE PICK LIES WITH THE BODY (w3 review carbon-C23): an upright column over a lying
        // body caught clicks on the air above it and missed the body. Lying, the column is laid
        // along the body - the root turns to its faceYaw, the body pitched about the pelvis
        // (head toward -Z, pose.ts PoseRig.pitch) - at the pelvis height; rising, it stands again.
        // Still invisible, its metadata untouched.
        if (fam === 'rest' && hasBody(wisp.form)) {
          const b = wisp.built;
          const hipY = b ? b.hipY : 0.5;
          const H = b ? b.H : 1.6;
          pick.rotation.x = Math.PI / 2;
          pick.position.set(0, hipY * wisp.scale, (hipY - H / 2) * wisp.scale);
        } else {
          pick.rotation.x = 0;
          pick.position.set(0, 0.5 * scale, 0);
        }
      },
      settleNow: () => {
        // Whatever was carrying the body somewhere ends AT its destination.
        if (wisp.route?.length) wisp.anchor.copyFrom(wisp.route[wisp.route.length - 1]);
        wisp.route = null;
        wisp.routeResolve?.();
        wisp.routeResolve = null;
        if (wisp.blink) {
          wisp.anchor.copyFrom(wisp.blink.to);
          if (hasBody(wisp.form) && wisp.ghostMat) {
            wisp.ghostMat.setFloat('uDissolve', 0);
            wisp.ghostMat.setFloat('uRimBoost', 1);
          } else {
            core.visibility = 1;
          }
          halo.visibility = hasBody(wisp.form) ? FIGURE_HALO : 1;
          const done = wisp.blink.resolve;
          wisp.blink = null;
          done();
        }
        // Fully folded into the posture asked for — no ramp down, no ramp up.
        if (wisp.poseNext !== null) {
          wisp.poseKind = wisp.poseNext;
          wisp.poseNext = null;
        }
        wisp.poseBlend = 1;
        // Turned, not turning.
        const want = wisp.faceHold ?? wisp.poseFace;
        if (want !== null) wisp.yaw = want;
        wisp.yawTarget = null;
        root.rotation.y = wisp.yaw;
        // The rig at full blend NOW, and the crown with it, so the first
        // frame drawn is the settled body (update() would only reach it on
        // the next frame — one frame of a standing body in a chair).
        wisp.rig?.apply(wisp.poseKind, 1);
        if (wisp.head && wisp.rig) {
          wisp.rig.crown(_crownScratch);
          wisp.head.position.set(
            _crownScratch.x * wisp.scale,
            _crownScratch.y * wisp.scale,
            _crownScratch.z * wisp.scale,
          );
        }
        // Set down on what it touches: update()'s contact expression at pb = 1.
        const fo = wisp.figureGround ?? this.figureFloat;
        const floorY = fo === null ? null : wisp.anchor.y - fo;
        if (GROUND_FIGURES && wisp.built && hasBody(wisp.form) && floorY !== null) {
          const y1 = (wisp.poseSurfaceY ?? floorY)
            - contactLocalY(wisp.poseKind, wisp.built) * wisp.scale;
          wisp.postureBias = y1 - wisp.anchor.y;
        } else {
          wisp.postureBias = wisp.postureTarget;
        }
        root.position.set(wisp.anchor.x, wisp.anchor.y + wisp.postureBias, wisp.anchor.z);
        // the person jumps straight into its held clip and place, as the ghost did
        wisp.person?.snap();
      },
      get postureState() {
        return {
          kind: wisp.poseNext ?? wisp.poseKind,
          surfaceY: wisp.poseSurfaceY,
          faceYaw: wisp.poseFace,
        };
      },
      get head() {
        return wisp.head;
      },
      get route() {
        return wisp.route;
      },
      get routeSpeed() {
        return wisp.routeSpeed;
      },
      get pose() {
        return wisp.poseKind;
      },
      get heightM() {
        return (wisp.built?.H ?? 0) * wisp.scale;
      },
      get front() {
        return wisp.person?.front ?? null;
      },
      setUnknown: (v: number) => {
        wisp.unknownTarget = Math.min(1, Math.max(0, v));
      },
      setShadow: (v: number) => {
        wisp.shadowTarget = Math.min(1, Math.max(0, v));
      },
      dissolve: (ms = 900) =>
        new Promise<void>((resolve) => {
          if (wisp.fade) {
            resolve();
            return;
          }
          if (!root.isEnabled()) {
            // Never visible: nothing to melt. Dispose straight away.
            wisp.alive = false;
            wisp.routeResolve?.();
            wisp.reform?.resolve();
            wisp.reform = null;
            this.releaseFigure(wisp);
            const i = this.wisps.indexOf(wisp);
            if (i >= 0) this.wisps.splice(i, 1);
            root.dispose(false, false);
            resolve();
            return;
          }
          // A dissolve pre-empts an in-flight reform: settle the reform's
          // promise and let the burn take it from wherever it stands.
          wisp.reform?.resolve();
          wisp.reform = null;
          wisp.route = null;
          wisp.routeResolve?.();
          wisp.routeResolve = null;
          wisp.birth?.resolve(); // the melt claims the visibility channel
          wisp.birth = null;
          wisp.fade = { start: performance.now() / 1000, ms, resolve };
        }),
      fadeIn: (ms = 450) =>
        new Promise<void>((resolve) => {
          // A hidden wisp fades on its next enable — pointless here; and a
          // dissolve/reform owns the visibility channel already.
          if (wisp.fade || wisp.reform || !root.isEnabled()) {
            resolve();
            return;
          }
          if (hasBody(wisp.form)) {
            wisp.ghostMat?.setFloat('uDissolve', 1);
            halo.visibility = 0;
          } else {
            core.visibility = 0;
            halo.visibility = 0;
          }
          wisp.birth?.resolve(); // pre-empt a stacked fade-in
          wisp.birth = { start: performance.now() / 1000, ms, resolve };
        }),
      get form() {
        return wisp.form;
      },
      setForm: (form: WispForm, o?: { params?: FigureParams; reform?: boolean; ghost?: boolean }) =>
        new Promise<void>((resolve) => {
          // A PERSON is never turned back into its ghost except outright (the
          // setting going off): the tiers send setForm('figure') to anything
          // that is not a ghost, and a pose must never cost a body.
          if (wisp.form === 'person') {
            if (form === 'figure' && o?.ghost) this.unwearPerson(wisp);
            resolve();
            return;
          }
          if (form === 'person') {
            // only a body the host has fetched can be worn: ask it again
            if (wisp.slot && this.people) this.people.want(wisp.slot, wisp.bodyRef);
            resolve();
            return;
          }
          // Rebuild an existing ghost figure in place when real physique/sex/age
          // arrives late (e.g. promoted through-door wisp before preload had figure).
          if (form === 'figure' && wisp.form === 'figure' && !wisp.fade && !wisp.reform && o?.params) {
            if (figureKey(o.params) !== wisp.figureKey) {
              this.rebuildFigure(wisp, id, o.params);
            }
            resolve();
            return;
          }
          // Only flame→figure exists; everything else settles immediately.
          if (form !== 'figure' || wisp.form === 'figure' || wisp.fade) {
            if (wisp.reform) {
              // Re-entrant call while reforming: piggyback on the in-flight run.
              const prev = wisp.reform.resolve;
              wisp.reform.resolve = () => {
                prev();
                resolve();
              };
              return;
            }
            resolve();
            return;
          }
          this.attachFigure(wisp, id, o?.params ?? DEFAULT_FIGURE);
          wisp.form = 'figure';
          wisp.birth?.resolve(); // the reform's burn-in owns visibility now
          wisp.birth = null;
          if (o?.reform && root.isEnabled()) {
            // Staged: the flame draws upward and gutters out while the figure
            // burns in along its noise field. update() runs the clock.
            wisp.ghostMat?.setFloat('uDissolve', 1);
            wisp.reform = { start: performance.now() / 1000, ms: 1400, resolve };
          } else {
            core.visibility = 0;
            resolve();
          }
        }),
      setBound: (tag: string | null) => {
        wisp.bound = tag;
      },
      setHoldSide: (side: 1 | -1 | 0, walk = false) => {
        wisp.holdSide = side;
        wisp.holdWalk = walk && side !== 0;
      },
      setKneelManner: (m: string | null | undefined) => {
        wisp.kneelManner = m === 'pray' || m === 'homage' ? m : null;
      },
      get yaw() {
        return wisp.yaw;
      },
      get holdSide() {
        return wisp.holdSide;
      },
      get holdWalk() {
        return wisp.holdWalk;
      },
      setActivity: (a: BodyActivity | null) => this.setActivity(wisp, id, a),
      setBlade: (kind: BladeKind | null) => this.setBlade(wisp, id, kind),
      glance: (at: Vector3, holdMs: number) => {
        if (!hasBody(wisp.form)) return;
        if (poseFamily(wisp.poseNext ?? wisp.poseKind) === 'rest') return;
        wisp.glance = { x: at.x, z: at.z, until: performance.now() / 1000 + Math.max(0, holdMs) / 1000 };
      },
      get activity() {
        return wisp.activity;
      },
      get armed() {
        return wisp.blade !== null;
      },
      face: (p: Vector3) => {
        if (!hasBody(wisp.form)) return;
        // A LYING BODY'S HEADING IS ITS CONTACT'S (the bed's yaw; the head lies
        // along local -Z). A yaw toward a point swung a body on a bed ~90 degrees
        // off it, perpendicular to the mattress and floating off its edge (the
        // 2026-10-07 playtest: a parley turn's "face the speaker"). Facing for
        // a lying body is a ROLL (side_r / side_l), decided by the tier, never
        // a yaw. A later stand clears any hold in setPosture, so this stays safe.
        if (poseFamily(wisp.poseNext ?? wisp.poseKind) === 'rest') return;
        const dx = p.x - wisp.anchor.x;
        const dz = p.z - wisp.anchor.z;
        if (dx * dx + dz * dz > 1e-6) {
          wisp.faceHold = Math.atan2(dx, dz);
          wisp.yawTarget = wisp.faceHold;
        }
      },
      clearFace: () => {
        wisp.faceHold = null;
      },
      setBody: (cid: string, body: BodyRef | null, facts?: CarriageFacts) => {
        if (facts) {
          wisp.carriage = carriageOf(facts);
          if (wisp.person) wisp.person.carriage = wisp.carriage;
        }
        if (!this.people || !cid) return;
        // body: null keeps a worn person (the host leaves it); a ghost stays a ghost
        if (body || !wisp.person) wisp.bodyRef = body;
        wisp.slot ??= {
          cid,
          alive: () => wisp.alive,
          visible: () => root.isEnabled(),
          carriage: () => wisp.carriage,
          wornKey: () => wisp.personKey,
          wear: (key: string, c: AssetContainer) => this.wearPerson(wisp, id, key, c),
          unwear: () => this.unwearPerson(wisp),
        };
        this.people.want(wisp.slot, body);
      },
      setGroundOffset: (m: number | null) => {
        wisp.groundOffset = m;
      },
      setFigureGround: (m: number | null) => {
        wisp.figureGround = m;
      },
      setCarriedInfant: (info: InfantVisualInfo | null) => {
        this.setCarriedInfant(wisp, info);
      },
      dispose: () => {
        wisp.alive = false;
        wisp.carryGen++;
        wisp.carryActive = false;
        wisp.carriedInfant?.dispose();
        wisp.carriedInfant = null;
        if (wisp.slot) this.people?.forget(wisp.slot);
        wisp.routeResolve?.();
        wisp.fade?.resolve();
        wisp.birth?.resolve();
        wisp.reform?.resolve();
        this.releaseFigure(wisp);
        const i = this.wisps.indexOf(wisp);
        if (i >= 0) this.wisps.splice(i, 1);
        root.dispose(false, false);
      },
    };
    return handle;
  }

  /** Hang the ghost figure under a wisp's root (idempotent). The flame core
   *  stays alive at visibility 0 — labels/bubbles/debug anchor to it. */
  private attachFigure(w: LiveWisp, id: string, params: FigureParams): void {
    if (w.figure) return;
    const built = makeFigureMesh(this.scene, `wisp:${id}:figure`, params);
    const mesh = built.mesh;
    mesh.parent = w.root;
    mesh.scaling.setAll(w.scale);
    // Bodies sort among themselves by depth; every additive halo composites
    // after them (stable, never flips against its own figure).
    mesh.alphaIndex = 1;
    w.halo.alphaIndex = 2;

    const mat = createGhostMaterial(this.scene, `mat:ghost:${id}`);
    mat.setFloat('uPhase', w.phase);
    mat.setFloat('uSeed', (w.phase * 13.37) % 10);
    mat.setFloat('uHeight', built.tipY);
    mat.setVector3('uShoulderL', built.shoulderL);
    mat.setVector3('uShoulderR', built.shoulderR);
    mat.setVector3('uArmL', w.armL);
    mat.setVector3('uArmR', w.armR);
    mat.setColor3('uMood', (w.moodColor ?? w.color).clone());
    mat.setFloat('uUnknown', w.unknown);
    mat.setFloat('uShadow', w.shadow);
    if (w.cloth) mat.setColor3('uCloth', w.cloth);
    mesh.material = mat;

    // Stand this soul in the same light as the ground under them. Without
    // it the world gains a sun and the people keep their old flat shading,
    // which reads as figures pasted onto a photograph — and it is the whole
    // reason the light uniforms were landed inert ahead of the sun.
    atmosphereOf(this.scene)?.bind(mat);

    w.figure = mesh;
    w.figureKey = figureKey(params);
    w.ghostMat = mat;
    w.torsoY = built.torsoY;
    w.tipY = built.tipY;
    // The pose rig, and a node that rides the crown so labels stop sitting
    // where the head USED to be once the body grounds or lies down.
    w.built = built;
    mesh.metadata = w.core.metadata;
    w.rig = makeFigureRig(this.scene, built, mesh);
    w.rig.apply(w.poseKind, w.poseBlend);
    w.head = new TransformNode(`wisp:${id}:head`, this.scene);
    w.head.parent = w.root;
    w.head.position.y = built.tipY * w.scale;
    // The figure glows on its own; the halo drops to an accent at the heart.
    w.halo.position.y = built.torsoY * w.scale;
    w.halo.visibility = FIGURE_HALO;
    // A shape in the dark wears no aura (see the shadow easing in update()).
    w.auraDark = w.shadow > 0.5;
    if (!w.auraDark) this.auraFor(mesh, (w.moodColor ?? w.color));
  }

  /** Replace an existing ghost figure mesh in place when its figureKey changes. */
  private rebuildFigure(w: LiveWisp, id: string, params: FigureParams): void {
    if (w.figure) {
      this.aura?.removeMesh(w.figure);
      w.figure.dispose(false, false);
      w.figure = null;
    }
    if (w.ghostMat) {
      atmosphereOf(this.scene)?.unbind(w.ghostMat);
      w.ghostMat.dispose();
      w.ghostMat = null;
    }
    w.rig?.dispose();
    w.rig = null;
    w.head?.dispose();
    w.head = null;
    w.built = null;
    w.figureKey = null;
    this.attachFigure(w, id, params);
  }

  /** Detach glow/material bookkeeping before a figure's meshes go down. */
  /** Wisp.setActivity. The instrument is made here, carried on the root and
   *  placed every frame from the torso (update -> applyActivity); a change of
   *  instrument or an end to playing disposes it at once. */
  private setActivity(w: LiveWisp, id: string, a: BodyActivity | null): void {
    const prev = w.activity;
    if (a && prev && a.kind === prev.kind) {
      if (a.kind === 'play' && prev.kind === 'play' && a.instrument === prev.instrument) return;
      if (a.kind === 'listen' && prev.kind === 'listen') {
        // Same listener: follow the new performer and style, no re-ease.
        w.activity = a;
        return;
      }
    }
    if (w.prop && !(a?.kind === 'play' && w.prop.instrument === a.instrument)) {
      this.detachInstrumentFromPerson(w);
      w.prop.root.dispose(false, false);
      w.prop = null;
    } else if (w.propAnchor && a?.kind !== 'play') {
      this.detachInstrumentFromPerson(w);
    }
    w.activity = a;
    if (!a) return;
    if (a.kind !== prev?.kind) w.actBlend = 0;
    if (a.kind === 'play' && !w.prop) {
      const prop = makeInstrument(this.scene, a.instrument, `wisp:${id}:instrument`);
      prop.root.parent = w.root;
      prop.root.rotationQuaternion = new Quaternion();
      // Hidden until the first frame has put it in the hands.
      prop.root.setEnabled(false);
      if (prop.mover) w.propRest.copyFrom(prop.mover.position);
      w.prop = prop;
    }
  }

  /**
   * THE ONE CALL SITE where an activity's motion meets THIS body (the cloak
   * wisp): bend and sway into the rig, arms into the cloak lobes, the
   * instrument onto the torso. A body with real arms (the mannequins)
   * replaces this function and nothing else — see render/performance.ts.
   * Returns the extra [bend, sway] for the rig; `arms` says whether the
   * activity drives the arms this frame (ACT_MOTION.armL/armR, blended by
   * the caller after the pose's own arms).
   */
  private activityMotion(w: LiveWisp, rt: number, stir: number, dt: number): { bend: number; sway: number; arms: boolean } {
    const a = w.activity;
    const target = a && hasBody(w.form) ? 1 : 0;
    w.actBlend += Math.sign(target - w.actBlend) * Math.min(Math.abs(target - w.actBlend), dt / 0.6);
    if (!a || w.actBlend <= 0.001) {
      w.listenTwist *= Math.max(0, 1 - dt / 0.4);
      return { bend: 0, sway: w.listenTwist, arms: false };
    }
    const k = w.actBlend * w.actBlend * (3 - 2 * w.actBlend);
    if (a.kind === 'play') {
      playMotion(a.instrument, rt, w.phase, stir, ACT_MOTION);
      return { bend: ACT_MOTION.bend * k, sway: ACT_MOTION.sway * k, arms: true };
    }
    // A listener: the shoulders turn toward the music (held, eased on real
    // time — a commanded turn, not idle motion), as far as a body on a bench
    // can turn without leaving it.
    const dx = a.at.x - w.root.position.x;
    const dz = a.at.z - w.root.position.z;
    let want = 0;
    if (dx * dx + dz * dz > 0.04) {
      want = Math.atan2(dx, dz) - w.root.rotation.y;
      want = Math.atan2(Math.sin(want), Math.cos(want));
      want = Math.max(-LISTEN_TWIST_MAX, Math.min(LISTEN_TWIST_MAX, want));
    }
    w.listenTwist += (want * k - w.listenTwist) * Math.min(1, dt / 0.5);
    // A listener whose eyes went elsewhere (Wisp.glance) stops keeping time
    // while she looks: nobody claps to the lute while staring at a brawl.
    if (w.glance) return { bend: 0, sway: w.listenTwist, arms: false };
    const arms = listenMotion(a.style, rt, w.phase, stir, ACT_MOTION);
    return { bend: ACT_MOTION.bend * k, sway: w.listenTwist + ACT_MOTION.sway * k, arms };
  }

  /**
   * Wisp.glance's shoulder turn this frame: eased in (~0.35 s) toward the
   * point while the glance holds, eased home (~0.6 s) after. The listener's
   * twist is already in the sway, so the glance asks only for what is LEFT
   * of the limit: the two together stay inside LISTEN_TWIST_MAX, as far as
   * a body on a bench can turn without leaving it. Allocates nothing.
   */
  private glanceMotion(w: LiveWisp, t: number, dt: number): number {
    const g = w.glance;
    let want = 0;
    if (g) {
      // Not over a body that already turns its chest (a lap's twist), plays
      // an instrument (the twist swings it) or carries drawn steel (the same):
      // the eyes stay where that body's business is.
      if (t >= g.until || poseFamily(w.poseNext ?? w.poseKind) === 'rest'
          || (POSES[w.poseKind]?.twist ?? 0) !== 0
          || w.activity?.kind === 'play' || w.blade !== null) {
        w.glance = null;
      } else {
        const dx = g.x - w.root.position.x;
        const dz = g.z - w.root.position.z;
        if (dx * dx + dz * dz > 0.04) {
          let a = Math.atan2(dx, dz) - w.root.rotation.y;
          a = Math.atan2(Math.sin(a), Math.cos(a));
          want = Math.max(-LISTEN_TWIST_MAX, Math.min(LISTEN_TWIST_MAX, a)) - w.listenTwist;
        }
      }
    }
    const tau = w.glance ? 0.35 : 0.6;
    w.glanceTwist += (want - w.glanceTwist) * Math.min(1, dt / tau);
    if (!w.glance && Math.abs(w.glanceTwist) < 1e-4) w.glanceTwist = 0;
    return w.glanceTwist;
  }

  /** Safely reparent a carried instrument back onto w.root before a Person goes away. */
  private detachInstrumentFromPerson(w: LiveWisp): void {
    if (w.prop && w.prop.root.parent === w.propAnchor) {
      w.prop.root.parent = w.root;
      w.prop.root.setEnabled(false);
    }
    if (w.propAnchor) {
      w.propAnchor.dispose();
      w.propAnchor = null;
    }
  }

  /** Max rest-pose chest/upper-belly protrusion (m) so instruments clear stout 3D bodies. */
  private personChestFront(p: Person): number {
    const chestY = p.fig.hipY * 1.38;
    let cf = 0.12;
    const bLo = Math.max(0, Math.floor((chestY - 0.25) / FRONT_BIN));
    const bHi = Math.min(p.front.length - 1, Math.ceil((chestY + 0.05) / FRONT_BIN));
    for (let b = bLo; b <= bHi; b++) if (p.front[b] > cf) cf = p.front[b];
    return cf;
  }

  /** Apply live playing arm/chest/head joint deltas onto a 3D Person after tickPerson (OI-4442). */
  private applyPersonPlay(w: LiveWisp, rt: number, stir: number): void {
    const p = w.person;
    if (!p || !p.ready || p.gone || w.activity?.kind !== 'play' || w.actBlend <= 0.001) return;
    if (poseFamily(w.poseNext ?? w.poseKind) === 'rest') return;
    personPlayAngles(w.activity.instrument, rt, w.phase, stir, w.actBlend * w.actBlend * (3 - 2 * w.actBlend), PLAY_ANGLES);
    for (const j of PLAY_JOINTS) {
      const q = p.fig.joints.get(j)?.rotationQuaternion;
      if (!q) continue;
      const d = PLAY_ANGLES[j];
      for (let i = 0; i < 3; i++) {
        if (d[i] !== 0) q.multiplyInPlace(Quaternion.RotationAxisToRef(PLAY_AXES[i], d[i] * PLAY_RAD, _playAxisQ));
      }
    }
    p.fig.joints.get('chest')?.computeWorldMatrix(true);
  }

  /** The instrument in the hands: reparented onto a 3D Person's chest anchor, or ghost torso fallback. */
  private placeInstrument(w: LiveWisp): void {
    const prop = w.prop;
    if (!prop) return;
    if (!hasBody(w.form) || w.activity?.kind !== 'play' || poseFamily(w.poseNext ?? w.poseKind) === 'rest') {
      prop.root.setEnabled(false);
      return;
    }
    const p = w.person;
    const chest = p && p.ready && !p.gone ? p.fig.joints.get('chest') : undefined;
    if (p && chest) {
      if (!w.propAnchor || w.propAnchor.parent !== chest) {
        this.detachInstrumentFromPerson(w);
        const anchor = new TransformNode(`${prop.root.name}:anchor`, this.scene);
        anchor.parent = chest;
        // Cancels glTF __root__'s X mirror: det +1, normal winding, +X right / +Y up / +Z forward.
        anchor.scaling.set(-1, 1, 1);
        w.propAnchor = anchor;
      }
      if (prop.root.parent !== w.propAnchor) prop.root.parent = w.propAnchor;
      const hold = PERSON_INSTRUMENT_HOLD[prop.instrument];
      const s = p.leg / 0.873;
      const cf = this.personChestFront(p);
      prop.root.position.set(hold.pos[0] * s, hold.pos[1] * s, Math.max(hold.pos[2] * s, cf + hold.clearPad));
      Quaternion.FromEulerAnglesToRef(hold.rot[0], hold.rot[1], hold.rot[2], prop.root.rotationQuaternion!);
      prop.root.scaling.setAll(Math.max(0.7, Math.min(1.25, s)));
      strokeInstrument(prop, ACT_MOTION.mover, w.propRest);
      if (!prop.root.isEnabled(false)) prop.root.setEnabled(true);
      return;
    }
    if (w.propAnchor || prop.root.parent !== w.root) this.detachInstrumentFromPerson(w);
    if (!w.rig || !w.built) {
      prop.root.setEnabled(false);
      return;
    }
    const hold = INSTRUMENT_HOLD[prop.instrument];
    const H = w.built.H;
    _holdPos.set(hold.pos[0] * H, hold.pos[1] * H, hold.pos[2] * H);
    Quaternion.FromEulerAnglesToRef(hold.rot[0], hold.rot[1], hold.rot[2], _holdRot);
    w.rig.torsoFrame(_holdPos, _holdRot, _propPos, _propRot);
    prop.root.position.set(_propPos.x * w.scale, _propPos.y * w.scale, _propPos.z * w.scale);
    prop.root.rotationQuaternion!.copyFrom(_propRot);
    prop.root.scaling.setAll(w.scale);
    strokeInstrument(prop, ACT_MOTION.mover, w.propRest);
    if (!prop.root.isEnabled(false)) prop.root.setEnabled(true);
  }

  /** Wisp.setBlade: made here, parented to the root, placed every frame by
   *  placeBlade; a change of kind or a sheathing disposes the old mesh. */
  private setBlade(w: LiveWisp, id: string, kind: BladeKind | null): void {
    if (w.blade && w.blade.kind === kind) return;
    if (w.blade) {
      w.blade.root.dispose(false, false);
      w.blade = null;
    }
    if (!kind) return;
    const root = makeBlade(this.scene, kind, `wisp:${id}:blade`);
    root.parent = w.root;
    root.rotationQuaternion = new Quaternion();
    // Hidden until the first frame has put it in the hand.
    root.setEnabled(false);
    w.blade = { root, kind };
  }

  /** The blade at the sword side, in the torso's frame, pitched by the right
   *  arm's swing while a `strike` (or any arm gesture) plays — so the steel
   *  comes up and over with the cloak. */
  private placeBlade(w: LiveWisp, t: number): void {
    const blade = w.blade;
    if (!blade) return;
    if (!w.rig || !w.built || !hasBody(w.form)) {
      blade.root.setEnabled(false);
      return;
    }
    let swing = 0;
    if (w.emote) {
      const dur = w.emote.ms / 1000;
      const el = t - w.emote.start;
      if (el >= 0 && el < dur) swing = armGesture(w.emote.kind, el, dur)[2];
    }
    const H = w.built.H;
    _holdPos.set(BLADE_HOLD.pos[0] * H, BLADE_HOLD.pos[1] * H, BLADE_HOLD.pos[2] * H);
    // The cloak's swing is negative forward-and-up; the blade follows it
    // further than the cloth, or a sword-cut reads as a nudge.
    Quaternion.FromEulerAnglesToRef(BLADE_HOLD.rot[0] - swing * 1.6, BLADE_HOLD.rot[1],
      BLADE_HOLD.rot[2], _holdRot);
    w.rig.torsoFrame(_holdPos, _holdRot, _propPos, _propRot);
    blade.root.position.set(_propPos.x * w.scale, _propPos.y * w.scale, _propPos.z * w.scale);
    blade.root.rotationQuaternion!.copyFrom(_propRot);
    blade.root.scaling.setAll(w.scale);
    if (!blade.root.isEnabled(false)) blade.root.setEnabled(true);
  }

  /** Attach, update, or clear a swaddled infant cradled in this wisp's arms (Contract C). */
  private setCarriedInfant(w: LiveWisp, info: InfantVisualInfo | null): void {
    if (!info) {
      w.carryGen++;
      w.carryActive = false;
      w.carrySig = '';
      w.carriedInfant?.dispose();
      w.carriedInfant = null;
      return;
    }
    const sig = `${info.id}|${info.complexion ?? ''}|${info.swaddle_hex ?? ''}|${info.band_hex ?? ''}|${info.bonnet_hex ?? ''}|${info.is_noble ? 1 : 0}`;
    w.carryActive = true;
    if (w.carrySig === sig) {
      if (w.carriedInfant && info.mood) w.carriedInfant.setMood(info.mood);
      return;
    }
    w.carrySig = sig;
    const gen = ++w.carryGen;
    w.carriedInfant?.dispose();
    w.carriedInfant = null;
    void createInfantMesh(this.scene, info).then((h) => {
      if (!w.alive || w.carryGen !== gen) { h.dispose(); return; }
      h.root.parent = w.root;
      h.root.rotationQuaternion = CARRY_INFANT_ROT.clone();
      h.pickMesh.isPickable = false;
      h.root.setEnabled(false);
      w.carriedInfant = h;
    }).catch((err) => {
      console.warn('[wisps] createInfantMesh failed:', err);
    });
  }

  /** Seat the cradled infant at the 3D person's chest/arms nest (or ghost torsoFrame fallback). */
  private placeCarriedInfant(w: LiveWisp): void {
    const h = w.carriedInfant;
    if (!h) return;
    if (!hasBody(w.form) || poseFamily(w.poseNext ?? w.poseKind) === 'rest') {
      if (h.root.isEnabled(false)) h.root.setEnabled(false);
      return;
    }
    if (w.person && w.person.ready) {
      h.root.position.copyFrom(w.person.carryLocal);
      h.root.rotationQuaternion!.copyFrom(CARRY_INFANT_ROT);
      h.root.scaling.setAll(1);
    } else if (w.rig && w.built) {
      const H = w.built.H;
      _holdPos.set(0, 0.04 * H, 0.16 * H);
      w.rig.torsoFrame(_holdPos, CARRY_INFANT_ROT, _propPos, _propRot);
      h.root.position.set(_propPos.x * w.scale, _propPos.y * w.scale, _propPos.z * w.scale);
      h.root.rotationQuaternion!.copyFrom(_propRot);
      h.root.scaling.setAll(w.scale);
    } else {
      if (h.root.isEnabled(false)) h.root.setEnabled(false);
      return;
    }
    h.setShadow(w.shadow);
    if (!h.root.isEnabled(false)) h.root.setEnabled(true);
  }

  private releaseFigure(w: LiveWisp): void {
    this.detachInstrumentFromPerson(w);
    if (w.person) {
      // the person's mesh, materials, palette, skeleton clone and bone texture
      this.aura?.removeMesh(w.person.mesh);
      w.person.dispose();
      w.person = null;
      w.personKey = null;
      w.personIn = null;
    }
    if (w.figure) this.aura?.removeMesh(w.figure);
    // Unbind BEFORE disposing, or the atmosphere keeps pushing uniforms at a
    // dead material on every dress change.
    if (w.ghostMat) atmosphereOf(this.scene)?.unbind(w.ghostMat);
    w.ghostMat?.dispose();
    w.ghostMat = null;
    w.figure = null;
    w.figureKey = null;
    // A skeleton lives in scene.skeletons and is not owned by the mesh, so
    // dropping the figure without this leaks one per room entry.
    w.rig?.dispose();
    w.rig = null;
    w.head?.dispose();
    w.head = null;
    w.built = null;
  }

  /** Dispose the mood HighlightLayer while parked; lazily restored on next frame after resume. */
  parkAura(): void {
    this.auraParked = true;
    const old = this.aura;
    this.aura = null;
    try { old?.dispose(); } catch { /* already disposed with scene */ }
  }

  /**
   * The mood aura: one shared HighlightLayer that traces each figure's
   * SCREEN-SPACE SILHOUETTE and blurs it outward, so however the soul turns,
   * only the outer edge carries the feeling.
   *
   * This replaces the old GlowLayer, which bloomed the material itself — and
   * the material's bright parts are its fresnel rim, which fires wherever a
   * surface turns edge-on. On a folded garment that is everywhere, so mood
   * washed across the whole body and drowned the station dye underneath.
   * `innerGlow = false` is the load-bearing line: with it on, the colour
   * bleeds back over the cloth and we are exactly where we started.
   *
   * Lazy: scenes with no figures never pay for it.
   */
  private auraFor(mesh: Mesh, colour: Color3): void {
    if (!this.aura) {
      // FULL RESOLUTION, and the blur stays WIDE.
      //
      // The half-size target was the fault, not the blur: at mainTextureRatio
      // 0.5 the silhouette is smeared across a coarse grid and you see the
      // grid. Narrowing the blur to hide that also threw away the glow, which
      // is the whole point of the aura — the figures went flat and it looked
      // worse. Full-res keeps the softness AND the shape.
      //
      // Costs a few fps (the layer re-renders every highlighted mesh, so the
      // triangle count roughly doubles). Worth it.
      this.aura = new HighlightLayer('wispAura', this.scene, {
        mainTextureRatio: 1.0,
        blurHorizontalSize: 2.0,
        blurVerticalSize: 2.0,
      });
      this.aura.innerGlow = false;
      this.aura.outerGlow = true;
    }
    // addMesh overwrites an existing entry, so it doubles as the colour setter.
    this.aura.addMesh(mesh, colour);
  }

  /** The mesh the mood aura traces: the person's body when one is worn, else the ghost. */
  private auraMesh(w: LiveWisp): Mesh | null {
    return w.person?.mesh ?? w.figure;
  }

  /**
   * WEAR A 3D BODY (the host has fetched it): over the ghost, in place. The
   * ghost burns out as the person burns in, where the player can see it; a
   * hidden or dissolving wisp, or a change of clothes, swaps at once. The mood
   * aura moves to the person's silhouette, so it follows the real body's height
   * and ground, standing, seated or lying.
   */
  private wearPerson(w: LiveWisp, id: string, key: string, c: AssetContainer): void {
    if (!w.alive || w.fade) return;
    if (w.form === 'flame') {
      // a met soul is a body: the ghost first, worn under the person
      this.attachFigure(w, id, DEFAULT_FIGURE);
      w.core.visibility = 0;
      w.form = 'figure';
    }
    if (!w.figure) return;
    let person: Person;
    try {
      person = new Person(this.scene, c, w.slot?.cid ?? id, key, w.carriage, w.root);
    } catch (e) {
      console.warn(`[people] ${id}: body ${key} could not be built`, e);
      return;
    }
    person.setMood(w.moodName);
    person.mesh.metadata = w.core.metadata;
    person.snap();
    person.onRefused = (why) => this.refusePerson(w, person, id, key, why);
    const old = w.person;
    if (old) {
      this.detachInstrumentFromPerson(w);
      this.aura?.removeMesh(old.mesh);
      old.dispose();
    } else {
      this.aura?.removeMesh(w.figure);
    }
    w.person = person;
    w.personKey = key;
    w.form = 'person';
    if (!w.auraDark) this.auraFor(person.mesh, w.moodColor ?? w.color);
    if (!old && w.root.isEnabled() && !w.reform) {
      w.personIn = { start: performance.now() / 1000, ms: 1100 };
      person.setDissolve(1, 1.2);
    } else {
      w.personIn = null;
      w.figure.setEnabled(false);
    }
  }

  /** Back to the ghost (the setting turned off): the person goes, the ghost shows. */
  private unwearPerson(w: LiveWisp): void {
    const p = w.person;
    if (!p) return;
    this.detachInstrumentFromPerson(w);
    this.aura?.removeMesh(p.mesh);
    p.dispose();
    w.person = null;
    w.personKey = null;
    w.personIn = null;
    w.form = 'figure';
    if (w.figure) {
      w.figure.setEnabled(true);
      w.ghostMat?.setFloat('uDissolve', 0);
      w.ghostMat?.setFloat('uRimBoost', 1);
      if (!w.auraDark) this.auraFor(w.figure, w.moodColor ?? w.color);
    }
  }

  /**
   * The GPU will not draw this body (people/gpuGate.ts: its pipeline failed
   * validation, which in the main pass would black out the whole frame): back
   * to the ghost, and the key is not worn again this session. One line.
   */
  private refusePerson(w: LiveWisp, p: Person, id: string, key: string, why: string): void {
    const first = !isRefused(key);
    refuseKey(key);
    if (first) console.warn(`[people] ${id}: body ${key} dropped back to the ghost; the GPU refused it: ${why}`);
    if (w.person === p) this.unwearPerson(w);
  }

  /** One frame of a worn person (after the root is placed and turned). */
  private tickPerson(w: LiveWisp, t: number, dt: number, walking: boolean, stir: number, twist: number, dis: number): void {
    const p = w.person!;
    const floorY = w.anchor.y - (w.groundOffset ?? this.figureFloat ?? 1.1);
    const listen = w.activity?.kind === 'listen' ? (w.activity.style as 'still' | 'sway' | 'clap') : null;
    const wantPose = w.poseNext ?? w.poseKind;
    let kissPitch = 0;
    if (!walking && (wantPose === 'kiss' || wantPose === 'seat_kiss') && w.bound !== null) {
      let partner: LiveWisp | null = null;
      let bestD2 = Infinity;
      for (const b of this.wisps) {
        if (b === w || b.bound !== w.bound || !b.root.isEnabled()) continue;
        const d2 = (b.anchor.x - w.anchor.x) ** 2 + (b.anchor.z - w.anchor.z) ** 2;
        if (d2 < bestD2) { bestD2 = d2; partner = b; }
      }
      if (partner) {
        const myY = p.ready && p.headWorldValid ? p.headWorld.y : w.root.position.y + (w.head?.position.y ?? w.built?.tipY ?? 1.6) - 0.17;
        const partnerY = partner.person?.ready && partner.person.headWorldValid
          ? partner.person.headWorld.y
          : partner.root.position.y + (partner.head?.position.y ?? partner.built?.tipY ?? 1.6) - 0.17;
        kissPitch = computeKissPitchDeg(myY, partnerY, Math.sqrt(bestD2));
      }
    }
    p.tick({
      t, dt,
      pose: wantPose,
      walking: walking && w.routeDelay <= 0,
      speed: w.routeSpeed,
      surfaceY: w.poseSurfaceY,
      floorY,
      holdSide: w.holdSide,
      manner: w.kneelManner,
      holdWalk: w.holdWalk,
      twist,
      stir,
      listen,
      kissPitch,
      carryingInfant: w.carryActive,
    }, w.root);
    let d = dis;
    if (!p.ready) {
      // its held clip is still loading: stay burnt away (and hold the upgrade's burn back)
      d = 1;
      if (w.personIn) w.personIn.start = t;
    }
    if (w.personIn) {
      // the upgrade: the ghost burns out (hot rim) as the person burns in
      const k = Math.min(1, (t - w.personIn.start) / (w.personIn.ms / 1000));
      d = Math.max(d, 1 - k);
      w.ghostMat?.setFloat('uDissolve', Math.max(k, dis));
      w.ghostMat?.setFloat('uRimBoost', 1 + 1.5 * Math.sin(Math.PI * k));
      if (k >= 1) {
        w.personIn = null;
        w.figure?.setEnabled(false);
        w.ghostMat?.setFloat('uDissolve', 0);
        w.ghostMat?.setFloat('uRimBoost', 1);
      }
    }
    p.setDissolve(d, 1.2);
    p.setShadow(w.shadow);
    // the crown follows the posed head (labels, bubbles, the face pip)
    if (w.head) w.head.position.copyFrom(p.crownLocal);
  }

  /** Candle physics, faked: drift, bob, gutter — and walking. */
  private update(t: number): void {
    if (this.auraParked) {
      this.auraParked = false;
      for (const w of this.wisps) {
        if (!w.alive || w.auraDark || !hasBody(w.form)) continue;
        const m = this.auraMesh(w);
        if (m && !m.isDisposed()) this.auraFor(m, w.moodColor ?? w.color);
      }
    }
    const dt = this.lastT === 0 ? 0.033 : Math.min(0.1, t - this.lastT);
    this.lastT = t;

    // THE HELD BREATH. World time only moves when the player acts, so between
    // actions the room must genuinely stop — a world that keeps milling about
    // while the clock stands still reads as lag, not as time stopped.
    //
    // Gating the AMPLITUDE alone is not enough: the sine phase would keep
    // advancing behind a zero amplitude and thawing would snap. So we freeze
    // the CLOCK the idle motion is drawn from, and every oscillator below
    // reads `lt` rather than `t`.
    //
    // IDLE_FLOOR leaves a hair of drift — about 8mm, a pixel at normal zoom.
    // Absolute zero reads as a crashed renderer; a breath of movement reads
    // as stillness held.
    this.stir += (this.stirTarget - this.stir) * Math.min(1, dt / 0.35);
    const IDLE_FLOOR = 0.06;
    this.lifeT += dt * (IDLE_FLOOR + (1 - IDLE_FLOOR) * this.stir);
    const lt = this.lifeT;
    const stir = this.stir;

    const melted: LiveWisp[] = [];
    // Collected as we go, laid down in ONE draw call at the end of the frame.
    const blinkTrails: BlinkTrail[] = [];
    for (const w of this.wisps) {
      if (!w.root.isEnabled()) continue;
      // How far a PERSON is burnt away this frame (the ghost's own dissolve, mirrored).
      let bodyDis = 0;

      // Dissolving: flames gutter down to nothing; figures burn away along
      // their noise field (mesh.visibility is a no-op on ShaderMaterial).
      if (w.fade) {
        const v = Math.max(0, 1 - (t - w.fade.start) / (w.fade.ms / 1000));
        if (hasBody(w.form)) {
          w.ghostMat?.setFloat('uDissolve', 1 - v);
          w.halo.visibility = v * FIGURE_HALO;
          bodyDis = Math.max(bodyDis, 1 - v);
        } else {
          w.core.visibility = v;
          w.halo.visibility = v;
        }
        if (v <= 0) {
          melted.push(w);
          continue;
        }
      }

      // Kindling: the inverse ramp. Runs the same channels as the melt, so
      // a soul that was "already there when you walked in" breathes into
      // view instead of popping.
      if (w.birth) {
        const v = Math.min(1, (t - w.birth.start) / (w.birth.ms / 1000));
        if (hasBody(w.form)) {
          w.ghostMat?.setFloat('uDissolve', 1 - v);
          w.halo.visibility = v * FIGURE_HALO;
          bodyDis = Math.max(bodyDis, 1 - v);
        } else {
          w.core.visibility = v;
          w.halo.visibility = v;
        }
        if (v >= 1) {
          // Land exactly on the resting state for the current form.
          if (hasBody(w.form)) {
            w.ghostMat?.setFloat('uDissolve', 0);
            w.core.visibility = 0;
            w.halo.visibility = FIGURE_HALO;
          } else {
            w.core.visibility = 1;
            w.halo.visibility = 1;
          }
          const done = w.birth.resolve;
          w.birth = null;
          done();
        }
      }

      // Reforming: the flame draws upward and gutters out (phase A) while the
      // figure burns in along its dissolve field with a hot rim (phase B).
      let reformLift = 0;
      if (w.reform && w.ghostMat) {
        const el = (t - w.reform.start) / (w.reform.ms / 1000);
        if (el >= 1) {
          w.core.visibility = 0;
          w.ghostMat.setFloat('uDissolve', 0);
          w.ghostMat.setFloat('uRimBoost', 1);
          const done = w.reform.resolve;
          w.reform = null;
          done();
        } else {
          reformLift = 0.12 * Math.sin(Math.PI * el);
          const a = Math.min(1, el / 0.55);
          w.core.visibility = 1 - a;
          w.core.scaling.set(
            w.scale * (1 - 0.5 * a),
            w.scale * (1 + 0.9 * a),
            w.scale * (1 - 0.5 * a),
          );
          const k = el <= 0.35 ? 0 : (el - 0.35) / 0.65;
          w.ghostMat.setFloat('uDissolve', 1 - k);
          w.ghostMat.setFloat('uRimBoost', 2.5 - 1.5 * k);
        }
      }

      // Walk the route: the anchor strides, the flame drifts around it.
      if (w.route && w.route.length > 0 && w.routeDelay > 0) {
        w.routeDelay -= dt; // amble's stagger: stand a beat, then go
      } else if (w.route && w.route.length > 0) {
        let budget = w.routeSpeed * dt;
        while (budget > 0 && w.route && w.route.length > 0) {
          const next = w.route[0];
          const dx = next.x - w.anchor.x;
          const dy = next.y - w.anchor.y;
          const dz = next.z - w.anchor.z;
          const dist = Math.hypot(dx, dy, dz);
          if (dist <= budget) {
            w.anchor.copyFrom(next);
            budget -= dist;
            w.route.shift();
            if (w.route.length === 0) {
              w.route = null;
              w.routeResolve?.();
              w.routeResolve = null;
            }
          } else {
            const s = budget / dist;
            w.anchor.x += dx * s;
            w.anchor.y += dy * s;
            w.anchor.z += dz * s;
            budget = 0;
          }
        }
      }

      // THE BLINK: a world minute moved them. Three beats — burn out, streak,
      // re-form — and the position change is ONE hard cut at the midpoint, so
      // the body lands exactly on its station with no interpolation error.
      let blinkLean = 0;
      if (w.blink) {
        const b = w.blink;
        const el = (t - b.start) / (b.ms / 1000);
        if (el < 0) {
          // Still inside its stagger delay: hold utterly still. A room whose
          // souls all blink on one frame is a strobe; spread over ~270ms it
          // ripples through the minute instead.
          blinkTrails.push({ path: b.path, progress: 0, colour: w.moodColor ?? w.color });
        } else if (el >= 1) {
          w.anchor.copyFrom(b.to);
          if (hasBody(w.form) && w.ghostMat) {
            w.ghostMat.setFloat('uDissolve', 0);
            w.ghostMat.setFloat('uRimBoost', 1);
          } else {
            w.core.visibility = 1;
          }
          // FIGURE_HALO, never a literal. Hardcoding 0.4 here — the figure's
          // halo strength BEFORE the garment work cut it to 0.14 — meant every
          // blink left the billboard almost three times too bright, and an
          // additive quad that bright saturates right out to its own edges: a
          // hard-coloured RECTANGLE standing behind the soul. It only showed
          // after a soul MOVED, which is why the look-dev harness never caught
          // it and live play did.
          w.halo.visibility = hasBody(w.form) ? FIGURE_HALO : 1;
          const done = b.resolve;
          w.blink = null;
          done();
        } else {
          const cutAt = BLINK_CUT_MS / b.ms;
          if (!b.cut && el >= cutAt) {
            b.cut = true;
            w.anchor.copyFrom(b.to);       // the hard cut, exactly once
          }
          // Burn out, then back in. The hot rim is the "bamf".
          const burn = BLINK_BURN_MS / b.ms;
          let d: number;
          if (el < burn) d = (el / burn) * 0.85;
          else if (el < cutAt) d = 0.85;
          else d = 0.85 * (1 - (el - cutAt) / (1 - cutAt));
          if (hasBody(w.form) && w.ghostMat) {
            bodyDis = Math.max(bodyDis, d);
            w.ghostMat.setFloat('uDissolve', d);
            w.ghostMat.setFloat('uRimBoost', 1 + (BLINK_RIM_HOT - 1) * (d / 0.85));
          } else {
            // Flames own no ghostMat, so they would simply POP. Ride the core
            // visibility and the same vertical stretch the reform uses.
            w.core.visibility = 1 - d;
            const st = d / 0.85;
            w.core.scaling.set(
              w.scale * (1 - 0.45 * st),
              w.scale * (1 + 0.8 * st),
              w.scale * (1 - 0.45 * st),
            );
          }
          w.halo.visibility = (hasBody(w.form) ? FIGURE_HALO : 1) * (1 - d / 0.85);
          // A backward lean into the leap, easing out of the arrival.
          blinkLean = -BLINK_LEAN_M * Math.sin(Math.PI * Math.min(1, el / cutAt));
          // Face the way they went, no easing — a blink has no time to turn.
          const bd = b.to.subtract(b.from);
          if (bd.x * bd.x + bd.z * bd.z > 1e-6) {
            w.yaw = Math.atan2(bd.x, bd.z);
            w.yawTarget = null;
            w.root.rotation.y = w.yaw;
          }
          blinkTrails.push({
            path: b.path,
            progress: el,
            colour: w.moodColor ?? w.color,
          });
        }
      }

      const p = w.phase;

      // One-shot emote: a short, decaying motion layered on the idle drift.
      // Bows and curtsies also carry a BEND, driven through the pose rig so
      // the aura's mask follows the folding back (same law as the postures).
      let em: EmoteMove = { x: 0, y: 0, z: 0, scale: 1, oscX: 0, oscY: 0 };
      let emBend = 0;
      let emSway = 0;
      let emTurn = 0;
      if (w.emote) {
        const dur = w.emote.ms / 1000;
        const el = t - w.emote.start;
        if (el >= dur) {
          // A turning emote hands the yaw back exactly where it found it.
          if (emoteSpec(w.emote.kind).turn) w.root.rotation.y = w.yaw;
          w.emote = null;
        } else {
          em = emoteOffset(w.emote.kind, el, dur);
          const rigCh = emoteRig(w.emote.kind, el, dur);
          emBend = rigCh.bend;
          emSway = rigCh.sway;
          emTurn = emoteTurn(w.emote.kind, el, dur);
        }
      }

      // -- The settle ---------------------------------------------------------
      // A body walks in upright, turns, and only then folds. So the blend is
      // pinned at nothing while a route is running, and a CHANGE of pose ramps
      // all the way down before the new one comes up: you rise out of a chair,
      // you do not morph out of it.
      //
      // On real dt, and to a smoothstep. The old ease was
      // `bias += (target - bias) * 0.08` — per FRAME, so three times faster at
      // 144fps than at 48, and with an exponential's infinite tail, which is
      // exactly what made sitting read as drifting downward rather than
      // arriving. Rising is quicker than sitting, as it is in a body.
      const walking = !!(w.route && w.route.length > 0);
      // Riders keep the saddle; a hand held walking abreast keeps the reach.
      const keepWalk = w.poseKind === 'ride' || (w.poseKind === 'handhold' && w.holdWalk);
      const down = (walking && !keepWalk) || w.poseNext !== null;
      const pTarget = down ? 0 : 1;
      const pStep = dt / (down ? 0.35 : 0.55);
      const pd = pTarget - w.poseBlend;
      w.poseBlend += Math.sign(pd) * Math.min(Math.abs(pd), pStep);
      if (w.poseNext !== null && w.poseBlend <= 0.001) {
        w.poseKind = w.poseNext;
        w.poseNext = null;
      }
      const pb = w.poseBlend * w.poseBlend * (3 - 2 * w.poseBlend);
      // Playing / listening (the Living Inn) rides the same gesture channels.
      const actRt = lt * w.motion.rate;
      const act = this.activityMotion(w, actRt, stir, dt);
      const glanceSway = this.glanceMotion(w, t, dt);
      w.rig?.apply(w.poseKind, pb, emBend + act.bend, emSway + act.sway + glanceSway);

      // AND THE CROWN GOES WITH IT. `head` is the node everything that sits on
      // a head hangs from — name plate, face pip, speech bubble — and its
      // height was written ONCE at build, at STANDING tip height, then never
      // touched again. A body that folds into a chair drops its crown the
      // better part of half a metre and carries it forward, so in a room of
      // seated souls every face floated above and ahead of the person it
      // belonged to. Read the posed crown from the rig instead; `built.tipY`
      // is the rest value the rig starts from, so a standing figure lands in
      // exactly the same place as before.
      if (w.head && w.rig) {
        w.rig.crown(_crownScratch);
        w.head.position.set(
          _crownScratch.x * w.scale,
          _crownScratch.y * w.scale,
          _crownScratch.z * w.scale,
        );
      }
      // ...and a drawn blade rides the torso (Epic B).
      if (w.blade) this.placeBlade(w, t);

      const fo = w.figureGround ?? this.figureFloat;
      const floorY = fo === null ? null : w.anchor.y - fo;
      if (GROUND_FIGURES && w.built && hasBody(w.form) && floorY !== null) {
        // Interpolate the whole contact, not just the pose: at pb = 0 the body
        // is upright with its soles on the FLOOR, at pb = 1 it is folded with
        // whatever this pose touches resting on the furnishing. One expression,
        // continuous through the settle, and no magic numbers left in it.
        const y0 = floorY - w.built.soleY * w.scale;
        const y1 = (w.poseSurfaceY ?? floorY) - contactLocalY(w.poseKind, w.built) * w.scale;
        w.postureBias = (y0 + (y1 - y0) * pb) - w.anchor.y;
      } else {
        // Ungrounded: the old constant float, eased the old way.
        w.postureBias += (w.postureTarget - w.postureBias) * 0.08;
      }
      // Turn to the furnishing once the walk is done — a chair is sat in facing
      // one way. Held off until arrival so a body does not moonwalk into it.
      // A HELD face() outranks the furnishing (Wisp.face): before it did, a
      // steer re-aiming a seated body every 250 ms was undone here on every
      // frame between — the 4 Hz facing twitch.
      if (!walking) {
        const wantYaw = w.faceHold ?? w.poseFace;
        if (wantYaw !== null) w.yawTarget = wantYaw;
      }
      // Mood motion, eased like the colour: a mood swing that snapped the idle
      // animation would read as a stutter rather than a change of heart.
      // Eased on REAL dt — a mood arriving is a commanded transition, like the
      // colour ease, and must play out even while the world is stopped.
      const mo = w.motion;
      const mt = w.motionTarget;
      const mk = Math.min(1, dt / 0.6);
      mo.drift += (mt.drift - mo.drift) * mk;
      mo.rate += (mt.rate - mo.rate) * mk;
      mo.bob += (mt.bob - mo.bob) * mk;
      mo.wind += (mt.wind - mo.wind) * mk;
      mo.sway += (mt.sway - mo.sway) * mk;
      mo.lift += (mt.lift - mo.lift) * mk;
      mo.tremble += (mt.tremble - mo.tremble) * mk;
      mo.breath += (mt.breath - mo.breath) * mk;

      // THE TWO SYSTEMS COMPOSE. Mood decides HOW a soul moves; `stir` decides
      // WHETHER the world is moving at all; and `lt` is the clock idle motion
      // is drawn from, so between world-minutes a mood still READS — an angry
      // soul stays leaning and taut — it simply holds its breath along with
      // everything else. Driving the mood's rhythm off `t` instead would leave
      // the room fidgeting through a stopped clock, which is the very thing
      // the freeze exists to prevent.
      const trX = mo.tremble > 0.0005
        ? Math.sin(lt * 19 + p * 3.1) * mo.tremble * stir : 0;
      const trY = mo.tremble > 0.0005
        ? Math.sin(lt * 23 + p * 1.7) * mo.tremble * 0.7 * stir : 0;
      const rt = lt * mo.rate;
      // The blink's lean goes along the travel direction, and INTO this one
      // position.set — the de-overlap pass below rewrites root.position, so
      // anything applied after it would be silently undone.
      let leanX = 0;
      let leanZ = 0;
      if (blinkLean !== 0 && w.blink) {
        const bd = w.blink.to.subtract(w.blink.from);
        const bl = Math.sqrt(bd.x * bd.x + bd.z * bd.z) || 1;
        leanX = (bd.x / bl) * blinkLean;
        leanZ = (bd.z / bl) * blinkLean;
      }
      // `mo.lift` is a held POSTURE, not motion — a sad soul sinks and STAYS
      // sunk — so it is not stilled with the rest.
      // FURNITURE HOLDS A BODY STILL. This drift is a standing soul's weight
      // shifting — a hand's breadth of wander and a breath of rise. Applied to
      // a seated one it moved the sit bones too, and a hall at council rocked
      // gently in its chairs; kneeling and lying read worse still, since
      // nothing about a mattress lets you sway 14cm sideways. So the
      // whole-body term fades out as a planted pose settles (`pb`, the same
      // eased blend the bend rides, so standing up brings the drift back with
      // the body rather than snapping it on).
      //
      // Only this term. The robe's billow and cuff flutter are in the vertex
      // shader, breathing is a scale below, and tremble is an emotion rather
      // than idling — a seated soul still stirs, it just keeps its seat.
      const idleAmp = posePlanted(w.poseKind) ? 1 - pb : 1;
      // ...AND THE SAME FOR AN EMOTE'S SHUDDER. `tremble` is 1.3cm of lateral
      // rock at 20 rad/s — about three shakes a second — applied to the ROOT, so
      // a frightened soul in a chair slid bodily sideways out of it. Damped by
      // the same settle: the held part of the emote (a flinch back, a sinking,
      // the scale pulse) is untouched, and the arms and bend still play in
      // full. Standing souls shake exactly as before.
      const emX = em.x + em.oscX * idleAmp;
      const emY = em.y + em.oscY * idleAmp;
      w.root.position.set(
        w.anchor.x + Math.sin(rt * 0.7 + p) * 0.14 * mo.drift * stir * idleAmp
          + trX + emX + leanX,
        w.anchor.y + Math.sin(rt * 1.4 + p) * 0.1 * mo.bob * stir * idleAmp + trY
          + emY + reformLift + w.postureBias + mo.lift,
        w.anchor.z + Math.cos(rt * 0.9 + p) * 0.12 * mo.drift * stir * idleAmp
          + em.z + leanZ,
      );
      if (w.person) {
        // A PERSON stands where it is put: no drift, bob, lift, tremble or
        // emote shove on the root (its clips carry the body's life). The root
        // keeps the ghost's settled height, which every ghost-era hold (the
        // instrument, the blade, the crown's fallback) is measured from; the
        // person's own node stands on the floor or the seat below it.
        w.root.position.set(w.anchor.x + leanX, w.anchor.y + w.postureBias, w.anchor.z + leanZ);
      }
      const es = em.scale;
      if (hasBody(w.form)) {
        // Figures breathe instead of guttering; robe billow and cuff flutter
        // live in the vertex shader, driven by uTime.
        const breath = 1 + 0.015 * mo.breath * stir * Math.sin(lt * 1.1 * mo.breath + p);
        w.figure?.scaling.setAll(w.scale * es * breath);
        w.halo.scaling.setAll((0.9 + 0.18 * stir * Math.sin(rt * 2.3 + p)) * w.haloScale * es);
        if (w.ghostMat) {
          // The single biggest aliveness cue: the robe's billow and the cuff
          // flutter are shader-driven off uTime, so freezing this clock is
          // what actually stills a standing figure — and it is what lets the
          // cloth hold an angry snap instead of rippling through a stopped
          // world.
          w.ghostMat.setFloat('uTime', lt);
          // The cloth itself carries the mood: it snaps when angry, hangs limp
          // when the soul is sad.
          w.ghostMat.setFloat('uWindAmp', 0.10 * mo.wind);
          // Arm driver: never mirror-symmetric (symmetry is what reads as
          // stiff). Arms trail back while gliding, sway gently at rest.
          // The trail is route-driven, NOT idle motion — it stays on real
          // time so a walk still reads as a walk.
          const trail = w.route && w.route.length > 0 ? Math.min(0.35, w.routeSpeed * 0.12) : 0;
          w.armL.set(
            (0.10 * Math.sin(rt * 0.9 + p)) * mo.sway * stir + trail,
            0.06 * Math.sin(rt * 0.41 + p) * mo.sway * stir,
            (0.02 + 0.04 * Math.sin(rt * 0.63 + p * 1.3)) * mo.sway * stir,
          );
          w.armR.set(
            (0.10 * Math.sin(rt * 1.017 + p + 2.1)) * mo.sway * stir + trail,
            0.06 * Math.sin(rt * 0.47 + p + 1.1) * mo.sway * stir,
            -(0.02 + 0.04 * Math.sin(rt * 0.71 + p * 0.7 + 1.4)) * mo.sway * stir,
          );
          // A held pose speaks with the cloth at the body's sides — hands busy
          // at a work surface, held out to a fire, one arm lifting at a meal,
          // still while asleep. Blended in by the settle so it arrives with the
          // pose rather than snapping on. (These are lobes of the cloak, not
          // limbs: cloakArm paints the arm attribute onto the garment's sides.
          // There are no sleeves, so this can never be a hand ON something.)
          if (pb > 0.001 && poseDrivesArms(w.poseKind)) {
            poseArms(w.poseKind, rt, p, stir, POSE_ARM_L, POSE_ARM_R);
            // ONE HAND IN ONE HAND: a hand-held pose reaches only the hand
            // toward the partner; the far arm keeps the body's own sway.
            const oneHand = w.holdSide !== 0 && poseOneHand(w.poseKind);
            Vector3.LerpToRef(w.armL, POSE_ARM_L, oneHand && w.holdSide === 1 ? 0 : pb, w.armL);
            Vector3.LerpToRef(w.armR, POSE_ARM_R, oneHand && w.holdSide === -1 ? 0 : pb, w.armR);
          }
          // Playing (the instrument's hands) or keeping time outranks the
          // pose's own arms, eased in by the activity's blend.
          if (act.arms) {
            const ak = w.actBlend * w.actBlend * (3 - 2 * w.actBlend);
            Vector3.LerpToRef(w.armL, ACT_MOTION.armL, ak, w.armL);
            Vector3.LerpToRef(w.armR, ACT_MOTION.armR, ak, w.armR);
          }
          if (w.carryActive && poseFamily(w.poseKind) !== 'rest') {
            w.armL.copyFrom(CARRY_ARM_L);
            w.armR.copyFrom(CARRY_ARM_R);
          }
          // Emote gestures ride on top of the idle sway.
          if (w.emote) {
            const gDur = w.emote.ms / 1000;
            const gEl = t - w.emote.start;
            if (gEl < gDur) {
              const g = armGesture(w.emote.kind, gEl, gDur);
              w.armL.x += g[0];
              w.armL.z += g[1];
              w.armR.x += g[2];
              w.armR.z += g[3];
            }
          }
          w.ghostMat.setVector3('uArmL', w.armL);
          w.ghostMat.setVector3('uArmR', w.armR);
          // The dye bloom. Meeting someone drains their strangerhood over
          // about a second and the livery colour floods in — the beat the
          // flame→figure reform used to carry, now that everyone is a figure
          // and the difference between a stranger and an acquaintance is
          // colour rather than kind. Real dt: recognising a face is a
          // commanded transition and must play out through a stopped world.
          if (Math.abs(w.unknownTarget - w.unknown) > 0.001) {
            w.unknown += (w.unknownTarget - w.unknown) * Math.min(1, dt / 0.9);
            w.ghostMat.setFloat('uUnknown', w.unknown);
          }
          // A SHAPE IN THE DARK (the room lighting epic): the body sinks to
          // near-black, or comes back up when a name is heard or a light is
          // struck. Real dt, like the dye bloom: a commanded transition that
          // must play through a stopped world. The mood aura is an outline in
          // the soul's own colour — exactly what must NOT read in the dark —
          // so it goes out as the shape settles and relights as it lifts.
          if (Math.abs(w.shadowTarget - w.shadow) > 0.001) {
            w.shadow += (w.shadowTarget - w.shadow) * Math.min(1, dt / 0.4);
            if (Math.abs(w.shadowTarget - w.shadow) <= 0.001) w.shadow = w.shadowTarget;
            w.ghostMat.setFloat('uShadow', w.shadow);
          }
          const auraDark = w.shadow > 0.5;
          const auraMesh = this.auraMesh(w);
          if (auraDark !== w.auraDark && auraMesh) {
            w.auraDark = auraDark;
            if (auraDark) this.aura?.removeMesh(auraMesh);
            else this.auraFor(auraMesh, w.moodColor ?? w.color);
          }
        }
        // Face the way you walk (eased); face() steers this too.
        if (w.route && w.route.length > 0) {
          const next = w.route[0];
          const dx = next.x - w.anchor.x;
          const dz = next.z - w.anchor.z;
          if (dx * dx + dz * dz > 1e-6) w.yawTarget = Math.atan2(dx, dz);
        }
        if (w.yawTarget !== null) {
          let d = w.yawTarget - w.yaw;
          while (d > Math.PI) d -= Math.PI * 2;
          while (d < -Math.PI) d += Math.PI * 2;
          const step = Math.min(Math.abs(d), 6 * dt);
          w.yaw += Math.sign(d) * step;
          w.root.rotation.y = w.yaw;
          if (Math.abs(d) < 0.005) w.yawTarget = null;
        }
        // The spin: layered on the held yaw for the emote's length only.
        // (Not a person's: its dance turn is the tier's yaw, its clips the rest.)
        if (emTurn !== 0 && !w.person) w.root.rotation.y = w.yaw + emTurn;
        if (w.person) {
          this.tickPerson(w, t, dt, walking, stir, w.listenTwist + glanceSway, bodyDis);
          this.applyPersonPlay(w, actRt, stir);
        }
      } else {
        const gutter =
          1 + 0.07 * stir * Math.sin(lt * 3.1 + p) + 0.04 * stir * Math.sin(lt * 7.3 + p * 1.7);
        w.core.scaling.set(w.scale * es * (2 - gutter) ** 0.5, w.scale * es * gutter, w.scale * es * (2 - gutter) ** 0.5);
        w.halo.scaling.setAll((0.9 + 0.18 * stir * Math.sin(lt * 2.3 + p)) * w.haloScale * es);
      }
      if (w.prop) this.placeInstrument(w);
      if (w.carriedInfant) this.placeCarriedInfant(w);

      // Mood colour easing (Sims-style): move the colour toward the target
      // over ~0.6s so mood shifts read as a fade. Flames ease their owned
      // emissive material; figures ease the uMood shader uniform.
      if (w.moodTarget && w.moodColor) {
        const k = Math.min(1, dt / 0.18);
        const c = w.moodColor, tg = w.moodTarget;
        c.r += (tg.r - c.r) * k;
        c.g += (tg.g - c.g) * k;
        c.b += (tg.b - c.b) * k;
        if (hasBody(w.form)) {
          w.ghostMat?.setColor3('uMood', c);
          const auraMesh = this.auraMesh(w);
          if (auraMesh && !w.auraDark) this.auraFor(auraMesh, c);
        } else if (w.moodCore) {
          w.moodCore.emissiveColor.copyFrom(c);
        }
        if (w.moodHalo) w.moodHalo.emissiveColor.copyFrom(c);
        if (Math.abs(tg.r - c.r) + Math.abs(tg.g - c.g) + Math.abs(tg.b - c.b) < 0.01) {
          w.moodTarget = null;
        }
      }
    }

    // Bury the melted outside the iteration.
    for (const w of melted) {
      w.alive = false;
      w.carryGen++;
      w.carryActive = false;
      w.carriedInfant?.dispose();
      w.carriedInfant = null;
      if (w.slot) this.people?.forget(w.slot);
      const resolve = w.fade?.resolve;
      w.fade = null;
      w.routeResolve?.();
      w.reform?.resolve();
      w.reform = null;
      this.releaseFigure(w);
      const i = this.wisps.indexOf(w);
      if (i >= 0) this.wisps.splice(i, 1);
      w.root.dispose(false, false);
      resolve?.();
    }

    // Local avoidance. A MOVING wisp bows around whoever it passes instead of
    // barging through them: we curve its ANCHOR (so the whole path bends), but
    // clamp the nudge through the nav (never into a wall or prop) and fade it
    // to nothing near the destination, so it still lands on the exact server
    // spot. Movers share the correction; a mover meeting a RESTING soul yields
    // fully (the rester sits on its assigned spot). Neighbours are found by a
    // spatial hash — O(n·k), not the old O(n²).
    const R = 0.85;
    const CELL_SZ = 1.0;
    const bkey = (x: number, z: number, y: number): string =>
      `${Math.round(x / CELL_SZ)},${Math.round(z / CELL_SZ)},${Math.round(y / 1.7)}`;
    const buckets = new Map<string, LiveWisp[]>();
    for (const w of this.wisps) {
      if (!w.root.isEnabled()) continue;
      const k = bkey(w.anchor.x, w.anchor.z, w.anchor.y);
      const list = buckets.get(k);
      if (list) list.push(w);
      else buckets.set(k, [w]);
    }
    for (const a of this.wisps) {
      if (!a.root.isEnabled() || !a.route || a.route.length === 0) continue; // movers only
      // Inside a doorway opening, nav.slide blocks lateral dodging against the
      // jambs — RVO shoving there jams a walking soul (and any trailing
      // companion) in place. Let bodies pass cleanly through thresholds.
      if (this.nav?.inDoorway?.(a.anchor)) continue;
      const cx = Math.round(a.anchor.x / CELL_SZ);
      const cz = Math.round(a.anchor.z / CELL_SZ);
      const cy = Math.round(a.anchor.y / 1.7);
      let sx = 0;
      let sz = 0;
      for (let ox = -1; ox <= 1; ox++) {
        for (let oz = -1; oz <= 1; oz++) {
          const list = buckets.get(`${cx + ox},${cz + oz},${cy}`);
          if (!list) continue;
          for (const b of list) {
            if (b === a) continue;
            // Walking INTO a hold (onto a lap, up behind her): the partner is
            // the destination, not an obstacle.
            if (a.bound !== null && a.bound === b.bound) continue;
            if (Math.abs(a.anchor.y - b.anchor.y) > 1.5) continue;
            if (this.nav?.inDoorway?.(b.anchor)) continue;
            const dx = a.anchor.x - b.anchor.x;
            const dz = a.anchor.z - b.anchor.z;
            const d = Math.hypot(dx, dz);
            if (d >= R || d < 1e-4) continue;
            const share = b.route && b.route.length > 0 ? 0.5 : 1; // yield to a rester
            const wt = ((R - d) / R) * share;
            sx += (dx / d) * wt;
            sz += (dz / d) * wt;
          }
        }
      }
      const mag = Math.hypot(sx, sz);
      if (mag < 1e-4) continue;
      const goal = a.route[a.route.length - 1];
      const fade = Math.min(1, Math.hypot(goal.x - a.anchor.x, goal.z - a.anchor.z) / 0.8);
      const maxPush = a.routeSpeed * dt * 0.8; // never outrun forward progress
      const push = Math.min(maxPush, Math.min(1, mag) * R * 0.6) * fade;
      let nx = a.anchor.x + (sx / mag) * push;
      let nz = a.anchor.z + (sz / mag) * push;
      if (this.nav) {
        const slid = this.nav.slide(a.anchor, new Vector3(nx, a.anchor.y, nz));
        const next = a.route[0];
        if (next && Math.hypot(next.x - slid.x, next.z - slid.z) > 0.25) {
          const b0 = this.nav.slide(a.anchor, next), b1 = this.nav.slide(slid, next);
          if (Math.hypot(next.x - b1.x, next.z - b1.z) > Math.hypot(next.x - b0.x, next.z - b0.z) + 0.25) {
            nx = a.anchor.x; nz = a.anchor.z;
          } else { nx = slid.x; nz = slid.z; }
        } else { nx = slid.x; nz = slid.z; }
      }
      a.anchor.x = nx;
      a.anchor.z = nz;
    }

    // Two RESTING souls sharing a spot: their additive halos blend into one
    // wrong-coloured flame. Nudge RENDER positions apart (anchors untouched, so
    // stations stay honest). Movers are handled above; this is the still case.
    //
    // (bug inbox 10-21 "everyone shakes on entering a room": the push used to
    // be written straight onto root.position, which the NEXT frame's set from
    // anchor + drift threw away, so the pair was shoved apart and reset every
    // frame and a knot of three or more fought itself. The wanted offset is now
    // gathered from the UNpushed positions, eased into a per-wisp offset that
    // persists, and that offset is what gets added to the root.)
    const MIN_D = 0.5;
    const n = this.wisps.length;
    const tgtX = new Array<number>(n).fill(0);
    const tgtZ = new Array<number>(n).fill(0);
    for (let i = 0; i < n; i++) {
      const a = this.wisps[i];
      if (!a.root.isEnabled() || (a.route && a.route.length > 0)) continue;
      for (let j = i + 1; j < n; j++) {
        const b = this.wisps[j];
        if (!b.root.isEnabled() || (b.route && b.route.length > 0)) continue;
        // One hold (setBound): the pair are MEANT to be this close.
        if (a.bound !== null && a.bound === b.bound) continue;
        if (Math.abs(a.anchor.y - b.anchor.y) > 1.5) continue; // other floor
        // Measured between the PLACED anchors, never the drawn roots (bug
        // inbox 10-21, "the afraid ones shake violently"): the root carries
        // the mood's tremble, so two souls on one spot swapped sides at ~3 Hz
        // and the push flipped with them - a 6 mm shiver became a half-metre
        // thrash. Anchors stand still, so the split is stable (and the
        // perfectly-stacked case takes the per-pair direction below).
        let dx = b.anchor.x - a.anchor.x;
        let dz = b.anchor.z - a.anchor.z;
        const d = Math.hypot(dx, dz);
        if (d >= MIN_D) continue;
        if (d < 1e-4) {
          // Perfectly stacked: split along a stable per-pair direction.
          dx = Math.cos(a.phase - b.phase);
          dz = Math.sin(a.phase - b.phase);
        } else {
          dx /= d;
          dz /= d;
        }
        const aPlanted = posePlanted(a.poseKind) || (a.poseNext !== null && posePlanted(a.poseNext));
        const bPlanted = posePlanted(b.poseKind) || (b.poseNext !== null && posePlanted(b.poseNext));
        if (aPlanted && bPlanted) continue;
        const gap = MIN_D - d;
        if (aPlanted) { tgtX[j] += dx * gap; tgtZ[j] += dz * gap; }
        else if (bPlanted) { tgtX[i] -= dx * gap; tgtZ[i] -= dz * gap; }
        else {
          const push = gap / 2;
          tgtX[i] -= dx * push;
          tgtZ[i] -= dz * push;
          tgtX[j] += dx * push;
          tgtZ[j] += dz * push;
        }
      }
    }
    const sepK = 1 - Math.exp(-dt * 6);
    for (let i = 0; i < n; i++) {
      const w = this.wisps[i];
      // Movers and the hidden carry no offset; theirs eases away.
      const live = w.root.isEnabled() && !(w.route && w.route.length > 0);
      let tx = live ? tgtX[i] : 0;
      let tz = live ? tgtZ[i] : 0;
      if (live && this.nav && (tx !== 0 || tz !== 0) && !posePlanted(w.poseKind)) {
        const slid = this.nav.slide(w.anchor, new Vector3(w.anchor.x + tx, w.anchor.y, w.anchor.z + tz));
        tx = slid.x - w.anchor.x;
        tz = slid.z - w.anchor.z;
      }
      w.sepX += (tx - w.sepX) * sepK;
      w.sepZ += (tz - w.sepZ) * sepK;
      if (Math.abs(w.sepX) < 1e-4 && tx === 0) w.sepX = 0;
      if (Math.abs(w.sepZ) < 1e-4 && tz === 0) w.sepZ = 0;
      // root.position was reset from anchor + drift this frame; the offset is
      // laid on top, so the bodies rest apart without a snap. A body that
      // sets off keeps its offset while it eases to nothing (Argon 10-21: a
      // hard zero on the first moving frame jumped it sideways); only a
      // hidden one drops it at once.
      if (!w.root.isEnabled()) {
        w.sepX = 0;
        w.sepZ = 0;
      } else if (w.sepX !== 0 || w.sepZ !== 0) {
        w.root.position.x += w.sepX;
        w.root.position.z += w.sepZ;
      }
    }

    // The streaks, last: every position is settled by now. One draw call for
    // the whole room, and the mesh is built lazily so a world that never
    // blinks never pays for it at all.
    if (blinkTrails.length > 0 || this.trails) {
      if (!this.trails) this.trails = new BlinkTrails(this.scene);
      this.trails.writeFrame(
        blinkTrails,
        this.scene.activeCamera?.globalPosition ?? null,
      );
    }
  }

  /**
   * A halo material this wisp OWNS, built from scratch rather than cloned.
   *
   * The halo is a flat plane that only reads as a glow because a radial
   * gradient rides on it as both emissive and opacity. Cloning the shared
   * material to get an easable copy dropped that gradient, and a halo with no
   * gradient is exactly what it is underneath: a hard-edged, solid, brightly
   * coloured RECTANGLE standing behind the soul — reported from play as "a box
   * around some characters", and reproduced here (hiding the halos made the
   * boxes vanish while the teardrop flames stayed).
   *
   * Built explicitly, the texture cannot go missing.
   */
  private ownedHaloMat(id: string, color: Color3): StandardMaterial {
    const m = new StandardMaterial(`wisp:${id}:mood:halo`, this.scene);
    const tex = this.haloTexture();
    m.emissiveTexture = tex;
    m.opacityTexture = tex;
    m.emissiveColor = color.clone();
    m.disableLighting = true;
    m.alphaMode = Constants.ALPHA_ADD;
    m.disableDepthWrite = true;
    m.backFaceCulling = false;
    m.imageProcessingConfiguration = rawImageProcessing();
    return m;
  }

  /** The same, for the flame CORE: an owned copy that keeps its own colour. */
  private ownedCoreMat(id: string, color: Color3): StandardMaterial {
    const m = new StandardMaterial(`wisp:${id}:mood:core`, this.scene);
    m.emissiveColor = color.clone();
    m.disableLighting = true;
    m.imageProcessingConfiguration = rawImageProcessing();
    return m;
  }

  private coreMat(color: Color3): StandardMaterial {
    const key = color.toHexString();
    let m = this.coreMats.get(key);
    if (!m) {
      m = new StandardMaterial(`mat:wispcore:${key}`, this.scene);
      m.emissiveColor = color;
      m.disableLighting = true;
      m.imageProcessingConfiguration = rawImageProcessing();
      this.coreMats.set(key, m);
    }
    return m;
  }

  private haloMat(color: Color3): StandardMaterial {
    const key = color.toHexString();
    let m = this.haloMats.get(key);
    if (!m) {
      m = new StandardMaterial(`mat:wisphalo:${key}`, this.scene);
      const tex = this.haloTexture();
      m.emissiveTexture = tex;
      m.opacityTexture = tex;
      m.emissiveColor = color;
      m.disableLighting = true;
      m.alphaMode = Constants.ALPHA_ADD;
      m.disableDepthWrite = true;
      m.backFaceCulling = false;
      m.imageProcessingConfiguration = rawImageProcessing();
      this.haloMats.set(key, m);
    }
    return m;
  }

  /**
   * One shared radial-gradient sprite for every halo.
   *
   * The gradient dies at 78% of the half-width, NOT at the quad's edge, and
   * the wrap mode is CLAMP. Both guard the same failure: a halo is a flat
   * camera-facing rectangle that only reads as a glow while its border is
   * genuinely transparent. Ending the falloff exactly at the edge leaves the
   * outermost texels a hair above zero, and additive blending in a lit room
   * turns that hair into the quad's own straight edges — a coloured BOX behind
   * the soul, which is what play reported. A dead margin cannot do that.
   * 128px so the ramp has room to be smooth at close range, where these
   * artefacts show.
   */
  private haloTexture(): DynamicTexture {
    if (this.halo) return this.halo;
    const size = 128;
    const tex = new DynamicTexture('wisphalo', size, this.scene, false);
    const g = tex.getContext() as CanvasRenderingContext2D;
    const grad = g.createRadialGradient(size / 2, size / 2, 2,
                                        size / 2, size / 2, size * 0.39);
    grad.addColorStop(0, 'rgba(255,255,255,0.9)');
    grad.addColorStop(0.35, 'rgba(255,255,255,0.28)');
    grad.addColorStop(0.82, 'rgba(255,255,255,0.03)');
    grad.addColorStop(1, 'rgba(255,255,255,0)');
    g.clearRect(0, 0, size, size);
    g.fillStyle = grad;
    g.fillRect(0, 0, size, size);
    tex.update();
    tex.wrapU = Constants.TEXTURE_CLAMP_ADDRESSMODE;
    tex.wrapV = Constants.TEXTURE_CLAMP_ADDRESSMODE;
    tex.hasAlpha = true;
    this.halo = tex;
    return tex;
  }
}
