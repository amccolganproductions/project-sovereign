import { Bone, Matrix, Quaternion, Scene, Skeleton, Vector3 } from '@babylonjs/core';
import type { Mesh } from '@babylonjs/core';
import { BONE, type BuiltFigure } from './ghostFigure';

/**
 * The pose rig — how a ghost figure sits, lies, kneels and works.
 *
 * Until this existed, `setPosture` lowered the whole mesh: -0.35 for seated,
 * -0.62 for lying. A seated soul was a standing spectre sunk into the floor,
 * which is why it read as *sinking* rather than sitting, and why a body at a
 * table could never look like it was working at one. The figure is a single
 * continuous swept garment with no joint anywhere, so nothing about it could
 * bend. This module gives it four.
 *
 * WHY REAL BONES rather than more of ghostShader's pseudo-bone arms: the mood
 * aura is a HighlightLayer, and its mask is rendered by Babylon's
 * `glowMapGeneration` shader, NOT by the ghost material. That shader includes
 * <bonesVertex>, so it skins — but it knows nothing of a bespoke uniform. Bend
 * the body with hand-rolled uniforms and the aura keeps drawing a STANDING
 * figure: a mood-coloured ghost hanging below every seated soul. Bones are the
 * one deformation both shaders agree on. They also cost nothing per soul that
 * uniforms would not: four matrices, no extra draw call, no extra geometry.
 *
 * The bend is applied to the WORLD matrix at the very end of the vertex stage
 * (see ghostShader), so the wind, the fold envelope, the brim gating and the
 * crown taper all still run in the rest frame and behave in every pose exactly
 * as they behave standing.
 *
 * SIGN CONVENTION, and it is not intuitive. Every joint is a rotation about
 * local X, and Babylon is left-handed, so a POSITIVE angle carries +Y toward
 * +Z (the figure's front). What that means depends on which way the limb
 * points from its pivot:
 *   - the torso points UP from the waist, so leaning forward is POSITIVE;
 *   - the thigh and shin point DOWN, so swinging them forward is NEGATIVE.
 * Hence a seat is `hip: -1.25` (thigh forward into a lap) with `knee: +1.25`
 * (shin swung back the same amount, returning it to vertical). That equal and
 * opposite pair is the single number that makes a seated robe read: a lap
 * projecting forward and a skirt falling from the knees.
 */

export type PoseKind =
  | 'stand' | 'seat' | 'rest' | 'kneel' | 'work' | 'warm' | 'gaze' | 'ride'
  // Held joint poses (the pose epic): two bodies, upright, near-stand —
  // what reads is proximity + facing + ARMS, not the spine.
  | 'embrace' | 'kiss' | 'dance'
  // Hand in hand (deed channel A2's hold_hands): upright, side by side,
  // the hands low and out toward the partner — together, and nothing more.
  | 'handhold'
  // THE BIND RIGS (Epic B's shapes: db/bind_rules VARIANTS, placed by
  // InteriorTier.shapeFor). Each is one body's half of a two-body hold. The
  // read is the same as the upright rigs above — proximity, facing and where
  // the arms go — never the body itself: these are robed figures, clothed
  // throughout, and nothing here moves beyond a breath.
  //   seated:  lap_host (a partner on the lap, arms about her), lap_side /
  //            lap_face / lap_away (on a seated lap, three ways), astride
  //            (upright on a lying partner's hips), seat_hands (hand in hand
  //            on a bench), seat_kiss (seated beside, leaning in)
  //   lying:   beneath (on the back, arms up about the one above), prone
  //            (lying on the partner, propped), side_r / side_l (rolled onto
  //            the side toward a partner in the bed's other place — toward
  //            the body's own +X / -X), rest_hands (abed, hand in hand)
  //   kneeling: kneel_hold (facing, holding), kneel_waist (arms about a
  //            standing waist), kneel_up (before a standing partner, hands
  //            raised), kneel_lap (at a seated partner's feet, hands on the
  //            lap), all_fours (bent forward on hands and knees),
  //            kneel_behind (close behind, hands at the waist)
  //   standing: hold_behind (holding from behind), held_front (held from
  //            behind, hands over the holder's), held_low (hands down to a
  //            kneeling partner), twirl (a dance turn: the joined hands
  //            raised), aloof (turned away, arms drawn in)
  //   bed-council (logs/arm-outdoors/CLIP_CONTRACT.md): seat_embrace (seated
  //            beside, holding); lie_embrace_* / lie_kiss_* (lying, rolled
  //            toward the partner as side_r / side_l, the arms or the head
  //            to them); spoon_back_* (the one behind in a spoon, rolled the
  //            front one's way, an arm over them; the front one is side_*)
  | 'lap_host' | 'lap_side' | 'lap_face' | 'lap_away' | 'astride'
  | 'seat_hands' | 'seat_kiss' | 'seat_embrace'
  | 'beneath' | 'prone' | 'side_r' | 'side_l' | 'rest_hands'
  | 'lie_embrace_r' | 'lie_embrace_l' | 'lie_kiss_r' | 'lie_kiss_l' | 'spoon_back_r' | 'spoon_back_l'
  | 'kneel_hold' | 'kneel_waist' | 'kneel_up' | 'kneel_lap' | 'all_fours' | 'kneel_behind'
  | 'hold_behind' | 'held_front' | 'held_low' | 'twirl' | 'aloof';

