import type {
  AbstractEngine,
  AbstractMesh,
  BaseTexture,
  Color3,
  Material,
  MaterialDefines,
  Nullable,
  Scene,
  SubMesh,
  UniformBuffer,
} from '@babylonjs/core';
import { MaterialPluginBase, ShaderLanguage } from '@babylonjs/core';
import { WALL_FOOT_GLSL, WALL_FOOT_WGSL } from './wallUV';

/**
 * ARCHITECTURAL SURFACES — analytic texture coordinates and a per-instance
 * material choice for the settlement tier's thin-instanced buildings.
 *
 * Why a plugin and not UVs. Every house, roof slab, tower and merlon in a
 * town is one thin instance of a UNIT mesh scaled to size, so the mesh's own
 * 0..1 UVs would stretch a texture across a barn exactly as far as across a
 * privy. And the fix cannot be a per-instance UV-scale buffer: a thin-
 * instanced source already binds position, normal, the four matrix columns
 * and the colour — seven of WebGPU's eight vertex buffers — and one more
 * blacks the frame out on WebGPU ONLY (WebGL2 draws it happily and lies).
 * So the coordinates are derived in the vertex shader from what is already
 * bound: the world position, the world normal and the instance matrix.
 *
 * - A vertical or sloped face takes (u along the face horizontally, v up the
 *   face) in METRES, measured from the face's own bottom-left corner — the
 *   corner is found from the instance's centre and its scaled axes, which is
 *   exact for any mesh whose local bounds are the unit cube (every source
 *   the settlement kit builds is authored to that contract).
 * - A flat face (a wall-walk, a box top) takes world-anchored metres along
 *   the instance's own X and Z.
 * - A mesh flagged `metadata.archCyl` (drums, cones) takes u from its own
 *   around-the-circumference UV times the circumference, so a tower's
 *   courses close round it without a seam; this is the one case that binds
 *   the UV buffer (position, normal, uv, 4 matrix, colour = 8, the limit).
 *
 * Each LAYER is one small tiling texture plus how it tiles. A layer that
 * FITS an axis snaps its tile count to a whole number across that face, so
 * a half-timbered bay always ends on a corner post and a storey always ends
 * on a rail. The instance colour carries the tint in RGB and the layer in
 * its ALPHA as 1 + layer index — alpha >= 1 so nothing downstream can ever
 * read it as translucency; the vertex stage puts vColor back to white after
 * reading it, because the fragment's own `alpha *= vColor.a` must never see
 * the index.
 *
 * Texture channels (see settlementKit): R = the primary material's shade,
 * G = the mask of the secondary material (timber in a frame, mortar in
 * masonry, the dark lap under a tile), B = the secondary's shade. The
 * primary takes the instance tint, the secondary a fixed per-layer colour,
 * so a daub wall can be rose or ochre while its timbers stay oak.
 *
 * WEATHERING (a castle's rain streaks, rising damp and north-face moss) rides
 * the same alpha: 1 + layer + 32 x class, where the class says what the
 * instance IS to the weather — WX.FOOT stands on the ground (a damp band at
 * its foot, moss low on its north face, streaks from its top), WX.COURSED is
 * a FOOT piece with string courses at the keep's floor lines (streaks hang
 * under those too), WX.HIGH is raised work (a parapet, a merlon, a corbel:
 * streaks only), WX.CUT_FOOT is a FOOT piece cut short (Phase S, a keep's
 * body cut at a storey view's floor: its damp and moss, no streaks hanging
 * from the cut). Class 0 is untouched. The strengths are per-MATERIAL
 * uniforms (`weather`, one castle per scene) and the patterns are hash noise
 * in the shader: no texture, no buffer. A class-0 instance, or a material
 * whose weather is all zero, renders bit-for-bit as before.
 *
 * All layers are sampled every fragment and the result selected after: a
 * sample inside a branch on a varying is non-uniform control flow, which
 * WGSL refuses to compile. Five 512-texel samples a fragment is nothing
 * here.
 *
 * Both shader languages, like wallUV.ts: StandardMaterial compiles WGSL on
 * WebGPU and GLSL on the WebGL2 fallback. Going through StandardMaterial and
 * not a raw ShaderMaterial keeps applyHouseGrade's inline tone mapping, the
 * shadows, the fog and the clock's lights exactly as every other surface
 * gets them.
 */

export interface ArchLayer {
  texture: BaseTexture;
  /** Metres of surface per texture repeat, horizontally and up the face. */
  tileU: number;
  tileV: number;
  /** Snap the repeat count to a whole number across the face. */
  fitU: boolean;
  fitV: boolean;
  /** Colour of the secondary material (the G mask). */
  secondary: Color3;
  /** Relief, in metres, the painted shade stands for (surface-gradient
   *  bump; 0 = flat). */
  bump?: number;
  /** Height of the secondary material on that 0..1 relief: a proud timber
   *  near 1, a sunk mortar joint or a lap shadow near 0. */
  maskHeight?: number;
}

