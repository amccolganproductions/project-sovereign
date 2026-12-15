import { Color3 } from '@babylonjs/core';
import type { AbstractMesh, Scene } from '@babylonjs/core';
import type { BackendAPI, OverworldPayload } from '../../net/BackendAPI';
import { atmosphereOf } from '../../render/atmosphere';
import { flatMat } from '../../render/palette';
import { installSunShadows, resolvedGraphics } from '../../render/sunShadows';
import type { Heightfield, TerrainRegion } from '../Heightfield';
import type { LandRenderer } from '../landRenderer';
import { markerFootprint } from '../mapMarkers';
import { biomeTiles } from './biomeTiles';
import { atlasWorld, atlasWorldCached } from './atlasWorld';
import { COAST_RELIEF } from './coast';
import { fieldTexture, gridRect, nearestTexture, now } from './fields';
import { buildBridges, findBridges } from './bridges';
import { TREE_CAP, buildForests } from './forests';
import { buildHarbours, findHarbours } from './harbours';
import { MODE_INDEX } from './politicalPaint';
import { weatherFieldOf } from '../../render/cloudShadow';
import { atlasTerrainMaterial, buildAtlasTerrainMesh, tileArrayTexture } from './terrainMaterial';
import { buildAtlasSea } from './water';

/** Render-mesh density: ~1.67 map units a cell on the 1600x900 map (the
 *  classic's 3.3 cut the coastal wall into fins); gfx=low keeps the classic. */
const SEGMENTS = { x: 960, z: 540 };
const SEGMENTS_LOW = { x: 480, z: 270 };

/** The woods cast sun shadows while the rig is closer than this. */
const TREE_SHADOW_RADIUS = 190;

/** The atlas's sun bearing (degrees; render/atmosphere.ts setChartBearing):
 *  the cartographer's north-west light, so the shadows of the castles fall
 *  toward the viewer's lower right where they can be seen. */
export const CHART_BEARING = 240;

/** How far (map units) the standing trees keep clear of each marker, so no
 *  wood grows through a town's roofs or a keep's walls. */
export const TREE_CLEAR: Record<string, number> = {
  Settlement: 6.5,
  Fortification: 4.5,
  Village: 3.6,
  "Traveler's Inn": 3,
  Mine: 3,
};

/**
 * The painted atlas land (the Atlas epic): the rivers given valleys (their
 * backend trenches refilled, floodplains and estuaries, meanders, level pads
 * under the towns — valleys.ts), the coast reshaped into beaches
 * and cliffs, a landcover of biomes painted from the world's own wilderness
 * points, roads and rivers and the political paint drawn by the terrain, an
 * opaque depth-tinted sea with foam — and, standing on it, the woods, the
 * bridges where roads cross rivers, the harbours of the towns on the sea,
 * and the sun's shadows of all of them and of the place markers.
 *
 * Its contract (landRenderer.ts): the heightfield handed back is a COPY
 * (worldStore's is cached for the county and road tiers and is never
 * mutated), `terrain` is pickable, and setMode honours all four map modes.
 */
