import type {
  AbstractEngine,
  AbstractMesh,
  BaseTexture,
  Material,
  MaterialDefines,
  Nullable,
  Scene,
  SubMesh as SubMeshT,
  UniformBuffer,
} from '@babylonjs/core';
import {
  Color3,
  Constants,
  MaterialPluginBase,
  Mesh,
  RawTexture2DArray,
  ShaderLanguage,
  StandardMaterial,
  SubMesh,
  Texture,
  VertexData,
} from '@babylonjs/core';
import type { Heightfield, TerrainRegion } from '../Heightfield';
import type { BiomeTiles } from './biomeTiles';
import { TILE_BUMP, TILE_WORLD } from './biomeTiles';
import { selfHealUpload } from './fields';
import { BIOME_LAYERS } from './landcover';
import { BORDER_REACH } from './politicalPaint';
import { CLOUD_ATLAS, CLOUD_UNIFORMS, bindCloudShadow, cloudShadowCode, lyingTerrainCode } from '../../render/cloudShadow';
import type { CloudCode, WeatherField } from '../../render/cloudShadow';
import { ROAD_HW, ROUTE_FAR, ROUTE_NEAR } from './routes';
import { SEA_LOOK } from './water';

/**
 * THE ATLAS TERRAIN MATERIAL — a StandardMaterial with a plugin (GLSL and
 * WGSL, like render/settlementGround.ts and render/archSurface.ts), so the
 * house grade, the atmosphere's sun and sky, the fog and (phase 3) the
 * cascaded shadows reach it exactly as they reach every other surface.
 *
 * What it draws, per fragment, from world position alone (no UVs, no vertex
 * colours — the mesh binds position and normal only; WebGPU allows eight
 * vertex buffers per pipeline and the thin-instanced sources already crowd
 * that):
 *  1. the landcover weights (landcover.ts), meadow the remainder;
 *  2. each biome present, from its painted tile in the ARRAY, read twice —
 *     once straight, once turned 37 degrees at another scale — and the two
 *     blended by a low-frequency noise, so no tile's repeat lines up into a
 *     grid; a zeroed tile texel falls back to the biome's mean colour;
 *  3. a slow drift of tone over the whole map;
 *  4. the political paint (politicalPaint.ts): fill and borders by mode;
 *  5. the lighting normal from a FULL-RESOLUTION normal map baked on the CPU
 *     from the reshaped heightfield — a crisp hillshade that does not depend
 *     on the mesh's density — with the tiles' own relief on top.
 *
 * SAMPLED TEXTURES (WebGPU allows 16 per stage; keep well under):
 *   1 atlLcA     landcover A  (RGBA8, trilinear)  forest, farmland, heath, scrub
 *   2 atlLcB     landcover B  (RGBA8, trilinear)  rock, snow, sand, marsh
 *   3 atlCoast   normal x,z + signed shore distance + kingdom border
 *                distance (RGBA8, trilinear)
 *   4 atlBorderA kingdom and duchy border vectors (RGBA8, trilinear)
 *   5 atlBorderB county border vector, county and duchy border distance
 *   6 atlIdx     county index (RG8, nearest, 2x density)
 *   7 atlPal     realm palette (RGBA8, nearest; FIVE rows: county, duchy,
 *                kingdom, economy, and the realm hover's mask — atlasLand)
 *   8 atlTiles   the nine biome tiles (RGBA8 2D ARRAY, trilinear, aniso)
 *   9 atlRoute   roads and rivers: signed edge distances (RGBA8, 2x density,
 *                trilinear) — routes.ts; the rivers as valleys.ts drew them
 *  10 the cascaded shadow map array (StandardMaterial's own, when the sun
 *     casts — render/sunShadows.ts, tier 'overworld')
 * Ten of sixteen. (The river look — the sea's ramp, the ripple, the mouth —
 * reads no texture of its own: the route field, the coast field's shore
 * distance and a clock in atlRouteK2.y.)
 * No field is R32F: `r32float` is unfilterable on WebGPU without the
 * `float32-filterable` feature, so every height-derived value is baked into
 * 8-bit channels.
 *
 * The ROUTES block (routes.ts) runs after the biomes and before the
 * political paint: a road is a worn track IN the ground, a river water in
 * its bed — and the lighting normal goes flat on the water.
 */

/** The terrain field textures the plugin reads. */
export interface AtlasTerrainTextures {
  lcA: BaseTexture;
  lcB: BaseTexture;
  coast: BaseTexture;
  borderA: BaseTexture;
  borderB: BaseTexture;
  idx: BaseTexture;
  pal: BaseTexture;
  tiles: BaseTexture;
  route: BaseTexture;
}

export interface AtlasTerrainParams {
  /** (origin x, origin z, 1/span x, 1/span z) of the 1x fields. */
  field: [number, number, number, number];
  /** The same for the index raster. */
  idxRect: [number, number, number, number];
  /** Palette width in texels. */
  palW: number;
  /** Mean colour per biome layer (tiles.mean). */
  mean: [number, number, number][];
  /** (origin, 1/span) of the route field (routes.ts). */
  routeRect: [number, number, number, number];
  /** The world-space weather field (render/cloudShadow.ts): cloud shade and
   *  fog patches are drawn from it, under the ink. Absent: no weather. */
  weather?: WeatherField;
}

/** How the political paint looks. */
export const PAINT_LOOK = {
  /** Fill strength in the realm's interior, and the extra at its border —
   *  CK3's light wash inside a realm and the stronger band along its edge
   *  (phase-3 review: 0.66 inside turned forests into dark-red blobs and
   *  mountains into red plastic). */
  fillBase: 0.5,
  fillEdge: 0.32,
  /** The wash is the realm's HUE at the land's own LUMINANCE (the realm
   *  colour, lightened toward parchment by `pastel`, rescaled to the land's
   *  luma x `tintHi`, clamped to tintLo..3x): the land's light and dark read
   *  through as the wash's light and dark, and a red realm stays red over a
   *  green wood instead of mixing to brown. */
  pastel: 0.22,
  /** How much of the land's own hue goes under the paint (its luminance
   *  stays). */
  desat: 0.7,
  tintLo: 0.45,
  tintHi: 1.05,
  /** Border ink, and its strength over the bare terrain. */
  ink: new Color3(0.11, 0.08, 0.055),
  inkTerrain: 0.6,
};

