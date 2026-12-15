import { Color3, Matrix, Mesh, StandardMaterial, Vector3, VertexData } from '@babylonjs/core';
import type { AbstractMesh, Scene } from '@babylonjs/core';
import type { BackendAPI, CastleStyle, CountyMember, CountyPayload, CountyStructure, OverworldPayload, PlaceReportBadge, WorldLocation, WorldToll } from '../../../net/BackendAPI';
import { atmosphereOf } from '../../../render/atmosphere';
import { flatMat, rawImageProcessing } from '../../../render/palette';
import type { AtlasWorld } from '../../atlas/atlasWorld';
import { sampleField } from '../../atlas/fields';
import type { TerrainRegion } from '../../Heightfield';
import type { RegionPad } from '../regionBake';
import { CASTLE_HEIGHT, CASTLE_RADIUS, buildMiniature, genericCastleDef } from './castles';
import type { Miniature } from './castles';
import { innVenueOf } from './innCard';
import type { CountyInnVenue } from './innCard';
import { Batch, hashStr } from './kit';
import type { Geo, P2 } from './kit';
import { BIOMES, biomeOf, landmarkKindOf, placeKindName, tollKindOf } from './landmarkKinds';
import type { Family } from './landmarkKinds';
import { SAIL_HUB, WHEEL_HUB, cairnDef, modelDef, sailsGeo, wheelGeo } from './models';
import type { ModelDef } from './models';
import type { PlaceLabelSpec } from './placeLabels';
import { composeTown } from './towns';
import type { MillPart, TownOut } from './towns';

export { PlaceLabels } from './placeLabels';
export type { PlaceLabelSpec } from './placeLabels';
export { landmarkKindOf, biomeOf, placeKindName, tollKindOf } from './landmarkKinds';
export { innCardText, innDisplayName, innVenueOf } from './innCard';
export type { CountyInnVenue, InnCardText } from './innCard';

/**
 * THE PLACES — every castle, town, village, inn, mine, toll house, landmark
 * and wilderness point in a rectangle of the world, drawn as the county
 * atlas's tokens (the County Atlas epic, design C), with everything a tier
 * needs to name them, pick them and lay their names out.
 *
 * ONE ENTRY for the county map (CountyTier) and Ride & Talk (RoadTier):
 *
 *     const places = buildPlaces(scene, { world, counties, heightAt, region, aw, api });
 *     land.installShadows(places.casters(), …);
 *     places.at(scene.pointerX, scene.pointerY)   // the place under the pointer
 *     places.labels()                              // for a PlaceLabels layer
 *
 * `counties` are the county payloads in hand (the focus county's; a road may
 * add more later with `addCounty`): their members are drawn RICH — a town
 * from its own boundary rings, houses and lanes, a castle as a miniature
 * when it has been visited, the landmarks and toll houses as models. Every
 * other place in the region is drawn from the OVERWORLD payload alone (a
 * neighbouring county's town, castle, inn, its open-country points, the toll
 * houses) — what the world map knows, at county detail.
 *
 * OLD WORLDS ARE DRAWN AS THEIR DATA SAYS (user decision, 10-04): world-gen
 * put every wilderness structure at the county's centre, which is the
 * castle. A structure whose point lies inside a castle's or a town's
 * footprint therefore draws NO model of its own: it is listed in that place's
 * STACK (its name in the label stack, on hover, in its right-click menu) and
 * opened from there. New worlds site them beside their points, and there they
 * stand as models. Nothing here ever moves a place.
 *
 * Draws: the merged static batch (1 per `addCounty` call, and one for the
 * overworld's places), the lit parts (1), the windmills' sails and the
 * watermills' wheels (1 each, thin-instanced), and each castle not merged (a
 * generic waiting for its miniature, or the miniature itself: the settlement
 * builder's ~15-25).
 */

export interface PlacesInput {
  world: OverworldPayload;
  /** County payloads in hand: their members are drawn rich. */
  counties?: CountyPayload[];
  /** THE composite height (countyLand's heightAt): every drape samples it. */
  heightAt: (x: number, z: number) => number;
  /** The places inside this rectangle are built. */
  region: TerrainRegion;
  /** The session's atlas world (coast, rivers): harbours, watermills, land tests. */
  aw?: AtlasWorld | null;
  /** For a visited castle's miniature (only `castle.miniature` forts are fetched). */
  api?: BackendAPI | null;
  /** The model gallery (`?countyKit=1`): one of every model laid out here. */
  kitAt?: { x: number; z: number } | null;
  /** The land's bridges (countyLand: along (sin yaw, cos yaw), `span` the
   *  whole length): a toll house at a bridge stands at its end, not on it. */
  bridges?: readonly { x: number; z: number; yaw: number; span: number; width: number }[];
  /** Ride & Talk: a mounted column rides the roads THROUGH the places. The toll
   *  houses' and the pass tollgate's barriers are drawn RAISED and the gate wide
   *  and high, a town's gates and streets are wide enough to ride, and every
   *  castle is its own mesh whose visibility `setCastleAlpha` can lower (the
   *  road ends at the keep: the column starts and ends inside it). The county
   *  map keeps the bar across the road and the token gates. */
  ride?: boolean;
}

/** What a click on a place does (CountyTier's existing flows, and the card). */
export type PlaceAction = 'settlement' | 'poi' | 'structure' | 'card';

export interface PlaceInfo {
  id: string;
  name: string;
  /** The location type ('Fortification', 'Settlement', …), 'Structure' or 'Toll House'. */
  type: string;
  /** What it is called on hover and on its card ("Castle", "Windmill", "Hills"). */
  kind: string;
  /** One line of what it is (narration). */
  line: string;
  x: number;
  z: number;
  ground: number;
  radius: number;
  height: number;
  action: PlaceAction;
  interior?: 'built' | 'generic';
  /** The structures that stand inside this place (old worlds: the castle). */
  stack: PlaceInfo[];
  /** The open-country point a structure belongs to ("Hills"). */
  setting?: string;
  /** An open-country POINT itself (a cairn): the card offers to walk in — the
   *  server serves a point's id as its scene (Open Country). */
  wild?: boolean;
  /** (estates-flip) An estate mill or its Riverbank point: the estate's fort, whose scene it is seen in. */
  estateFort?: string;
  toll?: WorldToll;
  /** A Traveler's Inn only: what the county payload says of the house (its sign,
   *  grade, the common prices, the music tonight) — absent from an older backend. */
  venue?: CountyInnVenue;
  /** Label rank (PlaceLabelSpec.rank). */
  rank: number;
  /** Drawn from a county payload (true) or the overworld alone. */
  rich: boolean;
  /** The place hosting this one in its stack, if it is stacked. */
  host?: PlaceInfo;
  /** A landmark INSIDE an open-country point (a windmill in the plains): its
   *  model stands, but it is not a target of its own — picked, hovered and
   *  named as the point, whose card offers "Go straight into" it (the one
   *  entry rule, bug inbox 10-21 eve). */
  pointOf?: PlaceInfo;
  /** An open-country point: the landmarks drawn inside it (each `pointOf` it). */
  held?: PlaceInfo[];
  /** An open-country point: the landmarks the county payload says it holds
   *  (`holds`, the backend's host list; absent from an older backend). */
  holds?: PlaceHold[];
  /** Zero-omniscience last-reported works/POI badge (omitted when unreported). */
  report?: PlaceReportBadge;
  /** Discovery provenance for fog-gated secret POIs (outlaw sites). */
  discovered?: { how: string; day: number };
}

/** A landmark an open-country point holds (the county payload's `holds`). */
export interface PlaceHold {
  id: string;
  name: string;
  kind?: string;
  /** The one landmark that IS the point's place (its door opens on the point's ground). */
  hosts?: boolean;
}