/**
 * A layer index that DRAWS NOTHING: the vertex stage throws every vertex of
 * such an instance outside the clip volume. For a pick proxy — the market
 * square keeps a pickable instance in the building body (the menu keys on
 * that mesh) while the ground itself draws the square (settlementGround.ts).
 * CPU picking reads the instance matrices, never the shader, so the proxy
 * still answers a click. It is left out of nothing else: keep it thin and
 * low (a hand's height), where the shadow bias swallows its shadow.
 */
export const ARCH_HIDDEN = 15;

/** Weathering classes (see the header), carried in the instance alpha. */
export const WX = { NONE: 0, FOOT: 1, COURSED: 2, HIGH: 3, CUT_FOOT: 4 } as const;
/**
 * The class bits of an INDOOR WALL KIT's piece (cutaway v2). Read ONLY by a
 * material built with `indoorKit` (ARCHKIT, wallKitMaterial): the outdoor kit
 * shells (wallKitOutdoorMaterial) are `worldCourses` too but carry the
 * weathering classes (WX) in the same slot, so the bits must never be read
 * there (fix round 1, C1). WALL = shaded as a wall (the foot shade in metres,
 * wallUV.ts, with a full-height piece's top lift, 1.06 on top), EASE =
 * mid-ease in the cutaway (a fitted layer stops fitting but keeps its foot,
 * so a frame does not squash and then pop at 1.5 m), FOOT_CM = the piece's
 * foot over the storey floor in centimetres, times this (a course over
 * another one shades on from the course below, C12).
 */
export const ARCH_KIT = { WALL: 1, EASE: 2, FOOT_CM: 8 } as const;
export type WxClass = (typeof WX)[keyof typeof WX];

/** Weathering strengths, 0..1 each. */
export interface ArchWeather {
  streaks: number;
  damp: number;
  moss: number;
}

/** Past this distance (metres) the bump fades out: a facade at 300 m is a
 *  few pixels and relief there is only sparkle. */
export const BUMP_FADE = 200;

/** Brightness of a texel value — the painters centre the shade near 160. */
export const SHADE_GAIN = 1.6;

/** Past this distance (metres) the weathering keeps only its broad shapes. */
export const WEATHER_FADE = 140;

/**
 * The weathering pass (see the header), GLSL and WGSL alike. In metres on the
 * face: v up from its foot, fh its height; wu runs along the face in WORLD
 * space, so coplanar pieces share one pattern — except round a drum, whose
 * world-anchored tangent would spin with the normal and turn the noise to
 * sand, so a drum runs wu round its own circumference. The fine noise fades
 * out with distance (WEATHER_FADE): hash noise has no mips.
 *
 * A damp band with a ragged top at a FOOT piece's foot; rain streaks hanging
 * from every face's top and, on a COURSED piece, from each string course
 * (4.4 m, then every 3.4 m — the keep's floor lines in settlementBuildings);
 * moss in patches low on faces turned north (+Z: the noon sun stands at -Z,
 * render/atmosphere.ts). Flat tops are left alone, and a battered slope
 * takes damp and moss but no streaks (water sheets off a batter). Every gate on a face's
 * height is SMOOTH: fh is interpolated, and a step() at a height a piece is
 * built to (a 1.2 m plinth) flickers pixel by pixel.
 */
