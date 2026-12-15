import {
  type AbstractMesh,
  Color3,
  DirectionalLight,
  HemisphericLight,
  Mesh,
  type Scene,
  type StandardMaterial,
  TransformNode,
  Vector3,
} from '@babylonjs/core';
import type { BuildingPayload, BuildingRoom, LayoutBuilding, SettlementPayload } from '../net/BackendAPI';
import { Heightfield, buildTerrainMesh } from '../world/Heightfield';
import { stampSettlement } from '../world/stamping';
import { buildWildSceneSteps, type WildScene } from '../world/wild';
import {
  type SettlementDress, type Surround, builtGroundOf, castleWildLayout, compositeMap, estateHedges, hedgeTrees, inTownCastle, isCrossing,
  layTownGround, leatShape, paveOf, riverWet, townCrossings, townLeats, townWet, townWildLayout, withTownCastle,
} from '../world/wild/fromSettlement';
import type { BuiltGround } from '../world/wild/groundField';
import type { WildLayout, XZ } from '../world/wild/layout';
import { worldDateKey } from '../core/timeBus';
import { type AtmosState, atmosphereOf } from './atmosphere';
import { CASTLE_WALL, wallFaceOut } from './castleDress';
import {
  LEAT, MOAT, bridgeDeckAt, buildMoatWater, carveLeat, carveMoat, moatLevel, moatSdf, moatShape, servedBenches, setMoatSky,
  terrainSegments,
} from './castleMoat';
import type { Grounds } from './grounds';
import { outdoorsOf } from './outdoors';
import { type StructureOutput, buildSettlementStructures, buildSettlementStructuresSteps } from './settlementBuildings';
import { buildSettlementDressing, buildSettlementDressingSteps } from './settlementDressing';
import { GroundField, applyGroundSurface } from './settlementGround';
import { sceneSnow } from './snowCover';
import { installWindowGlow } from './settlementGlow';
import { doorWays, isEstate, isRuralLand, landTint, layLandField, layLandFieldSteps, packLandField, roadWidth, settlementRoads } from './settlementLand';
import { natureTileTexture } from './natureTiles';
import { prewarmKeepTextures, prewarmSettlementTextures } from './texPrewarm';
import { settlementKitSteps } from './settlementKit';
import { paintGlassSteps } from './castleWindows';
import { SightCut } from './sightCut';
import { resolvedGraphics } from './sunShadows';
import { buildTownWall } from './townWall';

/**
 * THE CASTLE'S REAL BAILEY, BEHIND THE KEEP.
 *
 * The user, 2026-09-23: *"It will be a bit odd if you enter a castle that
 * doesn't look like the one you just entered… I'm just looking for
 * consistency between tiers."* The settlement tier draws each castle's real
 * grounds — the curtain, its towers and gatehouse, the moat, the stables and
 * barracks and chapel, the king's road cobbled to the gate, the worn bailey,
 * the trees outside the wall — while the interior tier used to stand the keep
 * in a procedural stand-in (render/grounds.ts): a precinct wall round its
 * footprint, squat corner towers and a hamlet that belonged to no castle.
 * Seen from the battlements or the roof view, that was a second castle.
 *
 * So a keep gets THE SAME PAYLOAD the settlement tier draws
 * (`/api/world/settlement/<fort>`) built by THE SAME BUILDERS —
 * settlementBuildings (every lot but the Keep, which the interior draws
 * itself), settlementLand + settlementGround (the lanes, setts, wear and the
 * foot of every wall, drawn by the terrain's own shader), settlementDressing
 * (the trees, gardens, carts and woodpiles) and settlementGlow (the lit
 * windows after dark). Nothing is re-implemented here: this module only
 * decides where it stands, how it is lit, and that it never takes a click.
 * The detail is the settlement tier's own, all of it: seen from the roof
 * view it is a whole bailey at 60-150 m, which is where that detail was
 * tuned, and it costs ~30 draws and ~100k triangles (look bench).
 *
 * ## Where it stands
 *
 * A castle's rooms are emitted by `castle_plan.emit_interior` in the GROUNDS
 * frame: plan point p -> rotate by the lot's angle about the origin ->
 * translate by the lot's anchor (the structure's local_x/local_y, which
 * castle_grounds re-anchors to the Keep lot whenever the bailey is rebuilt).
 * The interior draws rooms as they come, so its frame IS the layout frame
 * whenever the building's anchor and angle equal its lot's — and they do by
 * construction. The general map, which `resolveCastleBackdrop` derives and
 * logs for every keep it opens, is
 *
 *     interior(x, z) = R(massing_angle - lot.angle) * (layout - lot) + anchor
 *
 * A translation (a stale anchor) is honoured by a root node and the ground
 * field's origin; a rotation is refused (the ground and the walls texture in
 * world space, so a turned bailey would not be the same bailey), and the
 * stand-in is laid instead. Height: the grounds are flat (a fort has no
 * heightmap), so the whole payload stands on the interior's earth slab.
 *
 * ## How it is lit — as the settlement tier lights it, number for number
 *
 * The stand-in's rule, kept: the plain is out of doors and the interior's
 * lights are not, so the backdrop has its OWN sun and sky (`includedOnlyMeshes`)
 * and is EXCLUDED from every other light in the scene — the indoor fill, the
 * window and courtyard spots, the hearth. That pair is THE scene's outdoor rig
 * (render/outdoors.ts): the keep's exterior, its outward stone and the courts
 * under the real sun take it too, found through the registry and never by a
 * light's name (the names were the bug of 2026-09-24: every reader looked
 * for the stand-in's 'groundsSun', so under this backdrop the keep got none).
 *
 * The two lights take the OUTDOOR dress at the settlement tier's own
 * strengths (atmosphere.ts apply: the sun, the hemisphere), because the kit's
 * materials were tuned under that rig; and since `scene.ambientColor` follows
 * the INDOOR dress here (1.4x the outdoor floor by day), the DIFFERENCE to the
 * outdoor ambient is folded into the hemisphere as a uniform term — a
 * hemisphere whose sky and ground colours move alike adds exactly what an
 * ambient would, on every material here (diffuse and ambient colour both
 * white: the kit, the terrain, the dressing). SIGNED, not clamped at zero: the
 * clamp left every surface out here at 1.4x the settlement tier's ambient.
 *
 * Its AIR is the settlement tier's as well: it tells the atmosphere how big
 * the country is (`setOutdoors`), and the clear colour, the fog colour and the
 * fog band become the settlement tier's for it (atmosphere.ts `countryFog`).
 *
 * The day's WEATHER is in that light: InteriorTier hands every outdoor reader
 * in the building (the courtyard shafts, the sun patches, the stand-in, this)
 * the clock's outdoor dress under the atmosphere's overcast (`cloudDress`),
 * the settlement tier's own cloud, so all of them grey together.
 *
 * ## Its shadows are the settlement tier's
 *
 * Its sun carries the settlement tier's cascaded shadow map (sunShadows.ts,
 * the same ladder: none on low or with shadows off) over the same box —
 * the layout's size, about its centre. The casters are the lists the
 * settlement builders already name (curtain, towers, gatehouse, outbuildings,
 * the trees) and the keep's own exterior (keepShell.ts registers it); the
 * receivers are out of doors only — this ground, these buildings, the keep's
 * exterior and the courts at grade. Nothing of the rooms casts or receives.
 *
 * ## What it never does
 *
 * - Take a click. Every mesh is `isPickable = false`, thin-instance picking
 *   off; none carries `roomItem`, so the GPU picker's ID pass never draws it.
 * - Light, shade or shadow a room (above).
 * - Add a vertex buffer. The builders' sources are the settlement tier's own
 *   (colour + matrix, analytic UVs — see archSurface.ts).
 * - Hold up the first paint. The grounds are not even requested until the
 *   room stands ready and has drawn, and are then built over two frames
 *   (`installCastleBackdrop`, `buildBackdrop`).
 *
 * Lying snow IS laid, exactly as the settlement tier lays it (the user,
 * 2026-10-17: one lying-snow rule, every tier draws it alike). This file once
 * recorded the opposite, from the 2026-09-23 rule that the tiers must agree
 * when the settlement tier laid none; that rule now cuts the other way: the
 * settlement tier lays snow on its ground, roofs and trees (snowCover.ts
 * `sceneSnow`), so the bailey must too, or the town is white and the castle
 * green. `setSnow` feeds the scene's state; the ground, kit and trees are
 * dressed with it by the builders the backdrop shares with the town.
 */

/** The terrain's top above the interior's earth slab: over the slab's own top
 *  (which it hides) and under every floor (grade floors sit 8 cm up). */
const LIFT = 0.03;
/** The outer turf, under the bailey's terrain where the two overlap. */
const SKIRT_LIFT = 0.015;

export interface CastleBackdropOpts {
  payload: SettlementPayload;
  /** The lot the interior stands in — drawn by the interior, skipped here. */
  lotIndex: number;
  /** Top of the interior's earth slab. */
  groundY: number;
  /** interior = layout + offset (translation only; see the module notes). */
  offset: { x: number; z: number };
  /** (PLAN_CT2 T7a) The whole map: interior = R(turn deg) (layout - lot) + anchor (= offset when the turn is 0). */
  turn: number;
  lot: XZ;
  anchor: XZ;
  /** (T7a) The ground walked (the served heightmap; a lone castle's surround): the backdrop is drawn on wild. */
  wild?: { hf: Heightfield; surround: Surround | null } | null;
  /** The building's own rooms (interior frame): its foot on the ground. */
  rooms: BuildingRoom[];
  /** The rooms' grade level (InteriorTier's gradeLevel): what stands ON the ground. */
  grade: number;
  /** How far the turf must reach (interior frame) — the earth slab's extent. */
  reach: { minX: number; maxX: number; minZ: number; maxZ: number };
  /** The interior's earth slab (InteriorTier `under`). A moated castle's
   *  trench is dug below its top, so while the backdrop is up it is let down
   *  out of the way (the backdrop's own turf covers everything it did). */
  slab?: Mesh | null;
  /** (12-02) A town's own building, not a keep: the backdrop's houses are cut out of the sight line (render/sightCut)
   *  by a cylinder this wide — the room's half-span. Absent (a keep, which stands free): nothing is cut. */
  cut?: number;
  /** Settlement cache key for reusing CPU-dug heightfield across building entries. */
  dugKey?: string;
}