/**
 * HEIGHT BLENDING between biomes. Each tile's alpha is a height — a crown's
 * dome, a field's own random level, a heather tussock — and where two covers
 * meet, a biome shows where its weight PLUS its height beats the others', so
 * a wood's edge is crowns standing out of the meadow and a farm's edge is
 * whole fields, never a cross-fade of one texture into another. `height` is
 * how far the tile's height moves the contest, `band` how soft the win is.
 */
const BLEND = { height: 0.55, band: 0.12 };

/** Biomes read a second time, turned and rescaled, to hide the repeat. The
 *  farmland does not: two patchworks cross-faded read as ghosted fields, and
 *  its repeat is rarely seen twice in one ring of farms. */
const VARIANT = BIOME_LAYERS.map((b) => b !== 'farmland');

/** Past this distance (map units) the tiles' relief fades out. */
const BUMP_FADE = 700;

const SAMPLERS = ['atlLcA', 'atlLcB', 'atlCoast', 'atlBorderA', 'atlBorderB', 'atlIdx', 'atlPal', 'atlRoute'] as const;

class AtlasTerrainPlugin extends MaterialPluginBase {
  private readonly tex: AtlasTerrainTextures;
  private readonly params: AtlasTerrainParams;
  private readonly t0 = performance.now();
  /** 0 terrain, 1 kingdom, 2 duchy, 3 county. */
  mode = 0;
  /** 1 while a realm is hovered (its counties flagged in the palette's
   *  row 4), else 0: the shader lights the hovered realm. */
  hover = 0;

  constructor(material: Material, tex: AtlasTerrainTextures, params: AtlasTerrainParams) {
    // Registered by hand after the fields are set, as archSurface.ts does.
    super(material, 'AtlasTerrain', 230, { ATLASTERRAIN: false }, false);
    this.tex = tex;
    this.params = params;
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }

  override getClassName(): string {
    return 'AtlasTerrainPlugin';
  }

  override isCompatible(_shaderLanguage: ShaderLanguage): boolean {
    return true;
  }

  private all(): BaseTexture[] {
    const t = this.tex;
    return [t.lcA, t.lcB, t.coast, t.borderA, t.borderB, t.idx, t.pal, t.tiles, t.route, ...(this.params.weather ? [this.params.weather.texture] : [])];
  }

  override isReadyForSubMesh(_defines: MaterialDefines, _scene: Scene, _engine: AbstractEngine): boolean {
    return this.all().every((t) => t.isReady());
  }

  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _scene: Scene, _mesh: AbstractMesh): void {
    defines['ATLASTERRAIN'] = true;
  }

  override getSamplers(samplers: string[]): void {
    samplers.push(...SAMPLERS, 'atlTiles', ...(this.params.weather ? ['cloudField'] : []));
  }

  override getActiveTextures(activeTextures: BaseTexture[]): void {
    activeTextures.push(...this.all());
  }

  override hasTexture(texture: BaseTexture): boolean {
    return this.all().includes(texture);
  }

  override getUniforms(_shaderLanguage?: ShaderLanguage) {
    const names = [
      'atlField',
      'atlIdxRect',
      'atlMode',
      'atlTileA',
      'atlTileB',
      'atlTileC',
      'atlBumpA',
      'atlBumpB',
      'atlBumpC',
      'atlInk',
      'atlParams',
      'atlRouteRect',
      'atlRouteK',
      'atlRouteK2',
      ...BIOME_LAYERS.map((_, i) => `atlMean${i}`),
      ...(this.params.weather ? CLOUD_UNIFORMS : []),
    ];
    return {
      ubo: names.map((name) => ({ name, size: 4, type: 'vec4' })),
      vertex: '',
      fragment: names.map((n) => `uniform vec4 ${n};`).join('\n'),
    };
  }

  override bindForSubMesh(uniformBuffer: UniformBuffer, _scene: Scene, _engine: AbstractEngine, _subMesh: SubMeshT): void {
    const p = this.params;
    uniformBuffer.updateFloat4('atlField', ...p.field);
    uniformBuffer.updateFloat4('atlIdxRect', ...p.idxRect);
    uniformBuffer.updateFloat4('atlMode', this.mode, 1 / p.palW, PAINT_LOOK.fillBase, PAINT_LOOK.fillEdge);
    const inv = BIOME_LAYERS.map((b) => 1 / TILE_WORLD[b]);
    const bump = BIOME_LAYERS.map((b) => TILE_BUMP[b]);
    uniformBuffer.updateFloat4('atlTileA', inv[0], inv[1], inv[2], inv[3]);
    uniformBuffer.updateFloat4('atlTileB', inv[4], inv[5], inv[6], inv[7]);
    uniformBuffer.updateFloat4('atlTileC', inv[8], 1 / 23, 1 / 61, BUMP_FADE);
    uniformBuffer.updateFloat4('atlBumpA', bump[0], bump[1], bump[2], bump[3]);
    uniformBuffer.updateFloat4('atlBumpB', bump[4], bump[5], bump[6], bump[7]);
    uniformBuffer.updateFloat4('atlBumpC', bump[8], BORDER_REACH, PAINT_LOOK.pastel, PAINT_LOOK.desat);
    const ink = PAINT_LOOK.ink;
    uniformBuffer.updateFloat4('atlInk', ink.r, ink.g, ink.b, PAINT_LOOK.inkTerrain);
    uniformBuffer.updateFloat4('atlParams', PAINT_LOOK.tintLo, PAINT_LOOK.tintHi, BLEND.height, BLEND.band);
    p.mean.forEach((m, i) => uniformBuffer.updateFloat4(`atlMean${i}`, m[0], m[1], m[2], 1));
    const t = this.tex;
    uniformBuffer.setTexture('atlLcA', t.lcA);
    uniformBuffer.setTexture('atlLcB', t.lcB);
    uniformBuffer.setTexture('atlCoast', t.coast);
    uniformBuffer.setTexture('atlBorderA', t.borderA);
    uniformBuffer.setTexture('atlBorderB', t.borderB);
    uniformBuffer.setTexture('atlIdx', t.idx);
    uniformBuffer.setTexture('atlPal', t.pal);
    uniformBuffer.setTexture('atlTiles', t.tiles);
    uniformBuffer.setTexture('atlRoute', t.route);
    uniformBuffer.updateFloat4('atlRouteRect', ...p.routeRect);
    uniformBuffer.updateFloat4('atlRouteK', ROUTE_FAR, ROUTE_FAR - ROUTE_NEAR, ROAD_HW.kings, ROAD_HW.local);
    // .y: the rivers' ripple clock, wrapped so the float keeps its precision
    // over a long session (as the sea's, water.ts).
    const clock = ((performance.now() - this.t0) / 1000) % 3600;
    // .z: the realm hover (row 4 of the palette says which counties).
    uniformBuffer.updateFloat4('atlRouteK2', ROAD_HW.pass, clock, this.hover, 0);
    if (p.weather) {
      uniformBuffer.setTexture('cloudField', p.weather.texture);
      bindCloudShadow(uniformBuffer, _scene, { ...CLOUD_ATLAS, mode: 'map', field: p.weather, fogPatches: true }, this.t0);
    }
  }

  override getCustomCode(shaderType: string, shaderLanguage?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'fragment') return null;
    const wgsl = shaderLanguage === ShaderLanguage.WGSL;
    const cloud = this.params.weather ? cloudShadowCode(wgsl, 'map') : null;
    return wgsl ? terrainWGSL(cloud) : terrainGLSL(cloud);
  }
}

