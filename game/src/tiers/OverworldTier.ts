import {
  Color3,
  Color4,
  KeyboardEventTypes,
  Matrix,
  Mesh,
  MeshBuilder,
  PointerEventTypes,
  Scene,
  StandardMaterial,
  Vector3,
} from '@babylonjs/core';
import { AdvancedDynamicTexture, TextBlock } from '@babylonjs/gui';
import { PALETTE, applyHouseGrade, flatMat } from '../render/palette';
import { installAtmosphere } from '../render/atmosphere';
import { CameraRig } from '../core/CameraRig';
import { onRightClick } from '../core/interact';
import { planSession } from '../core/planSession';
import { PICK_OWN_RGB, mapPickSession, pickColorForTarget, resolvePickCounties, type ResolvedPickMap } from '../core/mapPickSession';
import { placeAtPointer, zoomOf } from '../ui/uiZoom';
import { esc, ico } from '../ui/folioWindow';
import { worldStore } from '../world/WorldStore';
import { PlanRouteLayer } from '../world/planRoute';
import { LiveRouteLayer } from '../world/liveRoute';
import { TravellerRouteLayer } from '../world/travellerRoute';
import { settings } from '../core/settings';
import { buildRoadRibbon } from '../world/roads';
import { pointInPolygon, ringCentroid } from '../world/geometry';
import type { Heightfield } from '../world/Heightfield';
import { attachLabel, LABEL_STYLES, makeWorldLabel, scaledLift } from '../world/labels';
import type { LabelStyle } from '../world/labels';
import { MapMarkers } from '../world/mapMarkers';
import { MapKey } from '../ui/MapKey';
import { PlaceCard } from '../ui/PlaceCard';
import type { PlaceCardAction, PlaceCardData } from '../ui/PlaceCard';
import { placeKindName, placeLineOf } from '../world/county/places';
import { FOOD_BAND_COLOR, FOOD_BAND_LABEL, MAP_MODES, WAR_SIGHTING_LABEL, WAR_STATUS_COLOR, WAR_STATUS_LABEL, faithColor, realmSeatMarks, warAgeLabel, warReportStamp } from '../world/PoliticalOverlay';
import type { MapMode } from '../world/PoliticalOverlay';
import type { LandRenderer } from '../world/landRenderer';
import { buildAtlasLand } from '../world/atlas';
import { prewarmAtlasTiles } from '../render/texPrewarm';
import type { EconMapCounty, OverworldPayload, Traveller, WarMapCounty, WarMapSighting, WorldLocation } from '../net/BackendAPI';
import type { IntroRealmFocus, Tier, TierContext, TierParams } from '../core/SceneManager';
import { townCastleEntry } from './interiorWayOut';
import { emitTutorialAction } from '../core/tutorial';

/** Where the camera rests when it opens on the player's own land. */
const HOME_RADIUS = 340;

/** Within this many world units of the seat, the party's label rides higher,
 *  clear of the seat's own "Your seat · X" label. */
const SEAT_LABEL_CLEAR = 20;
/** ...and within this many of a night's disc on the live road, clear of
 *  "Tonight — …" (which sits under its disc). */
const STOP_LABEL_CLEAR = 8;

/** An NPC rider is named while the pointer is within this many CSS pixels of
 *  his bead (or over its drawn disc, when that is larger). */
const TRAVELLER_HOVER_SLOP_PX = 14;

/** The player's home county, resolved from /api/player/realms. */
interface HomeInfo {
  /** The county polygon that holds the seat (null if it can't be matched). */
  county: WorldLocation | null;
  /** The county's outer ring, for the highlight (null if unmatched). */
  ring: [number, number][] | null;
  /** The seat — the county's keep (else its anchor), world coords with y on the ground. */
  seat: Vector3;
  /** The seat's name, for the label. */
  name: string;
  /** TitleNode ids held by the player (for council map-pick highlighting). */
  ownTitles: Set<string>;
}

/**
 * Tier 1 — Overworld. The real world map: heightfield terrain + colormap,
 * animated sea, kingdom/duchy borders and labels, and every castle, town,
 * village, inn and mine as a small instanced model (world/mapMarkers.ts) that
 * names itself on hover. Click a town or village to descend to it; click a
 * castle, inn, mine or open land to descend into its county.
 */
export class OverworldTier implements Tier {
  readonly name = 'overworld' as const;

  async create(ctx: TierContext, params: TierParams): Promise<Scene> {
    const scene = new Scene(ctx.engine);
    scene.clearColor = Color4.FromHexString('#143C6EFF'); // the map-edge void blue
    applyHouseGrade(scene);

    // THE OVERWORLD WAS NEVER MIGRATED. It hand-rolled a HemisphericLight
    // actually NAMED 'sun' — the exact naming collision the epic renamed away
    // everywhere else — so the map had no clock-driven light, no key, and
    // `atmosphereOf()` returned null on it for the whole epic. Found by a
    // spec that asked the boot tier what its light was doing and got nothing.
    //
    // It gains the real thing now. A DirectionalLight here is pure profit: at
    // a 920-unit camera radius it buys a free CK3-style hillshade off terrain
    // normals the heightfield has been computing all along. It must never be
    // told to CAST, and it is not — installSunShadows is simply never called
    // on this tier, because one shadow texel would cover several world units.
    installAtmosphere(scene, { tier: 'overworld', scale: 2000 });

    try {
      const [world, sharedHf] = await Promise.all([
        worldStore.overworld(ctx.api),
        worldStore.heightfield(ctx.api),
        prewarmAtlasTiles().catch((err) => console.warn('[overworld] atlas tiles not prewarmed:', err)),
      ]);
      // THE LAND FIRST (Atlas epic). Everything below samples the ground —
      // the home seat, the focus point, the camera's heightAt, every drape —
      // and must sample the LAND's heightfield, not worldStore's: the atlas
      // reshapes a COPY near the coast (the shared one is cached for the
      // county and road tiers and is never mutated).
      const land = await this.buildLand(ctx, scene, world, sharedHf);
      const hf = land.hf;
      Object.assign((scene.metadata ??= {}), { landStyle: land.style });
      // Your home county is marked always; the camera lands on it too when we
      // enter from the menu (new game = home, continue = wherever you are).
      const home = await this.resolveHome(ctx, world, hf);
      this.buildWorld(ctx, scene, world, land, home);
      ctx.ui.setBanner('The Known World', 'Tier I · Overworld');

      const mapMiddle = new Vector3(hf.width / 2, 0, hf.height / 2);
      const focus = params.focusPlayer ? await this.playerFocusPoint(ctx, hf, home) : null;
      const rig = new CameraRig(scene, {
        target: focus ?? mapMiddle,
        radius: focus ? HOME_RADIUS : 920,
        minRadius: 55,
        maxRadius: 1250,
        betaClose: 1.0,
        betaFar: 0.3,
        panBounds: { minX: -60, maxX: hf.width + 60, minZ: -60, maxZ: hf.height + 60 },
        heightAt: (x, z) => Math.max(0, hf.sample(x, z)),
        // Big scene: a generous near plane buys back the depth precision
        // that was z-tearing the coastlines.
        minZ: 6,
        // Home key snaps to your realm's seat (falls back to reset-view).
        homeTarget: home ? home.seat.clone() : undefined,
        homeRadius: home ? HOME_RADIUS : undefined,
      });
      // MERGE, never assign. A wholesale `scene.metadata = {…}` drops the
      // atmosphere handle, after which atmosphereOf() returns null for the
      // rest of the scene's life WITH NO ERROR — the world lights and the
      // people stay flat. These two were the last of thirteen such sites, and
      // they survived only because the overworld had no atmosphere to lose
      // until now; the moment it got one, they silently ate it.
      Object.assign((scene.metadata ??= {}), { rig, homeSeat: home?.seat ?? null });

      // The intro's Realm slide arrived by goto (it follows the interior
      // spotlights): LAST, so its mode and framing win over the defaults
      // applied above (buildWorld's applyMode, the focusPlayer camera).
      if (params.introRealmFocus) {
        (scene.metadata as { introRealm?: { apply(f: IntroRealmFocus): void } }).introRealm?.apply(
          params.introRealmFocus,
        );
      }

      // Fog mode, colour and distances belong to the atmosphere now — it is
      // the only thing that can keep them agreeing with the sky and with the
      // people standing in them.
    } catch (err) {
      console.error('[overworld] world data unavailable:', err);
      ctx.ui.setBanner('The Known World', 'Backend offline — start backend/main.py');
      Object.assign((scene.metadata ??= {}), {
        rig: new CameraRig(scene, {
          target: Vector3.Zero(),
          radius: 100,
          minRadius: 20,
          maxRadius: 300,
        }),
      });
    }

    return scene;
  }

  /**
   * The land under the shared layer: terrain, sea, political paint, rivers
   * and roads — the painted atlas (world/atlas/). The classic colormap map
   * it was A/B'd against was retired on 2026-09-26 (user: "atlas is so much
   * better"). Built before anything samples the ground; see create().
   */
  private buildLand(
    ctx: TierContext,
    scene: Scene,
    world: OverworldPayload,
    hf: Heightfield,
  ): Promise<LandRenderer> {
    return buildAtlasLand(scene, world, hf, ctx.api);
  }

