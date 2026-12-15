/**
 * THE WILD LAYOUT — what the server's `wild_layout` payload says about a
 * place, typed exactly as THE SPIKE CONTRACT (open-country-look plan) writes
 * it. The renderer draws nature from it; the game keeps its own props.
 *
 * Frame: the interior tier's own — x east, z south (map north is -z),
 * metres. y = 0 is the host's pad (the landmark's ground floor or the
 * point's centre); a cliff's sea lies 40-90 m below, a hilltop 30 m above.
 */

export type XZ = [number, number];

export type WildRoadClass = 'kings' | 'local' | 'track';

export interface WildRoad {
  cls: WildRoadClass;
  /** Full width of the carriageway, metres. */
  w: number;
  pts: XZ[];
  /** A street of built ground (PLAN_WILD W1): it stops where it is drawn (no run past the map, no dead end's fade) and wanders half as much. */
  urban?: boolean;
}

export interface WildPath {
  w: number;
  pts: XZ[];
  /** As a road's (a ward's path to a door). */
  urban?: boolean;
  /** What it leads to (the door, the fold, the landing...). */
  to?: string | null;
}

export type WildWaterKind = 'sea' | 'river' | 'lake' | 'fen';

export interface WildWater {
  kind: WildWaterKind;
  /** The water surface's y. */
  level: number;
  /** Area water (sea, lake, fen): its outline, or null for "everywhere below level". */
  poly: XZ[] | null;
  /** Line water (river): its centre line. */
  line: XZ[] | null;
  /** Line water: its width, metres. */
  width: number | null;
  /** Line water: the way it runs (unit-ish), or null to run along the line. */
  flow: XZ | null;
  /** A river's fords: where a road crosses it (the water riffles there). */
  fords?: XZ[];
  /** (PLAN_CT2 X1) A river's BRIDGES: where a road crosses water too wide to ford (db/crossings), bank to bank
   *  along the road, `a` and `b` a little on to either bank, `w` the road's width; drawn and walked by
   *  wild/wildBridges.ts (no ford is served there). Absent in a world forged before the crossing rule. */
  bridges?: { kind: 'timber' | 'stone'; a: XZ; b: XZ; w: number }[];
  /** (PLAN_CT2 R1) Line water: its surface at each vertex of `line` (a castle's river falls along its course);
   *  absent: `level` everywhere, as every wild host's river. */
  levels?: number[];
  /** (E2b) Line water: where a flowing moat's cut opens into it (its mouth's middle, `r` its reach): the bank on that
   *  side is the cut's, dug under the water, so the surface there is held by the far bank alone. */
  mouths?: { x: number; z: number; r: number }[];
  /** (ct2-braid-islands) A braided river's gravel bars: each an outline of ground standing just over the water in
   *  the one wide channel (the server raises the ground itself; this lets the shingle and the stands read them). */
  islands?: XZ[][];
  /** (estates-scene2) An estate's own works: a fishpond, its cut, a mill race - never carried past the map's edge. */
  local?: 'cut' | 'race';
}

export type WildSpecies = 'oak' | 'lime' | 'birch' | 'pine' | 'spruce' | 'fir' | 'bush' | 'dead';

export interface WildStand {
  species: WildSpecies;
  x: number;
  z: number;
  /** Radius of the stand, metres. */
  r: number;
  /** 0..1, how close the trees stand (1 = a closed canopy). */
  density: number;
}

/**
 * What a rock IS (db/wild_map; absent on older payloads = 'outcrop'):
 *   talus    fallen blocks, a scatter of lesser stones
 *   outcrop  a boulder or block with stones about it (today's look)
 *   tor      bedded slabs stacked, the hills' crown
 *   stack    a SEA STACK standing in the sea: r 4-10 m, h 10-28 m above the sea
 *   shelf    a low bedded platform, r 5-14, h 0.5-1.5 (a river's gravel bar
 *            when it lies in a river: h 0.3-0.8)
 *   crag     a tall broken face
 *   spoil    a mine's waste heap (S2): a low flat-topped cone of broken
 *            grey-brown rock, r its foot, h its top
 */
export type WildRockKind = 'talus' | 'outcrop' | 'tor' | 'stack' | 'shelf' | 'crag' | 'spoil';

export interface WildRock {
  x: number;
  z: number;
  /** Footprint radius, metres. */
  r: number;
  /** Height above the ground (a stack: above the SEA), metres. */
  h: number;
  kind?: WildRockKind;
}

/** A biome's landform variant (db/wild_map `layout.form`). */
export type WildForm =
  | 'headland' | 'bay' | 'shingle_spit' | 'salt_marsh'
  | 'dunes' | 'strand_bluff' | 'stream_mouth'
  | 'meander' | 'gorge' | 'braided'
  | 'fen' | 'carr' | 'mere';

