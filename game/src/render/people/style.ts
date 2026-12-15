import type {
  AbstractEngine,
  Material,
  MaterialDefines,
  Nullable,
  Scene,
  SubMesh,
  UniformBuffer,
} from '@babylonjs/core';
import type { BaseTexture } from '@babylonjs/core';
import {
  Color3, Constants, Material as BabylonMaterial, MaterialPluginBase, RawTexture, ShaderLanguage, StandardMaterial, Texture,
} from '@babylonjs/core';
import { pinPersonLights } from './gpuGate';

/**
 * The three mannequin looks, as ONE material plugin on a stock
 * StandardMaterial — so the figures keep Babylon's own lighting (the room's
 * hemispheric fill, the hearth, the window spots, the fire lights), its
 * skinning, its fog and the house grade, exactly like every other surface in
 * a room. The plugin only decides what the surface IS (dye, fabric, AO, the
 * leg fade) and how the light it received is turned into paint.
 *
 * Vertex data (the BAKE contract): POSITION, NORMAL, JOINTS_0, WEIGHTS_0,
 * COLOR_0 — five vertex buffers, and this plugin adds NONE (the bind-pose
 * position it needs for noise and the mi-parti split is a varying copied
 * from `position`, before skinning). COLOR_0 is data, not colour:
 *   R = leg-fade mask (0 above mid-thigh, 1 at the sole; long hems too)
 *   G = baked AO (1 = open)
 *   B = 0 body / 1 garment cloth / 0.5 garment TRIM (a band at neck, cuff or hem,
 *       painted `extras.trim_hex`; anything between 0.3 and 0.75 reads as trim)
 * A garment's INSIDE (back faces: a hanging sleeve, a cloak) is painted
 * `extras.lining_hex` when the bake gives one.
 * so the stock `baseColor *= vColor` is overwritten in UPDATE_DIFFUSE.
 *
 * Dual GLSL + native WGSL MaterialPluginBase (OI-4801, matching render/roomDark.ts
 * and render/townSigns.ts): on WebGPU it compiles directly to WGSL without
 * `forceGLSL`, merging material + plugin + bone uniforms into LeftOver so all
 * 8 room lights fit inside WebGPU's 12-UBO stage limit (gpuGate.ts).
 *
 * NOT used: emissiveFresnelParameters (it punched view-locked dark discs into
 * facing surfaces on an earlier body); the rim here is computed from the real
 * surface normal in the fragment stage.
 */

/** A-C are September's. D-F are the November round: D carved and painted wood,
 *  E flat colour shaped by the room's light, F flat colour with nothing else
 *  (the control: what 'flat' costs when the light does no work). */
export type StyleKey = 'A' | 'B' | 'C' | 'D' | 'E' | 'F';

/** Primitive extras as the bake writes them (mirrored onto the material). */
export interface PartExtras {
  part?: string;
  garment?: string;
  slot?: string;
  dye?: string;
  hex?: string;
  dye2?: string;
  dye2_hex?: string;
  trim_hex?: string;
  lining_hex?: string;
  fabric?: string;
  trim?: string;
  pattern?: string;
  len?: string;
  sleeve?: string;
  stand_in_for?: string;
  proof_only?: boolean;
}

/** How a fabric answers light: [sheen, velvet, metal, fur]. The metal channel
 *  says WHICH metal: 1 = mail (rows of rings), 0.6 = plate (smooth steel, a
 *  firmer highlight, no rings); the shader splits them at 0.4 / 0.85. */
const FABRIC: Record<string, [number, number, number, number]> = {
  wool: [0.04, 0, 0, 0],
  'fine wool': [0.07, 0, 0, 0],
  broadcloth: [0.06, 0, 0, 0],
  frieze: [0.02, 0, 0, 0],
  linen: [0.05, 0, 0, 0],
  silk: [0.34, 0, 0, 0],
  satin: [0.42, 0, 0, 0],
  taffeta: [0.36, 0, 0, 0],
  damask: [0.3, 0, 0, 0],
  brocade: [0.32, 0, 0, 0],
  'cloth-of-gold': [0.45, 0, 0, 0],
  velvet: [0.1, 1, 0, 0],
  fur: [0, 0, 0, 1],
  ermine: [0, 0, 0, 1],
  vair: [0, 0, 0, 1],
  miniver: [0, 0, 0, 1],
  leather: [0.16, 0, 0, 0],
  mail: [0, 0, 1, 0],
  plate: [0.2, 0, 0.6, 0],
};

/** Mail's dark ringed iron, and plate's brighter polished steel. */
const MAIL_ALBEDO = '#5E6166';
const PLATE_ALBEDO = '#858A91';
const isMetal = (fab: readonly number[]): boolean => fab[2] > 0.4;
const isPlate = (fab: readonly number[]): boolean => fab[2] > 0.4 && fab[2] < 0.85;

/**
 * Plate pieces whose TRIM region is mail (the bascinet's aventail hangs from
 * the steel skull as a trim band). Every other plate trim stays steel: the
 * great helm's cross and a plate jupon's edges are plate too. The bake writes
 * one fabric per part, so this is the one place a garment is named here.
 */
const TRIM_IS_MAIL = new Set(['bascinet']);

const fabricOf = (f?: string): [number, number, number, number] => {
  if (!f) return FABRIC.wool;
  const k = f.toLowerCase();
  if (FABRIC[k]) return FABRIC[k];
  for (const [name, v] of Object.entries(FABRIC)) if (k.includes(name)) return v;
  return FABRIC.wool;
};

/** The body's own tone per style: beech/ivory, painted ivory, pale memory. */
const BODY: Record<StyleKey, string> = {
  A: '#D6C1A0', B: '#D8BD96', C: '#D2CCBE', D: '#C6A47A', E: '#D9B48F', F: '#D9B48F',
};

/** The sheet's complexion as flesh PAINT (styles D-F): a painted carving wears
 *  its sitter's colouring, so two people never share one bare-wood skin. */
const FLESH: Record<string, string> = {
  pale: '#E9D5C3', fair: '#E3C6AC', freckled: '#DDBA9A', ruddy: '#D7A68B', blotchy: '#D9AE97',
  pocked: '#D4AE96',   // physique.py rolls it from 16; without an entry the lookup missed and they drew bare wood
  tanned: '#C39C7C', weathered: '#B8917A', olive: '#B9976C', swarthy: '#A97B52', dark: '#8A5E40',
};

/** Faint warm light at a dissolving edge (A/B), the mood ivory for C. */
const EDGE_WARM = Color3.FromHexString('#F4D9A8');
export const SPECTRAL_IVORY = Color3.FromHexString('#E9E4D0');

/** Real cloth never reaches albedo 1: a bleached linen at #f4f0ea under
 *  exposure 1.45 is a blown-out white hole. Cap the brightest channel. */
function clothAlbedo(hex: string, fab: string | undefined): Color3 {
  let c = Color3.FromHexString(hex);
  const m = Math.max(c.r, c.g, c.b);
  const cap = (fab ?? '').toLowerCase().includes('linen') ? 0.8 : 0.84;
  if (m > cap) c = c.scale(cap / m);
  return c;
}

