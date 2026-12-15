import {
  Color3,
  Material,
  Matrix,
  Mesh,
  MeshBuilder,
  Scene,
  StandardMaterial,
  VertexBuffer,
  VertexData,
} from '@babylonjs/core';
import { PALETTE, flatMat } from './palette';
import { roadWidth } from './settlementLand';
import { ARCH_HIDDEN, WX, archAlpha, archLayerOf, type ArchWeather } from './archSurface';
import {
  BRIDGE_DECK_TOP, FULL_MOAT, LEAT, MOAT, WEIR, type MoatShape, bridgeDeckAt, buildMoatWater, moatLevel, moatSdf, moatShape, moatStreamArc,
} from './castleMoat';
import { KEEP_ENTRANCE_KEY, castleDoorSeed, castleDoorWeights, pickDoorStyle } from './castleDoors';
import type { GroundDisc, GroundRect } from './settlementGround';
import { ROOF, ROOF_TINTS, WALL, WALL_TINTS, settlementKit, type RoofStyle, type WallStyle } from './settlementKit';
import {
  STONE,
  createArchDoor,
  createArchRing,
  createBatterPrism,
  createDoor,
  createDrum,
  createEavedCone,
  createFlag,
  createGateArch,
  createGateVault,
  createRoofPyramid,
  createTympanum,
  createWindow,
  frontWinding,
} from './settlementMeshes';
import {
  CastleWindows,
  GROUP_ROUND,
  groupPiece,
  resolveWindow,
  windowArchOf,
  windowLayout,
  windowLit,
  type GroupPiece,
  type ResolvedWindow,
  type WindowArch,
  type WindowLightRec,
  type WindowRecord,
} from './castleWindows';
import { type ClassedWindows, type OutdoorLight, installClassedWindowGlow } from './settlementGlow';
import type { CastleStyle, KeepWindow, LayoutBuilding, MassingBlock, SettlementLayout } from '../net/BackendAPI';
import type { ArmsSpec } from '../ui/heraldry/index';
import { addCloudShadow } from './cloudShadow';
import { HeraldryAtlas } from './heraldryCanvas';
import { nightSalt, worldDateKey, worldMinute } from '../core/timeBus';
import { type RiverBridge, STONE_DECK_OVER_CROWN, riverDeckAt } from '../world/wild/fromSettlement';
import { buildPalisade, hoardRing, hoardRun, type TimberPut } from './timberWorks';
import { addRubbleAccent, buildBurntPlot, buildCastleWallStage, buildConstructionPlot, buildFallenPlot, clampStage, type StageBuckets } from './constructionStages';

/**
 * THE SETTLEMENT'S BUILT FABRIC — every house, hall, church, curtain wall,
 * tower, gatehouse and keep in the settlement tier, as thin instances of a
 * couple of dozen unit sources.
 *
 * Moved out of SettlementTier.build() with the look overhaul, and rebuilt:
 * the old tier drew a house as one tinted box under one prism, a castle as
 * boxes under a single row of merlons. Here a house stands on a stone
 * plinth, its walls read as daub-and-timber or stone or boards by district
 * and wealth, its roof is two real slabs with eaves and a ridge at a pitch
 * that belongs to its material, and its windows and door sit ON its walls.
 * A castle's walls are battered and walked and crenellated on the outside,
 * its towers corbelled and capped, its gatehouse a passage between turrets,
 * and the keep's door is seated in whichever face of the keep it is nearest.
 *
 * LAWS (each one is a bug somebody already met):
 *
 * - Picking. The building menu keys on `pick.pickedMesh === bodySource`
 *   (SettlementTier). bodySource is the ONE pickable mesh here and it still
 *   carries every building's walls; every other source is isPickable = false,
 *   or a stray trim standing proud of a facade silently eats "Enter".
 *   bodySlots / bodyLotIndex are pushed exactly once per body instance.
 * - Vertex buffers. WebGPU allows 8 per pipeline; a thin-instanced source
 *   with a colour binds 7 (position, normal, 4 matrix columns, colour) and a
 *   drum with its UVs 8. Nothing here may add a per-instance buffer — the
 *   texture coordinates are analytic (archSurface.ts). WebGL2 would draw a
 *   ninth buffer and hide the blackout; the bench's --engine auto run will
 *   not.
 * - Shadows. Only big silhouettes cast (see `casters`); every caster is a
 *   draw per cascade and micro-geometry (windows, doors, batters) would buy
 *   nothing a person can see.
 * - Draw calls. One source per material and shape; everything repeated is a
 *   thin instance, and an unused source is disabled, not left drawing zero.
 *
 * A CASTLE'S LOOK comes from the Keep lot's `style` (backend
 * db/castle_style.py, attached at serve time): its walling (ashlar, squared
 * rubble, random rubble, or a limewash over any of them), its regional stone,
 * the dressed stone of its quoins, window surrounds, string courses, plinths
 * and arch rings, its roofs and cones, its weathering (the wall material's
 * `weather`, with each instance's class in its alpha — archSurface.ts) and
 * the realm's colours on its flags. No `style` (an older backend) builds
 * exactly the castle that stood before: ashlar in the plan's tint, no
 * dressings, no weather, no flags.
 */

type V3 = [number, number, number];
type RGB = readonly [number, number, number];
type StagedLot = LayoutBuilding & { build_stage?: number; work_condition?: number; work_key?: string };
type StagedLayout = SettlementLayout & {
  curtain_level?: number; walls_build_stage?: number; walls_condition?: number;
  town_castle?: NonNullable<SettlementLayout['town_castle']> & { curtain_level?: number; walls_build_stage?: number; walls_condition?: number };
};

const DEG = Math.PI / 180;

/**
 * Fallback for a castle served no style (an older backend, or a style without
 * tower_form; see keepMassing). A keep's tower served as a regular polygon of
 * TWELVE or more sides (backend keep_dims `sides`) is drawn FACETED — the
 * N-sided prism the storey views stand, corner for corner — when true, or as
 * the smooth 20-sided drum at its grown circumradius when false. An eight-sided
 * tower (a curtain's) is always faceted: at eight sides a drum is not the
 * shape the rooms make.
 */
export const KEEP_TOWER_FACETED = true;

/**
 * ABOVE THE ROOMS (the user chooses). A keep block served its plan's floors
 * stands as tall as the plan's exterior says (backend keep_dims: heights are
 * grow-only, never cut to the rooms), and a range's rooms often stop two
 * storeys short of its wall head. 'blank': above the deck over its top
 * storey the wall is plain stone — only the plan's own windows anywhere.
 * 'rolled': the ladder of storeys (courses every 3.4 m, a rolled bay of
 * windows in the plan windows' dressing) goes on up it, as the whole wall
 * was dressed before the plan's windows were served. No storey view ever
 * shows that height (their walls stop at the rooms'), so neither contradicts
 * them; only the massing views draw it.
 */
export const KEEP_UPPER_STOREYS: 'blank' | 'rolled' = 'rolled';

/** A turned keep block's mouldings are laid in its own frame, this far over
 *  the keep's own: two sets that cannot cut one another must not share a
 *  plane where they cross. */
const TURNED_LEDGE_LIFT = 0.012;

/** A grown round tower stands this much (times its key modulo 3) off the
 *  ground its neighbour stands on: two that meet (a gatehouse's twin drums,
 *  grown to the storeys' faces) must not share a walk's or a batter's plane. */
const ROUND_TOWER_LIFT = 0.012;

/** A round or polygon tower's walk over its shaft's top H: the parapet ring
 *  from H + 0.4, 0.95 tall (drumTower; backend keep_dims DRUM_WALK). */
const DRUM_WALK = 0.4 + 0.95;

/** The castle's loops that no plan serves — a curtain's, a template
 *  gatehouse's, a drum tower's rolled rings — as castleWindows slits of the
 *  sizes they always stood at (a sill and a head over a notional floor the
 *  caller puts under the old centre line). */
const LOOP_CURTAIN: WindowRecord = { kind: 'slit', w: 0.18, sill: 0.8, head: 2.0 };
const LOOP_GATE: WindowRecord = { kind: 'slit', w: 0.2, sill: 0.8, head: 1.9 };
const LOOP_DRUM: WindowRecord = { kind: 'slit', w: 0.18, sill: 0.8, head: 1.95 };
/** A rolled keep's lights (the storeys above a plan's rooms, a keep served no
 *  plan): single lights of the plan's own vocabulary, never the casement. */
const ROLLED_LIGHT: WindowRecord = { kind: 'single' };
const ROLLED_LOOP: WindowRecord = { kind: 'slit' };
/** The middle of a record's opening over its floor (a rolled window is laid
 *  by its centre line). */
const midOf = (r: ResolvedWindow) => (r.sill + r.head) / 2;

/**
 * A plan keep's served window with the castle facades v3 fields (backend
 * db/castle_windows.py's groups, db/keep_dims.py's facade fill) — local
 * until net/BackendAPI's KeepWindow carries them. The storey views read
 * none of them.
 */
type FacadeWindow = KeepWindow & {
  /** Its window GROUP (a stable id), its place in it and the group's size —
   *  null / 0 / 1 alone: consecutive windows of one room, drawn outside as
   *  ONE piece (castleWindows addGroup). */
  group?: string | null;
  group_i?: number | null;
  group_n?: number | null;
  /** A facade-fill light (the Keep lot's `facade_windows`): ON the grown
   *  face (`off` 0), with no room behind it. */
  fill?: boolean;
};
/** The Keep lot's FACADE FILL (backend keep_dims `facade_windows`): lights
 *  on the bands no room lights — above the rooms' deck, a block's void —
 *  shaped as a served window. null when the backend serves none. */
const facadeWindowsOf = (slot: LayoutBuilding): FacadeWindow[] | null => {
  const fw = (slot as LayoutBuilding & { facade_windows?: unknown }).facade_windows;
  return Array.isArray(fw) ? (fw as FacadeWindow[]) : null;
};

/** One of the Keep lot's OUTDOOR LIGHTS (backend keep_dims
 *  served_outdoor_lights — castle_plan.outdoor_light_spots, the very spots
 *  the furnisher stands the courts', walks' and gate passages' fittings on):
 *  PLAN frame (x, y), as the windows; `z` its storey, `fy` that storey's
 *  floor over grade; its flame `kind`, fitting `name`, room, schedule class
 *  and rank; `yaw` its facing (a wall-hung torch), null for a fire. */
interface ServedOutdoorLight {
  x: number;
  y: number;
  z: number;
  fy: number | null;
  kind: string;
  name: string;
  room: string;
  cls: string;
  idx: number;
  yaw: number | null;
}
const outdoorLightsOf = (slot: LayoutBuilding): ServedOutdoorLight[] => {
  const ol = (slot as LayoutBuilding & { outdoor_lights?: unknown }).outdoor_lights;
  return Array.isArray(ol)
    ? (ol as ServedOutdoorLight[]).filter((o) => o && Number.isFinite(o.x) && Number.isFinite(o.y))
    : [];
};

/** The iron of the outdoor lights (render/flames.ts burns in it): forged
 *  iron, and a coal bed the ember glow lies on after dark. */
const IRON: RGB = [0.15, 0.15, 0.16];
const IRON_LIT: RGB = [0.2, 0.19, 0.18];
const COALS: RGB = [0.11, 0.075, 0.06];
const TORCH_WOOD: RGB = [0.3, 0.22, 0.15];

const UP: V3 = [0, 1, 0];

const cross = (a: V3, b: V3): V3 => [
  a[1] * b[2] - a[2] * b[1],
  a[2] * b[0] - a[0] * b[2],
  a[0] * b[1] - a[1] * b[0],
];
const scaleV = (a: V3, s: number): V3 => [a[0] * s, a[1] * s, a[2] * s];
const addV = (a: V3, b: V3): V3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const normV = (a: V3): V3 => {
  const l = Math.hypot(a[0], a[1], a[2]) || 1;
  return [a[0] / l, a[1] / l, a[2] / l];
};

/**
 * A block's string course laid FACE BY FACE round what `blocked` says stands
 * in its way (a plan window rising through the floor line): null when
 * nothing does (the course is its one ring box, as ever); else the strips —
 * the ±X faces' running full length round the corners, the ±Z faces' between
 * them — as boxes in the block's frame (centre, size along x and z), each
 * 0.16 deep (0.11 proud, 0.05 into the body, the ring box's own proud).
 */
function courseGaps(
  ox: number, oz: number, W: number, L: number, blocked: (lx: number, lz: number) => boolean,
): { x: number; z: number; w: number; l: number }[] | null {
  const STEP = 0.1;
  const out: { x: number; z: number; w: number; l: number }[] = [];
  let any = false;
  const runs = (lo: number, hi: number, at: (a: number) => boolean): [number, number][] => {
    const spans: [number, number][] = [];
    let start: number | null = lo;
    for (let a = lo + STEP / 2; a < hi; a += STEP) {
      const b = at(a);
      if (b) any = true;
      if (b && start !== null) {
        if (a - STEP / 2 - start > 0.05) spans.push([start, a - STEP / 2]);
        start = null;
      } else if (!b && start === null) {
        start = a - STEP / 2;
      }
    }
    if (start !== null && hi - start > 0.05) spans.push([start, hi]);
    return spans;
  };
  for (const s of [-1, 1]) {
    // ±X: along z, round the corners
    for (const [a0, a1] of runs(oz - L / 2 - 0.11, oz + L / 2 + 0.11, (a) => blocked(ox + s * W / 2, a))) {
      out.push({ x: ox + s * (W / 2 + 0.03), z: (a0 + a1) / 2, w: 0.16, l: a1 - a0 });
    }
    // ±Z: along x, between the ±X strips
    for (const [a0, a1] of runs(ox - W / 2 + 0.05, ox + W / 2 - 0.05, (a) => blocked(a, oz + s * L / 2))) {
      out.push({ x: (a0 + a1) / 2, z: oz + s * (L / 2 + 0.03), w: a1 - a0, l: 0.16 });
    }
  }
  return any ? out : null;
}

export const hash01 = (x: number, z: number) => {
  const n = Math.sin(x * 12.9898 + z * 78.233) * 43758.5453;
  return n - Math.floor(n);
};

/** A building's own frame: origin at its lot centre, local X and Z turned
 *  by its yaw (the same convention as Quaternion.FromEulerAngles(0, yaw, 0),
 *  which the old tier composed with). */
class Frame {
  readonly c: number;
  readonly s: number;
  readonly ex: V3;
  readonly ez: V3;
  constructor(
    readonly x: number,
    readonly z: number,
    readonly yaw: number,
  ) {
    this.c = Math.cos(yaw);
    this.s = Math.sin(yaw);
    this.ex = [this.c, 0, -this.s];
    this.ez = [this.s, 0, this.c];
  }
  at(lx: number, lz: number): [number, number] {
    return [this.x + lx * this.c + lz * this.s, this.z - lx * this.s + lz * this.c];
  }
  dir(lx: number, ly: number, lz: number): V3 {
    return [lx * this.c + lz * this.s, ly, -lx * this.s + lz * this.c];
  }
  toLocal(wx: number, wz: number): [number, number] {
    const dx = wx - this.x;
    const dz = wz - this.z;
    return [dx * this.c - dz * this.s, dx * this.s + dz * this.c];
  }
}

/** One thin-instanced source and its buffers. */
class Bucket {
  readonly mats: number[] = [];
  readonly cols: number[] = [];
  constructor(
    readonly mesh: Mesh,
    private readonly colored: boolean,
  ) {
    mesh.isPickable = false;
  }
  /** Push an instance from its axes (ax, ay; az = ax x ay so it is never a
   *  mirror), per-axis sizes and centre. */
  put(ax: V3, ay: V3, sx: number, sy: number, sz: number, p: V3, col?: readonly number[]): void {
    const az = cross(ax, ay);
    this.mats.push(
      ax[0] * sx, ax[1] * sx, ax[2] * sx, 0,
      ay[0] * sy, ay[1] * sy, ay[2] * sy, 0,
      az[0] * sz, az[1] * sz, az[2] * sz, 0,
      p[0], p[1], p[2], 1,
    );
    if (this.colored) {
      const c = col ?? [1, 1, 1, 1];
      this.cols.push(c[0], c[1], c[2], c[3] ?? 1);
    }
  }
  pushMatrix(m: Matrix, col?: readonly number[]): void {
    m.copyToArray(this.mats, this.mats.length);
    if (this.colored) {
      const c = col ?? [1, 1, 1, 1];
      this.cols.push(c[0], c[1], c[2], c[3] ?? 1);
    }
  }
  /** Push the 16 floats of an instance matrix already laid out as `put`
   *  lays one (render/castleDress.ts's emitters write them). */
  pushArray(src: readonly number[], o: number, col?: readonly number[]): void {
    for (let i = 0; i < 16; i++) this.mats.push(src[o + i]);
    if (this.colored) {
      const c = col ?? [1, 1, 1, 1];
      this.cols.push(c[0], c[1], c[2], c[3] ?? 1);
    }
  }
  get count(): number {
    return this.mats.length / 16;
  }
  commit(): void {
    if (this.mats.length === 0) {
      this.mesh.setEnabled(false);
      return;
    }
    this.mesh.thinInstanceSetBuffer('matrix', new Float32Array(this.mats), 16);
    if (this.colored) this.mesh.thinInstanceSetBuffer('color', new Float32Array(this.cols), 4);
  }
}

export interface StructureInput {
  scene: Scene;
  layout: SettlementLayout;
  /** payload.doors: structure id or `lot:<i>` -> [x, z]. */
  doors: Record<string, [number, number]>;
  groundAt: (x: number, z: number) => number;
  /** payload.settlement.type — 'Village' and its kin build humbler. */
  settlementType: string;
  /** Build only these of the Keep lot's massing blocks (by index in its
   *  `massing`); every block still counts for the keys, the doors and the
   *  faces the others stand against, so a kept block comes out exactly as it
   *  does in the whole keep. The interior tier stands a keep's roomless
   *  porches and gates this way (render/keepShell.ts). Absent: all. */
  keepBlocks?: (index: number) => boolean;
  /** (Phase S) Cut the keep's blocks at this WORLD height: the interior
   *  tier's storey views draw what lies under the floor on show as the
   *  exterior. Honoured by keepBlock, drumTower, polyTower and keepMassing's
   *  windows and flag only: a body stops 2 cm under it and wears a flat dark
   *  section cap; nothing above it (courses within 0.25 m, parapets, roofs,
   *  flags, banners, windows reaching past it) is drawn; a door's or gate's
   *  arch straddling it is fitted under it, or dropped. Absent: whole. */
  keepCutTop?: number;
  /** (Phase S) Box blocks NOT kept (keepBlocks) that another shell draws
   *  beside this one: their plinth, courses and crown ledges are recorded,
   *  never laid, so this shell's ledges stop at theirs as in the whole keep
   *  (no coplanar ledges across two shells shown together). Absent: none. */
  keepLedgeMask?: (index: number) => boolean;
  /** (bugs-1124 L4) The interior tier's STANDING blocks (render/keepShell.ts
   *  `pierceGates`): a gate block is built PIERCED (cheek piers either side
   *  of its arch, a lintel over it, a vault through it), not a solid box
   *  with its arch painted on the outer face, whose back face filled the
   *  room's own doorway from inside. Never with keepCutTop. Absent: solid,
   *  as the settlement tier and the roof view draw it. */
  keepPierceGates?: boolean;
  /** Lots not to build (every other lot is built exactly as it would be —
   *  its index still keys its looks). The interior tier's castle backdrop
   *  (castleBackdrop.ts) skips the building it is drawing from inside. */
  skipLot?: (slot: LayoutBuilding, idx: number) => boolean;
  /** Draw the castle's OUTDOOR LIGHTS' iron (the room-lighting epic): the
   *  keep's served `outdoor_lights` (its courts' braziers, its walks' and
   *  roofs' fires), a cresset on every open tower top, torches at the gates
   *  — and hand them back as `lights` for the tier's flames
   *  (settlementGlow.installOutdoorLights). The settlement tier's own; a
   *  view that burns no flames (the interior's backdrop and shell) leaves it
   *  off and draws exactly what it drew before. */
  outdoorLights?: boolean;
  /** The castle stands on its REAL ground (PLAN_T T2): `groundAt` is the
   *  served benched heightmap, so each block stands on the ground under it,
   *  the curtain steps, the moat's water is at its served level and every
   *  foundation reaches the ground. Set ONLY by the settlement tier
   *  (castleMoat.servedBenches(layout) and a served terrain); the keep
   *  interior's backdrop, its shell and the county miniature stand on a flat
   *  `groundAt` and leave it off, drawing what they drew before (C1, branch
   *  reviews 11-16: a served `grade` floated the water there). */
  benched?: boolean;
  /** The dug ground with no bridge deck on it (the tier's heightfield), for
   *  a bridge's piers and abutments on real ground. Absent: `groundAt`. */
  floorAt?: (x: number, z: number) => number;
  /** The tier lays the moat's water itself, after the ground (castle grounds
   *  on the open-country renderer, PLAN_WILD W2: wild's still water). */
  noMoatWater?: boolean;
  /** (PLAN_CT2 T5a) A town's river bridges on the open-country ground (fromSettlement.townCrossings): the moat's
   *  bridge as a river span, its deck at the served height at either end, its stone down to the channel's bed
   *  (`floorAt`); `sh` the river's stroke, for which end stands on a bank. */
  riverBridges?: { sh: MoatShape; b: RiverBridge }[];
  /** (PLAN_CT2 C1) A town castle leat's sluice and its culverts' mouths (fromSettlement.townLeats' LeatWork). */
  leatWorks?: { kind: 'sluice' | 'culvert'; x: number; z: number; ux: number; uz: number; w: number; level: number; step: number; top: number }[];
  /** (estates-int5) Buildings another builder draws (an estate's mill house: wild's landmark) that answer a click as a
   *  lot does: an invisible body each, its lot index past the layout's. */
  pickOnly?: LayoutBuilding[];
  /** Epic 2.5: optional fort/keep heraldic arms override (falls back to keepLot.style.banner.arms). */
  keepArms?: ArmsSpec | null;
}

export interface StructureOutput {
  bodySource: Mesh;
  bodySlots: LayoutBuilding[];
  bodyLotIndex: number[];
  winGlowMats: number[];
  casters: Mesh[];
  receivers: Mesh[];
  /** What stands ON the ground — every house body, keep block and
   *  gatehouse, every curtain's battered foot, every tower's — read back from
   *  the instances themselves, so the ground's contact shade and the
   *  dressing's clearances can never drift from what was built. */
  footprints: { rects: GroundRect[]; discs: GroundDisc[] };
  /** Market squares: open ground the ground shader paves. */
  plazas: GroundRect[];
  /** The castle's outdoor lights (inp.outdoorLights), world space: the fire
   *  in each iron drawn here. Empty otherwise. */
  lights: OutdoorLight[];
  /** The castle's windows, and the rules its ROOM windows were lit by
   *  (WindowDress.lightRule indexes this list): what a relight reads as the
   *  clock passes a room's bedtime (settlementGlow.installWindowSchedule). */
  castleWindows: CastleWindows | null;
  windowRules: WindowLightRec[];
  /** Every roof raised over an ordinary lot (a house, a shop, an
   *  outbuilding, a church's nave and transept): where its smoke comes out
   *  (settlementLife.ts — the town's hearths). Read back, never drawn. */
  hearths: Hearth[];
  /** A lot drawn taller than its hearths say (a town's watchtower: its merlons or its caphouse's cap), by lot
   *  index: where a label over it stands. Read back, never drawn. */
  lotTops: Map<number, number>;
  /** Every ordinary town lot's drawn front door, where a trade's sign may
   *  hang beside it (render/townSigns.ts). Read back, never drawn. */
  signSpots: SignSpot[];
  /** Every door as DRAWN (a house's, a keep's, a gate's arch): where a castle's ways end (PLAN_WILD W5). */
  drawnDoors: DrawnDoor[];
  /** A castle revetment's drawn stone, its inner and outer edges (x1, z1, x2, z2): a walk does not cross one. */
  revetEdges: [number, number, number, number][];
  /** Where a road or a bridge opened a revetment (the gap's middle on its line): a walk crosses there. */
  revetGaps: [number, number][];
  /** (ct2-water) From a castle bridge's end (or the ditch's lip past it) on to the door it stops short of, over solid
   *  bank: laid in the town's setts by the ground (settlementLand.layLandField), never a timber deck. */
  landingWays: LandingWay[];
}

/** (ct2-water) A paved way (x1, z1) to (x2, z2), `w` wide. */
export interface LandingWay {
  x1: number;
  z1: number;
  x2: number;
  z2: number;
  w: number;
}

/** A drawn door, world space: `x, z` the outer edge of its sill (a keep's outermost step), `nx, nz` its face's
 *  outward normal; `main` the keep's own door (its great entrance), not every gate's arch. */
export interface DrawnDoor {
  lot: number;
  x: number;
  z: number;
  nx: number;
  nz: number;
  main: boolean;
  /** (PLAN_CT2 D1) The opening's width (a door's apron: settlementDressing/settlementLife keep props out of it). */
  w?: number;
}

/** A drawn front door on its wall, world space (render/townSigns.ts). */
export interface SignSpot {
  /** The lot (index in layout.buildings). */
  lot: number;
  /** The door's middle ON the wall's face, and the face's outward normal
   *  and its along direction (unit, xz). */
  x: number;
  z: number;
  nx: number;
  nz: number;
  ax: number;
  az: number;
  /** The door's place along the face from the face's middle, and the
   *  face's half length (metres, along `ax`). */
  along: number;
  half: number;
  /** Half the drawn door's width. */
  doorHalf: number;
  ground: number;
  storeys: number;
  storeyH: number;
  /** The upper storey oversails this face (a jetty, 0.4 m). */
  jettied: boolean;
  wallTop: number;
}

/** One roof's smoke vent, world space. Most houses of 1066 had no chimney:
 *  their smoke found its way out along the ridge or through the thatch. */
export interface Hearth {
  /** The lot (index in layout.buildings). */
  lot: number;
  /** 0 none (the ridge breathes), 1 a house chimney, 2 a forge's. */
  chimney: number;
  /** The chimney's mouth when it has one, else the ridge's middle (a
   *  pyramid's apex). */
  x: number;
  y: number;
  z: number;
  /** The ridge's direction (unit, xz) and length; 0 for a pyramid. */
  rx: number;
  rz: number;
  len: number;
  /** The eaves' height (the wall top, world y). */
  eaves: number;
  thatch: boolean;
}

const isGrand = (n: string) =>
  /keep|hall|manor|palace|cathedral|temple|guildhall|academy|mosque|synagogue|hof\b|ovoo/i.test(n);
const isBarnLike = (n: string) =>
  /stable|granary|storehouse|barn|mill|kennel|apiary|charcoal|woodcutter|warehouse|byre|shed/i.test(n);

/** Pick from a weighted table with a 0..1 roll. */
function pickW<T>(roll: number, table: [T, number][]): T {
  const total = table.reduce((a, [, w]) => a + w, 0);
  let acc = 0;
  for (const [v, w] of table) {
    acc += w / total;
    if (roll < acc) return v;
  }
  return table[table.length - 1][0];
}

const tintOf = (list: readonly RGB[], roll: number): RGB => list[Math.min(list.length - 1, Math.floor(roll * list.length))];
const mulRGB = (a: RGB, k: number): RGB => [a[0] * k, a[1] * k, a[2] * k];
const colOf = (t: RGB, layer: number, wx: number = WX.NONE): number[] => [t[0], t[1], t[2], archAlpha(layer, wx)];

/** The wood of a flagpole or a banner's bracket. */
const POLE: RGB = [0.34, 0.27, 0.2];

const ROOF_BY_NAME: Record<string, RoofStyle> = {
  slate: ROOF.SLATE, tile: ROOF.TILE, shingle: ROOF.SHINGLE, thatch: ROOF.THATCH,
  // Lead is laid like slate and reads as a pale grey sheet at castle range.
  lead: ROOF.SLATE,
};

/** How the castle is dressed, resolved once from its style. Exported for
 *  the interior tier, which dresses a keep's outer walls (render/shellSkin.ts)
 *  and its wall walks' merlons from the same resolution. */
export interface CastleLook {
  styled: boolean;
  /** The walling layer: ASHLAR, RUBBLE, ROUGH, or RENDER when limewashed. */
  wall: WallStyle;
  wallTint: RGB;
  /** The dressed stone: quoins, surrounds, courses, plinths, arch rings. */
  dress: WallStyle;
  dressTint: RGB;
  /** The unwashed walling stone (outbuildings, a limewashed keep's plinth). */
  stone: RGB;
  quoins: boolean;
  surrounds: boolean;
  courses: boolean;
  roof: RoofStyle;
  roofTint: RGB;
  cone: RoofStyle;
  coneTint: RGB;
  weather: ArchWeather | null;
  banner: { field: RGB; charge: RGB; arms?: ArmsSpec | null } | null;
}

const hasArms = (a?: ArmsSpec | null): a is ArmsSpec => !!a?.field?.t?.length;

/** Scene-scoped heraldry atlas & material for castle flags/banners, disposed with the scene. */
const flagAtlases = new WeakMap<Scene, { atlas: HeraldryAtlas; mat: StandardMaterial }>();
function flagHeraldryOf(scene: Scene): { atlas: HeraldryAtlas; mat: StandardMaterial } {
  let entry = flagAtlases.get(scene);
  if (entry) return entry;
  const atlas = new HeraldryAtlas(scene, 'heraldryAtlas:castleFlags');
  const mat = new StandardMaterial('mat:kit:flagArms', scene);
  mat.diffuseColor = Color3.White();
  mat.specularColor = Color3.Black();
  mat.ambientColor = Color3.White();
  mat.diffuseTexture = atlas.texture;
  mat.transparencyMode = Material.MATERIAL_OPAQUE;
  mat.maxSimultaneousLights = 8;
  addCloudShadow(mat, { outdoorOnly: true });
  entry = { atlas, mat };
  flagAtlases.set(scene, entry);
  scene.onDisposeObservable.addOnce(() => {
    flagAtlases.delete(scene);
    atlas.dispose();
  });
  return entry;
}

const rgbOf = (v: unknown, fallback: RGB): RGB =>
  Array.isArray(v) && v.length >= 3 && v.every((x) => typeof x === 'number' && Number.isFinite(x))
    ? [v[0], v[1], v[2]]
    : fallback;

/** A castle's look from its style, or — no style — exactly the old castle. */
export function castleLook(keepLot: LayoutBuilding | undefined): CastleLook {
  const castleTintRaw = keepLot?.tint ?? [1, 1, 1];
  const oldStone: RGB = [
    Math.min(0.95, 0.76 * castleTintRaw[0]),
    Math.min(0.95, 0.72 * castleTintRaw[1]),
    Math.min(0.95, 0.63 * castleTintRaw[2]),
  ];
  const seed = keepLot ? hash01(keepLot.x * 0.37, keepLot.z * 0.71) : 0.5;
  const oldRoof: RoofStyle = seed < 0.6 ? ROOF.SLATE : ROOF.TILE;
  const oldCone: RoofStyle = hash01(seed * 13, 3) < 0.55 ? ROOF.TILE : ROOF.SLATE;
  const st: CastleStyle | undefined = keepLot?.style;
  if (!st || typeof st !== 'object') {
    return {
      styled: false,
      wall: WALL.ASHLAR,
      wallTint: oldStone,
      dress: WALL.ASHLAR,
      dressTint: oldStone,
      stone: oldStone,
      quoins: false,
      surrounds: false,
      courses: true,
      roof: oldRoof,
      roofTint: oldRoof === ROOF.SLATE ? [0.34, 0.345, 0.35] : [0.6, 0.36, 0.26],
      cone: oldCone,
      coneTint: oldCone === ROOF.TILE ? [0.66, 0.3, 0.2] : ROOF_TINTS[ROOF.SLATE][0],
      weather: null,
      banner: null,
    };
  }
  const stone = rgbOf(st.stone_tint, oldStone);
  const dressTint = rgbOf(st.dressing_tint, stone);
  const rough = st.masonry === 'rough_rubble';
  const masonry: WallStyle = st.masonry === 'ashlar' ? WALL.ASHLAR : rough ? WALL.ROUGH : WALL.RUBBLE;
  const washed = !!st.limewash;
  const roof = ROOF_BY_NAME[st.roof] ?? oldRoof;
  const cone = ROOF_BY_NAME[st.cone] ?? oldCone;
  const w = st.weathering;
  const clamp01 = (x: unknown) => (typeof x === 'number' && Number.isFinite(x) ? Math.max(0, Math.min(1, x)) : 0);
  return {
    styled: true,
    wall: washed ? WALL.RENDER : masonry,
    wallTint: washed ? rgbOf(st.limewash_tint, [0.88, 0.86, 0.8]) : stone,
    // Random rubble has next to no dressed stone: what little there is (a
    // plinth, the arch rings) is its own walling.
    dress: rough ? WALL.ROUGH : WALL.ASHLAR,
    dressTint: rough ? stone : dressTint,
    stone,
    // Ashlar corners ARE dressed stone already: quoins only show on rubble.
    quoins: masonry === WALL.RUBBLE || (washed && masonry !== WALL.ROUGH),
    surrounds: st.dressing === 'full' || (washed && !rough),
    courses: !rough,
    roof,
    roofTint: rgbOf(st.roof_tint, ROOF_TINTS[roof][0]),
    cone,
    coneTint: rgbOf(st.cone_tint, ROOF_TINTS[cone][0]),
    weather: w ? { streaks: clamp01(w.streaks), damp: clamp01(w.damp), moss: clamp01(w.moss) } : null,
    // The realm's MAP colours, as dyed cloth: a shade down from the map's
    // paint, which is tuned to glow over the terrain.
    banner: st.banner
      ? {
          field: mulRGB(rgbOf(st.banner.field, [0.75, 0.29, 0.27]), 0.85),
          charge: mulRGB(rgbOf(st.banner.charge, [0.9, 0.89, 0.84]), 0.85),
          arms: hasArms(st.banner.arms) ? st.banner.arms : null,
        }
      : null,
  };
}