/**
 * What a pose rests ON — the one fact contact, planting and the legacy float
 * all derive from. `seat`: the sit bones on a surface; `kneel`: the knees on
 * the floor; `rest`: the body along a mattress; `stand`: the soles.
 */
export type PoseFamily = 'stand' | 'seat' | 'kneel' | 'rest';

const FAMILY: Record<PoseKind, PoseFamily> = {
  stand: 'stand', gaze: 'stand', warm: 'stand', work: 'stand',
  embrace: 'stand', kiss: 'stand', dance: 'stand', handhold: 'stand',
  hold_behind: 'stand', held_front: 'stand', held_low: 'stand', twirl: 'stand', aloof: 'stand',
  seat: 'seat', ride: 'seat',
  lap_host: 'seat', lap_side: 'seat', lap_face: 'seat', lap_away: 'seat', astride: 'seat',
  seat_hands: 'seat', seat_kiss: 'seat', seat_embrace: 'seat',
  kneel: 'kneel', kneel_hold: 'kneel', kneel_waist: 'kneel', kneel_up: 'kneel',
  kneel_lap: 'kneel', all_fours: 'kneel', kneel_behind: 'kneel',
  rest: 'rest', beneath: 'rest', prone: 'rest', side_r: 'rest', side_l: 'rest', rest_hands: 'rest',
  lie_embrace_r: 'rest', lie_embrace_l: 'rest', lie_kiss_r: 'rest', lie_kiss_l: 'rest',
  spoon_back_r: 'rest', spoon_back_l: 'rest',
};

/** The side a lying kind is rolled onto: +1 toward the body's own +X (side_r and
 *  its pair kinds), -1 toward -X, 0 not rolled (on the back, face down). */
export function lyingSide(kind: PoseKind): 1 | -1 | 0 {
  if (kind === 'side_r' || kind === 'lie_embrace_r' || kind === 'lie_kiss_r' || kind === 'spoon_back_r') return 1;
  if (kind === 'side_l' || kind === 'lie_embrace_l' || kind === 'lie_kiss_l' || kind === 'spoon_back_l') return -1;
  return 0;
}

export function poseFamily(kind: PoseKind): PoseFamily {
  return FAMILY[kind] ?? 'stand';
}

/**
 * Does this pose sit or lie ON a furnishing (or on another body) — so it may
 * only ever be set WITH a contact's surfaceY? THE BED-SEATS LAW: a seat or a
 * rest set without one settles onto the floor. Every seat- and rest-family
 * bind rig inherits the law; the kneels and the standing rigs are on the
 * boards and need nothing.
 */
export function poseNeedsSurface(kind: PoseKind): boolean {
  const f = poseFamily(kind);
  return f === 'seat' || f === 'rest';
}

/** The four joint angles, in radians about each bone's local X. */
export interface PoseRig {
  /** Whole-body pitch at the pelvis. Negative lays the body BACK — the head
   *  travels to -Z, which is where every bed in interiorProps puts its pillow
   *  and its headboard, so a lying figure faces the right way for free. */
  pitch: number;
  /** Torso lean above the waist. Positive leans forward, over a work surface. */
  lean: number;
  /** Hip flex. Negative swings the thigh forward into a lap. */
  hip: number;
  /** Knee flex, relative to the thigh. Positive folds the shin backward. */
  knee: number;
  /** Roll about the body's OWN long axis, applied before the pitch: a lying
   *  body turned onto its side. Positive turns the front toward the body's
   *  own +X. (Bones rotate about X by default; the roll is why the pelvis is
   *  driven by a quaternion — an Euler cannot put Y before X.) */
  roll?: number;
  /** Shoulders turned on the hips (torso yaw), held: a body sitting sideways
   *  on a lap turns its chest to the one it sits on. */
  twist?: number;
}