export const WEATHER_GLSL = `
float wxHash(vec2 p) {
  vec3 p3 = fract(vec3(p.x, p.y, p.x) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}
float wxNoise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(wxHash(i), wxHash(i + vec2(1.0, 0.0)), u.x),
             mix(wxHash(i + vec2(0.0, 1.0)), wxHash(i + vec2(1.0, 1.0)), u.x), u.y);
}
float wxMod(float x, float y) { return x - y * floor(x / y); }
vec3 archWeather(vec3 c0, vec4 m, float cls, vec3 nW, vec3 pW, vec4 wx, float wu, float fade) {
  float wSide = 1.0 - step(0.92, abs(nW.y));
  float wFoot = step(0.5, cls) * step(cls, 2.5) + step(3.5, cls) * step(cls, 4.5);
  float wCoursed = step(1.5, cls) * step(cls, 2.5);
  float wAll = step(0.5, cls) * step(cls, 3.5);
  float v = m.y;
  float fh = m.w;
  float dTop = 0.7 + 0.8 * wxNoise(vec2(wu * 0.35, 3.1)) + (wxNoise(vec2(wu * 2.3, v * 1.7)) - 0.5) * 0.35 * fade;
  float damp = wFoot * (1.0 - smoothstep(dTop - 0.35, dTop, v)) * (0.65 + 0.35 * (1.0 - smoothstep(0.0, 0.5, v))) * wx.y;
  float sMask = smoothstep(0.6, 0.82, wxNoise(vec2(wu * 3.0, 7.7))) * (0.6 + 0.4 * mix(0.5, wxNoise(vec2(wu * 7.0, 1.3)), fade));
  float sLen = 1.5 + 3.0 * wxNoise(vec2(wu * 0.8, 5.3));
  float below = fh - v;
  float streak = max(sMask * (1.0 - smoothstep(0.0, sLen, below)), 0.35 * (1.0 - smoothstep(0.0, 1.1, below)));
  streak *= smoothstep(0.8, 1.6, fh);
  float dl = wxMod(4.4 - v, 3.4);
  float lineY = v + dl;
  float wValid = wCoursed * step(4.35, lineY) * step(lineY, fh - 1.4);
  float sMask2 = smoothstep(0.6, 0.84, wxNoise(vec2(wu * 3.2, lineY * 0.7 + 2.0)));
  float sLen2 = 0.9 + 1.6 * wxNoise(vec2(wu * 1.1, lineY));
  streak = max(streak, wValid * sMask2 * (1.0 - smoothstep(0.0, sLen2, dl)));
  streak *= wAll * (0.75 + 0.25 * mix(0.5, wxNoise(vec2(wu * 6.0, v * 0.6)), fade)) * wx.x;
  streak *= 1.0 - smoothstep(0.08, 0.3, abs(nW.y));
  float north = smoothstep(0.15, 0.85, nW.z);
  float mossH = 1.0 - smoothstep(0.3, 2.6 + 1.2 * wxNoise(vec2(wu * 0.5, 9.1)), v);
  float patchN = wxNoise(vec2(wu * 0.9, pW.y * 0.7)) * 0.65 + mix(0.5, wxNoise(vec2(wu * 3.1, v * 3.1)), fade) * 0.35;
  float moss = wFoot * north * mossH * smoothstep(0.38, 0.66, patchN) * wx.z;
  vec3 c = c0 * (1.0 - 0.5 * damp);
  c = mix(c, c * vec3(0.86, 0.88, 0.8), damp * 0.5);
  c *= 1.0 - 0.5 * streak;
  c = mix(c, vec3(0.3, 0.45, 0.12) * (0.8 + 0.4 * patchN), moss * 0.75);
  return mix(c0, c, wSide);
}`;
export const WEATHER_WGSL = `
fn wxHash(p: vec2f) -> f32 {
  var p3: vec3f = fract(vec3f(p.x, p.y, p.x) * 0.1031);
  p3 = p3 + vec3f(dot(p3, p3.yzx + vec3f(33.33)));
  return fract((p3.x + p3.y) * p3.z);
}
fn wxNoise(p: vec2f) -> f32 {
  let i: vec2f = floor(p);
  let f: vec2f = fract(p);
  let u: vec2f = f * f * (vec2f(3.0) - 2.0 * f);
  return mix(mix(wxHash(i), wxHash(i + vec2f(1.0, 0.0)), u.x),
             mix(wxHash(i + vec2f(0.0, 1.0)), wxHash(i + vec2f(1.0, 1.0)), u.x), u.y);
}
fn wxMod(x: f32, y: f32) -> f32 { return x - y * floor(x / y); }
fn archWeather(c0: vec3f, m: vec4f, cls: f32, nW: vec3f, pW: vec3f, wx: vec4f, wu: f32, fade: f32) -> vec3f {
  let wSide: f32 = 1.0 - step(0.92, abs(nW.y));
  let wFoot: f32 = step(0.5, cls) * step(cls, 2.5) + step(3.5, cls) * step(cls, 4.5);
  let wCoursed: f32 = step(1.5, cls) * step(cls, 2.5);
  let wAll: f32 = step(0.5, cls) * step(cls, 3.5);
  let v: f32 = m.y;
  let fh: f32 = m.w;
  let dTop: f32 = 0.7 + 0.8 * wxNoise(vec2f(wu * 0.35, 3.1)) + (wxNoise(vec2f(wu * 2.3, v * 1.7)) - 0.5) * 0.35 * fade;
  let damp: f32 = wFoot * (1.0 - smoothstep(dTop - 0.35, dTop, v)) * (0.65 + 0.35 * (1.0 - smoothstep(0.0, 0.5, v))) * wx.y;
  let sMask: f32 = smoothstep(0.6, 0.82, wxNoise(vec2f(wu * 3.0, 7.7))) * (0.6 + 0.4 * mix(0.5, wxNoise(vec2f(wu * 7.0, 1.3)), fade));
  let sLen: f32 = 1.5 + 3.0 * wxNoise(vec2f(wu * 0.8, 5.3));
  let below: f32 = fh - v;
  var streak: f32 = max(sMask * (1.0 - smoothstep(0.0, sLen, below)), 0.35 * (1.0 - smoothstep(0.0, 1.1, below)));
  streak = streak * smoothstep(0.8, 1.6, fh);
  let dl: f32 = wxMod(4.4 - v, 3.4);
  let lineY: f32 = v + dl;
  let wValid: f32 = wCoursed * step(4.35, lineY) * step(lineY, fh - 1.4);
  let sMask2: f32 = smoothstep(0.6, 0.84, wxNoise(vec2f(wu * 3.2, lineY * 0.7 + 2.0)));
  let sLen2: f32 = 0.9 + 1.6 * wxNoise(vec2f(wu * 1.1, lineY));
  streak = max(streak, wValid * sMask2 * (1.0 - smoothstep(0.0, sLen2, dl)));
  streak = streak * wAll * (0.75 + 0.25 * mix(0.5, wxNoise(vec2f(wu * 6.0, v * 0.6)), fade)) * wx.x;
  streak = streak * (1.0 - smoothstep(0.08, 0.3, abs(nW.y)));
  let north: f32 = smoothstep(0.15, 0.85, nW.z);
  let mossH: f32 = 1.0 - smoothstep(0.3, 2.6 + 1.2 * wxNoise(vec2f(wu * 0.5, 9.1)), v);
  let patchN: f32 = wxNoise(vec2f(wu * 0.9, pW.y * 0.7)) * 0.65 + mix(0.5, wxNoise(vec2f(wu * 3.1, v * 3.1)), fade) * 0.35;
  let moss: f32 = wFoot * north * mossH * smoothstep(0.38, 0.66, patchN) * wx.z;
  var c: vec3f = c0 * (1.0 - 0.5 * damp);
  c = mix(c, c * vec3f(0.86, 0.88, 0.8), damp * 0.5);
  c = c * (1.0 - 0.5 * streak);
  c = mix(c, vec3f(0.3, 0.45, 0.12) * (0.8 + 0.4 * patchN), moss * 0.75);
  return mix(c0, c, wSide);
}`;

