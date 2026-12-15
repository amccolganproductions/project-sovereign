import { Color3, StandardMaterial } from '@babylonjs/core';
import type { Scene } from '@babylonjs/core';
import type { WallKitName } from '../net/BackendAPI';
import { ArchSurfacePlugin, archAlpha, type ArchLayer } from './archSurface';
import { addCloudShadow } from './cloudShadow';
import { kitWallTexture } from './settlementKit';

/**
 * INDOOR WALL KITS (the mill slice; plan 2.2) — a landmark room built OF
 * something: planks, a timber frame, a stone course with timber over it.
 * The room's style says which (`Room.blob.style.kit`, render/interiorStyles
 * resolveRoomStyle); a room with no kit keeps its legacy finish exactly, so
 * castles, towns and every other landmark are untouched.
 *
 * Nothing new is drawn with: the wall is the interior's own thin-instanced
 * wall box (InteriorTier's wallSource, one bucket per finish per storey, posed
 * by the cutaway), its finish keyed `kit:<name>`; the surface is the
 * settlement kit's painted 512 px textures (planks, frame, close studding,
 * rubble, ashlar: height in the shade, a secondary mask in G) read through the
 * same ArchSurfacePlugin the town's walls wear — the analytic UVs that need no
 * new vertex buffer (WebGPU's 8 are spent) and the layer carried in the
 * instance colour's alpha. Its OWN material, though, not the town's wall
 * material: that one takes the sky's cloud shade and lying snow (a wall's top
 * in winter), neither of which belongs indoors; this one is lit like a room
 * (the room-darkness plugin attaches itself to it at birth, as to every room
 * surface) and nothing else.
 *
 * The MESH part of a kit (its posts, the rail the boards are nailed to, the
 * stone course's timber sill) rides InteriorTier's wall-post bucket, posed
 * with the wall it belongs to: `kitDress` says what each kit stands there.
 *
 * P1 (logs/poi-p1/CONTRACT.md section 1; the Argon P1 review F1-F3) adds the
 * other landmarks' kits: `log`, `wattle`, `drystone`, `turf`, `cob`. Three new
 * painted tiles (log, wattle, turf: settlementKit) and two the town already
 * paints (`rough` fieldstone for drystone, `render` for cob). They do not fit
 * one material — ArchSurfacePlugin binds at most 8 layers and samples every
 * one in every fragment, against WebGPU's 16 samplers a stage shared with the
 * room darkness and the shadows — so the kits are TWO cached materials: the
 * TIMBER group (the mill's five layers exactly as they were, then log and
 * wattle: 7) and the EARTH group (rough, turf, render: 3). A kit's courses
 * all live in its own group, so one wall bucket is one material.
 */

/** Which kit material a kit's courses live in. */
export type KitGroup = 'timber' | 'earth';

/** Layer indices in the TIMBER kit material (the instance alpha is archAlpha(layer)).
 *  The first five are the mill slice's, in its order. */
export const KIT_LAYER = { PLANK: 0, FRAME: 1, FRAME2: 2, RUBBLE: 3, ASHLAR: 4, LOG: 5, WATTLE: 6 } as const;
/** Layer indices in the EARTH kit material. */
export const EARTH_LAYER = { ROUGH: 0, TURF: 1, RENDER: 2 } as const;

const ALL_KITS: ReadonlySet<string> = new Set<WallKitName>([
  'plank', 'timber_frame', 'stone_timber', 'log', 'wattle', 'drystone', 'turf', 'cob',
]);

/** Is this a kit the client draws? (A name from a newer server is not.) */
export function isWallKit(name: unknown): name is WallKitName {
  return typeof name === 'string' && ALL_KITS.has(name);
}

/** The material group a kit's courses are painted from. */
export function kitGroup(kit: WallKitName): KitGroup {
  return kit === 'drystone' || kit === 'turf' || kit === 'cob' ? 'earth' : 'timber';
}

const KIT_PREFIX = 'kit:';

/** The wall-bucket key of a kit (InteriorTier's segment `style`). */
export function kitStyleKey(kit: WallKitName): string {
  return `${KIT_PREFIX}${kit}`;
}

/** The kit a wall bucket key names, or null for a legacy finish. */
export function kitOfStyleKey(style: string): WallKitName | null {
  if (!style.startsWith(KIT_PREFIX)) return null;
  const k = style.slice(KIT_PREFIX.length);
  return ALL_KITS.has(k) ? (k as WallKitName) : null;
}

