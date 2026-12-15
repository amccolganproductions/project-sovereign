import type { AbstractEngine, AbstractMesh, Material, MaterialDefines, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { Color3, MaterialPluginBase, ShaderLanguage } from '@babylonjs/core';
import { settings } from '../core/settings';
import { SKY_CHANGE_EVENT } from '../core/weatherStore';
import { snowCover } from './weather';

/**
 * SNOW THAT LIES ON TOP OF THINGS — a material plugin for ANY StandardMaterial
 * (the ground, rocks, tree crowns and branches, the settlement kit's walls
 * and roofs): lying snow, decided per pixel from the world normal and the
 * world position, so it needs no texture, no mask and no vertex buffer (C8 —
 * a thin-instanced source already binds seven of WebGPU's eight).
 *
 *   - It lies where a surface faces UP. How far round the shoulder it reaches
 *     grows with the cover: a light dusting whitens only what is near level
 *     (a roof ridge, the tops of crowns), a deep fall takes a 45-degree roof
 *     and the windward lumps of a spruce, and nothing ever takes a wall.
 *   - Drifts and thin patches come from world-space value noise at two
 *     scales, so a slope is never one flat sheet and a wood is not frosted
 *     like a cake.
 *   - Snow is ~0.9 albedo, cool in shade (the sky fill takes care of the
 *     blue) — it is NOT white 1.0, which ACES would clip to paper.
 *
 * Injected at BEFORE_LIGHTS so it sees the normal after every bump plugin
 * (the ground's relief, the kit's courses) and lands under the lighting and
 * the shadows like any albedo. Priority 400: after the arch surface (210),
 * the settlement ground (220) and the county trees (240).
 *
 * A material that wants a say (a road shows its ruts through the snow, a
 * hollow fills deeper) sets the define SNOWMASK and declares
 * `float snowMaskVar` (GLSL) / `var snowMaskVar: f32` (WGSL) in its own
 * fragment code before this runs; it multiplies the cover.
 *
 * One `SnowState` per scene drives every plugin: `state.cover` 0..1.
 */

export class SnowState {
  /** 0 = none, 1 = deep winter. */
  cover = 0;
  /** Snow's albedo, gamma space. */
  colour = new Color3(0.86, 0.88, 0.9);
  /**
   * THE SNOW LINE (Open Country's high ground, S2): world y above which snow
   * lies ALL YEAR whatever `cover` says, or null for none. Soft over `band`
   * metres, broken by the drift noise, lower by up to `shade` metres on the
   * faces turned from the sun (+z), and lower again where a material says so
   * (define SNOWLINEVAR + `float snowLineVar`, metres: a gully holds it).
   */
  line: number | null = null;
  band = 6;
  shade = 7;
}

export interface SnowOpts {
  /** How readily this surface holds snow (needles hold it, a wall does not): 0..2, default 1. */
  hold?: number;
  /** World metres per drift (the large noise). Default 9. */
  drift?: number;
  /** Lift the normal test by this much (a crown's faceted lumps catch snow on their shoulders). */
  bias?: number;
}

export class SnowPlugin extends MaterialPluginBase {
  private readonly state: SnowState;
  private readonly opts: Required<SnowOpts>;

  constructor(material: Material, state: SnowState, opts: SnowOpts = {}) {
    super(material, 'SnowCover', 400, { SNOWCOVER: false }, false);
    this.state = state;
    this.opts = { hold: opts.hold ?? 1, drift: opts.drift ?? 9, bias: opts.bias ?? 0 };
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }

  override getClassName(): string {
    return 'SnowPlugin';
  }

  override isCompatible(_l: ShaderLanguage): boolean {
    return true;
  }

  override isReadyForSubMesh(_d: MaterialDefines, _s: Scene, _e: AbstractEngine): boolean {
    return true;
  }

  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    defines['SNOWCOVER'] = true;
  }

  override getUniforms(_l?: ShaderLanguage) {
    return {
      ubo: [
        { name: 'snowP', size: 4, type: 'vec4' },
        { name: 'snowC', size: 4, type: 'vec4' },
        { name: 'snowL', size: 4, type: 'vec4' },
      ],
      vertex: '',
      fragment: 'uniform vec4 snowP;\nuniform vec4 snowC;\nuniform vec4 snowL;\n',
    };
  }

  override bindForSubMesh(ub: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    const c = Math.max(0, Math.min(1, this.state.cover));
    ub.updateFloat4('snowP', c, this.opts.hold, 1 / this.opts.drift, this.opts.bias);
    const k = this.state.colour;
    ub.updateFloat4('snowC', k.r, k.g, k.b, 1);
    const ln = this.state.line;
    ub.updateFloat4('snowL', ln ?? 0, Math.max(0.5, this.state.band), ln === null ? 0 : 1, this.state.shade);
  }

  override getCustomCode(shaderType: string, shaderLanguage?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'fragment') return null;
    if (shaderLanguage === ShaderLanguage.WGSL) {
      return {
        CUSTOM_FRAGMENT_DEFINITIONS: `
fn snowHash(p: vec2f) -> f32 {
  var p3: vec3f = fract(vec3f(p.x, p.y, p.x) * 0.1031);
  p3 = p3 + vec3f(dot(p3, p3.yzx + vec3f(33.33)));
  return fract((p3.x + p3.y) * p3.z);
}
fn snowNoise(p: vec2f) -> f32 {
  let i: vec2f = floor(p);
  let f: vec2f = fract(p);
  let u: vec2f = f * f * (vec2f(3.0) - 2.0 * f);
  return mix(mix(snowHash(i), snowHash(i + vec2f(1.0, 0.0)), u.x), mix(snowHash(i + vec2f(0.0, 1.0)), snowHash(i + vec2f(1.0, 1.0)), u.x), u.y);
}`,
        CUSTOM_FRAGMENT_BEFORE_LIGHTS: `
{
  let sP: vec4f = uniforms.snowP;
  let sL: vec4f = uniforms.snowL;
  if (sP.x > 0.001 || sL.z > 0.5) {
    let sW: vec3f = fragmentInputs.vPositionW;
    let sN1: f32 = snowNoise(sW.xz * sP.z + vec2f(sW.y * 0.05, 0.0));
    let sN2: f32 = snowNoise(sW.xz * sP.z * 5.3 + vec2f(17.1, 3.7));
    let sN3: f32 = snowNoise(sW.xz * 2.7 + vec2f(sW.y * 1.3, 5.1));
    var sLineK: f32 = 0.0;
    if (sL.z > 0.5) {
      var sDrop: f32 = sL.w * clamp(normalW.z, 0.0, 1.0) + (sN1 - 0.5) * sL.y * 1.6 + (sN2 - 0.5) * sL.y * 0.6;
#ifdef SNOWLINEVAR
      sDrop = sDrop + snowLineVar;
#endif
      sLineK = smoothstep(sL.x - sL.y, sL.x + sL.y, sW.y + sDrop);
    }
    let sCov: f32 = clamp(max(sP.x, sLineK) * sP.y, 0.0, 1.5);
    let sLo: f32 = mix(0.92, 0.18, clamp(sCov, 0.0, 1.0));
    let sUp: f32 = normalW.y + sP.w + (sN1 - 0.5) * 0.35 + (sN2 - 0.5) * 0.18;
    var sAmt: f32 = smoothstep(sLo, sLo + 0.22, sUp);
    sAmt = sAmt * clamp(sCov * 1.7 - (1.0 - sN1) * 0.45 * (1.0 - clamp(sCov, 0.0, 1.0)), 0.0, 1.0);
    sAmt = max(sAmt, smoothstep(sLo, sLo + 0.22, sUp) * smoothstep(0.35, 0.8, sLineK));
#ifdef SNOWMASK
    sAmt = sAmt * snowMaskVar;
#endif
    let sCol: vec3f = uniforms.snowC.rgb * (0.94 + 0.06 * sN3);
    baseColor = vec4f(mix(baseColor.rgb, sCol, clamp(sAmt, 0.0, 1.0)), baseColor.a);
  }
}`,
      };
    }
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: `
float snowHash(vec2 p) {
  vec3 p3 = fract(vec3(p.x, p.y, p.x) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}
float snowNoise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(snowHash(i), snowHash(i + vec2(1.0, 0.0)), u.x), mix(snowHash(i + vec2(0.0, 1.0)), snowHash(i + vec2(1.0, 1.0)), u.x), u.y);
}`,
      CUSTOM_FRAGMENT_BEFORE_LIGHTS: `
{
  vec4 sP = snowP;
  vec4 sL = snowL;
  if (sP.x > 0.001 || sL.z > 0.5) {
    vec3 sW = vPositionW;
    float sN1 = snowNoise(sW.xz * sP.z + vec2(sW.y * 0.05, 0.0));
    float sN2 = snowNoise(sW.xz * sP.z * 5.3 + vec2(17.1, 3.7));
    float sN3 = snowNoise(sW.xz * 2.7 + vec2(sW.y * 1.3, 5.1));
    float sLineK = 0.0;
    if (sL.z > 0.5) {
      float sDrop = sL.w * clamp(normalW.z, 0.0, 1.0) + (sN1 - 0.5) * sL.y * 1.6 + (sN2 - 0.5) * sL.y * 0.6;
#ifdef SNOWLINEVAR
      sDrop += snowLineVar;
#endif
      sLineK = smoothstep(sL.x - sL.y, sL.x + sL.y, sW.y + sDrop);
    }
    float sCov = clamp(max(sP.x, sLineK) * sP.y, 0.0, 1.5);
    float sLo = mix(0.92, 0.18, clamp(sCov, 0.0, 1.0));
    float sUp = normalW.y + sP.w + (sN1 - 0.5) * 0.35 + (sN2 - 0.5) * 0.18;
    float sAmt = smoothstep(sLo, sLo + 0.22, sUp);
    sAmt *= clamp(sCov * 1.7 - (1.0 - sN1) * 0.45 * (1.0 - clamp(sCov, 0.0, 1.0)), 0.0, 1.0);
    // above the line the field is whole: the thin-patch break-up is a light fall's, not a snowfield's
    sAmt = max(sAmt, smoothstep(sLo, sLo + 0.22, sUp) * smoothstep(0.35, 0.8, sLineK));
#ifdef SNOWMASK
    sAmt *= snowMaskVar;
#endif
    vec3 sCol = snowC.rgb * (0.94 + 0.06 * sN3);
    baseColor.rgb = mix(baseColor.rgb, sCol, clamp(sAmt, 0.0, 1.0));
  }
}`,
    };
  }
}

