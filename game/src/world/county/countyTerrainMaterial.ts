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
import { Color3, MaterialPluginBase, ShaderLanguage, StandardMaterial } from '@babylonjs/core';
import { TILE_BUMP, TILE_WORLD } from '../atlas/biomeTiles';
import { BIOME_LAYERS } from '../atlas/landcover';
import { ROUTE_FAR, ROUTE_NEAR } from '../atlas/routes';
import { ROUTE_LOOK } from '../atlas/terrainMaterial';
import type { TerrainRegion } from '../Heightfield';
import { DETAIL_BUMP, DETAIL_LAYERS, DETAIL_WORLD } from './detailTiles';
import type { DetailLayer } from './detailTiles';
import { COUNTY_BORDER_REACH, COUNTY_ROAD_HW, OTHER_BORDER_REACH } from './regionBake';
import { atmosphereOf } from '../../render/atmosphere';
import { CLOUD_COUNTY, CLOUD_UNIFORMS, bindCloudShadow, cloudShadowCode, lyingTerrainCode } from '../../render/cloudShadow';
import type { CloudCode, WeatherField } from '../../render/cloudShadow';

/**
 * THE COUNTY TERRAIN MATERIAL — the atlas terrain (atlas/terrainMaterial.ts)
 * seen closer: a StandardMaterial with a plugin (GLSL and WGSL), so the house
 * grade, the atmosphere's sun and sky, the fog and the cascaded shadows reach
 * it as they reach everything else.
 *
 * What it draws, per fragment, from world position alone (the mesh binds
 * position and normal only):
 *  1. the atlas's nine map-scale biome tiles, height-blended exactly as the
 *     atlas blends them, from the county-resolution landcover — so far off,
 *     the county IS the atlas;
 *  2. close in, FIELDS: a patchwork of parcels round the towns and villages
 *     (farm blocks of strip fields in several crop tones, furrowed, hedged,
 *     a hedgerow tree here and there), in place of the map-scale farmland;
 *  3. close in, the CLOSE TILES (detailTiles.ts) — grass, leaf litter,
 *     heather, scree, sand and shingle, reeds — as a modulation of the map's
 *     own colour, so the palette stays the atlas's and gains its grain; the
 *     map's ROCK on flat, low ground (a crag blob, a stony plateau) reads as
 *     STONY HEATH — turf and heather with stones breaking through, boulders
 *     standing on it (countyDressing.ts) — and keeps its scree for the slopes
 *     and the heights; far off it is the atlas's rock again;
 *  4. the ROADS (routes.ts's signed distances at the county's widths): the
 *     King's Road a pale metalled causeway with kerbs and trodden verges, the
 *     local roads earth tracks with two wheel ruts and a grass crown, the
 *     pass road in its warning tone;
 *  5. the RIVERS: water in its bed in the sea's own ramp, MOVING (a two-phase
 *     flow map along the river's own line, regionBake.ts `flow`), a shingle
 *     margin and a damp bank, shallows and broken water at the fords;
 *  6. the FOCUS county: the land beyond its border a little desaturated and
 *     dimmed, its border a crisp ink line (never across a town's or a
 *     castle's pad) with a soft gilt wash on its inner side; the other county
 *     borders faint;
 *  7. the lighting normal from the county-resolution normal map baked from
 *     the COMPOSITE heights (micro-relief and all), the rivers' ripple, and
 *     the tiles' relief on top;
 *  8. at the RIM of the baked region, the land fades into the sky's own clear
 *     colour (after the grade, as the sea's far edge does — water.ts), so the
 *     region never ends in a slab edge against the sky.
 *
 * SAMPLED TEXTURES (WebGPU allows 16 per stage):
 *   1 cLcA     landcover A (RGBA8, trilinear)  forest, farmland, heath, scrub
 *   2 cLcB     landcover B (RGBA8, trilinear)  rock, snow, sand, marsh
 *   3 cNorm    lighting normal x,z + signed shore distance + town pad (RGBA8)
 *   4 cRoute   kings, local, pass, river signed edge distances (RGBA8)
 *   5 cAux     focus-border vector, outside-focus, other border (RGBA8)
 *   6 cFlow    river flow direction, ford (RGBA8)
 *   7 cTiles   the nine map-scale biome tiles (RGBA8 2D ARRAY, aniso)
 *   8 cDetail  the nine close tiles (RGBA8 2D ARRAY, aniso)
 *   9 the cascaded shadow map (StandardMaterial's own, render/sunShadows.ts)
 * Nine of sixteen. No field is R32F (unfilterable on WebGPU): every
 * height-derived value is baked to 8-bit channels on the CPU. Every field is
 * encoded so a ZEROED texel reads as meadow, flat, no road, no river, no
 * border, inside the county (regionBake.ts).
 *
 * WGSL: every texture read inside a branch is a Grad read, and every
 * derivative is taken at the top level (uniform control flow).
 */

export interface CountyTerrainTextures {
  lcA: BaseTexture;
  lcB: BaseTexture;
  norm: BaseTexture;
  route: BaseTexture;
  aux: BaseTexture;
  flow: BaseTexture;
  tiles: BaseTexture;
  detail: BaseTexture;
}

export interface CountyTerrainParams {
  /** (origin x, origin z, 1/span x, 1/span z) of the field grid. */
  field: [number, number, number, number];
  /** Mean colour per map tile, and per close tile. */
  mean: [number, number, number][];
  dmean: [number, number, number][];
  /** The baked region: the land fades into the sky over its last `rimFade`. */
  ext: TerrainRegion;
  rimFade: number;
  /** The rim's corner radius (a rounded rectangle: rimInside). */
  rimRadius: number;
  /** The world-space weather field: the sky's cloud shade is read from it and
   *  laid on the land colour, under the roads, rivers and ink. Absent: none. */
  weather?: WeatherField;
}

/** Distance INSIDE the rounded rectangle `ext` (corner radius `r`) — the
 *  rim fade's measure, shared by the terrain, the sea and the woods. */
export function rimInside(ext: TerrainRegion, r: number, x: number, z: number): number {
  const hx = (ext.maxX - ext.minX) * 0.5 - r;
  const hz = (ext.maxZ - ext.minZ) * 0.5 - r;
  const qx = Math.abs(x - (ext.minX + ext.maxX) * 0.5) - hx;
  const qz = Math.abs(z - (ext.minZ + ext.maxZ) * 0.5) - hz;
  return r - Math.hypot(Math.max(qx, 0), Math.max(qz, 0)) - Math.min(Math.max(qx, qz), 0);
}

/** How the county paint looks. */
export const COUNTY_LOOK = {
  /** Beyond the focus county: how much darker, and how much greyer. */
  dim: 0.13,
  desat: 0.36,
  /** Border ink, its strength; the gilt wash on the county's side. */
  ink: new Color3(0.12, 0.085, 0.06),
  inkK: 0.9,
  gilt: new Color3(0.96, 0.84, 0.52),
  giltK: 0.22,
  /** Other county borders' ink strength. */
  otherK: 0.32,
  /** Close tiles: full strength nearer than `near`, gone by `far` (camera
   *  distance, map units), and their overall strength. */
  near: 38,
  far: 110,
  detail: 0.85,
  /** The field patchwork replaces the map-scale farmland nearer than this. */
  parcelNear: 85,
  parcelFar: 150,
  /** Past this the tiles' relief fades out. */
  bumpFade: 420,
};

