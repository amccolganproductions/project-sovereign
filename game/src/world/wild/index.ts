import type { AbstractMesh, CascadedShadowGenerator, DirectionalLight, Mesh, Scene, StandardMaterial } from '@babylonjs/core';
import { Axis, Color3, Vector3 } from '@babylonjs/core';
import type { AtmosState } from '../../render/atmosphere';
import { type CoverKindSpec, buildGroundCoverSteps } from '../../render/groundCover';
import { natureTreeMaterial } from '../../render/natureTrees';
import { addSnow, sceneSnow } from '../../render/snowCover';
import { addCloudShadow } from '../../render/cloudShadow';
import { ROCK_LOOKS, type RockLook, type RockSurfacePlugin, rockMaterial } from '../../render/triplanarRock';
import type { Heightfield } from '../Heightfield';
import { type BuiltGround, WildFields, shoreIsShingle } from './groundField';
import { type GroundLookWild, type GroundSeason, wildFarMaterial, wildGroundMaterial } from './groundMaterial';
import { buildDressing } from './dressing';
import { CaveCutPlugin, buildCave, caveCutOfSpec, caveShaftOf, caveSpecOf } from './cave';
import { buildHighGround } from './highground';
import { buildLandmark } from './landmark';
import type { WildLayout } from './layout';
import { highOf, insidePoly, lineDist, smooth01 } from './layout';
import { buildRocks } from './rocks';
import { SetPieces, type SetPieceObstacle, siteTrees } from './setpiece';
import { dressLowland, gladeBracken, lowlandTrees, wantsBracken } from './lowland';
import { buildSpray } from './spray';
import { StackBreakupPlugin } from './stacks';
import { buildSilhouettes } from './silhouettes';
import { buildSky } from './sky';
import { buildStandsSteps, withAlpineStands } from './stands';
import { WildTerrain } from './terrain';
import { buildFarBanks } from './farBank';
import { buildWater, seaShoreDistance } from './water';
import { type WalkSurface, buildWaterWorks, massRects, walkHeight } from './waterworks';
import { type LowWorks, buildLowWorks } from './works';
import { buildPlumes } from './plume';
import { buildWildBridges, seatWildBridges } from './wildBridges';
import type { MillDrive } from '../machines/drive';

export type { WildLayout } from './layout';
export type { BuiltGround } from './groundField';
export { BUILT_FLOOR } from './groundField';

/**
 * THE OUTDOOR RENDERER — open country as the lord sees it riding up.
 *
 * `buildWildScene` draws a place from its heightmap and its `wild_layout`
 * (THE SPIKE CONTRACT): 600 m of real terrain meshed at 1 m in the heart and
 * a far ring running on into the fog; the ground drawn per pixel (turf, heath,
 * the wood's floor, sand and shingle, scree, stratified rock on the steep
 * faces, roads with ruts and verges, worn paths); the cover (grass, bracken,
 * heather, marram, reed) about the camera; the stands of trees; rocks and
 * tors and a cliff face with real relief; the sea breaking on the beach and
 * foaming at the cliff's foot, rivers that run, still dark pools; snow lying
 * on top of everything in winter; the horizon's castles and villages; and the
 * landmark's exterior as a building, with a shell that lifts so its rooms can
 * show.
 *
 * The host (the interior tier) owns the atmosphere — it hands over the sun
 * (a real DirectionalLight) and, when shadows are on, the generator; this
 * module adds its casters to it and marks its receivers, and leaves the
 * figures out (sunShadows law 4). Everything here is built once,
 * synchronously; `setSky` only writes uniforms and is safe every frame.
 *
 * Camera: the far ring and the sea run out to ~3.2 km and the sky dome rides
 * at 90% of the camera's maxZ — give the camera a maxZ of 1500-4000 m.
 */

export interface WildScene {
  /**
   * The WALK's ground y (metres, the contract's datum): the terrain, or a deck
   * the lord walks on over it — a jetty, a ferry raft, a stilt hut's landing
   * and steps (wild/waterworks.ts), a sea cave's floor under the cliff
   * (wild/cave.ts). Just off a deck over water it answers half a metre under
   * the water (so the walk refuses the edge without seeing a cliff). Water
   * surfaces excluded.
   */
  groundAt(x: number, z: number): number;
  waterAt(x: number, z: number): { kind: string; level: number } | null;
  /** Pickable ground, `metadata.isGround = true`. */
  groundMeshes: Mesh[];
  /** Trees, rocks, the landmark exterior — never figures. */
  shadowCasters(): AbstractMesh[];
  /** (R6) The box the casters stand in: the map, its lowest ground to its highest plus a tall tree's height. */
  casterBox: CasterBox;
  /** The landmark's exterior; 0 = whole, 1 = lifted away. */
  shell: { meshes: AbstractMesh[]; setLift(t: number): void } | null;
  /** 0..1 lying snow, on top of everything (and the still pools freeze). */
  setSnow(cover: number): void;
  /** Still water's material for a surface the host meshes (a castle's moat): it lights with this sky and freezes with this snow. */
  stillWater(level: number): StandardMaterial;
  /**
   * An Open Country SET-PIECE the renderer draws itself — "Wreck Ribs", "Salt
   * Pan", "Rowing Boat", "Drying Rack", "Peat Stack" (setpiece/index.ts) — in
   * place of the game's prop of that name, at (x, z) facing `yaw`. Null when
   * the name is not one (the prop kit draws it as ever); else the rects the
   * walk must keep out of (interiorNav's OrientedRect frame).
   */
  placeSetPiece(name: string, x: number, z: number, yaw: number): SetPieceObstacle[] | null;
  /**
   * Rects the walk keeps out of that the renderer itself stood (S1b): the
   * landmark's blocks that stand outside its footprint (a cove's store), the
   * water works' posts, bollards and capstan (interiorNav's OrientedRect frame).
   */
  obstacles(): SetPieceObstacle[];
  /** The light of the moment (per frame is fine: it only writes uniforms). */
  setSky(state: AtmosState): void;
  /**
   * Show or hide the whole country (terrain, far ring, water, trees, rocks,
   * cover, horizon silhouettes) - false when the lord is on a storey below the
   * grade (a mine gallery at z < 0), where the opaque terrain would bury it
   * and take its picks. The sky and the landmark are left to their own logic.
   */
  setEnabled(on: boolean): void;
  dispose(): void;
}

