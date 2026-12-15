import type { AbstractEngine, AbstractMesh, BaseTexture, Material, MaterialDefines, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { MaterialPluginBase, ShaderLanguage } from '@babylonjs/core';
import { settings } from '../core/settings';
import type { WeatherField } from './cloudShadow';

/**
 * LYING SNOW ON THE MAP TREES (W4) — the world map's woods (atlas/forests.ts)
 * and the county map's (county/countyWoods.ts).
 *
 * The trees stand on a map whose ground is white under lying snow, so they
 * take the same snow: the WEATHER FIELD's LYING channel (cloudShadow.ts, the
 * one field the terrains read) is sampled at the tree's own place, so a wood
 * on the snowy side of a county border is white and its neighbour across the
 * valley is not, feathering where the ground does.
 *
 *  - CONIFERS keep their needles: the upward faces of the tiers whiten, the
 *    green stays beneath.
 *  - BROADLEAF crowns and bushes go BARE under it: they drop their green and
 *    read as winter wood, and only a light frost lies on the top (the lesson
 *    at render/grounds.ts ~1959, playtest 2026-09-17: summer-green crowns
 *    under a white cap read as a mistake).
 *
 * Fragment-only, no texture of its own and no vertex buffer (WebGPU allows
 * eight and a thin-instanced source already binds seven). Priority 410, after
 * the trees' own tint / sway plugins (240). Weather off: nothing.
 */

/** The sampler / uniform names (distinct from cloudShadow's). */
const SAMPLER = 'lyField';

export class LyingTreePlugin extends MaterialPluginBase {
  constructor(
    material: Material,
    private readonly field: WeatherField,
    /** True for broadleaf and bushes: they go bare under snow. */
    private readonly bare: boolean,
  ) {
    super(material, 'LyingTree', 410, { LYINGTREE: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }

  override getClassName(): string {
    return 'LyingTreePlugin';
  }

  override isCompatible(_l: ShaderLanguage): boolean {
    return true;
  }

  override isReadyForSubMesh(_d: MaterialDefines, _s: Scene, _e: AbstractEngine): boolean {
    return this.field.texture.isReady();
  }

  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    defines['LYINGTREE'] = true;
  }

  override getSamplers(samplers: string[]): void {
    samplers.push(SAMPLER);
  }

  override getActiveTextures(activeTextures: BaseTexture[]): void {
    activeTextures.push(this.field.texture);
  }

  override hasTexture(texture: BaseTexture): boolean {
    return texture === this.field.texture;
  }

  override getUniforms(_l?: ShaderLanguage) {
    return {
      ubo: [
        { name: 'lyP', size: 4, type: 'vec4' },
        { name: 'lyC', size: 4, type: 'vec4' },
      ],
      vertex: '',
      fragment: 'uniform vec4 lyP;\nuniform vec4 lyC;\n',
    };
  }

  override bindForSubMesh(ub: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    const r = this.field.rect;
    ub.updateFloat4('lyP', settings.current.weather ? 1 : 0, this.bare ? 1 : 0, 0, 0);
    ub.updateFloat4('lyC', r[0], r[1], r[2], r[3]);
    ub.setTexture(SAMPLER, this.field.texture);
  }

  override getCustomCode(shaderType: string, shaderLanguage?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'fragment') return null;
    if (shaderLanguage === ShaderLanguage.WGSL) {
      return {
        CUSTOM_FRAGMENT_DEFINITIONS: `var ${SAMPLER}Sampler: sampler;\nvar ${SAMPLER}: texture_2d<f32>;\n`,
        CUSTOM_FRAGMENT_BEFORE_LIGHTS: `
{
  let lF: vec4f = textureSample(${SAMPLER}, ${SAMPLER}Sampler, (fragmentInputs.vPositionW.xz - uniforms.lyC.xy) * uniforms.lyC.zw);
  let lL: f32 = smoothstep(0.04, 0.7, lF.b) * uniforms.lyP.x;
  if (lL > 0.003) {
    let lBare: f32 = uniforms.lyP.y * smoothstep(0.05, 0.4, lL);
    let lLuma: f32 = dot(baseColor.rgb, vec3f(0.3, 0.59, 0.11));
    baseColor = vec4f(mix(baseColor.rgb, vec3f(0.3, 0.24, 0.17) * (0.7 + lLuma * 1.6), lBare), baseColor.a);
    let lUp: f32 = smoothstep(mix(0.75, 0.2, lL), mix(0.95, 0.5, lL), normalW.y);
    let lAmt: f32 = lUp * clamp(lL * 1.8, 0.0, 1.0) * mix(0.9, 0.55, uniforms.lyP.y);
    baseColor = vec4f(mix(baseColor.rgb, vec3f(0.86, 0.88, 0.9), lAmt), baseColor.a);
  }
}`,
      };
    }
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: `uniform sampler2D ${SAMPLER};\n`,
      CUSTOM_FRAGMENT_BEFORE_LIGHTS: `
{
  vec4 lF = texture2D(${SAMPLER}, (vPositionW.xz - lyC.xy) * lyC.zw);
  float lL = smoothstep(0.04, 0.7, lF.b) * lyP.x;
  if (lL > 0.003) {
    float lBare = lyP.y * smoothstep(0.05, 0.4, lL);
    float lLuma = dot(baseColor.rgb, vec3(0.3, 0.59, 0.11));
    baseColor.rgb = mix(baseColor.rgb, vec3(0.3, 0.24, 0.17) * (0.7 + lLuma * 1.6), lBare);
    float lUp = smoothstep(mix(0.75, 0.2, lL), mix(0.95, 0.5, lL), normalW.y);
    float lAmt = lUp * clamp(lL * 1.8, 0.0, 1.0) * mix(0.9, 0.55, lyP.y);
    baseColor.rgb = mix(baseColor.rgb, vec3(0.86, 0.88, 0.9), lAmt);
  }
}`,
    };
  }
}

/** Dress a map-tree material with the field's lying snow (idempotent). */
export function addLyingTrees(material: Material, field: WeatherField, bare: boolean): LyingTreePlugin {
  const had = material.pluginManager?.getPlugin('LyingTree') as LyingTreePlugin | null | undefined;
  return had ?? new LyingTreePlugin(material, field, bare);
}