export class MannequinPlugin extends MaterialPluginBase {
  /** rgb = albedo, a = 1 on a garment. */
  readonly dye = [1, 1, 1, 0];
  /** rgb = the second dye, a = 1 when mi-parti (x > 0 = figure's LEFT = dye2). */
  readonly dye2 = [0, 0, 0, 0];
  /** rgb = trim paint, a = 1 when the garment has a trim colour. */
  readonly trim = [0, 0, 0, 0];
  /** rgb = lining paint (back faces), a = 1 when the garment has one. */
  readonly lining = [0, 0, 0, 0];
  /** sheen, velvet, mail, fur. */
  readonly fab = [0, 0, 0, 0];
  /** x = leg fade 0..1, y = spectral body translucency (0 = opaque), z = noise seed,
   *  w = rest height of the neck joint (metres, bind pose). */
  readonly fade = [0, 0, 0, 0];
  /** rgb = rim / dissolve-edge colour, a = fresnel rim strength. */
  readonly rim = [0, 0, 0, 0];
  /** x = AO strength, y = saturation, z = edge highlight, w = self-lift. */
  readonly misc = [0.8, 1, 0, 0];
  /** The game (people-look P4): x = whole-body dissolve 0..1 (the wisp's
   *  burn in / out / blink), y = a shape in the dark 0..1 (near-black),
   *  z = how hot the dissolving edge glows. All 0 in the dev viewer. */
  readonly dis = [0, 0, 0, 0];
  /** x = the packed palette's width (one column per part); 0 when not packed. */
  readonly palInfo = [0, 0, 0, 0];
  /** THE PACKED FIGURE (gamemap/GAME_INTERFACE.md): one primitive whose
   *  COLOR_0.a is the part index; each part's paints are a column of this
   *  texture (rows: dye, dye2, trim, lining, fabric, specular). Null on the
   *  dev viewer's one-material-per-primitive files. */
  palette: BaseTexture | null = null;
  /** What the packed palette was painted from, so a re-dye repaints it in place. */
  packedState: PackedState | null = null;

