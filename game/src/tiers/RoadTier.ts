import { Color3, KeyboardEventTypes, PointerEventTypes, Scene, StandardMaterial, TransformNode, Vector3 } from '@babylonjs/core';
import type { AbstractMesh, CascadedShadowGenerator, Material } from '@babylonjs/core';
import { CLEAR, PALETTE, applyHouseGrade } from '../render/palette';
import { atmosphereOf, installAtmosphere } from '../render/atmosphere';
import { installWeather } from '../render/weather';
import { driveSceneSnow } from '../render/snowCover';
import { weatherStore } from '../core/weatherStore';
import { CameraRig } from '../core/CameraRig';
import type { RigPreset } from '../core/CameraRig';
import { closeActiveParley, endActiveParley, openParley } from '../core/parley';
import { createParleyHooks } from '../core/parleyHooks';
import { createFightStaging, fightSettling } from '../core/fightStaging';
import { mountTierActions, type ExtraAt } from '../core/tierActions';
import { createEntryEvents } from '../core/entryEvents';
import { inviteToParley } from '../core/npcMenu';
import { onRightClick } from '../core/interact';
import { emitPresence, type PresencePlayer, type PresenceRow } from '../core/presenceFeed';
import { bodyRefOf } from '../render/people/host';
import { createCart } from '../render/settlementProps';
import { tollTalkActive } from '../ui/RoadEvents';
import { worldStore } from '../world/WorldStore';
import type { Heightfield, TerrainRegion } from '../world/Heightfield';
import { AdvancedDynamicTexture } from '@babylonjs/gui';
import { CHART_BEARING } from '../world/atlas/atlasLand';
import { atlasWorld } from '../world/atlas/atlasWorld';
import { buildRegionLand } from '../world/county/countyLand';
import type { RegionLand } from '../world/county/countyLand';
import { PlaceLabels, buildPlaces, placePads } from '../world/county/places';
import type { PlaceLabelSpec, Places } from '../world/county/places';
import { pointInPolygon } from '../world/geometry';
import { makeRoadPath } from '../world/road/roadPath';
import { HORSE_SEAT_Y, buildRoadHerd, horseLookFromMeta, horseLooks } from '../world/road/roadHorse';
import type { RoadHerd, RoadHorseSpec } from '../world/road/roadHorse';
import { armsOf } from '../ui/heraldry/armsResolver';
import type { ArmsSpec } from '../ui/heraldry/index';
import { WispKit } from '../render/wisps';
import type { Wisp } from '../render/wisps';
import { fireGainOf, installHandLights, nightRamp } from '../render/handLights';
import { FireLights } from '../render/flames';
import { handFlameLookOutdoors } from '../render/settlementGlow';
import { PLAYER_FIGURE_DEFAULTS, figureParamsFrom } from '../render/ghostFigure';
import type { ChatTurnPayload, CountyPayload, EntryEvent, OverworldPayload, TickPayload, TravelColumnInfo, TravelJourney } from '../net/BackendAPI';
import { gotoNav } from '../ui/HUDBar';
import { isVoyage } from '../net/voyageApi';
import { switchSeq, type Tier, type TierContext, type TierParams } from '../core/SceneManager';

/**
 * Tier — the Road (travel epic M5): ride & talk. The party's current road
 * position seen from close behind the column: the SAME land as the county
 * and world maps (County Atlas, phase 4 — world/county/countyLand.ts; the
 * road, the rivers, the bridges and fords, the woods and the fields are drawn
 * by the land, not laid on it), and the party as a mounted column of wisps
 * riding ON the road. Click a companion to parley in the saddle — every
 * settled turn costs the road ten real minutes and the column visibly gains
 * ground. When the road interrupts (dusk, an event), the talk ends and the
 * JourneyBar takes over on the map.
 *
 * The land is a square round the column that RE-CENTRES (is rebuilt round the
 * leader) as the column nears its edge; the riders and the camera carry on
 * through the swap, and EVERY drape — the riders, the hooves, the camera rig —
 * samples the current land's `heightAt`.
 */

/** Half the side of the land asked for round the column, in world units. */
const LAND_HALF = 110;
/** Re-centre when the leader is nearer than this to an edge of the asked-for
 *  square (an edge that is not the world's own). */
const RECENTRE_MARGIN = 45;
/** After a re-centre that FAILED, no unforced retry for this long (ms): a build
 *  that throws leaves the leader as near the edge as before, and would be
 *  asked again at once, in a loop. */
const RECENTRE_RETRY_MS = 5000;
/** How long after a ride's interrupt the talk closes and the map takes over (ms). */
const INTERRUPT_MS = 1600;
/** A ride turn that reached the gate with no spoken line to follow (a lull):
 *  how long before the gate's narration and the way in show on their own (ms).
 *  A spoken turn shows them at once, after its last line. */
const GATE_BEAT_MS = 600;
/** How far a castle the column is riding through fades (its alpha floor). */
const CASTLE_GHOST = 0.35;
const RIDER_GAP = 3.2; // spacing down the column, in world units
/** The flanking riders' lateral offset from the road's centreline: the road
 *  is ~1.24 wide (local) to ~1.8 (the King's causeway), a horse ~0.6. */
const LANE = 0.45;
/** The column closes to single file over this much road either side of a
 *  bridge's span. */
const LANE_EASE = 2.5;
/** Over a slide, a waypoint every so many units of road: the riders follow
 *  the road's own bends and the land's own height, never a chord through it. */
const WAYPOINT_STEP = 2.5;
const FIGURE_FLOAT = 1.15; // the wisp anchor's height above the terrain
/** THE CARRIAGE (on-foot P3.9, G#42): the cart's origin this far behind its horse's (the
 *  shafts' tips at the horse's shoulders), the first rider behind it this far behind the horse,
 *  and how fast the cart closes on the column's head (the riders' own walk speed). */
const CART_BACK = 2.05;
const CART_SPAN = 5.5;
const CART_SPEED = 3.2;
/** The cart's seats, in its own frame (x toward the horse, z across): x, z, the facing off the
 *  cart's heading, the seat's height. The lord on the front board with the reins; then the side
 *  boards behind the wheels, facing out; then the tail board, facing back. */
const CART_SEATS: readonly (readonly [number, number, number, number])[] = [
  [0.78, 0, 0, 0.92],
  [-0.8, -0.6, Math.PI / 2, 1.03],
  [-0.8, 0.6, -Math.PI / 2, 1.03],
  [-1.06, 0, Math.PI, 0.98],
];
// The rider's seat is the saddle of the column's horse (world/road/roadHorse.ts —
// the settlement tier's own horse, tacked): HORSE_SEAT_Y above the ground the
// horse's hooves stand on, which is stated to the wisp as `surfaceY` below.

/** The places module draws the places this far past the land's region (its
 *  own margin): the counties whose land lies within it are the ones asked for. */
const PLACE_MARGIN = 14;
/** How long the first land waits for the counties' payloads (the pads keep
 *  the trees off the wilderness structures' models). The ride never waits on
 *  the network longer than this: a county that is late is added when it comes. */
const COUNTY_WAIT_MS = 700;
/** The camera radius under which each rank of the minor names shows (the
 *  castles', towns' and villages' names show at every zoom): 2 inns, mines and
 *  tolls, 3 landmarks, 4 the open country's points. The ride's default is 44. */
const MINOR_NAME_RADIUS: Record<number, number> = { 2: 32, 3: 26, 4: 22 };
const MAJOR_TYPES = new Set(['Settlement', 'Village', 'Fortification']);

/** Focus the leader's county (the border inked, the rest dimmed)? NO: the
 *  road crosses borders, and no county is the subject of a ride — the land
 *  draws every border as the faint line the world map has, and dims nothing. */
const FOCUS_LEADER_COUNTY = false;

/** What the tick listener, which is up before anything loads, hands on. */
interface RideLink {
  /** Set once the column exists; until then ticks are buffered in `pending`. */
  slide: ((frac: number) => void) | null;
  pending: number | null;
}

interface Rider {
  /** The rider's character id (the lord's first). */
  cid: string;
  wisp: Wisp;
  offset: number;
  /** The road distance this rider was last sent to, and the heading there. */
  dist: number;
  yaw: number;
  /** The seat height last stated to the wisp (re-stated as the ground moves). */
  seat: number;
}

/** What outlives a talk's callbacks: whether the scene is gone, and the
 *  hand-over timers the scene's dispose must cancel. */
interface RoadLife {
  /** The lord has left the road: the scene is disposed, OR a switch has begun since it was
   *  built (on-foot P3.9 - SceneManager closes the talk at a switch's start, and its onEnded
   *  may land before the dispose: a goto from it would overtake the switch he chose). */
  gone: () => boolean;
  timers: Set<number>;
  /** In the saddle (horse, carriage) or on foot: the talk's words follow it. */
  mounted: boolean;
  /** The riders as the column read them (the lord apart), and the lord's own block. */
  rows: readonly PresenceRow[];
  player: PresencePlayer | null;
}

/** Where a ride-and-talk's arrival left the lord (travel_api._ride_arrival). */
type RideArrival = NonNullable<NonNullable<ChatTurnPayload['journey_ride']>['arrival']>;

