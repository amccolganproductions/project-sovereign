import type { AbstractEngine, AbstractMesh, BaseTexture, Material, MaterialDefines, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { Color3, MaterialPluginBase, Mesh, ShaderLanguage, StandardMaterial, VertexData } from '@babylonjs/core';
import { NAT_NOISE_GLSL, bumpGlsl } from './natureGlsl';
import { frontWinding } from './settlementMeshes';
import { NL, natureTileTexture } from './natureTiles';
import { pinGlslLights } from './people/gpuGate';

/**
 * STONE THAT IS STONE — triplanar, stratified rock for cliffs, crags,
 * outcrops and boulders.
 *
 * A cliff drawn from a heightmap is a curtain of near-vertical triangles: UVs
 * smear down it and a ground texture streaks into stripes. This samples the
 * painted rock tile three ways (from the world position, blended by the
 * normal) so stone keeps its grain at any angle, and lays STRATA over it:
 * bedding planes of uneven thickness, each its own tone, warped so they
 * wander along the face, with a dark crease under every ledge and a weathered
 * lip on its top; vertical joints break the beds into blocks; rain grime
 * hangs below the ledges; lichen and moss take the faces that look up.
 *
 * Shared, not wild-only: `ROCK_GLSL` is a function any nature material can
 * call (the wild ground calls it on its steep faces), and `RockSurfacePlugin`
 * dresses a StandardMaterial for rock meshes (boulders, tors, the cliff
 * face). The material must be built with forceGLSL (see natureGlsl.ts) and
 * bind the nature tile array as `natTiles`.
 *
 * Every rock in a place shares one look (`RockLook`): a chalk cliff is white
 * with flint bands, a granite tor grey and coarse, a sandstone face red.
 */

export interface RockLook {
  /** The stone's base colour (gamma, ~0.5-0.8). */
  tint: Color3;
  /** A second tone the beds alternate toward. */
  band: Color3;
  /** Mean thickness of a bed, metres. */
  bed: number;
  /** How strongly the beds show (0..1). */
  strata: number;
  /** Lichen/moss on up-facing stone (0..1). */
  moss: number;
}

export const ROCK_LOOKS: Record<string, RockLook> = {
  granite: { tint: new Color3(0.56, 0.55, 0.52), band: new Color3(0.48, 0.47, 0.45), bed: 2.4, strata: 0.35, moss: 0.5 },
  sandstone: { tint: new Color3(0.66, 0.5, 0.38), band: new Color3(0.58, 0.42, 0.32), bed: 1.1, strata: 0.85, moss: 0.35 },
  limestone: { tint: new Color3(0.92, 0.89, 0.82), band: new Color3(0.55, 0.52, 0.47), bed: 1.6, strata: 0.9, moss: 0.4 },
  chalk: { tint: new Color3(0.84, 0.83, 0.78), band: new Color3(0.72, 0.7, 0.66), bed: 1.8, strata: 0.5, moss: 0.25 },
  slate: { tint: new Color3(0.42, 0.43, 0.44), band: new Color3(0.36, 0.37, 0.39), bed: 0.7, strata: 0.6, moss: 0.45 },
};

/**
 * `vec4 natRock(vec3 P, vec3 N)`: rock albedo (gamma, .rgb) and a 0..1
 * height (.a) for relief. Reads uniforms `rockTint` (rgb, a = strata),
 * `rockBand` (rgb, a = 1/bed), `rockMisc` (x = moss) and the array `natTiles`.
 * Needs NAT_NOISE_GLSL before it.
 */
export const ROCK_GLSL = `
#ifndef NAT_ROCK_LIB
#define NAT_ROCK_LIB
vec4 natRock(vec3 P, vec3 N) {
  vec3 aN = abs(N);
  vec3 w = pow(aN, vec3(6.0));
  w /= (w.x + w.y + w.z + 1e-5);
  float tm = ${(1 / 4.5).toFixed(4)};
  // the beds, wandering along the face, of uneven thickness (a monotonic warp)
  float warp = natNoise(P.xz * 0.045) * 7.0 + natNoise(P.xz * 0.21 + 3.1) * 1.2;
  float sy0 = (P.y + warp) * rockBand.a;
  float sy = sy0 + 0.33 * sin(sy0 * 1.37) + 0.17 * sin(sy0 * 3.1 + 1.0);
  float bedId = floor(sy);
  float bf = fract(sy);
  // uneven thickness: squash the bed coordinate by a per-bed hash
  float bh = natHash(vec2(bedId, 7.3));
  float bh2 = natHash(vec2(bedId, 1.9));
  // grain stretched along the beds on the side projections
  vec2 sx = vec2(P.z, P.y * 1.8 + bh * 13.0) * tm;
  vec2 sz = vec2(P.x, P.y * 1.8 + bh * 13.0) * tm;
  vec4 tX = texture(natTiles, vec3(sx, ${NL.rock}.0));
  vec4 tZ = texture(natTiles, vec3(sz, ${NL.rock}.0));
  vec4 tY = texture(natTiles, vec3(P.xz * tm, ${NL.rock}.0));
  vec4 t = tX * w.x + tY * w.y + tZ * w.z;
  // a broad second read breaks the repeat
  vec4 tB = texture(natTiles, vec3(vec2(P.x + P.z, P.y * 1.5) * 0.051 + vec2(0.37, 0.11), ${NL.rock}.0));
  // the tile's grain at 60% (full strength it went blotchy under a front light)
  float shade = mix(1.0, t.r * 1.75, 0.6) * (0.9 + 0.2 * tB.g);
  vec3 col = mix(rockTint.rgb, rockBand.rgb, rockTint.a * (bh * 0.85 + 0.15 * bh2));
  // the ledge: a dark crease at the bed's foot, a lit lip at its top
  float side = 1.0 - smoothstep(0.55, 0.85, aN.y);
  // along the face (its own horizontal tangent), so joints run up every face alike
  vec2 tH = normalize(vec2(-N.z, N.x) + vec2(1e-4, 0.0));
  float along = dot(P.xz, tH);
  // the bedding plane: a crease of varying depth at the bed's foot, a weathered lip at its top
  float creaseW = 0.05 + 0.07 * natNoise(vec2(along * 0.35, bedId * 1.7));
  float crease = (1.0 - smoothstep(0.0, creaseW, bf)) * rockTint.a * side * (0.45 + 0.55 * natNoise(vec2(along * 0.8, bedId)));
  float lip = smoothstep(0.84, 0.98, bf) * rockTint.a * side;
  // joints: sparse, wandering cracks, only in some beds, never a brick bond
  float jw = along * (0.16 + 0.1 * bh2) + bh * 9.0 + (natNoise(vec2(P.y * 0.9, along * 0.2)) - 0.5) * 0.6;
  float jd = abs(fract(jw) - 0.5) * 2.0;
  float joint = (1.0 - smoothstep(0.0, 0.05, 1.0 - jd)) * side * step(0.55, natHash(vec2(floor(jw), bedId))) * (0.5 + 0.5 * bh);
  // rain grime hanging below the ledges, iron stain in streaks
  float grime = side * (1.0 - smoothstep(0.0, 0.7, bf)) * natNoise(vec2(along * 1.3, bedId)) * 0.5;
  float stain = side * smoothstep(0.62, 0.85, natNoise(vec2(along * 0.11, P.y * 0.015))) * 0.35;
  col *= shade;
  col *= 1.0 - 0.38 * crease - 0.3 * joint - 0.25 * grime;
  col = mix(col, col * vec3(0.95, 0.82, 0.66), stain);
  col *= 1.0 + 0.1 * lip;
  // weathering at the scale of the face: pale sun-bleached sheets, darker
  // fresh scars where a slab has come away — so a cliff in flat light still
  // has big shapes, not just grain
  float weath = natNoise(vec2(along * 0.025, P.y * 0.035) + 3.7) * 0.65 + natNoise(vec2(along * 0.07, P.y * 0.09)) * 0.35;
  col *= mix(1.0, 0.82 + 0.34 * weath, side);
  // sky fill on side-facing surfaces so shaded cliff faces do not read too dark
  col *= 1.0 + 0.25 * side;
  // the sea's wet band: dark, a little green with weed, ragged at its top
  if (rockMisc.z > 0.5) {
    float wetTop = rockMisc.y + 2.2 + 1.6 * natNoise(vec2(along * 0.15, 0.0)) + 0.6 * natNoise(P.xz * 0.9);
    float wet = 1.0 - smoothstep(wetTop - 0.8, wetTop, P.y);
    col = mix(col, col * vec3(0.42, 0.46, 0.44), wet);
    float weed = (1.0 - smoothstep(rockMisc.y + 0.2, rockMisc.y + 1.1, P.y)) * smoothstep(0.4, 0.7, natNoise(vec2(along * 0.8, P.y * 2.0)));
    col = mix(col, vec3(0.13, 0.16, 0.08), weed * 0.7);
  }
  // lichen and moss on stone that faces the sky (and the north)
  float up = smoothstep(0.35, 0.8, N.y) + 0.35 * smoothstep(0.2, 0.9, N.z) * side;
  float mn = natNoise(P.xz * 0.6 + P.y * 0.3) * 0.6 + natNoise(P.xz * 3.1) * 0.4;
  float moss = rockMisc.x * smoothstep(0.45, 0.7, mn) * clamp(up, 0.0, 1.0);
  col = mix(col, vec3(0.31, 0.37, 0.16) * (0.8 + 0.4 * mn), moss * 0.7);
  float h = t.a * 0.6 + bf * 0.25 * rockTint.a * side - crease * 0.4 - joint * 0.35;
  return vec4(col, clamp(h, 0.0, 1.0));
}
#endif
`;

/** Writes the uniforms ROCK_GLSL reads. `seaLevel`: rock below ~2 m over it is wet and dark. */
export function bindRockLook(ub: UniformBuffer, look: RockLook, seaLevel: number | null = null): void {
  ub.updateFloat4('rockTint', look.tint.r, look.tint.g, look.tint.b, look.strata);
  ub.updateFloat4('rockBand', look.band.r, look.band.g, look.band.b, 1 / look.bed);
  ub.updateFloat4('rockMisc', look.moss, seaLevel ?? 0, seaLevel === null ? 0 : 1, 0);
}
export const ROCK_UNIFORMS = ['rockTint', 'rockBand', 'rockMisc'];

/**
 * The plugin: a StandardMaterial (forceGLSL) drawn as rock. Vertex colours,
 * when the mesh has them, multiply the stone (a boulder half sunk in a bog is
 * darker at its foot).
 */
export class RockSurfacePlugin extends MaterialPluginBase {
  look: RockLook;
  private readonly tiles: BaseTexture;
  /** Relief in metres the rock's height stands for. */
  relief = 0.09;
  /** The sea's level when the place has one: rock just above it is wet. */
  seaLevel: number | null = null;

  constructor(material: Material, tiles: BaseTexture, look: RockLook) {
    super(material, 'RockSurface', 230, { NATROCK: false, ROCKMASK: false }, false);
    this.tiles = tiles;
    this.look = look;
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }
  override getClassName(): string {
    return 'RockSurfacePlugin';
  }
  override isCompatible(l: ShaderLanguage): boolean {
    return l === ShaderLanguage.GLSL;
  }
  override isReadyForSubMesh(_d: MaterialDefines, _s: Scene, _e: AbstractEngine): boolean {
    return this.tiles.isReady();
  }
  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _s: Scene, m: AbstractMesh): void {
    defines['NATROCK'] = true;
    // A mesh flagged `metadata.rockMask` carries DATA in its vertex colours, not
    // a tint: R wet, G grass, B earth (the cliff face's lip and foot).
    defines['ROCKMASK'] = !!(m.metadata as { rockMask?: boolean } | null)?.rockMask;
  }
  override getSamplers(samplers: string[]): void {
    samplers.push('natTiles');
  }
  override getActiveTextures(a: BaseTexture[]): void {
    a.push(this.tiles);
  }
  override hasTexture(t: BaseTexture): boolean {
    return t === this.tiles;
  }
  override getUniforms(_l?: ShaderLanguage) {
    const names = [...ROCK_UNIFORMS, 'rockRelief'];
    return {
      ubo: names.map((name) => ({ name, size: 4, type: 'vec4' })),
      vertex: '',
      fragment: names.map((n) => `uniform vec4 ${n};`).join('\n'),
    };
  }
  override bindForSubMesh(ub: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    bindRockLook(ub, this.look, this.seaLevel);
    ub.updateFloat4('rockRelief', this.relief, 0, 0, 0);
    ub.setTexture('natTiles', this.tiles);
  }
  override getCustomCode(shaderType: string, _l?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'fragment') return null;
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: `uniform highp sampler2DArray natTiles;\n${NAT_NOISE_GLSL}${ROCK_GLSL}`,
      CUSTOM_FRAGMENT_UPDATE_DIFFUSE: `
float rkH = 0.0;
{
  vec3 P = vPositionW;
  vec4 rk = natRock(P, normalize(vNormalW));
  rkH = rk.a * rockRelief.x;
#if defined(ROCKMASK) && defined(VERTEXCOLOR)
  vec3 mk = baseColor.rgb;   // the masks, not a tint
  baseColor.rgb = vec3(1.0);
  // turf rolling over the lip, then crumbled earth, then rock
  float nA = natNoise(P.xz * 0.7 + P.y * 0.5);
  float nB = natNoise(P.xz * 2.3 - P.y * 1.1);
  // the turf hanging over the brow is the GROUND's grass (the same tile at the same scale as the
  // wild ground's P.xz / 2.4, wrapped down the brow), graded to the ground's turf and a little in
  // its own shade — never a flat, blurry green (bug 10-29)
  vec3 Nt = abs(normalize(vNormalW));
  vec3 gTop = texture(natTiles, vec3(P.xz / 2.4, ${NL.grass}.0)).rgb;
  vec3 gSide = texture(natTiles, vec3(vec2(P.x + P.z, P.y * 1.6) / 2.4, ${NL.grass}.0)).rgb;
  vec3 turfT = mix(gSide, gTop, smoothstep(0.35, 0.75, Nt.y));
  float tLum = dot(turfT, vec3(0.3, 0.59, 0.11));
  vec3 turf = mix(turfT * vec3(1.5, 1.42, 2.3), vec3(tLum) * vec3(1.5, 1.45, 1.2), 0.25) * (0.82 + 0.2 * nB);
  vec3 earth = vec3(0.37, 0.31, 0.24) * (0.75 + 0.4 * nA);
  float g = smoothstep(0.35, 0.65, mk.g + (nA - 0.5) * 0.5);
  float e = smoothstep(0.3, 0.6, mk.b + (nB - 0.5) * 0.5) * (1.0 - g);
  rk.rgb = mix(rk.rgb, earth, e);
  rk.rgb = mix(rk.rgb, turf, g);
  rkH = mix(rkH, nB * 0.05, max(g, e));
  rk.rgb *= mix(1.0, 0.55, mk.r);
#endif
  baseColor.rgb *= rk.rgb;
}`,
      CUSTOM_FRAGMENT_BEFORE_LIGHTS: bumpGlsl('rkH', '90.0'),
    };
  }
}

