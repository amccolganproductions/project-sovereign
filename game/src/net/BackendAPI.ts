import type { RealmStance } from '../core/travelFormat';
import type { ArmsSpec } from '../ui/heraldry/index';
// The lord's own six bars ride home on every response that can move them.
// A TYPE import only — no runtime edge from the net layer to the HUD.
import type { NeedsPayload } from '../ui/HUDBar';
// settings.ts imports nothing — a leaf, so reading the debug toggle here costs
// no layering. It lives HERE rather than at the seven dossier call sites so
// that none of them can forget it.
import { settings } from '../core/settings';
// The client's one sky: every payload below that carries weather feeds it.
import { weatherStore } from '../core/weatherStore';
// The Intrigue Book's wire (C5) lives beside this file; its types re-export here.
import type {
  BlackmailDeed, BlackmailSpec, IntrigueBook, IntrigueResult, IntrigueStrikeResult, IntrigueTargetView,
  LetterBlackmailView, LeverageHeldOnYou, LeverageYouHold, ParleyLeverage, PlotAsk, PlotInviteCard, PlotRef,
} from './intrigue';
export type * from './intrigue';
import * as tsApi from './townServicesApi';
export type {
  PilgrimageVow, PilgrimageSite, PilgrimageState, PilgrimageActResult,
  MonasteryState, MonasteryActResult, HermitageState, HermitageActResult,
  FranchiseState, FranchiseActResult,
  WildVerbArchetype, WildVerbWeather, WildVerbBarterItem, WildVerbStashItem,
  WildVerbsState, WildVerbActResult, EstateFeatureKey, EstateState, EstateActResult,
} from './townServicesApi';

/** Hand a payload's weather to the client's one store; returns the payload. `viewer`:
 *  the weather is the viewer's own county's (HUD, tick, journey status, span step). */
function feedSky<T extends { weather?: WeatherNow; weather_map?: WeatherMap }>(p: T, viewer: boolean): T {
  if (p) {
    weatherStore.setMap(p.weather_map);
    weatherStore.setNow(p.weather, viewer);
  }
  return p;
}

const DEFAULT_BASE = 'http://127.0.0.1:8000';

// distributable build: intimate scenes locked to fade-to-black.
export const SOVEREIGN_DIST = import.meta.env.VITE_SOVEREIGN_DIST === '1';

/** A polygon as the backend stores it: a list of rings of [x, y] points. */
export type PolyRings = [number, number][][];

/** Why a door refused the walk (door_locks.door_verdict's kind). */
export type DoorRefusalKind = 'privacy' | 'night_bar' | 'bar' | 'lock';

/** Where the voices come from (backend/llm_providers.py). */
export type LlmProviderId = 'local' | 'claude' | 'nanogpt';
export type LlmCloudId = 'claude' | 'nanogpt';
/** Why a cloud call failed, in the bridge's words (cloud_bridge.py). */
export type LlmErrorReason = 'bad_key' | 'no_credit' | 'rate_limited' | 'overloaded' | 'offline' | 'model_gone';

export interface LlmModelRow {
  id: string;
  label: string;
  /** '$' .. '$$$$', or '?' for a custom model with no published price. */
  band: string;
  warn?: string;
  note?: string;
  /** NanoGPT: covered by the subscription. */
  subscription?: boolean;
  custom?: boolean;
  structured_output?: boolean;
  /** NanoGPT: the reasoning effort the model is run at (the lowest it takes),
   *  when the server sends it; the key check asks with the same. */
  reasoning?: string | null;
}

export interface LlmLastError {
  seq: number;
  reason: LlmErrorReason | string;
  message: string;
  at: number;
  cleared_at?: number;
}

export interface LocalModelInfo {
  id: string; label: string; note?: string; vram_hint?: string;
  size_bytes: number; installed: boolean; file?: string;
}

export interface ModelDownloadStatus {
  state: 'idle' | 'downloading' | 'done' | 'error' | 'cancelled' | string;
  model_id?: string | null; file_label?: string;
  downloaded_bytes: number; total_bytes: number; speed_bps: number;
  eta_s: number | null; error?: string | null;
}

export interface LocalGgufFile { name: string; path: string; size_bytes: number; }

export interface LlmState {
  provider: LlmProviderId | 'unconfigured';
  configured: boolean;
  local_available: boolean;
  local_runtime_available?: boolean;
  local_models?: LocalModelInfo[];
  download?: ModelDownloadStatus;
  custom_gguf?: string;
  available_ggufs?: LocalGgufFile[];
  models: { claude: LlmModelRow[]; nanogpt: LlmModelRow[] };
  chosen_model: { claude: string; nanogpt: string };
  custom_nanogpt: LlmModelRow | null;
  key_hint: { claude: string; nanogpt: string };
  boot_status: string;
  session_cost: number | null;
  last_error: LlmLastError | null;
  /** The launcher sets SOVEREIGN_LLM, which overrides the choice made here. */
  env_pinned?: boolean;
}

export interface LlmCheck {
  ok: boolean;
  reason: LlmErrorReason | '' | string;
  message: string;
}

export interface LlmStatus {
  provider: LlmProviderId | 'unconfigured';
  model?: string;
  last_error?: LlmLastError | null;
  session_cost?: number | null;
  calls?: number;
  throttled?: number;
}

/** A door that refused a walk — the 423 detail, path_check's `blocked`, and
 *  a multi-room travel's `blocked`. `can_trespass` is true only for a
 *  PRIVACY refusal: the player may choose to go in anyway (doors epic WP3). */
export interface BlockedDoor {
  room_id: string;
  narration: string;
  can_knock: boolean;
  kind?: DoorRefusalKind | null;
  can_trespass?: boolean;
}

/** A privacy door walked through on the player's choice, and who saw it
 *  (null seen_by: nobody did). */
export interface TrespassResult {
  room_id: string;
  seen: boolean;
  seen_by: string | null;
  observer?: string | null;
  event_id?: string | null;
}

/** One background decision as the debug idle-monitor shows it: what a soul
 *  chose to do this idle turn, and why. */
/** One read of llama-server for the debug token meter (GET /api/perf/llm). */
export interface LlmMeterSample {
  ok: boolean;
  why?: string;
  /** backend monotonic seconds at the read: rates divide by deltas of this */
  t?: number;
  slots?: { id: number; busy: boolean; decoded: number }[];
  /** running prompt totals (advance once per prompt, when its reading ends); null without --metrics */
  prompt?: { tokens: number; seconds: number } | null;
  decodes?: number | null;
}

export interface IdleDecision {
  seq: number;
  /** Wall-clock epoch seconds when the decision was logged. */
  t: number;
  /** Absolute game minute. */
  game_min: number;
  /** Human game time, e.g. "1066-09-14 14:30". */
  clock: string;
  cid: string | null;
  name: string;
  /** advance_plot | begin_scheme | chat | seek_person | brood … */
  intent: string;
  /** Whom the act was aimed at, if anyone ("the lord" for the player). */
  target: string | null;
  /** What the server actually did (brood, chat, seek:found, write_letter:sent…). */
  applied: string;
  /** The soul's one-sentence, in-character reasoning (LLM turns only). */
  reasoning: string | null;
  /** The note they left their future self. */
  note: string | null;
  /** The chronicle sentence of the act. */
  doing: string | null;
  /** Location room name where the decision/action took place. */
  room?: string | null;
  /** A rolled risky attempt and its band, e.g. "seduction → partial success". */
  challenge: string | null;
  /** Set on LANE events (search step, scene line, tail end) — undefined on
   *  real decisions. The monitor styles lanes muted. */
  kind?: string | null;
  /** bf1107b P5: on a scene line, the deeds it carried in short words
   *  ("offers intercourse -> Orm", "takes Orm's embrace", "kneels",
   *  "gives 2s -> Orm"); null/absent when it did none. */
  acts?: string[] | null;
}

export interface WorldLocation {
  id: string;
  name: string;
  type: string;
  x: number;
  y: number;
  elevation: number | null;
  polygon: PolyRings | null;
  /** Settlements and villages on the sea (the backend's blob.has_sea) —
   *  where the atlas moors a harbour. Absent from backends that predate it. */
  coastal?: boolean;
  /** What the place IS, as a new world stores it (the backend's blob.kind):
   *  'Castle' | 'Keep' (a fortification), 'City' | 'Town' (a settlement),
   *  'Village', 'Inn', 'Mine'. Read BEFORE the name — a new world's names no
   *  longer carry it ("Ashby Inn", a village named "Ashby"); an old world's
   *  places have no kind and the readers fall back to the name. */
  kind?: string;
  /** An estate mill's Riverbank point (E7b): no marsh blob, no county wetness. */
  estate_of?: boolean;
}

/** A toll house on the map (the Atlas epic's toll houses); `per_head` is
 *  what it charges each head that passes. Absent from backends that predate it. */
export interface WorldToll {
  id: string;
  name: string;
  x: number;
  y: number;
  kind: 'pass' | 'bridge' | 'road';
  per_head: number;
  county?: string | null;
}

export interface WorldTitle {
  id: string;
  name: string;
  tier: string;
  polygon: PolyRings | null;
}

export interface WorldRoad {
  from: string;
  to: string;
  cost: number | null;
  path: [number, number][] | null;
}

export interface WorldRiver {
  from: string;
  to: string;
  path: [number, number][] | null;
}

export type WeatherSky = 'clear' | 'overcast' | 'rain' | 'snow';

export interface WeatherNow {
  county: string | null;
  sky: WeatherSky;
  storm: boolean;
  strength: number;
  cover: number;
  fog: number;
  lying: number;
  temp: number;
  wind: [number, number];
}

export interface WeatherCountyCell {
  sky: WeatherSky;
  storm?: boolean;
  strength: number;
  cover: number;
  fog: number;
  lying: number;
  temp?: number;
}

export interface WeatherFront {
  id?: string;
  x: number;
  y: number;
  r: number;
  kind: 'rain' | 'showers' | 'snow' | 'storm' | 'overcast' | string;
  strength: number;
  vx: number;
  vy: number;
}

export interface WeatherMap {
  minute: number;
  wind: [number, number];
  counties: Record<string, WeatherCountyCell>;
  fronts: WeatherFront[];
}

export interface OverworldPayload {
  landmasses: { id: string; name: string; type: string; x: number; y: number }[];
  locations: WorldLocation[];
  titles: WorldTitle[];
  title_edges: {
    de_jure: [string, string][];
    de_facto: [string, string][];
    capitals: [string, string][];
  };
  roads: WorldRoad[];
  rivers: WorldRiver[];
  borders: [string, string][];
  contains: [string, string][];
  landmass_of: [string, string][];
  /** Toll houses, for the atlas's icons and hover rates. */
  tolls?: WorldToll[];
  weather_map?: WeatherMap;
  /** The LIVE seat holding of every held Count/Duke/King/Emperor title
   *  (world_api._overworld_realm_seats): the political modes' capital marks.
   *  Absent from older backends (no marks). */
  realm_seats?: RealmSeat[];
  /** (PLAN_RIVERS_I) the rule the world's rivers were forged under: 1 = the old trenched
   *  heightfield (the client's uncarve undoes it), 2 = no trench. Absent from older
   *  backends: treat as 1. */
  river_course_rule?: number;
}

export interface RealmSeat {
  title: string;
  tier: string;
  /** The seat holding's LocationNode id (its castle, else its first town). */
  holding: string;
  /** The seat county's LocationNode id. */
  county: string;
}

export interface TerrainMeta {
  overworld: { width: number; height: number; height_scale: number };
  local: Record<string, number> | null;
}

/** Zero-omniscience last-reported works/POI badge (db/poi_reports.badges_for_county). */
export interface PlaceReportBadge {
  day: number; age_days: number; source: string; label: string; summary: string;
  stage?: number | null; stalled?: string; frost?: boolean;
}

/** Discovery provenance for fog-gated secret POIs (outlaw sites). */
export interface PlaceDiscovered { how: string; day: number }

export interface CountyMember extends WorldLocation {
  /** Tier-2 decorative buildings: [x, y, type 0-3, facing-angle radians]. */
  visual_buildings: [number, number, number, number][] | null;
  /** Tier-2 decorative street polylines (world coords). */
  visual_roads: [number, number][][] | null;
  /** Enterable structures inside this member (wilderness POIs and the like).
   *  `interior`: 'built' when a purpose-built tier-3 inside exists (a
   *  windmill, a watermill, a monastery, a watchtower…) — the county map
   *  enters it; 'generic' when only the two-room fallback would be made — the
   *  county map gives it a placeholder card (a future epic). Absent from
   *  older backends (treated as 'built': entered as it always was). */
  structures: CountyStructure[];
  /** Settlements and villages only: the town's boundary rings (world
   *  coords, from its world-gen blob) — where the county map draws its wall,
   *  palisade or edge — and whether it stands on a river. `coastal` (on
   *  WorldLocation) says whether it is on the sea. Absent from older backends. */
  boundary?: [number, number][][] | null;
  river?: boolean;
  /** An estate mill's Riverbank point (E7b): not stacked under its castle's card. */
  estate_of?: boolean;
  /** (estates-flip) That estate's fort: the point is seen in its scene. */
  estate_fort?: string;
  /** Fortifications only: the castle's look (db/castle_style.py) and whether
   *  its plan AND grounds layout are cached (`miniature` — the county map may
   *  then fetch the settlement payload, served from cache, and build the true
   *  castle in miniature). Absent from older backends. */
  castle?: { miniature: boolean; style: CastleStyle | null } | null;
  /** Zero-omniscience last-reported works/POI badge from stored ledger; omitted when unreported. */
  report?: PlaceReportBadge | null;
  discovered?: PlaceDiscovered | null;
}

/** A structure under a county member (the county payload). */
export interface CountyStructure {
  id: string;
  name: string;
  x: number;
  y: number;
  interior?: 'built' | 'generic';
  /** An outdoor set-piece (a scene-mode kind): drawn inside its point's token,
   *  never as a token of its own. Absent from older backends. */
  scene?: boolean;
  /** An estate's own mill (E7b): not stacked under its castle's card. */
  estate_of?: boolean;
  /** (estates-flip) That estate's fort: the mill stands in its scene. */
  estate_fort?: string;
  /** What the structure IS (a new world's blob.kind): a wilderness landmark's
   *  BIOME_LOCATIONS name ("Lighthouse", "Salt Pans"…), 'Toll House', or the
   *  pass tollgate's. Read before the name; absent from an old world's. */
  kind?: string;
  report?: PlaceReportBadge | null;
  discovered?: PlaceDiscovered | null;
}

export interface MassingBlock {
  kind: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  h: number;
  /** Roof grammar written by castle_plan: ranges 'gable', towers and the
   *  gatehouse 'merlons'. Absent on older plans. */
  roof?: 'merlons' | 'gable' | 'hip' | 'flat';
  /** 'cyl' for round drum towers; boxes otherwise. */
  shape?: string;
  /** The plan's own height when backend/db/keep_dims.py grew the block
   *  (`h` is then the height both tiers draw); absent when it did not. */
  h_plan?: number;
  // --- THE PLAN IS THE CASTLE (backend db/keep_dims.py shell_massing, v3) ---
  // A served block carries its outline as its rooms make it, grown to the
  // storey views' outward wall faces; x1..y2 are then that outline's
  // axis-aligned ENVELOPE. All absent on an older backend (and on a curtain
  // `wall` block): the block is drawn from x1..y2 as it always was.
  /** A derived block (the roofed rooms no authored block held). */
  derived?: boolean;
  /** The authored footprint before any growth or re-shaping. */
  plan_rect?: [number, number, number, number];
  /** Each face's outward growth in metres: a box's +X, -X, +Y, -Y of its
   *  own frame (the plan frame, or its `yaw` frame); a polygon's or drum's
   *  one value (it grows evenly). */
  grow?: number[];
  /** A TURNED block: its bearing in DEGREES, counter-clockwise in the plan
   *  frame (x toward y), its centre, its length along the bearing and its
   *  depth across it (both grown). */
  yaw?: number;
  centre?: [number, number];
  length?: number;
  depth?: number;
  /** A tower that is a REGULAR POLYGON: its sides, its circumradius (grown)
   *  and the rooms' own, and its first corner's bearing (DEGREES, plan
   *  frame); `centre` its centre. */
  sides?: number;
  radius?: number;
  radius_plan?: number;
  rot?: number;
  /** The block's storey floors in metres over the grade floor (keep_dims'
   *  storey rule), grade first: its string courses and its windows' sills. */
  floors?: number[];
  /** The roof deck over its top storey, over grade: above it the block has
   *  no rooms (its height is the plan's exterior). */
  deck?: number;
  /** An authored block re-placed onto the turned rooms it was built from. */
  replaced?: boolean;
}

/** A window's kind as backend db/castle_windows.py serves it. The LEGACY
 *  kinds are only ever in Kuzu Window rows written before the medieval
 *  windows pass (a building payload whose rooms drifted from the plan falls
 *  back to them): map them (arrow_slit -> slit, square_light -> square,
 *  lancet -> single, mullioned -> two_light) before drawing. */
export type WindowKindServed = 'slit' | 'square' | 'single' | 'two_light' | 'great';
export type WindowKindLegacy = 'arrow_slit' | 'square_light' | 'lancet' | 'mullioned';

/** What a window holds (castle_windows.resolve_glazing, by the castle's
 *  wealth): nothing (a slit), leaded glass, oak shutters, stained glass. */
export type WindowGlazing = 'none' | 'leaded' | 'shutter' | 'stained';

/** A plan keep window's size and dress — on the Keep lot's KeepWindow and in
 *  a building payload window row's `blob` (metres; `sill` and `head` over the
 *  STOREY FLOOR, `head` the arch's crown: the springing follows the castle's
 *  `style.window_arch` — round: head - light_w / 2, pointed: head - 0.87 *
 *  light_w). A row the Kuzu fallback serves carries only `kind`. */
export interface KeepWindowBlob {
  kind: WindowKindServed | WindowKindLegacy | string;
  /** 1 | 2 | 3 lights (great 3, two_light 2, else 1). */
  lights: number;
  /** The OPENING's width along the wall (cut exactly this). */
  w: number;
  sill: number;
  head: number;
  glazing: WindowGlazing | string;
  /** A transom across the lights (a great window on a tall wall). */
  transom: boolean;
}

/** One window of a plan keep (backend db/castle_windows.py, served on the
 *  Keep lot by keep_dims.served_windows) — the list the storey views cut.
 *  Plan frame, ON ITS ROOM EDGE. */
export interface KeepWindow {
  room: string;
  /** Its storey. */
  z: number;
  /** Its centre on the room edge, its outward normal (plan frame). */
  x: number;
  y: number;
  nx: number;
  ny: number;
  /** The OPENING's width along the wall (an older backend: the plan's quad,
   *  1.5, whatever the kind). */
  w: number;
  /** 'outer' | 'court': what its wall looks out on. */
  cls: string;
  kind: WindowKindServed | WindowKindLegacy | string;
  /** KeepWindowBlob's fields (absent on an older backend). */
  lights?: number;
  sill?: number;
  head?: number;
  transom?: boolean;
  glazing?: WindowGlazing | string;
  /** The room-driven class the serve layer resolved `glazing` from:
   *  'none' | 'high' | 'low' | 'stained'. */
  glazing_class?: string;
  /** Its storey's floor in metres over the grade floor. */
  fy?: number;
  /** The served block whose face it sits on, which face (a box's +X, -X,
   *  +Y, -Y; a polygon's k-th from its first corner) and how far out along
   *  its normal that grown face stands. `off` null: the massing view has no
   *  face for it (a stair cell inside a tower's parent polygon, a room inside
   *  a bigger box) — the storey views still cut it. */
  block?: number | null;
  face?: number | null;
  off?: number | null;
  /** THE ONE LIST (Phase W, backend db/window_list.py): its stable id ('p<i>'
   *  the plan's i-th, 'f<j>' the fill's j-th) and that i or j (`seq`, the
   *  rolls' and shades' index); a fill light (`fill`, always `blind`: no
   *  room behind it, drawn outside only); `snapped` to a face further out
   *  than its room edge; `interior_only` (an oriel's: no block, drawn inside
   *  only); its room-edge point (`rx`, `ry`; null when blind); its served
   *  group (`group`, `group_i`, `group_n`) and how far along its face, from
   *  the group's first member, the group's stone may reach (`group_room`). */
  id?: string;
  seq?: number;
  fill?: boolean;
  blind?: boolean;
  snapped?: boolean;
  interior_only?: boolean;
  rx?: number | null;
  ry?: number | null;
  group?: string | null;
  group_i?: number | null;
  group_n?: number | null;
  group_room?: [number | null, number | null] | null;
  /** (FW1) a window snapped through its block's masonry: its foot on the
   *  face (`ox`, `oy`; else x, y + off along its normal) and that face's
   *  normal where it is turned from the window's (`fnx`, `fny`); one whose
   *  stone would meet another block's is kept inside (`interior_only`,
   *  `outside_why` 'stone'). */
  ox?: number | null;
  oy?: number | null;
  fnx?: number | null;
  fny?: number | null;
  outside_why?: string | null;
}

/** backend world_api._keep_lot_for: the fort's Keep lot (with its style and
 *  its keep_dims massing), its index in the grounds layout and its door. */
export interface KeepLotPayload {
  index: number;
  lot: LayoutBuilding;
  door: [number, number] | null;
  size?: number | null;
}

/** backend/db/keep_dims.py's account of a keep's heights, per massing block
 *  in the plan's order (the building payload carries it; debug and bench). */
export interface KeepDims {
  version: number;
  /** The entrance's storey: every height is measured from its floor. */
  grade: number;
  blocks: {
    h_plan: number;
    h: number;
    grown: boolean;
    /** The highest storey of the rooms standing in the block. */
    top_z: number | null;
    /** That storey is a wall walk (its floor is the block's roof). */
    walk: boolean;
    /** The roof deck (or walk) the rooms need, over the grade floor. */
    need: number | null;
    /** Exterior with no interior (a porch, a gate tower): no room stands in
     *  it and rooms cover little of it. The interior stands it among the
     *  storeys as a solid block (render/keepShell.ts `only`). */
    standalone?: boolean;
    /** The plan keys of the rooms standing in it (assign_rooms; a derived
     *  block's too). Absent on an older backend. */
    rooms?: string[];
  }[];
  /** The great halls and chapels that open into their roof: on the top
   *  storey of their block, they do not lift it (render/openRoof.ts). By
   *  plan key, with the block and the eaves they rise to (over grade). */
  open_roof?: { key: string; block: number; eaves: number }[];
}

export interface LayoutBuilding {
  x: number;
  z: number;
  name: string;
  district: string;
  w: number;
  l: number;
  /** Facing angle in DEGREES (shapely convention upstream). */
  angle: number;
  shape: string;
  structure_id: string;
  /** What the building IS (Living Towns): its structure's charter
   *  subcategory ("Bakery", "Tavern", "Small House"), else the slot's name.
   *  Attached at serve time; absent on an older backend. Read it through
   *  render/townTrades.ts `slotKind`. */
  kind?: string;
  /** Its own name ("Dewi's Bakery", "The Old Crank"), '' when it has none
   *  (dwellings, civic and holy buildings, an unstaffed shop). Attached at
   *  serve time; absent on an older backend. Shown through
   *  render/townTrades.ts `slotCalled`. */
  title?: string;
  /** CastlePlan exterior blocks (lot-local frame): ranges/towers/gatehouse. */
  massing?: MassingBlock[];
  /** Seeded stone tint multipliers [r,g,b] for this castle's masonry. */
  tint?: [number, number, number];
  /** The castle's look (backend db/castle_style.py), on the Keep lot only,
   *  attached at serve time. Absent on an older backend: the castle is then
   *  drawn as it always was. */
  style?: CastleStyle;
  /** A plan keep's windows (backend db/castle_windows.py), on the Keep lot
   *  only, attached at serve time: the massing views draw these where the
   *  storey views cut them. Absent: the keep rolls its own grid as it did. */
  windows?: KeepWindow[];
  /** (PLAN_CT2 T6b) A castle lot drawn in a TOWN's scene (T4b's _town_castle_view, folded in by
   *  fromSettlement.withTownCastle): its index in the FORT's layout and the fort, for /lot/{i}?fort_id=. */
  fort_lot?: boolean;
  /** (PLAN_CT2 T4b) a curtain/tower/gate lot a finished walls work added to a town castle (generate_on_demand.raise_castle_walls). */
  town_ring?: boolean;
  /** (estates-scene2) an estate hamlet's cottage (estateWorks.foldHamlet): raised by the server only, never by index. */
  hamlet_lot?: boolean;
  /** (estates-int5) an estate's mill house (estateWorks.estateMillSlot): never a lot of the layout, only its pick. */
  estate_mill?: boolean;
  fort_id?: string;
  fort_lot_index?: number | null;
  /** (db/palisade.fit_gardens) a garden the castle's palisade cut too small to keep: not drawn. A garden it cut to fit
   *  is served smaller, `cut`. */
  dropped?: boolean;
  cut?: boolean;
  /** (town layout v2, db/town_plots) the plot's state: 'built' | 'spare' | 'empty' | 'fallen' | 'burnt'.
   *  Absent on a v1 lot (built). 'spare', 'fallen' and 'burnt' have no door (town_layout.NO_DOOR_STATES). */
  plot_state?: string;
  build_stage?: number;
  work_condition?: number;
  work_key?: string;
}

type RGB3 = [number, number, number];

/** db/castle_style.py's output — one dict for every tier that draws the
 *  castle. Tints are albedo-like, on the settlement kit's WALL_TINTS scale. */
export interface CastleStyle {
  version: number;
  rank: 'landless' | 'count' | 'duke' | 'king' | 'emperor' | string;
  wealth: 'rich' | 'middling' | 'poor' | string;
  border: boolean;
  region: 'coast' | 'lowland' | 'upland' | 'vale' | string;
  stone: 'limestone' | 'sandstone' | 'granite' | 'red_sandstone' | string;
  masonry: 'ashlar' | 'squared_rubble' | 'rough_rubble' | string;
  /** How much dressed stone trims the walls: quoins, surrounds, courses. */
  dressing: 'full' | 'some' | 'little' | string;
  stone_tint: RGB3;
  dressing_tint: RGB3;
  limewash: boolean;
  limewash_tint: RGB3 | null;
  roof: 'slate' | 'tile' | 'lead' | 'shingle' | string;
  roof_tint: RGB3;
  cone: 'slate' | 'tile' | 'lead' | 'shingle' | string;
  cone_tint: RGB3;
  /** 0..1 strengths for the wall shader's weathering. */
  weathering: { streaks: number; damp: number; moss: number };
  /** Every window's head: Romanesque 'round' (most castles) or 'pointed'
   *  (grander ones). Absent on an older backend. */
  window_arch?: 'round' | 'pointed' | string;
  /** Keep round tower form: 'smooth' (drum) or 'faceted' (polygon). */
  tower_form?: 'smooth' | 'faceted' | string;
  /** Round-arched window group style: 'frame' (surround) or 'arcade' (columns). */
  group_round?: 'frame' | 'arcade' | string;
  /** The realm's MAP colours (fallback) and optional heraldic ArmsSpec (Epic 2.5). */
  banner: { field: RGB3; charge: RGB3; source: string; realm: string; liege: string | null; arms?: ArmsSpec | null } | null;
  site?: { elevation: number | null; sea_px: number | null; mountain: boolean; river: boolean };
}

export interface LayoutRoad {
  x1: number;
  z1: number;
  x2: number;
  z2: number;
  type: 'kings_road' | 'arterial' | 'street' | 'track' | string;
  /** (PLAN_CT2 T6b) A town castle's own way (features[castle].ways, withTownCastle): laid on the castle's graded
   *  floor, never stamped, no hedge along it. */
  castle?: boolean;
  /** (PLAN_ESTATES E2) The served bed's width, metres (an estate's ways). */
  width?: number;
}

/** (PLAN_CT2 PAL) One run of a castle's palisade (backend db/palisade.py): its stake line, closed round, or open where
 *  it ends butted on a town wall. */
export interface PalisadeRun {
  pts: [number, number][];
  closed: boolean;
  /** an open run's ends' ties: the town wall's own line (or its tower's point) each end butts on - its walk edge
   *  carried on to it, so no way slips between the stakes and the wall */
  ties?: ([number, number] | null)[];
}

/** (PLAN_SALLY D10, db/palisade.postern) A castle's POSTERN in its palisade: a `w` (1.2 m) barred door at (x, z), its
 *  way out at `bearing_deg`, over the ditch by a `plank` metres long from `plank_at` out (0: no ditch). `out_to` (in a
 *  siege only): the place a foot walk out by it leads (player_travel's target with sally_confirm). */
export interface Postern {
  x: number;
  z: number;
  bearing_deg: number;
  w: number;
  plank: number;
  plank_at?: number;
  out_to?: string | null;
}

export interface SettlementLayout {
  name: string;
  /** 'castle_grounds' marks a fortification bailey (special rendering); (PLAN_ESTATES E6) 'estate' a lone castle's whole
   *  estate, served under the fort's id: a wild host (a town's) with a castle's semantics (settlementLand.isEstate). */
  kind?: string;
  size: number;
  elevation_type: string;
  has_coast: boolean;
  has_river: boolean;
  seed: number;
  buildings: LayoutBuilding[];
  roads: LayoutRoad[];
  /** A moated castle's water, served outside its curtain (backend
   *  db/castle_moat.py; drawn by render/castleMoat.ts). Absent: no moat. */
  moat?: LayoutMoat;
  /** Castle grounds only (backend castle_site.scene_ground, PLAN_T T2): the
   *  served heightmap is the REAL ground with each building on its own bench
   *  (`benches`); `z_m` is the Keep's. An older cache serves no `benches`. */
  terrace?: {
    z_m?: number;
    source?: string;
    benches?: { key: string; z_m: number; fall_m: number }[];
    /** (CT-G castle_site.ward_floor) where an open ward's floor was filled over a metre at its edge: the edge's
     *  `line` (world x, z, a metre apart), the floor's height inside it and the natural ground's at it. */
    revetments?: { line: [number, number][]; top_m: number[]; foot_m: number[] }[];
  };
  /** (PLAN_CT2 T6b) A town castle's floor as served (features[castle].floor): its keep-door flights of steps (T3b:
   *  the door's sill `top` down to its stand `foot`, world metres, `n` steps `w` metres wide). */
  floor?: { steps?: { door: string; top: [number, number]; foot: [number, number]; top_m: number; foot_m: number; rise_m: number; n: number; w: number }[] };
  /** (PLAN_CT2 T6b) Set when withTownCastle folded the town's castle in: the first castle lot's index and the fort. */
  town_castle?: {
    first: number; fort_id: string; poly: [number, number][]; palisade?: [number, number][]; palisadeRuns?: PalisadeRun[];
    postern?: Postern;
    /** (PLAN_ESTATES E6) where the road meets the castle (features[castle].gate, else street_end): an estate's setts
     *  and its arrival's fall-back. */
    gate?: [number, number];
    curtain_level?: number;
    walls_build_stage?: number;
    walls_condition?: number;
  };
  /** (PLAN_ESTATES E3) An estate's ground: its fields (`strip_deg` the way the strips run), pasture, orchard, woods. */
  ground?: { patches?: { kind: string; poly: [number, number][]; strip_deg?: number | null }[] };
  /** (PLAN_CT2 PAL) A rule-2 lone castle's palisade line as served (world_api._with_palisade), grounds metres. */
  palisade?: PalisadeRun[];
  /** (PLAN_SALLY S2a) A rule-2 lone castle's postern in that palisade. */
  postern?: Postern;
  /** (PLAN_SALLY D10) A siege at the CASTLE stage: its palisade gate and its town-wall `castle_gate` are shut (the
   *  town stage shuts the town's outer gates: `walls.shut`). Absent otherwise. */
  castle_shut?: boolean;
  /** (PLAN_CT2 W1) The castle (a lone fort's, or the town's) is under siege (world_api._fort_besieged): its curtain
   *  and towers hang their hoardings. Absent in peace. */
  besieged?: boolean;
  /** An unwalled castle's curtain-to-be (castle_envelope.footprint: curtain_outline's), keep-centred plan metres;
   *  served only while no curtain stands. W1 draws its palisade on `outlines[0]`. */
  reserved_curtain?: { outlines?: [number, number][][] } | null;
  /** (PLAN_CT2 T5a) A v2 town's water (backend town_plan._water_out, town metres; absent on a v1 layout): the river
   *  with its surface at each vertex, the streams (no levels), the sea's or a lake's polygon. */
  water?: {
    river: { line: [number, number][]; width: number; level: number; levels: number[]; flow_bearing_deg: number; form?: string; through?: boolean } | null;
    streams: { line: [number, number][]; width: number }[];
    coast: { kind: string; lake: boolean; bearing_deg: number; line: [number, number][]; poly: [number, number][]; level: number } | null;
  };
  /** (T5a) Where a way crosses the water (town_plan.crossings_out): its span a -> b, deck width, the deck's height at
   *  each end (a ford's and a ferry's: the water's). */
  crossings?: { kind: 'bridge' | 'ford' | 'ferry' | string; a: [number, number]; b: [number, number]; width: number; carries: string; level: number; levels: [number, number] }[];
  /** (T5a) A v2 town's plots (yards and gardens worn) and greens. */
  plots?: { poly: [number, number][]; founded: number; state: string; kind: string; building: number | null }[];
  /** (PLAN_CT2 T14) A rule-2 walled town: its houses' crofts are drawn as deep as their served row plots. */
  burgages?: boolean;
  greens?: { kind: string; poly: [number, number][] }[];
  /** (PLAN_CT2 T6a) A v2 town's wall (town_plan.walls_rec; drawn by render/townWall.ts). Null: none. */
  walls?: TownWalls | null;
  curtain_level?: number;
  walls_build_stage?: number;
  walls_condition?: number;
  port_cogs?: { building: { build_stage: number; abandoned?: boolean } | null; moored: { id: string; name: string }[] } | null;
}

/** The town wall as served (backend town_plan.walls_out + walls_rec), town metres. `kind` 'wall' is stone (level 2),
 *  'ditch' a ditch and palisade (level 1); `built` false a dormant line (missing: built). `castle_arc` names which of
 *  `line` is the castle's own ring (CT-6: drawn once, by the castle); a tower flagged `castle_tower`/`castle_line` is
 *  the castle's. */
export interface TownWalls {
  built?: boolean;
  kind: 'wall' | 'ditch' | string;
  form: string;
  line: [number, number][][];
  lines?: [number, number][][];
  poly: [number, number][];
  gates: { x: number; z: number; road_type: string; kind: 'gate' | 'postern' | string; bearing_deg: number; bridgehead?: boolean; castle_gate?: boolean; bridge_axis?: boolean;
    /** (PLAN_SALLY D10) the back way out: kind 'sally' a 1.2 m barred door (on the castle's arc, or a fresh one), or a
     *  minor 'postern' gate so tagged; `out_to` in a siege, `plank` over the castle's ditch */
    sally?: boolean; castle_sally?: boolean; plank?: number; plank_at?: number; out_to?: string | null }[];
  towers: { x: number; z: number; kind: 'junction' | 'corner' | 'end' | 'interval' | string; castle_tower?: boolean; castle_line?: boolean; drum?: boolean }[];
  castle_arc?: [number, number][][];
  junctions?: [number, number][];
  castle_arc_on_line?: boolean;
  shared?: { arc: [number, number][]; towers: [number, number, number, number][]; built_by: 'castle' | 'town'; len_m: number };
  /** (PLAN_CT2 T7b) the gates are shut by war (a siege at the town stage); absent otherwise. */
  shut?: boolean;
  /** (PLAN_CT2 PAL) an unwalled castle's shared arc drawn as the town's wall (db/palisade.py, straightened): those
   *  lines of `line`, and the ward they bound - their country side is the side off it, not off `poly`. */
  ward_arcs?: [number, number][][];
  ward_poly?: [number, number][];
  build_stage?: number;
  work_condition?: number;
}

/** A dry bank kept round an outbuilding standing where the water would run:
 *  an oriented rect (centre, unit axes, half extents) grown by `r`. */
export interface MoatCut {
  x: number;
  z: number;
  ux: number;
  uz: number;
  vx: number;
  vz: number;
  hw: number;
  hl: number;
  r: number;
}

/** The moat as a STROKE: every point nearer the closed centreline `line`
 *  than width / 2 is water, less the `cuts` — but never the first `channel`
 *  metres inside the inner lip. `bridges` carry the king's road over it. */
export interface LayoutMoat {
  source: 'template' | 'curtain' | 'keep' | 'ditch' | 'reserve' | string;
  /** false: a DRY rock-cut ditch, no water in it (absent: water, as before). */
  wet?: boolean;
  /** false: an OPEN line (a spur's neck, a scarp's run) whose ends do not
   *  meet; absent or true: a closed ring, served without its last point
   *  repeated. An open line may be 2 points. */
  closed?: boolean;
  /** The served water level or ditch floor, world metres (the castle's
   *  terrace less the depth), when the castle stands on a site. */
  grade?: number;
  line: [number, number][];
  width: number;
  cuts: MoatCut[];
  channel?: number;
  bridges: { x1: number; z1: number; x2: number; z2: number; w: number }[];
  /** The gate's landing, clear of the water (castle_moat._landing): where a
   *  pose-less lord stands on arriving and his muster rings him. */
  landing?: [number, number];
  /** (PLAN_CT2 T1) A town castle's wet moat fed from the town's water: the leat's span (x1, z1 -> x2, z2), its
   *  width, the feeding water's surface (`river_m`). */
  channel_to_river?: {
    x1: number; z1: number; x2: number; z2: number; w: number; river_m?: number; step_m?: number;
    /** (T1b, town_castle._leat) the FEED, taken off the water upstream (line: the water's bank -> the ring), and the
     *  OVERFLOW back to it (the ring -> the water's bank); either may be null. */
    feed?: LayoutLeat | null;
    overflow?: LayoutLeat | null;
  } | null;
  /** (PLAN_CT2 T11, town_castle._pounds) A full moat on sloping ground held in POUNDS round its ring: each an arc
   *  `t` (t0 -> t1 metres along the ring from its first point, over t = 0 when t0 > t1) with its water's level (`grade`
   *  is then the gate's pound's), and between each and the next a WEIR across the moat at `t` (x, z; ux, uz the ring's
   *  way there, t rising; `flow` +1 where the water spills toward t rising), its crest the upper pound's level. */
  pounds?: { t: [number, number]; level: number; dry?: boolean }[];
  weirs?: { t: number; x: number; z: number; ux: number; uz: number; width: number; upper: number; lower: number; crest: number; fall: number; flow: number }[];
  /** (E2 moat, town_castle._partly) An ESTATE's moat: its cut never deeper than this under the ground (the water
   *  shallowing where the ground rises), and a `dry` pound a dry ditch, the water's shore rising at either end.
   *  Never served for a town castle. */
  dig_max?: number;
  /** (E2b-fix) An estate ring's stretches over a stream (ring t, as `pounds`): the stream's own channel is the moat
   *  there, neither dug nor watered. */
  stream_arcs?: [number, number][];
  /** (E2b) A FLOWING cut (`closed: false`, `line` upstream first): its water's surface per vertex of `line`, falling
   *  by arc length, its ends on the stream's (or river's) centreline at `take_off` and `rejoin`. */
  flowing?: boolean;
  levels?: number[];
  take_off?: { x: number; z: number; level: number; kind: string; water_w: number };
  rejoin?: { x: number; z: number; level: number; kind: string; water_w: number };
}

/** (PLAN_CT2 T1b) A town castle moat's leat, town metres: its straight line, the water's surface at either end
 *  (falling 1:500 on a feed; the moat's level to the water's on an overflow), the sluice's step at the moat (a feed:
 *  what its head stands over the moat's water), the lowest natural ground under it, its width and where a street or
 *  the town wall crosses it. */
export interface LayoutLeat {
  line: [number, number][];
  levels: [number, number];
  step_m: number;
  len_m?: number;
  reach_m?: number;
  ground_min_m?: number;
  w: number;
  kind?: string;
  culverts?: { x: number; z: number; on: string }[];
}

export interface SettlementStructure {
  id: string;
  name: string;
  local_x: number;
  local_y: number;
  width: number;
  height: number;
  blob: Record<string, unknown>;
}

export interface SiegeCampPose {
  x: number;
  z: number;
  yaw: number;
}

export interface SiegeCampTent extends SiegeCampPose {
  kind: 'pavilion' | 'soldier';
}

export interface SiegeCampEngine extends SiegeCampPose {
  kind: 'ram' | 'tower' | 'trebuchet' | 'mantlet';
}

export interface SiegeCampOverlay {
  active: boolean;
  war_id: string;
  attacker_name?: string;
  banner_color?: string;
  /** Epic 2.5: besieging attacker's heraldic ArmsSpec (optional, falls back to banner_color). */
  attacker_arms?: ArmsSpec | null;
  stage: 'town' | 'castle';
  works_prog: number;
  battle_ongoing: boolean;
  camp_center: [number, number];
  facing_deg: number;
  tents: SiegeCampTent[];
  watchfires: [number, number][];
  engines: SiegeCampEngine[];
  pickets: SiegeCampPose[];
  banners: SiegeCampPose[];
  cavalry_posts: SiegeCampPose[];
  resting_share: number;
}

export interface BaileyWorkAnchor extends SiegeCampPose {
  built: boolean;
  stage: number;
}

export interface BaileyWorksOverlay {
  barracks?: BaileyWorkAnchor;
  armoury?: BaileyWorkAnchor;
  stables?: BaileyWorkAnchor;
}

export interface WarBattleground {
  loc_id: string;
  name: string;
  kind: string;
  tier: 'settlement' | 'interior';
  county_id?: string;
  is_siege?: boolean;
  terrain?: string;
}

/** An individual owned or hired mount's identity & visual metadata (Epic 2.5 Part A). */
export interface HorseLook {
  item_id?: string;
  name?: string;
  given_name?: string;
  breed?: string;
  breed_label?: string;
  coat?: string;
  tint?: number;
  speed_mult?: number;
  lame_until_day?: number;
  is_lame?: boolean;
  primary?: boolean;
  hired?: { sid: string; town: string; rate_d: number; since_day: number } | null;
  stabled?: boolean;
  stable_sid?: string;
  stable_town?: string;
  /** Optional owner/rider hints when carried in arrival.party_mounts. */
  rider_id?: string;
  guard?: boolean;
}

export interface SettlementPayload {
  settlement: {
    id: string;
    name: string;
    type: string;
    x: number;
    y: number;
    elevation: number | null;
    blob: Record<string, unknown> | null;
  };
  county: { id: string; name: string } | null;
  layout: SettlementLayout;
  structures: SettlementStructure[];
  /** structure_id → [x, z] front-door point in layout-local coords. */
  doors: Record<string, [number, number]>;
  terrain: { side: number; heightmap_url: string } | null;
  generated: boolean;
  weather?: WeatherNow;
  /** Where a party riding in stands (db/town_arrival: the stables' yard when
   *  they are near the road in, else the road's mouth); towns and villages only. */
  arrival?: { x: number; z: number; facing: [number, number]; stables: [number, number] | null;
              at?: 'stables' | 'gate' | 'castle_gate' | string;
              /** His own horse came with him (he rode in, or this is his seat town):
               *  the settlement tier stands it at the arrival point (towns-missing B5). */
              mounted?: boolean;
              /** The lord's active mount look/identity (Epic 2.5 Part A). */
              mount?: HorseLook | null;
              /** Up to four mounted party companions/knights/guards tethered beside him. */
              party_mounts?: HorseLook[] } | null;
  /** Towns M6 P10: what the player knows of this place's lots (by LOT index).
   *  `all` in his own realm and on castle grounds; absent on an older backend
   *  (everything known). Read through net/knownPlacesApi.ts `KnownPlaces`. */
  known?: { all: boolean; lots: number[] };
  /** W2b: serve-time terrain-masked 3D besieging camp outside the walls. */
  siege_camp?: SiegeCampOverlay | null;
  /** W2b: serve-time castle bailey military works anchors inside the ward. */
  bailey_works?: BaileyWorksOverlay | null;
  /** Epic 2.5: county/town heraldic arms (Settlement/Village) or fort arms (Fortification). */
  town_arms?: ArmsSpec | null;
  keep_arms?: ArmsSpec | null;
}

export interface BuildingRoom {
  id: string;
  name: string;
  z_level: number;
  local_x: number;
  local_y: number;
  polygon: PolyRings | null;
  /** Style hints written at generation ({style: {floor, wall, kind, kit?}};
   *  `kit` is a WallKitName beside valid legacy floor/wall tokens). */
  blob?: Record<string, unknown> | null;
}

export interface BuildingAsset {
  id: string;
  name: string;
  room_id: string;
  z_level: number;
  local_x: number;
  local_y: number;
  /** Backend-authored facing (layout-frame, atan2(dx, dz)); null → client guesses. */
  yaw?: number | null;
  /** Open Country's props vary: a size (0.6..1.6) and a tint (-1 lush .. 1
   *  dry). Read from here, or from the asset's own blob — `assetLook` (tiers/
   *  interiorProps) takes whichever the server wrote; both absent is a
   *  prop drawn as its spec has it. */
  scale?: number | null;
  tint?: number | null;
  /** A rafter-hung piece (P1 CONTRACT section 3; served beside scale/tint):
   *  hung from the roof frame above it (`landmark_roofs`), else at 2.4 m. */
  hang?: boolean | null;
  /** A town hall's banner (db/town_hall_plan.emit): the town's key (its
   *  settlement id), drawn in that town's colours (interiorProps armsKey). */
  arms?: string | null;
  blob?: {
    scale?: number | null;
    tint?: number | null;
    /** A rafter-hung piece (P1 CONTRACT section 3): the client hangs it from
     *  the roof frame above it (`landmark_roofs`), else at a 2.4 m hook. */
    hang?: boolean | null;
  } | null;
}

/**
 * The country a building stands in — `scene` on the building payload, for a
 * wild scene (a wilderness point's open-air room) and for a landmark in the
 * open country; null for everything else. The server mints it
 * (db/open_country.py), the client dresses the ground by it (world/wild,
 * the outdoor renderer, and render/wildProps.ts).
 */
export interface WildScene {
  /** The point's type — one of the open country's biomes ("Forest", "Riverbank"…). */
  biome: string;
  /** The landmark's kind, or the biome itself for a point's own scene. */
  kind: string;
  /** Degrees, 0 = map north (-z in the room), clockwise; null = no water. */
  water_bearing: number | null;
  water: 'river' | 'lake' | 'sea' | 'fen' | null;
  /** 0..1 tree density. */
  woods: number;
  /** 0..1 roughness: rocks, slope. */
  relief: number;
  /** The high biomes in winter. The grounds' own snow cover (the weather
   *  seed) still applies on top. */
  snow: boolean;
}

export type DoorKind = 'small' | 'normal' | 'grand' | 'portal' | 'gate';

export interface BuildingDoor {
  from: string;
  to: string;
  locked: boolean;
  lock_dc: number;
  path: [number, number][] | null;
  kind?: 'small' | 'normal' | 'grand' | 'portal' | 'gate';
}

export interface BuildingEntrance {
  room: string;
  locked: boolean;
  lock_dc: number;
  path: [number, number][] | null;
  kind?: 'small' | 'normal' | 'grand' | 'portal' | 'gate';
}

export interface BuildingStamp {
  building_id: string;
  geo_sig: string;
  date: string;
  besieged: boolean;
  present: boolean;
}

export interface BuildingPayload {
  geo_sig?: string;
  building: {
    id: string;
    name: string;
    local_x: number;
    local_y: number;
    width: number;
    height: number;
    blob: Record<string, unknown> | null;
    /** Castle plan exterior blocks (plan frame, origin-centred) for the
     *  roof view; null for any building without a cached plan. Rooms were
     *  emitted from this frame: rotate by `massing_angle` degrees about
     *  the origin, then translate by (local_x, local_y). */
    massing?: MassingBlock[] | null;
    massing_angle?: number;
    /** A plan-built keep's look — the one castle_style the settlement
     *  tier's Keep lot carries. Null/absent on anything else. */
    style?: CastleStyle | null;
    keep_dims?: KeepDims | null;
    /** The Keep lot exactly as the settlement payload serves it — for the
     *  interior's roof view, built by the settlement tier's own builder
     *  (render/keepShell.ts). Null/absent on anything but a plan-built keep. */
    keep_lot?: KeepLotPayload | null;
    /** The roof over each enclosed top-storey room of a stamped v2 landmark,
     *  as the room sees it from inside (P1 CONTRACT section 2). Absent on
     *  everything else, and then nothing is drawn (today's behaviour). */
    landmark_roofs?: LandmarkRoof[] | null;
  };
  /** The place stepping OUT leads to. A town's is `{id, name}` with NO `type` (absent type
   *  = a settlement, as ever). A wild place names its way out with a `type`: a wild scene's
   *  (or a wilderness landmark's) is the POINT, typed by its biome ("Forest"…); a county
   *  inn's is its POI ("Traveler's Inn"). `county` is the County at or above it. */
  parent: {
    id: string;
    name: string;
    type?: string;
    county?: { id: string; name: string } | null;
    /** (PLAN_CT2 T4b) a keep or bailey building of a castle the town draws: `id` is the TOWN, `door` the
     *  building's door in the town's metres (`stand` for the keep, `sill` for an outbuilding). */
    fort_id?: string;
    door?: { sill?: [number, number] | null; stand?: [number, number] | null } | null;
  } | null;
  rooms: BuildingRoom[];
  /** Window rows: `polygon` the opening's quad in the layout frame, `blob` a
   *  KeepWindowBlob for a plan-built keep (only `kind`, possibly a legacy
   *  one, on a Kuzu fallback row). */
  windows: BuildingRoom[];
  asset_points: BuildingAsset[];
  doors: BuildingDoor[];
  entrances: BuildingEntrance[];
  /** `met` (HAS_MET) gates figures; `named` (KNOWS_NAME) gates the name.
   *  `name` is the real name only when met AND named, else a station
   *  descriptor ("A countess", "A miller"). */
  occupants: {
    id: string;
    name: string;
    met?: boolean;
    named?: boolean;
    is_placeholder: boolean;
    figure?: FigureBundle | null;
  }[];
  /** room_id → resident character ids assigned to sleep there. */
  sleepers: Record<string, string[]>;
  /** light_state.building_lights at the moment the building was read: every
   *  room's level and every fitting's burning state. What the interior shows
   *  before (or without — a building seen from afar) a room read of its own;
   *  a room read's `lights` replaces it. Absent on an older server. */
  lights?: BuildingLights | null;
  /** The open country the building stands in (a wild scene, or a landmark in
   *  the wilds), or null/absent: a castle, a house, an inn. */
  scene?: WildScene | null;
  /** A WILD HOST's real ground (the Open Country look, db/wild_map.py): the
   *  heightmap the outdoor renderer drapes (game/src/world/wild). Present only
   *  on a wild host — a wilderness landmark, or a landmark-less point's
   *  `{point}_scene`; null/absent everywhere else, and everything else is
   *  drawn exactly as before. */
  terrain?: WildTerrainRef | null;
  /** The wild host's layout, served with `terrain` (THE SPIKE CONTRACT). */
  wild_layout?: WildLayoutPayload | null;
  /** The wild landmark's exterior massing, when the server serves it beside
   *  the layout rather than inside `wild_layout.landmark` (S7). */
  massing?: WildMassingBlock[] | null;
  weather?: WeatherNow;
  /** A mill's working machinery (the mill slice, logs/poi-mill/CONTRACT.md):
   *  present ONLY on a mill minted by the new planner (`blob.landmark_plan`);
   *  absent everywhere else, and then nothing is drawn (an old mill looks as
   *  it always did). Read once per building read. */
  machine?: MillMachine | null;
  /** Epic 2.5: keep/fort heraldic arms (castle buildings) or parent county/town arms (town halls). */
  keep_arms?: ArmsSpec | null;
  town_arms?: ArmsSpec | null;
}

/** A room style's wall KIT (Room.blob.style.kit, beside valid legacy floor/wall).
 *  The mill slice's three and P1's five (logs/poi-p1/CONTRACT.md section 1). */
export type WallKitName =
  | 'plank'
  | 'timber_frame'
  | 'stone_timber'
  | 'log'
  | 'wattle'
  | 'drystone'
  | 'turf'
  | 'cob';

/** One landmark room's roof, seen from inside (P1 CONTRACT section 2). Plan
 *  coordinates are the frame of the room polygons (x -> scene x, y -> scene z). */
export interface LandmarkRoof {
  /** The plan_key of the room it covers. */
  room_key: string;
  mode: 'gable' | 'lean_to';
  /** The room footprint. */
  ring: [number, number][];
  /** gable: the ridge line's two ends. */
  ridge: [[number, number], [number, number]] | null;
  /** lean_to: the high wall line; the roof falls to the opposite side. */
  high_edge: [[number, number], [number, number]] | null;
  /** Wall head above the storey floor (metres). */
  eave_h: number;
  /** Metres from the eaves to the ridge / high edge. */
  rise: number;
  material: 'thatch' | 'shingle' | 'slate' | 'turf' | 'tile';
}

/** One part of a mill's gear train (CONTRACT section 2). */
export interface MachinePart {
  /** Unique within the machine. */
  id: string;
  /** waterwheel | wheel_shaft | pit_wheel | wallower | upright_shaft | great_spur | stone_nut |
   *  runner_stone | bed_stone | hopper | meal_spout | meal_bin | sack_hoist; windmill: sails |
   *  windshaft | brake_wheel. */
  part: string;
  /** Plan position (metres), the frame of the room polygons (x -> scene x, y -> scene z). */
  x: number;
  y: number;
  /** The storey whose floor the part stands on or hangs under. */
  z_level: number;
  /** Height of the part's centre above that storey's floor (metres). */
  h: number;
  /** Rotation axis, unit, as [plan_x, plan_y, up]. */
  axis: [number, number, number];
  /** Radius (m); a shaft's half thickness. */
  r: number;
  /** Shafts only: length along the axis (m). */
  len: number;
  /** Gears only. */
  teeth: number;
  /** The part that drives this one; null for the prime mover. */
  from: string | null;
}

/** A mill's machine descriptor, with the drive of the moment (CONTRACT sections 2-3, v2 B). */
export interface MillMachine {
  kind: 'watermill' | 'windmill' | string;
  version: number;
  parts: MachinePart[];
  /** 0.0-1.7: 0 stands still (night, heavy snow, becalmed, a gale). */
  drive: number;
  /** Debugging only, never shown to the player. */
  drive_reason?: string;
  /** A watermill whose sluice is let down (heavy lying snow): drawn shut. */
  sluice?: 'open' | 'shut' | string;
  /** A windmill with its cloths furled (becalmed or a gale). */
  reefed?: boolean;
}

/**
 * Where a wild host's heightmap lives. Float32 metres, row-major, `side` x
 * `side` samples `cell` metres apart, rows running +z; sample (0, 0) stands at
 * `origin` in the interior's own frame (x east, z south). Heights are metres
 * relative to the host's pad — y = 0 is the landmark's ground floor (or the
 * point's centre) — so a cliff's sea lies far below zero.
 */
export interface WildTerrainRef {
  url: string;
  side: number;
  cell: number;
  origin: [number, number];
}

/** One block of a wild landmark's exterior (S7). */
export interface WildMassingBlock {
  shape: 'box' | 'tower' | 'lean_to' | string;
  x: number;
  z: number;
  w: number;
  d: number;
  h: number;
  r_base?: number;
  r_top?: number;
  roof: 'thatch' | 'slate' | 'turf' | 'none' | 'gallery' | string;
}

/** The wild host's layout, in the interior's frame (THE SPIKE CONTRACT). */
export interface WildLayoutPayload {
  version: number;
  biome: string;
  kind: string;
  center: [number, number];
  /** Walkable radius: the wild room is the square twice this across. */
  heart: number;
  /** y of the sea or lake surface, when there is one. */
  sea_level: number | null;
  roads: { cls: 'kings' | 'local' | 'track' | string; w: number; pts: [number, number][] }[];
  paths: { w: number; pts: [number, number][] }[];
  water: {
    kind: 'sea' | 'river' | 'lake' | 'fen' | string;
    level: number;
    poly: [number, number][] | null;
    line: [number, number][] | null;
    width: number | null;
    flow: [number, number] | null;
  }[];
  /** The cliff-top edge line, when the coast is a cliff. */
  cliff: [number, number][] | null;
  stands: { species: string; x: number; z: number; r: number; density: number }[];
  rocks: { x: number; z: number; r: number; h: number }[];
  landmark: {
    kind: string;
    yaw: number;
    door: [number, number];
    footprint: [number, number][];
    pad_y: number;
    massing: WildMassingBlock[];
    material: 'timber' | 'stone' | 'rubble' | string;
    /** A stamped v2 landmark's wall kit, and its upper storey's where that
     *  differs (world/wild/layout WildLandmark): the exterior is painted of
     *  it. Absent: `material` as ever. */
    kit?: WallKitName | string;
    kit_upper?: WallKitName | string;
  } | null;
  silhouettes: { kind: 'castle' | 'village' | 'town' | string; bearing_deg: number; dist_m: number }[];
  cover: { grass: number; bracken: number; heather: number; marram: number; reed: number };
  /** Open-air set-piece place (null/absent on old payloads): pad and understory-clear radii. */
  site?: { kind: string; pad_r: number; clear_r: number } | null;
  work_state?: WildWorkState;
}

export type WildWorkState = { build_stage?: number; abandoned?: boolean; condition?: number; key?: string; beacon_lit?: boolean };

export interface CountyPayload {
  county: {
    id: string;
    name: string;
    x: number;
    y: number;
    elevation: number | null;
    polygon: PolyRings | null;
    /** What runs through the county (read from its towns' blobs), for the
     *  county map's dressing. Absent from older backends. */
    has_sea?: boolean;
    has_river?: boolean;
    has_mountain?: boolean;
  };
  /** Includes the county's Traveler's Inns even when the world never gave
   *  them a CONTAINS edge (found by the polygon). */
  members: CountyMember[];
  roads: WorldRoad[];
  neighbors: { id: string; name: string }[];
  weather?: WeatherNow;
}

/** The boot damage scan's detail (backend db/damage_scan.py). `crash`: a full
 *  read of the world's tables killed the scanner. `scrambled`: the read worked
 *  but these columns hold other rows' data (the Kuzu null-insert bug), with the
 *  count of bad rows per column. */
export interface WorldDamage {
  kind: 'crash' | 'scrambled';
  columns: Record<string, number>;
  note: string;
}

export interface HealthPayload {
  status: string;
  service?: string;
  world_damaged?: boolean;
  world_damage?: WorldDamage | null;
}

/**
 * Thin client for the Python FastAPI backend (the game's brain).
 * Override the base with `?backend=http://host:port`.
 */
export class BackendAPI {
  readonly base: string;

  constructor(base?: string) {
    this.base = base ?? new URLSearchParams(location.search).get('backend') ?? DEFAULT_BASE;
  }

  /** THE LORD'S EARSHOT (PLAN_EARSHOT A4): the street tier pins where he stands before every
   *  talk request (chat, who_next, interject, invite, hail), so the server measures who is in
   *  earshot from where he really is. Set by SettlementTier while he walks a street; null
   *  elsewhere (indoors nothing changes). A failed pin never blocks the talk. */
  beforeTalk: (() => Promise<void>) | null = null;

  private async pinForTalk(): Promise<void> {
    const pin = this.beforeTalk;
    if (!pin) return;
    try {
      await Promise.race([pin(), new Promise<void>((r) => setTimeout(r, 4_000))]);
    } catch {
      /* the talk goes ahead from the last pin */
    }
  }

  private async getJSON<T>(path: string, timeoutMs = 60_000): Promise<T> {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), timeoutMs);
    try {
      const res = await fetch(`${this.base}${path}`, { signal: ctl.signal });
      if (!res.ok) throw new Error(`GET ${path} → HTTP ${res.status}`);
      return (await res.json()) as T;
    } finally {
      clearTimeout(timer);
    }
  }

  async available(): Promise<boolean> {
    try {
      await this.getJSON('/api/health', 2500);
      return true;
    } catch {
      return false;
    }
  }

  /** /api/health in full — including the boot damage scan's verdict on the
   *  world the backend opened. null when the backend does not answer. An older
   *  backend simply omits the damage fields; read them as "not damaged". */
  async health(): Promise<HealthPayload | null> {
    try {
      return await this.getJSON<HealthPayload>('/api/health', 2500);
    } catch {
      return null;
    }
  }

  overworld(): Promise<OverworldPayload> {
    return this.getJSON<OverworldPayload>('/api/world/overworld').then((p) => feedSky(p, false));
  }

  county(id: string): Promise<CountyPayload> {
    return this.getJSON<CountyPayload>(`/api/world/county/${encodeURIComponent(id)}`).then((p) => feedSky(p, false));
  }

  /** Ensure a castle/mine/inn POI is enterable; returns its structures. */
  poi(id: string): Promise<{ poi_id: string; structures: { id: string; name: string }[] }> {
    return this.estateRetry(() => this.getJSON(`/api/world/poi/${encodeURIComponent(id)}`, 120_000));
  }

  /** A 503 = a lone castle's estate still being planned past the server's own 45 s wait (or a save woke the wait):
   *  asked again a few times (E5c/E5d: the settlement, a POI, a lot). */
  private async estateRetry<T>(ask: () => Promise<T>): Promise<T> {
    for (let i = 0; ; i++) {
      try {
        return await ask();
      } catch (e) {
        if (i >= 5 || !/HTTP 503/.test(String(e))) throw e;
        await new Promise<void>((res) => setTimeout(res, 2000));
      }
    }
  }

  async settlement(id: string): Promise<SettlementPayload> {
    // Lazy: only the layout geometry generates here (~0.5s fresh city).
    const p = await this.estateRetry(() =>
      this.getJSON<SettlementPayload>(`/api/world/settlement/${encodeURIComponent(id)}`, 60_000));
    return feedSky(p, false);
  }

  /** Materialize one building lot on click; returns its structure id. */
  settlementLot(
    settlementId: string,
    lotIndex: number,
    /** (PLAN_CT2 T6b) a castle lot drawn in this town's scene: its fort (lotIndex then the fort layout's). */
    fortId?: string,
  ): Promise<{ structure_id: string; generated: boolean }> {
    const fort = fortId ? `?fort_id=${encodeURIComponent(fortId)}` : '';
    return this.estateRetry(() => this.getJSON(
      `/api/world/settlement/${encodeURIComponent(settlementId)}/lot/${lotIndex}${fort}`,
      60_000,
    ));
  }

  /** The signs the lord means to talk to someone (towns B8): `held` is the whole set of
   *  souls he is dwelling beside or hovering NOW (a soul gone from it is dropped from the
   *  background-writing queue if her sheet has not begun); `door` a building he stands at. */
  settlementIntent(
    settlementId: string,
    held: string[],
    door?: string | null,
  ): Promise<{ ok: boolean; queued?: string[]; dropped?: string[] }> {
    return this.postJSON(
      `/api/world/settlement/${encodeURIComponent(settlementId)}/intent`,
      { held, door: door ?? null },
      15_000,
    );
  }

  /** THE STREET'S BENCHES ARE FURNITURE (on-foot P2.1b / P2.2a.2, S3.8): the benches the
   *  town's dressing stood (only the client knows its walls), minted idempotently as
   *  AssetPoints under the settlement (409 when he is not in it). Answers every AssetPoint the
   *  settlement holds, in BuildingAsset's shape. */
  settlementFurniture(
    settlementId: string,
    pieces: { key: string; kind: 'bench'; x: number; z: number; yaw: number }[],
  ): Promise<{ ok: boolean; minted: number; assets: BuildingAsset[] }> {
    return this.postJSON(
      `/api/world/settlement/${encodeURIComponent(settlementId)}/furniture`,
      { pieces },
      15_000,
    );
  }

  /** Fetch a raw binary by backend-relative URL (e.g. tier3 heightmaps). */
  async binary(path: string): Promise<ArrayBuffer> {
    const res = await fetch(`${this.base}${path}`);
    if (!res.ok) throw new Error(`GET ${path} → HTTP ${res.status}`);
    return res.arrayBuffer();
  }

  building(id: string): Promise<BuildingPayload> {
    return this.getJSON<BuildingPayload>(`/api/world/building/${encodeURIComponent(id)}`).then((p) => feedSky(p, false));
  }

  /** (PLAN_CT2 T7b) Where entering this fort lands, when its town lays it out (CastleEntry). */
  castleEntry(fortId: string): Promise<CastleEntry> {
    return this.getJSON<CastleEntry>(`/api/world/fort/${encodeURIComponent(fortId)}/entry`);
  }

  /** Lightweight keep-retention stamp: geo_sig, world date, siege flag and presence. */
  buildingStamp(id: string): Promise<BuildingStamp> {
    return this.getJSON<BuildingStamp>(`/api/world/building/${encodeURIComponent(id)}/stamp`);
  }

  /** The building's lights now (light_state.building_lights) — what a
   *  building seen from afar re-reads as the clock moves. */
  buildingLights(id: string): Promise<BuildingLights> {
    return this.getJSON(`/api/world/building/${encodeURIComponent(id)}/lights`);
  }

  positions(locationId: string): Promise<unknown> {
    return this.getJSON(`/api/world/positions/${encodeURIComponent(locationId)}`);
  }

  terrainMeta(): Promise<TerrainMeta> {
    return this.getJSON('/api/world/terrain/meta');
  }

  async terrainHeightmap(name: 'heightmap' | 'local_heightmap' = 'heightmap'): Promise<ArrayBuffer> {
    const res = await fetch(`${this.base}/api/world/terrain/${name}`);
    if (!res.ok) throw new Error(`GET terrain/${name} → HTTP ${res.status}`);
    return res.arrayBuffer();
  }

  /** Direct URL for image assets — hand these to Babylon Texture. */
  terrainTextureUrl(name: 'colormap' | 'local_colormap' | 'water_diffuse'): string {
    return `${this.base}/api/world/terrain/${name}`;
  }

  /** The chronicler's opening-slide sketch of one soul (kin or council). Lazily
   *  (re)generated by the LLM and cached server-side; empty string if none. */
  introSpotlight(cid: string, aspect: 'kin' | 'council'): Promise<{ body: string }> {
    return this.getJSON(
      `/api/player/intro/spotlight/${encodeURIComponent(cid)}?aspect=${aspect}`,
      120_000,
    );
  }

  /** A soul's painted face ('prev' = the likeness a reroll replaced, while the
   *  keep-or-revert chooser is up). 404 when they have none. */
  portraitUrl(cid: string, kind: 'avatar' | 'full' | 'prev' = 'avatar'): string {
    const q = kind === 'avatar' ? '' : `?kind=${kind}`;
    return `${this.base}/api/character/${encodeURIComponent(cid)}/portrait${q}`;
  }

  /** The painters' progress. Answers even through world maintenance — a drain SETS it. */
  portraitsStatus(): Promise<PortraitsStatus> {
    return this.getJSON('/api/portraits/status', 10_000);
  }

  /** Paint everyone queued, now, instead of waiting for the lord to sleep. */
  paintPortraitsNow(): Promise<PortraitsStatus & { started: boolean }> {
    return this.postJSON('/api/portraits/paint-now', {}, 15_000);
  }

  /** Set a soul's face aside and paint a fresh one (a new seed). Triggers a drain:
   *  the whole queue, or only this soul when `onlyOne` (bugs-1121b D). */
  rerollPortrait(cid: string, onlyOne = false): Promise<PortraitsStatus & { started: boolean; reason?: string }> {
    return this.postJSON('/api/portraits/reroll', { cid, only_one: onlyOne }, 15_000);
  }

  /** Settle a reroll: keep the fresh likeness, or restore the archived old one. */
  keepPortrait(cid: string, keep: 'new' | 'old'): Promise<{ ok: boolean; kept: string }> {
    return this.postJSON('/api/portraits/keep', { cid, keep }, 10_000);
  }

  /** Two switches — the world was forged with faces, and this machine wants them. */
  getPortraitsSetting(): Promise<PortraitsSetting> {
    return this.getJSON('/api/portraits/setting', 10_000);
  }

  setPortraitsSetting(on: boolean): Promise<PortraitsSetting> {
    return this.postJSON('/api/portraits/setting', { on }, 10_000);
  }

  // ---- live scene / dialogue (M2) ------------------------------------

  private async postJSON<T>(path: string, body: unknown, timeoutMs = 300_000): Promise<T> {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), timeoutMs);
    try {
      const res = await this.postRaw(path, body, ctl.signal);
      if (!res.ok) {
        // Structured refusals (e.g. a barred door, HTTP 423) carry their
        // narration in the FastAPI detail — surface it to the caller.
        let detail: unknown = null;
        try {
          detail = ((await res.json()) as { detail?: unknown })?.detail ?? null;
        } catch {
          /* not JSON */
        }
        const err = new Error(`POST ${path} → HTTP ${res.status}`) as Error & {
          status?: number;
          detail?: unknown;
        };
        err.status = res.status;
        err.detail = detail;
        throw err;
      }
      return (await res.json()) as T;
    } finally {
      clearTimeout(timer);
    }
  }

  private postRaw(path: string, body: unknown, signal: AbortSignal): Promise<Response> {
    return fetch(`${this.base}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal,
    });
  }

  /** Move the player to a room, a STRUCTURE (the server resolves its
   *  entrance hall — clicking a door IS a move now), or the outdoor node
   *  you step out into. Advances game time one minute per threshold;
   *  idempotent (`noop`) when you already stand there, so re-syncs are
   *  always safe. `parley_kept` — the conversation walked with you.
   *  423 = a barred door (detail carries narration/can_knock/room_id);
   *  409 = too far to walk (that distance is a journey). */
  /**
   * Step into their talk: both souls come into your own parley. The Join
   * button on an overheard conversation's speech bubble calls this (the
   * server's `/api/scene/listen`, "let them talk on", is retired - a talk the
   * lord can hear no longer waits on his clock - and has no client call).
   */
  sceneJoin(npcId?: string): Promise<{
    joined: boolean;
    members: { cid: string; name: string }[];
    carried_lines: number;
    /** Their words so far, masked for the lord's own knowledge.
     *  `heard` is false for a line spoken before he walked in — the box shows
     *  only what he stood there for unless the dossier debug toggle is on. */
    lines: { name: string; text: string; heard?: boolean }[];
    roster: { cid: string; name: string }[];
    current_date: string;
    current_time: string;
  }> {
    return this.pinForTalk().then(() => this.postJSON('/api/scene/join', { npc_id: npcId ?? null }));
  }

  /**
   * Where would a walk to this room actually GET to, and what would stop it?
   * Pure — moves nobody, spends nothing. Asked before the walk is animated so
   * the client can stop at the barred door instead of striding through it and
   * snapping back.
   */
  roomPathCheck(roomId: string, opts?: { trespass?: boolean }): Promise<{
    reachable: boolean;
    path: string[];
    stop_at: string;
    blocked: BlockedDoor | null;
  }> {
    // `trespass`: ask about the walk the player chose to go in anyway — a
    // privacy refusal no longer stops it (doors epic WP3).
    const q = opts?.trespass ? '?trespass=true' : '';
    return this.getJSON(`/api/room/path_check/${roomId}${q}`);
  }

  /** `trespass` (doors epic WP3): the player picked "Go in anyway" / "Slip
   *  in" — a PRIVACY refusal is walked through and the response's `trespass`
   *  says who (if anyone) saw it; a bar or a lock still answers 423. */
  travel(
    roomId: string,
    opts?: { following_lead?: boolean; trespass?: boolean; sally_confirm?: boolean; include_room?: boolean },
  ): Promise<{
    status: string;
    room_id: string;
    current_date: string;
    current_time: string;
    parley_kept?: boolean;
    noop?: boolean;
    minutes?: number;
    events?: string[];
    interject_ready?: boolean;
    entry_event_pending?: boolean;
    /** The walk stopped at a barred door on the way; you stand short of it. */
    blocked?: BlockedDoor | null;
    /** A privacy door walked through on the player's choice, and who saw. */
    trespass?: TrespassResult | null;
    needs?: NeedsPayload | null;
    /** (PLAN_SALLY) status 'caught': seen at the postern - nothing moved but the watch's answer. */
    caught?: { line: string; captive: boolean };
    /** Opt-in 1-RTT room roster when `include_room: true` landed cleanly in a Room. */
    room?: RoomPayload | null;
  }> {
    const payload: {
      room_id: string;
      following_lead?: boolean;
      trespass?: boolean;
      sally_confirm?: boolean;
      include_room?: boolean;
    } = {
      room_id: roomId,
    };
    if (opts?.following_lead) {
      payload.following_lead = true;
    }
    if (opts?.sally_confirm) {
      payload.sally_confirm = true; // the lord's yes to the sally port's odds (the server rolls only with it)
    }
    if (opts?.trespass) {
      payload.trespass = true;
    }
    if (opts?.include_room) {
      payload.include_room = true;
    }
    return this.postJSON<{
      status: string;
      room_id: string;
      current_date: string;
      current_time: string;
      parley_kept?: boolean;
      noop?: boolean;
      minutes?: number;
      events?: string[];
      interject_ready?: boolean;
      entry_event_pending?: boolean;
      blocked?: BlockedDoor | null;
      trespass?: TrespassResult | null;
      needs?: NeedsPayload | null;
      caught?: { line: string; captive: boolean };
      coat_changed?: boolean;
      room?: RoomPayload | null;
    }>('/api/room/travel', payload).then((r) => {
      // Walking interjections: the server says a beat could fire NOW —
      // one dispatch here covers every tier's walk call-site.
      if (r?.interject_ready) {
        window.dispatchEvent(new Event('sovereign:interject-ready'));
      }
      if (r?.coat_changed) {
        window.dispatchEvent(new Event('sovereign:coat-changed'));
      }
      // AND THE WALK COSTS THE BODY. Every tier walks through this one
      // method but each handles the reply its own way, so the bars rode home
      // and were dropped on the floor. Same trick as the line above: one
      // dispatch here, one listener in UIOverlay, no callback threaded
      // through six call-sites. Also carry top-level `thirst` for the
      // vampire listeners (SettlementTier, DialoguePanel).
      if (r?.needs !== undefined) {
        const rawThirst = r.needs?.levels?.thirst ?? r.needs?.vitals?.thirst?.level;
        const thirst = typeof rawThirst === 'number' && Number.isFinite(rawThirst) ? rawThirst : null;
        window.dispatchEvent(new CustomEvent('sovereign:needs', { detail: { ...r, thirst } }));
      }
      return r;
    });
  }

  /** Authoritative "am I at/inside this place?" — the ONE presence
   *  derivation (containment-ancestry walk server-side). `pose_valid`:
   *  the saved fine-position belongs to the asked-about scene. */
  presence(nodeId: string): Promise<{
    node: string;
    present: boolean;
    player_node: string | null;
    player_node_type: string | null;
    chain: string[];
    pose: { kind: string; ref: string; x: number; z: number; station?: string | null } | null;
    pose_valid: boolean;
  }> {
    return this.getJSON(`/api/player/presence?node=${encodeURIComponent(nodeId)}`, 15_000);
  }

  /**
   * The live scene: who is present in the player's room (stats already
   * fog-of-war masked server-side), plus game date/time and parley state.
   * May materialize placeholder residents via the LLM on first visit.
   */
  room(): Promise<RoomPayload> {
    return this.getJSON('/api/room', 300_000);
  }

  /** Read-only peek at the room a character stands in — for the intro spotlight.
   *  The player is virtually placed there (no travel, no time passes). */
  characterRoom(cid: string): Promise<{ structure_id: string; room_id: string; roster: RoomPayload }> {
    // (E5d review S2) a 503 = the spotlit keep's estate still being planned (or a save woke the wait): asked again
    return this.estateRetry(() => this.getJSON(`/api/character/${encodeURIComponent(cid)}/room`, 120_000));
  }

  /**
   * One conversation turn: present NPCs bid to speak; the winner replies.
   * Pass `toNpc` with every message — from solo mode it starts the
   * conversation on the spot (just speak; no acceptance gate), and it is
   * ignored while a parley is already live.
   */
  chat(message: string, whisper = false, toNpc?: string): Promise<ChatTurnPayload> {
    // The whisper toggle is two-way synced with the exchange's state, so send it
    // verbatim: it mirrors the NPC's whisper (no clobber) yet lets the player
    // deliberately lower or raise the voice for the room.
    return this.pinForTalk()
      .then(() => this.postJSON<ChatTurnPayload>('/api/chat', { message, whisper_toggle: whisper, to_npc: toNpc ?? null }))
      .then((r) => {
        // The talk's own minutes can kill the lord (Epic A): the reply then
        // carries the end or the succession instead of a turn - raise it now.
        const x = r as unknown as { game_over?: GameOverPayload; succession?: SuccessionPayload };
        if (x.game_over) window.dispatchEvent(new CustomEvent('sovereign:gameover', { detail: x.game_over }));
        else if (x.succession) window.dispatchEvent(new CustomEvent('sovereign:succession', { detail: x.succession }));
        return r;
      });
  }

  /** The authoritative parley close. EVERY way of leaving a conversation —
   *  Take Leave, Escape, Backspace — lands here, or the server keeps the
   *  parley alive and the next line silently resurrects it. */
  parleyLeave(): Promise<{
    success: boolean;
    closed: number;
    /** A lord who took leave of a SITTING only excused himself: the register
     *  stays live and the table sits on (`council_continues`). */
    excused?: boolean;
    council_continues?: boolean;
    table_talks?: boolean;
    left_behind?: number;
    /** bf1105 (debug): a coupling the close ended got a child. */
    debug_conceived?: { mother: string; name: string } | null;
  }> {
    return this.pinForTalk().then(() => this.postJSON('/api/parley/leave', {}));
  }

  /** FADE TO BLACK: the lord, the man of a coupling, answers the fade
   *  banner (`fade_choice`). The hour passes server-side and the passage
   *  comes back; 409 when no faded hour is waiting. */
  parleyFade(finish: 'withdraw' | 'finish'): Promise<FadeResponse> {
    return this.pinForTalk().then(() => this.postJSON('/api/parley/fade', { finish }, 90_000));
  }

  /** FADE TO BLACK ON REQUEST (user 2026-11-07): under 'play it out', skip
   *  ahead from inside an intimate or coupling hold. Answers a fade, or the
   *  banner first when the lord is the coupling's man; 409 when no such
   *  hold stands. */
  parleyFadeNow(): Promise<FadeResponse> {
    return this.pinForTalk().then(() => this.postJSON('/api/parley/fade_now', {}, 90_000));
  }

  /**
   * Call someone standing here INTO the conversation you are already in —
   * the player's half of the NPCs' own `[invite <name>]`. A conversation is
   * a thing you add to; to speak with someone apart, leave this one first.
   * 409 when no parley is live, 404 when they are not in the room.
   */
  parleyInvite(
    cid: string,
    withMembers: string[] = [],
  ): Promise<{
    joined: boolean;
    already: boolean;
    cid?: string;
    name?: string;
    narration?: string;
    roster?: RosterMember[];
    roster_events?: RosterEvent[];
  }> {
    // `withMembers` is whom the box is open on. The window exists before the
    // server does: a conversation only enters parley mode on the first line
    // spoken, so without this, calling someone over before you have said a
    // word would find no talk to add them to.
    return this.pinForTalk().then(() => this.postJSON(
      '/api/parley/invite',
      { npc_id: cid, with_members: withMembers },
      60_000,
    ));
  }

  /**
   * A walking interjection probe: may return one unprompted line from a
   * parley member as game time passes. Clockless; a quiet beat is
   * {spoke:false} and NEVER closes the parley (unlike banter's settle).
   * `ended` = the member bid the talk [farewell] and the server closed it.
   */
  parleyInterject(opts: { deliberate?: boolean; auto?: boolean; opener?: string; speaker_id?: string; defer_word?: boolean; with_members?: string[] } = {}): Promise<ParleyInterjectResult> {
    // Four modes: bare = collect a waiting door relay (a page with word);
    // `deliberate` = the player yielded the floor on purpose ("Let them
    // speak"); `auto` = the urgent cut-in who_next authorised (raw 10 +
    // interrupt) — the server re-verifies before playing it; `opener` = the
    // FIRST WORD of a talk that soul began (answered a knock, stopped him).
    return this.pinForTalk().then(() => this.postJSON<ParleyInterjectResult>(
      '/api/parley/interject',
      { deliberate: !!opts.deliberate, auto: !!opts.auto, opener: opts.opener ?? null,
        defer_word: !!opts.defer_word,
        ...(opts.speaker_id ? { speaker_id: opts.speaker_id } : {}),
        ...(opts.with_members?.length ? { with_members: opts.with_members } : {}) },
      120_000,
    )).then((b) => {
      // The same quiet line the chat stream raises (LlmNotice), for an NPC's own turn.
      if (b?.llm_error?.reason) window.dispatchEvent(new CustomEvent('sovereign:llm-error', { detail: b.llm_error }));
      return b;
    });
  }

  /** SSE streaming variant of parleyInterject (#25). */
  async parleyInterjectStream(
    opts: { deliberate?: boolean; auto?: boolean; opener?: string; speaker_id?: string; defer_word?: boolean; with_members?: string[] } = {},
    onDelta: (text: string) => void,
    onSpeaker?: (s: { id: string; name: string }) => void,
  ): Promise<ParleyInterjectResult> {
    await this.pinForTalk();
    let done: ParleyInterjectResult | null = null;
    let errored: string | null = null;
    await this.readSSE(
      '/api/parley/interject/stream',
      {
        deliberate: !!opts.deliberate,
        auto: !!opts.auto,
        opener: opts.opener ?? null,
        defer_word: !!opts.defer_word,
        ...(opts.speaker_id ? { speaker_id: opts.speaker_id } : {}),
        ...(opts.with_members?.length ? { with_members: opts.with_members } : {}),
      },
      (ev, data) => {
        if (ev === 'delta') onDelta(JSON.parse(data) as string);
        else if (ev === 'speaker') {
          try {
            onSpeaker?.(JSON.parse(data) as { id: string; name: string });
          } catch { /* ignore malformed speaker event */ }
        } else if (ev === 'done') done = JSON.parse(data) as ParleyInterjectResult;
        else if (ev === 'error')
          errored = (JSON.parse(data) as { detail?: string }).detail ?? 'stream error';
      },
    );
    if (errored) throw new Error(errored);
    if (!done) throw new Error('/api/parley/interject/stream ended without a done event');
    const llmErr = (done as { llm_error?: { seq: number; reason: string } }).llm_error;
    if (llmErr?.reason) window.dispatchEvent(new CustomEvent('sovereign:llm-error', { detail: llmErr }));
    return done;
  }

  /** A seeker's held first word is on screen: what she carried is told now
   *  (review N10; idempotent).
   *  `dropped`: the held line could NOT be shown (its hold dropped, a reload found no box
   *  for it) - a line that ended the talk is unfiled and the talk closed without it.
   *  `ended`: the held line had ended the talk, and the server closed it now (round 3). */
  parleyOpenerShown(cid: string, dropped = false): Promise<{ told: boolean; ended?: boolean }> {
    return this.postJSON<{ told: boolean; ended?: boolean }>(
      '/api/parley/opener_shown', dropped ? { cid, dropped: true } : { cid });
  }

  /** A paired physical action, asked face to face (the consent door). The
   *  server decides whether the verb needs consent at all; a consented ask
   *  runs on the target's own mind and — accepted — performs in the SAME
   *  call. The `contact` block that comes back is staged exactly like a
   *  turn's. */
  contact(cid: string, verb: string): Promise<{
    accepted: boolean;
    note?: string | null;
    narration?: string | null;
    contact?: NonNullable<ChatTurnPayload['turn']>['contact'];
  }> {
    return this.postJSON(`/api/contact/${cid}`, { verb }, 60_000);
  }

  // contactAccept died here (the pose epic): the player IS the reply — an
  // NPC's reach arms [take …]/[step back] tokens and the next Send settles
  // it through the one resolution path.

  /** Decline a walk an NPC offered ([follow me]) — ends their lead at once
   *  instead of leaving them waiting at a door for nobody. */
  leadDecline(cid: string): Promise<{ declined: boolean }> {
    return this.postJSON(`/api/lead/decline/${encodeURIComponent(cid)}`, {}, 30_000);
  }

  /** Ask an NPC who offered a walk ([follow me] / [go to X]) to STAY where they are instead.
   *  Cancels their lead offer and deferred departure without them walking away. */
  leadStay(cid: string): Promise<{ stay: boolean }> {
    return this.postJSON(`/api/lead/stay/${encodeURIComponent(cid)}`, {}, 30_000);
  }

  /** Take a soul up on an offer to SHOW YOU THE WAY, without a generated turn.
   *  Naming no room means the council hall. The reply carries the same
   *  {lead_request, goto} shape a parley turn does, so the caller can hand it
   *  straight to followMode — and it is only ever populated when the server
   *  actually armed the lane. */
  leadRequest(
    cid: string,
    room?: { room_id?: string; room_name?: string },
  ): Promise<{
    accepted: boolean;
    already?: boolean;
    note?: string | null;
    lead_request?: { cid: string; name: string; answers_request?: boolean } | null;
    goto?: { room_id: string; room_name: string } | null;
  }> {
    return this.postJSON(`/api/lead/request/${encodeURIComponent(cid)}`, room ?? {}, 30_000);
  }

  /** Seat the council: whoever is standing in the hall. Never moves anybody —
   *  the table is summoned off the calendar and walks. `convened:false` with
   *  `gathering:true` means they are still on their way. */
  councilConvene(force = false): Promise<CouncilConvenePayload> {
    return this.postJSON('/api/council/convene', { force }, 60_000);
  }

  /** Open the lord's moot (the judge only): seat the cast, read out the
   *  lesser matters, call the first heard case. Never moves anybody - the
   *  cast was summoned and walks. `convened:false` + `gathering` = not yet. */
  mootConvene(force = false): Promise<MootConvenePayload> {
    return this.postJSON('/api/moot/convene', { force }, 60_000);
  }

  /** How the hearing stands (`live:false` when no moot sits). */
  mootState(): Promise<MootState> {
    return this.getJSON('/api/moot/state');
  }

  /** THE COURT PROCEEDS: the next soul in the called case's queue speaks one
   *  turn (the model's own words - or narration only when the model is down). */
  // ---- the swearing of fealty (Epic A, A9) ----------------------------
  swearingState(): Promise<SwearingState> {
    return this.getJSON('/api/swearing/state', 30_000);
  }

  swearingConvene(): Promise<SwearingBeat> {
    return this.postJSON('/api/swearing/convene', {}, 60_000);
  }

  /** The next swearer stands before the lord and speaks his oath. */
  swearingProceed(): Promise<SwearingBeat> {
    return this.postJSON('/api/swearing/proceed', {}, 180_000);
  }

  /** The lord's answer to the oath just given: raise | seize | release. */
  swearingAnswer(choice: 'raise' | 'seize' | 'release'): Promise<SwearingBeat> {
    return this.postJSON('/api/swearing/answer', { choice }, 60_000);
  }

  swearingClose(): Promise<SwearingBeat> {
    return this.postJSON('/api/swearing/close', {}, 120_000);
  }

  // ---- Wave 2 rites: staged weddings, graves/crypts, coronation feast & homage ----
  weddingState(evId?: string): Promise<WeddingBeat> { return this.getJSON(evId ? `/api/wedding/state?ev_id=${encodeURIComponent(evId)}` : '/api/wedding/state', 30_000); }
  weddingConvene(evId?: string, force = false): Promise<WeddingBeat> { return this.postJSON('/api/wedding/convene', { ev_id: evId ?? null, force }, 60_000); }
  weddingProceed(evId?: string): Promise<WeddingBeat> { return this.postJSON('/api/wedding/proceed', { ev_id: evId ?? null }, 120_000); }
  weddingAnswer(choice: string, evId?: string, reason?: string): Promise<WeddingBeat> { return this.postJSON('/api/wedding/answer', { ev_id: evId ?? null, choice, reason: reason ?? null }, 60_000); }
  weddingClose(evId?: string): Promise<WeddingBeat> { return this.postJSON('/api/wedding/close', { ev_id: evId ?? null }, 60_000); }
  graves(nodeId?: string): Promise<{ ok: boolean; node_id?: string; graves: GraveEntry[] }> { return this.getJSON(nodeId ? `/api/graves?node_id=${encodeURIComponent(nodeId)}` : '/api/graves', 30_000); }
  prayAtGrave(cid: string): Promise<GravePrayRes> { return this.postJSON('/api/graves/pray', { cid }, 30_000); }
  petitionAnnulment(spouseCid: string): Promise<AnnulmentPetitionRes> { return this.postJSON('/api/annulment/petition', { spouse_cid: spouseCid }, 30_000); }
  coronationFeast(tier: string): Promise<CoronationFeastRes> { return this.postJSON('/api/swearing/coronation_feast', { tier }, 60_000); }
  swearHomage(method: 'court_ride' | 'envoy' | 'letter', liegeCid?: string): Promise<HomageSwearRes> { return this.postJSON('/api/homage/swear', { method, liege_cid: liegeCid ?? null }, 60_000); }
  summonHomageEnvoy(): Promise<HomageEnvoyRes> { return this.postJSON('/api/homage/envoy', {}, 60_000); }

  mootProceed(): Promise<MootBeat> {
    return this.postJSON('/api/moot/proceed', {}, 180_000);
  }

  /** The judge's chip: a doom on the called case (`doom_bot`, `acquit`,
   *  `send_to_shire`, ...) or `hear_next`. The accused answers; the next heard
   *  case is called. */
  mootDoom(verb: string): Promise<MootBeat> {
    return this.postJSON('/api/moot/doom', { verb }, 180_000);
  }

  /** Open THE SHIRE (Crimes & Punishment C7) from the county town's Town Hall
   *  on a quarter day: the sheriff in the chair, the county's nobles the
   *  doomsmen. The same hearing as the moot's afterwards (`mootProceed`,
   *  `mootState`); `convened:false` + `gathering` = the sheriff is not yet in
   *  the hall. */
  shireConvene(force = false): Promise<MootConvenePayload> {
    return this.postJSON('/api/shire/convene', { force }, 60_000);
  }

  /** The doomsmen vote and the sheriff pronounces. `vote_clear` /
   *  `vote_<doom>` is a doomsman's own voice (the server's chips name the
   *  menu); `vote_none` asks only to hear the house. The docket spent, the
   *  sheriff rises the court (`risen`). */
  shireDoom(verb: string): Promise<MootBeat> {
    return this.postJSON('/api/shire/doom', { verb }, 180_000);
  }

  /** HOLD COURT IN TOWN (Living Towns 7c): the lord stands in the Hall of a
   *  town of his own county and opens his moot there, the reeve in the chair.
   *  The hearing afterwards is the moot's own (`mootProceed`, `mootDoom`,
   *  `mootState`, `mootAdjourn`). `convened:false` + `opened` = no matter of
   *  the town waits on a doom, so the Hall is simply opened to its folk;
   *  `convened:false` + `gathering` = the reeve is not yet in the Hall. */
  townCourtConvene(force = false): Promise<MootConvenePayload> {
    return this.postJSON('/api/town_court/convene', { force }, 60_000);
  }

  /** CASES C5i: the ONLOOKER at his Justice's moot leaves the hall; what is
   *  left is doomed by the same die as an unseen sitting, the hall opens. */
  mootLeave(): Promise<{ adjourned: boolean; doomed?: { case_id: string; kind: string; phrase: string }[] } & MootRising> {
    return this.postJSON('/api/moot/leave', {}, 60_000);
  }

  /** CASES C5i: the hearing's talk since it convened, as the lord heard it
   *  (the hearing window's transcript, read each time it is lifted). */
  mootTranscript(): Promise<{ ok: boolean; sitting_id?: string; lines: CouncilTranscriptLine[] }> {
    return this.getJSON('/api/moot/transcript');
  }

  /** PAST CASES (batch-1129b): what the court of the moot sitting `evId` has
   *  settled, newest first, as the lord knows it (deed_id only when he holds
   *  a deed he may open on it). */
  mootPast(evId: string): Promise<{ ok: boolean; county_id: string; cases: MootPastCase[] }> {
    return this.getJSON(`/api/moot/past?ev_id=${encodeURIComponent(evId)}`);
  }

  /** The judge adjourns: the Chancellor dooms what is left, the hall opens. */
  mootAdjourn(): Promise<{
    adjourned: boolean;
    doomed?: { case_id: string; kind: string; phrase: string }[];
    released?: number;
  } & MootRising> {
    return this.postJSON('/api/moot/adjourn', {}, 60_000);
  }

  /** The chair's word, or the ruler's — either closes the sitting. */
  councilAdjourn(): Promise<{
    adjourned: boolean;
    counsel?: string;
    motion?: string;
    verdict?: string;
    tally?: { for: number; against: number; abstain: number };
    introduced?: number;
  }> {
    return this.postJSON('/api/council/adjourn', {}, 60_000);
  }

  /**
   * SLEEP. Closes the scene, writes every un-written memory, runs every daily
   * engine across the hours crossed, and sets the lord down at the hour he
   * named — `wakeMinute` in minutes past midnight, or the next 08:00 when
   * omitted. An hour still ahead of the clock wakes him TODAY; anything at or
   * behind it is tomorrow. The reply carries the clock he wakes to.
   */
  endScene(
    wakeMinute?: number,
    forced = false,
    opts?: { goToBed?: boolean },
  ): Promise<{
    success: boolean;
    message?: string;
    current_date?: string;
    current_time?: string;
    woke_at?: number;
    events?: string[];
    needs?: NeedsPayload | null;
    /** Epic C (C2): a plot's armed night ambush woke him — the sleep stopped
     *  at the minute they came, `events[0]` is the fixed wake line, and
     *  `fight` is the fight he wakes into (meta.plot_id / meta.target_id,
     *  surprise 'a'). A bolted door instead leaves this false and a fixed
     *  line among the night's events. */
    woken_by_ambush?: boolean;
    fight?: FightState | null;
    /** Returned when `go_to_bed: true` moved the player to their bedchamber first. */
    room_id?: string | null;
    bed_nav?: HudNav | null;
  }> {
    // 409 (detail.reason 'take_a_room', detail.message) when the lord lies in a
    // guest chamber or the loft of an inn he has not rented. `forced` is a
    // collapse — the body's own sleep, which the bed refusal never stops.
    return this.postJSON(
      '/api/end-scene',
      {
        ...(wakeMinute === undefined ? {} : { wake_minute: Math.round(wakeMinute) }),
        ...(forced ? { forced: true } : {}),
        ...(opts?.goToBed ? { go_to_bed: true } : {}),
      },
      180_000,
    );
  }

  /** Whether the lord can retire to a bed until morning right now, and which room. */
  sleepBedStatus(): Promise<SleepBedStatus> {
    return this.getJSON('/api/player/sleep-bed');
  }

  /** Put a question to the table — or clear it with an empty string. */
  councilMotion(
    text: string,
  ): Promise<{ motion: string; edited?: boolean; needs?: NeedsPayload | null }> {
    return this.postJSON('/api/council/motion', { text }, 30_000);
  }

  /** The lord's line, filed for the table and answered by NO ONE — the words
   *  a council chip rides with. `line` is what the chamber heard (the body
   *  editor may have rewritten it; `edited_from` is then the typed line). */
  councilSay(text: string): Promise<{ line: string; edited_from: string | null }> {
    return this.postJSON('/api/council/say', { text }, 30_000);
  }

  /** How the sitting stands: the question on the floor, who has answered it
   *  and which way, and what has already been settled. Read-only; asked after
   *  each turn while a council is live. `live:false` means none sits. */
  councilState(): Promise<CouncilStatePayload> {
    return this.getJSON('/api/council/state');
  }

  /** WP-MINUTES: the minutes of the last sitting of the lord's council that
   *  has risen (never the live one), for the council chamber (read each time
   *  it is lifted). `minutes` is null when none has been minuted. */
  councilMinutes(): Promise<{ ok: boolean; minutes: CouncilMinutes | null }> {
    return this.getJSON('/api/council/minutes');
  }

  /** CALL THE DIVISION — each councillor polled separately, with their whole
   *  sheet, and STREAMED: `onVote` fires as each hand goes up.
   *
   *  One call per voter is a real pause (ten sequential model calls), which is
   *  exactly why it streams. A spinner would waste the most dramatic moment a
   *  council has; watching the table declare itself one soul at a time does not.
   */
  async councilDivision(
    onVote: (v: {
      cid: string;
      name: string;
      vote: string | null;
      why: string;
      silent: boolean;
    }) => void,
    onOpened?: (o: { motion: string; chair: string; voters: number }) => void,
  ): Promise<CouncilDivisionPayload> {
    const res = await fetch(`${this.base}/api/council/division`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    });
    if (!res.ok || !res.body) {
      throw new Error(`POST /api/council/division → HTTP ${res.status}`);
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    let done: CouncilDivisionPayload | null = null;
    let errored: string | null = null;
    for (;;) {
      const { value, done: rdDone } = await reader.read();
      if (rdDone) break;
      buf += dec.decode(value, { stream: true });
      let idx: number;
      while ((idx = buf.indexOf('\n\n')) >= 0) {
        const chunk = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        let ev = 'message';
        let data = '';
        for (const line of chunk.split('\n')) {
          if (line.startsWith('event:')) ev = line.slice(6).trim();
          else if (line.startsWith('data:')) data += line.slice(5).trim();
        }
        if (!data) continue;
        try {
          if (ev === 'opened') onOpened?.(JSON.parse(data));
          else if (ev === 'vote') onVote(JSON.parse(data));
          else if (ev === 'done') done = JSON.parse(data) as CouncilDivisionPayload;
          else if (ev === 'error') {
            errored = (JSON.parse(data) as { detail?: string }).detail ?? 'division failed';
          }
        } catch {
          /* one malformed event must never abandon a division mid-count */
        }
      }
    }
    if (errored) throw new Error(errored);
    if (!done) throw new Error('/api/council/division ended without a count');
    return done;
  }

  /** The lord's word over the table's: carry it or kill it regardless.
   *  `overrule` rules on the LAST COUNTED motion (the one a division has just
   *  taken off the floor) instead of the one standing; the body is then
   *  `{ carry, overrule: true }`, and the plain call still sends `{ carry }`.
   *  Optional `spec` / `matter_id` lets Step 2 decree a concrete matter choice
   *  directly without a vote, returning the Chancellor's AI-voiced prompt. */
  councilDecree(
    carry: boolean,
    overrule = false,
    opts?: { spec?: Record<string, unknown>; matter_id?: string },
  ): Promise<{
    motion: string;
    standing: string;
    overruled: boolean;
    verdict: string;
    tally: { for: number; against: number; abstain: number };
    effect_line?: string;
    applied?: CouncilAppliedResult | string | null;
    speech?: string;
    speaker_id?: string | null;
    speaker_name?: string | null;
    current_date?: string;
    current_time?: string;
    council?: CouncilStatePayload;
  }> {
    const body: Record<string, unknown> = overrule ? { carry, overrule: true } : { carry };
    if (opts?.spec) body.spec = opts.spec;
    if (opts?.matter_id) body.matter_id = opts.matter_id;
    return this.postJSON('/api/council/decree', body, 60_000);
  }

  /** THE LORD'S CASTING VOTE on an even table (user 12-02): the division
   *  counted tied and he decides it, minuted as his casting vote with the
   *  tally kept - no overrule. Same settled shape as `councilDecree`. */
  councilCastingVote(carry: boolean): Promise<Awaited<ReturnType<BackendAPI['councilDecree']>> & {
    casting_vote?: boolean;
  }> {
    return this.postJSON('/api/council/casting_vote', { carry }, 60_000);
  }

  /** Step 3 -> Step 2: take the standing motion off the floor without
   *  destroying the active Matter so the table can continue discussing. */
  councilWithdrawMotion(): Promise<{
    ok: boolean;
    council: CouncilStatePayload;
  }> {
    return this.postJSON('/api/council/withdraw_motion', {}, 30_000);
  }

  /** Step 4 -> Step 5: accept or overrule the counted division, executing the
   *  binding order (if any) and returning the Chancellor's AI-voiced prompt. */
  councilRatify(accept: boolean): Promise<{
    ok: boolean;
    carried: boolean;
    overruled: boolean;
    verdict?: string;
    effect_line?: string;
    applied?: CouncilAppliedResult | string | null;
    speech?: string;
    speaker_id?: string | null;
    speaker_name?: string | null;
    current_date?: string;
    current_time?: string;
    council: CouncilStatePayload;
  }> {
    return this.postJSON('/api/council/ratify', { accept }, 60_000);
  }

  /** Step 5 -> Step 1: bring the named (or front waiting) agenda Matter to the
   *  floor, returning the Chancellor's AI-voiced opening turn. */
  councilNextMatter(matterId?: string): Promise<{
    ok: boolean;
    speech?: string;
    speaker_id?: string | null;
    speaker_name?: string | null;
    current_date?: string;
    current_time?: string;
    council: CouncilStatePayload;
  }> {
    return this.postJSON(
      '/api/council/next_matter',
      matterId ? { matter_id: matterId } : {},
      60_000,
    );
  }

  /** SET THE MATTER ASIDE (bug 20261120-221621): the matter on the floor goes
   *  back to the agenda for the next sitting and the chair moves on. The reply
   *  is next_matter's, plus what was deferred. */
  councilDefer(matterId?: string): Promise<{
    ok: boolean;
    speech?: string;
    speaker_id?: string | null;
    speaker_name?: string | null;
    current_date?: string;
    current_time?: string;
    council: CouncilStatePayload;
    deferred?: { matter_id: string; line: string; until_day: number | null };
  }> {
    return this.postJSON(
      '/api/council/defer',
      matterId ? { matter_id: matterId } : {},
      60_000,
    );
  }

  /** SOUND OUT THE TABLE: the lord asks the room a question and each
   *  councillor answers in their own voice - no vote, no tally, nothing
   *  enacted (user 11-21: "a question and the answers come in, rather than it
   *  being a vote"). Streamed like the division: `onAnswer` fires per soul. */
  async councilSound(
    question: string,
    onAnswer: (a: { cid: string; name: string; line: string; silent: boolean }) => void,
    onOpened?: (o: { question: string; voters: number }) => void,
  ): Promise<{ question: string; answers: Array<{ cid: string; name: string; line: string; silent: boolean }>;
    current_date?: string; current_time?: string }> {
    const res = await fetch(`${this.base}/api/council/sound`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question }),
    });
    if (!res.ok || !res.body) {
      let detail = `HTTP ${res.status}`;
      try { detail = ((await res.json()) as { detail?: string }).detail ?? detail; } catch { /* keep status */ }
      throw new Error(detail);
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    let done: { question: string; answers: Array<{ cid: string; name: string; line: string; silent: boolean }>;
      current_date?: string; current_time?: string } | null = null;
    let errored: string | null = null;
    for (;;) {
      const { value, done: rdDone } = await reader.read();
      if (rdDone) break;
      buf += dec.decode(value, { stream: true });
      let idx: number;
      while ((idx = buf.indexOf('\n\n')) >= 0) {
        const chunk = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        let ev = 'message';
        let data = '';
        for (const line of chunk.split('\n')) {
          if (line.startsWith('event:')) ev = line.slice(6).trim();
          else if (line.startsWith('data:')) data += line.slice(5).trim();
        }
        if (!data) continue;
        try {
          if (ev === 'opened') onOpened?.(JSON.parse(data));
          else if (ev === 'answer') onAnswer(JSON.parse(data));
          else if (ev === 'done') done = JSON.parse(data);
          else if (ev === 'error') {
            errored = (JSON.parse(data) as { detail?: string }).detail ?? 'the table did not answer';
          }
        } catch {
          /* one malformed event must never abandon the sounding */
        }
      }
    }
    if (errored) throw new Error(errored);
    if (!done) throw new Error('/api/council/sound ended without its answers');
    return done;
  }

  /** WHO SPEAKS NEXT, asked while the player is still reading the last line.
   *
   *  The server runs the bidding round now and HOLDS it, so yielding spends no
   *  second call. Multi-person only — `asked:false` means there was nothing to
   *  ask (one-on-one, no parley, no model). */
  parleyWhoNext(): Promise<{
    asked: boolean;
    settled?: boolean;
    winner_id?: string | null;
    winner_name?: string | null;
    /** The winner's RAW bid (pre-ladder, pre-recognition) — see `urgent`. */
    winner_bid?: number;
    winner_interrupt?: boolean;
    /** Server's verdict: raw bid 10 + interrupt — this soul will not wait. */
    urgent?: boolean;
    /** Server's verdict: this soul has a carried order from the lord waiting. */
    carried_order?: boolean;
    bids?: Record<string, BidCard>;
    /** A live council's "Would speak" rows from THIS round (the chamber's
     *  `floor`); null when no council sits, absent from an older server. */
    council_floor?: { cid: string; strength: number }[] | null;
    why?: string;
  }> {
    return this.pinForTalk().then(() => this.postJSON('/api/parley/who_next', {}, 45_000));
  }

  /** The deeds the lord may press against the souls he is talking with,
   *  face to face (the Accuse chip's sub-chips). The server decides WHEN a
   *  deed is pressable; an empty list means no Accuse chip. */
  parleyAccusable(): Promise<{ deeds: AccusableDeed[] }> {
    return this.getJSON('/api/parley/accusable', 10_000);
  }

  /** The deeds the lord may TELL the souls he is talking with (2026-10-19):
   *  ones he knows that some listener does not. */
  parleyTellable(): Promise<{ deeds: TellableDeed[] }> {
    return this.getJSON('/api/parley/tellable', 10_000);
  }

  /** The deeds the lord may PUT TO a soul of this talk (C3), even 1-on-1,
   *  where tellable is empty (the one listener knows his own deed). One row
   *  per (deed, doer). */
  parleyConfrontable(): Promise<{ deeds: ConfrontableDeed[] }> {
    return this.getJSON('/api/parley/confrontable', 10_000);
  }

  /** crime-flow F1: the talk page's "Deeds you know" - every deed he knows as the Deeds book
   *  draws it, newest heard (cap 300), each with its KNOWN cast and what he may do about it with
   *  these listeners (the live talk's, unless `members` names them). */
  parleyDeeds(members?: string[]): Promise<TalkDeedsView> {
    const q = members?.length ? `?members=${encodeURIComponent(members.join(','))}` : '';
    return this.getJSON(`/api/parley/deeds${q}`, 20_000);
  }

  /** C7: the secrets he holds on souls of this talk, with what each may be
   *  priced at, and the demands put to him by those present. Reading it is
   *  also when a walk-up demand reaches him face to face. */
  parleyLeverage(): Promise<ParleyLeverage> {
    return this.getJSON('/api/parley/leverage', 10_000);
  }

  /** Press a known deed at court, the doer being elsewhere (the Deeds
   *  sheet's "Lay before the court", C3). 409 + detail when it cannot be.
   *  OrderByLetter: its officer is elsewhere - nothing done yet (ui/orderByLetter.ts). */
  justiceAccuse(deedId: string, doerId: string): Promise<{
    ok: true; case_id: string; court: string; court_phrase: string; matter: string; doer_id: string;
  } | OrderByLetter> {
    return this.postJSON('/api/justice/accuse', { deed_id: deedId, doer_id: doerId }, 60_000);
  }

  /** Have a soul who stands in the lord's own hall seized into the cells
   *  (the Deeds sheet's "Send to the cells", C3). 409 + detail otherwise. */
  dungeonArrest(cid: string, deedId: string): Promise<{
    ok: boolean;
    arrest: { ok: boolean; cid: string; name: string; cause: string; lawful: boolean; deed_id: string; room: string };
  }> {
    return this.postJSON('/api/dungeon/arrest', { cid, deed_id: deedId }, 60_000);
  }

  /** crime-flow G: the lord's orders on one soul, read before the click (the dossier's Orders,
   *  the Action wheel's Orders…): face to face, a servant, can they be seized, the justice. */
  personOrders(cid: string): Promise<PersonOrdersView> {
    return this.getJSON(`/api/justice/orders?cid=${encodeURIComponent(cid)}`, 15_000);
  }

  /** crime-flow G: name them his justice, or (`dismiss`) take the chair back; 409 + detail otherwise. */
  appointJustice(cid: string, dismiss = false): Promise<{ ok: boolean; dismissed: boolean; name: string } | OrderByLetter | OrderByPage> {
    return this.postJSON('/api/justice/appoint', { cid, dismiss }, 20_000);
  }

  /** The deeds he may make known in a letter (the composer's "Make known…"). */
  /** What the lord could make known in a letter - to `toCid` when given, so nothing is offered
   *  that is about the reader themselves or that they already know (report 20261103-234112). */
  lettersTellable(toCid?: string | null): Promise<{ deeds: TellableDeed[] }> {
    const q = toCid ? `?to_cid=${encodeURIComponent(toCid)}` : '';
    return this.getJSON(`/api/letters/tellable${q}`, 15_000);
  }

  /** THE MATTERS OF THIS TALK (matters epic P5): the docket's matters whose
   *  soul is in the parley (the steward's ask, a petitioner, the kin owed a
   *  blood-price, an envoy's letter), with their verbs. A verb picked rides
   *  the next turn as a `matter` token. */
  parleyMatters(): Promise<{ matters: ParleyMatter[] }> {
    return this.getJSON('/api/parley/matters', 10_000);
  }

  /** Pre-warm a thin placeholder character sheet as soon as the lord intends
   *  to speak with them (walk-up / parley open), rather than waiting for Send. */
  parleyWarm(npcId: string): Promise<{ status: string; queued?: boolean }> {
    return this.postJSON('/api/parley/warm', { npc_id: npcId }, 5_000);
  }

  /** The lord's walk-up to a hailed soul was aborted: free her hold. */
  parleyReleaseHail(npcId: string): Promise<{ status: string }> {
    return this.postJSON('/api/parley/release_hail', { npc_id: npcId }, 5_000);
  }

  /** Ask the chair to put the question — optionally pinned to a specific
   *  `spec` / `matter_id` chosen from Step 2's concrete Matter choices. */
  councilChairMotion(opts?: {
    spec?: Record<string, unknown>;
    matter_id?: string;
  }): Promise<{
    motion: string;
    chair: { cid: string | null; name: string };
    council?: CouncilStatePayload;
  }> {
    const body: Record<string, unknown> = {};
    if (opts?.spec) body.spec = opts.spec;
    if (opts?.matter_id) body.matter_id = opts.matter_id;
    return this.postJSON('/api/council/chair_motion', body, 60_000);
  }

  /** Put an agenda item to the table (default: the front of the agenda). The
   *  item stays on the agenda until a decision SETTLES it (matters epic A1.3). */
  councilPropose(matterId?: string): Promise<{ motion: string; phase: string }> {
    return this.postJSON('/api/council/propose', matterId ? { matter_id: matterId } : {}, 30_000);
  }

  /** Arm an occupied wait: the activity is priced (drift/hour) or refused. */
  pastimeBegin(activity: string, minutes: number): Promise<{ ok: boolean; reason?: string }> {
    return this.postJSON('/api/pastime/begin', { activity, minutes }, 60_000);
  }

  /** Close the occupied wait: one vignette of the hours, and a journal line. */
  pastimeEnd(interrupted = false): Promise<{ ok: boolean; vignette: string | null; elapsed?: number; activity?: string }> {
    return this.postJSON('/api/pastime/end', { interrupted }, 120_000);
  }

  /** Full character sheet — hidden fields are masked by the server. */
  characterSheet(id: string): Promise<Record<string, unknown>> {
    return this.getJSON(`/api/character-sheet/${encodeURIComponent(id)}`, 60_000);
  }

  // ---- the living world (M3) ------------------------------------------

  /** Advance the world by one tick: schedules move, journeys progress,
   *  one notable acts through the idle AI (skipped for ride-hard strides). */
  /** `partOfLong`: this stride belongs to a wait of a day or more (the server
   *  then never stops it at a council call - bug inbox 10-21 eve). */
  tick(minutes = 60, demoJourney = false, skipIdle = false, partOfLong = false): Promise<TickPayload> {
    return this.postJSON<TickPayload>(
      '/api/tick',
      { minutes, demo_journey: demoJourney, skip_idle: skipIdle, part_of_long: partOfLong },
      120_000,
    ).then((p) => feedSky(p, true));
  }

  /** The idle engine's real-time drip: no clock advance — the server may
   *  give one league soul its turn and returns what the household did.
   *  `refresh` asks for a roster re-read (someone arrived at your door).
   *  `bodies`: the drawn bodies of the lord's room, `{cid: [station_id,
   *  family, walking]}` — the server's drift detector (db/pose_drift). */
  idlePulse(bodies?: Record<string, [string | null, string, boolean]>): Promise<{
    events?: string[];
    idle?: boolean;
    refresh?: boolean;
    throttled?: boolean;
    dispatched?: boolean;
    /** Anything happened (or is pending) — feeds the client's backoff. */
    worked?: boolean;
    /** A directed word waits on the open parley (the page at the door). */
    interject_ready?: boolean;
    /** The lord's own bars — the drip is where his hunger actually shows. */
    needs?: NeedsPayload | null;
    /** Something the muster panel shows changed (a soul came, set out, was
     *  caught in a talk, sent word) — travel_api.muster_pulse_changed. */
    muster?: boolean;
    /** THE CONDUCTOR'S RHYTHM: when to pulse again, in ms — the in-flight
     *  job's expected finish (1.5-10 s), or 20 s when nothing at all can act.
     *  Absent on the pulses that ran no fort pump; the loops then keep their
     *  own cadence. */
    next_pulse_ms?: number;
    /** Someone knocks at the lord's door and waits for an answer. */
    knock?: PulseKnock | null;
    /** The docket's summary (matters epic) — cached server-side, null on a
     *  failure or a pulse that ran no fort pump. */
    matters?: MattersSummary | null;
  }> {
    return this.postJSON<{
      events?: string[];
      idle?: boolean;
      refresh?: boolean;
      throttled?: boolean;
      dispatched?: boolean;
      worked?: boolean;
      interject_ready?: boolean;
      needs?: NeedsPayload | null;
      muster?: boolean;
      next_pulse_ms?: number;
      knock?: PulseKnock | null;
      matters?: MattersSummary | null;
    }>('/api/idle/pulse', bodies ? { bodies } : {}, 30_000).then((r) => {
      // The docket's summary rides every pulse loop; one event feeds the gloss
      // card and the HUD's count (UIOverlay), whichever loop pulsed.
      if (r && r.matters) {
        window.dispatchEvent(new CustomEvent<MattersSummary>('sovereign:matters', { detail: r.matters }));
      }
      // The page has word for a standing lord: stir the interject pump
      // (it otherwise only wakes on walked minutes).
      if (r?.interject_ready) {
        window.dispatchEvent(new Event('sovereign:interject-ready'));
      }
      // The party gathers on the pulse now, with the clock standing still,
      // so nothing else would tell the muster panel to look again. Raised
      // here, for every pulse loop (the keep's and the grounds').
      if (r?.muster) {
        window.dispatchEvent(new Event('sovereign:muster'));
      }
      return r;
    });
  }

  /** Debug monitor: the background actor loop's decision stream, newer than
   *  `since` (0 = everything held). Read-only — never advances the world. */
  idleLog(since = 0): Promise<{ entries: IdleDecision[]; seq: number; paused: boolean }> {
    return this.getJSON(`/api/idle/log?since=${since}`, 15_000);
  }

  /** Debug token meter (backend/llm_meter_api.py): llama-server's live slot
   *  counters and prompt totals, plus the server clock they were read at. */
  perfLlm(): Promise<LlmMeterSample> {
    return this.getJSON('/api/perf/llm', 4_000);
  }

  /** Debug monitor: freeze or thaw the background actor loop. */
  /** The settings switch for the editor (the lord's body speaking before he
   *  does). Process-wide on the server; pushed on the first pulse and on
   *  every toggle. */
  setEditorEnabled(enabled: boolean): Promise<{ enabled: boolean }> {
    return this.postJSON('/api/editor/toggle', { enabled }, 10_000);
  }

  /** The settings switch for automatic winter-coat dressing on indoor <->
   *  outdoor crossings in cold weather. Process-wide on the server; pushed on
   *  the first pulse and on every toggle. */
  setAutoWinterCoat(enabled: boolean): Promise<{ enabled: boolean }> {
    return this.postJSON('/api/wardrobe/auto_coat', { enabled }, 10_000);
  }

  idlePause(paused: boolean): Promise<{ paused: boolean }> {
    return this.postJSON('/api/idle/pause', { paused }, 15_000);
  }

  /** Reposition within the current space; walking costs minutes by distance.
   *  `events` carries ambient world happenings the walk shook loose.
   *  `ref` names the RENDER-SCENE these coordinates live in (settlement /
   *  fort / room id) — restoring a pose into a different scene used to
   *  drop the wisp at that scene's default gate (the find-me reset). */
  /*  Pass x/z as null to bill METRES ONLY and leave the pin untouched — what
   *  a walk still in progress should send, since mid-stride the body may be
   *  through a doorway while the pose's `ref` still names the room it left. */
  setPose(
    x: number | null,
    z: number | null,
    station?: string,
    walked = 0,
    ref?: string,
    keepPlace = false,
    stand = false,
    ownWalk = false,
  ): Promise<{
    ok: boolean; minutes: number; date: string; time: string; events?: string[];
    /** The hold his walk ended (the walk-off, db/bind_gate.moved), if any. */
    pose_broken?: ChatTurnPayload['pose_broken'];
    deeds?: TurnDeed[];
  }> {
    // `keep_place`: this post is the lord walking TO his placement (wheel
    // poses) — the server's "a walk clears a placement" rule must not count
    // the very stride that stages it. Sent only when true.
    return this.postJSON(
      '/api/pose',
      { x, z, station: station ?? null, walked, ref: ref ?? null,
        ...(keepPlace ? { keep_place: true } : {}),
        // Only a floor/approach walk that LEAVES a seat: station null is not a release.
        ...(stand ? { stand: true } : {}),
        // The lord's own floor walk (bed-council R12): his walk-off from a
        // hold is not swallowed by the staging walks' grace.
        ...(ownWalk ? { own_walk: true } : {}) },
      30_000,
    );
  }

  /** BODY AUTHORITY P3: a soul of the lord's room gets up for a beat the
   *  server began (an approach, a knock's page, a blow, a bout, a fight):
   *  booked standing on the floor before the client walks her. */
  riseNpc(cid: string): Promise<{ ok: boolean; held?: boolean }> {
    return this.postJSON('/api/pose/rise', { cid }, 15_000);
  }

  /** Perform a physical act (The Stage): sit/lie/kneel/stand now; doors,
   *  listening and mats in later milestones. Legal in AND out of parley —
   *  never 409s; refusals come back in-fiction with ok=false. For pose
   *  verbs this supersedes setPose (send x/z/walked here, not there). */
  act(req: {
    act: string;
    target_id?: string | null;
    door_to?: string | null;
    x?: number | null;
    z?: number | null;
    walked?: number;
    /** A sit/lie/kneel taken on the bare floor or ground ('floor' |
     *  'ground'), with no furnishing (action surfaces). */
    ground?: string | null;
    /** The house's board (Living Inn H): which cup or bite a `drink` /
     *  `eat` asks for inside a venue — a `venue_menu` row's key. Ignored
     *  everywhere that is no venue. */
    item?: string | null;
    /** A kneel's manner: 'pray' | 'homage' (null/absent = plain). */
    manner?: string | null;
  }): Promise<ActResult> {
    return this.postJSON('/api/act', req, 60_000);
  }

  /** Call a street NPC over so a parley can begin (materializes if unmet).
   *  `name` is masked to a descriptor until you truly know it (`named`). */
  hail(npcId: string, at?: { x: number; z: number }): Promise<{
    status: string;
    npc_id: string;
    name: string;
    named?: boolean;
    /** Physique bundle once acquainted — the reform moment's body. */
    figure?: FigureBundle | null;
  }> {
    // `at`: a walk-up (Parley) - where he saw her, the spot he walks to; the server measures the
    // call there, never on its own map that may have moved her on. None: a shout (Hail).
    const body = at ? { npc_id: npcId, at_x: at.x, at_z: at.z } : { npc_id: npcId };
    return this.pinForTalk().then(() => this.postJSON('/api/hail', body, 120_000));
  }

  /** Bid a soul stop following you (releases their server-side tail). */
  followRelease(cid: string): Promise<{ released: boolean; /** (P3.3) the pump gate was held: ask again */ busy?: boolean }> {
    return this.postJSON(`/api/follow/release/${cid}`, {}, 30_000);
  }

  /**
   * Ask a soul to walk with you. Their own mind decides (full persona
   * context, memories and all) — a DECISION turn, no parley prose. The
   * refusal note is theirs, written in their voice for the popup.
   */
  followRequest(cid: string): Promise<{ accepted: boolean; note?: string | null; already?: boolean }> {
    return this.postJSON(`/api/follow/request/${cid}`, {}, 120_000);
  }

  /** Toggle skulking. Zero minutes; holds until caught or toggled off.
   *  409 mid-parley or on the road; may softly refuse if you're watched. */
  sneak(on?: boolean): Promise<{
    ok: boolean;
    sneaking: boolean;
    narration?: string | null;
    date: string;
    time: string;
  }> {
    return this.postJSON('/api/player/sneak', { on: on ?? null }, 30_000);
  }

  /** THE WARDROBE (clothes-values phase 2): what the player wears, every
   *  garment he owns tagged by reach, the places and the derived sentence.
   *  Minted the first time it is opened. */
  getWardrobe(): Promise<WardrobeView> {
    return this.getJSON('/api/wardrobe', 30_000);
  }

  /** The baked bodies' readiness (GET /api/body/status): {cid: {key, ready} |
   *  null}; null = no body will come (the service off, an unmet soul). The
   *  wardrobe's "Dressing…" cue reads the player's own entry (2026-11-15). */
  bodyStatus(ids: string[]): Promise<{ bodies: Record<string, { key: string; ready: boolean } | null> }> {
    return this.getJSON(`/api/body/status?ids=${ids.map(encodeURIComponent).join(',')}`, 15_000);
  }

  /** The sentence and soft notes for a proposed set — nothing is worn. */
  previewWardrobe(worn: Record<string, string | null>): Promise<WardrobePreview> {
    return this.postJSON('/api/wardrobe/preview', { worn }, 30_000);
  }

  /** Put on {slot: item_id | null} (out of a parley: at once). A garment out
   *  of reach or not his is refused (409, detail.reason). */
  dressWardrobe(worn: Record<string, string | null>): Promise<WardrobeDeedResult> {
    return this.postJSON('/api/wardrobe/dress', { worn }, 30_000);
  }

  /** The {slot: item_id | null} that puts him in his plain riding set (send
   *  it to dressWardrobe, or arm it as the `dress` chip's `worn`); null when
   *  he has no plain set. */
  getPlainWish(): Promise<Record<string, string | null> | null> {
    return this.getJSON('/api/wardrobe/plain_wish', 15_000);
  }

  /** Wear the hair another way its length allows (`null`: his own way). 409 when it cannot be. */
  setWardrobeHair(style: string | null): Promise<WardrobeDeedResult> {
    return this.postJSON('/api/wardrobe/hair', { style }, 30_000);
  }

  /** Everything off; what was worn is carried and remembered. */
  undressWardrobe(): Promise<WardrobeDeedResult> {
    return this.postJSON('/api/wardrobe/undress', {}, 30_000);
  }

  /** Put back what was taken off, for the pieces still within reach. */
  redressWardrobe(): Promise<WardrobeDeedResult> {
    return this.postJSON('/api/wardrobe/redress', {}, 30_000);
  }

  /** Pull a worn hood or hooded cloak up or down. */
  toggleHood(up?: boolean): Promise<{ ok: boolean; hood_up?: boolean; garment?: string; reason?: string; narration?: string }> {
    return this.postJSON('/api/wardrobe/hood', up === undefined ? {} : { up }, 15_000);
  }

  /** Wash stains out of specified (or all stained) garments. */
  washGarments(itemIds?: string[]): Promise<{
    ok: boolean; washed?: string[]; minutes?: number; date?: string; time?: string;
    witnessed?: boolean; reason?: string; narration?: string;
  }> {
    return this.postJSON('/api/wardrobe/wash', itemIds ? { item_ids: itemIds } : {}, 15_000);
  }

  /** Destroy an owned stained garment in a hearth. */
  burnGarment(itemId: string): Promise<{
    ok: boolean; item_id?: string; name?: string; minutes?: number; date?: string; time?: string;
    reason?: string; narration?: string;
  }> {
    return this.postJSON('/api/wardrobe/burn', { item_id: itemId }, 15_000);
  }

  /** THE FAVOURITE'S BED: keep one wife or concubine beside you at night
   *  (`cid`), or null to sleep alone. The women concerned remember it. */
  setBedFavourite(cid: string | null): Promise<BedFavouriteResult> {
    return this.postJSON('/api/bed/favourite', { cid }, 30_000);
  }

  /** PACK FOR THE ROAD (phase 3): a garment from the chest here into the
   *  saddle-roll of the page beside him. 409 (detail.reason) when refused. */
  packWardrobe(itemId: string): Promise<WardrobeView> {
    return this.postJSON('/api/wardrobe/pack', { item_id: itemId }, 30_000);
  }

  /** A garment from the saddle-roll back into his chest. */
  unpackWardrobe(itemId: string): Promise<WardrobeView> {
    return this.postJSON('/api/wardrobe/unpack', { item_id: itemId }, 30_000);
  }

  /** SOMEONE ELSE'S CHEST (phase 3): the chest of the chamber he stands in
   *  when it is not his own. 409 where there is none. */
  getChest(): Promise<ChestView> {
    return this.getJSON('/api/wardrobe/chest', 30_000);
  }

  /** Take a piece from it — theft, through the witness check. */
  takeFromChest(itemId: string): Promise<ChestTakeResult> {
    return this.postJSON('/api/wardrobe/take', { item_id: itemId }, 30_000);
  }

  /** Inspect a room's physical work station (e.g. laundry basket & active workers). */
  getStation(roomId: string): Promise<StationView> {
    return this.getJSON(`/api/station/${encodeURIComponent(roomId)}`, 15_000);
  }

  /** Drop owned items into a station queue (e.g. laundry basket). */
  dropInStation(roomId: string, itemIds: string[]): Promise<{ ok: boolean; reason?: string; narration?: string }> {
    return this.postJSON(`/api/station/${encodeURIComponent(roomId)}/drop`, { item_ids: itemIds }, 15_000);
  }

  /** Reclaim own or take another's items from a station queue (runs witness check on theft). */
  takeFromStation(roomId: string, itemIds: string[]): Promise<{ ok: boolean; reason?: string; narration?: string; caught?: EntryEvent | null }> {
    return this.postJSON(`/api/station/${encodeURIComponent(roomId)}/take`, { item_ids: itemIds }, 15_000);
  }

  /** Place carried/worn items physically in the current room. */
  dropRoomItems(itemIds: string[], spot?: string): Promise<{ ok: boolean; reason?: string; narration?: string }> {
    return this.postJSON('/api/room/items/drop', { item_ids: itemIds, ...(spot ? { spot } : {}) }, 15_000);
  }

  /** Pick up or take placed items from the current room. */
  pickupRoomItems(itemIds: string[]): Promise<{ ok: boolean; reason?: string; narration?: string; caught?: EntryEvent | null }> {
    return this.postJSON('/api/room/items/pickup', { item_ids: itemIds }, 15_000);
  }

  /** Pour from a keep jug/cask/bottle, offer a drink, stock solar stash, or dispatch a drink fetch. */
  keepDrink(payload: KeepDrinkRequest): Promise<KeepDrinkResult> {
    return this.postJSON('/api/keep/drink', payload, 30_000);
  }

  getWitchStation(roomId: string): Promise<WitchStationView> { return this.getJSON(`/api/witch/station/${encodeURIComponent(roomId)}`, 15_000); }
  startWitchCraft(craftId: string, opts: { room_id?: string; bound_garment_id?: string; target_cid?: string } = {}): Promise<WitchActionResult> { return this.postJSON('/api/witch/craft', { craft_id: craftId, ...opts }, 15_000); }
  deliverWitchItem(itemId: string, opts: { target_cid?: string; room_id?: string; covert?: boolean; disguised?: boolean } = {}): Promise<WitchActionResult> { return this.postJSON('/api/witch/deliver', { item_id: itemId, ...opts }, 15_000); }
  placeWitchItem(itemId: string, opts: { room_id?: string; spot?: string } = {}): Promise<WitchActionResult> { return this.postJSON('/api/witch/place', { item_id: itemId, ...opts }, 15_000); }
  destroyWitchItem(itemId: string): Promise<WitchActionResult> { return this.postJSON('/api/witch/destroy', { item_id: itemId }, 15_000); }
  performWitchDivination(targetCid: string, roomId?: string): Promise<WitchDivinationResult> { return this.postJSON('/api/witch/divine', { target_cid: targetCid, ...(roomId ? { room_id: roomId } : {}) }, 15_000); }
  claimWitchHideout(structId: string): Promise<WitchActionResult> { return this.postJSON('/api/witch/hideout/claim', { struct_id: structId }, 15_000); }
  getWitchStatus(): Promise<WitchStatusView> { return this.getJSON('/api/witch/status', 15_000); }
  witchSocialAction(action: string, opts: { target_cid?: string; craft_id?: string; room_id?: string; bound_garment_id?: string; subject_cid?: string; witch_cid?: string } = {}): Promise<WitchActionResult> { return this.postJSON('/api/witch/social', { action, ...opts }, 15_000); }

  /** Street life: schedule-resolved folk currently outdoors here. `met`
   *  gates figures, `named` is abstract name knowledge; `name` is the real
   *  name only when met AND named, a station descriptor for notable
   *  strangers, and null for the anonymous. */
  settlementLife(id: string): Promise<SettlementLife> {
    return this.getJSON(`/api/world/settlement/${encodeURIComponent(id)}/life`, 30_000);
  }

  /** The travellers the lord may see on the roads (his county and its
   *  neighbours, his own party always), with exact interpolated coordinates,
   *  under the names he may call them — the rider fog (db/rider_fog.py).
   *  `debug` (the Settings "Debug mode") lifts the fog: everyone, named. */
  journeys(debug = settings.current.debugDossier): Promise<{ travellers: Traveller[] }> {
    return this.getJSON(`/api/world/journeys${debug ? '?debug=1' : ''}`, 30_000);
  }

  /** The road ahead of one traveller and where it ends. The backend answers
   *  only when the fog allows (debug, or a known rider on a public trip);
   *  otherwise an empty path — the same answer as for nobody at all. */
  journeyRoute(
    cid: string,
    debug = settings.current.debugDossier,
  ): Promise<{ path: [number, number][]; to_name: string | null }> {
    return this.getJSON(
      `/api/world/journey_route/${encodeURIComponent(cid)}${debug ? '?debug=1' : ''}`,
      30_000,
    );
  }

  /** A character's purse and possessions ('player' resolves server-side).
   *  The lord's lights (bonus 'tinder' / 'light') carry `light`: their state
   *  in words, derived server-side from the clock (backend db/light_kit.py). */
  inventory(charId = 'player', opts: { garments?: boolean } = {}): Promise<{
    character_id: string;
    gold: number;
    items: InventoryItem[];
    letter_cap?: number;
    /** Narration, once: e.g. the key ring is gone (db/key_deeds.notice_ring_gone). */
    notice?: string;
  }> {
    // `garments`: also the BOUGHT clothes he carries or wears (the Give-a-thing
    // picker); rows carry `garment: true`. The satchel never asks for them.
    const q = opts.garments ? '?garments=1' : '';
    return this.getJSON(`/api/inventory/${encodeURIComponent(charId)}${q}`, 60_000);
  }

  /** Eat one food item of the lord's satchel (Open Country phase 6): hunger
   *  rises by the good's own food value and the item is gone. A refusal (not
   *  his, not food) comes back ok:false with a line of fiction, never an
   *  error. */
  eatItem(itemId: string): Promise<EatResult> {
    return this.postJSON('/api/inventory/eat', { item_id: itemId }, 30_000);
  }

  /** Light or put out one of the lord's carried lights (room lighting).
   *  Refusals come back ok:false with a line of fiction, never an error. */
  carryLight(itemId: string, action: 'light' | 'snuff'): Promise<CarryLightResult> {
    return this.postJSON('/api/light/carry', { item_id: itemId, action }, 15_000);
  }

  /** The light in the lord's hand, or null (the HUD chip's read). */
  carriedLight(): Promise<{ carried: CarriedLight | null; events: string[] }> {
    return this.getJSON('/api/light/carried', 10_000);
  }

  /** The Coffers (finances M1): purse, treasuries, monthly accounts. */
  ledger(): Promise<LedgerView> {
    return this.getJSON('/api/finance/ledger', 10_000);
  }

  /** The Moot Roll (justice M1): matters before the lord's court. */
  justiceCases(): Promise<JusticeCasesView> {
    return this.getJSON('/api/justice/cases', 10_000);
  }

  /** CASES C5b: the open matters the lord knows of - the rows of the
   *  parley's "Ask about a matter…" picker. Only what he truly knows of. */
  casesKnown(suspects = false): Promise<{ ok: boolean; cases: KnownCase[] }> {
    return this.getJSON(suspects ? '/api/cases/known?suspects=1' : '/api/cases/known', 10_000);
  }

  /** crime-flow C3: a talk's "Ask about a matter…" in one call - the cases he
   *  knows, then the known crimes in his lands that are no case yet (asking
   *  after one opens its case on send). */
  casesAskable(): Promise<{ ok: boolean; cases: KnownCase[]; deeds: { deed_id: string; label: string }[] }> {
    return this.getJSON('/api/cases/askable', 10_000);
  }

  /** crime-flow C3: open a case on a crime he knows in his lands (POST
   *  /api/cases/open; belief-blind; reuses a case already on the deed). */
  casesOpen(deedId: string): Promise<{ ok: boolean; case_id: string; reason: string; existing: boolean }> {
    return this.postJSON('/api/cases/open', { deed_id: deedId }, 15_000);
  }

  /** CASES C5c: the questions this matter's trail can answer (what_saw,
   *  whereabouts, who_with, keys, the_record), labels the server's - the
   *  second step of "Ask about a matter…", read when the matter is picked. */
  caseTopics(caseId: string): Promise<{ ok: boolean; topics: CaseTopic[] }> {
    return this.getJSON(`/api/cases/${encodeURIComponent(caseId)}/topics`, 10_000);
  }

  /** CASES C5e-1: the case file - only what the lord holds of the case (the
   *  deed as he knows it, testimony he heard, findings of inquiries done,
   *  what he lacks, the leads afoot). Throws (HTTP 404) when he does not
   *  know the case. */
  caseFile(caseId: string): Promise<CaseFile> {
    return this.getJSON(`/api/cases/${encodeURIComponent(caseId)}/file`, 10_000);
  }

  /** CASES C5d: the lord's own marks on a case (tag a card, link two, mark a
   *  soul; an empty value clears). Answers the whole board as it now stands. */
  caseBoard(caseId: string, op: CaseBoardOp): Promise<{ ok: boolean; board?: CaseBoard; reason?: string }> {
    return this.postJSON(`/api/cases/${encodeURIComponent(caseId)}/board`, op, 10_000);
  }

  /** WP-JUSTICE: give this one case to an officer to judge in the lord's stead ('' takes it back).
   *  Refusals are HTTP 409, `detail` the reason. */
  caseJudge(caseId: string, cid: string): Promise<{ ok: boolean; judge: CaseJudge | null }> {
    return this.postJSON(`/api/cases/${encodeURIComponent(caseId)}/judge`, { cid }, 10_000);
  }

  /** CASES C5a / C6b: the lord's seated councillors, each with his seat (a search is the
   *  marshal's, else the spymaster's). */
  caseInvestigators(caseId: string): Promise<{ case_id: string; investigators: CaseInvestigator[] }> {
    return this.getJSON(`/api/cases/${encodeURIComponent(caseId)}/investigators`, 10_000);
  }

  /** crime-flow D3: send an officer to take up the inquiry (POST /api/cases/inquire; orders travel:
   *  a by-page or by-letter answer when he is not in the room). 400 + `detail` on a refusal. */
  caseInquire(caseId: string, officerCid: string): Promise<CaseOrder | OrderByLetter | OrderByPage> {
    return this.postJSON('/api/cases/inquire', { case_id: caseId, officer_cid: officerCid }, 15_000);
  }

  /** crime-flow D3: summon a soul beyond his reach to answer in a case (POST /api/cases/summon: a
   *  sealed letter; they come within five days or defy it). 400 + `detail` (within reach, not his). */
  caseSummon(cid: string, caseId: string): Promise<{ ok: boolean; due_day: number; line: string }> {
    return this.postJSON('/api/cases/summon', { cid, case_id: caseId }, 20_000);
  }

  /** CASES C6b: search the chamber he stands in. With a case, what bears on it and the
   *  strongbox's coin are set on it at once. Refusals are HTTP 400, `detail` the reason. */
  searchChamber(roomId: string, caseId = ''): Promise<ChamberSearch> {
    return this.postJSON('/api/cases/search', { room_id: roomId, case_id: caseId }, 20_000);
  }

  /** CASES C6b: put a thing found in a search on the case (an item or a letter finding). */
  caseEvidence(caseId: string, itemId: string, roomId: string): Promise<{ ok: boolean; kind: string; line: string }> {
    return this.postJSON(`/api/cases/${encodeURIComponent(caseId)}/evidence`, { item_id: itemId, room_id: roomId }, 15_000);
  }

  /** CASES C6b: take a thing found in a search (his now, stamped with the case). */
  searchTake(itemId: string, caseId: string, roomId: string): Promise<{ ok: boolean; item_id: string; line: string }> {
    return this.postJSON('/api/cases/search/take', { item_id: itemId, case_id: caseId, room_id: roomId }, 15_000);
  }

  /** CASES C6b: a found letter, read where it lies (its state untouched). */
  searchLetter(letterId: string, roomId: string): Promise<FoundLetterRead> {
    return this.postJSON('/api/cases/search/letter', { letter_id: letterId, room_id: roomId }, 15_000);
  }

  /** CASES C6b: send the marshal or the spymaster to search a soul's chamber (due next day). */
  searchOrder(officerCid: string, targetCid: string, caseId = ''): Promise<CaseOrder | OrderByLetter> {
    return this.postJSON('/api/cases/search/order', { officer_cid: officerCid, target_cid: targetCid, case_id: caseId }, 15_000);
  }

  /** CASES C6b: the spymaster watches a soul three days, or has their letters read five. */
  caseSoulOrder(kind: 'watch' | 'read_letters', cid: string, caseId = ''): Promise<CaseOrder | OrderByLetter> {
    return this.postJSON(`/api/cases/${kind}`, { cid, case_id: caseId }, 15_000);
  }

  /** CASES C5g-2a: his own claims, with whom he has told each. */
  claims(): Promise<{ ok: boolean; claims: PlayerClaim[] }> {
    return this.getJSON('/api/claims', 10_000);
  }

  /** CASES C5g-2a: + New matter - a claim made, known to him alone until he tells it. */
  newClaim(body: { who: string; kind: string; partner?: string }): Promise<{ ok: boolean; deed_id: string; label: string; reason?: string }> {
    return this.postJSON('/api/claims', body, 15_000);
  }

  /** CASES C5g-2a: bring a claim of his before his council (an inquiry) or the court (a charge). */
  bringClaim(deedId: string, forum: 'council' | 'court'): Promise<{ ok: boolean; case_id: string; line: string; reason?: string }> {
    return this.postJSON(`/api/claims/${encodeURIComponent(deedId)}/bring`, { forum }, 20_000);
  }

  /** Take back a case the lord pressed, before it is heard: it lapses. */
  justiceWithdraw(caseId: string): Promise<{ ok: true } | OrderByLetter> {
    return this.postJSON('/api/justice/withdraw', { case_id: caseId }, 15_000);
  }

  /** The Journal's Deeds section (Crimes & Punishment C5b): what the lord
   *  knows, ordered - done to him and his, witnessed or told (by the doer),
   *  and his own with who saw. Every sentence is the server's. */
  justiceDeeds(): Promise<JusticeDeedsView> {
    return this.getJSON('/api/justice/deeds', 15_000);
  }

  /** THE DEEDS WINDOW (plans/deeds-window.md): every deed the lord knows, in
   *  three groups, newest first. With `about`, only the deeds that soul is
   *  party to, and what they saw of the lord (`yours_seen`). */
  deeds(about?: string): Promise<DeedsView> {
    const q = about ? `?about=${encodeURIComponent(about)}` : '';
    return this.getJSON(`/api/deeds${q}`, 30_000);
  }

  /** DEEDS BOOK P1.4: the People leaf - one row per soul the lord holds a
   *  deed about, from the same rows as deeds() (the same fog); the lord row 0. */
  deedsPeople(): Promise<{ people: DeedsPerson[] }> {
    return this.getJSON('/api/deeds/people', 30_000);
  }

  /** One deed's sheet; 404 when the lord does not know it. */
  deed(id: string): Promise<DeedSheet> {
    return this.getJSON(`/api/deed/${encodeURIComponent(id)}`, 20_000);
  }

  /** THE TALES HE MAY SPREAD (The Word W6): every catalogue kind the lord
   *  may plant as a rumour, shameful ones first; `second_role` names the
   *  other soul its line takes ('' = none). */
  deedKinds(): Promise<{ kinds: PlantableKind[] }> {
    return this.getJSON('/api/deeds/kinds', 20_000);
  }

  /** HAVE IT LOOKED INTO (The Word W6b2): the spymaster sets out to learn
   *  whether a deed the lord holds is true; 400 with the reason when he
   *  cannot (no spymaster, already looking, a deed seen with his own eyes). */
  /** DEEDS BOOK P5: the lord's own belief in a deed he did not see
   *  ('heard' = open, undecided). 409 on a first-hand deed. */
  deedBelief(deedId: string, belief: 'believed' | 'disbelieved' | 'heard'): Promise<{ ok: boolean; belief: string }> {
    return this.postJSON('/api/deeds/belief', { deed_id: deedId, belief }, 15_000);
  }

  /** DEEDS BOOK P6: charge a soul in question on an inquiry. 409 + a plain
   *  `detail` when it cannot be (someone already charged, no such soul). */
  caseCharge(caseId: string, accusedCid: string): Promise<{ ok: true; case_id: string; state: string; line?: string } | OrderByLetter> {
    return this.postJSON(`/api/cases/${encodeURIComponent(caseId)}/charge`, { accused_cid: accusedCid }, 30_000);
  }

  lookInto(deedId: string): Promise<{ ok: true; mission_id: string; due_day: number;
                                      deed_id: string; officer_cid: string; line: string } | OrderByLetter> {
    return this.postJSON('/api/deeds/look_into', { deed_id: deedId }, 20_000);
  }

  /** THE HERALD (deed reactions P5/P6): his herald, who could be, a cry in
   *  flight, and the places he may be sent to cry. */
  herald(): Promise<HeraldState> {
    return this.getJSON('/api/herald', 20_000);
  }

  // ---- THE INTRIGUE BOOK (Epic C phase C5, backend/intrigue_api.py) ----
  // Every refusal is {ok: false, reason}: a sentence, never a status code.

  /** The book's buckets (plot_schemes.book_payload) - fogged on the server. */
  intrigueBook(): Promise<IntrigueBook> {
    return this.getJSON('/api/intrigue/book', 20_000);
  }

  /** What the lord may scheme against one soul, and draw them into. */
  intrigueTarget(cid: string): Promise<IntrigueTargetView> {
    return this.getJSON(`/api/intrigue/target/${encodeURIComponent(cid)}`, 20_000);
  }

  intrigueStart(targetId: string, kind: string, aim: string): Promise<IntrigueResult & { plot_id?: string }> {
    return this.postJSON('/api/intrigue/start', { target_id: targetId, kind, aim }, 30_000);
  }

  /** An invitation by letter (the lord's own words, <= 600). A soul under his
   *  own roof is refused with the reason: they are sounded out face to face. */
  intrigueInviteLetter(o: { plot_id: string; target_id: string; role: 'recruit' | 'supporter'; job?: string; body: string }):
    Promise<IntrigueResult & { letter_id?: string }> {
    return this.postJSON('/api/intrigue/invite_letter', o, 30_000);
  }

  intrigueAnswer(plotId: string, choice: string, replyBody = ''):
    Promise<IntrigueResult & { channel?: string; state?: string }> {
    return this.postJSON('/api/intrigue/answer', { plot_id: plotId, choice, reply_body: replyBody }, 30_000);
  }

  intrigueWithdraw(plotId: string): Promise<IntrigueResult & { channel?: string }> {
    return this.postJSON('/api/intrigue/withdraw', { plot_id: plotId }, 30_000);
  }

  intrigueStrike(plotId: string): Promise<IntrigueStrikeResult> {
    return this.postJSON('/api/intrigue/strike', { plot_id: plotId }, 60_000);
  }

  intrigueAbandon(plotId: string): Promise<IntrigueResult> {
    return this.postJSON('/api/intrigue/abandon', { plot_id: plotId }, 30_000);
  }

  // ---- C7: blackmail by letter, and the Leverage view ----

  /** The secrets he holds on one correspondent, each with its prices. */
  lettersLeverage(recipientCid: string): Promise<{ ok: boolean; deeds: BlackmailDeed[] }> {
    return this.getJSON(`/api/letters/leverage?recipient_cid=${encodeURIComponent(recipientCid)}`, 20_000);
  }

  /** C8: whom he could sell secrets of to this correspondent ([] = nothing). */
  lettersSellable(recipientCid: string): Promise<{ targets: SellableTarget[] }> {
    return this.getJSON(`/api/letters/sellable?recipient_cid=${encodeURIComponent(recipientCid)}`, 20_000);
  }

  /** C8: answer a traitor's offer by chip - pay (the silver rides back by
   *  courier), spurn, or expose him to the lord he betrays. A refusal is a 400
   *  whose detail is plot_betray's reason key. */
  letterBetrayAnswer(letterId: string, answer: 'pay' | 'spurn' | 'expose', purse?: BetrayPurse):
    Promise<{ status: string; ok?: boolean; outcome?: string; letter_id?: string }> {
    return this.postJSON('/api/letter/send', {
      recipient_cid: '', body: '',
      betray_answer: { letter_id: letterId, answer, ...(answer === 'pay' && purse ? { purse } : {}) },
    }, 30_000);
  }

  /** C8: the cards of every traitor's offer he has opened, by letter id. */
  lettersBetrayViews(): Promise<{ views: Record<string, LetterBetrayOffer> }> {
    return this.getJSON('/api/letters/betray_views', 20_000);
  }

  /** C7 leftover + Batch 2 war favours: call in a favour owed to the lord - a
   *  supporter for his plot, the debtor's voice on a council motion, or a war
   *  favour (refuse_muster | sit_out_alliance | open_gate). */
  intrigueCallFavour(body: {
    debtor_cid: string; plot_id?: string; title_id?: string; motion_key?: string; vote_side?: 'for' | 'against';
    favour_kind?: WarFavourKind; war_id?: string; fort_id?: string; ally_tid?: string;
  }): Promise<{ ok: boolean; reason?: string; what?: 'plot' | 'vote' | WarFavourKind | string; message?: string }> {
    return this.postJSON('/api/intrigue/call_favour', body, 30_000);
  }

  /** Seal a demand for silence as its own SIGNED letter (it rides at once). */
  lettersBlackmail(recipientCid: string, spec: BlackmailSpec):
    Promise<IntrigueResult & { bm_id?: string; letter_id?: string; narration?: string }> {
    return this.postJSON('/api/letters/blackmail', { recipient_cid: recipientCid, ...spec }, 30_000);
  }

  /** Answer a demand that came by letter: the answer rides back, signed. */
  letterBlackmailAnswer(letterId: string, choice: 'comply' | 'refuse'):
    Promise<IntrigueResult & { status?: string; reply_letter_id?: string; narration?: string }> {
    return this.postJSON(`/api/letter/${encodeURIComponent(letterId)}/blackmail_answer`, { choice }, 30_000);
  }

  intrigueLeverage(): Promise<IntrigueResult & { you_hold: LeverageYouHold; held_on_you: LeverageHeldOnYou }> {
    return this.getJSON('/api/intrigue/leverage', 20_000);
  }

  heraldAppoint(cid: string): Promise<HeraldResult> {
    return this.postJSON('/api/herald/appoint', { cid }, 20_000);
  }

  /** Send the herald to cry a deed the lord knows at a place. */
  heraldProclaim(deedId: string, placeId: string): Promise<HeraldResult | OrderByLetter> {
    return this.postJSON('/api/herald/proclaim', { deed_id: deedId, place_id: placeId }, 20_000);
  }

  /** The red hand (justice M2): a hand into the mark's scrip. */
  crimePickpocket(targetId: string): Promise<{
    ok: boolean;
    reason?: string;
    taken_d?: number;
    seen?: boolean;
    felt?: boolean;
    events?: string[];
    /** A witness caught the hand (action surfaces): the confrontation, as
     *  an EntryEvent — the client hands it to handleCaughtSneaking. */
    caught?: EntryEvent | null;
    escalated_fight?: FightResult | FightState | null;
  }> {
    return this.postJSON('/api/crime/pickpocket', { target_id: targetId });
  }

  /** The red hand (justice M2): work a barred door's lock. */
  crimePickLock(roomId: string): Promise<{
    ok: boolean;
    reason?: string;
    opened?: boolean;
    heard?: boolean;
    events?: string[];
    /** A witness caught the hand (action surfaces): the confrontation, as
     *  an EntryEvent — the client hands it to handleCaughtSneaking. */
    caught?: EntryEvent | null;
  }> {
    return this.postJSON('/api/crime/pick_lock', { room_id: roomId });
  }

  /** The red hand (justice M2): slip a thing of yours into their keeping. */
  crimePlant(itemId: string, targetId: string): Promise<{
    ok: boolean;
    reason?: string;
    seen?: boolean;
    felt?: boolean;
    events?: string[];
    /** A witness caught the hand (action surfaces): the confrontation, as
     *  an EntryEvent — the client hands it to handleCaughtSneaking. */
    caught?: EntryEvent | null;
  }> {
    return this.postJSON('/api/crime/plant', { item_id: itemId, target_id: targetId });
  }

  /** The blood-price (justice M4): draw steel — through the one kill gate. */
  crimeMurder(targetId: string): Promise<{
    ok: boolean;
    reason?: string;
    dead?: string;
    seen?: boolean;
    identified?: boolean;
    events?: string[];
    /** The Violence dice at the kill stake (null on a sleeper). */
    band?: string;
    roll?: { ctype: string; tier: string; roll: number; mod: number; dc: number; band: string; breakdown?: { name: string; mod: number }[] } | null;
    asleep?: boolean;
    /** The mark lived (wounded on a partial success). */
    alive?: boolean;
    wounded?: boolean;
    flight?: boolean;
    /** A witness caught the hand, or the mark lived (action surfaces): the
     *  confrontation, as an EntryEvent — handed to handleCaughtSneaking. */
    caught?: EntryEvent | null;
    escalated_fight?: FightResult | FightState | null;
  }> {
    return this.postJSON('/api/crime/murder', { target_id: targetId });
  }

  // ——— THE FIGHT (Epic B, backend/fight_api.py) ———
  // Every fight route is called DIRECTLY — never through a parley token.

  /** The player's live fight, or null. */
  fightState(): Promise<FightState | null> {
    return this.getJSON<FightState | null>('/api/fight/state', 15_000);
  }

  /** Square up to them in his room: fists, or the steel he carries. */
  fightStart(targetCid: string, mode: 'fists' | 'steel'): Promise<FightResult> {
    return this.postJSON('/api/fight/start', { target_cid: targetCid, mode }, 60_000);
  }

  /** One exchange of his fight. */
  /** `target`: the foe his Strike / Restrain / Feed is aimed at (else the server's rule). */
  fightMove(
    move: FightMove,
    target?: string | null,
    opts?: { feed_kind?: 'drain' | 'kill' },
  ): Promise<FightResult> {
    const body: Record<string, unknown> = { move };
    if (target) body.target = target;
    if (opts?.feed_kind) body.feed_kind = opts.feed_kind;
    return this.postJSON('/api/fight/move', body, 60_000);
  }

  /** A formal challenge: first blood, to the yield, or to the death. */
  fightChallenge(targetCid: string, terms: 'first_blood' | 'yield' | 'death'): Promise<FightResult> {
    return this.postJSON('/api/fight/challenge', { target_cid: targetCid, terms }, 60_000);
  }

  /** The talk that follows a fight (B8): the server opens a parley with the
   *  foe — both alive, conscious and still in the room — and he speaks first
   *  (the caller then asks him through openerInActiveParley). `npc.name` is
   *  the name as the lord knows it (masked for a stranger). */
  fightAfterTalk(): Promise<{ ok: boolean; reason?: string; npc?: { id: string; name: string } }> {
    return this.postJSON('/api/fight/after_talk', {}, 30_000);
  }

  /** His trial by combat on a matter he is party to. */
  fightTrial(caseId: string): Promise<FightResult> {
    return this.postJSON('/api/fight/trial', { case_id: caseId }, 60_000);
  }

  /** The lord at his own seat orders his guards to take them. */
  fightSeize(targetCid: string): Promise<{
    ok: boolean;
    reason?: string;
    seized?: boolean;
    case_id?: string | null;
    guards?: string[];
    outcome?: FightOutcome | null;
    events?: string[];
  }> {
    return this.postJSON('/api/fight/seize', { target_cid: targetCid }, 60_000);
  }

  /** Best of three at the table, for a wager in pence (0 = for the sport). */
  armWrestle(targetCid: string, wager: number): Promise<{
    ok: boolean;
    reason?: string;
    winner?: string;
    loser?: string;
    wager?: number;
    margin?: number;
  }> {
    return this.postJSON('/api/fight/arm_wrestle', { target_cid: targetCid, wager }, 30_000);
  }

  /** What can be taken from a body (essential garments are never offered). */
  bodyLoot(cid: string): Promise<LootItem[]> {
    return this.getJSON<LootItem[]>(`/api/body/${encodeURIComponent(cid)}/loot`, 30_000);
  }

  /** Take these things from the body. */
  bodyTake(cid: string, itemIds: string[]): Promise<{
    ok: boolean;
    reason?: string;
    taken?: unknown[];
  }> {
    return this.postJSON(`/api/body/${encodeURIComponent(cid)}/take`, { item_ids: itemIds }, 30_000);
  }

  /** Have the body carried to the chapel now. */
  bodyCarry(cid: string): Promise<{ ok: boolean; room_id?: string; events?: string[] }> {
    return this.postJSON(`/api/body/${encodeURIComponent(cid)}/carry`, {}, 30_000);
  }

  /** The physician in the room tends the patient (the lord, by default). */
  /** Have a healer tend the patient. `physicianCid` is the healer clicked
   *  (Living Towns WP-S2): a town healer charges a fee, paid before the roll;
   *  `fee` is the pence paid (0 for his own physician), `coin` his purse after. */
  physicianTend(patientCid: string, physicianCid = ''): Promise<{
    ok: boolean;
    reason?: string;
    physician_cid?: string;
    success?: boolean;
    recovered?: boolean;
    roll?: number;
    dc?: number;
    fee?: number;
    coin?: number;
  }> {
    return this.postJSON('/api/physician/tend',
      { patient_cid: patientCid, physician_cid: physicianCid }, 30_000);
  }

  /** An hour's bath at a town bathhouse (Living Towns WP-S2): 2d a head to the
   *  keeper, for the lord and any of his company named here and in the hall. */
  playerBath(withCids: string[] | null = null): Promise<{
    ok: boolean;
    reason?: string;
    paid?: number;
    bathers?: { cid: string; name: string }[];
    date?: string;
    time?: string;
    coin?: number;
  }> {
    return this.postJSON('/api/player/bath', { with_cids: withCids }, 60_000);
  }

  /** Draw water & drink at an outdoor town/village well (1 min; refreshes mortal ease/energy). */
  playerWellDrink(): Promise<{
    ok: boolean;
    reason?: string;
    vampire?: boolean;
    refreshed?: boolean;
    note?: string;
    date?: string;
    time?: string;
    events?: string[];
    needs?: unknown;
  }> {
    return this.postJSON('/api/player/well_drink', {}, 30_000);
  }

  /** THE POST HOUSE AS A PLACE (Living Towns, db/post_house.py): what the house he stands in offers. */
  postHouseState(): Promise<PostHouseState> {
    return this.getJSON('/api/post_house/state', 10_000);
  }

  /** The postmaster hands over the letters waiting for him at his seat. */
  postHouseCollect(): Promise<{ ok: boolean; reason?: string; count: number; ids: string[]; town?: string }> {
    return this.postJSON('/api/post_house/collect', {}, 20_000);
  }

  /** A rider at once for a letter lying in this house's nook (the fee to the postmaster). */
  postHouseHire(letterId: string): Promise<{
    ok: boolean; reason?: string; paid?: number; days?: number; to_name?: string; coin?: number;
  }> {
    return this.postJSON('/api/post_house/hire_rider', { letter_id: letterId }, 20_000);
  }

  /** THE STABLES AS A PLACE (Living Towns, db/stables.py): the stabling he stands in. */
  stablesState(): Promise<StablesState> {
    return this.getJSON('/api/stables/state', 10_000);
  }

  /** Leave a horse of his with the stablemaster for the night. */
  stablesStable(itemId: string): Promise<{ ok: boolean; reason?: string; paid?: number; name?: string; coin?: number }> {
    return this.postJSON('/api/stables/stable', { item_id: itemId }, 20_000);
  }

  /** Take a stabled horse back (the nights beyond the first paid). */
  stablesCollect(itemId: string): Promise<{
    ok: boolean; reason?: string; paid?: number; nights?: number; name?: string; coin?: number;
  }> {
    return this.postJSON('/api/stables/collect', { item_id: itemId }, 20_000);
  }

  /** Alms to the poor at a holy place or poorhouse (pence). */
  playerAlms(pence: number): Promise<{ ok: boolean; reason?: string; piety?: number; coin?: number }> {
    return this.postJSON('/api/player/faith/alms', { gold: pence }, 30_000);
  }

  pilgrimageState = (siteId?: string) => tsApi.pilgrimageState(this, siteId);
  pilgrimageSwear = (siteId: string, kind: string, style: string) => tsApi.pilgrimageSwear(this, siteId, kind, style);
  pilgrimageComplete = (siteId: string, almsD: number, seekAbs: boolean) => tsApi.pilgrimageComplete(this, siteId, almsD, seekAbs);
  pilgrimageAbandon = () => tsApi.pilgrimageAbandon(this);
  pilgrimageStealRelic = (siteId: string, roomId: string) => tsApi.pilgrimageStealRelic(this, siteId, roomId);
  monasteryState = (sid: string) => tsApi.monasteryState(this, sid);
  monasteryOrderCopy = (sid: string, bookKey: string) => tsApi.monasteryOrderCopy(this, sid, bookKey);
  monasteryCancelCopy = (sid: string, jobId: string) => tsApi.monasteryCancelCopy(this, sid, jobId);
  monasteryStudy = (sid: string, bookKey: string) => tsApi.monasteryStudy(this, sid, bookKey);
  monasteryHospitality = (sid: string, almsD: number) => tsApi.monasteryHospitality(this, sid, almsD);
  monasteryVows = (sid: string, kinCid: string) => tsApi.monasteryVows(this, sid, kinCid);
  hermitageState = (sid: string) => tsApi.hermitageState(this, sid);
  hermitageAct = (sid: string, act: string, almsD?: number) => tsApi.hermitageAct(this, sid, act, almsD);
  franchiseState = (sid?: string, countyId?: string) => tsApi.franchiseState(this, sid, countyId);
  franchiseClaim = (sid: string) => tsApi.franchiseClaim(this, sid);
  franchiseAppoint = (sid: string, candidateCid: string, waive?: boolean) => tsApi.franchiseAppoint(this, sid, candidateCid, waive);
  wildVerbsState = (sid: string) => tsApi.wildVerbsState(this, sid);
  wildVerbsInspect = (sid: string) => tsApi.wildVerbsInspect(this, sid);
  wildVerbsRequisition = (sid: string, good: string, qty: number) => tsApi.wildVerbsRequisition(this, sid, good, qty);
  wildVerbsHunt = (sid: string, companionCid?: string) => tsApi.wildVerbsHunt(this, sid, companionCid);
  wildVerbsRanger = (sid: string) => tsApi.wildVerbsRanger(this, sid);
  wildVerbsCrossing = (sid: string, act: 'night_bribe' | 'sightings' | 'shelter', bribeD?: number) => tsApi.wildVerbsCrossing(this, sid, act, bribeD);
  wildVerbsBarter = (sid: string, itemKey: string) => tsApi.wildVerbsBarter(this, sid, itemKey);
  wildVerbsStash = (sid: string, action: 'deposit' | 'take', itemId: string) => tsApi.wildVerbsStash(this, sid, action, itemId);
  wildVerbsRendezvous = (sid: string, partnerCid: string) => tsApi.wildVerbsRendezvous(this, sid, partnerCid);
  wildVerbsSalvage = (sid: string) => tsApi.wildVerbsSalvage(this, sid);
  wildVerbsShelter = (sid: string) => tsApi.wildVerbsShelter(this, sid);
  estateState = (fortId: string) => tsApi.estateState(this, fortId);
  estateAct = (fortId: string, feature: tsApi.EstateFeatureKey, companionCid?: string) => tsApi.estateAct(this, fortId, feature, companionCid);

  /** Send for the house physician to come to the patient's room. */
  physicianSummon(patientCid: string): Promise<{
    ok: boolean;
    /** (P3.4) the pump gate was held: no order recorded - ask again. */
    busy?: boolean;
    reason?: string;
    physician_cid?: string;
    room_id?: string;
  }> {
    return this.postJSON('/api/physician/summon', { patient_cid: patientCid }, 30_000);
  }

  /** Keep to his own bed for `hours` (at most a day): the sleep door, with
   *  the bed-rest counted toward his mending. */
  keepBed(hours: number): Promise<{
    ok: boolean;
    reason?: string;
    hours?: number;
    current_date?: string;
    current_time?: string;
    events?: string[];
    needs?: NeedsPayload | null;
  }> {
    return this.postJSON('/api/rest/keep_bed', { hours }, 1_800_000);
  }

  /** Feed on them (vampires V3): the ONE bite resolution, out of a parley.
   *  A vampire player only — the server answers 403 to anyone else. V9:
   *  only a sleeper with nobody else awake is bitten here (automatic
   *  success); anyone else answers `need_parley` and the client opens the
   *  talk with the Bite attempt armed. `barred_hours`: the failed-bite
   *  cooldown still stands. `narration`: what happened, to show once. */
  crimeBite(targetId: string, kind: 'drain' | 'kill' | 'turn'): Promise<{
    ok: boolean;
    reason?: string;
    need_parley?: boolean;
    barred_hours?: number;
    narration?: string;
    band?: string | null;
    /** The kind after forcing (a vampire target is only ever drained). */
    kind?: 'drain' | 'kill' | 'turn';
    died?: boolean;
    turned?: boolean;
    witnesses?: string[];
    events?: string[];
    needs?: NeedsPayload | null;
    escalated_fight?: FightResult | FightState | null;
  }> {
    return this.postJSON('/api/crime/bite', { target_id: targetId, kind });
  }

  /** The valve: draw from / deposit to a held title's coffers. */
  treasuryMove(
    titleId: string,
    op: 'draw' | 'deposit',
    amountD: number,
  ): Promise<{ ok: boolean; reason?: string; purse?: number; treasury?: number; noticed?: string }> {
    return this.postJSON('/api/finance/treasury', { title_id: titleId, op, amount_d: amountD });
  }

  /** Answer the king's standing geld demand (M3). */
  financeGeld(choice: 'pay' | 'plead' | 'squeeze' | 'refuse'): Promise<{
    ok: boolean;
    reason?: string;
    note?: string;
    halved?: boolean;
    amount?: number;
  }> {
    return this.postJSON('/api/finance/geld', { choice });
  }

  /** The crown's own lever: levy a geld on every vassal county (M3). */
  financeGeldCall(): Promise<{ ok: boolean; reason?: string; taken_s?: string; counties?: number }> {
    return this.postJSON('/api/finance/geld/call', {});
  }

  /** Instruct the steward on the tax rate; binds from the next account. */
  financeSetTax(
    titleId: string,
    rate: 'light' | 'customary' | 'harsh',
  ): Promise<{ ok: boolean; reason?: string; note?: string }> {
    return this.postJSON('/api/finance/tax', { title_id: titleId, rate });
  }

  // --- Finances II: the Economy book (backend/finance_api.py) -------------
  // Every lever answers 200 with the {ok, reason} envelope (the petition
  // pattern); the book writes the reason beside the control.

  /** The Economy book's one payload: ledger_view plus every module's view. */
  economy(): Promise<EconomyView> {
    return this.getJSON('/api/finance/economy', 15_000);
  }

  /** The Towns book (backend/towns_api.py): the seat county's towns and villages, each head,
   *  and the render each head last REPORTED, dated. */
  townsBook(): Promise<TownsBookView> {
    return this.getJSON('/api/towns/book', 15_000);
  }

  /** One place of the Towns book opened (B10): its head's circle, its signed buildings, its open
   *  matters, its works. 404 for a place outside the seat county. */
  townsPlace(placeId: string): Promise<TownsPlaceView> {
    return this.getJSON(`/api/towns/place/${encodeURIComponent(placeId)}`, 20_000);
  }

  /** The Economy map mode (commodities wave 2): the food band of every county
   *  the lord knows of; chief goods and the price of bread where he knows the
   *  figures (realm_knowledge REAL). */
  econMap(): Promise<EconMapView> {
    return this.getJSON('/api/finance/econ_map', 15_000);
  }

  /** The Faith map mode (marriage under strain P6): the official faith of
   *  every county the lord knows of, and the faiths that appear. */
  faithMap(): Promise<FaithMapView> {
    return this.getJSON('/api/world/faith_map', 15_000);
  }

  /** Buy a wain, oxen and a carter for the steward to send out (commodities W2). */
  financeCartBuy(titleId: string): Promise<FinanceResult> {
    return this.postJSON('/api/finance/cart/buy', { title_id: titleId });
  }

  /** Sell a cog at its quay (2026-10-26): the port's merchants buy it, the county's folk make up the rest. */
  financeCogSell(titleId: string, cogId: string): Promise<FinanceResult> {
    return this.postJSON('/api/finance/cog/sell', { title_id: titleId, cog_id: cogId });
  }

  /** Sell a wain that is at home; half its price comes back. */
  financeCartSell(titleId: string, cartId: string): Promise<FinanceResult> {
    return this.postJSON('/api/finance/cart/sell', { title_id: titleId, cart_id: cartId });
  }

  /** Pay the first half and open a work in a county. */
  financeWorkStart(titleId: string, countyId: string, key: string, placeId?: string | null): Promise<FinanceResult> {
    const body: Record<string, string> = { title_id: titleId, county_id: countyId, key };
    if (placeId) body.place_id = placeId;     // the page's place: the work stands where it was ordered
    return this.postJSON('/api/finance/work/start', body);
  }

  /** Abandon the county's work in hand; the half paid is lost. */
  financeWorkAbandon(titleId: string, countyId: string): Promise<FinanceResult> {
    return this.postJSON('/api/finance/work/abandon', { title_id: titleId, county_id: countyId });
  }

  /** The steward's envelopes (and a light or customary tax); bind from the next account. */
  financePolicy(
    titleId: string,
    changes: {
      barn_sales?: string;
      seed_loans?: string;
      table?: string;
      repairs?: string;
      alms?: string;
      wage_cap?: number;
      works_auto?: string;
      tax?: string;
      focus?: string;
      trade_good?: string;
    },
  ): Promise<FinanceResult> {
    return this.postJSON('/api/finance/policy', { title_id: titleId, ...changes });
  }

  /** Sell from one of the lord's barns to its county's market, now (castellans.sell_from_barn). */
  financeBarnSell(titleId: string, fortId: string, good: string, units: number): Promise<FinanceResult> {
    return this.postJSON('/api/finance/barn/sell', { title_id: titleId, fort_id: fortId, good, units });
  }

  /** Scarcity v2.19 A: order the steward to survey a county at the next account. */
  financeSurvey(titleId: string, countyId: string): Promise<FinanceResult> {
    return this.postJSON('/api/finance/survey', { title_id: titleId, county_id: countyId });
  }

  /** Levy a tallage on a county — the lord's decree. */
  financeTallage(titleId: string, countyId: string): Promise<FinanceResult> {
    return this.postJSON('/api/finance/tallage', { title_id: titleId, county_id: countyId });
  }

  /** Who would lend to this title (minting the lender's soul if need be). */
  /** Scarcity v2.12: take or refuse a foreign lifeline cargo the steward raised. */
  lifelineAccept(offerId: string): Promise<{ ok: boolean; reason?: string; bought?: number; paid_d?: number }> {
    return this.postJSON('/api/finance/lifeline/accept', { offer_id: offerId });
  }

  lifelineRefuse(offerId: string): Promise<{ ok: boolean; reason?: string; sailed_to?: string }> {
    return this.postJSON('/api/finance/lifeline/refuse', { offer_id: offerId });
  }

  /** The lord's conversation chips' lists (2026-10-25): who could be called over, what he owes
   *  to each soul in the talk (main.chip_menu_payload). */
  parleyChipMenu(): Promise<ChipMenu> {
    // pinned first: who could be called over is judged from where he stands now (earshot)
    return this.pinForTalk().then(() => this.getJSON<ChipMenu>('/api/parley/chip_menu'));
  }

  /** The books the lord may sit to now (Q3): his own, with him, or held for him at his castle. */
  books(): Promise<{ ok: boolean; books: ReadableBook[] }> {
    return this.getJSON('/api/books');
  }

  /** One sitting at a book (Q3): two hours on the clock, no coin; the lesson comes on the last. */
  readBook(itemId: string): Promise<ReadBookResult> {
    return this.postJSON('/api/books/read', { item_id: itemId }, 120_000);
  }

  /** Plan v2.18 B: every faith's holy sites (GET /api/world/holy_sites). */
  holySites(): Promise<{ sites: HolySite[] }> {
    return this.getJSON('/api/world/holy_sites');
  }

  /** Scarcity v2.17: name a castellan for a castle ('' hands the choice back to the steward). */
  financeCastellan(fortId: string, cid: string): Promise<FinanceResult> {
    return this.postJSON('/api/finance/castellan', { fort_id: fortId, cid });
  }

  /** Scarcity v2.15 P4: a kinsman's portion (or '*' for the whole house) from the next account. */
  financePortionSet(cid: string, setting: string | number): Promise<FinanceResult> {
    return this.postJSON('/api/finance/portions', { cid, setting });
  }

  /** Scarcity v2.15 P4: a gift to a kinsman, now, from the purse or the chest. */
  financePortionGift(cid: string, amountD: number, source: 'purse' | 'chest'): Promise<FinanceResult> {
    return this.postJSON('/api/finance/portions/gift', { cid, amount_d: amountD, source });
  }

  financeLoanOffers(titleId: string, forWorkKey = '', workCounty = ''): Promise<{ creditors: EconomyLoanOffer[] }> {
    const w = forWorkKey ? `&for_work_key=${encodeURIComponent(forWorkKey)}&work_county=${encodeURIComponent(workCounty)}` : '';
    return this.getJSON(`/api/finance/loan/offers?title_id=${encodeURIComponent(titleId)}${w}`, 15_000);
  }

  /** Borrow from a creditor kind (abbey | burgess | neighbour). */
  financeLoanTake(titleId: string, kind: string, principalD: number, forWorkKey = '', workCounty = ''): Promise<FinanceResult> {
    return this.postJSON('/api/finance/loan/take', {
      title_id: titleId, kind, principal_d: principalD,
      ...(forWorkKey ? { for_work_key: forWorkKey, work_county: workCounty } : {}),
    });
  }

  /** Pay down a loan from the treasury. */
  financeLoanRepay(titleId: string, loanKey: string, pence: number): Promise<FinanceResult> {
    return this.postJSON('/api/finance/loan/repay', { title_id: titleId, loan_key: loanKey, pence });
  }

  /** Order the accounts gone over (seven days). */
  financeAudit(titleId: string, auditorCid: string): Promise<FinanceResult> {
    return this.postJSON('/api/finance/audit', { title_id: titleId, auditor_cid: auditorCid });
  }

  /** The placeholder military: retinue size, drill, standing retinue, men on patrol / escort. */
  financeArms(
    titleId: string,
    opts: { n?: number; drill?: string; patrol?: number; escort?: number; tier_retinue_pct?: number },
  ): Promise<FinanceResult> {
    return this.postJSON('/api/finance/arms', { title_id: titleId, ...opts });
  }

  /** Sponsor a merchant train from a market's counter. */
  financeTrainSponsor(marketId: string, good: string): Promise<FinanceResult> {
    return this.postJSON('/api/finance/train/sponsor', { market_id: marketId, good });
  }

  /** Put men out of the retinue on a train. */
  financeTrainEscort(titleId: string, tripId: string, men: number): Promise<FinanceResult> {
    return this.postJSON('/api/finance/train/escort', { title_id: titleId, trip_id: tripId, men });
  }

  /** Sell a lot of bulk goods at a counter. */
  financeLotSell(structureId: string, itemId: string): Promise<FinanceResult> {
    return this.postJSON('/api/finance/lot/sell', { structure_id: structureId, item_id: itemId });
  }

  /** Queue ONE proposal for the council; kind '' clears it. */
  financeProposal(titleId: string, kind: string, args: Record<string, unknown>): Promise<FinanceResult> {
    return this.postJSON('/api/finance/proposal', { title_id: titleId, kind, args });
  }

  /** The lord's own word on a motion kind — the council's same door. */
  financeDecide(titleId: string, kind: string, args: Record<string, unknown>): Promise<FinanceResult> {
    return this.postJSON('/api/finance/decide', { title_id: titleId, kind, args });
  }

  /** A charter shop's counter (finances M2), optionally scoped to a market stall. */
  tradeShop(structureId: string, opts?: TradeStallRef): Promise<TradeCounter> {
    const qs = new URLSearchParams();
    if (opts?.stallId) qs.set('stall_id', opts.stallId);
    if (opts?.keeperCid) qs.set('keeper_cid', opts.keeperCid);
    const tail = qs.toString() ? `?${qs}` : '';
    return this.getJSON(`/api/trade/shop/${encodeURIComponent(structureId)}${tail}`, 5_000);
  }
  getShop(structureId: string, opts?: TradeStallRef): Promise<TradeCounter> { return this.tradeShop(structureId, opts); }

  tradeBuy(
    structureId: string,
    goodKey: string,
    opts?: TradeStallRef,
  ): Promise<{ ok: boolean; reason?: string; paid_d?: number; paid_s?: string; name?: string; note?: string; garment?: boolean; item_id?: string }> {
    return this.postJSON('/api/trade/buy', {
      structure_id: structureId, good_key: goodKey,
      ...(opts?.stallId ? { stall_id: opts.stallId } : {}),
      ...(opts?.keeperCid ? { keeper_cid: opts.keeperCid } : {}),
    });
  }
  buyGood(structureId: string, goodKey: string, opts?: TradeStallRef) { return this.tradeBuy(structureId, goodKey, opts); }

  /** Made to measure (db/commissions.py). With `quote` the order is only priced and nothing
   *  moves; without it the order is placed and the deposit (half) paid into the till. */
  tradeCommission(structureId: string, spec: CommissionSpec, quote: boolean): Promise<CommissionAnswer> {
    return this.postJSON('/api/trade/commission', { structure_id: structureId, spec, quote }, 20_000);
  }

  /** Collect a ready order at its counter: the second half is paid, the piece is his. */
  tradeCollect(structureId: string, orderId: string): Promise<{ ok: boolean; reason?: string; item_id?: string; paid?: number; paid_s?: string; name?: string }> {
    return this.postJSON('/api/trade/collect', { structure_id: structureId, order_id: orderId }, 20_000);
  }

  /** Cancel a stalled or open shop commission and reclaim its deposit. */
  cancelCommission(commId: string): Promise<{ ok: boolean; refunded?: number; reason?: string; narration?: string }> {
    return this.postJSON(`/api/commissions/${encodeURIComponent(commId)}/cancel`, {}, 20_000);
  }

  tradeSell(
    structureId: string,
    itemId: string,
    opts?: TradeStallRef,
  ): Promise<{ ok: boolean; reason?: string; paid_d?: number; paid_s?: string; note?: string }> {
    return this.postJSON('/api/trade/sell', {
      structure_id: structureId, item_id: itemId,
      ...(opts?.stallId ? { stall_id: opts.stallId } : {}),
      ...(opts?.keeperCid ? { keeper_cid: opts.keeperCid } : {}),
    });
  }
  sellGood(structureId: string, itemId: string, opts?: TradeStallRef) { return this.tradeSell(structureId, itemId, opts); }

  /** Inspect a market stall's weights and measures (lordly right / market_crimes). */
  inspectStallMeasures(structureId: string, stallId: string, keeperCid?: string | null): Promise<InspectMeasuresResult> {
    return this.postJSON('/api/trade/inspect_measures', {
      structure_id: structureId, stall_id: stallId, ...(keeperCid ? { keeper_cid: keeperCid } : {}),
    });
  }

  /** Market Cross notice & wholesale board for a settlement. */
  getMarketBoard(settlementId: string): Promise<MarketBoard> {
    return this.getJSON(`/api/trade/market_board/${encodeURIComponent(settlementId)}`, 10_000);
  }

  /** Stand the taproom a round — coin into goodwill, witnessed (M5). */
  tradeRound(structureId: string): Promise<{
    ok: boolean;
    reason?: string;
    heads?: number;
    cost_s?: string;
    note?: string;
  }> {
    return this.postJSON('/api/trade/round', { structure_id: structureId });
  }

  /** The inn counter's room picker (Living Inn): every bed a guest may rent
   *  tonight at the house's price, free or held, and the purse. */
  venueRooms(structureId: string): Promise<VenueRoomsView> {
    return this.getJSON(`/api/venue/rooms/${encodeURIComponent(structureId)}`, 10_000);
  }

  /** Take a room at the counter until noon, paid to the till. Throws with
   *  `status` (402 purse short, 409 taken, 403 not inside) and `detail`. */
  venueRentRoom(structureId: string, roomName: string, placement?: Record<string, string>): Promise<{
    ok: boolean;
    paid?: number;
    already?: boolean;
    room?: { name: string; id: string | null };
    /** cid -> room, who sleeps where as booked (lodging.place_company). */
    placement?: Record<string, string>;
  }> {
    return this.postJSON('/api/venue/room', {
      structure_id: structureId, room_name: roomName, ...(placement ? { placement } : {}),
    }, 20_000);
  }

  /** Hazard at a tavern table (Living Inn H): three throws of 2d6 each
   *  against a patron in the lord's own venue room, for a stake in pence.
   *  Always resolves with the game's own envelope — a refusal is
   *  `{ok: false, reason, declined?, max_stake?}` and moved nothing. */
  venueDice(opponentCid: string, stake: number, loaded: boolean): Promise<VenueDiceResult> {
    return this.postJSON('/api/venue/dice', {
      opponent_cid: opponentCid, stake, loaded,
    }, 30_000);
  }

  // ---- player HUD (CK3-style lower bar) --------------------------------

  playerHud(withMap = false): Promise<PlayerHud> {
    return this.getJSON<PlayerHud>(withMap ? '/api/player/hud?map=1' : '/api/player/hud', 30_000).then((p) => feedSky(p, true));
  }

  /** Go on as another ruler of the dead lord's house (Epic A). */
  successionChoose(cid: string): Promise<{ ok: boolean; succession: SuccessionPayload }> {
    return this.postJSON('/api/player/succession/choose', { cid }, 60_000);
  }

  /** An infant heir: the years pass to his second birthday in 30-day chunks (OI-2156). */
  successionGrow(maxDays?: number): Promise<SuccessionGrowResult> {
    return this.postJSON('/api/player/succession/grow', maxDays != null ? { max_days: maxDays } : {}, maxDays != null ? 180_000 : 1_800_000);
  }
  growSuccessionHeir(maxDays?: number): Promise<SuccessionGrowResult> { return this.successionGrow(maxDays); }
  infantCarry(req: InfantCarryRequest): Promise<InfantCarryResult> { return this.postJSON('/api/infant/carry', req, 20_000); }
  infantName(req: { child_id: string; first_name: string; godparent_id?: string }): Promise<{ ok: boolean; name?: string; error?: string }> {
    return this.postJSON('/api/infant/name', req, 20_000);
  }
  getPendingNamings(): Promise<{ ok: boolean; items: PendingNaming[] }> { return this.getJSON('/api/infant/pending_namings', 15_000); }
  infantSetGodparent(childId: string, godparentId: string): Promise<{ ok: boolean; error?: string }> {
    return this.postJSON('/api/infant/godparent', { child_id: childId, godparent_id: godparentId }, 20_000);
  }

  /** Take up the seat: clears the pending succession and frees the clock. */
  successionAck(): Promise<{ ok: boolean }> {
    return this.postJSON('/api/player/succession/ack', {}, 30_000);
  }

  /** After the seat is taken up: meet the new lord's circle and write their
   *  souls now, behind the loading view (the Fast model on offload tiers). */
  successionPrepare(): Promise<SuccessionPrep> {
    return this.postJSON('/api/player/succession/prepare', {}, 30_000);
  }

  successionPrepareStatus(): Promise<SuccessionPrep> {
    return this.getJSON('/api/player/succession/prepare', 10_000);
  }

  /** Stop waiting: what is left is written in the background. */
  successionPrepareSkip(): Promise<SuccessionPrep> {
    return this.postJSON('/api/player/succession/prepare/skip', {}, 30_000);
  }

  /** A dead lord's journal, read from the book in the satchel (Epic A). */
  journalItem(itemId: string): Promise<JournalItemPayload> {
    return this.getJSON(`/api/player/journal/item/${encodeURIComponent(itemId)}`, 30_000);
  }

  playerCircle(group: 'family' | 'council' | 'court' | 'known'): Promise<CirclePayload> {
    return this.getJSON(`/api/player/circle/${group}`, 60_000);
  }

  /** bf1107 D-SERV-4: the ids of the fort roster the lord stands in — the
   *  list a page's fetch is validated against (errand_engine). The Fetch
   *  pickers offer only these. */
  playerFortPresent(): Promise<{ fort: string | null; ids: string[] }> {
    return this.getJSON('/api/player/fort_present', 30_000);
  }

  /** Two generations either side of one soul, masked by what the player knows.
   *
   *  `debug` lifts the mask (the debugDossier toggle): kin the lord does not
   *  know of are drawn anyway, unenriched placeholders included, each flagged
   *  `debug_only`. Without it the call is exactly what it always was — a liege
   *  whose whole line is placeholders draws an EMPTY chart, which is the fog
   *  working and looks like a broken panel. */
  characterTree(cid: string, debug = settings.current.debugDossier): Promise<FamilyTreePayload> {
    const q = debug ? '?debug=1' : '';
    return this.getJSON(`/api/character/${encodeURIComponent(cid)}/tree${q}`, 60_000);
  }

  /** One soul's years, oldest first — the facts, memories and bonds that carry
   *  a date, masked by what the player knows. */
  characterTimeline(cid: string): Promise<TimelinePayload> {
    return this.getJSON(`/api/character/${encodeURIComponent(cid)}/timeline`, 60_000);
  }

  /** A guest noble's standing ask for your company on the road (travel M6). */
  travelInvite(): Promise<{
    invite: { leader: string; name: string; home: string; home_name: string; line: string } | null;
  }> {
    return this.getJSON('/api/travel/invite', 15_000);
  }

  /** Answer the ask: ride along (plans your own dawn trip) or beg off. */
  travelInviteAnswer(accept: boolean): Promise<{ ok?: boolean; accepted: boolean; message: string }> {
    return this.postJSON('/api/travel/invite/answer', { accept });
  }

  /** Errands (travel epic M5): your page fetches a soul to you… */
  errandFetch(
    targetCid: string,
    opts?: { inParley?: boolean },
  ): Promise<{ ok: boolean; message: string; events?: string[]; deeds?: TurnDeed[] }> {
    // in_parley: the order was SPOKEN in an open conversation (the page said
    // "at once, m'lord" and the picker opened on it). The server then lets the
    // page's own parley membership pass the busy check — the talk he is
    // standing in is the thing sending him out of it — and releases him from
    // the box so the errand owns his feet.
    return this.postJSON('/api/errand/fetch', {
      target_cid: targetCid,
      in_parley: opts?.inParley === true,
    });
  }

  /** …or carries one spoken line to them. */
  errandWord(
    targetCid: string,
    line: string,
  ): Promise<{ ok: boolean; message: string; events?: string[] }> {
    return this.postJSON('/api/errand/word', { target_cid: targetCid, line });
  }

  /** The standing (or last) errand — probes and UI both read this. */
  errandState(): Promise<{
    errand: {
      id: string;
      kind: 'fetch' | 'word';
      stage: string;
      outcome: string | null;
      page_name: string;
      target_name: string;
    } | null;
  }> {
    return this.getJSON('/api/errand/state', 10_000);
  }

  /** The valet epic: your page's identity + duty state (menu, planner, HUD). */
  pageState(): Promise<PageStateView> {
    return this.getJSON('/api/page/state', 10_000);
  }

  /** The calendar (calendar epic): `days` days (server caps at 62; default
   *  35) from `fromIso` (default the world's today). A pure read. */
  calendar(fromIso?: string, days?: number): Promise<CalendarPayload> {
    const q = new URLSearchParams();
    if (fromIso) q.set('from', fromIso);
    if (days !== undefined) q.set('days', String(days));
    const s = q.toString();
    return this.getJSON(`/api/calendar${s ? `?${s}` : ''}`, 20_000);
  }

  /** The day's order at the lord's seat for `iso` (default today). Past
   *  days carry only what was held. A pure read. */
  calendarDay(iso?: string): Promise<CalendarDayPayload> {
    return this.getJSON(`/api/calendar/day${iso ? `?date=${encodeURIComponent(iso)}` : ''}`, 20_000);
  }

  /** Appointments (calendar epic P3/P4): where the lord may receive them —
   *  the rooms of the structure he stands in, and the seat town's public
   *  venues. A pure read. */
  appointmentVenues(): Promise<{ venues: AppointmentVenue[] }> {
    return this.getJSON('/api/appointment/venues', 20_000);
  }

  /** The souls he knows who stand within his page's reach. A pure read. */
  appointmentInvitees(): Promise<{ invitees: AppointmentInvitee[] }> {
    return this.getJSON('/api/appointment/invitees', 20_000);
  }

  /** Arrange a meeting: the asks go out at once. A refusal is HTTP 422 with
   *  `detail: {reason, message}` on the thrown error (see appointmentRefusal). */
  /** VISITS (11-05): what a visit with this soul may be — whether he can bid
   *  them come or ask to go, the earliest day each allows, the purposes that fit. */
  visitsOptions(cid: string, here = false): Promise<VisitOptions> {
    return this.getJSON(`/api/visits/options?cid=${encodeURIComponent(cid)}${here ? '&here=true' : ''}`, 20_000);
  }

  /** FACE TO FACE (11-05): bid a soul standing with him to come (`invite`) or ask
   *  to go to them (`ask`); no letter - they answer at once. */
  visitsProposeHere(mode: 'invite' | 'ask', body: VisitProposalBody): Promise<VisitHereResult> {
    return this.postJSON(`/api/visits/${mode}_here`, body, 30_000);
  }

  /** The lord bids `cid` come to him (`invite`) or asks to come to them (`ask`);
   *  the letter he wrote carries it. A refusal comes back as ok:false + reason. */
  visitsPropose(mode: 'invite' | 'ask', body: VisitProposalBody): Promise<VisitProposalResult> {
    return this.postJSON(`/api/visits/${mode}`, body, 30_000);
  }

  /** The visits he knows of (fogged server-side). */
  visitsMine(): Promise<{ today: number; visits: VisitMine[] }> {
    return this.getJSON('/api/visits/mine', 20_000);
  }

  /** What a guest and their train would cost him a day and in all (D3), and
   *  whether his larder and purse can bear it ('' | 'larder' | 'purse' | 'both'). */
  visitsCost(cid: string, stayDays: number): Promise<{ warn: '' | 'larder' | 'purse' | 'both'; can_bear: boolean }> {
    return this.getJSON(`/api/visits/cost?cid=${encodeURIComponent(cid)}&stay_days=${stayDays}`, 20_000);
  }

  /** THE STAY (visits P4): the guests under his roof now, with any ask of theirs
   *  and, on their leaving day, the farewell. */
  visitsStays(): Promise<{ today: number; stays: VisitStay[] }> {
    return this.getJSON('/api/visits/stays', 20_000);
  }

  /** Unbidden parties held at his gate (only while he is under the roof). */
  visitsGate(): Promise<{ today: number; gate: VisitGateParty[] }> {
    return this.getJSON('/api/visits/gate', 20_000);
  }

  /** Ask a guest to stay longer / to leave sooner: the guest answers (their own
   *  line when their mind spoke, else '' and the outcome in narration). */
  visitsExtend(id: string, days: number): Promise<VisitStayAnswer> {
    return this.postJSON(`/api/visits/${encodeURIComponent(id)}/extend`, { days }, 60_000);
  }

  visitsShorten(id: string, days: number, reason: string): Promise<VisitStayAnswer> {
    return this.postJSON(`/api/visits/${encodeURIComponent(id)}/shorten`, { days, reason }, 60_000);
  }

  /** His answer to a guest who asked to stay on or to go early. */
  visitsGuestAsk(id: string, yes: boolean): Promise<VisitStayAnswer> {
    return this.postJSON(`/api/visits/${encodeURIComponent(id)}/guest_ask_answer`, { answer: yes ? 'yes' : 'no' }, 30_000);
  }

  visitsFarewell(id: string): Promise<{ ok: boolean; narration?: string; code?: string }> {
    return this.postJSON(`/api/visits/${encodeURIComponent(id)}/farewell`, {}, 30_000);
  }

  visitsRideWith(id: string): Promise<{ ok: boolean; message?: string; planned?: boolean; code?: string }> {
    return this.postJSON(`/api/visits/${encodeURIComponent(id)}/ride_with`, {}, 30_000);
  }

  visitsLetIn(id: string): Promise<{ ok: boolean; narration?: string; code?: string }> {
    return this.postJSON(`/api/visits/${encodeURIComponent(id)}/let_in`, {}, 30_000);
  }

  visitsBar(id: string): Promise<{ ok: boolean; narration?: string; code?: string }> {
    return this.postJSON(`/api/visits/${encodeURIComponent(id)}/bar`, {}, 30_000);
  }

  appointmentCreate(body: AppointmentCreateBody): Promise<AppointmentCreated> {
    return this.postJSON('/api/appointment/create', body, 30_000);
  }

  /** The lord's appointments from two days ago onward. */
  appointmentList(): Promise<{ appointments: AppointmentView[] }> {
    return this.getJSON('/api/appointment/list', 20_000);
  }

  /** Call a meeting off (any live state); an issued call lifts its orders. */
  appointmentCancel(id: string): Promise<AppointmentView> {
    return this.postJSON('/api/appointment/cancel', { id }, 20_000);
  }

  /** Give your page leave till the morrow — reminders fall silent, the shadow lifts. */
  pageDismiss(): Promise<PageCmdResult> {
    return this.postJSON('/api/page/dismiss', {}, 30_000);
  }

  /** Post your page: hold this room, or step without the door, until bidden back. */
  pageWait(where: 'here' | 'without'): Promise<PageCmdResult> {
    return this.postJSON('/api/page/wait', { where }, 30_000);
  }

  /** Back to heel: clears leave and any fixed post. */
  pageAttend(): Promise<PageCmdResult> {
    return this.postJSON('/api/page/attend', {}, 30_000);
  }

  /** The HUD's Call button (user 11-08): the page comes on his own feet -
   *  at once from earshot, else sent for. Never a teleport. 409 reasons:
   *  page_busy | page_asleep | page_away. */
  pageCall(): Promise<PageCmdResult> {
    return this.postJSON('/api/page/call', {}, 30_000);
  }

  playerRealms(): Promise<{ realms: RealmRow[] }> {
    return this.getJSON('/api/player/realms', 60_000);
  }

  /** The new-game chronicle — LLM-narrated, generated once per world. The long
   *  timeout covers first-time generation on the warm-but-idle llama server. */
  playerIntro(refresh = false): Promise<IntroPayload> {
    return this.getJSON(`/api/player/intro${refresh ? '?refresh=1' : ''}`, 300_000);
  }

  /** Readiness status of the background spotlight memory generation pass. */
  introReady(): Promise<{ started: boolean; total: number; done: number; finished: boolean }> {
    return this.getJSON('/api/player/intro/ready', 10_000);
  }

  /** Richer LLM narration for one spotlight character, generated as the player
   *  reads. Empty body means "keep the grounded template already on the slide".
   *  `aspect` picks which portrait (a kin-officer holds one kin slide since 10-22);
   *  'self' is the lord's own "You" page. */
  playerIntroSpotlight(
    cid: string,
    aspect: 'kin' | 'council' | 'self' | 'bond' = 'kin',
  ): Promise<{ body: string; pending?: boolean; failed?: boolean }> {
    return this.getJSON(
      `/api/player/intro/spotlight/${encodeURIComponent(cid)}?aspect=${aspect}`,
      120_000,
    );
  }

  /** Every spotlight narration written SO FAR. Never waits: the server writes
   *  them in the background in slide order, so the slideshow polls this and
   *  fills each slide the moment its prose lands. Keys are "cid|aspect";
   *  `pending` are still being written, `failed` came back empty (keep the
   *  grounded template). */
  playerIntroSpotlights(): Promise<{
    bodies: Record<string, string>;
    pending?: string[];
    failed?: string[];
  }> {
    return this.getJSON('/api/player/intro/spotlights', 30_000);
  }

  /** The slideshow has its slides loaded: the server may now strike the opening day's
   *  accounts in the background (it fought the slides for the database when it ran
   *  alongside their loading - bug 20261125-180309). Idempotent. */
  playerIntroReady(): Promise<{ ok: boolean; status?: string }> {
    return this.postJSON('/api/player/intro/slides-loaded', {}, 15_000);
  }

  /** Where the opening day's strike stands: "done", "running"/"started" (wait), "busy" (stop
   *  waiting - a Span or a failure; the first pulse is the fallback). Starts it if nothing has. */
  playerIntroOpening(): Promise<{ status: string }> {
    return this.getJSON('/api/player/intro/opening', 15_000);
  }

  playerJournal(): Promise<{ entries: JournalEntry[] }> {
    return this.getJSON('/api/player/journal', 30_000);
  }

  /** Everything you've actually heard or seen, with source chains. */
  playerRumours(): Promise<{ rumors: RumourEntry[] }> {
    return this.getJSON('/api/player/rumors', 30_000);
  }

  /** The wars of the realm, spoken in sentences — never numbers (war epic M1). */
  warOverview(): Promise<WarOverview> {
    return this.getJSON('/api/war/overview', 15_000);
  }

  /** Zero-omniscience war map overlay: known county statuses and age-stamped sightings. */
  warMap(): Promise<WarMapPayload> {
    return this.getJSON('/api/war/map', 15_000);
  }

  /** Pay the player's own ransom from personal purse or county treasury. */
  payRansom(source: 'personal' | 'treasury'): Promise<{ ok: boolean; message?: string; reason?: string }> {
    return this.postJSON('/api/war/pay_ransom', { source });
  }

  /** Siege camp / raid action (send_herald | order_storm | send_supplies | lift_siege | bribe_gate | raid_supply_carts). */
  warCampAction(action: CampActionId, warId?: string): Promise<{ ok: boolean; message?: string; reason?: string }> {
    return this.postJSON('/api/war/camp_action', warId ? { action, war_id: warId } : { action });
  }

  /** Answer the live summons: answer_call | send_banners | beg_off | refuse
   *  (M5); mercy_on | mercy_off flips the M6 death-mercy preference; M9
   *  statecraft rides the optional params: declare {cb, def_top},
   *  sue_for_peace/capitulate {war_id}, ransom_demand/set_free {cid},
   *  pay_own_ransom. */
  warAct(
    action: string,
    params?: { cb?: string; def_top?: string; war_id?: string; cid?: string },
  ): Promise<{ ok: boolean; reason?: string; lines?: string[] }> {
    return this.postJSON('/api/war/act', { action, ...(params ?? {}) });
  }

  /** The witnessed field (war epic M6): phase, banner line, the one chip. */
  warField(): Promise<WarFieldState> {
    return this.getJSON('/api/war/field', 15_000);
  }

  /** An act in the field scene — mechanics decide server-side; the reply is
   *  the next scene block. Generous timeout: the oration may be performed. */
  warFieldAct(action: string, words?: string): Promise<WarFieldActResult> {
    return this.postJSON('/api/war/field/act', { action, words: words ?? null }, 300_000);
  }

  /** The leaguer at the player's own walls (war epic M8) — the WarBar's
   *  second lane; same payload shape as the field. */
  warLeaguer(): Promise<WarFieldState> {
    return this.getJSON('/api/war/leaguer', 15_000);
  }

  /** An act at the besieged walls (M8) — canned content, quick replies. */
  warLeaguerAct(action: string, words?: string): Promise<WarFieldActResult> {
    return this.postJSON('/api/war/leaguer/act', { action, words: words ?? null }, 60_000);
  }

  // Wave 3: Playable Hunts & Tournaments (OI-2615, OI-4677)
  huntState(): Promise<HuntState> { return this.getJSON('/api/hunts/state', 15_000); }
  huntOptions(siteId = '', fortId = ''): Promise<HuntOptions> {
    const q = new URLSearchParams(); if (siteId) q.set('site_id', siteId); if (fortId) q.set('fort_id', fortId);
    return this.getJSON(`/api/hunts/options${q.toString() ? `?${q}` : ''}`, 15_000);
  }
  huntStart(body: { mode: 'local' | 'grand'; site_id?: string; fort_id?: string; companion_cids?: string[]; day_ord?: number; guest_ids?: string[] }): Promise<HuntStartResult> { return this.postJSON('/api/hunts/start', body, 30_000); }
  huntAct(action: string, words?: string): Promise<WarFieldActResult> { return this.postJSON('/api/hunts/act', { action, words: words ?? '' }, 60_000); }
  huntSlipAway(partnerCid: string): Promise<HuntSlipAwayResult> { return this.postJSON('/api/hunts/slip_away', { partner_cid: partnerCid }, 30_000); }
  tourneyState(): Promise<TourneyState> { return this.getJSON('/api/tournaments/state', 15_000); }
  tourneyOptions(): Promise<TourneyOptions> { return this.getJSON('/api/tournaments/options', 15_000); }
  tourneyProclaim(body: { tier: string; day_ord: number; guest_ids?: string[]; prize_d?: number }): Promise<TourneyProclaimResult> { return this.postJSON('/api/tournaments/proclaim', body, 30_000); }
  tourneyEnter(tourneyId: string): Promise<TourneyActionResult> { return this.postJSON('/api/tournaments/enter', { tourney_id: tourneyId }, 30_000); }
  tourneyInviteAnswer(tourneyId: string, accept: boolean): Promise<TourneyActionResult> { return this.postJSON('/api/tournaments/invite_answer', { tourney_id: tourneyId, accept }, 30_000); }
  tourneyAct(action: string, words?: string): Promise<WarFieldActResult> { return this.postJSON('/api/tournaments/act', { action, words: words ?? '' }, 60_000); }
  tourneyBestowFavour(contenderCid: string, tourneyId = ''): Promise<TourneyActionResult> { return this.postJSON('/api/tournaments/favour', { contender_cid: contenderCid, ...(tourneyId ? { tourney_id: tourneyId } : {}) }, 30_000); }
  tourneyPlaceWager(opponentCid: string, pickCid: string, stakeD: number, tourneyId = ''): Promise<TourneyActionResult> { return this.postJSON('/api/tournaments/wager', { opponent_cid: opponentCid, pick_cid: pickCid, stake_d: stakeD, ...(tourneyId ? { tourney_id: tourneyId } : {}) }, 30_000); }
  gatheringGuests(): Promise<{ guests?: GatheringGuestRow[]; items?: GatheringGuestRow[] } | GatheringGuestRow[]> { return this.getJSON('/api/knights/guests', 15_000); }
  gatheringLead(guestIds: string[]): Promise<{ earliest_day_ord?: number; min_lead_days?: number }> { return this.getJSON(`/api/knights/lead?guest_ids=${encodeURIComponent(guestIds.join(','))}`, 15_000); }

  /** Knock at a door (doors epic WP5). One soul beyond decides: open it,
   *  answer through it, or keep silent. Open and through_door begin a
   *  parley with that soul (their first word: parleyInterject({opener})). */
  knock(roomId: string): Promise<KnockResult> {
    return this.postJSON('/api/door/knock', { room_id: roomId }, 120_000);
  }

  /** Answer the knock pending at the lord's door: he opens it himself
   *  ('answer'), his page does ('page'), or it is left ('ignore'). */
  answerDoorKnock(id: string, choice: 'answer' | 'page' | 'ignore'): Promise<DoorKnockAnswer> {
    return this.postJSON('/api/door/knock/answer', { id, choice }, 60_000);
  }

  /** THE HALL'S RECEPTION (court arrivals): read-only, for the room he stands in. */
  arrivalsState(roomId: string): Promise<ArrivalsState> {
    return this.getJSON(`/api/arrivals/state?room_id=${encodeURIComponent(roomId)}`, 15_000);
  }

  /** He stepped into a great hall: the herald cries whoever waits uncried
   *  (his own hall), or cries HIM (a host's hall). Returns the same state. */
  arrivalsHall(roomId: string): Promise<ArrivalsState & { cried_player?: boolean; cried_visitors?: string[] }> {
    return this.postJSON('/api/arrivals/hall', { room_id: roomId }, 30_000);
  }

  /** "Receive them": the visitor is called before the dais and the audience opens. */
  arrivalsReceive(arrivalId: string): Promise<ArrivalReceived> {
    return this.postJSON('/api/arrivals/receive', { arrival_id: arrivalId }, 60_000);
  }

  /** "Leave to the steward". */
  arrivalsDelegate(arrivalId: string): Promise<{ ok: boolean; arrival_id: string; visitor_cid: string; opinion_delta: number }> {
    return this.postJSON('/api/arrivals/delegate', { arrival_id: arrivalId }, 30_000);
  }

  /** His ring (W2c): every key he carries. */
  keyRing(): Promise<{ keys: { key_id: string; label: string; live?: boolean; issuer?: string; room_name?: string; inn?: string }[] }> {
    return this.getJSON('/api/keys/ring', 10_000);
  }

  /** The keys to HIS doors that `cid` carries (what he may ask back). */
  keysHeld(cid: string): Promise<{ keys: { key_id: string; label: string }[] }> {
    return this.getJSON(`/api/keys/held?cid=${encodeURIComponent(cid)}`, 10_000);
  }

  /** Hand a key from his ring to a soul in the room. */
  giveKey(keyId: string, to: string): Promise<{ ok: boolean; label?: string; gift?: boolean; reason?: string }> {
    return this.postJSON('/api/keys/give', { key_id: keyId, to }, 20_000);
  }

  /** Ask for a key back: a servant hands it over; anyone else answers in the talk (token). */
  demandKey(keyId: string, holder: string): Promise<{
    ok: boolean; handed?: boolean; label?: string; offer?: boolean; token?: ComposedToken; reason?: string;
  }> {
    return this.postJSON('/api/keys/demand', { key_id: keyId, holder }, 20_000);
  }

  /** Refit a lock of his own keep: every older key to it goes dead (W2c). */
  changeLock(roomId: string): Promise<{ ok: boolean; reason?: string; paid?: number }> {
    return this.postJSON('/api/keys/change_lock', { room_id: roomId }, 20_000);
  }

  /** Ask a locked door (keys review fixes): fresh holds_key, the ring-gone line, a lock he may change. */
  tryDoor(a: string, b: string): Promise<{ ring_gone: string | null; holds_key: boolean;
                                            can_change_lock: boolean; lock_room_id?: string | null }> {
    return this.postJSON('/api/keys/try_door', { a, b }, 15_000);
  }

  /** Give an inn key back to its house before setting out. */
  returnKey(keyId: string): Promise<{ ok: boolean; label?: string; reason?: string }> {
    return this.postJSON('/api/keys/return', { key_id: keyId }, 20_000);
  }

  /** The town hall's open offer (W7): the head who met him today, not yet taken. */
  /** The town head's welcome opens a talk server-side (PLAN_opener N1); then
   *  his first word is asked (openerInActiveParley). */
  townWelcomeOpen(head: string): Promise<{ opener_turn: boolean; roster?: RosterMember[] }> {
    return this.postJSON('/api/arrivals/town_hall/open', { head }, 15_000);
  }

  townHallOffer(): Promise<{ offer: { settlement_id: string; head: string; label: string; kind?: 'town_hall' | 'reeve_house'; welcome_pending?: boolean } | null }> {
    return this.getJSON('/api/arrivals/town_hall', 10_000);
  }

  /** "Accept the hall's hospitality": the guest chamber tonight, the supper at seven. */
  acceptTownHall(settlementId: string): Promise<{ ok: boolean; structure_id?: string; offer?: string; supper_laid?: boolean }> {
    return this.postJSON('/api/arrivals/town_hall', { settlement_id: settlementId }, 30_000);
  }

  /** Seekers lodged at his court whom he has heard of (seekers epic). */
  playerSeekers(): Promise<{ seekers: SeekerAtCourt[] }> {
    return this.getJSON('/api/player/seekers', 15_000);
  }

  /** "Refuse service": the seeker asks guest-right instead (his plea is model-written). */
  refuseSeeker(cid: string): Promise<{ ok: boolean; name?: string; plea?: string; narration?: string }> {
    return this.postJSON('/api/player/seekers/refuse', { cid }, 120_000);
  }

  /** "Grant guest-right" (grant) / "Turn out" (!grant). */
  answerSeekerGuestRight(cid: string, grant: boolean): Promise<{ ok: boolean; granted?: boolean; narration?: string }> {
    return this.postJSON('/api/player/seekers/guest-right', { cid, grant }, 60_000);
  }

  /** The lord's own hand on the door he is talking through (WP5). */
  doorParleyOpen(): Promise<{
    ok: boolean;
    already?: boolean;
    narration: string | null;
    door: { to_room_id: string; to_room_name: string; status: DoorWord; bolted_by_you?: boolean; also?: { to_room_id: string; status: DoorWord; bolted_by_you?: boolean }[] } | null;
    door_parley: DoorParleyState | null;
  }> {
    return this.postJSON('/api/door/parley/open', {}, 60_000);
  }

  /** Bid the soul waiting at his open door come in (inbound door talk). */
  doorParleyBidEnter(): Promise<{
    ok: boolean;
    narration: string;
    entered_cid: string;
    door_parley: DoorParleyState | null;
    roster?: RosterMember[];
  }> {
    return this.postJSON('/api/door/parley/bid_enter', {}, 60_000);
  }

  /** Pick up an item lying in your room (evidence becomes proof in hand).
   *  `witnessed` is true when a bystander SAW the taking — expect a scene. */
  takeItem(itemId: string): Promise<{ status: string; item_id: string; name: string; narration: string; witnessed?: boolean; caught?: EntryEvent | null }> {
    return this.postJSON('/api/item/take', { item_id: itemId }, 30_000);
  }

  /** The post: names you can put on a letter (KNOWS_NAME-gated). */
  /** fromStand: the letter carries an order or a matter's answer, which rides from the keep he
   *  stands in as a guest (post_api._stand_place), so its ride times are reckoned from there. */
  letterRecipients(fromStand = false): Promise<{
    /** travel_days: whole days until it is in their hands (0 = today's post); null = no road. */
    recipients: { cid: string; name: string; hint: string; role: string; travel_days?: number | null }[];
  }> {
    return this.getJSON(fromStand ? '/api/letter/recipients?from_stand=1' : '/api/letter/recipients', 30_000);
  }

  /** Seal a letter; it queues at the local post nook. */
  sendLetter(
    recipientCid: string,
    body: string,
    intent: string,
    greeting = '',
    closing = '',
    deedIds: string[] = [],
    /** Match contracts the letter tells its recipient of (deed reactions P3:
     *  post_api.SendRequest.contract_ids, checked by contracts.letter_ok). */
    contractIds: string[] = [],
    /** C8: the letter sells what he knows of this soul (plot_betray.
     *  attach_player_betray_offer), at this price or the formula's. */
    betrayOffer: { target_cid: string; price_d?: number } | null = null,
    /** bf1104 WP-A: matters answered in this letter (all to its recipient, at most 5). */
    matters: Array<{ matter_id: string; verb: string; choice?: string | null; args?: Record<string, unknown> }> = [],
    /** ORDERS TRAVEL: justice orders it carries to their officer (OrderByLetter.order each). */
    orders: Array<{ key: string; kind: string; args: Record<string, string> }> = [],
  ): Promise<{
    status: string;
    letter_id: string;
    narration: string;
    /** The body as it was truly set down (edited when his hand was not his). */
    body?: string;
    edited?: boolean;
    matter_results?: Array<{ matter_id: string; ok: boolean; reason?: string; lines?: string[] }>;
  }> {
    return this.postJSON(
      '/api/letter/send',
      {
        recipient_cid: recipientCid, body, intent, greeting, closing, deed_ids: deedIds, contract_ids: contractIds,
        ...(betrayOffer ? { betray_offer: betrayOffer } : {}),
        ...(matters.length ? { matters } : {}),
        ...(orders.length ? { orders } : {}),
      },
      30_000,
    );
  }

  /** bf1104 WP-A: the open matters whose answer must go to `cid` (not already on the road). */
  lettersMattersFor(cid: string): Promise<{ matters: LetterMatterRow[] }> {
    return this.getJSON(`/api/letters/matters_for/${encodeURIComponent(cid)}`, 20_000);
  }

  /** The Letters window's one payload (realm statecraft 1.6): threads by
   *  correspondent, the answers awaiting him, his letters on the road. */
  lettersBook(opts?: { scope?: 'desk' | 'satchel'; deskId?: string }): Promise<LettersBook> {
    const q = new URLSearchParams();
    if (opts?.scope) q.set('scope', opts.scope);
    if (opts?.deskId) q.set('desk_id', opts.deskId);
    const qs = q.toString();
    return this.getJSON(`/api/letters/book${qs ? `?${qs}` : ''}`, 30_000);
  }

  /** bf1104 (report 20261103-233438): the lord's next appointment, council sitting or moot -
   *  for 'Wait until half an hour before'. `minute` is the engagement itself (absolute). */
  nextEngagement(): Promise<{ minute: number; label: string; kind: string; minutes_until: number } | null> {
    return this.getJSON('/api/calendar/next_engagement', 4_000);
  }

  /** The statecraft dispatcher (statecraft_api.act) — {ok, reason?, lines}.
   *  `answer` settles a pending instrument (or the war summons). */
  /** Scarcity v2.6/v2.10: the feast menu (all four tiers quoted). */
  feastOptions(occasion = 'feast'): Promise<FeastOptions> {
    return this.getJSON(`/api/feasts/options?occasion=${encodeURIComponent(occasion)}`, 15_000);
  }

  feastHold(tier: string, occasion: string, confirmDearth = false, guestCid = ''): Promise<FeastResult> {
    return this.postJSON('/api/feasts/hold', { tier, occasion, confirm_dearth: confirmDearth, guest_cid: guestCid || null });
  }

  weddingTerms(): Promise<{ ok: boolean; terms: WeddingTerm[]; tiers: string[] }> {
    return this.getJSON('/api/wedding/terms', 15_000);
  }

  weddingTier(aCid: string, bCid: string, tier: string): Promise<FeastResult> {
    return this.postJSON('/api/wedding/tier', { a_cid: aCid, b_cid: bCid, tier });
  }

  endowOptions(): Promise<{ ok: boolean; kinds: EndowKind[]; chest_d: number; given_year?: number | null }> {
    return this.getJSON('/api/endowments/options', 15_000);
  }

  endowGive(kind: string): Promise<FeastResult> {
    return this.postJSON('/api/endowments/give', { kind });
  }

  statecraftAct(body: StatecraftActBody): Promise<StatecraftResult> {
    return this.postJSON('/api/statecraft/act', body, 60_000);
  }

  // ---- THE SPAN (plans/the-span.md; backend/span_api.py + db/span_engine.py) ----

  /** The Span book's data: lengths, slots per length, the wake defaults, a
   *  refusal (why no span may open now), an open span to resume, the lord's
   *  pursuit menu (server order), the "while you are away" ledger and the
   *  closed spans' summaries (`history`, newest last). */
  spanIntent(): Promise<SpanIntent> {
    return this.getJSON('/api/span/intent', 60_000);
  }

  /** Open a span: `slots` are {pursuit, target} or null for an empty slot;
   *  `wakes` the six switches. Opening rolls the household's picks (a few
   *  seconds when the dialogue model is up). */
  spanBegin(
    days: number,
    slots: (SpanSlotPick | null)[],
    wakes: Record<SpanWakeKey, boolean>,
  ): Promise<SpanBeginResult> {
    return this.postJSON('/api/span/begin', { days, slots, wakes }, 120_000);
  }

  /** bf1105 (user 11-04): the book is open - the household begins deciding what they
   *  will set themselves to, so the thinking happens while the lord chooses. Call again
   *  when the days change (the prompt names the span's dates); Go adopts the batch. */
  spanPrepare(days: number): Promise<{ ok: boolean; status?: string; token?: string; reason?: string }> {
    return this.postJSON('/api/span/prepare', { days }, 60_000);
  }

  /** bf1105: the lord's answer to one who spent the span on him (once; a second is refused). */
  spanTowardAnswer(key: string, choice: string): Promise<{ ok: boolean; ask?: import('./BackendAPI').SpanTowardAsk; reason?: string }> {
    return this.postJSON('/api/span/toward_answer', { key, choice }, 30_000);
  }

  /** The book closed without Go: the household's prepared choices are thrown away. */
  spanCancelPrepare(): Promise<{ ok: boolean; cancelled?: number }> {
    return this.postJSON('/api/span/cancel_prepare', {}, 30_000);
  }

  /** ONE day of the open span (every 30th day the server reopens the world,
   *  which takes a while). */
  spanStep(): Promise<SpanStepResult> {
    return this.postJSON<SpanStepResult>('/api/span/step', {}, 300_000).then((p) => feedSky(p, true));
  }

  /** Resume after a wake the lord may wave away. */
  spanCarryOn(): Promise<SpanCarryResult> {
    return this.postJSON('/api/span/carry_on', {}, 60_000);
  }

  /** End the open span at the current day (Stop here / Attend to it); the
   *  Chronicle is written for the days that passed. */
  spanStop(): Promise<SpanStopResult> {
    return this.postJSON('/api/span/stop', {}, 120_000);
  }

  /** A span's Chronicle by id (the open span's so far, or a closed one's). */
  spanChronicle(id: string): Promise<SpanChronicleResult> {
    return this.getJSON(`/api/span/chronicle/${encodeURIComponent(id)}`, 30_000);
  }

  /** Hire and fire (realm statecraft 2.5): the souls who may take a seat
   *  (council_engine.appoint_candidates), read through the dispatcher. */
  councilCandidates(seat: string): Promise<CouncilCandidates> {
    return this.postJSON('/api/statecraft/act', { action: 'appoint_candidates', seat }, 30_000);
  }

  /** Realm Statecraft wave 3: the forms' reads through the dispatcher. */
  matchCandidates(targetTid?: string | null): Promise<MatchCandidates> {
    return this.postJSON('/api/statecraft/act', { action: 'match_candidates', target_tid: targetTid ?? undefined }, 30_000);
  }

  matchOdds(body: StatecraftActBody): Promise<StatecraftResult & { word?: string; pair_ok?: boolean; reason?: string }> {
    return this.postJSON('/api/statecraft/act', { ...body, action: 'match_odds' }, 30_000);
  }

  allianceTerms(allyTid: string, via?: string): Promise<AllianceTerms> {
    return this.postJSON('/api/statecraft/act', { action: 'alliance_terms', ally_tid: allyTid, via }, 30_000);
  }

  warningTerms(targetTid: string): Promise<WarningTerms> {
    return this.postJSON('/api/statecraft/act', { action: 'warning_terms', target_tid: targetTid }, 30_000);
  }

  sendWarning(targetTid: string, via: 'letter' | 'envoy' | 'present' = 'letter', note = ''): Promise<StatecraftResult & { id?: string; msg?: string; warning_out?: WarningOut | null }> {
    return this.postJSON('/api/statecraft/act', { action: 'send_warning', target_tid: targetTid, via, note }, 30_000);
  }

  callOptions(): Promise<CallOptions> {
    return this.postJSON('/api/statecraft/act', { action: 'call_options' }, 30_000);
  }

  kinMatch(cid: string): Promise<KinMatch> {
    return this.postJSON('/api/statecraft/act', { action: 'kin_match', cid }, 20_000);
  }

  /** The lord's pending answers (diplomacy.pending_for), each with its terms. */
  statecraftPending(): Promise<{ pending: PendingAnswer[] }> {
    return this.getJSON('/api/statecraft/pending', 20_000);
  }

  /** The Rulers window's realm tree (rulers_api.build_index): every title once,
   *  names and relations only — never a figure. */
  rulersIndex(): Promise<RulersIndex> {
    return this.getJSON('/api/rulers/index', 30_000);
  }

  /** One ruler's sheet. `ident` is a TitleNode id OR a County / Duchy /
   *  Kingdom LocationNode id (a map click); the server resolves it. Its
   *  fields grow by the lord's knowledge tier — read them by PRESENCE. */
  /** `rank` (a map click in a political mode): the server walks the clicked
   *  county's DE FACTO chain up to the first title of that rank. */
  rulerSheet(ident: string, rank?: 'county' | 'duchy' | 'kingdom'): Promise<RulerSheet> {
    const q = rank ? `?rank=${rank}` : '';
    return this.getJSON(`/api/rulers/${encodeURIComponent(ident)}${q}`, 30_000);
  }

  /** The Council window (officer_missions.council_book). */
  councilBook(): Promise<CouncilBook> {
    return this.getJSON('/api/council/book', 30_000);
  }

  /** The docket (matters epic, db/matters.view): every open matter, the
   *  agenda in order, when the council next sits. */
  matters(): Promise<MattersView> {
    return this.getJSON('/api/matters', 30_000);
  }

  /** One verb on one matter (table | untable | reorder | defer | undefer |
   *  decree | answer | hear | delegate), re-validated server-side. */
  mattersAct(body: { matter_id: string; verb: string; args?: Record<string, unknown> }): Promise<MatterActResult> {
    return this.postJSON('/api/matters/act', body, 120_000);
  }

  /** The Prisoners window (dungeon.view). */
  dungeonView(): Promise<DungeonView> {
    return this.getJSON('/api/dungeon', 30_000);
  }

  /** A fate, the cell chip, `search` (cid = the escape id) or `council`
   *  (arg = the fate, arg2 = its argument). military_act's envelope. */
  dungeonAct(body: { cid: string; fate: string; arg?: string | null; arg2?: string | null }): Promise<StatecraftResult> {
    return this.postJSON('/api/dungeon/act', body, 120_000);
  }

  /** Parole excess commoner war captives to relieve cell overcrowding. */
  dungeonParoleOverflow(): Promise<{
    ok: boolean; released: number; names: string[]; capacity?: DungeonCapacity; line: string; why_not?: string;
  }> {
    return this.postJSON('/api/dungeon/parole_overflow', {}, 60_000);
  }

  /** Toggle close guard on a house-arrest captive. */
  dungeonToggleGuard(cid: string): Promise<{
    ok: boolean; guarded: boolean; guard_upkeep_d: number; line: string; why_not?: string;
  }> {
    return this.postJSON('/api/dungeon/toggle_guard', { cid }, 30_000);
  }

  /** Player-as-prisoner living-cell action (cry_out | bribe_letter | bribe_escape). */
  dungeonCaptiveAct(body: {
    action: 'cry_out' | 'bribe_letter' | 'bribe_escape'; target_cid?: string; deed_id?: string;
  }): Promise<{
    ok: boolean; action: string; escaped: boolean; outcome: string; line: string; why_not?: string;
  }> {
    return this.postJSON('/api/dungeon/captive_act', body, 60_000);
  }

  /** The lord's writing desk (2026-10-19): at his own seat his mail lies there. */
  lettersDesk(): Promise<{ room_id: string | null; on_desk: number; unread: number; carried_count?: number; carry_cap?: number }> {
    return this.getJSON('/api/letters/desk', 30_000);
  }

  /** Take every letter lying on his desk into his hand (he must stand there). */
  gatherDesk(opts?: { deskId?: string; letterIds?: string[] }): Promise<{
    ok: boolean; reason?: string; message?: string; gathered: string[]; count: number;
    partial?: boolean; left_on_desk?: number; carried?: number; cap?: number;
  }> {
    const body: Record<string, unknown> = {};
    if (opts?.deskId) body.desk_id = opts.deskId;
    if (opts?.letterIds) body.letter_ids = opts.letterIds;
    return this.postJSON('/api/letters/gather_desk', body, 30_000);
  }

  storeDesk(letterIds: string[], deskId?: string, folder?: string): Promise<{
    ok: boolean; reason?: string; desk_id?: string; stored: string[]; count: number; carried: number; cap: number; message?: string;
  }> {
    return this.postJSON('/api/letters/store_desk', { letter_ids: letterIds, ...(deskId ? { desk_id: deskId } : {}), ...(folder ? { folder } : {}) }, 30_000);
  }

  takeFromDesk(letterId: string, deskId?: string): Promise<{
    ok: boolean; reason?: string; message?: string; letter_id?: string; carried?: number; cap?: number;
  }> {
    return this.postJSON('/api/letters/take_from_desk', { letter_id: letterId, ...(deskId ? { desk_id: deskId } : {}) }, 30_000);
  }

  organizeLetters(letterIds: string[], folder: string): Promise<{ ok: boolean; folder: string; count: number }> {
    return this.postJSON('/api/letters/organize', { letter_ids: letterIds, folder }, 30_000);
  }

  /** Read a letter you hold or stand before (snooped letters read too). */
  readLetter(id: string, deskId?: string): Promise<{
    id: string;
    body: string;
    sender: string;
    recipient: string;
    signed: boolean;
    intent: string;
    state: string;
    returned: boolean;
    yours: boolean;
    date: string;
    greeting?: string;
    closing?: string;
    written_at?: string;
    form?: LetterForm | null;
    body_is_form?: boolean;
    made_known?: string[];
    /** C5: a read plot invitation's answer cards. */
    plot_invites?: PlotInviteCard[];
    /** C7: a blackmail demand's card / an answer's terms (absent otherwise). */
    blackmail?: LetterBlackmailView;
    /** C8: a traitor's offer of secrets for coin (absent otherwise). */
    betray_offer?: LetterBetrayOffer;
    /** The writer's house arms, for the wax: a signed letter (or his own)
     *  whose writer he can name. Absent otherwise. */
    sender_arms?: import('../ui/heraldry/index').ArmsSpec;
    /** bf1104 WP-A: the open matters this letter brings before the lord (a petition, an
     *  officer's business) - answered by letter from here. */
    matters?: LetterMatterRow[];
    /** bf1104 WP-A: on the lord's own letter, the answers it carries. */
    matter_answers?: LetterMatterAnswer[];
    /** bf1105: how the reader took the lord's own letter. */
    felt?: import('./BackendAPI').LetterFelt;
    felt_line?: string;
    felt_tone?: 'good' | 'bad' | 'none';
  }> {
    const q = deskId ? `?desk_id=${encodeURIComponent(deskId)}` : '';
    return this.getJSON(`/api/letter/${encodeURIComponent(id)}${q}`, 30_000);
  }

  /** A context-gated verb: mechanics decide, the AI performs the outcome. */
  dramaAct(verb: string, npcId: string, eventId: string): Promise<ChatTurnPayload> {
    return this.postJSON('/api/drama/act', { verb, npc_id: npcId, event_id: eventId }, 300_000);
  }

  /** Knowledge-masked deep card — what the PLAYER knows about someone.
   *
   *  Under the debugDossier toggle the mask comes OFF entirely: every fact
   *  reads as learned, the kin section opens and names stop being masked to
   *  shapes. The toggle is read here so every caller gets it.
   *
   *  `via: 'scene'` (doors review 2026-09-28): the page is asked for from a
   *  BODY or a SPEAKER — a click on a figure, the parley rail's card, the NPC
   *  menu. The server then refuses (409, "Too dark to make them out") while
   *  that soul is unidentified to him. Paths that start from a NAME he
   *  already knows (the house panel, the ledger, a dossier's own kin links)
   *  pass no `via`, and the page opens from memory. */
  dossier(cid: string, opts: { via?: 'scene' } = {}): Promise<DossierPayload> {
    const params: string[] = [];
    if (settings.current.debugDossier) params.push('debug=1');
    if (opts.via) params.push(`via=${opts.via}`);
    const q = params.length ? `?${params.join('&')}` : '';
    return this.getJSON(`/api/character/${encodeURIComponent(cid)}/dossier${q}`, 30_000);
  }

  /** Mark/unmark a favourite (★). The player's private ledger note — its one
   *  mechanical tooth is the idle league's priority boost. */
  setStar(cid: string, on: boolean): Promise<{ id: string; starred: boolean }> {
    return this.postJSON(`/api/character/${encodeURIComponent(cid)}/star`, { on }, 30_000);
  }

  /** Ask the clergy a favour (religion epic M10): bless, absolve,
   *  legitimize (arg = the child's id), adopt_law, divorce, annul, convert…
   *  A refusal is `ok: false` with the reason, not an HTTP error. */
  petition(kind: string, arg?: string): Promise<{ ok: boolean; reason?: string; [k: string]: unknown }> {
    return this.postJSON('/api/player/faith/petition', { kind, arg: arg ?? null }, 30_000);
  }

  /** The faith acts the lord may take on his own word (marriage under strain
   *  P4/P6, db/marriage_player.py): profess a secret faith openly; make his
   *  public faith his realm's. Each `ok` false carries the reason. */
  faithSelfActs(): Promise<FaithSelfActs> {
    return this.getJSON('/api/player/faith/self_acts', 15_000);
  }

  /** Conversion V1 (db/faith_policy.py): the faith policy of every county the lord holds. */
  faithPolicies(): Promise<{ counties: FaithPolicyRow[] }> {
    return this.getJSON('/api/faith_policy', 15_000);
  }

  /** Set a held county's faith policy; `ok:false` carries the reason. */
  setFaithPolicy(titleId: string, policy: FaithPolicyKind): Promise<{ ok: boolean; reason?: string; policy?: string; shock?: boolean }> {
    return this.postJSON('/api/faith_policy', { title_id: titleId, policy }, 30_000);
  }

  /** Conversion O1: found a chapel of the lord's faith in a county he holds whose folk keep another. */
  foundChapel(titleId: string): Promise<{ ok: boolean; reason?: string; lines?: string[] }> {
    return this.postJSON('/api/faith_chapel', { title_id: titleId }, 30_000);
  }

  /** Conversion O3: seize the church's holdings in every county the atheist lord can. */
  seizeChurch(): Promise<{ ok: boolean; reason?: string; lines?: string[]; coin?: number }> {
    return this.postJSON('/api/player/faith/seize_church', {}, 30_000);
  }

  /** Take one of those acts: 'faith' (profess openly) or 'realm'. */
  declareFaith(which: 'faith' | 'realm' | 'people'): Promise<{ ok: boolean; reason?: string; lines?: string[]; [k: string]: unknown }> {
    return this.postJSON('/api/player/faith/declare', { which }, 30_000);
  }

  /** DEV ONLY — the full unmasked graph record (behind the debug toggle).
   *  Generous timeout: on a long-lived world this walks every rel table. */
  debugDump(cid: string): Promise<DebugDump> {
    return this.getJSON(`/api/character/${encodeURIComponent(cid)}/debug_dump`, 60_000);
  }

  /** Walk somewhere NEAR: the same place, or a short walk, done in this one call
   *  (clock spent, player placed). Anything farther is a journey — a 409 whose
   *  detail.reason is 'too_far' (see isTooFarToWalk), with nothing moved: the
   *  caller opens the route planner aimed at the place. */
  playerTravel(targetId: string, mode = 'foot', sallyConfirm = false): Promise<PlayerTravelResult> {
    // (PLAN_SALLY) `sallyConfirm`: the lord's yes to the sally port's odds (the server rolls only with it)
    return this.postJSON('/api/player/travel', { target_id: targetId, mode, ...(sallyConfirm ? { sally_confirm: true } : {}) }, 60_000);
  }

  /** ONE soul's believed whereabouts WITH the likely room — what a circle row's
   *  GO TO asks for at click time (the lists carry only the building line). */
  playerWhereabouts(cid: string): Promise<{
    location: { text: string; nav: HudNav } | null;
    kind: 'habit' | 'last_seen' | null;
  }> {
    return this.getJSON(`/api/player/whereabouts/${encodeURIComponent(cid)}`, 10_000);
  }

  /** Would playerTravel walk there now, and in how many minutes? Moves nothing. */
  playerWalk(targetId: string, mode = 'foot'): Promise<PlayerWalkPeek> {
    return this.getJSON(`/api/player/walk/${encodeURIComponent(targetId)}?mode=${encodeURIComponent(mode)}`, 10_000);
  }

  // ---- trip planning at the solar's map table (travel epic) ----------

  travelOptions(): Promise<TravelOptions> {
    return this.getJSON('/api/travel/plan/options', 30_000);
  }

  travelPreview(body: TravelPlanBody): Promise<TravelPreview> {
    return this.postJSON('/api/travel/plan/preview', body, 60_000);
  }

  travelConfirm(body: TravelPlanBody): Promise<TravelConfirmResult> {
    return this.postJSON('/api/travel/plan/confirm', body, 60_000);
  }

  /** The standing plan (if any), whether the player may set out NOW, and —
   *  while he stands at the muster at its hour — who he is still waiting on. */
  travelPending(): Promise<TravelPendingState> {
    return this.getJSON('/api/travel/pending', 15_000);
  }

  travelPendingCancel(): Promise<{ ok: boolean; refunded: number }> {
    return this.postJSON('/api/travel/pending/cancel', {}, 15_000);
  }

  /** At the muster, at the hour: the plan becomes a live journey.
   *  `leaveMissing` is the muster panel's "Ride without them": only the souls
   *  standing at the muster ride; the rest are dropped from the party. */
  travelSetOut(opts?: { leaveMissing?: boolean; sallyConfirm?: boolean }): Promise<TravelSetOutResult> {
    return this.postJSON('/api/travel/set_out', {
      leave_missing: opts?.leaveMissing === true, ...(opts?.sallyConfirm ? { sally_confirm: true } : {}) }, 30_000);
  }

  /** THE JOURNEY IS THE LOADING SCREEN (Living Towns): raise the town or
   *  village at (or above) `nodeId` if nobody has built it yet — the charter
   *  build the seat county got at world birth. A village is about a second, a
   *  town ten, a city a minute and a half IN ALL: each call does about three
   *  seconds of it, and the caller asks again until `done` (`left` buildings
   *  still want their people; `busy` = the server's build lock was held, ask
   *  again). A place already built (or a keep, a mine, an inn) answers `done`
   *  at once. `ok: false` = the build failed and will not be retried. Never
   *  call it while the world ticks. */
  raiseAhead(nodeId: string, opts?: { charterOnly?: boolean }): Promise<{
    ok: boolean; built: boolean; done: boolean; busy: boolean; left: number;
    structures: number; settlement_id: string; seconds: number;
    /** The charter stands (buildings laid); the people may still be to come. */
    charter?: boolean;
    /** A lone castle's estate is being planned (busy until it stands). */
    estate?: boolean;
  }> {
    // Five minutes: a city's FIRST step (its streets drawn and every building laid in one
    // write) measured 45-63 s on the dev machine (bench 2026-11-10); 90 s left a slower PC or a
    // larger city timing out, and then the ride would not start.
    // `charterOnly`: lay the buildings and stop before the people (the journey bar's first step).
    const q = opts?.charterOnly ? '?charter_only=true' : '';
    return this.postJSON(`/api/world/raise/${encodeURIComponent(nodeId)}${q}`, {}, 300_000);
  }

  travelStatus(): Promise<{ journey: TravelJourney | null; weather?: WeatherNow }> {
    return this.getJSON<{ journey: TravelJourney | null; weather?: WeatherNow }>('/api/travel/status', 15_000).then((p) => feedSky(p, true));
  }

  /** Evening vignette data: where the party halts, who sits at the fire. */
  travelStop(): Promise<TravelStopInfo> {
    return this.getJSON('/api/travel/stop', 60_000);
  }

  /** Retire for the night; the party rides on at dawn. `innSupper` buys the
   *  house's supper (priced by its grade and county); the beds were booked
   *  and paid on arrival. */
  travelContinue(innSupper = false, sallyConfirm = false): Promise<{ ok: boolean; notes: string[]; provisions: number; journey: TravelJourney | null; parley_closed?: boolean } & JourneyDoorCaught> {
    return this.postJSON('/api/travel/continue', { inn_supper: innSupper, ...(sallyConfirm ? { sally_confirm: true } : {}) }, 30_000);
  }

  /** Change tonight's lodging at the inn: a dearer one costs the difference, a
   *  cheaper one is refunded it out of the house's till. 409 (detail.message)
   *  when the house or the purse cannot make the change. */
  travelLodging(lodging: LodgingKey): Promise<{ ok: boolean; message: string; diff: number; lodging: TravelVignetteLodging | null }> {
    return this.postJSON('/api/travel/lodging', { lodging }, 30_000);
  }

  /** "Just arrive": stops resolve themselves from here on. */
  travelAutopilot(on = true, sallyConfirm = false): Promise<{ ok: boolean; auto: boolean;
    /** At a halt: the halt's scene torn down as the party rides on, its talk closed there (as
     *  /api/travel/continue's; the backend's half is w2+3 review carbon-C27). */
    parley_closed?: boolean } & JourneyDoorCaught> {
    return this.postJSON('/api/travel/autopilot', { on, ...(sallyConfirm ? { sally_confirm: true } : {}) }, 30_000);
  }

  /** The road event currently holding the party, with its choices. */
  travelEvent(): Promise<{ event: TravelEventInfo }> {
    return this.getJSON('/api/travel/event', 30_000);
  }

  /** Ride & talk: seat the riding party in the column room (or dismount). */
  travelColumn(on = true, toll = false): Promise<TravelColumnInfo> {
    return this.postJSON('/api/travel/column', { on, toll }, 30_000);
  }

  /** "Hand over the toll" inside the keeper parley (Atlas phase 4c): one
   *  charge, one credit to the county, one beat in the transcript. */
  travelTollHandOver(): Promise<TollHandOverResult> {
    return this.postJSON('/api/travel/toll/hand_over', {}, 30_000);
  }

  /** Face what waits: apply a choice, settle its costs, ride on. */
  travelEventResolve(choice: string): Promise<TravelEventOutcome> {
    return this.postJSON('/api/travel/event/resolve', { choice }, 30_000);
  }

  /** Edit route (2026-09-23): the planner's preview in AMEND mode — the road
   *  from tonight's halt, weighed against the party and sacks already riding. */
  travelAmendPreview(body: TravelAmendBody): Promise<TravelPreview> {
    return this.postJSON('/api/travel/plan/amend/preview', body, 60_000);
  }

  /** Edit route opens on this: the road the halted party is already on, in
   *  the preview's shape (`amend.current`, no plan token). */
  travelAmendCurrent(): Promise<TravelPreview> {
    return this.getJSON('/api/travel/plan/amend/current', 30_000);
  }

  /** Edit route: take the new road from tonight's halt — no muster, no new
   *  guards, nothing charged; the party rides it from dawn. */
  travelAmend(body: TravelAmendBody): Promise<TravelAmendResult> {
    return this.postJSON('/api/travel/plan/amend', body, 60_000);
  }

  /** The live journey as the world map draws it. Pass the last `rev` back as
   *  `since` and an unchanged road comes back without its path and legs. */
  travelRoute(since?: string | null): Promise<{ route: TravelLiveRoute | null }> {
    const q = since ? `?since=${encodeURIComponent(since)}` : '';
    return this.getJSON(`/api/travel/live_route${q}`, 15_000);
  }

  /** Current LLM performance mode: saved choice, what's running, and detected VRAM. */
  getPerfMode(): Promise<{
    saved: string;
    active: string;
    vram: { total_gb: number; free_gb: number } | null;
    options: string[];
    tiers?: { id: string; label: string }[];
    model?: string;
    models?: { id: string; label: string; available: boolean }[];
    boot?: { status: 'booting' | 'ready' | 'failed' | string; reason: string | null };
    gpu_backend?: string;
    gpu_backends?: { id: string; available: boolean }[];
    /** Who answers for the model: local llama-server, or a cloud provider through
     *  cloud_bridge.py ('unconfigured' = the API-only build before a key is set). */
    llm?: LlmProviderId | 'unconfigured';
    provider?: LlmProviderId | 'unconfigured';
    local_available?: boolean;
    local_runtime_available?: boolean;
    custom_gguf?: string;
    configured?: boolean;
    cloud_model?: string | null;
  }> {
    return this.getJSON('/api/perf-mode', 6_000);
  }

  // ---- dialogue-model providers (Settings > Model; docs/api_providers_plan.md §12) ----

  /** Everything the Model tab shows: the provider, the model lists, key hints. */
  llmState(): Promise<LlmState> {
    return this.getJSON('/api/llm/state', 8_000);
  }

  /** Store a provider's key (the backend keeps it; only a hint ever comes back). */
  setLlmKey(provider: LlmCloudId, key: string): Promise<{ ok: boolean; key_hint: string }> {
    return this.postJSON('/api/llm/key', { provider, key }, 10_000);
  }

  /** One tiny real call to the provider: does this key (or the stored one) work? */
  checkLlmKey(provider: LlmCloudId, model: string, key?: string, reasoningEffort?: string | null): Promise<LlmCheck> {
    // A reasoning-only model (a custom NanoGPT id) fails a check asked without its effort.
    return this.postJSON('/api/llm/key-check', {
      provider, model, ...(key ? { key } : {}), ...(reasoningEffort ? { reasoning_effort: reasoningEffort } : {}),
    }, 30_000);
  }

  /** Look a custom NanoGPT model id up in NanoGPT's live list. */
  lookupNanoModel(id: string): Promise<{ ok: boolean; row?: LlmModelRow; message?: string }> {
    return this.getJSON(`/api/llm/nanogpt/model?id=${encodeURIComponent(id)}`, 20_000);
  }

  /** Apply a provider/model choice. A provider change restarts the realm. */
  applyLlm(provider: LlmProviderId, model: string): Promise<{ restart: boolean }> {
    return this.postJSON('/api/llm/apply', { provider, model }, 120_000);
  }

  /** Open a guide link in the player's own browser (allowlisted hosts only). */
  openGuideUrl(url: string): Promise<{ ok: boolean }> {
    return this.postJSON('/api/llm/open-url', { url }, 10_000);
  }

  /** The cloud bridge's live status: the last upstream error and the session's cost. */
  llmStatus(): Promise<LlmStatus> {
    return this.getJSON('/api/llm/status', 5_000);
  }

  /** NanoGPT: may the painter spend the player's balance (~1 cent a portrait)? Off unless chosen. */
  setPaidPortraits(on: boolean): Promise<{ ok: boolean; on: boolean }> {
    return this.postJSON('/api/llm/paid-portraits', { on }, 10_000);
  }

  /** NanoGPT subscription usage (portraits left today), or subscribed:false. */
  llmSubUsage(): Promise<{ subscribed: boolean; images_left: number | null; recommended_mode?: string }> {
    return this.getJSON('/api/llm/sub-usage', 15_000);
  }

  /** Curated Hugging Face local model download & custom local .gguf controls. */
  startModelDownload(modelId: string): Promise<{ ok: boolean; download: ModelDownloadStatus }> {
    return this.postJSON('/api/llm/download', { model_id: modelId }, 15_000);
  }
  cancelModelDownload(): Promise<{ ok: boolean; download: ModelDownloadStatus }> {
    return this.postJSON('/api/llm/download/cancel', {}, 10_000);
  }
  modelDownloadStatus(): Promise<{ download: ModelDownloadStatus; local_available: boolean; local_models: LocalModelInfo[] }> {
    return this.getJSON('/api/llm/download/status', 8_000);
  }
  setCustomGguf(path: string): Promise<{ ok: boolean; custom_gguf: string; local_available: boolean; available_ggufs: LocalGgufFile[]; was_active?: boolean }> {
    return this.postJSON('/api/llm/custom-gguf', { path }, 30_000);
  }

  /** Graphics card: 'cuda' (NVIDIA) or 'vulkan' (AMD/other). The backend
   *  relaunches llama-server on the other build — and back again if it fails. */
  setGpuBackend(backend: string): Promise<{ gpu_backend?: string; saved: string; active: string }> {
    return this.postJSON('/api/gpu-backend', { backend }, 1_200_000);
  }

  /** Intimate scenes: 'fade' (fade to black, the default) or 'play'. */
  intimacyMode: IntimacyMode = SOVEREIGN_DIST
    ? 'fade'
    : (typeof localStorage !== 'undefined' && localStorage.getItem('intimate_scenes') === 'play' ? 'play' : 'fade');

  getIntimacyMode(): Promise<{ saved: IntimacyMode; options: IntimacyMode[] }> {
    if (SOVEREIGN_DIST) {
      if (typeof localStorage !== 'undefined') {
        try {
          localStorage.setItem('intimate_scenes', 'fade');
        } catch {}
      }
      this.intimacyMode = 'fade';
      return Promise.resolve({ saved: 'fade', options: ['fade'] });
    }
    return this.getJSON('/api/intimacy-mode', 6_000).then((s: any) => {
      if (s?.saved && typeof localStorage !== 'undefined') {
        try {
          localStorage.setItem('intimate_scenes', s.saved);
        } catch {}
      }
      this.intimacyMode = s?.saved === 'play' ? 'play' : 'fade';
      return s;
    });
  }

  setIntimacyMode(mode: IntimacyMode): Promise<{ saved: IntimacyMode; options: IntimacyMode[] }> {
    const targetMode: IntimacyMode = SOVEREIGN_DIST ? 'fade' : mode;
    if (typeof localStorage !== 'undefined') {
      try {
        localStorage.setItem('intimate_scenes', targetMode);
      } catch {}
    }
    this.intimacyMode = targetMode;
    return this.postJSON('/api/intimacy-mode', { mode: targetMode }, 10_000).then((s: any) => {
      if (SOVEREIGN_DIST) {
        this.intimacyMode = 'fade';
        return { saved: 'fade', options: ['fade'] };
      }
      if (s?.saved && typeof localStorage !== 'undefined') {
        try {
          localStorage.setItem('intimate_scenes', s.saved);
        } catch {}
      }
      this.intimacyMode = s?.saved === 'play' ? 'play' : 'fade';
      return s;
    });
  }

  /** Set the performance mode; the backend relaunches llama-server (~30-60s). */
  setPerfMode(mode: string): Promise<{ saved: string; requested: string; active: string }> {
    return this.postJSON('/api/perf-mode', { mode }, 180_000);
  }

  /** Set the dialogue model; the backend relaunches llama-server (~30-60s). */
  setDialogueModel(model: string): Promise<{ saved: string; requested: string; active: string; model?: string }> {
    return this.postJSON('/api/dialogue-model', { model }, 180_000);
  }

  /**
   * Streaming variant of chat(): POSTs to /api/chat/stream and reads the SSE body,
   * calling onDelta(text) for each spoken-word chunk as it generates (hidden
   * [brackets]/*narration* already stripped server-side), then resolves with the
   * full turn payload (the 'done' event, identical shape to chat()).
   */
  async chatStream(
    message: string,
    whisper: boolean,
    toNpc: string | null,
    onDelta: (text: string) => void,
    onAct?: (act: PlayerActPayload) => void,
    intent?: ChatIntent | null,
    /** The world stepped for your own words, BEFORE the reply is generated —
     *  so the room can stir as the first characters reach the sheet. */
    onWorld?: (w: {
      date: string;
      time: string;
      minutes: number;
      moved: number;
      events?: string[];
      refresh?: boolean;
    }) => void,
    /** Who is about to speak — emitted the moment the bid round resolves,
     *  BEFORE the first delta, so the bubble can open over the right head
     *  instead of a guess. Name arrives already masked by the server. */
    onSpeaker?: (s: { id: string; name: string }) => void,
    /** Composed [tokens] riding beside the words (the composer epic): a
     *  clicked chair is THAT chair. */
    tokens?: ComposedToken[] | null,
    /** The lord's body rewrote his own line before the room heard it (drunk,
     *  exhausted, starving, frayed). Fires BEFORE the reply generates, so the
     *  box can correct its own echo a whole turn early. `original` is what he
     *  typed — kept for the transcript's hover. */
    onEdit?: (e: { line: string; original: string }) => void,
    /** Whom this line is FOR (deed channel A3c): a cid, "all", or null (a
     *  one-on-one — today's behaviour exactly). */
    addressee?: string | null,
    /** Pre-LLM player-token outcomes (walk_self, walk_together, accepted take/deeds,
     *  body_state) emitted immediately before the NPC reply generates (#17, #20). */
    onPreTurn?: (p: PreTurnPayload) => void,
  ): Promise<ChatTurnPayload> {
    await this.pinForTalk();
    let done: ChatTurnPayload | null = null;
    let errored: string | null = null;
    await this.readSSE(
      '/api/chat/stream',
      {
        message,
        whisper_toggle: whisper,
        to_npc: toNpc ?? null,
        intent: intent ?? null,
        tokens: tokens && tokens.length ? tokens : null,
        addressee: addressee ?? null,
      },
      (ev, data) => {
        if (ev === 'delta') onDelta(JSON.parse(data) as string);
        else if (ev === 'act') {
          try {
            onAct?.(JSON.parse(data) as PlayerActPayload);
          } catch { /* a malformed act event must never kill the stream */ }
        } else if (ev === 'edit') {
          try {
            onEdit?.(JSON.parse(data) as { line: string; original: string });
          } catch { /* a malformed edit event must never kill the stream */ }
        } else if (ev === 'world') {
          try {
            onWorld?.(JSON.parse(data));
          } catch { /* a malformed world event must never kill the stream */ }
        } else if (ev === 'speaker') {
          try {
            onSpeaker?.(JSON.parse(data) as { id: string; name: string });
          } catch { /* a malformed speaker event must never kill the stream */ }
        } else if (ev === 'pre_turn') {
          try {
            onPreTurn?.(JSON.parse(data) as PreTurnPayload);
          } catch { /* a malformed pre_turn event must never kill the stream */ }
        } else if (ev === 'done') done = JSON.parse(data) as ChatTurnPayload;
        else if (ev === 'error')
          errored = (JSON.parse(data) as { detail?: string }).detail ?? 'stream error';
      },
    );
    if (errored) throw new Error(errored);
    if (!done) throw new Error('/api/chat/stream ended without a done event');
    // The turn failed upstream (a cloud model: bad key, empty balance...): tell
    // the quiet notice at once rather than at its next poll (LlmNotice.ts).
    const llmErr = (done as { llm_error?: { seq: number; reason: string } }).llm_error;
    if (llmErr?.reason) window.dispatchEvent(new CustomEvent('sovereign:llm-error', { detail: llmErr }));
    return done;
  }

  private async readSSE(
    path: string,
    body: unknown,
    onEvent: (ev: string, data: string) => void,
  ): Promise<void> {
    const res = await fetch(`${this.base}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!res.ok || !res.body) throw new Error(`POST ${path} → HTTP ${res.status}`);
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    for (;;) {
      const { value, done: rdDone } = await reader.read();
      if (rdDone) break;
      buf += dec.decode(value, { stream: true });
      let idx: number;
      while ((idx = buf.indexOf('\n\n')) >= 0) {
        const chunk = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        let ev = 'message';
        let data = '';
        for (const line of chunk.split('\n')) {
          if (line.startsWith('event:')) ev = line.slice(6).trim();
          else if (line.startsWith('data:')) data += line.slice(5).trim();
        }
        if (data) onEvent(ev, data);
      }
    }
  }
}

export interface PreTurnPayload {
  walk_self?: NonNullable<ChatTurnPayload['turn']>['walk_self'];
  walk_together?: NonNullable<ChatTurnPayload['turn']>['walk_together'];
  deeds?: TurnDeed[] | null;
  verdicts?: ActVerdict[] | null;
  body_state?: BodyState | null;
  pose_engaged?: NonNullable<ChatTurnPayload['turn']>['pose_engaged'];
  pose_broken?: NonNullable<ChatTurnPayload['turn']>['pose_broken'];
  player_emote?: ChatTurnPayload['player_emote'];
  player_contact?: ChatTurnPayload['player_contact'];
  lead_started?: NonNullable<ChatTurnPayload['turn']>['lead_started'];
}

export interface ParleyInterjectResult {
  spoke: boolean;
  ended?: boolean;
  carried_order_pending?: boolean;
  is_whispering?: boolean;
  turn?: ChatTurnPayload['turn'];
  roster?: RosterMember[];
  roster_events?: RosterEvent[];
  lead_request?: { cid: string; name: string; answers_request?: boolean } | null;
  goto?: { room_id: string; room_name: string } | null;
  fetch_prompt?: { cid: string; name: string; who: string } | null;
  deeds?: TurnDeed[] | null;
  door_parley?: DoorParleyState | null;
  settled?: boolean;
  llm_error?: { seq: number; reason: string; message?: string } | null;
  retryable?: boolean;
  retry_opener?: string;
  act?: PlayerActPayload | null;
  verdicts?: ActVerdict[] | null;
  fade?: ChatTurnPayload['fade'];
  fade_choice?: ChatTurnPayload['fade_choice'];
  current_date?: string;
  current_time?: string;
  world?: { events?: string[] } | null;
}

// ---- trip planning (the solar's map table) ---------------------------

export interface TravelCompanionOption {
  id: string;
  name: string;
  role: string;
  kin: boolean;
  is_placeholder: boolean;
}

/** A household knight who may ride with the lord (travel_api._seat_knights:
 *  free in the hall and not away at war; the road home lists the knights who
 *  rode out). Knights do NOT count against the companion cap. `martial` is
 *  the raw skill (0..20) — never shown; the planner words it as a band.
 *  The road home's rows carry no `martial`. */
export interface TravelKnightOption {
  id: string;
  cid: string;
  name: string;
  role: string;
  /** 'hall' at the seat; 'with_lord' on the road home. */
  duty: string;
  martial?: number;
  /** The martial FEELING band, worded by the server (skills.skill_word). */
  band?: string;
  band_label?: string;
  is_noble?: boolean;
  kin: boolean;
  is_placeholder: boolean;
}

export interface TravelOptions {
  at_seat: boolean;
  seat: { id: string; name: string } | null;
  gold: number;
  tier: number;
  modes: ('foot' | 'horse' | 'carriage')[];
  /** `knights` is how many knights are free to ride (not a cap on companions). */
  caps: { guards: number; guards_title: number; companions: number; knights?: number; carriages: number };
  guards_available: number;
  companions: TravelCompanionOption[];
  /** The seat's free household knights — a list of their own. */
  knights?: TravelKnightOption[];
  /** The party that rode OUT with you and still stands at your side —
   *  echoed so the road home preticks the same souls (ids). */
  last_party?: { companions: string[]; knights?: string[]; guards: string[] } | null;
  larder_free_days: number;
  on_the_road: boolean;
  /** A journey planned but not yet ridden — one at a time. */
  pending_trip?: {
    to_name: string | null;
    depart_at: number;
    muster: { node: string; name: string; kind: string };
  } | null;
  /** Why mounted travel is currently blocked (no horse, stabled away, lame). */
  mount_blocked_reason?: string;
  /** Owned/hired mounts selectable in the route planner. */
  mounts?: HorseLook[];
  /** Selected or default mount item id. */
  horse_id?: string;
  /** Active/default mount metadata. */
  horse?: HorseLook | null;
  /** Horses stabled in the player's current town, available for inline collect & ride. */
  stabled_here?: (HorseLook & { collect_cost_d?: number; sid?: string })[];
  /** Spare owned mounts automatically assigned to named companions for this party. */
  spare_mounts_assigned?: Array<{ horse_name: string; rider_name: string }>;
}

/** Fastest roads; bend around lawless counties (banditry mechanic); or
 *  ride around the toll houses ("Spare the purse", Atlas epic). */
export type TravelRoutePref = 'fastest' | 'safest' | 'thrifty';

export interface TravelPlanBody {
  target_id: string;
  /** The sally port (PLAN_SALLY): his yes to slipping out of a besieged place on foot. */
  sally_confirm?: boolean;
  mode: 'foot' | 'horse' | 'carriage';
  /** Fastest roads, or bend around lawless counties (banditry mechanic). */
  route_pref?: TravelRoutePref;
  companions: string[];
  /** Household knights who ride (cids from TravelOptions.knights); apart
   *  from the companion cap. */
  knights?: string[];
  guards: number;
  provision_days: number;
  /** Per-night stop picks (alternative ids), indexed by night; null = auto. */
  stops?: (string | null)[];
  /** One optional "by way of…" waypoint the road must bend through. */
  via?: string | null;
  /** When the party rides: at once, at first light, or at dusk. */
  depart?: 'asap' | 'dawn' | 'dusk';
  /** Kept under wraps: only those riding know the road is planned. */
  secret?: boolean;
  /** Specific owned/hired mount item id chosen for this journey. */
  horse_id?: string;
  /** Collect the selected stabled horse in the current town when confirming. */
  collect_stabled?: boolean;
  plan_token?: string;
}

/** How a party beds down at an inn (backend db/lodging.py LODGINGS). */
export type LodgingKey = 'loft' | 'lord_private' | 'all_private' | 'best';

/** The booking the arrival made, as the stop carries it (`stop.lodged`):
 *  what was taken, what it cost, and where the party lay. */
export interface TravelLodged {
  structure_id: string | null;
  sign_name?: string | null;
  kind?: string | null;
  requested?: LodgingKey | null;
  applied?: LodgingKey | null;
  label?: string | null;
  /** Pence paid to the house's till on arrival. */
  paid: number;
  rooms: string[];
  /** 'beds' = booked rooms; 'taproom' = the purse could not meet a bed; 'camp' = no inn. */
  slept: 'beds' | 'taproom' | 'camp';
  notes?: string[];
}

export interface TravelStop {
  type: 'inn' | 'settlement' | 'camp' | 'arrive';
  poi_id?: string;
  name?: string;
  /** A night halt at sea (sea_lanes.itinerary): read this, not the name. */
  sea?: boolean;
  detour_min?: number;
  /** Overworld point, for drawing the night on the map. */
  x?: number;
  y?: number;
  /** An inn or settlement night: how the party beds down (default lord_private). */
  lodging?: LodgingKey;
  /** Set on arrival once the beds are booked and paid. */
  lodged?: TravelLodged;
}

/** One lodging a house offers a party, priced for that party. */
export interface LodgingOption {
  key: LodgingKey;
  label: string;
  /** Pence for the whole party. */
  price: number;
  /** False when the house cannot give it tonight (no free chamber, no best room). */
  available: boolean;
  rooms: number;
  loft_heads: number;
  /** Vignette only: the price as a CHANGE (option price less what is paid). */
  diff?: number;
  /** Vignette only: this is the lodging now booked. */
  current?: boolean;
}

/** The planner's view of one inn night (backend db/lodging.stop_view). */
export interface TravelNightLodging {
  /** The inn's structure; null until its building is raised (a settlement's
   *  inn is raised when the plan is CONFIRMED, never in a preview). */
  structure_id: string | null;
  built: boolean;
  sign_name: string | null;
  kind: string;
  grade: string;
  grade_label: string;
  /** What the plan asks for, and what the house would actually give. */
  choice: LodgingKey;
  applied: LodgingKey;
  options: LodgingOption[];
  rooms_free: number;
  rooms_total: number;
  best_room: boolean;
  best_free: boolean;
  /** Pence: the chosen lodging for the party, the supper a head, the supper for all, both. */
  beds: number;
  supper_each: number;
  supper: number;
  total: number;
}

/** Beds + suppers + tolls against the purse the packing leaves. */
export interface TravelTripCost {
  beds: number;
  suppers: number;
  tolls: number;
  total: number;
  purse: number;
  provisions: number;
  short_by: number;
}

export interface TravelStopAlternative {
  id: string;
  /** 'arrive' is only ever a ride-hard pick: the gate lies just past the day. */
  type: 'inn' | 'settlement' | 'camp' | 'arrive';
  name: string;
  minute: number;
  detour_min: number;
  /** Overworld point, for drawing the choice on the map. */
  x?: number;
  y?: number;
  /** Ride hard: past the day's usual halt (travel_model RIDE HARD). */
  hard?: boolean;
  /** Riding minutes past the usual halt, for a hard pick. */
  extra_min?: number;
}

export interface TravelLeg {
  leg: number;
  road: string;
  minutes: number;
  /** Arc-length fractions of the full path — for drawing leg progress. */
  f0?: number;
  f1?: number;
  /** County road-law along the leg (0-100); null on pre-banditry worlds. */
  banditry?: number | null;
  stop: TravelStop;
  alternatives?: TravelStopAlternative[];
  choice?: string | null;
  /** Ridden hard: this day pushes on past its usual halt. */
  hard?: boolean;
  /** Riding minutes past the usual halt (0 when not ridden hard). */
  hard_min?: number;
  /** The night's inn — lodging options priced for the party. Null at a camp. */
  lodging?: TravelNightLodging | null;
}

export interface TravelBorder {
  minute: number;
  to_name: string | null;
  stance: RealmStance;
  /** Overworld crossing point, for a stance-tinted map marker. */
  x?: number;
  y?: number;
}

/** A toll bar on the planned road (db/tolls.py): a pass gate, a bridge or a
 *  King's Road march. `own`: the leader's own toll house, which waves him
 *  through free. */
export interface TravelToll {
  id?: string | null;
  name: string;
  kind: 'pass' | 'bridge' | 'road';
  per_head: number;
  own: boolean;
  county?: string | null;
  minute: number;
  x?: number;
  y?: number;
}

export interface TravelPreview {
  ok: boolean;
  trivial?: boolean;
  minutes?: number;
  message?: string;
  /** `within`: a house destination's parent settlement — the drawn line
   *  stops at the settlement; the label carries the last yards. */
  target?: { id: string; name: string; x?: number; y?: number; within?: string | null };
  mode?: string;
  party_size?: number;
  eta?: { riding_minutes: number; wall_minutes: number; days: number; arrive_date: string; arrive_time: string };
  /** The road itself, downsampled — overworld [x, y] polyline to draw. */
  path?: [number, number][];
  via?: string | null;
  route_pref?: TravelRoutePref;
  legs?: TravelLeg[];
  borders?: TravelBorder[];
  /** The toll bars on this road, in riding order. */
  tolls?: TravelToll[];
  /** The road's inn nights and tolls against the purse (short_by > 0 = short). */
  trip_cost?: TravelTripCost | null;
  provisions?: { needed: number; cap: number; packed: number; cost_gold: number; free_days: number };
  caps?: { guards: number };
  warnings?: string[];
  errors?: string[];
  mount_blocked_reason?: string;
  horse_id?: string;
  horse?: HorseLook | null;
  stabled_here?: (HorseLook & { collect_cost_d?: number; sid?: string })[];
  collect_stabled?: boolean;
  /** Spare owned mounts automatically assigned to named companions in this preview. */
  spare_mounts_assigned?: Array<{ horse_name: string; rider_name: string }>;
  plan_token?: string;
  /** (PLAN_SALLY) Out of a besieged place: the band (never a number), the fort, where the back way comes out. */
  sally?: import('../ui/sally').SallyView;
  /** Set on an AMEND preview: where tonight's halt is, and the road-graph
   *  place the new road starts from (a camp's is the nearest road node). */
  amend?: {
    halt: { type: TravelStop['type']; name?: string | null };
    origin: { id: string; name: string };
    /** Tonight is day N of the journey; the days ahead are N + leg. */
    day?: number;
    /** The road the party is already on (nothing to take). */
    current?: boolean;
    /** The journey's own "by way of", named. */
    via_name?: string | null;
  } | null;
}

export interface TravelPendingInfo {
  trip_id: string;
  to: string;
  to_name: string;
  /** Absolute game minute the muster forms. */
  depart_at: number;
  mustered: boolean;
  muster: { node: string; name: string; kind: 'room' | 'node' };
  days?: number | null;
  party_size?: number;
}

/** One soul of the party the lord waits on at the muster (the waiting
 *  panel's row). `name` is already fog-masked server-side — a descriptor
 *  ("A guard") for anyone whose name he never learned. */
export interface MusterSoul {
  id: string;
  name: string;
  role: string;
  guard: boolean;
  /** The server's TECHNICAL state (the panel decides what the lord can know
   *  of it): arrived — standing at the muster; on_the_way — coming, not yet
   *  here; awaiting — a companion who has not answered the ask, or whose
   *  "no" is still on its way back; declined — her runner has brought her
   *  "no"; held — caught in a conversation elsewhere. */
  state: 'arrived' | 'on_the_way' | 'awaiting' | 'held' | 'declined';
  /** Her own words, only once the lord has heard them: said in person on
   *  arrival, or carried back by her runner with a "no". */
  line?: string | null;
}

/** GET /api/travel/pending. */
export interface TravelPendingState {
  pending: TravelPendingInfo | null;
  /** Mustered AND he stands at the muster (the server's own set-out test). */
  can_set_out: boolean;
  at_muster?: boolean;
  /** Only while mustered and at the muster; null otherwise. */
  muster_status?: MusterSoul[] | null;
  /** Everyone coming stands at the muster (awaiting-word souls excepted —
   *  they answer at set-out). */
  gathered?: boolean;
  /** Inn keys he or his company still carry (W2c): ridden off with, a theft. */
  inn_keys?: { key_id: string; label: string; room_name?: string; inn?: string; holder?: string;
               holder_is_lord?: boolean; can_return?: boolean }[];
}

/** Confirming PLANS the trip — nobody rides until the lord joins the muster. */
export interface TravelConfirmResult {
  ok: boolean;
  trip_id: string;
  pending: TravelPendingInfo;
  message: string;
  gold_spent: number;
  /** Nights whose town keeps no inn (the party will camp there). */
  halt_notes?: string[];
  mount_blocked_reason?: string;
  horse_id?: string;
  horse?: HorseLook | null;
  collect_stabled?: boolean;
  date: string;
  time: string;
}

/** (PLAN_SALLY S1d) A live journey's door out of besieged walls (continue, autopilot): seen at the postern, the
 *  journey ended at the halt - `ui/sally.ts withSally` shows it and hands the caller null. */
export interface JourneyDoorCaught {
  journey_ended?: boolean;
  caught?: { line: string; captive: boolean };
}

export interface TravelSetOutResult {
  ok: boolean;
  /** The sally port: seen at the postern - no journey, the fare refunded. */
  caught?: { line: string; captive: boolean };
  /** A mounted plan inside a besieged place, set aside (refunded) to be planned afoot. No journey. */
  replan_afoot?: boolean;
  refunded?: number;
  trip_id: string;
  /** Inn keys ridden off with (W2c): a theft from each house. */
  kept_keys?: string[];
  /** "Ride without them": the souls left at home, masked as the panel named them. */
  left_behind?: string[];
  /** The same, as one phrase ("Aldgyth and two guards"); '' when none. */
  left_behind_phrase?: string;
  journey: {
    to: string;
    to_name: string;
    minutes_total: number;
    days: number;
    party_size: number;
    provisions: number;
  };
  wall_minutes: number;
  /** The talk was closed by the departure itself, before the party moved (P3.7 db/departure). */
  parley_closed?: boolean;
  date: string;
  time: string;
}

export interface TravelStopInfo {
  stop: TravelStop;
  building_id: string;
  room_id: string;
  /** True when the party sleeps under a real roof (inn or a settlement's tavern). */
  inn: boolean;
  /** Who sits at the halt, named as the lord knows them (fog-masked). */
  present: { id: string; name: string }[];
  provisions: number;
  party_size: number;
  /** The inn's booking and what each other lodging would cost as a change,
   *  plus the supper. Null at a camp. */
  lodging?: TravelVignetteLodging | null;
}

/** The dusk vignette's lodging card (backend db/lodging.vignette_view). */
export interface TravelVignetteLodging {
  structure_id: string;
  sign_name: string | null;
  kind: string | null;
  grade_label: string | null;
  slept: 'beds' | 'taproom' | 'camp';
  applied: LodgingKey | null;
  label: string | null;
  /** Pence already paid to the house. */
  paid: number;
  rooms: string[];
  options: LodgingOption[];
  supper: number;
  supper_each: number;
  party_size: number;
  notes: string[];
}

export interface TravelEventChoice {
  id: string;
  label: string;
  note?: string | null;
  /** "Speak with the keeper" at a toll bar: who keeps it, when he already
   *  stands in his house (the column's seating makes one otherwise). */
  keeper?: { id: string; name: string } | null;
}

export interface TravelEventInfo {
  key: string;
  etype: string;
  title: string;
  narration: string;
  stakes?: string | null;
  choices: TravelEventChoice[];
}

export interface TravelEventOutcome {
  ok: boolean;
  narration: string;
  effects: string[];
  resolved: boolean;
  journey: TravelJourney | null;
}

export interface TravelColumnInfo {
  ok: boolean;
  on: boolean;
  room_id: string;
  building_id: string;
  /** The riders, the lord first (R12). Each carries a room roster's presence keys (P1.1) and,
   *  on-foot P2.1a (G#33), its `figure` and - the lord and a met soul - its baked `body`. */
  present: ({ id: string; name: string; is_placeholder?: boolean; figure?: FigureBundle | null;
    body?: { key: string; ready: boolean; palette?: unknown } | null }
    & Partial<Omit<RoomNpc, 'id' | 'name' | 'figure'>>)[];
  /** The lord's own block (P1.1, R12), as a room's `player`. */
  player?: (Partial<RoomPayload['player']> & { id?: string }) | null;
  /** At a toll bar: the keeper brought to it for the parley. */
  keeper?: { id: string; name: string } | null;
  /** At a toll bar: what the toll stands at as the talk opens. */
  toll?: TollChipState | null;
  /** An "off" ignored because a toll talk holds the column (phase 4c). */
  held?: boolean;
  journey: TravelJourney | null;
}

/** The toll's flag during a keeper parley (travel_api.toll_chip). */
export interface TollChipState {
  outcome: 'refused' | 'haggled' | 'paid' | 'free' | 'bribed' | 'fight';
  /** Pence owed now — the haggled price once a haggle has landed. */
  owed: number;
  owed_label: string;
  /** Settled (paid, free, bribed, fight): nothing is left to hand over. */
  decisive: boolean;
}

export interface TollHandOverResult {
  ok: boolean;
  /** Why not, when refused — shown to the player as it stands. */
  reason?: string;
  /** The narrator's beat, as it joined the parley's transcript. */
  beat?: string;
  cost?: number;
  toll?: TollChipState | null;
}

export interface JourneyInterrupt {
  kind: 'stop' | 'event' | 'arrival';
  stop?: TravelStop;
  leg?: number;
  provisions?: number;
  event?: TravelEventInfo;
  arrival?: { name: string; nav: HudNav; briefing?: string[] } | null;
}

export interface TravelJourney {
  trip_id: string;
  to: string;
  to_name?: string;
  auto?: boolean;
  mode: string;
  state: string;
  leg_index: number;
  minutes_done: number;
  minutes_total: number;
  frac: number;
  provisions: number;
  party_size: number;
  itinerary: { leg: number; m0: number; m1: number; stop: TravelStop }[];
  path: [number, number][] | null;
  delay_min: number;
  /** The lord's mount riding this journey, when mounted. */
  horse?: HorseLook | null;
}

/** Edit route: the planner's body in AMEND mode. The mode, party, guards and
 *  provisions are the live journey's and are not sent. */
export interface TravelAmendBody {
  target_id: string;
  route_pref?: TravelRoutePref;
  /** Per-night stop picks for the NEW road, indexed from tomorrow's night. */
  stops?: (string | null)[];
  via?: string | null;
  plan_token?: string;
}

export interface TravelAmendResult {
  ok: boolean;
  trip_id: string;
  message: string;
  eta?: TravelPreview['eta'];
  journey: TravelJourney | null;
}

/** GET /api/travel/live_route — the live road for the world map. `path`, `legs`
 *  and `to` are omitted when the caller's `since` already names this road. */
export interface TravelLiveRoute {
  trip_id: string;
  /** Names the road (changes when it is amended). */
  rev: string;
  state: string;
  /** The leg being ridden, or (at a halt) the leg just ridden. */
  leg_index: number;
  /** The party's arc-length fraction along `path`. */
  frac: number;
  /** Downsampled overworld [x, y] polyline, the whole journey. */
  path?: [number, number][];
  /** Each day's arc-length span and the night that ends it. */
  legs?: { leg: number; f0: number; f1: number; stop: TravelStop }[];
  /** The destination; x/y are the road's end, where the ribbon stops. */
  to?: { id: string; name: string; x: number | null; y: number | null } | null;
}

// ---- player HUD (CK3-style lower bar) --------------------------------

export interface HudChainLink {
  id: string;
  name: string;
  type: string;
  x: number | null;
  y: number | null;
  tier: 'interior' | 'settlement' | 'county' | 'overworld';
}

export interface HudNav {
  room?: string;
  coarse?: boolean;
  interior?: string;
  /** Castle/mine/inn — enter via /api/world/poi to get its keep structure. */
  poi?: string;
  settlement?: string;
  county?: string;
  /** (PLAN_CT2 T4b) the fort of a castle the TOWN draws (`settlement` is then the town). */
  fort?: string;
  x?: number | null;
  y?: number | null;
}

/** (PLAN_CT2 T7b) Where entering a castle the town lays out lands (world_api.world_fort_entry), in the town's
 *  metres: before its castle gate, or outside the town gate while war has the town's gates shut. `town_id` null:
 *  the fort keeps its own castle scene. */
export interface CastleEntry {
  town_id: string | null;
  fort_id?: string;
  at?: [number, number];
  castle_gate?: [number, number];
  /** ('edge' (final review #26): a besieged estate's landing, at its map's edge) */
  gate?: 'castle' | 'town' | 'edge';
  /** (PLAN_SALLY) a siege stands: the landing in the bailey (the keep's door) for a lord already on the fort. */
  inside?: [number, number];
  /** (PLAN_ESTATES E5c/E5d) a lone castle's lands still being planned: the settlement scene waits for them */
  building?: boolean;
}

export interface TradeStallRef { stallId?: string; keeperCid?: string }

export interface MarketHours {
  open_min: number; close_min: number; open_label: string; close_label: string;
  is_fair: boolean; is_market_day: boolean; closed_reason?: string | null;
}

export interface MarketStall {
  id: string; index: number; x: number; z: number; yaw: number;
  kind: 'local' | 'visiting' | 'peddler' | 'warden'; group: string; label: string;
  keeper_cid: string | null; keeper_name: string | null; keeper_pronoun: 'he' | 'she' | 'they';
  open: boolean; goods: string[];
  origin_county?: string | null; origin_title_id?: string | null;
  banner?: { field: RGB3; charge: RGB3 } | null;
}

export interface MarketCross { x: number; z: number; structure_id: string | null }

export interface MarketBoard {
  ok?: boolean; settlement_name: string; structure_id: string | null;
  market_open: boolean; market_hours: MarketHours | null;
  charter_status?: string | { summary?: string; [k: string]: unknown } | null;
  notices: (string | { kind?: string; title?: string; text?: string; detail?: string })[];
  bulk_lots: { key: string; name: string; qty: number; price_d?: number; price_s: string }[];
}

export interface InspectMeasuresResult {
  ok: boolean; reason?: string | null; honest?: boolean; caught?: boolean; found?: boolean;
  already_inspected?: boolean; already_checked?: boolean;
  fine_d?: number; fine_s?: string | null; deed_id?: string | null; deed?: string | null;
  case?: string | null; own_county?: boolean; narration?: string | null; note?: string | null;
}

export interface SettlementLifePerson {
  id: string; met: boolean; named?: boolean; name: string | null; descriptor?: string;
  station?: string | null; x: number; z: number; activity: string;
  sneaking?: boolean; mood?: string | null; figure?: FigureBundle | null; came_from?: string | null;
  posture?: 'seat' | 'kneel' | 'rest' | null; ground?: 'ground' | 'floor' | null; manner?: 'pray' | 'homage' | null;
  stall?: string[] | null; stall_id?: string | null; pronoun?: 'his' | 'her'; trader?: boolean;
  patrol?: boolean; crier?: boolean; facing_cid?: string | null;
  in_earshot?: boolean; following_you?: boolean; following_cid?: string | null;
  leading_you?: boolean; lead?: RoomNpc['lead']; abreast?: boolean;
  hold?: RoomNpc['hold']; pose_with?: HeldPair | null; is_noble?: boolean; serves_you?: boolean;
  page_state?: RoomNpc['page_state']; top_role?: string | null; role?: string;
  posture_line?: string | null; bearing?: string[]; known_vampire?: boolean;
  carrying_infant_id?: string | null; carrying_infant_name?: string | null; carrying_infant?: RoomInfant | null;
  /** Public justice staging (Epic 2.5 Part B). */
  face?: [number, number] | null;
  held?: 'stocks' | 'pillory' | 'flog' | 'hang' | string;
  held_spot?: [number, number] | null;
  pardonable?: boolean;
  pardon_case_id?: string;
}

export interface SettlementLife {
  people: SettlementLifePerson[];
  infants?: RoomInfant[];
  market_lot_index?: number | null; market_structure_id?: string | null;
  market_open?: boolean; market_hours?: MarketHours | null;
  market_stalls?: MarketStall[]; market_cross?: MarketCross | null;
  shop?: RoomShop | null;
  player?: (Partial<RoomPayload['player']> & { id?: string }) | null;
  entry_event?: EntryEvent | null; departures?: Record<string, string>;
  restored_company?: RoomPayload['restored_company']; bodies?: RoomBody[]; graves?: GraveEntry[];
}

/** A shop counter's payload (finances epic M2). All *_d values are pence. */
export interface TradeCounter {
  ok: boolean;
  reason?: string;
  /** The refusal is the in-shop gate's ("You must be in the shop."). */
  not_here?: boolean;
  shop: {
    id: string;
    name: string;
    subcat: string;
    till_band: string;
    /** The shop's painted name ("Dewi's Bakery"), when it has one. */
    sign?: string | null;
    haggled: boolean;
    can_round?: boolean;
  };
  /** `name` is masked by the server ("the smith") until the lord KNOWS the keeper's name
   *  (`known`, Q6): the panel shows it as given and never builds a name from anywhere else. */
  merchant: { id: string; name: string; known?: boolean } | null;
  purse_d: number;
  purse_s: string;
  /** `bulk` rows (a Market only) are lots of ten from the county store. */
  goods: {
    key: string; name: string; qty: number; price_d: number; price_s: string; bulk?: boolean;
    /** The Jeweler's silver (silver_ring, arm_ring) above the buyer's rank: the law's reason. */
    refused?: string;
  }[];
  sellables: {
    item_id: string;
    name: string;
    offer_d: number;
    offer_s: string | null;
    refused: string | null;
    /** A carried lot (commodities W2): sold through /api/finance/lot/sell. */
    bulk?: boolean;
    lot?: { good: string; n: number };
    /** Coin conservation (10-25): the lord selling in his OWN county - the lot goes into its store,
     *  no coin (he would be paying himself). */
    to_stores?: boolean;
    /** How many of the lots the county's coffers can pay for (fewer than lot.n: a part-sale). */
    lots_taken?: number;
  }[];
  buys_note: string;
  /** A clothier's shelf this week (db/clothes_shop.py): `refused` is the sumptuary law's plain
   *  reason when the buyer may not wear it (shown, never hidden). Buy by `id`. */
  clothes?: TradeGarment[];
  /** The order picker's menu at a commission shop (Tailor, Draper, Mercer, smith), else null. */
  commission?: CommissionMenu | null;
  /** This lord's open orders at this shop, soonest first. */
  orders?: CommissionOrder[];
  /** Plain lines (an order lapsed with its dead maker). */
  order_notes?: string[];
  /** Authoritative stall metadata when opened on a market stall. */
  stall?: {
    id: string; label: string; kind: 'local' | 'visiting' | 'peddler' | 'warden'; group: string;
    keeper_cid: string | null; keeper_name: string | null; keeper_pronoun: 'he' | 'she' | 'they';
    origin_county?: string | null; origin_title_id?: string | null;
    can_haggle?: boolean; can_inspect?: boolean; closed_reason?: string | null;
  } | null;
  market_hours?: MarketHours | null;
}

export interface TradeGarment {
  id: string;
  phrase: string;
  /** The short line (colour, cloth, piece); `phrase` is the whole of it. */
  name?: string;
  price: number;
  price_s: string;
  slot: string;
  g: string;
  refused?: string;
}

export interface CommissionKind {
  g: string;
  noun: string;
  slot: string;
  /** 'm' | 'f' | anything else: either. */
  sex: string;
  days: number;
  fabrics: string[];
  patterns: string[];
  trims: string[];
  dyeable: boolean;
  /** The dyes each fabric takes (already minus the forbidden). */
  dyes: Record<string, string[]>;
  params: Record<string, string[]>;
  /** A smith's kind is priced outright. */
  price?: number;
  price_s?: string;
  deposit?: number;
  /** A jeweller's piece (the jeweller, 2026-11-12): `fabrics` are its METALS and `trims` its
   *  STONES (both already minus the forbidden); the pence each rung adds, before the maker's
   *  multiplier: `metal_price` per allowed metal, `stone_price` per stone the piece takes
   *  (forbidden ones included, so a barred rung can be shown greyed). */
  jewel?: boolean;
  /** A Scribe's book commission or a Stables bespoke horse commission. */
  book?: boolean;
  horse?: boolean;
  breed?: string;
  speed_mult?: number;
  gloss?: string;
  metal_price?: Record<string, number>;
  stone_price?: Record<string, number>;
}

/** An engraving the jeweller offers (server-served; the client sends back only its kind, and a
 *  name's `cid`, never text). */
export type CommissionEngraving =
  | { kind: 'none'; label: string; text?: string }
  | { kind: 'arms' | 'faith'; label: string; text: string }
  | { kind: 'name'; label: string; names: { cid: string; name: string }[] };

export interface CommissionMenu {
  maker: { id: string; name: string } | null;
  mult: number;
  deposit: string;
  arms: boolean;
  orders_open: number;
  orders_max: number;
  /** Every rung this buyer may not wear or this maker does not work, with its reason. */
  forbidden: Partial<Record<'fabric' | 'dye' | 'trim' | 'pattern', Record<string, string>>>;
  kinds: CommissionKind[];
  /** The Jeweler's bench: the picker is the piece, the metal, the stone, the engraving. */
  jewel?: boolean;
  /** The Scribe's bench: manuscript copies to order. */
  book?: boolean;
  /** The Stables counter: bespoke horse-finding commissions (palfrey, courser, destrier). */
  horse?: boolean;
  /** The engraver's fee in pence (before the maker's multiplier). */
  engraving_fee?: number;
  engravings?: CommissionEngraving[];
  /** A smith cuts a key from one he carries (inn & arrival W2c). */
  key_copy?: { fee: number; fee_s: string; deposit: number; minutes: number;
               keys: { key_id: string; label: string; live?: boolean }[] };
}

export interface CommissionOrder {
  id: string;
  phrase: string;
  /** The short line (colour, cloth, piece). */
  short?: string;
  due_day: number;
  due_date: string;
  ready: boolean;
  owed: number;
  owed_s: string;
  price: number;
  paid: number;
  days_left: number;
  state: string;
  /** A key copy (W2c) is counted in minutes, not days. */
  kind?: string;
  minutes_left?: number;
  /** Phase C station-job commission progress & stall state. */
  stalled?: boolean;
  stall_reason?: string;
  done_min?: number;
  work_min?: number;
  deposit?: number;
}

export interface CommissionSpec {
  g: string;
  fabric?: string;
  pattern?: string;
  dye?: string;
  dye2?: string;
  trim?: string;
  params?: Record<string, string>;
  /** A jeweller's order: the engraving chip chosen (a name by its `cid`), never its text. */
  engraving?: { kind: 'arms' | 'faith' } | { kind: 'name'; cid: string };
}

export interface CommissionAnswer {
  ok: boolean;
  reason?: string;
  quote?: boolean;
  order_id?: string;
  price?: number;
  price_s?: string;
  paid?: number;
  paid_s?: string;
  balance?: number;
  due_day?: number;
  due_date?: string;
  phrase?: string;
}

/** The Moot Roll payload (justice epic M1/M3) — sentences composed server-side. */
export interface JusticeCasesView {
  /** The most severe matters, to be HEARD before the judge at the next sitting. */
  heard: JusticeCaseRow[];
  /** The rest of the docket, READ out and doomed by the Chancellor. */
  read: JusticeCaseRow[];
  settled: JusticeCaseRow[];
  /** Bound over to the shire. */
  bound: JusticeCaseRow[];
  mine: JusticeCaseRow | null;
  /** Every other open case against the lord himself: an unpressed GRIEVANCE
   *  (a witnessed deed nobody has brought to court), or a pressed accusation. */
  against?: JusticeCaseRow[];
  /** Matters before the church court (cases routed there by the faith's law). */
  church?: JusticeCaseRow[];
  /** The next sitting of the lord's moot (null when he holds no county). */
  moot: JusticeMootView | null;
  shire: { days_away: number; line: string };
}

/** A deed as the Journal and the dossier list it - the server's sentence. */
export interface JusticeDeedRow {
  id: string;
  kind: string;
  /** The deed in plain words (deeds.render_*), never composed client-side. */
  text: string;
  minute: number;
  /** '12 October' (or 'since 1180' for a state kept hidden). */
  date: string;
  severity: number;
  /** unpressed | pressed | church | shire | doomed | absolved | moot | none */
  status: string;
  status_label: string;
  case_id: string;
  origin?: string;
  betrayed?: boolean;
  /** His own deeds only: the souls the deed's record names as having seen it. */
  seen_by?: { id: string; name: string }[];
  seen_line?: string;
}

export interface JusticeDeedGroup {
  doer_id: string;
  doer: string;
  severity: number;
  deeds: JusticeDeedRow[];
}

export interface JusticeDeedsView {
  done_to_you: JusticeDeedRow[];
  witnessed: JusticeDeedGroup[];
  yours: JusticeDeedRow[];
  count: number;
}

/** THE DEEDS WINDOW's payloads (plans/deeds-window.md, the payload contract).
 *  Every sentence is the server's; the names went through the lord's namer
 *  (an unmet soul stays "a man"). */
export type DeedGroupKey = 'wrongs' | 'life' | 'realm';

export interface DeedRow {
  id: string;
  kind: string;
  kind_label: string;
  year: number | null;
  /** The day as the record has it ("" when it has none). */
  date: string;
  place: string | null;
  text: string;
  /** A wrong's legal standing (unpressed | pressed | church | ...); "" or
   *  "none" for a deed that is no wrong. */
  status: string;
  status_label: string;
  /** The souls the deed names, as the lord knows them (the search reads them). */
  names: string[];
  /** Deed reactions P6: the docket matter (a match sealed with some of his
   *  side still untold) this deed waits on, when there is one. */
  awaiting?: string;
  /** DEEDS BOOK P1 (all absent on an older server): the case he knows on it,
   *  the deed's gravity, how he holds it ('certain' | 'believed' | 'heard' |
   *  'disbelieved'), the game minute he learned it, how (KNOWS_DEED.via),
   *  where it stands in law (no marks when absent), his part in it when the
   *  list is about one soul. */
  case_id?: string;
  case_state?: string;
  severity?: number;
  belief?: string;
  learned_min?: number | null;
  via?: string;
  standing?: DeedStanding | null;
  part?: string;
  /** DEEDS BOOK: the line as "doer verb object", the book's family word
   *  (blood | coin | bed | word | crown | grace | life | realm) and its tier
   *  (0 none, 1 petty, 2 grave, 3 capital). */
  head?: string;
  family?: string;
  tier?: number;
  /** May he mark it Believe / Disbelieve (false: first hand, or seen without its doer). */
  can_mark?: boolean;
  /** ORDERS TRAVEL: an order about it (or its case) on the road; the last one that did not land. */
  riding?: DeedOrderRiding | null;
  order_failed?: DeedOrderFailed | null;
  /** ...and EVERY order on the road about it or its case, every one that did not land. */
  ridings?: DeedOrderRiding[];
  orders_failed?: DeedOrderFailed[];
}

/** Where a deed stands in law (deeds book P1.2; justice_api.standing). */
export interface DeedStanding {
  looked: 0 | 1 | 2;
  charged: 0 | 1 | 2;
  end: '' | 'doomed' | 'cleared' | 'forgiven';
  label: string;
}

/** Where a soul stands to the lord, for the People leaf's filters. */
export type DeedsPersonGroup = 'you' | 'household' | 'council' | 'beyond';

/** DEEDS BOOK P1.4: one soul of GET /api/deeds/people (deeds_api.people).
 *  `bars` one per deed he holds them the shown doer of, gravest first (cap 8,
 *  `bars_more` the rest); `weight` the summed severity of those (a disbelieved
 *  deed adds nothing); `in_hand` a deed of theirs has an open case he knows;
 *  `deeds` how many of his rows name them. Nothing else is sent, by law. */
export interface DeedsPerson {
  cid: string;
  name: string;
  /** Who they are to the lord, in one short line the server composed from what he knows:
   *  station, tie, then repute ("steward, your father", "a knight · of ill repute"). '' or
   *  absent: nothing to say (and always '' on his own row). Drawn verbatim. */
  who?: string;
  has_face: boolean;
  group: DeedsPersonGroup;
  groups: DeedsPersonGroup[];
  bars: { deed_id: string; family: string; tier: number }[];
  bars_more: number;
  weight: number;
  in_hand: boolean;
  deeds: number;
  /** Every row naming them (up to 200), and their newest `learned_min` (search, "Newest word"). */
  deed_ids?: string[];
  newest_min?: number;
  /** ORDERS TRAVEL: his watch / letters / search orders against them on the road, and failed. */
  ridings?: DeedOrderRiding[];
  orders_failed?: DeedOrderFailed[];
}

/** A match on the docket, as the Deeds window flags it (deeds_api._awaiting). */
export interface DeedAwaiting {
  matter_id: string;
  line: string;
  state: string;
  cids: string[];
  deed_id: string;
}

export interface DeedsView {
  about: {
    cid: string; name: string; infamy_word: string | null;
    /** ORDERS TRAVEL: the lord's orders on this soul on the road / not landed, for a file
     *  opened on a soul with no row in the People list (the People row carries them otherwise). */
    ridings?: DeedOrderRiding[]; orders_failed?: DeedOrderFailed[];
  } | null;
  /** Always the three groups, in order; a group may be empty. */
  groups: { key: DeedGroupKey; label: string; rows: DeedRow[] }[];
  /** With `about`: the lord's own deeds that soul saw. [] otherwise. */
  yours_seen: DeedRow[];
  total: number;
  /** Deed reactions P6: the matches waiting on his word (with `about`, only
   *  those touching that soul). */
  awaiting?: DeedAwaiting[];
}

/** HOW THEY TOOK IT: one stance the lord could know (deeds_api._reactions). */
export interface DeedReaction {
  cid: string;
  name: string;
  /** Third-person words: "is set against it". */
  words: string;
  role_label: string;
  /** "They said as much to you" | "They wrote of it to you". */
  how: string;
  /** CASES C5e-1, the two axes (plan §4a): what they make OF THE DEED, and -
   *  only when the lord knows who did it - what they would have done to THE
   *  DOER. '' = that axis says nothing; absent from an older server. */
  of_deed?: 'condemns' | 'excuses' | 'glad' | '';
  of_doer?: 'punish' | 'shield' | '';
}

export interface DeedSheet {
  id: string;
  kind: string;
  kind_label: string;
  group: DeedGroupKey;
  year: number | null;
  date: string;
  place: { id: string; name: string } | null;
  text: string;
  /** The lord's own words for a deed he did (actor/partner/turner only). */
  own_words: string | null;
  /** cid null: a soul the lord cannot name or place (no dossier to open). */
  parties: { cid: string | null; name: string; role_label: string; is_you: boolean }[];
  witnesses: { cid: string | null; name: string }[];
  facts: string[];
  status: string;
  status_label: string;
  /** Worded: "You did it", "You saw it", "You were told", ... */
  how_you_know: string;
  learned_date: string | null;
  /** The lord's memory dealt from this deed, when he has one. */
  your_memory: { summary: string; narrative: string | null } | null;
  /** Deed reactions P6 (absent on an older server). */
  reactions?: DeedReaction[];
  awaiting?: DeedAwaiting[];
  /** May his herald cry it (a deed he truly knows, not a record milestone). */
  can_cry?: boolean;
  /** The Word W6 (absent on an older server): how he holds it
   *  ('certain' | 'believed' | 'heard' | 'disbelieved') and in words ('' for
   *  certain), the first teller he can name, and whether his spymaster may
   *  look into it / is looking into it now. */
  belief?: string;
  belief_words?: string;
  told_by?: string;
  /** crime-flow D6/D7: the first teller's id and name (a dossier link), and every soul who told him
   *  of it (his own KNOWS_DEED source / sources, known souls only). */
  told_by_cid?: string;
  told_by_name?: string;
  spoke_of_it?: { cid: string; name: string }[];
  /** crime-flow D2: a crime he holds in his lands with no case he knows of - "Open a case". */
  can_open_case?: boolean;
  can_look_into?: boolean;
  looking_into?: boolean;
  /** C3: a secret plot deed's exposed doers, and what he may do about each
   *  (absent on an older server; [] for any other deed). */
  counterplay?: DeedCounterplay[];
  /** bf1107 H-REQ-2: souls the lord knows who know this deed too (KNOWS_DEED), fog-filtered
   *  by the server; `told_by_you` when he was their source. Absent on an older server. */
  knowers?: { cid: string; name: string; told_by_you?: boolean }[];
  /** DEEDS BOOK P1 (absent on an older server): the case he knows on it, its
   *  gravity, when and how he learned it, where it stands in law, and the
   *  officer on it with his due day (an ordinal; 0 none). */
  case_id?: string;
  case_state?: string;
  severity?: number;
  learned_min?: number | null;
  via?: string;
  standing?: DeedStanding | null;
  officer_name?: string;
  due_day?: number;
  /** The day ordinal `due_day` is counted against. */
  today?: number;
  /** The row's own "doer verb object", family and tier, when the sheet sends them. */
  head?: string;
  family?: string;
  tier?: number;
  /** May he mark it Believe / Disbelieve (absent on an older server). */
  can_mark?: boolean;
  /** WP-JUSTICE: a told paternity suspicion he holds as only heard - no own/deny card until he believes it. */
  paternity_needs_belief?: boolean;
  /** DEEDS BOOK P6 (absent until the server sends it): lay a crime whose doer
   *  he holds before the court, and withdraw his own charge. */
  accuse?: { doer_id: string; doer: string; matter: string; pressable: boolean } | null;
  can_withdraw?: boolean;
  /** ORDERS TRAVEL: as the row's (`accuse` comes with `pressable: false` while one rides). */
  riding?: DeedOrderRiding | null;
  order_failed?: DeedOrderFailed | null;
  ridings?: DeedOrderRiding[];
  orders_failed?: DeedOrderFailed[];
}

/** One exposed doer on a plot deed's sheet (deeds_api._counterplay). */
export interface DeedCounterplay {
  cid: string;
  name: string;
  can_accuse: boolean;
  matter: string;
  court_can_arrest: boolean;
  arrest_lawful: boolean;
  arrest_cause: string;
  arrest_warning: string;
  arrest_why_not: string;
}

/** GET /api/herald (deed reactions P5/P6). */
export interface HeraldState {
  herald: { cid: string; name: string; free: boolean; why: string } | null;
  candidates: { cid: string; name: string; role?: string; seeking_service?: boolean }[];
  busy: boolean;
  /** The cry now riding, when he is out on one. */
  cry?: { deed_id: string; kind_label: string; place_id: string; place_name: string; arrive_day: number; days: number } | null;
  /** Where he may be sent to cry: the lord's seat first. */
  places?: { id: string; name: string; kind: string; seat: boolean }[];
  /** His monthly wage in pence (0 when none sits). */
  wage?: number;
}

export interface HeraldResult {
  ok: boolean;
  reason?: string;
  error?: string;
  lines?: string[];
  days?: number;
  immediate?: boolean;
}

/** The dossier's Deeds block - ABSENT when there is nothing to say. */
export interface DossierDeeds {
  /** What the lord knows this soul has done. */
  theirs: JusticeDeedRow[];
  /** What this soul saw of the lord's own deeds. */
  yours: JusticeDeedRow[];
  /** Past as Deeds: the record of this soul's life the lord knows (births,
   *  weddings, hunts, burials...), oldest first, each "YEAR · line". */
  record?: string[];
}

export interface JusticeMootView {
  next_day: number;
  days_away: number;
  day_name: string;
  hour: number;
  judge_id: string;
  judge_name: string;
  judge_is_player: boolean;
  /** 'My lord judges.' / 'Your justice, <name>, judges in your stead.' */
  judge_line?: string;
  /** The moot morning's margin notice, the server's words. */
  morning_line?: string;
  /** The sitting's hour and its end, in minutes past midnight. */
  opens_minute?: number;
  ends_minute?: number;
  heard_per_sitting: number;
  line: string;
}

/** One deed the lord may tell or make known (GET /api/parley/tellable,
 *  /api/letters/tellable). */
export interface TellableDeed {
  deed_id: string;
  /** How the lord came to hold it (his own KNOWS_DEED via): the how-I-know stamp. */
  via?: string;
  /** What was done, in plain words (not "You saw…"). */
  text: string;
  doers: string[];
  matter: string;
  /** How many listeners would learn it (a talk). */
  fresh?: number;
  /** The Word: how the lord holds it - 'certain' | 'believed' | 'heard'
   *  (never 'disbelieved': those are not offered). */
  belief?: string;
  /** The Word: the name he knows his first teller by ('' when he saw it or
   *  did it, or cannot name them). */
  told_by?: string;
}

/** A tale the lord may spread (GET /api/deeds/kinds, The Word W6). */
export interface PlantableKind {
  kind: string;
  label: string;
  family: string;
  shame: boolean;
  /** The other soul its line names ('victim' | 'partner' | ...); '' = none. */
  second_role: string;
}

/** crime-flow F1: one row of GET /api/parley/deeds - the Deeds book's row, plus the souls his
 *  knowledge names in it (never a hidden doer) and, for this talk, whether a listener would
 *  learn it (and why not), whom he may accuse of it, and whom he may put it to. */
export interface TalkDeedRow extends DeedRow {
  cast: { id: string; name: string; role: string }[];
  tellable: boolean;
  tell_why: string;
  accuse: { doer_id: string; doer: string; pressable: boolean; why_not: string }[];
  confront: { doer_id: string; doer: string }[];
}
export interface TalkDeedsView {
  deeds: TalkDeedRow[];
  /** the listeners the flags were judged for ([] outside a plain parley) */
  members: string[];
  total: number;
}

/** One deed the lord may put to a soul of the talk (GET
 *  /api/parley/confrontable, C3): one row per (deed, doer). */
export interface ConfrontableDeed {
  deed_id: string;
  doer_id: string;
  doer: string;
  text: string;
  kind: string;
  is_plot: boolean;
  belief: string;
  minute: number;
  /** How the lord came to hold it (his own KNOWS_DEED via): the how-I-know stamp. */
  via?: string;
}

/** One deed the lord may press (GET /api/parley/accusable). */
export interface AccusableDeed {
  deed_id: string;
  doer_id: string;
  doer: string;
  /** The journal row's own sentence for the deed. */
  text: string;
  /** The accusation's matter: 'a theft'. */
  matter: string;
  /** false for a witnessed act no law names (a kiss, an affair where the
   *  faith is lax): seen, but not a thing to accuse. Past as Deeds D5. */
  pressable?: boolean;
}

/** A settled case of one moot's court (GET /api/moot/past). */
export interface MootPastCase extends JusticeCaseRow {
  /** The day (python date ordinal) its doom was given. */
  settled_day: number;
  fort_id: string;
  county_id: string;
  /** A deed the lord holds that opens it in his deeds book ('' = none). */
  deed_id: string;
}

export interface JusticeCaseRow {
  id: string;
  state: string;
  crime: string;
  word: string;
  line: string;
  doom_line: string;
  day: number;
  court: string;
  /** 0-10, how grave the wrong (justice_model.CRIMES). */
  severity?: number;
  /** Heard / read rows: the sentence saying which and how grave. */
  docket_line?: string;
  court_line?: string;
  oaths_sworn?: number;
  oaths_needed?: number;
  /** The lord pressed this case himself (accuser = him). */
  pressed_by_you?: boolean;
  /** ...and it is still open to withdraw (accused / bound over, undoomed). */
  can_withdraw?: boolean;
  /** ORDERS TRAVEL: his order to withdraw it, on the road to its officer. */
  riding?: DeedOrderRiding | null;
  /** Heard / read rows only: the chancellor took this lesser case for himself
   *  (it never came before the lord). Absent on every other row. */
  chancellor?: boolean;
  chancellor_name?: string;
  /** The `against` rows: 'grievance' while nobody has pressed it. */
  kind?: string;
}

/** The Coffers payload (finances epic M1). All *_d values are pence. */
export interface LedgerView {
  purse_d: number;
  purse_s: string;
  purse_compact: string;
  realm_title_id?: string;
  realm_title_name?: string;
  realm_treasury_d?: number;
  realm_treasury_s?: string;
  titles: {
    id: string;
    name: string;
    tier: string;
    treasury_d: number;
    treasury_s: string;
    larder: string | null;
    tax_rate: string;
    arrears_months: number;
  }[];
  accounts: {
    id: string;
    title_id: string;
    date_s: string;
    kind: string;
    net_d: number;
    net_s: string;
    lines: { label: string; amount_d: number; amount_s: string }[];
  }[];
  /** A standing royal demand (M3), or null. */
  geld: { amount_d: number; amount_s: string; day: number; pled: boolean } | null;
  /** True when the player answers to no one — they may CALL a geld. */
  is_crown: boolean;
  /** Scarcity v2.15 P3 (wages_pay.view): who was paid what at the last account, who is owed, and
   *  what the servants sent home. Empty lists before the first account. */
  wages?: WagesView;
  /** Scarcity v2.15 P4 (portions.view): the kin of the house and what each draws. */
  portions?: PortionsView;
  /** Scarcity v2.17 (castellans.view): the castles the lord holds beyond his seat. */
  castles?: { castles: CastleView[] };
}

/** One holy site of a faith (plan v2.18 B; holy_sites.view): where its pilgrims go. */
export interface HolySite {
  loc: string;
  faith: string;
  faith_name: string;
  rank: 'great' | 'shrine';
  name: string;
  relic: string;
  county: string;
  county_name: string;
  x: number | null;
  y: number | null;
}

/** GET /api/post_house/state (Living Towns). `here` false = he stands in no post house. */
export interface PostHouseState {
  here: boolean;
  open?: boolean;
  reason?: string;
  town?: string;
  waiting?: number;
  outbox?: { letter_id: string; to_name: string; fee: number; days: number }[];
  purse?: number;
}

/** GET /api/stables/state (Living Towns). `here` false = he stands at no stabling. */
export interface StablesState {
  here: boolean;
  open?: boolean;
  reason?: string;
  town?: string;
  name?: string;
  kind?: 'stables' | 'inn';
  fee?: number;
  horses?: (HorseLook & { item_id: string; name: string })[];
  kept?: (HorseLook & { item_id: string; name: string; nights: number; owed: number })[];
  elsewhere?: (HorseLook & { item_id: string; name: string; town: string })[];
  purse?: number;
}

/** GET /api/parley/chip_menu (2026-10-25). */
export interface ChipMenu {
  invitable: { cid: string; name: string }[];
  /** LOANS IN PERSON (Living Towns): the souls of the talk who would lend, keyed by cid. `ok` false =
   *  they will not now (`why` says so); `sums` are whole pounds in pence, `rate_pct` the monthly rate
   *  their regard of him sets. */
  loan_from?: Record<string, { name: string; kind: 'burgess' | 'moneylender' | string; ok: boolean; why: string;
    rate_pct: number; ceiling_d: number; sums: number[] }>;
  /** What the lord owes, keyed by the soul in the talk he owes it to. */
  debts_to: Record<string, { debt_key: string; kind: 'loan' | 'fine' | string; label: string; owed_d: number }[]>;
  /** C3: a soul of the talk carries word waiting for him (the "Hear news" chip). */
  pending_news?: { cid: string; name: string; count: number }[];
  /** C3: the souls of the talk he may have seized, keyed by cid. `lawful`
   *  false = no known crime: the warning says the court will see tyranny. */
  arrestable?: Record<string, { lawful: boolean; cause: string; deed_id: string; warning: string }>;
  /** C5: what the lord's own active plot lets him put to each soul of the
   *  talk (plot_schemes.eligible_asks_for_soul), keyed by cid. */
  plot_asks?: Record<string, PlotAsk>;
  /** Living Towns: the parents of a child at its baptism the lord, in the church at the font,
   *  may offer to stand godfather to (town_rites.godfather_asks), keyed by cid. */
  rite_asks?: Record<string, { rite_id: string; child_name: string; rite: string }>;
  /** Babies Epic: eligible adults in talk the lord may ask to stand godparent to his infant, keyed by cid. */
  godparent_asks?: Record<string, { child_id: string; child_name: string; rite?: string }>;
  ask_godparent?: Record<string, { child_id: string; child_name: string; rite?: string }>;
  /** C6 carriers.tidings_for: who holds a report for him he has not yet
   *  asked to hear - the "has tidings" seal (the chip is pending_news's). */
  tidings?: Record<string, { count: number; kinds: string[]; source_kinds: string[]; subjects: string[]; oldest_day: number }>;
  /** Living Towns: the souls of the talk the "Go home" order may be put to
   *  (ride_home.can_order_home) - away from their home, free, not on a road. */
  go_home?: string[];
  /** ASK THE WAY (Q2): the KINDS of working place ("Inn", "Smithy") the town he stands in has that
   *  he has not yet found - never names, never counts. `kinds` empty (and `settlement_id` '') when
   *  nothing is left unfound: the chip is not offered then. */
  ask_way?: { settlement_id: string; kinds: string[] };
  /** FETCH MY ORDER (Q1): the household servants of this talk who may be sent for one of the lord's
   *  open shop orders, and those orders. Both empty unless such a servant is in the talk AND an
   *  order is open. An order `being_fetched` is already on the road: shown, never offered. */
  fetch_order?: { servants: string[]; orders: FetchOrderRow[] };
  witch_parley?: { is_witch: boolean; craft_targets: string[]; initiate_targets: string[]; coven_targets: string[]; crafts: string[] };
  pilgrim_parley?: { targets: { cid: string; name: string; site: string; mode: string }[]; chips: { verb: string; label: string; pence?: number }[] };
  gathering_parley?: {
    kind: 'tournament' | 'hunt'; gathering_id?: string; tourney_id?: string; phase?: string; plot_clue?: boolean;
    favour_targets?: { cid: string; name: string }[]; tilt_targets?: { cid: string; name: string }[];
    wager_targets?: { cid: string; name: string }[]; slip_targets?: { cid: string; name: string }[];
    warn_targets?: { cid: string; name: string }[];
  } | null;
}

/** One of the lord's open shop orders a servant may be sent for (errand_journey.open_orders_for_errand).
 *  `due_day` is a date ordinal (folioWindow.dateText reads it); `owed` is pence. */
export interface FetchOrderRow {
  order_id: string;
  what: string;
  shop: string;
  settlement_id: string;
  settlement: string;
  owed: number;
  due_day: number;
  ready: boolean;
  being_fetched: boolean;
}

/** GET /api/books (Q3, db/books.readable_books): a book the lord may sit to now, with his progress.
 *  `skill` is the skill's KEY ("learning"), never a level: no number for a skill is ever shown. */
export interface ReadableBook {
  item_id: string;
  book_key: string;
  name: string;
  skill: string;
  subject: string;
  sittings: number;
  done: number;
  state: 'unread' | 'started' | 'read';
  can_read: boolean;
  reason: string;
}

/** POST /api/books/read: one sitting. `line` is ready-to-show narration; a lesson's `word` is a
 *  feeling-band phrase. A refusal is `{ok: false, reason}`. */
export interface ReadBookResult {
  ok: boolean;
  reason?: string;
  state?: string;
  item_id?: string;
  book_key?: string;
  name?: string;
  skill?: string;
  sitting?: number;
  sittings?: number;
  finished?: boolean;
  minutes?: number;
  lesson?: { skill: string; word: string; slug: string; rose: boolean; line: string } | null;
  line?: string;
  clock?: { date?: string; time?: string; date_s?: string; time_s?: string } | null;
}

/** One castle beyond the seat (castellans.view). */
export interface CastleView {
  fort_id: string;
  fort: string;
  county_id: string;
  county: string;
  holder_since?: number;
  wage_d: number;
  heads: number;
  castellan: { cid: string; name: string; kind: string; since: number | string; chosen_by: 'you' | 'your steward' | string } | null;
  candidates: { cid: string; name: string; relation: string; kind: string; age: number | null }[];
  garrison: { quota: Record<string, number>; present: Record<string, number> };
  servants: { quota: Record<string, number>; present: Record<string, number> };
  staff: { cid: string; name: string; role: string; key: string }[];
  guests: { cid: string; name: string }[];
}

/** One kinsman on the player's roll (portions.view `kin[]`). */
export interface PortionKin {
  cid: string;
  name: string;
  /** Said from the player's side: "your brother", "a widow of your house". */
  relation: string;
  /** "at your table" | "at <place>" | "away" */
  where: string;
  expected_d: number;
  expected_s: string;
  /** A wage he draws from an office, counted against his portion. */
  wage_d: number;
  /** cut | pin | customary | generous, or a pence figure; null when he draws nothing (`reason`). */
  setting: string | number | null;
  next_setting: string | number | null;
  paid_d: number;
  paid_s: string;
  owed_d: number;
  /** content | pinched | aggrieved | grateful */
  mood: string;
  /** Why he draws nothing ('' when he draws a portion). */
  reason: string;
  /** Comb b8/f8 (2026-10-26): a gift given this month and the mood it leaves; what the kinsman is saving
   *  for and went without (soul_spend.concerns_of; absent when nothing). */
  gift_d?: number;
  gift_s?: string;
  mood_next?: string;
  concerns?: {
    goal?: { kind: string; text: string; saved_d: number; saved_s: string; target_d?: number; target_s?: string; pct?: number; line: string };
    unmet?: string[];
  } | null;
}

export interface PortionsView {
  month: string;
  kin: PortionKin[];
  total_d: number;
  total_s: string;
  next_total_d: number;
  next_total_s: string;
  house_setting: string | number;
  /** The house-wide setting the next account will use (a pending change over the standing one). */
  house_setting_next?: string | number;
  /** What the player himself draws as an NPC head's kinsman (only when he holds no title). */
  received: { from_cid: string; from: string; relation: string; paid_d: number; expected_d: number; wage_d: number; mood: string }[];
  is_head: boolean;
}

/** One named earner at the last account (wages_pay.view `paid[]`). */
export interface WagesPaid {
  cid: string;
  name: string;
  role: string;
  /** council | herald | knight | envoy | attendant | staff */
  kind: string;
  due_d: number;
  paid_d: number;
  paid_s: string;
  owed_d: number;
  sent_home_d: number;
  /** The county he sent coin to ('' when he sent none). */
  home: string;
}

export interface WagesView {
  month: string;
  paid: WagesPaid[];
  arrears: { cid: string; owed_d: number; owed_s: string }[];
  arrears_total_d: number;
  arrears_total_s: string;
  sent_home: { county_id: string; county: string; amount_d: number; amount_s: string }[];
  sent_home_total_d: number;
  /** The unnamed household's share, paid to the seat county's common folk. */
  to_common_folk_d: number;
}

/** A Finances II motion: what the council carries and the book can queue
 *  (finance_sweep.MOTION_KINDS). `officer`/`why` ride the officers' asks. */
export interface FinanceMotion {
  kind: string;
  args: Record<string, unknown>;
  why?: string;
  officer?: string;
}

/** One letter in a Letters-window thread (statecraft_api.build_letters_book).
 *  A personal letter carries `body`; an instrument's letter carries
 *  `narration` (its terms) and `instrument_id`. */
/** bf1105 (user 11-04): how the reader took the lord's own letter (post_engine.felt_payload):
 *  the moves as applied (debug numbers) - absent when nothing was applied. */
/** One feeling a letter moved. `why` (bf1107b P5) names what held a short move: the score
 *  already at its `bound`, the game `day_cap`, or the letter's own `turn_cap`; absent when the
 *  whole ask landed, or on a record older than the field. */
export interface LetterFeltMove {
  stat: string;
  asked: number;
  moved: number;
  why?: 'bound' | 'day_cap' | 'turn_cap' | 'nothing';
}

export interface LetterFelt {
  reader: string;
  minute?: number;
  moves: LetterFeltMove[];
}

export interface LetterBookEntry {
  id: string;
  dir: 'in' | 'out';
  /** bf1105: on the lord's own letter, once read - the reader's reaction as a line, its tone,
   *  and the numbers (shown in debug). */
  felt?: LetterFelt;
  felt_line?: string;
  felt_tone?: 'good' | 'bad' | 'none';
  /** bf1104: an incoming letter's open matters (kept after reading) / the lord's answers it carried. */
  matters?: LetterMatterRow[];
  matter_answers?: LetterMatterAnswer[];
  /** The day ordinal it was sent (python's date ordinal). */
  day: number;
  intent: string;
  body?: string;
  narration?: string;
  instrument_id?: string;
  /** Unopened by him (an incoming letter not yet read). */
  unread?: boolean;
  /** false: the writer did not sign it - its seal is blind (heraldry P3). */
  signed?: boolean;
  /** An instrument's issuing title: its arms make the seal. */
  from_title_id?: string;
  /** An instrument's kind (peace_offer, call_to_arms…), when it has one. */
  kind?: string | null;
  /** It lies on his writing desk, unopened (2026-10-19). */
  on_desk?: boolean;
  carried?: boolean;
  folder?: string;
  desk_id?: string;
  /** The letter's shape (db/letter_form.py) — absent on older letters. */
  greeting?: string;
  closing?: string;
  written_at?: string;
  form?: LetterForm | null;
  body_is_form?: boolean;
  /** Deeds this letter makes known (2026-10-19), in plain words. */
  made_known?: string[];
  /** C5: a READ plot invitation's answer cards ([] or absent otherwise). */
  plot_invites?: PlotInviteCard[];
  /** C7: a READ blackmail letter's card (absent while sealed, or otherwise). */
  blackmail?: LetterBlackmailView;
  /** C8: a READ traitor's offer (absent while sealed, or otherwise). */
  betray_offer?: LetterBetrayOffer;
}

/** C8: a traitor's offer of what he knows, for coin (betray_views.offer_letter_view).
 *  An unpaid preview keeps the proof sealed: nothing is revealed until it is paid
 *  for and the packet rides back. */
export interface LetterBetrayOffer {
  plot_id?: string;
  price_d: number;
  preview_only?: boolean;
  /** open | paying | paid | spurned | exposed | over | packet */
  status?: string;
  seller_gone?: boolean;
  can_pay?: boolean;
  why_cannot_pay?: string;
  /** Which purse can pay it (user ruling: he chooses the purse each time). */
  purses?: Partial<Record<BetrayPurse, { can: boolean; why: string }>>;
  target_known?: boolean;
  target_name?: string;
}

/** C8: the purse a payment to a traitor leaves (escrowed at the seal). */
export type BetrayPurse = 'privy' | 'treasury';

/** C8: one soul the lord could sell secrets of to a correspondent. */
export interface SellableTarget {
  target_cid: string;
  target_name: string;
  secrets: number;
  intel: boolean;
  price_d: number;
}

/** An account set down as a form (the steward's monthly letter). */
export interface LetterForm {
  kind: 'account' | 'minutes' | string;
  title: string;
  house: string;
  day: number;
  month: string;
  year: number;
  /** An account's ledger (kind 'account'). */
  lines?: { label: string; amount: number; dir: 'in' | 'out' | '' }[];
  /** A council's minutes (kind 'minutes', db/council_cover.py): the chair,
   *  who sat, how long, and each matter as the table divided on it. */
  chair?: string;
  sat?: string[];
  minutes?: number | null;
  items?: {
    matter: string;
    motion: string;
    verdict: 'carried' | 'rejected' | 'tied' | string;
    for: string[];
    against: string[];
    abstained: string[];
    /** What sealing a carried item does (a pressed case's court), or ''. */
    effect?: string;
  }[];
}

export interface LetterThread {
  cid: string;
  /** As the lord knows it ("a name unknown to you" when he does not). */
  name: string;
  title_name: string;
  /** His highest title's id, when the lord knows him: its arms seal his
   *  papers (heraldry P3). */
  title_id?: string;
  portrait: string | null;
  unread: number;
  letters: LetterBookEntry[];
}

/** One answer awaiting the lord (diplomacy.pending_for). */
export interface PendingAnswer {
  inst_id: string;
  kind: string;
  from_name: string;
  from_title_name: string;
  /** Who sent it, and the title it is sealed in (heraldry P3). */
  from_cid?: string;
  from_title_id?: string;
  arrived_day: number;
  line: string;
  answers: { id: string; label: string }[];
  /** The instrument's own terms (war_id for a call to arms, the pair for a
   *  match) — the book card that concerns it finds it by these. */
  payload?: Record<string, unknown>;
}

export interface LetterOnTheRoad {
  kind: string;
  to_name: string;
  arrive_day: number | null;
  days_left: number | null;
}

export interface LettersBook {
  threads: LetterThread[];
  pending: PendingAnswer[];
  on_the_road: LetterOnTheRoad[];
  /** The lord's own id: his outgoing letters bear his seal. */
  me?: string;
  /** ...and his name, signed beneath them. */
  me_name?: string;
  scope?: 'all' | 'desk' | 'satchel';
  here_room_id?: string;
  desk_id?: string;
  at_own_desk?: boolean;
  carried_count?: number;
  carry_cap?: number;
}

export interface StatecraftResult {
  ok: boolean;
  reason?: string;
  error?: string;
  lines: string[];
  answer?: string;
  /** recall_mission: whether the recall was instant (he was still in the
   *  lord's county) or rides by post, arriving on `arrive_day`. */
  instant?: boolean | null;
  arrive_day?: number | null;
  mission_id?: string | null;
  /** C6: a spy-staff act's own line; when an order/answer takes effect. */
  line?: string;
  effective_day?: number;
  /** appoint_spy: an enriched soul must be OFFERED the post (talk or letter). */
  needs_offer?: boolean;
  refused?: boolean;
  succession?: SuccessionPayload | null;
  game_over?: GameOverPayload | null;
}

/** statecraft_api.ActBody — one dispatcher for answers, peace, host orders,
 *  the council's matters and the resident envoys. */
export interface StatecraftActBody {
  action: string;
  inst_id?: string;
  choice?: string;
  /** An answer's own line beneath the lord's seal (2026-10-19). */
  note?: string;
  war_id?: string;
  basket?: string[];
  kind?: string;
  target_loc?: string;
  stance?: string;
  officer_cid?: string;
  target_tid?: string;
  mission_id?: string;
  envoy_cid?: string;
  envoy_id?: string;
  /** appoint_candidates / appoint / dismiss (2.5). */
  seat?: string;
  cid?: string;
  /** Realm Statecraft wave 3: matches (ours/theirs, the boxes, the way it is
   *  carried) and alliances / calls (the ally's realm, the side). */
  ours_cid?: string;
  theirs_cid?: string;
  matrilineal?: boolean;
  alliance?: boolean;
  via?: 'letter' | 'envoy' | 'present';
  /** Scarcity v2.10: the dowry named in a match offer (null: none named). */
  dowry_d?: number | null;
  ally_tid?: string;
  side?: string;
  /** C6: envoy tasks (set_envoy_task / continue_envoy_task), the spy staff,
   *  kin abroad - statecraft_api.ActBody. */
  task?: string;
  task_target?: string;
  gift_d?: number;
  gift_from?: 'title' | 'purse';
  continue_task?: boolean;
  kin_cid?: string;
  agent_id?: string;
  informer_id?: string;
  task_sub?: SpyWorkSub | 'ledger' | 'muster_roll' | string;
  mode?: 'envoy_task' | 'spy_work';
}

/** One soul a match may be made for (matches.candidates). */
export interface MatchSoul {
  cid: string;
  name: string;
  age: number | null;
  gender: string | null;
}

/** A pair's verdict: ok, or the reason (can_betroth's words); the odds as
 *  WORDS at the tier knowledge allows. */
export interface MatchPair {
  ours: string;
  theirs: string;
  ok: boolean;
  reason: string;
  /** Plain-language refusal (religion_mechanics.REASON_TEXTS), '' when ok. */
  reason_code?: string;
  reason_text?: string;
  /** Set when the two are of different faiths (a match may still be proposed;
   *  the other ruler weighs it). */
  faith_differs?: { differs: boolean; ours_faith: string; theirs_faith: string; tolerance: number } | null;
  odds?: { tier: number; word: string; ok: boolean; reason?: string };
  /** Scarcity v2.10: the dowry the offer would carry (patrilineal / matrilineal terms). */
  dowry?: MatchDowry;
  dowry_matrilineal?: MatchDowry;
}

/** Who pays the dowry, the customary sum, and the most the payer's chest allows. */
export interface MatchDowry {
  suggested_d: number;
  payer: string;
  payee: string;
  you_pay: boolean;
  payer_chest_d: number;
  max_d: number;
}

export interface MatchCandidates extends StatecraftResult {
  ours: MatchSoul[];
  theirs: MatchSoul[];
  pairs: MatchPair[];
  eta_days: number;
  eta_line: string;
  envoy?: { cid: string; name: string; at_court: boolean } | null;
  ruler?: { cid: string; name: string };
  house?: string;
}

export interface AllianceTerms extends StatecraftResult {
  house?: string;
  why: string;
  bond: { a: string; b: string; kind: string } | null;
  odds: string | null;
  eta_line: string;
  envoy?: { cid: string; name: string; at_court: boolean } | null;
}

export interface WarningOut {
  id: string; state: string; answer?: string; sent_day: number;
  arrive_day: number; days_left: number; riding: boolean;
}

export interface WarningTerms extends StatecraftResult {
  why?: string; target_top?: string; target_name?: string;
  target_ruler_id?: string; target_ruler_name?: string;
  intel_level?: string; target_of_ambition?: string;
  vias?: ('letter' | 'envoy' | 'present')[];
  envoy?: { name: string; at_court: boolean } | null;
  eta_line?: string;
  warning_out?: WarningOut | null;
}

export interface WarThreatRow {
  attacker_top: string; attacker_name: string; attacker_ruler_id?: string;
  level: 'rumour' | 'signs' | 'sure' | string;
  target_top?: string | null; target_name?: string | null; target_rel?: string;
  stage?: string | null; cause?: string | null; signs?: string[];
  source?: string; carrier_name?: string; seen_date?: string; reached_date?: string;
  age_days?: number | null; fresh?: boolean;
  can_warn?: boolean; warn_why?: string; warning_out?: WarningOut | null;
}

export interface CallOptions extends StatecraftResult {
  wars: { war_id: string; side: string; line: string }[];
  allies: { tid: string; name: string; why: Record<string, string> }[];
  out: { war_id: string; ally_tid: string; name: string; state: string }[];
}

/** The dossier's read: may a match be sought for this soul; the promise he
 *  or she stands under, in the minor fence's words. */
export interface KinMatch extends StatecraftResult {
  seek: boolean;
  seek_why: string;
  promise: { cid: string; name: string; word: string } | null;
}

/** The Diplomacy leaf's "between your house and theirs" (rulers_api). */
export interface RulerDiplomacy {
  realm_top: string;
  crown: string;
  crown_name: string;
  mine: boolean;
  ruler: string;
  allied: boolean;
  bonds: { a: string; b: string; a_cid: string; b_cid: string; kind: 'married' | 'betrothed' | 'promised' }[];
  truce: { until_day: number; until: string } | null;
  offer_why: string;
  can_propose: boolean;
  propose_why: string;
  envoy: { cid: string; name: string; at_court: boolean } | null;
  pending_out: { inst_id: string; kind: string; line: string; riding: boolean; days_left: number }[];
  pending_in: { inst_id: string; kind: string; line: string; answers: { id: string; label: string }[] }[];
  calls: { war_id: string; side: string; line: string; why: string }[];
  can_break: boolean;
  focus: { key: string; line: string } | null;
  can_warn?: boolean;
  warn_why?: string;
  warning_out?: WarningOut | null;
}

/** One standing alliance on a realm's own sheet (rulers_api._alliances_block). */
export interface RulerAlliance extends RulerTitleRef {
  title_id: string;
  via_bond: string[];
  since: string;
  bond_kind: string;
  can_call: boolean;
  can_break: boolean;
}

/** One soul who may take a seat (council_engine.appoint_candidates). The
 *  seat's skill AS THE DOSSIER SHOWS IT: value null and word 'untried' when
 *  the lord does not know it. `swap` names the seat he sits in now (an
 *  appointment trades the two); `why_not` says why he cannot move yet. */
export interface CouncilCandidate {
  cid: string;
  name: string;
  known: boolean;
  value: number | null;
  word: string;
  swap: string;
  why_not: string;
  /** A lodged seeker the lord has heard of (seekers epic). */
  seeking_service?: boolean;
}

export interface CouncilCandidates {
  ok: boolean;
  reason?: string;
  seat: string;
  skill: string;
  candidates: CouncilCandidate[];
  /** Souls past the list's cap (the best lead it). */
  more: number;
}

/** A skill as the viewer may read it (skills.dossier_skills): an unknown
 *  skill carries value/word null — never a 0 that would read as hopeless. */
/** A dossier skill: a FEELING, never a number (user, 2026-10-18). The band is a
 *  region on a 0..1 track, blurred server-side by how well the lord knows them:
 *  tight with a word when known, wide when met, very wide for a stranger. */
export interface DossierSkill {
  name: string;
  tier: 'known' | 'acquaintance' | 'stranger';
  band: [number, number] | null;
  word: string | null;
}

/** A soul's marriage as the lord may know it; null = unknown to him. */
export interface MaritalView {
  status: 'married' | 'betrothed' | 'widowed' | 'unwed' | 'concubine';
  /** Further wives beyond `to`, under a faith that allows several. */
  more?: number;
  to: string | null;
}

/** realm_knowledge.TIER_WORDS. */
export type KnowledgeWord = 'unknown' | 'known' | 'real';

export interface RulersIndexRow {
  id: string;
  /** The place alone ("Aelmarch"); `label` is the full style. */
  name: string;
  label: string;
  /** County / Duchy / Kingdom / Empire. */
  rank: string;
  /** Count / Duke / King / Emperor. */
  tier: string;
  /** The Word W7d: `known: false` = a lord he has never been told of (id
   *  and name empty - no dossier to open). */
  holder: { id: string; name: string; portrait_url: string | null; known?: boolean } | null;
  vacant: boolean;
  knowledge: KnowledgeWord;
  /** Why he knows it that well: own, vassal, liege, border, jure, met,
   *  spice, embassy, report, old_report, or ''. */
  why: string;
  at_war: boolean;
  religion: { id: string; name: string } | null;
  held: boolean;
  serves: boolean;
  relation: 'mine' | 'liege' | 'vassal' | '';
  liege: string | null;
  de_jure: string | null;
  vassals: string[];
  capital: string | null;
}

export interface RulersIndex {
  titles: RulersIndexRow[];
  roots: string[];
  me: { id: string | null; titles: string[]; liege: string | null };
}

export interface RulerTitleRef {
  id: string;
  name: string;
  label: string;
  rank: string;
  holder_name: string;
  knowledge: KnowledgeWord;
}

export interface RulerWar {
  id: string;
  role: 'attacker' | 'defender';
  via_liege: boolean;
  cause: string;
  status: string;
  holy: boolean;
  since: string;
  against: RulerTitleRef | null;
  goal: RulerTitleRef | null;
  /** Realm Statecraft 3.2: the realm fights in it as an ally of `leader`. */
  as_ally?: boolean;
  leader?: RulerTitleRef | null;
  allies?: { ours: (RulerTitleRef | null)[]; theirs: (RulerTitleRef | null)[] };
  can_kings_peace?: boolean;
  kings_peace_why?: string;
}

export interface RulerFigures {
  mode: 'live' | 'report';
  report?: { day: number; date: string; age_days: number; line: string };
  levy_pool: number | null;
  companies: { id: string; kind: string; label: string; name?: string; size?: number; drill?: string | number }[] | null;
  knights: number | null;
  treasury: number | null;
  treasury_s: string | null;
  renders: { date: string; net: number; net_s: string } | null;
  /** Scarcity v2.11: unrest is words only ('quiet' | 'grumbling' | 'thieving' | 'riot'). */
  unrest_band?: string | null;
  /** @deprecated the server sends unrest_band; kept for an old payload */
  unrest?: number | null;
  works: { built: { key: string; name: string; condition: number }[]; active: { key: string; name: string } | null } | null;
  /** Scarcity v2.8: the spy's numbers - stores in months, the prices of short and craved goods, the debt. */
  stores_months?: number | null;
  prices?: { good: string; name: string; price_d: number }[] | null;
  debt?: { status: string; project_loan: boolean } | null;
}

/** Scarcity v2.8: an embassy's trade picture (words, dated, stale like the rest). */
export interface RulerTrade {
  gluts: { good: string; name: string }[];
  lacks: { good: string; name: string }[];
  craves: { good: string; name: string }[];
  barns: string | null;
  date: string;
  age_days: number;
  fresh: boolean;
}

/** Scarcity v2.8: a secret a spymaster brought home (the dossier shows its text). */
export interface RulerSecret {
  about_cid: string;
  about_name: string | null;
  kind: string;
  kind_label?: string;
  summary_key: string;
  date: string;
}

/** GET /api/rulers/{id}. UNKNOWN carries only the public fields; KNOWN adds
 *  army..skills; REAL adds `figures`. A missing key means NOT KNOWN. */
export interface RulerSheet {
  id: string;
  name: string;
  label: string;
  rank: string;
  tier: string;
  knowledge: { tier: KnowledgeWord; why: string };
  held: boolean;
  serves: boolean;
  resolved: { kind: string; id: string; type: string; via?: string } | null;
  holder: {
    id: string;
    name: string;
    gender: string | null;
    age: number | null;
    minor: boolean;
    placeholder: boolean;
    portrait_url: string | null;
    /** The Word W7d: false = not known to him (no name, id, age or kin). */
    known?: boolean;
  } | null;
  vacant: boolean;
  county: { id: string; name: string; type: string } | null;
  hierarchy: {
    liege: RulerTitleRef | null;
    chain: RulerTitleRef[];
    de_jure: RulerTitleRef | null;
    vassals: RulerTitleRef[];
  };
  wars: RulerWar[];
  family: FamilyTreePayload | null;
  religion: {
    state: { id: string; name: string } | null;
    levels: { title_id: string; name: string; rank: string; religion: { id: string; name: string } | null }[];
    heretic: boolean;
    folk?: { sentence: string; fervour: string } | null;
    shares?: { id: string; name: string; pct: number }[];
  };
  army?: string | null;
  wealth?: string | null;
  exports?: string[];
  alliances?: RulerAlliance[];
  /** Wave 3: between the lord's house and this one (every tier). */
  diplomacy?: RulerDiplomacy | null;
  temperament?: string | null;
  skills?: DossierSkill[];
  figures?: RulerFigures;
  /** Scarcity v2.8 (KNOWN and above). */
  trade?: RulerTrade | null;
  secrets?: RulerSecret[];
  /** C5 (KNOWN and above): the plots at their court the lord knows of. */
  known_plots?: PlotRef[];
  /** C6 (every tier): what word has brought of their war preparation. */
  war_intent?: RulerWarIntent | null;
  /** C6 (every tier): the lord's own people placed at this court. */
  your_spies?: {
    agents: SpyAgentView[];
    informers: { id: string; cid: string; name: string; station: string }[];
    known_plots: { id: string; kind: string; aim: string; state: string }[];
  };
}

/** rulers_api._intent_block: the standing word of a realm's war preparation
 *  at the level known - rumour (arming), signs (what shows, aim unknown),
 *  sure (aim, cause, stage) - its source and carrier, seen and reached. */
export interface RulerWarIntent {
  level: string;
  attacker_top: string;
  target_top: string | null;
  target_name: string | null;
  stage: string | null;
  cause: string | null;
  signs: string[];
  source: string;
  carrier: { id: string; name: string };
  seen_day: number | null;
  reached_day: number | null;
  seen_date: string;
  reached_date: string;
  age_days: number | null;
  fresh: boolean;
}

export interface CouncilMissionTarget {
  id: string;
  name: string;
  odds: string | null;
}

export interface CouncilMissionKind {
  kind: string;
  label: string;
  available: boolean;
  why_not: string;
  cost_month: number;
  travel: boolean;
  targets: CouncilMissionTarget[];
}

export interface CouncilSeat {
  seat: string;
  holder: { cid: string; name: string; gender?: string } | null;
  skill: { name: string; value: number; word: string } | null;
  /** The WORD is for the page; the numbers are never shown (no numeric
   *  regard in lists — feelings live in the dossier's fuzzy bars). */
  regard: { opinion: number; trust: number; word: string } | null;
  task: {
    mission_id: string;
    kind: string;
    label: string;
    target_tid: string;
    target_name: string;
    state: string;
    phase: string;
    days_left: number;
    odds: string | null;
    can_recall: boolean;
  } | null;
  duty: string;
  on_duty: boolean;
  missions: CouncilMissionKind[];
  /** Hire and fire (2.5): days left before the council fills a seat the
   *  lord emptied himself (0 when filled, or when the refill is free). */
  grace_days?: number;
  /** Why the holder cannot be moved or dismissed now ('' when he can). */
  move_why?: string;
}

/** C6: one envoy's task as diplomacy.envoy_tasks_menu reports it. A
 *  defection is never in it. `last_outcome` success|partial|failure. */
export interface EnvoyTaskState {
  envoy_id?: string;
  task?: string;
  task_label?: string;
  task_target?: string;
  started_day?: number;
  due_day?: number;
  pending_task?: string;
  pending_effective_day?: number;
  awaiting_continue?: boolean;
  last_outcome?: string;
}

/** C6 + Batch 2: envoy tasks (diplomacy.ENVOY_TASKS, incl. sow_discord & suborn_vassal);
 *  `asks` names what the order must carry (gift_d/gift_from, target_cid, ours/theirs). */
export interface EnvoyTaskKind {
  key: string;
  label: string;
  days: number;
  asks: string[];
  desc?: string;
}

export interface CouncilEnvoys {
  abroad: {
    envoy_id: string;
    cid: string;
    name: string;
    /** bf1107 H-UI-1: the envoy's sex, when the book sends it (absent: 'the envoy'). */
    gender?: string;
    court: string;
    to_tid: string;
    state: string;
    since: number;
    at_court: boolean;
    can_recall: boolean;
    /** C6 */
    task?: EnvoyTaskState;
    /** C6: souls at his court the lord can name (befriend_courtier), and
     *  those that realm holds captive (ransom_captive). */
    courtiers?: { cid: string; name: string }[];
    captives?: { cid: string; name: string }[];
  }[];
  max: number;
  stipend: number;
  candidates: {
    cid: string;
    name: string;
    pool?: string;
    pool_label?: string;
    /** The lord's own reading of his diplomacy ('' unseen). */
    diplomacy_word?: string;
    loyalty_hint?: string;
  }[];
  courts: { id: string; name: string }[];
  available: boolean;
  why_not: string;
  /** C6 */
  tasks?: EnvoyTaskKind[];
  gift_min_d?: number;
  /** The two purses a gift may come from: the realm chest and his own. */
  purses?: { title_d?: number; purse_d?: number; chooses?: boolean };
  /** The chancellor's open suggestion (also a docket card). */
  suggestion?: {
    id: string;
    chancellor_cid: string;
    candidate_cid: string;
    target_tid: string;
    task: string;
    created_day: number;
    expires_day: number;
  } | null;
}

/** Optional work sub-target for spy_staff `sabotage_works` ('' = auto-pick). */
export type SpyWorkSub = '' | 'armoury' | 'stables' | 'barracks' | 'granary' | 'walls';

/** Wartime favour redemptions accepted by POST /api/intrigue/call_favour. */
export type WarFavourKind = 'refuse_muster' | 'sit_out_alliance' | 'open_gate';

/** C6a spy_staff._agent_view: a placed agent, as the lord KNOWS him (a catch
 *  or a defection he has not been told of does not show). `odds.p` is never
 *  drawn - the word only. */
export interface SpyAgentView {
  id: string;
  cid: string;
  name: string;
  state: string;
  task: string;
  task_target?: string;
  task_target_cid?: string;
  task_target_name?: string;
  task_sub?: SpyWorkSub | 'ledger' | 'muster_roll' | string;
  task_label: string;
  target_tid: string;
  target_name: string;
  arrive_day?: number | null;
  due_day?: number | null;
  days_left: number;
  /** success|partial|failure - only once his report has been DELIVERED. */
  last_result: string;
  awaiting_ready: boolean;
  order_pending: boolean;
  odds: { p: number; word: string } | null;
  stipend_d?: number;
}

export interface SpyInformerView {
  id: string;
  cid: string;
  name: string;
  /** sounding | active | paused | caught | defected */
  state: string;
  target_tid: string;
  target_name: string;
  /** low | mid | high */
  station: string;
  stipend_d: number;
}

/** C6a spy_staff.book_view: the spymaster's staff page. */
export interface SpyStaffView {
  span: number;
  active_count: number;
  overload: number;
  at_home: boolean;
  spymaster: string;
  agent_stipend: number;
  agents: SpyAgentView[];
  informers: SpyInformerView[];
  candidates: {
    cid: string;
    name: string;
    intrigue: number;
    intrigue_word: string;
    role: string;
    on_roster: boolean;
    placeholder: boolean;
  }[];
  courts: { id: string; name: string }[];
  tasks: { id: string; label: string; desc?: string }[];
}

/** C6b kin_abroad.kin_abroad_list: his kin at other courts, and other
 *  houses' kin at his. */
export interface KinAbroadEntry {
  cid: string;
  name: string;
  kind: string;
  relation: string;
  court_ruler: string;
  court_ruler_name?: string;
  court_tid?: string;
  court_name?: string;
  home_ruler: string;
  host_ruler: string;
  recipient: string;
  /** letters_home | envoy_task | spy_work | silent */
  mode: string;
  task: string;
  task_label: string;
  task_target: string;
  due_day: number;
  pending_task: string;
  awaiting_continue: boolean;
  last_outcome: string;
  held: boolean;
  ruling_consort: boolean;
  diplomacy_word?: string;
  intrigue_word?: string;
}

export interface KinAbroadList extends StatecraftResult {
  abroad?: KinAbroadEntry[];
  in_my_court?: KinAbroadEntry[];
  day?: number;
  tasks?: { key: string; label: string; days: number }[];
  spy_tasks?: { key: string; label: string; days: number }[];
}

export interface CouncilBook {
  seats: CouncilSeat[];
  day?: number;
  title_id?: string;
  envoys?: CouncilEnvoys;
  /** C6a: the spymaster's staff (spy_staff.book_view; empty on a failure). */
  spies?: Partial<SpyStaffView>;
  tidings?: string[];
  dungeon_tidings?: string[];
  error?: string;
}

export interface DungeonCapacity {
  held: number;
  effective: number;
  cap: number;
  cells: number;
  status: 'normal' | 'crowded' | 'packed';
  load_ratio: number;
  overflow: number;
  overflow_commoners: number;
}

export interface DungeonFate {
  fate: string;
  label: string;
  available: boolean;
  why_not: string;
  /** `price` only: what he may buy his freedom with. */
  options?: { arg: string; label: string }[];
}

export interface DungeonPrisoner {
  cid: string;
  name: string;
  /** a woman held (the window's she/her) */
  fem?: boolean;
  captor_top: string;
  war_id: string;
  since_day: number;
  days_held: number;
  worth: number;
  worth_line: string;
  /** cell | house | seat */
  place: string;
  room: string;
  room_name: string;
  /** war | escape | '' */
  cause: string;
  kin: { cid: string; name: string }[];
  ransom: { inst_id: string; state: string; arrive_day: number } | null;
  fates: DungeonFate[];
  /** His rank word (Count, Duke…), when the server sends one. */
  rank?: string;
  /** Live room for house-arrest visitors and close-guard state. */
  live_room?: string;
  live_room_name?: string;
  guarded?: boolean;
  guard_upkeep_d?: number;
}

export interface DungeonEscape {
  esc_id: string;
  cid: string;
  name: string;
  fem?: boolean;
  day: number;
  alarmed: boolean;
  search: { available: boolean; why_not: string };
  found: boolean | null;
  home: boolean;
}

/** THE DOCKET (matters epic; backend/db/matters.py). A matter is a VIEW over
 *  its source's own store; its id is derived from the source ('fiscal:…',
 *  'inst:…', 'case:…', 'prisoner:…', 'cause:…', 'sentence:…', 'motion:…'). */
/** GET /api/justice/orders (crime-flow G, justice_api._person_orders). */
export interface PersonOrdersView {
  ok: boolean;
  /** Face to face with the lord now (never from the road). */
  here: boolean;
  /** His servant: a key asked back is handed over at once. */
  servant: boolean;
  /** dungeon.can_arrest: `ok` with lawful / cause / warning, or `reason` (court_only: out of reach). */
  arrest: { ok: boolean; reason?: string; lawful?: boolean; cause?: string; deed_id?: string; warning?: string;
    court_only?: boolean; in_talk?: boolean };
  /** 'appoint' | 'dismiss' | '' ; `why` when it waits; `current` his justice's name ('' none). */
  justice: { can: string; why: string; current: string; reach?: string };
}
export interface MatterChoice {
  id: string;
  label: string;
  enabled?: boolean;
  /** Why a disabled choice cannot be taken (a witnessed kiss is no crime
   *  to press). */
  why_not?: string;
  /** Irreversible on its own (Past as Deeds: only "Bring them to answer" of
   *  a witnessed deed) - when present it overrides the verb's `armed`. */
  armed?: boolean;
  /** A choice that needs its own argument (a priced ransom's sum): the
   *  docket cannot supply it - the choice's own book does. */
  options?: unknown[];
}
export interface MatterVerb {
  id: string;
  label: string;
  enabled: boolean;
  why_not: string;
  choices?: MatterChoice[];
  /** Irreversible: the chip is two-step. */
  armed?: boolean;
  /** crime-flow C3: a plain line of what the verb does (shown on hover). */
  hint?: string;
}
export interface MatterStake {
  cid: string;
  name: string;
  side: 'for' | 'against';
  why: string;
}
export interface Matter {
  id: string;
  kind: string;
  source: string;
  line: string;
  lede?: string;
  glyph?: string;
  source_label?: string;
  about: string[];
  title_id: string;
  raised_day: number;
  due_day: number;
  cost_of_ignoring: string;
  stakes: MatterStake[];
  unknown_stakes?: number;
  verbs: MatterVerb[];
  motion: { kind: string; args: Record<string, unknown> } | null;
  tabled: boolean;
  deferred_until?: number;
  /** week | month | later | set_aside — computed server-side when present. */
  band?: string;
  /** THE COUNCIL'S ADVICE (an absent sitting, db/council_recs.py): the table
   *  put it, divided, and left it for the lord's seal. Present only on a card
   *  a pending recommendation overlays. */
  council_rec?: MatterCouncilRec | null;
  /** The source's own facts, by kind (a match's parties, an appeal's
   *  stance - deed reactions P6). Read defensively: any field may be absent. */
  ref?: MatterRef;
  /** bf1104 WP-A: the lord's answer rides in a letter (every verb disabled meanwhile). */
  on_road?: MatterOnRoad | null;
  /** bf1104 WP-A: whom a decision must be written to (null = it acts at once). */
  letter_to?: MatterLetterTo | null;
  /** bf1104: the last answer reached its person and could not be done. */
  answer_failed?: { to_name: string; reason: string; day?: number } | null;
}

/** bf1104 WP-A: an answer in the post (db/matter_post.decorate). */
export interface MatterOnRoad {
  to_cid: string;
  to_name: string;
  letter_id: string;
  verb: string;
  choice?: string | null;
  sealed_day?: number;
  days_left?: number;
}
/** bf1104 WP-A: the soul a decision goes to, and how ('deferred': it lands on arrival;
 *  'self': the kind's own letter carries it at once; 'pending': the instrument answer). */
export interface MatterLetterTo {
  cid: string;
  name: string;
  route?: 'deferred' | 'self' | 'pending';
}
/** bf1104 WP-A: a matter as a letter carries it (matters_for / a letter's `matters`). */
export interface LetterMatterRow {
  id: string;
  line: string;
  lede?: string;
  kind: string;
  source: string;
  source_label?: string;
  due_day?: number;
  verbs: MatterVerb[];
  letter_to?: MatterLetterTo | null;
  on_road?: MatterOnRoad | null;
}
/** bf1104 WP-A: an answer the lord's letter carried. */
export interface LetterMatterAnswer {
  matter_id: string;
  verb: string;
  choice?: string | null;
  line?: string;
  landed?: boolean;
  failed?: boolean | string;
  /** ORDERS TRAVEL (matter_post.seal_orders): a justice order it carried; `matter_id` is its key. */
  order?: boolean;
  kind?: string;
  key?: string;
}

/** ORDERS TRAVEL (user 2026-11-26; db/matter_post.order_gate): one of the nine
 *  justice routes answered that its officer is not in the lord's room. NOTHING
 *  HAS HAPPENED: the order is sealed in a letter to `letter_to` (POST
 *  /api/letter/send `orders`) and acts when it reaches him (ui/orderByLetter.ts). */
export interface OrderByLetter {
  ok: false;
  reason: 'by_letter';
  letter_to: { cid: string; name: string };
  prefill: string;
  order: { key: string; kind: string; args: Record<string, string> };
  /** crime-flow C2/C3: 'by_letter'; `why` - why the page could not carry it (abed, away, busy). */
  route?: string;
  why?: string;
}

/** crime-flow C2/C3: the officer is elsewhere in the keep and the lord's page carries the sealed
 *  order to him now (matter_post._by_page) - `line` says so; no letter, no composer. */
export interface OrderByPage {
  ok: true;
  reason: 'by_page';
  route: 'by_page';
  line: string;
  bearer_name?: string;
  officer_name?: string;
  officer_place?: string;
  order?: { key: string; kind: string; args: Record<string, string> };
}

/** An order riding to its officer, and the last one that did not land (/api/deeds rows, /api/deed). */
export interface DeedOrderRiding { kind: string; to_name: string }
export interface DeedOrderFailed { kind: string; to_name: string; reason: string }

/** One soul of a match contract, as the lord knows it (contracts._summary). */
export interface ContractParty {
  cid: string;
  name: string;
  role: 'proposer' | 'counterparty' | 'subject' | 'guardian' | string;
  side: 'ours' | 'theirs' | string;
  knows: boolean;
  answered: boolean;
  /** yes | submitted | bargained | no | '' */
  answer: string;
  /** talk | envoy | letter | word | own | '' */
  channel: string;
  /** '' | 'open' */
  appeal: string;
  minor: boolean;
  in_flight: boolean;
  reached: boolean;
  for?: string;
  for_name?: string;
  is_you?: boolean;
}

export interface MatterRef {
  // a match contract (source 'contract')
  iid?: string;
  state?: string;
  parties?: ContractParty[];
  pair?: { cid: string; name: string; is_you?: boolean }[];
  from_cid?: string;
  own?: boolean;
  ended_day?: number;
  lapsed?: boolean;
  // an appeal (kind 'appeal')
  cid?: string;
  name?: string;
  role?: string;
  ask?: string;
  child?: string;
  child_name?: string;
  target_cid?: string;
  target_name?: string;
  stance?: string;
  why?: string;
  sealed?: boolean;
  appeal_seq?: number;
  [key: string]: unknown;
}
export interface MatterCouncilRec {
  key: string;
  verdict: 'carried' | 'rejected' | 'tied' | string;
  tally: { for: number; against: number; abstain: number };
  voters: { name: string; vote: 'for' | 'against' | 'abstain' | string; reason: string }[];
  advised_day: number;
  /** "the council advised, 3rd of March" */
  advised: string;
  /** "The council would carry it: 6 for, 3 against." */
  line: string;
  by: string;
}
export interface MattersAgendaItem {
  matter_id: string;
  kind: string;
  args?: Record<string, unknown>;
  tabled_day?: number;
  on_floor?: boolean;
  title_id?: string;
  /** Set aside to a later sitting (in-sitting Defer): listed, not waiting. */
  deferred_until?: number;
  /** The day's sitting matter baked at dawn (not a tabled item): its own
   *  line, and it cannot be moved or untabled from the agenda. */
  line?: string;
  baked?: boolean;
}
export interface MattersView {
  ok?: boolean;
  reason?: string;
  matters: Matter[];
  agenda: MattersAgendaItem[];
  council: { next_day: number | null; day_name?: string; days_away?: number | null; seated?: boolean | null } | null;
  notes: string[];
  today?: number;
  /** The lord's own ambitions (matters epic P7): the goals the forge gave
   *  him, never shown anywhere before. */
  aims?: string[];
  /** A CHILD LORD's docket (regency_rule, 11-05): what his regent decided in his
   *  name, as told to him in the regent's letters - decided, never asks. */
  regent_decided?: { cid: string; name: string; line: string; day?: number | null }[];
}
export interface MatterActResult {
  ok: boolean;
  reason?: string;
  lines?: string[];
  /** crime-flow C3: "Open a case" on a brought crime - the case it now is. */
  case_id?: string;
  /** A witnessed deed's "Confront them" (Past as Deeds D5): the soul to go
   *  and face — the docket points the lord at them; the matter stays. */
  confront?: { cid: string; name: string; deed_id?: string; reason?: string };
  /** C8, the council's ultimatum answered: its outcome, and the succession
   *  a yielded last seat raised (the HUD's read is the one that acts on it). */
  outcome?: string;
  succession?: SuccessionPayload | null;
  game_over?: GameOverPayload | null;
  moved?: boolean;
  /** bf1104 WP-A: reason 'by_letter' - nothing happened; write it to letter_to. */
  letter_to?: { cid: string; name: string };
  route?: 'deferred' | 'self';
  matter_id?: string;
  verb?: string;
  choice?: string | null;
  prefill?: string;
  /** reason 'by_pending' - a statecraft instrument: answer it in the Letters window. */
  inst_id?: string;
  /** A ceremony dub before the lord (knights_make._dub_kneel): the knight-to-be
   *  is booked down on one knee in homage, turned to him; risen after rise_ms. */
  kneel?: { cid: string; manner: string; toward: string; rise_ms: number };
}
/** One matter of this talk (GET /api/parley/matters; db/matters.py
 *  _matter_window_row). The parley's Matters window draws it in the docket's
 *  dress (bug inbox 10-21 eve); the fields past `verbs` may be absent from an
 *  older server - read them defensively. */
export interface ParleyMatter {
  id: string;
  line: string;
  /** The soul of this talk the matter is about. */
  cid: string;
  name: string;
  verbs: MatterVerb[];
  /** The matter's whole line (the card's lede, else its line). */
  full?: string;
  /** The source's label ("the council", "a petition"...). */
  source?: string;
  /** Who brings it to the lord: a council rec's mover / chair / officer in the
   *  talk, else the soul of the talk. */
  asks?: { cid: string; name: string };
  /** The council's advice, when an absent sitting divided on it. */
  vote?: ParleyMatterVote | null;
  /** True for a council recommendation. */
  is_rec?: boolean;
  /** The source's own ask key, when it has one (an appeal's). */
  ask?: string;
  /** The card's kind ('inquiry'...) and its source ref; a case's card carries
   *  `ref.case_id` (its id is `case:<case_id>`) - the Matters window then
   *  shows its case file (cases C5e-1). */
  kind?: string;
  ref?: { case_id?: string; [k: string]: unknown };
}
export interface ParleyMatterVote {
  key: string;
  verdict: 'carried' | 'rejected' | 'tied' | string;
  line: string;
  tally: { for: number; against: number; abstain: number };
  voters: { name: string; vote: 'for' | 'against' | 'abstain' | string; reason: string }[];
  advised: string;
}

export interface MattersSummary {
  count: number;
  due_soon: number;
  top_line: string;
}

export interface DungeonView {
  ok: boolean;
  reason?: string;
  prisoners: DungeonPrisoner[];
  escapes: DungeonEscape[];
  tidings: { day: number; line: string; esc_id: string | null }[];
  /** Sentenced souls in the lord's gaol (read-only), when the server sends them. */
  sentenced?: { cid: string; name: string; line?: string; until_day?: number }[];
  capacity?: DungeonCapacity;
}

/** Every Finances II lever's envelope. Failures carry `reason` (the arms and
 *  trains modules say `error`); the rest is the module's own fields. */
export interface FinanceResult {
  ok: boolean;
  reason?: string;
  error?: string;
  note?: string;
  /** finance_policy.set_policy: the officer's stance, a server enum. */
  objection?: 'none' | 'grumbles' | 'refuses_until_council';
  objector?: string | null;
  [key: string]: unknown;
}

/** finance_loans.creditors_for — one lender who would lend. */
export interface EconomyLoanOffer {
  kind: string;
  cid: string;
  name: string;
  exists: boolean;
  ceiling_d: number;
  rate: number;
  terms_text: string;
  gift_rate: number;
  refuses: boolean;
  place_id: string;
  title_id: string;
  /** Coin conservation (10-25): what the lender truly holds to lend, and whether it is less than he
   *  would otherwise offer (lenders lend only what they hold). */
  capacity_d?: number;
  lender_short?: boolean;
  /** Scarcity v2.7: terms, and a PROJECT loan's work. */
  lender_name?: string;
  term_days?: number;
  instalments?: number;
  monthly_service_d?: number;
  for_work_key?: string;
  work_name?: string;
  work_county?: string;
  work_cost_d?: number;
  work_error?: string;
}

/** A merchant train's log entry (merchant_travel train_log). */
export interface EconomyTrainLog {
  kind: string;
  day: number;
  trip_id: string;
  line: string;
  good?: string;
  lots?: number;
  title_id?: string | null;
}

/** One held title in the Economy book: LedgerView's row plus every module's
 *  view (null when a module is absent or its view failed). Pence are ints. */
/** One county's stores (Commodities W1, finance_sweep.economy_view `stores`). */
export interface EconomyStores {
  county_id: string;
  name: string;
  band: 'plenty' | 'enough' | 'lean' | 'dearth' | 'famine' | string;
  weeks_left: number;
  weeks_to_harvest: number;
  /** Economy round 2: share (%) of this month's food need the gardens and forage cover. */
  gardens_pct?: number;
  /** Economy round 2: how much less (%) spoils in the county's store for the steward's care. */
  rot_cut_pct?: number;
  stock: { good: string; name: string; units: number; price_d: number; trend: number }[];
  industries: { kind: string; level: number; settlement: string; manned: boolean; idle_days: number; lacks: string[] }[];
  /** Scarcity v2.4: the trades the land could carry, unbuilt (industry kinds). */
  potential?: string[];
  /** 'port' | 'potential' (could build a harbour) | ''. */
  harbour?: string;
  /** Ore of an unbuilt mine potential, by kind. */
  potential_ore?: Record<string, string>;
  /** Scarcity v2.15 B (econ_step.folk_view): the county's common folk and church purses and their
   *  last settled month. */
  folk?: EconomyFolk;
  /** Scarcity v2.5: what the folk want and whether they get it. */
  wants?: {
    needs: { met: number; of: number; items: { good: string; name: string; met: boolean }[] };
    comforts: { met: boolean; items: { good: string; name: string; met: boolean }[] };
    luxuries: { good: string; name: string; met: boolean; site: 'built' | 'potential' | '' | string }[];
    luxuries_met: number;
    all_met: boolean;
    render_pct: number;
    /** 2026-10-26: the wage rise a content county's craftsmen earn (econ_step). */
    wage_pct?: number;
  };
}

/** The county's common folk (econ_step.folk_view); pence are ints. */
export interface EconomyFolk {
  folk_d: number;
  church_d: number;
  /** The last settled month ('' before the first). */
  month: string;
  /** The month's wage for the town's craft work, title -> folk. */
  wage_d: number;
  weekly_wage_d: number;
  /** The town's board they paid for, and what it came to. */
  food_bought_d: number;
  food_bill_d: number;
  /** Board they could not pay for (they ate anyway: poverty). */
  short_d: number;
  short: boolean;
  /** v2.19: since the market became the folk's, `comforts_d` is the market DUES the lord took on what they
   *  bought, and `va_d` the worth of the wares their workshops made last month (theirs to sell). */
  comforts_d: number;
  month_food_d: number;
  month_va_d: number;
  va_d?: number;
}

/** Commodities W2-3: one run of a wain or the cog (carts.view / cogs.view `last`). */
export interface VehicleRun {
  good?: string;
  units?: number;
  from?: string;
  to?: string;
  net_d?: number;
  day?: number;
  outcome?: string;
}

/** One of the lord's wains, or his cog, as the steward runs it. */
export interface VehicleView {
  id: string;
  carter?: string;
  carter_name?: string;
  master?: string;
  master_name?: string;
  /** home | out | returning | idle_no_carter (a cog: the same, at sea) */
  state: string;
  where?: string;
  good?: string;
  units?: number;
  last?: VehicleRun | null;
  runs?: number;
  earned_d?: number;
  /** A cog (2026-10-26): it may be sold now (at its quay, idle), and what the sale would bring. */
  sellable?: boolean;
  sale_d?: number;
}

/** carts.view / cogs.view for one title. */
export interface VehiclesView {
  cap?: number;
  cost_d?: number;
  upkeep_d?: number;
  carts?: VehicleView[];
  cogs?: VehicleView[];
}

/** Adjustable paid standing tier retinue for Dukes, Kings, and Emperors. */
export interface TierRetinueView {
  tier: string;
  max_banners: number;
  banners: number;
  pct: number;
  pct_next: number | null;
  wage_per_banner: number;
  cost_month: number;
  cost_month_after: number;
  erosion_mult: number;
  missed_months: number;
}

export interface EconomyTitle {
  id: string;
  name: string;
  tier: string;
  /** Commodities W1: the stores of each county of the title (absent on older backends). */
  stores?: EconomyStores[] | null;
  /** Commodities W2: the lord's wains (absent on older backends). */
  carts?: VehiclesView | null;
  /** Commodities W3: the lord's cog (absent on older backends). */
  cogs?: VehiclesView | null;
  treasury_d: number;
  treasury_s: string;
  /** fix1 B1 (2026-10-25): the commons pay the coin render out of their own purse. What the last
   *  account asked of them, what they paid, what they could not, and the mine's own share. */
  render_month?: string;
  render_due_d?: number;
  render_paid_d?: number;
  render_short_d?: number;
  render_mine_d?: number;
  larder: string | null;
  tax_rate: string;
  arrears_months: number;
  county_id: string;
  expenses_est_d: number;
  works?: {
    title_id: string;
    counties: {
      county_id: string;
      name: string;
      active: {
        key: string;
        name: string;
        weeks: number;
        weeks_done: number;
        weeks_left: number;
        stalled: number;
        cost_d: number;
        paid_d: number;
        remaining_d: number;
        corvee: boolean;
        /** Scarcity v2.4: paid monthly as it rises. */
        months?: number;
        inst_d?: number;
        inst_n?: number;
        /** Owed and unpaid now (a missed instalment). */
        due_d?: number;
        /** The next payment and when it falls: 'owed' now, at the next 'month', or on 'finish'. */
        next_d?: number;
        next_on?: 'owed' | 'month' | 'finish' | string;
        place_name?: string | null;
        visit_id?: string | null;
        slot_index?: number | null;
        where_text?: string | null;
        build_stage?: number;
      } & WorkDoes | null;
      built: ({ key: string; name: string; condition: number; effect_intact: boolean } & WorkDoes)[];
      startable: Record<
        string,
        {
          name: string; cost_d: number;
          /** What is paid to begin (the first instalment; the whole cost for a work under a month). */
          half_d: number;
          weeks: number; corvee: boolean; ok: boolean; reason: string | null;
          first_d?: number; months?: number; inst_d?: number;
          /** Where it would stand ("in Ashby", "at the bridge on the road from A to B"); '' when it cannot. */
          where_text?: string;
        } & WorkDoes
      >;
      /** Not in the view yet — shown when the payload carries it. */
      produce?: string[];
    }[];
  } | null;
  policy?: {
    title_id: string;
    policy: { table: string; repairs: string; alms: string; wage_cap: number; works_auto: string; focus?: string; trade_good?: string };
    policy_next: Partial<{ table: string; repairs: string; alms: string; wage_cap: number; works_auto: string; focus: string; trade_good: string }> | null;
    renown: number;
    band: 'empty' | 'lean' | 'sound' | 'rich' | null;
    band_fact: string;
    tallage: Record<string, { available: boolean; reason: string; days_left: number; unrest: number }>;
    /** v2.19 A: whether a survey may be ordered now ('ordered': one stands; 'cooldown': surveyed lately). */
    survey?: Record<string, { ordered: boolean; available: boolean; reason: string }>;
  } | null;
  audit?: {
    audit_pending: boolean;
    audit_due_day: number | null;
    audit_by: string | null;
    last_audit: { day: number; by: string; clean: boolean; found: number; total_pence: number } | null;
    found_total_pence: number;
    found_count: number;
    /** Not in the view yet — the book enables Audit when either is sent. */
    chancellor_cid?: string;
    chancellor_name?: string;
    auditors?: { cid: string; name: string; office?: string }[];
  } | null;
  arms?: {
    title_id: string;
    retinue: number;
    retinue_next: number | null;
    /** Knights II K1: no cap any more — always null (the coin is the limit). */
    cap: number | null;
    base_cap: number | null;
    barracks: boolean;
    /** A knight's own wage (pence a month); the lance's men are paid besides. */
    wage_each: number;
    /** Pence a month for all the household knights, lances and all. */
    cost_month?: number;
    drill: string;
    drill_next: string | null;
    drill_levels: { key: string; cost: number; edge: number }[];
    walls: number;
    walls_max: number;
    patrol: number;
    escort: number;
    in_hall: number;
    bill: { retinue: number; drill: number; total: number };
    bill_after: { retinue: number; drill: number; total: number };
    treasury: number;
    arrears_months: number;
    facts: string[];
    marshal_ask: FinanceMotion | null;
    /** The month's wages of the hired companies (finance_military.view). */
    company_bill?: number;
    /** Adjustable standing tier retinue (Duke/King/Emperor; absent or max_banners=0 for Counts). */
    tier_retinue?: TierRetinueView | null;
  } | null;
  roads?: {
    counties: {
      county_id: string;
      name: string;
      /** Scarcity v2.11: the number only with a marshal of high martial; else null and a band. */
      banditry: number | null;
      baseline: number | null;
      trend: number;
      patrol: number;
      walls: number;
      robbed_month: number;
      render_mult: number | null;
      band?: string | null;
      stale?: boolean;
    }[];
  } | null;
  /** Scarcity v2.11: the county's temper in words. */
  unrest_band?: string | null;
  unrest_trend?: number | null;
  /** Scarcity v2.12: foreign lifeline cargoes the steward asks about. */
  lifeline_offers?: LifelineOffer[];
  debts?: {
    debts: {
      key: string;
      creditor_cid: string;
      creditor: string;
      owed_d: number;
      opened_day: number;
      is_loan: boolean;
      kind: string;
      principal_d: number;
      rate: number;
      day_due: number | null;
      due_text: string;
      next_due_d: number;
      /** Scarcity v2.7: a project loan's work and terms. */
      for_work_key?: string;
      work_name?: string;
      work_county?: string;
      work_status?: 'built' | 'building' | 'idle' | '' | string;
      lender_name?: string;
      instalments?: number;
      monthly_service_d?: number;
      gift_d: number;
      gage_county: string;
      gage_name: string;
      gage_active: boolean;
      missed_day: number | null;
      pressed: boolean;
    }[];
    total_owed_d: number;
    offers: EconomyLoanOffer[];
    /** Fixed narration when every lender in reach has nothing to lend. */
    no_lender_note?: string;
    tidings: string[];
  } | null;
  trains?: {
    max_trains: number;
    live: {
      trip_id: string;
      good: string;
      good_name: string;
      lots: number;
      value_d: number;
      origin_county: string;
      origin_name: string | null;
      dest_county: string;
      dest_name: string | null;
      leg: number;
      legs: number;
      escort: number;
      sponsored: boolean;
      mine: boolean;
    }[];
    robbed_month: EconomyTrainLog[];
    arrived_month: EconomyTrainLog[];
    /** Gone with trade pays its way (10-25): a county keeps its dues out of what it pays. Always 0. */
    dues_pending: { title_id: string; pence: number; day: number; trip_id: string }[];
    dues_pending_d: number;
    /** Trade pays its way: goods bought at market (the county paid) and sold abroad (the county was
     *  paid), this month so far; and the last month struck. */
    imports_month?: { lots: number; pence: number };
    exports_month?: { lots: number; pence: number };
    trade_last_month?: { in_lots: number; in_d: number; out_lots: number; out_d: number };
  } | null;
  /** The officers' standing asks, keyed by office (finance_sweep.after_commit). */
  officer_goals: Record<string, FinanceMotion> | FinanceMotion[];
  proposal: FinanceMotion | null;
  renown: number;
  unrest: number;
}

/** One county on the Economy map (finance_api.get_econ_map). */
export interface EconMapCounty {
  /** plenty | enough | lean | dearth | famine */
  band: string;
  /** realm_knowledge tier: 1 = known (band only), 2 = real figures. */
  tier: number;
  /** Chief surplus goods, by name (tier 2 only). */
  goods?: string[];
  /** The county price of a batch of bread, pence (tier 2 only). */
  bread_d?: number;
}

/** GET /api/finance/econ_map — only counties the lord knows are present. */
export interface EconMapView {
  counties: Record<string, EconMapCounty>;
}

/** GET /api/faith_policy (rulers_api / faith_policy.list_for): one held county. */
export type FaithPolicyKind = 'tolerate' | 'encourage' | 'enforce';
export interface FaithPolicyRow {
  title_id: string;
  county_id: string;
  county: string;
  policy: FaithPolicyKind;
  official: string;
  official_name: string;
  old_faith: string;
  folk: { faith: string; name: string; share: number }[];
  majority: string;
  same_faith: boolean;
  asked: boolean;
  shocked: boolean;
  /** quiet | grumbling | thieving | riot - a band, never a number */
  unrest_band: string;
  /** conversion O1: a chapel of another faith seeding this county, if one stands */
  chapel?: { faith: string; faith_name: string; day: number } | null;
  /** '' = the lord may found one now */
  chapel_why_not?: string;
  chapel_cost_d?: number;
}

/** GET /api/player/faith/self_acts (marriage_player). */
export interface FaithSelfAct {
  ok: boolean;
  reason?: string;
  faith?: string;
  faith_name?: string;
  titles?: string[];
}
export interface FaithSelfActs {
  ok: boolean;
  declare_faith?: FaithSelfAct;
  declare_realm_faith?: FaithSelfAct;
  /** conversion C7: take the faith most of your folk keep (counties = those it calms). */
  take_people_faith?: FaithSelfAct & { counties?: string[] };
  /** conversion O3: an atheist realm takes its church's holdings (every county it can, in one act). */
  seize_church?: FaithSelfAct & { counties?: { tid: string; county: string; name: string; church: number; redeem: number }[]; coin?: number };
}

/** GET /api/world/faith_map (rulers_api.build_faith_map) — county id ->
 *  faith id, only for counties the lord knows; `faiths` names those shown. */
export interface FaithMapView {
  counties: Record<string, string>;
  /** conversion O4: where the lord knows a county well and its folk mostly keep ANOTHER faith than
   *  its lord's, that faith (county id -> faith id). */
  folk?: Record<string, string>;
  faiths: { id: string; name: string; symbol: string }[];
}

/** GET /api/finance/economy (finance_sweep.economy_view). */
/** One of the lord's barns (castellans.barns_view, 2026-10-26): what it holds, what his household keeps
 *  back, what the county's folk would buy and can pay for. */
export interface BarnView {
  fort_id: string;
  name: string;
  county: string;
  county_name: string;
  heads: number;
  goods: Record<string, number>;
  reserve_pd: number;
  surplus_pd: number;
  sell_price: Record<string, number>;
  room: Record<string, number>;
  folk_can_pay_d: number;
}

export interface BarnsView {
  title_id: string;
  /** The standing order in force, and the one waiting for the next account (null when none). */
  barn_sales: string;
  barn_sales_next: string | null;
  stores_focus: boolean;
  barns: BarnView[];
  /** The standing order on seed corn lent from the barns (free | customary | refuse), and the pending one. */
  seed_loans?: string;
  seed_loans_next?: string | null;
}

/** GET /api/towns/book (db/towns_book.py). Every figure is what a head REPORTED on a day. */
export interface TownsBookHead {
  cid: string;
  style: string;          // "Reeve" | "Mayor"
  name: string;           // "" when the lord does not know it
  since_day: number;
  since_s: string;
  known: boolean;
}
export interface TownsBookReport {
  day: number;
  date_s: string;
  by_cid: string;
  by_style: string;
  by_name: string;        // "" when the lord does not know it
  render_d: number;
  render_s: string;
  prev_render_d: number | null;
  prev_render_s: string | null;
  robbed_d: number;
  robbed_s: string;
  /** "seen": what the lord's own eyes saw on a visit (Living Towns 7b), not a head's account. */
  by?: 'seen';
  by_s?: string;
}
export interface TownsBookPlace {
  id: string;
  name: string;
  kind: 'City' | 'Town' | 'Village';
  seat: boolean;
  head: TownsBookHead | null;
  report: TownsBookReport | null;
  /** Both set only when the head's account and what the lord saw differ (a lying head). */
  reported?: TownsBookReport | null;
  seen?: TownsBookReport | null;
  market: { weekday_s: string; next_day_iso: string; next_date_s: string; today?: boolean } | null;
  /** The place's weekly day of rest (its faith's): null when none is kept or it is a secret faith. */
  rest: { weekday_s: string; full: boolean; hour: number } | null;
  /** The place's liberties (db/town_liberties.py): held or not, and one fixed line of how or why not. */
  liberties?: { key: string; label: string; held: boolean; note: string }[];
  /** A City only (db/city_life.py): its quarters, their guilds, the Cathedral, the day the masters sit. */
  city?: TownsBookCity | null;
  /** The town's dealt character (db/town_character.of): stored data, read through `character_lines`. */
  character?: Record<string, unknown> | string | null;
  /** That character as short plain facts (town_character.facts): its trade, patron, custom... */
  character_lines?: string[];
  /** Its monthly fortune (db/town_growth.py, blob["fortune"]): null until the first month stamps it. */
  fortune?: TownsFortune | null;
}
/** A town's fortune as town_growth stamps it once a month: the state and its short reason keys
 *  (fed/lean/hungry, quiet/grumbling/thieving/riot, purse/poor/comforts/no_comforts,
 *  ravaged/bandits/siege, the trade keys and the per-town knocks). The client words them. */
export interface TownsFortune {
  state: 'THRIVING' | 'HOLDING' | 'FAILING';
  reasons: string[];
  day: number;
}
/** A person the book names only when the lord knows the name (`name` is '' otherwise). */
export interface TownsBookPerson {
  cid: string;
  name: string;
  known: boolean;
}
export interface TownsBookGuild {
  key: string;
  name: string;           // "Smiths", "Carpenters and Coopers"
  shops: number;
  master: TownsBookPerson | null;
}
export interface TownsBookQuarter {
  key: string;            // the layout district: Commercial | Temple | Industrial | Port | Residential
  name: string;           // "the Craft Quarter"
  guilds: TownsBookGuild[];
}
export interface TownsBookCity {
  quarters: TownsBookQuarter[];
  cathedral: { name: string; bishop: TownsBookPerson | null } | null;
  sits: { weekday_s: string; hall: string } | null;
}
export interface TownsBookView {
  county: { id: string; name: string } | null;
  today_s: string;
  places: TownsBookPlace[];
  next_account: { day_iso: string; date_s: string };
}

/** GET /api/towns/place/<id> (db/towns_book.place_view, B10): one place's drill-ins. */
export interface TownsSoul {
  cid: string;
  /** The true name only when the lord knows it; '' otherwise. */
  name: string;
  known: boolean;
  /** What he may call the soul: the name, else a stranger's look ("A baker"). */
  label: string;
  /** Fixed words: "his wife", "keeps the Old Crank", "of one of the first families". */
  what: string;
}
export interface TownsBuilding {
  id: string;
  name: string;           // the structure's kind name ("Bakery", "Simple Tavern #3")
  title: string;          // its painted sign ("Dewi's Bakery"), '' when it has none
  kind: string;           // its charter subcategory
  district: string;       // its charter category
  keeper: { cid: string; name: string; known: boolean; label: string } | null;
}
export interface TownsMatter {
  id: string;
  line: string;
  source_label: string;
  glyph: string;
  band: string;
  due_day: number;
  due_s: string;
}
/** What a work does and keeps costing (finance_works.work_benefits / work_upkeep: the engine's own numbers). */
export interface WorkDoes {
  benefits?: string[];
  upkeep?: string;
  upkeep_d?: number;
}
export interface TownsWorkOffer extends WorkDoes {
  key: string;
  name: string;
  cost_d: number;
  first_d: number;
  months: number;
  weeks: number;
  corvee: boolean;
  ok: boolean;
  reason: string;
  /** Where the work would stand: the place the order names. */
  where_text?: string;
  place_id?: string | null;
}
export interface TownsWorks {
  county_id: string;
  /** The seal the order goes out under ('' when he holds none for the county). */
  title_id: string;
  /** The county's work in hand when it is of this place's kind. */
  active: {
    key: string; name: string; weeks: number; weeks_done: number; weeks_left: number; stalled: number;
    cost_d: number; paid_d: number; remaining_d: number; next_d: number; next_on: string; corvee: boolean;
    place_name?: string | null; visit_id?: string | null; slot_index?: number | null;
    where_text?: string | null; build_stage?: number;
  } & WorkDoes | null;
  /** The county's work in hand when it is of ANOTHER kind (its builders are there). */
  elsewhere: {
    key: string; name: string; weeks_left: number;
    where_text?: string; place_id?: string | null; place_name?: string | null;
    visit_id?: string | null; slot_index?: number | null;
  } | null;
  built: ({ key: string; name: string; condition: number; effect_intact: boolean; where_text?: string } & WorkDoes)[];
  offers: TownsWorkOffer[];
  /** Works of this kind the land itself does not allow (no river, no mine...): counted only. */
  barred: number;
}
export interface TownsPlaceView {
  id: string;
  name: string;
  kind: 'City' | 'Town' | 'Village';
  county_id: string;
  circle: { household: TownsSoul[]; notables: TownsSoul[] };
  places: TownsBuilding[];
  matters: TownsMatter[];
  works: TownsWorks;
  fortune?: TownsFortune | null;
}

export interface EconomyView extends Omit<LedgerView, 'titles'> {
  titles: EconomyTitle[];
  /** The lord's barns and his standing order for selling their surplus (2026-10-26). */
  barns?: BarnsView | null;
  /** Scarcity v2.11: the lord's own realm as his council reports it (null with no player). */
  intel?: CouncilIntel | null;
  /** finance_state.tidings — fixed narration, newest last. */
  tidings: string[];
  dungeon_tidings?: string[];
  decisions: { day: number; title_id: string; kind: string; args: Record<string, unknown>; by: string; ok: boolean }[];
  /** The acute matter per title, when one stands. */
  matters: Record<string, FinanceMotion & { day?: number }>;
}

/** A worn stained garment reported on HUD / room payloads. */
export interface StainedGarment {
  item_id: string;
  slot?: string;
  name?: string;
  kind: 'blood' | 'intimacy' | string;
  at_min?: number;
}

export interface PlayerHud {
  /** Fine position within the current space, when one is stored. */
  pose?: { kind: string; ref: string; x: number; z: number; station?: string | null } | null;
  /** True while the player skulks — cleared server-side when caught. */
  sneaking?: boolean;
  /** Light level where the player stands ('pitch' | 'dark' | 'dim' | 'lit' | 'bright'). */
  light_level?: string | null;
  /** True while the player carries a lit candle, lantern, or torch. */
  carrying_light?: boolean;
  /** Worn hood state and visibly stained worn garments. */
  has_hood?: boolean;
  hood_up?: boolean;
  stained_worn?: StainedGarment[];
  stained_carried?: StainedGarment[];
  /** Set once the player is dead (survives browser reloads). */
  game_over?: GameOverPayload | null;
  /** A succession waiting on the player (survives browser reloads). */
  succession?: SuccessionPayload | null;
  player: {
    id: string;
    name: string;
    gold: number;
    is_noble: boolean;
    age: number | null;
    stress: number;
    health: number;
    piety: number;
    military_strength: number;
    traits: string[];
    gender: string;
    /** The player's OWN hidden Vampire trait (V2) — never an NPC's. */
    is_vampire?: boolean;
    has_hood?: boolean;
    hood_up?: boolean;
    stained_worn?: StainedGarment[];
    stained_carried?: StainedGarment[];
    /** His own baked 3D body ({key, ready, palette}), as /api/room serves indoors; null when none. */
    body?: { key: string; ready: boolean; palette?: unknown } | null;
    carrying_infant_id?: string | null;
    carrying_infant_name?: string | null;
    carrying_infant?: RoomInfant | null;
  };
  titles: { id: string; name: string; tier: string }[];
  liege: { realm: string; id: string | null; name: string | null } | null;
  heir: { id: string; name: string; line: number } | null;
  religion: string | null;
  /** Your own castle — the HUD's "Your keep" shortcut. */
  home: { id: string; name: string } | null;
  location: { chain: HudChainLink[]; nav: HudNav; presumed: boolean };
  counts: { family: number; known: number; memories: number };
  /** Non-null while the player is on the road. */
  journey: {
    to: string;
    to_name: string;
    minutes_remaining: number;
    hours_remaining: number;
    days_remaining: number;
    /** A voyage (take-ship): set by the server, so the HUD never guesses it from a class. */
    by_sea?: boolean;
    mode?: string;
  } | null;
  date: string;
  time: string;
  weather?: WeatherNow;
  /** The player's live fight (Epic B), or null — a reload restores the
   *  fight strip from this. */
  fight?: FightState | null;
  /** What the lord would fight with if steel were drawn (arms.weapon_of):
   *  `weapon` is 'fists' when he carries none. */
  arms?: { weapon: string; label: string } | null;
  /** His own condition (Epic B): the honest line and its worst severity
   *  (0 = none) — the physician and keep-to-bed chips read it. */
  condition?: { line: string; worst: number } | null;
  /** The lord's live vitals strip (health, energy, stress, piety, optional thirst + condition chips). */
  needs?: NeedsPayload | null;
  /** Compact war alert counts + headline for the HUD War tab badge. */
  war_alert?: WarAlertSummary | null;
  /** Structured captivity / ransom summary when the player is held captive. */
  captivity?: CaptivityCard | null;
}
export type HudPayload = PlayerHud;

/** One line of a fight's log (db/fight.py): `text` is the server's FIXED
 *  narration from the dice — never a voiced line. `say` (B8) is the one
 *  voiced line a fight carries: the taunted foe's answer, model-written
 *  (absent when the model was silent — never a stock line). */
export interface FightLine {
  n: number;
  actor: string;
  move: string;
  target: string;
  band: string;
  sev: number;
  down: boolean;
  dead: boolean;
  text: string;
  say?: string;
}

/** One fighter in the public fight state. */
export interface FightFighter {
  cid: string;
  name: string;
  side: 'a' | 'b';
  aim?: string;
  weapon: string;
  prot?: number;
  shield?: boolean;
  conds?: { trait?: string; cond?: { kind?: string; sev?: number } }[];
  is_player: boolean;
  down: boolean;
  held_by: string;
  out: boolean;
  dead: boolean;
  yielded: boolean;
  fled: boolean;
  spared?: boolean;
  sev_taken?: number;
  sev_dealt?: number;
  /** The foe who struck him last (the server aims his next Strike there). */
  last_struck_by?: string;
}

export type FightMove =
  | 'strike' | 'guard' | 'taunt' | 'restrain' | 'flee' | 'yield'
  | 'spare' | 'finish' | 'shout' | 'feed';

/** One responder hammering on a barred door to reach an active fight. */
export interface FightDoorBatterer {
  cid: string;
  name?: string;
  from_room?: string;
  progress?: number;
}

/** The public part of the player's fight (fight._public_state). */
export interface FightState {
  fight_id: string;
  kind: string;
  room_id: string;
  /** Exchanges fought so far (at most 5). */
  exchange: number;
  /** Who has the jump on exchange 1: a side ('a' / 'b') or a fighter's cid
   *  (db/fight._is_surprised — 'b' catches side a, anything else side b). */
  surprise?: string;
  drew_first?: string;
  /** Who started it, for the end hooks (a plot's ambush: plot_id, target_id). */
  meta?: { plot_id?: string; target_id?: string } & Record<string, unknown>;
  /** A foe yielded to the player: Spare / Finish are his only chips. */
  awaiting_yield: boolean;
  available_moves: FightMove[];
  /** Barred exits block Flee; door_batterers tracks responders forcing barred doors. */
  exits_barred?: boolean;
  can_shout?: boolean;
  can_feed?: boolean;
  feed_targets?: string[];
  door_batterers?: FightDoorBatterer[];
  /** Whom a Taunt now would be aimed at (B8: his chosen foe, else the one
   *  who struck him last, else the first standing foe). */
  taunt_at?: string;
  a: string[];
  b: string[];
  fighters: Record<string, FightFighter>;
  ended: boolean;
  ended_by?: string;
  winner_side?: string;
  log?: FightLine[];
  case_id?: string;
}

/** A fight's end (fight._build_outcome). */
export interface FightOutcome {
  fight_id: string;
  kind: string;
  room_id: string;
  ended_by: string;
  winner_side: string;
  drew_first: string;
  fighters: Record<string, {
    side: string; sev_dealt: number; sev_taken: number; dead: boolean;
    fled: boolean; yielded: boolean; spared: boolean; restrained: boolean;
    weapon: string; struck_yielding: boolean;
  }>;
}

/** Every fight route answers in this shape (a refusal: ok false + reason). */
export interface FightResult {
  ok: boolean;
  reason?: string;
  interactive?: boolean;
  exchange?: number;
  lines?: FightLine[];
  state?: FightState | null;
  ended?: boolean;
  outcome?: FightOutcome | null;
  player_died?: boolean;
  /** A challenge: whether it was taken up. */
  accepted?: boolean;
  /** A trial fight's settlement. */
  trial?: { case_id: string; verdict: string; winner: string; loser: string } | null;
}

/** A body lying in the room (Epic B, db/bodies.bodies_in). */
export interface RoomBody {
  cid: string;
  name: string;
  state: string;
  since_min: number;
  /** The dead soul's figure (the same bundle a roster entry carries). */
  figure?: FigureBundle | null;
  is_noble?: boolean;
  /** Where it lies on open ground (P2.1a: the body's `spot:`); absent in a room. */
  x?: number;
  z?: number;
}

/** One thing on a body that may be taken (arms.loot_list). */
export interface LootItem {
  item_id: string;
  id: string;
  name: string;
  value: number;
  kind: string;
  slot?: string | null;
  g?: string | null;
  good_key?: string | null;
  worn: boolean;
}

export interface CircleRow {
  id: string;
  /** Masked to a descriptor ('A shepherd') until the name is truly known. */
  name: string;
  named?: boolean;
  relation: string | null;
  roles: string[];
  tier: number;
  met: boolean;
  /** Where they LIVE, coarsely — for grouping the Known list. */
  home?: string | null;
  location: { text: string; nav: HudNav } | null;
  is_noble: boolean;
  deceased?: boolean;
  /** Birthdate (ISO) and age — for sorting kin oldest-first in the family tree. */
  dob?: string | null;
  age?: number | null;
  /** Family group: shares an exact birthdate with another child of the same
   *  womb — a twin (birth spacing forbids anything closer than ten months).
   *  WHOSE twin (the lord's, or another sibling's) the chart works out from
   *  the birthdates. */
  twin?: boolean;
  /** Size of that birth: 2 = twins, 3 = triplets, 1 = a single birth. */
  litter?: number;
}

export interface CirclePayload {
  group: string;
  rows: CircleRow[];
  /* The server still sends a family-group `you` block (birthdate, twin flag) —
     it seated the player among his siblings in the old hand-built card tree.
     Nothing reads it now: the intro and the dossiers both draw the pedigree
     from /api/character/{cid}/tree, which carries its own ordering. The
     endpoint stays (probes and a spec pin it); the dead client type does not. */
}

/** One soul on the family tree — the root, or anyone hanging off it. */
export interface TreeRoot {
  id: string;
  /** Masked to a shape ('a noble lady') when `named` is false. */
  name: string;
  named: boolean;
  gender: string;
  dob: string | null;
  /** Date of death, when it is known — the chart draws `1020–1063` from it. */
  died: string | null;
  age: number | null;
  deceased: boolean;
  is_noble: boolean;
  /** The house or seat they belong to. */
  house: string | null;
  /** Their parents, restricted to the ids ALSO DRAWN on this tree: the chart
   *  hangs a child from the union of the two, or from the one it can see. */
  parents: string[];
  /** No sheet behind them yet — a name and a kin edge and nothing else. Sent
   *  always, not only under debug: it is a fact about the world. */
  placeholder?: boolean;
}

/** How a card hangs off the tree. `via` names the card it hangs from. */
export type TreeRel =
  | 'grandparent'
  | 'parent'
  | 'spouse'
  | 'widow'
  | 'concubine'
  | 'patron'
  | 'betrothed'
  | 'sibling'
  | 'sibling_spouse'
  | 'child'
  | 'child_spouse'
  | 'grandchild';

export interface TreeNode extends TreeRoot {
  /** Shares an exact birthdate with another soul of the same womb — birth
   *  spacing forbids closer. Whose twin is the chart's to say. */
  twin: boolean;
  /** Size of the birth this soul shares (2 = twins, 3 = triplets, 1 = single). */
  litter?: number;
  rel: TreeRel;
  /** The id of the card this one hangs off: the root for the near relations,
   *  the parent for a grandparent, the sibling/child for their spouses and
   *  the child for a grandchild. */
  via: string;
  /** Drawn ONLY because the debug toggle lifted the fog — the lord does not in
   *  truth know of this soul. Never present on a normal call. */
  debug_only?: boolean;
}

/**
 * A marriage (or a keeping) between two souls drawn on the tree — the thing the
 * chart hangs its knot and its children from.
 *
 * `widowed` names the SURVIVOR in `a`; `concubine` names the concubine in `a`
 * and her patron in `b`. Every other status is symmetric.
 */
export interface TreeUnion {
  a: string;
  b: string;
  status: 'wed' | 'widowed' | 'former' | 'concubine';
  /** When it began, if the chronicles say. Orders a lord's several matches. */
  since: string | null;
}

export interface FamilyTreePayload {
  root: TreeRoot;
  /** True when the player may not know this soul's kin at all: nodes is []. */
  veiled: boolean;
  nodes: TreeNode[];
  /** Every pair among the drawn souls that stands in a union. */
  unions: TreeUnion[];
}

/**
 * One dated line in a soul's years. `kind` says where it came from — a birth,
 * marriage or death fact (`life`); a long-term memory (`memory`); something
 * done in play (`journal`); a turning point out of a shared history
 * (`moment`); a friendship, rivalry or affair marked by its year (`bond`).
 */
export interface TimelineEntry {
  year: number;
  date: string | null;
  /** The date as it is read aloud: "June 1064", or "1064" when only the year is known. */
  label: string;
  title: string;
  body: string | null;
  kind: 'life' | 'memory' | 'journal' | 'moment' | 'bond';
  about: { id: string; name: string } | null;
}

/** A soul's years, already sorted ascending by year then date, server-side. */
export interface TimelinePayload {
  name: string;
  entries: TimelineEntry[];
}

export interface RealmRow {
  id: string;
  name: string;
  tier: string;
  /** The Word W7d: `known: false` = a lord he has never been told of. */
  holder: { id: string; name: string; known?: boolean } | null;
  capital: { id: string; name: string; type: string; x: number | null; y: number | null } | null;
  relation: 'mine' | 'liege' | 'neighbour' | null;
}

export interface JournalEntry {
  id?: string;
  summary: string;
  type: string | null;
  date: string | null;
  importance: number | null;
  about: string[];
  place: string | null;
  /** The whole memory, when it is longer than `summary`. */
  narrative?: string | null;
  /** The deed this memory was dealt from, when it has one ("Open the deed"). */
  deed_id?: string;
}

export interface IntroSlide {
  key: string;
  heading: string;
  body: string;
  /** Set on spotlight slides — the character being drawn, and whether they are kin. */
  char_id?: string;
  kin?: boolean;
  /** Which tour the spotlight belongs to ('kin' | 'bond' | 'council'); the
   *  server picks the prose portrait ('bond' among them) from it. */
  group?: string | null;
  /** The "You" slide: render the player's own dossier, but no 3D dip. */
  self?: boolean;
  /** The Faith slide: a faith sigil glyph, shown in place of the portrait. */
  faith_symbol?: string;
  /** The Realm slide: the lord's county (a County LocationNode id — the map's
   *  polygon key) and the neighbours the slide text names, in its order. A
   *  frozen payload from an older world carries neither: no map focus. */
  county_id?: string;
  neighbour_ids?: string[];
}

export interface IntroPayload {
  slides: IntroSlide[];
  home: { county_id: string | null; x: number | null; y: number | null; name: string | null } | null;
  world_name: string;
  /** True when the chronicle was written by the LLM (vs the grounded template). */
  generated?: boolean;
  /** The lord themselves — hangs their portrait on the narrative (non-character) slides. */
  player?: { id: string | null; name: string | null } | null;
}

/** The developer x-ray dump (GET /debug_dump) — deliberately loose. */
export interface DebugDump {
  id: string;
  node: Record<string, unknown>;
  /** Their secrets, from the Deed store (db/secret_store.read); absent from
   *  an older server. */
  secrets?: Array<{
    text: string;
    kind: string | null;
    with: string | null;
    since: string | null;
    known_to: string[];
  }>;
  /** The exact room, from the live map and from the graph edge. */
  where?: {
    live: { id: string; name: string | null; type: string | null; building_id?: string | null } | null;
    edge: { id: string; name: string | null; type: string | null; building_id?: string | null } | null;
    chain: string[];
  };
  /** The mood their wisp would show right now — computed, never stored. */
  mood?: string | null;
  /** The six needs bars at this moment, plus live flag; null for thin/unlisted souls. */
  needs?: DebugNeeds | null;
  /** DEBUG ONLY: a pregnancy from the moment of conception (lifecycle_engine.
   *  pregnancy_of, raw) - the normal card keeps it hidden until it shows at
   *  five months. null when not with child; absent from an older server. */
  pregnancy?: Record<string, unknown> | null;
  feelings_toward_player: Record<string, number> | null;
  player_feelings_toward_them: Record<string, number> | null;
  relationships_out: DebugRel[];
  relationships_in: DebugRel[];
  /** Their memory stores with full TEXT (HAS_MEMORY leaves the rel lists). */
  memories?: DebugMemory[];
  /** The mirror: what other souls remember about them. */
  memories_about_them?: DebugMemoryAbout[];
  /** Friends / lovers / rivals, both directions, with the met gate. */
  bonds?: DebugBonds;
  /** Their private romantic type (db/taste.py) — derived, never stored;
   *  null when it could not be read. */
  taste?: DebugTaste | null;
  rel_table_count: number;
}

/** One ranked axis of a soul's type. */
export interface DebugTasteAxis {
  axis: string;
  /** 1 = the loudest. */
  rank: number;
  weight: number;
  /** The human value: the ordinal label, or the loved categorical value. */
  prefers: string | null;
  /** Categorical axes only; null on an ordinal axis. */
  loathes: string | null;
}

export interface DebugTaste {
  axes: DebugTasteAxis[];
  /** Preferred age gap in years (target minus them). */
  age_offset: number;
  /** taste_score(this soul -> the lord); null for the lord himself. */
  fit_to_player: number | null;
  /** True on the PLAYER's own dump: the lord has no rolled type (his
   *  wizard Tastes steer the forge, not a sheet); axes are then empty. */
  player?: boolean;
}

export interface DebugNeeds {
  health?: number | null;
  energy?: number | null;
  stress?: number | null;
  piety?: number | null;
  /** Vampires only (V2): absent/null for a mortal. */
  thirst?: number | null;
  conditions?: string[];
  live?: boolean;
}

/** One end of a friend/lover/rival bond, and whether the pair have MET. */
export interface DebugBond {
  id: string;
  name: string | null;
  met: boolean;
}

export interface DebugBonds {
  friends_out: DebugBond[];
  friends_in: DebugBond[];
  lovers_out: DebugBond[];
  lovers_in: DebugBond[];
  rivals_out: DebugBond[];
  rivals_in: DebugBond[];
}

export interface DebugMemory {
  id: string;
  type: string;
  text: string | null;
  /** The long prose behind an edge memory's one-line `text`. */
  narrative?: string | null;
  date: string | null;
  time: number | null;
  importance: number | null;
  resonance: number | null;
  about_id: string | null;
  about_name: string | null;
  /** Every soul the memory is about; about_id/about_name is the first. */
  about_names?: string[];
}

export interface DebugMemoryAbout {
  holder_id: string;
  holder_name: string | null;
  type: string;
  text: string | null;
  date: string | null;
}

export interface DebugRel {
  type: string;
  props: Record<string, unknown>;
  other_label: string | null;
  other_id: string | null;
  other_name: string | null;
  other: Record<string, unknown>;
}

export interface RegardBar {
  key: 'opinion' | 'trust' | 'fear' | 'attraction';
  label: string;
  /** How well you can read this feeling — sets the bar's look. */
  state: 'known' | 'acquaintance' | 'stranger';
  /** A specific vibe phrase, only for 'known'; null otherwise. */
  word: string | null;
  /** A blurred region on a 0..1 track; null for a 'stranger'. */
  band: { lo: number; hi: number } | null;
}

/** Both switches must be on: the world was forged with faces, and this machine wants them. */
export interface PortraitsSetting {
  machine: boolean;
  world: boolean;
  effective: boolean;
  queued: number;
  /** This machine is short on VRAM, so portraits default OFF here. */
  low_vram?: boolean;
  /** The Vulkan build: the painter cannot run, the toggle is greyed. */
  gpu_blocked?: boolean;
  /** Why: 'vulkan' or 'api' (a cloud dialogue model with no local painter). */
  blocked_by?: 'vulkan' | 'api' | null;
  /** Who paints: NanoGPT's z-image-turbo, local ComfyUI, or nobody. */
  painter?: 'nanogpt' | 'comfy' | 'none';
  /** Under NanoGPT: the subscription's portraits left today, and whether the
   *  player allows paying per portrait from their balance. */
  nanogpt_quota?: { subscribed: boolean; images_left: number | null; paid_ok: boolean } | null;
}

/** The painters' state. `painting` is true only during a drain (a model swap). */
export interface PortraitsStatus {
  painting: boolean;
  done: number;
  total: number;
  queued?: number;
  error?: string | null;
}

/**
 * A soul's face, and when there isn't one, WHY.
 *  ready    — painted
 *  queued   — met, but awaiting the painters (they work while the lord sleeps)
 *  painting — a drain is running now
 *  none     — a stranger (no memory of that face), or portraits are switched off
 */
export interface PortraitView {
  state: 'ready' | 'queued' | 'painting' | 'none';
  url?: string;
  /** False on the Vulkan build: the face shows, but no repaint is possible. */
  can_reroll?: boolean;
}

export interface DossierPayload {
  id: string;
  name: string;
  tier: number;
  relation: string | null;
  portrait?: PortraitView;
  /** If this soul had an opening-slide sketch, which one — for the 'i' button. */
  intro_aspect?: 'kin' | 'council' | null;
  is_noble: boolean;
  /** A council officer's household — commoners in law, gentle-born in standing
   *  (plans/household-roles.md). Shown where a noble shows "Noble". */
  gentle_born?: boolean;
  roles: string[];
  titles: string[];
  heirships: { title: string; line: number }[];
  religion: string | null;
  /** The faith kept out of sight. Only ever non-null on the player's OWN card —
   *  nobody else's hidden creed is the server's to hand over. */
  secret_religion: string | null;
  /** Jealousy J1: how jealous a heart, as a word (easy-hearted ... consumed) - only for the lord's own
   *  card or one he knows well (inner circle); null otherwise. Never a number. */
  jealousy?: string | null;
  /** Temporary states worn on them right now — "Drunk", "Wounded", "Grieving".
   *  Empty when there are none, and empty when the player cannot see. */
  bearing: string[];
  /** Whose service they are in ("Chancellor to Count Hugh of Holloway"), or null. */
  serves: string | null;
  /** Exact for the inner circle; a blurred "about 30" for acquaintances. */
  age: number | string | null;
  /**
   * A babe in arms (server-side `db/ages.py` is_infant on the TRUE age).
   * A flag and not an age comparison on purpose: `age` above is blurred for
   * anyone outside the inner circle, so the number on the page cannot be
   * trusted to answer this. Regard bars and trait chips are withheld for
   * one — she has neither yet.
   */
  infant?: boolean;
  /** Full birthdate — inner circle only; null (masked) for strangers/acquaintances. */
  birthday: string | null;
  gender: string | null;
  /** With child — only once it SHOWS (she does not know it herself before that),
   *  and only to someone who has met her. null otherwise. */
  pregnancy?: { months: number; due: string } | null;
  appearance: string | null;
  /** The body itself — build, bearing, the marks of the years. Prose, beside
   *  `appearance` (the face) and `clothing` (the dress). */
  physique: string | null;
  /** The same body as labelled rows (Height, Build, Hair...) for the
   *  Appearance section's "in full" list; [] when unseen. Older servers omit it. */
  physique_rows?: { label: string; value: string }[];
  clothing: string | null;
  traits: string[];
  /** What the body shows — visible to anyone who has looked at them. */
  physical_traits?: string[];
  /** Always a word-estimate ("Seems hale"), never the raw score — a body is
   *  read, not audited, even by kin. Ledger access covers gold and levies. */
  stress: string | null;
  health: string | null;
  piety?: string | number | null;
  piety_word?: string | null;
  /** The ledger's own words (fmt_lsd) for the inner circle, a band word
   *  ("a modest purse") at KNOWN, null when not known. Never arithmetic. */
  gold: string | number | null;
  /** A number for the inner circle, a band word at KNOWN, null unknown. */
  military_strength: string | number | null;
  /** The five skills as the lord may read them (skills.dossier_skills). */
  skills?: DossierSkill[];
  marital?: MaritalView | null;
  /**
   * NPC->player regard as one FUZZY BAR per feeling. The band is a region on a
   * 0..1 track (never a number); it is tight for a confidant ('known'), a wide
   * haze for an 'acquaintance', and absent for a 'stranger' (a greyed
   * placeholder). All blurring is done server-side.
   */
  their_regard_bars: RegardBar[];
  badges: { friend?: boolean; rival?: boolean; lover?: boolean };
  location: { text: string; nav: HudNav } | null;
  /** Worn on the face, readable by anyone: live when you share a room
   *  ('now'), else the look they wore when you last saw them ('last_seen');
   *  null if you've never laid eyes on them (or they are dead). */
  mood?: { word: string; when: 'now' | 'last_seen' } | null;
  family: { relation: string; id: string; name: string }[];
  /**
   * The bonds that are not blood: who they count a friend, a lover, a rival.
   * Drawn on the card as faces, where the kin LIST used to be — the family tree
   * button carries the kin now, and a bond is a face before it is a row.
   * `portrait` is null when no likeness has been painted yet.
   */
  relationships?: {
    id: string;
    name: string;
    kind: 'friend' | 'lover' | 'rival';
    portrait: string | null;
  }[];
  memories: { summary: string; date: string | null; narrative?: string | null }[];
  /** The player's OWN memories — sent only on his own card ([] on every other). */
  own_memories: { summary: string; narrative: string | null; date: string | null; type?: string }[];
  items: { name: string; value: number; bonus: string }[];
  deceased?: boolean;
  died_on?: string | null;
  cause_of_death?: string | null;
  /** The player's own favourite mark (★). null/absent on your own page. */
  starred?: boolean | null;
  /** The clergy's Legitimise favour — present ONLY on the lord's own baseborn
   *  child (absent, never null, everywhere else). `reason` is the refusal the
   *  petition would give right now (no clergy near, too little piety), null
   *  when it would go through. */
  legitimize?: { cost: number; piety: number; reason: string | null };
  /** Paternity: present ONLY when the lord knows this soul's Secret Child
   *  deed. `cid`/`name` empty when he knows the child is not its legal
   *  father's but not whose; `suspected` when he only believes it (heard). */
  true_father?: { cid: string; name: string; suspected: boolean; named_father?: boolean };
  /** OI-1096: godparents / godchildren recorded on `godparent` deeds. */
  godparents?: { id: string; name: string; deed_id?: string }[];
  godchildren?: { id: string; name: string; deed_id?: string }[];
  /** Vampire lineage & turned age — present only when known to the viewer (own card or exposed). */
  sire_info?: {
    sire_cid?: string | null; sire_name?: string | null; turned_by?: string | null;
    turned_day?: number | null; turned_age?: number | null; apparent_age?: number | null;
    childer?: { cid: string; name: string }[]; inherited?: boolean; dormant?: boolean;
  } | null;
  /** Deeds known of this soul and seen of the lord (C5b). No longer sent:
   *  the Deeds window holds them (plans/deeds-window.md). */
  deeds?: DossierDeeds;
  /** How many deeds about this soul the lord knows - the dossier's Deeds
   *  button (disabled at 0). Absent from an older backend. */
  deeds_known?: number;
  /** DEEDS BOOK P5.3: dooms spoken on this soul that the lord holds, as plain
   *  record lines ("Doomed for theft at your moot, 1067: a fine."), newest
   *  first. The same line whether the doom was right or wrong. */
  public_record?: { deed_id: string; line: string; minute: number }[];
  /** C5 (player_api, only when not empty): this soul and the lord's own
   *  schemes - the plots they share with him, and the one he lays against them. */
  intrigue?: { in_my_plots: string[]; targeted_by_my_plot: string } | null;
  /** Scarcity v2.15 P5 (soul_spend.concerns_of): what they are saving for and what they went
   *  without last month - fixed narration; ABSENT unless the lord knows them well enough
   *  (kin, council, courtiers at the seat, a warm bond) and there is something to say. */
  concerns?: {
    goal?: { kind: string; text: string; saved_d: number; saved_s: string; target_d?: number; target_s?: string; pct?: number; line: string };
    unmet?: string[];
  };
  /** Scarcity v2.19 C1: a manor bought of their lord, with its courtesy style ("of X Manor"); absent when none. */
  manor?: { name: string; style: string };
  /** Their repute as the lord knows it (deeds.infamy_word: "talked of",
   *  "of ill repute", "notorious") — a READ, absent when they have none. */
  infamy_word?: string;
  /**
   * The things a soul only ever DISCLOSES — what they want, what they hold dear,
   * their likes, the line they will not cross, the old hurt, the secret. Each
   * appears only once the player has actually LEARNED it; `intimate` marks the
   * three that are never given by station or blood, only confided.
   */
  soul_rows?: { key: string; label: string; text: string; intimate: boolean }[];
  /**
   * Hidden traits the player has positively LEARNED of this soul (a stored
   * quote carries each one — never a whole list from a bare fact edge). Drawn
   * as tags beside `traits`, never merged into them. [] on the player's own card.
   */
  known_hidden_traits?: string[];
  /** The player's OWN hidden traits — sent on his own card only, absent on every other. */
  hidden_traits?: string[];
  /**
   * His own card only: each hidden trait -> who has learned it of him: the
   * fact ledger, plus his direct kin as the dialogue prompt's gate judges them
   * (names worn through the usual fog mask). Souls who reach the gate by earned
   * familiarity or warmth are not reckoned, so an empty list means "no one he
   * knows of". null when the ledger could not be read — claim nothing.
   */
  hidden_traits_known_by?: Record<string, { cid: string; name: string }[]> | null;
  /** The lord's OWN page only (Epic B): the honest line about his wounds or
   *  sickness ('' when he is whole). */
  condition_line?: string;
  /** The lord's OWN page only (bug inbox 10-20): what every other page hides
   *  — how he loves, how he speaks, his nature, his ambitions, what he prizes.
   *  Null/absent on every other soul's page (masking is server-side). */
  self_sheet?: {
    sexuality?: string | null;
    voice?: string | null;
    personality?: string | null;
    goals?: string[];
    values?: string[];
  } | null;
  /** What you know of them, and how you came to know it. Monotonic — never lost. */
  facts?: { key: string; via: string; learned: number }[];
  facts_total?: number;
  /** Ledger keys the lord has NOT yet learned of them — what there is to find out. */
  facts_missing?: string[];
  /** What you were TOLD (possibly a lie). Never knowledge, never a tier. */
  claims?: { key: string; claim: string; source_id: string; minute: number }[];
}

/** /api/player/travel's refusal of anything past a short walk: a JOURNEY,
 *  which the route planner plans ('sovereign:plan-journey'). Nothing moved. */
export function isTooFarToWalk(err: unknown): boolean {
  const e = err as { status?: number; detail?: unknown } | null;
  const d = e?.detail as { reason?: string } | null | undefined;
  return e?.status === 409 && typeof d === 'object' && d !== null && d.reason === 'too_far';
}

/** GET /api/player/walk/{id}: the travel door's own judgement, taken without moving. */
export interface PlayerWalkPeek {
  walk: boolean;
  /** The walk's minutes (null for a hop within the same place). */
  minutes: number | null;
  same_place: boolean;
  reason: null | 'on_the_road' | 'too_far' | 'no_road';
}

export interface PlayerTravelResult {
  /** The sally port: seen at the postern; `arrived` is where he now stands (or is held). */
  caught?: { line: string; captive: boolean };
  /** Always null now: the door only walks (journey-ghost). A journey is the
   *  map table's — a long trip is refused with 409 'too_far' instead. */
  journey: { to: string; to_name: string; minutes_total: number; hours: number; days: number } | null;
  /** True when the place named is the one you already stand in: nothing moved. */
  already_here?: boolean;
  minutes: number;
  hours: number;
  days: number;
  segments: string[];
  /** Where the player now stands, once arrived. */
  arrived: { chain: HudChainLink[]; nav: HudNav } | null;
  /** What the walk carried (move_engine.place_player's company lines). */
  events?: string[];
  /** The talk walked with him (P3.7: the move hook's own answer) - core/tierCrossing.afterFootTravel. */
  parley_kept?: boolean;
  date: string;
  time: string;
}

export interface Traveller {
  character_id: string;
  name: string;
  x: number;
  y: number;
  eta_minutes: number;
  /** `from`/`to` (and the path) ride only on the lord's own row and on a
   *  rider whose route the fog allows; any other rider's is {kind, t}. */
  position: { kind: string; from?: string; to?: string; t: number };
  is_player?: boolean;
  /** Journey kind — 'npc_war_host' dresses as an army (war epic M4). */
  kind?: string;
  /** The rider fog (db/rider_fog.py). `name` is already masked: a rider the
   *  lord cannot name arrives as a descriptor ('A count', 'A courier'). */
  known?: boolean;
  /** The post's riders (post_run / post_return) — their own bead. */
  courier?: boolean;
  /** A public trip (a lord's visit); the post and war hosts are not. */
  public?: boolean;
  /** May the map ask for this rider's route (journeyRoute)? */
  route?: boolean;
  /** Where the ride ends — present only when `route` is. */
  to_name?: string;
}

export interface GameOverPayload {
  name?: string;
  cause?: string;
  cause_text?: string;
  born?: string;
  died?: string;
  age?: number | null;
  titles?: string[];
  epitaph?: string;
}

/** One soul at the swearing of fealty (Epic A, A9). `verdict` is null until
 *  he has stood before the lord; `answered` is the lord's chip after it. */
export interface SwearingMember {
  cid: string;
  name: string;
  kind: 'officer' | 'knight' | 'vassal' | string;
  verdict?: 'sworn' | 'grudging' | 'delay' | 'refused' | null;
  answered?: 'raise' | 'seize' | 'release' | null;
}

/** The swearing as the strip draws it (GET /api/swearing/state). */
export interface SwearingState {
  live?: boolean;
  ev_id?: string;
  /** 'swearing' (a count or duke) or 'coronation' (a king). */
  type?: string;
  phase?: string;
  lord?: { cid?: string; name?: string } | string | null;
  regent?: { cid?: string; name?: string } | string | null;
  roster?: SwearingMember[];
  /** The soul now before the lord (awaiting his answer once his verdict is in). */
  current?: string | null;
}

/** Today's swearing, offered to the lord standing in its hall (room payload). */
export interface SwearingHere {
  ev_id: string;
  type?: string;
  hour?: number | string;
  can_convene?: boolean;
  live?: boolean;
  room_name?: string;
  captive?: boolean;
}

export interface GraveEntry {
  cid: string; name: string; born?: string; died?: string; cause?: string;
  age?: number | null; place?: string; epitaph?: string; is_noble?: boolean; x?: number; z?: number;
}
export interface WeddingHere {
  ev_id: string; groom_id?: string; bride_id?: string; groom_name?: string; bride_name?: string;
  officiant_name?: string; hour?: number | string; can_convene?: boolean; live?: boolean; room_name?: string; captive?: boolean;
}
export interface WeddingBeat {
  ok?: boolean; ev_id?: string; phase?: string; awaiting_answer?: boolean; live?: boolean; feast_ready?: boolean;
  objector?: { cid?: string; name?: string; reason?: string } | null;
  narration?: string | null; narrations?: string[]; groom_name?: string; bride_name?: string; officiant_name?: string;
}
export interface HomageDueHere {
  ev_id: string; liege_id: string; liege_name: string; due_day?: number; days_left?: number; can_swear?: boolean; captive?: boolean;
}
export interface GravePrayRes { ok: boolean; piety_delta?: number; stress_delta?: number; already?: boolean; line?: string; reason?: string; }
export interface AnnulmentPetitionRes { ok: boolean; case_id?: string; sitting_day?: number; reason?: string; }
export interface CoronationFeastRes { ok: boolean; tier?: string; coin_d?: number; food_pd?: number; lines?: string[]; hall_feast?: Record<string, unknown>; reason?: string; }
export interface HomageSwearRes { ok: boolean; method?: string; deed_id?: string; narration?: string; reason?: string; }
export interface HomageEnvoyRes { ok: boolean; envoy_cid?: string; envoy_name?: string; reason?: string; }

/** One beat of the swearing: a swearer's turn, or narration only. */
export interface SwearingBeat extends MootBeat {
  awaiting_answer?: string | null;
  verdict?: string;
  swearing?: SwearingState | null;
  convened?: boolean;
  first?: { cid: string; name: string } | null;
  narration?: string | null;
}

/** The book a dead lord leaves in his heir's satchel (Epic A): his own
 *  entries, names as HE knew them, in the living journal's entry shape. */
export interface JournalItemPayload {
  ok: boolean;
  refused?: boolean;
  reason?: string;
  narration?: string;
  item_id: string;
  name: string | null;
  author_cid: string | null;
  author_name: string | null;
  entries: JournalEntry[];
}

/** One soul the player may go on as when his lord dies (Epic A, The Heir). */
export interface SuccessionCandidate {
  cid: string;
  name: string;
  age?: number | null;
  titles?: string[];
  where?: string;
  /** The blood successor of the dead man's highest title — the default. */
  is_default?: boolean;
}

/** GameState.succession while it waits on the player: the clock is held
 *  until he takes up the seat (POST /api/player/succession/ack). */
/** The heir's circle being written before he opens his eyes. */
export interface SuccessionPrep {
  phase: 'idle' | 'meeting' | 'swapping' | 'writing' | 'restoring' | 'done' | 'failed';
  total: number;
  done: number;
  left: number;
  fast_model: boolean;
  error: string | null;
}

export interface SuccessionPayload {
  state: 'pending';
  old_pid: string;
  old_name?: string;
  cause?: string;
  at_minute?: number;
  /** Who is the player RIGHT NOW (the default, or the last pick). */
  new_pid: string;
  candidates: SuccessionCandidate[];
  epitaph?: GameOverPayload;
}

/** One line of the sea's own news with its KIND (backend passage.SeaLine): the client reads
 *  the kind, never the sentence. */
export interface SeaNews {
  kind: 'storm' | 'ashore' | 'pirates';
  text: string;
}

export interface TickPayload {
  /** The lord's own bars after the stride, when the server sent them. */
  needs?: NeedsPayload | null;
  /** A storm, a wreck, pirates of this stride, each with its kind (a voyage only). */
  sea_news?: SeaNews[];
  date: string;
  time: string;
  moved: number;
  events: string[];
  idle_action: { character: string; narration: string } | null;
  travellers: Traveller[];
  /** Set when the player's party journey pauses (stop/event) or completes. */
  journey_interrupt?: JourneyInterrupt | null;
  /** An occupied wait ended or broke this stride (deed epic M5). */
  /** 'ambushed' (Epic C, C2): a plot's blade woke him out of a sleeping
   *  pastime into a fight (the note is the fixed wake line). */
  pastime_interrupt?: { kind: 'complete' | 'confronted' | 'journey' | 'ambushed' | 'breached'; note?: string } | null;
  /** Set once the player is dead — the world no longer advances. */
  game_over?: GameOverPayload | null;
  /** The player's lord died and play passes on: the clock is held until
   *  the succession screen is answered (Epic A). */
  succession?: SuccessionPayload | null;
  weather?: WeatherNow;
  weather_map?: WeatherMap;
}

/**
 * Compact physique bundle for an ACQUAINTED soul — feeds the ghost-figure
 * silhouette (never sent for strangers; the client hashes a stable fallback
 * until the server ships it). Mirrors backend/db/physique.figure_of().
 */
export interface FigureBundle {
  sex?: string;
  age_bucket?: string;
  height_cm?: number;
  shape?: string;
  shoulders?: string;
  waist?: string;
  hips?: string;
  bust?: string | null;
  /** flat | slight | average | round | full (plans/appearance.md M3). Absent
   *  on a sheet rolled before the field existed — read as 'average'. */
  buttocks?: string | null;
  body_fat?: string;
  frame?: string | null;
  stature?: string | null;
}

export interface RoomNpc {
  id: string;
  /** Real name only when met AND named; else a station descriptor
   *  ("A countess", "A miller", "A stranger"). */
  name: string;
  /** Acquaintance (HAS_MET or family) — gates the figure form. Fail
   *  closed: only `met === true` earns a body. */
  met?: boolean;
  /** Abstract name knowledge (KNOWS_NAME or family) — heraldry makes
   *  nobles `named` long before they are `met`. */
  named?: boolean;
  /** Physique bundle (MET souls only) — drives the ghost-figure silhouette. */
  figure?: FigureBundle | null;
  /** What their day has them doing ("At the hearth") — drives stations. */
  activity?: string | null;
  /** Server-computed station kind (db/posture.py) — the SAME truth the
   *  dialogue prompt states as fact; preferred over deriving from
   *  `activity` so screen and speech can never disagree. */
  posture?: string | null;
  /**
   * WHICH furnishing, not just which kind — resolved once per room by
   * db/pose_book and read by the dialogue prompt too, so the screen and the
   * speech cannot name different benches.
   *
   * `station_id` carries the bench slot suffix (`<asset>:b`) and is what
   * SpotManager.claimById takes, verbatim. `verb` is null when the SERVER
   * sat them there rather than the soul choosing it — an assigned posture
   * must never be narrated as a deliberate act (prompt rule 1c). `source`
   * is 'bound' (they chose it, hold their ground), 'assigned' (a re-seat is
   * fine) or 'free' (nothing here serves; fall through to the floor spiral).
   */
  pose?: {
    station_id: string | null;
    asset_id: string | null;
    slot: string | null;
    kind: string | null;
    verb: string | null;
    furniture_name: string | null;
    /** On the bare ground or floor (db/pose_book.hold_floor's noun): the
     *  body sits, kneels or lies there, claiming nothing — drawn at floor
     *  height. Null for everyone else. */
    ground?: 'ground' | 'floor' | null;
    /** A kneel's hands (db/pose_book.KNEEL_MANNERS); null = plain. */
    manner?: 'pray' | 'homage' | null;
    /** Since db/body_truth the room reads the prompt's own precedence, so
     *  three more sources can answer: 'act' (the conversation's acted pose),
     *  'stance' (a mid-scene move_to — no furnishing named) and
     *  'player_pose' (the player's legacy persisted station). */
    source: 'bound' | 'assigned' | 'free' | 'act' | 'stance' | 'player_pose' | 'schedule';
    /** The same stance as `kind` (db/body_truth's name for it). */
    posture?: string | null;
    /** cids of the OTHER souls on the same furnishing — the other half of
     *  the bed, the rest of the bench. */
    sharing?: string[];
    /** THE BIND FIELDS (db/body_truth): which way the body is turned, the
     *  hold's shape and nature, whose body this one sits on (a lap,
     *  astride — no station of its own), and its role in the shape. */
    facing?: 'away' | 'toward' | null;
    facing_to?: string | null;
    /** THE PLACEMENT (wheel poses, db/pose_book): where this body stands in
     *  relation to ONE other — `place_to`'s cid — in front of, behind or at
     *  the side of them, standing or (`place_lying`) lying together. Rides
     *  beside facing/facing_to and is cleared wherever the body walks, claims
     *  a station, follows or is held. The player's own pose (RoomPayload
     *  .player.pose) is this same type and carries it too. */
    place?: 'front' | 'behind' | 'beside' | null;
    place_to?: string | null;
    place_lying?: boolean;
    variant?: string | null;
    nature?: string | null;
    on?: string | null;
    bind_role?: string | null;
    /** The PLAYER's own pose only (P1c): his pose_store floor spot and the
     *  scene it lives in, for the reload. */
    x?: number | null;
    z?: number | null;
    floor_ref?: string | null;
  } | null;
  role: string;
  age: string | number;
  religion: string;
  gold: string | number;
  military_strength: string | number;
  stress: string | number;
  appearance: string;
  traits: string[];
  /** Null for a silhouette — regard is read off a face you cannot see. */
  relations_to_player: { opinion: number; trust: number; fear: number; attraction: number } | null;
  is_noble: boolean;
  /**
   * A SHAPE IN THE DARK (the room lighting epic) — SIGHT since the doors
   * epic WP4: the player cannot SEE this soul (his room is dark or pitch,
   * or she is marked unseen). appearance/station are masked, and posture
   * line, bearing and carried light are blank — but `figure` is kept,
   * because the body must still render: the client draws it near-black and
   * hangs no plate or face on it. Parley stays open.
   */
  silhouette?: boolean;
  /**
   * IDENTITY (doors epic WP4): he does not know WHO this is — a silhouette
   * whose name he has not heard and whose voice he does not know. `name` is
   * "A figure in the dark", met/named/is_noble are false, role/relations
   * are masked, and the dossier is refused ("Too dark to make them out").
   * A silhouette that is NOT unidentified wears her own name and opens her
   * dossier as normal, while her face and dress stay dark.
   */
  unidentified?: boolean;
  /**
   * The light this soul carries in with them after dark (backend
   * light_state.presence_carries — the rule the room's level was scored
   * with): a candle for anyone about in a hall, a passage or out of doors, a
   * torch for a guard on watch. The client puts the flame in their hand.
   * Always null for a silhouette.
   */
  carries_light?: 'candle' | 'torch' | null;
  /** In the roster AND sneaking ⇒ a skulker you have spotted. */
  sneaking?: boolean;
  /** Your own bound page/handmaid (travel epic M5) — the errand menu keys off this. */
  serves_you?: boolean;
  /** Your page's duty state (valet epic) — the command menu words itself by it. */
  page_state?: 'attending' | 'waiting' | 'dismissed' | 'errand' | 'away' | 'asleep';
  /** ANY bound attendant standing in their lord's room (valet epic) — the
   *  client corner-places these instead of parking them at stations. */
  in_attendance?: boolean;
  /** They keep to YOUR heels (a [follow] agreed in parley) — worn as a chip. */
  following_you?: boolean;
  /** The tail is an ARM-IN-ARM walk: staged at the player's side, not the
   *  heel (steerAbreast). Same lane, different choreography. */
  abreast?: boolean;
  /** The walking hold this soul has with the lord, if any (walk-together
   *  P1): 'arm' | 'hold_hands'. The roster's one answer to "do they walk
   *  with me?" - the same predicate as the server's walking_hold_partners. */
  hold?: 'arm' | 'hold_hands' | null;
  /** A held joint pose (the pose epic): the client sets the posture and
   *  holds the pair together until the server says it broke. Its SHAPE and
   *  NATURE ride it (db/bind_rules). */
  pose_with?: HeldPair | null;
  /** Active target CID this NPC is following (player or another NPC). */
  following_cid?: string | null;
  /** They are LEADING the player somewhere (Phase 2 FIX 2) — mirrors following_you. */
  leading_you?: boolean;
  /** Destination details for an active lead on the player. */
  lead?: { dest: string; dest_name: string } | null;
  /** Transient mood (explicit [mood:x] or stress-derived) — lights the wisp's
   *  rim and aura. */
  mood?: string | null;
  /** The temporary states a watcher can SEE on them today (Drunk, Tipsy,
   *  Wounded…) — the dossier's own sight gate; empty for a shape in the
   *  dark. The folio's cast card wears them as chips (parley-ui). */
  bearing?: string[];
  /** The body truth's own phrase for their posture ("seated on the
   *  stool") — the words the dialogue prompt states. Null in the dark. */
  posture_line?: string | null;
  /** Their ONE most important role, for the folio's cast card: their tie
   *  to the lord ("Wife", "Son", "Concubine"), else a council office
   *  ("Steward"), else a household station ("Page"). Null for anyone the
   *  lord cannot put a name to, a shape in the dark, or a generic station. */
  top_role?: string | null;
  /** Babies Epic (Contract D): infant currently carried in this NPC's arms. */
  carrying_infant_id?: string | null;
  carrying_infant_name?: string | null;
  carrying_infant?: RoomInfant | null;
  /** Resolved station (db/outfit_store.station_kind): servant | commoner |
   *  merchant | clergy | officer | martial | noble | ruler. Dyes the CLOTH,
   *  independently of mood — rank is identity, mood is weather. */
  station?: string | null;
}

/** A door's state as door_locks.door_status words it (doors epic). */
export type DoorWord = 'open' | 'closed' | 'barred' | 'locked';

/** One door on the player's floor and its state (RoomPayload.floor_doors).
 *  The facts past `bolt` are the player's own standing at that door (the
 *  door law, doors epic WP2) — absent on older payloads. */
/** The knock pending at the lord's door, as /api/idle/pulse reports it. */
export interface PulseKnock {
  id: string;
  who: string | null;
  room_id: string;
  door_to: string;
  page: { cid: string; name: string } | null;
  expires_min: number;
}

export interface DoorKnockAnswer {
  ok: boolean;
  door?: { to_room_id: string; status: DoorWord; bolted_by_you?: boolean; also?: { to_room_id: string; status: DoorWord; bolted_by_you?: boolean }[] };
  admitted_cid?: string;
  opener?: 'player' | 'page';
  ignored?: boolean;
  reason?: string;
  /** She stays on the threshold (user, 2026-10-12): the talk opens with her
   *  across the open door until he bids her enter. The keys below ride it. */
  at_door?: boolean;
  /** bf1107 D-DOOR-1: the PAGE answered and carries her business to the lord
   *  (door chips), so no threshold talk opens. `narration` rides it. */
  page_relay?: boolean;
  /** The seeker, name masked as the player may know her. */
  partner?: { id: string; name: string } | null;
  /** He walked to the door himself (BC B4.7): the hold that ended, and
   *  whether the book stood him up off his bed or seat. */
  lord_rose?: { rose: boolean; bind?: ActResult['bind'] | null };
  narration?: string;
  /** Always null since 11-30: nothing is written for her (PLAN_opener). */
  speech?: string | null;
  /** Her first word is her own turn: ask it (openerInActiveParley). */
  opener_turn?: boolean;
  roster?: RosterMember[];
  door_parley?: DoorParleyState | null;
}

/** One visitor waiting on the lord's word in his great hall
 *  (arrivals.get_arrivals_state). Names are the lord's own labels. */
export interface ArrivalReception {
  id: string;
  visitor_cid: string;
  name: string;
  known: boolean;
  /** The cried style ("Count of Mortain"), '' when unknown. */
  style: string;
  kind: string;
  reason_label: string;
  seeking_service: boolean;
  sender_name: string;
  party_count: number;
  arrived_min: number;
  prompt_until_min: number;
  is_prompt: boolean;
  /** The herald has cried them in this hall: the lord has HEARD of them. */
  cried_in_hall: boolean;
}

/** GET /api/arrivals/state. */
export interface ArrivalsState {
  in_player_great_hall: boolean;
  in_host_great_hall: boolean;
  receptions: ArrivalReception[];
  player_visit: {
    fort_id: string;
    great_hall_id: string;
    chamber_room_name: string;
    hall_cried: boolean;
    host_decided: boolean;
    host_decision: string;
    host_snubbed: boolean;
    host_away_reason: string;
  } | null;
}

/** POST /api/arrivals/receive: the audience opened server-side. */
export interface ArrivalReceived {
  ok: boolean;
  arrival_id: string;
  visitor_cid: string;
  opinion_delta: number;
  prompt: boolean;
  partner: { id: string; name: string };
  narration: string;
  speech: string | null;
  /** Their first word is their own turn: ask it (openerInActiveParley). */
  opener_turn: boolean;
  roster: RosterMember[];
}

/** GET /api/player/seekers: a seeker at his court he has heard of. */
export interface SeekerAtCourt {
  cid: string;
  name: string;
  is_knight: boolean;
  offer_state: string;
  can_hire: boolean;
  can_refuse: boolean;
  asking_guest_right: boolean;
  guest_right: boolean;
  guest_right_until_day: number;
  /** His own model-written plea for guest-right; '' when none was written. */
  guest_right_plea: string;
}

export interface FloorDoor {
  a: string;
  b: string;
  door: string;
  bolt?: 'yours' | 'far_side' | null;
  /** The room this door bars from within; null = it carries no bar. */
  bar_side?: string | null;
  has_lock?: boolean;
  holds_key?: boolean;
  /** The player stands where he may throw this door's bar. */
  can_bar?: boolean;
}

/** What the walls tell you: a presence cue from an adjoining room. */
export interface AdjacentPresence {
  room_id: string;
  room_name: string;
  /** 'voices' (two or more awake) | 'movement' (one) | 'sleep' | 'none'
   *  (an EMPTY room — the row exists to carry the door's state so the
   *  menu can offer Open/Close; it must draw no presence cue at all). */
  cue: 'voices' | 'movement' | 'sleep' | 'none';
  /** Occupied at an hour when the schedule says nobody should be there. */
  odd: boolean;
  /** Door state (idle v2.1): open = sight passes; closed = hearing cues
   *  only; barred = a bar thrown (or the household's night bar); locked =
   *  an iron lock turned. Absent on older payloads. */
  door?: DoorWord;
  /** Who you SEE through an open door (met-gated names, same masking as
   *  the room roster). Empty unless door === 'open'. */
  occupants?: { id: string; name: string; activity?: string | null }[];
  /** A real (non-whispered) conversation happened in there this tick —
   *  you know it is going on; the words stay theirs. */
  murmur?: boolean;
  /** A thrown bolt on this door (The Stage M2): whose hand holds it.
   *  'yours' offers Unbar; 'far_side' is wood you cannot argue with. */
  bolt?: 'yours' | 'far_side' | null;
  /** Seen across open air (user, 2026-10-19): the open-air neighbour this
   *  room is two hops off through. `door` is then the door between THAT room
   *  and this one, not the player's. Absent / null on a plain neighbour. */
  via_room?: string | null;
  /** 1 = a door of the player's room; 2 = seen through `via_room`. */
  hops?: number;
  /**
   * ROOM-ENTRY PRELOAD (backend db/room_preload): everyone in this
   * same-storey neighbour as the room's own read will show them the moment
   * the player crosses — masked exactly as the roster masks, `figure` only
   * for the met, `pose` from a READ-ONLY resolve of the pose book. Data
   * only: nothing is drawn from it until the threshold (an open door's
   * glimpses excepted, which stand at these same final places). Null when
   * the room is not preloaded (another storey, a door he cannot open).
   */
  preload?: PreloadNpc[] | null;
  /** Babies Epic: preloaded infants in this adjacent room. */
  preload_infants?: RoomInfant[] | null;
  infants?: RoomInfant[] | null;
}

/** One soul of AdjacentPresence.preload — the placement subset of RoomNpc. */
export type PreloadNpc = Pick<RoomNpc,
  'id' | 'name' | 'met' | 'named' | 'figure' | 'activity' | 'posture' | 'pose'
  | 'is_noble' | 'station' | 'sneaking' | 'pose_with' | 'silhouette' | 'unidentified'
  | 'in_attendance' | 'carrying_infant_id' | 'carrying_infant_name' | 'carrying_infant'>;

/** The household reacting to you walking in — or you walking in on THEM.
 *  kind 'drama' is non-committal: nothing has begun until you choose.
 *  kind 'approach' is the reverse: THEY came to YOU (idle engine v2) — the
 *  parley is already committed and their first words ride in `speech`. */
export interface EntryEvent {
  /** (P3.10) `seized`: the hue's catch (npc_id the seizing guard); `hue_running`: the cry runs, no soul (npc_id ""). */
  kind: 'home' | 'bedroom' | 'drama' | 'caught_sneaking' | 'approach' | 'valet' | 'seized' | 'hue_running';
  npc_id: string;
  npc_name: string;
  /** Narrator line for the lower third ("You let yourself in, uninvited…"). */
  narration: string;
  /** The occupant's physical beat (narration) and first words (bubble). */
  action: string;
  speech: string;
  /** The soul has NOT spoken yet (doors WP5 — no canned voice): the parley
   *  is open and their first word is asked for (parleyInterject({opener})). */
  opener?: boolean;
  /** A crime's catch brought the witness into the talk already open. */
  joined?: boolean;
  /** Drama scenes only: who you caught, and what you can do about it. */
  event_id?: string;
  participants?: { id: string; name: string }[];
  /** An 'approach' that is the lord's APPOINTMENT opening (calendar epic):
   *  the parley is already seeded with every attendee present (participants)
   *  and there is NO opening line — the lord called it, he speaks first. */
  appointment?: boolean;
  verbs?: string[];
  /** The soul the page fetched, standing in the room beside him (walks up with the page). */
  companion_id?: string | null;
  /** "…shall I show you the way?" — a deterministic offer to LEAD, carried on
   *  the beat itself. The only way to arm a lead without a generated turn
   *  emitting two brackets, which is far too much weight for the opening of
   *  the game to rest on. */
  lead_offer?: {
    cid: string;
    name: string;
    room_id: string;
    room_name: string;
    label: string;
  } | null;
  /** An officer's ask he walked up to raise in person (finance_elbow's hold,
   *  bug inbox 10-31): the matter as the talk's chip group has it. Its verbs
   *  ride the chips row; picking one ARMS the `matter` token over the pen. */
  matter_offer?: ParleyMatter | null;
  /** A matter whose docket card was HELD for its bearer and is put before the
   *  lord in this talk (db/bearer.py; a walk-up's delivery): the box draws a
   *  gold line naming it (user, 2026-11-03). */
  matter_put?: { id: string; title: string } | null;
}

/** The valet epic: your page's identity + duty state. */
export interface PageStateView {
  page: { cid: string; name: string; kind: 'page' | 'handmaid' } | null;
  state: 'attending' | 'waiting' | 'dismissed' | 'errand' | 'away' | 'asleep' | null;
  where: { room_id: string; room_name: string } | null;
  wait: { where: 'here' | 'without' } | null;
  /** Human phrase for when leave/a post expires ("till the morrow"). */
  until: string | null;
  /** A staged morning greeting waits to be met (probe hook). */
  morning_pending: boolean;
  /** The lord's own bed — where the valet lays out the morning. */
  bed: { room_id: string; structure_id: string } | null;
  /** A Call/attend walk to the lord is under way. */
  walking_to_you?: boolean;
  /** The page stands in the lord's room. */
  in_room?: boolean;
}

/** One page command's result (dismiss / wait / attend). */
export interface PageCmdResult {
  ok: boolean;
  state: string;
  narration: string;
  room_id?: string;
  /** /api/page/call: here | at_once | sent_for | blocked | busy. */
  coming?: string;
}

/** One overheard exchange from a conversation that actually happened this
 *  tick. `lines` carries the whole back-and-forth; `text`/`reply` remain as
 *  the first two lines for older payloads. */
export interface AmbientLine {
  speaker_id: string;
  speaker_name?: string;
  text: string;
  /** The other half of the exchange, if you caught it. */
  reply?: string | null;
  listener_id?: string;
  listener_name?: string;
  /** Full exchange in speaking order ('a' = speaker, 'b' = listener).
   *  A LIVE SCENE also stamps `heard`: false means the line was spoken before
   *  the player was in the room. Other sources omit it entirely. */
  lines?: { who: 'a' | 'b'; text: string; heard?: boolean }[];
  whisper: boolean;
  kind: string; // 'rumor' | 'family' | 'color'
  event_id?: string | null;
  /** Heard through a door while sneaking: words without faces — the ids
   *  are withheld, so play it as a disembodied feed line. */
  overheard?: boolean;
}

export interface RoomItem {
  id: string;
  name: string;
  /** A letter lying here (ltr_ ids): sealed, his own, urgent. */
  letter?: { sealed: boolean; to_you: boolean; urgent: boolean; desk_id?: string };
}

/** A physical item or grouped pile placed in a room (Phase C room_items + Witchcraft props). */
export interface RoomItemPile {
  id: string;
  visual_kind: 'cloth_bundle' | 'letter_scroll' | 'small_parcel' | 'hex_poppet' | 'ward_charm' | 'witch_phial'
    | 'wine_bottle' | 'spiced_wine' | 'honey_mead' | 'strong_cordial';
  craft?: string;
  label: string;
  item_ids: string[];
  items?: { item_id: string; name: string; stain_kind?: string | null; owner_cid?: string }[];
  owner_cid?: string;
  owner_name?: string;
  dye_hex?: string | null;
  stain_kind?: string | null;
  spot?: string;
  x?: number | null;
  z?: number | null;
  /** Optional legacy desk-letter metadata when unified with RoomItem. */
  name?: string;
  letter?: { sealed: boolean; to_you: boolean; urgent: boolean; desk_id?: string };
}
export type RoomPlacedItem = RoomItemPile;

export interface WitchCraftSpec {
  id: string; name: string; tier: 'white' | 'grey' | 'dark' | string; work_min: number;
  ingredients: string[][]; value: number; visual_kind: string;
  toll: { energy: number; stress: number; piety: number; strict_faith?: boolean };
}
export interface WitchStationView {
  ok: boolean; room_id: string; struct_id?: string; valid_room: boolean; is_witch: boolean;
  full_moon: boolean; is_hideout?: boolean; can_claim_hideout?: boolean;
  crafts: WitchCraftSpec[];
  inventory_simples: { item_id: string; name: string; key: string }[];
  stolen_garments: { item_id: string; name: string; taken_from: string; owner_label: string; unwashed: boolean }[];
  queue: StationView;
}
export interface WitchActionResult {
  ok: boolean; reason?: string; narration?: string; craft?: string; item_id?: string;
  delivered?: boolean; mode?: string; effect?: string; trait?: string; target_cid?: string; spot?: string;
  hex_cleared?: boolean; cost?: number; struct_id?: string; room_id?: string; job?: unknown;
  caught?: EntryEvent | boolean | null; catch_event?: EntryEvent | null;
  seen?: boolean; sympathetic?: boolean; full_moon?: boolean; events?: string[];
}
export interface WitchDivinationResult extends WitchActionResult {
  band?: string; accurate?: boolean; quality?: string; clue_kind?: string; clue?: string;
}
export interface WitchStatusView {
  ok: boolean; is_witch: boolean; full_moon: boolean;
  study?: Record<string, unknown>;
  hideouts?: { struct_id: string; room_id: string; kind: string; claimed_min: number }[];
  coven?: { id: string; members: string[]; member_names?: { cid: string; name: string }[] } | null;
  clientele?: Record<string, unknown>[];
}

export interface StationJobItem {
  id: string;
  kind: string;
  item_id?: string;
  name?: string;
  owner_cid?: string;
  owner_name?: string;
  work_min: number;
  done_min: number;
  state: 'queued' | 'working' | 'stalled';
  stain_kind?: string | null;
  meta?: Record<string, unknown>;
}

export interface StationView {
  station_id: string;
  kind: string;
  room_name?: string;
  stalled: boolean;
  stall_reason?: string;
  workers: { cid: string; name: string; role?: string }[];
  items: StationJobItem[];
}

export interface RumourEntry {
  event_id: string;
  text: string;
  freshness: string; // 'a whisper' | 'common talk' | 'an open scandal'
  about_you: boolean;
  about: string[];
  heard_from: string[];
  state: string;
}

export interface WarFactor {
  key: string;
  label: string;
  tone: 'good' | 'bad' | 'warn';
}

/** One war, as the chronicles would tell it (war epic M1). */
export interface WarCard {
  id: string;
  line: string; // "X wars upon Y — an old claim."
  state: string; // "The war goes ill for X." | "The heralds are still on the road."
  holy: boolean;
  can_kings_peace?: boolean;
  kings_peace_why?: string;
  factors?: WarFactor[];
}

/** M6: the YOUR PART card's road to the field. */
export interface WarFront {
  war_id: string;
  at_front: boolean;
  line: string; // "The marshal reckons the hosts will meet within days, near X."
  target_id: string | null; // feed the ORDINARY travel planner
  /** W2b: deterministic open-ground POI or besieged settlement battleground. */
  battleground?: WarBattleground | null;
}

/** Realm Statecraft 1.9: the war card's picture of one war, from the lord's side.
 *  The tide is the one number allowed (a bar position, the terms composer's scale). */
export interface WarView {
  /** Realm Statecraft 3.2/3.4: the lord leads this side, or fights in it as
   *  an ally (orders and terms are the leader's). */
  role?: 'leader' | 'ally';
  ally_line?: string;
  allies?: { ours: string[]; theirs: string[] };
  calls?: {
    pending: { name: string; state: string; line: string }[];
    can_call: boolean;
    has_allies?: boolean;
  };
  tide: { demand: number; white_band: number; tide_line: string };
  clock: {
    age_days: number;
    line: string;
    stage: string;
    stage_line: string;
    fatigue_day: number;
    fatigue_line: string;
    broke: '' | 'ours' | 'theirs' | 'both';
    broke_line: string;
  };
  balance: {
    unknown: boolean;
    ours: number | null;
    theirs: number | null;
    line: string;
    counsel: string;
    risk: string;
  };
  edge: { ours: string[]; theirs: string[] };
  factors?: WarFactor[];
}

/** Realm Statecraft 1.4: the Military book's block for the lord's own host. */
export interface HostOrdersCard {
  mustered: boolean;
  line: string;
  host_id?: string;
  side?: string;
  kind?: string;
  stance?: string;
  at_side?: boolean;
  at_side_line?: string;
  riding_line?: string;
  eta_line?: string;
  /** Order kinds open to this side: advance | hold | withdraw | relieve. */
  kinds: string[];
  /** Enemy forts an attacker may advance on (the goal first). */
  targets: { loc_id: string; name: string; goal: boolean }[];
  command_claimed?: boolean;
  can_take_command?: boolean;
  commander?: string;
}

export interface WarMapCounty {
  status: 'own_war' | 'allied' | 'occupied' | 'besieged' | 'contested';
  label: string; age_days: number; source: string;
}
export interface WarMapSighting {
  loc_id: string; county_id: string; kind: 'host' | 'siege' | 'supply_cart';
  label: string; summary: string; age_days: number; source: string; war_id?: string;
}
export interface WarMapPayload { counties: Record<string, WarMapCounty>; sightings: WarMapSighting[]; }
export interface WarAlertSummary {
  active_wars: number; under_siege: boolean; captive: boolean; pending_offers: number; headline: string;
}
export interface CaptivityPriceDemand {
  id: string; inst_id?: string; captor_name: string; price: string; price_label: string;
  counter_gold: number; delivered_day?: number; expires_day?: number; line?: string;
  answers: { id: string; label: string }[];
}
export interface CaptivityCellActions {
  can_cry_out: boolean;
  cry_why: string;
  can_smuggle: boolean;
  smuggle_cost_d: number;
  smuggle_why: string;
  smuggle_targets: { cid: string; name: string; rel: string }[];
  can_bribe_escape: boolean;
  escape_cost_d: number;
  escape_why: string;
}
export interface CaptivityCard {
  captor_cid: string; captor_name: string; where_id: string; where_name: string;
  ransom_pence: number; days_held: number; days_left?: number | null; days_left_deadline: number | null;
  place?: 'chamber' | 'cell' | 'seat' | string;
  personal_purse: number; county_treasury: number;
  can_pay_personal: boolean; can_pay_treasury: boolean; war_id?: string;
  cause?: string;
  price_demand?: CaptivityPriceDemand | null;
  ransom_locked?: boolean;
  cell_actions?: CaptivityCellActions | null;
}
export type CampActionId =
  | 'send_herald'
  | 'order_storm'
  | 'send_supplies'
  | 'lift_siege'
  | 'bribe_gate'
  | 'raid_supply_carts';
export interface CampActionItem {
  id: CampActionId;
  label: string; disabled?: boolean; title?: string;
}
export interface WarOverview {
  wars: WarCard[];
  truces: string[];
  council?: { eligible: boolean; line: string; causes: { cb: string; def_top: string; line: string; counsel: string }[] } | null;
  prisoners?: { cid: string; name: string; line: string }[];
  my_wars?: {
    war_id: string; side: string; status?: string; losing_badly: boolean; ally?: boolean; ally_line?: string;
    peace_offers?: { inst_id: string; line: string; answers: { id: string; label: string }[] }[];
    demand_line?: string; host?: HostOrdersCard | null; view?: WarView | null;
  }[];
  captive?: boolean;
  captivity?: CaptivityCard | null;
  threats?: WarThreatRow[];
  church?: { call_holy_war: boolean; peace_of_god: boolean; lines: string[] } | null;
  mercy?: boolean;
  your_part?: { war_id: string; line: string; answered: boolean; closed: boolean; front?: WarFront | null; can_bless?: boolean } | null;
}

/** M6: the witnessed field — the WarBar reads this. */
export interface WarFieldState {
  live: boolean;
  phase: string; // none|eve|dawn|oration|station|clash1..3|resolve|aftermath|too_late|done
  war_id: string;
  title?: string;
  banner_line?: string;
  chip?: { id: string; label: string } | null;
  /** 1.4: the host's orders, beside the eve's chip (phase 'camp' carries
   *  them as its own chip). */
  orders_chip?: { id: string; label: string } | null;
  building_id?: string | null;
  reason?: string;
  /** W2a: defensive walls leaguer vs offensive siege camp. */
  mode?: 'defensive' | 'offensive';
  camp_actions?: CampActionItem[];
  /** W2b: open-ground POI or besieged settlement/castle battleground routing. */
  battleground?: WarBattleground | null;
}

/** M6: one scene block — the runner renders exactly what it is handed. */
export interface WarFieldScene {
  phase: string;
  title: string;
  narration: string[];
  speech?: { name: string; text: string }[] | null;
  micro?: string[] | null;
  chips: { id: string; label: string; note?: string | null }[];
  input?: { placeholder: string } | null;
  reenter?: boolean;
  done?: boolean;
}

export interface WarFieldActResult {
  ok: boolean;
  reason?: string;
  line?: string; // the canned deflection, when ok is false
  scene?: WarFieldScene;
  /** C8 (user c8.1): the escalade broke in through a traitor's gate and the
   *  lord fights at the hall doors - an Epic B fight, begun on the server
   *  (war_leaguer._gate_fight_scene). The scene's phase is then 'esc_fight'
   *  and it carries no chips: the fight strip takes the screen. */
  fight?: FightState | null;
  fight_id?: string;
  folio?: TourneyFolioData | null;
}

export interface GatheringHere { kind: 'tournament' | 'hunt'; id: string; title: string; phase: string; building_id: string; can_join: boolean; prompt_text: string; captive?: boolean; }
export interface GatheringGuestRow { cid: string; name: string; road_days?: number | null; ok?: boolean; }
export interface HuntOptions { ok: boolean; modes?: string[]; site_id?: string; own_county?: boolean; poaching_warn?: boolean; companions?: { cid: string; name: string }[]; grand_cost_d?: number; min_lead_days?: number; reason?: string; }
export interface HuntState extends WarFieldState { active?: boolean; kind?: 'hunt'; hunt_id?: string; chip_label?: string; scene?: WarFieldScene | null; }
export interface HuntStartResult { ok: boolean; hunt_id?: string; event_id?: string; building_id?: string; room_id?: string; scene?: WarFieldScene | null; reason?: string; line?: string; lines?: string[]; }
export interface HuntSlipAwayResult { ok: boolean; narration?: string; spotted?: boolean; spotter_name?: string; reason?: string; }
export interface TourneyTierOption { tier: string; coin_d: number; prize_d: number; food_pd: number; ok: boolean; reason?: string; }
export interface TourneyOptions { ok: boolean; tiers?: TourneyTierOption[]; min_lead_days?: number; chest_d?: number; reason?: string; }
export interface TourneyEntrant { cid: string; name: string; noble?: boolean; rank?: string; favour_from?: string; favour_from_name?: string; eliminated?: boolean; champion?: boolean; horse?: string; }
export interface TourneyMatch { bout_id?: string; round?: number; a_cid?: string; a_name?: string; b_cid?: string; b_name?: string; winner_cid?: string; winner_name?: string; status?: string; outrance?: boolean; note?: string; }
export interface TourneyWager { wager_id?: string; bettor_cid?: string; bettor_name?: string; opponent_cid?: string; opponent_name?: string; pick_cid?: string; pick_name?: string; stake_d: number; settled?: boolean; status?: string; }
export interface TourneyFolioData {
  tourney_id: string; title: string; host_cid?: string; host_name?: string; tier: string; phase: string; prize_d: number;
  entrants?: TourneyEntrant[]; bracket?: TourneyMatch[][] | TourneyMatch[];
  archery?: { status?: string; winner_name?: string; scores?: { cid?: string; name: string; score: number }[] } | null;
  melee?: { status?: string; winner_name?: string; active_fight?: boolean; round?: number } | null;
  favours?: { giver_cid?: string; giver_name?: string; contender_cid: string; contender_name?: string }[];
  wagers?: TourneyWager[]; can_enter?: boolean; entered?: boolean; building_id?: string | null; day_ord?: number; invite_pending?: boolean; captive?: boolean;
}
export interface TourneyState extends WarFieldState { active?: boolean; kind?: 'tournament'; tourney_id?: string; chip_label?: string; scene?: WarFieldScene | null; folio?: TourneyFolioData | null; }
export interface TourneyProclaimResult { ok: boolean; tourney_id?: string; event_id?: string; day_ord?: number; prize_d?: number; invited?: string[] | number; lines?: string[]; reason?: string; }
export interface TourneyActionResult { ok: boolean; folio?: TourneyFolioData | null; scene?: WarFieldScene | null; narration?: string; line?: string; status?: string; reason?: string; }

/** One furnishing of the room, with its live verbs (The Stage): the
 *  right-click menus are composed from this one server truth. */
export interface RoomFurniture {
  id: string;
  name: string;
  kind: 'seat' | 'rest' | 'warm' | 'gaze' | 'work' | 'stand' | 'light';
  verbs: string[];
  occupied_by: { id: string; name: string }[];
  /** Your assigned bed (SLEEPS_AT). */
  yours: boolean;
  /** Bed mats only: rolled/laid state (M6); null elsewhere. */
  rolled?: boolean | null;
  /** Candles, sconces, torches only: burning or not (Track C); null else. */
  lit?: boolean | null;
  /** The lord's own Lord's Bed only (db/bed_favourite.py): the wives and
   *  concubines he may keep beside him at night. Absent on every other
   *  furnishing, and when he has none to choose from. */
  consorts?: BedConsort[];
}

/** One woman the lord may keep beside him at night (the favourite's bed). */
export interface BedConsort {
  id: string;
  name: string;
  kind: 'wife' | 'concubine';
  /** She is the one he keeps beside him now. */
  favourite: boolean;
}

/** POST /api/bed/favourite's answer. */
export interface BedFavouriteResult {
  ok: boolean;
  /** Who is kept beside him now (null: he sleeps alone). */
  favourite: string | null;
  /** Who was before the call. */
  previous: string | null;
  /** False for an unchanged choice, which deals nothing. */
  changed?: boolean;
  /** Only on a refusal. */
  reason?: string;
}

export type InfantMood = 'sleeping' | 'awake' | 'fussing';
export interface InfantCarerOption { id: string; name: string; role: string; }
export interface InfantCarryRequest { action: 'pick_up' | 'lay_down' | 'hand_over' | 'take_from'; infant_id: string; target_id?: string; station_id?: string; }
export interface InfantCarryResult { ok: boolean; message?: string; error?: string; carrier_id?: string | null; station_id?: string | null; mood?: InfantMood; }
export interface PendingNaming {
  child_id: string; gender: string; mother_id: string | null; mother_name: string;
  suggested_first: string; house_suffix: string; dob: string; godparent_options: InfantCarerOption[];
}
export interface SuccessionGrowResult {
  ok: boolean; done?: boolean; dead?: boolean; days?: number; age?: number | null; age_months?: number | null;
  target_age?: number; date?: string; days_done?: number; days_total?: number; progress_pct?: number;
  events?: string[]; succession?: SuccessionPayload | null; game_over?: GameOverPayload | null;
}

/** A babe in arms in the player's room (main.py get_room_details). */
export interface RoomInfant {
  id: string;
  name: string;
  /** Always < db/ages.py INFANT_AGE — the server is what decides that. */
  age: number | null;
  gender: string | null;
  /** The LocationNode she is bedded in, when she has one — used to pick the
   *  right bed when the room has no cradle. */
  sleeps_at: string | null;
  /** Where the SERVER lays her (body authority P4, body_truth.infant_places):
   *  a cradle, or a bed place in the room she sleeps at; null = in arms or
   *  on the floor. */
  station_id?: string | null;
  /** Her mother's Character id, or null. */
  mother_id: string | null;
  carrier_id?: string | null; mood?: InfantMood; complexion?: string; hair_colour?: string;
  swaddle_hex?: string; band_hex?: string; bonnet_hex?: string;
  is_noble?: boolean; unnamed?: boolean; carer_options?: InfantCarerOption[];
}

export interface RoomPayload {
  player: {
    id: string;
    name: string;
    role: string;
    is_noble: boolean;
    sneaking?: boolean;
    /** The player's OWN binding from db/pose_book — same shape the room's
     *  NPCs carry. Client posture is otherwise pure dead-reckoning from local
     *  staging, and once it drifts, `setPosture` to the drifted value is a
     *  no-op: a perfectly correct act then moves nothing at all. */
    pose?: RoomNpc['pose'];
    /** The player's held joint pose — the reconcile must NOT stand a
     *  hugging player back up on a roster refresh. */
    pose_with?: HeldPair | null;
    /** The folio's state strip (parley-ui): his stance kind, the body
     *  truth's phrase for it, and his held pair with the partners' names as
     *  this roster shows them. */
    posture?: string | null;
    posture_line?: string | null;
    pair?: SelfPair | null;
    /** The cids the lord walks WITH (arm and hand both): two or more means
     *  his arms are full (who-moves audit 2026-10-12). */
    walking_partners?: string[] | null;
    /** VAMPIRES (R7): the player's OWN soul is a vampire — the right-click
     *  "Feed on them" shows only then. Never sent for an NPC. */
    is_vampire?: boolean;
    /** V9: whole hours left on his failed-bite cooldown (0 = free). The
     *  menu entry and the Bite tile show it barred while it stands. */
    bite_barred_hours?: number;
    has_hood?: boolean;
    hood_up?: boolean;
    stained_worn?: StainedGarment[];
    stained_carried?: StainedGarment[];
    carrying_infant_id?: string | null;
    carrying_infant_name?: string | null;
    carrying_infant?: RoomInfant | null;
  };
  npcs: RoomNpc[];
  /**
   * Babes in arms standing in this room — under `db/ages.py` INFANT_AGE.
   * They are NOT in `npcs` and must never be put there: a soul this young
   * has no traits, no mood, no pose binding, no idle turn and no parley
   * card, so every field a RoomNpc carries would be a lie about her. The
   * client renders her as a bundle in a cradle instead of a figure.
   */
  infants?: RoomInfant[];
  /** The unburied dead lying in this room (Epic B): each a still figure the
   *  lord may search or have carried to the chapel. */
  bodies?: RoomBody[];
  player_room: string;
  /** True when the player stands in the open (settlement/grounds node). */
  outdoors?: boolean;
  /** Present once, right after an entrance the household reacts to. */
  entry_event?: EntryEvent | null;
  /** ≤1 overheard line per refresh; never beside an entry_event. */
  ambient?: AmbientLine | null;
  /** Things lying in this room you could pick up (legacy glints or physical RoomItemPile entries). */
  room_items?: (RoomItem | RoomItemPile)[];
  /** Live station summary for the current room when it hosts a working station (e.g. laundry). */
  station_brief?: { kind: string; stalled: boolean; count: number } | null;
  /** The room his letters are left in at his seat (his writing desk). */
  desk_room_id?: string | null;
  /** Someone else's chest (clothes-values phase 3, surface D): whose chest
   *  stands in this room when it is not the player's own chamber — the
   *  chest's pick offers `open_label`. Null in his own chamber, outdoors, or
   *  where nobody's wardrobe is kept. */
  chest?: ChestHere | null;
  /** CASES C7a: the lord may search the room he stands in (a chamber of his keep, or an ownerless store /
   *  cellar of it - where a culprit hides a thing); the server's search authority, read for the menu. */
  can_search_room?: boolean;
  /** The room's furnishings + live verbs/occupancy (The Stage). */
  furniture?: RoomFurniture[];
  /**
   * How well the PLAYER's room can be seen in (the room lighting epic) — WITH
   * his carried light and the presence lights of whoever stands there. The
   * client reads the player's room level from HERE, never from `lights`.
   * Null outdoors (a settlement or grounds node).
   */
  light?: RoomLight | null;
  /** Every room and fitting of the player's building, by the household's
   *  schedule and any hand's override (no carried lights). Null outdoors. */
  lights?: BuildingLights | null;
  /** You may bar this room's doors (an owner's hand — The Stage M2). */
  can_bolt_here?: boolean;
  /** The inn the player stands in (Living Inn epic, phase G): its structure,
   *  kind, sign, and every room a guest pays to lie in, by room id. Null
   *  outside an inn (the castle, a camp, his own house, the open). */
  venue?: RoomVenue | null;
  /** The player's OWN room's two bed flags; null outside an inn. */
  room_lodging?: { is_inn_bed_room: boolean; rented_by_player: boolean; yours?: string[] } | null;
  /** The house's board (Living Inn H): what the inn or tavern he stands in
   *  sells at his table, each at the price it asks of him; null outside a
   *  venue (the castle's cup is free). A priced cup or bite rides
   *  `{verb: 'drink' | 'eat', item: key}`. */
  venue_menu?: VenueMenuRow[] | null;
  /** Keep dining board & cellar stock state (Epic S1b). */
  table_state?: KeepTableState | null;
  /** The shop he stands in (user 11-11: shopping happens inside the shop): its counter and its
   *  keeper; null outside one. The counter's and the keeper's "See the wares" open it. */
  shop?: RoomShop | null;
  /** What the wild offers him to DO where he stands (Open Country phase 6:
   *  forage, fish, walk, sit by the water), each with its minutes and whether
   *  it is open now; null outside a wild place (a point's scene, a landmark in
   *  the open country). Read by the floor right-click and the self wheel; an
   *  act rides `/api/act` with the row's key and nothing else. */
  wild_menu?: WildMenuRow[] | null;
  /** Witchcraft station & claimable wild hideout flags (/api/room). */
  witch_station?: boolean;
  can_claim_hideout?: boolean;
  witch_hideout_struct_id?: string;
  /** Whoever is playing in this room right now (Living Inn E): an inn's
   *  performer of the night inside their set, or a castle's musician at the
   *  strings. Purely visual — the client poses them; nothing is narrated. */
  performer?: { cid: string; instrument: string } | null;
  /** Presence cues from the adjoining rooms — voices, movement, sleep. */
  adjacent_presence?: AdjacentPresence[];
  /** Every door on the player's building and level (the doors epic): each
   *  leaf rests at its true state, not only the player's own. `door` is
   *  door_locks.door_status's word ('open' | 'closed' | 'locked', perhaps
   *  'barred' later); `bolt` is set only on the player's own doors, where
   *  `a` is his room. */
  floor_doors?: FloorDoor[];
  /** A council gathering or sitting in THIS room (the Council epic). Present
   *  from the summons onward, so a lord who arrives early sees the hall
   *  filling up rather than an empty board. */
  council?: CouncilHere | null;
  /** The lord's own weekly MOOT gathering or in session at this keep (Crimes
   *  & Punishment C5a) - the council's twin. Present only for a moot the
   *  player holds; `is_judge` says whether he judges it himself. */
  moot?: MootHere | null;
  /** Today's swearing of fealty in this hall (Epic A, A9). */
  swearing?: SwearingHere | null;
  wedding?: WeddingHere | null;
  homage_due?: HomageDueHere | null;
  gathering_here?: GatheringHere | null;
  graves?: GraveEntry[];
  /** THE SHIRE sitting in the county town's Town Hall the player stands in
   *  (Crimes & Punishment C7): a quarter day with a matter bound over to it. */
  shire?: ShireHere | null;
  /** THE LORD'S COURT IN TOWN (Living Towns 7c): he stands in the Hall of a
   *  town of his own county and may hold his moot there. */
  town_court?: TownCourtHere | null;
  current_date: string;
  current_time: string;
  current_mode: string;
  active_parley_members: string[];
  pending_join_requests: string[];
  is_whispering: boolean;
  /** One-shot company restored from a saved game (if the lord was in parley when saved). */
  restored_company?: {
    room: string;
    parley: string[];
    transcript?: RestoredTranscriptEntry[];
    /** A seeker whose first word had not come when the page reloaded (or the
     *  game was saved): the box reopens and asks her again (PLAN_opener N10). */
    pending_opener?: string;
    /** ...her first word was already written (held for her walk-up's end): it is
     *  in the transcript - shown, and confirmed, not asked again. */
    opener_written?: boolean;
    /** ...and that written word ENDED the talk: once shown and confirmed, the box ends
     *  (the server closes the talk on the confirm - round 3). */
    ended?: boolean;
    /** She waits across his open door (review N8): admitted to the box by this. */
    door_parley?: (DoorParleyState & { name?: string }) | null;
    /** A How-far / Withdraw banner that was waiting at the save (bed-council BC
     *  B4.5): the server holds the pending pick again; the box re-offers it. */
    fade_choice?: FadeChoice | null;
    /** A lead the lord had ACCEPTED, restored with its guide (P3.7, R-W3 #14): his follow is
     *  re-armed from this and nothing else (core/restoredCompany). */
    leads?: { cid: string; name: string; dest: { room_id: string; room_name: string } }[];
  } | null;
}

/** One line of the house's board (/api/room `venue_menu`). `price` is pence. */
export interface VenueMenuRow {
  key: string;
  label: string;
  kind: 'drink' | 'eat';
  price: number;
  price_text: string;
}

/** Live keep dining-table & cellar drink state (/api/room `table_state`). */
export interface KeepTableState {
  state: 'empty' | 'rations' | 'normal' | 'feast';
  has_ale: boolean; has_wine: boolean; label: string; feast_active?: boolean;
}
export interface KeepDrinkRequest {
  action: 'pour_jug' | 'pour_vat' | 'offer_drink' | 'stock_stash' | 'fetch_drink';
  target_cid?: string; item_id?: string; good_key?: string; want?: string;
}
export interface KeepDrinkResult {
  ok: boolean; message?: string; reason?: string; table_state?: KeepTableState; item_id?: string;
}

/** One deed the wild offers (/api/room `wild_menu`). `available` false means it
 *  is shut to him now (full dark, for a forage or a fish) and `reason` says
 *  why; `finds` are the season's good keys (forage) or the fish; `hint` is
 *  the server's short line for the row's tooltip. */
export interface WildMenuRow {
  key: 'forage' | 'fish' | 'walk' | 'sit_water' | 'moonlit_rite';
  label: string;
  minutes: number;
  available: boolean;
  reason: string | null;
  finds: string[];
  season: 'spring' | 'summer' | 'autumn' | 'winter';
  hint: string;
}

/** What a wild act came to (/api/act `wild`): what was found (each already an
 *  item in the satchel), who walked with him, the bars it filled. */
export interface WildActOutcome {
  act: string;
  place: string;
  season: string;
  outcome: 'nothing' | 'little' | 'good' | null;
  band: string | null;
  found: { item_id: string; good_key: string; name: string }[];
  companions: { cid: string; name: string }[];
  needs: { ease?: number; social?: number };
  awakening?: { ok: boolean; awakened?: boolean; reason?: string; missing?: string[] } | null;
}

/** POST /api/inventory/eat: always a 200, a refusal is `ok: false` with a line
 *  of fiction. `hunger` is the bar after the meal (null when his bars are
 *  dark); `ill` is a bad mushroom's day of sickness. */
export interface EatResult {
  ok: boolean;
  refused?: boolean;
  narration: string;
  hunger: number | null;
  ate: { good_key: string; name: string } | null;
  ill: boolean;
}

/** POST /api/venue/dice: always a 200. A refusal is `ok: false` with a
 *  `reason` (and `declined` / `max_stake` when the other side's purse or
 *  will sets the limit); a game played carries the throws — each a [d1, d2]
 *  pair, a fourth pair when the first three were level — and the coin. */
export interface VenueDiceResult {
  ok: boolean;
  reason?: string | null;
  /** The other side would not stake that much (or anything). */
  declined?: boolean;
  /** The most that can be staked: the lesser of the two purses. */
  max_stake?: number;
  throws_you?: number[][];
  throws_them?: number[][];
  total_you?: number;
  total_them?: number;
  rethrow?: boolean;
  winner?: 'you' | 'them' | 'push' | null;
  stake?: number;
  /** Pence that changed hands (unsigned); `net` is signed, his side. */
  moved?: number;
  net?: number;
  loaded?: boolean;
  /** Loaded dice found out: the game is called off and the stake forfeit. */
  noticed?: boolean;
  /** The confrontation the catch put to him at once — hand it to the same
   *  door a caught skulk takes. */
  caught?: EntryEvent | null;
  narration?: string | null;
  opponent?: { cid: string; name: string };
  minutes?: number;
  current_date?: string | null;
  current_time?: string | null;
  events?: string[];
}

/** GET /api/venue/rooms/{structure_id}: the counter's room picker. */
export interface VenueRoomsView {
  ok: boolean;
  structure_id: string;
  kind: string;
  sign_name: string | null;
  rooms: { name: string; kind: 'loft' | 'chamber' | 'best'; price: number; price_s: string;
           free: boolean; mine: boolean }[];
  /** The keeper takes him for gentry: every price is the gentry rate. */
  gentry?: boolean;
  purse: number;
  purse_s: string;
  until: string;
  /** Who sleeps where (bug inbox 11-12): the lord first, then the company at this house. */
  party?: VenuePartyMember[];
}

/** One soul of the lord's party at the counter (lodging.party_view). */
export interface VenuePartyMember {
  cid: string;
  name: string;
  kind: 'you' | 'spouse' | 'lover' | 'kin' | 'knight' | 'noble' | 'guard' | 'servant' | string;
  /** The room they hold tonight, else the house's default for their kind. */
  placed: string;
  /** A real booking already houses them tonight. */
  housed: boolean;
  default: string;
  options: { room: string; kind: 'loft' | 'chamber' | 'best'; price: number; price_s: string;
             per: 'head' | 'room'; free: boolean; heads: number }[];
}

/** The shop the player stands in, as /api/room names it (db/trade_engine.room_shop). */
export interface RoomShop {
  structure_id: string;
  /** The building's kind ("Bakery", "Tailor"). */
  name: string;
  /** Its painted sign ("Dewi's Bakery"), when it has one. */
  sign: string | null;
  subcat: string;
  keeper: { id: string; name: string; gender: string | null } | null;
  /** Why the counter is shut just now (a holy day, the office hour), else null. */
  shut: string | null;
  /** 'barber': a Barber-Surgeon's shop - no counter, its service is the cut (bugs 20261120-220110). */
  kind?: 'barber';
}

/** The inn the player stands in, as /api/room names it. */
export interface RoomVenue {
  structure_id: string;
  kind: string;
  sign_name: string | null;
  /** Only the rooms a guest may sleep in (the Common Loft, the guest chambers). */
  rooms: Record<
    string,
    { name: string; is_inn_bed_room: boolean; rented_by_player: boolean; held: boolean }
  >;
}

/** One line from a restored company conversation transcript. */
export interface RestoredTranscriptEntry {
  speaker_id: string; /* cid or 'player' */
  speaker_name: string;
  kind: 'speech' | 'beat' | 'act' | 'thought' | 'narration';
  text: string;
  whisper: boolean;
}

/** light_state's five levels, darkest first (backend db/light_state.LEVELS). */
export type LightLevel = 'pitch' | 'dark' | 'dim' | 'lit' | 'bright';

/** One room's light: its level, the score behind it, and its schedule class
 *  (hall | common | chamber | nursery | sacred | watch | passage | none). */
export interface RoomLightReading {
  level: LightLevel;
  score: number;
  cls: string;
  /** A cell's light borrowed through its grille from the gaol passage's
   *  torch (light_state._lend); absent when nothing is lent. */
  borrowed?: number;
}

/** The player's own room — `carried` is the largest carried light counted
 *  (his lit candle or lantern, or a presence light: only the max counts). */
export interface RoomLight extends RoomLightReading {
  carried: number;
  /** The PLAYER's own lit light by kind (null when he carries none) — the
   *  flame the client puts in his hand. `carried` may be a servant's. */
  held?: CarriedLightKind | null;
}

/** What a soul can carry lit (light_kit.CARRIED_WEIGHTS; a servant carries
 *  a candle, a guard on watch a torch — light_state.presence_carries). */
export type CarriedLightKind = 'candle' | 'lantern' | 'torch';

/** light_state.building_lights: each room's reading and each fitting's
 *  effective lit state (asset id -> burning). */
export interface BuildingLights {
  rooms: Record<string, RoomLightReading>;
  fittings: Record<string, boolean>;
}

/** A council gathering or in session where the player stands. */
export interface CouncilHere {
  ev_id: string;
  /** The player is standing in the room it sits in. False elsewhere in the
   *  keep, where it is an announcement rather than an invitation. */
  here: boolean;
  /** The hour has come (past `opens_abs`); before that they are still walking. */
  open: boolean;
  /** A session is already running — join it, don't convene a second one. */
  live: boolean;
  room_id: string;
  room_name: string;
  chair_name: string;
  matter: string;
  opens_abs: number;
  ends_abs: number;
  at_board: number;
  expected: number;
}

export interface CouncilConvenePayload {
  convened: boolean;
  /** They are still on their way — try again when more have arrived. */
  gathering?: boolean;
  room?: { id: string; name: string };
  chair?: { cid: string; name: string; seated?: boolean };
  seated?: { cid: string; name: string; seat?: string }[];
  /** Named, not hidden: a councillor still on the stair is part of the scene. */
  walking?: { cid: string; name: string; seat?: string }[];
  excused?: { name: string; why: string }[];
  opening?: string;
  roster?: RosterMember[];
  ends_abs?: number;
  opens_abs?: number;
  now_abs?: number;
  /** Bodies with no seat, asked to wait outside for the sitting. */
  waiting_outside?: number;
  /** Door 2 officer report digest refreshed at council opening (db/poi_reports.council_briefing). */
  briefing?: { digest: string; updated: number; sources: string[] };
}

/** How a live sitting stands — the question, the count, and who cast what. */
/** The lord's moot gathering or sitting where the player stands. */
export interface MootHere {
  ev_id: string;
  /** The player is standing in the hall it sits in. */
  here: boolean;
  /** The hour has come (past `opens_abs`). */
  open: boolean;
  /** A hearing is already running. */
  live: boolean;
  /** The player judges it himself (else a justice holds it, unseen). */
  is_judge: boolean;
  /** CASES C5i: his Justice holds it and it is called to the hall: the lord
   *  may walk in and watch it (convene seats him as an onlooker). */
  can_attend?: boolean;
  room_id: string;
  room_name: string;
  chair_name: string;
  /** Cases to be heard before the judge / to be read out by the chair. */
  heard: number;
  read: number;
  opens_abs: number;
  ends_abs: number;
  at_board: number;
  expected: number;
}

/** The shire gathering or sitting in the Town Hall where the player stands. */
export interface ShireHere {
  ev_id: string;
  county_id: string;
  town_name: string;
  here: boolean;
  /** The hour has come (past `opens_abs`). */
  open: boolean;
  /** A hearing is already running. */
  live: boolean;
  room_id: string;
  room_name: string;
  chair_name: string;
  /** Matters to be heard before the doomsmen / read out by the sheriff. */
  heard: number;
  read: number;
  opens_abs: number;
  ends_abs: number;
  at_board: number;
  expected: number;
}

/** The lord's court that may be held (or sits) in the Hall of a town of his
 *  county where the player stands. */
export interface TownCourtHere {
  /** The open sitting's id; '' until he has opened his court here. */
  ev_id: string;
  settlement_id: string;
  county_id: string;
  town_name: string;
  here: boolean;
  /** A hearing is running now. */
  live: boolean;
  /** He has opened his court in this Hall (a sitting stands). */
  opened: boolean;
  room_id: string;
  room_name: string;
  /** The reeve, who chairs. */
  chair_name: string;
  /** Matters of the town to be heard before him / read out by the reeve. */
  heard: number;
  read: number;
  ends_abs: number;
  at_board: number;
  expected: number;
}

/** The called case's header line. */
export interface MootCaseHeader {
  case_id: string;
  crime: string;
  crime_word: string;
  accuser: string;
  accused: string;
  severity: number;
}

/** One of the judge's chips (the server's menu; the client only renders it). */
export interface MootChip {
  verb: string;
  kind: 'doom' | 'next_week' | 'adjourn';
  label: string;
  thin_proof?: boolean;
  warning?: string;
}

/** How a hearing stands - /api/moot/state, and `court` on every moot reply. */
export interface MootState {
  live: boolean;
  mode?: 'court';
  /** 'shire' when the live hearing is the shire's (no judge: the doomsmen
   *  vote); absent for the lord's moot. */
  kind?: 'shire';
  /** The moot: 'judge' (the player judges) or 'spectator'. The shire: what
   *  the lord is at the matter called - a doomsman who may cast his voice, or
   *  the accuser / accused / a witness who only hears the house. */
  court_role?: 'judge' | 'spectator' | 'doomsman' | 'accuser' | 'accused' | 'witness';
  ev_id?: string;
  /** CASES C5i: the formal sitting's one id (the transcript's key). */
  sitting_id?: string;
  chair?: { cid: string | null; name: string };
  /** CASES C5i: his Justice presides and the lord looks on (null otherwise). */
  presiding?: { cid: string; name: string } | null;
  /** CASES C5i: the onlooker may leave the hall (POST /api/moot/leave). */
  can_leave?: boolean;
  case?: MootCaseHeader | null;
  /** Heard cases still to be called after this one. */
  remaining?: number;
  queued?: number;
  /** The queue is spent: the judge's doom is awaited. */
  awaiting_doom?: boolean;
  /** Every heard case has been dealt with: only Adjourn remains. */
  finished?: boolean;
  chips?: MootChip[];
  /** The shire: the lord is the accused and may demand trial by combat on
   *  the called matter (its `vote_trial` chip rides `chips`). */
  trial_open?: boolean;
}

export interface MootConvenePayload {
  convened: boolean;
  gathering?: boolean;
  /** 'shire' from /api/shire/convene; 'town_court' from /api/town_court/convene. */
  kind?: 'shire' | 'town_court';
  /** town_court: no matter of the town waits, so the Hall is opened to its folk. */
  opened?: boolean;
  no_matters?: boolean;
  /** town_court: the town's name. */
  town?: string;
  room?: { id: string; name: string };
  chair?: { cid: string | null; name: string; seated?: boolean };
  seated?: { cid: string; name: string; role?: string }[];
  walking?: { cid: string; name: string }[];
  waiting_outside?: number;
  /** The lesser matters, read out and doomed - ONE fixed narration line (C5i:
   *  the Justice taking the judge's seat is a line before it, "\n"-joined). */
  narration?: string;
  read_out?: { case_id: string; kind: string; phrase: string; word: string }[];
  case?: MootCaseHeader | null;
  /** CASES C5i: the first case's call - an oath that broke as it was called. */
  case_notes?: string[];
  roster?: RosterMember[];
  ends_abs?: number;
  court?: MootState;
}

/** DEEDS BOOK P1-B: what the court's rising (main._rise_the_moot: Adjourn,
 *  Leave the hall, his Justice rising past the last case) adds, for the
 *  hearing window's result page: every doom spoken at this sitting, in order,
 *  and who was in the hall, named as the lord may name them. Additive: an
 *  older server sends neither. */
export interface MootRisingDoom {
  case_id: string;
  label: string;
  /** '' = no one named. */
  accused_name: string;
  doom: string;
  doom_label: string;
}
export interface MootRising {
  dooms?: MootRisingDoom[];
  attended_names?: { cid: string; name: string }[];
}

/** One court beat: a soul's turn (the model's own words) and/or narration. */
export interface MootBeat {
  spoke?: boolean;
  ended?: boolean;
  turn?: ChatTurnPayload['turn'];
  roster?: RosterMember[];
  roster_events?: RosterEvent[];
  deeds?: TurnDeed[] | null;
  role?: string;
  /** The model was down: the beat is narration only. */
  voiceless?: boolean;
  narrations?: string[];
  awaiting_doom?: boolean;
  busy?: boolean;
  /** Doom replies. */
  ok?: boolean;
  applied?: string;
  /** The shire's reply: 'clear' | 'guilty' | 'iron' — or 'trial_pending'
   *  when the matter goes to the field (Epic B): the client then starts the
   *  lord's trial by combat on `case_id` (POST /api/fight/trial). */
  verdict?: string;
  case_id?: string;
  /** The shire's reply: the docket spent, the sheriff rose the court. */
  risen?: boolean;
  next_case?: MootCaseHeader | null;
  court?: MootState;
  /** CASES C5i: the next case's call (a doom reply) - oaths that broke as it was called. */
  case_notes?: string[];
  /** CASES C5i, his Justice's doom ("Go on" past the last speaker): every
   *  spoken beat in order (the Justice gives it, the accused answers), each
   *  with its `role`; `doomed` / `applied` the doom; `rose` when the last case
   *  was done and the Justice rose the moot. */
  turns?: MootBeat[];
  doomed?: boolean;
  rose?: ({ adjourned: boolean } & MootRising) | null;
  /** The court waits on a soul not yet in the hall. */
  waiting?: boolean;
}

export interface CouncilMotionEffect {
  binding: boolean;
  kind?: string;
  /** A press_case: who answers, for what, before which court and when. */
  accused?: string;
  matter?: string;
  court?: 'hall' | 'shire' | 'church' | string;
  court_words?: string;
  day?: number;
  date?: string;
  /** A shire press: the quarter day's name (Lady Day, ...). */
  quarter?: string;
  lord_saw?: boolean;
  /** Closest to the deed first; `summoned` only for the lord's moot's first
   *  few (the shire and church courts weigh the record). */
  witnesses?: { name: string; standing: 'saw' | 'evidence' | 'was told' | string;
    summoned?: boolean }[];
}

export interface CouncilMatterChoice {
  id: string;
  label: string;
  spec: Record<string, unknown>;
  effect_line: string;
}

/** CASES C5b: an open matter the lord knows of (GET /api/cases/known). */
export interface KnownCase {
  case_id: string;
  label: string;
  state: string;
  /** only with casesKnown(true): the case file's named souls (C6a picker) */
  suspects?: { cid: string; name: string; known?: boolean }[];
}

/** CASES C5c: one question the lord may put on a matter (GET
 *  /api/cases/{id}/topics); `label` is shown as given. */
export interface CaseTopic {
  id: string;
  label: string;
}

/** CASES C5c: what a soul CLAIMED, answering a topic question on a matter
 *  (the turn's `testimony`). `kind` is the claim (at / elsewhere / with /
 *  saw / saw_unknown / told / keys / record / cover* / dont_know / deny /
 *  refuse / confess), `refs_named` its parts already named. No truth flag:
 *  what was said, not what is so. */
export interface TurnTestimony {
  case_id: string;
  topic: string;
  kind: string;
  by: string;
  by_name: string;
  refs_named: {
    place?: string; who?: string; doer?: string; descriptor?: string;
    source?: string; record?: string; story?: string;
    /** a search's finds and the spymaster's reports (cases C6b): the thing, the
     *  strongbox's coin in words, a letter's gist; whom he watched, where, with
     *  whom; how many letters were read. */
    item?: string; coin?: string; gist?: string;
    watched?: string; places?: string; with?: string; n?: string;
  };
}

/** CASES C5e-1: one entry of a case file - a testimony he heard (`by` the
 *  witness) or an inquiry's finding (`by` the officer); `day` an ordinal.
 *  The claim is what was said or found, never whether it is true. */
export interface CaseFileItem {
  kind: 'testimony' | 'finding';
  /** Its card's short, stable key on the board (cases C5d). */
  key: string;
  by: string;
  by_name: string;
  day: number;
  claim: { kind: string; refs_named: TurnTestimony['refs_named'] };
  /** CASES C7b: testimony an officer heard and reported (the lord holds it told from him) */
  told_by?: string;
  told_by_name?: string;
  /** DEEDS BOOK P5.7: what the reporting officer himself made of this witness:
   *  'believed' | 'heard' (unsure) | 'disbelieved' | '' (not known). Only ever
   *  set on a line that officer reported (told_by). */
  officer_belief?: string;
}

/** CASES C5e-1: a lead still open - an inquiry afoot, or a question not yet put. */
export type CaseFileLead =
  | { kind: 'inquiry' | 'search' | 'watch' | 'read_letters'; officer_name: string; due_words: string;
      /** Whose chamber / watch / letters (a search, a watch, letters read; '' for an inquiry or an older server). */
      target_cid?: string; target_name?: string }
  | { kind: 'ask'; topic: string; label: string };

/** CASES C5e-1: GET /api/cases/{id}/file (cases_api.case_file). */
export interface CaseFile {
  ok: boolean;
  case: {
    id: string; state: string; label: string; standing: string;
    accused_name: string; accuser_name: string;
    /** FR13 E2: a settled file closed "no fault" may be looked into again (by its deed). */
    reopenable?: boolean; deed_id?: string;
  };
  deed: { text: string; when: string };
  items: CaseFileItem[];
  lacking: { key: string; words: string }[];
  leads: CaseFileLead[];
  /** The inquiry card's motions (the window arms the parley matter's own verbs). */
  choices: { id: string; label: string; motion: unknown }[];
  /** CASES C5d: the lord's own board, and the souls he may mark on it. */
  board: CaseBoard;
  /** `known`: he knows the soul by name or face (an older server: absent). */
  suspects: { cid: string; name: string; known?: boolean }[];
  /** DEEDS BOOK P6 (absent until the server sends it): what the lord himself
   *  holds on the deed, counted from his own knowledge only. */
  proof?: { first_hand: number; hearsay: number; records: number };
  /** ORDERS TRAVEL: his orders about the case on the road, and those that did not land
   *  (`cid`: the soul a watch / letters / search is against). */
  ridings?: (DeedOrderRiding & { cid?: string })[];
  orders_failed?: (DeedOrderFailed & { cid?: string })[];
  /** WP-JUSTICE: who judges this one case - set on a hall case of his own moot whose doomer would be
   *  its accused, or one he gave away (null otherwise; absent on an older server). */
  judge?: CaseJudge | null;
  /** crime-flow D3 (absent on an older server): everyone in it as he knows them, with their parts
   *  (accused | suspect | accuser | wronged | told | testified | reported | investigating); the audit a
   *  money crime offers (its title's whole rolls); whether it is his to withdraw / close; his own id. */
  people?: { cid: string; name: string; known: boolean; roles: string[] }[];
  audit?: { title_id: string; auditor_cid: string; auditor_name: string; due_day: number } | null;
  can_withdraw?: boolean;
  lord_cid?: string;
}

/** WP-JUSTICE: no man judges his own cause - the officer judging this case in the lord's stead
 *  (`given`), the officers he may give it to (`offers`), and whether he sits his moot himself. */
export interface CaseJudge {
  own_cause: boolean;
  given: { cid: string; name: string; seat: string } | null;
  offers: { cid: string; name: string; seat: string }[];
  lord_sits: boolean;
}

/** CASES C5d: the lord's view of a case, his alone (never on anyone's
 *  knowledge): card tags believe | disbelieve (absent = unsure), the links HE
 *  made (contradicts | supports - never a server hint), and his mark on a
 *  soul: suspect | guilty | cleared (absent = unmarked). */
export interface CaseBoard {
  tags: Record<string, 'b' | 'd'>;
  links: [string, string, 'c' | 's'][];
  marks: Record<string, 's' | 'g' | 'c'>;
}

/** CASES C5a: one of the lord's seated councillors (GET /api/cases/{id}/investigators). */
export interface CaseInvestigator {
  cid: string; name: string; seat: string; skill: string; band: string; on_it: boolean;
  /** crime-flow D3: how an order would reach them now - here (spoken), keep (your page), away (a letter). */
  reach?: 'here' | 'keep' | 'away' | '';
}

/** CASES C6b: a thing found in a search; `tied` = it bears on the case's deed (a case
 *  given), `gist` a letter's first sense. */
export interface SearchFind {
  id: string; name: string; kind: 'item' | 'garment' | 'letter';
  owner: string; owner_name: string; tied: boolean; gist: string;
}

/** CASES C6b: POST /api/cases/search - the chamber, whose it is, what was found in it. */
export interface ChamberSearch {
  ok: boolean; room_id: string; room_name: string; case_id: string;
  owners: { id: string; name: string }[];
  items: SearchFind[];
  box: { owner: string; owner_name: string; coin: number; coin_words: string } | null;
  /** The finding kinds set on the case by this search. */
  found: string[];
}

/** CASES C6b: POST /api/cases/search/letter - a found letter as its reader would see it. */
export interface FoundLetter {
  ok: boolean; id: string; body: string; sender: string; recipient: string; signed: boolean;
  date: string; greeting?: string; closing?: string; written_at?: string;
  form?: LetterForm | null; body_is_form?: boolean; refused?: false;
}
export type FoundLetterRead = FoundLetter | { ok?: boolean; id?: string; refused: true; narration: string };

/** CASES C6b: an officer set to a soul (search / watch / read_letters). */
export interface CaseOrder {
  ok: boolean; mission_id: string; due_day: number; line: string;
  case_id?: string; officer_cid?: string;
}

/** CASES C5d: POST /api/cases/{id}/board - an empty value clears. */
export type CaseBoardOp =
  | { op: 'tag'; key: string; value: 'b' | 'd' | '' }
  | { op: 'link'; a: string; b: string; rel: 'c' | 's' }
  | { op: 'unlink'; a: string; b: string }
  | { op: 'mark'; cid: string; value: 's' | 'g' | 'c' | '' };

/** CASES C5g-2a: a claim of the lord's own making (GET /api/claims) - the
 *  tale as he would say it, whom he has told, and the case it stands as once
 *  brought before the council or the court (absent until then). */
export interface PlayerClaim {
  deed_id: string;
  label: string;
  told: { cid: string; name: string; known?: boolean }[];
  case_id?: string | null;
  /** a bringing of it (court or council) whose letter still rides: both Bring buttons wait */
  riding?: { kind: string; to_name: string } | null;
}

/** CASES C5g-2a: how a witness is asked to swear to a case (the `swear_to` chip). */
export type SwearMode = 'persuasion' | 'bribery' | 'intimidation';

/** CASES C5b (propose_lead): a councillor URGES one course open on the
 *  active matter (`choice_id` is one of its `matter_choices`). Urging settles
 *  nothing - the lord carries it by his own decree or sets it aside. */
export interface CouncilLeadOffer {
  by: string;
  by_name: string;
  choice_id: string;
  label: string;
  spec: { kind: string; args: Record<string, unknown> };
  matter_id: string;
}

export interface CouncilCountedPending {
  question: string;
  carried: boolean;
  standing: string;
  tally: { for: number; against: number; abstain: number };
  effect_line: string;
  binding: boolean;
  matter_id?: string;
}

export interface CouncilNextMatter {
  id: string;
  label: string;
  line: string;
}

export interface CouncilAppliedResult {
  ok?: boolean;
  attempted?: boolean;
  tail?: string;
  reason?: string;
  line?: string;
}

/** CASES C5f: one line of a sitting's talk (GET /api/council/transcript). */
export interface CouncilTranscriptLine {
  speaker: string;
  cid: string;
  text: string;
  kind: string;
}

/** WP-MINUTES: a risen sitting's minutes (GET /api/council/minutes). Names,
 *  never ids; `text` is '' until the clerk's (or the chair's) words land. */
export interface CouncilMinutes {
  ev_id?: string;
  title?: string;
  day?: number;
  month?: string;
  year?: number;
  chair?: string;
  sat?: string[];
  items?: {
    matter?: string;
    motion?: string;
    /** carried / rejected / tied / undecided */
    verdict?: string;
    /** the lord's own word (a decree, or the count overruled) */
    by_lord?: boolean;
    /** 'lord': an even table he decided by his casting vote */
    casting?: string;
    /** weighed without him: the table's advice, waiting on his seal */
    advised?: boolean;
    for?: string[];
    against?: string[];
    abstained?: string[];
  }[];
  text?: string;
}

export interface CouncilStatePayload {
  live: boolean;
  /** 'court' when the live formal session is the lord's moot (then `live` is
   *  false here: a moot is not a council and draws no council strip). */
  mode?: string;
  /** False while the lord talks privately away from the board. */
  at_board?: boolean;
  /** A proposal the lord queued in the Economy book waits for this board. */
  has_proposal?: boolean;
  /** THE MATTER BEFORE THE TABLE as a card (matters epic P3): the live agenda's
   *  front first, else the dawn's matter. Null when it is only talk. */
  matter_card?: Matter | null;
  /** Plain-English concrete effect for the active/pending motion ('' when advisory/free). */
  effect_line?: string;
  /** Grounded verified facts for the active Matter. */
  matter_facts?: string[];
  /** Active Matter id on the floor. */
  matter_id?: string;
  /** Concrete motion choices for multi-option Matters (e.g. Feud, Bastard, Exposed). */
  matter_choices?: CouncilMatterChoice[];
  /** Step 4 pending division count awaiting lord's Accept or Overrule. */
  counted_pending?: CouncilCountedPending | null;
  /** Preview of the front waiting agenda item (Step 5). */
  next_matter?: CouncilNextMatter | null;
  /** Number of waiting agenda items beyond the active floor. */
  agenda_count?: number;
  /** WHAT THE QUESTION ON THE FLOOR CARRIES (bug inbox 10-30): binding false
   *  for the lord's own free words (they order nothing); a structured motion
   *  is binding, and a pressed case names its court, the day and the summoned
   *  (as the lord knows them). Null/absent when no question stands. */
  motion_effect?: CouncilMotionEffect | null;
  /** The lord's agenda in order (matters epic): what the table hears next. */
  /** CASES C5f: the sitting's real queue (matters.council_agenda_items) -
   *  `deferred_until` > 0 for one set aside to a later sitting. */
  agenda?: { matter_id: string; line: string; kind: string; on_floor?: boolean; deferred_until?: number }[];
  /** Agenda items a risen sitting did not reach (they wait for the next). */
  carried_over?: number;
  ev_id?: string;
  /** CASES C5f: the formal sitting's identity - monotonic, the same across a
   *  step-out and rejoin, new for every sitting (two ad-hoc ones in a day too). */
  sitting_id?: number;
  chair?: { cid: string | null; name: string };
  /** Guided 5-step phase machine:
   *  matter | debate | dividing | counted_pending | between_matters | counted. */
  phase?: 'matter' | 'debate' | 'dividing' | 'counted_pending' | 'between_matters' | 'counted' | string;
  turns_in_phase?: number;
  /** The question on the floor, or '' while the table merely debates. */
  motion?: string;
  /** The business the sitting was called for, as the chair's opening names it
   *  (the same line as `CouncilHere.matter`). Optional: an older server sends
   *  none, and the strip then keeps its generic sentence. */
  matter?: string;
  tally?: { for: number; against: number; abstain: number };
  /** 'carried' | 'rejected' | 'undecided' — '' when no motion stands. */
  standing?: string;
  /** How many at the board have yet to answer (the chair's seat too). */
  unspoken?: number;
  /** A division counted even and the lord may decide it by his casting vote. */
  casting_open?: boolean;
  votes?: { cid: string; name: string; vote: string | null }[];
  decided?: string[];
  ends_abs?: number;
  /** `office`: the council office each holds (Chancellor, Marshal, Chaplain...),
   *  '' for none (a peer or kinsman with no office); absent from an older server.
   *  `kin`: the lord's tie to them in their own sex ("Mother", "Wife", "Sister"),
   *  the cast card's words; '' for none. */
  seated?: { cid: string; name: string; office?: string; kin?: string }[];
  /** CASES C5f (the council chamber's table): how often each seated soul has
   *  spoken this sitting. */
  spoken?: { cid: string; count: number }[];
  /** CASES C5f: who wants the floor now (the last turn's bids). */
  floor?: { cid: string; strength: number }[];
  /** CASES C5f: what each answered when the lord sounded out the table, on
   *  the matter on the floor. */
  soundings?: { cid: string; line: string }[];
  /** CASES C5f: how each leans, ONLY as the lord can know it (a stake he
   *  knows of, or the answer to his own sounding) - never the hidden cast. */
  leans?: { cid: string; lean: 'for' | 'against' | 'unknown' | string; why: string }[];
  /** The last division counted, kept once its motion is off the floor so the
   *  lord can still overrule it (`councilDecree(carry, true)`). Null/absent
   *  when none has been counted this sitting, or a new motion stands. */
  last_counted?: {
    motion: string;
    verdict: string;
    tally: { for: number; against: number; abstain: number };
  } | null;
}

/** The hands going up: one division, counted, with every voice named. */
export interface CouncilDivisionPayload {
  motion: string;
  /** 'carried' | 'rejected' | 'tied' */
  standing: string;
  tally: { for: number; against: number; abstain: number };
  tied: boolean;
  /** True when the division paused in Step 4 awaiting lord's Accept/Overrule. */
  awaiting_ratification?: boolean;
  /** Seated souls the model never named — silence, not abstention. */
  unrecorded: number;
  chair: { cid: string | null; name: string };
  yeas: string[];
  nays: string[];
  abstained: string[];
  cast: { cid: string; name: string; vote: string | null; why: string }[];
  /** The chair's spoken count, ready to narrate. */
  verdict: string;
  council?: CouncilStatePayload;
}

/** A context-gated action the server says exists RIGHT NOW. */
export interface TurnVerb {
  verb: string;
  label: string;
  event_id: string;
  warn?: string | null;
  /** Words arm, body fires (The Stage M5): an armed verb never fires on
   *  click — it arms the input, and the player speaks it themselves. */
  armed?: boolean;
  /** Realm Statecraft 3.4 — the Matters drawer's Statecraft group. Never
   *  armed: `form` 'match' / 'alliance' opens the Rulers window's form for
   *  `house` face to face; 'answer' answers `inst_id` with `choice`. */
  group?: 'statecraft';
  form?: 'match' | 'alliance' | 'answer';
  house?: string;
  how?: string;
  inst_id?: string;
  choice?: string;
  kind?: string;
  line?: string;
}

/** The armed matter riding a chat message (The Stage M5). */
export interface ChatIntent {
  verb: string;
  event_id: string;
  npc_id: string;
}

/** One server-rolled d100 challenge — shared by parley turns and solo deeds. */
export interface DiceRoll {
  ctype: string;
  tier: string;
  roll: number;
  mod: number;
  dc: number;
  band: string;
  /** `mod` itemised — traits, stress, mood, condition cards. Optional: an
   *  older payload (or a child-guard verdict) carries no breakdown. */
  breakdown?: { name: string; mod: number }[];
}

/** What a posture act truly did to a body. `asset_id` is the BARE furnishing
 *  id; `station_id` is the place actually booked, slot-qualified
 *  (`<asset>:b`) — what SpotManager.claimById takes. Resolve by
 *  `station_id`: resolving the bare id picks the first slot, which is how a
 *  soul booked onto a bed's far half was drawn on its near half. `noop` is
 *  set when the body already held exactly this (a restated posture: nothing
 *  moved, nothing billed). */
export interface ActPose {
  asset_id: string | null;
  asset_name: string;
  verb: string;
  station_id?: string | null;
  slot?: string | null;
  kind?: string | null;
  sharing?: string[];
  noop?: boolean;
  /** Taken ON the bare ground or floor (db/deed_menu's ground station):
   *  no furnishing, drawn at floor height. */
  ground?: 'ground' | 'floor' | null;
  /** A kneel's hands (db/pose_book.KNEEL_MANNERS); null = plain. */
  manner?: 'pray' | 'homage' | null;
  /** The swearing of fealty: the swearer's oath beat (Kneel_Oath_Swear). */
  oath?: boolean;
}

/** One act the world enacted (or refused, in fiction) — The Stage. Rides
 *  /api/act responses, the chat payload's `act` key and the SSE `act`
 *  event. `refused` acts render grey; enacted ones render as gold deeds. */
export interface PlayerActPayload {
  ok: boolean;
  refused?: boolean;
  act: string;
  narration: string;
  minutes?: number;
  roll?: DiceRoll | null;
  pose?: ActPose | null;
  door?: {
    to_room_id: string;
    to_room_name: string;
    status: DoorWord;
    bolted_by_you?: boolean;
    also?: { to_room_id: string; status: DoorWord; bolted_by_you?: boolean }[];
  } | null;
  overheard?: { lines: string[]; grade: string; through: string } | null;
  provoked?: boolean;
  /** Bare-imperative prose acts: the beat that replaced the raw command. */
  display_message?: string;
  /** The act's own event lines (a tinderbox struck, a candle guttered) —
   *  chat's `act` carries them as /api/act always has. */
  events?: string[];
  /** Fitting or pallet acted on, so client staging walks the actor to it (2026-10-08). */
  target_id?: string | null;
  /** The bind gate's outcome (act_engine.act_payload `bind`): the partner
   *  brought along, a new shape, or the hold ended - and its lines. */
  bind?: { lines?: string[] | null; pose_engaged?: PoseEngaged | null;
           pose_broken?: ChatTurnPayload['pose_broken'] } | null;
}

/** /api/act response — the act payload plus the clock it moved. */
export interface ActResult extends PlayerActPayload {
  events?: string[];
  current_date?: string | null;
  current_time?: string | null;
  in_parley?: boolean;
  /** A cup or bite taken: inside a venue the house's price rides it
   *  (`paid` pence into the till, `price_text`, the `item` key). */
  consumed?: {
    what?: string;
    cups?: number;
    item?: string;
    price?: number;
    paid?: number;
    price_text?: string;
    venue?: string;
  } | null;
  /** A forage, a fish, a walk or a sit in the wild (Open Country phase 6):
   *  what it came to. Absent on every other act. */
  wild?: WildActOutcome | null;
  /** Babies Epic: cradle station id to animate rocking, plus updated carry/mood state. */
  rock_station_id?: string | null;
  carrier_id?: string | null;
  station_id?: string | null;
  mood?: InfantMood | null;
}

/** One soul in the parley box's roster — the name is server-masked, so a
 *  stranger reads as their figure ("a woman in a grey kirtle") until the
 *  turn they give their name. */
export interface RosterMember {
  cid: string;
  name: string;
  /** THE MINOR FENCE (2026-10-04): romance is barred with this soul — a
   *  child, a soul of unknown age, or the lord himself a child
   *  (main.parley_roster_payload; the key rides only when true). The Offer
   *  drawer leaves the Romantic group undrawn for them. */
  minor?: boolean;
  /** True when an IS_LOVER edge stands between the player and this soul
   *  (main.parley_roster_payload; the key rides only when true). The Offer
   *  drawer reads it to show the "End the affair" tile. */
  lover?: boolean;
}

/** Membership churn during a turn — joins, walk-outs, drift-offs. The box
 *  narrates these; the roster itself is replaced from `roster` (a snapshot,
 *  never folded from events). */
export interface RosterEvent {
  kind: 'joined' | 'left' | 'named';
  cid: string;
  name: string;
  /** `slain` (2026-09-17): a typed killing stroke the engine recorded.
   *  `dismissed` (2026-10-01): the lord's immediate leave-us command. */
  how: 'invited' | 'approved' | 'walked_out' | 'stepped_back' | 'drifted' | 'slain' | 'dismissed';
}

/** One composed bracket token (the composer epic): the wheel writes these
 *  beside the typed words. A clicked furnishing carries its exact station id
 *  (slot suffix included); a person carries their cid. */
/** How a garment stands to its owner now (db/dressing): worn / carried /
 *  here (the chest of this room) / packed (with his page, here) / away. */
export type GarmentReach = 'worn' | 'carried' | 'here' | 'packed' | 'away';

/** One garment card (db/dressing.card). */
export interface GarmentCard {
  item_id: string;
  slot: string;
  place: string;
  gid: string;
  /** The period name, with its colour ("Woad blue cotehardie"). */
  name: string;
  noun: string;
  phrase: string;
  /** A plain one-line gloss — may be empty. */
  gloss: string;
  /** A silhouette kind (ui/garmentShapes) — may be empty. */
  shape: string;
  hex: string;
  hex2: string | null;
  fabric: string;
  trim: string;
  pattern: string;
  cut: string[];
  sex: string;
  distinctive: boolean;
  reach: GarmentReach;
  reach_label: string;
  selectable: boolean;
}

export interface WardrobePlace {
  key: string;
  label: string;
  explain: string;
  slots: string[];
  slot_labels: Record<string, string>;
}

export interface WardrobeNote {
  kind: string;
  text: string;
}

/** PACK FOR THE ROAD (clothes-values phase 3, surface B): the page or valet
 *  beside the player (null: the tab is off), the roll's capacity, and the
 *  chest here and the saddle-roll as item ids into `WardrobeView.items`. */
export interface WardrobePack {
  page: { id: string; name: string } | null;
  capacity: number;
  chest: string[];
  roll: string[];
  /** He stands in his own chamber: the roll can be emptied back. */
  at_chest: boolean;
  /** The disabled tab's tooltip. */
  no_page: string;
  roll_title?: string;
  roll_count?: string;
  roll_note?: string;
}

/** One soul as the player knows them (a name, or a stranger's descriptor). */
export interface ChestPerson {
  id: string;
  label: string;
  known: boolean;
}

export interface ChestHere {
  room: string;
  owners: ChestPerson[];
  open_label: string;
}

/** A piece in someone else's chest: the wardrobe card, plus whether its
 *  owner would know it anywhere. */
export interface ChestCard {
  item_id: string;
  slot: string;
  place: string;
  name: string;
  noun: string;
  phrase: string;
  gloss: string;
  shape: string;
  hex: string;
  hex2: string | null;
  fabric: string;
  trim: string;
  pattern: string;
  cut: string[];
  distinctive: boolean;
  known_tag: string;
}

export interface ChestGroup {
  owner: ChestPerson & { possessive: string };
  items: ChestCard[];
}

export interface ChestView {
  ok: boolean;
  room: string;
  groups: ChestGroup[];
  title: string;
  sub: string;
  warning: string;
  watchers: ChestPerson[];
  watch_line: string;
}

export interface ChestTakeResult extends ChestView {
  narration: string | null;
  seen: boolean;
  events: string[];
  date: string;
  time: string;
}

export interface WardrobeView {
  ok: boolean;
  /** Surface B's block (phase 3); absent on an older backend. */
  pack?: WardrobePack | null;
  worn: Record<string, string>;
  places: WardrobePlace[];
  items: GarmentCard[];
  sentence: string;
  notes: WardrobeNote[];
  has_last: boolean;
  gender?: string | null;
  /** The hair row (bugs 20261120-220110): the styles his length allows; chosen null = his own way. */
  hair?: WardrobeHair | null;
}

export interface WardrobeHair {
  length: string;
  length_words: string;
  chosen: string | null;
  /** Why it cannot be styled (a tonsure, a balding head), else null. */
  locked: string | null;
  options: { id: string; label: string }[];
  /** A head piece is worn: it may hide some or all of the hair. */
  covered: boolean;
}

export interface WardrobePreview {
  ok: boolean;
  sentence?: string;
  notes?: WardrobeNote[];
  reason?: string;
  line?: string;
}

export interface WardrobeDeedResult extends WardrobeView {
  narration: string | null;
  clothing: string | null;
  date: string;
  time: string;
}

export interface WalkPoint {
  x: number;
  z: number;
  via?: 'floor' | 'door' | 'arrive';
}

/** The turn's verdict on the lord's own walk (server `walk_self`): perform
 *  it exactly as the armed input would have. */
export interface WalkSelf {
  place_id?: string | null;
  point?: WalkPoint | null;
}

/** An accepted walk offer (server `walk_together`): the lord walks to the
 *  place with the partner locked at his side. */
export interface WalkTogether {
  place_id: string;
  place_name?: string | null;
  with?: string[] | null;
}

export interface ComposedToken {
  verb: string;
  target_cid?: string | null;
  target_id?: string | null;
  slot?: string | null;
  /** Where a [follow] token is bound: the destination the NPC offered to
   *  show the player. Rides the token so the accepted lead names the same
   *  room the chip named — an empty pair means "the council hall", which is
   *  what the server falls back to. */
  room_id?: string | null;
  room_name?: string | null;
  /** Deed-channel fields (docs/deed_channel_contract.md): the handshake
   *  verb of an `offer`, the `do` of an emote or command, the attempt's
   *  type/stake/purse, and a command's place/person/minutes. */
  what?: string | null;
  do?: string | null;
  ctype?: string | null;
  stake?: string | null;
  amount?: number | null;
  /** The repay chip (2026-10-25): which debt, from chip_menu.debts_to. */
  debt_key?: string;
  place_id?: string | null;
  /** The `accuse` chip (the lord presses a deed face to face, 2026-10-12):
   *  the Deed id, with `target_cid` the accused. */
  deed_id?: string | null;
  /** Babies Epic: child id for the `ask_godparent` parley chip. */
  child_id?: string | null;
  /** A `walk` token's arrival: `via` says how the client performs it on
   *  the turn's return (walk_self) - 'floor' = a clicked floor point,
   *  'door' = through the doorway at (x, z) into `place_id`, 'arrive' = to
   *  exactly (x, z) in `place_id` (stairs). Absent = the room itself
   *  (the Walk to... picker). The server passes it through untouched. */
  point?: WalkPoint | null;
  who_cid?: string | null;
  minutes?: number | null;
  /** A coupling's end, the man's choice (let_go): withdraw | finish. */
  finish?: 'withdraw' | 'finish' | null;
  /** Action surfaces (2026-10-04): the words a page carries (command
   *  `word`; absent = the server's own choice), where a page is to wait
   *  (command `wait`), the carried item a `plant` attempt leaves on its
   *  mark, and the doorway a `door` act is done at (the room it leads to). */
  text?: string | null;
  where?: 'here' | 'without' | null;
  item_id?: string | null;
  door_to?: string | null;
  /** The house's board (Living Inn H): which cup or bite a `drink` / `eat`
   *  chip asks for inside a venue — a `venue_menu` key. Absent = the
   *  house's default (wine, pottage). */
  item?: string | null;
  /** The `dress` chip (clothes-values phase 2): {slot: item_id | null} —
   *  an id puts it on, null takes the place off, an unnamed slot is kept. */
  worn?: Record<string, string | null> | null;
  /** The `matter` chip (matters epic P5): the docket's matter, the verb taken
   *  on it (answer | decree | table | defer | grant | refuse ...) and its
   *  choice, if the verb has choices. */
  matter_id?: string | null;
  matter_verb?: string | null;
  matter_choice?: string | null;
  /** The `plant` chip (The Word W6, "Spread word that…"): the catalogue
   *  kind of the tale, about `who_cid`, with `partner_cid` the second soul
   *  it names (absent = "someone"). */
  kind?: string | null;
  partner_cid?: string | null;
  /** The `plot_recruit` / `plot_support` chips (C5): the lord's own plot,
   *  and the task a recruit is asked to take (a JOBS_FOR_AIM key). */
  plot_id?: string | null;
  job?: string | null;
  /** The `blackmail` chip (C7): the price put on `deed_id` (coin | silence |
   *  vote | favour | tell - cases C6a, with `about`) and its particulars
   *  (`amount` in pence, the deed to keep silent on, the motion and side,
   *  the plot). */
  demand?: string | null;
  silence_deed_id?: string | null;
  title_id?: string | null;
  motion_key?: string | null;
  vote_side?: string | null;
  /** What an `attempt` at the 'info' stake is FOR, and what a blackmail
   *  demand 'tell' makes them tell (cases C6a): a matter he knows of
   *  (GET /api/cases/known) or a soul he knows by name - never the target. */
  about?: { kind: 'case' | 'person'; id: string } | null;
  /** The `blackmail_answer` chip (C7): the demand answered, comply | refuse. */
  bm_id?: string | null;
  choice?: string | null;
  /** The `fetch_order` command (Q1): which of the lord's open orders the servant is sent for. */
  order_id?: string | null;
  /** The `ask_matter` chip (cases C5b): the open matter (GET /api/cases/known)
   *  the lord asks what this soul knows of. */
  case_id?: string | null;
  /** ...and the question put on it (cases C5c): a /topics id, or 'general'
   *  (what do you know of it? - C5b's plain ask, no testimony). */
  topic?: string | null;
  /** The `press_testimony` / `confront_testimony` chips (cases C5d, with
   *  `case_id`): the case file card pressed - a testimony by the soul
   *  addressed - and the card put to them against it. */
  item_key?: string | null;
  outrance?: boolean | null;
  pick_cid?: string | null;
  evidence_key?: string | null;
  /** The `swear_to` chip (cases C5g-2a, with `case_id`, `target_cid` and,
   *  for a bribe, `amount`): how the soul addressed is asked to swear.
   *  `tell_matter` / `spread_for_me` carry `deed_id` (the latter `amount`
   *  and `target_cid`, the go-between). */
  mode?: SwearMode | null;
  /** Witchcraft parley craft offer/commission fields. */
  craft?: string | null;
  subject_cid?: string | null;
  bound_garment_id?: string | null;
  /** Chip label, client-side only ("[sit — oak chair]"). */
  label?: string;
  /** Mean-verb tint, client-side only. */
  warn?: boolean;
  /** Rose tint (an intimate offer), client-side only. */
  rose?: boolean;
  /** Chip hover hint, client-side only. */
  hint?: string;
  /** Client-only council chip metadata (intercepted before /api/chat): the
   *  concrete motion spec chosen in Step 2, and short Send-button label. */
  council_spec?: Record<string, unknown> | null;
  council_send_label?: string;
}

/** A lasting two-body hold as idle_engine.pose_of reports it: its SHAPE
 *  (`variant`, db/bind_rules — lap_sideways, lying, waist, astride...),
 *  whose change made it (`variant_by`), whose body THIS one sits on (`on`:
 *  a lap, astride) and its NATURE: tender | intimate | coupling. */
export interface HeldPair {
  verb: string;
  partners: string[];
  variant?: string | null;
  variant_by?: string | null;
  moved_by?: string | null;
  on?: string | null;
  nature?: string | null;
  intimate?: boolean;
  /** Who OFFERED / initiated a plain held pair (who-moves audit 2026-10-12):
   *  the one who walks to the other. Null on old data / an arm. */
  approach_by?: string | null;
}

/** The lord's own hold, for the folio's state strip: the partners' names
 *  as the roster shows them, the positions a `shift` may take now, and
 *  whether his let-go of a coupling is a CHOICE (he is its man:
 *  withdraw | finish) or a plain end. */
export interface SelfPair extends HeldPair {
  names: string[];
  genders?: string[];
  shift_dos?: string[];
  /** The hold's shift context (bind_gate.shift_context_now), when the
   *  payload carries it: the shift labels read it first. */
  shift_ctx?: string | null;
  finish_choice?: boolean;
  /** The server's child-deed gate (handshake.lie_together_open): Lie
   *  together is open inside this hold — an intimate one, or any one when
   *  intimate scenes fade to black. Absent on an older payload. */
  lie_together_open?: boolean;
}

/** A held joint pose entered (the pose epic; deed channel A2). `lasting`
 *  false is a hug: it plays ONCE and releases itself — no bind, no Let go.
 *  `bed` names the exact bed place the MOVER was laid in (lie_beside,
 *  lie_with, be_intimate): stage them onto that slot. */
export interface PoseEngaged {
  verb: string;
  partners: string[];
  by: string;
  lasting?: boolean;
  /** Who offered the pair (who-moves audit 2026-10-12): the walker. */
  approach_by?: string | null;
  bed?: {
    cid: string;
    /** Null on a FLOOR lie (who-moves audit): `ground` names the floor. */
    station_id: string | null;
    ground?: string | null;
    asset_id?: string | null;
    slot?: string | null;
    verb?: string;
  } | null;
  /** Every body a lie_together laid down (bed is the first of them). */
  beds?: { cid: string; station_id: string | null; ground?: string | null; asset_id?: string | null;
           slot?: string | null; verb?: string }[] | null;
  /** The bind gate (db/bind_gate): the hold's new SHAPE after a change,
   *  whose change made it, who sits on whom ({sitter: host}), its nature,
   *  the change itself and the partner bodies it moved. */
  variant?: string | null;
  variant_by?: string | null;
  moved_by?: string | null;
  on?: Record<string, string> | null;
  nature?: string | null;
  intimate?: boolean;
  change?: string | null;
  moved?: { cid: string; pose: ActPose | null }[] | null;
  /** db/pose_churn's stamp: the same block met twice is applied once. */
  churn?: number | null;
}

/** THE POST-TURN BODY STATE (bed-council BA1, db/pose_churn): a request's
 *  held-pose churn in the order the server did it, then every body it
 *  touched as the books have it AFTER the request (/api/room's own `pose`
 *  and `pose_with`). One applier on the client, whatever lane sent it. */
export interface BodyState {
  churn: { engaged?: PoseEngaged; broken?: NonNullable<ChatTurnPayload['pose_broken']> }[];
  bodies: Record<string, { pose: RoomNpc['pose'] | null; pose_with: HeldPair | null }>;
}

/** One deed the turn truly did or declined, for the transcript (deed-a2):
 *  `done` renders ✦ gold, `declined` ✧ rose. `who` is the actor's shown
 *  name; `text` is already a sentence. */
export interface TurnDeed {
  who?: string | null;
  text: string;
  style: 'done' | 'declined';
  /** A declined deed that is a LIMIT (could not be: the turn law, a stale
   *  chip), not an offer's refusal (main._seen_refusal_deeds). */
  limit?: boolean;
  /** An OFFER's answer (parley_turn's reach settlement): the client marks
   *  'accepted' with a check and 'refused' with a cross. */
  offer?: 'accepted' | 'refused' | 'impossible';
  /** 'before': the player's own chips, done ahead of the reply; 'after'
   *  (default): what the reply carried. */
  phase?: 'before' | 'after';
}

/** The wire's account of ONE composed token (or a lapsed offer): what was
 *  attempted, and what the world made of it. The beats used to go only into
 *  session_history, so a refused or impossible deed showed the player
 *  nothing at all in the box. Every token now answers.
 *
 *  outcome: `done` a unilateral deed happened (a blow); `accepted` a two-body
 *  offer was taken (the held pose is already staged by `turn.pose_engaged` —
 *  do NOT stage it again); `refused` the target said no; `pending` offered
 *  and not yet answered (a third soul took the floor); `lapsed` the moment
 *  passed unanswered; `impossible` it could not be attempted at all. */
export interface ActVerdict {
  verb: string;
  target_cid: string | null;
  target_name: string | null;
  /** Who did or offered it — the player for tokens, an NPC for a lapsed offer. */
  actor_cid: string;
  outcome: 'done' | 'accepted' | 'refused' | 'pending' | 'lapsed' | 'impossible';
  /** Direction or sub-action chosen for tokens like 'face' ('toward' | 'away', 2026-10-08). */
  do?: string;
  /** A third-person beat, already formatted by the server (asterisk-wrapped). */
  line: string;
  /** The soul who refused or could not — set for refused/impossible/lapsed,
   *  null when no one body carries the refusal (a third-soul refusal). */
  refuser_cid: string | null;
  /** A `toast` verdict's structured result (Living Inn H): the round's
   *  price and who drank. The verdict's `line` is what the box reads. */
  toast?: {
    ok: boolean;
    venue?: string;
    item?: string;
    n?: number;
    price?: number;
    paid?: number;
    price_text?: string;
    social?: number;
    gentry?: boolean;
    drinkers?: { cid: string; cups: number; trait?: string | null; you?: boolean }[];
  } | null;
  /** An ACCEPTED arm-wrestle offer's bout (2026-11-02): who put whose arm to
   *  the table, the pence that moved (0 for pride) and by how much. The
   *  outcome's narration is the server's beat; this is for the bodies. */
  bout?: { winner: string; loser: string; wager: number; margin: number;
    /** The lord TOOK a soul's challenge: the bout was held before her turn
     *  was written, so the turn's own words already answer it. */
    from_take?: boolean } | null;
}

/** Intimate scenes (Settings): fade to black, or play it out. */
export type IntimacyMode = 'fade' | 'play';

/** FADE TO BLACK: an accepted intimacy offer, told as one passage while an
 *  hour passes (db/fade_flow). `phase` says where it reads: 'before' the
 *  reply (the lord took her offer), 'after' it (she took his). */
export interface FadePayload {
  passage: string;
  after: string;
  minutes: number;
  nature: 'intimate' | 'coupling';
  finish?: 'withdraw' | 'finish' | null;
  plain?: boolean;
  partner_cid?: string | null;
  phase?: 'before' | 'after';
}

/** The fade banner: the lord, the coupling's man, chooses how it ends. */
export interface FadeChoice {
  partner_cid: string;
  partner_name: string;
  text: string;
  withdraw: string;
  withdraw_hint?: string;
  finish: string;
  finish_hint?: string;
  stage?: string;
}

/** /api/parley/fade's answer. */
export interface FadeResponse {
  ok: boolean;
  fade?: FadePayload;
  fade_choice?: FadeChoice | null;
  /** The banner's Lie together (user 11-08): she answers it in her own
   *  turn, so the client sends this offer as a chat turn; the hour fades
   *  after her reply, as she answers it. */
  fade_ask?: { what: 'lie_together'; target_cid: string; partner_name?: string } | null;
  pose_broken?: ChatTurnPayload['pose_broken'];
  body_state?: BodyState | null;
  current_date?: string;
  current_time?: string;
  needs?: NeedsPayload | null;
  world?: { ticks: number; moved: number; events: string[]; refresh: boolean };
  /** bf1105 (debug): the finish got a child. */
  debug_conceived?: { mother: string; name: string } | null;
}

/** Intimate scenes setting: fade to black (default) vs play it out. */
export function isIntimateFade(api?: BackendAPI | null): boolean {
  if (SOVEREIGN_DIST) return true;
  if (typeof localStorage !== 'undefined') {
    try {
      const raw = localStorage.getItem('intimate_scenes');
      if (raw === 'play') return false;
      if (raw === 'fade') return true;
      const setRaw = localStorage.getItem('sovereign:settings');
      if (setRaw) {
        const parsed = JSON.parse(setRaw);
        if (parsed.intimate_scenes === 'play') return false;
        if (parsed.intimate_scenes === 'fade') return true;
      }
    } catch {}
  }
  if (api?.intimacyMode) {
    return api.intimacyMode === 'fade';
  }
  return true;
}

/** A talk across a door (doors epic WP5): who is behind it and how the door
 *  stands. Rides the knock's answer and every turn of such a talk; null when
 *  the door no longer stands between them. */
export interface DoorParleyState {
  cid: string;
  room_id: string;
  door_open: boolean;
  status: string | null;
  /** The law lets the player open it from his side (the act lane's test). */
  can_open: boolean;
  /** It stands open and a knock grant lets him step in. */
  can_step_in: boolean;
  /** He cannot SEE the partner (main.sight_masked) — darkSight holds it. */
  silhouette?: boolean;
  /** He does not know WHO the partner is (main.identity_masked): no name,
   *  no dossier from her card — darkSight holds it. */
  unidentified?: boolean;
  /** SHE knocked at HIS door (user, 2026-10-12): she waits on her side of
   *  his threshold. */
  inbound?: boolean;
  /** Inbound, the door standing open: he may bid her enter. */
  can_bid_enter?: boolean;
}

/** /api/door/knock's answer (doors epic WP5). `silent` is the same whether
 *  the room was empty or someone inside kept still. */
export interface KnockResult {
  status: string;
  answer: 'open' | 'through_door' | 'silent';
  opened: boolean;
  narration: string;
  /** The answerer, name masked as the player may know them. */
  partner?: { id: string; name: string } | null;
  woken?: boolean;
  /** A live talk was taken leave of before the knock. */
  closed_previous?: boolean;
  roster?: RosterMember[];
  door_parley?: DoorParleyState | null;
  minutes?: number;
  date?: string;
  time?: string;
}

/** One result of an NPC turn's acts and feelings, as the server enacted them
 *  (backend dialogue_actions: execute_structured / execute_actions). The
 *  transcript reads three kinds of it: `kind: 'emote'` (a flourish — a bow, a
 *  gaze), `'station'` / `'contact'` (a coarse move, a touch or a blow) and
 *  `'stat'` (a heart moving: `verb` is opinion | trust | fear | attraction |
 *  esteem toward `target_id`, or `stress` on the speaker's own account;
 *  `value` is the signed change the server applied). Every other kind is
 *  bookkeeping the client reads elsewhere (poses and doors come back as
 *  `deeds`; moods, whispers and farewells have their own fields).
 *  A result with `ok: false` did not happen. */
export interface TurnAction {
  verb: string;
  kind: string;
  ok?: boolean;
  /** The soul or thing aimed at, as the server names it. TRUE name — the
   *  client names a soul from its own roster by `target_id` first. */
  target?: string | null;
  target_id?: string | null;
  /** A stat's signed change; a follow's on/off; a station's place. */
  value?: number | string | boolean | null;
  /** A blow, as opposed to a touch (kind 'contact'). */
  violent?: boolean;
  /** A gaze aimed at something that is not a person (a furnishing, or plain
   *  words such as "the treeline"): the client may print `target` as text. */
  free?: boolean;
  note?: string | null;
}

export interface ChatTurnPayload {
  /** The turn failed UPSTREAM at a cloud model (bad key, empty balance...):
   *  the bridge's newest error, on /api/chat/stream's done event only. */
  llm_error?: { seq: number; reason: string; message?: string } | null;
  /** A talk across a door (doors epic WP5): how the door stands after this
   *  turn; absent when there is none. */
  door_parley?: DoorParleyState | null;
  /** What the lord ACTUALLY said. When his body rewrote the line (drunk,
   *  exhausted, starving, frayed) this is the rewritten text, not the typed
   *  one — the streamed `edit` event says so sooner, this is the record. */
  player_message: string;
  /** The typed line, present ONLY when the editor rewrote it (the lord's
   *  body spoke first); absent or null on an ordinary turn. */
  edited_from?: string | null;
  /** The lord's own bars after the turn, when the server sent them. */
  needs?: NeedsPayload | null;
  /** The chat door's one-line account of how this line was routed (mode
   *  found, soul addressed, whether they were in reach). Shown in the box
   *  only under the Debug toggle; the server prints it regardless. */
  debug_door?: string | null;
  /** bf1105 (user 11-05, debug): a lie_together this turn got a child - shown in the box only in
   *  debug; nobody in the world knows it yet. */
  debug_conceived?: { mother: string; name: string } | null;
  /** A physical deed the typed line truly enacted (The Stage) — the gold
   *  transcript line. Absent/null when nothing matched (the line stays
   *  flavor, no signal at all). */
  act?: PlayerActPayload | null;
  /** The player's own bracket flourish ([nod] etc.) — played on their wisp
   *  unless the local echo already did (the local path wins). */
  player_emote?: string | null;
  /** The player's own bracket blow — staged like any contact block. */
  player_contact?: {
    verb: string; actor_cid: string; target_cid: string; violent: boolean;
  } | null;
  settled: boolean;
  /** A quiet round the server chose to RIDE OUT rather than close — a formal
   *  council always, an informal talk for a few beats. No turn; the parley
   *  is still live and the box must stay open. */
  lull?: boolean;
  /** The lull's own line of stage direction ("*A silence falls…*"). */
  narration?: string | null;
  /** Every composed token's answer (the act-verdict lane): what the world
   *  made of each armed deed. Present on the ordinary turn, on a lull, on a
   *  settle, and on the armed-intent turn. */
  verdicts?: ActVerdict[] | null;
  /** The NPC chose to end the conversation ([farewell]) — close the UI to solo. */
  ended?: boolean;
  /** A lull's or a settle's own pose churn (A2): the player's take or
   *  let_go token still did its deed when nobody took the floor. */
  pose_engaged?: PoseEngaged | null;
  /** The ordered churn + bodies (db/pose_churn) when no `turn` carries it. */
  body_state?: BodyState | null;
  pose_broken?: { verb: string; partners: string[]; why: string;
                  nature?: string | null; finish?: string | null;
                  bodies?: Record<string, RoomNpc['pose'] | null> | null;
                  /** db/pose_churn's stamp: the same block met twice is applied once. */
                  churn?: number | null } | null;
  /** WALK TOGETHER (P2): the same two, when nobody took the floor (a lull,
   *  a settle, the armed-intent turn) - the ordinary turn's ride on `turn`. */
  walk_self?: WalkSelf | null;
  walk_together?: WalkTogether | null;
  /** Every deed of the turn, anyone's (deed-a2): rendered ✦/✧ when present. */
  deeds?: TurnDeed[] | null;
  is_whispering: boolean;
  current_date: string;
  current_time: string;
  /** Who is in this conversation AFTER the turn (masked names, player
   *  excluded). Empty on a settle. Absent only from older payload shapes. */
  roster?: RosterMember[];
  /** What membership changed during the turn — for narration lines. */
  roster_events?: RosterEvent[];
  /** Souls the lord dismissed this turn via the immediate leave-us path.
   *  Non-empty → the client should refresh the room roster once. */
  dismissed?: string[] | null;
  /** True while another member of this talk still has a carried order waiting. */
  carried_order_pending?: boolean;
  /** A covert hand (pickpocket / plant chip) this turn: its feed lines. */
  crime_events?: string[] | null;
  /** Failed ambush launching Stage-2 fight.py — parley closes and FightStrip opens. */
  escalated_fight?: FightState | FightResult | null;
  /** Ride & talk (travel M5): set when the turn cost the road real minutes. */
  journey_ride?: {
    minutes: number;
    state: string;
    frac: number;
    interrupted: boolean;
    /** The interrupt closed the talk on the server (P3.7, R-W3 #2): the client closes it
     *  serverKnows (RoadTier.talkTo). */
    parley_closed?: boolean;
    /** The turn rode through the gate (towns-missing B5): not an interruption —
     *  the talk stays, and `arrival` says where he now stands. */
    arrived?: boolean;
    /** Where the arrival left him: the place's name, the nav the JourneyBar's
     *  arrival hands gotoNav, and ride_in when he lands indoors (his keep). */
    arrival?: { name: string; nav: HudNav; ride_in?: boolean } | null;
    events: string[];
    /** The sea's own news of the turn, with its kind (passage.SeaLine). */
    sea_news?: SeaNews[];
  } | null;
  /** Walk-and-talk S6: the NPC asked YOU to walk with them ([follow me]) —
   *  the client offers the choice as chips. */
  lead_request?: { cid: string; name: string; answers_request?: boolean } | null;
  /** Walk-and-talk S6: the NPC truly set off somewhere ([go to X] honored). */
  goto?: { room_id: string; room_name: string } | null;
  /** The lord bade his OWN page fetch someone. The server does not guess the
   *  name from the spoken line — the client opens the same picker the
   *  right-click on the page opens, and the pick posts to errandFetch. */
  fetch_prompt?: { cid: string; name: string; who: string } | null;
  /** FADE TO BLACK: the hour an accepted intimacy offer faded into. */
  fade?: FadePayload | null;
  /** FADE TO BLACK: the Withdraw/Finish banner (the lord is the man). */
  fade_choice?: FadeChoice | null;
  /** Active followers trailing the player after this turn. */
  tails?: { id: string; name: string }[];
  /** Absent when the parley settled (nobody bid) or the message resolved as
   *  a solo action — guard before reading. */
  turn?: {
    /** The conception roll's debug word (bf1107: {attempted, conceived,
     *  mother, name}) - a reply's payload carries it HERE, not at the top. */
    debug_conceived?: { attempted?: boolean; conceived?: boolean; mother: string | null; name: string } | null;
    winner_name: string;
    winner_id?: string;
    winner_role: string;
    motive: string;
    bid_score: number;
    action: string;
    /** The NPC's ONE stage direction (deed channel): flavour, rendered as
     *  the narrator's ❧ line. `action` carries the same until Epic C. */
    beat?: string | null;
    speech: string;
    /** The turn's deeds, when deed-a2 hangs them on the turn itself. */
    deeds?: TurnDeed[] | null;
    /** The lord's own body, when an accepted bed deed laid him in during
     *  the reply (A2) — the payload's `act` already falls back to it. */
    player_act?: PlayerActPayload | null;
    /** Structured stage direction: hearth|seat|window|approach|door|none. */
    move_to?: string;
    /** The cid an [approach X] walks to (who-moves audit 2026-10-12); null
     *  when she approaches the lord or nobody. Rides beside `move_to`. */
    approach_cid?: string | null;
    leave_room?: boolean;
    /** The speaker's bracket truly took a pose (The Stage M4) — walk their
     *  wisp to the named furnishing. */
    pose?: ActPose | null;
    /** The speaker's `place` act took (wheel poses): `cid` now stands (or
     *  lies, `place_lying`) in front of / behind / beside `to`. The client
     *  writes it onto that NPC's pose and stages it at once. */
    place?: {
      cid: string; do: 'front' | 'behind' | 'beside'; to: string;
      place_lying?: boolean;
    } | null;
    /** The `face` act's turn of the speaker's body (db/bind_gate.face, 2026-10-08):
     *  {"cid", "facing": away|toward, "to": cid|None} or None. */
    facing?: {
      cid: string;
      facing: 'away' | 'toward';
      to?: string | null;
    } | null;
    /** The speaker's bracket truly moved a door — swing the leaf. */
    door_act?: {
      to_room_id: string;
      to_room_name: string;
      status: DoorWord;
      bolted_by_you?: boolean;
      also?: { to_room_id: string; status: DoorWord; bolted_by_you?: boolean }[];
    } | null;
    whisper: boolean;
    /** One-shot emote for the speaker's wisp (from a hidden [shy]-style tag). */
    emote?: string | null;
    /** [gaze at X] / [bow to X]: who or what the body turns toward. */
    emote_at?: string | null;
    /** Everything the speaker's acts and feelings did this turn — emotes,
     *  moves, touches and the heart's own movement (kind 'stat'). The
     *  transcript's act lines and quiet feeling notices read it. */
    actions?: TurnAction[] | null;
    /** [touch X] / [punch X] / a consented [hug X]: one body reaching
     *  another — the client stages the approach and the receiver's answer
     *  (struck for a blow, the mirrored emote for a consented handshake,
     *  a recoil for a refusal). `barred` is the minor fence: the touch was
     *  dropped and nothing is staged or said of it. */
    contact?: {
      verb: string; target?: string; target_cid?: string | null;
      violent?: boolean; handshake?: boolean; consented?: boolean;
      reciprocal?: boolean; refused?: boolean; actor_cid?: string | null;
      barred?: boolean;
    } | null;
    /** A two-body reach aimed at the PLAYER: the chips arm answer TOKENS
     *  ([take the embrace] / [step back]) — the player IS the reply, and
     *  the offer lapses after one player turn. */
    contact_offer?: {
      verb: string; from_cid: string; from_name: string;
      /** The handshake verb under the deed channel's name (A2). */
      what?: string | null;
      /** A `walk` offer (walk-together P2): where she would walk him. */
      place_id?: string | null;
      place_name?: string | null;
      /** An arm-wrestle challenge (2026-11-02): pence from each hand, 0 = pride. */
      amount?: number | null;
      /** Whether the lord's own purse covers that stake (his to know). */
      can_cover?: boolean | null;
      /** The offerer's gender ('Male'/'Female'), for her own pronoun on the strip (2026-11-15). */
      from_gender?: string | null;
    } | null;
    /** CASES C5b: at a formal council, the speaker urged a course open on
     *  the active matter - the strip offers it to the lord to carry. */
    lead_offer?: CouncilLeadOffer | null;
    /** CASES C5c: the asked soul answered a topic question on a matter -
     *  the claim, for the transcript's record line. */
    testimony?: TurnTestimony | null;
    /** A bout HELD this turn (arm-wrestle, 2026-11-02), whoever's: the
     *  lord's, or two souls of the talk. The line is the turn's deed. */
    bout?: { winner: string; loser: string; wager: number; margin: number; from_take?: boolean } | null;
    /** WALK TOGETHER: the lord's own walk to perform / an accepted walk. */
    walk_self?: WalkSelf | null;
    walk_together?: WalkTogether | null;
    /** ASK THE WAY (Q2): a resident's own accepting answer taught him this place this turn
     *  (`lot` = the index into the town layout's buildings). Null otherwise. */
    learned_place?: { settlement_id: string; lot: number } | null;
    /** The player's own [follow] token took on this turn: the lead lane is
     *  armed server-side, so start followMode here. Distinct from the
     *  payload's `lead_request`, which is only the NPC's offer. */
    lead_started?: {
      cid: string;
      name: string;
      goto?: { room_id: string; room_name: string } | null;
    } | null;
    /** A held joint pose entered this turn: set BOTH bodies' postures and
     *  hold the pair together (steerHeldPoses). */
    pose_engaged?: PoseEngaged | null;
    /** The request's ordered churn + bodies (db/pose_churn): supersedes the
     *  two scalar slots when present. */
    body_state?: BodyState | null;
    /** A held pose broken this turn. `bodies` (body_truth.broken_dict):
     *  each partner's pose AFTER the hold, applied as it stands — absent on
     *  an older payload, when the client guesses (standDownHeld). */
    pose_broken?: { verb: string; partners: string[]; why: string;
                  nature?: string | null; finish?: string | null;
                  bodies?: Record<string, RoomNpc['pose'] | null> | null;
                  /** db/pose_churn's stamp: the same block met twice is applied once. */
                  churn?: number | null } | null;
    /** The speaker's current mood — colours their wisp. */
    mood?: string | null;
    /** d100 challenge result when the player's line triggered a check (else null).
     *  Shown only when the "Show dice rolls" setting is on. */
    roll?: DiceRoll | null;
    /** At a toll bar (Atlas phase 4c): the toll's flag after this turn —
     *  what the "Hand over the toll" chip and the Toll wedge read. */
    toll?: TollChipState | null;
    /** Server-side debug freight (prompts, the winning bid, the model's
     *  private 'thought'). Only `thought` is read here, and only when the
     *  debug setting is on — it is stored nowhere else. */
    forensics?: { thought?: string | null } | null;
    /** Recomputed every turn — gates flip mid-conversation. */
    verbs?: TurnVerb[];
    /** drama/act only: what mechanically happened. */
    applied?: string;
    /** THE BIDDING ROUND that decided this turn, keyed by the name the player
     *  may use for each soul (masked for strangers). Was typed as a bare
     *  number and is not one: the arbiter returns a card per soul. */
    bids?: Record<string, BidCard>;
    /** At a council only: the chair's own read on the clock, computed from
     *  this very bidding round. 'move_motion' | 'divide' | absent. */
    council_hint?: string | null;
    /** Nobody asked for this word. 'cuts_in' = the bid round's urgent 10
     *  playing itself; 'at_the_door' = a directed line delivered (a page
     *  with word, a seeker bursting in). The UI marks such lines. */
    unprompted?: 'cuts_in' | 'at_the_door' | null;
  };
}

/** One soul's claim on a turn — the arbiter's own words for why. */
export interface BidCard {
  /** 0–10. The floor is 4; under it, nobody claims the turn and it settles. */
  bid?: number;
  /** The arbiter's one-line reason, shown in the debug floor readout. */
  motive?: string;
  /** A high-stakes cut-in — the one bid allowed to answer the last speaker. */
  interrupt?: boolean;
  /** The name this player may use for them, masked. The cards are keyed by
   *  CID — two unmet strangers can read as the same masked name, and keying
   *  by that name silently dropped one of their bids. */
  name?: string;
}

// ---------------------------------------------------------------------------
// The lord's carried lights (room lighting, WP-INV — backend db/light_kit.py)
// ---------------------------------------------------------------------------

/** One light-kit item's state, in WORDS (never numbers): "burns about three
 *  hours more", "unlit", "the oil is low"; the tinderbox "well stocked" /
 *  "running low" / "nearly spent" / "spent". */
export interface LightItemState {
  kind: 'tinderbox' | 'light';
  light: 'candle' | 'lantern' | 'torch' | null;
  lit: boolean;
  words: string;
  can_light: boolean;
  can_snuff: boolean;
}

/** One satchel row. `light` is present on the lord's light kit only. */
export interface InventoryItem {
  id: string;
  name: string;
  value: number;
  bonus: string;
  blob?: string;
  light?: LightItemState;
  /** The hunger the item fills when eaten (Open Country phase 6); null for
   *  anything that is not food. The satchel offers Eat exactly when it is
   *  not null. */
  food?: number | null;
  /** A bought garment he carries or wears (inventory(…, { garments: true })
   *  only): `name` is the short line, `phrase` the whole of it, `worn` when it
   *  is on his back. */
  garment?: boolean;
  phrase?: string;
  worn?: boolean;
  slot?: string;
  letter_meta?: { sender: string; recipient: string; date: string; sealed: boolean; dir: 'in' | 'out'; folder?: string };
}

/** The light in the lord's hand — the HUD chip. */
export interface CarriedLight {
  item_id: string;
  light: 'candle' | 'lantern' | 'torch';
  /** "A lit lantern". */
  label: string;
  words: string;
}

export interface CarryLightResult {
  ok: boolean;
  refused: boolean;
  narration: string;
  /** The item's state after the act; null when it is gone. */
  item: LightItemState | null;
  carried: CarriedLight | null;
  /** Further lines the act turned up (a tinderbox spent, a candle out). */
  events: string[];
}

// ---------------------------------------------------------------------------
// THE CALENDAR (calendar epic P1/P2) — /api/calendar and /api/calendar/day,
// gathered by backend/db/calendar_view.py.
// ---------------------------------------------------------------------------

export type CalendarKind =
  | 'feast' | 'quarter_day' | 'shire' | 'moot' | 'council' | 'church_court'
  | 'account_day' | 'market' | 'birthday' | 'deadline' | 'journey'
  | 'appointment' | 'service' | 'rest_day'
  /** The reeves' word (B9): a merchant staying in his town, a work's expected finish, a matter he put off to a day. */
  | 'merchant' | 'work' | 'promised'
  /** A town's custom: the Michaelmas choosing of its reeve (Living Towns WP-R2). */
  | 'custom'
  /** A public punishment on a town's green — the stocks, a flogging, a hanging — once the
   *  lord knows of it (Living Towns P6, db/public_justice.calendar_entries). */
  | 'justice'
  /** A rite of a town he has been asked to - a wedding, a baptism, a burying - once the family's
   *  letter is opened (Living Towns, db/town_rites.py). */
  | 'rite'
  /** A guest to arrive, to lodge, to leave (visits epic). */
  | 'visit'
  /** An upcoming wedding of the lord or his close kin (all day; `who` is the
   *  groom and the bride). A scheduled KNIGHTING ceremony is not a kind of
   *  its own: calendar_view emits it as an 'appointment' whose `ref` is the
   *  ceremony's EventNode id ('knt_…', knights_make.schedule). */
  | 'wedding';

/** An invitee of an appointment (or the soul a birthday / deadline names).
 *  `answer` reads 'sent' until her word has reached the lord. */
export interface CalendarWho {
  cid: string;
  name: string;
  answer?: 'sent' | 'yes' | 'no';
  /** Her own line, once her word has come. */
  line?: string;
}

export interface CalendarEntry {
  kind: CalendarKind;
  /** EventNode type of an appointment-kind entry: 'appointment' | 'knighting'. */
  type?: string;
  title: string;
  /** Minute of the day; absent for an all-day mark (a feast, a birthday). */
  minute?: number;
  until?: number | null;
  place?: string | null;
  place_id?: string | null;
  who?: CalendarWho[];
  /** The EventNode id, for a sitting or an appointment. */
  ref?: string;
  /** The lord's own business (false: the county's, or another faith's). */
  mine: boolean;
  /** An appointment's node state (scheduled, gathering, open, resolved…). */
  state?: string;
  /** A matter this entry awaits the lord's answer on ('visit:<id>'): the Matters window opens at it. */
  matter_id?: string;
}

export interface CalendarDay {
  iso: string;
  /** 0 = Monday. */
  weekday: number;
  entries: CalendarEntry[];
}

export interface CalendarToday {
  iso: string;
  weekday: number;
  /** Minute of the day, 0..1439. */
  minute: number;
  /** "Monday, the 1st of January, 1066". */
  long: string;
}

export interface CalendarPayload {
  today: CalendarToday;
  days: CalendarDay[];
}

export type CalendarRowKind =
  | 'rising' | 'court' | 'meal' | 'council' | 'moot' | 'shire' | 'church_court'
  | 'service' | 'market' | 'appointment' | 'bedtime';

/** One line of the day's order. A past day's rows are what was held, and may
 *  carry any calendar kind. */
export interface CalendarRow {
  minute: number;
  until?: number;
  kind: CalendarRowKind | CalendarKind;
  title: string;
  place?: string;
  place_id?: string;
  /** An appointment row's node id and invitees. */
  ref?: string;
  who?: CalendarWho[];
}

export interface CalendarDayPayload {
  iso: string;
  weekday: number;
  /** Minutes of the day; rising and bedtime move with the season. */
  sun: { rising: number; bedtime: number; sunrise: number; sunset: number };
  seat: { fort_id: string; name: string };
  rows: CalendarRow[];
}

// ---------------------------------------------------------------------------
// APPOINTMENTS (calendar epic P3/P4) — backend/db/appointment_engine.py.
// ---------------------------------------------------------------------------

export type AppointmentVenueKind = 'room' | 'inn' | 'church' | 'market' | 'hall';

export interface AppointmentVenue {
  id: string;
  name: string;
  kind: AppointmentVenueKind;
  structure: string;
  structure_name: string;
  /** 'here': a room of the structure the lord stands in; 'town': a public
   *  venue of the seat town. */
  group: 'here' | 'town';
  /** One of the lord's own chambers. */
  own: boolean;
  /** The council's room. */
  council: boolean;
}

export interface AppointmentInvitee {
  id: string;
  name: string;
  roles: string[];
  /** A bound servant or a guard: answers yes without being asked. */
  obeys: boolean;
  councillor: boolean;
}

export interface AppointmentCreateBody {
  invitees: string[];
  venue_id: string;
  /** ISO day. */
  date: string;
  /** Minute of the day the meeting opens. */
  minute: number;
  duration_min?: number;
  /** The lord's own words, ≤ 140 chars; flavour only. */
  purpose?: string;
  door: 'page' | 'desk';
}

export interface AppointmentInviteeView {
  cid: string;
  name: string;
  obeys: boolean;
  /** 'sent' until her word has reached the lord. */
  answer: 'yes' | 'no' | 'sent';
  line?: string;
  arrived?: number;
}

export interface AppointmentView {
  id: string;
  /** scheduled → gathering → open → resolved | lapsed | cancelled. */
  state: string;
  abs_minute: number;
  date: string;
  minute: number;
  duration_min: number;
  venue: { id: string; name: string; structure_name: string };
  purpose: string;
  door: string;
  invitees: AppointmentInviteeView[];
}

export interface AppointmentWarning {
  /** council_sitting | council_room | moot. */
  kind: string;
  message: string;
  who?: string[];
}

export interface AppointmentCreated extends AppointmentView {
  warnings: AppointmentWarning[];
}

/** A structured refusal off an appointment call (HTTP 4xx `detail: {reason,
 *  message}` — past, too_far, household_night, bad_venue, bad_invitee,
 *  bad_date, bad_minute, no_invitees, too_many, bad_door, not_live), or null.
 *  FastAPI's own validation 422 (a list of field errors) reads as 'invalid'. */
export function appointmentRefusal(err: unknown): { reason: string; message: string } | null {
  const e = err as { status?: number; detail?: unknown } | null;
  if (!e || typeof e.status !== 'number' || e.status < 400 || e.status >= 500) return null;
  const d = e.detail as { reason?: unknown; message?: unknown } | unknown[] | null | undefined;
  if (d && !Array.isArray(d) && typeof d === 'object' && typeof d.message === 'string') {
    return { reason: String(d.reason ?? ''), message: d.message };
  }
  return { reason: 'invalid', message: 'That cannot be arranged as it stands.' };
}

// ---------------------------------------------------------------------------
// THE SPAN (plans/the-span.md) — backend/span_api.py over db/span_engine.py
// (intent / begin / step / carry_on / stop / chronicle) and the lord's menu
// from db/span_pursuits.lord_menu. Day fields are PYTHON DATE ORDINALS.
// ---------------------------------------------------------------------------

/** The six "wake me for" switches (span_engine.DEFAULT_WAKES). */
export type SpanWakeKey = 'letter' | 'summons' | 'war' | 'appointment' | 'kin' | 'health' | 'council' | 'moot';

/** One person a pursuit may aim at, named as the lord knows them. */
export interface SpanPursuitTarget {
  id: string;
  name: string;
  /** The odds against THIS soul (their regard of the lord weighs the dice). */
  odds_word?: string;
  /** The biggest pull on those odds, a short phrase ('Tofa is not drawn to you'); '' if none. */
  why?: string;
}

/** One entry of the lord's pursuit menu (span_pursuits.lord_menu), in the
 *  book's order; labels and families are the server's (span_tables). */
export interface SpanPursuit {
  id: string;
  label: string;
  family: string;
  targets: SpanPursuitTarget[];
  /** Reckoned against the first target only (the server's own reading). */
  odds_word: string;
  /** '' when the pursuit costs nothing. */
  cost_word: string;
  /** What a bad result costs, one plain sentence (span_tables.RISK_LINES). */
  risk_line?: string;
  /** Why it cannot be picked now (no soul to aim at). */
  unavailable?: string;
}

/** A slot as the book sends it to /api/span/begin. */
export interface SpanSlotPick {
  pursuit: string;
  target: string;
}

/** A wake: the day stopped for this. `may_carry_on` false = attend it. */
export interface SpanWake {
  kind: string;
  /** A letter id (letter), an instrument id (an answer awaited), a war id,
   *  a soul id (kin, health) or an appointment id. */
  ref: string;
  text: string;
  may_carry_on: boolean;
}

export interface SpanHeadline {
  day: number;
  text: string;
  /** bf1105: the word a servant brought (who told him; what it opens to) - absent otherwise. */
  news?: SpanNews;
}

/** bf1105 (user 11-04): in a Span the servants tell the lord the day's news (word.span_tell_due).
 *  The line names who told him; clicking it opens where the detail lives. */
export interface SpanNews {
  day?: number;
  text: string;
  teller?: string;
  teller_cid?: string;
  kind?: string;
  ev_id?: string;
  deed_id?: string;
  war_id?: string;
  facts?: string[];
}

/** A soul of the house who waits on the lord with a petition. */
export interface SpanPetition {
  cid: string;
  name: string;
  roles: string[];
  kind: string;
  ask: string;
}

/** The open span (span_state.open_span); a closed one carries its
 *  Chronicle's sections as well. */
export interface SpanOpen {
  id: string;
  /** bf1105: the servants' word told so far this span (compact; matched to headlines by text). */
  news?: SpanNews[];
  start_day: number;
  start_min: number;
  days: number;
  done: number;
  slots: { slot: number; pursuit: string; target: string }[];
  wakes: Record<string, boolean>;
  headlines: SpanHeadline[];
  wake: SpanWake | null;
  status: 'open' | 'closed';
  prisoner?: boolean;
  dates?: string;
  pursuits?: string[];
  house?: string[];
  toward_you?: string[];
  toward_asks?: SpanTowardAsk[];
  realm?: string[];
  world?: string[];
  paragraph?: string;
  petitions?: SpanPetition[];
}

export interface SpanMission {
  id: string;
  kind: string;
  label: string;
  officer_cid: string;
  officer_name: string;
  target_tid: string;
  due_day: number;
  days_left: number;
  state: string;
  phase: string;
}

export interface SpanWork {
  county_id: string;
  county_name: string;
  title_id: string;
  key: string;
  name: string;
  weeks_done: number;
  weeks_needed: number;
  weeks_left: number;
  started_day: number;
}

export interface SpanWar {
  id: string;
  cb: string;
  attacker_title: string;
  defender_title: string;
  goal_title: string;
  status: string;
  started_day: number;
  declared_on_me: boolean;
  line: string;
}

export interface SpanInstrument {
  id: string;
  kind: string;
  dir: 'in' | 'out';
  from_cid: string;
  to_cid: string;
  sent_day: number;
  arrive_day: number;
  days_left: number;
}

export interface SpanAppointment {
  id: string;
  /** Absolute minute (ordinal * 1440 + minute of day). */
  abs: number;
  room_name: string;
  when: string;
  with_name: string;
}

/** "While you are away" (span_engine._while_away_ledger). */
export interface SpanLedger {
  missions: SpanMission[];
  works: SpanWork[];
  wars: SpanWar[];
  instruments: SpanInstrument[];
  appointments: SpanAppointment[];
  pending_trip: { trip_id: string; depart_at: unknown; muster: unknown } | null;
}

/** A Chronicle (span_engine.chronicle / a history summary). */
export interface SpanChronicle {
  id: string;
  /** "1066-09-15 .. 1066-09-22". */
  dates: string;
  start_day: number;
  days_done: number;
  pursuits: string[];
  /** bf1104 (report 20261104-000947): each pursuit line with whose regard it moved and by how
   *  much, net over the span, as the lord knows them (parallel to `pursuits`; absent on old spans). */
  pursuit_lines?: SpanPursuitLine[];
  house: string[];
  /** bf1105 (user 11-04): who in the household spent the span on the lord, and how it went
   *  for them - one line each (absent on older spans). */
  toward_you?: string[];
  /** bf1105 (user 11-04): those who spent it ON him in a way he answers (a flirt, a courtship,
   *  friendship, preaching) - how did he respond? His answer moves his feelings and theirs. */
  toward_asks?: SpanTowardAsk[];
  /** bf1105 (debug): the House lines with their two-way feelings. */
  house_lines?: SpanHouseLine[];
  /** bf1105 (user 11-05, debug): each 'try for a child' / 'be intimate' beat's roll. */
  conceptions?: SpanConception[];
  realm: string[];
  world: string[];
  /** The model-written opening; '' when there is none. */
  paragraph: string;
  headlines: SpanHeadline[];
  petitions: SpanPetition[];
  status?: string;
}

/** bf1105: a soul spent the span on the lord - how did he respond? */
export interface SpanTowardAsk {
  key: string;
  actor: string;
  name: string;
  pursuit: string;
  /** What they did, as the lord would put it (no outcome). */
  line: string;
  choices: { id: 'welcome' | 'pass' | 'rebuff'; label: string }[];
  /** The choice he made, null while unanswered. */
  answered: 'welcome' | 'pass' | 'rebuff' | null;
  /** bf1105: once answered - how they took it (the letters' words) and the moves AS APPLIED
   *  (theirs toward him; his own toward them), the numbers shown in debug. */
  felt_line?: string;
  felt_tone?: 'good' | 'bad' | 'none';
  felt?: { moves: SpanFeltMove[]; yours: SpanFeltMove[] };
}

export interface SpanFeltMove {
  stat: string;
  asked: number;
  moved: number;
}

/** bf1105 (debug): one baby beat's roll. */
export interface SpanConception {
  partner: string;
  partner_name: string;
  pursuit: string;
  beat: number;
  p: number;
  conceived: boolean;
  no_roll: string;
}

/** bf1105 (debug): a House line with the feelings its beats moved between the two souls. */
export interface SpanHouseLine {
  line: string;
  pair: { from: string; to: string; stat: string; delta: number }[];
}

/** bf1104: one pursuit's line and the regard it moved. */
export interface SpanPursuitLine {
  line: string;
  regard: Array<{ cid: string; name: string; stat: string; delta: number }>;
  regard_more?: number;
}

export interface SpanIntent {
  ok: boolean;
  reason?: string;
  spans: number[];
  /** Slots by the lengths in `spans` ("7": 2). */
  slots: Record<string, number>;
  wakes: Record<SpanWakeKey, boolean>;
  refusal: string | null;
  open_span: SpanOpen | null;
  pursuits: SpanPursuit[];
  prisoner?: boolean;
  while_away?: SpanLedger;
  history?: SpanChronicle[];
  /** Today: an ordinal, ISO, and the minute of the day. */
  day?: number;
  date?: string;
  time?: number;
  /** Vampire player only: warning text when blood-thirst turns urgent within a span. */
  vampire_thirst_warning?: string | null;
  /** Vampire player only: whole days remaining before blood-thirst wakes the span early. */
  vampire_safe_days?: number | null;
}

export interface SpanBeginResult {
  ok: boolean;
  reason?: string;
  error?: string;
  span?: SpanOpen;
  open_span?: SpanOpen;
}

export interface SpanStepResult {
  ok: boolean;
  reason?: string;
  error?: string;
  day: number;
  /** ISO date, and the minute of the day (an int, not clock text). */
  date: string;
  time: number;
  headlines_today: string[];
  /** bf1105: the servants' word of the day, structured (its text is also in headlines_today). */
  news_today?: SpanNews[];
  wake: SpanWake | null;
  done: boolean;
  span: SpanOpen | null;
  weather?: WeatherNow;
  weather_map?: WeatherMap;
}

export interface SpanCarryResult {
  ok: boolean;
  reason?: string;
  error?: string;
  span: SpanOpen | null;
}

export interface SpanStopResult {
  ok: boolean;
  reason?: string;
  error?: string;
  day?: number;
  date?: string;
  time?: number;
  done: boolean;
  span: SpanOpen | null;
}

export interface SpanChronicleResult {
  ok: boolean;
  reason?: string;
  error?: string;
  chronicle: SpanChronicle | null;
}

/** Scarcity v2.6/v2.10: one tier of the feast menu. */
export interface FeastQuote {
  tier: string; ok: boolean; reason?: 'chest' | 'store' | string;
  coin_d: number; bought_d: number; total_d: number; food_pd: number;
  heads_hall: number; heads_open: number; store_pd: number; chest_d: number;
  dearth: string[]; expected: string; below: boolean; above: boolean; mult: number;
  wine?: number; spice?: number; guests?: number;
}
export interface FeastOptions {
  ok: boolean; reason?: string; occasion: string; occasions: string[]; tiers: string[]; rank: string;
  quotes: FeastQuote[]; max_tier: string | null; expected: string; recent: number; mult: number; chest_d: number;
}
export interface FeastResult {
  ok: boolean; reason?: string; error?: string; tier?: string; coin_d?: number; bought_d?: number; food_pd?: number;
  mult?: number; dearth?: string[]; needs_confirm?: boolean; max_tier?: string; opinion_n?: number; lines?: string[];
}
export interface WeddingTerm {
  a: string; b: string; a_name?: string; b_name?: string; wed_day: number; days_to: number; dowry_d: number;
  payer: string; payee: string; you_pay: boolean; you_host: boolean; tier: string; frozen: boolean;
  options?: { quotes?: FeastQuote[]; expected?: string; max_tier?: string | null };
  default_tier?: string; dowry_chest_ok?: boolean;
}
export interface EndowKind {
  kind: string; coin_d: number; stone?: number; timber?: number; piety: number; clergy: number; ok: boolean; reason?: string;
}

/** Scarcity v2.12: a foreign cog's cargo of a good the whole map lacks, held for the lord's word. */
export interface LifelineOffer {
  id: string; good: string; name: string; units: number; unit_d: number; total_d: number;
  afford_units: number; pay_d: number; county_id: string; county_name: string;
  raised_day: number; expires_day: number; days_left: number;
}

/** Scarcity v2.11: the lord's own realm as his council reports it. */
export interface CouncilIntel {
  steward: { cid: string; tier: string } | null;
  marshal: { cid: string; exact: boolean } | null;
  corruption: { county_id: string; title_id: string; band: string | null; vague: boolean; worst: boolean; trend: number | null; rumour: string | null }[];
  banditry: { county_id: string; band: string | null; trend: number | null; exact: number | null; stale: boolean }[];
  unrest: { title_id: string; band: string; trend: number | null }[];
  spymaster: null | {
    cid: string; at_home: boolean;
    worst: { county_id: string; take_band: string; take_about_d: number } | null;
    culprit: { title_id: string; cid: string; name?: string } | null;
    claims: { cid: string; title_id: string; kind: string; name?: string | null }[];
  };
}

// ---------------------------------------------------------------------------
// VISITS (11-05, backend/visits_api.py). Days are ordinals (the server's count).
// ---------------------------------------------------------------------------

export interface VisitPurpose { id: string; label: string }

export interface VisitMode {
  ok: boolean;
  reason?: string;
  code?: string;
  earliest_arrive_day?: number;
  earliest_arrive_iso?: string;
  purposes?: VisitPurpose[];
  road_days?: number;
  letter_days?: number;
}

export interface VisitOptions {
  cid: string;
  /** with ?here=true: the soul stands with him now (a face-to-face ask is possible) */
  here?: boolean;
  name: string;
  today: number;
  today_iso: string;
  stay: { min: number; max: number; default: number };
  modes: { invite: VisitMode; ask: VisitMode };
}

export interface VisitProposalBody {
  cid: string;
  arrive_day: number;
  stay_days: number;
  purpose: string;
  body?: string;
  greeting?: string;
  closing?: string;
}

export interface VisitProposalResult {
  ok: boolean;
  code?: string;
  reason?: string;
  visit_id?: string;
  letter_id?: string;
  narration?: string;
  arrive_day?: number;
  depart_day?: number;
}

export interface VisitMine {
  id: string;
  role: 'host' | 'guest';
  cid: string;
  name: string;
  purpose: string;
  arrive_day: number;
  depart_day: number;
  stay_days: number;
  arrive_iso: string;
  depart_iso: string;
  state: string;
  awaiting: 'their_answer' | 'my_answer' | '';
  proposer: 'me' | 'them';
  round: number;
}

export interface VisitStay {
  id: string;
  cid: string;
  name: string;
  purpose: string;
  state: 'staying' | 'leaving' | string;
  arrive_day: number;
  depart_day: number;
  depart_iso: string;
  days_left: number;
  ask: { kind: 'stay' | 'leave'; days: number; day: number } | null;
  farewell: { sought: boolean; ride_offer: boolean } | null;
  reasons: string[];
}

export interface VisitGateParty {
  id: string;
  cid: string;
  name: string;
  purpose: string;
  arrived_day: number;
  waits_until_day: number;
}

export interface VisitStayAnswer {
  ok: boolean;
  code?: string;
  accept?: boolean;
  line?: string;
  new_depart_day?: number;
  narration?: string;
  reason_true?: boolean | null;
}

export interface VisitHereResult {
  ok: boolean;
  code?: string;
  reason?: string;
  visit_id?: string;
  answer?: 'yes' | 'no' | 'another_time';
  why?: string;
  arrive_day?: number;
  depart_day?: number;
  counter_day?: number;
  owes_answer?: boolean;
  narration?: string;
  lines?: string[];
}

export interface SleepBedStatus {
  ok: boolean;
  room_id: string | null;
  room_name: string | null;
  wake_minute: number;
  wake_hour: number;
  wake_label: string;
  reason: string | null;
}
