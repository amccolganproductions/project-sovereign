import type {
  AbstractEngine,
  BaseTexture,
  DirectionalLight,
  HemisphericLight,
  Material,
  MaterialDefines,
  Nullable,
  Scene,
  SubMesh,
  UniformBuffer,
} from '@babylonjs/core';
import { Color3, MaterialPluginBase, ShaderLanguage } from '@babylonjs/core';
import {
  BUMP_FADE,
  SHADE_GAIN,
  WEATHER_FADE,
  WEATHER_GLSL,
  WEATHER_WGSL,
  type ArchLayer,
  type ArchWeather,
} from './archSurface';
import { outdoorRigOf } from './outdoors';

/**
 * THE KEEP'S SKIN — the interior tier's castle walls, dressed OUTSIDE in the
 * castle's own stone.
 *
 * A keep's outer and court walls are thin-instanced boxes that wear their
 * room's finish (interiorStyles' 256 px plaster / stone / timber, a wash per
 * room). Seen from outside — every storey below the one on show, the far
 * side of the cutaway — that finish was the castle: a fixed grey stone with
 * no regard for the castle's rank, region or weather, and nothing like the
 * keep the settlement tier had just drawn. This plugin paints the OUTWARD
 * face of those walls with the settlement kit's walling (the same texture
 * layer, tile, mortar colour and relief the settlement tier's keep wears —
 * ArchSurfacePlugin.layerAt) in the castle style's tint, with its weathering:
 * damp and moss at the foot of the ground storey, rain streaks hanging from
 * every wall head and under every sill. The INWARD face keeps its room.
 *
 * WHICH FACE, WITHOUT A BUFFER. The walls already bind position, normal, uv,
 * vertex colour (the baked contact shade), the matrix and the instance
 * colour; WebGPU allows eight vertex buffers a pipeline and a ninth blacks out
 * WebGPU frames only. So the choice rides the instance colour's ALPHA — which
 * the walls never used (always 1) — and the face is picked analytically in
 * the vertex stage from the instance matrix:
 *
 *   1  no skin (a shared partition; every wall of a building with no castle)
 *   2  skin the face turned along the box's local +Z
 *   3  skin the face turned along its local -Z
 *   4  skin every vertical face (a corner fill: all its open faces are out)
 *
 * InteriorTier's cutaway writes the code per piece from the piece's outward
 * normal and yaw. The alpha is put back to 1 in the vertex stage, so nothing
 * downstream ever reads it as translucency.
 *
 * The coordinates are world-anchored metres — u along the face, v up from the
 * grade ground — so the courses run on across every chunk, sill, head and
 * corner fill of a wall, and up every storey, without a seam.
 *
 * A skinned face also leaves the room's ambient texture behind (the wall
 * material multiplies its whole diffuse by it) and takes the kit's relief.
 *
 * AND IT STANDS OUT OF DOORS. A room is lit by what gets in (the interior
 * dress), and the walls' material sees only the room's lights — rightly, or
 * the sun would light a room's inner face through its own wall whenever the
 * camera swung. The OUTSIDE of the keep is lit by the day, as the grounds
 * round it and the roof view's keep are: the scene's OUTDOOR RIG
 * (render/outdoors.ts — the real bailey's sun and sky, or the stand-in's;
 * never found by a light's name, which is how this face went unlit under the
 * real bailey). So a skinned face takes those two lights' diffuse IN PLACE of
 * the room's (a hearth does not light the outside of its wall), read off the
 * lights themselves each frame — the light the roof view's keep gets
 * (render/keepShell.ts). Under the real bailey that is the settlement tier's
 * light number for number: its sky carries the difference between the
 * outdoor ambient and the scene's (castleBackdrop.ts), and the face adds the
 * scene's ambient (`vAmbientColor`, the walls' ambient colour being white).
 * No rig (the grounds setting is off): the face is lit as the room's walls
 * are. It takes no shadow: it is a room's wall, and no room's wall receives.
 */

/** Instance-alpha codes (see the header). */
export const SKIN = { NONE: 1, POS_Z: 2, NEG_Z: 3, ALL_SIDES: 4 } as const;