/** A rock material for `scene` with `look` (one per look and scene). */
export function rockMaterial(scene: Scene, name: string, look: RockLook): StandardMaterial {
  const m = new StandardMaterial(name, scene, true);
  m.diffuseColor = Color3.White();
  m.specularColor = new Color3(0.04, 0.04, 0.04);
  m.specularPower = 24;
  m.ambientColor = Color3.White();
  pinGlslLights(m, scene); // 8, or 7 on WebGPU's 12-buffer limit (gpuGate)
  new RockSurfacePlugin(m, natureTileTexture(scene), look);
  return m;
}

// ---------------------------------------------------------------------------
// Rock models — faceted (the house's low-poly hand), unit-ish size
// ---------------------------------------------------------------------------

type V3 = [number, number, number];

function hashf(a: number, b: number, c: number): number {
  const n = Math.sin(a * 127.1 + b * 311.7 + c * 74.7) * 43758.5453;
  return n - Math.floor(n);
}
function noise3(x: number, y: number, z: number, seed: number): number {
  const xi = Math.floor(x);
  const yi = Math.floor(y);
  const zi = Math.floor(z);
  const fx = x - xi;
  const fy = y - yi;
  const fz = z - zi;
  const u = fx * fx * (3 - 2 * fx);
  const v = fy * fy * (3 - 2 * fy);
  const w = fz * fz * (3 - 2 * fz);
  const h = (i: number, j: number, k: number) => hashf(xi + i + seed * 13.1, yi + j, zi + k);
  const l = (a: number, b: number, t: number) => a + (b - a) * t;
  return l(
    l(l(h(0, 0, 0), h(1, 0, 0), u), l(h(0, 1, 0), h(1, 1, 0), u), v),
    l(l(h(0, 0, 1), h(1, 0, 1), u), l(h(0, 1, 1), h(1, 1, 1), u), v),
    w,
  );
}

