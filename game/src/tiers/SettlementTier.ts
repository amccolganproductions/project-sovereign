import {
  type AbstractMesh,
  Color3,
  KeyboardEventTypes,
  type Mesh,
  MeshBuilder,
  PointerEventTypes,
  Scene,
  StandardMaterial,
  TransformNode,
  Vector3,
} from '@babylonjs/core';
import { AdvancedDynamicTexture, TextBlock } from '@babylonjs/gui';
import { makeWorldLabel } from '../world/labels';
import { distToRing, pointInRing } from '../world/geometry';
import { syncPlate } from '../core/nameplates';
import { HoverLabel } from '../ui/HoverLabel';
import { InfantUI, infantPersonMenu, infantStub, openInfantCard, runInfantCarry, toInfantVisual } from '../ui/InfantUI';
import { closeGravePopover, openGravePopover } from '../ui/GravePopover';
import { CLEAR, PALETTE, applyHouseGrade, flatMat } from '../render/palette';
import { atmosphereOf, installAtmosphere } from '../render/atmosphere';
import { installWeather } from '../render/weather';
import { driveSceneSnow } from '../render/snowCover';
import { installSunShadows, resolvedGraphics } from '../render/sunShadows';
import { buildSettlementStructures, type StructureOutput } from '../render/settlementBuildings';
import { buildTownWall } from '../render/townWall';
import {
  LEAT, MOAT, type MoatShape, bridgeDeckAt, buildMoatWater, carveLeat, carveMoat, keepOffMoat, moatLevel, moatSdf, moatShape, servedBenches,
  terrainSegments,
} from '../render/castleMoat';
import { natureTileTexture } from '../render/natureTiles';
import { prewarmKeepTextures, prewarmSettlementTextures } from '../render/texPrewarm';
import {
  type SettlementDress, type SettlementWild, type Surround, type TownCrossings, buildSettlementWild, builtGroundOf, isCrossing, layTownGround,
  inTownCastle, leatShape, riverWet, townCrossings, townLeats, townWaterInto, townWet, withTownCastle,
} from '../world/wild/fromSettlement';
import { type EstateWalk, buildPale, carveQuarry, estateMillSlot, estateRaces, estateWalk, hamletOf } from '../world/wild/estateWorks';
import { followShadowReach } from '../world/wild';
import { worldDateKey, worldMinute } from '../core/timeBus';
import { isDark } from '../core/sun';
import { washStainsItem } from '../core/affordances';
import { cinematicCamera } from '../core/cinematicCamera';
import { planSession } from '../core/planSession';
import { stationColour } from '../render/station';
import { moodColour } from '../render/mood';
import { WispKit, type Wisp } from '../render/wisps';
import { TownFolk, type FolkLook } from '../render/townFolk';
import { promotedWaypoints } from '../render/promoteWalk';
import { PLAYER_FIGURE_DEFAULTS, figureParamsFrom } from '../render/ghostFigure';
import { bodyRefOf } from '../render/people/host';
import type { FigureParams } from '../render/ghostFigure';
import {
  closeActiveParley, holdParleyFloor, openerInActiveParley, openParley, PLACE_LEARNED_EVENT, resumeParleyAfterSwitch, suspendedParley,
  type ParleyHooks,
} from '../core/parley';
import { createParleyHooks, type ParleyOpenOpts, type ParleyTier, type TierStaging } from '../core/parleyHooks';
import { earshotIds, emitPresence, sameEarshot, type PresencePlayer, type PresenceRow } from '../core/presenceFeed';
import { createEntryEvents } from '../core/entryEvents';
import { handleRestoredCompany, type RestoredCompany } from '../core/restoredCompany';
import { type Crossing, afterFootTravel, crossToTier, handOffTalk } from '../core/tierCrossing';
import { insidePoly, lineDist } from '../world/wild/layout';
import { inviteToParley, openParleyTab } from '../core/npcMenu';
import { setDoorPartner } from '../core/darkSight';
import type { MenuHeader, MenuItem } from '../ui/ContextMenu';
import { RoadRouter, gridAround } from '../sim/roadRouter';
import { createCompanionSteer } from '../sim/companionSteer';
import { createBodyEngine, postureDiffers, type BodyEngine, type BodyHost, type BodyNav, type BodyRoster } from '../sim/bodyEngine';
import { SpotManager, type Station } from '../sim/SpotManager';
import { createStationPicks } from '../sim/stationPicks';
import { setActBodyHook } from '../core/acts';
import { poseFamily } from '../render/pose';
import { createFightStaging } from '../core/fightStaging';
import { createCorpseLayer, type CorpsePlace } from '../sim/corpseLayer';
import { setForcedRestHooks } from '../core/forcedRest';
import { LEAD_GAP, createLedWalk, followAfterPresence } from '../sim/ledWalk';
import { createWalkGate } from '../core/walkGate';
import { streetPlaces } from '../core/streetPlaces';
import { CameraRig, HUMAN_CLOSE } from '../core/CameraRig';
import { PARLEY_RANGE, onLeftTap, onRightClick } from '../core/interact';
import { mountTierActions, type ExtraAt } from '../core/tierActions';
import { emitTutorialAction } from '../core/tutorial';
import { PlaceCard } from '../ui/PlaceCard';
import type { PlaceCardAction } from '../ui/PlaceCard';
import { closeTownServices, openSiteInspection } from '../ui/townServices';
import { announceTimeAdvance } from '../core/timeBus';
import { WalkMeter } from '../sim/WalkMeter';
import { startTownWelcomeChips } from '../ui/townWelcomeChips';
import { startKeyChips } from '../ui/keyChips';
import { startIdlePulse, type GroundsHeard } from '../core/idlePulse';
import { createTalkVoice, inEarshot, STREET_EARSHOT_M, TALK_LINE_MS } from '../core/sceneTalk';
import { settings } from '../core/settings';
import { cleanSpeech } from '../sim/speech';
import { followMode, type FollowTarget } from '../core/followMode';
import { worldStore } from '../world/WorldStore';
import { Heightfield, buildTerrainMesh } from '../world/Heightfield';
import { showClickMarker } from '../world/clickMarker';
import { stampSettlement } from '../world/stamping';
import { GroundField, applyGroundSurface } from '../render/settlementGround';
import { doorWays, isEstate, isRuralLand, landTint, layLandField, packLandField, roadWidth, settlementRoads } from '../render/settlementLand';
import { layCourts, placeCourtPieces, servedCourts } from '../render/castleCourts';
import {
  buildJusticeProps, buildSettlementDressing, GALLOWS_DECK_Y, type JusticeProp, type JusticePropKind, type JusticeSpot,
  type MarketStallVisual, STOCKS_SEAT_Y, stallLocal, stallPoint, type StallSpot,
} from '../render/settlementDressing';
import { buildSettlementLife } from '../render/settlementLife';
import { standLordsHorse, type LordsHorse } from '../render/lordsHorse';
import { placeAtPointer } from '../ui/uiZoom';
import { buildBaileyWorks, buildSiegeCamp } from '../render/siegeCampProps';
import { handFlameLookOutdoors, installOutdoorLights, installWindowGlow, installWindowSchedule } from '../render/settlementGlow';
import { fireGainOf, installHandLights, nightRamp } from '../render/handLights';
import { FireLights } from '../render/flames';
import { looksLikeShop as tradeLooksLikeShop, slotCalled, townTradeOf } from '../render/townTrades';
import { buildTownSigns } from '../render/townSigns';
import { armsOf } from '../ui/heraldry/armsResolver';
import type { ArmsSpec } from '../ui/heraldry/index';
import { TownLabels, type TownDynamicLabel, type TownLabelSite } from '../ui/TownLabels';
import { TownDirectory, type TownPlace } from '../ui/TownDirectory';
import type { BaileyWorkAnchor, BaileyWorksOverlay, BuildingAsset, ChatTurnPayload, DoorParleyState, DoorRefusalKind, EntryEvent, GraveEntry, HorseLook, InfantCarryRequest, KnockResult, LayoutBuilding, MarketCross, MarketHours, MarketStall, RoomInfant, RoomNpc, RoomShop, SettlementPayload, SiegeCampOverlay, WalkPoint, WalkSelf } from '../net/BackendAPI';
import type { StallOpts } from '../ui/TradePanel';
import { posternSeen, type PosternPick } from '../render/timberWorks';
import { landWhereHeld, withSally } from '../ui/sally';
import { KnownPlaces } from '../net/knownPlacesApi';
import { holdTownRaising } from '../ui/townRaising';
import { ApproachHolds } from '../core/approachHolds';
import { registerHere, unregisterHere } from '../core/placeHere';
import type { Tier, TierContext, TierParams } from '../core/SceneManager';


/** What presence mode lends the base build's street menus: the wisp's
 *  stroll (roads, pose/clock side effects). Null while the settlement is
 *  only seen through the spyglass — no legs, no walking items. */
interface StreetPresence {
  /** Resolves true when he got there, false when a newer course cut the walk short. */
  strollTo(x: number, z: number, viaRoads?: boolean): Promise<boolean>;
  /** Distance from the lord's live position to (x, z). */
  distTo?(x: number, z: number): number;
  /** Bill the street's last metres before the ground changes (WalkMeter.settle). */
  settleWalk(): Promise<void>;
  /** What the pulse says he overheard (B4): street talk voiced in earshot. */
  hear(heard: GroundsHeard): void;
  /** WALKING IS A CHIP IN A TALK (core/walkGate): in a talk, arm the Walk chip for this
   *  input and answer true (nothing moves until the turn's verdict); else false. */
  armWalk(placeId: string, placeName: string, label: string, point: WalkPoint, then?: () => void): boolean;
  /** The idle pulse's body hooks (on-foot P2.2a.2, the keep's): what the street draws each body
   *  doing (the server's drift detector reads it), and the drifted souls healed by the book. */
  bodySnapshot?(): Record<string, [string | null, string, boolean]> | undefined;
  onDrift?(cids: string[]): void;
  /** (w2+3 review Neon C22 / Carbon C18) The street's own pause of the pulse: he lies collapsed
   *  (core/forcedRest's night), and no pulse walks the street on round him meanwhile. */
  paused?(): boolean;
  /** (MKT-b) The market square from these streets, set once the street life stands: its card (a stall
   *  by its index in `stalls`, else its open ground at `at`; `raise` wakes its lot when the world has no
   *  Market there yet) and a walk onto it (a clear spot); `arrive` then steps him onto it as ground this
   *  scene draws (its Structure id or `lot:<i>`; `lead`: behind his guide). */
  market?: {
    card(stall: number | null, at: [number, number], raise: () => Promise<string | null>):
      { name: string | null; line: string; actions: PlaceCardAction[] };
    walk(x: number, z: number): Promise<boolean>;
    arrive(sid: string, lead: boolean): Promise<boolean>;
  };
}
interface StreetHooks {
  presence: StreetPresence | null;
  /** Through a building's door by its structure (or `lot:<i>`) id, from where he stands
   *  (the base build's enterBuilding): resolves true once he crossed. */
  enterBy?: (placeId: string, opts?: { following_lead?: boolean }) => Promise<boolean>;
  /** The lord's own name, lent by presence mode (/life's player block carries none: w1 review U6). */
  playerName?: () => string | null | undefined;
  /** The market's stalls as the dressing stood them: the street life puts
   *  its sellers behind them (WP-M). Empty without a market. */
  stalls: StallSpot[];
  /** The town life layer's props (settlementLife.occupied): the market
   *  cross, wells, carts. Null on castle grounds. */
  occupied: ((x: number, z: number, r: number) => boolean) | null;
  /** The benches the life layer stood (settlementLife.benches): presence mode makes them furniture
   *  (the furniture route) and seats bodies on them (on-foot P2.2a.2). Empty on castle grounds. */
  benches: { key: string; x: number; z: number; yaw: number }[];
  /** Distance to the nearest building body (the ground field's footAt). */
  footAt: ((x: number, z: number) => number) | null;
  /** Inside a building, keep, tower or wall footprint (not on a road, gate passage or deck): a walk goes round it. */
  blockedAt?: ((x: number, z: number) => boolean) | null;
  /** A castle's revetments as drawn (settlementBuildings revetEdges/revetGaps): walks cross only at the gaps. */
  revets: { edges: [number, number, number, number][]; gaps: [number, number][] } | null;
  /** (PLAN_CT2 T5a) A town's water on the open-country ground (fromSettlement.townCrossings): walks keep off the
   *  river and the wider streams but on a bridge or a ford, and stand on a bridge's deck. Null elsewhere. */
  water: TownCrossings | null;
  /** (PLAN_CT2 C1) A town castle's feed and overflow (fromSettlement.townLeats): walked over only at a culvert. */
  leats: MoatShape[];
  /** (estates-scene2) An estate's fishponds and deer pale as the walk keeps off them (estateWorks.estateWalk). */
  estate?: EstateWalk | null;
  /** What he knows of this town's lots (Towns M6 P10): everything in his own
   *  realm and on castle grounds; in a strange town only what he has learned.
   *  Presence mode reads signs into it; every name shown asks it first. */
  known: KnownPlaces;
  /** Where each lot's sign is READ from (Q6): its drawn front door on the wall face, and that
   *  face's outward normal (the built scene's signSpots). A lot with no drawn door is absent and
   *  falls back to its door spur, read from the side away from the lot's middle. */
  signFronts: Map<number, { x: number; z: number; nx: number; nz: number }>;
  /** The streets as drawn: the layout's roads with every door's spur, welded (junctions split, spur ends
   *  joined) — the ONE network the ground is laid by and the walks are routed on (bug 20261202-220814). */
  roads?: SettlementPayload['layout']['roads'];
  syncStalls?: (stalls: readonly MarketStallVisual[] | null, openDefault?: boolean) => void;
  setMarketHours?: (h: MarketHours | null) => void;
  setStallLabels?: (labels: readonly TownDynamicLabel[]) => void;
  pickStallAtPointer?: () => { stall: number; x: number; z: number } | null;
  openMarketBoard?: (x: number, z: number, structureId?: string | null) => void;
  drinkAtWell?: (x: number, z: number) => void;
  washAtWell?: (x: number, z: number, run: () => void) => void;
  /** Re-sync the hitching rail & party mounts when arrival state refreshes (OI-486, OI-692). */
  syncArrival?: (arrival: SettlementPayload['arrival']) => void;
}

const possPronoun = (p?: string | null): 'his' | 'her' | 'their' =>
  p === 'she' || p === 'her' ? 'her' : p === 'he' || p === 'his' ? 'his' : 'their';

/** What an unlearned lot of a strange town is called wherever its name would
 *  show (Towns M6 P10): its outward look only. Its painted sign still hangs —
 *  that is how he learns it. */
const UNLEARNED_CALLED = 'A building';
/** Sign-reading range, metres from a door (Towns M6 P10). The board hangs on a
 *  bracket beside the door: legible from the middle of the widest street (the
 *  king's road is 5.4 m) plus a short door spur, a few metres beyond the
 *  3 m at which he is said to stand AT a door (the intent timer's DOOR_NEAR_M).
 *  No dwell: a man walking briskly past six doors reads all six. */
const SIGN_READ_M = 7;
/** ...and only from BEFORE the sign's face (Q6): this much behind the door's wall plane still
 *  counts (the door's own depth, a bracket board seen edge-on from beside the jamb). */
const SIGN_FRONT_GRACE_M = 0.25;
/** How often the walk is checked for signs read (each check sweeps the path
 *  walked since the last, so no pace skips a door). */
const SIGN_READ_EVERY_MS = 250;
/** `?ground=old`: castle grounds on the old ground (the A/B of PLAN_WILD W2; retired in W14). */
const OLD_GROUND = new URLSearchParams(location.search).get('ground') === 'old';
/** The ground a click lands on: the old terrain mesh, or the open country's chunks (`metadata.isGround`). */
const isGroundMesh = (m: AbstractMesh | null | undefined): boolean =>
  m?.name === 'terrain' || !!(m?.metadata as { isGround?: boolean } | null | undefined)?.isGround;
/** (MKT gate C4) THE market square, open ground of the town - never a Fish Market, which stays an ordinary
 *  quay shop entered at its door with its Fishmonger indoors (render/townTrades.ts: "not the market square"). */
const isMarketSquareName = (name: string): boolean => /market/i.test(name) && !/fish ?market/i.test(name);
/** (MKT gate C1) Right-clicks a market stall answered (the base build's menu): presence mode's own handler,
 *  run after it on the same click, keeps its "Walk here" for the ground behind the stall to itself. */
const STALL_CLICKS = new WeakSet<Event>();

/**
 * Tier 3 — Settlement, overhauled. Same voronoi/charter foundation, fresh
 * presentation: the terrain is STAMPED (flat pads under lots, carved
 * roadbeds) before meshing so nothing clips; streets are chained, corner-
 * rounded, terrain-hugging ribbons; buildings are gabled with varied
 * facades, chimneys, door marks facing their spur; the ground tints to
 * packed earth where the town has worked it.
 */
/** Places already asked to be raised (BackendAPI.raiseAhead) this session,
 *  from inside them: a town built, or anything that is no town. */
const raisedHere = new Set<string>();
/** A v2 plot with no building to enter (backend db/town_layout.NO_DOOR_STATES). */
const NO_DOOR_PLOT_STATES: readonly string[] = ['spare', 'fallen', 'burnt', 'building', 'abandoned'];
const PLOT_BUILD_STAGES = ['groundwork', 'foundations', 'walls rising', 'roof & timber'];
function plotStateLine(slot: LayoutBuilding): string {
  switch (slot.plot_state) {
    case 'spare': return 'A vacant toft with nothing built upon it.';
    case 'building': return `Active construction yard — ${PLOT_BUILD_STAGES[Math.max(0, Math.min(3, slot.build_stage ?? 0))]}.`;
    case 'abandoned': return 'Abandoned unfinished work, left half-built to the weather.';
    case 'fallen': return 'A fallen ruin of tumbled stone and weathered timber.';
    case 'burnt': return 'A burnt shell of charred timbers and ash.';
    default: return 'Nothing stands on this plot to enter.';
  }
}

/** A lot the server has just raised (its Structure id): its door under that id at once, as the
 *  served doors key a raised building - the Walk to... list, a walk chip and a lead all look a
 *  door up by it (w1 review U8: one raised while he stayed on the street dropped out of them). */
function raisedAs(payload: SettlementPayload, slot: LayoutBuilding, lotIdx: number, sid: string): void {
  slot.structure_id = sid;
  const d = payload.doors[`lot:${lotIdx}`];
  if (d && !payload.doors[sid]) payload.doors[sid] = d;
}
/** The street's walking pace, m/s: the lord's, his company's and every
 *  townsman's (user 11-12: "walk at the follower's pace"). */
const TOWN_WALK = 1.6;
/** Hasten (as indoors): everyone in the stroll at three times the pace;
 *  the hours it costs are the same (the meter bills metres, not seconds). */
const TOWN_HASTE = 3;
/** A walk shorter than this is not worth offering to hurry. */
const TOWN_HASTE_OFFER_M = 25;

export class SettlementTier implements Tier {
  readonly name = 'settlement' as const;
  private overlayScene: Scene | null = null;
  private siegeCampHandle: { key: string; dispose(): void } | null = null;
  private baileyWorksHandle: { key: string; dispose(): void } | null = null;

  dispose(): void {
    this.siegeCampHandle?.dispose();
    this.siegeCampHandle = null;
    this.baileyWorksHandle?.dispose();
    this.baileyWorksHandle = null;
    this.overlayScene = null;
  }

  private syncMilitaryOverlays(
    scene: Scene,
    settlementId: string,
    camp: SiegeCampOverlay | null | undefined,
    works: BaileyWorksOverlay | null | undefined,
    groundAt: (x: number, z: number) => number,
  ): void {
    if (this.overlayScene !== scene) {
      this.dispose();
      this.overlayScene = scene;
    }
    const atkArmsKey = camp?.attacker_arms?.field?.t?.length
      ? `${camp.attacker_arms.field.div}:${camp.attacker_arms.field.t.join(',')}|${camp.attacker_arms.ordinary?.kind ?? ''}:${camp.attacker_arms.ordinary?.t ?? ''}|${camp.attacker_arms.charge?.kind ?? ''}:${camp.attacker_arms.charge?.t ?? ''}:${camp.attacker_arms.charge?.n ?? ''}`
      : '';
    const siegeKey = camp?.active
      ? `${settlementId}|${camp.war_id}|${camp.stage}|${Math.round(camp.works_prog)}|${camp.battle_ongoing ? 1 : 0}|${Math.round((camp.resting_share ?? 0) * 100)}|${camp.camp_center?.[0]?.toFixed(0) ?? ''},${camp.camp_center?.[1]?.toFixed(0) ?? ''}|${camp.tents?.length ?? 0}|${(camp.engines ?? []).map((e) => e.kind).join(',')}|${camp.watchfires?.length ?? 0}|${camp.pickets?.length ?? 0}|${camp.banners?.length ?? 0}|${camp.cavalry_posts?.length ?? 0}|${camp.banner_color ?? ''}|${atkArmsKey}`
      : '';
    if (siegeKey !== (this.siegeCampHandle?.key ?? '')) {
      this.siegeCampHandle?.dispose();
      this.siegeCampHandle = null;
      if (camp?.active) {
        try {
          const h = buildSiegeCamp(scene, camp, groundAt);
          this.siegeCampHandle = { key: siegeKey, dispose: () => h.dispose() };
        } catch (err) {
          console.error('[settlement] siege camp overlay failed:', err);
        }
      }
    }
    const wAct = (w?: BaileyWorkAnchor) => !!(w && (w.built || w.stage >= 1));
    const wSig = (w?: BaileyWorkAnchor) => (wAct(w) ? `${w!.built ? 1 : 0}:${w!.stage}:${w!.x.toFixed(1)},${w!.z.toFixed(1)},${w!.yaw.toFixed(2)}` : '-');
    const hasWork = !!(works && (wAct(works.barracks) || wAct(works.armoury) || wAct(works.stables)));
    const baileyKey = hasWork ? `${settlementId}|${wSig(works!.barracks)}|${wSig(works!.armoury)}|${wSig(works!.stables)}` : '';
    if (baileyKey !== (this.baileyWorksHandle?.key ?? '')) {
      this.baileyWorksHandle?.dispose();
      this.baileyWorksHandle = null;
      if (hasWork && works) {
        try {
          const h = buildBaileyWorks(scene, works, groundAt);
          this.baileyWorksHandle = { key: baileyKey, dispose: () => h.dispose() };
        } catch (err) {
          console.error('[settlement] bailey works overlay failed:', err);
        }
      }
    }
  }

  async create(ctx: TierContext, params: TierParams): Promise<Scene> {
    this.dispose();
    const scene = new Scene(ctx.engine);
    scene.clearColor = CLEAR.sky;
    applyHouseGrade(scene);
    // One warm KEY and one cool FILL, from the shared atmosphere. The light
    // called 'sun' here used to be a HemisphericLight — the one Babylon light
    // type with no direction of incidence at all, which is why a hillside
    // shaded across a range of 0.92..1.00 and every roof read as a flat
    // silhouette. The heightfield has been computing real normals the whole
    // time with nothing in the scene to shade against.
    installAtmosphere(scene, { tier: 'settlement' });
    // The county's weather, from the server via the client store — see
    // weather.ts. Retuned below once the settlement payload names its county,
    // so the town shows the same sky as the county map it stands in.
    const weather = installWeather(scene, { county: null });
    // Lying snow on the ground, the roofs and the trees: the county's own
    // depth from the store (the user's 2026-10-17 rule: every tier lays it
    // alike), learned from the payload below.
    const setSnowCounty = driveSceneSnow(scene);

    // Hydrate / paint ground, kit and window textures off-thread while the town is fetched
    // so build() finds every procedural texture cached instead of stalling the main thread.
    const tilesWarm = (OLD_GROUND ? prewarmKeepTextures(false) : prewarmSettlementTextures())
      .catch((err) => console.warn('[settlement] textures not prewarmed:', err));
    try {
      let id = params.id;
      if (!id) {
        const world = await worldStore.overworld(ctx.api);
        id = world.locations.find((l) => l.type === 'Settlement')?.id;
      }
      if (!id) throw new Error('no settlement found in world data');
      // THE TOWN HE STANDS IN IS BUILT (Living Towns, 2026-11-10). A town
      // outside the county the world was born in has no buildings until it
      // is raised (BackendAPI.raiseAhead). The journey bar raises the place a
      // ride is bound for; this is the other door, for a lord who came by a
      // hop too short to be a journey, or a save made before the town was
      // built. Only when he is HERE: looking at a town from the map, or
      // charting a road to it, must never build it (ten seconds for a town,
      // a minute and a half for a city). Built already, or a castle's
      // grounds: the server answers at once.
      // In short steps (the server does ~3 s a request and is asked again
      // until done), and once a session for each place: a castle's grounds
      // and a town already seen cost nothing on the way back in.
      if (!planSession.active && !raisedHere.has(id)) {
        try {
          const { fetchPresence } = await import('../core/presence');
          const pres0 = await fetchPresence(ctx.api, id);
          if (pres0?.present) {
            // The line goes on the VEIL: the events feed is hidden behind it for the whole
            // build (bench 2026-11-10: 23 s of "Approaching the gates…" and nothing else).
            let estate = false; // (a lone castle's lands, planned in the background: E5a review B4)
            const slow = window.setTimeout(() => ctx.ui.setVeilStatus(estate
              ? 'The castle and its lands open out before you…'
              : 'The town opens out before you, street by street…'), 2500);
            // No tick while the place is built (BackendAPI.raiseAhead): holds Wait and "a minute".
            holdTownRaising(true);
            try {
              for (let i = 0; i < 600; i++) {
                const r = await ctx.api.raiseAhead(id);
                estate = estate || !!r.estate;
                if (!r.ok || r.done) {
                  raisedHere.add(id);
                  break;
                }
                if (r.busy) await new Promise<void>((res) => window.setTimeout(res, 500));
              }
            } finally {
              window.clearTimeout(slow);
              holdTownRaising(false);
            }
          }
        } catch (err) {
          console.warn('[settlement] the town was not made ready:', err);
        }
      }
      // (PLAN_ESTATES E5d) a look at a lone castle whose lands are still planned (its map Enter answered `building`):
      // the veil says so while the server waits for them, as it does for a lord who is here
      const { estateLooks } = await import('./interiorWayOut');
      const lookSlow = estateLooks.has(id)
        ? window.setTimeout(() => ctx.ui.setVeilStatus('The castle and its lands open out before you…'), 2500)
        : 0;
      const payload = await ctx.api.settlement(id).finally(() => {
        window.clearTimeout(lookSlow);
        estateLooks.delete(id);
      });
      // (PLAN_CT2 T6b) a town's castle is the town's: folded into its layout before anything is built or walked
      withTownCastle(payload);
      weather.retune(payload.weather?.county ?? null);
      setSnowCounty(payload.weather?.county ?? null);
      const hf = await this.localHeightfield(ctx, payload);
      const surround = await this.loadSurround(ctx, payload);
      // build() is synchronous JS on the main thread: the ground field, the
      // dressing and every building. Logged so a look change can be held to
      // "the settlement must not take noticeably longer to open".
      await tilesWarm;
      const tBuild = performance.now();
      const hooks = this.build(ctx, scene, payload, hf, surround);
      console.info(`[settlement] build ${Math.round(performance.now() - tBuild)} ms`);

      // Bug #15: optional construction-plot focus on settlement arrival/visit.
      const winFocus = window as unknown as {
        __sovereignFocusPlotSlot?: number | { placeId?: string; slot?: number };
        __sovereignPendingPlotFocus?: number | { placeId?: string; slot?: number };
      };
      const rawFocus = winFocus.__sovereignFocusPlotSlot ?? winFocus.__sovereignPendingPlotFocus;
      const winSlot = typeof rawFocus === 'number'
        ? rawFocus
        : (rawFocus && (!rawFocus.placeId || rawFocus.placeId === id) ? rawFocus.slot : undefined);
      const requestedPlot = (params as { focusPlotSlot?: number }).focusPlotSlot ?? winSlot;
      if (!planSession.active) {
        delete winFocus.__sovereignFocusPlotSlot;
        delete winFocus.__sovereignPendingPlotFocus;
      }
      const focusPlot = typeof requestedPlot === 'number' && Number.isInteger(requestedPlot)
        ? payload.layout.buildings[requestedPlot]
        : undefined;

      // Looking is not visiting: if the character isn't here, offer the road;
      // if they ARE here, put their wisp in the streets (presence mode).
      // Journey PLANNING forces the spyglass path either way — a targeting
      // chart shows walls and doors, never people, and offers no side-trips.
      if (planSession.active) {
        ctx.ui.setBanner(
          payload.settlement.name,
          'Charting a journey — right-click a door or the town itself to aim the road.',
        );
      } else {
        try {
          // ONE presence source (server ancestry walk) — the old hud-chain
          // guess misfired for castle grounds, whose scene is keyed by the
          // fort id. The hud still rides along for pose/labels.
          const { fetchPresence } = await import('../core/presence');
          const [pres, hud] = await Promise.all([
            fetchPresence(ctx.api, id),
            ctx.api.playerHud(),
          ]);
          const here = pres ? pres.present : hud.location.chain.some((l) => l.id === id);
          if (!here) {
            ctx.ui.hud.setTravelTarget({ id, name: payload.settlement.name });
            ctx.ui.setBanner(
              payload.settlement.name,
              'Seen from afar — you are not here. Travel here to walk its streets.',
            );
            ctx.ui.pushEvent(`(You are not in ${payload.settlement.name} — use "Travel here" to make the journey.)`);
            // A talk carried out through a door needs him HERE (core/parley, R4): closed properly.
            if (suspendedParley()) closeActiveParley();
          } else {
            this.addPresence(ctx, scene, payload, hf, hooks, hud, params.focusPlayer === true && !focusPlot);
            emitTutorialAction('enter_settlement', { settlementId: id });
            // The castle grounds count as the castle (2026-09-23): the idle
            // engine's real-time drip runs here too, so the keep behind him
            // lives on — and his muster gathers — while he stands in the
            // bailey.
            // A TOWN OR VILLAGE DRIPS TOO (Living Towns, 2026-11-10). It was
            // left out because the server did nothing with a town's pulse
            // ("towns keep their clock-driven street life"). It does now: the
            // feet lanes step while he stands still, and his company and the
            // written souls beside him take their turns (main.idle_pulse ->
            // idle_engine.pump_town). Without this drip none of that ever ran
            // in a street, only inside a town building (the interior's loop).
            // The server sets the pace (next_pulse_ms) and the pulse buys no
            // time, exactly as on castle grounds.
            // The ONE pulse driver (core/idlePulse, on-foot P1.3): the keep's gates and
            // cadence, the page chip, fight sync and late joins into his talk alike.
            const pulse = startIdlePulse(ctx, {
              paused: () => hooks.presence?.paused?.() ?? false,
              bodySnapshot: () => hooks.presence?.bodySnapshot?.(),
              onDrift: (cids) => hooks.presence?.onDrift?.(cids),
              onHeard: (h) => hooks.presence?.hear(h),
              onRefresh: () => window.dispatchEvent(new Event('sovereign:refresh-life')),
            });
            const onPulseTime = (): void => pulse.perk();
            window.addEventListener('sovereign:time', onPulseTime);
            // Arriving outside is a threshold like any other: ask the world at once.
            pulse.wake();
            scene.onDisposeObservable.add(() => {
              pulse.stop();
              window.removeEventListener('sovereign:time', onPulseTime);
            });
          }
        } catch (err) {
          // A half-built presence is the WORST failure mode: the wisp shows
          // but the ground never becomes clickable. Say so, loudly.
          console.error('[settlement] presence setup failed:', err);
          if (suspendedParley()) closeActiveParley();   // no bodies will take a carried talk
        }
      }
      if (focusPlot && !scene.isDisposed) {
        const rig = (scene.metadata as { rig?: CameraRig } | null)?.rig;
        if (rig) {
          rig.moveTo(
            new Vector3(focusPlot.x, hf.sample(focusPlot.x, focusPlot.z) + HUMAN_CLOSE.focusY, focusPlot.z),
            38,
          );
        }
      }
    } catch (err) {
      console.error('[settlement] failed to load:', err);
      if (suspendedParley()) closeActiveParley();   // no bodies will take a carried talk
      ctx.ui.setBanner('The Settlement', 'Backend offline or settlement unavailable');
      Object.assign((scene.metadata ??= {}), {
        rig: new CameraRig(scene, {
          target: Vector3.Zero(),
          radius: 90,
          minRadius: 15,
          maxRadius: 180,
        }),
      });
    }
    return scene;
  }

  /**
   * Presence mode — the character is HERE, so the streets are walkable:
   * your wisp stands in the open, clicking the ground strolls (free),
   * and the settlement's street life drifts about on its errands.
   */
  private addPresence(
    ctx: TierContext,
    scene: Scene,
    payload: SettlementPayload,
    hf: Heightfield,
    hooks: StreetHooks,
    hud?: import('../net/BackendAPI').PlayerHud,
    focusPlayer = false,
  ): void {
    const kit = new WispKit(scene);
    // THE 3D PEOPLE (people-look P4): the met wear their baked bodies here too.
    // Street anchors FLOAT at ground + 1.1 (the lord + 1.2): each person is told
    // its own offset (setGroundOffset), never a kit-wide float, which would
    // ground the ghosts as well.
    kit.enablePeople(ctx.api.base);
    const size = payload.layout.size;
    // (T5a: over a town's river, on its bridge's deck)
    const deckAt = hooks.water?.deckAt;
    const groundAt = deckAt
      ? (x: number, z: number) => { const d = deckAt(x, z); const h = hf.sample(x, z); return d === null ? h : Math.max(h, d); }
      : (x: number, z: number) => hf.sample(x, z);
    const rig = (scene.metadata as { rig?: CameraRig } | null)?.rig;

    const playerIvory = Color3.FromHexString('#F6F0DE');
    const sneakAsh = Color3.FromHexString('#8FA3C8');
    const skulkViolet = Color3.FromHexString('#9B7FD4');
    const player = kit.make('player', playerIvory, 1.1, {
      form: 'figure',
      params: PLAYER_FIGURE_DEFAULTS,
    });
    // HIS OWN BODY (bug 20261120-151521 "why am I a wisp outside"): the hud
    // carries his baked body, as /api/room does indoors. Anchored at ground +
    // 1.2 (below), so that is his offset; a change of clothes re-reads the hud.
    player.setGroundOffset(1.2);
    player.setFigureGround(1.2);
    // HIMSELF, CLICKED (on-foot P2.3, S3.7): the keep's own tag, so a right- or a middle-click on
    // his body opens the self wheel out of doors too (core/tierActions).
    player.setPickMetadata({ selfWisp: true });
    const wearBody =(h?: import('../net/BackendAPI').PlayerHud): void => {
      if (!h?.player) return;
      player.setBody(h.player.id, bodyRefOf(h.player), {
        is_noble: h.player.is_noble,
        sex: String(h.player.gender || '').toLowerCase().startsWith('f') ? 'f' : 'm',
      });
    };
    wearBody(hud);
    // His re-baked body is ready (WardrobePanel's dressing watch): stand in the new clothes.
    const onBodyReady = (): void => {
      if (scene.isDisposed) return;
      void ctx.api.playerHud().then(wearBody).catch(() => { /* keep the body he wears */ });
    };
    window.addEventListener('sovereign:body-ready', onBodyReady);
    scene.onDisposeObservable.add(() => window.removeEventListener('sovereign:body-ready', onBodyReady));
    // THE GROUND THIS SCENE DRAWS (w1 review U5): the town, the castle it draws (its fort is a
    // place of its own) and an estate's hamlet - one scene, in its metres, whichever he stands on.
    const groundIds = new Set([payload.settlement.id, payload.layout.town_castle?.fort_id,
      hamletOf(payload.layout)?.place_id].filter((id): id is string => !!id));
    /** Which of them the server has him on (a walk there tells it: stepOnto, below). */
    let standingOn = hud?.location.chain.find((l) => groundIds.has(l.id))?.id ?? payload.settlement.id;
    // Stand where you last stood (e.g. the door you just walked out of).
    // (on-foot P3.7, R-W3 #0) a REF-ONLY pose (player_travel re-points him onto this ground with no x/z) is
    // no spot to stand on: he arrives as a fresh walk-in would, never at NaN.
    const pose = hud?.pose && groundIds.has(hud.pose.ref)
      && typeof hud.pose.x === 'number' && Number.isFinite(hud.pose.x)
      && typeof hud.pose.z === 'number' && Number.isFinite(hud.pose.z) ? hud.pose : null;
    // (a moated castle's landing is served clear of the water: castle_moat)
    // (a town or village: where a party riding in stands — the stables' yard
    // or the road's mouth, db/town_arrival; bug inbox 11-12 "we spawned in
    // the middle of nowhere")
    const arrival = payload.arrival ?? null;
    // (PLAN_ESTATES E6, user decision 5) an estate's: at its gate (in war, its edge on the road: the served arrival);
    // with none served, the gate's mouth, never the empty middle of a 600-800 m map
    // (E6 review: on an estate the served arrival first - in war its edge on the road - never a moat's landing over it)
    const served = arrival ? [arrival.x, arrival.z] as [number, number] : null;
    const landing = isEstate(payload.layout)
      ? served ?? payload.layout.town_castle?.gate ?? payload.layout.moat?.landing ?? null
      : payload.layout.moat?.landing ?? served;
    const px = pose ? pose.x : landing ? landing[0] : size / 2;
    const pz = pose ? pose.z : landing ? landing[1] : size * 0.22;
    player.setAnchor(new Vector3(px, groundAt(px, pz) + 1.2, pz));

    // HIS HORSE & PARTY MOUNTS (OI-486, OI-692): tethered to a hitching rail where the party
    // dismounted when `arrival.mounted`, hidden/disposed whenever `!arrival.mounted`.
    const canStandHorse = !payload.layout.moat || isEstate(payload.layout);
    let currentArrival: SettlementPayload['arrival'] = arrival;
    let currentMount: HorseLook | null = arrival?.mount ?? null;
    let lordArms: ArmsSpec | null = null;
    let lordHorseHandle: LordsHorse | null = null;
    let lordHorseHoverAnchor: TransformNode | null = null;
    let closeHorseRename: (() => void) | null = null;
    const mountDisplayName = (m?: HorseLook | null, fallback?: string | null): string =>
      (m?.given_name?.trim() || m?.name?.trim() || fallback?.trim() || 'Your horse');
    const disposeLordsHorse = (): void => {
      closeHorseRename?.();
      lordHorseHoverAnchor?.dispose();
      lordHorseHoverAnchor = null;
      if (!lordHorseHandle) return;
      const h = lordHorseHandle;
      lordHorseHandle = null;
      if (!h.mesh.isDisposed()) h.mesh.dispose();
      if (h.railMesh && !h.railMesh.isDisposed()) h.railMesh.dispose();
    };
    const syncLordsHorse = (arr: SettlementPayload['arrival'] | undefined): void => {
      disposeLordsHorse();
      currentArrival = arr ?? null;
      currentMount = arr?.mount ?? null;
      if (!arr?.mounted || !canStandHorse || scene.isDisposed) return;
      try {
        const h = standLordsHorse(
          scene, { ...arr, mount: arr.mount ?? null, party_mounts: arr.party_mounts ?? [] },
          groundAt, hud?.player?.id, lordArms,
        );
        if (h) {
          lordHorseHandle = h;
          lordHorseHoverAnchor = new TransformNode('lordHorse:hoverAnchor', scene);
          lordHorseHoverAnchor.position.set(h.at[0], groundAt(h.at[0], h.at[1]) + 1.65, h.at[1]);
        }
      } catch (err) {
        console.error('[settlement] his horse could not be stood:', err);
      }
    };
    syncLordsHorse(arrival);
    hooks.syncArrival = syncLordsHorse;
    if (hud?.player?.id) {
      void armsOf(ctx.api.base, hud.player.id).then((entry) => {
        if (scene.isDisposed || !entry?.arms) return;
        lordArms = entry.arms;
        if (currentArrival?.mounted) syncLordsHorse(currentArrival);
      }).catch(() => undefined);
    }
    const onStablesChanged = (): void => {
      if (scene.isDisposed) return;
      void ctx.api.settlement(payload.settlement.id)
        .then((fresh) => { if (!scene.isDisposed) syncLordsHorse(fresh.arrival); })
        .catch(() => undefined);
    };
    window.addEventListener('sovereign:stables-changed', onStablesChanged);
    scene.onDisposeObservable.add(() => {
      window.removeEventListener('sovereign:stables-changed', onStablesChanged);
      disposeLordsHorse();
    });

    // Stepping outside / find-me / arriving: the camera lands ON YOU, close.
    // The overhead survey stays one breadcrumb-click away.
    if (focusPlayer && rig) rig.moveTo(player.anchor.clone(), 26);

    // You can always find yourself: a gold pennant floats over your head,
    // growing with zoom-out so it reads from any height.
    const marker = MeshBuilder.CreateCylinder(
      'player:marker',
      { diameterTop: 2.0, diameterBottom: 0, height: 2.4, tessellation: 4 },
      scene,
    );
    marker.material = flatMat(scene, 'mat:playerMarker', Color3.FromHexString('#E8C95C'));
    marker.isPickable = false;
    scene.onBeforeRenderObservable.add(() => {
      const s = Math.min(6, Math.max(1, (rig?.camera.radius ?? 60) / 45));
      const bob = Math.sin(performance.now() / 420) * 0.3;
      marker.scaling.setAll(s);
      marker.rotation.y += 0.004;
      marker.position.set(player.anchor.x, player.anchor.y + 1.7 + 1.2 * s + bob, player.anchor.z);
    });

    // THE LIGHT IN HIS HAND (bug 20261202-220725 "my lantern is not visible
    // outside"): the keep's own carried light (render/handLights.ts) — the
    // flame at his hand over a pool on the street, drawn by the town's light
    // look so it reads from the street camera, and the real light walking with
    // him. NIGHT VISION (bugs/triaged/20261120-113843-vampires-should-get-night-vision):
    // a vampire lord walks the night streets as if he held a candle no-one
    // else can see — the same carried slot at his breast, no flame drawn. ONE
    // real light, made always and only ever turned up or down (enabling a
    // light recompiles every shader); the town has just sun + sky, well under
    // LIGHT_CAP. Turned mid-session: the needs read carries a thirst only for a
    // vampire, a room read says so.
    let vampire = hud?.player?.is_vampire === true;
    let unseenNow = false;
    let npcBodyLookup = (_cid: string): Wisp | null => null;
    const handLights = installHandLights(scene, {
      // A pool of one, hung on his hand alone: the street's lanterns keep
      // their pools of light and take no real light (settlementGlow).
      fireLights: (hand) => new FireLights(scene, hand, {
        count: 1,
        name: 'handLight',
        target: () => rig?.camera.target ?? null,
        gain: () => fireGainOf(scene),
        // The unseen candle is the night's alone: nothing by day, as before.
        carriedGain: () => (unseenNow ? nightRamp(scene) : fireGainOf(scene)),
      }),
      floorAt: (x, z) => groundAt(x, z),
      player: () => player,
      bodyOf: (cid) => npcBodyLookup(cid),
      vampire: () => vampire,
      openAir: () => true,
      onUnseen: (u) => {
        unseenNow = u;
      },
      look: handFlameLookOutdoors,
    });
    scene.onDisposeObservable.add(() => handLights.fireLights.dispose());
    handLights.follow(ctx.api);
    const onVampNeeds = (e: Event): void => {
      // A thirst is carried only for a vampire; null is a mortal's (a vampire
      // lord dead and his mortal heir succeeded mid-session).
      const th = (e as CustomEvent<{ thirst?: number | null }>).detail?.thirst;
      if (th !== undefined) vampire = typeof th === 'number';
    };
    const onVampPresence = (e: Event): void => {
      const v = (e as CustomEvent<{ player?: { is_vampire?: boolean } }>).detail?.player?.is_vampire;
      if (typeof v === 'boolean') vampire = v;
    };
    window.addEventListener('sovereign:needs', onVampNeeds);
    window.addEventListener('sovereign:presence', onVampPresence);
    scene.onDisposeObservable.add(() => {
      window.removeEventListener('sovereign:needs', onVampNeeds);
      window.removeEventListener('sovereign:presence', onVampPresence);
    });

    // ?ghostgrid=1 — a dev lineup of figure-parameter extremes beside the
    // player, gold/blue alternating (the reference palette), for judging
    // silhouettes and arm sway in screenshots. Purely local render objects.
    if (new URLSearchParams(location.search).get('ghostgrid') === '1') {
      const grid: { label: string; p: FigureParams }[] = [
        { label: 'broad smith', p: { age: 'adult', height: 0.7, shoulder: 1, waist: 0.8, hip: 0.3, bust: 0, girth: 0.9, buff: 1, foldSeed: 0 } },
        { label: 'slight maid', p: { age: 'adult', height: 0.35, shoulder: 0.15, waist: 0.15, hip: 0.8, bust: 0.6, girth: 0.15, buff: 0.1, foldSeed: 1 } },
        { label: 'average man', p: { age: 'adult', height: 0.5, shoulder: 0.55, waist: 0.5, hip: 0.35, bust: 0, girth: 0.5, buff: 0.4, foldSeed: 2 } },
        { label: 'comely lady', p: { age: 'adult', height: 0.5, shoulder: 0.3, waist: 0.25, hip: 0.7, bust: 0.5, girth: 0.35, buff: 0.2, foldSeed: 3 } },
        { label: 'stout elder', p: { age: 'adult', height: 0.4, shoulder: 0.5, waist: 1, hip: 0.6, bust: 0, girth: 1, buff: 0.3, foldSeed: 0 } },
        { label: 'frail clerk', p: { age: 'adult', height: 0.55, shoulder: 0.1, waist: 0.3, hip: 0.3, bust: 0, girth: 0.1, buff: 0.05, foldSeed: 1 } },
        { label: 'teen page', p: { age: 'teen', height: 0.5, shoulder: 0.4, waist: 0.4, hip: 0.4, bust: 0, girth: 0.4, buff: 0.3, foldSeed: 2 } },
        { label: 'small child', p: { age: 'child', height: 0.5, shoulder: 0.4, waist: 0.5, hip: 0.4, bust: 0, girth: 0.5, buff: 0.2, foldSeed: 3 } },
      ];
      const gold = Color3.FromHexString('#E6B33E');
      const blue = Color3.FromHexString('#7FB4E8');
      // Each soul rehearses one gesture on a stagger, so any screenshot of
      // the line catches a few mid-pose (bow, pride, refusal, laughter…).
      const emotes = ['bow', 'proud', 'refuse', 'laugh', 'flinch', 'weep', 'speak', 'shy'];
      grid.forEach((g, i) => {
        const w = kit.make(`ghostgrid:${i}`, i % 2 ? blue : gold, 0.95, {
          form: 'figure',
          params: g.p,
        });
        w.setAnchor(
          new Vector3(
            player.anchor.x + (i - (grid.length - 1) / 2) * 2.4,
            player.anchor.y,
            player.anchor.z + 5,
          ),
        );
        window.setInterval(() => w.playEmote(emotes[i % emotes.length]), 2600 + i * 350);
      });
      console.info('[ghostgrid] lineup:', grid.map((g) => g.label).join(', '));

      // A ninth soul demonstrates the acquaintance moment: a flame for three
      // seconds, then the staged reform — the same call a hail makes.
      const reformer = kit.make('ghostgrid:reform', gold, 0.95);
      reformer.setAnchor(
        new Vector3(player.anchor.x, player.anchor.y, player.anchor.z + 8),
      );
      window.setTimeout(() => {
        console.info('[ghostgrid] reform begins');
        void reformer
          .setForm('figure', {
            params: figureParamsFrom({ id: 'ghostgrid-reform-demo' }),
            reform: true,
          })
          .then(() => console.info('[ghostgrid] reform complete'));
      }, 6000);
    }

    // Skulking: your flame goes ashen and the pennant dims — both are purely
    // local render objects (the server hides you from the WORLD; the pennant
    // exists so you never lose yourself). Applied on load + on toggle.
    const applyPlayerSneak = (on: boolean) => {
      player.setStyle(on ? sneakAsh : playerIvory, on ? 0.9 : 1.1);
      marker.visibility = on ? 0.45 : 1;
    };
    if (hud?.sneaking) applyPlayerSneak(true);
    const onSneak = (e: Event) =>
      applyPlayerSneak(!!(e as CustomEvent<{ sneaking: boolean }>).detail?.sneaking);
    window.addEventListener('sovereign:sneak', onSneak);
    scene.onDisposeObservable.add(() => window.removeEventListener('sovereign:sneak', onSneak));

    for (const m of scene.meshes) if (isGroundMesh(m)) m.isPickable = true;
    // (S2 review) the postern answers his click only here, where he stands (render/timberWorks posternHit)
    // (final review nit) ...and not while the planner charts the town: the click aims at the house behind it
    const posternBoxes = scene.meshes.filter((m) => m.name === 'postern:hit');
    if (posternBoxes.length) {
      scene.onBeforeRenderObservable.add(() => {
        for (const m of posternBoxes) m.isPickable = !planSession.active;
      });
    }

    // People walk the ROADS — beelines are for those told to cross the grass.
    // (bug 20261202-220814) on the streets as drawn: the welded network with its door spurs, not the raw layout's
    const router = new RoadRouter(hooks.roads ?? payload.layout.roads);
    // ...and cross a moat or a ditch only on its bridges (castleMoat.keepOffMoat).
    const walkMoat = moatShape(payload.layout);
    // ...and (T5a) a town's river and wider streams only on a bridge or at a ford, as a moat: each water in turn
    const moatRoute = (fx: number, fz: number, tx: number, tz: number, viaRoads = true, laneKey?: string) => {
      const via = (ax: number, az: number, bx: number, bz: number) => router.route(ax, az, bx, bz, 30, laneKey);
      // (C1: a castle's leats first - a walk round a leat's end is then kept off the moat and the stream it meets)
      let path = viaRoads ? router.route(fx, fz, tx, tz, 30, laneKey) : null;
      for (const sh of hooks.leats) path = keepOffMoat(sh, { x: fx, z: fz }, path, { x: tx, z: tz }, via);
      path = keepOffMoat(walkMoat, { x: fx, z: fz }, path, { x: tx, z: tz }, via);
      for (const sh of hooks.water?.shapes ?? []) path = keepOffMoat(sh, { x: fx, z: fz }, path, { x: tx, z: tz }, via);
      return hooks.estate ? hooks.estate.ponds({ x: fx, z: fz }, path, { x: tx, z: tz }) : path;
    };
    // ...and climb no revetment (W6's retaining walls; W6 saw feet sink ~3 m into the stone): a walk whose leg crosses
    // a run's drawn edge goes round by the nearest gap a road or a bridge opened in it, as the moat's by a bridge.
    const crosses = (ax: number, az: number, bx: number, bz: number) => (hooks.revets?.edges ?? []).some(([cx, cz, dx, dz]) => {
      const side = (px: number, pz: number, qx: number, qz: number, rx: number, rz: number) => (qx - px) * (rz - pz) - (qz - pz) * (rx - px);
      return side(ax, az, bx, bz, cx, cz) * side(ax, az, bx, bz, dx, dz) < 0 && side(cx, cz, dx, dz, ax, az) * side(cx, cz, dx, dz, bx, bz) < 0;
    });
    const walkOf = (pts: { x: number; z: number }[]) => {
      let len = 0;
      let bad = false;
      for (let i = 0; i + 1 < pts.length; i++) {
        len += Math.hypot(pts[i + 1].x - pts[i].x, pts[i + 1].z - pts[i].z);
        bad = bad || crosses(pts[i].x, pts[i].z, pts[i + 1].x, pts[i + 1].z);
      }
      return { len, bad };
    };
    // (S2 review B1) a siege's shut gates: a walk the wall bars (no open gap round) is no walk through it
    const shutIn = payload.layout.castle_shut === true || payload.layout.walls?.shut === true;
    const dryRoute0 = (fx: number, fz: number, tx: number, tz: number, viaRoads = true,
      barred?: { at?: { x: number; z: number } }, laneKey?: string) => {
      const [from, to] = [{ x: fx, z: fz }, { x: tx, z: tz }];
      // a walk kept off the revetments: by the nearest gap round, or (`bad`) none
      const gapRoute = (a: { x: number; z: number }, b: { x: number; z: number }, roads: boolean) => {
        const path = moatRoute(a.x, a.z, b.x, b.z, roads, laneKey);
        if (!walkOf([a, ...(path ?? []), b]).bad) return { pts: path, bad: false };
        let best: { len: number; pts: { x: number; z: number }[] } | null = null;
        for (const [gx, gz] of hooks.revets?.gaps ?? []) {
          const pts = [...(moatRoute(a.x, a.z, gx, gz) ?? []), { x: gx, z: gz }, ...(moatRoute(gx, gz, b.x, b.z) ?? [])];
          const w = walkOf([a, ...pts, b]);
          if (!w.bad && (!best || w.len < best.len)) best = { len: w.len, pts };
        }
        return best ? { pts: best.pts as { x: number; z: number }[] | null, bad: false } : { pts: path, bad: true };
      };
      // (estates-scene2 review) into or out of a deer park: by its stile, each leg kept off the revetments; (final
      // review #10) a siege's shut walls bar it as any walk (below), never bypassed by the stile's way
      const byStile = hooks.estate?.pale(from, to, (a, b) => gapRoute(a, b, viaRoads).pts);
      if (byStile && !(shutIn && barred && walkOf([from, ...byStile, to]).bad)) return byStile;
      const r = gapRoute(from, to, viaRoads);
      const path = r.pts;
      if (!r.bad || !barred || !shutIn) return path;
      // His walk stops on his own side, 0.8 m short of the first edge it would cross (strollTo says why).
      const pts = [from, ...(path ?? []), to];
      for (let i = 0; i + 1 < pts.length; i++) {
        const [a, b] = [pts[i], pts[i + 1]];
        const L = Math.hypot(b.x - a.x, b.z - a.z);
        if (L < 1e-6 || !crosses(a.x, a.z, b.x, b.z)) continue;
        let lo = 0;
        let hi = 1;
        for (let k = 0; k < 24; k++) {
          const m = (lo + hi) / 2;
          if (crosses(a.x, a.z, a.x + (b.x - a.x) * m, a.z + (b.z - a.z) * m)) hi = m;
          else lo = m;
        }
        const t = Math.max(0, lo - 0.8 / L);
        barred.at = { x: a.x + (b.x - a.x) * t, z: a.z + (b.z - a.z) * t };
        return pts.slice(1, i + 1);
      }
      return path;
    };

    // ...and go ROUND a building, keep, tower or wall, never through it (bug 20261120-151620): any leg of the dry
    // walk that enters a footprint is re-found by a bounded grid walk (roadRouter.gridAround), the rest kept.
    // Roads, gate passages and bridge decks are clear (hooks.blockedAt); the 2.5 m round each end of the walk is
    // too (he stands at doors); hedges never block. A leg the grid cannot mend keeps its old line.
    const moatDeck = bridgeDeckAt(walkMoat, 0);
    // (on-foot P2.4) the green's stocks and whipping post are SOLID to anyone walking - a route goes round the
    // boards, no one is set down in them - but never the prisoner's own place behind them: `justiceSolid` holds
    // the boards alone (applyLife lays it with the props)
    let justiceSolid: [number, number][] = [];
    const propSolid = (x: number, z: number): boolean =>
      justiceSolid.some(([px, pz]) => Math.hypot(x - px, z - pz) < 0.32);
    const wetAt = (x: number, z: number): boolean => {
      if (walkMoat && moatSdf(walkMoat, x, z) > 0.4 && moatDeck(x, z) === null) return true;
      const deck = hooks.water?.deckAt;
      for (const sh of hooks.water?.shapes ?? []) if (moatSdf(sh, x, z) > 0.4 && (!deck || deck(x, z) === null)) return true;
      return false;
    };
    // The legs of a walk [from, ...waypoints, to] that enter a footprint, each re-found by the grid: the new
    // inner waypoints, or null when no leg needed (or took) mending.
    const mendLegs = (pts: { x: number; z: number }[], cells?: number, pops?: number): { x: number; z: number }[] | null => {
      const blocked = hooks.blockedAt;
      if (!blocked || pts.length < 2) return null;
      const [fx, fz, tx, tz] = [pts[0].x, pts[0].z, pts[pts.length - 1].x, pts[pts.length - 1].z];
      const near = (x: number, z: number) => Math.hypot(x - fx, z - fz) < 2.5 || Math.hypot(x - tx, z - tz) < 2.5;
      // (w2+3 review Carbon C14) the boards are solid even within the 2.5 m of either end (that margin is
      // for a door he stands at): a walk up to a prisoner, or between two, goes round them, never through
      const solid = (x: number, z: number) => propSolid(x, z) || (!near(x, z) && (blocked(x, z) || wetAt(x, z)));
      const legBlocked = (a: { x: number; z: number }, b: { x: number; z: number }) => {
        const n = Math.max(1, Math.ceil(Math.hypot(b.x - a.x, b.z - a.z) / 0.5));
        for (let k = 1; k < n; k++) if (solid(a.x + ((b.x - a.x) * k) / n, a.z + ((b.z - a.z) * k) / n)) return true;
        return false;
      };
      const out: { x: number; z: number }[] = [];
      let mended = false;
      for (let i = 0; i + 1 < pts.length; i++) {
        if (i > 0) out.push(pts[i]);
        if (!legBlocked(pts[i], pts[i + 1])) continue;
        const g = gridAround(pts[i], pts[i + 1], solid, cells, pops);
        if (g) {
          out.push(...g);
          mended = true;
        }
      }
      return mended ? out : null;
    };
    // `round`: HIS walks are mended at once, with a roomier grid (a long walk across a town with no road
    // near). NPC walks set off on the old line and are mended a moment later by roundLater, a few a frame.
    const dryRoute = (fx: number, fz: number, tx: number, tz: number, viaRoads = true,
      barred?: { at?: { x: number; z: number } }, round = false, laneKey?: string) => {
      const path = dryRoute0(fx, fz, tx, tz, viaRoads, barred, laneKey);
      if (!round || barred?.at) return path;
      return mendLegs([{ x: fx, z: fz }, ...(path ?? []), { x: tx, z: tz }], 90000, 60000) ?? path;
    };
    // NPC detours, spread over frames: a roster setting off at once would cost a grid search each in one
    // frame (~5-13 ms apiece). Each frame mends queued walks until ROUND_BUDGET_MS is spent; the walk
    // keeps its destination and its promise (wisp.reroute), so nothing awaiting it notices.
    const ROUND_BUDGET_MS = 4;
    const roundQueue: Wisp[] = [];
    const roundLater = (w: Wisp): void => {
      if (hooks.blockedAt && !roundQueue.includes(w)) roundQueue.push(w);
    };
    scene.onBeforeRenderObservable.add(() => {
      const t0 = performance.now();
      while (roundQueue.length && performance.now() - t0 < ROUND_BUDGET_MS) {
        const w = roundQueue.shift()!;
        const route = w.route;
        if (!route?.length) continue;   // arrived, or the walk was taken over
        const last = route[route.length - 1];
        const endLift = Math.max(0, last.y - (groundAt(last.x, last.z) + 1.1));
        const mended = mendLegs([{ x: w.anchor.x, z: w.anchor.z }, ...route.map((v) => ({ x: v.x, z: v.z }))]);
        if (mended && w.route === route) {
          w.reroute(mended.map((q, i) => new Vector3(
            q.x, groundAt(q.x, q.z) + 1.1 + (i === mended.length - 1 ? endLift : 0), q.z,
          )));
        }
      }
    });
    /** (w2+3 review Neon C7 / Carbon C02 / Neon C19) THE BODY ENGINE'S WALKS ON THE STREET'S GROUND.
     *  The shared engine (sim/bodyEngine, pairEngine, core/fightStaging) walks a body with a BARE
     *  `walkTo(target)` (no options at all): indoors the kit's nav routes it, but the street sets no
     *  nav (its own walks bring their waypoints), so such a walk went in a straight line through a
     *  house, a wall or a hill, its feet at the height it set off at. Here a bare walk is laid on
     *  the street's ground as the street's own walks are: the dry route (his mended at once, as
     *  strollTo's; hers by roundLater), the target and every waypoint at the ground's height plus
     *  the body's float. Every walk that brings its own options passes untouched. An engine
     *  amble (it always brings the nav's waypoints) is mended by roundLater as a soul's walk is. */
    const groundBareWalks = (w: Wisp, float: number, isLord: boolean): void => {
      const walkTo = w.walkTo;
      w.walkTo = (t, o) => {
        if (o) return walkTo(t, o);
        const path = dryRoute(w.anchor.x, w.anchor.z, t.x, t.z, false, undefined, isLord) ?? [];
        const walk = walkTo(new Vector3(t.x, groundAt(t.x, t.z) + float, t.z),
          { waypoints: path.map((q) => new Vector3(q.x, groundAt(q.x, q.z) + float, q.z)) });
        if (!isLord) roundLater(w);
        return walk;
      };
      if (isLord) return;
      const amble = w.amble;
      w.amble = (t, o) => {
        const walk = amble(t, o);
        roundLater(w);
        return walk;
      };
    };
    groundBareWalks(player, 1.2, true);
    /** A point on clear ground: a target inside a footprint (a roof clicked) is drawn back toward `from` to its wall. */
    const outOfBuilding = (pt: { x: number; z: number }, from: { x: number; z: number }): void => {
      const blocked = hooks.blockedAt;
      if (!blocked || !blocked(pt.x, pt.z)) return;
      const d = Math.hypot(from.x - pt.x, from.z - pt.z) || 1;
      const [ux, uz] = [(from.x - pt.x) / d, (from.z - pt.z) / d];
      for (let k = 0; k < d && blocked(pt.x, pt.z); k += 0.25) [pt.x, pt.z] = [pt.x + ux * 0.25, pt.z + uz * 0.25];
      [pt.x, pt.z] = [pt.x + ux * 0.4, pt.z + uz * 0.4];
    };

    const gui = AdvancedDynamicTexture.CreateFullscreenUI('lifeLabels', true, scene);
    // Hover a street wisp, stall, cross or well to read its label.
    const hoverLabel = new HoverLabel(scene, gui);

    // Street life, keyed by character. The server decides where everyone is
    // as a pure function of the game clock; the client only WALKS wisps to
    // their new places whenever time advances. No real-time wandering.
    type LifeEntry = { wisp: Wisp; label: TextBlock | null; pos: Vector3 };
    const lifeByCid = new Map<string, LifeEntry>();
    npcBodyLookup = (cid) => lifeByCid.get(cid)?.wisp ?? null;
    /** (w2+3 review Carbon C13) Pawns walking off the street (to a door, down the road), until gone. */
    const departingByCid = new Map<string, LifeEntry>();
    // THE STREET'S BODIES ON THE KEEP'S ENGINE (on-foot P2.2a.2): its own ledger of places (the
    // benches) and its hand on the engine, filled where the engine is built beside the companion
    // steer (below). Until then a life read is asked under no stamp and reconciles nothing.
    const streetSpots = new SpotManager();
    const bodyHand = {
      seq: (): number | undefined => undefined,
      reconcile: (_p: LifePerson, _seq: number | undefined): void => undefined,
      rise: (_cid: string): void => undefined,
      /** (w2+3 review Neon C6 / Carbon C03) the walk meter's body facts, as the keep's posts carry
       *  them: a placement walk in flight (`keep_place`), his own walk (`own_walk`) - the engine's,
       *  once it stands (the meter's first pin posts before it does). */
      placeWalk: (): boolean => false,
      ownWalk: (): boolean => false,
      /** A hold his walk ended (/api/pose's pose_broken): both bodies out of the rig at once. */
      walkedOff: (_pb: NonNullable<ChatTurnPayload['pose_broken']>): void => undefined,
    };
    /** (w2+3 review Neon C25 / Carbon C03) The street's body engine once it stands (below): the
     *  companion steer and the entry events, built before it, reach it through this. */
    let streetEngine: BodyEngine | null = null;
    /** The street's benches are on its ledger (the /furniture load, below, is done or none was asked). */
    let benchesReady = false;
    /** The pose stamp the life read in hand was asked under (reconcileBook's `seq`). */
    let lifeAskedAt: number | undefined;
    // Mid-approach / mid-parley: frozen. Held per approach (core/approachHolds): a hail and a
    // street Join each release only their own holds, never a soul the other now holds.
    const approachHolds = new ApproachHolds();
    // FROZEN ONLY FOR THE WALK-UP (on-foot P1.4b, swarm S2.5): once the talk is open its LIVE
    // membership is who stands still - one brought into the talk stays with it, one who
    // leaves it (led away, walked off, out of earshot) goes back to the street at once - and
    // a member walking with him (his arm, his hand, at his heel) is the companion steer's.
    const engagedIds = {
      has: (cid: string): boolean => (ctx.ui.dialogue.inLiveParley
        ? approachHolds.walkingUp(cid) || ctx.ui.dialogue.hasMember(cid)
        : approachHolds.has(cid)),
    };
    // The last life payload per soul — the right-click menu reads what the
    // street knows (following_you) at click time.
    const lastLife = new Map<string, LifePerson & { following_you?: boolean }>();
    /** lastLife's rows as one list, for the companion steer's every-frame read. */
    let lifeRows: LifePerson[] = [];
    // THROUGH THE DOOR, NOT OUT OF THE AIR (playtest 2026-09-23: a companion
    // coming to the muster popped into being on her spot). A soul NEW to the
    // grounds after the first paint, whom the server says left a building
    // for the lord's muster (`came_from`), steps out of that building's door
    // and walks to her place. The first paint is the grounds as he finds
    // them, so it is never staged; and a soul with no `came_from` appears
    // where she stands, as ever.
    let lifePainted = false;
    const keepDoor = ((): [number, number] | null => {
      // (PLAN_ESTATES E6) an estate's muster walks out of its keep's door too (withTownCastle: the keep its first fort lot)
      if (payload.layout.kind !== 'castle_grounds' && !isEstate(payload.layout)) return null;
      const idx = payload.layout.buildings.findIndex((b) => b.name === 'Keep');
      if (idx < 0) return null;
      const keep = payload.layout.buildings[idx];
      return payload.doors[keep.structure_id || `lot:${idx}`] ?? null;
    })();
    // (w2+3 review Carbon C13) an id the doors do not know is the keep's (a keep raised since the
    // layout was drawn, a muster's came_from) - never another building this layout names, which
    // has no door drawn: that one falls to the nearest door or the road, not across the moat
    const doorFor = (structureId: string | null | undefined): [number, number] | null =>
      structureId ? (payload.doors[structureId]
        ?? (payload.layout.buildings.some((b) => b.structure_id === structureId && b.name !== 'Keep') ? null : keepDoor))
        : null;

    // Speech bubbles: words hang over whoever says them, out in the street.
    ctx.ui.bubbles.bindScene(scene);
    const BUBBLE_RISE = new Vector3(0, 1.45, 0);
    const lifeAnchor = (cid: string) => (): Vector3 | null => {
      const entry = lifeByCid.get(cid);
      if (!entry || !entry.wisp.core.isEnabled()) return null;
      return entry.wisp.anchor.add(BUBBLE_RISE);
    };
    const playerAnchor = (): Vector3 | null => player.anchor.add(BUBBLE_RISE);

    // The lord's act, a contact, a verdict and a turn are staged by the BODY ENGINE (on-foot
    // P2.2a.2, sim/bodyEngine: streetStaging, below) - the keep's own staging: a floor act with
    // its manner and the ground's height, a caress answered as one (never 'struck'), a refusal
    // played on the body that refused. Only the lord's own beat is the street's.
    // The player's own beat ("*she smiles*", "[nod]") moves the player's own
    // body — the same table as everyone else's.
    const onPlayerBeat = (word: string): void => player.playEmote(word);

    // Style only — the RULE (create on met, re-text on change, link to the head)
    // lives in core/nameplates so the street and the keep cannot drift again.
    const makeLifeLabel = (id: string, name: string, mesh: TransformNode): TextBlock => {
      // Offset clears the ghost figure's hood.
      const label = makeWorldLabel(gui, `lifename:${id}`, name, {
        fontSize: 10, color: '#F6F0DE', alpha: 0.55, linkOffsetY: -36,
      });
      label.linkWithMesh(mesh);
      return label;
    };

    /** The plate a soul should be wearing right now, keep-style: a met soul is
     *  placarded, and a notable stranger wears their station until you learn
     *  the name. Outdoors this used to require the true name up front, which is
     *  why asking someone their name never raised a plate. */
    const streetCarriedByCid = new Map<string, RoomInfant>();
    const streetCarriedOf = (cid: string, row?: { carrying_infant?: RoomInfant | null; carrying_infant_id?: string | null; carrying_infant_name?: string | null }): RoomInfant | null => {
      const hit = streetCarriedByCid.get(cid);
      if (hit) return hit;
      const src = row ?? lastLife.get(cid);
      return src?.carrying_infant ?? (src?.carrying_infant_id ? infantStub(src.carrying_infant_id, src.carrying_infant_name, cid) : null);
    };
    const doStreetCarry = (req: InfantCarryRequest): void => {
      void runInfantCarry(ctx.ui, ctx.api, req, () => { if (!scene.isDisposed) refreshLife(); });
    };
    const streetInfantUI = new InfantUI(ctx.ui.root, ctx.api, {
      onInspect: (cid) => openInfantCard(ctx.ui, ctx.api, { id: cid, name: [...streetCarriedByCid.values()].find((x) => x.id === cid)?.name ?? 'Child' }, () => scene.isDisposed),
      onLayDown: (infantId) => doStreetCarry({ action: 'lay_down', infant_id: infantId }),
      onNamed: (_cid, fullName) => { ctx.ui.pushEvent(`(${fullName} has been named.)`); if (!scene.isDisposed) refreshLife(); },
      isBusy: () => ctx.ui.dialogue.isOpen,
    });
    scene.onDisposeObservable.add(() => streetInfantUI.dispose());

    const syncLifePlate = (
      holder: { label: TextBlock | null },
      p: { id: string; name: string | null; descriptor?: string; met: boolean; is_noble?: boolean; carrying_infant_name?: string | null },
      wisp: Wisp,
    ): void => {
      const base = p.name ?? p.descriptor ?? null;
      const carriedName = streetCarriedOf(p.id)?.name ?? p.carrying_infant_name ?? null;
      const text = base && carriedName ? `${base} · carrying ${carriedName}` : base;
      syncPlate(holder, wisp, (t, mesh) => makeLifeLabel(p.id, t, mesh), {
        labelled: p.met === true || p.is_noble === true,
        text,
      });
    };

    // ...and the presence serializer's fields (on-foot P1.1: in_earshot, abreast, pose_with,
    // serves_you...), absent on an older server.
    type LifePerson = PresenceRow & {
      id: string;
      /** Acquaintance (HAS_MET) — gates the figure form. */
      met: boolean;
      /** Abstract name knowledge (KNOWS_NAME) — the dossier-side gate. */
      named?: boolean;
      /** True name only when met AND named; a station descriptor ("A
       *  countess") for notable strangers; null for the anonymous. */
      name: string | null;
      is_noble?: boolean;
      descriptor?: string;
      /** Resolved station — dyes the figure's cloak (render/station.ts). */
      station?: string | null;
      x: number;
      z: number;
      activity: string;
      /** Present AND sneaking ⇒ a skulker you have spotted. */
      sneaking?: boolean;
      carrying_infant_id?: string | null;
      carrying_infant_name?: string | null;
      carrying_infant?: RoomInfant | null;
      /** Wisp hue — same mood palette as the interior tier. */
      mood?: string | null;
      /** They keep to your heels (walk-and-talk S7 street parity). */
      following_you?: boolean;
      /** This soul takes him for the lord (db/street_recognition: his clothes,
       *  his train, known by sight). False in plain clothes: no bow, no cap. */
      sees_lord?: boolean;
      /** They lead you somewhere (walk-and-talk S7 street parity). */
      leading_you?: boolean;
      /** Physique bundle (met souls only) — drives the ghost figure. */
      figure?: import('../net/BackendAPI').FigureBundle | null;
      /** The structure she left for the lord's muster (travel_api), or null. */
      came_from?: string | null;
      /** Sitting, kneeling, lying or standing (world_api.world_settlement_life / public_justice). */
      posture?: 'seat' | 'kneel' | 'rest' | 'stand' | null;
      /** ...on the bare ground itself, when she took it. */
      ground?: 'ground' | 'floor' | null;
      /** A kneel's hands (db/pose_book.KNEEL_MANNERS); null = plain. */
      manner?: 'pray' | 'homage' | null;
      /** A market seller's stall line for the day (Market counter keys, WP-M2). */
      stall?: string[] | null;
      /** "his" | "her": the stall menu's word for her. */
      pronoun?: 'his' | 'her';
      /** A merchant staying in the town (WP-M3): stood behind a stall before the share is drawn. */
      trader?: boolean;
      /** PUBLIC JUSTICE (Living Towns P6, db/public_justice.dress_street): the point the body
       *  is held turned to — the green, for a watcher; the square, for the condemned. */
      face?: [number, number] | null;
      /** Held on the green for the stocks, pillory, lash or gallows: she stands (or kneels) there, still. */
      held?: 'stocks' | 'pillory' | 'flog' | 'hang' | string | null;
      /** (on-foot P2.4) Her own place on the green: several held at once are fanned across it. */
      held_spot?: [number, number] | null;
      /** Whether the player may pardon this held/condemned subject (OI-1070). */
      pardonable?: boolean;
      /** Crime CaseNode id backing the pardon deed chip when `pardonable` is true. */
      pardon_case_id?: string;
      /** A written soul (not a placeholder): always drawn as a near figure (Towns M1). */
      written?: boolean;
      stall_id?: string | null;
      patrol?: boolean;
      crier?: boolean;
      facing_cid?: string | null;
      carries_light?: string | null;
    };

    // ON THE GROUND (street-bodies): a soul the server has sitting, kneeling
    // or lying where she is takes that posture here too; one who has risen
    // stands. Street figures FLOAT (this tier never calls setFigureFloat), so
    // the fold reads as the legacy float -- exactly as the lord's own street
    // act does (onPlayerAct) -- and the terrain height rides as the contact
    // all the same: the bed-seats law, never a seat without its surface.
    // (on-foot P2.2a.2) The posture is the BOOK's now, through the keep's own applier
    // (pairEngine.reconcileBook, in applyLife): a bench place claimed on the street's ledger, a
    // floor hold folded at the ground's height with its manner, a stand stepped off the wood.
    const FOLDED = new Set<string>(['seat', 'rest', 'kneel']);
    const isFolded = (p: LifePerson): boolean => !!p.posture && FOLDED.has(p.posture);
    const isStandingHeld = (h: string | null | undefined): boolean => h === 'pillory' || h === 'hang' || h === 'gallows';
    /** The book's word on a street row: its body truth (`pose`, /life's apply_truths). A row
     *  beyond his earshot and company is unresolved (`pose` null): its life plan's own fold
     *  (`posture` / `ground` / `manner`) stands in as a floor hold - never over a place the
     *  ledger seats her on (unresolved is never a guess that unseats her). A held row (the
     *  stocks, the lash) is the sentence's FREE pose, on the ground; pillory & gallows stand. */
    const bookOf = (p: LifePerson): RoomNpc['pose'] | null => {
      if (isStandingHeld(p.held)) {
        return {
          station_id: null, asset_id: null, slot: null, kind: 'stand', verb: 'stand',
          furniture_name: null, source: 'free', ground: null, manner: null,
        } as RoomNpc['pose'];
      }
      if (p.pose) return p.held && !p.pose.ground ? { ...p.pose, ground: 'ground' } : p.pose;
      // (one the server has moved on - her row far from her place - is let go of it)
      const placed = streetSpots.heldBy(p.id);
      if (placed && Math.hypot(placed.pos.x - p.x, placed.pos.z - p.z) < 2.5) return null;
      const k = p.posture && FOLDED.has(p.posture) ? p.posture : null;
      const verb = k === 'seat' ? 'sit' : k === 'rest' ? 'lie' : k === 'kneel' ? 'kneel' : 'stand';
      return {
        station_id: null, asset_id: null, slot: null, kind: k ?? 'stand', verb,
        furniture_name: null, source: 'free', ground: k ? (p.ground ?? 'ground') : null, manner: p.manner ?? null,
      } as RoomNpc['pose'];
    };

    // THE MARKET HAS ITS SELLERS (Living Towns WP-M). The server stands the
    // souls whose schedule has them "At the market" on the Market lot's open
    // ground; only the client knows where the stalls are (the dressing stood
    // them), so it is the client that puts a share of them BEHIND the stalls,
    // facing out and still, and turns any market-goer whose spot falls on a
    // stall to its counter. They are the same real souls the server sent —
    // hailable like anyone — never a decorative figure. A day that sends
    // fewer to the market attends fewer stalls. Castle grounds have none.
    const isTown = payload.layout.kind !== 'castle_grounds' && !isEstate(payload.layout);
    const stalls: StallSpot[] = isTown ? hooks.stalls : [];
    /** Of the market's souls, the share that keep a stall. */
    const SELLER_SHARE = 0.3;
    const SELLERS = new Set(['At the market']);
    const MARKET_GOERS = new Set(['At the market', 'Dinner at the market']);
    const idHash = (s: string): number => {
      let h = 2166136261;
      for (let i = 0; i < s.length; i++) {
        h ^= s.charCodeAt(i);
        h = Math.imul(h, 16777619);
      }
      return h >>> 0;
    };
    let serverStalls: MarketStall[] | null = null;
    let lifeMarketOpen: boolean | undefined;
    let lifeMarketHours: MarketHours | null = null;
    let lifeMarketCross: MarketCross | null = null;
    const stallByIndex = (i: number): MarketStall | null => serverStalls?.[i] ?? null;
    /** `stall`: a seller's stall, by its index in `stalls` (the market's stall card asks who keeps it). */
    type MarketSpot = { x: number; z: number; face: [number, number]; seller: boolean; stall?: number };
    const marketSpots = (people: LifePerson[]): Map<string, MarketSpot> => {
      const out = new Map<string, MarketSpot>();
      if (!stalls.length) return out;
      if (serverStalls?.length) {
        const byStallId = new Map<string, number>();
        serverStalls.forEach((st, i) => byStallId.set(st.id, i));
        const byCid = new Map(people.map((p) => [p.id, p]));
        serverStalls.forEach((st, i) => {
          if (!st.open || i >= stalls.length) return;
          const p = st.keeper_cid ? byCid.get(st.keeper_cid) : people.find((q) => q.stall_id === st.id);
          if (!p || p.held || isFolded(p) || p.following_you || p.leading_you || out.has(p.id)) return;
          const spot = stalls[i];
          const [x, z] = stallPoint(spot, 0, -0.05);
          out.set(p.id, { x, z, face: stallPoint(spot, 0, 4), seller: true, stall: i });
        });
        for (const p of people) {
          if (out.has(p.id) || !p.stall_id || p.held || isFolded(p) || p.following_you || p.leading_you) continue;
          const idx = byStallId.get(p.stall_id);
          if (idx == null || !serverStalls[idx]?.open || idx >= stalls.length) continue;
          const [x, z] = stallPoint(stalls[idx], 0, -0.05);
          out.set(p.id, { x, z, face: stallPoint(stalls[idx], 0, 4), seller: true, stall: idx });
        }
      } else {
        // Fallback when server omits `market_stalls`: stable client-hashed share.
        const goers = people
          .filter((p) => SELLERS.has(p.activity) && !p.held && !isFolded(p) && !p.following_you && !p.leading_you)
          .sort((a, b) => Number(!!b.trader) - Number(!!a.trader) || idHash(a.id) - idHash(b.id) || (a.id < b.id ? -1 : 1));
        const traders = goers.filter((p) => p.trader).length;
        const k = Math.min(stalls.length, Math.max(traders, Math.ceil(goers.length * SELLER_SHARE)));
        const kept = new Set<number>();
        for (let i = 0; i < k; i++) {
          const p = goers[i];
          let s = idHash(`${p.id}|stall`) % stalls.length;
          while (kept.has(s)) s = (s + 1) % stalls.length;
          kept.add(s);
          const st = stalls[s];
          const jx = ((idHash(`${p.id}|jx`) % 1000) / 1000 - 0.5) * 0.6;
          const [x, z] = stallPoint(st, jx, -0.05);
          out.set(p.id, { x, z, face: stallPoint(st, jx, 4), seller: true, stall: s });
        }
      }
      // The shoppers: a market-goer the server stood where a stall is goes
      // to its counter instead, clear of the market day's sacks (z ~1.45).
      for (const p of people) {
        if (out.has(p.id) || !MARKET_GOERS.has(p.activity) || p.held || isFolded(p) || p.following_you || p.leading_you) continue;
        for (const st of stalls) {
          const [lx, lz] = stallLocal(st, p.x, p.z);
          if (Math.abs(lx) < 1.7 && lz > -1.4 && lz < 2.1) {
            const jx = ((idHash(`${p.id}|cx`) % 1000) / 1000 - 0.5) * 1.8;
            const [x, z] = stallPoint(st, jx, 2.4);
            out.set(p.id, { x, z, face: [st.x, st.z], seller: false });
            break;
          }
        }
      }
      return out;
    };
    /** Souls held facing a stall or the square (cleared when they leave it). */
    const facingHeld = new Set<string>();
    const holdFacing = (cid: string, w: Wisp, spot: MarketSpot | undefined): void => {
      if (engagedIds.has(cid)) return;
      if (spot) {
        w.face(new Vector3(spot.face[0], w.anchor.y, spot.face[1]));
        facingHeld.add(cid);
      } else if (facingHeld.delete(cid)) {
        w.clearFace();
      }
    };
    // IN AND OUT OF DOORS (WP-M): a town's street turns over through the
    // day, so a soul new to it after the first paint steps out of the
    // nearest door, and one leaving it walks in at one, instead of appearing
    // and vanishing in the open street. A castle's grounds keep their rule
    // (the muster's `came_from` only).
    const townDoors: [number, number][] = isTown ? Object.values(payload.doors) : [];
    const nearDoor = (x: number, z: number): [number, number] | null => {
      let best: [number, number] | null = null;
      let bd = 45;
      for (const d of townDoors) {
        const dd = Math.hypot(d[0] - x, d[1] - z);
        if (dd < bd) {
          bd = dd;
          best = d;
        }
      }
      return best;
    };

    // CLEAR OF THE PROPS (WP-M): the server keeps everyone off the buildings'
    // footprints, but only the client stood the market cross, the wells and
    // the market day's carts and fold (settlementLife's occupancy) and the
    // stalls. A town soul the server put on one steps to the nearest clear
    // ground within a few metres (same step for the same soul, every refetch);
    // a seller stays behind her counter.
    const onStall = (x: number, z: number): boolean =>
      stalls.some((st) => {
        const [lx, lz] = stallLocal(st, x, z);
        return Math.abs(lx) < 1.6 && lz > -1.3 && lz < 1.9;
      });
    const clearAt = (x: number, z: number): boolean =>
      !(hooks.occupied?.(x, z, 0.5) ?? false)
      && (hooks.footAt ? hooks.footAt(x, z) > 0.6 : true)
      && !onStall(x, z)
      && !propSolid(x, z);   // (review Carbon C14) no watcher or passer set down in the stocks' boards
    const stepClear = (cid: string, x: number, z: number): [number, number] => {
      if (!isTown || clearAt(x, z)) return [x, z];
      const a0 = ((idHash(`${cid}|step`) % 628) / 100);
      for (let r = 1; r <= 4.01; r += 0.75) {
        for (let k = 0; k < 8; k++) {
          const a = a0 + (k * Math.PI) / 4;
          const nx = x + r * Math.cos(a);
          const nz = z + r * Math.sin(a);
          if (clearAt(nx, nz)) return [nx, nz];
        }
      }
      return [x, z];
    };

    // THE TWO-LAYER CROWD (Towns M1, 2026-11-12: "a town feels busy"). A
    // town's street now draws 60-150 souls and a city's 200-300 (the server's
    // street_crowd.budget: a share of the town's own people), and a full
    // street pawn costs several draws apiece. So the souls near the lord -
    // and EVERY soul he has met, every written soul, the sellers at their
    // stalls, his company, anyone held on the green, sitting or kneeling,
    // sneaking, in his talk, the head come out to welcome him, whoever he
    // follows - are full pawns (at most about NEAR_PAWNS of the unpinned),
    // and the rest are ONE thin-instanced draw (render/townFolk: the same
    // figure's silhouette, faint as every stranger is). The split is made
    // again on every /life paint, whenever the lord has walked RESPLIT_M
    // since the last, and every RESPLIT_MS (folk walk past him too). A soul
    // promoted is clickable long before he can reach her; one demoted carries
    // on down the same road as a far figure. Castle grounds (20 at most) stay
    // all pawns.
    // (?crowdnear=N, a dev/bench switch: N pawns before the far layer takes the rest - the
    // measurement of what the far layer saves; 0 or absent is the game's own)
    const CROWD_NEAR_DEV = Number(new URLSearchParams(location.search).get('crowdnear')) || 0;
    const NEAR_PAWNS = CROWD_NEAR_DEV || 30;
    const NEAR_RADIUS = CROWD_NEAR_DEV ? 1e9 : 40;
    /** A pawn already near stays near out to here (no flicker at the line). */
    const NEAR_KEEP = CROWD_NEAR_DEV ? 1e9 : 48;
    const RESPLIT_M = 8;
    const RESPLIT_MS = 1500;
    const farFolk = isTown ? new TownFolk(scene, groundAt, 0) : null;
    /** Who is held near for a reason outside the payload (set by the welcome, the follow). */
    let welcomeHeadId: string | null = null;
    /** The street's live scene members (street talk, B4): a speaker is a near pawn. */
    const sceneNearIds = new Set<string>();
    /** Active public justice spectacle centre & watcher ids for near-3D crowd priority (OI-1073). */
    let justiceCentre: [number, number] | null = null;
    const spectacleWatchers = new Set<string>();
    const SPECTACLE_NEAR_CAP = Math.min(12, Math.floor(NEAR_PAWNS / 2));
    const pinnedNear = (p: LifePerson): boolean =>
      p.met === true || p.written === true || p.following_you === true || p.leading_you === true
      || !!p.held || isFolded(p) || p.sneaking === true || p.trader === true
      || p.patrol === true || p.crier === true || !!p.stall_id
      || currentMarketSpots.get(p.id)?.seller === true
      || engagedIds.has(p.id) || sceneNearIds.has(p.id)
      || p.id === welcomeHeadId || followMode.target?.cid === p.id
      || companions.lordHandPartners().includes(p.id)   // his hand: drawn with him, as his arm is
      || fight.fightCids.has(p.id);   // in his fight: never demoted to the far layer mid-exchange (P2.2b)
    /** Where a soul is drawn now (a pawn's live anchor, a far figure's walk), else its served spot. */
    const drawnAt = (p: LifePerson): [number, number] => {
      const e = lifeByCid.get(p.id);
      if (e) return [e.wisp.anchor.x, e.wisp.anchor.z];
      const f = farFolk?.pos(p.id);
      return f ? [f.x, f.z] : [p.x, p.z];
    };
    const chooseNear = (people: LifePerson[]): Set<string> => {
      if (!farFolk) return new Set(people.map((p) => p.id));
      const near = new Set<string>();
      const specCand: { id: string; sd: number; d: number }[] = [];
      const cand: { id: string; d: number }[] = [];
      const lx = player.anchor.x;
      const lz = player.anchor.z;
      for (const p of people) {
        if (pinnedNear(p)) {
          near.add(p.id);
          continue;
        }
        const [x, z] = drawnAt(p);
        const d = Math.hypot(x - lx, z - lz);
        const was = lifeByCid.has(p.id);
        if (justiceCentre && spectacleWatchers.has(p.id) && d <= (was ? NEAR_KEEP + 20 : NEAR_RADIUS + 16)) {
          const sd = Math.hypot(x - justiceCentre[0], z - justiceCentre[1]);
          specCand.push({ id: p.id, sd: was ? sd - 1.5 : sd, d });
        }
        if (d <= (was ? NEAR_KEEP : NEAR_RADIUS)) cand.push({ id: p.id, d: was ? d - 6 : d });
      }
      specCand.sort((a, b) => a.sd - b.sd || a.d - b.d || (a.id < b.id ? -1 : 1));
      let used = 0;
      for (const c of specCand) {
        if (used >= SPECTACLE_NEAR_CAP) break;
        near.add(c.id);
        used++;
      }
      cand.sort((a, b) => a.d - b.d || (a.id < b.id ? -1 : 1));
      for (const c of cand) {
        if (used >= NEAR_PAWNS) break;
        if (near.has(c.id)) continue;
        near.add(c.id);
        used++;
      }
      // A PAIR WALKS ON ONE LAYER (R12): a soul and the one she follows, or her partner in a
      // walking hold, are both pawns or neither - the steer walks only bodies it can see.
      for (const p of people) {
        const mate = p.following_cid ?? (p.hold ? (p.pose_with?.partners.find((c) => c !== p.id) ?? null) : null);
        if (!mate) continue;
        if (near.has(p.id)) near.add(mate);
        else if (near.has(mate)) near.add(p.id);
      }
      return near;
    };
    /** Grounded street pawn scale aligned with 3D Person stature (1.5 m * 1.1 = 1.65 m). */
    const STREET_PAWN_SCALE = 1.1;
    const STREET_SNEAK_SCALE = 0.9;
    const AGE_SCALE: Record<string, number> = { child: 0.95 / 1.5, youth: 1.25 / 1.5 };
    const farScaleOf = (p: LifePerson): number => {
      const hCm = p.figure?.height_cm;
      if (typeof hCm === 'number' && hCm > 0) return Math.min(1.38, Math.max(0.55, hCm / 150));
      const ageMul = AGE_SCALE[p.figure?.age_bucket ?? ''] ?? 1;
      return STREET_PAWN_SCALE * ageMul * (0.92 + 0.16 * ((idHash(`${p.id}|h`) % 1000) / 999));
    };
    const farLook = (p: LifePerson): FolkLook => ({
      cloth: stationColour(p.station),
      unknown: p.met === true ? 0 : 1,
      scale: farScaleOf(p),
      sex: (p.figure?.sex === 'f' || p.figure?.sex === 'female' || p.pronoun === 'her') ? 'f' : 'm',
    });
    // Per-soul walk speed variance (1.35..1.85 m/s) & departure stagger (0..4.5 s) so crowds filter out naturally.
    const npcSpeed = (cid: string): number => 1.35 + ((idHash(`${cid}|spd`) % 501) / 1000);
    const departDelayMs = (cid: string): number => idHash(`${cid}|dep`) % 4500;
    const departTimers = new Map<string, number>();
    const clearDepartTimer = (cid: string): void => {
      const t = departTimers.get(cid);
      if (t !== undefined) { window.clearTimeout(t); departTimers.delete(cid); }
    };
    scene.onDisposeObservable.add(() => {
      for (const t of departTimers.values()) window.clearTimeout(t);
      departTimers.clear();
    });
    // Far figures' road routes are worked out a few a frame (a city's
    // refresh moves two hundred of them; Dijkstra for each at once stalls).
    const farRoutes = new Map<string, { tx: number; tz: number; leave: boolean }>();
    const farWalk = (id: string, tx: number, tz: number, leave = false): void => {
      const at = farFolk?.pos(id);
      if (!farFolk || !at) return;
      // back among the living: no longer bound for a door (else she could reach it and vanish before the queue drains)
      if (!leave) farFolk.cancelLeave(id);
      if (!leave && Math.hypot(tx - at.x, tz - at.z) < 10) {
        farRoutes.delete(id);
        farFolk.walk(id, [{ x: tx, z: tz }], npcSpeed(id));   // a drift along the same road
        return;
      }
      farRoutes.set(id, { tx, tz, leave });
    };
    // inserted FIRST: ahead of TownFolk.frame, so a route set here is drawn this frame
    scene.onBeforeRenderObservable.add(() => {
      if (!farFolk || !farRoutes.size) return;
      let n = 0;
      for (const [id, r] of farRoutes) {
        farRoutes.delete(id);
        const at = farFolk.pos(id);
        if (at) {
          const path = dryRoute(at.x, at.z, r.tx, r.tz, true, undefined, false, id) ?? [];
          const pts = [...path.map((q) => ({ x: q.x, z: q.z })), { x: r.tx, z: r.tz }];
          const spd = npcSpeed(id);
          if (r.leave) farFolk.leave(id, pts, spd);
          else farFolk.walk(id, pts, spd);
        }
        if (++n >= 16) break;
      }
    }, undefined, true);
    /** Take a pawn off the street into the far layer, carrying on where it was going. */
    const demote = (cid: string, p: LifePerson): void => {
      const entry = lifeByCid.get(cid);
      if (!entry || !farFolk) return;
      const a = entry.wisp.anchor;
      const yaw = entry.wisp.yaw;
      const ahead = entry.wisp.route ? entry.wisp.route.map((q) => ({ x: q.x, z: q.z })) : [];
      entry.wisp.dispose();
      entry.label?.dispose();
      lifeByCid.delete(cid);
      facingHeld.delete(cid);
      farFolk.place(cid, a.x, a.z, farLook(p), yaw);
      if (ahead.length) farFolk.walk(cid, ahead, npcSpeed(cid));
      else if (Math.hypot(entry.pos.x - a.x, entry.pos.z - a.z) > 0.5) farWalk(cid, entry.pos.x, entry.pos.z);
    };

    /** The latest market spots (who stands behind a stall), kept beside lastLife so the
     *  right-click menu can tell a seller from a shopper (WP-M2: "Buy at her stall"). */
    let currentMarketSpots = new Map<string, MarketSpot>();
    /** The town's Market lot as the last life payload named it. */
    const lifeMarket: { lotIndex: number | null; structureId: string | null } = { lotIndex: null, structureId: null };
    /** The town's open-air Market counter as /life served it (MKT-a: room_shop's shape), else null. */
    let lifeShop: RoomShop | null = null;
    /** (MKT-b) Within `reach` of the Market lot (its own frame: the dressing's stalls stand in it), or
     *  - a v2 town with no Market lot - of its market green (StreetPlan._layout_market's polygon). */
    const area = (r: [number, number][]): number =>
      Math.abs(r.reduce((s, p, i) => s + p[0] * r[(i + 1) % r.length][1] - r[(i + 1) % r.length][0] * p[1], 0));
    const marketGreen = (payload.layout.greens ?? []).filter((g) => g.kind === 'market' && g.poly.length >= 3)
      .map((g) => g.poly).sort((a, b) => area(b) - area(a))[0] ?? null;
    const onMarketLot = (x: number, z: number, reach: number): boolean => {
      const idx = lifeMarket.lotIndex;
      const slot = idx != null ? payload.layout.buildings[idx] : payload.layout.buildings.find((b) => isMarketSquareName(b.name));
      if (!slot) return !!marketGreen && (pointInRing(x, z, marketGreen) || distToRing(x, z, marketGreen) <= reach);
      const yaw = (-slot.angle * Math.PI) / 180;
      const [dx, dz] = [x - slot.x, z - slot.z];
      return Math.abs(dx * Math.cos(yaw) - dz * Math.sin(yaw)) <= slot.w / 2 + reach
        && Math.abs(dx * Math.sin(yaw) + dz * Math.cos(yaw)) <= slot.l / 2 + reach;
    };
    /** (MKT-b) He stands at the market ring - the backend's own two tests (trade_engine
     *  _lord_at_market_ring): on the lot or within 8 m of it (StreetPlan.on_market), or in earshot of
     *  its warden while the warden stands there. Only then is the market "the shop he stands in" to
     *  the talk (its wares, the haggle); the server gates the counter itself the same way. */
    const atMarket = (): boolean => {
      if (!lifeShop) return false;
      const me = player.anchor;
      if (onMarketLot(me.x, me.z, 8)) return true;
      const k = lifeShop.keeper?.id ? liveAt(lifeShop.keeper.id) : null;
      return !!k && Math.hypot(k.x - me.x, k.z - me.z) <= STREET_EARSHOT_M && onMarketLot(k.x, k.z, 8);
    };
    let shopShown = false;
    /** (MKT gate C3) The market counter's Structure the street last said he stands at, else null. */
    let shownShopSid: string | null = null;
    // WHO IS HERE, AND WHO HEARS HIM (core/presenceFeed, on-foot P1.3 / R7). The rail's
    // "Within earshot", the folio's pickers and the case files read who HEARS him - in a town
    // street that is HEARD_M and the talk's members (backend db/earshot.py), never the whole
    // town; (on-foot P3.1) castle grounds, a rule-1 keep and an estate's bailey are streets too
    // (earshot.scene_of: every outdoor node this tier draws). The rows' in_earshot is the server's
    // answer at read time; when he moves (a stroll's end, a re-split) it is asked again from the
    // live bodies and said again only when the set changed. The lord's block drives the state
    // strip (never an indoor posture carried out of doors).
    let lifePlayer: PresencePlayer | null = null;
    let heardNow: Set<string> | null = null;
    const liveAt = (cid: string): { x: number; z: number } | null => {
      const w = lifeByCid.get(cid)?.wisp;
      if (w) return { x: w.anchor.x, z: w.anchor.z };
      const far = farFolk?.pos(cid);
      if (far) return { x: far.x, z: far.z };
      const p = lastLife.get(cid);
      return p ? { x: p.x, z: p.z } : null;
    };
    // "SHOW", NOT "TRAVEL" (on-foot P3.10, S5.8): the dossier, the HUD's rows and the case files
    // ask core/placeHere whether a soul is on this ground; here the eye goes to her live body (or to
    // the door of the building she is in) - never a reload of the street he stands in.
    const panTo = (x: number, z: number): boolean => {
      if (!rig) return false;
      rig.moveTo(new Vector3(x, groundAt(x, z), z), Math.min(rig.camera.radius, 26));
      return true;
    };
    registerHere({
      kind: 'settlement', placeId: payload.settlement.id, alsoIds: [...groundIds],
      showSoul: (cid) => {
        // (his own card while he is inside a building of this town - a look at the street from in
        // there: no body of his stands out here, so the eye goes to his building's door: carbon-C24)
        const lordIndoors = !!hud?.location.chain.some((l) => l.type === 'Structure' || l.type === 'Room');
        const at = cid === hud?.player?.id
          ? (lordIndoors ? null : { x: player.anchor.x, z: player.anchor.z }) : liveAt(cid);
        return !!at && panTo(at.x, at.z);
      },
      showDoor: (sid) => {
        const d = doorFor(sid);
        return !!d && panTo(d[0], d[1]);
      },
    });
    scene.onDisposeObservable.add(() => {
      unregisterHere(payload.settlement.id);
      // (w2+3 review Neon C24) the road or a room is not this street: the folio's sub-title forgets
      // it, as the keep's dispose does
      ctx.ui.dialogue.setPlace(null);
    });
    const emitStreetPresence = (fromRead: boolean): void => {
      const rows = [...lastLife.values()];
      const inTalk = (cid: string): boolean => ctx.ui.dialogue.isOpen && ctx.ui.dialogue.hasMember(cid);
      const near = earshotIds(rows, 'street', { x: player.anchor.x, z: player.anchor.z },
        liveAt, inTalk);
      const heard = fromRead
        ? new Set(rows.filter((r) => (typeof r.in_earshot === 'boolean' ? r.in_earshot || inTalk(r.id) : near.has(r.id)))
          .map((r) => r.id))
        : near;
      // (MKT-b) ...and said again when he comes to the market ring or leaves it: its counter is the
      // shop he stands in only there
      const shopNow = atMarket();
      if (!fromRead && sameEarshot(heardNow, heard) && shopNow === shopShown) return;
      heardNow = heard;
      // (MKT gate C3) walked off the ring (or the warden off it) with the market's counter open in his hands: it
      // shuts - the server's counter answers only at the ring (trade_engine.lord_at_counter)
      if (!shopNow && shownShopSid && ctx.ui.trade.openOn === shownShopSid) ctx.ui.trade.close();
      shownShopSid = shopNow ? lifeShop?.structure_id ?? null : null;
      shopShown = shopNow;
      emitPresence({ npcs: rows, player: lifePlayer, earshot: heard, shop: shopNow ? lifeShop : null });
      // The folio's sub-title names the place the talk stands in.
      ctx.ui.dialogue.setPlace(payload.settlement.name);
    };
    /** Public justice props on the green (OI-1067, OI-1073): stocks, pillory, whipping post,
     *  and gallows from `buildJusticeProps`, with `STOCKS_SEAT_Y` (seated) and `GALLOWS_DECK_Y`
     *  (standing deck) floor lifts plus solid collision footprints. */
    let justiceDrawn: { dispose(): void } | null = null;
    let justiceKey = '';
    let justiceSpots: JusticeSpot[] = [];
    const justiceKindOf = (held: string | null | undefined): JusticePropKind | null =>
      (held === 'stocks' || held === 'pillory' || held === 'flog' || held === 'gallows' ? held
        : held === 'hang' ? 'gallows' : null);
    const justiceLift = (x: number, z: number): number => {
      for (const sp of justiceSpots) {
        if (Math.hypot(x - sp.x, z - sp.z) < 0.45) {
          return sp.liftY || (sp.kind === 'stocks' ? STOCKS_SEAT_Y : sp.kind === 'gallows' ? GALLOWS_DECK_Y : 0);
        }
      }
      return 0;
    };
    const gallowsLiftAt = (p: LifePerson): number =>
      (p.held === 'hang' || p.held === 'gallows' ? (justiceLift(p.x, p.z) || GALLOWS_DECK_Y) : 0);
    scene.onDisposeObservable.add(() => {
      justiceDrawn?.dispose();
      justiceDrawn = null;
      justiceSpots = [];
      justiceSolid = [];
    });
    const applyLife = (served: LifePerson[], departures: Readonly<Record<string, string>> = {}): void => {
      const spots = marketSpots(served);
      // PUBLIC JUSTICE (Living Towns P6 / Epic 2.5 Part B): step held subjects clear as one,
      // draw stocks/pillory/flog/gallows props, and lay watchers in a tiered front semicircle.
      const heldRows = served.filter((p) => p.held && p.face);
      const heldAt = new Map<string, [number, number]>();
      let mid: [number, number] = [0, 0];
      let centre: [number, number] | null = null;
      let off: [number, number] = [0, 0];
      if (heldRows.length) {
        const raw = heldRows.map((p): [number, number] => (p.held_spot ? [p.held_spot[0], p.held_spot[1]] : [p.x, p.z]));
        const fits = (ox: number, oz: number): boolean => !isTown || raw.every(([x, z]) => clearAt(x + ox, z + oz));
        const a0 = (idHash(`${heldRows.map((p) => p.id).sort().join(',')}|step`) % 628) / 100;
        search: if (!fits(0, 0)) {
          for (let r = 1; r <= 4.01; r += 0.75) {
            for (let k = 0; k < 8; k++) {
              const a = a0 + (k * Math.PI) / 4;
              if (fits(r * Math.cos(a), r * Math.sin(a))) {
                off = [r * Math.cos(a), r * Math.sin(a)];
                break search;
              }
            }
          }
        }
        heldRows.forEach((p, i) => heldAt.set(p.id, [raw[i][0] + off[0], raw[i][1] + off[1]]));
        mid = [raw.reduce((t, q) => t + q[0], 0) / raw.length, raw.reduce((t, q) => t + q[1], 0) / raw.length];
        centre = [mid[0] + off[0], mid[1] + off[1]];
      }
      const props: JusticeProp[] = [];
      for (const p of heldRows) {
        const kind = justiceKindOf(p.held);
        if (!kind) continue;
        const [x, z] = heldAt.get(p.id) as [number, number];
        const f = p.face as [number, number];
        props.push({ kind, x, z, yaw: Math.atan2(f[0] + off[0] - x, f[1] + off[1] - z) });
      }
      const hasGallows = props.some((q) => q.kind === 'gallows');
      const propsKey = props.map((q) => `${q.kind}:${q.x.toFixed(2)}:${q.z.toFixed(2)}:${q.yaw.toFixed(2)}`).join('|');
      if (propsKey !== justiceKey) {
        justiceKey = propsKey;
        justiceDrawn?.dispose();
        const builtProps = props.length ? buildJusticeProps(scene, props, groundAt) : null;
        justiceDrawn = builtProps;
        justiceSpots = builtProps?.spots ?? [];
        justiceSolid = builtProps?.solid ?? [];
      }
      justiceCentre = centre;
      spectacleWatchers.clear();
      for (const p of served) {
        if (!p.face || p.following_you || p.leading_you) continue;
        const mine = heldAt.get(p.id);
        if (p.held || !centre) {
          const [x, z] = mine ?? [p.x, p.z];
          const face: [number, number] = mine ? [p.face[0] + off[0], p.face[1] + off[1]] : p.face;
          spots.set(p.id, { x, z, face, seller: false });
          continue;
        }
        const towardMid = Math.hypot(p.face[0] - mid[0], p.face[1] - mid[1]) < 1.0;
        if (!towardMid) {
          // Flanking watch guard beside a gallows (or a village court bystander): keep served spot & facing.
          const isFlank = hasGallows && Math.hypot(p.x - mid[0], p.z - mid[1]) < 3.5;
          const gx = isFlank ? p.x + off[0] : p.x;
          const gz = isFlank ? p.z + off[1] : p.z;
          const face: [number, number] = isFlank ? [p.face[0] + off[0], p.face[1] + off[1]] : p.face;
          if (isFlank) spectacleWatchers.add(p.id);
          spots.set(p.id, { x: gx, z: gz, face, seller: false });
          continue;
        }
        spectacleWatchers.add(p.id);
        const a0 = Math.atan2(p.z - mid[1], p.x - mid[0]);
        const minR = hasGallows ? 3.2 : 2.2;
        const r0 = Math.max(minR, Math.min(9.5, Math.hypot(p.x - mid[0], p.z - mid[1])));
        let at: [number, number] = [centre[0] + r0 * Math.cos(a0), centre[1] + r0 * Math.sin(a0)];
        search: for (let dr = 0; dr <= 3.01; dr += 0.75) {
          for (const da of [0, 0.35, -0.35, 0.7, -0.7]) {
            const x = centre[0] + (r0 + dr) * Math.cos(a0 + da);
            const z = centre[1] + (r0 + dr) * Math.sin(a0 + da);
            if (clearAt(x, z) && !propSolid(x, z)) {
              at = [x, z];
              break search;
            }
          }
        }
        spots.set(p.id, { x: at[0], z: at[1], face: centre, seller: false });
      }
      currentMarketSpots = spots;
      const people = served.map((raw) => {
        // (w2+3 review Neon C4) a held row's sentence pose agrees with bookOf (stocks seat, pillory/gallows stand)
        const p = raw.held && (isStandingHeld(raw.held) || (raw.pose && !raw.pose.ground))
          ? { ...raw, pose: bookOf(raw) } as LifePerson : raw;
        const s = spots.get(p.id);
        if (s?.seller) return { ...p, x: s.x, z: s.z };
        // (P2.4) the held group was stepped clear as one: never re-stepped apart
        if (s && heldAt.has(p.id)) return { ...p, x: s.x, z: s.z };
        if (p.following_you || p.leading_you) return p;
        // (w2+3 review Carbon C11) a bench sitter is the bench's: the bench's own footprint is
        // never clear ground, so a step would put her row metres off it (a new pawn spawned in the
        // road, an unresolved row read as "moved on" by bookOf and stood up)
        if (p.pose?.station_id || streetSpots.heldBy(p.id)) return p;
        const [x, z] = stepClear(p.id, s ? s.x : p.x, s ? s.z : p.z);
        return x === p.x && z === p.z ? p : { ...p, x, z };
      });
      const present = new Set(people.map((p) => p.id));
      lastLife.clear();
      for (const p of people) lastLife.set(p.id, p);
      lifeRows = people;
      // Watchmen carry real hand lanterns after dark.
      const darkNow = nightRamp(scene) > 0.05 || isDark(worldDateKey(), worldMinute() ?? 720);
      handLights.setCarriers(people.map((p) => ({
        id: p.id, carries_light: p.carries_light ?? (p.patrol && darkNow ? 'lantern' : null),
      })));
      // What the street knows of each soul, and of the lord himself: the ONE emitter.
      emitStreetPresence(true);
      // (w2+3 review Carbon C13) ONE BODY A SOUL: one walking off who is on the street again before
      // her walk ends (stepped in and straight back out) is the same body, taken back - never a
      // second pawn and plate beside the one still walking to the door
      for (const cid of present) {
        clearDepartTimer(cid);
        const back = departingByCid.get(cid);
        if (!back) continue;
        departingByCid.delete(cid);
        back.wisp.endRoute({ inPlace: true });   // (its drop sees it is no longer departing)
        back.pos = back.wisp.anchor.clone();
        lifeByCid.set(cid, back);
      }
      // Departed folk filter off down the road (staggered departure & per-soul speed).
      for (const [cid, entry] of [...lifeByCid]) {
        if (present.has(cid) || engagedIds.has(cid)) continue;
        lifeByCid.delete(cid);
        facingHeld.delete(cid);
        streetSpots.release(cid);
        entry.wisp.setPickMetadata(null);
        departingByCid.set(cid, entry);
        const drop = () => {
          if (departingByCid.get(cid) !== entry) return;   // taken back meanwhile
          departingByCid.delete(cid);
          entry.wisp.dispose();
          entry.label?.dispose();
        };
        const startLeave = () => {
          if (scene.isDisposed || departingByCid.get(cid) !== entry) return;
          const from = { x: entry.wisp.anchor.x, z: entry.wisp.anchor.z };
          const off = router.randomNeighborOf(from.x, from.z);
          const inAt = doorFor(departures[cid]) ?? (isTown ? nearDoor(from.x, from.z) : null);
          const spd = npcSpeed(cid);
          if (inAt) {
            entry.wisp.clearFace();
            const path = dryRoute(from.x, from.z, inAt[0], inAt[1], true, undefined, false, cid);
            const waypoints = (path ?? []).map((q) => new Vector3(q.x, groundAt(q.x, q.z) + 1.1, q.z));
            void entry.wisp
              .walkTo(new Vector3(inAt[0], groundAt(inAt[0], inAt[1]) + 1.1, inAt[1]), { speed: spd, waypoints })
              .then(drop);
            roundLater(entry.wisp);
          } else if (off) {
            void entry.wisp.walkTo(new Vector3(off.x, groundAt(off.x, off.z) + 1.1, off.z), { speed: spd }).then(drop);
          } else {
            drop();
          }
        };
        clearDepartTimer(cid);
        departTimers.set(cid, window.setTimeout(() => { departTimers.delete(cid); startLeave(); }, departDelayMs(cid)));
      }
      // ...and so do the far ones: staggered to the nearest door and out of the layer.
      if (farFolk) {
        for (const cid of farFolk.ids()) {
          if (present.has(cid) || farFolk.isLeaving(cid) || departTimers.has(cid)) continue;
          streetSpots.release(cid);
          const at = farFolk.pos(cid);
          const inAt = at ? (doorFor(departures[cid]) ?? nearDoor(at.x, at.z)) : null;
          if (inAt) {
            const [dx, dz] = inAt;
            departTimers.set(cid, window.setTimeout(() => {
              departTimers.delete(cid);
              if (!scene.isDisposed && farFolk.has(cid) && !lastLife.has(cid)) farWalk(cid, dx, dz, true);
            }, departDelayMs(cid)));
          } else {
            farRoutes.delete(cid);
            farFolk.remove(cid);
          }
        }
      }
      const nearIds = chooseNear(people);
      lastSplitAt.copyFrom(player.anchor);
      lastSplitMs = performance.now();
      for (const p of people) {
        // THE FAR LAYER (Towns M1): a soul not near is one instance of the crowd.
        if (farFolk && !nearIds.has(p.id)) {
          if (lifeByCid.has(p.id)) demote(p.id, p);
          if (farFolk.has(p.id)) {
            farFolk.setLook(p.id, farLook(p));
            const at = farFolk.pos(p.id) as { x: number; z: number };
            const queued = farRoutes.get(p.id);
            const dest = queued ? { x: queued.tx, z: queued.tz } : (farFolk.routeOf(p.id)?.at(-1) ?? at);
            if (queued?.leave || farFolk.isLeaving(p.id) || Math.hypot(dest.x - p.x, dest.z - p.z) > 0.5) {
              farWalk(p.id, p.x, p.z);
            }
          } else {
            const door = lifePainted ? (doorFor(p.came_from) ?? nearDoor(p.x, p.z)) : null;
            if (door) {
              farFolk.place(p.id, door[0], door[1], farLook(p));
              farWalk(p.id, p.x, p.z);
            } else {
              const f = spots.get(p.id)?.face ?? p.face ?? null;
              farFolk.place(p.id, p.x, p.z, farLook(p), f ? Math.atan2(f[0] - p.x, f[1] - p.z) : undefined);
            }
          }
          continue;
        }
        // promoted out of the far layer: the pawn takes up where the far figure stands
        const fromFar = farFolk?.pos(p.id) ?? null;
        const farYaw = fromFar ? (farFolk?.yawOf(p.id) ?? null) : null;
        const farRoute = farRoutes.has(p.id) ? null : (farFolk?.routeOf(p.id) ?? null);
        if (fromFar) {
          farRoutes.delete(p.id);
          farFolk?.remove(p.id);
        }
        const deckLift = gallowsLiftAt(p);
        const pos = new Vector3(p.x, groundAt(p.x, p.z) + deckLift + 1.1, p.z);
        // Strangers stay anonymous: wisp yes, name no.
        const display = p.name ?? p.descriptor ?? 'A stranger';
        const carriedP = streetCarriedOf(p.id, p);
        const hoverDisplay = carriedP ? `${display} · carrying ${carriedP.name}` : display;
        const existing = lifeByCid.get(p.id);
        if (existing) {
          existing.wisp.setPickMetadata({
            lifeNpc: { id: p.id, name: hoverDisplay, rawName: display, activity: p.activity, labeled: p.met === true || p.is_noble === true },
          });
          existing.wisp.setCarriedInfant(carriedP ? toInfantVisual(carriedP) : null);
          // Mood-coloured, exactly like the interior tier — the same soul must
          // not change colour at the door. Spotted skulkers still burn violet.
          existing.wisp.setMood(p.sneaking ? skulkViolet : moodColour(p.mood), p.sneaking ? null : p.mood);
          existing.wisp.setStation(stationColour(p.station));
          existing.wisp.setScale(p.sneaking ? STREET_SNEAK_SCALE : STREET_PAWN_SCALE);
          syncLifePlate(existing, p, existing.wisp);
          // An acquaintance revealed by an ambient refresh takes figure form
          // quietly — the staged reform theater belongs to the hail. Gate on
          // met alone: a met-but-unnamed soul still deserves their body.
          existing.wisp.setUnknown(p.met === true ? 0 : 1);
          existing.wisp.setBody(p.id, bodyRefOf(p), { station: p.station, sex: p.figure?.sex });
          if (p.met === true && existing.wisp.form === 'flame') {
            void existing.wisp.setForm('figure', {
              params: figureParamsFrom({ id: p.id, figure: p.figure }),
            });
          } else if (existing.wisp.form === 'figure' && p.figure) {
            void existing.wisp.setForm('figure', {
              params: figureParamsFrom({ id: p.id, figure: p.figure }),
            });
          }
          const spot = spots.get(p.id);
          // THE BOOK'S POSTURE (on-foot P2.2a.2): the keep's reconcile (pairEngine.reconcileBook)
          // with every guard it has - a walk, a departure, a pose request in flight, a read older
          // than her last staging (the stamp this read was asked under), a placement, a hold's
          // shape. A talk's member too (the keep's protectedIds rule): the "review P1b" mask that
          // kept a hailed soul's life-spot seat off her is gone because the hail now stands her
          // on the BOOK (engine.riseNpc), so the book agrees she is up. His company (his tail, his
          // hand, a led guide) is the companion steer's, as before (nor one the steer stood up to
          // walk with him: folded back down where he left her).
          // (P2.4) a soul newly held on the green is walked to her place first (below) and folded
          // there on the next read: folded here, she would carry the street's ground height into
          // the stocks (a walk keeps the family, and the book then agrees, never re-seating her).
          if (!walksWithHim(p) && !(p.held && Vector3.Distance(existing.pos, pos) > 0.5)) bodyHand.reconcile(p, lifeAskedAt);
          // HIS COMPANY IS THE STEER'S (sim/companionSteer, on-foot P1.4a): a tail at his heel,
          // a partner on his arm or in his hand. The server's ring beside him (world_api
          // _beside_lord) only places a body new to the street; a read never walks one off him
          // (S1.7: they shuffled to a new circle a few seconds after every stop).
          // A SOUL IN A PLACE IS THE PLACE'S (P2.2a.2): one the ledger seats on a bench is never
          // walked to her row's x/z - the server draws a bench sitter at the bench's own middle,
          // so every poll shuffled the third sitter to the centre of the bench and back. Her last
          // place is the place's own (a walk on from it starts there, not where she was before).
          // (nor one in his fight: the exchanges own the body, as indoors - P2.2b)
          // (w2+3 review Carbon C14) one sentenced while she sat on a bench is the sentence's now: her
          // bench place goes, so she is walked to the stocks below and folded there on the next read
          if (p.held && streetSpots.heldBy(p.id)) streetSpots.release(p.id);
          const placed = streetSpots.heldBy(p.id);
          if (placed) existing.pos = new Vector3(placed.pos.x, pos.y, placed.pos.z);
          const talkFace = !spot && p.facing_cid ? liveAt(p.facing_cid) : null;
          const faceSpot: MarketSpot | undefined = spot ?? (talkFace ? { x: p.x, z: p.z, face: [talkFace.x, talkFace.z], seller: false } : undefined);
          if (!engagedIds.has(p.id) && !walksWithHim(p) && !placed && !fight.fightCids.has(p.id)
              && Vector3.Distance(existing.pos, pos) > 0.5) {
            const path = dryRoute(existing.pos.x, existing.pos.z, p.x, p.z, true, undefined, false, p.id);
            const waypoints = (path ?? []).map((q) => new Vector3(q.x, groundAt(q.x, q.z) + 1.1, q.z));
            // walking, the body looks where it goes; at a stall or partner, it turns
            if (facingHeld.delete(p.id)) existing.wisp.clearFace();
            const walk = existing.wisp.walkTo(pos, { speed: npcSpeed(p.id), waypoints });
            if (deckLift === 0) roundLater(existing.wisp);
            existing.pos = pos.clone();
            if (faceSpot) {
              // (only if no later refresh has sent her somewhere else since)
              void walk.then(() => {
                if (lifeByCid.get(p.id) === existing && existing.pos.equals(pos)) holdFacing(p.id, existing.wisp, faceSpot);
              });
            }
          } else {
            if (!existing.wisp.route?.length && !placed && !FOLDED.has(existing.wisp.postureState.kind)) {
              const wantY = groundAt(existing.wisp.anchor.x, existing.wisp.anchor.z) + deckLift + 1.1;
              if (Math.abs(existing.wisp.anchor.y - wantY) > 0.08) {
                const adjusted = new Vector3(existing.wisp.anchor.x, wantY, existing.wisp.anchor.z);
                existing.wisp.setAnchor(adjusted);
                existing.pos = adjusted.clone();
              }
            }
            holdFacing(p.id, existing.wisp, faceSpot);
          }
          continue;
        }
        makePawn(p, spots, fromFar, farRoute, farYaw);
      }
      lifePainted = true;
    };

    /** A full street pawn for `p`: new on the street (out of a door once the
     *  street is painted), or promoted out of the far layer at `fromFar`. */
    const makePawn = (p: LifePerson, spots: Map<string, MarketSpot>, fromFar: { x: number; z: number } | null,
      farRoute: { x: number; z: number }[] | null = null, farYaw: number | null = null): void => {
      {
        const deckLift = gallowsLiftAt(p);
        const pos = new Vector3(p.x, groundAt(p.x, p.z) + deckLift + 1.1, p.z);
        const display = p.name ?? p.descriptor ?? 'A stranger';
        const w = kit.make(
          `life:${p.id}`,
          p.sneaking ? skulkViolet : moodColour(p.mood),
          p.sneaking ? STREET_SNEAK_SCALE : STREET_PAWN_SCALE,
          { form: 'figure', params: figureParamsFrom({ id: p.id, figure: p.figure }) },
        );
        groundBareWalks(w, 1.1, false);   // the engine's walks on the street's ground (review Neon C7)
        // Every soul walks the streets grounded on the cobbles (aligned with 3D
        // Persons and grounded TownFolk silhouettes so promotion/demotion never pops).
        w.setUnknown(p.met === true ? 0 : 1);
        w.setMood(p.sneaking ? skulkViolet : moodColour(p.mood), p.sneaking ? null : p.mood); // own materials so refreshes ease
        w.setStation(stationColour(p.station));
        // Both 3D Persons and unmet ghost silhouettes share the ground + 1.1 anchor frame.
        w.setGroundOffset(1.1);
        w.setFigureGround(1.1);
        w.setBody(p.id, bodyRefOf(p), { station: p.station, sex: p.figure?.sex });
        const door: [number, number] | null = fromFar
          ? [fromFar.x, fromFar.z]
          : lifePainted
            ? (doorFor(p.came_from) ?? (isTown && !p.held && !isFolded(p) ? nearDoor(p.x, p.z) : null))
            : null;
        const spot = spots.get(p.id);
        const talkFace = !spot && p.facing_cid ? liveAt(p.facing_cid) : null;
        const faceSpot: MarketSpot | undefined = spot ?? (talkFace ? { x: p.x, z: p.z, face: [talkFace.x, talkFace.z], seller: false } : undefined);
        if (door && !(fromFar && Math.hypot(fromFar.x - p.x, fromFar.z - p.z) <= 0.5)) {
          const [dx, dz] = door;
          w.setAnchor(new Vector3(dx, groundAt(dx, dz) + 1.1, dz));
          if (farYaw !== null) {
            w.setPosture('stand', { faceYaw: farYaw });
            w.settleNow();
            w.setPosture('stand');
          } else {
            w.settleNow();
          }
          // promoted mid-walk: she keeps the far figure's road (F6), never a fresh route back to a node
          const kept = fromFar ? promotedWaypoints(fromFar, farRoute, p) : null;
          const path = kept ?? dryRoute(dx, dz, p.x, p.z, true, undefined, false, p.id);
          const waypoints = (path ?? []).map((q) => new Vector3(q.x, groundAt(q.x, q.z) + 1.1, q.z));
          const walk = w.walkTo(pos, { speed: npcSpeed(p.id), waypoints });
          if (!kept && deckLift === 0) roundLater(w);
          if (faceSpot) {
            void walk.then(() => {
              const e = lifeByCid.get(p.id);
              if (e?.wisp === w && e.pos.equals(pos)) holdFacing(p.id, w, faceSpot);
            });
          }
        } else {
          w.setAnchor(pos);
          if (farYaw !== null && !faceSpot) w.setPosture('stand', { faceYaw: farYaw });
          w.settleNow();
          holdFacing(p.id, w, faceSpot);
        }
        const carriedP = streetCarriedOf(p.id, p);
        w.setPickMetadata({
          lifeNpc: { id: p.id, name: carriedP ? `${display} · carrying ${carriedP.name}` : display, rawName: display, activity: p.activity, labeled: p.met === true || p.is_noble === true },
        });
        w.setCarriedInfant(carriedP ? toInfantVisual(carriedP) : null);
        const born = { wisp: w, label: null as TextBlock | null, pos: pos.clone() };
        syncLifePlate(born, p, w);
        lifeByCid.set(p.id, born);
        // her posture by the book, once she is a body of the street (the engine reads lifeByCid)
        if (!walksWithHim(p)) bodyHand.reconcile(p, lifeAskedAt);
      }
    };

    /** THE SPLIT MADE AGAIN between paints (Towns M1): the lord walked on, or
     *  folk walked past him. Only layer swaps - nobody is re-sent anywhere. */
    const lastSplitAt = player.anchor.clone();
    let lastSplitMs = 0;
    const resplit = (): void => {
      if (!farFolk) return;
      lastSplitAt.copyFrom(player.anchor);
      lastSplitMs = performance.now();
      emitStreetPresence(false);   // he walked on: who hears him now (R7)
      const people = [...lastLife.values()];
      const nearIds = chooseNear(people);
      for (const p of people) {
        if (nearIds.has(p.id)) {
          const at = farFolk.pos(p.id);
          if (!at || lifeByCid.has(p.id) || farFolk.isLeaving(p.id)) continue;
          const queued = farRoutes.get(p.id);
          const farYaw = farFolk.yawOf(p.id);
          const farRoute = queued ? null : farFolk.routeOf(p.id);
          farRoutes.delete(p.id);
          farFolk.remove(p.id);
          makePawn(queued && !queued.leave ? { ...p, x: queued.tx, z: queued.tz } : p, currentMarketSpots, at, farRoute, farYaw);
        } else if (lifeByCid.has(p.id) && !engagedIds.has(p.id)) {
          demote(p.id, p);
        }
      }
    };
    if (farFolk) {
      scene.onBeforeRenderObservable.add(() => {
        if (!lifePainted) return;
        if (Math.hypot(player.anchor.x - lastSplitAt.x, player.anchor.z - lastSplitAt.z) > RESPLIT_M
            || performance.now() - lastSplitMs > RESPLIT_MS) resplit();
      }, undefined, true);   // FIRST, ahead of TownFolk.frame: a layer swap is drawn the same frame (no blink)
    }

    /** Fetch and paint the street; the promise settles once it is painted (or failed). */
    const fetchLife = (): Promise<void> => {
      const askedAt = bodyHand.seq();
      return ctx.api
        .settlementLife(payload.settlement.id)
        .then((life) => {
          const { people, market_lot_index, market_structure_id, player: lordBlock, entry_event } = life;
          if (scene.isDisposed || document.body.classList.contains('map-overlay-open')) return;
          lifeMarket.lotIndex = market_lot_index ?? null;
          lifeMarket.structureId = market_structure_id ?? null;
          lifeShop = life.shop ?? null;
          lifeMarketOpen = life.market_open;
          lifeMarketHours = life.market_hours ?? null;
          lifeMarketCross = life.market_cross ?? null;
          serverStalls = life.market_stalls?.length ? life.market_stalls : null;
          hooks.syncStalls?.(serverStalls, lifeMarketOpen !== false);
          hooks.setMarketHours?.(lifeMarketHours);
          hooks.setStallLabels?.((serverStalls ?? [])
            .filter((s) => s.open && (s.keeper_cid || s.kind === 'warden'))
            .map((s) => ({
              id: `stall:${s.id}`,
              name: s.origin_county && !s.label.includes(s.origin_county) ? `${s.label} (${s.origin_county})` : s.label,
              x: s.x, y: groundAt(s.x, s.z) + 3.0, z: s.z,
            })));
          // The lord's block (absent on an older server: the strip shows no stale posture).
          lifePlayer = lordBlock ?? null;
          streetCarriedByCid.clear();
          for (const inf of life.infants ?? []) {
            if (inf.carrier_id) streetCarriedByCid.set(inf.carrier_id, inf);
          }
          const pidNow = lordBlock?.id ?? '';
          const pCarried = streetCarriedOf(pidNow, lordBlock ?? undefined);
          if (pCarried && pidNow) streetCarriedByCid.set(pidNow, pCarried);
          player.setCarriedInfant(pCarried ? toInfantVisual(pCarried) : null);
          streetInfantUI.setCarried(pCarried ? { id: pCarried.id, name: pCarried.name, mood: pCarried.mood } : null);
          streetInfantUI.refreshPendingNamings();
          const presentBefore: ReadonlySet<string> = new Set(lifeByCid.keys());
          lifeAskedAt = askedAt;
          // THE DEAD WHERE THEY LIE (P2.2b): laid before the living are applied, so one who fell
          // here is adopted as the body that fell, never walked off to a door as departed.
          corpses.sync(life.bodies ?? [], corpsePlace());
          syncChurchyardGraves(life.graves ?? []);
          applyLife(people, life.departures ?? {});
          // (w2+3 review Carbon C12) after his resume, every read reconciles his body to his book as
          // the keep's roster does (a hold that ran out, an end-scene that stood him): reconcileBook
          // keeps every guard - a walk, a request in flight, a read older than his last act, a placement
          // (never an 'assigned' seat: the keep's reconcile never yanks his body for one he did not ask)
          if (lordResumed && lifePlayer && lifePlayer.pose?.source !== 'assigned') {
            engine.pair.reconcileBook('player', lifePlayer.pose, lifePlayer.pose_with, askedAt);
          }
          resumeLord();
          followAfterLife(people);
          // His bodies stand: a talk carried out through a door is taken up here (R4).
          resumeCarriedTalk();
          // Someone came to him (R2): the keep's own handler, the street's bodies.
          if (entry_event) entryEvents.handleEntryEvent({ entry_event }, presentBefore);
          // A TALK SAVED ON THESE GROUNDS (on-foot P1.5, R8): the keep's one reopen, once a page
          // session - a read of the place he stands in carries the key (BackendAPI.settlementLife).
          if ('restored_company' in life) restoreCompany(life);
        })
        .catch(() => undefined);
    };
    const refreshLife = (): void => {
      if (document.body.classList.contains('map-overlay-open')) return;
      void fetchLife();
    };
    refreshLife();
    // Market-day crier: occasional non-spoken sensory action narration near the square (no canned dialogue).
    const crierLastAt = new Map<string, number>();
    const CRIER_BASE_NOTES = [
      '*Rings a handbell by the market cross, calling folk to the stalls.*',
      '*Tolls a handbell and cries the day\'s market measures across the square.*',
    ];
    const CRIER_MERCHANT_NOTE = '*Strikes a handbell by the cross, announcing newly arrived merchants.*';
    let crierIdx = 0;
    const crierTimer = window.setInterval(() => {
      if (scene.isDisposed || ctx.ui.dialogue.isOpen || lifeMarketOpen === false) return;
      const now = performance.now();
      const notes = serverStalls?.some((s) => s.open && s.kind === 'visiting')
        ? [...CRIER_BASE_NOTES, CRIER_MERCHANT_NOTE] : CRIER_BASE_NOTES;
      for (const p of lifeRows) {
        if (!p.crier || engagedIds.has(p.id) || now - (crierLastAt.get(p.id) ?? 0) < 28000) continue;
        const e = lifeByCid.get(p.id);
        if (!e || Vector3.Distance(e.wisp.anchor, player.anchor) > 45) continue;
        crierLastAt.set(p.id, now);
        ctx.ui.bubbles.say({
          id: `crier:${p.id}`,
          name: p.name ?? p.descriptor ?? 'The Town Crier',
          text: notes[crierIdx++ % notes.length],
          anchor: lifeAnchor(p.id),
          ambient: true,
        });
        break;
      }
    }, 12000);
    scene.onDisposeObservable.add(() => window.clearInterval(crierTimer));

    // THE SIGNS HE MEANS TO TALK (towns B8). A thin soul is written in the background only
    // when the lord STOPS beside her for a few seconds, hovers her with the cursor, or stands
    // at a building's door; walking past writes no one. The server drops a dwell-queued soul
    // whose sheet has not begun once she leaves this set. (Idle-pulse independent.)
    {
      // A HOVER IS A DWELL TOO (final review: a pick taken only on pointer-move latched forever,
      // and a stranger walking under a resting cursor counted as "hovered" - walking past wrote
      // souls). The cursor must rest on the SAME soul for HOVER_HOLD_MS, re-picked on every
      // timer tick so a soul who walks out from under it, or a cursor that leaves, ends it.
      const DWELL_MS = 3000, DWELL_NEAR_M = 3.5, DOOR_NEAR_M = 3, STILL_M = 0.6, HOVER_EVERY_MS = 200;
      const HOVER_HOLD_MS = 1500;
      let stillAt = { x: player.anchor.x, z: player.anchor.z, ms: performance.now() };
      let hoverCid: string | null = null;
      let hoverSince = 0;
      let lastHoverPick = 0;
      let sentKey = '';
      const pickHover = (): void => {
        const pk = scene.pick(scene.pointerX, scene.pointerY, (m) => !!(m.metadata as { lifeNpc?: unknown } | null)?.lifeNpc);
        const cid = (pk?.hit
          ? (pk.pickedMesh?.metadata as { lifeNpc?: { id: string } } | null)?.lifeNpc?.id
          : null) ?? null;
        if (cid !== hoverCid) { hoverCid = cid; hoverSince = performance.now(); }
      };
      const intentId = payload.settlement.id;
      const sendIntent = (held: string[], door: string | null): void => {
        const key = `${[...held].sort().join(',')}|${door ?? ''}`;
        if (key === sentKey) return;
        sentKey = key;
        void ctx.api.settlementIntent(intentId, held, door).catch(() => undefined);
      };
      scene.onPointerObservable.add((info) => {
        if (info.type !== PointerEventTypes.POINTERMOVE) return;
        const now = performance.now();
        if (now - lastHoverPick < HOVER_EVERY_MS) return;
        lastHoverPick = now;
        pickHover();
      });
      // The cursor left the canvas: no one is hovered.
      const onLeave = (): void => { hoverCid = null; };
      scene.getEngine().getRenderingCanvas()?.addEventListener('pointerleave', onLeave);
      const intentTimer = window.setInterval(() => {
        const px = player.anchor.x, pz = player.anchor.z, now = performance.now();
        if (Math.hypot(px - stillAt.x, pz - stillAt.z) > STILL_M) stillAt = { x: px, z: pz, ms: now };
        const dwelling = now - stillAt.ms >= DWELL_MS;
        const held = new Set<string>();
        let door: string | null = null;
        if (dwelling) {
          for (const [cid, e] of lifeByCid) {
            if (Math.hypot(e.wisp.anchor.x - px, e.wisp.anchor.z - pz) <= DWELL_NEAR_M) held.add(cid);
          }
          let best = DOOR_NEAR_M;
          for (const [sid, d] of Object.entries(payload.doors)) {
            if (sid.startsWith('lot:')) continue;
            const dd = Math.hypot(d[0] - px, d[1] - pz);
            if (dd <= best) { best = dd; door = sid; }
          }
        }
        // Re-pick here too: souls move under a still cursor between pointer events.
        pickHover();
        if (hoverCid && lifeByCid.has(hoverCid) && now - hoverSince >= HOVER_HOLD_MS
            && lastLife.get(hoverCid)?.written !== true) held.add(hoverCid);
        sendIntent([...held], door);
      }, 1000);
      scene.onDisposeObservable.add(() => {
        window.clearInterval(intentTimer);
        scene.getEngine().getRenderingCanvas()?.removeEventListener('pointerleave', onLeave);
        sentKey = '';
        void ctx.api.settlementIntent(intentId, [], null).catch(() => undefined);
      });
    }

    // READING THE SIGNS (Towns M6 P10). In a strange town a place is learned the
    // moment he passes within sign range of its door - on ANY walk, at any pace,
    // with no dwell (the intent timer above is a different thing: whom he means
    // to talk to). Each check sweeps the stretch walked since the last one, so a
    // hastened walk down a street of six doors reads all six. Only here, in
    // presence mode: from afar nothing is learned. Own realm: nothing to do.
    //
    // FROM THE FRONT ONLY (Q6, user 11-14: a back wall within range used to teach the place): a
    // sign is read within range of the spot it hangs at - the building's drawn front door - AND
    // from its outward side (the door face's normal). A lot with no drawn door falls back to its
    // door point, its outward side taken as away from the lot's middle.
    if (!hooks.known.all) {
      const known = hooks.known;
      const unread: { lot: number; x: number; z: number; nx: number; nz: number }[] = [];
      payload.layout.buildings.forEach((b, lot) => {
        if (known.has(lot)) return;
        const front = hooks.signFronts.get(lot);
        if (front) {
          unread.push({ lot, ...front });
          return;
        }
        const d = payload.doors[b.structure_id || `lot:${lot}`] ?? payload.doors[`lot:${lot}`];
        if (!d) return;
        const ox = d[0] - b.x, oz = d[1] - b.z;
        const ol = Math.hypot(ox, oz);
        // A door at the lot's very middle has no outward side to speak of: read from anywhere.
        unread.push({ lot, x: d[0], z: d[1], nx: ol > 1e-3 ? ox / ol : 0, nz: ol > 1e-3 ? oz / ol : 0 });
      });
      /** Within range of the sign AND before its face (a step's grace for the door's own depth). */
      const reads = (u: { x: number; z: number; nx: number; nz: number }, qx: number, qz: number): boolean =>
        Math.hypot(qx - u.x, qz - u.z) <= SIGN_READ_M
        && (qx - u.x) * u.nx + (qz - u.z) * u.nz >= -SIGN_FRONT_GRACE_M;
      let last = { x: player.anchor.x, z: player.anchor.z };
      let lastCheck = 0;
      /** Was the sign read anywhere along the stretch walked a -> b? Its closest point to the sign
       *  and the two ends are tried: the stretch is a quarter-second's walk, never long. */
      const segReads = (ax: number, az: number, bx: number, bz: number,
                        u: { x: number; z: number; nx: number; nz: number }): boolean => {
        const vx = bx - ax, vz = bz - az;
        const len2 = vx * vx + vz * vz;
        const t = len2 > 1e-6 ? Math.max(0, Math.min(1, ((u.x - ax) * vx + (u.z - az) * vz) / len2)) : 0;
        return reads(u, ax + vx * t, az + vz * t) || reads(u, bx, bz) || reads(u, ax, az);
      };
      const readSigns = (): void => {
        if (!unread.length || known.all) return;
        const now = performance.now();
        if (now - lastCheck < SIGN_READ_EVERY_MS) return;
        lastCheck = now;
        const ax = last.x, az = last.z, bx = player.anchor.x, bz = player.anchor.z;
        last = { x: bx, z: bz };
        // A jump this long is no walk (a re-stand after a pose sync): read
        // only where he now stands, not along a line he never walked.
        const jumped = Math.hypot(bx - ax, bz - az) > 40;
        const read: number[] = [];
        for (let i = unread.length - 1; i >= 0; i--) {
          const u = unread[i];
          const seen = jumped ? reads(u, bx, bz) : segReads(ax, az, bx, bz, u);
          if (seen || known.has(u.lot)) {
            if (!known.has(u.lot)) read.push(u.lot);
            unread.splice(i, 1);
          }
        }
        if (read.length) known.learn(read, 'sign');
      };
      readSigns();
      const signObs = scene.onBeforeRenderObservable.add(readSigns);
      scene.onDisposeObservable.addOnce(() => scene.onBeforeRenderObservable.remove(signObs));
    }

    // The street stirs when the clock does — never on a real-time timer.
    let lifeDebounce: number | undefined;
    const onTime = () => {
      if (document.body.classList.contains('map-overlay-open')) return;
      window.clearTimeout(lifeDebounce);
      lifeDebounce = window.setTimeout(() => {
        // The street LIVES ON around a conversation, exactly as the keep's room
        // does. Bailing here meant nothing outdoors could change while you were
        // talking — including the plate over the head of the person you had
        // just asked their name. That is the moment the name is learned, and
        // every parley turn advances the clock and fires this event, so indoors
        // the plate appears as the name is spoken and outdoors it waited for
        // the talk to end. Same law both sides of the door now.
        refreshLife();
      }, 150);
    };
    window.addEventListener('sovereign:time', onTime);
    // ...and when the idle pulse (core/idlePulse) says `refresh`:
    // a soul moved, spoke or took a pose while the clock stood still — the
    // same signal the keep's roster re-read rides. refreshLife belongs to this
    // closure, so the listener lives here and goes with the scene.
    const onRefreshLife = () => {
      if (document.body.classList.contains('map-overlay-open')) return;
      window.clearTimeout(lifeDebounce);
      lifeDebounce = window.setTimeout(() => refreshLife(), 150);
    };
    window.addEventListener('sovereign:refresh-life', onRefreshLife);
    // Escape-closing a parley (build()'s keyboard handler) ends it here too.
    const onParleyEnded = () => endEngagement();
    window.addEventListener('sovereign:parley-ended', onParleyEnded);
    scene.onDisposeObservable.add(() => {
      window.removeEventListener('sovereign:time', onTime);
      window.removeEventListener('sovereign:refresh-life', onRefreshLife);
      window.removeEventListener('sovereign:parley-ended', onParleyEnded);
      window.clearTimeout(lifeDebounce);
    });
    // THE STREET IS WALKED, NOT FLOWN (bug inbox 11-12: "Walk there" sent the
    // lord across Deepford at ~80 m/s — "long walks compress to ~5 real
    // seconds", from July, before anyone walked a town WITH him — billed the
    // whole hour up front, and left his sister trudging at the street's own
    // 1.6 m/s far behind). User 11-12: real pace, the clock running as he
    // goes, a Hasten button. So: the lord walks at the street's pace, the
    // interior's odometer (sim/WalkMeter) bills each 5 m as it is TAKEN, and
    // Hasten triples everyone's pace together — the hours cost the same.
    const hasteBtn = document.createElement('button');
    hasteBtn.className = 'walk-haste';
    hasteBtn.textContent = 'Hasten';
    hasteBtn.title = 'Walk faster. The hours it costs are the same.';
    hasteBtn.style.display = 'none';
    ctx.ui.root.appendChild(hasteBtn);
    let hastening = false;
    let strollEpoch = 0;
    /** (w2+3 review Neon C6 / Carbon C03) a stroll of his own choosing is under way (the walk
     *  meter's `own_walk`, the keep's ownFloorWalks): never a follow's, never a staging walk's. */
    let ownStrolling = false;
    /** His pace on this stroll, and his company's (the steer re-aims them at it). */
    const strollSpeed = (): number => (hastening ? TOWN_WALK * TOWN_HASTE : TOWN_WALK);
    hasteBtn.addEventListener('click', () => {
      hastening = true;
      hasteBtn.style.display = 'none';
      player.setRouteSpeed(strollSpeed());
      // his tails hurry at once (a partner on his arm keeps his stride by the lock)
      for (const p of lifeRows) if (p.following_you) lifeByCid.get(p.id)?.wisp.setRouteSpeed(strollSpeed());
    });
    const walkMeter = new WalkMeter({
      quantumM: 10,
      anchor: () => player.anchor,
      // Mid-walk reports carry metres only (at = null keeps the pin); the
      // end of a walk writes where he stands, under this town's ref.
      // (w2+3 review Neon C6 / Carbon C03) with the keep's body facts: a sit's station, a stand off
      // a seat, `keep_place` while he walks TO a placement, `own_walk` for a walk of his choosing -
      // and a hold his walk ended (the walk-off) said where he reads and both bodies let go at once
      post: (m, at, station, stand) => ctx.api.setPose(at?.x ?? null, at?.z ?? null, station, m,
                                       at ? payload.settlement.id : undefined,
                                       bodyHand.placeWalk(), !!stand, bodyHand.ownWalk()).then((r) => {
        if (r.pose_broken && !scene.isDisposed) {
          for (const d of r.deeds ?? []) {
            if (ctx.ui.dialogue.isOpen) ctx.ui.dialogue.addTurnDeed(d);
            else ctx.ui.pushEvent(d.text);
          }
          bodyHand.walkedOff(r.pose_broken);
          refreshLife();
        }
        return r;
      }),
      onMinutes: (r) => {
        ctx.ui.setClock(r.date, r.time);
        announceTimeAdvance({ date: r.date, time: r.time });
      },
      // Walking moved the world too — surface what happened out of sight.
      onEvents: (lines) => { for (const e of lines) ctx.ui.pushEvent(e); },
    });
    walkMeter.attach(scene);
    // THE LORD'S EARSHOT (PLAN_EARSHOT A4): the server hears his talk from where his pose
    // stands, so it is pinned on arrival (unless his pose already stands him here) and before
    // every talk request (BackendAPI.beforeTalk), follow mode included.
    if (pose) walkMeter.notePinned(px, pz);
    else void walkMeter.pin();
    const pinForTalk = (): Promise<void> => walkMeter.pin();
    ctx.api.beforeTalk = pinForTalk;
    scene.onDisposeObservable.add(() => {
      if (ctx.api.beforeTalk === pinForTalk) ctx.api.beforeTalk = null;
      walkMeter.detach();
      hasteBtn.remove();
    });

    let walkCamFollow = false;
    scene.onBeforeRenderObservable.add(() => {
      if (!walkCamFollow || !rig || rig.cinematicHold) return;
      if (!player.route?.length) { walkCamFollow = false; return; }
      rig.moveTo(new Vector3(player.anchor.x, groundAt(player.anchor.x, player.anchor.z), player.anchor.z));
    });
    scene.onPointerObservable.add((pi) => {
      if (walkCamFollow && pi.type === PointerEventTypes.POINTERMOVE && (pi.event as PointerEvent).buttons !== 0) walkCamFollow = false;
    });
    scene.onKeyboardObservable.add((k) => {
      if (document.body.classList.contains('map-overlay-open')) return;
      if (walkCamFollow && k.type === KeyboardEventTypes.KEYDOWN && /^(w|a|s|d|Home|Arrow(Up|Down|Left|Right))$/i.test(k.event.key)) walkCamFollow = false;
    });
    /** Stop the stroll in hand (a newer course, a hail close by): its company stops being
     *  re-paced, Hasten goes, and whoever awaited it hears it did not arrive. */
    const cancelStroll = (): void => {
      strollEpoch += 1;
      ownStrolling = false;
      walkCamFollow = false;
      hasteBtn.style.display = 'none';
      hastening = false;
    };
    /** (on-foot P3.10, G#31) A stall's counter buyAtStall opened, and the spot he stood to buy at. */
    let stallOpen: { sid: string; at: [number, number] } | null = null;
    const strollTo = (x: number, z: number, viaRoads = true, fromFollow = false): Promise<boolean> => {
      // Every user-commanded stroll (menus, buildings, parley walk-ins) runs
      // through here — setting your own course ends any tail you were on.
      if (!fromFollow) {
        followMode.stop('own course');
        emitTutorialAction('player_walk');
      }
      // (P3.10) the stall is the shop (memory: shops inside the shop only): walking off from it shuts its counter
      if (stallOpen && Math.hypot(x - stallOpen.at[0], z - stallOpen.at[1]) > 2) {
        if (ctx.ui.trade.openOn === stallOpen.sid) ctx.ui.trade.close();
        stallOpen = null;
      }
      // He gets up before he goes anywhere, on the book too (the keep's risePlayer, P2.2a.2):
      // off the bench or the ground, his place let go, the stand posted.
      engine.risePlayer();
      // (w2+3 review Neon C6 / Carbon C03) A WALK OF HIS OWN CHOOSING ENDS A PLACEMENT (the keep's
      // doMoveToFloorPoint): the server drops it when the pose post moves him, a round trip away,
      // and the placements steer would walk him straight back to it meanwhile
      const lp = lifePlayer?.pose;
      if (!fromFollow && lp) {
        if (lp.place || lp.place_to) {
          engine.pair.playerWalkedOff = `${lp.place_to}|${lp.place}`;
          lp.place = null;
          lp.place_to = null;
          lp.place_lying = false;
        }
        lp.facing = null;
        lp.facing_to = null;
      }
      const barred: { at?: { x: number; z: number } } = {};
      const path = dryRoute(player.anchor.x, player.anchor.z, x, z, viaRoads, barred, true);
      if (barred.at) {
        // (S2 review B1) the gates shut: he walks up to the wall on his own side and no farther
        [x, z] = [barred.at.x, barred.at.z];
        if (!fromFollow) ctx.ui.pushEvent('(The gates are shut and barred for the siege: there is no way through the wall here.)');
        else if (followMode.stop('barred')) {
          // (final review) the mark went through a shut wall: the follow ends there, once, never a pacing loop
          ctx.ui.pushEvent('(The gates are shut and barred for the siege: you cannot follow through the wall.)');
        }
      }
      const waypoints = (path ?? []).map((p) => new Vector3(p.x, groundAt(p.x, p.z) + 1.2, p.z));
      let walked = 0;
      let prevX = player.anchor.x;
      let prevZ = player.anchor.z;
      for (const p of [...(path ?? []), { x, z }]) {
        walked += Math.hypot(p.x - prevX, p.z - prevZ);
        prevX = p.x;
        prevZ = p.z;
      }
      const epoch = ++strollEpoch;
      ownStrolling = !fromFollow;
      hastening = false;
      hasteBtn.style.display = walked > TOWN_HASTE_OFFER_M ? '' : 'none';
      const walk = player.walkTo(new Vector3(x, groundAt(x, z) + 1.2, z), { speed: strollSpeed(), waypoints });
      // HIS COMPANY WALKS WITH HIM: the companion steer (sim/companionSteer, below) keeps
      // his tails at his heel and a partner on his arm or in his hand locked at his side,
      // every frame he walks - never a fixed spot sent once at the start.
      // Smoothly track the lord as he walks instead of jumping the camera straight to dest.
      walkCamFollow = !fromFollow;
      return walk.then(async () => {
        // (diff review 11-12) a newer course owns the feet: whoever awaited THIS
        // walk ("Enter", a hail) must not act as if he had arrived.
        if (epoch !== strollEpoch) return false;
        walkCamFollow = false;
        hasteBtn.style.display = 'none';
        hastening = false;
        // (w2+3 review Neon C7 / Carbon C15) a walk that took his feet over (a bench's Sit, a
        // fight's square-up, a placement: the engine's own walkTo, which settles this promise
        // without a newer stroll) is no arrival: whoever awaited THIS walk (Enter, a stall) holds
        if (player.route?.length || Math.hypot(player.anchor.x - x, player.anchor.z - z) > 1) {
          ownStrolling = false;
          return false;
        }
        emitStreetPresence(false);           // he stopped: who hears him here (R7)
        await walkMeter.finish();            // bills the last metres, pins him here
        if (epoch === strollEpoch) ownStrolling = false;
        return !barred.at;                   // (stopped at the wall: whoever awaited it did not arrive)
      });
    };

    // HIS COMPANY WALKS WITH HIM, AS IN THE KEEP (on-foot P1.4a; user 12-02: his wife on his
    // arm walked locked at his side indoors and trailed 1.6 m behind out here, hand-in-hand
    // partners scattered). The keep's own steer (sim/companionSteer): his tails at his heel,
    // a partner on his arm or in his hand locked at his side and in single file where it is
    // too narrow for two (an alley, a gate's passage, a bridge deck: a side spot on a
    // building, a wall, a prop or the water), NPC pairs arm in arm or hand in hand abreast.
    // The street lends its ground: the dry route, the ground's height, its clear-ground test.
    const COMPANY_GAP = 1.4;   // the keep's FOLLOW_GAP: a tail's place at his heel
    const NO_NARROWS: readonly { x: number; z: number }[] = [];
    const clearGround = (x: number, z: number): boolean =>
      !(hooks.blockedAt?.(x, z) ?? false) && !wetAt(x, z) && clearAt(x, z) && !propSolid(x, z);
    const onStallFrame = (x: number, z: number): boolean =>
      stalls.some((st) => {
        const [lx, lz] = stallLocal(st, x, z);
        return Math.abs(lx) < 1.2 && lz > -0.95 && lz < 0.95;
      });
    const sideOpen = (x: number, z: number): boolean =>
      !(hooks.blockedAt?.(x, z) ?? false) && !wetAt(x, z) && !propSolid(x, z) && !onStallFrame(x, z);
    const companions = createCompanionSteer<LifePerson>({
      rows: () => (lifePainted ? lifeRows : null),
      lord: () => ({ id: lifePlayer?.id ?? 'player', pose_with: lifePlayer?.pose_with ?? null }),
      lordBody: () => player,
      body: (cid) => lifeByCid.get(cid)?.wisp ?? null,
      eachBody: (fn) => {
        for (const e of lifeByCid.values()) fn(e.wisp);
      },
      paused: () => false,
      walkInFlight: () => false,
      storeyY: () => 0,
      // (w2+3 review Carbon C03) a soul a wheel placement keeps (steerPlacements) is not a tail to walk off it
      placed: (n) => !!streetEngine?.pair.livePlacementFor(n.id, n.pose ?? undefined),
      tailWalk: (cid, w, to, speed, routed) => {
        const end = new Vector3(to.x, groundAt(to.x, to.z) + 1.1, to.z);
        const path = routed ? dryRoute(w.anchor.x, w.anchor.z, end.x, end.z, false) : null;
        const waypoints = (path ?? []).map((q) => new Vector3(q.x, groundAt(q.x, q.z) + 1.1, q.z));
        if (facingHeld.delete(cid)) w.clearFace();
        void w.walkTo(end, { speed, waypoints });
        if (routed) roundLater(w);
      },
      pace: () => strollSpeed(),
      followPace: () => strollSpeed(),
      followGap: () => COMPANY_GAP,
      // the street has no doorways on his road: the side-spot test finds its narrows
      narrows: () => NO_NARROWS,
      sideBlocked: (spot) => !sideOpen(spot.x, spot.z),
      strideOpen: (_from, to) => sideOpen(to.x, to.z),
      // (P2.2a.2: the street's posture is the BOOK's now, as the keep's: taken by the hand from
      // a bench or the ground, she rises on the book (engine.riseNpc), her place let go - never
      // folded back while she walks with him: applyLife leaves her be)
      riseFor: (cid, w) => {
        if (streetSpots.heldBy(cid) || poseFamily(w.postureState.kind) !== 'stand') bodyHand.rise(cid);
      },
      groundY: (x, z) => groundAt(x, z) + 1.1,
      // (P2.2a.2) the held-pose steer runs out here now (pairEngine.steerHeldPoses walks his hand
      // partner over, as in the keep): the lock's own walk-over would be a second walker
      handWalkOver: false,
      // (w2+3 review Neon C25 / Carbon C03) as the keep's: the hand-in-hand walk's heading latched for
      // the stand that follows it, and his own posture the hold's while they walk
      latchHand: (cid, yaw, mx, mz) => {
        const pe = streetEngine?.pair;
        pe?.handYaw.set(pe.heldPairKey('hold_hands', 'player', cid), { yaw, mx, mz });
      },
      lordHandhold: () => { if (streetEngine) streetEngine.playerPosture = 'handhold'; },
    });
    // THE FIGHT AND THE DEAD, AS IN THE KEEP (on-foot P2.2b, S3.1 / S3.2 / S3.3 / S3.6): the
    // keep's own fight staging (core/fightStaging), corpse layer (sim/corpseLayer) and the app's
    // forced rest (core/forcedRest); the street lends its bodies, its ground and its talk door.
    // Street heights (R-W2 #4): the lord's anchor floats at ground + 1.2, a soul's at + 1.1.
    /** The name the street shows (an unmet soul by her descriptor): the strip's and the dead's. */
    const stripName = (cid: string): string | null => lastLife.get(cid)?.name ?? lastLife.get(cid)?.descriptor ?? null;
    /** Where a standing body's anchor floats over the street (a bind key 'player' or the lord's
     *  own id: + 1.2; a soul: + 1.1) - the fight's squaring-up and the body engine's every
     *  standing place read this one rule (BodyHost.anchorOffset). */
    const streetAnchorOffset = (key: string): number =>
      (key === 'player' || key === (lifePlayer?.id ?? hud?.player?.id) ? 1.2 : 1.1);
    const fight = createFightStaging({
      api: ctx.api,
      ui: ctx.ui,
      playerId: () => lifePlayer?.id ?? hud?.player?.id ?? null,
      playerBody: () => player,
      body: (cid) => lifeByCid.get(cid)?.wisp ?? null,
      nameOf: (cid) => stripName(cid),
      // the street's body engine (built below, beside the bodies' host; read when called): a
      // fighter rises on the book, his bench place let go
      engine: {
        risePlayer: () => engine.risePlayer(),
        riseNpc: (cid) => engine.riseNpc(cid),
        get playerPosture() { return engine.playerPosture; },
      },
      get spots() { return streetSpots; },
      floorY: (x, z) => groundAt(x, z),
      anchorOffset: (cid) => streetAnchorOffset(cid),
      drawLooks: (at, strength, exclude) => streetBodyHost.drawLooks(at, strength, exclude),
      refresh: () => fetchLife(),
      // guard 1: the server opened the talk after the fight - no second hail
      openTalk: (npc) => engage(npc, undefined, 'approach', { inParley: true }),
      walkEpoch: () => strollEpoch,
      walkIsCurrent: (token) => token === strollEpoch,
      disposed: () => scene.isDisposed,
    });
    const corpses = createCorpseLayer({
      api: ctx.api,
      ui: ctx.ui,
      scene,
      make: (id, color, scale, opts) => kit.make(id, color, scale, opts),
      nameOf: (cid) => stripName(cid),
      floorY: (x, z) => groundAt(x, z),
      corpseFloat: 1.1,
      forgetFighter: (cid) => fight.forget(cid),
      // A soul who fell before him keeps the body that fell: out of the living (a pawn, or a far
      // figure, who simply goes) before the read's departed walk could stroll it off to a door.
      takeLive: (cid) => {
        if (farFolk?.has(cid)) {
          farRoutes.delete(cid);
          farFolk.remove(cid);
        }
        // (w2+3 review Neon C23 / Carbon C13) the place she held goes with her, as the keep's takeLive
        streetSpots.release(cid);
        const e = lifeByCid.get(cid);
        if (!e) return null;
        lifeByCid.delete(cid);
        facingHeld.delete(cid);
        e.label?.dispose();
        return e.wisp;
      },
      refresh: () => fetchLife(),
    });
    /** One /life read's ground for its bodies: the server's own x/z first (P2.1a); a body it
     *  placed nowhere lies at a fixed spot of its own near the middle, on clear ground. */
    const corpsePlace = (): CorpsePlace => ({
      level: 0,
      onShow: true,
      taken: [],
      floorSpot: (_taken, seed) => {
        const a = (seed % 628) / 100;
        const r = 4 + (seed % 7);
        const [x, z] = stepClear(`body:${seed}`, size / 2 + r * Math.cos(a), size / 2 + r * Math.sin(a));
        return new Vector3(x, 0, z);
      },
    });
    let graveMeshes: Mesh[] = [], lastGraveKey = '', lastLifeGraves: GraveEntry[] = [], graveMat: StandardMaterial | null = null;
    const syncChurchyardGraves = (graves: readonly GraveEntry[]): void => {
      lastLifeGraves = [...graves];
      const key = graves.map((g) => `${g.cid}:${g.x ?? ''},${g.z ?? ''}`).join('|');
      if (key === lastGraveKey) return;
      lastGraveKey = key;
      for (const m of graveMeshes) m.dispose();
      graveMeshes = [];
      if (!graves.length || scene.isDisposed) return;
      if (!graveMat) { graveMat = new StandardMaterial('churchyardGraveMat', scene); graveMat.diffuseColor = Color3.FromHexString('#8F8776'); graveMat.specularColor = Color3.Black(); }
      const ch = payload.layout.buildings.find((b) => /church|chapel|cathedral/i.test(b.name));
      const bx = ch ? ch.x + (ch.w * 0.5 + 2.8) : size * 0.5 + 8, bz = ch ? ch.z - ch.l * 0.35 : size * 0.5 + 6;
      graves.slice(0, 24).forEach((g, idx) => {
        const gx = typeof g.x === 'number' ? g.x : bx + (idx % 4) * 1.55, gz = typeof g.z === 'number' ? g.z : bz + Math.floor(idx / 4) * 1.9;
        const stone = MeshBuilder.CreateBox(`grave:${g.cid}`, { width: 0.56, height: 0.92, depth: 0.16 }, scene);
        stone.position.set(gx, groundAt(gx, gz) + 0.46, gz); stone.material = graveMat; stone.isPickable = true;
        stone.metadata = { grave: { cid: g.cid, name: g.name } }; graveMeshes.push(stone);
      });
    };
    scene.onDisposeObservable.add(() => { for (const m of graveMeshes) m.dispose(); graveMeshes = []; graveMat?.dispose(); graveMat = null; closeGravePopover(); });
    ctx.ui.fight.nameOf = stripName;
    // (w2+3 review Neon C22 / Carbon C18) the collapse's night is slept with the street's pulse held
    // (StreetPresence.paused), as the keep holds its own while he sleeps
    let collapsed = false;
    const unhookForcedRest = setForcedRestHooks({
      wakeToAmbush: (f, events) => fight.wakeToAmbush(f, events),
      flushPendingRefresh: () => refreshLife(),
      paused: (on) => { collapsed = on; },
    });
    scene.onDisposeObservable.add(() => {
      fight.dispose();
      corpses.clear();
      // (w2+3 review Neon C23) a body searched here is not searched from the next place (the keep's dispose)
      if (ctx.ui.bodySearch.isOpen) ctx.ui.bodySearch.close();
      unhookForcedRest();
      if (ctx.ui.fight.nameOf === stripName) ctx.ui.fight.nameOf = null;
    });
    // THE LED WALK, AS IN THE KEEP (on-foot P1.4b, swarm S1.4): a lead out here deadlocked -
    // the server's one-mover carry rule waits for the client to walk the party, and nothing on
    // the street walked it. The keep's own led walk (sim/ledWalk): the leader walks to the
    // door, the lord on his footsteps; the street lends its bodies, its stroll epoch and its
    // ground. followBusy holds the street's own follow steer off while a lead is driven.
    let followBusy = false;
    const led = createLedWalk({
      lordBody: () => player,
      body: (cid) => lifeByCid.get(cid)?.wisp ?? null,
      paused: () => false,
      walkIsCurrent: (token) => token === strollEpoch,
      walkSpeed: () => strollSpeed(),
      storeyY: () => 0,
      holdsLordsArm: (cid) => companions.holdsLordsArm(cid),
      setWalkInFlight: () => undefined,   // the street's lord is never re-placed by /life
      setFollowBusy: (on) => {
        followBusy = on;
      },
      lordY: (x, z) => groundAt(x, z) + 1.2,
      // a solo lord (his guide on his arm, lost or stalled) keeps to the roads (w1 review U3)
      soloWay: (from, to) => (dryRoute(from.x, from.z, to.x, to.z, true) ?? [])
        .map((q) => new Vector3(q.x, groundAt(q.x, q.z) + 1.2, q.z)),
    });
    scene.onBeforeRenderObservable.add(led.steer);
    // A led walk ends the instant its lead does (the keep's onFollowLedEnd); a lead just taken
    // up is read at once, not at the next life poll (the keep's onFollowArmed).
    const onFollowStreet = (e: Event): void => {
      const target = (e as CustomEvent<{ target: FollowTarget | null }>).detail?.target;
      led.followChanged(target);
      if (target && !scene.isDisposed) refreshLife();
    };
    window.addEventListener('sovereign:follow', onFollowStreet);
    scene.onDisposeObservable.add(() => window.removeEventListener('sovereign:follow', onFollowStreet));
    /** A soul the companion steer walks (his tail or partner; an NPC's tail whose mark is a
     *  pawn here; half of an NPC pair walking hand in hand), or the guide a led walk owns:
     *  /life never re-walks her. */
    const walksWithHim = (p: LifePerson): boolean =>
      p.following_you === true || companions.lordHandPartners().includes(p.id)
      || (!!p.following_cid && lifeByCid.has(p.following_cid)) || companions.npcHandWalking(p.id)
      || p.id === led.leaderCid();
    // The keep's frame order: the lock FIRST (before the wisps' own update, so the stride and
    // the grounding land on the spot it chose this frame), then the tails, then the hand rig.
    scene.onBeforeRenderObservable.add(companions.steerHoldLock, -1, true);
    scene.onBeforeRenderObservable.add(companions.steerNpcTails);
    scene.onBeforeRenderObservable.add(companions.steerHoldSides);
    // ...and a hold is ONE body to the walkers' avoidance: the lord and each partner the lock
    // holds share his tag, a held pair theirs - or the push apart bends his road off the arm he
    // holds and parts two hands. That is the body engine's bind-shape steer (pairEngine
    // steerBindShapes, registered with the engine below in the keep's frame order), which sets
    // the same tags from the same lock and the book's pairs, and stands a let-go hand down
    // (standDownHeld) when its hold leaves the book; the street's own copy of it is folded in.

    // THE STREET MOUNTS THE BODY ENGINE (on-foot P2.2a.2; ONE system: sim/bodyEngine and
    // sim/pairEngine, the keep's own applier, pair churn, held steers and act staging). The street
    // lends its ground: one storey (level 0), its settlement the one "room", open air; its benches
    // the ledger's places; no doors, pallets or lights (absent = no-op). Every member is read when
    // called, never when this adapter is made.
    const streetRoom = { id: payload.settlement.id, name: payload.settlement.name, z_level: 0 };
    // A stepped-off place stands only where a body can (SpotManager's G#40 pull-back).
    streetSpots.setGround({ delta: (x, z) => groundAt(x, z), outdoor: () => true, standable: (_r, x, z) => clearGround(x, z) });
    streetSpots.setClearance((x, z) => clearGround(x, z));
    /** Open street: no building, no water (the one "room"; props and stalls are nearestFree's). */
    const openGround = (x: number, z: number): boolean => !(hooks.blockedAt?.(x, z) ?? false) && !wetAt(x, z);
    const streetNav: BodyNav = {
      // the companion steer's own clear-ground test, searched out round the point
      nearestFree: (pos, maxR = 4) => {
        if (clearGround(pos.x, pos.z)) return pos;
        const lift = pos.y - groundAt(pos.x, pos.z);
        for (let r = 0.4; r <= maxR + 1e-6; r += 0.4) {
          for (let k = 0; k < 12; k++) {
            const x = pos.x + r * Math.cos((k * Math.PI) / 6);
            const z = pos.z + r * Math.sin((k * Math.PI) / 6);
            if (clearGround(x, z)) return new Vector3(x, groundAt(x, z) + lift, z);
          }
        }
        return null;
      },
      refine: (from, targets) => {
        const out: Vector3[] = [];
        let at = from;
        // (w2+3 review Neon C7) HIS walk is mended round the boards at once, at his own float, as
        // strollTo's; a soul's is mended by roundLater (groundBareWalks' amble), a few a frame
        const lord = from === player.anchor;
        for (const t of targets) {
          for (const q of dryRoute(at.x, at.z, t.x, t.z, false, undefined, lord) ?? []) {
            out.push(new Vector3(q.x, groundAt(q.x, q.z) + (lord ? 1.2 : 1.1), q.z));
          }
          out.push(t);
          at = t;
        }
        return out;
      },
      // NEVER null on open street (heldWalkTo's swung place is searched only "in the partner's own
      // room": null there walked a held pair into a stall - the boots-left-behind bug, outdoors)
      roomIdAt: (pos) => (openGround(pos.x, pos.z) ? streetRoom.id : null),
      // stepClear's slide: the step in never carries a body into a prop
      slide: (from, to) => (clearGround(to.x, to.z) ? to
        : clearGround(to.x, from.z) ? new Vector3(to.x, to.y, from.z)
          : clearGround(from.x, to.z) ? new Vector3(from.x, to.y, to.z) : from),
    };
    const streetRoster = {
      get npcs() { return lifeRows; },
      get player() { return lifePlayer; },
      player_room: streetRoom.id,
    } as unknown as BodyRoster;
    const lookTimers = new Set<number>();
    const boutTimers = new Set<number>();
    const streetBodyHost: BodyHost = {
      get api() { return ctx.api; },
      get ui() { return ctx.ui; },
      // (w2+3 review Neon C15) a street gone has no roster: a drift heal or a bout landing after it reads none
      get roster() { return lifePainted && lifePlayer?.id && !scene.isDisposed ? streetRoster : null; },
      get playerWisp() { return player; },
      get liveByCid() { return lifeByCid; },
      get spots() { return streetSpots; },
      get nav() { return streetNav; },
      floorY: (x, z) => groundAt(x, z) + justiceLift(x, z), // (P2.4) the stocks' plank under a prisoner
      // the street's figures float higher than the keep's (+ 1.1 a soul, + 1.2 the lord): every
      // place the engine stands a body at (a seat's foot, an approach, his floor spot) and every
      // floor it reads back under a lying body (the anchor less this) agree with them
      anchorOffset: (key) => streetAnchorOffset(key),
      roomOf: (id) => (id === streetRoom.id ? streetRoom : undefined),
      floorRoomAt: () => ({ ...streetRoom, openAir: true }),
      currentLevel: 0,
      showClickMarker: (pos) => showClickMarker(scene, pos),
      onFrame: (fn) => {
        const o = scene.onBeforeRenderObservable.add(fn);
        return () => { scene.onBeforeRenderObservable.remove(o); };
      },
      cameraEye: () => scene.activeCamera?.position ?? null,
      get walkMeter() { return walkMeter; },
      claimWalk: () => { cancelStroll(); return strollEpoch; },
      walkIsCurrent: (token) => token === strollEpoch,
      stopWalking: () => {
        const walking = !!player.route?.length;
        cancelStroll();
        if (walking) player.endRoute({ inPlace: true });
        return walking;
      },
      walkInFlight: false,   // (as the companion adapter: the street's lord is never re-placed by /life)
      armWalk: (placeId, placeName, label, point) => streetGate.arm(placeId, placeName, label, point),
      walkThenAct: (_roomId, stand, fire, opts) => {
        const there = (tol: number): boolean => Math.hypot(player.anchor.x - stand.x, player.anchor.z - stand.z) <= tol;
        const go = (): void => {
          if (opts?.face) player.face(opts.face);
          fire();
        };
        if (there(0.35)) {
          if (poseFamily(engine.playerPosture) !== 'stand' || streetSpots.heldBy('player')) engine.risePlayer({ stepOff: true });
          go();
          return;
        }
        void strollTo(stand.x, stand.z, false).then((ok) => { if (ok && there(0.45)) go(); });
      },
      walkSpeed: () => strollSpeed(),
      get companions() { return companions; },
      holdLockOwns: (cid) => companions.holdLockOwns(cid),
      // heads turn to a blow or a kiss: the nearest standing souls glance, each a beat after the last
      drawLooks: (at, strength, exclude = []) => {
        const dist = (e: LifeEntry): number => Vector3.Distance(e.wisp.anchor, at);
        [...lifeByCid].filter(([cid, e]) => !exclude.includes(cid) && !e.wisp.route?.length
            && poseFamily(e.wisp.pose) !== 'rest' && !lastLife.get(cid)?.pose_with
            && dist(e) >= 0.5 && dist(e) <= (strength === 'room' ? 14 : 7))
          .sort(([, a], [, b]) => dist(a) - dist(b))
          .slice(0, strength === 'room' ? 8 : 3)
          .forEach(([, e], i) => {
            const t = window.setTimeout(() => {
              lookTimers.delete(t);
              if (!e.wisp.core.isDisposed() && !e.wisp.route?.length) e.wisp.glance(at.clone(), 2600 + Math.random() * 1800);
            }, 80 + i * 110 + Math.random() * 260);
            lookTimers.add(t);
          });
      },
      postureDiffers,
      courtesyHolding: () => false,
      courtesyHoldUntil: new Map<string, number>(),
      // the fight's own record of who it holds down (core/fightStaging, read live): a /life read's
      // reconcileBook and bodySettle never stand a downed fighter up mid-fight
      get fightDown() { return fight.fightDown; },
      departing: new Set<string>(),
      spotlightMode: false,
      present: true,
      placeName: () => payload.settlement.name,
      refresh: () => fetchLife().then(() => (scene.isDisposed ? null : streetRoster)),
      focusPlayer: (p) => rig?.moveTo(new Vector3(p.x, groundAt(p.x, p.z), p.z)),
      // the bout (engine.stageBout): its beats on the street's own timers, cleared when the
      // street goes; her word after it only into the talk she is still in
      // (w2+3 review Neon C15 / Carbon C22) never scheduled once the street is gone; one the street's
      // going cancels lets go of the talk's floor the bout held (only a bout holds it), or the next
      // place's talk would sit mute for up to 9 s
      boutTimer: (fn, ms) => {
        if (scene.isDisposed) return;
        const t = window.setTimeout(() => {
          lookTimers.delete(t);
          boutTimers.delete(t);
          fn();
        }, ms);
        lookTimers.add(t);
        boutTimers.add(t);
      },
      inTalk: (cid) => ctx.ui.dialogue.hasMember(cid),
      disposed: () => scene.isDisposed,
      // (w2+3 review Carbon C26) the street's names: a soul's pawn carries lifeNpc (never the keep's
      // liveNpc), and /life's player block carries no name (w1 review U6)
      nameOf: (cid) => stripName(cid),
      playerName: () => hooks.playerName?.() ?? null,
    };
    const engine = createBodyEngine(streetBodyHost);
    streetEngine = engine;
    bodyHand.seq = () => engine.poseSeqN;
    // (w2+3 review Carbon C11) a bench place the book holds her to waits for the benches to stand (the
    // street's /furniture, in flight at load): reconciled before them, she found no bench, stood and
    // stepped off it - and the walk then shut out the read that came after the benches
    bodyHand.reconcile = (p, seq) => {
      const book = bookOf(p);
      if (book?.station_id && !benchesReady) return;
      engine.pair.reconcileBook(p.id, book, p.pose_with, seq);
    };
    bodyHand.rise = (cid) => engine.riseNpc(cid);
    bodyHand.placeWalk = () => engine.placeWalks() > 0;
    bodyHand.ownWalk = () => engine.ownFloorWalks() > 0 || ownStrolling;
    bodyHand.walkedOff = (pb) => engine.pair.poseBroken(pb);
    // The keep's frame order: after the companion steers, the held poses, the bind shapes, the
    // placements, the lying facing.
    scene.onBeforeRenderObservable.add(engine.pair.steerHeldPoses);
    scene.onBeforeRenderObservable.add(engine.pair.steerBindShapes);
    scene.onBeforeRenderObservable.add(engine.pair.steerPlacements);
    scene.onBeforeRenderObservable.add(engine.pair.steerLyingFacing);
    // An act's bind (/api/act, a talk's early `act` event) moves the partner at once, as indoors.
    const actBodyHook = engine.pair.actBodyHook;
    setActBodyHook(actBodyHook);

    // THE STREET'S BENCHES ARE FURNITURE (S3.8): the benches the life layer stood are minted as
    // the settlement's AssetPoints once per load (the server's book can then seat a soul on one,
    // slot and all), laid on the ledger and given the keep's click boxes (sim/stationPicks; the
    // menu on them is P2.3's). The street bench's own bounds (settlementLife's P.benchGeo(1.7)).
    const BENCH_PICK = { cx: 0, cz: 0, hw: 0.85, hl: 0.15, minY: 0, maxY: 0.46 };
    const benchAssets = new Map<string, BuildingAsset>();
    const benchPicks = createStationPicks({
      scene,
      pickBounds: () => BENCH_PICK,
      assetById: (id) => benchAssets.get(id),
      drawnKeyOf: () => 'bench',
      currentLevel: () => 0,
    });
    benchesReady = hooks.benches.length === 0;
    if (!benchesReady) {
      void ctx.api.settlementFurniture(payload.settlement.id, hooks.benches.map((b) => ({ ...b, kind: 'bench' as const })))
        .then((r) => {
          if (scene.isDisposed || !r?.ok) return;
          const fresh = r.assets.filter((a) => /bench/i.test(a.name) && !benchAssets.has(a.id))
            .map((a) => ({ ...a, room_id: streetRoom.id, z_level: 0 }));
          for (const a of fresh) benchAssets.set(a.id, a);
          const before = streetSpots.all.length;
          streetSpots.addFromAssets(fresh, () => 0);
          benchPicks.build(streetSpots.all.slice(before));
        })
        .catch(() => undefined)   // no benches to sit on: the street stands as it did
        .finally(() => {
          benchesReady = true;
          if (scene.isDisposed) return;
          resumeLord();
          refreshLife();   // the book's bench places, claimable now
        });
    }
    scene.onDisposeObservable.add(() => {
      setActBodyHook(null, actBodyHook);
      for (const t of lookTimers) window.clearTimeout(t);
      if (boutTimers.size) holdParleyFloor(0);
      benchPicks.dispose();
    });

    // HIS POSTURE ON RELOAD (the keep's resumePlayerSpot): once, on the first read that can say
    // it - on the bench place the book holds him to (once the benches stand), else folded on the
    // ground where his pose store stood him (the hud pose: px/pz). Geometry only: the book is
    // the server's already.
    let lordResumed = false;
    const resumeLord = (): void => {
      const bound = lifePlayer?.pose;
      if (lordResumed || !lifePlayer || (bound?.station_id && !benchesReady)) return;
      lordResumed = true;
      // (w2+3 review Neon C5 / Carbon C12) a hold he was in (a bench lap, a kiss, lying beside her
      // on the green) is no reason to stand him: as the keep's resume, only a bind shape riding on
      // a body (`on`) is the shape steer's; a held pose's partner rig is the steers' each frame
      if (!bound || bound.on) return;
      // a kneel's hands (prayer, homage) as the book says, as the keep's applier sets them
      player.setKneelManner(bound.manner);
      const st = bound.station_id ? engine.bodyClaim('player', bound) : null;
      if (st) {
        // the station's own geometry (a kneel AT a bench is on the ground beside it, never in it)
        const g = engine.stationGeometry(st, bound, groundAt(st.pos.x, st.pos.z));
        player.setAnchor(new Vector3(g.pos.x, groundAt(g.pos.x, g.pos.z) + 1.2, g.pos.z));
        engine.bodySettle('player', player, g.kind, g.contact);
        return;
      }
      const fk = !bound.floor_ref || groundIds.has(bound.floor_ref) ? engine.floorKindOf(bound) : null;
      if (fk) engine.bodySettle('player', player, fk, { surfaceY: groundAt(player.anchor.x, player.anchor.z) });
    };

    // THE STREET KNOWS ITS LORD (user 11-12; Living Towns §6 promised it and
    // it was never built): a townsman who takes him for the lord
    // (/life's sees_lord — his clothes, his train, known by sight; never in
    // plain clothes) turns to him and bows as he passes close. Standing folk
    // only (a seated, kneeling or engaged soul is left be), each at most once
    // in a while, so a walk down the high street ripples rather than flickers.
    const BOW_RANGE_M = 6;
    const BOW_AGAIN_MS = 120_000;
    const bowedAt = new Map<string, number>();
    let bowClock = 0;
    scene.onBeforeRenderObservable.add(() => {
      bowClock += scene.getEngine().getDeltaTime();
      if (bowClock < 400) return;
      bowClock = 0;
      const now = performance.now();
      for (const [cid, entry] of lifeByCid) {
        const p = lastLife.get(cid);
        if (!p?.sees_lord || p.held || isFolded(p) || p.following_you || p.leading_you || engagedIds.has(cid)
            || walksWithHim(p)) continue;
        if (now - (bowedAt.get(cid) ?? -Infinity) < BOW_AGAIN_MS) continue;
        if (Vector3.Distance(entry.wisp.anchor, player.anchor) > BOW_RANGE_M) continue;
        bowedAt.set(cid, now);
        entry.wisp.face(player.anchor);
        entry.wisp.playEmote(p.pronoun === 'her' ? 'curtsy' : 'bow');
      }
    });

    // THE REEVE COMES OUT TO MEET HIM (W7; live smoke 11-12: the street had no
    // walk-up at all — the head stood beside the lord and never spoke first).
    // When the head who came out today is drawn on this street and the lord is
    // in no talk, the talk opens with him and he speaks FIRST, as a real turn of
    // it (PLAN_opener N1, user 11-30: no pre-written line): the server opens the
    // welcome's talk (/api/arrivals/town_hall/open - a street never reads
    // /api/room), then his first word is asked, the pen held on the hourglass.
    // Once per head per visit to this street.
    const welcomed = new Set<string>();
    let welcomeBusy = false;
    const welcomeTimer = window.setInterval(() => {
      if (welcomeBusy || ctx.ui.dialogue.isOpen) return;
      welcomeBusy = true;
      void ctx.api.townHallOffer()
        .then((r) => {
          const o = r.offer;
          if (!o || o.settlement_id !== payload.settlement.id || welcomed.has(o.head)) return;
          // the head who came out is a near pawn wherever he stands (Towns M1)
          if (welcomeHeadId !== o.head) {
            welcomeHeadId = o.head;
            if (!lifeByCid.has(o.head) && lastLife.has(o.head)) resplit();
          }
          // Only a welcome still waiting to be spoken walks him over: a spent one
          // never brings him to a mute reeve on the next street visit (N3/C3).
          if (!o.welcome_pending || !lifeByCid.has(o.head) || ctx.ui.dialogue.isOpen) return;
          welcomed.add(o.head);
          const nm = lastLife.get(o.head)?.name ?? 'The reeve';
          engage({ id: o.head, name: nm }, () => {
            void (async () => {
              // The pen waits from the moment the box is up (item 7).
              ctx.ui.dialogue.setBusy(true);
              let opened = false;
              try {
                opened = !!(await ctx.api.townWelcomeOpen(o.head)).opener_turn;
              } catch { /* no welcome to open: the talk is his to begin */ }
              // The box may be another's by now (he shut the reeve's and turned to
              // someone else while this was out): its pen and its talk are not ours
              // to touch (review N9/C10).
              if (!ctx.ui.dialogue.isOpen || !ctx.ui.dialogue.hasMember(o.head)) return;
              if (!opened) {
                ctx.ui.dialogue.setBusy(false);
                return;
              }
              await openerInActiveParley(o.head);
            })();
          });
        })
        .catch(() => undefined)
        .finally(() => { welcomeBusy = false; });
    }, 4000);
    scene.onDisposeObservable.add(() => window.clearInterval(welcomeTimer));

    // Lend the base build's building menu your legs: "Walk to the door" and
    // "Enter" only exist while you truly stand in these streets. (In a talk they arm the walk
    // chip instead: streetGate, below.)
    hooks.presence = {
      strollTo, distTo: (x, z) => Math.hypot(player.anchor.x - x, player.anchor.z - z),
      settleWalk: () => walkMeter.settle(), hear: (h) => hearStreet(h),
      // (w2+3 review Neon C4) a held body is the sentence's, never the book's (presence_payload
      // apply_truths): the drift detector, which reads the book, is not asked about it
      bodySnapshot: () => {
        const snap = engine.bodySnapshot();
        if (snap) for (const p of lifeRows) if (p.held) delete snap[p.id];
        return snap;
      },
      onDrift: engine.healDrift,
      paused: () => collapsed && !scene.isDisposed,
      armWalk: (placeId, placeName, label, point, then) => {
        if (!ctx.ui.dialogue.inLiveParley) return false;
        streetGate.arm(placeId, placeName, label, point, then);
        return true;
      },
    };
    // THE FOLIO'S PLACES OUT OF DOORS (on-foot P1.4c, R15): its Walk to... lists the buildings he
    // can walk to and go in at, a command's go the raised ones (core/streetPlaces) - the keep's
    // folioHere is its rooms. Only while he stands here; the next tier's own folio replaces it.
    const placesOpts = (withLots: boolean) => ({
      known: (lot: number) => hooks.known.has(lot), noDoor: NO_DOOR_PLOT_STATES, withLots,
      called: (slot: LayoutBuilding) => slotCalled(slot),
    });
    const folioStreet = {
      places: () => streetPlaces(payload, placesOpts(false)),
      // ...and the ground this scene draws (its castle, its town, an estate's hamlet: U5)
      walkPlaces: () => [...streetPlaces(payload, placesOpts(true)), ...groundPlaces()],
    };
    // THE KEEP'S OWN ACTIONS OUT OF DOORS (on-foot P2.3, S5.1 / S3.7 / S5.2): a soul's card and its
    // gesture wheel (the combat ring, the red hand, the orders), the self wheel, a bench's place
    // verbs and its wheel, the Body Ring, the folio's stations and "Where?" pick, the middle-click -
    // core/tierActions, ONE system with the keep. The street lends its rows, its earshot, its talk
    // door (engage), its bench ledger and its own entries (Parley, Hail, a stall, the warden, Walk
    // over, Follow them, Walk here); the controller sets the folio (the places above kept).
    const actions = mountTierActions({
      scene,
      ui: ctx.ui,
      api: ctx.api,
      logTag: '[settlement]',
      present: true,
      spotlightMode: false,
      get playerWisp() { return player; },
      row: (cid) => lastLife.get(cid),
      player: () => lifePlayer,
      // who hears him: the presence feed's own set (emitStreetPresence's heardNow), read as it stands
      nearPeople: () => {
        const heard = heardNow;
        if (!heard) return [];
        return [...lastLife.values()].filter((r) => heard.has(r.id))
          .map((r) => ({ ...r, name: r.name ?? r.descriptor ?? 'someone' }));
      },
      isLive: (cid) => lifeByCid.has(cid),
      body: (cid) => lifeByCid.get(cid)?.wisp ?? null,
      placeId: () => payload.settlement.id,
      placeName: () => payload.settlement.name,
      groundNoun: () => 'ground',
      // (the chip a cold reach arms waits for the box: `after` runs once it stands - neon-C11)
      talkTo: (npc, after) => engage(npc, after),
      approachTalk: (npc, after, o) => engage(npc, after, 'approach', { noGreeting: o?.noGreeting }),
      refresh: () => refreshLife(),
      caught: (ev) => entryEvents.handleCaughtSneaking(ev),
      pickPerson: (pick) => {
        const n = (pick?.pickedMesh?.metadata as { lifeNpc?: { id: string; name: string; rawName?: string } } | null)?.lifeNpc;
        return n ? { id: n.id, name: n.rawName ?? n.name } : null;
      },
      carryingLabel: (cid) => { const b = streetCarriedOf(cid); return b ? `Carrying ${b.name}` : null; },
      infantPersonItems: (npc) => infantPersonMenu(
        npc, lifePlayer?.id ? streetCarriedOf(lifePlayer.id) : null, streetCarriedOf(npc.id),
        doStreetCarry, (b) => openInfantCard(ctx.ui, ctx.api, b, () => scene.isDisposed),
      ),
      pickSelf: (pick) => !!(pick?.pickedMesh?.metadata as { selfWisp?: boolean } | null)?.selfWisp,
      // the bench picks (sim/stationPicks: `metadata = { station }`)
      pickStation: (pick) => (pick?.pickedMesh?.metadata as { station?: Station } | null)?.station ?? null,
      // a bench of the street within earshot of him (never every bench in town)
      stationHere: (st) => st.roomId === streetRoom.id
        && Math.hypot(st.pos.x - player.anchor.x, st.pos.z - player.anchor.z) <= STREET_EARSHOT_M,
      extraItems: (at) => streetExtraItems(at),
      folio: folioStreet,
      engine,
      fight,
      corpses,
      spots: streetSpots,
      walkHere: (x, z) => ({
        label: 'Walk here', icon: 'go-to',
        action: () => {
          showClickMarker(scene, new Vector3(x, groundAt(x, z) + 0.05, z));
          // In a talk it is a chip on his next line, as the keep's Move here (core/walkGate).
          if (hooks.presence?.armWalk(payload.settlement.id, payload.settlement.name, 'Walk here',
            { x, z, via: 'floor' })) return;
          void strollTo(x, z);
        },
      }),
      wares: (cid) => {
        const p = lastLife.get(cid);
        const name = p?.name ?? p?.descriptor ?? 'A stranger';
        const spot = currentMarketSpots.get(cid);
        const st = spot?.seller && spot.stall != null ? stallByIndex(spot.stall) : null;
        if (spot?.seller && (st?.open || p?.stall?.length)) {
          const only = st?.goods?.length ? [...st.goods] : [...(p?.stall ?? [])];
          const pronoun = possPronoun(st?.keeper_pronoun ?? p?.pronoun);
          return { label: 'Wares', icon: 'purse', action: () => void buyAtStall({ id: cid, name }, only, pronoun, st) };
        }
        if (lifeShop?.keeper?.id === cid && !lifeShop.shut) {
          return { label: 'Wares', icon: 'haggle', action: () => askWarden({ id: cid, name }) };
        }
        return null;
      },
    });
    // The folio's "Where?" answers first; otherwise left-tapping open ground mid-walk stops the lord cleanly.
    onLeftTap(scene, (_ev, pick) => {
      if (actions.answerPickAt(pick)) return;
      if (player.route?.length && isGroundMesh(pick?.pickedMesh) && !hooks.pickStallAtPointer?.()) {
        cancelStroll();
        player.endRoute({ inPlace: true });
        void walkMeter.finish();
      }
    });

    // --- follow mode (travel epic M4): trail a soul through the streets ---
    // Re-aim a stroll at a trailing point behind the mark whenever they pull
    // ahead; the life refresh below decides when they are gone for good.
    const FOLLOW_GAP_STREET = 6;
    let followCmdAt = 0;
    let lastFollowPt: Vector3 | null = null;
    /** Where the mark was last seen on this street: the door she went in by. */
    let markSeen: { cid: string; x: number; z: number } | null = null;
    scene.onBeforeRenderObservable.add(() => {
      const t = followMode.target;
      // (a led walk owns both bodies while it is driven: sim/ledWalk)
      if (!t || followBusy) return;
      // An open parley no longer breaks the street follow (C7): walking
      // with someone while talking is the whole point.
      const now = performance.now();
      const entry = lifeByCid.get(t.cid);
      if (!entry) return; // the next life refresh decides whether they are gone
      const mark = entry.wisp.anchor;
      markSeen = { cid: t.cid, x: mark.x, z: mark.z };
      if (now - followCmdAt < 900) return;
      const dist = Vector3.Distance(player.anchor, mark);
      if (dist <= FOLLOW_GAP_STREET) return;
      const dir = player.anchor.subtract(mark);
      dir.y = 0;
      const d = dir.length() || 1;
      const stand = mark.add(dir.scale(Math.min(FOLLOW_GAP_STREET - 2, d) / d));
      if (lastFollowPt && Vector3.Distance(lastFollowPt, stand) < 2) return;
      lastFollowPt = stand.clone();
      followCmdAt = now;
      void strollTo(stand.x, stand.z, true, true);
    });

    // WHERE A PLACE IS FROM THESE STREETS (w1 review U5): the ONE read the street's walk, its lead
    // and the folio's Walk to... share. The backend offers (deed_menu.outdoor_destinations) a
    // building of the street (in at its door), the ground this scene draws (the castle a town
    // draws, the town from its castle, an estate's hamlet: walked onto here, never travelled to -
    // stepOnto) and a place beyond it (out by the way in, through the one crossing).
    type OutPlace = { kind: 'door' | 'ground' | 'away'; at: [number, number] | null };
    const tc = payload.layout.town_castle;
    const hamlet = hamletOf(payload.layout);
    // THE GROUND THIS SCENE DRAWS IS ITS OWN (w1 gate; PLAN_CT2 T4b, PLAN_SALLY D3): the castle a town draws and an
    // estate's hamlet are never travelled to from here - he stays on this scene's node, his pose under its ref in its
    // metres ("a fort pose means nothing in the town", HUDBar.gotoNav), and a walk or a lead bound for one is THERE when
    // he stands on it: the ward or at its gate (where a guide to it stops), the hamlet by its lane or a cottage. The
    // server's twin, in the same metres and margins: move_engine.on_drawn_ground (WARD_GATE_M, HAMLET_NEAR_M).
    /** (MKT-b) The market lot a place id names (its Structure id or `lot:<i>`), else null. */
    const marketSlotOf = (id: string): LayoutBuilding | null => {
      const slot = isTown ? payload.layout.buildings.find((b, i) => b.structure_id === id || `lot:${i}` === id) : undefined;
      return slot && isMarketSquareName(slot.name) ? slot : null;
    };
    // (MKT gate C5) ...and the town's market square is ground it draws too: walked onto, never entered, and THERE
    // at the ring (atMarket's own test, onMarketLot within 8 m: the server's twin is StreetPlan.on_market in
    // move_engine.on_drawn_ground) - one "already there" for the ward, the hamlet and the market.
    const drawnId = (id: string): boolean => id !== payload.settlement.id
      && (id === tc?.fort_id || id === hamlet?.place_id || !!marketSlotOf(id));
    const onDrawn = (id: string, x = player.anchor.x, z = player.anchor.z): boolean => {
      if (!drawnId(id)) return false;
      if (marketSlotOf(id)) return onMarketLot(x, z, 8);
      if (tc && id === tc.fort_id) {
        return (tc.poly.length >= 3 && insidePoly(x, z, tc.poly)) || (!!tc.gate && Math.hypot(x - tc.gate[0], z - tc.gate[1]) <= 6);
      }
      const lane = hamlet?.lane?.pts ?? [];
      return (lane.length >= 2 && lineDist(x, z, lane) <= 20)
        || (hamlet?.lots ?? []).some((q) => Math.hypot(x - q.x, z - q.z) <= 20);
    };
    const outPlaceOf = (id: string): OutPlace => {
      // (MKT-b) the market is open ground: walked to at its square - the very spot its "in" (the market guard,
      // presence `market.walk`) stands him on - never at its lot's door spur first; and stepped onto there as the
      // other drawn ground is (MKT gate C5: stepOnto, the server settling a walk or a lead on his pose)
      const mkt = marketSlotOf(id);
      if (mkt) return { kind: 'ground', at: onDrawn(id) ? null : stepClear('lord|market', mkt.x, mkt.z) };
      const lot = payload.layout.buildings.findIndex((b) => b.structure_id === id);
      const door = payload.doors[id] ?? (lot >= 0 ? payload.doors[`lot:${lot}`] : undefined);
      if (door) return { kind: 'door', at: door };
      if (!groundIds.has(id)) return { kind: 'away', at: landing ?? [size / 2, size * 0.22] };
      if (onDrawn(id)) return { kind: 'ground', at: null };   // on it already: nowhere to walk
      if (tc && id === tc.fort_id && id !== payload.settlement.id) return { kind: 'ground', at: tc.gate ?? null };
      const lane = id === hamlet?.place_id ? hamlet.lane?.pts ?? [] : [];
      const q = lane[Math.floor(lane.length / 2)] ?? (id === hamlet?.place_id ? hamlet.lots?.[0]?.door : null);
      return { kind: 'ground', at: q ? [q[0], q[1]] : null };   // the town itself: where he stands
    };
    /** The ground places the folio's Walk to... adds to the street's doors (all but where he is). */
    const groundPlaces = (): { id: string; name: string }[] => [...groundIds].filter((id) => id !== standingOn && !onDrawn(id))
      .map((id) => ({ id, name: id === payload.settlement.id ? payload.settlement.name
        : id === hamlet?.place_id ? `The hamlet of ${payload.settlement.name}` : 'The castle' }));
    /** Onto ground this scene draws. Its castle or its hamlet: no travel (above) - he is pinned where he stands
     *  under this scene's ref (walkMeter.finish always posts: the server settles a walk or a lead bound for it there,
     *  player_api.set_player_pose), and is there when he stands on it. The scene's own node (a save that left him on
     *  the drawn ground's node): the server moves him back onto it, a siege's sally port asked. */
    const stepOnto = async (id: string, lead: boolean): Promise<boolean> => {
      if (id === standingOn) return true;
      if (drawnId(id)) {
        await walkMeter.finish();
        if (scene.isDisposed || !onDrawn(id)) return false;
        window.dispatchEvent(new CustomEvent('sovereign:room-entered', { detail: { room_id: id } }));
        return true;
      }
      await walkMeter.settle();
      try {
        const t = await withSally((c) => ctx.api.travel(id, { sally_confirm: c, following_lead: lead }), {
          toName: null, say: (m) => ctx.ui.pushEvent(`(${m})`), land: () => landWhereHeld(ctx.api) });
        if (!t || scene.isDisposed) return false;
        standingOn = id;
        handOffTalk(ctx.ui, t);
        ctx.ui.setClock(t.current_date, t.current_time);
        const [x, z] = [player.anchor.x, player.anchor.z];
        await ctx.api.setPose(x, z, undefined, 0, id).then(() => walkMeter.notePinned(x, z), () => undefined);
        window.dispatchEvent(new Event('sovereign:moved'));
        window.dispatchEvent(new CustomEvent('sovereign:room-entered', { detail: { room_id: id } }));
        return true;
      } catch {
        ctx.ui.pushEvent('(You cannot find the way there from here.)');
        return false;
      }
    };
    /** Out to a place beyond these streets: the one crossing, into the tier the server lands him
     *  in (that place's streets; a building of it, should the walk have named one). */
    const crossAway = async (id: string, lead: boolean): Promise<boolean> => {
      if (lead) followMode.carryThroughDoor();
      const c: Crossing = {
        settle: () => walkMeter.settle(),
        travel: async (confirm) => {
          const t = await ctx.api.travel(id, { sally_confirm: confirm, following_lead: lead });
          const bld = (await ctx.api.playerHud().catch(() => null))?.location.chain.find((l) => l.type === 'Structure');
          if (bld) [c.to, c.params] = ['interior', { id: bld.id, enteredRoomId: t.room_id }];
          return t;
        },
        toName: null,
        to: 'settlement',
        params: { id, focusPlayer: true },
        transition: { ascend: true },
      };
      try {
        if (await crossToTier(ctx, c)) return true;
      } catch {
        ctx.ui.pushEvent('(You cannot find the way there from here.)');
      }
      followMode.clearCarry();
      return false;
    };
    /** In at a building's door of this street (the follow kept through it). */
    const enterIn = (id: string, lead: boolean): Promise<boolean> => {
      followMode.carryThroughDoor();
      return hooks.enterBy?.(id, lead ? { following_lead: true } : {}) ?? Promise.resolve(false);
    };
    const throughTo = (id: string, to: OutPlace, lead: boolean): (() => Promise<boolean>) =>
      (to.kind === 'door' ? () => enterIn(id, lead) : to.kind === 'ground' ? () => stepOnto(id, lead)
        : () => crossAway(id, lead));

    /** BEHIND HIM TO THE PLACE (on-foot P1.4b): walked to `spot` (its door, its ground, the way
     *  out; a lead's guide ahead on the keep's led walk, else on his own feet by the roads), then
     *  `through` - the server carries a guide on following_lead, and the follow goes with him
     *  (followMode.carryThroughDoor). A door that will not open (a privacy refusal, a bar) ends
     *  the follow on the street. */
    const followInAt = (t: FollowTarget, spot: [number, number] | null, lead: boolean,
                        through: () => Promise<boolean>): void => {
      void led.drive(t, async () => {
        const leader = lifeByCid.get(t.cid)?.wisp;
        // (arm in arm, or hand in hand, the two walk abreast: his own feet by the roads - R12)
        if (spot && lead && leader && led.canLead(t.cid) && !companions.holdsLordsArm(t.cid)) {
          const path = dryRoute(leader.anchor.x, leader.anchor.z, spot[0], spot[1], true) ?? [];
          const way = path.map((q) => new Vector3(q.x, groundAt(q.x, q.z) + 1.1, q.z));
          const stop = new Vector3(spot[0], groundAt(spot[0], spot[1]) + 1.1, spot[1]);
          // He comes to rest LEAD_GAP behind his guide at the door (the keep's stair foot).
          const prev = way.length ? way[way.length - 1] : leader.anchor;
          const len = Math.hypot(stop.x - prev.x, stop.z - prev.z);
          const ax = len > 1e-3 ? stop.x - ((stop.x - prev.x) / len) * LEAD_GAP : player.anchor.x;
          const az = len > 1e-3 ? stop.z - ((stop.z - prev.z) / len) * LEAD_GAP : player.anchor.z;
          // A street's led walk is paced by its length (w1 review U3): the keep's cap is a room's
          // last steps, and cut a walk across town in mid-street.
          let lenM = Math.hypot(player.anchor.x - leader.anchor.x, player.anchor.z - leader.anchor.z);
          [leader.anchor, ...way, stop].forEach((q, i, a) => { if (i) lenM += Math.hypot(q.x - a[i - 1].x, q.z - a[i - 1].z); });
          cancelStroll();
          const token = strollEpoch;
          if (FOLDED.has(player.pose)) player.setPosture('stand');
          if (FOLDED.has(leader.pose)) leader.setPosture('stand');
          led.begin(t, token, leader, stop, way, new Vector3(ax, groundAt(ax, az) + 1.2, az));
          await led.settleInFlight(Math.max(12_000, (lenM / TOWN_WALK) * 1600 + 8000));
          led.end(true);
          if (token !== strollEpoch || followMode.target !== t || scene.isDisposed) return false;
          await walkMeter.finish();   // the led metres billed, and he is pinned where he stopped
          // Short of it (the cap, a guide lost): the rest on his own feet - never in from afar.
          if (Math.hypot(player.anchor.x - spot[0], player.anchor.z - spot[1]) > LEAD_GAP + 1.5
              && (!(await strollTo(spot[0], spot[1], true, true)) || followMode.target !== t)) return false;
        } else if (spot && (!(await strollTo(spot[0], spot[1], true, true)) || followMode.target !== t)) {
          return false;   // on his own feet to the door; a newer course cut it short
        }
        if (!(await through())) {
          followMode.clearCarry();
          if (followMode.target === t) followMode.stop('barred');
        }
        return false;
      }, () => false);
    };

    // After each life refresh: is the mark still in sight, at his destination, gone in at a
    // door? The keep's own read (sim/ledWalk followAfterPresence); the street lends its rows,
    // its places and its walks.
    const followAfterLife = (people: LifePerson[]): void => {
      followAfterPresence({
        row: (cid) => people.find((p) => p.id === cid) ?? null,
        // (the castle drawn here: in its ward - w1 gate; the market: at its ring - MKT-b, one onDrawn since C5)
        atDest: (dest) => dest === standingOn || onDrawn(dest),
        // Every destination is answered (walkOn): a place of this street is led to; any other
        // ends the lead with its line, never a guide and a lord standing still for ever.
        knows: () => true,
        ready: () => !followBusy && lifePainted && !scene.isDisposed,
        walkOn: (t, dest) => {
          const to = outPlaceOf(dest);
          // beyond these streets only where the server names it from here (/life's lead.dest):
          // a room id the lead carried out of a keep is no place to cross to
          if (to.kind !== 'away' || people.find((p) => p.id === t.cid)?.lead?.dest === dest) {
            followInAt(t, to.at, true, throughTo(dest, to, true));
            return true;
          }
          followMode.stop('ended');
          ctx.ui.pushEvent('(You cannot find the way there from here.)');
          return true;
        },
        // Gone from the street at a door of it (within a few steps of where he was last
        // seen): in after him, where the street has a door to follow through.
        seen: (t) => {
          const at = markSeen?.cid === t.cid ? markSeen : null;
          if (!at || !hooks.enterBy) return false;
          let best: [string, [number, number]] | null = null;
          let bestD = 4;
          for (const [id, d] of Object.entries(payload.doors)) {
            const dd = Math.hypot(d[0] - at.x, d[1] - at.z);
            if (dd < bestD) [best, bestD] = [[id, d], dd];
          }
          if (!best) return false;
          const into = best[0];
          followInAt(t, best[1], !t.shadow, () => enterIn(into, !t.shadow));
          return true;
        },
        lost: (name) => ctx.ui.pushEvent(`(${name} slips from your sight.)`),
      }, led.leaderCid());
    };

    // "A peasant" reads as "a peasant" mid-sentence.
    const midName = (n: string) => n.replace(/^An?\s/, (m) => m.toLowerCase());

    // A parley over: everyone frozen for it goes back to their errands.
    // (An approach still walking up to someone keeps its own holds: approachHolds.endParley.)
    // One led away or sent off while the talk goes on (core/parley's sovereign:dismiss) is no
    // longer held at the meeting spot: the street takes her back (review P1b).
    const onDismissed = (e: Event): void => {
      const cids = (e as CustomEvent<{ cids?: string[] }>).detail?.cids ?? [];
      for (const c of cids) approachHolds.unhold(c);
      if (cids.length && !scene.isDisposed) refreshLife();
    };
    window.addEventListener('sovereign:dismiss', onDismissed);
    scene.onDisposeObservable.add(() => window.removeEventListener('sovereign:dismiss', onDismissed));
    const endEngagement = (): void => {
      approachHolds.endParley();
      // (w2+3 review Neon C25 / Carbon C03) as the keep's onEnded: a floor spot or a homage armed in
      // this talk and never sent, and the facing it held him to, do not carry into the next talk
      streetEngine?.clearArmedFloor();
      streetEngine?.armHomage(null);
      if (lifePlayer?.pose) {
        lifePlayer.pose.facing = null;
        lifePlayer.pose.facing_to = null;
      }
      refreshLife();
    };

    // The street's hand in a talk: the SHARED factory (core/parleyHooks, on-foot P1.3) over the
    // street's anchors and live rows - the lord's own name, nameOf, walkingHoldCids, a speaker
    // found by name among the box's members and the street, not only the first partner.
    const streetCidByName = (name: string): string | null =>
      ctx.ui.dialogue.members.find((m) => m.name === name)?.cid
        ?? [...lastLife.values()].find((p) => p.name === name)?.id ?? null;
    // (the HUD's name first: /life's player block carries none - w1 review U6)
    hooks.playerName = () => hud?.player.name ?? lifePlayer?.name;
    const streetTier = (cidByName?: (name: string) => string | null): ParleyTier => ({
      playerName: () => hooks.playerName?.(),
      playerAnchor,
      npcAnchor: (cid) => lifeAnchor(cid),
      cidByName: (name) => cidByName?.(name) ?? streetCidByName(name),
      rows: () => [...lastLife.values()],
      player: () => lifePlayer,
    });
    // A walk the talk agreed (walk_self / walk_together) - the street's performLordWalk: to a
    // point on this ground, or IN at a building's door here (her [Go together] to a house, his
    // armed Enter), the one on his arm walking with him by the companion steer and the travel
    // carrying her and the talk through the door. Places beyond the street are the backend's
    // place-aware targets. Arrived, the talk hears it (core/parley's walkingTo).
    const performStreetWalk = (w: WalkSelf): Promise<boolean> | void => {
      const id = w.place_id ?? null;
      // ...once he is THERE: a door that refused him leaves the walk standing (w1 review U12)
      const arrived = (): void => {
        window.dispatchEvent(new CustomEvent('sovereign:room-entered', { detail: { room_id: id } }));
      };
      if (w.point && w.point.via !== 'door') {
        // (P3.10) the landing is answered: the walk gate's `then` (a stall's counter) waits on it
        return strollTo(w.point.x, w.point.z).then((ok) => {
          if (ok) arrived();
          return ok;
        });
      }
      if (!id) {
        ctx.ui.pushEvent('(You cannot find the way there from here.)');
        return;
      }
      if (id === standingOn) {
        arrived();   // here already: nowhere to walk
        return;
      }
      // Its door, its ground or the way out (outPlaceOf, U5), and in / onto / out through it.
      const to = outPlaceOf(id);
      void (async () => {
        if (to.at && !(await strollTo(to.at[0], to.at[1]))) return;
        if (await throughTo(id, to, false)()) arrived();
      })();
    };
    const streetGate = createWalkGate(ctx.ui, (w) => performStreetWalk(w));
    /** The street's stagecraft for a parley (core/parley owns the talk itself):
     *  shared by a hail (engage), stepping into an overheard talk (B4), a walk-up, a
     *  knock at a house door and a talk carried out through a door. */
    const streetStaging = (partnerId: string): TierStaging => ({
      // THE BODY ENGINE STAGES THE TALK (on-foot P2.2a.2, sim/bodyEngine - the keep's own
      // staging): the lord's act (a sit, a kneel's manner, a floor act at the ground's height),
      // a contact (a caress answered as one, a blow reels, a refusal recoils), a verdict (his
      // clothes re-dressed), a turn's pose and placement, a hold taken or let go (the pair
      // engine's applier), the book's bodies after a turn.
      onPlayerAct: (a) => engine.stagePlayerAct(a),
      onPlayerBeat,
      onContact: (c) => engine.stageContact(c),
      onVerdict: (v) => engine.stageVerdict(v),
      onLineSent: () => engine.onLineSent(),
      onTurn: (turn) => {
        // A bout held this turn, whoever's (the keep's onTurn: engine.stageTurn does not stage
        // it): the bodies play it - before the speaker lookup, which a bout's turn may not pass.
        if (turn.bout) void engine.stageBout(turn.bout);
        // The speaker's wisp takes the mood colour (and the rail's mini card with it).
        if (turn.mood) {
          // Keep the rail's mini card in step with the wisp colour.
          window.dispatchEvent(new CustomEvent('sovereign:mood', {
            detail: { cid: turn.winner_id ?? partnerId, mood: turn.mood },
          }));
        }
        const e = lifeByCid.get(turn.winner_id ?? partnerId);
        if (!e) return;
        if (turn.mood) e.wisp.setMood(moodColour(turn.mood), turn.mood);
        // The engine's turn (animateTurnMove) plays the emote and the face itself, but finds its
        // speaker by `winner_id` only: a turn without one keeps the street's own flourish.
        if (!turn.winner_id || !lifeByCid.has(turn.winner_id)) {
          // An explicit emote when given, else a speaking flourish.
          e.wisp.playEmote(turn.emote || 'speak');
          e.wisp.face(player.anchor);
          return;
        }
        // (`leave_room` is a doorway's walk-out: the street has no doors, and the engine's
        // doorless fallback walks her to her own feet and blinks her out in place. A soul who
        // leaves the street is walked off by the next life read's departed walk, as before.)
        engine.stageTurn(turn.leave_room ? { ...turn, leave_room: false } : turn);
      },
      // A hold taken or let go: the keep's applier (the pair engine walks the mover over, sets the
      // rig, stands it down), then the street re-reads its company (the hold's walking lane,
      // abreast at his side, is the shared companion steer's - P1.4a).
      onPoseEngaged: (pe) => {
        engine.pair.poseEngaged(pe);
        refreshLife();
      },
      onPoseBroken: (pb) => {
        engine.pair.poseBroken(pb);
        refreshLife();
      },
      onBodyState: (bs) => engine.pair.applyBodyState(bs),
      onFaded: () => refreshLife(),
      onWalkSelf: (w) => streetGate.onWalkSelf(w),
      onWalkTogether: (w) => streetGate.onWalkTogether(w),
      onWalkResolved: () => streetGate.clearPending(),
      onEnded: endEngagement,
    });
    const streetParleyHooks = (
      partnerId: string,
      cidByName: ((name: string) => string | null) | null,
      opts: ParleyOpenOpts = {},
    ): ParleyHooks => createParleyHooks(streetTier(cidByName ?? undefined), opts, streetStaging(partnerId));

    // A TALK CARRIED OUT THROUGH A DOOR (on-foot P1.3, R4): the keep's talk walked out with
    // him (travel's parley_kept), suspended over the veil; taken up once the street's bodies
    // stand (the first life read). Nobody is frozen for it: the one on his arm walks with him.
    const resumeCarriedTalk = (): void => {
      const npc = suspendedParley();
      if (!npc || scene.isDisposed) return;
      resumeParleyAfterSwitch(streetParleyHooks(npc.id, null, { inParley: true }));
      ctx.ui.bubbles.stripJoins();
    };

    // THE RESTORED COMPANY (on-foot P1.5, R8): core/restoredCompany, the keep's own handler;
    // the street lends its bodies and its talk door. The server sends the report only for the
    // grounds he stands on (world_api /life), so the scene is always this one.
    const restoreCompany = (life: { restored_company?: RestoredCompany | null }): void =>
      handleRestoredCompany(life, {
        ui: ctx.ui,
        api: ctx.api,
        blocked: () => scene.isDisposed,
        sameScene: () => true,
        playerId: () => hud?.player.id ?? lifePlayer?.id,
        playerName: () => hud?.player.name,
        present: (cid) => lifeByCid.has(cid),
        // (an unmet soul by her descriptor, as the street shows her - U6)
        knownName: (cid) => lastLife.get(cid)?.name ?? lastLife.get(cid)?.descriptor ?? undefined,
        rowName: (cid) => lastLife.get(cid)?.name ?? lastLife.get(cid)?.descriptor ?? undefined,
        resumeTalk: (npc) => {
          openParley(ctx.ui, ctx.api, npc, streetParleyHooks(npc.id, null, { inParley: true, noGreeting: true }));
          ctx.ui.bubbles.stripJoins();
        },
        landed: () => streetLanded,
        gone: () => scene.isDisposed,
      });
    // (P3.8) this street's own switch has landed - a restored lead is armed after it
    let streetLanded = false;
    window.addEventListener('sovereign:tier', () => { streetLanded = true; }, { once: true });

    // SOMEONE CAME TO HIM, out of doors (R2): the keep's own entry-event handler
    // (core/entryEvents); the street lends its bodies. The street is one place.
    const entryEvents = createEntryEvents({
      ui: ctx.ui,
      api: ctx.api,
      ready: () => !!window.__sovereign?.ready,
      disposed: () => scene.isDisposed,
      placeOf: () => payload.settlement.id,
      placeNow: () => payload.settlement.id,
      // (w2+3 review Neon C25) the street keeps the keep's body stamps since P2.2a.2: a joiner is
      // stamped so a /life read asked before she came in never re-books her mid-approach
      stampJoiner: (cid) => streetEngine?.stampJoiner(cid),
      stopWalking: () => {
        cancelStroll();
        player.endRoute({ inPlace: true });
        void walkMeter.finish();
      },
      nameBeat: () => undefined,
      talkTo: (npc) => {
        // The server staged this talk: picked up, not opened afresh. She is held for it
        // (as a hail holds her) until it ends.
        const my = approachHolds.begin();
        approachHolds.hold(my, npc.id);
        openParley(ctx.ui, ctx.api, npc, streetParleyHooks(npc.id, null, { inParley: true }));
        approachHolds.settle(my);
        ctx.ui.bubbles.stripJoins();
      },
      openingFace: (cid, lordToo = true) => {
        const w = lifeByCid.get(cid)?.wisp;
        if (!w) return;
        w.face(player.anchor);
        if (lordToo) player.face(w.anchor);
      },
      walkUpToPlayer: async (cid) => {
        const e = lifeByCid.get(cid);
        if (!e) return;   // not drawn near him: she speaks from where she is (the cap)
        const dx = player.anchor.x - e.wisp.anchor.x;
        const dz = player.anchor.z - e.wisp.anchor.z;
        const d = Math.hypot(dx, dz);
        if (d > 2.0) {
          const k = (d - 1.6) / d;
          const [sx, sz] = [e.wisp.anchor.x + dx * k, e.wisp.anchor.z + dz * k];
          const path = dryRoute(e.wisp.anchor.x, e.wisp.anchor.z, sx, sz);
          const waypoints = (path ?? []).map((q) => new Vector3(q.x, groundAt(q.x, q.z) + 1.1, q.z));
          const to = new Vector3(sx, groundAt(sx, sz) + 1.1, sz);
          await e.wisp.walkTo(to, { speed: TOWN_WALK, waypoints });
          e.pos = to.clone();
        }
        e.wisp.face(player.anchor);
        player.face(e.wisp.anchor);
      },
      npcAnchor: (cid) => lifeAnchor(cid),
      reformCaught: (cid, h) => {
        const e = lifeByCid.get(cid);
        if (h.named !== false && e && e.wisp.form === 'flame') {
          void e.wisp.setForm('figure', { params: figureParamsFrom({ id: cid, figure: h.figure }), reform: true });
        }
      },
      afterChoice: () => refreshLife(),
      refreshPeople: () => refreshLife(),
    });
    const onCaughtSneaking = (e: Event): void => {
      const ev = (e as CustomEvent<EntryEvent>).detail;
      if (ev) entryEvents.handleCaughtSneaking(ev);
    };
    const onWitchChanged = (): void => { refreshLife(); };
    window.addEventListener('sovereign:caught-sneaking', onCaughtSneaking);
    window.addEventListener('sovereign:witch-changed', onWitchChanged);
    scene.onDisposeObservable.add(() => {
      window.removeEventListener('sovereign:caught-sneaking', onCaughtSneaking);
      window.removeEventListener('sovereign:witch-changed', onWitchChanged);
    });

    // See someone → walk over → within hailing reach → speak. The universal
    // flow: works on anyone in the open, named or nameless.
    //
    // Two ways in (user 11-19): "If you shout someone, then they come over, but normal parley
    // you go up to them." `approach` (Parley, Give an order): he walks up to her, as ever.
    // `call` (Hail): a shout from where he stands; it carries CALL_M (the server's
    // earshot.SEEN_M, judged from his pinned pose) and the soul walks over to him - a
    // townsman or one in the castle's bailey alike - and back to her place after the talk.
    const CALL_M = 50;
    const engage = (
      npc: { id: string; name: string },
      /** Run once the parley stands ("Give an order…" opens its Command tab). */
      afterOpen?: () => void,
      how: 'approach' | 'call' = 'approach',
      /** The server already opened the talk (/api/fight/after-talk): no walk-up, no hail. */
      opts: { inParley?: boolean; noGreeting?: boolean } = {},
    ): void => {
      // NO DOUBLE HAIL (on-foot P2.2b guard 1): the talk after a fight stands open on the server,
      // so it is taken up as the keep's talkTo({ inParley }) and the street's staged talks take
      // one - held for it, opened on the parley, the overheard Joins struck - never a second hail.
      if (opts.inParley) {
        if (followMode.target) followMode.stop('interrupted');
        const my = approachHolds.begin();
        approachHolds.hold(my, npc.id);
        // (w2+3 review Carbon C20 2a) as any engage: her errand frozen where she stands (no route
        // walking her off mid-talk) and the two turned to each other - a body on the ground (the
        // fight's fallen) keeps its own lie
        const w = lifeByCid.get(npc.id)?.wisp ?? null;
        if (w) {
          w.setAnchor(w.anchor.clone());
          if (poseFamily(w.postureState.kind) === 'stand') w.face(player.anchor);
          if (poseFamily(player.postureState.kind) === 'stand') player.face(w.anchor);
        }
        openParley(ctx.ui, ctx.api, npc, streetParleyHooks(npc.id,
          (name) => (name === npc.name ? npc.id : null), { inParley: true }));
        approachHolds.settle(my);
        emitStreetPresence(false);   // (review Neon C18) who hears him now, she in his talk
        ctx.ui.bubbles.stripJoins();
        afterOpen?.();
        return;
      }
      void (async () => {
        // This approach's token: a newer hail or a street Join supersedes it (and this one
        // then stands down at its next await); its holds are its own (core/approachHolds).
        const my = approachHolds.begin();
        approachHolds.hold(my, npc.id);
        let opened = false;
        try {
          const entry = lifeByCid.get(npc.id);
          const wisp = entry?.wisp ?? null;
          // Freeze their errand so you aren't chasing a moving target.
          wisp?.setAnchor(wisp.anchor.clone());

          // Errors are captured, not thrown, so a mid-walk refusal can't surface as an
          // unhandled rejection.
          // A walk-up's hail carries where he saw her (the spot he walks to): the server
          // measures the call and anchors her ear there, so walking up always works (review
          // P1b B1/B2). A shout carries none: it is judged from where he stands.
          const at = wisp && how === 'approach' ? { x: wisp.anchor.x, z: wisp.anchor.z } : undefined;
          const sendHail = () => ctx.api.hail(npc.id, at).then(
            (r) => ({ ok: true as const, r }),
            (err: unknown) => ({ ok: false as const, err }),
          );

          if (how === 'call') {
            // He stops where he stands and calls; the hail pins that spot first (beforeTalk).
            followMode.stop('a hail');
            cancelStroll();
            player.endRoute({ inPlace: true });
            ctx.ui.pushEvent(`(You call out to ${midName(npc.name)}…)`);
            const ep = strollEpoch;
            const callFrom = player.anchor.clone();
            // He walked off (any course runs strollTo), followed someone, opened another talk
            // or left the scene while she came: she stops and goes back (the finally's refresh).
            const off = (): boolean => strollEpoch !== ep || !approachHolds.current(my)
              || scene.isDisposed || Vector3.Distance(player.anchor, callFrom) > 3;
            const h = await sendHail();
            if (off()) return;
            // (review Carbon C14) one held on the green is never walked out of the stocks to him
            if (h.ok && entry && wisp && !lastLife.get(npc.id)?.held) {
              // She comes to conversational distance of him; her life spot is left behind,
              // so the refresh after the talk walks her back to it (entry.pos).
              const dir = wisp.anchor.subtract(player.anchor);
              dir.y = 0;
              const d = dir.length() || 1;
              const rawMeet = player.anchor.add(dir.scale(Math.min(1.8, d) / d));
              const meet = streetNav.nearestFree(rawMeet, 3) ?? rawMeet;
              meet.y = groundAt(meet.x, meet.z) + 1.1;
              entry.pos = meet.clone();
              facingHeld.delete(npc.id);
              wisp.clearFace();
              // She rises ON THE BOOK (on-foot P2.2a.2, the keep's riseNpc): her bench place is let
              // go and the server stands her too, so no read sits her back down where she is not,
              // and the talk's end leaves her up unless the book seats her again.
              if (streetSpots.heldBy(npc.id) || poseFamily(wisp.postureState.kind) !== 'stand') engine.riseNpc(npc.id);
              // The town's own walk routing (roads, the castle's gate, round the ditch), never
              // a straight line through a wall; walkTo stands her up first if she sat or knelt.
              const route = dryRoute(wisp.anchor.x, wisp.anchor.z, meet.x, meet.z);
              const waypoints = (route ?? []).map((q) => new Vector3(q.x, groundAt(q.x, q.z) + 1.1, q.z));
              await new Promise<void>((done) => {
                const watch = window.setInterval(() => {
                  if (off()) { window.clearInterval(watch); done(); }
                }, 250);
                void wisp.walkTo(meet, { speed: TOWN_WALK, waypoints })
                  .then(() => { window.clearInterval(watch); done(); });
                roundLater(wisp);
              });
              if (off() || Vector3.Distance(player.anchor, wisp.anchor) > 6) return;
              player.face(wisp.anchor);
              wisp.face(player.anchor);
              await walkMeter.settle();
              await ctx.api.setPose(player.anchor.x, player.anchor.z, undefined, 0,
                                    payload.settlement.id).catch(() => undefined);
              if (!approachHolds.current(my) || scene.isDisposed) return;
            }
            if (!(await openFromHail(my, npc, entry, h, afterOpen, !!opts.noGreeting))) return;
            opened = true;
            return;
          }

          // Fire the hail the moment you commit when she is within call: a placeholder's
          // sheet takes the server seconds to write, and the walk over is exactly that long
          // a stage business. The answer is read on arrival — never await this before the
          // feet move. Farther off, the call goes out once he has walked up to her (a shout
          // carries CALL_M from where he stands; the margin covers the server's own spots).
          const early = !wisp || Vector3.Distance(player.anchor, wisp.anchor) <= CALL_M - 5;
          let hail = early ? sendHail() : null;

          // Too far to hail? Walk over first — shouting across town is no parley.
          if (wisp && Vector3.Distance(player.anchor, wisp.anchor) > PARLEY_RANGE) {
            ctx.ui.pushEvent(`(You make your way toward ${midName(npc.name)}…)`);
            const dir = wisp.anchor.subtract(player.anchor);
            dir.y = 0;
            const d = dir.length() || 1;
            const stand = player.anchor.add(dir.scale(Math.max(0, d - PARLEY_RANGE * 0.5) / d));
            { const sp = { x: stand.x, z: stand.z }; outOfBuilding(sp, player.anchor); stand.x = sp.x; stand.z = sp.z; }
            if (!(await strollTo(stand.x, stand.z))) return;   // he set another course
            if (!approachHolds.current(my)) return;
          }

          ctx.ui.pushEvent(`(You hail ${midName(npc.name)}…)`);
          // Close to conversational distance while the sheet is written.
          if (wisp) {
            const dir = player.anchor.subtract(wisp.anchor);
            dir.y = 0;
            const d = dir.length() || 1;
            // Conversational distance, and face each other on arrival —
            // hailing someone used to walk right into their space; stand clear of a gallows scaffold.
            const heldKind = lastLife.get(npc.id)?.held;
            const standoff = heldKind === 'hang' || heldKind === 'gallows' ? 2.4 : 1.8;
            const rawStand = wisp.anchor.add(dir.scale(Math.min(standoff, d) / d));
            let stand = streetNav.nearestFree(rawStand, 3) ?? rawStand;
            // (w2+3 review Carbon C15) his own float over the ground there, never hers
            stand.y = groundAt(stand.x, stand.z) + 1.2;
            cancelStroll();   // a stroll in hand stops here: the hail owns the feet
            // (w2+3 review Carbon C15) SEATED AND CLOSE, as the keep's talkTo: a lord on a bench
            // talks from where he sits (nobody stands to greet the soul beside him); crossing the
            // street to someone means getting up to do it, on the book too (engine.risePlayer),
            // and a stall's counter he walks away from shuts, as strollTo's
            const seatedClose = d <= 8 && !!streetSpots.heldBy('player');
            if (seatedClose) {
              stand = player.anchor.clone();
            } else {
              if (stallOpen && Math.hypot(stand.x - stallOpen.at[0], stand.z - stallOpen.at[1]) > 2) {
                if (ctx.ui.trade.openOn === stallOpen.sid) ctx.ui.trade.close();
                stallOpen = null;
              }
              engine.risePlayer();
              // (bug 20261120-151620) the last steps go round a wall as any walk does
              const way = dryRoute(player.anchor.x, player.anchor.z, stand.x, stand.z, false, undefined, true);
              await player.walkTo(stand, { speed: TOWN_WALK, waypoints: (way ?? []).map((p) => new Vector3(p.x, groundAt(p.x, p.z) + 1.2, p.z)) });
            }
            // a newer approach owns the feet; (review Neon C15) or the street is gone: never a pose
            // posted under this town's ref from the next scene
            if (!approachHolds.current(my) || scene.isDisposed) return;
            if (!seatedClose) player.face(wisp.anchor);   // (a sitter keeps his bench's facing)
            wisp.face(player.anchor);
            // The meter billed the steps as they were taken; this only pins
            // where he stopped (walked 0: never billed twice).
            await walkMeter.settle();
            if (scene.isDisposed) return;
            // Awaited: the server measures the hail and the talk from where he stopped.
            await ctx.api
              .setPose(stand.x, stand.z, undefined, 0, payload.settlement.id)
              .catch(() => undefined);
            if (!approachHolds.current(my) || scene.isDisposed) return;
          }
          hail ??= sendHail();      // walked up from beyond a call: the hail goes out now
          let h = await hail;
          // An early call refused as out of reach is asked again from her side (he stands
          // there now): a walk-up is never refused to her face.
          if (!h.ok && early && String((h.err as { message?: string })?.message ?? '').includes('409')
              && approachHolds.current(my) && !scene.isDisposed) h = await sendHail();
          if (await openFromHail(my, npc, entry, h, afterOpen, !!opts.noGreeting)) opened = true;
        } catch (err) {
          console.error('[settlement] engage failed:', err);
        } finally {
          // Not opened (another course, superseded, begged off, failed): only this
          // approach's hold goes back to the street.
          if (!opened) {
            approachHolds.release(my);
            if (!scene.isDisposed) refreshLife();
          }
        }
      })();
    };

    /** The hail's answer is in: open the parley (true), or tell the refusal (false). */
    type HailAnswer = { ok: true; r: Awaited<ReturnType<typeof ctx.api.hail>> }
      | { ok: false; err: unknown };
    const openFromHail = async (
      my: number,
      npc: { id: string; name: string },
      entry: LifeEntry | undefined,
      h: HailAnswer,
      afterOpen?: () => void,
      noGreeting = false,
    ): Promise<boolean> => {
      let partnerName = npc.name;
      let partnerNamed = true;
      // Superseded while the sheet was written (he hailed another, or joined a talk):
      // no parley opens over the newer approach.
      if (!approachHolds.current(my) || scene.isDisposed) return false;
      if (!h.ok) {
        // They begged off to your face - or a shout never carried (409: beyond call).
        const msg = (h.err as { message?: string })?.message ?? '';
        ctx.ui.pushEvent(
          msg.includes('503')
            ? `(${npc.name} nods a greeting and hurries on.)`
            : msg.includes('409')
              ? `(${npc.name} does not hear you.)`
              : `(${npc.name} does not stop.)`,
        );
        return false;   // the caller lets go of HER hold only, never a Join's
      }
      // A hail shows a FACE, not a name: the server masks it until it
      // was seeded or spoken. Names arrive mid-parley via the turn scan.
      if (h.r.name) partnerName = h.r.name;
      partnerNamed = h.r.named !== false;
      if (entry) {
        entry.wisp.setPickMetadata({
          lifeNpc: { id: npc.id, name: partnerName, labeled: partnerNamed },
        });
        // Mid-parley the plate follows the same rule as everywhere else —
        // and this is the exact moment it matters: the turn scan learns
        // their name while you are still talking to them, and the plate
        // must change WITH it rather than wait for the next fresh spawn.
        syncPlate(entry, entry.wisp,
          (t, mesh) => makeLifeLabel(npc.id, t, mesh),
          { labelled: partnerNamed, text: partnerName });
        // The acquaintance moment: their sheet is written, their name is
        // yours — the anonymous flame reforms into their ghost figure
        // right as you arrive. (They were frozen at hail; it plays standing.)
        if (partnerNamed && entry.wisp.form === 'flame') {
          void entry.wisp.setForm('figure', {
            params: figureParamsFrom({ id: npc.id, figure: h.r.figure }),
            reform: true,
          });
        }
        entry.wisp.face(player.anchor);
      }

      const partner = { id: npc.id, name: partnerName };
      // The global parley loop (core/parley) owns the conversation —
      // streamed bubbles, transcript, clock, chips — while the street
      // keeps ticking under it (refreshLife leaves engaged souls frozen).
      openParley(ctx.ui, ctx.api, partner, streetParleyHooks(
        partner.id,
        (name) => (name === partner.name ? partner.id : null),
        // A talk that opens ON a deed (the Feed bite): the deed opens it, no greeting (V9).
        noGreeting ? { noGreeting: true } : {},
      ));
      approachHolds.settle(my);   // held now until the parley ends (endEngagement)
      // (w2+3 review Neon C18) who hears him NOW, she in his talk among them: a hail across the
      // street or a walk-up that took no stroll left the earshot as the last read had it (the body
      // ring, the company phrase, "Have them seized"'s guards read it)
      emitStreetPresence(false);
      // His own parley is open: no overheard bubble keeps a Join.
      ctx.ui.bubbles.stripJoins();
      afterOpen?.();
      return true;
    };

    // crime-flow FR3 (Carbon C4): the case page's "Speak with them now" in the street - the
    // person card's own paths (into the talk he is in, or walk up and parley), and only with
    // one on this street now; never a stand-in, never a step he did not choose.
    const talkHere = async (id: string): Promise<boolean> => {
      const p = lastLife.get(id);
      if (!p || scene.isDisposed) return false;
      const npc = { id, name: p.name ?? p.descriptor ?? 'A stranger' };
      if (ctx.ui.dialogue.isOpen) {
        if (!ctx.ui.dialogue.hasMember(id)) inviteToParley(ctx.ui, ctx.api, npc);
        return true;
      }
      engage(npc);
      return true;
    };
    window.__sovereignTalkHere = talkHere;
    scene.onDisposeObservable.add(() => {
      if (window.__sovereignTalkHere === talkHere) delete window.__sovereignTalkHere;
    });

    // ——— STREET TALK OVERHEARD (Towns B4) ———
    //
    // The pulse's town branch hands the lord every scene the WRITTEN souls hold
    // in this settlement (npc_scene.pop_scene_talk keys on the settlement node,
    // so its "room" is the whole town). The street voices only what a man could
    // hear where he stands: a line hangs over its speaker when she is a near
    // pawn within STREET_EARSHOT_M of him; anyone else's line is dropped, never
    // hung over the lord's own head. The herald is the one exception, as
    // indoors (core/sceneTalk.ts). Thin townsfolk never talk among themselves
    // here: the server runs no scene for them (user, 11-09, held).
    //
    // Who is in a live talk, by exchange key, so B1's split keeps them near
    // pawns (sceneNearIds). A talk is forgotten when the pulse says it is over,
    // or when nothing of it has been heard for a few minutes (he walked out of
    // its hearing and the server never names its end to him).
    const streetTalks = new Map<string, { cids: Set<string>; at: number }>();
    const STREET_TALK_FORGET_MS = 180_000;
    const syncSceneNear = (): void => {
      const now = performance.now();
      for (const [k, t] of streetTalks) if (now - t.at > STREET_TALK_FORGET_MS) streetTalks.delete(k);
      sceneNearIds.clear();
      for (const t of streetTalks.values()) for (const cid of t.cids) sceneNearIds.add(cid);
    };
    const streetBody = (cid: string): Wisp | null => {
      const w = lifeByCid.get(cid)?.wisp;
      return w && w.core.isEnabled() ? w : null;
    };
    let streetChatToken = 0;
    const streetVoice = createTalkVoice(ctx.ui, {
      // Judged by the TALK, not the speaker (bug inbox 20261120-215148): at 21 m
      // from one talker and 23 m from the other he heard half a talk. The point
      // between its members' bodies is the server's talk spot (they stand
      // together there); a speaker with no body is still never heard.
      hears: (cid) => {
        const w = streetBody(cid);
        if (!w) return false;
        const talk = [...streetTalks.values()].find((t) => t.cids.has(cid));
        const bodies = talk ? [...talk.cids].map(streetBody).filter((b): b is Wisp => !!b) : [w];
        const mid = bodies.reduce((s, b) => s.addInPlace(b.anchor), w.anchor.scale(0)).scaleInPlace(1 / bodies.length);
        // Server rule (npc_scene._player_sees): the talk's spot, or - before it is
        // pinned, while the walk-over still converges - any member in earshot.
        return inEarshot(mid, player.anchor) || bodies.some((b) => inEarshot(b.anchor, player.anchor));
      },
      hasBody: (cid) => !!streetBody(cid),
      anchorOf: (cid) => lifeAnchor(cid),
      lordAnchor: playerAnchor,
      onJoin: (cid) => joinStreetTalk(cid),
      disposed: () => scene.isDisposed,
      nextToken: () => ++streetChatToken,
      token: () => streetChatToken,
      clickToContinue: () => settings.current.clickToContinue,
    });
    const hearStreet = (h: GroundsHeard): void => {
      if (scene.isDisposed) return;
      // A parley opened by any door finds the Join buttons gone within a pulse.
      if (ctx.ui.dialogue.isOpen) ctx.ui.bubbles.stripJoins();
      const talk = h.sceneTalk;
      if (talk) {
        for (const k of talk.over ?? []) streetTalks.delete(k);
        if (talk.key && talk.key !== 'herald' && talk.lines?.length) {
          // A talk new to him: the street repaints, so its members are drawn standing together at the
          // server's talk spot (bug inbox 20261120-215148) - a talk pinned only now walks them there.
          if (!streetTalks.has(talk.key)) onRefreshLife();
          const t = streetTalks.get(talk.key) ?? { cids: new Set<string>(), at: 0 };
          // `<a cid>|<b cid>`: both ends are members, the silent one too.
          for (const cid of talk.key.split('|')) if (cid) t.cids.add(cid);
          for (const ln of talk.lines) if (ln.cid) t.cids.add(ln.cid);
          t.at = performance.now();
          streetTalks.set(talk.key, t);
        }
      }
      syncSceneNear();
      if (talk) streetVoice.voiceSceneTalk(talk);
      if (h.heardCries?.length) {
        streetVoice.voiceHeardCries(
          h.heardCries,
          talk?.key === 'herald' ? 0 : (talk?.lines?.length ?? 0) * TALK_LINE_MS,
        );
      }
    };
    // THE BENCH'S DOOR (look_bench: under webdriver no pulse ever runs). With a
    // payload it is heard as a pulse would hand it; with none it lists the
    // street's pawns by distance from the lord, so a bench can cast a talk.
    const fixtureHost = window as { __streetTalkFixture?: (h?: GroundsHeard) => unknown };
    fixtureHost.__streetTalkFixture = (h) => {
      if (h) return hearStreet(h);
      const pawns = [...lifeByCid.entries()]
        .map(([cid, e]) => ({
          cid, x: e.wisp.anchor.x, z: e.wisp.anchor.z,
          d: Math.hypot(e.wisp.anchor.x - player.anchor.x, e.wisp.anchor.z - player.anchor.z),
        }))
        .sort((a, b) => a.d - b.d);
      return { lord: { x: player.anchor.x, z: player.anchor.z }, pawns };
    };
    scene.onDisposeObservable.add(() => { delete fixtureHost.__streetTalkFixture; });

    /**
     * JOIN ON A STREET BUBBLE: walk over to them, then step into their talk.
     *
     * Its own door, not engage's: a hail (ctx.api.hail) resets the server's
     * parley to two, and a talk he joins is THEIR talk - every member comes
     * into it. So: stroll to speaking distance of the speaker first (if he sets
     * another course or the walk is cut short, nothing is joined and they are
     * let be), then the server's join door (/api/scene/join seats every member
     * in a parley of his own, with what he heard carried across), every member
     * held still for it, and the parley opened as the scene's continuation (no
     * greeting, the live parley not closed), naming every member's wisp.
     */
    // The Join in flight (its approach token), 0 when none: a second press while one is
    // under way is the same press. A hail (engage) supersedes it through approachHolds.
    let streetJoining = 0;
    const JOIN_STAND_M = 2.2;
    const joinStreetTalk = async (speakerId: string): Promise<void> => {
      if ((streetJoining && approachHolds.current(streetJoining)) || ctx.ui.dialogue.isOpen) return;
      const speaker = streetBody(speakerId);
      if (!speaker) return;
      const my = approachHolds.begin();
      streetJoining = my;
      // The talk's members as the bubbles knew them; held for the walk over.
      const members = new Set<string>([speakerId]);
      for (const t of streetTalks.values()) {
        if (t.cids.has(speakerId)) for (const cid of t.cids) members.add(cid);
      }
      // Held for THIS approach only: a hail that supersedes it keeps whoever it holds.
      const hold = (cid: string): void => {
        if (!approachHolds.hold(my, cid)) return;
        const w = lifeByCid.get(cid)?.wisp;
        w?.setAnchor(w.anchor.clone());
      };
      let seated = false;
      try {
        for (const cid of members) hold(cid);
        const dir = player.anchor.subtract(speaker.anchor);
        dir.y = 0;
        const d = dir.length();
        if (d > JOIN_STAND_M + 0.8) {
          ctx.ui.pushEvent('(You make your way over to them…)');
          const stand = speaker.anchor.add(dir.scale(JOIN_STAND_M / (d || 1)));
          if (!(await strollTo(stand.x, stand.z))) return;   // he set another course
        }
        if (scene.isDisposed || ctx.ui.dialogue.isOpen || !approachHolds.current(my)) return;
        player.face(speaker.anchor);
        const r = await ctx.api.sceneJoin(speakerId);
        // Superseded while the server seated them (he hailed someone instead): the newer
        // approach's hail resets the server's parley; no Join parley opens over it.
        if (scene.isDisposed || !approachHolds.current(my) || ctx.ui.dialogue.isOpen) return;
        // The talk is his now: the bubbles it hung over their heads go.
        ctx.ui.bubbles.retire();
        ctx.ui.setClock(r.current_date, r.current_time);
        announceTimeAdvance({ date: r.current_date, time: r.current_time });
        const first = r.members[0];
        if (!first) return;
        for (const m of r.members) {
          hold(m.cid);
          lifeByCid.get(m.cid)?.wisp.face(player.anchor);
        }
        const cidOf = new Map<string, string>();
        for (const m of [...(r.roster ?? []), ...r.members]) cidOf.set(m.name, m.cid);
        openParley(ctx.ui, ctx.api, { id: first.cid, name: first.name },
          streetParleyHooks(first.cid, (name) => cidOf.get(name) ?? null, { inParley: true }));
        seated = true;
        approachHolds.settle(my);   // held now until the parley ends (endEngagement)
        // Their words come across WITH them: lay the lines in, then the full
        // roster so every face shows before the first turn (as indoors).
        for (const l of r.lines ?? []) {
          // Words spoken before he walked up are not his to read back.
          if (l.heard === false && !settings.current.debugDossier) continue;
          ctx.ui.dialogue.addSpeechLine(l.name, cleanSpeech(l.text));
        }
        if (r.roster?.length) ctx.ui.dialogue.setRoster(r.roster);
      } catch (err) {
        console.error('[settlement] street join failed:', err);
        ctx.ui.pushEvent('(The moment passes; they have finished talking.)');
        ctx.ui.bubbles.retire();
      } finally {
        if (streetJoining === my) streetJoining = 0;
        // Not joined: whoever THIS Join held goes back to the street - never a soul a
        // newer hail holds (approachHolds keeps the union).
        if (!seated) {
          approachHolds.release(my);
          if (!scene.isDisposed) refreshLife();
        }
      }
    };

    const haggleWithKeeper = (k: { id: string; name: string }): void => {
      if (ctx.ui.dialogue.isOpen) {
        if (ctx.ui.dialogue.hasMember(k.id)) {
          emitStreetPresence(false);
          ctx.ui.dialogue.openHaggle(k.id);
        } else {
          inviteToParley(ctx.ui, ctx.api, k);
        }
        return;
      }
      engage(k, () => {
        emitStreetPresence(false);
        ctx.ui.dialogue.openHaggle(k.id);
      });
    };

    /** Open a stall's counter once standing at it, passing full stall context to TradePanel. */
    const openStall = async (
      npc: { id: string; name: string }, only: string[], pronoun: string, srvStall?: MarketStall | null,
    ): Promise<void> => {
      const who = srvStall?.keeper_name || npc.name;
      const ep = strollEpoch;
      const gone = (): boolean => scene.isDisposed || strollEpoch !== ep;
      await fetchLife();
      if (gone()) return;
      const liveSrv = srvStall ? (serverStalls?.find((s) => s.id === srvStall.id) ?? srvStall) : null;
      if (liveSrv ? !liveSrv.open : currentMarketSpots.get(npc.id)?.seller !== true) {
        ctx.ui.pushEvent(liveSrv ? `(${liveSrv.label} has closed.)` : `(${who} has left ${possPronoun(pronoun)} stall.)`);
        return;
      }
      const idx = lifeMarket.lotIndex;
      const slot = idx != null ? payload.layout.buildings[idx] : undefined;
      let sid = lifeMarket.structureId ?? lifeShop?.structure_id ?? lifeMarketCross?.structure_id ?? slot?.structure_id ?? null;
      if (!sid) {
        if (idx == null) { ctx.ui.pushEvent('(There is no market here to buy at.)'); return; }
        ctx.ui.pushEvent('(The market — waking the warden…)');
        try {
          const lot = await ctx.api.settlementLot(payload.settlement.id, idx);
          if (scene.isDisposed) return;
          sid = lot.structure_id;
          if (slot && idx != null) raisedAs(payload, slot, idx, sid);
          lifeMarket.structureId = sid;
          await fetchLife();
        } catch {
          ctx.ui.pushEvent('(The market keeps no counter today.)');
          return;
        }
        if (gone()) return;
      }
      if (idx != null) hooks.known.learn([idx], 'trade');
      const title = liveSrv?.label || `${who}'s stall`;
      const kCid = liveSrv?.keeper_cid ?? npc.id;
      const stallOpts: StallOpts = {
        title, keeperLabel: liveSrv ? undefined : who, only: liveSrv?.goods?.length ? [...liveSrv.goods] : only,
        ...(liveSrv ? {
          stallId: liveSrv.id, keeperCid: kCid, label: liveSrv.label, kind: liveSrv.kind,
          group: liveSrv.group, keeperName: liveSrv.keeper_name ?? null, keeperPronoun: liveSrv.keeper_pronoun,
          originCounty: liveSrv.origin_county, originTitleId: liveSrv.origin_title_id,
        } : { keeperCid: npc.id, keeperName: who }),
        canHaggle: !!kCid,
        onHaggle: kCid ? (cid, name) => haggleWithKeeper({ id: cid, name }) : undefined,
      };
      ctx.ui.trade.open(sid, title, stallOpts);
      const at = currentMarketSpots.get(npc.id)?.face ?? (liveSrv ? stallPoint(liveSrv, 0, 2.4) : null);
      stallOpen = at ? { sid, at: [at[0], at[1]] } : null;
    };
    const buyAtStall = async (
      npc: { id: string; name: string }, only: string[], pronoun: string, srvStall?: MarketStall | null,
    ): Promise<void> => {
      const spot = currentMarketSpots.get(npc.id);
      const face = spot?.seller ? spot.face : (srvStall?.open ? stallPoint(stalls[srvStall.index] ?? srvStall, 0, 2.4) : null);
      if (!face) return;
      if (ctx.ui.dialogue.isOpen && ctx.ui.dialogue.hasMember(npc.id)) {
        await openStall(npc, only, pronoun, srvStall);
        return;
      }
      if (ctx.ui.dialogue.inLiveParley) {
        streetGate.arm(payload.settlement.id, payload.settlement.name, 'Walk to the stall',
          { x: face[0], z: face[1], via: 'floor' }, () => void openStall(npc, only, pronoun, srvStall));
        return;
      }
      if (!(await strollTo(face[0], face[1]))) return;
      await openStall(npc, only, pronoun, srvStall);
    };

    // THE MARKET IS THE TOWN'S (MKT-b, bug inbox 20261202-220326; user 12-02): the Market Square
    // interior is retired - its lot and its stalls answer here, in the street. A stall a seller keeps
    // is hers to buy at (buyAtStall); an empty one is the market's own counter, kept by its warden:
    // he is hailed and the talk's Asks hold "Show me your wares" (the folio bar, memory SHOPS) while
    // the lord stands at the ring (atMarket). The base build's market card and menu ask this.
    const openMarketShop = (): void => {
      const s = lifeShop;
      if (!s || !atMarket()) return;
      if (lifeMarket.lotIndex != null) hooks.known.learn([lifeMarket.lotIndex], 'trade');
      stallOpen = null;   // (P3.10) the warden's whole counter, not a stall's: the ring shuts it (emitStreetPresence)
      ctx.ui.trade.open(s.structure_id, s.sign || s.name);
    };
    ctx.ui.dialogue.shopHandler = openMarketShop;
    scene.onDisposeObservable.add(() => {
      if (ctx.ui.dialogue.shopHandler === openMarketShop) ctx.ui.dialogue.shopHandler = null;
      // (w2+3 review Carbon C15) a stall's counter or the market's is the street's: it goes with it
      const open = ctx.ui.trade.openOn;
      if (open && (open === stallOpen?.sid || open === lifeShop?.structure_id)) ctx.ui.trade.close();
    });
    /** The warden, asked for the market's wares: in the talk already, its Asks; in another talk,
     *  called into it; else hailed, and the Asks opened once the talk stands (the ring said first). */
    const askWarden = (w: { id: string; name: string }): void => {
      if (ctx.ui.dialogue.isOpen) {
        if (ctx.ui.dialogue.hasMember(w.id)) openParleyTab(ctx.ui, 'asks', w.id);
        else inviteToParley(ctx.ui, ctx.api, w);
        return;
      }
      engage(w, () => {
        emitStreetPresence(false);
        openParleyTab(ctx.ui, 'asks', w.id);
      });
    };
    /** (MKT gate C2) An empty stall's ask is waking the market (its lot raised, the street read again). */
    let wakingMarket = false;
    /** Onto the square at a clear spot near (x, z) - never inside a stall or the market cross. */
    const marketWalk = (x: number, z: number): Promise<boolean> => {
      const [sx, sz] = stepClear('lord|market', x, z);
      // already there (a walk or a lead outPlaceOf brought to this very spot): no second stroll, which
      // would also end the follow he came in on as an 'own course'
      if (Math.hypot(player.anchor.x - sx, player.anchor.z - sz) <= 1.5) return Promise.resolve(true);
      return strollTo(sx, sz);
    };
    if (hooks.presence) hooks.presence.market = {
      walk: marketWalk,
      // (MKT gate C5) at the ring he is on the ground this scene draws, as in the castle's ward: no travel (the
      // old no-op travel to the Market was a second arrival system beside wave 1's) - stepOnto pins his pose
      // here and the server settles a walk-together or a lead bound for the market on it
      // (player_api.set_player_pose -> move_engine.on_drawn_ground).
      arrive: (sid, lead) => stepOnto(sid, lead),
      card: (stall, at, raise) => {
        const walk = (label: string, x: number, z: number, primary = false): PlaceCardAction => ({
          label, primary,
          run: () => {
            // (in a talk: the walk chip - core/walkGate)
            const [sx, sz] = stepClear('lord|market', x, z);
            if (hooks.presence?.armWalk(payload.settlement.id, payload.settlement.name, label,
              { x: sx, z: sz, via: 'floor' })) return;
            void strollTo(sx, sz);
          },
        });
        const st = stall != null ? stalls[stall] : undefined;
        if (!st) {
          return { name: null, line: 'The town\'s market square, open to the sky.',
            actions: [walk('Walk into the market', at[0], at[1], true)] };
        }
        const [fx, fz] = stallPoint(st, 0, 2.4);
        const soul = (cid: string | null | undefined): { id: string; name: string } | null => {
          const p = cid ? lastLife.get(cid) : undefined;
          return p ? { id: p.id, name: p.name ?? p.descriptor ?? 'A stranger' } : null;
        };
        const srv = stall != null ? stallByIndex(stall) : null;
        if (srv && !srv.open) {
          const hrs = lifeMarketHours?.open_label && lifeMarketHours?.close_label
            ? ` Market hours: ${lifeMarketHours.open_label} – ${lifeMarketHours.close_label}.` : '';
          return {
            name: srv.label || 'Market stall',
            line: `${lifeMarketHours?.closed_reason || 'This stall stands shuttered.'}${hrs}`,
            actions: [walk('Walk to the stall', fx, fz, true)],
          };
        }
        if (srv && srv.open && (srv.goods.length || srv.kind !== 'warden')) {
          const kSoul = soul(srv.keeper_cid) ?? (srv.kind === 'warden' ? soul(lifeShop?.keeper?.id) : null);
          const kNpc = kSoul ?? { id: srv.keeper_cid ?? `stall:${srv.id}`, name: srv.keeper_name ?? srv.label };
          const origin = srv.kind === 'visiting' && srv.origin_county ? ` of ${srv.origin_county}` : '';
          const line = srv.keeper_name ? `${srv.keeper_name}${origin} keeps this stall.` : 'An open market stall.';
          const actionsList: PlaceCardAction[] = [];
          if (srv.goods.length) {
            actionsList.push({
              label: `Browse ${srv.label}`, primary: true,
              run: () => void buyAtStall(kNpc, [...srv.goods], srv.keeper_pronoun, srv),
            });
          }
          if (kSoul) actionsList.push({ label: `Hail ${kSoul.name}`, run: () => engage(kSoul) });
          actionsList.push(walk('Walk to the stall', fx, fz, actionsList.length === 0));
          return { name: srv.label, line, actions: actionsList };
        }
        const sellerId = [...currentMarketSpots].find(([, s]) => s.seller && s.stall === stall)?.[0];
        const seller = soul(sellerId);
        const sellerRow = sellerId ? lastLife.get(sellerId) : undefined;
        if (seller && sellerRow) {
          const pronoun = sellerRow.pronoun ?? 'her';
          const goods = sellerRow.stall?.length ? [...sellerRow.stall] : null;
          return {
            name: `${seller.name}'s stall`,
            line: `${seller.name} keeps this stall.`,
            actions: [
              ...(goods ? [{ label: `Buy at ${pronoun} stall`, primary: true,
                run: () => void buyAtStall(seller, goods, pronoun) }] : []),
              walk('Walk to the stall', fx, fz, !goods),
            ],
          };
        }
        // Nobody behind it: the market's counter is its warden's (at night, on a shut day, or
        // with him not about, the stall says so and offers only the walk).
        const keeper = soul(lifeShop?.keeper?.id);
        const open = !!keeper && !lifeShop?.shut;
        // (MKT gate C2) no warden drawn - a Market the world has not raised yet (its Enter, which raised it, is
        // retired), or one not in the street: by day, and not shut, the ask raises the lot (raiseLot, as
        // enterBuilding did), reads the street again (the server stands the minted warden live at once) and
        // hails him; a shut counter or a warden still not about is said, never a silent click.
        const minute = worldMinute();
        const wake = !keeper && !lifeShop?.shut && (minute == null || !isDark(worldDateKey(), minute));
        const wakeAndAsk = async (): Promise<void> => {
          if (wakingMarket) return;   // (a second click while the first still wakes it)
          wakingMarket = true;
          try {
            if (!lifeShop && !lifeMarket.structureId && !(await raise())) return;
            await fetchLife();
            if (scene.isDisposed) return;
            const k = soul(lifeShop?.keeper?.id);
            if (lifeShop?.shut) ctx.ui.pushEvent(`(${lifeShop.shut})`);
            else if (k) askWarden(k);
            else ctx.ui.pushEvent('(No one keeps the market\'s counter just now.)');
          } finally {
            wakingMarket = false;
          }
        };
        return {
          name: 'A market stall',
          line: lifeShop?.shut ? lifeShop.shut
            : keeper ? `No one keeps this stall now. ${keeper.name} keeps the market's counter.`
            : 'No one keeps this stall now.',
          actions: [
            ...(open && keeper ? [{ label: 'Ask for the market\'s wares', primary: true,
              run: () => askWarden(keeper) }] : []),
            ...(wake ? [{ label: 'Ask for the market\'s wares', primary: true, run: () => void wakeAndAsk() }] : []),
            walk('Walk to the stall', fx, fz, !open && !wake),
          ],
        };
      },
    };
    // Stall hover highlight + HoverLabel (reuses HoverLabel's single label & cursor).
    const stallRing = MeshBuilder.CreateTorus('stallHoverRing', { diameter: 3.1, thickness: 0.1, tessellation: 28 }, scene);
    stallRing.material = flatMat(scene, 'mat:stallHoverRing', PALETTE.goldBright);
    stallRing.isPickable = false;
    stallRing.setEnabled(false);
    const stallAnchor = new TransformNode('stallHoverAnchor', scene);
    hoverLabel.setExtraPicker((blocked) => {
      if (blocked) { stallRing.setEnabled(false); return null; }
      const hit = hooks.pickStallAtPointer?.();
      if (!hit) {
        stallRing.setEnabled(false);
        const wh = scene.pick(scene.pointerX, scene.pointerY, (m) =>
          m.isEnabled(true) && m.isPickable && !!(m.metadata as { courtyardWell?: unknown; lordHorse?: unknown } | null)?.courtyardWell);
        if (wh?.hit && wh.pickedMesh) return { node: wh.pickedMesh, text: 'Courtyard Well' };
        const hh = scene.pick(scene.pointerX, scene.pointerY, (m) =>
          m.isEnabled(true) && m.isPickable && !!(m.metadata as { lordHorse?: unknown } | null)?.lordHorse);
        if (hh?.hit && hh.pickedMesh) {
          const md = hh.pickedMesh.metadata as { mountName?: string; mount?: HorseLook | null } | null;
          return { node: lordHorseHoverAnchor ?? hh.pickedMesh, text: mountDisplayName(currentMount ?? md?.mount, md?.mountName) };
        }
        return null;
      }
      const gy = groundAt(hit.x, hit.z);
      stallRing.position.set(hit.x, gy + 0.12, hit.z);
      stallRing.setEnabled(true);
      stallAnchor.position.set(hit.x, gy + 2.35, hit.z);
      const srv = stallByIndex(hit.stall);
      const opens = lifeMarketHours?.open_label ? ` — opens ${lifeMarketHours.open_label}` : '';
      let text: string;
      if (srv) {
        text = !srv.open
          ? (lifeMarketOpen === false ? `${srv.label || 'Market Stall'} (Closed${opens})` : `${srv.label || 'Market Stall'} (Unmanned)`)
          : srv.kind === 'visiting' && srv.origin_county && !srv.label.includes(srv.origin_county)
            ? `${srv.label} of ${srv.origin_county}` : (srv.label || 'Market Stall');
      } else {
        const sid = [...currentMarketSpots].find(([, s]) => s.seller && s.stall === hit.stall)?.[0];
        const p = sid ? lastLife.get(sid) : undefined;
        text = p ? `${p.name ?? p.descriptor ?? 'Merchant'}'s Stall`
          : lifeMarketOpen === false ? `Market Stall (Closed${opens})` : 'Market Stall';
      }
      return { node: stallAnchor, text };
    });
      const walkToProp = (key: string, x: number, z: number, reach: number, label: string, run: () => void) => {
        const [sx, sz] = stepClear(key, x, z);
        if (Math.hypot(player.anchor.x - sx, player.anchor.z - sz) <= reach) { run(); return; }
        if (hooks.presence?.armWalk(payload.settlement.id, payload.settlement.name, label, { x: sx, z: sz, via: 'floor' })) return;
        void strollTo(sx, sz).then((ok) => { if (ok && !scene.isDisposed) run(); });
      };
      hooks.openMarketBoard = (x, z, sid) => walkToProp('lord|cross', x, z, 3.5, 'Walk to the market cross', () => {
        const structId = sid ?? lifeMarketCross?.structure_id ?? lifeMarket.structureId ?? null;
        ctx.ui.marketBoard.open(payload.settlement.id, {
          title: `${payload.settlement.name} — Market Cross`,
          onOpenBulk: (id) => {
            const w = serverStalls?.find((s) => s.kind === 'warden');
            if (w && w.open) {
              ctx.ui.trade.open(id, w.label || 'Market Bulk Counter', {
                stallId: w.id, keeperCid: w.keeper_cid, label: w.label, kind: 'warden', group: w.group,
                keeperName: w.keeper_name ?? null, keeperPronoun: w.keeper_pronoun,
                onHaggle: w.keeper_cid ? (cid, name) => haggleWithKeeper({ id: cid, name }) : undefined,
              });
            } else {
              ctx.ui.trade.open(id, 'Market Bulk Counter');
            }
          },
        });
        window.dispatchEvent(new CustomEvent('sovereign:open-market-board', { detail: { settlementId: payload.settlement.id, structureId: structId } }));
      });
      hooks.drinkAtWell = (x, z) => walkToProp('lord|well', x, z, 3.0, 'Walk to the well', () => {
        player.playEmote('drink');
        void ctx.api.playerWellDrink().then((r) => {
          if (scene.isDisposed) return;
          if (!r?.ok) {
            ctx.ui.pushEvent(`(${r?.reason ?? 'You cannot drink at the well just now.'})`);
            return;
          }
          ctx.ui.pushEvent(`(${r.note ?? 'You haul a dipper of cold water from the well and drink.'})`);
          if (r.date && r.time) {
            ctx.ui.setClock(r.date, r.time);
            announceTimeAdvance({ date: r.date, time: r.time });
          }
          if (r.needs) ctx.ui.hud.setNeeds(r.needs as Parameters<typeof ctx.ui.hud.setNeeds>[0]);
          window.dispatchEvent(new Event('sovereign:tick'));
        }).catch(() => undefined);
      });
      hooks.washAtWell = (x, z, run) => walkToProp('lord|well', x, z, 3.0, 'Walk to the well', run);

    // Left-click is camera-only on the street and its souls — drag to pan, a
    // tap does nothing. Parley, "Walk over", "Move here" and "Dossier" all
    // live on the right-click menu; hovering a wisp reads its name.
    // (Buildings answer a left tap with their card and a right-click with the
    // same actions — Enter / Walk to the door / the household — handled in the
    // base build so the spyglass view shares them.)

    // (PLAN_SALLY S3b) out by the postern: the sally port's card first (the server's band, "for <out_to_name>"),
    // the one roll only on his yes; seen -> the caught card; through -> he stands where the back way comes out.
    const slipOutByPostern = async (outTo: string): Promise<void> => {
      try {
        const r = await withSally((c) => ctx.api.playerTravel(outTo, 'foot', c), {
          say: (t) => ctx.ui.pushEvent(`(${t})`), land: () => landWhereHeld(ctx.api) });
        if (!r) return;
        const where = r.arrived?.chain?.[0]?.name; // leaf-first (player_api._chain_from): the place he came to
        ctx.ui.pushEvent(where ? `(You slip out by the sally port and make your way to ${where}.)`
          : '(You slip out by the sally port.)');
        // (on-foot P3.8) the one post-walk hand-off: the clock, its events, a companion's talk
        // walked on with him through the postern (parley_kept) into the place's own scene
        afterFootTravel(r, { say: (t) => ctx.ui.pushEvent(t), ui: ctx.ui,
          navigate: !scene.isDisposed }); // left while asked: no yank
      } catch (err) {
        const e = err as { status?: number; detail?: { reason?: string } } | null;
        if (e?.status === 409 && e.detail?.reason === 'too_far') {
          // (S2 review B3) the back way leads farther than a walk: the planner, aimed there (its sally band, afoot)
          ctx.ui.pushEvent('(The back way out is a long road afoot: plan it.)');
          ctx.ui.tripPlanner.open({ destinationId: outTo });
          return;
        }
        console.warn('[sally] postern refused', err);
        ctx.ui.pushEvent('(The postern will not open for you now.)');
      }
    };
    // THE STREET'S OWN ENTRIES on a soul's card (core/tierActions extraItems, P2.3), each in the
    // group it always had: the talk's opening, a stall and the warden, the walks beside them.
    const openPardon = (npc: { id: string; name: string }): void => {
      if (ctx.ui.dialogue.isOpen) {
        if (ctx.ui.dialogue.hasMember(npc.id)) {
          openParleyTab(ctx.ui, 'asks', npc.id);
          return;
        }
        if (!closeActiveParley()) ctx.ui.dialogue.close();
      }
      engage(npc, () => openParleyTab(ctx.ui, 'asks', npc.id));
    };
    const pardonItemFor = (npc: { id: string; name: string }): MenuItem | null => {
      const row = lastLife.get(npc.id);
      if (!row?.pardonable) return null;
      const hint = row.held === 'stocks' ? 'release from the stocks'
        : row.held === 'pillory' ? 'release from the pillory'
        : row.held === 'flog' ? 'remit the lash'
        : row.held === 'hang' || row.held === 'gallows' ? 'stay the hanging'
        : 'grant a pardon';
      return { label: 'Pardon…', icon: 'court', group: 'pardon', hint, action: () => openPardon(npc) };
    };
    const streetExtraItems = (at: ExtraAt): MenuItem[] => {
      const items: MenuItem[] = [];
      if (at.kind !== 'person') return items;
      const lifeNpc = at.npc;
      if (at.slot === 'open') {
        const pItem = pardonItemFor(lifeNpc);
        if (pItem) items.push(pItem);
        items.push({ label: 'Parley', icon: 'voice', group: 'talk', action: () => engage(lifeNpc) });
        // A shout from where he stands: she comes over (within CALL_M), or does not hear.
        // A town street only: a castle's own grounds keep their room law (review P1b).
        // (w2+3 review Carbon C14) never one held in the stocks or at the post: she cannot come over
        // (the Parley above walks HIM to her)
        if (isTown && !lastLife.get(lifeNpc.id)?.held) {
          items.push({
            label: 'Hail', icon: 'voice', group: 'talk',
            action: () => engage(lifeNpc, undefined, 'call'),
          });
        }
      } else if (at.slot === 'talk') {
        if (ctx.ui.dialogue.isOpen) {
          const pItem = pardonItemFor(lifeNpc);
          if (pItem) items.push(pItem);
        }
        // Only a soul the street stood BEHIND a stall keeps one (a shopper at the market does
        // not), and only with the day's line the server sent (WP-M2).
        const stallOf = lastLife.get(lifeNpc.id);
        const mSpot = currentMarketSpots.get(lifeNpc.id);
        const srvSt = mSpot?.seller && mSpot.stall != null ? stallByIndex(mSpot.stall) : null;
        if (mSpot?.seller === true && (srvSt?.open && srvSt.goods.length || stallOf?.stall?.length)) {
          const only = srvSt?.goods?.length ? [...srvSt.goods] : [...(stallOf?.stall ?? [])];
          const pronoun = possPronoun(srvSt?.keeper_pronoun ?? stallOf?.pronoun);
          items.push({
            label: `Buy at ${pronoun} stall`, icon: 'purse', group: 'talk',
            action: () => void buyAtStall(lifeNpc, only, pronoun, srvSt),
          });
        }
        // (MKT-b) the market's warden keeps its counter: asked in a talk, its wares at the folio bar
        if (lifeShop?.keeper?.id === lifeNpc.id && !lifeShop.shut) {
          items.push({
            label: 'Ask for the market\'s wares', icon: 'haggle', group: 'talk',
            action: () => askWarden(lifeNpc),
          });
        }
      } else if (at.slot === 'walk') {
        items.push({
          label: 'Walk over', icon: 'go-to', group: 'walk',
          action: () => {
            const t = lifeByCid.get(lifeNpc.id);
            if (!t) return;
            // (in a talk: the walk chip - core/walkGate)
            const to = { x: t.wisp.anchor.x, z: t.wisp.anchor.z, via: 'floor' as const };
            if (hooks.presence?.armWalk(payload.settlement.id, payload.settlement.name, 'Walk over', to)) return;
            void strollTo(to.x, to.z);
          },
        });
        if (followMode.target?.cid !== lifeNpc.id) {
          items.push({
            label: 'Follow them', icon: 'follow-me', group: 'walk',
            action: () => {
              // a shadow: no lead behind it (sim/ledWalk) - in after her at a door, where the street has one
              followMode.start({ cid: lifeNpc.id, name: lifeNpc.name, shadow: true });
              ctx.ui.pushEvent(`(You fall in behind ${lifeNpc.name}.)`);
            },
          });
        }
      }
      return items;
    };
    // Inline #ui-mounted mini-popover for renaming the lord's mount (OI-486, OI-692):
    // never window.prompt(); mounted on ctx.ui.root (#ui) and placed via placeAtPointer/zoomOf.
    if (!document.getElementById('sovereign-horse-rename-css')) {
      const st = document.createElement('style');
      st.id = 'sovereign-horse-rename-css';
      st.textContent =
        '.hr-pop{position:absolute;z-index:64;width:268px;max-width:calc(92 * var(--vw));padding:10px 12px 11px;display:flex;flex-direction:column;gap:8px;box-sizing:border-box;color:var(--fo-ink,#ece2cc);font-family:var(--fo-sans,sans-serif);}' +
        '.hr-title{font:700 13px/1.2 var(--fo-sc,serif);letter-spacing:.06em;color:var(--fo-gold,#d6ab52);border-bottom:1px solid var(--fo-gilt-in,#6e5627);padding-bottom:6px;}' +
        '.hr-input{box-sizing:border-box;width:100%;padding:6px 8px;background:var(--fo-input,#211b16);border:1px solid var(--fo-edge,#574d42);border-radius:4px;color:var(--fo-ink,#ece2cc);font:500 14px/1.25 var(--fo-serif,serif);outline:none;}' +
        '.hr-input:focus{border-color:var(--fo-gilt,#c99a3b);}.hr-err{color:var(--fo-rubric,#d9725a);font:500 12px/1.25 var(--fo-sans,sans-serif);}.hr-err:empty{display:none;}' +
        '.hr-acts{display:flex;justify-content:flex-end;gap:8px;}.hr-btn{padding:4px 10px;background:transparent;border:1px solid var(--fo-edge,#574d42);border-radius:4px;color:var(--fo-ink,#ece2cc);font:700 12px/1.2 var(--fo-sc,serif);letter-spacing:.04em;cursor:pointer;}' +
        '.hr-btn:hover:not(:disabled){border-color:var(--fo-gilt,#c99a3b);color:var(--fo-gold,#d6ab52);}.hr-btn-go{background:var(--fo-gold,#d6ab52);border-color:var(--fo-gold,#d6ab52);color:var(--fo-bg,#1a1612);}.hr-btn-go:hover:not(:disabled){background:var(--fo-gold-hi,#f0c86e);border-color:var(--fo-gold-hi,#f0c86e);}.hr-btn:disabled{opacity:.55;cursor:default;}';
      document.head.appendChild(st);
    }
    const openHorseRenamePopover = (clientX: number, clientY: number, mount: HorseLook): void => {
      closeHorseRename?.();
      const itemId = mount.item_id?.trim() ?? '';
      if (!itemId) return;
      const el = <K extends keyof HTMLElementTagNameMap>(tag: K, cls: string, text?: string): HTMLElementTagNameMap[K] => {
        const node = document.createElement(tag);
        node.className = cls;
        if (text !== undefined) node.textContent = text;
        return node;
      };
      const pop = el('div', 'ctx-menu hr-pop');
      pop.setAttribute('role', 'dialog');
      pop.setAttribute('aria-label', 'Rename horse');
      const input = el('input', 'hr-input');
      input.type = 'text';
      input.maxLength = 32;
      input.placeholder = 'Horse name (2–32 chars)';
      input.value = mount.given_name?.trim() || mount.name?.trim() || '';
      const errEl = el('div', 'hr-err');
      errEl.setAttribute('aria-live', 'polite');
      const acts = el('div', 'hr-acts');
      const cancelBtn = el('button', 'hr-btn', 'Cancel');
      const saveBtn = el('button', 'hr-btn hr-btn-go', 'Rename');
      cancelBtn.type = saveBtn.type = 'button';
      acts.append(cancelBtn, saveBtn);
      pop.append(el('div', 'hr-title', `Rename ${mountDisplayName(mount)}`), input, errEl, acts);
      ctx.ui.root.appendChild(pop);
      placeAtPointer(pop, clientX, clientY, { width: pop.offsetWidth || 268, height: pop.offsetHeight || 132, margin: 10 }, 'corner');

      let busy = false;
      const setBusy = (on: boolean): void => { busy = on; saveBtn.disabled = input.disabled = on; };
      const close = (): void => {
        window.removeEventListener('pointerdown', onOutside, true);
        window.removeEventListener('keydown', onWinKey, true);
        pop.remove();
        if (closeHorseRename === close) closeHorseRename = null;
      };
      const onOutside = (e: PointerEvent): void => { if (!pop.contains(e.target as Node)) close(); };
      const onWinKey = (e: KeyboardEvent): void => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); } };
      const submit = async (): Promise<void> => {
        if (busy) return;
        const clean = input.value.replace(/\s+/g, ' ').trim();
        if (clean.length < 2 || clean.length > 32 || !/[a-zA-Z0-9]/.test(clean)) {
          errEl.textContent = 'A horse\'s name must be 2 to 32 characters.';
          return;
        }
        setBusy(true);
        errEl.textContent = '';
        const ctl = new AbortController();
        const timer = window.setTimeout(() => ctl.abort(), 15_000);
        try {
          const res = await fetch(`${ctx.api.base}/api/stables/rename`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ item_id: itemId, name: clean }), signal: ctl.signal,
          });
          const data = (await res.json().catch(() => ({}))) as { ok?: boolean; reason?: string; name?: string; horse?: HorseLook };
          if (scene.isDisposed || closeHorseRename !== close) return;
          if (!res.ok || !data.ok) { errEl.textContent = data.reason || 'Could not rename horse.'; setBusy(false); input.focus(); return; }
          const finalName = data.name?.trim() || clean;
          const updated: HorseLook = { ...mount, ...(data.horse ?? {}), name: finalName, given_name: finalName };
          currentMount = updated;
          if (currentArrival) currentArrival = { ...currentArrival, mount: updated };
          if (lordHorseHandle) {
            lordHorseHandle.mountName = finalName;
            const prevMd = (lordHorseHandle.mesh.metadata as Record<string, unknown> | null) ?? {};
            lordHorseHandle.mesh.metadata = { ...prevMd, lordHorse: true, mountName: finalName, mount: updated };
          }
          ctx.ui.pushEvent(`(Your mount is now called ${finalName}.)`);
          window.dispatchEvent(new CustomEvent('sovereign:horse-renamed', { detail: { item_id: itemId, name: finalName, horse: updated } }));
          close();
        } catch {
          if (scene.isDisposed || closeHorseRename !== close) return;
          errEl.textContent = 'The stables did not answer.';
          setBusy(false);
          input.focus();
        } finally { window.clearTimeout(timer); }
      };
      cancelBtn.addEventListener('click', close);
      saveBtn.addEventListener('click', () => void submit());
      input.addEventListener('keydown', (e) => {
        e.stopPropagation();
        if (e.key === 'Enter') { e.preventDefault(); void submit(); }
        else if (e.key === 'Escape') { e.preventDefault(); close(); }
      });
      closeHorseRename = close;
      window.addEventListener('pointerdown', onOutside, true);
      window.addEventListener('keydown', onWinKey, true);
      input.focus();
      input.select();
    };

    // Right click (no drag): the context menu, outdoors edition.
    onRightClick(scene, (ev, pick) => {
      if (STALL_CLICKS.has(ev)) return;   // (MKT gate C1) a market stall's menu stands: the base build's answer
      const picked = pick?.pickedMesh ?? null;
      const items: MenuItem[] = [];
      let title: string | null = null;
      let header: MenuHeader | null = null;
      const lifeNpc = (picked?.metadata as { lifeNpc?: { id: string; name: string } } | null)?.lifeNpc;
      const pickedStation = (picked?.metadata as { station?: Station } | null)?.station;
      if (lifeNpc) {
        // THE PERSON'S CARD, as in the halls (core/tierActions personMenu): the talk, an order, Gossip,
        // Gestures, the red hand, the Dossier - with the street's own entries by group (streetExtraItems).
        const card = actions.personMenu(lifeNpc, ev.clientX, ev.clientY);
        title = card.title;
        header = card.header;
        items.push(...card.items);
      } else if (pickedStation) {
        // A BENCH: its wheel at the cursor, as a furnishing in the keep (R-W2 #3).
        emitTutorialAction('world_interact');
        actions.stationClick(ev.clientX, ev.clientY, pickedStation);
        return;
      } else if ((picked?.metadata as { selfWisp?: boolean } | null)?.selfWisp) {
        // HIMSELF: the self wheel (sit, kneel, pray, homage, lie, his clothes).
        emitTutorialAction('world_interact');
        actions.selfClick(ev.clientX, ev.clientY);
        return;
      } else if ((picked?.metadata as { body?: { cid: string; name: string } } | null)?.body) {
        // THE DEAD ON THE STREET (P2.2b's corpse layer): search the body, have it carried.
        const bd = (picked!.metadata as { body: { cid: string; name: string } }).body;
        const m = actions.bodyMenu(bd);
        title = m.title;
        items.push(...m.items);
      } else if ((picked?.metadata as { grave?: { cid: string; name: string } } | null)?.grave) {
        const gr = (picked!.metadata as { grave: { cid: string; name: string } }).grave;
        title = gr.name ? `Grave of ${gr.name}` : 'Churchyard Grave';
        items.push({ label: 'Read epitaph & graves…', icon: 'inspect', action: () => openGravePopover(ctx.api, ctx.ui, { nodeId: payload.settlement.id, title: 'Churchyard Graves', graves: lastLifeGraves, focusCid: gr.cid }) });
        items.push({ label: 'Pray for their soul', icon: 'pray', action: () => void ctx.api.prayAtGrave(gr.cid).then((r) => ctx.ui.pushEvent(`(${r.line || (r.ok ? `You pray for ${gr.name}.` : (r.reason || 'You bow your head.'))})`)).catch(() => undefined) });
      } else if ((picked?.metadata as { lordHorse?: boolean } | null)?.lordHorse) {
        // HIS HORSE & PARTY MOUNTS (OI-486, OI-692): named mount title, travel planner,
        // and inline #ui rename popover calling POST /api/stables/rename.
        const md = picked!.metadata as { lordHorse: boolean; mountName?: string; mount?: HorseLook | null; count?: number };
        const m = currentMount ?? md.mount ?? null;
        title = mountDisplayName(m, md.mountName);
        const mountDesc = [m?.coat, m?.breed_label ?? m?.breed].filter(Boolean).join(' ');
        const partyExtra = Math.max(0, (md.count ?? lordHorseHandle?.count ?? 1) - 1);
        const partyText = partyExtra > 0 ? `${partyExtra} party ${partyExtra === 1 ? 'mount' : 'mounts'}` : '';
        const stateLine = [mountDesc, partyText].filter(Boolean).join(' · ');
        if (stateLine) header = { icon: 'travel', state: stateLine };
        const plan = (opts?: Parameters<typeof ctx.ui.tripPlanner.open>[0]): void => {
          // a talk in hand is closed through its one path first (server too)
          if (ctx.ui.dialogue.isOpen && !closeActiveParley()) ctx.ui.dialogue.close();
          ctx.ui.tripPlanner.open(opts);
        };
        items.push({ label: 'Set out…', icon: 'travel', group: 'travel', action: () => plan() });
        const home = ctx.ui.hud.homeTarget();
        if (home && home.away) {
          items.push({
            label: 'Ride home',
            icon: 'travel',
            group: 'travel',
            action: () => plan({ destinationId: home.id, destinationName: home.name, returnMode: true }),
          });
        }
        items.push(m?.item_id
          ? { label: 'Rename horse…', icon: 'quill', group: 'mount', action: () => openHorseRenamePopover(ev.clientX, ev.clientY, m) }
          : { label: 'Rename horse…', icon: 'quill', group: 'mount', disabled: true, hint: 'visit the stables to name your mount' });
      } else if ((picked?.metadata as { marketCross?: { x: number; z: number } } | null)?.marketCross) {
        const mc = (picked!.metadata as { marketCross: { x: number; z: number } }).marketCross;
        title = 'Market Cross & Notice Board';
        items.push({ label: 'Read market notice board', icon: 'inspect', action: () => hooks.openMarketBoard?.(mc.x, mc.z) });
        items.push({ label: 'Walk to the market cross', icon: 'go-to', group: 'walk', action: () => void marketWalk(mc.x, mc.z) });
      } else if ((picked?.metadata as { townWell?: { x: number; z: number }; courtyardWell?: { x: number; z: number } } | null)?.townWell
        || (picked?.metadata as { courtyardWell?: { x: number; z: number } } | null)?.courtyardWell) {
        const md = picked!.metadata as { townWell?: { x: number; z: number }; courtyardWell?: { x: number; z: number } };
        const tw = (md.courtyardWell ?? md.townWell)!;
        title = md.courtyardWell ? 'Courtyard Well' : 'Town Well';
        items.push({ label: 'Draw water & drink', icon: 'drink', action: () => hooks.drinkAtWell?.(tw.x, tw.z) });
        const stains = ctx.ui.hud.allStained();
        const wash = washStainsItem(stains, ctx.api, (m) => ctx.ui.pushEvent(m), () => void ctx.ui.hud.refresh(), (d, t) => ctx.ui.setClock(d, t));
        if (wash) {
          const orig = wash.action;
          items.push({ ...wash, action: () => walkToProp('lord|well', tw.x, tw.z, 3.0, 'Walk to the well', () => orig?.()) });
        }
        items.push({ label: 'Walk to the well', icon: 'go-to', group: 'walk', action: () => void marketWalk(tw.x, tw.z) });
      } else if ((picked?.metadata as PosternPick | null)?.postern && posternSeen(scene, picked!)) {
        // THE SALLY PORT (PLAN_SALLY S2b): in a siege the server names where a foot walk out by it leads (`out_to`);
        // in peace the postern stays barred (the gate is the way out). slipOutByPostern asks first (the sally card).
        // (S2 review) a wall in front of it hides it (posternSeen); from without, it is barred against him.
        const pst = (picked!.metadata as PosternPick).postern;
        title = 'The sally port';
        // (final review nit) his side of the wall: the ring the door stands in (a concave wall's far run misleads a
        // door's own half-space), else that half-space. The castle's rings first: its arc door is on the town's too.
        const L = payload.layout;
        const ring = [L.town_castle?.poly, L.town_castle?.palisade, ...(L.palisade ?? []).filter((r) => r.closed).map((r) => r.pts), L.walls?.poly]
          .find((r): r is [number, number][] => !!r && r.length >= 3 && distToRing(pst.x, pst.z, r) < 3);
        const without = !!pst.out && (ring ? !pointInRing(player.anchor.x, player.anchor.z, ring)
          : (player.anchor.x - pst.x) * pst.out[0] + (player.anchor.z - pst.z) * pst.out[1] > 0);
        if (without) {
          items.push({ label: 'Try the postern', icon: 'go-to', group: 'walk', action: () => ctx.ui.pushEvent('(The postern is barred from within.)') });
        } else if (pst.out_to) {
          const outTo = pst.out_to;
          items.push({ label: 'Slip out by the sally port…', icon: 'go-to', group: 'walk', action: () => void slipOutByPostern(outTo) });
        } else {
          items.push({ label: 'Try the postern', icon: 'go-to', group: 'walk', action: () => ctx.ui.pushEvent('(The postern is barred from within. The gate is the way out.)') });
        }
      } else if (isGroundMesh(picked) && pick?.pickedPoint) {
        // ONE smart walk (user decision): the router already follows roads
        // when they help and cuts straight when they don't — the two-option
        // menu was exposing an implementation detail.
        // (The open country round castle grounds is to look at: a click out
        // in it walks him to the square's edge, as far as the walk goes.)
        const p0 = pick.pickedPoint;
        const clampIn = (v: number) => (v >= 0 && v <= size ? v : Math.min(size - 0.5, Math.max(0.5, v)));
        const pt = { x: clampIn(p0.x), z: clampIn(p0.z) };
        // (review 11-19) a click in the moat or its ditch, off a bridge: the walk stops on the bank, on his side
        if (walkMoat && moatSdf(walkMoat, pt.x, pt.z) > 0 && bridgeDeckAt(walkMoat, 0)(pt.x, pt.z) === null) {
          const d = Math.hypot(player.anchor.x - pt.x, player.anchor.z - pt.z) || 1;
          const [ux, uz] = [(player.anchor.x - pt.x) / d, (player.anchor.z - pt.z) / d];
          for (let k = 0; k < d && moatSdf(walkMoat, pt.x, pt.z) > -0.6; k += 0.25) [pt.x, pt.z] = [pt.x + ux * 0.25, pt.z + uz * 0.25];
        }
        // (final review #10) ...and a click in an estate's fishpond: on its bank, on his side
        const est = hooks.estate;
        if (est?.wet(pt)) {
          const d = Math.hypot(player.anchor.x - pt.x, player.anchor.z - pt.z) || 1;
          const [ux, uz] = [(player.anchor.x - pt.x) / d, (player.anchor.z - pt.z) / d];
          for (let k = 0; k < d && est.wet(pt); k += 0.25) [pt.x, pt.z] = [pt.x + ux * 0.25, pt.z + uz * 0.25];
        }
        // (bug 20261120-151620) a click on a roof or a wall: the walk stops at its foot, on his side
        outOfBuilding(pt, player.anchor);
        // Walk here (the street's walk), Sit here / Lie here on the ground there (core/tierActions).
        items.push(...actions.groundItems(pt.x, pt.z));
        const nearWater =
          (!!walkMoat && moatSdf(walkMoat, p0.x, p0.z) > -2.5)
          || !!est?.wet(p0)
          || (hooks.water?.shapes ?? []).some((sh) => moatSdf(sh, p0.x, p0.z) > -2.5);
        if (nearWater) {
          const wash = washStainsItem(ctx.ui.hud.allStained(), ctx.api, (m) => ctx.ui.pushEvent(m), () => void ctx.ui.hud.refresh(), (d, t) => ctx.ui.setClock(d, t));
          if (wash) {
            const orig = wash.action;
            items.push({ ...wash, action: () => walkToProp('lord|water', pt.x, pt.z, 2.5, 'Walk to the water', () => orig?.()) });
          }
        }
      }
      if (items.length > 0) ctx.ui.contextMenu.show(ev.clientX, ev.clientY, title, items, header);
    });

    ctx.ui.pushEvent('(You stand in the open air — right-click to move, hail, or call at a door.)');
  }

  private async localHeightfield(
    ctx: TierContext,
    payload: SettlementPayload,
  ): Promise<Heightfield> {
    if (payload.terrain) {
      const buf = await ctx.api.binary(payload.terrain.heightmap_url);
      return new Heightfield(new Float32Array(buf), payload.terrain.side, payload.terrain.side);
    }
    console.warn(`[settlement] no local heightmap for ${payload.settlement.id}; using flat ground`);
    // buildTerrainMesh spans hf.width×hf.height WORLD units. The old 16-unit
    // flat patch (with a scaled sample() hack) left heightmap-less scenes —
    // castle grounds above all — with a 15u sliver of clickable earth at the
    // origin while the bailey sprawled unpickable around it: every ground
    // right-click died. A flat field must still be world-sized.
    const side = Math.max(16, Math.ceil(payload.layout.size) + 1);
    const data = new Float32Array(side * side).fill(3);
    return new Heightfield(data, side, side);
  }

  /** A castle's SURROUND (PLAN_WILD W2s): its served ground run on to 640 m, for the open-country
   *  ground. Null when none is served (an older server, a heightmap-less fort): the square alone. */
  private async loadSurround(ctx: TierContext, payload: SettlementPayload): Promise<Surround | null> {
    const sr = (payload as { dress?: SettlementDress }).dress?.surround;
    if (OLD_GROUND || payload.layout.kind !== 'castle_grounds' || !sr || !payload.terrain) return null;
    try {
      const buf = await ctx.api.binary(sr.url);
      return { data: new Float32Array(buf), side: sr.side, cell: sr.cell, origin: sr.origin };
    } catch (err) {
      console.warn(`[settlement] no surround (${String(err)}): the square alone`);
      return null;
    }
  }

  private build(ctx: TierContext, scene: Scene, payload: SettlementPayload, hf: Heightfield, surround: Surround | null = null): StreetHooks {
    // Filled in by addPresence when the player truly stands here; the
    // building menu below consults it lazily at click time.
    // A STRANGE TOWN'S PLACES ARE LEARNED (Towns M6 P10): the payload's `known`
    // block (absent on an older server, `all` in his own realm; castle grounds
    // are never gated). Queued learns are flushed as the scene goes.
    const known = new KnownPlaces(ctx.api, payload.settlement.id, payload.known,
      payload.layout.kind === 'castle_grounds' || isEstate(payload.layout));
    scene.onDisposeObservable.add(() => known.dispose());
    // (PLAN_CT2 T6b) a town's castle and its outbuildings are known as the castle grounds' are: never gated, never
    // reported (their indices are the client's own, past the town's lots)
    const tc = payload.layout.town_castle;
    if (tc) known.learn(payload.layout.buildings.map((_, i) => i).filter((i) => i >= tc.first), 'enter', false);
    // TOLD THE WAY (Q2): a soul of this town answered his ask in the street (core/parley's turn
    // carries `learned_place`). The server already learned it; the label and the places card
    // follow at once through known.onChange. No toast: the soul's words were the news.
    const onToldWay = (e: Event): void => {
      const d = (e as CustomEvent<{ settlement_id?: string; lot?: number }>).detail;
      if (!d || d.settlement_id !== payload.settlement.id || !Number.isInteger(d.lot)) return;
      known.learn([d.lot as number], 'told', false);
    };
    window.addEventListener(PLACE_LEARNED_EVENT, onToldWay);
    scene.onDisposeObservable.add(() => window.removeEventListener(PLACE_LEARNED_EVENT, onToldWay));
    const hooks: StreetHooks = {
      presence: null, stalls: [], occupied: null, benches: [], footAt: null, revets: null, water: null, leats: [], known, signFronts: new Map(),
    };
    // The reeve meets him in the street: the hall's hospitality chip (W7); idempotent.
    startTownWelcomeChips(ctx.api, ctx.ui);
    startKeyChips(ctx.api, ctx.ui);
    const layout = payload.layout;
    const size = layout.size;
    /** What a lot is called where he reads it: its name once learned, else
     *  only its outward look (Towns M6 P10; own realm: always its name). */
    const calledOf = (slot: LayoutBuilding, lot: number): string =>
      known.has(lot) ? slotCalled(slot) : UNLEARNED_CALLED;

    // --- door spurs (computed first so they join the stamping pass) -------
    // The layout's roads plus a spur from every door, welded: spur ends and
    // branch points become real junctions, crossings split — stamping and the
    // ground then share connected geometry (render/settlementLand.ts, shared
    // with the interior's castle backdrop).
    const doorEntries = Object.entries(payload.doors);
    let allRoads = settlementRoads(layout, payload.doors);
    // (estates-int5) an estate's mill house (wild draws it) answers a click and has its door, as a cottage's: entered as
    // its county Watermill. Its door after the spurs: none laid to it (the estate's ways are its roads)
    const millPick = isEstate(layout) ? estateMillSlot(layout, hf) : null;
    if (millPick) {
      payload.doors[millPick.slot.structure_id] = millPick.door;
      console.info(`[settlement] estate mill '${millPick.slot.name}' (${millPick.slot.structure_id}) door ${millPick.door.map((v) => v.toFixed(2)).join(', ')}`);
    }

    // --- stamp the ground, THEN mesh it ------------------------------------
    // (The stamp's own "urban" mask used to tint the worked ground one flat
    // tan; the ground field below owns that now.)
    // A castle served on its REAL ground (PLAN_T T2) is NOT stamped: the
    // server's benches are its stamp, and levelling the Keep's lot (its whole
    // massing rect) flattened the ward (user 11-16: "we were building this to
    // utilise the terrain, not flatten it"). Towns and older caches as ever.
    const benched = servedBenches(layout) && !!payload.terrain;
    // (PLAN_CT2 T6b) A town carrying its castle (withTownCastle): the town's heightfield IS the castle's real ground
    // (town_castle laid the ward floor, the benches and the graded ways into it), so the castle's lots and ways are
    // never stamped and stand as on benched castle grounds; the town's own lots and streets are stamped as ever.
    const castleGround = benched || (!!layout.town_castle && !!payload.terrain);
    // CASTLE GROUNDS, TOWNS AND VILLAGES ON THE OPEN-COUNTRY RENDERER (PLAN_WILD W2; PLAN_CT2 T5a for towns): wild
    // draws the land, the air and the water's look (world/wild/fromSettlement.ts), after the buildings and the
    // ground field it takes as its built ground; `?ground=old` keeps the old ground for every kind.
    const onWild = !OLD_GROUND && !!atmosphereOf(scene)?.sun;
    const isTownOnWild = onWild && layout.kind !== 'castle_grounds';
    // (a town on wild: its water drawn, so a bridge or a ford is never stamped as a roadbed - it dammed the channel)
    // (PLAN_ESTATES E6) an estate is never stamped: its lots are all the castle's, and its roads lie on the served
    // natural ground as the county's roads do (a stamped bed cut a trench down every slope)
    if (!benched && !isEstate(layout)) {
      const onCastle = inTownCastle(layout);
      stampSettlement(hf, layout.buildings.filter((b) => !b.fort_lot),
        allRoads.filter((r) => !(isTownOnWild && isCrossing(r.type)) && !onCastle((r.x1 + r.x2) / 2, (r.z1 + r.z2) / 2)), roadWidth);
    }
    hooks.water = isTownOnWild ? townCrossings(layout, (x, z) => hf.sample(x, z)) : null;
    // A moated castle's trench, dug after the stamp (render/castleMoat.ts);
    // and the king's road stands on its bridge's deck where it crosses — on
    // real ground a deck seated on the bank at either end, over water at the
    // served level.
    const moat = moatShape(layout);
    const deckAt = bridgeDeckAt(moat, hf.sample(size / 2, size / 2), castleGround ? (x, z) => hf.sample(x, z) : undefined);
    // (the level only where served: moatLevel's fallback is the builder's own)
    const level = moat && castleGround ? moatLevel(moat, true, NaN) : NaN;
    // (T10) a town's moat stands FULL (town_castle._full): its water at the bank all round; a lone castle's as ever
    carveMoat(hf, moat, [0, 0], Number.isFinite(level) ? level : undefined, !!layout.town_castle || moat?.moat.dig_max !== undefined);
    // (C1) a town castle's fed moat: its FEED from the stream or river and its OVERFLOW back, each dug along its line
    // at the served levels, banked where the ground falls below the water, the street left over each culvert
    const leats = layout.town_castle && moat && !moat.dry ? townLeats(layout, (x, z) => hf.sample(x, z)) : [];
    for (const lt of leats) {
      carveLeat(hf, lt.sh, lt.levelAt, (x, z) => {
        const { t, d } = lt.along(x, z);
        if (d < lt.sh.half + LEAT.towpath + 0.5 && lt.gaps.some((g) => Math.abs(t - g.t) < g.half)) return null;
        const ms = moatSdf(moat!, x, z);
        if (ms > 0 || lt.atWater(x, z)) return null;
        // (no bank across the moat's lip: eased in over 2 m past it)
        return lt.fill ? Math.max(0, Math.min(1, (-ms - MOAT.lip - 0.5) / 2)) : 0;
      });
      hooks.leats.push(lt.sh);
    }
    // (T6b) an older record's leat (no feed or overflow served): the one span from the moat to the water, dug and
    // filled at the moat's level
    const leat = layout.town_castle && !leats.length ? leatShape(layout) : null;
    carveMoat(hf, leat, [0, 0], Number.isFinite(level) ? level : undefined);
    // (estates-scene2) an estate's mill races dug as a leat (banked where the ground is lower, the stream's bank left
    // whole), walked round as one; its quarry's pit; its fishponds and its deer pale kept off (estateWalk; the ponds'
    // banks are the server's ground, estate.carve)
    const races = estateRaces(layout);
    const into = races.length ? townWaterInto(layout) : null;
    for (const r of races) {
      // ((final review #13) the tail race, dug after it, never into the head race's channel or its banks - but for the
      // wheel's own pit at its head, which the head race's water falls into)
      const head = r !== races[0] ? races[0].sh : null;
      const [px, pz] = r.line[0];
      const keepHead = (x: number, z: number) => !!head && moatSdf(head, x, z) > -1.5 && Math.hypot(x - px, z - pz) > 3.5;
      carveLeat(hf, r.sh, r.levelAt, (x, z) => (into!(x, z) > -2.6 || keepHead(x, z) ? null : 1));
      hooks.leats.push(r.sh);
    }
    carveQuarry(hf, layout);
    hooks.estate = estateWalk(layout);
    const riverDeck = hooks.water?.deckAt ?? (() => null);
    const groundAt = (x: number, z: number) => {
      const h = hf.sample(x, z);
      const deck = deckAt(x, z) ?? riverDeck(x, z);
      return deck === null ? h : Math.max(h, deck);
    };

    // The terrain's vertex colour is only the BASE TINT now (landTint: a slow
    // drift of greens, stone on the steeps, sand on a coast); the turf, the
    // lanes, the setts, the trodden earth and the dark foot of every wall are
    // drawn over it per pixel by the ground shader (render/settlementGround.ts).
    // (onWild, above) wild's twelve-layer tiles go up first, so a kit material asking for the ten gets these, not a
    // second array.
    if (onWild) natureTileTexture(scene, true);
    const oldTerrain = () => {
      const t = buildTerrainMesh(scene, hf, {
        segmentsX: terrainSegments(layout),
        segmentsZ: terrainSegments(layout),
        colorFn: landTint(layout),
      });
      t.isPickable = false;
      return t;
    };
    let terrain: Mesh | null = onWild ? null : oldTerrain();

    if (layout.has_coast && !onWild) {
      const sea = MeshBuilder.CreateGround('sea', { width: size * 1.25, height: size * 1.25 }, scene);
      sea.position.set(size / 2, 0.25, size / 2);
      const seaMat = flatMat(scene, 'mat:sea', PALETTE.sea);
      seaMat.alpha = 0.88;
      sea.material = seaMat;
      sea.isPickable = false;
    }

    // --- buildings ----------------------------------------------------------
    // Every house, church, wall, tower and keep: render/settlementBuildings.ts
    // (the kit's textures and materials live in render/settlementKit.ts).
    // bodySource is the ONE pickable building mesh; the menus below key on it.
    const built = buildSettlementStructures({
      scene,
      layout,
      doors: payload.doors,
      groundAt,
      settlementType: payload.settlement.type ?? '',
      outdoorLights: true,
      // (the one caller whose ground IS the served benched heightmap, C1)
      benched: castleGround,
      floorAt: (x, z) => hf.sample(x, z),
      noMoatWater: onWild,
      riverBridges: hooks.water?.bridges,
      leatWorks: [...leats.flatMap((lt) => lt.works), ...races.flatMap((r) => r.works)],
      pickOnly: millPick ? [millPick.slot] : undefined,
      keepArms: payload.keep_arms,
    });
    // (PLAN_CT2 T6a) the town wall (render/townWall.ts): its foot joins the footprints, its runs the revetments' walk
    // edges and its gates their gaps, so a walk crosses it only through a gate
    if (isTownOnWild) buildTownWall(scene, layout, groundAt, built);
    const { bodySource, bodySlots, bodyLotIndex, winGlowMats } = built;
    // A benched castle's served ways run on to its doors AS DRAWN, the keep's paved from the king's road (PLAN_WILD
    // W5; settlementRoads laid it no spur)
    if (servedBenches(layout)) allRoads = doorWays(allRoads, built.drawnDoors, built.footprints);
    // (T6b) and a town castle's, to its own doors as drawn
    else if (layout.town_castle && castleGround) {
      const first = layout.town_castle.first;
      allRoads = doorWays(allRoads, built.drawnDoors.filter((d) => d.lot >= first), built.footprints);
    }

    hooks.roads = allRoads;

    // --- the ground: lanes, setts, trodden earth, the foot of every wall ----
    // Drawn by the terrain itself (render/settlementGround.ts says why the
    // old ribbons went). The streets are chained and corner-rounded as the
    // ribbons were (chains stop AT junctions so Chaikin cannot smooth a chain
    // off its node) and rasterised as signed distances, so junctions merge on
    // their own. A town paves its king's road, arterials and streets; tracks,
    // door spurs and every lane of a village stay earth.
    const tField = performance.now();
    const isCastleGrounds = layout.kind === 'castle_grounds';
    const rural = isRuralLand(layout, payload.settlement.type ?? '');
    // (PLAN_ESTATES E6) the dressing and the life read an estate as a castle's (its lights, no lane hedges of their own:
    // the served hedges are its; no town life), the ground as a town's on wild
    const castleLike = isCastleGrounds || isEstate(layout);
    const field = new GroundField(hf.width, hf.height);
    // A castle's courts as the keep's interior shows them (PLAN_WILD W6, render/castleCourts.ts): the stone laid
    // after the dressing, the well, the benches and the barrels stood with it.
    const courts = isCastleGrounds || layout.town_castle ? servedCourts(layout) : [];
    // The lanes (setts or earth by class), the foot of everything built, the
    // paved squares, and on castle grounds the bailey's wear and the rims of
    // wells and moats: render/settlementLand.ts, which the interior tier's
    // castle backdrop lays too, so the two tiers show one bailey.
    const bailey = layLandField(field, {
      layout,
      roads: allRoads,
      footprints: built.footprints,
      paved: built.landingWays,
      plazas: built.plazas,
      rural,
      kingsOnWild: onWild,
      leats: leats.map((lt) => lt.sh),
    });
    // (T5a) a town's yards and gardens worn, its market paved where no building does
    if (isTownOnWild) layTownGround(field, layout, built.plazas.length);

    // --- the dressing: trees, gardens, yards, the market's stalls ----------
    // Placed against the field (lanes, footprints, doors), and before it is
    // packed: a kitchen garden or a haystack wears its own patch of earth.
    const tDress = performance.now();
    const dressing = buildSettlementDressing({
      scene,
      layout,
      doors: payload.doors,
      groundAt,
      field,
      extentX: hf.width,
      extentZ: hf.height,
      rural,
      isCastle: castleLike,
      hasCoast: layout.has_coast,
      bailey,
      outdoorLights: true,
      wet: isTownOnWild ? townWet(layout) : riverWet((payload as { dress?: SettlementDress }).dress),
      wildTrees: isTownOnWild,
      aprons: built.drawnDoors,
    });
    console.info(`[settlement] dressing in ${Math.round(performance.now() - tDress)} ms: ${JSON.stringify(dressing.counts)}`);
    hooks.stalls = dressing.stalls;
    hooks.syncStalls = dressing.syncMarketStalls;
    const courtPieces = placeCourtPieces(scene, courts, groundAt);
    // --- the town's life: smoke, trade yards, wear, animals, the common
    // places (render/settlementLife.ts). After the dressing (it reads the
    // dressing's props back to keep off them) and before the field is packed
    // (it wears the ground); its meshes join the dressing's shadow lists.
    const townLife = buildSettlementLife({
      scene, layout, doors: payload.doors, groundAt, field, extentX: hf.width, extentZ: hf.height,
      rural, isCastle: castleLike, hasCoast: layout.has_coast, placeKey: payload.settlement.id, county: payload.weather?.county ?? null,
      hearths: built.hearths, shadows: dressing, wet: isTownOnWild ? townWet(layout) : undefined,
      aprons: built.drawnDoors,
    });
    hooks.occupied = townLife.occupied ?? null;
    hooks.benches = townLife.benches ?? [];
    hooks.setMarketHours = townLife.setMarketHours;
    const mkPick = (name: string, x: number, z: number, d: number, h: number, md: Record<string, unknown>) => {
      const hit = MeshBuilder.CreateCylinder(name, { diameter: d, height: h, tessellation: 10 }, scene);
      hit.position.set(x, groundAt(x, z) + h / 2, z);
      hit.visibility = 0; hit.isPickable = true; hit.metadata = md;
    };
    if (!castleLike) {
      if (townLife.crossAt) mkPick('pick:marketCross', townLife.crossAt.x, townLife.crossAt.z, 1.9, 3.6, { marketCross: townLife.crossAt });
      (townLife.wellsAt ?? []).forEach((w, i) => mkPick(`pick:townWell:${i}`, w.x, w.z, 1.8, 1.8, { townWell: w }));
    }
    layout.buildings.forEach((b, i) => {
      if (b.shape !== 'well') return;
      mkPick(`pick:courtyardWell:${i}`, b.x, b.z, Math.max(2.0, Math.max(b.w, b.l) * 0.9), 2.2, { courtyardWell: { x: b.x, z: b.z } });
    });
    hooks.footAt = (x: number, z: number) => field.footAt(x, z);
    // paving (a road, a gate passage) is clear even where a footprint lies over it; a bridge deck too
    const castleDeck = bridgeDeckAt(moatShape(layout), 0);
    hooks.blockedAt = (x: number, z: number) => field.footAt(x, z) < 0.3 && field.roadAt(x, z) > 0.05
      && castleDeck(x, z) === null && (hooks.water?.deckAt?.(x, z) ?? null) === null;
    // (estates-scene2) a deer park's pale: walked through only at a stile (hooks.estate; never a castle's revetment,
    // which a siege's shut gate bars)
    const pale = buildPale(scene, layout, groundAt);
    if (pale) {
      built.casters.push(...pale);
      built.receivers.push(...pale);
    }
    hooks.revets = { edges: built.revetEdges, gaps: built.revetGaps };
    // (the courts' stone after the dressing and the life: their yards, carts and woodpiles are placed on the
    // ground as it lies, not kept off a court as off a lane)
    layCourts(field, courts, layout, built.drawnDoors);

    const packed = packLandField(field, layout, rural);
    let wild: SettlementWild | null = null;
    if (onWild) {
      const dk = worldDateKey();
      try {
        wild = buildSettlementWild(scene, {
          hf, surround, layout, roads: allRoads,
          dress: (payload as { dress?: SettlementDress }).dress ?? null,
          built: builtGroundOf(field, packed, layout, groundAt(size / 2, size / 2), dressing.wildTrees),
          month: dk && /^\d{4}-(\d{2})/.test(dk) ? Number(dk.slice(5, 7)) : 6,
          quality: resolvedGraphics(),
          sun: atmosphereOf(scene)!.sun!,
          town: isTownOnWild ? { rural } : undefined,
        });
      } catch (err) {
        // the castle still stands on its old ground; say so
        console.error('[settlement] the open-country ground failed to build:', err);
        terrain = oldTerrain();
      }
      // the moat's water on wild's still water (it lights with the sky and freezes in a hard winter)
      if (moat && !moat.dry) {
        const keep = layout.buildings.find((b) => b.name === 'Keep' && (isCastleGrounds || b.fort_lot));
        const lvl = moatLevel(moat, castleGround, keep ?groundAt(keep.x, keep.z) : groundAt(size / 2, size / 2));
        const water = buildMoatWater(scene, moat, lvl, [1, 0], wild?.view.stillWater(lvl));
        if (water) built.receivers.push(water);
        const leatWater = leat ? buildMoatWater(scene, leat, lvl, [1, 0], wild?.view.stillWater(lvl)) : null;
        if (leatWater) built.receivers.push(leatWater);
        // (C1) each leat's water at its own levels, laid up to the moat's sheet and under it (a hair low: where the two
        // meet at one level they never fight), ending at its headwall short of the river's or the stream's bank
        for (const lt of leats) {
          const sheet = buildMoatWater(scene, lt.sh, lvl, [1, 0], wild?.view.stillWater(lvl), {
            levelAt: (x, z) => lt.levelAt(x, z) - 0.015,
            // (on past the headwall under the bank's own ground, which hides it: no strip of bare bed behind the wall)
            clip: (x, z) => moatSdf(moat, x, z) > -(MOAT.lip + 0.2) || lt.atWater(x, z, 0.3),
          });
          if (sheet) built.receivers.push(sheet);
        }
      }
    }
    const terrainMat = terrain?.material;
    if (terrainMat) {
      applyGroundSurface(scene, terrainMat, field, packed);
      // The house's ambient floor (scene.ambientColor, which the clock turns)
      // lands on every building, prop and figure through ambientColor white;
      // the terrain's material never had it, so ground in a wall's shadow
      // went blacker than the wall, and after dark the ground was the one
      // thing below the floor. The old street ribbons hid that with a glow of
      // their own; drawn by the ground, a pale lane now reads at night by its
      // albedo against the grass, the way a chalk track does under the moon.
      (terrainMat as StandardMaterial).ambientColor = Color3.White();
    }
    console.info(`[settlement] ground field ${field.W}x${field.H} @ ${field.texel.toFixed(2)} m in ${Math.round(performance.now() - tField)} ms`);

    // --- W2b: 3D besieging camp & castle bailey military works overlays ------
    const settlementId = payload.settlement.id;
    this.syncMilitaryOverlays(scene, settlementId, payload.siege_camp, payload.bailey_works, groundAt);
    let overlaySyncing = false;
    let overlayPending = false;
    const onOverlayState = (): void => {
      if (scene.isDisposed || this.overlayScene !== scene) return;
      if (overlaySyncing) { overlayPending = true; return; }
      overlaySyncing = true;
      void ctx.api.settlement(settlementId).then((fresh) => {
        if (!scene.isDisposed && this.overlayScene === scene) {
          this.syncMilitaryOverlays(scene, settlementId, fresh.siege_camp, fresh.bailey_works, groundAt);
          hooks.syncArrival?.(fresh.arrival);
        }
      }).catch(() => undefined).finally(() => {
        overlaySyncing = false;
        if (overlayPending) { overlayPending = false; onOverlayState(); }
      });
    };
    window.addEventListener('sovereign:warfield', onOverlayState);
    scene.onDisposeObservable.addOnce(() => {
      window.removeEventListener('sovereign:warfield', onOverlayState);
      if (this.overlayScene === scene) this.dispose();
    });

    // --- lit windows after dark ---------------------------------------------
    // A warm subset of the real windows, +1 draw at night and none by day
    // (render/settlementGlow.ts, shared with the interior's castle backdrop).
    installWindowGlow(scene, winGlowMats);
    // ...and a castle's room windows follow their rooms as the clock moves
    // (a chamber goes dark at bedtime while you stand in the bailey).
    installWindowSchedule(scene, built.castleWindows, built.windowRules);

    // --- outdoor lights (the room-lighting epic) ---------------------------
    // A castle's braziers and cressets (its plan's courts and walks, its
    // tower tops, its gates) and a town's lanterns and braziers — one flame
    // field, each lit by its schedule, pools on the ground (settlementGlow).
    const outdoor = [...built.lights, ...dressing.lights];
    const flames = installOutdoorLights(scene, outdoor);
    console.info(`[settlement] outdoor lights: ${built.lights.length} castle + ${dressing.lights.length} dressing`);

    // --- the trades' hanging signs (Living Towns WP-F) ----------------------
    // A painted board on an iron bracket beside every working building's door
    // (render/townSigns.ts), clear of the lanterns already hung there; an
    // alehouse's board is warmed by its door lantern while that burns. A
    // castle's outbuildings hang none.
    // Where a sign is read from (Q6, presence mode's readSigns): the drawn door and its outward side.
    for (const sp of built.signSpots) {
      if (!hooks.signFronts.has(sp.lot)) hooks.signFronts.set(sp.lot, { x: sp.x, z: sp.z, nx: sp.nx, nz: sp.nz });
    }
    const signs = layout.kind === 'castle_grounds' || isEstate(layout) ? null : buildTownSigns({
      scene,
      buildings: layout.buildings,
      spots: built.signSpots,
      lights: outdoor,
      townKey: payload.settlement.id,
      townArms: payload.town_arms,
    });
    if (signs?.boards) {
      // The boards receive and never cast: the shadow depth pass runs
      // neither their sway (vertex hook) nor their cut-out (fragment
      // discard), so a cast board was a still, solid rectangle.
      built.receivers.push(signs.boards);
      if (signs.iron) built.receivers.push(signs.iron);
      console.info(`[settlement] signs: ${signs.counts.hung} hung, ${signs.counts.noRoom} with no wall room by the door`);
      if (flames && signs.lanterns.size > 0) {
        const lit = new Set<number>();
        const tickLit = scene.onBeforeRenderObservable.add(() => {
          lit.clear();
          for (const [lot, ids] of signs.lanterns) if (ids.some((id) => flames.isLit(id))) lit.add(lot);
          signs.setLit(lit);
        });
        scene.onDisposeObservable.addOnce(() => scene.onBeforeRenderObservable.remove(tickLit));
      }
    }

    // --- hover + the building menu ------------------------------------------
    const gui = AdvancedDynamicTexture.CreateFullscreenUI('labels', true, scene);
    const ringMat = flatMat(scene, 'mat:hoverRing', PALETTE.goldBright);
    /** Crisp ring marker rebuilt per diameter so thickness stays fine (CountyTier.ts:682). */
    const makeRing = (name: string) => {
      const anchor = new TransformNode(`${name}:anchor`, scene);
      let mesh: Mesh | null = null;
      let lastD = -1;
      return {
        anchor, mat: ringMat,
        show: (x: number, y: number, z: number, d: number) => {
          if (!mesh || Math.abs(d - lastD) > 0.25) {
            mesh?.dispose();
            mesh = MeshBuilder.CreateTorus(name, { diameter: d, thickness: Math.min(0.24, 0.06 + d * 0.012), tessellation: 40 }, scene);
            mesh.material = ringMat;
            mesh.isPickable = false;
            lastD = d;
          }
          mesh.setEnabled(true);
          mesh.position.set(x, y, z);
          anchor.position.set(x, y, z);
        },
        hide: () => { mesh?.setEnabled(false); },
      };
    };
    const hoverRing = makeRing('hoverRing');
    const hoverText = makeWorldLabel(gui, 'hoverText', '', {
      fontSize: 15, color: '#F6F0DE',
      outlineColor: 'rgba(20, 15, 8, 0.9)', linkOffsetY: -28,
    });
    hoverText.linkWithMesh(hoverRing.anchor);

    scene.onPointerObservable.add((info) => {
      if (info.type !== PointerEventTypes.POINTERMOVE) return;
      const pick = scene.pick(scene.pointerX, scene.pointerY, (m) => m === bodySource);
      if (pick?.hit && pick.thinInstanceIndex >= 0) {
        const slot = bodySlots[pick.thinInstanceIndex];
        const d = Math.max(slot.w, slot.l) * 1.25;
        hoverRing.show(slot.x, groundAt(slot.x, slot.z) + 0.35, slot.z, d);
        const lot = bodyLotIndex[pick.thinInstanceIndex] ?? pick.thinInstanceIndex;
        hoverText.text = calledOf(slot, lot).toUpperCase();
      } else {
        hoverRing.hide();
        hoverText.text = '';
      }
    });

    const isMarketLot = (slot: LayoutBuilding): boolean => !castleLike && isMarketSquareName(slot.name);
    const stallAtPointer = (plain: { hit: boolean; distance: number; pickedMesh: AbstractMesh | null } | null):
      { stall: number; slot: LayoutBuilding | null; lotIdx: number } | null => {
      const ms = dressing.stallMeshes;
      if (!ms.length || castleLike || planSession.active) return null;
      const md = plain?.pickedMesh?.metadata as {
        lifeNpc?: unknown; selfWisp?: unknown; station?: unknown; body?: unknown; marketCross?: unknown; townWell?: unknown;
      } | null;
      if (md?.lifeNpc || md?.selfWisp || md?.station || md?.body || md?.marketCross || md?.townWell) return null;
      // Custom predicate bypasses Babylon's default isEnabled check: guard explicitly so closed awnings/wares cannot ghost-pick.
      const p = scene.pick(scene.pointerX, scene.pointerY, (m) => m.isEnabled() && ms.includes(m as Mesh));
      if (!p?.hit || p.thinInstanceIndex < 0) return null;
      if (plain?.hit && plain.distance < p.distance - 0.25) return null;
      const stallIdx = p.pickedMesh === dressing.stallWaresMesh
        ? (dressing.stallWareOwner[p.thinInstanceIndex] ?? -1) : p.thinInstanceIndex;
      const st = dressing.stalls[stallIdx];
      if (!st) return null;
      let lotIdx = layout.buildings.findIndex((b) => {
        if (!isMarketLot(b)) return false;
        const yaw = (-b.angle * Math.PI) / 180;
        const [dx, dz] = [st.x - b.x, st.z - b.z];
        return Math.abs(dx * Math.cos(yaw) - dz * Math.sin(yaw)) <= b.w / 2 + 2
          && Math.abs(dx * Math.sin(yaw) + dz * Math.cos(yaw)) <= b.l / 2 + 2;
      });
      if (lotIdx < 0) lotIdx = layout.buildings.findIndex((b) => isMarketLot(b));
      return { stall: stallIdx, slot: lotIdx >= 0 ? layout.buildings[lotIdx] : null, lotIdx };
    };
    hooks.pickStallAtPointer = () => {
      const h = stallAtPointer(null);
      const st = h ? dressing.stalls[h.stall] : undefined;
      return h && st ? { stall: h.stall, x: st.x, z: st.z } : null;
    };
    const marketCard = (slot: LayoutBuilding | null, lotIdx: number, stall: number | null,
                        at: [number, number] | null): { name: string; line: string; actions: PlaceCardAction[] } => {
      const st = stall != null ? dressing.stalls[stall] : undefined;
      const got = hooks.presence?.market?.card(stall, at ?? (st ? [st.x, st.z] : slot ? [slot.x, slot.z] : [0, 0]),
        () => (slot?.structure_id ? Promise.resolve(slot.structure_id) : slot && lotIdx >= 0 ? raiseLot(slot, lotIdx) : Promise.resolve(null)));
      if (got) return { ...got, name: got.name ?? (slot ? calledOf(slot, lotIdx) : 'Market stall') };
      // seen from afar: the road here, never a look inside
      return {
        name: slot ? calledOf(slot, lotIdx) : 'Market square',
        line: 'The town\'s market square, open to the sky.',
        actions: [{
          label: 'Plan travel here',
          run: () => ctx.ui.tripPlanner.open({ destinationId: payload.settlement.id, destinationName: payload.settlement.name }),
        }],
      };
    };

    const pendingLots = new Set<number>(); // lots mid-materialization (debounce)

    // A TALK ACROSS A HOUSE DOOR (doors epic WP5) — the interior's answerKnock
    // at the street. Silence is narration (the same whether anyone was
    // home); an answer opens the parley with the one soul who gave it, who
    // speaks their own first word (the opener lane — nothing canned). Chips:
    // "Open the door" (the law lets his hand do it) and "Step inside" (it
    // stands open and the knock's grant lets him in). Stepping inside leaves
    // the street for the house's own tier, so the talk is taken leave of at
    // the threshold — the interior is where the next word is said.
    // "Open the door" is a DEED: picked, it ARMS a client-only `door_talk` token over the pen (house
    // rule, as InteriorTier's); parley.ts takes it off the send and fires sovereign:door-talk, and the
    // act is awaited before his words go. Removed with the scene, so only the live tier acts.
    let frontDoorTalk: DoorParleyState | null = null;
    let armedFrontOpen = false;
    let frontChips: (() => { label: string; onPick: () => void }[]) | null = null;
    const disarmFrontOpen = (): void => {
      if (!armedFrontOpen) return;
      armedFrontOpen = false;
      ctx.ui.dialogue.disarmVerb('door_talk');
    };
    const onFrontDoorTalk = (e: Event): void => {
      const detail = (e as CustomEvent<{ choice?: string; wait?: Promise<void>[] }>).detail;
      armedFrontOpen = false;
      const d = frontDoorTalk;
      if (!d || detail?.choice !== 'open' || d.door_open || !d.can_open) return; // a stale choice does nothing
      detail.wait?.push((async () => {
        try {
          const r = await ctx.api.doorParleyOpen();
          if (r.narration) ctx.ui.dialogue.addNarration(r.narration);
          frontDoorTalk = r.door_parley;
          setDoorPartner(r.door_parley);
        } catch {
          ctx.ui.dialogue.addNarration('(The door does not give.)');
        }
        if (ctx.ui.dialogue.isOpen && frontChips) ctx.ui.dialogue.setChips(frontChips());
      })());
    };
    window.addEventListener('sovereign:door-talk', onFrontDoorTalk);
    scene.onDisposeObservable.add(() => window.removeEventListener('sovereign:door-talk', onFrontDoorTalk));

    const answerFrontKnock = (res: KnockResult, slot: LayoutBuilding, lotIdx: number): void => {
      if (res.date && res.time) ctx.ui.setClock(res.date, res.time);
      if (res.closed_previous) closeActiveParley({ serverKnows: true });
      if (res.answer === 'silent' || !res.partner) {
        if (ctx.ui.dialogue.isOpen) {
          ctx.ui.dialogue.addNarration(res.narration);
          ctx.ui.dialogue.setChips([
            { label: 'Leave it', onPick: () => ctx.ui.dialogue.close() },
          ]);
        } else {
          ctx.ui.pushEvent(`(${res.narration})`);
        }
        return;
      }
      if (ctx.ui.dialogue.isOpen) ctx.ui.dialogue.close();
      const partner = res.partner;
      disarmFrontOpen();
      frontDoorTalk = res.door_parley ?? null;
      // Her masks: she is behind the house door, on no roster of ours.
      setDoorPartner(res.door_parley ?? null);
      const chips = (): { label: string; onPick: () => void }[] => {
        const d = frontDoorTalk;
        if (!d) return [];
        const out: { label: string; onPick: () => void }[] = [];
        if (!d.door_open && d.can_open) {
          out.push({
            label: 'Open the door',
            onPick: () => {
              armedFrontOpen = true;
              ctx.ui.dialogue.armToken({ verb: 'door_talk', do: 'open', label: 'Open the door' });
            },
          });
        }
        if (d.door_open && d.can_step_in) {
          out.push({
            label: 'Step inside',
            onPick: () => {
              // The talk walks in with him (w1 review U9): the crossing carries it when the
              // travel keeps it (the server keeps a door talk stepped into). No longer a talk
              // through a door meanwhile; if the door refuses after all, it is one again.
              const kept = frontDoorTalk;
              frontDoorTalk = null;
              frontChips = null;
              setDoorPartner(null);
              disarmFrontOpen();
              ctx.ui.dialogue.setChips([]);
              void enterBuilding(slot, lotIdx).then((ok) => {
                if (ok || scene.isDisposed || !ctx.ui.dialogue.isOpen || ctx.ui.dialogue.isEnded) return;
                frontDoorTalk = kept;
                frontChips = chips;
                setDoorPartner(kept);
                ctx.ui.dialogue.setChips(chips());
              });
            },
          });
        }
        return out;
      };
      frontChips = chips;
      // The shared factory (core/parleyHooks); the server opened this talk at the knock.
      openParley(ctx.ui, ctx.api, partner, createParleyHooks({
        playerName: () => hooks.playerName?.(),
        // The soul is behind a house door, not on the street: no wisp to
        // hang a bubble over, so the words float (as the road column's do).
        playerAnchor: () => null,
        npcAnchor: () => null,
        cidByName: (name) => (name === partner.name ? partner.id : null),
        rows: () => null,
        player: () => null,
      }, { inParley: true }, {
        onEnded: () => { frontDoorTalk = null; frontChips = null; disarmFrontOpen(); },
        standingChips: chips,
        onDoorParley: (dp) => {
          frontDoorTalk = dp;
          // the door opened or the talk moved on: an armed chip with no deed left is set down
          if (!dp || dp.door_open || !dp.can_open) disarmFrontOpen();
        },
      }));
      ctx.ui.dialogue.addNarration(res.narration);
      if (res.roster) ctx.ui.dialogue.setRoster(res.roster);
      ctx.ui.dialogue.setChips(chips());
      void openerInActiveParley(partner.id);
    };

    // A barred FRONT door: say so, offer the knock (the interior tier's
    // offerBarredDoor, at the street). The 423 detail names the room to
    // knock at; a granted knock re-enters through the same real move.
    //
    // The chips follow WHY the door refused (doors epic WP3), exactly as the
    // interior's do: privacy — Knock · Go in anyway (Slip in, skulking) ·
    // Leave it; a bar — Knock · Leave it; a lock — Knock · Work the lock ·
    // Leave it. Going in anyway re-issues the entering move with the
    // trespass flag; the server rolls who saw.
    const offerBarredFrontDoor = (slot: LayoutBuilding, lotIdx: number,
                                  detail: {
                                    narration?: string;
                                    can_knock?: boolean;
                                    room_id?: string;
                                    kind?: DoorRefusalKind | null;
                                    can_trespass?: boolean;
                                  }): void => {
      const narration = detail.narration || 'The door is barred.';
      ctx.ui.pushEvent(`(${narration})`);
      if (!detail.can_knock || !detail.room_id || ctx.ui.dialogue.isOpen) return;
      const roomId = detail.room_id;
      ctx.ui.dialogue.openChoice(calledOf(slot, lotIdx));
      ctx.ui.dialogue.addNarration(narration);
      const chips: { label: string; onPick: () => void }[] = [];
      chips.push(
        {
          label: 'Knock',
          onPick: () => {
            void (async () => {
              ctx.ui.dialogue.setChips([]);
              try {
                // WP5: silence, or a talk with whoever answered.
                answerFrontKnock(await ctx.api.knock(roomId), slot, lotIdx);
              } catch {
                ctx.ui.dialogue.close();
              }
            })();
          },
        },
      );
      if (detail.kind === 'privacy' && detail.can_trespass) {
        chips.push({
          label: ctx.ui.hud.isSneaking ? 'Slip in' : 'Go in anyway',
          onPick: () => {
            ctx.ui.dialogue.close();
            void enterBuilding(slot, lotIdx, { trespass: true });
          },
        });
      }
      if (detail.kind === 'lock') {
        chips.push({
          // The red hand (justice M2) at a house door — the interior's own
          // flow: the server rolls, noise draws feet, success is a grant.
          label: 'Work the lock',
          onPick: () => {
            void (async () => {
              ctx.ui.dialogue.setChips([]);
              try {
                const res = await ctx.api.crimePickLock(roomId);
                for (const line of res.events ?? []) ctx.ui.dialogue.addNarration(line);
                if (!res.ok && res.reason) ctx.ui.dialogue.addNarration(`${res.reason}.`);
                if (res.opened) {
                  ctx.ui.dialogue.setChips([
                    {
                      label: 'Step inside',
                      onPick: () => {
                        ctx.ui.dialogue.close();
                        void enterBuilding(slot, lotIdx);
                      },
                    },
                    { label: 'Slip away', onPick: () => ctx.ui.dialogue.close() },
                  ]);
                } else {
                  ctx.ui.dialogue.setChips([
                    { label: 'Leave it', onPick: () => ctx.ui.dialogue.close() },
                  ]);
                }
              } catch {
                ctx.ui.dialogue.close();
              }
            })();
          },
        });
      }
      chips.push({ label: 'Leave it', onPick: () => ctx.ui.dialogue.close() });
      ctx.ui.dialogue.setChips(chips);
    };

    /** Proactive front-door knock from the street/building menu. */
    const knockBuilding = async (slot: LayoutBuilding, lotIdx: number): Promise<void> => {
      if (ctx.ui.fight.live) {
        ctx.ui.pushEvent('(Not with a fight on your hands.)');
        return;
      }
      if (isMarketLot(slot) || NO_DOOR_PLOT_STATES.includes(slot.plot_state ?? '')) return;
      const sid = slot.structure_id || await raiseLot(slot, lotIdx);
      if (!sid) return;
      try {
        answerFrontKnock(await ctx.api.knock(sid), slot, lotIdx);
      } catch (err) {
        console.warn(`[settlement] knock on '${slot.name}' (${sid}) failed:`, err);
        ctx.ui.pushEvent(`(${calledOf(slot, lotIdx)} — no one comes to the door.)`);
      }
    };

    /** The lot's Structure, raised now when the world has none yet (its id, or null). */
    const raiseLot = async (slot: LayoutBuilding, lotIdx: number): Promise<string | null> => {
      // (estates-scene2 review B1) a hamlet cottage the server has not raised yet: never the fort's lot by its index
      if (slot.hamlet_lot) {
        ctx.ui.pushEvent(`(${calledOf(slot, lotIdx)} — the door is fast.)`);
        return null;
      }
      if (pendingLots.has(lotIdx)) return null;
      // Lazy world: this lot has no structure yet — the backend raises
      // it (interior + household, ~0.1s) and hands back the id.
      pendingLots.add(lotIdx);
      ctx.ui.pushEvent(`(${calledOf(slot, lotIdx)} — waking the household…)`);
      try {
        // (PLAN_CT2 T6b) a town castle's lot rises under its FORT, by its index in the fort's layout (T4b)
        const fort = slot.fort_lot && slot.fort_id && Number.isInteger(slot.fort_lot_index)
          ? { id: slot.fort_id, lot: slot.fort_lot_index as number } : null;
        const lot = await ctx.api.settlementLot(payload.settlement.id, fort ? fort.lot : lotIdx, fort?.id);
        raisedAs(payload, slot, lotIdx, lot.structure_id);
        console.info(`[settlement] materialized lot ${lotIdx} '${slot.name}' -> ${lot.structure_id}`);
        return lot.structure_id;
      } catch (err) {
        console.error(`[settlement] lot ${lotIdx} materialization failed:`, err);
        ctx.ui.pushEvent(`(${calledOf(slot, lotIdx)} won't open its door — is the backend awake?)`);
        return null;
      } finally {
        pendingLots.delete(lotIdx);
      }
    };
    // Resolves true once he crossed (a follow through the door asks: sim/ledWalk).
    const enterBuilding = async (slot: LayoutBuilding, lotIdx: number,
                                 opts: { trespass?: boolean; following_lead?: boolean } = {}): Promise<boolean> => {
      // NO DOOR MID-FIGHT (on-foot P2.2b guard 2): a fight at the tavern door must not dispose the
      // street under a live FightStrip; the door stays shut and the fight goes on.
      if (ctx.ui.fight.live) {
        // (the keep's own refusal for a bed mid-fight - sleepHere - in the same feed)
        ctx.ui.pushEvent('(Not with a fight on your hands.)');
        return false;
      }
      // (MKT-b) "in" at the market (a walk's or a lead's end, the folio's Walk to...) is onto its square,
      // then stepped onto as ground the scene draws (MKT gate C5: a walk-together or a lead to it settles on his
      // pose there - no lot raised for it, `lot:<i>` names it as well as its Structure id)
      if (isMarketLot(slot)) {
        const m = hooks.presence?.market;
        if (!m || !(await m.walk(slot.x, slot.z))) return false;
        return m.arrive(slot.structure_id || `lot:${lotIdx}`, !!opts.following_lead);
      }
      const sid = slot.structure_id || await raiseLot(slot, lotIdx);
      if (!sid) return false;
      // Entering IS a move (movement overhaul W5): when you stand in these
      // streets, the door click relocates you to the entrance hall
      // server-side BEFORE the interior loads — the roster is live on
      // first paint and the old "(You are not in X — use Travel here)"
      // can never fire for a door you physically walked through.
      const into = sid;
      const presence = hooks.presence;
      if (presence) {
        // The street's last metres are billed under the STREET's ref before
        // the ground changes (WalkMeter.settle: a report landing after the
        // move would write street coordinates into the hall's pose).
        let travelled = false;
        try {
          // (PLAN_SALLY) the bailey's door into the free town (castle stage) is a sally: the siege's 423s are the
          // sally port's (asked, said, or seen), split from a door's own bar or lock (offerBarredFrontDoor below).
          // Through the ONE crossing (core/tierCrossing, on-foot P1.3): its events, and the talk he walks in
          // with carried through the door when the travel kept it.
          console.info(`[settlement] enter '${slot.name}' (${into})`);
          // (following_lead: in behind his guide - the server carries the guide in with him)
          const crossed = await crossToTier(ctx, {
            settle: () => presence.settleWalk(),
            travel: (c) => ctx.api.travel(into, {
              trespass: !!opts.trespass, sally_confirm: c, following_lead: !!opts.following_lead }),
            toName: calledOf(slot, lotIdx),
            onTravelled: () => {
              travelled = true;
              // He stepped inside: the place is known (the server learns it too
              // as the building loads; reported anyway, idempotent - Towns M6 P10).
              known.learn([lotIdx], 'enter');
            },
            to: 'interior',
            // The server named the room this door opens into — the interior
            // stands your wisp there immediately, ahead of the roster.
            params: (t) => ({ id: into, enteredRoomId: t.room_id }),
            transition: { descendTo: [slot.x, slot.z] },
          });
          return crossed === true;   // crossed, or the siege kept him out (its line said)
        } catch (err) {
          if (travelled) {
            // He moved and the new scene failed: never a second walk in.
            console.error('[settlement] entering failed after the move:', err);
            return false;
          }
          const e = err as Error & {
            status?: number;
            detail?: {
              narration?: string;
              can_knock?: boolean;
              room_id?: string;
              too_far?: boolean;
              kind?: DoorRefusalKind | null;
              can_trespass?: boolean;
            };
          };
          if (e.status === 423 && e.detail) {
            offerBarredFrontDoor(slot, lotIdx, e.detail);
            return false;
          }
          // 409 (a journey away) or a hiccup: fall through to the look —
          // the interior boot re-syncs presence authoritatively anyway.
          console.warn(`[settlement] enter move fell back to a look:`, err);
        }
      }
      console.info(`[settlement] enter '${slot.name}' (${into})`);
      await ctx.goto('interior', { id: into }, { descendTo: [slot.x, slot.z] });
      return true;
    };
    hooks.enterBy = (placeId, opts = {}) => {
      // (by its Structure id, or the `lot:<i>` a chip armed before it was raised)
      const lot = layout.buildings.findIndex((b, i) => b.structure_id === placeId || `lot:${i}` === placeId);
      return lot < 0 ? Promise.resolve(false) : enterBuilding(layout.buildings[lot], lot, opts);
    };

    // A small card of what anyone can see from the street: the trade, the
    // quarter — and once the household is real, who keeps it (names arrive
    // met-masked from the server, so "A miller" stays a miller).
    const showBuildingCard = (slot: LayoutBuilding, lotIdx: number): void => {
      void (async () => {
        const sheet: Record<string, unknown> = {
          trade: slot.district || '—',
          quarter: payload.settlement.name,
        };
        // A strange town's unlearned lot (Towns M6 P10): only what the street
        // shows — no keeper, no household by trade ("A baker ×2" names it),
        // no building name from the server. Learned at its door.
        if (!known.has(lotIdx)) {
          sheet.household = 'You have not been to its door.';
          ctx.ui.card.show(UNLEARNED_CALLED, sheet);
          return;
        }
        if (!slot.structure_id) {
          sheet.household = 'None you have called upon.';
          ctx.ui.card.show(slotCalled(slot), sheet);
          return;
        }
        // A fallen or burnt house keeps its structure id, but the server serves a ruin's rooms
        // no more (410, world_api get_building): the card is the street's facts alone (fix round, L652).
        if (NO_DOOR_PLOT_STATES.includes(slot.plot_state ?? '')) {
          sheet.household = plotStateLine(slot);
          ctx.ui.card.show(slotCalled(slot), sheet);
          return;
        }
        ctx.ui.card.showLoading(slotCalled(slot));
        try {
          const b = await ctx.api.building(slot.structure_id);
          sheet.rooms = b.rooms.length;
          // THE HOUSEHOLD (bug inbox 10-21): it was the first eight rows in id
          // order — a jumble of names and "A castellan's hand" twice. Now: how
          // many live here, the souls you know by name, and the rest counted
          // by what they look to be.
          if (!b.occupants.length) {
            sheet.household = 'Nobody home';
          } else {
            sheet.residents = b.occupants.length;
            const known = b.occupants
              .filter((o) => o.met && o.named)
              .map((o) => o.name)
              .sort((x, y) => x.localeCompare(y));
            const seen = new Map<string, number>();
            for (const o of b.occupants) {
              if (o.met && o.named) continue;
              const k = o.name.replace(/^(a|an)\s+/i, '');
              seen.set(k, (seen.get(k) ?? 0) + 1);
            }
            const others = [...seen]
              .sort((x, y) => y[1] - x[1] || x[0].localeCompare(y[0]))
              .map(([k, n]) => {
                const label = k.charAt(0).toUpperCase() + k.slice(1);
                return n > 1 ? `${label} ×${n}` : label;
              });
            sheet['known to you'] = known.length ? known : 'None yet';
            if (others.length) sheet.besides = others;
          }
          ctx.ui.card.show(slot.title || b.building.name || slot.name, sheet);
        } catch (err) {
          ctx.ui.card.show(slotCalled(slot), sheet); // the street facts still stand
          console.error('[settlement] building card failed:', err);
        }
      })();
    };

    // The door each lot answers at — keyed by structure id once linked, else
    // by lot index (the payload's doors dict speaks both).
    const doorOf = (slot: LayoutBuilding, lotIdx: number): [number, number] | null =>
      payload.doors[slot.structure_id || `lot:${lotIdx}`] ?? null;
    // A charter shop keeps a counter (finances M2): by its trade words, never
    // a house (the server is the truth; this only keeps a house's menu quiet).
    // The one reading of a slot (render/townTrades.ts) the signs, the names
    // in the air and the directory ask too, so they cannot disagree.
    const looksLikeShop = (slot: LayoutBuilding): boolean => tradeLooksLikeShop(slot);

    // Right-click on a building: its menu, in BOTH modes. Registered before
    // presence mode's own handler; the unfiltered pick catches wisps first,
    // and each handler only speaks when the pick is truly its own.
    onRightClick(scene, (ev, pick) => {
      // (MKT gate C1) a market stall under the pointer answers first - its menu, never the house behind it, and
      // presence mode's "Walk here" for the ground behind it stands back (STALL_CLICKS)
      const hitStall = stallAtPointer(pick);
      if (hitStall) {
        STALL_CLICKS.add(ev);
        const m = marketCard(hitStall.slot, hitStall.lotIdx, hitStall.stall, null);
        ctx.ui.contextMenu.show(ev.clientX, ev.clientY, m.name, m.actions.map((a) => ({ label: a.label, action: a.run })));
        return;
      }
      if (pick?.pickedMesh !== bodySource || (pick?.thinInstanceIndex ?? -1) < 0) return;
      const slot = bodySlots[pick.thinInstanceIndex];
      const lotIdx = bodyLotIndex[pick.thinInstanceIndex] ?? pick.thinInstanceIndex;
      // Journey planning: the town is a chart — right-click aims the road,
      // down to a single door. Unbuilt lots aim at the settlement instead
      // (no waking a household for a plan that may be cancelled); the pick
      // then surfaces to the overworld where the route draws itself.
      if (planSession.active) {
        const s = planSession.state;
        const aim = (t: { id: string; name: string }) => {
          if (s.pickingVia) planSession.setVia(t);
          else planSession.setDestination(t);
          void ctx.goto('overworld', {}, { ascend: true });
        };
        const verb = s.pickingVia ? 'By way of' : 'Set destination';
        const items: { label: string; action: () => void }[] = [];
        // (A strange town's unlearned lot: no door to aim at by a name he has
        // not read - the town itself is the destination.)
        // (Nor at a ruin's door: a fallen or burnt house keeps its id, but nothing stands there.)
        if (slot.structure_id && known.has(lotIdx) && !NO_DOOR_PLOT_STATES.includes(slot.plot_state ?? '')) {
          items.push({
            label: `${verb} — ${slotCalled(slot)}`,
            action: () => aim({ id: slot.structure_id, name: slotCalled(slot) }),
          });
        }
        items.push({
          label: `${verb} — ${payload.settlement.name}`,
          action: () => aim({ id: payload.settlement.id, name: payload.settlement.name }),
        });
        ctx.ui.contextMenu.show(ev.clientX, ev.clientY, calledOf(slot, lotIdx), items);
        return;
      }
      // THE CARD'S ACTIONS AS A MENU (the one entry rule, bug inbox 10-21 eve):
      // the same list a left click's card shows, lead first.
      ctx.ui.contextMenu.show(
        ev.clientX, ev.clientY, calledOf(slot, lotIdx),
        buildingActions(slot, lotIdx).map((a) => ({ label: a.label, action: a.run })),
      );
    });
    const card = new PlaceCard(ctx.ui.root);
    scene.onDisposeObservable.add(() => card.dispose());
    onLeftTap(scene, (ev, plain) => {
      const pmd = plain?.hit ? plain.pickedMesh?.metadata as {
        marketCross?: { x: number; z: number };
        townWell?: { x: number; z: number };
        courtyardWell?: { x: number; z: number };
      } | null : null;
      const showProp = (id: string, name: string, line: string, actions: PlaceCardAction[]) => {
        const at = { x: ev.clientX, y: ev.clientY };
        const again = card.secondClick(id, at);
        if (again) again();
        else card.show({ id, name, kind: 'Town landmark', where: `in ${payload.settlement.name}`, line, actions }, at);
      };
      if (pmd?.marketCross && hooks.presence) {
        const mc = pmd.marketCross;
        showProp('prop:cross', 'Market Cross & Notice Board', 'Posted market notices, staple prices, and wholesale trade.', [
          { label: 'Read notice board', primary: true, run: () => hooks.openMarketBoard?.(mc.x, mc.z) },
          { label: 'Walk to the cross', run: () => void hooks.presence?.market?.walk(mc.x, mc.z) },
        ]);
        return;
      }
      const well = pmd?.courtyardWell ?? pmd?.townWell;
      if (well && hooks.presence) {
        const wash = washStainsItem(ctx.ui.hud.allStained(), ctx.api, (m) => ctx.ui.pushEvent(m), () => void ctx.ui.hud.refresh(), (d, t) => ctx.ui.setClock(d, t));
        const actions: PlaceCardAction[] = [
          { label: 'Draw water & drink', primary: true, run: () => hooks.drinkAtWell?.(well.x, well.z) },
          ...(wash?.action ? [{ label: wash.label, run: () => hooks.washAtWell?.(well.x, well.z, wash.action!) }] : []),
          { label: 'Walk to the well', run: () => void hooks.presence?.market?.walk(well.x, well.z) },
        ];
        showProp(`prop:well:${Math.round(well.x)}`, pmd?.courtyardWell ? 'Courtyard Well' : 'Town Well',
          'A stone well drawing cold groundwater.', actions);
        return;
      }
      const hitStall = stallAtPointer(plain);
      if (hitStall) {
        const sid = `stall:${hitStall.stall}`;
        const at = { x: ev.clientX, y: ev.clientY };
        const again = card.secondClick(sid, at);
        if (again) {
          again();
          return;
        }
        const m = marketCard(hitStall.slot, hitStall.lotIdx, hitStall.stall, null);
        card.show({ id: sid, name: m.name, kind: 'Market stall', where: `in ${payload.settlement.name}`,
          line: m.line, actions: m.actions }, at);
        return;
      }
      const pick = scene.pick(scene.pointerX, scene.pointerY, (m) => m === bodySource);
      if (!pick?.hit || pick.thinInstanceIndex < 0) return;
      const near = scene.pick(scene.pointerX, scene.pointerY);
      if (near?.hit && (near.pickedMesh?.metadata as { lifeNpc?: unknown } | null)?.lifeNpc) return;
      if (near?.hit && (near.pickedMesh?.metadata as { station?: unknown } | null)?.station) return;
      { const nmd = near?.hit ? near.pickedMesh?.metadata as { selfWisp?: unknown; body?: unknown } | null : null;
        if (nmd?.selfWisp || nmd?.body) return; }
      const slot = bodySlots[pick.thinInstanceIndex];
      if (!slot) return;
      const lotIdx = bodyLotIndex[pick.thinInstanceIndex] ?? pick.thinInstanceIndex;
      const id = `lot:${lotIdx}`;
      const pointer = { x: ev.clientX, y: ev.clientY };
      const again = card.secondClick(id, pointer);
      if (again) {
        again();
        return;
      }
      // A strange town's unlearned lot (Towns M6 P10): its quarter and its
      // outward look only — not its name, its trade, nor whether it keeps a
      // counter. Its sign is read at its door.
      const isKnown = known.has(lotIdx);
      const shop = isKnown && looksLikeShop(slot);
      card.show({
        id,
        name: calledOf(slot, lotIdx),
        // A building with its own name says what it is above it ("Bakery"
        // over "Dewi's Bakery"); one without reads its quarter, as before.
        kind: isKnown && slot.title ? townTradeOf(slot).kind : (slot.district || 'Building'),
        where: `in ${payload.settlement.name}`,
        line: NO_DOOR_PLOT_STATES.includes(slot.plot_state ?? '') ? plotStateLine(slot)
          : !isKnown ? 'One of the town\'s buildings. You have not read its sign.'
          : shop
            ? 'A shop: go in, and see the wares at its counter.'
            : 'One of the town\'s buildings, its household behind the door.',
        note: !isKnown || slot.structure_id ? undefined : 'None here you have called upon.',
        actions: buildingActions(slot, lotIdx),
      }, pointer);
    });
    /** A building's actions, its card's and its right-click menu's alike:
     *  the way in first (Enter where you stand in these streets, Look inside
     *  from afar), then the walk, the household. */
    function buildingActions(slot: LayoutBuilding, lotIdx: number): PlaceCardAction[] {
      const door = doorOf(slot, lotIdx);
      const out: PlaceCardAction[] = [];
      // (OPEN_ITEMS town layout v2) a spare plot, or a fallen or burnt house, has no door: the
      // server answers its lot with a 400 (generate_on_demand: "Nothing stands on this plot") and
      // a ruin's rooms with a 410, so no Enter, Look inside or walk to a door is offered
      const noDoor = NO_DOOR_PLOT_STATES.includes(slot.plot_state ?? '');
      // SHOPPING HAPPENS INSIDE THE SHOP (user 11-11): no counter from the street. A shop's
      // wares are seen at its counter, or asked of its keeper, once he has gone in.
      const presence = hooks.presence;
      if (presence) {
        if (noDoor) {
          if (slot.plot_state === 'building' || slot.plot_state === 'abandoned') {
            out.push({
              label: 'Inspect the works…', primary: true,
              run: () => openSiteInspection(ctx.api, ctx.ui, { siteId: slot.fort_lot && slot.fort_id ? slot.fort_id : payload.settlement.id, countyId: payload.county?.id, title: calledOf(slot, lotIdx) }),
            });
          }
        } else if (door) {
          out.push({
            label: 'Enter',
            primary: true,
            run: () =>
              void (async () => {
                // In a talk: the walk chip, in at this door (core/walkGate); the turn's verdict walks it.
                // A lot the server's layout cannot find by its index (a town castle's, a hamlet's,
                // an estate's mill: the client's own) is raised first, and the chip names its
                // Structure (w1 review U4) - never a `lot:<i>` the server reads as another lot.
                if (ctx.ui.dialogue.inLiveParley) {
                  const own = slot.fort_lot || slot.hamlet_lot || slot.estate_mill;
                  const id = slot.structure_id || (own ? await raiseLot(slot, lotIdx) : `lot:${lotIdx}`);
                  if (!id) return;
                  if (presence.armWalk(id, calledOf(slot, lotIdx),
                    `Walk to ${calledOf(slot, lotIdx)}`, { x: door[0], z: door[1], via: 'door' })) return;
                }
                // OI-783: announce the walk on long approaches rather than opening prematurely
                if ((presence.distTo?.(door[0], door[1]) ?? 0) > 8) {
                  ctx.ui.pushEvent(`(Walking to ${calledOf(slot, lotIdx)}…)`);
                }
                // the walk pays its minutes; a walk cut short enters nothing
                if (!(await presence.strollTo(door[0], door[1]))) return;
                await enterBuilding(slot, lotIdx);
              })(),
          });
          if (!isMarketLot(slot)) {
            out.push({
              label: 'Knock',
              run: () =>
                void (async () => {
                  if (ctx.ui.fight.live) {
                    ctx.ui.pushEvent('(Not with a fight on your hands.)');
                    return;
                  }
                  if (ctx.ui.dialogue.inLiveParley) {
                    if ((presence.distTo?.(door[0], door[1]) ?? 0) > 4
                        && presence.armWalk(payload.settlement.id, payload.settlement.name,
                          `Walk to ${calledOf(slot, lotIdx)}`, { x: door[0], z: door[1], via: 'floor' },
                          () => void knockBuilding(slot, lotIdx))) {
                      return;
                    }
                    await knockBuilding(slot, lotIdx);
                    return;
                  }
                  if ((presence.distTo?.(door[0], door[1]) ?? 0) > 8) {
                    ctx.ui.pushEvent(`(Walking to ${calledOf(slot, lotIdx)}…)`);
                  }
                  if (!(await presence.strollTo(door[0], door[1]))) return;
                  await knockBuilding(slot, lotIdx);
                })(),
            });
          }
          out.push({
            label: 'Walk to the door',
            run: () => {
              if (presence.armWalk(payload.settlement.id, payload.settlement.name, 'Walk to the door',
                { x: door[0], z: door[1], via: 'floor' })) return;
              void presence.strollTo(door[0], door[1]);
            },
          });
        } else {
          out.push({
            label: 'Enter',
            primary: true,
            run: () => {
              // no door to walk to: never in from where he stands mid-talk (the walk gate, U4)
              if (ctx.ui.dialogue.inLiveParley) ctx.ui.pushEvent('(You cannot find the way there from here.)');
              else void enterBuilding(slot, lotIdx);
            },
          });
        }
      } else {
        // Seen from afar: the spyglass may peer inside (the interior tier
        // keeps its own fog of war), or lay a course here for a real journey.
        // Not into a strange town's place he has never found (Towns M6 P10):
        // from afar he sees only what he already knows.
        if (known.has(lotIdx) && !noDoor) {
          out.push({ label: 'Look inside', primary: true, run: () => void enterBuilding(slot, lotIdx) });
        }
        out.push({
          label: 'Plan travel here',
          run: () =>
            ctx.ui.tripPlanner.open({
              destinationId: payload.settlement.id,
              destinationName: payload.settlement.name,
            }),
        });
      }
      // the street's facts and who keeps it (the old "About this place")
      out.push({ label: 'The household', run: () => showBuildingCard(slot, lotIdx) });
      return out;
    }
    scene.onKeyboardObservable.add((k) => {
      if (k.type !== KeyboardEventTypes.KEYDOWN) return;
      if (document.body.classList.contains('map-overlay-open')) return;
      const key = k.event.key;
      // Escape does NOT leave a conversation — it means "pause" here as it does
      // everywhere else, and MenuManager owns it. Backspace ascends a tier,
      // closing any parley on the way. A parley close goes through the ONE path
      // (closeActiveParley → POST /api/parley/leave, then onEnded →
      // endEngagement). The manual sovereign:parley-ended dispatch remains ONLY
      // for the fallback, non-parley case — a live parley's close reaches
      // endEngagement through its own onEnded hook.
      // An open building card is the top layer: Backspace puts it away first.
      if (key === 'Backspace' && card.isOpen) {
        card.hide();
        return;
      }
      // A minimized talk restores before anything closes — the chip is a layer.
      if ((key === 'Escape' || key === 'Backspace') && ctx.ui.dialogue.isMinimized) {
        ctx.ui.dialogue.restore();
        return;
      }
      if (key === 'Backspace') {
        if (ctx.ui.dialogue.isOpen) {
          // Leave the conversation first; ascend on the next press.
          if (!closeActiveParley()) {
            ctx.ui.dialogue.close();
            window.dispatchEvent(new Event('sovereign:parley-ended'));
          }
          ctx.ui.bubbles.clear();
          return;
        }
        if (payload.county) void ctx.goto('county', { id: payload.county.id }, { ascend: true });
        else void ctx.goto('overworld', {}, { ascend: true });
      }
    });

    // --- camera + mood ------------------------------------------------------
    const c = size / 2;
    // (E6 review) an estate's opening view is its castle (its keep, often 200-300 m off the map's middle), not the fields
    const seat = isEstate(layout) ? layout.buildings.find((b) => b.fort_lot && b.name === 'Keep') : undefined;
    const [tx, tz] = seat ? [seat.x, seat.z] : [c, c];
    // CLOSE, AS IN THE KEEP (bug 20261202-221551): the eye comes to a body as near as it does indoors and looks at
    // it at body height (HUMAN_CLOSE), so a woman he talks to in the street can be seen; the town's far limits and its
    // street pitch (betaClose) stay its own. What the old 13 m floor kept by being far, kept here by its own means: the
    // eye never stands in or behind a house when close (eyeBlocked: a building's body, below its roofs, inside the old
    // 13 m), and a dive into a door still ends 13 m out (descendRadius), outside the walls it would go through.
    const TOWN_CLEAR_M = 13;
    /** A house's body to the eye: inside its footprint, below where any roof but a tower's or a spire's ends. */
    const HOUSE_TOP_M = 10;
    const rig = new CameraRig(scene, {
      target: new Vector3(tx, groundAt(tx, tz) + HUMAN_CLOSE.focusY, tz),
      radius: seat ? 200 : size * 0.52,
      minRadius: HUMAN_CLOSE.minRadius,
      maxRadius: size * 1.1,
      betaClose: 1.05,
      betaFar: 0.38,
      panBounds: { minX: 0, maxX: size, minZ: 0, maxZ: size },
      heightAt: (x, z) => Math.max(0, groundAt(x, z)) + HUMAN_CLOSE.focusY,
      minZ: HUMAN_CLOSE.minZ,
      // the open country runs to ~3.2 km and its sky dome rides at 90% of the far plane
      ...(wild ? { maxZ: Math.max(1600, wild.span * 1.8) } : {}),
      descendRadius: TOWN_CLEAR_M * 1.05,
      eyeGuardRadius: TOWN_CLEAR_M,
      eyeBlocked: (x, y, z) => field.footAt(x, z) < 0.3 && y - groundAt(x, z) < HOUSE_TOP_M,
    });
    // MERGE, never assign: a wholesale `scene.metadata = { rig }` drops the
    // atmosphere handle, after which atmosphereOf() returns null for the rest
    // of the scene's life with no error — the world lights and the people
    // stay flat.
    Object.assign((scene.metadata ??= {}), { rig });

    // --- a town you can read (Living Towns WP-F) ----------------------------
    // Names in the air (held Z, or the HUD toggle) and the town's directory,
    // both over the same one reading of each slot (render/townTrades.ts).
    if (layout.kind !== 'castle_grounds' && !isEstate(layout)) {
      this.installTownReading(ctx, scene, payload, built, groundAt, rig, gui, hoverRing, hoverText, hooks);
    }

    // --- sun shadows -------------------------------------------------------
    //
    // The caster list is written out by hand, and it is the SILHOUETTE list,
    // not everything in the town: what a person recognises as a shadow here
    // is a roofline across a street and a tower across a courtyard. Ground
    // clutter (door marks, wares, well kerbs) casts nothing worth the
    // rasterisation — thin instances get no per-instance culling in the
    // explicit-renderList path, so all 400 of a bucket are drawn into every
    // cascade whether or not any of them are on screen.
    //
    // Receivers are equally deliberate and equally easy to forget:
    // receiveShadows defaults to FALSE, so a perfect caster list with no
    // receivers renders nothing and reads as a broken shadow map.
    // The builder names both lists (render/settlementBuildings.ts): bodies,
    // roofs, walls, drums and the stone trim cast; windows, doors, batters
    // and gable ends never do.
    const sunGen = installSunShadows(scene, atmosphereOf(scene)?.sun ?? null, {
      tier: 'settlement',
      extent: size,
      centre: { x: size / 2, z: size / 2 },
      casters: [...built.casters, ...dressing.casters, ...courtPieces, ...(wild?.view.shadowCasters() ?? [])],
      // The ground and the things standing on it: a tower's shadow has to
      // fall across the roof it reaches as well as across the grass.
      receivers: [...(terrain ? [terrain] : []), ...(wild?.view.groundMeshes ?? []), ...built.receivers, ...dressing.receivers, ...courtPieces],
      // (ct2-water) on the open country the wild POIs' light bias (InteriorTier's): its cascades follow the eye over the
      // whole map (followShadowReach), and the town's 0.008/0.02, a fraction of each cascade's depth, set a wall's or
      // a palisade's shadow off its foot by a strip of lit grass (user, round 4 ct26: "doesn't meet the ground")
      ...(wild ? { bias: 0.002, normalBias: 0.006 } : {}),
    });
    // (PLAN_CT2 R6) on the open country the shadows reach every caster in view, not the square's 1.6 x size
    // (a straight cut across a wide view's far trees: wild/index.ts followShadowReach)
    if (sunGen && wild) followShadowReach(scene, sunGen, wild.view.casterBox, sunGen.shadowMaxZ);

    // The conversation camera borrows this rig for the length of a parley.
    // Bound here rather than reaching through scene.metadata later, so the
    // handoff is visible at the place the rig is made — and released on
    // dispose, or a dead scene's rig would outlive its scene.
    cinematicCamera.bind(rig);
    scene.onBeforeRenderObservable.add(() => cinematicCamera.update());
    scene.onDisposeObservable.add(() => cinematicCamera.bind(null));

    // Fog colour, mode and distances all belong to the atmosphere now — it is
    // the only thing that can keep them agreeing with the sky and with the
    // people standing in them.
    // (over the open country's whole map, or its far side is clear and the edge shows)
    atmosphereOf(scene)?.setScale(wild ? wild.span : size);

    const isCastle = layout.kind === 'castle_grounds' || isEstate(layout);
    const linked = layout.buildings.filter((b) => b.structure_id).length;
    ctx.ui.setBanner(
      payload.settlement.name,
      isCastle
        ? `Tier III · Castle grounds — ${doorEntries.length} doors within the walls`
        : `Tier III · ${payload.settlement.type} — ${layout.buildings.length} buildings · ${doorEntries.length} doors`,
    );
    const crumbs = [
      {
        label: 'The Known World',
        action: () => {
          emitTutorialAction('open_map_overlay');
          void ctx.goto('overworld', {}, { ascend: true });
        },
      },
    ];
    if (payload.county) {
      const countyId = payload.county.id;
      crumbs.push({
        label: payload.county.name,
        action: () => {
          emitTutorialAction('open_map_overlay');
          void ctx.goto('county', { id: countyId }, { ascend: true });
        },
      });
    }
    crumbs.push({ label: payload.settlement.name } as (typeof crumbs)[number]);
    ctx.ui.setBreadcrumb(crumbs);
    console.info(
      `[settlement] ${payload.settlement.name}: ${layout.buildings.length} slots, ${linked} linked, ` +
        `${doorEntries.length} doors, ${layout.roads.length} road segments${payload.generated ? ' (freshly generated)' : ''}`,
    );
    return hooks;
  }

  /**
   * A TOWN YOU CAN READ (Living Towns WP-F; the owner rode into a town of
   * 515 buildings and could not tell where the shops were). The hanging
   * signs are drawn in build(); this lays the other two over the same one
   * reading of each slot (render/townTrades.ts): the names in the air
   * (ui/TownLabels.ts) and the town's directory (ui/TownDirectory.ts), whose
   * rows ring a building on hover, turn the camera to it and mark it on a
   * click, and walk the lord to its door on a second click — only while he
   * stands in these streets (`hooks.presence`, filled in later by
   * addPresence, so it is read at click time).
   */
  private installTownReading(
    ctx: TierContext,
    scene: Scene,
    payload: SettlementPayload,
    built: StructureOutput,
    groundAt: (x: number, z: number) => number,
    rig: CameraRig,
    gui: AdvancedDynamicTexture,
    hoverRing: { show(x: number, y: number, z: number, d: number): void; hide(): void; mat: StandardMaterial },
    hoverText: TextBlock,
    hooks: StreetHooks,
  ): void {
    const layout = payload.layout;
    const townKey = payload.settlement.id;
    // The roof's top per lot: its hearth's ridge or chimney mouth.
    const top = new Map<number, number>();
    for (const h of built.hearths) top.set(h.lot, Math.max(top.get(h.lot) ?? -Infinity, h.y));
    // ...or its own top where it has no roof to smoke from (a town's watchtower: over its merlons)
    for (const [lot, y] of built.lotTops) top.set(lot, Math.max(top.get(lot) ?? -Infinity, y));
    // The town's middle: its market square when it has one.
    // In a strange town the market is named only once he knows it (Towns M6
    // P10): until then the bearings are taken from the town's middle.
    const marketIdx = layout.buildings.findIndex((b) => townTradeOf(b).kind === 'Market square');
    const doorOf = (lot: number): [number, number] | null => {
      const slot = layout.buildings[lot];
      const d = payload.doors[slot.structure_id || `lot:${lot}`] ?? payload.doors[`lot:${lot}`] ?? null;
      return d ?? (lot === marketIdx ? [slot.x, slot.z] : null);
    };
    const DIRS = ['east', 'north-east', 'north', 'north-west', 'west', 'south-west', 'south', 'south-east'];
    const whereOf = (lot: number): string => {
      const mid = marketIdx >= 0 && hooks.known.has(marketIdx) ? layout.buildings[marketIdx] : null;
      const cx = mid ? mid.x : layout.size / 2;
      const cz = mid ? mid.z : layout.size / 2;
      const midName = mid ? 'the market' : "the town's middle";
      const b = layout.buildings[lot];
      if (lot === marketIdx) return 'the heart of the town';
      const dx = b.x - cx;
      const dz = b.z - cz;
      const d = Math.hypot(dx, dz);
      if (d < 38) return mid ? 'on the market square' : "in the town's middle";
      // +Z is up the screen from the tier's opening view: north.
      const k = ((Math.round(Math.atan2(dz, dx) / (Math.PI / 4)) % 8) + 8) % 8;
      return `${DIRS[k]} of ${midName}, ${Math.round(d / 0.8 / 10) * 10} paces`;
    };

    const sites: TownLabelSite[] = [];
    const places: TownPlace[] = [];
    layout.buildings.forEach((b, lot) => {
      const trade = townTradeOf(b);
      if (!trade.working) return;
      const ground = groundAt(b.x, b.z);
      const y = (top.get(lot) ?? ground + 3) + 2.2;
      sites.push({ lot, name: slotCalled(b), trade, x: b.x, y, z: b.z });
      places.push({ lot, name: slotCalled(b), trade, where: whereOf(lot), door: doorOf(lot) });
    });

    const labels = new TownLabels(scene, ctx.ui.root, sites, townKey);
    hooks.setStallLabels = (s) => labels.setDynamicSites(s);

    // The mark a directory pick leaves on its building: crisp diameter-matched torus (CountyTier.ts:682).
    const markAnchor = new TransformNode('townMarkAnchor', scene);
    let markMesh: Mesh | null = null;
    let markD = -1;
    const markText = makeWorldLabel(gui, 'townMarkText', '', {
      fontSize: 15, color: '#F0C86E', outlineColor: 'rgba(20, 15, 8, 0.9)', linkOffsetY: -28,
    });
    markText.linkWithMesh(markAnchor);
    const ring = (which: 'hover' | 'mark', lot: number) => {
      const b = layout.buildings[lot];
      const d = Math.max(b.w, b.l) * 1.25;
      const y = groundAt(b.x, b.z) + 0.35;
      if (which === 'hover') { hoverRing.show(b.x, y, b.z, d); return; }
      if (!markMesh || Math.abs(d - markD) > 0.25) {
        markMesh?.dispose();
        markMesh = MeshBuilder.CreateTorus('townMark', { diameter: d, thickness: Math.min(0.24, 0.06 + d * 0.012), tessellation: 40 }, scene);
        markMesh.material = hoverRing.mat;
        markMesh.isPickable = false;
        markD = d;
      }
      markMesh.setEnabled(true);
      markMesh.position.set(b.x, y, b.z);
      markAnchor.position.set(b.x, y, b.z);
    };
    let marked: number | null = null;
    /** The lot whose door a directory walk is under way to. */
    let walkingTo: number | null = null;

    const dir = new TownDirectory(ctx.ui.root, payload.settlement.name, places, {
      hover: (lot) => {
        if (lot === null || lot === marked) {
          hoverRing.hide();
          hoverText.text = '';
          return;
        }
        ring('hover', lot);
        hoverText.text = slotCalled(layout.buildings[lot]).toUpperCase();
      },
      show: (lot) => {
        marked = lot;
        ring('mark', lot);
        markText.text = slotCalled(layout.buildings[lot]).toUpperCase();
        hoverRing.hide();
        hoverText.text = '';
        const b = layout.buildings[lot];
        const r = Math.min(70, Math.max(34, rig.camera.radius));
        rig.moveTo(new Vector3(b.x, groundAt(b.x, b.z), b.z), r);
      },
      // The walk is lent only while he stands in these streets (presence is
      // set up after build(), so it is asked when the card opens and on click).
      canWalk: () => hooks.presence !== null,
      charting: () => planSession.active,
      // In a talk it ARMS the walk chip, to its door as the card's own 'Walk to the door'
      // (core/walkGate; on-foot P1.4c R15: it refused) - the one on his arm walks with him on
      // the turn's verdict. Any other box open: no walk. A second click on a door already being
      // walked to asks nothing new (strollTo bills the walk's minutes from where he stands at
      // the call). A pre-empted walk resolves too.
      walk: (lot) => {
        const door = doorOf(lot);
        if (!door || !hooks.presence) return;
        const called = slotCalled(layout.buildings[lot]);
        if (hooks.presence.armWalk(payload.settlement.id, payload.settlement.name, `Walk to ${called}`,
          { x: door[0], z: door[1], via: 'floor' })) return;
        if ((ctx.ui.dialogue.isOpen && !ctx.ui.dialogue.isEnded) || walkingTo === lot) return;
        walkingTo = lot;
        void hooks.presence.strollTo(door[0], door[1]).finally(() => {
          if (walkingTo === lot) walkingTo = null;
        });
      },
      toggleNames: () => labels.toggle(),
      namesShown: () => labels.shown,
      closed: () => {
        marked = null;
        markMesh?.setEnabled(false);
        markText.text = '';
      },
    }, townKey);
    labels.onChange = (shown) => {
      dir.syncNames();
      if (shown && !document.body.classList.contains('map-overlay-open')) {
        emitTutorialAction('roof_labels');
      }
    };
    // A STRANGE TOWN'S PLACES ARE LEARNED (Towns M6 P10): both list only what
    // he knows, and grow live as he reads each sign (no toast: the label
    // simply appears). Own realm: the set is null and nothing is filtered.
    let marketKnown = marketIdx >= 0 && hooks.known.has(marketIdx);
    const syncKnown = (): void => {
      const set = hooks.known.knownSet();
      // The market found: every bearing is now taken from it.
      const mk = marketIdx >= 0 && hooks.known.has(marketIdx);
      if (mk !== marketKnown) {
        marketKnown = mk;
        for (const p of places) p.where = whereOf(p.lot);
      }
      labels.setKnownLots(set);
      dir.setKnownLots(set);
    };
    syncKnown();
    const offKnown = hooks.known.onChange(syncKnown);
    scene.onDisposeObservable.addOnce(() => {
      closeTownServices();
      offKnown();
      labels.dispose();
      dir.dispose();
    });
  }
}
