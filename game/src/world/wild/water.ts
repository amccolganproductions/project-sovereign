import type { AbstractEngine, AbstractMesh, BaseTexture, Material, MaterialDefines, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { Color3, Material as BMaterial, MaterialPluginBase, Mesh, RawTexture, ShaderLanguage, StandardMaterial, Texture, Vector3, VertexData } from '@babylonjs/core';
import type { AtmosState } from '../../render/atmosphere';
import { NAT_NOISE_GLSL } from '../../render/natureGlsl';
import { natureTileTexture } from '../../render/natureTiles';
import { pinGlslLights } from '../../render/people/gpuGate';
import { selfHealUpload } from '../atlas/fields';
import type { WildLayout, WildWater, XZ } from './layout';
import { insidePoly, lineDist, waterLevelAt } from './layout';
import type { FarRiver, WildTerrain } from './terrain';

/**
 * WATER — the sea, rivers that run, and still pools.
 *
 * One plugin, three kinds, on StandardMaterials (forceGLSL) so the house grade,
 * the fog, the sun's specular glint and the shadows come as for everything
 * else. What each knows that a flat blue plane does not:
 *
 *  - DEPTH. The ground's own height (the wild height texture) is read under
 *    every water pixel: shallow water is clear (alpha) and takes the colour
 *    of what it lies on, deep water goes dark green-blue. A beach shows its
 *    sand through the shallows; the sea below a cliff is deep at once.
 *  - THE SHORE. The sea knows how far each point is from the waterline (a
 *    distance field baked on the CPU into the height texture's G): breakers
 *    form as lines of foam that roll in toward the shore and spend themselves
 *    in the surf zone; the swash runs up the beach and back (the sea's own
 *    vertices rise and fall near the land, so the waterline moves on a gentle
 *    beach and barely on a steep one); at a cliff's foot, where deep water
 *    meets rock, the sea churns white.
 *  - THE SKY. Fresnel reflection of the sky's own gradient (horizon to zenith,
 *    handed in each frame by setSky), so the sea at a grazing angle is the
 *    sky's colour, as it is, and at dusk it goes copper.
 *  - FLOW. A river's ribbon runs its ripples downstream; where it is shallow
 *    (the ford) the water riffles white over the stones. A fen pool is still
 *    and dark with only a breath of wind on it.
 */

export type WaterMode = 0 | 1 | 2; // sea, river, still

/** A tileable wave-slope map (RG = d/dx, d/dz of a sum of periodic waves; B = a crest mask), 256². */
let waveData: Uint8Array | null = null;
function wavePixels(): Uint8Array {
  if (waveData) return waveData;
  const S = 256;
  const d = new Uint8Array(S * S * 4);
  const waves: [number, number, number, number][] = [];
  // integer wave numbers keep it periodic on the tile
  const seedW = [
    [3, 1, 1.0, 0.1], [-2, 3, 0.8, 1.7], [5, -2, 0.55, 2.9], [1, 6, 0.45, 0.6],
    [-7, 4, 0.32, 4.1], [9, 5, 0.24, 1.2], [-4, -11, 0.18, 3.3], [13, -6, 0.13, 5.0],
    [6, 15, 0.1, 0.4], [-17, 9, 0.08, 2.2],
  ];
  for (const w of seedW) waves.push(w as [number, number, number, number]);
  let maxS = 0;
  const sx = new Float32Array(S * S);
  const sz = new Float32Array(S * S);
  const hh = new Float32Array(S * S);
  for (let y = 0; y < S; y++) {
    for (let x = 0; x < S; x++) {
      const u = x / S;
      const v = y / S;
      let gx = 0;
      let gz = 0;
      let h = 0;
      for (const [kx, kz, a, ph] of waves) {
        const t = (kx * u + kz * v) * Math.PI * 2 + ph;
        // a sharpened (trochoid-like) profile: crests narrow, troughs broad
        const s = Math.sin(t);
        const c = Math.cos(t);
        const sharp = 0.5 + 0.5 * s;
        h += a * (sharp * sharp - 0.33);
        const dh = a * 2 * sharp * 0.5 * c * Math.PI * 2;
        gx += dh * kx;
        gz += dh * kz;
      }
      const i = y * S + x;
      sx[i] = gx;
      sz[i] = gz;
      hh[i] = h;
      maxS = Math.max(maxS, Math.abs(gx), Math.abs(gz));
    }
  }
  let hMin = Infinity;
  let hMax = -Infinity;
  for (const v of hh) {
    hMin = Math.min(hMin, v);
    hMax = Math.max(hMax, v);
  }
  for (let i = 0; i < S * S; i++) {
    d[i * 4] = Math.round((sx[i] / maxS) * 127 + 128);
    d[i * 4 + 1] = Math.round((sz[i] / maxS) * 127 + 128);
    d[i * 4 + 2] = Math.round(((hh[i] - hMin) / (hMax - hMin)) * 255);
    d[i * 4 + 3] = 255;
  }
  waveData = d;
  return d;
}

function waveTexture(scene: Scene): RawTexture {
  const name = 'tex:wild:waves';
  const had = scene.getTextureByName(name);
  if (had) return had as RawTexture;
  const data = wavePixels();
  const tex = RawTexture.CreateRGBATexture(data, 256, 256, scene, true, false, Texture.TRILINEAR_SAMPLINGMODE);
  tex.name = name;
  tex.wrapU = Texture.WRAP_ADDRESSMODE;
  tex.wrapV = Texture.WRAP_ADDRESSMODE;
  tex.anisotropicFilteringLevel = 4;
  selfHealUpload(scene, () => !!tex.getInternalTexture(), () => tex.update(data));
  return tex;
}

/** The sky the water reflects — shared by every water material in a scene. */
export class WaterSky {
  horizon = new Color3(0.69, 0.75, 0.8);
  zenith = new Color3(0.35, 0.53, 0.75);
  sunDir = new Vector3(0, -1, 0);
  sunColor = new Color3(1, 1, 1);
  night = 0;
  set(s: AtmosState): void {
    this.horizon.copyFrom(s.horizon);
    this.zenith.copyFrom(s.zenith);
    this.sunDir.copyFrom(s.sunDir);
    this.sunColor.copyFrom(s.sunColor).scaleInPlace(s.sunIntensity);
    this.night = s.night;
  }
}

export interface WaterTex {
  tiles: BaseTexture;
  waves: BaseTexture;
  height: BaseTexture;
}

export class WaterPlugin extends MaterialPluginBase {
  private readonly tex: WaterTex;
  private readonly mode: WaterMode;
  private readonly sky: WaterSky;
  private readonly t0 = performance.now();
  level = 0;
  /** River: speed m/s; sea: swash amplitude. */
  speed = 0.6;
  /** Deep and shallow body colours (gamma). */
  deep = new Color3(0.05, 0.13, 0.15);
  shallow = new Color3(0.14, 0.3, 0.28);
  /** Still water only: 0..1 frozen over (a lying snow freezes the pools). */
  ice = 0;
  /** The surface's reflectance looking straight down (Schlick F0). Still,
   *  dark water wants more than the sea's 0.025: a peat pool seen from the
   *  road was a black hole with no sky in it (census 10-17). */
  f0 = 0.025;
  /** Still water only (PLAN_CT2 R6): 1 = the RIVER's body - its depth curve and the light its silt scatters
   *  back up - on still, flat water (a moat, a leat, a pound): the user's moats read near-black beside the river. */
  riverLook = 0;
  constructor(material: Material, tex: WaterTex, mode: WaterMode, sky: WaterSky, private readonly hRect: [number, number, number, number]) {
    super(material, 'WildWater', 250, { WILDWATER: false, WATERMODE: 0 }, false);
    this.tex = tex;
    this.mode = mode;
    this.sky = sky;
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }
  override getClassName(): string {
    return 'WildWaterPlugin';
  }
  override isCompatible(l: ShaderLanguage): boolean {
    return l === ShaderLanguage.GLSL;
  }
  override isReadyForSubMesh(_d: MaterialDefines, _s: Scene, _e: AbstractEngine): boolean {
    return this.tex.tiles.isReady() && this.tex.waves.isReady() && this.tex.height.isReady();
  }
  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    defines['WILDWATER'] = true;
    defines['WATERMODE'] = this.mode;
    // A river reads its ribbon's own (across, along) coordinates; this
    // material has no texture of its own to make StandardMaterial bind them.
    if (this.mode === 1) (defines as unknown as { _needUVs: boolean })._needUVs = true;
  }
  override getSamplers(s: string[]): void {
    s.push('natTiles', 'wtWaves', 'wtHeight');
  }
  override getActiveTextures(a: BaseTexture[]): void {
    a.push(this.tex.tiles, this.tex.waves, this.tex.height);
  }
  override hasTexture(t: BaseTexture): boolean {
    return t === this.tex.tiles || t === this.tex.waves || t === this.tex.height;
  }
  override getUniforms(_l?: ShaderLanguage) {
    const names = ['wtRect', 'wtP', 'wtHorizon', 'wtZenith', 'wtSun', 'wtSunC', 'wtDeep', 'wtShallow', 'wtMisc'];
    const decl = names.map((n) => `uniform vec4 ${n};`).join('\n');
    return { ubo: names.map((name) => ({ name, size: 4, type: 'vec4' })), vertex: decl, fragment: decl };
  }
  override bindForSubMesh(ub: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    const t = ((performance.now() - this.t0) / 1000) % 3600;
    const S = this.sky;
    ub.updateFloat4('wtRect', this.hRect[0], this.hRect[1], this.hRect[2], this.hRect[3]);
    ub.updateFloat4('wtP', t, this.level, this.speed, S.night);
    ub.updateFloat4('wtHorizon', S.horizon.r, S.horizon.g, S.horizon.b, 1);
    ub.updateFloat4('wtZenith', S.zenith.r, S.zenith.g, S.zenith.b, 1);
    ub.updateFloat4('wtSun', -S.sunDir.x, -S.sunDir.y, -S.sunDir.z, 0);
    ub.updateFloat4('wtSunC', S.sunColor.r, S.sunColor.g, S.sunColor.b, 1);
    ub.updateFloat4('wtDeep', this.deep.r, this.deep.g, this.deep.b, 1);
    ub.updateFloat4('wtShallow', this.shallow.r, this.shallow.g, this.shallow.b, 1);
    ub.updateFloat4('wtMisc', this.mode === 2 ? this.ice : 0, this.f0, this.mode === 2 ? this.riverLook : 0, 0);
    ub.setTexture('natTiles', this.tex.tiles);
    ub.setTexture('wtWaves', this.tex.waves);
    ub.setTexture('wtHeight', this.tex.height);
  }
  override getCustomCode(shaderType: string, _l?: ShaderLanguage): Nullable<{ [p: string]: string }> {
    if (shaderType === 'vertex') {
      // The sea's swash: near the land its surface rises and falls, so the
      // waterline runs up a beach and back. Rivers and pools stay level.
      return {
        CUSTOM_VERTEX_DEFINITIONS: 'uniform sampler2D wtHeight;\nvarying float vWtSwash;\nvarying vec2 vWtUV;',
        CUSTOM_VERTEX_MAIN_END: '#ifdef UV1\n  vWtUV = uvUpdated;\n#else\n  vWtUV = vec2(0.0);\n#endif',
        CUSTOM_VERTEX_UPDATE_WORLDPOS: `
  vWtSwash = 0.0;
#if WATERMODE == 0
  {
    vec2 hUv = (worldPos.xz - wtRect.xy) * wtRect.zw;
    vec4 hS = textureLod(wtHeight, hUv, 0.0);
    float inMap = step(0.0, hUv.x) * step(hUv.x, 1.0) * step(0.0, hUv.y) * step(hUv.y, 1.0);
    float sd = hS.g;
    float near = inMap * (1.0 - smoothstep(6.0, 70.0, sd));
    float ph = sd * 0.16 + wtP.x * 0.55; // + : the swell comes IN (bug inbox 10-29: it ran out to sea)
    float sw = (0.5 + 0.5 * sin(ph)) * near;
    vWtSwash = sw;
    worldPos.y += (sw - 0.35) * wtP.z * near;
  }
#endif`,
      };
    }
    if (shaderType !== 'fragment') return null;
    const defs = `
uniform highp sampler2DArray natTiles;
uniform sampler2D wtWaves;
uniform sampler2D wtHeight;
varying float vWtSwash;
varying vec2 vWtUV;
${NAT_NOISE_GLSL}
vec2 wtSlope(vec2 uv) { return texture(wtWaves, uv).rg * 2.0 - 1.0; }`;
    const body = `
float wtAlpha = 1.0;
float wtFoam = 0.0;
float wtFres = 0.0;
vec3 wtRefl = vec3(0.0);
vec3 wtLift = vec3(0.0);
{
  vec3 P = vPositionW;
  float t = wtP.x;
  vec2 hUv = (P.xz - wtRect.xy) * wtRect.zw;
  vec4 hS = texture(wtHeight, hUv);
  float inMap = step(0.0, hUv.x) * step(hUv.x, 1.0) * step(0.0, hUv.y) * step(hUv.y, 1.0);
  float ground = mix(wtP.y - 40.0, hS.r, inMap);
  float depth = max(0.0, P.y - ground);
  vec3 V = normalize(vEyePosition.xyz - P);
  float dist = length(vEyePosition.xyz - P);
  vec2 s = vec2(0.0);
  float crest = 0.0;
#if WATERMODE == 0
  // the sea: three wave trains, the swell long and slow
  vec2 s1 = wtSlope(P.xz / 37.0 + vec2(t * 0.011, t * 0.004));
  vec2 s2 = wtSlope(vec2(P.x * 0.8 - P.z * 0.6, P.x * 0.6 + P.z * 0.8) / 13.0 - vec2(t * 0.021, -t * 0.013));
  vec2 s3 = wtSlope(P.xz / 4.3 + vec2(-t * 0.05, t * 0.037));
  s = s1 * 0.55 + s2 * 0.35 + s3 * 0.22 * clamp(1.0 - dist / 260.0, 0.0, 1.0);
  crest = texture(wtWaves, P.xz / 37.0 + vec2(t * 0.011, t * 0.004)).b;
#elif WATERMODE == 1
  // THE RIVER (S1 notes 10-18: it read as a flat striped tile). uv = (across, along) in
  // metres on the ribbon. Four things make it a river and not a tile:
  //  - the ripple field is DOMAIN-WARPED by slow noise, so no row ever repeats;
  //  - three layers of different periods and different speeds, each STRETCHED along the
  //    flow (the streaky look of fast water) and sliding over the one beneath it;
  //  - the middle runs faster than the banks (the thalweg), and the banks are calm;
  //  - the layers fade to the calm mean with distance, so nothing tiles at range.
  vec2 ruv = vWtUV;
  float rCalm = smoothstep(0.05, 1.8, depth);
  float rSpd = wtP.z * (0.3 + 0.7 * rCalm);
  vec2 rWarp = vec2(natNoise(vec2(ruv.x * 0.23 + 3.1, ruv.y * 0.07)), natNoise(vec2(ruv.x * 0.19 + 8.4, ruv.y * 0.09 + 5.3))) - 0.5;
  vec2 rq = ruv + rWarp * vec2(2.2, 5.0);
  vec2 s1 = wtSlope(vec2(rq.x / 8.3 + 0.13, (rq.y - t * rSpd * 0.8) / 15.7));
  vec2 s2 = wtSlope(vec2(rq.x / 3.7 + 0.61, (rq.y - t * rSpd * 1.15) / 6.1 + 0.27));
  vec2 s3 = wtSlope(vec2(rq.x / 1.6 + 0.37, (rq.y - t * rSpd * 1.6) / 2.7 + 0.71));
  float rFar = clamp(1.0 - dist / 170.0, 0.0, 1.0);
  float rVar = 0.65 + 0.7 * natNoise(vec2(ruv.x * 0.11 + 1.7, ruv.y * 0.05));
  s = (s1 * 0.5 + s2 * 0.4 + s3 * 0.26 * rFar) * rVar * (0.28 + 0.72 * rCalm) * 0.55;
  // slopes were measured (across, along) in the tile; the ribbon's own axes
  crest = texture(wtWaves, vec2(rq.x / 3.7 + 0.61, (rq.y - t * rSpd * 1.15) / 6.1 + 0.27)).b;
  // the world axes the normal wants: the ribbon's flow tangent rides the vertex normal's xz
  vec2 rTan = vNormalW.xz / max(length(vNormalW.xz), 1e-4);
  s = rTan * s.y + vec2(-rTan.y, rTan.x) * s.x;
#else
  // still water: a breath of wind
  vec2 s1 = wtSlope(P.xz / 9.0 + vec2(t * 0.006, t * 0.003));
  vec2 s2 = wtSlope(P.xz / 2.9 - vec2(t * 0.011, -t * 0.008));
  s = (s1 * 0.5 + s2 * 0.3) * 0.25;
#endif
  // the riffle: shallow running water breaks white over the stones
  float shallowK = 1.0 - smoothstep(0.04, 0.28, depth);
#if WATERMODE == 1
  // foam is STREAKED along the flow (noise stretched ~8:1 downstream and warped), never a speckle
  vec2 fq = vec2(vWtUV.x, vWtUV.y - t * wtP.z * (0.35 + 0.65 * rCalm)) + (vec2(natNoise(vWtUV * 0.3 + 2.0), natNoise(vWtUV * 0.3 + 9.0)) - 0.5) * 1.6;
  float streak = natNoise(vec2(fq.x * 2.6, fq.y * 0.32)) * 0.65 + natNoise(vec2(fq.x * 7.0 + 3.0, fq.y * 0.9)) * 0.45;
  float rif = shallowK * smoothstep(0.5, 0.8, streak);
  // round a rock in the stream: a white collar, and the wake streaming off it downstream
  float rkD = mix(30.0, hS.b, inMap);
  float rkCollar = 1.0 - smoothstep(0.1, 0.9 + 0.5 * streak, rkD);
  float rkWake = (1.0 - smoothstep(0.6, 5.0, rkD)) * smoothstep(0.52, 0.78, streak) * 0.7;
  s *= 1.0 + 2.2 * shallowK + 1.2 * rkCollar;
  wtFoam = max(wtFoam, max(rif * 0.8, max(rkCollar * 0.9, rkWake)));
  // the very edge: a thin broken lace where the water meets the bank
  wtFoam = max(wtFoam, (1.0 - smoothstep(0.0, 0.1, depth)) * smoothstep(0.35, 0.7, streak) * 0.5);
#endif
  vec3 N = normalize(vec3(-s.x, 1.0, -s.y));
  normalW = normalize(mix(N, vec3(0.0, 1.0, 0.0), clamp(dist / 1400.0, 0.0, 0.85)));
  // the body: clear and coloured by its bed in the shallows, dark when deep
  float deepK = smoothstep(0.4, 9.0, depth);
  // the depth the river's curves read: a moat, a leat or a pound in the river's look (wtMisc.z) at its served bed's
  // 1.5 m at the least - the host lays its sheet over its own cut, which the height texture does not always hold
  // (a town's moat read ~0 deep: pale mint and half see-through)
  float wtDug = mix(depth, max(depth, 1.5), wtMisc.z);
#if WATERMODE == 1
  // a river is a metre or two deep: its middle reads dark and the margins pale and clear
  deepK = smoothstep(0.15, 2.0, depth);
#elif WATERMODE == 2
  // (ct2-water) THE RIVER'S CURVE, exactly: the moat beside a river darkens with depth as the river does, so the two
  // can never read as two waters (round 4: the moat's own sooner curve made it a pale teal beside a dark river)
  deepK = mix(deepK, smoothstep(0.15, 2.0, wtDug), wtMisc.z);
#endif
  vec3 body = mix(wtShallow.rgb, wtDeep.rgb, deepK);
#if WATERMODE == 1
  // the water's own light: a river is silty and scatters the sky back up, so seen from
  // above it is a green-brown, not a black band (the lit diffuse alone left it black)
  wtLift = (body * 0.8 + wtHorizon.rgb * 0.05) * (1.0 - 0.9 * wtP.w);
#elif WATERMODE == 2
  // (R6) a moat in the river's look: the same light scattered back up, gone under ice
  wtLift = (body * 0.8 + wtHorizon.rgb * 0.05) * (1.0 - 0.9 * wtP.w) * wtMisc.z * (1.0 - wtMisc.x);
#endif
  // the sky in it
  vec3 R = reflect(-V, normalW);
  float ry = clamp(R.y, 0.0, 1.0);
  wtRefl = mix(wtHorizon.rgb, wtZenith.rgb, pow(ry, 0.6));
  float cosv = clamp(dot(V, normalW), 0.0, 1.0);
  wtFres = wtMisc.y + (1.0 - wtMisc.y) * pow(1.0 - cosv, 5.0);
  wtFres = clamp(wtFres * 1.15, 0.0, 0.9);
#if WATERMODE == 0
  // breakers roll in toward the shore and spend themselves in the surf
  float sd = mix(500.0, hS.g, inMap);
  float surf = 1.0 - smoothstep(8.0, 42.0, sd);
  float ph = sd * 0.16 + t * 0.55; // shoreward, as the swash above
  float wave = fract(ph / 6.2832 + 0.5);
  // the breaking crest: a ragged white line; behind it the spent foam in veins, fading
  float lace = natNoise(P.xz * 0.16 + vec2(t * 0.05, 0.0)) * 0.65 + natNoise(P.xz * 0.6 - t * 0.12) * 0.35;
  // veins of spent foam: ridges of a WARPED noise (an unwarped one draws cells)
  vec2 vw = P.xz * 0.3 + vec2(natNoise(P.xz * 0.07 + t * 0.02), natNoise(P.xz * 0.07 + 9.1 - t * 0.02)) * 3.0;
  float vein = (1.0 - abs(natNoise(vw + vec2(t * 0.04, -t * 0.03)) * 2.0 - 1.0)) * (0.55 + 0.45 * natNoise(P.xz * 0.05 + 2.0));
  vein *= 0.6 + 0.4 * natNoise(P.xz * 1.3 + t * 0.1);
  float crestL = smoothstep(0.88, 0.96, wave) * (1.0 - smoothstep(0.985, 1.0, wave));
  float spent = (1.0 - smoothstep(0.0, 0.55, wave)) * smoothstep(0.72, 0.92, vein);
  float band = (crestL * smoothstep(0.25, 0.55, lace) + spent * 0.75) * surf;
  wtFoam = max(wtFoam, band);
  // the swash's fringe: white lace where the water is thinnest
  float edge = 1.0 - smoothstep(0.0, 0.45 + 0.4 * vWtSwash, depth);
  wtFoam = max(wtFoam, edge * (0.55 + 0.45 * smoothstep(0.6, 0.85, vein)) * inMap);
  // every shore wears a white wash band where the swell meets it (wide enough
  // to reach out past a cliff face that stands proud of the heightmap)
  float contact = 1.0 - smoothstep(1.0, 7.0 + 6.0 * lace, sd);
  float surge = 0.5 + 0.5 * sin(t * 0.9 + sd * 0.35); // arrives at the shore
  wtFoam = max(wtFoam, contact * smoothstep(0.15, 0.5, lace * 0.7 + surge * 0.45) * inMap);
  // round the boulders at the foot: a white collar that swells as each wave arrives,
  // and the spent foam trailing off them
  float rd = mix(30.0, hS.b, inMap);
  float collar = 1.0 - smoothstep(0.2, 1.4 + 2.6 * lace * surge, rd);
  float trail = (1.0 - smoothstep(1.0, 7.0, rd)) * smoothstep(0.62, 0.86, vein);
  wtFoam = max(wtFoam, max(collar * (0.6 + 0.4 * surge), trail * 0.8));
  // deep water against rock: the cliff's foot churns in sheets and veins
  float churn = (1.0 - smoothstep(2.0, 26.0, sd)) * smoothstep(0.5, 4.0, depth) * inMap;
  float sheets = smoothstep(0.42, 0.68, natNoise(P.xz * 0.11 + vec2(t * 0.09, -t * 0.06)));
  wtFoam = max(wtFoam, churn * max(sheets * 0.8, smoothstep(0.6, 0.85, vein)));
  // a little white on the open sea's crests, far out
  wtFoam = max(wtFoam, smoothstep(0.93, 1.0, crest) * 0.25 * smoothstep(60.0, 200.0, sd));
#endif
  wtFoam = clamp(wtFoam, 0.0, 1.0);
  baseColor.rgb = mix(body, vec3(0.9, 0.92, 0.92), wtFoam);
  // clear shallows: the bed shows through
  wtAlpha = mix(clamp(0.18 + 0.82 * smoothstep(0.0, 2.6, depth) + wtFres * 0.6, 0.0, 1.0), 1.0, wtFoam);
#if WATERMODE == 2
  // a pool's own; in the river's look the river's (above), at the dug depth: its bed shows through as the river's does
  wtAlpha = mix(mix(clamp(0.45 + 0.55 * smoothstep(0.0, 0.8, depth), 0.0, 1.0), clamp(0.18 + 0.82 * smoothstep(0.0, 2.6, wtDug) + wtFres * 0.6, 0.0, 1.0), wtMisc.z), 1.0, wtFoam);
  // ICE: under a lying snow the pools freeze — grey-green ice, dull, with the
  // snow drifted across it in patches (a black pool in a white fen was a hole)
  float wtIce = wtMisc.x;
  if (wtIce > 0.001) {
    float iceN = natNoise(P.xz * 0.21) * 0.6 + natNoise(P.xz * 0.93 + 4.0) * 0.4;
    vec3 iceC = vec3(0.5, 0.57, 0.6) * (0.85 + 0.25 * natNoise(P.xz * 0.45 + 1.3));
    // cracks: thin dark lines of a warped noise's ridges
    float crk = 1.0 - smoothstep(0.0, 0.035, abs(natNoise(P.xz * 0.35 + vec2(natNoise(P.xz * 0.11), 0.0) * 2.0) - 0.5));
    iceC *= 1.0 - 0.25 * crk;
    float drift = smoothstep(0.42, 0.6, iceN + (wtIce - 0.6) * 0.7);
    iceC = mix(iceC, vec3(0.92, 0.94, 0.96), drift);
    baseColor.rgb = mix(baseColor.rgb, iceC, wtIce);
    normalW = normalize(mix(normalW, vec3(0.0, 1.0, 0.0), wtIce * 0.85));
    wtFres *= 1.0 - 0.6 * wtIce;
    wtAlpha = mix(wtAlpha, 1.0, wtIce);
  }
#endif
  // past the map, open sea: opaque
  wtAlpha = mix(1.0, wtAlpha, inMap);
}`;
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: defs,
      CUSTOM_FRAGMENT_UPDATE_DIFFUSE: body,
      CUSTOM_FRAGMENT_BEFORE_FOG: `
color.rgb = mix(color.rgb, wtRefl, wtFres * (1.0 - wtFoam));
color.rgb += wtLift * (1.0 - wtFoam);
color.a = wtAlpha;`,
    };
  }
}