/** How far a moated castle's backdrop lets the earth slab down: under the
 *  deepest moat or dry ditch bed (castleMoat DITCH.depth = 3.0 m) with room to spare. */
const SLAB_DROP = 3.5;

/** What the scene's ambient floor is short of the outdoor one — NEGATIVE
 *  where it is over (the indoor dress runs 1.4x the outdoor floor by day). */
const signedDelta = (a: Color3, b: Color3): Color3 => new Color3(a.r - b.r, a.g - b.g, a.b - b.b);

/** What the backdrop's shadows are made of, from the builders. */
interface BackdropShadowParts {
  casters: AbstractMesh[];
  receivers: AbstractMesh[];
  /** The layout's size — the settlement tier's shadow box and fog band. */
  size: number;
  /** The box's centre, interior frame. */
  centre: { x: number; z: number };
  /** (T7a) The open country it stands on (wild): its sky, snow and switch follow the backdrop's. */
  view?: WildScene | null;
  /** On wild backdrops the terrain replaces the indoor earth slab (bug 20261207-103539). */
  hideSlab?: boolean;
}

/** Built backdrop. Implements the stand-in's contract so InteriorTier's
 *  refresh / setEnabled / dispose calls land on it unchanged. */
class Backdrop implements Grounds {
  private readonly sun: DirectionalLight;
  private readonly sky: HemisphericLight;
  private readonly releaseOutdoors: () => void;
  private enabled = true;
  private readonly view: WildScene | null;
  private readonly hideSlab: boolean;
  private unhold: () => void = () => {};

  constructor(
    private readonly scene: Scene,
    private readonly root: TransformNode,
    private readonly meshes: AbstractMesh[],
    parts: BackdropShadowParts,
    private readonly slab: Mesh | null = null,
  ) {
    // Lit by its own sky, and by nothing else in the scene. Seeded with its
    // own meshes so neither light is ever unscoped for a moment (an EMPTY
    // includedOnlyMeshes means "light everything").
    this.sun = new DirectionalLight('backdropSun', new Vector3(0, -1, 0.3), scene);
    this.sun.includedOnlyMeshes = [...meshes];
    this.sky = new HemisphericLight('backdropSky', new Vector3(0, 1, 0), scene);
    this.sky.specular = Color3.Black();
    this.sky.includedOnlyMeshes = [...meshes];
    // THE scene's outdoor rig (render/outdoors.ts): out of every other
    // light's reach, now and for any lit later, and with the settlement
    // tier's shadow map over the settlement tier's box.
    const outdoors = outdoorsOf(scene);
    outdoors.stand(meshes);
    this.view = parts.view ?? null;
    this.hideSlab = parts.hideSlab === true;
    // (T7a) the country runs on to the horizon: the room's far plane (~6x the building) would cut it and the sky
    // dome (wild/index.ts: give the camera a maxZ of 1500-4000 m), so it is held out while the backdrop stands
    if (this.view) {
      const far = scene.onBeforeRenderObservable.add(() => {
        const cam = scene.activeCamera;
        if (this.enabled && cam && cam.maxZ < 1600) cam.maxZ = 1600;
      });
      this.unhold = () => scene.onBeforeRenderObservable.remove(far);
    }
    this.releaseOutdoors = outdoors.adopt(this.sun, this.sky, {
      extent: parts.size,
      centre: parts.centre,
      casters: parts.casters,
      receivers: parts.receivers,
    });
    // ...and the settlement tier's air over it.
    atmosphereOf(scene)?.setOutdoors(parts.size);
    root.setEnabled(true);
    this.dropSlab(true);
  }

  /** A moated castle's slab goes down while the backdrop stands (see
   *  CastleBackdropOpts.slab), and back up the moment it does not. */
  private slabDown = false;
  private dropSlab(down: boolean): void {
    if (!this.slab || this.slab.isDisposed() || down === this.slabDown) return;
    if (this.hideSlab) {
      // Wild terrain stands under the keep (flattened to groundY - 0.02 inside ownFootprint).
      // Toggle isVisible — NEVER setEnabled, because InteriorTier storey switches call
      // under.setEnabled(!buried) and would re-show the unlit rectangular box in the moat.
      this.slab.isVisible = !down;
    } else this.slab.position.y += down ? -SLAB_DROP : SLAB_DROP;
    this.slabDown = down;
  }

  refresh(s: AtmosState): void {
    // The settlement tier's rig at the settlement tier's strengths
    // (atmosphere.ts apply): the kit was tuned under it.
    this.sun.direction.copyFrom(s.sunDir);
    this.sun.diffuse = s.sunColor;
    this.sun.intensity = s.sunIntensity;
    this.sun.specular = s.sunColor.scale(0.35);
    // The settlement tier's ambient floor, less the one the scene is laying
    // (the indoor dress, or the outdoor one in the roof view — then ~0), as a
    // uniform term: the sum is the settlement tier's exactly.
    const lift = signedDelta(s.ambient, this.scene.ambientColor);
    this.sky.diffuse = s.skyUp.scale(s.skyIntensity).add(lift);
    this.sky.groundColor = s.skyGround.scale(s.skyIntensity).add(lift);
    this.sky.intensity = 1;
    // the moat's sheen is this sky's, not the rooms' (castleMoat.ts)
    setMoatSky(this.scene, s);
    // (T7a) the country's own shaders: the settlement tier's sky, fogged into its horizon
    this.view?.setSky(atmosphereOf(this.scene)?.foggedSky(s) ?? s);
  }

  setSnow(cover: number): void {
    // Lays snow exactly as the settlement tier does: the grounds, the kit's
    // walls and roofs and the trees all read the scene's one lying-snow state.
    sceneSnow(this.scene).cover = Math.max(0, Math.min(1, cover));
    this.view?.setSnow(sceneSnow(this.scene).cover);
  }

  setEnabled(v: boolean): void {
    if (v === this.enabled) return;
    this.enabled = v;
    this.root.setEnabled(v);
    this.sun.setEnabled(v);
    this.sky.setEnabled(v);
    this.view?.setEnabled(v);
    this.dropSlab(v);
  }

  dispose(): void {
    this.dropSlab(false);
    this.releaseOutdoors();
    // The sun's dispose takes its shadow map with it.
    this.sun.dispose();
    this.sky.dispose();
    this.unhold();
    this.view?.dispose();
    for (const m of this.meshes) if (!m.isDisposed()) m.dispose(false, false);
    this.root.dispose();
  }
}

/**
 * Build the backdrop in TWO frames, never one: the land and every lot's
 * buildings first (where the settlement kit paints its textures, the first
 * time a session needs them — ~340 ms on the bench), then the ground field,
 * the dressing, the lit windows and the light. The root stays disabled until
 * the light is on it, so nothing shows half-dressed or indoor-lit between the
 * two. Every mesh a stage makes is collected as it is made (the interior may
 * spawn its own between the stages), and none is pickable; none receives a
 * shadow until the rig's map names it (the builders' own receiver lists).
 */
