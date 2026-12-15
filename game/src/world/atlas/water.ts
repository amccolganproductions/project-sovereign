import type {
  AbstractEngine,
  AbstractMesh,
  BaseTexture,
  Material,
  MaterialDefines,
  Nullable,
  Scene,
  SubMesh,
  UniformBuffer,
} from '@babylonjs/core';
import { Color3, MaterialPluginBase, Mesh, ShaderLanguage, StandardMaterial, VertexData } from '@babylonjs/core';
import type { TerrainRegion } from '../Heightfield';
import { ROUTE_FAR, ROUTE_NEAR } from './routes';

/**
 * THE ATLAS SEA — an OPAQUE plane (no alpha, so it never sorts against the
 * overlays drawn over it) on a StandardMaterial with a plugin, so the fog,
 * the atmosphere's sun and sky and the house grade treat it exactly as they
 * treat the land.
 *
 *  - Colour from the signed shore distance baked in the coast field
 *    (coast.ts): turquoise shallows at the shore, teal, then blue, then a
 *    deep blue far out. The exporter's sea floor is a flat -4.5, so depth
 *    CANNOT come from the heights. Past the map's edge the sea keeps
 *    deepening, and the plane runs on far past it into the fog, so the map
 *    has no hard edge.
 *  - An animated foam line at the waterline and soft breakers just off it.
 *  - Ripple normals from four moving wave trains (in-shader, a time uniform),
 *    each fading out once a pixel covers too much of its wavelength.
 *  - StandardMaterial's own specular off the atmosphere's sun — the glint —
 *    and a Fresnel lift toward the horizon colour at grazing angles.
 *
 *  - No surf across a river's mouth: the rivers (drawn by the terrain, in
 *    the sea's own colours — terrainMaterial.ts) run on a few units into the
 *    sea in the route field, and the foam line and the breakers give way
 *    over them, so a river meets the sea with no white seam.
 *
 * Two samplers: the coast field (atlCoast in terrainMaterial.ts) and the
 * route field (atlRoute; its river channel only). A zeroed route texel reads
 * as no river: the surf stays.
 */

/** The route field the sea reads its river mouths from (routes.ts). */
export interface SeaRivers {
  tex: BaseTexture;
  /** (origin x, origin z, 1/span x, 1/span z) of the route field. */
  rect: [number, number, number, number];
}

export const SEA_LOOK = {
  /** colour, and (in .a) the shore distance, map units, it is reached at. */
  shallow: [0.33, 0.68, 0.66, 0],
  mid: [0.14, 0.47, 0.57, 12],
  deep: [0.07, 0.29, 0.47, 55],
  abyss: [0.05, 0.19, 0.36, 170],
  foam: [0.9, 0.95, 0.94, 0.85],
  /** Fresnel lift toward the horizon, 0..1. */
  fresnel: 0.45,
  /** Ripple normal strength (scales RIPPLES' amplitudes). */
  ripple: 1.0,
};

/** How far past the map the sea plane runs (map units). */
const SEA_APRON = 4200;

/** A sea that ENDS (the county map's, world/county/countyLand.ts): over the
 *  last `fade` units inside `region` it fades to the sky's clear colour, as
 *  the land beside it does, so the edge of the baked region is never a line
 *  against the sky. The overworld's sea has none (it runs on into the fog). */
export interface SeaRim {
  region: TerrainRegion;
  fade: number;
  /** Corner radius: the region is a rounded rectangle (0: square corners). */
  radius?: number;
}

export interface SeaOptions {
  /** How far past `map` the plane runs; SEA_APRON by default. */
  apron?: number;
  rim?: SeaRim;
}

class AtlasSeaPlugin extends MaterialPluginBase {
  private readonly coast: BaseTexture;
  private readonly rivers: SeaRivers;
  private readonly field: [number, number, number, number];
  private readonly map: TerrainRegion;
  private readonly scn: Scene;
  private readonly rim: SeaRim | null;
  private readonly t0 = performance.now();

