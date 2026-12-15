import {
  Color3,
  DynamicTexture,
  Scene,
  StandardMaterial,
  Texture,
} from '@babylonjs/core';
import { ArchSurfacePlugin, type ArchLayer } from './archSurface';
import { addCloudShadow } from './cloudShadow';
import { addFoliageWinter, addSnow, sceneSnow } from './snowCover';
import type { SnowOpts } from './snowCover';
import { selfHealMips } from './textureHeal';
import {
  KIT_CORE_KEYS, KIT_PAINTERS, KIT_SIZE, KIT_TILE_BYTES, grabKitPainter, paintCobble, paintKitRows, type KitTexture,
} from './settlementKitPaint';

export type { KitTexture };

/**
 * THE SETTLEMENT KIT — the small set of procedural textures and the two
 * materials every building, roof, wall and tower in the settlement tier is
 * drawn with.
 *
 * Ethos, the user's: best looking for low VRAM. Eleven 512² RGBA textures with
 * full mip chains are ~15 MB; the whole client's budget is ~1 GB. They are
 * painted ONCE per session (pure CPU painters in settlementKitPaint.ts, run
 * off-thread / hydrated from IndexedDB by texPrewarm.ts) and uploaded per scene.
 *
 * WITH mips, unlike render/grounds.ts's 64² painters: those are sampled close
 * up where aliasing is not the problem; a settlement is seen from 55 to 450
 * metres and a mip-less masonry texture crawls at that distance. The known
 * cost of mips — LLM VRAM pressure measured to zero the upper levels of a
 * resident DynamicTexture and turn surfaces black — is what selfHealMips is
 * for, and every texture here is registered with it.
 *
 * Each texture is DATA rather than a picture (see archSurface.ts):
 *   R  the primary material's shade, centred near 160 (x1.6 = 1.0)
 *   G  the mask of the secondary material (1 = timber, mortar, a lap shadow)
 *   B  the secondary's shade, same centring
 * so the tint that belongs to the building (a rose daub, a sandstone, a red
 * clay) multiplies the primary only, and the oak of a frame or the lime of a
 * mortar joint keeps its own colour.
 *
 * Everything is TILEABLE: every noise is periodic on the texture, every
 * course and bay closes on the edge.
 */

// ---------------------------------------------------------------------------
// Layer indices — the instance colour's alpha carries 1 + one of these.
// ---------------------------------------------------------------------------

/** Wall layers, in the order the wall material binds them. ROUGH (random,
 *  uncoursed rubble) is the castle style's humblest masonry. */
export const WALL = { FRAME: 0, RUBBLE: 1, ASHLAR: 2, RENDER: 3, BOARD: 4, FRAME2: 5, ROUGH: 6 } as const;
export type WallStyle = (typeof WALL)[keyof typeof WALL];
/** Roof layers, in the order the roof material binds them. */
export const ROOF = { TILE: 0, THATCH: 1, SHINGLE: 2, SLATE: 3 } as const;
export type RoofStyle = (typeof ROOF)[keyof typeof ROOF];

const SIZE = KIT_SIZE;
const PAINTERS = KIT_PAINTERS;

// ---------------------------------------------------------------------------
// Upload, cache, heal
// ---------------------------------------------------------------------------

/** Painted pixels, once per session — a scene reload re-uploads, never
 *  re-paints. */
const pixels = new Map<KitTexture, Uint8ClampedArray>();
/** Time spent painting this session (reported once, by the first kit). */
let paintMs = 0;

export const hasKitPixels = (key: KitTexture): boolean => pixels.has(key);
export const hasCoreKitPixels = (): boolean => KIT_CORE_KEYS.every((k) => pixels.has(k));
export const getKitPixels = (key: KitTexture): Uint8ClampedArray | undefined => pixels.get(key);
export function hydrateKitPixels(key: KitTexture, data: Uint8ClampedArray): void {
  if (data.byteLength === KIT_TILE_BYTES && !pixels.has(key)) pixels.set(key, data);
}

/** (12-02) A kit texture's pixels painted 64 rows a step, the very pixels paint() makes (settlementKitSteps). */
function* paintSteps(key: KitTexture): Generator<void, void> {
  if (pixels.has(key)) return;
  let t = performance.now();
  const fn = grabKitPainter(key);
  if (!fn) return; // (not a paint(fn) painter after all: kitTexture paints it whole, as ever)
  const d = new Uint8ClampedArray(SIZE * SIZE * 4);
  for (let y = 0; y < SIZE; y += 64) {
    paintKitRows(fn, d, y, Math.min(SIZE, y + 64));
    paintMs += performance.now() - t;
    yield;
    t = performance.now();
  }
  pixels.set(key, d);
}