export const POSES: Record<PoseKind, PoseRig> = {
  // On the feet. `gaze` is standing at a window; the looking is the camera's
  // business, not the body's.
  stand: { pitch: 0, lean: 0, hip: 0, knee: 0 },
  gaze: { pitch: 0, lean: 0, hip: 0, knee: 0 },
  // Hands out to a fire: barely a lean, because leaning INTO a hearth reads as
  // falling in. The arms do this pose's work, not the spine.
  warm: { pitch: 0, lean: 0.04, hip: 0, knee: 0 },
  // Over a table. Eight degrees is not much and it does not need to be: paired
  // with standing at the right HEIGHT for the surface, it is the whole pose.
  work: { pitch: 0, lean: 0.14, hip: 0, knee: 0 },
  // The lap. See the sign note above for why these two are equal and opposite.
  seat: { pitch: 0, lean: 0.06, hip: -1.25, knee: 1.25 },
  // Astride a saddle: hip flexed forward, knee folded back, slight forward lean.
  ride: { pitch: 0, lean: 0.08, hip: -0.95, knee: 1.05 },
  // On the knees: thigh near vertical, shins folded back under the body, which
  // drops the whole figure by roughly a shin. Mostly hidden under a robe — what
  // reads is the drop and the pooled hem.
  kneel: { pitch: 0, lean: 0.05, hip: -0.10, knee: 1.5 },
  // Laid out. Not flat: 85 degrees with the head propped, because the interior
  // camera looks steeply DOWN and a body at a true right angle foreshortens
  // into an unreadable lozenge. The lean is the pillow.
  rest: { pitch: -1.48, lean: 0.2, hip: -0.12, knee: 0.1 },
  // Held joint poses: upright, the smallest of leans toward the partner.
  // The READ is two bodies close, facing, arms wrapped/joined (poseArms) —
  // a folded spine here would collapse into the other figure.
  embrace: { pitch: 0, lean: 0.10, hip: 0, knee: 0 },
  kiss: { pitch: 0, lean: 0.16, hip: 0, knee: 0 },
  dance: { pitch: 0, lean: 0.05, hip: 0, knee: 0 },
  handhold: { pitch: 0, lean: 0.02, hip: 0, knee: 0 },

  // THE BIND RIGS. Joint angles only; what each MEANS is the arms (poseArms)
  // and the place InteriorTier.shapeFor gives the body.
  // -- seated --------------------------------------------------------------
  // Holding someone on the lap: the seat, a shade more upright.
  lap_host: { pitch: 0, lean: 0.02, hip: -1.25, knee: 1.25 },
  // Across a lap, chest turned in to him. The twist is the whole read of
  // "sideways ON someone" rather than "beside someone".
  lap_side: { pitch: 0, lean: 0.04, hip: -1.3, knee: 1.3, twist: 0.6 },
  // Facing him on his lap: knees drawn up on the seat either side, so the
  // shins fold back rather than hanging through his.
  lap_face: { pitch: 0, lean: 0.1, hip: -1.35, knee: 2.0 },
  // Sitting back against him, facing his way.
  lap_away: { pitch: 0, lean: -0.06, hip: -1.25, knee: 1.25 },
  // Upright on a lying partner's hips: thighs down and forward, the knees on
  // the mattress either side, the shins folded back along it.
  astride: { pitch: 0, lean: 0.1, hip: -0.45, knee: 1.75 },
  seat_hands: { pitch: 0, lean: 0.04, hip: -1.25, knee: 1.25 },
  // Seated beside, leaning in (the kiss at the bench).
  seat_kiss: { pitch: 0, lean: 0.2, hip: -1.25, knee: 1.25 },
  seat_embrace: { pitch: 0, lean: 0.12, hip: -1.25, knee: 1.25 },
  // -- lying ---------------------------------------------------------------
  // On the back, as `rest`; the arms rise to the one above.
  beneath: { pitch: -1.48, lean: 0.22, hip: -0.12, knee: 0.1 },
  // Lying ON the partner, face down, the chest barely raised. Kept low and
  // flat on purpose: any prop or bend lifts the flared hem off the one
  // beneath into a sail. bed-council (CLIP_CONTRACT.md): turned over by its
  // own ROLL and laid BACK, so the head goes to -Z like every lying pose and
  // the root keeps the bed's heading (the 3D Rest_Prone_Loop's own); it was
  // pitched forward (head to +Z) with the root turned half round in
  // InteriorTier.shapeFor, which BA2 drops in the same merge.
  prone: { pitch: -1.5, lean: -0.06, hip: 0.02, knee: 0.12, roll: Math.PI },
  // Turned toward the partner in the bed's other place. Well short of a
  // quarter turn, on purpose: the cloak flares to twice the shoulders at the
  // hem, and rolled onto its side that flare stands up off the mattress like
  // a sail. A third of a turn reads as "turned to her" and stays a body.
  side_r: { pitch: -1.48, lean: 0.18, hip: -0.22, knee: 0.3, roll: 0.55 },
  side_l: { pitch: -1.48, lean: 0.18, hip: -0.22, knee: 0.3, roll: -0.55 },
  rest_hands: { pitch: -1.48, lean: 0.2, hip: -0.12, knee: 0.1 },
  // The lying pair kinds are the side rolls (the arms say the rest).
  lie_embrace_r: { pitch: -1.48, lean: 0.18, hip: -0.22, knee: 0.3, roll: 0.55 },
  lie_embrace_l: { pitch: -1.48, lean: 0.18, hip: -0.22, knee: 0.3, roll: -0.55 },
  lie_kiss_r: { pitch: -1.48, lean: 0.22, hip: -0.22, knee: 0.3, roll: 0.55 },
  lie_kiss_l: { pitch: -1.48, lean: 0.22, hip: -0.22, knee: 0.3, roll: -0.55 },
  spoon_back_r: { pitch: -1.48, lean: 0.18, hip: -0.3, knee: 0.4, roll: 0.55 },
  spoon_back_l: { pitch: -1.48, lean: 0.18, hip: -0.3, knee: 0.4, roll: -0.55 },
  // -- kneeling ------------------------------------------------------------
  kneel_hold: { pitch: 0, lean: 0.12, hip: -0.1, knee: 1.5 },
  // Upright on the knees, face at the other's waist.
  kneel_waist: { pitch: 0, lean: -0.04, hip: -0.06, knee: 1.5 },
  kneel_up: { pitch: 0, lean: 0.02, hip: -0.08, knee: 1.5 },
  // At a seated partner's feet, leaning in to the lap.
  kneel_lap: { pitch: 0, lean: 0.2, hip: -0.12, knee: 1.5 },
  // On hands and knees: the whole body tipped forward at the pelvis, the
  // thigh swung back by the same amount (vertical again, so the knee is
  // where a kneel's knee is and the contact holds), the shin along the floor.
  all_fours: { pitch: 1.3, lean: 0.12, hip: -1.3, knee: 1.55 },
  kneel_behind: { pitch: 0, lean: 0.16, hip: -0.1, knee: 1.5 },
  // -- standing ------------------------------------------------------------
  hold_behind: { pitch: 0, lean: 0.08, hip: 0, knee: 0 },
  held_front: { pitch: 0, lean: 0.0, hip: 0, knee: 0 },
  // Looking down at a kneeling partner.
  held_low: { pitch: 0, lean: 0.12, hip: 0, knee: 0 },
  twirl: { pitch: 0, lean: 0.02, hip: 0, knee: 0 },
  // Turned away: a little drawn in on itself.
  aloof: { pitch: 0, lean: 0.06, hip: 0, knee: 0 },
};