/** The county's road and river colours (albedo-like, under the house grade). */
export const COUNTY_ROADS = {
  earth: [0.49, 0.41, 0.3],
  rut: [0.33, 0.27, 0.2],
  stone: [0.72, 0.67, 0.57],
  kerb: [0.5, 0.47, 0.41],
  verge: [0.62, 0.62, 0.43],
  pass: [0.6, 0.38, 0.28],
  shingle: [0.66, 0.62, 0.53],
};

/** Which close tile each biome takes (-1: none), and how strongly. */
const BIOME_DETAIL: Record<(typeof BIOME_LAYERS)[number], [DetailLayer | null, number]> = {
  meadow: ['grass', 1],
  forest: ['forestFloor', 1],
  farmland: ['grass', 0.55],
  heath: ['heath', 1],
  scrub: ['grass', 0.9],
  rock: ['scree', 1],
  snow: [null, 0],
  sand: ['sand', 1],
  marsh: ['marsh', 1],
};

const BLEND = { height: 0.55, band: 0.12 };
/** Where the map's rock reads as stony heath: flatter than steep0..steep1
 *  (the lighting normal's horizontal part), lower than low0..low1 (map
 *  units), nearer than far0..far1 (camera distance); and how much. */
const STONY = { steep0: 0.2, steep1: 0.42, low0: 13, low1: 18, far0: 220, far1: 420, k: 0.8 };
const VARIANT = BIOME_LAYERS.map((b) => b !== 'farmland');

const SAMPLERS2D = ['cLcA', 'cLcB', 'cNorm', 'cRoute', 'cAux', 'cFlow'] as const;
const SAMPLERS_ARR = ['cTiles', 'cDetail'] as const;

const UNIFORMS = [
  'cField',
  'cTileA',
  'cTileB',
  'cTileC',
  'cBumpA',
  'cBumpB',
  'cBumpC',
  'cDetA',
  'cDetB',
  'cDetC',
  'cDBumpA',
  'cDBumpB',
  'cDBumpC',
  'cDetK',
  'cParams',
  'cRouteK',
  'cRouteK2',
  'cFocus',
  'cInk',
  'cGilt',
  'cRim',
  'cRimK',
  'cSky',
  'cSkyFade',
  ...BIOME_LAYERS.map((_, i) => `cMean${i}`),
  ...DETAIL_LAYERS.map((_, i) => `cDMean${i}`),
];

class CountyTerrainPlugin extends MaterialPluginBase {
  private readonly tex: CountyTerrainTextures;
  private readonly params: CountyTerrainParams;
  private readonly scn: Scene;
  private readonly t0 = performance.now();

  constructor(material: Material, scene: Scene, tex: CountyTerrainTextures, params: CountyTerrainParams) {
    super(material, 'CountyTerrain', 230, { COUNTYTERRAIN: false }, false);
    this.scn = scene;
    this.tex = tex;
    this.params = params;
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }

  override getClassName(): string {
    return 'CountyTerrainPlugin';
  }

  override isCompatible(_shaderLanguage: ShaderLanguage): boolean {
    return true;
  }

  private all(): BaseTexture[] {
    const t = this.tex;
    return [t.lcA, t.lcB, t.norm, t.route, t.aux, t.flow, t.tiles, t.detail, ...(this.params.weather ? [this.params.weather.texture] : [])];
  }

  override isReadyForSubMesh(_defines: MaterialDefines, _scene: Scene, _engine: AbstractEngine): boolean {
    return this.all().every((t) => t.isReady());
  }

  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _scene: Scene, _mesh: AbstractMesh): void {
    defines['COUNTYTERRAIN'] = true;
  }

  override getSamplers(samplers: string[]): void {
    samplers.push(...SAMPLERS2D, ...SAMPLERS_ARR, ...(this.params.weather ? ['cloudField'] : []));
  }

  override getActiveTextures(activeTextures: BaseTexture[]): void {
    activeTextures.push(...this.all());
  }

  override hasTexture(texture: BaseTexture): boolean {
    return this.all().includes(texture);
  }

  override getUniforms(_shaderLanguage?: ShaderLanguage) {
    const names = this.params.weather ? [...UNIFORMS, ...CLOUD_UNIFORMS] : UNIFORMS;
    return {
      ubo: names.map((name) => ({ name, size: 4, type: 'vec4' })),
      vertex: '',
      fragment: names.map((n) => `uniform vec4 ${n};`).join('\n'),
    };
  }

  override bindForSubMesh(ub: UniformBuffer, _scene: Scene, _engine: AbstractEngine, _subMesh: SubMesh): void {
    const p = this.params;
    const L = COUNTY_LOOK;
    ub.updateFloat4('cField', ...p.field);
    const inv = BIOME_LAYERS.map((b) => 1 / TILE_WORLD[b]);
    const bump = BIOME_LAYERS.map((b) => TILE_BUMP[b]);
    ub.updateFloat4('cTileA', inv[0], inv[1], inv[2], inv[3]);
    ub.updateFloat4('cTileB', inv[4], inv[5], inv[6], inv[7]);
    ub.updateFloat4('cTileC', inv[8], 1 / 23, 1 / 61, L.bumpFade);
    ub.updateFloat4('cBumpA', bump[0], bump[1], bump[2], bump[3]);
    ub.updateFloat4('cBumpB', bump[4], bump[5], bump[6], bump[7]);
    ub.updateFloat4('cBumpC', bump[8], 0, 0, 0);
    const dinv = DETAIL_LAYERS.map((d) => 1 / DETAIL_WORLD[d]);
    const dbump = DETAIL_LAYERS.map((d) => DETAIL_BUMP[d]);
    const four = (a: number[], k: number): [number, number, number, number] => [a[k] ?? 0, a[k + 1] ?? 0, a[k + 2] ?? 0, a[k + 3] ?? 0];
    ub.updateFloat4('cDetA', ...four(dinv, 0));
    ub.updateFloat4('cDetB', ...four(dinv, 4));
    ub.updateFloat4('cDetC', ...four(dinv, 8));
    ub.updateFloat4('cDBumpA', ...four(dbump, 0));
    ub.updateFloat4('cDBumpB', ...four(dbump, 4));
    ub.updateFloat4('cDBumpC', ...four(dbump, 8));
    const clock = ((performance.now() - this.t0) / 1000) % 3600;
    ub.updateFloat4('cDetK', L.near, L.far, L.detail, clock);
    ub.updateFloat4('cParams', BLEND.height, BLEND.band, L.parcelNear, L.parcelFar);
    ub.updateFloat4('cRouteK', ROUTE_FAR, ROUTE_FAR - ROUTE_NEAR, COUNTY_ROAD_HW.kings, COUNTY_ROAD_HW.local);
    ub.updateFloat4('cRouteK2', COUNTY_ROAD_HW.pass, clock, 0, 0);
    ub.updateFloat4('cFocus', L.dim, L.desat, COUNTY_BORDER_REACH, L.inkK);
    ub.updateFloat4('cInk', L.ink.r, L.ink.g, L.ink.b, L.otherK);
    ub.updateFloat4('cGilt', L.gilt.r, L.gilt.g, L.gilt.b, L.giltK);
    const e = p.ext;
    ub.updateFloat4('cRim', e.minX, e.minZ, e.maxX, e.maxZ);
    ub.updateFloat4('cRimK', p.rimFade, OTHER_BORDER_REACH, p.rimRadius, 0);
    const sky = this.scn.clearColor;
    ub.updateFloat4('cSky', sky.r, sky.g, sky.b, 0);
    // Past the fog the land fades to the clear colour itself, as the sea's
    // far edge does (water.ts): fogged geometry is tone-mapped, the clear
    // colour is not.
    // ...on the fog band the weather has NOT pulled in (atmosphere.ts
    // unpulledFog): a fog bank closes the view with the scene's fog, it must
    // not also dissolve the county mesh a second time.
    const base = atmosphereOf(this.scn)?.unpulledFog ?? null;
    const s0 = this.scn.fogMode === 0 ? 1e6 : base ? base.start : this.scn.fogStart;
    const s1 = this.scn.fogMode === 0 ? 2e6 : base ? base.end : this.scn.fogEnd;
    ub.updateFloat4('cSkyFade', s0 + (s1 - s0) * 0.55, s1 * 1.1, 0, 0);
    p.mean.forEach((m, i) => ub.updateFloat4(`cMean${i}`, m[0], m[1], m[2], 1));
    p.dmean.forEach((m, i) => ub.updateFloat4(`cDMean${i}`, m[0], m[1], m[2], 1));
    const t = this.tex;
    ub.setTexture('cLcA', t.lcA);
    ub.setTexture('cLcB', t.lcB);
    ub.setTexture('cNorm', t.norm);
    ub.setTexture('cRoute', t.route);
    ub.setTexture('cAux', t.aux);
    ub.setTexture('cFlow', t.flow);
    ub.setTexture('cTiles', t.tiles);
    ub.setTexture('cDetail', t.detail);
    if (p.weather) {
      ub.setTexture('cloudField', p.weather.texture);
      bindCloudShadow(ub, this.scn, { ...CLOUD_COUNTY, mode: 'map', field: p.weather }, this.t0);
    }
  }

  override getCustomCode(shaderType: string, shaderLanguage?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'fragment') return null;
    const wgsl = shaderLanguage === ShaderLanguage.WGSL;
    return countyCode(wgsl, this.params.weather ? cloudShadowCode(wgsl, 'map') : null);
  }
}