export function waterMaterial(scene: Scene, name: string, tex: WaterTex, mode: WaterMode, sky: WaterSky, rect: [number, number, number, number]): { mat: StandardMaterial; plugin: WaterPlugin } {
  const m = new StandardMaterial(name, scene, true);
  m.diffuseColor = new Color3(0.55, 0.55, 0.55);
  m.specularColor = new Color3(0.9, 0.9, 0.85);
  m.specularPower = mode === 2 ? 220 : 160;
  m.ambientColor = Color3.White();
  pinGlslLights(m, scene); // 8, or 7 on WebGPU's 12-buffer limit (gpuGate)
  m.transparencyMode = BMaterial.MATERIAL_ALPHABLEND;
  m.backFaceCulling = false;
  const plugin = new WaterPlugin(m, tex, mode, sky, rect);
  return { mat: m, plugin };
}

// ---------------------------------------------------------------------------
// The sea's shore distance (for the height texture's G)
// ---------------------------------------------------------------------------

/**
 * Distance (metres) from each heightmap sample to the nearest land at the sea
 * level, positive out at sea, 0 on land. Two-pass chamfer (3-4) transform.
 */
export function seaShoreDistance(terrain: WildTerrain, sea: number): Float32Array {
  const W = terrain.W;
  const H = terrain.H;
  const d = terrain.hf.data;
  const INF = 1e6;
  const D = new Float32Array(W * H);
  for (let i = 0; i < W * H; i++) D[i] = d[i] >= sea ? 0 : INF;
  const a = 1;
  const b = Math.SQRT2;
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const i = y * W + x;
      let v = D[i];
      if (v === 0) continue;
      if (x > 0) v = Math.min(v, D[i - 1] + a);
      if (y > 0) {
        v = Math.min(v, D[i - W] + a);
        if (x > 0) v = Math.min(v, D[i - W - 1] + b);
        if (x < W - 1) v = Math.min(v, D[i - W + 1] + b);
      }
      D[i] = v;
    }
  }
  for (let y = H - 1; y >= 0; y--) {
    for (let x = W - 1; x >= 0; x--) {
      const i = y * W + x;
      let v = D[i];
      if (v === 0) continue;
      if (x < W - 1) v = Math.min(v, D[i + 1] + a);
      if (y < H - 1) {
        v = Math.min(v, D[i + W] + a);
        if (x < W - 1) v = Math.min(v, D[i + W + 1] + b);
        if (x > 0) v = Math.min(v, D[i + W - 1] + b);
      }
      D[i] = v;
    }
  }
  const cell = terrain.frame.cell;
  for (let i = 0; i < W * H; i++) D[i] = Math.min(600, D[i] * cell);
  return D;
}

