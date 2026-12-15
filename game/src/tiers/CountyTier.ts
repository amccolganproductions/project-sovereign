import {
  Color3,
  KeyboardEventTypes,
  Matrix,
  MeshBuilder,
  PointerEventTypes,
  Scene,
  StandardMaterial,
  TransformNode,
  Vector3,
} from '@babylonjs/core';
import type { AbstractMesh, Mesh } from '@babylonjs/core';
import { AdvancedDynamicTexture, TextBlock } from '@babylonjs/gui';
import { CLEAR, PALETTE, applyHouseGrade, flatMat } from '../render/palette';
import { atmosphereOf, installAtmosphere } from '../render/atmosphere';
import { installWeather } from '../render/weather';
import { driveSceneSnow } from '../render/snowCover';
import { CameraRig } from '../core/CameraRig';
import { onRightClick } from '../core/interact';
import { closeActiveParley, isParleyHiddenForMapOverlay } from '../core/parley';
import { planSession } from '../core/planSession';
import { fmtLSD } from '../core/money';
import { worldStore } from '../world/WorldStore';
import type { Heightfield } from '../world/Heightfield';
import { CHART_BEARING } from '../world/atlas/atlasLand';
import { atlasWorld } from '../world/atlas/atlasWorld';
import { buildRegionLand } from '../world/county/countyLand';
import { prewarmCountyTiles } from '../render/texPrewarm';
import { PlaceLabels, buildPlaces, innCardText, innDisplayName, placePads } from '../world/county/places';
import type { PlaceInfo, PlaceLabelSpec } from '../world/county/places';
import { LiveRouteLayer } from '../world/liveRoute';
import { makeWorldLabel } from '../world/labels';
import { roadPointAt } from '../sim/PositionModel';
import { PlaceCard } from '../ui/PlaceCard';
import type { PlaceCardAction, PlaceCardData } from '../ui/PlaceCard';
import type { CountyPayload, OverworldPayload, PlayerWalkPeek, WarMapCounty, WarMapSighting } from '../net/BackendAPI';
import { WAR_SIGHTING_LABEL, WAR_STATUS_LABEL, warAgeLabel, warReportStamp } from '../world/PoliticalOverlay';
import { standInTown, townCastleEntry, townDoorOf } from './interiorWayOut';
import { afterFootTravel } from '../core/tierCrossing';
import { landWhereHeld, withSally } from '../ui/sally';
import type { Tier, TierContext, TierParams } from '../core/SceneManager';

interface ZoneMeta {
  locId: string;
  locType: string;
  locName: string;
  /** What its card's lead does: descend to settlement, enter a structure, or enter a POI. */
  kind: 'settlement' | 'poi' | 'structure';
}

/** The county map draws the live road at this size against the world map's. */
const ROUTE_SCALE = 0.4;
/** How near (map units; one is 500 m) the lord must stand to a structure for
 *  a click to walk him in rather than look: his castle's own landmarks, or one
 *  beside the wilderness point he has ridden to. */
const WALK_IN_REACH = 4;
/** Wilderness point kinds the map draws but the server has no open-air scene
 *  for (not in backend open_country.BIOMES): no "View" on their card. */
const NO_SCENE_POINTS = new Set(['Mountain']);
/** How long a place card waits for the server's "is it a walk?" before it is
 *  drawn without "Travel here" (the planner chip always works). */
const WALK_PEEK_MS = 800;

/** The "Travel here" hover: roughly how long the walk is. */
function walkHint(peek: PlayerWalkPeek): string {
  const m = peek.minutes;
  if (peek.same_place || m == null) return 'Close by: no time at all on foot.';
  if (m < 8) return 'A few minutes on foot.';
  return `About ${Math.round(m / 5) * 5} minutes on foot.`;
}

/**
 * Tier 2 — County. A high-detail slice of the same world space: the atlas's
 * land seen closer (world/county/countyLand.ts — the same reshaped land,
 * rivers, coast, landcover, roads and woods as the world map, re-baked at
 * county resolution, the county's border inked and the land beyond it
 * dimmed), and its PLACES (world/county/places/: the castles — the true one
 * in miniature once visited — towns inside their walls, villages, inns,
 * mines, toll houses, the landmarks and the open country's cairns) as
 * clickable tokens, their names laid out never to overprint. A click on any
 * place gives its card (ui/PlaceCard.ts), whose lead enters. A journey being
 * ridden through the county is drawn as on the world map (liveRoute.ts).
 * Roads are the t-parameterized polylines travellers will occupy in M3
 * (`?traveller=1` demos the coordinate model); the land draws them. EVERY
 * drape here samples the land's `heightAt`.
 */
export class CountyTier implements Tier {
  readonly name = 'county' as const;

  async create(ctx: TierContext, params: TierParams): Promise<Scene> {
    const scene = new Scene(ctx.engine);
    scene.clearColor = CLEAR.sky;
    applyHouseGrade(scene);
    // Warm key, cool fill, from the shared atmosphere — see SettlementTier.
    installAtmosphere(scene, { tier: 'county' });
    // A county is wide: a bigger box, and more in it.
    const weather = installWeather(scene, { county: params.id ?? null, cap: 560 });
    const setSnowCounty = driveSceneSnow(scene); // the castle miniatures stand in the county's lying snow

    try {
      const tilesWarm = prewarmCountyTiles().catch((err) =>
        console.warn('[county] county tiles not prewarmed:', err),
      );
      const [world, hf] = await Promise.all([
        worldStore.overworld(ctx.api),
        worldStore.heightfield(ctx.api),
      ]);
      const countyId = params.id ?? world.locations.find((l) => l.type === 'County')?.id;
      if (!countyId) throw new Error('no county found in world data');
      const county = await ctx.api.county(countyId);
      weather.retune(county.weather?.county ?? countyId); // the store was just fed by this payload
      setSnowCounty(county.weather?.county ?? countyId);
      await tilesWarm;
      await this.build(ctx, scene, county, world, hf);
    } catch (err) {
      console.error('[county] failed to load:', err);
      ctx.ui.setBanner('The County', 'Backend offline or county unavailable');
      Object.assign((scene.metadata ??= {}), {
        rig: new CameraRig(scene, {
          target: Vector3.Zero(),
          radius: 120,
          minRadius: 20,
          maxRadius: 240,
        }),
      });
    }
    return scene;
  }