const clamp01 = (v: number): number => Math.min(1, Math.max(0, v));

/**
 * Local y of the part of the body that TOUCHES, for each pose — the sole on
 * the boards, the sit bones on a seat, the knees on the floor, the back on a
 * mattress. Contact is derived from these and the furniture's own surface
 * height; it is never a magic offset, and never the mesh's bounding box, which
 * is the rest pose no matter how the body is posed.
 */
/**
 * Is this body RESTING ON something — a bench, its knees, a mattress?
 *
 * The same three poses `contactLocalY` gives a contact other than the sole,
 * and the distinction the idle drift needs: a soul on its feet may wander a
 * hand's breadth as it stands and breathes, but a seated one is held by the
 * furniture. Drifting them alike set the whole hall rocking gently in its
 * chairs. `stand`, `work`, `warm` and `gaze` are all upright and keep it.
 */
export function posePlanted(kind: PoseKind): boolean {
  return poseFamily(kind) !== 'stand';
}

export function contactLocalY(kind: PoseKind, built: BuiltFigure): number {
  switch (poseFamily(kind)) {
    case 'seat':
      // The sit bones ride a little under the hip landmark.
      return built.hipY - 0.03 * built.H;
    case 'kneel':
      // A kneel's thigh hangs (near) vertical from the hip — all_fours
      // included: its pelvis tips forward and its thigh swings back by the
      // same angle — so the knee is where it stands at rest.
      return built.kneeY;
    case 'rest': {
      // Pitched flat, what meets the mattress is the BACK — half a torso depth
      // behind the spine, which the pitch has turned into "below". Rolled onto
      // the side it is the hip's half-WIDTH instead (about 1.15x the depth on
      // these bodies); face down it is the front, which is as deep as the back.
      const r = POSES[kind]?.roll ?? 0;
      return built.hipY - built.backZ * (Math.abs(Math.cos(r)) + 1.15 * Math.abs(Math.sin(r)));
    }
    default:
      // The notional sole. The garment hem floats 0.075*H above it, because
      // these people have no feet.
      return built.soleY;
  }
}

/** A figure's own skeleton. One per soul: bones are per-mesh uniforms, and two
 *  souls on the same bench are not in the same pose at the same instant. */