// ---------------------------------------------------------------------------
// The shader, one template for both languages
// ---------------------------------------------------------------------------

const lit = (w: boolean, c: number[]) => `${w ? 'vec3f' : 'vec3'}(${c.map((x) => x.toFixed(3)).join(', ')})`;
const slot = (prefix: string, i: number) => `${prefix}${'ABC'[Math.floor(i / 4)]}.${'xyzw'[i % 4]}`;

const NOISE_GLSL = `
float cHash(vec2 p) {
  vec3 p3 = fract(vec3(p.x, p.y, p.x) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}
vec2 cHash2(vec2 p) {
  return vec2(cHash(p), cHash(p + vec2(17.31, 5.73)));
}
float cNoise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(cHash(i), cHash(i + vec2(1.0, 0.0)), u.x),
             mix(cHash(i + vec2(0.0, 1.0)), cHash(i + vec2(1.0, 1.0)), u.x), u.y);
}`;

const NOISE_WGSL = `
fn cHash(p: vec2f) -> f32 {
  var p3: vec3f = fract(vec3f(p.x, p.y, p.x) * 0.1031);
  p3 = p3 + vec3f(dot(p3, p3.yzx + vec3f(33.33)));
  return fract((p3.x + p3.y) * p3.z);
}
fn cHash2(p: vec2f) -> vec2f {
  return vec2f(cHash(p), cHash(p + vec2f(17.31, 5.73)));
}
fn cNoise(p: vec2f) -> f32 {
  let i: vec2f = floor(p);
  let f: vec2f = fract(p);
  let u: vec2f = f * f * (vec2f(3.0) - 2.0 * f);
  return mix(mix(cHash(i), cHash(i + vec2f(1.0, 0.0)), u.x),
             mix(cHash(i + vec2f(0.0, 1.0)), cHash(i + vec2f(1.0, 1.0)), u.x), u.y);
}`;

/** Crop tones (muted, near the meadow's greens and straws — the atlas's
 *  CROPS family, biomeTiles.ts). */
const CROPS = [
  [0.64, 0.58, 0.37],
  [0.61, 0.59, 0.41],
  [0.44, 0.51, 0.27],
  [0.5, 0.55, 0.31],
  [0.49, 0.42, 0.31],
  [0.41, 0.49, 0.26],
  [0.57, 0.53, 0.36],
];

/** The field patchwork: farm blocks (a Voronoi of ~26-unit cells, each turned
 *  its own way) of strip fields, furrowed and hedged. Returns rgb + the
 *  field's own level (the height blend's alpha). `aa` is the pixel's size. */
/** The water's ripple slope: two octaves of value noise, the second turned
 *  37 degrees and finer, by central differences. */
function rippleFn(w: boolean): string {
  if (w) {
    return `
fn cRipple(q: vec2f) -> vec2f {
  let e: f32 = 0.18;
  let r: vec2f = vec2f(0.8 * q.x + 0.6 * q.y, -0.6 * q.x + 0.8 * q.y) * 1.9 + vec2f(4.1, 9.7);
  let g1: vec2f = vec2f(cNoise(q + vec2f(e, 0.0)) - cNoise(q - vec2f(e, 0.0)), cNoise(q + vec2f(0.0, e)) - cNoise(q - vec2f(0.0, e)));
  let g2: vec2f = vec2f(cNoise(r + vec2f(e, 0.0)) - cNoise(r - vec2f(e, 0.0)), cNoise(r + vec2f(0.0, e)) - cNoise(r - vec2f(0.0, e)));
  let g2w: vec2f = vec2f(0.8 * g2.x - 0.6 * g2.y, 0.6 * g2.x + 0.8 * g2.y) * 1.9;
  return (g1 + 0.5 * g2w) / (2.0 * e);
}`;
  }
  return `
vec2 cRipple(vec2 q) {
  float e = 0.18;
  vec2 r = vec2(0.8 * q.x + 0.6 * q.y, -0.6 * q.x + 0.8 * q.y) * 1.9 + vec2(4.1, 9.7);
  vec2 g1 = vec2(cNoise(q + vec2(e, 0.0)) - cNoise(q - vec2(e, 0.0)), cNoise(q + vec2(0.0, e)) - cNoise(q - vec2(0.0, e)));
  vec2 g2 = vec2(cNoise(r + vec2(e, 0.0)) - cNoise(r - vec2(e, 0.0)), cNoise(r + vec2(0.0, e)) - cNoise(r - vec2(0.0, e)));
  vec2 g2w = vec2(0.8 * g2.x - 0.6 * g2.y, 0.6 * g2.x + 0.8 * g2.y) * 1.9;
  return (g1 + 0.5 * g2w) / (2.0 * e);
}`;
}