  private async build(
    ctx: TierContext,
    scene: Scene,
    county: CountyPayload,
    world: OverworldPayload,
    hf: Heightfield,
  ): Promise<void> {
    // The atlas's light (its held north-west chart bearing), so the county's
    // hillshade is the world map's — before anything reads the sun.
    atmosphereOf(scene)?.setChartBearing(CHART_BEARING);
    // Region: county polygon bbox with padding, clamped to the world.
    const ring = county.county.polygon?.[0] ?? [];
    let minX = county.county.x - 60;
    let maxX = county.county.x + 60;
    let minZ = county.county.y - 60;
    let maxZ = county.county.y + 60;
    if (ring.length > 0) {
      minX = Math.min(...ring.map((p) => p[0]));
      maxX = Math.max(...ring.map((p) => p[0]));
      minZ = Math.min(...ring.map((p) => p[1]));
      maxZ = Math.max(...ring.map((p) => p[1]));
    }
    const PAD = 14;
    minX = Math.max(0, minX - PAD);
    minZ = Math.max(0, minZ - PAD);
    maxX = Math.min(hf.width, maxX + PAD);
    maxZ = Math.min(hf.height, maxZ + PAD);
    const region = { minX, minZ, maxX, maxZ };
    const spanX = maxX - minX;
    const spanZ = maxZ - minZ;
    const diag = Math.hypot(spanX, spanZ);

    // `?countyKit=1`: one of every place model laid out on open ground near
    // the county's middle, for review (the look bench's kit shots).
    // `?countyKit=x,z` lays it out there instead.
    const kitParam = new URLSearchParams(location.search).get('countyKit');
    const kitXZ = kitParam?.split(',').map(Number);
    const kitAt = !kitParam
      ? null
      : kitXZ && kitXZ.length === 2 && kitXZ.every(Number.isFinite)
        ? { x: kitXZ[0], z: kitXZ[1] }
        : kitSite(hf, county);
    if (kitAt) console.info(`[county] kit gallery at ${kitAt.x.toFixed(1)},${kitAt.z.toFixed(1)}`);

    // The land: terrain, sea, rivers, roads, bridges, fords, woods, fields
    // and the county's own border — the atlas seen closer, the mesh running
    // on past the pan bounds and fading into the sky (no slab edge). Its
    // places are kept flat and clear of trees (their footprints, from the
    // data alone: places/index.ts placePads).
    const land = await buildRegionLand(scene, {
      world,
      hf,
      region,
      focusCounty: county.county.id,
      pads: placePads(world, [county], kitAt),
    });
    const heightAt = land.heightAt;

    // Roads — the polylines the §3 position model parameterizes by t. The
    // land draws them (the King's Road a causeway, local roads rutted
    // tracks); these are only for the traveller demo below.
    const roadPaths = county.roads
      .filter((r) => r.path && r.path.length > 1)
      .map((r) => r.path!);

    // `?traveller=1`: a wisp walks the longest road via roadPointAt — a live
    // proof that road-t positions resolve to exact world coordinates.
    if (new URLSearchParams(location.search).get('traveller') === '1' && roadPaths.length > 0) {
      const pathLen = (p: [number, number][]) => {
        let l = 0;
        for (let i = 1; i < p.length; i++) l += Math.hypot(p[i][0] - p[i - 1][0], p[i][1] - p[i - 1][1]);
        return l;
      };
      const longest = roadPaths.reduce((a, b) => (pathLen(a) >= pathLen(b) ? a : b));
      const wisp = MeshBuilder.CreateSphere('traveller', { diameter: 1.4, segments: 8 }, scene);
      const glow = new StandardMaterial('mat:traveller', scene);
      glow.emissiveColor = PALETTE.goldBright;
      glow.disableLighting = true;
      wisp.material = glow;
      scene.onBeforeRenderObservable.add(() => {
        const t = (performance.now() / 30_000) % 1;
        const [x, z] = roadPointAt(longest, t);
        wisp.position.set(x, heightAt(x, z) + 1.2, z);
      });
    }

    // --- the places ----------------------------------------------------------
    const aw = await atlasWorld(world, hf); // the session's (cached: the land just used it)
    const places = buildPlaces(scene, {
      world,
      counties: [county],
      heightAt,
      region,
      aw,
      api: ctx.api,
      kitAt,
      bridges: land.bridges,
    });
    const gui = AdvancedDynamicTexture.CreateFullscreenUI('labels', true, scene);
    const card = new PlaceCard(ctx.ui.root);
    let warCounty: WarMapCounty | null = null;
    const warByLoc = new Map<string, WarMapSighting[]>();
    const warMeshes: Mesh[] = [];
    const warLabels: TextBlock[] = [];
    scene.onDisposeObservable.add(() => {
      for (const m of warMeshes) m.dispose();
      for (const t of warLabels) t.dispose();
      card.dispose();
      places.dispose();
    });

    // THE ONE ENTRY RULE (user, 10-22; bug inbox 10-21 eve): a click on ANY
    // place opens its card — what it is, what it holds, what can be done —
    // and the card's lead button enters exactly as the old click did (descend
    // to a town or a castle, walk into a landmark, go into an inn or a mine,
    // view an open-country point). A right-click gives the same actions as a
    // compact menu at the cursor; a second click on the place whose card is up
    // runs its lead (PlaceCard.secondClick: a double-click still goes in).
    // A town used to descend on the first click, a mine to walk straight in
    // and an inn to give its card: three rules for one gesture.
    const metaOf = (p: PlaceInfo): ZoneMeta => ({
      locId: p.id, locType: p.type, locName: p.name, kind: p.action === 'card' ? 'structure' : p.action,
    });
    const screenOf = (p: PlaceInfo): { x: number; y: number } | undefined => {
      const cam = scene.activeCamera;
      const canvas = scene.getEngine().getRenderingCanvas();
      if (!cam || !canvas) return undefined;
      const e = scene.getEngine();
      const v = Vector3.Project(
        new Vector3(p.x, p.ground + p.height * 0.5, p.z),
        Matrix.Identity(),
        scene.getTransformMatrix(),
        cam.viewport.toGlobal(e.getRenderWidth(), e.getRenderHeight()),
      );
      const r = canvas.getBoundingClientRect();
      return { x: r.left + (v.x / e.getRenderWidth()) * r.width, y: r.top + (v.y / e.getRenderHeight()) * r.height };
    };
    // "Travel here" is offered only where it would walk (the server's own
    // judgement, asked before the card is drawn so no button shifts under the
    // cursor), its hover saying roughly how long. A far place, a lord on the
    // road, or a server slower than WALK_PEEK_MS gets only "Plan a journey" —
    // which always works. `cardAsk` drops the answer to an earlier click.
    let cardAsk = 0;
    const walkChip = async (p: PlaceInfo): Promise<PlaceCardAction | null> => {
      const peek = await Promise.race([
        ctx.api.playerWalk(p.id).catch(() => null),
        new Promise<null>((res) => setTimeout(() => res(null), WALK_PEEK_MS)),
      ]);
      if (!peek?.walk) return null;
      return { label: 'Travel here', title: walkHint(peek), travel: true, run: () => void travelTo(p) };
    };
    const openCard = (p: PlaceInfo, at?: { x: number; y: number }) => {
      const ask = ++cardAsk;
      void walkChip(p).then((travel) => {
        if (ask !== cardAsk || scene.isDisposed) return;
        card.show(cardFor(p, travel), at ?? screenOf(p));
      });
    };
    const planChip = (p: PlaceInfo): PlaceCardAction => ({
      label: 'Plan a journey',
      run: () => ctx.ui.tripPlanner.open({ destinationId: p.id, destinationName: p.name }),
    });
    /** What stands in or at a place, for its card: an open-country point's
     *  landmarks and set-pieces, a castle's stacked landmarks (old worlds). */
    const holdsLine = (p: PlaceInfo): string | undefined => {
      const names: string[] = [];
      const seen = new Set<string>();
      const add = (id: string, name: string) => {
        if (seen.has(id)) return;
        seen.add(id);
        names.push(name);
      };
      for (const h of p.held ?? []) add(h.id, h.name);
      for (const h of p.holds ?? []) add(h.id, h.name);
      for (const s of p.stack) if (s.type !== 'Kit') add(s.id, p.wild ? s.kind : s.name);
      if (!names.length) return undefined;
      return `${p.wild ? 'Here' : 'Also here'}: ${names.join(', ')}.`;
    };
    /** An open-country point's "Go straight into: <landmark>" chips — the
     *  backend's `holds` first (its host landmark leading), then any landmark
     *  drawn inside it. Only a landmark with a real inside of its own: `holds`
     *  lists everything under the point, and a set-piece (the salt pans) IS
     *  the point's own scene, a toll house keeps its own card. */
    const straightInto = (p: PlaceInfo): PlaceCardAction[] => {
      const out: PlaceCardAction[] = [];
      const seen = new Set<string>();
      const add = (id: string, name: string, kind: string | undefined, x: number, z: number) => {
        if (seen.has(id)) return;
        seen.add(id);
        out.push({
          label: `Go straight into: ${name}`,
          title: kind ? `Into the ${kind.toLowerCase()} itself, not the country round it.` : undefined,
          run: () => void enterInside({ locId: id, locType: 'Structure', locName: name, kind: 'structure' }, [x, z]),
        });
      };
      const holds = [...(p.holds ?? [])].sort((a, b) => Number(!!b.hosts) - Number(!!a.hosts));
      for (const h of holds) {
        const drawnAs = places.byId(h.id);
        const enterable = drawnAs
          ? drawnAs.action === 'structure' && drawnAs.type === 'Structure' && drawnAs.host !== p
          : !!h.hosts; // (not drawn here: only the point's own host)
        if (!enterable) continue;
        add(h.id, h.name, drawnAs?.kind ?? h.kind, drawnAs?.x ?? p.x, drawnAs?.z ?? p.z);
      }
      for (const h of p.held ?? []) add(h.id, h.name, h.kind, h.x, h.z);
      return out;
    };
    /** A place's card: the ONE list of its actions (the right-click menu shows
     *  the same list). The lead (primary) is first and is what entering means
     *  for that place; then "Travel here" (only where the walk is on), "Plan a
     *  journey", and a castle's ruler. */
    const reportOf = (p: PlaceInfo): Pick<PlaceCardData, 'report' | 'reportDetail' | 'warStatus' | 'warDetail'> => {
      const base = p.report ? { report: p.report.label, reportDetail: p.report.summary || undefined } : {};
      const ids = [p.id, ...(p.held ?? []).map((h) => h.id), ...(p.holds ?? []).map((h) => h.id), ...p.stack.map((s) => s.id)];
      let hit: WarMapSighting | undefined;
      for (const id of ids) {
        const list = warByLoc.get(id);
        if (list?.length) { hit = list[0]; break; }
      }
      if (hit) {
        return { ...base, warStatus: `${WAR_SIGHTING_LABEL[hit.kind] ?? hit.kind} · ${warReportStamp(hit.source, hit.age_days)}`, warDetail: hit.summary || hit.label || undefined };
      }
      if (warCounty && (p.type === 'Fortification' || p.type === 'Settlement') && (warCounty.status === 'besieged' || warCounty.status === 'occupied')) {
        return { ...base, warStatus: `${WAR_STATUS_LABEL[warCounty.status] ?? warCounty.status} · ${warReportStamp(warCounty.source, warCounty.age_days)}`, warDetail: warCounty.label || undefined };
      }
      return base;
    };
    const cardFor = (p: PlaceInfo, travel: PlaceCardAction | null): PlaceCardData => {
      const where = p.host ? `at ${p.host.name}` : p.setting && p.setting !== p.kind ? `in the ${p.setting}` : undefined;
      const meta = metaOf(p);
      const at: [number, number] = [p.x, p.z];
      const tail = (): PlaceCardAction[] => [...(travel ? [travel] : []), planChip(p)];
      if (p.action === 'settlement') {
        // A town, a village, a castle: Enter is the old click (descend; a
        // short walk first when the lord is in this county).
        const actions: PlaceCardAction[] = [
          { label: 'Enter', primary: true, run: () => void descend(meta, at) },
          ...tail(),
        ];
        // a castle's card carries its ruler (the political map modes were only
        // a quick way to him, user 10-22): the server resolves the keep's id
        // to the title it is the seat of, else its county's
        if (p.type === 'Fortification') {
          actions.push({ label: 'The ruler', title: 'Realms & Rulers: who holds this castle.', run: () => ctx.ui.rulers.open(p.id) });
        }
        return { id: p.id, name: p.name, kind: p.kind, where, line: p.line, fact: holdsLine(p), ...reportOf(p), actions };
      }
      if (p.action === 'structure') {
        // a landmark with a purpose-built inside (old worlds: stacked at the castle)
        return {
          id: p.id, name: p.name, kind: p.kind, where, line: p.line, fact: holdsLine(p), ...reportOf(p),
          actions: [{ label: 'Enter', primary: true, run: () => void enterStructure(meta, at) }, ...tail()],
        };
      }
      if (p.action === 'poi') {
        // An inn or a mine: "Go in" is the old click (the POI entry below).
        // A wayside inn says what it is before the lord walks in (Living Inn):
        // its sign (once the building stands — the county payload's `venue`,
        // read-only), its grade, the common price of a cup and of a bed, and
        // the music tonight; one whose payload carried no venue shows the
        // map's own name and line.
        const goIn: PlaceCardAction = { label: 'Go in', primary: true, run: () => void enterPoi(meta, at) };
        if (p.type === "Traveler's Inn") {
          const text = innCardText(p.name, p.line, p.venue);
          return {
            id: p.id, name: text.name, kind: text.kind ?? p.kind, where: text.where, line: text.line,
            fact: text.fact, ...reportOf(p), note: text.note, actions: [goIn, ...tail()],
          };
        }
        return { id: p.id, name: p.name, kind: p.kind, where, line: p.line, fact: holdsLine(p), ...reportOf(p), actions: [goIn, ...tail()] };
      }
      return showCard(p, travel);
    };
    // The card of a place with no purpose-built inside (a toll house, a
    // set-piece) and of an open-country point.
    const showCard = (p: PlaceInfo, travel: PlaceCardAction | null): PlaceCardData => {
      const generic = p.type === 'Structure' || p.type === 'Toll House' || p.type === 'Kit';
      const actions: PlaceCardAction[] = [planChip(p)];
      if (travel) actions.unshift(travel);
      actions[0].primary = true;
      if (generic && p.type !== 'Kit') {
        // keepers may live there: the generic inside, as the map always gave it
        actions.push({ label: 'Look inside anyway', run: () => void enterStructure({ locId: p.id, locType: p.type, locName: p.name, kind: 'structure' }, [p.x, p.z]) });
      }
      // OPEN COUNTRY: a wilderness point is a place to stand in — its scene is
      // an open-air room of its biome. The point's OWN id goes through the same
      // entry a structure has (the server serves a point's id as its scene's
      // building and walks the lord to its entrance): a real walk in when he
      // stands near it, a spyglass look from afar (looking is not visiting).
      // It leads the card as "View" (10-14: the user read "Walk in", third
      // in line, as travel and thought the beach could not be seen). A Mountain
      // or a Crossing has no scene (absent from backend open_country.BIOMES,
      // so /api/building answers 400): those keep only the travel chips.
      //
      // "View the plains" (bug inbox 10-21 eve: the zone's card names its own
      // country), then one "Go straight into: <landmark>" per landmark the
      // point holds (a windmill in the plains: into its rooms, not the field
      // round it) — the map draws the landmark's model, but a click on it
      // opens this card (places/index.ts `pointOf`).
      const wildAll = p.wild ? straightInto(p) : [];
      if (p.wild && p.estateFort) {
        // (estates-flip) an estate mill's Riverbank point: its country IS the estate's scene (a bare point scene
        // here was the regression), so "View" descends to the estate and a walk lands him at the mill's door
        const fortId = p.estateFort;
        actions[0].primary = false;
        actions.unshift(
          { label: 'View the estate', primary: true, title: 'The estate round the mill, from its door.', run: () => void viewEstate(p, fortId) },
          ...wildAll,
        );
      } else if (p.wild && !NO_SCENE_POINTS.has(p.type)) {
        actions[0].primary = false;
        actions.unshift(
          { label: `View the ${p.kind.toLowerCase()}`, primary: true, run: () => void enterStructure({ locId: p.id, locType: p.type, locName: p.name, kind: 'structure' }, [p.x, p.z]) },
          ...wildAll,
        );
      } else if (wildAll.length) {
        // (no scene of its own — a Mountain, a Crossing — but a landmark in it)
        actions[0].primary = false;
        wildAll[0].primary = true;
        actions.unshift(...wildAll);
      }
      const facts = [p.toll ? `${fmtLSD(p.toll.per_head)} a head to pass.` : '', holdsLine(p) ?? ''].filter(Boolean);
      return {
        id: p.id,
        name: p.name,
        kind: p.kind,
        where: p.host ? `at ${p.host.name}` : p.setting && p.setting !== p.kind ? `in the ${p.setting}` : undefined,
        line: p.line,
        fact: facts.length ? facts.join(' ') : undefined,
        ...reportOf(p),
        note: generic
          ? 'No one has mapped the inside of this place yet.'
          : p.wild
            ? 'Open country. Walk in when you are near, or look from afar.'
            : 'Open country — nothing here to enter.',
        actions,
      };
    };
    // ONE navigation at a time: a double tap (or a tap and a card button) ran
    // two travel + goto flows. The latch drops when the flow ends — a goto that
    // lands disposes this scene anyway; one that fails (or moves nothing) hands
    // the map back. And every await below asks `scene.isDisposed` before it
    // acts on the answer: a player who left the county while a request was out
    // (Backspace, a crumb) is not yanked into a settlement or an interior, nor
    // handed the trip planner over another tier, when it comes back.
    let navigating = false;
    const exclusive = async (run: () => Promise<void>): Promise<void> => {
      if (navigating || scene.isDisposed) return;
      navigating = true;
      try {
        await run();
      } finally {
        navigating = false;
      }
    };
    // "Travel here": your own feet (the card offers it only when the server
    // said the walk is on). Should the world have moved since — a 409 too far,
    // or the backend napping — the planner opens aimed at the place instead.
    const travelTo = (p: PlaceInfo): Promise<void> => exclusive(async () => {
      try {
        // A besieged lord's walls: the sally port's question, a refusal's line or the watch's answer - never the
        // planner below (a siege 423 is not a road problem).
        const r = await withSally((c) => ctx.api.playerTravel(p.id, 'foot', c), {
          toName: p.name, say: (t) => ctx.ui.pushEvent(`(${t})`), land: () => landWhereHeld(ctx.api) });
        if (!r || scene.isDisposed) return;
        if (!r.journey) {
          ctx.ui.setClock(r.date, r.time);
          // (on-foot P3.8, R-W3 #13) the one post-walk hand-off - its events, the clock, the talk
          // handed off - but the county map's "Travel here" STAYS on the map (navigate: false)
          afterFootTravel(r, { say: (t) => ctx.ui.pushEvent(t), ui: ctx.ui, navigate: false });
          ctx.ui.pushEvent(`(You make your way to ${p.name}.)`);
          return;
        }
      } catch {
        /* the walk was refused after all: plan it */
      }
      if (scene.isDisposed) return;
      ctx.ui.tripPlanner.open({ destinationId: p.id, destinationName: p.name });
    });
    // The walk in: the entrance room's id, or undefined when it is only a
    // spyglass look (fog of war preserved). A structure nobody has entered has
    // NO rooms yet — the server 404s "no rooms to stand in yet" until its
    // interior has been generated, and that happens only when /api/world/
    // building/{id} is first asked for. So on that 404 build it once (the
    // same call the interior tier makes) and ask again: a near one is a real
    // walk, a far one is the honest 409 and stays a look (looking ≠ visiting).
    // The server's reach law lets a walk to a WILDERNESS structure (no outdoor
    // place around it) start from anywhere — "POIs and roads police
    // themselves" — so the lord only walks in when the outdoor place he
    // stands at is within WALK_IN_REACH of it: a landmark beside the point
    // he has ridden to, or (old worlds) one stacked on his own castle.
    // Anything farther is a look and the Travel chip does the riding (without
    // this a never-entered windmill two counties off was a three-minute walk
    // on the first click, and one across the county little better).
    const walkIn = async (id: string, at: [number, number]): Promise<string | undefined> => {
      try {
        const hud = await ctx.api.playerHud();
        if (scene.isDisposed) return undefined; // left the county: nothing to walk to
        const here = hud.location.chain.filter(
          (l) => l.x != null && l.y != null && !['County', 'Duchy', 'Kingdom'].includes(l.type),
        );
        const outdoor = here[here.length - 1];
        if (hud.journey || !outdoor || Math.hypot(outdoor.x! - at[0], outdoor.y! - at[1]) > WALK_IN_REACH) {
          return undefined;
        }
      } catch {
        return undefined; // the backend is napping: a look
      }
      try {
        return (await ctx.api.travel(id)).room_id;
      } catch (err) {
        if ((err as { status?: number } | null)?.status !== 404) return undefined; // 409 too far, 423 barred…: a look
      }
      if (scene.isDisposed) return undefined;
      try {
        await ctx.api.building(id);
        if (scene.isDisposed) return undefined; // do not walk the lord in from another tier
        return (await ctx.api.travel(id)).room_id;
      } catch {
        return undefined; // too far to walk (409), or nothing to stand in: a look
      }
    };
    const enterStructure = (meta: ZoneMeta, at: [number, number]): Promise<void> => exclusive(async () => {
      console.info(`[county] enter '${meta.locName}' (${meta.locId})`);
      // Standing near it? Entering IS a move (the server refuses with
      // 409 when it is a journey away — then this is a spyglass look
      // and the Travel chip does the honest riding, as ever).
      const enteredRoomId = await walkIn(meta.locId, at);
      if (scene.isDisposed) return;
      await ctx.goto('interior', { id: meta.locId, enteredRoomId }, { descendTo: at });
    });
    // "Go straight into" a landmark that hosts its point (a windmill in the
    // plains): its own entry would stand the lord on the open ground before
    // its door, so the walk aims at its FRONT ROOM instead — the host's blob
    // names it (`wild_host.entrance`; a room target resolves to itself). The
    // reach law is walkIn's, unchanged: far off, this is a spyglass look.
    // A landmark that hosts nothing (no wild_host) enters as it always did.
    const enterInside = (meta: ZoneMeta, at: [number, number]): Promise<void> => exclusive(async () => {
      console.info(`[county] go straight into '${meta.locName}' (${meta.locId})`);
      let entrance: string | null = null;
      try {
        const b = await ctx.api.building(meta.locId);
        if (scene.isDisposed) return;
        const wh = (b.building.blob as { wild_host?: { entrance?: unknown } } | null)?.wild_host;
        entrance = typeof wh?.entrance === 'string' && wh.entrance ? wh.entrance : null;
      } catch {
        /* the walk below asks again (and builds it on a 404) */
      }
      if (scene.isDisposed) return;
      const enteredRoomId = await walkIn(entrance ?? meta.locId, at);
      if (scene.isDisposed) return;
      await ctx.goto('interior', { id: meta.locId, enteredRoomId }, { descendTo: at });
    });
    // Enter a POI (a mine's works, an inn): ensure its structure, walk in when
    // the lord stands near it, else a spyglass look. Its card's "Go in" runs it.
    const enterPoi = (meta: ZoneMeta, at: [number, number]): Promise<void> => exclusive(async () => {
      console.info(`[county] enter POI '${meta.locName}' (${meta.locId})`);
      try {
        const res = await ctx.api.poi(meta.locId);
        if (scene.isDisposed) return;
        const first = res.structures[0];
        if (first) {
          const enteredRoomId = await walkIn(first.id, at); // a real enter when near
          if (scene.isDisposed) return;
          await ctx.goto('interior', { id: first.id, enteredRoomId }, { descendTo: at });
        } else {
          console.warn(`[county] POI '${meta.locName}' has nothing to enter`);
        }
      } catch (err) {
        console.error('[county] POI entry failed:', err);
      }
    });
    // A town, a village or a castle: its card's "Enter".
    // (estates-flip) `land`: where a walk in his own county stands him in the scene instead of the gate (an estate
    // mill's door, viewEstate below); never while the estate's gate is shut (its landing is then the edge)
    const descend = (meta: ZoneMeta, at: [number, number], land?: [number, number] | null): Promise<void> => {
        console.info(`[county] descend to '${meta.locName}' (${meta.locId})`);
        return exclusive(async () => {
          // (PLAN_CT2 T7b, D9) a castle its town lays out has no scene of its own: the walk goes to the TOWN and he
          // stands before the castle gate (outside the town gate while war has it shut). Every other fort: null.
          const entry = meta.locType === 'Fortification' ? await townCastleEntry(ctx.api, meta.locId) : null;
          if (scene.isDisposed) return;
          const goId = entry?.town_id ?? meta.locId;
          // Descending within your OWN county is an errand, not an
          // expedition: your character travels there (honest minutes) so the
          // streets are walkable on arrival. Anywhere farther stays a
          // spyglass view with the "Travel here" chip — looking ≠ visiting.
          let present = false;
          try {
            const hud = await ctx.api.playerHud();
            if (scene.isDisposed) return; // left the county while asked: no walk, no descent
            present = hud.location.chain.some((l) => l.id === goId);
            const sameCounty = hud.location.chain.some((l) => l.id === county.county.id);
            if (entry && !present && hud.location.chain.some((l) => l.id === meta.locId)) {
              // in the castle already: inside its keep he stays put (a look at his town); on its bare ground (a
              // journey's end on the fort) he steps into the town, at its gate
              const indoors = hud.location.chain.some((l) => l.type === 'Structure' || l.type === 'Room');
              const stood = indoors || (await standInTown(ctx.api, goId, entry.inside ?? entry.at!,(t) => ctx.ui.pushEvent(t)));
              if (stood === null) return; // the sally port: said, declined or seen - no descent
              present = stood;
            } else if (!present && sameCounty && !hud.journey) {
              // Only a short walk travels: anything farther is refused (409,
              // caught below) and nothing moves, so this stays a spyglass look.
              // It used to leave a road row behind the look that nothing ever
              // advanced (journey-ghost).
              const r = await withSally((c) => ctx.api.playerTravel(goId, 'foot', c), {
                toName: meta.locName, say: (t) => ctx.ui.pushEvent(`(${t})`), land: () => landWhereHeld(ctx.api) });
              if (!r) return; // the sally port: said, declined or seen - no descent (a capture has landed him)
              if (!r.journey) {
                present = true;
                const to = land && entry?.gate !== 'edge' ? land : entry?.at;
                if (entry && to) await ctx.api.setPose(to[0], to[1], undefined, 0, goId).catch(() => undefined);
                ctx.ui.setClock(r.date, r.time);
                // (on-foot P3.8; w2+3 review carbon-C27) the one post-walk hand-off, as travelTo's: its
                // events said (they were dropped here), the clock and the HUD told; the descent below
                // is this walk's own navigation (navigate: false)
                afterFootTravel(r, { say: (t) => ctx.ui.pushEvent(t), ui: ctx.ui, navigate: false });
              }
            }
          } catch {
            /* backend hiccup — descend as a plain remote view */
          }
          if (scene.isDisposed) return; // (a walk that happened stands; the descent is not made)
          await ctx.goto('settlement', { id: goId, focusPlayer: present }, { descendTo: at });
        });
    };
    // (estates-flip) An estate mill's point: descend to its estate. The mill's payload names its way out onto the estate
    // (world_building's parent.door, estate.mill_door) - that door is the landing; none (a siege, lands still being
    // planned) and the estate's own landing stands.
    const viewEstate = async (p: PlaceInfo, fortId: string): Promise<void> => {
      if (navigating) return;
      const mill = (p.held ?? []).find((h) => h.estateFort === fortId) ?? null;
      let door: [number, number] | null = null;
      if (mill) {
        try {
          door = townDoorOf(await ctx.api.building(mill.id));
        } catch {
          /* no door: the estate's gate */
        }
      }
      if (scene.isDisposed) return;
      const fort = places.byId(fortId);
      await descend({ locId: fortId, locType: 'Fortification', locName: fort?.name ?? p.name, kind: 'settlement' },
        fort ? [fort.x, fort.z] : [p.x, p.z], door);
    };
    // A click (or a label's stack line): the place's card. A landmark inside
    // an open-country point opens the POINT's card (its "Go straight into" is
    // there). The press that closed this same place's card makes this the
    // second click: it enters, as the card's lead would.
    const activate = (p: PlaceInfo, pointer?: { x: number; y: number }) => {
      const q = p.pointOf ?? p;
      const again = card.secondClick(q.id, pointer);
      if (again) {
        cardAsk++; // (an answer still in flight for the first click opens nothing)
        again();
        return;
      }
      openCard(q, pointer);
    };

    // --- the names, laid out never to overprint --------------------------------
    const labels = new PlaceLabels(scene, gui);
    const neighbourSpecs: PlaceLabelSpec[] = land.neighbours.map((nb) => ({
      id: `neighbour:${nb.id}`,
      text: nb.name,
      x: nb.x,
      y: heightAt(nb.x, nb.z) + 1.5,
      z: nb.z,
      rank: 2,
      style: 'duchy',
    }));
    const relabel = () => labels.sync([...places.labels((p) => activate(p)), ...neighbourSpecs]);
    relabel();
    scene.onDisposeObservable.add(() => labels.dispose());

    // --- hover: a ring on the ground and the place's name and kind -------------
    // (rebuilt per place: its band stays a fine line whatever its size)
    const ringMat = flatMat(scene, 'mat:hoverRing', PALETTE.goldBright);
    ringMat.emissiveColor = PALETTE.goldBright.scale(0.7);
    let hoverRing: Mesh | null = null;
    const ringFor = (d: number): Mesh => {
      hoverRing?.dispose();
      const r = MeshBuilder.CreateTorus('hoverRing', { diameter: d, thickness: Math.min(0.22, 0.05 + d * 0.012), tessellation: 48 }, scene);
      r.material = ringMat;
      r.isPickable = false;
      hoverRing = r;
      return r;
    };
    const hoverAnchor = new TransformNode('hoverAnchor', scene);
    const hoverText = makeWorldLabel(gui, 'hoverText', '', {
      fontSize: 15, color: '#F6F0DE',
      outlineColor: 'rgba(20, 15, 8, 0.9)', linkOffsetY: 14,
    });
    hoverText.isHitTestVisible = false;
    hoverText.linkWithMesh(hoverAnchor);
    const hoverKind = makeWorldLabel(gui, 'hoverKind', '', {
      fontSize: 11, color: '#E8C95C',
      outlineColor: 'rgba(20, 15, 8, 0.9)', linkOffsetY: 33,
    });
    hoverKind.isHitTestVisible = false;
    hoverKind.linkWithMesh(hoverAnchor);
    const canvas = scene.getEngine().getRenderingCanvas();
    let hovered: PlaceInfo | null = null;
    const showHover = (p: PlaceInfo | null) => {
      if (p === hovered) return;
      hovered = p;
      if (!p) {
        hoverRing?.dispose();
        hoverRing = null;
        hoverText.text = '';
        hoverKind.text = '';
        if (canvas) canvas.style.cursor = '';
        return;
      }
      const d = Math.max(p.radius * 2.25, 3);
      ringFor(d).position.set(p.x, heightAt(p.x, p.z) + 0.3, p.z);
      // the name under the ring, at its edge nearest the camera (the world
      // map's hover): over the token is where the place's own label lives
      const cam = scene.activeCamera?.globalPosition;
      const dx = cam ? cam.x - p.x : 0;
      const dz = cam ? cam.z - p.z : -1;
      const dl = Math.hypot(dx, dz) || 1;
      const ax = p.x + (dx / dl) * (d / 2);
      const az = p.z + (dz / dl) * (d / 2);
      hoverAnchor.position.set(ax, heightAt(ax, az) + 0.3, az);
      // an inn goes by its sign once the building stands (its map name rides the kind line)
      hoverText.text = innDisplayName(p.name, p.venue).toUpperCase();
      const bits = [
        p.venue?.sign_name
          ? `${p.kind} · ${p.name}`
          : p.setting && p.setting !== p.kind ? `${p.kind} · ${p.setting}` : p.kind,
      ];
      if (p.toll) bits.push(`${fmtLSD(p.toll.per_head)} a head`);
      // an open-country point holds its set-pieces (user: "coastline - contains salt pans")
      // and the landmarks drawn in it (a windmill: hovering the mill names the plains)
      const inside = [...(p.held ?? []), ...p.stack];
      if (inside.length) {
        bits.push(p.wild
          ? `contains ${inside.map((s) => s.kind).join(', ')}`
          : `also here: ${inside.map((s) => s.name).join(', ')}`);
      }
      hoverKind.text = bits.join(' — ').toUpperCase();
      if (canvas) canvas.style.cursor = 'pointer';
    };
    let lastHover = 0;

    // Interaction: click a place for its card (its lead enters), Backspace to surface.
    scene.onPointerObservable.add((info) => {
      if (info.type === PointerEventTypes.POINTERMOVE) {
        if ((info.event as PointerEvent).buttons !== 0) return; // mid-drag: leave it
        // The fullscreen GUI sets the canvas cursor back to '' on EVERY pointer
        // move (its _doPicking), which ran just before this: a place that stays
        // hovered has to say 'pointer' again each time, before the throttle.
        if (hovered && canvas) canvas.style.cursor = 'pointer';
        const now = performance.now();
        if (now - lastHover < 50) return;
        lastHover = now;
        showHover(places.at(scene.pointerX, scene.pointerY));
        return;
      }
      const dbl = info.type === PointerEventTypes.POINTERDOUBLETAP;
      if (info.type !== PointerEventTypes.POINTERTAP && !dbl) return;
      // A LEFT click only (a tap: no drag): a right-click is its menu, below.
      if ((info.event as PointerEvent).button !== 0) return;
      const p = places.at(scene.pointerX, scene.pointerY);
      if (!p) return;
      const ev = info.event as PointerEvent;
      const q = p.pointOf ?? p;
      // A DOUBLE-click (Babylon sends it in place of the second tap) is the
      // old single click: straight in, wherever the place has a way in — the
      // first tap's card is still asking the server, or was just closed by
      // this press. (A place with no way in keeps its card.)
      if (dbl && (q.action !== 'card' || (q.wild && !NO_SCENE_POINTS.has(q.type)))) {
        card.secondClick(q.id); // (spent: the press that closed it is this one)
        cardAsk++; // the first tap's card, still in flight, opens nothing
        card.hide();
        (cardFor(q, null).actions.find((a) => a.primary))?.run();
        return;
      }
      activate(p, { x: ev.clientX, y: ev.clientY });
    });
    // Right-click a place: its card's actions as a compact menu at the cursor
    // (the one entry rule, bug inbox 10-21 eve), "Travel here" asked of the
    // server first as the card asks it. While a journey is being PLANNED it
    // aims the road instead; the pick then surfaces to the overworld, where
    // the route draws itself. (Right-drag still turns the camera: onRightClick
    // fires only for a click that did not move.)
    let menuAsk = 0;
    onRightClick(scene, (ev) => {
      const p = places.at(scene.pointerX, scene.pointerY);
      if (!p) return;
      const meta = { locId: p.id, locName: p.name };
      const s = planSession.state;
      if (!s.active) {
        const ask = ++menuAsk;
        void walkChip(p).then((travel) => {
          if (ask !== menuAsk || scene.isDisposed) return;
          const d = cardFor(p, travel);
          // (compact: the labels alone, the card's hover text as the tooltip)
          const items = d.actions.map((a) => ({ label: a.label, title: a.title, action: a.run }));
          // What stands inside it (an old world's landmarks at the castle, a
          // point's set-pieces): each gives its own card.
          const also = p.stack.map((st) => ({
            label: st.name,
            // a kind that only repeats the name ("Lighthouse" / "Lighthouse") says
            // nothing (look-bench 10-22)
            hint: st.kind && st.kind.toLowerCase() !== st.name.toLowerCase() ? st.kind : undefined,
            group: 'here',
            action: () => openCard(st, { x: ev.clientX, y: ev.clientY }),
          }));
          ctx.ui.contextMenu.show(ev.clientX, ev.clientY, d.name, [...items, ...also]);
        });
        return;
      }
      const aimThenSurface = (set: () => void) => {
        set();
        void ctx.goto('overworld', {}, { ascend: true });
      };
      const items = s.pickingVia
        ? [{
            label: `By way of — ${meta.locName}`,
            action: () =>
              aimThenSurface(() => planSession.setVia({ id: meta.locId, name: meta.locName })),
          }]
        : [{
            label: `Set destination — ${meta.locName}`,
            action: () =>
              aimThenSurface(() => planSession.setDestination({ id: meta.locId, name: meta.locName })),
          }];
      ctx.ui.contextMenu.show(ev.clientX, ev.clientY, meta.locName, items);
    });

    scene.onKeyboardObservable.add((k) => {
      if (k.type !== KeyboardEventTypes.KEYDOWN) return;
      const key = k.event.key;
      // Backspace ascends (Escape belongs to the pause menu now) — after it has
      // peeled the layers on top, one a press, as the other tiers do: an open
      // place card (it used to stay up over the map as it ascended), a talk set
      // aside (it restores before anything closes), then a talk that is open
      // (closed through the ONE path, server included).
      if (key === 'Backspace' && card.isOpen) {
        card.hide();
        return;
      }
      if ((key === 'Escape' || key === 'Backspace') && ctx.ui.dialogue.isMinimized && !isParleyHiddenForMapOverlay()) {
        ctx.ui.dialogue.restore();
        return;
      }
      if (key === 'Backspace') {
        if (ctx.ui.dialogue.isOpen && !isParleyHiddenForMapOverlay()) {
          if (!closeActiveParley()) {
            ctx.ui.dialogue.close();
            window.dispatchEvent(new Event('sovereign:parley-ended'));
          }
          ctx.ui.bubbles.clear();
          return;
        }
        void ctx.goto('overworld', {}, { ascend: true });
      }
    });

    const cx = (minX + maxX) / 2;
    const cz = (minZ + maxZ) / 2;
    const rig = new CameraRig(scene, {
      target: new Vector3(cx, heightAt(cx, cz), cz),
      radius: diag * 0.62,
      minRadius: 14,
      maxRadius: diag * 1.35,
      betaClose: 1.02,
      betaFar: 0.42,
      panBounds: { minX, maxX, minZ, maxZ },
      heightAt,
    });
    Object.assign((scene.metadata ??= {}), {
      rig,
      // the look bench's hover poses aim at these (scene.metadata.mapMarkers)
      mapMarkers: places.benchList(),
      countyPlaces: places,
      countyLabels: labels,
    });
    // Fog colour, mode and distances belong to the atmosphere now.
    atmosphereOf(scene)?.setScale(diag);

    // --- the journey being ridden, as the world map draws it -------------------
    // (F: the road ridden and ahead, its nights, its end and the party's
    // bead, at county size and on the county's own ground. Read-only; NPC
    // travellers are not drawn here — the rider fog belongs to the world map.)
    const live = new LiveRouteLayer(scene, heightAt, gui, ctx.api, ROUTE_SCALE);
    scene.onDisposeObservable.add(() => live.dispose());

    // Zero-omniscience county war sightings (W2a): last-reported host/siege/supply_cart badges.
    const worldLocs = new Map(world.locations.map((l) => [l.id, l] as const));
    void ctx.api.warMap().then((wm) => {
      if (scene.isDisposed || !wm) return;
      warCounty = wm.counties?.[county.county.id] ?? null;
      const relevant = (wm.sightings ?? []).filter((s) => s.county_id === county.county.id || !!places.byId(s.loc_id));
      const seenAt = new Map<string, number>();
      const matFor = (hex: string, name: string) => {
        const m = flatMat(scene, name, Color3.FromHexString(hex));
        m.emissiveColor = Color3.FromHexString(hex).scale(0.65);
        return m;
      };
      const mats = { host: matFor('#D9483B', 'mat:cw:host'), siege: matFor('#F08A32', 'mat:cw:siege'), supply_cart: matFor('#D9B64E', 'mat:cw:supply') };
      for (const s of relevant) {
        const arr = warByLoc.get(s.loc_id) ?? [];
        arr.push(s);
        warByLoc.set(s.loc_id, arr);
        const pl = places.byId(s.loc_id);
        const wl = worldLocs.get(s.loc_id);
        const bx = pl ? pl.x : wl ? wl.x : cx;
        const bz = pl ? pl.z : wl ? wl.y : cz;
        const slot = seenAt.get(s.loc_id) ?? 0;
        seenAt.set(s.loc_id, slot + 1);
        const x = bx + (slot ? Math.cos(slot * 2.1) * 3.2 : 0);
        const z = bz + (slot ? Math.sin(slot * 2.1) * 3.2 : 0);
        const y = heightAt(x, z) + (pl ? Math.max(pl.height, 2.2) : 2.2) + 2.4;
        const pin = s.kind === 'siege'
          ? MeshBuilder.CreateCylinder(`cwPin:${s.loc_id}:${slot}`, { diameterTop: 0, diameterBottom: 2.2, height: 3.4, tessellation: 6 }, scene)
          : s.kind === 'supply_cart'
            ? MeshBuilder.CreateBox(`cwPin:${s.loc_id}:${slot}`, { size: 1.8 }, scene)
            : MeshBuilder.CreatePolyhedron(`cwPin:${s.loc_id}:${slot}`, { type: 1, size: 1.4 }, scene);
        pin.material = mats[s.kind] ?? mats.host;
        pin.position.set(x, y, z);
        pin.isPickable = false;
        warMeshes.push(pin);
        const col = s.kind === 'siege' ? '#FFD199' : s.kind === 'supply_cart' ? '#F3DF99' : '#FFB8B0';
        const lbl = makeWorldLabel(gui, `label:cwPin:${s.loc_id}:${slot}`, `${WAR_SIGHTING_LABEL[s.kind] ?? s.kind}: ${s.label} (${warAgeLabel(s.age_days)})`, {
          fontSize: 11, color: col, alpha: 0.94, linkOffsetY: -18,
        });
        lbl.isHitTestVisible = false;
        lbl.linkWithMesh(pin);
        warLabels.push(lbl);
      }
    }).catch(() => undefined);

    // --- sun shadows -------------------------------------------------------
    //
    // An explicit, bounded caster list — never `scene.meshes`: the places'
    // own (the merged token batches, the sails and wheels, a castle's
    // miniature when it arrives) and the land's (its woods, close in, and
    // bridges); the land is the one receiver.
    //
    // Two cascades, not three: a county is surveyed from 200+ units up, where
    // the near cascade of a three-way split covers ground nobody is looking at.
    const gen = land.installShadows(places.casters(), { extent: diag, centre: { x: cx, z: cz } });
    let casting = new Set<AbstractMesh>(places.casters());
    places.onChanged = () => {
      // a miniature castle arrived (its own casters; the stand-in is gone)
      // (places.casters() never lists a disposed mesh; the generator's own
      // add/remove, as the ride's, keeps its list one-of-each)
      const now = new Set(places.casters());
      if (gen) {
        for (const m of casting) if (!now.has(m)) gen.removeShadowCaster(m, false);
        for (const m of now) if (!casting.has(m)) gen.addShadowCaster(m, false);
      }
      casting = now;
      relabel();
      Object.assign((scene.metadata ??= {}), { mapMarkers: places.benchList() });
      if (hovered) {
        const p = hovered;
        hovered = null;
        showHover(p);
      }
    };

    // The look bench (and a curious player at the console) can open a place's
    // card by id: `window.__sovereignCountyCard('<id>')`.
    // (null closes it.)
    const w = window as unknown as { __sovereignCountyCard?: (id: string | null) => boolean };
    w.__sovereignCountyCard = (id: string | null) => {
      if (id === null) {
        card.hide();
        return true;
      }
      const p = places.byId(id) ?? places.list.find((q) => q.name === id);
      if (!p || scene.isDisposed) return false;
      openCard(p);
      return true;
    };
    scene.onDisposeObservable.add(() => {
      if (w.__sovereignCountyCard) delete w.__sovereignCountyCard;
    });

    console.info(
      `[county] places: ${places.stats.places} (${places.stats.stacked} stacked), ` +
        `${places.stats.draws()} draws, ${places.stats.verts()} verts, ${places.stats.miniatures} miniature(s)`,
    );

    ctx.ui.setBanner(
      `County of ${county.county.name}`,
      `Tier II · County — ${county.members.length} holdings`,
    );
    ctx.ui.setBreadcrumb([
      { label: 'The Known World', action: () => void ctx.goto('overworld', {}, { ascend: true }) },
      { label: county.county.name },
    ]);
  }
}

/** Open, level land near the county's middle for the kit gallery: the
 *  flattest 60 x 34 patch, all of it above the sea, by the world heightfield. */
function kitSite(hf: Heightfield, county: CountyPayload): { x: number; z: number } {
  let best = { x: county.county.x, z: county.county.y, score: Infinity };
  for (let dx = -40; dx <= 40; dx += 8) {
    for (let dz = -40; dz <= 40; dz += 8) {
      const x = county.county.x + dx;
      const z = county.county.y + dz;
      let lo = Infinity;
      let hi = -Infinity;
      for (let i = -30; i <= 30; i += 6) {
        for (let j = -17; j <= 17; j += 6) {
          const h = hf.sample(x + i, z + j);
          lo = Math.min(lo, h);
          hi = Math.max(hi, h);
        }
      }
      const score = lo <= 0.02 ? Infinity : hi - lo + Math.hypot(dx, dz) * 0.002;
      if (score < best.score) best = { x, z, score };
    }
  }
  return { x: best.x, z: best.z };
}
