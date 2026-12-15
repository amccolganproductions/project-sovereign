import { Color3, Mesh, SubMesh, VertexData } from '@babylonjs/core';
import type { AbstractMesh, CascadedShadowGenerator, Observer, Scene, Texture } from '@babylonjs/core';
import type { OverworldPayload } from '../../net/BackendAPI';
import { atmosphereOf } from '../../render/atmosphere';
import { flatMat } from '../../render/palette';
import { installSunShadows, resolvedGraphics } from '../../render/sunShadows';
import { TREE_CLEAR } from '../atlas/atlasLand';
import { atlasWorld, atlasWorldCached } from '../atlas/atlasWorld';
import { biomeTiles } from '../atlas/biomeTiles';
import { fieldTexture, gridRect, now } from '../atlas/fields';
import { tileArrayTexture } from '../atlas/terrainMaterial';
import { buildAtlasSea } from '../atlas/water';
import type { Heightfield, TerrainRegion } from '../Heightfield';
import { buildDressing } from './countyDressing';
import type { DressingPlace } from './countyDressing';
import { weatherFieldOf } from '../../render/cloudShadow';
import { countyTerrainMaterial } from './countyTerrainMaterial';
import { WOOD_CAP, WOOD_CLOSE_CAP, buildCountyWoods } from './countyWoods';
import { detailTiles } from './detailTiles';
import { buildCountyBridges, deckAt } from './nature/countyBridges';
import type { CountyBridge, RegionPad } from './regionBake';
import { bakeRegion, cellOf } from './regionBake';

/**
 * THE COUNTY LAND — any rectangle of the world, drawn as a close-up of the
 * atlas (the County Atlas epic, design B). CountyTier asks for its county
 * (the pan bounds, its focus county); Ride & Talk (phase 4) will ask for a
 * square round the riding column. County-agnostic: the inputs are the
 * overworld payload and its heightfield, the rectangle, an optional focus
 * county, and the gfx tier.
 *
 * Everything is drawn from the session's ONE atlas world (atlasWorld.ts) and
 * re-baked over the region at county resolution (regionBake.ts): the terrain
 * (countyTerrainMaterial.ts — roads, rivers, fields, borders all drawn BY the
 * terrain, never a ribbon), the sea clipped to the region, the bridges, the
 * woods (countyWoods.ts), and the sun's shadows.
 *
 * `heightAt(x, z)` is THE composite height every drape must use — places,
 * labels, routes, riders, the camera rig, the hover ring: the land as the
 * mesh draws it (micro-relief and all; triangle-exact, not a resample), the
 * water's SURFACE at sea, and a bridge's deck where one crosses.
 *
 * There is no slab edge: the mesh runs `apron` units past the region and the
 * land and the sea fade into the sky's own colour over the last `rimFade`.
 */

export interface RegionLandOptions {
  world: OverworldPayload;
  /** worldStore's heightfield (never mutated). */
  hf: Heightfield;
  /** The area of interest: the county's pan bounds, the ride's square. */
  region: TerrainRegion;
  /** How far the land runs on past the region (default 0.3 x its span, 55-72). */
  apron?: number;
  /** Over how much of the apron's outer edge the land fades into the sky. */
  rimFade?: number;
  /** The county whose border is inked and whose land is undimmed. */
  focusCounty?: string | null;
  /** Default: resolvedGraphics(). */
  gfx?: 'low' | 'medium' | 'high';
  /** Extra places to keep flat and clear of trees (a county payload's
   *  structures, say), radius in map units. */
  pads?: RegionPad[];
}