function buildBackdrop(
  scene: Scene,
  o: CastleBackdropOpts,
  nextFrame: (fn: () => void) => void,
  done: (b: Backdrop | null, err?: unknown) => void,
): void {
  if (o.wild) {
    buildWildBackdrop(scene, o, o.wild, nextFrame, (b, err) => {
      if (b || o.payload.layout.kind !== 'castle_grounds' || Math.abs(o.turn) > 0.01) {
        done(b, err);
        return;
      }
      console.warn('[backdrop] the open-country ground failed; the old ground instead', err);
      buildBackdrop(scene, { ...o, wild: null }, nextFrame, done);
    });
    return;
  }
  const t0 = performance.now();
  const { payload } = o;
  const layout = payload.layout;
  const settlementType = payload.settlement.type ?? '';
  const rural = isRuralLand(layout, settlementType);
  const y = o.groundY + LIFT;
  const groundAt = () => y;
  const root = new TransformNode('backdrop:root', scene);
  root.position.set(o.offset.x, 0, o.offset.z);
  root.setEnabled(false);
  const meshes: AbstractMesh[] = [];
  const collect = (stage: () => void) => {
    const before = new Set(scene.meshes);
    stage();
    for (const m of scene.meshes) {
      if (before.has(m)) continue;
      meshes.push(m);
      m.isPickable = false;
      (m as Mesh).thinInstanceEnablePicking = false;
      m.receiveShadows = false;
      if (!m.parent) m.parent = root;
    }
  };
  const abandon = (err?: unknown) => {
    for (const m of meshes) m.dispose(false, false);
    root.dispose();
    done(null, err);
  };

  // --- stage one: the land, and every lot but ours ---------------------------
  // The settlement tier's own terrain over the layout square (the same
  // vertex grid and tint — SettlementTier.build), flat on the slab; and the
  // same turf on out to the slab's edge, under it where they overlap, so the
  // bailey's square never shows a seam against the earth.
  const side = Math.max(16, Math.ceil(layout.size) + 1);
  const hf = new Heightfield(new Float32Array(side * side).fill(y), side, side);
  // A moated castle's trench, as the settlement tier digs it (castleMoat.ts).
  const moat = moatShape(layout);
  carveMoat(hf, moat);
  const tint = landTint(layout);
  const seg = terrainSegments(layout);
  const reach = {
    minX: Math.min(0, o.reach.minX - o.offset.x),
    maxX: Math.max(side, o.reach.maxX - o.offset.x),
    minZ: Math.min(0, o.reach.minZ - o.offset.z),
    maxZ: Math.max(side, o.reach.maxZ - o.offset.z),
  };
  const land: { terrain?: Mesh; skirt?: Mesh; built?: StructureOutput } = {};
  try {
    collect(() => {
      land.terrain = buildTerrainMesh(scene, hf, { segmentsX: seg, segmentsZ: seg, colorFn: tint });
      land.terrain.name = 'backdrop:terrain';
      const skirtHf = new Heightfield(new Float32Array(4).fill(o.groundY + SKIRT_LIFT), 2, 2);
      if (!moat) {
        land.skirt = buildTerrainMesh(scene, skirtHf, { segmentsX: 64, segmentsZ: 64, colorFn: tint, region: reach });
      } else {
        // Round the bailey's square, not under it: under it the skirt would
        // lie over the moat's trench. Four strips reaching half a metre under
        // the square's edge, one mesh.
        const e = 0.5;
        const strips = [
          { minX: reach.minX, maxX: e, minZ: reach.minZ, maxZ: reach.maxZ },
          { minX: side - e, maxX: reach.maxX, minZ: reach.minZ, maxZ: reach.maxZ },
          { minX: e, maxX: side - e, minZ: reach.minZ, maxZ: e },
          { minX: e, maxX: side - e, minZ: side - e, maxZ: reach.maxZ },
        ].filter((r) => r.maxX - r.minX > 0.1 && r.maxZ - r.minZ > 0.1)
          .map((region) => buildTerrainMesh(scene, skirtHf, { segmentsX: 24, segmentsZ: 24, colorFn: tint, region }));
        land.skirt = Mesh.MergeMeshes(strips, true, true) ?? strips[0];
      }
      land.skirt.name = 'backdrop:skirt';
      land.built = buildSettlementStructures({
        scene,
        layout,
        doors: payload.doors,
        groundAt,
        settlementType,
        skipLot: (_slot, idx) => idx === o.lotIndex,
        // a flat slab, NOT the served benched ground (benched off: the water
        // at the slab's own grade, C1); a dry ditch's blocks on its dug floor
        floorAt: (x, z) => hf.sample(x, z),
        keepArms: payload.keep_arms,
      });
    });
  } catch (err) {
    abandon(err);
    return;
  }
  const stageOneMs = Math.round(performance.now() - t0);

  // --- stage two, on the next frame: the ground, the dressing, the light ------
  nextFrame(() => {
    const t1 = performance.now();
    const { terrain, skirt, built } = land;
    if (!terrain || !skirt || !built) {
      abandon(new Error('stage one left no land'));
      return;
    }
    try {
      let fieldW = 0;
      let fieldH = 0;
      let dressing: { casters: Mesh[]; receivers: Mesh[] } = { casters: [], receivers: [] };
      collect(() => {
        // The building we stand in is the interior's to draw, and it stands
        // on this ground where its ROOMS stand: their outlines go into the
        // field's footprint channel as the settlement tier's footprints do,
        // so the dark foot of its walls and the worn apron round it are the
        // settlement's own. Not the Keep lot's massing: a block the interior
        // raises no room in would lay a dark slab of "under the building" out
        // on open ground (the king's keep on the bench: its plan masses its
        // east ranges 12 m past its rooms). The footprint also keeps the
        // dressing out of the rooms — a tree in the keep's courtyard is one
        // the player walks through.
        const field = new GroundField(hf.width, hf.height);
        fieldW = field.W;
        fieldH = field.H;
        const bailey = layLandField(field, {
          layout,
          // (a benched castle's ways to its drawn doors, as the settlement tier lays them: PLAN_WILD W5)
          roads: servedBenches(layout)
            ? doorWays(settlementRoads(layout, payload.doors), built.drawnDoors, built.footprints)
            : settlementRoads(layout, payload.doors),
          footprints: built.footprints,
          plazas: built.plazas,
          rural,
          paved: built.landingWays,
        });
        for (const ring of ownFootprint(o.rooms, o.grade, (x, z) => [x - o.offset.x, z - o.offset.z])) {
          field.footPolygon(ring);
          // THE WALLS STAND OUTSIDE THE ROOMS: the storeys stand every outer
          // wall centred on its room's edge (its face WALL_FACE_OUT out), so
          // the worn apron grows with them — no wall's foot on raw grass.
          for (const band of wallBands(ring, WALL_FACE_OUT)) field.footPolygon(band);
        }
        dressing = buildSettlementDressing({
          scene,
          layout,
          doors: payload.doors,
          groundAt,
          field,
          extentX: hf.width,
          extentZ: hf.height,
          rural,
          isCastle: layout.kind === 'castle_grounds' || isEstate(layout),
          hasCoast: layout.has_coast,
          bailey,
          aprons: built.drawnDoors,
        });
        // The same lit windows after dark (+1 draw at night, none by day).
        installWindowGlow(scene, built.winGlowMats);
        const packed = packLandField(field, layout, rural);
        const terrainMat = terrain.material as StandardMaterial;
        applyGroundSurface(scene, terrainMat, field, packed, undefined, [o.offset.x, o.offset.z]);
        // The house's ambient floor lands on the ground as on every building
        // (SettlementTier sets the same).
        terrainMat.ambientColor = Color3.White();
        skirt.material?.dispose();
        skirt.material = terrainMat;
      });
      const draws = meshes.filter((m) => m.isEnabled(false)).length;
      // The settlement tier's shadow lists, as SettlementTier hands them to
      // its map: the builders' silhouettes cast; the ground and what stands
      // on it receive.
      const backdrop = new Backdrop(scene, root, meshes, {
        casters: [...built.casters, ...dressing.casters],
        receivers: [terrain, skirt, ...built.receivers, ...dressing.receivers],
        size: layout.size,
        centre: { x: o.offset.x + layout.size / 2, z: o.offset.z + layout.size / 2 },
      }, moat ? o.slab ?? null : null);
      console.info(
        `[backdrop] ${payload.settlement.name}: ${layout.buildings.length - 1} lots, ${draws} draws, ` +
          `field ${fieldW}x${fieldH}; land and buildings ${stageOneMs} ms, then (a frame later) ground, ` +
          `dressing and light ${Math.round(performance.now() - t1)} ms`,
      );
      done(backdrop);
    } catch (err) {
      abandon(err);
    }
  });
}

// ---------------------------------------------------------------------------
// (PLAN_CT2 T7a = PLAN_WILD W8) THE BAILEY WALKED, ON THE OPEN-COUNTRY GROUND
// ---------------------------------------------------------------------------
// The very composite the walked scene draws (SettlementTier.build): the served heightmap (a lone castle's inside its
// surround; a town castle's = its TOWN's, withTownCastle's castle folded in), stamped and dug as there, the same kit
// and ground field as BuiltGround, the same castleWildLayout / townWildLayout. The interior's frame is the FORT's (a
// town castle is turned into its town: town_castle.place), so the land is resampled into it at 1 m and the kit stands
// under one turned root: wild's ground shades in world space and cannot be turned whole. Cropped to CROP_HALF about
// the keep (the far ring runs on from the crop); the town's lots past it are not built.
const CROP_HALF = 420;