  constructor(material: Material, readonly style: StyleKey) {
    super(material, 'Mannequin', 210, { MQ: false, MQ_TOON: false, MQ_SPECTRAL: false, MQ_WOOD: false, MQ_FLAT: false, MQ_FLATONLY: false, MQ_PACKED: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }

  override getClassName(): string {
    return 'MannequinPlugin';
  }

  override isCompatible(_shaderLanguage: ShaderLanguage): boolean {
    return true;
  }

  override isReadyForSubMesh(_defines: MaterialDefines, _scene: Scene, _engine: AbstractEngine): boolean {
    return this.palette ? this.palette.isReady() : true;
  }

  override prepareDefines(defines: MaterialDefines): void {
    defines['MQ'] = true;
    defines['MQ_TOON'] = this.style === 'B';
    defines['MQ_SPECTRAL'] = this.style === 'C';
    defines['MQ_WOOD'] = this.style === 'D';
    defines['MQ_FLAT'] = this.style === 'E';
    defines['MQ_FLATONLY'] = this.style === 'F';
    defines['MQ_PACKED'] = this.palette !== null;
  }

  override getSamplers(samplers: string[]): void {
    if (this.palette) samplers.push('mqPal');
  }

  override getActiveTextures(activeTextures: BaseTexture[]): void {
    if (this.palette) activeTextures.push(this.palette);
  }

  override hasTexture(texture: BaseTexture): boolean {
    return texture === this.palette;
  }

  /** The palette is this figure's own: it goes with the material. */
  override dispose(forceDisposeTextures?: boolean): void {
    super.dispose(forceDisposeTextures);
    this.palette?.dispose();
    this.palette = null;
  }

  override getUniforms() {
    return {
      ubo: [
        { name: 'mqDye', size: 4, type: 'vec4' },
        { name: 'mqDye2', size: 4, type: 'vec4' },
        { name: 'mqFab', size: 4, type: 'vec4' },
        { name: 'mqTrim', size: 4, type: 'vec4' },
        { name: 'mqLining', size: 4, type: 'vec4' },
        { name: 'mqFade', size: 4, type: 'vec4' },
        { name: 'mqRim', size: 4, type: 'vec4' },
        { name: 'mqMisc', size: 4, type: 'vec4' },
        { name: 'mqDis', size: 4, type: 'vec4' },
        { name: 'mqPalInfo', size: 4, type: 'vec4' },
      ],
      fragment: 'uniform vec4 mqDye;\nuniform vec4 mqDye2;\nuniform vec4 mqFab;\nuniform vec4 mqTrim;\nuniform vec4 mqLining;\nuniform vec4 mqFade;\nuniform vec4 mqRim;\nuniform vec4 mqMisc;\nuniform vec4 mqDis;\nuniform vec4 mqPalInfo;\n',
    };
  }

  override bindForSubMesh(ubo: UniformBuffer, _scene: Scene, _engine: AbstractEngine, _subMesh: SubMesh): void {
    const f4 = (n: string, v: number[]) => ubo.updateFloat4(n, v[0], v[1], v[2], v[3]);
    f4('mqDye', this.dye);
    f4('mqDye2', this.dye2);
    f4('mqFab', this.fab);
    f4('mqTrim', this.trim);
    f4('mqLining', this.lining);
    f4('mqFade', this.fade);
    f4('mqRim', this.rim);
    f4('mqMisc', this.misc);
    f4('mqDis', this.dis);
    f4('mqPalInfo', this.palInfo);
    if (this.palette) ubo.setTexture('mqPal', this.palette);
  }

  override getCustomCode(shaderType: string, lang?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    const wgsl = lang === ShaderLanguage.WGSL;
    if (shaderType === 'vertex') {
      if (wgsl) {
        return {
          CUSTOM_VERTEX_DEFINITIONS: `varying vMqPos: vec3f;
#ifdef MQ_PACKED
varying vMqPart: f32;
#endif
`,
          CUSTOM_VERTEX_UPDATE_POSITION: `vertexOutputs.vMqPos = positionUpdated;
#ifdef MQ_PACKED
#ifdef VERTEXCOLOR
vertexOutputs.vMqPart = colorUpdated.a;
#else
vertexOutputs.vMqPart = 0.0;
#endif
#endif
`,
        };
      }
      return {
        CUSTOM_VERTEX_DEFINITIONS: `varying vec3 vMqPos;
#ifdef MQ_PACKED
varying float vMqPart;
#endif
`,
        // the packed figure's part index rides COLOR_0.a (index / 255)
        CUSTOM_VERTEX_MAIN_BEGIN: `vMqPos = position;
#ifdef MQ_PACKED
#ifdef VERTEXCOLOR
vMqPart = color.a;
#else
vMqPart = 0.0;
#endif
#endif
`,
      };
    }
    if (shaderType !== 'fragment') return null;
    if (wgsl) {
      return {
        CUSTOM_FRAGMENT_DEFINITIONS: FRAG_DEFS_WGSL,
        CUSTOM_FRAGMENT_MAIN_BEGIN: FRAG_DISSOLVE_WGSL,
        CUSTOM_FRAGMENT_UPDATE_DIFFUSE: FRAG_ALBEDO_WGSL,
        CUSTOM_FRAGMENT_BEFORE_FOG: FRAG_SHADE_WGSL,
      };
    }
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: FRAG_DEFS,
      CUSTOM_FRAGMENT_MAIN_BEGIN: FRAG_DISSOLVE,
      CUSTOM_FRAGMENT_UPDATE_DIFFUSE: FRAG_ALBEDO,
      CUSTOM_FRAGMENT_BEFORE_FOG: FRAG_SHADE,
    };
  }
}

const FRAG_DEFS = /* glsl */ `
varying vec3 vMqPos;
#ifdef MQ_PACKED
varying float vMqPart;
uniform sampler2D mqPal;
#endif
float mqHash(vec3 p) {
  p = fract(p * 0.3183099 + vec3(0.1, 0.2, 0.3));
  p *= 17.0;
  return fract(p.x * p.y * p.z * (p.x + p.y + p.z));
}
float mqNoise(vec3 x) {
  vec3 i = floor(x);
  vec3 f = fract(x);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(mix(mqHash(i), mqHash(i + vec3(1.0, 0.0, 0.0)), f.x),
                 mix(mqHash(i + vec3(0.0, 1.0, 0.0)), mqHash(i + vec3(1.0, 1.0, 0.0)), f.x), f.y),
             mix(mix(mqHash(i + vec3(0.0, 0.0, 1.0)), mqHash(i + vec3(1.0, 0.0, 1.0)), f.x),
                 mix(mqHash(i + vec3(0.0, 1.0, 1.0)), mqHash(i + vec3(1.0, 1.0, 1.0)), f.x), f.y), f.z);
}
float mqFbm(vec3 p) {
  return mqNoise(p) * 0.6 + mqNoise(p * 2.31 + vec3(7.1, 1.3, 4.7)) * 0.28 + mqNoise(p * 5.17 + vec3(3.3, 9.1, 2.2)) * 0.12;
}
float mqBayer2(vec2 a) { a = floor(a); return fract(dot(a, vec2(0.5, a.y * 0.75))); }
float mqBayer4(vec2 a) { return mqBayer2(0.5 * a) * 0.25 + mqBayer2(a); }
vec3 mqSat(vec3 c, float s) {
  float l = dot(c, vec3(0.299, 0.587, 0.114));
  return max(mix(vec3(l), c, s), vec3(0.0));
}
// Mail: rows of small rings unwrapped round the body's vertical axis, in the
// BIND pose (so they ride the skin), faded to their average once a ring is
// smaller than a couple of pixels (no moire at the game camera's distance).
float mqMail(vec3 p) {
  float r = max(length(p.xz), 0.05);
  vec2 uv = vec2(atan(p.z, p.x) * r, p.y) / 0.0105;
  float row = floor(uv.y);
  uv.x += mod(row, 2.0) * 0.5;
  vec2 c = fract(uv) - 0.5;
  float d = length(c * vec2(1.0, 1.25));
  float ring = 1.0 - smoothstep(0.05, 0.13, abs(d - 0.34));
  vec2 fw = fwidth(uv);
  float keep = clamp(1.6 - max(fw.x, fw.y) * 2.2, 0.0, 1.0);
  return mix(0.5, ring, keep);
}
`;

/** The leg fade: a noise-edged dithered dissolve keyed on COLOR_0.R, from the
 *  bind-pose position (so the edge rides the leg, it does not swim). Stays
 *  OPAQUE — alpha-test, no sorting — with a faint glow on what survives in
 *  the band. Also the spectral body's dithered translucency. */
const FRAG_DISSOLVE = /* glsl */ `
float mqGlow = 0.0;
// This fragment's paints: the material's own (one material per primitive),
// or the packed figure's column for its part (COLOR_0.a).
vec4 mqD = mqDye;
vec4 mqD2 = mqDye2;
vec4 mqTr = mqTrim;
vec4 mqLi = mqLining;
vec4 mqFb = mqFab;
float mqSpecK = 1.0;
// a plate part whose trim band is mail (the bascinet's aventail): per primitive, trim.a = 2
float mqTrimMail = step(1.5, mqTrim.a);
#ifdef MQ_PACKED
{
  float mqU = (floor(vMqPart * 255.0 + 0.5) + 0.5) / max(mqPalInfo.x, 1.0);
  mqD = texture2D(mqPal, vec2(mqU, 0.5 / 6.0));
  mqD2 = texture2D(mqPal, vec2(mqU, 1.5 / 6.0));
  mqTr = texture2D(mqPal, vec2(mqU, 2.5 / 6.0));
  mqLi = texture2D(mqPal, vec2(mqU, 3.5 / 6.0));
  mqFb = texture2D(mqPal, vec2(mqU, 4.5 / 6.0));
  vec4 mqS = texture2D(mqPal, vec2(mqU, 5.5 / 6.0));
  mqSpecK = mqS.r;
  mqTrimMail = mqS.g;
}
#endif
// Which metal (fabric channel z: 1 mail, 0.6 plate). Arithmetic, not branches:
// the ring pattern's fwidth must stay in uniform control flow under WGSL.
float mqIsTrim = 0.0;
#ifdef VERTEXCOLOR
mqIsTrim = step(0.3, vColor.b) * (1.0 - step(0.75, vColor.b));
#endif
float mqMetalK = step(0.4, mqFb.z);
float mqMailK = max(step(0.85, mqFb.z), mqMetalK * mqIsTrim * step(0.5, mqTrimMail));
float mqPlateK = mqMetalK * (1.0 - mqMailK);
// The game's whole-body burn (a wisp's birth, death and blink): the same
// noise-edged alpha-test as the leg fade, over the whole figure.
if (mqDis.x > 0.001) {
  float mqN2 = mqFbm(vMqPos * 7.0 + vec3(mqFade.z + 3.7));
  float mqCut = mqDis.x * 1.1;
  if (mqN2 < mqCut) discard;
  mqGlow = max(mqGlow, (1.0 - smoothstep(0.0, 0.06, mqN2 - mqCut)) * mqDis.z);
}
#ifdef VERTEXCOLOR
{
  float mqB = mqBayer4(gl_FragCoord.xy);
  if (mqFade.x > 0.001) {
    // Holes that open and grow down the leg: a fine noise field compared
    // against a ramp on the fade mask. Above the ramp nothing goes; below it
    // everything does; between, the noise decides — an organic, ragged
    // thinning rather than a ruled line or a screen door. Where the noise
    // sits just above the cut, the edge glows faintly.
    float n = mqFbm(vMqPos * 22.0 + vec3(mqFade.z));
    float lo = mix(1.05, 0.42, mqFade.x);
    float hi = mix(1.12, 0.84, mqFade.x);
    float ramp = smoothstep(lo, hi, vColor.r);
    float cut = mix(0.1, 0.95, ramp);
    if (ramp > 0.001 && n < cut) discard;
    mqGlow = (1.0 - smoothstep(0.0, 0.05, n - cut)) * step(0.001, ramp) * 0.5;
  }
}
#endif
`;

const FRAG_ALBEDO = /* glsl */ `
baseColor.rgb = mqD.rgb;
if (mqD2.a > 0.5 && vMqPos.x > 0.0) baseColor.rgb = mqD2.rgb;
#ifdef VERTEXCOLOR
if (mqD.a > 0.5 && mqTr.a > 0.5 && vColor.b > 0.3 && vColor.b < 0.75) baseColor.rgb = mqTr.rgb;
#endif
if (mqD.a > 0.5 && mqLi.a > 0.5 && !gl_FrontFacing) baseColor.rgb = mqLi.rgb;
// (the rings are read OUTSIDE the branch: fwidth must run in uniform control
// flow under WGSL, and on a packed figure mqFb comes from the palette, per fragment)
float mqMailV = mqMail(vMqPos);
if (mqMailK > 0.5) baseColor.rgb *= mix(0.45, 1.35, mqMailV);
#ifdef MQ_WOOD
{
  // Limewood: long grain running up the figure, a slow figure across it.
  float mqG = mqNoise(vec3(vMqPos.x * 38.0, vMqPos.y * 2.2, vMqPos.z * 38.0));
  float mqG2 = mqNoise(vec3(vMqPos.x * 9.0, vMqPos.y * 1.6, vMqPos.z * 9.0) + 11.0);
  if (mqD.a < 0.5) {
    baseColor.rgb *= mix(0.95, 1.035, mqG) * mix(0.96, 1.03, mqG2);
  } else {
    // Paint over gesso over wood: the pigment sits a touch chalky and uneven.
    baseColor.rgb = mix(baseColor.rgb, vec3(dot(baseColor.rgb, vec3(0.3, 0.59, 0.11))), 0.1);
    baseColor.rgb *= mix(0.93, 1.05, mqG2);
  }
}
#endif
`;

const FRAG_SHADE = /* glsl */ `
{
  vec3 mqN = normalW;
  float mqNdV = clamp(dot(mqN, viewDirectionW), 0.0, 1.0);
  float mqFr = pow(1.0 - mqNdV, 3.0);
  float mqAO = 1.0;
#ifdef VERTEXCOLOR
  mqAO = mix(1.0, vColor.g, mqMisc.x);
#endif
  vec3 mqAlb = mqSat(baseColor.rgb, mqMisc.y);
  vec3 mqDir = diffuseBase;
  float mqL = dot(mqDir, vec3(0.299, 0.587, 0.114));
  vec3 mqAmb = vAmbientColor;
#ifdef MQ_TOON
  // A painted miniature: the FORM is in the paint, not in the room's light.
  // Painters light a figure from above ("zenithal"), so the paint is a
  // three-band ramp on the normal against up-and-toward-the-eye: a shade, a
  // mid tone and a highlight. The room still decides how bright and how warm
  // the figure is at this spot (the hearth side glows, the far side cools),
  // softened so it never fights the paint. A dark wash settles in the
  // recesses (the baked AO, banded).
  vec3 mqSceneL = mqDir + mqAmb;
  float mqLum = max(dot(mqSceneL, vec3(0.299, 0.587, 0.114)), 0.001);
  vec3 mqHue = mix(vec3(1.0), mqSceneL / mqLum, 0.55);
  float mqLevel = pow(mqLum, 0.5) * 0.92;
  vec3 mqPd = normalize(vec3(0.0, 1.0, 0.0) + viewDirectionW * 0.55);
  float mqNl = dot(mqN, mqPd);
  float mqBand = 0.46 + 0.32 * smoothstep(-0.14, -0.08, mqNl) + 0.3 * smoothstep(0.5, 0.56, mqNl);
#ifdef VERTEXCOLOR
  mqAO = mix(0.55, 1.0, smoothstep(0.28, 0.76, vColor.g));
#endif
  vec3 mqLit = mqAlb * mqHue * mqLevel * mqBand * mqAO;
#elif defined(MQ_WOOD)
  // Carved: the chisel's planes show. The true face normal (from screen
  // derivatives) against a zenithal key says how far this facet tips from
  // the smooth surface the room lit; that difference is laid over the
  // room's light, so the planes read without a second lighting pass.
  vec3 mqFn = normalize(cross(dFdx(vPositionW), dFdy(vPositionW)));
  if (dot(mqFn, viewDirectionW) < 0.0) mqFn = -mqFn;
  vec3 mqKey = normalize(vec3(0.0, 1.0, 0.0) + viewDirectionW * 0.6);
  // the face and hands are cut finer than cloth: their facets are kept faint,
  // or a dense mesh draws contour rings across a cheek
  float mqFacet = clamp(1.0 + mix(0.22, 0.26, step(0.5, mqD.a)) * (dot(mqFn, mqKey) - dot(mqN, mqKey)), 0.72, 1.28);
#ifdef VERTEXCOLOR
  // a dark wash settles in the cuts
  mqAO = mix(0.42, 1.0, smoothstep(0.22, 0.8, vColor.g));
#endif
  vec3 mqSceneL = mqDir + mqAmb;
  float mqLum = max(dot(mqSceneL, vec3(0.299, 0.587, 0.114)), 0.001);
  vec3 mqLit = mqAlb * (mqSceneL / mqLum) * (pow(mqLum, 0.58) * 1.06) * mqFacet * mqAO;
  // worn high spots: paint rubbed thin on the upper edges, wood polished by hands
  mqLit += pow(1.0 - mqNdV, 2.4) * smoothstep(-0.1, 0.8, mqN.y) * (mqAlb * 0.5 + vec3(0.16, 0.13, 0.09)) * (0.2 + (pow(mqLum, 0.58) * 1.06)) * 0.55;
#elif defined(MQ_FLAT)
  // Flat colour, and the room does the modelling: the light's contrast is
  // compressed (no black side to a figure), the creases keep a soft baked
  // shade, the figure darkens a little toward the floor it stands on, and
  // its upper edges pick up the room's own light as a thin rim.
  vec3 mqSceneL = mqDir + mqAmb * 1.25;
  float mqLum = max(dot(mqSceneL, vec3(0.299, 0.587, 0.114)), 0.001);
  float mqGround = mix(0.78, 1.0, smoothstep(0.0, 1.0, vMqPos.y));
  vec3 mqLit = mqAlb * (mqSceneL / mqLum) * pow(mqLum, 0.6) * mix(1.0, mqAO, 0.75) * mqGround;
  mqLit += pow(1.0 - mqNdV, 3.0) * smoothstep(-0.2, 0.7, mqN.y) * (mqSceneL / mqLum) * (mqAlb * 0.6 + 0.12) * pow(mqLum, 0.6) * 0.7;
#elif defined(MQ_FLATONLY)
  // The control: the dye, at the room's brightness, and nothing else.
  float mqLum = max(dot(mqDir + mqAmb, vec3(0.299, 0.587, 0.114)), 0.001);
  vec3 mqLit = mqAlb * (mqAmb * 1.7 + vec3(0.1));
#else
  vec3 mqLit = (mqDir * mix(1.0, mqAO, 0.6) + mqAmb * mqAO) * mqAlb;
#endif
  float mqLd = clamp(mqL, 0.0, 1.5);
#ifdef MQ_TOON
  mqLd = mqLevel;
#endif
#if defined(MQ_FLAT) || defined(MQ_FLATONLY)
  // flat styles take no sheen, pile or specular: the fabric is told by colour alone
  color.rgb = mqLit + mqRim.rgb * mqGlow * 0.75;
#else
  // silk & satin: a lustrous band where an overhead light would glance off,
  // and a grazing sheen, both carried by whatever light is there
  vec3 mqH = normalize(viewDirectionW + vec3(0.0, 1.0, 0.0));
  float mqGloss = pow(max(dot(mqN, mqH), 0.0), 16.0);
  mqLit += mqFb.x * (mqGloss * 0.85 + mqFr * 0.55) * (mqAlb * 0.5 + 0.5) * (0.2 + mqLd) * mqAO;
  // velvet: the pile swallows light face-on and glows in its own colour at the edge
  mqLit = mix(mqLit, mqLit * 0.72 + mqAlb * pow(1.0 - mqNdV, 2.0) * 1.1 * (0.25 + mqLd), mqFb.y);
  // fur: lighter, softer, barely shaded, and a soft halo of hairs at the edge
  mqLit = mix(mqLit, (mqDir * 0.55 + mqAmb * 1.4 + vec3(0.05)) * mix(mqAlb, vec3(0.95), 0.25) * mix(1.0, mqAO, 0.5), mqFb.w);
  mqLit += mqFb.w * pow(1.0 - mqNdV, 1.5) * 0.3 * (mqAlb + 0.2) * (0.3 + mqLd);
  // metal: catches every light, and the room's own glow along its edges
  mqLit += mqMetalK * (finalSpecular * 1.4 * mqSpecK + mqFr * (mqAmb * 2.0 + mqDir * 0.4)) * mqAO;
  mqLit += (1.0 - mqMetalK) * finalSpecular * mqAO * mqSpecK;
  // plate: polished steel, no rings — a stronger specular and one firm
  // overhead glint along the curve of a helm or a breastplate
  mqLit += mqPlateK * (finalSpecular * 0.9 * mqSpecK
    + pow(max(dot(mqN, mqH), 0.0), 40.0) * vec3(0.55, 0.57, 0.6) * (0.25 + mqLd)) * mqAO;
  // painted edge highlight: the upper edges catch a lighter tone of the same paint
  mqLit += mqMisc.z * pow(1.0 - mqNdV, 2.2) * smoothstep(-0.15, 0.7, mqN.y) * (mqAlb * 0.7 + 0.2) * (0.25 + mqLd);
  // self-lift (the spectral glow) and the fresnel rim
  mqLit += mqAlb * mqMisc.w;
  mqLit += mqRim.rgb * mqRim.a * mqFr;
#ifdef MQ_SPECTRAL
  // "as remembered": a little of the colour drained toward the ivory of memory
  float mqGrey = dot(mqLit, vec3(0.299, 0.587, 0.114));
  mqLit = mix(mqLit, mqGrey * mqRim.rgb * 1.05, mqD.a > 0.5 ? 0.12 : 0.35);
#endif
  // the dissolving edge glows faintly
  mqLit += mqRim.rgb * mqGlow * 0.75;
  color.rgb = mqLit;
#endif
  // a shape in the dark (the room lighting epic): near-black, a faint cool floor
  color.rgb = mix(color.rgb, color.rgb * 0.05 + vec3(0.008, 0.01, 0.016), mqDis.y);
#ifdef MQ_SPECTRAL
  // The remembered body is translucent at the heart and solid at the rim —
  // the ghost's own read — blended over a depth pre-pass so only its nearest
  // surface shows (no arm-through-torso doubling, no sorting inside a body).
  // The head stays nearly solid: through a translucent egg the eye would
  // find the inside of the collar behind it.
  if (mqFade.y > 0.001) {
    float mqHead = smoothstep(mqFade.w - 0.02, mqFade.w + 0.07, vMqPos.y);
    color.a = mix(mix(1.0 - mqFade.y, 1.0, pow(1.0 - mqNdV, 1.6)), 0.93, mqHead);
  }
#endif
}
`;

const FRAG_DEFS_WGSL = /* wgsl */ `
varying vMqPos: vec3f;
#ifdef MQ_PACKED
varying vMqPart: f32;
var mqPalSampler: sampler;
var mqPal: texture_2d<f32>;
#endif
fn mqHash(pIn: vec3f) -> f32 {
  var p = fract(pIn * 0.3183099 + vec3f(0.1, 0.2, 0.3)) * 17.0;
  return fract(p.x * p.y * p.z * (p.x + p.y + p.z));
}
fn mqNoise(x: vec3f) -> f32 {
  let i = floor(x); var f = fract(x);
  f = f * f * (vec3f(3.0) - 2.0 * f);
  return mix(mix(mix(mqHash(i), mqHash(i + vec3f(1.0, 0.0, 0.0)), f.x),
                 mix(mqHash(i + vec3f(0.0, 1.0, 0.0)), mqHash(i + vec3f(1.0, 1.0, 0.0)), f.x), f.y),
             mix(mix(mqHash(i + vec3f(0.0, 0.0, 1.0)), mqHash(i + vec3f(1.0, 0.0, 1.0)), f.x),
                 mix(mqHash(i + vec3f(0.0, 1.0, 1.0)), mqHash(i + vec3f(1.0, 1.0, 1.0)), f.x), f.y), f.z);
}
fn mqFbm(p: vec3f) -> f32 {
  return mqNoise(p) * 0.6 + mqNoise(p * 2.31 + vec3f(7.1, 1.3, 4.7)) * 0.28 + mqNoise(p * 5.17 + vec3f(3.3, 9.1, 2.2)) * 0.12;
}
fn mqSat(c: vec3f, s: f32) -> vec3f {
  return max(mix(vec3f(dot(c, vec3f(0.299, 0.587, 0.114))), c, s), vec3f(0.0));
}
fn mqMail(p: vec3f) -> f32 {
  let r = max(length(p.xz), 0.05);
  var uv = vec2f(atan2(p.z, p.x) * r, p.y) / 0.0105;
  let row = floor(uv.y);
  uv.x += (row - 2.0 * floor(row * 0.5)) * 0.5;
  let ring = 1.0 - smoothstep(0.05, 0.13, abs(length((fract(uv) - vec2f(0.5)) * vec2f(1.0, 1.25)) - 0.34));
  let fw = fwidth(uv);
  return mix(0.5, ring, clamp(1.6 - max(fw.x, fw.y) * 2.2, 0.0, 1.0));
}
`;

const FRAG_DISSOLVE_WGSL = /* wgsl */ `
let mqMailV = mqMail(fragmentInputs.vMqPos);
#ifdef MQ_WOOD
let mqCr = cross(dpdx(fragmentInputs.vPositionW), dpdy(fragmentInputs.vPositionW));
let mqFnBase = mqCr / max(length(mqCr), 1e-6);
#endif
var mqGlow: f32 = 0.0;
var mqD = uniforms.mqDye; var mqD2 = uniforms.mqDye2;
var mqTr = uniforms.mqTrim; var mqLi = uniforms.mqLining; var mqFb = uniforms.mqFab;
var mqSpecK: f32 = 1.0; var mqTrimMail: f32 = step(1.5, uniforms.mqTrim.a);
#ifdef MQ_PACKED
{
  let mqU = (floor(fragmentInputs.vMqPart * 255.0 + 0.5) + 0.5) / max(uniforms.mqPalInfo.x, 1.0);
  mqD = textureSampleLevel(mqPal, mqPalSampler, vec2f(mqU, 0.5 / 6.0), 0.0);
  mqD2 = textureSampleLevel(mqPal, mqPalSampler, vec2f(mqU, 1.5 / 6.0), 0.0);
  mqTr = textureSampleLevel(mqPal, mqPalSampler, vec2f(mqU, 2.5 / 6.0), 0.0);
  mqLi = textureSampleLevel(mqPal, mqPalSampler, vec2f(mqU, 3.5 / 6.0), 0.0);
  mqFb = textureSampleLevel(mqPal, mqPalSampler, vec2f(mqU, 4.5 / 6.0), 0.0);
  let mqS = textureSampleLevel(mqPal, mqPalSampler, vec2f(mqU, 5.5 / 6.0), 0.0);
  mqSpecK = mqS.r; mqTrimMail = mqS.g;
}
#endif
var mqIsTrim: f32 = 0.0;
#ifdef VERTEXCOLOR
mqIsTrim = step(0.3, fragmentInputs.vColor.b) * (1.0 - step(0.75, fragmentInputs.vColor.b));
#endif
let mqMetalK = step(0.4, mqFb.z);
let mqMailK = max(step(0.85, mqFb.z), mqMetalK * mqIsTrim * step(0.5, mqTrimMail));
let mqPlateK = mqMetalK * (1.0 - mqMailK);
if (uniforms.mqDis.x > 0.001) {
  let mqN2 = mqFbm(fragmentInputs.vMqPos * 7.0 + vec3f(uniforms.mqFade.z + 3.7));
  let mqCut = uniforms.mqDis.x * 1.1;
  if (mqN2 < mqCut) { discard; }
  mqGlow = max(mqGlow, (1.0 - smoothstep(0.0, 0.06, mqN2 - mqCut)) * uniforms.mqDis.z);
}
#ifdef VERTEXCOLOR
if (uniforms.mqFade.x > 0.001) {
  let mqFadeN = mqFbm(fragmentInputs.vMqPos * 22.0 + vec3f(uniforms.mqFade.z));
  let mqRamp = smoothstep(mix(1.05, 0.42, uniforms.mqFade.x), mix(1.12, 0.84, uniforms.mqFade.x), fragmentInputs.vColor.r);
  let mqCut2 = mix(0.1, 0.95, mqRamp);
  if (mqRamp > 0.001 && mqFadeN < mqCut2) { discard; }
  mqGlow = (1.0 - smoothstep(0.0, 0.05, mqFadeN - mqCut2)) * step(0.001, mqRamp) * 0.5;
}
#endif
`;

const FRAG_ALBEDO_WGSL = /* wgsl */ `
{
  var mqBase = mqD.rgb;
  if (mqD2.a > 0.5 && fragmentInputs.vMqPos.x > 0.0) { mqBase = mqD2.rgb; }
#ifdef VERTEXCOLOR
  if (mqD.a > 0.5 && mqTr.a > 0.5 && fragmentInputs.vColor.b > 0.3 && fragmentInputs.vColor.b < 0.75) { mqBase = mqTr.rgb; }
#endif
  if (mqD.a > 0.5 && mqLi.a > 0.5 && !fragmentInputs.frontFacing) { mqBase = mqLi.rgb; }
  if (mqMailK > 0.5) { mqBase *= mix(0.45, 1.35, mqMailV); }
#ifdef MQ_WOOD
  let mqG = mqNoise(vec3f(fragmentInputs.vMqPos.x * 38.0, fragmentInputs.vMqPos.y * 2.2, fragmentInputs.vMqPos.z * 38.0));
  let mqG2 = mqNoise(vec3f(fragmentInputs.vMqPos.x * 9.0, fragmentInputs.vMqPos.y * 1.6, fragmentInputs.vMqPos.z * 9.0) + vec3f(11.0));
  if (mqD.a < 0.5) { mqBase *= mix(0.95, 1.035, mqG) * mix(0.96, 1.03, mqG2); }
  else { mqBase = mix(mqBase, vec3f(dot(mqBase, vec3f(0.3, 0.59, 0.11))), 0.1) * mix(0.93, 1.05, mqG2); }
#endif
  baseColor = vec4f(mqBase, baseColor.a);
}
`;

const FRAG_SHADE_WGSL = /* wgsl */ `
{
  let mqN = normalW; let mqNdV = clamp(dot(mqN, viewDirectionW), 0.0, 1.0);
  let mqFr = pow(max(1.0 - mqNdV, 0.0), 3.0);
  var mqAO: f32 = 1.0;
#ifdef VERTEXCOLOR
  mqAO = mix(1.0, fragmentInputs.vColor.g, uniforms.mqMisc.x);
#endif
  let mqAlb = mqSat(baseColor.rgb, uniforms.mqMisc.y);
  let mqDir = diffuseBase; let mqL = dot(mqDir, vec3f(0.299, 0.587, 0.114)); let mqAmb = uniforms.vAmbientColor;
#ifdef MQ_TOON
  let mqSceneL = mqDir + mqAmb; let mqLum = max(dot(mqSceneL, vec3f(0.299, 0.587, 0.114)), 0.001);
  let mqLevel = pow(mqLum, 0.5) * 0.92;
  let mqNl = dot(mqN, normalize(vec3f(0.0, 1.0, 0.0) + viewDirectionW * 0.55));
  let mqBand = 0.46 + 0.32 * smoothstep(-0.14, -0.08, mqNl) + 0.3 * smoothstep(0.5, 0.56, mqNl);
#ifdef VERTEXCOLOR
  mqAO = mix(0.55, 1.0, smoothstep(0.28, 0.76, fragmentInputs.vColor.g));
#endif
  var mqLit = mqAlb * mix(vec3f(1.0), mqSceneL / mqLum, 0.55) * mqLevel * mqBand * mqAO;
#elif defined(MQ_WOOD)
  var mqFn = mqFnBase; if (dot(mqFn, viewDirectionW) < 0.0) { mqFn = -mqFn; }
  let mqKey = normalize(vec3f(0.0, 1.0, 0.0) + viewDirectionW * 0.6);
  let mqFacet = clamp(1.0 + mix(0.22, 0.26, step(0.5, mqD.a)) * (dot(mqFn, mqKey) - dot(mqN, mqKey)), 0.72, 1.28);
#ifdef VERTEXCOLOR
  mqAO = mix(0.42, 1.0, smoothstep(0.22, 0.8, fragmentInputs.vColor.g));
#endif
  let mqSceneL = mqDir + mqAmb; let mqLum = max(dot(mqSceneL, vec3f(0.299, 0.587, 0.114)), 0.001);
  let mqPowLum = pow(mqLum, 0.58) * 1.06;
  var mqLit = mqAlb * (mqSceneL / mqLum) * mqPowLum * mqFacet * mqAO;
  mqLit += pow(max(1.0 - mqNdV, 0.0), 2.4) * smoothstep(-0.1, 0.8, mqN.y) * (mqAlb * 0.5 + vec3f(0.16, 0.13, 0.09)) * (0.2 + mqPowLum) * 0.55;
#elif defined(MQ_FLAT)
  let mqSceneL = mqDir + mqAmb * 1.25; let mqLum = max(dot(mqSceneL, vec3f(0.299, 0.587, 0.114)), 0.001);
  let mqPowLum = pow(mqLum, 0.6); let mqGround = mix(0.78, 1.0, smoothstep(0.0, 1.0, fragmentInputs.vMqPos.y));
  var mqLit = mqAlb * (mqSceneL / mqLum) * mqPowLum * mix(1.0, mqAO, 0.75) * mqGround;
  mqLit += pow(max(1.0 - mqNdV, 0.0), 3.0) * smoothstep(-0.2, 0.7, mqN.y) * (mqSceneL / mqLum) * (mqAlb * 0.6 + vec3f(0.12)) * mqPowLum * 0.7;
#elif defined(MQ_FLATONLY)
  var mqLit = mqAlb * (mqAmb * 1.7 + vec3f(0.1));
#else
  var mqLit = (mqDir * mix(1.0, mqAO, 0.6) + mqAmb * mqAO) * mqAlb;
#endif
  var mqLd = clamp(mqL, 0.0, 1.5);
#ifdef MQ_TOON
  mqLd = mqLevel;
#endif
  var mqOut: vec3f;
#if defined(MQ_FLAT) || defined(MQ_FLATONLY)
  mqOut = mqLit + uniforms.mqRim.rgb * mqGlow * 0.75;
#else
  let mqH = normalize(viewDirectionW + vec3f(0.0, 1.0, 0.0));
  let mqGloss = pow(max(dot(mqN, mqH), 0.0), 16.0);
  mqLit += mqFb.x * (mqGloss * 0.85 + mqFr * 0.55) * (mqAlb * 0.5 + vec3f(0.5)) * (0.2 + mqLd) * mqAO;
  mqLit = mix(mqLit, mqLit * 0.72 + mqAlb * pow(max(1.0 - mqNdV, 0.0), 2.0) * 1.1 * (0.25 + mqLd), mqFb.y);
  mqLit = mix(mqLit, (mqDir * 0.55 + mqAmb * 1.4 + vec3f(0.05)) * mix(mqAlb, vec3f(0.95), 0.25) * mix(1.0, mqAO, 0.5), mqFb.w);
  mqLit += mqFb.w * pow(max(1.0 - mqNdV, 0.0), 1.5) * 0.3 * (mqAlb + vec3f(0.2)) * (0.3 + mqLd);
  mqLit += mqMetalK * (finalSpecular * 1.4 * mqSpecK + mqFr * (mqAmb * 2.0 + mqDir * 0.4)) * mqAO;
  mqLit += (1.0 - mqMetalK) * finalSpecular * mqAO * mqSpecK;
  mqLit += mqPlateK * (finalSpecular * 0.9 * mqSpecK
    + pow(max(dot(mqN, mqH), 0.0), 40.0) * vec3f(0.55, 0.57, 0.6) * (0.25 + mqLd)) * mqAO;
  mqLit += uniforms.mqMisc.z * pow(max(1.0 - mqNdV, 0.0), 2.2) * smoothstep(-0.15, 0.7, mqN.y) * (mqAlb * 0.7 + vec3f(0.2)) * (0.25 + mqLd);
  mqLit += mqAlb * uniforms.mqMisc.w + uniforms.mqRim.rgb * uniforms.mqRim.a * mqFr;
#ifdef MQ_SPECTRAL
  let mqGrey = dot(mqLit, vec3f(0.299, 0.587, 0.114));
  mqLit = mix(mqLit, mqGrey * uniforms.mqRim.rgb * 1.05, select(0.35, 0.12, mqD.a > 0.5));
#endif
  mqOut = mqLit + uniforms.mqRim.rgb * mqGlow * 0.75;
#endif
  mqOut = mix(mqOut, mqOut * 0.05 + vec3f(0.008, 0.01, 0.016), uniforms.mqDis.y);
  var mqAlpha = color.a;
#ifdef MQ_SPECTRAL
  if (uniforms.mqFade.y > 0.001) {
    let mqHead = smoothstep(uniforms.mqFade.w - 0.02, uniforms.mqFade.w + 0.07, fragmentInputs.vMqPos.y);
    mqAlpha = mix(mix(1.0 - uniforms.mqFade.y, 1.0, pow(max(1.0 - mqNdV, 0.0), 1.6)), 0.93, mqHead);
  }
#endif
  color = vec4f(mqOut, mqAlpha);
}
`;

export interface PartMaterial {
  mat: StandardMaterial;
  plug: MannequinPlugin;
  garment: boolean;
}

/**
 * One material for one primitive of one figure, built from its extras only —
 * no soul and no garment is named anywhere in here, so whatever the bake
 * lane adds (hose, hoods, mail, hair...) is dressed by the same rule.
 */
export function makePartMaterial(
  scene: Scene, name: string, style: StyleKey, ex: PartExtras, complexion?: string,
): PartMaterial {
  const garment = !!ex.garment || (ex.part !== undefined && ex.part !== 'body');
  const mat = new StandardMaterial(name, scene);
  const plug = new MannequinPlugin(mat, style);
  mat.diffuseColor = Color3.White();
  mat.ambientColor = Color3.White();
  mat.emissiveColor = Color3.Black();
  // The house rule (8 lights on native WGSL & WebGL; 7 only if ever GLSL-fallback on WebGPU).
  pinPersonLights(mat, scene);
  const fab = fabricOf(ex.fabric);
  const metal = isMetal(fab);
  mat.specularColor = metal ? new Color3(0.7, 0.72, 0.75)
    : fab[0] > 0.25 ? new Color3(0.16, 0.15, 0.14) : new Color3(0.02, 0.02, 0.02);
  mat.specularPower = metal ? 42 : fab[0] > 0.25 ? 26 : 8;
  if (garment) {
    // Cloth is a shell: its inside shows at the neck, the sleeves and a hem
    // seen from below. Lit from the side the eye is on.
    mat.backFaceCulling = false;
    mat.twoSidedLighting = true;
  }

  if (garment) {
    const c = metal ? Color3.FromHexString(isPlate(fab) ? PLATE_ALBEDO : MAIL_ALBEDO) : clothAlbedo(ex.hex ?? '#8A8378', ex.fabric);
    plug.dye.splice(0, 4, c.r, c.g, c.b, 1);
    if (ex.dye2_hex) {
      const c2 = clothAlbedo(ex.dye2_hex, ex.fabric);
      plug.dye2.splice(0, 4, c2.r, c2.g, c2.b, 1);
    }
    plug.fab.splice(0, 4, ...fab);
    const trimMail = isPlate(fab) && TRIM_IS_MAIL.has(ex.garment ?? '');
    if (trimMail) {
      // the aventail: the mail's own iron, and trim.a = 2 tells the shader it is ringed
      const t = Color3.FromHexString(MAIL_ALBEDO);
      plug.trim.splice(0, 4, t.r, t.g, t.b, 2);
    } else if (ex.trim_hex) {
      const t = clothAlbedo(ex.trim_hex, ex.fabric);
      plug.trim.splice(0, 4, t.r, t.g, t.b, 1);
    }
    if (ex.lining_hex) {
      const l = clothAlbedo(ex.lining_hex, ex.fabric);
      plug.lining.splice(0, 4, l.r, l.g, l.b, 1);
    }
  } else {
    let b = Color3.FromHexString(BODY[style]);
    const flesh = complexion ? FLESH[complexion.toLowerCase()] : undefined;
    if (flesh && (style === 'D' || style === 'E' || style === 'F')) {
      // D: paint over limewood, the wood still warming it; E/F: the paint alone
      b = style === 'D' ? Color3.Lerp(b, Color3.FromHexString(flesh), 0.7) : Color3.FromHexString(flesh);
    }
    plug.dye.splice(0, 4, b.r, b.g, b.b, 0);
    // The mannequin's own surface: A a satin lacquered beech, B painted, C memory.
    plug.fab.splice(0, 4, style === 'A' ? 0.12 : style === 'B' ? 0.05 : style === 'D' ? 0.1 : 0.08, 0, 0, 0);
  }

  // Style dials: [AO strength, saturation, edge highlight, self-lift] and rim.
  if (style === 'A') {
    plug.misc.splice(0, 4, 0.85, 1.0, 0.0, 0.0);
    plug.rim.splice(0, 4, EDGE_WARM.r, EDGE_WARM.g, EDGE_WARM.b, 0.0);
  } else if (style === 'B') {
    plug.misc.splice(0, 4, 1.0, 1.32, 0.8, 0.0);
    plug.rim.splice(0, 4, EDGE_WARM.r, EDGE_WARM.g, EDGE_WARM.b, 0.0);
  } else if (style === 'D') {
    plug.misc.splice(0, 4, 1.0, 1.08, 0.0, 0.0);
    plug.rim.splice(0, 4, EDGE_WARM.r, EDGE_WARM.g, EDGE_WARM.b, 0.0);
  } else if (style === 'E' || style === 'F') {
    plug.misc.splice(0, 4, 1.0, 1.12, 0.0, 0.0);
    plug.rim.splice(0, 4, EDGE_WARM.r, EDGE_WARM.g, EDGE_WARM.b, 0.0);
  } else {
    plug.misc.splice(0, 4, 0.6, 0.9, 0.0, garment ? 0.12 : 0.18);
    plug.rim.splice(0, 4, SPECTRAL_IVORY.r, SPECTRAL_IVORY.g, SPECTRAL_IVORY.b, garment ? 0.7 : 0.9);
    if (!garment) {
      plug.fade[1] = 0.5;
      mat.transparencyMode = BabylonMaterial.MATERIAL_ALPHABLEND;
      mat.needDepthPrePass = true;
    }
  }
  return { mat, plug, garment };
}

/** One part of a PACKED figure, as the file's `parts[]` lists it (GAME_INTERFACE.md). */
export interface PackedPart {
  index: number;
  name?: string;
  extras?: PartExtras & { complexion?: string };
}

/** Rows of the packed palette (one column per part). */
const PAL_ROWS = 6;

/**
 * A payload's paints for one garment (the server's re-dye: the body file's key
 * covers geometry only, so the same file can arrive in other colours). Keyed by
 * the packed file's `parts[i].extras.garment`; a null field keeps the file's value.
 */
export interface PaletteEntry {
  hex?: string | null;
  dye2_hex?: string | null;
  trim_hex?: string | null;
  lining_hex?: string | null;
  fabric?: string | null;
  pattern?: string | null;
}
export type BodyPalette = Record<string, PaletteEntry>;

/** A packed figure's palette, as painted: kept with the material so a re-dye repaints it. */
export interface PackedState {
  readonly parts: PackedPart[];
  readonly style: StyleKey;
  readonly complexion?: string;
  readonly W: number;
  readonly data: Uint8Array;
}

const HEX_RE = /^#[0-9a-fA-F]{6}$/;
const PAL_FIELDS = ['hex', 'dye2_hex', 'trim_hex', 'lining_hex', 'fabric', 'pattern'] as const;

/** A column's extras: the file's, with the palette entry for its garment laid over (null fields keep the file's). */
function columnExtras(st: PackedState, col: number, palette: BodyPalette | null): PartExtras & { complexion?: string } {
  const ex = st.parts.find((p) => p.index === col)?.extras ?? {};
  const e = col > 0 && ex.garment && palette ? palette[ex.garment] : undefined;
  if (!e) return ex;
  const out: PartExtras & { complexion?: string } = { ...ex };
  for (const k of PAL_FIELDS) {
    const v = e[k];
    if (typeof v !== 'string' || !v) continue;
    if (k.endsWith('hex') && !HEX_RE.test(v)) continue;
    out[k] = v;
  }
  // A palette entry naming a pattern (plain / heraldic without dye2) clears any stale baked mi-parti split.
  if ((e.pattern && !e.dye2_hex) || ('dye2_hex' in e && e.dye2_hex === null)) {
    out.dye2_hex = undefined;
  }
  return out;
}

/** Paint one part's column (every row: a re-dye clears what the last paint set). */
function paintColumn(st: PackedState, col: number, ex: PartExtras & { complexion?: string }): void {
  const { W, data, style } = st;
  const put = (row: number, v: [number, number, number, number]): void => {
    const o = (row * W + col) * 4;
    for (let k = 0; k < 4; k++) data[o + k] = Math.round(Math.min(1, Math.max(0, v[k])) * 255);
  };
  for (let row = 0; row < PAL_ROWS; row++) put(row, [0, 0, 0, 0]);
  if (col === 0) {
    // the body: the sitter's colouring painted over the limewood (style D)
    let b = Color3.FromHexString(BODY[style]);
    const cx = st.complexion ?? ex.complexion;
    const flesh = ex.hex ?? (cx ? FLESH[cx.toLowerCase()] : undefined);
    if (flesh && (style === 'D' || style === 'E' || style === 'F')) {
      b = style === 'D' ? Color3.Lerp(b, Color3.FromHexString(flesh), 0.7) : Color3.FromHexString(flesh);
    }
    put(0, [b.r, b.g, b.b, 0]);
    put(4, [style === 'D' ? 0.1 : 0.08, 0, 0, 0]);
    put(5, [0.03, 0, 0, 0]);
    return;
  }
  const fab = fabricOf(ex.fabric);
  const metal = isMetal(fab);
  const c = metal ? Color3.FromHexString(isPlate(fab) ? PLATE_ALBEDO : MAIL_ALBEDO) : clothAlbedo(ex.hex ?? '#8A8378', ex.fabric);
  put(0, [c.r, c.g, c.b, 1]);
  if (ex.dye2_hex) {
    const c2 = clothAlbedo(ex.dye2_hex, ex.fabric);
    put(1, [c2.r, c2.g, c2.b, 1]);
  }
  const trimMail = isPlate(fab) && TRIM_IS_MAIL.has(ex.garment ?? '');
  if (trimMail) {
    // the aventail: the mail's own iron (row 5 .g tells the shader it is ringed)
    const t = Color3.FromHexString(MAIL_ALBEDO);
    put(2, [t.r, t.g, t.b, 1]);
  } else if (ex.trim_hex) {
    const t = clothAlbedo(ex.trim_hex, ex.fabric);
    put(2, [t.r, t.g, t.b, 1]);
  }
  if (ex.lining_hex) {
    const l = clothAlbedo(ex.lining_hex, ex.fabric);
    put(3, [l.r, l.g, l.b, 1]);
  }
  put(4, fab);
  // r: the dev viewer's per-primitive specular, as a share of the metal's; g: the trim is mail; b: heraldic livery
  const heraldic = ex.pattern === 'heraldic';
  put(5, [metal ? 1 : fab[0] > 0.25 ? 0.22 : 0.03, trimMail ? 1 : 0, heraldic ? 1 : 0, 0]);
}

/**
 * Re-dye a packed figure IN PLACE: its own palette texture is rewritten (the
 * same texture, the same shader: no reload, no recompile, no flicker). Never
 * touches the cached asset — the palette is this material's alone.
 *   keepUnnamed = false: the palette IS this body's paint (the same key): a
 *     garment it names takes its entry, every other part goes back to the file.
 *   keepUnnamed = true: an OLD body still shown while new clothes load: only
 *     the garments the new palette names (and this body has) change colour;
 *     everything else keeps what it wears now.
 */
export function repaintPacked(plug: MannequinPlugin, palette: BodyPalette | null, keepUnnamed: boolean): boolean {
  const st = plug.packedState;
  const tex = plug.palette as RawTexture | null;
  if (!st || !tex) return false;
  let changed = false;
  for (let col = 0; col < st.W; col++) {
    if (keepUnnamed) {
      const g = st.parts.find((p) => p.index === col)?.extras?.garment;
      if (col === 0 || !g || !palette?.[g]) continue;
    }
    paintColumn(st, col, columnExtras(st, col, palette));
    changed = true;
  }
  if (changed) tex.update(st.data);
  return changed;
}

/**
 * The one material of a PACKED figure: every part's paints in a small
 * NEAREST palette texture (a column per part: dye, dye2, trim, lining,
 * fabric, specular share), read per fragment by the part index in COLOR_0.a.
 * The style dials are the dev viewer's for `style`; part 0 is the body.
 * Same five vertex buffers; one draw call per figure.
 */
export function makePackedMaterial(
  scene: Scene, name: string, style: StyleKey, parts: PackedPart[], complexion?: string,
  /** The payload's re-dye (host.ts): named garments painted from it, the rest from the file. */
  palette?: BodyPalette | null,
): PartMaterial {
  const mat = new StandardMaterial(name, scene);
  const plug = new MannequinPlugin(mat, style);
  mat.diffuseColor = Color3.White();
  mat.ambientColor = Color3.White();
  mat.emissiveColor = Color3.Black();
  // The house rule: all 8 lights on native WGSL & WebGL (safe 7-light fallback if non-WGSL: gpuGate.ts).
  pinPersonLights(mat, scene);
  // the specular is the metal's; each part takes its share of it (row 5)
  mat.specularColor = new Color3(0.7, 0.72, 0.75);
  mat.specularPower = 30;
  // cloth is a shell (its inside shows at a sleeve, a hem, a cloak): the
  // whole primitive is two-sided, lit from the eye's side
  mat.backFaceCulling = false;
  mat.twoSidedLighting = true;

  const W = Math.max(1, ...parts.map((p) => p.index + 1));
  const st: PackedState = { parts, style, complexion, W, data: new Uint8Array(W * PAL_ROWS * 4) };
  for (let col = 0; col < W; col++) paintColumn(st, col, columnExtras(st, col, palette ?? null));
  const tex = new RawTexture(st.data, W, PAL_ROWS, Constants.TEXTUREFORMAT_RGBA, scene, false, false,
    Texture.NEAREST_SAMPLINGMODE, Constants.TEXTURETYPE_UNSIGNED_BYTE);
  tex.name = `${name}:palette`;
  tex.wrapU = Texture.CLAMP_ADDRESSMODE;
  tex.wrapV = Texture.CLAMP_ADDRESSMODE;
  plug.palette = tex;
  plug.packedState = st;
  plug.palInfo[0] = W;
  plug.dye.splice(0, 4, 1, 1, 1, 0);
  // style D's dials (the user's choice): AO strength, saturation; the warm edge
  plug.misc.splice(0, 4, 1.0, 1.08, 0.0, 0.0);
  plug.rim.splice(0, 4, EDGE_WARM.r, EDGE_WARM.g, EDGE_WARM.b, 0.0);
  if (style !== 'D') plug.misc.splice(0, 4, 1.0, 1.12, 0.0, 0.0);
  return { mat, plug, garment: false };
}