export type WildQuality = 'low' | 'medium' | 'high';

export interface WildSceneOpts {
  terrain: Heightfield;
  layout: WildLayout;
  season: { month: number; snow: number };
  /**
   * The graphics tier. LOW (PLAN_WILD W4, the slow PC): every ground texture
   * kind kept, at smaller fields and tiles; grass tufts close in only, no
   * bracken or heather tufts, near trees at 40 m, a coarser mesh outside the
   * heart, no spray or plumes (and no shadows: the host makes none).
   */
  quality: WildQuality;
  sun: DirectionalLight;
  shadows: CascadedShadowGenerator | null;
  /**
   * Local x, z of the heightmap's sample (0, 0) — the payload's
   * `terrain.origin`. Default: the map centred on `layout.center`.
   */
  terrainOrigin?: [number, number];
  /** Metres per sample (`terrain.cell`). Default 1. */
  terrainCell?: number;
  /**
   * A new-plan mill's drive (world/machines/drive.ts; present only when the
   * building payload carries a `machine`): the wheel or sails turn by it, stop
   * at 0, and draw the sluice shut or the cloths furled. Absent: today's mill.
   */
  mill?: MillDrive | null;
  /** The building's id: the seed a stamped landmark's wall kit picks its
   *  tints by, outside as inside (render/wallKits kitSeed). */
  kitSeedId?: string;
  /**
   * BUILT GROUND (PLAN_WILD W1, THE SEAM): a settlement's or a castle's own
   * ground (groundField BuiltGround: its GroundField as field U, keep-outs,
   * the built extent, its dressing's trees, its datum). Given, the ground draws
   * its setts, floors and wall feet; no cover, tree or hedge of wild's own
   * grows in it; the streets are urban. Absent (every wild host today): this
   * renderer's code path and look are exactly as they were.
   */
  built?: BuiltGround | null;
}

/**
 * Tufts a square metre (cover weight x the kind's density) below which a kind is too sparse to be
 * seen (measured, W4: bracken at 0.05 x 0.6 drew no frond a shot could find; 0.09 = bracken from 0.15).
 */
const COVER_SEEN_TUFTS = 0.09;

/** The ground's season: the turf's green, the dry patches, the heath and the wood floor by month. */
export function seasonLook(month: number): GroundSeason {
  const m = ((Math.round(month) - 1 + 12) % 12) + 1;
  const C = (r: number, g: number, b: number) => new Color3(r, g, b);
  if (m >= 3 && m <= 5) {
    return { grass: C(0.98, 1.06, 0.84), dry: C(1.1, 1.0, 0.72), dryness: 0.1, heath: C(0.92, 1.0, 0.9), forest: C(0.95, 1.05, 0.92) };
  }
  if (m >= 6 && m <= 8) {
    return { grass: C(0.98, 0.98, 0.84), dry: C(1.25, 1.06, 0.72), dryness: m === 8 ? 0.36 : 0.24, heath: C(1.08, 0.98, 1.05), forest: C(1, 1, 1) };
  }
  if (m >= 9 && m <= 11) {
    return { grass: C(1.02, 0.95, 0.76), dry: C(1.3, 1.02, 0.66), dryness: 0.44, heath: C(1.05, 0.9, 0.8), forest: C(1.18, 0.98, 0.82) };
  }
  return { grass: C(0.9, 0.88, 0.74), dry: C(1.1, 0.96, 0.72), dryness: 0.62, heath: C(0.86, 0.8, 0.78), forest: C(0.92, 0.88, 0.84) };
}

/** (PLAN_ESTATES E6) An estate's ploughland by month: the crop's colour and how bare the soil lies (the shader's
 *  wgTilth). Ploughed and sown in autumn and in spring, the winter corn green through the spring, gold in July,
 *  stubble after the August harvest. */
const TILTH: [number, number, number, number][] = [
  [0.3, 0.38, 0.17, 0.78], [0.3, 0.38, 0.17, 0.72], [0.32, 0.42, 0.17, 0.62], [0.34, 0.46, 0.17, 0.4],
  [0.36, 0.48, 0.17, 0.16], [0.46, 0.5, 0.2, 0.05], [0.66, 0.58, 0.28, 0.03], [0.7, 0.63, 0.4, 0.12],
  [0.62, 0.56, 0.36, 0.45], [0.36, 0.4, 0.2, 0.82], [0.3, 0.36, 0.17, 0.85], [0.3, 0.36, 0.17, 0.8],
];

/** The old places' stone (S3): their rock wears more lichen and moss than a crag's. */
function oldStone(look: RockLook, L: WildLayout): RockLook {
  const k = L.site?.kind ?? '';
  if (/burial|battlefield|ruin/i.test(k)) return { ...look, moss: Math.max(look.moss, 0.7) };
  return look;
}

/** The stone of a place, from its biome and kind. */
export function rockLookFor(L: WildLayout): RockLook {
  const s = `${L.biome} ${L.kind}`.toLowerCase();
  if (/chalk/.test(s)) return ROCK_LOOKS.chalk;
  if (/cliff|coast|cove|sea/.test(s)) return ROCK_LOOKS.limestone;
  if (/hill|fell|moor|mountain|highland|pass|tor/.test(s)) return ROCK_LOOKS.granite;
  if (/forest|wood|scrub/.test(s)) return ROCK_LOOKS.sandstone;
  if (/slate|quarry/.test(s)) return ROCK_LOOKS.slate;
  return ROCK_LOOKS.limestone;
}