  constructor(
    material: Material,
    scene: Scene,
    coast: BaseTexture,
    rivers: SeaRivers,
    field: [number, number, number, number],
    map: TerrainRegion,
    rim: SeaRim | null = null,
  ) {
    // ATLASSEARIM keys the rim's variant of the shader apart: the engine
    // caches compiled effects by name and defines, not by plugin code, so
    // without it a county sea would be handed the overworld's cached effect.
    super(material, 'AtlasSea', 230, { ATLASSEA: false, ATLASSEARIM: false }, false);
    this.scn = scene;
    this.coast = coast;
    this.rivers = rivers;
    this.field = field;
    this.map = map;
    this.rim = rim;
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }

  override getClassName(): string {
    return 'AtlasSeaPlugin';
  }

  override isCompatible(_shaderLanguage: ShaderLanguage): boolean {
    return true;
  }

  override isReadyForSubMesh(_defines: MaterialDefines, _scene: Scene, _engine: AbstractEngine): boolean {
    return this.coast.isReady() && this.rivers.tex.isReady();
  }

  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _scene: Scene, _mesh: AbstractMesh): void {
    defines['ATLASSEA'] = true;
    defines['ATLASSEARIM'] = !!this.rim;
  }

  override getSamplers(samplers: string[]): void {
    samplers.push('seaCoast', 'seaRoute');
  }

  override getActiveTextures(activeTextures: BaseTexture[]): void {
    activeTextures.push(this.coast, this.rivers.tex);
  }

  override hasTexture(texture: BaseTexture): boolean {
    return texture === this.coast || texture === this.rivers.tex;
  }

  override getUniforms(_shaderLanguage?: ShaderLanguage) {
    const names = ['seaField', 'seaMap', 'seaTime', 'seaShallow', 'seaMid', 'seaDeep', 'seaAbyss', 'seaFoam', 'seaHorizon', 'seaSky', 'seaSkyFade', 'seaRouteRect'];
    if (this.rim) names.push('seaRim', 'seaRimK');
    return {
      ubo: names.map((name) => ({ name, size: 4, type: 'vec4' })),
      vertex: '',
      fragment: names.map((n) => `uniform vec4 ${n};`).join('\n'),
    };
  }

  override bindForSubMesh(uniformBuffer: UniformBuffer, _scene: Scene, _engine: AbstractEngine, _subMesh: SubMesh): void {
    const L = SEA_LOOK;
    uniformBuffer.updateFloat4('seaField', ...this.field);
    uniformBuffer.updateFloat4('seaMap', this.map.minX, this.map.minZ, this.map.maxX, this.map.maxZ);
    // Wrapped so the float keeps its precision over a long session.
    const t = ((performance.now() - this.t0) / 1000) % 3600;
    uniformBuffer.updateFloat4('seaTime', t, L.ripple, ROUTE_FAR, ROUTE_FAR - ROUTE_NEAR);
    uniformBuffer.updateFloat4('seaRouteRect', ...this.rivers.rect);
    uniformBuffer.setTexture('seaRoute', this.rivers.tex);
    const v = (name: string, c: number[]) => uniformBuffer.updateFloat4(name, c[0], c[1], c[2], c[3]);
    v('seaShallow', L.shallow);
    v('seaMid', L.mid);
    v('seaDeep', L.deep);
    v('seaAbyss', L.abyss);
    v('seaFoam', L.foam);
    // Fog IS the sky here (atmosphere.ts): the sea leans toward it at grazing
    // angles, and follows the clock with it.
    const fog = this.scn.fogColor;
    uniformBuffer.updateFloat4('seaHorizon', fog.r, fog.g, fog.b, L.fresnel);
    // The far sea ends IN the sky: past the fog it fades to the clear colour
    // itself, AFTER the grade — fogged geometry is tone-mapped and the clear
    // colour is not, so a sea that only fogged met the sky at a hard line.
    const sky = this.scn.clearColor;
    const s0 = this.scn.fogMode === 0 ? 1600 : this.scn.fogStart;
    const s1 = this.scn.fogMode === 0 ? 3200 : this.scn.fogEnd;
    uniformBuffer.updateFloat4('seaSky', sky.r, sky.g, sky.b, 0);
    uniformBuffer.updateFloat4('seaSkyFade', s0 + (s1 - s0) * 0.35, s1 * 1.08, 0, 0);
    if (this.rim) {
      const r = this.rim.region;
      uniformBuffer.updateFloat4('seaRim', r.minX, r.minZ, r.maxX, r.maxZ);
      uniformBuffer.updateFloat4('seaRimK', this.rim.fade, this.rim.radius ?? 0, 0, 0);
    }
    uniformBuffer.setTexture('seaCoast', this.coast);
  }

  override getCustomCode(shaderType: string, shaderLanguage?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'fragment') return null;
    return shaderLanguage === ShaderLanguage.WGSL ? seaWGSL(!!this.rim) : seaGLSL(!!this.rim);
  }
}