/** Dress a material with snow (idempotent per material). */
export function addSnow(material: Material, state: SnowState, opts?: SnowOpts): SnowPlugin {
  const had = material.pluginManager?.getPlugin('SnowCover') as SnowPlugin | null | undefined;
  if (had) return had;
  return new SnowPlugin(material, state, opts);
}


// ---------------------------------------------------------------------------
// The scene's lying snow, for the tiers whose materials are shared
// ---------------------------------------------------------------------------

const sceneStates = new WeakMap<Scene, SnowState>();

/**
 * The ONE lying-snow state of a scene (W4): the settlement tier's ground,
 * its kit walls / roofs / detail and its trees, and the castle backdrop's,
 * all read this, so a town and its castle can never disagree. Fed from the
 * client's weather store by `driveSceneSnow`, or set by the tier that knows.
 */
export function sceneSnow(scene: Scene): SnowState {
  let st = sceneStates.get(scene);
  if (!st) {
    st = new SnowState();
    sceneStates.set(scene, st);
    scene.onDisposeObservable.addOnce(() => sceneStates.delete(scene));
  }
  return st;
}

/**
 * Keep `sceneSnow(scene).cover` equal to the county's lying depth, off the
 * weather store (the user's one rule: server decides, every tier draws it
 * alike), re-read whenever the sky, the settings or the world clock change.
 * Weather off in settings: none. Returns the setter for the county (a tier
 * learns it from its payload after the scene exists).
 */
