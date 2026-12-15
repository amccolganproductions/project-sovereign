import type { AbstractEngine, AbstractMesh, Material, MaterialDefines, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { Color3, Material as BMaterial, MaterialPluginBase, Mesh, ShaderLanguage, StandardMaterial, VertexData } from '@babylonjs/core';
import { NAT_NOISE_GLSL } from '../../render/natureGlsl';
import { rngOf } from './layout';
import type { WaterSky } from './water';

/**
 * SPRAY — the sea thrown up where it breaks on rock: on a sea stack's
 * seaward face, off the lip of a rock shelf, at a headland's tip. Nowhere
 * else: a calm shore has none at all.
 *
 * It must be RIGHT IN A STILL FRAME, so it is mostly absent. Each emitter
 * bursts only on some waves (a hash per wave cycle), in time with the
 * water's own surge (the white collar round the rocks swells on the same
 * clock, water.ts: sin(t*0.9 - sd*0.35)), and a burst is a few THIN SHEETS of
 * water thrown up the rock — tall, streaked, translucent, gone in two
 * seconds — never puffs of cotton wool sitting on the sea (S1 round 2: a row
 * of white blobs along the cliff foot read as exactly that).
 *
 * ONE DRAW for the whole place: every sheet is a quad whose four corners
 * share its foot; the vertex stage turns it to the camera about the vertical,
 * grows it and collapses it to nothing between bursts, so nothing runs on the
 * CPU per frame. It takes the sky's light, so it is not a glowing ghost after
 * dark. Attributes: position = the foot, uv = the corner (-1..1), colour =
 * (wave offset + 10*round(100*odds), width m, rise m, burst id + sheet 0..1).
 * Four vertex buffers. forceGLSL, like the water: Babylon converts it for WebGPU.
 */

export interface SprayEmitter {
  x: number;
  z: number;
  /** The water surface there. */
  y: number;
  /** How big a body of rock the sea is breaking on (sheet size). */
  r: number;
  /** 0..1: how hard the sea works here (how often and how high it bursts). Default 0.6. */
  weight?: number;
  /** The sea's distance from the shore there (the water's surge clock), metres. */
  sd?: number;
}

class SprayPlugin extends MaterialPluginBase {
  private readonly t0 = performance.now();
  constructor(material: Material, private readonly sky: WaterSky) {
    super(material, 'WildSpray', 260, { WILDSPRAY: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }
  override getClassName(): string {
    return 'WildSprayPlugin';
  }
  override isCompatible(l: ShaderLanguage): boolean {
    return l === ShaderLanguage.GLSL;
  }
  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    defines['WILDSPRAY'] = true;
    // the corner rides the uv; nothing textures this material to make the standard bind it
    (defines as unknown as { _needUVs: boolean })._needUVs = true;
  }
  override getUniforms(_l?: ShaderLanguage) {
    const names = ['spP', 'spSun', 'spSky'];
    const decl = names.map((n) => `uniform vec4 ${n};`).join('\n');
    return { ubo: names.map((name) => ({ name, size: 4, type: 'vec4' })), vertex: decl, fragment: decl };
  }
  override bindForSubMesh(ub: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    const t = ((performance.now() - this.t0) / 1000) % 3600;
    const S = this.sky;
    ub.updateFloat4('spP', t, S.night, 0, 0);
    ub.updateFloat4('spSun', S.sunColor.r, S.sunColor.g, S.sunColor.b, Math.max(0, -S.sunDir.y));
    ub.updateFloat4('spSky', S.horizon.r, S.horizon.g, S.horizon.b, 1);
  }
  override getCustomCode(shaderType: string, _l?: ShaderLanguage): Nullable<{ [p: string]: string }> {
    if (shaderType === 'vertex') {
      return {
        CUSTOM_VERTEX_DEFINITIONS: 'varying vec2 vSpUV;\nvarying float vSpLife;\nvarying float vSpSeed;',
        CUSTOM_VERTEX_UPDATE_WORLDPOS: `
  {
#ifdef VERTEXCOLOR
    vec4 spD = color;
#else
    vec4 spD = vec4(0.0);
#endif
#ifdef UV1
    vec2 corner = uv;
#else
    vec2 corner = vec2(0.0);
#endif
    float offs = mod(spD.x, 10.0);
    float odds = floor(spD.x / 10.0) / 100.0;
    float burst = floor(spD.w) / 1000.0;
    float sheet = fract(spD.w);
    // the water's surge clock (water.ts): a wave every 2pi/0.9 s, arriving with the shore distance
    float tc = (spP.x * 0.9 - offs) / 6.2832;
    float cyc = floor(tc);
    float sec = fract(tc) * 6.9813 - sheet * 0.35;
    float dur = 1.5 + 0.9 * sheet + 0.6 * odds;
    float life = sec / dur;
    // only some waves throw it up (a hash of the wave and the burst)
    float hsh = fract(sin(cyc * 12.9898 + burst * 78.233) * 43758.5453);
    float on = step(hsh, odds) * step(0.0, life) * step(life, 1.0);
    life = clamp(life, 0.0, 1.0);
    // up fast, slowing as it climbs; widening as it spreads
    float up = 1.0 - (1.0 - life) * (1.0 - life) * (1.0 - life);
    float wd = spD.y * (0.45 + 0.7 * life) * on;
    float hgt = (0.6 + spD.z * up) * on;
    vec3 right = normalize(vec3(view[0][0], 0.0, view[2][0]) + vec3(1e-4, 0.0, 0.0));
    float up01 = corner.y * 0.5 + 0.5;
    worldPos.xyz += right * corner.x * wd;
    worldPos.y += up01 * hgt;
    // the top blows off downwind as it falls
    worldPos.xz += vec2(0.5, 0.2) * up01 * life * spD.z * 0.25 * on;
    vSpUV = corner;
    vSpLife = life;
    vSpSeed = sheet + burst;
  }`,
      };
    }
    if (shaderType !== 'fragment') return null;
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: `varying vec2 vSpUV;\nvarying float vSpLife;\nvarying float vSpSeed;\n${NAT_NOISE_GLSL}`,
      CUSTOM_FRAGMENT_BEFORE_FOG: `
{
  float v = vSpUV.y * 0.5 + 0.5;
  float n = natNoise(vec2(vSpUV.x * 2.2 + vSpSeed * 17.0, v * 1.6 - vSpLife * 2.4));
  // a sheet that spreads as it climbs: narrow at the rock, fraying out at the top
  float hw = 0.28 + 0.7 * v;
  float env = 1.0 - smoothstep(hw * 0.45, hw, abs(vSpUV.x) + (n - 0.5) * 0.35);
  // its top ragged and thinning, its foot lost in the foam
  float topK = 1.0 - smoothstep(0.45, 1.0, v + (n - 0.5) * 0.6);
  float footK = smoothstep(0.0, 0.18, v);
  // streaks of thrown water, not a cloud
  float stk = natNoise(vec2(vSpUV.x * 3.2 + vSpSeed * 9.0, v * 0.9 - vSpLife * 0.8));
  float streak = mix(0.6, 1.15, smoothstep(0.25, 0.75, stk));
  // in at once with the wave, thinning away
  float fade = smoothstep(0.0, 0.08, vSpLife) * (1.0 - smoothstep(0.3, 1.0, vSpLife));
  float a = env * topK * footK * streak * fade * 0.26;
  float sunUp = clamp(spSun.w * 3.0, 0.0, 1.0);
  vec3 lit = spSky.rgb * 0.7 + spSun.rgb * (0.3 + 0.35 * sunUp) * (0.65 + 0.35 * v);
  lit *= 1.0 - 0.85 * spP.y;
  color.rgb = lit;
  color.a = clamp(a, 0.0, 0.4);
}`,
    };
  }
}

export interface WildSpray {
  mesh: Mesh;
  dispose(): void;
}

/** One mesh of sheets for every emitter; null when there are none. */
export function buildSpray(scene: Scene, emitters: SprayEmitter[], sky: WaterSky): WildSpray | null {
  if (!emitters.length) return null;
  const pos: number[] = [];
  const nrm: number[] = [];
  const uv: number[] = [];
  const col: number[] = [];
  const idx: number[] = [];
  const r = rngOf(7717);
  let sheets = 0;
  for (const e of emitters) {
    if (sheets >= 400) break;
    const wt = Math.max(0.1, Math.min(1, e.weight ?? 0.6));
    // in time with the water's surge there: its crest (sin = 1) a little after the burst starts
    const offs = ((((e.sd ?? 0) * 0.35 + Math.PI / 2 - 0.5) % (Math.PI * 2)) + Math.PI * 2) % (Math.PI * 2);
    // how often it goes up: about one wave in three on a stack's face, fewer on a shelf
    const odds = Math.round(Math.min(0.99, 0.1 + 0.25 * wt) * 100);
    const burst = Math.floor(r() * 997) + 1;
    const n = 2 + Math.round(wt * 2);
    const spread = Math.min(3.5, 0.6 + e.r * 0.3);
    for (let k = 0; k < n; k++) {
      const x = e.x + (r() - 0.5) * spread * 2;
      const z = e.z + (r() - 0.5) * spread * 2;
      const width = (1.1 + r() * 1.2) * (0.6 + wt * 0.8) * Math.min(1.5, 0.6 + e.r * 0.1);
      // a shelf's slop is low and wide; a stack's face throws it high
      const rise = (2 + r() * 3.5) * (0.25 + wt * wt * 1.1) * Math.min(1.6, 0.6 + e.r * 0.09);
      const sheet = Math.min(0.999, k / n + r() * 0.2);
      const base = pos.length / 3;
      for (const [u, v] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
        pos.push(x, e.y - 0.25, z);
        nrm.push(0, 1, 0);
        uv.push(u, v);
        col.push(offs + odds * 10, width, rise, burst + sheet);
      }
      idx.push(base, base + 1, base + 2, base, base + 2, base + 3);
      sheets++;
    }
  }
  const mesh = new Mesh('wild:spray', scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.uvs = uv;
  vd.colors = col;
  vd.indices = idx;
  vd.applyToMesh(mesh);
  mesh.isPickable = false;
  // the quads are grown in the shader (their stored bounds are their feet): never frustum-cull them
  mesh.alwaysSelectAsActiveMesh = true;
  const m = new StandardMaterial('mat:wild:spray', scene, true);
  m.diffuseColor = Color3.White();
  m.specularColor = Color3.Black();
  m.disableLighting = true;
  m.emissiveColor = Color3.White();
  m.backFaceCulling = false;
  m.transparencyMode = BMaterial.MATERIAL_ALPHABLEND;
  m.disableDepthWrite = true;
  new SprayPlugin(m, sky);
  mesh.material = m;
  // after the water (alpha-blended too): it stands on top of the surf
  mesh.alphaIndex = 10;
  return {
    mesh,
    dispose() {
      mesh.dispose();
      m.dispose();
    },
  };
}