/** How the roads and rivers look (albedo-like, tuned under the house grade). */
export const ROUTE_LOOK = {
  earth: [0.5, 0.42, 0.31],
  stone: [0.8, 0.76, 0.66],
  pass: [0.62, 0.37, 0.27],
  // The rivers take the sea's own ramp (water.ts SEA_LOOK), so a river and
  // the sea it runs into are one water.
  shallow: SEA_LOOK.shallow.slice(0, 3),
  mid: SEA_LOOK.mid.slice(0, 3),
  deep: SEA_LOOK.deep.slice(0, 3),
  /** The ripple's normal tilt, and its scale (per map unit). */
  ripple: 0.1,
  rippleScale: 2.3,
  /** Shore distance (map units) over which a river's water turns to the
   *  sea's shallows at its mouth. */
  mouth: 14,
};

const lit3 = (wgsl: boolean, c: number[]) => `${wgsl ? 'vec3f' : 'vec3'}(${c.map((x) => x.toFixed(3)).join(', ')})`;

/**
 * The routes block, one body for both languages (the arithmetic is the same;
 * declarations, sampling and uniform access differ). Distances beyond each
 * edge come out of the field; a road keeps at least ~0.7 px of half-width
 * far out and fades there, so it thins to a faint line rather than shimmer.
 */
function routesCode(wgsl: boolean): string {
  const U = (n: string) => (wgsl ? `uniforms.${n}` : n);
  const F = (n: string) => (wgsl ? `let ${n}: f32` : `float ${n}`);
  const V4 = (n: string) => (wgsl ? `let ${n}: vec4f` : `vec4 ${n}`);
  const V3 = (n: string) => (wgsl ? `let ${n}: vec3f` : `vec3 ${n}`);
  const vec3 = wgsl ? 'vec3f' : 'vec3';
  const vec4 = wgsl ? 'vec4f' : 'vec4';
  const vec2 = wgsl ? 'vec2f' : 'vec2';
  const sample = wgsl
    ? `textureSample(atlRoute, atlRouteSampler, (aP - ${U('atlRouteRect')}.xy) * ${U('atlRouteRect')}.zw)`
    : `texture2D(atlRoute, (aP - atlRouteRect.xy) * atlRouteRect.zw)`;
  const L = ROUTE_LOOK;
  return `
  // --- ROUTES (routes.ts): roads and rivers drawn by the terrain
  ${V4('aRt')} = ${sample};
  ${V4('aRd')} = ${vec4}(${U('atlRouteK')}.x) - ${U('atlRouteK')}.y * aRt;
  ${F('aRn')} = atlNoise(aP * 2.3) - 0.5;
  ${F('aRn2')} = atlNoise(aP * 7.9 + ${vec2}(3.1, 7.7));
  ${F('aRaa')} = max(aUpp, 0.01) * 0.75;
  ${F('aMinHw')} = 0.7 * aUpp;
  ${F('rwL')} = ${U('atlRouteK')}.w;
  ${F('rmL')} = max(rwL, aMinHw);
  ${F('rdL')} = aRd.g + rwL - rmL + aRn * 0.1;
  ${F('rcL')} = (1.0 - smoothstep(-aRaa, aRaa, rdL)) * min(1.0, rwL / rmL);
  ${F('rvL')} = (1.0 - smoothstep(0.0, 0.4 + aRaa, rdL)) * min(1.0, rwL / rmL);
  ${F('rwP')} = ${U('atlRouteK2')}.x;
  ${F('rmP')} = max(rwP, aMinHw);
  ${F('rdP')} = aRd.b + rwP - rmP + aRn * 0.1;
  ${F('rcP')} = (1.0 - smoothstep(-aRaa, aRaa, rdP)) * min(1.0, rwP / rmP);
  ${F('rwK')} = ${U('atlRouteK')}.z;
  ${F('rmK')} = max(rwK, aMinHw * 1.3);
  ${F('rdK')} = aRd.r + rwK - rmK + aRn * 0.08;
  ${F('rcK')} = (1.0 - smoothstep(-aRaa, aRaa, rdK)) * min(1.0, rwK / rmK);
  ${F('rvK')} = (1.0 - smoothstep(0.0, 0.5 + aRaa, rdK)) * min(1.0, rwK / rmK);
  // a trodden verge along every road, then the track itself
  aCol = mix(aCol, aCol * ${vec3}(0.9, 0.86, 0.76), max(rvL, rvK) * 0.5);
  ${V3('aEarth')} = ${lit3(wgsl, L.earth)} * (0.9 + 0.2 * aRn2);
  aCol = mix(aCol, aEarth, rcL * 0.88);
  ${V3('aPassC')} = ${lit3(wgsl, L.pass)} * (0.9 + 0.2 * aRn2);
  aCol = mix(aCol, aPassC, rcP * 0.92);
  ${F('aKerb')} = smoothstep(-0.2, -0.03, rdK);
  ${V3('aStone')} = ${lit3(wgsl, L.stone)} * (0.93 + 0.12 * aRn2) * (1.0 - 0.2 * aKerb);
  aCol = mix(aCol, aStone, rcK * 0.94);
  // rivers: a level of water on the valley floor (valleys.ts), widening
  // downstream to its estuary, a damp dark bank; the sea's own shallow-to-
  // deep ramp by the depth inside the edge, and at the mouth the sea's
  // shallows (aSd, the shore distance) so the river runs into the sea with
  // no seam
  ${F('aGrowR')} = max(0.0, 0.6 * aUpp - 0.3);
  ${F('rdR')} = aRd.a + aRn * 0.06 - aGrowR;
  ${F('rcR')} = (1.0 - smoothstep(-aRaa, aRaa, rdR)) * clamp(0.5 / max(0.6 * aUpp, 0.5), 0.4, 1.0);
  ${F('aBank')} = (1.0 - smoothstep(0.0, 0.35 + aRaa, rdR)) * (1.0 - rcR);
  aCol = aCol * (1.0 - 0.25 * aBank);
  ${F('aDepR')} = -rdR;
  ${wgsl ? 'var aWater: vec3f' : 'vec3 aWater'} = mix(${lit3(wgsl, L.shallow)}, ${lit3(wgsl, L.mid)}, smoothstep(0.0, 0.9, aDepR));
  aWater = mix(aWater, ${lit3(wgsl, L.deep)}, 0.45 * smoothstep(1.0, 2.0, aDepR));
  aWater = mix(aWater, ${lit3(wgsl, L.shallow)}, 1.0 - smoothstep(0.3, ${L.mouth.toFixed(1)}, aSd));
  aCol = mix(aCol, aWater, rcR);
  aH = aH * (1.0 - max(rcR, max(rcK, max(rcL, rcP))));
  atlWet = rcR;
  // a gentle ripple drifting on it (the lighting normal, CUSTOM_FRAGMENT_
  // BEFORE_LIGHTS), faded once a pixel spans a ripple
  ${wgsl ? 'let aQ: vec2f' : 'vec2 aQ'} = aP * ${L.rippleScale.toFixed(2)} + ${vec2}(0.23, -0.17) * ${U('atlRouteK2')}.y;
  ${F('aQ0')} = atlNoise(aQ);
  atlRip = ${vec2}(atlNoise(aQ + ${vec2}(0.3, 0.0)) - aQ0, atlNoise(aQ + ${vec2}(0.0, 0.3)) - aQ0)
    * (${(L.ripple / 0.3).toFixed(3)} * (1.0 - smoothstep(0.25, 0.7, aUpp * ${L.rippleScale.toFixed(2)})));
`;
}