export function driveSceneSnow(scene: Scene): (county: string | null | undefined) => void {
  let county: string | null | undefined = null;
  const apply = () => {
    sceneSnow(scene).cover = settings.current.weather ? snowCover(county) : 0;
  };
  window.addEventListener(SKY_CHANGE_EVENT, apply);
  window.addEventListener('sovereign:settings', apply);
  window.addEventListener('sovereign:time', apply);
  scene.onDisposeObservable.addOnce(() => {
    window.removeEventListener(SKY_CHANGE_EVENT, apply);
    window.removeEventListener('sovereign:settings', apply);
    window.removeEventListener('sovereign:time', apply);
  });
  apply();
  return (c) => {
    county = c;
    apply();
  };
}

/**
 * BROADLEAF GOES BARE UNDER LYING SNOW — a plugin for the foliage material
 * (crowns, bushes). Lying snow browns the green toward winter wood BEFORE the
 * snow plugin whitens the upward faces (priority 390 < 400), the lesson at
 * render/grounds.ts ~1959 (playtest 2026-09-17: summer-green canopies under a
 * white cap read as a mistake). A dusting (under ~0.05) changes nothing.
 */
export class FoliageWinterPlugin extends MaterialPluginBase {
  constructor(material: Material, private readonly state: SnowState) {
    super(material, 'FoliageWinter', 390, { FOLIAGEWINTER: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }

  override getClassName(): string {
    return 'FoliageWinterPlugin';
  }

  override isCompatible(_l: ShaderLanguage): boolean {
    return true;
  }

  override isReadyForSubMesh(_d: MaterialDefines, _s: Scene, _e: AbstractEngine): boolean {
    return true;
  }

  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    defines['FOLIAGEWINTER'] = true;
  }

  override getUniforms(_l?: ShaderLanguage) {
    return {
      ubo: [{ name: 'fwP', size: 4, type: 'vec4' }],
      vertex: '',
      fragment: 'uniform vec4 fwP;\n',
    };
  }

  override bindForSubMesh(ub: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    ub.updateFloat4('fwP', Math.max(0, Math.min(1, this.state.cover)), 0, 0, 0);
  }

  override getCustomCode(shaderType: string, shaderLanguage?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'fragment') return null;
    if (shaderLanguage === ShaderLanguage.WGSL) {
      return {
        CUSTOM_FRAGMENT_BEFORE_LIGHTS: `
{
  let fwB: f32 = smoothstep(0.05, 0.4, uniforms.fwP.x);
  if (fwB > 0.001) {
    let fwL: f32 = dot(baseColor.rgb, vec3f(0.3, 0.59, 0.11));
    baseColor = vec4f(mix(baseColor.rgb, vec3f(0.3, 0.24, 0.17) * (0.7 + fwL * 1.6), fwB), baseColor.a);
  }
}`,
      };
    }
    return {
      CUSTOM_FRAGMENT_BEFORE_LIGHTS: `
{
  float fwB = smoothstep(0.05, 0.4, fwP.x);
  if (fwB > 0.001) {
    float fwL = dot(baseColor.rgb, vec3(0.3, 0.59, 0.11));
    baseColor.rgb = mix(baseColor.rgb, vec3(0.3, 0.24, 0.17) * (0.7 + fwL * 1.6), fwB);
  }
}`,
    };
  }
}

/** Dress a foliage material (idempotent per material). */
export function addFoliageWinter(material: Material, state: SnowState): FoliageWinterPlugin {
  const had = material.pluginManager?.getPlugin('FoliageWinter') as FoliageWinterPlugin | null | undefined;
  return had ?? new FoliageWinterPlugin(material, state);
}