export class ArchSurfacePlugin extends MaterialPluginBase {
  private readonly layers: ArchLayer[];
  /** This material's weathering (the settlement tier sets it per castle).
   *  All zero — the default — switches the whole pass off. */
  weather: ArchWeather = { streaks: 0, damp: 0, moss: 0 };
  private readonly worldV: boolean;
  private readonly worldCourses: boolean;
  private readonly indoorKit: boolean;

  /** `worldV`: a sloped face (a battered foot) measures v straight up in the
   *  world, from the instance's lowest point, instead of up its own slope.
   *  The bounding-box extent along a tilted `up` over-counts a wide piece's
   *  depth, so a batter's v started metres above its foot and its damp band
   *  and moss never reached the ground. Walls only: a roof's tiles course up
   *  the slope. Vertical faces are the same either way.
   *
   *  `worldCourses` (the indoor wall kits only, render/wallKits.ts; P1 F3): a
   *  vertical face's UNFITTED layers measure v as the world's height, not as
   *  height over the piece's own foot — so a log or a turf course runs on
   *  level across a full-height pier, the masonry over a door and the sill
   *  under a window, instead of each piece starting its courses afresh at its
   *  own foot. A FITTED layer (a timber frame's storey) keeps its fit on a
   *  piece at least 1.5 m tall and goes unfitted on world height on a shorter
   *  one (a sill, a lintel, a cutaway's stub), where a fit would squash a
   *  whole storey's frame into it. Off (every settlement material): exactly
   *  as before.
   *
   *  `indoorKit` (wallKitMaterial only): the instance class carries ARCH_KIT
   *  bits, not weathering classes: the foot shade and the cutaway's ease. */
  constructor(material: Material, layers: ArchLayer[], opts: { worldV?: boolean; worldCourses?: boolean; indoorKit?: boolean } = {}) {
    // Registered by hand AFTER the layers are set: the plugin manager asks
    // for the custom code (to collect its injection points) while it adds a
    // plugin, and the code is generated from the layer count.
    super(material, 'ArchSurface', 210, { ARCHSURF: false, ARCHCYL: false, ARCHLAYERS: 0, ARCHWORLDV: false, ARCHWORLDY: false, ARCHKIT: false }, false);
    this.layers = layers.slice(0, 8);
    this.worldV = !!opts.worldV;
    this.worldCourses = !!opts.worldCourses;
    this.indoorKit = !!opts.indoorKit;
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }

  override getClassName(): string {
    return 'ArchSurfacePlugin';
  }

  /** Layer `i` as this material paints it (the interior's keep skin paints
   *  the same stone from it — render/shellSkin.ts). */
  layerAt(i: number): ArchLayer | undefined {
    return this.layers[i];
  }

  override isCompatible(_shaderLanguage: ShaderLanguage): boolean {
    return true;
  }