function kitTexture(scene: Scene, key: KitTexture, mirror = false): DynamicTexture {
  const name = `tex:kit:${key}`;
  const existing = scene.getTextureByName(name);
  if (existing) return existing as DynamicTexture;
  let data = pixels.get(key);
  if (!data) {
    const t0 = performance.now();
    data = PAINTERS[key]();
    pixels.set(key, data);
    paintMs += performance.now() - t0;
  }
  const tex = new DynamicTexture(
    name,
    { width: SIZE, height: SIZE },
    scene,
    true, // mips — see the header, and selfHealMips below
    Texture.TRILINEAR_SAMPLINGMODE,
  );
  const g = tex.getContext() as CanvasRenderingContext2D;
  const img = g.createImageData(SIZE, SIZE);
  img.data.set(data);
  g.putImageData(img, 0, 0);
  tex.update();
  // DynamicTexture defaults to CLAMP; every kit texture tiles.
  tex.wrapU = mirror ? Texture.MIRROR_ADDRESSMODE : Texture.WRAP_ADDRESSMODE;
  tex.wrapV = mirror ? Texture.MIRROR_ADDRESSMODE : Texture.WRAP_ADDRESSMODE;
  // Walls and roofs are mostly seen at a slant; 8x costs next to nothing and
  // is the difference between courses and grey soup on a roof at 70 m.
  tex.anisotropicFilteringLevel = 8;
  tex.hasAlpha = false;
  selfHealMips(scene, tex);
  return tex;
}

/** A painted WALL texture for an indoor wall kit (render/wallKits.ts): the
 *  same cached pixels and the same per-scene upload as the kit's own layers,
 *  so a mill's planks and the town's weatherboard cost one texture each. */
export function kitWallTexture(
  scene: Scene,
  key: 'board' | 'plank' | 'frame' | 'frame2' | 'rubble' | 'ashlar' | 'rough' | 'render' | 'log' | 'wattle' | 'turf',
): DynamicTexture {
  return kitTexture(scene, key, key === 'frame' || key === 'frame2');
}

/** A painted ROOF texture for the roof a landmark room sees from inside
 *  (render/openRoof.ts): the same cached pixels and per-scene upload as the
 *  settlement's own roofs. */
export function kitRoofTexture(scene: Scene, key: 'tile' | 'thatch' | 'shingle' | 'slate'): DynamicTexture {
  return kitTexture(scene, key);
}

/** The painted pixels of the kit's SETTS (SIZE² RGBA, row 0 at v = 1), painted
 *  once per session: the wild ground's setts tile is decoded from them
 *  (natureTiles.ts), so a street is the same stones on either ground. */
export function kitCobblePixels(): Uint8ClampedArray {
  let data = pixels.get('cobble');
  if (!data) {
    // Its own accounting: paintMs is the once-per-session "[kit] painted" log's figure, and the cobble is painted
    // outside any settlementKit(scene) call, so adding it there made a second, misleading log line.
    const t0 = performance.now();
    data = paintCobble();
    pixels.set('cobble', data);
    console.info(`[kit] painted setts pixels in ${Math.round(performance.now() - t0)} ms (once per session)`);
  }
  return data;
}

/** A painted ground texture (settlementGround.ts: turf, trodden earth,
 *  setts). Uploaded only when the ground asks for it. */
export function kitGroundTexture(scene: Scene, key: 'cobble' | 'dirt' | 'grass'): DynamicTexture {
  return kitTexture(scene, key);
}

// ---------------------------------------------------------------------------
// Materials
// ---------------------------------------------------------------------------

const TIMBER = Color3.FromHexString('#4A3524');
const TIMBER_DARK = Color3.FromHexString('#3A2A1F');
const MORTAR = Color3.FromHexString('#B9B09C');
const MORTAR_FINE = Color3.FromHexString('#B3AC9D');
const MORTAR_COARSE = Color3.FromHexString('#A9A08C');
const LAP_DARK = Color3.FromHexString('#2A241E');
const GAP_DARK = Color3.FromHexString('#1C1814');
const THATCH_DARK = Color3.FromHexString('#3B3022');

function archMat(scene: Scene, name: string, layers: ArchLayer[], worldV = false, snowOpts: SnowOpts = {}): { mat: StandardMaterial; surface: ArchSurfacePlugin } {
  const m = new StandardMaterial(name, scene);
  m.diffuseColor = Color3.White();
  m.specularColor = Color3.Black();
  // The house ambient floor rides ambientColor (see palette.flatMat): white
  // here so the lift lands as scene.ambientColor x the painted albedo, the
  // same arithmetic every flatMat surface gets.
  m.ambientColor = Color3.White();
  m.maxSimultaneousLights = 8;
  const surface = new ArchSurfacePlugin(m, layers, { worldV });
  // The sky's cloud shade on walls and roofs, on an OUTDOOR picture only (a
  // room's walls are lit by what gets in, not by the sky overhead).
  addCloudShadow(m, { outdoorOnly: true });
  // LYING SNOW (W4): the scene's one state (snowCover.ts sceneSnow). A roof
  // slope takes it, a wall never does (the normal test). The kit's meshes are
  // all out of doors (walls and roofs of the town and of the castle's bailey,
  // the keep's plinth and merlons), so it needs no outdoor gate.
  addSnow(m, sceneSnow(scene), snowOpts);
  return { mat: m, surface };
}