export interface SkinSpec {
  layer: ArchLayer;
  /** The walling tint (castle_style's stone, or its limewash). */
  tint: Color3;
  weather: ArchWeather | null;
  /** World y of the grade ground: damp and moss are measured up from it. */
  groundY: number;
  /** Skin EVERY face (a mesh that is all outside — an open roof's gable,
   *  InteriorTier). Default: the instance colour's code picks the face. */
  always?: boolean;
}

export class ShellSkinPlugin extends MaterialPluginBase {
  private readonly spec: SkinSpec;

  constructor(material: Material, spec: SkinSpec) {
    super(material, 'ShellSkin', 220, { SHELLSKIN: false, SHELLSKINALL: false }, false);
    this.spec = spec;
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }

  override getClassName(): string {
    return 'ShellSkinPlugin';
  }

  override isCompatible(_shaderLanguage: ShaderLanguage): boolean {
    return true;
  }

  override isReadyForSubMesh(_defines: MaterialDefines, _scene: Scene, _engine: AbstractEngine): boolean {
    return this.spec.layer.texture.isReady();
  }

  override prepareDefinesBeforeAttributes(defines: MaterialDefines): void {
    defines['SHELLSKIN'] = true;
    defines['SHELLSKINALL'] = !!this.spec.always;
  }

  override getSamplers(samplers: string[]): void {
    samplers.push('skinTex');
  }

  override getActiveTextures(activeTextures: BaseTexture[]): void {
    activeTextures.push(this.spec.layer.texture);
  }

  override hasTexture(texture: BaseTexture): boolean {
    return texture === this.spec.layer.texture;
  }

  override getUniforms(_shaderLanguage?: ShaderLanguage) {
    return {
      ubo: [
        { name: 'skinTint', size: 4, type: 'vec4' },
        { name: 'skinSec', size: 4, type: 'vec4' },
        { name: 'skinTile', size: 4, type: 'vec4' },
        { name: 'skinWx', size: 4, type: 'vec4' },
        { name: 'skinSunDir', size: 4, type: 'vec4' },
        { name: 'skinSunCol', size: 4, type: 'vec4' },
        { name: 'skinSkyDir', size: 4, type: 'vec4' },
        { name: 'skinSkyCol', size: 4, type: 'vec4' },
        { name: 'skinSkyGnd', size: 4, type: 'vec4' },
      ],
      vertex: 'uniform vec4 skinTile;\n',
      fragment:
        'uniform vec4 skinTint;\nuniform vec4 skinSec;\nuniform vec4 skinTile;\nuniform vec4 skinWx;\n' +
        'uniform vec4 skinSunDir;\nuniform vec4 skinSunCol;\nuniform vec4 skinSkyDir;\nuniform vec4 skinSkyCol;\nuniform vec4 skinSkyGnd;\n',
    };
  }

  override bindForSubMesh(uniformBuffer: UniformBuffer, scene: Scene, _engine: AbstractEngine, _subMesh: SubMesh): void {
    const { layer, tint, weather, groundY } = this.spec;
    // The day outside: the scene's outdoor rig, as it is this frame — the
    // real bailey's or the stand-in's, whichever stands (render/outdoors.ts).
    const rig = outdoorRigOf(scene);
    const sun: DirectionalLight | null = rig?.sun ?? null;
    const sky: HemisphericLight | null = rig?.sky ?? null;
    if (sun && sun.isEnabled()) {
      const d = sun.direction;
      const k = sun.intensity;
      uniformBuffer.updateFloat4('skinSunDir', d.x, d.y, d.z, 1);
      uniformBuffer.updateFloat4('skinSunCol', sun.diffuse.r * k, sun.diffuse.g * k, sun.diffuse.b * k, 0);
    } else {
      uniformBuffer.updateFloat4('skinSunDir', 0, -1, 0, 0);
      uniformBuffer.updateFloat4('skinSunCol', 0, 0, 0, 0);
    }
    if (sky && sky.isEnabled()) {
      const d = sky.direction;
      const k = sky.intensity;
      uniformBuffer.updateFloat4('skinSkyDir', d.x, d.y, d.z, 1);
      uniformBuffer.updateFloat4('skinSkyCol', sky.diffuse.r * k, sky.diffuse.g * k, sky.diffuse.b * k, 0);
      uniformBuffer.updateFloat4('skinSkyGnd', sky.groundColor.r * k, sky.groundColor.g * k, sky.groundColor.b * k, 0);
    } else {
      uniformBuffer.updateFloat4('skinSkyDir', 0, 1, 0, 0);
      uniformBuffer.updateFloat4('skinSkyCol', 0, 0, 0, 0);
      uniformBuffer.updateFloat4('skinSkyGnd', 0, 0, 0, 0);
    }
    const w = weather ?? { streaks: 0, damp: 0, moss: 0 };
    const on = w.streaks > 0 || w.damp > 0 || w.moss > 0 ? 1 : 0;
    uniformBuffer.updateFloat4('skinTint', tint.r, tint.g, tint.b, layer.bump ?? 0);
    uniformBuffer.updateFloat4('skinSec', layer.secondary.r, layer.secondary.g, layer.secondary.b, layer.maskHeight ?? 0.2);
    uniformBuffer.updateFloat4('skinTile', layer.tileU, layer.tileV, groundY, 0);
    uniformBuffer.updateFloat4('skinWx', w.streaks, w.damp, w.moss, on);
    uniformBuffer.setTexture('skinTex', layer.texture);
  }