/** Which uniform component holds biome i's value in an A/B/C triple. */
const slot = (prefix: string, i: number) => `${prefix}${'ABC'[Math.floor(i / 4)]}.${'xyzw'[i % 4]}`;

// ---------------------------------------------------------------------------
// GLSL
// ---------------------------------------------------------------------------

const NOISE_GLSL = `
float atlHash(vec2 p) {
  vec3 p3 = fract(vec3(p.x, p.y, p.x) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}
float atlNoise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(atlHash(i), atlHash(i + vec2(1.0, 0.0)), u.x),
             mix(atlHash(i + vec2(0.0, 1.0)), atlHash(i + vec2(1.0, 1.0)), u.x), u.y);
}`;

function terrainGLSL(cloud: CloudCode | null): { [pointName: string]: string } {
  let defs = '';
  for (const s of SAMPLERS) defs += `uniform ${s === 'atlIdx' ? 'highp ' : ''}sampler2D ${s};\n`;
  defs += 'uniform highp sampler2DArray atlTiles;\n';
  defs += NOISE_GLSL;
  if (cloud) defs += cloud.defs;

  let biomes = '';
  for (let i = 0; i < BIOME_LAYERS.length; i++) {
    const w = i === 0 ? 'aW0' : i <= 4 ? `aLA.${'xyzw'[i - 1]} * aK` : `aLB.${'xyzw'[i - 5]} * aK`;
    const second = VARIANT[i]
      ? `vec4 t2 = textureGrad(atlTiles, vec3(aR * s, ${i}.0), aRx * s, aRy * s);
      t2 = dot(t2.rgb, vec3(1.0)) < 0.02 ? vec4(atlMean${i}.rgb, 0.5) : t2;
      t1 = mix(t1, t2, aVar);`
      : '';
    biomes += `
  vec4 aT${i} = vec4(0.0);
  float aS${i} = -9.0;
  {
    float wI = ${w};
    if (wI > 0.003) {
      float s = ${slot('atlTile', i)};
      vec4 t1 = textureGrad(atlTiles, vec3(aP * s, ${i}.0), aDx * s, aDy * s);
      t1 = dot(t1.rgb, vec3(1.0)) < 0.02 ? vec4(atlMean${i}.rgb, 0.5) : t1;
      ${second}
      aT${i} = t1;
      aS${i} = wI + atlParams.z * (t1.a - 0.5);
    }
  }`;
  }
  biomes += `
  float aMx = max(max(max(aS0, aS1), max(aS2, aS3)), max(max(aS4, aS5), max(max(aS6, aS7), aS8)));`;
  for (let i = 0; i < BIOME_LAYERS.length; i++) biomes += `
  float aB${i} = max(0.0, aS${i} - aMx + atlParams.w);`;
  biomes += `
  float aBs = ${BIOME_LAYERS.map((_, i) => `aB${i}`).join(' + ')};
  aCol = (${BIOME_LAYERS.map((_, i) => `aB${i} * aT${i}.rgb`).join(' + ')}) / aBs;
  aH = (${BIOME_LAYERS.map((_, i) => `aB${i} * aT${i}.a * ${slot('atlBump', i)}`).join(' + ')}) / aBs;`;

  const routes = routesCode(false);
  const body = `
vec4 atlCo = vec4(0.0);
float atlBH = 0.0;
float atlWet = 0.0;
vec2 atlRip = vec2(0.0);
{
  vec2 aP = vPositionW.xz;
  vec2 aUV = (aP - atlField.xy) * atlField.zw;
  vec4 aLA = texture2D(atlLcA, aUV);
  vec4 aLB = texture2D(atlLcB, aUV);
  atlCo = texture2D(atlCoast, aUV);
  vec4 aBa = texture2D(atlBorderA, aUV);
  vec4 aBb = texture2D(atlBorderB, aUV);
  vec2 aDx = dFdx(aP);
  vec2 aDy = dFdy(aP);
  float aUpp = max(length(aDx), length(aDy));
  const mat2 aRot = mat2(0.7986, 0.6018, -0.6018, 0.7986);
  vec2 aR = aRot * aP * 0.73 + vec2(13.7, 41.3);
  vec2 aRx = aRot * aDx * 0.73;
  vec2 aRy = aRot * aDy * 0.73;
  float aVar = smoothstep(0.36, 0.64, atlNoise(aP * atlTileC.y));
  // lying snow raises the snow biome (the weather field's LYING channel)
${cloud ? lyingTerrainCode(false, 'atlCo.b') : 'float aLy = 0.0;'}
  float aSum = dot(aLA, vec4(1.0)) + dot(aLB, vec4(1.0));
  float aK = aSum > 1.0 ? 1.0 / aSum : 1.0;
  float aW0 = max(0.0, 1.0 - aSum);
  vec3 aCol = vec3(0.0);
  float aH = 0.0;
${biomes}
  // a slow drift of tone over the whole map
  float aM = atlNoise(aP * atlTileC.z);
  float aM2 = atlNoise(aP * atlTileC.z * 2.7 + vec2(5.2, 1.3));
  aCol *= 0.9 + 0.2 * aM;
  aCol = mix(aCol, aCol * vec3(1.05, 1.0, 0.9), smoothstep(0.45, 0.85, aM2) * 0.6);
  // damp sand at the waterline (a zeroed coast texel reads as open sea: no effect)
  float aU = atlCo.b * 2.0 - 1.0;
  float aSd = sign(aU) * aU * aU * 128.0;
  aCol *= 1.0 - 0.2 * (1.0 - smoothstep(0.0, 0.7, aSd)) * step(-3.0, aSd);
  // --- the weather: cloud shade and fog patches on the LAND, before the
  // rivers, the realm paint and the ink (they stay crisp under a cloud)
${cloud ? cloud.code : ''}
${routes}

  // --- the political paint
  float aMode = atlMode.x;
  vec4 aIx = textureLod(atlIdx, (aP - atlIdxRect.xy) * atlIdxRect.zw, 0.0);
  float aIdx = floor(aIx.r * 255.0 + 0.5) + 256.0 * floor(aIx.g * 255.0 + 0.5);
  float aRow = aMode > 3.5 ? 3.0 : (aMode > 2.5 ? 0.0 : (aMode > 1.5 ? 1.0 : 2.0));
  vec4 aPal = textureLod(atlPal, vec2((aIdx + 0.5) * atlMode.y, (aRow + 0.5) * 0.2), 0.0);
  float aHov = atlRouteK2.z * step(0.5, aMode) * textureLod(atlPal, vec2((aIdx + 0.5) * atlMode.y, 0.9), 0.0).a;
  float aReach = atlBumpC.y;
  // plain distances (never falsely small), and exact ones near a line
  float uK = aReach * (1.0 - atlCo.a);
  float uD = aReach * (1.0 - aBb.a);
  float uC = aReach * (1.0 - aBb.b);
  float dK = max(length((aBa.rg * 2.0 - 1.0) * aReach), uK - 0.75);
  float dD = max(length((aBa.ba * 2.0 - 1.0) * aReach), uD - 0.75);
  float dC = max(length((aBb.rg * 2.0 - 1.0) * aReach), uC - 0.75);
  float dM = aMode > 2.5 ? uC : (aMode > 1.5 ? uD : uK);
  float aPainty = step(0.5, aMode);
  float aGrad = clamp(aUpp * 14.0, 1.5, aReach - 0.5);
  float aFill = aPainty * aPal.a * (atlMode.z + atlMode.w * (1.0 - smoothstep(0.0, aGrad, dM)));
  float aLuma = dot(aCol, vec3(0.3, 0.59, 0.11));
  // snow is far brighter than any land the wash was tuned to: scaled to its
  // luminance a realm colour would blow out to paper, so the wash is scaled
  // to a bright-land ceiling and the snow shows through as a lighter wash
  float aLumaT = min(aLuma, 1.0 - 0.5 * aLy);
  vec3 aPastel = mix(aPal.rgb, vec3(0.96, 0.93, 0.86), atlBumpC.z);
  vec3 aTint = aPastel * clamp(atlParams.y * aLumaT / max(dot(aPastel, vec3(0.3, 0.59, 0.11)), 0.05), atlParams.x, 3.0);
  // Under the paint the land keeps its light and dark but gives up most of
  // its own hue: a red realm over a green wood reads red, not brown.
  aCol = mix(mix(aCol, vec3(aLuma), atlBumpC.w * aPainty * aPal.a), aTint, aFill);
  // the hovered realm: its paint lifted, and a gold glow inside its border
  aCol = mix(aCol, min(aTint * 1.3 + vec3(0.06, 0.05, 0.02), vec3(1.0)), aHov * 0.5);
  aCol = mix(aCol, vec3(0.93, 0.78, 0.36), aHov * 0.6 * (1.0 - smoothstep(0.0, aGrad, dM)));
  float aAA = aUpp * 0.75;
  float hwK = mix(clamp(0.9 * aUpp, 0.14, 1.0), clamp(1.8 * aUpp, 0.32, 2.6), aPainty);
  float lK = 1.0 - smoothstep(hwK - aAA, hwK + aAA, dK);
  float hwD = clamp(1.25 * aUpp, 0.22, 1.7);
  float lD = step(1.5, aMode) * (1.0 - smoothstep(hwD - aAA, hwD + aAA, dD));
  float hwC = clamp(0.8 * aUpp, 0.14, 1.0);
  float lC = step(2.5, aMode) * (1.0 - smoothstep(hwC - aAA, hwC + aAA, dC));
  float aInk = max(lK * mix(atlInk.a, 0.92, aPainty), max(lD * 0.85, lC * 0.7));
  aCol = mix(aCol, atlInk.rgb, aInk);
  baseColor = vec4(aCol, baseColor.a);
  atlBH = aH;
}`;

  const light = `
{
  vec2 aN = atlCo.rg * 2.0 - 1.0;
  aN = sign(aN) * aN * aN;
  float aValid = step(0.02, dot(atlCo.rgb, vec3(1.0)));
  vec3 aNm = normalize(vec3(aN.x, sqrt(max(0.0, 1.0 - dot(aN, aN))), aN.y));
  normalW = normalize(mix(normalW, aNm, aValid));
  normalW = normalize(mix(normalW, normalize(vec3(-atlRip.x, 1.0, -atlRip.y)), atlWet * 0.9));
}
{
  vec3 gDpx = dFdx(vPositionW);
  vec3 gDpy = dFdy(vPositionW);
  float gHx = dFdx(atlBH);
  float gHy = dFdy(atlBH);
  vec3 gR1 = cross(gDpy, normalW);
  vec3 gR2 = cross(normalW, gDpx);
  float gDet = dot(gDpx, gR1);
  vec3 gRaw = abs(gDet) * normalW - sign(gDet) * (gHx * gR1 + gHy * gR2);
  vec3 gN = abs(gDet) > 1e-12 ? normalize(gRaw) : normalW;
  float gFade = clamp(1.0 - length(vEyePosition.xyz - vPositionW) / atlTileC.w, 0.0, 1.0);
  normalW = normalize(mix(normalW, gN, gFade));
}`;

  return {
    CUSTOM_FRAGMENT_DEFINITIONS: defs,
    CUSTOM_FRAGMENT_UPDATE_DIFFUSE: body,
    CUSTOM_FRAGMENT_BEFORE_LIGHTS: light,
  };
}