function buildWildBackdrop(
  scene: Scene,
  o: CastleBackdropOpts,
  w: { hf: Heightfield; surround: Surround | null },
  nextFrame: (fn: () => void) => void,
  done: (b: Backdrop | null, err?: unknown) => void,
): void {
  const t0 = performance.now();
  const { payload } = o;
  const layout = payload.layout;
  const dress = (payload as { dress?: SettlementDress }).dress ?? null;
  const settlementType = payload.settlement.type ?? '';
  const rural = isRuralLand(layout, settlementType);
  // (12-02, bug 20261202-220933) a town's or a village's own building stands in its town too, as a town castle's keep
  // does: `town` is the walked scene's "town on wild" (SettlementTier isTownOnWild: anything but castle grounds), `fort`
  // its castle's own works (SettlementTier: layout.town_castle), each test below the walked scene's own
  const town = layout.kind !== 'castle_grounds';
  const fort = !!layout.town_castle;
  const { hf } = w;
  const size = layout.size;
  const [lx, lz] = o.lot;
  const [ax, az] = o.anchor;
  const th = (o.turn * Math.PI) / 180;
  const c = Math.cos(th);
  const s = Math.sin(th);
  const vec = (x: number, z: number): XZ => [c * x - s * z, s * x + c * z];
  const toI = (x: number, z: number): XZ => {
    const [u, v] = vec(x - lx, z - lz);
    return [u + ax, v + az];
  };
  const toS = (x: number, z: number): XZ => {
    const u = x - ax;
    const v = z - az;
    return [c * u + s * v + lx, -s * u + c * v + lz];
  };
  // --- the walked ground, stamped and dug as SettlementTier.build does it ---
  const benched = servedBenches(layout);
  // (as the walked scene's castleGround: the served benches, or a town castle's floored town ground)
  const castleGround = benched || fort;
  const moat = moatShape(layout);
  // (12-02) the stamping and the digging were ~45-56 ms of one frame on the bench: dig() does them a step each, in the
  // order they ran, before stage one; what they leave (the decks, the leats, the crossings, the drop) is read only after
  let deckAt: ReturnType<typeof bridgeDeckAt> = () => null;
  let leats: ReturnType<typeof townLeats> = [];
  let leat: ReturnType<typeof leatShape> = null;
  let crossings: ReturnType<typeof townCrossings> | null = null;
  let dy = 0;
  const groundAt = (x: number, z: number) => {
    const h = hf.sample(x, z);
    const deck = deckAt(x, z) ?? crossings?.deckAt(x, z) ?? null;
    return deck === null ? h : Math.max(h, deck);
  };
  const root = new TransformNode('backdrop:root', scene);
  root.setEnabled(false);
  const kit = new TransformNode('backdrop:kit', scene);
  kit.parent = root;
  kit.rotation.y = -th;
  const [kx, kz] = vec(lx, lz);
  function* dig(): Generator<void, void> {
    ({ deckAt, leats, leat } = yield* digWildGround(layout, payload.doors, hf, o.dugKey));
    crossings = town ? townCrossings(layout, (x, z) => hf.sample(x, z)) : null;
    // the keep's floor in the walked scene (settlementBuildings' castleSlot) stands on the interior's slab; a town
    // house's, on its own stamped pad
    const keepLot = layout.buildings[o.lotIndex]?.name === 'Keep';
    dy = (castleGround && keepLot ? layout.terrace?.z_m ?? groundAt(lx, lz) : groundAt(lx, lz)) - (o.groundY + LIFT);
    kit.position.set(ax - kx, -dy, az - kz);
  }
  // (12-02) the country is built over several frames (below): held out of sight here until the light is on it
  const hold = new TransformNode('backdrop:hold', scene);
  hold.setEnabled(false);
  const meshes: AbstractMesh[] = [];
  const collect = (parent: TransformNode | null, stage: () => void) => {
    const before = new Set(scene.meshes);
    const nodes = parent === hold ? new Set(scene.transformNodes) : null;
    stage();
    for (const m of scene.meshes) {
      if (before.has(m)) continue;
      meshes.push(m);
      m.isPickable = false;
      (m as Mesh).thinInstanceEnablePicking = false;
      if (parent && !m.parent) m.parent = parent;
    }
    if (nodes) for (const t of scene.transformNodes) if (!nodes.has(t) && !t.parent && t !== hold) t.parent = hold;
  };
  const abandon = (err?: unknown) => {
    for (const m of meshes) if (!m.isDisposed()) m.dispose(false, false);
    root.dispose();
    hold.dispose();
    done(null, err);
  };
  const reach = CROP_HALF + 30;
  let built: StructureOutput | null = null;
  /** A builder's steps run one a call, each step's meshes collected as it runs (12-02). */
  function* drain<T>(parent: TransformNode | null, steps: Generator<void, T>): Generator<void, T> {
    for (;;) {
      let r: IteratorResult<void, T> | null = null;
      // (the kit's earlier steps already stand under the disabled root, and a builder's own isEnabled() test - its
      // casters and receivers, measured: the shadows went - must read them as the one-frame build did, enabled: the
      // root is let up for the step alone, and no frame is drawn inside a step)
      const lift = parent === kit;
      if (lift) root.setEnabled(true);
      try {
        collect(parent, () => {
          r = steps.next();
        });
      } finally {
        if (lift) root.setEnabled(false);
      }
      const got = r as IteratorResult<void, T> | null;
      if (got?.done) return got.value;
      yield;
    }
  }
  let stageOneMs = 0;
  // STAGE ONE A LOT A STEP (12-02): it was one frame, 51-120 ms on the bench (510 ms on a session's first backdrop,
  // the kit painting its textures): the kit's textures a step each, then the lots one a step, every mesh under the
  // disabled root as it is made, so nothing half-built shows. An error abandons the build (the pump), as it did here.
  function* stageOne(): Generator<void, void> {
    yield* settlementKitSteps(scene);
    yield* paintGlassSteps();
    natureTileTexture(scene, true);
    yield;
    const out = yield* drain(kit, buildSettlementStructuresSteps({
      scene, layout, doors: payload.doors, groundAt, settlementType, benched: castleGround,
      skipLot: (slot, idx) => idx === o.lotIndex || Math.hypot(slot.x - lx, slot.z - lz) > reach,
      floorAt: (x, z) => hf.sample(x, z), noMoatWater: true, riverBridges: crossings?.bridges,
      leatWorks: leats.flatMap((lt) => lt.works),
      keepArms: payload.keep_arms,
    }));
    yield;
    collect(kit, () => {
      if (town) buildTownWall(scene, layout, groundAt, out);
    });
    built = out;
    // (12-02) a town house's neighbours stand within the room camera's reach on every side: cut out of its sight line
    if (o.cut) {
      const cut = new SightCut(scene, o.cut);
      cut.add(meshes);
      scene.onDisposeObservable.add(() => cut.dispose());
    }
    stageOneMs = Math.round(performance.now() - t0);
  }
  // STAGE TWO A SLICE A FRAME (12-02, "an in-play stall is a bug"): the ground, the dressing and the country were one
  // ~1.2 s frame on the bench (the country's ground fields ~0.6 s of it), and a town's every house now builds it on
  // entry. A generator yielding between its steps (and through wild's own, buildWildSceneSteps), run for SLICE_MS a
  // frame; the root and the country's hold stay disabled until the light is on them, as the two frames did.
  let t1 = 0;
  let sliceAt = 0;
  let frames = 0;
  let longest = 0;
  function* stageTwo(): Generator<void, void> {
    t1 = performance.now();
    const b = built as StructureOutput | null;
    if (!b) {
      abandon(new Error('stage one built nothing'));
      return;
    }
    try {
      let roads = settlementRoads(layout, payload.doors);
      if (benched) roads = doorWays(roads, b.drawnDoors, b.footprints);
      else if (fort) roads = doorWays(roads, b.drawnDoors.filter((d) => d.lot >= layout.town_castle!.first), b.footprints);
      const field = new GroundField(hf.width, hf.height);
      yield;
      const bailey = yield* layLandFieldSteps(field, {
        layout, roads, footprints: b.footprints, plazas: b.plazas, rural, kingsOnWild: true, leats: leats.map((lt) => lt.sh),
        paved: b.landingWays,
      });
      yield;
      if (town) layTownGround(field, layout, b.plazas.length);
      for (const ring of ownFootprint(o.rooms, o.grade, toS)) {
        field.footPolygon(ring);
        for (const band of wallBands(ring, WALL_FACE_OUT)) field.footPolygon(band);
      }
      yield;
      const dressing = yield* drain(kit, buildSettlementDressingSteps({
        scene, layout, doors: payload.doors, groundAt, field, extentX: hf.width, extentZ: hf.height, rural,
        isCastle: layout.kind === 'castle_grounds' || isEstate(layout), hasCoast: layout.has_coast, bailey,
        wet: town ? townWet(layout) : riverWet(dress), wildTrees: town,
      }));
      collect(kit, () => installWindowGlow(scene, b.winGlowMats));
      yield;
      if (!dressing) throw new Error('no dressing');
      const packed = packLandField(field, layout, rural);
      yield;
      const sBuilt0 = builtGroundOf(field, packed, layout, groundAt(size / 2, size / 2), dressing.wildTrees);
      // (E6 review) an estate's hedges and their standards, as the walked scene's (fromSettlement.buildSettlementWild)
      const eh = estateHedges(layout, roads);
      // ((final review #25) and its gate's setts, as the walked scene's: an estate's only, every other view as it was)
      const sBuilt = { ...sBuilt0, trees: [...sBuilt0.trees, ...hedgeTrees(eh.hedges), ...eh.standards], ...(isEstate(layout) ? { pave: paveOf(layout, roads) } : {}) };
      yield;
      // --- the map, its layout and its built ground, in the interior's frame ---
      const map = compositeMap(hf, w.surround);
      const Lw = town
        ? townWildLayout(layout, dress, roads, hf, rural)
        : castleWildLayout(layout, dress, roads, { x0: map.origin[0], x1: map.origin[0] + map.hf.width - 1 });
      // (estates-scene2 review B6) from a keep's window an estate's works are scenery: no mill or dovecote landmark (the
      // walked scene's own; never posed in this frame) and no mill race (dug only in the walked scene)
      const L0 = layout.kind === 'estate' ? { ...Lw, landmark: Lw.ferry_rope ? Lw.landmark : null, water: Lw.water.filter((w) => w.local !== 'race') } : Lw;
      yield;
      const half = CROP_HALF;
      const n = 2 * half + 1;
      const x0 = Math.round(ax) - half;
      const z0 = Math.round(az) - half;
      const [ox, oz] = map.origin;
      const top = map.hf.width - 1;
      const grad = L0.far?.grad ?? [0, 0];
      const data = new Float32Array(n * n);
      const flat = Math.abs(o.turn) < 0.01;
      const [dsx, dsz] = flat ? toS(0, 0) : [0, 0];
      for (let j = 0; j < n; j++) {
        if (j && !(j & 127)) yield;
        for (let i = 0; i < n; i++) {
          const [sx, sz] = flat ? [x0 + i + dsx, z0 + j + dsz] : toS(x0 + i, z0 + j);
          // past the walked map the region's own fall carries on (as wild's far ring does, terrain.ts)
          const cx = Math.min(top, Math.max(0, sx - ox));
          const cz = Math.min(top, Math.max(0, sz - oz));
          data[j * n + i] = map.hf.sample(cx, cz) + grad[0] * (sx - ox - cx) + grad[1] * (sz - oz - cz) - dy;
        }
      }
      // THE KEEP'S OWN FLOOR. Its rooms are hollow, so the land under them (and under the foot of its walls) is the
      // interior's slab, as the old ground was: a hill left standing in the walked ground's footprint (the walked
      // keep is solid and hides it) would rise through the hall's floor and the courts.
      const g = WALL_FACE_OUT + 0.5;
      for (const ring of ownFootprint(o.rooms, o.grade, (x, z) => [x, z])) {
        const xs = ring.map((p) => p[0]);
        const zs = ring.map((p) => p[1]);
        for (let j = Math.max(0, Math.floor(Math.min(...zs) - g) - z0); j <= Math.min(n - 1, Math.ceil(Math.max(...zs) + g) - z0); j++) {
          for (let i = Math.max(0, Math.floor(Math.min(...xs) - g) - x0); i <= Math.min(n - 1, Math.ceil(Math.max(...xs) + g) - x0); i++) {
            if (inRing(x0 + i, z0 + j, ring) || distToRing(x0 + i, z0 + j, ring) <= g) data[j * n + i] = o.groundY - 0.02;
          }
        }
      }
      yield;
      const L = turnLayout(L0, toI, vec, dy, [ax, az], half);
      yield;
      const builtI = yield* turnBuilt(sBuilt, toI, toS, dy, [ax, az], half, flat);
      yield;
      const dk = worldDateKey();
      const view: WildScene | null = yield* drain(hold, buildWildSceneSteps(scene, {
        terrain: new Heightfield(data, n, n), terrainOrigin: [x0, z0], terrainCell: 1, layout: L,
        season: { month: dk && /^\d{4}-(\d{2})/.test(dk) ? Number(dk.slice(5, 7)) : 6, snow: sceneSnow(scene).cover },
        quality: resolvedGraphics(),
        // (wild reads no light of its host's: its ground and trees take the sky by setSky)
        sun: null as unknown as DirectionalLight,
        shadows: null,
        built: builtI,
      }));
      // (out of the hold, unparented: a parented mesh loses infiniteDistance, and the sky dome stood at the origin, cut
      // by the far plane)
      for (const c of hold.getChildren()) (c as TransformNode).parent = null;
      hold.dispose();
      const v = view as WildScene | null;
      if (moat && !moat.dry && v) {
        const lvl = moatLevel(moat, castleGround, groundAt(lx, lz));
        collect(kit, () => {
          const wm = buildMoatWater(scene, moat, lvl, [1, 0], v.stillWater(lvl - dy));
          if (wm) b.receivers.push(wm);
          if (leat) buildMoatWater(scene, leat, lvl, [1, 0], v.stillWater(lvl - dy));
          for (const lt of leats) {
            buildMoatWater(scene, lt.sh, lvl, [1, 0], v.stillWater(lvl - dy), {
              levelAt: (x, z) => lt.levelAt(x, z) - 0.015,
              clip: (x, z) => moatSdf(moat, x, z) > -(MOAT.lip + 0.2) || lt.atWater(x, z, 0.3),
            });
          }
        });
      }
      const backdrop = new Backdrop(scene, root, meshes, {
        casters: [...b.casters, ...dressing.casters, ...(v?.shadowCasters() ?? [])],
        receivers: [...(v?.groundMeshes ?? []), ...b.receivers, ...dressing.receivers],
        size: Math.min(2 * half, 360),
        centre: { x: ax, z: az },
        view: v,
        hideSlab: true,
      }, o.slab ?? null);
      atmosphereOf(scene)?.setOutdoors(2 * half);
      console.info(
        `[backdrop] ${payload.settlement.name} on wild (${town ? 'its town' : 'its grounds'}, turned ${o.turn.toFixed(1)} deg, ` +
          `dy ${dy.toFixed(2)} m, crop ${n} m): ${meshes.filter((m) => !m.isDisposed() && m.isEnabled(false)).length} meshes; ` +
          `ground dug and kit ${stageOneMs} ms, then ground, dressing and country ${Math.round(performance.now() - t1)} ms; ${frames} frames in ` +
          `all, the longest ${Math.round(Math.max(longest, performance.now() - sliceAt))} ms`,
      );
      done(backdrop);
    } catch (err) {
      abandon(err);
    }
  }
  function* stages(): Generator<void, void> {
    yield* dig();
    yield;
    yield* stageOne();
    yield;
    yield* stageTwo();
  }
  const two = stages();
  // (a scene disposed mid-build — the player walked straight back out — never runs another slice: nextFrame drops the
  // call, the generator is never resumed, and what it made goes with the scene)
  let prevAt = 0;
  const pump = () => {
    const now = performance.now();
    const budget = prevAt && now - prevAt > 80 ? SLICE_MS_SLOW : SLICE_MS;
    prevAt = now;
    // (the first slice's frame carries the set-up above too: counted from t0)
    sliceAt = frames++ ? now : t0;
    try {
      for (;;) {
        if (two.next().done) return;
        if (performance.now() - sliceAt >= budget) break;
      }
    } catch (err) {
      abandon(err);
      return;
    }
    longest = Math.max(longest, performance.now() - sliceAt);
    nextFrame(pump);
  };
  // (the first slice in this frame, as the digging and stage one were)
  pump();
}