export interface CasterBox {
  x0: number;
  z0: number;
  x1: number;
  z1: number;
  y0: number;
  y1: number;
}

/**
 * (PLAN_CT2 R6) THE SUN'S SHADOWS REACH EVERY CASTER IN VIEW. A cascaded map's `shadowMaxZ` is a cut in the
 * camera's DEPTH: past it nothing is shadowed. A host sized it to its own square (a lone castle's 110 m x 1.6 =
 * 176 m), so in a wide view of the open country the trees at the top of the screen lost their shadows along a
 * straight line across it, the nearer half of a crown's shadow drawn and the rest gone ("cut in half", user, round
 * 8, 752c6eac wide). It follows the eye: the depth ahead of the camera of the farthest corner of the box the
 * casters stand in, never under the host's own (`floor`) and never past the camera's far plane (which the
 * generator refuses). Re-split only on a 3% change, so an eased pan does not crawl the cascades.
 */
export function followShadowReach(scene: Scene, gen: CascadedShadowGenerator, box: CasterBox, floor: number): void {
  const fwd = new Vector3();
  const c = new Vector3();
  let last = -1;
  const obs = scene.onBeforeRenderObservable.add(() => {
    const cam = scene.activeCamera;
    if (!cam) return;
    cam.getDirectionToRef(Axis.Z, fwd);
    const eye = cam.globalPosition;
    let far = 0;
    for (let i = 0; i < 8; i++) {
      c.set(i & 1 ? box.x1 : box.x0, i & 2 ? box.y1 : box.y0, i & 4 ? box.z1 : box.z0);
      far = Math.max(far, (c.x - eye.x) * fwd.x + (c.y - eye.y) * fwd.y + (c.z - eye.z) * fwd.z);
    }
    let want = Math.max(floor, far + 10);
    if (cam.maxZ > 0) want = Math.min(want, cam.maxZ * 0.99);
    if (last > 0 && Math.abs(want / last - 1) < 0.03) return;
    last = want;
    gen.shadowMaxZ = want;
  });
  scene.onDisposeObservable.addOnce(() => scene.onBeforeRenderObservable.remove(obs));
}

export function buildWildScene(scene: Scene, opts: WildSceneOpts): WildScene {
  const steps = buildWildSceneSteps(scene, opts);
  for (;;) {
    const r = steps.next();
    if (r.done) return r.value;
  }
}

/**
 * buildWildScene a slice at a time (12-02): it yields between its stages and
 * through the ground fields' slow passes, so a caller with a frame to keep (a
 * town's backdrop round a house, castleBackdrop: ~0.9 s at once on a town's
 * 1 km map) can spread it over frames. Nothing it makes is shown in between
 * unless the caller shows it; buildWildScene drains it at once, as ever.
 */