// ---------------------------------------------------------------------------
// WGSL
// ---------------------------------------------------------------------------

const NOISE_WGSL = `
fn atlHash(p: vec2f) -> f32 {
  var p3: vec3f = fract(vec3f(p.x, p.y, p.x) * 0.1031);
  p3 = p3 + vec3f(dot(p3, p3.yzx + vec3f(33.33)));
  return fract((p3.x + p3.y) * p3.z);
}
fn atlNoise(p: vec2f) -> f32 {
  let i: vec2f = floor(p);
  let f: vec2f = fract(p);
  let u: vec2f = f * f * (vec2f(3.0) - 2.0 * f);
  return mix(mix(atlHash(i), atlHash(i + vec2f(1.0, 0.0)), u.x),
             mix(atlHash(i + vec2f(0.0, 1.0)), atlHash(i + vec2f(1.0, 1.0)), u.x), u.y);
}`;

function terrainWGSL(cloud: CloudCode | null): { [pointName: string]: string } {
  let defs = '';
  for (const s of SAMPLERS) defs += `var ${s}Sampler: sampler;\nvar ${s}: texture_2d<f32>;\n`;
  defs += 'var atlTilesSampler: sampler;\nvar atlTiles: texture_2d_array<f32>;\n';
  defs += NOISE_WGSL;
  if (cloud) defs += cloud.defs;

  let biomes = '';
  for (let i = 0; i < BIOME_LAYERS.length; i++) {
    const w = i === 0 ? 'aW0' : i <= 4 ? `aLA.${'xyzw'[i - 1]} * aK` : `aLB.${'xyzw'[i - 5]} * aK`;
    const second = VARIANT[i]
      ? `var t2: vec4f = textureSampleGrad(atlTiles, atlTilesSampler, aR * s, ${i}, aRx * s, aRy * s);
      t2 = select(t2, vec4f(uniforms.atlMean${i}.rgb, 0.5), dot(t2.rgb, vec3f(1.0)) < 0.02);
      t1 = mix(t1, t2, aVar);`
      : '';
    biomes += `
  var aT${i}: vec4f = vec4f(0.0);
  var aS${i}: f32 = -9.0;
  {
    let wI: f32 = ${w};
    if (wI > 0.003) {
      let s: f32 = uniforms.${slot('atlTile', i)};
      var t1: vec4f = textureSampleGrad(atlTiles, atlTilesSampler, aP * s, ${i}, aDx * s, aDy * s);
      t1 = select(t1, vec4f(uniforms.atlMean${i}.rgb, 0.5), dot(t1.rgb, vec3f(1.0)) < 0.02);
      ${second}
      aT${i} = t1;
      aS${i} = wI + uniforms.atlParams.z * (t1.a - 0.5);
    }
  }`;
  }
  biomes += `
  let aMx: f32 = max(max(max(aS0, aS1), max(aS2, aS3)), max(max(aS4, aS5), max(max(aS6, aS7), aS8)));`;
  for (let i = 0; i < BIOME_LAYERS.length; i++) biomes += `
  let aB${i}: f32 = max(0.0, aS${i} - aMx + uniforms.atlParams.w);`;
  biomes += `
  let aBs: f32 = ${BIOME_LAYERS.map((_, i) => `aB${i}`).join(' + ')};
  aCol = (${BIOME_LAYERS.map((_, i) => `aB${i} * aT${i}.rgb`).join(' + ')}) / aBs;
  aH = (${BIOME_LAYERS.map((_, i) => `aB${i} * aT${i}.a * uniforms.${slot('atlBump', i)}`).join(' + ')}) / aBs;`;

  const routes = routesCode(true);
  const body = `
var atlCo: vec4f = vec4f(0.0);
var atlBH: f32 = 0.0;
var atlWet: f32 = 0.0;
var atlRip: vec2f = vec2f(0.0);
{
  let aP: vec2f = fragmentInputs.vPositionW.xz;
  let aUV: vec2f = (aP - uniforms.atlField.xy) * uniforms.atlField.zw;
  var aLA: vec4f = textureSample(atlLcA, atlLcASampler, aUV);
  var aLB: vec4f = textureSample(atlLcB, atlLcBSampler, aUV);
  atlCo = textureSample(atlCoast, atlCoastSampler, aUV);
  let aBa: vec4f = textureSample(atlBorderA, atlBorderASampler, aUV);
  let aBb: vec4f = textureSample(atlBorderB, atlBorderBSampler, aUV);
  let aDx: vec2f = dpdx(aP);
  let aDy: vec2f = dpdy(aP);
  let aUpp: f32 = max(length(aDx), length(aDy));
  let aRot: mat2x2f = mat2x2f(0.7986, 0.6018, -0.6018, 0.7986);
  let aR: vec2f = aRot * aP * 0.73 + vec2f(13.7, 41.3);
  let aRx: vec2f = aRot * aDx * 0.73;
  let aRy: vec2f = aRot * aDy * 0.73;
  let aVar: f32 = smoothstep(0.36, 0.64, atlNoise(aP * uniforms.atlTileC.y));
  // lying snow raises the snow biome (the weather field's LYING channel)
${cloud ? lyingTerrainCode(true, 'atlCo.b') : 'var aLy: f32 = 0.0;'}
  let aSum: f32 = dot(aLA, vec4f(1.0)) + dot(aLB, vec4f(1.0));
  let aK: f32 = select(1.0, 1.0 / aSum, aSum > 1.0);
  let aW0: f32 = max(0.0, 1.0 - aSum);
  var aCol: vec3f = vec3f(0.0);
  var aH: f32 = 0.0;
${biomes}
  let aM: f32 = atlNoise(aP * uniforms.atlTileC.z);
  let aM2: f32 = atlNoise(aP * uniforms.atlTileC.z * 2.7 + vec2f(5.2, 1.3));
  aCol = aCol * (0.9 + 0.2 * aM);
  aCol = mix(aCol, aCol * vec3f(1.05, 1.0, 0.9), smoothstep(0.45, 0.85, aM2) * 0.6);
  let aU: f32 = atlCo.b * 2.0 - 1.0;
  let aSd: f32 = sign(aU) * aU * aU * 128.0;
  aCol = aCol * (1.0 - 0.2 * (1.0 - smoothstep(0.0, 0.7, aSd)) * step(-3.0, aSd));
  // --- the weather: cloud shade and fog patches on the LAND, before the
  // rivers, the realm paint and the ink (they stay crisp under a cloud)
${cloud ? cloud.code : ''}
${routes}

  let aMode: f32 = uniforms.atlMode.x;
  let aIx: vec4f = textureSampleLevel(atlIdx, atlIdxSampler, (aP - uniforms.atlIdxRect.xy) * uniforms.atlIdxRect.zw, 0.0);
  let aIdx: f32 = floor(aIx.r * 255.0 + 0.5) + 256.0 * floor(aIx.g * 255.0 + 0.5);
  let aRow: f32 = select(select(select(2.0, 1.0, aMode > 1.5), 0.0, aMode > 2.5), 3.0, aMode > 3.5);
  let aPal: vec4f = textureSampleLevel(atlPal, atlPalSampler, vec2f((aIdx + 0.5) * uniforms.atlMode.y, (aRow + 0.5) * 0.2), 0.0);
  let aHov: f32 = uniforms.atlRouteK2.z * step(0.5, aMode) * textureSampleLevel(atlPal, atlPalSampler, vec2f((aIdx + 0.5) * uniforms.atlMode.y, 0.9), 0.0).a;
  let aReach: f32 = uniforms.atlBumpC.y;
  let uK: f32 = aReach * (1.0 - atlCo.a);
  let uD: f32 = aReach * (1.0 - aBb.a);
  let uC: f32 = aReach * (1.0 - aBb.b);
  let dK: f32 = max(length((aBa.rg * 2.0 - vec2f(1.0)) * aReach), uK - 0.75);
  let dD: f32 = max(length((aBa.ba * 2.0 - vec2f(1.0)) * aReach), uD - 0.75);
  let dC: f32 = max(length((aBb.rg * 2.0 - vec2f(1.0)) * aReach), uC - 0.75);
  let dM: f32 = select(select(uK, uD, aMode > 1.5), uC, aMode > 2.5);
  let aPainty: f32 = step(0.5, aMode);
  let aGrad: f32 = clamp(aUpp * 14.0, 1.5, aReach - 0.5);
  let aFill: f32 = aPainty * aPal.a * (uniforms.atlMode.z + uniforms.atlMode.w * (1.0 - smoothstep(0.0, aGrad, dM)));
  let aLuma: f32 = dot(aCol, vec3f(0.3, 0.59, 0.11));
  let aLumaT: f32 = min(aLuma, 1.0 - 0.5 * aLy);
  let aPastel: vec3f = mix(aPal.rgb, vec3f(0.96, 0.93, 0.86), uniforms.atlBumpC.z);
  let aTint: vec3f = aPastel * clamp(uniforms.atlParams.y * aLumaT / max(dot(aPastel, vec3f(0.3, 0.59, 0.11)), 0.05), uniforms.atlParams.x, 3.0);
  aCol = mix(mix(aCol, vec3f(aLuma), uniforms.atlBumpC.w * aPainty * aPal.a), aTint, aFill);
  aCol = mix(aCol, min(aTint * 1.3 + vec3f(0.06, 0.05, 0.02), vec3f(1.0)), aHov * 0.5);
  aCol = mix(aCol, vec3f(0.93, 0.78, 0.36), aHov * 0.6 * (1.0 - smoothstep(0.0, aGrad, dM)));
  let aAA: f32 = aUpp * 0.75;
  let hwK: f32 = mix(clamp(0.9 * aUpp, 0.14, 1.0), clamp(1.8 * aUpp, 0.32, 2.6), aPainty);
  let lK: f32 = 1.0 - smoothstep(hwK - aAA, hwK + aAA, dK);
  let hwD: f32 = clamp(1.25 * aUpp, 0.22, 1.7);
  let lD: f32 = step(1.5, aMode) * (1.0 - smoothstep(hwD - aAA, hwD + aAA, dD));
  let hwC: f32 = clamp(0.8 * aUpp, 0.14, 1.0);
  let lC: f32 = step(2.5, aMode) * (1.0 - smoothstep(hwC - aAA, hwC + aAA, dC));
  let aInk: f32 = max(lK * mix(uniforms.atlInk.a, 0.92, aPainty), max(lD * 0.85, lC * 0.7));
  aCol = mix(aCol, uniforms.atlInk.rgb, aInk);
  baseColor = vec4f(aCol, baseColor.a);
  atlBH = aH;
}`;

  const light = `
{
  var aN: vec2f = atlCo.rg * 2.0 - vec2f(1.0);
  aN = sign(aN) * aN * aN;
  let aValid: f32 = step(0.02, dot(atlCo.rgb, vec3f(1.0)));
  let aNm: vec3f = normalize(vec3f(aN.x, sqrt(max(0.0, 1.0 - dot(aN, aN))), aN.y));
  normalW = normalize(mix(normalW, aNm, aValid));
  normalW = normalize(mix(normalW, normalize(vec3f(-atlRip.x, 1.0, -atlRip.y)), atlWet * 0.9));
}
{
  let gDpx: vec3f = dpdx(fragmentInputs.vPositionW);
  let gDpy: vec3f = dpdy(fragmentInputs.vPositionW);
  let gHx: f32 = dpdx(atlBH);
  let gHy: f32 = dpdy(atlBH);
  let gR1: vec3f = cross(gDpy, normalW);
  let gR2: vec3f = cross(normalW, gDpx);
  let gDet: f32 = dot(gDpx, gR1);
  let gRaw: vec3f = abs(gDet) * normalW - sign(gDet) * (gHx * gR1 + gHy * gR2);
  let gN: vec3f = select(normalW, normalize(gRaw), abs(gDet) > 1e-12);
  let gFade: f32 = clamp(1.0 - length(scene.vEyePosition.xyz - fragmentInputs.vPositionW) / uniforms.atlTileC.w, 0.0, 1.0);
  normalW = normalize(mix(normalW, gN, gFade));
}`;

  return {
    CUSTOM_FRAGMENT_DEFINITIONS: defs,
    CUSTOM_FRAGMENT_UPDATE_DIFFUSE: body,
    CUSTOM_FRAGMENT_BEFORE_LIGHTS: light,
  };
}