/** One line of what a castle, town, village, inn or mine is (narration) —
 *  the county map's tokens and the world map's cards say the same. */
export function placeLineOf(type: string, name: string, kind?: string | null): string {
  const m = { name, kind: kind ?? undefined };
  switch (type) {
    case 'Fortification':
      return isCastle(m) ? 'A count\'s castle: keep, curtain and towers, the seat of the county.' : 'A walled keep, held for its lord.';
    case 'Village':
      return 'A village of cottages round its chapel, its fields about it.';
    case 'Settlement':
      return isCity(m) ? 'A walled city: its minster, its market, its streets.' : 'A market town behind its palisade, its church on the square.';
    case 'Mine':
      return 'A mine driven into the hill, its spoil heaped at the mouth.';
    case "Traveler's Inn":
      return 'A wayside inn: a bed, a meal and stabling for the road.';
    default:
      return '';
  }
}

export interface Places {
  readonly list: readonly PlaceInfo[];
  /** The shadow casters (the land's installShadows takes them). */
  casters(): AbstractMesh[];
  /** The place under a pointer (scene.pointerX/Y), screen-space. */
  at(pointerX: number, pointerY: number): PlaceInfo | null;
  byId(id: string): PlaceInfo | undefined;
  /** Label specs for every place that is drawn (stacked ones ride their host's). */
  labels(onStackClick: (p: PlaceInfo) => void): PlaceLabelSpec[];
  /** Draw a county payload's members rich (replacing their overworld tokens). */
  addCounty(county: CountyPayload): void;
  /** The castles standing (their footprint centre and reach). */
  readonly castles: readonly { id: string; x: number; z: number; radius: number }[];
  /** Ride & Talk: how much of a castle is drawn (1 whole, 0 gone — it is set
   *  by the riders' distance from its keep, which the road ends at). */
  setCastleAlpha(id: string, alpha: number): void;
  /** Settles when every miniature castle has arrived (or failed). */
  readonly ready: Promise<void>;
  /** Called when a castle's footprint changed (a miniature arrived). */
  onChanged: (() => void) | null;
  readonly stats: { draws: () => number; verts: () => number; places: number; stacked: number; miniatures: number };
  /** For the look bench's hover poses (scene.metadata.mapMarkers). */
  benchList(): { name: string; kind: string; x: number; y: number; z: number }[];
  dispose(): void;
}

// --- aside from the road (Ride & Talk) --------------------------------------------------------

/** The nearest a model's middle may stand to a road for a column to ride past
 *  it: the drawn road's edge and a rider's width, and half the model's reach
 *  (a model's body is mostly within half its reach of its middle). */
const roadNeed = (reach: number) => 0.9 + reach * 0.5;

function distToPaths(paths: readonly (readonly P2[])[], x: number, z: number): number {
  let best = Infinity;
  for (const p of paths) {
    for (let i = 1; i < p.length; i++) {
      const ax = p[i - 1][0];
      const az = p[i - 1][1];
      const ex = p[i][0] - ax;
      const ez = p[i][1] - az;
      const l2 = ex * ex + ez * ez || 1e-9;
      const t = Math.max(0, Math.min(1, ((x - ax) * ex + (z - az) * ez) / l2));
      const d = Math.hypot(x - (ax + ex * t), z - (az + ez * t));
      if (d < best) best = d;
    }
  }
  return best;
}

/**
 * Where a model of `reach` stands if a column is to ride past it. The world's
 * roads run from place to place and END at their middles (a village, a keep,
 * an inn: the very point its model is drawn at), so a model stood on its
 * point is ridden through. A point nearer a road than the model's need is set
 * to the nearest spot, in a ring about it, that clears every road (and is
 * land). The county map never calls this: its tokens stand on their points.
 */
export function pushOffRoads(
  paths: readonly (readonly P2[])[],
  x: number,
  z: number,
  reach: number,
  isLand: (x: number, z: number) => boolean = () => true,
): [number, number] {
  const need = roadNeed(reach);
  const d0 = distToPaths(paths, x, z);
  if (d0 >= need) return [x, z];
  let best: [number, number] = [x, z];
  let bestD = d0;
  for (const ring of [need + 0.15, need + 1.1, need + 2.2]) {
    let pick: [number, number] | null = null;
    let pickD = -1;
    for (let k = 0; k < 16; k++) {
      const a = (k / 16) * Math.PI * 2 + 0.3;
      const cx = x + Math.cos(a) * ring;
      const cz = z + Math.sin(a) * ring;
      if (!isLand(cx, cz)) continue;
      const d = distToPaths(paths, cx, cz);
      if (d > bestD) {
        bestD = d;
        best = [cx, cz];
      }
      if (d >= need && d > pickD) {
        pickD = d;
        pick = [cx, cz];
      }
    }
    if (pick) return pick;
  }
  return best;
}

// --- footprints, known before the land is built (for its keep-outs) -----------------------

/** A tree's crown reaches this far past its trunk, at its largest (the models'
 *  0.55 reach x the woods' 1.45 x 1.23 at most): a trunk standing nearer a
 *  place than its footprint + this has its crown over the place. */
export const TREE_CROWN = 0.95;
/** The clear ground kept between a place's footprint and the nearest crown. */
const TREE_MARGIN = 0.6;
/** No tree TRUNK nearer a place than this: its footprint, a margin, a crown. */
export const treeKeep = (reach: number) => reach + TREE_MARGIN + TREE_CROWN;
/** The reach of a model on the ground, by its REAL geometry (not a guess):
 *  what the keep-outs are made from, so they cannot fall short of a model. */
const reachOf = (key: Parameters<typeof modelDef>[0]) => modelDef(key).body.maxR;
/** The moving parts' reach past the model's own (a windmill's sails, a mill's wheel). */
const FAMILY_EXTRA: Partial<Record<Family, number>> = { windmill: 2.2, watermill: 2.2 };
const famReach = (f: Family) => Math.max(reachOf(f), FAMILY_EXTRA[f] ?? 0);
/** A structure's model reach (the pad radius the dressing and the relief use). */
const FAMILY_R: Partial<Record<Family, number>> = {
  pasture: 2.4, saltpans: 2.2, peat: 2.0, monastery: 2.2, quarry: 1.8, crag: 1.5, cove: 1.6,
  tollgate: 2.2, logging: 2.0, nomad: 1.8, kiln: 1.7, ruins: 1.7, battlefield: 1.6,
};
const famR = (f: Family) => FAMILY_R[f] ?? 1.7;
const WILD_SKIP = new Set(['County', 'Kingdom', 'Duchy', 'Sea', 'Landmass']);
/** The open country's cairns are drawn this much over their authored size. */
const CAIRN_S = 1.35;
/** A castle's reach: the generic's curtain, or the miniature's (castles.ts MINI_SPAN). */
const CASTLE_REACH = Math.max(CASTLE_RADIUS, 5.9);

/** A settlement is a City / a fortification a Castle by its stored kind (a new
 *  world's, read first); an old world's has none and its name decides. */
function isCity(m: { kind?: string; name: string }): boolean {
  return m.kind ? m.kind === 'City' : m.name.includes('City');
}
function isCastle(m: { kind?: string; name: string }): boolean {
  return m.kind ? m.kind === 'Castle' : m.name.includes('Castle');
}

function townReach(m: CountyMember): number {
  let r = 0;
  for (const ring of m.boundary ?? []) for (const p of ring) r = Math.max(r, Math.hypot(p[0] - m.x, p[1] - m.y));
  // (no rings: the synthetic ring composeTown draws, up to 1.12 of its radius)
  return r || (m.type === 'Village' ? 3.25 : isCity(m) ? 8.1 : 6.1);
}