/** Icosahedron subdivided `n` times, unit radius. */
function icosphere(n: number): { pos: V3[]; tri: [number, number, number][] } {
  const t = (1 + Math.sqrt(5)) / 2;
  let pos: V3[] = [
    [-1, t, 0], [1, t, 0], [-1, -t, 0], [1, -t, 0],
    [0, -1, t], [0, 1, t], [0, -1, -t], [0, 1, -t],
    [t, 0, -1], [t, 0, 1], [-t, 0, -1], [-t, 0, 1],
  ].map((p) => {
    const l = Math.hypot(p[0], p[1], p[2]);
    return [p[0] / l, p[1] / l, p[2] / l] as V3;
  });
  let tri: [number, number, number][] = [
    [0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11],
    [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8],
    [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9],
    [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1],
  ];
  for (let s = 0; s < n; s++) {
    const cache = new Map<string, number>();
    const mid = (a: number, b: number) => {
      const k = a < b ? `${a}_${b}` : `${b}_${a}`;
      const had = cache.get(k);
      if (had !== undefined) return had;
      const p = pos[a];
      const q = pos[b];
      const m: V3 = [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2, (p[2] + q[2]) / 2];
      const l = Math.hypot(m[0], m[1], m[2]);
      pos.push([m[0] / l, m[1] / l, m[2] / l]);
      cache.set(k, pos.length - 1);
      return pos.length - 1;
    };
    const next: [number, number, number][] = [];
    for (const [a, b, c] of tri) {
      const ab = mid(a, b);
      const bc = mid(b, c);
      const ca = mid(c, a);
      next.push([a, ab, ca], [b, bc, ab], [c, ca, bc], [ab, bc, ca]);
    }
    tri = next;
    pos = pos.slice();
  }
  return { pos, tri };
}