// ---------------------------------------------------------------------------
// The tile array
// ---------------------------------------------------------------------------

/**
 * Upload the nine tiles as one RGBA8 2D array (one binding). WebGL2's
 * generateMipmap fills every layer; WebGPU's raw-array mip generator fills
 * layer 0 only, so on WebGPU the CPU mips (biomeTiles.ts) are uploaded over
 * every level above 0 — and again on every heal.
 */
export function tileArrayTexture(scene: Scene, tiles: BiomeTiles): RawTexture2DArray {
  const tex = new RawTexture2DArray(
    tiles.mips[0],
    tiles.size,
    tiles.size,
    tiles.layers,
    Constants.TEXTUREFORMAT_RGBA,
    scene,
    true,
    false,
    Texture.TRILINEAR_SAMPLINGMODE,
  );
  tex.name = 'tex:atlas:tiles';
  tex.wrapU = Texture.WRAP_ADDRESSMODE;
  tex.wrapV = Texture.WRAP_ADDRESSMODE;
  tex.anisotropicFilteringLevel = 8;
  const webgpu = scene.getEngine().isWebGPU;
  const upload = () => {
    tex.update(tiles.mips[0]);
    if (webgpu) for (let l = 1; l < tiles.mips.length; l++) tex.updateMipLevel(tiles.mips[l], l);
  };
  if (webgpu) for (let l = 1; l < tiles.mips.length; l++) tex.updateMipLevel(tiles.mips[l], l);
  selfHealUpload(scene, () => !!tex.getInternalTexture(), upload);
  return tex;
}