/** How near its point a set-piece must stand to be the point's token (the backend's
 *  open_country.HOST_NEAR, map units: a new world's stand 0.8-2 off; an old world's
 *  stood tens of units away, at its castle, and keeps the cairn). */
const SCENE_TOKEN_NEAR = 3.0;

/** Is this outdoor set-piece drawn as its point's token? Every landmark family
 *  has an authored model but the lone-hut fallback (a kind the table does not
 *  know), which would only mislead: that one keeps the cairn. */
function setPieceIsToken(fam: Family, sx: number, sz: number, px: number, pz: number): boolean {
  return fam !== 'hut' && Math.hypot(sx - px, sz - pz) <= SCENE_TOKEN_NEAR;
}

/** A wilderness point's cairn reach, as drawn (CAIRN_S over its authored size). */
function cairnReach(type: string): number {
  const b = biomeOf(type);
  return b ? cairnDef(b).body.maxR * CAIRN_S : 1.5;
}

/**
 * The keep-outs the land should hold for the places (trees off them, the
 * micro-relief flat under them, no sheep in the market): pass to
 * buildRegionLand's `pads`. Computed from data alone, before the land.
 * `r` is the footprint the relief and the flocks keep (the land clears trees
 * to r x 0.8); `tree` is the TRUNK keep-out, from each model's real geometry:
 * its reach + a margin + a crown, so no tree stands over a place.
 */
export function placePads(
  world: OverworldPayload,
  counties: CountyPayload[],
  kitAt?: { x: number; z: number } | null,
  /** Ride & Talk's region: the models in it that stand on a road are set aside
   *  (pushOffRoads), and the trees are kept off the spot they move to as well
   *  as the point they left. */
  ride?: TerrainRegion | null,
): RegionPad[] {
  const pads: RegionPad[] = [];
  const TREE = 1 / 0.8;
  const M = 16;
  const inRide = (x: number, z: number) => !!ride && x >= ride.minX - M && x <= ride.maxX + M && z >= ride.minZ - M && z <= ride.maxZ + M;
  const roads = ride
    ? world.roads
        .filter((r) => r.path && r.path.length > 1 && r.path.some((p) => inRide(p[0], p[1])))
        .map((r) => r.path as P2[])
    : [];
  const aside = (x: number, z: number, reach: number) => {
    if (!ride || !inRide(x, z)) return;
    const [ax, az] = pushOffRoads(roads, x, z, reach);
    if (ax !== x || az !== z) pads.push({ x: ax, z: az, r: 1.4 * TREE, tree: treeKeep(reach) });
  };
  for (const c of counties) {
    for (const m of c.members) {
      if (m.type === 'Settlement' || m.type === 'Village') {
        pads.push({ x: m.x, z: m.y, r: (townReach(m) + 1.0) * TREE, tree: treeKeep(townReach(m)), name: m.name });
      } else if (m.type === 'Fortification') {
        pads.push({ x: m.x, z: m.y, r: (CASTLE_RADIUS + 1.6) * TREE, tree: treeKeep(CASTLE_REACH) });
      } else if (m.type === "Traveler's Inn" || m.type === 'Mine') {
        const reach = reachOf(m.type === 'Mine' ? 'mine' : 'inn');
        pads.push({ x: m.x, z: m.y, r: 2.8 * TREE, tree: treeKeep(reach) });
        aside(m.x, m.y, reach);
      } else if (biomeOf(m.type)) {
        pads.push({ x: m.x, z: m.y, r: 1.4 * TREE, tree: treeKeep(cairnReach(m.type)), name: m.name });
        aside(m.x, m.y, cairnReach(m.type));
      }
      if (m.type === 'Fortification' || m.type === 'Mine' || m.type === "Traveler's Inn") continue;
      for (const s of m.structures ?? []) {
        const fam = landmarkKindOf(s.name, s.kind).family;
        // a set-piece folded into its point's token has no model or pad of its own, unless it IS the token
        if (s.scene && biomeOf(m.type) && !setPieceIsToken(fam, s.x, s.y, m.x, m.y)) continue;
        pads.push({ x: s.x, z: s.y, r: (famR(fam) + 0.5) * TREE, tree: treeKeep(famReach(fam)), name: s.name, kind: s.kind });
        if (fam !== 'toll' && fam !== 'tollgate') aside(s.x, s.y, famReach(fam));
      }
    }
  }
  for (const l of world.locations) {
    if (biomeOf(l.type) && !WILD_SKIP.has(l.type)) {
      pads.push({ x: l.x, z: l.y, r: 1.4 * TREE, tree: treeKeep(cairnReach(l.type)) });
      aside(l.x, l.y, cairnReach(l.type));
    }
  }
  for (const t of world.tolls ?? []) pads.push({ x: t.x, z: t.y, r: 2.4 * TREE, tree: treeKeep(famReach(t.kind === 'pass' ? 'tollgate' : 'toll')) });
  if (kitAt) for (const p of kitGrid(kitAt)) pads.push({ x: p.x, z: p.z, r: 3.2 * TREE, tree: treeKeep(3.2) });
  return pads;
}

// --- the kit gallery -------------------------------------------------------------------------

const KIT_FAMILIES: (Family | 'inn' | 'mine' | 'castle')[] = [
  'castle', 'inn', 'mine', 'toll', 'tollgate', 'hunter', 'shepherd', 'alpine', 'fishing', 'witch',
  'logging', 'nomad', 'pearl', 'scavenger', 'bandit', 'farmstead', 'pasture', 'windmill', 'watermill',
  'kiln', 'ranger', 'watchtower', 'lighthouse', 'ruins', 'battlefield', 'barrow', 'cave', 'cove',
  'quarry', 'mineshaft', 'monastery', 'crag', 'ferry', 'peat', 'saltpans', 'shipwreck', 'hut',
];
const KIT_COLS = 8;
const KIT_STEP = 6;
function kitGrid(at: { x: number; z: number }): { x: number; z: number; key: string }[] {
  const keys: string[] = [...KIT_FAMILIES, ...Object.keys(BIOMES).filter((b) => b !== 'Crossing').map((b) => `cairn:${b}`)];
  const rows = Math.ceil(keys.length / KIT_COLS);
  return keys.map((key, i) => ({
    key,
    x: at.x + ((i % KIT_COLS) - (KIT_COLS - 1) / 2) * KIT_STEP * (key === 'castle' ? 1 : 1),
    z: at.z + (Math.floor(i / KIT_COLS) - (rows - 1) / 2) * KIT_STEP,
  }));
}

// --- the builder ------------------------------------------------------------------------------

interface Spinner {
  x: number;
  y: number;
  z: number;
  yaw: number;
  s: number;
  phase: number;
}