/** Flat-shaded mesh from positions and outward triangles. */
function facetMesh(scene: Scene, name: string, pos: V3[], tri: [number, number, number][], colourOf?: (p: V3, n: V3) => [number, number, number]): Mesh {
  const P: number[] = [];
  const N: number[] = [];
  const C: number[] = [];
  const I: number[] = [];
  // Winding decided per triangle against its outward normal and Babylon's
  // measured front face (settlementMeshes.frontWinding), never by hand.
  const ws = frontWinding();
  for (const [a, b, c] of tri) {
    const pa = pos[a];
    const pb = pos[b];
    const pc = pos[c];
    const u: V3 = [pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]];
    const v: V3 = [pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]];
    let n: V3 = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
    const l = Math.hypot(n[0], n[1], n[2]) || 1;
    n = [n[0] / l, n[1] / l, n[2] / l];
    const cen: V3 = [(pa[0] + pb[0] + pc[0]) / 3, (pa[1] + pb[1] + pc[1]) / 3, (pa[2] + pb[2] + pc[2]) / 3];
    // the outward normal points away from the rock's middle
    const outward = n[0] * cen[0] + n[1] * (cen[1] - 0.3) + n[2] * cen[2] >= 0;
    if (!outward) n = [-n[0], -n[1], -n[2]];
    // (b-a)x(c-a) is along +n when `outward`; front iff that agrees with ws
    const order: V3[] = (outward ? 1 : -1) * ws >= 0 ? [pa, pb, pc] : [pa, pc, pb];
    const base = P.length / 3;
    for (const p of order) {
      P.push(p[0], p[1], p[2]);
      N.push(n[0], n[1], n[2]);
      const col = colourOf ? colourOf(p, n) : [1, 1, 1];
      C.push(col[0], col[1], col[2], 1);
    }
    I.push(base, base + 1, base + 2);
  }
  const m = new Mesh(name, scene);
  const vd = new VertexData();
  vd.positions = P;
  vd.normals = N;
  vd.colors = C;
  vd.indices = I;
  vd.applyToMesh(m);
  return m;
}