// ---------------------------------------------------------------------------
// Meshes
// ---------------------------------------------------------------------------

/**
 * The grid samples the OPEN sea reaches: below `level` and joined to the map's
 * edge, then widened by `reach` metres so the swash still runs up a beach.
 * A basin below the sea's level that the sea cannot reach (an inland lake's
 * bed) is left out (bug inbox 10-29: the sea plane showed through a small
 * lake, rising and falling with the swash).
 */
function openSeaMask(terrain: WildTerrain, level: number, reach: number): Uint8Array {
  const W = terrain.W;
  const H = terrain.H;
  const d = terrain.hf.data;
  const dist = new Int32Array(W * H).fill(-1);
  const q: number[] = [];
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      if (x > 0 && y > 0 && x < W - 1 && y < H - 1) continue;
      const i = y * W + x;
      if (d[i] < level) { dist[i] = 0; q.push(i); }
    }
  }
  // No sea on the map's edge to start from (a coast the map cuts short of the
  // water): leave every sample open, as before this mask.
  if (!q.length) return new Uint8Array(W * H).fill(1);
  const steps = Math.ceil(reach / terrain.frame.cell);
  for (let h = 0; h < q.length; h++) {
    const i = q[h];
    const x = i % W;
    const y = (i - x) / W;
    const n = [x > 0 ? i - 1 : -1, x < W - 1 ? i + 1 : -1, y > 0 ? i - W : -1, y < H - 1 ? i + W : -1];
    for (const j of n) {
      if (j < 0 || dist[j] >= 0) continue;
      // through the sea at any distance; onto the land only `steps` cells
      if (d[j] < level && dist[i] === 0) dist[j] = 0;
      else if (dist[i] < steps) dist[j] = dist[i] + 1;
      else continue;
      q.push(j);
    }
  }
  const out = new Uint8Array(W * H);
  for (let i = 0; i < W * H; i++) out[i] = dist[i] >= 0 ? 1 : 0;
  return out;
}