export function* buildWildSceneSteps(scene: Scene, opts: WildSceneOpts): Generator<void, WildScene> {
  const t0 = performance.now();
  const L0 = opts.layout;
  const hf = opts.terrain;
  const cell = opts.terrainCell ?? 1;
  const origin = opts.terrainOrigin ?? [L0.center[0] - ((hf.width - 1) * cell) / 2, L0.center[1] - ((hf.height - 1) * cell) / 2];
  // (PLAN_CT2 X3) a bridge's banks stand over the water again (the road's ford bed graded them down)
  seatWildBridges(hf, origin[0], origin[1], cell, L0);
  const terrain = new WildTerrain(hf, { ox: origin[0], oz: origin[1], cell }, L0.sea_level, L0.far?.grad ?? null);
  const built = opts.built ?? null;
  // a mountain the server gave few stands has its conifer clumps (before the fields: their floor and shade come too)
  // (not round a settlement: its dressing alone says where a tree stands)
  const L = built ? L0 : withAlpineStands(L0, terrain);
  // (PLAN_CT2 R6) the rivers run on past the map to the horizon: their far reaches carve the far ring's land
  // (before anything reads it), then are drawn with the water
  const farRivers = terrain.carryRivers(L.water);
  const fields = new WildFields(terrain, L, opts.quality, built, true);
  yield* fields.lay();
  yield;
  const ftex = yield* fields.texturesSteps(scene);
  yield;
  // a forest glade's margin: bracken thick under its ring of old trees (refilled in place)
  if (gladeBracken(L, fields)) ftex.cover.update(fields.cover);

  // The scene's one lying-snow state, shared with the settlement kit's walls
  // and roofs a landmark stands in (render/snowCover.ts sceneSnow).
  const snow = sceneSnow(scene);
  snow.cover = Math.max(0, Math.min(1, opts.season.snow));
  // THE SNOW LINE (S2): above it the snow lies all year, on everything the scene's snow state dresses
  snow.line = typeof L.snow_line === 'number' && Number.isFinite(L.snow_line) ? L.snow_line : null;
  const mo = ((Math.round(opts.season.month) - 1 + 12) % 12) + 1;
  const look: GroundLookWild = {
    rock: oldStone(rockLookFor(L), L),
    season: seasonLook(opts.season.month),
    // sand or shingle by the coast's form (a bay is sandy, a headland stony), else by the biome as ever
    shingle: shoreIsShingle(L),
    sea: L.sea_level,
    bloom: mo >= 5 && mo <= 8 ? 1 : mo === 4 || mo === 9 ? 0.35 : 0,
    // (the fields' line: altLineOf's, lifted by a settlement's datum)
    high: highOf(L) > 0 ? { line: fields.altLine ?? 50, k: highOf(L) } : null,
    quarry: quarryLook(L, terrain),
    peak: L.site?.peak && Number.isFinite(L.site.peak.x) ? { x: L.site.peak.x, z: L.site.peak.z, r: Math.max(1.6, (L.site.peak.eyrie_r || 2.5) * 1.15), y: terrain.heightAt(L.site.peak.x, L.site.peak.z) } : null,
    built: built
      ? {
          rect: [built.field.x0, built.field.z0, 1 / built.field.span, 1 / built.field.span],
          ext: [built.extent.x0, built.extent.z0, built.extent.x1, built.extent.z1],
          pave: built.pave,
          tilth: built.fields?.length ? TILTH[mo - 1] : null,
        }
      : null,
    // (batch-1129b WP-BANKS) every scene, no longer an estate's only: the shader keeps the highland's rock (1 - hiK)
    earthBanks: true,
  };
  const disposers: (() => void)[] = [];

  yield;
  // --- the ground -----------------------------------------------------------
  const ground = wildGroundMaterial(scene, ftex, fields.texRect(), look);
  addSnow(ground.mat, snow, { hold: 1.05 });
  yield;
  // (low: 4 m outside the heart; a castle's square alone at 1 m, which its moat's banks need)
  const low = opts.quality === 'low';
  // (PLAN_CT2 T5b) a town's map over 700 m meshed by the camera's distance (D2: a 1.5 km town's heart at 1 m was ~0.8 M vertices of
  // ground), its river's banks a step finer; castle grounds and villages as they were
  const span = Math.max(terrain.x1 - terrain.x0, terrain.z1 - terrain.z0);
  const rivers = L.water.filter((w) => w.kind === 'river' && w.line && w.width);
  const lod = built && L.kind !== 'castle_grounds' && span > 700
    ? terrain.buildLodChunks(scene, [L.center[0], terrain.heightAt(L.center[0], L.center[1]), L.center[1]], low ? 60 : 120, low ? 250 : 450,
      (ax, az, bx, bz) => rivers.some((w) => lineDist((ax + bx) / 2, (az + bz) / 2, w.line!) < Math.hypot(bx - ax, bz - az) / 2 + w.width! / 2 + 12)
        // (E6 review: an estate's castle - its moat's banks, its leats by it - as fine as a river's banks; its fields
        // are served only on an estate: arableOf)
        || (!!built.fields && bx > built.extent.x0 && ax < built.extent.x1 && bz > built.extent.z0 && az < built.extent.z1))
    : null;
  const chunks = lod
    ? lod.meshes
    : low && built
      ? terrain.buildChunks(scene, L.center, built.field.span / 2 + 1, 4, true)
      : terrain.buildChunks(scene, L.center, L.heart + 60, low ? 4 : 2);
  for (const c of chunks) c.material = ground.mat;
  // a sea cave's mouth is cut through the cliff (wild/cave.ts): the terrain and the face;
  // a mine's adit into the hillside and a Cave Entrance's cave in its rock face the same way (S2)
  const caveSpec = caveSpecOf(L, (x, z) => terrain.heightAt(x, z));
  const cut = caveSpec ? caveCutOfSpec(caveSpec) : null;
  // A SEA CAVE'S ROOMS LIE IN THE CLIFF: a shaft through the rock over them
  // opens while the lord is inside (cave.ts CaveShaft), as a roof lifts. The
  // cover over it goes for good, or its blades would hang in the air over
  // the open shaft.
  if (cut && caveSpec?.style === 'sea') {
    const sh = caveShaftOf(cut, L.landmark?.footprint);
    cut.shaft = sh;
    if (sh) {
      const rect = {
        x: sh.cx,
        z: sh.cz,
        hw: (sh.uMax - sh.uMin) / 2,
        hl: (sh.sMax - sh.sMin) / 2,
        yaw: Math.atan2(-cut.ix, cut.iz),
      };
      if (fields.clearCover([rect], 0.3)) ftex.cover.update(fields.cover);
    }
  }
  if (cut) {
    new CaveCutPlugin(ground.mat, cut);
    for (const c of chunks) c.metadata = { ...((c.metadata as Record<string, unknown> | null) ?? {}), caveCut: true };
  }
  yield;
  const far = wildFarMaterial(scene, look);
  addSnow(far.mat, snow, { hold: 1 });
  yield;
  const farRing = yield* terrain.buildFarRingSteps(scene, L.center, farAttrs(L, fields, built ? Math.max(terrain.x1 - terrain.x0, terrain.z1 - terrain.z0) : null), low ? 4 : 2, low ? 400 : 260);
  // (PLAN_CT2 R2) round a settlement the ring wears the map's own ground: the far material's turf lacks the map's
  // calibration (WildGroundPlugin), so the ring met the edge darker and greener, a hard rim seen whole from the walls
  farRing.material = built ? ground.mat : far.mat;
  disposers.push(() => {
    for (const m of [...chunks, farRing]) m.dispose();
    ground.mat.dispose();
    far.mat.dispose();
    for (const t of Object.values(ftex)) t.dispose();
  });

  // --- rocks and the cliff ----------------------------------------------------
  yield;
  const rockMat = rockMaterial(scene, 'mat:wild:rock', look.rock);
  const rockPlugin = rockMat.pluginManager?.getPlugin('RockSurface') as RockSurfacePlugin | null;
  if (rockPlugin) rockPlugin.seaLevel = L.sea_level;
  addSnow(rockMat, snow, { hold: 0.95, drift: 4 });
  addCloudShadow(rockMat, { outdoorOnly: true });
  // the sea stacks' own stone: the same rock, broken up at a stack's scale (stacks.ts)
  let stackMat: StandardMaterial | null = null;
  if (L.rocks.some((r) => r.kind === 'stack')) {
    stackMat = rockMaterial(scene, 'mat:wild:stack', { ...look.rock, bed: look.rock.bed * 1.35, strata: look.rock.strata * 0.6 });
    const sp = stackMat.pluginManager?.getPlugin('RockSurface') as RockSurfacePlugin | null;
    if (sp) {
      sp.seaLevel = L.sea_level;
      sp.relief = 0.12;
    }
    new StackBreakupPlugin(stackMat);
    addSnow(stackMat, snow, { hold: 0.95, drift: 4 });
    addCloudShadow(stackMat, { outdoorOnly: true });
  }
  const rocks = buildRocks(scene, L, terrain, rockMat, stackMat ?? undefined, {
    high: fields.high,
    apronAt: (x, z) => fields.apronAt(x, z),
    cliffPaths: L.paths.filter((p) => p.to === 'cove'),
  });
  if (cut) {
    new CaveCutPlugin(rockMat, cut);
    for (const m of rocks.meshes) if (m.name === 'wild:cliffFace') m.metadata = { ...((m.metadata as Record<string, unknown> | null) ?? {}), caveCut: true };
  }
  disposers.push(() => {
    rocks.dispose();
    rockMat.dispose();
    stackMat?.dispose();
  });

  // --- the heights as a texture (the water and the cover read the ground) ---
  // R height, G distance to the shore at sea level, B distance to the nearest
  // rock standing in the sea (the surf works round it)
  yield;
  const extra = new Float32Array(terrain.W * terrain.H * 3);
  // B defaults to 'no rock near' everywhere (rivers read it too; a zero was a rock at every texel)
  for (let i = 0; i < terrain.W * terrain.H; i++) extra[i * 3 + 1] = 30;
  if (L.sea_level !== null) {
    const sea = L.sea_level;
    const sd = seaShoreDistance(terrain, sea);
    for (let i = 0; i < sd.length; i++) {
      extra[i * 3] = sd[i];
    }
    const wet = [...rocks.foot, ...L.rocks.filter((r) => terrain.heightAt(r.x, r.z) < sea + 2)];
    const f = terrain.frame;
    for (const r of wet) {
      const reach = r.r + 8;
      const i0 = Math.max(0, Math.floor((r.x - reach - f.ox) / f.cell));
      const i1 = Math.min(terrain.W - 1, Math.ceil((r.x + reach - f.ox) / f.cell));
      const j0 = Math.max(0, Math.floor((r.z - reach - f.oz) / f.cell));
      const j1 = Math.min(terrain.H - 1, Math.ceil((r.z + reach - f.oz) / f.cell));
      for (let j = j0; j <= j1; j++) {
        for (let i = i0; i <= i1; i++) {
          const d = Math.hypot(f.ox + i * f.cell - r.x, f.oz + j * f.cell - r.z) - r.r;
          const k = (j * terrain.W + i) * 3 + 1;
          if (d < extra[k]) extra[k] = Math.max(0, d);
        }
      }
    }
  }
  // rocks standing in a river: the same distance, for the foam round them
  {
    const f = terrain.frame;
    for (const w of L.water) {
      if (w.kind !== 'river' || !w.line || !w.width) continue;
      for (const r of L.rocks) {
        if (lineDist(r.x, r.z, w.line) > w.width / 2 + r.r + 1) continue;
        const reach = r.r + 8;
        const i0 = Math.max(0, Math.floor((r.x - reach - f.ox) / f.cell));
        const i1 = Math.min(terrain.W - 1, Math.ceil((r.x + reach - f.ox) / f.cell));
        const j0 = Math.max(0, Math.floor((r.z - reach - f.oz) / f.cell));
        const j1 = Math.min(terrain.H - 1, Math.ceil((r.z + reach - f.oz) / f.cell));
        for (let j = j0; j <= j1; j++) {
          for (let i = i0; i <= i1; i++) {
            const d = Math.hypot(f.ox + i * f.cell - r.x, f.oz + j * f.cell - r.z) - r.r;
            const k = (j * terrain.W + i) * 3 + 1;
            if (d < extra[k]) extra[k] = Math.max(0, d);
          }
        }
      }
    }
  }
  yield;
  const heightTex = terrain.heightTexture(scene, extra);
  disposers.push(() => heightTex.dispose());
  // (PLAN_CT2 R4b) a paving is lit by the land's smoothed normal, not the 1 m mesh's folds
  if (built) ground.plugin.setHeight(heightTex, terrain.texRect());

  // --- water ----------------------------------------------------------------
  yield;
  const water = buildWater(scene, L, terrain, heightTex, terrain.texRect(), farRivers);
  water.setSnow(snow.cover);
  disposers.push(() => water.dispose());
  // (PLAN_CT2 R6 follow-up) the far reaches' banks, which the map's own ground field and dressing do not reach
  yield;
  const farBanks = buildFarBanks(scene, terrain, farRivers, snow);
  if (farBanks) disposers.push(() => { farBanks.material?.dispose(); farBanks.dispose(); });
  // the sea thrown up white where it meets rock (the cliff's foot, the stacks, a shelf's lip)
  // (each burst keeps time with the water's surge there, which runs on the shore distance)
  if (L.sea_level !== null) {
    const sd0 = extra;
    const f = terrain.frame;
    for (const e of rocks.spray) {
      const i = Math.min(terrain.W - 1, Math.max(0, Math.round((e.x - f.ox) / f.cell)));
      const j = Math.min(terrain.H - 1, Math.max(0, Math.round((e.z - f.oz) / f.cell)));
      e.sd = sd0[(j * terrain.W + i) * 3];
    }
  }
  const spray = L.sea_level !== null && !low ? buildSpray(scene, rocks.spray, water.sky) : null;
  if (spray) disposers.push(() => spray.dispose());

  // --- the set-pieces (laid as the tier hands over the props they replace) --
  yield;
  const pieces = new SetPieces(scene, L, (x, z) => terrain.heightAt(x, z), water, opts.shadows, rockMat, look.rock, mo);
  disposers.push(() => pieces.dispose());
  // the old places' own pieces, laid from the site (S3): the barrow's kerb, the tower on its knoll, the ruin's walls...
  const siteRects = pieces.laySite();
  {
    const clears: SetPieceObstacle[] = [...siteRects, ...pieces.surfaces.map((q) => ({ x: q.x, z: q.z, hw: q.hw, hl: q.hl, yaw: Math.atan2(-q.ax, q.az) }))];
    if (clears.length && fields.clearCover(clears, 0.1)) ftex.cover.update(fields.cover);
  }
  // the high ground's pieces: spoil heaps, the quarry's sheerlegs, the eyrie, the cove path's steps and rail (S2)
  let high: ReturnType<typeof buildHighGround> = null;
  try {
    high = buildHighGround(scene, pieces.kit, L, (x, z) => terrain.heightAt(x, z), rockMat);
    pieces.commitDrawn();
  } catch (err) {
    // the place still stands without them; say so
    console.error('[wild] the high ground pieces failed:', err);
  }
  if (high) disposers.push(() => high!.dispose());

  // --- sky and the horizon ----------------------------------------------------
  const sky = buildSky(scene);
  disposers.push(() => sky.dispose());
  const sil = buildSilhouettes(scene, L.silhouettes ?? [], L.center, terrain);
  if (sil) disposers.push(() => sil.dispose());

  // --- trees ----------------------------------------------------------------
  yield;
  const treeMat = natureTreeMaterial(scene, snow);
  // (batch-1129b WP-BANKS) only a crown within ~9 m dissolves, in every scene (was an estate's only)
  treeMat.light.nearCrowns = true;
  // the gorse, broom, bramble and fern drawn as the trees and bushes are (bug 10-30)
  pieces.veg.useMaterial(treeMat.mat);
  // (a settlement's trees are its dressing's, drawn from this kit: one tree look, bare in winter)
  const named = [...siteTrees(L), ...lowlandTrees(L, terrain, fields), ...(built?.trees ?? [])];
  yield;
  const stands = yield* buildStandsSteps(scene, L, terrain, fields, treeMat, opts.season.month, opts.quality, named);
  disposers.push(() => {
    stands.dispose();
    treeMat.mat.dispose();
  });
  const camObs = scene.onBeforeRenderObservable.add(() => {
    const cam = scene.activeCamera;
    if (cam) stands.update(cam.globalPosition.x, cam.globalPosition.z);
    if (cam && lod) lod.update(cam.globalPosition.x, cam.globalPosition.y, cam.globalPosition.z);
  });
  disposers.push(() => scene.onBeforeRenderObservable.remove(camObs));

  // --- the cover: grass, bracken, heather, marram, reed about the camera ------
  yield;
  const kinds: CoverKindSpec[] = [];
  const cw = L.cover;
  // A kind is built only where it is SEEN (W4): at a weight of 0.05 the plains' bracken is a dozen
  // half-size fronds in the camera's 60 m for ~24 MB of tufts. Open country at medium and high keeps
  // the old gate byte for byte (the user's chosen look); low keeps grass tufts alone of the three.
  // (seen by its tufts: weight x density, so thin grass at 7 a metre still shows where bracken at 0.6 does not)
  const seen = (density: number) => (built || low ? Math.max(0.04, COVER_SEEN_TUFTS / density) : 0.04);
  if (cw.grass > seen(7)) kinds.push({ name: 'grass', channel: 0, density: 7 });
  if (!low && (cw.bracken > seen(0.6) || wantsBracken(L))) kinds.push({ name: 'bracken', channel: 1, density: 0.6 });
  if (!low && cw.heather > 0.04) kinds.push({ name: 'heather', channel: 2, density: 2.2 });
  if (cw.marram > 0.04) kinds.push({ name: 'marram', channel: 3, gate: { channel: 2, tex: 'aux' }, density: 1.3 });
  if (cw.reed > 0.04 || L.lake_shore === 'reed') kinds.push({ name: 'reed', channel: 3, gate: { channel: 3, tex: 'aux' }, density: 1.6 });
  const fRect = fields.texRect();
  const cover = kinds.length
    ? yield* buildGroundCoverSteps(scene, {
        mask: ftex.cover,
        maskRect: fRect,
        height: heightTex,
        heightRect: terrain.texRect(),
        wear: ftex.c,
        wearRect: fRect,
        aux: ftex.b,
        auxRect: fRect,
        kinds,
        quality: opts.quality,
        month: opts.season.month,
      })
    : null;
  if (cover) {
    cover.setSnow(snow.cover);
    const obs = scene.onBeforeRenderObservable.add(() => {
      const cam = scene.activeCamera;
      if (cam) cover.update(cam.globalPosition.x, cam.globalPosition.z);
    });
    disposers.push(() => {
      scene.onBeforeRenderObservable.remove(obs);
      cover.dispose();
    });
  }

  // --- the water's edge: reeds round the pools, driftwood and sea-kale on the shore
  yield;
  const dress = buildDressing(scene, L, terrain, fields, opts.season.month);
  if (dress) disposers.push(() => dress.dispose());
  // the lowland's forms (S3): hedgerow trees went to the stands; gorse, ferns, the ravine's rock, the crest's cairn here
  try {
    dressLowland(L, terrain, fields, pieces);
  } catch (err) {
    console.error('[wild] the lowland dressing failed:', err);
  }

  // --- the landmark ------------------------------------------------------------
  const lm = L.landmark
    ? buildLandmark(scene, L.landmark, (x, z) => terrain.heightAt(x, z), snow, opts.mill ?? null, opts.kitSeedId ?? '', L.work_state)
    : null;
  if (lm) disposers.push(() => lm.dispose());
  // its water works (a jetty, a slipway, the ferry's raft and rope, a hut's stilts and steps) on the set-piece kit,
  // and a sea cave's mouth in the cliff
  const surfaces: WalkSurface[] = [];
  const ownRects = L.landmark ? massRects(L.landmark).filter((o) => !(L.landmark!.footprint.length >= 3 && insidePoly(o.x, o.z, L.landmark!.footprint))) : [];
  ownRects.push(...siteRects);
  if (high) ownRects.push(...high.obstacles);
  if (L.landmark) {
    try {
      const works = buildWaterWorks(pieces.kit, L, (x, z) => terrain.heightAt(x, z), (x, z) => water.waterAt(x, z));
      pieces.commitDrawn();
      surfaces.push(...works.surfaces);
      ownRects.push(...works.obstacles);
      // nothing of the cover grows up through a deck, the slip or the steps
      if (works.clears.length && fields.clearCover(works.clears, 0.6)) ftex.cover.update(fields.cover);
    } catch (err) {
      // the place still stands without its jetty; say so
      console.error('[wild] the water works failed:', err);
    }
  }
  // the lowland's works (S3b): the charcoal clamps, the palisades, fences and the cloister wall, the mill wheel,
  // the bandits' hollow; their worked ground (charred, trodden) laid on field C, their smoke and splash
  let works: LowWorks | null = null;
  try {
    works = buildLowWorks(pieces.kit, L, (x, z) => terrain.heightAt(x, z), pieces.mason, opts.mill ?? null);
    pieces.commitDrawn();
  } catch (err) {
    console.error('[wild] the lowland works failed:', err);
  }
  const plumes = works && works.vents.length && !low ? buildPlumes(scene, works.vents, water.sky, works.wind ?? undefined) : null;
  if (works) {
    const w = works;
    ownRects.push(...w.obstacles);
    if (w.clears.length && fields.clearCover(w.clears, 0.3)) ftex.cover.update(fields.cover);
    // (the field's kept bytes, refilled in place: the self-healing upload re-sends that one array)
    if (w.marks.length && fields.markGround(w.marks)) ftex.c.update(fields.bytesC());
    if (w.spinners.length) {
      const obs = scene.onBeforeRenderObservable.add(() => {
        const dt = scene.getEngine().getDeltaTime() / 1000;
        for (const sp of w.spinners) sp.step(dt);
      });
      disposers.push(() => {
        scene.onBeforeRenderObservable.remove(obs);
        for (const sp of w.spinners) sp.dispose();
      });
    }
  }
  if (plumes) disposers.push(() => plumes.dispose());
  const cave = caveSpec ? buildCave(scene, caveSpec, rockMat, (x, z) => terrain.heightAt(x, z), snow, cut) : null;
  if (cave) {
    surfaces.push(...cave.surfaces);
    disposers.push(() => cave.dispose());
  }
  // (PLAN_CT2 X3) a road's bridges over the river: drawn by the town's builders, walked on their decks
  const bridges = buildWildBridges(scene, L, (x, z) => terrain.heightAt(x, z));
  if (bridges) disposers.push(() => bridges.dispose());
  const walkAt = (x: number, z: number): number => {
    const t0_ = terrain.heightAt(x, z);
    const deck = bridges ? bridges.deckAt(x, z) : null;
    const t = deck === null ? t0_ : Math.max(t0_, deck);
    // (the set-pieces' own surfaces grow as the props come: a low wall's head, read live)
    if (!surfaces.length && !pieces.surfaces.length) return t;
    let best = -Infinity;
    for (const s of pieces.surfaces.length ? [...surfaces, ...pieces.surfaces] : surfaces) {
      const y = walkHeight(s, x, z, t);
      if (y !== null && y > best) best = y;
    }
    return best > -Infinity ? best : t;
  };

  // --- shadows ----------------------------------------------------------------
  let yLo = Infinity;
  let yHi = -Infinity;
  for (let i = 0; i < hf.data.length; i += 7) {
    yLo = Math.min(yLo, hf.data[i]);
    yHi = Math.max(yHi, hf.data[i]);
  }
  const casterBox: CasterBox = { x0: terrain.x0, z0: terrain.z0, x1: terrain.x1, z1: terrain.z1, y0: yLo, y1: yHi + 40 };
  const casters: AbstractMesh[] = [...stands.casters, ...rocks.casters, ...(lm?.casters ?? []), ...(dress?.casters ?? []), ...(cave?.casters ?? []), ...(high?.casters ?? []), ...(works?.meshes ?? []), ...(bridges?.meshes ?? [])];
  const receivers: AbstractMesh[] = [...chunks, farRing, ...(farBanks ? [farBanks] : []), ...water.meshes, ...stands.meshes, ...rocks.meshes, ...(lm?.receivers ?? []), ...(cover?.meshes ?? []), ...(dress?.meshes ?? []), ...(cave?.casters ?? []), ...(high?.meshes ?? []), ...(works?.meshes ?? []), ...(bridges?.meshes ?? [])];
  for (const r of receivers) r.receiveShadows = true;
  const gen = opts.shadows;
  if (gen) for (const m of casters) gen.addShadowCaster(m, false);
  if (gen) followShadowReach(scene, gen, casterBox, gen.shadowMaxZ);
  let shellOff = false;

  console.info(`[wild] built ${L.kind}/${L.biome} in ${Math.round(performance.now() - t0)} ms: ${chunks.length} ground chunks, ${casters.length} casters, ${farRivers.size} river(s) carried to the horizon`);

  return {
    groundAt: walkAt,
    waterAt: (x, z) => water.waterAt(x, z),
    groundMeshes: chunks,
    casterBox,
    shadowCasters: () => [...casters, ...pieces.casters().filter((m) => m.isEnabled(false))],
    shell: lm
      ? {
          meshes: lm.meshes,
          setLift: (t) => {
            lm.setLift(t);
            cave?.setLift(t);
            // a lifted shell stops casting (the rooms below are lit as open air)
            if (!gen) return;
            const lifted = t > 0.5;
            if (lifted === shellOff) return;
            shellOff = lifted;
            for (const m of lm.casters) {
              if (lifted) gen.removeShadowCaster(m, false);
              else gen.addShadowCaster(m, false);
            }
          },
        }
      : null,
    setSnow(k: number) {
      snow.cover = Math.max(0, Math.min(1, k));
      cover?.setSnow(snow.cover);
      water.setSnow(snow.cover);
    },
    stillWater: (level) => water.still(level),
    placeSetPiece: (name, x, z, yaw) => {
      const out = pieces.place(name, x, z, yaw);
      // nothing grows up through it: clear the baked cover over its footprint
      if (out && out.length && fields.clearCover(out)) ftex.cover.update(fields.cover);
      // a wreck on the shore sits in its own scour: a dark wet stain in the sand round it
      // (a boat drawn up above the tide is not scoured: only the wreck the sea still works)
      const hull = /wreck ribs/i.test(name) ? 5 : 0;
      if (out && out.length && hull > 0 && L.sea_level !== null && fields.stainUnder(out, hull)) {
        ftex.b.update(fields.bytesB());
        ftex.c.update(fields.bytesC());
        ftex.d.update(fields.bytesD());
      }
      return out;
    },
    obstacles: () => ownRects.slice(),
    setSky(s: AtmosState) {
      water.setSky(s);
      cave?.setSky(s);
      sky.setSky(s);
      sil?.setSky(s);
      lm?.setSky(s);
      treeMat.light.sunDir.copyFrom(s.sunDir).scaleInPlace(-1);
      treeMat.light.sunColor.copyFrom(s.sunColor).scaleInPlace(s.sunIntensity);
      cover?.setSun(treeMat.light.sunDir, treeMat.light.sunColor);
    },
    setEnabled(on: boolean) {
      // enabled toggles for what no per-frame code re-enables; trees and rocks
      // go by isVisible (the stands' update() sets enabled itself, and a rock's
      // source mesh is disabled on purpose).
      for (const m of [...chunks, farRing, ...(farBanks ? [farBanks] : []), ...water.meshes, ...(cover?.meshes ?? []), ...(sil?.meshes ?? []), ...(spray ? [spray.mesh] : []), ...(plumes ? [plumes.mesh] : [])]) m.setEnabled(on);
      for (const m of [...stands.meshes, ...rocks.meshes, ...(dress?.meshes ?? []), ...(cave?.meshes ?? []), ...(high?.meshes ?? []), ...(works?.meshes ?? []), ...(bridges?.meshes ?? [])]) m.isVisible = on;
      pieces.setEnabled(on);
    },
    dispose() {
      for (const d of disposers.reverse()) d();
      // the scene's snow state outlives this place (the tier's other rooms): its line goes with it
      if (snow.line === (typeof L.snow_line === 'number' ? L.snow_line : null)) snow.line = null;
    },
  };
}

