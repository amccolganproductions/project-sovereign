import {
  Color3,
  DynamicTexture,
  Mesh,
  MeshBuilder,
  StandardMaterial,
  Texture,
  VertexData,
} from '@babylonjs/core';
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
import { MaterialPluginBase, ShaderLanguage } from '@babylonjs/core';
import type { LayoutBuilding } from '../net/BackendAPI';
import type { ArmsSpec } from '../ui/heraldry/index';
import { addCloudShadow } from './cloudShadow';
import { settlementKit } from './settlementKit';
import { selfHealMips } from './textureHeal';
import type { SignSpot } from './settlementBuildings';
import type { OutdoorLight } from './settlementGlow';
import { EMBLEMS, townTradeOf, type Emblem } from './townTrades';
import { paintBanner, paintEmblemBoard, paintLetteredBoard, townColours } from './townEmblems';

/**
 * THE TOWN'S HANGING SIGNS (Living Towns WP-F). "It wasn't super obvious
 * where the shops were": every working building (render/townTrades.ts) hangs
 * a painted board from an iron bracket beside its door — the board edge-on
 * to the wall, as a street sign hangs, so it is read by whoever comes along
 * the street — and a civic building (a town hall, a guildhall) hangs its
 * town's banner instead. A church hangs nothing: its architecture says it.
 *
 * TWO DRAW CALLS for the whole town. The boards and banners are thin
 * instances of one box whose faces carry 0..1 UVs; which picture a board
 * shows is its cell in ONE procedurally painted atlas (render/townEmblems.ts),
 * carried in its instance colour's ALPHA — the same trick archSurface.ts uses
 * for its layers, and for the same reason: a thin-instanced source binds
 * position, normal, uv, four matrix columns and the colour, which is WebGPU's
 * eight vertex buffers, so there is no room for a ninth. The alpha is
 * 1 + cell + 128 x lit + 256 x cloth; the vertex stage reads it and puts the
 * varying colour's alpha back to 1, so nothing downstream sees translucency.
 * The iron (wall plates, arms, braces, rings) is the second call, on the
 * kit's plain detail material like the lanterns' iron.
 *
 * The boards SWAY a little, a hinge at their top edge, in the vertex shader:
 * the tier has no wind value (render/weather.ts carries none), so it is a
 * small idle stir, a banner more than a board. A venue whose door has a
 * lantern (an alehouse: settlementDressing) has its board warmed by that
 * lantern while it burns (`setLit`).
 */

const GRID = 8;
const CELL = 192;
/** Cells after the emblems: the banner, then the lettered boards. */
const BANNER_CELL = EMBLEMS.length;
const FIRST_WORD_CELL = BANNER_CELL + 1;
/** How many lettered words the atlas has cells for: the one bound both the
 *  word's cell and the painter keep to. */
const MAX_WORDS = GRID * GRID - FIRST_WORD_CELL;

const IRON: [number, number, number] = [0.15, 0.15, 0.16];
const POLE_WOOD: [number, number, number] = [0.34, 0.27, 0.2];

/** The board's size (square), metres: a rider reads it across a lane (a
 *  little over the period's ~0.8 m, for a camera that rides 20-60 m off). */
const BOARD = 1.0;
const BOARD_BIG = 1.12;
const BOARD_THICK = 0.05;
/** The banner's cloth: across the arm, and its fall. */
const BANNER_W = 0.66;
const BANNER_H = 1.36;
/** Clear of the wall before the board starts (eaves, a jetty's 0.4). */
const ARM_GAP = 0.3;

/** The idle stir, radians at the board (a banner moves 2.6x as far). */
const SWAY = 0.035;
/** How warm a lit venue's board glows at night (added light). */
const LIT_GLOW = 1.3;

export interface TownSignsInput {
  scene: Scene;
  buildings: readonly LayoutBuilding[];
  spots: readonly SignSpot[];
  /** Every outdoor light (the buildings' and the dressing's): wall-mounted
   *  ones are kept clear of; an alehouse's lantern warms its sign. */
  lights: readonly OutdoorLight[];
  /** The settlement's id or name: its banner's colours. */
  townKey: string;
  /** Epic 2.5: optional county/town heraldic ArmsSpec (falls back to townColours(townKey)). */
  townArms?: ArmsSpec | null;
}