function parcelFn(w: boolean): string {
  const v2 = w ? 'vec2f' : 'vec2';
  const F = (n: string) => (w ? `var ${n}: f32` : `float ${n}`);
  const V2 = (n: string) => (w ? `var ${n}: vec2f` : `vec2 ${n}`);
  const V3 = (n: string) => (w ? `var ${n}: vec3f` : `vec3 ${n}`);
  let vor = '';
  for (let j = -1; j <= 1; j++) {
    for (let i = -1; i <= 1; i++) {
      vor += `
  {
    let_c = g + ${v2}(${i.toFixed(1)}, ${j.toFixed(1)});
    let_s = (c_ + ${v2}(0.2) + 0.6 * cHash2(c_)) * 26.0;
    let_d = length(p - s_);
    if (d_ < d1) { d2 = d1; d1 = d_; s1 = s_; c1 = c_; } else if (d_ < d2) { d2 = d_; }
  }`
        .replace('let_c', w ? 'let c_: vec2f' : 'vec2 c_')
        .replace('let_s', w ? 'let s_: vec2f' : 'vec2 s_')
        .replace('let_d', w ? 'let d_: f32' : 'float d_');
    }
  }
  let crop = `${V3('crop')} = ${lit(w, CROPS[0])};`;
  CROPS.forEach((c, k) => {
    if (k > 0) crop += `\n  crop = mix(crop, ${lit(w, c)}, step(${(k / CROPS.length).toFixed(3)}, id));`;
  });
  const head = w ? 'fn cParcel(p: vec2f, aa: f32) -> vec4f {' : 'vec4 cParcel(vec2 p, float aa) {';
  return `
${head}
  ${V2('g')} = floor(p / 26.0);
  ${F('d1')} = 1e9;
  ${F('d2')} = 1e9;
  ${V2('s1')} = ${v2}(0.0);
  ${V2('c1')} = ${v2}(0.0);${vor}
  ${F('edgeB')} = (d2 - d1) * 0.5;
  ${F('ang')} = cHash(c1 + ${v2}(7.3, 1.1)) * 3.14159;
  ${V2('dir')} = ${v2}(cos(ang), sin(ang));
  ${V2('q')} = ${v2}(dot(p - s1, dir), dot(p - s1, ${v2}(-dir.y, dir.x)));
  ${F('rh')} = 2.3 + 1.7 * cHash(c1 + ${v2}(3.1, 9.2));
  ${F('row')} = floor(q.y / rh);
  ${F('fy')} = q.y - row * rh;
  ${F('cw')} = 3.0 + 3.6 * cHash(${v2}(row, c1.x + c1.y * 13.0));
  ${F('off')} = cHash(${v2}(row + 5.0, c1.y)) * cw;
  ${F('col')} = floor((q.x + off) / cw);
  ${F('fx')} = q.x + off - col * cw;
  ${F('id')} = cHash(${v2}(row * 7.0 + col, c1.x * 3.0 - c1.y));
  ${F('dE')} = min(min(fy, rh - fy), min(fx, cw - fx));
  dE = min(dE, edgeB);
  ${crop}
  // furrows along the strip or across it; a pasture now and then has none
  ${F('fq')} = ${w ? 'select(q.y, q.x, id > 0.5)' : '(id > 0.5 ? q.x : q.y)'};
  ${F('fur')} = 0.5 + 0.5 * sin(fq * 10.5 + id * 31.0);
  ${F('furK')} = (1.0 - smoothstep(0.05, 0.16, aa)) * step(0.3, fract(id * 7.13));
  crop = crop * (1.0 + (fur - 0.5) * 0.16 * furK);
  // the edge of each field a little trodden, then the hedge (with gaps)
  crop = crop * (1.0 - 0.06 * (1.0 - smoothstep(0.1, 0.35, dE)));
  ${F('gap')} = cNoise(p * 0.85 + ${v2}(2.7, 8.1));
  ${F('hh')} = 0.065 + 0.035 * cNoise(p * 3.3);
  ${F('hedge')} = (1.0 - smoothstep(hh, hh + max(aa * 0.9, 0.03), dE)) * smoothstep(0.26, 0.36, gap);
  // hedgerow trees: knots along the hedge
  ${F('knot')} = smoothstep(0.62, 0.74, cNoise(p * 1.6 + ${v2}(3.1, 0.7))) * (1.0 - smoothstep(0.1, 0.26 + aa, dE));
  hedge = max(hedge, knot) * (1.0 - smoothstep(0.05, 0.16, aa));
  ${V3('hc')} = ${lit(w, [0.27, 0.36, 0.16])} * (0.8 + 0.3 * cNoise(p * 4.1));
  crop = mix(crop, hc, hedge * 0.85);
  ${F('lvl')} = 0.22 + 0.6 * cHash(${v2}(id * 13.0, 1.7)) + 0.12 * hedge;
  return ${w ? 'vec4f' : 'vec4'}(crop, lvl);
}`;
}