export interface RegionLand {
  /** The ground (not pickable: CountyTier picks its zones). */
  readonly terrain: Mesh;
  /** The sea, clipped to the region; null where the region has none. */
  readonly sea: Mesh | null;
  /** THE composite height: land + micro-relief + bridge decks, water surface at sea. */
  heightAt(x: number, z: number): number;
  /** The region asked for, and the whole baked rectangle (region + apron). */
  readonly region: TerrainRegion;
  readonly extent: TerrainRegion;
  /** The bridges placed (span = the whole length, ramp to ramp; deck = the
   *  crown's top: heightAt gives the deck's profile along it), and the fords. */
  readonly bridges: readonly { x: number; z: number; yaw: number; span: number; width: number; deck: number; stone: boolean }[];
  readonly fords: readonly { x: number; z: number }[];
  /** Where to name the neighbouring counties (just across the focus border). */
  readonly neighbours: readonly { id: string; name: string; x: number; z: number }[];
  /** The casters this land owns (trees, bridges, haystacks and sheep). */
  readonly shadowCasters: readonly AbstractMesh[];
  /** Install the sun's shadows with these extra casters (the places); the
   *  terrain receives. Null with shadows off or at gfx=low. Once only. */
  installShadows(extra: AbstractMesh[], opts?: { extent?: number; centre?: { x: number; z: number } }): CascadedShadowGenerator | null;
  /** Cast this land's woods into `gen` only while the rig is close (the
   *  installShadows' own gating, for a generator that outlives the land: the
   *  ride's, which the next land's trees join on a re-centre). Call it once
   *  the woods are in the generator's list. The land's dispose() ends it. */
  gateTreeShadows(gen: CascadedShadowGenerator): void;
  /** Timings and sizes (also merged into scene.metadata.countyLand). */
  readonly stats: Record<string, unknown>;
  dispose(): void;
}

/** The trees cast sun shadows while the rig is closer than this. */
const TREE_SHADOW_RADIUS = 120;
/** County structures whose names keep a flock (the dressing's homes). */
const FLOCK_HOMES: [RegExp, string][] = [
  [/grazing pasture/i, 'pasture'],
  [/shepherd/i, 'hut'],
  [/farmstead/i, 'farm'],
];
/** Mesh tiles per side (one submesh each, for culling). */
const MESH_TILES = 4;
/** Haystack and sheep keep-out per place type (the place's own footprint). */
const DRESS_CLEAR: Record<string, number> = {
  Settlement: 6,
  Fortification: 5.5,
  Village: 4.2,
  "Traveler's Inn": 3,
  Mine: 3,
};
/** Tree keep-out per place type on the county map (its old props are big):
 *  the place's footprint + a margin + a crown (places/index.ts treeKeep), for
 *  a place whose county payload is not in hand (the payload's pads say more:
 *  a town's real rings, a model's real reach). A City (its name) is wider. */
const COUNTY_TREE_CLEAR: Record<string, number> = {
  Settlement: 7.8,
  Fortification: 7.5,
  Village: 6,
  "Traveler's Inn": 5,
  Mine: 4,
};
const CITY_TREE_CLEAR = 10;
/** A bridge's approaches (a toll house stands beyond each ramp, its model
 *  ~2 across and its crown margin round it): the keep-out runs the bridge's
 *  axis, this far past each end, this wide each side. */
const BRIDGE_CLEAR = { past: 1.6, r: 3.3, step: 1.4 };