export interface TownSigns {
  boards: Mesh | null;
  iron: Mesh | null;
  /** Lot -> the board's (or banner's) middle, world. */
  anchors: Map<number, { x: number; y: number; z: number }>;
  /** Lot -> the outdoor-light ids whose burning warms its board. */
  lanterns: Map<number, string[]>;
  /** Warm exactly these lots' boards (their lanterns burn). */
  setLit(lots: ReadonlySet<number>): void;
  /** How many working buildings hang a sign, and how many could not
   *  (no wall room beside the door). */
  counts: { hung: number; noRoom: number };
}

/** A unit box, -0.5..0.5, with UVs: the two broad faces (+Z, -Z) each read
 *  the right way round from its own side, as a two-sided sign is painted;
 *  the four edges sample the cell's frame. */
function boardMesh(scene: Scene): Mesh {
  const pos: number[] = [];
  const nrm: number[] = [];
  const uv: number[] = [];
  const idx: number[] = [];
  const quad = (p: number[][], n: number[], t: number[][]) => {
    const b = pos.length / 3;
    for (let i = 0; i < 4; i++) {
      pos.push(...p[i]);
      nrm.push(...n);
      uv.push(...t[i]);
    }
    // Babylon's default front face is clockwise seen from the front.
    idx.push(b, b + 2, b + 1, b, b + 3, b + 2);
  };
  const h = 0.5;
  // Babylon is left-handed: seen from +Z (looking down -Z) the right hand is
  // -X, seen from -Z it is +X. Each face's u runs to its viewer's right, so a
  // lettered board reads the right way from both sides of the street.
  // front (+Z)
  quad([[-h, -h, h], [h, -h, h], [h, h, h], [-h, h, h]], [0, 0, 1], [[1, 0], [0, 0], [0, 1], [1, 1]]);
  // back (-Z)
  quad([[h, -h, -h], [-h, -h, -h], [-h, h, -h], [h, h, -h]], [0, 0, -1], [[1, 0], [0, 0], [0, 1], [1, 1]]);
  const e = (u: number, v: number) => [[u, v], [u, v], [u, v], [u, v]];
  // +X edge (the outer end), -X (the wall end)
  quad([[h, -h, h], [h, -h, -h], [h, h, -h], [h, h, h]], [1, 0, 0], e(0.985, 0.5));
  quad([[-h, -h, -h], [-h, -h, h], [-h, h, h], [-h, h, -h]], [-1, 0, 0], e(0.015, 0.5));
  // top, bottom
  quad([[-h, h, h], [h, h, h], [h, h, -h], [-h, h, -h]], [0, 1, 0], e(0.5, 0.985));
  quad([[-h, -h, -h], [h, -h, -h], [h, -h, h], [-h, -h, h]], [0, -1, 0], e(0.5, 0.015));
  const m = new Mesh('townSigns', scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.uvs = uv;
  vd.indices = idx;
  vd.applyToMesh(m);
  return m;
}

/** The atlas: every emblem board, the town's banner, and one lettered
 *  board per word asked for. */
function paintAtlas(scene: Scene, words: readonly string[], townKey: string, townArms?: ArmsSpec | null): DynamicTexture {
  const S = GRID * CELL;
  const tex = new DynamicTexture('townSignAtlas', { width: S, height: S }, scene, true, Texture.TRILINEAR_SAMPLINGMODE);
  const c = tex.getContext() as unknown as CanvasRenderingContext2D;
  c.clearRect(0, 0, S, S);
  const at = (cell: number): [number, number] => [(cell % GRID) * CELL, Math.floor(cell / GRID) * CELL];
  EMBLEMS.forEach((e, i) => {
    const [x, y] = at(i);
    paintEmblemBoard(c, e as Emblem, x, y, CELL, 11 + i * 7);
  });
  {
    const [x, y] = at(BANNER_CELL);
    paintBanner(c, x, y, CELL, townColours(townKey), 5, townArms);
  }
  words.slice(0, MAX_WORDS).forEach((w, i) => {
    const [x, y] = at(FIRST_WORD_CELL + i);
    paintLetteredBoard(c, w, x, y, CELL, 101 + i * 13);
  });
  tex.hasAlpha = true;
  tex.wrapU = Texture.CLAMP_ADDRESSMODE;
  tex.wrapV = Texture.CLAMP_ADDRESSMODE;
  tex.anisotropicFilteringLevel = 8;
  tex.update(true);
  return tex;
}

/**
 * The atlas lookup, the sway and the lantern's warmth on a StandardMaterial
 * (so the house grade, the shadows, the fog and the clock's light all land on
 * a sign exactly as on the wall it hangs from). GLSL and WGSL alike.
 */
class TownSignPlugin extends MaterialPluginBase {
  /** Seconds, for the stir. */
  time = 0;
  constructor(material: Material, private readonly atlas: BaseTexture) {
    super(material, 'TownSign', 212, { TOWNSIGN: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }

  override getClassName(): string {
    return 'TownSignPlugin';
  }

  override isCompatible(_shaderLanguage: ShaderLanguage): boolean {
    return true;
  }

  override isReadyForSubMesh(_defines: MaterialDefines, _scene: Scene, _engine: AbstractEngine): boolean {
    return this.atlas.isReady();
  }

  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _scene: Scene, _mesh: AbstractMesh): void {
    defines['TOWNSIGN'] = true;
    // The board's own UVs pick the spot in its cell; StandardMaterial binds
    // them only when a texture asks, and this material has none of its own.
    (defines as unknown as { _needUVs: boolean })._needUVs = true;
  }

  override getSamplers(samplers: string[]): void {
    samplers.push('signAtlas');
  }

  override getActiveTextures(activeTextures: BaseTexture[]): void {
    activeTextures.push(this.atlas);
  }

  override hasTexture(texture: BaseTexture): boolean {
    return texture === this.atlas;
  }

  override getUniforms(_shaderLanguage?: ShaderLanguage) {
    return {
      ubo: [{ name: 'signP', size: 4, type: 'vec4' }],
      vertex: 'uniform vec4 signP;\n',
      fragment: 'uniform vec4 signP;\n',
    };
  }

  override bindForSubMesh(uniformBuffer: UniformBuffer, _scene: Scene, _engine: AbstractEngine, _subMesh: SubMesh): void {
    uniformBuffer.updateFloat4('signP', this.time, SWAY, LIT_GLOW, GRID);
    uniformBuffer.setTexture('signAtlas', this.atlas);
  }

  override getCustomCode(shaderType: string, shaderLanguage?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    const wgsl = shaderLanguage === ShaderLanguage.WGSL;
    if (shaderType === 'vertex') {
      if (wgsl) {
        return {
          CUSTOM_VERTEX_DEFINITIONS: 'varying vSign: vec4f;',
          CUSTOM_VERTEX_UPDATE_WORLDPOS: `
#if defined(INSTANCES) && defined(INSTANCESCOLOR)
  {
    let sRaw: f32 = floor(vertexInputs.instanceColor.a - 0.5);
    let sCloth: f32 = floor((sRaw + 0.5) / 256.0);
    let sP: vec3f = (finalWorld * vec4f(0.0, 0.5, 0.0, 1.0)).xyz;
    let sK: vec3f = normalize(finalWorld[0].xyz);
    let sPh: f32 = dot(sP.xz, vec2f(0.37, 0.71));
    let sA: f32 = uniforms.signP.y * (1.0 + 1.6 * sCloth) * (sin(uniforms.signP.x * 1.3 + sPh) + 0.4 * sin(uniforms.signP.x * 2.9 + sPh * 1.7));
    let sV: vec3f = worldPos.xyz - sP;
    let sc: f32 = cos(sA);
    let ss: f32 = sin(sA);
    worldPos = vec4f(sP + sV * sc + cross(sK, sV) * ss + sK * dot(sK, sV) * (1.0 - sc), worldPos.w);
#ifdef NORMAL
    let sN: vec3f = vertexOutputs.vNormalW;
    vertexOutputs.vNormalW = normalize(sN * sc + cross(sK, sN) * ss + sK * dot(sK, sN) * (1.0 - sc));
#endif
  }
#endif`,
          CUSTOM_VERTEX_MAIN_END: `
#if defined(INSTANCES) && defined(INSTANCESCOLOR)
  {
    let sRaw2: f32 = floor(vertexOutputs.vColor.a - 0.5);
    let sLit: f32 = floor((sRaw2 - 256.0 * floor((sRaw2 + 0.5) / 256.0) + 0.5) / 128.0);
    let sCell: f32 = sRaw2 - 128.0 * floor((sRaw2 + 0.5) / 128.0);
    vertexOutputs.vSign = vec4f(uvUpdated, sCell, sLit);
    vertexOutputs.vColor = vec4f(vertexOutputs.vColor.rgb, 1.0);
  }
#else
  vertexOutputs.vSign = vec4f(uvUpdated, 0.0, 0.0);
#endif`,
        };
      }
      return {
        CUSTOM_VERTEX_DEFINITIONS: 'varying vec4 vSign;',
        CUSTOM_VERTEX_UPDATE_WORLDPOS: `
#if defined(INSTANCES) && defined(INSTANCESCOLOR)
  {
    float sRaw = floor(instanceColor.a - 0.5);
    float sCloth = floor((sRaw + 0.5) / 256.0);
    vec3 sP = (finalWorld * vec4(0.0, 0.5, 0.0, 1.0)).xyz;
    vec3 sK = normalize(finalWorld[0].xyz);
    float sPh = dot(sP.xz, vec2(0.37, 0.71));
    float sA = signP.y * (1.0 + 1.6 * sCloth) * (sin(signP.x * 1.3 + sPh) + 0.4 * sin(signP.x * 2.9 + sPh * 1.7));
    vec3 sV = worldPos.xyz - sP;
    float sc = cos(sA);
    float ss = sin(sA);
    worldPos = vec4(sP + sV * sc + cross(sK, sV) * ss + sK * dot(sK, sV) * (1.0 - sc), worldPos.w);
#ifdef NORMAL
    vec3 sN = vNormalW;
    vNormalW = normalize(sN * sc + cross(sK, sN) * ss + sK * dot(sK, sN) * (1.0 - sc));
#endif
  }
#endif`,
        CUSTOM_VERTEX_MAIN_END: `
#if defined(INSTANCES) && defined(INSTANCESCOLOR)
  {
    float sRaw2 = floor(vColor.a - 0.5);
    float sLit = floor((sRaw2 - 256.0 * floor((sRaw2 + 0.5) / 256.0) + 0.5) / 128.0);
    float sCell = sRaw2 - 128.0 * floor((sRaw2 + 0.5) / 128.0);
    vSign = vec4(uvUpdated, sCell, sLit);
    vColor = vec4(vColor.rgb, 1.0);
  }
#else
  vSign = vec4(uvUpdated, 0.0, 0.0);
#endif`,
      };
    }
    // ---- fragment ----
    if (wgsl) {
      return {
        CUSTOM_FRAGMENT_DEFINITIONS: 'varying vSign: vec4f;\nvar signAtlasSampler: sampler;\nvar signAtlas: texture_2d<f32>;\n',
        CUSTOM_FRAGMENT_UPDATE_DIFFUSE: `
{
  let sG: f32 = uniforms.signP.w;
  let sCellF: f32 = floor(fragmentInputs.vSign.z + 0.5);
  let sRow: f32 = floor((sCellF + 0.5) / sG);
  let sCol: f32 = sCellF - sG * sRow;
  let sUv: vec2f = clamp(fragmentInputs.vSign.xy, vec2f(0.012), vec2f(0.988));
  let sAt: vec2f = vec2f((sCol + sUv.x) / sG, (sG - sRow - 1.0 + sUv.y) / sG);
  let sT: vec4f = textureSample(signAtlas, signAtlasSampler, sAt);
  if (sT.a < 0.5) {
    discard;
  }
  baseColor = vec4f(baseColor.rgb * sT.rgb, baseColor.a);
}`,
        CUSTOM_FRAGMENT_BEFORE_FOG: `
  color = vec4f(color.rgb + fragmentInputs.vSign.w * uniforms.signP.z * baseColor.rgb * vec3f(1.0, 0.7, 0.4), color.a);`,
      };
    }
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: 'varying vec4 vSign;\nuniform sampler2D signAtlas;\n',
      CUSTOM_FRAGMENT_UPDATE_DIFFUSE: `
{
  float sG = signP.w;
  float sCellF = floor(vSign.z + 0.5);
  float sRow = floor((sCellF + 0.5) / sG);
  float sCol = sCellF - sG * sRow;
  vec2 sUv = clamp(vSign.xy, vec2(0.012), vec2(0.988));
  vec2 sAt = vec2((sCol + sUv.x) / sG, (sG - sRow - 1.0 + sUv.y) / sG);
  vec4 sT = texture2D(signAtlas, sAt);
  if (sT.a < 0.5) {
    discard;
  }
  baseColor.rgb *= sT.rgb;
}`,
      CUSTOM_FRAGMENT_BEFORE_FOG: `
  color.rgb += vSign.w * signP.z * baseColor.rgb * vec3(1.0, 0.7, 0.4);`,
    };
  }
}

type V3 = [number, number, number];
const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const norm = (a: V3): V3 => {
  const l = Math.hypot(a[0], a[1], a[2]) || 1;
  return [a[0] / l, a[1] / l, a[2] / l];
};
const UP: V3 = [0, 1, 0];

/** A thin-instance list: matrices from axes, sizes and a centre (the
 *  settlement builder's convention: az = ax x ay, never a mirror). */
class Instances {
  readonly mats: number[] = [];
  readonly cols: number[] = [];
  put(ax: V3, ay: V3, sx: number, sy: number, sz: number, p: V3, col: readonly number[]): void {
    const az = cross(ax, ay);
    this.mats.push(
      ax[0] * sx, ax[1] * sx, ax[2] * sx, 0,
      ay[0] * sy, ay[1] * sy, ay[2] * sy, 0,
      az[0] * sz, az[1] * sz, az[2] * sz, 0,
      p[0], p[1], p[2], 1,
    );
    this.cols.push(col[0], col[1], col[2], col[3]);
  }
  get count(): number {
    return this.mats.length / 16;
  }
}

const hash01 = (x: number, z: number) => {
  const n = Math.sin(x * 12.9898 + z * 78.233) * 43758.5453;
  return n - Math.floor(n);
};

export function buildTownSigns(inp: TownSignsInput): TownSigns {
  const { scene } = inp;
  const anchors = new Map<number, { x: number; y: number; z: number }>();
  const lanterns = new Map<number, string[]>();
  const counts = { hung: 0, noRoom: 0 };

  // The words the lettered boards need, in first-hung order: a word joins
  // the list only when its board actually hangs (below), so a spot with no
  // wall room never takes a cell. A new word is given the next free cell,
  // or none once the atlas is full.
  const words: string[] = [];
  const wordCell = (w: string): number => {
    const i = words.indexOf(w);
    if (i >= 0) return FIRST_WORD_CELL + i;
    return words.length < MAX_WORDS ? FIRST_WORD_CELL + words.length : -1;
  };

  // Wall-mounted lights: (along the face, height) per lot face is read off
  // their world point (the bracket's foot on the wall).
  const wallLights = inp.lights.filter((l) => l.wall?.mounted && !l.doorway);

  const boards = new Instances();
  const iron = new Instances();
  /** Each board's instance index and lot, for setLit. */
  const boardLots: number[] = [];
  const baseAlpha: number[] = [];

  for (const s of inp.spots) {
    const slot = inp.buildings[s.lot];
    if (!slot) continue;
    const t = townTradeOf(slot);
    if (!t.working || t.sign === 'none') continue;
    let cell = -1;
    if (t.sign === 'emblem' && t.emblem) cell = EMBLEMS.indexOf(t.emblem);
    else if (t.sign === 'lettered' && t.word) cell = wordCell(t.word);
    else if (t.sign === 'banner') cell = BANNER_CELL;
    if (cell < 0) continue;
    const banner = t.sign === 'banner';
    const big = !banner && slot.w * slot.l >= 160;
    const bw = banner ? BANNER_W : big ? BOARD_BIG : BOARD;
    const bh = banner ? BANNER_H : bw;

    const N: V3 = norm([s.nx, 0, s.nz]);
    const A: V3 = norm([s.ax, 0, s.az]);
    // Obstacles on this face: the lanterns already hung there.
    const obst: number[] = [];
    const mine: string[] = [];
    for (const l of wallLights) {
      const w = l.wall!;
      const fx = l.x - w.nx * w.d;
      const fz = l.z - w.nz * w.d;
      const dx = fx - s.x;
      const dz = fz - s.z;
      const off = dx * N[0] + dz * N[2];
      const al = dx * A[0] + dz * A[2];
      if (Math.abs(off) < 0.35 && Math.abs(al) < s.half + 0.6) {
        obst.push(s.along + al);
        // (settlementDressing's alehouse lanterns: `d:ale:<lot>` and its pair's `:b`)
        if (l.kind === 'lantern' && (l.id === `d:ale:${s.lot}` || l.id === `d:ale:${s.lot}:b`)) mine.push(l.id);
      }
    }
    // Beside the door: the side toward the face's middle first (more wall),
    // a little further out when a lantern is in the way.
    const pref = s.along > 0.05 ? -1 : s.along < -0.05 ? 1 : hash01(slot.x, slot.z) < 0.5 ? -1 : 1;
    const halfB = banner ? 0.12 : 0.1; // the wall plate's half width
    let at: number | null = null;
    // An alehouse already flies its ale-stake straight out over the door
    // (render/settlementLife.ts): its board keeps a stride clear of it.
    const stake = /tavern|\binn\b|alehouse/i.test(slot.name);
    // (measured on the bench: a board 1.6 m from the door hid behind the
    // stake's bush from the door's own side; two metres keeps them apart)
    for (const extra of stake ? [1.5, 2.0, 1.05] : [0.62, 1.05, 1.5, 2.0]) {
      for (const side of [pref, -pref]) {
        const a = s.along + side * (s.doorHalf + extra);
        if (Math.abs(a) > s.half - 0.3 - halfB) continue;
        if (obst.some((o) => Math.abs(o - a) < 0.75)) continue;
        at = a;
        break;
      }
      if (at !== null) break;
    }
    if (at === null) {
      counts.noRoom++;
      continue;
    }
    const wx = s.x + A[0] * (at - s.along);
    const wz = s.z + A[2] * (at - s.along);
    // The arm's height: under the first floor (or a jetty), or up the upper
    // storey's wall when there is one and nothing oversails it.
    const up = s.storeys >= 2 && !s.jettied;
    let armY = banner
      ? Math.min(s.wallTop - 0.25, s.ground + Math.max(3.3, s.storeyH + 0.2))
      : up ? s.ground + s.storeyH + 0.45 : s.ground + s.storeyH - 0.14;
    armY = Math.min(armY, s.wallTop - 0.12);
    armY = Math.max(armY, s.ground + bh + 0.07 + 1.3);
    if (armY > s.wallTop - 0.08) {
      counts.noRoom++;
      continue;
    }
    const L = ARM_GAP + bw + 0.1;
    const wall: V3 = [wx, armY, wz];
    const P = (out: number, dy: number): V3 => [wall[0] + N[0] * out, armY + dy, wall[2] + N[2] * out];
    const ironCol = [IRON[0], IRON[1], IRON[2], 1];
    // wall plate, arm, its knob, a brace under it
    iron.put(N, UP, 0.04, banner ? 0.5 : 0.42, banner ? 0.11 : 0.09, P(0.02, -0.16), ironCol);
    iron.put(N, UP, L, 0.045, 0.04, P(L / 2, 0), ironCol);
    iron.put(N, UP, 0.07, 0.07, 0.07, P(L, 0), ironCol);
    {
      const r = banner ? 0.42 : 0.5;
      const d = norm([N[0] * r, r, N[2] * r]);
      const perp = norm([-N[0] * r, r, -N[2] * r]);
      iron.put(d, perp, Math.SQRT2 * r, 0.03, 0.03, P(r / 2, -r / 2), ironCol);
    }
    const topY = armY - 0.07;
    if (banner) {
      // a wooden rod through the cloth's sleeve, hung on two rings
      iron.put(N, UP, bw + 0.1, 0.04, 0.04, P(ARM_GAP + bw / 2, -0.06), [POLE_WOOD[0], POLE_WOOD[1], POLE_WOOD[2], 1]);
    }
    for (const o of [ARM_GAP + 0.09, ARM_GAP + bw - 0.09]) {
      iron.put(N, UP, 0.024, 0.085, 0.024, P(o, -0.04), ironCol);
    }
    // the board (or the cloth): X along the arm, its faces to the street
    const cx = wall[0] + N[0] * (ARM_GAP + bw / 2);
    const cz = wall[2] + N[2] * (ARM_GAP + bw / 2);
    const cy = topY - bh / 2;
    const shade = 0.88 + hash01(slot.x * 0.7, slot.z * 1.3) * 0.12;
    const alpha = 1 + cell + (banner ? 256 : 0);
    boards.put(N, UP, bw, bh, banner ? 0.016 : BOARD_THICK, [cx, cy, cz], [shade, shade, shade, alpha]);
    boardLots.push(s.lot);
    baseAlpha.push(alpha);
    anchors.set(s.lot, { x: cx, y: cy, z: cz });
    if (mine.length) lanterns.set(s.lot, mine);
    if (t.sign === 'lettered' && t.word && !words.includes(t.word)) words.push(t.word);
    counts.hung++;
  }

  if (boards.count === 0) {
    return { boards: null, iron: null, anchors, lanterns, setLit: () => undefined, counts };
  }

  const atlas = paintAtlas(scene, words, inp.townKey, inp.townArms);
  // Mipmapped and resident, and the fragment discards on low alpha: zeroed
  // upper mips (VRAM pressure from the model or the painter) would make
  // every sign vanish at distance. Re-uploaded like the kit's textures.
  selfHealMips(scene, atlas);
  const mat = new StandardMaterial('mat:townSigns', scene);
  mat.diffuseColor = Color3.White();
  mat.specularColor = new Color3(0.05, 0.05, 0.05);
  mat.ambientColor = Color3.White();
  mat.maxSimultaneousLights = 8;
  const plugin = new TownSignPlugin(mat, atlas);
  addCloudShadow(mat, { outdoorOnly: true });

  const boardSrc = boardMesh(scene);
  boardSrc.material = mat;
  boardSrc.isPickable = false;
  // Which lot each board belongs to (the look bench's and a probe's read).
  boardSrc.metadata = { townSignLots: boardLots.slice(), townSignLanterns: Object.fromEntries(lanterns), townSignLit: [] as number[] };
  boardSrc.alwaysSelectAsActiveMesh = true;
  boardSrc.thinInstanceSetBuffer('matrix', new Float32Array(boards.mats), 16);
  const colBuf = new Float32Array(boards.cols);
  boardSrc.thinInstanceSetBuffer('color', colBuf, 4);

  const ironSrc = MeshBuilder.CreateBox('townSignIron', { size: 1 }, scene);
  ironSrc.material = settlementKit(scene).detailMat;
  ironSrc.isPickable = false;
  ironSrc.alwaysSelectAsActiveMesh = true;
  ironSrc.thinInstanceSetBuffer('matrix', new Float32Array(iron.mats), 16);
  ironSrc.thinInstanceSetBuffer('color', new Float32Array(iron.cols), 4);

  const t0 = performance.now();
  const tick = scene.onBeforeRenderObservable.add(() => {
    plugin.time = (performance.now() - t0) / 1000;
  });
  scene.onDisposeObservable.addOnce(() => {
    scene.onBeforeRenderObservable.remove(tick);
    atlas.dispose();
  });

  let litKey = '';
  const setLit = (lots: ReadonlySet<number>): void => {
    const key = [...lots].sort((a, b) => a - b).join(',');
    if (key === litKey) return;
    litKey = key;
    (boardSrc.metadata as { townSignLit: number[] }).townSignLit = [...lots];
    for (let i = 0; i < boardLots.length; i++) {
      colBuf[i * 4 + 3] = baseAlpha[i] + (lots.has(boardLots[i]) ? 128 : 0);
    }
    // Set again, not thinInstanceBufferUpdated: measured on the bench, the
    // update left the GPU copy as it was and no board ever warmed. A rare
    // call (a lantern lit or put out), 37 instances.
    boardSrc.thinInstanceSetBuffer('color', colBuf, 4);
  };

  return { boards: boardSrc, iron: ironSrc, anchors, lanterns, setLit, counts };
}