export async function buildAtlasLand(
  scene: Scene,
  world: OverworldPayload,
  hf: Heightfield,
  _api: BackendAPI,
): Promise<LandRenderer> {
  // The map's light from its upper left (see CHART_BEARING), before
  // anything reads the sun.
  atmosphereOf(scene)?.setChartBearing(CHART_BEARING);
  const t0 = now();
  let last = t0;
  const bake: Record<string, number> = {};
  const lap = (k: string) => {
    const t = now();
    bake[k] = Math.round(t - last);
    last = t;
  };
  const region: TerrainRegion = { minX: 0, minZ: 0, maxX: hf.width, maxZ: hf.height };

  // --- the CPU bakes -----------------------------------------------------
  // The whole-map bakes (the rivers' valleys, the coast, the landcover, the
  // political paint, the route field, the packed coast field) come from the
  // session's ONE atlas world (atlasWorld.ts), shared with the county map and
  // Ride & Talk; this scene only uploads them.
  const cached = atlasWorldCached(world, hf);
  const aw = await atlasWorld(world, hf);
  const { valleys, shaped, coast, seed, cover, pol, routes, coastBytes, drapeHf } = aw;
  for (const [k, v] of Object.entries(aw.ms)) bake[k] = cached ? 0 : v;
  last = now();
  const tiles = biomeTiles();
  lap('tiles');

  // --- the GPU side ------------------------------------------------------
  const g = coast.grid;
  const field = gridRect(g);
  // This scene's palette: the shared atlas world's four rows (county, duchy,
  // kingdom, economy) and a FIFTH, the realm hover's mask (alpha 255 on each
  // county of the hovered realm). A copy, so the shared bytes keep their
  // four-row shape for every other reader.
  const PAL_ROWS = 5;
  const palBytes = new Uint8Array(pol.palW * PAL_ROWS * 4);
  palBytes.set(pol.palette);
  const coastTex = fieldTexture(scene, 'tex:atlas:coast', coastBytes, g);
  const tex = {
    lcA: fieldTexture(scene, 'tex:atlas:cover-a', cover.a, g),
    lcB: fieldTexture(scene, 'tex:atlas:cover-b', cover.b, g),
    coast: coastTex,
    borderA: fieldTexture(scene, 'tex:atlas:border-a', pol.borderA, g),
    borderB: fieldTexture(scene, 'tex:atlas:border-b', pol.borderB, g),
    idx: nearestTexture(scene, 'tex:atlas:realm-index', pol.idx, pol.idxGrid.W, pol.idxGrid.H, true),
    pal: nearestTexture(scene, 'tex:atlas:realm-palette', palBytes, pol.palW, PAL_ROWS, false),
    tiles: tileArrayTexture(scene, tiles),
    route: fieldTexture(scene, 'tex:atlas:routes', routes.data, routes.grid),
  };
  const seg = resolvedGraphics() === 'low' ? SEGMENTS_LOW : SEGMENTS;
  const terrain = buildAtlasTerrainMesh(scene, coast.hf, region, seg.x, seg.z);
  lap('mesh');
  const mat = atlasTerrainMaterial(scene, tex, {
    field,
    idxRect: gridRect(pol.idxGrid),
    palW: pol.palW,
    mean: tiles.mean,
    routeRect: gridRect(routes.grid),
    // The sky over the map: clumps of cloud shade and pale fog patches drawn
    // by the terrain from the weather field (render/cloudShadow.ts).
    weather: weatherFieldOf(scene, world, region),
  });
  terrain.material = mat.material;
  terrain.isPickable = true;

  const sea = buildAtlasSea(scene, coastTex, { tex: tex.route, rect: gridRect(routes.grid) }, field, region);
  sea.setEnabled(new URLSearchParams(location.search).get('water') !== '0');

  lap('upload');

  // --- what stands on the land -------------------------------------------
  const props = flatMat(scene, 'mat:atlas:props', Color3.White());
  props.emissiveColor = new Color3(0.1, 0.1, 0.1);
  const { bridges, merged } = findBridges(routes, drapeHf, world.locations);
  const bridgeMeshes = buildBridges(scene, bridges, props);
  const harbours = findHarbours(world, coast, drapeHf);
  const harbourMeshes = buildHarbours(scene, harbours, props);
  lap('bridges+harbours');
  const forests = buildForests(scene, {
    cover,
    coast,
    routes,
    ground: drapeHf,
    heights: shaped,
    clear: world.locations
      .filter((l) => TREE_CLEAR[l.type] != null)
      .map((l) => ({ x: l.x, z: l.y, r: Math.max(TREE_CLEAR[l.type], markerFootprint(l) + 0.6) }))
      .concat((world.tolls ?? []).map((t) => ({ x: t.x, z: t.y, r: 3 })))
      .concat(harbours.map((h) => ({ x: h.x, z: h.z, r: 3 }))),
    seed,
    cap: TREE_CAP[resolvedGraphics()],
    weather: weatherFieldOf(scene, world, region),
  });
  lap('forests');

  // The realm hover's lookups: 1-based palette index -> county id.
  const countyOfIndex: string[] = [''];
  for (const [id, i] of pol.indexOf) countyOfIndex[i] = id;
  let hoverSig = '';

  const total = Math.round(now() - t0);
  console.info(
    `[atlas] land built in ${total} ms — ` +
      Object.entries(bake)
        .map(([k, v]) => `${k} ${v}`)
        .join(', ') +
      ` ms (rivers: ` +
      Object.entries(valleys.ms)
        .map(([k, v]) => `${k} ${v}`)
        .join(', ') +
      `); mesh ${seg.x}x${seg.z}, ${pol.counties} counties, ${pol.pieces} border pieces, ` +
      `relief x${COAST_RELIEF.low}-${COAST_RELIEF.high}, ` +
      `${routes.roads.length} roads, ${routes.rivers.length} rivers (${valleys.stats.mouths} to the sea; ` +
      `half-width to ${valleys.stats.maxHw.toFixed(2)}, meanders to ${valleys.stats.maxAmp.toFixed(2)}, ` +
      `valleys to ${valleys.stats.maxW.toFixed(1)}), ${bridges.length} free-standing bridges ` +
      `(${merged.length} crossings merged into markers), ` +
      `${harbours.length} harbours, ${forests.total} trees (cap ${TREE_CAP[resolvedGraphics()]} drawn)`,
  );
  Object.assign((scene.metadata ??= {}), {
    atlas: {
      bakeMs: { ...bake, total },
      riverMs: valleys.ms,
      rivers: valleys.stats,
      forestDensity: cover.forestDensity,
      bridges: bridges.map((b) => ({ x: b.x, z: b.z, stone: b.stone })),
      mergedCrossings: merged.map((c) => ({ x: c.x, z: c.z })),
      harbours: harbours.map((h) => ({ name: h.name, x: h.x, z: h.z })),
      trees: { total: forests.total, peak: () => forests.peak() },
    },
  });

  // The sun's shadows, once the shared layer's markers exist (OverworldTier
  // calls this after building them). Explicit casters, never scene.meshes;
  // the terrain receives. installSunShadows answers null with the
  // shadows setting off or at gfx=low.
  let shadowsInstalled = false;
  const attachShadowCasters = (markerCasters: AbstractMesh[]) => {
    if (shadowsInstalled) return;
    shadowsInstalled = true;
    const gen = installSunShadows(scene, atmosphereOf(scene)?.sun ?? null, {
      tier: 'overworld',
      extent: 300,
      centre: { x: hf.width / 2, z: hf.height / 2 },
      casters: [...markerCasters, ...forests.meshes, ...bridgeMeshes, ...harbourMeshes],
      // The land only: the sea at y = 0 lies well below a cliff-top town,
      // so a shadow falling off the cliff edge lands on the water many
      // units from its caster and reads as a phantom.
      receivers: [terrain],
    });
    if (!gen) return;
    // The woods cast only close in: a tree's shadow is a speck past a few
    // hundred units, and tens of thousands of trees drawn again into every
    // cascade are the shadow pass's whole cost.
    const list = gen.getShadowMap()?.renderList;
    if (!list) return;
    let treesCast = true;
    const obs = scene.onBeforeRenderObservable.add(() => {
      const r = (scene.activeCamera as { radius?: number } | null)?.radius;
      if (typeof r !== 'number') return;
      const want = r < TREE_SHADOW_RADIUS;
      if (want === treesCast) return;
      treesCast = want;
      for (const m of forests.meshes) {
        const i = list.indexOf(m);
        if (want && i < 0) list.push(m);
        if (!want && i >= 0) list.splice(i, 1);
      }
    });
    scene.onDisposeObservable.add(() => scene.onBeforeRenderObservable.remove(obs));
  };

  return {
    style: 'atlas',
    terrain,
    hf: drapeHf,
    setMode: (mode) => mat.setMode(MODE_INDEX[mode]),
    // Palette row 3 is the Economy mode's: only it is repainted (the shared
    // atlas world's rows 0-2 belong to the political modes and are untouched),
    // then this scene's palette texture is re-uploaded.
    setEconomy: (colors) => {
      const base = 3 * pol.palW;
      for (const [id, i] of pol.indexOf) {
        const o = (base + i) * 4;
        const rgb = colors.get(id);
        pol.palette[o] = rgb ? Math.round(rgb[0] * 255) : 0;
        pol.palette[o + 1] = rgb ? Math.round(rgb[1] * 255) : 0;
        pol.palette[o + 2] = rgb ? Math.round(rgb[2] * 255) : 0;
        pol.palette[o + 3] = rgb ? 255 : 0;
      }
      palBytes.set(pol.palette); // rows 0-3; the hover's row 4 is kept
      tex.pal.update(palBytes);
    },
    countyAt: (x, z) => {
      const ig = pol.idxGrid;
      const c = Math.round((x - ig.x0) / ig.texel);
      const r = Math.round((z - ig.z0) / ig.texel);
      if (c < 0 || r < 0 || c >= ig.W || r >= ig.H) return null;
      const o = (r * ig.W + c) * 2;
      const i = pol.idx[o] + 256 * pol.idx[o + 1];
      return i > 0 ? (countyOfIndex[i] ?? null) : null;
    },
    setRealmHover: (countyId, mode) => {
      // The realm the mode paints the county as: every county sharing its
      // key is lit (a mountain range takes its county's, as the paint does).
      const i = countyId ? pol.indexOf.get(countyId) : undefined;
      const keys = mode === 'kingdom' ? pol.kingdomKey : mode === 'duchy' ? pol.duchyKey : mode === 'county' ? countyOfIndex : null;
      const key = i && keys ? keys[i] : '';
      const sig = key ? `${mode}:${key}` : '';
      if (sig === hoverSig) return;
      hoverSig = sig;
      const base = 4 * pol.palW;
      for (let k = 1; k < countyOfIndex.length; k++) {
        palBytes[(base + k) * 4 + 3] = key && keys![k] === key ? 255 : 0;
      }
      tex.pal.update(palBytes);
      mat.setHover(!!key);
    },
    attachShadowCasters,
    markerCrossings: merged,
  };
}