/** How long a backdrop on wild may build in one frame before it waits for the next. */
const SLICE_MS = 30;
const SLICE_MS_SLOW = 48;

/** A WildLayout carried into the interior's frame: every point turned, every level let down by `dy`. */
function turnLayout(L: WildLayout, toI: (x: number, z: number) => XZ, vec: (x: number, z: number) => XZ, dy: number, at: XZ, half: number): WildLayout {
  const P = (p: XZ): XZ => toI(p[0], p[1]);
  const bearing = (deg: number): number => {
    const r = (deg * Math.PI) / 180;
    const [x, z] = vec(Math.sin(r), -Math.cos(r));
    return ((Math.atan2(x, -z) * 180) / Math.PI + 360) % 360;
  };
  return {
    ...L,
    center: at,
    // (the bailey near at 1 m, the land beyond coarser: the walked heart reaches the whole town)
    heart: Math.min(L.heart, 180, half),
    sea_level: L.sea_level === null ? null : L.sea_level - dy,
    roads: L.roads.map((r) => ({ ...r, pts: r.pts.map(P) })),
    paths: L.paths.map((p) => ({ ...p, pts: p.pts.map(P) })),
    water: L.water.map((wa) => ({
      ...wa, level: wa.level - dy, poly: wa.poly?.map(P) ?? null, line: wa.line?.map(P) ?? null,
      flow: wa.flow ? vec(wa.flow[0], wa.flow[1]) : null, fords: wa.fords?.map(P), levels: wa.levels?.map((l) => l - dy),
      // (final review #25) a flowing moat's mouths turned with the water (its bank kept off them, water.ts)
      mouths: wa.mouths?.map((m) => { const [x, z] = toI(m.x, m.z); return { ...m, x, z }; }),
    })),
    cliff: L.cliff?.map(P) ?? null,
    stands: L.stands.map((st) => { const [x, z] = toI(st.x, st.z); return { ...st, x, z }; }),
    rocks: L.rocks.map((r) => { const [x, z] = toI(r.x, r.z); return { ...r, x, z }; }),
    silhouettes: L.silhouettes.map((si) => ({ ...si, bearing_deg: bearing(si.bearing_deg) })),
    far: L.far ? { ...L.far, y0: L.far.y0 - dy, grad: vec(L.far.grad[0], L.far.grad[1]) } : undefined,
    snow_line: typeof L.snow_line === 'number' ? L.snow_line - dy : L.snow_line,
  };
}

/** Field U and the rest of the built ground resampled into the interior's frame (nearest texel: A is a kind). */
/** (12-02) a generator: its field resampled a band of rows a step (stage two's slices). */
export function* turnBuilt(B: BuiltGround, toI: (x: number, z: number) => XZ, toS: (x: number, z: number) => XZ, dy: number, at: XZ, half: number, flat = false): Generator<void, BuiltGround> {
  const f = B.field;
  const srcTexel = f.span / f.n;
  const rawN = Math.ceil((2 * half) / srcTexel);
  const n = Math.min(1024, Math.max(1, rawN));
  const span = rawN > 1024 ? 2 * half : rawN * srcTexel;
  const texel = span / n;
  const x0 = at[0] - span / 2;
  const z0 = at[1] - span / 2;
  const data = new Uint8Array(n * n * 4);
  const [dsx, dsz] = flat ? toS(0, 0) : [0, 0];
  for (let w = 0; w < n; w++) {
    if (w && !(w & 127)) yield;
    const zSample = z0 + (w + 0.5) * texel;
    for (let q = 0; q < n; q++) {
      const xSample = x0 + (q + 0.5) * texel;
      const [sx, sz] = flat ? [xSample + dsx, zSample + dsz] : toS(xSample, zSample);
      const c = Math.floor(((sx - f.x0) / f.span) * f.n);
      const r = Math.floor(((sz - f.z0) / f.span) * f.n);
      if (c < 0 || r < 0 || c >= f.n || r >= f.n) continue;
      const k = (r * f.n + c) * 4;
      const di = (w * n + q) * 4;
      data[di] = f.data[k]; data[di + 1] = f.data[k + 1]; data[di + 2] = f.data[k + 2]; data[di + 3] = f.data[k + 3];
    }
  }
  const e = B.extent;
  const corners = [toI(e.x0, e.z0), toI(e.x1, e.z0), toI(e.x0, e.z1), toI(e.x1, e.z1)];
  const inCrop = (x: number, z: number) => Math.abs(x - at[0]) < half && Math.abs(z - at[1]) < half;
  return {
    field: { data, n, x0, z0, span },
    keepOut: (x, z) => {
      const [sx, sz] = toS(x, z);
      return B.keepOut(sx, sz);
    },
    extent: {
      x0: Math.min(...corners.map((p) => p[0])), z0: Math.min(...corners.map((p) => p[1])),
      x1: Math.max(...corners.map((p) => p[0])), z1: Math.max(...corners.map((p) => p[1])),
    },
    trees: B.trees.map((t) => { const [x, z] = toI(t.x, t.z); return { ...t, x, z }; }).filter((t) => inCrop(t.x, t.z)),
    datumY: B.datumY - dy,
    // ((final review #25) the setts' disc and their courses' way turned with it)
    pave: B.pave ? ((p) => {
      const [x, z] = toI(p[0], p[1]);
      const [tx, tz] = toI(p[0] + p[3], p[1] + p[4]);
      return [x, z, p[2], tx - x, tz - z] as [number, number, number, number, number];
    })(B.pave) : B.pave,
    // (PLAN_ESTATES E6) an estate's ploughland seen from the keep: each field and its strips' bearing turned with it
    fields: B.fields?.map((fl) => {
      const r = (fl.deg * Math.PI) / 180;
      const [ax, az] = toI(0, 0);
      const [bx, bz] = toI(Math.sin(r), -Math.cos(r));
      return { poly: fl.poly.map(([x, z]) => toI(x, z)), deg: (Math.atan2(bx - ax, az - bz) * 180) / Math.PI };
    }),
  };
}

