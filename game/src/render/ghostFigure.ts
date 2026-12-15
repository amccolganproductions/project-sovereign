import { Mesh, Scene, Vector3, VertexData } from '@babylonjs/core';
import type { FigureBundle } from '../net/BackendAPI';
export type { FigureBundle };

/**
 * The ghost figure — a hooded, faceless person in cloth, built entirely from
 * code. Not one lathe of rings: a small **anatomical spine** (hip, waist,
 * chest, shoulder line, neck, head) with named **garment pieces** swept over
 * it — a cowl that rises from the mantle hem, over the shoulders and around
 * the head with a real face opening; a rolled brim tube on that opening; a
 * smooth featureless head showing through it; and a gown that falls from the
 * hip as a column. The fine fabric folds are NOT geometry — they live in
 * ghostShader, running along the `drape` coordinate this builder bakes.
 *
 * Why it is shaped this way (three attempts' worth of hindsight):
 *  - A hood only reads as a hood when its EDGE is real. Cloth lofted over a
 *    crown gives a traffic cone; an opening with a rolled rim gives a hood.
 *  - A cape hangs from the SHOULDERS. Following the waist shrink-wraps the
 *    body and reads as a shirt; falling straight from the shoulder line reads
 *    as cloth.
 *  - The face behind the opening is soft and lit, never a black void. These
 *    souls are unknown, not dead.
 *
 * Every body is parameterised (age, height, shoulders, waist, hips, bust,
 * girth, buffness) so the same builder dresses a slight child, a broad smith
 * and a comely lady. Geometry is cached by quantised parameter bucket; a
 * soul's uniqueness beyond its silhouette comes from shader uniforms
 * (uSeed/uPhase), so the cache stays hot.
 */

export type AgeBucket = 'child' | 'teen' | 'adult';
export type FigureDetail = 'full' | 'far';
export type FigureSex = 'm' | 'f';

export interface FigureParams {
  age: AgeBucket;
  /** Silhouette headpiece/drape sex ('m' pointed cowl + squarer mantle; 'f' rounded wimple/veil + fuller skirt). */
  sex?: FigureSex;
  /** 0..1 within the age band (0.5 = average stature). */
  height: number;
  /** 0 narrow .. 1 massive. */
  shoulder: number;
  /** 0 narrow .. 1 heavy. */
  waist: number;
  /** 0 narrow .. 1 wide. */
  hip: number;
  /** 0 flat .. 1 ample (drives the chest sweep). */
  bust: number;
  /** Overall girth, 0 gaunt .. 1 stout. */
  girth: number;
  /** Muscular bulk: thickens sleeves and squares the shoulders. */
  buff: number;
  /** Posterior depth at the hip, 0 flat .. 1 full; 0.5 = average. Optional so
   *  every hand-built FigureParams (the defaults, figureview, the settlement
   *  grid) stays valid; absent or not a finite number reads as average (see
   *  seatOf), which builds exactly the figure every sheet had before. */
  buttocks?: number;
  /** Small integer silhouette variation (fold pattern). */
  foldSeed: number;
}

export const DEFAULT_FIGURE: FigureParams = {
  age: 'adult', height: 0.5, shoulder: 0.5, waist: 0.5, hip: 0.5,
  bust: 0.2, girth: 0.5, buff: 0.4, foldSeed: 0,
};

export const PLAYER_FIGURE_DEFAULTS: FigureParams = {
  age: 'adult', height: 0.6, shoulder: 0.55, waist: 0.45, hip: 0.45,
  bust: 0.15, girth: 0.5, buff: 0.5, foldSeed: 1,
};

/** Everything WispKit needs to hang a figure under a wisp root. */
export interface BuiltFigure {
  mesh: Mesh;
  /** Local y of the hood crown (uHeight for the shader's wind mask).
   *  NOTE this is Y(0.970) ~= 0.82*H — the hood's swept-back point, NOT the
   *  crown and NOT a stature. Never derive a joint pivot from it. */
  tipY: number;
  /** Local y of the torso midpoint (halo height). */
  torsoY: number;
  shoulderL: Vector3;
  shoulderR: Vector3;
  /** Stature this figure was built at, in local units. */
  H: number;
  /** The pose rig's pivots, in local y. LM is a table of constant fractions,
   *  so these scale with stature for free. The SOLE is the figure's true
   *  ground line: the garment hem floats 0.075*H above it, because these
   *  people have no feet. Contact — standing on boards, sitting on a seat,
   *  lying on a mattress — is measured from these, never from the mesh's
   *  bounding box, which is always the REST pose however the body is posed. */
  soleY: number;
  kneeY: number;
  hipY: number;
  waistY: number;
  /** Half-depth at the hip: how far the back sits behind the spine, which is
   *  what actually touches a mattress once the body is pitched flat. */
  backZ: number;
}

/** Piece ids, baked per-vertex; the shader reads them to tell cloth from
 *  face from rolled edge. Keep in step with PIECE_* in ghostShader.ts. */
export const PIECE = {
  hood: 0,
  brim: 1,
  head: 2,
  mantle: 3,
  gown: 4,
  sleeve: 5,
  body: 6,
} as const;

// ---------------------------------------------------------------------------
// Tuning — every number that decides the look, in one place. Lengths are
// fractions of stature H unless noted. The look-dev bench (figureview.html)
// exists to turn these knobs.
// ---------------------------------------------------------------------------

