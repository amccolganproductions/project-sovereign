import type { AbstractEngine, AbstractMesh, BaseTexture, Material, MaterialDefines, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { MaterialPluginBase, RawTexture, ShaderLanguage, Texture } from '@babylonjs/core';
import { settings } from '../core/settings';
import { worldMinute } from '../core/timeBus';
import { SKY_CHANGE_EVENT, weatherStore } from '../core/weatherStore';
import type { OverworldPayload } from '../net/BackendAPI';
import type { TerrainRegion } from '../world/Heightfield';
import { atmosphereOf } from './atmosphere';
import { forcedLook } from './weather';

/**
 * CLOUD SHADOWS — overcast shown on the GROUND, not in the sky.
 *
 * The user's direction (2026-10-17): no drawn volumetric clouds. A drifting,
 * soft-edged pattern of shade lies on the land instead, and a grey day is a
 * day in which most of the ground is under it.
 *
 * ONE shared pattern, in world XZ, for every tier: value noise at three
 * octaves (no texture at all, so nothing is per-tier and no vertex attribute
 * is added: WebGPU allows eight vertex buffers and the thin-instanced sources
 * already bind seven). Each tier says how big a cloud is in ITS world units
 * (`period`: metres in a town, map units on a county map) and how fast it
 * drifts (`speed`); the wind direction is the server's, from the weather
 * store. The two shapes of use:
 *
 *  - LIGHT mode (settlement ground, the castle's backdrop, the wild ground
 *    and its far ring, the kit's walls and roofs, trees): the term scales
 *    `diffuseColor` at CUSTOM_FRAGMENT_BEFORE_LIGHTS. StandardMaterial
 *    composes `finalDiffuse = clamp(diffuseBase * diffuseColor + ambient) *
 *    albedo`, so the factor scales the lights (the sun and the hemispheric
 *    sky fill) and leaves `vAmbientColor` (scene.ambientColor, the house
 *    floor) alone: a shadowed face never goes black, it goes to the floor
 *    plus whatever fill the shade keeps. Verified against this Babylon's
 *    default.fragment in both GLSL and WGSL. The depth is held to ~half the
 *    lights so a shadowed meadow stays a meadow, never a dirt stain.
 *  - MAP mode (the world map and the county / road terrain, which see the
 *    sky from above and have no real sun): the coverage is SPATIAL, read
 *    from a small bilinear world-space field (`WeatherField`) built from the
 *    store's per-county weather and the fronts themselves, so a front reads
 *    as a dark drifting clump over its counties and feathers across borders.
 *    The shade multiplies the LAND colour, before the rivers, the realm fills
 *    and the border ink are laid on it: the ink stays crisp under a cloud.
 *    It is NEVER read through the nearest-county index raster
 *    (politicalPaint.ts), which would staircase along every border.
 *
 * Coverage -> look: clear (0) is no shadow; fair (0.2-0.45) is scattered
 * patches with fairly crisp edges and the deepest shade; overcast (0.7-0.9)
 * is most of the ground shaded with broad soft edges but a SHALLOWER shade
 * (the atmosphere's `cloudDress` already dims the whole day). After dark the
 * term fades out: there is no sun to shadow. With weather off, none of it.
 */

/** The cloud pattern in the shader (GLSL `cs*` / WGSL `cs*`). */
function noiseCode(wgsl: boolean): string {
  if (wgsl) {
    return `
fn csHash(p: vec2f) -> f32 {
  var p3: vec3f = fract(vec3f(p.x, p.y, p.x) * 0.1031);
  p3 = p3 + vec3f(dot(p3, p3.yzx + vec3f(33.33)));
  return fract((p3.x + p3.y) * p3.z);
}
fn csNoise(p: vec2f) -> f32 {
  let i: vec2f = floor(p);
  let f: vec2f = fract(p);
  let u: vec2f = f * f * (vec2f(3.0) - 2.0 * f);
  return mix(mix(csHash(i), csHash(i + vec2f(1.0, 0.0)), u.x), mix(csHash(i + vec2f(0.0, 1.0)), csHash(i + vec2f(1.0, 1.0)), u.x), u.y);
}
fn csClouds(q: vec2f) -> f32 {
  return csNoise(q) * 0.6 + csNoise(q * 2.03 + vec2f(5.3, 1.7)) * 0.28 + csNoise(q * 4.1 + vec2f(9.1, 3.2)) * 0.12;
}`;
  }
  return `
float csHash(vec2 p) {
  vec3 p3 = fract(vec3(p.x, p.y, p.x) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}
float csNoise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(csHash(i), csHash(i + vec2(1.0, 0.0)), u.x), mix(csHash(i + vec2(0.0, 1.0)), csHash(i + vec2(1.0, 1.0)), u.x), u.y);
}
float csClouds(vec2 q) {
  return csNoise(q) * 0.6 + csNoise(q * 2.03 + vec2(5.3, 1.7)) * 0.28 + csNoise(q * 4.1 + vec2(9.1, 3.2)) * 0.12;
}`;
}

/** The uniform names every cloud-dressed material declares (3 x vec4). */
export const CLOUD_UNIFORMS = ['cloudA', 'cloudB', 'cloudC'] as const;
/** The sampler a MAP-mode material also declares. */
export const CLOUD_FIELD_SAMPLER = 'cloudField';

export interface CloudCode {
  /** For CUSTOM_FRAGMENT_DEFINITIONS. */
  defs: string;
  /** LIGHT mode: for CUSTOM_FRAGMENT_BEFORE_LIGHTS. MAP mode: a block to
   *  paste into the albedo body where `aCol` (the land colour) and `aP`
   *  (world XZ) exist, before the rivers / paint / ink. */
  code: string;
}

/** The shader text for a mode and a language. */
export function cloudShadowCode(wgsl: boolean, mode: 'light' | 'map'): CloudCode {
  if (mode === 'light') {
    return {
      defs: noiseCode(wgsl),
      code: wgsl
        ? `
{
  let cA: vec4f = uniforms.cloudA;
  if (cA.w > 0.002) {
    let cN: f32 = csClouds(fragmentInputs.vPositionW.xz * cA.x + cA.yz);
    let cThr: f32 = mix(0.70, 0.30, uniforms.cloudB.x);
    let cSf: f32 = mix(0.05, 0.17, uniforms.cloudB.x);
    let cSh: f32 = smoothstep(cThr - cSf, cThr + cSf, cN) * smoothstep(0.02, 0.14, uniforms.cloudB.x);
    diffuseColor = diffuseColor * (vec3f(1.0) - cA.w * cSh * vec3f(1.05, 1.0, 0.8));
  }
}`
        : `
{
  vec4 cA = cloudA;
  if (cA.w > 0.002) {
    float cN = csClouds(vPositionW.xz * cA.x + cA.yz);
    float cThr = mix(0.70, 0.30, cloudB.x);
    float cSf = mix(0.05, 0.17, cloudB.x);
    float cSh = smoothstep(cThr - cSf, cThr + cSf, cN) * smoothstep(0.02, 0.14, cloudB.x);
    diffuseColor *= vec3(1.0) - cA.w * cSh * vec3(1.05, 1.0, 0.8);
  }
}`,
    };
  }
  // MAP mode: coverage from the bilinear field; fog as pale patches (cloudB.w).
  // `aLy` (lyingTerrainCode, declared before this) eases the shade over snow:
  // white ground under a cloud is still pale, not slate.
  return {
    defs: wgsl
      ? `var cloudFieldSampler: sampler;\nvar cloudField: texture_2d<f32>;\n${noiseCode(true)}`
      : `uniform sampler2D cloudField;\n${noiseCode(false)}`,
    code: wgsl
      ? `
{
  let cA: vec4f = uniforms.cloudA;
  let cF: vec4f = textureSample(cloudField, cloudFieldSampler, (aP - uniforms.cloudC.xy) * uniforms.cloudC.zw);
  let cC: f32 = cF.r;
  let cN: f32 = csClouds(aP * cA.x + cA.yz);
  let cThr: f32 = mix(0.78, 0.26, cC);
  let cSf: f32 = mix(0.06, 0.2, cC);
  let cSh: f32 = smoothstep(cThr - cSf, cThr + cSf, cN) * smoothstep(0.03, 0.2, cC);
  aCol = aCol * (vec3f(1.0) - cA.w * cSh * (1.0 - 0.65 * aLy) * vec3f(1.0, 0.97, 0.88));
  aCol = mix(aCol, vec3f(0.74, 0.76, 0.78), cF.g * uniforms.cloudB.w * 0.55);
}`
      : `
{
  vec4 cA = cloudA;
  vec4 cF = texture2D(cloudField, (aP - cloudC.xy) * cloudC.zw);
  float cC = cF.r;
  float cN = csClouds(aP * cA.x + cA.yz);
  float cThr = mix(0.78, 0.26, cC);
  float cSf = mix(0.06, 0.2, cC);
  float cSh = smoothstep(cThr - cSf, cThr + cSf, cN) * smoothstep(0.03, 0.2, cC);
  aCol *= vec3(1.0) - cA.w * cSh * (1.0 - 0.65 * aLy) * vec3(1.0, 0.97, 0.88);
  aCol = mix(aCol, vec3(0.74, 0.76, 0.78), cF.g * cloudB.w * 0.55);
}`,
  };
}

/**
 * LYING SNOW ON THE MAP TERRAIN (W4): raises the terrain's own snow biome by
 * the field's LYING channel. Folded into the terrain plugin's biome weights
 * (so the snow tile height-blends with its neighbours: a broken, patchy edge
 * that feathers across the field's bilinear gradient, never a stair along a
 * county border), BEFORE the land colour is composed, and so under the rivers,
 * the realm fills and the border ink, which are laid over `aCol` afterwards.
 * The baked peak snow stays (the two meet in the same weight: a peak that is
 * already snow stays snow). A dusting (the field's lying under ~0.04) does
 * nothing at all: no mould-like speckle.
 *
 * Declares `float aLy` (0..1: how much of the ground is laid under snow here),
 * used afterwards by the road and political-wash code. `aP` (world XZ), `aLA`
 * and `aLB` (the landcover weights, mutable) must exist; `coastB` is the
 * expression of the coast texel's packed shore channel (0 = open sea), so
 * the sea gets none. Map mode only (the field's sampler is declared).
 */
export function lyingTerrainCode(wgsl: boolean, coastB: string): string {
  return wgsl
    ? `
var aLy: f32 = 0.0;
{
  let sU: f32 = ${coastB} * 2.0 - 1.0;
  let sLand: f32 = smoothstep(-1.0, 1.0, sign(sU) * sU * sU * 128.0);
  let sF: vec4f = textureSample(cloudField, cloudFieldSampler, (aP - uniforms.cloudC.xy) * uniforms.cloudC.zw);
  aLy = smoothstep(0.04, 0.7, sF.b) * uniforms.cloudB.y * sLand;
  aLA = aLA * (1.0 - aLy);
  aLB = aLB * (1.0 - aLy);
  aLB.y = aLB.y + aLy;
}`
    : `
float aLy = 0.0;
{
  float sU = ${coastB} * 2.0 - 1.0;
  float sLand = smoothstep(-1.0, 1.0, sign(sU) * sU * sU * 128.0);
  vec4 sF = texture2D(cloudField, (aP - cloudC.xy) * cloudC.zw);
  aLy = smoothstep(0.04, 0.7, sF.b) * cloudB.y * sLand;
  aLA *= (1.0 - aLy);
  aLB *= (1.0 - aLy);
  aLB.y += aLy;
}`;
}

/** How one material reads the shared pattern. */
export interface CloudOpts {
  /** One cloud-cell, in this tier's world units (metres in a town; map units on a map). */
  period: number;
  /** Drift, world units per second, along the wind. */
  speed: number;
  mode: 'light' | 'map';
  /** MAP mode: the field the coverage is read from. */
  field?: WeatherField;
  /** MAP mode: also draw the field's fog as pale patches (the overworld only:
   *  other tiers have the real fog). */
  fogPatches?: boolean;
  /** Lie only on an outdoor picture (walls and roofs of a castle that is
   *  also shown as rooms). Grounds lie always: they are outside either way. */
  outdoorOnly?: boolean;
}

const MAP_DEPTH = 0.55;
/** The deepest a LIGHT-mode shade goes (fair weather); overcast is shallower. */
const LIGHT_DEPTH = 0.4;

/** Write the three uniforms. Cheap: a handful of multiplies, per draw. */
export function bindCloudShadow(ub: UniformBuffer, scene: Scene, o: CloudOpts, t0: number): void {
  const at = atmosphereOf(scene);
  const on = settings.current.weather;
  const night = at ? Math.min(1, at.state.night) : 0;
  const cover = on && at ? at.skyCover : 0;
  const p = 1 / o.period;
  const w = weatherStore.wind();
  const clock = (performance.now() - t0) / 1000;
  let depth = 0;
  if (on) {
    if (o.mode === 'map') {
      depth = MAP_DEPTH * (1 - 0.5 * night);
    } else if (cover > 0.02 && (!o.outdoorOnly || !at || at.outdoorView)) {
      // Fair weather casts the deepest shade; overcast spreads a shallower
      // one (the grey day is already dimmed by the atmosphere).
      const sm = Math.max(0, Math.min(1, (cover - 0.4) / 0.5));
      const k = sm * sm * (3 - 2 * sm);
      depth = LIGHT_DEPTH * (1 - 0.55 * k) * (1 - night);
    }
  }
  // The pattern slides DOWNWIND: sample coordinates move against the wind.
  const d = o.speed * clock * p;
  ub.updateFloat4('cloudA', p, -w[0] * d, -w[1] * d, depth);
  // .y: lying snow is drawn (the map terrain's snow layer, W4). Weather off:
  // no lying snow anywhere, so the field's LYING channel is ignored.
  ub.updateFloat4('cloudB', cover, o.mode === 'map' && on ? 1 : 0, 0, o.fogPatches && on ? 1 : 0);
  const r = o.field?.rect;
  ub.updateFloat4('cloudC', r ? r[0] : 0, r ? r[1] : 0, r ? r[2] : 0, r ? r[3] : 0);
}

// ---------------------------------------------------------------------------
// The weather field
// ---------------------------------------------------------------------------

const FIELD_W = 64;
const REBUILD_MS = 4000;

/**
 * A SMALL BILINEAR WORLD-SPACE WEATHER FIELD (RGBA8, ~64 x 36 over the map).
 *
 * R cloud cover, G fog, B lying snow (the map terrains' snow layer, the map
 * trees: lyingTerrainCode / lyingTrees.ts), A spare.
 * Built on the CPU from the store: every county's value is spread over the
 * ground round its centroid by a Gaussian kernel (so cover feathers across
 * borders, never steps at them), and each front adds its own soft clump at
 * its present position (advanced from the map's minute along its velocity),
 * so the picture moves between refreshes and a clump keeps its shape. Rebuilt
 * when the store changes and every few seconds for the drift.
 */
export class WeatherField {
  readonly tex: RawTexture;
  /** (origin x, origin z, 1/span x, 1/span z). */
  readonly rect: [number, number, number, number];
  private readonly data: Uint8Array;
  private readonly W: number;
  private readonly H: number;
  private readonly counties: { id: string; x: number; z: number }[];
  private readonly sigma: number;
  private readonly x0: number;
  private readonly z0: number;
  private readonly sx: number;
  private readonly sz: number;
  private dirty = true;
  private last = -1e9;
  private readonly onSky = (): void => {
    this.dirty = true;
  };

  constructor(scene: Scene, world: OverworldPayload, region: TerrainRegion) {
    this.x0 = region.minX;
    this.z0 = region.minZ;
    this.sx = Math.max(1, region.maxX - region.minX);
    this.sz = Math.max(1, region.maxZ - region.minZ);
    this.W = FIELD_W;
    this.H = Math.max(8, Math.min(96, Math.round((FIELD_W * this.sz) / this.sx)));
    this.rect = [this.x0, this.z0, 1 / this.sx, 1 / this.sz];
    this.counties = world.locations.filter((l) => l.type === 'County').map((l) => ({ id: l.id, x: l.x, z: l.y }));
    // The kernel reaches about half the county spacing.
    this.sigma = 0.5 * Math.sqrt((this.sx * this.sz) / Math.max(1, this.counties.length));
    this.data = new Uint8Array(this.W * this.H * 4);
    this.tex = RawTexture.CreateRGBATexture(this.data, this.W, this.H, scene, false, false, Texture.BILINEAR_SAMPLINGMODE);
    this.tex.name = 'tex:weather:field';
    this.tex.wrapU = Texture.CLAMP_ADDRESSMODE;
    this.tex.wrapV = Texture.CLAMP_ADDRESSMODE;
    window.addEventListener(SKY_CHANGE_EVENT, this.onSky);
    const obs = scene.onBeforeRenderObservable.add(() => {
      const now = performance.now();
      if (this.dirty || now - this.last > REBUILD_MS) {
        this.dirty = false;
        this.last = now;
        this.rebuild();
      }
    });
    scene.onDisposeObservable.addOnce(() => {
      window.removeEventListener(SKY_CHANGE_EVENT, this.onSky);
      scene.onBeforeRenderObservable.remove(obs);
      fields.delete(scene);
    });
    this.rebuild();
  }

  /** The texture as a BaseTexture, for samplers / readiness. */
  get texture(): BaseTexture {
    return this.tex;
  }

  private rebuild(): void {
    const { W, H, data } = this;
    const forced = forcedLook();
    if (forced) {
      // Look-dev: one sky over the whole map.
      const c = Math.round(forced.cover * 255);
      const f = Math.round(forced.fog * 255);
      const ly = Math.round(forced.lying * 255);
      for (let o = 0; o < data.length; o += 4) {
        data[o] = c;
        data[o + 1] = f;
        data[o + 2] = ly;
        data[o + 3] = 255;
      }
      this.tex.update(data);
      return;
    }
    const cells = weatherStore.allCells();
    const map = weatherStore.map();
    const nowMin = worldMinute();
    let dm = map && nowMin !== null ? nowMin - map.minute : 0;
    if (!(dm > 0 && dm < 240)) dm = 0;
    const frac = dm / 1440;
    const fronts = (map?.fronts ?? []).map((f) => ({
      x: f.x + f.vx * frac,
      z: f.y + f.vy * frac,
      r: Math.max(1, f.r),
      s: Math.max(0, Math.min(1, f.strength)),
    }));
    // Counties with a known cell, once.
    const pts: { x: number; z: number; cover: number; fog: number; lying: number }[] = [];
    for (const c of this.counties) {
      const cell = cells.get(c.id);
      if (cell) pts.push({ x: c.x, z: c.z, cover: cell.cover, fog: cell.fog, lying: cell.lying });
    }
    const inv2 = 1 / (2 * this.sigma * this.sigma);
    const cut2 = 9 * this.sigma * this.sigma;
    for (let j = 0; j < H; j++) {
      const z = this.z0 + ((j + 0.5) / H) * this.sz;
      for (let i = 0; i < W; i++) {
        const x = this.x0 + ((i + 0.5) / W) * this.sx;
        let den = 0;
        let cv = 0;
        let fg = 0;
        let ly = 0;
        for (const p of pts) {
          const dx = p.x - x;
          const dz = p.z - z;
          const d2 = dx * dx + dz * dz;
          if (d2 > cut2) continue;
          const w = Math.exp(-d2 * inv2);
          den += w;
          cv += w * p.cover;
          fg += w * p.fog;
          ly += w * p.lying;
        }
        if (den > 1e-6) {
          cv /= den;
          fg /= den;
          ly /= den;
        } else {
          cv = fg = ly = 0;
        }
        // Each front's own clump at its present place.
        for (const f of fronts) {
          const d = Math.hypot(f.x - x, f.z - z) / f.r;
          if (d > 1.2) continue;
          const t = Math.max(0, Math.min(1, (0.95 - d) / 0.5));
          const bump = t * t * (3 - 2 * t) * (0.55 + 0.4 * f.s);
          if (bump > cv) cv = bump;
        }
        const o = (j * W + i) * 4;
        data[o] = Math.round(Math.max(0, Math.min(1, cv)) * 255);
        data[o + 1] = Math.round(Math.max(0, Math.min(1, fg)) * 255);
        data[o + 2] = Math.round(Math.max(0, Math.min(1, ly)) * 255);
        data[o + 3] = 255;
      }
    }
    this.tex.update(data);
  }
}

const fields = new WeakMap<Scene, WeatherField>();

/** The scene's weather field (one per scene), built over the whole map. */
export function weatherFieldOf(scene: Scene, world: OverworldPayload, region: TerrainRegion): WeatherField {
  let f = fields.get(scene);
  if (!f) {
    f = new WeatherField(scene, world, region);
    fields.set(scene, f);
  }
  return f;
}

// ---------------------------------------------------------------------------
// A standalone plugin (walls, roofs, trees, the far ring)
// ---------------------------------------------------------------------------

/** What a settlement-scale ground (metres) uses. */
export const CLOUD_METRES = { period: 95, speed: 2.4 } as const;
/** What a county / road map (map units) uses. */
export const CLOUD_COUNTY = { period: 34, speed: 0.9 } as const;
/** What the whole-map atlas uses. */
export const CLOUD_ATLAS = { period: 70, speed: 1.6 } as const;

export class CloudShadowPlugin extends MaterialPluginBase {
  private readonly t0 = performance.now();

  constructor(material: Material, private readonly opts: CloudOpts) {
    super(material, 'CloudShadow', 500, { CLOUDSHADOW: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }

  override getClassName(): string {
    return 'CloudShadowPlugin';
  }

  override isCompatible(_l: ShaderLanguage): boolean {
    return true;
  }

  override isReadyForSubMesh(_d: MaterialDefines, _s: Scene, _e: AbstractEngine): boolean {
    return true;
  }

  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    defines['CLOUDSHADOW'] = true;
  }

  override getUniforms(_l?: ShaderLanguage) {
    return {
      ubo: CLOUD_UNIFORMS.map((name) => ({ name, size: 4, type: 'vec4' })),
      vertex: '',
      fragment: CLOUD_UNIFORMS.map((n) => `uniform vec4 ${n};`).join('\n'),
    };
  }

  override bindForSubMesh(ub: UniformBuffer, scene: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    bindCloudShadow(ub, scene, this.opts, this.t0);
  }

  override getCustomCode(shaderType: string, shaderLanguage?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'fragment') return null;
    const c = cloudShadowCode(shaderLanguage === ShaderLanguage.WGSL, 'light');
    return { CUSTOM_FRAGMENT_DEFINITIONS: c.defs, CUSTOM_FRAGMENT_BEFORE_LIGHTS: c.code };
  }
}

/** Dress a StandardMaterial with the cloud shade (idempotent per material). */
export function addCloudShadow(material: Material, opts: Partial<CloudOpts> = {}): CloudShadowPlugin {
  const had = material.pluginManager?.getPlugin('CloudShadow') as CloudShadowPlugin | null | undefined;
  if (had) return had;
  return new CloudShadowPlugin(material, { ...CLOUD_METRES, mode: 'light', ...opts });
}

/**
 * For the plugins that fold the term into their own code: the pieces to merge
 * into their uniform list, their samplers and their custom code. `t0` is the
 * plugin's own clock origin.
 */
export function cloudPluginParts(opts: CloudOpts): {
  uniforms: readonly string[];
  samplers: string[];
  textures: BaseTexture[];
} {
  return {
    uniforms: CLOUD_UNIFORMS,
    samplers: opts.mode === 'map' ? [CLOUD_FIELD_SAMPLER] : [],
    textures: opts.mode === 'map' && opts.field ? [opts.field.texture] : [],
  };
}