/**
 * Where the building we stand in meets the ground, in the LAYOUT frame: the
 * rings of its grade-level rooms, and of any room above grade that stands on
 * none of them (a wall walk, which the interior carries down to the ground in
 * masonry). Rooms below grade are inside the earth, not on it.
 */
function ownFootprint(
  rooms: BuildingRoom[],
  grade: number,
  toS: (x: number, z: number) => XZ,
): [number, number][][] {
  const toLayout = (r: BuildingRoom) => ringOf(r).map(([x, z]): [number, number] => toS(x, z));
  const ground = rooms.filter((r) => r.z_level === grade).map(toLayout).filter((g) => g.length >= 3);
  const out = [...ground];
  for (const r of rooms) {
    if (r.z_level <= grade) continue;
    const ring = toLayout(r);
    if (ring.length < 3) continue;
    let cx = 0;
    let cz = 0;
    for (const [x, z] of ring) {
      cx += x;
      cz += z;
    }
    cx /= ring.length;
    cz /= ring.length;
    if (!ground.some((g) => inRing(cx, cz, g))) out.push(ring);
  }
  return out;
}

/** How far a tall castle's outer wall stands outside its room's edge
 *  (render/castleDress.ts CASTLE_WALL, centred on the edge; backend
 *  db/keep_dims.py OUTER_FACE). The apron grows by the whole of it
 *  everywhere: a court wall's or a turret's lesser growth lands on the court,
 *  or is covered by the outer face's, which is footprint already. */
const WALL_FACE_OUT = wallFaceOut(CASTLE_WALL.outer);

/**
 * The ground a ring's walls stand on outside it: a band `g` deep along every
 * edge, out from it, and the square at every convex corner (the storeys fill
 * that notch too) — the ring grown by `g` as quads the field lays one by one.
 */
function wallBands(ring: [number, number][], g: number): [number, number][][] {
  const n = ring.length;
  if (n < 3) return [];
  let area = 0;
  for (let i = 0; i < n; i++) {
    const [ax, az] = ring[i];
    const [bx, bz] = ring[(i + 1) % n];
    area += ax * bz - bx * az;
  }
  const ccw = area > 0;
  const normal = (i: number): [number, number] => {
    const [ax, az] = ring[i];
    const [bx, bz] = ring[(i + 1) % n];
    const l = Math.hypot(bx - ax, bz - az) || 1;
    // outward: the right-hand normal of a counter-clockwise ring
    return ccw ? [(bz - az) / l, -(bx - ax) / l] : [-(bz - az) / l, (bx - ax) / l];
  };
  const out: [number, number][][] = [];
  for (let i = 0; i < n; i++) {
    const [ax, az] = ring[i];
    const [bx, bz] = ring[(i + 1) % n];
    if (Math.hypot(bx - ax, bz - az) < 1e-6) continue;
    const [nx, nz] = normal(i);
    out.push([[ax, az], [bx, bz], [bx + nx * g, bz + nz * g], [ax + nx * g, az + nz * g]]);
    // the corner at b, between this edge's band and the next one's, where
    // the ring turns outward-convex (its turn has the ring's own sense)
    const [mx, mz] = normal((i + 1) % n);
    const [cx, cz] = ring[(i + 2) % n];
    const turn = (bx - ax) * (cz - bz) - (bz - az) * (cx - bx);
    if (nx * mx + nz * mz < 0.9999 && (ccw ? turn > 0 : turn < 0)) {
      out.push([[bx, bz], [bx + nx * g, bz + nz * g], [bx + (nx + mx) * g, bz + (nz + mz) * g], [bx + mx * g, bz + mz * g]]);
    }
  }
  return out;
}

// ---------------------------------------------------------------------------
// Which lot, and where: the frame, derived and checked
// ---------------------------------------------------------------------------

const inRing = (px: number, pz: number, ring: [number, number][]): boolean => {
  let inside = false;
  for (let k = 0, j = ring.length - 1; k < ring.length; j = k++) {
    const [ax, az] = ring[j];
    const [bx, bz] = ring[k];
    if (az > pz !== bz > pz && px < ax + ((pz - az) * (bx - ax)) / (bz - az || 1e-12)) inside = !inside;
  }
  return inside;
};

const ringOf = (r: BuildingRoom): [number, number][] => {
  const ring = r.polygon?.[0] ?? [];
  if (ring.length > 1) {
    const [fx, fy] = ring[0];
    const [lx, ly] = ring[ring.length - 1];
    if (Math.abs(fx - lx) < 1e-6 && Math.abs(fy - ly) < 1e-6) return ring.slice(0, -1);
  }
  return ring;
};

const distToRing = (px: number, pz: number, ring: [number, number][]): number => {
  let best = Infinity;
  for (let i = 0; i < ring.length; i++) {
    const [ax, az] = ring[i];
    const [bx, bz] = ring[(i + 1) % ring.length];
    const vx = bx - ax;
    const vz = bz - az;
    const l2 = vx * vx + vz * vz || 1;
    const t = Math.max(0, Math.min(1, ((px - ax) * vx + (pz - az) * vz) / l2));
    best = Math.min(best, Math.hypot(px - (ax + vx * t), pz - (az + vz * t)));
  }
  return best;
};

/**
 * Does this building stand in castle grounds, and if so where does the
 * grounds' layout lie in its frame? Null — lay the stand-in — when the
 * parent is not castle grounds, the building is not one of its lots, or the
 * frames are turned against each other.
 *
 * Logs the proof for every castle it opens: the lot's anchor and angle
 * against the building's, the plan's entrance carried into the interior
 * frame against its entrance room's wall (0 m when the frames agree), and
 * the gatehouse's bearing from the keep against the entrance's.
 */
export function resolveCastleBackdrop(
  b: BuildingPayload,
  sp: SettlementPayload,
  frame: BackdropFrame,
): CastleBackdropOpts | null {
  const layout = sp.layout;
  // (T7a) a town's castle (withTownCastle folded it in) stands in its town: on wild only, the walked town ground
  const wild = frame.wild ?? null;
  const keep = (b.building.blob as { castle_plan_version?: unknown } | null)?.castle_plan_version !== undefined;
  // (12-02) a town's or a village's own building likewise stands in its town, on wild only
  if (layout.kind !== 'castle_grounds' && !(wild && (layout.town_castle || !keep))) return null;
  let lotIndex = layout.buildings.findIndex((l) => l.structure_id === b.building.id);
  if (lotIndex < 0 && sp.doors[b.building.id] === undefined) {
    // A keep raised by the POI path may not be linked to its lot by id; it
    // is still the Keep.
    if (keep) lotIndex = layout.buildings.findIndex((l) => l.name === 'Keep' && (!layout.town_castle || !!l.fort_lot));
  }
  if (lotIndex < 0) {
    console.warn(`[backdrop] ${b.building.name}: not a lot of ${sp.settlement.name}; the stand-in grounds instead`);
    return null;
  }
  const lot = layout.buildings[lotIndex];
  if (lot.name !== 'Keep' && (layout.kind === 'castle_grounds' || !!lot.fort_lot)) {
    // A castle's own works stand in the keep's lee and hug the curtain: keeps only there (InteriorTier's note).
    console.warn(`[backdrop] ${b.building.name}: lot ${lotIndex} is a ${lot.name}, not the Keep; the stand-in grounds instead`);
    return null;
  }
  // (12-02) a town house's rooms were laid at its blob's angle (poi_generator: rotate, then translate by local_x/y);
  // the served massing_angle is a keep's alone (0.0 on every other building)
  const blobAngle = Number((b.building.blob as { angle?: unknown } | null)?.angle ?? 0);
  const turned = (keep ? b.building.massing_angle ?? blobAngle : blobAngle) - (lot.angle ?? 0);
  const angle = ((((turned + 180) % 360) + 360) % 360) - 180;
  const offset = { x: b.building.local_x - lot.x, z: b.building.local_y - lot.z };
  const proof: Record<string, unknown> = {
    lot: [lot.x, lot.z, lot.angle ?? 0],
    building: [b.building.local_x, b.building.local_y, b.building.massing_angle ?? 0],
    offset: [+offset.x.toFixed(4), +offset.z.toFixed(4), +angle.toFixed(4)],
  };
  // The plan's entrance (lot-local plan frame) is where the entrance room
  // meets the outside of the rooms: carried into the interior frame it must
  // lie ON that room's wall.
  const rooms = new Map(b.rooms.map((r) => [r.id, r]));
  const entRings = b.entrances.map((e) => rooms.get(e.room)).filter((r): r is BuildingRoom => !!r).map(ringOf);
  const ent = (lot as LayoutBuilding & { entrance?: [number, number] }).entrance;
  const th = ((lot.angle ?? 0) * Math.PI) / 180;
  // interior = R(angle) (layout - lot) + anchor: a lone castle's frames agree (angle 0); a town's castle is turned in
  const ca = Math.cos((angle * Math.PI) / 180);
  const sa = Math.sin((angle * Math.PI) / 180);
  const toInterior = (lx: number, lz: number): [number, number] => [
    ca * (lx - lot.x) - sa * (lz - lot.z) + b.building.local_x,
    sa * (lx - lot.x) + ca * (lz - lot.z) + b.building.local_y,
  ];
  if (ent && entRings.length) {
    const [ex, ez] = toInterior(
      lot.x + ent[0] * Math.cos(th) - ent[1] * Math.sin(th),
      lot.z + ent[0] * Math.sin(th) + ent[1] * Math.cos(th),
    );
    proof.entrance = [+ex.toFixed(3), +ez.toFixed(3)];
    proof.entranceToRoomWall = +Math.min(...entRings.map((r) => distToRing(ex, ez, r))).toFixed(4);
  }
  const door = sp.doors[b.building.id] ?? sp.doors[`lot:${lotIndex}`];
  if (door && entRings.length) {
    const [dx, dz] = toInterior(door[0], door[1]);
    proof.door = [+dx.toFixed(3), +dz.toFixed(3)];
    proof.doorToEntranceRoom = +Math.min(...entRings.map((r) => distToRing(dx, dz, r))).toFixed(3);
  }
  // The gatehouse stands on the line out of the door: the bearing from the
  // building's anchor to the gate, against the bearing to the entrance.
  const gate = layout.buildings.find((l) => l.shape === 'gate' && (!layout.town_castle || !!l.fort_lot));
  if (gate && entRings.length) {
    const [gx, gz] = toInterior(gate.x, gate.z);
    const cx = b.building.local_x;
    const cz = b.building.local_y;
    let sx = 0;
    let sz = 0;
    let n = 0;
    for (const r of entRings) for (const [x, z] of r) { sx += x; sz += z; n++; }
    const deg = (a: number) => (a * 180) / Math.PI;
    const gb = deg(Math.atan2(gx - cx, gz - cz));
    const eb = deg(Math.atan2(sx / n - cx, sz / n - cz));
    proof.gate = [+gx.toFixed(2), +gz.toFixed(2)];
    proof.gateBearing = +gb.toFixed(1);
    proof.entranceBearing = +eb.toFixed(1);
    proof.bearingApart = +Math.abs(((gb - eb + 540) % 360) - 180).toFixed(1);
  }
  console.info(`[backdrop] frame ${b.building.name} in ${sp.settlement.name}: ${JSON.stringify(proof)}`);
  if (!wild && Math.abs(turned) > 0.01) {
    console.warn(`[backdrop] ${b.building.name}: turned ${angle.toFixed(2)} deg against its lot; the stand-in grounds instead`);
    return null;
  }
  return {
    payload: sp, lotIndex, groundY: frame.groundY, offset, rooms: frame.rooms, grade: frame.grade, reach: frame.reach,
    slab: frame.slab ?? null, turn: angle, lot: [lot.x, lot.z], anchor: [b.building.local_x, b.building.local_y], wild,
    cut: keep ? undefined : cutRadius(frame.rooms), dugKey: frame.dugKey,
  };
}