/** Harness / look-bench hooks (not in types.d.ts: dev only). */
interface RoadHooks {
  __sovereignRoadNudge?: (units: number) => unknown;
  __sovereignRoadRebuild?: () => void;
  __sovereignRoadWarp?: (frac: number) => unknown;
  __sovereignRoadDebug?: () => unknown;
}

export class RoadTier implements Tier {
  readonly name = 'road' as const;

  async create(ctx: TierContext, params: TierParams): Promise<Scene> {
    void params;
    const scene = new Scene(ctx.engine);
    scene.clearColor = CLEAR.sky;
    applyHouseGrade(scene);
    // The road strip had NO FOG AT ALL and is exactly STRIP_HALF = 130 units
    // wide, so the ground simply ended in mid-air at the edge of the frame.
    // The atmosphere gives it both a key light and a horizon to fade into.
    installAtmosphere(scene, { tier: 'road', scale: 130 });
    // The world map's own light (its held north-west chart bearing), so the
    // land's hillshade here is the map's — the ride may not disagree with it.
    atmosphereOf(scene)?.setChartBearing(CHART_BEARING);
    // Weather on the road above all: it is the one tier whose whole subject
    // (installed in build(), where the column's position is known)
    // is being outside in it.

    // The land now takes a moment to build, and the world does not wait: a
    // 'Ride on' tick that lands while it loads is buffered here, and the
    // column is slid to it the moment it exists.
    const link: RideLink = { slide: null, pending: null };
    const onTick = (e: Event) => {
      const detail = (e as CustomEvent<TickPayload>).detail;
      const me = detail?.travellers?.find((t) => t.is_player);
      const t = me?.position?.t;
      if (t === undefined) return;
      if (link.slide) link.slide(t);
      else {
        link.pending = Math.max(link.pending ?? 0, t);
        console.info(`[road] tick t=${t.toFixed(4)} arrived while the land loads — buffered`);
      }
    };
    window.addEventListener('sovereign:tick', onTick);
    scene.onDisposeObservable.add(() => window.removeEventListener('sovereign:tick', onTick));

    try {
      const [world, hf, status] = await Promise.all([
        worldStore.overworld(ctx.api),
        worldStore.heightfield(ctx.api),
        ctx.api.travelStatus(),
      ]);
      const j = status.journey;
      // NEVER AT SEA (take-ship): the road scene would walk the column over the sea floor, and
      // the column would be seated in the ship's deck room under a road. A voyage's talk is on
      // deck (JourneyBar.talkOnDeck, an interior scene). Whatever brought us here — a stale
      // button, a restored tier — goes back to the map, where the bar stands in its sea form.
      if (isVoyage(j)) {
        console.warn('[road] refused: the journey is a voyage (mode ship) — back to the map');
        Object.assign((scene.metadata ??= {}), {
          rig: new CameraRig(scene, { target: Vector3.Zero(), radius: 60, minRadius: 20, maxRadius: 140 }),
        });
        window.setTimeout(() => {
          void ctx.goto('overworld', { focusPlayer: true }).then(() => {
            window.dispatchEvent(new CustomEvent('sovereign:journey'));
          });
        }, 0);
        return scene;
      }
      if (!j?.path || j.path.length < 2 || j.state !== 'riding') {
        ctx.ui.setBanner('The Road', 'No column is riding — plan a journey at your map table.');
        ctx.ui.setBreadcrumb([
          { label: 'The Known World', action: () => void ctx.goto('overworld', {}, { ascend: true }) },
          { label: 'The Road' },
        ]);
        Object.assign((scene.metadata ??= {}), {
          rig: new CameraRig(scene, { target: Vector3.Zero(), radius: 60, minRadius: 20, maxRadius: 140 }),
        });
        return scene;
      }
      const col = await ctx.api.travelColumn(true);
      // THE KEEPER IS NO RIDER (on-foot w2+3 review, carbon C08): a tick that met a toll bar
      // while this read was in flight has the keeper appended to the column (P3.7) - he stands
      // at the bar, never in the column's file or on the cart's boards.
      const keeperId = col.keeper?.id ?? null;
      if (keeperId) col.present = (col.present ?? []).filter((p) => p.id !== keeperId);
      // THE COLUMN IS THE ROOM (bug inbox 11-12): the parley rail's "Within
      // earshot" and the dialogue panel keep the LAST presence dispatch they
      // heard, and the road sent none, so a ride-and-talk with his sister
      // listed the castle courtyard he rode out of (a page, a guard, a maid).
      // The road says who rides: the column minus its leader, the lord. It
      // also clears the last room's shop and inn board (absent = none here).
      // (on-foot P3.9: through the ONE presence emitter, the riders' full rows and the lord's
      // own block - the state strip and the follow pill read the column, not the last room)
      emitPresence({ npcs: (col.present ?? []).slice(1), player: col.player ?? null });
      await this.build(ctx, scene, world, hf, j, col.present, col.player ?? null, link);
    } catch (err) {
      console.error('[road] failed to load:', err);
      ctx.ui.setBanner('The Road', 'The road is out of reach — is the backend awake?');
      ctx.ui.setBreadcrumb([
        { label: 'The Known World', action: () => void ctx.goto('overworld', {}, { ascend: true }) },
        { label: 'The Road' },
      ]);
      Object.assign((scene.metadata ??= {}), {
        rig: new CameraRig(scene, { target: Vector3.Zero(), radius: 60, minRadius: 20, maxRadius: 140 }),
      });
    }
    return scene;
  }