  /**
   * The shared interaction layer, over whichever land was built: labels and
   * map modes, markers, travellers, picking, the planning and live route
   * layers, the home marker. Everything here drapes on `land.hf`.
   */
  private buildWorld(
    ctx: TierContext,
    scene: Scene,
    world: OverworldPayload,
    land: LandRenderer,
    home: HomeInfo | null,
  ): void {
    const { hf, terrain } = land;
    const kingdoms = world.locations.filter((l) => l.type === 'Kingdom' && l.polygon);
    const duchies = world.locations.filter((l) => l.type === 'Duchy' && l.polygon);
    const counties = world.locations.filter((l) => l.type === 'County' && l.polygon);
    const locById = new Map(world.locations.map((l) => [l.id, l] as const));

    // Labels per political level; visibility follows the map mode.
    const gui = AdvancedDynamicTexture.CreateFullscreenUI('labels', true, scene);
    const labelGroup = (locs: WorldLocation[], style: LabelStyle, lift: number) =>
      locs
        .filter((l) => l.polygon && l.polygon.length > 0)
        .map((l) => {
          const [cx, cy] = ringCentroid(l.polygon![0]);
          return attachLabel(
            gui,
            scene,
            l.id,
            l.name,
            new Vector3(cx, hf.sample(cx, cy) + lift, cy),
            style,
          );
        });
    const kingdomLabels = labelGroup(kingdoms, LABEL_STYLES.kingdom, 6);
    const duchyLabels = labelGroup(duchies, LABEL_STYLES.duchy, 3);
    // The same filter labelGroup applies, so countyLabelIds[i] names countyLabels[i].
    const labelledCounties = counties.filter((l) => l.polygon && l.polygon.length > 0);
    const countyLabelIds = labelledCounties.map((l) => l.id);
    const countyLabels = labelGroup(labelledCounties, { fontSize: 12, color: '#F6F0DE', alpha: 0.8 }, 2);
    // The intro's Realm slide (wg-tweaks T1): while it is up, only these
    // counties are named. Null = every county, as the mode says.
    let introLabelIds: Set<string> | null = null;

    // The Economy mode (commodities wave 2): each county the lord KNOWS is
    // tinted by its food band (realm_knowledge gates the server's answer); a
    // county he has no word of shows bare land. Fetched each time the mode is
    // chosen (bands move weekly), and kept for the county card.
    let econMap: Record<string, EconMapCounty> = {};
    let econSeq = 0;
    const refreshEconomy = async (): Promise<void> => {
      const seq = ++econSeq;
      try {
        const v = await ctx.api.econMap();
        if (seq !== econSeq || scene.isDisposed) return;
        econMap = v.counties ?? {};
        // Row 3 of the palette is shared with the Faith mode: paint it only
        // while the Economy mode is the one shown (the entry fetch below
        // keeps the barns for the county card in every mode).
        if (mapPickSession.active || ctx.ui.mapModes.mode !== 'economy') return;
        const colors = new Map<string, [number, number, number]>();
        for (const [id, c] of Object.entries(econMap)) {
          const rgb = FOOD_BAND_COLOR[c.band];
          if (rgb) colors.set(id, rgb);
        }
        land.setEconomy?.(colors);
      } catch (e) {
        console.warn('[overworld] economy map unavailable', e);
      }
    };

    // The Faith mode (marriage under strain P6, user 11-02): each county the
    // lord KNOWS by the official faith of its count (the Rulers window's own
    // gate, server side); an unknown county shows bare land. It paints the
    // palette row the Economy mode uses (one of the two is ever shown).
    let faithMap: Record<string, string> = {};
    let faithFolk: Record<string, string> = {};
    let faithNames: Record<string, string> = {};
    let faithSeq = 0;
    const refreshFaith = async (): Promise<void> => {
      const seq = ++faithSeq;
      try {
        const v = await ctx.api.faithMap();
        if (seq !== faithSeq || scene.isDisposed) return;
        faithMap = v.counties ?? {};
        faithFolk = v.folk ?? {};
        faithNames = Object.fromEntries((v.faiths ?? []).map((f) => [f.id, `${f.symbol} ${f.name}`]));
        ctx.ui.mapModes.setFaithKey(v.faiths ?? []);
        if (mapPickSession.active || ctx.ui.mapModes.mode !== 'faith') return;
        const colors = new Map<string, [number, number, number]>();
        // the folk's own faith where the lord knows it well (O4), else the lord's official one
        for (const [id, rid] of Object.entries(faithMap)) colors.set(id, faithColor(faithFolk[id] ?? rid));
        land.setEconomy?.(colors);
      } catch (e) {
        console.warn('[overworld] faith map unavailable', e);
      }
    };
    /** The county card's word on faith, in the Faith mode: the faith its
     *  count's title keeps, where the lord knows the realm. */
    const faithNote = (cid: string): string | undefined => {
      const rid = faithMap[cid];
      if (!rid) return undefined;
      const fk = faithFolk[cid];
      // the county's OFFICIAL faith (its count title's), which a tolerating lord may not share
      return fk
        ? `Its faith: ${faithNames[rid] ?? rid}. Most of its folk keep ${faithNames[fk] ?? fk}.`
        : `Its faith: ${faithNames[rid] ?? rid}.`;
    };
    /** The county card's word on the barns: the band for a known realm; the
     *  price of bread and the chief goods where the lord knows the figures. */
    const econNote = (cid: string): string | undefined => {
      const c = econMap[cid];
      if (!c) return undefined;
      const band = FOOD_BAND_LABEL[c.band] ?? c.band;
      if (c.tier < 2) return `The barns, by report: ${band}.`;
      const parts = [`Barns: ${band}`];
      if (typeof c.bread_d === 'number') parts.push(`bread ${c.bread_d}d a batch`);
      if (c.goods && c.goods.length) parts.push(`plenty of ${c.goods.join(', ')}`);
      return `${parts.join(' · ')}.`;
    };

    // Zero-omniscience War mode (W2a): paints ONLY counties reported in
    // /api/war/map onto palette row 3 (unreported counties stay bare land)
    // and pins age-stamped host/siege/supply_cart sightings.
    let warCounties: Record<string, WarMapCounty> = {};
    let warSightings: WarMapSighting[] = [];
    let warSeq = 0;
    let warPinMeshes: Mesh[] = [];
    let warPinLabels: TextBlock[] = [];
    const warMatFor = (hex: string, name: string) => {
      const m = flatMat(scene, name, Color3.FromHexString(hex));
      m.emissiveColor = Color3.FromHexString(hex).scale(0.65);
      return m;
    };
    const warMats = {
      host: warMatFor('#D9483B', 'mat:warPin:host'),
      siege: warMatFor('#F08A32', 'mat:warPin:siege'),
      supply_cart: warMatFor('#D9B64E', 'mat:warPin:supply'),
    };
    const clearWarPins = () => {
      for (const m of warPinMeshes) m.dispose();
      for (const t of warPinLabels) t.dispose();
      warPinMeshes = [];
      warPinLabels = [];
    };
    const renderWarPins = () => {
      clearWarPins();
      if (ctx.ui.mapModes.mode !== 'war' || scene.isDisposed) return;
      const seenAt = new Map<string, number>();
      for (const s of warSightings) {
        const loc = locById.get(s.loc_id) ?? locById.get(s.county_id);
        if (!loc) continue;
        const [bx, by] = loc.polygon && loc.polygon.length > 0 ? ringCentroid(loc.polygon[0]) : [loc.x, loc.y];
        const slot = seenAt.get(loc.id) ?? 0;
        seenAt.set(loc.id, slot + 1);
        const ang = slot * 2.1;
        const x = bx + (slot ? Math.cos(ang) * 5.5 : 0);
        const y = by + (slot ? Math.sin(ang) * 5.5 : 0);
        const pin = s.kind === 'siege'
          ? MeshBuilder.CreateCylinder(`warPin:${s.loc_id}:${slot}`, { diameterTop: 0, diameterBottom: 5.2, height: 7.5, tessellation: 6 }, scene)
          : s.kind === 'supply_cart'
            ? MeshBuilder.CreateBox(`warPin:${s.loc_id}:${slot}`, { size: 4 }, scene)
            : MeshBuilder.CreatePolyhedron(`warPin:${s.loc_id}:${slot}`, { type: 1, size: 3.1 }, scene);
        pin.material = warMats[s.kind] ?? warMats.host;
        pin.position.set(x, Math.max(0, hf.sample(x, y)) + 4.2, y);
        pin.isPickable = false;
        warPinMeshes.push(pin);
        const col = s.kind === 'siege' ? '#FFD199' : s.kind === 'supply_cart' ? '#F3DF99' : '#FFB8B0';
        const lbl = makeWorldLabel(gui, `label:warPin:${s.loc_id}:${slot}`, `${s.label || WAR_SIGHTING_LABEL[s.kind] || s.kind} (${warAgeLabel(s.age_days)})`, {
          fontSize: 11, color: col, alpha: 0.92, linkOffsetY: -22,
        });
        lbl.isHitTestVisible = false;
        lbl.linkWithMesh(pin);
        warPinLabels.push(lbl);
      }
    };
    const paintWarMode = () => {
      if (mapPickSession.active) return;
      const colors = new Map<string, [number, number, number]>();
      for (const [id, c] of Object.entries(warCounties)) {
        const rgb = WAR_STATUS_COLOR[c.status];
        if (rgb) colors.set(id, rgb);
      }
      land.setEconomy?.(colors);
      renderWarPins();
    };
    const refreshWar = async (): Promise<void> => {
      const seq = ++warSeq;
      try {
        const v = await ctx.api.warMap();
        if (seq !== warSeq || scene.isDisposed) return;
        warCounties = v.counties ?? {};
        warSightings = v.sightings ?? [];
        if (ctx.ui.mapModes.mode === 'war') paintWarMode();
      } catch (e) {
        console.warn('[overworld] war map unavailable', e);
      }
    };
    const warBadgeForCounty = (cid: string): Pick<PlaceCardData, 'warStatus' | 'warDetail'> => {
      const c = warCounties[cid];
      const sights = warSightings.filter((s) => s.county_id === cid);
      if (c) {
        const detail = c.label || sights.map((s) => `${WAR_SIGHTING_LABEL[s.kind] ?? s.kind}: ${s.label}`).join('; ') || undefined;
        return { warStatus: `${WAR_STATUS_LABEL[c.status] ?? c.status} · ${warReportStamp(c.source, c.age_days)}`, warDetail: detail };
      }
      if (sights.length) {
        const s = sights[0];
        return { warStatus: `${WAR_SIGHTING_LABEL[s.kind] ?? s.kind} · ${warReportStamp(s.source, s.age_days)}`, warDetail: s.summary || s.label || undefined };
      }
      return {};
    };
    const warBadgeForLoc = (locId: string, cid?: string): Pick<PlaceCardData, 'warStatus' | 'warDetail'> => {
      const s = warSightings.find((x) => x.loc_id === locId);
      if (s) {
        return { warStatus: `${WAR_SIGHTING_LABEL[s.kind] ?? s.kind} · ${warReportStamp(s.source, s.age_days)}`, warDetail: s.summary || s.label || undefined };
      }
      return cid ? warBadgeForCounty(cid) : {};
    };

    // The realm seats (bug inbox 10-23): crowns over the sovereigns' seats in
    // the kingdom mode, coronets over the dukes' (and a free count's) in the
    // duchy mode, none in the others. The markers are built below; the mode
    // is applied once before them, and they take their seats when they exist.
    let markersRef: MapMarkers | null = null;
    let mapKeyRef: MapKey | null = null;
    // The realm under the pointer, lit as the mode paints it (the land
    // hover, below); a mode change re-lights it at the new mode's rank.
    let hoverCounty: string | null = null;
    let pickMap: ResolvedPickMap = { countyToTarget: new Map(), countiesOfTarget: new Map(), seatOfTarget: new Map(), ownCounties: new Set() };
    let pickHoverPointer = { x: 0, y: 0 };
    const pickDock = Object.assign(document.createElement('div'), { className: 'cpk-dock fo-frame sb-closable' });
    const pickTip = Object.assign(document.createElement('div'), { className: 'cpk-tip' });
    ctx.ui.root.append(pickDock, pickTip);
    const hidePickTip = () => { pickTip.style.display = 'none'; };
    const positionPickTip = (x: number, y: number) => {
      if (pickTip.style.display === 'none') return;
      const z = zoomOf(pickTip);
      placeAtPointer(pickTip, x + 14 * z, y + 14 * z, { width: pickTip.offsetWidth || 210, height: pickTip.offsetHeight || 54, margin: 12 });
    };
    const updatePickTip = (tid: string | null) => {
      const t = mapPickSession.active && tid ? mapPickSession.state.eligible.get(tid) : undefined;
      if (!t) { hidePickTip(); return; }
      const meta = [t.odds ? `Odds: ${t.odds}` : '', t.subtitle ?? ''].filter(Boolean).join(' · ');
      pickTip.innerHTML = `<div class="cpk-tip-n">${esc(t.name)}</div>${meta ? `<div class="cpk-tip-m">${esc(meta)}</div>` : ''}<div class="cpk-tip-h">Click to select · Double-click to choose</div>`;
      pickTip.style.display = 'block'; positionPickTip(pickHoverPointer.x, pickHoverPointer.y);
    };
    const applyMode = (mode: MapMode) => {
      if (mapPickSession.active) return;
      land.setMode(mode);
      markersRef?.setSeats(realmSeatMarks(world, mode));
      land.setRealmHover?.(hoverCounty, mode);
      mapKeyRef?.setWarMode(mode === 'war');
      if (mode === 'economy') void refreshEconomy();
      if (mode === 'faith') void refreshFaith();
      if (mode === 'war') {
        paintWarMode();
        void refreshWar();
      } else {
        clearWarPins();
      }
      for (const t of kingdomLabels) t.isVisible = mode === 'terrain' || mode === 'kingdom';
      for (const t of duchyLabels) t.isVisible = mode === 'duchy';
      countyLabels.forEach((t, i) => {
        t.isVisible = (mode === 'county' || mode === 'economy' || mode === 'faith' || mode === 'war')
          && (introLabelIds === null || introLabelIds.has(countyLabelIds[i]));
      });
    };
    const modeOwner = ctx.ui.mapModes.claim();
    ctx.ui.mapModes.show();
    let modeInitDone = false;
    ctx.ui.mapModes.onChange((m) => {
      applyMode(m);
      if (modeInitDone) emitTutorialAction('map_mode_change', { mode: m });
    });
    // Look-dev hatch in the ?season= convention: `?mapmode=economy` opens the
    // map in that mode (the look bench shoots modes the player picks by hand).
    try {
      const q = new URLSearchParams(location.search).get('mapmode') as MapMode | null;
      if (q && (MAP_MODES as string[]).includes(q)) ctx.ui.mapModes.set(q);
    } catch {
      /* headless tooling */
    }
    applyMode(ctx.ui.mapModes.mode);
    modeInitDone = true;
    // The county card speaks of the barns and reported war state in every mode.
    if (ctx.ui.mapModes.mode !== 'economy') void refreshEconomy();
    if (ctx.ui.mapModes.mode !== 'war') void refreshWar();
    scene.onDisposeObservable.add(() => {
      warSeq++;
      clearWarPins();
      ctx.ui.mapModes.reset(modeOwner);
    });
    scene.onKeyboardObservable.add((k) => {
      if (k.type !== KeyboardEventTypes.KEYDOWN || mapPickSession.active) return;
      const t = k.event.target as HTMLElement | null;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
      const idx = ['1', '2', '3', '4', '5', '6', '7'].indexOf(k.event.key);
      if (idx >= 0) ctx.ui.mapModes.set(MAP_MODES[idx]);
    });
    ctx.ui.setBreadcrumb([{ label: 'The Known World' }]);

    // --- place markers: a low-poly model per kind (castle, city, town,
    //     village, inn, mine), one thin-instanced source each; hovering one
    //     names it, and the key beside the map-mode chips says what each is.
    const markers = new MapMarkers(scene, world, hf, gui, land.markerCrossings);
    markersRef = markers;
    markers.setSeats(realmSeatMarks(world, ctx.ui.mapModes.mode));

    // --- the land hover: the realm under the pointer lights up -----------
    // (bug inbox 10-23 leftover: "Duchy hover lights the whole duchy".) The
    // ground under the pointer is found by marching the camera ray down the
    // land's own heightfield — no ray-cast against the half-million-triangle
    // terrain on every move — and the county painted there names the realm.
    // The sea, the map's edge, a drag and a pointer gone off the canvas light
    // nothing. A marker under the pointer keeps its own ring and name; the
    // land beneath it is lit as well, which is the same realm.
    const groundUnderPointer = (): [number, number] | null => {
      const cam = scene.activeCamera;
      if (!cam) return null;
      const ray = scene.createPickingRay(scene.pointerX, scene.pointerY, Matrix.Identity(), cam);
      const o = ray.origin;
      const d = ray.direction;
      if (d.y >= -1e-4) return null;
      const above = (t: number) => o.y + d.y * t - Math.max(0, hf.sample(o.x + d.x * t, o.z + d.z * t));
      let t0 = 0;
      let h = above(0);
      if (h <= 0) return null;
      // Steps a little shorter than the height still to fall: never past a hill.
      for (let i = 0; i < 400 && t0 < 6000; i++) {
        const step = Math.max(0.4, h * 0.6);
        const t1 = t0 + step;
        const h1 = above(t1);
        if (h1 <= 0) {
          let a = t0;
          let b = t1;
          for (let k = 0; k < 8; k++) {
            const m = (a + b) / 2;
            if (above(m) > 0) a = m;
            else b = m;
          }
          return [o.x + d.x * b, o.z + d.z * b];
        }
        t0 = t1;
        h = h1;
      }
      return null;
    };
    const hoverCanvas = scene.getEngine().getRenderingCanvas();
    const setHoverCounty = (cid: string | null) => {
      if (mapPickSession.active) {
        hoverCounty = cid;
        const tid = cid ? (pickMap.countyToTarget.get(cid) ?? null) : null;
        land.setRealmHover?.(tid ? cid : null, 'county');
        if (hoverCanvas) hoverCanvas.style.cursor = tid ? 'pointer' : '';
        updatePickTip(tid);
        return;
      }
      if (cid === hoverCounty) return;
      hoverCounty = cid;
      land.setRealmHover?.(cid, ctx.ui.mapModes.mode);
    };
    let landHoverAt = 0;
    const landHover = scene.onPointerObservable.add((info) => {
      const t = info.type;
      if (t !== PointerEventTypes.POINTERMOVE && t !== PointerEventTypes.POINTERWHEEL && t !== PointerEventTypes.POINTERUP) return;
      const ev = info.event as PointerEvent;
      if (t === PointerEventTypes.POINTERMOVE && ev.buttons !== 0) { if (mapPickSession.active) hidePickTip(); return; }
      if (t === PointerEventTypes.POINTERMOVE && mapPickSession.active) {
        pickHoverPointer = { x: ev.clientX, y: ev.clientY };
        positionPickTip(ev.clientX, ev.clientY);
      }
      const now = performance.now();
      if (t === PointerEventTypes.POINTERMOVE && now - landHoverAt < 50) return;
      landHoverAt = now;
      const p = groundUnderPointer();
      // over the water (where a county's polygon runs past the shore) is no realm
      const onLand = p != null && hf.sample(p[0], p[1]) > 0;
      setHoverCounty(onLand ? (land.countyAt?.(p[0], p[1]) ?? null) : null);
    });
    const leaveCanvas = () => setHoverCounty(null);
    hoverCanvas?.addEventListener('pointerleave', leaveCanvas);
    scene.onDisposeObservable.add(() => {
      scene.onPointerObservable.remove(landHover);
      hoverCanvas?.removeEventListener('pointerleave', leaveCanvas);
    });
    // The atlas's sun shadows take the markers as casters (the castle icons'
    // shadows on the land).
    land.attachShadowCasters?.(markers.casters());
    const mapKey = new MapKey(ctx.ui.atlasKeyHost, markers.kinds());
    mapKeyRef = mapKey;
    mapKey.setWarMode(ctx.ui.mapModes.mode === 'war');
    scene.onDisposeObservable.add(() => mapKey.dispose());
    Object.assign((scene.metadata ??= {}), { mapMarkers: markers.benchList() });

    // --- travellers: exact road positions, refreshed every tick ----------
    const travellerMat = flatMat(scene, 'mat:traveller', PALETTE.goldBright);
    travellerMat.emissiveColor = PALETTE.goldBright.scale(0.65);
    const partyMat = flatMat(scene, 'mat:traveller:party', Color3.FromHexString('#F6F0DE'));
    partyMat.emissiveColor = Color3.FromHexString('#F6F0DE').scale(0.7);
    // War hosts read as iron and old blood, not lantern gold (war epic M4).
    const hostMat = flatMat(scene, 'mat:traveller:host', Color3.FromHexString('#8C2F2A'));
    hostMat.emissiveColor = Color3.FromHexString('#8C2F2A').scale(0.55);
    // The post's riders (rider fog, 2026-09-26): a messenger-blue bead in a
    // pale ring — the ring keeps it readable where a bare blue dot would sink
    // into the sea-blue and the shadowed hills at the map's far zoom.
    const courierMat = flatMat(scene, 'mat:traveller:courier', Color3.FromHexString('#3F6DB5'));
    courierMat.emissiveColor = Color3.FromHexString('#3F6DB5').scale(0.6);
    const courierRingMat = flatMat(scene, 'mat:traveller:courier:ring', Color3.FromHexString('#E4ECF5'));
    courierRingMat.emissiveColor = Color3.FromHexString('#E4ECF5').scale(0.6);
    // Commodities W2-3: a merchant's wain (and the lord's own carts, which
    // ride as merchant rows) is wain-brown; a cog is sail canvas, afloat.
    const wainMat = flatMat(scene, 'mat:traveller:wain', Color3.FromHexString('#A26B36'));
    wainMat.emissiveColor = Color3.FromHexString('#A26B36').scale(0.55);
    const cogMat = flatMat(scene, 'mat:traveller:cog', Color3.FromHexString('#EFE7D2'));
    cogMat.emissiveColor = Color3.FromHexString('#EFE7D2').scale(0.65);
    let travellerMeshes: Mesh[] = [];
    let travellerLabels: TextBlock[] = [];
    // NPC riders are named on HOVER only (the "Count Nigel" bug, 2026-09-26).
    // Every rider's name used to be always on, and a count riding out stands
    // his bead at the foot of his own keep — so "COUNT NIGEL OF DEEP SHAW"
    // sat printed over the island's castle and read as ITS name. Now a
    // rider's name shows while the pointer rests on his bead, one at a time,
    // by the same screen-space test MapMarkers.at uses. The party's own
    // "Your party" label is unchanged: always on (liftParty below).
    //
    // What the map is given is already fogged (db/rider_fog.py): only riders
    // in the lord's county or a neighbour, each under the name he may call
    // them — a stranger arrives as 'A count', never a name — and `route`
    // says whether a click may ask for the road. The client decides nothing.
    type NpcBead = { mesh: Mesh; label: TextBlock; radius: number; t: Traveller };
    let npcBeads: NpcBead[] = [];
    let namedBead: TextBlock | null = null;
    let pointerSeen = false;
    const beadAt = (pointerX: number, pointerY: number): NpcBead | null => {
      const cam = scene.activeCamera;
      if (!cam || npcBeads.length === 0) return null;
      const engine = scene.getEngine();
      const hw = engine.getHardwareScalingLevel();
      const px = pointerX / hw;
      const py = pointerY / hw;
      const h = engine.getRenderHeight();
      const vp = cam.viewport.toGlobal(engine.getRenderWidth(), h);
      const transform = scene.getTransformMatrix();
      const identity = Matrix.Identity();
      // Pixels per world unit at distance 1, for a perspective camera.
      const ppu1 = h / 2 / Math.tan(cam.fov / 2);
      const slop = TRAVELLER_HOVER_SLOP_PX / hw;
      let best: NpcBead | null = null;
      let bestScore = Infinity;
      for (const b of npcBeads) {
        const p = b.mesh.position;
        const s = Vector3.Project(p, identity, transform, vp);
        if (s.z <= 0 || s.z >= 1) continue;
        const drawn = (b.radius * ppu1) / Math.max(Vector3.Distance(cam.globalPosition, p), 1e-3);
        const reach = Math.max(slop, drawn);
        const d = Math.hypot(s.x - px, s.y - py);
        if (d > reach) continue;
        if (d / reach < bestScore) {
          bestScore = d / reach;
          best = b;
        }
      }
      return best;
    };
    const nameBeadUnderPointer = () => {
      const label = pointerSeen ? (beadAt(scene.pointerX, scene.pointerY)?.label ?? null) : null;
      if (label === namedBead) return;
      if (namedBead) namedBead.isVisible = false;
      namedBead = label;
      if (label) label.isVisible = true;
    };
    const beadHover = scene.onPointerObservable.add((info) => {
      if (info.type !== PointerEventTypes.POINTERMOVE || mapPickSession.active) return;
      pointerSeen = true;
      if ((info.event as PointerEvent).buttons !== 0) return; // mid-drag: leave it
      nameBeadUnderPointer();
    });
    scene.onDisposeObservable.add(() => scene.onPointerObservable.remove(beadHover));
    // The live road (built below) and the party's own label: at a night's
    // halt the party stands on tonight's disc, and "Your party" printed on
    // top of "Tonight — Camp" (look bench, 2026-09-23). Near the seat or any
    // disc of the live road the label rides higher, as it does at home.
    let liveRoute: LiveRouteLayer | null = null;
    let partyLabel: { label: TextBlock; x: number; y: number } | null = null;
    const liftParty = () => {
      if (!partyLabel) return;
      const { label, x, y } = partyLabel;
      const clear =
        (home != null && Math.hypot(x - home.seat.x, y - home.seat.z) < SEAT_LABEL_CLEAR) ||
        (liveRoute?.stopNear(x, y, STOP_LABEL_CLEAR) ?? false);
      label.linkOffsetY = scaledLift(clear ? -48 : -18);
    };
    const showTravellers = (travellers: Traveller[]) => {
      for (const m of travellerMeshes) m.dispose();
      for (const t of travellerLabels) t.dispose();
      travellerMeshes = [];
      travellerLabels = [];
      partyLabel = null;
      npcBeads = [];
      namedBead = null;
      for (const t of travellers) {
        const mine = t.is_player === true;
        const host = !mine && t.kind === 'npc_war_host';
        const courier = !mine && !host && t.courier === true;
        const cog = !mine && (t.kind === 'cog_run' || t.kind === 'cog_return');
        const wain = !mine && !cog && (t.kind === 'merchant_run' || t.kind === 'merchant_return');
        const diameter = mine ? 6 : host ? 5.5 : cog ? 5 : 4;
        const m = MeshBuilder.CreateSphere(
          `traveller:${t.character_id}`,
          { diameter, segments: 8 },
          scene,
        );
        m.material = mine ? partyMat : host ? hostMat : courier ? courierMat : cog ? cogMat : wain ? wainMat : travellerMat;
        // a cog rides on the water, not on the sea floor the heightfield holds - and so does
        // the lord's own party under sail (take-ship); on land the ground is above the water
        const ground = hf.sample(t.x, t.y);
        m.position.set(t.x, (cog || mine ? Math.max(0, ground) : ground) + 2.4, t.y);
        m.isPickable = false;
        travellerMeshes.push(m);
        if (courier) {
          const ring = MeshBuilder.CreateTorus(
            `traveller:${t.character_id}:ring`,
            { diameter: 7, thickness: 0.7, tessellation: 18 },
            scene,
          );
          ring.material = courierRingMat;
          ring.position.copyFrom(m.position);
          ring.isPickable = false;
          travellerMeshes.push(ring);
        }
        if (mine) {
          // A gold ring under your own banner — never lose your party.
          const ring = MeshBuilder.CreateTorus(
            `traveller:${t.character_id}:ring`,
            { diameter: 11, thickness: 0.9, tessellation: 24 },
            scene,
          );
          ring.material = travellerMat;
          ring.position.copyFrom(m.position);
          ring.isPickable = false;
          travellerMeshes.push(ring);
        }
        // At home the party stands on the seat marker, and "Your party" sat
        // right on "Your seat · X": within ~20 world units of the seat (or
        // on a night's disc of the live road) it rides higher (liftParty).
        // The name is the backend's (a stranger's arrives as a descriptor);
        // a ride whose road the lord may read says where it is bound.
        const hoverName = t.route && t.to_name ? `${t.name} · riding to ${t.to_name}` : t.name;
        const label = makeWorldLabel(
          gui,
          `label:traveller:${t.character_id}`,
          mine ? 'Your party' : hoverName,
          {
            fontSize: mine ? 13 : 11,
            color: mine ? '#E8C95C' : host ? '#D96A5F' : courier ? '#C9DBF0' : '#F6F0DE',
            alpha: mine ? 0.95 : host ? 0.85 : 0.7,
            linkOffsetY: -18,
          },
        );
        label.linkWithMesh(m);
        travellerLabels.push(label);
        if (mine) {
          partyLabel = { label, x: t.x, y: t.y };
          liftParty();
        } else {
          label.isVisible = false; // named on hover (beadAt, above)
          npcBeads.push({ mesh: m, label, radius: diameter / 2, t });
        }
      }
      // A tick redraws every bead: a pointer resting on one keeps its name.
      nameBeadUnderPointer();
      // A road drawn for a rider who has left the lord's sight goes with him.
      if (riderRoute.shownFor && !travellers.some((t) => t.character_id === riderRoute.shownFor)) {
        riderRoute.clear();
      }
    };
    // Another rider's road, drawn on a click (rider fog, 2026-09-26): only a
    // rider the backend flagged `route` is asked for, and the backend
    // re-decides it — a refusal and an unknown id look the same.
    const riderRoute = new TravellerRouteLayer(scene, (x, z) => hf.sample(x, z), gui);
    let routeAsk = 0;
    const showRiderRoute = (t: Traveller) => {
      const ask = ++routeAsk;
      void ctx.api
        .journeyRoute(t.character_id)
        .then((r) => {
          if (ask !== routeAsk || scene.isDisposed) return;
          if (r.path && r.path.length >= 2) riderRoute.show(t.character_id, r.path, r.to_name);
          else riderRoute.clear();
        })
        .catch(() => undefined);
    };
    const clearRiderRoute = () => {
      routeAsk++; // a reply still in flight lands on nothing
      riderRoute.clear();
    };
    scene.onKeyboardObservable.add((k) => {
      if (k.type === KeyboardEventTypes.KEYDOWN && k.event.key === 'Escape') clearRiderRoute();
    });
    scene.onDisposeObservable.add(() => {
      routeAsk++;
      riderRoute.dispose();
    });
    // Planning mode is a chart, not a chronicle: no traveller dots, no tick
    // refresh — the map is a targeting surface until the plan is settled.
    if (!planSession.active && !mapPickSession.active) {
      // The latest ask wins: a slow debug fetch never paints over a newer list.
      let listAsk = 0;
      const fetchTravellers = () => {
        const ask = ++listAsk;
        void ctx.api
          .journeys()
          .then((j) => {
            if (ask === listAsk && !scene.isDisposed) showTravellers(j.travellers);
          })
          .catch(() => undefined);
      };
      fetchTravellers();
      const onTick = (e: Event) => {
        if (ctx.ui.mapModes.mode === 'war') void refreshWar();
        // The tick carries the lord's FOGGED list; under Debug mode the map
        // asks for the unfogged one instead of trusting it.
        if (settings.current.debugDossier) {
          fetchTravellers();
          return;
        }
        const detail = (e as CustomEvent<{ travellers?: Traveller[] }>).detail;
        if (detail?.travellers) {
          listAsk++;
          showTravellers(detail.travellers);
        }
      };
      window.addEventListener('sovereign:tick', onTick);
      scene.onDisposeObservable.add(() => window.removeEventListener('sovereign:tick', onTick));
    }

    // --- the place cards: a pin's, a county's (the one entry rule) -------
    const card = new PlaceCard(ctx.ui.root);
    scene.onDisposeObservable.add(() => card.dispose());
    const parentOfType = (id: string, type: string): WorldLocation | null => {
      for (const [parent, child] of world.contains) {
        if (child !== id) continue;
        const p = locById.get(parent);
        if (p && p.type === type) return p;
      }
      return null;
    };
    const countyOfLoc = (loc: WorldLocation): WorldLocation | null =>
      parentOfType(loc.id, 'County') ??
      counties.find((c) => c.polygon && pointInPolygon(loc.x, loc.y, c.polygon)) ??
      null;
    /** What a county holds, for its card: its castles and towns by name, the rest counted. */
    const countyHolds = (cid: string): string | undefined => {
      const kids = world.contains
        .filter(([p]) => p === cid)
        .map(([, c]) => locById.get(c))
        .filter((l): l is WorldLocation => !!l);
      const named = kids.filter((l) => l.type === 'Fortification' || l.type === 'Settlement').map((l) => l.name);
      const counted = ([['Village', 'village'], ["Traveler's Inn", 'inn'], ['Mine', 'mine']] as const)
        .map(([t, w]) => [kids.filter((l) => l.type === t).length, w] as const)
        .filter(([n]) => n > 0)
        .map(([n, w]) => `${n} ${w}${n > 1 ? 's' : ''}`);
      const parts = [...named, ...counted];
      return parts.length ? `Holds ${parts.join(', ')}.` : undefined;
    };
    /** A card on show and the click that asked for it; a second click on the
     *  same place (the press that closed its card) runs its lead instead. */
    const showOrEnter = (d: PlaceCardData, pointer: { x: number; y: number }): void => {
      const again = card.secondClick(d.id, pointer);
      if (again) {
        again();
        return;
      }
      card.show(d, pointer);
    };
    const descendCounty = (county: WorldLocation, at: [number, number]): void => {
      console.info(`[overworld] descend to county '${county.name}' (${county.id})`);
      void ctx.goto('county', { id: county.id }, { descendTo: at });
    };
    // (`ident`: the county, or a castle — the server resolves a keep to the
    // title it is the seat of, else to its county's)
    const rulerOf = (ident: string, county: WorldLocation, at: [number, number], rank?: 'kingdom' | 'duchy' | 'county'): void => {
      console.info(`[overworld] the ruler of ${ident} in '${county.name}' (${county.id})${rank ? ` at ${rank} rank` : ''}`);
      ctx.ui.rulers.open(ident, {
        map: { countyId: county.id, countyName: county.name, go: () => descendCounty(county, at), rank },
      });
    };
    const showCountyCard = (
      county: WorldLocation, at: [number, number], rank: 'kingdom' | 'duchy' | 'county' | undefined,
      pointer: { x: number; y: number },
    ): void => {
      const duchy = parentOfType(county.id, 'Duchy');
      showOrEnter({
        id: county.id,
        name: county.name,
        kind: 'County',
        where: duchy ? `in ${duchy.name}` : undefined,
        line: 'A county: its castle and its towns, its villages and the open country between.',
        fact: countyHolds(county.id),
        ...warBadgeForCounty(county.id),
        note: ctx.ui.mapModes.mode === 'faith' ? faithNote(county.id) ?? econNote(county.id) : econNote(county.id),
        actions: [
          { label: 'View the county', primary: true, run: () => descendCounty(county, at) },
          {
            label: 'The ruler',
            title: rank && rank !== 'county' ? `Realms & Rulers: the ${rank} this county lies in.` : 'Realms & Rulers: who holds this county.',
            run: () => rulerOf(county.id, county, at, rank),
          },
          { label: 'Plan a journey', run: () => ctx.ui.tripPlanner.open({ destinationId: county.id, destinationName: county.name }) },
        ],
      }, pointer);
    };
    let entering = false; // a place card's Enter in flight (its entry asked, the descent not yet begun)
    const showPinCard = (
      kind: string, loc: WorldLocation, rank: 'kingdom' | 'duchy' | 'county' | undefined,
      pointer: { x: number; y: number },
    ): void => {
      const at: [number, number] = [loc.x, loc.y];
      const county = countyOfLoc(loc);
      const town = kind === 'city' || kind === 'town' || kind === 'village';
      const actions: PlaceCardAction[] = [];
      // A town or a castle: Enter (straight in, as a town pin always went). A
      // castle on the county map descends the same way.
      if (town || kind === 'fort') {
        actions.push({
          label: 'Enter',
          primary: true,
          run: () => {
            if (entering) return; // (E5d review: a second click while the entry is asked descends once, not twice)
            entering = true;
            console.info(`[overworld] descend to settlement '${loc.name}' (${loc.id})`);
            // (PLAN_CT2 T7b) a castle its town lays out is seen in the TOWN (a look: nobody moves); other forts as ever
            void (kind === 'fort' ? townCastleEntry(ctx.api, loc.id) : Promise.resolve(null))
              .then((e) => ctx.goto('settlement', { id: e?.town_id ?? loc.id }, { descendTo: at }))
              .finally(() => { entering = false; });
          },
        });
      }
      // An inn, a mine, a toll house: into the county that holds it (its card
      // there goes in). Everything else offers it second.
      if (county) {
        actions.push({ label: 'Show the county', primary: actions.length === 0, run: () => descendCounty(county, at) });
      }
      if (kind === 'fort' && county) {
        actions.push({ label: 'The ruler', title: 'Realms & Rulers: who holds this castle.', run: () => rulerOf(loc.id, county, at, rank) });
      }
      actions.push({ label: 'Plan a journey', run: () => ctx.ui.tripPlanner.open({ destinationId: loc.id, destinationName: loc.name }) });
      if (!actions.some((a) => a.primary)) actions[0].primary = true;
      const label = kind === 'toll' ? 'Toll house' : placeKindName(loc.type, loc.name, loc.kind);
      showOrEnter({
        id: loc.id,
        name: loc.name,
        kind: label,
        where: county ? `in ${county.name}` : undefined,
        line: placeLineOf(loc.type, loc.name, loc.kind) || 'A place on the road.',
        ...warBadgeForLoc(loc.id, county?.id),
        actions,
      }, pointer);
    };

    // --- picking: a pin's card, the land's county's card -----------------
    scene.onPointerObservable.add((info) => {
      // (a fast second click comes as a DOUBLE tap, not a tap: it is the
      // second click that enters a place whose card it just closed)
      const dbl = info.type === PointerEventTypes.POINTERDOUBLETAP;
      if (info.type !== PointerEventTypes.POINTERTAP && !dbl) return;
      // Left-click only: right-click belongs to the planning menu (and used
      // to fall through here, descending when it should have aimed).
      if ((info.event as PointerEvent).button !== 0) return;
      if (mapPickSession.active) {
        const hit = markers.at(scene.pointerX, scene.pointerY);
        const p = hit ? null : groundUnderPointer();
        const pp = info.pickInfo?.hit && info.pickInfo.pickedMesh === terrain ? info.pickInfo.pickedPoint : null;
        const cid = (hit ? countyOfLoc(hit.loc)?.id : null)
          ?? (p && hf.sample(p[0], p[1]) > 0 ? land.countyAt?.(p[0], p[1]) : null)
          ?? (pp ? (land.countyAt?.(pp.x, pp.z) ?? counties.find((c) => c.polygon && pointInPolygon(pp.x, pp.z, c.polygon))?.id) : null)
          ?? null;
        const tid = cid ? (pickMap.countyToTarget.get(cid) ?? null) : null;
        if (tid) { if (dbl) mapPickSession.confirm(tid); else mapPickSession.select(tid); }
        return;
      }
      // A rider's bead first, by the hover's own test: a click on him never
      // descends into the keep he is passing. His road is drawn only when
      // the fog allows it; otherwise the click does nothing, and says nothing.
      const bead = beadAt(scene.pointerX, scene.pointerY);
      if (bead) {
        if (dbl) return; // (the first click already drew or put away his road)
        if (bead.t.route) {
          // A second click on the same rider puts his road away again.
          if (riderRoute.shownFor === bead.t.character_id) clearRiderRoute();
          else showRiderRoute(bead.t);
        }
        return;
      }
      // Any other click puts a drawn road away.
      clearRiderRoute();
      // The marker the hover is naming, if any — the same screen-space test,
      // so what is named is what is clicked.
      const hit = markers.at(scene.pointerX, scene.pointerY);
      const ev = info.event as PointerEvent;
      const pointer = { x: ev.clientX, y: ev.clientY };
      // THE ONE ENTRY RULE (user, 10-22; bug inbox 10-21 eve): a click on a
      // place gives its CARD, and the card's lead does what the click used to
      // (a town pin descended straight in; a castle, an inn or a mine went
      // into its county; open land into the county under it). A second click
      // on the same place with its card up runs that lead (a double-click
      // still goes in). The POLITICAL modes were only a quick way to the
      // ruler (realm statecraft 2.3, user 10-14): a county's card and a
      // castle's carry "The ruler" — at the mode's own rank, the realm being
      // the clicked county's DE FACTO one (the server walks
      // DE_FACTO_VASSAL_OF; the painted polygons are only geography) — with
      // "Show the county" on its sheet; the lord does not move.
      const mode = ctx.ui.mapModes.mode;
      const rank = mode === 'kingdom' || mode === 'duchy' || mode === 'county' ? mode : undefined;
      if (hit) {
        showPinCard(hit.kind, hit.loc, rank, pointer);
        return;
      }
      const pick = info.pickInfo;
      if (!pick?.hit || !pick.pickedMesh) return;
      if (pick.pickedMesh === terrain && pick.pickedPoint) {
        const px = pick.pickedPoint.x;
        const py = pick.pickedPoint.z;
        const county = counties.find((c) => c.polygon && pointInPolygon(px, py, c.polygon));
        if (!county) return;
        showCountyCard(county, [px, py], rank, pointer);
      }
    });

    // --- journey planning: right-click aims, the route layer draws --------
    // A place under the cursor, whatever kind of pick found it.
    // A marker first (the one the hover names), else the county under the land.
    const placeAt = (pick: import('@babylonjs/core').PickingInfo | null): WorldLocation | null => {
      const hit = markers.at(scene.pointerX, scene.pointerY);
      if (hit) return hit.loc;
      if (!pick?.hit || !pick.pickedMesh) return null;
      if (pick.pickedMesh === terrain && pick.pickedPoint) {
        const px = pick.pickedPoint.x;
        const py = pick.pickedPoint.z;
        return counties.find((c) => c.polygon && pointInPolygon(px, py, c.polygon)) ?? null;
      }
      return null;
    };

    onRightClick(scene, (ev, pick) => {
      if (mapPickSession.active) return;
      const loc = placeAt(pick);
      if (!loc) return;
      const s = planSession.state;
      const items = s.active
        ? s.pickingVia
          ? [{
              label: `By way of — ${loc.name}`,
              action: () => planSession.setVia({ id: loc.id, name: loc.name }),
            }]
          : [{
              label: `Set destination — ${loc.name}`,
              action: () => planSession.setDestination({ id: loc.id, name: loc.name }),
            }]
        : [{
            label: `Plan a journey to ${loc.name}`,
            action: () => ctx.ui.tripPlanner.open({ destinationId: loc.id, destinationName: loc.name }),
          }];
      ctx.ui.contextMenu.show(ev.clientX, ev.clientY, loc.name, items);
    });

    // The planned road, drawn and redrawn as the session changes; the camera
    // pulls back to frame each NEW route once, then leaves the player alone.
    const routeLayer = new PlanRouteLayer(scene, (x, z) => hf.sample(x, z), gui);
    let framedPath: unknown = null;
    const redrawPlan = () => {
      if (scene.isDisposed) return;
      routeLayer.render(planSession.state);
      const path = planSession.state.preview?.path;
      if (path && path !== framedPath && path.length >= 2) {
        framedPath = path;
        let minX = path[0][0], maxX = path[0][0], minY = path[0][1], maxY = path[0][1];
        for (const [x, y] of path) {
          minX = Math.min(minX, x); maxX = Math.max(maxX, x);
          minY = Math.min(minY, y); maxY = Math.max(maxY, y);
        }
        const cx = (minX + maxX) / 2;
        const cy = (minY + maxY) / 2;
        const diag = Math.hypot(maxX - minX, maxY - minY);
        const rig = (scene.metadata as { rig?: CameraRig } | null)?.rig;
        rig?.moveTo(new Vector3(cx, hf.sample(cx, cy), cy), Math.min(1250, Math.max(160, diag * 0.72)));
      }
    };
    const offPlan = planSession.onChange(redrawPlan);
    // A road planned before this scene arrives draws (and frames) now — a
    // beat later, so create() has hung the camera rig on scene.metadata.
    window.setTimeout(redrawPlan, 0);
    scene.onDisposeObservable.add(() => {
      offPlan();
      routeLayer.dispose();
    });

    // The journey being ridden (playtest 2026-09-23): the road ridden and the
    // road ahead, its nights and its end. Read-only, and it stands down while
    // a plan is being made; it listens to the tick and the journey itself.
    // On the water, never the sea floor: a voyage's path runs over the sea (take-ship), and the
    // heightfield there is below the water plane (0), as the cogs' beads know. A land road is
    // above it everywhere, so the floor changes nothing ashore.
    const live = new LiveRouteLayer(scene, (x, z) => Math.max(0, hf.sample(x, z)), gui, ctx.api);
    live.onDiscsChanged = liftParty; // the party's label clears tonight's
    liveRoute = live;
    scene.onDisposeObservable.add(() => live.dispose());

    // Your realm, marked on the map — built last so it reads over paint + pins.
    this.addHomeMarker(scene, hf, gui, home);

    // --- the intro's Realm slide (wg-tweaks T1) ---------------------------
    // The slide names the lord's county and its neighbours; the map behind it
    // shows exactly those: the counties mode, their names only, their borders
    // (the lord's in the home outline's gold, which addHomeMarker already
    // draws; the neighbours in a paler ribbon), the camera framing them in
    // the part of the screen the docked parchment leaves clear. Clearing puts
    // the mode and the labels back and drops the intro's own meshes. The home
    // outline, seat ring and "Your seat" label are never touched: they are
    // the permanent marker, not the slide's.
    let intro: { prevMode: MapMode; meshes: Mesh[] } | null = null;
    const dropIntroMeshes = () => {
      for (const m of intro?.meshes ?? []) m.dispose(false, true);
      if (intro) intro.meshes = [];
    };
    const introOutline = (loc: WorldLocation, color: Color3, width: number, lift: number, tag = 'intro:realm'): Mesh | null => {
      const ring0 = loc.polygon?.[0];
      if (!ring0 || ring0.length < 2) return null;
      const ring = ring0.slice();
      const first = ring[0];
      const last = ring[ring.length - 1];
      if (first[0] !== last[0] || first[1] !== last[1]) ring.push([first[0], first[1]]);
      const mesh = buildRoadRibbon(
        scene,
        `${tag}:${loc.id}`,
        [{ pts: ring, type: 'intro' }],
        () => width,
        (x, z) => hf.sample(x, z),
        color,
        lift,
      );
      const mat = mesh.material as StandardMaterial | null;
      if (mat) {
        mat.emissiveColor = color.scale(0.55);
        mat.alpha = 0.9;
      }
      mesh.isPickable = false;
      return mesh;
    };
    const introRealm = {
      apply: (focus: IntroRealmFocus): void => {
        if (scene.isDisposed) return;
        const byId = new Map(counties.map((c) => [c.id, c] as const));
        const own = byId.get(focus.countyId) ?? null;
        const neighbours = focus.neighbourIds
          .filter((id) => id !== focus.countyId)
          .map((id) => byId.get(id))
          .filter((c): c is WorldLocation => !!c);
        if (!own && neighbours.length === 0) return; // nothing on this map to show
        // Re-applying keeps the mode that was up BEFORE the first apply.
        dropIntroMeshes();
        intro = { prevMode: intro?.prevMode ?? ctx.ui.mapModes.mode, meshes: [] };
        const shown = [...(own ? [own] : []), ...neighbours];
        introLabelIds = new Set(shown.map((c) => c.id));
        // set() notifies applyMode, which now names only `shown`.
        ctx.ui.mapModes.set('county');

        // Borders. The lord's county is the home outline's (gold, lift 0.62);
        // drawn here only when that outline is not already on it. Neighbours
        // sit a hair beneath it so a shared border reads gold.
        if (own && home?.county?.id !== own.id) {
          const m = introOutline(own, Color3.FromHexString('#E8C95C'), 2.6, 0.62);
          if (m) intro.meshes.push(m);
        }
        const pale = Color3.FromHexString('#F2E6BE');
        for (const n of neighbours) {
          const m = introOutline(n, pale, 1.8, 0.5);
          if (m) intro.meshes.push(m);
        }

        // Frame them, in the screen's clear part (the left `viewFrac` of it).
        const rig = (scene.metadata as { rig?: CameraRig } | null)?.rig;
        if (!rig) return;
        const cam = rig.camera;
        // Horizontal screen axes of an ArcRotateCamera at yaw alpha (left-
        // handed): right = (-sin a, cos a), up-screen = (-cos a, -sin a).
        const rx = -Math.sin(cam.alpha);
        const rz = Math.cos(cam.alpha);
        const fx = -Math.cos(cam.alpha);
        const fz = -Math.sin(cam.alpha);
        let uMin = Infinity, uMax = -Infinity, vMin = Infinity, vMax = -Infinity;
        for (const c of shown) {
          for (const [x, y] of c.polygon?.[0] ?? []) {
            const u = x * rx + y * rz;
            const v = x * fx + y * fz;
            uMin = Math.min(uMin, u); uMax = Math.max(uMax, u);
            vMin = Math.min(vMin, v); vMax = Math.max(vMax, v);
          }
        }
        if (!Number.isFinite(uMin) || !Number.isFinite(vMin)) return;
        const frac = Math.min(1, Math.max(0.3, focus.viewFrac ?? 1));
        const tanHalf = Math.tan(cam.fov / 2);
        const aspect = scene.getEngine().getAspectRatio(cam) || 16 / 9;
        const pad = 1.2;
        const radius = Math.max(
          ((uMax - uMin) * pad) / (2 * tanHalf * aspect * frac),
          ((vMax - vMin) * pad) / (2 * tanHalf),
          160,
        );
        const uc = (uMin + uMax) / 2;
        const vc = (vMin + vMax) / 2;
        // Back from (u, v) to world x/z (the axes are orthonormal), then slide
        // the target right so the counties sit in the middle of the clear part.
        const shift = (0.5 - frac / 2) * 2 * radius * tanHalf * aspect;
        const cx = uc * rx + vc * fx + shift * rx;
        const cz = uc * rz + vc * fz + shift * rz;
        rig.moveTo(new Vector3(cx, Math.max(0, hf.sample(cx, cz)), cz), radius);
      },
      clear: (): void => {
        if (!intro || scene.isDisposed) return;
        const prev = intro.prevMode;
        dropIntroMeshes();
        intro = null;
        introLabelIds = null;
        // set() notifies applyMode: every label back, as the mode says.
        ctx.ui.mapModes.set(prev);
      },
    };
    // Disposal takes the meshes and the labels with the scene, and the mode
    // control resets itself (above) — so nothing is restored here: setting a
    // mode now would leak it into whichever tier comes next.
    scene.onDisposeObservable.add(() => {
      intro = null;
      introLabelIds = null;
    });
    Object.assign((scene.metadata ??= {}), { introRealm });

    // --- Council county/court picker overlay (core/mapPickSession) --------
    let pickSelMeshes: Mesh[] = [];
    let pickWasActive = false;
    const clearPickMeshes = () => { for (const m of pickSelMeshes) m.dispose(false, true); pickSelMeshes = []; };
    const syncPickMode = () => {
      if (scene.isDisposed) return;
      const st = mapPickSession.state;
      if (!st.active) {
        if (!pickWasActive) return;
        pickWasActive = false; clearPickMeshes(); pickDock.style.display = 'none'; hidePickTip();
        if (hoverCanvas) hoverCanvas.style.cursor = '';
        land.setRealmHover?.(null, 'county'); applyMode(ctx.ui.mapModes.mode);
        return;
      }
      const justStarted = !pickWasActive;
      pickWasActive = true; card.hide(); ctx.ui.contextMenu.hide(); clearWarPins();
      pickMap = resolvePickCounties(world, st.eligible, home?.ownTitles, home?.county?.id);
      const colors = new Map<string, [number, number, number]>();
      for (const cid of pickMap.ownCounties) colors.set(cid, PICK_OWN_RGB);
      let hasOdds = false;
      for (const [cid, tid] of pickMap.countyToTarget) {
        const tgt = st.eligible.get(tid);
        if (!tgt) continue;
        if (tgt.odds) hasOdds = true;
        colors.set(cid, pickColorForTarget(tgt, tid === st.selectedId));
      }
      land.setMode('economy'); land.setEconomy?.(colors); markersRef?.setSeats([]);
      for (const t of kingdomLabels) t.isVisible = false;
      for (const t of duchyLabels) t.isVisible = false;
      countyLabels.forEach((t, i) => { t.isVisible = pickMap.countyToTarget.has(countyLabelIds[i]) || pickMap.ownCounties.has(countyLabelIds[i]); });
      clearPickMeshes();
      const selIds = st.selectedId ? (pickMap.countiesOfTarget.get(st.selectedId) ?? []) : [];
      const gold = Color3.FromHexString('#F2D26B');
      for (const cid of selIds) { const loc = locById.get(cid); const m = loc ? introOutline(loc, gold, 2.8, 0.68, 'pick:sel') : null; if (m) pickSelMeshes.push(m); }
      if (justStarted && st.selectedId) {
        const ring = locById.get(pickMap.seatOfTarget.get(st.selectedId) ?? selIds[0] ?? '')?.polygon?.[0];
        if (ring?.length) {
          const [cx, cz] = ringCentroid(ring);
          window.setTimeout(() => { if (!scene.isDisposed && mapPickSession.active) (scene.metadata as { rig?: CameraRig } | null)?.rig?.moveTo(new Vector3(cx, Math.max(0, hf.sample(cx, cz)), cz), HOME_RADIUS); }, 0);
        }
      }
      const sel = st.selectedId ? (st.eligible.get(st.selectedId) ?? null) : null;
      const dot = (hex: string, lbl: string) => `<span class="cpk-kitem"><span class="cpk-dot" style="background:${hex}"></span>${lbl}</span>`;
      const legend = hasOdds
        ? dot('#3d7ac7', 'Your realm') + dot('#46ad58', 'Good odds') + dot('#d1a847', 'Even') + dot('#c74c3d', 'Poor') + dot('#f2cc4d', 'Selected')
        : dot('#3d7ac7', 'Your realm') + dot('#479e8f', 'Eligible') + dot('#f2cc4d', 'Selected');
      const selLine = sel
        ? `<b>${esc(sel.name)}</b>${sel.odds ? `<span class="cpk-odds">${esc(sel.odds)}</span>` : ''}${sel.subtitle ? `<span class="cpk-odds">${esc(sel.subtitle)}</span>` : ''}`
        : 'Click a highlighted county on the map (double-click to choose)';
      pickDock.innerHTML =
        `<div class="cpk-info"><div class="cpk-title">${ico('map')}<span>${esc(st.title)}</span></div>` +
        `<div class="cpk-sel${sel ? '' : ' empty'}">${selLine}</div><div class="cpk-key">${legend}</div></div>` +
        `<div class="cpk-acts"><button type="button" class="fo-btn fo-btn-gold" data-cpk="ok" ${sel ? '' : 'disabled'}>Choose this county</button>` +
        '<button type="button" class="fo-btn" data-cpk="cancel">Cancel</button></div>';
      pickDock.style.display = 'flex';
    };
    pickDock.addEventListener('click', (e) => {
      const act = (e.target as HTMLElement | null)?.closest<HTMLElement>('[data-cpk]')?.dataset.cpk;
      if (act === 'ok') mapPickSession.confirm(); else if (act === 'cancel') mapPickSession.cancel();
    });
    const onPickKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || !mapPickSession.active) return;
      const b = document.body.classList;
      if (b.contains('menu-open') || b.contains('controls-open')) return;
      if ([...document.querySelectorAll<HTMLElement>('.char-card-veil, .ctx-menu, .radial-menu')].some((n) => n.style.display !== 'none' && !n.hidden)) return;
      e.preventDefault(); e.stopImmediatePropagation(); mapPickSession.cancel();
    };
    window.addEventListener('keydown', onPickKey, true);
    const offPick = mapPickSession.onChange(syncPickMode);
    if (mapPickSession.active) syncPickMode();
    scene.onDisposeObservable.add(() => {
      offPick(); window.removeEventListener('keydown', onPickKey, true);
      clearPickMeshes(); pickDock.remove(); pickTip.remove(); if (hoverCanvas) hoverCanvas.style.cursor = '';
    });
  }

  /**
   * Resolve the player's home county from /api/player/realms — the county that
   * is the Count title's capital — and its seat, the keep inside it. Side-effect-free; returns null on any failure so
   * the overworld quietly falls back to the plain whole-world survey.
   */
  private async resolveHome(
    ctx: TierContext,
    world: OverworldPayload,
    hf: Heightfield,
  ): Promise<HomeInfo | null> {
    try {
      const { realms } = await ctx.api.playerRealms();
      const held = realms.filter(
        (r) => r.relation === 'mine' && r.capital?.x != null && r.capital?.y != null,
      );
      // Your county seat is home; fall back to any held title with coords.
      const mine = held.find((r) => r.tier === 'Count') ?? held[0];
      if (!mine || mine.capital?.x == null || mine.capital?.y == null) return null;
      const cap = mine.capital;
      const cx = mine.capital.x;
      const cy = mine.capital.y;
      // A Count's capital IS his county's own node: match it by id. Its x/y
      // is the county's anchor, which need not lie inside the county's drawn
      // polygon — Merecombe's sat in a tongue of Woldbeck, and the point test
      // outlined Woldbeck as home (playtest 2026-10-05). The point test stays
      // as the fallback for a capital that is not a county.
      const county =
        world.locations.find((l) => l.id === cap.id && l.type === 'County' && l.polygon != null) ??
        world.locations.find(
          (l) => l.type === 'County' && l.polygon != null && pointInPolygon(cx, cy, l.polygon),
        ) ??
        null;
      // The seat is the county's keep — the fort inside the county nearest
      // its anchor — not the bare anchor, which marked open ground beside it.
      let sx = cx;
      let sy = cy;
      if (county?.polygon) {
        let best = Infinity;
        for (const l of world.locations) {
          if (l.type !== 'Fortification' || !pointInPolygon(l.x, l.y, county.polygon)) continue;
          const d = Math.hypot(l.x - cx, l.y - cy);
          if (d < best) {
            best = d;
            sx = l.x;
            sy = l.y;
          }
        }
      }
      return {
        county,
        ring: county?.polygon?.[0] ?? null,
        seat: new Vector3(sx, hf.sample(sx, sy), sy),
        name: cap.name,
        ownTitles: new Set(realms.filter((r) => r.relation === 'mine').map((r) => r.id)),
      };
    } catch (err) {
      console.warn('[overworld] home realm unavailable — no home marker:', err);
      return null;
    }
  }

  /**
   * Where to land the camera when entering from the menu: the player's current
   * location (home on a new game, wherever they stand on continue). Null → the
   * overhead survey.
   */
  private async playerFocusPoint(
    ctx: TierContext,
    hf: Heightfield,
    home: HomeInfo | null,
  ): Promise<Vector3 | null> {
    // On the road the party IS where the player is on this map: frame its
    // dot (Edit route put down at a night's halt, a load mid-journey), not
    // the whole-map survey or a county left behind (look bench, 2026-09-23).
    try {
      const party = (await ctx.api.journeys()).travellers.find((t) => t.is_player);
      if (party) return new Vector3(party.x, hf.sample(party.x, party.y), party.y);
    } catch {
      /* no journeys feed — fall through to the player's place */
    }
    try {
      const hud = await ctx.api.playerHud();
      const chain = hud.location?.chain ?? [];
      // The COUNTY the player currently sits in — NOT hud.location.nav, whose
      // x/y is the TOP of the containment chain (the kingdom) and would fling
      // the camera clear across the map. Fall back to the settlement/fort, then
      // to the resolved home seat.
      const county = chain.find((l) => l.type === 'County' && l.x != null && l.y != null);
      const place =
        county ??
        chain.find(
          (l) =>
            (l.type === 'Settlement' || l.type === 'Village' || l.type === 'Fortification') &&
            l.x != null &&
            l.y != null,
        );
      if (place && place.x != null && place.y != null) {
        return new Vector3(place.x, hf.sample(place.x, place.y), place.y);
      }
    } catch (err) {
      console.warn('[overworld] player location unavailable — using home:', err);
    }
    return home ? home.seat.clone() : null;
  }

  /**
   * Mark the player's realm: a glowing gold outline of the home county (which
   * reads over terrain and political paint alike) plus a torus-and-spire beacon
   * at the seat with a "Your seat" label. Static geometry, built once. No-op if
   * home couldn't be resolved.
   */
  private addHomeMarker(
    scene: Scene,
    hf: Heightfield,
    gui: AdvancedDynamicTexture,
    home: HomeInfo | null,
  ): void {
    if (!home) return;
    const gold = Color3.FromHexString('#E8C95C');

    // (1) County outline — the same draped-ribbon tech as the political
    //     borders, lifted above the county border (0.36) to avoid z-fighting.
    if (home.ring && home.ring.length > 1) {
      const ring = home.ring.slice();
      const first = ring[0];
      const last = ring[ring.length - 1];
      if (first[0] !== last[0] || first[1] !== last[1]) ring.push([first[0], first[1]]);
      const outline = buildRoadRibbon(
        scene,
        'home:outline',
        [{ pts: ring, type: 'home' }],
        () => 2.6,
        (x, z) => hf.sample(x, z),
        gold,
        0.62,
      );
      const mat = outline.material as StandardMaterial | null;
      if (mat) {
        mat.emissiveColor = gold.scale(0.6); // glow so it pops over political paint
        mat.alpha = 0.95;
      }
      outline.isPickable = false;
    }

    // (2) Seat beacon — a gold ring round the seat's own castle and town,
    //     non-pickable so land-click descent still fires. (It carried a gold
    //     spire too, from when every place was a pin; with the places drawn
    //     as models the spire stood straight up through the keep.)
    const seatMat = flatMat(scene, 'mat:home:seat', gold);
    seatMat.emissiveColor = gold.scale(0.7);
    const seatRing = MeshBuilder.CreateTorus(
      'home:seat:ring',
      { diameter: 14, thickness: 1.1, tessellation: 28 },
      scene,
    );
    seatRing.position.set(home.seat.x, home.seat.y + 0.6, home.seat.z);
    seatRing.material = seatMat;
    seatRing.isPickable = false;

    // (3) Label
    attachLabel(
      gui,
      scene,
      'home:seat:label',
      `Your seat · ${home.name}`,
      new Vector3(home.seat.x, home.seat.y + 15, home.seat.z), // clear of the keep's tower
      { fontSize: 15, color: '#E8C95C', alpha: 0.98 },
    );
  }
}