/** The sight cut's radius for a town house: its rooms' half-span over their narrow side and a metre (the room on
 *  show, a flush neighbour beside it barely touched), within 3.5-10 m. */
function cutRadius(rooms: BuildingRoom[]): number {
  let [x0, x1, z0, z1] = [Infinity, -Infinity, Infinity, -Infinity];
  for (const r of rooms) {
    for (const [x, z] of ringOf(r)) {
      x0 = Math.min(x0, x);
      x1 = Math.max(x1, x);
      z0 = Math.min(z0, z);
      z1 = Math.max(z1, z);
    }
  }
  const half = Number.isFinite(x0) ? Math.min(x1 - x0, z1 - z0) / 2 + 1 : 5;
  return Math.min(10, Math.max(3.5, half));
}

type BackdropFrame = {
  groundY: number; grade: number; rooms: BuildingRoom[]; reach: CastleBackdropOpts['reach']; slab?: Mesh | null;
  wild?: CastleBackdropOpts['wild']; dugKey?: string;
};

export type DugCache = {
  hf: Float32Array;
  deckAt: ReturnType<typeof bridgeDeckAt>;
  level: number;
  leats: ReturnType<typeof townLeats>;
  leat: ReturnType<typeof leatShape>;
};

/** RAM-only LRU (size 2, newest first) of the decoded backdrop data; see loadCastleBackdrop. */
const backdropData: { key: string; sp: SettlementPayload; wild: CastleBackdropOpts['wild']; dug?: DugCache }[] = [];

export function copyDug(key: string, into: Float32Array): Omit<DugCache, 'hf'> | null {
  const hit = backdropData.find((e) => e.key === key);
  if (!hit?.dug || hit.dug.hf.length !== into.length) return null;
  into.set(hit.dug.hf);
  const { deckAt, level, leats, leat } = hit.dug;
  return { deckAt, level, leats: leats.slice(), leat };
}

export function setDug(key: string, dug?: DugCache): void {
  let hit = backdropData.find((e) => e.key === key);
  if (!hit) { hit = { key, sp: {} as SettlementPayload, wild: null }; backdropData.unshift(hit); backdropData.length = Math.min(backdropData.length, 2); }
  hit.dug = dug ? { ...dug, hf: dug.hf.slice(), leats: dug.leats.slice() } : undefined;
}

export function* digWildGround(
  layout: SettlementPayload['layout'],
  doors: SettlementPayload['doors'],
  hf: Heightfield,
  dugKey?: string,
): Generator<void, Omit<DugCache, 'hf'>> {
  const hit = dugKey ? backdropData.find((e) => e.key === dugKey) : undefined;
  const cached = dugKey ? copyDug(dugKey, hf.data) : null;
  if (cached) return cached;
  const town = layout.kind !== 'castle_grounds';
  const fort = !!layout.town_castle;
  const benched = servedBenches(layout);
  const castleGround = benched || fort;
  const moat = moatShape(layout);
  // (E6 review: an estate is never stamped, as the walked scene: SettlementTier)
  if (!benched && !isEstate(layout)) {
    const onCastle = inTownCastle(layout);
    stampSettlement(hf, layout.buildings.filter((b) => !b.fort_lot), settlementRoads(layout, doors)
      .filter((r) => !(town && isCrossing(r.type)) && !onCastle((r.x1 + r.x2) / 2, (r.z1 + r.z2) / 2)), roadWidth);
    yield;
  }
  const deckAt = bridgeDeckAt(moat, hf.sample(layout.size / 2, layout.size / 2), castleGround ? (x, z) => hf.sample(x, z) : undefined);
  const level = moat && castleGround ? moatLevel(moat, true, NaN) : NaN;
  carveMoat(hf, moat, [0, 0], Number.isFinite(level) ? level : undefined, fort || moat?.moat.dig_max !== undefined);
  yield;
  // (C1, as the walked scene: SettlementTier) a town castle's fed moat: its feed and overflow dug at their levels, the
  // street left over each culvert; an older record's one span otherwise
  const leats = fort && moat && !moat.dry ? townLeats(layout, (x, z) => hf.sample(x, z)) : [];
  for (const lt of leats) {
    yield;
    carveLeat(hf, lt.sh, lt.levelAt, (x, z) => {
      const { t: tt, d } = lt.along(x, z);
      if (d < lt.sh.half + LEAT.towpath + 0.5 && lt.gaps.some((g) => Math.abs(tt - g.t) < g.half)) return null;
      const ms = moatSdf(moat!, x, z);
      if (ms > 0 || lt.atWater(x, z)) return null;
      return lt.fill ? Math.max(0, Math.min(1, (-ms - MOAT.lip - 0.5) / 2)) : 0;
    });
  }
  const leat = fort && !leats.length ? leatShape(layout) : null;
  carveMoat(hf, leat, [0, 0], Number.isFinite(level) ? level : undefined);
  yield;
  if (hit) hit.dug = { hf: hf.data.slice(), deckAt, level, leats: leats.slice(), leat };
  return { deckAt, level, leats, leat };
}
/** The fetches out now, by key: a build's load waits on a fetch-ahead (prefetchCastleBackdrop) rather than ask twice. */
const backdropAsked = new Map<string, Promise<unknown>>();
type BackdropApi = { settlement(id: string): Promise<SettlementPayload>; binary(path: string): Promise<ArrayBuffer> };

/** The place whose grounds stand behind this building: a keep raised from its castle plan (the blob's
 *  `castle_plan_version`) has its fort's, or its TOWN's (T4b); (12-02, bug 20261202-220933) a town's or a village's
 *  own building its town's — its parent a settlement (no `type`), never a castle's bailey work (`fort_id`; a lone
 *  castle's are refused by resolveCastleBackdrop), never a wild scene. Null for a camp and everything else (a county
 *  inn, a toll house, a lone POI keep the stand-in). */
export function castleBackdropParentOf(b: BuildingPayload): string | null {
  const blob = b.building.blob as { castle_plan_version?: unknown; camp?: boolean } | null;
  if (blob?.camp) return null;
  if (blob?.castle_plan_version !== undefined) return b.parent?.id ?? null;
  return b.parent && !b.parent.type && !b.parent.fort_id && !b.scene ? b.parent.id : null;
}

/**
 * Fetch a keep's backdrop data AHEAD of its scene (bug inbox 11-23: "can that not load in the background before
 * switching to that slide? We know the transition is coming!"): the grounds payload and the ground walked, into the
 * cache loadCastleBackdrop reads, and the ground tiles painted in their worker. The intro asks it for the next
 * slide's keep while this one is read. What only a scene can hold (the meshes) is still built in the scene.
 */
export function prefetchCastleBackdrop(api: BackdropApi, b: BuildingPayload): void {
  const parentId = castleBackdropParentOf(b);
  if (!parentId) return;
  void prewarmSettlementTextures().catch(() => undefined);
  const key = backdropKey(parentId);
  adoptUndated(parentId, key);
  if (!backdropAsked.has(key) && !backdropData.some((e) => e.key === key)) {
    fetchBackdropData(api, parentId, key).catch(() => undefined); // a failure is asked again by the build
  }
}

