import type { AbstractEngine, AbstractMesh, Material, MaterialDefines, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { MaterialPluginBase, ShaderLanguage } from '@babylonjs/core';

/**
 * SHRINK WITH DISTANCE — the county's small things (sheep, ricks, reeds,
 * boulders) are thin instances that nothing walks on the CPU: this plugin
 * shrinks each instance toward its own origin as its distance from the eye
 * runs from `near` to `far`, so a flock is gone from the wide shot without
 * a pop and without a per-frame buffer upload. Vertex stage only, in both
 * languages; one uniform (the band) per material.
 */
export class DistanceFadePlugin extends MaterialPluginBase {
  near: number;
  far: number;
  constructor(material: Material, near: number, far: number) {
    super(material, 'CountyFade', 245, { COUNTYFADE: false }, false);
    this.near = near;
    this.far = far;
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }
  override getClassName(): string {
    return 'CountyFadePlugin';
  }
  override isCompatible(_l: ShaderLanguage): boolean {
    return true;
  }
  override isReadyForSubMesh(_d: MaterialDefines, _s: Scene, _e: AbstractEngine): boolean {
    return true;
  }
  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    defines['COUNTYFADE'] = true;
  }
  override getUniforms(_l?: ShaderLanguage) {
    return {
      ubo: [{ name: 'nFade', size: 4, type: 'vec4' }],
      vertex: 'uniform vec4 nFade;',
      fragment: '',
    };
  }
  override bindForSubMesh(ub: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    ub.updateFloat4('nFade', this.near, this.far, 0, 0);
  }
  override getCustomCode(shaderType: string, shaderLanguage?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'vertex') return null;
    if (shaderLanguage === ShaderLanguage.WGSL) {
      return {
        CUSTOM_VERTEX_UPDATE_WORLDPOS: `
  {
    let fO: vec3f = finalWorld[3].xyz;
    let fK: f32 = 1.0 - smoothstep(uniforms.nFade.x, uniforms.nFade.y, length(fO - scene.vEyePosition.xyz));
    worldPos = vec4f(fO + (worldPos.xyz - fO) * fK, worldPos.w);
  }`,
      };
    }
    return {
      CUSTOM_VERTEX_UPDATE_WORLDPOS: `
  {
    vec3 fO = finalWorld[3].xyz;
    float fK = 1.0 - smoothstep(nFade.x, nFade.y, length(fO - vEyePosition.xyz));
    worldPos.xyz = fO + (worldPos.xyz - fO) * fK;
  }`,
    };
  }
}