export type RockShape = 'boulder' | 'slab' | 'block';

/**
 * A rock model, about 1 m across, base at y = 0 (sunk 0.15 below), seeded.
 * - boulder: a rounded, lumpy stone (glacial erratic, talus).
 * - slab: a flat bedded stone, wider than tall, with stepped facets (a tor's
 *   course, a ledge on a hillside).
 * - block: an angular fallen block from a cliff.
 * Faceted; the bottom flattened; darkened toward the foot by vertex colour
 * (the ground's damp and shadow), so it sits IN the ground, not on it.
 */
export function createRock(scene: Scene, name: string, shape: RockShape, seed: number): Mesh {
  const { pos, tri } = icosphere(shape === 'boulder' ? 2 : 1);
  const out: V3[] = pos.map(([x, y, z]) => {
    let px = x;
    let py = y;
    let pz = z;
    const n1 = noise3(x * 1.3 + seed, y * 1.3, z * 1.3, seed) - 0.5;
    const n2 = noise3(x * 3.1, y * 3.1 + seed, z * 3.1, seed + 3) - 0.5;
    if (shape === 'boulder') {
      const k = 1 + n1 * 0.45 + n2 * 0.18;
      px *= k * 0.55;
      py *= k * 0.42;
      pz *= k * 0.5;
    } else if (shape === 'slab') {
      const k = 1 + n1 * 0.3 + n2 * 0.1;
      px *= k * 0.62;
      pz *= k * 0.55;
      // stepped beds: quantise height into courses
      py = Math.round(y * 2.2) / 2.2;
      py *= 0.3 * (1 + n2 * 0.2);
    } else {
      // block: push toward a box
      const m = Math.max(Math.abs(x), Math.abs(y), Math.abs(z));
      const k = (1 / Math.max(0.6, m)) * 0.5 * (1 + n1 * 0.25);
      px *= k * 1.05;
      py *= k * 0.8;
      pz *= k * 0.9;
    }
    // flatten the bottom
    if (py < -0.05) py = -0.05 + (py + 0.05) * 0.15;
    return [px, py + 0.12, pz];
  });
  const minY = Math.min(...out.map((p) => p[1]));
  const maxY = Math.max(...out.map((p) => p[1]));
  return facetMesh(scene, name, out, tri, (p) => {
    const t = (p[1] - minY) / Math.max(1e-3, maxY - minY);
    const k = 0.62 + 0.38 * Math.min(1, t * 1.6);
    return [k, k, k * 0.98];
  });
}