// ---------------------------------------------------------------------------

export function buildSettlementStructures(inp: StructureInput): StructureOutput {
  const steps = buildSettlementStructuresSteps(inp);
  for (;;) {
    const r = steps.next();
    if (r.done) return r.value;
  }
}

/** buildSettlementStructures a lot at a time (12-02, "an in-play stall is a bug"): a town's backdrop round a house
 *  (castleBackdrop) spreads it over frames, collecting each step's meshes as it runs. Every other caller drains it at
 *  once through buildSettlementStructures, as ever: what is built is the same, only when. */
export function* buildSettlementStructuresSteps(inp: StructureInput): Generator<void, StructureOutput> {
  const { scene, layout, groundAt } = inp;
  const sl = layout as StagedLayout;
  const curtainLevel = Math.max(1, Math.min(3, Math.round(sl.town_castle?.curtain_level ?? sl.curtain_level ?? 1)));
  const wallsBuildStage = sl.town_castle?.walls_build_stage ?? sl.walls_build_stage;
  const wallsCond = sl.town_castle?.walls_condition ?? sl.walls_condition;
  const [wallsDecay, wallsRuined] = [wallsCond != null && wallsCond < 40, wallsCond != null && wallsCond <= 0];
  const wallMul = wallsRuined ? 0.72 : wallsDecay ? 0.84 : 1;
  const kit = settlementKit(scene);
  const isCastle = layout.kind === 'castle_grounds';
  // (PLAN_CT2 T6b) A TOWN carrying its castle (fromSettlement.withTownCastle): the keep and the outbuildings are lots
  // tagged `fort_lot`, drawn by the castle's own paths below; every town lot is the town's as ever.
  const townCastle = !isCastle && !!layout.town_castle;
  const castleSlot = (slot: LayoutBuilding): boolean => isCastle || (townCastle && !!slot.fort_lot);
  // A castle on its REAL ground (PLAN_T T2): each building stands on its own
  // served bench, the curtain on the natural ground between them. Only the
  // caller knows its ground is that (StructureInput.benched).
  const benched = inp.benched === true;
  // (E6 review: an estate's lots are all its castle's, built as a castle's - never a village's humbler storeys and roofs)
  const estate = layout.kind === 'estate';
  const ruralLand = !estate && (/village|hamlet|farm|croft/i.test(inp.settlementType) || (!isCastle && layout.buildings.length < 60));
  // (PLAN_CT2 W1) under siege the castle's curtain and towers hang their timber HOARDINGS (timberWorks), a tower's on
  // its field side: away from the keep
  const besieged = (isCastle || townCastle) && layout.besieged === true;
  const fieldSide = (x: number, z: number) => {
    const dx = x - (keepLot?.x ?? x); // (keepLot: the castle's look, below - read only once a tower is drawn)
    const dz = z - (keepLot?.z ?? z);
    const d = Math.hypot(dx, dz);
    return (ox: number, oz: number) => d < 3 || (ox * dx + oz * dz) / d > -0.35;
  };

  // --- sources --------------------------------------------------------------
  const bodySource = MeshBuilder.CreateBox('buildings', { size: 1 }, scene);
  bodySource.material = kit.wallMat;
  const body = new Bucket(bodySource, true);
  bodySource.isPickable = true; // THE one pickable building mesh
  const bodySlots: LayoutBuilding[] = [];
  const bodyLotIndex: number[] = [];

  const mk = (m: Mesh, mat: StandardMaterial, colored = true) => {
    m.material = mat;
    return new Bucket(m, colored);
  };
  const trim = mk(MeshBuilder.CreateBox('kit:trim', { size: 1 }, scene), kit.wallMat);
  const tymp = mk(createTympanum(scene, 'kit:tympanum'), kit.wallMat);
  const batter = mk(createBatterPrism(scene, 'kit:batter'), kit.wallMat);
  const drum = mk(createDrum(scene, 'kit:drums', 20), kit.wallMat);
  const drumBatter = mk(createDrum(scene, 'kit:drumBatter', 20, 0.86), kit.wallMat);
  const slab = mk(MeshBuilder.CreateBox('kit:roofSlabs', { size: 1 }, scene), kit.roofMat);
  const pyramid = mk(createRoofPyramid(scene, 'kit:roofPyramids'), kit.roofMat);
  const cone = mk(createEavedCone(scene, 'kit:roofCones', 24), kit.roofMat);
  const windows = mk(createWindow(scene, 'kit:windows'), kit.detailMat, false);
  const doorsB = mk(createDoor(scene, 'kit:doors'), kit.detailMat, false);
  const archDoors = mk(createArchDoor(scene, 'kit:archDoors'), kit.detailMat, false);
  const gateArches = mk(createGateArch(scene, 'kit:gateArches'), kit.detailMat, false);
  // Their dressed-stone rings: one source, tinted per instance (a castle's
  // dressing stone; STONE in a town, as the rings always were).
  const archRings = mk(createArchRing(scene, 'kit:archRings'), kit.detailMat, true);
  // A castle's POINTED great door and its ring (render/castleDoors.ts: the
  // keep's entrance takes its head from the castle's door weights).
  const archDoorsPointed = mk(createArchDoor(scene, 'kit:archDoorsPointed', 'pointed'), kit.detailMat, false);
  const archRingsPointed = mk(createArchRing(scene, 'kit:archRingsPointed', 'pointed'), kit.detailMat, true);
  const gateArchesPointed = mk(createGateArch(scene, 'kit:gateArchesPointed', 'pointed'), kit.detailMat, false);
  // (bugs-1124 L4) a pierced gate's vault (inp.keepPierceGates), tinted per instance as the rings
  const gateVaults = mk(createGateVault(scene, 'kit:gateVaults'), kit.detailMat, true);
  const gateVaultsPointed = mk(createGateVault(scene, 'kit:gateVaultsPointed', 'pointed'), kit.detailMat, true);
  // A castle's flags: the cloth and its charge, the realm's colours.
  const flagField = mk(createFlag(scene, 'kit:flagField', 'field'), kit.detailMat, true);
  const flagCharge = mk(createFlag(scene, 'kit:flagCharge', 'charge'), kit.detailMat, true);
  // The outdoor lights' iron (inp.outdoorLights): brazier bowls and legs,
  // cresset baskets and poles, torch brackets — untextured, tinted per
  // piece, as the arch rings are. Empty (and disabled) everywhere else.
  const ironBox = mk(MeshBuilder.CreateBox('kit:ironBox', { size: 1 }, scene), kit.detailMat, true);
  const ironDrum = mk(createDrum(scene, 'kit:ironDrum', 10), kit.detailMat, true);
  const timberPut: TimberPut = (roof, ax, ay, sx, sy, sz, p, col) => (roof ? slab : trim).put(ax, ay, sx, sy, sz, p, col);
  // (Phase S) THE CUT (inp.keepCutTop): the section caps' own flat,
  // untextured sources (no uv buffer, no ArchSurfacePlugin: the WebGPU
  // vertex-buffer cap), made only for a cut view — a box, a smooth drum, an
  // N-sided prism (flat shaded as polyTower's, its top one flat face) —
  // tinted per block at the cutaway caps' 0.35 of its stone. They take no
  // shadow (the whole keep's hidden shell casts on LAYER_SHADOW_ONLY from
  // above it: every cap would lie in its shade, a hole) and cast none.
  const cutTop = inp.keepCutTop;
  const CUT_GAP = 0.02;
  const capSrc = new Map<number, Bucket>();
  const capOf = (n: number): Bucket => {
    let b = capSrc.get(n);
    if (!b) {
      const m = n === 0 ? MeshBuilder.CreateBox('kit:cutCaps', { size: 1 }, scene) : createDrum(scene, `kit:cutCaps${n}`, n);
      if (n > 0 && n < 20) m.convertToFlatShadedMesh();
      m.removeVerticesData(VertexBuffer.UVKind);
      m.material = (scene.getMaterialByName('mat:keepcut:cap') as StandardMaterial | null) ?? flatMat(scene, 'mat:keepcut:cap', Color3.White());
      capSrc.set(n, (b = new Bucket(m, true)));
    }
    return b;
  };
  /** A body of height `h` from `base`, cut: the height it stands to (h when
   *  the cut is over it). */
  const cutH = (base: number, h: number): number => (cutTop === undefined ? h : Math.min(h, cutTop - CUT_GAP - base));
  /** Its section cap on its body's top `bodyTop` (the cut less CUT_GAP, or a
   *  walk-topped body's own top under its walk's floor): 2 cm, a centimetre
   *  inside its faces, its top a hair under the cut (staggered by key: two
   *  blocks' caps never share a plane, nor storey L's floor). `n`: 0 a box,
   *  else the drum's sides. */
  const cutCap = (n: number, ax: V3, sx: number, sz: number, wx: number, bodyTop: number, wz: number, tint: RGB, key: number) => {
    const top = bodyTop + CUT_GAP - 0.002 * (1 + (Math.abs(Math.round(key)) % 4));
    capOf(n).put(ax, UP, sx - 0.02, CUT_GAP, sz - 0.02, [wx, top - CUT_GAP / 2, wz], [...mulRGB(tint, 0.35), 1]);
  };
  /** An arch `h` tall (its ring standing ~18% over it) from `base`, under
   *  the cut: its height, fitted lower if need be, or null (dropped) under
   *  `min`. */
  const archUnderCut = (base: number, h: number, min: number): number | null => {
    if (cutTop === undefined) return h;
    const room = (cutTop - CUT_GAP - base) / 1.18;
    return room >= h ? h : room >= min ? room : null;
  };

  // Dressing kept from the old tier as it was (later stages restyle these).
  const flat = (m: Mesh, name: string, c: Color3) => {
    m.material = flatMat(scene, name, c);
    return new Bucket(m, false);
  };
  const blades = flat(MeshBuilder.CreateBox('millBlades', { width: 1, height: 0.16, depth: 0.05 }, scene), 'mat:millBlades', PALETTE.woodDark);
  const spires = flat(
    MeshBuilder.CreateCylinder('spires', { diameterTop: 0, diameterBottom: 1, height: 1, tessellation: 8 }, scene),
    'mat:spires',
    PALETTE.goldBright,
  );
  const domes = flat(MeshBuilder.CreateSphere('faithDomes', { diameter: 1, segments: 12 }, scene), 'mat:faithDomes', PALETTE.goldBright);
  // The market's stalls, a castle's garden beds, the trees and the yard
  // clutter are the dressing's (settlementDressing.ts); a well is built from
  // the kit below. A moat's water is render/castleMoat.ts's, laid below.

  const winGlowMats: number[] = [];
  // WP-TOWNLIGHTS: the windows of a town's (or a village's) churches and
  // alehouses keep their own hours, not the nightly dice — a church's glow
  // faintly all night (the sanctuary lamp within: `sacred`), an alehouse's
  // burn warm until it shuts (`late`). The settlement tier's own
  // (inp.outdoorLights), never a castle's; settlementGlow draws them.
  const townWindows = !!inp.outdoorLights && !isCastle && !estate;
  const sacredGlowMats: number[] = [];
  const lateGlowMats: number[] = [];
  const plazas: GroundRect[] = [];
  const hearths: Hearth[] = [];
  const signSpots: SignSpot[] = [];
  const drawnDoors: DrawnDoor[] = [];
  /** (PLAN_CT2 D1) Where a castle bridge's deck may run on to: a keep door's outermost step, a gate's arch on its face,
   *  world space, its floor's height `y` and the opening's width `w`. */
  const landings: { x: number; z: number; nx: number; nz: number; y: number; w: number }[] = [];
  /** (ct2-water) The ways on from a castle bridge's end to its door over solid bank, in setts (StructureOutput). */
  const landingWays: LandingWay[] = [];
  /** Record a drawn door: (px, pz) on its face in frame f, normal (nx, nz), its sill reaching `out` metres; `w` its
   *  width; `land` (a castle's door or arch: its floor's height, and where a deck meets it, metres out) a landing. */
  const drawnDoor = (lot: number, f: Frame, px: number, pz: number, nx: number, nz: number, out: number, main: boolean,
    w?: number, land?: { y: number; out: number }) => {
    const N = normV(f.dir(nx, 0, nz));
    const [x, z] = f.at(px + nx * out, pz + nz * out);
    drawnDoors.push({ lot, x, z, nx: N[0], nz: N[2], main, w });
    if (land && w !== undefined) {
      const [lx, lz] = f.at(px + nx * land.out, pz + nz * land.out);
      landings.push({ x: lx, z: lz, nx: N[0], nz: N[2], y: land.y, w });
    }
  };

  // --- small instance helpers ---------------------------------------------
  /** An upright box in a frame: local centre (lx, lz), world y centre. */
  const boxIn = (b: Bucket, f: Frame, lx: number, y: number, lz: number, sx: number, sy: number, sz: number, col?: readonly number[]) => {
    const [wx, wz] = f.at(lx, lz);
    b.put(f.ex, UP, sx, sy, sz, [wx, y, wz], col);
  };
  /** THE FOUNDATION ON ITS LOW SIDE (C3, PLAN_T R2 "the client draws it
   *  from the bench height minus the ground"): on real ground (benched) a
   *  plinth or a tower's batter whose foot `bottom` stands over the lowest
   *  ground under its footprint (a box sx x sz at local lx, lz of frame `f`,
   *  or with no frame a drum or prism of width sx at world lx, lz, turned to
   *  `ax`) gets masonry down to that ground less 0.2 m, in its own stone, in
   *  bucket `b` (straight: a box, the tower's drum, the prism's own source).
   *  Off real ground nothing: the ground there is level under every lot. */
  const footing = (
    b: Bucket, f: Frame | null, lx: number, lz: number, sx: number, sz: number, bottom: number, col: readonly number[],
    ax: V3 = [1, 0, 0],
  ) => {
    if (!benched) return;
    const round = f === null;
    let lo = groundAt(...(round ? [lx, lz] as const : f.at(lx, lz)));
    for (let k = 0; k < 16; k++) {
      if (round) {
        const a = (k * Math.PI) / 8;
        lo = Math.min(lo, groundAt(lx + Math.cos(a) * sx / 2, lz + Math.sin(a) * sx / 2));
      } else {
        // the rim, 5 a side
        const t = (k % 4) / 4 - 0.5;
        const [u, v] = [[t, -0.5], [0.5, t], [-t, 0.5], [-0.5, -t]][k >> 2];
        lo = Math.min(lo, groundAt(...f.at(lx + u * sx, lz + v * sz)));
      }
    }
    const foot = lo - 0.2;
    if (foot > bottom - 0.02) return;
    const top = bottom + 0.1; // (into the piece above: no seam)
    if (f === null) b.put(ax, UP, sx, top - foot, sx, [lx, (top + foot) / 2, lz], col);
    else boxIn(b, f, lx, (top + foot) / 2, lz, sx, top - foot, sz, col);
  };
  /** A detail (window, door, arch) on a face: local face point, outward
   *  normal (local, horizontal), bottom-or-centre y, width and height. */
  const onFace = (b: Bucket, f: Frame, lx: number, lz: number, nx: number, nz: number, y: number, w: number, h: number) => {
    const N = normV(f.dir(nx, 0, nz));
    const ax = cross(UP, N); // so that ax x UP = N, the detail's +Z
    const [wx, wz] = f.at(lx, lz);
    b.put(ax, UP, w, h, 1, [wx, y, wz]);
  };
  /** The dressed-stone ring of an arch door or a gate on a face (placed as
   *  onFace places the opening itself), `depth` metres deep. */
  const ringOnFace = (f: Frame, lx: number, lz: number, nx: number, nz: number, y: number, w: number, h: number, depth: number, tint: RGB) => {
    const N = normV(f.dir(nx, 0, nz));
    const ax = cross(UP, N);
    const [wx, wz] = f.at(lx, lz);
    archRings.put(ax, UP, w, h, depth, [wx, y, wz], [tint[0], tint[1], tint[2], 1]);
  };
  /** The stone an arch ring is cut from: a styled castle's dressing, else
   *  the STONE the rings were always built in. The ring is untextured, so the
   *  dressing is taken down to what the textured ashlar averages out at. */
  const ringTint = (): RGB => ((isCastle || townCastle) && look.styled ?mulRGB(look.dressTint, 0.8) : STONE);
  const glowOnFace = (f: Frame, lx: number, lz: number, nx: number, nz: number, y: number, w: number, h: number, into: number[] = winGlowMats) => {
    const N = normV(f.dir(nx, 0, nz));
    const ax = cross(UP, N);
    const [wx, wz] = f.at(lx + nx * 0.04, lz + nz * 0.04);
    const az = cross(ax, UP);
    into.push(
      ax[0] * w, ax[1] * w, ax[2] * w, 0,
      0, h, 0, 0,
      az[0] * 0.03, az[1] * 0.03, az[2] * 0.03, 0,
      wx, y, wz, 1,
    );
  };

  // --- the castle's look ------------------------------------------------------
  const keepLot = isCastle || townCastle ? layout.buildings.find((b) => b.name === 'Keep' && castleSlot(b)) : undefined;
  const look = castleLook(keepLot);
  // Textured heraldic flag/banner sources (7 vertex buffers: pos+nrm+uv+4 mats <= WebGPU 8-buffer cap).
  const rawArms = look.banner?.arms ?? inp.keepArms ?? null;
  const bannerArms = hasArms(rawArms) ? rawArms : null;
  let flagArmsFly: Bucket | null = null;
  let flagArmsHang: Bucket | null = null;
  if (bannerArms) {
    const { atlas, mat } = flagHeraldryOf(scene);
    const uvRect = atlas.uvRect(atlas.slotOf(bannerArms, 'banner', { folds: true, border: false }));
    flagArmsFly = mk(createFlag(scene, 'kit:flagArmsFly', 'field', { uvRect }), mat, false);
    flagArmsHang = mk(createFlag(scene, 'kit:flagArmsHang', 'field', { uvRect, vertical: true }), mat, false);
  }
  const castleRoof = look.roof;
  const castleRoofTint = look.roofTint;
  const coneStyle = look.cone;
  const coneTint = look.coneTint;
  // TOWER TOPS (player, 2026-10-18: "when there are a lot of towers, not all
  // of them need the huge roof; some can simply be stone flat"). Whether a
  // tower wears its cone is a DESIGN of the castle, not a coin per tower: the
  // castle's seed picks which CLASSES of tower are capped — its great tower,
  // its outer (corner) towers, its gate's flankers, its interval towers — and
  // every tower of a class answers alike, so a gate's pair and a curtain's
  // mirrored corners always match. Some castles cap everything, most cap
  // their great tower and one class more, a few leave every top flat. A pure
  // hash of the KEEP LOT (never an rng draw): its footprint and its stone,
  // which every view of the castle is handed alike — the layout's own seed
  // is not (the interior tier's keep shell builds from a stand-in layout).
  type TowerClass = 'great' | 'outer' | 'gate' | 'inner';
  const castleKey = (() => {
    const k = layout.buildings.find((b) => b.name === 'Keep');
    if (!k) return (Math.abs(Math.floor(Number(layout.seed) || 0)) % 99991) + 1;
    const st = k.style && typeof k.style === 'object' ? k.style.stone_tint : null;
    const v = k.w * 7.31 + k.l * 3.17 + (st ? st[0] * 101 + st[1] * 211 + st[2] * 307 : 0);
    return (Math.abs(Math.floor(v * 1000)) % 99991) + 1;
  })();
  const topDesign = ((): Record<TowerClass, boolean> => {
    const h = hash01(castleKey * 0.173, 9.31);
    if (h < 0.2) return { great: true, outer: true, gate: true, inner: true };
    if (h < 0.45) return { great: true, outer: true, gate: true, inner: false };
    if (h < 0.6) return { great: true, outer: false, gate: true, inner: false };
    if (h < 0.72) return { great: true, outer: false, gate: false, inner: true };
    if (h < 0.88) return { great: true, outer: false, gate: false, inner: false };
    return { great: false, outer: false, gate: false, inner: false };
  })();
  /** Does a tower of this class wear a cone? */
  const conedTop = (cls: TowerClass): boolean => topDesign[cls];
  /** Does a FLAT top of this class fly a flag on a short pole from its walk?
   *  The great tower always; the corners and the gate by the castle's seed. */
  const flatFlag = (cls: TowerClass): boolean =>
    cls === 'great' || (cls !== 'inner' && hash01(castleKey * 0.291, cls === 'gate' ? 4.7 : 5.3) < 0.6);
  const jit =(k: number) => 0.95 + hash01(k * 1.7, k * 0.3 + 2) * 0.1;
  /** The walling of piece `k` (every castle piece's own small shade). */
  const stoneJit = (k: number): RGB => mulRGB(look.wallTint, jit(k));
  /** The dressed stone of a piece whose walling is `tint` (piece `k`).
   *  Unstyled it is that walling darkened by `dark`, exactly as the old castle
   *  trimmed itself; styled, the dressing stone. */
  const dressCol = (tint: RGB, k: number, dark: number, wx: number = WX.NONE): number[] =>
    look.styled ? colOf(mulRGB(look.dressTint, jit(k)), look.dress, wx) : colOf(mulRGB(tint, dark), WALL.ASHLAR);
  /** Weathering classes only where a castle has weather to show. */
  const wxOf = (cls: number): number => (look.weather ? cls : WX.NONE);

  // --- the castle's windows (render/castleWindows.ts) -------------------------
  // Every window of the keep, its curtain and its towers — the plan's served
  // list and every rolled light and loop — in the one vocabulary the storey
  // views share: arched lights in dressed reveals, glazed by the plan, their
  // glass the glow after dark. The town's houses keep the casement (`windows`).
  const winArch: WindowArch = windowArchOf(keepLot?.style);
  const night = nightSalt();
  const towerFaceted: boolean = keepLot?.style?.tower_form ? keepLot.style.tower_form === 'faceted' : KEEP_TOWER_FACETED;
  const groupRound: 'frame' | 'arcade' = keepLot?.style?.group_round === 'frame' ? 'frame' : keepLot?.style?.group_round === 'arcade' ? 'arcade' : GROUP_ROUND;
  // Made on the first window (a town makes none).
  const castleWins: { set: CastleWindows | null } = { set: null };
  const cwin = (): CastleWindows => (castleWins.set ??= new CastleWindows(scene, { name: 'kit:win', stoneMat: kit.detailMat }));
  /** A window's dressed stone: the castle's dressing where it dresses its
   *  windows, else its walling. Untextured (the kit's detail material), so
   *  taken down to what the textured stone averages out at, as the arch rings
   *  are (ringTint); piece `key`'s own small shade. */
  const winStone = (key: number): RGB => {
    if (!look.styled) return mulRGB(stoneJit(key), 0.82);
    return mulRGB(look.surrounds ? look.dressTint : look.wallTint, 0.8 * jit(key));
  };
  /** One castle window on a face of frame f: the opening's centre ON the face
   *  (frame-local), the face's outward normal (local), its storey floor. */
  const castleWindow = (
    f: Frame, lx: number, lz: number, nx: number, nz: number, floorY: number,
    win: ResolvedWindow, key: number, lit: boolean, shadeKey: number, embed?: number, lightRule = -1,
  ) => {
    // (Phase S) a window reaching past the cut is not drawn: whole or not at all
    if (cutTop !== undefined && floorY + windowLayout(win, winArch).top > cutTop - CUT_GAP) return;
    const N = normV(f.dir(nx, 0, nz));
    const [wx, wz] = f.at(lx, lz);
    cwin().add(wx, wz, N[0], N[2], floorY, win, winArch, {
      stone: winStone(key),
      lit,
      glassShade: 0.94 + hash01(shadeKey * 0.91 + 3.3, key * 0.37 + 1.9) * 0.12,
      embed,
      lightRule,
    });
  };
  /** A window GROUP as one piece (castleWindows addGroup) on a face of frame
   *  f: its first window's opening centre ON the face (frame-local), the
   *  face's outward normal (local) and its storey floor; each member's
   *  `along` the face from that point and its own stone and shade keys (its
   *  glass keeps the shade it had alone); the piece's stone key and its one
   *  lit roll; its `maxTop` (over the floor) and `room` along the face
   *  (castleWindows groupPiece). false: the piece could not stand and
   *  nothing was drawn. */
  const castleGroup = (
    f: Frame, lx: number, lz: number, nx: number, nz: number, floorY: number,
    members: { along: number; win: ResolvedWindow; key: number; shadeKey: number }[], key: number, lit: boolean, maxTop: number,
    room: { lo?: number; hi?: number }, lightRule = -1, embed?: number,
  ): boolean => {
    const N = normV(f.dir(nx, 0, nz));
    const [wx, wz] = f.at(lx, lz);
    const glass = members.map((m) => ({
      along: m.along,
      win: m.win,
      glassShade: 0.94 + hash01(m.shadeKey * 0.91 + 3.3, m.key * 0.37 + 1.9) * 0.12,
    }));
    return cwin().addGroup(wx, wz, N[0], N[2], floorY, glass, winArch, { stone: winStone(key), lit, roundStyle: groupRound, lightRule, embed }, maxTop, room) !== null;
  };
  /** WINDOWS FOLLOW THE ROOMS (the room-lighting epic): the clock a room
   *  window is lit by at build (castleWindows.windowLit), and the rules its
   *  lit state was read from — one per distinct (class, rank, lamp) — so a
   *  relight can read them again as the clock moves (StructureOutput
   *  windowRules; settlementGlow.installWindowSchedule). */
  const winDate = worldDateKey();
  const winMinute = worldMinute();
  const windowRules: WindowLightRec[] = [];
  const ruleIds = new Map<string, number>();
  const lightRuleOf = (rec: WindowLightRec): number => {
    if (typeof rec.light_cls !== 'string' || !rec.light_cls) return -1;
    const k = `${rec.light_cls}|${rec.light_idx ?? 0}|${rec.light_name ?? ''}`;
    let id = ruleIds.get(k);
    if (id === undefined) {
      id = windowRules.length;
      windowRules.push({ light_cls: rec.light_cls, light_idx: rec.light_idx ?? 0, light_name: rec.light_name ?? null });
      ruleIds.set(k, id);
    }
    return id;
  };

  // --- the outdoor lights' iron (the room-lighting epic, WP-OUT) --------------
  // The user: "currently the only light source outside are the lit windows
  // and the moon? I think we need to add braziers and such outdoors,
  // especially in the courtyards, towers, etc." The FIRES are
  // settlementGlow's (one FlameField, lit by each light's schedule); what is
  // drawn here is the iron they burn in, small and plain, so a castle by day
  // shows its braziers and cressets and nothing else of them.
  const lights: OutdoorLight[] = [];
  /** An iron piece's instance colour (the detail material: plain albedo). */
  const ironCol = (c: RGB): number[] => [c[0], c[1], c[2], 1];
  /** A brazier standing at (x, y, z): three legs, a bowl, its coals; the
   *  fire's base at the coals (~1 m up). */
  const ironBrazier = (id: string, x: number, y: number, z: number, cls: string, idx: number, name: string, floorY: number) => {
    for (let k = 0; k < 3; k++) {
      const a = (k / 3) * Math.PI * 2 + 0.5;
      ironBox.put([1, 0, 0], UP, 0.055, 0.8, 0.055, [x + Math.cos(a) * 0.22, y + 0.4, z + Math.sin(a) * 0.22], ironCol(IRON));
    }
    ironDrum.put([1, 0, 0], UP, 0.34, 0.06, 0.34, [x, y + 0.45, z], ironCol(IRON));
    ironDrum.put([1, 0, 0], UP, 0.7, 0.24, 0.7, [x, y + 0.86, z], ironCol(IRON_LIT));
    ironDrum.put([1, 0, 0], UP, 0.6, 0.03, 0.6, [x, y + 0.975, z], ironCol(COALS));
    lights.push({ id, x, y: y + 0.98, z, kind: 'brazier', cls, idx, name, floorY });
  };
  /** A cresset on a pole standing at (x, y, z): the fire's base in its
   *  basket, ~1.8 m up. */
  const ironCresset = (id: string, x: number, y: number, z: number, cls: string, idx: number, name: string, floorY: number, lit = true) => {
    ironDrum.put([1, 0, 0], UP, 0.26, 0.08, 0.26, [x, y + 0.04, z], ironCol(IRON));
    ironBox.put([1, 0, 0], UP, 0.07, 1.55, 0.07, [x, y + 0.78, z], ironCol(IRON));
    ironDrum.put([1, 0, 0], UP, 0.44, 0.3, 0.44, [x, y + 1.66, z], ironCol(IRON_LIT));
    ironDrum.put([1, 0, 0], UP, 0.36, 0.03, 0.36, [x, y + 1.795, z], ironCol(COALS));
    if (lit) lights.push({ id, x, y: y + 1.8, z, kind: 'cresset', cls, idx, name, floorY });
  };
  /** A torch in an iron bracket on a wall: (x, z) ON the wall's face, (nx,
   *  nz) its outward normal (world, unit), `y` the bracket's height; the
   *  flame's base at the torch's head, a splash on the wall behind it. */
  const torchBracket = (id: string, x: number, y: number, z: number, nx: number, nz: number, cls: string, idx: number, name: string, floorY: number, lit = true) => {
    const N: V3 = [nx, 0, nz];
    const along = cross(UP, N);
    const out = 0.24;
    ironBox.put(along, UP, 0.2, 0.22, 0.04, [x + nx * 0.02, y, z + nz * 0.02], ironCol(IRON));
    ironBox.put(along, UP, 0.05, 0.05, out, [x + nx * (out / 2), y, z + nz * (out / 2)], ironCol(IRON));
    ironDrum.put([1, 0, 0], UP, 0.12, 0.05, 0.12, [x + nx * out, y, z + nz * out], ironCol(IRON));
    ironBox.put(along, UP, 0.055, 0.55, 0.055, [x + nx * out, y + 0.08, z + nz * out], ironCol(TORCH_WOOD));
    ironDrum.put([1, 0, 0], UP, 0.1, 0.14, 0.1, [x + nx * out, y + 0.38, z + nz * out], ironCol(COALS));
    if (lit) lights.push({
      id, x: x + nx * out, y: y + 0.43, z: z + nz * out, kind: 'torch', cls, idx, name, floorY,
      wall: { nx, nz, d: out, mounted: true },
    });
  };
  kit.wallSurface.weather = look.weather ?? { streaks: 0, damp: 0, moss: 0 };
  // (an estate's castle stands off its map's middle: a wall faces away from its keep, E6 review)
  const grounds = layout.kind === 'estate' && keepLot ? { cx: keepLot.x, cz: keepLot.z } : { cx: layout.size / 2, cz: layout.size / 2 };
  // One wind for every flag in the scene.
  const windA = keepLot ? hash01(keepLot.x * 0.13 + 4, keepLot.z * 0.29) * Math.PI * 2 : 0;
  const wind: V3 = [Math.cos(windA), 0, Math.sin(windA)];

  /** A pole on a finial or a roof, and a flag at its head. */
  const flagPole = (wx: number, base: number, wz: number, poleH: number, len: number) => {
    if (!look.banner && !flagArmsFly) return;
    trim.put([1, 0, 0], UP, 0.1, poleH, 0.1, [wx, base + poleH / 2, wz], colOf(POLE, WALL.BOARD));
    const hoist: V3 = [wx, base + poleH - len * 0.3, wz];
    if (flagArmsFly) {
      flagArmsFly.put(wind, UP, len, len * 0.56, len, hoist);
    } else if (look.banner) {
      flagField.put(wind, UP, len, len * 0.56, len, hoist, [...look.banner.field, 1]);
      flagCharge.put(wind, UP, len, len * 0.56, len, hoist, [...look.banner.charge, 1]);
    }
  };
  /** A flat tower top's flag: a short pole stepped in the walk at (wx, wz)
   *  (`walk` its height), on a tower `d` across. */
  const flatTopFlag = (wx: number, walk: number, wz: number, d: number) =>
    flagPole(wx, walk, wz, 3.2 + d * 0.1, Math.min(2.8, Math.max(1.2, d * 0.32)));
  /** A banner hung flat on a wall face, its swallow tail down: `top` is where
   *  its bracket is fixed, (nx, nz) the face's outward normal in frame f. */
  const hangBanner = (f: Frame, lx: number, lz: number, nx: number, nz: number, top: number, drop: number, width: number) => {
    if (!look.banner && !flagArmsHang) return;
    const N = normV(f.dir(nx, 0, nz));
    const along = cross(UP, N);
    const [wx, wz] = f.at(lx + nx * 0.16, lz + nz * 0.16);
    const down: V3 = [0, -1, 0];
    if (flagArmsHang) {
      flagArmsHang.put(down, along, drop, width, 0.35, [wx, top, wz]);
    } else if (look.banner) {
      flagField.put(down, along, drop, width, 0.35, [wx, top, wz], [...look.banner.field, 1]);
      flagCharge.put(down, along, drop, width, 0.35, [wx, top, wz], [...look.banner.charge, 1]);
    }
    const [bx, bz] = f.at(lx + nx * 0.12, lz + nz * 0.12);
    trim.put(along, UP, width + 0.3, 0.12, 0.12, [bx, top + 0.02, bz], colOf(POLE, WALL.BOARD));
  };

  // ===========================================================================
  // CRENELLATION
  // ===========================================================================

  /** (Phase S, keepLedgeMask) see `ledgesIn`. */
  let ledgeDry = false;

  /** A trim box laid by frame-local centre and sizes (see `ledgesIn`). */
  type LedgeFn = (lx: number, y: number, lz: number, w: number, h: number, l: number, col: readonly number[]) => void;

  /**
   * LEDGES — the mouldings each block of a keep wears round its own rect: the
   * plinth, the string courses, the eaves course, the corbel band. Every
   * block's ledge at a given height is laid at the SAME height, so where two
   * blocks meet (a tower at a range's corner, a porch on a range) their
   * ledges overlapped at the re-entrant corners with coplanar tops, bottoms
   * and ends — two surfaces taking turns to win the depth test, a flicker in
   * every corner of every keep seen close (zfight bench, 2026-09-23).
   *
   * So the ledges of one frame are laid through here: a ledge is CUT to the
   * ledges already laid at its height (a rectangle minus rectangles, up to
   * four pieces each) and never drawn through them. The union — the stone a
   * player sees — is unchanged; the second block's ledge simply stops where
   * the first's begins. Ledges at different heights never share a plane and
   * are left alone. All of a keep's blocks share one frame (keepMassing), so
   * every rect here is axis-aligned in it. (Phase S, keepLedgeMask) While
   * `ledgeDry` is set, a ledge is recorded, not laid: a block another shell
   * draws, so this shell's ledges stop at its.
   */
  const ledgesIn = (f: Frame): LedgeFn => {
    type R = { x0: number; x1: number; z0: number; z1: number };
    const laid = new Map<string, R[]>();
    const cut = (p: R, q: R): R[] => {
      if (q.x0 >= p.x1 || q.x1 <= p.x0 || q.z0 >= p.z1 || q.z1 <= p.z0) return [p];
      const out: R[] = [];
      if (q.x0 > p.x0) out.push({ x0: p.x0, x1: q.x0, z0: p.z0, z1: p.z1 });
      if (q.x1 < p.x1) out.push({ x0: q.x1, x1: p.x1, z0: p.z0, z1: p.z1 });
      const x0 = Math.max(p.x0, q.x0);
      const x1 = Math.min(p.x1, q.x1);
      if (q.z0 > p.z0) out.push({ x0, x1, z0: p.z0, z1: q.z0 });
      if (q.z1 < p.z1) out.push({ x0, x1, z0: q.z1, z1: p.z1 });
      return out;
    };
    return (lx, y, lz, w, h, l, col) => {
      const key = `${Math.round(y * 1000)}:${Math.round(h * 1000)}`;
      const list = laid.get(key) ?? [];
      const r: R = { x0: lx - w / 2, x1: lx + w / 2, z0: lz - l / 2, z1: lz + l / 2 };
      let pieces = [r];
      for (const q of list) pieces = pieces.flatMap((p) => cut(p, q));
      for (const p of ledgeDry ? [] : pieces) {
        // A sliver under 5 mm is left out rather than drawn as a hair of stone.
        if (p.x1 - p.x0 < 0.005 || p.z1 - p.z0 < 0.005) continue;
        boxIn(trim, f, (p.x0 + p.x1) / 2, y, (p.z0 + p.z1) / 2, p.x1 - p.x0, h, p.z1 - p.z0, col);
      }
      list.push(r);
      laid.set(key, list);
    };
  };

  /**
   * Parapet and merlons round a rectangular top (a frame-local rect), or
   * along chosen edges of it. Edge order: +X, -X, +Z, -Z. `band` adds the
   * corbel course the parapet stands out on; `ledge` lays those courses (a
   * keep's shared `ledgesIn`, so two blocks of one height do not overlap).
   */
  const crenellate = (
    f: Frame, lcx: number, lcz: number, W: number, L: number, yTop: number,
    edges: [boolean, boolean, boolean, boolean], tint: RGB, band: boolean, key: number, ledge?: LedgeFn,
  ) => {
    const col = colOf(tint, look.wall, wxOf(WX.HIGH));
    const pad = band ? 0.32 : 0;
    const Wb = W + pad * 2;
    const Lb = L + pad * 2;
    // The walk: the corbel course's top, a centimetre over the body's own top
    // (which it hides), or the body's top where there is no course. The
    // parapet stands ON it: its outer face, flush with the course's, starts
    // where the course's ends — the two used to share that face's lowest
    // centimetre, a flickering line along every corbelled parapet's foot.
    const walk = band ? yTop + 0.01 : yTop;
    if (band) {
      const lay: LedgeFn = ledge ?? ((lx, y, lz, w, h, l, c) => boxIn(trim, f, lx, y, lz, w, h, l, c));
      // the corbel course the parapet stands out on: dressed stone
      lay(lcx, yTop - 0.2, lcz, Wb, 0.42, Lb, dressCol(tint, key, 0.9, wxOf(WX.HIGH)));
      lay(lcx, yTop - 0.52, lcz, W + pad, 0.24, L + pad, dressCol(tint, key, 0.86, wxOf(WX.HIGH)));
    }
    const pt = 0.45; // parapet thickness
    const ph = 0.55; // parapet height above the walk
    const mh = 0.72; // merlon height above the parapet
    const run = (along: 'x' | 'z', off: number, len: number) => {
      if (len < 0.6) return;
      const lx = along === 'x' ? lcx : lcx + off;
      const lz = along === 'x' ? lcz + off : lcz;
      boxIn(trim, f, lx, walk + ph / 2, lz, along === 'x' ? len : pt, ph, along === 'x' ? pt : len, col);
      const n = Math.max(2, Math.floor(len / 1.45));
      for (let i = 0; i < n; i++) {
        const t = ((i + 0.5) / n - 0.5) * (len - 0.5);
        const mx = along === 'x' ? lcx + t : lx;
        const mz = along === 'x' ? lz : lcz + t;
        boxIn(trim, f, mx, walk + ph + mh / 2, mz, along === 'x' ? 0.78 : pt, mh, along === 'x' ? pt : 0.78, col);
      }
    };
    if (edges[0]) run('z', Wb / 2 - pt / 2, Lb);
    if (edges[1]) run('z', -Wb / 2 + pt / 2, Lb);
    if (edges[2]) run('x', Lb / 2 - pt / 2, Wb - (edges[0] ? pt : 0) - (edges[1] ? pt : 0));
    if (edges[3]) run('x', -Lb / 2 + pt / 2, Wb - (edges[0] ? pt : 0) - (edges[1] ? pt : 0));
    void key;
  };

  /** A round tower: battered foot, drum, corbelled parapet with merlons,
   *  and (optionally) an eaved cone with a gilt finial. Arrow slits in two
   *  rings. None of it is pickable. */
  const drumTower = (
    wx: number, wz: number, d: number, ground: number, H: number,
    opts: { roof: boolean; flag?: boolean; slits?: boolean; key: number; dLook?: number; lift?: number; skip?: (x: number, z: number) => boolean; wall?: boolean },
  ) => {
    // (keepMassing: a grown tower's lift off its neighbour, and the merlons
    // it lays not inside another tower)
    ground += opts.lift ?? 0;
    const tint = opts.wall && wallMul < 1 ? mulRGB(stoneJit(opts.key), wallMul) : stoneJit(opts.key);
    const col = colOf(tint, look.wall, wxOf(WX.FOOT));
    const colHigh = colOf(tint, look.wall, wxOf(WX.HIGH));
    const colDark = colOf(mulRGB(tint, 0.9), look.wall, wxOf(WX.FOOT));
    // (Phase S) the batter from the WHOLE height (it keeps its shape storey
    // to storey), under the cut
    const bH = cutH(ground, Math.min(2.8, H * 0.24));
    drumBatter.put([1, 0, 0], UP, d * 1.16, bH + 0.4, d * 1.16, [wx, ground + bH / 2 - 0.2, wz], colDark);
    footing(drum, null, wx, wz, d * 1.16, 0, ground - 0.4, colDark);
    if (opts.slits !== false) {
      const rows = H > 12 ? 3 : 2;
      const per = d > 6 ? 5 : 4;
      const loop = resolveWindow(LOOP_DRUM);
      // A loop's stone is flat and the drum is not: it sinks by the drum's
      // sagitta over its half-width, or its back stands clear of the curve.
      const half = windowLayout(loop, winArch).outer;
      const embed = 0.02 + (half * half) / d;
      for (let r = 0; r < rows; r++) {
        const y = ground + H * ((r + 1) / (rows + 1)) + 0.4;
        // (Phase S) cut: a loop reaching past the cut is not drawn
        if (cutTop !== undefined && y - midOf(loop) + windowLayout(loop, winArch).top > cutTop - CUT_GAP) continue;
        for (let i = 0; i < per; i++) {
          const a = ((i + (r % 2) * 0.5) / per) * Math.PI * 2 + opts.key;
          const radial: V3 = [Math.cos(a), 0, Math.sin(a)];
          cwin().add(wx + (radial[0] * d) / 2, wz + (radial[2] * d) / 2, radial[0], radial[2], y - midOf(loop), loop, winArch,
            { stone: winStone(opts.key + r * 7 + i), lit: false, embed });
        }
      }
    }
    if (cutTop !== undefined) {
      // (Phase S) cut: the shaft to the cut, its foot weathered but no
      // streaks (they hang from an instance's own top: a false dark band
      // under the floor), its cap, and nothing over it — a walk on its top
      // included (the storey view's own battlements stand there). The shaft
      // runs on up through the corbel and parapet zone (DRUM_WALK, 1.35 m:
      // keep_dims sizes a walk-topped drum to its WALK), so a walk storey's
      // floor finds the drum under it.
      const Hc = cutH(ground, H + DRUM_WALK);
      drum.put([1, 0, 0], UP, d, Hc, d, [wx, ground + Hc / 2, wz], colOf(tint, look.wall, wxOf(WX.CUT_FOOT)));
      cutCap(20, [1, 0, 0], d, d, wx, ground + Hc, wz, tint, opts.key);
      return;
    }
    drum.put([1, 0, 0], UP, d, H, d, [wx, ground + H / 2, wz], col);
    // corbel steps under the parapet: dressed stone
    drum.put([1, 0, 0], UP, d * 1.06, 0.3, d * 1.06, [wx, ground + H - 0.05, wz], dressCol(tint, opts.key, 0.9, wxOf(WX.HIGH)));
    drum.put([1, 0, 0], UP, d * 1.12, 0.3, d * 1.12, [wx, ground + H + 0.25, wz], dressCol(tint, opts.key, 0.9, wxOf(WX.HIGH)));
    if (opts.wall && curtainLevel >= 3) {
      drum.put([1, 0, 0], UP, d * 1.22, 0.34, d * 1.22, [wx, ground + H + 0.45, wz], dressCol(tint, opts.key + 3, 0.85, wxOf(WX.HIGH)));
    }
    // the parapet: a solid ring whose top is the walk, merlons round its rim
    const pd = d * 1.16;
    const pBase = H + 0.4;
    const pH = 0.95;
    const pTop = pBase + pH;
    drum.put([1, 0, 0], UP, pd, pH, pd, [wx, ground + pBase + pH / 2, wz], colHigh);
    const n = Math.max(6, Math.floor((Math.PI * pd) / 1.5));
    for (let i = 0; i < n; i++) {
      const a = ((i + 0.5) / n) * Math.PI * 2;
      const r = pd / 2 - 0.22;
      const radial: V3 = [Math.cos(a), 0, Math.sin(a)];
      const tang = cross(UP, radial);
      if (opts.skip?.(wx + radial[0] * r, wz + radial[2] * r)) continue;
      trim.put(tang, UP, 0.75, 0.72, 0.45, [wx + radial[0] * r, ground + pTop + 0.36, wz + radial[2] * r], colHigh);
    }
    if (besieged && d <= 12) hoardRing(timberPut, wx, wz, pd / 2, ground + pTop, Math.max(8, Math.round((Math.PI * pd) / 2.4)), 0, fieldSide(wx, wz));
    if (opts.roof) {
      // A great round keep is not a turret: past ~12 m the cone shrinks to
      // a roof over the middle of the walk instead of a witch's hat the
      // height of the tower. Which a tower is, is read off `dLook` — the
      // drum the plan drew, before its walls were grown out to the storeys'
      // faces — so a turret keeps its steep hat on its grown drum.
      const dl = opts.dLook ?? d;
      const cd = dl > 12 ? d * 0.62 : d * 1.02;
      const ch = dl > 12 ? d * 0.5 : d * (dl > 8 ? 0.82 : 1.12) + 1.0;
      const base = ground + pTop + 0.12;
      cone.put([1, 0, 0], UP, cd, ch, cd, [wx, base + ch / 2, wz], colOf(coneTint, coneStyle));
      spires.put([1, 0, 0], UP, 0.22, 1.1, 0.22, [wx, base + ch + 0.4, wz]);
      // a pennant on the finial, in the realm's colours
      flagPole(wx, base + ch + 0.7, wz, 2.2 + d * 0.12, Math.min(3.4, Math.max(1.3, d * 0.42)));
    } else if (opts.flag) {
      // A flat top: the parapet ring's solid top is the walk, and a flag
      // flies from a short pole stepped in its middle.
      flatTopFlag(wx, ground + pTop, wz, d);
    }
  };

  /**
   * A POLYGON TOWER — the plan's own room polygon (backend keep_dims `sides`:
   * a curtain's eight-sided drums, a keep's twelve-sided one), drawn as the
   * storey views stand it: an N-sided prism at the served (grown)
   * circumradius, its corners where the rooms' are, with the round tower's
   * battered foot, corbel steps, parapet ring and merlons — each N-sided, the
   * merlons along the faces — and an N-sided spire. The heights are
   * drumTower's to the centimetre (backend keep_dims mirrors them). Its
   * sources are made per side count, flat shaded (a facet reads as a wall,
   * not as a turned drum), on first use. `phi` is the WORLD bearing of its
   * first corner.
   */
  const polySrc = new Map<number, { prism: Bucket; batter: Bucket; spire: Bucket }>();
  const polySources = (n: number) => {
    let s = polySrc.get(n);
    if (!s) {
      const flat = (m: Mesh): Mesh => {
        m.convertToFlatShadedMesh();
        return m;
      };
      s = {
        prism: mk(flat(createDrum(scene, `kit:poly${n}`, n)), kit.wallMat),
        batter: mk(flat(createDrum(scene, `kit:poly${n}Batter`, n, 0.86)), kit.wallMat),
        spire: mk(flat(createDrum(scene, `kit:poly${n}Spire`, n, 0)), kit.roofMat),
      };
      polySrc.set(n, s);
    }
    return s;
  };
  const polyTower = (
    wx: number, wz: number, n: number, R: number, phi: number, ground: number, H: number,
    opts: { roof: boolean; flag?: boolean; key: number; dLook?: number; lift?: number; skip?: (x: number, z: number) => boolean },
  ) => {
    ground += opts.lift ?? 0;
    const src = polySources(n);
    const tint = stoneJit(opts.key);
    const col = colOf(tint, look.wall, wxOf(WX.FOOT));
    const colHigh = colOf(tint, look.wall, wxOf(WX.HIGH));
    const colDark = colOf(mulRGB(tint, 0.9), look.wall, wxOf(WX.FOOT));
    const ax: V3 = [Math.cos(phi), 0, Math.sin(phi)];
    const d = R * 2;
    const bH = cutH(ground, Math.min(2.8, H * 0.24));
    src.batter.put(ax, UP, d * 1.16, bH + 0.4, d * 1.16, [wx, ground + bH / 2 - 0.2, wz], colDark);
    footing(src.prism, null, wx, wz, d * 1.16, 0, ground - 0.4, colDark, ax);
    if (cutTop !== undefined) {
      // (Phase S) cut, as drumTower's: on up through its walk zone
      const Hc = cutH(ground, H + DRUM_WALK);
      src.prism.put(ax, UP, d, Hc, d, [wx, ground + Hc / 2, wz], colOf(tint, look.wall, wxOf(WX.CUT_FOOT)));
      cutCap(n, ax, d, d, wx, ground + Hc, wz, tint, opts.key);
      return;
    }
    src.prism.put(ax, UP, d, H, d, [wx, ground + H / 2, wz], col);
    // corbel steps under the parapet: dressed stone
    src.prism.put(ax, UP, d * 1.06, 0.3, d * 1.06, [wx, ground + H - 0.05, wz], dressCol(tint, opts.key, 0.9, wxOf(WX.HIGH)));
    src.prism.put(ax, UP, d * 1.12, 0.3, d * 1.12, [wx, ground + H + 0.25, wz], dressCol(tint, opts.key, 0.9, wxOf(WX.HIGH)));
    // the parapet: a solid ring whose top is the walk, merlons along its faces
    const pd = d * 1.16;
    const pBaseP = H + 0.4;
    const pHP = 0.95;
    const pTop = pBaseP + pHP;
    src.prism.put(ax, UP, pd, pHP, pd, [wx, ground + pBaseP + pHP / 2, wz], colHigh);
    const step = (Math.PI * 2) / n;
    const apo = (pd / 2) * Math.cos(Math.PI / n);
    const faceLen = pd * Math.sin(Math.PI / n);
    const per = Math.max(1, Math.floor(faceLen / 1.5));
    for (let k = 0; k < n; k++) {
      const a = phi + (k + 0.5) * step;
      const radial: V3 = [Math.cos(a), 0, Math.sin(a)];
      const tang = cross(UP, radial);
      for (let i = 0; i < per; i++) {
        const t = ((i + 0.5) / per - 0.5) * (faceLen - 0.9);
        const r = apo - 0.22;
        const mx = wx + radial[0] * r + tang[0] * t;
        const mz = wz + radial[2] * r + tang[2] * t;
        if (opts.skip?.(mx, mz)) continue;
        trim.put(tang, UP, 0.75, 0.72, 0.45, [mx, ground + pTop + 0.36, mz], colHigh);
      }
    }
    if (besieged && d <= 12) hoardRing(timberPut, wx, wz, apo, ground + pTop, n, phi + step / 2, fieldSide(wx, wz));
    if (opts.roof) {
      // drumTower's cone, N-sided: past ~12 m a roof over the walk's middle
      // (read off the plan's own drum, as drumTower reads it)
      const dl = opts.dLook ?? d;
      const cd = dl > 12 ? d * 0.62 : d * 1.02;
      const ch = dl > 12 ? d * 0.5 : d * (dl > 8 ? 0.82 : 1.12) + 1.0;
      const base = ground + pTop + 0.12;
      src.spire.put(ax, UP, cd, ch, cd, [wx, base + ch / 2, wz], colOf(coneTint, coneStyle));
      spires.put([1, 0, 0], UP, 0.22, 1.1, 0.22, [wx, base + ch + 0.4, wz]);
      flagPole(wx, base + ch + 0.7, wz, 2.2 + d * 0.12, Math.min(3.4, Math.max(1.3, d * 0.42)));
    } else if (opts.flag) {
      flatTopFlag(wx, ground + pTop, wz, d);
    }
  };

  // ===========================================================================
  // ROOFS
  // ===========================================================================

  interface RoofSpec {
    style: RoofStyle;
    tint: RGB;
    pitch: number; // radians
    eave: number;
    gableOv: number;
    thick: number;
  }

  /** A pitched roof over a frame-local rect whose ridge runs along `alongX`
   *  (true: local X). Returns the ridge height (world y). */
  const gableRoof = (
    f: Frame, lcx: number, lcz: number, W: number, L: number, wallTop: number,
    alongX: boolean, r: RoofSpec, wallStyle: WallStyle, wallTint: RGB,
  ): number => {
    const Lr = alongX ? W : L;
    const Wa = alongX ? L : W;
    const half = Wa / 2;
    const tan = Math.tan(r.pitch);
    const rise = half * tan;
    const yRidge = wallTop + rise;
    const Rl: V3 = alongX ? [1, 0, 0] : [0, 0, 1];
    const Al: V3 = alongX ? [0, 0, 1] : [1, 0, 0];
    const R = normV(f.dir(Rl[0], 0, Rl[2]));
    const [cwx, cwz] = f.at(lcx, lcz);
    const roofCol = colOf(r.tint, r.style);
    const cos = Math.cos(r.pitch);
    const sin = Math.sin(r.pitch);
    const S = (half + r.eave) / cos;
    for (const s of [-1, 1]) {
      const nl: V3 = [Al[0] * s * sin, cos, Al[2] * s * sin];
      const n = normV(f.dir(nl[0], nl[1], nl[2]));
      // top surface: eave point to ridge point, midpoint, then half the slab down the normal
      const eAcross = s * (half + r.eave);
      const eY = wallTop - r.eave * tan;
      const mAcross = eAcross / 2;
      const mY = (eY + yRidge) / 2;
      const mw = f.dir(Al[0] * mAcross, 0, Al[2] * mAcross);
      const p: V3 = [cwx + mw[0] - n[0] * r.thick * 0.5, mY - n[1] * r.thick * 0.5, cwz + mw[2] - n[2] * r.thick * 0.5];
      slab.put(R, n, Lr + r.gableOv * 2, r.thick, S, p, roofCol);
    }
    // ridge: a square section turned 45 degrees along the ridge
    const Aw = normV(f.dir(Al[0], 0, Al[2]));
    const diag = normV(addV(UP, Aw));
    const rs = r.style === ROOF.THATCH ? 0.5 : 0.26;
    slab.put(R, diag, Lr + r.gableOv * 2 + 0.05, rs, rs, [cwx, yRidge + 0.02, cwz], colOf(mulRGB(r.tint, 0.8), r.style));
    // gable ends in the wall's own material
    tymp.put(R, UP, Lr, rise, Wa, [cwx, wallTop + rise / 2, cwz], colOf(wallTint, wallStyle));
    return yRidge;
  };

  const pyramidRoof = (f: Frame, lcx: number, lcz: number, W: number, L: number, wallTop: number, r: RoofSpec): number => {
    const tan = Math.tan(r.pitch);
    const rise = (Math.min(W, L) / 2) * tan;
    const drop = r.eave * tan;
    const Rt = rise + drop;
    const [wx, wz] = f.at(lcx, lcz);
    pyramid.put(f.ex, UP, W + r.eave * 2, Rt, L + r.eave * 2, [wx, wallTop - drop + Rt / 2, wz], colOf(r.tint, r.style));
    return wallTop + rise;
  };

  // ===========================================================================
  // WINDOWS AND DOORS ON A BOX
  // ===========================================================================

  /** Faces of a frame-local box: +X, -X, +Z, -Z. */
  const FACE_N: [number, number][] = [[1, 0], [-1, 0], [0, 1], [0, -1]];
  const faceLen = (k: number, W: number, L: number) => (k < 2 ? L : W);
  const faceOff = (k: number, W: number, L: number) => (k < 2 ? W / 2 : L / 2);
  /** Local point on face k at `along` (running along the face). */
  const facePoint = (k: number, lcx: number, lcz: number, W: number, L: number, along: number, out = 0): [number, number] => {
    const [nx, nz] = FACE_N[k];
    const off = faceOff(k, W, L) + out;
    return k < 2 ? [lcx + nx * off, lcz + along] : [lcx + along, lcz + nz * off];
  };

  /** Snap a world point to the nearest face of a frame-local rect: face,
   *  along (clamped clear of the corners) and distance. */
  const snapToRect = (
    f: Frame, lcx: number, lcz: number, W: number, L: number, wx: number, wz: number, margin: number,
    allow?: (face: number, along: number) => boolean,
  ) => {
    const [px, pz] = f.toLocal(wx, wz);
    const dx = px - lcx;
    const dz = pz - lcz;
    let best = { face: 0, along: 0, dist: Infinity };
    for (let k = 0; k < 4; k++) {
      const len = faceLen(k, W, L);
      const [nx, nz] = FACE_N[k];
      const off = faceOff(k, W, L);
      const alongRaw = k < 2 ? dz : dx;
      const across = k < 2 ? dx * nx : dz * nz;
      const lim = Math.max(0, len / 2 - margin);
      const along = Math.max(-lim, Math.min(lim, alongRaw));
      if (allow && !allow(k, along)) continue;
      const dist = Math.hypot(across - off, alongRaw - along) + (across < off - 0.5 ? 2 : 0);
      if (dist < best.dist) best = { face: k, along, dist };
    }
    return best;
  };

  interface WindowOpts {
    storeys: number;
    storeyH: number;
    ground: number;
    w: number;
    h: number;
    /** 0..1 chance a bay has no window */
    skip: number;
    faces: boolean[];
    door: { face: number; along: number } | null;
    lit: boolean;
    key: number;
    /** Tall narrow lights set higher: a church's or a hall's. */
    lancet?: boolean;
    /** Faces of the upper storeys, if jettied (W, L of the upper box). */
    upper?: { W: number; L: number };
    bay?: number;
    /** Where a lit window's glow goes (default the nightly dice's
     *  winGlowMats; a church's or an alehouse's keep their own hours), and
     *  the chance each window of a lit house glows (default 0.55). */
    glowInto?: number[];
    glowP?: number;
  }

  const windowsOnBox = (f: Frame, lcx: number, lcz: number, W: number, L: number, o: WindowOpts) => {
    let placed = 0;
    for (let k = 0; k < 4; k++) {
      if (!o.faces[k]) continue;
      const [nx, nz] = FACE_N[k];
      for (let st = 0; st < o.storeys; st++) {
        const dims = st > 0 && o.upper ? o.upper : { W, L };
        const len = faceLen(k, dims.W, dims.L);
        const bays = Math.max(1, Math.floor(len / (o.bay ?? 2.4) + 0.5));
        const bayLen = len / bays;
        if (bayLen < 1.3) continue;
        const base = o.ground + st * o.storeyH;
        const wh = Math.min(o.h, o.storeyH * (o.lancet ? 0.6 : 0.36));
        const ww = Math.min(o.w, bayLen * 0.4);
        const yc = base + o.storeyH * (o.lancet ? 0.55 : 0.6);
        for (let b = 0; b < bays; b++) {
          const along = (b + 0.5) * bayLen - len / 2;
          if (st === 0 && o.door && o.door.face === k && Math.abs(o.door.along - along) < bayLen * 0.55 + 0.4) continue;
          const roll = hash01(o.key * 3.1 + k * 7.7 + st * 1.3, b * 5.9 + o.key * 0.11);
          if (roll < o.skip) continue;
          const [px, pz] = facePoint(k, lcx, lcz, dims.W, dims.L, along);
          onFace(windows, f, px, pz, nx, nz, yc, ww, wh);
          placed++;
          if (o.lit && hash01(o.key * 1.9 + b + night * 0.113, st * 4.3 + k) < (o.glowP ?? 0.55)) {
            glowOnFace(f, px, pz, nx, nz, yc, ww * 0.84, wh * 0.84, o.glowInto);
          }
        }
      }
    }
    return placed;
  };

  // ===========================================================================
  // HOUSES — every ordinary lot, the castle's outbuildings, churches
  // ===========================================================================

  interface HouseSpec {
    slot: LayoutBuilding;
    idx: number;
    f: Frame;
    lcx: number;
    lcz: number;
    W: number;
    L: number;
    ground: number;
    storeys: number;
    storeyH: number;
    wall: WallStyle;
    wallTint: RGB;
    roofKind: 'gable' | 'pyramid' | 'none';
    roof: RoofSpec;
    /** Force the ridge direction (a transept runs across its nave). */
    ridgeAlongX?: boolean;
    jetty: number;
    chimney: number; // 0 none, 1 house, 2 forge
    windowSkip: number;
    lancet: boolean;
    door: { face: number; along: number; kind: 'house' | 'barn' | 'arch' } | null;
    lit: boolean;
    /** WindowOpts glowInto / glowP (a church's, an alehouse's windows). */
    glowInto?: number[];
    glowP?: number;
    /** Weathering class of its walls (a castle's outbuildings share its weather). */
    wx?: number;
  }

  /** Returns the wall top and the ridge/apex height (world y). */
  const house = (h: HouseSpec): { wallTop: number; ridgeY: number; alongX: boolean; Wt: number; Lt: number } => {
    const { f, W, L, ground, storeyH, storeys, lcx, lcz } = h;
    const wallH = storeys * storeyH;
    const wallTop = ground + wallH;
    const wcol = colOf(h.wallTint, h.wall, h.wx ?? WX.NONE);
    const alongXBase = h.ridgeAlongX ?? W >= L;
    // --- body: one box, or a ground storey and a jettied upper ---------------
    let Wt = W;
    let Lt = L;
    const pushBody = (w: number, y0: number, hh: number, l: number) => {
      const [wx, wz] = f.at(lcx, lcz);
      body.put(f.ex, UP, w, hh, l, [wx, y0 + hh / 2, wz], wcol);
      bodySlots.push(h.slot);
      bodyLotIndex.push(h.idx);
    };
    if (h.jetty > 0 && storeys >= 2) {
      pushBody(W, ground, storeyH, L);
      Wt = alongXBase ? W : W + h.jetty * 2;
      Lt = alongXBase ? L + h.jetty * 2 : L;
      pushBody(Wt, ground + storeyH, wallH - storeyH, Lt);
      // the jetty's bressumer: a dark beam along the overhang
      for (const s of [-1, 1]) {
        const lx = alongXBase ? lcx : lcx + s * (W / 2 + h.jetty / 2);
        const lz = alongXBase ? lcz + s * (L / 2 + h.jetty / 2) : lcz;
        boxIn(trim, f, lx, ground + storeyH + 0.1, lz, alongXBase ? W + 0.1 : h.jetty + 0.05, 0.22, alongXBase ? h.jetty + 0.05 : L + 0.1,
          colOf([0.55, 0.45, 0.35], WALL.BOARD));
      }
    } else {
      pushBody(W, ground, wallH, L);
    }
    // --- plinth ---------------------------------------------------------------
    const pH = 0.4 + hash01(h.idx * 2.3, 7.1) * 0.2;
    const plinthStyle = h.wall === WALL.ASHLAR ? WALL.ASHLAR : WALL.RUBBLE;
    const plinthTint = h.wall === WALL.ASHLAR || h.wall === WALL.RUBBLE
      ? mulRGB(h.wallTint, 0.82)
      : mulRGB(WALL_TINTS[WALL.RUBBLE][Math.floor(hash01(h.idx, 3.3) * 4) % 4], 0.9);
    const plinthCol = colOf(plinthTint, plinthStyle, h.wx ?? WX.NONE);
    boxIn(trim, f, lcx, ground + (pH - 0.35) / 2, lcz, W + 0.24, pH + 0.35, L + 0.24, plinthCol);
    footing(trim, f, lcx, lcz, W + 0.24, L + 0.24, ground - 0.35, plinthCol);

    // --- roof -----------------------------------------------------------------
    let ridgeY = wallTop;
    const alongX = h.ridgeAlongX ?? Wt >= Lt;
    if (h.roofKind === 'gable') {
      ridgeY = gableRoof(f, lcx, lcz, Wt, Lt, wallTop, alongX, h.roof, h.wall, h.wallTint);
    } else if (h.roofKind === 'pyramid') {
      ridgeY = pyramidRoof(f, lcx, lcz, Wt, Lt, wallTop, h.roof);
    }

    // --- chimney --------------------------------------------------------------
    let mouth: [number, number, number] | null = null;
    if (h.chimney > 0 && h.roofKind !== 'none') {
      const big = h.chimney === 2;
      const cw = big ? 1.1 : 0.72;
      const Lr = alongX ? Wt : Lt;
      const end = hash01(h.idx * 1.3, 9.9) < 0.5 ? -1 : 1;
      const alongOff = h.roofKind === 'pyramid' ? 0 : end * Math.max(0, Lr / 2 - cw * 0.5 - 0.35);
      const acrossOff = h.roofKind === 'pyramid' ? Math.min(Wt, Lt) * 0.18 : 0;
      const lx = lcx + (alongX ? alongOff : acrossOff);
      const lz = lcz + (alongX ? acrossOff : alongOff);
      const top = ridgeY + (h.roofKind === 'pyramid' ? 0.2 : 0.85) + (big ? 0.6 : 0);
      const y0 = wallTop - 0.4;
      const stoneT = mulRGB(WALL_TINTS[WALL.RUBBLE][Math.floor(hash01(h.idx, 11.7) * 4) % 4], 0.85);
      boxIn(trim, f, lx, (y0 + top) / 2, lz, cw, top - y0, cw, colOf(stoneT, WALL.RUBBLE));
      boxIn(trim, f, lx, top + 0.07, lz, cw + 0.18, 0.14, cw + 0.18, colOf(mulRGB(stoneT, 0.8), WALL.RUBBLE));
      const [mx, mz] = f.at(lx, lz);
      mouth = [mx, top + 0.14, mz];
    }
    // ...and where its smoke comes out, for the town's life (settlementLife).
    if (h.roofKind !== 'none') {
      const [rcx, rcz] = f.at(lcx, lcz);
      const rd = normV(f.dir(alongX ? 1 : 0, 0, alongX ? 0 : 1));
      hearths.push({
        lot: h.idx,
        chimney: mouth ? h.chimney : 0,
        x: mouth ? mouth[0] : rcx,
        y: mouth ? mouth[1] : ridgeY,
        z: mouth ? mouth[2] : rcz,
        rx: rd[0],
        rz: rd[2],
        len: h.roofKind === 'pyramid' ? 0 : alongX ? Wt : Lt,
        eaves: wallTop,
        thatch: h.roof.style === ROOF.THATCH,
      });
    }

    // --- door -----------------------------------------------------------------
    if (h.door) {
      const [nx, nz] = FACE_N[h.door.face];
      const [px, pz] = facePoint(h.door.face, lcx, lcz, W, L, h.door.along);
      drawnDoor(h.idx, f, px, pz, nx, nz, 0.25, false,
        h.door.kind === 'arch' ? Math.min(2.0, faceLen(h.door.face, W, L) * 0.3) : h.door.kind === 'barn' ? 1.9 : 1.05);
      if (h.door.kind === 'arch') {
        const dw = Math.min(2.0, faceLen(h.door.face, W, L) * 0.3);
        onFace(archDoors, f, px, pz, nx, nz, ground + 0.02, dw, dw / 0.7);
        ringOnFace(f, px, pz, nx, nz, ground + 0.02, dw, dw / 0.7, 0.3, ringTint());
        const [sx, sz] = facePoint(h.door.face, lcx, lcz, W, L, h.door.along, 0.45);
        const kx = h.door.face < 2 ? 0.9 : dw + 1.2;
        const kz = h.door.face < 2 ? dw + 1.2 : 0.9;
        boxIn(trim, f, sx, ground - 0.05, sz, kx, 0.3, kz, colOf(mulRGB(h.wallTint, 0.85), WALL.ASHLAR));
      } else {
        const barn = h.door.kind === 'barn';
        onFace(doorsB, f, px, pz, nx, nz, ground + 0.02, barn ? 1.9 : 1.05, barn ? 2.5 : 2.0);
      }
    }

    // --- windows --------------------------------------------------------------
    const eaves = alongX ? [false, false, true, true] : [true, true, false, false];
    const faces = h.roofKind === 'pyramid' ? [true, true, true, true] : eaves.slice();
    // gable ends get their windows too when there is wall enough
    if (h.roofKind !== 'pyramid') {
      for (let k = 0; k < 4; k++) if (!faces[k] && faceLen(k, W, L) >= 3.6) faces[k] = true;
    }
    windowsOnBox(f, lcx, lcz, W, L, {
      storeys,
      storeyH,
      ground,
      w: h.lancet ? 0.62 : 0.66,
      h: h.lancet ? 2.3 : 0.95,
      skip: h.windowSkip,
      faces,
      door: h.door,
      lit: h.lit,
      key: h.idx + 1,
      lancet: h.lancet,
      upper: Wt !== W || Lt !== L ? { W: Wt, L: Lt } : undefined,
      bay: h.lancet ? 3.4 : 2.4,
      glowInto: h.glowInto,
      glowP: h.glowP,
    });
    return { wallTop, ridgeY, alongX, Wt, Lt };
  };

  /** The door each lot answers at: keyed by structure id, else by lot index. */
  const doorOf = (slot: LayoutBuilding, idx: number): [number, number] | null =>
    inp.doors[slot.structure_id || `lot:${idx}`] ?? inp.doors[`lot:${idx}`] ?? null;
  const sbOf = (slot?: LayoutBuilding, idx = -1): StageBuckets => ({
    pushBody: (ax, ay, sx, sy, sz, p, c) => { if (!slot) return; body.put(ax, ay, sx, sy, sz, p, c); bodySlots.push(slot); bodyLotIndex.push(idx); },
    putTrim: (ax, ay, sx, sy, sz, p, c) => trim.put(ax, ay, sx, sy, sz, p, c),
  });

  /** Everything ordinary: a house, a shop, a church, a mill, an outbuilding. */
  const ordinary = (slot: LayoutBuilding, idx: number, ground: number) => {
    // (T6b) a town castle's outbuilding is built as the castle grounds build theirs
    const isCastle = castleSlot(slot);
    // (estates-scene2) an estate's hamlet cottage is a village's (its castle's lots never are)
    const rural = ruralLand || (estate && !isCastle);
    const f = new Frame(slot.x, slot.z, -slot.angle * DEG);
    const H = (k: number) => hash01(idx * 7.13 + k * 1.37, idx * 3.71 + k * 9.1);
    const name = slot.name;
    const grand = isGrand(name);
    const temple = slot.district === 'Temple' && !/house/i.test(name);
    const church = temple || /church|chapel|cathedral|abbey|priory/i.test(name);
    const barn = isBarnLike(name);
    const industrial = slot.district === 'Industrial';
    const commercial = slot.district === 'Commercial';
    const big = /big|large|grand/i.test(name);
    const minSide = Math.min(slot.w, slot.l);
    const W = slot.w * 0.94;
    const L = slot.l * 0.94;

    // height: the old tier's massing, quantised into storeys
    let h = Math.min(6.5, Math.max(2.1, 1.5 + minSide * 0.32)) * (0.9 + H(1) * 0.2);
    if (grand || church) h *= 1.55;
    else if (big) h *= 1.18;
    let storeys: number;
    let storeyH: number;
    if (grand || church) {
      storeys = Math.max(1, Math.min(3, Math.round(h / 4.2)));
      storeyH = h / storeys;
    } else {
      storeys = Math.max(1, Math.min(3, Math.round(h / 2.8)));
      storeyH = 2.65 + H(2) * 0.3;
      if (rural && storeys > 1 && !big && H(3) < 0.6) storeys = 1;
    }

    // walls
    let wall: WallStyle;
    if (isCastle) {
      wall = church ? WALL.ASHLAR : /stable|kennel/i.test(name) ? pickW(H(4), [[WALL.BOARD, 5], [WALL.FRAME, 3], [WALL.RUBBLE, 2]])
        : pickW(H(4), [[WALL.RUBBLE, 5], [WALL.FRAME, 3], [WALL.BOARD, 2]]);
    } else if (church) {
      wall = rural ? pickW(H(4), [[WALL.RUBBLE, 6], [WALL.ASHLAR, 4]]) : pickW(H(4), [[WALL.ASHLAR, 7], [WALL.RUBBLE, 3]]);
    } else if (grand) {
      wall = pickW(H(4), [[WALL.ASHLAR, 5], [WALL.FRAME, 4], [WALL.RENDER, 1]]);
    } else if (industrial || barn) {
      wall = pickW(H(4), [[WALL.BOARD, 5], [WALL.RUBBLE, 4], [WALL.FRAME, 1]]);
    } else if (rural) {
      wall = pickW(H(4), [[WALL.FRAME, 4], [WALL.RENDER, 2.5], [WALL.BOARD, 2], [WALL.RUBBLE, 1.5]]);
    } else {
      wall = pickW(H(4), big
        ? [[WALL.FRAME, 4], [WALL.ASHLAR, 2], [WALL.RUBBLE, 2], [WALL.RENDER, 2]]
        : [[WALL.FRAME, 5.5], [WALL.RENDER, 2.2], [WALL.RUBBLE, 1.6], [WALL.BOARD, 0.7]]);
    }
    // Half the framed houses are close-studded rather than braced.
    if (wall === WALL.FRAME && H(15) < 0.42) wall = WALL.FRAME2;
    // A styled castle's stone outbuildings are built of the local stone.
    const cond = (slot as StagedLot).work_condition;
    const [decayed, ruined] = [cond != null && cond < 40, cond != null && cond <= 0];
    const decayMul = ruined ? 0.72 : decayed ? 0.84 : 1;
    const localStone = isCastle && look.styled && (wall === WALL.RUBBLE || wall === WALL.ASHLAR);
    let wallTint = localStone
      ? mulRGB(wall === WALL.ASHLAR ? look.dressTint : look.stone, 0.95 + H(6) * 0.08)
      : mulRGB(tintOf(WALL_TINTS[wall], H(5)), 0.95 + H(6) * 0.08);
    if (decayMul < 1) wallTint = mulRGB(wallTint, decayMul);

    // roof
    let roofStyle: RoofStyle;
    if (church || grand) {
      roofStyle = rural ? pickW(H(7), [[ROOF.SHINGLE, 4], [ROOF.SLATE, 6]]) : pickW(H(7), [[ROOF.SLATE, 7], [ROOF.TILE, 3]]);
    } else if (isCastle) {
      roofStyle = pickW(H(7), [[ROOF.SLATE, 3.5], [ROOF.SHINGLE, 3.5], [ROOF.THATCH, 3]]);
    } else if (rural) {
      roofStyle = pickW(H(7), [[ROOF.THATCH, 6.5], [ROOF.SHINGLE, 2.5], [ROOF.TILE, 1]]);
    } else if (commercial) {
      roofStyle = pickW(H(7), [[ROOF.TILE, 6.5], [ROOF.SLATE, 3.5]]);
    } else if (industrial || barn) {
      roofStyle = pickW(H(7), [[ROOF.SHINGLE, 4.5], [ROOF.THATCH, 3], [ROOF.SLATE, 2.5]]);
    } else {
      roofStyle = pickW(H(7), [[ROOF.TILE, 5.5], [ROOF.SHINGLE, 1.8], [ROOF.THATCH, 1.5], [ROOF.SLATE, 1.2]]);
    }
    const basePitch = roofStyle === ROOF.THATCH ? 52 : roofStyle === ROOF.TILE ? 42 : roofStyle === ROOF.SHINGLE ? 46 : 38;
    const roof: RoofSpec = {
      style: roofStyle,
      tint: mulRGB(tintOf(ROOF_TINTS[roofStyle], H(8)), (0.92 + H(9) * 0.14) * decayMul),
      pitch: (basePitch + (H(10) - 0.5) * 8 + (church ? 6 : 0)) * DEG,
      eave: roofStyle === ROOF.THATCH ? 0.55 : 0.32 + H(11) * 0.12,
      gableOv: roofStyle === ROOF.THATCH ? 0.4 : 0.28,
      thick: roofStyle === ROOF.THATCH ? 0.34 : roofStyle === ROOF.TILE ? 0.15 : roofStyle === ROOF.SHINGLE ? 0.12 : 0.1,
    };
    const squarish = minSide / Math.max(slot.w, slot.l) > 0.8;
    const roofKind: 'gable' | 'pyramid' =
      slot.shape !== 'cross' && squarish && (H(12) < 0.35 || ((grand || church) && squarish)) ? 'pyramid' : 'gable';

    // door, snapped to the nearest face of the (ground-storey) body
    const dp = doorOf(slot, idx);
    let door: HouseSpec['door'] = null;
    let nave = { lcx: 0, lcz: 0, W, L };
    let transept: typeof nave | null = null;
    if (slot.shape === 'cross') {
      const alongX = slot.w >= slot.l;
      const long = Math.max(W, L);
      const short = Math.min(W, L);
      const nW = short * 0.5;
      nave = { lcx: 0, lcz: 0, W: alongX ? long : nW, L: alongX ? nW : long };
      const tW = long * 0.26;
      const off = long * 0.14;
      transept = { lcx: alongX ? off : 0, lcz: alongX ? 0 : off, W: alongX ? tW : short, L: alongX ? short : tW };
    }
    if (dp) {
      const s = snapToRect(f, nave.lcx, nave.lcz, nave.W, nave.L, dp[0], dp[1], church ? 1.4 : 0.9);
      door = { face: s.face, along: s.along, kind: church || grand ? 'arch' : barn ? 'barn' : 'house' };
    }

    // A church's windows glow all night, every one faintly; an alehouse's
    // are lit every night, most of them (WP-TOWNLIGHTS; townWindows above).
    const townCls = !townWindows ? null : church ? 'sacred' : /tavern|\binn\b|alehouse/i.test(name) ? 'late' : null;
    const glowInto = townCls === 'sacred' ? sacredGlowMats : townCls === 'late' ? lateGlowMats : undefined;
    const glowP0 = townCls === 'sacred' ? 1 : townCls === 'late' ? 0.85 : undefined;
    const glowP = decayed ? (glowP0 ?? 0.55) * 0.3 : glowP0;
    const lit0 = townCls ? true : !church && hash01(idx * 17 + 3 + night * 0.113, idx * 5 + 9) <= 0.62;
    const lit = ruined ? false : decayed ? lit0 && H(16) < 0.25 : lit0;
    const res = house({
      slot, idx, f, lcx: nave.lcx, lcz: nave.lcz, W: nave.W, L: nave.L, ground, storeys, storeyH,
      wall, wallTint, roofKind, roof,
      ridgeAlongX: slot.shape === 'cross' ? nave.W >= nave.L : undefined,
      jetty: !rural && !isCastle && (wall === WALL.FRAME || wall === WALL.FRAME2) && storeys >= 2 && H(13) < 0.55 ? 0.4 : 0,
      wx: isCastle ? wxOf(WX.FOOT) : WX.NONE,
      chimney: ruined || church ? 0 : industrial ? (H(14) < 0.9 ? 2 : 0) : /smith|forge|bakery|brew|kitchen/i.test(name) ? 2
        : H(14) < (rural ? 0.45 : 0.55) ? 1 : 0,
      windowSkip: barn ? 0.72 : industrial ? 0.5 : rural ? 0.35 : church ? 0.1 : 0.2,
      lancet: church || grand,
      door,
      lit,
      glowInto,
      glowP,
    });
    if (ruined) addRubbleAccent(sbOf(slot, idx), f, ground, nave.W, nave.L, idx);
    // Where a trade's sign may hang (render/townSigns.ts): the drawn door's
    // face, its along and the storey it would hang under. Read back, never
    // drawn here; a town's only (a castle's outbuildings hang none).
    if (door && !isCastle) {
      const [fnx, fnz] = FACE_N[door.face];
      const [px, pz] = facePoint(door.face, nave.lcx, nave.lcz, nave.W, nave.L, door.along);
      const [wx, wz] = f.at(px, pz);
      const N = normV(f.dir(fnx, 0, fnz));
      const A = normV(f.dir(door.face < 2 ? 0 : 1, 0, door.face < 2 ? 1 : 0));
      // (the jetty house() was given above, on the faces it oversails)
      const alongXBase = nave.W >= nave.L;
      const jettied = !rural && (wall === WALL.FRAME || wall === WALL.FRAME2) && storeys >= 2
        && H(13) < 0.55 && (alongXBase ? door.face >= 2 : door.face < 2);
      signSpots.push({
        lot: idx, x: wx, z: wz, nx: N[0], nz: N[2], ax: A[0], az: A[2],
        along: door.along, half: faceLen(door.face, nave.W, nave.L) / 2,
        doorHalf: door.kind === 'arch' ? Math.min(2.0, faceLen(door.face, nave.W, nave.L) * 0.3) / 2 : door.kind === 'barn' ? 0.95 : 0.53,
        ground, storeys, storeyH, jettied, wallTop: res.wallTop,
      });
    }
    if (transept) {
      house({
        slot, idx, f, lcx: transept.lcx, lcz: transept.lcz, W: transept.W, L: transept.L, ground, storeys, storeyH,
        wall, wallTint, roofKind: 'gable', roof,
        ridgeAlongX: transept.W >= transept.L,
        jetty: 0, chimney: 0, windowSkip: 0.3, lancet: true, door: null, lit: townCls === 'sacred',
        glowInto, glowP,
        wx: isCastle ? wxOf(WX.FOOT) : WX.NONE,
      });
    }

    // --- landmarks: windmill sails, a church's spire or its faith's crown ----
    const wallTop = res.wallTop;
    const ridgeY = res.ridgeY;
    if (/windmill/i.test(name)) {
      const Lr = res.alongX ? res.Wt : res.Lt;
      const R = normV(f.dir(res.alongX ? 1 : 0, 0, res.alongX ? 0 : 1));
      const A = normV(f.dir(res.alongX ? 0 : 1, 0, res.alongX ? 1 : 0));
      const [cx, cz] = f.at(0, 0);
      const hub: V3 = [cx + R[0] * (Lr / 2 + 0.45), wallTop + (ridgeY - wallTop) * 0.5, cz + R[2] * (Lr / 2 + 0.45)];
      for (const tilt of [Math.PI / 4, -Math.PI / 4]) {
        const ax = normV(addV(scaleV(A, Math.cos(tilt)), scaleV(UP, Math.sin(tilt))));
        const ay = normV(addV(scaleV(A, -Math.sin(tilt)), scaleV(UP, Math.cos(tilt))));
        blades.put(ax, ay, minSide * 2.1, 5, 1, hub);
      }
    }
    if (slot.district === 'Temple' || church) {
      const motif = (slot as { motif?: string }).motif ?? 'spire';
      const crossing = transept ? f.at(transept.lcx, transept.lcz) : f.at(0, 0);
      if (motif === 'dome') {
        domes.put(f.ex, UP, minSide * 0.8, minSide * 0.55, minSide * 0.8, [crossing[0], ridgeY + minSide * 0.05, crossing[1]]);
      } else if (motif === 'minaret') {
        const [mx, mz] = f.at(W * 0.42, L * 0.42);
        const shaftH = (wallTop - ground) * 1.9;
        const t = colOf(wallTint, wall);
        boxIn(trim, f, W * 0.42, ground + shaftH / 2, L * 0.42, 1.1, shaftH, 1.1, t);
        spires.put(f.ex, UP, 1.2, 2.0, 1.2, [mx, ground + shaftH + 1.0, mz]);
        domes.put(f.ex, UP, minSide * 0.55, minSide * 0.4, minSide * 0.55, [crossing[0], ridgeY - 0.2, crossing[1]]);
      } else if (motif === 'poles') {
        for (const [ox, oz] of [[-0.32, 0.62], [0, 0.7], [0.32, 0.62]] as const) {
          boxIn(trim, f, slot.w * ox, ground + 1.5, slot.l * oz, 0.4, 3.0, 0.4, colOf([0.42, 0.32, 0.22], WALL.BOARD));
        }
      } else if (motif !== 'none') {
        // a squat belfry at the crossing (or the ridge's middle) with the spire on it
        const bw = Math.min(3.2, minSide * 0.34);
        const bH = Math.max(2.2, bw * 1.1);
        boxIn(trim, f, transept ? transept.lcx : 0, ridgeY - 0.6 + bH / 2, transept ? transept.lcz : 0, bw, bH, bw, colOf(wallTint, wall));
        // a broach spire in the roof's own slate or shingle, a gilt finial
        const sh = bw * (rural ? 2.2 : 2.6);
        const sBase = ridgeY - 0.6 + bH;
        cone.put(f.ex, UP, bw * 1.3, sh, bw * 1.3, [crossing[0], sBase + sh / 2, crossing[1]], colOf(mulRGB(roof.tint, 0.95), roof.style));
        spires.put(f.ex, UP, 0.24, 1.2, 0.24, [crossing[0], sBase + sh + 0.45, crossing[1]]);
      }
    }
  };

  /** The top of a lot drawn taller than its hearths say (a town's watchtower): where its Z label stands. */
  const lotTops = new Map<number, number>();
  /** A loop and a watch room's small light, sized to a ~3 m storey (castleWindows' slit and square). */
  const WATCH_LOOP: WindowRecord = { kind: 'slit', w: 0.18, sill: 0.7, head: 1.9 };
  const WATCH_LIGHT: WindowRecord = { kind: 'square', w: 0.5, sill: 1.0, head: 1.95 };

  /**
   * A TOWN'S WATCHTOWER (bug 20261120-152740, "This is a weird watchtower"). Its interior is a three-storey stone
   * tower (backend poi_generator: Supply Cell, Guard Quarters, Watch Platform and its Signal Brazier), so its outside
   * is one: square on the lot's OWN footprint and frame (a catalog 'tower' lot is not enterable, and a cached layout
   * must still fit), stone on a stepped footing, courses at its floors, quoins on rubble, loops below and small lights
   * in the watch room, a crenellated walk, on some a stair turret's caphouse. Its body and door are house()'s, so it
   * answers a click, a hover and a walk to its door as any house does; it has no roof, so no hearth and no smoke.
   */
  const watchtower = (slot: LayoutBuilding, idx: number, ground: number) => {
    const f = new Frame(slot.x, slot.z, -slot.angle * DEG);
    const H = (k: number) => hash01(idx * 7.13 + k * 1.37, idx * 3.71 + k * 9.1);
    const W = slot.w * 0.94;
    const L = slot.l * 0.94;
    const wall = H(4) < 0.6 ? WALL.RUBBLE : WALL.ASHLAR;
    const wallTint = mulRGB(tintOf(WALL_TINTS[wall], H(5)), 0.95 + H(6) * 0.08);
    const storeyH = 3.05 + H(2) * 0.45;
    const dp = doorOf(slot, idx);
    // (kept clear of the corners: the arch and its ring stand off the quoins)
    const s = dp ? snapToRect(f, 0, 0, W, L, dp[0], dp[1], 1.9) : null;
    const door: HouseSpec['door'] = s ? { face: s.face, along: s.along, kind: 'arch' } : null;
    const roof: RoofSpec = {
      style: ROOF.SLATE, tint: mulRGB(tintOf(ROOF_TINTS[ROOF.SLATE], H(8)), 0.95 + H(9) * 0.1),
      pitch: (50 + H(10) * 10) * DEG, eave: 0.16, gableOv: 0, thick: 0.1,
    };
    // the shaft (pickable), its plinth and its door; no windows of a house's (skip 1)
    const { wallTop } = house({
      slot, idx, f, lcx: 0, lcz: 0, W, L, ground, storeys: 3, storeyH, wall, wallTint, roofKind: 'none', roof,
      jetty: 0, chimney: 0, windowSkip: 1, lancet: false, door, lit: false,
    });
    const dress = (k: number, dark: number) => colOf(mulRGB(wallTint, dark * (0.96 + H(30 + (k % 5)) * 0.08)), WALL.ASHLAR);
    // a stepped footing, wider and lower than the plinth house() lays
    const footCol = colOf(mulRGB(wallTint, 0.78), wall);
    boxIn(trim, f, 0, ground - 0.05, 0, W + 0.62, 0.6, L + 0.62, footCol);
    footing(trim, f, 0, 0, W + 0.62, L + 0.62, ground - 0.35, footCol);
    // a string course at each floor
    for (let st = 1; st < 3; st++) boxIn(trim, f, 0, ground + st * storeyH, 0, W + 0.14, 0.2, L + 0.14, dress(st, 0.86));
    // quoins up the corners of a rubble tower, long and short in turn
    if (wall === WALL.RUBBLE) {
      const n = Math.floor((wallTop - ground - 0.62) / 0.5);
      for (const [sx, sz] of [[1, 1], [1, -1], [-1, 1], [-1, -1]] as const) {
        for (let i = 0; i < n; i++) {
          const a = i % 2 === 0 ? 0.9 : 0.5;
          const b = i % 2 === 0 ? 0.5 : 0.9;
          boxIn(trim, f, sx * (W / 2 + 0.035 - a / 2), ground + 0.62 + (i + 0.5) * 0.5, sz * (L / 2 + 0.035 - b / 2),
            a, 0.465, b, dress(i, 0.92));
        }
      }
    }
    // loops on the two lower storeys, a small light or two in the watch room (lit some nights)
    const loop = resolveWindow(WATCH_LOOP);
    const light = resolveWindow(WATCH_LIGHT);
    const lit = townWindows && hash01(idx * 2.7 + night * 0.113, 4.1) < 0.7;
    for (let k = 0; k < 4; k++) {
      const [nx, nz] = FACE_N[k];
      const len = faceLen(k, W, L);
      const per = len > 7.5 ? 2 : 1;
      for (let st = 0; st < 3; st++) {
        for (let i = 0; i < per; i++) {
          const along = per === 1 ? (H(40 + k * 3 + st) - 0.5) * len * 0.3 : ((i + 0.5) / per - 0.5) * len * 0.75;
          if (door && door.face === k && st === 0 && Math.abs(door.along - along) < 1.7) continue;
          if (H(50 + k * 7 + st * 3 + i) < (st === 2 ? 0.15 : 0.3)) continue;
          const [px, pz] = facePoint(k, 0, 0, W, L, along);
          const win = st === 2 ? light : loop;
          castleWindow(f, px, pz, nx, nz, ground + st * storeyH + 0.2, win, idx + k * 5 + st, st === 2 && lit && H(60 + k + i) < 0.6,
            k * 17 + st * 5 + i);
        }
      }
    }
    // the walk: corbelled or plain, merlons all round
    const band = H(13) < 0.65;
    crenellate(f, 0, 0, W, L, wallTop, [true, true, true, true], wallTint, band, idx);
    const walk = band ? wallTop + 0.01 : wallTop;
    let top = walk + 0.55 + 0.72;
    // some towers carry the stair up into a caphouse on one corner, under a slate cap
    let bx = 0;
    let bz = 0;
    if (H(12) < 0.5) {
      const cw = Math.max(1.5, Math.min(2.2, Math.min(W, L) * 0.34));
      const sx = H(14) < 0.5 ? -1 : 1;
      const sz = H(15) < 0.5 ? -1 : 1;
      const cx = sx * (W / 2 - 0.5 - cw / 2);
      const cz = sz * (L / 2 - 0.5 - cw / 2);
      const capH = 2.3 + H(16) * 0.4;
      boxIn(trim, f, cx, walk + capH / 2 - 0.05, cz, cw, capH + 0.1, cw, colOf(wallTint, wall));
      top = Math.max(top, pyramidRoof(f, cx, cz, cw, cw, walk + capH, roof));
      bx = -sx * W * 0.12;
      bz = -sz * L * 0.12;
    }
    // the watch's signal brazier, on the walk (the outdoor lights' iron; its fire is settlementGlow's)
    if (inp.outdoorLights) {
      const [wx, wz] = f.at(bx, bz);
      ironBrazier(`wt${idx}`, wx, walk, wz, 'watch', 0, 'Signal Brazier', walk);
    }
    lotTops.set(idx, top);
  };

  // ===========================================================================
  // CASTLE PIECES
  // ===========================================================================

  /**
   * QUOINS: dressed blocks up the open corners of a frame-local rect, long
   * and short in turn so each face shows the alternation, standing a few
   * centimetres proud of both faces. A corner built into another block
   * (`buried` just outside it) has none. Only where the style dresses its
   * rubble (look.quoins).
   */
  const quoins = (
    f: Frame, lcx: number, lcz: number, W: number, L: number, y0: number, y1: number, tint: RGB, key: number,
    buried: (lx: number, lz: number) => boolean,
  ) => {
    if (!look.quoins) return;
    const course = 0.5;
    const n = Math.floor((y1 - y0) / course);
    if (n < 2) return;
    const t = 0.035;
    for (const [sx, sz] of [[1, 1], [1, -1], [-1, 1], [-1, -1]] as const) {
      const cx = lcx + (sx * W) / 2;
      const cz = lcz + (sz * L) / 2;
      if (buried(cx + sx * 0.6, cz + sz * 0.6) || buried(cx + sx * 0.6, cz - sz * 0.3) || buried(cx - sx * 0.3, cz + sz * 0.6)) continue;
      for (let i = 0; i < n; i++) {
        const long = (i + key) % 2 === 0;
        const a = long ? 0.95 : 0.52;
        const b = long ? 0.52 : 0.95;
        boxIn(trim, f, cx + sx * (t - a / 2), y0 + (i + 0.5) * course, cz + sz * (t - b / 2), a, course - 0.035, b,
          dressCol(tint, key + i, 1));
      }
    }
  };

  /** The template ring's curtain: battered foot, walk, outer parapet with
   *  merlons, a low inner parapet, slits. Not pickable (it never was). */
  const curtainWall = (slot: LayoutBuilding, ground: number, idx: number) => {
    const alongX = slot.w >= slot.l;
    const f = new Frame(slot.x, slot.z, -slot.angle * DEG + (alongX ? 0 : Math.PI / 2));
    const len = Math.max(slot.w, slot.l);
    const T = Math.min(slot.w, slot.l);
    const H = 6.6 + (curtainLevel - 1) * 1.1;
    const gr = slot.town_ring && keepLot ? { cx: keepLot.x, cz: keepLot.z } : grounds;   // (a works-built ring faces away from the KEEP, not the town's centre)
    const out = Math.sign((slot.x - gr.cx) * f.ez[0] + (slot.z - gr.cz) * f.ez[2]) || 1;
    curtainRun(f, len, T, H, ground, 0, trim, null, stoneJit(idx), out, idx, 6);
  };

  /** A curtain run's level COURSES along its frame's X (`len` centred on
   *  0). On real ground (benched) the wall follows the natural ground
   *  STEPPED: ~4 m pieces, each one's foot sunk under the lowest ground
   *  beneath it and its top H over its mean ground in WALL_STEP courses,
   *  neighbours that come out level joined — never a wall hovering over a
   *  dip or buried in a rise. Off it, one course on `ground` as ever. */
  const WALL_STEP = 0.6;
  const wallCourses = (f: Frame, len: number, T: number, H: number, ground: number) => {
    const one = [{ c: 0, l: len, foot: ground, top: ground + H }];
    if (!benched) return one;
    const n = Math.max(1, Math.round(len / 4));
    const out: typeof one = [];
    for (let i = 0; i < n; i++) {
      const a = -len / 2 + (i * len) / n;
      const l = len / n;
      let lo = Infinity;
      let sum = 0;
      let k = 0;
      for (let j = 0; j <= 8; j++) {
        for (const o of [-T / 2, 0, T / 2]) {
          const h = groundAt(...f.at(a + (l * j) / 8, o));
          lo = Math.min(lo, h);
          sum += h;
          k++;
        }
      }
      const top = ground + H + Math.round((sum / k - ground) / WALL_STEP) * WALL_STEP;
      const prev = out[out.length - 1];
      if (prev && Math.abs(prev.top - top) < 0.01) {
        prev.c += l / 2;
        prev.l += l;
        prev.foot = Math.min(prev.foot, lo - 0.3);
      } else out.push({ c: a + l / 2, l, foot: lo - 0.3, top });
    }
    return out;
  };
  /** A curtain run drawn course by course (wallCourses): its body (`ext`
   *  longer than the run, half at each end), the battered foot 4 cm short
   *  of it, the parapet with merlons on its `out` side, the inner parapet,
   *  slits every `every` m. `onBody` is called after each body box. */
  const curtainRun = (
    f: Frame, len: number, T: number, H: number, ground: number, ext: number,
    bucket: Bucket, onBody: (() => void) | null, tint: RGB, out: number, key: number, every: number,
  ) => {
    const courses = wallCourses(f, len, T, H, ground);
    if (wallMul < 1) tint = mulRGB(tint, wallMul);
    const col = colOf(tint, look.wall, wxOf(WX.FOOT));
    const last = courses.length - 1;
    courses.forEach((q, i) => {
      const e0 = i === 0 ? ext / 2 : 0;
      const e1 = i === last ? ext / 2 : 0;
      const c = q.c + (e1 - e0) / 2;
      const L = q.l + e0 + e1;
      boxIn(bucket, f, c, (q.foot + q.top) / 2, 0, L, q.top - q.foot, T, col);
      onBody?.();
      // The battered foot stops 2 cm short of the wall's ends: flush with them,
      // its end faces lay over the wall's own in one plane and flickered where
      // a run's end stands clear of its tower (zfight bench, 2026-09-23).
      boxIn(batter, f, c, q.foot + 0.7, 0, L - 0.04, 1.8, T + 1.3, colOf(mulRGB(tint, 0.9), look.wall, wxOf(WX.FOOT)));
      if (cutTop === undefined && curtainLevel >= 2) boxIn(trim, f, c, q.top - 0.55, out * (T / 2 + 0.08), L, 0.24, 0.24, dressCol(tint, key, 0.88, wxOf(WX.HIGH)));
      if (cutTop === undefined && curtainLevel >= 3) boxIn(trim, f, c, q.top - 0.16, out * (T / 2 + 0.2), L, 0.34, 0.42, dressCol(tint, key + 2, 0.84, wxOf(WX.HIGH)));
      crenellate(f, c, 0, L, T, q.top, out > 0 ? [false, false, true, false] : [false, false, false, true], tint, false, key);
      boxIn(trim, f, c, q.top + 0.25, -out * (T / 2 - 0.18), L, 0.5, 0.36, colOf(tint, look.wall, wxOf(WX.HIGH)));
      if (wallsRuined && i % 2 === 0) boxIn(trim, f, c, q.foot + 0.48, out * (T / 2 + 0.85), 0.95, 0.5, 0.75, colOf(mulRGB(tint, 0.84), WALL.ROUGH, wxOf(WX.FOOT)));
      if (besieged) {
        const [hx, hz] = f.at(c, 0);
        const o = f.dir(0, 0, out);
        hoardRun(timberPut, hx, hz, f.ex[0], f.ex[2], o[0], o[2], L, q.top, T);
      }
    });
    const n = Math.max(1, Math.floor(len / every));
    const loop = resolveWindow(LOOP_CURTAIN);
    for (let i = 0; i < n; i++) {
      const along = ((i + 0.5) / n - 0.5) * len;
      const q = courses.find((q) => along <= q.c + q.l / 2) ?? courses[last];
      castleWindow(f, along, out * (T / 2), 0, out, q.top - H * 0.5 - midOf(loop), loop, key, false, i);
    }
  };

  /** The template gatehouse: a pickable block with a passage through it, two
   *  turrets flanking the outer arch, a string course, a corbelled parapet. */
  const gatehouse = (slot: LayoutBuilding, idx: number, ground: number) => {
    const f = new Frame(slot.x, slot.z, -slot.angle * DEG);
    const W = slot.w;
    const L = slot.l;
    const H = 8.6 + (curtainLevel - 1) * 0.9;
    const tint = wallMul < 1 ? mulRGB(stoneJit(idx + 50), wallMul) : stoneJit(idx + 50);
    const col = colOf(tint, look.wall, wxOf(WX.FOOT));
    const gr = slot.town_ring && keepLot ? { cx: keepLot.x, cz: keepLot.z } : grounds;
    const out = Math.sign((slot.x - gr.cx) * f.ez[0] + (slot.z - gr.cz) * f.ez[2]) || -1;
    const [wx, wz] = f.at(0, 0);
    body.put(f.ex, UP, W, H, L, [wx, ground + H / 2, wz], col);
    bodySlots.push(slot);
    bodyLotIndex.push(idx);
    const plinthCol = dressCol(tint, idx + 50, 0.88, wxOf(WX.FOOT));
    const aw = Math.min(3.6, W * 0.36);
    // (PLAN_CT2 D1) the plinth either side of the passage, never across it: the way runs level through the arch
    const pw = (W + 0.6 - aw) / 2;
    for (const s of [-1, 1]) boxIn(trim, f, s * (aw + pw) / 2, ground + 0.35, 0, pw, 1.3, L + 0.6, plinthCol);
    footing(trim, f, 0, 0, W + 0.6, L + 0.6, ground - 0.3, plinthCol);
    if (look.courses) boxIn(trim, f, 0, ground + H * 0.62, 0, W + 0.3, 0.3, L + 0.3, dressCol(tint, idx + 51, 0.9, wxOf(WX.HIGH)));
    crenellate(f, 0, 0, W, L, ground + H, [true, true, true, true], tint, true, idx);
    quoins(f, 0, 0, W, L, ground + 1.0, ground + H - 0.7, tint, idx, () => false);
    for (const s of [-1, 1]) {
      const [lx, lz] = f.at(0, s * (L / 2));
      const N = normV(f.dir(0, 0, s));
      landings.push({ x: lx, z: lz, nx: N[0], nz: N[2], y: ground, w: aw });
    }
    const loop = resolveWindow(LOOP_GATE);
    for (const s of [-1, 1]) {
      onFace(gateArches, f, 0, s * (L / 2), 0, s, ground + 0.02, aw, aw / 0.72);
      ringOnFace(f, 0, s * (L / 2), 0, s, ground + 0.02, aw, aw / 0.72, 0.45, ringTint());
      // a slit either side above the arch
      for (const t of [-1, 1]) {
        castleWindow(f, t * W * 0.28, s * (L / 2), 0, s, ground + H * 0.78 - midOf(loop), loop, idx + 50, false, s * 2 + t);
      }
    }
    for (const sx of [-1, 1]) {
      const [tx, tz] = f.at(sx * (W / 2 - 0.2), out * (L / 2 - 0.6));
      drumTower(tx, tz, 3.8, ground, H + 2.2, { roof: conedTop('gate'), flag: flatFlag('gate'), key: idx * 3 + sx, wall: true });
    }
    // the lord's banner hung over the outer arch
    const ah = aw / 0.72;
    if (H - ah > 3.2) hangBanner(f, 0, out * (L / 2), 0, out, ground + H - 0.75, Math.min(2.8, H - ah - 1.2), 1.5);
    // THE GATE'S LIGHTS (the room-lighting epic): a torch either side of
    // each arch — outside between the arch and its turret, inside to the
    // bailey — and a cresset on its merloned roof, on the bailey half (the
    // turrets hold the field corners). Watch: lit all night.
    if (inp.outdoorLights) {
      const ty = ground + Math.min(3.0, ah * 0.6);
      // Outside, on each turret's flank toward the road (the arch's dressed
      // ring — 0.68 of its width a side — leaves no wall between it and a
      // turret to hang a bracket on).
      for (const sx of [-1, 1]) {
        const tcx = sx * (W / 2 - 0.2);
        const tcz = out * (L / 2 - 0.6);
        const bx = -sx * Math.SQRT1_2;
        const bz = out * Math.SQRT1_2;
        const [wx, wz] = f.at(tcx + bx * 1.9, tcz + bz * 1.9);
        const N = normV(f.dir(bx, 0, bz));
        torchBracket(`g${idx}:o${sx}`, wx, ty, wz, N[0], N[2], 'watch', 0, 'Torch Bracket', ground, !wallsRuined && (!wallsDecay || sx > 0));
      }
      // Inside, on the bailey face either side of its arch's ring.
      const t = aw * 0.68 + 0.3;
      if (t + 0.3 < W / 2) {
        const N = normV(f.dir(0, 0, -out));
        for (const sx of [-1, 1]) {
          const [wx, wz] = f.at(sx * t, -out * (L / 2));
          torchBracket(`g${idx}:i${sx}`, wx, ty, wz, N[0], N[2], 'watch', 0, 'Torch Bracket', ground, !wallsRuined && (!wallsDecay || sx > 0));
        }
      }
      const [cx, cz] = f.at(W * 0.22, -out * (L / 2 - 1.3));
      // (on the walk crenellate lays: a hair over the body under its corbels)
      ironCresset(`g${idx}:c`, cx, ground + H + 0.01, cz, 'watch', 0, 'Cresset', ground + H + 0.01, !wallsRuined && !wallsDecay);
    }
  };

  /** How far a keep block's body stands inside its footprint, keyed on its
   *  centre (no two blocks' faces coplanar). */
  const blockInset = (b: MassingBlock): number => {
    const cx = b.centre ? b.centre[0] : (b.x1 + b.x2) / 2;
    const cz = b.centre ? b.centre[1] : (b.y1 + b.y2) / 2;
    return 0.04 + hash01(cx * 3.1, cz * 2.3) * 0.08;
  };

  /** A rectangular stone block of the keep (range, box tower, gate): the
   *  pickable body, plinth, string course, and its crown. */
  const keepBlock = (
    slot: LayoutBuilding, idx: number, f: Frame, b: MassingBlock, ground: number,
    gateFace: number, buried: (lx: number, lz: number) => boolean,
    door: { face: number; along: number } | null, key: number, ledge?: LedgeFn,
    served = false,
    clearOfPlan?: (lx: number, lz: number, y0: number, y1: number, half: number) => boolean,
    filled = false,
    dry = false,
  ) => {
    // `dry` (Phase S, keepLedgeMask): a block another shell draws beside
    // this one — nothing of it is drawn; its ledges only go into `ledge`'s
    // record (ledgeDry), so this shell's ledges stop where its begin.
    // Plinth, string courses and eaves course: through the keep's shared
    // ledges (keepMassing) so two blocks' mouldings meet rather than overlap;
    // a lone block (plainKeep) lays them as plain boxes.
    const lay: LedgeFn = ledge ?? ((lx, y, lz, w, h, l, c) => boxIn(trim, f, lx, y, lz, w, h, l, c));
    const bw = b.x2 - b.x1;
    const bl = b.y2 - b.y1;
    const ox = (b.x1 + b.x2) / 2;
    const oz = (b.y1 + b.y2) / 2;
    const inset = blockInset(b); // no two faces coplanar
    const W = bw - inset;
    const L = bl - inset;
    const bodyH = b.kind === 'tower' ? b.h + 1.2 : b.h;
    const storeyH = 3.4;
    const tint = stoneJit(key);
    // THE FLOOR LINES: the plan's storey floors over grade when the block
    // is served them (backend keep_dims `floors`, the storey views' own
    // rule), else the old ladder (4.4 m, then every 3.4). The weathering
    // hangs streaks under the LADDER's courses (WX.COURSED, archSurface), so
    // a block coursed at its own floors weathers from its top and foot only.
    const floorLines = b.floors && b.floors.length > 1 ? b.floors.slice(1) : b.floors ? [] : null;
    // ABOVE THE ROOMS (see KEEP_UPPER_STOREYS): the block's own height is
    // the plan's exterior, and where it stands higher than the deck over its
    // top storey, storeys of the old ladder go on up it.
    const upperLines: number[] = [];
    if (floorLines && KEEP_UPPER_STOREYS === 'rolled' && b.deck !== undefined) {
      for (let y = b.deck; y < bodyH - 1.5; y += storeyH) upperLines.push(y);
    }
    const col = colOf(tint, look.wall, wxOf(look.courses && bodyH > 5.9 && !floorLines ? WX.COURSED : WX.FOOT));
    const [wx, wz] = f.at(ox, oz);
    // (Phase S) cut: the body to the cut, its foot weathered but no streaks
    // (drumTower), and its cap; nothing over it, a walk on its top included
    // (drumTower)
    const Hb = cutH(ground, bodyH);
    const cut = cutTop !== undefined;
    // (bugs-1124 L4) PIERCED (inp.keepPierceGates): the gate's passage runs
    // through it, face to face: cheek piers either side of its arch and a
    // lintel over it, full depth, each a body instance; the vault and the
    // rings go on below. Its plinth already stops either side of the arch.
    const gateAw = Math.min(3.4, faceLen(gateFace, W, L) * 0.62);
    const gateAh = Math.min(bodyH * 0.62, gateAw / 0.72);
    const pierce = inp.keepPierceGates === true && b.kind === 'gate' && !cut && !dry;
    const gAlong = door && door.face === gateFace ? door.along : 0;
    const gx = gateFace < 2; // the face runs along local z, the passage along x
    const Dg = gx ? W : L;
    if (pierce) {
      const FL = faceLen(gateFace, W, L);
      const piece = (u0: number, u1: number, y0: number, y1: number) => {
        if (u1 - u0 < 0.02 || y1 - y0 < 0.02) return;
        const [px, pz] = f.at(...(gx ? [ox, oz + (u0 + u1) / 2] : [ox + (u0 + u1) / 2, oz]) as [number, number]);
        body.put(f.ex, UP, gx ? Dg : u1 - u0, y1 - y0, gx ? u1 - u0 : Dg, [px, (y0 + y1) / 2, pz], col);
        bodySlots.push(slot);
        bodyLotIndex.push(idx);
      };
      piece(-FL / 2, gAlong - gateAw / 2, ground, ground + bodyH);
      piece(gAlong + gateAw / 2, FL / 2, ground, ground + bodyH);
      piece(gAlong - gateAw / 2, gAlong + gateAw / 2, ground + 0.02 + gateAh, ground + bodyH);
    }
    if (dry || pierce) {
      // (drawn by its own shell; or pierced, above)
    } else if (cut) {
      body.put(f.ex, UP, W, Hb, L, [wx, ground + Hb / 2, wz], colOf(tint, look.wall, wxOf(WX.CUT_FOOT)));
      cutCap(0, f.ex, W, L, wx, ground + Hb, wz, tint, key);
    } else body.put(f.ex, UP, W, bodyH, L, [wx, ground + bodyH / 2, wz], col);
    /** (Phase S) A course centred at `y` (world) stands clear of the cut:
     *  within 0.25 m of it, storey L's own dressing owns the floor line. */
    const courseKept = (y: number) => !cut || y < (cutTop as number) - 0.25;
    if (!dry && !pierce) {
      bodySlots.push(slot);
      bodyLotIndex.push(idx);
    }
    // (Phase S) a gate's arch straddling the cut is DROPPED whole (never
    // squashed: the arch would pop taller a storey up), its plinth then
    // unbroken and no door drawn in it
    const gateGone = b.kind === 'gate' && archUnderCut(ground + 0.02, gateAh, gateAh) === null;
    if (b.kind === 'gate' && !gateGone) {
      // (PLAN_CT2 D1, ct00) a gate's plinth stops either side of its arch, never across it: the way (and a bridge's
      // deck run on to it) meets the passage at its floor
      const along = door && door.face === gateFace ? door.along : 0;
      const aw = Math.min(3.4, faceLen(gateFace, W, L) * 0.62);
      const span = gateFace < 2 ? L + 0.5 : W + 0.5;
      for (const [s0, s1] of [[-span / 2, along - aw / 2], [along + aw / 2, span / 2]]) {
        if (s1 - s0 < 0.05) continue;
        const [m, n] = [(s0 + s1) / 2, s1 - s0];
        if (gateFace < 2) lay(ox, ground + 0.3, oz + m, W + 0.5, 1.2, n, dressCol(tint, key, 0.88, wxOf(WX.FOOT)));
        else lay(ox + m, ground + 0.3, oz, n, 1.2, L + 0.5, dressCol(tint, key, 0.88, wxOf(WX.FOOT)));
      }
    } else lay(ox, ground + 0.3, oz, W + 0.5, 1.2, L + 0.5, dressCol(tint, key, 0.88, wxOf(WX.FOOT)));
    if (!dry) footing(trim, f, ox, oz, W + 0.5, L + 0.5, ground - 0.3, dressCol(tint, key, 0.88, wxOf(WX.FOOT)));
    const roofKind = b.roof ?? (b.kind === 'range' ? 'gable' : 'merlons');
    // string courses at each floor line
    if (look.courses) {
      if (floorLines) {
        for (const y of [...floorLines, ...upperLines]) {
          if (y >= bodyH - 1.5) break;
          if (!courseKept(ground + y) || (pierce && y - 0.12 < gateAh + 0.02)) continue;
          const cc = dressCol(tint, key, 0.9, wxOf(WX.HIGH));
          // A plan window rising through the floor line (an open-roof hall's
          // great window, crowned up to 6 m over its floor) breaks the
          // course: laid face by face, it stops clear of the window.
          const cuts = clearOfPlan ? courseGaps(ox, oz, W, L, (lx, lz) => !clearOfPlan(lx, lz, y - 0.12, y + 0.12, 0.02)) : null;
          if (!cuts) {
            lay(ox, ground + y, oz, W + 0.22, 0.24, L + 0.22, cc);
            continue;
          }
          for (const s of cuts) lay(s.x, ground + y, s.z, s.w, 0.24, s.l, cc);
        }
      } else {
        for (let y = 4.4; y < bodyH - 1.5; y += storeyH) {
          if (!courseKept(ground + y) || (pierce && y - 0.12 < gateAh + 0.02)) continue;
          lay(ox, ground + y, oz, W + 0.22, 0.24, L + 0.22, dressCol(tint, key, 0.9, wxOf(WX.HIGH)));
        }
      }
    }
    if (dry) {
      // its crown's ledges only: the corbel band (crenellate with no edge
      // lays just that), or the eaves course
      if (cut) return;
      if (roofKind === 'merlons') crenellate(f, ox, oz, W, L, ground + bodyH, [false, false, false, false], tint, b.kind !== 'gate', key, ledge);
      else if (roofKind === 'gable' || roofKind === 'hip') lay(ox, ground + bodyH - 0.45, oz, W + 0.32, 0.4, L + 0.32, dressCol(tint, key, 0.88, wxOf(WX.HIGH)));
      return;
    }
    quoins(f, ox, oz, W, L, ground + 0.9, cut ? ground + Hb : ground + bodyH - (roofKind === 'merlons' ? 0.75 : 0.45), tint, key, buried);
    if (cut) {
      // (Phase S) no parapet, eaves or roof over the cut
    } else if (roofKind === 'merlons') {
      crenellate(f, ox, oz, W, L, ground + bodyH, [true, true, true, true], tint, b.kind !== 'gate', key, ledge);
    } else if (roofKind === 'gable' || roofKind === 'hip') {
      // The eaves course, its top a quarter-metre under the wall-head: any
      // higher and it stood through the roof slope beyond the wall line.
      lay(ox, ground + bodyH - 0.45, oz, W + 0.32, 0.4, L + 0.32, dressCol(tint, key, 0.88, wxOf(WX.HIGH)));
      // a gate or porch turns its gable end out over the arch
      const alongX = b.kind === 'gate' ? gateFace < 2 : W >= L;
      const span = alongX ? L : W;
      const pitch = Math.min(46 * DEG, Math.atan(Math.min(6, span * 0.45) / (span / 2)));
      const roof: RoofSpec = { style: castleRoof, tint: castleRoofTint, pitch, eave: 0.45, gableOv: 0.3, thick: 0.14 };
      if (roofKind === 'hip' && Math.min(W, L) / Math.max(W, L) > 0.8) pyramidRoof(f, ox, oz, W, L, ground + bodyH, roof);
      else gableRoof(f, ox, oz, W, L, ground + bodyH, alongX, roof, look.wall, tint);
    }
    // openings: the gate's arch on its OUTER face, windows and slits elsewhere
    if (b.kind === 'gate') {
      if (gateGone) return;
      const k = gateFace;
      const along = door && door.face === k ? door.along : 0;
      const [px, pz] = facePoint(k, ox, oz, W, L, along);
      const aw = gateAw;
      drawnDoor(idx, f, px, pz, FACE_N[k][0], FACE_N[k][1], 0.2, !!door, aw, { y: ground, out: 0 });
      const ah = gateAh;
      // A keep's gate is its great entrance: its head is the entrance's
      // door style (castleDoors KEEP_ENTRANCE_KEY), as the storeys' own.
      const gseed = castleDoorSeed(slot, `lot:${idx}`);
      const gHead = pickDoorStyle(gseed, castleDoorWeights(gseed, windowArchOf(slot.style)), KEEP_ENTRANCE_KEY, true);
      if (pierce) {
        // (bugs-1124 L4) no dark mouth: the vault through the block, and its
        // dressed ring on BOTH faces (the inner one meets the room's doorway)
        const N = normV(f.dir(FACE_N[k][0], 0, FACE_N[k][1]));
        const [cx, cz] = f.at(...(gx ? [ox, oz + along] : [ox + along, oz]) as [number, number]);
        const t = ringTint();
        const vt = mulRGB(t, 0.82);
        (gHead === 'pointed' ? gateVaultsPointed : gateVaults).put(cross(UP, N), UP, aw, ah, Dg, [cx, ground + 0.02, cz], [vt[0], vt[1], vt[2], 1]);
        for (const kk of [k, k ^ 1]) {
          const [qx, qz] = facePoint(kk, ox, oz, W, L, along);
          if (gHead === 'pointed') {
            const Nk = normV(f.dir(FACE_N[kk][0], 0, FACE_N[kk][1]));
            const [qwx, qwz] = f.at(qx, qz);
            archRingsPointed.put(cross(UP, Nk), UP, aw, ah, 0.45, [qwx, ground + 0.02, qwz], [t[0], t[1], t[2], 1]);
          } else ringOnFace(f, qx, qz, FACE_N[kk][0], FACE_N[kk][1], ground + 0.02, aw, ah, 0.45, t);
        }
      } else if (gHead === 'pointed') {
        onFace(gateArchesPointed, f, px, pz, FACE_N[k][0], FACE_N[k][1], ground + 0.02, aw, ah);
        const N = normV(f.dir(FACE_N[k][0], 0, FACE_N[k][1]));
        const [gwx, gwz] = f.at(px, pz);
        const t = ringTint();
        archRingsPointed.put(cross(UP, N), UP, aw, ah, 0.45, [gwx, ground + 0.02, gwz], [t[0], t[1], t[2], 1]);
      } else {
        onFace(gateArches, f, px, pz, FACE_N[k][0], FACE_N[k][1], ground + 0.02, aw, ah);
        ringOnFace(f, px, pz, FACE_N[k][0], FACE_N[k][1], ground + 0.02, aw, ah, 0.45, ringTint());
      }
      // the lord's banner over the gate, where the gate block stands tall enough
      if (!cut && bodyH - ah > 3.6) {
        hangBanner(f, px, pz, FACE_N[k][0], FACE_N[k][1], ground + bodyH - 0.8, Math.min(3.2, bodyH - ah - 1.4), Math.min(1.8, aw * 0.6));
      }
      return;
    }
    // (Phase S) the great door under the cut: fitted lower, or not drawn
    const doorH = door ? archUnderCut(ground + 0.9, 1.9 / 0.7, 2.0) : null;
    if (door && doorH !== null) {
      const [nx, nz] = FACE_N[door.face];
      const [px, pz] = facePoint(door.face, ox, oz, W, L, door.along);
      // (its sill: the outermost of the three steps below, 0.42 x 3 + 0.05 out from the face)
      drawnDoor(idx, f, px, pz, nx, nz, 1.31, true, 1.9 + 1.4, { y: ground, out: 1.31 });
      const dw = 1.9;
      const lift = 0.9;
      // Its head: the castle's door style for the keep's great entrance —
      // the same key the interior's entrance takes (castleDoors), so the
      // arch seen from the bailey is the one stood under inside.
      const seed = castleDoorSeed(slot, `lot:${idx}`);
      const head = pickDoorStyle(seed, castleDoorWeights(seed, windowArchOf(slot.style)), KEEP_ENTRANCE_KEY, true);
      if (head === 'pointed') {
        onFace(archDoorsPointed, f, px, pz, nx, nz, ground + lift, dw, doorH);
        const N = normV(f.dir(nx, 0, nz));
        const [wx, wz] = f.at(px, pz);
        const t = ringTint();
        archRingsPointed.put(cross(UP, N), UP, dw, doorH, 0.3, [wx, ground + lift, wz], [t[0], t[1], t[2], 1]);
      } else {
        onFace(archDoors, f, px, pz, nx, nz, ground + lift, dw, doorH);
        ringOnFace(f, px, pz, nx, nz, ground + lift, dw, doorH, 0.3, ringTint());
      }
      // three steps up to the raised threshold
      for (let s = 0; s < 3; s++) {
        const depth = 0.42 * (3 - s);
        const [sx, sz] = facePoint(door.face, ox, oz, W, L, door.along, depth / 2 + 0.05);
        const wAcross = dw + 1.4 - s * 0.2;
        boxIn(trim, f, sx, ground + (lift * (s + 1)) / 3 - lift / 6, sz,
          door.face < 2 ? depth : wAcross, lift / 3 + 0.02, door.face < 2 ? wAcross : depth,
          dressCol(tint, key + s, 0.84));
      }
    }
    // The plan's own windows are drawn by keepMassing (`place`); the
    // rolled grid below is for a keep served none — and, above the rooms'
    // deck (KEEP_UPPER_STOREYS), for the storeys of the ladder that go on up
    // the plan's exterior — both in the plan windows' own vocabulary
    // (render/castleWindows.ts): single lights, and loops. A keep served its
    // FACADE FILL (`filled`: backend keep_dims `facade_windows`, drawn with
    // the plan's own) rolls no lights: the fill lights those storeys, on the
    // plan's own columns. Their COURSES (upperLines, above) stay.
    const light = resolveWindow(ROLLED_LIGHT);
    if (served) {
      if (filled) return;
      const litU = hash01(key * 2.7 + night * 0.113, 1.1) < 0.6;
      const lightLay = windowLayout(light, winArch);
      for (let k = 0; k < 4; k++) {
        const [nx, nz] = FACE_N[k];
        const len = faceLen(k, W, L);
        const bays = Math.max(1, Math.floor(len / (b.kind === 'tower' ? 3.2 : 3.6)));
        upperLines.forEach((line, st) => {
          const floor = ground + line;
          if (line + light.head > bodyH - 0.6) return;
          for (let i = 0; i < bays; i++) {
            const along = ((i + 0.5) / bays - 0.5) * len;
            const [qx, qz] = facePoint(k, ox, oz, W, L, along, 0.6);
            if (buried(qx, qz)) continue;
            if (hash01(key * 1.3 + i * 0.7, (st + 20) * 3.3 + k) < 0.15) continue;
            const [px, pz] = facePoint(k, ox, oz, W, L, along);
            // A plan window reaching up into the rolled storeys (an open-roof
            // hall's, a chapel's, up to its eaves) keeps its wall: no rolled
            // light stands in or over it.
            if (clearOfPlan && !clearOfPlan(px, pz, line + light.sill - 0.1, line + lightLay.top, lightLay.outer)) continue;
            const lit = litU && hash01(key + i + night * 0.113, (st + 20) * 1.7 + k * 2.3) < 0.5;
            castleWindow(f, px, pz, nx, nz, floor, light, key + i, lit, (st + 20) * 5 + k * 17 + i);
          }
        });
      }
      return;
    }
    const tower = b.kind === 'tower';
    const lit = hash01(key * 2.7 + night * 0.113, 1.1) < 0.6;
    const loop = resolveWindow(ROLLED_LOOP);
    for (let k = 0; k < 4; k++) {
      const [nx, nz] = FACE_N[k];
      const len = faceLen(k, W, L);
      const bays = Math.max(1, Math.floor(len / (tower ? 3.2 : 3.6)));
      for (let st = 0; st * storeyH + 1.2 < bodyH - 1.2; st++) {
        // the old grid's centre lines: 2.2 m at grade, then mid-storey up the
        // ladder (a light's floor then lands on the ladder's floor line)
        const y = ground + (st === 0 ? 2.2 : 4.4 + (st - 1) * storeyH + storeyH * 0.5);
        if (y > ground + bodyH - 1.4) break;
        for (let i = 0; i < bays; i++) {
          const along = ((i + 0.5) / bays - 0.5) * len;
          if (door && door.face === k && Math.abs(door.along - along) < 2.2) continue;
          const [px, pz] = facePoint(k, ox, oz, W, L, along);
          const [qx, qz] = facePoint(k, ox, oz, W, L, along, 0.6);
          if (buried(qx, qz)) continue;
          const slit = tower || st === 0;
          if (hash01(key * 1.3 + i * 0.7, st * 3.3 + k) < (slit ? 0.35 : 0.15)) continue;
          const win = slit ? loop : light;
          const litW = !slit && lit && hash01(key + i + night * 0.113, st * 1.7 + k * 2.3) < 0.5;
          castleWindow(f, px, pz, nx, nz, y - midOf(win), win, key + i, litW, st * 5 + k * 17 + i);
        }
      }
    }
  };

  /**
   * The curtain a walled plan brings is written as axis-aligned boxes only,
   * so a diagonal run arrives as a staircase of bounding boxes (each the
   * bbox of one equal piece of the run). Read the run back from them — the
   * piece centres lie ON the run's centreline, consecutive centres step by
   * one piece — and build the wall along its true line, pickable like the
   * block it stands for. An axis-aligned run is its one box already.
   */
  const wallRuns = (blocks: MassingBlock[]): { a: [number, number]; b: [number, number]; T: number; h: number }[] => {
    const out: { a: [number, number]; b: [number, number]; T: number; h: number }[] = [];
    let i = 0;
    while (i < blocks.length) {
      const run = [blocks[i]];
      const sz = (m: MassingBlock) => [m.x2 - m.x1, m.y2 - m.y1];
      const ctr = (m: MassingBlock): [number, number] => [(m.x1 + m.x2) / 2, (m.y1 + m.y2) / 2];
      while (i + run.length < blocks.length) {
        const prev = run[run.length - 1];
        const next = blocks[i + run.length];
        const [pw, pl] = sz(prev);
        const [nw, nl] = sz(next);
        const [px, pz] = ctr(prev);
        const [nx, nz] = ctr(next);
        const step = Math.hypot(nx - px, nz - pz);
        const same = Math.abs(pw - nw) < 0.08 && Math.abs(pl - nl) < 0.08;
        if (!same || step < 0.3 || step > Math.max(pw, pl)) break;
        if (run.length >= 2) {
          const [ax, az] = ctr(run[0]);
          const [bx, bz] = ctr(run[1]);
          const d0 = normV([bx - ax, 0, bz - az]);
          const d1 = normV([nx - px, 0, nz - pz]);
          if (d0[0] * d1[0] + d0[2] * d1[2] < 0.995) break;
        }
        run.push(next);
      }
      const [w0, l0] = sz(run[0]);
      if (run.length === 1) {
        const [cx, cz] = ctr(run[0]);
        const alongX = w0 >= l0;
        const len = Math.max(w0, l0);
        const T = Math.min(w0, l0);
        out.push({
          a: alongX ? [cx - len / 2, cz] : [cx, cz - len / 2],
          b: alongX ? [cx + len / 2, cz] : [cx, cz + len / 2],
          T,
          h: run[0].h,
        });
      } else {
        const c0 = ctr(run[0]);
        const cn = ctr(run[run.length - 1]);
        const span = Math.hypot(cn[0] - c0[0], cn[1] - c0[1]);
        const piece = span / (run.length - 1);
        const ux = (cn[0] - c0[0]) / span;
        const uz = (cn[1] - c0[1]) / span;
        let T = Math.abs(uz) > 0.25 ? (w0 - piece * Math.abs(ux)) / Math.abs(uz) : (l0 - piece * Math.abs(uz)) / Math.abs(ux);
        if (!(T > 0.8 && T < 4)) T = 2.0;
        out.push({
          a: [c0[0] - (ux * piece) / 2, c0[1] - (uz * piece) / 2],
          b: [cn[0] + (ux * piece) / 2, cn[1] + (uz * piece) / 2],
          T,
          h: run[0].h,
        });
      }
      i += run.length;
    }
    return out;
  };

  /** The keep as its plan's massing: ranges, towers, gates and curtain.
   *
   *  THE PLAN IS THE CASTLE (backend db/keep_dims.py shell_massing): a
   *  served block carries its outline as the storey views draw it round its
   *  rooms — a tower that is a regular polygon (`sides`), a range turned with
   *  its rooms (`yaw`), every face grown to the storey views' outward wall
   *  face (x1..y2 are then the grown outline's envelope) — and its storey
   *  floors (`floors`) for its courses. The lot's `windows` are the plan's
   *  own (backend db/castle_windows.py), put on each block's grown face at
   *  their storey (servedWindows). Unserved, every block is drawn from
   *  x1..y2 with the rolled windows, as it always was. Every piece keys on
   *  its block's index in `solid`, as ever: an unchanged block keeps its
   *  shade and its rolls. */
  // (12-02) a generator: a keep's blocks a step at a time (buildSettlementStructuresSteps)
  const keepMassing = function* (slot: LayoutBuilding, idx: number, ground: number): Generator<void, void> {
    const f = new Frame(slot.x, slot.z, -slot.angle * DEG);
    const blocks = slot.massing ?? [];
    const solid = blocks.filter((b) => b.kind !== 'wall');
    const walls = blocks.filter((b) => b.kind === 'wall');
    const centreOf = (b: MassingBlock): [number, number] =>
      b.centre ? [b.centre[0], b.centre[1]] : [(b.x1 + b.x2) / 2, (b.y1 + b.y2) / 2];
    let mx = 0;
    let mz = 0;
    for (const b of solid) {
      yield;
      const [cx, cz] = centreOf(b);
      mx += cx;
      mz += cz;
    }
    if (solid.length) {
      mx /= solid.length;
      mz /= solid.length;
    }
    const isCyl = (b: MassingBlock) => b.kind === 'tower' && b.shape === 'cyl';
    const isPoly = (b: MassingBlock) => !!(b.sides && b.sides >= 3 && b.centre && b.radius);
    const isRound = (b: MassingBlock) => isCyl(b) || isPoly(b);
    /** The ground a block stands on: on real ground (benched) the ground
     *  under its middle — its own served bench (the house core one, each
     *  curtain gatehouse and tower its own) — else the keep's one ground. */
    const groundOf = (b: MassingBlock): number => {
      if (!benched) return ground;
      const [cx, cz] = centreOf(b);
      return groundAt(...f.at(cx, cz));
    };
    const isTurned = (b: MassingBlock) => !isPoly(b) && b.yaw !== undefined && !!b.centre && !!b.length && !!b.depth;
    /** Each block's drawing frame and rect in it: the keep's own frame and
     *  its box, or — a turned block — a frame of its own (as wallRuns gives
     *  a diagonal curtain run) with the block centred on it. */
    interface BlockGeo {
      f: Frame;
      ox: number;
      oz: number;
      W: number;
      L: number;
      /** The block frame's local point in the plan (the keep frame's local). */
      toPlan: (lx: number, lz: number) => [number, number];
      /** A plan direction in the block frame's local. */
      dirIn: (px: number, pz: number) => [number, number];
      turned: boolean;
    }
    const geoOf = new Map<MassingBlock, BlockGeo>();
    for (const b of solid) {
      yield;
      if (isTurned(b)) {
        const psi = (b.yaw as number) * DEG;
        const c = Math.cos(psi);
        const s = Math.sin(psi);
        const [cx, cz] = centreOf(b);
        const [wx, wz] = f.at(cx, cz);
        geoOf.set(b, {
          f: new Frame(wx, wz, f.yaw - psi),
          ox: 0,
          oz: 0,
          W: b.length as number,
          L: b.depth as number,
          toPlan: (lx, lz) => [cx + lx * c - lz * s, cz + lx * s + lz * c],
          dirIn: (px, pz) => [px * c + pz * s, -px * s + pz * c],
          turned: true,
        });
      } else {
        geoOf.set(b, {
          f,
          ox: (b.x1 + b.x2) / 2,
          oz: (b.y1 + b.y2) / 2,
          W: b.x2 - b.x1,
          L: b.y2 - b.y1,
          toPlan: (lx, lz) => [lx, lz],
          dirIn: (px, pz) => [px, pz],
          turned: false,
        });
      }
    }
    /** Is the PLAN point inside the block's outline? */
    const inside = (b: MassingBlock, lx: number, lz: number) => {
      if (isPoly(b)) {
        const n = b.sides as number;
        const a = (b.radius as number) * Math.cos(Math.PI / n);
        const rot = (b.rot ?? 0) * DEG;
        const dx = lx - (b.centre as [number, number])[0];
        const dz = lz - (b.centre as [number, number])[1];
        for (let k = 0; k < n; k++) {
          const th = rot + Math.PI / n + (2 * Math.PI * k) / n;
          if (dx * Math.cos(th) + dz * Math.sin(th) >= a) return false;
        }
        return true;
      }
      if (isCyl(b)) {
        const r = Math.min(b.x2 - b.x1, b.y2 - b.y1) / 2;
        return Math.hypot(lx - (b.x1 + b.x2) / 2, lz - (b.y1 + b.y2) / 2) < r;
      }
      const g = geoOf.get(b);
      if (g && g.turned) {
        const [cx, cz] = centreOf(b);
        const [u, v] = g.dirIn(lx - cx, lz - cz);
        return Math.abs(u) < g.W / 2 && Math.abs(v) < g.L / 2;
      }
      return lx > b.x1 && lx < b.x2 && lz > b.y1 && lz < b.y2;
    };
    /** Is a point of `self`'s own frame inside another block? */
    const buriedExcept = (self: MassingBlock) => {
      const g = geoOf.get(self);
      return (lx: number, lz: number) => {
        const [px, pz] = g ? g.toPlan(lx, lz) : [lx, lz];
        return solid.some((o) => o !== self && inside(o, px, pz));
      };
    };
    const faceOpen = (b: MassingBlock, k: number, along = 0) => {
      const g = geoOf.get(b)!;
      const [qx, qz] = facePoint(k, g.ox, g.oz, g.W, g.L, along, 0.6);
      return !buriedExcept(b)(qx, qz);
    };
    /** A gate block's OUTER face: the one opposite the face it is built
     *  against (a porch on a range, a gate tower out of a range's front) —
     *  only when that face is itself OPEN. A gate held on BOTH flanks (a
     *  curtain gatehouse between its drums, a gate between two ranges, an
     *  h-plan's gate passage between the guard rooms keep_dims derives)
     *  used to take the first flank's opposite, which was the other flank:
     *  the arch and the lord's banner were drawn inside the neighbouring
     *  masonry, and the keep door went looking for another block. Such a
     *  gate, like a free-standing one, faces away from the house's centre,
     *  over its open faces only. (backend db/keep_dims_sweep.py mirrors this
     *  as gate_out_proposed and counts the hidden arches it clears.) A
     *  turned gate reads its faces in its own frame. */
    const gateOut = (b: MassingBlock): number => {
      const open = [0, 1, 2, 3].map((k) => faceOpen(b, k));
      for (let k = 0; k < 4; k++) if (!open[k] && open[k ^ 1]) return k ^ 1;
      const g = geoOf.get(b)!;
      const [cx, cz] = centreOf(b);
      const [lx, lz] = g.dirIn(cx - mx, cz - mz);
      const d = normV([lx, 0, lz]);
      const anyOpen = open.some(Boolean);
      let best = 0;
      let score = -Infinity;
      for (let k = 0; k < 4; k++) {
        if (anyOpen && !open[k]) continue;
        const sc = FACE_N[k][0] * d[0] + FACE_N[k][1] * d[2];
        if (sc > score) {
          score = sc;
          best = k;
        }
      }
      return best;
    };

    // the keep door: the nearest open face of a range, box tower or gate
    const dp = doorOf(slot, idx);
    let doorBlock: MassingBlock | null = null;
    let doorAt: { face: number; along: number } | null = null;
    let roundDoor: { b: MassingBlock; a: number; wallR: number } | null = null;
    if (dp) {
      // A gate is entered through its outer arch; any other block at the
      // nearest point of an OPEN face (never one built against another).
      let best = Infinity;
      for (const b of solid) {
        if (isRound(b)) continue;
        const g = geoOf.get(b)!;
        const allow = b.kind === 'gate' ? [gateOut(b)] : [0, 1, 2, 3];
        const s = snapToRect(g.f, g.ox, g.oz, g.W, g.L, dp[0], dp[1], b.kind === 'gate' ? Math.max(g.W, g.L) : 1.6,
          (k, along) => allow.includes(k) && faceOpen(b, k, along));
        if (s.dist < best) {
          best = s.dist;
          doorBlock = b;
          doorAt = { face: s.face, along: s.along };
        }
      }
      if (!Number.isFinite(best)) doorBlock = null;
      // (PLAN_CT2 C1; seats 62 and 8: the sill on a curtain tower the plan enters by, the steps climbing to a blank
      // drum) a sill on a ROUND block's wall, nearer than any open face, is that tower's door: at the sill's bearing
      // from its middle (a prism's on the facet there), or the nearest bearing within 60 deg whose doorway stands
      // clear of every other block.
      const [px, pz] = f.toLocal(dp[0], dp[1]);
      for (const b of solid) {
        if (!isRound(b)) continue;
        const [cx, cz] = centreOf(b);
        const faceted = isPoly(b) && ((b.sides as number) < 12 || towerFaceted);
        const r = isPoly(b) ? (b.radius as number) : (b.x2 - b.x1 + (b.y2 - b.y1)) / 4;
        const n = faceted ? (b.sides as number) : 0;
        const wallR = faceted ? r * Math.cos(Math.PI / n) : r;
        const dist = Math.abs(Math.hypot(px - cx, pz - cz) - wallR);
        if (dist >= Math.min(best, 1.5)) continue;
        const a0 = Math.atan2(pz - cz, px - cx);
        const snap = (a: number) => {
          if (!faceted) return a;
          const th0 = (b.rot ?? 0) * DEG + Math.PI / n;
          return th0 + Math.round((a - th0) / ((2 * Math.PI) / n)) * ((2 * Math.PI) / n);
        };
        const buried = buriedExcept(b);
        const clear = (a: number) => [-1.5, 0, 1.5].every((t) => {
          const [ux, uz] = [Math.cos(a), Math.sin(a)];
          return !buried(cx + ux * (wallR + 0.6) - uz * t, cz + uz * (wallR + 0.6) + ux * t);
        });
        let got: number | null = null;
        for (let k = 0; k <= 12 && got === null; k++) {
          for (const s of k ? [1, -1] : [1]) {
            const a = snap(a0 + s * k * 5 * DEG);
            if (clear(a)) {
              got = a;
              break;
            }
          }
        }
        if (got === null) continue;
        best = dist;
        doorBlock = null;
        doorAt = null;
        roundDoor = { b, a: got, wallR };
      }
      if (roundDoor) {
        console.info(`[keep] ${slot.name}: the door in round block ${solid.indexOf(roundDoor.b)} at ${((roundDoor.a / DEG + 360) % 360).toFixed(0)} deg`);
      }
    }

    let key = idx * 31;
    const ledge = ledgesIn(f);
    const kept = (b: MassingBlock) => !inp.keepBlocks || inp.keepBlocks(blocks.indexOf(b));
    // The plan's windows: the rolled grid and a drum's rolled slits give way.
    const served = Array.isArray(slot.windows);
    // THE FACADE FILL (castle facades v3; backend keep_dims `facade_windows`):
    // lights on the bands with no rooms behind them, drawn exactly as the
    // plan's own. Served, it replaces the rolled lights above the rooms
    // (keepBlock `filled`); the ladder's courses stay.
    const fillRecs = served ? facadeWindowsOf(slot) : null;
    // (Phase W, RW5) gated on the ONE LIST being served (`window_list`), not
    // on the retired `facade_windows` being an array.
    const filled = served && ((slot as LayoutBuilding & { window_list?: unknown }).window_list != null || fillRecs !== null);
    // The drum the plan drew for a tower, before its walls grew out to the
    // storeys' faces: what its roof's proportions are read off.
    const dLookOf = (b: MassingBlock): number | undefined =>
      b.plan_rect ? (b.plan_rect[2] - b.plan_rect[0] + (b.plan_rect[3] - b.plan_rect[1])) / 2 : undefined;
    // GROWN ROUND TOWERS MAY MEET: a curtain gatehouse's twin drums, grown
    // out to the storeys' faces, overlap over the passage between them, at
    // one height — their parapets' walks and batters would share a plane
    // there, and their merlons stand in one another. So a served round
    // tower stands a centimetre or two off its neighbour (by its key) and
    // lays no merlon inside another round tower.
    const roundLift = (b: MassingBlock, key: number) => (b.plan_rect ? ROUND_TOWER_LIFT * (key % 3) : 0);
    const merlonSkip = (self: MassingBlock) => (wx: number, wz: number) => {
      const [px, pz] = f.toLocal(wx, wz);
      return solid.some((o) => o !== self && isRound(o) && inside(o, px, pz));
    };
    // TOWER TOPS: each round tower's class (conedTop), read off the WHOLE
    // plan (every solid block, kept or not, so the interior tier's view of
    // some blocks caps a tower exactly as the grounds do): the great tower
    // (a round keep past 12 m, or the one drum clearly the biggest), the
    // gate's flankers (a drum standing against a gate block), the outer
    // drums (the farthest from the keep's middle: the corners) and the
    // interval drums between them. Mirrored towers sit at one distance and
    // one size, so they fall in one class.
    const roundD = (b: MassingBlock): number =>
      dLookOf(b) ?? (isPoly(b) ? (b.radius as number) * 2 : (b.x2 - b.x1 + (b.y2 - b.y1)) / 2);
    const rounds = solid.filter((b) => isRound(b));
    const towerClass = new Map<MassingBlock, TowerClass>();
    {
      const ds = rounds.map(roundD);
      const maxD = ds.length ? Math.max(...ds) : 0;
      const atMax = ds.filter((d) => d >= maxD - 0.5).length;
      const nextD = Math.max(0, ...ds.filter((d) => d < maxD - 0.5));
      const gates = solid.filter((b) => b.kind === 'gate' && !isRound(b));
      const distOf = (b: MassingBlock) => {
        const [cx, cz] = centreOf(b);
        return Math.hypot(cx - mx, cz - mz);
      };
      const others = rounds.filter((_b, i) => !(ds[i] > 12 || (atMax <= 2 && rounds.length > 2 && ds[i] >= maxD - 0.5 && maxD - nextD >= 2)));
      const maxDist = Math.max(0, ...others.map(distOf));
      rounds.forEach((b, i) => {
        if (!others.includes(b)) return void towerClass.set(b, 'great');
        const [cx, cz] = centreOf(b);
        const nearGate = gates.some((g) => {
          const [gx, gz] = centreOf(g);
          const half = Math.max((g.x2 - g.x1) || 0, (g.y2 - g.y1) || 0, g.length ?? 0, g.depth ?? 0) / 2;
          return Math.hypot(cx - gx, cz - gz) < ds[i] / 2 + half + 1.5;
        });
        towerClass.set(b, nearGate ? 'gate' : distOf(b) >= maxDist * 0.82 ? 'outer' : 'inner');
      });
    }
    const classOf = (b: MassingBlock): TowerClass => towerClass.get(b) ?? 'inner';
    // "When there are a lot of towers, not all of them need the huge roof":
    // a castle of more than six drums never caps them all — its interval
    // towers go flat.
    const manyDrums = rounds.length > 6;
    /** Does this round tower wear its cone (else a flat, merloned top)? */
    const conedOf = (b: MassingBlock): boolean => {
      const cls = classOf(b);
      if (cls === 'inner' && manyDrums && topDesign.outer) return false;
      return conedTop(cls);
    };
    const turnedLedges = new Map<string, { f: Frame; lay: LedgeFn; lift: number }>();

    // A gate's arch, where no window may stand: keepBlock's own arch (onFace
    // at the gate face), in the plan — every gate's, drawn or not (a block
    // drawn alone stands exactly as in the whole keep).
    const arches = new Map<MassingBlock, { px: number; pz: number; nx: number; nz: number; half: number; top: number }>();
    for (const b of solid) {
      yield;
      if (b.kind !== 'gate' || isRound(b)) continue;
      const g = geoOf.get(b)!;
      const gateFace = gateOut(b);
      const inset = blockInset(b);
      const W = g.W - inset;
      const L = g.L - inset;
      const along = doorBlock === b && doorAt && doorAt.face === gateFace ? doorAt.along : 0;
      const [ax, az] = g.toPlan(...facePoint(gateFace, g.ox, g.oz, W, L, along));
      // the face's normal in the plan: toPlan is a turn and a shift
      const [px0, pz0] = g.toPlan(FACE_N[gateFace][0], FACE_N[gateFace][1]);
      const [px1, pz1] = g.toPlan(0, 0);
      const aw = Math.min(3.4, faceLen(gateFace, W, L) * 0.62);
      arches.set(b, { px: ax, pz: az, nx: px0 - px1, nz: pz0 - pz1, half: aw / 2, top: Math.min(b.h * 0.62, aw / 0.72) });
    }
    /** (C1) The keep's door in a round tower's wall: a dressed-stone surround standing out of the curved wall and its
     *  battered foot (a flat face the arch is set in, the box keep's door, head and ring), three steps out to the
     *  sill, as a box block's. `ground` as drumTower's/polyTower's (its lift included). */
    const roundDoorAt = (b: MassingBlock, a: number, wallR: number, ground: number, key: number) => {
      const [cx, cz] = centreOf(b);
      const [nx, nz] = [Math.cos(a), Math.sin(a)];
      const dw = 1.9;
      const lift = 0.9;
      // (Phase S) under the cut: fitted lower, or no door drawn
      const dhCut = archUnderCut(ground + lift, dw / 0.7, 2.0);
      if (dhCut === null) return;
      const dh = dhCut;
      // the batter's face at the door's foot (drumTower: 1.16 x the drum at 0.4 under the ground, 0.86 of that atop)
      const bH = Math.min(2.8, (b.h + 1.2) * 0.24);
      const front = Math.max(wallR, wallR * 1.16 * (1 - 0.14 * Math.min(1, (lift + 0.4) / (bH + 0.4)))) + 0.12;
      const half = dw / 2 + 0.55;
      // (its back sunk past the curve's sagitta over the surround's half-width: no gap behind its edges)
      const back = Math.sqrt(Math.max(0, wallR * wallR - half * half)) - 0.15;
      const N = normV(f.dir(nx, 0, nz));
      const ax = cross(UP, N);
      const tint = stoneJit(key);
      const top = cutH(ground, lift + dh + 0.55);
      const [mx, mz] = f.at(cx + nx * ((front + back) / 2), cz + nz * ((front + back) / 2));
      trim.put(ax, UP, half * 2, top + 0.4, front - back, [mx, ground + top / 2 - 0.2, mz], dressCol(tint, key, 0.88));
      // (Phase S) the surround cut short: its section cap (staggered off the
      // drum's own, which it overlaps)
      if (top < lift + dh + 0.55) cutCap(0, ax, half * 2, front - back, mx, ground + top, mz, tint, key + 1);
      const [fx, fz] = [cx + nx * front, cz + nz * front];
      drawnDoor(idx, f, fx, fz, nx, nz, 1.31, true, dw + 1.4, { y: ground, out: 1.31 });
      const seed = castleDoorSeed(slot, `lot:${idx}`);
      const head = pickDoorStyle(seed, castleDoorWeights(seed, windowArchOf(slot.style)), KEEP_ENTRANCE_KEY, true);
      if (head === 'pointed') {
        onFace(archDoorsPointed, f, fx, fz, nx, nz, ground + lift, dw, dh);
        const [wx, wz] = f.at(fx, fz);
        const t = ringTint();
        archRingsPointed.put(ax, UP, dw, dh, 0.3, [wx, ground + lift, wz], [t[0], t[1], t[2], 1]);
      } else {
        onFace(archDoors, f, fx, fz, nx, nz, ground + lift, dw, dh);
        ringOnFace(f, fx, fz, nx, nz, ground + lift, dw, dh, 0.3, ringTint());
      }
      for (let s = 0; s < 3; s++) {
        const depth = 0.42 * (3 - s);
        const [sx, sz] = f.at(cx + nx * (front + depth / 2 + 0.05), cz + nz * (front + depth / 2 + 0.05));
        trim.put(ax, UP, dw + 1.4 - s * 0.2, lift / 3 + 0.02, depth, [sx, ground + (lift * (s + 1)) / 3 - lift / 6, sz], dressCol(tint, key + s, 0.84));
      }
    };

    // ---- THE ONE WINDOW LIST (Phase W; backend db/window_list.py) ------------
    // The Keep lot's `windows` are what BOTH tiers draw — the plan's windows
    // the outside can show and the facade fill (`fill`, `blind`), culled
    // (over the wall head, buried in another block, the curtain or a roof,
    // their stone too close to one, in the keep's door or a gate's arch),
    // spaced (fitWindowSpacing) and grouped ONCE by the backend: this view
    // draws what it is served, at its served width. (An older backend's
    // `facade_windows` are drawn after them, as they come.)
    const planRecs: FacadeWindow[] = served ? [...(slot.windows as FacadeWindow[]), ...(fillRecs ?? [])] : [];

    const bodyTop = (b: MassingBlock) => (b.kind === 'tower' ? b.h + 1.2 : b.h);
    // The curtain (kind 'wall', never in `solid`): its runs, every one.
    const allRuns = wallRuns(walls);
    /** A block drawn as a smooth drum — a `cyl` block (drumTower at its
     *  envelope's mean diameter), or a polygon of twelve sides or more this
     *  castle draws smooth (at its circumradius): its centre and radius. */
    const drumOf = (o: MassingBlock): { cx: number; cz: number; r: number } | null => {
      if (isPoly(o) && (o.sides as number) >= 12 && !towerFaceted) {
        const [cx, cz] = centreOf(o);
        return { cx, cz, r: o.radius as number };
      }
      if (isCyl(o)) return { cx: (o.x1 + o.x2) / 2, cz: (o.y1 + o.y2) / 2, r: (o.x2 - o.x1 + (o.y2 - o.y1)) / 4 };
      return null;
    };
    /** Is the plan point inside block `o`'s BODY as it is drawn — a box's
     *  standing its inset in, a round tower's drum (a polygon of twelve
     *  sides or more drawn smooth stands at its circumradius, past its
     *  faces)? */
    const inBody = (o: MassingBlock, x: number, z: number): boolean => {
      const drum = drumOf(o);
      if (drum) return Math.hypot(x - drum.cx, z - drum.cz) < drum.r;
      if (isRound(o)) return inside(o, x, z);
      const g = geoOf.get(o);
      if (!g) return false;
      const inset = blockInset(o);
      const [bx, bz] = g.turned ? centreOf(o) : [g.ox, g.oz];
      const [u, v] = g.dirIn(x - bx, z - bz);
      return Math.abs(u) < (g.W - inset) / 2 && Math.abs(v) < (g.L - inset) / 2;
    };
    /** A window put on its block's face: where it is drawn (plan), its
     *  storey's floor over grade, its key (the block's, as ever), its point
     *  on the grown face (clearOfPlan) and how deep its stone sinks. */
    interface Placed {
      rec: FacadeWindow;
      i: number;
      fill: boolean;
      b: MassingBlock;
      key: number;
      win: ResolvedWindow;
      px: number;
      pz: number;
      nx: number;
      nz: number;
      fy: number;
      gx: number;
      gz: number;
      embed?: number;
    }
    /**
     * THE ONE WINDOW LIST on a keep (Phase W; backend db/window_list.py):
     * the plan's windows the outside can show and the facade fill, each with
     * the block face it sits on and how far out that grown face stands
     * (`off`), CULLED, spaced and grouped by the backend — the very list the
     * storey views cut (by `id`). Each is drawn ON its served face (RW2: a
     * box's body stands half its inset in, so its stone sinks that much
     * deeper, EMBED + inset / 2 — jambs, sill and hood anchored in the
     * masonry), a smooth drum's on its circle at the window's bearing, at its
     * storey's floor (`fy`) and its served width. One drawn inside only (an
     * oriel's, `interior_only`: no block) has no face here.
     */
    const place = (w: FacadeWindow, i: number): Placed | null => {
      if (w.off === null || w.off === undefined || w.block === null || w.block === undefined || w.interior_only) return null;
      const b = blocks[w.block];
      if (!b || b.kind === 'wall' || !kept(b)) return null;
      const si = solid.indexOf(b);
      if (si < 0) return null;
      const nl = Math.hypot(w.nx, w.ny) || 1;
      let nx = w.nx / nl;
      let nz = w.ny / nl;
      // (FW1) a window snapped through its block's masonry: the foot on the
      // face its snap found (`ox`, `oy`), on a face turned from it (`fnx`, `fny`)
      const gx = w.ox ?? w.x + nx * w.off;
      const gz = w.oy ?? w.y + nz * w.off;
      if (w.fnx != null && w.fny != null) {
        nx = w.fnx;
        nz = w.fny;
      }
      let px: number;
      let pz: number;
      let embed: number | undefined;
      const drum = drumOf(b);
      if (drum) {
        // A smooth drum (a `cyl` block, or a polygon this castle draws
        // smooth): on its circle AS DRAWN, at the window's bearing — a cyl's
        // served face stood up to 15 cm off the drum drumTower draws.
        const dx = gx - drum.cx;
        const dz = gz - drum.cz;
        const dl = Math.hypot(dx, dz) || 1;
        nx = dx / dl;
        nz = dz / dl;
        px = drum.cx + nx * drum.r;
        pz = drum.cz + nz * drum.r;
      } else {
        px = gx;
        pz = gz;
        if (!isRound(b)) embed = 0.02 + blockInset(b) / 2;
      }
      return {
        rec: w, i: w.seq ?? i, fill: !!w.fill, b, key: idx * 31 + si + 1, win: resolveWindow(w as WindowRecord),
        px, pz, nx, nz, fy: w.fy ?? 0, gx, gz, embed,
      };
    };
    /** Lit after dark (castleWindows.windowLit, the rule the storey views
     *  light the same window by): a ROOM window by its room's schedule (its
     *  served `light_cls`); a blind one (the fill: no room behind it) — and
     *  every window of an older backend — by the same rolls as ever: the
     *  plan's by the block's key, the fill by its own salt (never a plan
     *  index's roll). A loop never is; a group is lit as one, by its first. */
    const litOf = (p: Placed): boolean =>
      p.win.kind !== 'slit' &&
      // (FW3) a fill light on a room's wall (not blind) is lit by that room's schedule
      windowLit(p.rec.blind ? null : (p.rec as WindowLightRec), () =>
        hash01(p.key * 2.7 + night * 0.113, 1.1) < 0.6 &&
        (p.fill ? hash01(p.key + p.i * 0.37 + 57.3 + night * 0.113, p.rec.z * 1.7 + 4.1) : hash01(p.key + p.i * 0.37 + night * 0.113, p.rec.z * 1.7 + 0.9)) < 0.5,
      winDate, winMinute);
    /** The relight rule of a drawn window (-1: lit as drawn, for good). */
    const ruleOf = (p: Placed): number => (p.rec.blind || p.win.kind === 'slit' ? -1 : lightRuleOf(p.rec as WindowLightRec));
    /** A window's stone and glass keys: the plan's as ever, the fill's clear
     *  of them. */
    const stoneKey = (p: Placed) => p.key + (p.fill ? 700 + p.i : p.i);
    const shadeKey = (p: Placed) => (p.fill ? 1000 + p.i : p.i);

    /** What is drawn: a window alone, or a GROUP as one piece
     *  (castleWindows addGroup) — its members in order along the face from
     *  the first's point, the piece and the room its stone may take (both
     *  served: the backend kept only the groups that stand). */
    type Drawn = { one: Placed } | { group: Placed[]; along: number[]; piece: GroupPiece; room: { lo?: number; hi?: number } };
    /** A window's place along its face (the plan point on the along axis
     *  castleWindows lays a group on). */
    const tOf = (p: Placed) => p.px * p.nz - p.pz * p.nx;
    const drawnOf = (list: (Placed | null)[]): Drawn[] => {
      const out: Drawn[] = [];
      const byGroup = new Map<string, Placed[]>();
      for (const p of list) {
        if (!p) continue;
        const g = p.rec.group;
        if (g && (p.rec.group_n ?? 0) > 1) {
          let arr = byGroup.get(g);
          if (!arr) byGroup.set(g, (arr = []));
          arr.push(p);
        } else {
          out.push({ one: p });
        }
      }
      for (const u of byGroup.values()) {
        u.sort((a, b) => (a.rec.group_i ?? 0) - (b.rec.group_i ?? 0));
        const o = u[0];
        const t0 = tOf(o);
        const along = u.map((p) => tOf(p) - t0);
        const gr = o.rec.group_room;
        const room = { lo: gr?.[0] ?? undefined, hi: gr?.[1] ?? undefined };
        const piece = u.length > 1 ? groupPiece(u.map((p, k) => ({ along: along[k], win: p.win })), winArch, bodyTop(o.b) - 0.25 - o.fy, room, groupRound) : null;
        if (piece) out.push({ group: u, along, piece, room });
        else for (const p of u) out.push({ one: p });
      }
      return out;
    };
    const drawn: Drawn[] = drawnOf(planRecs.map((w, i) => place(w, i)));
    if (served) {
      const groups = drawn.filter((d) => 'group' in d).length;
      const n = drawn.reduce((s, d) => s + ('one' in d ? 1 : d.group.length), 0);
      const fills = planRecs.filter((w) => w.fill).length;
      console.info(
        `[facades] ${slot.name} lot ${idx}${inp.keepBlocks ? ' (part)' : ''}: ${planRecs.length - fills} plan + ${fills} fill windows served, ` +
        `${n} drawn (${groups} groups)`,
      );
    }

    // The windows as the courses (and a keep's rolled storeys) keep clear of
    // them (keepBlock `clearOfPlan`): each one's point on its grown face
    // (plan) — a group's the line along its face from end to end — the half
    // width of its stone and its height over grade, sill to crown.
    // (Phase S) `gone`: past the cut, not drawn (castleWindow; the groups
    // below), so no course breaks round it.
    const pastCut = (b: MassingBlock, y1: number) => cutTop !== undefined && groundOf(b) + y1 > cutTop - CUT_GAP;
    const planWins: { ax: number; az: number; bx: number; bz: number; half: number; y0: number; y1: number; gone: boolean }[] = drawn.map((d) => {
      if ('one' in d) {
        const p = d.one;
        const lay = windowLayout(p.win, winArch);
        const y1 = p.fy + lay.top;
        return { ax: p.gx, az: p.gz, bx: p.gx, bz: p.gz, half: lay.outer, y0: p.fy + p.win.sill - 0.1, y1, gone: pastCut(p.b, y1) };
      }
      const o = d.group[0];
      const G = d.piece;
      return {
        ax: o.gx + o.nz * G.outer0, az: o.gz - o.nx * G.outer0, bx: o.gx + o.nz * G.outer1, bz: o.gz - o.nx * G.outer1,
        half: 0, y0: o.fy + G.bottom - 0.1, y1: o.fy + G.stoneTop, gone: pastCut(o.b, o.fy + G.stoneTop),
      };
    });
    const segDist = (p: (typeof planWins)[number], x: number, z: number) => {
      const dx = p.bx - p.ax;
      const dz = p.bz - p.az;
      const l2 = dx * dx + dz * dz;
      const t = l2 > 1e-9 ? Math.max(0, Math.min(1, ((x - p.ax) * dx + (z - p.az) * dz) / l2)) : 0;
      return Math.hypot(x - (p.ax + dx * t), z - (p.az + dz * t));
    };
    const clearOfPlan = (self: MassingBlock) => {
      const g = geoOf.get(self);
      return (lx: number, lz: number, y0: number, y1: number, half: number) => {
        const [px, pz] = g ? g.toPlan(lx, lz) : [lx, lz];
        return !planWins.some((p) => !p.gone && segDist(p, px, pz) < p.half + half + 0.3 && p.y1 > y0 && p.y0 < y1);
      };
    };
    for (const b of solid) {
      yield;
      key++;
      // (Phase S, keepLedgeMask) a box block another shell shown beside
      // this one draws: run dry, its ledges recorded so this shell's stop at
      // them, as in the whole keep (the 2026-09-23 ledge rule across shells)
      const dry = !kept(b);
      if (dry && (isPoly(b) || isCyl(b) || !inp.keepLedgeMask?.(blocks.indexOf(b)))) continue;
      if (isPoly(b)) {
        const n = b.sides as number;
        const [cx, cz] = centreOf(b);
        const [wx, wz] = f.at(cx, cz);
        const lift = roundLift(b, key);
        if (n < 12 || towerFaceted) {
          const rot = (b.rot ?? 0) * DEG;
          const dir = f.dir(Math.cos(rot), 0, Math.sin(rot));
          polyTower(wx, wz, n, b.radius as number, Math.atan2(dir[2], dir[0]), groundOf(b), b.h + 1.2,
            { roof: conedOf(b), flag: flatFlag(classOf(b)), key, dLook: dLookOf(b), lift, skip: merlonSkip(b) });
        } else {
          drumTower(wx, wz, (b.radius as number) * 2, groundOf(b), b.h + 1.2,
            { roof: conedOf(b), flag: flatFlag(classOf(b)), slits: !served, key, dLook: dLookOf(b), lift, skip: merlonSkip(b) });
        }
        if (roundDoor?.b === b) roundDoorAt(b, roundDoor.a, roundDoor.wallR, groundOf(b) + lift, key);
        continue;
      }
      const ox = (b.x1 + b.x2) / 2;
      const oz = (b.y1 + b.y2) / 2;
      if (isCyl(b)) {
        const [wx, wz] = f.at(ox, oz);
        drumTower(wx, wz, (b.x2 - b.x1 + (b.y2 - b.y1)) / 2, groundOf(b), b.h + 1.2,
          { roof: conedOf(b), flag: flatFlag(classOf(b)), slits: !served, key, dLook: dLookOf(b), lift: roundLift(b, key), skip: merlonSkip(b) });
        if (roundDoor?.b === b) roundDoorAt(b, roundDoor.a, roundDoor.wallR, groundOf(b) + roundLift(b, key), key);
        continue;
      }
      const g = geoOf.get(b)!;
      const gateFace = b.kind === 'gate' ? gateOut(b) : 0;
      if (g.turned) {
        // A turned block is drawn in its own frame. Its ledges go into ONE
        // set per turn (the blocks of a turned ward cut one another's, as
        // the keep frame's do), laid through a frame of that turn at the
        // keep's origin — the block's frame differs from it only by a
        // shift — and lifted a hair off the keep frame's and every other
        // turn's (sets that cannot cut one another must not share a plane
        // where they cross).
        const psi = b.yaw as number;
        const tk = psi.toFixed(4);
        let fam = turnedLedges.get(tk);
        if (!fam) {
          const tf = new Frame(f.x, f.z, f.yaw - psi * DEG);
          fam = { f: tf, lay: ledgesIn(tf), lift: TURNED_LEDGE_LIFT * (1 + (turnedLedges.size % 3)) };
          turnedLedges.set(tk, fam);
        }
        const [sx, sz] = fam.f.toLocal(g.f.x, g.f.z);
        const famLay = fam.lay;
        const famLift = fam.lift;
        const lifted: LedgeFn = (lx, y, lz, w, h, l, c) => famLay(lx + sx, y + famLift, lz + sz, w, h, l, c);
        const local: MassingBlock = { ...b, x1: -g.W / 2, y1: -g.L / 2, x2: g.W / 2, y2: g.L / 2 };
        ledgeDry = dry;
        keepBlock(slot, idx, g.f, local, groundOf(b), gateFace, buriedExcept(b), doorBlock === b ? doorAt : null, key, lifted, served, clearOfPlan(b), filled, dry);
      } else {
        ledgeDry = dry;
        keepBlock(slot, idx, f, b, groundOf(b), gateFace, buriedExcept(b), doorBlock === b ? doorAt : null, key, ledge, served, clearOfPlan(b), filled, dry);
      }
      ledgeDry = false;
    }
    // The lord's great banner over the tallest block (a round tower already
    // flies one from its finial).
    let top: MassingBlock | null = null;
    for (const b of solid) if (!isRound(b) && (!top || b.h > top.h)) top = b;
    if (top && kept(top) && cutTop === undefined && !solid.some((b) => isRound(b) && b.h > top!.h && (conedOf(b) || flatFlag(classOf(b))))) {
      const [tcx, tcz] = centreOf(top);
      const [tx, tz] = f.at(tcx, tcz);
      const bodyH = top.kind === 'tower' ? top.h + 1.2 : top.h;
      const pitched = (top.roof ?? (top.kind === 'range' ? 'gable' : 'merlons')) !== 'merlons';
      const tg = geoOf.get(top)!;
      const span = Math.min(tg.W, tg.L);
      const lift = pitched ? Math.min(6, span * 0.45) : 0.2;
      flagPole(tx, groundOf(top) + bodyH + lift, tz, 4.6, Math.min(4.2, Math.max(2.4, span * 0.22)));
    }

    // THE PLAN'S WINDOWS AND THE FILL, on each block's grown face at their
    // storey: each alone, or a group as one piece.
    // A window on a smooth drum (a `cyl` block, or a polygon tower this
    // castle draws smooth) sinks by the drum's sagitta
    // over its stone, as the drum's own rolled loops do (drumTower): its
    // stone is flat and the wall is not.
    const embedOf = (p: Placed): number | undefined => {
      const drum = drumOf(p.b);
      if (!drum) return p.embed;
      const r = drum.r;
      const half = windowLayout(p.win, winArch).outer;
      return 0.02 + (half * half) / (2 * r);
    };
    for (const [di, d] of drawn.entries()) {
      yield;
      const one = (p: Placed) =>
        castleWindow(f, p.px, p.pz, p.nx, p.nz, groundOf(p.b) + p.fy, p.win, stoneKey(p), litOf(p), shadeKey(p), embedOf(p), ruleOf(p));
      if ('one' in d) {
        one(d.one);
        continue;
      }
      const o = d.group[0];
      // (Phase S) a group whose stone reaches past the cut: none of it
      if (planWins[di].gone) continue;
      const members = d.group.map((p, k) => ({ along: d.along[k], win: p.win, key: stoneKey(p), shadeKey: shadeKey(p) }));
      if (!castleGroup(f, o.px, o.pz, o.nx, o.nz, groundOf(o.b) + o.fy, members, stoneKey(o), litOf(o), bodyTop(o.b) - 0.25 - o.fy, d.room, ruleOf(o), embedOf(o))) {
        for (const p of d.group) one(p);
      }
    }

    // THE KEEP'S OUTDOOR LIGHTS (the room-lighting epic, WP-OUT): the served
    // `outdoor_lights` — the plan's own courts' braziers, walks' and roofs'
    // fires, stood where the furnisher stands them (backend keep_dims
    // served_outdoor_lights) — each set on what THIS view draws there; a
    // cresset on every open tower top the plan leaves bare; a torch either
    // side of every gate's arch. Only for the whole keep (a view of some of
    // its blocks is the interior tier's, whose courts burn their own).
    if (inp.outdoorLights && !inp.keepBlocks) {
      /** A round block's drum radius as drawn (drumTower / polyTower). */
      const drumR = (o: MassingBlock): number => {
        const drum = drumOf(o);
        return drum ? drum.r : isPoly(o) ? (o.radius as number) : Math.min(o.x2 - o.x1, o.y2 - o.y1) / 2;
      };
      /** Does the exterior draw solid stone at this plan point at grade — a
       *  block's body, a round tower's drum, a curtain run? */
      const stoneAt = (x: number, z: number): boolean => {
        for (const o of solid) {
          if (!kept(o)) continue;
          if (isRound(o)) {
            const [cx, cz] = centreOf(o);
            if (Math.hypot(x - cx, z - cz) < drumR(o)) return true;
          } else if (inBody(o, x, z)) return true;
        }
        return allRuns.some((r) => {
          const dx = r.b[0] - r.a[0];
          const dz = r.b[1] - r.a[1];
          const len = Math.hypot(dx, dz) || 1;
          const t = ((x - r.a[0]) * dx + (z - r.a[1]) * dz) / len;
          return t >= -0.1 && t <= len + 0.1 && Math.abs((z - r.a[1]) * dx - (x - r.a[0]) * dz) / len < r.T / 2;
        });
      };
      /** Is the plan point on block `o`'s top (a round tower's: inside its
       *  parapet ring)? */
      const onTop = (o: MassingBlock, x: number, z: number): boolean => {
        if (!isRound(o)) return inBody(o, x, z);
        const [cx, cz] = centreOf(o);
        return Math.hypot(x - cx, z - cz) < drumR(o) * 1.16;
      };
      /** What is drawn highest at a plan point: the walk a fire could stand
       *  on there, over grade — a flat top's deck (keepBlock: its body top,
       *  a hair more under a corbelled parapet), a round tower's parapet walk
       *  (drumTower / polyTower: the body to h + 1.2, its parapet ring's top
       *  1.35 over that), a curtain run's walk — and whether a roof covers it
       *  (a pitched roof, a tower's cone): a fire under it is not seen. null:
       *  nothing of the keep stands there.
       *
       *  A served light up on a walk or a roof stands on THIS, not on its
       *  storey's floor (`fy`): the exterior draws a block to its plan height
       *  where that stands over its rooms' deck (keep_dims: past the deck a
       *  block is exterior only), so a curtain's walk is drawn 2.4 m over its
       *  plan storey and a tower's roof 5-8 m over its top room's floor — on
       *  all nine forts of the bench's world, the same block's top every
       *  time, never another's. */
      const topAt = (x: number, z: number): { y: number; roofed: boolean } | null => {
        let y = -Infinity;
        let roofed = false;
        const take = (ty: number, r: boolean) => {
          if (ty > y) {
            y = ty;
            roofed = r;
          }
        };
        for (const o of solid) {
          if (!kept(o)) continue;
          if (isRound(o)) {
            const [cx, cz] = centreOf(o);
            const r = drumR(o);
            const d = Math.hypot(x - cx, z - cz);
            if (d > r * 1.16) continue;
            const D = 2 * r;
            const cd = (dLookOf(o) ?? D) > 12 ? D * 0.62 : D * 1.02;
            take(o.h + 1.2 + 1.35, conedOf(o) && d < cd / 2 + 0.25);
            continue;
          }
          if (!inBody(o, x, z)) continue;
          const rk = o.roof ?? (o.kind === 'range' ? 'gable' : 'merlons');
          take(bodyTop(o) + (rk === 'merlons' && o.kind !== 'gate' ? 0.01 : 0), rk !== 'merlons');
        }
        for (const r of allRuns) {
          const dx = r.b[0] - r.a[0];
          const dz = r.b[1] - r.a[1];
          const len = Math.hypot(dx, dz) || 1;
          const t = ((x - r.a[0]) * dx + (z - r.a[1]) * dz) / len;
          const d = Math.abs((z - r.a[1]) * dx - (x - r.a[0]) * dz) / len;
          if (t >= -0.1 && t <= len + 0.1 && d < r.T / 2) take(r.h, false);
        }
        return Number.isFinite(y) ? { y, roofed } : null;
      };
      const tally = { drawn: 0, roofed: 0, buried: 0, lost: 0 };
      /** Which blocks' tops the served lights already burn on. */
      const litTops = new Set<MassingBlock>();
      outdoorLightsOf(slot).forEach((L, i) => {
        const [wx, wz] = f.at(L.x, L.y);
        const id = `k${idx}:${i}`;
        const fy = L.fy ?? 0;
        let y: number;
        if (Math.abs(fy) < 0.5) {
          // At grade (a court, a gate passage): on the keep's ground —
          // unless the exterior draws solid stone there (a gate passage the
          // massing view fills: its torch burns inside the block).
          if (stoneAt(L.x, L.y)) {
            tally.buried++;
            return;
          }
          y = (benched ? groundAt(wx, wz) : ground) + fy;
        } else {
          // Up on a walk or a roof: on the walk this view draws there.
          const top = topAt(L.x, L.y);
          if (!top) {
            tally.lost++;
            return;
          }
          if (top.roofed) {
            tally.roofed++;
            return;
          }
          // (on real ground: its block's own ground, or a curtain walk's
          // course — the local ground in WALL_STEP courses, as wallCourses)
          const on = solid.find((o) => onTop(o, L.x, L.y));
          y = top.y + (!benched ? ground : on ? groundOf(on)
            : ground + Math.round((groundAt(wx, wz) - ground) / WALL_STEP) * WALL_STEP);
          for (const o of solid) if (onTop(o, L.x, L.y)) litTops.add(o);
        }
        tally.drawn++;
        if (L.kind === 'cresset') ironCresset(id, wx, y, wz, L.cls, L.idx, L.name, y);
        else if (L.kind === 'torch' && L.yaw !== null) {
          // (a torch's yaw faces it out of its wall: the wall is behind it)
          const n = normV(f.dir(Math.sin(L.yaw), 0, Math.cos(L.yaw)));
          torchBracket(id, wx - n[0] * 0.24, y + 2.2, wz - n[2] * 0.24, n[0], n[2], L.cls, L.idx, L.name, y);
        } else ironBrazier(id, wx, y, wz, L.cls, L.idx, L.name, y);
      });

      // A CRESSET ON EVERY OPEN TOWER TOP the plan leaves bare (castle_plan
      // _walk_cressets: "the towers' tops are the settlement tier's"): a box
      // tower's or a gate's flat, merloned roof, or the walk round a great
      // round tower's low central roof — never under a turret's cone. One a
      // top, at its corner (or bearing) away from the keep's middle, clear of
      // the lord's banner at its centre. Watch: lit all night.
      solid.forEach((o, bi) => {
        if (!kept(o) || (o.kind !== 'tower' && o.kind !== 'gate') || litTops.has(o)) return;
        let px: number;
        let pz: number;
        let deck: number;
        const [cx, cz] = centreOf(o);
        const ax = cx - mx;
        const az = cz - mz;
        const al = Math.hypot(ax, az) || 1;
        if (isRound(o)) {
          const r = drumR(o);
          const D = 2 * r;
          const turret = (dLookOf(o) ?? D) <= 12;
          if (turret && conedOf(o)) return; // a turret: its cone is its whole top
          // mid-walk, between the roof and the parapet — on a flat top
          // (conedTop), between its flag's pole and the parapet
          const rr = conedOf(o) || !turret ? (D * 0.31 + (r * 1.16 - 0.5)) / 2 : (r * 1.16 - 0.5) * 0.55;
          px = cx + (ax / al) * rr;
          pz = cz + (az / al) * rr;
          deck = o.h + 1.2 + 1.35;
        } else {
          const rk = o.roof ?? 'merlons';
          if (rk !== 'merlons') return;
          const g = geoOf.get(o);
          if (!g) return;
          const inset = blockInset(o);
          const hw = (g.W - inset) / 2 - 1.0;
          const hl = (g.L - inset) / 2 - 1.0;
          if (hw < 0.4 || hl < 0.4) return;
          // the corner of its top farthest from the keep's middle
          const [du, dv] = g.dirIn(ax, az);
          const [u0, v0] = g.turned ? [0, 0] : [g.ox, g.oz];
          [px, pz] = g.toPlan(u0 + Math.sign(du || 1) * hw, v0 + Math.sign(dv || 1) * hl);
          deck = bodyTop(o) + (o.kind !== 'gate' ? 0.01 : 0);
        }
        // Nothing taller stands over that spot (a tower rising out of a gate).
        const top = topAt(px, pz);
        if (!top || top.roofed || Math.abs(top.y - deck) > 0.05) return;
        const [wx, wz] = f.at(px, pz);
        ironCresset(`k${idx}:t${bi}`, wx, groundOf(o) + deck, wz, 'watch', 0, 'Cresset', groundOf(o) + deck, !wallsRuined && (!wallsDecay || bi % 2 === 0));
      });

      // A TORCH EITHER SIDE OF EVERY GATE'S ARCH (the arch keepBlock draws on
      // its outer face): the gate passage's own torches burn inside the
      // stone the massing view draws, so the gate is lit where it is seen.
      for (const [b, arch] of arches) {
        if (!kept(b)) continue;
        const nl = Math.hypot(arch.nx, arch.nz) || 1;
        const n = normV(f.dir(arch.nx / nl, 0, arch.nz / nl));
        const ty = groundOf(b) + Math.min(3.0, Math.max(2.0, arch.top * 0.72));
        // Clear of the arch's dressed ring (its outline 0.68 of the arch's
        // width a side: settlementMeshes archOutline(0.18)), on the face.
        const t = arch.half * 1.36 + 0.27;
        const gb = geoOf.get(b)!;
        const gf = gateOut(b);
        const faceHalf = faceLen(gf, gb.W - blockInset(b), gb.L - blockInset(b)) / 2;
        const along0 = doorBlock === b && doorAt && doorAt.face === gf ? doorAt.along : 0;
        [-1, 1].forEach((s) => {
          if (Math.abs(along0 + s * t) + 0.25 > faceHalf) return;
          const ppx = arch.px + (-arch.nz / nl) * s * t;
          const ppz = arch.pz + (arch.nx / nl) * s * t;
          // not into a neighbour's stone
          if (solid.some((o) => o !== b && inBody(o, ppx + (arch.nx / nl) * 0.3, ppz + (arch.nz / nl) * 0.3))) return;
          const [wx, wz] = f.at(ppx, ppz);
          torchBracket(`k${idx}:g${solid.indexOf(b)}:${s}`, wx, ty, wz, n[0], n[2], 'watch', 0, 'Torch Bracket', groundOf(b), !wallsRuined && (!wallsDecay || s > 0));
        });
      }
      console.info(
        `[outdoor] ${slot.name} lot ${idx}: ${tally.drawn} served lights drawn, ${tally.roofed} under a roof, ` +
        `${tally.buried} in solid stone, ${tally.lost} with nothing drawn under them; ${lights.length} lights in all`,
      );
    }

    // curtain runs
    for (const r of wallRuns(walls.filter(kept))) {
      key++;
      const dx = r.b[0] - r.a[0];
      const dz = r.b[1] - r.a[1];
      const len = Math.hypot(dx, dz);
      if (len < 0.5) continue;
      const cxl = (r.a[0] + r.b[0]) / 2;
      const czl = (r.a[1] + r.b[1]) / 2;
      const [cwx, cwz] = f.at(cxl, czl);
      const dirW = normV(f.dir(dx, 0, dz));
      // a frame whose local X runs along the wall
      const yawW = Math.atan2(-dirW[2], dirW[0]);
      const wf = new Frame(cwx, cwz, yawW);
      const cw = wf.toLocal(...f.at(mx, mz));
      const out = cw[1] > 0 ? -1 : 1; // +Z of the wall frame points away from the house?
      // (pickable: each course's body box is one of the lot's; the natural
      // ground stepped on real ground, as the template curtain's)
      curtainRun(wf, len, r.T, r.h, ground, 0.2, body, () => {
        bodySlots.push(slot);
        bodyLotIndex.push(idx);
      }, stoneJit(key), out, key, 5.5);
    }
  };

  /**
   * A castle well from the kit: a rubble drum with an ashlar coping, the dark
   * mouth, two posts and a windlass beam, and a little shingled gable roof on
   * them — the old one was a grey cylinder under a four-sided hat.
   */
  const castleWell = (slot: LayoutBuilding, idx: number, ground: number) => {
    const f = new Frame(slot.x, slot.z, -slot.angle * DEG);
    const d = Math.min(2.2, Math.max(1.6, Math.min(slot.w, slot.l) * 0.7));
    const stone = mulRGB(WALL_TINTS[WALL.RUBBLE][idx % 4], 0.92);
    drum.put([1, 0, 0], UP, d, 0.85, d, [slot.x, ground + 0.35, slot.z], colOf(stone, WALL.RUBBLE));
    drum.put([1, 0, 0], UP, d + 0.16, 0.14, d + 0.16, [slot.x, ground + 0.82, slot.z], colOf(mulRGB(stone, 1.08), WALL.ASHLAR));
    drum.put([1, 0, 0], UP, d - 0.42, 0.03, d - 0.42, [slot.x, ground + 0.9, slot.z], colOf([0.07, 0.075, 0.08], WALL.RUBBLE));
    const wood = colOf([0.5, 0.4, 0.3], WALL.BOARD);
    const px = d / 2 + 0.16;
    for (const s of [-1, 1]) boxIn(trim, f, s * px, ground + 1.3, 0, 0.17, 2.6, 0.17, wood);
    boxIn(trim, f, 0, ground + 2.05, 0, px * 2 + 0.3, 0.14, 0.14, wood);
    const roof: RoofSpec = {
      style: ROOF.SHINGLE, tint: ROOF_TINTS[ROOF.SHINGLE][idx % 3], pitch: 42 * DEG, eave: 0.22, gableOv: 0.18, thick: 0.08,
    };
    gableRoof(f, 0, 0, px * 2 + 0.2, 1.3, ground + 2.55, true, roof, WALL.BOARD, [0.5, 0.4, 0.3]);
  };

  /** A keep with no plan massing: a great tower with corner turrets. */
  const plainKeep = (slot: LayoutBuilding, idx: number, ground: number) => {
    const f = new Frame(slot.x, slot.z, -slot.angle * DEG);
    const W = slot.w * 0.94;
    const L = slot.l * 0.94;
    const H = 12;
    const b: MassingBlock = { kind: 'tower', x1: -W / 2, y1: -L / 2, x2: W / 2, y2: L / 2, h: H - 1.2, roof: 'merlons' };
    const dp = doorOf(slot, idx);
    const door = dp ? snapToRect(f, 0, 0, W, L, dp[0], dp[1], 2) : null;
    keepBlock(slot, idx, f, b, ground, 3, () => false, door ? { face: door.face, along: door.along } : null, idx * 7);
    const [kx, kz] = f.at(0, 0);
    flagPole(kx, ground + H + 0.2, kz, 4.6, Math.min(4.2, Math.max(2.4, Math.min(W, L) * 0.22)));
    for (const [cxT, czT] of [[-1, -1], [1, -1], [-1, 1], [1, 1]] as const) {
      const [tx, tz] = f.at(cxT * (W / 2 - 0.4), czT * (L / 2 - 0.4));
      drumTower(tx, tz, 3.0, ground, H + 2.2, { roof: conedTop('outer'), flag: flatFlag('outer'), key: idx * 5 + cxT * 2 + czT });
    }
  };

  /**
   * A BRIDGE over the moat, (x1, z1) to (x2, z2) as served (castle_moat: the
   * king's road's crossing, reaching BRIDGE_ABUT onto each bank), `w` rail to
   * rail: a stone abutment on each bank, stone piers in the water no more
   * than ~3.6 m apart, a plank deck on them flush with the road, a timber
   * rail along each side. The stone is the castle's walling (stoneJit), its
   * copings the castle's dressing; the deck is boards.
   * A FIXED bridge from bank to bank (K2, user 11-16). On real ground
   * (benched) the server already ends every crossing on both banks (W1), so
   * the deck runs exactly the served span, the span the tier walks
   * (castleMoat.bridgeDeckAt), seated on the bank at either end; every pier
   * and abutment stands down to the lowest dug ground under its own
   * footprint (`floorAt`: no deck on it). An end served INSIDE the band (a
   * server bug) gets a pier, not an abutment, and the console says so. Off
   * real ground (the interior's backdrop, the county miniature, an older
   * cache) it is drawn as before the branch: level at the keep's grade, its
   * stone down to the moat's bed.
   */
  const BRIDGE_ABUT = 1.8; // backend castle_moat.BRIDGE_ABUT
  /** (D1) how far short of a door or a gate's arch a castle bridge's end may stop and its deck still run on to it */
  const LANDING_REACH = 6.0;
  // (PLAN_CT2 T5a) `ends`: a RIVER span (a town's bridge) - the deck at these heights, on real ground as a benched
  // castle's: piers and abutments down to the channel's bed under each (`floorAt`)
  const moatBridge = (b: { x1: number; z1: number; x2: number; z2: number; w: number }, grade: number, key: number, sh: MoatShape, ends?: [number, number]) => {
    const len = Math.hypot(b.x2 - b.x1, b.z2 - b.z1);
    if (len < 1) return;
    const ux = (b.x2 - b.x1) / len;
    const uz = (b.z2 - b.z1) / len;
    const W = b.w;
    const real = benched || !!ends;
    // (benched: groundAt at an end answers the tier's walk deck there)
    const d1 = ends ? ends[0] : benched ? groundAt(b.x1, b.z1) : grade + BRIDGE_DECK_TOP;
    const d2 = ends ? ends[1] : benched ? groundAt(b.x2, b.z2) : grade + BRIDGE_DECK_TOP;
    const onBank = real ? [moatSdf(sh, b.x1, b.z1) < 0, moatSdf(sh, b.x2, b.z2) < 0] : [true, true];
    if (!onBank[0] || !onBank[1]) {
      console.warn(`[moat] bridge (${b.x1.toFixed(1)}, ${b.z1.toFixed(1)})-(${b.x2.toFixed(1)}, ${b.z2.toFixed(1)}) ends inside the ${sh.dry ? 'ditch' : 'water'}: served too short`);
    }
    // a frame whose local X runs along the bridge (as the curtain runs')
    const f = new Frame((b.x1 + b.x2) / 2, (b.z1 + b.z2) / 2, Math.atan2(-uz, ux));
    /** The deck's top at `cx` along the frame: straight from end to end. */
    const deckAt = (cx: number) => d1 + (d2 - d1) * Math.min(1, Math.max(0, cx / len + 0.5));
    const pitch = Math.atan2(d2 - d1, len);
    const pc = Math.cos(pitch);
    const ps = Math.sin(pitch);
    const ax: V3 = [f.ex[0] * pc, ps, f.ex[2] * pc];
    const ay: V3 = [-f.ex[0] * ps, pc, -f.ex[2] * ps];
    /** A long piece laid along the deck's pitch, centred at `cx` (`dy` off the deck's top). */
    const along = (cx: number, dy: number, cz: number, sx: number, sy: number, sz: number, col: readonly number[]) => {
      const [wx, wz] = f.at(cx, cz);
      trim.put(ax, ay, sx / pc, sy, sz, [wx, deckAt(cx) + dy, wz], col);
    };
    /** The foot of a pier or an abutment `half` long a side of `cx` and
     *  `wide` across: the lowest dug ground under it (benched), else the bed. */
    const floorAt = inp.floorAt ?? groundAt;
    const bedAt = (cx: number, half: number, wide: number) => {
      if (!real) return grade - sh.depth - 0.25;
      let lo = Infinity;
      for (const q of [-half, 0, half]) {
        for (const o of [-wide / 2, 0, wide / 2]) lo = Math.min(lo, floorAt(...f.at(cx + q, o)));
      }
      return lo - 0.3;
    };
    const tint = stoneJit(key);
    const stone = colOf(tint, look.wall, wxOf(WX.FOOT));
    const coping = dressCol(tint, key, 0.9, wxOf(WX.HIGH));
    const wood = colOf([0.44, 0.34, 0.24], WALL.BOARD);
    const woodDark = colOf([0.34, 0.26, 0.19], WALL.BOARD);
    // the abutments: from the bank's edge out over the lip, under the deck
    const aLen = Math.min(len / 2, BRIDGE_ABUT + 0.7);
    const pier = (cx: number) => {
      const top = deckAt(cx) - 0.34;
      const bed = bedAt(cx, 0.5, W + 0.2);
      boxIn(trim, f, cx, (bed + top) / 2, 0, 0.95, top - bed, W + 0.2, stone);
      // a cutwater's cap
      boxIn(trim, f, cx, top + 0.02, 0, 1.05, 0.06, W + 0.3, coping);
    };
    for (const s of [-1, 1]) {
      const cx = s * (len / 2 - aLen / 2);
      if (!onBank[s < 0 ? 0 : 1]) {
        pier(s * (len / 2 - 0.5));
        continue;
      }
      const top = Math.min(deckAt(cx - aLen / 2), deckAt(cx + aLen / 2)) - 0.32;
      const bed = bedAt(cx, aLen / 2, W + 0.7);
      boxIn(trim, f, cx, (bed + top) / 2, 0, aLen, top - bed, W + 0.7, stone);
      // a stone kerb either side of the deck's end, coped in dressed stone
      for (const t of [-1, 1]) {
        along(cx, 0.3, t * (W / 2 + 0.12), aLen, 0.62, 0.46, stone);
        along(cx, 0.66, t * (W / 2 + 0.12), aLen + 0.04, 0.12, 0.56, coping);
      }
    }
    // the piers, in the water or on the ditch's floor between the abutments
    const span = len - 2 * aLen;
    const n = Math.max(1, Math.ceil(span / 3.6));
    for (let k = 1; k < n; k++) pier(-span / 2 + (k * span) / n);
    // the deck: planks across two stringers
    along(0, -0.09, 0, len - 0.06, 0.18, W, wood);
    for (const t of [-1, 1]) along(0, -0.3, t * (W / 2 - 0.35), span + 0.3, 0.26, 0.3, woodDark);
    // the rails over the water: posts and a top rail
    const posts = Math.max(2, Math.round(span / 1.8) + 1);
    for (const t of [-1, 1]) {
      const z = t * (W / 2 - 0.08);
      for (let k = 0; k < posts; k++) {
        const cx = -span / 2 + (k * span) / (posts - 1);
        boxIn(trim, f, cx, deckAt(cx) + 0.5, z, 0.14, 1.0, 0.14, woodDark);
      }
      along(0, 0.98, z, span, 0.1, 0.12, wood);
    }
    // (PLAN_CT2 D1, ct00: "Wood from the bridge should probably go to the door, looks odd to have a muddy patch
    // there") an end short of a door or a gate's arch on its line (facing back along it, within LANDING_REACH): the
    // deck runs on over the bank to it, from the end's height to the threshold's, on sleepers bedded in the ground
    if (ends || !real) return;
    for (const s of [-1, 1]) {
      const [ex, ez, ey] = s < 0 ? [b.x1, b.z1, d1] : [b.x2, b.z2, d2];
      const [dx, dz] = [ux * s, uz * s];
      let best: (typeof landings)[number] | null = null;
      let bt = Infinity;
      for (const ld of landings) {
        const t = (ld.x - ex) * dx + (ld.z - ez) * dz;
        const side = Math.abs((ld.z - ez) * dx - (ld.x - ex) * dz);
        if (t < 0.2 || t > LANDING_REACH || side > 1.2 || ld.nx * dx + ld.nz * dz > -0.8 || t >= bt) continue;
        [best, bt] = [ld, t];
      }
      if (!best) continue;
      // (ct2-water, round 4 ct00 door: "Hmmm that doesn't work. Might as well just use the cobblestone road") the deck
      // runs on only while it is over the ditch or the water (an end served a little inside the band); from the lip
      // on, the bank is solid ground and the way to the door is the town's setts (landingWays: the ground lays them)
      // (served bridges now reach the bank, castle_moat/town_castle: this is the guard for older data.) Both deck edges
      // are tested, not the centreline alone (a slanted bridge's lagging edge is still in the cut); a wet moat's bank is
      // carved out to MOAT.lip, a dry ditch's scarp starts at DITCH.top
      const lipS = sh.dry ? -0.2 : -MOAT.lip;
      let lip = 0;
      for (let t = 0; t <= bt; t += 0.25) {
        for (const o of [-W / 2, 0, W / 2]) if (moatSdf(sh, ex + dx * t - dz * o, ez + dz * t + dx * o) > lipS) lip = Math.min(bt, t + 0.25);
      }
      let run = bt;
      if (lip < bt - 0.3) {
        landingWays.push({ x1: ex + dx * Math.max(0, lip - 0.2), z1: ez + dz * Math.max(0, lip - 0.2), x2: best.x, z2: best.z, w: Math.min(W, best.w + 1) });
        run = lip;
      }
      // no deck over dry bank (a gap of 0.2..0.3 m), and none shorter than a plank and its sleepers
      if (lip <= 0 || (run < 0.3 && run < bt)) continue;
      // the bank end's height: along the way to the threshold, never sampled in the carved scarp (it pitched nose-down)
      const ry = run < bt ? ey + ((best.y - ey) * run) / bt : best.y;
      const lf = new Frame(ex + (dx * run) / 2, ez + (dz * run) / 2, Math.atan2(-dz, dx));
      const lp = Math.atan2(ry - ey, run);
      const [lc, ls] = [Math.cos(lp), Math.sin(lp)];
      const [mx, mz] = lf.at(0, 0);
      const top = (ey + ry) / 2;
      trim.put([lf.ex[0] * lc, ls, lf.ex[2] * lc], [-lf.ex[0] * ls, lc, -lf.ex[2] * ls], run / lc + 0.06, 0.18, W, [mx, top - 0.09, mz], wood);
      // the sleepers under it, at most 1.2 m apart, each down into the ground under its own length
      const n = Math.max(2, Math.ceil(run / 1.2) + 1);
      for (let k = 0; k < n; k++) {
        const cx = -run / 2 + 0.15 + ((run - 0.3) * k) / (n - 1);
        const y = ey + ((ry - ey) * (cx + run / 2)) / run - 0.18;
        let g = y;
        for (const o of [-W / 2, 0, W / 2]) g = Math.min(g, groundAt(...lf.at(cx, o)));
        if (y - g > 0.02) boxIn(trim, lf, cx, (y + g - 0.15) / 2, 0, 0.24, y - g + 0.15, W + 0.1, woodDark);
      }
    }
  };

  /**
   * A DRY DITCH's floor (K1, user 11-16): the trench is the TERRAIN, carved
   * (castleMoat.carveMoat) and painted by the ground shader (cut rock on its
   * steep faces, bare earth darkening toward the floor, trodden earth on the
   * floor, turf to the lip). The stone slabs that once faced it clipped the
   * ground and are gone; only a few fallen blocks lie on the floor, each
   * wholly on its flat (clear of the faces, no bridge over it) and seated on
   * the carved ground under its lowest corner (`floorAt`: a view with no
   * carved ground — the county miniature — lays none, rather than strew
   * them over flat turf).
   */
  const ditchBlocks = (sh: MoatShape) => {
    const floorAt = inp.floorAt;
    if (!floorAt) return;
    const deck = bridgeDeckAt(sh, 0);
    // (final review #45) a ring left dry over a stream's own channel (stream_arcs): no boulder in the stream
    const arc = moatStreamArc(sh);
    const S = sh.segs;
    const wt = look.wallTint;
    for (let i = 0; i < sh.n; i++) {
      const ax0 = S[i * 4];
      const az0 = S[i * 4 + 1];
      const L = Math.hypot(S[i * 4 + 2] - ax0, S[i * 4 + 3] - az0);
      if (L < 0.05) continue;
      const ux = (S[i * 4 + 2] - ax0) / L;
      const uz = (S[i * 4 + 3] - az0) / L;
      const k = Math.max(1, Math.ceil(L / 2.2));
      for (let p = 0; p < k; p++) {
        const cx = ax0 + (ux * L * (p + 0.5)) / k;
        const cz = az0 + (uz * L * (p + 0.5)) / k;
        const r = hash01(cx * 0.37, cz * 0.53);
        if (r > 0.2) continue;
        const sz = 0.35 + r * 2.4;
        const rr = 0.5 * Math.hypot(sz * 1.3, sz);
        const off = (hash01(cz * 0.29, cx * 0.41) - 0.5) * 2 * Math.max(0, sh.half - sh.scarp - rr);
        const px = cx - uz * off;
        const pz = cz + ux * off;
        if (moatSdf(sh, px, pz) < sh.scarp + rr || deck(px, pz) !== null || (arc && arc(px, pz) <= 0)) continue;
        const a = r * 21;
        const ca = Math.cos(a);
        const sa = Math.sin(a);
        let y = floorAt(px, pz);
        for (const [ox, oz] of [[-1, -1], [1, -1], [-1, 1], [1, 1]] as const) {
          const lx = ox * sz * 0.65;
          const lz = oz * sz * 0.5;
          y = Math.min(y, floorAt(px + lx * ca - lz * sa, pz + lx * sa + lz * ca));
        }
        // bedrock: the castle's stone darkened and dulled toward the earth
        const kk = 0.5 + 0.08 * hash01(px * 0.71, pz * 0.13 + 3.7);
        const tint: RGB = [(wt[0] * 0.6 + 0.2) * kk, (wt[1] * 0.6 + 0.176) * kk, (wt[2] * 0.6 + 0.144) * kk];
        trim.put([ca, 0, sa], UP, sz * 1.3, sz * 0.7, sz, [px, y + sz * 0.28, pz], colOf(tint, WALL.ROUGH, WX.FOOT));
      }
    }
  };

  // ===========================================================================
  // THE LOTS
  // ===========================================================================

  // (12-02) a loop, not a forEach: a step yields between the lots (buildSettlementStructuresSteps)
  for (let idx = 0; idx < layout.buildings.length; idx++) {
    const slot = layout.buildings[idx];
    if (inp.skipLot?.(slot, idx)) continue;
    yield;
    // (T6b) a town castle's lots take the castle's paths below, the town's lots the town's
    const isCastle = castleSlot(slot);
    const yaw = -slot.angle * DEG;
    // Castle set pieces can straddle stamped pad edges — seat them on the
    // LOWEST corner so walls, towers and gates never hover.
    // On REAL ground (benched) every lot stands on its own served bench, the
    // Keep on the house's (its lot is the whole massing rect, often over a
    // court left natural; keepMassing seats each block on the ground under it).
    let ground = benched && slot.name === 'Keep' ? (layout.terrace?.z_m ?? groundAt(slot.x, slot.z)) : groundAt(slot.x, slot.z);
    if (
      !benched &&
      isCastle &&
      (slot.shape === 'wall' || slot.shape === 'tower' || slot.shape === 'gate' || slot.name === 'Keep')
    ) {
      const hw = slot.w / 2;
      const hl = slot.l / 2;
      for (const [ox, oz] of [[-hw, -hl], [hw, -hl], [-hw, hl], [hw, hl]] as const) {
        const rx = ox * Math.cos(yaw) + oz * Math.sin(yaw);
        const rz = -ox * Math.sin(yaw) + oz * Math.cos(yaw);
        ground = Math.min(ground, groundAt(slot.x + rx, slot.z + rz));
      }
    }

    // A cached layout's old 'moat' lots — four boxes of water round the KEEP,
    // stamped before castles had a curtain — are water no more: the moat is
    // served out beyond the curtain (layout.moat) and laid after the lots.
    if (isCastle && slot.shape === 'moat') continue;
    if (isCastle && slot.shape === 'wall') {
      curtainWall(slot, ground, idx);
      continue;
    }
    if (isCastle && slot.shape === 'tower') {
      drumTower(slot.x, slot.z, (slot.w + slot.l) / 2, ground, 10.5 + (curtainLevel - 1) * 1.1, { roof: conedTop('outer'), flag: flatFlag('outer'), key: idx * 11, wall: true });
      continue;
    }
    if (isCastle && slot.shape === 'well') {
      castleWell(slot, idx, ground);
      continue;
    }
    // A garden bed is the dressing's: tilled ground, hurdles, rows of greens.
    if (isCastle && slot.shape === 'garden') continue;

    // Markets are open ground, not a building (never a Fish Market, which stays a quay shop).
    // The ground shader paves the square (settlementGround.ts, from `plazas`); no invisible
    // bodySource slab is emitted — real stalls and the market cross own picks on the square.
    if (!isCastle && /market/i.test(slot.name) && !/fish ?market/i.test(slot.name)) {
      const f = new Frame(slot.x, slot.z, yaw);
      const [wx, wz] = f.at(0, 0);
      plazas.push({ x: wx, z: wz, ux: f.ex[0], uz: f.ex[2], vx: f.ez[0], vz: f.ez[2], hw: (slot.w * 0.98) / 2, hl: (slot.l * 0.98) / 2 });
      // (its stalls are the dressing's — settlementDressing.ts)
      continue;
    }

    if (isCastle && slot.shape === 'gate') {
      gatehouse(slot, idx, ground);
      continue;
    }
    if (isCastle && slot.name === 'Keep' && slot.massing?.length) {
      yield* keepMassing(slot, idx, ground);
      continue;
    }
    if (isCastle && slot.name === 'Keep') {
      plainKeep(slot, idx, ground);
      continue;
    }
    const ps = slot.plot_state;
    if (ps === 'spare') continue;
    if (ps === 'fallen' || ps === 'burnt' || ps === 'building' || ps === 'abandoned') {
      const f = new Frame(slot.x, slot.z, yaw);
      const sb = sbOf(slot, idx);
      if (ps === 'fallen') buildFallenPlot(sb, f, ground, slot.w * 0.94, slot.l * 0.94, idx);
      else if (ps === 'burnt') buildBurntPlot(sb, f, ground, slot.w * 0.94, slot.l * 0.94, idx);
      else buildConstructionPlot(sb, f, ground, slot.w * 0.94, slot.l * 0.94, idx, clampStage((slot as StagedLot).build_stage), ps === 'abandoned');
      continue;
    }
    // (bug 20261120-152740) a town's watchtower is a tower, not a cottage: its KIND says so (the slot may be any lot)
    if (!isCastle && /watch ?tower/i.test(slot.kind || slot.name)) {
      watchtower(slot, idx, ground);
      continue;
    }
    ordinary(slot, idx, ground);
  }
  // (estates-int5) a pick-only building: an INVISIBLE body (ARCH_HIDDEN) inside its walls and under its eaves, so its
  // shadow (the hidden instance still casts) stays within the drawn house's own
  (inp.pickOnly ?? []).forEach((slot, i) => {
    const f = new Frame(slot.x, slot.z, -slot.angle * DEG);
    body.put(f.ex, UP, slot.w * 0.9, 4, slot.l * 0.9, [slot.x, groundAt(slot.x, slot.z) + 2, slot.z], [1, 1, 1, archAlpha(ARCH_HIDDEN)]);
    bodySlots.push(slot);
    bodyLotIndex.push(layout.buildings.length + i);
  });

  yield;
  // --- the moat -------------------------------------------------------------
  // A moated castle's water, served out beyond its curtain (backend
  // db/castle_moat.py): its surface MOAT.water under grade in the trench the
  // tier dug (castleMoat.carveMoat), and the king's road carried over it on a
  // BRIDGE — a timber deck on piers, with an abutment on either bank, all in
  // the castle's own stone. Grade is the keep's ground: nothing digs there.
  const moat = isCastle || townCastle ? moatShape(layout) : null;
  let moatWater: Mesh | null = null;
  if (moat) {
    const grade = keepLot ? groundAt(keepLot.x, keepLot.z) : groundAt(layout.size / 2, layout.size / 2);
    // A DRY ditch (wet: false) holds no water: the ground shader paints its cut faces, a few fallen blocks lie on its floor (K1).
    if (moat.dry) ditchBlocks(moat);
    // (a wet moat on real ground stands at its served level, castleMoat.moatLevel)
    else if (!inp.noMoatWater) moatWater = buildMoatWater(scene, moat, moatLevel(moat, benched, grade), [wind[0], wind[2]]);
    moat.moat.bridges.forEach((b, i) => moatBridge(b, grade, 900 + i * 7, moat));
  }
  // (PLAN_CT2 T11) a pounded moat's WEIRS (town_castle._weirs): a dressed-stone sill across the moat, its ends buried
  // in the banks (the earth shoulders are the carve's, castleMoat.moatPounds), its crest a hand under the upper
  // pound's water, which spills over it down a pale face to the lower pound; a weir is not a crossing (the walk keeps
  // off the band as ever)
  (moat && !moat.dry && benched ? moat.moat.weirs ?? [] : []).forEach((w, i) => {
    const f = new Frame(w.x, w.z, Math.atan2(-w.uz, w.ux));
    const tint = stoneJit(1500 + i * 7);
    const crest = w.crest - WEIR.sill;
    const bot = w.lower - FULL_MOAT.depth - 0.3;
    const span = w.width + 2.4;
    boxIn(trim, f, 0, (bot + crest) / 2, 0, WEIR.thick, crest - bot, span, colOf(tint, look.wall, wxOf(WX.FOOT)));
    boxIn(trim, f, 0, crest - 0.06, 0, WEIR.thick + 0.08, 0.12, span, dressCol(tint, 1500 + i * 7, 0.9, wxOf(WX.HIGH)));
    if (w.fall > 0.05) boxIn(trim, f, w.flow * (WEIR.thick / 2 + 0.04), (w.lower + w.upper) / 2, 0, 0.05, w.upper - w.lower, w.width - 1.0, [0.74, 0.8, 0.82, 1]);
  });
  /**
   * (PLAN_CT2 B1) A STONE BRIDGE over a wide river (fromSettlement.townCrossings marks it: `arches`, `hump`,
   * `water`): an abutment into each bank, `n` segmental arches on piers with pointed cutwaters up- and downstream
   * rising to the parapet, a voussoir ring round each arch in dressed stone, spandrels filled solid, a paved deck
   * humped to the middle (riverDeckAt: the very profile the walk stands on) and a parapet each side. All boxes in the
   * one trim bucket: no draw call of its own. The 111 m timber deck on posts every 3.6 m read as a jetty.
   */
  const stoneBridge = (b: RiverBridge, key: number) => {
    const A = b.arches!;
    const len = Math.hypot(b.x2 - b.x1, b.z2 - b.z1);
    if (len < 1) return;
    const f = new Frame((b.x1 + b.x2) / 2, (b.z1 + b.z2) / 2, Math.atan2(-(b.z2 - b.z1), b.x2 - b.x1));
    const deck = (cx: number) => riverDeckAt(b, cx + len / 2);
    const wl = b.water ?? Math.min(b.y1, b.y2) - 1.5;
    const W = b.w;
    const Wsp = W + 0.8; // parapet to parapet, outside
    const tint = stoneJit(key);
    const stone = colOf(tint, look.wall, wxOf(WX.FOOT));
    const coping = dressCol(tint, key, 0.9, wxOf(WX.HIGH));
    const ringCol = dressCol(tint, key + 3, 0.84, wxOf(WX.FOOT));
    const pave = colOf(mulRGB(tint, 0.8), look.wall, WX.NONE);
    const floorAt = inp.floorAt ?? groundAt;
    /** the lowest ground under a footing `half` along and `wide` across, at `cx` */
    const bed = (cx: number, half: number, wide: number) => {
      let lo = Infinity;
      for (const q of [-half, 0, half]) for (const o of [-wide / 2, 0, wide / 2]) lo = Math.min(lo, floorAt(...f.at(cx + q, o)));
      return Math.min(lo, wl) - 0.4;
    };
    const col = (x0: number, x1: number, y0: number, y1: number, wide: number, c: readonly number[]) => {
      if (y1 - y0 > 0.02) boxIn(trim, f, (x0 + x1) / 2, (y0 + y1) / 2, 0, x1 - x0, y1 - y0, wide, c);
    };
    /** a piece along the deck from x0 to x1, its top `dy` over the deck, `sy` deep, `sz` wide at `cz` */
    const seg = (x0: number, x1: number, dy: number, cz: number, sy: number, sz: number, c: readonly number[]) => {
      const dx = x1 - x0;
      const dyl = deck(x1) - deck(x0);
      const L = Math.hypot(dx, dyl);
      const [tx, ty] = [dx / L, dyl / L];
      const ay: V3 = [-f.ex[0] * ty, tx, -f.ex[2] * ty];
      const [wx, wz] = f.at((x0 + x1) / 2, cz);
      const top = (deck(x0) + deck(x1)) / 2 + dy;
      trim.put([f.ex[0] * tx, ty, f.ex[2] * tx], ay, L + 0.04, sy, sz, [wx - (ay[0] * sy) / 2, top - (ay[1] * sy) / 2, wz - (ay[2] * sy) / 2], c);
    };
    const UNDER = 0.28; // the masonry stops this far under the deck's top (the paving's)
    const S = len - 2 * A.abut;
    // the arches: segmental, the middle ones ~0.45 of their span, an outer one lower where the hump is (its foot
    // under the water if need be)
    for (let k = 0; k < A.n; k++) {
      const c = -S / 2 + A.span / 2 + k * (A.span + A.pier);
      const h = A.span / 2;
      const crown = deck(c) - STONE_DECK_OVER_CROWN;
      const rise = Math.min(0.5 * A.span, Math.max(0.2 * A.span, crown - (wl - 0.3)));
      const R = (h * h + rise * rise) / (2 * rise);
      const cy = crown - R;
      const th = Math.asin(Math.min(1, h / R));
      const intr = (x: number) => cy + Math.sqrt(Math.max(0, R * R - (x - c) * (x - c)));
      const ring = Math.min(0.95, 0.35 + A.span * 0.035);
      const m = Math.max(9, Math.ceil((2 * th * R) / 0.9));
      for (let j = 0; j < m; j++) {
        const p0 = -th + (2 * th * j) / m;
        const p1 = -th + (2 * th * (j + 1)) / m;
        const p = (p0 + p1) / 2;
        const [nx, ny] = [Math.sin(p), Math.cos(p)];
        const [wx, wz] = f.at(c + (R + ring / 2) * nx, 0);
        trim.put([f.ex[0] * ny, -nx, f.ex[2] * ny], [f.ex[0] * nx, ny, f.ex[2] * nx], 2 * (R + ring) * Math.sin((p1 - p0) / 2) + 0.03, ring, Wsp + 0.14,
          [wx, cy + (R + ring / 2) * ny, wz], ringCol);
      }
      // the spandrels: solid from the soffit up to the deck, in slices
      const q = Math.ceil(A.span / 0.6);
      for (let j = 0; j < q; j++) {
        const x0 = c - h + (A.span * j) / q;
        const x1 = c - h + (A.span * (j + 1)) / q;
        col(x0, x1, Math.max(intr(x0), intr(x1)) + 0.05, Math.min(deck(x0), deck(x1)) - UNDER, Wsp, stone);
      }
    }
    // the piers, each with a cutwater either side (a square stood on its corner) up to the parapet
    const d45 = Math.SQRT1_2;
    const diag: V3 = [(f.ex[0] + f.ez[0]) * d45, 0, (f.ex[2] + f.ez[2]) * d45];
    for (let k = 0; k + 1 < A.n; k++) {
      const p = -S / 2 + (k + 1) * (A.span + A.pier) - A.pier / 2;
      const top = Math.min(deck(p - A.pier / 2), deck(p + A.pier / 2)) - UNDER;
      const foot = bed(p, A.pier / 2, Wsp + A.pier);
      col(p - A.pier / 2, p + A.pier / 2, foot, top, Wsp, stone);
      for (const t of [-1, 1]) {
        const [wx, wz] = f.at(p, (t * Wsp) / 2);
        const a = A.pier * d45;
        trim.put(diag, UP, a, top - foot, a, [wx, (top + foot) / 2, wz], stone);
        trim.put(diag, UP, a + 0.14, 0.14, a + 0.14, [wx, top + 0.04, wz], coping);
      }
    }
    // the abutments, bank end to the first arch's springing, a little wider than the bridge
    for (const s of [-1, 1]) {
      const [x0, x1] = s < 0 ? [-len / 2, -S / 2] : [S / 2, len / 2];
      col(x0, x1, bed((x0 + x1) / 2, A.abut / 2, Wsp + 0.6), Math.min(deck(x0), deck(x1)) - UNDER, Wsp + 0.6, stone);
    }
    // the deck: paving over the whole width, and a parapet each side with its coping; a pier at each end of them
    const N = Math.max(2, Math.ceil(len / 2.5));
    for (let j = 0; j < N; j++) {
      const x0 = -len / 2 + (len * j) / N;
      const x1 = -len / 2 + (len * (j + 1)) / N;
      seg(x0, x1, 0, 0, 0.3, Wsp, pave);
      for (const t of [-1, 1]) {
        seg(x0, x1, 0.95, t * (W / 2 + 0.2), 1.25, 0.4, stone);
        seg(x0, x1, 1.07, t * (W / 2 + 0.2), 0.12, 0.52, coping);
      }
    }
    for (const s of [-1, 1]) {
      for (const t of [-1, 1]) {
        const x = s * (len / 2 - 0.3);
        boxIn(trim, f, x, deck(x) + 0.3, t * (W / 2 + 0.22), 0.62, 1.9, 0.62, stone);
        boxIn(trim, f, x, deck(x) + 1.3, t * (W / 2 + 0.22), 0.74, 0.12, 0.74, coping);
      }
    }
  };
  // (PLAN_CT2 T5a) a town's bridges over its river, in the town's stone (no keep: castleLook's old stone); (B1) a
  // wide river's in stone arches, a narrow one's timber as ever
  (inp.riverBridges ?? []).forEach(({ sh, b }, i) => {
    if (b.arches) stoneBridge(b, 1300 + i * 7);
    else moatBridge(b, b.y1, 1300 + i * 7, sh, [b.y1, b.y2]);
  });
  // (PLAN_CT2 C1) a leat's works: the feed's SLUICE at the moat (stone cheeks in the banks, a timber board across the
  // channel holding the head over the moat's water, two posts and a beam to draw it by), and each culvert's MOUTH (a
  // stone headwall across the channel under the street's edge, its dark arched opening at the water)
  (inp.leatWorks ?? []).forEach((wk, i) => {
    const f = new Frame(wk.x, wk.z, Math.atan2(-wk.uz, wk.ux));
    const tint = stoneJit(1400 + i * 7);
    const stone = colOf(tint, look.wall, wxOf(WX.FOOT));
    const coping = dressCol(tint, 1400 + i * 7, 0.9, wxOf(WX.HIGH));
    const bed = wk.level - LEAT.bed - 0.3;
    if (wk.kind === 'sluice') {
      const wood = colOf([0.42, 0.32, 0.22], WALL.BOARD);
      const top = wk.level + LEAT.crest + 0.15;
      for (const s of [-1, 1]) boxIn(trim, f, 0, (bed + top) / 2, s * (wk.w / 2 + 0.25), 0.9, top - bed, 0.7, stone);
      // the board, a hand over the head it holds; the posts and the beam over it
      boxIn(trim, f, 0, (bed + wk.level + 0.15) / 2, 0, 0.12, wk.level + 0.15 - bed, wk.w + 0.1, wood);
      for (const s of [-1, 1]) boxIn(trim, f, -0.14, (bed + top + 1.0) / 2, s * (wk.w / 2 - 0.1), 0.16, top + 1.0 - bed, 0.16, wood);
      boxIn(trim, f, -0.14, top + 0.95, 0, 0.2, 0.18, wk.w + 0.3, wood);
      return;
    }
    // a culvert's mouth: the headwall faces down the leat, away from the street (ux, uz)
    const top = wk.top + 0.25;
    boxIn(trim, f, 0.25, (bed + top) / 2, 0, 0.5, top - bed, wk.w + 1.6, stone);
    boxIn(trim, f, 0.25, top + 0.08, 0, 0.6, 0.16, wk.w + 1.7, coping);
    const aw = Math.min(wk.w * 0.8, 2.2);
    const ah = Math.max(0.5, Math.min(aw * 0.75, top - 0.35 - (wk.level - 0.3)));
    const y = wk.level - 0.3;
    boxIn(trim, f, 0.51, y + ah / 2, 0, 0.02, ah, aw, [0.05, 0.05, 0.05, 1]);
    ringOnFace(f, 0.5, 0, 1, 0, y, aw, ah, 0.3, ringTint());
  });

  yield;
  // --- the revetments (PLAN_WILD W6; CT-G castle_site.ward_floor) ------------
  // Where an open ward's floor was filled over a metre at its edge, a stone RETAINING FACE in the castle's stone
  // holds the bank (R5 below: laid on the served bank, flush with the floor, never a block wall). The heights are the
  // SERVED ground's (the benches and eased paths moved it after the record): the record says where, the walk's own
  // ground how high. Real ground only (a flat view has no bank to hold).
  const revetEdges: [number, number, number, number][] = [];
  const revetGaps: [number, number][] = [];
  const revetFeet: StructureOutput['footprints']['rects'] = [];
  const revetMeshes: Bucket[] = [];
  if ((isCastle || townCastle) && benched) {
    // the ways a retaining wall opens for: the served roads at their half-widths, and each bridge's deck (abutments
    // within it) a metre on past either end
    const ways: [number, number, number, number, number][] = [
      ...layout.roads.map((r) => [r.x1, r.z1, r.x2, r.z2, roadWidth(r.type) / 2] as [number, number, number, number, number]),
      ...(moat?.moat.bridges ?? []).map((b) => {
        const bl = Math.hypot(b.x2 - b.x1, b.z2 - b.z1) || 1;
        const [ox, oz] = [(b.x2 - b.x1) / bl, (b.z2 - b.z1) / bl];
        return [b.x1 - ox, b.z1 - oz, b.x2 + ox, b.z2 + oz, b.w / 2] as [number, number, number, number, number];
      }),
    ];
    const wayAt = (x: number, z: number) => ways.some(([x1, z1, x2, z2, hw]) => {
      const [vx, vz] = [x2 - x1, z2 - z1];
      const q = vx * vx + vz * vz;
      const k = q === 0 ? 0 : Math.max(0, Math.min(1, ((x - x1) * vx + (z - z1) * vz) / q));
      return Math.hypot(x - x1 - vx * k, z - z1 - vz * k) < hw + 0.6;
    });
    for (const rv of layout.terrace?.revetments ?? []) {
      if (!Array.isArray(rv.line) || rv.line.length < 2) continue;
      // the served line follows the ward's cells: eased (+-3 points) so the wall runs on a curve, not a stair
      const L = rv.line.map((_, i) => {
        const a = rv.line.slice(Math.max(0, i - 3), i + 4);
        return [a.reduce((s, p) => s + p[0], 0) / a.length, a.reduce((s, p) => s + p[1], 0) / a.length] as [number, number];
      });
      // which side is out: the side the ground falls away to, over the whole run
      let fall = 0;
      for (let i = 0; i + 1 < L.length; i++) {
        const [mx, mz] = [(L[i][0] + L[i + 1][0]) / 2, (L[i][1] + L[i + 1][1]) / 2];
        const tl = Math.hypot(L[i + 1][0] - L[i][0], L[i + 1][1] - L[i][1]) || 1;
        const [nx, nz] = [-(L[i + 1][1] - L[i][1]) / tl, (L[i + 1][0] - L[i][0]) / tl];
        fall += groundAt(mx - 2.5 * nx, mz - 2.5 * nz) - groundAt(mx + 2.5 * nx, mz + 2.5 * nz);
      }
      const out = fall >= 0 ? 1 : -1;
      const tint = stoneJit(31 + L.length);
      const col = colOf(mulRGB(tint, 0.92), look.wall, wxOf(WX.FOOT));
      // (R5, the user round 7: "I guess it's a type of wall?" - a stepped block wall standing proud of the bank) A
      // RETAINING FACE laid on the served bank: its coping flush with the floor's edge and following it unbroken, its
      // face down the bank to where the made ground ends (the record's drop) or the bank stops falling, within 6 m, its
      // foot buried. Never along a ditch (its own scarp holds that face) and never where the bank has fallen < 0.6 m
      // (36a1c19b: a free wall on flat ground); a 0.5 m parapet only where the drop passes 2 m.
      const n = L.length;
      const N: [number, number][] = [];
      const top: number[] = [];
      const foot: number[] = [];
      const reach: number[] = [];
      const ditch: boolean[] = [];
      for (let i = 0; i < n; i++) {
        const [ax, az] = L[Math.max(0, i - 1)];
        const [bx, bz] = L[Math.min(n - 1, i + 1)];
        const tl = Math.hypot(bx - ax, bz - az) || 1;
        const [nx, nz] = [(-(bz - az) / tl) * out, ((bx - ax) / tl) * out];
        const [px, pz] = L[i];
        const t0 = groundAt(px, pz);
        const want = Math.max(0.6, (rv.top_m?.[i] ?? 0) - (rv.foot_m?.[i] ?? 0));
        let [f, r] = [t0, 0];
        for (let d = 0.5; d <= 6; d += 0.5) {
          const g = groundAt(px + nx * d, pz + nz * d);
          if (f - g < 0.03) break;
          [f, r] = [g, d];
          if (t0 - g >= want) break;
        }
        let dug = false;
        for (let d = 0; moat && d <= r + 1.5; d += 0.5) dug = dug || moatSdf(moat, px + nx * d, pz + nz * d) > -1.5;
        N.push([nx, nz]);
        top.push(t0);
        foot.push(f);
        reach.push(r);
        ditch.push(dug);
      }
      const smooth = (v: number[]) => v.map((_, i) => {
        let s = 0;
        let k = 0;
        for (let j = Math.max(0, i - 4); j <= Math.min(n - 1, i + 4); j++, k++) s += v[j];
        return s / k;
      });
      const R = smooth(reach).map((r) => Math.max(1, r));
      // the face's rows across the bank (metres out from the edge, as a share of R), each hugging the served ground
      const rows = [-0.45, 0, 1 / 6, 2 / 6, 3 / 6, 4 / 6, 5 / 6, 1];
      const pos: number[] = [];
      const idx: number[] = [];
      let prev = -1;
      for (let i = 0; i < n; i++) {
        const [px, pz] = L[i];
        const [nx, nz] = N[i];
        const drop = top[i] - foot[i];
        // a way opens it (round 6, c1b18f65: the bridge ran into it), a ditch's scarp needs none, a bench levelled it
        let open = ditch[i] || drop < 0.6;
        for (let d = 0; !open && d <= R[i]; d += R[i] / 2) open = wayAt(px + nx * d, pz + nz * d);
        if (open) {
          if (!ditch[i] && drop >= 0.6) revetGaps.push([px, pz]);
          prev = -1;
          continue;
        }
        const base = pos.length / 3;
        for (const s of rows) {
          const d = s < 0 ? s : s * R[i];
          const y = groundAt(px + nx * d, pz + nz * d) + (s < 0 ? 0.06 : 0.16);
          pos.push(px + nx * d, y, pz + nz * d);
        }
        // the foot: on under the ground 0.3 m, past the face's last row
        pos.push(px + nx * (R[i] + 0.35), groundAt(px + nx * (R[i] + 0.35), pz + nz * (R[i] + 0.35)) - 0.3, pz + nz * (R[i] + 0.35));
        if (prev >= 0) {
          for (let k = 0; k < rows.length; k++) idx.push(prev + k, base + k, base + k + 1, prev + k, base + k + 1, prev + k + 1);
          const [qx, qz] = L[i - 1];
          const [ux, uz] = [px - qx, pz - qz];
          const len = Math.hypot(ux, uz) || 1;
          const Rm = (R[i] + R[i - 1]) / 2;
          const [mx, mz] = [(px + qx) / 2, (pz + qz) / 2];
          for (const d of [0, Rm]) revetEdges.push([qx + nx * d, qz + nz * d, px + nx * d, pz + nz * d]);
          revetFeet.push({ x: mx + nx * Rm / 2, z: mz + nz * Rm / 2, ux: ux / len, uz: uz / len, vx: nx, vz: nz, hw: len / 2, hl: Rm / 2 });
          // the parapet where the drop passes 2 m: a low wall on the coping, its top following the edge
          if (drop > 2 && top[i - 1] - foot[i - 1] > 2) {
            // (sheared along the run so its top climbs with the coping; its third axis ux x up, never a mirror)
            const k = (len + 0.1) / len;
            trim.pushArray([ux * k, (top[i] - top[i - 1]) * k, uz * k, 0, 0, 0.75, 0, 0, (-uz / len) * 0.45, 0, (ux / len) * 0.45, 0,
              mx - nx * 0.15, (top[i - 1] + top[i]) / 2 + 0.125, mz - nz * 0.15, 1], 0, col);
          }
        }
        prev = base;
      }
      if (idx.length) {
        const m = new Mesh('kit:revetment', scene);
        const vd = new VertexData();
        // (each triangle wound to face up and out: the bank's face is seen from above and outside; its normals the
        // upward face normals summed at each vertex, so the face shades smooth down the bank)
        const nrm: number[] = new Array(pos.length).fill(0);
        for (let t = 0; t < idx.length; t += 3) {
          const [a, b, c] = [idx[t], idx[t + 1], idx[t + 2]];
          const e1 = [pos[b * 3] - pos[a * 3], pos[b * 3 + 1] - pos[a * 3 + 1], pos[b * 3 + 2] - pos[a * 3 + 2]];
          const e2 = [pos[c * 3] - pos[a * 3], pos[c * 3 + 1] - pos[a * 3 + 1], pos[c * 3 + 2] - pos[a * 3 + 2]];
          let fn = [e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]];
          if (fn[1] < 0) fn = fn.map((v) => -v);
          // (wound as Geo.wind winds: cross(b - a, c - a) . up x frontWinding >= 0 faces the viewer)
          if ((e1[2] * e2[0] - e1[0] * e2[2]) * frontWinding() < 0) [idx[t + 1], idx[t + 2]] = [c, b];
          for (const v of [a, b, c]) for (let q = 0; q < 3; q++) nrm[v * 3 + q] += fn[q];
        }
        for (let v = 0; v < nrm.length; v += 3) {
          const l = Math.hypot(nrm[v], nrm[v + 1], nrm[v + 2]) || 1;
          for (let q = 0; q < 3; q++) nrm[v + q] /= l;
        }
        vd.positions = pos;
        vd.indices = idx;
        vd.normals = nrm;
        vd.uvs = new Array((pos.length / 3) * 2).fill(0);
        vd.applyToMesh(m);
        const b = mk(m, kit.wallMat);
        b.put([1, 0, 0], UP, 1, 1, 1, [0, 0, 0], col);
        revetMeshes.push(b);
      }
    }
  }

  yield;
  // --- the keep door's flight (PLAN_CT2 T3b/T6b; ct62 "sudden drop by the door") -----------------------------------
  // Where the keep's bench stands over its stand by more than the spine could climb, the floor records a short flight
  // from the door's sill (`top`, `top_m`) down to its stand (`foot`, `foot_m`): `n` dressed steps `w` wide, each
  // tread its share of the run, each block sunk to the ground under it, so the door is reached by steps, never a drop.
  for (const st of benched ? (layout.floor?.steps ?? []) : []) {
    const [dx, dz] = [st.foot[0] - st.top[0], st.foot[1] - st.top[1]];
    const run = Math.hypot(dx, dz);
    const n = Math.max(1, Math.round(st.n));
    if (!(run > 0.2) || !(st.w > 0)) continue;
    const [ux, uz] = [dx / run, dz / run];
    const tread = run / n;
    const rise = (st.top_m - st.foot_m) / n;
    for (let k = 0; k < n; k++) {
      const [cx, cz] = [st.top[0] + ux * (k + 0.5) * tread, st.top[1] + uz * (k + 0.5) * tread];
      const yTop = st.top_m - k * rise;
      const yBot = Math.min(st.foot_m, groundAt(cx, cz)) - 0.35;
      trim.put([ux, 0, uz], UP, tread + 0.04, yTop - yBot, st.w, [cx, (yTop + yBot) / 2, cz], dressCol(stoneJit(700 + k), 700 + k, 0.9, wxOf(WX.FOOT)));
    }
    // a cheek either side, the flight's own stone, from the sill's height down to the stand's
    for (const s of [-1, 1]) {
      const [cx, cz] = [st.top[0] + dx / 2 - uz * s * (st.w / 2 + 0.2), st.top[1] + dz / 2 + ux * s * (st.w / 2 + 0.2)];
      const yTop = (st.top_m + st.foot_m) / 2 + 0.25;
      const yBot = Math.min(st.foot_m, groundAt(cx, cz)) - 0.35;
      trim.put([ux, 0, uz], UP, run + 0.1, yTop - yBot, 0.4, [cx, (yTop + yBot) / 2, cz], colOf(stoneJit(s > 0 ? 761 : 760), look.wall, wxOf(WX.FOOT)));
    }
  }

  const reserved = isCastle && keepLot && !layout.buildings.some((b) => b.shape === 'wall' || (b.massing ?? []).some((m) => m.kind === 'wall'))
    ? layout.reserved_curtain?.outlines?.[0] : undefined;
  const kf = keepLot ? new Frame(keepLot.x, keepLot.z, -keepLot.angle * DEG) : null;
  const palRing = townCastle ? layout.town_castle?.palisade : kf && reserved ? reserved.map(([x, y]) => kf.at(x, y)) : undefined;
  const palRuns = townCastle ? layout.town_castle?.palisadeRuns : reserved ? layout.palisade : undefined;
  if (wallsBuildStage != null && (isCastle || townCastle)) {
    const wallSlots = layout.buildings.filter((b) => castleSlot(b) && b.shape === 'wall');
    buildCastleWallStage(sbOf(), palRuns, palRing, wallSlots, groundAt, clampStage(wallsBuildStage), look.wallTint, look.wall, wxOf(WX.FOOT));
  }

  yield;
  // --- commit ---------------------------------------------------------------
  const polys = [...polySrc.values()];
  for (const b of [
    body, trim, tymp, batter, drum, drumBatter, slab, pyramid, cone, windows, doorsB, archDoors, gateArches,
    archRings, flagField, flagCharge, ...(flagArmsFly ? [flagArmsFly] : []), ...(flagArmsHang ? [flagArmsHang] : []),
    blades, spires, domes, ironBox, ironDrum,
    ...polys.flatMap((p) => [p.prism, p.batter, p.spire]), ...revetMeshes, ...capSrc.values(),
  ]) {
    b.commit();
  }
  archDoorsPointed.commit();
  archRingsPointed.commit();
  gateArchesPointed.commit();
  gateVaults.commit();
  gateVaultsPointed.commit();
  castleWins.set?.commit();
  bodySource.isPickable = true;
  bodySource.thinInstanceEnablePicking = true;

  // --- footprints: read back what stands on the ground ----------------------
  // A body box, a curtain's batter or a keep block whose foot is at the
  // ground (a jettied upper storey is not); a tower's battered drum.
  // (a revetment's face stands on the bank it holds: the dressing keeps off it, as off the batter it was)
  const footprints: StructureOutput['footprints'] = { rects: [...revetFeet], discs: [] };
  const standsOnGround = (m: number[], o: number): boolean => {
    const bottom = m[o + 13] - Math.abs(m[o + 5]) / 2;
    return bottom <= groundAt(m[o + 12], m[o + 14]) + 0.6;
  };
  for (const b of [body, batter]) {
    for (let i = 0; i < b.count; i++) {
      const o = i * 16;
      if (b === body && archLayerOf(b.cols[i * 4 + 3]) === ARCH_HIDDEN) continue; // the market proxy
      if (!standsOnGround(b.mats, o)) continue;
      const ax = b.mats[o];
      const az = b.mats[o + 2];
      const cx = b.mats[o + 8];
      const cz = b.mats[o + 10];
      const la = Math.hypot(ax, az) || 1;
      const lc = Math.hypot(cx, cz) || 1;
      footprints.rects.push({
        x: b.mats[o + 12], z: b.mats[o + 14],
        ux: ax / la, uz: az / la, vx: cx / lc, vz: cz / lc, hw: la / 2, hl: lc / 2,
      });
    }
  }
  // A polygon tower's battered foot stands on the ground as a drum's does
  // (its circumscribed disc: the ground's contact shade is soft).
  for (const bat of [drumBatter, ...polys.map((p) => p.batter)]) {
    for (let i = 0; i < bat.count; i++) {
      const o = i * 16;
      if (!standsOnGround(bat.mats, o)) continue;
      footprints.discs.push({
        x: bat.mats[o + 12], z: bat.mats[o + 14],
        r: Math.hypot(bat.mats[o], bat.mats[o + 2]) / 2,
      });
    }
  }

  yield;
  // (PLAN_CT2 W1) a castle with no stone curtain stands in a timber PALISADE: a lone castle's on its reserved curtain
  // line (where the stone will stand: its lots were placed clear of it), a town castle's on its ward's edge
  const timber: Mesh[] = [];
  const timberBuilt = { footprints, revetEdges, revetGaps, casters: timber, receivers: [] };
  // (PLAN_SALLY D10) the castle stage of a siege shuts its gate (the town stage shuts the town's: townWall); its
  // postern stands in peace and war
  const palPostern = townCastle ? layout.town_castle?.postern : reserved ? layout.postern : undefined;
  if (palRuns?.length) buildPalisade(scene, palRuns, layout.roads, groundAt, timberBuilt, 0, layout.castle_shut === true, palPostern);
  else if (palRing && palRing.length >= 3) buildPalisade(scene, [{ pts: palRing, closed: true }], layout.roads, groundAt, timberBuilt, 1.2);

  const casters = [
    ...timber, bodySource, slab.mesh, pyramid.mesh, cone.mesh, drum.mesh, trim.mesh,
    spires.mesh, domes.mesh, blades.mesh,
    ...polys.flatMap((p) => [p.prism.mesh, p.spire.mesh]), ...[...capSrc.values()].map((c) => c.mesh),
  ].filter((m) => m.isEnabled());
  const receivers = [
    ...timber, bodySource, slab.mesh, pyramid.mesh, cone.mesh, drum.mesh, trim.mesh, tymp.mesh, batter.mesh, drumBatter.mesh,
    // (not the section caps: under the whole keep's hidden shell, see capOf)
    ...polys.flatMap((p) => [p.prism.mesh, p.spire.mesh, p.batter.mesh]),
    // the moat's water takes the castle's shadow (it casts none)
    ...(moatWater ? [moatWater] : []),
    // the outdoor lights' iron stands in the castle's shade (casts none: a
    // brazier's leg is a texel)
    ironBox.mesh, ironDrum.mesh,
  ].filter((m) => m.isEnabled());

  if (townWindows) {
    // A church's glass is a faint warm glow (a small lamp deep inside), an
    // alehouse's the ordinary windows' ember.
    const groups: ClassedWindows[] = [
      { cls: 'sacred', lampName: 'Sanctuary Lamp', tint: new Color3(0.34, 0.27, 0.22), mats: sacredGlowMats },
      { cls: 'late', tint: new Color3(1, 1, 1), mats: lateGlowMats },
    ];
    installClassedWindowGlow(scene, groups);
  }

  return {
    bodySource, bodySlots, bodyLotIndex, winGlowMats, casters, receivers, footprints, plazas,
    lights, castleWindows: castleWins.set, windowRules, hearths, lotTops, signSpots, drawnDoors, revetEdges, revetGaps,
    landingWays,
  };
}