  private async build(
    ctx: TierContext,
    scene: Scene,
    world: OverworldPayload,
    hf: Heightfield,
    j: TravelJourney,
    present: TravelColumnInfo['present'],
    colPlayer: PresencePlayer | null,
    link: RideLink,
  ): Promise<void> {
    const path = j.path as [number, number][];
    const road = makeRoadPath(path);
    const pathLen = road.total;
    const lordId0 = present[0]?.id ?? colPlayer?.id ?? null;
    let leaderArms: ArmsSpec | null = null;
    const leaderArmsP = lordId0
      ? armsOf(ctx.api.base, lordId0).then((e) => { leaderArms = e?.arms ?? null; }).catch(() => undefined)
      : Promise.resolve();
    // A tick that arrived while the journey status was in flight is already
    // ahead of what we read.
    let frac = Math.max(j.frac, link.pending ?? 0);
    link.pending = null;

    // Leaving the road scene dismounts the talk column (in-memory rooms) —
    // but never under a toll-keeper parley that is open or starting: a
    // toll interrupts the ride ~1.6 s before this dispose, and a Speak
    // clicked in that window owns the column now (Atlas phase 4c; the
    // server ignores a stray "off" then as well). Registered BEFORE the land
    // is awaited, so a failed build still lets the column go.
    let disposed = false;
    const builtSeq = switchSeq();
    // The interrupt's hand-over timers (talkTo): they must not outlive the scene
    // (a player who left the road inside the 1.6 s was yanked to the map later).
    const life: RoadLife = {
      gone: () => disposed || switchSeq() !== builtSeq, timers: new Set<number>(),
      mounted: j.mode === 'horse' || j.mode === 'carriage', rows: present.slice(1), player: colPlayer,
    };
    scene.onDisposeObservable.add(() => {
      disposed = true;
      for (const t of life.timers) window.clearTimeout(t);
      life.timers.clear();
      delete window.__sovereignRoadTalk;
      const hooks = window as unknown as RoadHooks;
      delete hooks.__sovereignRoadNudge;
      delete hooks.__sovereignRoadRebuild;
      delete hooks.__sovereignRoadWarp;
      delete hooks.__sovereignRoadDebug;
      if (!tollTalkActive()) void ctx.api.travelColumn(false).catch(() => undefined);
    });

    // --- the land ----------------------------------------------------------
    const counties = world.locations.filter((l) => l.type === 'County' && l.polygon && l.polygon.length > 0);
    const countyAt = (x: number, z: number): string | null =>
      counties.find((c) => pointInPolygon(x, z, c.polygon!))?.id ?? null;
    const regionAround = (cx: number, cz: number): TerrainRegion => ({
      minX: Math.max(0, cx - LAND_HALF),
      minZ: Math.max(0, cz - LAND_HALF),
      maxX: Math.min(hf.width, cx + LAND_HALF),
      maxZ: Math.min(hf.height, cz + LAND_HALF),
    });

    // --- the counties' own payloads -----------------------------------------
    // What the overworld cannot say: a town's own walls and houses, the
    // castles that were visited (their miniatures), and every wilderness
    // structure (the lighthouses, mills and ruins). Asked for the counties a
    // land touches, in parallel, kept for the whole ride; a failed one is
    // asked again at the next re-centre.
    const aw = await atlasWorld(world, hf);
    // `?roadCountyDelay=ms` (a look-dev hatch): the counties' payloads come this
    // late, so the places are drawn from the overworld alone and the counties
    // are added as they arrive (the duplicate-cairn and late-pad paths).
    const countyDelay = Number(new URLSearchParams(location.search).get('roadCountyDelay')) || 0;
    // (`?roadLateRebuild=0`: do not rebuild the land for a late county — to look
    // at addCounty alone)
    const lateRebuild = new URLSearchParams(location.search).get('roadLateRebuild') !== '0';
    const countyPayloads = new Map<string, CountyPayload>();
    const countyReqs = new Map<string, Promise<CountyPayload | null>>();
    const requestCounty = (id: string): Promise<CountyPayload | null> => {
      let req = countyReqs.get(id);
      if (!req) {
        req = Promise.resolve(countyDelay ? new Promise<void>((res) => window.setTimeout(res, countyDelay)) : undefined)
          .then(() => ctx.api.county(id))
          .then((c) => {
            countyPayloads.set(id, c);
            return c;
          })
          .catch((err) => {
            console.warn(`[road] no county payload for ${id} (its structures are not drawn):`, err);
            countyReqs.delete(id);
            return null;
          });
        countyReqs.set(id, req);
      }
      return req;
    };
    /** The counties whose land lies in the region and the places' margin. */
    const countiesTouching = (r: TerrainRegion): string[] => {
      const M = PLACE_MARGIN;
      const out = new Set<string>();
      for (const c of counties) {
        const ring = c.polygon![0] ?? [];
        if (ring.some((p) => p[0] >= r.minX - M && p[0] <= r.maxX + M && p[1] >= r.minZ - M && p[1] <= r.maxZ + M)) out.add(c.id);
      }
      for (let x = r.minX - M; x <= r.maxX + M + 1e-6; x += 16) {
        for (let z = r.minZ - M; z <= r.maxZ + M + 1e-6; z += 16) {
          const id = countyAt(x, z);
          if (id) out.add(id);
        }
      }
      return [...out];
    };

    // The materials a land's build brings into the scene: land.dispose() lets
    // a few go (the woods' and the sea's, today), so a re-centre sweeps what
    // is still unbound after it (see sweep).
    const buildLandAround = async (
      cx: number,
      cz: number,
    ): Promise<{ land: RegionLand; mats: Material[]; ids: string[] }> => {
      const had = new Set<Material>(scene.materials);
      const region = regionAround(cx, cz);
      // The land keeps the trees off the places and flattens under them: it
      // needs their footprints before it is built (placePads), so the
      // counties' payloads are waited for — a moment, never longer.
      const ids = countiesTouching(region);
      const reqs = ids.map(requestCounty);
      await Promise.race([Promise.all(reqs), new Promise<void>((res) => window.setTimeout(res, COUNTY_WAIT_MS))]);
      const t = performance.now();
      const have = [...countyPayloads.values()];
      const next = await buildRegionLand(scene, {
        world,
        hf,
        region,
        focusCounty: FOCUS_LEADER_COUNTY ? countyAt(cx, cz) : null,
        pads: placePads(world, have, null, region),
      });
      const ms = Math.round(performance.now() - t);
      buildMs.push(ms);
      return { land: next, mats: scene.materials.filter((m) => !had.has(m) && /^mat:(county|atlas):/.test(m.name)), ids };
    };
    /** Dispose the land's materials that survived its own dispose and that no
     *  mesh uses any more (nothing the NEW land still wears is ever touched). */
    const sweep = (mats: Material[]): number => {
      let n = 0;
      for (const m of mats) {
        if (scene.materials.includes(m) && m.getBindedMeshes().length === 0) {
          m.dispose();
          n++;
        }
      }
      return n;
    };
    const buildMs: number[] = [];

    const [lx0, lz0] = road.at(frac * pathLen);
    const first = await buildLandAround(lx0, lz0);
    let land: RegionLand = first.land;
    let landMats = first.mats;
    let landCounties = first.ids;
    if (disposed || scene.isDisposed) {
      land.dispose();
      return;
    }
    // The land is the terrain you cannot click through to; the trees and the
    // bridges must not swallow a click meant for a rider either.
    const unpickable = (l: RegionLand) => {
      for (const m of [l.terrain, l.sea, ...l.shadowCasters]) if (m) m.isPickable = false;
    };
    unpickable(land);
    const heightAt = (x: number, z: number) => land.heightAt(x, z);

    // The sun's shadows, ONCE for the scene (the land's installShadows is once
    // per land and would stack a second generator on a re-centre): the trees
    // and the bridges cast; FIGURES NEVER DO (sunShadows law 4 — their shape
    // lives in their own vertex shader).
    const [sx0, sz0] = [(land.region.minX + land.region.maxX) / 2, (land.region.minZ + land.region.maxZ) / 2];
    const shadowGen: CascadedShadowGenerator | null = land.installShadows([], { extent: 150, centre: { x: sx0, z: sz0 } });

    // --- the places ---------------------------------------------------------
    // The castles, towns, villages, inns, mines, toll houses and landmarks of
    // the land's region, from the shared places module (the county map's own
    // tokens, at the same size and in the same style): from the overworld
    // payload AT ONCE, and the counties' own detail (a town's walls, a
    // visited castle in miniature, the wilderness structures) as each county's
    // payload arrives — never blocking the ride. They stand on the land's
    // heightAt and cast the sun's shadows; they are NOT clickable (a click
    // here is the companion parley) and have no hover. Names are laid out so
    // they never overprint (PlaceLabels): the castles', towns' and villages'
    // at every zoom, the rest when the camera is close.
    const gui = AdvancedDynamicTexture.CreateFullscreenUI('labels', true, scene);
    const labels = new PlaceLabels(scene, gui);
    scene.onDisposeObservable.add(() => labels.dispose());
    let places: Places | null = null;
    const rideLabels = (pl: Places): PlaceLabelSpec[] =>
      pl.labels(() => undefined).map((sp) => {
        const info = pl.byId(sp.id);
        const major = !!info && MAJOR_TYPES.has(info.type);
        return {
          ...sp,
          style: major ? ('place' as const) : ('minor' as const),
          rank: major ? (info?.type === 'Village' ? 1 : 0) : sp.rank,
          maxRadius: major ? undefined : (MINOR_NAME_RADIUS[sp.rank] ?? 22),
          stack: undefined, // the old worlds' stacked landmarks: the county map's list, not the ride's
        };
      });
    const attachPlaces = (l: RegionLand, ids: string[]): (() => void) => {
      const t = performance.now();
      const rich = ids.map((id) => countyPayloads.get(id)).filter((c): c is CountyPayload => !!c);
      const pl = buildPlaces(scene, {
        world,
        counties: rich,
        heightAt: l.heightAt,
        region: l.region,
        aw,
        api: ctx.api,
        bridges: l.bridges,
        ride: true, // the column rides THROUGH the places: barriers raised, gates wide, castles that fade
      });
      let off = false;
      const casting = new Set<AbstractMesh>();
      const sync = () => {
        if (off) return;
        // the casters now (a county's batch, the sails, a castle's miniature), no pick
        const list = shadowGen?.getShadowMap()?.renderList;
        const now = new Set(pl.casters());
        for (const m of now) {
          m.isPickable = false;
          if (shadowGen && !casting.has(m)) {
            shadowGen.addShadowCaster(m, false);
            casting.add(m);
          }
        }
        for (const m of [...casting]) {
          if (now.has(m)) continue;
          const i = list ? list.indexOf(m) : -1;
          if (list && i >= 0) list.splice(i, 1);
          casting.delete(m);
        }
        labels.sync(rideLabels(pl));
        Object.assign((scene.metadata ??= {}), { roadPlaces: pl, roadLabels: labels });
      };
      pl.onChanged = sync;
      sync();
      places = pl;
      // the counties still on their way: drawn rich when they arrive
      for (const id of ids) {
        if (countyPayloads.has(id)) continue;
        void requestCounty(id).then((c) => {
          if (!c || off) return;
          pl.addCounty(c);
          // The land was built without this county's pads (the trees' keep-out
          // round its structures): when it has structures in the region, build
          // the land afresh, now that they are known (once: it is in hand then).
          const r = l.region;
          const stands = c.members.some((m) => (m.structures ?? []).some((st) => st.x >= r.minX && st.x <= r.maxX && st.y >= r.minZ && st.y <= r.maxZ));
          if (stands && lateRebuild) requestRebuild();
        });
      }
      console.info(
        `[road] places: ${pl.stats.places} (${pl.stats.stacked} stacked), ${pl.stats.draws()} draws, ` +
          `${pl.stats.verts()} verts, ${rich.length}/${ids.length} counties in hand, ${Math.round(performance.now() - t)} ms`,
      );
      return () => {
        off = true;
        pl.onChanged = null;
        const rl = shadowGen?.getShadowMap()?.renderList;
        if (rl) {
          for (const m of casting) {
            const i = rl.indexOf(m);
            if (i >= 0) rl.splice(i, 1);
          }
        }
        casting.clear();
        pl.dispose();
      };
    };
    let requestRebuild: () => void = () => undefined;
    let placesOff: (() => void) | null = attachPlaces(land, landCounties);
    scene.onDisposeObservable.add(() => placesOff?.());
    const addShadowCasters = (meshes: readonly AbstractMesh[]) => {
      if (shadowGen) for (const m of meshes) shadowGen.addShadowCaster(m, false);
    };

    // --- the lanes ----------------------------------------------------------
    // Over a bridge the column rides single file down the deck's middle,
    // easing in and out over LANE_EASE either side of it.
    const laneFactor = (x: number, z: number): number => {
      let k = 1;
      for (const b of land.bridges) {
        const sn = Math.sin(b.yaw);
        const cs = Math.cos(b.yaw);
        const ox = x - b.x;
        const oz = z - b.z;
        if (Math.abs(ox * cs - oz * sn) > b.width * 0.5 + 1.5) continue;
        const along = Math.abs(ox * sn + oz * cs) - b.span * 0.5;
        const f = Math.min(1, Math.max(0, along / LANE_EASE));
        k = Math.min(k, f * f * (3 - 2 * f));
      }
      return k;
    };

    /** Where rider `idx` stands when `d` units of road lie behind the front. */
    const placeAt = (d: number, idx: number): { pos: Vector3; yaw: number } => {
      const dd = Math.min(pathLen, d);
      const [rx, rz] = road.at(dd);
      const [tx, tz] = road.tangent(dd);
      const lat = (idx === 0 ? 0 : idx % 2 === 1 ? -LANE : LANE) * laneFactor(rx, rz);
      const px = rx - tz * lat;
      const pz = rz + tx * lat;
      return {
        pos: new Vector3(px, heightAt(px, pz) + FIGURE_FLOAT, pz),
        // The wisp kit's own convention: yaw 0 faces +Z, yaw = atan2(dx, dz).
        yaw: Math.atan2(tx, tz),
      };
    };
    const leadDist = () => frac * pathLen;
    const posAt = (offsetUnits: number, index?: number): Vector3 =>
      placeAt(leadDist() - offsetUnits, index ?? Math.round(offsetUnits / RIDER_GAP)).pos;
    /** The sky over the leader: the county he is riding through (the viewer's
     *  own county while the polygons miss him), so rain starts at the border. */
    const weather = installWeather(scene, { county: null });
    const setSnowCounty = driveSceneSnow(scene);
    const retuneSky = (): void => {
      const [lx, lz] = road.at(Math.min(pathLen, leadDist()));
      const here = countyAt(lx, lz) ?? weatherStore.viewerCountyId();
      weather.retune(here);
      setSnowCounty(here);
    };

    // --- the column --------------------------------------------------------
    // The leader in front, companions behind, guards trailing.
    const kit = new WispKit(scene);
    // The anchor floats FIGURE_FLOAT above the terrain (placeAt adds it);
    // telling the kit so grounds a walking figure's soles on the road and
    // lets a planted pose ('ride') sit its seat on a surface height instead
    // of hovering at the anchor with folded legs.
    kit.setFigureFloat(FIGURE_FLOAT);
    const riders: Rider[] = [];
    let rig: CameraRig | null = null;
    const isMounted = life.mounted;
    // THE CARRIAGE (on-foot P3.9, G#42): a carriage journey is no column of bare horses. The lead
    // horse (the lord's own look) draws a cart; the lord and the company who do not ride (every
    // soul but the guards, as many as it seats) sit on it; the guards and any overflow ride
    // behind. The cart and its seats are carried along the road every frame (cartStep), never
    // walked: a seat is the cart's, wherever the cart is.
    const carriage = j.mode === 'carriage';
    const seatOf = new Map<string, number>();
    if (carriage) {
      present.forEach((p, i) => {
        if ((i === 0 || !p.is_placeholder) && seatOf.size < CART_SEATS.length) seatOf.set(p.id, seatOf.size);
      });
    }
    let behind = 0;
    // THE 3D PEOPLE ON THE ROAD (on-foot P2.5, G#33; Epic 2.5 B1): met travellers and the lord
    // wear their baked bodies on foot (`stand`), astride mounts (`ride` -> Ride_Loop on
    // HORSE_SEAT_Y), and on carriage boards (`seat` -> *_Sit_Idle_Loop); unmet strangers stay ghosts.
    kit.enablePeople(ctx.api.base);
    /** The riders as the column read them (the lord is present[0]): what the menus, the talk
     *  and the fight read of a soul here. Read once - the column is the room while it rides. */
    const rows = life.rows;
    const rowById = new Map(rows.map((p) => [p.id, p]));
    const lordId: string | null = present[0]?.id ?? colPlayer?.id ?? null;

    /** State the pose (and the way it faces — ALONG the road) to the wisp. */
    const pose = (r: Rider, ground: number): void => {
      // (one seated on the cart: cartStep states the seat on its next frame)
      if (seatOf.has(r.cid)) {
        r.seat = Number.NaN;
        return;
      }
      if (isMounted) {
        r.seat = ground + HORSE_SEAT_Y;
        r.wisp.setPosture('ride', { surfaceY: r.seat, faceYaw: r.yaw });
      } else {
        r.wisp.setPosture('stand', { faceYaw: r.yaw });
      }
    };

    // A coat, a tint and a cloth for every mount; the lord's mount uses the active journey's owned horse look.
    await Promise.race([leaderArmsP, new Promise<void>((res) => window.setTimeout(res, 60))]);
    if (disposed || scene.isDisposed) return;
    const looks = horseLooks(
      present.map((p, i) => ({
        id: p.id,
        leader: i === 0,
        guard: !!p.is_placeholder,
        ...(i === 0 && j.horse ? { coat: j.horse.coat, tint: j.horse.tint } : {}),
      })),
      leaderArms,
    );
    const herdSpecs: RoadHorseSpec[] = [];
    // The cart's horse: no rider of its own, the lord's look (horseLooks' leader is present[0]).
    const cartHorse = carriage ? new TransformNode('road:cart-horse', scene) : null;
    const leadLook = looks[0] ?? horseLookFromMeta(j.horse, { id: present[0]?.id ?? 'lord', leader: true, arms: leaderArms });
    if (cartHorse) herdSpecs.push({ id: `cart:${present[0]?.id ?? ''}`, root: cartHorse, look: leadLook });
    present.forEach((p, i) => {
      const leader = i === 0;
      const color = leader
        ? Color3.FromHexString('#F6F0DE')
        : p.is_placeholder
          ? Color3.FromHexString('#B8B2A6')
          : PALETTE.goldBright;
      const w = kit.make(
        `rider:${p.id}`,
        color,
        leader ? 1.1 : 0.9,
        // every rider his own figure (P2.1a: the lord's row carries his too)
        leader && !p.figure
          ? { form: 'figure', params: PLAYER_FIGURE_DEFAULTS }
          : { form: 'figure', params: figureParamsFrom({ id: p.id, figure: p.figure }) },
      );
      // Met riders & the lord wear their 3D Person (on foot, in the saddle, or seated on the cart);
      // unmet strangers and placeholder escorts keep body=null and stay ghosts.
      const bodyRef = !leader && (p.is_placeholder || p.met === false) ? null : bodyRefOf(p);
      w.setBody(p.id, bodyRef, {
        role: p.role,
        station: p.station,
        sex: p.figure?.sex,
        is_noble: leader ? colPlayer?.is_noble : p.is_noble,
      });
      // Guard escorts ride as bodies like everyone else (they were the last
      // teardrop flames in the game, playtest 2026-09-22) — undyed strangers,
      // as SettlementTier draws a soul you have not met. And talkable: the
      // column is one room, so /api/chat materialises a placeholder on the
      // first word exactly as a hail does indoors.
      if (!leader && p.is_placeholder) w.setUnknown(1);
      const offset = !carriage ? i * RIDER_GAP : seatOf.has(p.id) ? 0 : CART_SPAN + (behind++) * RIDER_GAP;
      const spot = placeAt(leadDist() - offset, i);
      const r: Rider = { cid: p.id, wisp: w, offset, dist: leadDist() - offset, yaw: spot.yaw, seat: 0 };
      w.setAnchor(spot.pos);
      // The seat is a WORLD height, so it is re-stated on every slide below
      // (and, as the ground under a walking rider changes, every frame).
      pose(r, spot.pos.y - FIGURE_FLOAT);
      // Present already folded in the saddle and turned along the road — the
      // player never watched them get there.
      w.settleNow();
      if (!leader) {
        w.setPickMetadata({ roadNpc: { id: p.id, name: p.name } });
      }
      riders.push(r);
      if (isMounted && !seatOf.has(p.id)) herdSpecs.push({ id: p.id, root: w.root, look: looks[i] });
    });
    // The mounts: the settlement tier's horse, ONE mesh and ONE draw for the column.
    const herd: RoadHerd | null = isMounted ? buildRoadHerd(scene, herdSpecs) : null;
    herd?.step(heightAt);
    const riderOf = (cid: string): Rider | null => riders.find((r) => r.cid === cid) ?? null;
    // Vampire night vision & carried light on the road (mirrors SettlementTier).
    let vampire = ctx.ui.hud.isVampire;
    let unseenNow = false;
    const handLights = installHandLights(scene, {
      fireLights: (hand) => new FireLights(scene, hand, {
        count: 1, name: 'roadHandLight', target: () => rig?.camera.target ?? null,
        gain: () => fireGainOf(scene), carriedGain: () => (unseenNow ? nightRamp(scene) : fireGainOf(scene)),
      }),
      floorAt: (x, z) => heightAt(x, z), player: () => riders[0]?.wisp ?? null,
      bodyOf: (cid) => riderOf(cid)?.wisp ?? null, vampire: () => vampire,
      openAir: () => true, onUnseen: (u) => { unseenNow = u; }, look: handFlameLookOutdoors,
    });
    scene.onDisposeObservable.add(() => handLights.fireLights.dispose());
    handLights.follow(ctx.api);
    const onVampNeeds = (e: Event): void => {
      const th = (e as CustomEvent<{ thirst?: number | null }>).detail?.thirst;
      if (th !== undefined) vampire = typeof th === 'number';
    };
    const onVampPres = (e: Event): void => {
      const v = (e as CustomEvent<{ player?: { is_vampire?: boolean } }>).detail?.player?.is_vampire;
      if (typeof v === 'boolean') vampire = v;
    };
    window.addEventListener('sovereign:needs', onVampNeeds);
    window.addEventListener('sovereign:presence', onVampPres);
    scene.onDisposeObservable.add(() => {
      window.removeEventListener('sovereign:needs', onVampNeeds);
      window.removeEventListener('sovereign:presence', onVampPres);
    });
    /** Back in the column's own pose (the saddle, or on his feet), on the ground under him. */
    const repose = (r: Rider): void => pose(r, heightAt(r.wisp.anchor.x, r.wisp.anchor.z));
    // The column has ridden on (a slide that gained ground): his "feet" for the talk after a fight.
    let rideEpoch = 0;

    // THE FIGHT ON THE COLUMN (on-foot P2.5, S3.1, G#8): the keep's own fight staging
    // (core/fightStaging) on the riders - each exchange's blows on the bodies, the downed held
    // down, the talk after it. On foot steel is drawn and they square up; mounted nobody leaves
    // the saddle (`saddled`): the blows play as emotes where they ride. Heights (R-W2 #4): the
    // road's own ground, every anchor FIGURE_FLOAT above it. The column has no furniture: no
    // place is held. Bodies are not laid on the riding column (P2.1a, G#6): the dead stay down
    // where they fell, and the column rides on without them (slideTo).
    /** The name the column shows (the strip's and the fight's). */
    const stripName = (cid: string): string | null => rowById.get(cid)?.name ?? null;
    const fight = createFightStaging({
      api: ctx.api,
      ui: ctx.ui,
      playerId: () => lordId,
      playerBody: () => riders[0]?.wisp ?? null,
      body: (cid) => (cid === lordId ? null : riderOf(cid)?.wisp ?? null),
      nameOf: stripName,
      engine: {
        risePlayer: () => { if (riders[0]) repose(riders[0]); },
        riseNpc: (cid) => { const r = riderOf(cid); if (r) repose(r); },
        get playerPosture() { return riders[0]?.wisp.postureState.kind ?? 'stand'; },
      },
      spots: { heldBy: () => null },
      floorY: (x, z) => heightAt(x, z),
      anchorOffset: () => FIGURE_FLOAT,
      // the riders near the blow look round at it (a glance: nobody leaves the column)
      drawLooks: (at, strength, exclude = []) => {
        for (const r of riders) {
          const d = Vector3.Distance(r.wisp.anchor, at);
          if (exclude.includes(r.cid) || d < 0.5 || d > (strength === 'room' ? 14 : 7)) continue;
          if (!fight.fightDown.has(r.cid)) r.wisp.glance(at.clone(), 2600);
        }
      },
      // the fight's end: everyone it let go back in the column's pose
      refresh: async () => {
        for (const r of riders) if (!fight.fightDown.has(r.cid)) repose(r);
      },
      // the server opened the talk after the fight (/api/fight/after-talk): no second hail
      openTalk: (npc) => this.talkTo(ctx, npc, slideTo, life, { inParley: true }),
      walkEpoch: () => rideEpoch,
      walkIsCurrent: (token) => token === rideEpoch,
      disposed: () => disposed || scene.isDisposed,
      ...(isMounted ? { saddled: () => true } : {}),
    });
    ctx.ui.fight.nameOf = stripName;
    scene.onDisposeObservable.add(() => {
      fight.dispose();
      if (ctx.ui.fight.nameOf === stripName) ctx.ui.fight.nameOf = null;
    });

    // The cart and its seats, carried to the column's head (CART_SPEED) and stated every frame.
    const cart = carriage ? createCart(scene, 'road:cart', true) : null;
    if (cart) {
      const mat = new StandardMaterial('mat:road:cart', scene);
      mat.diffuseColor = Color3.White();
      mat.specularColor = Color3.Black();
      mat.ambientColor = Color3.White();
      mat.maxSimultaneousLights = 8;
      cart.material = mat;
      // (a click aimed at a soul on its boards reaches him, never the boards - neon C13)
      cart.isPickable = false;
      shadowGen?.addShadowCaster(cart, false);
    }
    let cartD = leadDist();
    const at = new Vector3();
    const cartStep = (dt: number): void => {
      if (!cart || !cartHorse) return;
      const want = Math.min(pathLen, leadDist());
      const gap = want - cartD;
      cartD = Math.abs(gap) > 30 ? want : cartD + Math.sign(gap) * Math.min(Math.abs(gap), CART_SPEED * dt);
      const [hx, hz] = road.at(cartD);
      const [tx, tz] = road.tangent(cartD);
      cartHorse.position.set(hx, heightAt(hx, hz), hz);
      cartHorse.rotation.y = Math.atan2(tx, tz);
      // (unclamped - neon C12 / carbon C08: at(d) runs on behind the road's start, so a cart at
      // the journey's first yard stands behind its horse along the road, not inside it)
      const [cx, cz] = road.at(cartD - CART_BACK);
      const yaw = Math.atan2(hx - cx, hz - cz);
      const g = heightAt(cx, cz);
      cart.position.set(cx, g, cz);
      cart.rotation.y = yaw - Math.PI / 2; // the cart's +x (its shafts) along the wisp kit's yaw
      const sn = Math.sin(yaw);
      const cs = Math.cos(yaw);
      for (const r of riders) {
        const s = seatOf.get(r.cid);
        if (s === undefined || fight.fightDown.has(r.cid)) continue;
        const [lx, lz, face, sy] = CART_SEATS[s];
        r.wisp.setAnchor(at.set(cx + lx * sn - lz * cs, g + FIGURE_FLOAT, cz + lx * cs + lz * sn));
        const seat = g + sy;
        const fy = yaw + face;
        if (!Number.isFinite(r.seat) || Math.abs(seat - r.seat) > 0.003 || Math.abs(fy - r.yaw) > 0.01
            || r.wisp.postureState.kind !== 'seat') {
          r.seat = seat;
          r.yaw = fy;
          r.wisp.setPosture('seat', { surfaceY: seat, faceYaw: fy });
        }
      }
    };
    if (cart) {
      cartStep(0);
      for (const r of riders) if (seatOf.has(r.cid)) r.wisp.settleNow();
    }

    // The hooves on the ground, every frame (after the kit has moved the
    // bodies — this observer is registered after the kit's own): the herd poses
    // every horse on the land under it (each sole on the land under THAT hoof),
    // walking its legs while the column slides and standing still when it halts;
    // and a rider walking a slope has the seat re-stated to the land beneath.
    scene.onBeforeRenderObservable.add(() => {
      cartStep(Math.min(0.1, scene.getEngine().getDeltaTime() / 1000));
      for (const r of riders) {
        if (seatOf.has(r.cid)) continue;
        const a = r.wisp.anchor;
        const g = heightAt(a.x, a.z);
        const seat = g + HORSE_SEAT_Y;
        // (P2.5) one the fight holds down keeps the fight's pose; one it let rise is back in the saddle
        if (isMounted && !fight.fightDown.has(r.cid)
            && (Math.abs(seat - r.seat) > 0.003 || r.wisp.postureState.kind !== 'ride')) pose(r, g);
      }
      herd?.step(heightAt);
      // A castle the column rides into (the road ends at its keep, and a ride
      // starts there) fades out as the riders come within its walls, and back
      // as they leave: no horse stands in a keep. It ghosts rather than
      // vanishes (CASTLE_GHOST): every ride starts at the lord's own seat, and
      // a ride that opened on a bare label over empty grass lost the castle.
      if (places) {
        for (const c of places.castles) {
          let d = Infinity;
          for (const r of riders) d = Math.min(d, Math.hypot(r.wisp.anchor.x - c.x, r.wisp.anchor.z - c.z));
          const k = Math.min(1, Math.max(0, (d - c.radius * 0.55) / (c.radius * 0.5)));
          places.setCastleAlpha(c.id, CASTLE_GHOST + (1 - CASTLE_GHOST) * k * k * (3 - 2 * k));
        }
      }
    });

    // --- sliding, and the re-centring --------------------------------------
    const rebuilds: { ms: number; at: [number, number]; meshes: [number, number]; textures: [number, number]; materials: [number, number] }[] = [];
    let rebuilding = false;
    let rebuildQueued = false;
    let retryAfter = 0;

    const nearEdge = (x: number, z: number, r: TerrainRegion): boolean =>
      (r.minX > 0 && x - r.minX < RECENTRE_MARGIN) ||
      (r.maxX < hf.width && r.maxX - x < RECENTRE_MARGIN) ||
      (r.minZ > 0 && z - r.minZ < RECENTRE_MARGIN) ||
      (r.maxZ < hf.height && r.maxZ - z < RECENTRE_MARGIN);

    const setPanBounds = (preset: RigPreset, r: TerrainRegion) => {
      preset.panBounds = { minX: r.minX + 6, maxX: r.maxX - 6, minZ: r.minZ + 6, maxZ: r.maxZ - 6 };
    };
    const rigPreset: RigPreset = {
      target: posAt(0),
      radius: 44,
      minRadius: 14,
      maxRadius: 110,
      heightAt,
      edgePan: false,
    };
    setPanBounds(rigPreset, land.region);

    /** The leader has come within RECENTRE_MARGIN of the land's edge: build the
     *  land afresh round them, swap, and let the old one go. Riders, camera
     *  and parley carry on untouched (no scene switch). */
    const recentre = (force = false): void => {
      if (disposed) return;
      // A forced rebuild (a late county's structures, the look bench) asked for
      // while one is building is KEPT: it runs when this one ends, round the
      // leader's place by then.
      if (force) rebuildQueued = true;
      if (rebuilding) return;
      // After a failed build: wait it out (the next slide asks again).
      if (performance.now() < retryAfter) return;
      const [lx, lz] = road.at(Math.min(pathLen, leadDist()));
      if (!rebuildQueued && !nearEdge(lx, lz, land.region)) return;
      rebuildQueued = false;
      rebuilding = true;
      void (async () => {
        let landed = false;
        try {
          const built = await buildLandAround(lx, lz);
          const next = built.land;
          if (disposed || scene.isDisposed) {
            next.dispose();
            return;
          }
          unpickable(next);
          if (shadowGen) next.terrain.receiveShadows = true;
          addShadowCasters(next.shadowCasters);
          // its trees cast only while the rig is close, as the first land's do
          // (the first land's gate went with it: old.dispose() below)
          if (shadowGen) next.gateTreeShadows(shadowGen);
          const old = land;
          land = next; // from here every drape stands on the new land
          if (rig) setPanBounds(rigPreset, next.region);
          placesOff?.();
          placesOff = attachPlaces(next, built.ids);
          landCounties = built.ids;
          const before = [scene.meshes.length, scene.textures.length, scene.materials.length];
          // the old land's casters leave the shadow map's list with it
          const rl = shadowGen?.getShadowMap()?.renderList;
          if (rl) {
            for (const m of old.shadowCasters) {
              const i = rl.indexOf(m);
              if (i >= 0) rl.splice(i, 1);
            }
          }
          old.dispose();
          sweep(landMats);
          landMats = built.mats;
          const after = [scene.meshes.length, scene.textures.length, scene.materials.length];
          rebuilds.push({
            ms: buildMs[buildMs.length - 1],
            at: [Math.round(lx), Math.round(lz)],
            meshes: [before[0], after[0]],
            textures: [before[1], after[1]],
            materials: [before[2], after[2]],
          });
          console.info(
            `[road] re-centred on (${lx.toFixed(0)}, ${lz.toFixed(0)}) in ${buildMs[buildMs.length - 1]} ms — ` +
              `meshes ${before[0]}->${after[0]}, textures ${before[1]}->${after[1]}, materials ${before[2]}->${after[2]}`,
          );
          landed = true;
        } catch (err) {
          console.error('[road] re-centre failed (keeping the old land):', err);
          retryAfter = performance.now() + RECENTRE_RETRY_MS;
        } finally {
          rebuilding = false;
        }
        // The column may have ridden on while the land was building, or a
        // forced rebuild been asked for: only after a build that LANDED (a
        // failed one leaves the leader as near the edge as before and would be
        // asked again at once, in a loop — it waits out its back-off instead).
        if (landed && !disposed) recentre();
      })();
    };

    const slideTo = (newFrac: number) => {
      if (newFrac > frac) rideEpoch++;
      frac = Math.max(frac, newFrac);
      retuneSky();
      for (const r of riders) {
        // (P2.5) one the fight holds down stays where he fell: the column rides on without him
        // (a man killed on the riding column is left on the road - P2.1a, G#6); one it let rise
        // catches up down the road from where he stood (his `dist` is still the old one).
        if (fight.fightDown.has(r.cid) || seatOf.has(r.cid)) continue;
        const idx = riders.indexOf(r);
        const toD = leadDist() - r.offset;
        const dest = placeAt(toD, idx);
        // Down the road's own bends and the land's own height, not a chord.
        const waypoints: Vector3[] = [];
        const steps = Math.max(1, Math.ceil(Math.abs(toD - r.dist) / WAYPOINT_STEP));
        for (let s = 1; s < steps; s++) waypoints.push(placeAt(r.dist + ((toD - r.dist) * s) / steps, idx).pos);
        r.dist = toD;
        r.yaw = dest.yaw;
        void r.wisp.walkTo(dest.pos, { speed: 3.2, waypoints });
        // Refreshing the contact under a held pose does not restart the settle.
        pose(r, dest.pos.y - FIGURE_FLOAT);
      }
      // 2026-09-17 playtest: the camera abandoned the column as riders slid forward;
      // ease the rig target along with the leader instead of stranding it at the start.
      rig?.moveTo(posAt(0));
      recentre();
    };

    /** A rider the fight laid out (dead, or senseless while it lasts): left on the road, no
     *  longer one of the column to click, hail or list (carbon C09; endFightBodies stands every
     *  living one back up, so after the fight only the dead lie). */
    const fallen = (cid: string): boolean => fight.fightDown.get(cid) === 'rest';
    /** A rider under the pointer (the road's own pick key; never the lord). */
    const roadPick = (pick: { pickedMesh?: { metadata?: unknown } | null } | null | undefined): { id: string; name: string } | null => {
      const n = (pick?.pickedMesh?.metadata as { roadNpc?: { id: string; name: string } } | null | undefined)?.roadNpc;
      return n && !fallen(n.id) ? { id: n.id, name: n.name } : null;
    };
    // Click a companion (the LEFT button only - a right-click is the menu below): a parley in the
    // saddle. With a talk open, another rider is called INTO it (core/npcMenu's "Bring them into
    // the talk"), never a second talk over the first (P2.5: it used to replace the talk).
    scene.onPointerObservable.add((info) => {
      if (info.type !== PointerEventTypes.POINTERTAP || info.event.button !== 0) return;
      const npc = roadPick(info.pickInfo);
      if (!npc) return;
      const dlg = ctx.ui.dialogue;
      if (!dlg.isOpen) this.talkTo(ctx, npc, slideTo, life);
      else if (dlg.hasMember(npc.id)) {
        if (dlg.isMinimized) dlg.restore();
      } else if (dlg.inLiveParley) inviteToParley(ctx.ui, ctx.api, npc);
      // (a road event's choice stands in the box: the click waits for it to be answered - and an
      // ENDED talk, or one at the gate, takes nobody in: neon C21)
    });

    // A CAUGHT HAND ON THE COLUMN (P2.5): the red hand's witness answers through the one handler
    // (core/entryEvents); the road lends its talk door. Nobody walks on the column: no stride to
    // halt, no walk-up (they ride beside him), no stamps.
    const entryEvents = createEntryEvents({
      ui: ctx.ui,
      api: ctx.api,
      ready: () => !!window.__sovereign?.ready,
      disposed: () => disposed || scene.isDisposed,
      placeOf: () => undefined,
      placeNow: () => undefined,
      stampJoiner: () => undefined,
      stopWalking: () => undefined,
      nameBeat: () => undefined,
      talkTo: (npc) => this.talkTo(ctx, npc, slideTo, life, { inParley: true }),
      openingFace: () => undefined,
      walkUpToPlayer: async () => undefined,
      npcAnchor: () => null,
      reformCaught: () => undefined,
      afterChoice: () => undefined,
      refreshPeople: () => undefined,
    });
    const onCaughtSneaking = (e: Event): void => {
      const ev = (e as CustomEvent<EntryEvent>).detail;
      if (ev) entryEvents.handleCaughtSneaking(ev);
    };
    window.addEventListener('sovereign:caught-sneaking', onCaughtSneaking);
    scene.onDisposeObservable.add(() => window.removeEventListener('sovereign:caught-sneaking', onCaughtSneaking));

    // THE KEEP'S OWN ACTIONS ON THE ROAD (on-foot P2.3 / P2.5, S5.1): a rider's card and his
    // gesture wheel (the combat ring through the fight above, the red hand, the orders), the Body
    // Ring, the middle-click - core/tierActions, ONE system. The road lends its riders, its talk
    // and its fight; it has no body engine, no dead laid on the column, no furniture, no walk:
    // those members are ABSENT (R-W2 #7), so no entry that needs one is offered - nor a ground
    // sit (the deed menu's road_held refuses it on the column).
    const actions = mountTierActions({
      scene,
      ui: ctx.ui,
      api: ctx.api,
      logTag: '[road]',
      present: true,
      spotlightMode: false,
      get playerWisp() { return riders[0]?.wisp ?? null; },
      row: (cid) => rowById.get(cid),
      player: () => colPlayer,
      // the column is one room: every rider is near him (the lord apart)
      nearPeople: () => rows.filter((r) => !fallen(r.id)).map((r) => ({ ...r, name: r.name ?? 'someone' })),
      isLive: (cid) => cid !== lordId && !!riderOf(cid) && !fallen(cid),
      body: (cid) => (cid === lordId ? null : riderOf(cid)?.wisp ?? null),
      placeId: () => 'road',
      placeName: () => `On the road to ${j.to_name ?? 'your destination'}`,
      groundNoun: () => 'ground',
      talkTo: (npc) => this.talkTo(ctx, npc, slideTo, life),
      approachTalk: (npc, after, o) => {
        this.talkTo(ctx, npc, slideTo, life, { noGreeting: o?.noGreeting });
        after?.();
      },
      refresh: () => { for (const r of riders) if (!fight.fightDown.has(r.cid)) repose(r); },
      caught: (ev) => entryEvents.handleCaughtSneaking(ev),
      pickPerson: (pick) => roadPick(pick),
      pickSelf: () => false,
      stationHere: () => false,
      // the road's own way into a talk (the street's word for it)
      extraItems: (at: ExtraAt) => (at.kind === 'person' && at.slot === 'open'
        ? [{ label: 'Parley', icon: 'voice', group: 'talk', action: () => this.talkTo(ctx, at.npc, slideTo, life) }]
        : []),
      folio: {},
      fight,
    });
    // Right click (no drag): a rider's card. Nothing else on the road has a menu.
    onRightClick(scene, (ev, pick) => {
      const npc = roadPick(pick);
      if (!npc) return;
      const card = actions.personMenu(npc, ev.clientX, ev.clientY);
      if (card.items.length > 0) ctx.ui.contextMenu.show(ev.clientX, ev.clientY, card.title, card.items, card.header);
    });

    // 'Ride on' ticks from the JourneyBar keep working here: slide the
    // column when the world moves, and let arrival navigation take over.
    // (The listener itself is up since create() began; it hands on from here.)
    link.slide = slideTo;

    // Harness hook: drive a saddle parley from Playwright without pixel-
    // hunting a wisp (same pattern as the interior's __sovereignTalk).
    window.__sovereignRoadTalk = (npcId?: string) => {
      const talkable = present.filter((p, i) => i > 0 && !p.is_placeholder);
      const target = talkable.find((p) => p.id === npcId) ?? talkable[0];
      if (!target) return null;
      this.talkTo(ctx, target, slideTo, life);
      return target.name;
    };
    // Look-bench hooks: ride on without a backend tick, and read what the
    // scene holds (the re-centre's leak check, the hooves on the ground).
    const hooks = window as unknown as RoadHooks;
    hooks.__sovereignRoadNudge = (units: number) => {
      slideTo(frac + units / pathLen);
      const [x, z] = road.at(leadDist());
      return { frac, lead: [Math.round(x * 10) / 10, Math.round(z * 10) / 10], rebuilding };
    };
    hooks.__sovereignRoadRebuild = () => {
      recentre(true);
    };
    requestRebuild = () => recentre(true);
    // Look bench: stand the column at a fraction of the road at once (no ride),
    // to look at a place the road runs through; the land is built afresh there.
    hooks.__sovereignRoadWarp = (f: number) => {
      frac = Math.max(0, Math.min(1, f));
      cartD = leadDist();
      riders.forEach((r, i) => {
        if (seatOf.has(r.cid)) return;
        const toD = leadDist() - r.offset;
        const dest = placeAt(toD, i);
        r.dist = toD;
        r.yaw = dest.yaw;
        r.wisp.setAnchor(dest.pos);
        pose(r, dest.pos.y - FIGURE_FLOAT);
        r.wisp.settleNow();
      });
      const [x, z] = road.at(leadDist());
      recentre(true);
      return { frac, lead: [Math.round(x * 10) / 10, Math.round(z * 10) / 10] };
    };
    hooks.__sovereignRoadDebug = () => ({
      rebuilding,
      rebuilds,
      buildMs,
      region: land.region,
      extent: land.extent,
      stats: land.stats,
      bridges: land.bridges.length,
      fords: land.fords.length,
      landCounties,
      countyPayloads: [...countyPayloads.keys()],
      places: places
        ? {
            count: places.stats.places,
            stacked: places.stats.stacked,
            draws: places.stats.draws(),
            verts: places.stats.verts(),
            list: places.benchList(),
            names: labels.report().filter((n) => n.shown).map((n) => n.text),
            hidden: labels.report().filter((n) => !n.shown).map((n) => `${n.text} (${n.why})`),
          }
        : null,
      counts: { meshes: scene.meshes.length, textures: scene.textures.length, materials: scene.materials.length },
      riders: riders.map((r) => {
        const a = r.wisp.anchor;
        const pr = herd?.probe(heightAt)[herdSpecs.findIndex((s) => s.id === r.cid)]; // (a carriage seat has none)
        return {
          x: a.x,
          z: a.z,
          ground: heightAt(a.x, a.z),
          // The lowest of the four hooves, and how far it is from the land under it.
          hoof: pr ? Math.min(...pr.hooves.map((hv) => hv.y)) : null,
          hoofGap: pr ? pr.hooves.map((hv) => hv.y - hv.ground) : null,
          // The saddle seat's top against the height stated to the rider.
          saddle: pr ? pr.seatY : null,
          seat: r.seat,
          gait: pr ? pr.gait : null,
          speed: pr ? pr.speed : null,
          yaw: r.wisp.root.rotation.y,
          heading: r.yaw,
        };
      }),
      horses: herd
        ? { meshes: 1, verts: herd.mesh.getTotalVertices(), coats: herdSpecs.map((s) => s.look.coat.name) }
        : null,
    });

    const riding = present.length - 1;
    // A FOOT journey's banner says walking, never riding (P2.5, the orchestrator's wording).
    ctx.ui.setBanner(
      `On the road to ${j.to_name ?? 'your destination'}`,
      life.mounted
        ? (riding > 0
          ? 'Ride & talk — click a rider to speak; each exchange carries the column further.'
          : 'You ride alone.')
        : (riding > 0
          ? 'Walk & talk — click a companion to speak; each exchange carries you further along the road.'
          : 'You walk alone.'),
    );
    // (the trail the other tiers set: this tier used to keep the previous
    // tier's, so the road still read "The Known World › <the county>")
    ctx.ui.setBreadcrumb([
      { label: 'The Known World', action: () => void ctx.goto('overworld', {}, { ascend: true }) },
      { label: `On the road to ${j.to_name ?? 'your destination'}` },
    ]);

    rig = new CameraRig(scene, rigPreset);
    Object.assign((scene.metadata ??= {}), { rig });

    retuneSky();
    // A tick that landed while the land was building: ride on to it now.
    const late = link.pending as number | null; // set by onTick across the awaits above
    if (late !== null && late > frac) {
      console.info(`[road] riding on to the buffered tick t=${late.toFixed(4)} (column built at ${frac.toFixed(4)})`);
      slideTo(late);
    }
    link.pending = null;

    // The road had NO leave handler at all — the only ways out of a ride &
    // talk were Take Leave and the NPC's [farewell]. Backspace now closes a
    // live parley through the ONE path (server included), matching the other
    // tiers. Escape is the pause menu here as everywhere else and must not end
    // a conversation.
    scene.onKeyboardObservable.add((k) => {
      if (k.type !== KeyboardEventTypes.KEYDOWN) return;
      const key = k.event.key;
      if ((key === 'Escape' || key === 'Backspace') && ctx.ui.dialogue.isMinimized) {
        ctx.ui.dialogue.restore(); // the chip is a layer; peel it first
        return;
      }
      if (key === 'Backspace' && ctx.ui.dialogue.isOpen) {
        if (!closeActiveParley()) ctx.ui.dialogue.close();
        ctx.ui.bubbles.clear();
      }
    });
  }

