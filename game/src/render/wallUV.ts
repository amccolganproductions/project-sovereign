import type { Material, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { MaterialDefines, MaterialPluginBase, ShaderLanguage } from '@babylonjs/core';
import type { AbstractEngine } from '@babylonjs/core';

/**
 * WORLD-SPACE WALL TEXTURING.
 *
 * A wall is many thin-instanced boxes: chunks of ~2.5 m, the piece over
 * every door and window, the sill under a window, corner fills. Each box
 * carries the same 0..1 unwrap scaled to nominal metres (see `wallSource`),
 * so each piece starts the texture over at its own left edge and the
 * masonry courses jump at every seam — the piece over a window tiles
 * differently from the wall beside it. Reported straight off the facade:
 * "might make it look a bit more consistent with the textures".
 *
 * The fix is not to cut holes in one mesh but to stop the texture caring
 * where the pieces are. This plugin replaces the diffuse and ambient UV
 * with a coordinate taken from WORLD space: along the wall's own axis
 * (the instance matrix's first column, which is the box's length) and up
 * in world Y. Two pieces of one wall then read as one surface whatever
 * they were split into, and every storey's courses line up with the one
 * below it. The box's top face, whose normal is up, uses along × across
 * instead so it does not smear.
 *
 * Both shader languages: WebGPU's StandardMaterial compiles WGSL and the
 * WebGL2 fallback GLSL, and the sampling token is the same text in each,
 * so one regex hook serves both.
 */
/**
 * A WALL'S FOOT SHADE, in metres (cutaway v2). `h` is the height over the
 * storey's floor, `top` the piece's own top over it. The curve is what the
 * old baked vertex rings drew on a 3 m wall (0.55 at the floor, 0.62 at
 * 0.12 m, 0.82 at 0.42 m, 1.0 by 2.76 m, a 6% lift in the last 0.24 m of a
 * full-height piece) — now in metres, so a 0.55 m cutaway stub is the wall's
 * own bottom 0.55 m rather than the whole curve squashed into it.
 */
export const WALL_FOOT_GLSL = `
float wallFootShade(float hIn, float top) {
  float h = max(hIn, 0.0);
  float s = mix(0.82, 1.0, clamp((h - 0.42) / 2.34, 0.0, 1.0));
  if (h < 0.42) { s = mix(0.62, 0.82, (h - 0.12) / 0.30); }
  if (h < 0.12) { s = mix(0.55, 0.62, h / 0.12); }
  if (top > 2.0) { s = s * mix(1.0, 1.06, clamp((h - (top - 0.24)) / 0.24, 0.0, 1.0)); }
  return s;
}`;
export const WALL_FOOT_WGSL = `
fn wallFootShade(hIn: f32, top: f32) -> f32 {
  let h: f32 = max(hIn, 0.0);
  var s: f32 = mix(0.82, 1.0, clamp((h - 0.42) / 2.34, 0.0, 1.0));
  if (h < 0.42) { s = mix(0.62, 0.82, (h - 0.12) / 0.30); }
  if (h < 0.12) { s = mix(0.55, 0.62, h / 0.12); }
  if (top > 2.0) { s = s * mix(1.0, 1.06, clamp((h - (top - 0.24)) / 0.24, 0.0, 1.0)); }
  return s;
}`;

class WorldWallUVPlugin extends MaterialPluginBase {
  constructor(
    material: Material,
    private readonly tileU: number,
    private readonly tileV: number,
    /** The storey floor the foot shade is measured from; null: no shade. */
    private readonly floorY: number | null = null,
  ) {
    super(material, 'WorldWallUV', 200, { WORLDWALLUV: false });
    this._enable(true);
  }

  override getClassName(): string {
    return 'WorldWallUVPlugin';
  }

  override isCompatible(_shaderLanguage: ShaderLanguage): boolean {
    return true;
  }

  override prepareDefines(defines: MaterialDefines): void {
    defines['WORLDWALLUV'] = true;
  }

  override getUniforms(_shaderLanguage?: ShaderLanguage) {
    return {
      ubo: [
        { name: 'wallTile', size: 2, type: 'vec2' },
        { name: 'wallFoot', size: 2, type: 'vec2' },
      ],
      vertex: 'uniform vec2 wallTile;\nuniform vec2 wallFoot;',
      fragment: '',
    };
  }

  override bindForSubMesh(
    uniformBuffer: UniformBuffer,
    _scene: Scene,
    _engine: AbstractEngine,
    _subMesh: SubMesh,
  ): void {
    uniformBuffer.updateFloat2('wallTile', this.tileU, this.tileV);
    uniformBuffer.updateFloat2('wallFoot', this.floorY ?? 0, this.floorY === null ? 0 : 1);
  }

  override getCustomCode(
    shaderType: string,
    shaderLanguage?: ShaderLanguage,
  ): Nullable<{ [pointName: string]: string }> {
    const wgsl = shaderLanguage === ShaderLanguage.WGSL;
    if (shaderType === 'vertex') {
      if (wgsl) {
        return {
          CUSTOM_VERTEX_DEFINITIONS: 'varying vWallUV: vec2f;\nvarying vWallFoot: vec2f;',
          CUSTOM_VERTEX_MAIN_END: `
            let wAlong: vec3f = normalize(finalWorld[0].xyz);
            let wAcross: vec3f = normalize(finalWorld[2].xyz);
            let wN: vec3f = normalize((finalWorld * vec4f(normalUpdated, 0.0)).xyz);
            let isFlat: bool = abs(wN.y) > 0.7;
            let wu: f32 = select(dot(worldPos.xyz, wAlong), dot(worldPos.xyz, wAcross), isFlat);
            let wv: f32 = select(worldPos.y, dot(worldPos.xyz, wAlong), isFlat);
            vertexOutputs.vWallUV = vec2f(wu / uniforms.wallTile.x, wv / uniforms.wallTile.y);
            let fTop: f32 = finalWorld[3].y + 0.5 * abs(finalWorld[1].y) - uniforms.wallFoot.x;
            vertexOutputs.vWallFoot = vec2f(worldPos.y - uniforms.wallFoot.x,
              select(select(fTop, -1.0, isFlat), -2.0, uniforms.wallFoot.y < 0.5));`,
        };
      }
      return {
        CUSTOM_VERTEX_DEFINITIONS: 'varying vec2 vWallUV;\nvarying vec2 vWallFoot;',
        CUSTOM_VERTEX_MAIN_END: `
          vec3 wAlong = normalize(finalWorld[0].xyz);
          vec3 wAcross = normalize(finalWorld[2].xyz);
          vec3 wN = normalize((finalWorld * vec4(normalUpdated, 0.0)).xyz);
          bool flat_ = abs(wN.y) > 0.7;
          float wu = flat_ ? dot(worldPos.xyz, wAcross) : dot(worldPos.xyz, wAlong);
          float wv = flat_ ? dot(worldPos.xyz, wAlong) : worldPos.y;
          vWallUV = vec2(wu / wallTile.x, wv / wallTile.y);
          float fTop = finalWorld[3].y + 0.5 * abs(finalWorld[1].y) - wallFoot.x;
          vWallFoot = vec2(worldPos.y - wallFoot.x, wallFoot.y < 0.5 ? -2.0 : (flat_ ? -1.0 : fTop));`,
      };
    }
    // The foot shade (WALL_FOOT_*): x = height over the floor, y = the
    // piece's top over it, -1 on a top face (the old cap's 1.06), -2 off.
    // Before the lights: after the skin plugin's stone has replaced the
    // diffuse, as the old vertex colour multiplied that too.
    const foot = wgsl
      ? `
if (fragmentInputs.vWallFoot.y > -1.5) {
  let fS: f32 = select(wallFootShade(fragmentInputs.vWallFoot.x, fragmentInputs.vWallFoot.y), 1.06, fragmentInputs.vWallFoot.y < 0.0);
  baseColor = vec4f(baseColor.rgb * fS, baseColor.a);
}`
      : `
if (vWallFoot.y > -1.5) {
  float fS = vWallFoot.y < 0.0 ? 1.06 : wallFootShade(vWallFoot.x, vWallFoot.y);
  baseColor.rgb *= fS;
}`;
    // The fragment side: swap the texture coordinate under the diffuse and
    // ambient samples. In WGSL the token is `fragmentInputs.vDiffuseUV+uvOffset`
    // and the regex leaves the `fragmentInputs.` prefix standing, which is
    // exactly how a varying is read there; in GLSL it is bare.
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: wgsl
        ? `varying vWallUV: vec2f;\nvarying vWallFoot: vec2f;${WALL_FOOT_WGSL}`
        : `varying vec2 vWallUV;\nvarying vec2 vWallFoot;${WALL_FOOT_GLSL}`,
      CUSTOM_FRAGMENT_BEFORE_LIGHTS: foot,
      '!vDiffuseUV\\s*\\+\\s*uvOffset': 'vWallUV',
      '!vAmbientUV\\s*\\+\\s*uvOffset': 'vWallUV',
    };
  }
}

/** Metres of wall per texture tile: the density `wallSource` assumed for a
 *  mid-sized 2.5 m chunk (1.6 tiles across, 1.5 up a 3 m wall). */
const WALL_TILE_U = 1.56;
const WALL_TILE_V = 2.0;

/** Give a wall material world-space texturing (see WorldWallUVPlugin), and
 *  with `floorY` the foot shade measured over that floor (WALL_FOOT_*). */
export function textureWallsInWorldSpace(material: Material, opts: { floorY?: number } = {}): void {
  new WorldWallUVPlugin(material, WALL_TILE_U, WALL_TILE_V, opts.floorY ?? null);
}