// (perf-loading P5 v2) Re-entering the same building reuses the decoded CPU data. A world switch reloads the
// page (reloadInto), so this module state dies with the old world; the world date is in the key so a payload
// never outlives the day it was fetched on. No GPU object is kept here: meshes/materials stay per Scene.
const backdropKey = (parentId: string): string =>
  `${parentId}|${worldDateKey() ?? ''}|${location.search.includes('ground=old')}`;

/** A prefetch made before the world clock was set (a new game: the HUD sets it after three requests) cached
 *  under an EMPTY date slot. For the same parent and ground flag, such an entry (cached or still out) is this
 *  key's own: re-keyed under it. An entry with a different non-empty date is never adopted. */
function adoptUndated(parentId: string, key: string): void {
  const [, date, ground] = key.split('|');
  if (!date) return;
  const old = `${parentId}||${ground}`;
  const e = backdropData.find((x) => x.key === old);
  if (e) e.key = key;
  const p = backdropAsked.get(old);
  if (p && !backdropAsked.has(key)) backdropAsked.set(key, p);
}

/**
 * (PLAN_CT2 T7a) The keep's parent's payload — a lone castle's grounds, or its TOWN's with the castle folded in
 * (withTownCastle: a town castle's keep has the town for its parent, T4b) — and, unless `?ground=old`, the ground
 * walked there (its heightmap; a lone castle's surround), resolved. No heightmap: the old flat backdrop, as ever.
 */
export async function loadCastleBackdrop(
  api: BackdropApi,
  b: BuildingPayload,
  parentId: string,
  frame: BackdropFrame,
): Promise<CastleBackdropOpts | null> {
  const key = backdropKey(parentId);
  adoptUndated(parentId, key);
  await backdropAsked.get(key)?.catch(() => undefined); // a fetch-ahead still out: read what it leaves in the cache
  adoptUndated(parentId, key); // ...which an undated fetch-ahead filed under the empty date
  const hit = backdropData.find((e) => e.key === key);
  if (hit) {
    backdropData.splice(backdropData.indexOf(hit), 1);
    backdropData.unshift(hit);
    // FRESH COPIES every time: buildWildBackdrop stamps pads and roads (and digs) straight into the heightfield
    // it is handed ("stamped and dug as SettlementTier.build does it"), so handing it the cached arrays would
    // stamp an already-stamped ground again on every re-entry (review 11-22).
    const copy = pristineCopy(hit);
    await (copy.wild ? prewarmSettlementTextures() : prewarmKeepTextures(false)).catch(() => undefined); // (off the main thread; buildWildBackdrop then finds the tiles cached)
    return resolveCastleBackdrop(b, copy.sp, { ...frame, wild: copy.wild, dugKey: key });
  }
  const { sp, wild } = await fetchBackdropData(api, parentId, key);
  return resolveCastleBackdrop(b, sp, { ...frame, wild, dugKey: key });
}

/** Fetch and decode one keep's backdrop data (a complete fetch is cached, pristine), the ground tiles painted
 *  beside it; listed in `backdropAsked` while it is out. */
function fetchBackdropData(api: BackdropApi, parentId: string, key: string) {
  const p = fetchBackdropUncached(api, parentId, key);
  backdropAsked.set(key, p);
  void p.then(() => undefined, () => undefined).then(() => {
    if (backdropAsked.get(key) === p) backdropAsked.delete(key);
  });
  return p;
}

async function fetchBackdropUncached(api: BackdropApi, parentId: string, key: string) {
  const sp = await api.settlement(parentId);
  withTownCastle(sp);
  // the ground, kit and glass textures hydrate/paint off-thread while the heightmaps fetch
  const tiles = prewarmSettlementTextures();
  tiles.catch(() => undefined); // may go unawaited when the ground ends up not wild
  let wild: CastleBackdropOpts['wild'] = null;
  let complete = true; // a failed ground fetch is never memoised: the next entry tries again
  const t = sp.terrain;
  if (t && new URLSearchParams(location.search).get('ground') !== 'old') {
    try {
      const hf = new Heightfield(new Float32Array(await api.binary(t.heightmap_url)), t.side, t.side);
      const sr = (sp as { dress?: SettlementDress }).dress?.surround;
      let surround: Surround | null = null;
      if (sp.layout.kind === 'castle_grounds' && sr) {
        try {
          surround = { data: new Float32Array(await api.binary(sr.url)), side: sr.side, cell: sr.cell, origin: sr.origin };
        } catch (err) {
          console.warn('[backdrop] no surround: the square alone', err);
          complete = false;
        }
      }
      wild = { hf, surround };
    } catch (err) {
      console.warn('[backdrop] no ground walked: the old ground instead', err);
      complete = false;
    }
  }
  if (complete) {
    // the cache keeps a PRISTINE copy (taken now, before this visit's build stamps the live arrays)
    backdropData.unshift(pristineCopy({ key, sp, wild }));
    backdropData.length = Math.min(backdropData.length, 2);
  }
  if (wild) await tiles;
  return { sp, wild };
}

/** A deep copy of one cached entry: the payload (structuredClone) and new Float32Arrays for the ground. */
function pristineCopy(e: { key: string; sp: SettlementPayload; wild: CastleBackdropOpts['wild'] }) {
  const w = e.wild;
  return {
    key: e.key,
    sp: structuredClone(e.sp),
    wild: w
      ? {
          hf: new Heightfield(w.hf.data.slice(), w.hf.width, w.hf.height),
          surround: w.surround ? { ...w.surround, data: w.surround.data.slice(), origin: [...w.surround.origin] as [number, number] } : null,
        }
      : null,
  };
}

/**
 * The castle's grounds as the interior's backdrop, returned at once as a
 * `Grounds` so the tier's calls need no second path. `load` fetches and
 * resolves the backdrop's options (null: this is not castle grounds after
 * all) — called only once the room stands ready and has drawn; the build
 * follows a frame later, in two frames; and `fallback` lays the stand-in when
 * there is nothing to build or the fetch failed.
 */
export function installCastleBackdrop(
  scene: Scene,
  load: () => Promise<CastleBackdropOpts | null>,
  fallback: () => Grounds | null,
): Grounds & { settled: Promise<void> } {
  let inner: Grounds | null = null;
  let last: AtmosState | null = null;
  let snow = 0;
  let enabled = true;
  let disposed = false;
  // SETTLED (bug inbox 11-23): what stands here is built — the backdrop, or the stand-in in its place — and the
  // frames flow again (three in a row under 50 ms): its first draws compile their shaders, a ~0.6 s stall on the
  // bench that two frames did not outlast. At once on dispose. The intro's lens waits on it (bounded there).
  let settle: () => void = () => undefined;
  const settled = new Promise<void>((r) => {
    settle = r;
  });
  let steady: ReturnType<typeof scene.onAfterRenderObservable.add> = null;
  const stopSteady = () => {
    if (steady) scene.onAfterRenderObservable.remove(steady);
    steady = null;
  };
  const adopt = (g: Grounds | null) => {
    if (disposed || scene.isDisposed) {
      g?.dispose();
      settle();
      return;
    }
    let calm = 0;
    let prev = 0;
    const t0 = performance.now();
    stopSteady();
    steady = scene.onAfterRenderObservable.add(() => {
      const now = performance.now();
      calm = now - prev < 50 ? calm + 1 : 0;
      prev = now;
      // a slow PC never reaches three calm frames: settle anyway after ~4 s (the tier's LENS_WAIT_MS)
      if (calm < 3 && now - t0 < 4000) return;
      stopSteady();
      settle();
    });
    if (!g) return;
    inner = g;
    if (last) g.refresh(last);
    g.setSnow(snow);
    g.setEnabled(enabled);
  };
  // Every later step waits a frame: the backdrop is never what a frame of
  // the room waits on.
  const nextFrame = (fn: () => void) =>
    scene.onAfterRenderObservable.addOnce(() => {
      setTimeout(() => {
        if (!disposed && !scene.isDisposed) fn();
      }, 0);
    });
  const start = () => {
    const t0 = performance.now();
    load()
      .then((opts) => {
        if (disposed || scene.isDisposed) return;
        if (!opts) {
          adopt(fallback());
          return;
        }
        const fetchMs = Math.round(performance.now() - t0);
        nextFrame(() => {
          console.info(`[backdrop] grounds payload in ${fetchMs} ms, fetched after the room stood ready`);
          buildBackdrop(scene, opts, nextFrame, (b, err) => {
            if (b) {
              adopt(b);
            } else {
              console.warn('[backdrop] build failed; the stand-in grounds instead', err);
              adopt(fallback());
            }
          });
        });
      })
      .catch((err) => {
        if (disposed || scene.isDisposed) return;
        console.warn('[backdrop] no grounds payload; the stand-in grounds instead', err);
        adopt(fallback());
      });
  };
  // THE ROOM PAINTS FIRST. The grounds request is not even sent until the
  // scene stands ready (every material compiled) and has drawn a frame: sent
  // alongside the room's own requests it held one keep's first paint back
  // from ~80 ms to ~250 ms on the bench (Mid Bay, a 350 ms grounds payload).
  // A scene that never reports ready still gets its grounds after 1.5 s.
  let started = false;
  const go = () => {
    if (started || disposed || scene.isDisposed) return;
    started = true;
    nextFrame(start);
  };
  scene.executeWhenReady(go);
  setTimeout(go, 1500);
  return {
    settled,
    refresh(s) {
      last = s;
      inner?.refresh(s);
    },
    setSnow(c) {
      snow = c;
      inner?.setSnow(c);
    },
    setEnabled(v) {
      enabled = v;
      inner?.setEnabled(v);
    },
    dispose() {
      disposed = true;
      stopSteady();
      inner?.dispose();
      settle();
    },
  };
}