export interface SettlementKit {
  /** Walls, plinths, chimneys, merlons, towers — WALL layers. */
  wallMat: StandardMaterial;
  /** The wall material's surface plugin: a castle sets its `weather`. */
  wallSurface: ArchSurfacePlugin;
  /** Roof slabs, pyramids and cones — ROOF layers. */
  roofMat: StandardMaterial;
  /** Vertex-coloured detail (windows, doors, arches): no texture at all. */
  detailMat: StandardMaterial;
  /** Broadleaf crowns and bushes: the detail material, but bare under
   *  lying snow (snowCover.ts FoliageWinterPlugin). */
  foliageMat: StandardMaterial;
}

const kits = new WeakMap<Scene, SettlementKit>();

/** The kit's layers as settlementKit takes them (key, mirrored). */
const KIT_LAYERS: readonly (readonly [KitTexture, boolean])[] = [
  ['frame', true], ['rubble', false], ['ashlar', false], ['render', false], ['board', false], ['frame2', true], ['rough', false],
  ['tile', false], ['thatch', false], ['shingle', false], ['slate', false],
];

/** settlementKit a texture at a time (12-02): the first kit of a session paints its textures (~0.35 s, a band of rows
 *  a step: paintSteps), every scene's uploads them; a town's backdrop round a house (castleBackdrop) spreads that over
 *  frames. The kit is the same. */
export function* settlementKitSteps(scene: Scene): Generator<void, SettlementKit> {
  if (!kits.has(scene)) {
    for (const [key, mirror] of KIT_LAYERS) {
      if (!scene.getTextureByName(`tex:kit:${key}`)) yield* paintSteps(key);
      kitTexture(scene, key, mirror);
      yield;
    }
  }
  return settlementKit(scene);
}

export function settlementKit(scene: Scene): SettlementKit {
  const had = kits.get(scene);
  if (had) return had;
  const walls = archMat(scene, 'mat:kit:walls', [
    { texture: kitTexture(scene, 'frame', true), tileU: 2.4, tileV: 2.8, fitU: true, fitV: true, secondary: TIMBER, bump: 0.02, maskHeight: 0.95 },
    { texture: kitTexture(scene, 'rubble'), tileU: 2.0, tileV: 2.0, fitU: false, fitV: true, secondary: MORTAR, bump: 0.05, maskHeight: 0.05 },
    { texture: kitTexture(scene, 'ashlar'), tileU: 2.4, tileV: 1.8, fitU: false, fitV: true, secondary: MORTAR_FINE, bump: 0.02, maskHeight: 0.15 },
    { texture: kitTexture(scene, 'render'), tileU: 3.2, tileV: 3.2, fitU: false, fitV: false, secondary: MORTAR, bump: 0.008 },
    { texture: kitTexture(scene, 'board'), tileU: 2.0, tileV: 1.6, fitU: false, fitV: true, secondary: LAP_DARK, bump: 0.025, maskHeight: 0.0 },
    { texture: kitTexture(scene, 'frame2', true), tileU: 2.4, tileV: 2.8, fitU: true, fitV: true, secondary: TIMBER_DARK, bump: 0.02, maskHeight: 0.95 },
    { texture: kitTexture(scene, 'rough'), tileU: 2.4, tileV: 2.4, fitU: false, fitV: false, secondary: MORTAR_COARSE, bump: 0.06, maskHeight: 0.02 },
  ], true, { hold: 0.9 });
  const wallMat = walls.mat;
  const roofMat = archMat(scene, 'mat:kit:roofs', [
    { texture: kitTexture(scene, 'tile'), tileU: 1.2, tileV: 1.2, fitU: false, fitV: false, secondary: GAP_DARK, bump: 0.04, maskHeight: 0.0 },
    { texture: kitTexture(scene, 'thatch'), tileU: 2.0, tileV: 2.0, fitU: false, fitV: false, secondary: THATCH_DARK, bump: 0.05, maskHeight: 0.2 },
    { texture: kitTexture(scene, 'shingle'), tileU: 1.0, tileV: 1.0, fitU: false, fitV: false, secondary: GAP_DARK, bump: 0.03, maskHeight: 0.0 },
    { texture: kitTexture(scene, 'slate'), tileU: 1.4, tileV: 1.4, fitU: false, fitV: false, secondary: GAP_DARK, bump: 0.025, maskHeight: 0.0 },
  ], false, { hold: 1.25, bias: 0.05 }).mat;
  const detailOf = (name: string, bare: boolean) => {
    const m = new StandardMaterial(name, scene);
    m.diffuseColor = Color3.White();
    m.specularColor = Color3.Black();
    m.ambientColor = Color3.White();
    m.maxSimultaneousLights = 8;
    addCloudShadow(m, { outdoorOnly: true });
    const snow = sceneSnow(scene);
    // Broadleaf drops its green BEFORE the snow whitens what faces up.
    if (bare) addFoliageWinter(m, snow);
    // The same holds the wild landmark laid on these materials (wild/landmark.ts)
    // so a tower looks alike in the town and the wild; bushes and crowns a
    // little less (their lumps catch it on the shoulders).
    addSnow(m, snow, bare ? { hold: 0.7, drift: 3, bias: 0.05 } : { hold: 0.8 });
    return m;
  };
  const detailMat = detailOf('mat:kit:detail', false);
  const foliageMat = detailOf('mat:kit:foliage', true);
  if (paintMs > 0) {
    console.info(`[kit] painted ${pixels.size} settlement textures in ${Math.round(paintMs)} ms (once per session)`);
    paintMs = 0;
  }
  const kit = { wallMat, wallSurface: walls.surface, roofMat, detailMat, foliageMat };
  kits.set(scene, kit);
  scene.onDisposeObservable.addOnce(() => kits.delete(scene));
  return kit;
}