export function buildPlaces(scene: Scene, inp: PlacesInput): Places {
  const H = inp.heightAt;
  const world = inp.world;
  const aw = inp.aw ?? null;
  const shore = aw ? (x: number, z: number) => sampleField(aw.coast.shore, aw.coast.grid, x, z) : null;
  const M = 14;
  const reg = inp.region;
  const inReg = (x: number, z: number) => x >= reg.minX - M && x <= reg.maxX + M && z >= reg.minZ - M && z <= reg.maxZ + M;
  const rivers = aw ? aw.valleys.rivers.filter((r) => r.path.some((p) => inReg(p[0], p[1]))) : [];

  const mat = flatMat(scene, 'mat:places', Color3.White());
  mat.emissiveColor = new Color3(0.1, 0.1, 0.1);
  const glowMat = new StandardMaterial('mat:places:glow', scene);
  glowMat.diffuseColor = Color3.Black();
  glowMat.specularColor = Color3.Black();
  glowMat.disableLighting = true;
  glowMat.imageProcessingConfiguration = rawImageProcessing();
  glowMat.emissiveColor = new Color3(0.7, 0.7, 0.7);

  const list: PlaceInfo[] = [];
  const byId = new Map<string, PlaceInfo>();
  const batchMeshes: Mesh[] = [];
  const castleMeshes = new Map<string, Mesh>();
  const minis = new Map<string, Miniature>();
  const castleGlows = new Map<string, Mesh>();
  const castleAlpha = new Map<string, number>();
  const castleList: { id: string; x: number; z: number; radius: number }[] = [];
  const applyAlpha = (id: string): void => {
    const a = castleAlpha.get(id);
    if (a === undefined) return;
    const meshes: AbstractMesh[] = [];
    const stand = castleMeshes.get(id);
    if (stand) meshes.push(stand);
    const lit = castleGlows.get(id);
    if (lit) meshes.push(lit);
    const mini = minis.get(id);
    if (mini) meshes.push(...mini.meshes);
    for (const m of meshes) {
      m.visibility = a;
      m.isVisible = a > 0.03;
    }
  };
  const sails: Spinner[] = [];
  const wheels: Spinner[] = [];
  const pending: Promise<void>[] = [];
  let stacked = 0;
  let disposed = false;

  // Roads, for facing things toward them and a town's gates.
  const roadPaths: { from: string; to: string; path: P2[] }[] = world.roads
    .filter((r) => r.path && r.path.length > 1)
    .map((r) => ({ from: r.from, to: r.to, path: r.path as P2[] }))
    .filter((r) => r.path.some((p) => inReg(p[0], p[1])));
  const nearestRoad = (x: number, z: number, within = 7): { px: number; pz: number; dx: number; dz: number; d: number } | null => {
    let best: { px: number; pz: number; dx: number; dz: number; d: number } | null = null;
    for (const r of roadPaths) {
      const p = r.path;
      for (let i = 1; i < p.length; i++) {
        const ax = p[i - 1][0];
        const az = p[i - 1][1];
        const bx = p[i][0];
        const bz = p[i][1];
        const ex = bx - ax;
        const ez = bz - az;
        const l2 = ex * ex + ez * ez || 1e-9;
        const t = Math.max(0, Math.min(1, ((x - ax) * ex + (z - az) * ez) / l2));
        const px = ax + ex * t;
        const pz = az + ez * t;
        const d = Math.hypot(x - px, z - pz);
        if (d < within && (!best || d < best.d)) {
          const l = Math.sqrt(l2);
          best = { px, pz, dx: ex / l, dz: ez / l, d };
        }
      }
    }
    return best;
  };
  /** The yaw that turns a model's face (-Z) toward the nearest road, else a small jitter. */
  const faceRoad = (x: number, z: number, id: string): number => {
    const r = nearestRoad(x, z);
    if (r && r.d > 0.3) {
      const fx = (r.px - x) / r.d;
      const fz = (r.pz - z) / r.d;
      return Math.atan2(-fx, -fz);
    }
    return (hashStr(id, 5) - 0.5) * 0.9;
  };
  /** The ground a model stands on: the lowest of its middle and four points
   *  round it (its foundations run down past the rest). */
  const groundFor = (x: number, z: number, r: number): number => {
    let y = H(x, z);
    for (const [dx, dz] of [[1, 0], [-1, 0], [0, 1], [0, -1]] as const) y = Math.min(y, H(x + dx * r * 0.6, z + dz * r * 0.6));
    return y;
  };

  /** The distance from (x, z) to the nearest point of a polyline. */
  const pathDist = (path: P2[], x: number, z: number): number => {
    let best = Infinity;
    for (let i = 1; i < path.length; i++) {
      const ax = path[i - 1][0];
      const az = path[i - 1][1];
      const ex = path[i][0] - ax;
      const ez = path[i][1] - az;
      const l2 = ex * ex + ez * ez || 1e-9;
      const t = Math.max(0, Math.min(1, ((x - ax) * ex + (z - az) * ez) / l2));
      best = Math.min(best, Math.hypot(x - (ax + ex * t), z - (az + ez * t)));
    }
    return best;
  };

  /** Ride & Talk: where a model of `reach` stands, off every road. */
  const aside = (x: number, z: number, reach: number): [number, number] =>
    inp.ride
      ? pushOffRoads(roadPaths.map((r) => r.path), x, z, reach, (px, pz) => (shore ? shore(px, pz) > 0.4 : true) && H(px, pz) > 0.05)
      : [x, z];

  const register = (p: PlaceInfo) => {
    list.push(p);
    byId.set(p.id, p);
  };

  // --- one batch: a set of members, drawn into a merged mesh --------------------------------
  const drawn = new Set<string>();
  const hosts: { info: PlaceInfo; contains: (x: number, z: number) => boolean }[] = [];
  const hostAt = (x: number, z: number) => hosts.find((h) => h.contains(x, z))?.info ?? null;

  const addModel = (batch: Batch, glow: Batch, def: ModelDef, x: number, y: number, z: number, yaw: number, s = 1) => {
    batch.add(def.body, x, y, z, yaw, s);
    if (def.glow) glow.add(def.glow, x, y, z, yaw, s);
  };

  const millSpinners = (m: MillPart) => {
    if (m.kind === 'windmill') sails.push({ x: m.x, y: m.y, z: m.z, yaw: m.yaw, s: m.s, phase: hashStr(`${m.x},${m.z}`) * 6 });
    else wheels.push({ x: m.x, y: m.y, z: m.z, yaw: m.yaw, s: m.s, phase: hashStr(`${m.x},${m.z}`) * 6 });
  };

  const castleDefCache = new Map<string, ModelDef>();
  const castleDef = (style: CastleStyle | null | undefined) => {
    const key = style ? JSON.stringify([style.stone_tint, style.limewash, style.limewash_tint, style.roof_tint, style.cone_tint, style.banner?.field, style.banner?.charge]) : 'plain';
    let d = castleDefCache.get(key);
    if (!d) {
      d = genericCastleDef(style);
      castleDefCache.set(key, d);
    }
    return d;
  };

  const geoMesh = (name: string, g: Geo, x: number, y: number, z: number, yaw: number, s: number): Mesh | null => {
    const b = new Batch();
    b.add(g, x, y, z, yaw, s);
    return b.toMesh(name, scene, mat);
  };

  // The cairns of the overworld's open-country points, in one mesh of their
  // own: addCounty() takes one down when a structure of its county stands
  // for the point (a new world's lighthouse, mill or ruin beside its point).
  const liteCairns = new Map<string, { def: ModelDef; x: number; y: number; z: number; yaw: number }>();
  let cairnsDirty = false;
  let cairnMesh: Mesh | null = null;
  const rebuildCairns = () => {
    cairnsDirty = false;
    cairnMesh?.dispose();
    const b = new Batch();
    for (const c of liteCairns.values()) b.add(c.def.body, c.x, c.y, c.z, c.yaw, CAIRN_S);
    cairnMesh = b.toMesh('places:cairns', scene, mat);
  };

  const buildSet = (members: (CountyMember | WorldLocation)[], rich: boolean, tag: string) => {
    const batch = new Batch();
    const glow = new Batch();
    const structs: { s: CountyStructure; member: CountyMember | WorldLocation }[] = [];
    const points: (CountyMember | WorldLocation)[] = [];
    // hosts first: castles, towns, inns, mines
    for (const m of members) {
      // a county payload's structures, whatever drew their member before
      // (Ride & Talk draws the overworld's places first, the counties after)
      if (rich && !WILD_SKIP.has(m.type) && m.type !== 'Fortification' && m.type !== 'Mine' && m.type !== "Traveler's Inn") {
        for (const s of (m as CountyMember).structures ?? []) structs.push({ s, member: m });
      }
      // (A point the overworld drew as a cairn stays one: no structure of this
      // county stands for it any more — see the points, below.)
      if (drawn.has(m.id)) continue;
      if (!Number.isFinite(m.x) || !Number.isFinite(m.y) || !inReg(m.x, m.y)) continue;
      const cm = m as CountyMember;
      switch (m.type) {
        case 'Fortification': {
          drawn.add(m.id);
          const s = isCastle(m) ? 1 : 0.86;
          const roadOut = roadPaths.find((r) => r.from === m.id || r.to === m.id);
          let yaw = (hashStr(m.id, 2) - 0.5) * 0.5;
          if (roadOut) {
            const p = roadOut.from === m.id ? roadOut.path : [...roadOut.path].reverse();
            const q = p.find((pt) => Math.hypot(pt[0] - m.x, pt[1] - m.y) > CASTLE_RADIUS * 1.3) ?? p[p.length - 1];
            const fx = q[0] - m.x;
            const fz = q[1] - m.y;
            const l = Math.hypot(fx, fz) || 1;
            yaw = Math.atan2(-fx / l, -fz / l);
          }
          const y = groundFor(m.x, m.y, CASTLE_RADIUS * s);
          const info: PlaceInfo = {
            id: m.id, name: m.name, type: m.type, kind: placeKindName(m.type, m.name, m.kind),
            line: placeLineOf(m.type, m.name, m.kind),
            x: m.x, z: m.y, ground: y, radius: CASTLE_RADIUS * s, height: CASTLE_HEIGHT * s,
            action: 'settlement', stack: [], rank: rich ? 0 : 1, rich,
            ...(cm.report ? { report: cm.report } : {}),
            ...(cm.discovered ? { discovered: cm.discovered } : {}),
          };
          register(info);
          castleList.push({ id: m.id, x: m.x, z: m.y, radius: info.radius });
          hosts.push({ info, contains: (x, z) => Math.hypot(x - m.x, z - m.y) < info.radius + 0.3 });
          const def = castleDef(cm.castle?.style ?? null);
          if (cm.castle?.miniature && inp.api) {
            // its own mesh, until the true castle replaces it
            const mesh = geoMesh(`places:castle:${m.id}`, def.body, m.x, y, m.y, yaw, s);
            if (mesh) castleMeshes.set(m.id, mesh);
            const api = inp.api;
            pending.push(
              buildMiniature(scene, api, m.id, { x: m.x, y, z: m.y })
                .then((mini) => {
                  if (!mini || disposed) {
                    mini?.dispose();
                    return;
                  }
                  mini.root.rotation.y = yaw;
                  minis.set(m.id, mini);
                  castleMeshes.get(m.id)?.dispose();
                  castleMeshes.delete(m.id);
                  info.radius = mini.radius;
                  info.height = mini.height;
                  const listed = castleList.find((c) => c.id === m.id);
                  if (listed) listed.radius = mini.radius;
                  applyAlpha(m.id);
                  addShadowCasters?.(mini.casters);
                  api0.onChanged?.();
                })
                .catch((err) => console.warn(`[places] no miniature for ${m.name}:`, err)),
            );
          } else if (inp.ride) {
            // its own mesh: the column that rides into it fades it away
            const mesh = geoMesh(`places:castle:${m.id}`, def.body, m.x, y, m.y, yaw, s);
            if (mesh) castleMeshes.set(m.id, mesh);
            if (def.glow) {
              const gb = new Batch();
              gb.add(def.glow, m.x, y, m.y, yaw, s);
              const gmesh = gb.toMesh(`places:castleGlow:${m.id}`, scene, glowMat);
              if (gmesh) castleGlows.set(m.id, gmesh);
            }
          } else {
            addModel(batch, glow, def, m.x, y, m.y, yaw, s);
          }
          break;
        }
        case 'Settlement':
        case 'Village': {
          drawn.add(m.id);
          // the roads that end here, and those that pass through it: the houses
          // keep off them all (a column rides the road through the place)
          const reachHere = townReach(cm) + 1.2;
          const myRoads = roadPaths
            .filter((r) => r.from === m.id || r.to === m.id || pathDist(r.path, m.x, m.y) < reachHere)
            .map((r) => r.path);
          const out: TownOut = composeTown(batch, glow, {
            id: m.id, name: m.name, type: m.type, kind: m.kind, x: m.x, z: m.y,
            rings: rich ? (cm.boundary ?? null) as P2[][] | null : null,
            buildings: rich ? cm.visual_buildings ?? null : null,
            lanes: rich ? (cm.visual_roads as P2[][] | null) ?? null : null,
            coastal: !!m.coastal, river: !!cm.river,
          }, { heightAt: H, shore, roads: myRoads, rivers, ride: !!inp.ride });
          for (const mill of out.mills) millSpinners(mill);
          const info: PlaceInfo = {
            id: m.id, name: m.name, type: m.type, kind: placeKindName(m.type, m.name, m.kind),
            line: placeLineOf(m.type, m.name, m.kind),
            x: m.x, z: m.y, ground: H(m.x, m.y), radius: out.radius, height: out.height,
            action: 'settlement', stack: [], rank: rich ? (m.type === 'Village' ? 1 : 0) : 2, rich,
            ...(cm.report ? { report: cm.report } : {}),
            ...(cm.discovered ? { discovered: cm.discovered } : {}),
          };
          register(info);
          hosts.push({ info, contains: out.contains });
          break;
        }
        case "Traveler's Inn":
        case 'Mine': {
          drawn.add(m.id);
          const key = m.type === 'Mine' ? 'mine' : 'inn';
          // (Ride & Talk: the road ends at the inn's point — set the house beside it)
          const [mx, mz] = aside(m.x, m.y, reachOf(key));
          const yaw = faceRoad(mx, mz, m.id);
          const y = groundFor(mx, mz, 2);
          addModel(batch, glow, modelDef(key), mx, y, mz, yaw);
          const info: PlaceInfo = {
            id: m.id, name: m.name, type: m.type, kind: placeKindName(m.type, m.name, m.kind),
            line: placeLineOf(m.type, m.name, m.kind),
            x: mx, z: mz, ground: y, radius: 2.1, height: 3.2,
            action: 'poi', stack: [], rank: 2, rich,
            venue: m.type === 'Mine' ? undefined : innVenueOf(cm),
            ...(cm.report ? { report: cm.report } : {}),
            ...(cm.discovered ? { discovered: cm.discovered } : {}),
          };
          register(info);
          hosts.push({ info, contains: (x, z) => Math.hypot(x - mx, z - mz) < 1.2 });
          break;
        }
        default: {
          if (WILD_SKIP.has(m.type)) break;
          if (biomeOf(m.type)) points.push(m);
        }
      }
    }
    // the structures: stacked inside a host, or standing as models
    const standing: PlaceInfo[] = [];
    // an outdoor set-piece waits for its point's token (the points, below)
    const sceneOf = new Map<string, { info: PlaceInfo; fam: Family }[]>();
    // a landmark standing in its point (a windmill in the plains) is the
    // point's to show: its model stands, the point picks for it (below)
    const heldOf = new Map<string, PlaceInfo[]>();
    for (const { s, member } of structs) {
      if (drawn.has(s.id) || !Number.isFinite(s.x) || !Number.isFinite(s.y) || !inReg(s.x, s.y)) continue;
      drawn.add(s.id);
      const toll = (world.tolls ?? []).find((t) => t.id === s.id);
      // a toll's kind is the toll's own (pass / bridge / road); any other
      // structure's is the kind it stores (a new world's), else its name's
      const lk = toll ? tollKindOf(toll.kind) : landmarkKindOf(s.name, s.kind);
      const interior = s.interior ?? 'built';
      const info: PlaceInfo = {
        id: s.id, name: s.name, type: toll ? 'Toll House' : 'Structure', kind: lk.kind, line: lk.line,
        x: s.x, z: s.y, ground: H(s.x, s.y), radius: famR(lk.family), height: 3,
        action: interior === 'built' ? 'structure' : 'card', interior,
        stack: [], setting: biomeOf(member.type)?.kind, toll, rank: 3, rich,
        ...(s.estate_fort ? { estateFort: s.estate_fort } : {}),
        ...(s.report ? { report: s.report } : {}),
        ...(s.discovered ? { discovered: s.discovered } : {}),
      };
      register(info);
      if (s.scene && biomeOf(member.type) && !drawn.has(member.id)) {
        const list = sceneOf.get(member.id) ?? [];
        list.push({ info, fam: lk.family });
        sceneOf.set(member.id, list);
        continue;
      }
      // (E7b) an estate's own mill stands at its own spot, never under the castle card
      const host = s.estate_of ? null : hostAt(s.x, s.y) ?? standing.find((o) => Math.hypot(o.x - s.x, o.z - s.y) < 1.5) ?? null;
      if (host) {
        host.stack.push(info);
        info.host = host;
        stacked++;
        continue;
      }
      standing.push(info);
      drawModelFor(batch, glow, info, lk.family);
      // THE ONE ENTRY RULE (bug inbox 10-21 eve, Argon 9.3): a landmark with
      // a real inside, standing in an open-country point drawn in this same
      // set, is not a target of its own — its model stays (never a cairn,
      // never hidden), but a click on it opens the POINT's card, where "Go
      // straight into" it lives. A toll house keeps its own card (it stands
      // at its bridge or its road, not out in the point's country).
      if (!toll && info.action === 'structure' && biomeOf(member.type) && !drawn.has(member.id)) {
        const held = heldOf.get(member.id) ?? [];
        held.push(info);
        heldOf.set(member.id, held);
      }
    }
    // the toll houses the overworld knows (a neighbour's, or a lite set)
    // (a county payload's own come as its Crossings' structures, above)
    for (const t of rich ? [] : world.tolls ?? []) {
      if (drawn.has(t.id) || !inReg(t.x, t.y)) continue;
      drawn.add(t.id);
      const lk = tollKindOf(t.kind);
      const fam: Family = t.kind === 'pass' ? 'tollgate' : 'toll';
      const info: PlaceInfo = {
        id: t.id, name: t.name, type: 'Toll House', kind: lk.kind, line: lk.line,
        x: t.x, z: t.y, ground: H(t.x, t.y), radius: famR(fam), height: 3,
        action: 'card', interior: 'generic', stack: [], toll: t, rank: 2, rich: false,
      };
      register(info);
      const host = hostAt(t.x, t.y);
      if (host) {
        host.stack.push(info);
        info.host = host;
        stacked++;
        continue;
      }
      standing.push(info);
      drawModelFor(batch, glow, info, fam);
    }
    // the open country's points: a cairn each, ALWAYS (Open Country, R2.2).
    // A point used to be folded into the stack of a landmark standing within
    // POINT_MERGE of it — and a landmark stands 0.8..2 units from its point, so
    // four cairns in five were never drawn. Every point is now a place to walk
    // into (its card offers it), so every cairn stands, clickable — except
    // beside a landmark it holds (a windmill in the plains): there the
    // landmark's model IS the point's token and no duplicate cairn stands
    // beside it (the one entry rule, bug inbox 10-21 eve). Only a castle's or
    // a town's own footprint still takes a point into its stack (an old world
    // sited them all at the county's centre).
    for (const m of points) {
      if (drawn.has(m.id)) continue;
      drawn.add(m.id);
      const b = biomeOf(m.type);
      if (!b) continue;
      const info: PlaceInfo = {
        id: m.id, name: m.name, type: m.type, kind: b.kind, line: b.line,
        x: m.x, z: m.y, ground: H(m.x, m.y), radius: 1.1 * CAIRN_S, height: 2.3 * CAIRN_S,
        action: 'card', stack: [], rank: 4, rich, wild: true,
        ...((m as CountyMember).estate_fort ? { estateFort: (m as CountyMember).estate_fort } : {}),
        ...((m as CountyMember).report ? { report: (m as CountyMember).report! } : {}),
        ...((m as CountyMember).discovered ? { discovered: (m as CountyMember).discovered! } : {}),
      };
      const host = (m as CountyMember).estate_of ? null : hostAt(m.x, m.y);
      register(info);
      // the set-piece that IS the point's token, when one has a model of its own (below)
      const pieces = sceneOf.get(m.id) ?? [];
      const token = pieces.find((sp) => setPieceIsToken(sp.fam, sp.info.x, sp.info.z, m.x, m.y) && !hostAt(sp.info.x, sp.info.z)) ?? null;
      // its set-pieces ride in its own stack (picked through its card)
      for (const { info: sp } of pieces) {
        info.stack.push(sp);
        sp.host = info;
        stacked++;
      }
      sceneOf.delete(m.id);
      // its landmarks: drawn as their own models, picked and named as it
      const held = heldOf.get(m.id) ?? [];
      heldOf.delete(m.id);
      for (const h of held) h.pointOf = info;
      if (held.length) {
        info.held = held;
        info.rank = Math.min(info.rank, held[0].rank); // named from as far off as its landmark was
      }
      info.report ??= held.find((h) => h.report)?.report ?? pieces.find((sp) => sp.info.report)?.info.report;
      info.discovered ??= held.find((h) => h.discovered)?.discovered ?? pieces.find((sp) => sp.info.discovered)?.info.discovered;
      const holds = (m as CountyMember & { holds?: PlaceHold[] | null }).holds;
      if (Array.isArray(holds) && holds.length) info.holds = holds.filter((h) => !!h && typeof h.id === 'string');
      if (host) {
        host.stack.push(info);
        info.host = host;
        stacked++;
        continue;
      }
      if (held.length) {
        // no cairn: the point stands where its (first) landmark's model does
        const lm = held[0];
        info.x = lm.x;
        info.z = lm.z;
        info.ground = lm.ground;
        info.radius = lm.radius;
        info.height = lm.height;
        continue;
      }
      if (token) {
        // THE SET-PIECE IS THE TOKEN (bug inbox 10-30: "contains nomad camp" over a
        // cairn). The one entry rule holds — one token, one card, the set-piece still
        // rides in the point's stack and is never picked on its own — but the token
        // is the set-piece's own model (the nomads' tents and cart, the wreck, the
        // barrow) where it stands, and entering the point lands in it (backend
        // open_country.scene_landmark_of_point). A set-piece with no model keeps the cairn.
        drawModelFor(batch, glow, token.info, token.fam);
        info.x = token.info.x;
        info.z = token.info.z;
        info.ground = token.info.ground;
        info.radius = token.info.radius;
        info.height = token.info.height;
        continue;
      }
      const [cx, cz] = aside(m.x, m.y, cairnReach(m.type));
      const y = groundFor(cx, cz, 0.6);
      info.ground = y;
      info.x = cx;
      info.z = cz;
      const cyaw = (hashStr(m.id, 9) - 0.5) * 0.8;
      if (rich) {
        addModel(batch, glow, cairnDef(b), cx, y, cz, cyaw, CAIRN_S);
      } else {
        // the overworld's cairns are their own mesh: a county that arrives
        // later may take one down (the mesh is rebuilt, it is only cairns)
        liteCairns.set(m.id, { def: cairnDef(b), x: cx, y, z: cz, yaw: cyaw });
        cairnsDirty = true;
      }
    }
    // a set-piece whose point drew no token here stands as its own model
    for (const list of sceneOf.values()) {
      for (const { info, fam } of list) {
        standing.push(info);
        drawModelFor(batch, glow, info, fam);
      }
    }
    if (cairnsDirty) rebuildCairns();
    const mesh = batch.toMesh(`places:static:${tag}`, scene, mat);
    if (mesh) batchMeshes.push(mesh);
    const gm = glow.toMesh(`places:glow:${tag}`, scene, glowMat);
    if (gm) {
      gm.isPickable = false;
      glowMeshes.push(gm);
    }
  };

  const glowMeshes: Mesh[] = [];

  /** A standing structure's model, faced and set down. */
  function drawModelFor(batch: Batch, glow: Batch, info: PlaceInfo, family: Family): void {
    const def = modelDef(inp.ride && (family === 'toll' || family === 'tollgate') ? (family === 'toll' ? 'tollOpen' : 'tollgateOpen') : family);
    let x = info.x;
    let z = info.z;
    let yaw: number;
    if (family === 'toll' || family === 'tollgate') {
      // at a bridge: at its end, on the bank, never on the deck
      for (const b of inp.bridges ?? []) {
        const ax = Math.sin(b.yaw);
        const az = Math.cos(b.yaw);
        const along = (x - b.x) * ax + (z - b.z) * az;
        const across = Math.abs((x - b.x) * az - (z - b.z) * ax);
        if (Math.abs(along) > b.span / 2 + 1.2 || across > b.width + 1.5) continue;
        const side = along >= 0 ? 1 : -1;
        // (the ride stands it a little further on: the column rides past it)
        const beyond = b.span / 2 + (inp.ride ? 2.0 : 1.4);
        x = b.x + ax * side * beyond;
        z = b.z + az * side * beyond;
        break;
      }
      // the barrier ACROSS the road: local Z along it, the bar's middle on it
      const r = nearestRoad(x, z, 5);
      if (r) {
        yaw = Math.atan2(r.dx, r.dz);
        const off = family === 'toll' ? 0.9 : 0;
        x = r.px - Math.cos(yaw) * off;
        z = r.pz + Math.sin(yaw) * off;
      } else {
        yaw = (hashStr(info.id, 3) - 0.5) * 0.6;
      }
    } else if (family === 'watermill' && rivers.length) {
      // the wheel side (+X) toward the nearest water
      let best: { px: number; pz: number; d: number } | null = null;
      for (const rv of rivers) {
        for (const p of rv.path) {
          const d = Math.hypot(p[0] - x, p[1] - z);
          if (!best || d < best.d) best = { px: p[0], pz: p[1], d };
        }
      }
      yaw = best && best.d < 8 ? Math.atan2(-(best.pz - z), best.px - x) : faceRoad(x, z, info.id);
    } else {
      // (Ride & Talk: set aside if the road runs through it)
      [x, z] = aside(x, z, famReach(family));
      yaw = faceRoad(x, z, info.id);
    }
    const y = groundFor(x, z, famR(family));
    info.ground = y;
    info.height = Math.max(2.2, def.body.maxY * 0.9);
    // its hover and its name follow the model (a toll house set off a bridge's deck)
    info.x = x;
    info.z = z;
    addModel(batch, glow, def, x, y, z, yaw);
    if (family === 'windmill') sails.push({ x, y, z, yaw, s: 1, phase: hashStr(info.id) * 6 });
    if (family === 'watermill') wheels.push({ x, y, z, yaw, s: 1, phase: hashStr(info.id) * 6 });
  }

  let addShadowCasters: ((m: AbstractMesh[]) => void) | null = null;
  const extraCasters: AbstractMesh[] = [];
  addShadowCasters = (m) => extraCasters.push(...m);

  // --- the sets: the rich counties, then everything else the overworld knows -------------
  let setNo = 0;
  for (const c of inp.counties ?? []) buildSet(c.members, true, `c${setNo++}`);
  const lite = world.locations.filter((l) => !drawn.has(l.id) && inReg(l.x, l.y));
  buildSet(lite, false, 'world');

  // --- the kit gallery -------------------------------------------------------------------------
  if (inp.kitAt) {
    const batch = new Batch();
    const glow = new Batch();
    for (const g of kitGrid(inp.kitAt)) {
      const y = groundFor(g.x, g.z, 2);
      let kind = g.key;
      let line = 'One of every model on the county map (the kit gallery).';
      if (g.key === 'castle') {
        addModel(batch, glow, castleDef(null), g.x, y, g.z, 0, 0.55);
        kind = 'Castle (generic)';
      } else if (g.key.startsWith('cairn:')) {
        const b = BIOMES[g.key.slice(6)];
        addModel(batch, glow, cairnDef(b), g.x, y, g.z, 0);
        kind = `${b.kind} (cairn)`;
        line = b.line;
      } else {
        addModel(batch, glow, modelDef(g.key as Family), g.x, y, g.z, 0);
        if (g.key === 'windmill') sails.push({ x: g.x, y, z: g.z, yaw: 0, s: 1, phase: 0 });
        if (g.key === 'watermill') wheels.push({ x: g.x, y, z: g.z, yaw: 0, s: 1, phase: 0 });
      }
      const info: PlaceInfo = {
        id: `kit:${g.key}`, name: kind, type: 'Kit', kind, line, x: g.x, z: g.z, ground: y,
        radius: 2.2, height: 3, action: 'card', interior: 'generic', stack: [], rank: 3, rich: true,
      };
      register(info);
    }
    const mesh = batch.toMesh('places:static:kit', scene, mat);
    if (mesh) batchMeshes.push(mesh);
    const gm = glow.toMesh('places:glow:kit', scene, glowMat);
    if (gm) glowMeshes.push(gm);
  }

  // --- the moving parts ------------------------------------------------------------------------
  const spinSource = (name: string, g: Geo, items: Spinner[]): Mesh | null => {
    if (items.length === 0) return null;
    const m = new Mesh(name, scene);
    const vd = new VertexData();
    vd.positions = g.pos;
    vd.normals = g.nrm;
    vd.colors = g.col;
    vd.indices = g.idx;
    vd.applyToMesh(m);
    m.material = mat;
    m.isPickable = false;
    const buf = new Float32Array(items.length * 16);
    spinBufs.set(m, buf);
    m.thinInstanceSetBuffer('matrix', buf, 16, false);
    return m;
  };
  const spinBufs = new Map<Mesh, Float32Array>();
  let sailMesh: Mesh | null = null;
  let wheelMesh: Mesh | null = null;
  const tmpA = new Matrix();
  const tmpB = new Matrix();
  const writeSpin = (mesh: Mesh, items: Spinner[], hub: { x: number; y: number; z: number }, axis: 'z' | 'x', rate: number) => {
    const buf = spinBufs.get(mesh);
    if (!buf) return;
    const t = performance.now() / 1000;
    items.forEach((it, i) => {
      const a = it.phase + t * rate;
      Matrix.ScalingToRef(it.s, it.s, it.s, tmpA);
      if (axis === 'z') Matrix.RotationZToRef(a, tmpB);
      else Matrix.RotationXToRef(a, tmpB);
      tmpA.multiplyToRef(tmpB, tmpA);
      Matrix.TranslationToRef(hub.x * it.s, hub.y * it.s, hub.z * it.s, tmpB);
      tmpA.multiplyToRef(tmpB, tmpA);
      Matrix.RotationYToRef(it.yaw, tmpB);
      tmpA.multiplyToRef(tmpB, tmpA);
      Matrix.TranslationToRef(it.x, it.y, it.z, tmpB);
      tmpA.multiplyToRef(tmpB, tmpA);
      tmpA.copyToArray(buf, i * 16);
    });
    mesh.thinInstanceBufferUpdated('matrix');
  };
  const rebuildSpinners = () => {
    sailMesh?.dispose();
    wheelMesh?.dispose();
    sailMesh = spinSource('places:sails', sailsGeo(), sails);
    wheelMesh = spinSource('places:wheels', wheelGeo(), wheels);
    if (sailMesh) {
      writeSpin(sailMesh, sails, SAIL_HUB, 'z', 0.9);
      sailMesh.thinInstanceRefreshBoundingInfo(false);
    }
    if (wheelMesh) {
      writeSpin(wheelMesh, wheels, WHEEL_HUB, 'x', -1.4);
      wheelMesh.thinInstanceRefreshBoundingInfo(false);
    }
  };
  rebuildSpinners();
  let lastNight = -1;
  const tick = scene.onBeforeRenderObservable.add(() => {
    if (sailMesh) writeSpin(sailMesh, sails, SAIL_HUB, 'z', 0.9);
    if (wheelMesh) writeSpin(wheelMesh, wheels, WHEEL_HUB, 'x', -1.4);
    // the lamps and fires: brighter as the light goes
    const night = atmosphereOf(scene)?.state.night ?? 0;
    const step = Math.round(night * 10);
    if (step !== lastNight) {
      lastNight = step;
      const k = 0.62 + (step / 10) * 0.38;
      glowMat.emissiveColor.set(k, k, k);
    }
  });

  // --- picking (screen space, as the world map's markers) ----------------------------------------
  const PICK_SLOP_PX = 10;
  const at = (pointerX: number, pointerY: number): PlaceInfo | null => {
    const cam = scene.activeCamera;
    if (!cam) return null;
    const engine = scene.getEngine();
    const hw = engine.getHardwareScalingLevel();
    const px = pointerX / hw;
    const py = pointerY / hw;
    const w = engine.getRenderWidth();
    const h = engine.getRenderHeight();
    const vp = cam.viewport.toGlobal(w, h);
    const transform = scene.getTransformMatrix();
    const id = Matrix.Identity();
    const camPos = cam.globalPosition;
    const ppu1 = h / 2 / Math.tan(cam.fov / 2);
    const slop = PICK_SLOP_PX / hw;
    const p = new Vector3();
    let best: PlaceInfo | null = null;
    let bestScore = Infinity;
    let top: PlaceInfo | null = null;
    let topDepth = Infinity;
    for (const m of list) {
      if (m.host) continue; // stacked: picked through its host
      // a landmark in its point answers as the point (its model, the point's card)
      const target = m.pointOf ?? m;
      p.set(m.x, m.ground + m.height * 0.4, m.z);
      const s = Vector3.Project(p, id, transform, vp);
      if (s.z <= 0 || s.z >= 1) continue;
      const dist = Vector3.Distance(camPos, p);
      const drawn = (Math.max(m.radius, m.height * 0.5) * ppu1) / Math.max(dist, 1e-3);
      const reach = Math.max(slop, drawn * 0.8);
      const d = Math.hypot(s.x - px, s.y - py);
      if (d > reach) continue;
      if (d <= drawn * 0.8 && s.z < topDepth) {
        topDepth = s.z;
        top = target;
      }
      const score = d / reach;
      if (score < bestScore) {
        bestScore = score;
        best = target;
      }
    }
    return top ?? best;
  };

  const casters = (): AbstractMesh[] => {
    const out: AbstractMesh[] = [...batchMeshes, ...castleMeshes.values(), ...extraCasters];
    if (cairnMesh) out.push(cairnMesh);
    if (sailMesh) out.push(sailMesh);
    if (wheelMesh) out.push(wheelMesh);
    // (never a mesh disposed under us — a miniature's, a rebuilt batch's: a
    // shadow generator would draw it dead)
    return out.filter((m) => !m.isDisposed());
  };

  const api0: Places = {
    list,
    casters,
    at,
    byId: (id) => byId.get(id),
    labels(onStackClick) {
      const out: PlaceLabelSpec[] = [];
      for (const p of list) {
        if (p.host) continue;
        // (a landmark in its point is named under the point's name, not beside it)
        if (p.pointOf) continue;
        const stack = [...p.stack, ...(p.held ?? [])].filter((s) => s.type !== 'Kit');
        out.push({
          id: p.id,
          text: p.name,
          x: p.x,
          // (a town's name over its roofs, not its spire's tip)
          y: p.ground + (p.type === 'Settlement' || p.type === 'Village' ? Math.min(p.height, 2.6) : p.height) + 0.5,
          z: p.z,
          rank: p.rank,
          // the model as a click picks it (the stack hangs clear of it)
          body: { radius: Math.max(p.radius, p.height * 0.5), y: p.ground + p.height * 0.4 },
          style: p.rank <= 1 ? 'place' : 'minor',
          maxRadius: p.rank <= 1 ? undefined : p.rank === 2 ? 150 : p.rank === 3 ? 90 : 60,
          stack: stack.length
            ? stack.map((s) => ({ id: s.id, text: s.type === 'Structure' || s.type === 'Toll House' ? s.name : `${s.name}`, onClick: () => onStackClick(s) }))
            : undefined,
        });
      }
      return out;
    },
    addCounty(county) {
      // The overworld's tokens stay (one merged mesh); what the county adds
      // is what the overworld cannot know: its wilderness structures, and
      // any member not drawn yet. A cairn already standing for a point stays.
      const before = batchMeshes.length;
      const cairnsBefore = cairnMesh;
      buildSet(county.members, true, `c${setNo++}`);
      if (batchMeshes.length > before || cairnMesh !== cairnsBefore) {
        rebuildSpinners();
        api0.onChanged?.();
      }
    },
    castles: castleList,
    setCastleAlpha(id, alpha) {
      castleAlpha.set(id, Math.max(0, Math.min(1, alpha)));
      applyAlpha(id);
    },
    ready: Promise.all(pending).then(() => undefined),
    onChanged: null,
    stats: {
      draws: () => batchMeshes.length + glowMeshes.length + castleMeshes.size + castleGlows.size + (cairnMesh ? 1 : 0) + (sailMesh ? 1 : 0) + (wheelMesh ? 1 : 0) + [...minis.values()].reduce((a, m) => a + m.meshes.length, 0),
      verts: () => batchMeshes.reduce((a, m) => a + m.getTotalVertices(), 0) + (cairnMesh?.getTotalVertices() ?? 0),
      get places() {
        return list.length;
      },
      get stacked() {
        return stacked;
      },
      miniatures: pending.length,
    },
    benchList() {
      return list
        .filter((p) => !p.host)
        .map((p) => ({ name: p.name, kind: p.kind, x: p.x, y: p.ground + p.height * 0.4, z: p.z }));
    },
    dispose() {
      disposed = true;
      scene.onBeforeRenderObservable.remove(tick);
      for (const m of [...batchMeshes, ...glowMeshes, ...castleMeshes.values()]) m.dispose();
      cairnMesh?.dispose();
      for (const m of castleGlows.values()) m.dispose();
      sailMesh?.dispose();
      wheelMesh?.dispose();
      for (const mini of minis.values()) mini.dispose();
      extraCasters.length = 0;
      mat.dispose();
      glowMat.dispose();
    },
  };
  return api0;
}
