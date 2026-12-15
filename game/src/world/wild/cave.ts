import type { AbstractEngine, AbstractMesh, Material, MaterialDefines, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { Color3, MaterialPluginBase, Mesh, MeshBuilder, ShaderLanguage, StandardMaterial, VertexData } from '@babylonjs/core';
import type { AtmosState } from '../../render/atmosphere';
import { addCloudShadow } from '../../render/cloudShadow';
import type { SnowState } from '../../render/snowCover';
import { addSnow } from '../../render/snowCover';
import { createRock } from '../../render/triplanarRock';
import { settlementKit } from '../../render/settlementKit';
import type { WildLandmark, WildLayout } from './layout';
import { hash2, rngOf } from './layout';
import { wind } from './setpiece/kit';
import type { WalkSurface } from './waterworks';

/**
 * THE SEA CAVE'S MOUTH (S1b, the Smuggler's Cove): a dark arch IN the cliff
 * foot over the shingle, not a doorway standing on the beach.
 *
 * The cliff is the server's (the heightmap, and rocks.ts's face mesh over
 * it). Neither can hold an opening, so:
 *
 *   - THE CUT: the terrain and the cliff face are cut away (a fragment
 *     discard, `CaveCutPlugin`, on the meshes flagged `metadata.caveCut`)
 *     inside the arch's outline, through the face and back to the cave's
 *     depth — only their steep faces and what stands above the threshold,
 *     never the shingle at the foot.
 *   - THE PORTAL: a ring of rough rock round the cut, in the place's own
 *     stone (the rock material: the same triplanar beds, snow and cloud
 *     shade as the face), its jambs and lintel standing out of the face and
 *     its outer edge sinking back into it, so the arch reads as broken out of
 *     the cliff and hides the cut's edge.
 *   - THE RECESS: the cave itself, `depth` deep, narrowing and lowering as it
 *     goes, closed at its end — UNLIT: its stone is drawn by the day's light
 *     only at the mouth and fades to black within a few metres (no sun ever
 *     reaches in, nothing glows at night).
 *   - WET STONES on the threshold, dark and glinting.
 *
 * The cave's floor (y = the pad) is the walk's ground under the cliff there.
 *
 * S2 widens it to every opening in rock the open country has: a mine's ADIT
 * (massing `adit`: a squared drift into the hillside, its mouth held up by a
 * timber set - two posts and a cap beam, lagging boards over the cap and
 * down the sides - and the first sets of the drift going back into the dark)
 * and a CAVE ENTRANCE (`layout.site.cave`: a dry cave in the rock face behind
 * the site). One `CaveSpec` describes each; the sea cave is as it was.
 */

/** An opening in rock: a sea cave, a mine's adit, a land cave. `yaw` DEGREES (the blocks' frame: +EZ into the rock). */
export interface CaveSpec {
  x: number;
  z: number;
  yaw: number;
  w: number;
  h: number;
  depth: number;
  floor: number;
  style: 'sea' | 'adit' | 'land';
}

/**
 * The place's opening in rock, if it has one: the landmark's `cave_mouth`
 * (a sea cave) or `adit` (a mine), else the site's `cave` (a Cave Entrance).
 */
export function caveSpecOf(L: WildLayout, groundAt: (x: number, z: number) => number): CaveSpec | null {
  const lm = L.landmark;
  const m = lm?.massing.find((b) => b.shape === 'cave_mouth' || b.shape === 'adit');
  if (lm && m) {
    return { x: m.x, z: m.z, yaw: m.yaw ?? lm.yaw, w: m.w, h: m.h, depth: Math.max(3, m.depth ?? m.d ?? 7), floor: lm.pad_y, style: m.shape === 'adit' ? 'adit' : 'sea' };
  }
  const c = L.site?.cave;
  if (c && Number.isFinite(c.x) && Number.isFinite(c.z)) {
    const t = ((c.yaw ?? 0) * Math.PI) / 180;
    // the floor: the ground a metre in front of the mouth (the face itself climbs behind it)
    const fx = c.x + Math.sin(t) * 1.0;
    const fz = c.z - Math.cos(t) * 1.0;
    return { x: c.x, z: c.z, yaw: c.yaw ?? 0, w: c.w, h: c.h, depth: Math.max(3, c.depth ?? 6), floor: Math.min(groundAt(c.x, c.z), groundAt(fx, fz)), style: 'land' };
  }
  return null;
}

const CUT_UNIFORMS = ['caveA', 'caveB', 'caveC', 'caveD'];

export interface CaveCut {
  /** Mouth centre. */
  x: number;
  z: number;
  floor: number;
  /** Unit, into the cliff (+EZ). */
  ix: number;
  iz: number;
  /** Half width and top of the CUT (the opening grown a little; the portal hides the rest). */
  hw: number;
  top: number;
  /** Where the arch springs. */
  spring: number;
  /** Along the inward axis: the cut runs from sMin to sMax. */
  sMin: number;
  sMax: number;
  /** THE ROOMS' SHAFT (the sea cave only; see `caveShaftOf`), cut while `open` is 1. */
  shaft?: CaveShaft | null;
  open?: number;
}

/**
 * THE ROOMS' SHAFT. A sea cave's rooms (the Smuggler's Cove: a landing, a
 * store and a hidden chamber, 12 m square) lie IN the cliff, far wider and
 * deeper than the arch's recess — so with the lord inside, every camera the
 * game can hold stood in solid rock or above the cliff's turf, and the rooms
 * were never seen: the bench's `inside` shot came back black twice (user, P1
 * 11-01: "screenshot still not working"), and a player walking in got the
 * same. The landmark's roof lifts for every other building when the lord goes
 * in (the shell's setLift); the cave's equivalent is this: while he is inside,
 * the terrain and the cliff face are cut away over the rooms' footprint (grown
 * by `grow`) above the floor, and the cut is lined with rock walls (built in
 * `buildCave`), so the rooms are seen from above as a section through the
 * cliff. The rect is in the cut's frame: u across the mouth, s into the rock.
 *
 * And the line of sight: the camera may stand IN the cliff to one side of the
 * shaft (the bench's `inside` pose does, and a player's orbit can), with the
 * face between it and the rooms (the first shaft-only shot: half the frame
 * was rock). So while open the cut also takes any rock or turf that stands
 * between the eye and the shaft: a fragment whose sight line, carried on
 * down, lands inside the shaft at the rooms' height — the cutaway every
 * building's walls already make toward the camera. Only what hides the rooms
 * goes (a first try cut a cylinder round the line of sight and opened the
 * void beyond the shaft's edge); inside the rock nothing else stands (the
 * ground and the face are one-sided), so the cut draws as nothing at all.
 */
export interface CaveShaft {
  uMin: number;
  uMax: number;
  sMin: number;
  sMax: number;
  /** The footprint's own rect (the shaft less its grow): its floor apron's inner edge. */
  inner: { uMin: number; uMax: number; sMin: number; sMax: number };
  /** The shaft's middle (world x, z). */
  cx: number;
  cz: number;
}

export function caveShaftOf(cut: CaveCut, footprint: readonly (readonly [number, number])[] | null | undefined, grow = 0.7): CaveShaft | null {
  if (!footprint || footprint.length < 3) return null;
  let uMin = Infinity;
  let uMax = -Infinity;
  let sMin = Infinity;
  let sMax = -Infinity;
  for (const [x, z] of footprint) {
    const dx = x - cut.x;
    const dz = z - cut.z;
    const s = dx * cut.ix + dz * cut.iz;
    const u = dx * cut.iz - dz * cut.ix;
    uMin = Math.min(uMin, u);
    uMax = Math.max(uMax, u);
    sMin = Math.min(sMin, s);
    sMax = Math.max(sMax, s);
  }
  if (!Number.isFinite(uMin) || uMax - uMin < 1 || sMax - sMin < 1) return null;
  const uc = (uMin + uMax) / 2;
  const sc = (sMin + sMax) / 2;
  return {
    uMin: uMin - grow, uMax: uMax + grow, sMin: sMin - grow, sMax: sMax + grow, inner: { uMin, uMax, sMin, sMax },
    cx: cut.x + cut.iz * uc + cut.ix * sc,
    cz: cut.z - cut.ix * uc + cut.iz * sc,
  };
}

export class CaveCutPlugin extends MaterialPluginBase {
  constructor(material: Material, private readonly cut: CaveCut) {
    super(material, 'CaveCut', 220, { CAVECUT: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }
  override getClassName(): string {
    return 'CaveCutPlugin';
  }
  override isCompatible(_l: ShaderLanguage): boolean {
    return true;
  }
  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _s: Scene, mesh: AbstractMesh): void {
    defines['CAVECUT'] = !!(mesh.metadata as { caveCut?: boolean } | null)?.caveCut;
  }
  override getUniforms(_l?: ShaderLanguage) {
    return {
      ubo: CUT_UNIFORMS.map((name) => ({ name, size: 4, type: 'vec4' })),
      fragment: CUT_UNIFORMS.map((n) => `uniform vec4 ${n};`).join('\n'),
    };
  }
  override bindForSubMesh(ub: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    const c = this.cut;
    ub.updateFloat4('caveA', c.x, c.z, c.floor, 1);
    ub.updateFloat4('caveB', c.ix, c.iz, c.hw, c.top);
    const sh = c.shaft;
    ub.updateFloat4('caveC', c.spring, c.sMin, c.sMax, sh && c.open ? 1 : 0);
    if (sh) ub.updateFloat4('caveD', sh.uMin, sh.uMax, sh.sMin, sh.sMax);
    else ub.updateFloat4('caveD', 0, 0, 0, 0);
  }
  override getCustomCode(shaderType: string, l?: ShaderLanguage): Nullable<{ [p: string]: string }> {
    if (shaderType !== 'fragment') return null;
    if (l === ShaderLanguage.WGSL) {
      return {
        CUSTOM_FRAGMENT_MAIN_BEGIN: `
#ifdef CAVECUT
{
  let cvD: vec2f = fragmentInputs.vPositionW.xz - uniforms.caveA.xy;
  let cvS: f32 = dot(cvD, uniforms.caveB.xy);
  let cvU: f32 = dot(cvD, vec2f(uniforms.caveB.y, -uniforms.caveB.x));
  let cvV: f32 = fragmentInputs.vPositionW.y - uniforms.caveA.z;
  var cvUp: f32 = 0.0;
#ifdef NORMAL
  cvUp = normalize(fragmentInputs.vNormalW).y;
#endif
  if (cvS > uniforms.caveC.y && cvS < uniforms.caveC.z && cvV > 0.05 && (cvUp < 0.72 || cvV > 0.7)) {
    let au: f32 = abs(cvU) / uniforms.caveB.z;
    let rise: f32 = max(0.01, uniforms.caveB.w - uniforms.caveC.x);
    let dv: f32 = (cvV - uniforms.caveC.x) / rise;
    let inside: f32 = select(step(au * au + dv * dv, 1.0), step(au, 1.0), cvV <= uniforms.caveC.x);
    if (inside > 0.5) { discard; }
  }
  if (uniforms.caveC.w > 0.5 && cvV > 0.08) {
    if (cvU > uniforms.caveD.x && cvU < uniforms.caveD.y && cvS > uniforms.caveD.z && cvS < uniforms.caveD.w) { discard; }
    let cvEye: vec3f = scene.vEyePosition.xyz;
    let cvR: vec3f = fragmentInputs.vPositionW - cvEye;
    if (cvR.y < -0.001) {
      let cvT: f32 = (uniforms.caveA.z + 0.3 - cvEye.y) / cvR.y;
      if (cvT > 1.0) {
        let cvP: vec2f = cvEye.xz + cvR.xz * cvT - uniforms.caveA.xy;
        let cvPS: f32 = dot(cvP, uniforms.caveB.xy);
        let cvPU: f32 = dot(cvP, vec2f(uniforms.caveB.y, -uniforms.caveB.x));
        if (cvPU > uniforms.caveD.x && cvPU < uniforms.caveD.y && cvPS > uniforms.caveD.z && cvPS < uniforms.caveD.w) { discard; }
      }
    }
  }
}
#endif
`,
      };
    }
    return {
      CUSTOM_FRAGMENT_MAIN_BEGIN: `
#ifdef CAVECUT
{
  vec2 cvD = vPositionW.xz - caveA.xy;
  float cvS = dot(cvD, caveB.xy);
  float cvU = dot(cvD, vec2(caveB.y, -caveB.x));
  float cvV = vPositionW.y - caveA.z;
  float cvUp = 0.0;
#ifdef NORMAL
  cvUp = normalize(vNormalW).y;
#endif
  if (cvS > caveC.y && cvS < caveC.z && cvV > 0.05 && (cvUp < 0.72 || cvV > 0.7)) {
    float au = abs(cvU) / caveB.z;
    float rise = max(0.01, caveB.w - caveC.x);
    float dv = (cvV - caveC.x) / rise;
    float inside = cvV <= caveC.x ? step(au, 1.0) : step(au * au + dv * dv, 1.0);
    if (inside > 0.5) discard;
  }
  // the rooms' shaft, while the lord is inside (CaveShaft)
  if (caveC.w > 0.5 && cvV > 0.08) {
    if (cvU > caveD.x && cvU < caveD.y && cvS > caveD.z && cvS < caveD.w) discard;
    // ...and whatever stands between the eye and the shaft: carried on down
    // past this fragment, the sight line lands inside the shaft at the rooms
    vec3 cvR = vPositionW - vEyePosition.xyz;
    if (cvR.y < -0.001) {
      float cvT = (caveA.z + 0.3 - vEyePosition.y) / cvR.y;
      if (cvT > 1.0) {
        vec2 cvP = vEyePosition.xz + cvR.xz * cvT - caveA.xy;
        float cvPS = dot(cvP, caveB.xy);
        float cvPU = dot(cvP, vec2(caveB.y, -caveB.x));
        if (cvPU > caveD.x && cvPU < caveD.y && cvPS > caveD.z && cvPS < caveD.w) discard;
      }
    }
  }
}
#endif
`,
    };
  }
}

/** The cave's cut, from a landmark's `cave_mouth` (null: none). */
export function caveCutOf(lm: WildLandmark | null | undefined): CaveCut | null {
  const m = lm?.massing.find((b) => b.shape === 'cave_mouth');
  if (!lm || !m) return null;
  return caveCutOfSpec({ x: m.x, z: m.z, yaw: m.yaw ?? lm.yaw, w: m.w, h: m.h, depth: Math.max(3, m.depth ?? m.d ?? 7), floor: lm.pad_y, style: 'sea' });
}

/** The cut of any opening in rock. */
export function caveCutOfSpec(c: CaveSpec): CaveCut {
  const g = geomOf(c);
  // the cut is the arch's clean outline: the portal's rough inner edge and the recess's walls only ever stand INSIDE it
  return { x: c.x, z: c.z, floor: c.floor, ix: g.I[0], iz: g.I[2], hw: g.hw, top: g.h, spring: g.spring, sMin: -4.5, sMax: g.depth + 0.6 };
}

type V3 = [number, number, number];

function geomOf(c: CaveSpec) {
  const t = (c.yaw * Math.PI) / 180;
  const X: V3 = [Math.cos(t), 0, Math.sin(t)];
  const I: V3 = [-Math.sin(t), 0, Math.cos(t)]; // into the cliff (+EZ)
  const hw = Math.max(c.style === 'adit' ? 0.9 : 1.2, c.w / 2);
  const h = Math.max(c.style === 'adit' ? 2.0 : 2.2, c.h);
  // an adit is squared: a cap beam, not an arch (its "rise" is only the cut's rounded corners)
  const rise = c.style === 'adit' ? Math.min(0.35, hw * 0.3) : Math.min(hw * 0.92, h * 0.6);
  const depth = Math.max(3, c.depth);
  return { X, I, hw, h, rise, spring: h - rise, depth };
}

export interface CaveMouth {
  meshes: Mesh[];
  casters: Mesh[];
  surfaces: WalkSurface[];
  setSky(s: AtmosState): void;
  /** The landmark's shell lifted (the lord inside: the cave's rooms ARE its recess): the recess goes. */
  setLift(t: number): void;
  dispose(): void;
}

export function buildCaveMouth(scene: Scene, lm: WildLandmark, rockMat: StandardMaterial, groundAt: (x: number, z: number) => number, snow: SnowState): CaveMouth | null {
  const m = lm.massing.find((b) => b.shape === 'cave_mouth');
  if (!m) return null;
  return buildCave(scene, { x: m.x, z: m.z, yaw: m.yaw ?? lm.yaw, w: m.w, h: m.h, depth: Math.max(3, m.depth ?? m.d ?? 7), floor: lm.pad_y, style: 'sea' }, rockMat, groundAt, snow);
}

/** Any opening in rock (CaveSpec): the sea cave, the adit with its timber set, the land cave. */
export function buildCave(scene: Scene, spec: CaveSpec, rockMat: StandardMaterial, groundAt: (x: number, z: number) => number, snow: SnowState, cut: CaveCut | null = null): CaveMouth {
  const m = spec;
  const g = geomOf(spec);
  const floor = spec.floor;
  const adit = spec.style === 'adit';
  const r = rngOf(7717 + Math.round(Math.abs(m.x) * 3 + Math.abs(m.z) * 7));
  const W = (u: number, v: number, s: number): V3 => [m.x + g.X[0] * u + g.I[0] * s, floor + v, m.z + g.X[2] * u + g.I[2] * s];

  // --- the arch's outline in (u, v): up the left jamb, over, down the right ---
  const pts: { u: number; v: number; nu: number; nv: number }[] = [];
  const jamb = (u: number, from: number, to: number) => {
    const n = Math.max(2, Math.ceil(Math.abs(to - from) / 0.4));
    for (let i = 0; i < n; i++) pts.push({ u, v: from + ((to - from) * i) / n, nu: Math.sign(u), nv: 0 });
  };
  jamb(-g.hw, -0.45, g.spring);
  const na = Math.max(10, Math.ceil((Math.PI * (g.hw + g.rise)) / 2 / 0.38));
  for (let i = 0; i <= na; i++) {
    const a = Math.PI - (i / na) * Math.PI;
    const u = Math.cos(a) * g.hw;
    const v = g.spring + Math.sin(a) * g.rise;
    // the ellipse's outward normal
    const nu = Math.cos(a) / g.hw;
    const nv = Math.sin(a) / g.rise;
    const l = Math.hypot(nu, nv) || 1;
    pts.push({ u, v, nu: nu / l, nv: nv / l });
  }
  const right = pts.length;
  jamb(g.hw, g.spring, -0.45);
  pts.splice(right, 1); // (the arc's last point is the jamb's first)
  pts.push({ u: g.hw, v: -0.45, nu: 1, nv: 0 });
  const N = pts.length;
  // rough it: the inner edge broken in and out, the ring thick and thicker over the lintel
  const rough = pts.map((p, i) => {
    const k = hash2(i, 3, 771);
    const k2 = hash2(i >> 1, 5, 773);
    const top = Math.max(0, p.nv);
    return {
      off: -Math.abs(k * 0.6 + k2 * 0.4 - 0.5) * 0.5 - 0.03,
      th: (adit ? 0.35 : 1.0) + (adit ? 0.25 : 0.7) * hash2(i >> 1, 7, 775) + (adit ? 0.3 : 0.8) * top,
      sf: -(0.35 + 0.65 * hash2(i, 9, 777) + 0.35 * top),
    };
  });
  const inner = (i: number): { u: number; v: number } => ({ u: pts[i].u + pts[i].nu * rough[i].off, v: Math.max(pts[i].v + pts[i].nv * rough[i].off, pts[i].v < 0 ? pts[i].v : 0) });

  // --- the portal ring, in the cliff's own stone ---
  const pos: number[] = [];
  const idx: number[] = [];
  const push = (p: V3) => {
    pos.push(p[0], p[1], p[2]);
    return pos.length / 3 - 1;
  };
  const If: number[] = [];
  const Mf: number[] = [];
  const Of: number[] = [];
  const Ib: number[] = [];
  for (let i = 0; i < N; i++) {
    const q = inner(i);
    const p = pts[i];
    const rr = rough[i];
    const mj = (hash2(i, 11, 779) - 0.5) * 0.25;
    If.push(push(W(q.u, q.v, rr.sf)));
    Mf.push(push(W(q.u + p.nu * rr.th * 0.5, q.v + p.nv * rr.th * 0.5, rr.sf * 0.55 + mj)));
    Of.push(push(W(q.u + p.nu * rr.th, q.v + p.nv * rr.th, 0.9)));
    Ib.push(push(W(q.u, q.v, 1.9)));
  }
  const fwdOut: V3 = [-g.I[0], 0, -g.I[2]];
  for (let i = 0; i + 1 < N; i++) {
    const p = pts[i];
    const outN: V3 = [fwdOut[0] + g.X[0] * p.nu * 0.4, p.nv * 0.4, fwdOut[2] + g.X[2] * p.nu * 0.4];
    // the front: inner edge out to the middle, the middle back into the face
    wind(pos, idx, If[i], Mf[i], Mf[i + 1], outN);
    wind(pos, idx, If[i], Mf[i + 1], If[i + 1], outN);
    wind(pos, idx, Mf[i], Of[i], Of[i + 1], outN);
    wind(pos, idx, Mf[i], Of[i + 1], Mf[i + 1], outN);
    // the soffit and the jambs' inner faces, facing into the opening
    const inN: V3 = [-g.X[0] * p.nu, -p.nv, -g.X[2] * p.nu];
    wind(pos, idx, If[i], Ib[i], Ib[i + 1], inN);
    wind(pos, idx, If[i], Ib[i + 1], If[i + 1], inN);
  }
  // ...and its back, on vertices of its own: seen past the jamb from outside the
  // opening's width, a one-sided soffit let the sky through the cut behind it
  {
    const cp = (k: number) => push([pos[k * 3], pos[k * 3 + 1], pos[k * 3 + 2]]);
    const IfB = If.map(cp);
    const IbB = Ib.map(cp);
    for (let i = 0; i + 1 < N; i++) {
      const p = pts[i];
      const outN: V3 = [g.X[0] * p.nu, p.nv, g.X[2] * p.nu];
      wind(pos, idx, IfB[i], IbB[i], IbB[i + 1], outN);
      wind(pos, idx, IfB[i], IbB[i + 1], IfB[i + 1], outN);
    }
  }
  const ringNrm: number[] = new Array(pos.length).fill(0);
  VertexData.ComputeNormals(pos, idx, ringNrm);
  const ring = new Mesh('wild:cave:portal', scene);
  {
    const vd = new VertexData();
    vd.positions = pos;
    vd.normals = ringNrm;
    vd.indices = idx;
    vd.applyToMesh(ring);
  }
  ring.material = rockMat;
  ring.isPickable = false;
  ring.receiveShadows = true;

  // --- the recess: the outline carried back, narrowing and lowering, closed; unlit ---
  const tp: number[] = [];
  const tc: number[] = [];
  const ti: number[] = [];
  const shade = (s: number, v: number, k: number): number => {
    // the day's light reaches a few metres in and is gone
    const f = 1 - Math.min(1, Math.max(0, (s - 1.2) / (g.depth * 0.62)));
    return (0.36 + 0.1 * k) * Math.pow(f, 2.2) * (v < 0.15 ? 1.1 : 1);
  };
  const tpush = (p: V3, b: number) => {
    tp.push(p[0], p[1], p[2]);
    tc.push(0.44 * b, 0.42 * b, 0.39 * b, 1);
    return tp.length / 3 - 1;
  };
  const steps = Math.max(4, Math.ceil(g.depth / 0.9));
  const rings: number[][] = [];
  const floors: [number, number][] = [];
  for (let k = 0; k <= steps; k++) {
    const s = 1.6 + ((g.depth - 1.6) * k) / steps;
    const f = k / steps;
    const sc = 1 - 0.3 * f;
    const lower = 1 - 0.35 * f;
    const row: number[] = [];
    for (let i = 0; i < N; i++) {
      const q = inner(i);
      const wob = -hash2(i, k, 781) * 0.2;
      const u = q.u * sc + pts[i].nu * wob;
      const v = Math.max(0.0, q.v * lower + pts[i].nv * wob);
      row.push(tpush(W(u, v, s), shade(s, v, hash2(i, k, 783))));
    }
    rings.push(row);
    floors.push([tpush(W(-g.hw * sc, 0.02, s), shade(s, 0, 0.5)), tpush(W(g.hw * sc, 0.02, s), shade(s, 0, 0.5))]);
  }
  for (let k = 0; k < steps; k++) {
    const A = rings[k];
    const B = rings[k + 1];
    for (let i = 0; i + 1 < N; i++) {
      const p = pts[i];
      const inN: V3 = [-g.X[0] * p.nu, -p.nv, -g.X[2] * p.nu];
      wind(tp, ti, A[i], B[i], B[i + 1], inN);
      wind(tp, ti, A[i], B[i + 1], A[i + 1], inN);
    }
    const [a0, a1] = floors[k];
    const [b0, b1] = floors[k + 1];
    wind(tp, ti, a0, b0, b1, [0, 1, 0]);
    wind(tp, ti, a0, b1, a1, [0, 1, 0]);
  }
  // the floor from the threshold in, and the cave's end (a fan over its last ring)
  {
    const a0 = tpush(W(-g.hw * 1.05, 0.02, -0.4), shade(0, 0, 0.6));
    const a1 = tpush(W(g.hw * 1.05, 0.02, -0.4), shade(0, 0, 0.6));
    const [b0, b1] = floors[0];
    wind(tp, ti, a0, b0, b1, [0, 1, 0]);
    wind(tp, ti, a0, b1, a1, [0, 1, 0]);
    const last = rings[steps];
    const c = tpush(W(0, g.h * 0.3, g.depth + 0.2), 0);
    for (let i = 0; i + 1 < N; i++) wind(tp, ti, last[i], last[i + 1], c, [-g.I[0], 0, -g.I[2]]);
    const [f0, f1] = floors[steps];
    wind(tp, ti, f0, f1, c, [-g.I[0], 0, -g.I[2]]);
  }
  const tn: number[] = new Array(tp.length).fill(0);
  VertexData.ComputeNormals(tp, ti, tn);
  const recess = new Mesh('wild:cave:recess', scene);
  {
    const vd = new VertexData();
    vd.positions = tp;
    vd.normals = tn;
    vd.colors = tc;
    vd.indices = ti;
    vd.applyToMesh(recess);
  }
  const dark = new StandardMaterial('mat:wild:caveDark', scene);
  dark.disableLighting = true;
  dark.diffuseColor = Color3.Black();
  dark.specularColor = Color3.Black();
  dark.ambientColor = Color3.Black();
  dark.emissiveColor = new Color3(0.8, 0.8, 0.8);
  dark.backFaceCulling = false;
  recess.material = dark;
  recess.isPickable = false;
  recess.receiveShadows = false;
  recess.hasVertexAlpha = false;

  // --- wet stones on the threshold, and fallen blocks at the jambs' feet ---
  const stones = createRock(scene, 'wild:cave:stones', 'boulder', 13);
  const wet = new StandardMaterial(spec.style === 'sea' ? 'mat:wild:wetStone' : 'mat:wild:caveStone', scene);
  if (spec.style === 'sea') {
    wet.diffuseColor = new Color3(0.3, 0.29, 0.27);
    wet.specularColor = new Color3(0.38, 0.38, 0.36);
    wet.specularPower = 52;
  } else {
    // a land cave's and a mine's threshold is dry: broken stone, spoil trodden flat
    wet.diffuseColor = new Color3(0.46, 0.44, 0.41);
    wet.specularColor = new Color3(0.04, 0.04, 0.04);
  }
  addCloudShadow(wet, { outdoorOnly: true });
  addSnow(wet, snow, { hold: 0.6 });
  stones.material = wet;
  stones.isPickable = false;
  stones.receiveShadows = true;
  const mats: number[] = [];
  const put = (x: number, y: number, z: number, sx: number, sy: number, sz: number, yaw: number) => {
    const c = Math.cos(yaw);
    const s = Math.sin(yaw);
    mats.push(c * sx, 0, -s * sx, 0, 0, sy, 0, 0, s * sz, 0, c * sz, 0, x, y, z, 1);
  };
  for (let i = 0; i < (adit ? 12 : 26); i++) {
    const s = -3.2 + r() * 4.4;
    const u = (r() - 0.5) * 2 * g.hw * (s > 0.5 ? 0.8 : 1.25);
    const p = W(u, 0, s);
    const y = s > 0.6 ? floor : groundAt(p[0], p[2]);
    const sz = 0.14 + r() * r() * 0.45;
    put(p[0], y - sz * 0.25, p[2], sz * (1 + r() * 0.5), sz * 0.6, sz, r() * 6.3);
  }
  for (const sd of [-1, 1]) {
    for (let i = 0; i < 3; i++) {
      const p = W(sd * (g.hw + 0.4 + r() * 1.6), 0, -0.6 - r() * 1.2);
      const sz = 0.5 + r() * 0.7;
      put(p[0], groundAt(p[0], p[2]) - sz * 0.3, p[2], sz * 1.2, sz * 0.8, sz, r() * 6.3);
    }
  }
  stones.thinInstanceSetBuffer('matrix', new Float32Array(mats), 16, true);
  stones.thinInstanceRefreshBoundingInfo(false);

  // AN ADIT'S TIMBER: the portal set (two posts, a cap beam, the lagging over
  // the cap and down the sides), a sill and the first sets of the drift going
  // back into the dark (each darker than the last: no sun reaches in), and
  // the barrow's plank track out over the threshold
  let timber: Mesh | null = null;
  if (adit) {
    const kit = settlementKit(scene);
    timber = MeshBuilder.CreateBox('wild:cave:timber', { size: 1 }, scene);
    timber.material = kit.detailMat;
    timber.isPickable = false;
    timber.receiveShadows = true;
    const tm: number[] = [];
    const tc: number[] = [];
    const put = (u: number, v: number, s: number, ax: V3, ay: V3, sx: number, sy: number, sz: number, k: number) => {
      const p = W(u, v, s);
      const az: V3 = [ax[1] * ay[2] - ax[2] * ay[1], ax[2] * ay[0] - ax[0] * ay[2], ax[0] * ay[1] - ax[1] * ay[0]];
      tm.push(ax[0] * sx, ax[1] * sx, ax[2] * sx, 0, ay[0] * sy, ay[1] * sy, ay[2] * sy, 0, az[0] * sz, az[1] * sz, az[2] * sz, 0, p[0], p[1], p[2], 1);
      const c = 0.56 * k;
      tc.push(c * (0.95 + 0.1 * r()), c * 0.8, c * 0.6, 1);
    };
    const Y: V3 = [0, 1, 0];
    const post = 0.24;
    const set = (s: number, k: number, lean: number) => {
      // the posts lean in a little at the head (a drift set's batter)
      for (const sd of [-1, 1]) {
        const u0 = sd * (g.hw - post * 0.5 - 0.05);
        const lx = -sd * lean;
        const ay = [g.X[0] * lx, 1, g.X[2] * lx] as V3;
        const l = Math.hypot(ay[0], ay[1], ay[2]);
        put(u0 + (sd * -lean * g.h) / 2, g.h / 2, s, g.X, [ay[0] / l, ay[1] / l, ay[2] / l], post, g.h + 0.05, post, k);
      }
      // the cap beam over them, proud at each end
      put(0, g.h + 0.14, s, g.X, Y, g.hw * 2 + 0.55, 0.28, 0.3, k);
    };
    set(-0.12, 1, 0.025);
    // the lagging over the cap: boards laid across, a few broken or slipped
    for (let i = 0; i < 4; i++) put((r() - 0.5) * 0.1, g.h + 0.34 + i * 0.16, 0.25 + i * 0.12, g.X, Y, g.hw * 2 + 0.2 + r() * 0.4, 0.06, 0.32, 0.9);
    // the side lagging: boards stood behind the posts, the first two metres in
    for (const sd of [-1, 1]) {
      for (let s = 0.2; s < 2.2; s += 0.34) put(sd * (g.hw - 0.04), g.h * 0.5, s, g.I, Y, 0.3, g.h * (0.9 + 0.1 * r()), 0.05, Math.max(0.25, 1 - s * 0.32));
    }
    // the drift's sets going back, darker each
    for (let k = 1; k <= 3; k++) {
      const s = k * 1.25;
      if (s > g.depth - 0.8) break;
      set(s, Math.max(0.08, 0.75 - k * 0.24), 0.02);
    }
    // a sill log across the threshold and the barrow's planks out over the spoil
    put(0, 0.08, -0.15, g.X, Y, g.hw * 2 + 0.4, 0.16, 0.22, 0.9);
    for (let i = 0; i < 3; i++) {
      const s0 = -0.6 - i * 2.05;
      const p = W(0.12, 0, s0);
      const y = Math.max(floor, groundAt(p[0], p[2])) + 0.04;
      put(0.12 + (r() - 0.5) * 0.15, y - floor, s0, g.I, Y, 2.0, 0.06, 0.32, 0.85);
    }
    timber.thinInstanceSetBuffer('matrix', new Float32Array(tm), 16, true);
    timber.thinInstanceSetBuffer('color', new Float32Array(tc), 4, true);
    timber.thinInstanceRefreshBoundingInfo(false);
  }

  // THE SHAFT'S LINING (CaveShaft): rock walls round the cut over the rooms,
  // from the floor up to the ground at the cut's edge, facing in — so from any
  // camera outside the shaft the near wall is its back (culled) and the far
  // walls stand as the cut face of the cliff; and a floor apron of the same
  // stone between the rooms' outer walls and the lining. Drawn only while the
  // cut is open (setLift).
  let lining: Mesh | null = null;
  const sh = cut?.shaft ?? null;
  if (cut && sh) {
    const lp: number[] = [];
    const li: number[] = [];
    const U: V3 = [cut.iz, 0, -cut.ix];
    const at = (u: number, s: number): [number, number] => [cut.x + U[0] * u + cut.ix * s, cut.z + U[2] * u + cut.iz * s];
    /** A quad a-b-c-d (in order round it), its front face toward `out`. */
    const quad = (a: V3, b: V3, c: V3, d: V3, out: V3) => {
      const o = lp.length / 3;
      lp.push(...a, ...b, ...c, ...d);
      wind(lp, li, o, o + 1, o + 2, out);
      wind(lp, li, o, o + 2, o + 3, out);
    };
    const y0 = floor - 0.06;
    // each edge walked from one corner to the next, the wall's face toward the shaft's middle
    const corners: [number, number][] = [[sh.uMin, sh.sMin], [sh.uMax, sh.sMin], [sh.uMax, sh.sMax], [sh.uMin, sh.sMax]];
    const mid = at((sh.uMin + sh.uMax) / 2, (sh.sMin + sh.sMax) / 2);
    for (let e = 0; e < 4; e++) {
      const [ua, sa] = corners[e];
      const [ub, sb] = corners[(e + 1) % 4];
      const len = Math.hypot(ub - ua, sb - sa);
      const n = Math.max(1, Math.ceil(len / 0.5));
      for (let i = 0; i < n; i++) {
        const [xa, za] = at(ua + ((ub - ua) * i) / n, sa + ((sb - sa) * i) / n);
        const [xb, zb] = at(ua + ((ub - ua) * (i + 1)) / n, sa + ((sb - sa) * (i + 1)) / n);
        const ta = groundAt(xa, za) + 0.05;
        const tb = groundAt(xb, zb) + 0.05;
        if (ta < floor + 0.15 && tb < floor + 0.15) continue;
        const A: V3 = [xa, y0, za];
        const B: V3 = [xb, y0, zb];
        const C: V3 = [xb, Math.max(floor, tb), zb];
        const D: V3 = [xa, Math.max(floor, ta), za];
        // its face looks at the shaft's middle
        quad(A, B, C, D, [mid[0] - (xa + xb) / 2, 0, mid[1] - (za + zb) / 2]);
      }
    }
    // the apron: the strip between the footprint and the lining, at the floor
    const fy = floor + 0.01;
    const P4 = (u: number, s: number): V3 => {
      const [x, z] = at(u, s);
      return [x, fy, z];
    };
    const I = sh.inner;
    const strips: [number, number, number, number][] = [
      [sh.uMin, sh.uMax, sh.sMin, I.sMin],
      [sh.uMin, sh.uMax, I.sMax, sh.sMax],
      [sh.uMin, I.uMin, I.sMin, I.sMax],
      [I.uMax, sh.uMax, I.sMin, I.sMax],
    ];
    for (const [u0, u1, s0, s1] of strips) {
      if (u1 - u0 < 0.01 || s1 - s0 < 0.01) continue;
      const a = P4(u0, s0);
      const b = P4(u1, s0);
      const c = P4(u1, s1);
      const d = P4(u0, s1);
      quad(a, b, c, d, [0, 1, 0]);
    }
    if (li.length) {
      const ln: number[] = new Array(lp.length).fill(0);
      VertexData.ComputeNormals(lp, li, ln);
      lining = new Mesh('wild:cave:shaft', scene);
      const vd = new VertexData();
      vd.positions = lp;
      vd.normals = ln;
      vd.indices = li;
      vd.applyToMesh(lining);
      lining.material = rockMat;
      lining.isPickable = false;
      lining.receiveShadows = false;
      lining.setEnabled(false);
    }
  }

  // the cave's floor is the walk's ground under the cliff
  const surfaces: WalkSurface[] = [
    { x: m.x + g.I[0] * (g.depth / 2), z: m.z + g.I[2] * (g.depth / 2), ax: g.I[0], az: g.I[2], hl: g.depth / 2, hw: g.hw * 0.8, y0: floor, y1: floor, skirt: null, replace: true },
  ];
  return {
    meshes: [ring, recess, stones, ...(timber ? [timber] : []), ...(lining ? [lining] : [])],
    casters: timber ? [ring, stones, timber] : [ring, stones],
    surfaces,
    setSky(s: AtmosState) {
      // only the day's diffuse light at the mouth: no glow after dark
      const k = Math.max(0.03, 1 - s.night * 0.95) * Math.min(1.15, 0.55 + 0.6 * Math.max(0, s.sunIntensity));
      dark.emissiveColor.set(k * 0.9, k * 0.92, k * 0.95);
    },
    setLift(t: number) {
      recess.setEnabled(t < 0.5);
      // the rooms' shaft opens with the lift (CaveShaft)
      if (cut?.shaft) cut.open = t >= 0.5 ? 1 : 0;
      lining?.setEnabled(t >= 0.5);
    },
    dispose() {
      ring.dispose();
      recess.dispose();
      stones.dispose();
      timber?.dispose();
      dark.dispose();
      wet.dispose();
    },
  };
}
