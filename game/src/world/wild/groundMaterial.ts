import type { AbstractEngine, AbstractMesh, BaseTexture, Material, MaterialDefines, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { Color3, MaterialPluginBase, ShaderLanguage, StandardMaterial } from '@babylonjs/core';
import { NAT_NOISE_GLSL, bumpGlsl } from '../../render/natureGlsl';
import { NL, natureTileTexture } from '../../render/natureTiles';
import { ROCK_GLSL, ROCK_UNIFORMS, bindRockLook, type RockLook } from '../../render/triplanarRock';
import { ROAD_FAR, PATH_FAR } from './groundField';
import { CLOUD_METRES, CLOUD_UNIFORMS, bindCloudShadow, cloudShadowCode } from '../../render/cloudShadow';
import { pinGlslLights } from '../../render/people/gpuGate';

/** The sky's cloud shade on this ground and its far ring (GLSL: the wild
 *  materials are WebGL-only); one pattern, so the ring meets the near ground. */
const CLOUD = cloudShadowCode(false, 'light');

/**
 * THE WILD GROUND — the terrain's own material: one StandardMaterial (so the
 * house grade, the fog, the clock's light and the sun's cascaded shadows
 * land on it as on every other surface) with a plugin that draws the ground
 * per pixel:
 *
 *   turf (two reads of the grass tile at incommensurate scales, the second
 *   turned 37 degrees, so the repeat never lines up), tinted by the season
 *   and drifting in tone over tens of metres; heath, the wood's floor, wet
 *   margins and mud, sand or shingle where the sea works, scree where the
 *   ground is stony or steepening, all HEIGHT-blended (a stone stands out of
 *   the grass, sand fills between pebbles); and stone on the steep faces —
 *   triplanar and stratified (render/triplanarRock.ts), so a cliff is a
 *   bedded rock face, never a smeared green wall.
 *
 *   Roads from the fields' distance-to-centre-line: a carriageway of earth
 *   (a king's road metalled with gravel), two wheel ruts at the cart's gauge
 *   — darker, wetter, sunk — a grass crown down the middle of a track, and a
 *   trodden verge either side. Paths: a worn earth line fading into flattened
 *   turf. Yards and doorsteps wear bare. The dark foot of every wall and
 *   stone, and the occlusion of hollows, the cliff's foot and the canopy.
 *
 *   Relief from the blended tile heights and the road's profile as a
 *   surface-gradient bump: no tangents, no normal map, no vertex buffer.
 */

export interface GroundSeason {
  /** Grass tint (multiplies the turf). */
  grass: Color3;
  /** Dry/brown patches' tint. */
  dry: Color3;
  /** How much of the turf is dry (0..1). */
  dryness: number;
  /** Heath tint. */
  heath: Color3;
  /** Wood floor tint. */
  forest: Color3;
}

export interface GroundLookWild {
  rock: RockLook;
  season: GroundSeason;
  /** 0 = sand, 1 = shingle on the shore. */
  shingle: number;
  /** The sea's level, if any (rock just above it is wet). */
  sea?: number | null;
  /** 0..1: the thrift and the sea-campion in flower (May to August). */
  bloom?: number;
  /**
   * THE HIGH GROUND (S2): the y altitude is measured against (the snow line,
   * or the foothills' notional one) and how high the biome is (1 a mountain
   * or a pass, 0.45 the foothills, 0 the lowland: rock comes out on gentler
   * ground and the turf goes alpine).
   */
  high?: { line: number; k: number } | null;
  /** A quarry's face (S2): the site, the unit way to the face, its half width and reach. */
  quarry?: { x: number; z: number; dx: number; dz: number; hw: number; reach: number } | null;
  /** A Griffon's Peak's eyrie (S2): where it stands, its radius and the crag top's y. */
  peak?: { x: number; z: number; r: number; y: number } | null;
  /** BUILT GROUND (PLAN_WILD W1): field U's rect [x0, z0, 1/span, 1/span] and the built extent [x0, z0, x1, z1];
   *  (R4) where the king's road is setts: a disc [x, z, r] and the road's way through it [tx, tz] (beyond it, earth). */
  built?: {
    rect: [number, number, number, number]; ext: [number, number, number, number]; pave?: [number, number, number, number, number] | null;
    /** (PLAN_ESTATES E6) the ploughland's crop this month: its colour and how bare the soil lies (0 a standing crop,
     *  1 the plough's), when an estate's fields are laid (groundField T). */
    tilth?: [number, number, number, number] | null;
  } | null;
  /** (final review #1) An estate's scene: its lowland banks down to fresh water are earth (groundField's wet margin),
   *  never stone. Estates only, for now: the user decides on the A/B whether every scene takes it. */
  earthBanks?: boolean;
}

interface GroundTex {
  tiles: BaseTexture;
  a: BaseTexture;
  b: BaseTexture;
  c: BaseTexture;
  /** The coast (groundField D): wrack, storm ridge, salt turf, thrift. */
  d: BaseTexture;
  /** The high ground (groundField E): gully, scree apron, alpine turf. */
  e: BaseTexture;
  /** Built ground (groundField BuiltGround): paved, wear, the wall's foot, which floor. Absent: open country. */
  u?: BaseTexture;
  /** (PLAN_ESTATES E6) An estate's ploughland (groundField T); absent elsewhere. */
  t?: BaseTexture;
}

const T = (layer: number, uv: string) => `texture(natTiles, vec3(${uv}, ${layer}.0))`;

/** THE KING'S ROAD on built ground (PLAN_CT2 R3, R4): `?kroad=earth` lays no setts at all (no pave zone), for an A/B. */
export const KING_ROAD_LOOK: 'setts' | 'earth' =
  typeof location !== 'undefined' && new URLSearchParams(location.search).get('kroad') === 'earth' ? 'earth' : 'setts';

/**
 * WORN SETTS (PLAN_CT2 R4; the user: not "a cobblestone brush in MS paint ... painted on rather than a used road").
 * wgFrame: a paving's own metres about `c` (x along the way `t`, y across it): ONE frame per paving, given by the CPU
 * (a per-pixel frame from the distance field's gradient swirled - 8-bit, a V at the crown). wgSetts: courses ACROSS
 * the way in an irregular bond, each stone its own tone (the setts tile read coarse at the stone, its grain within),
 * domed (the height in .a: the ground's bump), joints sunk and filled with dirt (`mud`), polished smooth and darker
 * along `wear`, sunk and then MISSING toward the margin (`edge` 0..1; `gone` = 1: the earth beneath shows). Joints
 * fade by the pixel's footprint, so a far road never shimmers.
 */
const SETTS_GLSL = `
vec2 wgFrame(vec2 p, vec2 c, vec2 t) {
  vec2 r = p - c;
  return vec2(dot(r, t), dot(r, vec2(-t.y, t.x)));
}
vec4 wgSetts(vec2 q, float edge, float wear, float mud, vec4 er, out float gone) {
  // (R4b; the user: "uniform rectangles in rigid rows") courses that WANDER and vary in width (a slow warp of the
  // course coordinate), stones of varying length along each (each joint jittered), corners worn round, each outline
  // wobbled: roughly squared setts, no two alike
  float cx = q.x / 0.23 + (natNoise(q * vec2(0.5, 0.11) + 3.1) - 0.5) * 1.3 + (natNoise(q * 2.3 + 8.7) - 0.5) * 0.18;
  float row = floor(cx);
  float fx = fract(cx);
  float s = q.y / 0.3 + natHash(vec2(row, 3.7)) * 7.0;
  float k = floor(s);
  float b0 = k + (natHash(vec2(row, k)) - 0.5) * 0.55;
  float lt = step(s, b0);
  float kk = k - lt;
  float lo = mix(b0, kk + (natHash(vec2(row, kk)) - 0.5) * 0.55, lt);
  float hi = mix(kk + 1.0 + (natHash(vec2(row, kk + 1.0)) - 0.5) * 0.55, b0, lt);
  vec2 id = vec2(row, kk);
  float h1 = natHash(id + 0.5);
  float h2 = natHash(id * 1.7 + 11.3);
  float h3 = natHash(id * 2.3 + 5.1);
  vec2 e = vec2(min(fx, 1.0 - fx) * 0.23, min(s - lo, hi - s) * 0.3) - vec2(h3, h1) * 0.012;
  float rr = 0.04 + 0.05 * h3;
  float de = rr - length(max(vec2(rr) - e, 0.0)) + max(min(e.x, e.y) - rr, 0.0);
  de += (natNoise(q * 8.0 + h2 * 37.0) - 0.5) * 0.03 + (natNoise(q * 23.0) - 0.5) * 0.008;
  float aa = clamp(fwidth(q.x) * 1.2, 0.003, 0.3);
  mud = clamp(mud + 0.45 * edge, 0.0, 1.0);
  float jw = mix(0.01, 0.03, mud) * (1.0 - 0.35 * wear) * (0.75 + 0.5 * h2);
  // (soft, not a step: a hard per-pixel cut where edge crosses a stone's own threshold read as pixel stairs)
  float sunk = smoothstep(h2 - 0.08, h2 + 0.08, edge * 1.3);
  gone = smoothstep(h2 - 0.08, h2 + 0.08, edge * 1.15 - 0.3);
  float stone = smoothstep(jw - aa, jw + aa, de) * (1.0 - 0.3 * sunk);
  // a low dome (a soft crown, no hard rim: the highlights were harsh), flattened where the wheels polish it
  float dd = clamp(de / 0.11, 0.0, 1.0);
  float dome = dd * (2.0 - dd) * (1.0 - 0.75 * wear) * (1.0 - 0.5 * sunk);
  // ONE warm-grey family: each stone's cast from the tile, gently; its tone within +-12%; a broad mottle over metres
  // (so a far paving is broken and warm, never one flat grey); grain within
  vec3 tint = textureLod(natTiles, vec3(id * 0.173 + 0.31, ${NL.setts}.0), 5.0).rgb;
  float tl = max(dot(tint, vec3(0.333)), 0.05);
  vec3 grain = texture(natTiles, vec3(q / 1.9, ${NL.setts}.0)).rgb;
  float mot = natNoise(q * 0.32 + 7.0) * 0.6 + natNoise(q * 1.1 + 2.0) * 0.4;
  vec3 sc = vec3(0.5, 0.47, 0.42) * mix(vec3(1.0), tint / tl, 0.35) * (0.84 + 0.32 * h1) * (0.9 + 0.2 * dot(grain, vec3(0.333)));
  sc *= 0.78 + 0.4 * mot;
  // the wheel line and the crown: polished smooth, darker, greasier (less colour)
  sc = mix(sc, vec3(dot(sc, vec3(0.333))) * vec3(0.87, 0.84, 0.8), wear * 0.5);
  sc *= (0.9 + 0.14 * dome) * (1.0 - 0.15 * sunk);
  // dirt over the stones in patches and lapping their flanks where it is muddy (the edges, the low spots)
  float dirt = clamp(smoothstep(0.5, 0.8, natNoise(q * 0.21 + 1.7) * 0.7 + mot * 0.3) * 0.55 + mud * (1.0 - dome) * 0.55, 0.0, 0.85);
  sc = mix(sc, er.rgb * 0.92, dirt * (1.0 - 0.6 * wear));
  // the joints: dark earth, never black; packed with grime in the worn band
  vec3 jc = mix(mix(vec3(0.3, 0.27, 0.22), er.rgb * 0.82, mud), sc * 0.62, wear * 0.3);
  return vec4(mix(jc, sc, stone), mix(0.22, 0.5 + 0.32 * dome, stone));
}
`;

/**
 * (R4b; the user: the road "looks crumpled") A PAVING IS LIT BY THE LAND'S SMOOTHED NORMAL: the 1 m mesh's normals follow
 * every fold of the heightmap, and the setts on them read as a crumpled sheet. Under paving (wgFlat) the normal is the
 * heights' own over 2.5 m each way (four taps of the height texture); the stones' relief (the bump) goes on top of it.
 */
const SMOOTH_GLSL = `
#ifdef WILDBUILT
if (wgFlat > 0.0 && wgHRect.z > 0.0) {
  vec2 hP = vPositionW.xz;
  float hS = 2.5;
  float hx = texture(wgHeightT, (hP + vec2(hS, 0.0) - wgHRect.xy) * wgHRect.zw).r - texture(wgHeightT, (hP - vec2(hS, 0.0) - wgHRect.xy) * wgHRect.zw).r;
  float hz = texture(wgHeightT, (hP + vec2(0.0, hS) - wgHRect.xy) * wgHRect.zw).r - texture(wgHeightT, (hP - vec2(0.0, hS) - wgHRect.xy) * wgHRect.zw).r;
  normalW = normalize(mix(normalW, normalize(vec3(-hx, 2.0 * hS, -hz)), wgFlat));
}
#endif
`;

export class WildGroundPlugin extends MaterialPluginBase {
  look: GroundLookWild;
  private readonly t0 = performance.now();
  private readonly tex: GroundTex;
  private readonly rect: [number, number, number, number];
  /** (R4b) the terrain's heights (WildTerrain.heightTexture) and their rect: the paving's smoothed normal. */
  private height: { tex: BaseTexture; rect: [number, number, number, number] } | null = null;

  constructor(material: Material, tex: GroundTex, rect: [number, number, number, number], look: GroundLookWild) {
    super(material, 'WildGround', 220, { WILDGROUND: false, SNOWMASK: false, SNOWLINEVAR: false, WILDBUILT: false }, false);
    this.tex = tex;
    this.rect = rect;
    this.look = look;
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }
  override getClassName(): string {
    return 'WildGroundPlugin';
  }
  /** (R4b) Built ground only: the heights, so a paving is lit by the land's smoothed normal, not the 1 m facets. */
  setHeight(tex: BaseTexture, rect: [number, number, number, number]): void {
    this.height = { tex, rect };
  }
  override isCompatible(l: ShaderLanguage): boolean {
    return l === ShaderLanguage.GLSL;
  }
  override isReadyForSubMesh(_d: MaterialDefines, _s: Scene, _e: AbstractEngine): boolean {
    const t = this.tex;
    return t.tiles.isReady() && t.a.isReady() && t.b.isReady() && t.c.isReady() && t.d.isReady() && t.e.isReady() && (!t.u || t.u.isReady());
  }
  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    defines['WILDGROUND'] = true;
    defines['SNOWMASK'] = true;
    defines['SNOWLINEVAR'] = true;
    // the built ground's branch is compiled only into a settlement's ground: open country's program is unchanged
    defines['WILDBUILT'] = !!this.tex.u;
  }
  override getSamplers(s: string[]): void {
    s.push('natTiles', 'wgFieldA', 'wgFieldB', 'wgFieldC', 'wgFieldD', 'wgFieldE');
    if (this.tex.u) s.push('wgFieldU', 'wgHeightT', 'wgFieldT');
  }
  override getActiveTextures(a: BaseTexture[]): void {
    a.push(this.tex.tiles, this.tex.a, this.tex.b, this.tex.c, this.tex.d, this.tex.e);
    if (this.tex.u) a.push(this.tex.u);
    if (this.tex.u && this.tex.t) a.push(this.tex.t);
    if (this.tex.u && this.height) a.push(this.height.tex);
  }
  override hasTexture(t: BaseTexture): boolean {
    return t === this.tex.tiles || t === this.tex.a || t === this.tex.b || t === this.tex.c || t === this.tex.d || t === this.tex.e || (!!this.tex.u && t === this.tex.u) || (!!this.tex.t && t === this.tex.t) || (!!this.height && t === this.height.tex);
  }
  override getUniforms(_l?: ShaderLanguage) {
    const names = ['wgRect', 'wgGrass', 'wgDry', 'wgHeath', 'wgForest', 'wgMisc', 'wgHigh', 'wgQuarry', 'wgQuarry2', 'wgPeak', ...ROCK_UNIFORMS, ...CLOUD_UNIFORMS, ...(this.tex.u ? ['wgURect', 'wgUExt', 'wgPave0', 'wgPave1', 'wgHRect', 'wgTilth'] : [])];
    return {
      ubo: names.map((name) => ({ name, size: 4, type: 'vec4' })),
      vertex: '',
      fragment: names.map((n) => `uniform vec4 ${n};`).join('\n'),
    };
  }
  override bindForSubMesh(ub: UniformBuffer, scene: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    bindCloudShadow(ub, scene, { ...CLOUD_METRES, mode: 'light' }, this.t0);
    const L = this.look;
    {
      const hi = L.high;
      ub.updateFloat4('wgHigh', hi?.line ?? 0, hi?.k ?? 0, L.earthBanks ? 1 : 0, 0);
      const q = L.quarry;
      ub.updateFloat4('wgQuarry', q?.x ?? 0, q?.z ?? 0, q?.dx ?? 0, q?.dz ?? 0);
      ub.updateFloat4('wgQuarry2', q?.hw ?? 0, q?.reach ?? 0, q ? 1 : 0, 0);
      const pk = L.peak;
      ub.updateFloat4('wgPeak', pk?.x ?? 0, pk?.z ?? 0, pk?.r ?? 0, pk ? pk.y : -1e5);
    }
    const S = L.season;
    ub.updateFloat4('wgRect', this.rect[0], this.rect[1], this.rect[2], this.rect[3]);
    ub.updateFloat4('wgGrass', S.grass.r, S.grass.g, S.grass.b, S.dryness);
    ub.updateFloat4('wgDry', S.dry.r, S.dry.g, S.dry.b, 1);
    ub.updateFloat4('wgHeath', S.heath.r, S.heath.g, S.heath.b, 1);
    ub.updateFloat4('wgForest', S.forest.r, S.forest.g, S.forest.b, 1);
    ub.updateFloat4('wgMisc', L.shingle, L.bloom ?? 0, 0, 0);
    bindRockLook(ub, L.rock, L.sea ?? null);
    ub.setTexture('natTiles', this.tex.tiles);
    ub.setTexture('wgFieldA', this.tex.a);
    ub.setTexture('wgFieldB', this.tex.b);
    ub.setTexture('wgFieldC', this.tex.c);
    ub.setTexture('wgFieldD', this.tex.d);
    ub.setTexture('wgFieldE', this.tex.e);
    if (this.tex.u) {
      const bu = L.built;
      ub.updateFloat4('wgURect', ...(bu?.rect ?? [0, 0, 0, 0]));
      // (no extent given: an empty box, nothing inside it)
      ub.updateFloat4('wgUExt', ...(bu?.ext ?? [0, 0, -1, -1]));
      const pv = KING_ROAD_LOOK === 'earth' ? null : bu?.pave ?? null;
      ub.updateFloat4('wgPave0', pv?.[0] ?? 0, pv?.[1] ?? 0, pv?.[2] ?? 0, pv ? 1 : 0);
      ub.updateFloat4('wgPave1', pv?.[3] ?? 1, pv?.[4] ?? 0, 0, 0);
      // (E6) an estate's crop this month: w < 0 = no ploughland laid
      ub.updateFloat4('wgTilth', ...(bu?.tilth ?? [0, 0, 0, -1]));
      ub.setTexture('wgFieldU', this.tex.u);
      ub.setTexture('wgFieldT', this.tex.t ?? this.tex.e);
      // (no heights given: the paving keeps the mesh's own normal; field A stands in at the sampler)
      const h = this.height;
      ub.updateFloat4('wgHRect', ...(h ? h.rect : ([0, 0, 0, 0] as [number, number, number, number])));
      ub.setTexture('wgHeightT', h ? h.tex : this.tex.a);
    }
  }
  override getCustomCode(shaderType: string, _l?: ShaderLanguage): Nullable<{ [p: string]: string }> {
    if (shaderType !== 'fragment') return null;
    // BUILT GROUND (PLAN_WILD W1): three pieces spliced into the body only when field U is bound,
    // so open country's shader source is the same text as before, character for character
    const B = this.tex.u
      ? {
          ways: `#ifdef WILDBUILT
  // the settlement's own ground (field U): a way on its setts has no ruts and no grass crown; an earth way keeps
  // them, a POI's cart track (PLAN_WILD W5)
  vec2 wbUv = clamp((P.xz - wgURect.xy) * wgURect.zw, 0.0, 0.9999);
  vec4 fU = texture(wgFieldU, wbUv);
  // (no setts up a steep FACE - a revetment, a scarp, past ~25 deg - which stays earth and rock; a finer gate on
  // the 3 m grade, D3's 1:8, would read the 1 m mesh's normal noise and break the paving into patches)
  float wbSteep = 1.0 - smoothstep(0.09, 0.18, slope);
  float wbIn = (1.0 - smoothstep(-0.05, 0.6, 8.0 - 12.0 * fU.r)) * wbSteep;
  rut *= 1.0 - wbIn;
  crown *= 1.0 - wbIn;
#endif
`,
          // THE KING'S ROAD (PLAN_CT2 R3; the user, round 6: the painted road "looks splotchy"): ONE look from the
          // gate to the map's edge, in the square and out. Field U no longer paves it (settlementLand layLandField),
          // so there is no seam where the square ends and no shingle where a slope tripped U's steep gate.
          // (R4; the user, round 7: "still the old king's road painted on", "a ruler-straight strip") SETTS only where
          // wgPave0/1 say (a castle's forecourt and its last ~40 m to the gate; inside a town), blended over ~10 m into
          // a POI local road's earth at the king's road's width (two-scale earth, ruts, worn verges, no shingle). The
          // setts are wgSetts: courses laid ACROSS the road (its way through the disc, wgPave1), domed stones,
          // sunk joints, mud in them, a polished wheel line, stones missing at the margins.
          road: `#ifdef WILDBUILT
  float krK = smoothstep(2.0, 2.5, rhw);
  float krZone = wgPave0.w * (1.0 - smoothstep(wgPave0.z - 5.0, wgPave0.z + 5.0, length(P.xz - wgPave0.xy)));
  float krPave = krZone * (1.0 - smoothstep(0.14, 0.26, slope));
  float krRut = (1.0 - smoothstep(0.06, 0.38, abs(rd - gauge + rutW))) * onRoad * rutK * (1.0 - wbIn);
  vec4 krEarth = vec4(er.rgb * mix(1.0, 0.8, krRut), er.a);
  float krGone = 0.0;
  {  // (no branch: wgSetts takes derivatives)
    float krEdge = smoothstep(rhw - 1.7, rhw + 0.1, rd + rag * 0.9);
    // (R4b) the traffic's wear: the crown polished, and the two wheel lines (always there, wandering a little, deepest
    // where the carts have churned the earth beyond) polished smoother and darker still
    float krWheel = (1.0 - smoothstep(0.08, 0.42, abs(rd - gauge + rutW * 0.6))) * onRoad * (0.65 + 0.35 * rutK);
    float krWear = clamp((1.0 - smoothstep(0.12 * rhw, 0.55 * rhw, rd)) * 0.4 + krWheel * 0.6, 0.0, 1.0);
    vec4 krSet = wgSetts(wgFrame(P.xz, wgPave0.xy, wgPave1.xy), krEdge, krWear, 0.25 + 0.45 * (1.0 - krZone) + 0.4 * smoothstep(0.03, 0.2, hollow), er, krGone);
    krSet.rgb *= 1.0 - 0.09 * krWheel;
    krEarth = mix(krEarth, krSet, krPave * (1.0 - krGone));
  }
  float krP = krPave * (1.0 - krGone);
  // (R4b) lit by the land's smoothed normal under the paving (SMOOTH_GLSL), off up a true face
  wgFlat = max(wgFlat, krK * krZone * onRoad * (1.0 - smoothstep(0.2, 0.34, slope)));
  roadC = mix(roadC, krEarth, krK);
  rut = mix(rut, krRut * (1.0 - 0.6 * krP), krK);
#endif
`,
          ground: `#ifdef WILDBUILT
  // (PLAN_ESTATES E6) AN ESTATE'S PLOUGHLAND (groundField T, its strips' way read at the nearest texel): ridge and
  // furrow in strips 6-10 m wide that bend in the plough's reversed S, each strip a holding of its own shade, the drills
  // close by; the crop by the month (wgTilth: its colour, how bare the soil lies), its kind by the field
  // (the field's outer edge is a ragged headland: the mask ~6 m blurred (T's mip 3) against the ground's noise; a
  // balk between furlongs the bilinear's own dip) (a uniform branch: every other built ground skips it whole)
  if (wgTilth.w > -0.5) {
    ivec2 tlT = ivec2(clamp(fuv, 0.0, 0.9999) * vec2(textureSize(wgFieldT, 0)));
    float tlCode = texelFetch(wgFieldT, tlT, 0).r;
    // (E6 review: on a balk's or a headland's texel (code 0) its furlong's way from a neighbour, never north-south)
    if (tlCode < 0.01) {
      ivec2 tlMx = textureSize(wgFieldT, 0) - 1;
      tlCode = max(max(texelFetch(wgFieldT, min(tlT + ivec2(3, 0), tlMx), 0).r, texelFetch(wgFieldT, max(tlT - ivec2(3, 0), ivec2(0)), 0).r),
        max(texelFetch(wgFieldT, min(tlT + ivec2(0, 3), tlMx), 0).r, texelFetch(wgFieldT, max(tlT - ivec2(0, 3), ivec2(0)), 0).r));
    }
    // (the headland's ~8 m blur at every size: mip 3 of 1024, mip 2 of the low tier's 512)
    float tlBlur = textureLod(wgFieldT, fuv, max(0.0, log2(float(textureSize(wgFieldT, 0).x) / 128.0))).g;
    // (a four-tap tent over ~1.6 m: the balks' edges smooth, never the texels' stair)
    vec2 tlO = vec2(0.9, 0.4) / vec2(textureSize(wgFieldT, 0));
    float tlM = 0.25 * (texture(wgFieldT, fuv + tlO).g + texture(wgFieldT, fuv - tlO).g + texture(wgFieldT, fuv + vec2(-tlO.y, tlO.x)).g + texture(wgFieldT, fuv - vec2(-tlO.y, tlO.x)).g);
    float tlIn = smoothstep(0.25, 0.75, tlM + (g1.a - 0.5) * 0.4) * smoothstep(0.3, 0.6, tlBlur + (nz.b - 0.5) * 0.5 + (g1.a - 0.5) * 0.15)
      * (1.0 - onRoad) * (1.0 - wRock) * (1.0 - smoothstep(0.2, 0.32, slope));
    float tlAng = clamp((tlCode - 0.3) / 0.7, 0.0, 1.0) * 3.14159265;
    vec2 tlD = vec2(sin(tlAng), -cos(tlAng));
    float tlAl = dot(P.xz, tlD);
    float tlAc = dot(P.xz, vec2(-tlD.y, tlD.x));
    float tlH = fract(tlCode * 91.7);
    float tlS = (tlAc + sin(tlAl / 70.0 + tlH * 6.0) * 6.0 + (natNoise(vec2(tlAl * 0.02, tlAc * 0.004)) - 0.5) * 4.0) / (6.0 + tlH * 4.0);
    // (E6 look: legible at eye level - the ridges lit as relief (wgH: the bump, faded by 140 m) and shaded, each
    // holding its own crop; both eased out where a strip is under a pixel, so no shimmer far off)
    float tlAA = 1.0 - smoothstep(0.15, 0.45, fwidth(tlS));
    float tlRidge = 0.5 + 0.5 * cos(6.2832 * tlS) * tlAA;
    wgRidge = (tlRidge - 0.5) * 0.35 * tlIn;
    float tlStrip = natHash(vec2(floor(tlS), tlH * 37.0));
    float tlDrill = (0.5 + 0.5 * cos(6.2832 * tlAc / 0.32)) * (1.0 - smoothstep(20.0, 45.0, dist));
    vec4 tlSoil = er * vec4(0.8, 0.72, 0.62, 1.0);
    tlSoil.rgb *= 0.9 + 0.14 * tlRidge + (tlStrip - 0.5) * 0.16;
    // (each strip a holding: its own crop's shade, one in nine still green or weedy)
    vec3 tlC = wgTilth.rgb * (0.86 + 0.26 * mix(0.5, tlStrip, tlAA)) * (0.88 + 0.2 * tlRidge) * (0.8 + 0.4 * natNoise(P.xz * 0.23 + tlH * 9.0)) * (0.86 + 0.28 * nz.g) * (0.55 + 1.6 * dot(g1.rgb, vec3(0.3, 0.59, 0.11)));
    tlC = mix(tlC, grass.rgb * 0.95, step(0.89, tlStrip) * 0.75);
    tlC *= mix(vec3(1.0), vec3(1.1, 1.07, 0.92), step(0.66, tlH)) * mix(vec3(1.0), vec3(0.8, 0.94, 0.84), step(tlH, 0.25));
    vec4 tlCrop = vec4(mix(tlC, tlSoil.rgb, (1.0 - tlDrill) * 0.3 * (1.0 - wgTilth.w)), g1.a);
    col = wgHB(col, mix(tlCrop, tlSoil, clamp(wgTilth.w + (1.0 - tlRidge) * 0.18 * (1.0 - wgTilth.w) - (nz.a - 0.5) * 0.15, 0.0, 1.0)), tlIn);
  }
  // --- the settlement's own ground (field U, its GroundField): trodden yards, then the paving R lays,
  // its floor (A, read at the nearest texel: never a blend of two kinds) setts, gravel or flags; the wall's foot
  // (wbUv, fU: sampled with the ways above)
  float wbKind = texelFetch(wgFieldU, ivec2(wbUv * vec2(textureSize(wgFieldU, 0))), 0).a * 255.0;
  col = wgHB(col, worn, smoothstep(0.25, 0.75, fU.g + (nz.a - 0.5) * 0.45));
  float wbD = 8.0 - 12.0 * fU.r;
  float wbPaved = (1.0 - smoothstep(-0.05, 0.1, wbD + rag * 0.15)) * wbSteep;
  // (flags and a keep's court alike: the flags tile IS the interior's open-air court stone, PLAN_WILD W6)
  float wbFlag = step(96.0, wbKind) * step(wbKind, 224.0);
  float wbGrav = step(32.0, wbKind) * step(wbKind, 96.0);
  // (R4) the setts worn (wgSetts): stones lost at its margin, polished down its middle (courses world-aligned: field U
  // carries no street's direction yet)
  float wbGone = 0.0;
  vec4 wbSet = er;
  {
    wbSet = wgSetts(wgFrame(P.xz, vec2(0.0), vec2(1.0, 0.0)), smoothstep(-1.5, 0.05, wbD + rag * 0.3), (1.0 - smoothstep(-3.5, -1.2, wbD)) * 0.6,
                    0.2 + 0.45 * fU.g + 0.4 * smoothstep(0.03, 0.2, hollow), er, wbGone);
  }
  wgFlat = max(wgFlat, (1.0 - smoothstep(-0.05, 0.6, wbD)) * (1.0 - wbFlag) * (1.0 - smoothstep(0.2, 0.34, slope)));
  vec4 wbFl = ${T(NL.flags, 'P.xz / 2.0')};
  vec4 wbPave = mix(mix(wbSet, gravel, wbGrav), wbFl, wbFlag);
  col = mix(col, wbPave, wbPaved * (1.0 - wbGone * (1.0 - wbFlag) * (1.0 - wbGrav)));
  col.rgb *= 1.0 - 0.55 * fU.b;
#endif
`,
          snow: `#ifdef WILDBUILT
  // the setts swept at a street's crown, the snow banked at its edges
  snowMaskVar *= mix(1.0, mix(1.15, 0.4, 1.0 - smoothstep(-1.8, -0.3, wbD)), wbPaved);
#endif
`,
        }
      : { ways: '', road: '', ground: '', snow: '' };
    const defs = `
uniform highp sampler2DArray natTiles;
uniform sampler2D wgFieldA;
uniform sampler2D wgFieldB;
uniform sampler2D wgFieldC;
uniform sampler2D wgFieldD;
uniform sampler2D wgFieldE;
${this.tex.u ? 'uniform sampler2D wgFieldU;\nuniform sampler2D wgHeightT;\nuniform sampler2D wgFieldT;\n' : ''}${NAT_NOISE_GLSL}${ROCK_GLSL}${CLOUD.defs}${this.tex.u ? SETTS_GLSL : ''}
// height blend: b over a by weight w; .a is each surface's height
vec4 wgHB(vec4 a, vec4 b, float w) {
  float ha = a.a + (1.0 - w);
  float hb = b.a + w;
  float m = max(ha, hb) - 0.22;
  float ba = max(ha - m, 0.0);
  float bb = max(hb - m, 0.0);
  return (a * ba + b * bb) / (ba + bb + 1e-5);
}`;
    const body = `
float snowMaskVar = 1.0;
float snowLineVar = 0.0;
float wgH = 0.0;
float wgFlat = 0.0;
float wgRidge = 0.0;
{
  vec3 P = vPositionW;
  vec3 Ng = normalize(vNormalW);
  float slope = 1.0 - Ng.y;
  vec2 fuv = (P.xz - wgRect.xy) * wgRect.zw;
  vec4 fA = texture(wgFieldA, fuv);
  vec4 fB = texture(wgFieldB, fuv);
  vec4 fC = texture(wgFieldC, fuv);
  vec4 fD = texture(wgFieldD, fuv);
  vec4 fE = texture(wgFieldE, fuv);
  vec2 pr = vec2(P.x * 0.7986 - P.z * 0.6018, P.x * 0.6018 + P.z * 0.7986);
  vec4 nz = ${T(NL.noise, 'P.xz / 64.0')};
  vec4 nzL = ${T(NL.noise, 'pr / 297.0 + 0.21')};
  float wgMac = nzL.r * 0.6 + nz.r * 0.4;

  // --- turf: a MEADOW, not a lawn. Three tones over three scales — lush
  // (darker, cooler) in the hollows and on the shaded faces, a yellow-green
  // meadow on the open ground, pale straw where it is high, dry and sunny —
  // with clover and moss in the middle distance, wildflowers close by and the
  // whole of it softer than a saturated green (the settlement tier's turf).
  float dist = length(vEyePosition.xyz - P);
  vec4 g1 = ${T(NL.grass, 'P.xz / 2.4')};
  vec4 g2 = ${T(NL.grass, 'pr / 6.1 + 0.37')};
  vec4 grass = mix(g1, g2, 0.38);
  float hollow = 1.0 - fC.a;
  // the game's sun stands toward -z: a face turned that way bakes
  float expo = clamp(-Ng.z * 3.0, -1.0, 1.0) * smoothstep(0.03, 0.2, slope);
  float dryK = wgGrass.a + (nzL.g - 0.5) * 1.2 + (nz.r - 0.5) * 1.0 + (nz.g - 0.5) * 0.35 + expo * 0.35 + slope * 0.3 - smoothstep(0.03, 0.25, hollow) * 0.7 - fB.a * 0.6;
  float dry = smoothstep(0.3, 0.85, dryK);
  float lush = smoothstep(0.45, 0.85, 0.5 - dryK + smoothstep(0.03, 0.25, hollow));
  vec3 tint = mix(wgGrass.rgb * vec3(1.2, 1.18, 0.9), wgDry.rgb * vec3(1.2, 1.12, 0.86), dry);
  tint = mix(tint, wgGrass.rgb * vec3(0.88, 1.02, 0.84), lush * 0.65);
  grass.rgb *= tint;
  // bleached/dry grass macro patch tint
  grass.rgb = mix(grass.rgb, grass.rgb * vec3(1.35, 1.25, 0.9), smoothstep(0.75, 0.95, dryK));
  // calibrated against the settlement tier's turf in the same light (look
  // bench, summer noon: village (93,112,57) on screen): brighter, and far
  // less saturated than the painted tile alone — the blue is what was missing
  grass.rgb *= vec3(1.6, 1.46, 2.8);
  float lum = dot(grass.rgb, vec3(0.3, 0.59, 0.11));
  grass.rgb = mix(grass.rgb, vec3(lum) * vec3(1.04, 1.0, 0.82), 0.26);
  // clover drifts (brighter, bluer leaves) and moss (dark) at a few metres
  float clover = smoothstep(0.6, 0.72, nz.a + (g2.b - 0.5) * 0.35) * (1.0 - dry);
  grass.rgb = mix(grass.rgb, grass.rgb * vec3(0.9, 1.1, 0.95), clover * 0.55);
  float moss = smoothstep(0.55, 0.85, smoothstep(0.03, 0.25, hollow) + (nz.b - 0.5) * 0.6) * (1.0 - dry);
  grass.rgb = mix(grass.rgb, grass.rgb * vec3(0.75, 0.88, 0.7), moss * 0.6);
  // wildflowers close by: a dot in a quarter-metre cell, white and yellow, in patches
  vec2 fcell = floor(P.xz * 4.0);
  float fh = natHash(fcell);
  float fpatch = smoothstep(0.55, 0.78, nz.g * 0.7 + nzL.b * 0.3) * (1.0 - dry * 0.7) * (1.0 - smoothstep(18.0, 34.0, dist));
  float fdot = 1.0 - smoothstep(0.08, 0.2, length(fract(P.xz * 4.0) - vec2(natHash(fcell + 3.1), natHash(fcell + 7.3)) * 0.6 - 0.2));
  float flower = step(0.97 - fpatch * 0.08, fh) * fdot * step(0.05, fpatch);
  vec3 fcol = natHash(fcell + 1.7) < 0.55 ? vec3(0.86, 0.85, 0.76) : vec3(0.86, 0.72, 0.22);
  grass.rgb = mix(grass.rgb, fcol, flower * 0.85);
  float thin = smoothstep(0.62, 0.8, nzL.b * 0.6 + nz.a * 0.4) * (1.0 - fB.r);
  grass.rgb *= 0.76 + 0.48 * wgMac;
  vec4 col = grass;
  // salt-bitten turf (groundField D.b): short, grey-green, bleached in patches, thin over sand
  float salt = fD.b;
  float sLum = dot(col.rgb, vec3(0.3, 0.59, 0.11));
  col.rgb = mix(col.rgb, vec3(sLum) * vec3(0.98, 1.04, 0.86) * 1.04, salt * 0.42);
  col.rgb = mix(col.rgb, col.rgb * vec3(1.12, 1.06, 0.84), salt * smoothstep(0.55, 0.8, nz.g) * 0.5);
  // thrift and campion: cushions, pink (or white) in flower, a darker green out of it
  float thr = fD.a * smoothstep(0.5, 0.75, natNoise(P.xz * 0.9) * 0.7 + nz.b * 0.3);
  vec2 tcell = floor(P.xz * 3.0);
  float tdot = 1.0 - smoothstep(0.12, 0.3, length(fract(P.xz * 3.0) - 0.5 - (vec2(natHash(tcell + 2.3), natHash(tcell + 5.1)) - 0.5) * 0.4));
  float cushion = thr * smoothstep(0.35, 0.6, natHash(tcell));
  col.rgb = mix(col.rgb, col.rgb * vec3(0.8, 0.9, 0.78), cushion * 0.6);
  vec3 bloomC = natHash(tcell + 9.7) < 0.75 ? vec3(0.86, 0.5, 0.64) : vec3(0.9, 0.88, 0.84);
  col.rgb = mix(col.rgb, bloomC, cushion * tdot * wgMisc.y * 0.85 * (1.0 - smoothstep(30.0, 60.0, dist)));

  // --- THE HIGH GROUND (S2): toward the snow line the sward is short, thin
  // and brown - olive in summer, tawny by autumn - with bare gravel between
  // the tussocks (groundField E.B: how alpine; wgHigh: the line, the biome)
  float hiK = wgHigh.y;
  float altK = hiK > 0.0 ? max(fE.b, smoothstep(wgHigh.x - 70.0, wgHigh.x - 4.0, P.y + (nzL.r - 0.5) * 10.0) * hiK) : 0.0;
  {
    float aLum = dot(col.rgb, vec3(0.3, 0.59, 0.11));
    // dull and tawny, never mustard: most of the green out, the light down a little
    vec3 alp = mix(col.rgb, vec3(aLum) * vec3(1.06, 0.99, 0.82), 0.6) * vec3(0.9, 0.86, 0.76);
    col.rgb = mix(col.rgb, alp, clamp(altK * 1.1, 0.0, 1.0));
    thin = max(thin, altK * smoothstep(0.42, 0.7, nz.a * 0.6 + nzL.b * 0.4 + slope * 0.6));
  }

  // --- thin turf: bare earth showing in patches on the rises (gravel high up)
  vec4 erT = ${T(NL.earth, 'P.xz / 2.6')};
  vec4 grT = mix(erT, ${T(NL.scree, 'P.xz / 1.9')} * vec4(0.9, 0.88, 0.84, 1.0), altK);
  col = wgHB(col, grT * vec4(0.92, 0.9, 0.86, 1.0), thin * mix(0.55, 0.8, altK));

  // --- heath (its edge broken by the ground's own noise, never a hard blot)
  float wHeath = clamp(fB.g + (nz.r - 0.5) * 0.5 + (g1.a - 0.5) * 0.3, 0.0, 1.0) * smoothstep(0.02, 0.2, fB.g);
  vec4 hh = mix(${T(NL.heath, 'P.xz / 2.8')}, ${T(NL.heath, 'pr / 7.7 + 0.61')}, 0.35);
  hh.rgb *= wgHeath.rgb;
  col = wgHB(col, hh, clamp(wHeath * 1.15, 0.0, 1.0));

  // --- the wood's floor
  float wForest = fB.r;
  vec4 ff = mix(${T(NL.forest, 'P.xz / 3.0')}, ${T(NL.forest, 'pr / 8.3 + 0.13')}, 0.35);
  ff.rgb *= wgForest.rgb;
  col = wgHB(col, ff, clamp(wForest * 1.2 + (nz.g - 0.5) * 0.3, 0.0, 1.0));

  // --- wet margins
  float wWet = fB.a;
  vec4 md = mix(${T(NL.mud, 'P.xz / 3.0')}, ${T(NL.mud, 'pr / 7.1 + 0.44')}, 0.3);
  col = wgHB(col, md, clamp(wWet * 0.9 + (nz.a - 0.5) * 0.3, 0.0, 1.0));

  // --- the shore: sand, or shingle in a cove
  float wShore = fB.b;
  vec4 sd = mix(${T(NL.sand, 'P.xz / 3.6')}, ${T(NL.sand, 'pr / 9.7 + 0.2')}, 0.3);
  vec4 sh = mix(${T(NL.shingle, 'P.xz / 2.2')}, ${T(NL.shingle, 'pr / 5.3 + 0.7')}, 0.3);
  vec4 shoreC = mix(sd, sh, wgMisc.x);
  // THE BEACH IN BANDS (groundField D): the storm ridge's coarse stones up
  // top, smaller stones and the wet margin toward the water, the wrack line
  // of dark weed between
  vec4 coarse = mix(${T(NL.shingle, 'P.xz / 1.05')}, ${T(NL.shingle, 'pr / 2.3 + 0.3')}, 0.35);
  coarse.rgb *= vec3(0.97, 0.95, 0.92) * (0.82 + 0.3 * nz.g);
  vec4 fine = mix(${T(NL.shingle, 'P.xz / 3.6')}, ${T(NL.shingle, 'pr / 7.9 + 0.5')}, 0.3);
  float aboveSea = P.y - rockMisc.y;
  float lowBeach = (1.0 - smoothstep(0.6, 2.4, aboveSea + (nz.a - 0.5) * 0.8)) * rockMisc.z;
  shoreC = mix(shoreC, mix(shoreC, fine, wgMisc.x), lowBeach * 0.7);
  shoreC = wgHB(shoreC, coarse, clamp(fD.g * wgMisc.x * 1.2, 0.0, 1.0));
  col = wgHB(col, shoreC, clamp(wShore, 0.0, 1.0));
  // the wet margin: the swash has just left it
  float wetSea = (1.0 - smoothstep(0.1, 0.75 + 0.5 * nz.a, aboveSea)) * rockMisc.z * clamp(wShore * 1.5, 0.0, 1.0);
  col.rgb *= 1.0 - 0.36 * wetSea;
  // the wrack: dark weed in clots and strands, with bleached shell and stick in it
  float wrN = natNoise(P.xz * 1.1) * 0.6 + natNoise(P.xz * 4.3 + 1.7) * 0.4;
  float wrack = fD.r * smoothstep(0.38, 0.62, wrN);
  vec3 wrackC = mix(vec3(0.12, 0.11, 0.06), vec3(0.24, 0.2, 0.11), natNoise(P.xz * 7.0));
  col.rgb = mix(col.rgb, wrackC, wrack * 0.9);
  float bits = fD.r * step(0.985, natHash(floor(P.xz * 6.0))) * (1.0 - smoothstep(14.0, 26.0, dist));
  col.rgb = mix(col.rgb, vec3(0.78, 0.76, 0.7), bits * 0.8);

  // --- stony ground: talus, the skirts of outcrops, the steepening slope
  // (on the high ground the scree starts lower, ~25 degrees, and fans out
  // grey-brown under every crag band: groundField E.G, the apron)
  float scLo = mix(0.17, 0.095, hiK) - 0.03 * altK;
  float scHi = mix(0.33, 0.2, hiK);
  float wStony = max(max(fC.b, smoothstep(scLo, scHi, slope + (nz.b - 0.5) * 0.12) * 0.85), fE.g * 0.95);
  vec4 sc = mix(${T(NL.scree, 'P.xz / 3.2')}, ${T(NL.scree, 'pr / 8.9 + 0.3')}, 0.3);
  sc.rgb *= mix(vec3(0.82), rockTint.rgb * 1.1, 0.5);
  // broken stone fresh off the face: grey-brown, coarser in the apron
  vec4 scC = mix(${T(NL.scree, 'P.xz / 1.4')}, ${T(NL.shingle, 'pr / 1.7 + 0.2')}, 0.35);
  scC.rgb *= vec3(0.86, 0.82, 0.76) * (0.85 + 0.3 * nz.g);
  sc = mix(sc, scC, clamp(fE.g * 1.3, 0.0, 1.0) * hiK);
  // (estates-scene2 look) a lowland bank down to fresh water is earth (groundField's wet margin), never stone; (final
  // review #1) where wgHigh.z (every scene since batch-1129b WP-BANKS), and the slope's stone only: a bend's gravel (fC.b) keeps to its bar
  float earthBank = smoothstep(0.4, 0.75, wWet) * (1.0 - hiK) * wgHigh.z;
  wStony = max(wStony * (1.0 - earthBank), fC.b);
  col = wgHB(col, sc, clamp(wStony, 0.0, 1.0));

  // --- rock on the steep faces (the crag bands: from ~36 degrees high up), and
  // on the alpine ground bare slabs breaking through the thin turf
  float rkLo = mix(0.33, 0.19, hiK);
  float rkHi = mix(0.48, 0.3, hiK);
  float wRock = smoothstep(rkLo, rkHi, slope + (nz.g - 0.5) * 0.14);
  float slabs = altK * smoothstep(0.04, 0.12, slope) * smoothstep(0.6, 0.74, nzL.b * 0.45 + nz.b * 0.35 + g1.a * 0.2 + slope * 0.6);
  wRock = max(wRock, slabs * 0.92);
  wRock *= 1.0 - earthBank;
  vec4 rk = natRock(P, Ng);
  // A QUARRY'S FACE: fresh-cut pale stone on the risers, the drill lines down it,
  // the tool marks across it (wgQuarry: the site, the way to the face; wgQuarry2: half width, reach)
  if (wgQuarry2.z > 0.5) {
    vec2 qd = P.xz - wgQuarry.xy;
    float qs = dot(qd, wgQuarry.zw);
    float qu = dot(qd, vec2(wgQuarry.w, -wgQuarry.z));
    float qIn = smoothstep(1.0, 5.0, qs) * (1.0 - smoothstep(wgQuarry2.y - 6.0, wgQuarry2.y, qs)) * (1.0 - smoothstep(wgQuarry2.x - 1.0, wgQuarry2.x + 3.0, abs(qu)));
    // (a low threshold: a 1 m heightmap step tilts its two triangles differently, and both are the riser)
    float riser = qIn * smoothstep(0.06, 0.2, slope);
    float drill = (1.0 - smoothstep(0.0, 0.05, abs(fract(qu * 1.45 + natNoise(vec2(P.y * 0.3, qu)) * 0.15) - 0.5))) * step(0.35, natHash(vec2(floor(qu * 1.45), floor(P.y / 1.6))));
    float tool = smoothstep(0.55, 0.8, natNoise(vec2(qu * 3.1 + P.y * 2.3, P.y * 4.0 - qu * 0.7)));
    vec3 fresh = mix(rockTint.rgb, vec3(0.86, 0.84, 0.78), 0.65) * (0.93 + 0.12 * tool) * (1.0 - 0.32 * drill);
    rk.rgb = mix(rk.rgb, fresh, riser);
    wRock = max(wRock, riser);
    // the benches and the floor: pale rubble and stone dust
    float bench = qIn * (1.0 - smoothstep(0.12, 0.3, slope));
    col.rgb = mix(col.rgb, col.rgb * 0.4 + vec3(0.5, 0.48, 0.44), bench * 0.55 * (0.7 + 0.3 * nz.r));
  }
  col = mix(col, rk, wRock);
  // A GRIFFON'S EYRIE: the white streaks down the rock below it
  if (wgPeak.w > -1e4) {
    float pd = length(P.xz - wgPeak.xy);
    vec2 pdir = (P.xz - wgPeak.xy) / max(pd, 0.01);
    float pang = atan(pdir.y, pdir.x) * max(wgPeak.z, 1.0) * 2.2;
    float pdrop = wgPeak.w - P.y;
    float below = smoothstep(0.3, 2.5, pdrop) * (1.0 - smoothstep(6.0, 22.0, pdrop - natNoise(vec2(pang, 0.0)) * 10.0));
    float pnear = 1.0 - smoothstep(wgPeak.z * 0.5, wgPeak.z * 0.5 + 9.0, pd);
    float streak = smoothstep(0.55, 0.85, natNoise(vec2(pang * 1.7, P.y * 0.08))) * (0.6 + 0.4 * natNoise(vec2(pang * 6.0, P.y * 0.7)));
    float wh = pnear * below * streak * smoothstep(0.1, 0.3, slope);
    col.rgb = mix(col.rgb, vec3(0.88, 0.87, 0.82), wh * 0.85);
  }

  // --- roads: carriageway, ruts at the gauge, a track's grass crown, verges
  float rd = fA.r * ${ROAD_FAR.toFixed(1)};
  float rhw = fA.g * 8.0;
  float pd = fA.b * ${PATH_FAR.toFixed(1)};
  float phw = fA.a * 4.0;
  float rag = (g1.a - 0.5) * 0.35 + (nz.a - 0.5) * 0.7;
  // (a road's dead end narrows to nothing over its last metres - groundField taper - and the bed
  // fades with it into the trodden turf, never a crisp rounded cap; a normal road's rhw is >= 0.6)
  float onRoad = (1.0 - smoothstep(-0.15, 0.3, rd - rhw + rag)) * step(0.05, rhw) * smoothstep(0.12, 0.45, rhw);
  float gauge = clamp(rhw * 0.52, 0.45, 0.8);
  // THE RUTS are worn, not ruled (bug 10-30: two dark unbroken lines down a straight road read as
  // rails): each wanders a hand's width about the gauge, is broad and soft-edged, fades in and out
  // along the road (deep where the carts have churned it, gone where the bed is firm) and is faint
  // on a king's road's metalled gravel.
  float rutW = (natNoise(P.xz * 0.21 + 4.7) - 0.5) * 0.36 + (natNoise(P.xz * 0.9 + 1.3) - 0.5) * 0.1;
  float rutK = smoothstep(0.3, 0.7, natNoise(P.xz * 0.045 + 9.1) * 0.75 + natNoise(P.xz * 0.16 + 2.2) * 0.25);
  float rut = (1.0 - smoothstep(0.06, 0.38, abs(rd - gauge + rutW))) * onRoad * rutK * mix(1.0, 0.35, smoothstep(2.3, 2.9, rhw));
  float isTrack = 1.0 - smoothstep(1.3, 2.1, rhw);
  float isKings = smoothstep(2.3, 2.9, rhw);
  float crown = isTrack * (1.0 - smoothstep(gauge - 0.42, gauge - 0.2, rd)) * smoothstep(0.3, 0.55, g1.a + (nz.a - 0.5) * 0.6);
${B.ways}  vec4 er = mix(${T(NL.earth, 'P.xz / 2.6')}, ${T(NL.earth, 'pr / 6.9 + 0.5')}, 0.3);
  vec4 gravel = mix(er, ${T(NL.shingle, 'P.xz / 1.3')} * vec4(1.08, 1.05, 1.0, 1.0), 0.5);
  vec4 roadC = mix(er, gravel, isKings);
  roadC.rgb *= mix(1.0, 0.8, rut);
  roadC.rgb = mix(roadC.rgb, grass.rgb * 0.92, crown);
${B.road}  float verge = (1.0 - smoothstep(rhw, rhw + 1.6 + rag, rd)) * (1.0 - onRoad) * step(0.05, rhw);
  col.rgb = mix(col.rgb, col.rgb * vec3(0.93, 0.9, 0.8) + vec3(0.035, 0.03, 0.015), verge * 0.75 * (1.0 - wRock));
  col = mix(col, roadC, onRoad * (1.0 - wRock * 0.85));

  // --- paths: a worn line of earth, flattened turf either side
  float pathOn = (1.0 - smoothstep(phw * 0.35, phw + 0.2, pd + rag * 0.5)) * step(0.05, phw);
  float pathWorn = (1.0 - smoothstep(phw, phw + 1.0, pd + rag)) * step(0.05, phw);
  col.rgb = mix(col.rgb, col.rgb * vec3(0.9, 0.88, 0.78) + vec3(0.03, 0.025, 0.012), pathWorn * 0.65);
  col = wgHB(col, er, clamp(pathOn * 1.1, 0.0, 1.0));

  // --- yards and doorsteps worn bare: trodden earth, muddier where it is worst
  float wWear = smoothstep(0.25, 0.75, fC.r + (nz.a - 0.5) * 0.45 + (g1.a - 0.5) * 0.25);
  vec4 worn = mix(er, md, smoothstep(0.55, 0.9, fC.r + (nz.g - 0.5) * 0.4) * 0.6);
  col = wgHB(col, worn, wWear);
${B.ground}
  // --- the wet darkens, the foot of things darkens, hollows darken
  col.rgb *= 1.0 - 0.22 * wWet;
  col.rgb *= 1.0 - 0.55 * fC.g;
  col.rgb *= mix(1.0, fC.a, 0.85);
  baseColor.rgb = col.rgb;

  // relief (metres): the tiles' heights, the ruts sunk, a crown proud
  float rel = mix(0.035, 0.06, wStony + wShore * wgMisc.x) * (1.0 - wRock) + 0.11 * wRock;
  wgH = col.a * rel - 0.045 * rut + 0.03 * crown + wgRidge;

  // snow: thinner in the ruts and on the paths, deeper in hollows, thin under trees
  snowMaskVar = (1.0 - 0.55 * rut - 0.45 * pathOn - 0.35 * wWear) * mix(1.0, 1.2, 1.0 - fC.a) * (1.0 - 0.45 * wForest);
  snowMaskVar *= 1.0 - wRock * smoothstep(0.55, 0.75, slope);
  // the snow line runs lower in the gullies and the hollows, where it lies on longest
  // the crag faces stand dark out of the snowfield
  snowMaskVar *= 1.0 - wRock * smoothstep(0.3, 0.5, slope) * hiK;
${B.snow}  snowLineVar = fE.r * 12.0 + smoothstep(0.03, 0.25, 1.0 - fC.a) * 5.0;
}`;
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: defs,
      CUSTOM_FRAGMENT_UPDATE_DIFFUSE: body,
      CUSTOM_FRAGMENT_BEFORE_LIGHTS: (this.tex.u ? SMOOTH_GLSL : '') + bumpGlsl('wgH', '140.0') + CLOUD.code,
    };
  }
}