function countyCode(w: boolean, cloud: CloudCode | null): { [pointName: string]: string } {
  const U = (n: string) => (w ? `uniforms.${n}` : n);
  const F = (n: string) => (w ? `var ${n}: f32` : `float ${n}`);
  const V2 = (n: string) => (w ? `var ${n}: vec2f` : `vec2 ${n}`);
  const V3 = (n: string) => (w ? `var ${n}: vec3f` : `vec3 ${n}`);
  const V4 = (n: string) => (w ? `var ${n}: vec4f` : `vec4 ${n}`);
  const v2 = w ? 'vec2f' : 'vec2';
  const v3 = w ? 'vec3f' : 'vec3';
  const v4 = w ? 'vec4f' : 'vec4';
  const POS = w ? 'fragmentInputs.vPositionW' : 'vPositionW';
  const EYE = w ? 'scene.vEyePosition' : 'vEyePosition';
  const DX = w ? 'dpdx' : 'dFdx';
  const DY = w ? 'dpdy' : 'dFdy';
  const T = (s: string, uv: string) => (w ? `textureSample(${s}, ${s}Sampler, ${uv})` : `texture2D(${s}, ${uv})`);
  const TA = (s: string, uv: string, layer: number, dx: string, dy: string) =>
    w ? `textureSampleGrad(${s}, ${s}Sampler, ${uv}, ${layer}, ${dx}, ${dy})` : `textureGrad(${s}, vec3(${uv}, ${layer}.0), ${dx}, ${dy})`;
  const SEL = (c: string, a: string, b: string) => (w ? `select(${b}, ${a}, ${c})` : `(${c} ? ${a} : ${b})`);
  const R = COUNTY_ROADS;
  const LR = ROUTE_LOOK;

  // --- declarations
  let defs = '';
  if (w) {
    for (const s of SAMPLERS2D) defs += `var ${s}Sampler: sampler;\nvar ${s}: texture_2d<f32>;\n`;
    for (const s of SAMPLERS_ARR) defs += `var ${s}Sampler: sampler;\nvar ${s}: texture_2d_array<f32>;\n`;
    defs += NOISE_WGSL;
  } else {
    for (const s of SAMPLERS2D) defs += `uniform sampler2D ${s};\n`;
    for (const s of SAMPLERS_ARR) defs += `uniform highp sampler2DArray ${s};\n`;
    defs += NOISE_GLSL;
  }
  defs += rippleFn(w);
  defs += parcelFn(w);
  if (cloud) defs += cloud.defs;

  // --- the map-scale biomes, height-blended as the atlas blends them
  let biomes = '';
  for (let i = 0; i < BIOME_LAYERS.length; i++) {
    const wt = i === 0 ? 'aW0' : i <= 4 ? `aLA.${'xyzw'[i - 1]} * aK` : `aLB.${'xyzw'[i - 5]} * aK`;
    const mean = `${U(`cMean${i}`)}.rgb`;
    const second = VARIANT[i]
      ? `${V4('t2')} = ${TA('cTiles', 'aR * s', i, 'aRx * s', 'aRy * s')};
      t2 = ${SEL('dot(t2.rgb, ' + v3 + '(1.0)) < 0.02', `${v4}(${mean}, 0.5)`, 't2')};
      t1 = mix(t1, t2, aVar);`
      : '';
    // farmland: the field patchwork takes over close in
    const parcels =
      BIOME_LAYERS[i] === 'farmland'
        ? `
      if (aKP > 0.001) {
        ${V4('pc')} = cParcel(aP, aUpp);
        t1 = mix(t1, pc, aKP);
      }`
        : '';
    // the map's rock where the land is flat and low: stony heath (the heath's
    // and the meadow's tone, the rock tile's own flecks kept as its grain)
    const stony =
      BIOME_LAYERS[i] === 'rock'
        ? `
      if (aStony > 0.001) {
        ${V3('sh')} = mix(${U(`cMean${BIOME_LAYERS.indexOf('heath')}`)}.rgb, ${U(`cMean${BIOME_LAYERS.indexOf('meadow')}`)}.rgb, 0.62) * ${v3}(0.97, 0.99, 0.88);
        ${V3('rk')} = clamp(t1.rgb / max(${mean}, ${v3}(0.05)), ${v3}(0.6), ${v3}(1.5));
        t1 = ${v4}(mix(t1.rgb, sh * rk, aStony * STONY_K), t1.a);
      }`.replace('STONY_K', STONY.k.toFixed(2))
        : '';
    biomes += `
  ${V4(`aT${i}`)} = ${v4}(0.0);
  ${F(`aS${i}`)} = -9.0;
  {
    ${F('wI')} = ${wt};
    if (wI > 0.003) {
      ${F('s')} = ${U(slot('cTile', i))};
      ${V4('t1')} = ${TA('cTiles', 'aP * s', i, 'aDx * s', 'aDy * s')};
      t1 = ${SEL('dot(t1.rgb, ' + v3 + '(1.0)) < 0.02', `${v4}(${mean}, 0.5)`, 't1')};
      ${second}${parcels}${stony}
      aT${i} = t1;
      aS${i} = wI + ${U('cParams')}.x * (t1.a - 0.5);
    }
  }`;
  }
  biomes += `
  ${F('aMx')} = max(max(max(aS0, aS1), max(aS2, aS3)), max(max(aS4, aS5), max(max(aS6, aS7), aS8)));`;
  for (let i = 0; i < BIOME_LAYERS.length; i++) biomes += `
  ${F(`aB${i}`)} = max(0.0, aS${i} - aMx + ${U('cParams')}.y);`;
  biomes += `
  ${F('aBs')} = ${BIOME_LAYERS.map((_, i) => `aB${i}`).join(' + ')};
  aCol = (${BIOME_LAYERS.map((_, i) => `aB${i} * aT${i}.rgb`).join(' + ')}) / aBs;
  aH = (${BIOME_LAYERS.map((_, i) => `aB${i} * aT${i}.a * ${U(slot('cBump', i))}`).join(' + ')}) / aBs;`;

  // --- the close tiles, as a modulation of the map's colour
  let detail = `
  ${V3('aDm')} = ${v3}(0.0);
  ${F('aDh')} = 0.0;
  ${F('aDw')} = 0.0;
  if (aKD > 0.01) {`;
  BIOME_LAYERS.forEach((b, i) => {
    const [layer, k] = BIOME_DETAIL[b];
    if (!layer) return;
    const L = DETAIL_LAYERS.indexOf(layer);
    const sand = b === 'sand';
    const sample = (li: number) => `${TA('cDetail', `aP * ${U(slot('cDet', li))}`, li, `aDx * ${U(slot('cDet', li))}`, `aDy * ${U(slot('cDet', li))}`)}`;
    const shingle = DETAIL_LAYERS.indexOf('shingle');
    const stonyL = DETAIL_LAYERS.indexOf('stony');
    detail += `
    {
      ${F('wd')} = aB${i} / aBs * ${k.toFixed(2)};
      if (wd > 0.04) {
        ${V4('d')} = ${sample(L)};
        ${V3('dm')} = clamp(d.rgb / max(${U(`cDMean${L}`)}.rgb, ${v3}(0.05)), ${v3}(0.35), ${v3}(1.9));
        ${F('dh')} = (d.a - 0.5) * ${U(slot('cDBump', L))};${
          sand
            ? `
        if (aSteep > 0.12) {
          ${V4('d2')} = ${sample(shingle)};
          ${V3('dm2')} = clamp(d2.rgb / max(${U(`cDMean${shingle}`)}.rgb, ${v3}(0.05)), ${v3}(0.35), ${v3}(1.9));
          ${F('ks')} = smoothstep(0.12, 0.3, aSteep);
          dm = mix(dm, dm2, ks);
          dh = dh + ((d2.a - 0.5) * ${U(slot('cDBump', shingle))} - dh) * ks;
        }`
            : ''
        }${
          b === 'rock'
            ? `
        if (aStony > 0.01) {
          ${V4('d3')} = ${sample(stonyL)};
          ${V3('dm3')} = clamp(d3.rgb / max(${U(`cDMean${stonyL}`)}.rgb, ${v3}(0.05)), ${v3}(0.35), ${v3}(1.9));
          dm = mix(dm, dm3, aStony);
          dh = dh + ((d3.a - 0.5) * ${U(slot('cDBump', stonyL))} - dh) * aStony;
        }`
            : ''
        }
        aDm = aDm + dm * wd;
        aDh = aDh + dh * wd;
        aDw = aDw + wd;
      }
    }`;
  });
  detail += `
    aCol = aCol * mix(${v3}(1.0), aDm + ${v3}(1.0 - min(aDw, 1.0)), aKD);
    aH = aH + aDh * aKD;
  }`;

  // --- roads and rivers
  const routes = `
  ${V4('aRd')} = ${v4}(${U('cRouteK')}.x) - ${U('cRouteK')}.y * aRt;
  ${F('aRn')} = cNoise(aP * 2.3) - 0.5;
  ${F('aRn2')} = cNoise(aP * 7.9 + ${v2}(3.1, 7.7));
  ${F('aRaa')} = max(aUpp, 0.01) * 0.75;
  ${F('aMinHw')} = 0.7 * aUpp;
  ${F('aClose')} = 1.0 - smoothstep(0.03, 0.08, aUpp);
  // the river first: water in its bed, a shingle margin, a damp bank
  ${F('aGrowR')} = max(0.0, 0.6 * aUpp - 0.3);
  ${F('rdR')} = aRd.a + aRn * 0.06 - aGrowR;
  ${F('rcR')} = (1.0 - smoothstep(-aRaa, aRaa, rdR)) * clamp(0.5 / max(0.6 * aUpp, 0.5), 0.4, 1.0);
  ${F('aShg')} = (1.0 - smoothstep(0.05, 0.3 + aRaa, rdR + aRn * 0.1)) * (1.0 - rcR);
  ${F('aDamp')} = (1.0 - smoothstep(0.2, 1.0, rdR)) * (1.0 - rcR);
  aCol = aCol * (1.0 - 0.22 * aDamp);
  aCol = mix(aCol, ${lit(w, R.shingle)} * (0.88 + 0.24 * aRn2), aShg * 0.75 * aClose);
  ${F('aDepR')} = -rdR;
  ${V3('aWater')} = mix(${lit(w, LR.shallow)}, ${lit(w, LR.mid)}, smoothstep(0.0, 0.9, aDepR));
  aWater = mix(aWater, ${lit(w, LR.deep)}, 0.45 * smoothstep(1.0, 2.0, aDepR));
  aWater = mix(aWater, ${lit(w, LR.shallow)}, 1.0 - smoothstep(0.3, ${LR.mouth.toFixed(1)}, aSd));
  // moving water: a two-phase flow map along the river's own line
  ${V2('aFd')} = aFl.rg * 2.0 - ${v2}(1.0);
  aFd = aFd / max(length(aFd), 0.001);
  ${F('aT')} = ${U('cRouteK2')}.y;
  ${F('aPh')} = fract(aT * 0.22);
  ${F('aPh2')} = fract(aT * 0.22 + 0.5);
  ${F('aWb')} = abs(2.0 * aPh - 1.0);
  ${V2('aQ1')} = aP * 2.1 - aFd * (aPh * 1.5);
  ${V2('aQ2')} = aP * 2.1 - aFd * (aPh2 * 1.5) + ${v2}(0.37, 0.71);
  ${V2('aG1')} = cRipple(aQ1);
  ${V2('aG2')} = cRipple(aQ2);
  // streaks of broken water drifting down the stream
  ${V2('aPerp')} = ${v2}(-aFd.y, aFd.x);
  // a slow drift of lighter and darker water down the stream
  ${F('aStr')} = cNoise(${v2}(dot(aP, aFd) * 0.45 - aT * 0.3, dot(aP, aPerp) * 1.6));
  aWater = aWater * (0.94 + 0.12 * aStr);
  ${F('aFord')} = aFl.b;
  // a riffle: broken water in bands across the stream, drifting down it
  ${F('aFoam')} = aFord * (0.05 + 0.32 * smoothstep(0.45, 0.9, cNoise(${v2}(dot(aP, aFd) * 2.6 - aT * 1.1, dot(aP, aPerp) * 0.9)))) * aClose;
  aWater = mix(aWater, mix(${lit(w, LR.shallow)} * 1.12, ${lit(w, R.shingle)} * 0.85, 0.35), aFord * 0.55);
  aWater = mix(aWater, ${v3}(0.86, 0.9, 0.88), aFoam);
  aCol = mix(aCol, aWater, rcR);
  cWet = rcR * (1.0 - aFoam);
  cRip = mix(aG1, aG2, aWb) * (0.1 * (1.0 - smoothstep(0.25, 0.7, aUpp * 2.1)));
  ${F('aOnWater')} = rcR * (1.0 - 0.7 * aFord);
  // the roads: a trodden verge, then the track
  ${F('hwL')} = ${U('cRouteK')}.w;
  ${F('rmL')} = max(hwL, aMinHw);
  ${F('rdL')} = aRd.g + hwL - rmL + aRn * 0.1;
  ${F('rcL')} = (1.0 - smoothstep(-aRaa, aRaa, rdL)) * min(1.0, hwL / rmL) * (1.0 - aOnWater);
  ${F('rvL')} = (1.0 - smoothstep(0.0, 0.45 + aRaa, rdL)) * min(1.0, hwL / rmL);
  ${F('cdL')} = max(0.0, aRd.g + hwL);
  ${F('hwP')} = ${U('cRouteK2')}.x;
  ${F('rmP')} = max(hwP, aMinHw);
  ${F('rdP')} = aRd.b + hwP - rmP + aRn * 0.1;
  ${F('rcP')} = (1.0 - smoothstep(-aRaa, aRaa, rdP)) * min(1.0, hwP / rmP) * (1.0 - aOnWater);
  ${F('cdP')} = max(0.0, aRd.b + hwP);
  ${F('hwK')} = ${U('cRouteK')}.z;
  ${F('rmK')} = max(hwK, aMinHw * 1.3);
  ${F('rdK')} = aRd.r + hwK - rmK + aRn * 0.06;
  ${F('rcK')} = (1.0 - smoothstep(-aRaa, aRaa, rdK)) * min(1.0, hwK / rmK) * (1.0 - aOnWater);
  ${F('rvK')} = (1.0 - smoothstep(0.0, 0.7 + aRaa, rdK)) * min(1.0, hwK / rmK);
  ${F('cdK')} = max(0.0, aRd.r + hwK);
  aCol = mix(aCol, mix(aCol, ${lit(w, R.verge)}, 0.3), max(rvL, rvP_dummy) * 0.6);
  aCol = mix(aCol, mix(aCol, ${lit(w, R.verge)}, 0.35), rvK * 0.6);
  // a track: packed earth, two wheel ruts, a strip of grass up the crown
  ${F('aRut')} = (1.0 - smoothstep(0.035, 0.07 + aRaa, abs(cdL - 0.42 * hwL))) * aClose;
  ${V3('aEarth')} = ${lit(w, R.earth)} * (0.9 + 0.2 * aRn2) * aRoadDet;
  aEarth = mix(aEarth, ${lit(w, R.rut)}, aRut * 0.45);
  aCol = mix(aCol, aEarth, rcL * 0.92);
  // the pass road, in its warning tone, rutted the same
  ${F('aRutP')} = (1.0 - smoothstep(0.035, 0.07 + aRaa, abs(cdP - 0.42 * hwP))) * aClose;
  ${V3('aPassC')} = ${lit(w, R.pass)} * (0.9 + 0.2 * aRn2) * aRoadDet;
  aPassC = mix(aPassC, aPassC * 0.72, aRutP * 0.55);
  aCol = mix(aCol, aPassC, rcP * 0.94);
  // the King's Road: a pale metalled causeway, cambered, kerbed
  ${F('aKerb')} = smoothstep(-0.2, -0.05, rdK) * min(1.0, aClose * 1.5);
  ${F('aCamber')} = 1.0 + 0.08 * (1.0 - smoothstep(0.0, hwK * 0.85, cdK));
  ${V3('aStone')} = ${lit(w, R.stone)} * (0.93 + 0.12 * aRn2) * aCamber * aKingDet;
  aStone = mix(aStone, ${lit(w, R.kerb)}, aKerb * 0.75);
  aCol = mix(aCol, aStone, rcK * 0.95);
  ${F('aFlat')} = max(1.0 - smoothstep(-0.1, 0.3, rdR), max((1.0 - smoothstep(-0.15, 0.4, rdK)) * min(1.0, hwK / rmK), max((1.0 - smoothstep(-0.15, 0.35, rdL)) * min(1.0, hwL / rmL), (1.0 - smoothstep(-0.15, 0.35, rdP)) * min(1.0, hwP / rmP))));
  aH = aH * (1.0 - aFlat);
  aH = aH - (aRut * rcL + aRutP * rcP) * 0.03 + aKerb * rcK * 0.02;
`.replace('max(rvL, rvP_dummy)', 'max(rvL, (1.0 - smoothstep(0.0, 0.45 + aRaa, rdP)) * min(1.0, hwP / rmP))');

  // --- the focus county
  const focus = `
  {
    ${F('aOut')} = aAx.b;
    ${F('aLuma')} = dot(aCol, ${v3}(0.3, 0.59, 0.11));
    ${V3('aDimC')} = mix(aCol, ${v3}(aLuma), ${U('cFocus')}.y) * (1.0 - ${U('cFocus')}.x);
    aCol = mix(aCol, aDimC, aOut);
    ${F('aReach')} = ${U('cFocus')}.z;
    ${V2('aBv')} = (aAx.rg * 2.0 - ${v2}(1.0)) * aReach;
    ${F('aBd')} = ${SEL('aAx.r + aAx.g > 0.004', 'length(aBv)', 'aReach * 2.0')};
    ${F('aPad')} = aNo.a;
    ${F('aAA')} = aUpp * 0.75;
    ${F('hwF')} = clamp(0.9 * aUpp, 0.07, 1.1) * (0.85 + 0.3 * cNoise(aP * 0.7));
    ${F('lF')} = (1.0 - smoothstep(hwF - aAA, hwF + aAA, aBd)) * (1.0 - aPad);
    ${F('aGlt')} = (1.0 - smoothstep(0.0, max(1.7, 2.5 * aUpp), aBd)) * (1.0 - aOut) * (1.0 - aPad) * step(aBd, aReach);
    aCol = mix(aCol, aCol * 0.55 + ${U('cGilt')}.rgb * 0.5, aGlt * ${U('cGilt')}.a);
    ${F('aOd')} = ${U('cRimK')}.y * (1.0 - aAx.a);
    ${F('hwO')} = clamp(0.7 * aUpp, 0.05, 0.8);
    ${F('lO')} = (1.0 - smoothstep(hwO - aAA, hwO + aAA, aOd)) * ${U('cInk')}.a * (1.0 - aPad);
    aCol = mix(aCol, ${U('cInk')}.rgb, max(lF * ${U('cFocus')}.w, lO));
  }`;

  const body = `
${V4('cNoF')} = ${v4}(0.0);
${F('cBH')} = 0.0;
${F('cWet')} = 0.0;
${V2('cRip')} = ${v2}(0.0);
{
  ${V2('aP')} = ${POS}.xz;
  ${V2('aUV')} = (aP - ${U('cField')}.xy) * ${U('cField')}.zw;
  ${V4('aLA')} = ${T('cLcA', 'aUV')};
  ${V4('aLB')} = ${T('cLcB', 'aUV')};
  ${V4('aNo')} = ${T('cNorm', 'aUV')};
  ${V4('aRt')} = ${T('cRoute', 'aUV')};
  ${V4('aAx')} = ${T('cAux', 'aUV')};
  ${V4('aFl')} = ${T('cFlow', 'aUV')};
  cNoF = aNo;
  ${V2('aDx')} = ${DX}(aP);
  ${V2('aDy')} = ${DY}(aP);
  ${F('aUpp')} = max(length(aDx), length(aDy));
  ${F('aCam')} = length(${EYE}.xyz - ${POS});
  ${w ? 'let aRot: mat2x2f = mat2x2f(0.7986, 0.6018, -0.6018, 0.7986);' : 'mat2 aRot = mat2(0.7986, 0.6018, -0.6018, 0.7986);'}
  ${V2('aR')} = aRot * aP * 0.73 + ${v2}(13.7, 41.3);
  ${V2('aRx')} = aRot * aDx * 0.73;
  ${V2('aRy')} = aRot * aDy * 0.73;
  ${F('aVar')} = smoothstep(0.36, 0.64, cNoise(aP * ${U('cTileC')}.y));
  // lying snow raises the snow biome (the weather field's LYING channel)
${cloud ? lyingTerrainCode(w, 'aNo.b') : w ? 'var aLy: f32 = 0.0;' : 'float aLy = 0.0;'}
  ${F('aSum')} = dot(aLA, ${v4}(1.0)) + dot(aLB, ${v4}(1.0));
  ${F('aK')} = ${SEL('aSum > 1.0', '1.0 / aSum', '1.0')};
  ${F('aW0')} = max(0.0, 1.0 - aSum);
  ${F('aKP')} = 1.0 - smoothstep(${U('cParams')}.z, ${U('cParams')}.w, aCam);
  ${V2('aNs')} = aNo.rg * 2.0 - ${v2}(1.0);
  ${F('aSteep')} = length(aNs * abs(aNs));
  // planar-mapped tiles smear down a steep face: the close grain and the
  // tiles' relief give way there (a coast's cliff, a gorge's side)
  ${F('aFlatK')} = 1.0 - 0.8 * smoothstep(0.3, 0.65, aSteep);
  ${F('aKD')} = (1.0 - smoothstep(${U('cDetK')}.x, ${U('cDetK')}.y, aCam)) * ${U('cDetK')}.z * aFlatK;
  // flat, low ground (where the map's rock is stony heath), fading back to
  // the atlas's rock far off
  ${F('aStony')} = (1.0 - smoothstep(${STONY.steep0.toFixed(2)}, ${STONY.steep1.toFixed(2)}, aSteep)) * (1.0 - smoothstep(${STONY.low0.toFixed(1)}, ${STONY.low1.toFixed(1)}, ${POS}.y)) * (1.0 - smoothstep(${STONY.far0.toFixed(1)}, ${STONY.far1.toFixed(1)}, aCam));
  ${V3('aCol')} = ${v3}(0.0);
  ${F('aH')} = 0.0;
${biomes}
${detail}
  // a slow drift of tone over the land (the atlas's)
  ${F('aM')} = cNoise(aP * ${U('cTileC')}.z);
  ${F('aM2')} = cNoise(aP * ${U('cTileC')}.z * 2.7 + ${v2}(5.2, 1.3));
  aCol = aCol * (0.9 + 0.2 * aM);
  aCol = mix(aCol, aCol * ${v3}(1.05, 1.0, 0.9), smoothstep(0.45, 0.85, aM2) * 0.6);
  // damp sand at the waterline (a zeroed texel reads as open sea: no effect)
  ${F('aU')} = aNo.b * 2.0 - 1.0;
  ${F('aSd')} = sign(aU) * aU * aU * 128.0;
  aCol = aCol * (1.0 - 0.2 * (1.0 - smoothstep(0.0, 0.7, aSd)) * step(-3.0, aSd));
  // the roads' own grain close in (gravel on the King's Road, earth on the tracks)
  ${V3('aRoadDet')} = ${v3}(1.0);
  ${V3('aKingDet')} = ${v3}(1.0);
  if (aKD > 0.01 && (aRt.r + aRt.g + aRt.b) > 0.02) {
    ${V4('dE')} = ${TA('cDetail', `aP * ${U(slot('cDet', DETAIL_LAYERS.indexOf('earth')))}`, DETAIL_LAYERS.indexOf('earth'), `aDx * ${U(slot('cDet', DETAIL_LAYERS.indexOf('earth')))}`, `aDy * ${U(slot('cDet', DETAIL_LAYERS.indexOf('earth')))}`)};
    ${V4('dG')} = ${TA('cDetail', `aP * ${U(slot('cDet', DETAIL_LAYERS.indexOf('gravel')))}`, DETAIL_LAYERS.indexOf('gravel'), `aDx * ${U(slot('cDet', DETAIL_LAYERS.indexOf('gravel')))}`, `aDy * ${U(slot('cDet', DETAIL_LAYERS.indexOf('gravel')))}`)};
    aRoadDet = mix(${v3}(1.0), clamp(dE.rgb / max(${U(`cDMean${DETAIL_LAYERS.indexOf('earth')}`)}.rgb, ${v3}(0.05)), ${v3}(0.5), ${v3}(1.6)), aKD);
    aKingDet = mix(${v3}(1.0), clamp(dG.rgb / max(${U(`cDMean${DETAIL_LAYERS.indexOf('gravel')}`)}.rgb, ${v3}(0.05)), ${v3}(0.5), ${v3}(1.6)), aKD);
    aH = aH + ((dE.a - 0.5) * 0.02 * (1.0 - smoothstep(0.0, 0.5, aRt.r)) + (dG.a - 0.5) * 0.015 * smoothstep(0.3, 0.6, aRt.r)) * aKD;
  }
  // the sky's cloud shade on the LAND, before the roads, rivers and ink
${cloud ? cloud.code : ''}
${routes}
  // roads take less: trodden, they keep most of their earth under the snow
  aCol = mix(aCol, ${v3}(0.84, 0.86, 0.89), aLy * 0.3 * max(max(rcL, rcP), rcK));
${focus}
  baseColor = ${v4}(aCol, baseColor.a);
  cBH = aH * aFlatK;
}`;

  const light = `
{
  ${V2('aN')} = cNoF.rg * 2.0 - ${v2}(1.0);
  aN = sign(aN) * aN * aN;
  ${F('aValid')} = step(0.02, dot(cNoF.rgb, ${v3}(1.0)));
  ${V3('aNm')} = normalize(${v3}(aN.x, sqrt(max(0.0, 1.0 - dot(aN, aN))), aN.y));
  normalW = normalize(mix(normalW, aNm, aValid));
  normalW = normalize(mix(normalW, normalize(${v3}(-cRip.x, 1.0, -cRip.y)), cWet * 0.9));
}
{
  ${V3('gDpx')} = ${DX}(${POS});
  ${V3('gDpy')} = ${DY}(${POS});
  ${F('gHx')} = ${DX}(cBH);
  ${F('gHy')} = ${DY}(cBH);
  ${V3('gR1')} = cross(gDpy, normalW);
  ${V3('gR2')} = cross(normalW, gDpx);
  ${F('gDet')} = dot(gDpx, gR1);
  ${V3('gRaw')} = abs(gDet) * normalW - sign(gDet) * (gHx * gR1 + gHy * gR2);
  ${V3('gN')} = ${SEL('abs(gDet) > 1e-12', 'normalize(gRaw)', 'normalW')};
  ${F('gFade')} = clamp(1.0 - length(${EYE}.xyz - ${POS}) / ${U('cTileC')}.w, 0.0, 1.0);
  normalW = normalize(mix(normalW, gN, gFade));
}`;

  const sky = w
    ? `
{
  let kC: vec2f = (uniforms.cRim.xy + uniforms.cRim.zw) * 0.5;
  let kH: vec2f = (uniforms.cRim.zw - uniforms.cRim.xy) * 0.5 - vec2f(uniforms.cRimK.z);
  let kQ: vec2f = abs(fragmentInputs.vPositionW.xz - kC) - kH;
  let kIn: f32 = uniforms.cRimK.z - length(max(kQ, vec2f(0.0))) - min(max(kQ.x, kQ.y), 0.0);
  let kD: f32 = length(scene.vEyePosition.xyz - fragmentInputs.vPositionW);
  let kF: f32 = max(1.0 - smoothstep(0.0, uniforms.cRimK.x, kIn), smoothstep(uniforms.cSkyFade.x, uniforms.cSkyFade.y, kD));
  color = vec4f(mix(color.rgb, uniforms.cSky.rgb, kF), color.a);
}`
    : `
{
  vec2 kC = (cRim.xy + cRim.zw) * 0.5;
  vec2 kH = (cRim.zw - cRim.xy) * 0.5 - vec2(cRimK.z);
  vec2 kQ = abs(vPositionW.xz - kC) - kH;
  float kIn = cRimK.z - length(max(kQ, vec2(0.0))) - min(max(kQ.x, kQ.y), 0.0);
  float kD = length(vEyePosition.xyz - vPositionW);
  float kF = max(1.0 - smoothstep(0.0, cRimK.x, kIn), smoothstep(cSkyFade.x, cSkyFade.y, kD));
  color.rgb = mix(color.rgb, cSky.rgb, kF);
}`;

  return {
    CUSTOM_FRAGMENT_DEFINITIONS: defs,
    CUSTOM_FRAGMENT_UPDATE_DIFFUSE: body,
    CUSTOM_FRAGMENT_BEFORE_LIGHTS: light,
    CUSTOM_FRAGMENT_BEFORE_FRAGCOLOR: sky,
  };
}

export interface CountyTerrainMaterial {
  material: StandardMaterial;
}

/** The county terrain's StandardMaterial, dressed with the plugin. */
export function countyTerrainMaterial(scene: Scene, tex: CountyTerrainTextures, params: CountyTerrainParams): StandardMaterial {
  const mat = new StandardMaterial('mat:county:terrain', scene);
  mat.specularColor = Color3.Black();
  // As the atlas terrain's (terrainMaterial.ts): the ambient floor lifted so
  // no face turned from the sun goes black, the lit share kept under the clamp.
  mat.ambientColor = new Color3(1.7, 1.7, 1.7);
  mat.diffuseColor = new Color3(0.76, 0.76, 0.76);
  new CountyTerrainPlugin(mat, scene, tex, params);
  return mat;
}