  override getCustomCode(shaderType: string, shaderLanguage?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    const wgsl = shaderLanguage === ShaderLanguage.WGSL;
    const g = SHADE_GAIN.toFixed(3);
    if (shaderType === 'vertex') {
      if (wgsl) {
        return {
          CUSTOM_VERTEX_DEFINITIONS: 'varying vSkinM: vec4f;\nvarying vSkinF: f32;',
          CUSTOM_VERTEX_MAIN_END: `
  {
    let sX: vec3f = finalWorld[0].xyz;
    let sY: vec3f = finalWorld[1].xyz;
    let sZ: vec3f = finalWorld[2].xyz;
    let sC: vec3f = finalWorld[3].xyz;
    let sN: vec3f = normalize(vertexOutputs.vNormalW);
    var sCode: f32 = 1.0;
#if defined(INSTANCESCOLOR) && defined(INSTANCES)
    sCode = floor(vertexOutputs.vColor.a + 0.5);
    vertexOutputs.vColor = vec4f(vertexOutputs.vColor.rgb, 1.0);
#endif
#ifdef SHELLSKINALL
    sCode = 5.0;
#endif
    let sDz: f32 = dot(sN, normalize(sZ));
    var sSkin: f32 = 0.0;
    if (sCode > 1.5 && sCode < 2.5 && sDz > 0.5) { sSkin = 1.0; }
    if (sCode > 2.5 && sCode < 3.5 && sDz < -0.5) { sSkin = 1.0; }
    if (sCode > 3.5 && sCode < 4.5 && abs(sN.y) < 0.5) { sSkin = 1.0; }
    if (sCode > 4.5) { sSkin = 1.0; }
    let sH: vec2f = normalize(vec2f(-sN.z, sN.x) + vec2f(1e-5, 0.0));
    let sEY: f32 = 0.5 * (abs(sX.y) + abs(sY.y) + abs(sZ.y));
    let sG: f32 = uniforms.skinTile.z;
    vertexOutputs.vSkinM = vec4f(dot(worldPos.xz, sH), worldPos.y - sG, 0.0, sC.y + sEY - sG);
    vertexOutputs.vSkinF = sSkin;
  }`,
        };
      }
      return {
        CUSTOM_VERTEX_DEFINITIONS: 'varying vec4 vSkinM;\nvarying float vSkinF;',
        CUSTOM_VERTEX_MAIN_END: `
  {
    vec3 sX = finalWorld[0].xyz;
    vec3 sY = finalWorld[1].xyz;
    vec3 sZ = finalWorld[2].xyz;
    vec3 sC = finalWorld[3].xyz;
    vec3 sN = normalize(vNormalW);
    float sCode = 1.0;
#if defined(INSTANCESCOLOR) && defined(INSTANCES)
    sCode = floor(vColor.a + 0.5);
    vColor = vec4(vColor.rgb, 1.0);
#endif
#ifdef SHELLSKINALL
    sCode = 5.0;
#endif
    float sDz = dot(sN, normalize(sZ));
    float sSkin = 0.0;
    if (sCode > 1.5 && sCode < 2.5 && sDz > 0.5) sSkin = 1.0;
    if (sCode > 2.5 && sCode < 3.5 && sDz < -0.5) sSkin = 1.0;
    if (sCode > 3.5 && sCode < 4.5 && abs(sN.y) < 0.5) sSkin = 1.0;
    if (sCode > 4.5) sSkin = 1.0;
    vec2 sH = normalize(vec2(-sN.z, sN.x) + vec2(1e-5, 0.0));
    float sEY = 0.5 * (abs(sX.y) + abs(sY.y) + abs(sZ.y));
    float sG = skinTile.z;
    vSkinM = vec4(dot(worldPos.xz, sH), worldPos.y - sG, 0.0, sC.y + sEY - sG);
    vSkinF = sSkin;
  }`,
      };
    }

    // ---- fragment ----
    if (wgsl) {
      const defs = `varying vSkinM: vec4f;
varying vSkinF: f32;
var skinTexSampler: sampler;
var skinTex: texture_2d<f32>;
${WEATHER_WGSL}`;
      const body = `
var skinH: f32 = 0.0;
var skinK: f32 = 0.0;
{
  let sM: vec4f = fragmentInputs.vSkinM;
  let sT: vec4f = textureSample(skinTex, skinTexSampler, vec2f(sM.x / uniforms.skinTile.x, sM.y / uniforms.skinTile.y));
  let sPrim: vec3f = uniforms.skinTint.rgb * (sT.r * ${g});
  let sSeco: vec3f = uniforms.skinSec.rgb * (sT.b * ${g});
  var sCol: vec3f = mix(sPrim, sSeco, sT.g);
  if (uniforms.skinWx.w > 0.5) {
    let wN: vec3f = normalize(fragmentInputs.vNormalW);
    let wFade: f32 = clamp(1.0 - length(scene.vEyePosition.xyz - fragmentInputs.vPositionW) / ${WEATHER_FADE.toFixed(1)}, 0.0, 1.0);
    sCol = archWeather(sCol, sM, 1.0, wN, fragmentInputs.vPositionW, uniforms.skinWx, sM.x, wFade);
  }
  baseColor = vec4f(mix(baseColor.rgb, sCol, fragmentInputs.vSkinF), baseColor.a);
  skinH = mix(sT.r, uniforms.skinSec.a, sT.g);
  skinK = uniforms.skinTint.a * fragmentInputs.vSkinF;
}`;
      const lights = `
baseAmbientColor = mix(baseAmbientColor, vec3f(1.0), fragmentInputs.vSkinF);
{
  let sDpx: vec3f = dpdx(fragmentInputs.vPositionW);
  let sDpy: vec3f = dpdy(fragmentInputs.vPositionW);
  let sHx: f32 = dpdx(skinH) * skinK;
  let sHy: f32 = dpdy(skinH) * skinK;
  let sR1: vec3f = cross(sDpy, normalW);
  let sR2: vec3f = cross(normalW, sDpx);
  let sDet: f32 = dot(sDpx, sR1);
  let sRaw: vec3f = abs(sDet) * normalW - sign(sDet) * (sHx * sR1 + sHy * sR2);
  let sNb: vec3f = select(normalW, normalize(sRaw), abs(sDet) > 1e-12 && skinK > 0.0);
  let sFade: f32 = clamp(1.0 - length(scene.vEyePosition.xyz - fragmentInputs.vPositionW) / ${BUMP_FADE.toFixed(1)}, 0.0, 1.0);
  normalW = normalize(mix(normalW, sNb, sFade));
}`;
      // The room's lights plus the day's, on a skinned face (the header).
      const fog = `
{
  let oN: vec3f = normalW;
  let oSun: vec3f = uniforms.skinSunCol.rgb * max(0.0, dot(oN, -normalize(uniforms.skinSunDir.xyz)));
  let oSky: vec3f = mix(uniforms.skinSkyGnd.rgb, uniforms.skinSkyCol.rgb, 0.5 + 0.5 * dot(oN, normalize(uniforms.skinSkyDir.xyz)));
  let oBase: vec3f = select(diffuseBase, oSun + oSky, uniforms.skinSkyDir.w > 0.5 || uniforms.skinSunDir.w > 0.5);
  let oLit: vec3f = clamp(oBase * diffuseColor + uniforms.vAmbientColor, vec3f(0.0), vec3f(1.0)) * baseColor.rgb;
  color = vec4f(mix(color.rgb, oLit, fragmentInputs.vSkinF), color.a);
}`;
      return {
        CUSTOM_FRAGMENT_DEFINITIONS: defs,
        CUSTOM_FRAGMENT_UPDATE_DIFFUSE: body,
        CUSTOM_FRAGMENT_BEFORE_LIGHTS: lights,
        CUSTOM_FRAGMENT_BEFORE_FOG: fog,
      };
    }
    const defs = `varying vec4 vSkinM;
varying float vSkinF;
uniform sampler2D skinTex;
${WEATHER_GLSL}`;
    const body = `
float skinH = 0.0;
float skinK = 0.0;
{
  vec4 sM = vSkinM;
  vec4 sT = texture2D(skinTex, vec2(sM.x / skinTile.x, sM.y / skinTile.y));
  vec3 sPrim = skinTint.rgb * (sT.r * ${g});
  vec3 sSeco = skinSec.rgb * (sT.b * ${g});
  vec3 sCol = mix(sPrim, sSeco, sT.g);
  if (skinWx.w > 0.5) {
    vec3 wN = normalize(vNormalW);
    float wFade = clamp(1.0 - length(vEyePosition.xyz - vPositionW) / ${WEATHER_FADE.toFixed(1)}, 0.0, 1.0);
    sCol = archWeather(sCol, sM, 1.0, wN, vPositionW, skinWx, sM.x, wFade);
  }
  baseColor.rgb = mix(baseColor.rgb, sCol, vSkinF);
  skinH = mix(sT.r, skinSec.a, sT.g);
  skinK = skinTint.a * vSkinF;
}`;
    const lights = `
baseAmbientColor = mix(baseAmbientColor, vec3(1.0), vSkinF);
{
  vec3 sDpx = dFdx(vPositionW);
  vec3 sDpy = dFdy(vPositionW);
  float sHx = dFdx(skinH) * skinK;
  float sHy = dFdy(skinH) * skinK;
  vec3 sR1 = cross(sDpy, normalW);
  vec3 sR2 = cross(normalW, sDpx);
  float sDet = dot(sDpx, sR1);
  vec3 sRaw = abs(sDet) * normalW - sign(sDet) * (sHx * sR1 + sHy * sR2);
  vec3 sNb = (abs(sDet) > 1e-12 && skinK > 0.0) ? normalize(sRaw) : normalW;
  float sFade = clamp(1.0 - length(vEyePosition.xyz - vPositionW) / ${BUMP_FADE.toFixed(1)}, 0.0, 1.0);
  normalW = normalize(mix(normalW, sNb, sFade));
}`;
    const fog = `
{
  vec3 oN = normalW;
  vec3 oSun = skinSunCol.rgb * max(0.0, dot(oN, -normalize(skinSunDir.xyz)));
  vec3 oSky = mix(skinSkyGnd.rgb, skinSkyCol.rgb, 0.5 + 0.5 * dot(oN, normalize(skinSkyDir.xyz)));
  vec3 oBase = (skinSkyDir.w > 0.5 || skinSunDir.w > 0.5) ? oSun + oSky : diffuseBase;
  vec3 oLit = clamp(oBase * diffuseColor + vAmbientColor, 0.0, 1.0) * baseColor.rgb;
  color.rgb = mix(color.rgb, oLit, vSkinF);
}`;
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: defs,
      CUSTOM_FRAGMENT_UPDATE_DIFFUSE: body,
      CUSTOM_FRAGMENT_BEFORE_LIGHTS: lights,
      CUSTOM_FRAGMENT_BEFORE_FOG: fog,
    };
  }
}

/** The skin for a castle's walls, or null when the kit has no such layer. */
export function skinSpecFrom(
  layer: ArchLayer | undefined,
  tint: readonly [number, number, number],
  weather: ArchWeather | null,
  groundY: number,
): SkinSpec | null {
  if (!layer) return null;
  return { layer, tint: new Color3(tint[0], tint[1], tint[2]), weather, groundY };
}
