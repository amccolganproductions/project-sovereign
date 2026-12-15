import type { AbstractEngine, AbstractMesh, Material, MaterialDefines, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { Color3, Material as BMaterial, MaterialPluginBase, Mesh, ShaderLanguage, StandardMaterial, VertexData } from '@babylonjs/core';
import { NAT_NOISE_GLSL } from '../../render/natureGlsl';
import { rngOf } from './layout';
import type { WaterSky } from './water';

/**
 * PLUMES (S3b) — the thin things that rise off a working place and never
 * stand still: the SMOKE seeping from a charcoal clamp's vents (and a
 * campfire's), and the white SPLASH where a mill wheel's paddles meet the
 * race.
 *
 * The spray's rules (wild/spray.ts, S1 round 2): it must be right in a still
 * frame, so it is THIN — a few narrow, streaked, translucent sheets per vent,
 * each born at the vent, climbing, widening and leaning off downwind, gone
 * long before it is a cloud. Never cotton wool. Smoke is blue-grey and lit by
 * the sky; splash is short, fast and white.
 *
 * ONE DRAW for the place: every sheet is a quad whose four corners share its
 * foot; the vertex stage turns it to the camera about the vertical and runs
 * its life on the GPU clock, so nothing runs on the CPU per frame.
 * Attributes: position = the foot, uv = the corner (-1..1), colour =
 * (phase 0..1, width m, rise m, kind + seed/1000: kind 0 smoke, 1 splash,
 * 2 a campfire's wisp). Four vertex buffers. forceGLSL, like the spray:
 * Babylon converts it for WebGPU.
 */

export interface PlumeVent {
  x: number;
  y: number;
  z: number;
  kind: 'smoke' | 'splash' | 'fire';
  /** 0.3..1.5: how much comes off it (sheet size). */
  k?: number;
}

class PlumePlugin extends MaterialPluginBase {
  private readonly t0 = performance.now();
  constructor(
    material: Material,
    private readonly sky: WaterSky,
    private readonly wind: [number, number],
  ) {
    super(material, 'WildPlume', 261, { WILDPLUME: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }
  override getClassName(): string {
    return 'WildPlumePlugin';
  }
  override isCompatible(l: ShaderLanguage): boolean {
    return l === ShaderLanguage.GLSL;
  }
  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    defines['WILDPLUME'] = true;
    (defines as unknown as { _needUVs: boolean })._needUVs = true;
  }
  override getUniforms(_l?: ShaderLanguage) {
    const names = ['plP', 'plSun', 'plSky'];
    const decl = names.map((n) => `uniform vec4 ${n};`).join('\n');
    return { ubo: names.map((name) => ({ name, size: 4, type: 'vec4' })), vertex: decl, fragment: decl };
  }
  override bindForSubMesh(ub: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    const t = ((performance.now() - this.t0) / 1000) % 3600;
    const S = this.sky;
    ub.updateFloat4('plP', t, S.night, this.wind[0], this.wind[1]);
    ub.updateFloat4('plSun', S.sunColor.r, S.sunColor.g, S.sunColor.b, Math.max(0, -S.sunDir.y));
    ub.updateFloat4('plSky', S.horizon.r, S.horizon.g, S.horizon.b, 1);
  }
  override getCustomCode(shaderType: string, _l?: ShaderLanguage): Nullable<{ [p: string]: string }> {
    if (shaderType === 'vertex') {
      return {
        CUSTOM_VERTEX_DEFINITIONS: 'varying vec2 vPlUV;\nvarying float vPlLife;\nvarying float vPlSeed;\nvarying float vPlKind;',
        CUSTOM_VERTEX_UPDATE_WORLDPOS: `
  {
#ifdef VERTEXCOLOR
    vec4 plD = color;
#else
    vec4 plD = vec4(0.0);
#endif
#ifdef UV1
    vec2 corner = uv;
#else
    vec2 corner = vec2(0.0);
#endif
    float kind = floor(plD.w + 0.001);
    float seed = fract(plD.w);
    // smoke climbs slowly (8-11 s a sheet), a campfire's wisp a little faster, splash is gone in a second
    float period = kind < 0.5 ? 8.0 + 3.0 * seed : (kind < 1.5 ? 0.8 + 0.5 * seed : 5.5 + 2.0 * seed);
    float life = fract(plP.x / period + plD.x);
    float up01 = corner.y * 0.5 + 0.5;
    vec3 right = normalize(vec3(view[0][0], 0.0, view[2][0]) + vec3(1e-4, 0.0, 0.0));
    float wd;
    float hgt;
    vec2 drift;
    if (kind > 0.5 && kind < 1.5) {
      // splash: thrown up off the paddles and falling back, spreading
      float arc = 4.0 * life * (1.0 - life);
      wd = plD.y * (0.5 + 0.7 * life);
      hgt = plD.z * (0.35 + 0.65 * arc);
      drift = plP.zw * 0.0;
      worldPos.y += up01 * hgt;
    } else {
      // smoke: up from the vent, widening, the top leaning off downwind and away
      float rise = plD.z * (1.0 - (1.0 - life) * (1.0 - life));
      wd = plD.y * (0.35 + 1.6 * life);
      // tall, so each sheet overlaps the next: one unbroken thread from the vent, never a string of flecks
      hgt = wd * 3.2 + plD.z * 0.18;
      drift = plP.zw * (life * life * plD.z * 0.9 + up01 * hgt * 0.35);
      worldPos.y += rise + up01 * hgt;
      // a slow sway, so a column never reads as a pasted card
      drift += vec2(sin(plP.x * 0.37 + seed * 31.0), cos(plP.x * 0.29 + seed * 17.0)) * life * 0.6;
    }
    worldPos.xyz += right * corner.x * wd;
    worldPos.xz += drift;
    vPlUV = corner;
    vPlLife = life;
    vPlSeed = seed;
    vPlKind = kind;
  }`,
      };
    }
    if (shaderType !== 'fragment') return null;
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: `varying vec2 vPlUV;\nvarying float vPlLife;\nvarying float vPlSeed;\nvarying float vPlKind;\n${NAT_NOISE_GLSL}`,
      CUSTOM_FRAGMENT_BEFORE_FOG: `
{
  float v = vPlUV.y * 0.5 + 0.5;
  float n = natNoise(vec2(vPlUV.x * 2.0 + vPlSeed * 23.0, v * 1.5 - vPlLife * 1.8));
  float n2 = natNoise(vec2(vPlUV.x * 4.1 + vPlSeed * 7.0, v * 2.7 - vPlLife * 3.1));
  // a narrow core, frayed at its edges: a wisp, not a ball
  float hw = 0.32 + 0.45 * v;
  float env = 1.0 - smoothstep(hw * 0.25, hw, abs(vPlUV.x) + (n - 0.5) * 0.5);
  float vert = smoothstep(0.0, 0.22, v) * (1.0 - smoothstep(0.55, 1.0, v + (n2 - 0.5) * 0.4));
  float streak = mix(0.45, 1.1, smoothstep(0.3, 0.8, n2));
  float fade;
  float aMax;
  vec3 tint;
  if (vPlKind > 0.5 && vPlKind < 1.5) {
    fade = smoothstep(0.0, 0.1, vPlLife) * (1.0 - smoothstep(0.45, 1.0, vPlLife));
    aMax = 0.3;
    tint = vec3(0.95, 0.97, 0.98);
  } else {
    fade = smoothstep(0.0, 0.15, vPlLife) * (1.0 - smoothstep(0.35, 1.0, vPlLife));
    aMax = vPlKind > 1.5 ? 0.17 : 0.2;
    // wood smoke: blue-grey, browner at the vent
    tint = mix(vec3(0.62, 0.6, 0.57), vec3(0.72, 0.75, 0.79), clamp(vPlLife * 1.6, 0.0, 1.0));
  }
  float a = env * vert * streak * fade * aMax;
  float sunUp = clamp(plSun.w * 3.0, 0.0, 1.0);
  vec3 lit = tint * (plSky.rgb * 0.65 + plSun.rgb * (0.25 + 0.4 * sunUp));
  lit *= 1.0 - 0.85 * plP.y;
  color.rgb = lit;
  color.a = clamp(a, 0.0, 0.4);
}`,
    };
  }
}

export interface WildPlumes {
  mesh: Mesh;
  dispose(): void;
}

/** One mesh of sheets for every vent; null when there are none. `wind`: the unit way the smoke drifts. */
export function buildPlumes(scene: Scene, vents: PlumeVent[], sky: WaterSky, wind: [number, number] = [0.8, 0.35]): WildPlumes | null {
  if (!vents.length) return null;
  const pos: number[] = [];
  const nrm: number[] = [];
  const uv: number[] = [];
  const col: number[] = [];
  const idx: number[] = [];
  const r = rngOf(6151);
  const wl = Math.hypot(wind[0], wind[1]) || 1;
  for (const v of vents.slice(0, 120)) {
    const k = Math.max(0.3, Math.min(1.5, v.k ?? 1));
    const kind = v.kind === 'smoke' ? 0 : v.kind === 'splash' ? 1 : 2;
    // a few sheets a vent, their lives staggered so the wisp never breaks
    const n = kind === 1 ? 4 : 8;
    for (let s = 0; s < n; s++) {
      const phase = (s + r() * 0.6) / n;
      const width = kind === 1 ? (0.45 + r() * 0.35) * k : kind === 0 ? (0.28 + r() * 0.14) * k : (0.3 + r() * 0.12) * k;
      const rise = kind === 1 ? (0.5 + r() * 0.5) * k : kind === 0 ? (4.5 + r() * 3.5) * k : (5 + r() * 2.5) * k;
      const seed = Math.min(0.999, r());
      const base = pos.length / 3;
      const jx = kind === 1 ? (r() - 0.5) * 0.5 : 0;
      const jz = kind === 1 ? (r() - 0.5) * 0.5 : 0;
      for (const [u, w] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
        pos.push(v.x + jx, v.y, v.z + jz);
        nrm.push(0, 1, 0);
        uv.push(u, w);
        col.push(phase, width, rise, kind + seed);
      }
      idx.push(base, base + 1, base + 2, base, base + 2, base + 3);
    }
  }
  const mesh = new Mesh('wild:plumes', scene);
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
  const m = new StandardMaterial('mat:wild:plume', scene, true);
  m.diffuseColor = Color3.White();
  m.specularColor = Color3.Black();
  m.disableLighting = true;
  m.emissiveColor = Color3.White();
  m.backFaceCulling = false;
  m.transparencyMode = BMaterial.MATERIAL_ALPHABLEND;
  m.disableDepthWrite = true;
  new PlumePlugin(m, sky, [wind[0] / wl, wind[1] / wl]);
  mesh.material = m;
  mesh.alphaIndex = 11;
  return {
    mesh,
    dispose() {
      mesh.dispose();
      m.dispose();
    },
  };
}