/** A quarry's face for the ground shader (S2): the site, the unit way to the face, its half width and reach. */
function quarryLook(L: WildLayout, terrain: WildTerrain): GroundLookWild['quarry'] {
  const f = L.site?.face;
  if (!f || !Number.isFinite(f.bearing) || !(f.w > 0)) return null;
  const [x, z] = L.site?.at ?? L.center;
  const a = (f.bearing * Math.PI) / 180;
  void terrain;
  return { x, z, dx: Math.sin(a), dz: -Math.cos(a), hw: f.w / 2, reach: 10 + Math.max(1, f.tiers) * Math.max(1, f.tier_d) + 14 };
}

/**
 * The far ring's look per vertex (R canopy, G heath, B shore) and how far the
 * canopy lifts it: the woods at the map's edge carry on out there as a roof
 * of crowns, so a forest's horizon is a treeline and not bare ground.
 */
function farAttrs(L: WildLayout, fields: WildFields, builtSpan: number | null) {
  // how wooded the map's rim is, by bearing (16 sectors); a settlement's map is read just
  // outside its edge (its own woods are inside a town, and a castle's square is far smaller)
  const sectors = 16;
  const wood = new Float32Array(sectors);
  const [cx, cz] = L.center;
  // (PLAN_CT2 R2: just INSIDE a settlement's map rim, where its surround's woods stand; past the rim the ground
  // fields hold no stand, so the treeline read nothing there)
  const r0 = builtSpan === null ? 200 : builtSpan / 2 - 100;
  const r1 = builtSpan === null ? 290 : builtSpan / 2 - 10;
  for (let s = 0; s < sectors; s++) {
    const a = (s / sectors) * Math.PI * 2;
    let acc = 0;
    let n = 0;
    for (let r = r0; r <= r1; r += 15) {
      for (let da = -1; da <= 1; da++) {
        const aa = a + da * 0.08;
        acc += fields.forestAt(cx + Math.cos(aa) * r, cz + Math.sin(aa) * r);
        n++;
      }
    }
    wood[s] = acc / n;
  }
  const heathy = L.cover.heather;
  return (x: number, z: number, y: number, e: number) => {
    const a = Math.atan2(z - cz, x - cx);
    const f = (((a / (Math.PI * 2)) * sectors) % sectors + sectors) % sectors;
    const i0 = Math.floor(f) % sectors;
    const i1 = (i0 + 1) % sectors;
    const t = f - Math.floor(f);
    let w = wood[i0] * (1 - t) + wood[i1] * t;
    w = smooth01(0.15, 0.55, w);
    const sea = L.sea_level;
    if (sea !== null && y < sea + 1) w = 0;
    const lift = w * 17 * smooth01(0, 30, e);
    const shore = sea !== null ? 1 - smooth01(1, 5, y - sea) : 0;
    return { r: w, g: heathy, b: shore, lift };
  };
}