  /** Ride & talk through the global parley loop — no bubbles over the
   *  column, road flavour on the quiet turns, each exchange carrying the
   *  journey forward (and reining it in when the road interrupts).
   *
   *  THROUGH THE GATE (towns-missing B5): a turn that reaches the destination
   *  is not an interruption. The talk stays open on the companion's last line,
   *  the gate's narration follows it, and the chip row gives way to "Enter
   *  <town>" ("Ride in" for his keep). EVERY way the talk then closes — that
   *  chip, Take Leave, Backspace, the talk settling, a [farewell] — runs the
   *  parley's ONE close path (closeActiveParley: the server is told, so no
   *  parley is stranded on a road that no longer exists) and its onEnded
   *  enters the destination, once. Escape stays the pause menu. */
  private talkTo(
    ctx: TierContext,
    npc: { id: string; name: string },
    slideTo: (frac: number) => void,
    life: RoadLife,
    /** `inParley`: the SERVER already opened this talk (/api/fight/after-talk, a caught hand's
     *  witness) - taken up, never a second opener (core/parleyHooks' rule, as the street's engage
     *  and the keep's talkTo). `noGreeting`: it opens on a deed (a Feed sent into it). */
    opts: { inParley?: boolean; noGreeting?: boolean } = {},
  ): void {
    const dlg = ctx.ui.dialogue;
    // The arrival this talk rode through (null: still on the road).
    let arrived: RideArrival | null = null;
    // The gate's narration is owed: it reads AFTER the companion's last line
    // (onRide runs before the turn is spoken; the chip row is set after it).
    let gateOwed = false;
    // The arrival turn's events, held until the gate line has been said (sayGate).
    const lateEvents: string[] = [];
    // One-shot: the destination is entered once, whichever close came first.
    let entered = false;
    let gateTimer: number | null = null;
    const sayGate = (): void => {
      if (!gateOwed || !arrived) return;
      gateOwed = false;
      if (gateTimer !== null) {
        window.clearTimeout(gateTimer);
        life.timers.delete(gateTimer);
        gateTimer = null;
      }
      // Fixed narration (nobody's voice): the column at the gate.
      // A FOOT journey's gate lines walk in (P2.5, the orchestrator's wording).
      dlg.addNarration(
        life.mounted
          ? (arrived.ride_in
            ? `The walls of ${arrived.name} rise over the road — the column rides in under the gate.`
            : `The gate of ${arrived.name} stands open ahead — the column reins in to a walk.`)
          : (arrived.ride_in
            ? `The walls of ${arrived.name} rise over the road — the party walks in under the gate.`
            : `The gate of ${arrived.name} stands open ahead — the party slows at the road's end.`),
      );
      // The arrival turn's own events (the reeve's welcome) read AFTER the companion's last
      // line and the gate, never before them (onRide runs before the turn is spoken).
      for (const line of lateEvents.splice(0)) dlg.addNarration(line);
    };
    const enter = (): void => {
      if (!arrived || entered) return;
      entered = true;
      // The player already left the road (a breadcrumb, the map): the arrival
      // stands on the server, but a goto now would yank him from where he went.
      if (life.gone()) return;
      window.dispatchEvent(new CustomEvent('sovereign:journey'));
      if (Object.keys(arrived.nav ?? {}).length > 0) gotoNav(arrived.nav, { focusPlayer: true });
      else void ctx.goto('overworld', { focusPlayer: true }); // framed on him (2026-11-15)
    };
    // The way in: the talk's ONE close path (the server hears; onEnded enters).
    const gateChip = (a: RideArrival): { label: string; onPick: () => void } => ({
      label: a.ride_in ? (life.mounted ? 'Ride in' : 'Walk in') : `Enter ${a.name}`,
      onPick: () => {
        if (!closeActiveParley()) enter();
      },
    });
    // (on-foot P3.9: the per-talk gone-handler that closed a gate talk at the scene's dispose is
    // gone - SceneManager.switchTo closes every live talk at the switch's start, the server told,
    // so by the dispose there was nothing left to close; and life.gone() turns true at that start,
    // so onEnded enters nothing)
    const mounted = life.mounted;
    // The ONE hooks factory (core/parleyHooks): its inParley / noGreeting rule, the column's rows
    // for a bystander's name. No bodies to frame or bubble over: the box carries the talk.
    openParley(ctx.ui, ctx.api, npc, createParleyHooks({
      playerName: () => null,
      playerAnchor: () => null,
      npcAnchor: () => null,
      cidByName: (name) => life.rows.find((r) => r.name === name)?.id ?? null,
      rows: () => life.rows,
      player: () => life.player,
    }, opts, {
      bubbles: false,
      get settledLine(): string {
        return arrived ? '(The talk ends at the gate.)'
          : mounted ? '(The talk settles into hoofbeats for a while.)' : '(The talk settles into footfalls for a while.)';
      },
      errorLine: '(The wind takes your words — try again.)',
      // (a staging key overrides the factory's: a talk the server opened, or one a deed opens, has none)
      ...(opts.inParley || opts.noGreeting ? {} : {
        greeting: mounted ? `You bring your horse alongside ${npc.name}'s.` : `You fall into step beside ${npc.name}.`,
      }),
      // Once the gate is reached the way in stands for the rest of the talk,
      // re-read after every turn (parley's sayTurn), so a reply cannot take it.
      standingChips: () => {
        if (!arrived) return [];
        sayGate();
        return [gateChip(arrived)];
      },
      onRide: (ride) => {
        slideTo(ride.frac);
        // A talked ride raises the town ahead too (B6: JourneyBar.talkStep runs
        // one people step between turns, never under a tick). At the gate the
        // rest finishes behind the arrival veil instead.
        if (!ride.arrived) window.dispatchEvent(new Event('sovereign:ride-talk-turn'));
        if (ride.arrived) {
          if (!arrived) lateEvents.push(...ride.events.slice(0, 2));
        } else {
          for (const line of ride.events.slice(0, 2)) dlg.addNarration(line);
        }
        if (ride.arrived) {
          if (arrived) return;
          arrived = ride.arrival ?? { name: 'your destination', nav: {} };
          gateOwed = true;
          // The pen shuts and the seal becomes the way in (bug
          // 20261109-201328, 2026-11-15): the player kept sending turns after
          // the gate. The talk stays up to be read; the seal waits out the
          // reply still being written, then enters by the chip's own path.
          dlg.setGateway(gateChip(arrived));
          // The journey is over on the server: the bar's Ride on goes now, not
          // when he rides in (a tick from it would ride a road that is gone).
          window.dispatchEvent(new CustomEvent('sovereign:journey'));
          // A turn with no spoken line (a lull) never re-reads the chip row:
          // the way in gets its own beat.
          const t = window.setTimeout(() => {
            life.timers.delete(t);
            gateTimer = null;
            if (life.gone() || entered || !gateOwed || !arrived) return;
            sayGate();
            if (dlg.isOpen) dlg.setChips([gateChip(arrived)]);
          }, GATE_BEAT_MS);
          gateTimer = t;
          life.timers.add(t);
          return;
        }
        if (ride.interrupted) {
          const shout = mounted
            ? 'A shout from the outriders — the column reins in.'
            : 'A shout from the head of the column — the party halts.';
          // THE SERVER CLOSED THE TALK WITH THE INTERRUPT (on-foot P3.9, P3.7 R-W3 #2): the box
          // stays to be read on the shout, its pen shut and its Leave live, and every way it
          // closes from here (the timer below, Leave, a breadcrumb's switch) is serverKnows - no
          // second leave, no turn sent into a talk the server has ended.
          //
          // THE SHOUT READS AFTER THE REPLY (neon C14 / carbon C07): onRide runs before the turn's
          // words are said (parley.ts), so the shout and the ended box wait one task - the turn
          // the payload already holds is painted by then (its awaits are the box's own). A turn
          // that closed the box itself (the talk settling, a farewell) is not ended twice.
          const closed = ride.parley_closed === true;
          const shoutTimer = window.setTimeout(() => {
            life.timers.delete(shoutTimer);
            if (life.gone() || !dlg.isOpen) return;
            if (!closed || dlg.isEnded || !endActiveParley(shout, true)) dlg.addNarration(shout);
          }, 0);
          life.timers.add(shoutTimer);
          let waited = false;
          const handOver = (): void => {
            const timer = window.setTimeout(() => {
              life.timers.delete(timer);
              // The player already left the road (the scene's dispose clears
              // this timer; this guards the rest): a goto now would yank them
              // from wherever they went.
              if (life.gone()) return;
              // A toll's "Speak with the keeper" may already hold the box and
              // the column (Atlas phase 4c): leave both, and this scene, to it
              // — the goto would shut the box under the keeper parley.
              if (tollTalkActive()) return;
              // THE ROAD DOES NOT CUT AWAY MID-FIGHT (on-foot P2.5, G#8): the hand-over waits
              // for the fight's end (a timer of the scene's like this one), then goes as ever.
              // The end is the fight's SETTLING (carbon C04): its last blows played and the talk
              // after it - the foe still before him - had out; the road goes when that talk ends.
              if (ctx.ui.fight.live || fightSettling() || (waited && dlg.inLiveParley)) {
                waited = true;
                handOver();
                return;
              }
              // Whatever talk stands now closes through its one path (neon C14): the interrupted
              // one was ended serverKnows (its close tells nobody again), one opened since - a
              // rider clicked inside the 1.6 s, the talk after a fight - is left on the server.
              if (!closeActiveParley()) dlg.close();
              window.dispatchEvent(new CustomEvent('sovereign:journey'));
              // Back on the map, framed on the halted party (2026-11-15).
              void ctx.goto('overworld', { focusPlayer: true });
            }, INTERRUPT_MS);
            life.timers.add(timer);
          };
          handOver();
        }
      },
      // Every close path ends here (after the server heard): through the gate.
      onEnded: () => enter(),
    }));
  }
}