// Ripple octaves: frequency (1 / map units a noise cell), drift (map units
// a second, x and z), height amplitude. Value-noise gradients, not sine
// trains: coherent waves beat into a knitted diamond pattern at map scale.
const RIPPLES: [number, number, number, number][] = [
  [1 / 2.9, 0.11, 0.07, 0.11],
  [1 / 1.25, -0.09, 0.13, 0.05],
  [1 / 0.52, 0.17, -0.06, 0.022],
];

function seaGLSL(rim = false): { [pointName: string]: string } {
  const defs = `uniform sampler2D seaCoast;
uniform sampler2D seaRoute;
float seaHash(vec2 p) {
  vec3 p3 = fract(vec3(p.x, p.y, p.x) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}
float seaNoise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(seaHash(i), seaHash(i + vec2(1.0, 0.0)), u.x),
             mix(seaHash(i + vec2(0.0, 1.0)), seaHash(i + vec2(1.0, 1.0)), u.x), u.y);
}
vec2 seaGrad(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  vec2 du = 6.0 * f * (1.0 - f);
  float a = seaHash(i);
  float b = seaHash(i + vec2(1.0, 0.0));
  float c = seaHash(i + vec2(0.0, 1.0));
  float d = seaHash(i + vec2(1.0, 1.0));
  float k = a - b - c + d;
  return vec2(du.x * ((b - a) + k * u.y), du.y * ((c - a) + k * u.x));
}`;
  let waves = '';
  RIPPLES.forEach(([f, vx, vz, a], k) => {
    waves += `
  {
    vec2 q = (sP + vec2(${(vx).toFixed(3)}, ${(vz).toFixed(3)}) * sT) * ${f.toFixed(4)} + vec2(${(k * 17.3).toFixed(1)}, ${(k * 5.9).toFixed(1)});
    float fade = 1.0 - smoothstep(0.18, 0.6, sUpp * ${f.toFixed(4)});
    sG += seaGrad(q) * (${(a * f).toFixed(5)} * fade);
  }`;
  });
  const body = `
float seaFoamA = 0.0;
vec3 seaN = vec3(0.0, 1.0, 0.0);
{
  vec2 sP = vPositionW.xz;
  vec4 sC = texture2D(seaCoast, (sP - seaField.xy) * seaField.zw);
  vec2 sDx = dFdx(sP);
  vec2 sDy = dFdy(sP);
  float sUpp = max(length(sDx), length(sDy));
  float sT = seaTime.x;
  float sU = sC.b * 2.0 - 1.0;
  float sSd = sign(sU) * sU * sU * 128.0;
  vec2 sOut = max(max(seaMap.xy - sP, sP - seaMap.zw), vec2(0.0));
  float sX = max(0.0, -sSd) + length(sOut);
  sX = mix(200.0, sX, step(0.02, dot(sC.rgb, vec3(1.0))));
  float sVar = seaNoise(sP * 0.017) * 0.6 + seaNoise(sP * 0.06) * 0.4;
  float sXd = sX * (0.75 + 0.5 * sVar);
  vec3 sCol = mix(seaShallow.rgb, seaMid.rgb, smoothstep(0.0, seaMid.a, sXd));
  sCol = mix(sCol, seaDeep.rgb, smoothstep(seaMid.a * 0.6, seaDeep.a, sXd));
  sCol = mix(sCol, seaAbyss.rgb, smoothstep(seaDeep.a * 0.8, seaAbyss.a, sXd));
  // foam: a line at the waterline, breakers rolling in just off it
  float sBreak = seaNoise(sP * 0.8 + vec2(sT * 0.07, -sT * 0.05));
  float sEdge = 1.0 - smoothstep(0.0, max(0.3, sUpp * 1.3), sX);
  float sWave = 0.5 + 0.5 * sin(sX * 3.4 - sT * 1.3 + sBreak * 5.0);
  float sBand = smoothstep(0.6, 0.93, sWave) * (1.0 - smoothstep(0.3, 2.6, sX)) * (0.35 + 0.65 * sBreak);
  float sFoam = max(sEdge * 0.9, sBand * 0.6) * seaFoam.a * (1.0 - 0.5 * smoothstep(1.5, 4.0, sUpp));
  // a river's mouth: the surf gives way over the water running in
  float sRd = seaTime.z - seaTime.w * texture2D(seaRoute, (sP - seaRouteRect.xy) * seaRouteRect.zw).a;
  sFoam *= smoothstep(-0.2, 1.4, sRd);
  sCol = mix(sCol, seaFoam.rgb, clamp(sFoam, 0.0, 1.0));
  baseColor = vec4(sCol, baseColor.a);
  seaFoamA = sFoam;
  // ripples
  vec2 sG = vec2(0.0);
${waves}
  float sK = seaTime.y * (1.0 - 0.7 * sFoam);
  seaN = normalize(vec3(-sG.x * sK, 1.0, -sG.y * sK));
}`;
  const light = `
normalW = seaN;`;
  const fog = `
{
  float sF = pow(1.0 - clamp(dot(normalW, viewDirectionW), 0.0, 1.0), 4.0);
  color.rgb = mix(color.rgb, seaHorizon.rgb, sF * seaHorizon.a * (1.0 - seaFoamA));
}`;
  const sky = `
{
  float sD = length(vEyePosition.xyz - vPositionW);
  color.rgb = mix(color.rgb, seaSky.rgb, smoothstep(seaSkyFade.x, seaSkyFade.y, sD));
}${rim ? `
{
  vec2 sQ = abs(vPositionW.xz - (seaRim.xy + seaRim.zw) * 0.5) - ((seaRim.zw - seaRim.xy) * 0.5 - vec2(seaRimK.y));
  float sIn = seaRimK.y - length(max(sQ, vec2(0.0))) - min(max(sQ.x, sQ.y), 0.0);
  color.rgb = mix(color.rgb, seaSky.rgb, 1.0 - smoothstep(0.0, seaRimK.x, sIn));
}` : ''}`;
  return {
    CUSTOM_FRAGMENT_DEFINITIONS: defs,
    CUSTOM_FRAGMENT_UPDATE_DIFFUSE: body,
    CUSTOM_FRAGMENT_BEFORE_LIGHTS: light,
    CUSTOM_FRAGMENT_BEFORE_FOG: fog,
    CUSTOM_FRAGMENT_BEFORE_FRAGCOLOR: sky,
  };
}