const T = {
  /** Ring resolution. 24 showed visible faceting on the hood at head zoom. */
  radial: 28,
  /** Samples around the face opening (the rim must never look polygonal). */
  brimSamples: 44,
  /** Rolled-edge tube radius, and its ring resolution. */
  brimTube: 0.0115,
  brimRing: 6,

  /** Face opening in (theta, v) space. Deliberately ASYMMETRIC: it runs far
   *  further down than up, and narrows as it falls, so the front of the cowl
   *  hangs open to the collar instead of closing in a ring under the chin. */
  faceV: 0.845,
  faceVHalfUp: 0.078,
  /** The theta half-width must clear the head's own half-width at the face,
   *  or the shell clips the cheeks. */
  faceThetaHalf: 0.86,
  /** Half-width of the front slit far below the face. Small, but never zero:
   *  the opening must not close. */
  faceSlit: 0.16,

  /** Extra radius at the back of the hood — cloth hangs off the skull. */
  hoodBackFlare: 0.16,
  /** Clearance between the skull and the hood cloth. Must stay ahead of the
   *  lean or the brow z-fights the crown — but every centimetre here also
   *  widens the hood against the shoulders, which is what turned the first
   *  cuts of this rebuild into torpedoes. */
  hoodGap: 0.018,

  /** Mantle: a cape hangs from the shoulders, so its radius stays near the
   *  shoulder half-width all the way down instead of following the waist. */
  mantleGap: 0.012,
  mantleFall: 1.0,

  /** How far the cloak sweeps out at the hem, as a multiple of the shoulder
   *  half-width. This is the billow, and it is the single biggest difference
   *  between a cloak and a column. */
  cloakFlare: 2.05,
  /** The hem rises and falls around the body rather than sitting at one
   *  height — a level hem draws a ruled line across the bottom. */
  hemWave: 0.055,
  /** A one-sided trail, so the cloth is not a lampshade. */
  cloakSweep: 0.045,
  /** Silhouette fold ripple (the FINE folds are the shader's job). */
  foldAmp: 0.009,

  /** How far round the sides the cloak carries the arm-gesture weight, and
   *  the height band it covers, live in cloakArm(). There are no sleeves. */
} as const;

/** Vertical landmarks as fractions of stature, adult proportions. */
const LM = {
  hem: 0.045,
  knee: 0.29,
  hip: 0.52,
  waist: 0.63,
  chest: 0.72,
  shoulder: 0.80,
  neck: 0.855,
  headC: 0.925,
  crown: 1.0,
} as const;

const RADIAL = T.radial;

const AGE_BASE: Record<AgeBucket, number> = { child: 0.95, teen: 1.25, adult: 1.5 };
/** How child-proportioned the body is: bigger head, softer shoulders. */
const CHILDNESS: Record<AgeBucket, number> = { child: 1, teen: 0.35, adult: 0 };