const TIMBER = Color3.FromHexString('#4A3524');
const TIMBER_DARK = Color3.FromHexString('#3A2A1F');
const GAP_DARK = Color3.FromHexString('#1E1914');
const MORTAR = Color3.FromHexString('#B3AA96');
const MORTAR_FINE = Color3.FromHexString('#B3AC9D');
/** The clay and moss stuffed between a log wall's logs. */
const CHINKING = Color3.FromHexString('#8A7A60');
/** The withies of a hurdle where the daub has fallen off them. */
const WITHY = Color3.FromHexString('#6E5638');
/** A drystone wall's joints: no mortar, only shadow and grit. */
const DRY_JOINT = Color3.FromHexString('#3C362E');
/** The dry grass and root mat at a turf wall's joints. */
const TURF_GRASS = Color3.FromHexString('#7C7448');

/** The kit material for this scene and group (one each, whatever kits the
 *  building uses). */
export function wallKitMaterial(scene: Scene, group: KitGroup = 'timber'): StandardMaterial {
  const name = `mat:wallkit:${group}`;
  const had = scene.getMaterialByName(name) as StandardMaterial | null;
  if (had) return had;
  const m = new StandardMaterial(name, scene);
  m.diffuseColor = Color3.White();
  // A whisper of sheen on worn timber and dressed stone as a lantern passes.
  m.specularColor = new Color3(0.05, 0.045, 0.04);
  m.specularPower = 10;
  // As the legacy walls (InteriorTier): the clock's ambient times the
  // surface's own colour, never an emissive floor no hour gets under.
  m.ambientColor = Color3.White();
  m.maxSimultaneousLights = 8;
  // `worldCourses`: the unfitted layers course on the world's height, so a
  // log runs level over a door and under a window (archSurface; P1 F3).
  new ArchSurfacePlugin(m, kitLayers(scene, group), { worldV: true, worldCourses: true, indoorKit: true });
  return m;
}

/** A kit group's painted layers, in KIT_LAYER / EARTH_LAYER order. */
function kitLayers(scene: Scene, group: KitGroup): ArchLayer[] {
  if (group === 'earth') {
    return [
      { texture: kitWallTexture(scene, 'rough'), tileU: 1.5, tileV: 1.5, fitU: false, fitV: false, secondary: DRY_JOINT, bump: 0.065, maskHeight: 0.0 },
      { texture: kitWallTexture(scene, 'turf'), tileU: 1.6, tileV: 0.8, fitU: false, fitV: false, secondary: TURF_GRASS, bump: 0.05, maskHeight: 0.35 },
      { texture: kitWallTexture(scene, 'render'), tileU: 3.2, tileV: 3.2, fitU: false, fitV: false, secondary: MORTAR, bump: 0.025 },
    ];
  }
  return [
    { texture: kitWallTexture(scene, 'plank'), tileU: 1.5, tileV: 2.4, fitU: false, fitV: false, secondary: GAP_DARK, bump: 0.02, maskHeight: 0.0 },
    { texture: kitWallTexture(scene, 'frame'), tileU: 2.4, tileV: 2.8, fitU: true, fitV: true, secondary: TIMBER, bump: 0.02, maskHeight: 0.95 },
    { texture: kitWallTexture(scene, 'frame2'), tileU: 2.4, tileV: 2.8, fitU: true, fitV: true, secondary: TIMBER_DARK, bump: 0.02, maskHeight: 0.95 },
    { texture: kitWallTexture(scene, 'rubble'), tileU: 2.0, tileV: 2.0, fitU: false, fitV: false, secondary: MORTAR, bump: 0.05, maskHeight: 0.05 },
    { texture: kitWallTexture(scene, 'ashlar'), tileU: 2.4, tileV: 1.8, fitU: false, fitV: false, secondary: MORTAR_FINE, bump: 0.02, maskHeight: 0.15 },
    { texture: kitWallTexture(scene, 'log'), tileU: 2.4, tileV: 1.0, fitU: false, fitV: false, secondary: CHINKING, bump: 0.06, maskHeight: 0.1 },
    { texture: kitWallTexture(scene, 'wattle'), tileU: 1.8, tileV: 1.8, fitU: false, fitV: false, secondary: WITHY, bump: 0.03, maskHeight: 0.15 },
  ];
}