// ---------------------------------------------------------------------------
// The mesh
// ---------------------------------------------------------------------------

/**
 * A grid mesh over `region` sampling the (reshaped) heightfield: positions
 * and normals only. Normals by central differences of the field — the
 * lighting normal comes from the baked normal map anyway; these only serve
 * StandardMaterial's vertex stage.
 *
 * The index buffer is laid out TILE BY TILE (`tiles` x `tiles`), one SubMesh
 * each with its own tight bounds. A million triangles in one submesh cost a
 * ray pick ~15 ms (every click picks the ground, down and up); tiled, a ray
 * only walks the few tiles whose boxes it crosses. The price is a draw call a
 * tile in view — 16 at the whole-map survey, fewer close in, where the
 * tiles off screen are culled.
 */
export function buildAtlasTerrainMesh(
  scene: Scene,
  hf: Heightfield,
  region: TerrainRegion,
  segmentsX: number,
  segmentsZ: number,
  tiles = 4,
): Mesh {
  const vx = segmentsX + 1;
  const vz = segmentsZ + 1;
  const positions = new Float32Array(vx * vz * 3);
  const normals = new Float32Array(vx * vz * 3);
  const indices = new Uint32Array(segmentsX * segmentsZ * 6);
  let p = 0;
  for (let gz = 0; gz < vz; gz++) {
    const wz = region.minZ + (gz / segmentsZ) * (region.maxZ - region.minZ);
    for (let gx = 0; gx < vx; gx++) {
      const wx = region.minX + (gx / segmentsX) * (region.maxX - region.minX);
      const y = hf.sample(wx, wz);
      const dx = hf.sample(wx + 1, wz) - hf.sample(wx - 1, wz);
      const dz = hf.sample(wx, wz + 1) - hf.sample(wx, wz - 1);
      const inv = 1 / Math.hypot(dx, 2, dz);
      positions[p] = wx;
      positions[p + 1] = y;
      positions[p + 2] = wz;
      normals[p] = -dx * inv;
      normals[p + 1] = 2 * inv;
      normals[p + 2] = -dz * inv;
      p += 3;
    }
  }
  // Babylon is left-handed: clockwise (seen from +Y) is the front face.
  let i = 0;
  const ranges: [number, number][] = [];
  for (let tz = 0; tz < tiles; tz++) {
    const z0 = Math.floor((tz * segmentsZ) / tiles);
    const z1 = Math.floor(((tz + 1) * segmentsZ) / tiles);
    for (let tx = 0; tx < tiles; tx++) {
      const x0 = Math.floor((tx * segmentsX) / tiles);
      const x1 = Math.floor(((tx + 1) * segmentsX) / tiles);
      const start = i;
      for (let gz = z0; gz < z1; gz++) {
        for (let gx = x0; gx < x1; gx++) {
          const a = gz * vx + gx;
          const b = a + 1;
          const c = a + vx;
          const d = c + 1;
          indices[i++] = a;
          indices[i++] = b;
          indices[i++] = c;
          indices[i++] = b;
          indices[i++] = d;
          indices[i++] = c;
        }
      }
      ranges.push([start, i - start]);
    }
  }
  const mesh = new Mesh('terrain', scene);
  const vd = new VertexData();
  vd.positions = positions;
  vd.normals = normals;
  vd.indices = indices;
  vd.applyToMesh(mesh);
  mesh.subMeshes = [];
  for (const [start, count] of ranges) new SubMesh(0, 0, vx * vz, start, count, mesh);
  mesh.freezeWorldMatrix();
  return mesh;
}