  override isReadyForSubMesh(_defines: MaterialDefines, _scene: Scene, _engine: AbstractEngine): boolean {
    return this.layers.every((l) => l.texture.isReady());
  }

  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _scene: Scene, mesh: AbstractMesh): void {
    defines['ARCHSURF'] = true;
    // The injected code depends on the layer count, and Babylon's effect
    // cache keys on the DEFINES, not on injected code: without this a 4-layer
    // roof material silently ran the 5-layer wall program ("uniform buffer
    // that is too small" on WebGL2; a validation error on WebGPU).
    defines['ARCHLAYERS'] = this.layers.length;
    defines['ARCHWORLDV'] = this.worldV;
    defines['ARCHWORLDY'] = this.worldCourses;
    defines['ARCHKIT'] = this.indoorKit;
    const cyl = !!(mesh.metadata as { archCyl?: boolean } | null)?.archCyl;
    defines['ARCHCYL'] = cyl;
    // A drum reads its around-the-circumference coordinate from its own UVs;
    // StandardMaterial only binds them when a texture asks, and this
    // material has none of its own.
    if (cyl) (defines as unknown as { _needUVs: boolean })._needUVs = true;
  }

  override getSamplers(samplers: string[]): void {
    for (let i = 0; i < this.layers.length; i++) samplers.push(`archTex${i}`);
  }

  override getActiveTextures(activeTextures: BaseTexture[]): void {
    for (const l of this.layers) activeTextures.push(l.texture);
  }

  override hasTexture(texture: BaseTexture): boolean {
    return this.layers.some((l) => l.texture === texture);
  }

  override getUniforms(_shaderLanguage?: ShaderLanguage) {
    const ubo: { name: string; size: number; type: string }[] = [{ name: 'archWx', size: 4, type: 'vec4' }];
    let decl = 'uniform vec4 archWx;\n';
    for (let i = 0; i < this.layers.length; i++) {
      ubo.push({ name: `archTile${i}`, size: 4, type: 'vec4' });
      ubo.push({ name: `archSec${i}`, size: 4, type: 'vec4' });
      ubo.push({ name: `archBump${i}`, size: 4, type: 'vec4' });
      decl += `uniform vec4 archTile${i};\nuniform vec4 archSec${i};\nuniform vec4 archBump${i};\n`;
    }
    return { ubo, vertex: '', fragment: decl };
  }

  override bindForSubMesh(
    uniformBuffer: UniformBuffer,
    _scene: Scene,
    _engine: AbstractEngine,
    _subMesh: SubMesh,
  ): void {
    const w = this.weather;
    const on = w.streaks > 0 || w.damp > 0 || w.moss > 0 ? 1 : 0;
    uniformBuffer.updateFloat4('archWx', w.streaks, w.damp, w.moss, on);
    this.layers.forEach((l, i) => {
      uniformBuffer.updateFloat4(`archTile${i}`, l.tileU, l.tileV, l.fitU ? 1 : 0, l.fitV ? 1 : 0);
      uniformBuffer.updateFloat4(`archSec${i}`, l.secondary.r, l.secondary.g, l.secondary.b, 1);
      uniformBuffer.updateFloat4(`archBump${i}`, l.bump ?? 0, l.maskHeight ?? 0.2, 0, 0);
      uniformBuffer.setTexture(`archTex${i}`, l.texture);
    });
  }

  override getCustomCode(
    shaderType: string,
    shaderLanguage?: ShaderLanguage,
  ): Nullable<{ [pointName: string]: string }> {
    const wgsl = shaderLanguage === ShaderLanguage.WGSL;
    const n = this.layers.length;
    if (shaderType === 'vertex') {
      if (wgsl) {
        return {
          CUSTOM_VERTEX_DEFINITIONS: 'varying vArchM: vec4f;\nvarying vArchT: vec4f;',
          CUSTOM_VERTEX_MAIN_END: `
  {
    let aX: vec3f = finalWorld[0].xyz;
    let aY: vec3f = finalWorld[1].xyz;
    let aZ: vec3f = finalWorld[2].xyz;
    let aC: vec3f = finalWorld[3].xyz;
    let aN: vec3f = normalize(vertexOutputs.vNormalW);
    let aP: vec3f = worldPos.xyz;
    var um: f32 = 0.0;
    var vm: f32 = 0.0;
    var fw: f32 = 0.0;
    var fh: f32 = 0.0;
    if (abs(aN.y) > 0.92) {
      um = dot(aP, normalize(aX));
      vm = dot(aP, normalize(aZ));
    } else {
      let up: vec3f = normalize(vec3f(0.0, 1.0, 0.0) - aN * aN.y);
      let hz: vec3f = normalize(cross(up, aN));
      let eh: f32 = 0.5 * (abs(dot(aX, hz)) + abs(dot(aY, hz)) + abs(dot(aZ, hz)));
      let ev: f32 = 0.5 * (abs(dot(aX, up)) + abs(dot(aY, up)) + abs(dot(aZ, up)));
      um = dot(aP - aC, hz) + eh;
      vm = dot(aP - aC, up) + ev;
      fw = 2.0 * eh;
      fh = 2.0 * ev;
#ifdef ARCHWORLDV
      let eY: f32 = 0.5 * (abs(aX.y) + abs(aY.y) + abs(aZ.y));
      vm = aP.y - (aC.y - eY);
      fh = 2.0 * eY;
#endif
#ifdef ARCHCYL
      let circ: f32 = 3.14159265 * length(aX);
      um = uvUpdated.x * circ;
      fw = circ;
#endif
    }
    vertexOutputs.vArchM = vec4f(um, vm, fw, fh);
#if defined(INSTANCESCOLOR) && defined(INSTANCES)
    let aRaw: f32 = floor(vertexOutputs.vColor.a - 0.5);
    let aLay: f32 = aRaw - 32.0 * floor((aRaw + 0.5) / 32.0);
    vertexOutputs.vArchT = vec4f(vertexOutputs.vColor.rgb, aRaw);
    vertexOutputs.vColor = vec4f(1.0);
    if (aLay > ${ARCH_HIDDEN - 0.5}) {
      vertexOutputs.position = vec4f(2.0, 2.0, 2.0, 1.0);
    }
#else
    vertexOutputs.vArchT = vec4f(1.0, 1.0, 1.0, 0.0);
#endif
  }`,
        };
      }
      return {
        CUSTOM_VERTEX_DEFINITIONS: 'varying vec4 vArchM;\nvarying vec4 vArchT;',
        CUSTOM_VERTEX_MAIN_END: `
  {
    vec3 aX = finalWorld[0].xyz;
    vec3 aY = finalWorld[1].xyz;
    vec3 aZ = finalWorld[2].xyz;
    vec3 aC = finalWorld[3].xyz;
    vec3 aN = normalize(vNormalW);
    vec3 aP = worldPos.xyz;
    float um = 0.0;
    float vm = 0.0;
    float fw = 0.0;
    float fh = 0.0;
    if (abs(aN.y) > 0.92) {
      um = dot(aP, normalize(aX));
      vm = dot(aP, normalize(aZ));
    } else {
      vec3 up = normalize(vec3(0.0, 1.0, 0.0) - aN * aN.y);
      vec3 hz = normalize(cross(up, aN));
      float eh = 0.5 * (abs(dot(aX, hz)) + abs(dot(aY, hz)) + abs(dot(aZ, hz)));
      float ev = 0.5 * (abs(dot(aX, up)) + abs(dot(aY, up)) + abs(dot(aZ, up)));
      um = dot(aP - aC, hz) + eh;
      vm = dot(aP - aC, up) + ev;
      fw = 2.0 * eh;
      fh = 2.0 * ev;
#ifdef ARCHWORLDV
      float eY = 0.5 * (abs(aX.y) + abs(aY.y) + abs(aZ.y));
      vm = aP.y - (aC.y - eY);
      fh = 2.0 * eY;
#endif
#ifdef ARCHCYL
      float circ = 3.14159265 * length(aX);
      um = uvUpdated.x * circ;
      fw = circ;
#endif
    }
    vArchM = vec4(um, vm, fw, fh);
#if defined(INSTANCESCOLOR) && defined(INSTANCES)
    float aRaw = floor(vColor.a - 0.5);
    float aLay = aRaw - 32.0 * floor((aRaw + 0.5) / 32.0);
    vArchT = vec4(vColor.rgb, aRaw);
    vColor = vec4(1.0);
    if (aLay > ${ARCH_HIDDEN - 0.5}) {
      gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
    }
#else
    vArchT = vec4(1.0, 1.0, 1.0, 0.0);
#endif
  }`,
      };
    }

    // ---- fragment ----
    const g = SHADE_GAIN.toFixed(3);
    if (wgsl) {
      let defs = 'varying vArchM: vec4f;\nvarying vArchT: vec4f;\n';
      for (let i = 0; i < n; i++) {
        defs += `var archTex${i}Sampler: sampler;\nvar archTex${i}: texture_2d<f32>;\n`;
      }
      defs += `
fn archUV(m: vec4f, tile: vec4f) -> vec2f {
  var u: f32 = m.x / tile.x;
  var v: f32 = m.y / tile.y;
  if (tile.z > 0.5 && m.z > 0.01) {
    let k: f32 = max(1.0, floor(m.z / tile.x + 0.5));
    u = m.x / m.z * k;
  }
  if (tile.w > 0.5 && m.w > 0.01) {
    let k: f32 = max(1.0, floor(m.w / tile.y + 0.5));
    v = m.y / m.w * k;
  }
  return vec2f(u, v);
}
fn archUVy(m: vec4f, tile: vec4f, wy: f32, force: f32) -> vec2f {
  var mm: vec4f = m;
  var tt: vec4f = tile;
  if (m.w > 0.01 && (tile.w < 0.5 || m.w < 1.5)) {
    mm.y = wy;
    tt.w = 0.0;
  } else if (m.w > 0.01 && force > 0.5) {
    tt.w = 0.0;
  }
  return archUV(mm, tt);
}${WEATHER_WGSL}${WALL_FOOT_WGSL}`;
      let body = 'var archH: f32 = 0.0;\nvar archK: f32 = 0.0;\n{\n  let aRawF: f32 = fragmentInputs.vArchT.a;\n';
      body += '  let aCls: f32 = floor((aRawF + 0.5) / 32.0);\n  let aS: f32 = aRawF - 32.0 * aCls;\n';
      body += '#ifdef ARCHKIT\n  let aKitEase: f32 = floor(aCls / 2.0) - 2.0 * floor(aCls / 4.0);\n#else\n  let aKitEase: f32 = 0.0;\n#endif\n';
      body += '  var aTex: vec4f = vec4f(0.6, 0.0, 0.6, 1.0);\n  var aSec: vec3f = vec3f(1.0);\n  var aBump: vec4f = vec4f(0.0);\n';
      for (let i = 0; i < n; i++) {
        body += '#ifdef ARCHWORLDY\n';
        body += `  let aT${i}: vec4f = textureSample(archTex${i}, archTex${i}Sampler, archUVy(fragmentInputs.vArchM, uniforms.archTile${i}, fragmentInputs.vPositionW.y, aKitEase));\n`;
        body += '#else\n';
        body += `  let aT${i}: vec4f = textureSample(archTex${i}, archTex${i}Sampler, archUV(fragmentInputs.vArchM, uniforms.archTile${i}));\n`;
        body += '#endif\n';
      }
      for (let i = 0; i < n; i++) {
        body += `  if (abs(aS - ${i}.0) < 0.5) { aTex = aT${i}; aSec = uniforms.archSec${i}.rgb; aBump = uniforms.archBump${i}; }\n`;
      }
      body += `  let aPrim: vec3f = fragmentInputs.vArchT.rgb * (aTex.r * ${g});\n`;
      body += `  let aSeco: vec3f = aSec * (aTex.b * ${g});\n`;
      body += '  baseColor = vec4f(baseColor.rgb * mix(aPrim, aSeco, aTex.g), baseColor.a);\n';
      // An indoor wall kit's piece (ARCH_KIT): the foot shade in metres
      // (render/wallUV.ts), its top lift on a full-height piece, 1.06 on top.
      body += '#ifdef ARCHKIT\n  if (aCls - 2.0 * floor(aCls / 2.0) > 0.5) {\n';
      body += '    let fM: vec4f = fragmentInputs.vArchM;\n';
      body += '    let fFoot: f32 = floor(aCls / 8.0) * 0.01;\n';
      body += '    var fS: f32 = wallFootShade(fM.y + fFoot, fM.w + fFoot);\n';
      body += '    if (abs(normalize(fragmentInputs.vNormalW).y) > 0.92) { fS = 1.06; }\n';
      body += '    baseColor = vec4f(baseColor.rgb * fS, baseColor.a);\n  }\n#endif\n';
      // Weathering: a uniform branch (the material's `weather`), arithmetic only.
      body += '  if (uniforms.archWx.w > 0.5) {\n';
      body += '    let wN: vec3f = normalize(fragmentInputs.vNormalW);\n';
      body += '#ifdef ARCHCYL\n    let wU: f32 = fragmentInputs.vArchM.x;\n#else\n';
      body += '    let wU: f32 = dot(fragmentInputs.vPositionW.xz, normalize(vec2f(-wN.z, wN.x) + vec2f(1e-5, 0.0)));\n#endif\n';
      body += `    let wFade: f32 = clamp(1.0 - length(scene.vEyePosition.xyz - fragmentInputs.vPositionW) / ${WEATHER_FADE.toFixed(1)}, 0.0, 1.0);\n`;
      body += '    baseColor = vec4f(archWeather(baseColor.rgb, fragmentInputs.vArchM, aCls, wN, fragmentInputs.vPositionW, uniforms.archWx, wU, wFade), baseColor.a);\n  }\n';
      body += '  archH = mix(aTex.r, aBump.y, aTex.g);\n  archK = aBump.x;\n}';
      // Surface-gradient bump (Mikkelsen 2010) from the screen derivatives of
      // the painted height: no tangents, no normal-map texture, no extra
      // vertex buffer. Outside any branch — derivatives need uniform control
      // flow, and WGSL enforces it.
      const bump = `
{
  let aDpx: vec3f = dpdx(fragmentInputs.vPositionW);
  let aDpy: vec3f = dpdy(fragmentInputs.vPositionW);
  let aHx: f32 = dpdx(archH) * archK;
  let aHy: f32 = dpdy(archH) * archK;
  let aR1: vec3f = cross(aDpy, normalW);
  let aR2: vec3f = cross(normalW, aDpx);
  let aDet: f32 = dot(aDpx, aR1);
  let aRaw: vec3f = abs(aDet) * normalW - sign(aDet) * (aHx * aR1 + aHy * aR2);
  let aN: vec3f = select(normalW, normalize(aRaw), abs(aDet) > 1e-12 && archK > 0.0);
  let aFade: f32 = clamp(1.0 - length(scene.vEyePosition.xyz - fragmentInputs.vPositionW) / ${BUMP_FADE.toFixed(1)}, 0.0, 1.0);
  normalW = normalize(mix(normalW, aN, aFade));
}`;
      return {
        CUSTOM_FRAGMENT_DEFINITIONS: defs,
        CUSTOM_FRAGMENT_UPDATE_DIFFUSE: body,
        CUSTOM_FRAGMENT_BEFORE_LIGHTS: bump,
      };
    }
    let defs = 'varying vec4 vArchM;\nvarying vec4 vArchT;\n';
    for (let i = 0; i < n; i++) defs += `uniform sampler2D archTex${i};\n`;
    defs += `
vec2 archUV(vec4 m, vec4 tile) {
  float u = m.x / tile.x;
  float v = m.y / tile.y;
  if (tile.z > 0.5 && m.z > 0.01) {
    float k = max(1.0, floor(m.z / tile.x + 0.5));
    u = m.x / m.z * k;
  }
  if (tile.w > 0.5 && m.w > 0.01) {
    float k = max(1.0, floor(m.w / tile.y + 0.5));
    v = m.y / m.w * k;
  }
  return vec2(u, v);
}
vec2 archUVy(vec4 m, vec4 tile, float wy, float force) {
  vec4 mm = m;
  vec4 tt = tile;
  if (m.w > 0.01 && (tile.w < 0.5 || m.w < 1.5)) {
    mm.y = wy;
    tt.w = 0.0;
  } else if (m.w > 0.01 && force > 0.5) {
    tt.w = 0.0;
  }
  return archUV(mm, tt);
}${WEATHER_GLSL}${WALL_FOOT_GLSL}`;
    let body = 'float archH = 0.0;\nfloat archK = 0.0;\n{\n  float aRawF = vArchT.a;\n  float aCls = floor((aRawF + 0.5) / 32.0);\n  float aS = aRawF - 32.0 * aCls;\n\n#ifdef ARCHKIT\n  float aKitEase = floor(aCls / 2.0) - 2.0 * floor(aCls / 4.0);\n#else\n  float aKitEase = 0.0;\n#endif\n  vec4 aTex = vec4(0.6, 0.0, 0.6, 1.0);\n  vec3 aSec = vec3(1.0);\n  vec4 aBump = vec4(0.0);\n';
    for (let i = 0; i < n; i++) {
      body += '#ifdef ARCHWORLDY\n';
      body += `  vec4 aT${i} = texture2D(archTex${i}, archUVy(vArchM, archTile${i}, vPositionW.y, aKitEase));\n`;
      body += '#else\n';
      body += `  vec4 aT${i} = texture2D(archTex${i}, archUV(vArchM, archTile${i}));\n`;
      body += '#endif\n';
    }
    for (let i = 0; i < n; i++) {
      body += `  if (abs(aS - ${i}.0) < 0.5) { aTex = aT${i}; aSec = archSec${i}.rgb; aBump = archBump${i}; }\n`;
    }
    body += `  vec3 aPrim = vArchT.rgb * (aTex.r * ${g});\n`;
    body += `  vec3 aSeco = aSec * (aTex.b * ${g});\n`;
    body += '  baseColor.rgb *= mix(aPrim, aSeco, aTex.g);\n';
    body += '#ifdef ARCHKIT\n  if (aCls - 2.0 * floor(aCls / 2.0) > 0.5) {\n';
    body += '    float fFoot = floor(aCls / 8.0) * 0.01;\n';
    body += '    float fS = wallFootShade(vArchM.y + fFoot, vArchM.w + fFoot);\n';
    body += '    if (abs(normalize(vNormalW).y) > 0.92) fS = 1.06;\n';
    body += '    baseColor.rgb *= fS;\n  }\n#endif\n';
    body += '  if (archWx.w > 0.5) {\n';
    body += '    vec3 wN = normalize(vNormalW);\n';
    body += '#ifdef ARCHCYL\n    float wU = vArchM.x;\n#else\n';
    body += '    float wU = dot(vPositionW.xz, normalize(vec2(-wN.z, wN.x) + vec2(1e-5, 0.0)));\n#endif\n';
    body += `    float wFade = clamp(1.0 - length(vEyePosition.xyz - vPositionW) / ${WEATHER_FADE.toFixed(1)}, 0.0, 1.0);\n`;
    body += '    baseColor.rgb = archWeather(baseColor.rgb, vArchM, aCls, wN, vPositionW, archWx, wU, wFade);\n  }\n';
    body += '  archH = mix(aTex.r, aBump.y, aTex.g);\n  archK = aBump.x;\n}';
    const bump = `
{
  vec3 aDpx = dFdx(vPositionW);
  vec3 aDpy = dFdy(vPositionW);
  float aHx = dFdx(archH) * archK;
  float aHy = dFdy(archH) * archK;
  vec3 aR1 = cross(aDpy, normalW);
  vec3 aR2 = cross(normalW, aDpx);
  float aDet = dot(aDpx, aR1);
  vec3 aRaw = abs(aDet) * normalW - sign(aDet) * (aHx * aR1 + aHy * aR2);
  vec3 aN = (abs(aDet) > 1e-12 && archK > 0.0) ? normalize(aRaw) : normalW;
  float aFade = clamp(1.0 - length(vEyePosition.xyz - vPositionW) / ${BUMP_FADE.toFixed(1)}, 0.0, 1.0);
  normalW = normalize(mix(normalW, aN, aFade));
}`;
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: defs,
      CUSTOM_FRAGMENT_UPDATE_DIFFUSE: body,
      CUSTOM_FRAGMENT_BEFORE_LIGHTS: bump,
    };
  }
}

/** Encode a layer choice, and a weathering class, into an instance colour's
 *  alpha (see the header). */
export const archAlpha = (layer: number, wx: number = WX.NONE): number => 1 + layer + 32 * wx;
/** The layer back out of an encoded alpha (CPU side). */
export const archLayerOf = (alpha: number): number => (Math.round(alpha) - 1) % 32;