/**
 * THE SAME KIT SEEN FROM OUTSIDE (Argon P1 diff F8.2): a stamped landmark's
 * exterior shell (world/wild/landmark.ts) painted of the kit its rooms are
 * built of, so crossing the threshold no longer turns boards into wattle.
 * The same painted layers in the same order (a course's layer index means
 * the same here as indoors), but an OUTDOOR material, as the settlement
 * kit's walls are: the sky's cloud shade, its own weathering (`surface`),
 * and named `mat:kit:` so the room darkness leaves it alone. The caller adds
 * the scene's lying snow, as it does to the settlement kit's walls. Cached
 * per scene and group.
 */
export function wallKitOutdoorMaterial(scene: Scene, group: KitGroup): { mat: StandardMaterial; surface: ArchSurfacePlugin } {
  const name = `mat:kit:lmwalls:${group}`;
  const had = scene.getMaterialByName(name) as StandardMaterial | null;
  const plugin = had?.pluginManager?.getPlugin('ArchSurface') as ArchSurfacePlugin | null | undefined;
  if (had && plugin) return { mat: had, surface: plugin };
  const m = new StandardMaterial(name, scene);
  m.diffuseColor = Color3.White();
  m.specularColor = Color3.Black();
  m.ambientColor = Color3.White();
  m.maxSimultaneousLights = 8;
  const surface = new ArchSurfacePlugin(m, kitLayers(scene, group), { worldV: true, worldCourses: true });
  addCloudShadow(m, { outdoorOnly: true });
  return { mat: m, surface };
}

type RGB = readonly [number, number, number];

/** A course of a kit wall: from y0 to y1 (metres over the wall's foot) in one layer and tint. */
export interface KitCourse {
  y0: number;
  y1: number;
  layer: number;
  tint: RGB;
}

/** Deterministic 0..1 from a room id (a kit's timber and stone vary per mill, not per frame). */
export function kitSeed(id: string): number {
  let h = 2166136261;
  for (let i = 0; i < id.length; i++) h = Math.imul(h ^ id.charCodeAt(i), 16777619);
  return ((h >>> 0) % 10007) / 10007;
}

const PLANK_TINTS: RGB[] = [
  [0.66, 0.52, 0.37], // new elm
  [0.58, 0.46, 0.34], // oak
  [0.62, 0.55, 0.45], // silvered with flour and age
];
const DAUB_TINTS: RGB[] = [
  [0.88, 0.83, 0.71],
  [0.86, 0.79, 0.64],
  [0.9, 0.87, 0.79],
];
const STONE_TINTS: RGB[] = [
  [0.68, 0.64, 0.57],
  [0.62, 0.6, 0.56],
  [0.72, 0.66, 0.55],
];
const LOG_TINTS: RGB[] = [
  [0.62, 0.49, 0.36], // pine, weathered warm
  [0.55, 0.45, 0.35], // spruce gone grey-brown
  [0.66, 0.53, 0.38], // fresh-peeled
];
/** Wattle's daub: raw clay, a limewash gone grey, a dung-and-clay brown. */
const WATTLE_DAUB_TINTS: RGB[] = [
  [0.74, 0.64, 0.5],
  [0.8, 0.76, 0.66],
  [0.66, 0.56, 0.43],
];
const DRYSTONE_TINTS: RGB[] = [
  [0.62, 0.6, 0.55],
  [0.58, 0.55, 0.5],
  [0.66, 0.61, 0.52],
];
const TURF_TINTS: RGB[] = [
  [0.47, 0.38, 0.28],
  [0.42, 0.35, 0.27],
  [0.5, 0.41, 0.3],
];
/** Cob: the earth it was dug from, under a thin wash. */
const COB_TINTS: RGB[] = [
  [0.82, 0.68, 0.5],
  [0.86, 0.76, 0.6],
  [0.76, 0.6, 0.44],
];

/** Height of a stone_timber wall's stone course (its timber sill sits on it). */
export const STONE_COURSE_H = 1.15;
/** A turf wall's drystone footing (the turves are laid on stone, off the wet). */
export const TURF_FOOTING_H = 0.55;
/** A cob wall's stone plinth. */
export const COB_PLINTH_H = 0.4;

/** The courses of a kit wall `h` high, the room's seed choosing the tints.
 *  Every layer index is in the kit's own group (kitGroup). */
