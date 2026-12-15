import type { AbstractEngine, AbstractMesh, Material, MaterialDefines, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { Color3, MaterialPluginBase, MeshBuilder, ShaderLanguage, StandardMaterial, Vector3 } from '@babylonjs/core';
import type { AtmosState } from '../../render/atmosphere';
import { NAT_NOISE_GLSL } from '../../render/natureGlsl';

/**
 * THE SKY — a dome round the camera with the day's own gradient (the
 * atmosphere's horizon to its zenith), the sun's glow and disc, the moon
 * after dark, stars, and a few high soft clouds.
 *
 * Why a dome and not the clear colour: the clear is a CLEAR op the house
 * grade (ACES, inline in every StandardMaterial) never reaches, so a hillside
 * fogged to the horizon colour came out of the grade a different colour from
 * the raw sky behind it — the seam palette.ts warns of. Drawn through a
 * StandardMaterial, the sky takes the same grade as the land, and the fogged
 * land meets the dome's foot exactly. Its foot IS the horizon (fog = sky).
 */

export class SkyPlugin extends MaterialPluginBase {
  horizon = new Color3(0.69, 0.75, 0.8);
  zenith = new Color3(0.35, 0.53, 0.75);
  sunDir = new Vector3(0, 1, 0); // surface -> sun
  sunColor = new Color3(1, 1, 1);
  night = 0;
  overcast = 0;
  private readonly t0 = performance.now();
  constructor(material: Material) {
    super(material, 'WildSky', 200, { WILDSKY: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }
  override getClassName(): string {
    return 'WildSkyPlugin';
  }
  override isCompatible(l: ShaderLanguage): boolean {
    return l === ShaderLanguage.GLSL;
  }
  override isReadyForSubMesh(): boolean {
    return true;
  }
  override prepareDefinesBeforeAttributes(d: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    d['WILDSKY'] = true;
  }
  override getUniforms() {
    const names = ['skH', 'skZ', 'skSun', 'skSunC', 'skP'];
    return { ubo: names.map((name) => ({ name, size: 4, type: 'vec4' })), vertex: '', fragment: names.map((n) => `uniform vec4 ${n};`).join('\n') };
  }
  override bindForSubMesh(ub: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    ub.updateFloat4('skH', this.horizon.r, this.horizon.g, this.horizon.b, 1);
    ub.updateFloat4('skZ', this.zenith.r, this.zenith.g, this.zenith.b, 1);
    ub.updateFloat4('skSun', this.sunDir.x, this.sunDir.y, this.sunDir.z, 0);
    ub.updateFloat4('skSunC', this.sunColor.r, this.sunColor.g, this.sunColor.b, 1);
    ub.updateFloat4('skP', this.night, this.overcast, ((performance.now() - this.t0) / 1000) % 3600, 0);
  }
  override getCustomCode(shaderType: string): Nullable<{ [p: string]: string }> {
    if (shaderType !== 'fragment') return null;
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: NAT_NOISE_GLSL,
      CUSTOM_FRAGMENT_UPDATE_DIFFUSE: `
{
  vec3 D = normalize(vPositionW - vEyePosition.xyz);
  float y = D.y;
  float up = clamp(y, 0.0, 1.0);
  // the gradient: a broad pale band at the horizon, deepening overhead
  vec3 col = mix(skH.rgb, skZ.rgb, pow(up, 0.42));
  // below the horizon line (seen only past the land's edge): the horizon, a touch darker
  col = mix(col, skH.rgb * 0.94, smoothstep(0.0, -0.08, y));
  vec3 S = normalize(skSun.xyz);
  float cs = dot(D, S);
  float night = skP.x;
  float day = 1.0 - night;
  // the sun: a wide warm glow, a tighter halo, the disc (and at night the moon, smaller and cold)
  float glow = pow(max(cs, 0.0), 6.0) * 0.22 + pow(max(cs, 0.0), 48.0) * 0.35;
  float disc = smoothstep(0.99955, 0.99975, cs);
  vec3 sunC = skSunC.rgb;
  col += sunC * glow * mix(1.0, 0.25, night) * (1.0 - skP.y * 0.7);
  col = mix(col, mix(vec3(1.4, 1.3, 1.1), vec3(0.95, 0.97, 1.0), night), disc * (1.0 - skP.y) * smoothstep(-0.02, 0.02, S.y));
  // high clouds: soft streaks laid on a plane, lit warm toward the sun
  vec2 cp = D.xz / (y + 0.12) * 1.6 + vec2(skP.z * 0.004, 0.0);
  float cl = natFbm(cp * 0.9) * 0.65 + natFbm(cp * vec2(3.0, 1.2) + 4.1) * 0.35;
  float cloud = smoothstep(0.52, 0.8, cl) * smoothstep(0.02, 0.18, y) * (0.55 + 0.45 * skP.y);
  vec3 cloudC = mix(skH.rgb * 1.08 + vec3(0.04), sunC * 0.6 + skH.rgb * 0.6, pow(max(cs, 0.0), 3.0) * 0.6);
  cloudC = mix(cloudC, skZ.rgb * 0.6 + skH.rgb * 0.15, night);
  col = mix(col, cloudC, cloud * 0.55);
  // stars after dark
  vec3 sd = D * 420.0;
  vec3 sc = floor(sd);
  float st = natHash3(sc);
  // a point in its cell, soft-edged: never a square
  vec3 sp = vec3(natHash3(sc + 1.3), natHash3(sc + 2.7), natHash3(sc + 4.1)) * 0.6 + 0.2;
  float sdist = length(fract(sd) - sp);
  float star = step(0.9955, st) * (1.0 - smoothstep(0.04, 0.16, sdist)) * smoothstep(0.04, 0.3, y) * night * (1.0 - cloud) * (1.0 - skP.y);
  col += vec3(0.8, 0.83, 0.9) * star * (0.5 + 0.9 * natHash3(sc + 7.0));
  baseColor.rgb = col;
}`,
    };
  }
}

export interface WildSky {
  mesh: AbstractMesh;
  setSky(s: AtmosState, overcast?: number): void;
  dispose(): void;
}

export function buildSky(scene: Scene): WildSky {
  const dome = MeshBuilder.CreateSphere('wild:sky', { diameter: 2, segments: 24, sideOrientation: 1 }, scene);
  dome.isPickable = false;
  dome.infiniteDistance = true;
  dome.applyFog = false;
  dome.alwaysSelectAsActiveMesh = true;
  const mat = new StandardMaterial('mat:wild:sky', scene, true);
  mat.disableLighting = true;
  mat.diffuseColor = Color3.Black();
  mat.specularColor = Color3.Black();
  mat.emissiveColor = Color3.White();
  mat.ambientColor = Color3.Black();
  mat.backFaceCulling = false;
  mat.fogEnabled = false;
  const plugin = new SkyPlugin(mat);
  dome.material = mat;
  // the dome rides inside the far plane, whatever the camera's
  const obs = scene.onBeforeRenderObservable.add(() => {
    const cam = scene.activeCamera;
    if (!cam) return;
    const r = Math.max(50, cam.maxZ * 0.9);
    if (Math.abs(dome.scaling.x - r) > 1e-3) dome.scaling.setAll(r);
  });
  return {
    mesh: dome,
    setSky(s: AtmosState, overcast = 0) {
      plugin.horizon.copyFrom(s.horizon);
      plugin.zenith.copyFrom(s.zenith);
      plugin.sunDir.copyFrom(s.sunDir).scaleInPlace(-1);
      plugin.sunColor.copyFrom(s.sunColor).scaleInPlace(Math.min(1.2, s.sunIntensity));
      plugin.night = s.night;
      plugin.overcast = overcast;
    },
    dispose() {
      scene.onBeforeRenderObservable.remove(obs);
      dome.dispose();
      mat.dispose();
    },
  };
}