/** Catmull-Rom through (t, r) control points, endpoint-clamped. */
function sampleProfile(pts: [number, number][], t: number): number {
  let k = 0;
  while (k < pts.length - 2 && t > pts[k + 1][0]) k++;
  const p0 = pts[Math.max(0, k - 1)];
  const p1 = pts[k];
  const p2 = pts[k + 1];
  const p3 = pts[Math.min(pts.length - 1, k + 2)];
  const span = p2[0] - p1[0] || 1e-6;
  const u = Math.min(1, Math.max(0, (t - p1[0]) / span));
  const u2 = u * u;
  const u3 = u2 * u;
  return 0.5 * (
    2 * p1[1] +
    (-p0[1] + p2[1]) * u +
    (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * u2 +
    (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * u3
  );
}

const clamp01 = (v: number): number => Math.min(1, Math.max(0, v));
const smooth = (a: number, b: number, x: number): number => {
  const t = clamp01((x - a) / (b - a || 1e-6));
  return t * t * (3 - 2 * t);
};
const lerp = (a: number, b: number, t: number): number => a + (b - a) * t;

/** The seat value a figure is built and keyed with: average (0.5) unless a
 *  finite number was given. Applied BEFORE any arithmetic or cache key, so an
 *  old sheet or a hand-built params object can never reach either as NaN. */
const seatOf = (p: FigureParams): number =>
  typeof p.buttocks === 'number' && Number.isFinite(p.buttocks) ? clamp01(p.buttocks) : 0.5;
const sexOf = (p: FigureParams): FigureSex => (p.sex === 'f' ? 'f' : 'm');

interface FigureGeometry {
  vd: VertexData;
  arm: Float32Array;
  piece: Float32Array;
  drape: Float32Array;
  shade: Float32Array;
  /** Skin weights for the four-bone pose rig (see pose.ts); null on unskinned 'far' figures. */
  bidx: Float32Array | null;
  bwt: Float32Array | null;
  tipY: number;
  torsoY: number;
  shoulderL: Vector3;
  shoulderR: Vector3;
  H: number;
  soleY: number;
  kneeY: number;
  hipY: number;
  waistY: number;
  backZ: number;
}

/** Bone slots in the pose rig. The order IS the matricesIndices encoding, so
 *  it must match makeFigureRig in pose.ts exactly. */
export const BONE = { pelvis: 0, torso: 1, thigh: 2, shin: 3 } as const;

// ---------------------------------------------------------------------------
// The anatomical spine
// ---------------------------------------------------------------------------

interface Spine {
  H: number;
  /** Body half-width (x) and half-depth (z) at a height fraction. */
  rx(yf: number): number;
  rz(yf: number): number;
  /** Half-depth BEHIND the spine (-z): rz, plus the seat at the hip. The
   *  very same function as rz for an average seat. */
  rzBack(yf: number): number;
  shoulderHalf: number;
  headRx: number;
  headRy: number;
  headRz: number;
  headCY: number;
}

function buildSpine(p: FigureParams): Spine {
  const H = AGE_BASE[p.age] * (0.92 + 0.16 * p.height);
  const kid = CHILDNESS[p.age];
  const g = 0.94 + 0.12 * p.girth;

  const hipMul = 0.85 + 0.3 * p.hip;
  const waistMul = 0.8 + 0.4 * p.waist;
  const chestMul = 0.9 + 0.2 * p.bust + 0.15 * p.buff;
  const shoulderMul = (0.85 + 0.35 * p.shoulder + 0.15 * p.buff) * (1 - 0.10 * kid);
  const headMul = 1 + 0.30 * kid;

  // (heightFraction, halfWidth) and (heightFraction, halfDepth), in H units.
  const px: [number, number][] = [
    [0.03, 0.038], [0.16, 0.056], [LM.knee, 0.051], [0.42, 0.076],
    [LM.hip, 0.098 * hipMul], [LM.waist, 0.078 * waistMul],
    [LM.chest, 0.096 * chestMul], [LM.shoulder, 0.106 * shoulderMul],
    [LM.neck, 0.044], [0.885, 0.056 * headMul], [0.94, 0.066 * headMul],
    [1.0, 0.030 * headMul],
  ];
  const pz: [number, number][] = [
    [0.03, 0.048], [0.16, 0.062], [LM.knee, 0.057], [0.42, 0.082],
    [LM.hip, 0.086 * (0.9 + 0.2 * p.hip)], [LM.waist, 0.070 * waistMul],
    [LM.chest, 0.086 * (0.92 + 0.30 * p.bust)], [LM.shoulder, 0.078 * shoulderMul],
    [LM.neck, 0.046], [0.885, 0.060 * headMul], [0.94, 0.072 * headMul],
    [1.0, 0.032 * headMul],
  ];

  const rz = (yf: number): number => Math.max(0.004, sampleProfile(pz, clamp01(yf))) * g;
  // The seat: posterior depth at the hip landmark only. The front half-depth
  // (rz) never moves; the back profile is pz with its hip point scaled. An
  // average seat (the default for every sheet without the field) takes rz
  // itself, so its figure is byte-identical to the one built before the
  // field existed.
  const seatMul = 1 + 0.5 * (seatOf(p) - 0.5); // flat 0.75 .. full 1.25
  let rzBack = rz;
  if (seatMul !== 1) {
    const pzBack = pz.map(([yf, r]): [number, number] => [yf, yf === LM.hip ? r * seatMul : r]);
    rzBack = (yf: number): number => Math.max(0.004, sampleProfile(pzBack, clamp01(yf))) * g;
  }

  return {
    H,
    rx: (yf) => Math.max(0.004, sampleProfile(px, clamp01(yf))) * g,
    rz,
    rzBack,
    shoulderHalf: 0.106 * shoulderMul * g,
    // A head is ~15cm across on a 157cm person: under 10% of stature in width.
    // Carrying it at 12% (where this rebuild started) inflates the hood, which
    // inflates the cowl, which is what read as a torpedo.
    headRx: 0.048 * headMul * g,
    headRy: 0.072 * headMul * g,
    headRz: 0.058 * headMul * g,
    headCY: LM.headC - 0.012 * kid,
  };
}

// ---------------------------------------------------------------------------
// Geometry construction
// ---------------------------------------------------------------------------

/** Writer that keeps positions and the three custom streams in lockstep. */
class MeshBuf {
  pos: number[] = [];
  idx: number[] = [];
  uv: number[] = [];
  arm: number[] = [];
  piece: number[] = [];
  drape: number[] = [];
  /** How close the body is behind this vertex, 0 far .. 1 pressed against.
   *  Filled in one pass once the cloth exists (see bodyShade below). */
  shade: number[] = [];

  get count(): number {
    return this.pos.length / 3;
  }

  vert(x: number, y: number, z: number, u: number, v: number, pc: number,
       armSide = 0, armW = 0): void {
    this.pos.push(x, y, z);
    this.uv.push(u, v);
    this.drape.push(u, v);
    this.piece.push(pc);
    this.arm.push(armSide, armW);
    this.shade.push(0);
  }

  /** Stitch a stack of equal-width rings, winding outward-facing. */
  grid(base: number, rings: number, radial: number, closed = true): void {
    const w = closed ? radial : radial - 1;
    for (let i = 0; i < rings - 1; i++) {
      for (let j = 0; j < w; j++) {
        const j2 = (j + 1) % radial;
        const a = base + i * radial + j;
        const b = base + i * radial + j2;
        const c = base + (i + 1) * radial + j;
        const d = base + (i + 1) * radial + j2;
        this.idx.push(a, c, b, b, c, d);
      }
    }
  }
}

/** Front is +z; theta is measured so that theta = pi/2 points at the viewer. */
const FRONT_THETA = Math.PI / 2;

const FAR_CS_IDX = [0, 2, 4, 6, 8, 10, 12, 15, 18];

function buildFigureGeometry(p: FigureParams, detail: FigureDetail = 'full'): FigureGeometry {
  const far = detail === 'far';
  const radial = far ? 10 : RADIAL;
  const S = buildSpine(p);
  const H = S.H;
  const m = new MeshBuf();

  // The hem floats a little below the anchor, as it always has, so the figure
  // sits at the same height in every tier that already places these roots.
  const Y = (yf: number): number => H * (yf - 0.15);

  const foldPhase = p.foldSeed * 1.7;

  // -- The cowl: mantle hem -> shoulders -> around the head -> crown --------
  // One continuous surface with the face cut out of it. `v` runs 0 at the
  // mantle hem to 1 at the crown and is the drape coordinate the shader's
  // folds run along.
  // The cowl tapers from a cape that clears the shoulders to a hood sized off
  // the SKULL. Deriving the whole thing from shoulder width (the first cut of
  // this rebuild) makes a head-high cylinder — a bullet, not a person.
  const fem = sexOf(p) === 'f';
  const shoulderR = S.shoulderHalf * 1.02 + T.mantleGap;
  const hoodR = S.headRx + T.hoodGap;
  // ONE garment, crown to shin. Men wear the medieval swept-back pointed cowl
  // over a squarer mantle; women wear a rounded wimple/veil drape (smooth
  // rounded crown with no back-point, softer chin/neck frame, cascading back
  // veil) flowing into a fuller gown hem so both read cleanly from above.
  const femFlare = T.cloakFlare + 0.24;
  const CS: Array<[number, number, number, number, number]> = fem
    ? [
      [0.00, 0.075, shoulderR * femFlare, 0.96, 0.000],
      [0.10, 0.210, shoulderR * (1 + (femFlare - 1) * 0.76), 0.94, 0.000],
      [0.20, 0.360, shoulderR * (1 + (femFlare - 1) * 0.48), 0.90, 0.000],
      [0.30, 0.510, shoulderR * (1 + (femFlare - 1) * 0.24), 0.86, 0.000],
      [0.40, 0.640, shoulderR * 0.98, 0.82, 0.000],
      [0.48, 0.720, shoulderR * 0.95, 0.78, 0.000],
      [0.56, 0.775, shoulderR * 0.93, 0.75, 0.000],
      [0.63, 0.800, shoulderR * 0.860, 0.79, -0.003],
      [0.70, 0.828, shoulderR * 0.760, 0.86, -0.006],
      [0.76, 0.858, hoodR * 1.220, 0.94, -0.012],
      [0.82, 0.898, hoodR * 1.140, 1.00, -0.016],
      [0.87, 0.940, hoodR * 1.070, 1.03, -0.020],
      [0.91, 0.972, hoodR * 0.940, 1.03, -0.024],
      [0.945, 0.992, hoodR * 0.740, 1.02, -0.026],
      [0.965, 1.004, hoodR * 0.560, 1.01, -0.028],
      [0.980, 1.011, hoodR * 0.400, 1.00, -0.029],
      [1.00, 1.015, hoodR * 0.250, 1.00, -0.030],
      [1.03, 1.017, hoodR * 0.110, 1.00, -0.030],
      [1.05, 1.018, hoodR * 0.012, 1.00, -0.030],
    ]
    : [
      // v,   heightFraction, half-width, depth ratio, z offset
      // It BILLOWS. A hem barely wider than the shoulders is a column, not a
      // cloak — the reference sweeps out to twice the shoulder and trails.
      [0.00, 0.075, shoulderR * T.cloakFlare, 0.92, 0.000],
      [0.10, 0.210, shoulderR * (1 + (T.cloakFlare - 1) * 0.72), 0.90, 0.000],
      [0.20, 0.360, shoulderR * (1 + (T.cloakFlare - 1) * 0.44), 0.87, 0.000],
      [0.30, 0.510, shoulderR * (1 + (T.cloakFlare - 1) * 0.22), 0.84, 0.000],
      [0.40, 0.640, shoulderR * (1 + (T.cloakFlare - 1) * 0.08), 0.81, 0.000],
      [0.48, 0.720, shoulderR * 1.01, 0.76, 0.000],
      [0.56, 0.775, shoulderR * 1.00, 0.72, 0.000],
      // Shoulders SLOPE, and for a broad build they need REACH: collapse to the
      // neck too fast and the head sinks into the shoulder mass.
      [0.63, 0.800, shoulderR * 0.900, 0.74, -0.002],
      [0.70, 0.828, shoulderR * 0.680, 0.82, -0.006],
      [0.76, 0.858, hoodR * 1.150, 0.90, -0.010],
      [0.82, 0.898, hoodR * 1.070, 0.97, -0.012],
      // The hood arches over the crown and then sweeps BACK and DOWN to its
      // point. A peak centred over the skull pointing straight up is the
      // torpedo; a real hood lies back off the head at an angle.
      [0.87, 0.940, hoodR * 1.000, 1.02, -0.014],
      [0.91, 0.975, hoodR * 0.900, 1.02, -0.020],
      // Round hard over the crown BEFORE sweeping back. Holding the width up
      // to the top of the arch leaves a flat-topped chimney from the front.
      // Short and full, not long and thin: sweep it too far and the point stops
      // being a fold of cloth and becomes a bird's beak.
      [0.945, 0.998, hoodR * 0.660, 1.00, -0.032],
      [0.965, 1.006, hoodR * 0.540, 0.99, -0.048],
      [0.980, 1.002, hoodR * 0.440, 0.97, -0.066],
      [1.00, 0.992, hoodR * 0.320, 0.95, -0.082],
      [1.03, 0.980, hoodR * 0.200, 0.93, -0.094],
      // Close the tip. At 0.090 the lathe's last ring is a small OPEN aperture,
      // invisible from eye level and a bright pinhole when the camera looks down
      // on the crown — which the interior camera always does.
      [1.05, 0.970, hoodR * 0.012, 0.92, -0.102],
    ];
  const faceV = fem ? 0.862 : T.faceV;
  const faceVHalfUp = fem ? 0.068 : T.faceVHalfUp;
  const faceThetaHalf = fem ? 0.76 : T.faceThetaHalf;
  const faceSlit = fem ? 0.10 : T.faceSlit;
  const cowlY = (v: number): number =>
    sampleProfile(CS.map((c) => [c[0], c[1]] as [number, number]), v);
  const cowlR = (v: number): number =>
    sampleProfile(CS.map((c) => [c[0], c[2]] as [number, number]), v);
  const cowlD = (v: number): number =>
    sampleProfile(CS.map((c) => [c[0], c[3]] as [number, number]), v);
  const cowlZ = (v: number): number =>
    sampleProfile(CS.map((c) => [c[0], c[4]] as [number, number]), v);

  // Everything below is in stature fractions until the final multiply by H.
  /** 1 at the hem, gone by mid-thigh — the band the billow acts on. */
  const hemT = (v: number): number => 1 - smooth(0.0, 0.34, v);
  /** Which way this soul's cloth trails. Radial symmetry is what makes a
   *  cloak read as a lampshade; the reference sweeps to one side. */
  const sweepDir = (Math.abs(p.foldSeed) % 4) * (Math.PI / 2) + 0.7;

  const cowlPoint = (theta: number, v: number): [number, number, number] => {
    const backness = (1 - Math.sin(theta)) * 0.5; // 0 at the face, 1 behind
    const flare = fem
      ? 1 + 0.26 * backness * smooth(0.42, 0.78, v) * (1 - smooth(0.88, 0.97, v))
      : 1 + T.hoodBackFlare * backness * smooth(0.48, 0.80, v);
    const r = cowlR(v);
    const ht = hemT(v);
    // The hem rises and falls around the body. Any hem at one constant height
    // draws a ruled line across the bottom however softly it dissolves — and
    // that line is what kept reading as a harsh divide.
    const wave = T.hemWave * ht *
      (Math.sin(3 * theta + foldPhase * 2.1) * 0.7 + Math.sin(5 * theta - foldPhase) * 0.3);
    return [
      (r * flare * Math.cos(theta) + T.cloakSweep * ht * Math.cos(sweepDir)) * H,
      Y(cowlY(v)) + wave * H,
      (r * cowlD(v) * flare * Math.sin(theta) + cowlZ(v)
        + T.cloakSweep * ht * Math.sin(sweepDir)) * H,
    ];
  };

  // Face opening, as an ellipse in (theta, v). Points inside are pushed out
  // onto its boundary and their fully-interior quads dropped, so the edge is
  // analytic rather than a staircase of grid cells.
  /** Signed offset from the front, wrapped to (-pi, pi]. */
  const dTheta = (theta: number): number => {
    let d = (theta - FRONT_THETA) % (Math.PI * 2);
    if (d > Math.PI) d -= Math.PI * 2;
    if (d < -Math.PI) d += Math.PI * 2;
    return d;
  };

  /**
   * Half-width of the front opening at height v: wide at the face, a narrow
   * slit below — and it NEVER closes. The cloth falls either side of the face
   * and simply keeps falling. Any closed opening, however low you push its
   * bottom, seals under the chin somewhere, and that ring is what read wrong.
   */
  const faceTH = (v: number): number =>
    lerp(faceSlit, faceThetaHalf, smooth(0.80, 1.0, clamp01(v / faceV)));

  /** Below the face it is an open slit; above it, an elliptical cap that
   *  closes over the brow. */
  const inHole = (theta: number, v: number): boolean => {
    const dth = Math.abs(dTheta(theta));
    if (v <= faceV) return dth < faceTH(v);
    return Math.hypot(dth / faceThetaHalf, (v - faceV) / faceVHalfUp) < 1;
  };

  const snapOut = (theta: number, v: number): [number, number] => {
    if (!inHole(theta, v)) return [theta, v];
    const dth = dTheta(theta);
    const sgn = dth >= 0 ? 1 : -1;
    if (v <= faceV) return [FRONT_THETA + sgn * faceTH(v), v];
    const dv = v - faceV;
    const e = Math.hypot(Math.abs(dth) / faceThetaHalf, dv / faceVHalfUp);
    if (e < 1e-4) return [FRONT_THETA + faceThetaHalf, faceV];
    return [FRONT_THETA + dth / e, faceV + dv / e];
  };

  /** Shortest angular distance between two headings. */
  const angDist = (a: number, b: number): number => {
    const d = Math.abs(a - b) % (Math.PI * 2);
    return d > Math.PI ? Math.PI * 2 - d : d;
  };
  /** The CLOAK carries the arm attribute over the sides where the arms are
   *  underneath it, so a gesture swings the cloth. Naked sleeve tubes are what
   *  the user saw "through the body" — under one continuous garment the arms
   *  are simply not separate geometry any more. */
  const cloakArm = (theta: number, yf: number): [number, number] => {
    const dR = angDist(theta, 0);
    const dL = angDist(theta, Math.PI);
    const d = Math.min(dR, dL);
    const ang = Math.exp(-(d * d) / (2 * 0.62 * 0.62));
    const vert = smooth(0.26, 0.46, yf) * (1 - smooth(0.70, 0.81, yf));
    return [dR <= dL ? 1 : -1, ang * vert];
  };

  // The v-schedule: WHERE the cowl is sampled, as distinct from CS, which is
  // the hand-tuned curve being sampled. A joint needs rings to bend THROUGH,
  // and the lower body had four for the whole leg — two between knee and hip,
  // which folds into a bent drinking straw. So bisect every span below the
  // waist (v < 0.40 is roughly height fraction 0.64 and down).
  //
  // These are extra SAMPLES of the same Catmull-Rom, not extra control points.
  // Inserting control points would change the curve's tangents and therefore
  // the silhouette — and the silhouette is the one thing that must not move:
  // figure-view.spec's hood width has to come back at exactly 305 px.
  const VS: number[] = [];
  if (far) {
    for (const k of FAR_CS_IDX) VS.push(CS[k][0]);
  } else {
    for (let i = 0; i < CS.length; i++) {
      VS.push(CS[i][0]);
      if (i + 1 < CS.length && CS[i][0] < 0.40) VS.push((CS[i][0] + CS[i + 1][0]) * 0.5);
    }
  }
  const NC = VS.length;
  const cowlBase = m.count;
  const inside: boolean[] = [];
  for (let i = 0; i < NC; i++) {
    const v = VS[i];
    for (let j = 0; j < radial; j++) {
      const theta = (j / radial) * Math.PI * 2;
      const [ts, vs] = snapOut(theta, v);
      inside.push(inHole(theta, v));
      const [x, y, z] = cowlPoint(ts, vs);
      const [side, w] = cloakArm(ts, cowlY(vs));
      // One id for the whole garment — hood, shoulders and skirt are all the
      // same cloth, and their triangles share vertices, so a second id here
      // would interpolate to a third piece's value across the shoulder band.
      m.vert(x, y, z, ts / (Math.PI * 2), vs, PIECE.hood, side, w);
    }
  }
  for (let i = 0; i < NC - 1; i++) {
    for (let j = 0; j < radial; j++) {
      const j2 = (j + 1) % radial;
      const q = [
        i * radial + j, i * radial + j2,
        (i + 1) * radial + j, (i + 1) * radial + j2,
      ];
      if (q.every((k) => inside[k])) continue; // the face hole itself
      const [a, b, c, d] = q.map((k) => cowlBase + k);
      m.idx.push(a, c, b, b, c, d);
    }
  }

  // Mantle hem curl + rolled brim tube: skipped at 'far' detail (invisible past 40m).
  if (!far) {
    const base = m.count;
    for (let k = 0; k < 2; k++) {
      const v = k === 0 ? 0.0 : -0.02;
      const rMul = k === 0 ? 1.0 : 0.93;
      for (let j = 0; j < radial; j++) {
        const theta = (j / radial) * Math.PI * 2;
        const [x, y, z] = cowlPoint(theta, Math.max(0, v));
        m.vert(x * rMul, y + (k === 0 ? 0 : 0.018 * H), z * rMul,
               theta / (Math.PI * 2), 0, PIECE.hood);
      }
    }
    m.grid(base, 2, radial);
  }

  if (!far) {
    const base = m.count;
    const path: Array<[number, number]> = [];  // (theta, v)
    const NSIDE = 13;
    const NCAP = 15;
    for (let i = 0; i <= NSIDE; i++) {
      const v = (i / NSIDE) * faceV;
      path.push([FRONT_THETA + faceTH(v), v]);
    }
    for (let i = 1; i < NCAP; i++) {
      const ph = (i / NCAP) * Math.PI;
      path.push([
        FRONT_THETA + faceThetaHalf * Math.cos(ph),
        faceV + faceVHalfUp * Math.sin(ph),
      ]);
    }
    for (let i = NSIDE; i >= 0; i--) {
      const v = (i / NSIDE) * faceV;
      path.push([FRONT_THETA - faceTH(v), v]);
    }

    const ring = path.map(([th, v]) => {
      const [x, y, z] = cowlPoint(th, v);
      return new Vector3(x, y, z);
    });
    const NP = ring.length;
    const rBrim = T.brimTube * H;
    const centre = new Vector3(0, Y(S.headCY), 0);
    for (let s = 0; s < NP; s++) {
      // Forward/backward differences at the open ends.
      const prev = ring[Math.max(0, s - 1)];
      const next = ring[Math.min(NP - 1, s + 1)];
      const tan = next.subtract(prev);
      if (tan.lengthSquared() < 1e-10) tan.set(0, 1, 0);
      tan.normalize();
      // Outward reference: away from the head centre, so the roll sits proud.
      let out = ring[s].subtract(centre);
      out = out.subtract(tan.scale(Vector3.Dot(out, tan)));
      if (out.lengthSquared() < 1e-8) out = new Vector3(0, 0, 1);
      out.normalize();
      const side = Vector3.Cross(tan, out).normalize();
      // Seat the roll INTO the shell. Centred on the boundary it stands proud
      // of the hood, and over the brow that shows as two nubs breaking the
      // silhouette — the "things coming through the top".
      const seat = out.scale(-0.55 * rBrim);
      for (let k = 0; k < T.brimRing; k++) {
        const a = (k / T.brimRing) * Math.PI * 2;
        const off = out.scale(Math.cos(a) * rBrim).add(side.scale(Math.sin(a) * rBrim));
        m.vert(
          ring[s].x + seat.x + off.x, ring[s].y + seat.y + off.y, ring[s].z + seat.z + off.z,
          s / NP, k / T.brimRing, PIECE.brim,
        );
      }
    }
    for (let s = 0; s < NP - 1; s++) {
      for (let k = 0; k < T.brimRing; k++) {
        const k2 = (k + 1) % T.brimRing;
        const a = base + s * T.brimRing + k;
        const b = base + s * T.brimRing + k2;
        const c = base + (s + 1) * T.brimRing + k;
        const d = base + (s + 1) * T.brimRing + k2;
        m.idx.push(a, c, b, b, c, d);
      }
    }
  }

  // -- The head: a smooth featureless ovoid, plus a short neck --------------
  // Lit soft, never a void: an unknown person, not a dead one.
  {
    const RINGS_H = far ? 5 : 9;
    const base = m.count;
    const cy = Y(S.headCY);
    // SET BACK INSIDE THE HOOD. At -0.006 the ovoid's front sat level with the
    // face opening, so instead of looking INTO a cowl you saw a convex egg
    // bulging out of it — from play: "look how far it is in front of his
    // face". A head is meant to show THROUGH the opening, behind the rolled
    // rim, which means its front must clear the rim by a real margin.
    const cz = -0.030 * H;
    for (let i = 0; i < RINGS_H; i++) {
      const t = i / (RINGS_H - 1);           // 0 chin .. 1 crown
      const a = (t - 0.5) * Math.PI;         // -pi/2 .. pi/2
      const rr = Math.cos(a);
      const yy = cy + Math.sin(a) * S.headRy * H;
      for (let j = 0; j < radial; j++) {
        const theta = (j / radial) * Math.PI * 2;
        // A gentle jaw taper: narrower low down, fuller at the cranium.
        const jaw = lerp(0.88, 1.0, smooth(0.0, 0.55, t));
        m.vert(
          Math.cos(theta) * rr * S.headRx * H * jaw,
          yy,
          Math.sin(theta) * rr * S.headRz * H * jaw + cz,
          theta / (Math.PI * 2), t, PIECE.head,
        );
      }
    }
    m.grid(base, RINGS_H, radial);

    // Neck: shoulder line up into the jaw, so the head never floats (omitted at 'far').
    if (!far) {
      const nb = m.count;
      const NK: Array<[number, number]> = [[LM.shoulder - 0.01, 0.040], [LM.neck, 0.031], [0.870, 0.024]];
      for (const [yf, r] of NK) {
        for (let j = 0; j < radial; j++) {
          const theta = (j / radial) * Math.PI * 2;
          m.vert(
            Math.cos(theta) * r * H, Y(yf), Math.sin(theta) * r * H * 1.05 + cz,
            theta / (Math.PI * 2), 0.5, PIECE.head,
          );
        }
      }
      m.grid(nb, NK.length, radial);
    }
  }

  // -- The body beneath, as SHADING not geometry ----------------------------
  // Real geometry inside the cloak needs the depth pre-pass off to be seen at
  // all, and with it off every surface shows through every other — the whole
  // head reads straight through the hood. So the body is not modelled: each
  // cloth vertex simply records how close the body is behind it, and the
  // shader darkens and thickens the cloth there. That is also how translucent
  // cloth over a body actually behaves, and it costs one float per vertex.
  const shoulders: Vector3[] = [
    new Vector3(-S.shoulderHalf * H * 0.80, Y(LM.shoulder - 0.02), 0.010 * H),
    new Vector3(S.shoulderHalf * H * 0.80, Y(LM.shoulder - 0.02), 0.010 * H),
  ];

  // -- Arms: no geometry of their own ---------------------------------------
  // There are no sleeve tubes. Separate arms under a translucent garment are
  // exactly what the user saw "through the body", and one continuous cloak has
  // no place to put them anyway. The shoulder pivots still exist, and the
  // cloak's own side vertices carry the `arm` attribute (see cloakArm above),
  // so a gesture swings the CLOTH where the arms are beneath it.

  // -- Body proximity: where the cloth is close to a limb ---------------------
  // Torso as an elliptical column, arms and legs as capsules. The cloth
  // darkens and thickens over them, which is what lets shoulders, arms and
  // legs read THROUGH the garment without a single triangle inside it.
  {
    const segDist = (px: number, py: number, pz: number,
                     a: Vector3, b: Vector3): number => {
      const dx = b.x - a.x, dy = b.y - a.y, dz = b.z - a.z;
      const L2 = dx * dx + dy * dy + dz * dz || 1e-9;
      let t = ((px - a.x) * dx + (py - a.y) * dy + (pz - a.z) * dz) / L2;
      t = clamp01(t);
      const qx = a.x + dx * t, qy = a.y + dy * t, qz = a.z + dz * t;
      return Math.hypot(px - qx, py - qy, pz - qz);
    };

    const armR = (0.030 + 0.012 * p.buff) * H;
    const legR = (0.050 + 0.010 * p.girth) * H;
    const caps: Array<[Vector3, Vector3, number]> = [];
    for (const side of [-1, 1]) {
      caps.push([
        new Vector3(side * S.shoulderHalf * H * 0.80, Y(LM.shoulder - 0.02), 0.010 * H),
        new Vector3(side * S.rx(LM.hip) * H * 1.02, Y(0.40), 0.030 * H),
        armR,
      ]);
      caps.push([
        new Vector3(side * S.rx(LM.hip) * H * 0.42, Y(LM.hip), 0),
        new Vector3(side * S.rx(LM.hip) * H * 0.40, Y(0.055), 0.006 * H),
        legR,
      ]);
    }

    const sigma = 0.032 * H;
    for (let i = 0; i < m.count; i++) {
      if (m.piece[i] !== PIECE.hood) continue;   // cloth only
      const px = m.pos[i * 3], py = m.pos[i * 3 + 1], pz = m.pos[i * 3 + 2];
      const yf = py / H + 0.15;
      let best = 1e9;
      if (yf > 0.44 && yf < LM.shoulder + 0.05) {
        const rx = S.rx(yf) * H;
        // Behind the spine the body is as deep as its seat (rzBack === rz for
        // an average one, so that figure's shading is unchanged).
        const rz = (pz < 0 ? S.rzBack(yf) : S.rz(yf)) * H;
        const e = Math.hypot(px / (rx || 1e-9), pz / (rz || 1e-9));
        best = Math.abs(e - 1) * Math.min(rx, rz);
      }
      for (const [a, b, r] of caps) {
        best = Math.min(best, Math.abs(segDist(px, py, pz, a, b) - r));
      }
      m.shade[i] = Math.exp(-(best * best) / (2 * sigma * sigma));
    }
  }

  // -- Skin weights for the pose rig ----------------------------------------
  // Four bones (pelvis, torso, thigh, shin), two influencers per vertex, which
  // is all a soft cloth joint ever needs. Following cloakArm above, the bands
  // are WIDE: a robe has no hard crease at a knee line, and the whole reason
  // the shader's arm block blends with mix(pos, turned, arm.y) is that a
  // junction must bend instead of shear. The same reasoning runs down the body.
  //
  // EVERY vertex takes a full unit of weight — head, brim, neck and hem curl
  // included — or bonesVertex sums a zero matrix and collapses it to the
  // origin. There is no such thing as an unweighted vertex on a skinned mesh.
  const soleY = Y(0);
  const kneeY = Y(LM.knee);
  const hipY = Y(LM.hip);
  const waistY = Y(LM.waist);
  let bidx: Float32Array | null = null;
  let bwt: Float32Array | null = null;
  if (!far) {
    bidx = new Float32Array(m.count * 4);
    bwt = new Float32Array(m.count * 4);
    // Half-width of the soft band at each joint. Sized against the hip-to-waist
    // gap (0.11*H): any wider and the torso has nothing left to hold.
    const B = 0.05 * H;
    for (let i = 0; i < m.count; i++) {
      const yl = m.pos[i * 3 + 1];
      let a: number;
      let b: number;
      let w: number; // weight on `a`; `b` takes the remainder
      if (yl >= waistY) {
        a = BONE.torso; b = BONE.torso; w = 1;
      } else if (yl >= hipY + B) {
        a = BONE.torso; b = BONE.pelvis; w = smooth(hipY + B, waistY, yl);
      } else if (yl >= hipY - B) {
        a = BONE.pelvis; b = BONE.thigh; w = smooth(hipY - B, hipY + B, yl);
      } else if (yl >= kneeY + B) {
        a = BONE.thigh; b = BONE.thigh; w = 1;
      } else if (yl >= kneeY - B) {
        a = BONE.thigh; b = BONE.shin; w = smooth(kneeY - B, kneeY + B, yl);
      } else {
        a = BONE.shin; b = BONE.shin; w = 1;
      }
      bidx[i * 4] = a;
      bidx[i * 4 + 1] = b;
      bwt[i * 4] = w;
      bwt[i * 4 + 1] = 1 - w;
    }
  }

  // Normals from winding; flip globally if they came out inward (the fresnel
  // rim and backface culling both depend on outward normals).
  const normals: number[] = [];
  VertexData.ComputeNormals(m.pos, m.idx, normals);
  const probe = cowlBase + 2 * radial; // a mantle vertex, always outward-facing
  const px = m.pos[probe * 3];
  const pz = m.pos[probe * 3 + 2];
  const pl = Math.hypot(px, pz) || 1;
  if ((normals[probe * 3] * px + normals[probe * 3 + 2] * pz) / pl < 0) {
    for (let i = 0; i < m.idx.length; i += 3) {
      const tmp = m.idx[i + 1];
      m.idx[i + 1] = m.idx[i + 2];
      m.idx[i + 2] = tmp;
    }
    VertexData.ComputeNormals(m.pos, m.idx, normals);
  }

  const vd = new VertexData();
  vd.positions = m.pos;
  vd.indices = m.idx;
  vd.normals = normals;
  if (!far) vd.uvs = m.uv;

  return {
    vd,
    arm: new Float32Array(m.arm),
    piece: new Float32Array(m.piece),
    drape: new Float32Array(m.drape),
    shade: new Float32Array(m.shade),
    bidx,
    bwt,
    tipY: Y(CS[CS.length - 1][1]),
    torsoY: Y(LM.chest),
    shoulderL: shoulders[0],
    shoulderR: shoulders[1],
    H,
    soleY,
    kneeY,
    hipY,
    waistY,
    backZ: S.rzBack(LM.hip) * H,
  };
}

// ---------------------------------------------------------------------------
// Cache + mesh factory
// ---------------------------------------------------------------------------

const geomCache = new Map<string, FigureGeometry>();

const q = (v: number, steps: number): number => Math.round(Math.min(1, Math.max(0, v)) * steps);

export function figureKey(p: FigureParams, detail: FigureDetail = 'full'): string {
  const base = `${p.age}|${sexOf(p)}|${q(p.height, 4)}|${q(p.shoulder, 4)}|${q(p.waist, 4)}|${q(p.hip, 4)}|` +
    `${q(p.bust, 4)}|${q(p.girth, 4)}|${q(p.buff, 4)}|${Math.abs(p.foldSeed) % 4}|${q(seatOf(p), 4)}`;
  return detail === 'far' ? `far|${base}` : base;
}

function getFigureGeometry(p: FigureParams, detail: FigureDetail = 'full'): FigureGeometry {
  const key = figureKey(p, detail);
  let geo = geomCache.get(key);
  if (!geo) {
    geo = buildFigureGeometry(p, detail);
    geomCache.set(key, geo);
  }
  return geo;
}

/** Per-scene master meshes: one disabled mesh per parameter bucket; every
 *  figure of that build is a clone sharing its vertex buffers. Masters die
 *  with their scene; the WeakMap never pins one. */
const masters = new WeakMap<Scene, Map<string, Mesh>>();

/** Build a figure mesh for one wisp. Geometry comes from the shared cache via
 *  a per-scene master clone; the material (owned by the caller) is per-soul. */
export function makeFigureMesh(scene: Scene, name: string, p: FigureParams, detail: FigureDetail = 'full'): BuiltFigure {
  const key = figureKey(p, detail);
  const geo = getFigureGeometry(p, detail);
  let byKey = masters.get(scene);
  if (!byKey) {
    byKey = new Map();
    masters.set(scene, byKey);
  }
  let master = byKey.get(key);
  if (!master || master.isDisposed()) {
    master = new Mesh(`ghostmaster:${key}`, scene);
    geo.vd.applyToMesh(master);
    // arm/piece/drape/shade packed two-in-three: with the two bone streams a
    // pipeline would otherwise bind NINE vertex buffers, and WebGPU allows 8.
    const nVerts = geo.piece.length;
    const aux0 = new Float32Array(nVerts * 3);
    const aux1 = new Float32Array(nVerts * 3);
    for (let i = 0; i < nVerts; i++) {
      aux0[i * 3] = geo.arm[i * 2];
      aux0[i * 3 + 1] = geo.arm[i * 2 + 1];
      aux0[i * 3 + 2] = geo.piece[i];
      aux1[i * 3] = geo.drape[i * 2];
      aux1[i * 3 + 1] = geo.drape[i * 2 + 1];
      aux1[i * 3 + 2] = geo.shade[i];
    }
    master.setVerticesData('aux0', aux0, false, 3);
    master.setVerticesData('aux1', aux1, false, 3);
    // Skin streams ride on the MASTER, so every clone of this bucket shares
    // one copy (omitted on unskinned 'far' figures).
    if (geo.bidx && geo.bwt) {
      master.setVerticesData('matricesIndices', geo.bidx, false, 4);
      master.setVerticesData('matricesWeights', geo.bwt, false, 4);
    }
    master.setEnabled(false);
    master.isVisible = false;
    master.isPickable = false;
    byKey.set(key, master);
  }
  const mesh = master.clone(name);
  mesh.parent = null;
  mesh.setEnabled(true);
  mesh.isVisible = true;
  mesh.isPickable = false;
  // A skinned mesh's bounding box is its REST pose, so a body folded onto a
  // bench or laid flat on a bed still tests for visibility as though it were
  // standing bolt upright — and pops out at the frustum edge. There are never
  // more than a few dozen of these, so skipping the test outright is cheaper
  // than the artefact. (Babylon also needs the mesh ACTIVE for the scene to
  // call skeleton.prepare(), so a culled figure would freeze mid-pose.)
  mesh.alwaysSelectAsActiveMesh = true;
  return {
    mesh,
    tipY: geo.tipY,
    torsoY: geo.torsoY,
    shoulderL: geo.shoulderL,
    shoulderR: geo.shoulderR,
    H: geo.H,
    soleY: geo.soleY,
    kneeY: geo.kneeY,
    hipY: geo.hipY,
    waistY: geo.waistY,
    backZ: geo.backZ,
  };
}

// ---------------------------------------------------------------------------
// Params from server data (with deterministic hash fallbacks)
// ---------------------------------------------------------------------------

/** FNV-1a — the same soul always wears the same drape, server data or none. */
function fnv(s: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}
const hashUnit = (id: string, salt: string): number => (fnv(`${salt}:${id}`) % 1000) / 999;

const SHOULDER_SCALE: Record<string, number> = { narrow: 0.1, sloped: 0.3, average: 0.5, broad: 0.8, massive: 1 };
const WAIST_SCALE: Record<string, number> = { narrow: 0.05, trim: 0.25, average: 0.5, thick: 0.75, heavy: 1 };
const HIP_SCALE: Record<string, number> = { narrow: 0.15, average: 0.5, wide: 0.85 };
const BUST_SCALE: Record<string, number> = { flat: 0, small: 0.25, modest: 0.5, full: 0.75, ample: 1 };
/** physique.py's buttocks scale. 'average' MUST stay 0.5 — seatOf's default
 *  and the byte-identical figure both hang on it. */
const SEAT_SCALE: Record<string, number> = { flat: 0, slight: 0.25, average: 0.5, round: 0.75, full: 1 };
const FAT_SCALE: Record<string, number> = { gaunt: 0.05, lean: 0.25, average: 0.5, soft: 0.75, 'stout-fat': 1 };
const SHAPE_GIRTH: Record<string, number> = { slight: 0.15, lean: 0.3, average: 0.5, stocky: 0.65, stout: 0.85, broad: 0.8 };

export function figureParamsFrom(src: { id: string; figure?: FigureBundle | null }): FigureParams {
  const f = src.figure ?? {};
  const id = src.id;

  let age: AgeBucket = 'adult';
  if (f.age_bucket === 'child') age = 'child';
  else if (f.age_bucket === 'youth') age = 'teen';

  // Height: normalise cm within a broad human band per age; hash when absent.
  let height = hashUnit(id, 'h');
  if (typeof f.height_cm === 'number' && f.height_cm > 0) {
    const band: Record<AgeBucket, [number, number]> = {
      child: [95, 155], teen: [140, 185], adult: [145, 205],
    };
    const [lo, hi] = band[age];
    height = Math.min(1, Math.max(0, (f.height_cm - lo) / (hi - lo)));
  }

  const girth = f.body_fat !== undefined || f.shape !== undefined
    ? Math.min(1, ((FAT_SCALE[f.body_fat ?? ''] ?? 0.5) + (SHAPE_GIRTH[f.shape ?? ''] ?? 0.5)) / 2)
    : hashUnit(id, 'g');
  const buff = f.frame === 'strong' ? 0.9 : f.frame === 'frail' ? 0.1
    : f.frame !== undefined ? 0.4 : 0.25 + 0.5 * hashUnit(id, 'b');
  const fem = f.sex === 'f' || f.sex === 'female';

  return {
    age,
    sex: fem ? 'f' : 'm',
    height,
    shoulder: SHOULDER_SCALE[f.shoulders ?? ''] ?? (fem ? 0.3 : 0.55) * (0.7 + 0.6 * hashUnit(id, 's')),
    waist: WAIST_SCALE[f.waist ?? ''] ?? hashUnit(id, 'w'),
    hip: HIP_SCALE[f.hips ?? ''] ?? (fem ? 0.5 + 0.35 * hashUnit(id, 'p') : 0.2 + 0.3 * hashUnit(id, 'p')),
    bust: age === 'adult' || age === 'teen' ? BUST_SCALE[f.bust ?? ''] ?? (fem ? 0.5 * hashUnit(id, 'u') : 0) : 0,
    girth,
    buff,
    foldSeed: fnv(id) % 4,
    // Missing (an old sheet), null or an unknown word: 'average', before any
    // arithmetic or cache key sees it (plans/appearance.md review decision 8).
    buttocks: SEAT_SCALE[f.buttocks ?? 'average'] ?? SEAT_SCALE.average,
  };
}