/**
 * `jetty`, `slip`, `raft` and `cave_mouth` (S1b, the water landmarks) are not
 * buildings: a timber jetty or a beach slipway (`deck_y` over the water,
 * `pile_step` between its pile pairs), a cable-ferry raft moored at a jetty's
 * end, and a sea cave's opening in the cliff foot (`w` wide, `h` high,
 * `depth` deep). The frame is the blocks' own (below): `d` runs along EZ and
 * the outer, waterward end is −EZ (door_dir).
 */
/**
 * S2, the high ground: `headframe` (a mine shaft's timber headframe over the
 * shaft collar: `h` to the sheave, `w` its square footprint) and `adit` (a
 * timber-framed mine entrance into the hillside, its fields as a
 * `cave_mouth`'s: `w`, `h`, `depth`).
 */
/**
 * S3b, the lowland built landmarks and the branch kinds (db/wild_map's S3b
 * contract): `clamp` (a charcoal burner's clamp: `r` its foot, `h` its dome,
 * `smoking` the live one; the spent one is a 0.3 m ring), `palisade` (a
 * closed `ring` of points with one `gate` gap, `h` high, `material` timber
 * stakes / a fence, or stone: a cloister's low wall), `sails` (a windmill's
 * four sails, `r` hub to tip, the hub `hub_h` over the pad, facing −EZ into
 * the wind) and `wheel` (a waterwheel, `r` its radius, `w` its width along
 * the axle EX, turning in the EZ-up plane beside the mill's wall).
 */
export type WildMassShape = 'box' | 'tower' | 'lean_to' | 'jetty' | 'slip' | 'raft' | 'cave_mouth' | 'headframe' | 'adit' | 'clamp' | 'palisade' | 'sails' | 'wheel';
export type WildRoof = 'thatch' | 'slate' | 'turf' | 'none' | 'gallery';

/**
 * One block of a landmark's exterior, as the server sends it
 * (db/landmark_plans.exterior_of, turned into the local frame by
 * db/wild_map): (x, z) is the block's centre in the LOCAL frame; `w` runs
 * across the front (the plan's x) and `d` deep (the plan's y), the plan
 * turned by `yaw` DEGREES exactly as the rooms are turned:
 * local = (px·cos − py·sin, px·sin + py·cos). So the w axis is
 * (cos, sin) and the d axis (−sin, cos) in (x east, z south). `h` is the
 * eaves (a tower's shaft to its deck), above the pad.
 */
export interface WildMass {
  shape: WildMassShape;
  x: number;
  z: number;
  w: number;
  d: number;
  h: number;
  roof: WildRoof;
  /** Degrees (the landmark's own). */
  yaw?: number;
  /** A box's ridge: along `w` or along `d` (default: the longer). */
  ridge?: 'w' | 'd';
  // a tower
  r_base?: number;
  r_top?: number;
  deck_y?: number;
  deck_r?: number;
  parapet?: number;
  lantern_r?: number;
  lantern_h?: number;
  cap_h?: number;
  h_total?: number;
  // a lean-to: `h` is its high eave (against the wall), `h_low` its low one,
  // `low_dir` the local unit direction its roof falls toward
  h_low?: number;
  low_dir?: XZ;
  // the water works (S1b): a jetty's / slip's / raft's deck height over the
  // water (a slip lies on the beach: 0), the spacing of a jetty's pile pairs
  pile_step?: number;
  // a box on stilts: its floor and walls at the pad (where its rooms are), the ground under and round it
  // sunk by `stilts_h` (the server's), the stilts running down to it
  stilts_h?: number;
  // a cave mouth: how far the dark recess runs into the cliff
  depth?: number;
  /** A box's upper storey of another stuff (an alpine cabin: stone below, timber above). */
  material_upper?: 'timber' | 'stone' | 'rubble';
  /** A box's roof pitch, degrees (S2: an alpine cabin's steep roof). */
  roof_pitch?: number;
  // S3b
  /** A block's own stuff (a timber watch tower by a stone lodge; a windmill's stone or timber tower). */
  material?: 'timber' | 'stone' | 'rubble';
  /** A clamp's / a sail's / a wheel's radius, metres. */
  r?: number;
  /** A clamp: the live one smokes. */
  smoking?: boolean;
  /** A palisade: its closed perimeter (ring[0] == ring[last]) and its gate's centre on it. */
  ring?: XZ[];
  gate?: XZ | null;
  /** Sails: the hub's height over the pad. */
  hub_h?: number;
  /** (estates-scene2) A block on its own ground, away from the landmark's pad (an estate's dovecote by its mill). */
  pad_y?: number;
}