function seaWGSL(rim = false): { [pointName: string]: string } {
  const defs = `var seaCoastSampler: sampler;
var seaCoast: texture_2d<f32>;
var seaRouteSampler: sampler;
var seaRoute: texture_2d<f32>;
fn seaHash(p: vec2f) -> f32 {
  var p3: vec3f = fract(vec3f(p.x, p.y, p.x) * 0.1031);
  p3 = p3 + vec3f(dot(p3, p3.yzx + vec3f(33.33)));
  return fract((p3.x + p3.y) * p3.z);
}
fn seaNoise(p: vec2f) -> f32 {
  let i: vec2f = floor(p);
  let f: vec2f = fract(p);
  let u: vec2f = f * f * (vec2f(3.0) - 2.0 * f);
  return mix(mix(seaHash(i), seaHash(i + vec2f(1.0, 0.0)), u.x),
             mix(seaHash(i + vec2f(0.0, 1.0)), seaHash(i + vec2f(1.0, 1.0)), u.x), u.y);
}
fn seaGrad(p: vec2f) -> vec2f {
  let i: vec2f = floor(p);
  let f: vec2f = fract(p);
  let u: vec2f = f * f * (vec2f(3.0) - 2.0 * f);
  let du: vec2f = 6.0 * f * (vec2f(1.0) - f);
  let a: f32 = seaHash(i);
  let b: f32 = seaHash(i + vec2f(1.0, 0.0));
  let c: f32 = seaHash(i + vec2f(0.0, 1.0));
  let d: f32 = seaHash(i + vec2f(1.0, 1.0));
  let k: f32 = a - b - c + d;
  return vec2f(du.x * ((b - a) + k * u.y), du.y * ((c - a) + k * u.x));
}`;
  let waves = '';
  RIPPLES.forEach(([f, vx, vz, a], k) => {
    waves += `
  {
    let q: vec2f = (sP + vec2f(${(vx).toFixed(3)}, ${(vz).toFixed(3)}) * sT) * ${f.toFixed(4)} + vec2f(${(k * 17.3).toFixed(1)}, ${(k * 5.9).toFixed(1)});
    let fade: f32 = 1.0 - smoothstep(0.18, 0.6, sUpp * ${f.toFixed(4)});
    sG = sG + seaGrad(q) * (${(a * f).toFixed(5)} * fade);
  }`;
  });
  const body = `
var seaFoamA: f32 = 0.0;
var seaN: vec3f = vec3f(0.0, 1.0, 0.0);
{
  let sP: vec2f = fragmentInputs.vPositionW.xz;
  let sC: vec4f = textureSample(seaCoast, seaCoastSampler, (sP - uniforms.seaField.xy) * uniforms.seaField.zw);
  let sDx: vec2f = dpdx(sP);
  let sDy: vec2f = dpdy(sP);
  let sUpp: f32 = max(length(sDx), length(sDy));
  let sT: f32 = uniforms.seaTime.x;
  let sU: f32 = sC.b * 2.0 - 1.0;
  let sSd: f32 = sign(sU) * sU * sU * 128.0;
  let sOut: vec2f = max(max(uniforms.seaMap.xy - sP, sP - uniforms.seaMap.zw), vec2f(0.0));
  var sX: f32 = max(0.0, -sSd) + length(sOut);
  sX = mix(200.0, sX, step(0.02, dot(sC.rgb, vec3f(1.0))));
  let sVar: f32 = seaNoise(sP * 0.017) * 0.6 + seaNoise(sP * 0.06) * 0.4;
  let sXd: f32 = sX * (0.75 + 0.5 * sVar);
  var sCol: vec3f = mix(uniforms.seaShallow.rgb, uniforms.seaMid.rgb, smoothstep(0.0, uniforms.seaMid.a, sXd));
  sCol = mix(sCol, uniforms.seaDeep.rgb, smoothstep(uniforms.seaMid.a * 0.6, uniforms.seaDeep.a, sXd));
  sCol = mix(sCol, uniforms.seaAbyss.rgb, smoothstep(uniforms.seaDeep.a * 0.8, uniforms.seaAbyss.a, sXd));
  let sBreak: f32 = seaNoise(sP * 0.8 + vec2f(sT * 0.07, -sT * 0.05));
  let sEdge: f32 = 1.0 - smoothstep(0.0, max(0.3, sUpp * 1.3), sX);
  let sWave: f32 = 0.5 + 0.5 * sin(sX * 3.4 - sT * 1.3 + sBreak * 5.0);
  let sBand: f32 = smoothstep(0.6, 0.93, sWave) * (1.0 - smoothstep(0.3, 2.6, sX)) * (0.35 + 0.65 * sBreak);
  let sRd: f32 = uniforms.seaTime.z - uniforms.seaTime.w * textureSample(seaRoute, seaRouteSampler, (sP - uniforms.seaRouteRect.xy) * uniforms.seaRouteRect.zw).a;
  let sFoam: f32 = max(sEdge * 0.9, sBand * 0.6) * uniforms.seaFoam.a * (1.0 - 0.5 * smoothstep(1.5, 4.0, sUpp)) * smoothstep(-0.2, 1.4, sRd);
  sCol = mix(sCol, uniforms.seaFoam.rgb, clamp(sFoam, 0.0, 1.0));
  baseColor = vec4f(sCol, baseColor.a);
  seaFoamA = sFoam;
  var sG: vec2f = vec2f(0.0);
${waves}
  let sK: f32 = uniforms.seaTime.y * (1.0 - 0.7 * sFoam);
  seaN = normalize(vec3f(-sG.x * sK, 1.0, -sG.y * sK));
}`;
  const light = `
normalW = seaN;`;
  const fog = `
{
  let sF: f32 = pow(1.0 - clamp(dot(normalW, viewDirectionW), 0.0, 1.0), 4.0);
  color = vec4f(mix(color.rgb, uniforms.seaHorizon.rgb, sF * uniforms.seaHorizon.a * (1.0 - seaFoamA)), color.a);
}`;
  const sky = `
{
  let sD: f32 = length(scene.vEyePosition.xyz - fragmentInputs.vPositionW);
  color = vec4f(mix(color.rgb, uniforms.seaSky.rgb, smoothstep(uniforms.seaSkyFade.x, uniforms.seaSkyFade.y, sD)), color.a);
}${rim ? `
{
  let sQ: vec2f = abs(fragmentInputs.vPositionW.xz - (uniforms.seaRim.xy + uniforms.seaRim.zw) * 0.5) - ((uniforms.seaRim.zw - uniforms.seaRim.xy) * 0.5 - vec2f(uniforms.seaRimK.y));
  let sIn: f32 = uniforms.seaRimK.y - length(max(sQ, vec2f(0.0))) - min(max(sQ.x, sQ.y), 0.0);
  color = vec4f(mix(color.rgb, uniforms.seaSky.rgb, 1.0 - smoothstep(0.0, uniforms.seaRimK.x, sIn)), color.a);
}` : ''}`;
  return {
    CUSTOM_FRAGMENT_DEFINITIONS: defs,
    CUSTOM_FRAGMENT_UPDATE_DIFFUSE: body,
    CUSTOM_FRAGMENT_BEFORE_LIGHTS: light,
    CUSTOM_FRAGMENT_BEFORE_FOG: fog,
    CUSTOM_FRAGMENT_BEFORE_FRAGCOLOR: sky,
  };
}