export interface FigureRig {
  readonly skeleton: Skeleton;
  /** Blend from the rest pose (0) to `kind` (1). Cheap enough to call every
   *  frame — four matrix composes — so the settle eases through it.
   *  `bend` is the GESTURE channel: an additive forward pitch in radians
   *  (hip-hinge + spine, 35/65) layered over whatever pose is held — a bow
   *  from a chair bends exactly like a bow from the boards. Negative bends
   *  straighten or recoil. `sway` turns the SHOULDERS (torso yaw) — the
   *  head-shake, the shy turning-aside. Both zero-cost when zero. */
  apply(kind: PoseKind, blend: number, bend?: number, sway?: number): void;
  /**
   * Where the crown of the head ACTUALLY is, in the figure's own (unscaled)
   * space, for the pose currently applied.
   *
   * The head is not a bone — it rides the torso — so a posed crown is the rest
   * crown carried through the torso's skinning matrix. Anything that wants to
   * sit ON a head (the name plate, the face pip, a speech bubble) has to ask
   * for it every frame: a seated body's crown drops the better part of half a
   * metre and leans forward, and a fixed height read as a face hanging in the
   * air above its soul. Writes into `out` and returns it — called per soul per
   * frame, so it allocates nothing.
   */
  crown(out: Vector3): Vector3;
  /**
   * A point and a turn in the TORSO's own frame (origin at the waist, +Y up
   * the spine, +Z the front), carried to the figure's (unscaled) space for
   * the pose applied now — what a thing held against the chest rides (the
   * performer's instrument: render/performance.ts INSTRUMENT_HOLD). Writes
   * `outPos` and `outRot`; allocates nothing.
   */
  torsoFrame(local: Vector3, localRot: Quaternion, outPos: Vector3, outRot: Quaternion): void;
  dispose(): void;
}

export function makeFigureRig(scene: Scene, built: BuiltFigure, mesh: Mesh): FigureRig {
  const skeleton = new Skeleton(`${mesh.name}:rig`, `${mesh.name}:rig`, scene);
  // Babylon defaults this TRUE, which would give every soul in a hall its own
  // little bone texture — dozens of texture binds for four matrices apiece.
  // Forced off, the bones ride the mBones uniform array instead.
  skeleton.useTextureToStoreBoneMatrices = false;

  // Rest matrices are pure translations, so at rest each bone's absolute
  // transform equals its bind transform, the difference matrix is identity and
  // the skin reproduces the mesh exactly. That is the zero-regression baseline
  // the figure-view spec pins.
  //
  // Creation order IS the matricesIndices encoding — keep it in step with BONE
  // in ghostFigure.ts.
  const up = (y: number): Matrix => Matrix.Translation(0, y, 0);
  const pelvis = new Bone('pelvis', skeleton, null, up(built.hipY));
  const torso = new Bone('torso', skeleton, pelvis, up(built.waistY - built.hipY));
  // The thigh shares the pelvis's origin: the hip is one joint, and giving the
  // thigh its own offset would only move the pivot off the hip landmark.
  const thigh = new Bone('thigh', skeleton, pelvis, up(0));
  const shin = new Bone('shin', skeleton, thigh, up(built.kneeY - built.hipY));
  const bones = [pelvis, torso, thigh, shin];

  mesh.skeleton = skeleton;
  mesh.numBoneInfluencers = 2;

  // Owned scratch, so a per-frame blend allocates nothing.
  const rot = [new Vector3(), new Vector3(), new Vector3(), new Vector3()];
  // The pelvis rides a quaternion so a ROLL (a body turned onto its side)
  // can come before the pitch; with no roll it is the same X rotation the
  // Euler gave.
  const qPitch = new Quaternion();
  const qRoll = new Quaternion();
  const qPelvis = new Quaternion();
  const AXIS_X = new Vector3(1, 0, 0);
  const AXIS_Y = new Vector3(0, 1, 0);

  // Per-soul variation, so forty seated bodies aren't a photocopier: the
  // SAME soul folds the same way every time (seeded from the mesh name,
  // which carries the cid), two souls differ by a few degrees. Hip and knee
  // scale TOGETHER so `knee = -hip` still returns the shin to vertical —
  // the one relation that makes a lap read. Poses that don't bend get no
  // jitter at all: stand's zeros stay zeros, and every pinned rest-pose
  // metric (hood 305px among them) is untouched.
  let jh = 2166136261;
  for (let i = 0; i < mesh.name.length; i++) {
    jh ^= mesh.name.charCodeAt(i);
    jh = Math.imul(jh, 16777619);
  }
  const foldJit = 0.96 + 0.08 * (((jh >>> 0) % 1000) / 1000);
  const leanJit = ((((jh >>> 10) % 1000) / 1000) - 0.5) * 0.06;

  // The crown as an offset ABOVE THE TORSO'S OWN ORIGIN, which is the waist:
  // the torso bone already carries the waist height, so handing it the full
  // tipY counted that height twice and hung the anchor most of a metre over
  // everyone's head. Measured in play: a body rooted at y=3.4 with its heart
  // (torsoY) at 4.2 was given a crown at 5.16.
  const crownAboveWaist = new Vector3(0, built.tipY - built.waistY, 0);
  const torsoRotScratch = new Quaternion();

  return {
    skeleton,
    torsoFrame(local, localRot, outPos, outRot) {
      // As crown(): getAbsoluteMatrix() is bone -> mesh space.
      const m = torso.getAbsoluteMatrix();
      Vector3.TransformCoordinatesToRef(local, m, outPos);
      m.decompose(undefined, torsoRotScratch, undefined);
      torsoRotScratch.multiplyToRef(localRot, outRot);
    },
    crown(out) {
      // getAbsoluteMatrix() is bone -> MESH space, so this is unambiguous: at
      // rest it is a pure translation to the waist and the offset above lands
      // exactly on tipY (a standing figure is untouched); posed, the crown
      // swings with the torso as the body folds. getFinalMatrix() is the
      // SKINNING matrix — identity at rest, which is precisely why the first
      // attempt looked right until anybody sat down.
      Vector3.TransformCoordinatesToRef(crownAboveWaist, torso.getAbsoluteMatrix(), out);
      return out;
    },
    apply(kind, blend, bend = 0, sway = 0) {
      const p = POSES[kind] ?? POSES.stand;
      const k = clamp01(blend);
      const bends = p.hip !== 0 || p.pitch !== 0;
      rot[BONE.torso].set((p.lean + (bends ? leanJit : 0)) * k + bend * 0.65,
                          sway + (p.twist ?? 0) * k, 0);
      rot[BONE.thigh].set(p.hip * foldJit * k, 0, 0);
      rot[BONE.shin].set(p.knee * foldJit * k, 0, 0);
      Quaternion.RotationAxisToRef(AXIS_X, p.pitch * k + bend * 0.35, qPitch);
      Quaternion.RotationAxisToRef(AXIS_Y, (p.roll ?? 0) * k, qRoll);
      // qPitch * qRoll applies the ROLL first (measured: roll +90 then pitch
      // back lays the head to -Z with the front facing +X).
      qPitch.multiplyToRef(qRoll, qPelvis);
      pelvis.rotationQuaternion = qPelvis;
      for (let i = 1; i < bones.length; i++) bones[i].rotation = rot[i];
      // The scene prepares skeletons of ACTIVE meshes; preparing here as well
      // keeps the bench (which drives poses outside the render loop) honest.
      // prepare() early-outs when nothing is dirty.
      skeleton.prepare();
    },
    dispose() {
      skeleton.dispose();
    },
  };
}