export async function buildRegionLand(scene: Scene, opts: RegionLandOptions): Promise<RegionLand> {
  const t0 = now();
  const gfx = opts.gfx ?? resolvedGraphics();
  const wasCached = atlasWorldCached(opts.world, opts.hf);
  const aw = await atlasWorld(opts.world, opts.hf);
  // The two tile sets are painted once per session (biomeTiles is usually
  // the overworld's already): session cost, reported with the global bake.
  const tTiles = now();
  const btiles = biomeTiles();
  const dtiles = detailTiles();
  const tilesMs = Math.round(now() - tTiles);
  const tGlobal = now();
  const region = opts.region;
  const span = Math.max(region.maxX - region.minX, region.maxZ - region.minZ);
  const apron = opts.apron ?? Math.min(72, Math.max(55, span * 0.3));
  const rimFade = opts.rimFade ?? Math.min(apron * 0.6, 40);
  // The rim is a ROUNDED rectangle: no corner of the region shows as a wedge.
  const rimRadius = apron * 0.9;
  const world = opts.world;

  // --- the CPU bake --------------------------------------------------------
  const bake = bakeRegion({
    aw,
    core: region,
    apron,
    focus: opts.focusCounty ?? null,
    gfx,
    pads: opts.pads ?? [],
  });
  const ext = bake.ext;
  const tBake = now();

  // --- the mesh: the graded grid, tiled into submeshes ---------------------
  const { xs, zs, heights } = bake.mesh;
  const vx = xs.length;
  const vz = zs.length;
  const positions = new Float32Array(vx * vz * 3);
  const normals = new Float32Array(vx * vz * 3);
  for (let r = 0; r < vz; r++) {
    const ru = Math.max(0, r - 1);
    const rd = Math.min(vz - 1, r + 1);
    for (let c = 0; c < vx; c++) {
      const cl = Math.max(0, c - 1);
      const cr = Math.min(vx - 1, c + 1);
      const i = r * vx + c;
      const dx = (heights[r * vx + cr] - heights[r * vx + cl]) / (xs[cr] - xs[cl]);
      const dz = (heights[rd * vx + c] - heights[ru * vx + c]) / (zs[rd] - zs[ru]);
      const inv = 1 / Math.hypot(dx, 1, dz);
      positions[i * 3] = xs[c];
      positions[i * 3 + 1] = heights[i];
      positions[i * 3 + 2] = zs[r];
      normals[i * 3] = -dx * inv;
      normals[i * 3 + 1] = inv;
      normals[i * 3 + 2] = -dz * inv;
    }
  }
  const indices = new Uint32Array((vx - 1) * (vz - 1) * 6);
  const ranges: [number, number][] = [];
  let ii = 0;
  for (let tz = 0; tz < MESH_TILES; tz++) {
    const z0 = Math.floor((tz * (vz - 1)) / MESH_TILES);
    const z1 = Math.floor(((tz + 1) * (vz - 1)) / MESH_TILES);
    for (let tx = 0; tx < MESH_TILES; tx++) {
      const x0 = Math.floor((tx * (vx - 1)) / MESH_TILES);
      const x1 = Math.floor(((tx + 1) * (vx - 1)) / MESH_TILES);
      const startI = ii;
      for (let gz = z0; gz < z1; gz++) {
        for (let gx = x0; gx < x1; gx++) {
          // Babylon is left-handed: clockwise (seen from +Y) is the front
          // face — the atlas mesh's winding (terrainMaterial.ts), whose
          // b-c diagonal heightAt below follows.
          const a = gz * vx + gx;
          const b = a + 1;
          const c = a + vx;
          const d = c + 1;
          indices[ii++] = a;
          indices[ii++] = b;
          indices[ii++] = c;
          indices[ii++] = b;
          indices[ii++] = d;
          indices[ii++] = c;
        }
      }
      ranges.push([startI, ii - startI]);
    }
  }
  const terrain = new Mesh('county:terrain', scene);
  const vd = new VertexData();
  vd.positions = positions;
  vd.normals = normals;
  vd.indices = indices;
  vd.applyToMesh(terrain);
  terrain.subMeshes = [];
  for (const [s, count] of ranges) new SubMesh(0, 0, vx * vz, s, count, terrain);
  terrain.freezeWorldMatrix();
  terrain.isPickable = false;
  const tMesh = now();

  // --- the textures and the material ----------------------------------------
  const G = bake.grid;
  const tex = {
    lcA: fieldTexture(scene, 'tex:county:cover-a', bake.cover.a, G),
    lcB: fieldTexture(scene, 'tex:county:cover-b', bake.cover.b, G),
    norm: fieldTexture(scene, 'tex:county:norm', bake.norm, G),
    route: fieldTexture(scene, 'tex:county:routes', bake.routes.data, G),
    aux: fieldTexture(scene, 'tex:county:aux', bake.aux, G),
    flow: fieldTexture(scene, 'tex:county:flow', bake.flow, G),
    tiles: tileArrayTexture(scene, btiles),
    detail: tileArrayTexture(scene, dtiles),
  };
  tex.tiles.name = 'tex:county:tiles';
  tex.detail.name = 'tex:county:detail';
  const material = countyTerrainMaterial(scene, tex, {
    field: gridRect(G),
    mean: btiles.mean,
    dmean: dtiles.mean,
    ext,
    rimFade,
    rimRadius,
    // The same sky as the world map: cloud shade from the weather field.
    weather: weatherFieldOf(scene, opts.world, aw.region),
  });
  terrain.material = material;

  // --- the sea, clipped to the region ----------------------------------------
  let hasSea = false;
  for (let r = Math.max(0, Math.floor(ext.minZ)); r <= Math.min(aw.coast.grid.H - 1, Math.ceil(ext.maxZ)) && !hasSea; r++) {
    for (let c = Math.max(0, Math.floor(ext.minX)); c <= Math.min(aw.coast.grid.W - 1, Math.ceil(ext.maxX)); c++) {
      if (!aw.coast.land[r * aw.coast.grid.W + c]) {
        hasSea = true;
        break;
      }
    }
  }
  if (ext.minX < 0 || ext.minZ < 0 || ext.maxX > aw.region.maxX || ext.maxZ > aw.region.maxZ) hasSea = true;
  let sea: Mesh | null = null;
  if (hasSea) {
    sea = buildAtlasSea(scene, tex.norm, { tex: tex.route, rect: gridRect(G) }, gridRect(G), ext, {
      apron: 0,
      rim: { region: ext, fade: rimFade, radius: rimRadius },
    });
    sea.name = 'county:sea';
    sea.setEnabled(new URLSearchParams(location.search).get('water') !== '0');
  }
  const tGpu = now();

  // --- heightAt: the mesh's own surface, the water's, a bridge's deck --------
  const bridges: CountyBridge[] = bake.bridges;
  const ground = (x: number, z: number): number => {
    const c = cellOf(xs, x);
    const r = cellOf(zs, z);
    const u = Math.min(1, Math.max(0, (x - xs[c]) / (xs[c + 1] - xs[c])));
    const v = Math.min(1, Math.max(0, (z - zs[r]) / (zs[r + 1] - zs[r])));
    const a = heights[r * vx + c];
    const b = heights[r * vx + c + 1];
    const cc = heights[(r + 1) * vx + c];
    const d = heights[(r + 1) * vx + c + 1];
    // the two triangles a-b-c and b-d-c (the b-c diagonal)
    const h = u + v <= 1 ? a + (b - a) * u + (cc - a) * v : d + (cc - d) * (1 - u) + (b - d) * (1 - v);
    return Math.max(0, h);
  };
  // A bridge's deck: its own profile (nature/countyBridges.ts), the same
  // numbers its mesh is built from, ramp to ramp.
  const heightAt = (x: number, z: number): number => {
    let h = ground(x, z);
    for (const b of bridges) {
      const sx = Math.sin(b.yaw);
      const cz = Math.cos(b.yaw);
      const ox = x - b.x;
      const oz = z - b.z;
      const across = Math.abs(ox * cz - oz * sx);
      if (across > b.width * 0.5) continue;
      const along = ox * sx + oz * cz;
      if (Math.abs(along) > b.length * 0.5) continue;
      const deck = deckAt(b, along);
      if (deck > h) h = deck;
    }
    return h;
  };

  // --- what stands on the land: the bridges, the woods ------------------------
  const props = flatMat(scene, 'mat:county:props', Color3.White());
  props.emissiveColor = new Color3(0.04, 0.04, 0.04);
  const bridgeMesh = buildCountyBridges(scene, bridges, props);
  const bridgeMeshes = bridgeMesh ? [bridgeMesh] : [];
  // Along each bridge, ramp to ramp and on past both ends: discs down its axis
  // (the toll house at a bridge's end is drawn beyond the ramp, off the point
  // the toll is placed at, so a keep-out round that point alone missed it).
  const bridgeClear = bridges.flatMap((b) => {
    const sx = Math.sin(b.yaw);
    const cz = Math.cos(b.yaw);
    const half = b.length * 0.5 + BRIDGE_CLEAR.past;
    const n = Math.max(1, Math.ceil((2 * half) / BRIDGE_CLEAR.step));
    const out: { x: number; z: number; r: number }[] = [];
    for (let k = 0; k <= n; k++) {
      const a = -half + (2 * half * k) / n;
      out.push({ x: b.x + sx * a, z: b.z + cz * a, r: BRIDGE_CLEAR.r });
    }
    return out;
  });
  const clear = world.locations
    .filter((l) => COUNTY_TREE_CLEAR[l.type] != null)
    .map((l) => ({
      x: l.x,
      z: l.y,
      r: Math.max(l.type === 'Settlement' && (l.kind ? l.kind === 'City' : l.name.includes('City')) ? CITY_TREE_CLEAR : COUNTY_TREE_CLEAR[l.type], TREE_CLEAR[l.type] ?? 0),
    }))
    .concat((world.tolls ?? []).map((t) => ({ x: t.x, z: t.y, r: 3.4 })))
    .concat((opts.pads ?? []).map((p) => ({ x: p.x, z: p.z, r: p.tree ?? Math.max(2.2, p.r * 0.8) })))
    .concat(bridgeClear);
  const woods = buildCountyWoods(scene, {
    aw,
    cover: bake.cover,
    routes: bake.routes,
    ext,
    rimFade,
    rimRadius,
    ground,
    clear,
    cap: WOOD_CAP[gfx],
    closeCap: WOOD_CLOSE_CAP[gfx],
    weather: weatherFieldOf(scene, opts.world, aw.region),
  });
  // Flocks by the pastures, huts, farmsteads and villages; ricks in their
  // fields; boulders on the stony ground; rushes on the rivers' banks.
  const homes: DressingPlace[] = world.locations
    .filter((l) => l.type === 'Village' || l.type === 'Settlement' || l.type === 'Plains')
    .map((l) => ({ x: l.x, z: l.y, kind: l.type }));
  for (const p of opts.pads ?? []) {
    const what = p.kind ?? p.name;
    const hit = what ? FLOCK_HOMES.find(([re]) => re.test(what)) : undefined;
    if (hit) homes.push({ x: p.x, z: p.z, kind: hit[1] });
  }
  const dressing = buildDressing(scene, {
    aw,
    cover: bake.cover,
    routes: bake.routes,
    core: region,
    ground,
    clear: world.locations
      .filter((l) => DRESS_CLEAR[l.type] != null)
      .map((l) => ({ x: l.x, z: l.y, r: DRESS_CLEAR[l.type] }))
      .concat((world.tolls ?? []).map((t) => ({ x: t.x, z: t.y, r: 2.5 })))
      .concat((opts.pads ?? []).map((p) => ({ x: p.x, z: p.z, r: p.r })))
      .concat(bridges.map((b) => ({ x: b.x, z: b.z, r: b.length * 0.5 + 1 }))),
    homes,
    rivers: bake.routes.rivers,
    fords: bake.fords,
  });
  const tEnd = now();

  const stats = {
    globalMs: (wasCached ? 0 : Math.round(tTiles - t0)) + tilesMs,
    globalBakeMs: aw.totalMs,
    globalCached: wasCached,
    tilesMs,
    localMs: Math.round(tEnd - tGlobal),
    localSplit: {
      ...bake.ms,
      mesh: Math.round(tMesh - tBake),
      gpu: Math.round(tGpu - tMesh),
      woodsAndDressing: Math.round(tEnd - tGpu),
    },
    texel: bake.stats.texel,
    field: [bake.stats.W, bake.stats.H],
    mesh: [vx, vz],
    tris: bake.stats.tris,
    dense: bake.stats.dense,
    region,
    extent: ext,
    bridges: bridges.length,
    fords: bake.fords.length,
    trees: { total: woods.total, fromAtlas: woods.fromAtlas, peak: () => woods.peak(), peakClose: () => woods.peakClose() },
    dressing: { hay: dressing.hay, sheep: dressing.sheep, flocks: dressing.flocks, stones: dressing.stones, reeds: dressing.reeds },
    sea: !!sea,
  };
  console.info(
    `[county-land] built in ${Math.round(tEnd - t0)} ms — global ${stats.globalMs} ms` +
      `${wasCached ? ' (atlas cached)' : ''}${tilesMs ? ` incl. tiles ${tilesMs}` : ''}, local ${stats.localMs} ms (` +
      Object.entries(stats.localSplit)
        .map(([k, v]) => `${k} ${v}`)
        .join(', ') +
      `); field ${bake.stats.W}x${bake.stats.H} @${bake.stats.texel.toFixed(3)}, mesh ${vx}x${vz} ` +
      `(${bake.stats.tris} tris, ${bake.stats.dense.toFixed(2)} dense), ${bridges.length} bridges, ` +
      `${bake.fords.length} fords, ${woods.total} trees (${woods.fromAtlas} the atlas's), ` +
      `${dressing.hay} haystacks, ${dressing.sheep} sheep in ${dressing.flocks} flocks, ${dressing.stones} boulders, ` +
      `${dressing.reeds} rush tufts, sea ${!!sea}`,
  );
  Object.assign((scene.metadata ??= {}), { countyLand: stats });

  let installed = false;
  const shadowCasters: AbstractMesh[] = [...woods.meshes, ...bridgeMeshes, ...dressing.casters];
  // The woods cast only close in: thousands of trees drawn again into every
  // cascade are the shadow pass's whole cost (atlasLand.ts does the same). The
  // observer is THIS land's, and goes with it: a land that was swapped out
  // (the ride re-centres) must not push its disposed trees back into a
  // generator's list when the rig next crosses the radius.
  const gates: Observer<Scene>[] = [];
  const gateTreeShadows = (gen: CascadedShadowGenerator) => {
    const list = gen.getShadowMap()?.renderList;
    if (!list) return;
    let treesCast = true; // the woods are in the list when this is called
    const obs = scene.onBeforeRenderObservable.add(() => {
      const r = (scene.activeCamera as { radius?: number } | null)?.radius;
      if (typeof r !== 'number') return;
      const want = r < TREE_SHADOW_RADIUS;
      if (want === treesCast) return;
      treesCast = want;
      for (const m of woods.meshes) {
        if (m.isDisposed()) continue;
        const i = list.indexOf(m);
        if (want && i < 0) list.push(m);
        if (!want && i >= 0) list.splice(i, 1);
      }
    });
    gates.push(obs);
  };
  const installShadows = (extra: AbstractMesh[], o: { extent?: number; centre?: { x: number; z: number } } = {}) => {
    if (installed) return null;
    installed = true;
    const centre = o.centre ?? { x: (region.minX + region.maxX) / 2, z: (region.minZ + region.maxZ) / 2 };
    const gen = installSunShadows(scene, atmosphereOf(scene)?.sun ?? null, {
      tier: 'county',
      extent: o.extent ?? Math.hypot(region.maxX - region.minX, region.maxZ - region.minZ),
      centre,
      casters: [...extra, ...shadowCasters],
      // The land only (the sea at y = 0 lies below a cliff-top town).
      receivers: [terrain],
    });
    if (!gen) return null;
    gateTreeShadows(gen);
    return gen;
  };

  const textures: Texture[] = [tex.lcA, tex.lcB, tex.norm, tex.route, tex.aux, tex.flow];
  const dispose = () => {
    for (const obs of gates) scene.onBeforeRenderObservable.remove(obs);
    gates.length = 0;
    woods.dispose();
    for (const m of [terrain, sea, ...woods.meshes, ...bridgeMeshes, ...dressing.meshes]) m?.dispose();
    material.dispose();
    props.dispose();
    for (const m of dressing.materials) m.dispose();
    for (const t of textures) t.dispose();
    tex.tiles.dispose();
    tex.detail.dispose();
  };

  return {
    terrain,
    sea,
    heightAt,
    region,
    extent: ext,
    bridges: bridges.map((b) => ({ x: b.x, z: b.z, yaw: b.yaw, span: b.length, width: b.width, deck: b.deck, stone: b.stone })),
    fords: bake.fords.map((f) => ({ x: f.x, z: f.z })),
    neighbours: bake.neighbours,
    shadowCasters,
    installShadows,
    gateTreeShadows,
    stats,
    dispose,
  };
}