/**
 * The sea: one quad at y = 0 over the map and SEA_APRON units past it on
 * every side (opts.apron), opaque, unpickable. With opts.rim it fades into
 * the sky at the rim of that region (the county map's sea).
 */
export function buildAtlasSea(
  scene: Scene,
  coast: BaseTexture,
  rivers: SeaRivers,
  field: [number, number, number, number],
  map: TerrainRegion,
  opts: SeaOptions = {},
): Mesh {
  const apron = opts.apron ?? SEA_APRON;
  const x0 = map.minX - apron;
  const x1 = map.maxX + apron;
  const z0 = map.minZ - apron;
  const z1 = map.maxZ + apron;
  const mesh = new Mesh('water', scene);
  const vd = new VertexData();
  vd.positions = [x0, 0, z0, x1, 0, z0, x0, 0, z1, x1, 0, z1];
  vd.indices = [0, 1, 2, 1, 3, 2];
  vd.normals = [0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1, 0];
  vd.applyToMesh(mesh);
  const mat = new StandardMaterial('mat:atlas:sea', scene);
  mat.ambientColor = new Color3(1, 1, 1);
  mat.specularColor = new Color3(0.55, 0.52, 0.45);
  mat.specularPower = 96;
  new AtlasSeaPlugin(mat, scene, coast, rivers, field, map, opts.rim ?? null);
  mesh.material = mat;
  mesh.isPickable = false;
  mesh.freezeWorldMatrix();
  // The sea owns its material: the county land is rebuilt in place as a
  // Ride & Talk column rides on, and a plain mesh.dispose() left one
  // 'mat:atlas:sea' behind per rebuild. The textures are the caller's.
  mesh.onDisposeObservable.addOnce(() => mat.dispose());
  return mesh;
}