/** The terrain's material. `rect` is the fields' rect (groundField.texRect). */
export function wildGroundMaterial(
  scene: Scene,
  fields: { a: BaseTexture; b: BaseTexture; c: BaseTexture; d: BaseTexture; e: BaseTexture; u?: BaseTexture; t?: BaseTexture },
  rect: [number, number, number, number],
  look: GroundLookWild,
): { mat: StandardMaterial; plugin: WildGroundPlugin } {
  const m = new StandardMaterial('mat:wild:ground', scene, true);
  m.diffuseColor = Color3.White();
  m.specularColor = Color3.Black();
  // the house ambient floor lands on the ground as on everything else
  m.ambientColor = Color3.White();
  pinGlslLights(m, scene); // 8, or 7 on WebGPU's 12-buffer limit (gpuGate)
  // (built ground binds the twelve-layer tiles: setts and flags appended)
  const plugin = new WildGroundPlugin(m, { tiles: natureTileTexture(scene, !!fields.u), ...fields }, rect, look);
  return { mat: m, plugin };
}

// ---------------------------------------------------------------------------
// The far ring: the same palette, read broadly
// ---------------------------------------------------------------------------

/**
 * The land beyond the map, out to the fog: grass, heath and stone at their
 * tiles' broad scales, and — where the vertex colour says the land is wooded
 * (R) — a canopy: the woods' crowns as a dark, lumpy roof (the ring's own
 * vertices are raised to the trees' height there). G heath, B shore.
 */