export interface WildPen {
  poly: XZ[];
  gate: XZ | null;
}

export interface WildLandmark {
  kind: string;
  /** DEGREES: the compass bearing the front door faces (door_dir = (sin, −cos)). */
  yaw: number;
  /** The outer door (on a tower's drum). */
  door: XZ;
  door_dir?: XZ;
  footprint: XZ[];
  pad_y: number;
  massing: WildMass[];
  material: 'timber' | 'stone' | 'rubble';
  /** A STAMPED v2 landmark's wall kit (render/wallKits; the rooms' own
   *  `style.kit`), and its upper storey's where that differs (an alpine
   *  cabin's log loft over drystone): the exterior's walls are painted of it,
   *  so the threshold does not turn boards into wattle. Absent, or a name the
   *  client does not know: `material` as ever. */
  kit?: string;
  kit_upper?: string;
  /** Outdoor pens (the shepherd's fold). The server ALSO stands the game's Hurdle Pen props on them, so the
   *  renderer draws only their trodden ground, never the hurdles, when this is present. */
  pens?: WildPen[];
  centre?: XZ;
  door_wall?: unknown;
  entrance_room?: unknown;
}

export type WildSilhouetteKind = 'castle' | 'village' | 'town' | 'mountains';

export interface WildSilhouette {
  kind: WildSilhouetteKind;
  /** Compass bearing from the place: 0 north (-z), 90 east (+x). */
  bearing_deg: number;
  dist_m: number;
  id?: string;
}

/** How the land beyond the map runs (db/wild_map): the far ring meets the map at
 *  y = y0 + (h_raster − raster_elev)·v_scale; `grad` is the regional fall (m/m, x and z). */
export interface WildFar {
  y0: number;
  grad: [number, number];
  raster_elev: number | null;
  v_scale: number;
  h_scale: number;
}

export interface WildCover {
  grass: number;
  bracken: number;
  heather: number;
  marram: number;
  reed: number;
}

/**
 * An open-air set-piece place's site (db/wild_map `layout.site`): the pad and
 * the clear radius, and per kind the ground the heightmap was sculpted to
 * (THE S3 CONTRACT; all optional, absent on older payloads). Frame: the
 * layout's (x east, z south); yaw in degrees clockwise from map north.
 */
/** A quarry's stepped face (S2), cut into the heightmap: `bearing` degrees from the site toward the face. */
export interface WildQuarryFace {
  bearing: number;
  w: number;
  tiers: number;
  tier_h: number;
  tier_d: number;
}

/** A cave in the rock face behind a site (S2, the Cave Entrance); yaw in degrees, as a `cave_mouth`'s. */
export interface WildSiteCave {
  x: number;
  z: number;
  yaw: number;
  w: number;
  h: number;
  depth: number;
}

/** The crag top of a Griffon's Peak (S2): `h` its summit over the pad, `eyrie_r` the radius of the eyrie's crown. */
export interface WildPeak {
  x: number;
  z: number;
  h: number;
  eyrie_r: number;
}

export interface WildSite {
  kind: string;
  pad_r: number;
  clear_r: number;
  at?: XZ;
  /** Burial Mound: the oval barrow, `len` along EZ = (-sin yaw, cos yaw), `w` across EX = (cos yaw, sin yaw). */
  barrow?: { x: number; z: number; len: number; w: number; h: number; yaw: number };
  /** Watchtower Ruin: the turf knoll the stump stands on. */
  knoll?: { x: number; z: number; r: number; h: number };
  /** Overgrown Ruins: one or two 4-corner rings of wall lines. */
  footprint?: XZ[][];
  /** Ancient Battlefield: the burial mounds of the dead. */
  mounds?: { x: number; z: number; r: number; h: number }[];
  /** Logging Camp: the felled trees' stumps. */
  stumps?: { x: number; z: number; r: number }[];
  face?: WildQuarryFace | null;
  cave?: WildSiteCave | null;
  peak?: WildPeak | null;
}

export type WildWorkState = { build_stage?: number; abandoned?: boolean; condition?: number; key?: string };

