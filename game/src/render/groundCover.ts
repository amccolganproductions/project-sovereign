import type { AbstractEngine, AbstractMesh, BaseTexture, Material, MaterialDefines, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { Color3, MaterialPluginBase, Mesh, ShaderLanguage, StandardMaterial, Vector3, VertexData } from '@babylonjs/core';
import { pinGlslLights } from './people/gpuGate';

/**
 * GROUND COVER — grass, bracken, heather, marram and reed standing up out of
 * the ground about the camera, swaying, thinning with distance, flattened
 * where feet go and bowed under snow.
 *
 * Nothing per tuft lives on the CPU after the build, and nothing needs a new
 * vertex buffer (C8): each kind is ONE mesh — a disc of tufts laid out in a
 * pattern that repeats every PERIOD metres — that the camera drags along,
 * snapped to the period so the pattern maps onto itself and nothing swims.
 * The vertex shader does the rest from the world position of each tuft's root
 * (carried in the uv): it reads the place's COVER MASK (how much of each kind
 * grows here) and keeps or drops the tuft against a hash of where it stands,
 * reads the GROUND HEIGHT texture to stand it on the terrain, turns it, sizes
 * it, shrinks it toward the fade radius, bows it in the wind (more toward the
 * tip, the tip's height fraction riding the vertex colour's alpha), flattens
 * it on worn ground and buries it under snow. A second, sparser disc of
 * larger tufts carries each kind out past the dense one, cross-faded.
 *
 * Shared: it needs a cover mask (RGBA, the kinds by channel) and a height
 * texture over the same ground, each with its rect; nothing here knows about
 * the wild.
 */

export type CoverKindName = 'grass' | 'bracken' | 'heather' | 'marram' | 'reed';

export interface CoverKindSpec {
  name: CoverKindName;
  /** Which mask channel drives it (0..3), times `channelScale`. */
  channel: number;
  /** An optional second texture channel that multiplies it (e.g. wet for reed). */
  gate?: { channel: number; tex: 'aux' };
  /** Tufts per square metre where the mask is 1, close in. */
  density: number;
}

export interface GroundCoverOpts {
  mask: BaseTexture;
  maskRect: [number, number, number, number];
  height: BaseTexture;
  heightRect: [number, number, number, number];
  /** Worn ground (R) for flattening, and an aux mask for gates (wet/shore), same rect as `auxRect`. */
  wear: BaseTexture;
  wearRect: [number, number, number, number];
  aux: BaseTexture;
  auxRect: [number, number, number, number];
  kinds: CoverKindSpec[];
  /** low: the dense near disc alone, thinner (no far disc: no tufts past ~15 m). */
  quality: 'low' | 'medium' | 'high';
  month: number;
}

const PERIOD = 8;

function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

type RGB = [number, number, number];

/** One tuft's geometry about its root (0,0,0): positions, normals, colours (a = height fraction). */
interface Tuft {
  pos: number[];
  nrm: number[];
  col: number[];
  idx: number[];
}

function newTuft(): Tuft {
  return { pos: [], nrm: [], col: [], idx: [] };
}

/** A blade: a bent, tapering strip from the root to a point. `segs` 1 = one triangle. */
function blade(t: Tuft, ang: number, lean: number, h: number, w: number, base: RGB, tip: RGB, segs: number, curl = 0.5): void {
  const dx = Math.cos(ang);
  const dz = Math.sin(ang);
  // the blade's face normal: across it, tilted up (lit like the turf)
  const nx = -dz;
  const nz = dx;
  const b0 = t.pos.length / 3;
  const pts: [number, number, number, number][] = []; // x, y, z, frac
  for (let s = 0; s <= segs; s++) {
    const f = s / (segs + 0.0001);
    const fr = s / segs;
    const y = h * fr;
    const out = lean * h * Math.pow(fr, 1 + curl);
    pts.push([dx * out, y, dz * out, f]);
  }
  for (let s = 0; s <= segs; s++) {
    const [x, y, z, f] = pts[s];
    const fr = s / segs;
    const half = s === segs ? 0 : w * (1 - fr * 0.85) * 0.5;
    const c: RGB = [base[0] + (tip[0] - base[0]) * fr, base[1] + (tip[1] - base[1]) * fr, base[2] + (tip[2] - base[2]) * fr];
    if (s === segs) {
      t.pos.push(x, y, z);
      t.nrm.push(nx * 0.4, 0.9, nz * 0.4);
      t.col.push(c[0], c[1], c[2], Math.min(1, f));
    } else {
      t.pos.push(x - nx * half, y, z - nz * half, x + nx * half, y, z + nz * half);
      t.nrm.push(nx * 0.4, 0.9, nz * 0.4, nx * 0.4, 0.9, nz * 0.4);
      t.col.push(c[0], c[1], c[2], fr, c[0], c[1], c[2], fr);
    }
  }
  // strips: verts per row 2 (last row 1)
  for (let s = 0; s < segs; s++) {
    const a = b0 + s * 2;
    const b = a + 1;
    if (s === segs - 1) {
      const tipI = b0 + segs * 2;
      t.idx.push(a, b, tipI, a, tipI, b);
    } else {
      const c = a + 2;
      const d = a + 3;
      t.idx.push(a, b, c, b, d, c, a, c, b, b, c, d);
    }
  }
}

const mixC = (a: RGB, b: RGB, k: number): RGB => [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k];

/** The tuft of a kind, from a stream (variety within the kind). `big` = the sparse far set. */
function makeTuft(kind: CoverKindName, r: () => number, big: boolean): Tuft {
  const t = newTuft();
  const k = big ? 1.25 : 1;
  switch (kind) {
    case 'grass': {
      // short fine blades, many of them: the turf's own edge against the light,
      // not a scatter of spikes; a seed stem only now and then
      const n = big ? 8 : 12;
      const kk = big ? 1.15 : 1;
      for (let i = 0; i < n; i++) {
        // the turf's own greens (the ground tile's), so a blade is the turf standing up
        // calibrated with the turf (wild ground, against the settlement tier's): soft, light greens
        const dark: RGB = mixC([0.26, 0.33, 0.15], [0.3, 0.37, 0.17], r());
        const tip: RGB = r() < 0.22 ? [0.66, 0.62, 0.4] : mixC([0.46, 0.56, 0.26], [0.54, 0.62, 0.3], r());
        const a = r() * Math.PI * 2;
        const d = r() * 0.09;
        const b0 = t.pos.length / 3;
        blade(t, a, 0.2 + r() * 0.5, (0.13 + r() * 0.24) * kk, 0.03 * kk, dark, tip, 1, 0.6);
        for (let v = b0; v < t.pos.length / 3; v++) {
          t.pos[v * 3] += Math.cos(a) * d;
          t.pos[v * 3 + 2] += Math.sin(a) * d;
        }
      }
      if (r() < 0.12) blade(t, r() * Math.PI * 2, 0.08, (0.35 + r() * 0.2) * k, 0.014 * k, [0.26, 0.3, 0.13], [0.52, 0.46, 0.3], 1, 0.2);
      break;
    }
    case 'marram': {
      const n = 7;
      for (let i = 0; i < n; i++) {
        blade(t, r() * Math.PI * 2, 0.3 + r() * 0.4, (0.55 + r() * 0.35) * k, 0.03 * k, [0.3, 0.36, 0.24], [0.64, 0.66, 0.5], 3, 1.1);
      }
      break;
    }
    case 'reed': {
      const n = 4;
      for (let i = 0; i < n; i++) {
        const a = r() * Math.PI * 2;
        const h = (1.4 + r() * 0.8) * k;
        blade(t, a, 0.05 + r() * 0.08, h, 0.03 * k, [0.26, 0.32, 0.14], [0.5, 0.5, 0.28], 2, 0.1);
        // leaves off the stem
        blade(t, a + 1.7, 0.7, h * 0.55, 0.05 * k, [0.26, 0.34, 0.14], [0.42, 0.48, 0.2], 2, 0.8);
        // the plume: a dark-brown spray at the top
        const px = Math.cos(a) * 0.05 * h;
        const pz = Math.sin(a) * 0.05 * h;
        const b0 = t.pos.length / 3;
        for (let j = 0; j < 2; j++) {
          const pa = a + j * 1.57;
          t.pos.push(px, h * 0.84, pz, px + Math.cos(pa) * 0.022 * k, h * 0.93, pz + Math.sin(pa) * 0.022 * k, px, h * 1.03, pz);
          for (let q = 0; q < 3; q++) {
            t.nrm.push(Math.cos(pa), 0.6, Math.sin(pa));
            t.col.push(0.28, 0.21, 0.15, 1);
          }
          t.idx.push(b0 + j * 3, b0 + j * 3 + 1, b0 + j * 3 + 2, b0 + j * 3, b0 + j * 3 + 2, b0 + j * 3 + 1);
        }
      }
      break;
    }
    case 'heather': {
      // a low cushion of twiggy sprays, the flowering tips coloured
      const n = 7;
      for (let i = 0; i < n; i++) {
        const a = r() * Math.PI * 2;
        const d = r() * 0.16 * k;
        const b0 = t.pos.length / 3;
        blade(t, a, 0.5 + r() * 0.5, (0.14 + r() * 0.14) * k, 0.08 * k, [0.13, 0.13, 0.07], r() < 0.5 ? [0.3, 0.3, 0.16] : [0.36, 0.25, 0.3], 1, 0.3);
        for (let v = b0; v < t.pos.length / 3; v++) {
          t.pos[v * 3] += Math.cos(a) * d;
          t.pos[v * 3 + 2] += Math.sin(a) * d;
        }
      }
      break;
    }
    case 'bracken': {
      // fronds: a stem rising and arching, pinnae paired along it
      const fronds = big ? 3 : 4;
      for (let f = 0; f < fronds; f++) {
        const a = r() * Math.PI * 2;
        const h = (0.55 + r() * 0.45) * k;
        const reach = (0.45 + r() * 0.3) * k;
        const dx = Math.cos(a);
        const dz = Math.sin(a);
        const nx = -dz;
        const nz = dx;
        const steps = 7;
        const at = (s: number): [number, number, number] => {
          const u = s / steps;
          return [dx * reach * u, h * Math.sin(u * Math.PI * 0.62) * (1 - 0.25 * u * u), dz * reach * u];
        };
        // the stipe: a thin strip from the ground to the first pinna
        const b0 = t.pos.length / 3;
        const p1 = at(1);
        t.pos.push(-nx * 0.008, 0, -nz * 0.008, nx * 0.008, 0, nz * 0.008, p1[0], p1[1], p1[2]);
        for (let q = 0; q < 3; q++) {
          t.nrm.push(nx, 0.3, nz);
          t.col.push(0.22, 0.24, 0.1, q === 2 ? 0.6 : 0);
        }
        t.idx.push(b0, b0 + 1, b0 + 2, b0, b0 + 2, b0 + 1);
        for (let s = 1; s < steps; s++) {
          const p = at(s);
          const q = at(s + 1);
          const len = (1 - s / steps) * 0.17 * k + 0.035;
          for (const side of [-1, 1]) {
            const tipX = (p[0] + q[0]) / 2 + nx * side * len;
            const tipZ = (p[2] + q[2]) / 2 + nz * side * len;
            const tipY = (p[1] + q[1]) / 2 - len * 0.35;
            const c: RGB = s % 2 ? [0.24, 0.35, 0.12] : [0.29, 0.4, 0.15];
            const bb = t.pos.length / 3;
            t.pos.push(p[0], p[1], p[2], q[0], q[1], q[2], tipX, tipY, tipZ);
            for (let v = 0; v < 3; v++) {
              t.nrm.push(nx * 0.2, 0.95, nz * 0.2);
              t.col.push(c[0], c[1], c[2], 0.6 + 0.4 * (s / steps));
            }
            t.idx.push(bb, bb + 1, bb + 2, bb, bb + 2, bb + 1);
          }
        }
      }
      break;
    }
  }
  return t;
}

/**
 * The disc for one kind: tufts on a jittered grid that repeats every PERIOD
 * metres, kept inside [rMin, rMax] of the mesh centre. uv = the tuft root
 * relative to the centre; position = the vertex about its root.
 */
function* buildDisc(scene: Scene, name: string, kind: CoverKindName, density: number, rMin: number, rMax: number, big: boolean, seed: number): Generator<void, Mesh> {
  const r = rng(seed);
  const perCell = Math.max(1, Math.round(density * PERIOD * PERIOD));
  // the pattern of one period: root offsets, each with its own tuft variant
  const pattern: [number, number][] = [];
  const side = Math.ceil(Math.sqrt(perCell));
  const step = PERIOD / side;
  for (let i = 0; i < side; i++) for (let j = 0; j < side; j++) pattern.push([(i + 0.1 + 0.8 * r()) * step, (j + 0.1 + 0.8 * r()) * step]);
  const variants = Array.from({ length: 12 }, () => makeTuft(kind, r, big));
  const pos: number[] = [];
  const nrm: number[] = [];
  const col: number[] = [];
  const uv: number[] = [];
  const idx: number[] = [];
  const n = Math.ceil(rMax / PERIOD);
  let vi = 0;
  for (let cx = -n; cx < n; cx++) {
    if (!((cx + n) & 3)) yield;
    for (let cz = -n; cz < n; cz++) {
      for (let k = 0; k < pattern.length; k++) {
        const x = cx * PERIOD + pattern[k][0];
        const z = cz * PERIOD + pattern[k][1];
        const d = Math.hypot(x, z);
        if (d < rMin || d > rMax) continue;
        const t = variants[(k * 7 + 3) % variants.length];
        const base = vi;
        for (let v = 0; v < t.pos.length / 3; v++) {
          pos.push(t.pos[v * 3], t.pos[v * 3 + 1], t.pos[v * 3 + 2]);
          nrm.push(t.nrm[v * 3], t.nrm[v * 3 + 1], t.nrm[v * 3 + 2]);
          col.push(t.col[v * 4], t.col[v * 4 + 1], t.col[v * 4 + 2], t.col[v * 4 + 3]);
          uv.push(x, z);
        }
        for (const q of t.idx) idx.push(base + q);
        vi += t.pos.length / 3;
      }
    }
  }
  const m = new Mesh(name, scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.colors = col;
  vd.uvs = uv;
  vd.indices = vi > 65535 ? new Uint32Array(idx) : idx;
  vd.applyToMesh(m);
  m.isPickable = false;
  m.alwaysSelectAsActiveMesh = true;
  m.doNotSyncBoundingInfo = true;
  return m;
}

// ---------------------------------------------------------------------------
// The material
// ---------------------------------------------------------------------------

export class CoverState {
  snow = 0;
  /** Season tint of the kind's colour. */
  tint = new Color3(1, 1, 1);
  /** Flower/tip tint (heather bloom, bracken rust). */
  tip = new Color3(1, 1, 1);
  sunDir = new Vector3(0, 1, 0);
  sunColor = new Color3(1, 1, 1);
}

class CoverPlugin extends MaterialPluginBase {
  private readonly t0 = performance.now();
  constructor(
    material: Material,
    private readonly o: GroundCoverOpts,
    private readonly st: CoverState,
    private readonly chan: [number, number, number, number],
    private readonly gate: [number, number, number, number] | null,
    private readonly fade: [number, number, number, number],
    private readonly sway: number,
  ) {
    super(material, 'GroundCover', 230, { GROUNDCOVER: false, GCGATE: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }
  override getClassName(): string {
    return 'GroundCoverPlugin';
  }
  override isCompatible(l: ShaderLanguage): boolean {
    return l === ShaderLanguage.GLSL;
  }
  override isReadyForSubMesh(_d: MaterialDefines, _s: Scene, _e: AbstractEngine): boolean {
    return this.o.mask.isReady() && this.o.height.isReady() && this.o.wear.isReady() && this.o.aux.isReady();
  }
  override prepareDefinesBeforeAttributes(d: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    d['GROUNDCOVER'] = true;
    d['GCGATE'] = !!this.gate;
    (d as unknown as { _needUVs: boolean })._needUVs = true;
  }
  override getSamplers(s: string[]): void {
    s.push('gcMask', 'gcHeight', 'gcWear', 'gcAux');
  }
  override getActiveTextures(a: BaseTexture[]): void {
    a.push(this.o.mask, this.o.height, this.o.wear, this.o.aux);
  }
  override hasTexture(t: BaseTexture): boolean {
    return t === this.o.mask || t === this.o.height || t === this.o.wear || t === this.o.aux;
  }
  override getUniforms() {
    const names = ['gcMaskRect', 'gcHRect', 'gcWearRect', 'gcAuxRect', 'gcChan', 'gcGate', 'gcFade', 'gcP', 'gcTint', 'gcTip', 'gcSun', 'gcSunC'];
    const decl = names.map((n) => `uniform vec4 ${n};`).join('\n');
    return { ubo: names.map((name) => ({ name, size: 4, type: 'vec4' })), vertex: decl, fragment: decl };
  }
  override bindForSubMesh(ub: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    const o = this.o;
    const st = this.st;
    ub.updateFloat4('gcMaskRect', ...o.maskRect);
    ub.updateFloat4('gcHRect', ...o.heightRect);
    ub.updateFloat4('gcWearRect', ...o.wearRect);
    ub.updateFloat4('gcAuxRect', ...o.auxRect);
    ub.updateFloat4('gcChan', ...this.chan);
    ub.updateFloat4('gcGate', ...(this.gate ?? [0, 0, 0, 0]));
    ub.updateFloat4('gcFade', ...this.fade);
    ub.updateFloat4('gcP', ((performance.now() - this.t0) / 1000) % 3600, st.snow, this.sway, 0);
    ub.updateFloat4('gcTint', st.tint.r, st.tint.g, st.tint.b, 1);
    ub.updateFloat4('gcTip', st.tip.r, st.tip.g, st.tip.b, 1);
    ub.updateFloat4('gcSun', st.sunDir.x, st.sunDir.y, st.sunDir.z, 0);
    ub.updateFloat4('gcSunC', st.sunColor.r, st.sunColor.g, st.sunColor.b, 1);
    ub.setTexture('gcMask', o.mask);
    ub.setTexture('gcHeight', o.height);
    ub.setTexture('gcWear', o.wear);
    ub.setTexture('gcAux', o.aux);
  }
  override getCustomCode(shaderType: string): Nullable<{ [p: string]: string }> {
    if (shaderType === 'vertex') {
      return {
        CUSTOM_VERTEX_DEFINITIONS: `
uniform sampler2D gcMask;
uniform sampler2D gcHeight;
uniform sampler2D gcWear;
uniform sampler2D gcAux;
varying float vGcT;
varying float vGcHue;
float gcHash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }`,
        CUSTOM_VERTEX_UPDATE_WORLDPOS: `
{
  vec2 root = finalWorld[3].xz + uvUpdated;
  float h1 = gcHash(root);
  float h2 = gcHash(root + 17.31);
  float h3 = gcHash(root * 1.7 + 3.1);
  vec4 mk = textureLod(gcMask, (root - gcMaskRect.xy) * gcMaskRect.zw, 0.0);
  float dens = dot(mk, gcChan);
#ifdef GCGATE
  vec4 ax = textureLod(gcAux, (root - gcAuxRect.xy) * gcAuxRect.zw, 0.0);
  dens *= smoothstep(0.15, 0.6, dot(ax, gcGate));
#endif
  float keep = step(h1, dens);
  float gnd = textureLod(gcHeight, (root - gcHRect.xy) * gcHRect.zw, 0.0).r;
  float wear = textureLod(gcWear, (root - gcWearRect.xy) * gcWearRect.zw, 0.0).r;
  float d = distance(root, vEyePosition.xz);
  float fade = smoothstep(gcFade.x, gcFade.y, d) * (1.0 - smoothstep(gcFade.z, gcFade.w, d));
  float s = keep * fade * (0.65 + 0.7 * h2) * (0.55 + 0.45 * smoothstep(0.0, 0.5, dens));
  float flat_ = 1.0 - 0.7 * smoothstep(0.15, 0.7, wear);
  float buried = 1.0 - 0.82 * gcP.y;
  float t = 0.0;
#ifdef VERTEXCOLOR
  t = colorUpdated.a;
#endif
  vec3 lp = positionUpdated;
  lp.xz *= s * (1.0 + 0.6 * (1.0 - flat_));
  lp.y *= s * flat_ * buried;
  float a = h3 * 6.2832;
  float ca = cos(a);
  float sa = sin(a);
  vec2 rp = vec2(lp.x * ca - lp.z * sa, lp.x * sa + lp.z * ca);
  // the wind: gusts travel across the field, the tip moves most
  float tm = gcP.x;
  float gust = sin(tm * 1.7 + root.x * 0.21 + root.y * 0.13) * 0.6 + sin(tm * 2.9 + root.x * 0.5 - root.y * 0.37) * 0.4;
  vec2 sw = vec2(0.8, 0.45) * gust * gcP.z * t * t * s;
  worldPos = vec4(root.x + rp.x + sw.x, gnd + lp.y - 0.02, root.y + rp.y + sw.y, 1.0);
  vec3 n = normalUpdated;
  vec2 rn = vec2(n.x * ca - n.z * sa, n.x * sa + n.z * ca);
  vNormalW = normalize(mix(vec3(rn.x, n.y, rn.y), vec3(0.0, 1.0, 0.0), 0.45));
  vGcT = t;
  vGcHue = h2;
}`,
      };
    }
    if (shaderType !== 'fragment') return null;
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: 'varying float vGcT;\nvarying float vGcHue;',
      CUSTOM_FRAGMENT_UPDATE_DIFFUSE: `
{
  float t = clamp(vGcT, 0.0, 1.0);
  baseColor.rgb *= mix(gcTint.rgb, gcTip.rgb, smoothstep(0.55, 1.0, t));
  baseColor.rgb *= 0.86 + 0.28 * vGcHue;
  // the foot of a tuft is in its own shade
  baseColor.rgb *= mix(0.62, 1.0, smoothstep(0.0, 0.6, t));
  // under snow: pale, dry
  baseColor.rgb = mix(baseColor.rgb, vec3(0.55, 0.52, 0.4) * (0.8 + 0.3 * t), gcP.y * 0.5);
}`,
      CUSTOM_FRAGMENT_BEFORE_FOG: `
{
  float back = pow(max(dot(-viewDirectionW, normalize(gcSun.xyz)), 0.0), 3.0);
  color.rgb += back * gcSunC.rgb * baseColor.rgb * 0.6 * clamp(vGcT, 0.0, 1.0) * clamp(gcSun.y * 4.0, 0.0, 1.0);
}`,
    };
  }
}

export interface GroundCover {
  meshes: Mesh[];
  state: CoverState[];
  update(camX: number, camZ: number): void;
  setSnow(k: number): void;
  setSun(dir: Vector3, colour: Color3): void;
  dispose(): void;
}

/** Season tints per kind (base, tip). */
function seasonTint(kind: CoverKindName, month: number): [Color3, Color3] {
  const m = ((Math.round(month) - 1 + 12) % 12) + 1;
  const C = (r: number, g: number, b: number) => new Color3(r, g, b);
  const autumn = m >= 9 && m <= 11;
  const winter = m === 12 || m <= 2;
  const spring = m >= 3 && m <= 5;
  switch (kind) {
    case 'bracken':
      if (autumn) return [C(1.5, 0.95, 0.6), C(1.7, 0.95, 0.55)];
      if (winter) return [C(1.25, 0.8, 0.55), C(1.3, 0.78, 0.5)];
      if (spring) return [C(1.05, 1.15, 0.9), C(1.1, 1.2, 0.85)];
      return [C(1, 1, 1), C(1, 1, 1)];
    case 'heather':
      // the bloom: late summer into September
      if (m === 8 || m === 9) return [C(1, 1, 1), C(1.25, 1.0, 1.25)];
      if (winter || autumn) return [C(0.95, 0.9, 0.8), C(0.95, 0.8, 0.7)];
      return [C(1, 1.05, 0.95), C(0.85, 1.05, 0.7)];
    case 'grass':
    case 'marram':
    case 'reed':
    default:
      if (autumn) return [C(1.05, 0.95, 0.75), C(1.2, 1.0, 0.7)];
      if (winter) return [C(1.0, 0.88, 0.7), C(1.3, 1.1, 0.8)];
      if (spring) return [C(0.98, 1.08, 0.86), C(1.0, 1.1, 0.85)];
      return [C(1, 1, 0.92), C(1.05, 1.0, 0.85)];
  }
}

export function buildGroundCover(scene: Scene, o: GroundCoverOpts): GroundCover {
  const steps = buildGroundCoverSteps(scene, o);
  for (;;) {
    const r = steps.next();
    if (r.done) return r.value;
  }
}

/** buildGroundCover a few rows of a disc at a time (12-02): a town's backdrop round a house (castleBackdrop, through
 *  buildWildSceneSteps) spreads it over frames. buildGroundCover drains it at once: the same cover, only when. */
export function* buildGroundCoverSteps(scene: Scene, o: GroundCoverOpts): Generator<void, GroundCover> {
  const t0 = performance.now();
  const meshes: Mesh[] = [];
  const states: CoverState[] = [];
  const mats: StandardMaterial[] = [];
  const q = o.quality === 'high' ? 1 : o.quality === 'low' ? 0.3 : 0.55;
  let seed = 811;
  for (const k of o.kinds) {
    const chan: [number, number, number, number] = [0, 0, 0, 0];
    chan[k.channel] = 1;
    const gate: [number, number, number, number] | null = k.gate ? [0, 0, 0, 0] : null;
    if (gate && k.gate) gate[k.gate.channel] = 1;
    const st = new CoverState();
    const [tint, tip] = seasonTint(k.name, o.month);
    st.tint = tint;
    st.tip = tip;
    states.push(st);
    // close in: the dense disc; past it a sparse disc of bigger tufts carries
    // the kind on to the fade (the two cross-fade over 5 m). Radii include the
    // half-diagonal of a period, so a snapped disc always covers its ring.
    const nearR = k.name === 'grass' ? 15 : k.name === 'heather' ? 18 : 22;
    // the far disc is what the game's camera mostly sees (it rides 20-40 m off the lord)
    const farR = k.name === 'grass' ? 46 : k.name === 'heather' ? 44 : 60;
    const farK = k.name === 'grass' ? 0.5 : k.name === 'bracken' ? 0.12 : 0.25;
    const pad = PERIOD * 0.75;
    const sway = k.name === 'reed' ? 0.22 : k.name === 'bracken' ? 0.1 : k.name === 'heather' ? 0.03 : 0.1;
    const sets: [number, number, number, boolean, [number, number, number, number]][] = [
      // density, rMin, rMax, big, fade (in-from, in-to, out-from, out-to)
      [k.density * q, 0, nearR + pad, false, [-1, 0, nearR - 5, nearR]],
      [k.density * q * farK, Math.max(0, nearR - 5 - pad), farR + pad, true, [nearR - 6, nearR - 1, farR - 10, farR]],
    ];
    if (o.quality === 'low') sets.pop();
    for (const [dens, r0, r1, big, fade] of sets) {
      const m = yield* buildDisc(scene, `cover:${k.name}:${big ? 'far' : 'near'}`, k.name, dens, r0, r1, big, seed++);
      const mat = new StandardMaterial(`mat:cover:${k.name}:${big ? 'far' : 'near'}`, scene, true);
      mat.diffuseColor = Color3.White();
      mat.specularColor = Color3.Black();
      mat.ambientColor = Color3.White();
      mat.backFaceCulling = false;
      mat.twoSidedLighting = false;
      pinGlslLights(mat, scene); // 8, or 7 on WebGPU's 12-buffer limit (gpuGate)
      new CoverPlugin(mat, o, st, chan, gate, fade, sway);
      m.material = mat;
      m.receiveShadows = true;
      meshes.push(m);
      mats.push(mat);
    }
  }
  let verts = 0;
  for (const m of meshes) verts += m.getTotalVertices();
  console.info(`[cover] ${o.kinds.map((k) => k.name).join(', ')}: ${meshes.length} meshes, ${Math.round(verts / 1000)}k vertices in ${Math.round(performance.now() - t0)} ms`);
  return {
    meshes,
    state: states,
    update(camX: number, camZ: number) {
      const sx = Math.round(camX / PERIOD) * PERIOD;
      const sz = Math.round(camZ / PERIOD) * PERIOD;
      for (const m of meshes) {
        if (m.position.x !== sx || m.position.z !== sz) m.position.set(sx, 0, sz);
      }
    },
    setSnow(k: number) {
      for (const s of states) s.snow = k;
    },
    setSun(dir: Vector3, colour: Color3) {
      for (const s of states) {
        s.sunDir.copyFrom(dir);
        s.sunColor.copyFrom(colour);
      }
    },
    dispose() {
      for (const m of meshes) m.dispose();
      for (const m of mats) m.dispose();
    },
  };
}