/** A flat grid, fine (4 m) over the map and spreading out to `far`. */
function seaMesh(scene: Scene, terrain: WildTerrain, level: number, far: number): Mesh {
  const coords = (lo: number, hi: number): number[] => {
    const out: number[] = [];
    for (let x = lo; x < hi; x += 4) out.push(x);
    out.push(hi);
    let s = 6;
    let x = hi;
    const right: number[] = [];
    while (x < hi + far) {
      x += s;
      right.push(x);
      s *= 1.25;
    }
    s = 6;
    x = lo;
    const left: number[] = [];
    while (x > lo - far) {
      x -= s;
      left.push(x);
      s *= 1.25;
    }
    return [...left.reverse(), ...out, ...right];
  };
  const xs = coords(terrain.x0 - 20, terrain.x1 + 20);
  const zs = coords(terrain.z0 - 20, terrain.z1 + 20);
  const NX = xs.length;
  const pos: number[] = [];
  const nrm: number[] = [];
  const idx: number[] = [];
  const keep = new Int32Array(NX * zs.length).fill(-1);
  const open = openSeaMask(terrain, level, 30);
  const openAt = (x: number, z: number): boolean => {
    const gi = Math.min(terrain.W - 1, Math.max(0, Math.round((x - terrain.x0) / terrain.frame.cell)));
    const gj = Math.min(terrain.H - 1, Math.max(0, Math.round((z - terrain.z0) / terrain.frame.cell)));
    return open[gj * terrain.W + gi] === 1;
  };
  // skip vertices far under high land (they can never show)
  const vert = (a: number, b: number): number => {
    const k = b * NX + a;
    if (keep[k] >= 0) return keep[k];
    keep[k] = pos.length / 3;
    pos.push(xs[a], level, zs[b]);
    nrm.push(0, 1, 0);
    return keep[k];
  };
  for (let b = 0; b + 1 < zs.length; b++) {
    for (let a = 0; a + 1 < NX; a++) {
      const cx = (xs[a] + xs[a + 1]) / 2;
      const cz = (zs[b] + zs[b + 1]) / 2;
      const w = xs[a + 1] - xs[a];
      if (terrain.onMap(cx, cz) && w <= 4.01) {
        // a cell whose every corner is 6 m above the sea is land: skip it
        const hmin = Math.min(terrain.heightAt(xs[a], zs[b]), terrain.heightAt(xs[a + 1], zs[b]), terrain.heightAt(xs[a], zs[b + 1]), terrain.heightAt(xs[a + 1], zs[b + 1]));
        if (hmin > level + 6) continue;
        // a basin the open sea never reaches (a lake's bed) gets no sea
        if (!openAt(cx, cz) && !openAt(xs[a], zs[b]) && !openAt(xs[a + 1], zs[b + 1])) continue;
      }
      const q = vert(a, b);
      const r = vert(a + 1, b);
      const s = vert(a, b + 1);
      const t = vert(a + 1, b + 1);
      idx.push(q, r, s, r, t, s);
    }
  }
  const m = new Mesh('wild:sea', scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.indices = pos.length / 3 > 65535 ? new Uint32Array(idx) : idx;
  vd.applyToMesh(m);
  m.isPickable = false;
  return m;
}

/** A river's ribbon: u across (metres from the centre line), v along (metres). */
function riverMesh(scene: Scene, w: WildWater, terrain: WildTerrain, far?: FarRiver): Mesh | null {
  // (R6) a river that leaves the map is drawn on to the horizon along its far reaches (terrain.carryRivers)
  const line = far ? far.line : w.line;
  if (!line || line.length < 2) return null;
  // smooth and resample the line every 2 m (and, PLAN_CT2 R1, a castle river's per-vertex levels with it);
  // off the map coarser as it goes out (R6), to 30 m
  const lv = far ? far.levels : w.levels && w.levels.length === line.length ? w.levels : null;
  const offMap = (x: number, z: number): number => {
    const cx = Math.min(terrain.x1, Math.max(terrain.x0, x));
    const cz = Math.min(terrain.z1, Math.max(terrain.z0, z));
    return Math.hypot(x - cx, z - cz);
  };
  const pts: XZ[] = [];
  const lvs: number[] = [];
  for (let i = 0; i + 1 < line.length; i++) {
    const [ax, az] = line[i];
    const [bx, bz] = line[i + 1];
    const L = Math.hypot(bx - ax, bz - az);
    const n = Math.max(1, Math.ceil(L / Math.min(30, 2 + offMap((ax + bx) / 2, (az + bz) / 2) * 0.05)));
    for (let k = 0; k < n; k++) {
      pts.push([ax + ((bx - ax) * k) / n, az + ((bz - az) * k) / n]);
      if (lv) lvs.push(lv[i] + ((lv[i + 1] - lv[i]) * k) / n);
    }
  }
  pts.push(line[line.length - 1]);
  if (lv) lvs.push(lv[lv.length - 1]);
  const levelAt = (i: number): number => (lv ? lvs[i] : w.level);
  const half = (w.width ?? 4) / 2 + 3; // over the banks: the ground cuts the edge
  const pos: number[] = [];
  const nrm: number[] = [];
  const uv: number[] = [];
  const idx: number[] = [];
  let along = 0;
  const across = 5;
  // flow sense: the line runs with the flow unless `flow` disagrees
  let sign = 1;
  if (w.flow) {
    const dx = pts[pts.length - 1][0] - pts[0][0];
    const dz = pts[pts.length - 1][1] - pts[0][1];
    if (dx * w.flow[0] + dz * w.flow[1] < 0) sign = -1;
  }
  // THE SURFACE FOLLOWS ITS CHANNEL. The server gives a river ONE level, which
  // is right for a river in its floodplain but not for a stream running down
  // across a beach to the sea (a stream mouth) or a creek draining a salt
  // marsh: there the ground falls below the level and a flat ribbon would
  // hang over the sand as a slab of deep water. So at each station the water
  // stands no higher than its lower bank (it cannot be held above that) and
  // no lower than a hand over its bed; in a true channel that is the level.
  const tang = pts.map((_p, i) => {
    const a = pts[Math.max(0, i - 1)];
    const b = pts[Math.min(pts.length - 1, i + 1)];
    const l = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
    return [(b[0] - a[0]) / l, (b[1] - a[1]) / l] as XZ;
  });
  const bankOff = (w.width ?? 4) / 2 + 1.5;
  const surf0 = pts.map((p, i): number => {
    const [tx, tz] = tang[i];
    if (!terrain.onMap(p[0], p[1])) return levelAt(i);
    const bed = terrain.heightAt(p[0], p[1]);
    // (E2b) a flowing moat's mouth: that side's bank is the cut, under the water; the far bank holds it alone
    const side = (sx: number, sz: number): number =>
      (w.mouths ?? []).some((m) => Math.hypot(sx - m.x, sz - m.z) < m.r) ? Infinity : terrain.heightAt(sx, sz);
    const bank = Math.min(side(p[0] - tz * bankOff, p[1] + tx * bankOff), side(p[0] + tz * bankOff, p[1] - tx * bankOff));
    return Math.max(Math.min(levelAt(i), bank - 0.05), bed + 0.06);
  });
  // (R6) off the map the water lies a hand over the far ring as it is meshed (its cells grow to 260 m: between
  // two corners on the river's floor the drawn land can stand a little over farHeight's channel)
  const over = (i: number): number => (terrain.onMap(pts[i][0], pts[i][1]) ? -Infinity : terrain.surfaceAt(pts[i][0], pts[i][1]) + 0.1);
  // smoothed along the line, so the surface steps down as a slope, not stairs
  const surf = surf0.map((_, i) => {
    let acc = 0;
    let n = 0;
    for (let k = Math.max(0, i - 3); k <= Math.min(surf0.length - 1, i + 3); k++) {
      acc += surf0[k];
      n++;
    }
    return Math.max(acc / n, over(i));
  });
  for (let i = 0; i < pts.length; i++) {
    const p = pts[i];
    const [tx, tz] = tang[i];
    if (i > 0) along += Math.hypot(p[0] - pts[i - 1][0], p[1] - pts[i - 1][1]);
    // (R6) a far reach a little broader as it goes, so it does not thin to a flicker under the fog
    const hw = half + offMap(p[0], p[1]) * 0.006;
    for (let k = 0; k <= across; k++) {
      const u = (k / across) * 2 - 1;
      pos.push(p[0] - tz * u * hw, surf[i], p[1] + tx * u * hw);
      // the flow tangent rides the normal's xz (the fragment reads it back as the ripples' axis)
      nrm.push(tx * sign * 0.6, 0.8, tz * sign * 0.6);
      uv.push(u * hw * sign, along * sign);
    }
  }
  const row = across + 1;
  for (let i = 0; i + 1 < pts.length; i++) {
    for (let k = 0; k < across; k++) {
      const q = i * row + k;
      const r = q + 1;
      const s = q + row;
      const t = s + 1;
      idx.push(q, r, s, r, t, s);
    }
  }
  const m = new Mesh('wild:river', scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.uvs = uv;
  vd.indices = pos.length / 3 > 65535 ? new Uint32Array(idx) : idx;
  vd.applyToMesh(m);
  m.isPickable = false;
  return m;
}

/** A still body: a 2 m grid over its outline (the ground cuts the true edge). */
function stillMesh(scene: Scene, w: WildWater, terrain: WildTerrain): Mesh | null {
  const poly = w.poly;
  if (!poly || poly.length < 3) return null;
  let x0 = Infinity;
  let x1 = -Infinity;
  let z0 = Infinity;
  let z1 = -Infinity;
  for (const [x, z] of poly) {
    x0 = Math.min(x0, x - 4);
    x1 = Math.max(x1, x + 4);
    z0 = Math.min(z0, z - 4);
    z1 = Math.max(z1, z + 4);
  }
  const step = 2;
  const nx = Math.ceil((x1 - x0) / step);
  const nz = Math.ceil((z1 - z0) / step);
  const pos: number[] = [];
  const nrm: number[] = [];
  const idx: number[] = [];
  const vid = new Int32Array((nx + 1) * (nz + 1)).fill(-1);
  const vert = (i: number, j: number) => {
    const k = j * (nx + 1) + i;
    if (vid[k] < 0) {
      vid[k] = pos.length / 3;
      pos.push(x0 + i * step, w.level, z0 + j * step);
      nrm.push(0, 1, 0);
    }
    return vid[k];
  };
  for (let j = 0; j < nz; j++) {
    for (let i = 0; i < nx; i++) {
      const cx = x0 + (i + 0.5) * step;
      const cz = z0 + (j + 0.5) * step;
      if (!insidePoly(cx, cz, poly) && distToPoly(cx, cz, poly) > 3) continue;
      if (terrain.heightAt(cx, cz) > w.level + 2) continue;
      const q = vert(i, j);
      const r = vert(i + 1, j);
      const s = vert(i, j + 1);
      const t = vert(i + 1, j + 1);
      idx.push(q, r, s, r, t, s);
    }
  }
  if (!idx.length) return null;
  const m = new Mesh(`wild:${w.kind}`, scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.indices = idx;
  vd.applyToMesh(m);
  m.isPickable = false;
  return m;
}

function distToPoly(x: number, z: number, poly: readonly XZ[]): number {
  let d = Infinity;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [ax, az] = poly[j];
    const [bx, bz] = poly[i];
    const ex = bx - ax;
    const ez = bz - az;
    const l2 = ex * ex + ez * ez || 1;
    let t = ((x - ax) * ex + (z - az) * ez) / l2;
    t = t < 0 ? 0 : t > 1 ? 1 : t;
    d = Math.min(d, Math.hypot(x - ax - ex * t, z - az - ez * t));
  }
  return d;
}

// ---------------------------------------------------------------------------
// The whole of a place's water
// ---------------------------------------------------------------------------

export interface WildWaterSet {
  meshes: Mesh[];
  materials: StandardMaterial[];
  sky: WaterSky;
  waterAt(x: number, z: number): { kind: string; level: number } | null;
  setSky(s: AtmosState): void;
  /** 0..1 lying snow: still water freezes under it (rivers and the sea do not). */
  setSnow(cover: number): void;
  /** A still water's material for a surface the host meshes itself (a castle's moat, PLAN_WILD W2):
   *  a lake's look at `level`, lit by this sky and frozen by this snow. */
  still(level: number): StandardMaterial;
  /** What the water was built from, for a set-piece's own water (a salt pan's brine). */
  tex: WaterTex;
  hRect: [number, number, number, number];
  dispose(): void;
}

/** How frozen still water is under a lying snow of `cover`. */
export const iceOf = (cover: number): number => {
  const t = Math.min(1, Math.max(0, (cover - 0.3) / 0.35));
  return t * t * (3 - 2 * t);
};

/**
 * (ct2-water) THE ONE WATER of a river and of the still water a host lays in its own cut (a moat, a leat, a pound):
 * its body colours, its sky sheen and (in the shader) the light its silt gives back, its depth curve and its
 * clearness - set here once, for both, so the moat and the river beside it can never differ. The DARKER water (user,
 * round 4: "yes the darker water, but if there is a river, they should match"): round 3's moat, a deep green-black;
 * round 4's paler silt body (0.11, 0.18, 0.14 / 0.26, 0.31, 0.22) made a moat, opaque, a pale teal beside the dark
 * stream, and a wide river (Woldstead) the same teal. The silt's light (wtLift) keeps a wide river off a black band
 * (S1 notes 10-18).
 */
function riverWater(p: WaterPlugin): void {
  p.deep = new Color3(0.05, 0.09, 0.09);
  p.shallow = new Color3(0.14, 0.2, 0.16);
  p.f0 = 0.06;
}

export function buildWater(
  scene: Scene, L: WildLayout, terrain: WildTerrain, height: BaseTexture, hRect: [number, number, number, number],
  far?: Map<WildWater, FarRiver>,
): WildWaterSet {
  const sky = new WaterSky();
  const tex: WaterTex = { tiles: natureTileTexture(scene), waves: waveTexture(scene), height };
  const meshes: Mesh[] = [];
  const materials: StandardMaterial[] = [];
  const stills: WaterPlugin[] = [];
  let ice = 0;
  // `sea_level` is the level of whatever open water the map has, a LAKE's too
  // (the shore, the nav and the trees read it as such). Only a sea gets the
  // 3.6 km ocean: a lake's level once conjured one, surf and all, beside the
  // lake's own still mesh (Argon review 10-17).
  const lake = L.water.some((w) => w.kind === 'lake');
  const sea = L.water.find((w) => w.kind === 'sea') ?? (L.sea_level !== null && !lake ? { kind: 'sea' as const, level: L.sea_level, poly: null, line: null, width: null, flow: null } : null);
  if (sea) {
    const { mat, plugin } = waterMaterial(scene, 'mat:wild:sea', tex, 0, sky, hRect);
    plugin.level = sea.level;
    plugin.speed = 0.45;
    plugin.deep = new Color3(0.04, 0.12, 0.15);
    plugin.shallow = new Color3(0.13, 0.33, 0.31);
    const m = seaMesh(scene, terrain, sea.level, 3600);
    m.material = mat;
    meshes.push(m);
    materials.push(mat);
  }
  for (const w of L.water) {
    if (w.kind === 'sea') continue;
    if (w.kind === 'river') {
      const m = riverMesh(scene, w, terrain, far?.get(w));
      if (!m) continue;
      const { mat, plugin } = waterMaterial(scene, `mat:wild:river:${meshes.length}`, tex, 1, sky, hRect);
      plugin.level = w.level;
      plugin.speed = 0.7;
      riverWater(plugin);
      m.material = mat;
      meshes.push(m);
      materials.push(mat);
    } else {
      const m = stillMesh(scene, w, terrain);
      if (!m) continue;
      const { mat, plugin } = waterMaterial(scene, `mat:wild:still:${meshes.length}`, tex, 2, sky, hRect);
      plugin.level = w.level;
      // a fen pool is peat-stained, tea-brown; a lake or a lagoon a deeper, clearer green.
      // A fen pool from above (S1b): the old brown-black body with a 10% sky in it read
      // as a black hole from any height; peat water is the colour of strong tea and,
      // dead still, holds a good deal of the sky even looking down into it.
      plugin.deep = w.kind === 'fen' ? new Color3(0.15, 0.105, 0.06) : new Color3(0.05, 0.09, 0.09);
      plugin.shallow = w.kind === 'fen' ? new Color3(0.27, 0.2, 0.115) : new Color3(0.14, 0.2, 0.16);
      plugin.f0 = w.kind === 'fen' ? 0.27 : 0.045;
      stills.push(plugin);
      m.material = mat;
      meshes.push(m);
      materials.push(mat);
    }
  }
  const waterAt = (x: number, z: number): { kind: string; level: number } | null => {
    const g = terrain.heightAt(x, z);
    for (const w of L.water) {
      if (w.kind === 'sea') continue;
      // (R1) a falling river (a castle's runs ~10 m down its 640 m): the level of its nearest vertex
      if (w.levels && w.line && w.width) {
        const lvl = lineDist(x, z, w.line) <= w.width / 2 + 2 ? waterLevelAt(w, x, z) : -Infinity;
        if (g < lvl) return { kind: w.kind, level: lvl };
        continue;
      }
      if (g >= w.level) continue;
      if (w.line && w.width && lineDist(x, z, w.line) <= w.width / 2 + 2) return { kind: w.kind, level: w.level };
      if (w.poly && w.poly.length > 2 && insidePoly(x, z, w.poly)) return { kind: w.kind, level: w.level };
    }
    if (sea && g < sea.level) return { kind: 'sea', level: sea.level };
    return null;
  };
  return {
    meshes,
    materials,
    sky,
    waterAt,
    setSky: (s) => sky.set(s),
    setSnow(cover: number) {
      const k = iceOf(cover);
      ice = k;
      for (const p of stills) p.ice = k;
    },
    still(level: number) {
      const { mat, plugin } = waterMaterial(scene, `mat:wild:still:${materials.length}`, tex, 2, sky, hRect);
      plugin.level = level;
      // (PLAN_CT2 R6) THE RIVER'S WATER, still: the one look (riverWater), its curves in the shader (riverLook)
      riverWater(plugin);
      plugin.riverLook = 1;
      mat.specularPower = 160;
      plugin.ice = ice;
      stills.push(plugin);
      materials.push(mat);
      return mat;
    },
    tex,
    hRect,
    dispose() {
      for (const m of meshes) m.dispose();
      for (const m of materials) m.dispose();
    },
  };
}