// ---------------------------------------------------------------------------
// Tints — what the primary of each layer is coloured by, per instance.
// Albedo-like, tuned under the house grade (ACES, exposure 1.45).
// ---------------------------------------------------------------------------

type RGB = readonly [number, number, number];

export const WALL_TINTS: Record<WallStyle, readonly RGB[]> = {
  [WALL.FRAME]: [
    [0.9, 0.85, 0.72], // warm daub
    [0.93, 0.9, 0.82], // pale lime
    [0.95, 0.93, 0.87], // whitewash
    [0.86, 0.75, 0.53], // ochre wash
    [0.84, 0.7, 0.6], // rose wash
    [0.87, 0.8, 0.65], // buff
  ],
  [WALL.RUBBLE]: [
    [0.7, 0.66, 0.58],
    [0.64, 0.62, 0.58],
    [0.74, 0.67, 0.55], // sandstone
    [0.58, 0.56, 0.53],
  ],
  [WALL.ASHLAR]: [
    [0.8, 0.76, 0.66], // limestone
    [0.77, 0.69, 0.55], // sandstone
    [0.68, 0.67, 0.63], // granite
  ],
  // Held under ~0.9: a limewash at 0.96 goes flat white under the ACES grade
  // and loses the render's texture entirely.
  [WALL.RENDER]: [
    [0.89, 0.86, 0.79],
    [0.9, 0.89, 0.84],
    [0.86, 0.76, 0.57],
    [0.84, 0.72, 0.62],
    [0.8, 0.8, 0.76],
  ],
  [WALL.ROUGH]: [
    [0.66, 0.62, 0.55],
    [0.6, 0.58, 0.54],
    [0.7, 0.63, 0.52],
    [0.55, 0.53, 0.5],
  ],
  [WALL.FRAME2]: [
    [0.9, 0.85, 0.72],
    [0.93, 0.9, 0.82],
    [0.87, 0.78, 0.6],
    [0.82, 0.74, 0.66],
  ],
  [WALL.BOARD]: [
    [0.62, 0.5, 0.36],
    [0.52, 0.42, 0.31],
    [0.4, 0.33, 0.27], // tarred
    [0.66, 0.6, 0.5], // silvered
  ],
};

export const ROOF_TINTS: Record<RoofStyle, readonly RGB[]> = {
  [ROOF.TILE]: [
    [0.64, 0.31, 0.21],
    [0.71, 0.39, 0.25],
    [0.56, 0.28, 0.2],
    [0.68, 0.44, 0.3],
    [0.52, 0.31, 0.23],
  ],
  [ROOF.THATCH]: [
    [0.66, 0.56, 0.38],
    [0.58, 0.5, 0.35],
    [0.52, 0.47, 0.37], // weathered
    [0.72, 0.61, 0.41], // newer straw
  ],
  [ROOF.SHINGLE]: [
    [0.48, 0.4, 0.31],
    [0.56, 0.51, 0.44], // silvered
    [0.4, 0.32, 0.24],
  ],
  // Neutral on purpose: the sky fill is blue, and a slate tinted blue on top
  // of it came out cornflower.
  [ROOF.SLATE]: [
    [0.37, 0.365, 0.36],
    [0.32, 0.315, 0.31],
    [0.42, 0.41, 0.4],
    [0.45, 0.45, 0.45], // lead
  ],
};