export function kitCourses(kit: WallKitName, h: number, seed: number): KitCourse[] {
  const pick = (list: RGB[]): RGB => list[Math.floor(seed * list.length) % list.length];
  if (kit === 'plank') return [{ y0: 0, y1: h, layer: KIT_LAYER.PLANK, tint: pick(PLANK_TINTS) }];
  if (kit === 'log') return [{ y0: 0, y1: h, layer: KIT_LAYER.LOG, tint: pick(LOG_TINTS) }];
  if (kit === 'wattle') return [{ y0: 0, y1: h, layer: KIT_LAYER.WATTLE, tint: pick(WATTLE_DAUB_TINTS) }];
  if (kit === 'drystone') return [{ y0: 0, y1: h, layer: EARTH_LAYER.ROUGH, tint: pick(DRYSTONE_TINTS) }];
  if (kit === 'turf' || kit === 'cob') {
    const footH = Math.min(kit === 'turf' ? TURF_FOOTING_H : COB_PLINTH_H, h);
    const out: KitCourse[] = [{ y0: 0, y1: footH, layer: EARTH_LAYER.ROUGH, tint: pick(DRYSTONE_TINTS) }];
    if (h > footH + 0.05) {
      out.push(kit === 'turf'
        ? { y0: footH, y1: h, layer: EARTH_LAYER.TURF, tint: pick(TURF_TINTS) }
        : { y0: footH, y1: h, layer: EARTH_LAYER.RENDER, tint: pick(COB_TINTS) });
    }
    return out;
  }
  if (kit === 'timber_frame') {
    return [{ y0: 0, y1: h, layer: seed < 0.5 ? KIT_LAYER.FRAME : KIT_LAYER.FRAME2, tint: pick(DAUB_TINTS) }];
  }
  // stone_timber: rubble to the sill, the frame over it (ashlar for one mill in three)
  const stone = Math.min(STONE_COURSE_H, h);
  const out: KitCourse[] = [{ y0: 0, y1: stone, layer: seed > 0.66 ? KIT_LAYER.ASHLAR : KIT_LAYER.RUBBLE, tint: pick(STONE_TINTS) }];
  if (h > stone + 0.05) out.push({ y0: stone, y1: h, layer: KIT_LAYER.FRAME2, tint: pick(DAUB_TINTS) });
  return out;
}

/** The instance colour of one course (tint x tone; the layer in the alpha). */
export function kitCourseColour(c: KitCourse, tone: number): [number, number, number, number] {
  return [c.tint[0] * tone, c.tint[1] * tone, c.tint[2] * tone, archAlpha(c.layer)];
}

/**
 * What a kit stands proud of its face (InteriorTier's wall-post bucket):
 * `posts` every `spacing` metres, `rails` (heights over the wall's foot) run
 * the length of the wall, `plate` under the wall head. A plank wall's frame is
 * inside the boards (posts, two nailing rails, the plate); a timber frame's
 * members are its face, so only the posts at the bays and the plate stand
 * proud; a stone course carries a timber sill.
 */
export interface KitDress {
  /** Metres between posts; 0 = no posts at all. */
  spacing: number;
  rails: number[];
  plate: boolean;
  /** Log ends standing proud at the room's sharp corners (a log cabin's
   *  notched corners), alternating course by course. */
  logEnds?: boolean;
}

/**
 * P1: a wall with no frame to show stands NO posts — a drystone, turf or cob
 * wall is solid, and a log wall's logs are its own frame (its corners show
 * the crossed log ends instead). Wattle is woven between stakes, so it keeps
 * posts at the stake bays. A wall plate under the roof on all of them but
 * the log wall, whose top log is its plate.
 */
export function kitDress(kit: WallKitName): KitDress {
  if (kit === 'plank') return { spacing: 1.6, rails: [0.45, 1.85], plate: true };
  if (kit === 'timber_frame') return { spacing: 2.4, rails: [], plate: true };
  if (kit === 'stone_timber') return { spacing: 2.0, rails: [STONE_COURSE_H + 0.06], plate: true };
  if (kit === 'wattle') return { spacing: 1.8, rails: [], plate: true };
  if (kit === 'log') return { spacing: 0, rails: [], plate: false, logEnds: true };
  return { spacing: 0, rails: [], plate: true };
}

/** A log wall's course height (the log texture's 1.0 m tile holds four). */
export const LOG_COURSE_H = 0.25;