/**
 * Arm angles per pose. The "arms" are not limbs — cloakArm paints the arm
 * attribute onto the CLOAK's side vertices, so these swing a lobe of cloth
 * where an arm is underneath it. That is the whole vocabulary available: busy
 * hands read as the garment's sides working, never as a hand on a table.
 *
 * `.x` is swing (negative forward/up), `.z` is spread (positive out for the
 * left, negative out for the right). Rates are deliberately incommensurate
 * within each pose — 2.60 against 2.13, 0.50 against 0.47 — so a soul's two
 * sides never lock into symmetry, which is what reads as stiff. `phase`
 * de-syncs one soul from the next.
 *
 * `stir` scales the MOTION only, never the held angle. A stopped world must
 * hold its breath without un-posing anybody: hands stay out at the fire, they
 * simply stop stirring. That distinction is why stir is threaded in here
 * instead of being applied to the result by the caller.
 */
export function poseArms(
  kind: PoseKind,
  rt: number,
  phase: number,
  stir: number,
  outL: Vector3,
  outR: Vector3,
): void {
  const p = phase;
  const s = stir;
  switch (kind) {
    case 'work':
      // Forward and down over the surface, two rates, never mirrored.
      outL.set(-0.3 + 0.1 * s * Math.sin(rt * 2.6 + p), 0, 0.06);
      outR.set(-0.3 + 0.1 * s * Math.sin(rt * 2.13 + p + 1.9), 0, -0.05);
      break;
    case 'warm':
      // Held out to the fire and OPEN, almost still. Stillness is the tell:
      // you do not wave your hands at a hearth, you hold them there.
      outL.set(-0.42 + 0.03 * s * Math.sin(rt * 0.5 + p), 0, 0.16);
      outR.set(-0.42 + 0.03 * s * Math.sin(rt * 0.47 + p + 0.8), 0, -0.16);
      break;
    case 'embrace':
      // Both arms forward and IN, around the partner — near still; an
      // embrace that waves reads as drowning.
      outL.set(-0.52 + 0.02 * s * Math.sin(rt * 0.4 + p), 0, 0.10);
      outR.set(-0.52 + 0.02 * s * Math.sin(rt * 0.37 + p + 0.9), 0, -0.10);
      break;
    case 'kiss':
      // Tighter and stiller yet — the hands hold, they do not move.
      outL.set(-0.46 + 0.01 * s * Math.sin(rt * 0.3 + p), 0, 0.06);
      outR.set(-0.46 + 0.01 * s * Math.sin(rt * 0.28 + p + 1.1), 0, -0.06);
      break;
    case 'dance':
      // One arm out (joined hands), one in (the partner's waist), with a
      // slow incommensurate sway — the only held pose with real motion.
      outL.set(-0.34 + 0.06 * s * Math.sin(rt * 0.9 + p), 0,
               0.42 + 0.05 * Math.sin(rt * 0.63 + p));
      outR.set(-0.5 + 0.05 * s * Math.sin(rt * 0.77 + p + 0.7), 0, -0.12);
      break;
    case 'handhold':
      // Hand in hand, side by side: both hands low and a little out. A wisp
      // told the partner's side (setHoldSide) takes only the NEAR one of
      // these (poseOneHand); one that cannot say keeps both reaching.
      outL.set(-0.1 + 0.01 * s * Math.sin(rt * 0.35 + p), 0, 0.3);
      outR.set(-0.1 + 0.01 * s * Math.sin(rt * 0.33 + p + 0.9), 0, -0.3);
      break;
    case 'seat': {
      // A meal. The SHAPE of the beat matters more than its size: a cubed
      // half-sine is a long stillness broken by one quick lift, which is how
      // someone eats. A plain sine is someone conducting.
      const lift = Math.pow(Math.max(0, Math.sin(rt * 0.28 + p)), 3) * s;
      outL.set(-0.1, 0, 0.03);
      outR.set(-0.18 - 0.34 * lift, 0, -0.03);
      break;
    }
    case 'ride':
      // Hands held forward holding the reins, gentle cadence with the stride.
      outL.set(-0.35 + 0.03 * s * Math.sin(rt * 1.2 + p), 0, 0.08);
      outR.set(-0.35 + 0.03 * s * Math.sin(rt * 1.2 + p + 0.4), 0, -0.08);
      break;
    case 'rest':
      // Asleep: breath, and nothing else.
      outL.set(0.02 * s * Math.sin(rt * 0.35 + p), 0, 0.01);
      outR.set(0.02 * s * Math.sin(rt * 0.35 + p + 0.4), 0, -0.01);
      break;
    case 'kneel':
      // Drawn in and together — the exact opposite of warm.
      outL.set(-0.2, 0, -0.02);
      outR.set(-0.2, 0, 0.02);
      break;
    // -- THE BIND RIGS. All held and near still: a hold that waves reads as
    // struggling. L is the body's -X side, R its +X side. ------------------
    case 'lap_host':
      // About the one on his lap: forward and in, low — at her waist.
      outL.set(-0.6 + 0.015 * s * Math.sin(rt * 0.4 + p), 0, -0.12);
      outR.set(-0.6 + 0.015 * s * Math.sin(rt * 0.37 + p + 0.9), 0, 0.12);
      break;
    case 'lap_side':
      // Sideways on him, chest turned in (twist): the arm on his side (R)
      // goes up about his shoulders, the other rests across toward his chest.
      outL.set(-0.4, 0, -0.1);
      outR.set(-0.7 + 0.015 * s * Math.sin(rt * 0.33 + p), 0, -0.4);
      break;
    case 'lap_face':
      // Facing him: both arms up and in, about his neck.
      outL.set(-0.75 + 0.015 * s * Math.sin(rt * 0.35 + p), 0, -0.14);
      outR.set(-0.75 + 0.015 * s * Math.sin(rt * 0.31 + p + 1.2), 0, 0.14);
      break;
    case 'lap_away':
      // Back against him: her hands rest forward on his arms about her.
      outL.set(-0.28, 0, -0.04);
      outR.set(-0.28, 0, 0.04);
      break;
    case 'astride':
      // Hands forward and low, on the chest of the one beneath.
      outL.set(-0.42 + 0.01 * s * Math.sin(rt * 0.3 + p), 0, -0.06);
      outR.set(-0.42 + 0.01 * s * Math.sin(rt * 0.28 + p + 0.8), 0, 0.06);
      break;
    case 'seat_hands':
    case 'rest_hands':
      // Hand in hand where they sit or lie: both hands low and out, so the
      // one on the partner's side reaches them (as handhold).
      outL.set(-0.12 + 0.01 * s * Math.sin(rt * 0.35 + p), 0, 0.32);
      outR.set(-0.12 + 0.01 * s * Math.sin(rt * 0.33 + p + 0.9), 0, -0.32);
      break;
    case 'seat_kiss':
    case 'seat_embrace':
      outL.set(-0.46 + 0.01 * s * Math.sin(rt * 0.3 + p), 0, 0.06);
      outR.set(-0.46 + 0.01 * s * Math.sin(rt * 0.28 + p + 1.1), 0, -0.06);
      break;
    case 'beneath':
      // On the back, the arms rise (forward is UP when lying) about the one
      // above — at the waist, not reaching.
      outL.set(-0.62 + 0.02 * s * Math.sin(rt * 0.35 + p), 0, -0.1);
      outR.set(-0.62 + 0.02 * s * Math.sin(rt * 0.35 + p + 0.4), 0, 0.1);
      break;
    case 'prone':
      // Face down on them: forward is DOWN, so the arms go about the one
      // beneath.
      outL.set(-0.5, 0, -0.16);
      outR.set(-0.5, 0, 0.16);
      break;
    case 'side_r':
    case 'lie_embrace_r':
    case 'lie_kiss_r':
    case 'spoon_back_r':
      // Rolled toward +X: the R side is underneath, the L side on top — the
      // upper arm drapes over the partner, the lower one tucks forward.
      outL.set(-0.75 + 0.02 * s * Math.sin(rt * 0.35 + p), 0, 0.1);
      outR.set(-0.4, 0, 0.02);
      break;
    case 'side_l':
    case 'lie_embrace_l':
    case 'lie_kiss_l':
    case 'spoon_back_l':
      outL.set(-0.4, 0, -0.02);
      outR.set(-0.75 + 0.02 * s * Math.sin(rt * 0.35 + p), 0, -0.1);
      break;
    case 'kneel_hold':
      // Kneeling face to face, holding: the embrace, a touch lower.
      outL.set(-0.55 + 0.015 * s * Math.sin(rt * 0.4 + p), 0, 0.08);
      outR.set(-0.55 + 0.015 * s * Math.sin(rt * 0.37 + p + 0.9), 0, -0.08);
      break;
    case 'kneel_waist':
      // Up and in, about the standing one's waist.
      outL.set(-0.72 + 0.015 * s * Math.sin(rt * 0.36 + p), 0, -0.12);
      outR.set(-0.72 + 0.015 * s * Math.sin(rt * 0.33 + p + 0.8), 0, 0.12);
      break;
    case 'kneel_up':
      // Before someone standing: the hands raised to theirs.
      outL.set(-0.68, 0, 0.02);
      outR.set(-0.68, 0, -0.02);
      break;
    case 'kneel_lap':
      // At a seated partner's feet: the hands forward on the lap.
      outL.set(-0.6, 0, -0.06);
      outR.set(-0.6, 0, 0.06);
      break;
    case 'all_fours':
      // Bent forward: the arms go straight down to the boards (forward is
      // DOWN with the body tipped this far).
      outL.set(-1.0, 0, 0.06);
      outR.set(-1.0, 0, -0.06);
      break;
    case 'kneel_behind':
      // Close behind a partner bent forward: the hands at her waist.
      outL.set(-0.5, 0, 0.1);
      outR.set(-0.5, 0, -0.1);
      break;
    case 'hold_behind':
      // Standing behind her: both arms forward and IN, wrapping round.
      outL.set(-0.62 + 0.015 * s * Math.sin(rt * 0.4 + p), 0, -0.2);
      outR.set(-0.62 + 0.015 * s * Math.sin(rt * 0.37 + p + 0.9), 0, 0.2);
      break;
    case 'held_front':
      // Held from behind: her hands come forward and in, over his.
      outL.set(-0.32, 0, -0.14);
      outR.set(-0.32, 0, 0.14);
      break;
    case 'held_low':
      // Standing over a kneeling partner: the hands down to them.
      outL.set(-0.42, 0, -0.04);
      outR.set(-0.42, 0, 0.04);
      break;
    case 'twirl':
      // The dance turn: one hand raised high where the two join, the other
      // out at the partner's waist.
      outL.set(-0.95 + 0.03 * s * Math.sin(rt * 0.8 + p), 0, 0.12);
      outR.set(-0.45, 0, -0.1);
      break;
    case 'aloof':
      // Turned away: the arms drawn in across the body.
      outL.set(-0.26, 0, -0.14);
      outR.set(-0.26, 0, 0.14);
      break;
    default:
      // stand / gaze keep the caller's own idle sway; signalled by zeroing.
      outL.setAll(0);
      outR.setAll(0);
  }
}

/** Hand in hand (standing, seated or abed): ONE hand reaches the partner -
 *  the wisp, told the partner's side, lets the far arm hang (law 8). */
export function poseOneHand(kind: PoseKind): boolean {
  return kind === 'handhold' || kind === 'seat_hands' || kind === 'rest_hands';
}

/** Whether `poseArms` has anything to say about this pose, or the caller
 *  should keep driving its own idle sway. */
export function poseDrivesArms(kind: PoseKind): boolean {
  return kind !== 'stand' && kind !== 'gaze';
}