export class WildFarPlugin extends MaterialPluginBase {
  look: GroundLookWild;
  private readonly t0 = performance.now();
  private readonly tiles: BaseTexture;
  constructor(material: Material, tiles: BaseTexture, look: GroundLookWild) {
    super(material, 'WildFar', 220, { WILDFAR: false }, false);
    this.tiles = tiles;
    this.look = look;
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }
  override getClassName(): string {
    return 'WildFarPlugin';
  }
  override isCompatible(l: ShaderLanguage): boolean {
    return l === ShaderLanguage.GLSL;
  }
  override isReadyForSubMesh(): boolean {
    return this.tiles.isReady();
  }
  override prepareDefinesBeforeAttributes(defines: MaterialDefines): void {
    defines['WILDFAR'] = true;
  }
  override getSamplers(s: string[]): void {
    s.push('natTiles');
  }
  override getActiveTextures(a: BaseTexture[]): void {
    a.push(this.tiles);
  }
  override hasTexture(t: BaseTexture): boolean {
    return t === this.tiles;
  }
  override getUniforms() {
    const names = ['wgGrass', 'wgDry', 'wgHeath', 'wgForest', 'wgMisc', ...ROCK_UNIFORMS, ...CLOUD_UNIFORMS];
    return {
      ubo: names.map((name) => ({ name, size: 4, type: 'vec4' })),
      vertex: '',
      fragment: names.map((n) => `uniform vec4 ${n};`).join('\n'),
    };
  }
  override bindForSubMesh(ub: UniformBuffer, scene: Scene): void {
    bindCloudShadow(ub, scene, { ...CLOUD_METRES, mode: 'light' }, this.t0);
    const S = this.look.season;
    ub.updateFloat4('wgGrass', S.grass.r, S.grass.g, S.grass.b, S.dryness);
    ub.updateFloat4('wgDry', S.dry.r, S.dry.g, S.dry.b, 1);
    ub.updateFloat4('wgHeath', S.heath.r, S.heath.g, S.heath.b, 1);
    ub.updateFloat4('wgForest', S.forest.r, S.forest.g, S.forest.b, 1);
    ub.updateFloat4('wgMisc', this.look.shingle, 0, 0, 0);
    bindRockLook(ub, this.look.rock);
    ub.setTexture('natTiles', this.tiles);
  }
  override getCustomCode(shaderType: string): Nullable<{ [p: string]: string }> {
    if (shaderType !== 'fragment') return null;
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: `uniform highp sampler2DArray natTiles;\n${NAT_NOISE_GLSL}${CLOUD.defs}`,
      CUSTOM_FRAGMENT_BEFORE_LIGHTS: CLOUD.code,
      CUSTOM_FRAGMENT_UPDATE_DIFFUSE: `
{
  vec3 P = vPositionW;
  vec3 Ng = normalize(vNormalW);
  float slope = 1.0 - Ng.y;
#ifdef VERTEXCOLOR
  vec3 wts = vColor.rgb;
#else
  vec3 wts = vec3(0.0);
#endif
  vec4 nz = ${T(NL.noise, 'P.xz / 151.0')};
  vec4 nzL = ${T(NL.noise, 'P.xz / 733.0 + 0.3')};
  vec3 grass = ${T(NL.grass, 'P.xz / 9.0')}.rgb * mix(wgGrass.rgb, wgDry.rgb, clamp(wgGrass.a + (nzL.g - 0.5), 0.0, 1.0));
  vec3 heath = ${T(NL.heath, 'P.xz / 11.0')}.rgb * wgHeath.rgb;
  vec3 sand = ${T(NL.sand, 'P.xz / 12.0')}.rgb;
  vec3 rock = rockTint.rgb * 0.82 * (0.8 + 0.4 * nz.g);
  vec3 col = grass * (0.82 + 0.3 * nzL.r);
  col = mix(col, heath, clamp(wts.g + (nz.r - 0.5) * 0.4, 0.0, 1.0));
  col = mix(col, sand, clamp(wts.b, 0.0, 1.0));
  // the canopy: crowns as dark lumps, lit tops
  float lump = nz.b;
  vec3 canopy = vec3(0.13, 0.2, 0.09) * wgForest.rgb * 1.6 * (0.75 + 0.45 * smoothstep(0.1, 0.8, lump)) * (0.85 + 0.3 * nzL.r);
  col = mix(col, canopy, clamp(wts.r * 1.2, 0.0, 1.0));
  col = mix(col, rock, smoothstep(0.35, 0.55, slope) * (1.0 - wts.r));
  baseColor.rgb = col;
}`,
    };
  }
}

export function wildFarMaterial(scene: Scene, look: GroundLookWild): { mat: StandardMaterial; plugin: WildFarPlugin } {
  const m = new StandardMaterial('mat:wild:far', scene, true);
  m.diffuseColor = Color3.White();
  m.specularColor = Color3.Black();
  m.ambientColor = Color3.White();
  pinGlslLights(m, scene); // 8, or 7 on WebGPU's 12-buffer limit (gpuGate)
  const plugin = new WildFarPlugin(m, natureTileTexture(scene), look);
  return { mat: m, plugin };
}