export interface AtlasTerrainMaterial {
  material: StandardMaterial;
  setMode(mode: number): void;
  /** Light the realm flagged in the palette's row 4 (or nothing). */
  setHover(on: boolean): void;
}

/** The terrain's StandardMaterial, dressed with the atlas plugin. */
export function atlasTerrainMaterial(
  scene: Scene,
  tex: AtlasTerrainTextures,
  params: AtlasTerrainParams,
): AtlasTerrainMaterial {
  const mat = new StandardMaterial('mat:atlas:terrain', scene);
  mat.specularColor = Color3.Black();
  // The floor under the sun and sky: the atmosphere's ambient (scene.
  // ambientColor) times this. Black — the StandardMaterial default — is what
  // turned every coast face turned from the sun into a black triangle.
  mat.ambientColor = new Color3(1.7, 1.7, 1.7);
  // ...and the lights' share scaled down so the sunlit side stays under
  // StandardMaterial's clamp at 1: a clamped lit side loses its hillshade.
  mat.diffuseColor = new Color3(0.76, 0.76, 0.76);
  const plugin = new AtlasTerrainPlugin(mat, tex, params);
  return {
    material: mat,
    setMode: (mode) => {
      plugin.mode = mode;
    },
    setHover: (on) => {
      plugin.hover = on ? 1 : 0;
    },
  };
}