export interface WildLayout {
  version: 1;
  biome: string;
  kind: string;
  center: XZ;
  /** Walkable radius: the wild room is the 2*heart square round `center`. */
  heart: number;
  /** y of the sea or lake surface when the place has one. */
  sea_level: number | null;
  roads: WildRoad[];
  paths: WildPath[];
  water: WildWater[];
  /** The cliff-top edge line, when the place stands over a cliff. */
  cliff: XZ[] | null;
  stands: WildStand[];
  rocks: WildRock[];
  landmark: WildLandmark | null;
  silhouettes: WildSilhouette[];
  cover: WildCover;
  /** Server extras (db/wild_map), all optional to the renderer. */
  water_bearing?: number | null;
  arrivals?: { cls: string; bearing_deg: number; at: XZ }[];
  far?: WildFar;
  /**
   * An open-air set-piece place (a wreck, a barrow, a stone circle...) centred
   * at `center`: `pad_r` is the flattened pad, `clear_r` the radius the
   * procedural understory keeps out of. Null/absent on old payloads.
   */
  site?: WildSite | null;
  /** The landform variant (absent/null on older payloads: the biome's one look). */
  form?: WildForm | string | null;
  /** How a lake's margin is dressed: a reed bed or a stony beach (null: as before). */
  lake_shore?: 'reed' | 'stony' | null;
  /** A ferry's rope across the river, bank to bank through the raft (S1b; absent on older payloads). */
  ferry_rope?: [XZ, XZ] | null;
  /** Metres above the place's y = 0 where snow lies all year (the high biomes, S2), or null/absent. */
  snow_line?: number | null;
  /** Serve-time construction stage or work decay overlay (never cached in wild_map). */
  work_state?: WildWorkState;
}

/** How HIGH a place's ground is to the renderer: 1 a mountain or a pass, 0.45 the foothills, 0 the lowland. */
export function highOf(L: WildLayout): number {
  const s = `${L.biome}`.toLowerCase();
  if (/mountain|highland|pass|peak/.test(s)) return 1;
  if (/foothill/.test(s)) return 0.45;
  return 0;
}

/**
 * The y the ground's ALTITUDE is measured against: the snow line where the
 * place has one, else (the foothills) a line well above the hills' tops, so
 * their crowns go a little alpine and nothing whitens.
 */
export function altLineOf(L: WildLayout): number | null {
  const sl = L.snow_line;
  if (typeof sl === 'number' && Number.isFinite(sl)) return sl;
  return highOf(L) > 0 ? 42 : null;
}

// ---------------------------------------------------------------------------
// Small geometry helpers shared by the wild modules
// ---------------------------------------------------------------------------

/** Distance from (px, pz) to segment a-b, and the parameter along it. */
export function segDist(px: number, pz: number, ax: number, az: number, bx: number, bz: number): { d: number; t: number } {
  const dx = bx - ax;
  const dz = bz - az;
  const l2 = dx * dx + dz * dz;
  let t = l2 > 1e-9 ? ((px - ax) * dx + (pz - az) * dz) / l2 : 0;
  t = t < 0 ? 0 : t > 1 ? 1 : t;
  return { d: Math.hypot(px - (ax + dx * t), pz - (az + dz * t)), t };
}

/** Distance from a point to a polyline. */
/** (PLAN_CT2 R1) Water's surface at (x, z): a falling river's (`levels`) at its nearest vertex, else `level`. */
export function waterLevelAt(w: WildWater, x: number, z: number): number {
  const lv = w.levels;
  if (!w.line || !lv || lv.length !== w.line.length) return w.level;
  let best = Infinity;
  let out = w.level;
  for (let i = 0; i < lv.length; i++) {
    const d = (w.line[i][0] - x) ** 2 + (w.line[i][1] - z) ** 2;
    if (d < best) [best, out] = [d, lv[i]];
  }
  return out;
}

export function lineDist(px: number, pz: number, pts: readonly XZ[]): number {
  let best = Infinity;
  for (let i = 0; i + 1 < pts.length; i++) {
    const d = segDist(px, pz, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]).d;
    if (d < best) best = d;
  }
  if (pts.length === 1) best = Math.hypot(px - pts[0][0], pz - pts[0][1]);
  return best;
}

/** Even-odd point-in-polygon. */
export function insidePoly(px: number, pz: number, poly: readonly XZ[]): boolean {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [ax, az] = poly[j];
    const [bx, bz] = poly[i];
    if (az > pz !== bz > pz && px < ax + ((pz - az) * (bx - ax)) / (bz - az || 1e-12)) inside = !inside;
  }
  return inside;
}

/** Integer hash to 0..1 (stable across sessions). */
export function hash2(x: number, y: number, seed = 0): number {
  let h = Math.imul(x | 0, 374761393) ^ Math.imul(y | 0, 668265263) ^ Math.imul(seed | 0, 2246822519);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}

/** mulberry32 stream. */
export function rngOf(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** A stable seed from a layout (its kind, biome and centre). */
export function layoutSeed(l: WildLayout): number {
  let h = 0x811c9dc5;
  const s = `${l.kind}|${l.biome}|${l.center[0].toFixed(1)}|${l.center[1].toFixed(1)}`;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}

export const smooth01 = (a: number, b: number, x: number): number => {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return t * t * (3 - 2 * t);
};
